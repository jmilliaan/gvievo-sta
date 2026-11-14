"""A broker for tests: real Mosquitto when installed, else tests/mini_broker.py.

`Broker.real` says which. Tests of Mosquitto's own ACL skip without it, and print that they did.
"""
import itertools
import json
import shutil
import socket
import subprocess
import time
from pathlib import Path

from mini_broker import MiniBroker

PASSWORD = "s3cret-test-pw"
USERS = {"station": PASSWORD, "agv1": PASSWORD, "watch": PASSWORD}
HERE = Path(__file__).resolve().parent
_MOSQUITTO_DIR = Path("C:/Program Files/mosquitto")
_ports = itertools.count(18831)


def find_mosquitto():
    exe = _MOSQUITTO_DIR / "mosquitto.exe"
    return exe if exe.exists() else shutil.which("mosquitto")


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class _Mosquitto:
    """Never run yet: this PC has no Mosquitto. It is the first thing to check after the S3 install."""
    real = True

    def __init__(self, tmp_path, exe):
        self.exe = Path(exe)
        self.port = _free_port()
        self.tmp_path = tmp_path
        self.process = None
        passwd, acl = tmp_path / "passwd", tmp_path / "acl"
        passwd.write_text("".join(f"{user}:{password}\n" for user, password in USERS.items()), encoding="utf-8")
        subprocess.run([str(self.exe.with_name("mosquitto_passwd.exe")), "-U", str(passwd)], check=True)
        shutil.copy(HERE.parents[1] / "broker" / "acl.example", acl)
        conf = (HERE / "fixtures" / "mosquitto_test.conf").read_text(encoding="utf-8").format(
            passwd=passwd.as_posix(), acl=acl.as_posix()).replace("listener 18830", f"listener {self.port}")
        self.conf = tmp_path / "mosquitto.conf"
        self.conf.write_text(conf, encoding="utf-8")

    def start(self):
        self.process = subprocess.Popen([str(self.exe), "-c", str(self.conf)], stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", self.port)) == 0:
                    return self
            time.sleep(0.05)
        raise AssertionError("mosquitto did not start")

    def stop(self):
        if self.process:
            self.process.terminate()
            self.process.wait(5)
            self.process = None


class _Mini(MiniBroker):
    real = False


def make_broker(tmp_path):
    exe = find_mosquitto()
    if exe:
        return _Mosquitto(tmp_path, exe).start()
    return _Mini(_free_port(), USERS).start()


def credentials_file(tmp_path, username="station", password=PASSWORD):
    path = tmp_path / f"creds-{username}.json"
    path.write_text(json.dumps({"username": username, "password": password}), encoding="utf-8")
    return path
