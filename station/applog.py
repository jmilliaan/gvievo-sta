"""Station log: one JSON object per line, rotated at midnight, 60 days kept. Created only with calling on."""
import json
import logging
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from .orders import utc_stamp

DAYS_KEPT = 60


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
        self._last_state = None
        self._last_state_t = None

    def event(self, name, **fields):
        self._logger.info(json.dumps({"t": utc_stamp(datetime.now(timezone.utc)), "event": name, **fields}, default=str))

    def state(self, doc, now):
        """Stores a state that differs from the last one, ignoring its header, plus one per minute."""
        comparable = {k: v for k, v in doc.items() if k not in ("headerId", "timestamp")}
        if comparable == self._last_state and self._last_state_t is not None and now - self._last_state_t < 60:
            return
        self._last_state, self._last_state_t = comparable, now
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
