"""Contract v1.6 (docs/agv/agv-reply-contract-v1.6.md): traffic at HOME between AGV 1 and AGV 2, and AGV 2's orders.

Z1 DEPART (section 12) is a station dispatch rule. CLUSTER (section 13) is a RELEASE zone: the AGV asks in
state.zoneRequests and the station answers on vda5050/v3/gvi/agvN/responses. Two AGVs share a made-up machine split
here, as in test_two_agvs.py: MRU1-2 to agv1 (home HOME-N), MRU3-4 to agv2 (home HOME-N2).
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from helpers import ROOT
from station import contract, orders
from station import traffic as tr
from station.mapping import ROWS, map_state
from station_helpers import connect, connection_message, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event
from test_btu1_8 import btu1_8_led_module, btu1_8_modules
from test_two_agvs import split

LEAVING = "MRU3-20261124T100000:CLUSTER:1"
HOME_BOUND = "MRU3-20261124T100000:CLUSTER:2"
OTHER = "MRU1-20261124T100500:CLUSTER:1"
AGV = {"serial": "agv2", "manufacturer": "gvi", "home_node": "HOME-N", "attach_node": "ATT"}
NOW = datetime(2026, 11, 25, 1, 15, 0, tzinfo=timezone.utc)


def entry(request_id, status="REQUESTED", zone="CLUSTER", zone_set="SITE103-TRAFFIC-1", kind="ACCESS"):
    return {"requestId": request_id, "requestType": kind, "zoneId": zone, "zoneSetId": zone_set,
            "requestStatus": status}


def state(serial, *entries, doc=None, header=None, capable=True):
    body = dict(doc or idle_doc(), serialNumber=serial)
    if capable:
        body["zoneRequests"] = list(entries)
    else:
        body.pop("zoneRequests", None)
    if header is not None:
        body["headerId"], body["_keep"] = header, True
    return body


def feed(rig, serial, *entries, **options):
    return rig.feed(state_message(rig, state(serial, *entries, **options), f"vda5050/v3/gvi/{serial}/state"))


def answers(rig, serial=None):
    return [(s, r["requestId"], r["grantType"]) for s, t, p in rig.link.published if t == "responses"
            and (serial is None or s == serial) for r in p["responses"]]


def reasons(rig, serial):
    return {row["serial"]: row for row in rig.snapshot()["agvs"]}[serial]["not_free_reasons"]


def cluster(rig):
    return rig.snapshot()["traffic"]


def command(rig, kind, serial=None):
    result = rig.station._on_command(kind, serial)
    rig.step()  # the screen's snapshot is built on the next tick
    return result


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    instance.feed(connect(instance), connection_message("ONLINE", serial="agv2"))
    feed(instance, "agv1")
    feed(instance, "agv2")
    yield instance
    instance.close()


# -- AGV 2's orders (section 2a) --------------------------------------------------------------------------------------
def nodes(order):
    return [(n["nodeId"], n["sequenceId"], [a["actionId"].split(":", 1)[1] for a in n["actions"]],
             [p for a in n["actions"] for p in a["actionParameters"] if p["key"] == "machines"]) for n in order["nodes"]]


def test_a_row3_order_is_the_one_btu_stop_shape_at_its_r3_stop():
    order = orders.build_order("BTU5", "BTU5-20261125T081500", AGV, 0, 7, NOW)
    assert nodes(order) == [("HOME-N", 0, [], []), ("ATT", 2, ["ATT"], []), ("R3-6", 4, ["R3-6"], []),
                            ("HOME-N", 6, [], [])]
    assert [e["edgeId"] for e in order["edges"]] == ["HOME-N:ATT", "ATT:R3-6", "R3-6:HOME-N"]
    assert orders.final_seq(["BTU5"]) == 6 and orders.machines_of("STU3-20261125T081500") == ["STU3"]


def test_the_row3_stops_are_in_travel_order():
    assert list(orders.ROW3_STOPS.items())[:3] == [("BTU8", "R3-1"), ("BTU7", "R3-2"), ("STU6", "R3-3")]
    assert orders.ROW3_STOPS["BTU1"] == "R3-14" and sorted(orders.ROW3_STOPS.values()) == sorted(
        f"R3-{k}" for k in range(1, 15))


def test_an_stu7_10_order_is_the_one_mru_shape_at_sw_and_se():
    order = orders.build_order("STU8", "STU8-20261125T081500", AGV, 0, 7, NOW)
    assert nodes(order) == [("HOME-N", 0, [], []), ("ATT", 2, ["ATT"], []), ("SW-8", 4, ["MW"], []),
                            ("SE-8", 6, ["ME"], []), ("HOME-N", 8, [], [])]
    assert orders.final_seq(["STU8"]) == 8


def test_a_row3_pair_is_the_two_stop_btu_shape_in_travel_order():
    # User, 2026-11-25; AGV 2's code takes it (compiled on g3: BTU5+BTU2 is R3-6 then R3-12).
    order_id = orders.new_order_id(["BTU2", "BTU5"], datetime(2026, 11, 25, 8, 15), set())
    assert order_id == "BTU5+BTU2-20261125T081500"  # closer first: R3-6 is met before R3-12
    order = orders.build_order(["BTU2", "BTU5"], order_id, AGV, 0, 7, NOW)
    assert nodes(order) == [("HOME-N", 0, [], []), ("ATT", 2, ["ATT"], []), ("R3-6", 4, ["R3-6"], []),
                            ("R3-12", 6, ["R3-12"], []), ("HOME-N", 8, [], [])]
    assert orders.final_seq(orders.machines_of(order_id)) == 8
    assert orders.machines_of("BTU8+STU3-20261125T081500") == ["BTU8", "STU3"]  # BTU and STU1-6 share row 3


def test_an_stu_pair_is_the_mru_pair_shape_with_node_named_ids():
    # STU7 is met first; release both, U-turn after the far release, take both on the way back.
    order_id = "STU7+STU10-20261125T081500"
    order = orders.build_order(["STU10", "STU7"], order_id, AGV, 0, 7, NOW)
    assert nodes(order) == [("HOME-N", 0, [], []), ("ATT", 2, ["ATT"], []), ("SW-7", 4, ["SW-7"], []),
                            ("SW-10", 6, ["SW-10"], []), ("SE-10", 8, ["SE-10"], []), ("SE-7", 10, ["SE-7"], []),
                            ("HOME-N", 12, [], [])]
    assert orders.final_seq(orders.machines_of(order_id)) == 12
    assert orders.action_ids(order_id, "STU7", True) == (f"{order_id}:SW-7", f"{order_id}:SE-7")


@pytest.mark.parametrize("pair", [["STU1", "STU7"], ["BTU1", "BTU9"], ["MRU1", "STU7"]])
def test_a_pair_never_mixes_groups(pair):
    with pytest.raises(ValueError):
        orders.build_order(pair, "X-20261125T081500", AGV, 0, 0, NOW)
    assert orders.machines_of("+".join(orders.circuit_order(pair)) + "-20261125T081500") == []


def test_stu_pair_states_map_like_an_mru_pair():
    order_id = "STU7+STU10-20261125T081500"
    doc = trip_doc("AT_RELEASE", order_id)
    doc["actionStates"] = [{"actionId": f"{order_id}:ATT", "actionStatus": "FINISHED"},
                           {"actionId": f"{order_id}:SW-7", "actionStatus": "FINISHED"},
                           {"actionId": f"{order_id}:SW-10", "actionStatus": "RUNNING"}]
    assert map_state(order_id, True, doc, "STU7") == ROWS[13]  # released here, AGV serving the other one
    assert map_state(order_id, True, doc, "STU10") == ROWS[9]


def test_row3_and_stu_calls_pair_within_their_own_wait(tmp_path):
    def wired(doc):
        doc["modules"] += [*btu1_8_modules(41), btu1_8_led_module(41)]
        doc["calling"]["dispatch"]["row3"] = {"calls": True, "pair_wait_s": 240}

    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=wired)
    try:
        assert rig.cc.row3_pair_wait_s == 240 and rig.cc.stu_pair_wait_s == 0
        rig.feed(connect(rig))
        feed(rig, "agv1")
        rig.feed(press_event("BTU3", "A"))
        assert rig.link.orders() == []  # alone: waits for a second ROW3 call
        rig.feed(press_event("BTU6", "B", rise=2))
        sent = rig.link.orders()
        assert len(sent) == 1 and sent[0]["orderId"].startswith("BTU6+BTU3-")
        assert [n["nodeId"] for n in sent[0]["nodes"]] == ["HOME-N", "ATT", "R3-4", "R3-10", "HOME-N"]
    finally:
        rig.close()


def test_row3_and_stu_states_map_like_btu_and_mru():
    order_id = "BTU5-20261125T081500"
    at_swap = trip_doc("AT_RELEASE", order_id)
    at_swap["actionStates"] = [{"actionId": f"{order_id}:ATT", "actionStatus": "FINISHED"},
                               {"actionId": f"{order_id}:R3-6", "actionStatus": "RUNNING"}]
    assert map_state(order_id, True, at_swap, "BTU5") == ROWS[15]
    stu = trip_doc("AT_RELEASE", "STU8-20261125T081500")
    assert map_state("STU8-20261125T081500", True, stu, "STU8") == ROWS[9]


def test_one_machine_per_order_sends_each_row3_call_alone_at_once(tmp_path):
    def wired(doc):
        doc["modules"] += [*btu1_8_modules(41), btu1_8_led_module(41)]
        doc["calling"]["dispatch"]["row3"] = {"calls": True, "pair_wait_s": 600}
        doc["calling"]["agvs"][0]["one_machine_per_order"] = True

    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=wired)
    try:
        rig.cc.btu_pair_wait_s = rig.cc.pair_wait_s = 600
        rig.feed(connect(rig))
        feed(rig, "agv1")
        rig.feed(press_event("BTU3", "A"), press_event("BTU4", "B", rise=2))
        sent = rig.link.orders()
        assert len(sent) == 1 and sent[0]["orderId"].startswith("BTU3-")  # alone, no pair wait
        assert [n["nodeId"] for n in sent[0]["nodes"]] == ["HOME-N", "ATT", "R3-10", "HOME-N"]
    finally:
        rig.close()


# -- CLUSTER: grant, queue, release (13.2 to 13.5) ---------------------------------------------------------------------
def test_a_request_is_granted_on_the_responses_topic(rig):
    feed(rig, "agv2", entry(LEAVING))
    assert answers(rig) == [("agv2", LEAVING, "QUEUED")]  # leaving: waits TIE_S for a home-bound one (13.4)
    rig.clock.advance(contract.TIE_S)
    feed(rig, "agv2", entry(LEAVING))
    assert answers(rig) == [("agv2", LEAVING, "QUEUED"), ("agv2", LEAVING, "GRANTED")]
    message = [p for s, t, p in rig.link.published if t == "responses"][-1]
    assert message["serialNumber"] == "agv2" and message["version"] == "3.0.0" and "headerId" in message
    assert cluster(rig)["state"] == "held" and cluster(rig)["holder"] == "agv2"


def test_the_responses_message_meets_the_vda5050_schema():
    jsonschema = pytest.importorskip("jsonschema")
    path = ROOT / "VDA5050" / "json_schemas" / "responses.schema"
    if not path.exists():
        pytest.skip("VDA5050/json_schemas is not here")
    message = dict(tr.build_responses(AGV, [(HOME_BOUND, "GRANTED"), (LEAVING, "QUEUED")], NOW), headerId=41)
    jsonschema.validate(message, json.loads(Path(path).read_text(encoding="utf-8")))
    assert message["responses"][0] == {"requestId": HOME_BOUND, "grantType": "GRANTED"}


def test_a_home_bound_request_is_granted_at_once(rig):
    feed(rig, "agv2", entry(HOME_BOUND))
    assert answers(rig) == [("agv2", HOME_BOUND, "GRANTED")]


def test_the_second_request_is_queued_and_granted_when_the_first_is_released(rig):
    feed(rig, "agv2", entry(HOME_BOUND))
    feed(rig, "agv1", entry(OTHER))
    assert answers(rig, "agv1") == [("agv1", OTHER, "QUEUED")]
    assert [q["serial"] for q in cluster(rig)["queue"]] == ["agv1"]
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    feed(rig, "agv2")  # released: the entry is gone, on an unbroken link
    assert cluster(rig)["state"] == "free"
    rig.clock.advance(contract.TIE_S)
    feed(rig, "agv1", entry(OTHER))
    assert answers(rig, "agv1")[-1] == ("agv1", OTHER, "GRANTED") and cluster(rig)["holder"] == "agv1"


def test_a_decision_is_repeated_at_most_once_a_second(rig):
    feed(rig, "agv2", entry(HOME_BOUND))
    for _ in range(3):  # at +0.0, +0.3, +0.6
        feed(rig, "agv1", entry(OTHER))
        rig.clock.advance(0.3)
    assert answers(rig, "agv1") == [("agv1", OTHER, "QUEUED")]
    rig.clock.advance(0.15)  # +1.05
    feed(rig, "agv1", entry(OTHER))
    assert answers(rig, "agv1") == [("agv1", OTHER, "QUEUED")] * 2


def test_nothing_is_sent_for_an_entry_listed_granted(rig):
    feed(rig, "agv2", entry(HOME_BOUND))
    for _ in range(3):
        rig.clock.advance(1.0)
        feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    assert answers(rig) == [("agv2", HOME_BOUND, "GRANTED")]


def test_a_tie_within_a_second_goes_to_the_home_bound_request(rig):
    feed(rig, "agv1", entry(OTHER))  # leaving, seen first
    rig.clock.advance(0.5)
    feed(rig, "agv2", entry(HOME_BOUND))
    assert answers(rig, "agv2") == [("agv2", HOME_BOUND, "GRANTED")]
    rig.clock.advance(0.6)
    feed(rig, "agv1", entry(OTHER))
    assert answers(rig, "agv1")[-1] == ("agv1", OTHER, "QUEUED")


def test_a_request_from_an_agv_past_its_att_counts_as_home_bound(rig):
    order_id = "MRU3-20261124T100000"
    past = trip_doc("RETURNING", order_id)
    feed(rig, "agv2", entry(f"{order_id}:CLUSTER:1"), doc=past)
    assert answers(rig, "agv2") == [("agv2", f"{order_id}:CLUSTER:1", "GRANTED")]


@pytest.mark.parametrize("bad", [entry("MRU3-1:CLUSTER:1", zone="OTHER"), entry("MRU3-1:CLUSTER:1", zone_set="X"),
                                 entry("no-cluster-here"), entry("MRU3-1:CLUSTER:1", kind="REPLANNING")])
def test_a_request_the_station_cannot_place_is_rejected(rig, bad):
    feed(rig, "agv2", bad)
    assert answers(rig) == [("agv2", bad["requestId"], "REJECTED")] and cluster(rig)["state"] == "free"


def test_no_grant_without_sending_orders(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=False, edit=split)
    try:
        rig.feed(connect(rig))
        feed(rig, "agv1")
        feed(rig, "agv2", entry(HOME_BOUND))
        assert answers(rig) == [] and cluster(rig)["state"] == "free"
    finally:
        rig.close()


# -- the unbroken link (13.5) -----------------------------------------------------------------------------------------
def granted_to_agv2(rig):
    feed(rig, "agv2", entry(HOME_BOUND))
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    assert cluster(rig)["holder"] == "agv2"


def test_a_wifi_blip_alone_does_not_break_the_link(rig):
    granted_to_agv2(rig)
    rig.feed(connection_message("CONNECTION_BROKEN", serial="agv2"))
    rig.clock.advance(12)
    rig.feed(connection_message("ONLINE", serial="agv2"))
    feed(rig, "agv2")
    assert cluster(rig)["state"] == "free"


def test_a_restart_signature_makes_the_release_unconfirmed(rig):
    granted_to_agv2(rig)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"), header=3)  # headerId went back: a restart
    feed(rig, "agv2", header=4)
    assert cluster(rig)["state"] == "unconfirmed" and cluster(rig)["holder"] == "agv2"
    feed(rig, "agv1", entry(OTHER))
    rig.clock.advance(5)
    feed(rig, "agv1", entry(OTHER))
    assert ("agv1", OTHER, "GRANTED") not in answers(rig)
    feed(rig, "agv2", header=5)  # in contact, and it lists nothing
    assert command(rig, "cluster_clear") == (200, {"ok": True})
    rig.clock.advance(1)
    feed(rig, "agv1", entry(OTHER))
    assert answers(rig, "agv1")[-1] == ("agv1", OTHER, "GRANTED")


def test_a_gap_over_60_s_makes_the_release_unconfirmed(rig):
    granted_to_agv2(rig)
    rig.clock.advance(contract.LINK_GAP_S + 1)
    feed(rig, "agv2")
    assert cluster(rig)["state"] == "unconfirmed"


def test_a_station_reconnect_makes_the_release_unconfirmed(rig):
    granted_to_agv2(rig)
    rig.feed(connect(rig))
    feed(rig, "agv2")
    assert cluster(rig)["state"] == "unconfirmed"


def test_clear_cluster_only_for_an_unconfirmed_release(rig):
    granted_to_agv2(rig)
    status, body = command(rig, "cluster_clear")
    assert status == 409 and "not waiting" in body["error"] and cluster(rig)["holder"] == "agv2"


# -- an AGV that is starting cannot list its grants (owner, 2026-12-16) -------------------------------------------------
def starting(rig, serial="agv2", **options):
    doc = dict(idle_doc(), operatingMode="STARTUP", orderId="", lastNodeId="")
    feed(rig, serial, doc=doc, capable=False, **options)


def test_a_holder_in_startup_never_releases_even_on_an_unbroken_link(rig):
    granted_to_agv2(rig)
    starting(rig)  # only its line layer restarted: the headerId goes on
    assert cluster(rig)["state"] == "unconfirmed" and cluster(rig)["holder"] == "agv2"
    feed(rig, "agv1", entry(OTHER))
    assert "GRANTED" not in [grant for _, _, grant in answers(rig, "agv1")]


def test_cluster_is_not_cleared_while_the_holder_is_starting(rig):
    granted_to_agv2(rig)
    starting(rig, header=1)
    status, body = command(rig, "cluster_clear")
    assert status == 409 and "cannot say yet" in body["error"] and cluster(rig)["holder"] == "agv2"
    feed(rig, "agv2")  # started, and it lists nothing: now an operator may clear it
    assert cluster(rig)["holder_unknown_s"] is None
    assert command(rig, "cluster_clear") == (200, {"ok": True}) and cluster(rig)["state"] == "free"


def test_cluster_is_not_cleared_while_the_holder_is_out_of_contact(rig):
    granted_to_agv2(rig)
    starting(rig, header=1)
    feed(rig, "agv2")
    rig.clock.advance(4)
    assert command(rig, "cluster_clear")[0] == 409


def test_a_grant_listed_again_after_the_start_is_held_again(rig):
    granted_to_agv2(rig)
    starting(rig, header=1)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    assert cluster(rig)["state"] == "held" and command(rig, "cluster_clear")[0] == 409
    feed(rig, "agv2")  # released at the AGV, but the link was broken in between: an operator confirms it
    assert cluster(rig)["state"] == "unconfirmed" and command(rig, "cluster_clear")[0] == 200


def test_a_holder_that_never_starts_can_be_forced_and_is_then_told_revoked(rig):
    granted_to_agv2(rig)
    starting(rig, header=1)
    assert command(rig, "cluster_force")[0] == 409
    for _ in range(61):
        rig.clock.advance(1)
        starting(rig)
    assert cluster(rig)["holder_unknown_s"] >= 60
    assert command(rig, "cluster_force") == (200, {"ok": True})
    starting(rig)
    feed(rig, "agv1", entry(OTHER))
    assert answers(rig, "agv1")[-1][2] == "QUEUED"  # 13.10: not while it is ONLINE and not known to be at home
    rig.feed(connection_message("OFFLINE", "agv2"))  # switched off
    rig.clock.advance(1)
    feed(rig, "agv1", entry(OTHER))
    assert answers(rig, "agv1")[-1][2] == "GRANTED"
    feed(rig, "agv1", entry(OTHER, "GRANTED"))
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))  # it starts after all and still lists the old grant
    assert answers(rig, "agv2")[-1] == ("agv2", HOME_BOUND, "REVOKED")
    assert cluster(rig)["holder"] == "agv1" and cluster(rig)["conflict"] is None


def test_a_revoked_holder_in_startup_has_not_let_go(rig):
    granted_to_agv2(rig)
    command(rig, "cluster_revoke")
    starting(rig)
    assert cluster(rig)["state"] == "revoking"
    feed(rig, "agv2")
    assert cluster(rig)["state"] == "free"


# -- revoke (13.7, 13.8) ----------------------------------------------------------------------------------------------
def test_revoke_an_online_holder_resends_revoked_until_it_drops_the_entry(rig):
    granted_to_agv2(rig)
    assert command(rig, "cluster_revoke") == (200, {"ok": True})
    assert cluster(rig)["state"] == "revoking"
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    rig.clock.advance(1)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    assert answers(rig, "agv2")[-2:] == [("agv2", HOME_BOUND, "REVOKED")] * 2
    feed(rig, "agv2")
    assert cluster(rig)["state"] == "free"


def test_a_re_request_in_the_same_state_as_the_release_is_decided_against_a_free_cluster(rig):
    # Found in the 2026-11-24 joint test: the holder drops the revoked entry and lists its next n in one state.
    # The release is handled first, so the new request is answered at once, not QUEUED until the next state.
    granted_to_agv2(rig)
    command(rig, "cluster_revoke")
    again = "MRU3-20261124T100000:CLUSTER:3"
    feed(rig, "agv2", entry(again))
    assert answers(rig, "agv2")[-1] == ("agv2", again, "GRANTED")
    assert cluster(rig)["holder"] == "agv2" and cluster(rig)["request_id"] == again
    assert ("agv2", again, "QUEUED") not in answers(rig)


def test_a_rejected_request_is_logged_once_while_it_stays_listed(rig):
    bad = entry("MRU3-1:CLUSTER:1", zone="OTHER")
    for _ in range(3):
        feed(rig, "agv2", bad)
        rig.clock.advance(1)
    assert answers(rig) == [("agv2", bad["requestId"], "REJECTED")] * 3  # still answered, once a second
    logged = [e for e in rig.log_events() if e["event"] == "zone_request_rejected"]
    assert len(logged) == 1 and logged[0]["request_id"] == bad["requestId"]
    feed(rig, "agv2")  # dropped, then asked again: a new rejection, logged again
    feed(rig, "agv2", bad)
    assert len([e for e in rig.log_events() if e["event"] == "zone_request_rejected"]) == 2


def test_a_revoked_holder_dropping_the_entry_frees_the_cluster_even_on_a_broken_link(rig):
    # 13.7: a revoked zone is held until H reports REVOKED or drops the entry; the revoke already had a floor check.
    granted_to_agv2(rig)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"), header=3)  # restarted: link broken
    assert command(rig, "cluster_revoke") == (200, {"ok": True})
    feed(rig, "agv2", header=4)
    assert cluster(rig)["state"] == "free"
    assert any(e["event"] == "cluster_freed" and e["why"] == "holder dropped the revoked entry" for e in rig.log_events())


def test_a_revoked_holder_that_never_lets_go_can_be_forced_free_after_60_s(rig):
    # Owner, 2026-11-25: the AGV stays online and keeps listing the revoked grant.
    granted_to_agv2(rig)
    assert command(rig, "cluster_force")[0] == 409  # not revoked yet
    command(rig, "cluster_revoke")
    rig.clock.advance(tr.FORCE_AFTER_S - 1)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    assert cluster(rig)["revoking_s"] == tr.FORCE_AFTER_S - 1
    assert command(rig, "cluster_force")[0] == 409  # too soon
    rig.clock.advance(1)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    assert command(rig, "cluster_force") == (200, {"ok": True})
    assert cluster(rig)["state"] == "free" and cluster(rig)["revoking_s"] is None
    assert any(e["event"] == "cluster_forced_free" for e in rig.log_events())
    # Its stale GRANTED is still answered REVOKED and is no conflict, so agv1 gets the zone.
    rig.clock.advance(1)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    assert answers(rig, "agv2")[-1] == ("agv2", HOME_BOUND, "REVOKED")
    feed(rig, "agv1", entry(OTHER))
    rig.clock.advance(contract.TIE_S)  # a leaving request waits the tie window
    feed(rig, "agv1", entry(OTHER))
    assert cluster(rig)["state"] == "held" and cluster(rig)["holder"] == "agv1"
    feed(rig, "agv2")  # it drops the entry at last
    assert ("agv2", HOME_BOUND) not in rig.station.traffic.revoked


def test_a_forced_free_needs_the_revoke_time_again_after_a_station_restart(tmp_path):
    first = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    first.feed(connect(first))
    feed(first, "agv1")
    granted_to_agv2(first)
    command(first, "cluster_revoke")
    first.clock.advance(300)
    first.close()
    second = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=split)
    try:
        second.feed(connect(second))
        feed(second, "agv2", entry(HOME_BOUND, "GRANTED"))
        assert cluster(second)["state"] == "revoking"
        assert command(second, "cluster_force")[0] == 409
        second.clock.advance(tr.FORCE_AFTER_S)
        feed(second, "agv2", entry(HOME_BOUND, "GRANTED"))
        assert command(second, "cluster_force") == (200, {"ok": True})
    finally:
        second.close()


def test_revoke_frees_when_the_holder_reports_revoked(rig):
    granted_to_agv2(rig)
    command(rig, "cluster_revoke")
    feed(rig, "agv2", entry(HOME_BOUND, "REVOKED"))
    assert cluster(rig)["state"] == "free"


def test_an_offline_holder_is_revoked_only_after_60_s_then_at_once(rig):
    granted_to_agv2(rig)
    rig.feed(connection_message("OFFLINE", serial="agv2"))
    rig.clock.advance(30)
    status, body = command(rig, "cluster_revoke")
    assert status == 200  # its last state still lists GRANTED: an online-style revoke, free when it drops it
    assert cluster(rig)["state"] == "revoking"


def test_an_offline_holder_that_no_longer_lists_the_grant(rig):
    granted_to_agv2(rig)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"), header=1)  # restarted: link broken
    feed(rig, "agv2", header=2)  # entry gone on a broken link: unconfirmed, not revocable
    rig.feed(connection_message("OFFLINE", serial="agv2"))
    rig.clock.advance(30)
    status, body = command(rig, "cluster_revoke")
    assert status == 409 and "60" in body["error"]
    rig.clock.advance(contract.OFFLINE_REVOKE_S)
    assert command(rig, "cluster_revoke") == (200, {"ok": True})
    assert cluster(rig)["state"] == "free"
    rig.feed(connection_message("ONLINE", serial="agv2"))
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))  # back, with the grant from its file (13.6)
    assert answers(rig, "agv2")[-1] == ("agv2", HOME_BOUND, "REVOKED") and cluster(rig)["holder"] is None


# -- conflicts and restarts (13.9) ------------------------------------------------------------------------------------
def test_two_agvs_listing_granted_stop_everything_until_one_drops_it(rig):
    granted_to_agv2(rig)
    feed(rig, "agv1", entry(OTHER, "GRANTED"))
    snap = cluster(rig)
    assert snap["state"] == "conflict" and "agv1" in snap["conflict"]
    assert "ZONE_CONFLICT" in reasons(rig, "agv1") and "ZONE_CONFLICT" in reasons(rig, "agv2")
    before = len(answers(rig))
    rig.clock.advance(1)
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    feed(rig, "agv1", entry(OTHER, "GRANTED"))
    assert len(answers(rig)) == before
    feed(rig, "agv1")
    assert cluster(rig)["state"] == "held" and "ZONE_CONFLICT" not in reasons(rig, "agv1")


def test_the_holder_survives_a_station_restart_and_an_empty_entry_is_unconfirmed(tmp_path):
    first = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    first.feed(connect(first))
    feed(first, "agv1")
    granted_to_agv2(first)
    first.close()
    saved = json.loads((tmp_path / "state" / "traffic.json").read_text(encoding="utf-8"))
    assert saved["holder"] == "agv2" and saved["request_id"] == HOME_BOUND
    second = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=split)
    try:
        second.feed(connect(second))
        assert cluster(second)["holder"] == "agv2" and cluster(second)["starting"]
        broken = [e for e in second.log_events() if e["event"] == "cluster_link_broken"]
        assert [(e["holder"], e["why"]) for e in broken] == [("agv2", "station restarted")]
        feed(second, "agv2")
        assert cluster(second)["state"] == "unconfirmed"
    finally:
        second.close()


def test_after_a_restart_an_agv_listing_granted_is_the_holder(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    try:
        rig.feed(connect(rig))
        feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
        assert cluster(rig)["holder"] == "agv2" and cluster(rig)["request_id"] == HOME_BOUND
        feed(rig, "agv2")  # the link has been unbroken since the station saw it holding
        assert cluster(rig)["state"] == "free"
    finally:
        rig.close()


def test_no_grant_at_start_up_until_both_agvs_report_or_3_s(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    try:
        rig.feed(connect(rig))
        feed(rig, "agv2", entry(HOME_BOUND))
        assert answers(rig) == [("agv2", HOME_BOUND, "QUEUED")]
        rig.clock.advance(contract.STARTUP_WAIT_S)
        feed(rig, "agv2", entry(HOME_BOUND))
        assert answers(rig)[-1] == ("agv2", HOME_BOUND, "GRANTED")
    finally:
        rig.close()


def test_a_bad_traffic_file_is_kept_aside_and_raises_a_banner(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "traffic.json").write_text("{not json", encoding="utf-8")
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    try:
        assert any("lalu lintas" in b["text"] for b in rig.snapshot()["banners"])
        assert list((tmp_path / "state").glob("traffic.bad-*.json"))
    finally:
        rig.close()


# -- Z1 (section 12) --------------------------------------------------------------------------------------------------
def press(rig, machine, rise=1):
    rig.feed(press_event(machine, "A", rise=rise))
    return rig.station.calls.open_for(machine)


def test_z1_holds_the_other_agv_from_the_send_until_4_s_after_att(rig):
    call = press(rig, "MRU1")  # agv1's
    assert call.order_id and "Z1_HELD" in reasons(rig, "agv2")  # sent, not yet shown (review B)
    o = call.order_id
    feed(rig, "agv1", doc=trip_doc("TO_PICKUP", o))
    assert "Z1_HELD" in reasons(rig, "agv2")
    feed(rig, "agv1", doc=trip_doc("AT_PICKUP", o))
    assert "Z1_HELD" in reasons(rig, "agv2")
    feed(rig, "agv1", doc=trip_doc("TO_MACHINE", o))
    rig.clock.advance(contract.Z1_SETTLE_S - 0.5)
    feed(rig, "agv2")
    assert "Z1_HELD" in reasons(rig, "agv2")
    rig.clock.advance(0.5)
    feed(rig, "agv2")
    assert "Z1_HELD" not in reasons(rig, "agv2") and "Z1_HELD" not in reasons(rig, "agv1")


def test_an_order_sent_to_agv1_stops_a_second_order_to_agv2_in_the_same_tick(rig):
    rig.feed(press_event("MRU1", "A", t=1000.0), press_event("MRU3", "A", t=1000.1, rise=2))
    assert [o["serialNumber"] for o in rig.link.orders()] == ["agv1"]


def aborted_before_att(order_id):
    doc = trip_doc("Aborted", order_id)
    doc["actionStates"] = [dict(a, actionStatus="FAILED") for a in doc["actionStates"]]
    doc["lastNodeId"], doc["lastNodeSequenceId"] = "HOME-N", 0
    return doc


def test_a_trip_ended_before_att_holds_z1_until_an_operator_clears_it(rig):
    o = press(rig, "MRU1").order_id
    feed(rig, "agv1", doc=trip_doc("TO_PICKUP", o))
    feed(rig, "agv1", doc=aborted_before_att(o))
    z1 = {row["serial"]: row for row in cluster(rig)["z1"]}["agv1"]
    assert z1["held"] and z1["operator"] and "Z1_HELD" in reasons(rig, "agv2")
    rig.clock.advance(600)
    feed(rig, "agv1", doc=aborted_before_att(o))
    assert "Z1_HELD" in reasons(rig, "agv2")  # time never clears it
    assert command(rig, "z1_clear", "agv1") == (200, {"ok": True})
    feed(rig, "agv1", doc=aborted_before_att(o))  # the same state does not raise it again
    assert "Z1_HELD" not in reasons(rig, "agv2")
    assert command(rig, "z1_clear", "agv1")[0] == 409


def test_a_z1_operator_hold_survives_a_station_restart(tmp_path):
    first = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    first.feed(connect(first))
    feed(first, "agv1")
    feed(first, "agv2")
    o = press(first, "MRU1").order_id
    feed(first, "agv1", doc=trip_doc("TO_PICKUP", o))
    feed(first, "agv1", doc=aborted_before_att(o))
    first.close()
    second = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=split)
    try:
        second.feed(connect(second))
        assert "Z1_HELD" in reasons(second, "agv2")
    finally:
        second.close()


def test_a_restart_mid_order_before_att_holds_z1(rig):
    o = press(rig, "MRU1").order_id
    feed(rig, "agv1", doc=trip_doc("TO_PICKUP", o))
    feed(rig, "agv1", header=1)  # orderId "" again: it restarted
    hold = {row["serial"]: row for row in cluster(rig)["z1"]}["agv1"]
    assert hold["held"] and hold["operator"] and "restarted" in hold["reason"]


@pytest.mark.parametrize("ending", ["Requeued", "Cancelled"])
def test_a_departure_cancelled_at_home_clears_z1(rig, ending):
    o = press(rig, "MRU1").order_id
    feed(rig, "agv1", doc=trip_doc("TO_PICKUP", o))
    feed(rig, "agv1", doc=trip_doc(ending, o))
    assert "Z1_HELD" not in reasons(rig, "agv2")


def test_a_closed_order_clears_z1(rig):
    o = press(rig, "MRU1").order_id
    feed(rig, "agv1", doc=trip_doc("TO_MACHINE", o))
    feed(rig, "agv1", doc=trip_doc("Closed", o))
    assert "Z1_HELD" not in reasons(rig, "agv2")


def test_z1_is_clear_of_a_switched_off_idle_agv(rig):
    rig.feed(connection_message("OFFLINE", serial="agv1"))
    rig.clock.advance(120)
    feed(rig, "agv2")
    assert "Z1_HELD" not in reasons(rig, "agv2")  # owner flag 1


def test_z1_stays_held_for_an_agv_that_went_quiet_while_leaving(rig):
    o = press(rig, "MRU1").order_id
    feed(rig, "agv1", doc=trip_doc("AT_PICKUP", o))
    rig.feed(connection_message("CONNECTION_BROKEN", serial="agv1"))
    rig.clock.advance(120)
    feed(rig, "agv2")
    assert "Z1_HELD" in reasons(rig, "agv2")


def test_z1_leaving_can_be_forced_free_after_60_s_and_stays_free_for_that_order(rig):
    # Owner, 2026-11-25: the AGV has left but its ATT never reports FINISHED, or it went quiet on its way out.
    o = press(rig, "MRU1").order_id
    feed(rig, "agv1", doc=trip_doc("AT_PICKUP", o))
    z1 = {row["serial"]: row for row in cluster(rig)["z1"]}["agv1"]
    assert z1["kind"] == "leaving" and z1["leaving_s"] == 0
    assert command(rig, "z1_force", "agv1")[0] == 409  # too soon
    rig.feed(connection_message("CONNECTION_BROKEN", serial="agv1"))
    rig.clock.advance(tr.FORCE_AFTER_S)
    feed(rig, "agv2")
    assert command(rig, "z1_force", "agv1") == (200, {"ok": True})
    assert "Z1_HELD" not in reasons(rig, "agv2")
    assert any(e["event"] == "z1_forced_free" and e["order_id"] == o for e in rig.log_events())
    feed(rig, "agv1", doc=trip_doc("AT_PICKUP", o))  # back, still showing that order
    feed(rig, "agv1", doc=aborted_before_att(o))  # and it raises no ended-early hold for it
    assert "Z1_HELD" not in reasons(rig, "agv2")
    assert command(rig, "z1_force", "agv1")[0] == 409


@pytest.mark.parametrize("change,forced", [({}, False), ({"driving": True}, True), ({"operatingMode": "MANUAL"}, True)])
def test_an_agv_loading_at_the_store_holds_z1_but_cannot_be_forced(rig, change, forced):
    """Owner, 2026-12-10: the red line came up after 60 s of normal loading, and offered to let the other AGV go."""
    o = press(rig, "MRU1").order_id
    for _ in range(90):
        feed(rig, "agv1", doc=dict(trip_doc("AT_PICKUP", o), **change))
        feed(rig, "agv2")
        rig.clock.advance(1)
    rig.step()
    z1 = {row["serial"]: row for row in cluster(rig)["z1"]}["agv1"]
    assert z1["held"] and "Z1_HELD" in reasons(rig, "agv2")
    assert (z1["leaving_s"] >= tr.FORCE_AFTER_S) is forced  # what the red line and the button go by
    assert (command(rig, "z1_force", "agv1")[0] == 200) is forced


def test_an_agv_that_goes_silent_while_loading_can_be_forced_60_s_later(rig):
    o = press(rig, "MRU1").order_id
    for _ in range(90):
        feed(rig, "agv1", doc=trip_doc("AT_PICKUP", o))
        rig.clock.advance(1)
    rig.clock.advance(tr.FORCE_AFTER_S - 2)
    assert command(rig, "z1_force", "agv1")[0] == 409
    rig.clock.advance(2)
    assert command(rig, "z1_force", "agv1")[0] == 200


def test_z1_force_is_only_for_leaving(rig):
    assert command(rig, "z1_force", "agv1")[0] == 409  # nothing held
    o = press(rig, "MRU1").order_id
    feed(rig, "agv1", doc=trip_doc("TO_PICKUP", o))
    feed(rig, "agv1", doc=aborted_before_att(o))  # an operator hold: Bebaskan Z1, not force
    rig.clock.advance(tr.FORCE_AFTER_S)
    assert command(rig, "z1_force", "agv1")[0] == 409


def test_a_forced_z1_survives_a_station_restart(tmp_path):
    first = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    first.feed(connect(first))
    feed(first, "agv1")
    feed(first, "agv2")
    o = press(first, "MRU1").order_id
    feed(first, "agv1", doc=trip_doc("AT_PICKUP", o))
    first.clock.advance(tr.FORCE_AFTER_S)  # silent
    assert command(first, "z1_force", "agv1")[0] == 200
    first.close()
    second = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=split)
    try:
        second.feed(connect(second))
        feed(second, "agv1", doc=trip_doc("AT_PICKUP", o))
        feed(second, "agv2")
        assert "Z1_HELD" not in reasons(second, "agv2")
    finally:
        second.close()


# -- 13.10: one AGV still on v1.5 -------------------------------------------------------------------------------------
def test_with_a_v1_5_agv_away_from_home_the_v1_6_agv_is_held(rig):
    rig.feed(connection_message("ONLINE", serial="agv1"))
    feed(rig, "agv1", capable=False)  # no zoneRequests, lastNodeId "": not idle at home
    feed(rig, "agv2", entry(HOME_BOUND))
    assert answers(rig, "agv2")[-1] == ("agv2", HOME_BOUND, "QUEUED")
    assert "OTHER_AGV_NOT_ZONE_CAPABLE" in reasons(rig, "agv2")
    home = dict(idle_doc(), lastNodeId="HOME-N")
    feed(rig, "agv1", doc=home, capable=False)
    rig.clock.advance(1)
    feed(rig, "agv2", entry(HOME_BOUND))
    assert answers(rig, "agv2")[-1] == ("agv2", HOME_BOUND, "GRANTED")
    assert "OTHER_AGV_NOT_ZONE_CAPABLE" not in reasons(rig, "agv2")


def test_with_a_v1_5_agv_the_other_way_round_one_agv_is_out_at_a_time(rig):
    rig.feed(connection_message("ONLINE", serial="agv1"))
    feed(rig, "agv1", doc=dict(idle_doc(), lastNodeId="HOME-N"), capable=False)
    feed(rig, "agv2")  # v1.6, lastNodeId "": away
    assert "OTHER_AGV_NOT_ZONE_CAPABLE" in reasons(rig, "agv1")
    feed(rig, "agv2", doc=dict(idle_doc(), lastNodeId="HOME-N2"))
    assert "OTHER_AGV_NOT_ZONE_CAPABLE" not in reasons(rig, "agv1")


def test_an_offline_v1_5_agv_holds_nobody(rig):
    rig.feed(connection_message("OFFLINE", serial="agv1"))
    feed(rig, "agv1", capable=False)
    feed(rig, "agv2")
    assert "OTHER_AGV_NOT_ZONE_CAPABLE" not in reasons(rig, "agv2")


def test_one_agv_on_v1_5_alone_is_unchanged(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    try:
        rig.feed(connect(rig))
        feed(rig, "agv1", capable=False)
        assert reasons(rig, "agv1") == [] and press(rig, "MRU1").order_id
        assert rig.snapshot()["traffic"]["state"] == "free"
    finally:
        rig.close()


# -- the screen and the API -------------------------------------------------------------------------------------------
def test_the_screen_shows_waiting_for_trolleys_off(rig):
    feed(rig, "agv2", entry(HOME_BOUND))
    parked = dict(idle_doc(), lastNodeId="HOME-N2", orderId="MRU3-20261124T100000")
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"), doc=parked)
    snap = cluster(rig)
    assert snap["home_bound"] and snap["waiting_for_trolleys_off"]


def test_every_traffic_action_is_logged(rig):
    granted_to_agv2(rig)
    command(rig, "cluster_revoke")
    names = [e["event"] for e in rig.log_events()]
    assert "cluster_granted" in names and "traffic_command" in names and "cluster_revoked" in names


def test_an_unknown_agv_is_refused(rig):
    assert command(rig, "z1_clear", "agv9")[0] == 404


def test_an_order_sent_before_a_station_restart_still_holds_z1(tmp_path):
    first = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    first.feed(connect(first))
    feed(first, "agv1")
    feed(first, "agv2")
    assert press(first, "MRU1").order_id
    first.close()
    second = Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=split)
    try:
        second.feed(connect(second))
        assert "Z1_HELD" in reasons(second, "agv2")
    finally:
        second.close()


# -- Hardening plan H1: Z1 across a station restart, before an AGV's first state --------------------------------------
def restarted(tmp_path, before=None):
    """A second station on the first one's saved state, linked, with agv2's state in and agv1 not heard from yet."""
    second = Rig(tmp_path, keep_state=True, before=before, mqtt=True, send_orders=True, edit=split)
    second.feed(connect(second))
    feed(second, "agv2")
    return second


def first_station(tmp_path, *stages):
    """agv1 takes an MRU1 trip and reports `stages`; the station then stops. Returns the orderId."""
    first = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    try:
        first.feed(connect(first))
        feed(first, "agv1")
        feed(first, "agv2")
        o = press(first, "MRU1").order_id
        for stage in stages:
            feed(first, "agv1", doc=trip_doc(stage, o))
        return o
    finally:
        first.close()


def z1_of(rig, serial):
    return {row["serial"]: row for row in cluster(rig)["z1"]}[serial]


def test_an_agv_leaving_home_when_the_station_restarted_holds_z1_while_it_is_silent(tmp_path):
    first_station(tmp_path, "AT_PICKUP")  # accepted, waiting at ATT: in Z1
    second = restarted(tmp_path)
    try:
        assert "Z1_HELD" in reasons(second, "agv2")
        z1 = z1_of(second, "agv1")
        assert z1["kind"] == "unseen" and "it was leaving home" in z1["reason"]
        assert not z1["operator"]  # during the startup wait a state normally settles it
        second.clock.advance(120)  # still silent: Wi-Fi down
        feed(second, "agv2")
        assert "Z1_HELD" in reasons(second, "agv2")  # time never clears it
        assert z1_of(second, "agv1")["operator"]
        assert command(second, "z1_clear", "agv1") == (200, {"ok": True})
        assert "Z1_HELD" not in reasons(second, "agv2")
        assert any(e["event"] == "z1_unseen_hold" and e["serial"] == "agv1" for e in second.log_events())
    finally:
        second.close()


def test_its_first_state_after_the_restart_decides_z1(tmp_path):
    o = first_station(tmp_path, "AT_PICKUP")
    second = restarted(tmp_path)
    try:
        feed(second, "agv1", doc=trip_doc("AT_PICKUP", o))  # still leaving: held as before, now from its state
        assert z1_of(second, "agv1")["kind"] == "leaving"
        feed(second, "agv1", doc=trip_doc("TO_MACHINE", o))  # past ATT
        second.clock.advance(contract.Z1_SETTLE_S)
        feed(second, "agv2")
        assert "Z1_HELD" not in reasons(second, "agv2")
        assert any(e["event"] == "z1_unseen_resolved" for e in second.log_events())
    finally:
        second.close()


def test_an_agv_that_also_restarted_meanwhile_raises_the_restarted_operator_hold(tmp_path):
    """Advisor's gap: its first state has orderId "". Without the saved tracked order, z1() would read it as clear."""
    first_station(tmp_path, "AT_PICKUP")
    second = restarted(tmp_path)
    try:
        feed(second, "agv1", header=1)  # idle, orderId ""
        z1 = z1_of(second, "agv1")
        assert z1["held"] and z1["operator"] and z1["kind"] == "restarted"
        assert "Z1_HELD" in reasons(second, "agv2")
    finally:
        second.close()


