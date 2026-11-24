"""Logs BTU17-24 button presses for one person walking the machines (BTU9-16: tools/btu9_16_button_log.py). Only reads inputs (FC02): it cannot change a module.

Run: python3.11 tools/btu_button_log.py
Press every button in order: BTU17 A B C E F G, then BTU18, up to BTU24. Stops at 10 minutes, or on Ctrl+C.
Saves btu-buttons-<date>-<time>.txt in reports/button-tests/. Each event is saved as it happens, and the verdict is
added at the end. The station app must be stopped: one client per module.
"""
import argparse
import signal
import socket
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports" / "button-tests"  # dated test results, committed
sys.path.insert(0, str(ROOT))

from engine import FC_READ_INPUTS, MODBUS_PORT, load_config, read_bits  # noqa: E402
from station.config import TYPES  # noqa: E402

DURATION_S = 600.0
POLL_S = 0.05
TIMEOUT_S = 1.0
RETRY_S = 1.0
MIN_ON_S = 0.08  # the station's calling.press.min_on_s: anything shorter would not make a press
ROW = tuple(f"BTU{number}" for number in range(17, 25))  # this row only, whatever else the station serves
EXPECTED = tuple(f"{machine}.{kind}" for machine in ROW for kind in TYPES)


class Refused(RuntimeError):
    """Nothing was logged, because a precondition failed."""


@dataclass
class Press:
    ip: str
    channel: int
    name: str
    start: float
    wall: str
    on_s: float | None = None

    @property
    def label(self):
        return f"{self.name or '(unassigned)'} [{self.ip} DI {self.channel:X}]"


class Recorder:
    """Every line goes to the screen and straight to the file, so a crash or a lost window keeps what was seen."""

    def __init__(self, path, quiet=False, expected=EXPECTED):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.file = open(path, "w", encoding="utf-8")
        self.quiet = quiet
        self.expected = expected
        self.lock = threading.Lock()
        self.presses = []
        self.outages = []

    def line(self, text=""):
        with self.lock:
            self.file.write(text + "\n")
            self.file.flush()
            if not self.quiet:
                print(text, flush=True)

    def event(self, text):
        self.line(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]}  {text}")

    def next_expected(self):
        with self.lock:
            done = {p.name for p in self.presses}
        return next((name for name in self.expected if name not in done), "none, all seen")

    def close(self):
        self.file.close()


class ModuleLog(threading.Thread):
    def __init__(self, ip, names, recorder, poll_s):
        super().__init__(name=f"log-{ip}", daemon=True)
        self.ip, self.names, self.recorder, self.poll_s = ip, names, recorder, poll_s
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
                    self.recorder.outages.append(self.ip)
                    self.recorder.event(f"{self.ip} OFFLINE: {error}")
                self.close_open(time.monotonic())
                self.before = None
                time.sleep(RETRY_S)

    def _read_until_failure(self):
        with socket.create_connection((self.ip, MODBUS_PORT), timeout=TIMEOUT_S) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            transaction = 0
            while not self.stopping:
                transaction = (transaction + 1) & 0xFFFF
                bits = read_bits(sock, transaction, FC_READ_INPUTS, len(self.names))
                if not self.online:
                    self.online = True
                    self.recorder.event(f"{self.ip} online")
                self._sample(bits, time.monotonic())
                time.sleep(self.poll_s)

    def _sample(self, bits, now):
        for channel, on in enumerate(bits):
            was_on = self.before[channel] if self.before else None
            if on == was_on:
                continue
            label = f"{self.ip} DI {channel:X} {self.names[channel] or '(unassigned)'}"
            if was_on is None:
                if on:  # the rise was never seen, so this can't count as a press, as on the station
                    self.blocked.add(channel)
                    self.recorder.event(f"{label} ALREADY ON, not counted until it is released")
            elif on:
                press = Press(self.ip, channel, self.names[channel], now, datetime.now().strftime("%H:%M:%S.%f")[:-3])
                self.open[channel] = press
                self.recorder.event(f"{label} ON")
            elif channel in self.blocked:
                self.blocked.discard(channel)
                self.recorder.event(f"{label} released")
            else:
                self._close(channel, now)
        self.before = bits

    def _close(self, channel, now):
        press = self.open.pop(channel)
        press.on_s = now - press.start
        with self.recorder.lock:
            self.recorder.presses.append(press)
        short = f", SHORT: under {MIN_ON_S} s, not counted" if press.on_s < MIN_ON_S else ""
        self.recorder.event(f"{press.ip} DI {press.channel:X} {press.name or '(unassigned)'} OFF after {press.on_s:.2f} s{short}"
                            f"   next: {self.recorder.next_expected()}")

    def close_open(self, now):
        for channel in list(self.open):
            self._close(channel, now)


def check_order(names, expected=EXPECTED):
    """(problems, repeats). Walks the expected order. A repeat of the button just pressed is harmless."""
    EXPECTED = expected  # noqa: N806, the walk below reads the order it was given
    problems, repeats = [], []
    step = 0
    previous = None
    for name in names:
        if step < len(EXPECTED) and name == EXPECTED[step]:
            step += 1
        elif name == previous:
            repeats.append(name)
        else:
            wanted = EXPECTED[step] if step < len(EXPECTED) else "nothing more"
            problems.append(f"expected {wanted}, got {name}")
            if name in EXPECTED and EXPECTED.index(name) >= step:
                step = EXPECTED.index(name) + 1
        previous = name
    return problems, repeats


