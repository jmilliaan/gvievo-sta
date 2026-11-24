"""S5: section 9. A restarted station reloads its list, waits for a fresh state, and runs the same table."""
import pytest

from station import calls as c
from station import contract
from station_helpers import connect, free_agv, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event

O = "MRU3-20261105T081530"


def first_run(tmp_path, stage="TO_PICKUP"):
    """A station that reached `stage` for MRU3, then stopped. Returns the order id."""
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    free_agv(rig)
    rig.feed(press_event("MRU3", "C"))
    call = rig.station.calls.open_for("MRU3")
    order_id = call.order_id
    if stage:
        rig.feed(state_message(rig, trip_doc(stage, order_id)))
    rig.close()
    return order_id


def second_run(tmp_path):
    return Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True)


@pytest.fixture
def after(tmp_path):
    rigs = []

    def make():
        rig = second_run(tmp_path)
        rigs.append(rig)
        return rig

    yield make
    for rig in rigs:
        rig.close()


def test_station_restart_mid_trip_continues(tmp_path, after):
    order_id = first_run(tmp_path, "TO_MACHINE")
    rig = after()
    call = rig.station.calls.open_for("MRU3")
    assert call.state == c.TO_MACHINE and call.shown
    assert rig.snapshot()["agvs"][0]["confirmed"] is False
    rig.feed(connect(rig), state_message(rig, trip_doc("AT_ATTACH", order_id)))
    assert call.state == c.AT_ATTACH and rig.snapshot()["agvs"][0]["confirmed"] is True
    assert rig.link.published == []


def test_restart_finds_call_closed(tmp_path, after):
    order_id = first_run(tmp_path, "RETURNING")
    rig = after()
    rig.feed(connect(rig), state_message(rig, trip_doc("Closed", order_id)))
    assert rig.station.calls.open_calls() == [] and rig.station.calls.recent[-1].state == c.CLOSED


def test_restart_finds_call_aborted(tmp_path, after):
    order_id = first_run(tmp_path, "AT_RELEASE")
    rig = after()
    rig.feed(connect(rig), state_message(rig, trip_doc("Aborted", order_id)))
    assert rig.station.calls.recent[-1].state == c.ABORTED and rig.station.calls.banners


def test_agv_lost_the_order_during_the_restart_aborts(tmp_path, after):
    first_run(tmp_path, "AT_RELEASE")
    rig = after()
    rig.feed(connect(rig), state_message(rig, idle_doc()))
    assert rig.station.calls.recent[-1].state == c.ABORTED


