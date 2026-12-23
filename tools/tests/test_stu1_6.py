"""STU1-6: AGV-02's, facing BTU1-6 (owner's sheet, 2026-11-14). Buttons on 192.168.2.21 (STU1-4, 32 DI) and .22 (STU5-6,
16 DI), LEDs on .22's outputs. No order can name them yet (contract v1.5), so the station logs and shows a press and
never makes a call. The walk and LED tools are the BTU9-16 ones with this layout. Every module here is loopback."""
import sys

import pytest

from helpers import ROOT, load, raw_config
from sim_modules import SimModule
from station import config as sc
from station_rig import Rig, press_event
from test_btu9_16_button_log import press_all, stop, walk_in_background
from test_btu_io import real_doc, sim_doc

sys.path.insert(0, str(ROOT / "tools"))
import btu9_16_button_log as log  # noqa: E402
import btu9_16_leds_on as leds_on  # noqa: E402
import btu9_16_leds_walk as walk  # noqa: E402
import stu1_6_button_log  # noqa: E402
import stu1_6_leds_walk  # noqa: E402
from engine import load_config  # noqa: E402

SHEET_LEDS = {"STU1": 1, "STU2": 2, "STU3": 3, "STU4": 7, "STU5": 8, "STU6": 9}


def stu_modules(n):
    """The owner's sheet: STU1-4 on a 32 DI module from 0, 8, 10 and 18 (hex); STU5-6 on a 16 DI 12 DO module from 0
    and 8, which also drives the six LEDs."""
    def names(machines):
        return {f"{start + offset:X}": f"{machine}.{kind}"
                for machine, start in machines for offset, kind in enumerate(sc.TYPES)}

    return [
        {"ip": f"127.34.{n}.21", "di_count": 32, "do_count": 0,
         "di": names([("STU1", 0x00), ("STU2", 0x08), ("STU3", 0x10), ("STU4", 0x18)])},
        {"ip": f"127.34.{n}.22", "di_count": 16, "do_count": 12, "di": names([("STU5", 0x00), ("STU6", 0x08)]),
         "do": {f"{channel:X}": f"{machine}.LED" for machine, channel in sc.STU1_6_LED_CHANNELS.items()}},
    ]


@pytest.fixture
def row_stu():
    saved = log.saved()
    stu1_6_button_log.use()
    yield
    log.restore(saved)


@pytest.fixture
def leds_stu():
    saved = (walk.ROW, walk.IP, walk.WIRED_LED_CHANNELS)
    stu1_6_leds_walk.use()
    yield
    walk.ROW, walk.IP, walk.WIRED_LED_CHANNELS = saved


# -- the button walk ------------------------------------------------------------------------------------------------
def test_the_walk_is_stu1_to_stu6_on_21_and_22(row_stu):
    assert log.EXPECTED[:7] == ("STU1.A", "STU1.B", "STU1.C", "STU1.E", "STU1.F", "STU1.G", "STU2.A")
    assert log.EXPECTED[-1] == "STU6.G" and len(log.EXPECTED) == 36
    assert log.MODULES == ("192.168.2.21", "192.168.2.22") and log.title() == "STU1-6"
    assert log.module_counts() == {"192.168.2.21": (32, 0), "192.168.2.22": (16, 12)}
    assert log.PREFIX == "stu1-6-buttons" and log.CHECK_TOOL == "tools/stu1_6_button_check.py"


def test_the_sheet_of_2026_11_14(row_stu):
    names = log.sheet()
    assert len(names) == 36
    assert names[("192.168.2.21", 0x00)] == "STU1.A" and names[("192.168.2.21", 0x0D)] == "STU2.G"
    assert names[("192.168.2.21", 0x10)] == "STU3.A" and names[("192.168.2.21", 0x1D)] == "STU4.G"
    assert names[("192.168.2.22", 0x00)] == "STU5.A" and names[("192.168.2.22", 0x05)] == "STU5.G"
    assert names[("192.168.2.22", 0x08)] == "STU6.A" and names[("192.168.2.22", 0x0D)] == "STU6.G"
    assert max(channel for ip, channel in names if ip == "192.168.2.22") < 16


def test_the_committed_config_holds_the_sheet_so_it_checks_the_config(row_stu):
    mode, counts, names = log.plan_modules(load_config(ROOT / "config.json"))
    assert mode == "CONFIG" and counts == {"192.168.2.21": 32, "192.168.2.22": 16} and names == log.sheet()


