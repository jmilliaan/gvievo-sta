"""Checks the BTU17-24 buttons while the station keeps running. Reads the station's /api/state, not the modules, so it adds
no Modbus client and cannot change anything.

Run: python3.11 tools/btu_button_check.py
Press every button in order: BTU17 A B C E F G, then BTU18, up to BTU24. Hold each about half a second.
Stops when all 48 are seen, at 10 minutes, or on Ctrl+C. Saves btu-buttons-<date>-<time>.txt in reports/button-tests/,
with the same verdict as tools/btu_button_log.py. BTU9-16: tools/btu9_16_button_check.py, which runs this with its row.
"""
import json
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports" / "button-tests"  # dated test results, committed
sys.path.insert(0, str(ROOT / "tools"))

from btu_button_log import EXPECTED, MIN_ON_S, ROW, Press, Recorder, summary  # noqa: E402

URL = "http://127.0.0.1:8080/api/state"
POLL_S = 0.05
DURATION_S = 600.0


def read_inputs(expected=EXPECTED):
    """{ip: (online, di list, di names)} for the modules with this row's buttons."""
    with urllib.request.urlopen(URL, timeout=1.0) as reply:
        doc = json.load(reply)
    return {m["ip"]: (m["online"], m["di"], m["di_names"]) for m in doc["modules"]
            if set(m["di_names"]) & set(expected)}


def main(expected=EXPECTED, row=ROW, prefix="btu-buttons"):
    out = REPORTS / f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}.txt"
    try:
        modules = read_inputs(expected)
    except OSError as error:
        raise SystemExit(f"Can't read {URL}: {error}. Is the station running?") from error
    if not modules:
        raise SystemExit(f"The station shows no module with {row[0]}-{row[-1]} buttons. Is config.json up to date?")
    recorder = Recorder(out, expected=expected)
    recorder.line(f"{row[0]}-{row[-1][3:]} button check via the station, started {datetime.now():%Y-%m-%d %H:%M:%S}")
    recorder.line(f"Modules: {', '.join(modules)}. First: {expected[0]}")
    recorder.line()
    before, open_presses, blocked, offline = {}, {}, set(), set()
    deadline = time.monotonic() + DURATION_S
    why = "time limit"
    try:
        while time.monotonic() < deadline:
            try:
                modules = read_inputs(expected)
            except OSError as error:
                recorder.event(f"station not answering: {error}")
                time.sleep(1)
                continue
            now = time.monotonic()
            for ip, (online, di, names) in modules.items():
                if not online:
                    if ip not in offline:
                        offline.add(ip)
                        recorder.outages.append(ip)
                        recorder.event(f"{ip} OFFLINE")
                    before.pop(ip, None)
                    continue
                if ip in offline:
                    offline.discard(ip)
                    recorder.event(f"{ip} online")
                old = before.get(ip)
                for channel, on in enumerate(di):
                    key = (ip, channel)
                    was = old[channel] if old else None
                    if on == was:
                        continue
                    label = f"{ip} DI {channel:X} {names[channel] or '(unassigned)'}"
                    if was is None:
                        if on:
                            blocked.add(key)
                            recorder.event(f"{label} ALREADY ON, not counted until it is released")
                    elif on:
                        open_presses[key] = Press(ip, channel, names[channel], now,
                                                  datetime.now().strftime("%H:%M:%S.%f")[:-3])
                        recorder.event(f"{label} ON")
                    elif key in blocked:
                        blocked.discard(key)
                        recorder.event(f"{label} released")
                    elif key in open_presses:
                        press = open_presses.pop(key)
                        press.on_s = now - press.start
                        recorder.presses.append(press)
                        short = f", SHORT: under {MIN_ON_S} s, not counted" if press.on_s < MIN_ON_S else ""
                        recorder.event(f"{label} OFF after {press.on_s:.2f} s{short}   next: {recorder.next_expected()}")
                before[ip] = list(di)
            if {p.name for p in recorder.presses if p.on_s >= MIN_ON_S} >= set(expected):
                why = "all buttons seen"
                break
            time.sleep(POLL_S)
    except KeyboardInterrupt:
        why = "Ctrl+C"
    now = time.monotonic()
    for press in open_presses.values():
        press.on_s = now - press.start
        recorder.presses.append(press)
    passed, lines = summary(recorder.presses, recorder.outages, expected=expected, row=row)
    recorder.line()
    recorder.event(f"ended: {why}")
    for text in lines:
        recorder.line(text)
    recorder.close()
    print(f"\nSaved {out}", flush=True)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
