"""Walks one lit LED along BTU1-8 and back: BTU1, 2, ... 8, 7, ... 1, 2, ... every second, until Ctrl+C.
Ctrl+C turns them all off. The LEDs are on 192.168.2.33 (owner's sheet of 2026-11-14, "PL"):
DO0 BTU1, DO1 BTU2, DO6 BTU3, DO7 BTU4, DO2 BTU5, DO3 BTU6, DO8 BTU7, DO9 BTU8. DO4, DO5, DOA and DOB are never
written. Same tool as tools/btu9_16_leds_walk.py, with this row.

CHANGES PHYSICAL OUTPUTS. PROTOCOL.md: a write needs explicit human approval. Running it is that approval. Refuses
while the station app runs: a module takes one client. If this program is killed without Ctrl+C, one LED stays on.

    python3.11 tools/btu1_8_leds_walk.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_leds_walk as tool  # noqa: E402
from station.config import BTU1_8, BTU1_8_LED_CHANNELS  # noqa: E402

IP = "192.168.2.33"


def use():
    """Points the shared tool at BTU1-8. Changes its module state, so only here and in tests that restore it."""
    tool.use_bank(BTU1_8, IP, BTU1_8_LED_CHANNELS)


if __name__ == "__main__":
    use()
    tool.main(description=__doc__)
