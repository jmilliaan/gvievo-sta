"""Traffic at HOME between two AGVs: contract v1.6 sections 12 and 13 (docs/agv/agv-reply-contract-v1.6.md).

Z1 DEPART is a station rule only: an order goes to AGV A only when Z1 is clear of every other AGV B, read from B's
newest state and from what the station has sent B. CLUSTER is a VDA5050 RELEASE zone: an AGV asks in
`state.zoneRequests`, the station answers on `responses`, and one AGV at a time holds it.

Pure: no clock, no threads, no I/O. station-core passes every time in, publishes what comes back, and saves `to_dict()`
whenever `dirty` is set. Each case that the station cannot settle by itself is held until an operator clears it on
the screen, and every such hold is saved, so a station restart never forgets one (13.9).
"""
import re
from dataclasses import dataclass

from . import contract, orders

SCHEMA = 1
REQUEST_RE = re.compile(r"^(?P<order>[^:]+):CLUSTER:(?P<n>[1-9][0-9]{0,5})$")
GRANTED, QUEUED, REJECTED, REVOKED = "GRANTED", "QUEUED", "REJECTED", "REVOKED"

# Reasons an order is held, as the screen shows them (like the AGV-free reasons in dispatch.py).
Z1_HELD = "Z1_HELD"
OTHER_NOT_ZONE_CAPABLE = "OTHER_AGV_NOT_ZONE_CAPABLE"
ZONE_CONFLICT = "ZONE_CONFLICT"
FLOOR_CHECK = "FLOOR_CHECK"

# Owner, 2026-11-25: a hold the departing AGV never ends by itself (a revoked holder that keeps listing GRANTED, or Z1
# "leaving" that never reaches ATT FINISHED) can be forced free by an operator once it has lasted this long. A station
# rule, not the contract's: the operator takes over from the AGV's report.
FORCE_AFTER_S = 60.0


@dataclass
class _Request:
    serial: str
    first_t: float
    home_bound: bool


def _action_status(doc, action_id):
    for action in doc.get("actionStates") or []:
        if action.get("actionId") == action_id:
            return action.get("actionStatus")
    return None


def _loading(doc, att):
    """Standing at ATT in AUTO, for its trolleys and START. Owner, 2026-12-10: that is no reason to force Z1 free,
    however long it takes. Z1 stays held all the same."""
    return att == "RUNNING" and not doc["driving"] and doc["operatingMode"] == "AUTOMATIC"


def _has_error(doc, kind, order_id):
    for error in doc.get("errors") or []:
        if error.get("errorType") != kind:
            continue
        for reference in error.get("errorReferences") or []:
            if reference.get("referenceKey") == "orderId" and reference.get("referenceValue") == order_id:
                return True
    return False


def _never_moved(doc, order_id):
    """The order ended in its warning at home: DEPARTURE_CANCELLED for it (section 12), or a station cancelOrder for it
    FINISHED, which the AGV accepts only in the warning, before it moves (v1.5 section 9)."""
    if _has_error(doc, "DEPARTURE_CANCELLED", order_id):
        return True
    return any(action.get("actionId") == f"cancel-{order_id}" and action.get("actionStatus") == "FINISHED"
               for action in doc.get("instantActionStates") or [])


def _entries(doc):
    """The CLUSTER-shaped entries of state.zoneRequests. A v1.5 state has none."""
    entries = doc.get("zoneRequests")
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def request_problem(entry):
    """Why the station cannot place a request (13.7: then REJECTED), or None."""
    request_id = entry.get("requestId")
    if not isinstance(request_id, str) or not REQUEST_RE.match(request_id):
        return "malformed requestId"
    if entry.get("zoneId") != contract.ZONE_ID or entry.get("zoneSetId") != contract.ZONE_SET_ID:
        return "unknown zone"
    if entry.get("requestType") != "ACCESS":
        return "not an ACCESS request"
    return None


def build_responses(agv, items, now_utc):
    """A `responses` message (13.3), without headerId: the link numbers it. `items`: [(requestId, grantType)]."""
    from .orders import utc_stamp

    return {
        "timestamp": utc_stamp(now_utc),
        "version": contract.VERSION,
        "manufacturer": agv["manufacturer"],
        "serialNumber": agv["serial"],
        "responses": [{"requestId": request_id, "grantType": grant} for request_id, grant in items],
    }


