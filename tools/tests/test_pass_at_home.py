"""Owner, 2026-12-10: an AGV leaving ATT need not wait for the trolleys of an AGV parked at HOME to be confirmed off.
An AGV coming home still does: it drives the lanes where the parked train stands."""
import json

import pytest

from station import contract, orders
from station_helpers import connect, connection_message, idle_doc, trip_doc
from station_rig import Rig
from test_traffic import answers, cluster, command, entry, feed, reasons
from test_two_agvs import split

HOME_TRIP = "MRU3-20261124T100000"  # agv2's, whose home is HOME-N2 here
HOME_BOUND = f"{HOME_TRIP}:CLUSTER:2"
OUT_TRIP = "MRU1-20261124T100500"
OUT, BACK = f"{OUT_TRIP}:CLUSTER:1", f"{OUT_TRIP}:CLUSTER:2"


def parked(**changes):
    """agv2 at HOME, its trip Closed, its trolleys not confirmed off."""
    doc = dict(idle_doc(), orderId=HOME_TRIP, nodeStates=[], lastNodeId="HOME-N2", driving=False,
               lastNodeSequenceId=orders.final_seq(["MRU3"]),
               errors=[{"errorType": "NOT_READY", "errorLevel": "WARNING", "errorReferences": [
                   {"referenceKey": "reason", "referenceValue": "TROLLEY_NOT_CONFIRMED"}]}])
    return dict(doc, **changes)


def at_home(rig, *entries, **changes):
    feed(rig, "agv2", *(entries or [entry(HOME_BOUND, "GRANTED")]), doc=parked(**changes))


def at_att(rig, status="REQUESTED", **changes):
    feed(rig, "agv1", entry(OUT, status), doc=dict(trip_doc("AT_PICKUP", OUT_TRIP), **changes))


def start(tmp_path, **options):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=split, **options)
    rig.feed(connect(rig), connection_message("ONLINE", serial="agv2"))
    return rig


@pytest.fixture
def rig(tmp_path):
    """agv2 holds CLUSTER, parked at HOME."""
    instance = start(tmp_path)
    feed(instance, "agv1")
    feed(instance, "agv2", entry(HOME_BOUND))
    at_home(instance)
    assert cluster(instance)["holder"] == "agv2"
    yield instance
    instance.close()


def passed(rig):
    at_att(rig)
    assert answers(rig, "agv1")[-1] == ("agv1", OUT, "GRANTED")
    at_att(rig, "GRANTED")
    return rig


def test_the_agv_at_att_goes_without_the_confirmation(rig):
    passed(rig)
    assert cluster(rig)["holder"] == "agv1" and cluster(rig)["parked"] == ["agv2"] and cluster(rig)["state"] == "held"
    at_home(rig)
    assert cluster(rig)["conflict"] is None  # both list GRANTED, as agreed
    assert "ORDER_ACTIVE" not in reasons(rig, "agv2") and "NOT_READY" in " ".join(reasons(rig, "agv2"))  # no order yet


def test_when_it_is_out_the_parked_agv_is_the_holder_again_and_a_home_bound_agv_waits(rig):
    passed(rig)
    feed(rig, "agv1", doc=trip_doc("TO_MACHINE", OUT_TRIP))  # released
    assert cluster(rig)["holder"] == "agv2" and cluster(rig)["parked"] == []
    for _ in range(90):
        rig.clock.advance(1)
        at_home(rig)
        feed(rig, "agv1", entry(BACK), doc=trip_doc("RETURNING", OUT_TRIP))
    assert answers(rig, "agv1")[-1] == ("agv1", BACK, "QUEUED")
    at_home(rig, entry("X", "REVOKED"))  # confirmed: the entry is gone
    rig.clock.advance(1)
    feed(rig, "agv1", entry(BACK), doc=trip_doc("RETURNING", OUT_TRIP))
    assert answers(rig, "agv1")[-1] == ("agv1", BACK, "GRANTED")


def test_confirmed_while_the_other_is_inside(rig):
    passed(rig)
    feed(rig, "agv2", doc=parked())
    assert cluster(rig)["parked"] == [] and cluster(rig)["holder"] == "agv1"
    feed(rig, "agv1", doc=trip_doc("TO_MACHINE", OUT_TRIP))
    assert cluster(rig)["state"] == "free"


@pytest.mark.parametrize("change", [
    {"lastNodeId": "ME-3"}, {"driving": True}, {"operatingMode": "MANUAL"}, {"lastNodeSequenceId": 4},
    {"orderId": ""}, {"nodeStates": trip_doc("RETURNING", HOME_TRIP)["nodeStates"]},
    {"errors": [{"errorType": "NOT_READY", "errorLevel": "WARNING", "errorReferences": [
        {"referenceKey": "reason", "referenceValue": "NOT_AT_HOME"}]}]},
])
def test_not_while_the_other_is_anything_but_stopped_at_home(rig, change):
    at_home(rig, **change)
    at_att(rig)
    assert answers(rig, "agv1")[-1] == ("agv1", OUT, "QUEUED") and cluster(rig)["holder"] == "agv2"


@pytest.mark.parametrize("change", [
    {"driving": True}, {"lastNodeId": "HOME-N"}, {"orderId": "MRU2-20261124T100500"},
    {"actionStates": trip_doc("TO_MACHINE", OUT_TRIP)["actionStates"]},
])
def test_not_for_an_agv_that_is_not_standing_at_att(rig, change):
    at_att(rig, **change)
    assert answers(rig, "agv1")[-1] == ("agv1", OUT, "QUEUED")


