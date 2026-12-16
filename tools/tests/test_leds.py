"""S6: the LED driver, against the simulator with writes allowed. Nothing here can reach a real module."""
import json
import signal
import socket
import subprocess
import sys
import time

import pytest

import engine
from helpers import ROOT, load, raw_config, start_sims, wait_until
from station import config as sc
from station import leds as led_logic
from station.core import Station
from station_rig import press_event

MRU1_CH, MRU2_CH = 0, 6


class LedRig:
    def __init__(self, tmp_path, *, saved=None, before_start=None, writes=True, doc=None):
        self.tmp_path = tmp_path
        self.doc = doc or raw_config(tmp_path, leds=writes)
        self.doc["calling"]["leds"].update(blink_on_s=0.5, blink_off_s=0.5)
        self.config = load(tmp_path, self.doc)
        self.sims = start_sims(self.config, allow_writes=writes)
        self.sim = self.sims[self.config["modules"][0]["ip"]]
        self.ip = self.config["modules"][0]["ip"]
        if saved:
            state = tmp_path / "state"
            state.mkdir(exist_ok=True)
            (state / "calls.json").write_text(json.dumps(saved), encoding="utf-8")
        if before_start:
            before_start(self)
        self.start()

    def start(self):
        self.cc = sc.parse(self.config, ROOT)
        self.station = Station(self.config, self.cc)
        self.engine = engine.Engine(self.config, hooks=self.station.hooks())
        self.station.attach_engine(self.engine)
        self.engine.start()
        self.station.start()
        self.wait_online()

    def wait_online(self):
        wait_until(lambda: all(p.state["online"] for p in self.engine.pollers), what="modules online")

    def poller(self):
        return self.engine.pollers[0]

    def writer(self):
        return self.station.writers[self.ip]

    def machine(self, name="MRU1"):
        return self.station.snapshot["machines"][name]

    def writes(self, channel=None):
        return [(ch, on) for ch, on, _ in self.sim.writes() if channel is None or ch == channel]

    def stop_station(self):
        self.station.stop()
        for poller in self.engine.pollers:
            poller.stop()
            poller.join(2)

    def close(self):
        self.stop_station()
        for sim in self.sims.values():
            sim.stop()

    def log_events(self):
        path = self.tmp_path / "logs" / "station.log"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def saved_call(state="TO_MACHINE", machine="MRU1"):
    return {
        "schema": 1, "next_seq": 2, "recent": [], "recent_order_ids": [], "next_banner_id": 1, "banners": [],
        "calls": [{"seq": 1, "machine": machine, "type": "A", "agv": "agv1", "state": state,
                   "order_id": f"{machine}-20261105T081530", "shown": True, "cancelling": False, "adopted": False,
                   "requeues": 0, "send_stop": None, "pressed_at": "", "note": ""}],
    }


@pytest.fixture
def rig(tmp_path):
    instance = LedRig(tmp_path)
    yield instance
    instance.close()


def test_write_flag_off_never_imports_dio_write(tmp_path):
    script = (
        "import sys; sys.path[:0] = [r'%s', r'%s/tools/tests']\n"
        "from pathlib import Path\n"
        "from station_rig import Rig\n"
        "rig = Rig(Path(r'%s'))\n"
        "assert 'station.dio_write' not in sys.modules\n"
        "rig.close()\n"
    ) % (ROOT, ROOT, tmp_path)
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


def test_write_flag_off_sends_only_fc01_fc02(tmp_path):
    instance = LedRig(tmp_path, writes=False)
    try:
        instance.station.put(press_event("MRU1", "A"))
        wait_until(lambda: instance.station.calls.open_for("MRU1"), what="the call")
        time.sleep(0.3)
        assert instance.sim.forbidden() == [] and instance.writes() == []
        assert instance.machine()["led_intent"] == "blink" and instance.machine()["led_state"] == "writes_off"
        assert instance.station.hooks()[instance.ip].get("between_cycles") is None
    finally:
        instance.close()


