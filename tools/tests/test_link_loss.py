"""Waiting calls outlive a link loss (owner, 2026-11-11). Nothing is sent without a fresh state, an order already
sent is resent with the same id and a current seenStateHeaderId, and a trip under way is never touched."""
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


def test_a_press_during_an_outage_makes_a_call_that_goes_when_the_link_returns(rig):
    free_agv(rig)
    rig.clock.advance(LOST)
    call = press(rig)
    assert call is not None and call.state == c.QUEUED and rig.link.orders() == []
    assert not events(rig, "press_refused_no_link") and rig.station.calls.banners == []
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"] == call.order_id
    assert sent[0]["seenStateHeaderId"] == rig.station.views["agv1"].last_header_id


def test_a_press_before_any_state_waits(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    try:
        call = press(rig)
        assert call is not None and rig.link.orders() == []
    finally:
        rig.close()


def test_a_retained_online_alone_sends_nothing(rig):
    free_agv(rig)
    rig.clock.advance(LOST)
    rig.step()
    assert rig.station.views["agv1"].connection == "ONLINE"
    assert press(rig) is not None and rig.link.orders() == []


def test_a_press_with_the_broker_gone_waits(rig):
    free_agv(rig)
    rig.link.is_connected = False
    rig.feed(("mqtt_disconnected", "gone"))
    assert press(rig) is not None and rig.link.published == []
    rig.link.is_connected = True
    rig.feed(connect(rig))
    assert rig.link.orders() == []
    rig.feed(state_message(rig, idle_doc()))
    assert len(rig.link.orders()) == 1


def test_a_press_after_the_agv_last_will_waits_and_goes_when_it_is_back(rig):
    free_agv(rig)
    rig.feed(connection_message("CONNECTIONBROKEN"))  # Wi-Fi lost far out on the map: the broker's last will
    call = press(rig)
    assert call is not None and call.state == c.QUEUED and rig.link.orders() == []
    assert not events(rig, "press_refused_no_link") and rig.station.calls.banners == []
    rig.clock.advance(600)
    rig.step()
    assert rig.station.calls.open_for("MRU3") is call and call.state == c.QUEUED and rig.link.orders() == []
    rig.feed(connection_message("ONLINE"), state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"] == call.order_id


def test_with_pairs_on_two_presses_during_an_outage_go_as_one_pair_when_it_is_back(rig):
    rig.cc.pair_wait_s = 600
    free_agv(rig)
    rig.feed(connection_message("CONNECTIONBROKEN"))
    a = press(rig, "MRU3")
    b = press(rig, "MRU1", "A")
    assert a.state == b.state == c.QUEUED and rig.link.orders() == []
    rig.feed(connection_message("ONLINE"), state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU1+MRU3-")
    assert a.order_id == b.order_id == sent[0]["orderId"]


def test_with_pairs_on_a_lone_press_whose_wait_ends_during_the_outage_goes_alone_when_it_is_back(rig):
    rig.cc.pair_wait_s = 600
    free_agv(rig)
    rig.clock.advance(LOST)
    call = press(rig, "MRU2")
    rig.clock.advance(900)
    rig.step()
    assert rig.station.calls.open_for("MRU2") is call and call.state == c.QUEUED and rig.link.orders() == []
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"].startswith("MRU2-") and "+" not in sent[0]["orderId"]


def test_a_call_waiting_behind_a_trip_survives_the_outage_and_goes_after_it(rig):
    free_agv(rig)
    first = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", first.order_id)))
    second = press(rig, "MRU1", "A")
    rig.clock.advance(120)
    rig.step()
    assert rig.station.calls.open_for("MRU1") is second and second.state == c.QUEUED
    assert rig.station.calls.banners == [] and len(rig.link.orders()) == 1
    rig.feed(state_message(rig, trip_doc("Closed", first.order_id)))
    rig.clock.advance(1)
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 2 and sent[1]["orderId"] == second.order_id and second.order_id.startswith("MRU1-")


def test_an_order_sent_and_not_seen_is_held_then_resent_with_the_same_id(rig):
    free_agv(rig)
    call = press(rig)
    order_id = call.order_id
    assert len(rig.link.orders()) == 1
    rig.clock.advance(LOST + contract.RESEND_S)
    rig.step()
    assert len(rig.link.orders()) == 1 and not call.cancelling  # no fresh state: nothing goes
    rig.feed(state_message(rig, idle_doc()))  # back, and the AGV never got it
    sent = rig.link.orders()
    assert len(sent) == 2 and sent[1]["orderId"] == order_id
    assert sent[1]["seenStateHeaderId"] == rig.station.views["agv1"].last_header_id


def test_an_order_the_agv_did_take_carries_on_with_no_cancel(rig):
    free_agv(rig)
    call = press(rig)
    rig.clock.advance(LOST)
    rig.step()
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    assert call.shown and call.state == c.TO_PICKUP
    assert rig.link.cancels() == [] and len(rig.link.orders()) == 1


def test_a_trip_under_way_is_never_touched_and_its_result_is_read_on_reconnect(rig):
    free_agv(rig)
    call = press(rig)
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    rig.clock.advance(300)
    rig.step()
    assert call.state == c.TO_PICKUP and not call.cancelling and rig.station.calls.banners == []
    rig.feed(state_message(rig, trip_doc("Closed", call.order_id)))
    assert call.state == c.CLOSED and rig.link.cancels() == []


def cancelled_doc(order_id):
    return {**idle_doc(), "orderId": order_id, "errors": [{
        "errorType": "DEPARTURE_CANCELLED", "errorLevel": "WARNING",
        "errorReferences": [{"referenceKey": "orderId", "referenceValue": order_id}]}]}


def test_a_departure_cancelled_during_an_outage_retries_with_a_new_id_then_resends_that_id(rig):
    free_agv(rig)
    call = press(rig)
    order_id = call.order_id
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", order_id)))
    rig.clock.advance(30)
    rig.feed(state_message(rig, cancelled_doc(order_id)))
    assert call.state == c.QUEUED and call.requeues == 1
    sent = rig.link.orders()
    assert len(sent) == 2 and sent[1]["orderId"] != order_id and rig.station.calls.banners == []
    retry = sent[1]["orderId"]
    rig.clock.advance(contract.RESEND_S)
    rig.feed(state_message(rig, idle_doc()))  # the retry was not seen: same id, newer header
    sent = rig.link.orders()
    assert len(sent) == 3 and sent[2]["orderId"] == retry
    assert sent[2]["seenStateHeaderId"] == rig.station.views["agv1"].last_header_id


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
    assert "Trip MRU3 terhenti di MW-3" in rig.station.calls.banners[0]["text"]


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


def test_repeating_online_does_not_keep_a_silent_agv_free(rig):
    free_agv(rig)
    for header in range(100, 104):
        rig.clock.advance(1.1)
        rig.feed(connection_message("ONLINE", header=header))
    assert rig.snapshot()["agvs"][0]["link"] == "stale"
    assert press(rig) is not None and rig.link.orders() == []


def test_the_order_names_a_state_received_since_a_quick_broker_reconnect(rig):
    free_agv(rig)
    old = rig.station.views["agv1"].last_header_id
    rig.link.is_connected = False
    rig.feed(("mqtt_disconnected", "gone"))
    rig.link.is_connected = True
    rig.feed(connect(rig))
    assert rig.station.views["agv1"].state_since_link is False
    press(rig)
    assert rig.link.orders() == []
    rig.feed(state_message(rig, idle_doc()))
    new = rig.station.views["agv1"].last_header_id
    assert new != old and rig.link.orders()[0]["seenStateHeaderId"] == new


def test_the_order_names_a_state_received_since_a_quick_agv_reconnect(rig):
    free_agv(rig)
    rig.feed(connection_message("CONNECTION_BROKEN", header=50), connection_message("ONLINE", header=51))
    press(rig)
    assert rig.link.orders() == []
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.orders()[0]["seenStateHeaderId"] == rig.station.views["agv1"].last_header_id


def test_a_missing_loads_is_not_an_error(rig):
    doc = idle_doc()
    doc.pop("loads", None)
    rig.feed(connect(rig), state_message(rig, doc))
    agv = rig.snapshot()["agvs"][0]
    assert agv["free"] and agv["trolley"] == "unknown" and agv["link"] == "fresh"
    assert not events(rig, "message_dropped") and press(rig) is not None and len(rig.link.orders()) == 1


def test_through_a_real_private_broker_an_outage_press_goes_once_the_agv_is_back(tmp_path):
    from helpers import wait_until
    from test_end_to_end import TIMEOUT, World

    world = World(tmp_path)
    try:
        world.agv.pause_publishing()
        wait_until(lambda: world.station.snapshot["agvs"][0]["link"] == "stale", TIMEOUT, what="stale")
        world.press("MRU3", "C")
        wait_until(lambda: world.station.calls.open_for("MRU3") is not None, TIMEOUT, what="the call")
        time.sleep(contract.RESEND_S + 0.5)
        assert world.agv.received_orders() == []
        world.agv.pause_publishing(False)
        world.agv.publish_state()
        wait_until(lambda: world.agv.order_id.startswith("MRU3-"), TIMEOUT, what="the order taken")
        assert len({o["orderId"] for o in world.agv.received_orders()}) == 1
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
