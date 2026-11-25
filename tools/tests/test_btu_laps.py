"""BTU17-24 laps from station orders (BTU-LAP-PLAN.md, contract v1.3, owner 2026-11-12 and 2026-11-13).

L1 at most two BTUs per lap. L2 a lone BTU call waits btu_pair_wait_s (240) from its press, then goes alone.
L3 closer first: first met on C-BTU, R2-1 (BTU24) first, R2-8 (BTU17) last. B2 the ready group goes first, and among
ready groups the oldest first call. MRU and BTU never share an order. B4 a BTU LED goes off at its swap stop.
"""
import itertools
import json
import time

import pytest

from fake_agv import FakeAgv
from station import calls as c
from station import config as sc
from station import orders
from station.mapping import map_state
from station_helpers import STATE_TOPIC, connect, free_agv, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event
from test_btu_io import btu_modules

BTU_WAIT = 240
MRU_WAIT = 360
BTUS = [f"BTU{n}" for n in range(17, 25)]


def btu_on(btu_wait=BTU_WAIT, mru_wait=MRU_WAIT, btu_calls=True):
    def edit(doc):
        doc["modules"] += btu_modules("127.31.0.51", "127.31.0.52", "127.31.0.53")
        doc["calling"]["dispatch"]["btu"].update(calls=btu_calls, pair_wait_s=btu_wait)
        doc["calling"]["dispatch"]["mru"]["pair_wait_s"] = mru_wait
    return edit


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True, edit=btu_on())
    yield instance
    instance.close()


def press(rig, machine, kind="C"):
    rig.feed(press_event(machine, kind))
    return rig.station.calls.open_for(machine)


def led(rig, machine):
    return rig.station._led_intent(machine)


def nodes(order):
    return [(n["nodeId"], n["sequenceId"], [a["actionId"].split(":", 1)[1] for a in n["actions"]])
            for n in order["nodes"]]


def btu_doc(order_id, statuses=None, seq=2, ended=False, last_node="ATT", errors=None):
    """A state for a BTU order. `statuses` maps ATT and R2-k to a status. The rest are WAITING."""
    doc = trip_doc("Closed" if ended else "TO_PICKUP", order_id)
    keys = ["ATT"] + [orders.SWAPS[m] for m in orders.machines_of(order_id)]
    statuses = statuses or {}
    doc.update(orderId=order_id, lastNodeSequenceId=seq, lastNodeId=last_node, errors=errors or [],
               actionStates=[{"actionId": f"{order_id}:{k}", "actionType": "waitForTrigger",
                              "actionStatus": statuses.get(k, "WAITING")} for k in keys])
    if ended:
        doc.update(nodeStates=[], edgeStates=[])
    return doc


# -- orders -------------------------------------------------------------------------------------------------------
def test_r2_k_is_btu_25_minus_k_in_circuit_order():
    assert {m: orders.SWAPS[m] for m in BTUS} == {f"BTU{25 - k}": f"R2-{k}" for k in range(1, 9)}
    assert orders.circuit_order(BTUS) == [f"BTU{n}" for n in range(24, 16, -1)]
    assert orders.CIRCUIT[:4] == ["MRU1", "MRU2", "MRU3", "MRU4"]


@pytest.mark.parametrize("machine", BTUS)
def test_one_btu_order_shape(machine):
    agv = {"manufacturer": "gvi", "serial": "agv1", "home_node": "HOME-N2", "attach_node": "ATT"}
    from datetime import datetime, timezone

    oid = f"{machine}-20261113T101500"
    order = orders.build_order([machine], oid, agv, 0, 7, datetime.now(timezone.utc))
    stop = orders.SWAPS[machine]
    assert nodes(order) == [("HOME-N2", 0, []), ("ATT", 2, ["ATT"]), (stop, 4, [stop]), ("HOME-N2", 6, [])]
    assert [(e["edgeId"], e["sequenceId"]) for e in order["edges"]] == [
        ("HOME-N2:ATT", 1), (f"ATT:{stop}", 3), (f"{stop}:HOME-N2", 5)]
    assert all(n["released"] for n in order["nodes"]) and order["orderUpdateId"] == 0
    assert orders.machines_of(oid) == [machine] and orders.final_seq([machine]) == 6


