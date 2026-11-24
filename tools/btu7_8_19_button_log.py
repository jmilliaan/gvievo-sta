"""Walks only BTU7, BTU8 and BTU19, the 13 buttons that gave no signal in the full walk of 2026-11-17
(reports/button-tests/all-buttons-20261117-085037-report.html): all of BTU7 and BTU8, and BTU19.G. BTU19 is walked
whole, so G is checked between working neighbours. 18 buttons on 192.168.2.32 (BTU7 DI 10-15, BTU8 DI 18-1D) and
192.168.2.51 (BTU19 DI 8-B, D, E), on the inputs config.json gives them.

Only reads inputs (FC02): it cannot change a module. Same checks and verdict as tools/btu9_16_button_log.py.

Run, with the station app STOPPED (a module takes one client):
    python3.11 tools/btu7_8_19_button_log.py

Press each machine once, A B C E F G, one button at a time, about half a second each. The three machines can go in
any order. Stops when all 18 are seen, at 10 minutes, or on Ctrl+C. Saves btu7-8-19-buttons-<date>-<time>.txt in
reports/button-tests/. Every input of .32 and .51 is watched, so a press that lands on another input still shows,
with its DI number, as "(unassigned)".
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_button_log as tool  # noqa: E402
from full_button_log import check_groups  # noqa: E402
from station.config import TYPES  # noqa: E402

MACHINES = ("BTU7", "BTU8", "BTU19")
BUTTONS = tuple(f"{machine}.{kind}" for machine in MACHINES for kind in TYPES)
PREFIX = "btu7-8-19-buttons"


def use():
    """Points the shared tool at these buttons. Changes its module state: tests save and restore it (tool.saved)."""
    tool.use_buttons(BUTTONS, PREFIX, "BTU7, BTU8 and BTU19")
    tool.ORDER_CHECK = check_groups  # machines in any order, A B C E F G on each
    tool.ORDER_NOTE = "BTU7, BTU8, BTU19 in any order, each A B C E F G"


if __name__ == "__main__":
    use()
    tool.main(description=__doc__)
