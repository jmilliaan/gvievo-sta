"""Hold DO0 and DO6 high on both CK-TP5163 modules until Ctrl+C or exit."""
import signal
import socket
import time

MODULES = ["192.168.2.10", "192.168.2.11"]
CHANNELS = [0, 6]
PORT = 502
REPEAT_S = 1.0  # re-send, so a module that rebooted comes back on


def write_coils(ip, on):
    """Modbus TCP FC05: set every channel in CHANNELS on one module."""
    value = b"\xff\x00" if on else b"\x00\x00"
    with socket.create_connection((ip, PORT), timeout=1) as sock:
        for channel in CHANNELS:
            request = bytes([0, channel, 0, 0, 0, 6, 1, 5, 0, channel]) + value
            sock.sendall(request)
            if sock.recv(256) != request:  # a good reply echoes the request
                raise OSError(f"{ip} refused DO{channel}")


def all_off():
    for ip in MODULES:
        try:
            write_coils(ip, False)
            print(f"{ip} off")
        except OSError as e:
            print(f"{ip} NOT turned off, it may still be high: {e}")


def stop(*_):
    raise KeyboardInterrupt


signal.signal(signal.SIGTERM, stop)
if hasattr(signal, "SIGBREAK"):  # Windows: terminal window closed
    signal.signal(signal.SIGBREAK, stop)

try:
    print(f"DO{CHANNELS} high on {MODULES}. Ctrl+C to stop.")
    while True:
        for ip in MODULES:
            write_coils(ip, True)
        time.sleep(REPEAT_S)
except KeyboardInterrupt:
    pass
except OSError as e:
    print(f"Stopping: {e}")
finally:
    all_off()
