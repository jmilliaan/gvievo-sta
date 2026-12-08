"""Each AGV's drive voltage on the screen (owner, 2026-12-03; docs/plans/AGV-VOLTAGE-PLAN.md).

The AGV sends powerSupply.batteryVoltage, the lower of its two drives' bus voltages, or leaves the key out. The
station shows it and decides nothing from it.
"""
import math

import pytest

from helpers import ROOT, load, raw_config
from station import config as sc
from station import contract
from station_helpers import connect, free_agv, idle_doc, state_message
from station_rig import Rig, press_event


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True)
    yield instance
    instance.close()


def with_voltage(value):
    doc = idle_doc()
    doc["powerSupply"] = dict(doc["powerSupply"], batteryVoltage=value)
    return doc


def agv_row(rig):
    return rig.snapshot()["agvs"][0]


def test_a_fresh_state_with_the_voltage_shows_it(rig):
    rig.feed(connect(rig), state_message(rig, with_voltage(48.94)))
    row = agv_row(rig)
    assert row["supply_v"] == 48.9 and row["supply_reason"] == "ok"
    assert rig.snapshot()["supply_limits"] == {"warn_low_v": 48.0, "trip_low_v": 46.0}


def test_an_agv_that_does_not_send_it_says_so(rig):
    free_agv(rig)  # the contract example: stateOfCharge 0, charging false, no batteryVoltage
    row = agv_row(rig)
    assert row["supply_v"] is None and row["supply_reason"] == "absent"


@pytest.mark.parametrize("value", [0, -1.0, 0.0, 150.0, "48.9", True, None, float("nan")])
def test_an_unusable_value_is_never_shown(rig, value):
    message = state_message(rig, with_voltage(value))
    if isinstance(value, float) and math.isnan(value):
        assert b"NaN" in message[2]  # Python's JSON writes and reads a bare NaN
    rig.feed(connect(rig), message)
    row = agv_row(rig)
    assert row["supply_v"] is None and row["supply_reason"] == "bad"


def test_a_stale_link_never_shows_the_last_voltage(rig):
    rig.feed(connect(rig), state_message(rig, with_voltage(49.1)))
    rig.clock.advance(contract.FRESH_S + 0.1)
    rig.step()
    row = agv_row(rig)
    assert row["link"] == "stale" and row["supply_v"] is None and row["supply_reason"] == "link"


def test_before_any_state_the_reason_is_the_link(rig):
    rig.feed(connect(rig))
    assert agv_row(rig)["supply_reason"] == "link"


@pytest.mark.parametrize("value", [30.0, 47.0, 49.0, 60.0])
def test_the_voltage_decides_nothing(rig, value):
    rig.feed(connect(rig), state_message(rig, with_voltage(value)))
    assert agv_row(rig)["free"] and agv_row(rig)["not_free_reasons"] == []
    rig.feed(press_event("MRU3", "C"))
    assert len(rig.link.orders()) == 1


def test_the_limits_default_to_the_agv_profiles(tmp_path):
    cc = sc.parse(load(tmp_path, raw_config(tmp_path)), ROOT)
    assert (cc.supply_warn_low_v, cc.supply_trip_low_v) == (48.0, 46.0)
    assert cc.public_dict()["agv_supply"] == {"warn_low_v": 48.0, "trip_low_v": 46.0}


def test_the_limits_can_be_set(tmp_path):
    doc = raw_config(tmp_path)
    doc["calling"]["agv_supply"] = {"warn_low_v": 47.5, "trip_low_v": 45.0}
    cc = sc.parse(load(tmp_path, doc), ROOT)
    assert (cc.supply_warn_low_v, cc.supply_trip_low_v) == (47.5, 45.0)


@pytest.mark.parametrize("block, words", [
    ({"warn_low_v": 46.0, "trip_low_v": 48.0}, "must be below warn_low_v"),
    ({"warn_low_v": 48.0, "trip_low_v": 48.0}, "must be below warn_low_v"),
    ({"warn_low_v": "48", "trip_low_v": 46.0}, "expected a number"),
    ({"warn_low_v": 48.0}, "trip_low_v: missing"),
    ({"warn_low_v": 48.0, "trip_low_v": 46.0, "warn_high_v": 56.0}, "unknown key"),
])
def test_bad_limits_are_refused(tmp_path, block, words):
    doc = raw_config(tmp_path)
    doc["calling"]["agv_supply"] = block
    with pytest.raises(sc.ConfigError, match=words):
        sc.parse(load(tmp_path, doc), ROOT)
