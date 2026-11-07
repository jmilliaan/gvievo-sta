"""No waiting call outlives the link: an order sent when it returns could start the AGV from home with someone beside it."""
import time

import pytest

from station import calls as c
from station import contract
from station_helpers import connect, connection_message, free_agv, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event

LOST = contract.FRESH_S + 0.1


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True)
    yield instance
    instance.close()


def press(rig, machine="MRU3", kind="C"):
    rig.feed(press_event(machine, kind))
    return rig.station.calls.open_for(machine)


def events(rig, name):
    return [e for e in rig.log_events() if e.get("event") == name]


def test_a_press_during_an_outage_makes_no_call_and_sends_nothing_when_the_link_returns(rig):
    free_agv(rig)
    rig.clock.advance(LOST)
    assert press(rig) is None
    assert events(rig, "press_refused_no_link")[0]["machine"] == "MRU3"
    assert "AGV not reachable" in str(rig.snapshot()["machines"]["MRU3"])
    rig.feed(state_message(rig, idle_doc()))
    rig.clock.advance(10)
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.orders() == [] and rig.station.calls.open_for("MRU3") is None


def test_a_press_before_any_state_has_arrived_is_refused(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    try:
        assert press(rig) is None
    finally:
        rig.close()


def test_a_retained_online_alone_does_not_make_the_agv_reachable(rig):
    free_agv(rig)
    rig.clock.advance(LOST)
    rig.step()
    assert rig.station.views["agv1"].connection == "ONLINE"
    assert press(rig) is None


def test_a_press_with_the_broker_gone_is_refused(rig):
    free_agv(rig)
    rig.link.is_connected = False
    rig.feed(("mqtt_disconnected", "gone"))
    assert press(rig) is None


def test_a_press_with_a_fresh_state_still_works(rig):
    free_agv(rig)
    call = press(rig)
    assert call is not None and len(rig.link.orders()) == 1


def test_a_call_waiting_behind_a_trip_is_dropped_when_the_link_goes(rig):
    free_agv(rig)
    first = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", first.order_id)))
    second = press(rig, "MRU1", "A")
    assert second.order_id is None
    rig.clock.advance(LOST)
    rig.step()
    assert rig.station.calls.open_for("MRU1") is None and second.state == c.CANCELLED
    banners = rig.station.calls.banners
    assert len(banners) == 1 and banners[0]["kind"] == "dropped_no_link" and "MRU1 call dropped" in banners[0]["text"]
    assert rig.station.calls.open_for("MRU3") is first and first.state == c.TO_PICKUP
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", first.order_id)))
    assert len(rig.link.orders()) == 1


def test_the_drop_is_announced_once(rig):
    free_agv(rig)
    first = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", first.order_id)))
    press(rig, "MRU1", "A")
    rig.clock.advance(LOST)
    for _ in range(3):
        rig.step()
    assert len(rig.station.calls.banners) == 1 and len(events(rig, "call_dropped_no_link")) == 1


def test_an_order_sent_and_not_confirmed_is_not_resent(rig):
    free_agv(rig)
    call = press(rig)
    assert len(rig.link.orders()) == 1
    rig.clock.advance(LOST)
    rig.step()
    assert call.cancelling and "call withdrawn" in rig.station.calls.banners[0]["text"]
    rig.feed(state_message(rig, idle_doc()))
    rig.clock.advance(contract.CANCEL_WATCH_S + 1)
    rig.feed(state_message(rig, idle_doc()))
    assert len(rig.link.orders()) == 1 and rig.station.calls.open_for("MRU3") is None


def test_an_order_the_agv_did_take_is_cancelled_when_the_link_returns(rig):
    free_agv(rig)
    call = press(rig)
    rig.clock.advance(LOST)
    rig.step()
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    assert len(rig.link.cancels()) == 1 and len(rig.link.orders()) == 1


def test_a_trip_under_way_is_never_dropped_and_its_result_is_read_on_reconnect(rig):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    rig.clock.advance(300)
    rig.step()
    assert call.state == c.TO_PICKUP and not call.cancelling and rig.station.calls.banners == []
    rig.feed(state_message(rig, trip_doc("Closed", call.order_id)))
    assert call.state == c.CLOSED and rig.link.cancels() == []


def test_a_held_button_gives_no_second_chance_when_the_link_returns(rig):
    free_agv(rig)
    rig.clock.advance(LOST)
    assert press(rig) is None
    rig.feed(connect(rig), state_message(rig, idle_doc()))
    rig.step()
    assert rig.station.calls.open_for("MRU3") is None and rig.link.orders() == []


def cancelled_doc(order_id):
    return {**idle_doc(), "orderId": order_id, "errors": [{
        "errorType": "DEPARTURE_CANCELLED", "errorLevel": "WARNING",
        "errorReferences": [{"referenceKey": "orderId", "referenceValue": order_id}]}]}


def test_a_departure_cancelled_during_an_outage_is_not_retried(rig):
    free_agv(rig)
    call = press(rig)
    order_id = call.order_id
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", order_id)))
    rig.clock.advance(30)
    rig.feed(state_message(rig, cancelled_doc(order_id)))
    rig.clock.advance(10)
    rig.feed(state_message(rig, idle_doc()))
    assert call.state == c.CANCELLED and len(rig.link.orders()) == 1
    assert "press again" in rig.station.calls.banners[0]["text"].lower()


def test_a_departure_cancelled_with_the_link_up_still_retries(rig):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    rig.clock.advance(1)
    rig.feed(state_message(rig, cancelled_doc(call.order_id)))
    rig.clock.advance(1)
    rig.feed(state_message(rig, idle_doc()))
    assert call.state == c.QUEUED and len(rig.link.orders()) == 2


def test_an_order_aborted_during_an_outage_is_shown_and_not_resent(rig):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    rig.clock.advance(120)
    rig.feed(state_message(rig, {**idle_doc(), "orderId": call.order_id, "lastNodeId": "MW-3", "lastNodeSequenceId": 4}))
    rig.clock.advance(30)
    rig.feed(state_message(rig, idle_doc()))
    assert call.state == c.ABORTED and len(rig.link.orders()) == 1
    assert "MRU3 trip aborted at MW-3" in rig.station.calls.banners[0]["text"]
    assert rig.station.calls.open_for("MRU3") is None


def test_a_trip_going_on_through_an_outage_keeps_its_stage_after_reconnect(rig):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    rig.clock.advance(124)
    rig.feed(state_message(rig, trip_doc("TO_MACHINE", call.order_id)))
    assert call.state == c.TO_MACHINE and rig.station.calls.banners == [] and rig.link.cancels() == []


def test_repeating_online_is_not_a_reconnect(rig):
    free_agv(rig)
    before = list(events(rig, "agv_link"))
    for header in range(100, 104):
        rig.clock.advance(1)
        rig.feed(state_message(rig, idle_doc()), connection_message("ONLINE", header=header))
        assert rig.station.views["agv1"].state_since_link
        assert rig.snapshot()["agvs"][0]["free"]
    assert events(rig, "agv_link") == before and not events(rig, "mqtt_connected")[1:]


def test_repeating_online_does_not_keep_a_silent_agv_reachable(rig):
    free_agv(rig)
    for header in range(100, 104):
        rig.clock.advance(1.1)
        rig.feed(connection_message("ONLINE", header=header))
    assert rig.snapshot()["agvs"][0]["link"] == "stale" and press(rig) is None


def test_the_order_names_a_state_received_since_a_quick_broker_reconnect(rig):
    free_agv(rig)
    old = rig.station.views["agv1"].last_header_id
    rig.link.is_connected = False
    rig.feed(("mqtt_disconnected", "gone"))
    rig.link.is_connected = True
    rig.feed(connect(rig))
    assert rig.station.views["agv1"].state_since_link is False
    assert press(rig) is None and rig.link.orders() == []
    rig.feed(state_message(rig, idle_doc()))
    new = rig.station.views["agv1"].last_header_id
    assert new != old and press(rig) is not None
    assert rig.link.orders()[0]["seenStateHeaderId"] == new


def test_the_order_names_a_state_received_since_a_quick_agv_reconnect(rig):
    free_agv(rig)
    rig.feed(connection_message("CONNECTION_BROKEN", header=50), connection_message("ONLINE", header=51))
    assert press(rig) is None and rig.link.orders() == []
    rig.feed(state_message(rig, idle_doc()))
    assert press(rig) is not None
    assert rig.link.orders()[0]["seenStateHeaderId"] == rig.station.views["agv1"].last_header_id


def test_a_missing_loads_is_not_an_error(rig):
    doc = idle_doc()
    doc.pop("loads", None)
    rig.feed(connect(rig), state_message(rig, doc))
    agv = rig.snapshot()["agvs"][0]
    assert agv["free"] and agv["trolley"] == "unknown" and agv["link"] == "fresh"
    assert not events(rig, "message_dropped") and press(rig) is not None and len(rig.link.orders()) == 1


def test_through_a_real_private_broker_an_outage_press_never_reaches_the_agv(tmp_path):
    from helpers import wait_until
    from test_end_to_end import TIMEOUT, World

    world = World(tmp_path)
    try:
        world.agv.pause_publishing()
        wait_until(lambda: world.station.snapshot["agvs"][0]["link"] == "stale", TIMEOUT, what="stale")
        world.press("MRU3", "C")
        wait_until(lambda: "AGV not reachable" in str(world.station.snapshot["machines"]["MRU3"]), TIMEOUT, what="refusal")
        assert world.station.calls.open_for("MRU3") is None
        world.agv.pause_publishing(False)
        world.agv.publish_state()
        world.wait_free()
        time.sleep(contract.RESEND_S + 0.5)
        assert world.agv.received_orders() == [] and world.station.calls.open_for("MRU3") is None
    finally:
        world.close()


def test_mqtt_off_keeps_its_screen_only_queue(tmp_path):
    rig = Rig(tmp_path)
    try:
        call = press(rig)
        rig.clock.advance(60)
        rig.step()
        assert call is not None and rig.station.calls.open_for("MRU3") is call
    finally:
        rig.close()
