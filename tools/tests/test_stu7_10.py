"""STU7-10 tools, prepared before 192.168.2.12 and .13 are connected (owner, 2026-11-14). Buttons: STU7 .12 DI 0-5,
STU8 .12 DI 8-D, STU9 .13 DI 0-5, STU10 .13 DI 8-D. LEDs: .12 DO0 STU7, .12 DO6 STU8, .13 DO0 STU9,
.13 DO6 STU10. Not in
config.json yet, so the walk checks the sheet. Every module here is loopback."""
import sys

import pytest

from helpers import ROOT, load
from sim_modules import SimModule
from test_btu9_16_button_log import press_all, stop, walk_in_background

sys.path.insert(0, str(ROOT / "tools"))
import btu9_16_button_log as log  # noqa: E402
import all_leds_on  # noqa: E402
import btu9_16_leds_walk as walk  # noqa: E402
import stu7_10_button_log  # noqa: E402
import stu7_10_leds_walk  # noqa: E402
from engine import load_config  # noqa: E402
from station import config as sc  # noqa: E402


@pytest.fixture
def row():
    saved = log.saved()
    stu7_10_button_log.use()
    yield
    log.restore(saved)


def test_the_walk_is_stu7_to_stu10_on_12_and_13(row):
    assert log.EXPECTED[:7] == ("STU7.A", "STU7.B", "STU7.C", "STU7.E", "STU7.F", "STU7.G", "STU8.A")
    assert log.EXPECTED[-1] == "STU10.G" and len(log.EXPECTED) == 24 and log.title() == "STU7-10"
    assert log.module_counts() == {"192.168.2.12": (16, 12), "192.168.2.13": (16, 12)}


def test_the_sheet_of_2026_11_14(row):
    names = log.sheet()
    assert len(names) == 24
    assert names[("192.168.2.12", 0x00)] == "STU7.A" and names[("192.168.2.12", 0x05)] == "STU7.G"
    assert names[("192.168.2.12", 0x08)] == "STU8.A" and names[("192.168.2.12", 0x0D)] == "STU8.G"
    assert names[("192.168.2.13", 0x00)] == "STU9.A" and names[("192.168.2.13", 0x0D)] == "STU10.G"


def test_the_committed_config_names_stu7_10_as_the_sheet_so_it_walks_the_config(row):
    # Added to config.json from the sheet on 2026-11-25 (user): the walk checks the config, which is the sheet.
    mode, counts, names = log.plan_modules(load_config(ROOT / "config.json"))
    assert mode == "CONFIG" and counts == {"192.168.2.12": 16, "192.168.2.13": 16} and names == log.sheet()


def test_a_walk_on_the_sheet_passes_and_prints_the_config(tmp_path, row):
    ips = ("127.37.1.12", "127.37.1.13")
    sims = {ip: SimModule(ip, di_count=16, do_count=12).start() for ip in ips}
    config = load(tmp_path, {"host": "127.0.0.1", "port": 8099, "poll_s": 0.05, "timeout_s": 0.5,
                             "modules": [{"ip": "127.37.1.9", "di": {"0": "MRU1.A"}}]})
    names = log.sheet(ips)
    try:
        result, text = walk_in_background(config, tmp_path / "walk.txt", ips,
                                          lambda: press_all(sims, {n: spot for spot, n in names.items()},
                                                            log.EXPECTED), learn=False)
    finally:
        stop(sims)
    assert result == {"passed": True, "why": "all buttons seen"}, text
    assert "STU7-10 button walk, SHEET mode" in text and "Buttons seen: 24 of 24" in text
    assert '"ip": "127.37.1.13", "di_count": 16, "do_count": 12' in text and '"D": "STU10.G"' in text


def test_the_station_knows_stu7_10_since_v1_6():
    assert sc.BUTTON_RE.match("STU7.A") and sc.LED_RE.match("STU10.LED")
    assert sc.STU7_10 == stu7_10_button_log.STU7_10
    assert {machine: (ip, channel) for machine, channel in sc.STU7_10_LED_CHANNELS.items()
            for ip in [stu7_10_leds_walk.LEDS[machine][0]]} == stu7_10_leds_walk.LEDS


SIM_LEDS = {"STU7": ("127.37.2.12", 0), "STU8": ("127.37.2.12", 6),
            "STU9": ("127.37.2.13", 0), "STU10": ("127.37.2.13", 6)}


def sim_modules():
    sims = {ip: SimModule(ip, di_count=16, do_count=12).start() for ip in ("127.37.2.12", "127.37.2.13")}
    for sim in sims.values():
        sim.allow_writes(True)
    modules = [all_leds_on.Module(ip, channels, 12) for ip, channels in stu7_10_leds_walk.led_map(SIM_LEDS).items()]
    return sims, modules


def lit(sims):
    return {ip[-2:]: [channel for channel, on in enumerate(sim.do) if on] for ip, sim in sims.items()}


def close(sims, modules):
    for module in modules:
        module.close()
    stop(sims)


def test_the_leds_are_do0_and_do6_on_each_module():
    assert stu7_10_leds_walk.LEDS == {"STU7": ("192.168.2.12", 0), "STU8": ("192.168.2.12", 6),
                                      "STU9": ("192.168.2.13", 0), "STU10": ("192.168.2.13", 6)}


def test_the_led_walk_goes_stu7_to_stu10_and_back_and_ends_all_off():
    assert stu7_10_leds_walk.bounce() == ["STU7", "STU8", "STU9", "STU10", "STU9", "STU8"]
    sims, modules = sim_modules()
    lines, seen = [], []

    def out(text):
        lines.append(text)
        seen.append(lit(sims))

    try:
        assert stu7_10_leds_walk.run(modules, step_s=0, steps=7, out=out, leds=SIM_LEDS) == 7
    finally:
        close(sims, modules)
    assert seen[:7] == [{"12": [0], "13": []}, {"12": [6], "13": []}, {"12": [], "13": [0]}, {"12": [], "13": [6]},
                        {"12": [], "13": [0]}, {"12": [6], "13": []}, {"12": [0], "13": []}]
    assert seen[-1] == {"12": [], "13": []} and lines[-1] == "all off" and not any("MISMATCH" in x for x in lines)
    assert lines[0] == "STU7   .12 DO0 on" and lines[3] == "STU10  .13 DO6 on"
    for sim in sims.values():
        assert {channel for channel, *_ in sim.writes()} <= {0, 6}


def test_all_on_lights_the_four_and_ends_all_off():
    sims, modules = sim_modules()
    lines, seen = [], []

    def out(text):
        lines.append(text)
        seen.append(lit(sims))

    try:
        assert all_leds_on.hold(modules, seconds=0.1, out=out)
    finally:
        close(sims, modules)
    on_at = lines.index("4 LEDs on 2 modules. Ctrl+C turns them off.")
    assert seen[on_at] == {"12": [0, 6], "13": [0, 6]} and seen[-1] == {"12": [], "13": []}
    for sim in sims.values():
        assert {channel for channel, *_ in sim.writes()} <= {0, 6}


def test_the_led_tools_refuse_while_the_station_runs():
    for name in ("stu7_10_leds_walk.py", "stu7_10_leds_on.py"):
        assert "check_app_is_stopped" in (ROOT / "tools" / name).read_text(encoding="utf-8")


def test_the_btu9_16_tools_are_back():
    assert log.FULL_ROW == sc.BTU9_16 and walk.IP == "192.168.2.43"
