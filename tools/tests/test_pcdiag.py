"""The station PC's own health (station/pcdiag.py, docs/plans/PC-DIAG-PLAN.md), against fake readings."""
import csv
import http.client
import json
import threading
import time
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer

import pytest

import app
import engine
from helpers import ROOT, load, raw_config
from station import pcdiag
from station.config import parse
from station.core import Station

T0 = datetime(2026, 12, 10, 12, 0, 0)
GOOD = {"cpu_c": 57.0, "throttled": 0, "cpu_times": (0, 0), "memory_free_gb": 5.9, "disk": (18.0, 78.0, False),
        "disk_errors": 0, "boot_time": datetime(2026, 12, 10, 7, 53), "boot_id": "boot-1"}


class Fake:
    """Every reading by name. An exception as a value is raised."""

    def __init__(self, world):
        self.world = world
        self.values = dict(GOOD)
        self.values["smart"] = {"temperature_c": 61.0, "failing": False, "bad_sectors": 0, "updated": T0.timestamp()}
        self.ports = {pcdiag.SWITCH_PORT: (True, 1000), pcdiag.WINDOWS_PORT: (True, 1000)}
        self.synced = T0

    def __getattr__(self, name):
        def read():
            value = self.values[name]
            if isinstance(value, Exception):
                raise value
            return value
        if name not in GOOD and name != "smart":
            raise AttributeError(name)
        return read

    def port(self, name):
        value = self.ports[name]
        if isinstance(value, Exception):
            raise value
        return value

    def clock_synced_at(self):
        if isinstance(self.synced, Exception):
            raise self.synced
        return self.synced.timestamp()


class World:
    def __init__(self, tmp_path):
        self.t = 1000.0
        self.tmp = tmp_path
        self.src = Fake(self)
        self.busy = 0
        self.pc = self.make()

    def make(self):
        return pcdiag.PcDiag(self.tmp, self.tmp, sources=self.src, clock=lambda: self.t,
                             wall=lambda: T0 + timedelta(seconds=self.t - 1000))

    def sample(self, seconds=0):
        """Samples for that long, every 5 s, and returns the items."""
        end = self.t + seconds
        while True:
            busy, total = self.src.values["cpu_times"] if isinstance(self.src.values["cpu_times"], tuple) else (0, 0)
            if total is not None and isinstance(self.src.values["cpu_times"], tuple):
                self.src.values["cpu_times"] = (busy + 12, total + 100)
            self.pc.sample()
            if self.t >= end:
                return self.pc.public()["items"]
            self.t += 5

    def alerts(self):
        return self.pc.public()["alerts"]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_a_healthy_pc_is_all_ok(world):
    world.pc.begin()
    items = world.sample(10)
    assert {key: item["level"] for key, item in items.items()} == {key: "ok" for key in items}
    assert items["cpu_c"]["value"] == 57 and items["ssd_c"]["value"] == 61 and items["cpu_pct"]["value"] == 12
    assert items["boot"]["value"] == "2026-12-10T07:53:00" and items["cuts"]["value"] == 0
    assert world.alerts() == []
    json.dumps(world.pc.public())


@pytest.mark.parametrize("source,value,item,grade", [
    ("cpu_c", 84.9, "cpu_c", "ok"), ("cpu_c", 85.0, "cpu_c", "warn"), ("cpu_c", 95.0, "cpu_c", "bad"),
    ("disk", (79.0, 9, False), "disk", "ok"), ("disk", (80.0, 9, False), "disk", "warn"),
    ("disk", (90.0, 9, False), "disk", "bad"), ("disk", (18.0, 9, True), "writable", "bad"),
    ("disk_errors", 1, "writable", "bad"),
    ("memory_free_gb", 1.0, "memory", "ok"), ("memory_free_gb", 0.9, "memory", "warn"),
    ("memory_free_gb", 0.4, "memory", "bad"),
])
def test_limits(world, source, value, item, grade):
    world.src.values[source] = value
    assert world.sample()[item]["level"] == grade


