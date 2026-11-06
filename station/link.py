"""MQTT client for the station. paho is imported only when a real client is made, so MQTT off never loads it.

Callbacks only put events on the core queue: no logic runs on paho's thread, and JSON is parsed by station-core.
"""
import json
import time

from . import contract


def _real_client():
    import paho.mqtt.client as mqtt

    return mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=contract.CLIENT_ID,
        protocol=mqtt.MQTTv311,
        clean_session=True,
    )


def _reason_text(reason_code):
    text = str(reason_code)
    lowered = text.lower()
    if "password" in lowered or "not authori" in lowered:
        return f"bad credentials ({text})"
    return text


def _is_failure(reason_code):
    failure = getattr(reason_code, "is_failure", None)
    return bool(failure) if failure is not None else reason_code != 0


class MqttLink:
    """`settings` has host, port, username, password and agvs. The station has no last will."""

    def __init__(self, settings, on_event, client_factory=None):
        self.settings = settings
        self.on_event = on_event
        self.client_factory = client_factory or _real_client
        self.client = None
        self.is_connected = False
        self.header_ids = {}
        self.manufacturers = {agv["serial"]: agv["manufacturer"] for agv in settings.agvs}

    def start(self):
        client = self.client_factory()
        client.username_pw_set(self.settings.username, self.settings.password)
        client.reconnect_delay_set(contract.RECONNECT_S, contract.RECONNECT_S)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.connect_async(self.settings.host, self.settings.port, keepalive=contract.KEEPALIVE_S)
        client.loop_start()
        self.client = client

    def stop(self):
        if self.client:
            self.is_connected = False
            self.client.disconnect()
            self.client.loop_stop()

    def connected(self):
        return self.is_connected

    def publish(self, serial, topic, payload):
        """False, and nothing is kept, when not connected. headerId counts per topic, +1 on each send."""
        if not self.is_connected:
            return False
        key = (serial, topic)
        number = self.header_ids.get(key, 0)
        body = dict(payload, headerId=number)
        info = self.client.publish(
            contract.topic(self.manufacturers[serial], serial, topic), json.dumps(body), qos=0, retain=False)
        if info.rc != 0:
            return False
        self.header_ids[key] = number + 1
        return True

    # -- paho's thread -------------------------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if _is_failure(reason_code):
            self.is_connected = False
            self.on_event(("mqtt_disconnected", _reason_text(reason_code)))
            return
        # Clean session: the broker has forgotten us, on every connect.
        for manufacturer in sorted(set(self.manufacturers.values())):
            client.subscribe(contract.topic(manufacturer, "+", "state"), qos=0)
            client.subscribe(contract.topic(manufacturer, "+", "connection"), qos=1)
        self.is_connected = True
        self.on_event(("mqtt_connected",))

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.is_connected = False
        self.on_event(("mqtt_disconnected", _reason_text(reason_code)))

    def _on_message(self, client, userdata, message):
        self.on_event(("mqtt_message", message.topic, message.payload, message.retain, time.monotonic()))
