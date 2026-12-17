"""Jeda order (owner, 2026-12-17): while paused no new trip is formed, for any AGV. All that is under way carries on."""
import pytest

from station import calls as c
from station import contract
from station_helpers import connect, free_agv, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True)
    yield instance
    instance.close()


def press(rig, machine):
    rig.feed(press_event(machine, "C"))
    return rig.station.calls.open_for(machine)


def command(rig, kind, number=None):
    result = rig.station._on_command(kind, number)
    rig.step()
    return result


def test_a_press_while_paused_queues_and_goes_after_the_resume(rig):
    free_agv(rig)
    assert command(rig, "pause") == (200, {"ok": True, "paused": True})
    call = press(rig, "MRU2")
    rig.clock.advance(5)
    rig.feed(state_message(rig, idle_doc()))
    assert call.state == c.QUEUED and call.order_id is None and rig.link.orders() == []
    assert rig.snapshot()["paused"] is True
    assert command(rig, "resume") == (200, {"ok": True, "paused": False})
    assert [o["orderId"] for o in rig.link.orders()] == [call.order_id] and rig.snapshot()["paused"] is False


def test_kirim_sekarang_does_not_go_past_a_pause(rig):
    rig.cc.pair_wait_s = 300
    free_agv(rig)
    call = press(rig, "MRU2")
    command(rig, "pause")
    assert command(rig, "go", call.seq)[0] == 200 and rig.link.orders() == []
    command(rig, "resume")
    assert len(rig.link.orders()) == 1


def test_calls_that_waited_out_the_pause_still_pair(rig):
    rig.cc.pair_wait_s = 300
    free_agv(rig)
    command(rig, "pause")
    press(rig, "MRU3")
    press(rig, "MRU1")
    assert rig.link.orders() == []
    command(rig, "resume")
    assert [o["orderId"][:10] for o in rig.link.orders()] == ["MRU1+MRU3-"]


def test_an_order_already_sent_is_sent_again_until_the_agv_has_it(rig):
    free_agv(rig)
    call = press(rig, "MRU2")
    assert len(rig.link.orders()) == 1
    command(rig, "pause")
    rig.clock.advance(contract.RESEND_S)
    rig.feed(state_message(rig, idle_doc()))
    assert [o["orderId"] for o in rig.link.orders()] == [call.order_id] * 2


def test_a_trip_under_way_goes_on_and_nothing_is_sent_to_the_agv(rig):
    free_agv(rig)
    call = press(rig, "MRU2")
    rig.feed(state_message(rig, trip_doc("TO_PICKUP", call.order_id)))
    assert call.state != c.QUEUED
    before = len(rig.link.orders()), len(rig.link.cancels())
    command(rig, "pause")
    rig.clock.advance(1)
    rig.feed(state_message(rig, trip_doc("Closed", call.order_id)))
    assert call.state == c.CLOSED and (len(rig.link.orders()), len(rig.link.cancels())) == before


def test_a_pause_survives_a_restart(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    command(rig, "pause")
    press(rig, "MRU2")
    rig.close()
    again = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True)
    try:
        again.feed(connect(again), state_message(again, idle_doc()))
        assert again.station.calls.paused and again.link.orders() == []
        command(again, "resume")
        assert len(again.link.orders()) == 1
    finally:
        again.close()


def test_a_list_saved_before_the_button_existed_is_not_paused():
    doc = c.CallList().to_dict()
    del doc["paused"]
    assert c.CallList.from_dict(doc).paused is False
