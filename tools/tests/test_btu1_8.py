"""BTU1-8: AGV-02's row, wired as BTU9-16 are (owner's sheet, 2026-11-14). Buttons on 192.168.2.31 (BTU1-4) and .32
(BTU5-8), LEDs on .33. Contract v1.6 serves them as AGV 2's ROW3, with calling.dispatch.row3.calls on; with it off the
station logs and shows a press and makes no call. The walk and LED tools are the BTU9-16 ones with this row. Every module
here is loopback."""
import sys
from pathlib import Path

import pytest

from helpers import ROOT, load, raw_config
from sim_modules import SimModule
from station import config as sc
from station_rig import Rig, press_event
from test_btu9_16_button_log import press_all, stop, walk_in_background
from test_btu_io import real_doc, sim_doc

sys.path.insert(0, str(ROOT / "tools"))
import btu1_8_button_log  # noqa: E402
import btu1_8_leds_walk  # noqa: E402
import btu9_16_button_log as log  # noqa: E402
import btu9_16_leds_on as leds_on  # noqa: E402
import btu9_16_leds_walk as walk  # noqa: E402
from engine import load_config  # noqa: E402

SHEET_LEDS = {"BTU1": 0, "BTU2": 1, "BTU5": 2, "BTU6": 3, "BTU3": 6, "BTU4": 7, "BTU7": 8, "BTU8": 9}


def btu1_8_modules(n):
    """The owner's sheet: on each module four BTUs, six inputs (A B C E F G) from 0, 8, 10 and 18 (hex)."""
    modules = []
    for index, ip in enumerate((f"127.33.{n}.31", f"127.33.{n}.32")):
        names = {f"{start + offset:X}": f"BTU{1 + 4 * index + bank}.{kind}"
                 for bank, start in enumerate((0x00, 0x08, 0x10, 0x18)) for offset, kind in enumerate(sc.TYPES)}
        modules.append({"ip": ip, "di_count": 32, "do_count": 0, "di": names})
    return modules


def btu1_8_led_module(n):
    return {"ip": f"127.33.{n}.33", "do": {f"{channel:X}": f"{machine}.LED"
                                           for machine, channel in sc.BTU1_8_LED_CHANNELS.items()}}


@pytest.fixture
def row_1_8():
    saved = log.saved()
    btu1_8_button_log.use()
    yield
    log.restore(saved)


@pytest.fixture
def leds_1_8():
    saved = (walk.ROW, walk.IP, walk.WIRED_LED_CHANNELS)
    btu1_8_leds_walk.use()
    yield
    walk.ROW, walk.IP, walk.WIRED_LED_CHANNELS = saved


# -- the button walk ------------------------------------------------------------------------------------------------
def test_the_walk_is_btu1_to_btu8_on_31_and_32(row_1_8):
    assert log.EXPECTED[:7] == ("BTU1.A", "BTU1.B", "BTU1.C", "BTU1.E", "BTU1.F", "BTU1.G", "BTU2.A")
    assert log.EXPECTED[-1] == "BTU8.G" and len(log.EXPECTED) == 48
    assert log.MODULES == ("192.168.2.31", "192.168.2.32") and log.title() == "BTU1-8"
    assert log.PREFIX == "btu1-8-buttons" and log.CHECK_TOOL == "tools/btu1_8_button_check.py"


def test_the_sheet_of_2026_11_14(row_1_8):
    names = log.sheet()
    assert len(names) == 48
    assert names[("192.168.2.31", 0x00)] == "BTU1.A" and names[("192.168.2.31", 0x0D)] == "BTU2.G"
    assert names[("192.168.2.31", 0x10)] == "BTU3.A" and names[("192.168.2.31", 0x1D)] == "BTU4.G"
    assert names[("192.168.2.32", 0x05)] == "BTU5.G" and names[("192.168.2.32", 0x08)] == "BTU6.A"
    assert names[("192.168.2.32", 0x15)] == "BTU7.G" and names[("192.168.2.32", 0x1D)] == "BTU8.G"


def test_the_committed_config_holds_the_sheet_so_it_checks_the_config(row_1_8):
    mode, counts, names = log.plan_modules(load_config(ROOT / "config.json"))
    assert mode == "CONFIG" and counts == {"192.168.2.31": 32, "192.168.2.32": 32} and names == log.sheet()


def test_a_walk_on_the_sheet_wiring_passes(tmp_path, row_1_8):
    ips = ("127.33.1.31", "127.33.1.32")
    sims = {ip: SimModule(ip, di_count=32, do_count=0).start() for ip in ips}
    names = log.sheet(ips)
    config = load(tmp_path, {"host": "127.0.0.1", "port": 8099, "poll_s": 0.05, "timeout_s": 0.5,
                             "modules": log.config_blocks(names, ips)})
    try:
        result, text = walk_in_background(config, tmp_path / "walk.txt", ips,
                                          lambda: press_all(sims, {n: spot for spot, n in names.items()},
                                                            log.EXPECTED), learn=False)
        assert result == {"passed": True, "why": "all buttons seen"}, text
        assert "BTU1-8 button walk, CONFIG mode" in text and "Buttons seen: 48 of 48" in text
    finally:
        stop(sims)