@pytest.mark.parametrize("channel", [c for c in range(8) if c not in (0, 6)])
def test_only_a_modules_mapped_outputs_can_be_written(channel):
    from station.dio_write import CoilWriter, write_coil

    left, right = socket.socketpair()
    left.settimeout(0.2)  # without the guard this would wait for a reply: fail, don't hang
    for beyond_the_leds in (12, 13):
        with pytest.raises(ValueError):
            write_coil(left, 1, beyond_the_leds, True)
    writer = CoilWriter("127.0.0.1", {0: "MRU1", 6: "MRU2"}, ".", 1, 1, time.monotonic)
    with pytest.raises(ValueError):
        writer._write(left, 1, channel, True)
    right.settimeout(0.05)
    with pytest.raises(TimeoutError):
        right.recv(1)  # nothing reached the wire
    left.close()
    right.close()


def test_a_module_writes_only_its_own_mapped_channels():
    from station.dio_write import CoilWriter

    left, right = socket.socketpair()
    writer = CoilWriter("127.0.0.1", {0: "MRU1"}, ".", 1, 1, time.monotonic)
    with pytest.raises(ValueError):
        writer._write(left, 1, 6, True)  # 6 is a legal channel, but not mapped on this module
    left.close()
    right.close()


def test_frame_matches_protocol_md():
    from station.dio_write import write_coil

    left, right = socket.socketpair()
    frame = bytes.fromhex("00 01 00 00 00 06 01 05 00 06 FF 00")
    right.settimeout(2)

    def echo():
        data = right.recv(64)
        right.sendall(data)
        return data

    import threading

    seen = []
    thread = threading.Thread(target=lambda: seen.append(echo()))
    thread.start()
    write_coil(left, 1, 6, True)
    thread.join(2)
    assert seen[0] == frame
    left.close()
    right.close()


def test_blink_timing_and_phase():
    assert led_logic.desired("blink", 100.0, 1.0, 1.0) is True
    assert led_logic.desired("blink", 100.99, 1.0, 1.0) is True
    assert led_logic.desired("blink", 101.0, 1.0, 1.0) is False
    assert led_logic.desired("blink", 102.0, 1.0, 1.0) is True
    assert led_logic.desired("solid", 101.0, 1.0, 1.0) is True
    assert led_logic.desired("off", 100.0, 1.0, 1.0) is False


def test_blinking_leds_share_one_phase(rig):
    rig.station.put(press_event("MRU1", "A", rise=1))
    rig.station.put(press_event("MRU2", "A", rise=2))
    wait_until(lambda: len(rig.writes(MRU1_CH)) >= 4 and len(rig.writes(MRU2_CH)) >= 4, what="blinking")
    assert [on for _, on in rig.writes(MRU1_CH)][:4] == [on for _, on in rig.writes(MRU2_CH)][:4]


def test_only_changes_write(rig):
    wait_until(lambda: len(rig.writes()) == 2, what="the forced writes")
    time.sleep(0.4)
    assert sorted(rig.writes()) == [(MRU1_CH, False), (MRU2_CH, False)]


def test_forced_write_each_session(rig):
    wait_until(lambda: len(rig.writes()) == 2, what="the forced writes")
    rig.sim.drop()
    wait_until(lambda: not rig.poller().state["online"], what="offline")
    rig.sim.restore()
    rig.wait_online()
    wait_until(lambda: len(rig.writes()) == 4, what="a second forced write")


def test_output_on_at_start_is_corrected(tmp_path):
    instance = LedRig(tmp_path, before_start=lambda r: r.sim.set_do(MRU1_CH, True))
    try:
        wait_until(lambda: instance.sim.do[MRU1_CH] is False, what="the correction")
        assert any(e["event"] == "led_forced" and e["channel"] == MRU1_CH for e in instance.log_events())
    finally:
        instance.close()


