"""The BTU button walk log. Loopback only: it runs against simulated 32 DI modules."""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

from helpers import ROOT, load, start_sims, wait_until

sys.path.insert(0, str(ROOT / "tools"))
import btu_button_log as tool  # noqa: E402

BANKS = ((0x00, "BTU17", "BTU21"), (0x10, "BTU18", "BTU22"), (0x08, "BTU19", "BTU23"), (0x18, "BTU20", "BTU24"))


def config_on(tmp_path, n):
    modules = []
    for index in (0, 1):
        names = {f"{start + offset:X}": f"{bank[index]}.{kind}"
                 for start, *bank in BANKS for offset, kind in enumerate(tool.TYPES)}
        modules.append({"ip": f"127.23.{n}.{index + 1}", "di_count": 32, "do_count": 0, "di": names})
    return load(tmp_path, {"host": "127.0.0.1", "port": 8099, "poll_s": 0.05, "timeout_s": 0.5, "modules": modules})


def where(config):
    return {name: (module["ip"], channel) for module in config["modules"]
            for channel, name in enumerate(module["di"]) if name}


def press(name, start=0.0, on_s=0.3, channel=0, ip="192.168.2.51"):
    return tool.Press(ip, channel, name, start, "", on_s)


def walk(names=tool.EXPECTED):
    return [press(name, start=float(i)) for i, name in enumerate(names)]


def test_the_expected_order():
    assert tool.EXPECTED[:7] == ("BTU17.A", "BTU17.B", "BTU17.C", "BTU17.E", "BTU17.F", "BTU17.G", "BTU18.A")
    assert tool.EXPECTED[-1] == "BTU24.G" and len(tool.EXPECTED) == 48


def test_a_full_walk_in_order_passes():
    passed, lines = tool.summary(walk(), [])
    assert passed and "RESULT: PASS" in lines and "Buttons seen: 48 of 48" in lines


def test_a_missing_button_does_not_pass():
    names = [name for name in tool.EXPECTED if name != "BTU20.C"]
    passed, lines = tool.summary(walk(names), [])
    assert not passed and "  BTU20.C" in lines


def test_two_banks_swapped_are_reported():
    # A person at BTU18 whose presses read as BTU19, and the reverse: every button is seen, so only the order shows it.
    swapped = list(tool.EXPECTED)
    swapped[6:12], swapped[12:18] = swapped[12:18], swapped[6:12]
    passed, lines = tool.summary(walk(swapped), [])
    assert not passed and any("expected BTU18.A, got BTU19.A" in line for line in lines)


def test_a_repeat_of_the_same_button_is_harmless():
    names = list(tool.EXPECTED)
    names.insert(3, names[2])
    passed, lines = tool.summary(walk(names), [])
    assert passed and any("Repeat presses" in line for line in lines)


def test_an_unnamed_input_does_not_pass():
    passed, lines = tool.summary([*walk(), press("", start=99.0, channel=7)], [])
    assert not passed and any("DI 7" in line for line in lines)


def test_two_inputs_on_together_do_not_pass():
    presses = walk()
    presses.append(press("", start=0.1, channel=6))
    passed, lines = tool.summary(presses, [])
    assert not passed and any("On at the same time" in line for line in lines)


def test_a_too_short_press_is_not_counted():
    presses = walk()
    presses[0].on_s = 0.01
    passed, lines = tool.summary(presses, [])
    assert not passed and "Buttons seen: 47 of 48" in lines


def test_a_module_outage_does_not_pass():
    passed, lines = tool.summary(walk(), ["192.168.2.51"])
    assert not passed and any("went offline" in line for line in lines)


def test_refuses_a_config_without_every_button(tmp_path):
    config = config_on(tmp_path, 1)
    config["modules"][0]["di"][0] = ""
    with pytest.raises(tool.Refused, match="48"):
        tool.button_modules(config)


def test_the_committed_config_has_all_48_buttons():
    from engine import load_config

    modules = tool.button_modules(load_config(ROOT / "config.json"))
    assert [m["ip"] for m in modules] == ["192.168.2.51", "192.168.2.52"]


def test_a_real_walk_over_modbus_is_saved_and_nothing_is_written(tmp_path):
    config = config_on(tmp_path, 2)
    sims = start_sims(config)
    places = where(config)
    out = tmp_path / "walk.txt"
    done = threading.Event()

    def person():
        for name in tool.EXPECTED:
            ip, channel = places[name]
            sims[ip].press(channel, 0.12)
            time.sleep(0.16)
        time.sleep(0.2)
        done.set()

    result = {}
    worker = threading.Thread(target=lambda: result.update(zip(("passed", "why"), tool.run(
        config, out, seconds=60, poll_s=0.01, quiet=True, should_stop=done.is_set))))
    worker.start()
    wait_until(lambda: out.exists() and "online" in out.read_text(encoding="utf-8"), what="the log to start")
    time.sleep(0.2)
    person()
    worker.join(10)
    text = out.read_text(encoding="utf-8")
    try:
        assert result["passed"], text
        assert "DI 1D BTU20.G ON" in text and "RESULT: PASS" in text and "ended: stopped" in text
        assert all(sim.forbidden() == [] and sim.writes() == [] for sim in sims.values())
    finally:
        for sim in sims.values():
            sim.stop()


def test_a_button_on_at_the_start_is_not_a_press(tmp_path):
    config = config_on(tmp_path, 3)
    sims = start_sims(config)
    ip, channel = where(config)["BTU17.A"]
    sims[ip].set_di(channel, True)
    out = tmp_path / "held.txt"
    try:
        passed, _ = tool.run(config, out, seconds=0.4, poll_s=0.01, quiet=True)
        text = out.read_text(encoding="utf-8")
        assert not passed and "ALREADY ON" in text and "Buttons seen: 0 of 48" in text
    finally:
        for sim in sims.values():
            sim.stop()


def test_stops_at_the_time_limit_and_writes_the_verdict(tmp_path):
    config = config_on(tmp_path, 4)
    out = tmp_path / "limit.txt"  # nothing listens on these addresses
    start = time.monotonic()
    passed, why = tool.run(config, out, seconds=0.3, poll_s=0.01, quiet=True)
    assert why == "time limit" and not passed and time.monotonic() - start < 5
    text = out.read_text(encoding="utf-8")
    assert "RESULT: NOT PASSED" in text and "OFFLINE" in text


def test_ctrl_c_writes_the_verdict(tmp_path):
    config = config_on(tmp_path, 5)
    out = tmp_path / "interrupted.txt"

    def interrupt():
        raise KeyboardInterrupt

    passed, why = tool.run(config, out, seconds=60, poll_s=0.01, quiet=True, should_stop=interrupt)
    assert why == "Ctrl+C" and "ended: Ctrl+C" in out.read_text(encoding="utf-8")


def test_refuses_while_the_app_is_running(tmp_path):
    import socket

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        config = {"host": "127.0.0.1", "port": listener.getsockname()[1]}
        with pytest.raises(tool.Refused, match="Stop the station app"):
            tool.check_app_is_stopped(config)


def test_the_default_limit_is_ten_minutes():
    assert tool.DURATION_S == 600


def test_the_tool_has_no_way_to_write():
    source = Path(tool.__file__).read_text(encoding="utf-8")
    assert "dio_write" not in source and "write_coil" not in source and "FC_READ_OUTPUTS" not in source
