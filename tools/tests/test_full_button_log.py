"""tools/full_button_log.py: every button, MRU then BTU then STU, machines in any order inside a group."""
import sys

import pytest

from helpers import ROOT

sys.path.insert(0, str(ROOT / "tools"))
import btu9_16_button_log as log  # noqa: E402
import full_button_log as full  # noqa: E402
from btu_button_log import Press, summary  # noqa: E402
from engine import load_config  # noqa: E402
from station.config import TYPES  # noqa: E402


@pytest.fixture
def walk():
    saved, duration = log.saved(), log.DURATION_S
    full.use()
    yield
    log.restore(saved)
    log.DURATION_S = duration


def machine(name):
    return [f"{name}.{kind}" for kind in TYPES]


def test_the_list_is_228_buttons_mru_then_btu_then_stu():
    assert len(full.BUTTONS) == 228 and full.BUTTONS[0] == "MRU1.A" and full.BUTTONS[-1] == "STU10.G"
    assert full.BUTTONS.index("BTU1.A") == 24 and full.BUTTONS.index("STU1.A") == 24 + 144


def test_machines_in_any_order_inside_a_group_pass():
    names = machine("MRU3") + machine("MRU1") + machine("MRU4") + machine("MRU2") + machine("BTU17") + machine("BTU2")
    assert full.check_groups(names) == ([], [])


def test_a_group_out_of_order_and_a_swapped_wire_are_reported():
    problems, _ = full.check_groups(machine("MRU1") + machine("STU2") + machine("BTU5"))
    assert problems == ["BTU5.A after the STU group had started"]
    problems, _ = full.check_groups(["MRU1.A", "MRU1.C", "MRU1.B"])
    assert problems == ["expected MRU1.B, got MRU1.C", "expected MRU1.E, got MRU1.B"]


def test_a_held_repeat_is_harmless():
    assert full.check_groups(["MRU1.A", "MRU1.A", "MRU1.B"]) == ([], ["MRU1.A"])


def test_the_config_and_the_stu7_10_sheet_name_all_228(walk):
    mode, counts, names = log.plan_modules(load_config(ROOT / "config.json"))
    assert mode == "CONFIG" and sorted(names.values()) == sorted(full.BUTTONS)
    assert counts["192.168.2.12"] == 16 and counts["192.168.2.13"] == 16
    assert names[("192.168.2.13", 0x0D)] == "STU10.G"
    assert "192.168.2.43" not in counts and log.DURATION_S == 3600.0


def test_the_verdict_uses_the_group_order(walk):
    stu_first = [name for group in ("STU", "BTU", "MRU") for name in full.BUTTONS if name.startswith(group)]
    presses = [Press("192.168.2.10", i, name, float(i), "", 0.5) for i, name in enumerate(stu_first)]
    passed, lines = summary(presses, [], expected=log.EXPECTED, row=log.ROW, check=log.ORDER_CHECK)
    assert not passed and any("after the STU group had started" in line for line in lines)
    presses = [Press("192.168.2.10", i, name, float(i), "", 0.5) for i, name in enumerate(full.BUTTONS)]
    assert summary(presses, [], expected=log.EXPECTED, row=log.ROW, check=log.ORDER_CHECK)[0]


def test_the_btu7_8_19_walk_reads_32_and_51_only():
    import btu7_8_19_button_log as short
    saved = log.saved()
    try:
        short.use()
        mode, counts, names = log.plan_modules(load_config(ROOT / "config.json"))
        assert mode == "CONFIG" and set(counts) == {"192.168.2.32", "192.168.2.51"} and len(names) == 18
        assert names[("192.168.2.51", 0x0E)] == "BTU19.G" and names[("192.168.2.32", 0x10)] == "BTU7.A"
        assert log.ORDER_CHECK(machine("BTU19") + machine("BTU7") + machine("BTU8")) == ([], [])
    finally:
        log.restore(saved)
