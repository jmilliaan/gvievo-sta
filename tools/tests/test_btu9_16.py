"""BTU9-16 laps (docs/plans/BTU9-16-PLAN.md, contract v1.5, owner 2026-11-13, 2026-11-14 and 2026-11-17).

BTU9-15 face BTU18-24 and share their stops: BTU n stops at R2-(16-n), with BTU n+9 (v1.5, the facing side shifted
by one). BTU16 has its own stop R2-0, first on the lap, and BTU17 is alone at R2-8. N1 a lap serves at most two
machines; two facing each other are one stop. N2 one START releases a shared stop. N3 the wait at a stop names its
machines when they are not just the stop's own machine (BTU17-24, or BTU16 at R2-0), so every v1.3 order is
unchanged. N4 no BTU9-16
call without their LEDs, and only with calling.dispatch.btu.btu9_16_calls on.
"""
from datetime import datetime, timezone

import pytest

from station import calls as c
from station import config as sc
from station import orders
from station.mapping import map_state
from station_helpers import connect, free_agv, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event
from test_btu_io import btu9_16_led_module, btu9_16_modules, btu_modules
from test_btu_laps import Wire

AGV = {"manufacturer": "gvi", "serial": "agv1", "home_node": "HOME-N2", "attach_node": "ATT"}
LOW = [f"BTU{n}" for n in range(9, 17)]
HIGH = [f"BTU{n}" for n in range(17, 25)]
WHEN = datetime(2026, 11, 14, 3, 0, 0, tzinfo=timezone.utc)
FACING = [f"BTU{n}" for n in range(9, 16)]  # BTU9-15: each faces BTU n+9


def build(machines, order_id="X-20261114T100000"):
    return orders.build_order(machines, order_id, AGV, 0, 0, WHEN)


def stops(order):
    """[(node, sequenceId, action suffix, machines parameter or None)]"""
    result = []
    for node in order["nodes"]:
        action = node["actions"][0] if node["actions"] else None
        names = None
        if action:
            params = {p["key"]: p["value"] for p in action["actionParameters"]}
            assert list(params)[0] == "triggerType" and params["triggerType"] == ["LOCAL"]
            names = params.get("machines")
        result.append((node["nodeId"], node["sequenceId"], action["actionId"].split(":", 1)[1] if action else None,
                       names))
    return result


def low_on(btu9_16_calls=True, btu_wait=240):
    def edit(doc):
        n = 77
        doc["modules"] += btu_modules(f"127.32.{n}.51", f"127.32.{n}.52", f"127.32.{n}.53")
        doc["modules"] += [*btu9_16_modules(n), btu9_16_led_module(n)]
        doc["calling"]["dispatch"]["btu"].update(calls=True, pair_wait_s=btu_wait, btu9_16_calls=btu9_16_calls)
    return edit


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True, edit=low_on())
    yield instance
    instance.close()


def press(rig, machine, kind="C"):
    rig.feed(press_event(machine, kind))
    return rig.station.calls.open_for(machine)


def led(rig, machine):
    return rig.station._led_intent(machine)


def btu_doc(order_id, statuses=None, seq=2, ended=False, last_node="ATT"):
    """A state for a BTU order: one wait per stop, as the AGV reports it."""
    doc = trip_doc("Closed" if ended else "TO_PICKUP", order_id)
    keys = ["ATT"] + [node for node, _ in orders.swap_stops(orders.machines_of(order_id))]
    statuses = statuses or {}
    doc.update(orderId=order_id, lastNodeSequenceId=seq, lastNodeId=last_node, errors=[],
               actionStates=[{"actionId": f"{order_id}:{k}", "actionType": "waitForTrigger",
                              "actionStatus": statuses.get(k, "WAITING")} for k in keys])
    if ended:
        doc.update(nodeStates=[], edgeStates=[])
    return doc


# -- stops and order shapes -------------------------------------------------------------------------------------------
def test_btu_n_stops_at_r2_16_minus_n_facing_btu_n_plus_9():
    for n in range(9, 16):
        assert orders.SWAPS[f"BTU{n}"] == f"R2-{16 - n}" == orders.SWAPS[f"BTU{n + 9}"]
    assert orders.SWAPS["BTU16"] == "R2-0" and orders.SWAPS["BTU17"] == "R2-8"
    stops_used = list(orders.SWAPS.values())
    assert stops_used.count("R2-0") == 1 and stops_used.count("R2-8") == 1
    assert orders.circuit_order(LOW + HIGH)[:5] == ["BTU16", "BTU24", "BTU15", "BTU23", "BTU14"]
    assert orders.circuit_order(LOW + HIGH)[-1] == "BTU17"
    assert orders.group_of("BTU9") == "BTU" and orders.group_of("BTU8") == "ROW3"  # AGV 2's row since v1.6


