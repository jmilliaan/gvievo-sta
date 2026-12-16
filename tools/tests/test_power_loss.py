"""Hardening plan section 3a (PL1 = H9, PL2 = H4): what is sent to an AGV is on disk first, and lost traffic data
stops traffic until an operator has checked the floor."""
import json
import os

import pytest

from helpers import ROOT, load, raw_config
from station import check as station_check
from station import contract, persist
from station.core import SAVE_RETRY_S
from station_helpers import connect, connection_message
from station_rig import FakeLink, Rig
from test_traffic import HOME_BOUND, OTHER, answers, cluster, command, entry, feed, press, reasons
from test_two_agvs import split


def saved(tmp_path, name):
    return json.loads((tmp_path / "state" / name).read_text(encoding="utf-8"))


class DiskAtSend(FakeLink):
    """Notes what a power cut at this very send would leave on disk."""

    def __init__(self, tmp_path):
        super().__init__()
        self.tmp_path = tmp_path
        self.seen = []

    def publish(self, serial, topic, payload):
        state = {name: saved(self.tmp_path, name) if (self.tmp_path / "state" / name).exists() else None
                 for name in ("calls.json", "traffic.json")}
        self.seen.append((serial, topic, payload, state))
        return super().publish(serial, topic, payload)


def two_agvs(tmp_path, link=None, **options):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=split, link=link, **options)
    rig.feed(connect(rig), connection_message("ONLINE", serial="agv2"))
    feed(rig, "agv1")
    feed(rig, "agv2")
    return rig


@pytest.fixture
def rig(tmp_path):
    instance = two_agvs(tmp_path)
    yield instance
    instance.close()


def break_saving(monkeypatch, *names):
    """Saving these files fails. Returns how to repair the disk."""
    real = persist.save_json

    def failing(path, data):
        if os.path.basename(path) in names:
            raise OSError(28, "No space left on device")
        return real(path, data)

    monkeypatch.setattr(persist, "save_json", failing)
    return lambda: monkeypatch.setattr(persist, "save_json", real)


# -- PL1: on disk before it is sent -----------------------------------------------------------------------------------
def test_every_grant_is_on_disk_when_it_is_sent(tmp_path):
    link = DiskAtSend(tmp_path)
    rig = two_agvs(tmp_path, link)
    try:
        feed(rig, "agv2", entry(HOME_BOUND))
        feed(rig, "agv1", entry(OTHER))
        feed(rig, "agv2")  # released
        rig.clock.advance(contract.TIE_S)
        feed(rig, "agv1", entry(OTHER))
    finally:
        rig.close()
    grants = [(serial, r["requestId"], disk["traffic.json"]) for serial, topic, p, disk in link.seen
              if topic == "responses" for r in p["responses"] if r["grantType"] == "GRANTED"]
    assert [(serial, request) for serial, request, _disk in grants] == [("agv2", HOME_BOUND), ("agv1", OTHER)]
    for serial, request, disk in grants:
        assert (disk["holder"], disk["request_id"]) == (serial, request)


def test_a_power_cut_right_after_a_grant_gives_it_to_nobody_else(tmp_path):
    """The whole case: agv2 is granted, the power goes as the grant leaves, and agv2 is silent when it returns."""
    rig = two_agvs(tmp_path)
    feed(rig, "agv2", entry(HOME_BOUND))
    assert answers(rig)[-1] == ("agv2", HOME_BOUND, "GRANTED")
    rig.close()  # no clean stop: close() only closes the log
    again = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=split)
    try:
        again.feed(connect(again))
        for _ in range(30):
            again.clock.advance(1)
            feed(again, "agv1", entry(OTHER))
        assert cluster(again)["holder"] == "agv2"
        assert {grant for _s, _r, grant in answers(again)} == {"QUEUED"}
    finally:
        again.close()


def test_a_grant_that_cannot_be_saved_is_not_sent(rig, monkeypatch):
    repair = break_saving(monkeypatch, "traffic.json")
    feed(rig, "agv2", entry(HOME_BOUND))
    assert answers(rig) == [("agv2", HOME_BOUND, "QUEUED")]
    assert "data lalu lintas tidak tersimpan" in rig.alerts()
    rig.clock.advance(2)
    feed(rig, "agv1", entry(OTHER))
    assert answers(rig, "agv1") == [("agv1", OTHER, "QUEUED")]  # nor to anyone else
    repair()
    rig.clock.advance(SAVE_RETRY_S)
    feed(rig, "agv2", entry(HOME_BOUND))
    assert answers(rig, "agv2")[-1] == ("agv2", HOME_BOUND, "GRANTED")
    assert "tidak tersimpan" not in rig.alerts()