def test_restart_keeps_a_queued_order_and_resends_it_only_after_a_fresh_state(tmp_path, after):
    # Contract section 9: the list is reloaded and the queue waits (owner, 2026-11-11: nothing is dropped).
    order_id = first_run(tmp_path, None)
    rig = after()
    rig.step()
    call = rig.station.calls.open_for("MRU3")
    assert call.state == c.QUEUED and call.order_id == order_id and not call.cancelling
    assert rig.link.orders() == []
    rig.feed(connect(rig), state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"] == order_id
    assert sent[0]["seenStateHeaderId"] == rig.station.views["agv1"].last_header_id


def test_nothing_sent_until_a_fresh_state(tmp_path, after):
    first_run(tmp_path, None)
    rig = after()
    rig.feed(connect(rig))
    rig.clock.advance(5)
    rig.step()
    assert rig.link.published == []


def test_restart_while_cancelling_watches_again(tmp_path, after):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    free_agv(rig)
    rig.feed(press_event("MRU3", "C"))
    call = rig.station.calls.open_for("MRU3")
    rig.station._on_command("cancel", call.seq)
    rig.close()

    rig = after()
    call = rig.station.calls.open_for("MRU3")
    assert call.cancelling
    rig.feed(connect(rig), state_message(rig, idle_doc()))
    rig.clock.advance(6.0)
    rig.feed(state_message(rig, idle_doc()))
    assert call.cancelling  # a new 6 s watch: t0 restarted at the first state
    rig.clock.advance(0.1)
    rig.feed(state_message(rig, idle_doc()))
    assert call.state == c.CANCELLED


def test_restart_finds_cancel_finished(tmp_path, after):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    free_agv(rig)
    rig.feed(press_event("MRU3", "C"))
    call = rig.station.calls.open_for("MRU3")
    order_id = call.order_id
    rig.station._on_command("cancel", call.seq)
    rig.close()

    rig = after()
    rig.feed(connect(rig), state_message(rig, trip_doc("Cancelled", order_id)))
    assert rig.station.calls.recent[-1].state == c.CANCELLED and rig.station.calls.banners == []


def test_adopts_unknown_active_order_type_unknown(tmp_path, after):
    rig = after()
    rig.feed(connect(rig), state_message(rig, trip_doc("AT_ATTACH", O)))
    call = rig.station.calls.open_for("MRU3")
    assert call.adopted and call.machine == "MRU3" and call.type is None and call.shown
    assert call.state == c.AT_ATTACH and rig.link.published == []
    assert rig.snapshot()["current"]["type"] is None


def test_adopts_unparseable_order_id(tmp_path, after):
    rig = after()
    rig.feed(connect(rig), state_message(rig, trip_doc("AT_ATTACH", "hand-made-order")))
    call = rig.station.calls.open_calls()[0]
    assert call.adopted and call.machine is None and call.type is None
    rig.step()
    assert rig.snapshot()["current"]["order_id"] == "hand-made-order"
    assert rig.snapshot()["machines"]["MRU3"]["led_intent"] == "off"
    rig.save = rig.station.save()
    # Saved and loaded again, as any call.
    rig.close()
    again = after()
    assert again.station.calls.open_calls()[0].machine is None


def test_adopted_with_another_open_call_warns(tmp_path, after):
    rig = after()
    rig.feed(connect(rig), state_message(rig, dict(idle_doc(), operatingMode="MANUAL")))
    rig.feed(press_event("MRU3", "A"))
    existing = rig.station.calls.open_for("MRU3")
    rig.feed(state_message(rig, trip_doc("AT_ATTACH", O)))
    assert len(rig.station.calls.open_calls()) == 2 and existing in rig.station.calls.open_calls()
    assert "Perlu dicek operator" in rig.alerts()
    rig.clock.advance(5)
    rig.feed(state_message(rig, trip_doc("AT_ATTACH", O)))
    assert rig.link.published == []  # free checks 4 and 6 hold the waiting call back
    rig.feed(state_message(rig, trip_doc("Closed", O)))
    assert "Perlu dicek operator" not in rig.alerts()


def test_finished_old_order_is_not_adopted(tmp_path, after):
    rig = after()
    rig.feed(connect(rig), state_message(rig, trip_doc("Closed", O)))
    assert rig.station.calls.open_calls() == []


def test_button_held_over_restart_makes_no_call(tmp_path, after):
    from helpers import load, raw_config  # noqa: F401
    from station.presses import PressDetector

    rig = after()
    ip = rig.config["modules"][0]["ip"]
    hook = rig.station._hooks[ip]
    assert isinstance(hook.detector, PressDetector)
    held = [False] * 16
    held[0] = True
    for t in (0.0, 0.1, 0.2, 0.3):
        hook.on_sample(held, [False] * 8, t)
    rig.step()
    assert rig.station.calls.open_calls() == []


def test_restart_after_cancelled_warning_waits_again_and_retries_with_a_new_id(tmp_path, after):
    order_id = first_run(tmp_path, "TO_PICKUP")
    rig = after()
    call = rig.station.calls.open_for("MRU3")
    rig.feed(connect(rig), state_message(rig, trip_doc("Requeued", order_id)))
    assert rig.station.calls.open_for("MRU3") is call and call.requeues == 1
    assert rig.station.calls.banners == []
    rig.clock.advance(contract.RESEND_S)
    rig.feed(state_message(rig, idle_doc()))
    sent = rig.link.orders()
    assert len(sent) == 1 and sent[0]["orderId"] != order_id and call.order_id == sent[0]["orderId"]


def test_adopted_call_row_4_does_not_send(tmp_path, after):
    rig = after()
    rig.feed(connect(rig), state_message(rig, trip_doc("TO_PICKUP", O)))
    call = rig.station.calls.open_for("MRU3")
    assert call.adopted
    rig.clock.advance(1)
    rig.feed(state_message(rig, trip_doc("Requeued", O)))
    assert call.state == c.ABORTED and rig.station.calls.banners
    rig.clock.advance(10)
    rig.feed(state_message(rig, idle_doc()))
    assert rig.link.published == []


def test_the_agv_restarts_with_the_station_running(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    free_agv(rig)
    rig.feed(press_event("MRU3", "C"))
    call = rig.station.calls.open_for("MRU3")
    rig.feed(state_message(rig, trip_doc("TO_MACHINE", call.order_id)))
    startup = dict(idle_doc(), operatingMode="STARTUP")
    rig.feed(state_message(rig, startup))
    assert call.state == c.TO_MACHINE
    rig.feed(state_message(rig, idle_doc()))
    assert call.state == c.ABORTED
    rig.close()
