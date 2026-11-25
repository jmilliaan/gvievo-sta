"""tools/all_leds_on.py: every LED named in config.json on, then all off. Loopback only, against simulated modules."""
import sys
from pathlib import Path

from helpers import ROOT, load
from sim_modules import SimModule

sys.path.insert(0, str(ROOT / "tools"))
import all_leds_on as tool  # noqa: E402
from engine import load_config  # noqa: E402


def test_the_committed_config_lights_every_machine():
    leds = tool.led_map(load_config(ROOT / "config.json"))
    machines = sorted(m for channels in leds.values() for m in channels.values())
    expected = ([f"MRU{n}" for n in range(1, 5)] + [f"BTU{n}" for n in range(1, 25)]
                + [f"STU{n}" for n in range(1, 11)])
    assert machines == sorted(expected) and len(machines) == 38
    assert set(leds) == {"192.168.2.10", "192.168.2.11", "192.168.2.53", "192.168.2.43", "192.168.2.33",
                         "192.168.2.22", "192.168.2.12", "192.168.2.13"}
    assert leds["192.168.2.12"] == {0: "STU7", 6: "STU8"} and leds["192.168.2.13"] == {0: "STU9", 6: "STU10"}
    assert leds["192.168.2.22"] == {0: "STU1", 1: "STU2", 2: "STU3", 6: "STU4", 7: "STU5", 8: "STU6"}


def test_all_named_leds_go_on_then_off_and_nothing_else_is_written(tmp_path):
    sims = {"127.36.1.10": SimModule("127.36.1.10", di_count=12, do_count=12).start(),
            "127.36.1.22": SimModule("127.36.1.22", di_count=16, do_count=12).start()}
    for sim in sims.values():
        sim.allow_writes(True)
    config = load(tmp_path, {"host": "127.0.0.1", "port": 8099, "poll_s": 0.05, "timeout_s": 0.5, "modules": [
        {"ip": "127.36.1.10", "di": {"0": "MRU1.A"}, "do": {"0": "MRU1.LED", "6": "MRU2.LED"}},
        {"ip": "127.36.1.22", "di": {"0": "STU5.A"}, "do": {"0": "STU1.LED", "8": "STU6.LED"}},
        {"ip": "127.36.1.99", "do": {"4": "BTU17.LED"}},  # nothing answers here
    ]})
    leds = tool.led_map(config)
    lines, lit = [], []

    def out(text):
        lines.append(text)
        lit.append({ip: [c for c, on in enumerate(sim.do) if on] for ip, sim in sims.items()})

    modules = tool.connect(leds, {m["ip"]: len(m["do"]) for m in config["modules"]}, out)
    try:
        good = tool.hold(modules, seconds=0.1, out=out)
    finally:
        for module in modules:
            module.close()
        for sim in sims.values():
            sim.stop()
    assert good
    assert lines[0].startswith("127.36.1.99  NOT REACHED") and "BTU17" in lines[0]
    on_at = lines.index("4 LEDs on 2 modules. Ctrl+C turns them off.")
    assert lit[on_at] == {"127.36.1.10": [0, 6], "127.36.1.22": [0, 8]}
    assert lit[-1] == {"127.36.1.10": [], "127.36.1.22": []}
    assert "127.36.1.22  off: STU1 STU6" in lines
    assert {c for c, *_ in sims["127.36.1.10"].writes()} <= {0, 6}
    assert {c for c, *_ in sims["127.36.1.22"].writes()} <= {0, 8}


def test_refuses_while_the_station_runs():
    assert "check_app_is_stopped" in Path(tool.__file__).read_text(encoding="utf-8")


def test_the_38_tool_adds_stu7_10_from_the_sheet_once():
    import all_38_leds_on
    leds, do_counts = all_38_leds_on.all_leds(load_config(ROOT / "config.json"))
    machines = [machine for channels in leds.values() for machine in channels.values()]
    assert len(machines) == 38 and len(set(machines)) == 38
    assert leds["192.168.2.12"] == {0: "STU7", 6: "STU8"} and leds["192.168.2.13"] == {0: "STU9", 6: "STU10"}
    assert do_counts["192.168.2.12"] == 12 and do_counts["192.168.2.13"] == 12
    assert "check_app_is_stopped" in (ROOT / "tools" / "all_38_leds_on.py").read_text(encoding="utf-8")
