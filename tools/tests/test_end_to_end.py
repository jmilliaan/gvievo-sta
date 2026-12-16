"""S5: sim modules, the station with its real threads, a real broker and the fake AGV. Loopback only.

This proves the station against the contract. It does not prove the real AGV.
"""
import time

import pytest

import engine
from broker_fixture import PASSWORD, credentials_file, make_broker
from fake_agv import FakeAgv
from helpers import ROOT, load, raw_config, start_sims, wait_until
from station import calls as c
from station import config as sc
from station.core import Station

ORDER_OF_STATES = ["TO_PICKUP", "AT_PICKUP", "TO_MACHINE", "AT_RELEASE", "TURNING", "AT_ATTACH", "RETURNING"]
TIMEOUT = 8.0


class World:
    def __init__(self, tmp_path, *, send_orders=True, agv_trolley="none", leds=False, pair_wait_s=0):
        self.tmp_path = tmp_path
        self.broker = make_broker(tmp_path)
        creds = credentials_file(tmp_path)
        doc = raw_config(tmp_path, mqtt=True, send_orders=send_orders, broker_port=self.broker.port,
                         credentials=creds, leds=leds)
        doc["calling"]["dispatch"]["mru"]["pair_wait_s"] = pair_wait_s
        self.config = load(tmp_path, doc)
        self.sims = start_sims(self.config, allow_writes=leds)
        self.agv = FakeAgv(self.broker.port, PASSWORD)
        self.agv.trolley = agv_trolley
        self.station = None
        self.engine = None
        self.start_station()
        self.agv.connect()
        self.wait_free()

    def start_station(self):
        cc = sc.parse(self.config, ROOT)
        self.station = Station(self.config, cc)
        self.engine = engine.Engine(self.config, hooks=self.station.hooks())
        self.station.attach_engine(self.engine)
        self.engine.start()
        self.station.start()
        wait_until(lambda: all(p.state["online"] for p in self.engine.pollers), what="modules online")

    def stop_station(self):
        self.station.stop()
        for poller in self.engine.pollers:
            poller.stop()

    def wait_free(self):
        wait_until(lambda: self.station.snapshot["agvs"][0]["free"], TIMEOUT, what="the AGV to be free")

    def press(self, machine, kind):
        name = f"{machine}.{kind}"
        for module in self.config["modules"]:
            if name in module["di"]:
                self.sims[module["ip"]].press(module["di"].index(name), 0.3)
                return
        raise KeyError(name)

    def call_state(self, machine):
        call = self.station.calls.open_for(machine)
        return call.state if call else None

    def wait_state(self, machine, state):
        wait_until(lambda: self.call_state(machine) == state, TIMEOUT, what=f"{machine} {state}")

    def wait_closed(self, machine):
        wait_until(lambda: self.station.calls.open_for(machine) is None, TIMEOUT, what=f"{machine} to end")
        return self.station.calls.recent[-1]

    def close(self):
        if self.agv.client:
            self.agv.kill()
        self.stop_station()
        self.broker.stop()
        for sim in self.sims.values():
            sim.stop()


@pytest.fixture
def world(tmp_path):
    instance = World(tmp_path)
    yield instance
    instance.close()


def run_whole_trip(world, machine, kind="A"):
    """Press, then drive the fake AGV stage by stage, checking the call at each one."""
    world.press(machine, kind)

    def stage(name):
        if name == "CLOSED":
            return
        world.wait_state(machine, name)

    wait_until(lambda: world.agv.order_id.startswith(machine), TIMEOUT, what=f"{machine} accepted")
    world.agv.run_trip(stage)
    return world.wait_closed(machine)


def test_full_trip_call_states_in_order(world):
    seen = []
    world.press("MRU3", "C")

    def stage(name):
        if name != "CLOSED":
            world.wait_state("MRU3", name)
            seen.append(world.call_state("MRU3"))

    wait_until(lambda: world.agv.order_id.startswith("MRU3"), TIMEOUT, what="MRU3 accepted")
    world.agv.run_trip(stage)
    call = world.wait_closed("MRU3")
    assert seen == ORDER_OF_STATES and call.state == c.CLOSED


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_full_trip_for_each_machine(world, n):
    call = run_whole_trip(world, f"MRU{n}")
    assert call.state == c.CLOSED
    order = world.agv.received_orders()[-1]
    assert [x["nodeId"] for x in order["nodes"]] == ["HOME-N", "ATT", f"MW-{n}", f"ME-{n}", "HOME-N"]