def test_module_reboot_reasserts(tmp_path):
    instance = LedRig(tmp_path, saved=saved_call())
    try:
        wait_until(lambda: instance.sim.do[MRU1_CH] is True, what="the LED on")
        instance.sim.reboot()
        assert instance.sim.do[MRU1_CH] is False
        wait_until(lambda: instance.sim.do[MRU1_CH] is True, what="the LED on again")
    finally:
        instance.close()


def test_restart_mid_call_never_flashes_off(tmp_path):
    instance = LedRig(tmp_path, saved=saved_call(), before_start=lambda r: r.sim.set_do(MRU1_CH, True))
    try:
        wait_until(lambda: instance.writes(MRU1_CH), what="the forced write")
        time.sleep(0.2)
        assert instance.writes(MRU1_CH) == [(MRU1_CH, True)]
        assert instance.sim.do[MRU1_CH] is True
    finally:
        instance.close()


def _start_app(tmp_path, doc, *, extra=""):
    doc["port"] = 0
    path = tmp_path / "app-config.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    code = (
        "import sys, threading, _thread\n"
        "sys.path.insert(0, r'%s')\n"
        "sys.argv = ['app.py', r'%s']\n"
        "%s\n"
        "import app\n"
        "app.main()\n"
    ) % (ROOT, path, extra)
    # Windows: a group of its own, so CTRL_BREAK_EVENT reaches only the app.
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" else {}
    return subprocess.Popen([sys.executable, "-u", "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, cwd=ROOT, **group)


# Every way a person or the system stops the station, except a kill, which cannot be caught (the next test).
STOPS = ["ctrl_c", "ctrl_break"] if sys.platform == "win32" else ["ctrl_c", "sigterm", "sighup"]
STOP_SIGNALS = {"ctrl_break": "CTRL_BREAK_EVENT", "sigterm": "SIGTERM", "sighup": "SIGHUP"}


@pytest.mark.parametrize("how", STOPS)
def test_clean_exit_turns_off(tmp_path, how):
    doc = raw_config(tmp_path, leds=True)
    config = load(tmp_path, doc)
    sims = start_sims(config, allow_writes=True)
    sim = sims[config["modules"][0]["ip"]]
    state = tmp_path / "state"
    state.mkdir()
    (state / "calls.json").write_text(json.dumps(saved_call()), encoding="utf-8")
    extra = "threading.Timer(2.0, _thread.interrupt_main).start()" if how == "ctrl_c" else ""
    process = _start_app(tmp_path, doc, extra=extra)
    try:
        wait_until(lambda: sim.do[MRU1_CH] is True, what="the LED on")
        if how in STOP_SIGNALS:
            process.send_signal(getattr(signal, STOP_SIGNALS[how]))
        process.wait(10)
        assert sim.do[MRU1_CH] is False
        log = (tmp_path / "logs" / "station.log").read_text(encoding="utf-8")
        assert '"event": "stop"' in log and '"leds": "off"' in log
    finally:
        if process.poll() is None:
            process.kill()
        process.stdout.close()
        for item in sims.values():
            item.stop()


def test_kill_leaves_output_and_next_start_corrects(tmp_path):
    doc = raw_config(tmp_path, leds=True)
    config = load(tmp_path, doc)
    sims = start_sims(config, allow_writes=True)
    ip = config["modules"][0]["ip"]
    sim = sims[ip]
    state = tmp_path / "state"
    state.mkdir()
    (state / "calls.json").write_text(json.dumps(saved_call()), encoding="utf-8")
    process = _start_app(tmp_path, doc)
    wait_until(lambda: sim.do[MRU1_CH] is True, what="the LED on")
    process.kill()
    process.wait(5)
    process.stdout.close()
    time.sleep(0.3)
    assert sim.do[MRU1_CH] is True  # nothing can run on a kill
    (state / "calls.json").unlink()
    for item in sims.values():
        item.stop()
    instance = LedRig(tmp_path, doc=doc, before_start=lambda r: r.sim.set_do(MRU1_CH, True))
    try:
        wait_until(lambda: instance.sim.do[MRU1_CH] is False, what="the correction")
    finally:
        instance.close()


def test_readback_mismatch_reasserts_then_flags(tmp_path):
    instance = LedRig(tmp_path, saved=saved_call(), before_start=lambda r: r.sim.stuck_coil(MRU1_CH))
    try:
        wait_until(lambda: instance.machine()["led_state"] == "mismatch", what="LED_MISMATCH")
        assert len(instance.writes(MRU1_CH)) == 4  # the first write and three re-asserts
        time.sleep(0.3)
        assert len(instance.writes(MRU1_CH)) == 4
        assert "LED_MISMATCH" in " ".join(instance.station.snapshot["alerts"])
    finally:
        instance.close()


def test_bad_echo_counts_and_module_stays_online(tmp_path):
    instance = LedRig(tmp_path, before_start=lambda r: r.sim.fail_write("bad_echo", 1))
    try:
        wait_until(lambda: len(instance.writes(MRU1_CH)) >= 2, what="the retry")
        assert instance.poller().state["online"] and instance.sim.connections_total == 1
        assert instance.writer().stopped is False and instance.writer().failures == 0
        assert any(e["event"] == "led_write_fail" for e in instance.log_events())
    finally:
        instance.close()


@pytest.mark.parametrize("mode", ["bad_echo", "exception", "no_reply"])
def test_three_failures_stop_writer_reads_continue(tmp_path, mode):
    instance = LedRig(tmp_path, before_start=lambda r: r.sim.fail_write(mode, 3))
    try:
        wait_until(lambda: instance.writer().stopped, timeout=10, what="WRITER_STOPPED")
        time.sleep(engine.RETRY_S + 0.3)  # a socket failure also drops the module once. A press in that gap is unseen, rightly
        instance.wait_online()
        wait_until(lambda: instance.machine()["led_state"] == "stopped", what="the screen to show it")
        before = len(instance.sim.writes())
        name = instance.config["modules"][0]["di"].index("MRU1.A")
        instance.sim.press(name, 0.3)
        wait_until(lambda: instance.station.calls.open_for("MRU1"), what="the press still working")
        time.sleep(0.2)
        assert len(instance.sim.writes()) == before
        assert "WRITER_STOPPED" in " ".join(instance.station.snapshot["alerts"])
        assert any(e["event"] == "writer_stopped" for e in instance.log_events())
    finally:
        instance.close()


def test_unmapped_output_on_warns_never_written(tmp_path):
    instance = LedRig(tmp_path, before_start=lambda r: r.sim.set_do(3, True))
    try:
        wait_until(lambda: "output tanpa mapping menyala: DO3" in " ".join(instance.station.snapshot["alerts"]), what="the warning")
        assert instance.writes(3) == [] and instance.sim.do[3] is True
        assert sum(e["event"] == "unmapped_do_on" for e in instance.log_events()) == 1
    finally:
        instance.close()


def test_offline_led_is_unknown(rig):
    wait_until(lambda: rig.machine()["led_read"] is False, what="a read")
    rig.sim.drop()
    wait_until(lambda: rig.machine()["led_state"] == "unknown", what="unknown")
    assert rig.machine()["led_read"] is None and rig.machine()["module_online"] is False


def test_cycle_count_saved(tmp_path):
    instance = LedRig(tmp_path)
    instance.station.put(press_event("MRU1", "A"))
    wait_until(lambda: instance.writer().cycles[MRU1_CH] >= 2, what="two blinks")
    instance.close()
    path = tmp_path / "state" / "led_cycles.json"
    first = json.loads(path.read_text(encoding="utf-8"))["MRU1"]
    assert first >= 2
    # The call is still open in the saved list: the count carries on from the last run.
    again = LedRig(tmp_path)
    try:
        assert again.machine()["led_cycles"] >= first
    finally:
        again.close()
    assert json.loads(path.read_text(encoding="utf-8"))["MRU1"] >= first


def test_led_follows_contract_table_through_a_trip(tmp_path):
    from test_end_to_end import World

    world = World(tmp_path, leds=True)
    try:
        expected = {"TO_PICKUP": "blink", "AT_PICKUP": "solid", "TO_MACHINE": "solid", "AT_RELEASE": "off",
                    "TURNING": "off", "AT_ATTACH": "off", "RETURNING": "off"}
        sim = world.sims[world.config["modules"][1]["ip"]]
        channel = world.config["modules"][1]["do"].index("MRU3.LED")

        def machine():
            return world.station.snapshot["machines"]["MRU3"]

        def stage(name):
            if name == "CLOSED":
                return
            world.wait_state("MRU3", name)
            wait_until(lambda: machine()["led_intent"] == expected[name], what=f"LED at {name}")
            if name == "TO_MACHINE":
                wait_until(lambda: sim.do[channel] is True, what="solid on")
            elif expected[name] == "off":
                wait_until(lambda: sim.do[channel] is False, what="off")

        world.press("MRU3", "C")
        wait_until(lambda: world.agv.order_id, what="acceptance")
        world.agv.run_trip(stage)
        world.wait_closed("MRU3")
        wait_until(lambda: machine()["led_intent"] == "off" and sim.do[channel] is False, what="off at the end")
    finally:
        world.close()


def test_cycle_time_with_writes(tmp_path):
    instance = LedRig(tmp_path, saved=saved_call("QUEUED"))
    try:
        wait_until(lambda: len(instance.writes(MRU1_CH)) >= 2, what="blink writes")
        wait_until(lambda: "cycle_s" in instance.poller().state, what="a measured cycle")
        assert instance.poller().state["cycle_s"] < 0.5
    finally:
        instance.close()


def test_real_address_without_approval_file_refuses(tmp_path):
    from station.dio_write import APPROVAL_FILE, CoilWriter

    with pytest.raises(sc.WriteNotApproved):
        CoilWriter("192.168.2.10", {0: "MRU1"}, tmp_path, 1, 1, time.monotonic)
    (tmp_path / APPROVAL_FILE).write_text("{}", encoding="utf-8")
    CoilWriter("192.168.2.10", {0: "MRU1"}, tmp_path, 1, 1, time.monotonic)  # constructing connects to nothing


def test_station_on_a_real_address_refuses_before_any_poller(tmp_path):
    doc = raw_config(tmp_path, leds=True, ips=("192.168.2.10", "192.168.2.11"))
    config = load(tmp_path, doc)
    with pytest.raises(sc.WriteNotApproved):
        Station(config, sc.parse(config, ROOT))


def test_writer_bug_stops_writer_and_polling_continues(tmp_path):
    instance = LedRig(tmp_path)
    try:
        def explode(*_):
            raise RuntimeError("deliberate bug")

        instance.writer()._cycle = explode
        wait_until(lambda: instance.writer().stopped, what="the writer to stop")
        assert instance.poller().is_alive()
        count = instance.sim.connections_total
        time.sleep(0.3)
        assert instance.poller().state["online"] and instance.sim.connections_total == count
        assert instance.machine()["led_state"] == "stopped"
    finally:
        instance.close()


def test_a_reading_from_before_the_stop_never_proves_the_leds_off():
    """The LED was written on just after the newest reading: that reading says off, and the output is on."""
    from types import SimpleNamespace

    from station.core import Station

    off, on = ({"online": True, "do": [value] * 16} for value in (False, True))
    poller = SimpleNamespace(state=off)
    station = SimpleNamespace(
        writers={"ip": SimpleNamespace(allowed={0: "MRU1"}, set_intents=lambda intents: None)},
        engine=SimpleNamespace(modules=[{"ip": "ip"}], pollers=[poller]), cc=SimpleNamespace(leds={"ip": {0: "MRU1"}}))
    station._leds_read_off = lambda old: Station._leds_read_off(station, old)
    assert Station._all_leds_off(station, 0.1) == "not confirmed"
    assert not Station._leds_read_off(station, [off])
    poller.state = on
    assert not Station._leds_read_off(station, [off])
    poller.state = dict(off)
    assert Station._leds_read_off(station, [off])
