"""The call list and first come, first served queue. Pure: no clock, no threads, no I/O.

Only station-core changes a call, so there are no locks. There is deliberately no check for a
"valid next state": QoS 0 can lose messages, so any state may jump to any other.
"""
import re
from dataclasses import asdict, dataclass

from . import contract

QUEUED, TO_PICKUP, AT_PICKUP, TO_MACHINE = "QUEUED", "TO_PICKUP", "AT_PICKUP", "TO_MACHINE"
AT_RELEASE, TURNING, AT_ATTACH, RETURNING = "AT_RELEASE", "TURNING", "AT_ATTACH", "RETURNING"
AWAY = "AWAY"  # a pair's closer machine, released, while the AGV serves the other one
AT_SWAP = "AT_SWAP"  # a BTU: the AGV stopped at its swap stop (contract v1.3)
CLOSED, ABORTED, CANCELLED = "CLOSED", "ABORTED", "CANCELLED"

OPEN_STATES = (QUEUED, TO_PICKUP, AT_PICKUP, TO_MACHINE, AT_RELEASE, TURNING, AT_ATTACH, RETURNING, AWAY, AT_SWAP)
TERMINAL_STATES = (CLOSED, ABORTED, CANCELLED)

SCHEMA = 1
RECENT_KEPT = 20
ORDER_IDS_KEPT = 50

_MACHINE_RE = re.compile(r"^(MRU[1-4]|BTU([1-9]|1[0-9]|2[0-4])|STU([1-9]|10))$")


class UnknownCall(LookupError):
    pass


class UnknownBanner(LookupError):
    pass


class CannotCancel(ValueError):
    pass


@dataclass
class Call:
    seq: int
    machine: str | None
    type: str | None
    pressed_at: str = ""
    agv: str | None = None
    state: str = QUEUED
    order_id: str | None = None
    shown: bool = False
    cancelling: bool = False
    adopted: bool = False
    requeues: int = 0
    send_stop: str | None = None
    note: str = ""
    ignored: int = 0
    go_alone: bool = False  # Send now on the screen: do not wait for a second call of its group
    source: str = "button"  # "panel": added at the station (the Order tab, tools/add_call.py), not at the machine

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, doc):
        known = {name: doc[name] for name in cls.__dataclass_fields__ if name in doc}
        call = cls(**known)
        if not isinstance(call.seq, int) or call.seq < 1:
            raise ValueError(f"bad seq {call.seq!r}")
        if call.state not in OPEN_STATES + TERMINAL_STATES:
            raise ValueError(f"call {call.seq}: bad state {call.state!r}")
        if call.machine is not None and not _MACHINE_RE.match(str(call.machine)):
            raise ValueError(f"call {call.seq}: bad machine {call.machine!r}")
        if call.type is not None and call.type not in tuple("ABCEFG"):
            raise ValueError(f"call {call.seq}: bad type {call.type!r}")
        if call.machine is None and not call.adopted:
            raise ValueError(f"call {call.seq}: only an adopted call may have no machine")
        return call


def order_batch(presses):
    """Presses of one tick, in the order they get their sequence numbers. Ties always resolve alike."""
    return sorted(presses, key=lambda press: (press.t_first, press.machine))


