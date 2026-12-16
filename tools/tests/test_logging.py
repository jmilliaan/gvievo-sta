import json
import shutil
import subprocess
import sys
import time

from tools.tests.helpers import ROOT, load, raw_config
from station.applog import AppLog
from station.presses import Ambiguous, Samples, TooShort
from tools.tests.station_helpers import connect, idle_doc, state_message
from tools.tests.station_rig import Rig, press_event


def test_no_files_when_calling_off(tmp_path):
    for name in ("app.py", "engine.py", "web/index.html"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "off.json").write_text(json.dumps(raw_config(tmp_path, calling=False)), encoding="utf-8")
    app = subprocess.Popen([sys.executable, "app.py", "off.json"], cwd=tmp_path,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1.5)
    finally:
        app.kill()
        app.wait()
    made = {p.name for p in tmp_path.iterdir()} - {"app.py", "engine.py", "web", "off.json", "__pycache__"}
    assert made == set()


def test_log_contains_no_password(tmp_path):
    rig = Rig(tmp_path, mqtt=True)
    rig.feed(press_event("MRU1", "A"))
    rig.close()
    text = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "logs").iterdir())
    assert "s3cret-test-pw" not in text
    assert '"event": "start"' in text


def test_each_call_event_logged(tmp_path):
    rig = Rig(tmp_path)
    rig.feed(press_event("MRU1", "A"))
    rig.feed(press_event("MRU1", "B", rise=2))     # ignored
    rig.feed(TooShort(machine="MRU2", type="C", channel=2))
    rig.feed(Ambiguous(machine="MRU3", channels=(0, 1)))
    seen = [e["event"] for e in rig.log_events()]
    for name in ("start", "press", "call_new", "press_ignored", "press_too_short", "press_ambiguous"):
        assert name in seen, name
    rig.close()


def test_press_samples_says_what_the_rise_became(tmp_path):
    rig = Rig(tmp_path)
    rig.feed(press_event("MRU1", "A", rise=1))
    rig.feed(Samples(machine="MRU1", channel=0, on_samples=3, on_time=0.2, outcome="press", rise=1))
    rig.feed(press_event("MRU1", "A", rise=2))
    rig.feed(Samples(machine="MRU1", channel=0, on_samples=2, on_time=0.1, outcome="press", rise=2))
    rig.feed(Samples(machine="MRU2", channel=8, on_samples=1, on_time=0.0, outcome="too_short", rise=3))
    rig.feed(Samples(machine="MRU3", channel=0, on_samples=2, on_time=0.1, outcome="ambiguous", rise=4))
    outcomes = [e["outcome"] for e in rig.log_events() if e["event"] == "press_samples"]
    assert outcomes == ["call", "ignored", "too_short", "ambiguous"]
    rig.close()


def test_cycle_time_logged_once_a_minute(tmp_path):
    rig = Rig(tmp_path)
    hooks = rig.station.hooks()
    ip = rig.config["modules"][0]["ip"]
    sample = hooks[ip]["on_sample"]
    di, do = [False] * 16, [False] * 12
    for i in range(50):
        sample(di, do, 1000.0 + i * 0.1)
    assert [e for e in rig.log_events() if e["event"] == "cycle_time"] == []
    sample(di, do, 1061.0)
    logged = [e for e in rig.log_events() if e["event"] == "cycle_time"]
    assert len(logged) == 1 and logged[0]["ip"] == ip and logged[0]["min"] > 0
    sample(di, do, 1061.1)
    assert len([e for e in rig.log_events() if e["event"] == "cycle_time"]) == 1
    rig.close()


def test_module_online_and_offline_logged(tmp_path):
    rig = Rig(tmp_path)
    hooks = rig.station.hooks()
    ip = rig.config["modules"][0]["ip"]
    hooks[ip]["on_sample"]([False] * 16, [False] * 12, 1000.0)
    hooks[ip]["on_offline"]()
    rig.step()
    seen = [e["event"] for e in rig.log_events()]
    assert "module_online" in seen and "module_offline" in seen
    rig.close()


def saved_states(tmp_path):
    return [json.loads(line) for path in sorted((tmp_path / "logs").glob("state-*.jsonl"))
            for line in path.read_text(encoding="utf-8").splitlines()]


def test_unproven_values_are_not_saved(tmp_path):
    rig = Rig(tmp_path, mqtt=True)
    doc = idle_doc()
    doc["powerSupply"] = {"stateOfCharge": 0, "charging": False, "batteryVoltage": 48.9}
    doc["safetyState"] = {"activeEmergencyStop": "NONE", "fieldViolation": True}
    rig.feed(connect(rig), state_message(rig, doc))
    doc["safetyState"] = {"activeEmergencyStop": "MANUAL", "fieldViolation": False}
    rig.feed(state_message(rig, doc))
    first, second = saved_states(tmp_path)
    assert first["powerSupply"] == {"batteryVoltage": 48.9}
    assert first["safetyState"] == {"activeEmergencyStop": None, "fieldViolation": None}
    assert second["safetyState"] == doc["safetyState"]  # these two do prove something
    assert rig.snapshot()["agvs"][0]["emergency_stop"] == "MANUAL"  # the screen reads the message itself
    rig.close()


def test_two_agvs_do_not_defeat_the_duplicate_filter(tmp_path):
    log = AppLog(tmp_path / "logs")
    for i in range(10):
        for serial in ("agv1", "agv2"):
            log.state(dict(idle_doc(), serialNumber=serial, headerId=i), 1000.0 + i)
    assert [s["serialNumber"] for s in saved_states(tmp_path)] == ["agv1", "agv2"]
    log.state(dict(idle_doc(), serialNumber="agv1"), 1061.0)  # one a minute
    assert len(saved_states(tmp_path)) == 3
    log.close()


def test_a_hold_is_logged_with_its_cause_and_length(tmp_path):
    rig = Rig(tmp_path, mqtt=True)
    free, held = idle_doc(), idle_doc()
    held["lastNodeId"] = "ATT"
    held["errors"] = [{"errorType": "AGV_HOLD", "errorLevel": "WARNING", "errorReferences": [
        {"referenceKey": "holdCause", "referenceValue": "field"},
        {"referenceKey": "code", "referenceValue": "FIELD_BLOCKED"}]}]
    rig.feed(connect(rig), state_message(rig, held))
    rig.clock.advance(1)
    rig.feed(state_message(rig, held))
    rig.clock.advance(4)
    rig.feed(state_message(rig, free))
    events = [e for e in rig.log_events() if e["event"].startswith("agv_hold")]
    assert [e["event"] for e in events] == ["agv_hold", "agv_hold_end"]
    assert all((e["serial"], e["cause"], e["code"], e["last_node"]) == ("agv1", "field", "FIELD_BLOCKED", "ATT")
               for e in events)
    assert events[1]["seconds"] == 5.0
    rig.close()
