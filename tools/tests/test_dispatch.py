"""S5: the AGV-free check, sending, refusals and cancel. The core with a fake link and a fake clock."""
from types import SimpleNamespace

import pytest

from station import calls as c
from station import contract
from station.dispatch import AgvView, agv_free
from station_helpers import connect, connection_message, free_agv, idle_doc, refused, state_message, trip_doc
from station_rig import Rig, press_event


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True)
    yield instance
    instance.close()


def free_view():
    return AgvView("agv1", connection="ONLINE", last_state=idle_doc(), last_state_t=100.0, last_header_id=1)


def fake_call(state="QUEUED", cancelling=False, order_id=None):
    return SimpleNamespace(agv="agv1", state=state, cancelling=cancelling, order_id=order_id)


def not_ready_doc():
    doc = idle_doc()
    doc["errors"] = [{"errorType": "NOT_READY", "errorReferences": [
        {"referenceKey": "reason", "referenceValue": "TROLLEY_UNKNOWN"},
        {"referenceKey": "reason", "referenceValue": "SETTLING"}]}]
    return doc


def _with(**fields):
    view = free_view()
    for key, value in fields.items():
        setattr(view, key, value)
    return view


FREE_CASES = {
    "1-online": (_with(connection="OFFLINE"), [], ["CONNECTION_NOT_ONLINE"]),
    "1-missing": (_with(connection=None), [], ["CONNECTION_NOT_ONLINE"]),
    "2-stale": (_with(last_state_t=96.9), [], ["STATE_STALE"]),
    "3-mode": (_with(last_state=dict(idle_doc(), operatingMode="MANUAL")), [], ["NOT_AUTOMATIC"]),
    "4-nodes": (_with(last_state=dict(idle_doc(), nodeStates=[{"nodeId": "ATT"}])), [], ["ORDER_ACTIVE"]),
    "4-edges": (_with(last_state=dict(idle_doc(), edgeStates=[{"edgeId": "x"}])), [], ["ORDER_ACTIVE"]),
    "5-not-ready": (_with(last_state=not_ready_doc()), [], ["NOT_READY", "TROLLEY_UNKNOWN", "SETTLING"]),
    "6-call": (free_view(), [fake_call("TO_PICKUP")], ["CALL_ACTIVE"]),
    "R4-cancel": (free_view(), [fake_call(cancelling=True, order_id="X")], ["CANCEL_PENDING"]),
}


@pytest.mark.parametrize("name", sorted(FREE_CASES))
def test_free_needs_each_condition(name):
    view, calls, expected = FREE_CASES[name]
    assert agv_free(view, calls, 100.0) == expected


def test_free_at_exactly_three_seconds():
    assert agv_free(free_view(), [], 103.0) == []


def test_free_ignores_loads_and_safety_state():
    doc = idle_doc()
    doc["loads"] = [{"loadType": "TROLLEY", "loadPosition": "rear"}]
    doc["safetyState"] = {"activeEmergencyStop": "MANUAL", "fieldViolation": True}
    doc["powerSupply"] = {"stateOfCharge": 0, "charging": True}
    assert agv_free(_with(last_state=doc), [], 100.0) == []


def press(rig, machine="MRU3", kind="C"):
    rig.feed(press_event(machine, kind))
    return rig.station.calls.open_for(machine)


def test_order_sent_at_once_then_every_2s(rig):
    free_agv(rig)
    call = press(rig)
    assert len(rig.link.orders()) == 1 and call.order_id.startswith("MRU3-") and call.agv == "agv1"
    rig.clock.advance(1.9)
    rig.feed(state_message(rig, idle_doc()))
    assert len(rig.link.orders()) == 1
    rig.clock.advance(0.1)
    rig.step()
    assert len(rig.link.orders()) == 2
    assert rig.link.orders()[0]["orderId"] == rig.link.orders()[1]["orderId"]
    assert [o["headerId"] for o in rig.link.orders()] == [0, 1]


def test_sending_stops_when_shown(rig):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    assert call.state == c.TO_PICKUP and call.shown
    rig.clock.advance(5)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    assert len(rig.link.orders()) == 1


def test_sending_stops_when_not_free(rig):
    free_agv(rig)
    press(rig)
    rig.feed(state_message(rig, not_ready_doc()))
    rig.clock.advance(5)
    rig.feed(state_message(rig, not_ready_doc()))
    assert len(rig.link.orders()) == 1


def test_resumes_with_same_id(rig):
    free_agv(rig)
    call = press(rig)
    first_id = call.order_id
    rig.feed(state_message(rig, not_ready_doc()))
    rig.clock.advance(5)
    rig.feed(state_message(rig, idle_doc()))
    assert [o["orderId"] for o in rig.link.orders()] == [first_id, first_id]