class CallList:
    def __init__(self):
        self.calls = []
        self.recent = []
        self.next_seq = 1
        self.recent_order_ids = []
        self.banners = []
        self.next_banner_id = 1
        self.paused = False  # Jeda order: no new trip is formed for any AGV until Lanjutkan order
        self.serve_all = None  # Layanan: the serial of the AGV that serves every machine. None: each AGV its own

    # -- reading -------------------------------------------------------------
    def open_calls(self):
        return list(self.calls)

    def get(self, seq):
        for call in self.calls:
            if call.seq == seq:
                return call
        raise UnknownCall(seq)

    def open_for(self, machine):
        for call in self.calls:
            if call.machine == machine:
                return call
        return None

    def mates(self, call):
        """The other open calls in the same order: a pair's other machine, or nothing."""
        if not call.order_id:
            return []
        return [c for c in self.calls if c is not call and c.order_id == call.order_id]

    def head(self, serial=None, machines=None):
        """The lowest seq QUEUED call not being cancelled. A stopped call is still the head (Q15).

        With `serial`, only that AGV's queue: its own calls, and calls not given to an AGV yet whose machine is in
        `machines` (all of them when `machines` is None). With two AGVs, one AGV's waiting call never holds up the
        other's queue."""
        waiting = [c for c in self.calls if c.state == QUEUED and not c.cancelling
                   and (serial is None or c.agv == serial
                        or (c.agv is None and (machines is None or c.machine in machines)))]
        return min(waiting, key=lambda c: c.seq) if waiting else None

    # -- changing ------------------------------------------------------------
    def add_press(self, machine, kind, wall):
        """(new call, None), or (None, the open call that makes this press ignored)."""
        existing = self.open_for(machine)
        if existing is not None:
            existing.ignored += 1
            return None, existing
        call = Call(seq=self.next_seq, machine=machine, type=kind, pressed_at=wall)
        self.next_seq += 1
        self.calls.append(call)
        return call, None

    def adopt(self, machine, order_id, state, serial, wall):
        call = Call(seq=self.next_seq, machine=machine, type=None, pressed_at=wall, agv=serial, state=state,
                    order_id=order_id, shown=True, adopted=True)
        self.next_seq += 1
        self.calls.append(call)
        self.remember_order_id(order_id)
        return call

    def apply_state(self, call, state):
        if state in TERMINAL_STATES:
            self.finish(call, state)
        else:
            call.state = state

    def finish(self, call, state):
        call.state = state
        call.cancelling = False
        self.calls.remove(call)
        self.recent.append(call)
        del self.recent[:-RECENT_KEPT]

    def requeue(self, call, reason, wall=""):
        """Mapping row 4. Same place in the queue, and a new orderId at the next send."""
        call.state = QUEUED
        call.order_id = None
        call.shown = False
        call.requeues += 1
        call.note = reason
        if call.requeues >= contract.REQUEUE_LIMIT and call.send_stop is None:
            self.stop_sending(
                call, "requeue limit",
                f"{call.machine}: keberangkatan dibatalkan {call.requeues} kali: {reason}. "
                "Cek AGV, lalu tekan OK untuk mencoba lagi.", wall)

    def unassign(self, call):
        """Back to waiting for whichever AGV serves its machine now, in the same place in the queue. Only for a call
        whose order its AGV does not have: the caller has made sure of that."""
        self._drop_send_stop_banner(call)
        call.agv = call.order_id = call.send_stop = None
        call.shown = False
        call.requeues = 0
        call.note = ""

    def stop_sending(self, call, why, text, wall=""):
        call.send_stop = why
        return self.add_banner("send_stopped", call.seq, text, wall)

    def request_cancel(self, seq):
        """'cancelled' (nothing was sent) or 'cancelling' (an order was, so watch for it)."""
        call = self.get(seq)
        if call.state != QUEUED or call.cancelling:
            raise CannotCancel(f"call {seq} is {call.state}{' and cancelling' if call.cancelling else ''}")
        self._drop_send_stop_banner(call)
        call.send_stop = None
        for mate in self.mates(call):  # the other machine of a pair waits again, for a trip of its own
            mate.order_id, mate.shown, mate.send_stop = None, False, None
        if call.order_id is None:
            self.finish(call, CANCELLED)
            return "cancelled"
        call.cancelling = True
        return "cancelling"

    def request_cancel_all(self):
        """Every waiting call at once: (cancelled, cancelling), two lists of calls. Calls past QUEUED are left alone.

        Not request_cancel per call: that frees the other machine of a pair for a trip of its own. Here both calls of
        an order already sent stay with it, so if the AGV refuses ("too late") both carry on with the trip."""
        cancelled, cancelling = [], []
        for call in [x for x in self.calls if x.state == QUEUED and not x.cancelling]:
            self._drop_send_stop_banner(call)
            call.send_stop = None
            if call.order_id is None:
                self.finish(call, CANCELLED)
                cancelled.append(call)
            else:
                call.cancelling = True
                cancelling.append(call)
        return cancelled, cancelling

    def remember_order_id(self, order_id):
        self.recent_order_ids.append(order_id)
        del self.recent_order_ids[:-ORDER_IDS_KEPT]

    # -- banners -------------------------------------------------------------
    def add_banner(self, kind, seq, text, wall=""):
        banner = {"id": self.next_banner_id, "kind": kind, "seq": seq, "text": text, "raised_at": wall}
        self.next_banner_id += 1
        self.banners.append(banner)
        return banner

    def ack_banner(self, banner_id):
        for banner in self.banners:
            if banner["id"] == banner_id:
                self.banners.remove(banner)
                if banner["kind"] == "send_stopped":
                    self._resume(banner["seq"])
                return banner
        raise UnknownBanner(banner_id)

    def _resume(self, seq):
        """The one acknowledge that gates dispatch. The next send is a new attempt with a new id."""
        resumed = next((c for c in self.calls if c.seq == seq), None)
        order_id = resumed.order_id if resumed else None
        for call in self.calls:
            if call.seq == seq or (order_id and call.order_id == order_id):
                call.send_stop = None
                call.requeues = 0
                call.order_id = None
                call.shown = False

    def _drop_send_stop_banner(self, call):
        self.banners = [b for b in self.banners if not (b["kind"] == "send_stopped" and b["seq"] == call.seq)]

    # -- saving --------------------------------------------------------------
    def to_dict(self):
        return {
            "schema": SCHEMA,
            "next_seq": self.next_seq,
            "calls": [call.to_dict() for call in self.calls],
            "recent": [call.to_dict() for call in self.recent],
            "recent_order_ids": list(self.recent_order_ids),
            "next_banner_id": self.next_banner_id,
            "banners": [dict(banner) for banner in self.banners],
            "paused": self.paused,
            "serve_all": self.serve_all,
        }

    @classmethod
    def from_dict(cls, doc):
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
            raise ValueError(f"unexpected schema {doc.get('schema') if isinstance(doc, dict) else doc!r}")
        calls = cls()
        calls.next_seq = doc["next_seq"]
        calls.calls = [Call.from_dict(item) for item in doc["calls"]]
        calls.recent = [Call.from_dict(item) for item in doc["recent"]]
        calls.recent_order_ids = list(doc["recent_order_ids"])
        calls.next_banner_id = doc["next_banner_id"]
        calls.banners = [dict(banner) for banner in doc["banners"]]
        calls.paused = bool(doc.get("paused"))  # absent in a file saved before 2026-12-17
        calls.serve_all = doc.get("serve_all")  # absent in a file saved before 2026-12-31
        if calls.serve_all is not None and not isinstance(calls.serve_all, str):
            raise ValueError(f"serve_all is {calls.serve_all!r}")
        for call in calls.calls:
            if call.state not in OPEN_STATES:
                raise ValueError(f"call {call.seq}: {call.state} is not an open state")
        return calls