@pytest.mark.parametrize("first,second", list(itertools.permutations(BTUS, 2)))
def test_every_btu_pair_goes_closer_first_whoever_pressed_first(first, second):
    from datetime import datetime

    near, far = orders.circuit_order([first, second])
    assert orders.SWAPS[near] < orders.SWAPS[far]  # R2-1 .. R2-8 compare as text: one digit
    oid = orders.new_order_id([first, second], datetime(2026, 11, 13, 10, 15), [])
    assert oid == f"{near}+{far}-20261113T101500"
    order = orders.build_order([first, second], oid, {"manufacturer": "gvi", "serial": "agv1",
                               "home_node": "HOME-N2", "attach_node": "ATT"}, 0, 7,
                               datetime(2026, 11, 13, 3, 15))
    a, b = orders.SWAPS[near], orders.SWAPS[far]
    assert nodes(order) == [("HOME-N2", 0, []), ("ATT", 2, ["ATT"]), (a, 4, [a]), (b, 6, [b]), ("HOME-N2", 8, [])]
    assert orders.final_seq([near, far]) == 8


def test_the_builder_equals_the_contracts_btu_pair_example():
    from datetime import datetime, timezone

    from contract_examples import examples

    example = examples()["Order for BTU24 and BTU19, a BTU pair"]
    agv = {"manufacturer": "gvi", "serial": "agv1", "home_node": "HOME-N", "attach_node": "ATT"}
    built = orders.build_order(["BTU19", "BTU24"], example["orderId"], agv, example["headerId"],
                               example["seenStateHeaderId"],
                               datetime(2026, 11, 13, 3, 15, 1, 200000, tzinfo=timezone.utc))
    assert built == example


@pytest.mark.parametrize("bad",[["MRU1", "BTU17"], ["BTU8", "BTU17"], ["BTU17", "BTU17"], ["BTU17", "BTU18", "BTU19"]])
def test_shapes_the_station_never_builds(bad):
    from datetime import datetime, timezone

    with pytest.raises(ValueError):
        orders.build_order(bad, "X-20261113T101500", {"manufacturer": "gvi", "serial": "agv1",
                           "home_node": "HOME-N2", "attach_node": "ATT"}, 0, 0, datetime.now(timezone.utc))


def test_mixed_and_inactive_ids_name_no_machine():
    assert orders.machines_of("MRU1+BTU17-20261113T101500") == []
    assert orders.machines_of("BTU8+BTU17-20261113T101500") == []  # BTU8 is AGV 2's ROW3 since v1.6: another group
    assert orders.machines_of("BTU8+BTU7-20261113T101500") == ["BTU8", "BTU7"]  # a ROW3 pair, R3-1 then R3-2
    assert orders.machines_of("BTU25-20261113T101500") == []
    assert orders.machines_of("BTU17+BTU24-20261113T101500") == ["BTU24", "BTU17"]


# -- presses and config -----------------------------------------------------------------------------------------------
def test_a_btu_press_makes_a_call_with_btu_calls_on(rig):
    call = press(rig, "BTU19", "F")
    assert call and call.machine == "BTU19" and call.type == "F" and call.state == c.QUEUED
    assert led(rig, "BTU19") == "blink"
    assert press(rig, "BTU19", "A") is call and call.ignored == 1  # one open call per machine


def test_a_btu_press_makes_no_call_with_btu_calls_off(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=btu_on(btu_calls=False))
    try:
        assert press(rig, "BTU19") is None
        assert "panggilan BTU nonaktif" in rig.snapshot()["machines"]["BTU19"]["note"]
    finally:
        rig.close()


def test_btu_calls_need_the_btu_modules(tmp_path):
    def edit(doc):
        doc["calling"]["dispatch"]["btu"]["calls"] = True
    with pytest.raises(sc.ConfigError, match=r"btu\.calls"):
        Rig(tmp_path, edit=edit)


@pytest.mark.parametrize("group", ["mru", "btu"])
@pytest.mark.parametrize("key", ["calls", "pair_wait_s"])
def test_the_group_keys_are_required(tmp_path, group, key):
    def edit(doc):
        del doc["calling"]["dispatch"][group][key]
    with pytest.raises(sc.ConfigError, match=rf"calling\.dispatch\.{group}\.{key}"):
        Rig(tmp_path, edit=edit)


def test_the_old_flat_dispatch_keys_are_refused(tmp_path):
    def edit(doc):
        doc["calling"]["dispatch"]["btu_calls"] = False
    with pytest.raises(sc.ConfigError, match=r"calling\.dispatch\.btu_calls: unknown key"):
        Rig(tmp_path, edit=edit)


def test_a_negative_btu_wait_is_refused(tmp_path):
    with pytest.raises(sc.ConfigError, match=r"calling\.dispatch\.btu\.pair_wait_s"):
        Rig(tmp_path, edit=btu_on(btu_wait=-1))