def test_seen_header_is_last_received_not_largest(rig):
    free_agv(rig)
    higher = dict(idle_doc(), headerId=900, _keep=True)
    rig.feed(state_message(rig, higher))
    restarted = dict(idle_doc(), headerId=3, _keep=True)  # the AGV restarted and counts from 0 again
    rig.feed(state_message(rig, restarted))
    press(rig)
    assert rig.link.orders()[0]["seenStateHeaderId"] == 3


def test_nothing_sent_with_send_orders_off(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=False)
    free_agv(rig)
    call = press(rig)
    rig.clock.advance(10)
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.published == [] and call.order_id is None
    assert rig.snapshot()["flags"]["send_orders"] is False
    rig.close()


def test_nothing_sent_without_fresh_state(rig):
    rig.feed(connect(rig))
    call = press(rig)
    assert call is not None and rig.link.published == []  # the press is taken and waits (owner, 2026-11-11)
    rig.feed(state_message(rig, idle_doc()))
    assert len(rig.link.orders()) == 1
    rig.clock.advance(3.1)
    rig.step()
    assert len(rig.link.orders()) == 1


def test_nothing_sent_when_the_broker_is_gone(rig):
    free_agv(rig)
    rig.link.is_connected = False
    rig.feed(("mqtt_disconnected", "gone"))
    press(rig)
    assert rig.link.published == []
    assert rig.snapshot()["agvs"][0]["link"] == "broker_down"


def test_a_reconnect_needs_the_connection_message_again(rig):
    free_agv(rig)
    rig.feed(("mqtt_connected",))
    assert rig.station.views["agv1"].connection is None
    press(rig)
    assert rig.link.published == []
    rig.feed(connection_message("ONLINE"))
    rig.feed(state_message(rig, idle_doc()))
    assert press(rig) is not None and len(rig.link.orders()) == 1


@pytest.mark.parametrize("kind", list(contract.RETRYABLE_REFUSALS))
def test_retryable_refusal_keeps_sending_and_shows_reason(rig, kind):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, refused(kind, call.order_id, "TROLLEY_UNKNOWN")))
    assert call.send_stop is None and call.note == f"{kind} TROLLEY_UNKNOWN"
    assert rig.station.calls.banners == []
    rig.clock.advance(2)
    rig.feed(state_message(rig, refused(kind, call.order_id, "TROLLEY_UNKNOWN")))
    assert len(rig.link.orders()) == 2
    assert sum(e["event"] == "order_refused" for e in rig.log_events()) == 1


@pytest.mark.parametrize("kind", list(contract.STOPPING_REFUSALS))
def test_other_refusal_stops_sending_and_raises_banner(rig, kind):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, refused(kind, call.order_id, "WHY")))
    assert call.send_stop
    banners = rig.station.calls.banners
    assert len(banners) == 1 and banners[0]["kind"] == "send_stopped"
    assert "MRU3 ditolak AGV" in banners[0]["text"] and kind in banners[0]["text"]
    rig.clock.advance(10)
    rig.feed(state_message(rig, idle_doc()))
    assert len(rig.link.orders()) == 1


def test_an_old_refusal_does_not_count_against_a_new_id(rig):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, refused("NO_ROUTE_TO_TARGET", "MRU3-20200101T000000")))
    assert call.send_stop is None and rig.station.calls.banners == []


def stopped(rig, machine="MRU3", kind="C"):
    free_agv(rig)
    call = press(rig, machine, kind)
    rig.feed(state_message(rig, refused("NO_ROUTE_TO_TARGET", call.order_id)))
    return call


def test_later_calls_do_not_overtake_a_stopped_call(rig):
    call = stopped(rig)
    press(rig, "MRU1", "A")
    rig.clock.advance(10)
    rig.feed(state_message(rig, idle_doc()))
    assert {o["orderId"] for o in rig.link.orders()} == {call.order_id}


def test_ack_of_a_refusal_resumes_with_a_new_id(rig):
    call = stopped(rig)
    old_id = call.order_id
    banner = rig.station.calls.banners[0]
    assert rig.station._on_command("ack", banner["id"])[0] == 200
    assert call.send_stop is None and call.order_id is None
    rig.clock.advance(1)
    # The old error stays until the next accepted order, and must not stop the new attempt.
    rig.feed(state_message(rig, refused("NO_ROUTE_TO_TARGET", old_id)))
    assert call.send_stop is None and call.order_id != old_id
    assert rig.link.orders()[-1]["orderId"] == call.order_id
    assert [e["event"] for e in rig.log_events()].count("send_resumed") == 1


