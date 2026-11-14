"""Turns on every LED named in config.json and holds them until Ctrl+C, which turns them all off.

Today that is 34 LEDs on six modules: MRU1-4 (.10, .11), BTU17-24 (.53), BTU9-16 (.43), BTU1-8 (.33) and STU1-6 (.22).
STU7-10 have no LEDs in config.json yet, so they are not touched. Only outputs named NAME.LED are written; every other
output is left alone.

CHANGES PHYSICAL OUTPUTS. PROTOCOL.md: a write needs explicit human approval. Running it is that approval. Refuses
while the station app runs: a module takes one client. A module that does not answer is reported and skipped; the
others still light. If this program is killed without Ctrl+C or closing its window, the LEDs stay on: run it again
and press Ctrl+C.

    python3.11 tools/all_leds_on.py
"""
import argparse
import signal
import socket
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from btu9_16_leds_walk import request  # noqa: E402
from btu_button_log import Refused, check_app_is_stopped  # noqa: E402
from engine import load_config  # noqa: E402
from station.config import LED_RE  # noqa: E402

TIMEOUT_S = 1.0


def led_map(config):
    """{ip: {channel: machine}} for every output named like STU5.LED, in config.json order."""
    leds = {}
    for module in config["modules"]:
        named = {channel: LED_RE.match(name).group(1) for channel, name in enumerate(module["do"])
                 if name and LED_RE.match(name)}
        if named:
            leds[module["ip"]] = named
    return leds


class Module:
    """One module's LED outputs, on its own connection."""

    def __init__(self, ip, channels, do_count, port=502):
        self.ip, self.channels, self.do_count = ip, channels, do_count
        self.sock = socket.create_connection((ip, port), timeout=TIMEOUT_S)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.transaction = 0

    def _next(self):
        self.transaction = (self.transaction + 1) & 0xFFFF
        return self.transaction

    def write(self, channel, on):
        """FC05 on one output. The module echoes the request."""
        sent, reply = request(self.sock, self._next(), struct.pack(">BHH", 5, channel, 0xFF00 if on else 0))
        if reply != sent:
            raise ValueError(f"{self.ip} DO{channel:X}: echo {reply.hex(' ')} differs")

    def read(self):
        """FC01: the outputs as a list of bools."""
        _, reply = request(self.sock, self._next(), struct.pack(">BHH", 1, 0, self.do_count))
        bits = int.from_bytes(reply[9:9 + reply[8]], "little")
        return [bool((bits >> channel) & 1) for channel in range(self.do_count)]

    def set_all(self, on):
        """Writes this module's LEDs, then reads them back. Returns the machines that read back wrong."""
        for channel in self.channels:
            self.write(channel, on)
        outputs = self.read()
        return [machine for channel, machine in self.channels.items() if outputs[channel] != on]

    def close(self):
        self.sock.close()


def switch(modules, on, out):
    """Every module's LEDs on or off. Returns False if anything failed. A failing module does not stop the others."""
    word = "on" if on else "off"
    good = True
    for module in modules:
        names = " ".join(module.channels.values())
        try:
            wrong = module.set_all(on)
        except (OSError, ValueError) as error:
            out(f"{module.ip}  FAILED to switch {word}: {error}   ({names})")
            good = False
            continue
        if wrong:
            out(f"{module.ip}  {word}, but read back wrong: {' '.join(wrong)}")
            good = False
        else:
            out(f"{module.ip}  {word}: {names}")
    return good


def connect(leds, do_counts, out, port=502):
    modules = []
    for ip, channels in leds.items():
        try:
            modules.append(Module(ip, channels, do_counts[ip], port))
        except OSError as error:
            out(f"{ip}  NOT REACHED, skipped: {error}   ({' '.join(channels.values())})")
    return modules


def hold(modules, seconds=None, out=print):
    """All on until Ctrl+C, or for `seconds` (tests). Always ends with them all off. Returns True if all went well."""
    deadline = None if seconds is None else time.monotonic() + seconds
    good = True
    try:
        good = switch(modules, True, out)
        lit = sum(len(m.channels) for m in modules)
        out(f"{lit} LEDs on {len(modules)} modules. Ctrl+C turns them off.")
        while deadline is None or time.monotonic() < deadline:
            time.sleep(0.05 if deadline else 1)
    except KeyboardInterrupt:
        pass
    finally:
        out("")
        good = switch(modules, False, out) and good
    return good


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(ROOT / "config.json"))
    args = parser.parse_args(argv)
    signal.signal(signal.SIGBREAK, _interrupt)  # closing the console window still turns them off
    config = load_config(args.config)
    try:
        check_app_is_stopped(config)
    except Refused as error:
        raise SystemExit(f"Refused, nothing written: {error}") from error
    leds = led_map(config)
    do_counts = {m["ip"]: len(m["do"]) for m in config["modules"]}
    say = lambda text: print(text, flush=True)  # noqa: E731
    modules = connect(leds, do_counts, say)
    try:
        good = hold(modules, out=say) and len(modules) == len(leds)
    finally:
        for module in modules:
            module.close()
    raise SystemExit(0 if good else 1)


if __name__ == "__main__":
    main()
