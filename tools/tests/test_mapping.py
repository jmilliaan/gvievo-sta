"""S4: contract 6.1, fed from the contract's own examples."""
import copy

import pytest

from contract_examples import examples
from replay_state_log import replay
from station.mapping import ROWS, map_state

O = "MRU3-20261105T081530"
ALL = examples()


def find(prefix):
    for title, doc in ALL.items():
        if title.startswith(prefix):
            return copy.deepcopy(doc)
    raise KeyError(prefix)


EXPECTED = [
    ("QUEUED, AGV free", False, 1, "QUEUED", "blink"),
    ("QUEUED, AGV not free", False, 1, "QUEUED", "blink"),
    ("QUEUED, order refused", False, 1, "QUEUED", "blink"),
    ("TO_PICKUP", True, 12, "TO_PICKUP", "blink"),
    ("AT_PICKUP (", None, None, None, None),
    ("AT_PICKUP, START refused", True, 11, "AT_PICKUP", "solid"),
    ("TO_MACHINE", True, 10, "TO_MACHINE", "solid"),
    ("AT_RELEASE", True, 9, "AT_RELEASE", "off"),
    ("TURNING", True, 8, "TURNING", "off"),
    ("AT_ATTACH", True, 7, "AT_ATTACH", "off"),
    ("RETURNING", True, 6, "RETURNING", "off"),
    ("Closed", True, 3, "CLOSED", "off"),
    ("Aborted", True, 5, "ABORTED", "off"),
    ("Requeued", True, 4, "QUEUED", "blink"),
    ("Cancelled", True, 5, "ABORTED", "off"),  # the function knows nothing of cancelling: section 6.4 reads it first
]


@pytest.mark.parametrize("title,shown,number,state,led", [e for e in EXPECTED if e[2]], ids=[e[0] for e in EXPECTED if e[2]])
def test_mapping_every_contract_example(title, shown, number, state, led):
    row = map_state(O, shown, find(title))
    assert (row.number, row.call_state, row.led) == (number, state, led)


def test_plain_at_pickup_example():
    assert map_state(O, True, ALL["AT_PICKUP"]).number == 11


def test_every_state_example_is_covered():
    titles = {t for t, doc in ALL.items() if "nodeStates" in doc}
    covered = {t for t in titles if t == "AT_PICKUP" or any(t.startswith(e[0]) for e in EXPECTED if e[2])}
    assert titles == covered


def _base(order_id=O, nodes=True, seq=2, statuses=None, errors=None):
    statuses = statuses or {}
    return {
        "orderId": order_id,
        "nodeStates": [{"nodeId": "x"}] if nodes else [],
        "edgeStates": [],
        "lastNodeSequenceId": seq,
        "actionStates": [{"actionId": f"{O}:{k}", "actionStatus": v} for k, v in statuses.items()],
        "errors": errors or [],
    }


def _cancelled_error(order_id):
    return [{"errorType": "DEPARTURE_CANCELLED",
             "errorReferences": [{"referenceKey": "orderId", "referenceValue": order_id}]}]


ROW_CASES = {
    1: (False, _base(order_id="")),
    2: (True, _base(order_id="")),
    3: (True, _base(nodes=False, seq=8)),
    4: (True, _base(nodes=False, seq=0, errors=_cancelled_error(O))),
    5: (True, _base(nodes=False, seq=4)),
    6: (True, _base(statuses={"ATT": "FINISHED", "MW": "FINISHED", "ME": "FINISHED"})),
    7: (True, _base(statuses={"ATT": "FINISHED", "MW": "FINISHED", "ME": "RUNNING"})),
    8: (True, _base(statuses={"ATT": "FINISHED", "MW": "FINISHED", "ME": "WAITING"})),
    9: (True, _base(statuses={"ATT": "FINISHED", "MW": "RUNNING", "ME": "WAITING"})),
    10: (True, _base(statuses={"ATT": "FINISHED", "MW": "WAITING", "ME": "WAITING"})),
    11: (True, _base(statuses={"ATT": "RUNNING", "MW": "WAITING", "ME": "WAITING"})),
    12: (True, _base(statuses={"ATT": "WAITING", "MW": "WAITING", "ME": "WAITING"})),
}


@pytest.mark.parametrize("number", sorted(ROW_CASES))
def test_each_row_alone(number):
    shown, state = ROW_CASES[number]
    assert map_state(O, shown, state).number == number


def test_startup_does_not_run_the_table(tmp_path):
    from station_rig import Rig
    from station_helpers import connect, state_message, trip_doc

    rig = Rig(tmp_path, mqtt=True, send_orders=True)
    call = rig.station.calls.adopt("MRU3", O, "TO_MACHINE", "agv1", "")
    startup = trip_doc("TO_MACHINE", O)
    startup.update(operatingMode="STARTUP", orderId="", nodeStates=[], edgeStates=[])
    rig.feed(connect(rig), state_message(rig, startup))
    assert call.state == "TO_MACHINE" and rig.station.calls.open_for("MRU3") is call
    rig.close()


def test_row3_with_not_ready_still_closes():
    closed = find("Closed")
    assert any(e["errorType"] == "NOT_READY" for e in closed["errors"])
    assert map_state(O, True, closed).number == 3


def test_row4_needs_this_order_id():
    other = _base(nodes=False, seq=0, errors=_cancelled_error("MRU3-20261105T070000"))
    assert map_state(O, True, other).number == 5


@pytest.mark.parametrize("with_fault", [False, True])
def test_abort_with_and_without_agv_fault(with_fault):
    state = find("Aborted")
    state["errors"] = [e for e in state["errors"] if e["errorType"] != "AGV_FAULT"]
    if with_fault:
        state["errors"].append({"errorType": "AGV_FAULT", "errorLevel": "CRITICAL", "errorReferences": []})
    assert map_state(O, True, state).number == 5


def test_led_column_is_as_decided():
    assert {n: ROWS[n].led for n in ROWS} == {
        1: "blink", 2: "off", 3: "off", 4: "blink", 5: "off", 6: "off", 7: "off", 8: "off", 9: "off",
        10: "solid", 11: "solid", 12: "blink", 13: "off", 14: "off", 15: "off"}  # 14, 15: BTU, owner B4


def test_refused_start_does_not_change_state():
    plain = map_state(O, True, ALL["AT_PICKUP"])
    refused = map_state(O, True, find("AT_PICKUP, START refused"))
    assert plain == refused


def test_hold_does_not_change_state():
    state = find("TO_MACHINE")
    before = map_state(O, True, state)
    state["errors"].append({"errorType": "AGV_HOLD", "errorLevel": "WARNING", "errorReferences": []})
    state["safetyState"]["fieldViolation"] = True
    assert map_state(O, True, state) == before


def test_lost_messages_catch_up():
    # The AGV went from TO_PICKUP all the way home while every message in between was lost.
    assert map_state(O, True, find("TO_PICKUP")).number == 12
    assert map_state(O, True, find("Closed")).number == 3


def test_state_log_replays_through_mapping(tmp_path):
    import json

    path = tmp_path / "state.jsonl"
    stages = ["TO_PICKUP", "AT_RELEASE", "Closed"]
    path.write_text("\n".join(json.dumps(find(s)) for s in stages), encoding="utf-8")
    assert [row for _, row, _ in replay(path, O)] == [12, 9, 3]
