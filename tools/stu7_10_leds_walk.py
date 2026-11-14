"""Walks one lit LED along STU7-10 and back: STU7, 8, 9, 10, 9, 8, 7, 8, ... every second, until Ctrl+C.
Ctrl+C turns them all off. The LEDs (owner, 2026-11-14), one per STU as on MRU1-4:
STU7 192.168.2.12 DO0, STU8 .12 DO6, STU9 .13 DO0, STU10 .13 DO6. No other output is ever written.

CHANGES PHYSICAL OUTPUTS. PROTOCOL.md: a write needs explicit human approval. Running it is that approval. Refuses
while the station app runs: a module takes one client. If this program is killed without Ctrl+C or closing its
window, one LED stays on.

    python3.11 tools/stu7_10_leds_walk.py
"""
import argparse
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from all_leds_on import ROOT, Module  # noqa: E402
from btu_button_log import Refused, check_app_is_stopped  # noqa: E402
from engine import load_config  # noqa: E402
from stu7_10_button_log import STU7_10  # noqa: E402

LEDS = {"STU7": ("192.168.2.12", 0), "STU8": ("192.168.2.12", 6),
        "STU9": ("192.168.2.13", 0), "STU10": ("192.168.2.13", 6)}
DO_COUNT = 12
STEP_S = 3.0


def led_map(leds=None):
    """{ip: {channel: machine}}"""
    result = {}
    for machine, (ip, channel) in (leds or LEDS).items():
        result.setdefault(ip, {})[channel] = machine
    return result


def bounce(machines=STU7_10):
    """One lap there and back, ends not repeated: STU7 ... STU10 ... STU8. Loop it to keep walking."""
    return list(machines) + list(machines[-2:0:-1])


def show(modules, machine):
    """Only this machine's LED on, the other three off (None: all off). Returns '' or what read back wrong."""
    for module in modules:  # off first, so two never show at once
        for channel, name in module.channels.items():
            if name != machine:
                module.write(channel, False)
    for module in modules:
        for channel, name in module.channels.items():
            if name == machine:
                module.write(channel, True)
    wrong = []
    for module in modules:
        outputs = module.read()
        on = [channel for channel, value in enumerate(outputs) if value]
        wanted = [channel for channel, name in module.channels.items() if name == machine]
        if on != wanted:
            wrong.append(f"{module.ip} read back DO {', '.join(f'{c:X}' for c in on) or 'none'} on")
    return "; ".join(wrong)


def run(modules, step_s=STEP_S, steps=None, out=print, leds=None):
    """Walks until Ctrl+C, or for `steps` steps (tests). Always ends with every LED off."""
    leds = leds or LEDS
    order = bounce(tuple(leds))
    count = 0
    try:
        while steps is None or count < steps:
            machine = order[count % len(order)]
            problem = show(modules, machine)
            ip, channel = leds[machine]
            out(f"{machine:<6} .{ip.rsplit('.', 1)[1]} DO{channel:X} on" + (f"   MISMATCH: {problem}" if problem else ""))
            count += 1
            time.sleep(step_s)
    except KeyboardInterrupt:
        out("")
    finally:
        problem = show(modules, None)
        out("all off" + (f", MISMATCH: {problem}" if problem else ""))
    return count


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(ROOT / "config.json"))
    parser.add_argument("--step", type=float, default=STEP_S, help="seconds per LED")
    args = parser.parse_args(argv)
    signal.signal(signal.SIGBREAK, _interrupt)  # closing the console window still turns them off
    try:
        check_app_is_stopped(load_config(args.config))
    except Refused as error:
        raise SystemExit(f"Refused, nothing written: {error}") from error
    modules = [Module(ip, channels, DO_COUNT) for ip, channels in led_map().items()]
    print(f"Walking STU7-10 LEDs on {', '.join(m.ip for m in modules)}, {args.step:g} s each. "
          "Ctrl+C turns them off.", flush=True)
    try:
        run(modules, args.step, out=lambda text: print(text, flush=True))
    finally:
        for module in modules:
            module.close()


if __name__ == "__main__":
    main()
