"""Two AGVs, each serving its own machines (plan section 18, owner 2026-11-14). A made-up split of the MRUs stands in
for the real one (agv2: BTU1-8 and STU1-10): MRU1-2 to agv1, MRU3-4 to agv2. Both AGVs here run contract v1.6 (their
states carry zoneRequests), so only Z1 couples them; the traffic rules themselves are in test_traffic.py."""
import json

import pytest

from station import calls as c
from station_helpers import connect, connection_message, idle_doc, state_message, trip_doc
from station_rig import Rig, press_event

WAIT = 60


def split(doc):
    agv1 = doc["calling"]["agvs"][0]
    agv1["machines"] = ["MRU1", "MRU2"]
    doc["calling"]["agvs"].append(dict(agv1, serial="agv2", home_node="HOME-N2", machines=["MRU3", "MRU4"]))


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path, mqtt=True, send_orders=True, edit=split)
    yield instance
    instance.close()


def state_of(serial, doc):
    return dict(doc, serialNumber=serial, zoneRequests=[])


def topic(serial):
    return f"vda5050/v3/gvi/{serial}/state"


def free(rig, *serials):
    """Connected, and each named AGV ONLINE with a fresh free state."""
    rig.feed(connect(rig))
    for serial in serials:
        rig.feed(connection_message("ONLINE", serial=serial),
                 state_message(rig, state_of(serial, idle_doc()), topic(serial)))


def press(rig, machine, kind="A", rise=1):
    rig.feed(press_event(machine, kind, rise=rise))
    return rig.station.calls.open_for(machine)


def sent(rig, serial):
    return [p for s, t, p in rig.link.published if s == serial and t == "order"]


def test_a_call_goes_only_to_the_agv_that_serves_its_machine(rig):
    free(rig, "agv1")  # agv2 is not online
    call = press(rig, "MRU3")
    assert sent(rig, "agv1") == [] and sent(rig, "agv2") == []
    assert call.agv is None and call.order_id is None
    free(rig, "agv2")
    rig.step()
    assert call.agv == "agv2" and len(sent(rig, "agv2")) == 1 and sent(rig, "agv1") == []
    order = sent(rig, "agv2")[0]
    assert order["serialNumber"] == "agv2" and order["orderId"] == call.order_id
    assert order["nodes"][0]["nodeId"] == "HOME-N2"  # agv2's own home bay


def test_one_agvs_waiting_call_never_holds_up_the_other(rig):
    free(rig, "agv1")
    first = press(rig, "MRU4")  # older, but agv2 is out of contact
    second = press(rig, "MRU1", rise=2)
    assert second.agv == "agv1" and len(sent(rig, "agv1")) == 1
    assert first.agv is None and first.state == c.QUEUED


def test_a_stopped_call_holds_only_its_own_agvs_queue(rig):
    free(rig, "agv1", "agv2")
    stopped = press(rig, "MRU3")
    stopped.send_stop = "refused"
    stopped.agv, stopped.order_id = None, None
    later = press(rig, "MRU4", rise=2)
    other = press(rig, "MRU1", rise=3)
    assert later.order_id is None  # behind the stopped call in agv2's queue (Q15)
    assert other.agv == "agv1" and other.order_id


def test_a_pair_never_mixes_two_agvs_machines(rig):
    rig.cc.pair_wait_s = WAIT
    free(rig, "agv1", "agv2")
    a = press(rig, "MRU1")
    b = press(rig, "MRU3", rise=2)
    assert a.order_id is None and b.order_id is None  # each waits for a second call of its own AGV
    pair = press(rig, "MRU2", rise=3)
    assert a.order_id == pair.order_id and a.order_id.startswith("MRU1+MRU2-")
    assert b.order_id is None
    # agv1 takes the pair and leaves ATT: Z1 clears 4 s later (contract v1.6 section 12)
    rig.feed(state_message(rig, state_of("agv1", trip_doc("TO_MACHINE", a.order_id)), topic("agv1")))
    rig.clock.advance(WAIT)
    rig.feed(state_message(rig, state_of("agv2", idle_doc()), topic("agv2")))  # a fresh state after the wait
    assert b.agv == "agv2" and b.order_id.startswith("MRU3-")


def test_the_pair_wait_on_the_screen_is_per_agv(rig):
    rig.cc.pair_wait_s = WAIT
    free(rig, "agv1", "agv2")
    press(rig, "MRU1")
    press(rig, "MRU3", rise=2)
    queue = rig.snapshot()["queue"]
    assert [row["owner"] for row in queue] == ["agv1", "agv2"]
    assert all(row["pair_wait_until"] for row in queue)  # each is alone in its own AGV's group


def test_each_agv_row_shows_its_own_current_call(rig):
    free(rig, "agv1", "agv2")
    call = press(rig, "MRU3")
    rig.feed(state_message(rig, state_of("agv2", trip_doc("TO_PICKUP", call.order_id, machine_n=3)), topic("agv2")))
    assert call.state != c.QUEUED
    rows = {row["serial"]: row for row in rig.snapshot()["agvs"]}
    assert rows["agv2"]["current"]["machine"] == "MRU3" and [x["machine"] for x in rows["agv2"]["trip"]] == ["MRU3"]
    assert rows["agv1"]["current"] is None and rows["agv1"]["trip"] == []


def test_a_state_from_one_agv_leaves_the_others_calls_alone(rig):
    free(rig, "agv1", "agv2")
    one = press(rig, "MRU1")
    rig.feed(state_message(rig, state_of("agv2", trip_doc("TO_PICKUP", one.order_id, machine_n=1)), topic("agv2")))
    assert one.agv == "agv1" and one.state == c.QUEUED and not one.shown


def test_one_agv_config_is_unchanged(tmp_path):
    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    try:
        assert set(rig.station.serves) == {"agv1"}
        free(rig, "agv1")
        call = press(rig, "MRU3")
        assert call.agv == "agv1" and len(sent(rig, "agv1")) == 1
        assert [row["owner"] for row in rig.snapshot()["queue"]] == ["agv1"]  # sent, not shown yet
        assert rig.snapshot()["agvs"][0]["current"] is None
    finally:
        rig.close()


def test_the_log_names_the_agv_an_order_went_to(rig):
    free(rig, "agv1", "agv2")
    press(rig, "MRU4")
    events = [e for e in rig.log_events() if e["event"] == "order_first_send"]
    assert [e["agv"] for e in events] == ["agv2"]
    assert json.dumps(events)  # plain JSON
