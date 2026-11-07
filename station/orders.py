"""Builds the contract's order and cancelOrder messages. Pure. The trolley type is never an input."""
from datetime import timedelta

from . import contract

# The machines an order can name. A BTU has no release and take: it is not in contract v1.1, and the AGV refuses it.
MACHINES = {
    "MRU1": ("MW-1", "ME-1"),
    "MRU2": ("MW-2", "ME-2"),
    "MRU3": ("MW-3", "ME-3"),
    "MRU4": ("MW-4", "ME-4"),
}


def utc_stamp(now_utc):
    """YYYY-MM-DDTHH:mm:ss.fffZ. isoformat does not give this form by itself."""
    return now_utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now_utc.microsecond // 1000:03d}Z"


def new_order_id(machine, now_local, recent):
    """MRUn-YYYYMMDDTHHMMSS. A repeat, or a clock stepped back onto a used id, moves on by a second."""
    when = now_local
    while True:
        order_id = f"{machine}-{when.strftime('%Y%m%dT%H%M%S')}"
        if order_id not in recent:
            return order_id
        when += timedelta(seconds=1)


def _wait(action_id):
    return {
        "actionId": action_id,
        "actionType": "waitForTrigger",
        "blockingType": "HARD",
        "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}],
    }


def _node(node_id, sequence, actions=None):
    return {"nodeId": node_id, "sequenceId": sequence, "released": True, "actions": actions or []}


def _edge(start, end, sequence):
    return {"edgeId": f"{start}:{end}", "sequenceId": sequence, "released": True, "actions": []}


def build_order(machine, order_id, agv, header_id, seen_state_header_id, now_utc):
    """`nodes` and `edges` depend only on the machine, id and AGV, so every resend is identical in them."""
    release, take = MACHINES[machine]
    home, attach = agv["home_node"], agv["attach_node"]
    return {
        "headerId": header_id,
        "timestamp": utc_stamp(now_utc),
        "version": contract.VERSION,
        "manufacturer": agv["manufacturer"],
        "serialNumber": agv["serial"],
        "orderId": order_id,
        "orderUpdateId": 0,
        "seenStateHeaderId": seen_state_header_id,
        "nodes": [
            _node(home, 0),
            _node(attach, 2, [_wait(f"{order_id}:ATT")]),
            _node(release, 4, [_wait(f"{order_id}:MW")]),
            _node(take, 6, [_wait(f"{order_id}:ME")]),
            _node(home, 8),
        ],
        "edges": [
            _edge(home, attach, 1),
            _edge(attach, release, 3),
            _edge(release, take, 5),
            _edge(take, home, 7),
        ],
    }


def cancel_action_id(order_id):
    return f"cancel-{order_id}"


def build_cancel(order_id, agv, header_id, now_utc):
    return {
        "headerId": header_id,
        "timestamp": utc_stamp(now_utc),
        "version": contract.VERSION,
        "manufacturer": agv["manufacturer"],
        "serialNumber": agv["serial"],
        "actions": [{
            "actionId": cancel_action_id(order_id),
            "actionType": "cancelOrder",
            "blockingType": "NONE",
            "actionParameters": [{"key": "orderId", "value": order_id}],
        }],
    }
