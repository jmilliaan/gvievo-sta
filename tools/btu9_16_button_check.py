"""Checks the BTU9-16 buttons while the station keeps running. Reads the station's /api/state, not the modules, so it
adds no Modbus client and cannot change anything. Same walk and verdict as tools/btu9_16_button_log.py in CONFIG mode.

Run: python3.11 tools/btu9_16_button_check.py
Press every button in order: BTU9 A B C E F G, then BTU10, up to BTU16. Hold each about half a second.
Stops when all 48 are seen, at 10 minutes, or on Ctrl+C. Saves btu9-16-buttons-<date>-<time>.txt in reports/button-tests/.
The station must have been started with .41 and .42 in config.json, or it does not read them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu_button_check  # noqa: E402
from btu9_16_button_log import EXPECTED, ROW  # noqa: E402

if __name__ == "__main__":
    btu_button_check.main(EXPECTED, ROW, prefix="btu9-16-buttons")
