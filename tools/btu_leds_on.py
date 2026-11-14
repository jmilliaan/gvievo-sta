"""Turn on every BTU17-24 LED after a 1 minute delay, and turn them off on Ctrl+C.
The LEDs are DO4-DO11 of the module at 192.168.2.53 (config.json): DO4 is BTU17 ... DO11, the last output, is BTU24. Nothing is on DO0 to DO3.

CHANGES PHYSICAL OUTPUTS. PROTOCOL.md: a write needs explicit human approval. The station's approval file covers
192.168.2.10 and .11 only, not this module. If this program is killed without Ctrl+C, the LEDs stay on.

    python3.11 tools/btu_leds_on.py
"""
import socket
import struct
import sys
import time

IP = "192.168.2.53"
CHANNELS = range(4, 12)  # DO4 BTU17 ... DO11 BTU24
DELAY_S = 4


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


def set_all(on):
    """FC05 on each channel, then FC01 to read them back. A new connection each time, since the wait can be long."""
    with socket.create_connection((IP, 502), timeout=1.0) as sock:
        for n, channel in enumerate(CHANNELS, start=1):
            sent, reply = request(sock, n, struct.pack(">BHH", 5, channel, 0xFF00 if on else 0))
            if reply != sent:
                raise ValueError(f"DO{channel}: echo {reply.hex(' ')} differs")
        _, reply = request(sock, 100, struct.pack(">BHH", 1, 0, 12))
        bits = int.from_bytes(reply[9:11], "little")
    print(f"all {'on' if on else 'off'}, read back:", " ".join(f"BTU{13 + c}={(bits >> c) & 1}" for c in CHANNELS))


def main():
    try:
        for left in range(DELAY_S, 0, -1):
            print(f"\rLEDs on in {left:2d} s (Ctrl+C to quit) ", end="", flush=True)
            time.sleep(1)
        print()
    except KeyboardInterrupt:
        print("\nquit before turning on, nothing written")
        return
    try:
        set_all(True)
        print("on. Ctrl+C turns them off.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print()
    finally:
        try:
            set_all(False)
        except Exception as error:
            sys.exit(f"turning off failed: {error!r}. The LEDs may still be on.")


if __name__ == "__main__":
    main()
