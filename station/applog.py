"""Station log: one JSON object per line, rotated at midnight, 60 days kept. Created only with calling on."""
import json
import logging
import sys
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from . import persist
from .orders import utc_stamp

DAYS_KEPT = 60
RETRY_S = 10.0  # after a failed write of a state


def proven(doc):
    """A copy of a state for the log, without the values that prove nothing (contract section 5), so that no report is
    built on them. stateOfCharge and charging are fixed placeholders. fieldViolation true also means "unknown", and
    activeEmergencyStop NONE does not prove that no E-stop is pressed: both are saved as null. Real stops are the
    agv_hold events."""
    doc = dict(doc)
    if isinstance(doc.get("powerSupply"), dict):
        doc["powerSupply"] = {k: v for k, v in doc["powerSupply"].items() if k not in ("stateOfCharge", "charging")}
    if isinstance(doc.get("safetyState"), dict):
        safety = doc["safetyState"] = dict(doc["safetyState"])
        if safety.get("fieldViolation") is True:
            safety["fieldViolation"] = None
        if safety.get("activeEmergencyStop") == "NONE":
            safety["activeEmergencyStop"] = None
    return doc


class _EventFile(TimedRotatingFileHandler):
    """station.log. A failed write is remembered for the screen, and printed once instead of a traceback per event."""

    ok = True

    def emit(self, record):
        self.failed = False
        super().emit(record)  # calls handleError itself; never raises
        self.ok = not self.failed

    def handleError(self, record):
        self.failed = True
        if self.ok:
            print(f"station.log cannot be written: {sys.exc_info()[1]!r}", file=sys.stderr, flush=True)


class AppLog:
    """A disk that is full or damaged must not stop the station (hardening plan PL4): no write here raises. `ok` is
    False while something is not being logged. Only the start raises OSError, when a file cannot even be opened."""

    def __init__(self, log_dir):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        persist.repair_tail(self.log_dir / "station.log")
        self._handler = _EventFile(
            self.log_dir / "station.log", when="midnight", backupCount=DAYS_KEPT, encoding="utf-8")
        self._handler.setFormatter(logging.Formatter("%(message)s"))
        self._logger = logging.Logger("station")
        self._logger.addHandler(self._handler)
        self._state_day = None
        self._state_file = None
        self._last_states = {}  # serial: (state without its header, when it was saved)
        self._state_retry = None  # when to try again after a failed write

    @property
    def ok(self):
        return self._handler.ok and self._state_retry is None

    def event(self, name, **fields):
        self._logger.info(json.dumps({"t": utc_stamp(datetime.now(timezone.utc)), "event": name, **fields}, default=str))

    def state(self, doc, now):
        """Stores a state that differs from that AGV's last one, ignoring its header, plus one per minute. While the
        disk takes none, it is tried every RETRY_S, and the states in between are not stored."""
        if self._state_retry is not None and now < self._state_retry:
            return
        doc = proven(doc)
        comparable = {k: v for k, v in doc.items() if k not in ("headerId", "timestamp")}
        serial = doc.get("serialNumber")
        last, last_t = self._last_states.get(serial, (None, None))
        if comparable == last and now - last_t < 60:
            return
        try:
            self._write_state(json.dumps(doc) + "\n")
        except OSError as error:
            self._close_state_file()  # opened again at the next try, which also ends a half-written line
            if self._state_retry is None:
                self.event("save_failed", path=str(self.log_dir / "state-*.jsonl"), error=str(error))
            self._state_retry = now + RETRY_S
            return
        self._last_states[serial] = (comparable, now)
        if self._state_retry is not None:
            self._state_retry = None
            self.event("state_log_resumed")

    def _write_state(self, line):
        day = datetime.now().strftime("%Y-%m-%d")
        if day != self._state_day:
            self._close_state_file()
            path = self.log_dir / f"state-{day}.jsonl"
            persist.repair_tail(path)
            self._state_file = open(path, "a", encoding="utf-8", newline="\n")
            self._state_day = day
        self._state_file.write(line)
        self._state_file.flush()

    def flush(self):
        self._handler.flush()

    def _close_state_file(self):
        file, self._state_file, self._state_day = self._state_file, None, None
        try:
            if file:
                file.close()
        except OSError:
            pass  # what it still held is lost; the file itself is closed

    def close(self):
        try:
            self._handler.close()
        except OSError:
            pass
        self._close_state_file()
