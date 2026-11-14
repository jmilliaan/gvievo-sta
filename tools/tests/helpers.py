"""Shared test helpers. Every address used here is loopback."""
import copy
import itertools
import json
import shutil
import subprocess
import time
from pathlib import Path

import engine
from sim_modules import SimModule

ROOT = Path(__file__).resolve().parents[2]  # tools/tests/ -> the repo
SIM_CONFIG = Path(__file__).parent / "fixtures" / "config_sim.json"
_address = itertools.count(1)


def wait_until(predicate, timeout=5.0, step=0.01, what="condition"):
    """Poll until true. Raises with `what` so a timeout says what it was waiting for."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(step)
    raise AssertionError(f"timed out after {timeout} s waiting for {what}")


def fresh_ips():
    """Two loopback addresses used by no other test, so a leftover poller finds nothing."""
    n = next(_address)
    high, low = divmod(n, 250)  # past 250 tests, carry into the second octet
    return f"127.{20 + high}.{low}.10", f"127.{20 + high}.{low}.11"


def raw_config(tmp_path, *, ips=None, calling=True, mqtt=False, send_orders=False, leds=False,
               broker_port=None, credentials=None):
    """The simulator config as a dict, with this test's addresses and folders."""
    doc = json.loads(SIM_CONFIG.read_text(encoding="utf-8"))
    ips = ips or fresh_ips()
    for module, ip in zip(doc["modules"], ips):
        module["ip"] = ip
    if not calling:
        del doc["calling"]
        return doc
    block = doc["calling"]
    block["state_dir"] = str(tmp_path / "state")
    block["log_dir"] = str(tmp_path / "logs")
    block["mqtt"]["enabled"] = mqtt
    block["dispatch"]["send_orders"] = send_orders
    block["leds"]["write_enabled"] = leds
    if broker_port:
        block["mqtt"]["port"] = broker_port
    creds = credentials or tmp_path / "creds.json"
    if mqtt and not credentials:
        creds.write_text(json.dumps({"username": "station", "password": "s3cret-test-pw"}), encoding="utf-8")
    block["mqtt"]["credentials_file"] = str(creds)
    return doc


def load(tmp_path, doc, name="config.json"):
    """Write the dict and load it the way app.py does."""
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return engine.load_config(path)


def start_sims(config, allow_writes=False):
    sims = {}
    for module in config["modules"]:
        sim = SimModule(module["ip"], di_count=len(module["di"]), do_count=len(module["do"])).start()
        sim.allow_writes(allow_writes)
        sims[module["ip"]] = sim
    return sims


def clone(doc):
    return copy.deepcopy(doc)


def find_browser():
    """Chrome or Edge for the page tests, or None."""
    for path in (
        "C:/Program Files/Google/Chrome/Application/chrome.exe",
        "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
        "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
        "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    ):
        if Path(path).exists():
            return path
    return shutil.which("chrome") or shutil.which("msedge")


def dump_dom(url, tmp_path, budget_ms=2500):
    """The page's DOM after it has run for a while, from a headless browser."""
    browser = find_browser()
    profile = tmp_path / f"profile-{next(_address)}"
    result = subprocess.run(
        [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
         f"--user-data-dir={profile}", f"--virtual-time-budget={budget_ms}", "--dump-dom", url],
        capture_output=True, timeout=60,
    )
    return result.stdout.decode("utf-8", "replace")
