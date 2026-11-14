"""S7: tools/first_write.py on the simulator. Loopback only: it has never been run against a real module here."""
import json
import socket

import pytest

import first_write
from helpers import ROOT, load, raw_config, start_sims
from station import config as sc
from station.core import AlreadyRunning, acquire_lock

ORDER = ["MRU1", "MRU2", "MRU3", "MRU4"]


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Bench:
    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        doc = raw_config(tmp_path)
        doc["port"] = free_port()
        self.config = load(tmp_path, doc)
        self.sims = start_sims(self.config, allow_writes=True)
        self.first = self.sims[self.config["modules"][0]["ip"]]
        self.second = self.sims[self.config["modules"][1]["ip"]]
        self.said = []

    def run(self, machines=("MRU1",), ask=None):
        return first_write.run(self.config, list(machines), ask=ask or person(), say=self.said.append, hold_s=0.01,
                               app_dir=ROOT)

    def writes(self):
        return [(c, on) for c, on, _ in self.first.writes()]

    def log(self):
        path = self.tmp_path / "logs" / "first_write.log"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def close(self):
        for sim in self.sims.values():
            sim.stop()


def person(seen="y"):
    """Types whatever name the prompt asks for, and answers the 'did it light' question."""
    def ask(prompt):
        if "Type y or n" in prompt:
            return seen
        return prompt.split("Type ")[1].split(" to switch")[0]
    return ask


@pytest.fixture
def bench(tmp_path):
    instance = Bench(tmp_path)
    yield instance
    instance.close()


def test_one_output_goes_on_then_off_once(bench):
    results = bench.run()
    assert bench.writes() == [(0, True), (0, False)]
    assert results[0]["passed"] and results[0]["problems"] == []
    assert bench.first.do[0] is False and bench.first.forbidden() == []
    assert bench.log()[0]["machine"] == "MRU1" and bench.log()[0]["passed"] is True


def test_the_frames_match_protocol_md(bench):
    bench.run(["MRU2"])
    frames = [frame.split()[2:] for _, _, frame in bench.first.writes()]  # the first two bytes are the transaction
    assert frames[0] == "00 00 00 06 01 05 00 06 ff 00".split()
    assert frames[1] == "00 00 00 06 01 05 00 06 00 00".split()


@pytest.mark.parametrize("channel", [0, 6])
@pytest.mark.parametrize("on", [True, False])
def test_the_frames_equal_the_ones_do_on_py_lit_the_real_leds_with(channel, on):
    """_obsolete-code/do_on.py is the owner's proven script. Its frame is copied here, because importing it would run it."""
    from station.dio_write import write_coil

    value = b"\xff\x00" if on else b"\x00\x00"
    proven = bytes([0, channel, 0, 0, 0, 6, 1, 5, 0, channel]) + value
    left, right = socket.socketpair()
    left.settimeout(1)
    right.settimeout(1)
    right.sendall(proven)  # the echo is ready before the request goes out
    write_coil(left, channel, channel, on)  # do_on.py uses the channel as its transaction number
    assert right.recv(64) == proven
    left.close()
    right.close()


def test_all_four_only_touch_the_mapped_channels_in_order(bench):
    results = bench.run(ORDER)
    assert [r["machine"] for r in results] == ORDER and all(r["passed"] for r in results)
    assert bench.writes() == [(0, True), (0, False), (6, True), (6, False)]
    assert [(c, on) for c, on, _ in bench.second.writes()] == [(0, True), (0, False), (6, True), (6, False)]


def test_committed_config_maps_exactly_the_four_leds():
    config = first_write.load_config(ROOT / "config.json")
    assert first_write.led_outputs(config) == {
        "MRU1": ("192.168.2.10", 0), "MRU2": ("192.168.2.10", 6),
        "MRU3": ("192.168.2.11", 0), "MRU4": ("192.168.2.11", 6)}


def test_a_wrong_answer_writes_nothing(bench):
    results = bench.run(ask=lambda prompt: "yes")
    assert results == [] and bench.writes() == []


def test_refuses_while_the_app_is_running(bench):
    with socket.socket() as app:
        app.bind(("127.0.0.1", bench.config["port"]))
        app.listen()
        with pytest.raises(first_write.Refused, match="Stop the app"):
            bench.run()
    assert bench.writes() == []


