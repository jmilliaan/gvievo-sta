"""The CSV records for the industrial engineer and AGV maintenance (station/records.py)."""
import csv
import queue
from datetime import datetime, timedelta

import pytest

from station.records import CALL_COLUMNS
from station import records
from station_helpers import connect, free_agv, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event

START = datetime(2026, 12, 10, 8, 0, 0)


def make(tmp_path, **more):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, **more)
    t0 = rig.clock.now
    rig.station.local_now = lambda: START + timedelta(seconds=rig.clock.now - t0)
    rig.station.wall = lambda: rig.station.local_now().isoformat(timespec="seconds")
    return rig


@pytest.fixture
def rig(tmp_path):
    instance = make(tmp_path)
    yield instance
    assert not instance.station.records.off
    instance.close()


def rows(rig, name):
    path = rig.tmp_path / "logs" / f"{name}-2026-12.csv"
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def pressed(rig):
    free_agv(rig)
    rig.feed(press_event("MRU3", "C"))
    return rig.station.calls.calls[0]


def stage(rig, call, name, after=10):
    rig.clock.advance(after)
    rig.feed(state_message(rig, trip_doc(name, call.order_id)))


def error(kind, text="", level="CRITICAL", **references):
    return {"errorType": kind, "errorLevel": level, "errorDescription": text,
            "errorReferences": [{"referenceKey": k, "referenceValue": v} for k, v in references.items()]}


def test_a_closed_call_is_one_row_with_its_times(rig):
    call = pressed(rig)
    for name in ("TO_PICKUP", "AT_PICKUP", "TO_MACHINE", "AT_RELEASE", "TURNING", "AT_ATTACH", "RETURNING", "Closed"):
        stage(rig, call, name)
    (row,) = rows(rig, "calls")
    assert (row["machine"], row["type"], row["agv"], row["result"]) == ("MRU3", "C", "agv1", "CLOSED")
    assert row["pressed_at"] == "2026-12-10T08:00:00" and row["ended_at"] == "2026-12-10T08:01:20"
    assert row["accepted_at"] == "2026-12-10T08:00:10" and row["machine_at"] == "2026-12-10T08:00:40"
    assert row["total_s"] == "80" and row["queued_s"] == "10" and row["at_pickup_s"] == "10"
    assert row["away_s"] == ""  # it never was


def test_an_aborted_call_says_why(rig):
    call = pressed(rig)
    stage(rig, call, "TO_MACHINE")
    doc = idle_doc()
    doc.update(orderId=call.order_id, lastNodeSequenceId=2,
               errors=[error("TRIP_ABORTED", "wrong fork at J-S", orderId=call.order_id)])
    rig.feed(state_message(rig, doc))
    (row,) = rows(rig, "calls")
    assert (row["result"], row["reason"]) == ("ABORTED", "wrong fork at J-S")


def test_a_cancelled_call_is_a_row(rig):
    rig.feed(press_event("MRU3", "C"))
    rig.station.put(("command", "cancel", 1, queue.Queue()))
    rig.step()
    assert [r["result"] for r in rows(rig, "calls")] == ["CANCELLED"]


def test_a_call_says_if_it_came_from_the_panel_also_in_a_file_begun_before_that_column(rig):
    path = rig.tmp_path / "logs" / "calls-2026-12.csv"
    old = "\ufeff" + ",".join(CALL_COLUMNS[:-1]) + "\r\n" + "7,MRU1" + "," * (len(CALL_COLUMNS) - 3) + "\r\n"
    path.write_bytes(old.encode("utf-8"))
    rig.station.put(("command", "add", ("MRU3", "C"), queue.Queue()))
    rig.step()
    rig.station.put(("command", "cancel", 1, queue.Queue()))
    rig.step()
    before, new = rows(rig, "calls")
    assert (before["seq"], before["machine"], before["source"]) == ("7", "MRU1", None)
    assert (new["machine"], new["source"]) == ("MRU3", "panel")


