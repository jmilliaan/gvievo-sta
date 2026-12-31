"""One AGV serves every machine (owner, 2026-12-31; docs/plans/SERVE-ALL-PLAN.md, contract v1.6 section 15).

The made-up split of test_two_agvs.py: MRU1-2 to agv1, MRU3-4 to agv2. agv1 is the one that is down, agv2 the one that
may serve everything."""
import json
import re

import pytest

from helpers import ROOT, load, raw_config
from station import calls as c
from station import config as sc
from station import contract
from station_helpers import connect, connection_message, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event
from test_two_agvs import free, press, sent, split, state_of, topic

GONE = contract.OFFLINE_REVOKE_S + 1


def allow(doc):
    split(doc)
    doc["calling"]["agvs"][1]["can_serve_all"] = True


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True, edit=allow)
    yield instance
    instance.close()


def command(rig, serial):
    result = rig.station._on_command("serve", serial)
    rig.step()
    return result


def say(rig, serial, doc):
    rig.feed(state_message(rig, state_of(serial, doc), topic(serial)))


def idle(rig, *serials):
    for serial in serials:
        say(rig, serial, idle_doc())


def later(rig, seconds, *alive):
    """Time passes; the AGVs named keep sending their free state."""
    for _ in range(int(seconds)):
        rig.clock.advance(1)
        idle(rig, *alive)


def off_row(rig):
    rig.step()
    return rig.snapshot()["serving"]["off"][0]


def on_trip(rig, machine="MRU1", stage="TO_MACHINE", zones=()):
    """agv1 on a trip for `machine`."""
    call = press(rig, machine)
    doc = dict(state_of("agv1", trip_doc(stage, call.order_id, machine_n=int(machine[-1]))), zoneRequests=[
        {"requestId": f"{call.order_id}:CLUSTER:{n}", "requestType": "ACCESS", "zoneId": contract.ZONE_ID,
         "zoneSetId": contract.ZONE_SET_ID, "requestStatus": status} for n, status in zones])
    rig.feed(state_message(rig, doc, topic("agv1")))
    return call, doc


# -- the split ---------------------------------------------------------------
def test_normal_until_someone_chooses(rig):
    free(rig, "agv1", "agv2")
    assert rig.snapshot()["serving"] == {"serve_all": None, "off": [], "choices": [
        {"serial": "agv1", "allowed": False}, {"serial": "agv2", "allowed": True}]}
    assert press(rig, "MRU1").agv == "agv1"


def test_every_machine_goes_to_the_chosen_agv_and_none_to_the_other(rig):
    free(rig, "agv1", "agv2")
    assert command(rig, "agv2") == (200, {"ok": True, "serve_all": "agv2", "released": ["agv1"]})
    call = press(rig, "MRU1")
    assert call.agv == "agv2" and sent(rig, "agv1") == []
    order = sent(rig, "agv2")[0]
    assert order["serialNumber"] == "agv2" and order["nodes"][0]["nodeId"] == order["nodes"][-1]["nodeId"] == "HOME-N2"
    rows = {row["serial"]: row for row in rig.snapshot()["agvs"]}
    assert "NOT_SERVING" in rows["agv1"]["not_free_reasons"] and not rows["agv1"]["free"]
    assert {row["agv"] for row in rig.snapshot()["machines"].values()} == {"agv2"}


def test_machines_of_both_splits_pair_now(rig):
    rig.cc.pair_wait_s = 60
    free(rig, "agv1", "agv2")
    command(rig, "agv2")
    a, b = press(rig, "MRU1"), press(rig, "MRU3", rise=2)
    assert a.order_id == b.order_id and a.order_id.startswith("MRU1+MRU3-") and a.agv == "agv2"


def test_waiting_calls_move_and_keep_their_place(rig):
    free(rig, "agv2")  # agv1 never seen: its call has no order
    waiting = press(rig, "MRU1")
    assert waiting.agv is None and sent(rig, "agv2") == []
    command(rig, "agv2")
    assert waiting.agv == "agv2" and len(sent(rig, "agv2")) == 1


def test_agv1_can_be_the_one_that_serves_them_all(tmp_path):
    def both(doc):
        allow(doc)
        doc["calling"]["agvs"][0]["can_serve_all"] = True
    rig = Rig(tmp_path, mqtt=True, send_orders=True, edit=both)
    try:
        free(rig, "agv1", "agv2")
        assert command(rig, "agv1")[0] == 200
        assert set(rig.station.owner.values()) == {"agv1"} and not rig.station.serves["agv2"]
        assert press(rig, "MRU3").agv == "agv1"  # agv2's in this rig
        assert len(sent(rig, "agv1")) == 1 and sent(rig, "agv2") == []
    finally:
        rig.close()