def test_not_for_a_home_bound_agv(rig):
    feed(rig, "agv1", entry(BACK), doc=trip_doc("RETURNING", OUT_TRIP))
    assert answers(rig, "agv1")[-1] == ("agv1", BACK, "QUEUED")


def test_not_while_the_parked_agv_is_silent(rig):
    rig.clock.advance(contract.FRESH_S + 1)
    at_att(rig)
    assert answers(rig, "agv1")[-1] == ("agv1", OUT, "QUEUED")


def test_not_while_the_parked_agv_is_offline(rig):
    rig.feed(connection_message("CONNECTION_BROKEN", serial="agv2"))
    at_att(rig)
    assert answers(rig, "agv1")[-1] == ("agv1", OUT, "QUEUED")


def test_not_while_the_parked_agv_is_being_revoked(rig):
    command(rig, "cluster_revoke")
    at_att(rig)
    assert answers(rig, "agv1")[-1] == ("agv1", OUT, "QUEUED")


def test_not_during_a_floor_check(rig):
    rig.station.traffic.require_floor_check("x")
    at_att(rig)
    assert answers(rig, "agv1")[-1] == ("agv1", OUT, "QUEUED")


def test_a_release_on_a_broken_link_still_needs_an_operator(rig):
    """The parked AGV restarts and its entry is gone: that is no confirmation, and it is not forgotten."""
    passed(rig)
    feed(rig, "agv2", doc=parked(), header=1)
    assert cluster(rig)["parked"] == ["agv2"]
    feed(rig, "agv1", doc=trip_doc("TO_MACHINE", OUT_TRIP))
    assert cluster(rig)["holder"] == "agv2" and cluster(rig)["state"] == "unconfirmed"
    assert command(rig, "cluster_clear")[0] == 200 and cluster(rig)["state"] == "free"


def restart(tmp_path):
    again = start(tmp_path, keep_state=True)
    return again


def test_a_power_cut_while_it_passes(tmp_path):
    first = start(tmp_path)
    feed(first, "agv1")
    feed(first, "agv2", entry(HOME_BOUND))
    at_home(first)
    passed(first)
    first.close()
    saved = json.loads((tmp_path / "state" / "traffic.json").read_text(encoding="utf-8"))
    assert saved["holder"] == "agv1" and saved["parked"] == {"agv2": {"request_id": HOME_BOUND, "dropped": False}}
    again = restart(tmp_path)
    try:
        at_home(again)
        at_att(again, "GRANTED")
        assert cluster(again)["conflict"] is None and cluster(again)["holder"] == "agv1"
        feed(again, "agv1", doc=trip_doc("TO_MACHINE", OUT_TRIP))
        assert cluster(again)["state"] == "unconfirmed"  # 13.9: no release is sure after a restart
        command(again, "cluster_clear")
        assert cluster(again)["holder"] == "agv2"  # still parked with its trolleys on
    finally:
        again.close()


@pytest.mark.parametrize("value", [{"agv9": {"request_id": "x", "dropped": False}}, {"agv2": {"request_id": 1, "dropped": False}},
                                   {"agv2": {"dropped": False}}, {"agv2": 1}, [1], {"agv1": {"request_id": "x", "dropped": False}}])
def test_a_spoilt_parked_entry_is_lost_traffic_data(tmp_path, value):
    first = start(tmp_path)
    feed(first, "agv1")
    feed(first, "agv2", entry(HOME_BOUND))
    at_home(first)
    passed(first)
    first.close()
    path = tmp_path / "state" / "traffic.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), parked=value)), encoding="utf-8")
    again = restart(tmp_path)
    try:
        assert cluster(again)["floor_check"]
    finally:
        again.close()


def test_at_most_one_agv_is_let_past(rig):
    passed(rig)
    assert len(rig.station.traffic.parked) == 1
    at_home(rig)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"), entry(f"{HOME_TRIP}:CLUSTER:3"), doc=parked())
    assert answers(rig, "agv2")[-1][2] == "QUEUED" and cluster(rig)["holder"] == "agv1"


def test_parked_startup_is_not_a_release(rig):
    """Grant missing in STARTUP, headerId still counting: yesterday's rule says this is never a release."""
    passed(rig)
    feed(rig, "agv2", doc=parked(operatingMode="STARTUP"))
    feed(rig, "agv1", doc=trip_doc("TO_MACHINE", OUT_TRIP))
    feed(rig, "agv1", entry(BACK), doc=trip_doc("RETURNING", OUT_TRIP))
    print("CLUSTER", cluster(rig)["state"], cluster(rig)["holder"], answers(rig, "agv1")[-1])
    assert answers(rig, "agv1")[-1] == ("agv1", BACK, "QUEUED")


def test_parked_restart_then_lists_again(rig):
    passed(rig)
    feed(rig, "agv2", doc=parked(operatingMode="STARTUP"), header=1)
    at_home(rig)
    feed(rig, "agv1", doc=trip_doc("TO_MACHINE", OUT_TRIP))
    at_home(rig)
    assert cluster(rig)["holder"] == "agv2" and cluster(rig)["state"] == "held"


def test_parked_startup_while_revoked_is_not_a_release(rig):
    passed(rig)
    assert command(rig, "cluster_revoke", "agv2")[0] == 200
    feed(rig, "agv2", doc=parked(operatingMode="STARTUP"))
    assert cluster(rig)["parked"] == ["agv2"]
    feed(rig, "agv2", doc=parked())
    assert cluster(rig)["parked"] == []