def test_a_call_keeps_its_times_through_a_restart(tmp_path):
    rig = make(tmp_path)
    call = pressed(rig)
    stage(rig, call, "AT_PICKUP")
    rig.station.stop(led_wait_s=0)
    again = make(tmp_path, keep_state=True)
    again.clock.advance(60)
    again.feed(connect(again), state_message(again, trip_doc("TO_MACHINE", call.order_id)))
    again.clock.advance(10)
    again.feed(state_message(again, trip_doc("Closed", call.order_id)))
    (row,) = rows(again, "calls")
    assert row["pickup_at"] == "2026-12-10T08:00:10" and row["queued_s"] == "10" and row["at_pickup_s"] == "50"
    assert row["to_machine_s"] == "10" and row["total_s"] == "70"
    again.close()


def test_a_fault_is_one_row_when_it_clears(rig):
    doc = idle_doc()
    doc["lastNodeId"] = "J-S"
    doc["errors"] = [error("AGV_FAULT", code="AUTHORITY_LOST"), error("NOT_READY", reason="NOT_AUTO"),
                     error("AGV_HOLD", holdCause="traffic", code="ZONE_WAIT")]
    rig.feed(connect(rig), state_message(rig, doc))
    assert rows(rig, "faults") == [] and [e["type"] for e in rig.log_events() if e["event"] == "fault"] == ["AGV_FAULT"]
    rig.clock.advance(90)
    rig.feed(state_message(rig, idle_doc()))
    (row,) = rows(rig, "faults")
    assert (row["type"], row["code"], row["last_node"], row["shown_s"]) == ("AGV_FAULT", "AUTHORITY_LOST", "J-S", "90")


def test_an_agvs_hour_is_split(rig):
    free_agv(rig)
    for _ in range(30):
        rig.clock.advance(1)
        rig.feed(state_message(rig, idle_doc()))
    driving = dict(idle_doc(), driving=True)
    for _ in range(20):
        rig.feed(state_message(rig, driving))
        rig.clock.advance(1)
        rig.step()
    rig.clock.advance(3600)
    rig.step()
    row = rows(rig, "agv-time")[0]
    assert row["hour"] == "2026-12-10 08:00" and row["agv"] == "agv1"
    assert row["idle_ready_s"] == "30" and row["driving_s"] == "20" and row["recorded_s"] == "50"


@pytest.mark.parametrize("fresh, change, name", [
    (False, {}, "offline"), (True, {"operatingMode": "STARTUP"}, "startup"), (True, {"operatingMode": "MANUAL"}, "manual"),
    (True, {"operatingMode": "MANUAL", "errors": [error("AGV_FAULT")]}, "fault"),
    (True, {"errors": [error("AGV_HOLD", holdCause="traffic")]}, "hold_traffic"),
    (True, {"errors": [error("AGV_HOLD", holdCause="field")]}, "hold_other"),
    (True, {"nodeStates": [{}], "actionStates": [{"actionStatus": "RUNNING"}]}, "wait_operator"),
    (True, {"nodeStates": [{}]}, "order_other"), (True, {"errors": [error("NOT_READY")]}, "idle_not_ready"),
    (True, {"errors": [error("TRIP_ABORTED")]}, "idle_ready"),
])
def test_activity(fresh, change, name):
    assert records.activity(dict(idle_doc(), errors=[]) | change, fresh) == name


def test_a_failure_never_reaches_the_station(tmp_path, monkeypatch):
    rig = make(tmp_path)
    monkeypatch.setattr(records, "faults_in", lambda doc: 1 / 0)
    call = pressed(rig)
    rig.step()
    assert call.order_id and len(rig.link.orders()) == 1
    assert [e["event"] for e in rig.log_events()].count("records_failed") == 1
    rig.close()


def test_a_full_disk_or_a_bad_file_is_only_logged(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "records.json").write_text("[1]", encoding="utf-8")
    rig = make(tmp_path)
    (tmp_path / "logs" / "calls-2026-12.csv").mkdir()  # cannot be opened as a file
    rig.feed(press_event("MRU3", "C"))
    rig.station.put(("command", "cancel", 1, queue.Queue()))
    rig.step()
    failed = [e for e in rig.log_events() if e["event"] in ("load_bad", "save_failed")]
    assert [e["event"] for e in failed] == ["load_bad", "save_failed"] and failed[1]["row"]["machine"] == "MRU3"
    assert not rig.station.records.off
    rig.close()