def test_an_agv_that_is_not_allowed_is_refused(rig):
    free(rig, "agv1", "agv2")
    assert command(rig, "agv1") == (409, {"ok": False, "error": "locked"})
    assert command(rig, "agv9")[0] == 404
    assert rig.station.calls.serve_all is None and press(rig, "MRU3").agv == "agv2"


def test_one_agv_has_nothing_to_choose(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    try:
        assert rig.snapshot()["serving"] is None and command(rig, "agv1")[0] == 409
    finally:
        rig.close()


# -- a trip under way ----------------------------------------------------------
def test_an_agv_in_contact_finishes_its_trip(rig):
    free(rig, "agv1", "agv2")
    call, _doc = on_trip(rig)
    assert command(rig, "agv2")[1]["released"] == []
    assert off_row(rig)["presence"] == "trip" and off_row(rig)["machines"] == ["MRU1"]
    assert call.state == c.TO_MACHINE and call.agv == "agv1"
    say(rig, "agv1", trip_doc("Closed", call.order_id, machine_n=1))
    assert call.state == c.CLOSED
    assert press(rig, "MRU1", rise=2).agv == "agv2"  # the next one is agv2's


def test_a_short_silence_closes_nothing(rig):
    """It may be driving behind a Wi-Fi gap: contract 13.8 asks for 60 s."""
    free(rig, "agv1", "agv2")
    call, _doc = on_trip(rig, stage="TO_PICKUP")
    later(rig, 10, "agv2")
    assert command(rig, "agv2")[1]["released"] == []
    row = off_row(rig)
    assert row["presence"] == "wait" and 0 < row["wait_s"] <= 50 and row["blocks"] == ["z1"]
    assert call.state == c.TO_PICKUP
    press(rig, "MRU3")
    assert sent(rig, "agv2") == []  # Z1 is still held for it
    later(rig, GONE, "agv2")
    assert call.state == c.TO_PICKUP and off_row(rig)["presence"] == "gone"  # never by itself: a person confirms
    assert command(rig, "agv2")[1]["released"] == ["agv1"]
    assert call.state == c.ABORTED and off_row(rig)["blocks"] == [] and len(sent(rig, "agv2")) == 1


def test_a_dead_agvs_calls_close_and_the_machine_can_call_again(rig):
    free(rig, "agv1", "agv2")
    call, _doc = on_trip(rig)
    later(rig, GONE, "agv2")
    command(rig, "agv2")
    assert call.state == c.ABORTED and call.agv == "agv1"
    assert "AGV1 tidak melayani lagi: panggilan MRU1 ditutup" in rig.snapshot()["banners"][0]["text"]
    again = press(rig, "MRU1", rise=2)
    assert again is not call and again.agv == "agv2"


def test_a_pair_closes_with_one_banner(rig):
    rig.cc.pair_wait_s = 60
    free(rig, "agv1", "agv2")
    a, b = press(rig, "MRU1"), press(rig, "MRU2", rise=2)
    a.state = b.state = c.TO_MACHINE
    a.shown = b.shown = True
    later(rig, GONE, "agv2")
    command(rig, "agv2")
    assert (a.state, b.state) == (c.ABORTED, c.ABORTED) and len(rig.snapshot()["banners"]) == 1


def test_a_silent_agv_that_comes_back_on_its_trip_is_followed_again(rig):
    free(rig, "agv1", "agv2")
    call, doc = on_trip(rig)
    later(rig, GONE, "agv2")
    command(rig, "agv2")
    rig.feed(state_message(rig, doc, topic("agv1")))
    adopted = rig.station.calls.open_for("MRU1")
    assert adopted.adopted and adopted.agv == "agv1" and off_row(rig)["presence"] == "trip"


# -- an order sent and not shown -------------------------------------------------
def test_an_order_not_shown_is_resent_no_more_and_moves_after_the_agvs_window(rig):
    free(rig, "agv1", "agv2")
    call = press(rig, "MRU1")
    first = call.order_id
    assert len(sent(rig, "agv1")) == 1
    command(rig, "agv2")
    later(rig, 5, "agv1", "agv2")
    assert call.order_id == first and len(sent(rig, "agv1")) == 1 and sent(rig, "agv2") == []
    later(rig, 3, "agv1", "agv2")
    assert call.agv == "agv2" and call.order_id != first and len(sent(rig, "agv2")) == 1


def test_an_order_the_agv_does_take_in_that_window_stays_with_it(rig):
    free(rig, "agv1", "agv2")
    call = press(rig, "MRU1")
    command(rig, "agv2")
    say(rig, "agv1", trip_doc("TO_PICKUP", call.order_id, machine_n=1))
    later(rig, 8, "agv2")
    assert call.agv == "agv1" and call.state == c.TO_PICKUP and sent(rig, "agv2") == []


def test_an_order_out_to_a_silent_agv_waits_for_a_person(rig):
    """It may have taken the order and gone quiet (contract section 12, review B)."""
    free(rig, "agv1", "agv2")
    call = press(rig, "MRU1")
    later(rig, 20, "agv2")
    command(rig, "agv2")
    later(rig, 20, "agv2")
    assert call.agv == "agv1" and sent(rig, "agv2") == []
    later(rig, 30, "agv2")
    command(rig, "agv2")
    assert call.agv == "agv2" and call.state == c.QUEUED and len(sent(rig, "agv2")) == 1


def test_a_call_refused_by_the_other_agv_gets_a_new_chance(rig):
    free(rig, "agv1", "agv2")
    call = press(rig, "MRU1")
    rig.station.calls.stop_sending(call, "NO_ROUTE", "x")
    command(rig, "agv2")
    later(rig, 8, "agv1", "agv2")
    assert call.agv == "agv2" and call.send_stop is None and rig.snapshot()["banners"] == []


# -- traffic ---------------------------------------------------------------------
def test_a_dead_holder_of_cluster_no_longer_blocks_and_is_told_so_when_it_is_back(rig):
    free(rig, "agv1", "agv2")
    call, doc = on_trip(rig, zones=[(1, "GRANTED")])
    assert rig.station.traffic.holder == "agv1"
    later(rig, GONE, "agv2")
    command(rig, "agv2")
    assert rig.station.traffic.holder is None and rig.snapshot()["traffic"]["state"] == "free"
    before = len(rig.link.published)
    rig.feed(state_message(rig, doc, topic("agv1")))
    answers = [p["responses"] for s, t, p in rig.link.published[before:] if (s, t) == ("agv1", "responses")]
    assert answers == [[{"requestId": f"{call.order_id}:CLUSTER:1", "grantType": "REVOKED"}]]
    assert rig.station.traffic.holder is None and rig.station.traffic.conflict is None


def test_an_agv_parked_at_home_with_its_trolleys_on_lets_go_of_cluster(rig):
    free(rig, "agv1", "agv2")
    call, _doc = on_trip(rig, zones=[(2, "GRANTED")])
    home = state_of("agv1", trip_doc("Closed", call.order_id, machine_n=1))
    home["zoneRequests"] = [{"requestId": f"{call.order_id}:CLUSTER:2", "requestType": "ACCESS",
                             "zoneId": contract.ZONE_ID, "zoneSetId": contract.ZONE_SET_ID, "requestStatus": "GRANTED"}]
    rig.feed(state_message(rig, home, topic("agv1")))
    assert rig.station.traffic.holder == "agv1"
    assert command(rig, "agv2")[1]["released"] == ["agv1"] and rig.station.traffic.holder is None


def test_a_trip_that_ended_before_att_no_longer_holds_z1(rig):
    free(rig, "agv1", "agv2")
    call, _doc = on_trip(rig, stage="TO_PICKUP")
    ended = idle_doc()
    ended["orderId"] = ""
    say(rig, "agv1", ended)  # restarted mid-order: an operator hold
    press(rig, "MRU3")
    assert "agv1" in rig.station.traffic.z1_holds and sent(rig, "agv2") == []
    command(rig, "agv2")
    assert rig.station.traffic.z1_holds == {} and len(sent(rig, "agv2")) == 1
    idle(rig, "agv1")
    assert rig.station.traffic.z1_holds == {}


def test_an_agv_that_is_starting_counts_as_silent(rig):
    free(rig, "agv1", "agv2")
    on_trip(rig, stage="TO_PICKUP")
    say(rig, "agv1", dict(idle_doc(), operatingMode="STARTUP"))
    command(rig, "agv2")
    assert off_row(rig)["presence"] == "wait"


def test_no_broker_means_nobody_is_known_to_be_gone(rig):
    free(rig, "agv1", "agv2")
    on_trip(rig)
    rig.link.is_connected = False
    rig.feed(("mqtt_disconnected", "x"))
    rig.clock.advance(GONE)
    command(rig, "agv2")
    row = off_row(rig)
    assert row["presence"] == "wait" and row["wait_s"] is None and row["machines"] == ["MRU1"]
    rig.link.is_connected = True
    rig.feed(("mqtt_connected",))
    assert off_row(rig)["presence"] == "wait"  # its silence is counted from the reconnect


# -- back to normal, restart -------------------------------------------------------
def test_back_to_normal(rig):
    free(rig, "agv1", "agv2")
    command(rig, "agv2")
    first = press(rig, "MRU1")
    say(rig, "agv2", trip_doc("TO_MACHINE", first.order_id, machine_n=1))
    later_call = press(rig, "MRU2", rise=2)
    assert later_call.agv is None
    assert command(rig, None) == (200, {"ok": True, "serve_all": None, "released": []})
    assert first.agv == "agv2" and first.state == c.TO_MACHINE  # its trip goes on
    later(rig, 5, "agv1")
    assert later_call.agv == "agv1" and len(sent(rig, "agv1")) == 1


def test_a_cancelled_departure_after_normal_goes_to_the_machines_own_agv(rig):
    free(rig, "agv1", "agv2")
    command(rig, "agv2")
    call = press(rig, "MRU1")
    say(rig, "agv2", trip_doc("TO_PICKUP", call.order_id, machine_n=1))
    command(rig, None)
    cancelled = dict(trip_doc("TO_PICKUP", call.order_id, machine_n=1), nodeStates=[], edgeStates=[], errors=[
        {"errorType": "DEPARTURE_CANCELLED", "errorLevel": "WARNING", "errorReferences": [
            {"referenceKey": "orderId", "referenceValue": call.order_id}]}])
    cancelled["lastNodeSequenceId"] = 0
    say(rig, "agv2", cancelled)
    idle(rig, "agv1")
    assert call.agv == "agv1" and call.order_id == sent(rig, "agv1")[0]["orderId"]


def test_no_second_order_while_one_is_out_for_a_machine_it_lost(rig):
    free(rig, "agv1", "agv2")
    command(rig, "agv2")
    press(rig, "MRU1")
    assert len(sent(rig, "agv2")) == 1
    command(rig, None)
    press(rig, "MRU3", rise=2)
    later(rig, 3, "agv1", "agv2")
    assert len(sent(rig, "agv2")) == 1
    later(rig, 5, "agv1", "agv2")
    assert [p["orderId"][:4] for p in sent(rig, "agv1")] == ["MRU1"]
    assert len(sent(rig, "agv2")) == 1  # MRU3 waits for Z1: agv1 has an order out now


def restart(rig, tmp_path, edit=allow):
    rig.close()
    return Rig(tmp_path, keep_state=True, mqtt=True, send_orders=True, edit=edit)


def test_the_choice_and_the_release_survive_a_restart(rig, tmp_path):
    free(rig, "agv1", "agv2")
    on_trip(rig, stage="TO_PICKUP", zones=[(1, "GRANTED")])
    later(rig, GONE, "agv2")
    command(rig, "agv2")
    again = restart(rig, tmp_path)
    try:
        assert again.station.calls.serve_all == "agv2"
        again.clock.advance(contract.STARTUP_WAIT_S + 1)
        free(again, "agv2")
        call = press(again, "MRU1")
        assert call.agv == "agv2" and len(sent(again, "agv2")) == 1  # nothing of agv1 holds it back
    finally:
        again.close()


def test_an_unshown_order_from_before_a_restart_is_not_sent_twice(rig, tmp_path):
    free(rig, "agv1", "agv2")
    call = press(rig, "MRU1")
    command(rig, "agv2")
    again = restart(rig, tmp_path)
    try:
        free(again, "agv1", "agv2")
        later(again, 4, "agv1", "agv2")
        assert sent(again, "agv1") == [] and sent(again, "agv2") == []
        later(again, 4, "agv1", "agv2")
        assert [p["orderId"][:4] for p in sent(again, "agv2")] == ["MRU1"] and call.machine == "MRU1"
    finally:
        again.close()


def test_a_saved_choice_the_config_no_longer_allows_falls_back_to_normal(rig, tmp_path):
    command(rig, "agv2")
    again = restart(rig, tmp_path, edit=split)
    try:
        assert again.station.calls.serve_all is None and again.station.owner["MRU1"] == "agv1"
        assert "kembali normal" in again.snapshot()["banners"][0]["text"]
    finally:
        again.close()


def test_a_list_saved_before_the_switch_existed_is_normal():
    doc = c.CallList().to_dict()
    del doc["serve_all"]
    assert c.CallList.from_dict(doc).serve_all is None


def test_the_records_name_the_agv_that_served(rig):
    command(rig, "agv2")
    assert rig.station.records.owner["MRU1"] == "agv2"


# -- config ------------------------------------------------------------------------
def test_can_serve_all_must_be_true_or_false(tmp_path):
    doc = raw_config(tmp_path)
    doc["calling"]["agvs"][0]["can_serve_all"] = "yes"
    with pytest.raises(sc.ConfigError, match="can_serve_all"):
        sc.parse(load(tmp_path, doc), ROOT)


def test_the_committed_config_lets_either_agv_serve_everything():
    """agv1 since its profile runs all four groups (gvievo-main, 2026-12-31). Its first ROW3 and STU runs are supervised."""
    agvs = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))["calling"]["agvs"]
    assert {agv["serial"]: agv["can_serve_all"] for agv in agvs} == {"agv1": True, "agv2": True}


def test_the_reason_has_words_on_the_page():
    assert re.search(r"NOT_SERVING: \"", (ROOT / "web" / "index.html").read_text(encoding="utf-8"))
