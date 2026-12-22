"""Replays a logs/state-YYYY-MM-DD.jsonl file through the mapping table.

Run: python3 tools/tests/replay_state_log.py logs/state-2026-11-05.jsonl MRU3-20261105T081530
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # the repo

from station.mapping import map_state  # noqa: E402


def replay(path, order_id):
    """One (header, row number, call state) per change, as the station would have seen it."""
    shown = False
    results = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            state = json.loads(line.strip("\0 "))  # a power cut leaves NUL bytes, or half a line
        except ValueError:
            continue
        if state["operatingMode"] == "STARTUP":
            continue
        shown = shown or state["orderId"] == order_id
        row = map_state(order_id, shown, state)
        if not results or results[-1][1] != row.number:
            results.append((state["headerId"], row.number, row.call_state))
    return results


if __name__ == "__main__":
    for header, number, call_state in replay(sys.argv[1], sys.argv[2]):
        print(f"header {header}: row {number} {call_state}")