def test_use_bank_wants_four_machines_per_module(row_1_8):
    with pytest.raises(ValueError, match="4 machines per module"):
        log.use_bank(sc.BTU1_8, ("192.168.2.31",), "192.168.2.33", "x", "y")


def test_the_btu9_16_walk_is_back():  # the fixture restores the shared tool
    assert log.FULL_ROW == sc.BTU9_16 and log.MODULES == ("192.168.2.41", "192.168.2.42")
    assert log.EXPECTED[0] == "BTU9.A" and log.title() == "BTU9-16" and log.PREFIX == "btu9-16-buttons"


def test_the_button_tools_cannot_write():
    for name in ("btu1_8_button_log.py", "btu1_8_button_check.py"):
        source = (ROOT / "tools" / name).read_text(encoding="utf-8")
        assert "dio_write" not in source and "write_coil" not in source and "Leds" not in source


# -- the LEDs -------------------------------------------------------------------------------------------------------
def test_the_led_channels_are_the_owners_sheet():
    assert sc.BTU1_8_LED_CHANNELS == SHEET_LEDS and btu1_8_leds_walk.IP == "192.168.2.33"


def test_the_led_walk_lights_one_btu1_8_led_at_a_time_and_ends_all_off(leds_1_8):
    assert walk.bounce() == ["BTU1", "BTU2", "BTU3", "BTU4", "BTU5", "BTU6", "BTU7", "BTU8",
                             "BTU7", "BTU6", "BTU5", "BTU4", "BTU3", "BTU2"]
    sim = SimModule("127.33.2.33", di_count=16, do_count=12).start()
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
        assert walk.run(leds, step_s=0, steps=16, out=lines.append) == 16
    finally:
        leds.close()
        sim.stop()
    assert seen[:16] == [[0], [1], [6], [7], [2], [3], [8], [9], [8], [3], [2], [7], [6], [1], [0], [1]]
    assert seen[-1] == [] and lines[-1] == "all off" and not any("MISMATCH" in line for line in lines)
    assert lines[0] == "BTU1   DO0 on" and lines[7] == "BTU8   DO9 on"
    assert {channel for channel, *_ in sim.writes()} <= {0, 1, 2, 3, 6, 7, 8, 9}


def test_all_on_lights_the_eight_and_ends_all_off(leds_1_8):
    sim = SimModule("127.33.3.33", di_count=16, do_count=12).start()
    sim.allow_writes(True)
    lines, lit = [], []
    leds = walk.Leds(sim.ip)
    try:
        leds_on.hold(leds, seconds=0.1, out=lambda text: (lines.append(text), lit.append(
            [channel for channel, on in enumerate(sim.do) if on])))
    finally:
        leds.close()
        sim.stop()
    assert lit[0] == [0, 1, 2, 3, 6, 7, 8, 9] and lines[0].startswith("all on") and "=0" not in lines[0]
    assert lit[-1] == [] and lines[-1].startswith("all off") and "=1" not in lines[-1]
    assert "BTU1=1" in lines[0] and "BTU8=1" in lines[0]
    assert {channel for channel, *_ in sim.writes()} <= {0, 1, 2, 3, 6, 7, 8, 9}


def test_the_btu9_16_leds_are_back():
    assert walk.ROW == sc.BTU9_16 and walk.IP == "192.168.2.43" and walk.WIRED_LED_CHANNELS == sc.WIRED_LED_CHANNELS


def test_the_led_tools_refuse_while_the_station_runs():
    for name in ("btu9_16_leds_on.py", "btu9_16_leds_walk.py"):
        assert "check_app_is_stopped" in (ROOT / "tools" / name).read_text(encoding="utf-8")


# -- the station config ----------------------------------------------------------------------------------------------
def test_the_committed_config_wires_btu1_8_to_agv2_with_calls_off(tmp_path):
    cc = sc.parse(load(tmp_path, real_doc()), ROOT)
    assert cc.machines[cc.machines.index("BTU1"):][:8] == sc.BTU1_8
    on31, on32 = cc.buttons["192.168.2.31"], cc.buttons["192.168.2.32"]
    assert on31[0x00] == ("BTU1", "A") and on31[0x1D] == ("BTU4", "G") and len(on31) == len(on32) == 24
    assert on32[0x08] == ("BTU6", "A") and on32[0x1D] == ("BTU8", "G")
    assert cc.leds["192.168.2.33"] == {channel: machine for machine, channel in SHEET_LEDS.items()}
    assert cc.buttons["192.168.2.33"] == {} and {cc.owner[machine] for machine in sc.BTU1_8} == {"agv2"}
    assert cc.row3_calls is False  # switched on once AGV 2 and the station have been tested together


