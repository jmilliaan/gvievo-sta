"""Builds the contract's order and cancelOrder messages. Pure. The trolley type is never an input.

An order serves one machine, or two of one group (a pair), closer machine first: circuit order, the first met on the
lap. MRU: MW-1 first. BTU: R2-1 (BTU24) first (contract v1.3, owner 2026-11-12/13).
Contract v1.2 section 2: one MRU keeps the v1.1 shape and action ids exactly. Every other shape names its stop actions
by their node.
"""
import re
from datetime import timedelta

from . import contract

# The MRU machines an order can name: {machine: (release node, take node)}, in circuit order.
MACHINES = {
    "MRU1": ("MW-1", "ME-1"),
    "MRU2": ("MW-2", "ME-2"),
    "MRU3": ("MW-3", "ME-3"),
    "MRU4": ("MW-4", "ME-4"),
}
# The BTU machines an order can name: {machine: swap node}, in circuit order. R2-k is BTU(25-k). BTU9-16 share these
# stops and are never put in an order: the AGV reads the machine from the node, so it cannot refuse them.
SWAPS = {f"BTU{25 - k}": f"R2-{k}" for k in range(1, 9)}
GROUPS = {"MRU": tuple(MACHINES), "BTU": tuple(SWAPS)}
GROUP_OF = {machine: group for group, members in GROUPS.items() for machine in members}
CIRCUIT = list(MACHINES) + list(SWAPS)  # one list, so sorting within a group is circuit order
FINAL_SEQ = {1: 8, 2: 12}  # MRU: lastNodeSequenceId once home. Any shape: final_seq()
_NAME = r"(?:MRU[1-4]|BTU(?:1[7-9]|2[0-4]))"
_ORDER_ID_RE = re.compile(rf"^({_NAME}(?:\+{_NAME})?)-\d{{8}}T\d{{6}}$")


def group_of(machine):
    """'MRU', 'BTU', or None for a machine no order can name."""
    return GROUP_OF.get(machine)


def circuit_order(machines):
    """Closer machine first. Raises ValueError for a machine no order can name."""
    names = [machines] if isinstance(machines, str) else list(machines)
    return sorted(names, key=CIRCUIT.index)


def machines_of(order_id):
    """The machines in one of our order ids, closer first, or [] for any other id."""
    match = _ORDER_ID_RE.match(order_id or "")
    if not match:
        return []
    names = match.group(1).split("+")
    if len(set(names)) != len(names) or len({group_of(n) for n in names}) != 1:
        return []
    return circuit_order(names)


def final_seq(machines):
    """lastNodeSequenceId once home: 2 x (nodes - 1). MRU 8 or 12, BTU 6 or 8."""
    if group_of(machines[0]) == "BTU":
        return 2 * (len(machines) + 2)
    return FINAL_SEQ[len(machines)]


def swap_action_id(order_id, machine):
    return f"{order_id}:{SWAPS[machine]}"


def action_ids(order_id, machine, paired):
    """(release, take) action ids of one machine in an order."""
    if not paired:
        return f"{order_id}:MW", f"{order_id}:ME"
    release, take = MACHINES[machine]
    return f"{order_id}:{release}", f"{order_id}:{take}"


def utc_stamp(now_utc):
    """YYYY-MM-DDTHH:mm:ss.fffZ. isoformat does not give this form by itself."""
    return now_utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now_utc.microsecond // 1000:03d}Z"


def new_order_id(machines, now_local, recent):
    """MRUn-YYYYMMDDTHHMMSS or BTUn-..., or MRUa+MRUb-... / BTUa+BTUb-... for a pair, closer first. A repeat, or a clock stepped back onto a
    used id, moves on by a second."""
    prefix = "+".join(circuit_order(machines))
    when = now_local
    while True:
        order_id = f"{prefix}-{when.strftime('%Y%m%dT%H%M%S')}"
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


def _stops(machines, order_id, home, attach):
    """[(node id, action id or None)] in driving order."""
    if group_of(machines[0]) == "BTU":  # v1.3: ATT, each swap in circuit order, home. No U-turn
        swaps = [(SWAPS[m], swap_action_id(order_id, m)) for m in machines]
        return [(home, None), (attach, f"{order_id}:ATT"), *swaps, (home, None)]
    if len(machines) == 1:
        release, take = MACHINES[machines[0]]
        return [(home, None), (attach, f"{order_id}:ATT"), (release, f"{order_id}:MW"), (take, f"{order_id}:ME"),
                (home, None)]
    near, far = (MACHINES[m] for m in machines)
    middle = [near[0], far[0], far[1], near[1]]  # release both, then take back on the way home
    return [(home, None), (attach, f"{order_id}:ATT"), *[(n, f"{order_id}:{n}") for n in middle], (home, None)]


def build_order(machines, order_id, agv, header_id, seen_state_header_id, now_utc):
    """`nodes` and `edges` depend only on the machines, id and AGV, so every resend is identical in them.
    `machines` is one name or a list of up to two, of one group."""
    machines = circuit_order(machines)
    if not 1 <= len(machines) <= 2 or len(set(machines)) != len(machines):
        raise ValueError(f"an order serves one or two different machines, not {machines}")
    if len({group_of(m) for m in machines}) != 1:
        raise ValueError(f"an order never mixes MRU and BTU: {machines}")
    stops = _stops(machines, order_id, agv["home_node"], agv["attach_node"])
    return {
        "headerId": header_id,
        "timestamp": utc_stamp(now_utc),
        "version": contract.VERSION,
        "manufacturer": agv["manufacturer"],
        "serialNumber": agv["serial"],
        "orderId": order_id,
        "orderUpdateId": 0,
        "seenStateHeaderId": seen_state_header_id,
        "nodes": [_node(node, 2 * i, [_wait(action)] if action else None) for i, (node, action) in enumerate(stops)],
        "edges": [_edge(stops[i][0], stops[i + 1][0], 2 * i + 1) for i in range(len(stops) - 1)],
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
