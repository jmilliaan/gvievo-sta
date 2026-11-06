"""Atomic JSON save and careful load. A crash leaves the old file or the new one, never half of one."""
import json
import os
import time
from datetime import datetime
from pathlib import Path

ATTEMPTS = 5
RETRY_S = 0.1


def save_json(path, data):
    """Write beside the target, fsync, then replace. Raises OSError if it still fails after retries."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, indent=1)
        file.flush()
        os.fsync(file.fileno())
    for attempt in range(ATTEMPTS):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:  # a virus scanner or an editor holds the file
            if attempt == ATTEMPTS - 1:
                raise
            time.sleep(RETRY_S)


def load_json(path, parse):
    """(parsed value, None); (None, None) when there is no file; (None, problem) when it was unreadable,
    in which case the file has been kept aside under a calls.bad-<time>.json style name."""
    path = Path(path)
    leftover = path.with_name(path.name + ".tmp")
    if leftover.exists():
        leftover.unlink()
    if not path.exists():
        return None, None
    try:
        return parse(json.loads(path.read_text(encoding="utf-8"))), None
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        aside = path.with_name(f"{path.stem}.bad-{stamp}{path.suffix}")
        os.replace(path, aside)
        return None, f"{path.name} could not be read ({error}); kept as {aside.name}"
