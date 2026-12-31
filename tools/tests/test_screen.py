"""S2: the page's own logic, run in a headless browser against fixed `calling` values.

One browser run renders every case, and the results are read back. Two tests also go through the real page and
server. It reads what the page says. Whether it is readable from a distance is for a person at the screen.
"""
import copy
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from helpers import ROOT, dump_dom, find_browser

pytestmark = pytest.mark.skipif(find_browser() is None, reason="no Chrome or Edge on this PC")

MACHINE = {"led_intent": "off", "led_desired": False, "led_read": False, "led_state": "writes_off", "led_cycles": 0,
           "module_online": True, "stuck": None, "ignored": 0, "note": ""}
AGV = {"serial": "agv1", "link": "fresh", "link_reason": "", "connection": "ONLINE", "confirmed": True,
       "state_age_s": 0.4, "operating_mode": "AUTOMATIC", "free": True, "not_free_reasons": [], "order_id": "",
       "last_node_id": "", "driving": False, "trolley": "none", "field_violation": False,
       "emergency_stop": "NONE", "errors": [], "supply_v": 49.1, "supply_reason": "ok"}
BASE = {
    "enabled": True, "flags": {"mqtt": True, "send_orders": True, "led_writes": False}, "agvs": [AGV],
    "current": None, "trip": [], "queue": [], "recent": [], "banners": [], "alerts": [],
    "machines": {f"MRU{n}": MACHINE for n in range(1, 5)},
    "supply_limits": {"warn_low_v": 48.0, "trip_low_v": 46.0},
}
CALL = {"seq": 17, "machine": "MRU3", "type": "C", "state": "AT_PICKUP", "agv": "agv1",
        "order_id": "MRU3-20261105T081530", "cancelling": False, "adopted": False, "send_stop": None, "requeues": 0,
        "note": "", "pressed_at": "", "ignored": 0, "pair": []}
PAIR_ID = "MRU1+MRU3-20261111T081530"


def pair_case(near_state, far_state):
    near = dict(CALL, seq=21, machine="MRU1", type="A", state=near_state, order_id=PAIR_ID, pair=["MRU3"])
    far = dict(CALL, seq=20, machine="MRU3", type="C", state=far_state, order_id=PAIR_ID, pair=["MRU1"])
    current = far if near_state == "AWAY" else near
    return case(current=current, trip=[near, far])


def case(agv=None, current=None, queue=None, **others):
    doc = copy.deepcopy(BASE)
    doc["agvs"][0].update(agv or {})
    if current is not None:
        doc["current"] = dict(CALL, **current)
    doc["queue"] = [dict(CALL, state="QUEUED", **q) for q in (queue or [])]
    doc.update(others)
    return doc


def reasons_case(*reasons):
    return case(agv={"not_free_reasons": list(reasons), "free": False}, queue=[{}])


CASES = {
    "ok": case(),
    "mqtt_off": case(agv={"link": "mqtt_off", "state_age_s": None, "connection": None},
                     current={"state": "QUEUED"}, flags={"mqtt": False, "send_orders": False, "led_writes": False}),
    "broker_down": case(agv={"link": "broker_down", "link_reason": "bad credentials"}, current={}),
    "not_online": case(agv={"link": "no_state", "connection": "CONNECTION_BROKEN"}, current={}),
    "stale": case(agv={"link": "stale", "state_age_s": 7.5}, current={}),
    "idle_lost": case(agv={"link": "stale", "state_age_s": 12.0}),
    "lost_minutes": case(agv={"link": "stale", "connection": "CONNECTION_BROKEN", "state_age_s": 245.4}, current={}),
    "lost_hours": case(agv={"link": "stale", "connection": "CONNECTION_BROKEN", "state_age_s": 7384.0}, current={}),
    "lost_no_state_yet": case(agv={"link": "no_state", "connection": "CONNECTION_BROKEN", "state_age_s": None}, current={}),
    "broker_lost_minutes": case(agv={"link": "broker_down", "link_reason": "", "state_age_s": 65.0}, current={}),
    "startup": case(agv={"operating_mode": "STARTUP"}, current={}),
    "manual": case(agv={"operating_mode": "MANUAL"}, current={}),
    "waiting": case(agv={"link": "no_state", "state_age_s": None, "connection": "ONLINE", "confirmed": False}, current={}),
    "offline_module": case(machines={f"MRU{n}": dict(MACHINE, module_online=False, led_read=None) for n in range(1, 5)}),
    "hold": case(current={"state": "TO_MACHINE"}, agv={"field_violation": True, "errors": [
        {"type": "AGV_HOLD", "level": "WARNING", "refs": {"holdCause": ["field"]}, "text": ""}]}),
    "fault": case(current={"state": "TO_MACHINE"}, agv={"errors": [
        {"type": "AGV_FAULT", "level": "CRITICAL", "refs": {"code": ["12"]}, "text": ""}]}),
    "trolley_unknown": case(agv={"trolley": "unknown"}),
    "flags_off": case(flags={"mqtt": True, "send_orders": False, "led_writes": False}, queue=[{}]),
    "banner_red": case(banners=[{"id": 1, "kind": "aborted", "seq": 2, "text": "MRU2 trip aborted at ATT.", "raised_at": ""}]),
    "alert_red": case(alerts=["daftar panggilan tidak tersimpan"]),
    "send_stop": case(queue=[{"send_stop": "NO_ROUTE_TO_TARGET x"}, {"seq": 18, "machine": "MRU1", "type": "A"}]),
    "cancelling": case(queue=[{"cancelling": True}]),
    "dead": {"core": "dead"},
    "at_pickup": case(current={"state": "AT_PICKUP"}),
    "to_pickup": case(current={"state": "TO_PICKUP"}),
    "to_machine": case(current={"state": "TO_MACHINE"}),
    "adopted": case(current={"state": "TO_MACHINE", "type": None, "adopted": True}),
    "adopted_unknown": case(current={"state": "TO_MACHINE", "type": None, "machine": None, "adopted": True}),
    "start_refused": case(current={"state": "AT_PICKUP"}, agv={"errors": [
        {"type": "START_REFUSED", "level": "WARNING", "refs": {"reason": ["NO_TROLLEY"]}, "text": ""}]}),
    "estop": case(current={"state": "TO_MACHINE"}, agv={"emergency_stop": "MANUAL"}),
    "estop_hold": case(current={"state": "TURNING"}, agv={"emergency_stop": "MANUAL", "errors": [
        {"type": "AGV_HOLD", "level": "WARNING", "refs": {"holdCause": ["estop"]}, "text": ""}]}),
    "chain_hold": case(current={"state": "TO_MACHINE"}, agv={"errors": [
        {"type": "AGV_HOLD", "level": "WARNING", "refs": {"holdCause": ["chain"]}, "text": ""}]}),
    "zone_release_lost": case(agv={"errors": [
        {"type": "ZONE_RELEASE_LOST", "level": "CRITICAL", "refs": {"requestId": ["O:CLUSTER:1"]}, "text": ""}]}),
    "zone_rejected": case(agv={"errors": [
        {"type": "ZONE_REQUEST_REJECTED", "level": "WARNING", "refs": {"requestId": ["O:CLUSTER:1"]}, "text": ""}]}),
    "torque": reasons_case("NOT_READY", "TORQUE_TIMEOUT"),
    "prerequisite": reasons_case("NOT_READY", "PREREQUISITE"),
    "localization": reasons_case("NOT_READY", "LOCALIZATION_NOT_READY"),
    "tape": reasons_case("NOT_READY", "TAPE_NOT_SEEN"),
    "unknown_reason": reasons_case("NOT_READY", "SOME_NEW_REASON"),
    "past_queued": case(current={"state": "AT_RELEASE"}),
    "two_waiting": case(agv={"not_free_reasons": ["STATE_STALE"], "free": False},
                        queue=[{}, {"seq": 18, "machine": "MRU1", "type": "A"}]),
    "not_ready_alone": case(agv={"not_free_reasons": ["NOT_READY"], "free": False}),
    "pair_pickup": pair_case("AT_PICKUP", "AT_PICKUP"),
    "pair_pickup_ef": case(current=dict(CALL, seq=21, machine="MRU1", type="F", order_id=PAIR_ID, pair=["MRU3"]),
                           trip=[dict(CALL, seq=21, machine="MRU1", type="F", order_id=PAIR_ID, pair=["MRU3"]),
                                 dict(CALL, seq=20, machine="MRU3", type="G", order_id=PAIR_ID, pair=["MRU1"])],
                           queue=[{"seq": 22, "machine": "MRU2", "type": "E"}, {"seq": 23, "machine": "MRU4", "type": "A"}]),
    "pair_near_release": pair_case("AT_RELEASE", "TO_MACHINE"),
    "pair_far_release": pair_case("AWAY", "AT_RELEASE"),
    "pair_far_take": pair_case("AWAY", "AT_ATTACH"),
    "pair_near_take": pair_case("AT_ATTACH", "RETURNING"),
    "pair_waiting": case(queue=[{"pair_wait_until": "08:21"}]),
}


def two_agvs_case(agv2=None, current1=None, queue=None):
    """Two AGVs: each row carries its own current call and trip (plan section 18)."""
    doc = case(queue=queue)
    first = dict(doc["agvs"][0], current=None, trip=[])
    if current1:
        first["current"] = dict(CALL, **current1)
        first["trip"] = [first["current"]]
        doc["current"], doc["trip"] = first["current"], first["trip"]
    second = dict(AGV, serial="agv2", current=None, trip=[], **(agv2 or {}))
    doc["agvs"] = [first, second]
    return doc


CASES.update({
    "two_agvs": two_agvs_case(agv2={"link": "stale", "state_age_s": 9.0},
                              current1={"machine": "MRU1", "state": "TO_MACHINE"}),
    "two_agvs_queue": two_agvs_case(agv2={"not_free_reasons": ["STATE_STALE"], "free": False}, queue=[
        {"seq": 30, "machine": "MRU3", "owner": "agv2", "send_stop": "NO_ROUTE_TO_TARGET x"},
        {"seq": 31, "machine": "MRU4", "owner": "agv2"},
        {"seq": 32, "machine": "MRU1", "owner": "agv1"}]),
    "one_agv_again": case(),  # after the two-AGV cases: the second panel is gone again
})


def traffic(**changes):
    """The traffic block of contract v1.6 (station/traffic.py snapshot)."""
    block = {"state": "free", "holder": None, "request_id": None, "home_bound": False,
             "waiting_for_trolleys_off": False, "holder_offline_s": 0.0, "conflict": None, "starting": False,
             "revoking_s": None, "force_after_s": 60.0,
             "queue": [], "z1": [{"held": False, "reason": "", "operator": False, "kind": "", "serial": s,
                                  "leaving_s": None}
                                 for s in ("agv1", "agv2")],
             "agvs": [{"serial": s, "zone_capable": True, "mixed_hold": None} for s in ("agv1", "agv2")]}
    block.update(changes)
    return block


def traffic_case(**changes):
    return dict(two_agvs_case(), traffic=traffic(**changes))


