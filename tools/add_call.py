"""Adds a call to the station's queue from this PC, as if the machine's button had been pressed (owner, 2026-11-18).

    python3.11 tools/add_call.py MRU2 F       (MRU2 wants an empty trolley of type F)
    python3.11 tools/add_call.py BTU13 A
    python3.11 tools/add_call.py MRU1         (no trolley type: the screen shows none)

The running station makes the call, with every check a button press gets: the machine's group is switched on, an AGV
serves it, and the machine has no open call yet. The call joins the back of the queue and pairs like a pressed call.
Nothing is sent from here: the station sends the order when the call's turn comes, exactly as for a press.
Unlike tools/send_now.py, this never jumps the queue and never talks to the AGV.

The station must run code that has POST /api/calls/add (restart it after this was added). The route is taken only
from this PC.
"""
import argparse
import json
import sys
import urllib.error
import urllib.request

STATION = "http://127.0.0.1:8080"
TYPES = "ABCEFG"


def add(machine, kind, station=STATION):
    """(http status, reply dict). Raises OSError if the station does not answer."""
    body = {"machine": machine}
    if kind:
        body["type"] = kind
    request = urllib.request.Request(f"{station}/api/calls/add", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as reply:
            return reply.status, json.load(reply)
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.load(error)
        except ValueError:
            return error.code, {"ok": False, "error": error.reason}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Add a call to the station's queue, as a button press would.")
    parser.add_argument("machine", help="MRU1-4 or BTU9-24")
    parser.add_argument("type", nargs="?", help=f"the empty trolley type wanted: one of {', '.join(TYPES)}")
    parser.add_argument("--station", default=STATION, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    machine, kind = args.machine.strip().upper(), args.type and args.type.strip().upper()
    if kind and kind not in TYPES:
        parser.error(f"type must be one of {', '.join(TYPES)}")
    try:
        status, reply = add(machine, kind, args.station)
    except OSError as error:
        print(f"The station did not answer at {args.station}: {error}. Is app.py running?")
        return 2
    if status == 200 and reply.get("ok"):
        print(f"Queued: call {reply['seq']}, {machine}" + (f", type {kind}" if kind else ", no type") +
              ". The station sends it when its turn comes.")
        return 0
    error = reply.get("error", "")
    if status == 404 and error == "no such route":
        print("The running station does not have the add route yet. Restart the station on the current code.")
    elif status == 501:
        print("The station is running with calling off (config.json calling.enabled).")
    else:
        print(f"Not added ({status}): {error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
