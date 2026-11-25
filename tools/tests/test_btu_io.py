"""BTU17 to BTU24: two 32 DI modules for the buttons, one 16 DI 12 DO module for the LEDs. Every address here is loopback."""
import json
import socket
import time

import pytest

import engine
from helpers import ROOT, clone, load, raw_config, start_sims, wait_until
from station import config as sc
from station.core import Station
from station.dio_write import APPROVAL_FILE, CoilWriter, outputs_approved
from station.presses import Press

TYPES = "ABCEFG"
BANKS = ((0x00, "BTU17", "BTU21"), (0x10, "BTU18", "BTU22"), (0x08, "BTU19", "BTU23"), (0x18, "BTU20", "BTU24"))
REAL = ("192.168.2.51", "192.168.2.52", "192.168.2.53")


def real_doc():
    """The committed config with the MQTT login out of the way, since this test only looks at its IO."""
    doc = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    doc["calling"].update(enabled=True)
    doc["calling"]["mqtt"]["enabled"] = False
    doc["calling"]["dispatch"]["send_orders"] = False
    return doc


def btu_modules(button_a, button_b, leds):
    def buttons(index):
        names = {}
        for start, *machines in BANKS:
            for offset, kind in enumerate(TYPES):
                names[f"{start + offset:X}"] = f"{machines[index]}.{kind}"
        return names

    return [
        {"ip": button_a, "di_count": 32, "do_count": 0, "di": buttons(0)},
        {"ip": button_b, "di_count": 32, "do_count": 0, "di": buttons(1)},
        {"ip": leds, "do": {f"{i + 4:X}": f"BTU{17 + i}.LED" for i in range(8)}},
    ]


def sim_doc(tmp_path, n, **kwargs):
    doc = raw_config(tmp_path, **kwargs)
    doc["modules"] += btu_modules(f"127.21.{n}.51", f"127.21.{n}.52", f"127.21.{n}.53")
    return doc


# -- the committed map ---------------------------------------------------------
# The site wiring, walk-tested 2026-11-13 (btu-buttons-20261113-*.txt). On cramped connectors F and/or G sit one input
# up: BTU19 F G, BTU22 F G, BTU23 G, BTU24 G. BTU22 is on .52 inputs 8-E and BTU23 on 10-16 (owner, 2026-11-13).
SHIFTED = {"BTU19": "FG", "BTU22": "FG", "BTU23": "G", "BTU24": "G"}
SITE_BANKS = ((0x00, "BTU17", "BTU21"), (0x10, "BTU18", "BTU23"), (0x08, "BTU19", "BTU22"), (0x18, "BTU20", "BTU24"))


def site_inputs(start, machine):
    return {start + offset + (1 if kind in SHIFTED.get(machine, "") else 0): (machine, kind)
            for offset, kind in enumerate(TYPES)}


def test_the_committed_config_has_the_owners_map(tmp_path):
    cc = sc.parse(load(tmp_path, real_doc()), ROOT)
    assert cc.machines == sc.MACHINES + sc.BTU9_16 + sc.BTU1_8 + sc.STU1_6 + sc.STU7_10 and len(cc.machines) == 38
    for module, column in ((REAL[0], 1), (REAL[1], 2)):
        expected = {}
        for bank in SITE_BANKS:
            expected.update(site_inputs(bank[0], bank[column]))
        assert cc.buttons[module] == expected
    assert cc.leds[REAL[2]] == {i + 4: f"BTU{17 + i}" for i in range(8)}
    assert cc.buttons[REAL[2]] == {} and cc.leds[REAL[0]] == {} and cc.leds[REAL[1]] == {}


def test_the_committed_input_modules_have_32_inputs_and_no_outputs(tmp_path):
    modules = {m["ip"]: m for m in load(tmp_path, real_doc())["modules"]}
    for ip in REAL[:2]:
        assert len(modules[ip]["di"]) == 32 and modules[ip]["do"] == []
    assert len(modules[REAL[2]]["di"]) == 16 and len(modules[REAL[2]]["do"]) == 12
    assert len(modules["192.168.2.10"]["di"]) == 16 and len(modules["192.168.2.10"]["do"]) == 12