CASES.update({
    "traffic_free": traffic_case(),
    "traffic_held": traffic_case(state="held", holder="agv2", request_id="BTU5-1:CLUSTER:2", home_bound=True,
                                 waiting_for_trolleys_off=True,
                                 queue=[{"serial": "agv1", "request_id": "MRU1-1:CLUSTER:1", "waiting_s": 12.0,
                                         "home_bound": False}]),
    "traffic_offline": traffic_case(state="held", holder="agv2", request_id="BTU5-1:CLUSTER:1",
                                    holder_offline_s=75.0),
    "traffic_revoking": traffic_case(state="revoking", holder="agv2", request_id="BTU5-1:CLUSTER:1",
                                     revoking_s=30.0),
    "traffic_revoking_stuck": traffic_case(state="revoking", holder="agv2", request_id="BTU5-1:CLUSTER:1",
                                           revoking_s=75.0),
    "traffic_revoking_offline_early": traffic_case(state="revoking", holder="agv2", request_id="BTU5-1:CLUSTER:1",
                                                   holder_offline_s=30.0),
    "traffic_revoking_offline": traffic_case(state="revoking", holder="agv2", request_id="BTU5-1:CLUSTER:1",
                                             holder_offline_s=75.0),
    "traffic_unknown": traffic_case(state="unconfirmed", holder="agv2", request_id="BTU5-1:CLUSTER:2", holder_unknown_s=12.0),
    "traffic_unknown_stuck": traffic_case(state="unconfirmed", holder="agv2", request_id="BTU5-1:CLUSTER:2",
                                          holder_unknown_s=75.0),
    "traffic_unconfirmed": traffic_case(state="unconfirmed", holder="agv2", request_id="BTU5-1:CLUSTER:2"),
    "traffic_floor_check": traffic_case(floor_check="traffic.json is missing"),
    "traffic_conflict": traffic_case(state="conflict", conflict="agv1 and agv2 both list CLUSTER as GRANTED"),
    "traffic_z1": traffic_case(z1=[{"held": True, "reason": "x", "operator": True, "kind": "ended_early",
                                    "serial": "agv1"},
                                   {"held": True, "reason": "y", "operator": False, "kind": "leaving",
                                    "serial": "agv2", "leaving_s": 30.0}]),
    "traffic_z1_stuck": traffic_case(z1=[{"held": True, "reason": "y", "operator": False, "kind": "leaving",
                                          "serial": "agv1", "leaving_s": 75.0},
                                         {"held": True, "reason": "z", "operator": False, "kind": "settling",
                                          "serial": "agv2", "leaving_s": None}]),
    "traffic_mixed": traffic_case(agvs=[{"serial": "agv1", "zone_capable": False, "mixed_hold": None},
                                        {"serial": "agv2", "zone_capable": True, "mixed_hold": "agv1"}]),
    "traffic_reasons": dict(two_agvs_case(agv2={"not_free_reasons": ["Z1_HELD", "OTHER_AGV_NOT_ZONE_CAPABLE"],
                                                "free": False}), traffic=traffic()),
    "never_heard": two_agvs_case(agv2={"link": "no_state", "connection": None, "state_age_s": None}),
    "one_agv_no_traffic_panel": dict(case(), traffic=traffic(z1=[], agvs=[])),
})


def power_case(agv1, agv2):
    """Owner, 2026-12-03: each AGV's drive voltage at the right of the traffic title."""
    doc = traffic_case()
    doc["agvs"][0].update(agv1)
    doc["agvs"][1].update(agv2)
    return doc


CASES.update({
    "power_ok_and_low": power_case({"supply_v": 49.14}, {"supply_v": 47.6}),
    "power_trip_and_absent": power_case({"supply_v": 45.8}, {"supply_v": None, "supply_reason": "absent"}),
    "power_driving_and_link": power_case({"supply_v": 45.8, "driving": True},
                                         {"supply_v": None, "supply_reason": "link", "link": "stale",
                                          "state_age_s": 9.0}),
    "power_bad_value": power_case({"supply_v": None, "supply_reason": "bad"}, {}),
    "power_changed_only": power_case({"supply_v": 49.0}, {"supply_v": 47.6}),  # same traffic as power_ok_and_low
    "recent": case(recent=[
        dict(CALL, seq=9, machine="BTU5", type="E", state="CLOSED", pressed_at="2026-12-08T08:10:05"),
        dict(CALL, seq=8, machine="MRU2", type="A", state="ABORTED", pressed_at="2026-12-08T08:01:00"),
        dict(CALL, seq=7, machine="MRU4", type="F", state="CANCELLED", agv=None, pressed_at="2026-12-08T07:55:30")]),
})


def lost_case(age, trip=False, calls=None, z1=False, agv=None, **changes):
    """agv2 out of contact for `age` seconds; `changes` go to the traffic block."""
    doc = dict(two_agvs_case(queue=calls), traffic=traffic(**changes))
    doc["agvs"][1].update({"link": "stale", "connection": "CONNECTION_BROKEN", "state_age_s": age, "supply_v": None,
                           "supply_reason": "link", "free": False, "not_free_reasons": ["CONNECTION_NOT_ONLINE"]}, **(agv or {}))
    if trip:
        call = dict(CALL, machine="STU7", state="TO_MACHINE", agv="agv2")
        doc["agvs"][1].update(current=call, trip=[call])
    if z1:
        doc["traffic"]["z1"][1].update(held=True, kind="leaving", leaving_s=age)
    return doc


HOLDS = {"state": "held", "holder": "agv2", "request_id": "STU7-1:CLUSTER:1"}
WAITS = {"queue": [{"serial": "agv2", "request_id": "STU7-1:CLUSTER:2", "waiting_s": 5.0, "home_bound": True}]}
FAULT = {"errors": [{"type": "AGV_FAULT", "level": "CRITICAL", "refs": {}, "text": ""}]}
FIELD = {"errors": [{"type": "AGV_HOLD", "level": "WARNING", "refs": {"holdCause": ["field"]}, "text": ""}]}
CALLS_AGV2 = [{"seq": 40, "machine": "STU8", "owner": "agv2"}]
LOST = {  # name: (calling data, red)
    "lost_away_300": (lost_case(300.0, trip=True), False),
    "lost_away_301": (lost_case(301.0, trip=True), True),
    "lost_cluster_60": (lost_case(60.0, trip=True, holder_offline_s=60.0, **HOLDS), False),
    "lost_cluster_61": (lost_case(61.0, trip=True, holder_offline_s=61.0, **HOLDS), True),
    "lost_waits_30": (lost_case(30.0, trip=True, **WAITS), False),
    "lost_waits_31": (lost_case(31.0, trip=True, **WAITS), True),
    "lost_leaving_30": (lost_case(30.0, trip=True, z1=True), False),
    "lost_leaving_31": (lost_case(31.0, trip=True, z1=True), True),
    "lost_idle_all_night": (lost_case(40000.0), False),
    "lost_idle_estop": (lost_case(40000.0, agv={"emergency_stop": "MANUAL", "operating_mode": "STARTUP"}), False),
    "lost_calls_60": (lost_case(60.0, calls=CALLS_AGV2), False),
    "lost_calls_61": (lost_case(61.0, calls=CALLS_AGV2), True),
    "lost_calls_of_the_other": (lost_case(600.0, calls=[dict(CALLS_AGV2[0], owner="agv1")]), False),
    "lost_fault_10": (lost_case(10.0, trip=True, agv=FAULT), False),
    "lost_fault_11": (lost_case(11.0, trip=True, agv=FAULT), True),
    "lost_estop_11": (lost_case(11.0, trip=True, agv={"emergency_stop": "MANUAL"}), True),
    "lost_manual_11": (lost_case(11.0, trip=True, agv={"operating_mode": "MANUAL"}), True),
    "lost_field_hold_is_no_fault": (lost_case(11.0, trip=True, agv={**FIELD, "emergency_stop": None}), False),
    "lost_never_heard_idle": (lost_case(None, agv={"link": "no_state", "operating_mode": None}), False),
    "lost_never_heard_calls": (lost_case(None, calls=CALLS_AGV2, agv={"link": "no_state", "operating_mode": None}), True),
    "lost_station": (lost_case(1.0, agv={"link": "broker_down"}), True),
}
CASES.update({name: doc for name, (doc, _red) in LOST.items()})


def pc_doc(alerts=(), **changes):
    """The `pc` key of /api/state (station/pcdiag.py)."""
    items = {
        "cpu_c": {"value": 57, "highest": 69, "limit": 95.0, "level": "ok"},
        "ssd_c": {"value": 61, "highest": 61, "limit": 70.0, "level": "ok"},
        "throttled": {"value": 0, "level": "ok"}, "disk": {"value": 18, "free_gb": 78, "level": "ok"},
        "writable": {"value": True, "errors": 0, "level": "ok"}, "ssd_ok": {"value": True, "level": "ok"},
        "bad_sectors": {"value": 0, "level": "ok"}, "cpu_pct": {"value": 12, "level": "ok"},
        "memory": {"value": 5.9, "level": "ok"}, "switch": {"value": True, "mbps": 1000, "level": "ok"},
        "windows": {"value": False, "mbps": None, "level": "ok"}, "clock": {"value": True, "level": "ok"},
        "boot": {"value": "2026-12-10T07:53:04", "level": "ok"}, "cuts": {"value": 4, "level": "ok"},
        "station": {"value": "2026-12-10T07:53:17", "level": "ok"}}
    for key, item in changes.items():
        items[key] = dict(items[key], **item)
    return {"items": items, "alerts": list(alerts)}


PC_ALERTS = ["PC stasiun terlalu panas", "Disk PC stasiun penuh", "SSD PC stasiun rusak"]
PC_ALL_BAD = pc_doc(
    PC_ALERTS, cpu_c={"value": 101, "highest": 104, "level": "bad"}, ssd_c={"value": 74, "highest": 76, "level": "bad"},
    throttled={"value": 12345, "level": "warn"}, disk={"value": 100, "free_gb": 0, "level": "bad"},
    writable={"value": True, "errors": 123, "level": "bad"}, ssd_ok={"value": False, "level": "bad"},
    bad_sectors={"value": 12345, "level": "warn"}, cpu_pct={"value": 100}, memory={"value": 0.4, "level": "bad"},
    switch={"value": False, "mbps": None, "level": "bad"}, clock={"value": False, "level": "warn"}, cuts={"value": 120})
CASES.update({  # _pc is the reply's pc, not part of calling
    "pc_ok": dict(case(), _pc=pc_doc()),
    "pc_bad": dict(case(), _pc=PC_ALL_BAD),
    "pc_unreadable": dict(case(), _pc=pc_doc(ssd_c={"value": None, "highest": None, "level": "unknown"},
                                             clock={"value": None, "level": "unknown"})),
    "pc_stale": dict(case(), _pc={"stale": True}),
    "pc_core_dead": {"core": "dead", "_pc": pc_doc(PC_ALERTS[:1], cpu_c={"value": 96, "level": "bad"})},
    "pc_absent": case(),
})

