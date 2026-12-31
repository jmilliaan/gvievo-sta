"""Web page showing live IO, and station calls when enabled. Run: python3 app.py [config.json]
Check the config and the saved state without starting anything: python3 app.py --check [config.json]"""
import faulthandler
import hashlib
import ipaddress
import json
import os
import queue
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine import Engine, load_config

HERE = Path(__file__).resolve().parent
PAGE = HERE / "web" / "index.html"
MAX_BODY = 1024
DRAIN_LIMIT = 65536
# Every route there is. None switches an output. Only go makes an order leave sooner: it ends the pair wait of a
# call that is already queued. add (owner, 2026-11-18) queues a call exactly as a button press would, with the same
# checks; it is taken only from this PC (loopback), whatever the host setting. The traffic routes are
# operator actions (contract v1.6 section 13.8, and the floor check after lost traffic data); each needs {"floor_checked": true} in its body, which the screen
# sends only after the operator confirms "checked on the floor".
ROUTES = (
    ("GET", "/"),
    ("GET", "/api/state"),
    ("POST", "/api/calls/add"),
    ("POST", "/api/calls/<seq>/cancel"),
    ("POST", "/api/calls/cancel-all"),
    ("POST", "/api/orders/pause"),
    ("POST", "/api/orders/resume"),
    ("POST", "/api/serving"),
    ("POST", "/api/agvs/<serial>/end-trip"),
    ("POST", "/api/calls/<seq>/go"),
    ("POST", "/api/banners/<id>/ack"),
    ("POST", "/api/traffic/z1/<serial>/clear"),
    ("POST", "/api/traffic/cluster/clear"),
    ("POST", "/api/traffic/cluster/revoke"),
    ("POST", "/api/traffic/z1/<serial>/force"),
    ("POST", "/api/traffic/cluster/force"),
    ("POST", "/api/traffic/floor/clear"),
)
_TRAFFIC_PATHS = (
    (re.compile(r"^/api/traffic/z1/(agv[0-9]+)/clear$"), "z1_clear"),
    (re.compile(r"^/api/traffic/cluster/clear$"), "cluster_clear"),
    (re.compile(r"^/api/traffic/cluster/revoke$"), "cluster_revoke"),
    (re.compile(r"^/api/traffic/z1/(agv[0-9]+)/force$"), "z1_force"),
    (re.compile(r"^/api/traffic/cluster/force$"), "cluster_force"),
    (re.compile(r"^/api/traffic/floor/clear$"), "floor_clear"),
)
_POST_PATHS = (
    (re.compile(r"^/api/calls/(\d+)/cancel$"), "cancel"),
    (re.compile(r"^/api/calls/(\d+)/go$"), "go"),
    (re.compile(r"^/api/banners/(\d+)/ack$"), "ack"),
)
ADD_PATH = "/api/calls/add"
_PLAIN_PATHS = {  # no number and no body
    "/api/calls/cancel-all": "cancel_all",
    "/api/orders/pause": "pause",
    "/api/orders/resume": "resume",
}
SERVING_PATH = "/api/serving"  # Layanan (owner, 2026-12-31): one AGV serves every machine, or each its own
_END_TRIP_PATH = re.compile(r"^/api/agvs/(agv[0-9]+)/end-trip$")


_page_seen = {}


def page_version(path=None):
    """A short hash of the page as it is on disk now. With calling on, /api/state carries it as X-Page-Version, and the
    page reloads itself when it changes (owner, 2026-12-03: after a station restart the kiosk kept running the old
    screen code). Hashed again only when the file's time or size changes, since the page polls 5 times a second."""
    path = path or PAGE
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _page_seen.get("key") != key:
        _page_seen.update(key=key, version=hashlib.sha256(path.read_bytes()).hexdigest()[:12])
    return _page_seen["version"]