def test_btu1_8_need_neither_btu17_24_nor_btu9_16(tmp_path):
    doc = raw_config(tmp_path)
    doc["modules"] += [*btu1_8_modules(1), btu1_8_led_module(1)]
    cc = sc.parse(load(tmp_path, doc), ROOT)
    assert cc.machines == sc.MRU_MACHINES + sc.BTU1_8


def test_btu1_8_buttons_without_their_leds_are_read_but_not_on_the_screen(tmp_path):
    doc = sim_doc(tmp_path, 2)
    doc["modules"] += btu1_8_modules(2)
    cc = sc.parse(load(tmp_path, doc), ROOT)
    assert cc.machines == sc.MACHINES and cc.buttons["127.33.2.31"][0] == ("BTU1", "A")


def test_some_btu1_8_buttons_are_refused(tmp_path):
    doc = sim_doc(tmp_path, 3)
    doc["modules"] += btu1_8_modules(3)
    del doc["modules"][-1]["di"]["1D"]
    with pytest.raises(sc.ConfigError, match="BTU1-8 buttons: found 47"):
        sc.parse(load(tmp_path, doc), ROOT)


def test_a_btu1_8_led_on_another_output_is_refused(tmp_path):
    doc = sim_doc(tmp_path, 4)
    led = btu1_8_led_module(4)
    led["do"]["4"] = led["do"].pop("6")  # BTU3 on DO4 instead of DO6
    doc["modules"] += [*btu1_8_modules(4), led]
    with pytest.raises(sc.ConfigError, match="BTU3.LED must be on channel 6"):
        sc.parse(load(tmp_path, doc), ROOT)


def test_some_btu1_8_leds_or_leds_without_buttons_are_refused(tmp_path):
    some = sim_doc(tmp_path, 5)
    led = btu1_8_led_module(5)
    del led["do"]["9"]
    some["modules"] += [*btu1_8_modules(5), led]
    with pytest.raises(sc.ConfigError, match="BTU1-8 LEDs"):
        sc.parse(load(tmp_path, some), ROOT)
    bare = sim_doc(tmp_path, 6)
    bare["modules"].append(btu1_8_led_module(6))
    with pytest.raises(sc.ConfigError, match="BTU1-8 LEDs"):
        sc.parse(load(tmp_path, bare), ROOT)


def test_two_agvs_must_list_btu1_8_only_with_row3_calls_on(tmp_path):
    def two(doc, listed, calls):
        doc["modules"] += [*btu1_8_modules(7), btu1_8_led_module(7)]
        doc["calling"]["dispatch"]["row3"] = {"calls": calls}
        agv1 = doc["calling"]["agvs"][0]
        agv1["machines"] = list(sc.MRU_MACHINES)
        doc["calling"]["agvs"].append(dict(agv1, serial="agv2", home_node="HOME-T2", machines=listed))
        return doc

    cc = sc.parse(load(tmp_path, two(raw_config(tmp_path), [], False)), ROOT)
    assert "BTU1" in cc.machines and "BTU1" not in cc.owner
    cc = sc.parse(load(tmp_path, two(raw_config(tmp_path), list(sc.BTU1_8), True)), ROOT)
    assert cc.owner["BTU1"] == "agv2" and cc.row3_calls
    with pytest.raises(sc.ConfigError, match="no AGV serves BTU1"):
        sc.parse(load(tmp_path, two(raw_config(tmp_path), [], True)), ROOT)


# -- the station ----------------------------------------------------------------------------------------------------
def wired(doc):
    doc["modules"] += [*btu1_8_modules(9), btu1_8_led_module(9)]


def test_with_row3_calls_off_a_btu1_8_press_is_logged_and_shown_and_makes_no_call(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=wired)
    try:
        rig.feed(press_event("BTU3", "C"))
        assert rig.station.calls.open_for("BTU3") is None and rig.station.calls.calls == []
        assert "calling.dispatch.row3.calls" in rig.station.notes["BTU3"][1]
        events = [e for e in rig.log_events() if e.get("machine") == "BTU3"]
        assert [e["event"] for e in events][:2] == ["press", "press_not_served"]
        tile = rig.snapshot()["machines"]["BTU3"]
        assert "panggilan tidak dibuat" in tile["note"] and tile["led_intent"] == "off"
    finally:
        rig.close()


def test_with_row3_calls_on_a_btu1_8_press_is_a_call_and_its_led_blinks(tmp_path):
    def on(doc):
        wired(doc)
        doc["calling"]["dispatch"]["row3"] = {"calls": True}

    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=on)
    try:
        rig.feed(press_event("BTU3", "C"))
        call = rig.station.calls.open_for("BTU3")
        assert call is not None and call.type == "C" and rig.station._led_intent("BTU3") == "blink"
    finally:
        rig.close()


def test_with_row3_calls_off_the_station_never_lights_a_btu1_8_led(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=wired)
    try:
        for number, machine in enumerate(sc.BTU1_8, start=1):
            rig.feed(press_event(machine, "A", rise=number))
        assert {rig.station._led_intent(machine) for machine in sc.BTU1_8} == {"off"}
    finally:
        rig.close()