def glance_case():
    """What the kiosk showed on 2026-12-10: one AGV at a machine, the other at the store, two calls queued."""
    doc = two_agvs_case(current1={"machine": "BTU10", "type": "C", "state": "AT_SWAP"}, queue=[
        {"seq": 232, "machine": "MRU3", "type": "F", "owner": "agv1", "pair_wait_until": "13:42"},
        {"seq": 233, "machine": "BTU15", "type": "C", "owner": "agv1", "pair_wait_until": "13:43"}])
    trip = [dict(CALL, seq=n, machine=m, type="A", state="AT_PICKUP", agv="agv2", order_id="BTU7+STU5-1", pair=[o])
            for n, m, o in ((230, "BTU7", "STU5"), (231, "STU5", "BTU7"))]
    doc["agvs"][1].update(current=trip[0], trip=trip)
    doc["traffic"] = traffic(z1=[{"held": False, "reason": "", "operator": False, "kind": "", "serial": "agv1",
                                  "leaving_s": None},
                                 {"held": True, "reason": "y", "operator": False, "kind": "leaving", "serial": "agv2",
                                  "leaving_s": 75.0}])
    return doc


CASES.update({"glance": glance_case(), "glance_left": case(current={"state": "TO_MACHINE", "type": "E"})})

def end_trip_case(last=None, block=None, order_id=PAIR_ID):
    doc = order_case()
    trip = [dict(CALL, seq=20 + n, machine=m, order_id=PAIR_ID) for n, m in enumerate(("MRU1", "MRU3"))] if order_id else []
    doc["agvs"][0].update(order_id=order_id, trip=trip, end_trip={"block": block, "last": last and {
        "action_id": "end-1", "result": last}})
    doc["agvs"][1].update(order_id="", trip=[], end_trip={"block": "no_order", "last": None})
    return doc


def order_case(agv1=None, queue=None, **opened):
    """All 38 machines, as the station describes them to the Order tab."""
    doc = two_agvs_case(queue=queue)
    doc["agvs"][0].update(agv1 or {})
    doc["machines"] = {}
    for kind, count in (("MRU", 4), ("BTU", 24), ("STU", 10)):
        for n in range(1, count + 1):
            group = ("ROW3" if (kind == "BTU" and n <= 8) or (kind == "STU" and n <= 6) else kind)
            doc["machines"][f"{kind}{n}"] = dict(
                MACHINE, group=group, agv="agv1" if group in ("MRU", "BTU") else "agv2",
                pair_wait_s=240 if group in ("BTU", "ROW3") else 300, can_call=True, open_call=opened.get(f"{kind}{n}"))
    return doc


def serving_case(serve_all="agv2", **off):
    """One AGV serves every machine (docs/plans/SERVE-ALL-PLAN.md)."""
    row = {"serial": "agv1", "presence": "idle", "wait_s": 0, "machines": [], "blocks": [], **off}
    doc = two_agvs_case()
    if serve_all:
        doc["agvs"][0].update(free=False, not_free_reasons=["NOT_SERVING"])
    doc["serving"] = {"serve_all": serve_all, "off": [row] if serve_all else [],
                      "choices": [{"serial": "agv1", "allowed": False}, {"serial": "agv2", "allowed": True}]}
    return doc


CASES.update({
    "serve_normal": serving_case(None),
    "serve_all": serving_case(),
    "serve_trip": serving_case(presence="trip", machines=["BTU20", "BTU21"]),
    "serve_wait": serving_case(presence="wait", wait_s=42, machines=["BTU20"], blocks=["cluster"]),
    "serve_gone": serving_case(presence="gone", machines=["BTU20"], blocks=["z1", "cluster"]),
})

CASES.update({
    "order": order_case(agv1={"free": False, "not_free_reasons": ["NOT_AUTOMATIC"]}, BTU20={"type": "A", "state": "QUEUED"},
                        BTU3={"type": "B", "state": "TO_MACHINE"},
                        queue=[{"seq": 30, "machine": "BTU20", "type": "A", "owner": "agv1", "order_id": None}]),
    "panel_recent": case(recent=[dict(CALL, seq=9, state="CLOSED", source="panel"),
                                 dict(CALL, seq=8, machine="MRU1", state="CLOSED", source="button")]),
})

CASES.update({"end_trip": end_trip_case(), "end_asked": end_trip_case("asked", "asked"),
              "end_moving": end_trip_case(block="moving"), "end_refused": end_trip_case("refused"),
              "end_done": end_trip_case("finished", "no_order", order_id="")})



def lap_case(near, far, near_state, far_state):
    """A two-machine trip, closer machine first."""
    trip = [dict(CALL, seq=n, machine=m, type=t, state=s, order_id="X", pair=[o]) for n, m, t, s, o in (
        (21, near, "A", near_state, far), (20, far, "C", far_state, near))]
    return case(current=trip[0], trip=trip)


# Every machine kind against what the page says of it (2026-12-17: STU1-6 had the words of an MRU).
CASES.update({f"one_{m}_{s}": case(current={"machine": m, "state": s}) for m, s in (
    ("STU1", "AT_PICKUP"), ("STU6", "AT_SWAP"), ("BTU8", "AT_SWAP"), ("STU7", "AT_RELEASE"), ("STU10", "AT_ATTACH"))})
CASES.update({
    "row3_store": lap_case("STU1", "BTU1", "AT_PICKUP", "AT_PICKUP"),
    "row3_near": lap_case("STU1", "BTU1", "AT_SWAP", "TO_MACHINE"),
    "row3_far": lap_case("STU1", "BTU1", "RETURNING", "AT_SWAP"),
    "row3_btu_first": lap_case("BTU3", "STU2", "RETURNING", "TO_MACHINE"),
    "row3_home": lap_case("STU4", "STU1", "RETURNING", "RETURNING"),
    "btu_facing": lap_case("BTU16", "BTU17", "AT_SWAP", "TO_MACHINE"),
    "btu_one_stop": lap_case("BTU15", "BTU24", "AT_SWAP", "AT_SWAP"),
    "stu_pair_back": lap_case("STU7", "STU9", "AWAY", "RETURNING"),
    "stu_pair_last": lap_case("STU7", "STU9", "AT_ATTACH", "RETURNING"),
})

WAITING = {"seq": 30, "machine": "MRU2", "type": "A", "owner": "agv1", "order_id": None, "pair_wait_until": "08:21"}
CASES.update({
    "paused": dict(two_agvs_case(current1={"machine": "BTU9", "state": "TO_MACHINE"}, queue=[
        WAITING, {"seq": 31, "machine": "STU7", "owner": "agv2", "order_id": "STU7-20261217T100000"}]), paused=True),
    "not_paused": dict(two_agvs_case(queue=[WAITING]), paused=False),
})