def test_mru_calls_off_makes_an_mru_press_not_served(tmp_path):
    def edit(doc):
        doc["calling"]["dispatch"]["mru"]["calls"] = False
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=edit)
    try:
        rig.feed(press_event("MRU2", "C"))
        assert rig.station.calls.open_for("MRU2") is None and rig.link.published == []
        assert "panggilan MRU nonaktif" in rig.snapshot()["machines"]["MRU2"]["note"]
    finally:
        rig.close()


def test_the_committed_config_serves_btu_calls_at_four_minutes():
    import engine
    from helpers import ROOT

    btu = engine.load_config(ROOT / "config.json")["calling"]["dispatch"]["btu"]
    assert btu["calls"] is True and btu["pair_wait_s"] == 240


# -- dispatch -----------------------------------------------------------------------------------------------------
def test_a_lone_btu_waits_four_minutes_then_goes_alone(rig):
    free_agv(rig)
    call = press(rig, "BTU20")
    assert rig.link.orders() == []
    assert rig.snapshot()["queue"][0]["pair_wait_until"] is not None
    rig.clock.advance(BTU_WAIT - 1)
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.orders() == []
    rig.clock.advance(1)
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("BTU20-") and call.order_id == sent[0]["orderId"]
    assert [n["nodeId"] for n in sent[0]["nodes"]] == ["HOME-N", "ATT", "R2-5", "HOME-N"]


def test_a_second_btu_call_pairs_at_once_closer_first(rig):
    free_agv(rig)
    far = press(rig, "BTU17")
    near = press(rig, "BTU22", "A")
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("BTU22+BTU17-")
    assert [n["nodeId"] for n in sent[0]["nodes"]] == ["HOME-N", "ATT", "R2-3", "R2-8", "HOME-N"]
    assert far.order_id == near.order_id == sent[0]["orderId"]


def test_a_third_btu_waits_for_the_next_lap(rig):
    free_agv(rig)
    a, b = press(rig, "BTU24"), press(rig, "BTU23")
    third = press(rig, "BTU18")
    assert a.order_id == b.order_id and third.order_id is None
    assert rig.snapshot()["queue"][-1]["machine"] == "BTU18"


def test_btu_wait_zero_sends_each_btu_at_once(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=btu_on(btu_wait=0))
    try:
        free_agv(rig)
        press(rig, "BTU21")
        sent = rig.link.orders()
        assert len(sent) == 1 and sent[0]["orderId"].startswith("BTU21-")
    finally:
        rig.close()


def test_send_now_on_a_lone_btu(rig):
    free_agv(rig)
    call = press(rig, "BTU18")
    assert rig.station._on_command("go", call.seq)[0] == 200
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.orders()[0]["orderId"].startswith("BTU18-")


def test_mru_and_btu_never_share_an_order(rig):
    free_agv(rig)
    mru = press(rig, "MRU1")
    btu = press(rig, "BTU20")
    assert rig.link.orders() == [] and mru.order_id is None and btu.order_id is None


def test_a_ready_btu_pair_goes_before_an_older_lone_mru(rig):
    """B2: the ready group goes first. The MRU call keeps its own window and waits on."""
    free_agv(rig)
    mru = press(rig, "MRU1")
    press(rig, "BTU20")
    press(rig, "BTU18", "B")
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("BTU20+BTU18-")
    assert mru.order_id is None
    assert next(q for q in rig.snapshot()["queue"] if q["machine"] == "MRU1")["pair_wait_until"] is not None


def test_a_lone_btu_whose_window_ends_first_goes_before_an_older_lone_mru(rig):
    free_agv(rig)
    mru = press(rig, "MRU1")
    btu = press(rig, "BTU20")
    rig.clock.advance(BTU_WAIT)
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("BTU20-") and mru.order_id is None
    assert btu.order_id == sent[0]["orderId"]


def test_both_groups_ready_the_oldest_first_call_goes(rig):
    rig.station.put(connect(rig))
    mru1 = press(rig, "MRU1")
    press(rig, "BTU20")
    mru3 = press(rig, "MRU3", "A")
    press(rig, "BTU18", "B")
    assert rig.link.orders() == []  # no fresh state yet: nothing is sent
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU1+MRU3-")
    assert mru1.order_id == mru3.order_id


