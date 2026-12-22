"""Atomic JSON save and careful load. A crash leaves the old file or the new one, never half of one."""
import json
import os
import time
from datetime import datetime
from pathlib import Path

ATTEMPTS = 5
RETRY_S = 0.1


def save_json(path, data):
    """Write beside the target, fsync, replace, then fsync the folder. Raises OSError if it still fails after retries.
    Without the last step a power cut could still undo the replace, seconds after this returned."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, indent=1)
        file.flush()
        os.fsync(file.fileno())
    for attempt in range(ATTEMPTS):
        try:
            os.replace(temporary, path)
            break
        except PermissionError:  # a virus scanner or an editor holds the file
            if attempt == ATTEMPTS - 1:
                raise
            time.sleep(RETRY_S)
    if os.name != "nt":  # Windows cannot open a folder
        folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)


def repair_tail(path):
    """Before adding lines to a log or CSV file. A power cut can leave its end as NUL bytes or half a line, and the next
    line would then be glued to it. Drops the NULs and ends the half line. Raises OSError, but not for a missing file."""
    try:
        file = open(path, "r+b")
    except FileNotFoundError:
        return
    with file:
        before = os.fstat(file.fileno())
        size = end = file.seek(0, os.SEEK_END)
        last = b""
        while end and not last:
            start = max(0, end - 4096)
            file.seek(start)
            kept = file.read(end - start).rstrip(b"\0")
            end, last = start + len(kept), kept[-1:]
        if end == size and last in (b"", b"\n"):
            return
        file.truncate(end)
        if last not in (b"", b"\n"):
            file.seek(end)
            file.write(b"\n")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))  # the log's midnight rotation goes by this time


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