HARNESS = """
  const scenarios = %s;
  const out = {};
  const asked = [];
  window.confirm = (question) => { asked.push(question); return false; };  // answered No: nothing is posted
  for (const [name, data] of Object.entries(scenarios)) {
    showTab("operasi");
    renderCalling(data, 2, 2, data._pc);
    const before = asked.length;
    for (const b of document.querySelectorAll("#calling button")) if (/^(Cabut izin|Paksa)/.test(b.textContent)) b.click();
    // What each tab shows (innerText skips what is hidden). "text" is Operasi with the global zone: what the operator sees.
    const pages = {};
    for (const tab of TABS) {
      showTab(tab);
      pages[tab] = document.getElementById("calling").innerText;
    }
    showTab("operasi");
    out[name] = {
      questions: asked.slice(before),
      text: pages.operasi,
      pages,
      pcTab: !pcButton.hidden,
      pcHtml: pcCards.innerHTML,
      badges: Object.fromEntries([...document.querySelectorAll("#tabs button")].map((b) =>
        [b.dataset.tab, [b.querySelector(".badge").textContent, b.querySelector(".badge").className]])),
      strip: document.getElementById("strip").innerHTML,
      current: document.getElementById("current").className,
      currentHtml: document.getElementById("current").innerHTML,
      buttons: [...document.querySelectorAll('#calling .page:not([data-tab="order"]) button, #global button')].filter((b) => !["queue-more", "pause"].includes(b.id)).map((b) => b.textContent),
      panels: [...document.querySelectorAll(".current-panel")].map((b) => ({id: b.id, cls: b.className, text: b.innerText,
        wifi: b.querySelector(".wifi") && b.querySelector(".wifi").className})),
      queueStopped: [...document.querySelectorAll(".queue-row.stopped .queue-who")].map((r) => r.textContent),
      queueDisabled: [...document.querySelectorAll(".queue-row button")].map((b) => b.disabled),
      queueRows: [...document.querySelectorAll(".queue-row")].map((r) => r.innerText),
      banners: [...document.querySelectorAll(".banner")].length,
      headPower: [...document.querySelectorAll("#head-power > div")].map((c) => [c.textContent, c.className]),
      power: [...document.querySelectorAll("#traffic .traffic-power > span")].map((c) => [c.textContent, c.className]),
    };
  }
  // The tap guard: right after an automatic return to Operasi, a tap is swallowed; a second later it is not.
  renderCalling(scenarios.send_stop, 2, 2);
  showTab("mesin");
  showTab("operasi", true);
  const guardBefore = asked.length;
  document.querySelector("#queue button").click();
  const guard = { swallowed: asked.length === guardBefore };
  guardUntil = 0;
  document.querySelector("#queue button").click();
  guard.after = asked.length === guardBefore + 1;
  // Jeda order: pauses at one tap, and asks before it goes on.
  const pausing = {};
  const realFetch = window.fetch;
  for (const answer of [false, true]) {
    for (const name of ["not_paused", "paused"]) {
      const sent = [];
      let questions = 0;
      window.confirm = () => { questions += 1; return answer; };
      window.fetch = (path) => { sent.push(path); return Promise.resolve({ ok: true }); };
      renderCalling(scenarios[name], 2, 2);
      pauseButton.click();
      pausing[`${name} ${answer}`] = { words: pauseButton.textContent, questions, sent };
    }
  }
  window.fetch = realFetch;
  renderCalling(scenarios.ok, 2, 2);
  pausing.oldStation = pauseButton.hidden && pausedLine.hidden;
  renderCalling(scenarios.paused, 2, 2);
  renderCalling(scenarios.dead, 2, 2);
  pausing.dead = pauseButton.hidden && pausedLine.hidden;
  // Hapus semua order: asks once, and only when a call still waits.
  const all = document.getElementById("cancel-all");
  const clearAll = {};
  window.confirm = (question) => { asked.push(question); return true; };
  const posted = [];
  window.fetch = (path) => { posted.push(path); return Promise.resolve({ ok: true }); };
  for (const name of ["send_stop", "cancelling", "ok", "at_pickup", "dead"]) {
    renderCalling(scenarios[name], 2, 2);
    const shown = { operasi: false, mesin: false, order: false };
    for (const t of Object.keys(shown)) { showTab(t); shown[t] = all.offsetParent !== null; }
    const askedBefore = asked.length;
    const postedBefore = posted.length;
    all.click();
    clearAll[name] = { shown, asked: asked.length - askedBefore, posted: posted.slice(postedBefore) };
  }
  // The Order tab: nothing is posted before machine, type and Tambah; a double tap posts once.
  const orderResult = {};
  const bodies = [];
  window.fetch = (path, options) => { bodies.push([path, options.body]); return new Promise(() => {}); };
  renderCalling(scenarios.ok, 2, 2);
  orderResult.hiddenOnAnOldStation = orderTab.hidden;
  renderCalling(scenarios.order, 2, 2);
  orderResult.tabShown = !orderTab.hidden;
  showTab("order");
  const machineButton = (name) => document.querySelector(`button[data-machine="${name}"]`);
  const typeButton = (type) => orderTypes.get(type);
  const says = () => document.getElementById("order-says").textContent;
  orderResult.count = document.querySelectorAll("button[data-machine]").length;
  orderResult.open = ["BTU20", "BTU3", "BTU13"].map((name) => [machineButton(name).disabled, machineButton(name).textContent]);
  machineButton("BTU3").click();
  orderResult.afterTappingAnOpenOne = order.machine;
  machineButton("BTU13").click();
  orderResult.pairs = says();
  orderResult.addWithoutType = orderAdd.disabled;
  orderAdd.click();
  machineButton("STU9").click();
  orderResult.waits = says();
  showTab("mesin");
  orderResult.afterLeaving = order.machine;
  showTab("order");
  typeButton("F").click();
  orderResult.addWithoutMachine = orderAdd.disabled;
  orderAdd.click();
  machineButton("BTU13").click();
  orderResult.postedBefore = bodies.length;
  orderAdd.click();
  orderAdd.click();
  orderResult.posted = bodies.slice();
  renderCalling(scenarios.order, 2, 2);  // a poll in between must not bring the button back
  orderAdd.click();
  orderResult.postedAfterPoll = bodies.length;
  order.busy = false;

  // Hentikan order: only for an AGV with an order, asks once, and posts the order it asked about.
  const endTrip = {};
  const endButton = (serial) => document.querySelector(`button[data-end-trip="${serial}"]`);
  const endLooks = (name) => {
    renderCalling(scenarios[name], 2, 2);
    showTab("order");
    const b = endButton("agv1");
    endTrip[name] = [b.offsetParent !== null, b.disabled, b.textContent, orderNote.textContent];
  };
  orderSays("", false);
  endLooks("end_trip");
  endTrip.other = endButton("agv2").offsetParent !== null;
  const endBodies = bodies.length;
  window.confirm = (question) => { asked.push(question); return false; };
  endButton("agv1").click();
  endTrip.afterNo = bodies.length - endBodies;
  window.confirm = (question) => { asked.push(question); return true; };
  const endAsked = asked.length;
  endButton("agv1").click();
  endTrip.questions = asked.slice(endAsked);
  endTrip.posted = bodies.slice(endBodies);
  for (const name of ["end_asked", "end_refused", "end_moving", "end_asked", "end_done"]) endLooks(name);
  orderResult.endTrip = endTrip;

  // Layanan: asks once, posts once, never for the AGV that is locked or the choice that is on.
  const serving = {};
  const serveBtn = (name) => document.querySelector(`button[data-serve="${name}"]`);
  const looks = (name) => {
    renderCalling(scenarios[name], 2, 2);
    showTab("layanan");
    serving[name] = {
      buttons: ["normal", "agv2", "agv1"].map((n) => [serveBtn(n).innerText, serveBtn(n).disabled, serveBtn(n).getAttribute("aria-pressed")]),
      off: serveOff.innerText, line: servingLine.hidden ? null : servingLine.textContent, badge: servingTab.innerText,
      release: Boolean(document.querySelector("[data-release]")),
    };
  };
  for (const name of ["serve_all", "serve_trip", "serve_wait", "serve_gone"]) looks(name);
  const serveBodies = bodies.length;
  const serveAsked = asked.length;
  document.querySelector("[data-release]").click();
  serving.releasePosted = bodies.slice(serveBodies);
  serve.busy = false;
  looks("serve_normal");
  window.confirm = (question) => { asked.push(question); return false; };
  serveBtn("agv2").click();
  serving.afterNo = bodies.length - serveBodies;
  window.confirm = (question) => { asked.push(question); return true; };
  serveBtn("agv1").click();
  serveBtn("normal").click();
  serveBtn("agv2").click();
  serveBtn("agv2").click();
  serving.posted = bodies.slice(serveBodies + 1);
  serving.questions = asked.slice(serveAsked);
  serve.busy = false;
  renderCalling(scenarios.ok, 2, 2);
  serving.oldStation = servingTab.hidden && servingLine.hidden && tab === "operasi";
  renderCalling(scenarios.serve_all, 2, 2);
  renderCalling(scenarios.dead, 2, 2);
  serving.dead = [servingLine.hidden, ["normal", "agv2", "agv1"].every((n) => serveBtn(n).disabled && serveBtn(n).getAttribute("aria-pressed") === "false")];
  orderResult.serving = serving;

  renderCalling(scenarios.dead, 2, 2);
  orderResult.liveWhenDead = [...document.querySelectorAll('.page[data-tab="order"] button')].filter((b) => !b.disabled).length;

  const results = document.createElement("pre");
  results.id = "results";
  results.textContent = JSON.stringify({ cases: out, guard, cancelAll: clearAll, order: orderResult, pausing });
  document.body.append(results);
"""


@pytest.fixture(scope="module")
def harness(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("screen")
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert "  poll();\n" in page.replace("\r\n", "\n")
    harness = page.replace("\r\n", "\n").replace("  poll();\n", HARNESS % json.dumps(CASES))
    path = tmp / "harness.html"
    path.write_text(harness, encoding="utf-8")
    # Tall, so that nothing is fitted away: these tests read what the page says. test_kiosk_fit checks the fitting.
    dom = dump_dom(path.as_uri(), tmp, budget_ms=500, window="1024,4000")
    match = re.search(r'<pre id="results">(.*?)</pre>', dom, re.DOTALL)
    assert match, dom[:2000]
    text = match.group(1).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    return json.loads(text)


@pytest.fixture(scope="module")
def rendered(harness):
    return harness["cases"]


class _FixedServer:
    def __init__(self, reply):
        page = (ROOT / "web" / "index.html").read_bytes()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body, kind = (page, "text/html; charset=utf-8") if self.path == "/" else (
                    json.dumps(reply).encode(), "application/json")
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


MODULES = {"modules": [{"ip": "127.0.0.10", "online": True, "di": [False] * 16, "do": [False] * 8, "error": None,
                        "di_names": [""] * 16, "do_names": [""] * 8}]}


def test_calling_off_page_has_no_calls_view(tmp_path):
    server = _FixedServer(MODULES)
    try:
        dom = dump_dom(server.url, tmp_path, budget_ms=1500)
    finally:
        server.close()
    assert re.search(r'<section id="calling"[^>]*\bhidden\b', dom)
    assert re.search(r'<nav id="tabs"[^>]*\bhidden\b', dom)  # monitor only: no tabs, the IO view alone
    assert not re.search(r'<section id="io-view"[^>]*\bhidden\b', dom)
    assert ">1/1<" in dom  # the monitor itself ran


def test_core_dead_through_the_real_page(tmp_path):
    server = _FixedServer(dict(MODULES, calling={"core": "dead"}))
    try:
        dom = dump_dom(server.url, tmp_path, budget_ms=1500)
    finally:
        server.close()
    assert "STASIUN TIDAK BERJALAN" in dom and "Semua tidak diketahui" in dom


def test_a_frozen_call_shows_no_old_facts(rendered):
    for name in ("stale", "broker_down", "not_online", "startup"):
        for tab, text in rendered[name]["pages"].items():
            assert "Field:" not in text and "Trolley:" not in text, (name, tab)
    assert "Field: bersih" in rendered["at_pickup"]["pages"]["status"]


def test_why_the_agv_is_not_free_is_said_once(rendered):
    assert rendered["two_waiting"]["text"].count("tidak ada pesan baru dari AGV") == 1


def test_a_bare_not_ready_label_is_dropped_beside_its_reasons(rendered):
    assert "AGV belum siap" not in rendered["localization"]["text"]
    assert "AGV belum siap" in rendered["not_ready_alone"]["text"]


def test_idle_says_why_the_next_call_would_not_go(rendered):
    assert "AGV tidak bebas" in rendered["torque"]["currentHtml"] and "cek E-stop" in rendered["torque"]["currentHtml"]
    assert "AGV siap menerima order" in rendered["ok"]["text"]


def test_free_agv_never_says_ready_when_nothing_is_going_out(rendered):
    stopped = rendered["send_stop"]["text"]
    assert "AGV siap menerima order" not in stopped and "Menunggu operator" in stopped
    assert "MRU3 tidak dikirim: lihat banner" in stopped
    assert "AGV siap menerima order" not in rendered["flags_off"]["text"] and "AGV bebas, order nonaktif" in rendered["flags_off"]["text"]


def test_the_real_station_renders_through_the_real_page(tmp_path):
    """Everything above uses hand-written data. This one is what the running station actually sends."""
    import app
    from helpers import wait_until
    from test_end_to_end import World

    world = World(tmp_path)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = app.make_handler(world.engine, world.station, "127.0.0.1", port)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        world.press("MRU3", "C")
        wait_until(lambda: world.agv.order_id, 8, what="acceptance")
        world.agv.arrive()
        world.wait_state("MRU3", "AT_PICKUP")
        wait_until(lambda: world.station.snapshot["agvs"][0]["confirmed"], 8, what="the state")
        dom = dump_dom(f"http://127.0.0.1:{port}/", tmp_path, budget_ms=1500)
    finally:
        httpd.shutdown()
        httpd.server_close()
        world.close()
    assert "Pasang trolley kosong type C, lalu tekan START di AGV." in dom
    assert 'class="trolley-type ">C<' in dom and ">AGV1: ONLINE, AUTOMATIC<" in dom
    assert 'class="call-machine">MRU3<' in dom and 'class="call-state">Di store boiacca<' in dom
    assert "Module 2/2" in dom and "Trolley: tidak ada" in dom and "LED akan solid" in dom


ROW = re.compile(r'<div class="trip-row( now)?"><div class="call-machine[^"]*">([^<]*)</div><div class="trolley-type [^"]*">([^<]*)</div></div>')


def rows_of(result):
    """[(machine, type, the AGV is at or going to it now)] of the first card's strips."""
    return [(machine, kind, bool(now)) for now, machine, kind in ROW.findall(result["currentHtml"])]


def test_a_trip_is_one_strip_per_trolley_and_one_small_line(rendered):
    """Owner, 2026-12-23: the machine with its trolley type, no other headings."""
    assert rows_of(rendered["at_pickup"]) == [("MRU3", "C", True)]
    for name in ("at_pickup", "pair_pickup", "pair_near_release", "row3_far", "btu_one_stop"):
        result = rendered[name]
        assert result["currentHtml"].count('class="call-line"') == 1, name
        for gone in ("Type trolley", "2 trolley<", "Trip berpasangan", "BTU lap", 'class="step'):
            assert gone not in result["currentHtml"], (name, gone)
    assert rows_of(rendered["ok"]) == []


def test_page_loads_nothing_from_outside():
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"https?://|<link\b|<script\s+src|@import|url\(", page)


