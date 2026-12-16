"""Ending an AGV's order under way from the station (owner, 2026-12-16; docs/agv/agv-prompt-end-trip.md)."""
import pytest

from station import calls as c
from station import contract
from station_helpers import free_agv, state_message, trip_doc
from station_rig import Rig, press_event


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True)
    yield instance
    instance.close()


def at(rig, call, stage="AT_RELEASE", **changes):
    doc = trip_doc(stage, call.order_id)
    doc.update(changes)
    rig.feed(state_message(rig, doc))
    return doc


def under_way(rig, stage="AT_RELEASE"):
    free_agv(rig)
    rig.feed(press_event("MRU3", "C"))
    call = rig.station.calls.open_for("MRU3")
    at(rig, call, stage)
    return call


def ask(rig, call, serial="agv1"):
    reply = rig.station._on_command("end_trip", (serial, call.order_id))
    rig.step()
    return reply


def action(rig):
    return rig.link.cancels()[-1]["actions"][0]


def ended(call, action_id, stage="AT_RELEASE"):
    doc = trip_doc(stage, call.order_id)
    doc.update(nodeStates=[], edgeStates=[], driving=False)
    doc["actionStates"] = [dict(a, actionStatus="FAILED") if a["actionStatus"] != "FINISHED" else a
                           for a in doc["actionStates"]]
    doc["instantActionStates"] = [{"actionId": action_id, "actionType": "cancelOrder", "actionStatus": "FINISHED"}]
    doc["errors"] = [{"errorType": "TRIP_ABORTED", "errorLevel": "CRITICAL", "errorReferences": [
        {"referenceKey": "orderId", "referenceValue": call.order_id}]}]
    return doc


def refused(call, action_id, reason=None, kind="CANCEL_REFUSED"):
    doc = trip_doc("AT_RELEASE", call.order_id)
    doc["instantActionStates"] = [{"actionId": action_id, "actionType": "cancelOrder", "actionStatus": "FAILED"}]
    references = [{"referenceKey": "actionId", "referenceValue": action_id}]
    references += [{"referenceKey": "reason", "referenceValue": reason}] if reason else []
    doc["errors"] = [{"errorType": kind, "errorLevel": "WARNING", "errorReferences": references}]
    return doc


def last(rig):
    return rig.snapshot()["agvs"][0]["end_trip"]["last"]


@pytest.mark.parametrize("mode", ["AUTOMATIC", "MANUAL"])
def test_the_call_ends_only_when_the_agv_shows_its_order_gone(rig, mode):
    call = under_way(rig)
    at(rig, call, operatingMode=mode)
    assert rig.snapshot()["agvs"][0]["end_trip"]["block"] is None
    assert ask(rig, call) == (200, {"ok": True, "result": "asked"})
    sent = action(rig)
    assert sent["actionType"] == "cancelOrder" and sent["actionId"].startswith(f"end-{call.order_id}-")
    assert sent["actionParameters"] == [{"key": "orderId", "value": call.order_id}, {"key": "endTrip", "value": "true"}]
    assert call.state == c.AT_RELEASE and last(rig)["result"] == "asked"
    rig.feed(state_message(rig, ended(call, sent["actionId"])))
    assert call.state == c.ABORTED and rig.station.calls.open_calls() == []
    assert last(rig)["result"] == "finished" and len(rig.station.calls.banners) == 1
    rig.feed(press_event("MRU3", "C"))
    assert rig.station.calls.open_for("MRU3").state == c.QUEUED  # the machine can call again


def test_it_is_asked_again_every_2_s_with_one_id_and_given_up_after_6(rig):
    call = under_way(rig)
    ask(rig, call)
    for _ in range(6):
        rig.clock.advance(1)
        at(rig, call)
    assert len(rig.link.cancels()) == 4 and len({p["actions"][0]["actionId"] for p in rig.link.cancels()}) == 1
    assert last(rig)["result"] == "asked"
    rig.clock.advance(0.5)
    rig.step()
    assert last(rig)["result"] == "no_answer" and call.state == c.AT_RELEASE
    sent = len(rig.link.cancels())
    rig.clock.advance(5)
    at(rig, call)
    assert len(rig.link.cancels()) == sent
    assert ask(rig, call)[0] == 200  # and it can be asked anew, as a new request
    assert len({p["actions"][0]["actionId"] for p in rig.link.cancels()}) == 2