@pytest.mark.parametrize("machine", FACING)
def test_one_btu9_15_names_itself_at_its_stop(machine):
    node = orders.SWAPS[machine]
    assert stops(build([machine])) == [("HOME-N2", 0, None, None), ("ATT", 2, "ATT", None),
                                       (node, 4, node, [machine]), ("HOME-N2", 6, None, None)]


def test_btu16_alone_at_r2_0_names_nothing():
    assert stops(build(["BTU16"])) == [("HOME-N2", 0, None, None), ("ATT", 2, "ATT", None),
                                       ("R2-0", 4, "R2-0", None), ("HOME-N2", 6, None, None)]


def test_btu16_with_a_btu17_24_goes_r2_0_first():
    order = build(["BTU24", "BTU16"])
    assert stops(order)[2:4] == [("R2-0", 4, "R2-0", None), ("R2-1", 6, "R2-1", None)]
    assert orders.new_order_id(["BTU24", "BTU16"], datetime(2026, 11, 17, 10), ()).startswith("BTU16+BTU24-")


@pytest.mark.parametrize("machine", HIGH)
def test_one_btu17_24_order_is_the_v1_3_order_unchanged(machine):
    order = build([machine])
    assert all(len(a["actionParameters"]) == 1 for n in order["nodes"] for a in n["actions"])


@pytest.mark.parametrize("low", FACING)
def test_a_face_to_face_pair_is_one_stop_naming_both(low):
    high = f"BTU{int(low[3:]) + 9}"
    node = orders.SWAPS[low]
    for pressed in ([low, high], [high, low]):
        order = build(pressed)
        assert stops(order) == [("HOME-N2", 0, None, None), ("ATT", 2, "ATT", None),
                                (node, 4, node, [high, low]), ("HOME-N2", 6, None, None)]
        assert len(order["edges"]) == 3
    assert orders.new_order_id([low, high], datetime(2026, 11, 14, 10), ()).startswith(f"{high}+{low}-")
    assert orders.final_seq([high, low]) == 6


def test_btu10_and_btu23_goes_r2_2_then_r2_6_whoever_called_first():
    order = build(["BTU10", "BTU23"])
    assert stops(order) == [("HOME-N2", 0, None, None), ("ATT", 2, "ATT", None), ("R2-2", 4, "R2-2", None),
                            ("R2-6", 6, "R2-6", ["BTU10"]), ("HOME-N2", 8, None, None)]
    assert orders.final_seq(["BTU23", "BTU10"]) == 8


def test_two_btu9_16_at_two_stops():
    assert stops(build(["BTU9", "BTU16"]))[2:4] == [("R2-0", 4, "R2-0", None), ("R2-7", 6, "R2-7", ["BTU9"])]
    assert stops(build(["BTU9", "BTU15"]))[2:4] == [("R2-1", 4, "R2-1", ["BTU15"]), ("R2-7", 6, "R2-7", ["BTU9"])]


@pytest.mark.parametrize("bad", [["BTU15", "BTU23", "BTU10"], ["BTU15", "BTU15"], ["BTU15", "MRU1"], ["BTU8", "BTU9"]])
def test_shapes_still_refused(bad):
    with pytest.raises(ValueError):
        build(bad)


def test_ids_with_btu9_16_name_their_machines():
    assert orders.machines_of("BTU24+BTU15-20261117T100000") == ["BTU24", "BTU15"]
    assert orders.machines_of("BTU15+BTU24-20261117T100000") == ["BTU24", "BTU15"]
    assert orders.machines_of("BTU24+BTU16-20261117T100000") == ["BTU16", "BTU24"]
    assert orders.machines_of("BTU9-20261114T100000") == ["BTU9"]
    assert orders.machines_of("BTU9+MRU1-20261114T100000") == []


# -- states -----------------------------------------------------------------------------------------------------------
SHARED = [  # BTU24 and BTU15, both at R2-1: they move together
    ({}, c.TO_PICKUP),
    ({"ATT": "RUNNING"}, c.AT_PICKUP),
    ({"ATT": "FINISHED"}, c.TO_MACHINE),
    ({"ATT": "FINISHED", "R2-1": "RUNNING"}, c.AT_SWAP),
    ({"ATT": "FINISHED", "R2-1": "FINISHED"}, c.RETURNING),
]


@pytest.mark.parametrize("statuses,state", SHARED)
def test_a_face_to_face_pair_moves_together(statuses, state):
    oid = "BTU24+BTU15-20261117T100000"
    doc = btu_doc(oid, statuses)
    assert map_state(oid, True, doc, "BTU24").call_state == state
    assert map_state(oid, True, doc, "BTU15").call_state == state


@pytest.mark.parametrize("seq,result", [(6, c.CLOSED), (8, c.ABORTED), (4, c.ABORTED)])
def test_a_face_to_face_pair_closes_at_six(seq, result):
    oid = "BTU24+BTU15-20261117T100000"
    doc = btu_doc(oid, {"ATT": "FINISHED", "R2-1": "FINISHED"}, seq=seq, ended=True, last_node="HOME-N2")
    assert map_state(oid, True, doc, "BTU15").call_state == result


