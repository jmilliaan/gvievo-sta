"""Turns on all BTU9-16 LEDs (192.168.2.43 DO0-3 and DO6-9) and holds them until Ctrl+C, which turns them off.
Writes outputs: running it is the approval. Refuses while the station app runs (one client per module).

    python3.11 tools/btu9_16_leds_on.py

BTU1-8 are wired the same way on 192.168.2.33: tools/btu1_8_leds_on.py runs this with their row.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_leds_walk as walk  # noqa: E402  the row, its module and its outputs; use_bank changes them
from btu_button_log import Refused, check_app_is_stopped  # noqa: E402
from engine import load_config  # noqa: E402


def set_all(leds, on, out=print):
    for channel in walk.WIRED_LED_CHANNELS.values():
        leds.write(channel, on)
    outputs = leds.read()
    out(f"all {'on' if on else 'off'}, read back: "
        + " ".join(f"{m}={int(outputs[c])}" for m, c in walk.WIRED_LED_CHANNELS.items()))
    return outputs


def hold(leds, seconds=None, out=print):
    """All on until Ctrl+C, or for `seconds` (tests). Always ends with them all off."""
    deadline = None if seconds is None else time.monotonic() + seconds
    try:
        set_all(leds, True, out)
        out("Ctrl+C turns them off.")
        while deadline is None or time.monotonic() < deadline:
            time.sleep(0.05 if deadline else 1)
    except KeyboardInterrupt:
        pass
    finally:
        set_all(leds, False, out)


def main(argv=None, description=__doc__):
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(walk.ROOT / "config.json"))
    args = parser.parse_args(argv)
    try:
        check_app_is_stopped(load_config(args.config))
    except Refused as error:
        raise SystemExit(f"Refused, nothing written: {error}") from error
    print(f"{walk.title()} LEDs on {walk.IP}", flush=True)
    leds = walk.Leds()
    try:
        hold(leds, out=lambda text: print(text, flush=True))
    finally:
        leds.close()


if __name__ == "__main__":
    main()
