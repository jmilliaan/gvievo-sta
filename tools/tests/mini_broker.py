"""A small MQTT 3.1.1 broker for tests, on loopback only, so real paho clients can run with no Mosquitto.

It covers what this system uses: password login, QoS 0 and 1, retained messages, wildcards, last will,
keepalive and client takeover. It holds nothing across a restart, like `persistence false`. It does not prove
anything about Mosquitto's own configuration: the ACL tests need the real broker and skip without it.
"""
import socket
import struct
import threading
from dataclasses import dataclass


def hard_close(sock):
    """shutdown() first, so a thread blocked in accept() or recv() wakes on Linux too (as in sim_modules.hard_close)."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def topic_matches(pattern, topic):
    pattern_parts, topic_parts = pattern.split("/"), topic.split("/")
    for index, part in enumerate(pattern_parts):
        if part == "#":
            return True
        if index >= len(topic_parts) or (part != "+" and part != topic_parts[index]):
            return False
    return len(pattern_parts) == len(topic_parts)


def _encode_length(length):
    out = bytearray()
    while True:
        length, digit = length >> 7, length & 0x7F
        out.append(digit | (0x80 if length else 0))
        if not length:
            return bytes(out)


def _string(text):
    return struct.pack(">H", len(text)) + text


@dataclass
class Published:
    client: str
    topic: str
    payload: bytes
    qos: int
    retain: bool


class _Session:
    def __init__(self, broker, conn):
        self.broker = broker
        self.conn = conn
        self.client_id = ""
        self.subscriptions = {}
        self.will = None
        self.send_lock = threading.Lock()
        self.next_mid = 1
        self.closed = False

    def send(self, packet_type, body=b""):
        with self.send_lock:
            self.conn.sendall(bytes([packet_type]) + _encode_length(len(body)) + body)

    def deliver(self, topic, payload, qos, retain):
        flags = 0x30 | (qos << 1) | (1 if retain else 0)
        body = _string(topic.encode())
        if qos:
            self.next_mid = self.next_mid % 65535 + 1
            body += struct.pack(">H", self.next_mid)
        self.send(flags, body + payload)

    def _read_exact(self, count):
        data = b""
        while len(data) < count:
            chunk = self.conn.recv(count - len(data))
            if not chunk:
                raise ConnectionError("closed")
            data += chunk
        return data

    def _read_packet(self):
        first = self._read_exact(1)[0]
        multiplier, length = 1, 0
        while True:
            digit = self._read_exact(1)[0]
            length += (digit & 0x7F) * multiplier
            multiplier *= 128
            if not digit & 0x80:
                break
        return first, self._read_exact(length) if length else b""

    def run(self):
        orderly = False
        try:
            first, body = self._read_packet()
            if first >> 4 != 1 or not self._connect(body):
                return
            while True:
                first, body = self._read_packet()
                kind = first >> 4
                if kind == 3:
                    self._publish(first, body)
                elif kind == 8:
                    self._subscribe(body)
                elif kind == 12:
                    self.send(0xD0)
                elif kind == 14:
                    orderly = True
                    return
        except (OSError, ConnectionError, TimeoutError):
            pass
        finally:
            self.close(send_will=not orderly)

    def close(self, send_will):
        with self.broker.lock:
            if self.closed:
                return
            self.closed = True
            if self.broker.sessions.get(self.client_id) is self:
                del self.broker.sessions[self.client_id]
        hard_close(self.conn)
        if send_will and self.will and not self.broker.stopping:
            self.broker.route(self.client_id, *self.will)

    def _connect(self, body):
        name_length = struct.unpack(">H", body[:2])[0]
        pos = 2 + name_length + 1
        flags = body[pos]
        pos += 1
        keepalive = struct.unpack(">H", body[pos:pos + 2])[0]
        pos += 2

        def field():
            nonlocal pos
            length = struct.unpack(">H", body[pos:pos + 2])[0]
            pos += 2
            value = body[pos:pos + length]
            pos += length
            return value

        self.client_id = field().decode()
        if flags & 0x04:
            topic = field().decode()
            self.will = (topic, field(), (flags >> 3) & 3, bool(flags & 0x20))
        username = field().decode() if flags & 0x80 else None
        password = field().decode() if flags & 0x40 else None
        if self.broker.users.get(username) != password or username is None:
            self.send(0x20, bytes([0, 4]))  # bad user name or password
            self.will = None
            return False
        if keepalive:
            self.conn.settimeout(keepalive * 1.5)
        with self.broker.lock:
            old = self.broker.sessions.get(self.client_id)
            self.broker.sessions[self.client_id] = self
        if old:
            old.close(send_will=True)
        self.send(0x20, bytes([0, 0]))
        return True

    def _publish(self, first, body):
        qos = (first >> 1) & 3
        retain = bool(first & 1)
        length = struct.unpack(">H", body[:2])[0]
        topic = body[2:2 + length].decode()
        pos = 2 + length
        mid = None
        if qos:
            mid = body[pos:pos + 2]
            pos += 2
        self.broker.route(self.client_id, topic, body[pos:], qos, retain)
        if qos == 1:
            self.send(0x40, mid)

    def _subscribe(self, body):
        mid, pos = body[:2], 2
        codes = bytearray()
        filters = []
        while pos < len(body):
            length = struct.unpack(">H", body[pos:pos + 2])[0]
            pos += 2
            pattern = body[pos:pos + length].decode()
            pos += length
            qos = body[pos]
            pos += 1
            self.subscriptions[pattern] = qos
            filters.append((pattern, qos))
            codes.append(qos)
        self.send(0x90, mid + bytes(codes))
        for topic, payload, retained_qos in self.broker.retained_copy():
            for pattern, qos in filters:
                if topic_matches(pattern, topic):
                    self.deliver(topic, payload, min(qos, retained_qos), True)
                    break


class MiniBroker:
    def __init__(self, port, users, host="127.0.0.1"):
        self.host = host
        self.port = port
        self.users = users
        self.lock = threading.Lock()
        self.sessions = {}
        self.retained = {}
        self.published = []
        self.listener = None
        self.stopping = False

    def start(self):
        self.stopping = False
        self.retained = {}
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.host, self.port))
        listener.listen()
        if not self.port:
            self.port = listener.getsockname()[1]
        self.listener = listener
        threading.Thread(target=self._accept, args=(listener,), daemon=True).start()
        return self

    def stop(self):
        """As a broker restart would be: everyone cut off, wills not sent, retained messages gone."""
        self.stopping = True
        if self.listener:
            hard_close(self.listener)
            self.listener = None
        for session in list(self.sessions.values()):
            session.close(send_will=False)

    def _accept(self, listener):
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=_Session(self, conn).run, daemon=True).start()

    def retained_copy(self):
        with self.lock:
            return [(topic, payload, qos) for topic, (payload, qos) in self.retained.items()]

    def route(self, client, topic, payload, qos, retain):
        with self.lock:
            self.published.append(Published(client, topic, payload, qos, retain))
            if retain:
                if payload:
                    self.retained[topic] = (payload, qos)
                else:
                    self.retained.pop(topic, None)
            sessions = list(self.sessions.values())
        for session in sessions:
            matched = [q for pattern, q in session.subscriptions.items() if topic_matches(pattern, topic)]
            if matched:
                try:
                    session.deliver(topic, payload, min(max(matched), qos), False)
                except OSError:
                    pass

    def messages(self, suffix):
        with self.lock:
            return [p for p in self.published if p.topic.endswith(suffix)]
