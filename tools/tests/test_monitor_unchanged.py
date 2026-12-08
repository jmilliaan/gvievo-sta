"""Pins what the monitor does today. With calling off, none of this may change."""
import json
import socket
import struct
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

import pytest

import app
import engine
from helpers import ROOT, dump_dom, find_browser, load, raw_config, start_sims, wait_until

TODAY_KEYS = {"ip", "di_names", "do_names", "online", "di", "do", "error"}


@pytest.fixture
def monitor(tmp_path):
    config = load(tmp_path, raw_config(tmp_path, calling=False))
    sims = start_sims(config)
    eng = engine.Engine(config)
    eng.start()
    server = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(eng))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield config, sims, eng, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    for poller in eng.pollers:
        poller.stop()
    for sim in sims.values():
        sim.stop()


def get_state(url):
    return json.load(urllib.request.urlopen(url + "/api/state", timeout=5))


def test_state_reply_is_exactly_todays_shape_when_calling_off(monitor):
    config, sims, eng, url = monitor
    ip = config["modules"][0]["ip"]
    sims[ip].set_di(3, True)
    sims[ip].set_do(6, True)
    wait_until(lambda: all(m["online"] for m in get_state(url)["modules"]), what="both modules online")
    wait_until(lambda: get_state(url)["modules"][0]["di"][3], what="DI 3 on")
    state = get_state(url)
    assert set(state) == {"modules"}
    assert urllib.request.urlopen(url + "/api/state", timeout=5).headers.get("X-Page-Version") is None
    for module in state["modules"]:
        assert set(module) == TODAY_KEYS
        assert len(module["di"]) == 16 and len(module["do"]) == 12
    first = state["modules"][0]
    assert first["di_names"][0xA] == "MRU2.C" and first["do_names"][6] == "MRU2.LED"
    assert first["do"][6] is True and first["do"][0] is False


