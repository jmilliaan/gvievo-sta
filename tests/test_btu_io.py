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
        {"ip": leds, "do": {str(i): f"BTU{17 + i}.LED" for i in range(8)}},
    ]


def sim_doc(tmp_path, n, **kwargs):
    doc = raw_config(tmp_path, **kwargs)
    doc["modules"] += btu_modules(f"127.21.{n}.51", f"127.21.{n}.52", f"127.21.{n}.53")
    return doc


# -- the committed map ---------------------------------------------------------
def test_the_committed_config_has_the_owners_map(tmp_path):
    cc = sc.parse(load(tmp_path, real_doc()), ROOT)
    assert cc.machines == sc.MACHINES and len(cc.machines) == 12
    for start, first, second in BANKS:
        for offset, kind in enumerate(TYPES):
            assert cc.buttons[REAL[0]][start + offset] == (first, kind)
            assert cc.buttons[REAL[1]][start + offset] == (second, kind)
    assert cc.leds[REAL[2]] == {i: f"BTU{17 + i}" for i in range(8)}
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
    doc["modules"][4]["do"]["0"], doc["modules"][4]["do"]["1"] = "BTU18.LED", "BTU17.LED"
    with pytest.raises(sc.ConfigError, match="must be on channel"):
        sc.parse(load(tmp_path, doc), ROOT)


@pytest.mark.parametrize("name", ["BTU16.A", "BTU9.A", "BTU25.A"])
def test_inactive_btus_are_refused(tmp_path, name):
    doc = sim_doc(tmp_path, 3)
    doc["modules"][2]["di"]["1F"] = name
    with pytest.raises(sc.ConfigError, match=name):
        sc.parse(load(tmp_path, doc), ROOT)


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
        assert "use the AGV screen" in station.snapshot["machines"]["BTU17"]["note"]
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
    channels = {"192.168.2.10": [0, 6], "192.168.2.11": [0, 6], "192.168.2.53": list(range(8))}
    config, cc = real_btu_station(tmp_path, {"channels": channels})
    station = Station(config, cc)
    try:
        assert set(station.writers) == set(channels)
        assert "192.168.2.51" not in station.writers  # an input module never gets a writer
    finally:
        station.close()


def test_an_approval_for_some_btu_outputs_is_not_enough(tmp_path):
    (tmp_path / APPROVAL_FILE).write_text(json.dumps({"channels": {"192.168.2.53": [0, 1]}}), encoding="utf-8")
    assert not outputs_approved("192.168.2.53", range(8), tmp_path)
    assert outputs_approved("192.168.2.53", [0, 1], tmp_path)


def test_the_writer_itself_refuses_outputs_outside_the_approval(tmp_path):
    (tmp_path / APPROVAL_FILE).write_text("{}", encoding="utf-8")
    with pytest.raises(sc.WriteNotApproved):
        CoilWriter("192.168.2.53", {0: "BTU17"}, tmp_path, 1, 1, time.monotonic)
    with pytest.raises(sc.WriteNotApproved):
        CoilWriter("192.168.2.10", {1: "MRU1"}, tmp_path, 1, 1, time.monotonic)


def test_writes_reach_each_btu_led_on_its_own_output(tmp_path):
    doc = sim_doc(tmp_path, 9, leds=True)
    config = load(tmp_path, doc)
    cc = sc.parse(config, tmp_path / "app")
    sims = start_sims(config, allow_writes=True)
    station = Station(config, cc)
    led_ip = config["modules"][4]["ip"]
    assert set(station.writers[led_ip].allowed) == set(range(8))
    station.writers[led_ip].set_intents({3: "solid"})
    eng = engine.Engine(config, hooks=station.hooks())
    eng.start()
    try:
        wait_until(lambda: sims[led_ip].do[3], what="DO3 on")
        assert [i for i, on in enumerate(sims[led_ip].do) if on] == [3]
        assert all(sim.forbidden() == [] for sim in sims.values())
        assert sims[config["modules"][2]["ip"]].writes() == []  # the button modules are never written
    finally:
        for poller in eng.pollers:
            poller.stop()
        for sim in sims.values():
            sim.stop()
        station.close()
