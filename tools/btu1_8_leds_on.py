"""Turns on all BTU1-8 LEDs (192.168.2.33 DO0-3 and DO6-9) and holds them until Ctrl+C, which turns them off.
Writes outputs: running it is the approval. Refuses while the station app runs (one client per module).

    python3.11 tools/btu1_8_leds_on.py

Outputs (owner's sheet, 2026-11-14, "PL"): DO0 BTU1, DO1 BTU2, DO2 BTU5, DO3 BTU6, DO6 BTU3, DO7 BTU4, DO8 BTU7,
DO9 BTU8. DO4, DO5, DOA and DOB are never written. Same tool as tools/btu9_16_leds_on.py, with this row.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu1_8_leds_walk  # noqa: E402
import btu9_16_leds_on as tool  # noqa: E402

if __name__ == "__main__":
    btu1_8_leds_walk.use()
    tool.main(description=__doc__)