def test_cancel_ends_a_stopped_call(rig):
    call = stopped(rig)
    assert rig.station._on_command("cancel", call.seq)[0] == 200
    assert call.cancelling and rig.station.calls.banners == []
    rig.clock.advance(6.1)
    rig.feed(state_message(rig, idle_doc()))
    assert rig.station.calls.open_calls() == [] and call.state == c.CANCELLED


def test_no_second_call_while_one_is_past_queued(rig):
    free_agv(rig)
    first = press(rig)
    rig.feed(state_message(rig, trip_doc("AT_PICKUP", first.order_id)))
    second = press(rig, "MRU1", "A")
    rig.clock.advance(5)
    rig.feed(state_message(rig, trip_doc("AT_PICKUP", first.order_id)))
    assert second.order_id is None and len(rig.link.orders()) == 1


def cancelling(rig):
    free_agv(rig)
    call = press(rig)
    assert rig.station._on_command("cancel", call.seq) == (200, {"ok": True, "result": "cancelling"})
    return call


def test_cancel_order_only_for_a_cancelling_call_with_order_shown(rig):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    rig.clock.advance(5)
    rig.step()
    assert rig.link.cancels() == []
    assert rig.station._on_command("cancel", call.seq)[0] == 409

    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    other = press(rig, "MRU1", "A")
    other.order_id, other.agv = "MRU1-20261105T081530", "agv1"
    rig.station._on_command("cancel", other.seq)
    rig.clock.advance(1)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    assert rig.link.cancels() == []  # MRU1's order was never shown


def test_cancel_resends_every_2s_with_one_action_id(rig):
    call = cancelling(rig)
    active = trip_doc("TO_PICKUP", call.order_id)
    rig.feed(state_message(rig, active))
    assert len(rig.link.cancels()) == 1
    rig.clock.advance(1)
    rig.feed(state_message(rig, active))
    assert len(rig.link.cancels()) == 1
    rig.clock.advance(1)
    rig.feed(state_message(rig, active))
    assert len(rig.link.cancels()) == 2
    ids = {x["actions"][0]["actionId"] for x in rig.link.cancels()}
    assert ids == {f"cancel-{call.order_id}"}


def test_cancel_watch_six_seconds_then_delete(rig):
    call = cancelling(rig)
    rig.clock.advance(6.0)
    rig.feed(state_message(rig, idle_doc()))
    assert call.cancelling and rig.station.calls.open_for("MRU3") is call
    rig.clock.advance(0.1)
    rig.feed(state_message(rig, idle_doc()))
    assert call.state == c.CANCELLED and rig.link.cancels() == []


def test_cancel_waits_for_a_state(rig):
    call = cancelling(rig)
    rig.clock.advance(60)
    rig.step()
    assert call.cancelling and rig.station.calls.open_for("MRU3") is call


def test_cancel_watch_ignores_startup(rig):
    call = cancelling(rig)
    rig.clock.advance(7)
    rig.feed(state_message(rig, dict(idle_doc(), operatingMode="STARTUP")))
    assert call.cancelling and rig.station.calls.open_for("MRU3") is call


def test_cancelling_call_with_finished_cancel_is_cancelled(rig):
    call = cancelling(rig)
    rig.feed(state_message(rig, trip_doc("Cancelled", call.order_id)))
    assert call.state == c.CANCELLED and rig.station.calls.banners == []


def test_the_same_message_without_the_mark_is_an_abort(rig):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, trip_doc("Cancelled", call.order_id)))
    assert call.state == c.ABORTED and len(rig.station.calls.banners) == 1


