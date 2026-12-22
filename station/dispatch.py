"""The AGV view, message checks, the AGV-free check and refusal reading. Pure: `now` is always passed in.

The station never judges a motion precondition. There are deliberately no checks here beyond the contract's
list: it reads no `loads`, `safetyState` or `powerSupply` to decide.
"""
from dataclasses import dataclass

from . import contract
from .calls import QUEUED
from .mapping import refs

REQUIRED_STATE = (
    "headerId", "timestamp", "version", "manufacturer", "serialNumber", "orderId", "orderUpdateId", "lastNodeId",
    "lastNodeSequenceId", "nodeStates", "edgeStates", "driving", "actionStates", "instantActionStates",
    "powerSupply", "operatingMode", "errors", "safetyState",
)
REQUIRED_CONNECTION = ("headerId", "timestamp", "version", "manufacturer", "serialNumber", "connectionState")
_LISTS = ("nodeStates", "edgeStates", "actionStates", "instantActionStates", "errors")


@dataclass
class AgvView:
    serial: str
    connection: str | None = None
    last_state: dict | None = None
    last_state_t: float | None = None
    last_header_id: int | None = None
    confirmed: bool = False
    state_since_link: bool = True  # False from a link change until the next state: seenStateHeaderId must be current


def _header_problem(doc, required, manufacturer, serial):
    if not isinstance(doc, dict):
        return "not a JSON object"
    for key in required:
        if key not in doc:
            return f"missing {key}"
    if doc["manufacturer"] != manufacturer or doc["serialNumber"] != serial:
        return "manufacturer or serial does not match the topic"
    if not isinstance(doc["version"], str) or not doc["version"].startswith("3."):
        return "version is not 3.x"
    if not isinstance(doc["headerId"], int) or isinstance(doc["headerId"], bool):
        return "headerId is not a number"
    return None


def _text(value):
    return value is None or isinstance(value, str)


def state_problem(doc, manufacturer, serial):
    """Why a state message must be dropped, or None. A dropped message does not refresh freshness."""
    problem = _header_problem(doc, REQUIRED_STATE, manufacturer, serial)
    if problem:
        return problem
    for key in _LISTS:
        if not isinstance(doc[key], list) or any(not isinstance(item, dict) for item in doc[key]):
            return f"{key} is not a list of objects"
    for error in doc["errors"]:
        references = error.get("errorReferences", [])
        if not isinstance(references, list) or any(not isinstance(item, dict) for item in references):
            return "errorReferences is not a list of objects"
        if not _text(error.get("errorType")) or not all(_text(item.get("referenceKey")) for item in references):
            return "errorType or referenceKey is not text"
    for action in doc["actionStates"] + doc["instantActionStates"]:
        if not _text(action.get("actionId")) or not _text(action.get("actionStatus")):
            return "actionId or actionStatus is not text"
    # Hardening plan H2. Skipping only the bad entry would be unsafe: an AGV releases CLUSTER by no longer listing its
    # entry, so an entry that cannot be read must not look like a release. Dropping the message keeps the zone held.
    zones = doc.get("zoneRequests", [])  # absent before contract v1.6
    if not isinstance(zones, list) or not all(isinstance(z, dict) and isinstance(z.get("requestId"), str) for z in zones):
        return "zoneRequests is not a list of objects with a requestId"
    if not isinstance(doc["orderId"], str) or not isinstance(doc["operatingMode"], str):
        return "orderId or operatingMode is not text"
    if not isinstance(doc["lastNodeSequenceId"], int):
        return "lastNodeSequenceId is not a number"
    return None


def connection_problem(doc, manufacturer, serial):
    problem = _header_problem(doc, REQUIRED_CONNECTION, manufacturer, serial)
    if not problem and not isinstance(doc["connectionState"], str):
        return "connectionState is not text"
    return problem


def agv_free(view, calls, now):
    """Every reason this AGV is not free, word for word for the screen. Empty means free."""
    reasons = []
    if view.connection != "ONLINE":
        reasons.append("CONNECTION_NOT_ONLINE")
    if (view.last_state is None or view.last_state_t is None or not view.state_since_link
            or now - view.last_state_t > contract.FRESH_S):
        reasons.append("STATE_STALE")
    state = view.last_state
    if state is not None:
        if state["operatingMode"] != "AUTOMATIC":
            reasons.append("NOT_AUTOMATIC")
        if state["nodeStates"] or state["edgeStates"]:
            reasons.append("ORDER_ACTIVE")
        for error in state["errors"]:
            if error.get("errorType") == "NOT_READY":
                reasons.append("NOT_READY")
                reasons.extend(refs(error, "reason"))
    mine = [call for call in calls if call.agv == view.serial]
    if any(call.state != QUEUED for call in mine):
        reasons.append("CALL_ACTIVE")
    if any(call.cancelling and call.order_id for call in mine):
        reasons.append("CANCEL_PENDING")
    return reasons


def choose_agv(call, agvs, owner):
    """The AGV entry for this call: the one it is already given to, else the one that serves its machine (owner,
    2026-11-14: agv1 MRU1-4 and BTU9-24, agv2 BTU1-8 and STU1-10). None when no configured AGV serves it."""
    serial = call.agv or owner.get(call.machine)
    return next((agv for agv in agvs if agv["serial"] == serial), None)


def find_refusal(state, order_id):
    """(errorType, reason, retryable) for a refusal of exactly this order id, or None."""
    for error in state["errors"]:
        kind = error.get("errorType")
        retryable = kind in contract.RETRYABLE_REFUSALS
        if (retryable or kind in contract.STOPPING_REFUSALS) and order_id in refs(error, "orderId"):
            reason = refs(error, "reason")
            return kind, reason[0] if reason else "", retryable
    return None


def end_trip_result(state, action_id):
    """The AGV's answer to one end-trip request: 'finished', 'moving', 'no_order', 'refused', or None so far."""
    status = next((a.get("actionStatus") for a in state["instantActionStates"] if a.get("actionId") == action_id), None)
    if status == "FINISHED":
        return "finished"
    if status != "FAILED":
        return None
    for error in state["errors"]:
        if action_id in refs(error, "actionId"):
            if error.get("errorType") == "NO_ORDER_TO_CANCEL":
                return "no_order"
            if "MOVING" in refs(error, "reason"):
                return "moving"
    return "refused"


def cancel_result(state, order_id):
    """The final result of cancel-<orderId> in one state: 'finished', 'refused', 'no_order', or None."""
    action_id = f"cancel-{order_id}"
    for action in state["instantActionStates"]:
        if action.get("actionId") != action_id:
            continue
        status = action.get("actionStatus")
        if status == "FINISHED":
            return "finished"
        if status == "FAILED":
            for error in state["errors"]:
                if error.get("errorType") == "NO_ORDER_TO_CANCEL" and action_id in refs(error, "actionId"):
                    return "no_order"
            return "refused"
    return None