def test_refuses_while_the_lock_is_held(bench):
    lock = acquire_lock(bench.tmp_path / "state")
    try:
        with pytest.raises(AlreadyRunning):
            bench.run()
    finally:
        lock.close()
    assert bench.writes() == []


def test_refuses_with_open_calls(bench):
    state = bench.tmp_path / "state"
    state.mkdir()
    (state / "calls.json").write_text(json.dumps({"calls": [{"seq": 1}]}), encoding="utf-8")
    with pytest.raises(first_write.Refused, match="open call"):
        bench.run()
    assert bench.writes() == []


def test_refuses_a_config_with_another_output(bench):
    bench.config["modules"][0]["do"][1] = "MRU1.LED"
    with pytest.raises(first_write.Refused, match="DO1"):
        bench.run()
    assert bench.writes() == []


@pytest.mark.parametrize("channel", [0, 6])
def test_refuses_when_a_mapped_output_is_already_on(bench, channel):
    bench.first.set_do(channel, True)
    with pytest.raises(first_write.Refused, match="already on"):
        bench.run()
    assert bench.writes() == [] and bench.first.do[channel] is True


def test_an_unmapped_output_on_is_noted_and_never_touched(bench):
    bench.first.set_do(3, True)
    assert bench.run()[0]["passed"]
    assert bench.first.do[3] is True and {c for c, _ in bench.writes()} == {0}
    assert any("DO3 is on" in line for line in bench.said)


def test_person_not_seeing_it_fails_stops_and_turns_it_off(bench):
    results = bench.run(ORDER, ask=person(seen="n"))
    assert len(results) == 1 and not results[0]["passed"]
    assert bench.first.do[0] is False and bench.second.writes() == []


def test_stuck_output_fails_and_warns(bench):
    bench.first.stuck_coil(0)
    results = bench.run(ORDER)
    assert len(results) == 1 and not results[0]["passed"]
    assert "read back off after the on write" in results[0]["problems"]
    assert results[0]["off_read_back"] is True  # stuck off reads off


def test_output_stuck_on_says_it_may_still_be_on(bench):
    bench.first.set_do(1, False)
    real_write = first_write.write_coil

    def keeps_on(sock, transaction, channel, on):
        real_write(sock, transaction, channel, True)

    first_write.write_coil = keeps_on
    try:
        results = bench.run()
    finally:
        first_write.write_coil = real_write
    assert results[0]["off_read_back"] is False
    assert any("MAY STILL BE ON" in line for line in bench.said)


def test_another_output_changing_fails(bench):
    real_write = first_write.write_coil

    def also_changes_another(sock, transaction, channel, on):
        real_write(sock, transaction, channel, on)
        bench.first.set_do(1, on)

    first_write.write_coil = also_changes_another
    try:
        results = bench.run()
    finally:
        first_write.write_coil = real_write
    assert not results[0]["passed"] and "another output changed: DO1" in results[0]["problems"]


@pytest.mark.parametrize("mode", ["bad_echo", "exception"])
def test_a_bad_reply_fails_and_still_turns_it_off(bench, mode):
    bench.first.fail_write(mode, 1)
    results = bench.run(ORDER)
    assert len(results) == 1 and not results[0]["passed"] and results[0]["off_read_back"] is True
    assert bench.first.do[0] is False and bench.second.writes() == []


def test_no_reply_reconnects_and_turns_it_off(bench):
    bench.first.fail_write("no_reply", 1)
    results = bench.run()
    assert not results[0]["passed"] and results[0]["off_read_back"] is True
    assert bench.first.do[0] is False and bench.first.connections_total == 2


def test_ctrl_c_during_the_hold_turns_it_off(bench):
    def interrupted(prompt):
        if "Type y or n" in prompt:
            assert bench.first.do[0] is True
            raise KeyboardInterrupt
        return person()(prompt)

    with pytest.raises(KeyboardInterrupt):
        bench.run(ask=interrupted)
    assert bench.first.do[0] is False


def test_lock_is_released_afterwards(bench):
    bench.run()
    acquire_lock(bench.tmp_path / "state").close()


def test_it_does_not_need_or_create_the_approval_file(bench):
    bench.run()
    assert not (bench.tmp_path / "state" / "dio_write_approved.json").exists()
    assert sc.WriteNotApproved  # the app's own guard is separate, and still applies from W4 on


def test_cli_refuses_a_machine_that_does_not_exist():
    with pytest.raises(SystemExit):
        first_write.main(["MRU9"])
