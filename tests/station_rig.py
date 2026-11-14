"""Drives the station's core without its thread, a clock or a network, so tests decide what happens when."""
from helpers import ROOT, load, raw_config
from station import config as sc
from station.core import Station
from station.presses import Press


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def press_event(machine, kind, t=1000.0, channel=0, rise=1):
    return Press(machine=machine, type=kind, channel=channel, t_first=t, on_time=0.1, rise=rise)


class FakeLink:
    """Stands in for MqttLink. Records what would have been published."""

    def __init__(self, connected=True):
        self.is_connected = connected
        self.published = []
        self.started = False
        self.counters = {}

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def connected(self):
        return self.is_connected

    def publish(self, serial, topic, payload):
        if not self.is_connected:
            return False
        number = self.counters.get((serial, topic), 0)
        self.counters[(serial, topic)] = number + 1
        self.published.append((serial, topic, dict(payload, headerId=number)))
        return True

    def orders(self):
        return [p for _, t, p in self.published if t == "order"]

    def cancels(self):
        return [p for _, t, p in self.published if t == "instantActions"]


class Rig:
    def __init__(self, tmp_path, *, keep_state=False, before=None, mqtt=False, send_orders=False, link=None, ips=None,
                 engine=None, edit=None):
        self.tmp_path = tmp_path
        if not keep_state and (tmp_path / "state" / "calls.json").exists():
            (tmp_path / "state" / "calls.json").unlink()
        if before:
            before()
        self.doc = raw_config(tmp_path, mqtt=mqtt, send_orders=send_orders, ips=ips)
        if edit:
            edit(self.doc)  # e.g. add the BTU modules and switch BTU calls on
        self.config = load(tmp_path, self.doc)
        self.cc = sc.parse(self.config, ROOT)
        self.clock = Clock()
        self.link = link if link is not None else (FakeLink() if mqtt else None)
        factory = (lambda on_event: self.link) if self.link is not None else None
        self.station = Station(self.config, self.cc, clock=self.clock, link_factory=factory)
        if engine:
            self.station.attach_engine(engine)
        self.station.begin()

    def feed(self, *events):
        for event in events:
            self.station.put(event)
        return self.step()

    def step(self):
        self.station.step()
        return self

    def alerts(self):
        return " | ".join(self.station.snapshot["alerts"])

    def snapshot(self):
        return self.station.snapshot

    def log_events(self):
        import json

        self.station.log.flush()
        path = self.tmp_path / "logs" / "station.log"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def close(self):
        self.station.close()