def test_an_agv_that_moves_is_not_asked_and_not_asked_again(rig):
    call = under_way(rig)
    ask(rig, call)
    rig.clock.advance(3)
    at(rig, call, driving=True)
    assert len(rig.link.cancels()) == 1
    rig.clock.advance(10)
    at(rig, call, driving=True)
    assert ask(rig, call) == (409, {"ok": False, "error": "moving"})


@pytest.mark.parametrize("reason,kind,result", [
    ("MOVING", "CANCEL_REFUSED", "moving"), (None, "CANCEL_REFUSED", "refused"), (None, "NO_ORDER_TO_CANCEL", "no_order")])
def test_a_refusal_leaves_the_trip_as_it_is(rig, reason, kind, result):
    call = under_way(rig)
    ask(rig, call)
    rig.feed(state_message(rig, refused(call, action(rig)["actionId"], reason, kind)))
    assert last(rig)["result"] == result
    assert call.state == c.AT_RELEASE and not call.cancelling and rig.station.calls.banners == []


def test_nothing_is_sent_without_a_fresh_state_an_order_or_for_another_order(rig):
    free_agv(rig)
    assert rig.station._on_command("end_trip", ("agv1", "MRU3-20261105T081530"))[1]["error"] == "no_order"
    assert rig.station._on_command("end_trip", ("agv9", "x"))[0] == 404
    rig.feed(press_event("MRU3", "C"))
    call = rig.station.calls.open_for("MRU3")
    at(rig, call)
    assert rig.station._on_command("end_trip", ("agv1", "MRU1-20261105T081530"))[1]["error"] == "other_order"
    rig.clock.advance(contract.FRESH_S + 1)
    assert ask(rig, call)[1]["error"] == "offline"
    assert rig.link.cancels() == []


def test_a_trip_ended_before_it_passed_att_holds_z1_until_the_floor_is_checked(rig):
    """The one thing that must never happen: the station reading it as "never moved" and sending the other AGV."""
    call = under_way(rig, "AT_PICKUP")
    ask(rig, call)
    rig.feed(state_message(rig, ended(call, action(rig)["actionId"], "AT_PICKUP")))
    held, _reason, operator, kind = rig.station.traffic.z1("agv1", rig.clock(), None)
    assert (held, operator, kind) == (True, True, "ended_early")


def test_a_cluster_grant_outlives_the_ended_trip(rig):
    """Amendment 1: the AGV may stand inside the zone, so the other AGV must not get it."""
    call = under_way(rig)
    entry = {"requestId": f"{call.order_id}:CLUSTER:1", "requestType": "ACCESS", "zoneId": contract.ZONE_ID,
             "zoneSetId": contract.ZONE_SET_ID, "requestStatus": "GRANTED"}
    at(rig, call, zoneRequests=[entry])
    ask(rig, call)
    rig.feed(state_message(rig, dict(ended(call, action(rig)["actionId"]), zoneRequests=[entry])))
    traffic = rig.snapshot()["traffic"]
    assert call.state == c.ABORTED and (traffic["state"], traffic["holder"]) == ("held", "agv1")


def test_a_station_restart_sends_nothing_again(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    call = under_way(rig)
    ask(rig, call)
    rig.close()
    again = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True)
    try:
        free = again.station.calls.open_for("MRU3")
        from station_helpers import connect
        again.feed(connect(again), state_message(again, trip_doc("AT_RELEASE", call.order_id)))
        assert free.order_id == call.order_id and again.link.cancels() == []
    finally:
        again.close()
