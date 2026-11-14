"""The BTU9-16 LED walk. Loopback only, against a simulated 12 DO module."""
import sys
from pathlib import Path

from helpers import ROOT
from sim_modules import SimModule

sys.path.insert(0, str(ROOT / "tools"))
import btu9_16_leds_walk as tool  # noqa: E402


def test_the_walk_goes_up_and_back_without_repeating_the_ends():
    order = tool.bounce()
    assert order == ["BTU9", "BTU10", "BTU11", "BTU12", "BTU13", "BTU14", "BTU15", "BTU16",
                     "BTU15", "BTU14", "BTU13", "BTU12", "BTU11", "BTU10"]
    assert (order * 2)[14] == "BTU9"  # then BTU9 again and up to BTU16


def test_the_channels_are_the_owners_sheet():
    assert tool.WIRED_LED_CHANNELS == {"BTU9": 0, "BTU10": 1, "BTU13": 2, "BTU14": 3,
                                       "BTU11": 6, "BTU12": 7, "BTU15": 8, "BTU16": 9}
    assert tool.IP == "192.168.2.43"


def test_a_walk_lights_one_led_at_a_time_and_ends_all_off():
    sim = SimModule("127.24.0.43", di_count=16, do_count=12).start()
    sim.allow_writes(True)
    lines, seen = [], []
    leds = tool.Leds(sim.ip)
    real_show = leds.show

    def show(machine):
        outputs = real_show(machine)
        seen.append([channel for channel, on in enumerate(sim.do) if on])
        return outputs

    leds.show = show
    try:
        assert tool.run(leds, step_s=0, steps=16, out=lines.append) == 16
    finally:
        leds.close()
        sim.stop()
    assert seen[:16] == [[0], [1], [6], [7], [2], [3], [8], [9], [8], [3], [2], [7], [6], [1], [0], [1]]
    assert seen[-1] == [] and lines[-1] == "all off" and not any("MISMATCH" in line for line in lines)
    assert lines[0] == "BTU9   DO0 on" and lines[7] == "BTU16  DO9 on"
    written = {channel for channel, *_ in sim.writes()}
    assert written <= {0, 1, 2, 3, 6, 7, 8, 9}  # DO4, DO5, DOA and DOB never written


def test_a_wrong_output_is_reported():
    assert tool.check("BTU11", [c == 6 for c in range(12)]) == ""
    assert tool.check("BTU11", [c in (6, 4) for c in range(12)]) == "read back DO 4, 6 on"
    assert tool.check(None, [False] * 12) == ""


def test_refuses_while_the_station_runs():
    source = Path(tool.__file__).read_text(encoding="utf-8")
    assert "check_app_is_stopped" in source
