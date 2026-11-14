"""The BTU9-16 button walk: learn mode and check mode. Loopback only, against simulated 32 DI modules."""
import sys
import threading
import time
from pathlib import Path

import pytest

from helpers import ROOT, load, wait_until
from sim_modules import SimModule

sys.path.insert(0, str(ROOT / "tools"))
import btu9_16_button_log as tool  # noqa: E402
import btu_button_log as row17  # noqa: E402

# A made-up wiring, deliberately not the BTU17-24 one, so that learning has to find it: BTU9-12 on the first module,
# BTU13-16 on the second, each BTU on 6 inputs from a bank start, with one gap as on the real BTU19.
STARTS = (0x00, 0x10, 0x08, 0x18)
GAPPED = (0, 1, 2, 3, 5, 6)


def layout(ips):
    places = {}
    for index, machine in enumerate(tool.ROW):
        ip = ips[index // 4]
        start = STARTS[index % 4]
        offsets = GAPPED if machine == "BTU11" else range(6)
        for kind, offset in zip(tool.TYPES, offsets):
            places[f"{machine}.{kind}"] = (ip, start + offset)
    return places


def sims_on(n):
    ips = (f"127.31.{n}.1", f"127.31.{n}.2")
    return ips, {ip: SimModule(ip, di_count=32, do_count=0).start() for ip in ips}


def config_without(tmp_path):
    return load(tmp_path, {"host": "127.0.0.1", "port": 8099, "poll_s": 0.05, "timeout_s": 0.5,
                           "modules": [{"ip": "127.31.0.9", "di": {"0": "MRU1.A"}}]})


def config_with(tmp_path, ips):
    modules = [{"ip": block["ip"], "di_count": 32, "do_count": 0, "di": block["di"]}
               for block in tool.config_blocks({spot: name for name, spot in layout(ips).items()}, ips)]
    return load(tmp_path, {"host": "127.0.0.1", "port": 8099, "poll_s": 0.05, "timeout_s": 0.5, "modules": modules})


def walk_in_background(config, out, ips, person, learn=True, seconds=60, modules=2):
    result = {}
    worker = threading.Thread(target=lambda: result.update(zip(("passed", "why"), tool.run(
        config, out, seconds=seconds, poll_s=0.01, quiet=True, ips=ips, learn=learn))))
    worker.start()
    wait_until(lambda: out.exists() and out.read_text(encoding="utf-8").count("online") == modules,
               what=f"{modules} modules online")
    time.sleep(0.1)
    person()
    worker.join(15)
    return result, out.read_text(encoding="utf-8")


def press_all(sims, places, names=tool.EXPECTED):
    for name in names:
        ip, channel = places[name]
        sims[ip].press(channel, 0.12)
        time.sleep(0.16)


def stop(sims):
    for sim in sims.values():
        sim.stop()


def test_the_expected_order_is_btu9_to_btu16():
    assert tool.EXPECTED[:7] == ("BTU9.A", "BTU9.B", "BTU9.C", "BTU9.E", "BTU9.F", "BTU9.G", "BTU10.A")
    assert tool.EXPECTED[-1] == "BTU16.G" and len(tool.EXPECTED) == 48
    assert tool.MODULES == ("192.168.2.41", "192.168.2.42")


def test_the_two_rows_are_separate():
    assert set(tool.EXPECTED).isdisjoint(row17.EXPECTED)
    assert row17.EXPECTED[0] == "BTU17.A" and row17.EXPECTED[-1] == "BTU24.G"


def test_learns_the_wiring_from_one_walk(tmp_path):
    ips, sims = sims_on(1)
    places = layout(ips)
    try:
        result, text = walk_in_background(config_without(tmp_path), tmp_path / "learn.txt", ips,
                                          lambda: press_all(sims, places))
        assert result == {"passed": True, "why": "all buttons seen"}, text
        assert "LEARN mode" in text and "RESULT: PASS" in text and "Paste into config.json" in text
        assert '"7": "BTU9.F"' not in text and '"5": "BTU9.G"' in text  # BTU9 is on 0 to 5
        assert '"E": "BTU11.G"' in text and '"C": "BTU11.E"' not in text  # BTU11 skips 0x0C, as wired
        assert '{"ip": "127.31.1.2", "di_count": 32, "do_count": 0, "di": {"0": "BTU13.A"' in text
        assert all(sim.forbidden() == [] and sim.writes() == [] for sim in sims.values())
    finally:
        stop(sims)


def test_what_is_learned_loads_as_config_and_then_checks(tmp_path):
    ips, sims = sims_on(2)
    places = layout(ips)
    config = config_with(tmp_path, ips)
    assert tool.plan_modules(config, ips)[0] == "CONFIG"
    try:
        result, text = walk_in_background(config, tmp_path / "check.txt", ips, lambda: press_all(sims, places),
                                          learn=False)
        assert result["passed"], text
        assert "CONFIG mode" in text and "Paste into" not in text and "DI 1C BTU12.F ON" in text
    finally:
        stop(sims)


def test_check_mode_catches_two_machines_swapped(tmp_path):
    ips, sims = sims_on(3)
    places = layout(ips)
    order = list(tool.EXPECTED)
    order[6:12], order[12:18] = order[12:18], order[6:12]  # the person walked BTU11 before BTU10
    try:
        result, text = walk_in_background(config_with(tmp_path, ips), tmp_path / "swap.txt", ips,
                                          lambda: press_all(sims, places, order), learn=False)
        assert not result["passed"] and "Out of order or wrong button" in text
    finally:
        stop(sims)


def test_one_button_on_two_inputs_does_not_pass_learning(tmp_path):
    ips, sims = sims_on(4)
    places = layout(ips)

    def person():
        ip, channel = places["BTU9.A"]
        sims[ip].set_di(channel, True)
        sims[ip].set_di(31, True)  # a wiring fault: the same press shows on a second input
        time.sleep(0.15)
        sims[ip].set_di(channel, False)
        sims[ip].set_di(31, False)
        time.sleep(0.15)

    try:
        config = config_without(tmp_path)
        result = {}
        worker = threading.Thread(target=lambda: result.update(zip(("passed", "why"), tool.run(
            config, tmp_path / "double.txt", seconds=2, poll_s=0.01, quiet=True, ips=ips, learn=True))))
        worker.start()
        wait_until(lambda: (tmp_path / "double.txt").exists()
                   and (tmp_path / "double.txt").read_text(encoding="utf-8").count("online") == 2, what="both")
        person()
        worker.join(10)
        text = (tmp_path / "double.txt").read_text(encoding="utf-8")
        assert not result["passed"] and "On at the same time" in text and "do not paste this" in text
    finally:
        stop(sims)


def test_a_config_naming_only_some_buttons_is_refused(tmp_path):
    ips = ("127.31.5.1", "127.31.5.2")
    config = config_with(tmp_path, ips)
    config["modules"][0]["di"][0] = ""
    with pytest.raises(tool.Refused, match="not all 48"):
        tool.plan_modules(config, ips)


def test_the_committed_config_holds_the_sheet_so_it_checks_the_config():
    from engine import load_config

    mode, counts, names = tool.plan_modules(load_config(ROOT / "config.json"))
    assert mode == "CONFIG" and counts == {"192.168.2.41": 32, "192.168.2.42": 32}
    # The sheet, except BTU11.G: the walk of 2026-11-13 found it on DI 16, not 15 (owner: "move it", 2026-11-14)
    expected = tool.sheet()
    del expected[("192.168.2.41", 0x15)]
    expected[("192.168.2.41", 0x16)] = "BTU11.G"
    assert names == expected


def test_with_no_btu9_16_in_the_config_it_checks_the_sheet(tmp_path):
    mode, counts, names = tool.plan_modules(config_without(tmp_path))
    assert mode == "SHEET" and counts == {"192.168.2.41": 32, "192.168.2.42": 32} and names == tool.sheet()


def test_the_sheet_of_2026_11_13():
    names = tool.sheet()
    on41 = {f"{channel:X}": name for (ip, channel), name in names.items() if ip == "192.168.2.41"}
    on42 = {f"{channel:X}": name for (ip, channel), name in names.items() if ip == "192.168.2.42"}
    assert [on41[key] for key in ("0", "5", "8", "D", "10", "15", "18", "1D")] == [
        "BTU9.A", "BTU9.G", "BTU10.A", "BTU10.G", "BTU11.A", "BTU11.G", "BTU12.A", "BTU12.G"]
    assert [on42[key] for key in ("0", "8", "10", "18", "1D")] == [
        "BTU13.A", "BTU14.A", "BTU15.A", "BTU16.A", "BTU16.G"]
    assert not {"6", "7", "E", "F", "16", "17", "1E", "1F"} & set(on41) and len(on41) == len(on42) == 24


def test_a_walk_on_the_sheet_wiring_passes_and_prints_the_config(tmp_path):
    ips, sims = sims_on(6)
    places = {name: spot for spot, name in tool.sheet(ips).items()}
    try:
        result, text = walk_in_background(config_without(tmp_path), tmp_path / "sheet.txt", ips,
                                          lambda: press_all(sims, places), learn=False)
        assert result == {"passed": True, "why": "all buttons seen"}, text
        assert "SHEET mode" in text and "Paste into config.json" in text and '"1D": "BTU12.G"' in text
    finally:
        stop(sims)


def test_a_walk_off_the_sheet_wiring_does_not_pass(tmp_path):
    ips, sims = sims_on(7)
    places = layout(ips)  # BTU11 skips an input here, which the sheet does not
    try:
        result, text = walk_in_background(config_without(tmp_path), tmp_path / "off.txt", ips,
                                          lambda: press_all(sims, places), learn=False, seconds=12)
        assert not result["passed"] and "do not paste" in text, text
    finally:
        stop(sims)


def test_config_blocks_use_hex_keys_in_channel_order():
    names = {("192.168.2.41", 0x1A): "BTU10.C", ("192.168.2.41", 2): "BTU9.C", ("192.168.2.42", 0): "BTU13.A"}
    assert tool.config_blocks(names, tool.MODULES) == [
        {"ip": "192.168.2.41", "di_count": 32, "do_count": 0, "di": {"2": "BTU9.C", "1A": "BTU10.C"}},
        {"ip": "192.168.2.42", "di_count": 32, "do_count": 0, "di": {"0": "BTU13.A"}},
    ]


def test_the_tool_has_no_way_to_write():
    source = Path(tool.__file__).read_text(encoding="utf-8")
    assert "dio_write" not in source and "write_coil" not in source and "FC_READ_OUTPUTS" not in source
    assert "192.168.2.43" not in [ip for ip in tool.MODULES]


# -- BTU14 and BTU16 only (tools/btu14_16_button_log.py) --------------------------
@pytest.fixture
def only_14_16():
    tool.use_row(("BTU14", "BTU16"), "btu14-16-buttons")
    yield
    tool.use_row(tool.FULL_ROW, "btu9-16-buttons")


def test_the_btu14_16_tool_walks_twelve_buttons_on_42(only_14_16):
    from engine import load_config

    assert tool.EXPECTED == tuple(f"BTU{n}.{k}" for n in (14, 16) for k in tool.TYPES)
    mode, counts, names = tool.plan_modules(load_config(ROOT / "config.json"))
    assert mode == "CONFIG" and counts == {"192.168.2.42": 32} and len(names) == 12
    assert names[("192.168.2.42", 0x08)] == "BTU14.A" and names[("192.168.2.42", 0x1D)] == "BTU16.G"


def test_a_btu14_16_walk_passes_and_ignores_the_other_machines(tmp_path, only_14_16):
    ips, sims = sims_on(8)
    tool.use_row(tool.FULL_ROW, "btu9-16-buttons")
    config, places = config_with(tmp_path, ips), layout(ips)
    tool.use_row(("BTU14", "BTU16"), "btu14-16-buttons")
    try:
        result, text = walk_in_background(config, tmp_path / "two.txt", ips,
                                          lambda: press_all(sims, places, tool.EXPECTED), learn=False, modules=1)
        assert result == {"passed": True, "why": "all buttons seen"}, text
        assert "BTU14 and BTU16 button walk, CONFIG mode" in text and "Buttons seen: 12 of 12" in text
        assert "BTU9 " not in text.split("RESULT")[1]
    finally:
        stop(sims)


def test_use_row_refuses_a_machine_outside_btu9_16(only_14_16):
    with pytest.raises(ValueError, match="BTU17"):
        tool.use_row(("BTU14", "BTU17"), "x")
