"""The station PC's own health, for the PC tab (docs/plans/PC-DIAG-PLAN.md): heat, SSD, memory, network, power.

It only watches. It runs on a thread of its own and nothing in the station waits for it, so a slow or hung read cannot
delay an AGV; the page then says "tidak terbaca". Every reading is taken without sudo and may fail alone: it becomes
None, never an old or a guessed value.
"""
import csv
import json
import os
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

from . import persist

SAMPLE_S = 5.0
STALE_S = 30.0
SMART_S = 60.0
SMART_TIMEOUT_S = 2.0
SMART_OLD_S = 2 * 3600.0  # UDisks reads the SSD every 10 minutes; a reading this old is no reading
AVERAGE_S = 60.0
ALERT_HOLD_S = 60.0  # a red line stays this long after its cause ends, so that it does not flicker on Operasi
ROW_S = 600.0
CUTS_DAYS = 30

CPU_WARN_C, CPU_BAD_C = 85.0, 95.0
SSD_WARN_C, SSD_BAD_C = 65.0, 70.0
THROTTLE_RECENT_S = 3600.0
DISK_WARN_PCT, DISK_BAD_PCT = 80.0, 90.0
MEMORY_WARN_GB, MEMORY_BAD_GB = 1.0, 0.5
CLOCK_OLD_S = 2 * 3600.0  # timesyncd may go 34 minutes between two good checks
SWITCH_PORT = "enp3s0"
WINDOWS_PORT = "enp2s0"
LINK_MBPS = 1000

ALERTS = {  # one red line on the page: "Panggil teknisi: " and these
    "hot": "PC stasiun terlalu panas",
    "full": "Disk PC stasiun penuh",
    "read_only": "Disk PC stasiun tidak bisa ditulis",
    "ssd": "SSD PC stasiun rusak",
}
COLUMNS = ["time", "cpu_c", "cpu_highest_c", "ssd_c", "cpu_pct", "memory_free_gb", "disk_pct", "throttled"]


def level(value, warn, bad):
    """Higher is worse."""
    if value is None:
        return "unknown"
    return "bad" if value >= bad else "warn" if value >= warn else "ok"


class Sources:
    """The raw readings. `root` is / except in tests. A reading that cannot be had raises."""

    def __init__(self, data_dir, root="/"):
        self.data_dir = data_dir
        self.root = Path(root)

    def _text(self, path):
        return (self.root / path).read_text(encoding="utf-8").strip()

    def boot_id(self):
        return self._text("proc/sys/kernel/random/boot_id")

    def boot_time(self):
        for line in self._text("proc/stat").splitlines():
            if line.startswith("btime "):
                return datetime.fromtimestamp(int(line.split()[1]))
        raise ValueError("no btime")

    def cpu_c(self):
        for chip in sorted((self.root / "sys/class/hwmon").iterdir()):
            if (chip / "name").read_text(encoding="utf-8").strip() != "coretemp":
                continue
            for label in sorted(chip.glob("temp*_label")):
                if label.read_text(encoding="utf-8").startswith("Package"):
                    value = label.with_name(label.name.replace("_label", "_input")).read_text(encoding="utf-8")
                    return int(value) / 1000
        raise ValueError("no CPU sensor")

    def throttled(self):
        return int(self._text("sys/devices/system/cpu/cpu0/thermal_throttle/package_throttle_count"))

    def cpu_times(self):
        """(busy, total) since boot."""
        fields = [int(x) for x in self._text("proc/stat").splitlines()[0].split()[1:9]]
        return sum(fields) - fields[3] - fields[4], sum(fields)

    def memory_free_gb(self):
        for line in self._text("proc/meminfo").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024 ** 2
        raise ValueError("no MemAvailable")

    def disk(self):
        """(percent used as df counts it, GB free, read only)."""
        stat = os.statvfs(self.data_dir)
        used = stat.f_blocks - stat.f_bfree
        return (100 * used / (used + stat.f_bavail), stat.f_bavail * stat.f_frsize / 1024 ** 3,
                bool(stat.f_flag & os.ST_RDONLY))

    def disk_errors(self):
        counts = list((self.root / "sys/fs/ext4").glob("*/errors_count"))
        if not counts:
            raise ValueError("no ext4 file system")
        return sum(int(path.read_text(encoding="utf-8")) for path in counts)

    def port(self, name):
        """(is up, Mb/s or None)."""
        up = self._text(f"sys/class/net/{name}/operstate") == "up"
        try:
            speed = int(self._text(f"sys/class/net/{name}/speed"))
        except (OSError, ValueError):
            speed = -1  # a port that is down refuses the read
        return up, speed if up and speed > 0 else None

    def clock_synced_at(self):
        """Wall time (seconds) of the last good time check."""
        return (self.root / "run/systemd/timesync/synchronized").stat().st_mtime

    def smart(self):
        """UDisks' last reading of the built-in SSD: {temperature_c, failing, bad_sectors, updated}."""
        reply = subprocess.run(
            ["busctl", "--system", "--json=short", "call", "org.freedesktop.UDisks2", "/org/freedesktop/UDisks2",
             "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"],
            capture_output=True, timeout=SMART_TIMEOUT_S, check=True, stdin=subprocess.DEVNULL)
        return parse_smart(json.loads(reply.stdout))