def make_handler(engine, station=None, host=None, port=None, pc=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                self._send(PAGE.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                state = engine.snapshot()
                extra = {}
                if station is not None:  # with calling off, the monitor's reply stays exactly as it was
                    state["calling"] = station.public_calling()
                    if pc is not None:  # beside calling, so that it is still there when the core is dead
                        state["pc"] = pc.public()
                    extra["X-Page-Version"] = page_version()
                self._send(json.dumps(state).encode(), "application/json", extra=extra)
            else:
                self.send_error(404)

        def _send(self, body, content_type, status=200, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass  # the page polls several times a second

    if station is None:
        return Handler  # no do_POST: every POST gets the standard library's 501, as before

    allowed_hosts = {f"{host}:{port}", f"localhost:{port}"}

    class CallingHandler(Handler):
        def do_POST(self):
            status, body = self._post()
            station.log.event("api", method="POST", path=self.path, status=status)
            self._send(json.dumps(body).encode(), "application/json", status)

        def _post(self):
            refusal = self._read_body()  # first, because unread data makes Windows reset the connection
            if refusal:
                return refusal
            if self.headers.get("Host") not in allowed_hosts:
                return 403, {"ok": False, "error": "foreign host"}
            origin = self.headers.get("Origin")
            if origin is not None and origin.removeprefix("http://") not in allowed_hosts:
                return 403, {"ok": False, "error": "foreign origin"}
            if self.headers.get_content_type() != "application/json":
                return 415, {"ok": False, "error": "needs application/json"}
            if self.path == ADD_PATH:
                return self._add()
            if self.path in _PLAIN_PATHS:
                try:
                    return station.command(_PLAIN_PATHS[self.path], None)
                except queue.Empty:
                    return 503, {"ok": False, "error": "the station did not answer"}
            if self.path == SERVING_PATH:
                return self._serving()
            match = _END_TRIP_PATH.match(self.path)
            if match:
                return self._end_trip(match.group(1))
            for pattern, kind in _TRAFFIC_PATHS:
                match = pattern.match(self.path)
                if match:
                    return self._traffic(kind, match.group(1) if match.groups() else None)
            for pattern, kind in _POST_PATHS:
                match = pattern.match(self.path)
                if match:
                    try:
                        return station.command(kind, int(match.group(1)))
                    except queue.Empty:
                        return 503, {"ok": False, "error": "the station did not answer"}
            return 404, {"ok": False, "error": "no such route"}

        def _add(self):
            """Queues a call as a press would (owner, 2026-11-18). Body: {"machine": "MRU2", "type": "F"}."""
            if not _is_loopback(self.client_address[0]):
                return 403, {"ok": False, "error": "calls can be added only from the station PC"}
            try:
                doc = json.loads(self.body or b"{}")
            except ValueError:
                return 400, {"ok": False, "error": "body is not JSON"}
            if not isinstance(doc, dict) or not isinstance(doc.get("machine"), str):
                return 400, {"ok": False, "error": 'needs {"machine": "MRU2"} and optionally "type"'}
            kind = doc.get("type")
            if kind is not None and not isinstance(kind, str):
                return 400, {"ok": False, "error": "type must be a letter"}
            try:
                return station.command("add", (doc["machine"].strip().upper(), kind and kind.strip().upper()))
            except queue.Empty:
                return 503, {"ok": False, "error": "the station did not answer"}

        def _serving(self):
            """Body: {"serve_all": "agv2", "floor_checked": true}, or {"serve_all": null} for each AGV its own machines.
            The confirmation is about the other AGV: at home, or out of the way with its trolleys."""
            try:
                doc = json.loads(self.body or b"{}")
            except ValueError:
                return 400, {"ok": False, "error": "body is not JSON"}
            if not isinstance(doc, dict) or "serve_all" not in doc or not isinstance(doc["serve_all"], (str, type(None))):
                return 400, {"ok": False, "error": 'needs {"serve_all": "agv2"} or {"serve_all": null}'}
            if doc["serve_all"] is not None and doc.get("floor_checked") is not True:
                return 400, {"ok": False, "error": 'needs {"floor_checked": true}: check on the floor first'}
            try:
                return station.command("serve", doc["serve_all"])
            except queue.Empty:
                return 503, {"ok": False, "error": "the station did not answer"}

        def _end_trip(self, serial):
            """Asks an AGV that stands still to end its order. Body: {"order_id": "..."}, the order that the person was
            asked about, so that a newer one is never ended by mistake."""
            try:
                doc = json.loads(self.body or b"{}")
            except ValueError:
                return 400, {"ok": False, "error": "body is not JSON"}
            if not isinstance(doc, dict) or not isinstance(doc.get("order_id"), str) or not doc["order_id"]:
                return 400, {"ok": False, "error": 'needs {"order_id": "..."}'}
            try:
                return station.command("end_trip", (serial, doc["order_id"]))
            except queue.Empty:
                return 503, {"ok": False, "error": "the station did not answer"}

        def _traffic(self, kind, serial):
            """13.8: Clear Z1, Clear CLUSTER, Revoke CLUSTER (optionally {"serial": "agv2"} for an AGV that lists
            GRANTED without holding the zone)."""
            try:
                doc = json.loads(self.body or b"{}")
            except ValueError:
                return 400, {"ok": False, "error": "body is not JSON"}
            if not isinstance(doc, dict) or doc.get("floor_checked") is not True:
                return 400, {"ok": False, "error": 'needs {"floor_checked": true}: check on the floor first'}
            if kind == "cluster_revoke" and doc.get("serial") is not None:
                if not isinstance(doc["serial"], str):
                    return 400, {"ok": False, "error": "serial must be text"}
                serial = doc["serial"]
            try:
                return station.command(kind, serial)
            except queue.Empty:
                return 503, {"ok": False, "error": "the station did not answer"}

        def _read_body(self):
            self.body = b""
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length < 0:
                self.close_connection = True
                return 400, {"ok": False, "error": "bad length"}
            self.body = self.rfile.read(min(length, DRAIN_LIMIT))
            if length > MAX_BODY:
                self.close_connection = True
                return 413, {"ok": False, "error": "body too large"}
            return None

    return CallingHandler


def _start_station(config):
    """Everything that exists only with calling on. Returns (station, lock), both to be kept."""
    from station import config as station_config
    from station.core import AlreadyRunning, Station, acquire_lock

    try:
        cc = station_config.parse(config, HERE)
    except station_config.ConfigError as error:
        sys.exit(f"config.json: {error}")
    if cc is None:
        return None, None
    try:
        lock = acquire_lock(cc.state_dir)  # before any poller: two stations would turn one press into two trips
    except AlreadyRunning as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit(_disk_problem(error))
    try:
        station = Station(config, cc)
    except station_config.WriteNotApproved as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit(_disk_problem(error))
    host = config["host"]
    if not _is_loopback(host):
        print(f"WARNING: host is {host}. Anyone who can reach it can cancel a queued call. "
              "Adding a call is taken only from this PC.", flush=True)
    return station, lock


def _disk_problem(error):
    return (f"The station cannot start: its state or log files cannot be used ({error}). Is the disk read-only or damaged? "
            "Check with: findmnt -no OPTIONS / and journalctl -k")


def _is_loopback(host):
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":  # reads only: safe while the station runs (station/check.py)
        from station import check

        sys.exit(check.main(sys.argv[2] if len(sys.argv) > 2 else HERE / "config.json", HERE))
    config = load_config(sys.argv[1] if len(sys.argv) > 1 else HERE / "config.json")
    station, lock = (None, None)
    if config.get("calling", {}).get("enabled") is True:
        station, lock = _start_station(config)
    if station is not None:
        from station.stopsignals import on_stop_signals

        on_stop_signals()  # a closed window or terminal, or systemctl stop: the LEDs go off first
        faulthandler.enable()  # a hung station is ended by systemd with SIGABRT: where it hung goes to the journal
    engine = Engine(config, hooks=station.hooks() if station else None)
    if station is not None:
        station.attach_engine(engine)
    pc = notifier = None
    if station is not None:
        from station.pcdiag import PcDiag
        from station.sdnotify import Notifier

        # Hardening plan H3 (owner, 2026-12-03, D1): a station whose core has died or hangs is started again.
        notifier = Notifier()
        station.on_tick = notifier.alive
        station.on_death = lambda: os._exit(1)  # not sys.exit: that would end only the core's thread

        pc = PcDiag(station.cc.state_dir, station.cc.log_dir)
        pc.start()
    try:  # from before the first LED can light: a stop signal during the start switches them off too
        engine.start()
        if station is not None:
            station.start()
        server = ThreadingHTTPServer((config["host"], config["port"]),
                                     make_handler(engine, station, config["host"], config["port"], pc))
        print(f"http://{config['host']}:{config['port']}", flush=True)
        if notifier is not None:
            notifier.ready()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if station is not None:
            station.stop("clean exit")
            pc.stop()
            lock.close()


if __name__ == "__main__":
    main()
