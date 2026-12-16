"""Station log: one JSON object per line, rotated at midnight, 60 days kept. Created only with calling on."""
import json
import logging
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from .orders import utc_stamp

DAYS_KEPT = 60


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


class AppLog:
    def __init__(self, log_dir):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._handler = TimedRotatingFileHandler(
            self.log_dir / "station.log", when="midnight", backupCount=DAYS_KEPT, encoding="utf-8")
        self._handler.setFormatter(logging.Formatter("%(message)s"))
        self._logger = logging.Logger("station")
        self._logger.addHandler(self._handler)
        self._state_day = None
        self._state_file = None
        self._last_states = {}  # serial: (state without its header, when it was saved)

    def event(self, name, **fields):
        self._logger.info(json.dumps({"t": utc_stamp(datetime.now(timezone.utc)), "event": name, **fields}, default=str))

    def state(self, doc, now):
        """Stores a state that differs from that AGV's last one, ignoring its header, plus one per minute."""
        doc = proven(doc)
        comparable = {k: v for k, v in doc.items() if k not in ("headerId", "timestamp")}
        serial = doc.get("serialNumber")
        last, last_t = self._last_states.get(serial, (None, None))
        if comparable == last and now - last_t < 60:
            return
        self._last_states[serial] = (comparable, now)
        day = datetime.now().strftime("%Y-%m-%d")
        if day != self._state_day:
            if self._state_file:
                self._state_file.close()
            self._state_file = open(self.log_dir / f"state-{day}.jsonl", "a", encoding="utf-8", newline="\n")
            self._state_day = day
        self._state_file.write(json.dumps(doc) + "\n")
        self._state_file.flush()

    def flush(self):
        self._handler.flush()

    def close(self):
        self._handler.close()
        if self._state_file:
            self._state_file.close()
            self._state_file = None
