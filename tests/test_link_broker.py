"""S4: MqttLink with real paho against a real socket. Uses Mosquitto when installed, else the mini broker."""
import json
import queue
import threading
import time
from types import SimpleNamespace

import paho.mqtt.client as mqtt
import pytest

from broker_fixture import PASSWORD, find_mosquitto, make_broker
from helpers import wait_until
from station.link import MqttLink

needs_mosquitto = pytest.mark.skipif(not find_mosquitto(), reason="Mosquitto is not installed: its own ACL is untested")
AGVS = [{"serial": "agv1", "manufacturer": "gvi", "home_node": "HOME-N", "attach_node": "ATT"}]
ROOT_TOPIC = "vda5050/v3/gvi/agv1"


@pytest.fixture
def broker(tmp_path):
    instance = make_broker(tmp_path)
    yield instance
    instance.stop()


class Watcher:
    def __init__(self, broker, user, topic="vda5050/v3/gvi/#", client_id="test-watch"):
        self.messages = []
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv311)
        self.client.username_pw_set(user, PASSWORD)
        self.ready = threading.Event()
        self.client.on_connect = lambda c, *_: (c.subscribe(topic, 1), self.ready.set())
        self.client.on_message = lambda c, u, m: self.messages.append(m)
        self.client.connect("127.0.0.1", broker.port, 10)
        self.client.loop_start()
        self.ready.wait(5)
        time.sleep(0.1)

    def close(self):
        self.client.disconnect()
        self.client.loop_stop()


def start_link(broker, password=PASSWORD):
    events = queue.Queue()
    settings = SimpleNamespace(host="127.0.0.1", port=broker.port, username="station", password=password, agvs=AGVS)
    link = MqttLink(settings, events.put)
    link.start()
    return link, events


def next_kind(events, kind, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            event = events.get(timeout=max(0.01, deadline - time.monotonic()))
        except queue.Empty:
            break
        if event[0] == kind:
            return event
    raise AssertionError(f"no {kind} event")


def test_connects_with_password(broker):
    link, events = start_link(broker)
    next_kind(events, "mqtt_connected")
    assert link.connected()
    link.stop()


def test_wrong_password_is_reported(broker):
    link, events = start_link(broker, password="wrong")
    event = next_kind(events, "mqtt_disconnected")
    assert "bad credentials" in event[1] and PASSWORD not in event[1]
    assert not link.connected()
    assert link.publish("agv1", "order", {"a": 1}) is False
    link.stop()


def _agv_client(broker, client_id="gvi-agv1"):
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv311)
    client.username_pw_set("agv1", PASSWORD)
    return client


def test_retained_connection_arrives_on_subscribe(broker):
    agv = _agv_client(broker)
    agv.connect("127.0.0.1", broker.port, 10)
    agv.loop_start()
    agv.publish(f"{ROOT_TOPIC}/connection", json.dumps({"connectionState": "ONLINE"}), qos=1, retain=True).wait_for_publish(3)
    link, events = start_link(broker)
    event = next_kind(events, "mqtt_message")
    assert event[1] == f"{ROOT_TOPIC}/connection" and event[3] is True
    link.stop()
    agv.disconnect()
    agv.loop_stop()


def test_nothing_is_ever_published_retained(broker):
    watcher = Watcher(broker, "watch")
    link, events = start_link(broker)
    next_kind(events, "mqtt_connected")
    assert link.publish("agv1", "order", {"headerId": 0})
    assert link.publish("agv1", "instantActions", {"headerId": 0})
    wait_until(lambda: len(watcher.messages) == 2, what="both messages at the watcher")
    assert [m.retain for m in watcher.messages] == [False, False]
    assert all(m.qos == 0 for m in watcher.messages)
    link.stop()
    # A new subscriber gets nothing retained on these topics.
    late = Watcher(broker, "watch", client_id="test-late")
    time.sleep(0.3)
    assert late.messages == []
    late.close()
    watcher.close()


def test_no_publish_while_disconnected_is_delivered_later(broker):
    link, events = start_link(broker)
    next_kind(events, "mqtt_connected")
    broker.stop()
    next_kind(events, "mqtt_disconnected")
    assert link.publish("agv1", "order", {"headerId": 0, "lost": True}) is False
    broker.start()
    next_kind(events, "mqtt_connected", timeout=10)
    watcher = Watcher(broker, "watch")
    time.sleep(0.5)
    assert watcher.messages == []
    if not getattr(broker, "real", True):
        assert broker.messages("/order") == []
    watcher.close()
    link.stop()


