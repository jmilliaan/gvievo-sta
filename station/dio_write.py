"""The only code outside _obsolete-code that can change a physical output.

Imported only when calling.leds.write_enabled is true, or by tools/led_test.py. PROTOCOL.md requires named human
approval before any write to a real module. CoilWriter refuses a non-loopback address unless the approval file exists
and covers those outputs.
"""
import ipaddress
import json
import struct
from pathlib import Path

from engine import _recv_exact

from .config import WriteNotApproved
from .leds import desired
from .mapping import OFF

FC_WRITE_COIL = 5
ALLOWED_CHANNELS = tuple(range(12))  # DO0 to DO11, all 12 outputs (BTU24 is DO11). A CoilWriter narrows this to the module's mapped LEDs
APPROVAL_FILE = "dio_write_approved.json"
# What DIO-WRITE-2 approved in the owner's words. A file with a `channels` key, {ip: [channels]}, replaces this.
DIO_WRITE_2_OUTPUTS = {"192.168.2.10": [0, 6], "192.168.2.11": [0, 6]}
MAX_REASSERTS = 3
MAX_FAILURES = 3

OK, MISMATCH, STOPPED = "ok", "mismatch", "stopped"


def approval_exists(state_dir):
    return (Path(state_dir) / APPROVAL_FILE).exists()


def outputs_approved(ip, channels, state_dir):
    """Loopback is always allowed. A real output needs the approval file, and that file must cover it."""
    if ipaddress.ip_address(ip).is_loopback:
        return True
    if not approval_exists(state_dir):
        return False
    try:
        doc = json.loads((Path(state_dir) / APPROVAL_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    scope = doc.get("channels", DIO_WRITE_2_OUTPUTS) if isinstance(doc, dict) else DIO_WRITE_2_OUTPUTS
    return set(channels) <= set(scope.get(ip, ()))


def write_coil(sock, transaction, channel, on):
    """FC05. CHANGES A PHYSICAL OUTPUT, and it stays changed after the program exits."""
    if channel not in ALLOWED_CHANNELS:
        raise ValueError(f"channel {channel} may not be written")
    request = struct.pack(">HHHBBHH", transaction, 0, 6, 1, FC_WRITE_COIL, channel, 0xFF00 if on else 0)
    sock.sendall(request)
    header = _recv_exact(sock, 7)
    _, _, length, _ = struct.unpack(">HHHB", header)
    if not 1 < length <= 254:
        raise ValueError(f"bad length {length}")
    reply = header + _recv_exact(sock, length - 1)
    if reply != request:
        raise ValueError(f"write echo {reply.hex(' ')} differs from {request.hex(' ')}")


class CoilWriter:
    """One per module, used as its poller's between_cycles hook. Writes run on the poller's own socket."""

    def __init__(self, ip, allowed, state_dir, on_s, off_s, clock, log=None):
        if not outputs_approved(ip, allowed, state_dir):
            raise WriteNotApproved(f"{ip}: writing DO {sorted(allowed)} needs approval in {Path(state_dir) / APPROVAL_FILE}")
        self.ip = ip
        self.allowed = dict(allowed)
        self.on_s = on_s
        self.off_s = off_s
        self.clock = clock
        self.log = log
        self.intents = {channel: OFF for channel in self.allowed}  # replaced by reference, never changed
        self.force = True
        self.last_written = {}
        self.reasserts = {channel: 0 for channel in self.allowed}
        self.status = {channel: OK for channel in self.allowed}
        self.failures = 0
        self.stopped = False
        self.cycles = {channel: 0 for channel in self.allowed}

    # -- from station-core ---------------------------------------------------
    def set_intents(self, intents):
        self.intents = dict(intents)

    def new_session(self):
        """The poller's on_offline: the next good read starts a new session, which forces every LED."""
        self.force = True

    def channel_status(self, channel):
        return STOPPED if self.stopped else self.status[channel]

    # -- the between_cycles hook, on the poller's thread ---------------------
    def __call__(self, sock, transaction, do):
        if self.stopped:
            return transaction
        try:
            return self._cycle(sock, transaction, do)
        except (OSError, ValueError):
            raise
        except Exception as error:
            self._event("writer_stopped", why=repr(error))
            self.stopped = True
            return transaction

    def _cycle(self, sock, transaction, do):
        now = self.clock()
        forced = self.force
        for channel in sorted(self.allowed):
            want = desired(self.intents.get(channel, OFF), now, self.on_s, self.off_s)
            if forced:
                if do[channel] != want:
                    self._event("led_forced", channel=channel, desired=want, read=do[channel])
            elif channel in self.last_written and self.last_written[channel] == want:
                if do[channel] == want:
                    self.reasserts[channel] = 0
                    self.status[channel] = OK
                    continue
                if self.reasserts[channel] >= MAX_REASSERTS:
                    if self.status[channel] != MISMATCH:
                        self.status[channel] = MISMATCH
                        self._event("led_mismatch", channel=channel, desired=want, read=do[channel])
                    continue
                self.reasserts[channel] += 1
            else:
                self.reasserts[channel] = 0
                self.status[channel] = OK
            transaction = (transaction + 1) & 0xFFFF
            if not self._write(sock, transaction, channel, want):
                if self.stopped:
                    return transaction
                continue
        if forced:
            self.force = False
        return transaction

    def _write(self, sock, transaction, channel, on):
        """True when written. A bad echo is counted and does not take the module offline."""
        if channel not in self.allowed:
            raise ValueError(f"{self.ip}: channel {channel} is not a mapped LED")
        try:
            write_coil(sock, transaction, channel, on)
        except ValueError as error:
            self._event("led_write_fail", channel=channel, desired=on, error=str(error))
            self._failed()
            return False
        except OSError as error:
            self._event("led_write_fail", channel=channel, desired=on, error=str(error))
            self._failed()
            raise
        self.failures = 0
        if on and not self.last_written.get(channel, False):
            self.cycles[channel] += 1
        self.last_written[channel] = on
        return True

    def _failed(self):
        self.failures += 1
        if self.failures >= MAX_FAILURES and not self.stopped:
            self.stopped = True
            self._event("writer_stopped", why=f"{self.failures} write failures in a row")

    def _event(self, name, **fields):
        if self.log:
            self.log.event(name, ip=self.ip, **fields)
