"""Walks one lit LED along STU1-6 and back: STU1, 2, ... 6, 5, ... 1, 2, ... every second, until Ctrl+C.
Ctrl+C turns them all off. The LEDs are on 192.168.2.22 (owner's sheet of 2026-11-14, "PL"):
DO0 STU1, DO1 STU2, DO2 STU3, DO6 STU4, DO7 STU5, DO8 STU6. DO3, DO4, DO5, DO9, DOA and DOB are never written.
Same tool as tools/btu9_16_leds_walk.py, with this row.

CHANGES PHYSICAL OUTPUTS. PROTOCOL.md: a write needs explicit human approval. Running it is that approval. Refuses
while the station app runs: a module takes one client. If this program is killed without Ctrl+C, one LED stays on.

    python3.11 tools/stu1_6_leds_walk.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_leds_walk as tool  # noqa: E402
from station.config import STU1_6, STU1_6_LED_CHANNELS  # noqa: E402

IP = "192.168.2.22"


def use():
    """Points the shared tool at STU1-6. Changes its module state, so only here and in tests that restore it."""
    tool.use_bank(STU1_6, IP, STU1_6_LED_CHANNELS)


if __name__ == "__main__":
    use()
    tool.main(description=__doc__)
