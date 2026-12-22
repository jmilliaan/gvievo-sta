"""Hardening plan H2: no message from an AGV can stop station-core, and one that cannot be read never frees CLUSTER."""
import copy
import json
import os
import random

import pytest

from station import contract
from station.traffic import Traffic
from station_helpers import connect, connection_message, idle_doc, state_message, trip_doc
from station_rig import press_event
from test_power_loss import two_agvs
from test_traffic import HOME_BOUND, OTHER, answers, cluster, entry, feed

STATE = "vda5050/v3/gvi/agv2/state"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "fsync", lambda fd: None)  # thousands of saves
    instance = two_agvs(tmp_path)
    yield instance
    instance.close()


def bad_zones():
    return {
        "list id": [dict(entry(HOME_BOUND), requestId=["x"])], "dict id": [dict(entry(HOME_BOUND), requestId={})],
        "number id": [dict(entry(HOME_BOUND, "GRANTED"), requestId=5)], "null id": [dict(entry(HOME_BOUND), requestId=None)],
        "no id": [{"requestStatus": "REQUESTED"}], "not an object": ["x"], "null": None, "text": "x", "object": {},
    }


@pytest.mark.parametrize("name", bad_zones())
def test_a_zone_request_that_cannot_be_read_is_no_release_and_no_crash(rig, name):
    feed(rig, "agv2", entry(HOME_BOUND))
    feed(rig, "agv2", entry(HOME_BOUND, "GRANTED"))
    assert cluster(rig)["holder"] == "agv2"
    rig.feed(state_message(rig, dict(idle_doc(), serialNumber="agv2", zoneRequests=bad_zones()[name]), topic=STATE))
    rig.clock.advance(contract.TIE_S + 1)
    feed(rig, "agv1", entry(OTHER))
    rig.clock.advance(contract.TIE_S + 1)
    feed(rig, "agv1", entry(OTHER))
    assert cluster(rig)["holder"] == "agv2" and {g for _s, _r, g in answers(rig, "agv1")} == {"QUEUED"}
    assert [e["why"] for e in rig.log_events() if e["event"] == "message_dropped"] == [
        "zoneRequests is not a list of objects with a requestId"]


@pytest.mark.parametrize("payload", [b"", b"\xff\xfe", b"[" * 200000, b"null", b"[]", b"1" * 5000, b"NaN"])
@pytest.mark.parametrize("name", ["state", "connection"])
def test_rubbish_is_dropped(rig, name, payload):
    rig.feed(("mqtt_message", f"vda5050/v3/gvi/agv2/{name}", payload, False, rig.clock()))
    assert [e["event"] for e in rig.log_events()].count("message_dropped") == 1


def test_a_request_number_of_thousands_of_digits_is_rejected(rig):
    request_id = HOME_BOUND.rsplit(":", 1)[0] + ":" + "9" * 5000
    feed(rig, "agv2", entry(request_id))
    assert answers(rig, "agv2") == [("agv2", request_id, "REJECTED")]


GARBAGE = [None, True, 0, -1, 10 ** 30, 1.5, "", "x", "\0", "agv1", [], ["x"], {}, {"x": []}, [[]], [{}], [None],
           "FINISHED", "RUNNING", "STARTUP", "MRU1+MRU1-x", ":CLUSTER:1", HOME_BOUND, OTHER]


def spots(value, path=()):
    """Every place in a message that can be changed."""
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, inner in list(items):
        yield path + (key,)
        yield from spots(inner, path + (key,))


def spoil(rng, doc):
    doc = copy.deepcopy(doc)
    for _ in range(rng.choice([1, 1, 1, 2, 4])):
        path = rng.choice(list(spots(doc)))
        inner = doc
        for key in path[:-1]:
            inner = inner[key]
        if rng.random() < 0.15:
            del inner[path[-1]]
        else:
            inner[path[-1]] = copy.deepcopy(rng.choice(GARBAGE))
    return doc


@pytest.mark.parametrize("seed", range(8))
def test_no_spoilt_message_stops_the_core(rig, seed):
    """Real messages with random parts removed or replaced. Any exception here would be station-core dying."""
    rng = random.Random(seed)
    stages = ["TO_PICKUP", "AT_PICKUP", "TO_MACHINE", "AT_RELEASE", "TURNING", "AT_ATTACH", "RETURNING", "Closed"]
    machines = {"agv1": "MRU1", "agv2": "STU7"}
    taken = 0
    for step in range(400):
        serial = rng.choice(["agv1", "agv2"])
        calls = [x for x in rig.station.calls.open_calls() if x.agv == serial and x.order_id]
        order_id = calls[0].order_id if calls else f"{machines[serial]}-20261222T080000"
        doc = rng.choice([idle_doc(), trip_doc(rng.choice(stages), order_id)])
        doc["serialNumber"] = serial
        doc["zoneRequests"] = [entry(f"{order_id}:CLUSTER:{rng.choice([1, 2])}", rng.choice(["REQUESTED", "GRANTED", "REVOKED"]))
                               for _ in range(rng.choice([0, 1, 1, 2]))]
        doc["errors"] = doc["errors"] + [{"errorType": rng.choice(["NOT_READY", "AGV_HOLD", "ORDER_REFUSED", "TRIP_ABORTED"]),
                                          "errorLevel": "WARNING", "errorDescription": "x", "errorReferences": [
                                              {"referenceKey": k, "referenceValue": v} for k, v in
                                              (("orderId", order_id), ("reason", "X"), ("holdCause", "field"))]}]
        if rng.random() < 0.8:
            doc = spoil(rng, doc)
        topic = f"vda5050/v3/gvi/{serial}/state"
        before = rig.station.views[serial].last_state
        rig.feed(state_message(rig, doc, topic=topic))
        taken += rig.station.views[serial].last_state is not before
        if step % 9 == 0:
            message = connection_message(rng.choice(["ONLINE", "OFFLINE"]), serial)
            body = spoil(rng, json.loads(message[2])) if rng.random() < 0.5 else json.loads(message[2])
            rig.feed((*message[:2], json.dumps(body).encode(), *message[3:]))
        if step % 40 == 0:
            rig.feed(press_event(rng.choice(["MRU1", "MRU2", "STU7", "BTU9"]), "A", rise=step + 1))
        rig.clock.advance(rng.choice([0.1, 1, 1, 5]))
        json.dumps(rig.snapshot())  # what the page gets
        saved = json.loads(json.dumps(rig.station.traffic.to_dict()))
        Traffic(rig.cc.agvs, 0.0, Traffic.parse_saved(saved))  # and what the next start loads
    assert taken > 100  # or the messages never reached the code this is about
    failed = [e["traceback"][-400:] for e in rig.log_events() if e["event"] == "records_failed"]
    assert not failed, failed[0]
