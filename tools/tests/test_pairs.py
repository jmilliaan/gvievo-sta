"""MRU pairs (owner, 2026-11-11): the first two MRU callers share one trip, closer machine first. A call alone
waits pair_wait_s from its press, then goes alone. pair_wait_s 0 is the single-machine station as before."""
import pytest

from station import calls as c
from station import contract, orders
from station.mapping import map_state
from station_helpers import connect, free_agv, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event

WAIT = 360
KEYS = ("ATT", "MW-1", "MW-3", "ME-3", "ME-1")


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True)
    instance.cc.pair_wait_s = WAIT
    yield instance
    instance.close()


def press(rig, machine, kind="C"):
    rig.feed(press_event(machine, kind))
    return rig.station.calls.open_for(machine)


def events(rig, name):
    return [e for e in rig.log_events() if e.get("event") == name]


def pair_doc(order_id, statuses=None, seq=2, ended=False, last_node="ATT", errors=None):
    """A state for a pair order. `statuses` maps action keys (ATT, MW-1, ...) to a status; the rest are WAITING."""
    doc = trip_doc("Closed" if ended else "TO_PICKUP", order_id)
    statuses = statuses or {}
    doc.update(
        orderId=order_id, lastNodeSequenceId=seq, lastNodeId=last_node, errors=errors or [],
        actionStates=[{"actionId": f"{order_id}:{k}", "actionType": "waitForTrigger",
                       "actionStatus": statuses.get(k, "WAITING")} for k in KEYS])
    if ended:
        doc.update(nodeStates=[], edgeStates=[])
    return doc


def form_pair(rig, first="MRU3", second="MRU1"):
    free_agv(rig)
    a = press(rig, first)
    b = press(rig, second, "A")
    return a, b


