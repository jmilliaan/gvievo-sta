"""Contract 6.1 as a pure function, first match wins. The only place that holds the LED column.

The function does not know about `cancelling` or `adopted`: core.py reads the cancel result first and
decides what row 4 means for an adopted call. The table is not run on a STARTUP state.

A pair order (MRUa+MRUb-...) is read per machine: each call looks at its own release and take actions. The
closer machine is AWAY between its release and its take, while the AGV serves the other one.

A BTU order (contract v1.3) has one swap stop per machine and no U-turn. Each call reads its own swap action: rows 14
and 15. A BTU call never reaches the MRU rows 6 to 9 and 13.

Contract v1.6: a ROW3 order (BTU1-8, STU1-6) is read as a one-stop BTU order, at its R3-k stop. An STU7-10 order is read
as a one-MRU order: the same :MW and :ME ids.
"""
from dataclasses import dataclass

from . import orders
from .calls import (ABORTED, AT_ATTACH, AT_PICKUP, AT_RELEASE, AT_SWAP, AWAY, CANCELLED, CLOSED, QUEUED,
                    RETURNING, TO_MACHINE, TO_PICKUP, TURNING)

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
    11: Row(11, AT_PICKUP, SOLID, "Stopped at ATT, waiting for trolley and START"),  # owner, 2026-11-06, in the contract since v1.2
    12: Row(12, TO_PICKUP, BLINK, "Accepted, warning horn or driving to ATT"),
    13: Row(13, AWAY, OFF, "Pair: released at this machine, AGV serving the other one"),
    14: Row(14, RETURNING, OFF, "BTU: swap START passed here, AGV moving on"),
    15: Row(15, AT_SWAP, OFF, "BTU: stopped at R2-k, waiting for the swap and START"),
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


def map_state(order_id, shown, state, machine=None):
    """The Row for call order `order_id` and one state message. `shown` is as the caller has saved it.
    `machine` is the call's own machine, which a pair order needs."""
    if state["orderId"] != order_id:
        return ROWS[2] if shown else ROWS[1]
    pair = orders.machines_of(order_id)
    if not state["nodeStates"]:
        if state["lastNodeSequenceId"] == (orders.final_seq(pair) if pair else orders.FINAL_SEQ[1]):
            return ROWS[3]
        for error in state["errors"]:
            if error.get("errorType") == "DEPARTURE_CANCELLED" and order_id in refs(error, "orderId"):
                return ROWS[4]
        return ROWS[5]
    att = _action_status(state, f"{order_id}:ATT")
    if pair and orders.group_of(pair[0]) in orders.SWAP_GROUPS:  # BTU (v1.3) and ROW3 (v1.6): one swap per machine
        swap = _action_status(state, orders.swap_action_id(order_id, machine if machine in pair else pair[0]))
        if swap == "FINISHED":
            return ROWS[14]
        if swap == "RUNNING":
            return ROWS[15]
        return ROWS[10] if att == "FINISHED" else ROWS[11] if att == "RUNNING" else ROWS[12]
    paired = len(pair) == 2 and machine in pair
    release, take = orders.action_ids(order_id, machine, paired) if paired else (f"{order_id}:MW", f"{order_id}:ME")
    mw = _action_status(state, release)
    me = _action_status(state, take)
    if me == "FINISHED":
        return ROWS[6]
    if me == "RUNNING":
        return ROWS[7]
    if mw == "FINISHED":
        return ROWS[13] if paired and machine == pair[0] else ROWS[8]
    if mw == "RUNNING":
        return ROWS[9]
    if att == "FINISHED":
        return ROWS[10]
    if att == "RUNNING":
        return ROWS[11]
    return ROWS[12]