def test_mru1_btu20_mru3_pairs_the_mrus_and_btu20_waits_on(rig):
    free_agv(rig)
    press(rig, "MRU1")
    btu = press(rig, "BTU20")
    press(rig, "MRU3", "A")
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU1+MRU3-") and btu.order_id is None
    assert next(q for q in rig.snapshot()["queue"] if q["machine"] == "BTU20")["pair_wait_until"] is not None


def test_a_formed_order_is_resent_before_anything_else_is_formed(rig):
    free_agv(rig)
    press(rig, "MRU1")
    press(rig, "BTU20")
    press(rig, "BTU18", "B")
    btu_id = rig.link.orders()[0]["orderId"]
    press(rig, "MRU3", "A")  # the MRU group is ready now, but the BTU order is not yet shown
    rig.clock.advance(2)
    rig.feed(state_message(rig, idle_doc()))
    assert [o["orderId"] for o in rig.link.orders()] == [btu_id, btu_id]


# -- the lap, stop by stop -------------------------------------------------------------------------------------------
ONE = [
    ({}, 2, "ATT", c.TO_PICKUP, "blink"),
    ({"ATT": "RUNNING"}, 2, "ATT", c.AT_PICKUP, "solid"),
    ({"ATT": "FINISHED"}, 2, "ATT", c.TO_MACHINE, "solid"),
    ({"ATT": "FINISHED", "R2-4": "RUNNING"}, 4, "R2-4", c.AT_SWAP, "off"),
    ({"ATT": "FINISHED", "R2-4": "FINISHED"}, 4, "R2-4", c.RETURNING, "off"),
]


def test_one_btu_lap_states_and_leds(rig):
    free_agv(rig)
    call = press(rig, "BTU21")
    rig.station._on_command("go", call.seq)
    rig.feed(state_message(rig, idle_doc()))
    oid = call.order_id
    assert oid.startswith("BTU21-")
    for statuses, seq, node, state, light in ONE:
        rig.feed(state_message(rig, btu_doc(oid, statuses, seq=seq, last_node=node)))
        assert (call.state, led(rig, "BTU21")) == (state, light), statuses
    rig.feed(state_message(rig, btu_doc(oid, {"ATT": "FINISHED", "R2-4": "FINISHED"}, seq=6, ended=True,
                                         last_node="HOME-N")))
    assert call.state == c.CLOSED and led(rig, "BTU21") == "off"


PAIR = [  # BTU24 (R2-1) is near, BTU19 (R2-6) far
    ({}, c.TO_PICKUP, c.TO_PICKUP),
    ({"ATT": "RUNNING"}, c.AT_PICKUP, c.AT_PICKUP),
    ({"ATT": "FINISHED"}, c.TO_MACHINE, c.TO_MACHINE),
    ({"ATT": "FINISHED", "R2-1": "RUNNING"}, c.AT_SWAP, c.TO_MACHINE),
    ({"ATT": "FINISHED", "R2-1": "FINISHED"}, c.RETURNING, c.TO_MACHINE),
    ({"ATT": "FINISHED", "R2-1": "FINISHED", "R2-6": "RUNNING"}, c.RETURNING, c.AT_SWAP),
    ({"ATT": "FINISHED", "R2-1": "FINISHED", "R2-6": "FINISHED"}, c.RETURNING, c.RETURNING),
]


@pytest.mark.parametrize("statuses,near_state,far_state", PAIR)
def test_a_btu_pair_call_by_call(statuses, near_state, far_state):
    oid = "BTU24+BTU19-20261113T101500"
    doc = btu_doc(oid, statuses)
    assert map_state(oid, True, doc, "BTU24").call_state == near_state
    assert map_state(oid, True, doc, "BTU19").call_state == far_state


def test_a_btu_call_never_maps_to_an_mru_row():
    oid = "BTU24+BTU19-20261113T101500"
    for statuses, _, _ in PAIR:
        for machine in ("BTU24", "BTU19"):
            assert map_state(oid, True, btu_doc(oid, statuses), machine).number in (10, 11, 12, 14, 15)


@pytest.mark.parametrize("seq,result", [(8, c.CLOSED), (6, c.ABORTED), (4, c.ABORTED)])
def test_a_btu_pair_closes_only_at_its_own_final_sequence(rig, seq, result):
    free_agv(rig)
    a, b = press(rig, "BTU24"), press(rig, "BTU19")
    oid = a.order_id
    rig.feed(state_message(rig, btu_doc(oid)))
    rig.feed(state_message(rig, btu_doc(oid, {"ATT": "FINISHED", "R2-1": "FINISHED", "R2-6": "FINISHED"}, seq=seq,
                                         ended=True, last_node="HOME-N")))
    assert a.state == b.state == result