def test_an_agv_seen_past_att_with_its_trip_still_open_does_not_hold_z1(tmp_path):
    first_station(tmp_path, "AT_PICKUP", "TO_MACHINE")
    second = restarted(tmp_path)
    try:
        assert "Z1_HELD" not in reasons(second, "agv2")
        assert not z1_of(second, "agv1")["held"]
    finally:
        second.close()


def test_an_idle_agv_with_no_trip_does_not_hold_z1_after_a_restart(tmp_path):
    first = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    first.feed(connect(first))
    feed(first, "agv1")
    feed(first, "agv2")
    first.close()
    second = restarted(tmp_path)  # agv1 switched off overnight
    try:
        assert "Z1_HELD" not in reasons(second, "agv2")
    finally:
        second.close()


def drop_traffic_file(tmp_path):
    (tmp_path / "state" / "traffic.json").unlink()


def strip_tracked(tmp_path):
    path = tmp_path / "state" / "traffic.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    del doc["z1_tracked"]
    path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize("before", [drop_traffic_file, strip_tracked])
def test_with_no_saved_tracking_an_open_trip_still_holds_z1(tmp_path, before):
    """traffic.json missing, or saved before H1: calls.json alone still shows agv1 has a trip it accepted."""
    first_station(tmp_path, "AT_PICKUP")
    second = restarted(tmp_path, before=lambda: before(tmp_path))
    try:
        z1 = z1_of(second, "agv1")
        assert z1["held"] and z1["kind"] == "unseen" and "has trip" in z1["reason"]
        assert not any(e["event"] == "load_bad" for e in second.log_events())
    finally:
        second.close()