def test_two_machines_served_in_order(world):
    world.press("MRU2", "B")
    wait_until(lambda: world.agv.order_id.startswith("MRU2"), TIMEOUT, what="MRU2 accepted")
    world.press("MRU1", "A")
    wait_until(lambda: world.station.calls.open_for("MRU1"), TIMEOUT, what="the second call")
    world.agv.run_trip()
    assert world.wait_closed("MRU2").state == c.CLOSED
    wait_until(lambda: world.agv.order_id.startswith("MRU1"), TIMEOUT, what="MRU1 accepted next")


def test_four_machines_one_at_a_time(world):
    for machine in ("MRU4", "MRU2", "MRU1", "MRU3"):
        world.press(machine, "A")
        wait_until(lambda m=machine: world.station.calls.open_for(m), TIMEOUT, what=machine)
    for machine in ("MRU4", "MRU2", "MRU1", "MRU3"):
        wait_until(lambda m=machine: world.agv.order_id.startswith(m), TIMEOUT, what=f"{machine} accepted")
        world.wait_state(machine, "TO_PICKUP")
        assert sum(x.state != c.QUEUED for x in world.station.calls.open_calls()) == 1
        world.agv.run_trip()
        assert world.wait_closed(machine).state == c.CLOSED


def test_type_on_screen_is_the_button_pressed(world):
    world.press("MRU3", "F")
    wait_until(lambda: world.station.snapshot["current"], TIMEOUT, what="a current call")
    assert world.station.snapshot["current"]["type"] == "F"
    for order in world.agv.received_orders():
        assert '"F"' not in str(order).replace("'", '"')


def test_refused_start_shows_reason_and_trip_goes_on(world):
    world.press("MRU3", "C")
    wait_until(lambda: world.agv.order_id, TIMEOUT, what="acceptance")
    world.agv.arrive()
    world.wait_state("MRU3", "AT_PICKUP")
    assert world.agv.press_start() is False  # no trolley on
    wait_until(lambda: any(e["type"] == "START_REFUSED" for e in world.station.snapshot["agvs"][0]["errors"]),
               TIMEOUT, what="the refusal on the screen")
    assert world.call_state("MRU3") == "AT_PICKUP"
    world.agv.set_trolley("present")
    assert world.agv.press_start() is True
    world.agv.warning_done()
    world.wait_state("MRU3", "TO_MACHINE")


def test_departure_cancelled_requeues_same_place_new_id(world):
    world.press("MRU3", "C")
    wait_until(lambda: world.agv.order_id, TIMEOUT, what="acceptance")
    first = world.agv.order_id
    world.press("MRU1", "A")
    wait_until(lambda: world.station.calls.open_for("MRU1"), TIMEOUT, what="the second call")
    seq = world.station.calls.open_for("MRU3").seq
    world.wait_state("MRU3", "TO_PICKUP")
    world.agv.cancel_warning("REAR_FIELD_NOT_CLEAR")
    wait_until(lambda: world.station.calls.open_for("MRU3").requeues == 1, TIMEOUT, what="the requeue")
    call = world.station.calls.open_for("MRU3")
    assert call.seq == seq and call.state == c.QUEUED
    world.agv.holdoff = False
    world.agv.set_at_home(True)
    wait_until(lambda: world.agv.order_id != first and world.agv.order_id, TIMEOUT, what="the new order")
    assert world.agv.order_id.startswith("MRU3")  # MRU1 did not overtake


def test_abort_closes_and_button_live_again(world):
    world.press("MRU3", "C")
    wait_until(lambda: world.agv.order_id, TIMEOUT, what="acceptance")
    world.wait_state("MRU3", "TO_PICKUP")
    world.agv.abort(with_fault=True)
    call = world.wait_closed("MRU3")
    assert call.state == c.ABORTED
    wait_until(lambda: world.station.snapshot["banners"], TIMEOUT, what="the banner")
    assert "Trip MRU3 terhenti" in world.station.snapshot["banners"][0]["text"]
    time.sleep(0.6)  # the first simulated press has ended and the button has re-armed
    world.press("MRU3", "A")
    wait_until(lambda: world.station.calls.open_for("MRU3"), TIMEOUT, what="a new call")
    wait_until(lambda: "FAULT" in world.station.snapshot["agvs"][0]["not_free_reasons"], TIMEOUT, what="NOT_READY")


