"""Messages for driving the core: each is a contract example with this test's order id filled in."""
import copy
import json

from contract_examples import examples

STATE_TOPIC = "vda5050/v3/gvi/agv1/state"
CONNECTION_TOPIC = "vda5050/v3/gvi/agv1/connection"
EXAMPLE_ID = "MRU3-20261105T081530"
_ALL = examples()
_header = {"n": 5000}


def _find(prefix):
    for title, doc in _ALL.items():
        if title == prefix or title.startswith(prefix + " ") or title.startswith(prefix + ","):
            return doc
    raise KeyError(prefix)


def idle_doc():
    return copy.deepcopy(_find("QUEUED, AGV free"))


def trip_doc(stage, order_id=EXAMPLE_ID, machine_n=None):
    """A contract example for one stage, for this order. `machine_n` rewrites the node names to that machine."""
    text = json.dumps(_find(stage)).replace(EXAMPLE_ID, order_id)
    if machine_n:
        text = text.replace("MW-3", f"MW-{machine_n}").replace("ME-3", f"ME-{machine_n}")
    return json.loads(text)


def state_message(rig, doc, topic=STATE_TOPIC):
    _header["n"] += 1
    body = dict(doc, headerId=doc.get("headerId") if doc.get("_keep") else _header["n"])
    body.pop("_keep", None)
    return ("mqtt_message", topic, json.dumps(body).encode(), False, rig.clock())


def connection_message(value="ONLINE", serial="agv1", header=0):
    doc = {"headerId": header, "timestamp": "2026-11-05T00:58:02.100Z", "version": "3.0.0", "manufacturer": "gvi",
           "serialNumber": serial, "connectionState": value}
    return ("mqtt_message", f"vda5050/v3/gvi/{serial}/connection", json.dumps(doc).encode(), True, 0.0)


def connect(rig):
    """What the link reports once the broker has delivered the retained ONLINE."""
    rig.station.put(("mqtt_connected",))
    return connection_message("ONLINE")


def free_agv(rig):
    """Connected, ONLINE, and a fresh free state, with the core stepped."""
    rig.feed(connect(rig), state_message(rig, idle_doc()))
    return rig


def refused(kind, order_id, reason="X"):
    doc = idle_doc()
    doc["errors"] = [{"errorType": kind, "errorLevel": "WARNING", "errorReferences": [
        {"referenceKey": "orderId", "referenceValue": order_id},
        {"referenceKey": "orderUpdateId", "referenceValue": "0"},
        {"referenceKey": "reason", "referenceValue": reason}]}]
    return doc
