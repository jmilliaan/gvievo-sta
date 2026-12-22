"""Hardening plan PL4 (H5): a full or damaged disk, or a log file that a power cut left with NUL bytes, never stops
station-core, and is shown on the screen."""
import csv
import errno
import json
import os
from datetime import date

import pytest

import app
from helpers import load, raw_config
from replay_state_log import replay
from station import applog, core, persist
from station.applog import AppLog
from station_helpers import connect, idle_doc, state_message
from station_rig import Rig, press_event
from test_records import make

needs_dev_full = pytest.mark.skipif(not os.path.exists("/dev/full"), reason="Linux only")
ALERT = "log tidak tersimpan"


def state_path(tmp_path):
    return tmp_path / "logs" / f"state-{date.today():%Y-%m-%d}.jsonl"


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def moved(node):
    return dict(idle_doc(), lastNodeId=node)


# -- a disk that takes no more -------------------------------------------------------------------------------------
@needs_dev_full
def test_a_full_disk_for_the_state_log_does_not_stop_the_core(tmp_path):
    (tmp_path / "logs").mkdir()
    state_path(tmp_path).symlink_to("/dev/full")  # every write fails with ENOSPC, as on a full disk
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    rig.feed(connect(rig), state_message(rig, idle_doc()))
    assert ALERT in rig.alerts()
    rig.feed(press_event("MRU1", "A"))
    for _ in range(3):  # calls go on, and the state is still used
        rig.clock.advance(1)
        rig.feed(state_message(rig, idle_doc()))
    assert [call.machine for call in rig.station.calls.open_calls()] == ["MRU1"]
    assert rig.snapshot()["agvs"][0]["link"] == "fresh"
    assert sum(e["event"] == "save_failed" for e in rig.log_events()) == 1  # not once a second

    state_path(tmp_path).unlink()  # room again
    rig.clock.advance(applog.RETRY_S)
    rig.feed(state_message(rig, moved("ATT")))
    assert ALERT not in rig.alerts()
    assert [doc["lastNodeId"] for doc in lines(state_path(tmp_path))] == ["ATT"]
    assert sum(e["event"] == "state_log_resumed" for e in rig.log_events()) == 1
    rig.close()


@needs_dev_full
def test_a_full_disk_for_the_event_log_is_shown_and_ends(tmp_path, capfd):
    rig = Rig(tmp_path)
    handler = rig.station.log._handler
    good, handler.stream = handler.stream, open("/dev/full", "a", encoding="utf-8")
    for rise in range(1, 4):
        rig.feed(press_event("MRU1", "A", rise=rise))
    rig.step()
    assert ALERT in rig.alerts() and len(rig.station.calls.open_calls()) == 1
    assert capfd.readouterr().err.count("station.log") == 1  # one line in the journal, not a traceback per event
    handler.stream = good
    rig.feed(press_event("MRU2", "A"))
    rig.step()
    assert ALERT not in rig.alerts()
    rig.close()


@needs_dev_full
def test_the_stop_finishes_on_a_full_disk(tmp_path):
    rig = Rig(tmp_path, mqtt=True)
    rig.station.log._handler.stream = open("/dev/full", "a", encoding="utf-8")
    rig.station.log._state_file = open("/dev/full", "a", encoding="utf-8")
    rig.station.log._state_file.write("x")
    rig.station.stop("test")  # app.py still has to stop the PC diagnostics and drop the lock after this


