"""Walks one lit LED along BTU9-16 and back: BTU9, 10, ... 16, 15, ... 9, 10, ... every second, until Ctrl+C.
Ctrl+C turns them all off. The LEDs are on 192.168.2.43 (config.json, owner's sheet of 2026-11-14):
DO0 BTU9, DO1 BTU10, DO6 BTU11, DO7 BTU12, DO2 BTU13, DO3 BTU14, DO8 BTU15, DO9 BTU16. DO4, DO5, DOA and DOB are
never written.

CHANGES PHYSICAL OUTPUTS. PROTOCOL.md: a write needs explicit human approval. Running it is that approval. Stop the
station app first: it reads .43 too, and a module takes one client. If this program is killed without Ctrl+C,
one LED stays on.

    python3.11 tools/btu9_16_leds_walk.py

BTU1-8 are wired the same way on 192.168.2.33: tools/btu1_8_leds_walk.py runs this tool with their row (use_bank).
"""
import argparse
import socket
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from btu_button_log import Refused, check_app_is_stopped  # noqa: E402
from engine import load_config  # noqa: E402
from station.config import WIRED_LED_CHANNELS, BTU9_16  # noqa: E402

IP = "192.168.2.43"
ROW = BTU9_16  # the row walked. WIRED_LED_CHANNELS is its {machine: output}
STEP_S = 1.0
DO_COUNT = 12


def use_bank(machines, ip, channels):
    """Walk another row's LEDs (BTU1-8 on .33, tools/btu1_8_leds_walk.py). Before Leds() or main()."""
    global ROW, IP, WIRED_LED_CHANNELS
    if set(channels) != set(machines):
        raise ValueError(f"one output per machine: {machines}, {channels}")
    ROW, IP, WIRED_LED_CHANNELS = tuple(machines), ip, dict(channels)


def title():
    return f"{ROW[0]}-{ROW[-1][3:]}"


def bounce(machines=None):
    """One lap there and back, ends not repeated: BTU9 ... BTU16 ... BTU10. Loop it to keep walking."""
    machines = machines or ROW
    return list(machines) + list(machines[-2:0:-1])


def recv_exact(sock, n):
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("module closed the connection")
        data += chunk
    return data


def request(sock, transaction, pdu):
    frame = struct.pack(">HHHB", transaction, 0, len(pdu) + 1, 1) + pdu
    sock.sendall(frame)
    header = recv_exact(sock, 7)
    length = struct.unpack(">H", header[4:6])[0]
    return frame, header + recv_exact(sock, length - 1)


class Leds:
    def __init__(self, ip=None, port=502):
        self.sock = socket.create_connection((ip or IP, port), timeout=1.0)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.transaction = 0

    def _next(self):
        self.transaction = (self.transaction + 1) & 0xFFFF
        return self.transaction

    def write(self, channel, on):
        """FC05 on one output. The module echoes the request."""
        sent, reply = request(self.sock, self._next(), struct.pack(">BHH", 5, channel, 0xFF00 if on else 0))
        if reply[2:] != sent[2:] or reply[:2] != sent[:2]:
            raise ValueError(f"DO{channel:X}: echo {reply.hex(' ')} differs")

    def read(self):
        """FC01: the 12 outputs as a list of bools."""
        _, reply = request(self.sock, self._next(), struct.pack(">BHH", 1, 0, DO_COUNT))
        bits = int.from_bytes(reply[9:11], "little")
        return [bool((bits >> channel) & 1) for channel in range(DO_COUNT)]

    def show(self, machine):
        """Only this machine's LED on, the other seven off. Returns what was read back."""
        lit = WIRED_LED_CHANNELS.get(machine)
        for channel in WIRED_LED_CHANNELS.values():
            if channel != lit:
                self.write(channel, False)
        if lit is not None:
            self.write(lit, True)
        return self.read()

    def close(self):
        self.sock.close()


def check(machine, outputs):
    """'' if only this machine's output is on, else what is wrong."""
    wanted = {WIRED_LED_CHANNELS[machine]} if machine else set()
    on = {channel for channel, value in enumerate(outputs) if value}
    if on == wanted:
        return ""
    return f"read back DO {', '.join(f'{c:X}' for c in sorted(on)) or 'none'} on"


def run(leds, step_s=STEP_S, steps=None, out=print):
    """Walks until Ctrl+C, or for `steps` steps (tests). Always ends with every LED off."""
    order = bounce()
    count = 0
    try:
        while steps is None or count < steps:
            machine = order[count % len(order)]
            problem = check(machine, leds.show(machine))
            out(f"{machine:<6} DO{WIRED_LED_CHANNELS[machine]:X} on" + (f"   MISMATCH: {problem}" if problem else ""))
            count += 1
            time.sleep(step_s)
    except KeyboardInterrupt:
        out("")
    finally:
        problem = check(None, leds.show(None))
        out("all off" + (f", MISMATCH: {problem}" if problem else ""))
    return count


def main(argv=None, description=__doc__):
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(ROOT / "config.json"))
    parser.add_argument("--step", type=float, default=STEP_S, help="seconds per LED")
    args = parser.parse_args(argv)
    try:
        check_app_is_stopped(load_config(args.config))
    except Refused as error:
        raise SystemExit(f"Refused, nothing written: {error}") from error
    leds = Leds()
    print(f"Walking {title()} LEDs on {IP}, {args.step:g} s each. Ctrl+C turns them off.", flush=True)
    try:
        run(leds, args.step, out=lambda text: print(text, flush=True))
    finally:
        leds.close()


if __name__ == "__main__":
    main()
