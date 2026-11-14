"""Walks the BTU9-16 buttons on the two 32 DI modules, reading them directly. Only reads inputs (FC02): it cannot
change a module. BTU17-24 have their own tools: tools/btu_button_log.py and tools/btu_button_check.py.

Run, with the station app STOPPED (it reads .41 and .42 too, and a module takes one client):
    python3.11 tools/btu9_16_button_log.py
With the station running, use tools/btu9_16_button_check.py instead: it reads the same inputs through the station.

Press every button in order: BTU9 A B C E F G, then BTU10, up to BTU16. One at a time, each about half a second.
Stops when all 48 are seen, at 10 minutes, or on Ctrl+C. Saves btu9-16-buttons-<date>-<time>.txt in the project folder.

Three modes:
- CONFIG (config.json names all 48, as it does since 2026-11-13): checks config.json, as tools/btu_button_log.py
  does for BTU17-24.
- SHEET (config.json names no BTU9-16 button): checks the owner's I/O sheet of 2026-11-13, below. On a PASS the
  file ends with the "di" maps to paste into config.json.
- LEARN (--learn): each new input that comes on is given the next button of the walk, and the file ends with the
  "di" maps it found. A wrong walk gives a wrong map, so read the table.

The sheet, which config.json now holds: on .41, BTU9 on DI 0-5, BTU10 on 8-D, BTU11 on 10-15, BTU12 on 18-1D (hex).
On .42, BTU13-16 the same. Each BTU's six inputs are the buttons A B C E F G in that order (owner, 2026-11-13).
"""
import argparse
import json
import signal
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from btu_button_log import MIN_ON_S, Press, Recorder, Refused, check_app_is_stopped, summary  # noqa: E402
from engine import FC_READ_INPUTS, MODBUS_PORT, load_config, read_bits  # noqa: E402
from station.config import TYPES  # noqa: E402

FULL_ROW = tuple(f"BTU{number}" for number in range(9, 17))
ROW = FULL_ROW  # the machines walked: all eight, or fewer after use_row (tools/btu14_16_button_log.py)
EXPECTED = tuple(f"{machine}.{kind}" for machine in ROW for kind in TYPES)
PREFIX = "btu9-16-buttons"
MODULES = ("192.168.2.41", "192.168.2.42")  # 2x 32 DI. 192.168.2.43 (16 DI unused, 12 DO for the LEDs) is not read
DI_COUNT = 32
BANKS = (0x00, 0x08, 0x10, 0x18)  # first input of each BTU on a module, from the sheet
DURATION_S = 600.0
POLL_S = 0.05
TIMEOUT_S = 1.0
RETRY_S = 1.0


class Walk:
    """What the module threads share: input names, learned or from the config, and the presses."""

    def __init__(self, recorder, names, learning):
        self.recorder = recorder
        self.names = dict(names)  # {(ip, channel): "BTU9.A"}
        self.learning = learning
        self.lock = threading.Lock()

    def name_of(self, ip, channel):
        with self.lock:
            return self.names.get((ip, channel), "")

    def seen(self):
        with self.lock:
            return {p.name for p in self.recorder.presses if p.name and p.on_s >= MIN_ON_S}

    def next_expected(self):
        seen = self.seen()
        return next((name for name in EXPECTED if name not in seen), "none, all seen")

    def finish(self, press):
        """A release. While learning, a long enough press on an input with no name gives it the next button."""
        learned = False
        with self.lock:
            if self.learning and not press.name and press.on_s >= MIN_ON_S:
                taken = set(self.names.values())
                name = next((n for n in EXPECTED if n not in taken), "")
                if name:
                    self.names[(press.ip, press.channel)] = press.name = name
                    learned = True
            self.recorder.presses.append(press)
        short = f", SHORT: under {MIN_ON_S} s, not counted" if press.on_s < MIN_ON_S else ""
        note = "  LEARNED" if learned else ""
        self.recorder.event(f"{press.ip} DI {press.channel:X} {press.name or '(unassigned)'} OFF after "
                            f"{press.on_s:.2f} s{short}{note}   next: {self.next_expected()}")