def test_the_station_starts_when_nothing_can_be_saved(tmp_path, monkeypatch):
    def full(path, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(persist, "save_json", full)
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    rig.feed(connect(rig), state_message(rig, idle_doc()), press_event("MRU1", "A"))
    assert "tidak tersimpan" in rig.alerts() and rig.link.orders() == []
    rig.close()


@pytest.mark.parametrize("where", ["lock", "station"])
def test_a_read_only_disk_at_start_is_one_clear_line(tmp_path, monkeypatch, where):
    def read_only(*args, **kwargs):
        raise OSError(errno.EROFS, "Read-only file system", "state/x")

    monkeypatch.setattr(core, "acquire_lock" if where == "lock" else "Station", read_only)
    with pytest.raises(SystemExit) as stopped:
        app._start_station(load(tmp_path, raw_config(tmp_path)))
    assert "disk" in str(stopped.value) and "state/x" in str(stopped.value)


# -- what a power cut leaves at the end of a file --------------------------------------------------------------------
@pytest.mark.parametrize("before, after", [
    (b"", b""), (b"a\n", b"a\n"), (b"a\n\0\0\0", b"a\n"), (b"a\nhal\0\0", b"a\nhal\n"), (b"a\nhal", b"a\nhal\n"),
    (b"\0" * 10000, b""), (b"a\n" + b"\0" * 10000, b"a\n"), (b"\0\0a\n", b"\0\0a\n"),
])
def test_repair_tail(tmp_path, before, after):
    path = tmp_path / "x"
    path.write_bytes(before)
    os.utime(path, (1000, 1000))
    persist.repair_tail(path)
    assert path.read_bytes() == after
    assert path.stat().st_mtime == 1000  # the midnight rotation goes by it


def test_repair_tail_of_no_file_makes_none(tmp_path):
    persist.repair_tail(tmp_path / "x")
    assert not (tmp_path / "x").exists()


def test_both_logs_are_whole_lines_after_a_power_cut(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "station.log").write_bytes(b'{"event": "old"}\n' + b"\0" * 300)
    state_path(tmp_path).write_bytes(b'{"old": 1}\n' + b"\0" * 300)
    log = AppLog(tmp_path / "logs")
    log.event("new")
    log.state(idle_doc(), 1000.0)
    log.close()
    assert [e["event"] for e in lines(tmp_path / "logs" / "station.log")] == ["old", "new"]
    assert len(lines(state_path(tmp_path))) == 2


def test_yesterdays_log_is_still_rotated_after_the_repair(tmp_path):
    (tmp_path / "logs").mkdir()
    path = tmp_path / "logs" / "station.log"
    path.write_bytes(b'{"event": "old"}\n\0\0\0')
    yesterday = path.stat().st_mtime - 86400
    os.utime(path, (yesterday, yesterday))
    log = AppLog(tmp_path / "logs")
    log.event("new")
    log.close()
    assert [e["event"] for e in lines(path)] == ["new"]
    assert [lines(p)[0]["event"] for p in path.parent.glob("station.log.*")] == ["old"]


def test_a_calls_row_after_a_power_cut_can_be_read(tmp_path):
    rig = make(tmp_path)
    path = tmp_path / "logs" / f"calls-{rig.station.records.local_now():%Y-%m}.csv"
    for machine in ("MRU3", "MRU4"):
        rig.feed(press_event(machine, "C"))
        rig.station._cancel_command(rig.station.calls.open_for(machine).seq)
        rig.step()
        if machine == "MRU3":
            with open(path, "ab") as file:
                file.write(b"\0" * 315)
    rig.close()
    with open(path, encoding="utf-8-sig", newline="") as file:
        assert [row["machine"] for row in csv.DictReader(file)] == ["MRU3", "MRU4"]


def test_the_replay_tool_skips_what_a_power_cut_spoilt(tmp_path):
    good = json.dumps(idle_doc()).encode()
    path = tmp_path / "state.jsonl"
    path.write_bytes(good + b"\n" + b"\0" * 50 + good + b"\n" + good[:40] + b"\n" + b"\0" * 9)
    assert replay(path, "MRU1-20261222T080000") == replay_of(tmp_path, good)


def replay_of(tmp_path, good):
    path = tmp_path / "clean.jsonl"
    path.write_bytes(good + b"\n" + good + b"\n")
    return replay(path, "MRU1-20261222T080000")