def test_with_no_stu_in_the_config_it_walks_the_sheet_and_prints_both_modules(tmp_path, row_stu):
    ips = ("127.34.1.21", "127.34.1.22")
    sims = {"127.34.1.21": SimModule(ips[0], di_count=32, do_count=0).start(),
            "127.34.1.22": SimModule(ips[1], di_count=16, do_count=12).start()}
    config = load(tmp_path, {"host": "127.0.0.1", "port": 8099, "poll_s": 0.05, "timeout_s": 0.5,
                             "modules": [{"ip": "127.34.1.9", "di": {"0": "MRU1.A"}}]})
    names = log.sheet(ips)
    try:
        result, text = walk_in_background(config, tmp_path / "walk.txt", ips,
                                          lambda: press_all(sims, {n: spot for spot, n in names.items()},
                                                            log.EXPECTED), learn=False)
        assert result == {"passed": True, "why": "all buttons seen"}, text
        assert "STU1-6 button walk, SHEET mode" in text and "Buttons seen: 36 of 36" in text
        assert '"ip": "127.34.1.22", "di_count": 16, "do_count": 12' in text and '"D": "STU6.G"' in text
    finally:
        stop(sims)


def test_use_layout_refuses_a_machine_past_the_last_input(row_stu):
    with pytest.raises(ValueError, match="outside module"):
        log.use_layout(sc.STU1_6, [(0, 0), (0, 8), (0, 0x10), (0, 0x18), (1, 0), (1, 0x0C)],
                       stu1_6_button_log.MODULES, (32, 16), (0, 12), "x", "y", "z")


def test_the_btu9_16_walk_is_back():  # the fixtures restore the shared tool
    assert log.FULL_ROW == sc.BTU9_16 and log.MODULES == ("192.168.2.41", "192.168.2.42")
    assert log.module_counts() == {"192.168.2.41": (32, 0), "192.168.2.42": (32, 0)} and log.title() == "BTU9-16"


def test_the_button_tools_cannot_write():
    for name in ("stu1_6_button_log.py", "stu1_6_button_check.py"):
        source = (ROOT / "tools" / name).read_text(encoding="utf-8")
        assert "dio_write" not in source and "write_coil" not in source and "Leds" not in source


# -- the LEDs -------------------------------------------------------------------------------------------------------
def test_the_led_channels_are_as_wired():  # owner, 2026-12-23: DO0 is empty
    assert sc.STU1_6_LED_CHANNELS == SHEET_LEDS and stu1_6_leds_walk.IP == "192.168.2.22"


def test_the_led_walk_lights_one_stu_led_at_a_time_and_ends_all_off(leds_stu):
    assert walk.bounce() == ["STU1", "STU2", "STU3", "STU4", "STU5", "STU6", "STU5", "STU4", "STU3", "STU2"]
    sim = SimModule("127.34.2.22", di_count=16, do_count=12).start()
    sim.allow_writes(True)
    lines, seen = [], []
    leds = walk.Leds(sim.ip)
    real_show = leds.show

    def show(machine):
        outputs = real_show(machine)
        seen.append([channel for channel, on in enumerate(sim.do) if on])
        return outputs

    leds.show = show
    try:
        assert walk.run(leds, step_s=0, steps=11, out=lines.append) == 11
    finally:
        leds.close()
        sim.stop()
    assert seen[:11] == [[1], [2], [3], [7], [8], [9], [8], [7], [3], [2], [1]]
    assert seen[-1] == [] and lines[-1] == "all off" and not any("MISMATCH" in line for line in lines)
    assert lines[0] == "STU1   DO1 on" and lines[5] == "STU6   DO9 on"
    assert {channel for channel, *_ in sim.writes()} <= {1, 2, 3, 7, 8, 9}


def test_all_on_lights_the_six_and_ends_all_off(leds_stu):
    sim = SimModule("127.34.3.22", di_count=16, do_count=12).start()
    sim.allow_writes(True)
    lines, lit = [], []
    leds = walk.Leds(sim.ip)
    try:
        leds_on.hold(leds, seconds=0.1, out=lambda text: (lines.append(text), lit.append(
            [channel for channel, on in enumerate(sim.do) if on])))
    finally:
        leds.close()
        sim.stop()
    assert lit[0] == [1, 2, 3, 7, 8, 9] and "STU1=1" in lines[0] and "STU6=1" in lines[0] and "=0" not in lines[0]
    assert lit[-1] == [] and lines[-1].startswith("all off") and "=1" not in lines[-1]
    assert {channel for channel, *_ in sim.writes()} <= {1, 2, 3, 7, 8, 9}


