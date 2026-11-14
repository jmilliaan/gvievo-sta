"""Walks the STU1-6 buttons on 192.168.2.21 (32 DI) and .22 (16 DI, 12 DO), reading them directly. Only reads inputs
(FC02): it cannot change a module. This is tools/btu9_16_button_log.py with the STU layout: the same modes (CONFIG,
SHEET, --learn), checks and verdict.

Run, with the station app STOPPED (it reads .21 and .22 too, and a module takes one client):
    python3.11 tools/stu1_6_button_log.py
With the station running, use tools/stu1_6_button_check.py instead: it reads the same inputs through the station.

Press every button in order: STU1 A B C E F G, then STU2, up to STU6. One at a time, each about half a second.
Stops when all 36 are seen, at 10 minutes, or on Ctrl+C. Saves stu1-6-buttons-<date>-<time>.txt in reports/button-tests/.

The sheet (owner, 2026-11-14), which config.json holds: on .21, STU1 on DI 0-5, STU2 on 8-D, STU3 on 10-15, STU4 on
18-1D (hex). On .22, STU5 on DI 0-5 and STU6 on 8-D. The sheet gives each STU six inputs without letters; they are
taken as A B C E F G in that order, as on every BTU. The STU1-6 LEDs are on .22's outputs, which this does not read.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_button_log as tool  # noqa: E402
from station.config import STU1_6  # noqa: E402

MODULES = ("192.168.2.21", "192.168.2.22")
LAYOUT = ((0, 0x00), (0, 0x08), (0, 0x10), (0, 0x18), (1, 0x00), (1, 0x08))  # STU1 to STU6: (module, first input)
DI_COUNTS = (32, 16)
DO_COUNTS = (0, 12)
LED_MODULE = "192.168.2.22"
PREFIX = "stu1-6-buttons"


def use():
    """Points the shared tool at STU1-6. Changes its module state: tests save and restore it (tool.saved)."""
    tool.use_layout(STU1_6, LAYOUT, MODULES, DI_COUNTS, DO_COUNTS, LED_MODULE, PREFIX, "tools/stu1_6_button_check.py")


if __name__ == "__main__":
    use()
    tool.main(description=__doc__)
