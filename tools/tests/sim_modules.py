"""Fake remote IO modules on loopback addresses, for tests and for a person at the screen.

Runs a Modbus TCP server on port 502 of each 127.x.x.x address, because
engine.MODBUS_PORT is fixed. Writes are refused unless allow_writes(True): any
function other than FC01 or FC02 is then logged as FORBIDDEN and the connection
dropped. Nothing here can reach a real module.

CLI, for a person: python3 tools/tests/sim_modules.py [--allow-writes]
Then type: press MRU1.A | hold MRU1.A | release MRU1.A | drop 10 | restore 10 | reboot 10 | show | quit
"""
import ipaddress
import socket
import struct
import sys
import threading
import time
from pathlib import Path

DI_COUNT = 16
DO_COUNT = 12


def hard_close(sock):
    """Close so that it is seen at once. On Linux, close() alone does not wake a thread blocked in accept() or recv()
    on the socket: the listener keeps the port (the next bind fails with "Address already in use"), and the other end
    of a connection never sees it go. shutdown() first wakes them. Windows needs no shutdown, and allows it."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # not connected, or already gone
    try:
        sock.close()
    except OSError:
        pass


def _recv_exact(conn, count):
    data = b""
    while len(data) < count:
        chunk = conn.recv(count - len(data))
        if not chunk:
            raise ConnectionError
        data += chunk
    return data


class SimModule:
    def __init__(self, ip, port=502, di_count=DI_COUNT, do_count=DO_COUNT):
        if not ipaddress.ip_address(ip).is_loopback:
            raise ValueError(f"the simulator only runs on loopback, not {ip}")
        self.ip = ip
        self.port = port
        self.di = [False] * di_count
        self.do = [False] * do_count
        self._writes_allowed = False
        self._writes = []
        self._forbidden = []
        self._fail_mode = None
        self._fail_left = 0
        self._stuck = set()
        self._delay = 0.0
        self._listener = None
        self._conns = set()
        self._lock = threading.Lock()
        self.connections_total = 0

    # -- life -------------------------------------------------------------
    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self.ip, self.port))
        except PermissionError as error:
            sock.close()
            raise PermissionError(
                f"cannot bind {self.ip}:{self.port}. On Linux a port below 1024 needs "
                f"net.ipv4.ip_unprivileged_port_start={self.port} or lower (docs/plans/UBUNTU-HANDOVER-PLAN.md, D7)"
            ) from error
        sock.listen(8)
        self._listener = sock
        threading.Thread(target=self._accept, args=(sock,), daemon=True).start()
        return self

    def stop(self):
        self.drop()

    def drop(self):
        """Link loss: the listener and every connection go away."""
        with self._lock:
            listener, self._listener = self._listener, None
            conns, self._conns = self._conns, set()
        if listener:
            hard_close(listener)
        for conn in conns:
            hard_close(conn)

    def restore(self):
        if self._listener is None:
            self.start()

    def reboot(self):
        """Link loss, and the outputs clear, as PROTOCOL.md:55 says they reportedly do."""
        self.drop()
        self.do = [False] * len(self.do)
        self.start()

    # -- inputs and outputs ------------------------------------------------
    def set_di(self, channel, on):
        self.di[channel] = bool(on)

    def press(self, channel, seconds=0.3):
        self.di[channel] = True
        timer = threading.Timer(seconds, self.set_di, args=(channel, False))
        timer.daemon = True
        timer.start()

    def set_do(self, channel, on):
        self.do[channel] = bool(on)

    # -- writes and faults ---------------------------------------------------
    def allow_writes(self, allowed=True):
        self._writes_allowed = allowed

    def writes(self):
        return list(self._writes)

    def forbidden(self):
        return list(self._forbidden)

    def fail_write(self, mode, count=1):
        if mode not in ("bad_echo", "exception", "no_reply"):
            raise ValueError(mode)
        self._fail_mode, self._fail_left = mode, count

    def stuck_coil(self, channel):
        self._stuck.add(channel)

    def cycle_delay(self, seconds):
        self._delay = seconds

    # -- server --------------------------------------------------------------
    def _accept(self, listener):
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self._lock:
                self._conns.add(conn)
                self.connections_total += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            while True:
                head = _recv_exact(conn, 7)
                tid, proto, length, unit = struct.unpack(">HHHB", head)
                pdu = _recv_exact(conn, length - 1)
                if self._delay:
                    time.sleep(self._delay)
                function = pdu[0]
                if function == 1 and not self.do:  # an input-only module has no outputs to read
                    self._forbidden.append((self.ip, (head + pdu).hex(" ")))
                    return
                if function in (1, 2):
                    _, _, count = struct.unpack(">BHH", pdu[:5])
                    bits = (self.di if function == 2 else self.do)[:count]
                    value = sum(1 << i for i, bit in enumerate(bits) if bit)
                    size = (count + 7) // 8
                    body = bytes([function, size]) + value.to_bytes(size, "little")
                    conn.sendall(struct.pack(">HHHB", tid, 0, len(body) + 1, unit) + body)
                elif function == 5 and self._writes_allowed:
                    if not self._write_coil(conn, head, pdu, tid, unit):
                        return
                else:
                    self._forbidden.append((self.ip, (head + pdu).hex(" ")))
                    print("FORBIDDEN", self.ip, pdu.hex(" "), flush=True)
                    return
        except (ConnectionError, OSError, struct.error):
            pass
        finally:
            with self._lock:
                self._conns.discard(conn)
            try:
                conn.close()
            except OSError:
                pass

    def _write_coil(self, conn, head, pdu, tid, unit):
        _, channel, value = struct.unpack(">BHH", pdu[:5])
        on = value == 0xFF00
        self._writes.append((channel, on, (head + pdu).hex(" ")))
        mode = None
        if self._fail_left > 0:
            mode = self._fail_mode
            self._fail_left -= 1
        if mode == "no_reply":
            time.sleep(30)
            return False
        if mode == "exception":
            body = bytes([0x85, 0x01])
            conn.sendall(struct.pack(">HHHB", tid, 0, len(body) + 1, unit) + body)
            return True
        if channel not in self._stuck and channel < len(self.do):
            self.do[channel] = on
        if mode == "bad_echo":
            wrong = struct.pack(">BHH", 5, channel, 0xFF00 if not on else 0)
            conn.sendall(struct.pack(">HHHB", tid, 0, len(wrong) + 1, unit) + wrong)
            return True
        conn.sendall(head + pdu)
        return True


def _cli():
    import json

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # the repo
    import engine

    config = engine.load_config(Path(__file__).parent / "fixtures" / "config_sim.json")
    allow = "--allow-writes" in sys.argv
    sims = {}
    names = {}
    for module in config["modules"]:
        sim = SimModule(module["ip"], di_count=len(module["di"]), do_count=len(module["do"])).start()
        sim.allow_writes(allow)
        sims[module["ip"]] = sim
        for channel, name in enumerate(module["di"]):
            if name:
                names[name] = (sim, channel)
        print("sim", module["ip"], "writes", "allowed" if allow else "FORBIDDEN", flush=True)
    print("press MRU1.A | hold MRU1.A | release MRU1.A | drop 10 | restore 10 | reboot 10 | show | quit", flush=True)
    for line in sys.stdin:
        parts = line.split()
        if not parts:
            continue
        verb, arg = parts[0], parts[1] if len(parts) > 1 else ""
        if verb == "quit":
            break
        if verb == "show":
            for ip, sim in sims.items():
                print(ip, json.dumps({"di_on": [i for i, v in enumerate(sim.di) if v],
                                      "do_on": [i for i, v in enumerate(sim.do) if v]}))
        elif verb in ("press", "hold", "release") and arg in names:
            sim, channel = names[arg]
            {"press": lambda: sim.press(channel, 0.4), "hold": lambda: sim.set_di(channel, True),
             "release": lambda: sim.set_di(channel, False)}[verb]()
        elif verb in ("drop", "restore", "reboot"):
            for ip, sim in sims.items():
                if ip.endswith("." + arg):
                    getattr(sim, verb)()
        else:
            print("?", line.strip())


if __name__ == "__main__":
    _cli()
