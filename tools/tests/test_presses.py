"""Press detection is pure: these tests feed it lists and times."""
import pytest

from station.presses import Ambiguous, Press, PressDetector, Samples, Stuck, StuckCleared, TooShort

A, B, C, E, F, G = 0, 1, 2, 3, 4, 5
BUTTONS = {
    0: ("MRU1", "A"), 1: ("MRU1", "B"), 2: ("MRU1", "C"), 3: ("MRU1", "E"), 4: ("MRU1", "F"), 5: ("MRU1", "G"),
    8: ("MRU2", "A"), 9: ("MRU2", "B"), 10: ("MRU2", "C"), 11: ("MRU2", "E"), 12: ("MRU2", "F"), 13: ("MRU2", "G"),
}


class Rig:
    def __init__(self, buttons=BUTTONS, held_warn_s=10.0):
        self.det = PressDetector(buttons, min_on_s=0.08, release_s=0.08, held_warn_s=held_warn_s)
        self.t = 0.0
        self.events = []

    def feed(self, *on, n=1, dt=0.1):
        """n samples, dt apart, with these channels on."""
        for _ in range(n):
            di = [False] * 16
            for channel in on:
                di[channel] = True
            self.t += dt
            self.events += self.det.sample(di, self.t)
        return self

    def of(self, kind):
        return [e for e in self.events if isinstance(e, kind)]


def ready():
    return Rig().feed()  # a first sample with nothing on


def test_rising_edge_held_two_samples_is_one_press():
    rig = ready().feed(A, n=2)
    presses = rig.of(Press)
    assert len(presses) == 1
    assert (presses[0].machine, presses[0].type) == ("MRU1", "A")
    assert presses[0].t_first == pytest.approx(0.2)


def test_single_sample_is_too_short():
    rig = ready().feed(A).feed()
    assert rig.of(Press) == []
    assert len(rig.of(TooShort)) == 1


def test_held_button_presses_once():
    rig = ready().feed(A, n=50)
    assert len(rig.of(Press)) == 1


def test_held_past_warn_sets_stuck_once():
    rig = ready().feed(A, n=120)
    stuck = rig.of(Stuck)
    assert len(stuck) == 1 and stuck[0].machine == "MRU1" and stuck[0].type == "A"
    rig.feed(n=3)
    assert len(rig.of(StuckCleared)) == 1


def test_blocked_past_warn_sets_stuck_once():
    rig = Rig().feed(A, n=120)  # on from the first sample, so never a press
    assert rig.of(Press) == []
    assert len(rig.of(Stuck)) == 1


def test_on_at_start_is_blocked_until_released():
    rig = Rig().feed(A, n=5)
    assert rig.of(Press) == []
    rig.feed(n=2)  # released for two samples, re-armed
    rig.feed(A, n=2)
    assert len(rig.of(Press)) == 1


def test_online_again_with_button_on_makes_no_press():
    rig = ready()
    rig.events += rig.det.offline()
    rig.feed(A, n=5)
    assert rig.of(Press) == []


def test_online_again_with_button_off_makes_no_press():
    rig = ready()
    rig.events += rig.det.offline()
    rig.feed(n=5)
    assert rig.of(Press) == [] and rig.of(TooShort) == []


def test_press_during_outage_is_not_seen():
    rig = ready().feed(A)  # RISING when the link goes
    rig.events += rig.det.offline()
    rig.feed(n=3)
    assert rig.of(Press) == []
    assert rig.of(TooShort) == []


def test_bounce_cannot_make_two_presses():
    rig = ready().feed(A, n=2)
    rig.feed()        # one off-sample does not re-arm
    rig.feed(A, n=2)  # bounces back
    rig.feed()
    rig.feed(A, n=2)
    assert len(rig.of(Press)) == 1


def test_rearm_needs_release_time():
    rig = Rig().feed()
    rig.feed(A, n=2)
    rig.feed(n=1, dt=0.01)        # first off-sample
    rig.feed(n=1, dt=0.01)        # second, only 10 ms later: not yet re-armed
    rig.feed(A, n=2, dt=0.01)
    assert len(rig.of(Press)) == 1
    rig.feed(n=2, dt=0.1)         # far enough apart now
    rig.feed(A, n=2)
    assert len(rig.of(Press)) == 2


def test_on_too_soon_stays_rising():
    rig = Rig().feed()
    rig.feed(A, dt=0.1)
    rig.feed(A, dt=0.01)   # on, but only 10 ms after the first
    assert rig.of(Press) == []
    rig.feed(A, dt=0.1)    # now old enough
    assert len(rig.of(Press)) == 1


def test_two_buttons_one_machine_is_ambiguous():
    rig = ready().feed(A, B, n=3)
    assert rig.of(Press) == []
    ambiguous = rig.of(Ambiguous)
    assert len(ambiguous) >= 1 and ambiguous[0].machine == "MRU1"


def test_ambiguous_needs_release_of_both():
    rig = ready().feed(A, B, n=3)
    rig.feed(A, n=5)     # B released, A still on: A stays blocked
    assert rig.of(Press) == []
    rig.feed(n=2)
    rig.feed(A, n=2)
    assert len(rig.of(Press)) == 1


def test_two_machines_same_sample_are_two_presses():
    rig = ready().feed(A, 8, n=2)
    assert sorted(p.machine for p in rig.of(Press)) == ["MRU1", "MRU2"]


def test_stuck_button_blocks_that_machines_other_buttons():
    rig = ready().feed(A, n=3)      # A pressed and stays on
    assert len(rig.of(Press)) == 1
    rig.feed(A, B, n=3)             # B pressed while A is still on
    assert len(rig.of(Press)) == 1
    assert rig.of(Ambiguous)
    rig.feed(A, 8, n=2)             # the other machine is not affected
    assert [p.machine for p in rig.of(Press)] == ["MRU1", "MRU2"]


@pytest.mark.parametrize("channel", [6, 7, 14, 15])
def test_unassigned_channels_do_nothing(channel):
    rig = ready().feed(channel, n=120)
    assert rig.events == []


@pytest.mark.parametrize("channel,name", sorted(BUTTONS.items()))
def test_every_mapped_channel_gives_its_name(channel, name):
    rig = ready().feed(channel, n=2)
    press = rig.of(Press)[0]
    assert (press.machine, press.type) == name and press.channel == channel


def test_each_rise_logs_press_samples():
    rig = ready().feed(A, n=3).feed(n=2)
    samples = rig.of(Samples)
    assert len(samples) == 1
    assert samples[0].outcome == "press" and samples[0].on_samples == 3
    assert samples[0].rise == rig.of(Press)[0].rise

    rig = ready().feed(A).feed()
    assert rig.of(Samples)[0].outcome == "too_short" and rig.of(Samples)[0].on_samples == 1

    rig = ready().feed(A, B, n=2).feed(n=2)
    assert {s.outcome for s in rig.of(Samples)} == {"ambiguous"} and len(rig.of(Samples)) == 2


def test_offline_closes_an_open_rise_in_press_samples():
    rig = ready().feed(A, n=3)
    rig.events += rig.det.offline()
    assert [s.outcome for s in rig.of(Samples)] == ["press"]