class ModuleLog(threading.Thread):
    def __init__(self, ip, count, walk, poll_s):
        super().__init__(name=f"log-{ip}", daemon=True)
        self.ip, self.count, self.walk, self.poll_s = ip, count, walk, poll_s
        self.stopping = False
        self.online = None
        self.open = {}
        self.blocked = set()
        self.before = None

    def run(self):
        while not self.stopping:
            try:
                self._read_until_failure()
            except (OSError, ValueError) as error:
                if self.online is not False:
                    self.online = False
                    self.walk.recorder.outages.append(self.ip)
                    self.walk.recorder.event(f"{self.ip} OFFLINE: {error}")
                self.close_open(time.monotonic())
                self.before = None
                time.sleep(RETRY_S)

    def _read_until_failure(self):
        with socket.create_connection((self.ip, MODBUS_PORT), timeout=TIMEOUT_S) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            transaction = 0
            while not self.stopping:
                transaction = (transaction + 1) & 0xFFFF
                bits = read_bits(sock, transaction, FC_READ_INPUTS, self.count)
                if not self.online:
                    self.online = True
                    self.walk.recorder.event(f"{self.ip} online")
                self._sample(bits, time.monotonic())
                time.sleep(self.poll_s)

    def _sample(self, bits, now):
        for channel, on in enumerate(bits):
            was_on = self.before[channel] if self.before else None
            if on == was_on:
                continue
            label = f"{self.ip} DI {channel:X} {self.walk.name_of(self.ip, channel) or '(unassigned)'}"
            if was_on is None:
                if on:  # the rise was never seen, so this can't count as a press, as on the station
                    self.blocked.add(channel)
                    self.walk.recorder.event(f"{label} ALREADY ON, not counted until it is released")
            elif on:
                self.open[channel] = Press(self.ip, channel, self.walk.name_of(self.ip, channel), now,
                                           datetime.now().strftime("%H:%M:%S.%f")[:-3])
                self.walk.recorder.event(f"{label} ON")
            elif channel in self.blocked:
                self.blocked.discard(channel)
                self.walk.recorder.event(f"{label} released")
            elif channel in self.open:
                self._close(channel, now)
        self.before = bits

    def _close(self, channel, now):
        press = self.open.pop(channel)
        press.on_s = now - press.start
        self.walk.finish(press)

    def close_open(self, now):
        for channel in list(self.open):
            self._close(channel, now)


def use_row(machines, prefix):
    """Walk only these machines, in this order, and name the files with this prefix. Before run() or main()."""
    global ROW, EXPECTED, PREFIX
    unknown = [m for m in machines if m not in FULL_ROW]
    if unknown or not machines or len(set(machines)) != len(machines):
        raise ValueError(f"give some of {', '.join(FULL_ROW)}, each once: {machines}")
    ROW = tuple(machines)
    EXPECTED = tuple(f"{machine}.{kind}" for machine in ROW for kind in TYPES)
    PREFIX = prefix


def title():
    return "BTU9-16" if ROW == FULL_ROW else " and ".join(ROW)


