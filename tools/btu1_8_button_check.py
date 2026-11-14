"""Checks the BTU1-8 buttons while the station keeps running. Reads the station's /api/state, not the modules, so it
adds no Modbus client and cannot change anything. Same walk and verdict as tools/btu1_8_button_log.py in CONFIG mode.

Run: python3.11 tools/btu1_8_button_check.py
Press every button in order: BTU1 A B C E F G, then BTU2, up to BTU8. Hold each about half a second.
Stops when all 48 are seen, at 10 minutes, or on Ctrl+C. Saves btu1-8-buttons-<date>-<time>.txt in reports/button-tests/.
The station must have been started with .31 and .32 in config.json, or it does not read them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu_button_check  # noqa: E402
from btu1_8_button_log import PREFIX  # noqa: E402
from station.config import BTU1_8, TYPES  # noqa: E402

EXPECTED = tuple(f"{machine}.{kind}" for machine in BTU1_8 for kind in TYPES)

if __name__ == "__main__":
    btu_button_check.main(EXPECTED, BTU1_8, prefix=PREFIX)
