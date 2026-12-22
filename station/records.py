"""Records for the industrial engineer and AGV maintenance, as monthly CSV files in the log folder:

calls-YYYY-MM.csv     one row per ended call: its times, and seconds spent in each state
faults-YYYY-MM.csv    one row per AGV error that has cleared
agv-time-YYYY-MM.csv  one row per AGV per hour: seconds driving, waiting, held, idle...

It only watches; nothing is decided from it. Runs on station-core, so no failure here may reach the caller: an
unexpected one is logged and switches the records off until the next start. What is unfinished is saved in
state/records.json, so a station restart does not lose it.
"""
import csv
import functools
import io
import os
import traceback
from datetime import datetime

from . import calls as c
from . import orders, persist
from .mapping import refs

SAVE_S = 60.0
NOT_FAULTS = ("NOT_READY",)  # normal whenever the AGV is not at home and waiting

TIMES = {  # column: the states whose first time it is
    "pickup_at": (c.AT_PICKUP,),
    "left_pickup_at": (c.TO_MACHINE,),
    "machine_at": (c.AT_RELEASE, c.AT_SWAP),
    "returning_at": (c.RETURNING,),
}
CALL_COLUMNS = ["seq", "machine", "type", "agv", "result", "reason", "order_id", "trip_machines", "pressed_at",
                "accepted_at", *TIMES, "ended_at", "total_s", *(f"{s.lower()}_s" for s in c.OPEN_STATES),
                "requeues", "repeat_presses", "adopted", "source"]
FAULT_COLUMNS = ["started_at", "ended_at", "shown_s", "agv", "type", "level", "code", "description", "order_id",
                 "last_node", "mode", "voltage"]
SPLIT = ["driving", "wait_operator", "hold_traffic", "hold_other", "order_other", "idle_ready", "idle_not_ready",
         "manual", "fault", "startup", "offline"]
SPLIT_COLUMNS = ["hour", "agv", *(f"{name}_s" for name in SPLIT), "recorded_s"]


def activity(doc, fresh):
    """What an AGV is doing now: one of SPLIT, the first that fits."""
    if not fresh or doc is None:
        return "offline"
    if doc["operatingMode"] == "STARTUP":
        return "startup"
    kinds = {error.get("errorType") for error in doc["errors"]}
    if "AGV_FAULT" in kinds:
        return "fault"
    if doc["operatingMode"] != "AUTOMATIC":
        return "manual"
    if "AGV_HOLD" in kinds:
        causes = [cause for error in doc["errors"] if error.get("errorType") == "AGV_HOLD"
                  for cause in refs(error, "holdCause")]
        return "hold_traffic" if causes and all(x == "traffic" for x in causes) else "hold_other"
    if doc["driving"]:
        return "driving"
    if doc["nodeStates"]:
        waiting = any(action.get("actionStatus") == "RUNNING" for action in doc["actionStates"])
        return "wait_operator" if waiting else "order_other"
    return "idle_not_ready" if "NOT_READY" in kinds else "idle_ready"


def faults_in(doc):
    """{key: row fields} for the errors of one state that count as faults. Waiting for the other AGV does not."""
    found = {}
    for error in doc["errors"]:
        kind = str(error.get("errorType"))
        causes = [str(x) for x in refs(error, "holdCause")]
        if kind in NOT_FAULTS or (kind == "AGV_HOLD" and causes == ["traffic"]):
            continue
        code = ", ".join(causes + [str(x) for x in refs(error, "code") + refs(error, "reason")])
        text = str(error.get("errorDescription") or "")
        order_id = ", ".join(str(x) for x in refs(error, "orderId"))
        found["|".join((kind, code, text, order_id))] = {
            "type": kind, "level": error.get("errorLevel"), "code": code, "description": text,
            "order_id": order_id or doc["orderId"]}
    return found


def stamp(when):
    return when.isoformat(timespec="seconds")


def seconds(start, end):
    """Whole seconds between two stamps, or None. Never negative: the PC's clock may be set back."""
    try:
        return max(0, round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()))
    except (TypeError, ValueError):
        return None


def _safe(method):
    @functools.wraps(method)
    def wrapped(self, *args):
        if self.off:
            return
        try:
            method(self, *args)
        except Exception as error:
            self.off = True
            self.log("records_failed", exception=repr(error), traceback=traceback.format_exc())
    return wrapped