def test_a_revoke_is_sent_even_when_it_cannot_be_saved(rig, monkeypatch):
    feed(rig, "agv2", entry(HOME_BOUND))
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    break_saving(monkeypatch, "traffic.json")
    command(rig, "cluster_revoke")
    rig.clock.advance(2)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    assert answers(rig)[-1] == ("agv2", HOME_BOUND, "REVOKED")


def test_a_failing_save_is_tried_every_10_s_not_every_tick(rig, monkeypatch):
    break_saving(monkeypatch, "traffic.json")
    feed(rig, "agv2", entry(HOME_BOUND))
    for _ in range(100):
        rig.clock.advance(0.05)
        rig.step()
    assert sum(e["event"] == "save_failed" for e in rig.log_events()) == 1


def test_every_order_is_on_disk_when_it_is_sent(tmp_path):
    link = DiskAtSend(tmp_path)
    rig = two_agvs(tmp_path, link)
    try:
        press(rig, "MRU1")
    finally:
        rig.close()
    orders = [(p["orderId"], disk["calls.json"]) for _s, topic, p, disk in link.seen if topic == "order"]
    assert orders and all(order in [call["order_id"] for call in disk["calls"]] for order, disk in orders)


@pytest.mark.parametrize("name", ["calls.json", "traffic.json"])
def test_no_order_leaves_while_the_disk_cannot_be_written(rig, monkeypatch, name):
    repair = break_saving(monkeypatch, name)
    feed(rig, "agv2", entry(HOME_BOUND))  # so that traffic.json has something to save
    feed(rig, "agv2")
    press(rig, "MRU1")
    rig.clock.advance(1)
    feed(rig, "agv1")
    assert rig.link.orders() == [] and "NOT_SAVED" in reasons(rig, "agv1")
    repair()
    rig.clock.advance(SAVE_RETRY_S)
    feed(rig, "agv2")
    feed(rig, "agv1")
    rig.step()
    assert len(rig.link.orders()) == 1


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot fsync a folder")
def test_a_save_syncs_the_file_then_replaces_then_syncs_the_folder(tmp_path, monkeypatch):
    steps = []
    real_sync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (steps.append(os.readlink(f"/proc/self/fd/{fd}")), real_sync(fd))[1])
    monkeypatch.setattr(os, "replace", lambda a, b: (steps.append("replace"), real_replace(a, b))[1])
    persist.save_json(tmp_path / "x.json", {})
    assert steps == [str(tmp_path / "x.json.tmp"), "replace", str(tmp_path)]


# -- PL2: lost traffic data -------------------------------------------------------------------------------------------
def spoil(text):
    return lambda tmp_path: (tmp_path / "state" / "traffic.json").write_text(text, encoding="utf-8")


def missing(tmp_path):
    (tmp_path / "state" / "traffic.json").unlink()


def edited(**changes):
    def change(tmp_path):
        (tmp_path / "state" / "traffic.json").write_text(json.dumps(dict(saved(tmp_path, "traffic.json"), **changes)),
                                                         encoding="utf-8")
    return change


SPOILT = {
    "missing": missing, "empty": spoil(""), "zeros": spoil("\0" * 300), "half": spoil('{"schema": 1, "holder": "ag'),
    "list": spoil("[]"), "unknown holder": edited(holder="agv9", request_id=HOME_BOUND),
    "holder without request": edited(holder="agv2", request_id=None), "request number": edited(holder="agv2", request_id=5),
    "bad revoked": edited(revoked=[["agv2"]]), "holds a list": edited(z1_holds=[]), "hold empty": edited(z1_holds={"agv1": {}}),
    "cleared a list": edited(z1_cleared=[]), "cleared number": edited(z1_cleared={"agv1": 4}), "check number": edited(floor_check=1),
}


def lost(tmp_path, how=missing):
    """agv2 holds CLUSTER, the power goes, and traffic.json is spoilt. agv1 reports; agv2 is silent."""
    rig = two_agvs(tmp_path)
    feed(rig, "agv2", entry(HOME_BOUND))
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    rig.station.save()
    rig.close()
    again = Rig(tmp_path, keep_state=True, before=lambda: how(tmp_path), mqtt=True, send_orders=True, edit=split)
    again.feed(connect(again))
    feed(again, "agv1")
    again.clock.advance(contract.STARTUP_WAIT_S + contract.TIE_S)
    feed(again, "agv1", entry(OTHER))
    again.clock.advance(contract.TIE_S)
    feed(again, "agv1", entry(OTHER))
    return again


