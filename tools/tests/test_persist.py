import json
import os

import pytest

from helpers import clone
from station import persist
from station.calls import CallList, QUEUED, TO_MACHINE
from station_rig import Rig, press_event

WALL = "2026-11-06T08:00:00"


def sample_list():
    calls = CallList()
    a, _ = calls.add_press("MRU1", "A", WALL)
    a.order_id, a.shown, a.state, a.agv = "MRU1-20261106T080000", True, TO_MACHINE, "agv1"
    b, _ = calls.add_press("MRU2", "F", WALL)
    b.requeues, b.send_stop = 2, "refused"
    calls.add_banner("aborted", 7, "MRU9 trip aborted", WALL)
    return calls


def test_save_then_load_is_identical(tmp_path):
    path = tmp_path / "calls.json"
    calls = sample_list()
    persist.save_json(path, calls.to_dict())
    data, problem = persist.load_json(path, CallList.from_dict)
    assert problem is None
    assert data.to_dict() == calls.to_dict()


def test_crash_before_replace_keeps_old_file(tmp_path, monkeypatch):
    path = tmp_path / "calls.json"
    persist.save_json(path, {"schema": 1, "keep": True})

    def boom(*args):
        raise RuntimeError("power lost before the replace")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(RuntimeError):
        persist.save_json(path, {"schema": 1, "keep": False})
    assert json.loads(path.read_text())["keep"] is True


def test_leftover_tmp_is_removed(tmp_path):
    path = tmp_path / "calls.json"
    persist.save_json(path, CallList().to_dict())
    leftover = tmp_path / "calls.json.tmp"
    leftover.write_text("half written")
    persist.load_json(path, CallList.from_dict)
    assert not leftover.exists()


def test_missing_file_is_a_normal_first_run(tmp_path):
    assert persist.load_json(tmp_path / "calls.json", CallList.from_dict) == (None, None)


def test_bad_json_is_kept_aside_and_banner_raised(tmp_path):
    rig = Rig(tmp_path, keep_state=True, before=lambda: _write(tmp_path, "{not json"))
    assert rig.station.calls.open_calls() == []
    assert [b["kind"] for b in rig.station.calls.banners] == ["load_bad"]
    assert "tidak bisa dibaca" in rig.station.calls.banners[0]["text"]
    assert len(list((tmp_path / "state").glob("calls.bad-*.json"))) == 1
    rig.close()


def _write(tmp_path, text):
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "calls.json").write_text(text, encoding="utf-8")


def test_wrong_schema_is_kept_aside(tmp_path):
    path = tmp_path / "calls.json"
    doc = clone(sample_list().to_dict())
    doc["schema"] = 99
    path.write_text(json.dumps(doc))
    data, problem = persist.load_json(path, CallList.from_dict)
    assert data is None and "schema" in problem
    assert not path.exists() and len(list(tmp_path.glob("calls.bad-*.json"))) == 1


def test_call_failing_validation_is_kept_aside(tmp_path):
    path = tmp_path / "calls.json"
    doc = clone(sample_list().to_dict())
    doc["calls"][0]["state"] = "FLYING"
    path.write_text(json.dumps(doc))
    data, problem = persist.load_json(path, CallList.from_dict)
    assert data is None and problem


def test_permission_error_retries_then_banner(tmp_path, monkeypatch):
    real = os.replace
    attempts = {"n": 0}

    def locked(src, dst):
        attempts["n"] += os.path.basename(dst) == "calls.json"  # records.json is saved at a press too
        raise PermissionError("a virus scanner holds the file")

    rig = Rig(tmp_path)
    monkeypatch.setattr(persist, "RETRY_S", 0.0)
    monkeypatch.setattr(os, "replace", locked)
    rig.feed(press_event("MRU1", "A"))
    assert attempts["n"] == 5
    assert len(rig.station.calls.open_calls()) == 1  # a failed save never loses a press
    assert "daftar panggilan tidak tersimpan" in rig.alerts()
    monkeypatch.setattr(os, "replace", real)
    rig.clock.advance(11)
    rig.step()
    assert "daftar panggilan tidak tersimpan" not in rig.alerts()
    assert json.loads((tmp_path / "state" / "calls.json").read_text())["calls"][0]["machine"] == "MRU1"
    rig.close()


def test_a_press_is_saved_before_anything_else(tmp_path):
    rig = Rig(tmp_path)
    rig.feed(press_event("MRU2", "F"))
    saved = json.loads((tmp_path / "state" / "calls.json").read_text())
    assert saved["calls"][0]["machine"] == "MRU2" and saved["calls"][0]["state"] == QUEUED
    rig.close()


def test_saved_calls_survive_a_restart(tmp_path):
    rig = Rig(tmp_path)
    rig.feed(press_event("MRU2", "F"))
    rig.close()
    rig = Rig(tmp_path, keep_state=True)
    assert [(c.machine, c.type) for c in rig.station.calls.open_calls()] == [("MRU2", "F")]
    rig.close()


def test_no_monotonic_time_is_saved(tmp_path):
    rig = Rig(tmp_path)
    rig.clock.now = 987654.5
    rig.feed(press_event("MRU2", "F", t=987654.0))
    text = (tmp_path / "state" / "calls.json").read_text()
    assert "987654" not in text
    rig.close()


def test_abort_banner_survives_restart(tmp_path):
    rig = Rig(tmp_path)
    rig.station.calls.add_banner("aborted", 3, "MRU1 trip aborted at ATT", WALL)
    rig.station.save()
    rig.close()
    rig = Rig(tmp_path, keep_state=True)
    assert [b["kind"] for b in rig.station.calls.banners] == ["aborted"]
    rig.close()


def test_send_stop_and_requeues_survive_restart(tmp_path):
    rig = Rig(tmp_path)
    rig.feed(press_event("MRU1", "A"))
    call = rig.station.calls.open_calls()[0]
    call.requeues, call.send_stop = 3, "requeue limit"
    rig.station.save()
    rig.close()
    rig = Rig(tmp_path, keep_state=True)
    again = rig.station.calls.open_calls()[0]
    assert (again.requeues, again.send_stop) == (3, "requeue limit")
    rig.close()