@pytest.mark.parametrize("change,item,grade", [
    ({"temperature_c": 64.9}, "ssd_c", "ok"), ({"temperature_c": 65.0}, "ssd_c", "warn"),
    ({"temperature_c": 70.0}, "ssd_c", "bad"), ({"temperature_c": None}, "ssd_c", "unknown"),
    ({"failing": True}, "ssd_ok", "bad"), ({"bad_sectors": 1}, "bad_sectors", "warn"),
    ({"bad_sectors": None}, "bad_sectors", "unknown"),
    ({"updated": T0.timestamp() - 3 * 3600}, "ssd_ok", "unknown"),
])
def test_ssd_limits(world, change, item, grade):
    world.src.values["smart"].update(change)
    assert world.sample()[item]["level"] == grade


@pytest.mark.parametrize("value,grade", [((True, 1000), "ok"), ((True, 100), "warn"), ((False, None), "bad"),
                                         ((True, None), "ok"), (OSError(), "unknown")])
def test_only_the_switch_port_is_judged(world, value, grade):
    world.src.ports = {pcdiag.SWITCH_PORT: value, pcdiag.WINDOWS_PORT: value}
    items = world.sample()
    assert items["switch"]["level"] == grade
    assert items["windows"]["level"] == ("unknown" if grade == "unknown" else "ok")


@pytest.mark.parametrize("source,items", [
    ("cpu_c", ["cpu_c"]), ("smart", ["ssd_c", "ssd_ok", "bad_sectors"]), ("throttled", ["throttled"]),
    ("disk", ["disk", "writable"]), ("memory_free_gb", ["memory"]), ("cpu_times", ["cpu_pct"]), ("boot_time", ["boot"]),
])
def test_a_reading_that_fails_is_unknown_and_stops_no_other(world, source, items):
    world.pc.begin()
    world.src.values[source] = ValueError("garbage")
    got = world.sample(10)
    assert sorted(key for key, item in got.items() if item["level"] == "unknown") == sorted(items)
    assert world.alerts() == []


def test_a_failed_reading_is_printed_once_not_every_5_s(world, capsys):
    world.src.values["memory_free_gb"] = ValueError("garbage")
    world.sample(60)
    assert capsys.readouterr().out.count("pc-diag: memory") == 1


def test_a_short_peak_is_not_hot_but_is_the_highest(world):
    world.sample(60)
    world.src.values["cpu_c"] = 104.0
    items = world.sample()
    assert items["cpu_c"]["level"] == "ok" and items["cpu_c"]["highest"] == 104


def test_heat_slowing_the_cpu_is_amber_for_an_hour(world):
    world.src.values["throttled"] = 7
    assert world.sample()["throttled"]["level"] == "ok"  # from before this start: when is not known
    world.src.values["throttled"] = 8
    world.t += 5
    assert world.sample()["throttled"]["level"] == "warn"
    world.t += 3600
    assert world.sample()["throttled"] == {"value": 8, "level": "ok"}


def test_the_clock_is_amber_when_the_last_check_is_old_or_never_came(world):
    assert world.sample()["clock"]["level"] == "ok"
    world.src.synced = T0 - timedelta(hours=3)
    assert world.sample()["clock"] == {"value": False, "level": "warn"}
    world.src.synced = FileNotFoundError()
    assert world.sample()["clock"]["level"] == "warn"  # booted 4 hours ago
    world.src.values["boot_time"] = T0 - timedelta(minutes=5)
    assert world.sample()["clock"] == {"value": False, "level": "ok"}


@pytest.mark.parametrize("source,value,words", [
    ("cpu_c", 96.0, "terlalu panas"), ("disk", (95.0, 1, False), "penuh"), ("disk", (18.0, 78, True), "tidak bisa ditulis"),
])
def test_the_red_lines(world, source, value, words):
    world.src.values[source] = value
    world.sample()
    assert len(world.alerts()) == 1 and words in world.alerts()[0]


def test_a_failing_or_hot_ssd_is_a_red_line(world):
    world.src.values["smart"].update(failing=True, temperature_c=70.0)
    world.sample()
    assert world.alerts() == [pcdiag.ALERTS["hot"], pcdiag.ALERTS["ssd"]]


def test_what_is_only_amber_or_a_technicians_job_is_no_red_line(world):
    world.src.values.update(cpu_c=90.0, disk=(85.0, 10, False), disk_errors=3, memory_free_gb=0.1)
    world.src.ports[pcdiag.SWITCH_PORT] = (False, None)
    world.sample()
    assert world.alerts() == []


