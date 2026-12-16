"""FAKE AGV. A real MQTT client that behaves as the contract says, with no AGV code.

It proves the station against the contract. It does NOT prove the real AGV: the hardware tests still have to
happen. CLI, to drive the screen by hand: python3 tools/tests/fake_agv.py --port 18830 --password ...
"""
import argparse
import json
import re
import threading
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

STATE_PERIOD_S = 0.2
RECENT_S = 5.0
_ORDER_ID = re.compile(r"^MRU[1-4](\+MRU[1-4])?-")


def _stamp():
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _ref(key, value):
    return {"referenceKey": key, "referenceValue": value}


def _error(kind, *references, level="WARNING"):
    return {"errorType": kind, "errorLevel": level, "errorReferences": list(references)}


class FakeAgv:
    def __init__(self, port, password, serial="agv1", host="127.0.0.1", username="agv1", manufacturer="gvi"):
        self.host, self.port, self.password, self.username = host, port, password, username
        self.serial, self.manufacturer = serial, manufacturer
        self.client = None
        self.lock = threading.RLock()
        self.headers = {}
        self.sent_state_headers = []
        self.orders = []
        self.instant = []
        self.paused = False
        self.stop_thread = threading.Event()
        self.thread = None
        self.connected = threading.Event()
        # Inputs behind NOT_READY. A free AGV by default.
        self.trolley = "none"    # none, present, or None for not reporting
        self.rear_field = True   # True clear, False not clear, None unknown
        self.mode = "AUTOMATIC"
        self.settling = False
        self.at_home = True
        self.fault = False
        self.holdoff = False
        self.refuse = None
        self._reset_order()

    def _reset_order(self):
        self.order_id = ""
        self.last_node, self.last_seq = "", 0
        self.nodes, self.edges, self.actions, self.instant_states = [], [], [], []
        self.errors, self.driving, self.current_action, self.warning = [], False, None, False

    # -- connection ----------------------------------------------------------
    def _topic(self, name):
        return f"vda5050/v3/{self.manufacturer}/{self.serial}/{name}"

    def _next_header(self, name):
        number = self.headers.get(name, 0)
        self.headers[name] = number + 1
        return number

    def _connection(self, value, header=None):
        return json.dumps({
            "headerId": self._next_header("connection") if header is None else header, "timestamp": _stamp(),
            "version": "3.0.0", "manufacturer": self.manufacturer, "serialNumber": self.serial,
            "connectionState": value,
        })

    def connect(self):
        """Contract order: connect with the last will set, subscribe, ONLINE, state."""
        self.connected.clear()
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"gvi-{self.serial}",
                             protocol=mqtt.MQTTv311, clean_session=True)
        client.username_pw_set(self.username, self.password)
        client.will_set(self._topic("connection"), self._connection("CONNECTION_BROKEN", 0), qos=1, retain=True)
        client.reconnect_delay_set(1, 1)
        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.connect(self.host, self.port, keepalive=10)
        client.loop_start()
        self.client = client
        self.connected.wait(5)
        if self.thread is None or not self.thread.is_alive():
            self.stop_thread.clear()
            self.thread = threading.Thread(target=self._publisher, daemon=True)
            self.thread.start()
        return self

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        client.subscribe(self._topic("order"), qos=0)
        client.subscribe(self._topic("instantActions"), qos=0)
        client.publish(self._topic("connection"), self._connection("ONLINE"), qos=1, retain=True)
        self.connected.set()
        self.publish_state()

    def disconnect_orderly(self):
        self.client.publish(self._topic("connection"), self._connection("OFFLINE"), qos=1, retain=True).wait_for_publish(2)
        self._end_client(clean=True)

    def kill(self):
        """Abrupt: the broker sends the last will."""
        self._end_client(clean=False)

    def _end_client(self, clean):
        self.stop_thread.set()
        if self.thread:
            self.thread.join(1)
        client, self.client = self.client, None
        if clean:
            client.disconnect()
        else:
            client._sock_close()
        client.loop_stop()

    # -- state ---------------------------------------------------------------
    def not_ready_reasons(self):
        if self.order_id and self.nodes:
            return []
        reasons = []
        if self.mode != "AUTOMATIC":
            reasons.append("NOT_AUTO")
        if not self.at_home:
            reasons.append("NOT_AT_HOME")
        if self.fault:
            reasons.append("FAULT")
        reasons += {"present": ["TROLLEY_PRESENT"], None: ["TROLLEY_UNKNOWN"]}.get(self.trolley, [])
        reasons += {False: ["REAR_FIELD_NOT_CLEAR"], None: ["REAR_FIELD_UNKNOWN"]}.get(self.rear_field, [])
        if self.settling:
            reasons.append("SETTLING")
        if self.holdoff:
            reasons.append("HOLDOFF")
        return reasons

    def state_doc(self):
        reasons = self.not_ready_reasons()
        errors = list(self.errors)
        if reasons:
            errors.insert(0, _error("NOT_READY", *[_ref("reason", r) for r in reasons]))
        doc = {
            "headerId": 0, "timestamp": _stamp(), "version": "3.0.0", "manufacturer": self.manufacturer,
            "serialNumber": self.serial, "orderId": self.order_id, "orderUpdateId": 0, "lastNodeId": self.last_node,
            "lastNodeSequenceId": self.last_seq,
            "nodeStates": [{"nodeId": n["nodeId"], "sequenceId": n["sequenceId"], "released": True} for n in self.nodes],
            "edgeStates": [{"edgeId": e["edgeId"], "sequenceId": e["sequenceId"], "released": True} for e in self.edges],
            "driving": self.driving,
            "actionStates": [dict(a) for a in self.actions],
            "instantActionStates": [dict(a) for a in self.instant_states],
            "powerSupply": {"stateOfCharge": 0, "charging": False},
            "operatingMode": self.mode, "errors": errors,
            "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": self.rear_field is not True},
        }
        if self.trolley == "none":
            doc["loads"] = []
        elif self.trolley == "present":
            doc["loads"] = [{"loadType": "TROLLEY", "loadPosition": "rear"}]
        return doc

    def publish_state(self):
        with self.lock:
            if self.paused or not self.client:
                return
            doc = self.state_doc()
            doc["headerId"] = self._next_header("state")
            self.sent_state_headers.append((doc["headerId"], time.monotonic()))
            del self.sent_state_headers[:-40]
            self.client.publish(self._topic("state"), json.dumps(doc), qos=0)

    def _publisher(self):
        while not self.stop_thread.wait(STATE_PERIOD_S):
            self.publish_state()

    def pause_publishing(self, paused=True):
        self.paused = paused

    # -- what it received ----------------------------------------------------
    def received_orders(self):
        return list(self.orders)

    def received_instant_actions(self):
        return list(self.instant)

    def _on_message(self, client, userdata, message):
        if message.retain:
            return  # check 0: discard with no effect and no report
        doc = json.loads(message.payload)
        with self.lock:
            if message.topic.endswith("/order"):
                self.orders.append(doc)
                self._on_order(doc)
            else:
                self.instant.append(doc)
                self._on_instant(doc)
        self.publish_state()

    def _refuse(self, doc, kind, reason):
        self.errors = [e for e in self.errors if e["errorType"] not in (
            "VALIDATION_FAILURE", "INVALID_ORDER_ACTION", "SAME_ORDER_UPDATE_ID", "STALE_ORDER", "OTHER_ORDER_ACTIVE",
            "MOBILE_ROBOT_NOT_AVAILABLE", "START_NODE_OUT_OF_RANGE", "NO_ROUTE_TO_TARGET", "DEPARTURE_REFUSED")]
        self.errors.append(_error(kind, _ref("orderId", doc["orderId"]), _ref("orderUpdateId", "0"), _ref("reason", reason)))

    def _on_order(self, doc):
        order_id = doc["orderId"]
        if order_id == self.order_id:
            return  # check 2: a duplicate is ignored with no error
        recent = {h for h, t in self.sent_state_headers if time.monotonic() - t <= RECENT_S}
        if doc.get("seenStateHeaderId") not in recent:
            self._refuse(doc, "STALE_ORDER", "seenStateHeaderId")
            return
        if self.refuse:
            kind, reason = self.refuse
            self.refuse = None
            self._refuse(doc, kind, reason)
            return
        if self.order_id and self.nodes:
            self._refuse(doc, "OTHER_ORDER_ACTIVE", "ORDER_ACTIVE")
            return
        if self.mode != "AUTOMATIC":
            self._refuse(doc, "MOBILE_ROBOT_NOT_AVAILABLE", "NOT_AUTO")
            return
        if not self.at_home:
            self._refuse(doc, "START_NODE_OUT_OF_RANGE", "NOT_AT_HOME")
            return
        reasons = self.not_ready_reasons()
        if reasons:
            self._refuse(doc, "DEPARTURE_REFUSED", reasons[0])
            return
        self.order_id = order_id
        self.errors, self.instant_states = [], []
        self.last_node, self.last_seq = doc["nodes"][0]["nodeId"], 0
        self.nodes, self.edges = list(doc["nodes"][1:]), list(doc["edges"])
        self.actions = [
            {"actionId": action["actionId"], "actionType": "waitForTrigger", "actionStatus": "WAITING"}
            for node in doc["nodes"] for action in node["actions"]
        ]
        self.at_home = False
        self.warning = True
        self.driving = False

    def _on_instant(self, doc):
        for action in doc["actions"]:
            action_id = action["actionId"]
            if any(a["actionId"] == action_id for a in self.instant_states):
                continue  # the AGV acts once per actionId
            order_id = action["actionParameters"][0]["value"]
            if order_id != self.order_id or not self.nodes:
                self._instant_failed(action_id, order_id, "NO_ORDER_TO_CANCEL")
            elif self.warning and self.last_seq == 0:
                self.instant_states.append({"actionId": action_id, "actionType": "cancelOrder", "actionStatus": "FINISHED"})
                self.nodes, self.edges, self.driving, self.warning = [], [], False, False
                self._fail_actions()
                self.at_home = True
                self.settling = True
            elif self.knows_end_trip and {"key": "endTrip", "value": "true"} in action["actionParameters"]:
                if self.driving:
                    self._instant_failed(action_id, order_id, "CANCEL_REFUSED", "MOVING")
                    continue
                self.instant_states.append({"actionId": action_id, "actionType": "cancelOrder", "actionStatus": "FINISHED"})
                self.nodes, self.edges, self.warning, self.current_action = [], [], False, None
                self._fail_actions()
                self.errors.append(_error("TRIP_ABORTED", _ref("orderId", order_id), level="CRITICAL"))
                self.at_home = False
            else:
                self._instant_failed(action_id, order_id, "CANCEL_REFUSED")

    knows_end_trip = True  # False: AGV software from before docs/agv/agv-prompt-end-trip.md

    def _instant_failed(self, action_id, order_id, kind, reason=None):
        self.instant_states.append({"actionId": action_id, "actionType": "cancelOrder", "actionStatus": "FAILED"})
        extra = [_ref("reason", reason)] if reason else []
        self.errors.append(_error(kind, _ref("actionId", action_id), _ref("orderId", order_id), *extra))

    def _fail_actions(self):
        for action in self.actions:
            if action["actionStatus"] != "FINISHED":
                action["actionStatus"] = "FAILED"

    # -- operator and vehicle ------------------------------------------------
    def _changed(self):
        self.publish_state()

    def set_trolley(self, value):
        with self.lock:
            self.trolley = value
        self._changed()

    def set_rear_field(self, value):
        with self.lock:
            self.rear_field = value
        self._changed()

    def set_mode(self, value):
        with self.lock:
            self.mode = value
        self._changed()

    def set_settling(self, value):
        with self.lock:
            self.settling = value
        self._changed()

    def set_at_home(self, value):
        with self.lock:
            self.at_home = value
        self._changed()

    def set_fault(self, value):
        with self.lock:
            self.fault = value
        self._changed()

    def refuse_next(self, error_type, reason):
        self.refuse = (error_type, reason)

    def _action(self, suffix):
        for action in self.actions:
            if action["actionId"].endswith(f":{suffix}"):
                return action
        raise AssertionError(f"no action {suffix}")

    def arrive(self):
        """Reach the next stop. A node and the edge leading to it go together."""
        with self.lock:
            self.warning = False
            node = self.nodes.pop(0)
            self.edges.pop(0)
            self.last_node, self.last_seq = node["nodeId"], node["sequenceId"]
            self.driving = False
            self.errors = [e for e in self.errors if e["errorType"] != "START_REFUSED"]
            if node["actions"]:
                self.current_action = node["actions"][0]["actionId"].rsplit(":", 1)[1]
                self._action(self.current_action)["actionStatus"] = "RUNNING"
            else:
                self.current_action = None
                self.at_home = True
        self._changed()

    def press_start(self):
        """True if it passes. Refused as contract section 7 says: the action stays RUNNING."""
        with self.lock:
            kind = self.current_action.split("-")[0]
            # A pair (contract v1.2 proposal): at the near release one trolley is still towed for the far machine.
            later_release = any(a["actionStatus"] == "WAITING" and ":MW" in a["actionId"] for a in self.actions)
            need_trolley = kind in ("ATT", "ME") or (kind == "MW" and later_release)
            reason = None
            if kind == "R2":
                pass  # a BTU swap stop has no trolley interlock (AGV plan O10, contract v1.3 section 7)
            elif self.trolley is None:
                reason = "TROLLEY_UNKNOWN"
            elif need_trolley and self.trolley != "present":
                reason = "NO_TROLLEY"
            elif not need_trolley and self.trolley == "present":
                reason = "TROLLEY_STILL_ON"
            self.errors = [e for e in self.errors if e["errorType"] != "START_REFUSED"]
            if reason:
                self.errors.append(_error(
                    "START_REFUSED", _ref("nodeId", self.last_node),
                    _ref("actionId", self._action(self.current_action)["actionId"]), _ref("reason", reason)))
        self._changed()
        return reason is None

    def warning_done(self):
        """The warning ends and it moves. The action is FINISHED only now, not at the press."""
        with self.lock:
            if self.current_action:
                self._action(self.current_action)["actionStatus"] = "FINISHED"
            self.current_action = None
            self.driving = True
            self.warning = False
        self._changed()

    def cancel_warning(self, reason):
        """The warning at home stops. The order ends with no motion and the error stays."""
        with self.lock:
            order_id = self.order_id
            self.nodes, self.edges, self.driving, self.warning = [], [], False, False
            self._fail_actions()
            self.errors.append(_error("DEPARTURE_CANCELLED", _ref("orderId", order_id), _ref("reason", reason)))
            self.at_home = True
            self.holdoff = True
        self._changed()

    def abort(self, reason="FAULT", with_fault=False):
        with self.lock:
            order_id = self.order_id
            self.nodes, self.edges, self.driving = [], [], False
            self._fail_actions()
            self.errors.append(_error("TRIP_ABORTED", _ref("orderId", order_id), level="CRITICAL"))
            if with_fault:
                self.errors.append(_error("AGV_FAULT", _ref("code", reason), level="CRITICAL"))
                self.fault = True
            self.at_home = False
        self._changed()

    def restart(self):
        """Process restart: STARTUP first, order lost, headerId from 0, not at home until someone says so."""
        with self.lock:
            self.headers = {}
            self.mode = "STARTUP"
            self.publish_state()
            self._reset_order()
            self.at_home = False
            self.mode = "AUTOMATIC"
        self.client.publish(self._topic("connection"), self._connection("ONLINE"), qos=1, retain=True)
        self._changed()

    def run_trip(self, on_stage=None):
        """The whole happy path. `on_stage(name)` lets a test look at each stage."""
        def stage(name):
            if on_stage:
                on_stage(name)

        stage("TO_PICKUP")
        self.arrive()
        stage("AT_PICKUP")
        self.set_trolley("present")
        assert self.press_start()
        self.warning_done()
        stage("TO_MACHINE")
        self.arrive()
        stage("AT_RELEASE")
        self.set_trolley("none")
        assert self.press_start()
        self.warning_done()
        stage("TURNING")
        self.arrive()
        stage("AT_ATTACH")
        self.set_trolley("present")
        assert self.press_start()
        self.warning_done()
        stage("RETURNING")
        self.arrive()
        stage("CLOSED")
        self.set_trolley("none")


    def run_pair_trip(self, on_stop=None):
        """A pair, as the order lists it: ATT, near release, far release, U-turn, far take, near take, home.
        `on_stop(action)` lets a test look at each stop, called with "ATT", "MW-1", ..., then "HOME"."""
        for node in list(self.nodes):
            self.arrive()
            action = self.current_action
            if on_stop:
                on_stop(action or "HOME")
            if action is None:
                break
            kind = action.split("-")[0]
            later_release = any(a["actionStatus"] == "WAITING" and ":MW" in a["actionId"] for a in self.actions
                                if not a["actionId"].endswith(f":{action}"))
            self.set_trolley("present" if kind in ("ATT", "ME") or later_release else "none")
            assert self.press_start(), self.errors
            self.warning_done()
        self.set_trolley("none")

    def run_btu_trip(self, on_stop=None):
        """A BTU lap (contract v1.3), as the order lists it: ATT, each swap stop, home. No U-turn.
        `on_stop(action)` is called with "ATT", "R2-1", ..., then "HOME"."""
        for node in list(self.nodes):
            self.arrive()
            action = self.current_action
            if on_stop:
                on_stop(action or "HOME")
            if action is None:
                break
            self.set_trolley("present")
            assert self.press_start(), self.errors
            self.warning_done()
        self.set_trolley("none")


def _cli():
    parser = argparse.ArgumentParser(description="FAKE AGV for driving the screen by hand")
    parser.add_argument("--port", type=int, default=18830)
    parser.add_argument("--password", required=True)
    args = parser.parse_args()
    print("=== FAKE AGV. This is not the vehicle. ===", flush=True)
    agv = FakeAgv(args.port, args.password).connect()
    commands = {
        "a": agv.arrive, "s": agv.press_start, "w": agv.warning_done,
        "t": lambda: agv.set_trolley("present"), "n": lambda: agv.set_trolley("none"),
        "u": lambda: agv.set_trolley(None), "r": agv.restart, "x": lambda: agv.abort(),
    }
    print("a arrive, s START, w warning done, t trolley, n no trolley, u unknown, r restart, x abort, q quit", flush=True)
    while True:
        key = input("> ").strip()
        if key == "q":
            agv.disconnect_orderly()
            return
        if key in commands:
            print(commands[key](), flush=True)


if __name__ == "__main__":
    _cli()