# -- config checks -------------------------------------------------------------
def test_a_config_without_btus_still_works(tmp_path):
    cc = sc.parse(load(tmp_path, raw_config(tmp_path)), ROOT)
    assert cc.machines == sc.MRU_MACHINES


def test_one_btu_missing_is_refused(tmp_path):
    doc = sim_doc(tmp_path, 1)
    del doc["modules"][2]["di"]["0"]
    with pytest.raises(sc.ConfigError, match="BTU17.A"):
        sc.parse(load(tmp_path, doc), ROOT)


def test_a_btu_led_on_another_machines_output_is_refused(tmp_path):
    doc = sim_doc(tmp_path, 2)
    doc["modules"][4]["do"]["4"], doc["modules"][4]["do"]["5"] = "BTU18.LED", "BTU17.LED"
    with pytest.raises(sc.ConfigError, match="must be on channel"):
        sc.parse(load(tmp_path, doc), ROOT)


@pytest.mark.parametrize("name", ["BTU0.A", "BTU25.A", "BTU16.D"])  # BTU1-8 are named since 2026-11-14
def test_inactive_btus_are_refused(tmp_path, name):
    doc = sim_doc(tmp_path, 3)
    doc["modules"][2]["di"]["1F"] = name
    with pytest.raises(sc.ConfigError, match=name):
        sc.parse(load(tmp_path, doc), ROOT)


# -- BTU9-16: buttons wired, never served (BTU9-16-PLAN.md) --------------------------
def btu9_16_modules(n):
    """The owner's sheet of 2026-11-13: on each module four BTUs, six inputs from 0, 8, 10 and 18 (hex)."""
    modules = []
    for index, ip in enumerate((f"127.22.{n}.41", f"127.22.{n}.42")):
        names = {}
        for bank, start in enumerate((0x00, 0x08, 0x10, 0x18)):
            for offset, kind in enumerate(TYPES):
                names[f"{start + offset:X}"] = f"BTU{9 + 4 * index + bank}.{kind}"
        modules.append({"ip": ip, "di_count": 32, "do_count": 0, "di": names})
    return modules


def test_the_committed_config_wires_and_serves_btu9_16(tmp_path):
    cc = sc.parse(load(tmp_path, real_doc()), ROOT)
    assert cc.machines == sc.MACHINES + sc.BTU9_16 + sc.BTU1_8 + sc.STU1_6 + sc.STU7_10 and cc.btu9_16_calls is True
    on41, on42 = cc.buttons["192.168.2.41"], cc.buttons["192.168.2.42"]
    assert on41[0x00] == ("BTU9", "A") and on41[0x0D] == ("BTU10", "G") and on41[0x1D] == ("BTU12", "G")
    assert on42[0x10] == ("BTU15", "A") and on42[0x1D] == ("BTU16", "G") and len(on41) == len(on42) == 24
    assert cc.leds["192.168.2.41"] == {} and cc.leds["192.168.2.42"] == {}
    # The owner's sheet of 2026-11-14 for .43; DO4, DO5, DOA and DOB unused
    assert cc.leds["192.168.2.43"] == {0: "BTU9", 1: "BTU10", 2: "BTU13", 3: "BTU14",
                                       6: "BTU11", 7: "BTU12", 8: "BTU15", 9: "BTU16"}
    assert cc.buttons["192.168.2.43"] == {}


def test_some_btu9_16_buttons_without_the_rest_are_refused(tmp_path):
    doc = sim_doc(tmp_path, 20)
    doc["modules"] += btu9_16_modules(20)
    del doc["modules"][-1]["di"]["1D"]
    with pytest.raises(sc.ConfigError, match="BTU9-16 buttons: found 47"):
        sc.parse(load(tmp_path, doc), ROOT)