def test_core_dead_shows_station_not_running(rendered):
    dead = rendered["dead"]
    for tab, text in dead["pages"].items():  # the global zone: on every tab
        assert "STASIUN TIDAK BERJALAN" in text and "Restart stasiun" in text, tab
    assert "tag-bad" in dead["strip"] and "dead" in dead["current"]
    assert "Antrian tidak diketahui" in dead["text"] and dead["buttons"] == []
    assert "Semua tidak diketahui" in dead["pages"]["mesin"] and "Lalu lintas tidak diketahui" in dead["pages"]["lalu-lintas"]
    assert all(count == "" for count, _ in dead["badges"].values())


@pytest.mark.parametrize("name,words", [
    ("torque", "cek E-stop, lalu tekan Reset"),
    ("localization", "belum konfirmasi posisinya"),
    ("tape", "Sensor garis AGV tidak melihat tape"),
])
def test_new_reasons_have_text(rendered, name, words):
    assert words in rendered[name]["text"]


def test_type_shown_large_in_pickup(rendered):
    for name in ("at_pickup", "to_pickup"):
        assert 'class="trolley-type "' in rendered[name]["currentHtml"], name
    assert 'trolley-type small' in rendered["to_machine"]["currentHtml"]
    assert "Pasang trolley kosong type C" in rendered["at_pickup"]["text"]


def test_a_pair_shows_both_trolley_types_one_above_the_other(rendered):
    html = rendered["pair_pickup"]["currentHtml"]
    assert re.findall(r'<div class="trolley-type ">([^<]*)</div>', html) == ["A", "C"]
    assert [row[:2] for row in rows_of(rendered["pair_pickup"])] == [("MRU1", "A"), ("MRU3", "C")]
    assert len(re.findall(r'class="trolley-type', rendered["at_pickup"]["currentHtml"])) == 1


def test_trolley_tiles_e_g_orange_f_cream_rest_white(rendered):
    html = rendered["pair_pickup_ef"]["currentHtml"]
    assert re.findall(r'<div class="trolley-type ([^"]*)">([^<]*)</div>', html) == [(" t-cream", "F"), (" t-orange", "G")]  # to take now
    assert 't-' not in rendered["pair_pickup"]["currentHtml"]
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert "--trolley-orange: #f39a2b" in page and "--trolley-cream: #f3e6c4" in page
    assert 'TILE = { E: "orange", F: "cream", G: "orange" }' in page


@pytest.mark.parametrize("name,words,kind", [
    ("broker_down", "AGV1 tidak terhubung selama 0 s: broker mati, bad credentials", "bad"),
    ("not_online", "AGV1 tidak terhubung selama 0 s: CONNECTION_BROKEN", "away"),
    ("stale", "AGV1 tidak terhubung selama 7 s", "away"),
    ("mqtt_off", "MQTT off", "warn"),
    ("startup", "AGV1 sedang start", "warn"),
    ("manual", "AGV1 tidak di AUTO", "warn"),
    ("waiting", "Menunggu status AGV", "warn"),
    ("flags_off", "Order nonaktif", "warn"),
    ("ok", "Tulis LED nonaktif", "warn"),
])
def test_stale_never_reads_as_normal(rendered, name, words, kind):
    assert re.search(rf'tag-{kind}">{re.escape(words)}', rendered[name]["strip"]), rendered[name]["strip"]


@pytest.mark.parametrize("name,words", [
    ("broker_down", "Terakhir"), ("not_online", "Terakhir"), ("stale", "Terakhir"),
    ("startup", "AGV sedang start"), ("waiting", "belum terkonfirmasi"), ("mqtt_off", "AGV tidak terhubung: MQTT off"),
])
def test_a_frozen_call_never_looks_live(rendered, name, words):
    assert "frozen" in rendered[name]["current"], name
    if words == "Terakhir":  # only the crossed icon: out of contact is normal there (owner, 2026-12-23)
        icon = "wifi off fatal" if name == "broker_down" else "wifi off"
        assert f'class="{icon}"' in rendered[name]["currentHtml"] and "link-note" not in rendered[name]["currentHtml"]
    else:
        assert words in rendered[name]["text"]


@pytest.mark.parametrize("name,strip,kind", [
    ("lost_minutes", "AGV1 tidak terhubung selama 4 mnt 05 s: CONNECTION_BROKEN", "away"),
    ("lost_hours", "AGV1 tidak terhubung selama 2 jam 03 mnt: CONNECTION_BROKEN", "bad"),
    ("broker_lost_minutes", "AGV1 tidak terhubung selama 1 mnt 05 s: broker mati", "bad"),
])
def test_the_timer_keeps_counting_after_the_last_will_arrives(rendered, name, strip, kind):
    assert re.search(rf'tag-{kind}">{re.escape(strip)}<', rendered[name]["strip"]), rendered[name]["strip"]
    assert "frozen" in rendered[name]["current"]


def test_no_timer_is_invented_when_no_state_has_arrived(rendered):
    text = rendered["lost_no_state_yet"]["text"]
    assert "AGV1 tidak terhubung: CONNECTION_BROKEN" in rendered["lost_no_state_yet"]["pages"]["status"]
    assert "terputus" not in text and 'class="wifi off fatal"' in rendered["lost_no_state_yet"]["currentHtml"]
    for page in rendered["lost_no_state_yet"]["pages"].values():
        assert "tidak terhubung selama" not in page and "terputus selama" not in page


def test_a_live_link_shows_no_timer(rendered):
    assert " selama " not in rendered["ok"]["strip"] and "tidak terhubung" not in rendered["ok"]["text"]


def test_with_no_call_the_panel_says_not_reachable_not_out_of_contact(rendered):
    assert "Kontak terputus" not in rendered["idle_lost"]["text"] and 'class="wifi off"' in rendered["idle_lost"]["currentHtml"]


def test_a_trip_out_of_contact_never_reads_failed_or_finished(rendered):
    text = rendered["lost_minutes"]["text"].lower()
    assert "di luar jangkauan" not in text
    for word in ("gagal", "selesai", "terhenti", "dibatalkan", "failed", "finished", "aborted", "closed"):
        assert word not in text, word


@pytest.mark.parametrize("name", LOST)
def test_a_lost_link_is_red_only_where_or_when_it_matters(rendered, name):
    """Owner, 2026-12-23: grey up to the limit, red after it, on the card, the strip and the top row alike."""
    red = LOST[name][1]
    panel = rendered[name]["panels"][1]
    assert "frozen" in panel["cls"] and ("lost" in panel["cls"].split()) == red, panel
    assert re.search(rf'tag-{"bad" if red else "away"}">AGV2 tidak terhubung', rendered[name]["strip"]), rendered[name]["strip"]
    assert rendered[name]["headPower"][1] == ["AGV2 -- V", "bad" if red else "away"]
    assert panel["wifi"] == ("wifi off fatal" if red else "wifi off")
    assert not any(words in panel["text"] for words in ("terputus", "tidak terhubung", "Cek AGV")), panel  # the icon alone
    assert rendered[name]["panels"][0]["wifi"] == "wifi"  # agv1 is in contact


def test_manual_mode_shows_the_real_state_not_frozen(rendered):
    assert "frozen" not in rendered["manual"]["current"]


def test_offline_module_says_unknown(rendered):
    assert rendered["offline_module"]["pages"]["mesin"].count("Tombol dan LED tidak diketahui") == 4
    assert rendered["offline_module"]["badges"]["mesin"] == ["4", "badge bad"]
    assert "Module 2/2" in rendered["ok"]["pages"]["status"]


def test_holds_and_faults_show_beside_the_call(rendered):
    assert "AGV hold: field" in rendered["hold"]["text"]
    assert "Field:" not in rendered["hold"]["text"]  # hidden for now (owner, 2026-12-10)
    assert "AGV fault: 12" in rendered["fault"]["text"]


def test_banners_and_alerts_are_red(rendered):
    assert rendered["banner_red"]["banners"] == 1 and "OK" in rendered["banner_red"]["buttons"]
    assert rendered["alert_red"]["banners"] == 1 and "daftar panggilan tidak tersimpan" in rendered["alert_red"]["text"]
    assert rendered["alert_red"]["buttons"] == []


def test_a_stopped_call_is_marked_and_can_be_cancelled(rendered):
    assert rendered["send_stop"]["queueStopped"] == ["MRU3"]
    assert rendered["send_stop"]["buttons"].count("Batal") == 2


def test_a_queue_row_is_the_type_the_machine_and_batal(rendered):
    """Owner, 2026-12-17: no explanation and no number. Kirim sekarang only while a call waits for a second one."""
    for name, rows in {
            "pair_waiting": [["C", "MRU3", "Batal", "Kirim", "sekarang"]], "cancelling": [["C", "MRU3", "Batal"]],
            "paused": [["A", "MRU2", "Batal"], ["C", "STU7", "Batal"]],
            "send_stop": [["C", "MRU3", "Batal"], ["A", "MRU1", "Batal"]]}.items():
        assert [row.split() for row in rendered[name]["queueRows"]] == rows, name


def test_a_call_being_cancelled_cannot_be_cancelled_again(rendered):
    assert rendered["cancelling"]["queueDisabled"] == [True] and rendered["send_stop"]["queueDisabled"] == [False, False]


def test_adopted_call_says_type_unknown(rendered):
    assert "Type tidak diketahui: tanya ke mesin" in rendered["adopted"]["text"]
    assert "Mesin tidak diketahui" in rendered["adopted_unknown"]["text"]
    assert "MRU3-20261105T081530" in rendered["adopted_unknown"]["text"]


def test_refused_start_reason_is_shown(rendered):
    assert "START ditolak: trolley tidak terdeteksi" in rendered["start_refused"]["text"]


def test_unknown_trolley_is_not_none(rendered):
    assert "Trolley: tidak diketahui" not in rendered["trolley_unknown"]["text"]  # hidden for now (owner, 2026-12-10)
    assert "Trolley: tidak ada" not in rendered["trolley_unknown"]["pages"]["status"]
    assert "Trolley: tidak ada" in rendered["ok"]["pages"]["status"]


def test_power_supply_never_displayed(rendered):
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8").lower()
    assert "powersupply" not in page and "stateofcharge" not in page and "battery" not in page
    assert all("charge" not in r["text"].lower() for r in rendered.values())


def test_no_estop_clear_text(rendered):
    for name, result in rendered.items():
        assert not re.search(r"e-?stop[^.\n]*clear", result["text"], re.IGNORECASE), name
    assert "hold: E-stop ditekan atau belum di-restart" in rendered["estop"]["text"]
    assert "torque lost" not in rendered["estop"]["text"]


def test_estop_and_chain_holds_say_what_to_do(rendered):
    """AGV 2026-11-16: an E-stop hold continues after release, Reset, Start; a chain hold (torque lost, E-stop
    not pressed, activeEmergencyStop NONE) waits for Start. Neither ends the call."""
    estop, chain = rendered["estop_hold"]["text"], rendered["chain_hold"]["text"]
    assert "hold: E-stop ditekan atau belum di-restart" in estop
    assert "AGV hold setelah E-stop: lepas E-stop, tekan Reset, lalu Start di AGV" in estop
    assert "(safety chain): tekan Start di AGV" in chain and "hold: E-stop ditekan" not in chain
    assert "Terhenti" not in estop and "Terhenti" not in chain


def test_an_estop_at_home_reads_as_prerequisite(rendered):
    """AGV 2026-11-16: E-stop pressed at home is NOT_READY PREREQUISITE until the Reset completes, no own code."""
    assert "E-stop ditekan atau belum di-reset" in rendered["prerequisite"]["text"]