def test_one_btu_closes_at_six_not_eight():
    oid = "BTU21-20261113T101500"
    done = {"ATT": "FINISHED", "R2-4": "FINISHED"}
    assert map_state(oid, True, btu_doc(oid, done, seq=6, ended=True), "BTU21").call_state == c.CLOSED
    assert map_state(oid, True, btu_doc(oid, done, seq=8, ended=True), "BTU21").call_state == c.ABORTED


def test_a_departure_cancelled_btu_pair_requeues_both_and_pairs_again(rig):
    free_agv(rig)
    a, b = press(rig, "BTU22"), press(rig, "BTU17")
    old = a.order_id
    rig.feed(state_message(rig, btu_doc(old)))
    error = {"errorType": "DEPARTURE_CANCELLED", "errorLevel": "WARNING",
             "errorReferences": [{"referenceKey": "orderId", "referenceValue": old}]}
    rig.clock.advance(1)
    rig.feed(state_message(rig, btu_doc(old, seq=0, ended=True, last_node="HOME-N", errors=[error])))
    sent = rig.link.orders()
    assert a.requeues == b.requeues == 1
    assert len(sent) == 2 and sent[1]["orderId"].startswith("BTU22+BTU17-") and sent[1]["orderId"] != old


def test_an_unknown_btu_order_is_adopted_per_machine(rig):
    free_agv(rig)
    oid = "BTU23+BTU18-20261113T090000"
    rig.feed(state_message(rig, btu_doc(oid, {"ATT": "FINISHED", "R2-2": "RUNNING"}, seq=4, last_node="R2-2")))
    near, far = rig.station.calls.open_for("BTU23"), rig.station.calls.open_for("BTU18")
    assert near.adopted and far.adopted and near.state == c.AT_SWAP and far.state == c.TO_MACHINE


def test_btu_calls_survive_a_restart(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=btu_on())
    free_agv(rig)
    a, b = press(rig, "BTU24"), press(rig, "BTU19")
    oid = a.order_id
    rig.feed(state_message(rig, btu_doc(oid, {"ATT": "FINISHED", "R2-1": "RUNNING"}, seq=4, last_node="R2-1")))
    rig.close()
    again = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=btu_on())
    try:
        near, far = again.station.calls.open_for("BTU24"), again.station.calls.open_for("BTU19")
        assert (near.state, far.state, near.order_id) == (c.AT_SWAP, c.TO_MACHINE, oid)
        again.feed(connect(again), state_message(again, btu_doc(oid, {"ATT": "FINISHED", "R2-1": "FINISHED"},
                                                                seq=4, last_node="R2-1")))
        assert near.state == c.RETURNING
    finally:
        again.close()


# -- the fake AGV drives a lap, with no broker ------------------------------------------------------------------------
class Wire:
    """The station rig and the fake AGV joined directly: each AGV change is a state message to the station."""

    def __init__(self, rig):
        self.rig = rig
        self.agv = FakeAgv(0, "unused")
        self.header = 0
        self.agv._changed = self.publish

    def publish(self):
        self.header += 1
        doc = dict(self.agv.state_doc(), headerId=self.header)
        self.agv.sent_state_headers.append((self.header, time.monotonic()))
        self.rig.feed(("mqtt_message", STATE_TOPIC, json.dumps(doc).encode(), False, self.rig.clock()))

    def deliver_orders(self):
        for order in self.rig.link.orders():
            self.agv._on_order(order)
        self.publish()


def test_the_fake_agv_runs_a_btu_pair_lap_end_to_end(rig):
    wire = Wire(rig)
    rig.feed(connect(rig))
    wire.publish()
    btu17, btu22 = press(rig, "BTU17"), press(rig, "BTU22", "E")  # the farther one calls first
    wire.deliver_orders()
    seen = []

    def on_stop(action):
        seen.append((action, btu17.state, btu22.state, led(rig, "BTU22"), led(rig, "BTU17")))

    wire.agv.run_btu_trip(on_stop)
    assert seen == [
        ("ATT", c.AT_PICKUP, c.AT_PICKUP, "solid", "solid"),
        ("R2-3", c.TO_MACHINE, c.AT_SWAP, "off", "solid"),  # BTU22 (R2-3) is the near one
        ("R2-8", c.AT_SWAP, c.RETURNING, "off", "off"),
        ("HOME", c.CLOSED, c.CLOSED, "off", "off"),
    ]
    assert rig.station.calls.open_calls() == []
