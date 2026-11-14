"""Walks the STU7-10 buttons on 192.168.2.12 and .13 (two 16 DI 12 DO modules), reading them directly. Only reads
inputs (FC02): it cannot change a module. This is tools/btu9_16_button_log.py with the STU7-10 layout: the same modes
(SHEET, CONFIG, --learn), checks and verdict.

Run, with the station app STOPPED (a module takes one client):
    python3.11 tools/stu7_10_button_log.py

Press every button in order: STU7 A B C E F G, then STU8, STU9, STU10. One at a time, each about half a second.
Stops when all 24 are seen, at 10 minutes, or on Ctrl+C. Saves stu7-10-buttons-<date>-<time>.txt in reports/button-tests/.

The sheet (owner, 2026-11-14): on .12, STU7 on DI 0-5 and STU8 on 8-D; on .13, STU9 on DI 0-5 and STU10 on 8-D.
Each STU's six inputs are taken as A B C E F G in that order, as on every BTU. config.json does not name them yet, so
this checks the sheet (SHEET mode) and, on a PASS, ends with the two "modules" entries to paste into config.json.
The LEDs are on .12 DO0 and DO6 and .13 DO0 and DO6 (tools/stu7_10_leds_walk.py), which this does not read.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_button_log as tool  # noqa: E402

STU7_10 = ("STU7", "STU8", "STU9", "STU10")
MODULES = ("192.168.2.12", "192.168.2.13")
LAYOUT = ((0, 0x00), (0, 0x08), (1, 0x00), (1, 0x08))  # STU7 to STU10: (module, first input)
DI_COUNTS = (16, 16)
DO_COUNTS = (12, 12)
LED_MODULE = "192.168.2.12 and .13"  # DO0 and DO6 on each
PREFIX = "stu7-10-buttons"


def use():
    """Points the shared tool at STU7-10. Changes its module state: tests save and restore it (tool.saved)."""
    tool.use_layout(STU7_10, LAYOUT, MODULES, DI_COUNTS, DO_COUNTS, LED_MODULE, PREFIX, "")


if __name__ == "__main__":
    use()
    tool.main(description=__doc__)