def sheet(ips=MODULES):
    """{(ip, channel): name} from the owner's sheet: four BTUs per module, six inputs from each bank start.
    Only the machines walked."""
    full = {(ips[index // 4], BANKS[index % 4] + offset): f"{machine}.{kind}"
            for index, machine in enumerate(FULL_ROW) for offset, kind in enumerate(TYPES)}
    return {spot: name for spot, name in full.items() if name in EXPECTED}


def plan_modules(config, ips=MODULES, learn=False):
    """(mode, {ip: di count}, {(ip, channel): name}). Refuses a config that names only some BTU9-16 buttons."""
    named = {(m["ip"], channel): name for m in config["modules"]
             for channel, name in enumerate(m["di"]) if name in EXPECTED}
    if learn:
        return "LEARN", {ip: DI_COUNT for ip in ips}, {}
    if not named:
        names = sheet(ips)
        return "SHEET", {ip: DI_COUNT for ip in ips if any(spot[0] == ip for spot in names)}, names
    found = set(named.values())
    if found != set(EXPECTED) or len(named) != len(EXPECTED):
        raise Refused(f"config.json names {len(named)} {title()} inputs, {len(found)} different, not all "
                      f"{len(EXPECTED)}. Name them all to check, or none to learn")
    counts = {m["ip"]: len(m["di"]) for m in config["modules"] if any(key[0] == m["ip"] for key in named)}
    return "CONFIG", counts, named


def config_blocks(names, ips):
    """The modules entries for config.json, from the learned names. Keys as config.json writes them: hex, no padding."""
    blocks = []
    for ip in ips:
        mine = sorted((channel, name) for (where, channel), name in names.items() if where == ip)
        if mine:
            blocks.append({"ip": ip, "di_count": DI_COUNT, "do_count": 0,
                           "di": {f"{channel:X}": name for channel, name in mine}})
    return blocks


def where_table(names):
    """One line per BTU: which module and input each button was found on."""
    found = {name: (ip, channel) for (ip, channel), name in names.items()}
    lines = []
    for machine in ROW:
        cells = []
        for kind in TYPES:
            spot = found.get(f"{machine}.{kind}")
            cells.append(f"{kind}:.{spot[0].rsplit('.', 1)[1]}/DI {spot[1]:X}" if spot else f"{kind}:--")
        lines.append(f"{machine:<6}" + "  ".join(cells))
    return lines


def run(config, out, seconds=DURATION_S, poll_s=POLL_S, quiet=False, should_stop=None, ips=MODULES, learn=False):
    """Returns (passed, why it ended). Ctrl+C ends it early and still writes the verdict."""
    mode, counts, names = plan_modules(config, ips, learn)
    learning = mode == "LEARN"
    recorder = Recorder(out, quiet, expected=EXPECTED)
    walk = Walk(recorder, names, learning)
    loggers = [ModuleLog(ip, count, walk, poll_s) for ip, count in counts.items()]
    recorder.line(f"{title()} button walk, {mode} mode, started "
                  f"{datetime.now():%Y-%m-%d %H:%M:%S}, up to {seconds:.0f} s")
    recorder.line(f"Modules: {', '.join(counts)}. Read only, FC02.")
    recorder.line(f"Order: {', '.join(ROW)}, each {' '.join(TYPES)}. First: {EXPECTED[0]}")
    recorder.line()
    deadline = time.monotonic() + seconds
    why = "time limit"
    for logger in loggers:
        logger.start()
    try:
        while time.monotonic() < deadline:
            if should_stop and should_stop():
                why = "stopped"
                break
            if walk.seen() >= set(EXPECTED):
                time.sleep(0.3)  # let a last release or a stray input show
                why = "all buttons seen"
                break
            time.sleep(0.05)
    except KeyboardInterrupt:
        why = "Ctrl+C"
    for logger in loggers:
        logger.stopping = True
    for logger in loggers:
        logger.join(TIMEOUT_S * 2)
        logger.close_open(time.monotonic())
    passed, lines = summary(recorder.presses, recorder.outages, expected=EXPECTED, row=ROW)
    recorder.line()
    recorder.event(f"ended: {why}")
    for text in lines:
        recorder.line(text)
    if mode != "CONFIG":
        recorder.line()
        recorder.line("Where each button was found:" if learning else "Where the sheet puts each button:")
        for text in where_table(walk.names):
            recorder.line(f"  {text}")
        recorder.line()
        if passed:
            recorder.line("Paste into config.json \"modules\" (LEDs on .43 are not in these):")
        else:
            recorder.line("NOT PASSED, so do not paste this. What was learned, for reference:")
        for block in config_blocks(walk.names, list(counts)):
            recorder.line(json.dumps(block))
    recorder.close()
    return passed, why


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(ROOT / "config.json"))
    parser.add_argument("--seconds", type=float, default=DURATION_S)
    parser.add_argument("--learn", action="store_true", help="ignore the sheet and learn the inputs from the walk")
    parser.add_argument("--out", help="the text file to write. Default: a new dated file in the project folder")
    args = parser.parse_args(argv)
    signal.signal(signal.SIGBREAK, _interrupt)  # closing the console window still writes the verdict
    out = Path(args.out) if args.out else ROOT / f"{PREFIX}-{datetime.now():%Y%m%d-%H%M%S}.txt"
    config = load_config(args.config)
    try:
        _, counts, _ = plan_modules(config, learn=args.learn)
        if any(m["ip"] in counts for m in config["modules"]):
            try:
                check_app_is_stopped(config)  # the station reads these modules once config.json has them
            except Refused as error:
                raise Refused(f"{error}, or run tools/btu9_16_button_check.py, which reads through it") from error
        passed, why = run(config, out, args.seconds, learn=args.learn)
    except Refused as error:
        raise SystemExit(f"Refused, nothing logged: {error}") from error
    print(f"\nSaved {out} ({why})", flush=True)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
