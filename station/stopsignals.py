"""Turns the ways a program is stopped into Ctrl+C, so its clean exit still runs: the LEDs go off, a verdict is written.

Ctrl+C is SIGINT, which Python already raises as KeyboardInterrupt. The others:
- Windows: SIGBREAK, from Ctrl+Break or closing the console window.
- Linux: SIGTERM, from `kill` or `systemctl stop`, and SIGHUP, from closing the terminal or a dropped SSH session.
A killed process (SIGKILL, a power cut) cannot be caught, and then an output stays as it was (PROTOCOL.md section 2).
Standard library only, so the tools can use it without anything else from the station.
"""
import os
import signal


def _stop(signum, frame):
    if signum == getattr(signal, "SIGHUP", None):
        _detach_terminal()
    raise KeyboardInterrupt


def _detach_terminal():
    """The terminal has gone, so a print during the clean exit would fail and could cut it short. Print to nowhere."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
        os.close(devnull)
    except OSError:
        pass


def on_stop_signals():
    """Call once, from the main thread, before anything is switched on."""
    names = ("SIGBREAK",) if hasattr(signal, "SIGBREAK") else ("SIGTERM", "SIGHUP")
    for name in names:
        signal.signal(getattr(signal, name), _stop)
