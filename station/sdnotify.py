"""Tells systemd that the station has started and that station-core still runs (hardening plan H3).

deploy/gvi-station.service has Type=notify and WatchdogSec: systemd restarts the station when alive() has not come for
that long. Run any other way, or on Windows, every call here does nothing.
"""
import os
import socket
import time


class Notifier:
    def __init__(self, env=os.environ, clock=time.monotonic):
        self.address = env.get("NOTIFY_SOCKET", "")
        self.clock = clock
        try:
            self.every_s = int(env.get("WATCHDOG_USEC", "")) / 1e6 / 6  # five may be lost
        except ValueError:
            self.every_s = None
        self.next = None
        self.socket = None
        if self.address and hasattr(socket, "AF_UNIX"):
            self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            self.socket.setblocking(False)  # station-core never waits for systemd
            if self.address.startswith("@"):
                self.address = "\0" + self.address[1:]

    def ready(self):
        return self._send(b"READY=1")

    def alive(self):
        """From station-core after each tick, and from nowhere else: a module that is offline, or a slow page, must
        never look like a dead station."""
        if self.every_s is None or (self.next is not None and self.clock() < self.next):
            return
        if self._send(b"WATCHDOG=1"):
            self.next = self.clock() + self.every_s

    def _send(self, message):
        if self.socket is None:
            return False
        try:
            self.socket.sendto(message, self.address)
            return True
        except OSError:
            return False