def _parse(doc):
    for key in ("calls", "faults", "split"):
        if not all(isinstance(value, dict) for value in (doc[key], *doc[key].values())):
            raise ValueError(f"{key} is not a table")
    return doc


class Records:
    def __init__(self, log_dir, state_dir, local_now, log, owner):
        self.log_dir = log_dir
        self.path = state_dir / "records.json"
        self.local_now = local_now
        self.log = log
        self.owner = owner  # machine: serial
        self.off = False
        self.docs = {}  # serial: the last state this run
        self.calls = {}  # str(seq): an open call's record
        self.faults = {}  # serial: {key: row}
        self.hour = None
        self.split = {}  # serial: {activity: seconds} in this hour
        self.last_tick = None
        self.next_save = None
        self._load()

    # -- fed by station-core -------------------------------------------------
    @_safe
    def on_state(self, serial, doc, call_list):
        self.docs[serial] = doc
        self._watch_faults(serial, doc)
        self._watch_calls(call_list)

    @_safe
    def tick(self, now, call_list, fresh):
        """`fresh`: {serial: True when its state can be believed}."""
        self._watch_calls(call_list)
        hour = self.local_now().strftime("%Y-%m-%d %H:00")
        if hour != self.hour:
            self._end_hour()
            self.hour = hour
        if self.last_tick is not None:
            for serial, ok in fresh.items():
                spent = self.split.setdefault(serial, {})
                name = activity(self.docs.get(serial), ok)
                spent[name] = spent.get(name, 0.0) + now - self.last_tick
        self.last_tick = now
        if self.next_save is None:
            self.next_save = now + SAVE_S
        elif now >= self.next_save:
            self.next_save = now + SAVE_S
            self._save()

    @_safe
    def stop(self):
        self._save()

    # -- calls ---------------------------------------------------------------
    def _watch_calls(self, call_list):
        stamp_now, changed, still_open = stamp(self.local_now()), False, set()
        for call in call_list.calls:
            still_open.add(str(call.seq))
            changed |= self._follow(call, stamp_now)
        for key in [key for key in self.calls if key not in still_open]:
            record = self.calls.pop(key)
            changed = True
            ended = next((x for x in call_list.recent if str(x.seq) == key and x.pressed_at == record["pressed_at"]),
                         None)
            if ended is not None:
                self._end_call(record, ended, stamp_now)
        if changed:
            self._save()

    def _follow(self, call, stamp_now):
        """True when there is something new about this call."""
        record = before = self.calls.get(str(call.seq))
        if record is None or record["pressed_at"] != call.pressed_at:
            record = self.calls[str(call.seq)] = {
                "pressed_at": call.pressed_at, "state": c.QUEUED, "since": call.pressed_at, "first": {}, "spent": {},
                "order_id": None, "agv": None}
            before = None
            if call.state != c.QUEUED:  # adopted, or open since before these records existed
                record.update(state=call.state, since=stamp_now)
        before = before and dict(before)
        record["order_id"] = call.order_id or record["order_id"]
        record["agv"] = call.agv or record["agv"]
        if call.state != record["state"]:
            self._leave_state(record, stamp_now)
            record.update(state=call.state, since=stamp_now)
            if call.state == c.QUEUED:
                record["first"] = {}  # the AGV never left: the times are the next attempt's
            else:
                record["first"].setdefault(call.state, stamp_now)
        return record != before

    @staticmethod
    def _leave_state(record, stamp_now):
        state = record["state"]
        record["spent"][state] = record["spent"].get(state, 0) + (seconds(record["since"], stamp_now) or 0)

    def _end_call(self, record, call, stamp_now):
        self._leave_state(record, stamp_now)
        order_id = call.order_id or record["order_id"]
        first = record["first"]
        row = {
            "seq": call.seq, "machine": call.machine, "type": call.type,
            "agv": call.agv or record["agv"] or self.owner.get(call.machine), "result": call.state, "order_id": order_id,
            "trip_machines": "+".join(orders.machines_of(order_id) or []) if order_id else "",
            "pressed_at": call.pressed_at, "accepted_at": min(first.values(), default=None), "ended_at": stamp_now,
            "total_s": seconds(call.pressed_at, stamp_now), "requeues": call.requeues, "repeat_presses": call.ignored,
            "adopted": "yes" if call.adopted else "", "source": "" if call.adopted else call.source,
        }
        for column, states in TIMES.items():
            row[column] = next((first[state] for state in states if state in first), None)
        for state, spent in record["spent"].items():
            row[f"{state.lower()}_s"] = spent
        if call.state == c.ABORTED:
            row["reason"] = self._abort_reason(row["agv"], order_id)
        self._write("calls", CALL_COLUMNS, row, stamp_now)

    def _abort_reason(self, serial, order_id):
        for error in (self.docs.get(serial) or {"errors": []})["errors"]:
            if error.get("errorType") == "TRIP_ABORTED" and order_id in refs(error, "orderId"):
                return error.get("errorDescription") or "TRIP_ABORTED"
        return "order lost or ended early, no reason from the AGV"

    # -- faults --------------------------------------------------------------
    def _watch_faults(self, serial, doc):
        stamp_now, listed, shown = stamp(self.local_now()), faults_in(doc), self.faults.setdefault(serial, {})
        ended, new = [k for k in shown if k not in listed], [k for k in listed if k not in shown]
        for key in ended:
            row = shown.pop(key)
            row.update(ended_at=stamp_now, shown_s=seconds(row["started_at"], stamp_now))
            self._write("faults", FAULT_COLUMNS, row, stamp_now)
        power = doc["powerSupply"] if isinstance(doc["powerSupply"], dict) else {}
        for key in new:
            shown[key] = dict(listed[key], agv=serial, started_at=stamp_now, last_node=doc["lastNodeId"],
                              mode=doc["operatingMode"], voltage=power.get("batteryVoltage"))
            self.log("fault", **shown[key])
        if ended or new:
            self._save()

    # -- AGV time ------------------------------------------------------------
    def _end_hour(self):
        for serial, spent in sorted(self.split.items()):
            row = {"hour": self.hour, "agv": serial, "recorded_s": round(sum(spent.values()))}
            row.update({f"{name}_s": round(spent.get(name, 0)) for name in SPLIT})
            self._write("agv-time", SPLIT_COLUMNS, row, self.hour)
        self.split = {}

    # -- files ---------------------------------------------------------------
    def _write(self, name, columns, row, when):
        path = self.log_dir / f"{name}-{when[:7]}.csv"
        try:
            text = io.StringIO()
            writer = csv.DictWriter(text, columns)
            persist.repair_tail(path)
            self._widen(path, columns)
            with open(path, "a", encoding="utf-8", newline="") as file:
                if file.tell() == 0:
                    text.write("﻿")  # so Excel reads it as UTF-8
                    writer.writeheader()
                writer.writerow(row)
                file.write(text.getvalue())
        except (OSError, csv.Error, UnicodeError) as error:  # or text from an AGV that no CSV can hold
            self.log("save_failed", path=str(path), error=str(error), row=row)  # the row is at least in the log

    @staticmethod
    def _widen(path, columns):
        """A month's file begun before a column was added at the end gets the new header. Its old rows stay as they
        are: their last columns are empty. Replaced whole, so that a power cut leaves the old file or the new one."""
        if not path.is_file():
            return
        with open(path, "rb") as file:
            first = file.readline()
        header = first.decode("utf-8-sig").strip().split(",")
        if len(header) >= len(columns) or header != columns[:len(header)]:
            return
        new = path.with_name(path.name + ".new")
        with open(new, "wb") as file:
            file.write(("\ufeff" + ",".join(columns) + "\r\n").encode("utf-8") + path.read_bytes()[len(first):])
            file.flush()
            os.fsync(file.fileno())
        os.replace(new, path)

    def _save(self):
        try:
            persist.save_json(self.path, {"calls": self.calls, "faults": self.faults, "hour": self.hour,
                                          "split": self.split})
        except OSError as error:
            self.log("save_failed", path=str(self.path), error=str(error))

    @_safe
    def _load(self):
        doc, problem = persist.load_json(self.path, _parse)
        if problem:
            self.log("load_bad", path=str(self.path), error=problem)
        if doc:
            self.calls, self.faults = doc.get("calls", {}), doc.get("faults", {})
            self.hour, self.split = doc.get("hour"), doc.get("split", {})