def btu9_16_led_module(n):
    return {"ip": f"127.22.{n}.43", "do": {f"{channel:X}": f"{machine}.LED"
                                           for machine, channel in sc.WIRED_LED_CHANNELS.items()}}


def test_btu9_16_leds_with_their_buttons_are_accepted_and_not_served(tmp_path):
    doc = sim_doc(tmp_path, 21)
    doc["modules"] += [*btu9_16_modules(21), btu9_16_led_module(21)]
    cc = sc.parse(load(tmp_path, doc), ROOT)
    assert sorted(cc.leds["127.22.21.43"]) == [0, 1, 2, 3, 6, 7, 8, 9]
    assert cc.machines == sc.MACHINES + sc.BTU9_16 and cc.btu9_16_calls is False


def test_a_btu9_16_led_on_another_output_is_refused(tmp_path):
    doc = sim_doc(tmp_path, 23)
    led = btu9_16_led_module(23)
    led["do"]["4"] = led["do"].pop("3")  # BTU14 on DO4 instead of DO3
    doc["modules"] += [*btu9_16_modules(23), led]
    with pytest.raises(sc.ConfigError, match="BTU14.LED must be on channel 3"):
        sc.parse(load(tmp_path, doc), ROOT)


def test_some_btu9_16_leds_are_refused(tmp_path):
    doc = sim_doc(tmp_path, 24)
    led = btu9_16_led_module(24)
    del led["do"]["9"]
    doc["modules"] += [*btu9_16_modules(24), led]
    with pytest.raises(sc.ConfigError, match="BTU9-16 LEDs"):
        sc.parse(load(tmp_path, doc), ROOT)


def test_btu9_16_leds_without_their_buttons_are_refused(tmp_path):
    doc = sim_doc(tmp_path, 25)
    doc["modules"].append(btu9_16_led_module(25))
    with pytest.raises(sc.ConfigError, match="and their buttons"):
        sc.parse(load(tmp_path, doc), ROOT)


def test_btu9_16_leds_stay_off_after_a_press(tmp_path):
    doc = sim_doc(tmp_path, 26)
    doc["modules"] += [*btu9_16_modules(26), btu9_16_led_module(26)]
    doc["calling"]["dispatch"]["btu"]["calls"] = True
    config = load(tmp_path, doc)
    station = Station(config, sc.parse(config, tmp_path / "app"))
    try:
        station.begin()
        station.put(Press("BTU11", "A", 0x10, 0.0, 0.1, 1))
        station.step()
        assert station.calls.open_calls() == []  # btu9_16_calls is off
        assert all(station._led_intent(machine) == "off" for machine in sc.BTU9_16)
        assert "panggilan BTU9-16 nonaktif" in station.notes["BTU11"][1]
        assert station.snapshot["machines"]["BTU11"]["led_intent"] == "off"
    finally:
        station.close()


def test_a_btu9_16_press_makes_no_call_even_with_btu_calls_on(tmp_path):
    doc = sim_doc(tmp_path, 22)
    doc["modules"] += btu9_16_modules(22)
    doc["calling"]["dispatch"]["btu"]["calls"] = True
    config = load(tmp_path, doc)
    station = Station(config, sc.parse(config, tmp_path / "app"))
    try:
        station.begin()
        station.put(Press("BTU15", "C", 0x12, 0.0, 0.1, 1))
        station.step()
        assert station.calls.open_calls() == []
        assert "LED BTU9-16 tidak ada di config" in station.notes["BTU15"][1]
        assert "BTU15" not in station.snapshot["machines"]
    finally:
        station.close()


def test_a_machines_buttons_must_share_a_module(tmp_path):
    doc = sim_doc(tmp_path, 4)
    doc["modules"][2]["di"]["0"] = "BTU21.A"
    doc["modules"][3]["di"]["0"] = "BTU17.A"
    with pytest.raises(sc.ConfigError, match="one module"):
        sc.parse(load(tmp_path, doc), ROOT)


