"""python3 app.py --check (hardening plan M1): reads the config and the saved state, says what is wrong, changes
nothing. No test here opens a socket: the module addresses are never contacted."""
import json
import subprocess
import sys

import pytest

from helpers import ROOT, raw_config
from station import check
from station.calls import CallList

FAR_IPS = ("192.0.2.10", "192.0.2.11")  # TEST-NET: not loopback, so LED approval applies; never contacted


def write(tmp_path, doc, name="config.json"):
    path = tmp_path / name
    path.write_text(json.dumps(doc) if not isinstance(doc, str) else doc, encoding="utf-8")
    return path


def run(tmp_path, doc):
    return check.check(write(tmp_path, doc), ROOT)


def tree(folder):
    """Every file under `folder` with its bytes, to show the check changed nothing."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_the_simulator_config_is_ok(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "calls.json").write_text(json.dumps(CallList().to_dict()), encoding="utf-8")
    report = run(tmp_path, raw_config(tmp_path))
    assert report.errors == [] and report.warnings == []
    assert report.notes[0].startswith("calling on: 1 AGV(s) (agv1)")


def test_a_monitor_only_config_is_ok(tmp_path):
    report = run(tmp_path, raw_config(tmp_path, calling=False))
    assert report.errors == [] and report.warnings == []
    assert report.notes == ["calling off: the DIO monitor only, 2 modules"]


def test_the_committed_config_parses(tmp_path):
    """Only the config itself: the live state folder and the credentials are this PC's, not the test's."""
    doc = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    doc["calling"]["state_dir"] = str(tmp_path / "state")
    doc["calling"]["log_dir"] = str(tmp_path / "logs")
    creds = tmp_path / "creds.json"
    creds.write_text(json.dumps({"username": "station", "password": "pw"}), encoding="utf-8")
    doc["calling"]["mqtt"]["credentials_file"] = str(creds)
    doc["calling"]["leds"]["write_enabled"] = False
    assert run(tmp_path, doc).errors == []


def test_no_file(tmp_path):
    report = check.check(tmp_path / "missing.json", ROOT)
    assert report.errors == [f"no config file at {tmp_path / 'missing.json'}"]


def test_bad_json_names_the_line(tmp_path):
    report = check.check(write(tmp_path, '{\n "host": "127.0.0.1",\n}'), ROOT)
    assert len(report.errors) == 1 and "line 3" in report.errors[0]


def test_a_module_with_no_ip(tmp_path):
    doc = raw_config(tmp_path)
    del doc["modules"][0]["ip"]
    assert "'ip'" in run(tmp_path, doc).errors[0]


@pytest.mark.parametrize("key, value", [
    ("poll_s", -0.1), ("poll_s", 0), ("poll_s", "0.1"), ("timeout_s", True), ("port", "8080"), ("port", 70000),
    ("host", ""),
])
def test_top_level_values_the_engine_does_not_check(tmp_path, key, value):
    doc = raw_config(tmp_path)
    doc[key] = value
    errors = run(tmp_path, doc).errors
    assert len(errors) == 1 and errors[0].startswith(f"{key}:")


def test_a_bad_module_address(tmp_path):
    doc = raw_config(tmp_path, ips=("192.168.2.300", "192.0.2.11"))
    assert run(tmp_path, doc).errors == ["modules: '192.168.2.300' is not an IPv4 address"]


def test_a_calling_error_names_the_key(tmp_path):
    doc = raw_config(tmp_path)
    doc["calling"]["dispatch"]["send_order"] = True
    errors = run(tmp_path, doc).errors
    assert len(errors) == 1 and errors[0].startswith("calling: ") and "send_order" in errors[0]


def test_unreadable_credentials(tmp_path):
    doc = raw_config(tmp_path, mqtt=True)
    doc["calling"]["mqtt"]["credentials_file"] = str(tmp_path / "nope.json")
    errors = run(tmp_path, doc).errors
    assert len(errors) == 1 and "credentials_file" in errors[0]


def test_a_bad_mqtt_port(tmp_path):
    doc = raw_config(tmp_path, mqtt=True)
    doc["calling"]["mqtt"]["port"] = "1883"
    assert run(tmp_path, doc).errors == ["calling.mqtt.port: '1883' must be a whole number from 1 to 65535"]


def test_led_writes_with_no_approval_file_is_an_error(tmp_path):
    doc = raw_config(tmp_path, ips=FAR_IPS, leds=True)
    (tmp_path / "state").mkdir()
    errors = run(tmp_path, doc).errors
    assert len(errors) == 1 and "dio_write_approved.json does not exist" in errors[0]


def test_led_writes_on_loopback_need_no_approval(tmp_path):
    report = run(tmp_path, raw_config(tmp_path, leds=True))  # as the station: loopback is always allowed
    assert report.errors == []
    assert "LED writes approved for 2 of 2 modules" in report.notes


def test_an_approval_that_misses_a_module_is_a_warning(tmp_path):
    doc = raw_config(tmp_path, ips=FAR_IPS, leds=True)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "dio_write_approved.json").write_text(
        json.dumps({"channels": {"192.0.2.10": [0, 6]}}), encoding="utf-8")
    (tmp_path / "state" / "calls.json").write_text(json.dumps(CallList().to_dict()), encoding="utf-8")
    report = run(tmp_path, doc)
    assert report.errors == []
    assert report.warnings == ["LED writes not approved for 192.0.2.11 DO [0, 6]: that module's LEDs are left alone"]
    assert "LED writes approved for 1 of 2 modules" in report.notes


def test_a_missing_state_folder_is_a_warning(tmp_path):
    report = run(tmp_path, raw_config(tmp_path))
    assert report.errors == []
    assert len(report.warnings) == 1 and "state_dir" in report.warnings[0] and "does not exist" in report.warnings[0]


def test_a_state_folder_with_no_calls_file_is_a_warning(tmp_path):
    (tmp_path / "state").mkdir()
    report = run(tmp_path, raw_config(tmp_path))
    assert report.errors == []
    assert len(report.warnings) == 1 and "calls.json does not exist" in report.warnings[0]


def test_good_saved_state_is_summed_up(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "calls.json").write_text(json.dumps(CallList().to_dict()), encoding="utf-8")
    (state / "traffic.json").write_text(json.dumps(
        {"schema": 1, "holder": "agv1", "request_id": "r1", "unconfirmed": False, "revoked": [],
         "z1_holds": {}, "z1_cleared": {}, "z1_forced": {}}), encoding="utf-8")
    report = run(tmp_path, raw_config(tmp_path))
    assert report.errors == [] and report.warnings == []
    assert "calls.json: 0 open call(s), 0 banner(s)" in report.notes
    assert "traffic.json: CLUSTER held by agv1, 0 Z1 operator hold(s)" in report.notes


@pytest.mark.parametrize("key, value", [("next_seq", "7"), ("next_banner_id", None), ("next_seq", 0)])
def test_a_hand_edited_counter_is_an_error(tmp_path, key, value):
    """CallList.from_dict takes these as they are, and the first press would then kill the core."""
    state = tmp_path / "state"
    state.mkdir()
    doc = CallList().to_dict()
    doc[key] = value
    (state / "calls.json").write_text(json.dumps(doc), encoding="utf-8")
    errors = run(tmp_path, raw_config(tmp_path)).errors
    assert len(errors) == 1 and errors[0].startswith(f"calls.json: {key} is")


def test_unreadable_state_is_a_warning_and_is_left_where_it_is(tmp_path):
    """The station sets a bad file aside at start; the check must not, since it runs beside a live station."""
    state = tmp_path / "state"
    state.mkdir()
    (state / "calls.json").write_text("{half a fi", encoding="utf-8")
    (state / "traffic.json").write_text(json.dumps({"schema": 9}), encoding="utf-8")
    (state / "traffic.json.tmp").write_text("{", encoding="utf-8")
    before = tree(tmp_path)
    report = run(tmp_path, raw_config(tmp_path))
    assert report.errors == []
    assert len(report.warnings) == 3
    assert any(w.startswith("calls.json cannot be read") for w in report.warnings)
    assert any(w.startswith("traffic.json is not valid traffic data") for w in report.warnings)
    assert any(w.startswith("traffic.json.tmp is left over") for w in report.warnings)
    assert tree(tmp_path) == before | {"config.json": (tmp_path / "config.json").read_bytes()}


def test_the_check_writes_nothing(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "calls.json").write_text(json.dumps(CallList().to_dict()), encoding="utf-8")
    path = write(tmp_path, raw_config(tmp_path, leds=True))
    before = tree(tmp_path)
    check.check(path, ROOT)
    assert tree(tmp_path) == before
    assert not (tmp_path / "logs").exists()  # the station would create it; the check does not


def test_app_check_exit_codes(tmp_path):
    good = write(tmp_path, raw_config(tmp_path), "good.json")
    bad = raw_config(tmp_path)
    bad["poll_s"] = -1
    bad = write(tmp_path, bad, "bad.json")
    ok = subprocess.run([sys.executable, str(ROOT / "app.py"), "--check", str(good)], capture_output=True, text=True,
                        timeout=30)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert ok.stdout.startswith(f"{good}: OK")
    failed = subprocess.run([sys.executable, str(ROOT / "app.py"), "--check", str(bad)], capture_output=True,
                            text=True, timeout=30)
    assert failed.returncode == 1
    assert failed.stdout.splitlines()[:2] == [f"{bad}: NOT OK, 1 error(s), 1 warning(s)",
                                              "  ERROR  poll_s: -1 must be a number above 0"]
