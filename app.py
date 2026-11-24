"""Web page showing live IO, and station calls when enabled. Run: python3.11 app.py [config.json]"""
import ipaddress
import json
import queue
import re
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine import Engine, load_config

HERE = Path(__file__).resolve().parent
MAX_BODY = 1024
DRAIN_LIMIT = 65536
# Every route there is. None switches an output. Only go makes an order leave sooner: it ends the pair wait of a
# call that is already queued. add (owner, 2026-11-18) queues a call exactly as a button press would, with the same
# checks; it is taken only from this PC (loopback), whatever the host setting.
ROUTES = (
    ("GET", "/"),
    ("GET", "/api/state"),
    ("POST", "/api/calls/add"),
    ("POST", "/api/calls/<seq>/cancel"),
    ("POST", "/api/calls/<seq>/go"),
    ("POST", "/api/banners/<id>/ack"),
)
_POST_PATHS = (
    (re.compile(r"^/api/calls/(\d+)/cancel$"), "cancel"),
    (re.compile(r"^/api/calls/(\d+)/go$"), "go"),
    (re.compile(r"^/api/banners/(\d+)/ack$"), "ack"),
)
ADD_PATH = "/api/calls/add"


def make_handler(engine, station=None, host=None, port=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                self._send((HERE / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                state = engine.snapshot()
                if station is not None:
                    state["calling"] = station.public_calling()
                self._send(json.dumps(state).encode(), "application/json")
            else:
                self.send_error(404)

        def _send(self, body, content_type, status=200):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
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
    try:
        station = Station(config, cc)
    except station_config.WriteNotApproved as error:
        sys.exit(str(error))
    host = config["host"]
    if not _is_loopback(host):
        print(f"WARNING: host is {host}. Anyone who can reach it can cancel a queued call. "
              "Adding a call is taken only from this PC.", flush=True)
    return station, lock


def _is_loopback(host):
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _raise_interrupt(signum, frame):
    raise KeyboardInterrupt


def main():
    config = load_config(sys.argv[1] if len(sys.argv) > 1 else HERE / "config.json")
    station, lock = (None, None)
    if config.get("calling", {}).get("enabled") is True:
        station, lock = _start_station(config)
    if station is not None:
        signal.signal(signal.SIGBREAK, _raise_interrupt)  # closing the console window: LEDs go off first
    engine = Engine(config, hooks=station.hooks() if station else None)
    if station is not None:
        station.attach_engine(engine)
    engine.start()
    if station is not None:
        station.start()
    server = ThreadingHTTPServer((config["host"], config["port"]),
                                 make_handler(engine, station, config["host"], config["port"]))
    print(f"http://{config['host']}:{config['port']}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if station is not None:
            station.stop("clean exit")
            lock.close()


if __name__ == "__main__":
    main()