def _accepted_but_not_yet_seen(world):
    """The AGV took the order, and no state saying so has reached the station. The call is still QUEUED."""
    world.agv.pause_publishing()
    world.press("MRU3", "C")
    wait_until(lambda: world.agv.order_id, TIMEOUT, what="acceptance")
    call = world.station.calls.open_for("MRU3")
    assert call.state == c.QUEUED and not call.shown
    return call


def test_late_cancel_trip_continues(world):
    call = _accepted_but_not_yet_seen(world)
    world.agv.arrive()  # already moved, so the warning is over
    assert world.station.command("cancel", call.seq) == (200, {"ok": True, "result": "cancelling"})
    world.agv.pause_publishing(False)
    wait_until(lambda: world.agv.received_instant_actions(), TIMEOUT, what="the cancelOrder")
    world.wait_state("MRU3", "AT_PICKUP")
    assert not call.cancelling and world.station.calls.open_for("MRU3") is call
    wait_until(lambda: "terlambat untuk dibatalkan" in world.station.snapshot["machines"]["MRU3"]["note"], TIMEOUT, what="the note")


def test_cancel_during_the_warning_deletes_the_call(world):
    call = _accepted_but_not_yet_seen(world)
    assert world.station.command("cancel", call.seq) == (200, {"ok": True, "result": "cancelling"})
    world.agv.pause_publishing(False)
    wait_until(lambda: world.agv.received_instant_actions(), TIMEOUT, what="the cancelOrder")
    assert world.wait_closed("MRU3").state == c.CANCELLED
    assert world.station.snapshot["banners"] == []
    assert world.agv.nodes == [] and not world.agv.driving


def _waiting_at_pickup(world):
    world.press("MRU3", "C")
    wait_until(lambda: world.agv.order_id, TIMEOUT, what="acceptance")
    world.agv.warning_done()
    world.agv.arrive()
    world.wait_state("MRU3", "AT_PICKUP")
    return world.station.calls.open_for("MRU3")


def test_the_station_ends_a_trip_at_a_stop(world):
    call = _waiting_at_pickup(world)
    assert world.station.command("end_trip", ("agv1", call.order_id))[0] == 200
    assert world.wait_closed("MRU3").state == c.ABORTED
    assert world.agv.nodes == [] and not world.agv.driving and not world.agv.at_home


def test_agv_software_without_end_trip_refuses_and_the_trip_goes_on(world):
    world.agv.knows_end_trip = False
    call = _waiting_at_pickup(world)
    assert world.station.command("end_trip", ("agv1", call.order_id))[0] == 200
    wait_until(lambda: world.station.snapshot["agvs"][0]["end_trip"]["last"]["result"] == "refused", TIMEOUT,
               what="the refusal")
    assert world.station.calls.open_for("MRU3") is call and call.state == c.AT_PICKUP and world.agv.nodes


def test_trolley_still_on_holds_next_call(world):
    world.agv.set_trolley("present")
    world.press("MRU3", "C")
    wait_until(lambda: world.station.calls.open_for("MRU3"), TIMEOUT, what="the call")
    wait_until(lambda: "TROLLEY_PRESENT" in world.station.snapshot["agvs"][0]["not_free_reasons"], TIMEOUT, what="NOT_READY")
    assert world.agv.received_orders() == []
    world.agv.set_trolley("none")
    wait_until(lambda: world.agv.received_orders(), TIMEOUT, what="the order")


def test_lidar_absent_every_order_held_back(world):
    world.agv.set_trolley(None)
    world.agv.set_rear_field(None)
    world.press("MRU3", "C")
    wait_until(lambda: "TROLLEY_UNKNOWN" in world.station.snapshot["agvs"][0]["not_free_reasons"], TIMEOUT, what="NOT_READY")
    assert world.station.snapshot["agvs"][0]["trolley"] == "unknown"
    wait_until(lambda: world.station.snapshot["queue"], TIMEOUT, what="the queue row")
    assert world.agv.received_orders() == []


