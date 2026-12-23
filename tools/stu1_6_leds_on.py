"""Turns on all STU1-6 LEDs (192.168.2.22 DO1-3 and DO7-9) and holds them until Ctrl+C, which turns them off.
Writes outputs: running it is the approval. Refuses while the station app runs (one client per module).

    python3 tools/stu1_6_leds_on.py

Outputs (as wired, owner 2026-12-23): DO1 STU1, DO2 STU2, DO3 STU3, DO7 STU4, DO8 STU5, DO9 STU6. The others are
never written. The numbers are here and not taken from the station's config, so that this shows the wiring whatever
the station is set to. Same tool as tools/btu9_16_leds_on.py, with this row.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_leds_on as tool  # noqa: E402

IP = "192.168.2.22"
LEDS = {"STU1": 1, "STU2": 2, "STU3": 3, "STU4": 7, "STU5": 8, "STU6": 9}

if __name__ == "__main__":
    tool.walk.use_bank(tuple(LEDS), IP, LEDS)
    tool.main(description=__doc__)