def test_no_cancel_button_past_queued(rendered):
    assert rendered["past_queued"]["buttons"] == []
    assert rendered["at_pickup"]["buttons"] == []


def test_hapus_semua_order_asks_once_and_only_when_a_call_waits(harness):
    result = harness["cancelAll"]
    assert all(case["shown"] == {"operasi": False, "mesin": False, "order": True} for case in result.values())
    assert result["send_stop"]["asked"] == 1 and result["send_stop"]["posted"] == ["/api/calls/cancel-all"]
    for name in ("cancelling", "ok", "at_pickup", "dead"):
        assert result[name]["asked"] == 0 and result[name]["posted"] == [], name


def test_the_order_tab_shows_only_with_a_station_that_knows_it(harness):
    assert harness["order"]["hiddenOnAnOldStation"] and harness["order"]["tabShown"]
    assert harness["order"]["count"] == 38


def test_a_machine_with_an_open_call_cannot_be_ordered(harness):
    assert harness["order"]["open"] == [[True, "20antri"], [True, "3jalan"], [False, "13"]]
    assert harness["order"]["afterTappingAnOpenOne"] is None


def test_the_order_tab_says_what_will_happen(harness):
    assert harness["order"]["pairs"] == ("Jalan bersama BTU20. AGV1 belum bebas: order menunggu, lalu jalan otomatis "
                                         "begitu AGV1 bebas.")
    assert harness["order"]["waits"] == "Menunggu mesin kedua, paling lama 5 menit. AGV2 yang jalan."


def test_an_order_needs_machine_type_and_tambah_and_goes_once(harness):
    result = harness["order"]
    assert result["addWithoutType"] and result["addWithoutMachine"] and result["postedBefore"] == 0
    assert [(path, json.loads(body)) for path, body in result["posted"]] == [
        ("/api/calls/add", {"machine": "BTU13", "type": "F"})]
    assert result["postedAfterPoll"] == 1
    assert result["afterLeaving"] is None and result["liveWhenDead"] == 0


def test_hentikan_order_asks_once_about_the_order_it_ends(harness):
    end = harness["order"]["endTrip"]
    assert end["end_trip"] == [True, False, "Hentikan order AGV1MRU1 dan MRU3", ""] and end["other"] is False
    assert end["afterNo"] == 0 and len(end["questions"]) == 1 and "MRU1 dan MRU3" in end["questions"][0]
    assert [(path, json.loads(body)) for path, body in end["posted"]] == [
        ("/api/agvs/agv1/end-trip", {"order_id": PAIR_ID})]


def test_hentikan_order_says_what_the_agv_answered(harness):
    end = harness["order"]["endTrip"]
    assert end["end_asked"][:2] == [True, True] and "meminta AGV" in end["end_asked"][3]
    assert end["end_refused"][:2] == [True, False] and "menolak" in end["end_refused"][3]
    assert end["end_moving"][1:3] == [True, "Hentikan order AGV1sedang bergerak"]
    assert end["end_done"][0] is False and "order dihentikan" in end["end_done"][3]


def test_riwayat_marks_an_order_from_the_panel(rendered):
    page = rendered["panel_recent"]["pages"]["riwayat"]
    assert page.count("dari panel") == 1 and page.index("dari panel") < page.index("MRU1")


def test_unknown_reason_is_shown_raw(rendered):
    assert "SOME_NEW_REASON" in rendered["unknown_reason"]["text"]


def test_only_the_order_tab_can_start_anything():
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert set(re.findall(r'element\("button", "", "([^"]+)"\)', page)) == {"OK", "Batal"}
    # The global traffic line's button only opens the Lalu lintas tab, where the floor-check buttons are.
    assert 'goto.onclick = () => showTab("lalu-lintas");' in page
    assert page.count("/api/calls/add") == 1 and "orderAdd.onclick = addOrder;" in page
    assert set(re.findall(r"post\(`([^`]+)`\)", page)) == {"/api/banners/${item.id}/ack", "/api/calls/${call.seq}/cancel",
                                                              "/api/calls/${call.seq}/go"}


def test_a_pair_says_how_to_hitch_both_trolleys(rendered):
    text = rendered["pair_pickup"]["text"]
    assert "Pasang 2 trolley kosong, urutan bebas, lalu tekan START di AGV." in text


def test_a_pair_names_the_trolley_to_unhitch_and_the_one_that_stays(rendered):
    assert "Lepas trolley MRU1 saja (type A). Trolley MRU3 tetap terpasang." in rendered["pair_near_release"]["text"]
    far = rendered["pair_far_release"]
    assert "Lepas trolley kosong terakhir" in far["text"]
    assert rows_of(far) == [("MRU1", "A", False), ("MRU3", "C", True)]


def test_a_pair_take_puts_the_full_trolleys_in_a_row(rendered):
    assert "Pasang trolley penuh, lalu tekan START." in rendered["pair_far_take"]["text"]
    assert "Pasang trolley penuh MRU1 berurutan dengan trolley MRU3" in rendered["pair_near_take"]["text"]


@pytest.mark.parametrize("name,machine,state", [
    ("pair_near_release", "MRU1", "Di MRU1, lepas trolley"), ("pair_far_release", "MRU3", "Di MRU3, lepas trolley"),
    ("pair_far_take", "MRU3", "Di MRU3, ambil trolley"), ("pair_near_take", "MRU1", "Di MRU1, ambil trolley"),
])
def test_a_pair_marks_the_machine_the_agv_is_at(rendered, name, machine, state):
    assert [row[0] for row in rows_of(rendered[name]) if row[2]] == [machine]
    assert f'class="call-state">{state}<' in rendered[name]["currentHtml"]


def test_stu1_to_6_are_swap_machines_and_stu7_to_10_are_not(rendered):
    for name in ("one_STU6_AT_SWAP", "one_BTU8_AT_SWAP"):
        assert "Tukar trolley (type" in rendered[name]["text"]
        assert "tukar trolley" in rendered[name]["text"]
    assert "kosong" not in rendered["one_STU1_AT_PICKUP"]["text"]
    assert "Lepas trolley kosong" in rendered["one_STU7_AT_RELEASE"]["text"]
    assert "Pasang trolley penuh" in rendered["one_STU10_AT_ATTACH"]["text"]


def test_a_row_3_pair_is_two_swap_stops(rendered):
    assert "Pasang 2 trolley, urutan bebas" in rendered["row3_store"]["text"]
    near, far = rendered["row3_near"], rendered["row3_far"]
    assert "Tukar trolley STU1 saja (type A). Trolley BTU1 tetap terpasang." in near["text"]
    assert "Tukar trolley BTU1 (type C), lalu tekan START." in far["text"]
    assert rows_of(far) == [("STU1", "A", False), ("BTU1", "C", True)]
    assert "Menuju STU2" in rendered["row3_btu_first"]["text"]
    assert "Kembali ke home pos" in rendered["row3_home"]["text"]
    assert [row[2] for row in rows_of(rendered["btu_one_stop"])] == [True, True]  # facing each other: one stop
    assert [row[2] for row in rows_of(rendered["btu_facing"])] != [True, True]


def test_a_pair_on_its_way_to_the_last_take_is_not_going_home(rendered):
    back = rendered["stu_pair_back"]
    assert "Menuju STU7" in back["text"] and "AGV ke STU7 untuk mengambil trolley penuh." in back["text"]
    assert [row[0] for row in rows_of(back) if row[2]] == ["STU7"]
    for name in ("stu_pair_back", "stu_pair_last"):
        assert ("STU9", "C", False) in rows_of(rendered[name])
        assert "Kembali ke home" not in rendered[name]["text"]


def test_pausing_is_one_tap_and_going_on_asks(harness):
    result = harness["pausing"]
    for answer in ("false", "true"):
        assert result[f"not_paused {answer}"] == {"words": "Jeda order", "questions": 0, "sent": ["/api/orders/pause"]}
    assert result["paused false"] == {"words": "Lanjutkan order", "questions": 1, "sent": []}
    assert result["paused true"] == {"words": "Lanjutkan order", "questions": 1, "sent": ["/api/orders/resume"]}
    assert result["oldStation"] and result["dead"]  # no button where it cannot work


def test_a_pause_is_said_on_every_tab(rendered):
    paused = rendered["paused"]
    assert all("ORDER DIJEDA" in text for text in paused["pages"].values())
    assert "AGV siap, order dijeda" in paused["text"] and "Menuju BTU9" in paused["text"]
    assert "dijeda" not in rendered["not_paused"]["text"].lower()


def test_two_agvs_get_a_current_panel_each(rendered):
    panels = rendered["two_agvs"]["panels"]
    assert [p["id"] for p in panels] == ["current", "current-agv2"]
    first, second = panels
    assert first["text"].splitlines()[0].lower() == "agv1: sudah berangkat" and "MRU1" in first["text"]
    assert "frozen" not in first["cls"]
    assert second["text"].lower().startswith("agv2: panggilan saat ini") and "frozen" in second["cls"]
    assert second["wifi"] == "wifi off" and "MRU1" not in second["text"]


def test_the_queue_names_no_agv(rendered):
    rows = rendered["two_agvs_queue"]["queueRows"]
    assert len(rows) == 3 and rendered["two_agvs_queue"]["queueStopped"] == ["MRU3"]
    assert not any("AGV1" in row or "AGV2" in row for row in rows)  # owner, 2026-12-08: no AGV names in the queue


def test_one_agv_shows_one_untitled_panel(rendered):
    for name in ("ok", "one_agv_again"):
        panels = rendered[name]["panels"]
        assert len(panels) == 1 and panels[0]["text"].splitlines()[0].lower() == "panggilan saat ini", name


# -- contract v1.6: traffic at HOME ------------------------------------------------------------------------------------
def test_the_traffic_panel_shows_the_cluster_and_who_waits(rendered):
    text = rendered["traffic_held"]["pages"]["lalu-lintas"]
    assert "LALU LINTAS HOME" in text.upper() and "Cluster: dipakai AGV2 (pulang)" in text
    assert "menunggu trolley dilepas" in text and "Menunggu cluster: AGV1 (berangkat, 12 s)" in text
    assert "Cluster: kosong" in rendered["traffic_free"]["pages"]["lalu-lintas"]
    assert "Cabut izin" in rendered["traffic_held"]["buttons"]  # 13.8: an online holder that lists GRANTED
    assert not any("Bebaskan" in b for b in rendered["traffic_held"]["buttons"])


def test_cabut_izin_warns_that_an_agv_outside_the_cluster_asks_again(rendered):
    # 13.7: revoked outside CLUSTER, the AGV re-requests with the next n at once and is granted if nobody waits.
    for name in ("traffic_held", "traffic_revoking_offline", "traffic_conflict"):
        questions = rendered[name]["questions"]
        assert questions, name
        for question in questions:
            assert "tidak di dalam cluster" in question and "langsung meminta izin lagi" in question
            assert "Sudah dicek di lantai?" in question
    assert {q.split("?")[0] for q in rendered["traffic_conflict"]["questions"]} == \
        {"Cabut izin cluster AGV1", "Cabut izin cluster AGV2"}


