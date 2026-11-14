"""tools/problem_buttons_log.py: a walk of single buttons (BTU4.C, STU2.F, STU5, STU6) across three modules, checked
against config.json. Loopback only, against simulated modules."""
import sys
import time

import pytest

from helpers import ROOT, load
from sim_modules import SimModule
from test_btu9_16_button_log import stop, walk_in_background

sys.path.insert(0, str(ROOT / "tools"))
import btu9_16_button_log as log  # noqa: E402
import problem_buttons_log  # noqa: E402
from engine import load_config  # noqa: E402

IPS = ("127.35.1.31", "127.35.1.21", "127.35.1.22")
# As config.json has them: BTU4 from DI 18 on .31, STU2 from 8 on .21, STU5 from 0 and STU6 from 8 on .22.
STARTS = {"BTU4": (0, 0x18), "STU2": (1, 0x08), "STU5": (2, 0x00), "STU6": (2, 0x08)}


@pytest.fixture
def problem():
    saved = log.saved()
    problem_buttons_log.use()
    yield
    log.restore(saved)


def place(name):
    machine, kind = name.split(".")
    module, start = STARTS[machine]
    return IPS[module], start + "ABCEFG".index(kind)


def sims_and_config(tmp_path):
    sims = {IPS[0]: SimModule(IPS[0], di_count=32, do_count=0).start(),
            IPS[1]: SimModule(IPS[1], di_count=32, do_count=0).start(),
            IPS[2]: SimModule(IPS[2], di_count=16, do_count=12).start()}
    di = {ip: {} for ip in IPS}
    for machine in STARTS:  # whole machines, as in config.json: the walk names only its 14
        for kind in "ABCEFG":
            ip, channel = place(f"{machine}.{kind}")
            di[ip][f"{channel:X}"] = f"{machine}.{kind}"
    modules = [{"ip": IPS[0], "di_count": 32, "do_count": 0, "di": di[IPS[0]]},
               {"ip": IPS[1], "di_count": 32, "do_count": 0, "di": di[IPS[1]]},
               {"ip": IPS[2], "di_count": 16, "do_count": 12, "di": di[IPS[2]]}]
    return sims, load(tmp_path, {"host": "127.0.0.1", "port": 8099, "poll_s": 0.05, "timeout_s": 0.5,
                                 "modules": modules})


def press(sims, names):
    for name in names:
        ip, channel = place(name)
        sims[ip].press(channel, 0.12)
        time.sleep(0.16)


def test_the_list_is_the_fourteen_problem_buttons(problem):
    assert log.EXPECTED == ("BTU4.C", "STU2.F", "STU5.A", "STU5.B", "STU5.C", "STU5.E", "STU5.F", "STU5.G",
                            "STU6.A", "STU6.B", "STU6.C", "STU6.E", "STU6.F", "STU6.G")
    assert log.ROW == ("BTU4", "STU2", "STU5", "STU6") and log.PREFIX == "problem-buttons"


def test_the_committed_config_names_all_fourteen(problem):
    mode, counts, names = log.plan_modules(load_config(ROOT / "config.json"))
    assert mode == "CONFIG" and counts == {"192.168.2.31": 32, "192.168.2.21": 32, "192.168.2.22": 16}
    assert names[("192.168.2.31", 0x1A)] == "BTU4.C" and names[("192.168.2.21", 0x0C)] == "STU2.F"
    assert names[("192.168.2.22", 0x00)] == "STU5.A" and names[("192.168.2.22", 0x0D)] == "STU6.G"
    assert len(names) == 14


def test_a_walk_of_the_fourteen_passes_and_shows_only_them(tmp_path, problem):
    sims, config = sims_and_config(tmp_path)
    try:
        result, text = walk_in_background(config, tmp_path / "walk.txt", None, lambda: press(sims, log.EXPECTED),
                                          learn=False, modules=3)
    finally:
        stop(sims)
    assert result == {"passed": True, "why": "all buttons seen"}, text
    assert "BTU4.C, STU2.F, STU5 and STU6 button walk, CONFIG mode" in text and "Buttons seen: 14 of 14" in text
    verdict = text.split("RESULT")[1]
    assert "BTU4  C:ok\n" in verdict and "STU2  F:ok\n" in verdict and "STU5  A:ok  B:ok  C:ok  E:ok  F:ok  G:ok" in verdict


def test_a_press_on_another_button_does_not_pass(tmp_path, problem):
    sims, config = sims_and_config(tmp_path)
    order = list(log.EXPECTED)
    order.insert(1, "BTU4.B")  # a neighbour of BTU4.C, not in the list
    try:
        result, text = walk_in_background(config, tmp_path / "stray.txt", None, lambda: press(sims, order),
                                          learn=False, modules=3, seconds=12)
    finally:
        stop(sims)
    assert not result["passed"] and "127.35.1.31 DI 19 (unassigned)" in text, text


def test_refuses_a_config_without_the_buttons_and_learn_mode(tmp_path, problem):
    bare = load(tmp_path, {"host": "127.0.0.1", "port": 8099, "poll_s": 0.05, "timeout_s": 0.5,
                           "modules": [{"ip": "127.35.1.9", "di": {"0": "MRU1.A"}}]})
    with pytest.raises(log.Refused, match="name every button in config.json"):
        log.plan_modules(bare)
    with pytest.raises(log.Refused, match="no learn mode"):
        log.plan_modules(load_config(ROOT / "config.json"), learn=True)


def test_use_buttons_refuses_bad_names(problem):
    with pytest.raises(ValueError):
        log.use_buttons(("STU5.D",), "x", "y")
    with pytest.raises(ValueError):
        log.use_buttons(("STU5.A", "STU5.A"), "x", "y")


def test_the_btu9_16_walk_is_back():
    assert log.BUTTONS_ONLY == "" and log.EXPECTED[0] == "BTU9.A" and log.title() == "BTU9-16"