def test_a_publish_racing_the_disconnect_is_not_delivered_later(broker):
    """paho may still think it is connected for a moment. Whatever it held must not reach the new session."""
    link, events = start_link(broker)
    next_kind(events, "mqtt_connected")
    broker.stop()
    link.is_connected = True  # forced: the window in which paho has not noticed yet
    link.publish("agv1", "order", {"headerId": 0, "raced": True})
    link.is_connected = False
    next_kind(events, "mqtt_disconnected")
    broker.start()
    next_kind(events, "mqtt_connected", timeout=10)
    time.sleep(0.5)
    if not getattr(broker, "real", True):
        assert broker.messages("/order") == []
    link.stop()


def test_reconnect_every_two_seconds_and_resubscribe(broker):
    link, events = start_link(broker)
    next_kind(events, "mqtt_connected")
    broker.stop()
    next_kind(events, "mqtt_disconnected")
    started = time.monotonic()
    broker.start()
    next_kind(events, "mqtt_connected", timeout=10)
    assert time.monotonic() - started < 6
    agv = _agv_client(broker)
    agv.connect("127.0.0.1", broker.port, 10)
    agv.loop_start()
    agv.publish(f"{ROOT_TOPIC}/state", "{}", qos=0).wait_for_publish(3)
    next_kind(events, "mqtt_message")  # subscribed again, or this would never arrive
    agv.disconnect()
    agv.loop_stop()
    link.stop()


def test_broker_restart_clears_connection_view(tmp_path):
    from station_helpers import connection_message
    from station_rig import Rig

    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    rig.feed(("mqtt_connected",), connection_message("ONLINE"))
    assert rig.station.views["agv1"].connection == "ONLINE"
    rig.feed(("mqtt_disconnected", "gone"))
    assert rig.station.views["agv1"].connection is None
    rig.feed(("mqtt_connected",))
    assert rig.station.views["agv1"].connection is None
    rig.close()


def test_retained_messages_are_gone_after_a_broker_restart(broker):
    agv = _agv_client(broker)
    agv.connect("127.0.0.1", broker.port, 10)
    agv.loop_start()
    agv.publish(f"{ROOT_TOPIC}/connection", "x", qos=1, retain=True).wait_for_publish(3)
    agv.disconnect()
    agv.loop_stop()
    broker.stop()
    broker.start()
    watcher = Watcher(broker, "watch")
    time.sleep(0.3)
    assert watcher.messages == []
    watcher.close()


def test_last_will_reaches_the_station(broker):
    from fake_agv import FakeAgv

    link, events = start_link(broker)
    next_kind(events, "mqtt_connected")
    agv = FakeAgv(broker.port, PASSWORD).connect()
    agv.kill()

    def is_broken():
        try:
            event = events.get(timeout=0.2)
        except queue.Empty:
            return False
        return event[0] == "mqtt_message" and event[1].endswith("/connection") \
            and json.loads(event[2])["connectionState"] == "CONNECTION_BROKEN"

    wait_until(is_broken, timeout=20, what="the last will")
    link.stop()


@needs_mosquitto
def test_acl_blocks_station_writing_state(broker):
    watcher = Watcher(broker, "watch")
    link, events = start_link(broker)
    next_kind(events, "mqtt_connected")
    link.client.publish(f"{ROOT_TOPIC}/state", "{}", qos=0)
    time.sleep(0.5)
    assert watcher.messages == []
    link.stop()
    watcher.close()


@needs_mosquitto
def test_watch_user_sees_order_and_cannot_publish(broker):
    watcher = Watcher(broker, "watch")
    link, events = start_link(broker)
    next_kind(events, "mqtt_connected")
    assert link.publish("agv1", "order", {"headerId": 0})
    wait_until(lambda: len(watcher.messages) == 1, what="the order at the watcher")
    watcher.client.publish(f"{ROOT_TOPIC}/order", "{}", qos=0)
    time.sleep(0.5)
    assert len(watcher.messages) == 1
    link.stop()
    watcher.close()
