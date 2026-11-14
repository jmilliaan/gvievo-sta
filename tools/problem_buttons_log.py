"""Walks only the buttons that gave trouble before: BTU4.C, STU2.F, STU5 A B C E F G and STU6 A B C E F G (14).
Reads them directly from 192.168.2.31 (BTU4), .21 (STU2) and .22 (STU5, STU6), on the inputs config.json gives them.
Only reads inputs (FC02): it cannot change a module. Same checks and verdict as tools/btu9_16_button_log.py.

Run, with the station app STOPPED (a module takes one client):
    python3.11 tools/problem_buttons_log.py

Press, one at a time, each about half a second:
    BTU4.C, then STU2.F, then STU5 A B C E F G, then STU6 A B C E F G.
Stops when all 14 are seen, at 10 minutes, or on Ctrl+C. Saves problem-buttons-<date>-<time>.txt in
reports/button-tests/. Every input of the three modules is watched, so a press that lands on another input still
shows, with its DI number, as "(unassigned)".
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_button_log as tool  # noqa: E402
from station.config import TYPES  # noqa: E402

BUTTONS = ("BTU4.C", "STU2.F", *(f"STU5.{kind}" for kind in TYPES), *(f"STU6.{kind}" for kind in TYPES))
PREFIX = "problem-buttons"


def use():
    """Points the shared tool at these buttons. Changes its module state: tests save and restore it (tool.saved)."""
    tool.use_buttons(BUTTONS, PREFIX, "BTU4.C, STU2.F, STU5 and STU6")


if __name__ == "__main__":
    use()
    tool.main(description=__doc__)
