"""Contract 6.1 as a pure function, first match wins. The only place that holds the LED column.

The function does not know about `cancelling` or `adopted`: core.py reads the cancel result first and
decides what row 4 means for an adopted call. The table is not run on a STARTUP state.
"""
from dataclasses import dataclass

from .calls import (ABORTED, AT_ATTACH, AT_PICKUP, AT_RELEASE, CANCELLED, CLOSED, QUEUED, RETURNING, TO_MACHINE,
                    TO_PICKUP, TURNING)

OFF, BLINK, SOLID = "off", "blink", "solid"


@dataclass(frozen=True)
class Row:
    number: int
    call_state: str
    led: str
    what: str


ROWS = {
    1: Row(1, QUEUED, BLINK, "No order sent, or not yet accepted"),
    2: Row(2, ABORTED, OFF, "AGV restarted and lost the order"),
    3: Row(3, CLOSED, OFF, "AGV reached home"),
    4: Row(4, QUEUED, BLINK, "Warning at home was cancelled, AGV never moved"),
    5: Row(5, ABORTED, OFF, "Trip ended early"),
    6: Row(6, RETURNING, OFF, "Third START passed, AGV moving"),
    7: Row(7, AT_ATTACH, OFF, "Stopped at ME-n, waiting for full trolley and START"),
    8: Row(8, TURNING, OFF, "Second START passed, moving through the U-turn"),
    9: Row(9, AT_RELEASE, OFF, "Stopped at MW-n, waiting for trolley removal and START"),
    10: Row(10, TO_MACHINE, SOLID, "First START passed, AGV left pickup"),
    11: Row(11, AT_PICKUP, SOLID, "Stopped at ATT, waiting for trolley and START"),  # owner, 2026-11-06: differs from the contract
    12: Row(12, TO_PICKUP, BLINK, "Accepted, warning horn or driving to ATT"),
}

LED_BY_STATE = {row.call_state: row.led for row in ROWS.values()}
LED_BY_STATE[QUEUED] = BLINK
LED_BY_STATE[CANCELLED] = OFF


def refs(error, key):
    """Every value of one reference key in an error."""
    return [r.get("referenceValue") for r in error.get("errorReferences") or [] if r.get("referenceKey") == key]


def _action_status(state, action_id):
    for action in state.get("actionStates") or []:
        if action.get("actionId") == action_id:
            return action.get("actionStatus")
    return None


def map_state(order_id, shown, state):
    """The Row for call order `order_id` and one state message. `shown` is as the caller has saved it."""
    if state["orderId"] != order_id:
        return ROWS[2] if shown else ROWS[1]
    if not state["nodeStates"]:
        if state["lastNodeSequenceId"] == 8:
            return ROWS[3]
        for error in state["errors"]:
            if error.get("errorType") == "DEPARTURE_CANCELLED" and order_id in refs(error, "orderId"):
                return ROWS[4]
        return ROWS[5]
    att = _action_status(state, f"{order_id}:ATT")
    mw = _action_status(state, f"{order_id}:MW")
    me = _action_status(state, f"{order_id}:ME")
    if me == "FINISHED":
        return ROWS[6]
    if me == "RUNNING":
        return ROWS[7]
    if mw == "FINISHED":
        return ROWS[8]
    if mw == "RUNNING":
        return ROWS[9]
    if att == "FINISHED":
        return ROWS[10]
    if att == "RUNNING":
        return ROWS[11]
    return ROWS[12]