@pytest.mark.parametrize("value", [-1, 65, True, "32"])
def test_a_bad_channel_count_is_refused(tmp_path, value):
    doc = {"modules": [{"ip": "1", "di_count": value}]}
    with pytest.raises(ValueError, match="di_count"):
        load(tmp_path, doc)


def test_a_channel_past_the_count_is_refused(tmp_path):
    with pytest.raises(ValueError, match="out of range"):
        load(tmp_path, {"modules": [{"ip": "1", "di_count": 32, "di": {"20": "x"}}]})


# -- the poller ----------------------------------------------------------------
def test_32_inputs_and_no_outputs_through_modbus(tmp_path):
    config = load(tmp_path, sim_doc(tmp_path, 5, calling=False))
    sims = start_sims(config)
    ip = config["modules"][2]["ip"]
    eng = engine.Engine(config)
    eng.start()
    try:
        sims[ip].set_di(0x1D, True)
        sims[ip].set_di(0x10, True)
        wait_until(lambda: (eng.snapshot()["modules"][2]["di"] or [False] * 32)[0x1D], what="DI 1D on")
        module = eng.snapshot()["modules"][2]
        assert [i for i, on in enumerate(module["di"]) if on] == [0x10, 0x1D]
        assert module["do"] == [] and module["online"]
        time.sleep(0.2)
        assert eng.snapshot()["modules"][2]["online"] and sims[ip].forbidden() == []  # never sent FC01
    finally:
        for poller in eng.pollers:
            poller.stop()
        for sim in sims.values():
            sim.stop()


# -- a press -------------------------------------------------------------------
def press_on_a_station(tmp_path, n, **flags):
    doc = sim_doc(tmp_path, n, **flags)
    config = load(tmp_path, doc)
    cc = sc.parse(config, tmp_path / "app")
    return Station(config, cc), cc


def test_a_btu_press_makes_no_call_and_says_why(tmp_path):
    station, _ = press_on_a_station(tmp_path, 6)
    try:
        station.begin()
        station.put(Press("BTU17", "A", 0, 0.0, 0.1, 1))
        station.step()
        assert station.calls.open_calls() == []
        assert "panggilan BTU nonaktif" in station.snapshot["machines"]["BTU17"]["note"]
        assert station.snapshot["machines"]["BTU17"]["led_intent"] == "off"
    finally:
        station.close()


def test_a_btu_press_does_not_hold_up_an_mru_call(tmp_path):
    station, _ = press_on_a_station(tmp_path, 7)
    try:
        station.begin()
        station.put(Press("BTU24", "G", 0x1D, 0.0, 0.1, 1))
        station.put(Press("MRU1", "A", 0, 0.1, 0.1, 2))
        station.step()
        assert [call.machine for call in station.calls.open_calls()] == ["MRU1"]
    finally:
        station.close()


def test_buttons_and_led_on_different_modules_report_separately(tmp_path):
    config = load(tmp_path, sim_doc(tmp_path, 8))
    sims = start_sims({"modules": config["modules"][2:3] + config["modules"][4:]})  # the second button module is away
    cc = sc.parse(config, tmp_path / "app")
    station = Station(config, cc)
    eng = engine.Engine(config, hooks=station.hooks())
    station.attach_engine(eng)
    eng.start()
    station.begin()
    try:
        wait_until(lambda: eng.snapshot()["modules"][2]["online"] and eng.snapshot()["modules"][4]["online"], what="online")
        station.step()
        machines = station.snapshot["machines"]
        assert machines["BTU17"]["module_online"] and machines["BTU17"]["led_read"] is False
        assert not machines["BTU21"]["module_online"] and not machines["BTU21"]["buttons_online"]
        assert machines["BTU21"]["led_online"] and machines["BTU21"]["led_read"] is False
        assert machines["MRU1"]["module_online"] is False
    finally:
        for poller in eng.pollers:
            poller.stop()
        for sim in sims.values():
            sim.stop()
        station.close()


