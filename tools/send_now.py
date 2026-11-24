"""Sends the AGV to one or two machines NOW, ahead of the station's queue (owner, 2026-11-17).

    python3.11 tools/send_now.py MRU1 MRU2
    python3.11 tools/send_now.py BTU20
    python3.11 tools/send_now.py MRU3 --dry-run      (checks and prints the order, sends nothing)

MOVES THE REAL VEHICLE. Running it is the owner's approval.

What it does, in order:
1. Reads the AGV's live state from the broker (192.168.2.5, the station's credentials, its own client id).
   It refuses if the AGV is not AUTOMATIC or still has an order running. It never cancels a trip under way.
2. Cancels the station's waiting (QUEUED) calls for these machines, through the station's own cancel route, so the
   station does not serve them a second time after this trip. Waiting calls for other machines stay in the queue and
   go after this trip.
3. Publishes the order, built by station/orders.py from the live config (home and attach node), the same order a
   button press would send, with the live seenStateHeaderId.
4. Waits for the AGV's answer and prints it: accepted and driving, or the refusal with its reason.
The running station then takes the order over as its own calls (no trolley type), shows them, and drives the LEDs.
Every send is logged in logs/test_sender.log. Machines are one or two of one group: MRU1-4 or BTU9-24.
"""
import argparse
import json
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import paho.mqtt.client as mqtt  # noqa: E402

from station import orders  # noqa: E402

CLIENT_ID = "gvi-test-sender"  # never gvi-station: the broker would kick the station off
STATION = "http://127.0.0.1:8080"
LOG = ROOT / "logs" / "test_sender.log"


def machines_arg(names):
    groups = {orders.group_of(n) for n in names}
    if not 1 <= len(names) <= 2 or len(set(names)) != len(names) or None in groups or len(groups) != 1:
        raise SystemExit(f"give one or two machines of one group (MRU1-4 or BTU9-24), not {' '.join(names)}")
    return orders.circuit_order(names)


def station_get():
    try:
        with urllib.request.urlopen(f"{STATION}/api/state", timeout=3) as reply:
            return json.load(reply).get("calling") or {}
    except OSError:
        return None


def cancel_waiting(machines, say):
    """Cancels the station's QUEUED calls for these machines. Returns what it could not cancel."""
    calling = station_get()
    if calling is None:
        say("Station not reachable on 127.0.0.1:8080: no waiting calls cancelled.")
        return []
    failed = []
    for call in calling.get("queue") or []:
        if call.get("machine") in machines and call.get("state") == "QUEUED":
            request = urllib.request.Request(f"{STATION}/api/calls/{call['seq']}/cancel", data=b"", method="POST")
            try:
                with urllib.request.urlopen(request, timeout=3) as reply:
                    ok = json.load(reply).get("ok", False)
            except OSError as error:
                ok = False
                say(f"  cancel #{call['seq']} failed: {error}")
            say(f"Waiting call #{call['seq']} {call['machine']} {'cancelled' if ok else 'NOT cancelled'}: "
                "this trip serves it.")
            if not ok:
                failed.append(call["seq"])
    return failed


class Agv:
    def __init__(self, config):
        mq = config["calling"]["mqtt"]
        self.agv = config["calling"]["agvs"][0]
        cred = json.loads(Path(mq["credentials_file"]).read_text(encoding="utf-8"))
        self.base = f"vda5050/v3/{self.agv['manufacturer']}/{self.agv['serial']}"
        self.state, self.fresh = {}, threading.Event()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID)
        self.client.username_pw_set(cred["username"], cred["password"])
        self.client.on_message = self._on_message
        self.client.connect(mq["host"], mq["port"], 10)
        self.client.subscribe(f"{self.base}/state", 1)
        self.client.loop_start()

    def _on_message(self, client, userdata, message):
        self.state = json.loads(message.payload)
        self.fresh.set()

    def next_state(self, timeout):
        self.fresh.clear()
        return self.state if self.fresh.wait(timeout) else None

    def publish(self, body):
        self.client.publish(f"{self.base}/order", json.dumps(body), qos=1).wait_for_publish(5)

    def close(self):
        self.client.loop_stop()
        self.client.disconnect()


def refusal(state, order_id):
    for error in state.get("errors") or []:
        values = [r.get("referenceValue") for r in error.get("errorReferences") or []]
        if order_id in values:
            reasons = [r.get("referenceValue") for r in error.get("errorReferences") or []
                       if r.get("referenceKey") == "reason"]
            return f"{error.get('errorType')} {' '.join(reasons)}".strip()
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("machines", nargs="+", help="MRUn or BTUn, one or two")
    parser.add_argument("--config", default=str(ROOT / "config.json"))
    parser.add_argument("--dry-run", action="store_true", help="check and print the order, send and cancel nothing")
    args = parser.parse_args(argv)
    machines = machines_arg(args.machines)
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    say = lambda text: print(text, flush=True)  # noqa: E731

    agv = Agv(config)
    try:
        if agv.next_state(8) is None or agv.next_state(3) is None:
            raise SystemExit("No state from the AGV on the broker: nothing sent.")
        state = agv.state
        say(f"AGV: {state.get('operatingMode')}, order {state.get('orderId') or '-'}, last node "
            f"{state.get('lastNodeId')}, driving {state.get('driving')}, state #{state['headerId']}")
        if state.get("operatingMode") != "AUTOMATIC":
            raise SystemExit("Refused, nothing sent: the AGV is not in AUTOMATIC.")
        if state.get("nodeStates") or state.get("edgeStates"):
            raise SystemExit(f"Refused, nothing sent: the AGV is still running order {state.get('orderId')}. "
                             "This tool never cancels a trip under way.")

        order_id = orders.new_order_id(machines, datetime.now(), ())
        if args.dry_run:
            body = orders.build_order(machines, order_id, agv.agv, 0, state["headerId"], datetime.now(timezone.utc))
            say(f"DRY RUN, nothing sent: {order_id} {[n['nodeId'] for n in body['nodes']]}")
            return
        cancel_waiting(machines, say)
        state = agv.next_state(3) or agv.state  # the freshest seenStateHeaderId, right before sending
        seen = state["headerId"]
        body = orders.build_order(machines, order_id, agv.agv, 1_000_000 + seen, seen, datetime.now(timezone.utc))
        agv.publish(body)
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"t": datetime.now(timezone.utc).isoformat(), "tool": "send_now", "topic": "order",
                                  "orderId": order_id, "seen": seen, "machines": machines}) + "\n")
        say(f"Sent {order_id}: {' -> '.join(n['nodeId'] for n in body['nodes'])}")

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            state = agv.next_state(2) or agv.state
            why = refusal(state, order_id)
            if why:
                raise SystemExit(f"REFUSED by the AGV: {why}. Nothing moves.")
            if state.get("orderId") == order_id and state.get("nodeStates"):
                say(f"Accepted. AGV on its way: last node {state.get('lastNodeId')}, driving {state.get('driving')}.")
                return
        raise SystemExit("No answer from the AGV within 10 s. Check the station screen before sending again.")
    finally:
        agv.close()


if __name__ == "__main__":
    main()
