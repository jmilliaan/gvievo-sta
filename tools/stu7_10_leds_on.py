"""Turns on all STU7-10 LEDs and holds them until Ctrl+C, which turns them off: STU7 192.168.2.12 DO0, STU8 .12 DO6,
STU9 .13 DO0, STU10 .13 DO6 (owner, 2026-11-14). No other output is written. Each module is read back and reported.

Writes outputs: running it is the approval. Refuses while the station app runs (one client per module).

    python3.11 tools/stu7_10_leds_on.py
"""
import argparse
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import all_leds_on as tool  # noqa: E402
from btu_button_log import Refused, check_app_is_stopped  # noqa: E402
from engine import load_config  # noqa: E402
from stu7_10_leds_walk import DO_COUNT, led_map  # noqa: E402


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(tool.ROOT / "config.json"))
    args = parser.parse_args(argv)
    signal.signal(signal.SIGBREAK, _interrupt)  # closing the console window still turns them off
    try:
        check_app_is_stopped(load_config(args.config))
    except Refused as error:
        raise SystemExit(f"Refused, nothing written: {error}") from error
    leds = led_map()
    say = lambda text: print(text, flush=True)  # noqa: E731
    modules = tool.connect(leds, {ip: DO_COUNT for ip in leds}, say)
    try:
        good = tool.hold(modules, out=say) and len(modules) == len(leds)
    finally:
        for module in modules:
            module.close()
    raise SystemExit(0 if good else 1)


if __name__ == "__main__":
    main()