def test_monitor_imports_only_the_standard_library(tmp_path):
    config_path = tmp_path / "off.json"
    config_path.write_text(json.dumps(raw_config(tmp_path, calling=False)), encoding="utf-8")
    code = f"""
import json, sys, threading, time
sys.path.insert(0, {str(ROOT)!r})
sys.argv = ["app.py", {str(config_path)!r}]
already = {{name.partition(".")[0] for name in sys.modules}}  # site packages may load some at startup
import app
threading.Thread(target=app.main, daemon=True).start()
time.sleep(1.0)
top = {{name.partition(".")[0] for name in sys.modules}}
print(json.dumps({{
    "project": sorted(top & {{"paho", "station", "dio_write"}}),
    "dio": [n for n in sys.modules if "dio_write" in n],
    "third_party": sorted(n for n in top - already - set(sys.stdlib_module_names) - {{"app", "engine"}}
                          if not n.startswith("_")),
}}))
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30, text=True)
    report = json.loads(done.stdout.strip().splitlines()[-1])
    assert report == {"project": [], "dio": [], "third_party": []}


def test_offline_shows_none_not_false(tmp_path):
    config = load(tmp_path, raw_config(tmp_path, calling=False))
    eng = engine.Engine(config)  # nothing listens on these addresses
    eng.start()
    wait_until(lambda: eng.snapshot()["modules"][0]["error"] != "connecting", what="a failed connect")
    for module in eng.snapshot()["modules"]:
        assert module["online"] is False and module["di"] is None and module["do"] is None
    for poller in eng.pollers:
        poller.stop()


def frame(transaction, body):
    return struct.pack(">HHHB", transaction, 0, len(body) + 1, 1) + body


@pytest.mark.parametrize("reply", [
    frame(7, bytes([0x82, 0x02])),            # exception
    frame(8, bytes([2, 2, 0, 0])),            # wrong transaction
    frame(7, bytes([1, 2, 0, 0])),            # wrong function
    frame(7, bytes([2, 2, 0])),               # short data
    b"",                                      # closed
    struct.pack(">HHHB", 7, 0, 0, 1),         # zero length
])
def test_bad_reply_takes_module_offline(reply):
    # read_bits raising (OSError, ValueError) is what takes a module offline in ModulePoller.run.
    a, b = socket.socketpair()
    b.sendall(reply)
    b.shutdown(socket.SHUT_WR)
    try:
        with pytest.raises((OSError, ValueError)):
            engine.read_bits(a, 7, 2, 16)
    finally:
        a.close()
        b.close()


def test_good_reply_reads_channel_zero_as_index_zero():
    a, b = socket.socketpair()
    b.sendall(frame(7, bytes([2, 2, 0x01, 0x80])))
    bits = engine.read_bits(a, 7, 2, 16)
    a.close()
    b.close()
    assert [i for i, bit in enumerate(bits) if bit] == [0, 15]


def test_module_recovers(monitor):
    config, sims, eng, url = monitor
    ip = config["modules"][0]["ip"]
    wait_until(lambda: get_state(url)["modules"][0]["online"], what="module online")
    sims[ip].drop()
    wait_until(lambda: not get_state(url)["modules"][0]["online"], what="module offline")
    assert get_state(url)["modules"][0]["di"] is None
    sims[ip].restore()
    wait_until(lambda: get_state(url)["modules"][0]["online"], what="module back")
    assert sims[ip].forbidden() == []


def test_config_rejects_duplicate_ip(tmp_path):
    path = tmp_path / "dup.json"
    path.write_text(json.dumps({"modules": [{"ip": "1"}, {"ip": "1"}]}))
    with pytest.raises(ValueError, match="duplicate"):
        engine.load_config(path)


def test_config_rejects_channel_out_of_range(tmp_path):
    path = tmp_path / "range.json"
    path.write_text(json.dumps({"modules": [{"ip": "1", "do": {"C": "x"}}]}))
    with pytest.raises(ValueError, match="out of range"):
        engine.load_config(path)


def test_committed_config_still_names_every_channel():
    real = engine.load_config(ROOT / "config.json")
    assert [(m["ip"], sum(map(bool, m["di"])), sum(map(bool, m["do"]))) for m in real["modules"]] == [
        ("192.168.2.10", 12, 2), ("192.168.2.11", 12, 2),
        ("192.168.2.41", 24, 0), ("192.168.2.42", 24, 0),  # BTU9-16 buttons, wired, not served (2026-11-13)
        ("192.168.2.51", 24, 0), ("192.168.2.52", 24, 0), ("192.168.2.53", 0, 8),
        ("192.168.2.43", 0, 8),  # BTU9-16 LEDs (2026-11-14)
        ("192.168.2.31", 24, 0), ("192.168.2.32", 24, 0), ("192.168.2.33", 0, 8),  # BTU1-8, not served (2026-11-14)
        ("192.168.2.21", 24, 0), ("192.168.2.22", 12, 6),  # STU1-6 (2026-11-14), served since 2026-11-25
        ("192.168.2.12", 12, 2), ("192.168.2.13", 12, 2)]  # STU7-10 (sheet of 2026-11-14, config 2026-11-25)


@pytest.mark.skipif(find_browser() is None, reason="no Chrome or Edge on this PC")
def test_page_shows_no_server_when_app_dies(tmp_path):
    config = load(tmp_path, raw_config(tmp_path, calling=False))
    modules = [{"ip": m["ip"], "di_names": m["di"], "do_names": m["do"], "online": True, "error": None,
                "di": [i == 3 for i in range(16)], "do": [i == 6 for i in range(12)]} for m in config["modules"]]
    served = {"count": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                body, kind, code = (ROOT / "web" / "index.html").read_bytes(), "text/html; charset=utf-8", 200
            elif self.path == "/api/state" and served["count"] < 3:
                served["count"] += 1
                body, kind, code = json.dumps({"modules": modules}).encode(), "application/json", 200
            else:
                body, kind, code = b"", "text/plain", 503
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        dom = dump_dom(f"http://127.0.0.1:{server.server_address[1]}/", tmp_path)
    finally:
        server.shutdown()
        server.server_close()
    assert "NO SERVER" in dom
    assert 'class="module offline"' in dom


def test_a_bad_callback_does_not_kill_the_poller(tmp_path):
    config = load(tmp_path, raw_config(tmp_path, calling=False))
    ip = config["modules"][0]["ip"]
    sims = start_sims(config)
    calls = {"sample": 0}

    def bad_sample(di, do, t):
        calls["sample"] += 1
        raise KeyError("a bug in a callback")

    def bad_offline():
        raise TypeError("a bug in a callback")

    poller = engine.ModulePoller(ip, 0.01, 0.5, on_sample=bad_sample, on_offline=bad_offline)
    poller.start()
    wait_until(lambda: calls["sample"] > 3, what="samples after the callback raised")
    assert poller.state["online"] is True and poller.is_alive()
    sims[ip].drop()
    wait_until(lambda: not poller.state["online"], what="offline")
    sims[ip].restore()
    wait_until(lambda: poller.state["online"], what="online again")
    assert poller.is_alive()
    poller.stop()
    for sim in sims.values():
        sim.stop()


def test_cycle_s_only_with_hooks_and_page_ignores_it(tmp_path):
    config = load(tmp_path, raw_config(tmp_path, calling=False))
    ip = config["modules"][0]["ip"]
    sims = start_sims(config)
    plain = engine.Engine(config)
    plain.start()
    wait_until(lambda: plain.snapshot()["modules"][0]["online"], what="plain engine online")
    assert set(plain.snapshot()["modules"][0]) == TODAY_KEYS
    for poller in plain.pollers:
        poller.stop()

    hooked = engine.Engine(config, hooks={ip: {"on_sample": lambda di, do, t: None}})
    hooked.start()
    wait_until(lambda: hooked.snapshot()["modules"][0].get("cycle_s"), what="cycle_s measured")
    assert hooked.snapshot()["modules"][0]["cycle_s"] > 0
    assert "cycle_s" not in hooked.snapshot()["modules"][1]  # the other module has no hooks
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert "cycle_s" not in page
    for poller in hooked.pollers:
        poller.stop()
    for sim in sims.values():
        sim.stop()