def test_a_bad_saved_tracking_entry_is_a_load_problem(tmp_path):
    first_station(tmp_path, "AT_PICKUP")

    def corrupt():
        path = tmp_path / "state" / "traffic.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["z1_tracked"]["agv1"] = ["MRU1-x", None]
        path.write_text(json.dumps(doc), encoding="utf-8")

    second = restarted(tmp_path, before=corrupt)
    try:
        assert any(e["event"] == "load_bad" and "z1_tracked" in e["error"] for e in second.log_events())
        assert z1_of(second, "agv1")["held"]  # calls.json still holds it
    finally:
        second.close()


def test_the_tracked_order_is_saved_only_when_it_changes():
    traffic = tr.Traffic([AGV], 0.0)
    doc = state("agv2", doc=trip_doc("AT_PICKUP", "MRU3-20261124T100000"))
    traffic.on_state("agv2", doc, 1.0, True)
    assert traffic.dirty and traffic.to_dict()["z1_tracked"] == {
        "agv2": ["MRU3-20261124T100000", "RUNNING", True]}
    traffic.dirty = False
    traffic.on_state("agv2", dict(doc, headerId=doc["headerId"] + 1), 2.0, True)
    assert not traffic.dirty  # the same order and ATT: no save at every 1 Hz state
    traffic.on_state("agv2", state("agv2", doc=trip_doc("TO_MACHINE", "MRU3-20261124T100000")), 3.0, True)
    assert traffic.dirty


def test_a_file_saved_with_tracking_loads_in_a_station_that_predates_it():
    """Rollback (ground rule 7): the old _load reads only the keys it knows, so the extra key must not matter."""
    traffic = tr.Traffic([AGV], 0.0)
    traffic.on_state("agv2", state("agv2", doc=trip_doc("AT_PICKUP", "MRU3-20261124T100000")), 1.0, True)
    saved = json.loads(json.dumps(traffic.to_dict()))
    assert tr.Traffic.parse_saved(saved) is saved
    again = tr.Traffic([AGV], 0.0, saved)
    assert again.tracked == {"agv2": ("MRU3-20261124T100000", "RUNNING", True)}
