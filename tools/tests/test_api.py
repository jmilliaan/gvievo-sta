"""S2: the HTTP routes. A real server on loopback, a real core thread, no MQTT."""
import http.client
import json
import queue
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

import app
import engine
from helpers import ROOT, clone, load, raw_config, start_sims, wait_until
from station import config as sc
from station.core import Station
from station_rig import press_event

FOUND = {}


class Server:
    def __init__(self, tmp_path, core=True):
        self.doc = raw_config(tmp_path)
        self.config = load(tmp_path, self.doc)
        self.cc = sc.parse(self.config, ROOT)
        self.station = Station(self.config, self.cc)
        self.engine = engine.Engine(self.config, hooks=self.station.hooks())
        self.station.attach_engine(self.engine)
        if core:
            self.station.start()
        else:
            self.station.begin()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
        self.port = self.httpd.server_address[1]
        self.httpd.RequestHandlerClass = app.make_handler(self.engine, self.station, "127.0.0.1", self.port)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def request(self, method, path, body="{}", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        sent = {"Content-Type": "application/json"} if method == "POST" else {}
        sent.update(headers or {})
        conn.request(method, path, body if method == "POST" else None, sent)
        reply = conn.getresponse()
        data = reply.read()
        conn.close()
        return reply.status, data

    def press(self, machine, kind):
        self.station.put(press_event(machine, kind))
        return wait_until(lambda: self.station.calls.open_for(machine), what="the press")

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.station.stop()


@pytest.fixture
def server(tmp_path):
    instance = Server(tmp_path)
    yield instance
    instance.close()


def test_only_add_can_create_a_call_and_no_route_sends_an_order(server):
    assert app.ROUTES == (
        ("GET", "/"), ("GET", "/api/state"), ("POST", "/api/calls/add"), ("POST", "/api/calls/<seq>/cancel"),
        ("POST", "/api/calls/cancel-all"),
        ("POST", "/api/orders/pause"), ("POST", "/api/orders/resume"),  # owner, 2026-12-17: holds new trips
        ("POST", "/api/serving"),  # owner, 2026-12-31: which AGV serves which machine. Sends nothing itself
        ("POST", "/api/agvs/<serial>/end-trip"),  # owner, 2026-12-16: ends an order, never starts one
        ("POST", "/api/calls/<seq>/go"), ("POST", "/api/banners/<id>/ack"),
        # contract v1.6 section 13.8: operator actions on the traffic holds. None sends an order or makes a call.
        ("POST", "/api/traffic/z1/<serial>/clear"), ("POST", "/api/traffic/cluster/clear"),
        ("POST", "/api/traffic/cluster/revoke"),
        # Owner, 2026-11-25: force free a hold stuck 60 s.
        ("POST", "/api/traffic/z1/<serial>/force"), ("POST", "/api/traffic/cluster/force"),
        # Hardening plan H4: traffic goes on after a floor check, when the saved traffic data was lost.
        ("POST", "/api/traffic/floor/clear"))
    for path in ("/api/calls", "/api/calls/1", "/api/orders", "/api/calls/new", "/api/leds", "/api/calls/1/start"):
        assert server.request("POST", path)[0] == 404, path
    assert server.station.calls.open_calls() == []


def test_add_queues_a_call_like_a_press(server):
    status, data = server.request("POST", "/api/calls/add", json.dumps({"machine": "mru2", "type": "f"}))
    doc = json.loads(data)
    assert status == 200 and doc["ok"] and doc["result"] == "queued"
    call = server.station.calls.open_for("MRU2")
    assert call.seq == doc["seq"] and call.type == "F" and call.state == "QUEUED"
    server.station.log.flush()
    log = (server.station.log.log_dir / "station.log").read_text(encoding="utf-8")
    assert '"event": "call_add_requested", "machine": "MRU2", "type": "F"' in log


def test_an_added_call_is_marked_as_from_the_panel_and_a_press_is_not(server):
    server.request("POST", "/api/calls/add", json.dumps({"machine": "MRU2", "type": "F"}))
    pressed = server.press("MRU1", "A")
    assert server.station.calls.open_for("MRU2").source == "panel" and pressed.source == "button"
    wait_until(lambda: server.station.public_calling()["machines"]["MRU2"]["open_call"], what="the snapshot")
    row = server.station.public_calling()["machines"]["MRU2"]
    assert row["open_call"] == {"type": "F", "state": "QUEUED"} and row["group"] == "MRU" and row["can_call"]


def test_add_without_type(server):
    status, data = server.request("POST", "/api/calls/add", json.dumps({"machine": "MRU1"}))
    assert status == 200 and server.station.calls.open_for("MRU1").type is None


def test_add_refused_while_the_machine_has_an_open_call(server):
    first = server.press("MRU2", "F")
    status, data = server.request("POST", "/api/calls/add", json.dumps({"machine": "MRU2", "type": "F"}))
    assert status == 409 and f"open call {first.seq}" in json.loads(data)["error"]
    assert len(server.station.calls.open_calls()) == 1


def test_add_rejects_bad_input(server):
    assert server.request("POST", "/api/calls/add", json.dumps({"machine": "MRU9"}))[0] == 404
    assert server.request("POST", "/api/calls/add", json.dumps({"machine": "MRU2", "type": "D"}))[0] == 400
    assert server.request("POST", "/api/calls/add", json.dumps({"type": "A"}))[0] == 400
    assert server.request("POST", "/api/calls/add", "not json")[0] == 400
    assert server.station.calls.open_calls() == []


def test_post_routes_501_when_calling_off(tmp_path):
    config = load(tmp_path, raw_config(tmp_path, calling=False))
    handler = app.make_handler(engine.Engine(config))
    assert not hasattr(handler, "do_POST")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
    # No body: the standard library's 501 does not read one, and unread data makes Windows reset the connection.
    conn.request("POST", "/api/calls/1/cancel", "", {"Content-Type": "application/json"})
    assert conn.getresponse().status == 501
    conn.close()
    httpd.shutdown()
    httpd.server_close()


def test_state_names_the_page_on_disk(server):
    """Owner, 2026-12-03: the page reloads itself when this changes, e.g. after a station restart with a new page."""
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    conn.request("GET", "/api/state")
    reply = conn.getresponse()
    reply.read()
    conn.close()
    assert reply.getheader("X-Page-Version") == app.page_version()
    assert len(app.page_version()) == 12


def test_the_page_version_follows_the_file(tmp_path):
    page = tmp_path / "index.html"
    page.write_text("<p>one</p>", encoding="utf-8")
    first = app.page_version(page)
    assert app.page_version(page) == first
    page.write_text("<p>two, longer</p>", encoding="utf-8")
    assert app.page_version(page) != first


def test_state_has_calling_when_on(server):
    status, data = server.request("GET", "/api/state")
    doc = json.loads(data)
    assert status == 200 and doc["calling"]["enabled"] is True
    assert "core_tick_t" not in doc["calling"]
    assert set(doc["calling"]["machines"]) == {"MRU1", "MRU2", "MRU3", "MRU4"}


def test_core_death_is_shown(tmp_path):
    instance = Server(tmp_path)
    try:
        def explode(*_):
            raise RuntimeError("deliberate")

        instance.station._tick = explode
        wait_until(lambda: not instance.station.thread.is_alive(), what="the core to die")
        instance.station.snapshot["core_tick_t"] -= 3  # no waiting 2 s for the same result
        doc = json.loads(instance.request("GET", "/api/state")[1])
        assert doc["calling"] == {"core": "dead"}
        assert "modules" in doc  # pollers and the page go on
        instance.station.log.flush()
        assert "core_died" in (tmp_path / "logs" / "station.log").read_text(encoding="utf-8")
    finally:
        instance.close()


def test_cancel_ok(server):
    call = server.press("MRU1", "A")
    status, data = server.request("POST", f"/api/calls/{call.seq}/cancel")
    assert status == 200 and json.loads(data) == {"ok": True, "result": "cancelled"}
    wait_until(lambda: server.station.calls.open_calls() == [], what="the cancel")


def test_end_trip_route(server):
    path = "/api/agvs/agv1/end-trip"
    assert server.request("POST", path)[0] == 400  # it must name the order
    assert server.request("POST", path, "not json")[0] == 400
    assert server.request("POST", "/api/agvs/agv9/end-trip", json.dumps({"order_id": "x"}))[0] == 404
    status, data = server.request("POST", path, json.dumps({"order_id": "MRU1-20261105T081530"}))
    assert status == 409 and json.loads(data)["error"] == "offline"


def test_cancel_all_leaves_a_trip_under_way(server):
    going = server.press("MRU1", "A")
    going.state = "TO_MACHINE"
    server.press("MRU2", "B")
    server.press("MRU3", "C")
    status, data = server.request("POST", "/api/calls/cancel-all")
    assert status == 200 and json.loads(data) == {"ok": True, "cancelled": 2, "cancelling": 0}
    assert server.station.calls.open_calls() == [going]
    status, data = server.request("POST", "/api/calls/cancel-all")  # nothing left to cancel
    assert status == 200 and json.loads(data) == {"ok": True, "cancelled": 0, "cancelling": 0}


def test_pause_and_resume_routes(server):
    for path, paused in (("pause", True), ("pause", True), ("resume", False)):  # a second tap changes nothing
        status, data = server.request("POST", f"/api/orders/{path}")
        assert status == 200 and json.loads(data) == {"ok": True, "paused": paused}
        assert server.station.calls.paused is paused


def test_the_serving_route(server):
    post = lambda **body: server.request("POST", "/api/serving", json.dumps(body))
    for body in ({}, {"serve_all": 2}, {"serve_all": ["agv2"]}):
        assert post(**body)[0] == 400
    assert server.request("POST", "/api/serving", "[]")[0] == server.request("POST", "/api/serving", "{")[0] == 400
    status, data = post(serve_all="agv1")
    assert status == 400 and b"floor_checked" in data
    status, data = post(serve_all="agv1", floor_checked=True)
    assert status == 409 and b"locked" in data  # one AGV in this config
    assert post(serve_all="agv7", floor_checked=True)[0] == 404
    status, data = post(serve_all=None)  # back to normal needs no floor check
    assert status == 200 and json.loads(data) == {"ok": True, "serve_all": None, "released": []}


def test_cancel_409_past_queued(server):
    call = server.press("MRU1", "A")
    call.state = "TO_MACHINE"
    assert server.request("POST", f"/api/calls/{call.seq}/cancel")[0] == 409


def test_cancel_404_unknown(server):
    assert server.request("POST", "/api/calls/999/cancel")[0] == 404
    assert server.request("POST", "/api/calls/abc/cancel")[0] == 404


def test_post_needs_json_content_type(server):
    call = server.press("MRU1", "A")
    status, _ = server.request("POST", f"/api/calls/{call.seq}/cancel", headers={"Content-Type": "text/plain"})
    assert status == 415 and server.station.calls.open_for("MRU1") is call


def test_post_rejects_foreign_host(server):
    call = server.press("MRU1", "A")
    status, _ = server.request("POST", f"/api/calls/{call.seq}/cancel", headers={"Host": "evil.example"})
    assert status == 403 and server.station.calls.open_for("MRU1") is call


def test_post_rejects_foreign_origin(server):
    call = server.press("MRU1", "A")
    status, _ = server.request("POST", f"/api/calls/{call.seq}/cancel", headers={"Origin": "http://evil.example"})
    assert status == 403 and server.station.calls.open_for("MRU1") is call


def test_body_over_1kb_is_refused(server):
    call = server.press("MRU1", "A")
    assert server.request("POST", f"/api/calls/{call.seq}/cancel", body="x" * 2000)[0] == 413
    assert server.station.calls.open_for("MRU1") is call


def test_ack_clears_only_that_banner(server):
    first = server.station.calls.add_banner("aborted", 1, "one", "")
    second = server.station.calls.add_banner("aborted", 2, "two", "")
    assert server.request("POST", f"/api/banners/{first['id']}/ack")[0] == 200
    assert [b["id"] for b in server.station.calls.banners] == [second["id"]]
    assert server.request("POST", "/api/banners/999/ack")[0] == 404


def test_core_timeout_gives_503(tmp_path):
    instance = Server(tmp_path, core=False)  # nothing is reading the queue
    original = instance.station.command
    instance.station.command = lambda kind, number: original(kind, number, timeout=0.1)
    try:
        assert instance.request("POST", "/api/calls/1/cancel")[0] == 503
    finally:
        instance.close()


def test_public_host_warns(tmp_path):
    doc = raw_config(tmp_path)
    doc["host"] = "0.0.0.0"
    doc["port"] = 0
    path = tmp_path / "public.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    process = subprocess.Popen([sys.executable, "-u", str(ROOT / "app.py"), str(path)], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, cwd=ROOT)
    try:
        line = process.stdout.readline()
        assert "WARNING" in line and "0.0.0.0" in line and "cancel" in line
    finally:
        process.kill()
        process.wait()


def test_second_app_refuses_while_the_first_runs(tmp_path):
    doc = raw_config(tmp_path)
    doc["port"] = 0
    path = tmp_path / "config.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    first = subprocess.Popen([sys.executable, "-u", str(ROOT / "app.py"), str(path)], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, cwd=ROOT)
    try:
        assert first.stdout.readline().startswith("http://")
        second = subprocess.run([sys.executable, str(ROOT / "app.py"), str(path)], capture_output=True, text=True,
                                timeout=30, cwd=ROOT)
        assert second.returncode != 0 and "another station" in second.stderr
    finally:
        first.kill()
        first.wait()


def test_add_call_tool(server, capsys):
    sys.path.insert(0, str(ROOT / "tools"))
    import add_call

    url = f"http://127.0.0.1:{server.port}"
    assert add_call.main(["mru2", "f", "--station", url]) == 0
    assert "Queued: call" in capsys.readouterr().out
    assert add_call.main(["MRU2", "F", "--station", url]) == 1
    assert "already has an open call" in capsys.readouterr().out
    assert add_call.main(["MRU1", "--station", "http://127.0.0.1:1"]) == 2


# -- contract v1.6 section 13.8: the traffic routes ---------------------------------------------------------------------
@pytest.mark.parametrize("path", ["/api/traffic/z1/agv1/clear", "/api/traffic/cluster/clear",
                                  "/api/traffic/cluster/revoke", "/api/traffic/z1/agv1/force",
                                  "/api/traffic/cluster/force"])
def test_a_traffic_action_needs_the_floor_check(server, path):
    status, data = server.request("POST", path, "{}")
    assert status == 400 and b"floor_checked" in data
    status, data = server.request("POST", path, json.dumps({"floor_checked": "yes"}))
    assert status == 400


def test_a_traffic_action_with_the_floor_check_reaches_the_core(server):
    status, data = server.request("POST", "/api/traffic/cluster/clear", json.dumps({"floor_checked": True}))
    assert status == 409 and b"not waiting" in data  # nothing to clear: the core answered
    status, data = server.request("POST", "/api/traffic/z1/agv1/clear", json.dumps({"floor_checked": True}))
    assert status == 409 and b"no hold" in data
    status, data = server.request("POST", "/api/traffic/cluster/revoke",
                                  json.dumps({"floor_checked": True, "serial": "agv7"}))
    assert status == 404
    assert server.request("POST", "/api/traffic/z1/robot/clear", json.dumps({"floor_checked": True}))[0] == 404