def test_a_red_line_does_not_flicker(world):
    world.src.values["disk"] = (90.0, 10, False)
    world.sample()
    world.src.values["disk"] = (89.9, 10, False)
    world.sample(55)
    assert world.alerts() == [pcdiag.ALERTS["full"]]
    world.sample(10)
    assert world.alerts() == []


def test_an_old_sample_is_stale(world):
    assert world.pc.public() == {"stale": True}
    world.sample()
    world.t += 30
    assert "items" in world.pc.public()
    world.t += 1
    assert world.pc.public() == {"stale": True}


def test_a_hung_read_leaves_the_page_stale_and_holds_up_nothing(tmp_path):
    release = threading.Event()
    src = Fake(None)
    src.__dict__["memory_free_gb"] = lambda: release.wait(20)
    pc = pcdiag.PcDiag(tmp_path, tmp_path, sources=src)
    started = time.monotonic()
    pc.start()
    assert time.monotonic() - started < 0.5 and pc.public() == {"stale": True}
    release.set()
    pc.stop()


def test_a_new_boot_without_a_clean_stop_counts_as_a_power_cut(world):
    world.pc.begin()
    for boot, stop_first, cuts in (("boot-1", False, 0), ("boot-2", False, 1), ("boot-3", True, 1), ("boot-4", False, 2)):
        if stop_first:
            world.pc.stop()
        world.src.values["boot_id"] = boot
        world.pc = world.make()
        world.pc.begin()
        assert world.sample()["cuts"]["value"] == cuts, boot


def test_a_power_cut_is_forgotten_after_30_days(world):
    world.pc.begin()
    world.src.values["boot_id"] = "boot-2"
    world.pc = world.make()
    world.pc.begin()
    world.t += 30 * 86400
    assert world.sample()["cuts"]["value"] == 0


@pytest.mark.parametrize("text", ["", "\0\0\0", "{}", '{"boot_id": 1, "clean": false, "cuts": []}'])
def test_a_spoilt_pc_json_starts_the_count_again(world, text):
    (world.tmp / "pc.json").write_text(text, encoding="utf-8")
    world.pc.begin()
    assert world.sample()["cuts"]["value"] == 0


def test_the_history_file_gets_a_row_every_10_minutes(world):
    world.sample(60)
    world.src.values["cpu_c"] = 80.0
    world.sample(5)
    world.src.values["cpu_c"] = 57.0
    world.sample(1200)
    rows = list(csv.DictReader(open(world.tmp / "pc-2026-12.csv", encoding="utf-8")))
    assert [row["time"][11:16] for row in rows] == ["12:01", "12:11", "12:21"]
    assert list(rows[0]) == pcdiag.COLUMNS
    assert [row["cpu_highest_c"] for row in rows] == ["57", "80", "57"] and rows[0]["ssd_c"] == "61"


def test_a_history_file_that_cannot_be_written_stops_nothing(world):
    world.pc.log_dir = world.tmp / "missing"
    assert world.sample(700)["cpu_c"]["level"] == "ok"


