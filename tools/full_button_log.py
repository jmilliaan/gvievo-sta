"""Walks every station button: MRU1-4, then BTU1-24, then STU1-10 (228 buttons), reading the modules directly.
Only reads inputs (FC02): it cannot change a module. The same checks and verdict as tools/btu9_16_button_log.py.

Run, with the station app STOPPED (a module takes one client):
    python3.11 tools/full_button_log.py

Press every button, one at a time, each about half a second:
  - all MRU first, then all BTU, then all STU;
  - inside a group, the machines in any order (walk the floor as it suits you);
  - on each machine, A B C E F G in that order.
A BTU press before the MRUs are done, or an STU press before the BTUs are done, is reported as out of order. So is a
machine's buttons out of A B C E F G order, which is how a swapped wire shows.

Stops when all 228 are seen, at 60 minutes (--seconds), or on Ctrl+C, and still writes the verdict. Saves
all-buttons-<date>-<time>.txt in reports/button-tests/.

Inputs come from config.json for MRU1-4, BTU1-24 and STU1-6. STU7-10 are not in config.json yet, so they come from
the owner's sheet (tools/stu7_10_button_log.py): .12 DI 0-5 STU7 and 8-D STU8, .13 DI 0-5 STU9 and 8-D STU10.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import btu9_16_button_log as tool  # noqa: E402
import stu7_10_button_log as stu7_10  # noqa: E402
from station.config import TYPES  # noqa: E402

GROUPS = (("MRU", range(1, 5)), ("BTU", range(1, 25)), ("STU", range(1, 11)))
BUTTONS = tuple(f"{group}{number}.{kind}" for group, numbers in GROUPS for number in numbers for kind in TYPES)
RANK = {group: index for index, (group, _) in enumerate(GROUPS)}
PREFIX = "all-buttons"
DURATION_S = 3600.0


def _group(machine):
    return machine.rstrip("0123456789")


def check_groups(names, expected=BUTTONS):
    """(problems, repeats): groups MRU, BTU, STU in that order, machines in any order inside a group, and
    A B C E F G in that order on each machine. A repeat of the button just pressed is harmless."""
    problems, repeats = [], []
    rank, done, previous, late = 0, {}, None, set()
    for name in names:
        if name == previous:
            repeats.append(name)
            continue
        previous = name
        machine, kind = name.split(".")
        group = _group(machine)
        if RANK[group] < rank and machine not in late:  # once per machine
            late.add(machine)
            problems.append(f"{name} after the {GROUPS[rank][0]} group had started")
        rank = max(rank, RANK[group])
        want, got = done.get(machine, 0), TYPES.index(kind)
        if got != want:
            wanted = f"{machine}.{TYPES[want]}" if want < len(TYPES) else f"nothing more on {machine}"
            problems.append(f"expected {wanted}, got {name}")
        done[machine] = max(want, got + 1)
    return problems, repeats


def stu7_10_sheet():
    """{(ip, channel): name} for STU7-10 from the sheet, and {ip: di count}."""
    names = {(stu7_10.MODULES[module], start + offset): f"{machine}.{kind}"
             for machine, (module, start) in zip(stu7_10.STU7_10, stu7_10.LAYOUT)
             for offset, kind in enumerate(TYPES)}
    return names, dict(zip(stu7_10.MODULES, stu7_10.DI_COUNTS))


def use():
    """Points the shared tool at every button. Changes its module state: tests save and restore it (tool.saved)."""
    tool.use_buttons(BUTTONS, PREFIX, "All buttons, MRU then BTU then STU")
    tool.ORDER_CHECK = check_groups
    tool.ORDER_NOTE = "MRU1-4, then BTU1-24, then STU1-10. Machines in any order inside a group, each A B C E F G"
    tool.EXTRA_NAMES, tool.EXTRA_INPUTS = stu7_10_sheet()
    tool.DURATION_S = DURATION_S


if __name__ == "__main__":
    use()
    tool.main(description=__doc__)
