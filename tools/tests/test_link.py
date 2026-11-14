"""S4: MqttLink with an injected client, and the message checks of section 10.5."""
import json
import subprocess
import sys
from types import SimpleNamespace

from helpers import ROOT
from station import contract
from station.link import MqttLink
from station_helpers import STATE_TOPIC, connect, idle_doc, state_message
from station_rig import Rig

SETTINGS = SimpleNamespace(host="127.0.0.1", port=18830, username="station", password="pw", agvs=[
    {"serial": "agv1", "manufacturer": "gvi", "home_node": "HOME-N", "attach_node": "ATT"}])


class FakeClient:
    def __init__(self):
        self.calls, self.subscribed, self.published = {}, [], []
        self.will = None

    def username_pw_set(self, username, password):
        self.calls["credentials"] = (username, password)

    def reconnect_delay_set(self, low, high):
        self.calls["reconnect"] = (low, high)

    def connect_async(self, host, port, keepalive):
        self.calls["connect"] = (host, port, keepalive)

    def loop_start(self):
        self.calls["loop"] = True

    def will_set(self, *args, **kwargs):
        self.will = args

    def subscribe(self, topic, qos):
        self.subscribed.append((topic, qos))

    def publish(self, topic, payload, qos, retain):
        self.published.append((topic, json.loads(payload), qos, retain))
        return SimpleNamespace(rc=0)


def make():
    client = FakeClient()
    events = []
    link = MqttLink(SETTINGS, events.append, client_factory=lambda: client)
    link.start()
    return link, client, events


def good_connect(link, client):
    link._on_connect(client, None, None, 0, None)


def test_settings_are_as_the_contract_says():
    _, client, _ = make()
    assert client.calls["connect"] == ("127.0.0.1", 18830, contract.KEEPALIVE_S) and contract.KEEPALIVE_S == 10
    assert client.calls["reconnect"] == (2, 2)
    assert client.calls["credentials"] == ("station", "pw")
    source = (ROOT / "station" / "link.py").read_text(encoding="utf-8")
    for needed in ("CallbackAPIVersion.VERSION2", "MQTTv311", "clean_session=True", "client_id=contract.CLIENT_ID"):
        assert needed in source
    assert contract.CLIENT_ID == "gvi-station"


def test_no_last_will_is_set():
    _, client, _ = make()
    assert client.will is None


def test_resubscribes_on_every_connect():
    link, client, events = make()
    good_connect(link, client)
    good_connect(link, client)
    wanted = [("vda5050/v3/gvi/+/state", 0), ("vda5050/v3/gvi/+/connection", 1)]
    assert client.subscribed == wanted * 2
    assert events.count(("mqtt_connected",)) == 2


def test_publish_returns_false_when_disconnected():
    link, client, _ = make()
    assert link.publish("agv1", "order", {"a": 1}) is False
    assert client.published == []


def test_header_ids_count_per_topic():
    link, client, _ = make()
    good_connect(link, client)
    for _ in range(2):
        link.publish("agv1", "order", {"headerId": 99})
    link.publish("agv1", "instantActions", {"headerId": 99})
    assert [p[1]["headerId"] for p in client.published] == [0, 1, 0]
    assert all(p[2] == 0 and p[3] is False for p in client.published)


def test_on_message_only_queues():
    link, client, events = make()
    message = SimpleNamespace(topic=STATE_TOPIC, payload=b"not json", retain=False)
    link._on_message(client, None, message)
    assert events[0][:4] == ("mqtt_message", STATE_TOPIC, b"not json", False)


def test_bad_credentials_are_named():
    link, client, events = make()
    link._on_connect(client, None, None, "Bad user name or password", None)
    assert not link.connected() and "bad credentials" in events[0][1]


def _rig(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    rig.feed(connect(rig))
    return rig


def test_bad_state_does_not_refresh_freshness(tmp_path):
    rig = _rig(tmp_path)
    rig.feed(state_message(rig, idle_doc()))
    fresh_t = rig.station.views["agv1"].last_state_t
    rig.clock.advance(1)
    missing = idle_doc()
    del missing["safetyState"]
    wrong_shape = idle_doc()
    wrong_shape["errors"] = "none"
    for bad in (missing, wrong_shape, dict(idle_doc(), version="2.0.0")):
        rig.feed(state_message(rig, bad))
    rig.feed(("mqtt_message", STATE_TOPIC, b"{not json", False, rig.clock()))
    assert rig.station.views["agv1"].last_state_t == fresh_t
    dropped = [e for e in rig.log_events() if e["event"] == "message_dropped"]
    assert len(dropped) == 4
    rig.close()


def test_wrong_serial_is_dropped(tmp_path):
    rig = _rig(tmp_path)
    topic = "vda5050/v3/gvi/agv9/state"
    rig.feed(state_message(rig, dict(idle_doc(), serialNumber="agv9"), topic))
    rig.feed(state_message(rig, dict(idle_doc(), serialNumber="agv9"), STATE_TOPIC))
    assert rig.station.views["agv1"].last_state is None
    assert sum(e["event"] == "message_dropped" for e in rig.log_events()) == 2
    rig.close()


def test_a_dropped_kind_is_logged_once(tmp_path):
    rig = _rig(tmp_path)
    for _ in range(3):
        rig.feed(("mqtt_message", STATE_TOPIC, b"{bad", False, rig.clock()))
    assert sum(e["event"] == "message_dropped" for e in rig.log_events()) == 1
    rig.close()


def test_paho_not_imported_when_mqtt_off(tmp_path):
    script = (
        "import sys; sys.path[:0] = [r'%s', r'%s/tools/tests']\n"
        "from pathlib import Path\n"
        "from station_rig import Rig\n"
        "rig = Rig(Path(r'%s'))\n"
        "assert not [m for m in sys.modules if m.startswith('paho')], 'paho loaded'\n"
        "assert 'station.link' not in sys.modules, 'link loaded'\n"
        "rig.close()\n"
    ) % (ROOT, ROOT, tmp_path)
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