# -- the real sources, on a fake / ------------------------------------------
def _put(root, path, text):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def test_the_sources_read_linux_files(tmp_path):
    for path, text in {
        "sys/class/hwmon/hwmon0/name": "acpitz\n", "sys/class/hwmon/hwmon0/temp1_input": "99000\n",
        "sys/class/hwmon/hwmon1/name": "coretemp\n", "sys/class/hwmon/hwmon1/temp1_label": "Package id 0\n",
        "sys/class/hwmon/hwmon1/temp1_input": "58000\n", "sys/class/hwmon/hwmon1/temp2_label": "Core 0\n",
        "sys/class/hwmon/hwmon1/temp2_input": "57000\n",
        "sys/devices/system/cpu/cpu0/thermal_throttle/package_throttle_count": "3\n",
        "proc/stat": "cpu  10 1 5 70 4 1 2 0 0 0\ncpu0 1 1 1 1\nbtime 1796863984\n",
        "proc/meminfo": "MemTotal: 7871000 kB\nMemAvailable:    2097152 kB\n",
        "sys/fs/ext4/dm-0/errors_count": "0\n", "sys/fs/ext4/sda2/errors_count": "2\n", "sys/fs/ext4/features/x": "",
        "sys/class/net/enp3s0/operstate": "up\n", "sys/class/net/enp3s0/speed": "1000\n",
        "sys/class/net/enp2s0/operstate": "down\n", "sys/class/net/enp2s0/speed": "-1\n",
    }.items():
        _put(tmp_path, path, text)
    src = pcdiag.Sources(tmp_path, root=tmp_path)
    assert src.cpu_c() == 58 and src.throttled() == 3 and src.memory_free_gb() == 2 and src.disk_errors() == 2
    assert src.cpu_times() == (19, 93) and src.boot_time() == datetime.fromtimestamp(1796863984)
    assert src.port("enp3s0") == (True, 1000) and src.port("enp2s0") == (False, None)
    used, free, read_only = src.disk()
    assert 0 < used < 100 and free > 0 and read_only is False


def test_every_missing_source_raises(tmp_path):
    src = pcdiag.Sources(tmp_path, root=tmp_path)
    for read in (src.cpu_c, src.throttled, src.memory_free_gb, src.disk_errors, src.cpu_times, src.boot_time,
                 src.boot_id, src.clock_synced_at, lambda: src.port("enp3s0")):
        with pytest.raises((OSError, ValueError)):
            read()


def _udisks(bus="", **changes):
    ata = dict({"SmartEnabled": True, "SmartUpdated": 5, "SmartTemperature": 334.15, "SmartFailing": False,
                "SmartNumBadSectors": 0}, **changes)
    return {"org.freedesktop.UDisks2.Drive": {"ConnectionBus": {"type": "s", "data": bus}},
            "org.freedesktop.UDisks2.Drive.Ata": {k: {"type": "x", "data": v} for k, v in ata.items()}}


def test_smart_is_read_from_the_built_in_drive():
    doc = {"data": [{"/a": _udisks(bus="usb", SmartFailing=True), "/b": _udisks(), "/block": {}}]}
    got = pcdiag.parse_smart(doc)
    assert round(got["temperature_c"]) == 61 and got["failing"] is False and got["bad_sectors"] == 0
    assert pcdiag.parse_smart({"data": [{"/b": _udisks(SmartTemperature=0.0, SmartNumBadSectors=-1)}]}) == {
        "temperature_c": None, "failing": False, "bad_sectors": None, "updated": 5}
    for drives in ({}, {"/b": _udisks(SmartEnabled=False)}, {"/b": _udisks(SmartUpdated=0)}):
        with pytest.raises(ValueError):
            pcdiag.parse_smart({"data": [drives]})


# -- the server --------------------------------------------------------------
@pytest.mark.parametrize("with_pc", [True, False])
def test_api_state_carries_pc_beside_calling_even_with_the_core_dead(tmp_path, with_pc):
    config = load(tmp_path, raw_config(tmp_path))
    station = Station(config, parse(config, ROOT))
    eng = engine.Engine(config, hooks=station.hooks())
    station.attach_engine(eng)  # the core is never started: "dead"
    world = World(tmp_path)
    world.sample()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(eng, station, "127.0.0.1", 1,
                                                                    world.pc if with_pc else None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
        conn.request("GET", "/api/state")
        doc = json.loads(conn.getresponse().read())
        conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        station.close()
    assert doc["calling"] == {"core": "dead"}
    assert ("pc" in doc) is with_pc
    if with_pc:
        assert doc["pc"]["items"]["cpu_c"]["value"] == 57


def test_the_thread_runs_and_stops_cleanly(tmp_path):
    pc = pcdiag.PcDiag(tmp_path, tmp_path, sources=Fake(None))
    pc.start()
    deadline = time.monotonic() + 5
    while "items" not in pc.public() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert "items" in pc.public()
    pc.stop()
    assert not pc.thread.is_alive()
    assert json.loads((tmp_path / "pc.json").read_text(encoding="utf-8"))["clean"] is True
    pcdiag.PcDiag(tmp_path, tmp_path, sources=Fake(None)).stop()  # never started: no error
