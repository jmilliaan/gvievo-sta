"""Checks the STU1-6 buttons while the station keeps running. Reads the station's /api/state, not the modules, so it
adds no Modbus client and cannot change anything. Same walk and verdict as tools/stu1_6_button_log.py in CONFIG mode.

Run: python3.11 tools/stu1_6_button_check.py
Press every button in order: STU1 A B C E F G, then STU2, up to STU6. Hold each about half a second.
Stops when all 36 are seen, at 10 minutes, or on Ctrl+C. Saves stu1-6-buttons-<date>-<time>.txt in reports/button-tests/.
The station must have been started with .21 and .22 in config.json, or it does not read them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu_button_check  # noqa: E402
from stu1_6_button_log import PREFIX  # noqa: E402
from station.config import STU1_6, TYPES  # noqa: E402

EXPECTED = tuple(f"{machine}.{kind}" for machine in STU1_6 for kind in TYPES)

if __name__ == "__main__":
    btu_button_check.main(EXPECTED, STU1_6, prefix=PREFIX)