@pytest.mark.parametrize("how", SPOILT)
def test_nothing_is_granted_or_sent_after_the_traffic_data_is_lost(tmp_path, how):
    rig = lost(tmp_path, SPOILT[how])
    try:
        press(rig, "MRU1")
        rig.clock.advance(1)
        feed(rig, "agv1", entry(OTHER))
        assert {grant for _s, _r, grant in answers(rig)} == {"QUEUED"}
        assert rig.link.orders() == [] and "FLOOR_CHECK" in reasons(rig, "agv1")
        assert cluster(rig)["floor_check"]
        assert any("lalu lintas" in b["text"] for b in rig.snapshot()["banners"])
        assert saved(tmp_path, "traffic.json")["floor_check"]  # at once: a second power cut does not lose it
    finally:
        rig.close()


def test_the_floor_check_survives_restarts_until_an_operator_clears_it(tmp_path):
    lost(tmp_path).close()
    second = two_agvs(tmp_path, keep_state=True)
    try:
        assert "FLOOR_CHECK" in reasons(second, "agv1")
        assert command(second, "floor_clear") == (200, {"ok": True})
        assert "FLOOR_CHECK" not in reasons(second, "agv1")
        assert command(second, "floor_clear")[0] == 409
        feed(second, "agv2", entry(HOME_BOUND))
        second.clock.advance(1)
        feed(second, "agv2", entry(HOME_BOUND))
        assert answers(second)[-1] == ("agv2", HOME_BOUND, "GRANTED")
    finally:
        second.close()
    third = two_agvs(tmp_path, keep_state=True)
    try:
        assert "FLOOR_CHECK" not in reasons(third, "agv1")
        events = [e["event"] for e in third.log_events()]
        assert events.count("floor_check_required") == 1 and events.count("floor_check_cleared") == 1
    finally:
        third.close()


def test_an_agv_that_lists_the_grant_is_still_the_holder_and_can_release(tmp_path):
    rig = lost(tmp_path)
    try:
        feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
        assert cluster(rig)["holder"] == "agv2"
        feed(rig, "agv2")
        assert cluster(rig)["state"] == "free" and cluster(rig)["floor_check"]
    finally:
        rig.close()


def test_the_floor_check_cannot_be_cleared_in_the_first_3_s(tmp_path):
    lost(tmp_path).close()
    rig = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=split)
    try:
        assert command(rig, "floor_clear")[0] == 409
        rig.clock.advance(contract.STARTUP_WAIT_S)
        assert command(rig, "floor_clear")[0] == 200
    finally:
        rig.close()


def test_a_first_start_needs_no_floor_check_and_leaves_a_file(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    rig.station.save()
    rig.close()
    assert saved(tmp_path, "traffic.json")["floor_check"] is None
    again = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=split)
    try:
        assert cluster(again)["floor_check"] is None and again.snapshot()["banners"] == []
    finally:
        again.close()


def test_one_agv_alone_needs_no_floor_check(tmp_path):
    first = Rig(tmp_path, mqtt=True, send_orders=True)
    first.station.save()
    first.close()
    rig = Rig(tmp_path, keep_state=True, before=lambda: missing(tmp_path), mqtt=True, send_orders=True)
    try:
        assert cluster(rig)["floor_check"] is None
    finally:
        rig.close()


def test_a_file_saved_before_this_change_loads_with_nothing_held(tmp_path):
    two_agvs(tmp_path).close()
    doc = saved(tmp_path, "traffic.json")
    del doc["floor_check"]
    spoil(json.dumps(doc))(tmp_path)
    rig = two_agvs(tmp_path, keep_state=True)
    try:
        assert cluster(rig)["floor_check"] is None
    finally:
        rig.close()


def test_the_check_command_warns_of_a_missing_traffic_file(tmp_path):
    doc = raw_config(tmp_path, mqtt=True)
    split(doc)
    path = load(tmp_path, doc) and tmp_path / "config.json"
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "calls.json").write_text("{}", encoding="utf-8")
    report = station_check.check(path, ROOT)
    assert any("hold all traffic" in w for w in report.warnings), (report.errors, report.warnings)