def test_the_btu9_16_leds_are_back():
    assert walk.ROW == sc.BTU9_16 and walk.IP == "192.168.2.43" and walk.WIRED_LED_CHANNELS == sc.WIRED_LED_CHANNELS


# -- the station config ----------------------------------------------------------------------------------------------
def test_the_committed_config_wires_stu1_6_to_agv2_with_calls_on(tmp_path):
    cc = sc.parse(load(tmp_path, real_doc()), ROOT)
    assert cc.machines[-10:-4] == sc.STU1_6 and cc.machines[-4:] == sc.STU7_10
    on21, on22 = cc.buttons["192.168.2.21"], cc.buttons["192.168.2.22"]
    assert on21[0x00] == ("STU1", "A") and on21[0x1D] == ("STU4", "G") and len(on21) == 24
    assert on22[0x00] == ("STU5", "A") and on22[0x0D] == ("STU6", "G") and len(on22) == 12
    assert cc.leds["192.168.2.22"] == {channel: machine for machine, channel in SHEET_LEDS.items()}
    assert cc.leds["192.168.2.21"] == {} and {cc.owner[machine] for machine in sc.STU1_6} == {"agv2"}
    assert cc.row3_calls is True and cc.row3_pair_wait_s == 240  # user, 2026-11-25


def test_stu1_6_need_no_other_row(tmp_path):
    doc = raw_config(tmp_path)
    doc["modules"] += stu_modules(1)
    assert sc.parse(load(tmp_path, doc), ROOT).machines == sc.MRU_MACHINES + sc.STU1_6


def test_some_stu_buttons_are_refused(tmp_path):
    doc = sim_doc(tmp_path, 2)
    doc["modules"] += stu_modules(2)
    del doc["modules"][-1]["di"]["D"]
    with pytest.raises(sc.ConfigError, match="STU1-6 buttons: found 35"):
        sc.parse(load(tmp_path, doc), ROOT)


def test_a_stu_led_on_another_output_is_refused(tmp_path):
    doc = sim_doc(tmp_path, 3)
    modules = stu_modules(3)
    modules[1]["do"]["6"] = modules[1]["do"].pop("7")  # STU4 on DO6 instead of DO7
    doc["modules"] += modules
    with pytest.raises(sc.ConfigError, match="STU4.LED must be on channel 7"):
        sc.parse(load(tmp_path, doc), ROOT)


def test_some_stu_leds_or_leds_without_buttons_are_refused(tmp_path):
    some = sim_doc(tmp_path, 4)
    modules = stu_modules(4)
    del modules[1]["do"]["8"]
    some["modules"] += modules
    with pytest.raises(sc.ConfigError, match="STU1-6 LEDs"):
        sc.parse(load(tmp_path, some), ROOT)
    bare = sim_doc(tmp_path, 5)
    leds_only = stu_modules(5)[1]
    del leds_only["di"]
    bare["modules"].append(leds_only)
    with pytest.raises(sc.ConfigError, match="STU1-6 LEDs"):
        sc.parse(load(tmp_path, bare), ROOT)


@pytest.mark.parametrize("name", ["STU11.A", "STU0.A", "STU1.D"])
def test_stus_outside_the_sheet_are_refused(tmp_path, name):
    doc = sim_doc(tmp_path, 6)
    doc["modules"].append({"ip": "127.34.6.21", "di_count": 32, "do_count": 0, "di": {"0": name}})
    with pytest.raises(sc.ConfigError, match="not a button name"):
        sc.parse(load(tmp_path, doc), ROOT)


# -- the station ----------------------------------------------------------------------------------------------------
def wired(doc):
    doc["modules"] += stu_modules(9)


def test_with_row3_calls_off_a_stu_press_is_logged_and_shown_and_makes_no_call(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=wired)
    try:
        rig.feed(press_event("STU5", "B"))
        assert rig.station.calls.calls == []
        assert "calling.dispatch.row3.calls" in rig.station.notes["STU5"][1]
        events = [e for e in rig.log_events() if e.get("machine") == "STU5"]
        assert [e["event"] for e in events][:2] == ["press", "press_not_served"]
        tile = rig.snapshot()["machines"]["STU5"]
        assert "panggilan tidak dibuat" in tile["note"] and tile["led_intent"] == "off"
    finally:
        rig.close()


def test_the_all_on_tool_has_the_wired_outputs():
    import stu1_6_leds_on
    assert stu1_6_leds_on.LEDS == sc.STU1_6_LED_CHANNELS and stu1_6_leds_on.IP == "192.168.2.22"
