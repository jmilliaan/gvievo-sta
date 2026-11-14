"""Turns on all STU1-6 LEDs (192.168.2.22 DO0-2 and DO6-8) and holds them until Ctrl+C, which turns them off.
Writes outputs: running it is the approval. Refuses while the station app runs (one client per module).

    python3.11 tools/stu1_6_leds_on.py

Outputs (owner's sheet, 2026-11-14, "PL"): DO0 STU1, DO1 STU2, DO2 STU3, DO6 STU4, DO7 STU5, DO8 STU6. The others
are never written. Same tool as tools/btu9_16_leds_on.py, with this row.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_leds_on as tool  # noqa: E402
import stu1_6_leds_walk  # noqa: E402

if __name__ == "__main__":
    stu1_6_leds_walk.use()
    tool.main(description=__doc__)