def overlapping(presses):
    """Pairs of inputs on at the same time. One button lighting two inputs would be a wiring fault."""
    pairs = []
    ordered = sorted(presses, key=lambda p: p.start)
    for i, first in enumerate(ordered):
        for second in ordered[i + 1:]:
            if second.start >= first.start + first.on_s:
                break
            pairs.append(f"{first.label} and {second.label}")
    return pairs


def summary(presses, outages, expected=EXPECTED, row=ROW, check=None):
    """The verdict, as (passed, lines). Pure, so that it can be tested. BTU9-16 passes its own row. `check` replaces
    check_order (tools/full_button_log.py: groups in order, machines in any order)."""
    EXPECTED, ROW = expected, row  # noqa: N806
    counted = sorted((p for p in presses if p.on_s >= MIN_ON_S), key=lambda p: p.start)
    short = [p for p in presses if p.on_s < MIN_ON_S]
    known = [p for p in counted if p.name]
    unassigned = [p for p in counted if not p.name]
    seen = {p.name for p in known}
    missing = [name for name in EXPECTED if name not in seen]
    problems, repeats = (check or check_order)([p.name for p in known], EXPECTED)
    pairs = overlapping(counted)
    passed = not (missing or problems or unassigned or pairs or short or outages)

    lines = ["", "=" * 70, f"RESULT: {'PASS' if passed else 'NOT PASSED'}",
             f"Buttons seen: {len(seen)} of {len(EXPECTED)}", ""]
    for machine in ROW:
        marks = "  ".join(f"{kind}:{'ok' if f'{machine}.{kind}' in seen else '--'}" for kind in TYPES
                          if f"{machine}.{kind}" in EXPECTED)  # a walk of single buttons shows only those
        lines.append(f"{machine}  {marks}")
    for title, items in (
        ("Missing", missing),
        ("Out of order or wrong button", problems),
        ("Inputs with no name in the config", [p.label for p in unassigned]),
        ("On at the same time", pairs),
        ("Too short to count", [p.label for p in short]),
        ("Module went offline", outages),
        ("Repeat presses, harmless", repeats),
    ):
        if items:
            lines += ["", f"{title} ({len(items)}):", *(f"  {item}" for item in items)]
    return passed, lines


def button_modules(config):
    modules = [m for m in config["modules"] if set(m["di"]) & set(EXPECTED)]
    named = {name for m in modules for name in m["di"] if name.startswith("BTU")}
    if not modules or named != set(EXPECTED):
        raise Refused(f"the config should name exactly the {len(EXPECTED)} BTU buttons, found {len(named)}")
    return modules


def check_app_is_stopped(config):
    host = "127.0.0.1" if config["host"] == "0.0.0.0" else config["host"]
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex((host, config["port"])) == 0:
            raise Refused(f"something is listening on {host}:{config['port']}. Stop the station app first")


def run(config, out, seconds=DURATION_S, poll_s=POLL_S, quiet=False, should_stop=None):
    """Returns (passed, why it ended). Ctrl+C ends it early and still writes the verdict."""
    modules = button_modules(config)
    recorder = Recorder(out, quiet)
    loggers = [ModuleLog(m["ip"], m["di"], recorder, poll_s) for m in modules]
    recorder.line(f"BTU button log, started {datetime.now():%Y-%m-%d %H:%M:%S}, up to {seconds:.0f} s")
    recorder.line(f"Modules: {', '.join(m['ip'] for m in modules)}. Read only, FC02.")
    recorder.line(f"Expected order: BTU17 to BTU24, each {' '.join(TYPES)}. First: {EXPECTED[0]}")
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
            time.sleep(0.05)
    except KeyboardInterrupt:
        why = "Ctrl+C"
    for logger in loggers:
        logger.stopping = True
    for logger in loggers:
        logger.join(TIMEOUT_S * 2)
        logger.close_open(time.monotonic())
    passed, lines = summary(recorder.presses, recorder.outages)
    recorder.line()
    recorder.event(f"ended: {why}")
    for text in lines:
        recorder.line(text)
    recorder.close()
    return passed, why


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(ROOT / "config.json"))
    parser.add_argument("--seconds", type=float, default=DURATION_S)
    parser.add_argument("--out", help="the text file to write. Default: a new dated file in reports/button-tests/")
    args = parser.parse_args(argv)
    signal.signal(signal.SIGBREAK, _interrupt)  # closing the console window still writes the verdict
    out = Path(args.out) if args.out else REPORTS / f"btu-buttons-{datetime.now():%Y%m%d-%H%M%S}.txt"
    config = load_config(args.config)
    try:
        check_app_is_stopped(config)
        passed, why = run(config, out, args.seconds)
    except Refused as error:
        raise SystemExit(f"Refused, nothing logged: {error}") from error
    print(f"\nSaved {out} ({why})", flush=True)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
