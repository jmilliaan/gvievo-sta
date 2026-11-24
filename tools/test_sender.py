"""Hardware test tool: publishes one chosen order or cancelOrder. The station never runs this.

Not for starting the real AGV moving. Own client id, never gvi-station, which the broker would kick off.
Refuses any broker other than 127.0.0.1 without --real. Every send is logged.

  python3 tools/test_sender.py --machine MRU3 --seen 1042 --password-file creds.json
  python3 tools/test_sender.py --machine MRU1+MRU3 --seen 1042 --password-file creds.json   (a pair, v1.2 proposal)
  python3 tools/test_sender.py --cancel MRU3-20261105T081530 --password-file creds.json
  python3 tools/test_sender.py --raw body.json --topic order --password-file creds.json
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from station import contract, orders  # noqa: E402

CLIENT_ID = "gvi-test-sender"
LOOPBACK = "127.0.0.1"


def check_host(host, real):
    """Raises if this would reach a real broker without saying so."""
    if host != LOOPBACK and not real:
        raise SystemExit(f"refusing broker {host}: pass --real to reach anything other than {LOOPBACK}")


def machines_arg(text):
    """MRUn, BTUn or STUn, or two of one group joined by +, as a list in circuit order. ROW3 (BTU1-8, STU1-6) and
    STU7-10 never pair (contract v1.6)."""
    names = text.split("+")
    groups = {orders.group_of(n) for n in names}
    if (not 1 <= len(names) <= 2 or len(set(names)) != len(names) or None in groups or len(groups) != 1
            or (len(names) == 2 and groups & set(orders.SINGLE_GROUPS))):
        raise argparse.ArgumentTypeError(f"{text!r}: give one of {', '.join(orders.CIRCUIT)}, or two of one group "
                                         "joined by +")
    return orders.circuit_order(names)


def build_body(args, now_utc, now_local):
    agv = {"serial": args.serial, "manufacturer": args.manufacturer, "home_node": "HOME-N", "attach_node": "ATT"}
    if args.raw:
        return args.topic, Path(args.raw).read_bytes()
    if args.cancel:
        body = orders.build_cancel(args.cancel, agv, args.header, now_utc)
        return "instantActions", json.dumps(body).encode()
    order_id = args.order_id or orders.new_order_id(args.machine, now_local, ())
    body = orders.build_order(args.machine, order_id, agv, args.header, args.seen, now_utc)
    return "order", json.dumps(body).encode()


def parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default=LOOPBACK)
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--real", action="store_true", help="allow a broker other than 127.0.0.1")
    p.add_argument("--password-file", required=True, help="JSON with username and password")
    p.add_argument("--serial", default="agv1")
    p.add_argument("--manufacturer", default="gvi")
    p.add_argument("--header", type=int, default=0)
    p.add_argument("--machine", type=machines_arg, help="MRUn, or MRUa+MRUb for a pair")
    p.add_argument("--order-id")
    p.add_argument("--seen", type=int, default=0, help="seenStateHeaderId")
    p.add_argument("--cancel", metavar="ORDER_ID")
    p.add_argument("--raw", metavar="FILE", help="publish this body unchanged")
    p.add_argument("--topic", choices=("order", "instantActions"), default="order")
    p.add_argument("--retain", action="store_true")
    p.add_argument("--log", default=str(ROOT / "logs" / "test_sender.log"))
    return p


def log_send(path, record):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a", encoding="utf-8") as file:
        file.write(json.dumps(record) + "\n")


def main(argv=None):
    args = parser().parse_args(argv)
    check_host(args.host, args.real)
    if not (args.raw or args.cancel or args.machine):
        raise SystemExit("say what to send: --machine, --cancel or --raw")
    import paho.mqtt.client as mqtt

    now_utc = datetime.now(timezone.utc)
    topic_name, body = build_body(args, now_utc, datetime.now())
    creds = json.loads(Path(args.password_file).read_text(encoding="utf-8"))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID, protocol=mqtt.MQTTv311)
    client.username_pw_set(creds["username"], creds["password"])
    client.connect(args.host, args.port, keepalive=contract.KEEPALIVE_S)
    client.loop_start()
    time.sleep(0.3)
    topic = contract.topic(args.manufacturer, args.serial, topic_name)
    info = client.publish(topic, body, qos=0, retain=args.retain)
    info.wait_for_publish(2)
    client.disconnect()
    client.loop_stop()
    log_send(args.log, {"t": orders.utc_stamp(now_utc), "host": args.host, "topic": topic, "retain": args.retain,
                        "body": body.decode("utf-8", "replace")})
    print(f"sent to {topic}", flush=True)


if __name__ == "__main__":
    main()
