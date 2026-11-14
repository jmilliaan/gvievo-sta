import subprocess
import sys

import pytest

from helpers import ROOT
from station import calls as c
from station.calls import Call, CallList
from station.presses import Press

WALL = "2026-11-06T08:00:00"


def press(machine, kind="A", t=0.0):
    return Press(machine=machine, type=kind, channel=0, t_first=t, on_time=0.1, rise=1)


def test_press_makes_one_queued_call():
    calls = CallList()
    call, ignored = calls.add_press("MRU1", "C", WALL)
    assert ignored is None
    assert (call.seq, call.machine, call.type, call.state) == (1, "MRU1", "C", c.QUEUED)
    assert call.order_id is None and not call.shown and not call.cancelling and call.requeues == 0
    assert calls.open_calls() == [call]


def test_second_press_is_ignored_until_closed():
    calls = CallList()
    first, _ = calls.add_press("MRU1", "A", WALL)
    again, ignored = calls.add_press("MRU1", "B", WALL)
    assert again is None and ignored is first and first.type == "A"
    assert len(calls.open_calls()) == 1
    assert first.ignored == 1


def test_queue_is_first_come_first_served():
    calls = CallList()
    a, _ = calls.add_press("MRU3", "A", WALL)
    b, _ = calls.add_press("MRU1", "A", WALL)
    d, _ = calls.add_press("MRU2", "A", WALL)
    assert calls.head() is a
    calls.finish(a, c.CANCELLED)
    assert calls.head() is b
    calls.finish(b, c.CANCELLED)
    assert calls.head() is d


def test_same_tick_order_is_stable():
    batch = [press("MRU4", t=1.0), press("MRU2", t=1.0), press("MRU3", t=0.5)]
    assert [p.machine for p in c.order_batch(batch)] == ["MRU3", "MRU2", "MRU4"]
    assert [p.machine for p in c.order_batch(list(reversed(batch)))] == ["MRU3", "MRU2", "MRU4"]


def test_cancel_unsent_deletes():
    calls = CallList()
    call, _ = calls.add_press("MRU1", "A", WALL)
    assert calls.request_cancel(call.seq) == "cancelled"
    assert calls.open_calls() == [] and calls.recent[-1].state == c.CANCELLED


def test_cancel_sent_marks_cancelling():
    calls = CallList()
    call, _ = calls.add_press("MRU1", "A", WALL)
    call.order_id = "MRU1-20261106T080000"
    assert calls.request_cancel(call.seq) == "cancelling"
    assert call.cancelling and call in calls.open_calls()
    with pytest.raises(c.CannotCancel):
        calls.request_cancel(call.seq)


def test_cancel_past_queued_is_refused():
    calls = CallList()
    call, _ = calls.add_press("MRU1", "A", WALL)
    call.state = c.TO_PICKUP
    with pytest.raises(c.CannotCancel):
        calls.request_cancel(call.seq)
    assert calls.get(call.seq).state == c.TO_PICKUP


def test_cancel_unknown_seq():
    with pytest.raises(c.UnknownCall):
        CallList().request_cancel(99)


def test_press_ignored_while_cancelling():
    calls = CallList()
    call, _ = calls.add_press("MRU1", "A", WALL)
    call.order_id = "x"
    calls.request_cancel(call.seq)
    new, ignored = calls.add_press("MRU1", "A", WALL)
    assert new is None and ignored is call


def test_terminal_frees_the_button():
    calls = CallList()
    first, _ = calls.add_press("MRU1", "A", WALL)
    calls.finish(first, c.CLOSED)
    second, ignored = calls.add_press("MRU1", "B", WALL)
    assert second is not None and ignored is None and second.seq == 2


def test_recent_keeps_twenty():
    calls = CallList()
    for _ in range(30):
        call, _ = calls.add_press("MRU1", "A", WALL)
        calls.finish(call, c.CLOSED)
    assert len(calls.recent) == 20 and calls.recent[-1].seq == 30


def test_seq_is_never_reused():
    calls = CallList()
    call, _ = calls.add_press("MRU1", "A", WALL)
    calls.finish(call, c.CANCELLED)
    assert calls.add_press("MRU1", "A", WALL)[0].seq == 2


@pytest.mark.parametrize("start", c.OPEN_STATES)
@pytest.mark.parametrize("end", c.OPEN_STATES + (c.CLOSED, c.ABORTED))
def test_any_state_may_jump_to_any_row(start, end):
    calls = CallList()
    call, _ = calls.add_press("MRU1", "A", WALL)
    call.state = start
    calls.apply_state(call, end)
    if end in c.OPEN_STATES:
        assert call.state == end and call in calls.open_calls()
    else:
        assert calls.recent[-1].state == end and call not in calls.open_calls()


def test_held_through_the_trip_makes_no_new_call():
    # Only a Press makes a call, and a held button gives one Press. So a trip closing while
    # the button is held leaves the list empty until a new edge.
    calls = CallList()
    call, _ = calls.add_press("MRU1", "A", WALL)
    calls.finish(call, c.CLOSED)
    assert calls.open_calls() == []


def test_requeue_keeps_place_and_new_id():
    calls = CallList()
    a, _ = calls.add_press("MRU1", "A", WALL)
    calls.add_press("MRU2", "A", WALL)
    a.order_id, a.shown, a.state = "old", True, c.TO_PICKUP
    calls.requeue(a, "HOLDOFF")
    assert calls.head() is a and a.state == c.QUEUED and a.order_id is None and not a.shown
    assert a.requeues == 1 and a.send_stop is None


def test_requeue_stops_after_limit():
    calls = CallList()
    a, _ = calls.add_press("MRU1", "A", WALL)
    for n in range(c.contract.REQUEUE_LIMIT):
        a.order_id, a.shown = f"id{n}", True
        calls.requeue(a, "FIELD")
    assert a.send_stop is not None and a.requeues == c.contract.REQUEUE_LIMIT
    banner = calls.banners[-1]
    assert banner["kind"] == "send_stopped" and banner["seq"] == a.seq and "MRU1" in banner["text"]
    assert calls.head() is a  # later calls do not overtake it


def test_ack_clears_requeue_count_and_resumes():
    calls = CallList()
    a, _ = calls.add_press("MRU1", "A", WALL)
    for n in range(c.contract.REQUEUE_LIMIT):
        a.order_id = f"id{n}"
        calls.requeue(a, "FIELD")
    calls.ack_banner(calls.banners[-1]["id"])
    assert a.send_stop is None and a.requeues == 0 and calls.banners == []


def test_second_instance_refuses(tmp_path):
    """Two instances would make one press into two calls, so the second must not start."""
    code = f"""
import sys, time
sys.path.insert(0, {str(ROOT)!r})
from station.core import acquire_lock, AlreadyRunning
try:
    lock = acquire_lock({str(tmp_path)!r})
except AlreadyRunning:
    print("REFUSED", flush=True)
    sys.exit(3)
print("HOLDING", flush=True)
time.sleep(30)
"""
    first = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert first.stdout.readline().strip() == "HOLDING"
    try:
        second = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20)
        assert second.returncode == 3 and "REFUSED" in second.stdout
    finally:
        first.kill()
        first.wait()
    # The system frees the lock when the process is killed.
    third = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert third.stdout.readline().strip() == "HOLDING"
    third.kill()
    third.wait()


def test_call_is_a_plain_saved_record():
    call = Call(seq=4, machine="MRU2", type="F", pressed_at=WALL)
    assert Call.from_dict(call.to_dict()) == call