def parse_smart(doc):
    for path, interfaces in sorted(doc["data"][0].items()):
        ata = interfaces.get("org.freedesktop.UDisks2.Drive.Ata")
        drive = interfaces.get("org.freedesktop.UDisks2.Drive", {})
        if not ata or drive.get("ConnectionBus", {}).get("data") == "usb":
            continue
        value = {key: field["data"] for key, field in ata.items()}
        if not value["SmartEnabled"] or not value["SmartUpdated"]:
            raise ValueError("SMART is off or was never read")
        kelvin = value["SmartTemperature"]
        sectors = value["SmartNumBadSectors"]
        return {"temperature_c": kelvin - 273.15 if kelvin > 0 else None, "failing": value["SmartFailing"],
                "bad_sectors": sectors if sectors >= 0 else None, "updated": value["SmartUpdated"]}
    raise ValueError("no SATA drive")


def _parse_saved(doc):
    if not isinstance(doc["boot_id"], str) or not isinstance(doc["clean"], bool):
        raise ValueError("bad pc.json")
    return {"boot_id": doc["boot_id"], "clean": doc["clean"], "cuts": [datetime.fromisoformat(t) for t in doc["cuts"]]}


class PcDiag:
    def __init__(self, state_dir, log_dir, sources=None, clock=time.monotonic, wall=datetime.now):
        self.path = Path(state_dir) / "pc.json"
        self.log_dir = Path(log_dir)
        self.sources = sources or Sources(state_dir)
        self.clock, self.wall = clock, wall
        self.since = wall()
        self.stopping = threading.Event()
        self.thread = None
        self._latest = (None, None)
        self._problems = set()
        self._saved = None
        self._temps = deque()  # (t, CPU temperature) of the last minute
        self._highest = {"cpu": None, "ssd": None}
        self._row_highest = None
        self._times = None
        self._throttle = (None, None)  # (count, when it last rose)
        self._smart, self._next_smart = None, 0.0
        self._alert_until = {}
        self._next_row = clock() + AVERAGE_S

    # -- life ----------------------------------------------------------------
    def start(self):
        self.thread = threading.Thread(target=self._run, name="pc-diag", daemon=True)
        self.thread.start()

    def stop(self):
        """Clean exit: the next start does not count a power cut. Never raises."""
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=SMART_TIMEOUT_S + 1)
        if self._saved:
            self._saved["clean"] = True
            self._try("save", self._save)

    def _run(self):
        self._try("power cuts", self.begin)
        while True:
            self._try("sample", self.sample)
            if self.stopping.wait(SAMPLE_S):
                return

    def _try(self, name, read, *args):
        try:
            value = read(*args)
            self._problems.discard(name)
            return value
        except Exception as error:  # nothing depends on this thread, and one bad reading must not stop the others
            if name not in self._problems:
                self._problems.add(name)
                print(f"pc-diag: {name}: {error!r}", flush=True)
            return None

    # -- sudden power-offs ---------------------------------------------------
    def begin(self):
        """A new boot without a clean stop of the station before it: the power went."""
        boot = self.sources.boot_id()
        saved, _problem = persist.load_json(self.path, _parse_saved)
        now = self.wall()
        cuts = saved["cuts"] if saved else []
        if saved and saved["boot_id"] != boot and not saved["clean"]:
            cuts.append(now)
        self._saved = {"boot_id": boot, "clean": False,
                       "cuts": [t for t in cuts if now - t < timedelta(days=CUTS_DAYS)]}
        self._save()

    def _save(self):
        persist.save_json(self.path, dict(self._saved, cuts=[t.isoformat(timespec="seconds")
                                                             for t in self._saved["cuts"]]))

    # -- one sample ----------------------------------------------------------
    def sample(self):
        now, src = self.clock(), self.sources
        cpu_now = self._try("CPU temperature", src.cpu_c)
        cpu = self._average(now, cpu_now)
        if now >= self._next_smart:
            self._next_smart = now + SMART_S
            self._smart = self._try("SSD", src.smart)
        smart = self._smart
        if smart and self.wall().timestamp() - smart["updated"] > SMART_OLD_S:
            smart = None
        ssd = smart["temperature_c"] if smart else None
        for name, value in (("cpu", cpu_now), ("ssd", ssd)):
            self._highest[name] = _highest(self._highest[name], value)
        self._row_highest = _highest(self._row_highest, cpu_now)
        throttled, recent = self._throttled(now, self._try("throttle count", src.throttled))
        used, free, read_only = self._try("disk", src.disk) or (None, None, None)
        errors = self._try("disk errors", src.disk_errors)
        memory = self._try("memory", src.memory_free_gb)
        boot = self._try("boot time", src.boot_time)
        cpu_level = level(cpu, CPU_WARN_C, CPU_BAD_C)
        ssd_level = level(ssd, SSD_WARN_C, SSD_BAD_C)
        disk_level = level(used, DISK_WARN_PCT, DISK_BAD_PCT)
        items = {
            "cpu_c": {"value": _round(cpu), "highest": _round(self._highest["cpu"]), "limit": CPU_BAD_C,
                      "level": cpu_level},
            "ssd_c": {"value": _round(ssd), "highest": _round(self._highest["ssd"]), "limit": SSD_BAD_C,
                      "level": ssd_level},
            "throttled": {"value": throttled,
                          "level": "unknown" if throttled is None else "warn" if recent else "ok"},
            "disk": {"value": _round(used), "free_gb": _round(free), "level": disk_level},
            "writable": {"value": None if read_only is None else not read_only, "errors": errors,
                         "level": "unknown" if read_only is None else "bad" if read_only or errors else "ok"},
            "ssd_ok": {"value": not smart["failing"] if smart else None,
                       "level": "unknown" if not smart else "bad" if smart["failing"] else "ok"},
            "bad_sectors": {"value": smart["bad_sectors"] if smart else None,
                            "level": level(smart["bad_sectors"] if smart else None, 1, float("inf"))},
            "cpu_pct": {"value": self._cpu_pct(), "level": "ok"},
            "memory": {"value": None if memory is None else round(memory, 1),
                       "level": "unknown" if memory is None else "bad" if memory < MEMORY_BAD_GB
                       else "warn" if memory < MEMORY_WARN_GB else "ok"},
            "switch": self._port(SWITCH_PORT, matters=True),
            "windows": self._port(WINDOWS_PORT, matters=False),
            "clock": self._clock(boot),
            "boot": {"value": _stamp(boot), "level": "ok"},
            "cuts": {"value": self._cuts(), "level": "ok"},
            "station": {"value": _stamp(self.since), "level": "ok"},
        }
        for item in items.values():
            if item["value"] is None:
                item["level"] = "unknown"
        alerts = self._alerts(now, {"hot": "bad" in (cpu_level, ssd_level), "full": disk_level == "bad",
                                    "read_only": bool(read_only), "ssd": bool(smart and smart["failing"])})
        self._latest = (now, {"items": items, "alerts": alerts})
        if now >= self._next_row:
            self._next_row = now + ROW_S
            self._try("history file", self._write_row, items)
            self._row_highest = None

    def _average(self, now, value):
        if value is None:
            self._temps.clear()
            return None
        self._temps.append((now, value))
        while now - self._temps[0][0] >= AVERAGE_S:
            self._temps.popleft()
        return sum(v for _t, v in self._temps) / len(self._temps)

    def _throttled(self, now, count):
        if count is None:
            return None, False
        last, rose = self._throttle
        if last is not None and count > last:
            rose = now
        self._throttle = (count, rose)
        return count, rose is not None and now - rose < THROTTLE_RECENT_S

    def _cpu_pct(self):
        times, self._times = self._times, self._try("CPU load", self.sources.cpu_times)
        if times is None or self._times is None or self._times[1] <= times[1]:
            return None
        return round(100 * (self._times[0] - times[0]) / (self._times[1] - times[1]))

    def _port(self, name, matters):
        up, mbps = self._try(f"port {name}", self.sources.port, name) or (None, None)
        if not matters or up is None:
            grade = "ok"
        else:
            grade = "bad" if not up else "warn" if mbps is not None and mbps < LINK_MBPS else "ok"
        return {"value": up, "mbps": mbps, "level": grade}

    def _clock(self, boot):
        """Amber when the last good check is too old, or there has been none since a boot that long ago."""
        now = self.wall()
        try:
            last = self.sources.clock_synced_at()
        except FileNotFoundError:
            if boot is None:
                return {"value": None, "level": "unknown"}
            return {"value": False, "level": "warn" if (now - boot).total_seconds() > CLOCK_OLD_S else "ok"}
        except OSError:
            return {"value": None, "level": "unknown"}
        fresh = now.timestamp() - last <= CLOCK_OLD_S
        return {"value": fresh, "level": "ok" if fresh else "warn"}

    def _cuts(self):
        if not self._saved:
            return None
        now = self.wall()
        return sum(now - t < timedelta(days=CUTS_DAYS) for t in self._saved["cuts"])

    def _alerts(self, now, causes):
        for key, on in causes.items():
            if on:
                self._alert_until[key] = now + ALERT_HOLD_S
        return [text for key, text in ALERTS.items() if now < self._alert_until.get(key, now)]

    def _write_row(self, items):
        now = self.wall()
        path = self.log_dir / f"pc-{now:%Y-%m}.csv"
        persist.repair_tail(path)
        with open(path, "a", encoding="utf-8", newline="") as file:
            out = csv.writer(file)
            if file.tell() == 0:
                out.writerow(COLUMNS)
            out.writerow([_stamp(now), items["cpu_c"]["value"], _round(self._row_highest), items["ssd_c"]["value"],
                          items["cpu_pct"]["value"], items["memory"]["value"], items["disk"]["value"],
                          items["throttled"]["value"]])

    # -- for the page --------------------------------------------------------
    def public(self):
        """The `pc` key of /api/state. Stale when the last sample is too old to be shown as now."""
        t, doc = self._latest
        if t is None or self.clock() - t > STALE_S:
            return {"stale": True}
        return doc


def _highest(a, b):
    return b if a is None else a if b is None else max(a, b)


def _round(value):
    return None if value is None else round(value)


def _stamp(when):
    return None if when is None else when.isoformat(timespec="seconds")