def test_operator_buttons_appear_only_where_an_operator_must_act(rendered):
    assert "Cabut izin" in rendered["traffic_offline"]["buttons"]
    assert "AGV2 tidak terhubung 1 mnt 15 s" in rendered["traffic_offline"]["pages"]["lalu-lintas"]
    assert "Bebaskan cluster" in rendered["traffic_unconfirmed"]["buttons"]
    assert not any("izin" in b for b in rendered["traffic_revoking"]["buttons"])
    assert "menunggu AGV melepasnya" in rendered["traffic_revoking"]["pages"]["lalu-lintas"]
    early = rendered["traffic_revoking_offline_early"]
    assert not any("izin" in b for b in early["buttons"]) and "AGV2 tidak terhubung 30 s" in early["pages"]["lalu-lintas"]
    assert "Cabut izin" in rendered["traffic_revoking_offline"]["buttons"]  # stalled revoke: free it after 60 s
    assert "belum terkonfirmasi" in rendered["traffic_unconfirmed"]["pages"]["lalu-lintas"]
    assert "Lanjutkan" in rendered["traffic_floor_check"]["buttons"] and "Lanjutkan" not in rendered["traffic_free"]["buttons"]
    assert "Data lalu lintas hilang" in rendered["traffic_floor_check"]["pages"]["lalu-lintas"]
    assert {"Cabut izin AGV1", "Cabut izin AGV2"} <= set(rendered["traffic_conflict"]["buttons"])
    assert "KONFLIK CLUSTER" in rendered["traffic_conflict"]["pages"]["lalu-lintas"]
    z1 = rendered["traffic_z1"]
    assert z1["buttons"].count("Bebaskan Z1") == 1  # only the hold that needs an operator
    assert "Z1 AGV1: trip berhenti sebelum lewat ATT" in z1["pages"]["lalu-lintas"] and "Z1 AGV2: sedang berangkat" in z1["pages"]["lalu-lintas"]


def test_force_free_buttons_appear_only_for_a_hold_stuck_60_s(rendered):
    # Owner, 2026-11-25: the departing AGV never reports the area clear.
    assert not any("Paksa" in b for name in ("traffic_revoking", "traffic_held", "traffic_z1", "traffic_offline")
                   for b in rendered[name]["buttons"])
    stuck = rendered["traffic_revoking_stuck"]
    assert "Paksa bebaskan cluster" in stuck["buttons"]
    [question] = stuck["questions"]
    assert "AGV2 belum melepas izinnya 1 mnt 15 s" in question and "berhenti (bukan jalan)" in question
    z1 = rendered["traffic_z1_stuck"]
    assert z1["buttons"].count("Paksa bebaskan Z1") == 1  # leaving only, not settling
    [question] = z1["questions"]
    assert question.startswith("Paksa bebaskan Z1 untuk AGV1?") and "sudah lewat ATT" in question


def test_no_release_button_while_the_holder_cannot_say_what_it_holds(rendered):
    early, stuck = rendered["traffic_unknown"], rendered["traffic_unknown_stuck"]
    assert not [b for b in early["buttons"] if "ebaskan cluster" in b]
    assert "Mungkin masih memegang izin cluster" in early["pages"]["lalu-lintas"]
    assert "Paksa bebaskan cluster" in stuck["buttons"] and "Bebaskan cluster" not in stuck["buttons"]
    assert any("benar-benar di luar" in question for question in stuck["questions"])


def test_a_v1_5_agv_and_the_new_reasons_are_named(rendered):
    assert "AGV1 belum pakai kontrol lalu lintas" in rendered["traffic_mixed"]["pages"]["lalu-lintas"]
    text = rendered["traffic_reasons"]["text"]
    assert "AGV lain sedang berangkat dari home (Z1)" in text and "satu AGV jalan sekali waktu" in text


def test_an_agv_the_station_never_heard_from_says_so(rendered):
    assert "AGV2 tidak terhubung: stasiun tidak bisa melihatnya" in rendered["never_heard"]["strip"]


def test_the_traffic_panel_is_only_on_its_tab(rendered):
    for name, result in rendered.items():
        assert "LALU LINTAS HOME" not in result["text"].upper(), name
    assert "Cluster: kosong" in rendered["one_agv_no_traffic_panel"]["pages"]["lalu-lintas"]
    assert "Kontrol lalu lintas tidak dipakai" in rendered["ok"]["pages"]["lalu-lintas"]


NEEDS_OPERATOR = {"traffic_floor_check", "traffic_offline", "traffic_revoking_stuck", "traffic_revoking_offline",
                  "traffic_unknown", "traffic_unknown_stuck", "traffic_unconfirmed", "traffic_conflict", "traffic_z1", "traffic_z1_stuck"}
NEEDS_OPERATOR = {"traffic_floor_check", "traffic_offline", "traffic_revoking_stuck", "traffic_revoking_offline", "traffic_unconfirmed",
                  "traffic_unknown", "traffic_unknown_stuck",
                  "traffic_conflict", "traffic_z1", "traffic_z1_stuck"}


@pytest.mark.parametrize("name", [name for name in CASES if name.startswith("traffic_")])
def test_the_global_line_says_when_traffic_needs_an_operator(rendered, name):
    result = rendered[name]
    for tab, text in result["pages"].items():
        assert ("Lalu lintas perlu tindakan" in text) == (name in NEEDS_OPERATOR), (name, tab)
    assert ("Buka Lalu lintas" in result["buttons"]) == (name in NEEDS_OPERATOR)
    count, kind = result["badges"]["lalu-lintas"]
    assert (count != "") == (name in NEEDS_OPERATOR)
    if count:
        assert kind == "badge bad"
    # Every floor-check button other than the routine revoke means the line is there.
    floor = [b for b in result["buttons"] if b.startswith(("Bebaskan", "Paksa", "Lanjutkan", "Cabut izin AGV"))]
    if floor:
        assert name in NEEDS_OPERATOR


def test_the_global_line_names_what_is_wrong(rendered):
    assert "AGV2 tidak terhubung dan masih memegang izin cluster" in rendered["traffic_offline"]["text"]
    assert "Z1 AGV1 perlu dibebaskan" in rendered["traffic_z1"]["text"]
    assert "Z1 AGV1 tertahan" in rendered["traffic_z1_stuck"]["text"]
    assert "konflik cluster" in rendered["traffic_conflict"]["text"]


def test_zone_errors_have_their_own_words(rendered):
    assert "Izin cluster dicabut saat AGV di dalam cluster: AGV berhenti" in rendered["zone_release_lost"]["text"]
    assert "Stasiun menolak permintaan cluster" in rendered["zone_rejected"]["text"]


# -- owner, 2026-12-03: drive voltage --------------------------------------------------------------------------------
def test_each_agvs_voltage_sits_right_of_the_traffic_title_agv1_first(rendered):
    assert rendered["power_ok_and_low"]["power"] == [["AGV1 49.1 V", "tag-ok"], ["AGV2 47.6 V rendah", "tag-warn"]]
    assert rendered["power_trip_and_absent"]["power"] == [
        ["AGV1 45.8 V: isi baterai, tidak bisa start", "tag-bad"], ["AGV2 -- V (tidak dikirim)", "tag-plain"]]


def test_a_driving_agvs_sag_is_not_called_low(rendered):
    assert rendered["power_driving_and_link"]["power"][0] == ["AGV1 45.8 V (jalan)", "tag-plain"]


def test_an_agv_out_of_contact_never_shows_an_old_voltage(rendered):
    assert rendered["power_driving_and_link"]["power"][1] == ["AGV2 -- V", "tag-away"]
    assert rendered["power_bad_value"]["power"][0] == ["AGV1 -- V (nilai salah)", "tag-bad"]


def test_a_voltage_change_alone_updates_the_chip(rendered):
    # The traffic block is unchanged from the case before, so only the power builder runs.
    assert rendered["power_changed_only"]["power"][0] == ["AGV1 49.0 V", "tag-ok"]
    assert "LALU LINTAS HOME" in rendered["power_changed_only"]["pages"]["lalu-lintas"].upper()



