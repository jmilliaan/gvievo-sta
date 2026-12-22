"""Hardening plan H3: a station whose core has died or hangs does not stay up as if it were running."""
import json
import re
import shutil
import socket
import subprocess
import sys
import textwrap
import time

import pytest

from helpers import ROOT, load, raw_config, start_sims, wait_until
from station.sdnotify import Notifier
from test_leds import MRU1_CH, _start_app, saved_call

linux = pytest.mark.skipif(sys.platform == "win32", reason="systemd is Linux only")
# The fault is put in from outside: the station itself has no way to be told to die.
FAULT = """
import station.core as core, time, pathlib
real = core.Station._tick
def tick(self, now):
    if pathlib.Path({flag!r}).exists():
        {what}
    return real(self, now)
core.Station._tick = tick
"""
DIE, HANG = "raise RuntimeError('deliberate')", "time.sleep(1000)"


def events(tmp_path):
    path = tmp_path / "logs" / "station.log"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_a_dead_core_ends_the_process_with_the_leds_off(tmp_path):
    doc = raw_config(tmp_path, leds=True)
    config = load(tmp_path, doc)
    sims = start_sims(config, allow_writes=True)
    sim = sims[config["modules"][0]["ip"]]
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "calls.json").write_text(json.dumps(saved_call()), encoding="utf-8")
    process = _start_app(tmp_path, doc, extra=FAULT.format(flag=str(tmp_path / "flag"), what=DIE))
    try:
        wait_until(lambda: sim.do[MRU1_CH] is True, what="the LED on")
        (tmp_path / "flag").touch()
        assert process.wait(10) == 1  # systemd: Restart=on-failure
        assert sim.do[MRU1_CH] is False
        seen = events(tmp_path)
        assert [e["event"] for e in seen][-2:] == ["core_died", "exit"] and seen[-1]["leds"] == "off"
        saved = json.loads((tmp_path / "state" / "calls.json").read_text(encoding="utf-8"))
        assert [c["machine"] for c in saved["calls"]] == ["MRU1"]
    finally:
        if process.poll() is None:
            process.kill()
        process.stdout.close()
        for item in sims.values():
            item.stop()


def test_a_dead_core_ends_the_process_with_every_module_offline(tmp_path):
    """The LEDs cannot be confirmed off. That must not keep it alive."""
    process = _start_app(tmp_path, raw_config(tmp_path, leds=True), extra=FAULT.format(flag=str(tmp_path), what=DIE))
    try:
        assert process.wait(10) == 1
        assert events(tmp_path)[-1]["leds"] == "not confirmed"
    finally:
        if process.poll() is None:
            process.kill()
        process.stdout.close()


@pytest.fixture
def notify(tmp_path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(str(tmp_path / "n"))
        server.settimeout(0.2)

        def received():
            try:
                return server.recv(100)
            except TimeoutError:
                return None
        yield str(tmp_path / "n"), received


@linux
def test_the_notifier(notify):
    address, received = notify
    now = [0.0]
    notifier = Notifier({"NOTIFY_SOCKET": address, "WATCHDOG_USEC": "30000000"}, clock=lambda: now[0])
    notifier.ready()
    assert received() == b"READY=1"
    for _ in range(100):  # 10 s of ticks
        notifier.alive()
        now[0] += 0.1
    assert [received() for _ in range(3)] == [b"WATCHDOG=1", b"WATCHDOG=1", None]


@linux
@pytest.mark.parametrize("env", [{}, {"NOTIFY_SOCKET": "/nowhere/x", "WATCHDOG_USEC": "1"}, {"NOTIFY_SOCKET": ""},
                                 {"WATCHDOG_USEC": "x"}])
def test_the_notifier_never_raises(env):
    notifier = Notifier(env)
    notifier.ready()
    notifier.alive()


# -- with a real systemd: a user service, nothing of the installed one is touched --------------------------------------
def systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)


def user_systemd():
    return bool(shutil.which("systemctl")) and systemctl("is-system-running").stdout.strip() in ("running", "degraded")


@pytest.fixture
def service(tmp_path):
    """The station as a service with the settings of deploy/gvi-station.service, but quicker."""
    if not user_systemd():
        pytest.skip("no systemd for this user")
    name = f"gvi-station-test-{tmp_path.name.replace('_', '-')}"
    settings = dict(re.findall(r"^(Type|NotifyAccess|WatchdogSec|Restart|StartLimitIntervalSec|StartLimitBurst)=(.*)$",
                               (ROOT / "deploy" / "gvi-station.service").read_text(encoding="utf-8"), re.M))
    assert settings == {"Type": "notify", "NotifyAccess": "main", "WatchdogSec": "30", "Restart": "on-failure",
                        "StartLimitIntervalSec": "300", "StartLimitBurst": "5"}
    settings.update(WatchdogSec="2", RestartSec="0.1")

    def start(fault):
        doc = raw_config(tmp_path)
        doc["port"] = 0
        (tmp_path / "app.json").write_text(json.dumps(doc), encoding="utf-8")
        run = tmp_path / "run.py"
        run.write_text(textwrap.dedent(f"""
            import sys
            sys.path.insert(0, {str(ROOT)!r})
            sys.argv = ['app.py', {str(tmp_path / 'app.json')!r}]
            """) + fault + "\nimport app\napp.main()\n", encoding="utf-8")
        done = subprocess.run(["systemd-run", "--user", f"--unit={name}", *(f"--property={k}={v}" for k, v in settings.items()),
                               sys.executable, "-u", str(run)], capture_output=True, text=True, timeout=20)
        assert done.returncode == 0, done.stderr  # with Type=notify this waits for READY=1
        return lambda prop: systemctl("show", name, "-p", prop, "--value").stdout.strip()

    yield start
    systemctl("stop", name)
    systemctl("reset-failed", name)


@linux
def test_systemd_leaves_a_working_station_alone(service):
    show = service("")
    time.sleep(5)  # both modules are offline all this time: no reason to restart
    assert (show("ActiveState"), show("NRestarts")) == ("active", "0")


@linux
@pytest.mark.parametrize("what", [DIE, HANG], ids=["dies", "hangs"])
def test_systemd_starts_a_dead_or_hung_station_again(service, tmp_path, what):
    flag = tmp_path / "flag"
    show = service(FAULT.format(flag=str(flag), what=what))
    flag.touch()
    wait_until(lambda: show("NRestarts") != "0", timeout=20, step=0.2, what="the restart")
    flag.unlink()
    restarts = lambda: sum(e["event"] == "start" for e in events(tmp_path))
    wait_until(lambda: show("ActiveState") == "active" and restarts() >= 2, timeout=20, step=0.2, what="a working station")
    before = show("NRestarts")
    time.sleep(3)
    assert (show("ActiveState"), show("NRestarts")) == ("active", before)


@linux
def test_systemd_gives_up_on_a_station_that_dies_at_every_start(service, tmp_path):
    flag = tmp_path / "flag"
    show = service(FAULT.format(flag=str(flag), what=DIE))
    flag.touch()
    wait_until(lambda: show("ActiveState") == "failed", timeout=50, step=0.2, what="systemd to give up")
    # The first dies on the core's thread, the others in the first tick, before it is started.
    assert sum(e["event"] == "start" for e in events(tmp_path)) == 5