# -- config and presses -----------------------------------------------------------------------------------------------
def test_btu9_16_press_makes_a_call(rig):
    call = press(rig, "BTU12", "E")
    assert call and call.machine == "BTU12" and call.type == "E" and call.state == c.QUEUED
    assert led(rig, "BTU12") == "blink"


def test_btu9_16_switch_off_makes_no_call(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=low_on(btu9_16_calls=False))
    try:
        assert press(rig, "BTU12") is None and press(rig, "BTU20") is not None
        assert "btu9_16_calls" in rig.station.notes["BTU12"][1]
    finally:
        rig.close()


def test_the_switch_needs_btu_calls_and_the_btu9_16_leds(tmp_path):
    def needs(edit, message):
        folder = tmp_path / message[:8].replace(" ", "_")
        folder.mkdir()
        with pytest.raises(sc.ConfigError, match=message):
            Rig(folder, edit=edit)

    def btu_off(doc):
        low_on()(doc)
        doc["calling"]["dispatch"]["btu"]["calls"] = False

    def no_leds(doc):
        low_on()(doc)
        doc["modules"].pop()

    needs(btu_off, "needs calling.dispatch.btu.calls on")
    needs(no_leds, "needs the BTU9-16 buttons and LEDs")


def test_the_committed_config_serves_btu9_16():
    """On since the owner's floor runs with the AGV's v1.5 support (2026-11-17)."""
    import json
    from helpers import ROOT

    doc = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    btu = doc["calling"]["dispatch"]["btu"]
    assert btu["btu9_16_calls"] is True and btu["calls"] is True  # BTU9-16 calls need btu.calls on too


# -- dispatch ---------------------------------------------------------------------------------------------------------
def test_btu15_then_btu24_is_one_stop_order_at_once(rig):
    free_agv(rig)
    far, near = press(rig, "BTU15"), press(rig, "BTU24", "A")
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("BTU24+BTU15-")
    assert [n["nodeId"] for n in sent[0]["nodes"]] == ["HOME-N", "ATT", "R2-1", "HOME-N"]
    assert far.order_id == near.order_id


def test_a_btu9_16_pairs_with_a_btu17_24_across_the_row(rig):
    free_agv(rig)
    press(rig, "BTU10")
    press(rig, "BTU23")
    sent = rig.link.orders()
    assert sent[0]["orderId"].startswith("BTU23+BTU10-")
    assert [n["nodeId"] for n in sent[0]["nodes"]] == ["HOME-N", "ATT", "R2-2", "R2-6", "HOME-N"]


def test_a_lone_btu9_16_waits_the_btu_window(rig):
    free_agv(rig)
    press(rig, "BTU9")
    assert rig.link.orders() == []
    rig.clock.advance(240)
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("BTU9-")
    wait = sent[0]["nodes"][2]["actions"][0]["actionParameters"]
    assert wait == [{"key": "triggerType", "value": ["LOCAL"]}, {"key": "machines", "value": ["BTU9"]}]


def test_an_unknown_face_to_face_order_is_adopted_as_two_calls(rig):
    free_agv(rig)
    oid = "BTU24+BTU15-20261117T090000"
    rig.feed(state_message(rig, btu_doc(oid, {"ATT": "FINISHED", "R2-1": "RUNNING"}, seq=4, last_node="R2-1")))
    a, b = rig.station.calls.open_for("BTU24"), rig.station.calls.open_for("BTU15")
    assert a.adopted and b.adopted and a.state == b.state == c.AT_SWAP


def test_the_fake_agv_runs_a_face_to_face_lap_end_to_end(rig):
    wire = Wire(rig)
    rig.feed(connect(rig))
    wire.publish()
    btu15, btu24 = press(rig, "BTU15"), press(rig, "BTU24", "E")
    wire.deliver_orders()
    seen = []

    def on_stop(action):
        seen.append((action, btu24.state, btu15.state, led(rig, "BTU24"), led(rig, "BTU15")))

    wire.agv.run_btu_trip(on_stop)
    assert seen == [
        ("ATT", c.AT_PICKUP, c.AT_PICKUP, "solid", "solid"),
        ("R2-1", c.AT_SWAP, c.AT_SWAP, "off", "off"),  # one stop, one START for both
        ("HOME", c.CLOSED, c.CLOSED, "off", "off"),
    ]
    assert rig.station.calls.open_calls() == []


def test_the_builder_equals_the_contracts_face_to_face_example():
    from contract_examples import examples

    example = examples()["Order for BTU24 and BTU15, a face-to-face pair at one stop"]
    agv = dict(AGV, home_node="HOME-N")
    built = orders.build_order(["BTU15", "BTU24"], example["orderId"], agv, example["headerId"],
                               example["seenStateHeaderId"],
                               datetime(2026, 11, 17, 3, 20, 0, 500000, tzinfo=timezone.utc))
    assert built == example