def _count_loads(tmp_path, version_for_poll):
    """Loads the real page from a server whose nth /api/state reply carries version_for_poll(n) as X-Page-Version
    (None: no header). Returns (page loads, polls)."""
    page = (ROOT / "web" / "index.html").read_bytes()
    hits = {"page": 0, "state": 0}
    reply = json.dumps({"modules": [], "calling": CASES["ok"]}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            version = None
            if self.path == "/":
                hits["page"] += 1
                body, kind = page, "text/html; charset=utf-8"
            else:
                hits["state"] += 1
                body, kind, version = reply, "application/json", version_for_poll(hits["state"])
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            if version:
                self.send_header("X-Page-Version", version)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        dump_dom(f"http://127.0.0.1:{httpd.server_address[1]}/", tmp_path, budget_ms=3000)
    finally:
        httpd.shutdown()
        httpd.server_close()
    return hits["page"], hits["state"]


def test_the_page_reloads_itself_when_the_page_on_disk_changes(tmp_path):
    """Owner, 2026-12-03: after a station restart the kiosk kept running the old screen code."""
    pages, polls = _count_loads(tmp_path, lambda n: "aaaaaaaaaaaa" if n <= 3 else "bbbbbbbbbbbb")
    assert polls > 4
    assert pages == 2  # loaded once, reloaded once for the new page, and no reload loop after it


@pytest.mark.parametrize("version", [None, "aaaaaaaaaaaa"])
def test_the_page_never_reloads_while_the_version_stays(tmp_path, version):
    # None: no header, as from the monitor with calling off.
    pages, polls = _count_loads(tmp_path, lambda n: version)
    assert polls > 4 and pages == 1


# -- owner, 2026-12-08: Operasi holds what the operator acts on, the rest is on tabs (docs/plans/WEB-PAGES-PLAN.md) ----
def test_operasi_never_shows_the_station_status(rendered):
    """Q5, "can I trust the screen", is not the operator's question: the strip is on the Status tab."""
    for name, result in rendered.items():
        if name == "dead":
            continue
        for words in ("Status stasiun", "Module ", "Order aktif", "Order nonaktif", "Tulis LED", "ONLINE, AUTOMATIC"):
            assert words not in result["text"], (name, words)
    assert "Module 2/2" in rendered["ok"]["pages"]["status"] and "AGV1: ONLINE, AUTOMATIC" in rendered["ok"]["pages"]["status"]


def test_the_status_badge_counts_what_is_wrong(rendered):
    assert rendered["ok"]["badges"]["status"] == ["1", "badge warn"]  # LED writes off
    assert rendered["flags_off"]["badges"]["status"] == ["2", "badge warn"]
    assert rendered["stale"]["badges"]["status"] == ["1", "badge warn"]  # out of range is not a fault
    assert rendered["ok"]["badges"]["operasi"][0] == ""


def test_operasi_shows_no_normal_facts(rendered):
    for name, result in rendered.items():
        assert "Trolley: tidak ada" not in result["text"] and "Trolley: ada" not in result["text"], name
        assert "Field: bersih" not in result["text"], name
    assert "Field: bersih" in rendered["ok"]["pages"]["status"]
    assert 'class="facts"' not in rendered["at_pickup"]["currentHtml"]  # nothing wrong: no row at all


def test_every_card_names_its_agv_when_there_are_two(rendered):
    """Owner, 2026-12-23: the card to hitch now moves to the top, so its place does not tell which AGV it is."""
    for name in ("two_agvs", "two_agvs_queue", "traffic_held", "traffic_reasons"):
        titles = [p["text"].splitlines()[0].lower() for p in rendered[name]["panels"]]
        assert [title.split(": ")[0] for title in titles] == ["agv1", "agv2"], name
    assert [p["text"].splitlines()[0].lower() for p in rendered["traffic_reasons"]["panels"]] == [
        "agv1: panggilan saat ini", "agv2: panggilan saat ini"]


def test_the_top_row_always_shows_both_voltages(rendered):
    """Owner, 2026-12-23: left of the clock, on every tab. Low colours only at rest, and never an old voltage."""
    assert rendered["power_ok_and_low"]["headPower"] == [["AGV1 49.1 V", ""], ["AGV2 47.6 V", "low"]]
    assert rendered["power_trip_and_absent"]["headPower"] == [["AGV1 45.8 V", "bad"], ["AGV2 -- V", "bad"]]
    assert rendered["power_driving_and_link"]["headPower"] == [["AGV1 45.8 V", ""], ["AGV2 -- V", "away"]]
    assert rendered["power_changed_only"]["headPower"][0] == ["AGV1 49.0 V", ""]


def test_a_banner_shows_on_every_tab(rendered):
    for tab, text in rendered["banner_red"]["pages"].items():
        assert "MRU2 trip aborted at ATT." in text, tab
    for tab, text in rendered["alert_red"]["pages"].items():
        assert "daftar panggilan tidak tersimpan" in text, tab


def test_operasi_has_a_voltage_line_only_when_too_low_to_start(rendered):
    assert "AGV2 47.6 V" not in rendered["power_ok_and_low"]["text"]
    assert "AGV1 49.1 V" not in rendered["power_ok_and_low"]["text"]
    assert "AGV1 45.8 V: isi baterai, tidak bisa start" in rendered["power_trip_and_absent"]["text"]
    assert "-- V" not in rendered["power_trip_and_absent"]["text"]
    assert " V" not in rendered["power_driving_and_link"]["text"].replace("AGV", "")  # driving: the voltage sags
    assert "AGV1 49.1 V" in rendered["power_ok_and_low"]["pages"]["status"]


def test_riwayat_lists_every_ended_call(rendered):
    page = rendered["recent"]["pages"]["riwayat"]
    assert "08:10:05" in page and "Selesai" in page and "Terhenti" in page and "Dibatalkan" in page
    assert page.index("BTU5") < page.index("MRU2") < page.index("MRU4")
    assert "BTU5" not in rendered["recent"]["text"]
    assert "Belum ada panggilan selesai" in rendered["ok"]["pages"]["riwayat"]


def test_machines_and_io_are_off_operasi(rendered):
    assert "LED akan" not in rendered["ok"]["text"] and "LED akan" in rendered["ok"]["pages"]["mesin"]


def test_a_tap_right_after_an_automatic_return_is_swallowed(harness):
    assert harness["guard"] == {"swallowed": True, "after": True}


def _tab_shown(dom, tab):
    return (re.search(rf'<section class="page" data-tab="{tab}"(?![^>]*\bhidden\b)[^>]*>', dom) is not None
            and re.search(rf'<button data-tab="{tab}" aria-selected="true"', dom) is not None)


def test_the_tab_survives_a_reload(tmp_path):
    server = _FixedServer(dict(MODULES, calling=CASES["ok"]))
    try:
        dom = dump_dom(server.url + "#mesin", tmp_path, budget_ms=1500)
    finally:
        server.close()
    assert _tab_shown(dom, "mesin") and not _tab_shown(dom, "operasi")
    assert re.search(r'<section id="io-view"[^>]*\bhidden\b', dom)


def test_the_page_returns_to_operasi_after_30_s_untouched(tmp_path):
    server = _FixedServer(dict(MODULES, calling=CASES["ok"]))
    try:
        early = dump_dom(server.url + "#io", tmp_path, budget_ms=25000)
        late = dump_dom(server.url + "#io", tmp_path, budget_ms=33000)
    finally:
        server.close()
    assert not re.search(r'<section id="io-view"[^>]*\bhidden\b', early) and not _tab_shown(early, "operasi")
    assert _tab_shown(late, "operasi") and re.search(r'<section id="io-view"[^>]*\bhidden\b', late)


def test_the_pc_tab_shows_the_pcs_health(rendered):
    page = rendered["pc_ok"]["pages"]["pc"]
    for words in ("57 °C", "tertinggi 69", "61 °C", "18 % (sisa 78 GB)", "5,9 GB", "1 Gb/s", "tidak terhubung",
                  "10 Des 07.53", "4 kali / 30 hari"):
        assert words in page, words
    assert rendered["pc_ok"]["pcTab"] and rendered["pc_ok"]["badges"]["pc"][0] == ""
    assert "tag-" not in rendered["pc_ok"]["pcHtml"]
    assert "57 °C" not in rendered["pc_ok"]["text"]  # not on Operasi


def test_pc_problems_are_counted_and_the_serious_ones_are_on_every_tab(rendered):
    case = rendered["pc_bad"]
    assert case["badges"]["pc"] == ["10", "badge bad"]
    for tab, text in case["pages"].items():
        assert "Panggil teknisi: " + "; ".join(PC_ALERTS) in text, tab
    for words in PC_ALERTS:
        assert words not in rendered["pc_ok"]["text"]


def test_a_pc_reading_that_failed_is_grey_never_normal(rendered):
    case = rendered["pc_unreadable"]
    assert case["pages"]["pc"].count("tidak terbaca") == 2 and case["badges"]["pc"][0] == ""
    assert "57 °C" in case["pages"]["pc"]


def test_stale_pc_readings_show_no_value(rendered):
    case = rendered["pc_stale"]
    assert case["pages"]["pc"].count("tidak terbaca") == 15 and "°C" not in case["pages"]["pc"]
    assert case["badges"]["pc"] == ["1", "badge warn"]


def test_the_pc_tab_works_with_the_core_dead(rendered):
    case = rendered["pc_core_dead"]
    assert "96 °C" in case["pages"]["pc"] and "STASIUN TIDAK BERJALAN" in case["pages"]["pc"]
    assert PC_ALERTS[0] in case["text"] and case["badges"]["pc"] == ["1", "badge bad"]


def test_no_pc_tab_when_the_station_does_not_measure_the_pc(rendered):
    case = rendered["pc_absent"]  # right after cases that had one
    assert not case["pcTab"] and case["badges"]["pc"][0] == "" and case["pcHtml"] == ""
    assert PC_ALERTS[0] not in case["text"]


def test_pc_values_go_when_the_server_goes(tmp_path):
    """Through the real page: one good reply, then errors."""
    replies = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                status, body, kind = 200, (ROOT / "web" / "index.html").read_bytes(), "text/html; charset=utf-8"
            else:
                replies.append(1)
                status, kind = (200 if len(replies) == 1 else 500), "application/json"
                body = json.dumps(dict(MODULES, calling=CASES["ok"], pc=pc_doc(PC_ALERTS[:1]))).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        dom = dump_dom(f"http://127.0.0.1:{httpd.server_address[1]}/#pc", tmp_path, budget_ms=2000)
    finally:
        httpd.shutdown()
        httpd.server_close()
    cards = dom.split('id="pc-cards"', 1)[1].split("</section>", 1)[0]
    assert len(replies) > 1 and "SERVER TIDAK TERHUBUNG" in dom
    assert cards.count("tidak terbaca") == 15 and PC_ALERTS[0] not in dom.split("<script>", 1)[0]


# -- Owner, 2026-12-10: one glance says which trolley to take now ----------------------------------------------------
def test_only_the_trip_at_the_store_is_bright(rendered):
    panels = {p["id"]: p for p in rendered["glance"]["panels"]}
    assert panels["current"]["cls"].split()[-1] == "later" and "SUDAH BERANGKAT" in panels["current"]["text"].upper()
    hitch = panels["current-agv2"]
    assert hitch["cls"].split()[-1] == "hitch" and "AMBIL SEKARANG" in hitch["text"].upper()
    for name, words in (("at_pickup", "hitch"), ("to_pickup", "hitch"), ("pair_pickup", "hitch"), ("to_machine", "later"),
                        ("pair_near_release", "later"), ("stale", "frozen"), ("ok", "current-panel")):
        assert rendered[name]["current"].split()[-1] == words, name


def test_a_trolley_that_is_not_to_be_taken_has_no_tile_colour(rendered):
    assert "t-orange" not in rendered["glance_left"]["currentHtml"] and ">E<" in rendered["glance_left"]["currentHtml"]
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'element("div", "queue-type", call.type' in page  # the queue: no tile colour either


# -- Layanan: one AGV serves every machine (owner, 2026-12-31) ----------------
def test_serving_buttons_say_what_is_on_and_what_is_locked(harness):
    s = harness["order"]["serving"]
    normal, all_on = s["serve_normal"]["buttons"], s["serve_all"]["buttons"]
    assert [b[1:] for b in normal] == [[True, "true"], [False, "false"], [True, "false"]]
    assert [b[1:] for b in all_on] == [[False, "false"], [True, "true"], [True, "false"]]
    assert "AGV2 SEMUA MESIN" in normal[1][0].upper() and "belum diizinkan" in normal[2][0]


def test_serving_line_is_on_the_screen_only_while_it_lasts(harness):
    s = harness["order"]["serving"]
    assert s["serve_normal"]["line"] is None and s["serve_all"]["line"] == "AGV2 melayani semua mesin."
    assert s["serve_gone"]["line"].endswith("AGV1 perlu dilepaskan: Teknisi, Layanan")
    assert s["dead"] == [True, True] and s["oldStation"]


def test_serving_says_what_the_other_agv_still_holds(harness):
    s = harness["order"]["serving"]
    assert "tidak menghalangi" in s["serve_all"]["off"] and not s["serve_all"]["release"]
    assert "menyelesaikan trip BTU20, BTU21" in s["serve_trip"]["off"] and not s["serve_trip"]["release"]
    assert "42 s" in s["serve_wait"]["off"] and not s["serve_wait"]["release"]
    assert "panggilan BTU20 dan jalur berangkat (Z1) dan cluster" in s["serve_gone"]["off"] and s["serve_gone"]["release"]


def test_serving_asks_once_and_posts_once(harness):
    s = harness["order"]["serving"]
    want = ["/api/serving", json.dumps({"serve_all": "agv2", "floor_checked": True}, separators=(",", ":"))]
    assert s["releasePosted"] == [want] and s["afterNo"] == 1 and s["posted"] == [want]
    assert len(s["questions"]) == 3  # Lepaskan, then no, then yes
    assert "AGV1" in s["questions"][1] and "di home" in s["questions"][1] and "Sudah dicek di lantai?" in s["questions"][1]


def test_the_agv_that_serves_nothing_says_so_on_operasi(rendered):
    assert "Tidak melayani mesin" in rendered["serve_all"]["text"]