# -- forming a trip -------------------------------------------------------------------------------------------------
def test_pair_wait_zero_is_the_single_machine_station(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    try:
        assert rig.cc.pair_wait_s == 0
        free_agv(rig)
        first = press(rig, "MRU3")
        press(rig, "MRU1", "A")
        sent = rig.link.orders()
        assert len(sent) == 1 and sent[0]["orderId"] == first.order_id and first.order_id.startswith("MRU3-")
        assert [n["nodeId"] for n in sent[0]["nodes"]][2:4] == ["MW-3", "ME-3"]
    finally:
        rig.close()


def test_two_callers_go_together_at_once_closer_machine_first(rig):
    a, b = form_pair(rig)
    sent = rig.link.orders()
    assert len(sent) == 1
    order = sent[0]
    assert order["orderId"].startswith("MRU1+MRU3-") and a.order_id == b.order_id == order["orderId"]
    assert [(n["nodeId"], n["sequenceId"]) for n in order["nodes"]] == [
        ("HOME-N", 0), ("ATT", 2), ("MW-1", 4), ("MW-3", 6), ("ME-3", 8), ("ME-1", 10), ("HOME-N", 12)]
    assert [n["actions"][0]["actionId"].rsplit(":", 1)[1] if n["actions"] else None for n in order["nodes"]] == [
        None, "ATT", "MW-1", "MW-3", "ME-3", "ME-1", None]
    assert [e["sequenceId"] for e in order["edges"]] == [1, 3, 5, 7, 9, 11]
    formed = events(rig, "trip_formed")
    assert formed[-1]["machines"] == ["MRU1", "MRU3"] and sorted(formed[-1]["seqs"]) == sorted([a.seq, b.seq])


def test_a_call_alone_waits_then_goes_alone(rig):
    free_agv(rig)
    call = press(rig, "MRU2")
    assert rig.link.orders() == [] and call.order_id is None
    assert rig.snapshot()["queue"][0]["pair_wait_until"] is not None
    rig.clock.advance(WAIT - 1)
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.orders() == []
    rig.clock.advance(1)
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU2-") and "+" not in sent[0]["orderId"]
    assert [n["actions"][0]["actionId"].rsplit(":", 1)[1] for n in sent[0]["nodes"] if n["actions"]] == [
        "ATT", "MW", "ME"]  # alone, exactly the v1.1 order
    assert rig.snapshot()["queue"][0]["pair_wait_until"] is None


def test_the_wait_counts_from_the_first_press_and_a_second_caller_ends_it(rig):
    free_agv(rig)
    press(rig, "MRU4")
    rig.clock.advance(WAIT - 10)
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.orders() == []
    press(rig, "MRU2", "A")
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU2+MRU4-")


def test_a_third_caller_waits_for_the_next_trip(rig):
    a, b = form_pair(rig)
    third = press(rig, "MRU2", "B")
    assert third.order_id is None and len(rig.link.orders()) == 1
    rig.feed(state_message(rig, pair_doc(a.order_id)))
    assert third.state == c.QUEUED and third.order_id is None
    assert rig.snapshot()["queue"][0]["seq"] == third.seq


def test_the_pair_closes_and_the_next_caller_then_waits_its_own_time(rig):
    a, b = form_pair(rig)
    third = press(rig, "MRU2", "B")
    rig.feed(state_message(rig, pair_doc(a.order_id)))
    rig.clock.advance(WAIT)  # the third caller has waited the whole trip
    rig.feed(state_message(rig, pair_doc(a.order_id, seq=12, ended=True, last_node="HOME-N")))
    assert a.state == b.state == c.CLOSED
    rig.clock.advance(1)
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 2 and sent[1]["orderId"].startswith("MRU2-") and third.order_id == sent[1]["orderId"]


def test_a_btu_call_never_pairs(rig):
    assert "BTU17" not in orders.MACHINES


# -- the trip, stop by stop -----------------------------------------------------------------------------------------
STAGES = [
    ({}, 2, c.TO_PICKUP, c.TO_PICKUP),
    ({"ATT": "RUNNING"}, 2, c.AT_PICKUP, c.AT_PICKUP),
    ({"ATT": "FINISHED"}, 2, c.TO_MACHINE, c.TO_MACHINE),
    ({"ATT": "FINISHED", "MW-1": "RUNNING"}, 4, c.AT_RELEASE, c.TO_MACHINE),
    ({"ATT": "FINISHED", "MW-1": "FINISHED"}, 4, c.AWAY, c.TO_MACHINE),
    ({"ATT": "FINISHED", "MW-1": "FINISHED", "MW-3": "RUNNING"}, 6, c.AWAY, c.AT_RELEASE),
    ({"ATT": "FINISHED", "MW-1": "FINISHED", "MW-3": "FINISHED"}, 6, c.AWAY, c.TURNING),
    ({"ATT": "FINISHED", "MW-1": "FINISHED", "MW-3": "FINISHED", "ME-3": "RUNNING"}, 8, c.AWAY, c.AT_ATTACH),
    ({"ATT": "FINISHED", "MW-1": "FINISHED", "MW-3": "FINISHED", "ME-3": "FINISHED"}, 8, c.AWAY, c.RETURNING),
    ({"ATT": "FINISHED", "MW-1": "FINISHED", "MW-3": "FINISHED", "ME-3": "FINISHED", "ME-1": "RUNNING"}, 10,
     c.AT_ATTACH, c.RETURNING),
    ({k: "FINISHED" for k in KEYS}, 10, c.RETURNING, c.RETURNING),
]


def test_each_machine_reads_its_own_stops(rig):
    near, far = None, None
    a, b = form_pair(rig)
    near, far = (b, a) if b.machine == "MRU1" else (a, b)
    for statuses, seq, near_state, far_state in STAGES:
        rig.feed(state_message(rig, pair_doc(a.order_id, statuses, seq)))
        assert (near.state, far.state) == (near_state, far_state), statuses
    rig.feed(state_message(rig, pair_doc(a.order_id, seq=12, ended=True, last_node="HOME-N")))
    assert near.state == far.state == c.CLOSED and rig.station.calls.open_calls() == []
    assert rig.link.cancels() == [] and rig.station.calls.banners == []


def test_the_screen_shows_the_trip_closer_machine_first(rig):
    a, b = form_pair(rig)
    rig.feed(state_message(rig, pair_doc(a.order_id, {"ATT": "FINISHED", "MW-1": "FINISHED"}, 4)))
    snap = rig.snapshot()
    assert [x["machine"] for x in snap["trip"]] == ["MRU1", "MRU3"]
    assert [x["state"] for x in snap["trip"]] == [c.AWAY, c.TO_MACHINE]
    assert snap["trip"][0]["pair"] == ["MRU3"] and snap["trip"][1]["pair"] == ["MRU1"]
    assert snap["machines"]["MRU1"]["led_intent"] == "off"


def test_mapping_rows_for_a_pair():
    oid = "MRU1+MRU3-20261111T081530"
    doc = pair_doc(oid, {"ATT": "FINISHED", "MW-1": "FINISHED"}, 4)
    assert map_state(oid, True, doc, "MRU1").number == 13
    assert map_state(oid, True, doc, "MRU3").number == 10
    assert map_state(oid, True, pair_doc(oid, seq=12, ended=True), "MRU3").number == 3
    assert map_state(oid, True, pair_doc(oid, seq=8, ended=True), "MRU3").number == 5  # 8 is not a pair's end
    far_done = pair_doc(oid, {"ATT": "FINISHED", "MW-1": "FINISHED", "MW-3": "FINISHED"}, 6)
    assert map_state(oid, True, far_done, "MRU3").number == 8


# -- ending early ---------------------------------------------------------------------------------------------------
def test_an_aborted_pair_ends_both_calls_with_one_banner(rig):
    a, b = form_pair(rig)
    rig.feed(state_message(rig, pair_doc(a.order_id, {"ATT": "FINISHED", "MW-1": "RUNNING"}, 4, last_node="MW-1")))
    rig.feed(state_message(rig, pair_doc(a.order_id, {"ATT": "FINISHED"}, 4, ended=True, last_node="MW-1")))
    assert a.state == b.state == c.ABORTED and rig.station.calls.open_calls() == []
    banners = rig.station.calls.banners
    assert len(banners) == 1 and "terhenti di MW-1" in banners[0]["text"]
    assert "MRU3" in banners[0]["text"] and "MRU1" in banners[0]["text"] and "Kedua mesin" in banners[0]["text"]


def test_a_cancelled_pair_departure_requeues_both_and_pairs_them_again(rig):
    a, b = form_pair(rig)
    old = a.order_id
    rig.feed(state_message(rig, pair_doc(old)))
    error = {"errorType": "DEPARTURE_CANCELLED", "errorLevel": "WARNING",
             "errorReferences": [{"referenceKey": "orderId", "referenceValue": old}]}
    rig.clock.advance(1)
    rig.feed(state_message(rig, pair_doc(old, seq=0, ended=True, last_node="HOME-N", errors=[error])))
    assert a.requeues == b.requeues == 1
    sent = rig.link.orders()
    assert len(sent) == 2 and sent[1]["orderId"].startswith("MRU1+MRU3-") and sent[1]["orderId"] != old
    assert a.order_id == b.order_id == sent[1]["orderId"]


def test_cancelling_one_call_before_it_is_seen_frees_its_partner(rig):
    a, b = form_pair(rig)
    rig.station._on_command("cancel", a.seq)
    rig.step()
    assert a.cancelling and b.order_id is None and b.state == c.QUEUED and not b.shown
    assert rig.snapshot()["queue"][-1]["pair"] == []


def test_cancel_all_cancels_both_calls_of_a_sent_pair_and_the_waiting_one(rig):
    a, b = form_pair(rig)
    other = press(rig, "MRU2", "B")
    order_id = a.order_id
    assert rig.station._on_command("cancel_all", None) == (200, {"ok": True, "cancelled": 1, "cancelling": 2})
    assert other.state == c.CANCELLED and a.cancelling and b.cancelling and a.order_id == b.order_id == order_id
    rig.feed(state_message(rig, pair_doc(order_id)))
    assert len(rig.link.cancels()) == 1  # one order, so one cancelOrder
    doc = pair_doc(order_id, seq=0, ended=True, last_node="HOME-N")
    doc["instantActionStates"] = [{"actionId": f"cancel-{order_id}", "actionType": "cancelOrder",
                                   "actionStatus": "FINISHED"}]
    rig.clock.advance(1)
    rig.feed(state_message(rig, doc))
    assert a.state == b.state == c.CANCELLED and rig.station.calls.open_calls() == []
    assert rig.station.calls.banners == [] and len(rig.link.orders()) == 1


def test_cancel_all_too_late_keeps_both_calls_of_the_pair_on_the_trip(rig):
    a, b = form_pair(rig)
    assert rig.station._on_command("cancel_all", None)[0] == 200
    doc = pair_doc(a.order_id)
    doc["instantActionStates"] = [{"actionId": f"cancel-{a.order_id}", "actionType": "cancelOrder",
                                   "actionStatus": "FAILED"}]
    rig.feed(state_message(rig, doc))
    assert not a.cancelling and not b.cancelling and a.order_id == b.order_id
    assert a.state != c.QUEUED and b.state != c.QUEUED and len(rig.station.calls.open_calls()) == 2


def test_an_order_from_the_panel_waits_and_pairs_like_a_press(rig):
    free_agv(rig)
    assert rig.station._on_command("add", ("MRU3", "C"))[0] == 200
    rig.step()
    assert rig.link.orders() == []  # alone: it waits for a second machine
    assert rig.snapshot()["machines"]["MRU3"]["pair_wait_s"] == WAIT
    b = press(rig, "MRU1", "A")
    assert b.order_id == rig.station.calls.open_for("MRU3").order_id and len(rig.link.orders()) == 1


def test_an_order_from_the_panel_goes_alone_after_the_wait(rig):
    free_agv(rig)
    rig.station._on_command("add", ("MRU3", "C"))
    rig.clock.advance(WAIT - 1)
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.orders() == []
    rig.clock.advance(1)
    rig.feed(state_message(rig, idle_doc()))
    assert [o["orderId"][:5] for o in rig.link.orders()] == ["MRU3-"]


def test_a_refused_pair_shows_one_note_on_both(rig):
    a, b = form_pair(rig)
    doc = idle_doc()
    doc["errors"] = [{"errorType": "DEPARTURE_REFUSED", "errorLevel": "WARNING", "errorReferences": [
        {"referenceKey": "orderId", "referenceValue": a.order_id},
        {"referenceKey": "orderUpdateId", "referenceValue": "0"},
        {"referenceKey": "reason", "referenceValue": "TROLLEY_PRESENT"}]}]
    rig.feed(state_message(rig, doc))
    assert a.note == b.note == "DEPARTURE_REFUSED TROLLEY_PRESENT"


# -- Send now (owner, 2026-11-12) -----------------------------------------------------------------------------------
def go(rig, call):
    result = rig.station._on_command("go", call.seq)
    rig.step()
    return result


def test_send_now_sends_a_waiting_call_alone_at_once(rig):
    free_agv(rig)
    call = press(rig, "MRU2")
    rig.clock.advance(30)
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.orders() == []
    assert go(rig, call) == (200, {"ok": True})
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU2-") and "+" not in sent[0]["orderId"]
    assert events(rig, "go_now_requested")[-1]["seq"] == call.seq
    assert events(rig, "go_now_requested")[-1]["waited_s"] == 30


def test_send_now_still_waits_for_the_agv_to_be_free(rig):
    rig.feed(connect(rig))  # no state yet: not free
    call = press(rig, "MRU2")
    assert go(rig, call)[0] == 200 and rig.link.orders() == []
    assert rig.snapshot()["queue"][0]["pair_wait_until"] is None and rig.snapshot()["queue"][0]["go_alone"]
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU2-") and "+" not in sent[0]["orderId"]


def test_send_now_still_pairs_with_a_caller_who_came_first(rig):
    rig.feed(connect(rig))
    call = press(rig, "MRU4")
    go(rig, call)
    press(rig, "MRU2", "A")
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU2+MRU4-")


def test_send_now_is_refused_for_a_call_not_waiting_for_a_pair(rig, tmp_path):
    free_agv(rig)
    a = press(rig, "MRU2")
    third = press(rig, "MRU4", "A")  # pairs with a at once
    assert a.order_id is not None
    assert go(rig, a)[0] == 409
    later = press(rig, "MRU1", "B")  # behind the pair, but alone in its group: it waits for its own partner (B2)
    assert later.order_id is None and go(rig, later)[0] == 200
    assert rig.station._on_command("go", 999)[0] == 404
    assert len(rig.link.orders()) == 1 and third.order_id == a.order_id and later.order_id is None


def test_send_now_is_refused_with_pairs_off(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    try:
        rig.feed(connect(rig))
        call = press(rig, "MRU2")
        assert rig.station._on_command("go", call.seq)[0] == 409
    finally:
        rig.close()


def test_send_now_survives_a_restart(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    rig.cc.pair_wait_s = WAIT
    rig.feed(connect(rig))
    call = press(rig, "MRU2")
    go(rig, call)
    rig.close()
    again = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True)
    again.cc.pair_wait_s = WAIT
    try:
        assert again.station.calls.open_for("MRU2").go_alone
        again.feed(connect(again), state_message(again, idle_doc()))
        sent = again.link.orders()
        assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU2-")
    finally:
        again.close()


# -- restart and link loss ------------------------------------------------------------------------------------------
def test_a_pair_sent_and_not_seen_is_resent_with_the_same_id(rig):
    a, b = form_pair(rig)
    rig.clock.advance(contract.FRESH_S + contract.RESEND_S)
    rig.step()
    assert len(rig.link.orders()) == 1
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 2 and sent[1]["orderId"] == a.order_id == b.order_id
    assert sent[1]["nodes"] == sent[0]["nodes"]


def test_a_queued_pair_survives_a_restart(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    rig.cc.pair_wait_s = WAIT
    a, b = form_pair(rig)
    order_id = a.order_id
    rig.close()
    again = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True)
    again.cc.pair_wait_s = WAIT
    try:
        calls = again.station.calls.open_calls()
        assert {x.order_id for x in calls} == {order_id} and len(calls) == 2
        again.feed(connect(again), state_message(again, idle_doc()))
        sent = again.link.orders()
        assert len(sent) == 1 and sent[0]["orderId"] == order_id
    finally:
        again.close()


def test_a_restart_mid_pair_adopts_nothing_and_carries_on(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    rig.cc.pair_wait_s = WAIT
    a, b = form_pair(rig)
    order_id = a.order_id
    rig.feed(state_message(rig, pair_doc(order_id, {"ATT": "FINISHED", "MW-1": "FINISHED"}, 4)))
    rig.close()
    again = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True)
    try:
        again.feed(connect(again), state_message(again, pair_doc(order_id, {k: "FINISHED" for k in KEYS[:4]}, 8)))
        by_machine = {x.machine: x for x in again.station.calls.open_calls()}
        assert by_machine["MRU1"].state == c.AWAY and by_machine["MRU3"].state == c.RETURNING
        assert not any(x.adopted for x in by_machine.values()) and again.link.published == []
    finally:
        again.close()


def test_an_unknown_pair_order_is_adopted_as_two_calls(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    try:
        oid = "MRU2+MRU4-20261111T081530"
        rig.feed(connect(rig), state_message(rig, pair_doc(oid, {"ATT": "FINISHED", "MW-2": "FINISHED"}, 4)))
        calls = rig.station.calls.open_calls()
        assert sorted(x.machine for x in calls) == ["MRU2", "MRU4"] and all(x.adopted for x in calls)
        assert rig.link.published == []
    finally:
        rig.close()


def test_a_foreign_or_doubled_order_id_is_not_a_pair():
    assert orders.machines_of("MRU1+MRU1-20261111T081530") == []
    assert orders.machines_of("BTU17+MRU1-20261111T081530") == []
    assert orders.machines_of("MRU3+MRU1-20261111T081530") == ["MRU1", "MRU3"]  # always circuit order
    with pytest.raises(ValueError):
        orders.build_order(["MRU1", "MRU1"], "x", {}, 0, 0, None)


# -- through a real broker, with the fake AGV -----------------------------------------------------------------------
def test_a_pair_end_to_end_through_a_private_broker(tmp_path):
    from helpers import wait_until
    from test_end_to_end import TIMEOUT, World

    world = World(tmp_path, pair_wait_s=WAIT)
    seen = []
    try:
        world.press("MRU3", "C")
        world.press("MRU1", "A")
        wait_until(lambda: world.agv.order_id.startswith("MRU1+MRU3-"), TIMEOUT, what="the pair order taken")

        def at_stop(action):
            seen.append(action)
            if action == "MW-3":  # the near machine is AWAY while the AGV serves the far one
                wait_until(lambda: world.station.calls.open_for("MRU1").state == c.AWAY, TIMEOUT, what="MRU1 away")

        world.agv.run_pair_trip(at_stop)
        wait_until(lambda: world.station.calls.open_calls() == [], TIMEOUT, what="both calls closed")
        assert [x.state for x in world.station.calls.recent[-2:]] == [c.CLOSED, c.CLOSED]
        assert seen == ["ATT", "MW-1", "MW-3", "ME-3", "ME-1", "HOME"]
        assert len(world.agv.received_orders()) >= 1 and world.agv.received_instant_actions() == []
    finally:
        world.close()


# -- against the AGV's own builder (its reply of 2026-11-11) --------------------------------------------------------
AGV_LIVE = {"serial": "agv1", "manufacturer": "gvi", "home_node": "HOME-N2", "attach_node": "ATT"}


def _agv_golden():
    import json
    from pathlib import Path

    return json.loads((Path(__file__).parent / "fixtures" / "agv_pair_order.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("given", [["MRU1", "MRU3"], ["MRU3", "MRU1"]])
def test_the_pair_order_equals_what_the_agv_builder_makes(given):
    from datetime import datetime, timezone

    golden = _agv_golden()
    body = orders.build_order(given, golden["orderId"], AGV_LIVE, 0, 7, datetime.now(timezone.utc))
    assert body["nodes"] == golden["nodes"]  # an extra key anywhere is refused by the AGV (SHAPE, INVALID_ORDER_ACTION)
    assert body["edges"] == golden["edges"]


@pytest.mark.parametrize("first,second", [(a, b) for a in orders.MACHINES for b in orders.MACHINES if a != b])
def test_every_pair_goes_closer_machine_first_whoever_pressed_first(tmp_path, first, second):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    rig.cc.pair_wait_s = WAIT
    try:
        form_pair(rig, first, second)
        order = rig.link.orders()[0]
        near, far = sorted((first, second), key=list(orders.MACHINES).index)
        assert order["orderId"].startswith(f"{near}+{far}-")
        releases = [n["nodeId"] for n in order["nodes"] if n["nodeId"].startswith("MW-")]
        takes = [n["nodeId"] for n in order["nodes"] if n["nodeId"].startswith("ME-")]
        assert releases == [f"MW-{near[-1]}", f"MW-{far[-1]}"] and takes == [f"ME-{far[-1]}", f"ME-{near[-1]}"]
    finally:
        rig.close()


def test_the_contract_pair_example_is_what_the_station_builds():
    from datetime import datetime, timezone

    from contract_examples import examples

    example = examples()["Order for MRU1 and MRU3, a pair"]
    agv = dict(AGV_LIVE, home_node="HOME-N")
    body = orders.build_order(["MRU3", "MRU1"], example["orderId"], agv, example["headerId"],
                              example["seenStateHeaderId"], datetime.now(timezone.utc))
    assert {k: v for k, v in body.items() if k != "timestamp"} == {k: v for k, v in example.items() if k != "timestamp"}
