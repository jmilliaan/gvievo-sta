"""S5, S7: the hardware test tools, on loopback only. Nothing here was run against real hardware."""
import json
import time

import pytest

import led_test
import test_sender
from broker_fixture import PASSWORD, credentials_file, make_broker
from helpers import ROOT, load, raw_config, start_sims, wait_until
from station import config as sc
from station.core import AlreadyRunning, acquire_lock


@pytest.fixture
def broker(tmp_path):
    instance = make_broker(tmp_path)
    yield instance
    instance.stop()


def args(tmp_path, broker, *more):
    return ["--port", str(broker.port), "--password-file", str(credentials_file(tmp_path)),
            "--log", str(tmp_path / "sender.log"), *more]


def test_test_sender_refuses_a_real_broker_without_the_flag(tmp_path):
    with pytest.raises(SystemExit, match="--real"):
        test_sender.main(["--host", "192.168.2.250", "--machine", "MRU1", "--password-file", "unused"])
    test_sender.check_host("192.168.2.250", True)
    test_sender.check_host("127.0.0.1", False)


def test_test_sender_never_uses_the_station_client_id():
    from station import contract

    assert test_sender.CLIENT_ID == "gvi-test-sender" != contract.CLIENT_ID


def test_test_sender_logs_each_send(tmp_path, broker):
    for _ in range(2):
        test_sender.main(args(tmp_path, broker, "--machine", "MRU2", "--seen", "7"))
    lines = (tmp_path / "sender.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    body = json.loads(json.loads(lines[0])["body"])
    assert body["seenStateHeaderId"] == 7 and body["nodes"][2]["nodeId"] == "MW-2"
    assert PASSWORD not in "".join(lines)


def test_test_sender_builds_a_pair_closer_machine_first():
    from datetime import datetime, timezone

    parsed = test_sender.machines_arg("MRU3+MRU1")
    assert parsed == ["MRU1", "MRU3"]
    ns = type("A", (), dict(raw=None, cancel=None, order_id=None, machine=parsed, serial="agv1", manufacturer="gvi",
                            header=0, seen=5))
    topic, body = test_sender.build_body(ns, datetime.now(timezone.utc), datetime(2026, 11, 11, 8, 15, 30))
    doc = json.loads(body)
    assert topic == "order" and doc["orderId"] == "MRU1+MRU3-20261111T081530"
    assert [n["nodeId"] for n in doc["nodes"]] == ["HOME-N", "ATT", "MW-1", "MW-3", "ME-3", "ME-1", "HOME-N"]
    assert test_sender.machines_arg("STU10+STU7") == ["STU7", "STU10"]  # AGV 2 pairs too (2026-11-25)
    assert test_sender.machines_arg("BTU2+BTU5") == ["BTU5", "BTU2"]


@pytest.mark.parametrize("text", ["MRU1+MRU1", "MRU1+MRU2+MRU3", "MRU1+BTU17", "BTU8+BTU17", "STU6+STU7", "MRU5"])
def test_test_sender_refuses_a_bad_machine(text):
    import argparse

    with pytest.raises(argparse.ArgumentTypeError):
        test_sender.machines_arg(text)


@pytest.mark.parametrize("retain", [True, False])
def test_test_sender_can_send_raw_and_retained(tmp_path, broker, retain):
    raw = tmp_path / "bad.json"
    raw.write_bytes(b"{not json at all")
    more = ["--retain"] if retain else []
    test_sender.main(args(tmp_path, broker, "--raw", str(raw), "--topic", "instantActions", *more))
    if hasattr(broker, "messages"):
        wait_until(lambda: broker.messages("/instantActions"), what="the message")
        message = broker.messages("/instantActions")[0]
        assert message.payload == b"{not json at all" and message.retain is retain and message.client == "gvi-test-sender"


def _led_config(tmp_path, ips=None):
    doc = raw_config(tmp_path, leds=True, ips=ips)
    doc["calling"]["leds"].update(blink_on_s=0.5, blink_off_s=0.5)
    return load(tmp_path, doc)


def test_led_test_goes_through_the_allow_list(tmp_path):
    config = _led_config(tmp_path)
    sims = start_sims(config, allow_writes=True)
    sim = sims[config["modules"][0]["ip"]]
    try:
        writer = led_test.run(config, "MRU1", "solid", 0.3, app_dir=ROOT)
        channels = {channel for channel, _, _ in sim.writes()}
        assert channels <= {0, 6} and (0, True) in {(c, on) for c, on, _ in sim.writes()}
        assert sim.do[0] is False  # back off at the end
        assert writer.channel_status(0) == "ok" and sim.forbidden() == []
    finally:
        for item in sims.values():
            item.stop()


def test_led_test_refuses_without_the_approval_file(tmp_path):
    config = _led_config(tmp_path, ips=("192.168.2.10", "192.168.2.11"))
    with pytest.raises(sc.WriteNotApproved):
        led_test.run(config, "MRU1", "solid", 0.1, app_dir=ROOT)


def test_led_test_refuses_while_the_app_holds_the_lock(tmp_path):
    config = _led_config(tmp_path)
    cc = sc.parse(config, ROOT)
    lock = acquire_lock(cc.state_dir)
    try:
        with pytest.raises(AlreadyRunning):
            led_test.run(config, "MRU1", "solid", 0.1, app_dir=ROOT)
    finally:
        lock.close()


def test_tool_files_exist_where_the_plan_says():
    assert (ROOT / "tools" / "test_sender.py").exists() and (ROOT / "tools" / "led_test.py").exists()
    assert "paho-mqtt==2.1.0" in (ROOT / "requirements-station.txt").read_text(encoding="utf-8")
    for name in ("mosquitto.conf.example", "acl.example"):
        text = (ROOT / "broker" / name).read_text(encoding="utf-8")
        assert "password " not in text.lower().replace("password_file", "")
    assert "listener 1883 192.168.2.250" in (ROOT / "broker" / "mosquitto.conf.example").read_text(encoding="utf-8")
