"""Walks the BTU1-8 buttons on the two 32 DI modules 192.168.2.31 and .32, reading them directly. Only reads inputs
(FC02): it cannot change a module. BTU1-8 are wired as BTU9-16 are, so this is tools/btu9_16_button_log.py with
their row: the same modes (CONFIG, SHEET, --learn), checks and verdict.

Run, with the station app STOPPED (it reads .31 and .32 too, and a module takes one client):
    python3.11 tools/btu1_8_button_log.py
With the station running, use tools/btu1_8_button_check.py instead: it reads the same inputs through the station.

Press every button in order: BTU1 A B C E F G, then BTU2, up to BTU8. One at a time, each about half a second.
Stops when all 48 are seen, at 10 minutes, or on Ctrl+C. Saves btu1-8-buttons-<date>-<time>.txt in reports/button-tests/.

The sheet (owner, 2026-11-14), which config.json holds: on .31, BTU1 on DI 0-5, BTU2 on 8-D, BTU3 on 10-15, BTU4 on
18-1D (hex). On .32, BTU5-8 the same. Each BTU's six inputs are the buttons A B C E F G in that order.
The LEDs are on 192.168.2.33 (16 DI unused, 12 DO), which this does not read.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_button_log as tool  # noqa: E402
from station.config import BTU1_8  # noqa: E402

MODULES = ("192.168.2.31", "192.168.2.32")
LED_MODULE = "192.168.2.33"
PREFIX = "btu1-8-buttons"


def use():
    """Points the shared tool at BTU1-8. Changes its module state, so only here and in tests that restore it."""
    tool.use_bank(BTU1_8, MODULES, LED_MODULE, PREFIX, "tools/btu1_8_button_check.py")


if __name__ == "__main__":
    use()
    tool.main(description=__doc__)
