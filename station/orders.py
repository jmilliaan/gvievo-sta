"""Builds the contract's order and cancelOrder messages. Pure. The trolley type is never an input.

An order serves one machine, or two of one group (a pair), closer machine first: circuit order, the first met on the
lap. MRU: MW-1 first. BTU: R2-0 (BTU16) first, then R2-1 (BTU24 and BTU15) (contract v1.3 to v1.5, owner
2026-11-12/13/14/17).
Contract v1.2 section 2: one MRU keeps the v1.1 shape and action ids exactly. Every other shape names its stop actions
by their node.
Contract v1.4: BTU9-16 face BTU17-24 and share their stops. Two machines facing each other are one stop with one
START. A swap stop's wait action names its machines when they are not just the stop's own machine, so every v1.3
order is unchanged.
Contract v1.5 (owner's drawing, 2026-11-17): the facing side shifted by one. R2-k is BTU(25-k) and BTU(16-k) for k 1 to
7, R2-8 is BTU17 alone, and BTU16 alone has its own stop R2-0, the first met on the lap. BTU17-24 orders are unchanged.
Contract v1.6 section 2a (AGV 2): ROW3 is BTU1-8 and STU1-6, one swap stop each, R3-1 to R3-14, in the v1.5
one-BTU-stop shape. STU7-10 are released at SW-n and taken at SE-n with the U-turn on the AGV, in the one-MRU shape with
the generic :MW and :ME ids. Pairs as AGV 1's (user, 2026-11-25; AGV 2's code already takes them, closer first): a ROW3
pair is the two-stop BTU shape, R3-a then R3-b in travel order, no stop naming machines; an STU pair is the MRU pair
shape, SW-near, SW-far, SE-far, SE-near, node-named ids, STU7 the first met.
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
# The BTU machines an order can name: {machine: swap node}, in circuit order (v1.5). R2-0 is BTU16 alone. R2-k is
# BTU(25-k) on the BTU17-24 side and BTU(16-k) facing it, for k 1 to 7. R2-8 is BTU17 alone. At one stop the
# BTU17-24 side comes first.
SWAPS = {"BTU16": "R2-0",
         **{name: f"R2-{k}" for k in range(1, 8) for name in (f"BTU{25 - k}", f"BTU{16 - k}")},
         "BTU17": "R2-8"}
# The machine a stop serves when its wait names none: the BTU17-24 machine, and BTU16 at R2-0.
OWN = {"R2-0": "BTU16", **{f"R2-{k}": f"BTU{25 - k}" for k in range(1, 9)}}
# AGV 2's row 3 (v1.6): {machine: swap node}, in travel order. Every stop serves one machine, so a wait never names one.
ROW3_STOPS = {"BTU8": "R3-1", "BTU7": "R3-2", "STU6": "R3-3", "BTU6": "R3-4", "STU5": "R3-5", "BTU5": "R3-6",
              "STU4": "R3-7", "BTU4": "R3-8", "STU3": "R3-9", "BTU3": "R3-10", "STU2": "R3-11", "BTU2": "R3-12",
              "STU1": "R3-13", "BTU1": "R3-14"}
# AGV 2's STU7-10 (v1.6): {machine: (release node, take node)}.
STU_STOPS = {f"STU{n}": (f"SW-{n}", f"SE-{n}") for n in range(7, 11)}
GROUPS = {"MRU": tuple(MACHINES), "BTU": tuple(SWAPS), "ROW3": tuple(ROW3_STOPS), "STU": tuple(STU_STOPS)}
GROUP_OF = {machine: group for group, members in GROUPS.items() for machine in members}
SWAP_GROUPS = ("BTU", "ROW3")  # a swap stop per machine, no U-turn
CIRCUIT = list(MACHINES) + list(SWAPS) + list(ROW3_STOPS) + list(STU_STOPS)  # sorting within a group is circuit order
FINAL_SEQ = {1: 8, 2: 12}  # MRU and STU: lastNodeSequenceId once home. Any shape: final_seq()
_NAME = r"(?:MRU[1-4]|BTU(?:[1-9]|1[0-9]|2[0-4])|STU(?:[1-9]|10))"
_ORDER_ID_RE = re.compile(rf"^({_NAME}(?:\+{_NAME})?)-\d{{8}}T\d{{6}}$")


def group_of(machine):
    """'MRU', 'BTU', 'ROW3', 'STU', or None for a machine no order can name."""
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


def swap_node(machine):
    """The swap stop of a BTU or a ROW3 machine."""
    return ROW3_STOPS[machine] if machine in ROW3_STOPS else SWAPS[machine]


def swap_stops(machines):
    """[(node, [machines])] in driving order. Two machines facing each other share one stop (v1.4, v1.5)."""
    stops = {}
    for machine in circuit_order(machines):
        stops.setdefault(swap_node(machine), []).append(machine)
    return list(stops.items())


def final_seq(machines):
    """lastNodeSequenceId once home: 2 x (nodes - 1). MRU and STU 8, an MRU pair 12. BTU and ROW3 6 for one stop,
    BTU 8 for two."""
    if group_of(machines[0]) in SWAP_GROUPS:
        return 2 * (len(swap_stops(machines)) + 2)
    return FINAL_SEQ[len(machines)]


def swap_action_id(order_id, machine):
    return f"{order_id}:{swap_node(machine)}"


def action_ids(order_id, machine, paired):
    """(release, take) action ids of one MRU or STU7-10 machine in an order."""
    if not paired:
        return f"{order_id}:MW", f"{order_id}:ME"
    release, take = STU_STOPS[machine] if machine in STU_STOPS else MACHINES[machine]
    return f"{order_id}:{release}", f"{order_id}:{take}"


def utc_stamp(now_utc):
    """YYYY-MM-DDTHH:mm:ss.fffZ. isoformat does not give this form by itself."""
    return now_utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now_utc.microsecond // 1000:03d}Z"


def new_order_id(machines, now_local, recent):
    """MRUn-YYYYMMDDTHHMMSS, BTUn-... or STUn-..., or MRUa+MRUb-... / BTUa+BTUb-... / STUa+STUb-... for a pair,
    closer first. A
    repeat, or a clock stepped back onto a used id, moves on by a second."""
    prefix = "+".join(circuit_order(machines))
    when = now_local
    while True:
        order_id = f"{prefix}-{when.strftime('%Y%m%dT%H%M%S')}"
        if order_id not in recent:
            return order_id
        when += timedelta(seconds=1)


def _wait(action_id, machines=None):
    parameters = [{"key": "triggerType", "value": ["LOCAL"]}]
    if machines:
        parameters.append({"key": "machines", "value": list(machines)})
    return {
        "actionId": action_id,
        "actionType": "waitForTrigger",
        "blockingType": "HARD",
        "actionParameters": parameters,
    }


def _node(node_id, sequence, actions=None):
    return {"nodeId": node_id, "sequenceId": sequence, "released": True, "actions": actions or []}


def _edge(start, end, sequence):
    return {"edgeId": f"{start}:{end}", "sequenceId": sequence, "released": True, "actions": []}


def _stops(machines, order_id, home, attach):
    """[(node id, action id or None, machines to name or None)] in driving order."""
    group = group_of(machines[0])
    if group == "ROW3":  # v1.6: ATT, each swap stop in travel order, home. No U-turn, a stop never names its machine
        swaps = [(node, f"{order_id}:{node}", None) for node, _ in swap_stops(machines)]
        return [(home, None, None), (attach, f"{order_id}:ATT", None), *swaps, (home, None, None)]
    if group == "STU":  # v1.6: the MRU shapes at SW-n and SE-n: one with the generic :MW and :ME, a pair node-named
        if len(machines) == 1:
            release, take = STU_STOPS[machines[0]]
            return [(home, None, None), (attach, f"{order_id}:ATT", None), (release, f"{order_id}:MW", None),
                    (take, f"{order_id}:ME", None), (home, None, None)]
        near, far = (STU_STOPS[m] for m in machines)
        middle = [near[0], far[0], far[1], near[1]]  # release both, U-turn after the far one, take back on the way
        return [(home, None, None), (attach, f"{order_id}:ATT", None),
                *[(n, f"{order_id}:{n}", None) for n in middle], (home, None, None)]
    if group == "BTU":  # v1.3: ATT, each swap stop in circuit order, home. No U-turn
        swaps = [(node, f"{order_id}:{node}", None if served == [OWN[node]] else served)
                 for node, served in swap_stops(machines)]
        return [(home, None, None), (attach, f"{order_id}:ATT", None), *swaps, (home, None, None)]
    if len(machines) == 1:
        release, take = MACHINES[machines[0]]
        return [(home, None, None), (attach, f"{order_id}:ATT", None), (release, f"{order_id}:MW", None),
                (take, f"{order_id}:ME", None), (home, None, None)]
    near, far = (MACHINES[m] for m in machines)
    middle = [near[0], far[0], far[1], near[1]]  # release both, then take back on the way home
    return [(home, None, None), (attach, f"{order_id}:ATT", None), *[(n, f"{order_id}:{n}", None) for n in middle],
            (home, None, None)]


def build_order(machines, order_id, agv, header_id, seen_state_header_id, now_utc):
    """`nodes` and `edges` depend only on the machines, id and AGV, so every resend is identical in them.
    `machines` is one name or a list of up to two, of one group."""
    machines = circuit_order(machines)
    if not 1 <= len(machines) <= 2 or len(set(machines)) != len(machines):
        raise ValueError(f"an order serves one or two different machines, not {machines}")
    if len({group_of(m) for m in machines}) != 1:
        raise ValueError(f"an order never mixes groups: {machines}")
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
        "nodes": [_node(node, 2 * i, [_wait(action, names)] if action else None)
                  for i, (node, action, names) in enumerate(stops)],
        "edges": [_edge(stops[i][0], stops[i + 1][0], 2 * i + 1) for i in range(len(stops) - 1)],
    }


def cancel_action_id(order_id):
    return f"cancel-{order_id}"


def end_action_id(order_id, number):
    """Never `cancel-<orderId>`: a FINISHED one of those means that the AGV never moved, and clears Z1 (traffic.py)."""
    return f"end-{order_id}-{number}"


def build_end_trip(order_id, action_id, agv, header_id, now_utc):
    """Ends a trip under way, on an AGV that stands still (docs/agv/agv-prompt-end-trip.md). AGV software from before
    it ignores `endTrip` and answers as for any cancelOrder: refused once it has moved."""
    message = build_cancel(order_id, agv, header_id, now_utc)
    action = message["actions"][0]
    action["actionId"] = action_id
    action["actionParameters"].append({"key": "endTrip", "value": "true"})
    return message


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
