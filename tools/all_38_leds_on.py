"""Turns on all 38 station LEDs and holds them until Ctrl+C, which turns them all off.

The 34 named in config.json (tools/all_leds_on.py): MRU1-4 (.10, .11), BTU1-8 (.33), BTU9-16 (.43), BTU17-24 (.53)
and STU1-6 (.22). Plus STU7-10 from the owner's sheet (tools/stu7_10_leds_walk.py), which config.json does not name
yet: STU7 .12 DO0, STU8 .12 DO6, STU9 .13 DO0, STU10 .13 DO6. Once config.json names them, they come from there and are
not added twice. Only LED outputs are written; every other output is left alone.

CHANGES PHYSICAL OUTPUTS. PROTOCOL.md: a write needs explicit human approval. Running it is that approval. Refuses
while the station app runs: a module takes one client. A module that does not answer is reported and skipped; the
others still light. If this program is killed without Ctrl+C or closing its window, the LEDs stay on: run it again
and press Ctrl+C.

    python3.11 tools/all_38_leds_on.py
"""
import argparse
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import all_leds_on as tool  # noqa: E402
import stu7_10_leds_walk as stu7_10  # noqa: E402
from btu_button_log import Refused, check_app_is_stopped  # noqa: E402
from engine import load_config  # noqa: E402


def all_leds(config):
    """({ip: {channel: machine}}, {ip: do count}): config.json's LEDs, plus STU7-10 from the sheet if it lacks them."""
    leds = tool.led_map(config)
    do_counts = {m["ip"]: len(m["do"]) for m in config["modules"]}
    named = {machine for channels in leds.values() for machine in channels.values()}
    for ip, channels in stu7_10.led_map().items():
        for channel, machine in channels.items():
            if machine not in named:
                leds.setdefault(ip, {})[channel] = machine
                do_counts.setdefault(ip, stu7_10.DO_COUNT)
    return leds, do_counts


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(tool.ROOT / "config.json"))
    args = parser.parse_args(argv)
    signal.signal(signal.SIGBREAK, _interrupt)  # closing the console window still turns them off
    config = load_config(args.config)
    try:
        check_app_is_stopped(config)
    except Refused as error:
        raise SystemExit(f"Refused, nothing written: {error}") from error
    leds, do_counts = all_leds(config)
    say = lambda text: print(text, flush=True)  # noqa: E731
    modules = tool.connect(leds, do_counts, say)
    try:
        good = tool.hold(modules, out=say) and len(modules) == len(leds)
    finally:
        for module in modules:
            module.close()
    raise SystemExit(0 if good else 1)


if __name__ == "__main__":
    main()