# -- LED writes ----------------------------------------------------------------
def real_btu_station(tmp_path, approval):
    """A real address on the LED module. Building it connects to nothing."""
    doc = raw_config(tmp_path, leds=True)
    doc["modules"][0]["ip"], doc["modules"][1]["ip"] = "192.168.2.10", "192.168.2.11"
    doc["modules"] += btu_modules("192.168.2.51", "192.168.2.52", "192.168.2.53")
    config = load(tmp_path, doc)
    cc = sc.parse(config, tmp_path / "app")
    cc.state_dir.mkdir(parents=True)
    if approval is not None:
        (cc.state_dir / APPROVAL_FILE).write_text(json.dumps(approval), encoding="utf-8")
    return config, cc


def test_todays_approval_does_not_reach_the_btu_leds(tmp_path):
    config, cc = real_btu_station(tmp_path, {"item": "DIO-WRITE-2"})
    station = Station(config, cc)
    try:
        assert set(station.writers) == {"192.168.2.10", "192.168.2.11"}
        assert not any("not approved" in alert for alert in station._alerts())  # the owner took this off the screen
        assert "led_writes_not_approved" in (tmp_path / "logs" / "station.log").read_text(encoding="utf-8")
        assert "between_cycles" not in station.hooks()["192.168.2.53"]
    finally:
        station.close()


def test_an_approval_naming_the_btu_outputs_reaches_them(tmp_path):
    channels = {"192.168.2.10": [0, 6], "192.168.2.11": [0, 6], "192.168.2.53": list(range(4, 12))}
    config, cc = real_btu_station(tmp_path, {"channels": channels})
    station = Station(config, cc)
    try:
        assert set(station.writers) == set(channels)
        assert "192.168.2.51" not in station.writers  # an input module never gets a writer
    finally:
        station.close()


def test_an_approval_for_some_btu_outputs_is_not_enough(tmp_path):
    (tmp_path / APPROVAL_FILE).write_text(json.dumps({"channels": {"192.168.2.53": [4, 5]}}), encoding="utf-8")
    assert not outputs_approved("192.168.2.53", range(4, 12), tmp_path)
    assert outputs_approved("192.168.2.53", [4, 5], tmp_path)


def test_the_writer_itself_refuses_outputs_outside_the_approval(tmp_path):
    (tmp_path / APPROVAL_FILE).write_text("{}", encoding="utf-8")
    with pytest.raises(sc.WriteNotApproved):
        CoilWriter("192.168.2.53", {4: "BTU17"}, tmp_path, 1, 1, time.monotonic)
    with pytest.raises(sc.WriteNotApproved):
        CoilWriter("192.168.2.10", {1: "MRU1"}, tmp_path, 1, 1, time.monotonic)


def test_writes_reach_each_btu_led_on_its_own_output(tmp_path):
    doc = sim_doc(tmp_path, 9, leds=True)
    config = load(tmp_path, doc)
    cc = sc.parse(config, tmp_path / "app")
    sims = start_sims(config, allow_writes=True)
    station = Station(config, cc)
    led_ip = config["modules"][4]["ip"]
    assert set(station.writers[led_ip].allowed) == set(range(4, 12))
    station.writers[led_ip].set_intents({5: "solid"})
    eng = engine.Engine(config, hooks=station.hooks())
    eng.start()
    try:
        wait_until(lambda: sims[led_ip].do[5], what="DO5 on")
        assert [i for i, on in enumerate(sims[led_ip].do) if on] == [5]
        assert all(sim.forbidden() == [] for sim in sims.values())
        assert sims[config["modules"][2]["ip"]].writes() == []  # the button modules are never written
    finally:
        for poller in eng.pollers:
            poller.stop()
        for sim in sims.values():
            sim.stop()
        station.close()