class Traffic:
    def __init__(self, agvs, start_t, saved=None, log=None):
        """`agvs`: the configured AGV entries. `saved`: a to_dict() from an earlier run, or None."""
        self.homes = {agv["serial"]: agv["home_node"] for agv in agvs}
        self.attach = {agv["serial"]: agv["attach_node"] for agv in agvs}
        self.serials = list(self.homes)
        self.log = log or (lambda name, **fields: None)
        self.dirty = False
        # Saved (13.9).
        self.holder = None
        self.request_id = None
        self.unconfirmed = False
        self.revoked = set()  # (serial, requestId): REVOKED sent, entry not dropped yet
        self.z1_holds = {}    # serial: {"order_id", "reason", "since"}: Z1 held until an operator clears it
        self.z1_cleared = {}  # serial: the orderId an operator last cleared, so that its state does not re-raise it
        self.z1_forced = {}   # serial: the orderId whose Z1 "leaving" an operator forced free
        # serial: (orderId, ATT status, active) from its last state with an orderId. Saved since the hardening plan
        # (H1), so that after a station restart an AGV that was leaving home still holds Z1, and one that restarted
        # meanwhile still raises the "restarted" operator hold.
        self.tracked = {}
        # Why nothing is granted or dispatched until an operator has checked the floor, or None (hardening plan H4).
        self.floor_check = None
        # serial: {"request_id", "dropped"}: an AGV at HOME whose trolleys are not confirmed off yet, and which another
        # AGV leaving ATT has been let past (see _may_pass). At most one, and only while that other one holds CLUSTER:
        # when it lets go, this one is the holder again. "dropped": it released meanwhile, on a broken link.
        self.parked = {}
        # Not saved.
        self.parked_broken = False
        self.unseen = {}       # serial: why Z1 is held for an AGV with no state since start (H1, see restart_holds)
        self.link_broken = False
        self.requests = {}     # requestId: _Request, for entries listed REQUESTED
        self.last_sent = {}    # (serial, requestId): (grantType, t)
        self.rejected = {}     # (serial, requestId): why, logged once while the entry stays listed REQUESTED
        self.docs = {}         # serial: newest valid state
        self.state_t = {}      # serial: when it came
        self.header = {}       # serial: its headerId
        self.known_t = {}      # serial: its last state that could list its grants, so not a STARTUP one
        self.connection = {}   # serial: newest connectionState
        self.offline_since = {}  # serial: when it stopped being ONLINE
        self.finished_at = {}  # (serial, orderId): first state showing <orderId>:ATT FINISHED
        self.leaving_since = {}  # (serial, orderId): on its way out (ATT not FINISHED) since, not counting loading
        self.revoked_at = {}   # (serial, requestId): when REVOKED was decided; a restart counts from start_t
        self.start_t = start_t
        self.seen = set()
        self.conflict = None
        if saved:
            self._load(saved)
            self.parked_broken = True
            self.link_broken = True  # this is a new MQTT session: a release now cannot be confirmed (13.9)
            if self.holder:
                self.log("cluster_link_broken", holder=self.holder, why="station restarted")
            self.revoked_at = {key: start_t for key in self.revoked}

    # -- saving --------------------------------------------------------------
    def to_dict(self):
        return {
            "schema": SCHEMA,
            "holder": self.holder,
            "request_id": self.request_id,
            "unconfirmed": self.unconfirmed,
            "revoked": sorted([serial, request_id] for serial, request_id in self.revoked),
            "z1_holds": {serial: dict(hold) for serial, hold in self.z1_holds.items()},
            "z1_cleared": dict(self.z1_cleared),
            "z1_forced": dict(self.z1_forced),
            "z1_tracked": {serial: list(item) for serial, item in self.tracked.items()},
            "floor_check": self.floor_check,
            "parked": {serial: dict(item) for serial, item in self.parked.items()},
        }

    def _load(self, doc):
        if doc.get("schema") != SCHEMA:
            raise ValueError(f"unexpected schema {doc.get('schema')!r}")
        holder = doc["holder"]
        if holder is not None and holder not in self.homes:
            raise ValueError(f"holder {holder!r} is not a configured AGV")
        self.holder = holder
        self.request_id = doc["request_id"] if holder else None
        self.unconfirmed = bool(doc["unconfirmed"]) and holder is not None
        self.revoked = {(serial, request_id) for serial, request_id in doc["revoked"]}
        self.z1_holds = {serial: dict(hold) for serial, hold in doc["z1_holds"].items() if serial in self.homes}
        self.z1_cleared = {serial: order_id for serial, order_id in doc["z1_cleared"].items() if serial in self.homes}
        self.z1_forced = {serial: order_id for serial, order_id in doc.get("z1_forced", {}).items()
                          if serial in self.homes}
        tracked = doc.get("z1_tracked", {})  # absent in a file saved before H1
        if not isinstance(tracked, dict):
            raise ValueError(f"z1_tracked is {tracked!r}")
        for serial, item in tracked.items():
            if not (isinstance(item, list) and len(item) == 3 and isinstance(item[0], str) and item[0]
                    and (item[1] is None or isinstance(item[1], str)) and isinstance(item[2], bool)):
                raise ValueError(f"z1_tracked {serial}: {item!r}")
            if serial in self.homes:
                self.tracked[serial] = tuple(item)
        self.floor_check = doc.get("floor_check")  # absent in a file saved before H4
        parked = doc.get("parked", {})
        if parked and (len(parked) > 1 or self.holder is None or set(parked) - set(self.homes) or self.holder in parked):
            raise ValueError(f"parked is {parked!r} with holder {self.holder!r}")
        self.parked = {serial: dict(item) for serial, item in parked.items()}

    def require_floor_check(self, reason):
        """H4: the saved traffic data is lost, so who held CLUSTER, and which holds an operator had still to clear, is
        not known. Nothing new is granted or dispatched until an operator clears it. Saved, so that a further restart
        does not forget it. Releases, and an AGV that lists GRANTED, are still followed."""
        self.floor_check = reason
        self._changed()
        self.log("floor_check_required", reason=reason)

    def restart_holds(self, trips):
        """H1 of the hardening plan: Z1 after a station restart, before an AGV has sent its first state. Without this,
        z1() reads an AGV with no state as clear, so an AGV that was leaving home when the station stopped, and is
        silent now (Wi-Fi), or just slower to report than the other, would not hold Z1.

        `trips`: {serial: orderId} of the calls in calls.json the AGV has accepted (shown) and not finished. Held as
        the station would hold it with states: while it was leaving home (its saved ATT not FINISHED), or while it
        has a trip open that it was not seen past ATT on. An AGV saved as clear with no open trip is clear, so an AGV
        switched off overnight does not hold the other one. The hold ends with its first state, or an operator
        clears it after the startup wait."""
        for serial in self.serials:
            last = self.tracked.get(serial)
            trip = trips.get(serial)
            if last and last[2] and last[1] != "FINISHED":
                why = f"no state from {serial} since the station restarted; it was leaving home ({last[0]})"
            elif trip and not (last and last[0] == trip and last[1] == "FINISHED"):
                why = f"no state from {serial} since the station restarted; it has trip {trip} open"
            else:
                continue
            self.unseen[serial] = why
            self.log("z1_unseen_hold", serial=serial, reason=why)

    @classmethod
    def parse_saved(cls, doc):
        """For persist.load_json: checks the shape without needing the config."""
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
            raise ValueError(f"unexpected schema {doc.get('schema') if isinstance(doc, dict) else doc!r}")
        for key in ("holder", "request_id", "unconfirmed", "revoked", "z1_holds", "z1_cleared"):
            if key not in doc:
                raise KeyError(key)
        # What would otherwise raise later, on station-core.
        text = lambda value: isinstance(value, str)
        if doc["holder"] is not None and not (text(doc["holder"]) and text(doc["request_id"])):
            raise ValueError(f"holder {doc['holder']!r} with request_id {doc['request_id']!r}")
        if not isinstance(doc["revoked"], list) or not all(
                isinstance(item, list) and len(item) == 2 and all(map(text, item)) for item in doc["revoked"]):
            raise ValueError(f"revoked is {doc['revoked']!r}")
        for serial, hold in doc["z1_holds"].items():
            if not isinstance(hold, dict) or not text(hold["order_id"]) or not text(hold["reason"]):
                raise ValueError(f"z1_holds {serial}: {hold!r}")
        for key in ("z1_cleared", "z1_forced"):
            if not all(map(text, doc.get(key, {}).values())):
                raise ValueError(f"{key} is {doc[key]!r}")
        for serial, item in doc.get("parked", {}).items():
            if not isinstance(item, dict) or not text(item["request_id"]) or not isinstance(item["dropped"], bool):
                raise ValueError(f"parked {serial}: {item!r}")
        if doc.get("floor_check") is not None and not text(doc["floor_check"]):
            raise ValueError(f"floor_check is {doc['floor_check']!r}")
        return doc

    def _changed(self):
        self.dirty = True

    # -- what comes in -------------------------------------------------------
    def on_mqtt_connected(self):
        """Rule 1 of 13.5: the station's own MQTT client reconnected."""
        self.parked_broken = True
        if self.holder and not self.link_broken:
            self.link_broken = True
            self.log("cluster_link_broken", holder=self.holder, why="station reconnected")

    def on_connection(self, serial, value, t):
        before = self.connection.get(serial)
        self.connection[serial] = value
        if value == "ONLINE":
            self.offline_since.pop(serial, None)
        elif before == "ONLINE" or serial not in self.offline_since:
            self.offline_since[serial] = t

    def on_state(self, serial, doc, t, can_send):
        """[(requestId, grantType)] to publish to this AGV now. `can_send`: orders may be sent and the link is up.
        Without it nothing is granted, so a grant is never decided that is not sent."""
        self._link_check(serial, doc, t)
        self.docs[serial] = doc
        self.state_t[serial] = t
        if doc["operatingMode"] != "STARTUP":
            self.known_t[serial] = t
        self.seen.add(serial)
        if self.unseen.pop(serial, None):  # from here its states decide Z1, starting with this one (H1)
            self.log("z1_unseen_resolved", serial=serial, order_id=doc["orderId"])
        self._track_z1(serial, doc, t)
        out = []
        listed = {}
        requested = []
        for entry in _entries(doc):
            request_id = entry.get("requestId")
            status = entry.get("requestStatus")
            if isinstance(request_id, str):
                listed[request_id] = status
            problem = request_problem(entry)
            if status == "REQUESTED":
                requested.append((request_id, problem))
            elif status == "GRANTED" and not problem:
                if (serial, request_id) in self.revoked:
                    out.append((request_id, REVOKED))
                elif self.holder is None and not self._other_lists_granted(serial):
                    self._take_holder(serial, request_id, "listed GRANTED with no holder")
                elif self.holder == serial and self.request_id == request_id and self.unconfirmed:
                    self.unconfirmed = False  # it never let go: the AGV has restarted and lists the grant again
                    self._changed()
                    self.log("cluster_listed_again", holder=serial, request_id=request_id)
                elif self.holder == serial and self.request_id != request_id:
                    self.log("cluster_request_changed", holder=serial, before=self.request_id, after=request_id)
                    self.request_id = request_id
                    self._changed()
            elif status == "REVOKED" and (serial, request_id) in self.revoked and self.holder == serial \
                    and self.request_id == request_id:
                self._free("holder reports REVOKED")  # VDA5050 6.4.3: the revoke is through
        # The holder's dropped entry is dealt with before any new request is decided, so that a request in the same
        # state as a release (an AGV re-asking after REVOKED or REJECTED) is decided against a free CLUSTER at once.
        # The release check runs before _forget_requests clears the revoked entry, so that a revoked holder dropping
        # it frees CLUSTER even on a broken link (13.7: held until H reports REVOKED or drops the entry).
        self._release_check(serial, listed)
        self._forget_requests(serial, listed)
        for request_id, problem in requested:
            if problem:
                if self.rejected.get((serial, request_id)) != problem:
                    self.rejected[(serial, request_id)] = problem
                    self.log("zone_request_rejected", serial=serial, request_id=request_id, why=problem)
                out.append((request_id, REJECTED))
                continue
            self._register(serial, request_id, doc, t)
            out.append((request_id, self._decide(serial, request_id, t, can_send)))
        self._update_conflict()
        if self.conflict or not can_send:
            return []
        return self._rate_limited(serial, out, t)

    def _link_check(self, serial, doc, t):
        """Rules 2 and 3 of 13.5, for the holder. Connection messages alone never break the link."""
        before_header, before_t = self.header.get(serial), self.state_t.get(serial)
        self.header[serial] = doc["headerId"]
        parked = serial in self.parked
        if self.parked_broken if parked else serial != self.holder or self.link_broken:
            return
        why = None
        if before_header is not None and doc["headerId"] <= before_header:
            why = "headerId went back: the AGV restarted"
        elif before_t is not None and t - before_t > contract.LINK_GAP_S:
            why = f"no state for {round(t - before_t)} s"
        if why:
            if parked:
                self.parked_broken = True
            else:
                self.link_broken = True
            self.log("cluster_link_broken", holder=serial, why=why)

    def _register(self, serial, request_id, doc, t):
        n = int(REQUEST_RE.match(request_id).group("n"))
        order_id = REQUEST_RE.match(request_id).group("order")
        home_bound = n >= 2 or _action_status(doc, f"{order_id}:ATT") == "FINISHED"
        known = self.requests.get(request_id)
        if known is None or known.serial != serial:
            self.requests[request_id] = _Request(serial, t, home_bound)
            self.log("zone_requested", serial=serial, request_id=request_id, home_bound=home_bound)
        else:
            known.home_bound = home_bound

    def _forget_requests(self, serial, listed):
        for request_id in [r for r, req in self.requests.items() if req.serial == serial]:
            if listed.get(request_id) != "REQUESTED":
                del self.requests[request_id]
        for key in [k for k in self.last_sent if k[0] == serial and k[1] not in listed]:
            del self.last_sent[key]
        for key in [k for k in self.rejected if k[0] == serial and listed.get(k[1]) != "REQUESTED"]:
            del self.rejected[key]
        if self.docs[serial]["operatingMode"] == "STARTUP":
            return  # it cannot list its grants yet, so a revoked one is not known to be dropped
        gone = {(s, r) for s, r in self.revoked if s == serial and r not in listed}
        if gone:
            self.revoked -= gone
            for key in gone:
                self.revoked_at.pop(key, None)
            self._changed()

    def _release_check(self, serial, listed):
        """13.5: the holder releases by dropping its entry."""
        parked = self.parked.get(serial)
        if parked and parked["dropped"] and listed.get(parked["request_id"]) == "GRANTED":
            parked["dropped"] = False  # it never let go: the AGV has restarted and lists the grant again
            self._changed()
        elif parked and not parked["dropped"] and parked["request_id"] not in listed:
            starting = self.docs[serial]["operatingMode"] == "STARTUP"  # never a release, as for a holder below
            revoked = (serial, parked["request_id"]) in self.revoked
            if not (starting and revoked):
                if starting:
                    self.parked_broken = True
                if self.parked_broken and not revoked:
                    parked["dropped"] = True  # unconfirmed, as for a holder: an operator clears it when it is one again
                else:
                    del self.parked[serial]
                self.log("cluster_parked_released", serial=serial, request_id=parked["request_id"],
                         confirmed=not parked["dropped"])
                self._changed()
        if serial != self.holder or self.request_id in listed or self.unconfirmed:
            return
        if self.docs[serial]["operatingMode"] == "STARTUP":
            # An AGV that is starting lists nothing, while it may still have the grant saved and stand in the zone
            # (seen on AGV-1, 2026-12-16). That is never a release.
            if (serial, self.request_id) not in self.revoked:
                self.link_broken = self.unconfirmed = True
                self._changed()
                self.log("cluster_release_unconfirmed", holder=serial, request_id=self.request_id, why="STARTUP")
            return
        if (serial, self.request_id) in self.revoked:
            self._free("holder dropped the revoked entry")
        elif self.link_broken:
            self.unconfirmed = True
            self._changed()
            self.log("cluster_release_unconfirmed", holder=serial, request_id=self.request_id)
        else:
            self._free("released")

    # -- deciding ------------------------------------------------------------
    def starting(self, now):
        """13.9: before granting anything, a state from each AGV, or STARTUP_WAIT_S."""
        return now - self.start_t < contract.STARTUP_WAIT_S and not set(self.serials) <= self.seen

    def cluster_free(self):
        return self.holder is None and not self.conflict

    def _decide(self, serial, request_id, t, can_send):
        if self.holder == serial and self.request_id == request_id:
            return GRANTED
        if not can_send or self.conflict or self.starting(t) or self.mixed_hold(serial) or self.floor_check:
            return QUEUED
        if self._may_pass(serial, request_id, t):
            holder, parked, broken = self.holder, {"request_id": self.request_id, "dropped": False}, self.link_broken
            self._take_holder(serial, request_id, f"leaving ATT past {holder} at HOME")
            self.parked, self.parked_broken = {holder: parked}, broken
            return GRANTED
        if not self.cluster_free():
            return QUEUED
        if self._next_in_line(t) != request_id:
            return QUEUED
        self._take_holder(serial, request_id, "granted")
        return GRANTED

    def _may_pass(self, serial, request_id, now):
        """Owner, 2026-12-10: an AGV that is to leave ATT need not wait for the trolleys of an AGV parked at HOME to be
        confirmed off. Its way out is the lower lane; the parked train stands in the bay lanes, which only a home-bound
        AGV drives. So this is for the request of an AGV standing at ATT and no other, and the holder must be in
        contact, stopped at HOME, with its trip Closed."""
        doc, other = self.docs.get(serial), self.docs.get(self.holder)
        if self.holder in (None, serial) or self.unconfirmed or self.parked or not doc or not other:
            return False
        if (self.holder, self.request_id) in self.revoked:
            return False
        order_id = doc["orderId"]
        at_att = (request_id.startswith(f"{order_id}:") and _action_status(doc, f"{order_id}:ATT") == "RUNNING"
                  and doc["lastNodeId"] == self.attach[serial] and not doc["driving"])
        if not at_att or not self.fresh(self.holder, now) or self.connection.get(self.holder) != "ONLINE":
            return False
        machines = orders.machines_of(other["orderId"])
        reasons = [r.get("referenceValue") for e in other.get("errors") or [] for r in e.get("errorReferences") or []]
        return bool(machines and self.idle_at_home(self.holder) and not other["driving"]
                    and other["operatingMode"] == "AUTOMATIC" and "NOT_AT_HOME" not in reasons
                    and other["lastNodeSequenceId"] == orders.final_seq(machines)
                    and any(e.get("requestId") == self.request_id and e.get("requestStatus") == "GRANTED"
                            for e in _entries(other)))

    def _next_in_line(self, now):
        """The request to grant now, or None. Oldest first by when the station first saw it; a home-bound request
        is ahead of a leaving one seen up to TIE_S earlier, so a leaving one waits TIE_S before it can be granted.
        Requests from an AGV with no fresh state, or held by 13.10, are passed over."""
        waiting = []
        for request_id, request in self.requests.items():
            if not self.fresh(request.serial, now) or self.mixed_hold(request.serial):
                continue
            key = request.first_t if request.home_bound else request.first_t + contract.TIE_S
            waiting.append((key, request_id))
        if not waiting:
            return None
        key, request_id = min(waiting)
        return request_id if key <= now else None

    def _take_holder(self, serial, request_id, why):
        self.holder, self.request_id = serial, request_id
        self.unconfirmed = False
        self.link_broken = False
        self.requests.pop(request_id, None)
        self._changed()
        self.log("cluster_granted", holder=serial, request_id=request_id, why=why)

    def _free(self, why):
        self.log("cluster_freed", holder=self.holder, request_id=self.request_id, why=why)
        self.holder = self.request_id = None
        self.unconfirmed = False
        self.link_broken = False
        if self.parked:  # the AGV it was let past still has its trolleys on: CLUSTER is its again
            self.holder, parked = self.parked.popitem()
            self.request_id, self.unconfirmed = parked["request_id"], parked["dropped"]
            self.link_broken = self.parked_broken
            self.log("cluster_returned", holder=self.holder, request_id=self.request_id, unconfirmed=self.unconfirmed)
        self._changed()

    def _rate_limited(self, serial, out, t):
        """13.3: a response is repeated at most once a second per requestId. A changed answer goes at once."""
        send = []
        for request_id, grant in out:
            last = self.last_sent.get((serial, request_id))
            if last is None or last[0] != grant or t - last[1] >= contract.RESPONSE_EVERY_S:
                if last is None or last[0] != grant:
                    self.log("zone_response", serial=serial, request_id=request_id, grant=grant)
                self.last_sent[(serial, request_id)] = (grant, t)
                send.append((request_id, grant))
        return send

    def _granted_listers(self):
        found = []
        for serial, doc in self.docs.items():
            for entry in _entries(doc):
                if (entry.get("requestStatus") == "GRANTED" and not request_problem(entry)
                        and self.parked.get(serial, {}).get("request_id") != entry["requestId"]
                        and (serial, entry["requestId"]) not in self.revoked):
                    found.append(serial)
                    break
        return found

    def _other_lists_granted(self, serial):
        return any(other != serial for other in self._granted_listers())

    def _update_conflict(self):
        """13.9: two AGVs listing GRANTED, or one listing it while another holds the zone. Clears by itself once
        that is no longer so."""
        listers = self._granted_listers()
        conflict = None
        if len(listers) >= 2:
            conflict = f"{' and '.join(listers)} both list CLUSTER as GRANTED"
        elif listers and self.holder and listers[0] != self.holder:
            conflict = f"{listers[0]} lists CLUSTER as GRANTED while {self.holder} holds it"
        if conflict != self.conflict:
            self.log("cluster_conflict" if conflict else "cluster_conflict_cleared", why=conflict or self.conflict)
            self.conflict = conflict

    # -- 13.10: mixed contract versions ---------------------------------------
    def zone_capable(self, serial):
        """True or False from its newest state, None before any state."""
        doc = self.docs.get(serial)
        return None if doc is None else "zoneRequests" in doc

    def idle_at_home(self, serial):
        doc = self.docs.get(serial)
        return bool(doc) and not doc["nodeStates"] and doc["lastNodeId"] == self.homes[serial]

    def mixed_hold(self, serial):
        """The other AGV that keeps this one off the floor under 13.10, or None. With mixed versions the station
        keeps one AGV out at a time: it holds a zone-capable AGV while a v1.5 AGV is ONLINE and away from home, as
        13.10 says, and likewise a v1.5 AGV while the other is ONLINE and away (the same one-at-a-time effect)."""
        if len(self.serials) < 2:
            return None
        for other in self.serials:
            if other == serial:
                continue
            mixed = self.zone_capable(serial) is False or self.zone_capable(other) is False
            if mixed and self.connection.get(other) == "ONLINE" and not self.idle_at_home(other):
                return other
        return None

    # -- Z1 ------------------------------------------------------------------
    def _track_z1(self, serial, doc, t):
        """Notes ATT FINISHED times and raises the Z1 holds that need an operator (section 12). Only for the
        station's own orders: they are the ones with an ATT wait."""
        order_id = doc["orderId"]
        if order_id:
            att = _action_status(doc, f"{order_id}:ATT")
            if att == "FINISHED":
                self.finished_at.setdefault((serial, order_id), t)
            active = bool(doc["nodeStates"])
            machines = orders.machines_of(order_id)
            closed = machines and not active and doc["lastNodeSequenceId"] == orders.final_seq(machines)
            if machines and not active and not closed and att != "FINISHED" and not _never_moved(doc, order_id):
                self._hold_z1(serial, order_id, "ended_early", f"{serial}'s trip ended early before it left ATT: it "
                                                               "may stand anywhere between its bay and ATT")
            if machines and active and att != "FINISHED":
                if _loading(doc, att):
                    self.leaving_since[(serial, order_id)] = t  # the time to force starts when it stops loading
                else:
                    self.leaving_since.setdefault((serial, order_id), t)
            now_tracked = (order_id, att, active and bool(machines))
            if self.tracked.get(serial) != now_tracked:  # saved (H1), but only when it changes: not at every state
                self.tracked[serial] = now_tracked
                self._changed()
            return
        before = self.tracked.pop(serial, None)
        if before:
            self._changed()
        if before and before[2] and before[1] != "FINISHED":
            self._hold_z1(serial, before[0], "restarted", f"{serial} restarted mid-order before it left ATT")

    def _hold_z1(self, serial, order_id, kind, reason):
        if self.z1_cleared.get(serial) == order_id or serial in self.z1_holds:
            return
        self.z1_holds[serial] = {"order_id": order_id, "kind": kind, "reason": reason}
        self._changed()
        self.log("z1_operator_hold", serial=serial, order_id=order_id, reason=reason)

    def z1(self, serial, now, order_out):
        """(held, reason, needs operator, kind) for Z1 of AGV `serial`, as the other AGVs see it. `order_out`: the
        orderId the station has sent this AGV that its states have not shown yet, or None. `kind` is for the screen:
        order_out, leaving, settling, ended_early or restarted."""
        hold = self.z1_holds.get(serial)
        if hold:
            return True, hold["reason"], True, hold.get("kind", "ended_early")
        doc = self.docs.get(serial)
        if order_out and (doc is None or doc["orderId"] != order_out):
            return True, f"order {order_out} sent, not yet shown by {serial}", False, "order_out"
        if doc is None and serial in self.unseen:
            # The operator may clear it once the startup wait is over: until then a state normally ends it first.
            return True, self.unseen[serial], now - self.start_t >= contract.STARTUP_WAIT_S, "unseen"
        if doc is None or not doc["orderId"]:
            return False, "", False, ""
        order_id = doc["orderId"]
        att = _action_status(doc, f"{order_id}:ATT")
        if self.z1_forced.get(serial) == order_id:
            return False, "", False, ""  # an operator forced it free (FORCE_AFTER_S)
        if not doc["nodeStates"]:
            return False, "", False, ""  # ended: Closed, past ATT, or never moved. Early ends are operator holds
        if att == "FINISHED":
            left = contract.Z1_SETTLE_S - (now - self.finished_at.get((serial, order_id), now))
            if left > 0:
                return True, f"{serial} left ATT {round(contract.Z1_SETTLE_S - left, 1)} s ago", False, "settling"
            return False, "", False, ""
        return True, f"{serial} is leaving home (ATT {att or 'not started'})", False, "leaving"

    def fresh(self, serial, now):
        t = self.state_t.get(serial)
        return t is not None and now - t <= contract.FRESH_S

    def dispatch_holds(self, serial, now, orders_out):
        """Extra reasons this AGV is not free (section 8 plus v1.6). `orders_out`: {serial: orderId or None}."""
        reasons = []
        if self.floor_check:
            reasons.append(FLOOR_CHECK)
        if self.conflict:
            reasons.append(ZONE_CONFLICT)
        for other in self.serials:
            if other != serial and self.z1(other, now, orders_out.get(other))[0]:
                reasons.append(Z1_HELD)
                break
        if self.mixed_hold(serial):
            reasons.append(OTHER_NOT_ZONE_CAPABLE)
        return reasons

    # -- operator actions (13.8) -----------------------------------------------
    def clear_z1(self, serial):
        hold = self.z1_holds.pop(serial, None)
        if hold is None and serial in self.unseen and serial not in self.docs:
            # H1: an operator checked that this silent AGV is not between home and ATT. Not saved: after another
            # restart the station again cannot know, and holds again.
            why = self.unseen.pop(serial)
            self.log("z1_cleared", serial=serial, order_id=None, reason=why)
            return True, ""
        if hold is None:
            return False, f"Z1 of {serial} has no hold to clear"
        self.z1_cleared[serial] = hold["order_id"]
        self._changed()
        self.log("z1_cleared", serial=serial, order_id=hold["order_id"], reason=hold["reason"])
        return True, ""

    def clear_floor_check(self, now):
        """H4: an operator has checked where both AGVs are. Not before the startup wait is over, so that an AGV that
        lists GRANTED is the holder first."""
        if self.floor_check is None:
            return False, "no floor check is waiting"
        if self.starting(now):
            return False, "the station has just started: try again in a few seconds"
        self.log("floor_check_cleared", reason=self.floor_check)
        self.floor_check = None
        self._changed()
        return True, ""

    def holder_unknown_for(self, now):
        """Seconds since the holder of an unconfirmed release could last say what it holds, or None when it can: an
        AGV that is starting or out of contact may still have the grant saved."""
        if self.holder is None or not self.unconfirmed:
            return None
        doc = self.docs.get(self.holder)
        if doc and doc["operatingMode"] != "STARTUP" and self.fresh(self.holder, now):
            return None
        return now - self.known_t.get(self.holder, self.start_t)

    def clear_cluster(self, now):
        if not self.unconfirmed:
            return False, "CLUSTER is not waiting for a release to be confirmed"
        if self.holder_unknown_for(now) is not None:
            return False, f"{self.holder} cannot say yet whether it still holds CLUSTER: wait until it has started"
        self._free("operator cleared an unconfirmed release")
        return True, ""

    def offline_for(self, serial, now):
        """Seconds this AGV has been out of contact: not ONLINE, or no state. 0 when in contact."""
        since = self.offline_since.get(serial)
        gone = now - since if since is not None and self.connection.get(serial) != "ONLINE" else 0.0
        t = self.state_t.get(serial)
        silent = now - t if t is not None else now - self.start_t
        return max(gone, silent if silent > contract.FRESH_S else 0.0)

    def revoke(self, now, serial=None):
        """Revoke CLUSTER from the holder, or from `serial` when it lists GRANTED without holding the zone."""
        target = serial or self.holder
        if target is None:
            return False, "nobody holds CLUSTER"
        listed = next((e["requestId"] for e in _entries(self.docs.get(target) or {})
                       if e.get("requestStatus") == "GRANTED" and not request_problem(e)), None)
        if target == self.holder:
            offline = self.offline_for(target, now)
            if listed is None and offline <= contract.OFFLINE_REVOKE_S:
                if offline:
                    return False, (f"{target} has been out of contact {round(offline)} s; an out-of-contact holder "
                                   f"can be revoked after {round(contract.OFFLINE_REVOKE_S)} s")
                return False, f"{target} does not list the grant: clear an unconfirmed release instead"
            request_id = listed or self.request_id
            self.revoked.add((target, request_id))
            self.revoked_at.setdefault((target, request_id), now)
            self._changed()
            self.log("cluster_revoked", serial=target, request_id=request_id, offline_s=round(offline, 1))
            if offline > contract.OFFLINE_REVOKE_S:
                self._free("operator revoked an offline holder")
            return True, ""
        if listed is None:
            return False, f"{target} does not list CLUSTER as GRANTED"
        self.revoked.add((target, listed))
        self.revoked_at.setdefault((target, listed), now)
        self._changed()
        self.log("cluster_revoked", serial=target, request_id=listed, offline_s=0)
        return True, ""

    def revoking_for(self, now):
        """Seconds since the holder's grant was revoked, or None when it is not being revoked."""
        key = (self.holder, self.request_id)
        if self.holder is None or self.unconfirmed or key not in self.revoked:
            return None
        return now - self.revoked_at.get(key, now)

    def force_free_cluster(self, now):
        """Owner, 2026-11-25: frees CLUSTER from a revoked holder that has not let go within FORCE_AFTER_S. The
        entry stays in `revoked`, so the station keeps answering REVOKED to it and its GRANTED listing is no
        conflict; it leaves `revoked` once the AGV drops the entry."""
        unknown = self.holder_unknown_for(now)
        if unknown is not None:  # owner, 2026-12-16: an AGV that cannot start must not lock CLUSTER for good
            if unknown < FORCE_AFTER_S:
                return False, f"{self.holder} silent for {round(unknown)} s; after {round(FORCE_AFTER_S)} s it can be forced"
            holder, request_id = self.holder, self.request_id
            self.revoked.add((holder, request_id))  # if it lists the grant after all, it is told REVOKED
            self.revoked_at[(holder, request_id)] = now
            self._free("operator forced free a holder that cannot report")
            self.log("cluster_forced_free", holder=holder, request_id=request_id, unknown_s=round(unknown, 1))
            return True, ""
        since = self.revoking_for(now)
        if since is None:
            return False, "CLUSTER is not being revoked: revoke it first"
        if since < FORCE_AFTER_S:
            return False, f"revoked {round(since)} s ago; it can be forced free after {round(FORCE_AFTER_S)} s"
        holder, request_id = self.holder, self.request_id
        self._free("operator forced free a revoked holder")
        self.log("cluster_forced_free", holder=holder, request_id=request_id, revoked_s=round(since, 1))
        return True, ""

    def leaving_for(self, serial, now):
        """Seconds Z1 of `serial` has been held as "leaving", or None when it is not."""
        doc = self.docs.get(serial)
        if serial in self.z1_holds or not doc or not doc["orderId"]:
            return None
        held, _reason, _operator, kind = self.z1(serial, now, None)
        if not held or kind != "leaving":
            return None
        return now - self.leaving_since.get((serial, doc["orderId"]), now)

    def force_clear_z1(self, serial, now):
        """Owner, 2026-11-25: frees Z1 of an AGV held "leaving" for FORCE_AFTER_S, for when it has left but its ATT
        never reports FINISHED, or it went silent on its way out. That order then raises no Z1 hold again."""
        since = self.leaving_for(serial, now)
        if since is None:
            return False, f"Z1 of {serial} is not held as leaving home"
        if since < FORCE_AFTER_S:
            return False, f"{serial} has been leaving {round(since)} s; it can be forced free after {round(FORCE_AFTER_S)} s"
        order_id = self.docs[serial]["orderId"]
        self.z1_forced[serial] = order_id
        self.z1_cleared[serial] = order_id
        self._changed()
        self.log("z1_forced_free", serial=serial, order_id=order_id, leaving_s=round(since, 1))
        return True, ""

    # -- an AGV that serves no machine (contract v1.6 section 15) ---------------
    def blocks(self, serial, now):
        """What this AGV still keeps from the others: "z1", "cluster" or both. Not an order on its way to it, nor the
        4 s after ATT: those end by themselves."""
        found = []
        held, _reason, _operator, kind = self.z1(serial, now, None)
        if held and kind != "settling":
            found.append("z1")
        if self.holder == serial or serial in self.parked or serial in self._granted_listers():
            found.append("cluster")
        return found

    def release_absent(self, serial, now):
        """Lets go of all that `blocks` names, at once. An operator has confirmed that the AGV and its trolleys are at
        home or out of the way, and the caller that it has no trip, or has been silent for OFFLINE_REVOKE_S. A grant it
        still lists, now or when it comes back, is answered REVOKED (13.7), so it is never the holder by it again."""
        released = self.blocks(serial, now)
        doc, hold, tracked = self.docs.get(serial), self.z1_holds.pop(serial, None), self.tracked.pop(serial, None)
        self.unseen.pop(serial, None)
        order_id = hold["order_id"] if hold else tracked[0] if tracked else (doc or {}).get("orderId")
        if order_id:  # its state, stale or repeated when it is back, does not hold Z1 for this order again
            self.z1_cleared[serial] = self.z1_forced[serial] = order_id
        grants = {entry["requestId"] for entry in _entries(doc or {})
                  if entry.get("requestStatus") == "GRANTED" and not request_problem(entry)}
        parked = self.parked.pop(serial, None)
        if parked:
            grants.add(parked["request_id"])
        if self.holder == serial:
            grants.add(self.request_id)
        for request_id in grants:
            self.revoked.add((serial, request_id))
            self.revoked_at.setdefault((serial, request_id), now)
        if self.holder == serial:
            self._free("operator: the AGV serves no machine and is out of the way")
        self._update_conflict()
        self._changed()
        self.log("absent_released", serial=serial, released=released, order_id=order_id, grants=sorted(grants))
        return released

    # -- screen --------------------------------------------------------------
    @staticmethod
    def _rounded(value):
        return None if value is None else round(value, 1)

    def snapshot(self, now, orders_out):
        if self.conflict:
            state = "conflict"
        elif self.holder is None:
            state = "free"
        elif self.unconfirmed:
            state = "unconfirmed"
        elif (self.holder, self.request_id) in self.revoked:
            state = "revoking"
        else:
            state = "held"
        holder_doc = self.docs.get(self.holder) or {}
        request = REQUEST_RE.match(self.request_id or "")
        home_bound = bool(request) and (int(request.group("n")) >= 2 or _action_status(
            holder_doc, f"{request.group('order')}:ATT") == "FINISHED")
        trolleys = bool(self.holder) and home_bound and bool(holder_doc) and not holder_doc["nodeStates"] \
            and holder_doc["lastNodeId"] == self.homes[self.holder]
        offline = self.offline_for(self.holder, now) if self.holder else 0.0
        return {
            "state": state,
            "holder": self.holder,
            "request_id": self.request_id,
            "home_bound": home_bound,
            "waiting_for_trolleys_off": trolleys,
            "holder_offline_s": round(offline, 1),
            "revoking_s": None if self.revoking_for(now) is None else round(self.revoking_for(now), 1),
            "holder_unknown_s": self._rounded(self.holder_unknown_for(now)),
            "force_after_s": FORCE_AFTER_S,
            "conflict": self.conflict,
            "starting": self.starting(now),
            "parked": sorted(self.parked),
            "floor_check": self.floor_check,
            "queue": [{"serial": r.serial, "request_id": request_id, "waiting_s": round(now - r.first_t, 1),
                       "home_bound": r.home_bound}
                      for request_id, r in sorted(self.requests.items(), key=lambda item: item[1].first_t)],
            "z1": [dict(zip(("held", "reason", "operator", "kind"), self.z1(serial, now, orders_out.get(serial))),
                        serial=serial, leaving_s=self._rounded(self.leaving_for(serial, now)))
                   for serial in self.serials],
            "agvs": [{"serial": serial, "zone_capable": self.zone_capable(serial), "mixed_hold": self.mixed_hold(serial)}
                     for serial in self.serials],
        }
