"""Read-only IO poller for CK-TP5163 modules over Modbus TCP.

Only FC01 (read outputs) and FC02 (read inputs) are implemented, so this code
cannot change a module. Each module has its own thread, so one that is offline
and timing out never delays the others.
"""
import json
import socket
import struct
import threading
import time

MODBUS_PORT = 502
DI_COUNT = 16
DO_COUNT = 12
FC_READ_OUTPUTS = 1
FC_READ_INPUTS = 2
RETRY_S = 1.0


def load_config(path):
    """Load the JSON config and turn each module's channel names into full lists."""
    with open(path, encoding="utf-8") as file:
        config = json.load(file)
    ips = [module["ip"] for module in config["modules"]]
    if len(set(ips)) != len(ips):
        raise ValueError(f"duplicate module IP in {path}")
    for module in config["modules"]:
        module["di"] = _channel_names(module, "di", DI_COUNT)
        module["do"] = _channel_names(module, "do", DO_COUNT)
    return config


def _channel_names(module, kind, count):
    """{"0": "MRU1.A", "A": "MRU2.C"} -> a list of `count` names, indexed by channel."""
    names = [""] * count
    for key, name in module.get(kind, {}).items():
        channel = int(key, 16)
        if channel >= count:
            raise ValueError(f"{module['ip']}: {kind} channel {key} is out of range")
        names[channel] = name
    return names


def _recv_exact(sock, count):
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionError("module closed the connection")
        data += chunk
    return data


def read_bits(sock, transaction, function, count):
    """Send one FC01 or FC02 read from address 0. The first channel is index 0."""
    request = struct.pack(">HHHBBHH", transaction, 0, 6, 1, function, 0, count)
    sock.sendall(request)
    header = _recv_exact(sock, 7)
    reply_transaction, _, length, _ = struct.unpack(">HHHB", header)
    if length < 2:
        raise ValueError(f"bad reply length {length}")
    reply = _recv_exact(sock, length - 1)
    if reply_transaction != transaction:
        raise ValueError(f"reply is for transaction {reply_transaction}, expected {transaction}")
    if reply[0] != function:
        raise ValueError(f"module replied {reply.hex(' ')} to FC{function:02d}")
    expected_bytes = (count + 7) // 8
    if len(reply) != 2 + expected_bytes or reply[1] != expected_bytes:
        raise ValueError(f"unexpected FC{function:02d} reply {reply.hex(' ')}")
    return [bool(reply[2 + i // 8] >> (i % 8) & 1) for i in range(count)]


class ModulePoller(threading.Thread):
    """Keeps one connection to a module open and holds its latest IO state.

    While a module is offline its `di` and `do` are None, never the last values,
    so a dead link can't be mistaken for signals that are off.
    """

    def __init__(self, ip, poll_s, timeout_s):
        super().__init__(name=f"poll-{ip}", daemon=True)
        self.ip = ip
        self.poll_s = poll_s
        self.timeout_s = timeout_s
        self.state = {"online": False, "di": None, "do": None, "error": "connecting"}

    def run(self):
        while True:
            try:
                self._poll_until_failure()
            except (OSError, ValueError) as error:
                if self.state["online"]:
                    print(f"{self.ip} offline: {error}\n", end="", flush=True)
                self.state = {"online": False, "di": None, "do": None, "error": str(error)}
            time.sleep(RETRY_S)

    def _poll_until_failure(self):
        address = (self.ip, MODBUS_PORT)
        with socket.create_connection(address, timeout=self.timeout_s) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            transaction = 0
            while True:
                transaction = (transaction + 1) & 0xFFFF
                di = read_bits(sock, transaction, FC_READ_INPUTS, DI_COUNT)
                transaction = (transaction + 1) & 0xFFFF
                do = read_bits(sock, transaction, FC_READ_OUTPUTS, DO_COUNT)
                if not self.state["online"]:
                    print(f"{self.ip} online\n", end="", flush=True)
                self.state = {"online": True, "di": di, "do": do, "error": None}
                time.sleep(self.poll_s)


class Engine:
    """Polls every configured module."""

    def __init__(self, config):
        self.modules = config["modules"]
        self.pollers = [
            ModulePoller(module["ip"], config["poll_s"], config["timeout_s"])
            for module in self.modules
        ]

    def start(self):
        for poller in self.pollers:
            poller.start()

    def snapshot(self):
        """Names and the latest state of every module, ready to send as JSON."""
        return {
            "modules": [
                {
                    "ip": module["ip"],
                    "di_names": module["di"],
                    "do_names": module["do"],
                    **poller.state,
                }
                for module, poller in zip(self.modules, self.pollers)
            ]
        }