def test_cancel_finished_deletes(rig):
    call = cancelling(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    assert call.cancelling
    rig.feed(state_message(rig, trip_doc("Cancelled", call.order_id)))
    assert rig.station.calls.open_calls() == [] and call.state == c.CANCELLED


def _with_cancel_result(doc, order_id, status, error=None):
    action_id = f"cancel-{order_id}"
    doc["instantActionStates"] = [{"actionId": action_id, "actionType": "cancelOrder", "actionStatus": status}]
    if error:
        doc["errors"].append({"errorType": error, "errorLevel": "WARNING", "errorReferences": [
            {"referenceKey": "actionId", "referenceValue": action_id},
            {"referenceKey": "orderId", "referenceValue": order_id}]})
    return doc


def test_cancel_refused_restores_real_state(rig):
    call = cancelling(rig)
    moving = _with_cancel_result(trip_doc("TO_MACHINE", call.order_id), call.order_id, "FAILED", "CANCEL_REFUSED")
    rig.feed(state_message(rig, moving))
    assert not call.cancelling and call.state == c.TO_MACHINE
    assert "terlambat untuk dibatalkan" in rig.snapshot()["machines"]["MRU3"]["note"]


def test_no_order_to_cancel_deletes(rig):
    call = cancelling(rig)
    doc = _with_cancel_result(idle_doc(), call.order_id, "FAILED", "NO_ORDER_TO_CANCEL")
    rig.feed(state_message(rig, doc))
    assert call.state == c.CANCELLED


def test_cancel_with_departure_cancelled_is_cancelled_not_requeued(rig):
    call = cancelling(rig)
    rig.feed(state_message(rig, trip_doc("Requeued", call.order_id)))
    assert call.state == c.CANCELLED and rig.station.calls.open_calls() == []


def test_cancelling_call_that_reached_home_closes(rig):
    call = cancelling(rig)
    rig.feed(state_message(rig, trip_doc("Closed", call.order_id)))
    assert call.state == c.CLOSED


def test_dispatch_held_while_cancelling(rig):
    cancelling(rig)
    second = press(rig, "MRU1", "A")
    rig.clock.advance(1)
    rig.feed(state_message(rig, idle_doc()))
    assert second.order_id is None and len(rig.link.orders()) == 1


def test_press_ignored_while_cancelling(rig):
    call = cancelling(rig)
    rig.feed(press_event("MRU3", "A", rise=9))
    assert call.ignored == 1 and len(rig.station.calls.open_calls()) == 1


def test_two_views_do_not_share_state():
    first, second = AgvView("agv1"), AgvView("agv2")
    first.connection = "ONLINE"
    first.last_state = idle_doc()
    assert second.connection is None and second.last_state is None
    calls = [fake_call("TO_PICKUP")]
    assert "CALL_ACTIVE" in agv_free(first, calls, 0.0)
    assert "CALL_ACTIVE" not in agv_free(second, calls, 0.0)


def test_a_requeue_from_row_4_gets_a_new_id(rig):
    free_agv(rig)
    call = press(rig)
    first = call.order_id
    seq = call.seq
    rig.feed(state_message(rig, trip_doc("Requeued", first)))
    assert call.state == c.QUEUED and call.requeues == 1 and not call.shown and call.seq == seq
    assert call.order_id is None and len(rig.link.orders()) == 1  # the example still shows NOT_READY: held back
    rig.clock.advance(1)
    rig.feed(state_message(rig, idle_doc()))
    assert call.order_id != first and rig.link.orders()[-1]["orderId"] == call.order_id


def test_the_requeue_limit_stops_sending(rig):
    free_agv(rig)
    call = press(rig)
    for _ in range(contract.REQUEUE_LIMIT):
        rig.feed(state_message(rig, trip_doc("Requeued", call.order_id)))
        rig.clock.advance(2)
        rig.feed(state_message(rig, idle_doc()))
    assert call.send_stop and call.requeues == contract.REQUEUE_LIMIT
    sent = len(rig.link.orders())
    rig.clock.advance(10)
    rig.feed(state_message(rig, idle_doc()))
    assert len(rig.link.orders()) == sent
    assert any("keberangkatan dibatalkan 3 kali" in b["text"] for b in rig.station.calls.banners)


def test_resends_are_counted_not_logged(rig):
    free_agv(rig)
    call = press(rig)
    for _ in range(4):
        rig.clock.advance(2)
        rig.feed(state_message(rig, idle_doc()))
    assert len(rig.link.orders()) == 5
    assert sum(e["event"] == "order_first_send" for e in rig.log_events()) == 1
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    accepted = [e for e in rig.log_events() if e["event"] == "order_accepted"]
    assert len(accepted) == 1 and accepted[0]["send_count"] == 5


def test_shown_is_saved_before_the_state_change_is_published(rig):
    free_agv(rig)
    call = press(rig)
    saved = []
    real_save = rig.station.save

    def watching_save():
        real_save()
        saved.append((call.shown, call.state))

    rig.station.save = watching_save
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    assert saved[0] == (True, c.QUEUED)
    assert saved[-1] == (True, c.TO_PICKUP)


def test_each_call_event_logged(rig):
    free_agv(rig)
    call = press(rig)
    order_id = call.order_id
    for stage in ("TO_PICKUP", "AT_PICKUP", "Closed"):
        rig.feed(state_message(rig, trip_doc(stage, order_id)))
    events = [e["event"] for e in rig.log_events()]
    for name in ("call_new", "order_first_send", "order_accepted", "call_state", "call_closed", "agv_link", "agv_mode"):
        assert name in events, name
    states = [(e["from"], e["to"], e["row"]) for e in rig.log_events() if e["event"] == "call_state"]
    assert states == [("QUEUED", "TO_PICKUP", 12), ("TO_PICKUP", "AT_PICKUP", 11)]
