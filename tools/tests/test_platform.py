"""The station runs on Ubuntu since the handover (docs/plans/UBUNTU-HANDOVER-PLAN.md), and still on Windows."""
import signal
import subprocess
import sys
import textwrap

import pytest

from helpers import ROOT
from station.core import AlreadyRunning, acquire_lock

WINDOWS_ONLY = ("signal.SIGBREAK", "import msvcrt", "CTRL_BREAK_EVENT", "CREATE_NEW_PROCESS_GROUP")
# Where a Windows-only name may appear: behind a platform check, and only here.
ALLOWED = {"station/stopsignals.py", "station/core.py", "tools/tests/test_leds.py", "tools/tests/test_platform.py"}


def test_windows_only_calls_stay_behind_a_platform_check():
    found = []
    for path in sorted(ROOT.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if relative.split("/")[0] in ("_obsolete-code", "gvievo-01", "VDA5050") or relative in ALLOWED:
            continue
        text = path.read_text(encoding="utf-8")
        found += [f"{relative}: {name}" for name in WINDOWS_ONLY if name in text]
    assert not found, "use station.stopsignals.on_stop_signals or a platform check: " + ", ".join(found)


def test_the_lock_refuses_a_second_holder_and_frees_when_the_process_ends(tmp_path):
    code = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(ROOT)!r})
        from station.core import acquire_lock
        lock = acquire_lock({str(tmp_path)!r})
        print("held", flush=True)
        time.sleep(60)
    """)
    holder = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(AlreadyRunning):
            acquire_lock(tmp_path)
    finally:
        holder.kill()  # killed, not stopped: the kernel must still drop the lock
        holder.wait(10)
        holder.stdout.close()
    acquire_lock(tmp_path).close()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_a_stop_signal_runs_the_clean_exit(tmp_path, name):
    code = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(ROOT)!r})
        from station.stopsignals import on_stop_signals
        on_stop_signals()
        print("ready", flush=True)
        try:
            time.sleep(60)
        except KeyboardInterrupt:
            with open(sys.argv[1], "w") as file:
                file.write("clean exit")
    """)
    marker = tmp_path / "stopped.txt"
    process = subprocess.Popen([sys.executable, "-c", code, str(marker)], stdout=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == "ready"
        process.send_signal(getattr(signal, name))
        process.wait(10)
        assert marker.read_text() == "clean exit"
    finally:
        if process.poll() is None:
            process.kill()
        process.stdout.close()