def test_refused_route_stops_the_queue_and_banner_names_the_call(world):
    world.agv.refuse_next("NO_ROUTE_TO_TARGET", "ROUTE")
    world.press("MRU3", "C")
    wait_until(lambda: world.station.snapshot["banners"], TIMEOUT, what="the banner")
    assert "MRU3 ditolak AGV" in world.station.snapshot["banners"][0]["text"]
    world.press("MRU1", "A")
    wait_until(lambda: world.station.calls.open_for("MRU1"), TIMEOUT, what="the second call")
    count = len(world.agv.received_orders())
    wait_until(lambda: world.station.snapshot["agvs"][0]["state_age_s"] is not None, TIMEOUT, what="state")
    time.sleep(2.5)
    assert len(world.agv.received_orders()) == count and not world.agv.order_id
    banner = world.station.snapshot["banners"][0]
    assert world.station.command("ack", banner["id"])[0] == 200
    wait_until(lambda: world.agv.order_id.startswith("MRU3"), TIMEOUT, what="the retry")


def test_wifi_drop_mid_trip_catches_up_to_closed(world):
    world.press("MRU3", "C")
    wait_until(lambda: world.agv.order_id, TIMEOUT, what="acceptance")
    world.wait_state("MRU3", "TO_PICKUP")
    world.agv.pause_publishing()
    wait_until(lambda: world.station.snapshot["agvs"][0]["link"] == "stale", TIMEOUT, what="stale")
    assert world.call_state("MRU3") == "TO_PICKUP"
    world.agv.run_trip()
    world.agv.pause_publishing(False)
    world.agv.publish_state()
    assert world.wait_closed("MRU3").state == c.CLOSED


def test_broker_restart_mid_trip(world):
    world.press("MRU3", "C")
    wait_until(lambda: world.agv.order_id, TIMEOUT, what="acceptance")
    world.wait_state("MRU3", "TO_PICKUP")
    world.broker.stop()
    wait_until(lambda: world.station.snapshot["agvs"][0]["link"] == "broker_down", TIMEOUT, what="broker_down")
    assert world.call_state("MRU3") == "TO_PICKUP"
    world.broker.start()
    wait_until(lambda: world.station.snapshot["agvs"][0]["link"] == "fresh", 15, what="the link to return")
    world.agv.arrive()
    world.wait_state("MRU3", "AT_PICKUP")


def test_agv_restart_mid_trip_aborts_queue_waits(world):
    world.press("MRU3", "C")
    wait_until(lambda: world.agv.order_id, TIMEOUT, what="acceptance")
    world.wait_state("MRU3", "TO_PICKUP")
    world.press("MRU1", "A")
    wait_until(lambda: world.station.calls.open_for("MRU1"), TIMEOUT, what="the second call")
    world.agv.restart()
    assert world.wait_closed("MRU3").state == c.ABORTED
    wait_until(lambda: "NOT_AT_HOME" in world.station.snapshot["agvs"][0]["not_free_reasons"], TIMEOUT, what="NOT_READY")
    assert world.call_state("MRU1") == c.QUEUED
    assert not world.agv.order_id
    world.agv.set_at_home(True)
    wait_until(lambda: world.agv.order_id.startswith("MRU1"), TIMEOUT, what="the waiting call to go")


def test_station_restart_mid_trip_with_everything_real(world):
    world.press("MRU3", "C")
    wait_until(lambda: world.agv.order_id, TIMEOUT, what="acceptance")
    world.wait_state("MRU3", "TO_PICKUP")
    world.agv.arrive()
    world.wait_state("MRU3", "AT_PICKUP")
    world.stop_station()
    world.start_station()
    world.wait_state("MRU3", "AT_PICKUP")
    call = world.station.calls.open_for("MRU3")
    assert call.type == "C" and not call.adopted
    wait_until(lambda: world.station.snapshot["agvs"][0]["confirmed"], TIMEOUT, what="the first state")
    world.agv.set_trolley("present")
    assert world.agv.press_start()
    world.agv.warning_done()
    world.wait_state("MRU3", "TO_MACHINE")
