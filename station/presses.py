"""Turns one module's input samples into press events. Pure: no clock, no threads, no I/O.

A channel's states (docs/CODING-PLAN.md section 5.2):
    UNKNOWN  module offline or no sample yet
    BLOCKED  on, but the rise was never seen, or the press was refused
    IDLE     seen off
    RISING   one on-sample seen
    HELD     confirmed press still on
A press needs a seen rise and a second on-sample. A channel re-arms only after two
off-samples at least release_s apart, so a bounce cannot make a second press.
"""
from dataclasses import dataclass

UNKNOWN, BLOCKED, IDLE, RISING, HELD = "UNKNOWN", "BLOCKED", "IDLE", "RISING", "HELD"


@dataclass(frozen=True)
class Press:
    machine: str
    type: str
    channel: int
    t_first: float
    on_time: float
    rise: int


@dataclass(frozen=True)
class TooShort:
    machine: str
    type: str
    channel: int


@dataclass(frozen=True)
class Ambiguous:
    machine: str
    channels: tuple


@dataclass(frozen=True)
class Stuck:
    machine: str
    type: str
    channel: int
    seconds: float


@dataclass(frozen=True)
class StuckCleared:
    machine: str
    type: str
    channel: int


@dataclass(frozen=True)
class Samples:
    machine: str
    channel: int
    on_samples: int
    on_time: float
    outcome: str    # press, too_short, ambiguous
    rise: int


class _Channel:
    __slots__ = ("state", "on_since", "off_since", "stuck", "rise", "t_first", "t_last", "samples", "outcome")

    def __init__(self):
        self.state = UNKNOWN
        self.on_since = None
        self.off_since = None
        self.stuck = False
        self.rise = None        # the open rise, for press_samples
        self.t_first = None
        self.t_last = None
        self.samples = 0
        self.outcome = None


class PressDetector:
    def __init__(self, buttons, min_on_s, release_s, held_warn_s):
        self.buttons = buttons
        self.min_on_s = min_on_s
        self.release_s = release_s
        self.held_warn_s = held_warn_s
        self.channels = {channel: _Channel() for channel in buttons}
        self.siblings = {
            channel: [c for c, (m, _) in buttons.items() if m == machine and c != channel]
            for channel, (machine, _) in buttons.items()
        }
        self._rises = 0

    def sample(self, di, t):
        events = []
        for channel in sorted(self.channels):
            self._step(channel, di[channel], di, t, events)
        return events

    def offline(self):
        """The module went away. Everything is unknown until a new first sample."""
        events = []
        for channel, c in self.channels.items():
            self._close_rise(channel, c, events, default="too_short")
            c.state = UNKNOWN
            c.on_since = c.off_since = None
            if c.stuck:
                self._clear_stuck(channel, c, events)
        return events

    # -- one channel, one sample ---------------------------------------------
    def _step(self, channel, on, di, t, events):
        c = self.channels[channel]
        if c.state == UNKNOWN:
            c.state = BLOCKED if on else IDLE
            c.on_since = t if on else None
        elif c.state == IDLE:
            if on:
                self._rises += 1
                c.state = RISING
                c.rise, c.t_first, c.t_last, c.samples, c.outcome = self._rises, t, t, 1, None
                c.on_since, c.off_since = t, None
        elif c.state == RISING:
            if on:
                c.samples += 1
                c.t_last = t
                if t - c.t_first >= self.min_on_s:
                    self._confirm(channel, c, di, t, events)
            else:
                machine, kind = self.buttons[channel]
                events.append(TooShort(machine, kind, channel))
                self._close_rise(channel, c, events, default="too_short")
                c.state = IDLE
                c.on_since = None
        else:  # BLOCKED or HELD
            self._held(channel, c, on, t, events)

    def _held(self, channel, c, on, t, events):
        if on:
            c.off_since = None
            if c.rise is not None:
                c.samples += 1
                c.t_last = t
            if not c.stuck and c.on_since is not None and t - c.on_since >= self.held_warn_s:
                c.stuck = True
                machine, kind = self.buttons[channel]
                events.append(Stuck(machine, kind, channel, t - c.on_since))
            return
        self._close_rise(channel, c, events, default="press")
        if c.off_since is None:
            c.off_since = t
        elif t - c.off_since >= self.release_s:
            c.state = IDLE
            c.on_since = c.off_since = None
            if c.stuck:
                self._clear_stuck(channel, c, events)

    def _confirm(self, channel, c, di, t, events):
        machine, kind = self.buttons[channel]
        others_on = [o for o in self.siblings[channel] if di[o]]
        if not others_on:
            c.state = HELD
            c.outcome = "press"
            events.append(Press(machine, kind, channel, c.t_first, t - c.t_first, c.rise))
            return
        involved = tuple(sorted([channel, *others_on]))
        events.append(Ambiguous(machine, involved))
        for other in involved:
            o = self.channels[other]
            o.state = BLOCKED
            o.off_since = None
            if o.on_since is None:
                o.on_since = t
            if o.rise is not None and o.outcome is None:
                o.outcome = "ambiguous"

    # -- bookkeeping ---------------------------------------------------------
    def _close_rise(self, channel, c, events, default):
        if c.rise is None:
            return
        machine, _ = self.buttons[channel]
        events.append(Samples(machine, channel, c.samples, c.t_last - c.t_first, c.outcome or default, c.rise))
        c.rise = None

    def _clear_stuck(self, channel, c, events):
        c.stuck = False
        machine, kind = self.buttons[channel]
        events.append(StuckCleared(machine, kind, channel))
