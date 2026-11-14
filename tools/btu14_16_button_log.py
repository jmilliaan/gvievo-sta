"""Walks BTU14 and BTU16 only, which gave no signal on the walk of 2026-11-13 (both on .42: BTU14 DI 8-D, BTU16
DI 18-1D). Same tool, checks and verdict as tools/btu9_16_button_log.py, with only these 12 buttons. Only reads inputs.

Run, with the station app STOPPED (one client per module):
    python3.11 tools/btu14_16_button_log.py
Press: BTU14 A B C E F G, then BTU16 A B C E F G. One at a time, each about half a second.
Stops when all 12 are seen, at 10 minutes, or on Ctrl+C. Saves btu14-16-buttons-<date>-<time>.txt in reports/button-tests/
folder. Every input of .42 is watched, so a press that lands on an unexpected input still shows, with its DI number.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_button_log as tool  # noqa: E402

MACHINES = ("BTU14", "BTU16")

if __name__ == "__main__":
    tool.use_row(MACHINES, "btu14-16-buttons")
    tool.main()
