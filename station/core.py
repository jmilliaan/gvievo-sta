"""station-core: the one thread that owns calls and dispatch. Everything else talks to it through a queue."""
import json
import queue
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from . import calls as c
from . import contract, dispatch, leds, orders, persist
from . import traffic as tr
from .applog import AppLog
from .calls import CallList, CannotCancel, UnknownBanner, UnknownCall
from .config import BTU9_16, TYPES, calls_switched_on
from .mapping import LED_BY_STATE, map_state, refs
from .presses import Ambiguous, Press, PressDetector, Samples, Stuck, StuckCleared, TooShort
from .records import Records

TICK_S = 0.05
SAVE_RETRY_S = 10.0
CYCLE_LOG_S = 60.0
AMBIGUOUS_SHOWN_S = 10.0
TOO_LATE_SHOWN_S = 30.0
NOT_SERVED_SHOWN_S = 30.0
DROPPED_LOG_S = 3600.0
COMMAND_WAIT_S = 2.0
LED_OFF_WAIT_S = 2.0
LED_CYCLES_SAVE_S = 60.0
CORE_DEAD_S = 2.0


class AlreadyRunning(RuntimeError):
    pass


def acquire_lock(state_dir):
    """Exclusive until this process ends, however it ends. Keep the returned file open.

    The kernel drops the lock when the process ends, even when it is killed: flock on Linux, msvcrt on Windows.
    """
    folder = Path(state_dir)
    folder.mkdir(parents=True, exist_ok=True)
    handle = open(folder / "station.lock", "a+b")
    handle.seek(0)
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        handle.close()
        raise AlreadyRunning(f"another station is running on {folder}") from error
    return handle


class _ModuleHooks:
    """Runs on a module's poller thread. Only logs and puts events on the core queue."""

    def __init__(self, station, ip, buttons, led_channels, writer):
        self.station = station
        self.ip = ip
        cc = station.cc
        self.detector = PressDetector(buttons, cc.min_on_s, cc.release_s, cc.held_warn_s)
        self.led_channels = led_channels
        self.writer = writer
        self.online = False
        self.window_start = None
        self.last_t = None
        self.cycles = []
        self.unmapped = set()

    def on_sample(self, di, do, t):
        if not self.online:
            self.online = True
            self.station.log.event("module_online", ip=self.ip)
        for event in self.detector.sample(di, t):
            self.station.put(event)
        self._unmapped_outputs(do)
        self._cycle_time(t)

    def on_offline(self):
        was_online, self.online = self.online, False
        self.window_start = self.last_t = None
        self.cycles = []
        if self.writer:
            self.writer.new_session()
        for event in self.detector.offline():
            self.station.put(event)
        if was_online:
            self.station.put(("module_offline", self.ip))

    def _unmapped_outputs(self, do):
        on_now = {channel for channel, on in enumerate(do) if on and channel not in self.led_channels}
        if on_now != self.unmapped:
            for channel in sorted(on_now - self.unmapped):
                self.station.log.event("unmapped_do_on", ip=self.ip, channel=channel)
            self.unmapped = on_now
            self.station.put(("unmapped", self.ip, sorted(on_now)))

    def _cycle_time(self, t):
        if self.last_t is not None:
            self.cycles.append(t - self.last_t)
        self.last_t = t
        if self.window_start is None:
            self.window_start = t
        elif t - self.window_start >= CYCLE_LOG_S and self.cycles:
            self.station.log.event("cycle_time", ip=self.ip, last=self.cycles[-1],
                                   min=min(self.cycles), max=max(self.cycles))
            self.window_start = t
            self.cycles = []


class Station:
    def __init__(self, config, cc, *, clock=time.monotonic, wall=None, link_factory=None, local_now=datetime.now):
        self.config = config
        self.cc = cc
        self.clock = clock
        self.wall = wall or (lambda: datetime.now().isoformat(timespec="seconds"))
        self.local_now = local_now
        self.engine = None
        self.queue = queue.Queue()
        self.thread = None
        self.stopping = threading.Event()
        # Set by app.py (hardening plan H3). on_tick: called after each tick. on_death: ends the process when the core
        # has died, so that systemd starts it again from the saved state. Without it the page says "dead".
        self.on_tick = None
        self.on_death = None
        cc.state_dir.mkdir(parents=True, exist_ok=True)
        self.log = AppLog(cc.log_dir)
        self.calls_path = cc.state_dir / "calls.json"
        self.cycles_path = cc.state_dir / "led_cycles.json"
        ran_before = self.calls_path.exists()
        self.calls, problem = persist.load_json(self.calls_path, CallList.from_dict)
        self.calls = self.calls or CallList()
        self.traffic_path = cc.state_dir / "traffic.json"
        saved_traffic, traffic_problem = persist.load_json(self.traffic_path, tr.Traffic.parse_saved)
        self.save_ok = True
        self.next_save_retry = None
        self.traffic_save_ok = True
        self.next_traffic_retry = None
        self.outcomes = {}
        self.added = 0  # calls added from the PC (POST /api/calls/add); their Press.rise counts down from -1
        self.stuck = {}
        self.notes = {}
        self.unmapped = {}
        self.warnings = {}
        self.agvs = {agv["serial"]: agv for agv in cc.agvs}
        self.views = {serial: dispatch.AgvView(serial) for serial in self.agvs}
        # The machines each AGV serves. A call goes only to its machine's AGV, and pairs only within one AGV.
        # cc.owner is the config's split; self.owner is the one in force (Layanan). The same dict all along: Records has it.
        self.owner, self.serves = {}, {}
        self._apply_serving()
        self.link_up_t = clock()  # when the broker was last reached, or the start: silence is counted from here at most
        self.broker_reason = ""
        self.last_send = {}
        self.cancel_watch = {}
        self.queued_since = {}  # seq: core clock at the press, for the pair wait
        self.last_cancel_send = {}
        self.trip_ends = {}  # serial: the last end-trip request. Not saved: after a restart nothing is sent again
        self.refusal_seen = {}
        self.dropped = {}
        self.logged_mode = {}
        self.logged_errors = {}
        self.holds = {}  # serial: {(cause, code): the hold's log fields and start}
        self.next_cycle_save = None
        self.cycle_base = self._load_cycle_base()
        self.records = Records(cc.log_dir, cc.state_dir, lambda: self.local_now(), self.log.event, self.owner)
        self.writers = self._make_writers()
        self._hooks = {
            module["ip"]: _ModuleHooks(self, module["ip"], cc.buttons[module["ip"]], cc.leds[module["ip"]],
                                       self.writers.get(module["ip"]))
            for module in config["modules"]
        }
        self.link = None
        if cc.mqtt_enabled:
            self.link = (link_factory or self._real_link)(self.put)
        self.snapshot = {}
        self._set_led_intents()
        if problem:
            self.log.event("load_bad", path=str(self.calls_path), error=problem)
            self._banner("load_bad", None, f"Daftar panggilan tersimpan tidak bisa dibaca: {problem}")
            self.save()
        if self._serving_problem(self.calls.serve_all):  # the config has changed since it was chosen
            self.log.event("serving_reset", was=self.calls.serve_all, why=self._serving_problem(self.calls.serve_all))
            self._banner("serving_reset", None, f"{self.calls.serve_all.upper()} tidak lagi diizinkan melayani semua mesin "
                                                "(config berubah). Layanan kembali normal.")
            self.calls.serve_all = None
            self._apply_serving()
            self.save()
        try:
            self.traffic = tr.Traffic(cc.agvs, self.clock(), saved_traffic, log=self.log.event)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            traffic_problem = f"{self.traffic_path.name}: {error}"
            self.traffic = tr.Traffic(cc.agvs, self.clock(), None, log=self.log.event)
        # Hardening plan H1: until an AGV's first state, Z1 is held for it if it was leaving home or has an accepted
        # trip open. An order formed but not shown yet is held already, by _orders_out.
        self.traffic.restart_holds({call.agv: call.order_id for call in self.calls.open_calls()
                                    if call.agv and call.order_id and call.shown})
        if traffic_problem:
            # Nothing remembered: CLUSTER is rebuilt from the AGVs' GRANTED entries (13.9), but a saved operator
            # hold is lost, so an operator checks the floor.
            self.log.event("load_bad", path=str(self.traffic_path), error=traffic_problem)
            self._banner("load_bad", None, f"Data lalu lintas tersimpan tidak bisa dibaca: {traffic_problem}. "
                                           "Cek area HOME dan cluster di lantai.")
            self.save()
        elif saved_traffic is None and ran_before and len(self.agvs) > 1:
            traffic_problem = f"{self.traffic_path.name} is missing"
            self._banner("load_bad", None, "Data lalu lintas tersimpan hilang. Cek area HOME dan cluster di lantai.")
            self.save()
        if traffic_problem and len(self.agvs) > 1:  # hardening plan H4. One AGV alone has nobody to meet
            self.traffic.require_floor_check(traffic_problem)
        if saved_traffic is None or traffic_problem:
            self.traffic.dirty = True  # the file is there from the first start, so that a missing one means something
            self._save_traffic()

    def _make_writers(self):
        if not self.cc.write_enabled:
            return {}
        from .dio_write import CoilWriter, approval_exists, outputs_approved  # read-only runs never import this

        writers = {}
        for ip, allowed in self.cc.leds.items():
            if not allowed:
                continue
            # With no file at all CoilWriter refuses and the app stops. With a file that does not cover this
            # module, approved outputs and the buttons carry on, and this module is left alone.
            if approval_exists(self.cc.state_dir) and not outputs_approved(ip, allowed, self.cc.state_dir):
                self.log.event("led_writes_not_approved", ip=ip, channels=sorted(allowed))
                continue
            writers[ip] = CoilWriter(ip, allowed, self.cc.state_dir, self.cc.blink_on_s, self.cc.blink_off_s,
                                     self.clock, self.log)
        return writers

    def _real_link(self, on_event):
        from .link import MqttLink

        settings = SimpleNamespace(host=self.cc.mqtt_host, port=self.cc.mqtt_port, username=self.cc.username,
                                   password=self.cc.password, agvs=self.cc.agvs)
        return MqttLink(settings, on_event)

    # -- wiring --------------------------------------------------------------
    def hooks(self):
        hooks = {}
        for ip, hook in self._hooks.items():
            hooks[ip] = {"on_sample": hook.on_sample, "on_offline": hook.on_offline}
            if hook.writer:
                hooks[ip]["between_cycles"] = hook.writer
        return hooks

    def attach_engine(self, engine):
        self.engine = engine

    def put(self, event):
        self.queue.put(event)

    def command(self, kind, number, timeout=COMMAND_WAIT_S):
        """From an HTTP thread. (status, body). Raises queue.Empty if the core does not answer in time."""
        reply = queue.Queue()
        self.queue.put(("command", kind, number, reply))
        return reply.get(timeout=timeout)

    def public_calling(self):
        """The `calling` key of /api/state. Dead when the core has not ticked for 2 s."""
        snapshot = self.snapshot
        tick = snapshot.get("core_tick_t")
        if tick is None or self.clock() - tick > CORE_DEAD_S:
            return {"core": "dead"}
        return {key: value for key, value in snapshot.items() if key != "core_tick_t"}

    # -- life ----------------------------------------------------------------
    def begin(self):
        """Everything that happens before the first tick, with no thread needed."""
        self.log.event("start", version=contract.VERSION, flags=self._flags(), config=self.cc.public_dict())
        if self.link:
            self.link.start()
        self._tick(self.clock())

    def start(self):
        self.begin()
        self.thread = threading.Thread(target=self._loop, name="station-core", daemon=True)
        self.thread.start()

    def stop(self, reason="stop", led_wait_s=LED_OFF_WAIT_S):
        """Clean exit. Sets every LED off and gives the pollers time to write and read back."""
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=2.0)
        led_result = self._all_leds_off(led_wait_s)
        if self.link:
            self.link.stop()
        self._save_cycles()
        self.records.stop()
        self.log.event("stop", leds=led_result, reason=reason)
        self.close()

    def close(self):
        self.log.close()

    def _all_leds_off(self, wait_s):
        if not self.writers:
            return "writes off"
        for writer in self.writers.values():
            writer.set_intents({channel: "off" for channel in writer.allowed})
        # Only a reading taken from here on counts: the newest one may be from just before an LED was written on.
        old = [poller.state for poller in self.engine.pollers] if self.engine else []
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if self._leds_read_off(old):
                return "off"
            time.sleep(0.02)
        return "not confirmed"

    def _leds_read_off(self, old):
        if not self.engine:
            return False
        for module, poller, before in zip(self.engine.modules, self.engine.pollers, old):
            if module["ip"] not in self.writers:
                continue
            state = poller.state
            if state is before or not state.get("online"):
                return False
            if any(state["do"][channel] for channel in self.cc.leds[module["ip"]]):
                return False
        return True

    def _loop(self):
        try:
            while not self.stopping.is_set():
                self._drain(TICK_S)
                self._tick(self.clock())
                if self.on_tick:
                    self.on_tick()
        except Exception as error:
            try:
                self.log.event("core_died", exception=repr(error), traceback=traceback.format_exc())
                print(f"station-core died: {error!r}", flush=True)
                if self.on_death and not self.stopping.is_set():  # when stopping, stop() is doing all this
                    self.log.event("exit", leds=self._all_leds_off(LED_OFF_WAIT_S), reason="core_died")
            finally:
                if self.on_death and not self.stopping.is_set():
                    self.on_death()

    def step(self):
        """One pass of the loop, for tests."""
        self._drain(0)
        self._tick(self.clock())

    def _drain(self, timeout):
        batch = []
        try:
            batch.append(self.queue.get(timeout=timeout) if timeout else self.queue.get_nowait())
            while True:
                batch.append(self.queue.get_nowait())
        except queue.Empty:
            pass
        for press in c.order_batch([e for e in batch if isinstance(e, Press)]):
            self._on_press(press)
        for event in batch:
            if not isinstance(event, Press):
                self._on_event(event)

    # -- button events -------------------------------------------------------
    def _on_press(self, press):
        self.log.event("press", machine=press.machine, type=press.type, on_time=press.on_time)
        group = orders.group_of(press.machine)
        switched_on = calls_switched_on(self.cc, press.machine)
        why = f"panggilan {group} nonaktif di stasiun (calling.dispatch.{(group or '').lower()}.calls)"
        if press.machine in BTU9_16:
            if press.machine not in self.cc.machines:
                why = "LED BTU9-16 tidak ada di config, jadi tidak dilayani"
            elif self.cc.btu_calls and not self.cc.btu9_16_calls:
                why = "panggilan BTU9-16 nonaktif (calling.dispatch.btu.btu9_16_calls)"
        if switched_on and press.machine not in self.owner:
            switched_on, why = False, "tidak ada AGV yang melayani mesin ini (calling.agvs machines)"
        if not switched_on:
            # No call: the AGV would refuse the order, and a refused call holds up the queue.
            self.outcomes[(press.machine, press.rise)] = "not_served"
            self.log.event("press_not_served", machine=press.machine, type=press.type)
            self.notes[press.machine] = (self.clock() + NOT_SERVED_SHOWN_S,
                                         f"{press.machine}: tombol terbaca, panggilan tidak dibuat. {why}")
            return
        # Taken even with the AGV out of contact (owner, 2026-11-11): it waits, and nothing is sent without a fresh
        # state.
        call, open_call = self.calls.add_press(press.machine, press.type, self.wall())
        self.outcomes[(press.machine, press.rise)] = "call" if call else "ignored"
        self.save()
        if call:
            self.queued_since[call.seq] = self.clock()
            self.log.event("call_new", seq=call.seq, machine=call.machine, type=call.type, to=call.state)
        else:
            self.log.event("press_ignored", machine=press.machine, type=press.type, open_seq=open_call.seq)

    def _on_event(self, event):
        if isinstance(event, Samples):
            outcome = event.outcome
            if outcome == "press":
                outcome = self.outcomes.pop((event.machine, event.rise), "press")
            self.log.event("press_samples", machine=event.machine, channel=event.channel,
                           on_samples=event.on_samples, on_time=event.on_time, outcome=outcome)
        elif isinstance(event, TooShort):
            self.log.event("press_too_short", machine=event.machine, type=event.type, channel=event.channel)
        elif isinstance(event, Ambiguous):
            self.log.event("press_ambiguous", machine=event.machine, channels=list(event.channels))
            self.notes[event.machine] = (self.clock() + AMBIGUOUS_SHOWN_S,
                                         f"{event.machine}: dua tombol ditekan, tekan satu saja")
        elif isinstance(event, Stuck):
            self.log.event("button_stuck", machine=event.machine, type=event.type, channel=event.channel,
                           seconds=event.seconds)
            self.stuck[event.machine] = event.type
        elif isinstance(event, StuckCleared):
            if self.stuck.get(event.machine) == event.type:
                del self.stuck[event.machine]
        elif isinstance(event, tuple):
            self._on_tuple(event)

    def _on_tuple(self, event):
        kind = event[0]
        if kind == "module_offline":
            self.log.event("module_offline", ip=event[1])
        elif kind == "unmapped":
            self.unmapped[event[1]] = event[2]
        elif kind == "mqtt_connected":
            self.traffic.on_mqtt_connected()
            self.link_up_t = self.clock()
            self.broker_reason = ""
            for view in self.views.values():
                view.connection = None
                view.state_since_link = False
            self.log.event("mqtt_connected")
        elif kind == "mqtt_disconnected":
            if self.broker_reason != event[1]:
                self.log.event("mqtt_disconnected", reason=event[1])
            self.broker_reason = event[1]
            for view in self.views.values():
                view.connection = None
                view.state_since_link = False
        elif kind == "mqtt_message":
            self._on_message(event[1], event[2], event[4])
        elif kind == "command":
            event[3].put(self._on_command(event[1], event[2]))

    # -- commands from the screen --------------------------------------------
    def _on_command(self, kind, number):
        if kind == "cancel":
            return self._cancel_command(number)
        if kind == "cancel_all":
            return self._cancel_all_command()
        if kind in ("pause", "resume"):
            return self._pause_command(kind == "pause")
        if kind == "end_trip":
            return self._end_trip_command(*number)
        if kind == "serve":
            return self._serve_command(number)
        if kind == "ack":
            return self._ack_command(number)
        if kind == "go":
            return self._go_command(number)
        if kind == "add":
            return self._add_command(*number)
        if kind in ("z1_clear", "z1_force", "cluster_clear", "cluster_revoke", "cluster_force", "floor_clear"):
            return self._traffic_command(kind, number)
        return 404, {"ok": False, "error": "unknown command"}

    def _traffic_command(self, kind, serial):
        """13.8. The screen has asked "checked on the floor" before it sends any of these."""
        if serial is not None and serial not in self.agvs:
            return 404, {"ok": False, "error": f"unknown AGV {serial}"}
        if kind == "z1_clear":
            ok, error = self.traffic.clear_z1(serial)
        elif kind == "z1_force":
            ok, error = self.traffic.force_clear_z1(serial, self.clock())
        elif kind == "floor_clear":
            ok, error = self.traffic.clear_floor_check(self.clock())
        elif kind == "cluster_clear":
            ok, error = self.traffic.clear_cluster(self.clock())
        elif kind == "cluster_force":
            ok, error = self.traffic.force_free_cluster(self.clock())
        else:
            ok, error = self.traffic.revoke(self.clock(), serial)
        self.log.event("traffic_command", kind=kind, serial=serial, ok=ok, error=error)
        self._save_traffic()
        return (200, {"ok": True}) if ok else (409, {"ok": False, "error": error})

    def _add_command(self, machine, kind):
        """Owner, 2026-11-18 (tools/add_call.py): queues a call from the station PC. It goes through _on_press, so it
        gets every check a button press gets: the group switched on, an AGV serving the machine, one open call per
        machine. A press it is not: it is logged as call_add_requested first."""
        if machine not in self.cc.machines:
            return 404, {"ok": False, "error": f"unknown machine {machine}"}
        if kind is not None and (len(kind) != 1 or kind not in TYPES):
            return 400, {"ok": False, "error": f"type must be one of {', '.join(TYPES)}, not {kind}"}
        self.added += 1
        press = Press(machine=machine, type=kind, channel=-1, t_first=self.clock(), on_time=0.0, rise=-self.added)
        self.log.event("call_add_requested", machine=machine, type=kind)
        self._on_press(press)
        outcome = self.outcomes.pop((machine, press.rise), None)
        if outcome == "call":
            call = self.calls.open_for(machine)
            call.source = "panel"
            self.save()
            return 200, {"ok": True, "result": "queued", "seq": call.seq, "machine": machine, "type": kind}
        if outcome == "ignored":
            call = self.calls.open_for(machine)
            return 409, {"ok": False, "error": f"{machine} already has an open call {call.seq} ({call.state}); "
                                               "a new one can be added once it closes"}
        note = self.notes.get(machine)
        return 409, {"ok": False, "error": note[1] if note else f"{machine}: no call made"}

    def _go_command(self, seq):
        """Send now (owner, 2026-11-12): a call waiting for a second call of its group stops waiting. It still goes only when
        the AGV is free, and with a partner if one is already waiting."""
        try:
            call = self.calls.get(seq)
        except UnknownCall:
            return 404, {"ok": False, "error": f"no open call {seq}"}
        if self._pair_wait_until(call, self.clock()) is None:
            group = orders.group_of(call.machine) or "MRU"
            return 409, {"ok": False, "error": f"call {seq} is not waiting for a second {group} call"}
        call.go_alone = True
        self.save()
        self.log.event("go_now_requested", seq=seq, machine=call.machine,
                       waited_s=round(self._waited(call, self.clock()), 1))
        return 200, {"ok": True}

    def _cancel_command(self, seq):
        try:
            call = self.calls.get(seq)
            result = self.calls.request_cancel(seq)
        except UnknownCall:
            return 404, {"ok": False, "error": f"no open call {seq}"}
        except CannotCancel as error:
            return 409, {"ok": False, "error": str(error)}
        self.log.event("cancel_requested", seq=seq, order_id=call.order_id, result=result)
        if result == "cancelling":
            self.cancel_watch[seq] = self.clock()
        else:
            self.log.event("call_cancelled", seq=seq, machine=call.machine, type=call.type, order_id=call.order_id,
                           to=c.CANCELLED)
        self.save()
        return 200, {"ok": True, "result": result}

    def _cancel_all_command(self):
        """Hapus semua order on the Teknisi tabs (owner, 2026-12-16): cancels every call still QUEUED. An AGV already
        on its trip finishes it, as with the cancel of one call."""
        cancelled, cancelling = self.calls.request_cancel_all()
        for call in cancelled + cancelling:
            self.log.event("cancel_requested", seq=call.seq, order_id=call.order_id, by="cancel_all",
                           result="cancelling" if call.cancelling else "cancelled")
        for call in cancelling:
            self.cancel_watch[call.seq] = self.clock()
        for call in cancelled:
            self.log.event("call_cancelled", seq=call.seq, machine=call.machine, type=call.type, order_id=call.order_id,
                           to=c.CANCELLED)
        if cancelled or cancelling:
            self.save()
        return 200, {"ok": True, "cancelled": len(cancelled), "cancelling": len(cancelling)}

    def _pause_command(self, paused):
        """Jeda order / Lanjutkan order on Operasi (owner, 2026-12-17). Only the forming of new trips stops: an order
        already formed is still sent, and traffic and the trips under way carry on. Saved, so a restart stays paused."""
        if self.calls.paused != paused:
            self.calls.paused = paused
            self.save()
            self.log.event("orders_paused" if paused else "orders_resumed",
                           waiting=sum(x.state == c.QUEUED and not x.order_id for x in self.calls.open_calls()))
        return 200, {"ok": True, "paused": paused}

    # -- one AGV serves every machine (owner, 2026-12-31; docs/plans/SERVE-ALL-PLAN.md, contract v1.6 section 15) --
    def _apply_serving(self):
        """Who serves which machine from now on. The one place that sets it."""
        every = self.calls.serve_all
        split = {machine: every or serial for machine, serial in self.cc.owner.items()}
        self.owner.clear()
        self.owner.update(split)
        self.serves = {serial: frozenset(m for m, owner in split.items() if owner == serial) for serial in self.agvs}

    def _serving_problem(self, serial):
        """Why this AGV cannot be given every machine, or None. None is the normal split, which is always possible."""
        if serial is None:
            return None
        if serial not in self.agvs:
            return "unknown"
        if len(self.agvs) < 2 or not self.agvs[serial].get("can_serve_all"):
            return "locked"
        return None

    def _off(self, serial):
        return self.calls.serve_all is not None and self.calls.serve_all != serial

    def _serve_command(self, serial):
        """The Layanan tab. The split changes at once. What an AGV that now serves nothing still holds up is let go only
        when that is safe to say (_presence); the same command again tries it again, so it is also "Lepaskan"."""
        why = self._serving_problem(serial)
        if why:
            return (404 if why == "unknown" else 409), {"ok": False, "error": why}
        before, self.calls.serve_all = self.calls.serve_all, serial
        if before != serial:
            self._apply_serving()
            self.log.event("serving", **{"from": before or "normal"}, to=serial or "normal")
            self.save()
        now = self.clock()
        released = [other for other in self.agvs if self._off(other) and self._release_off(other, now)]
        return 200, {"ok": True, "serve_all": serial, "released": released}

    def _presence(self, serial, now):
        """(state, seconds to wait) of an AGV that serves nothing: "trip" (in contact, with an order: it finishes it),
        "idle" (in contact, without one), "gone" (silent for longer than a crossing takes, contract 13.8) or "wait"
        (silent for less: it may be driving behind a Wi-Fi gap). An AGV that is starting cannot say yet: silent."""
        view, state = self.views[serial], self.views[serial].last_state
        if (self._link_name(view, now) == "fresh" and view.connection == "ONLINE"
                and state["operatingMode"] != "STARTUP"):
            return ("trip" if state["orderId"] and state["nodeStates"] else "idle"), 0
        if not self.link or not self.link.connected():
            return "wait", None  # the station itself hears nobody
        silent = now - max(self.traffic.known_t.get(serial, self.link_up_t), self.link_up_t)
        left = contract.OFFLINE_REVOKE_S - silent
        return ("wait", left) if left > 0 else ("gone", 0)

    def _release_off(self, serial, now):
        """Closes the calls of an AGV that is gone, and lets go of Z1 and CLUSTER. The operator has confirmed that it is
        at home or out of the way. False when it is too early to do so."""
        presence, _left = self._presence(serial, now)
        if presence not in ("idle", "gone"):
            return False
        closed = []
        for call in [x for x in self.calls.open_calls() if x.agv == serial] if presence == "gone" else []:
            before = call.state
            if call.cancelling:
                self._cancelled(call, "agv gone")
            elif before == c.QUEUED and not call.shown and not call.adopted:
                self._move(call)  # never accepted as far as anyone knows, and the machine still waits
            else:
                closed.append(call)
                self.calls.finish(call, c.ABORTED)
                self.log.event("call_aborted", seq=call.seq, machine=call.machine, type=call.type,
                               order_id=call.order_id, **{"from": before}, to=c.ABORTED, why="agv gone")
        if closed:
            names = " dan ".join(x.machine or f"order {x.order_id}" for x in closed)
            self._banner("aborted", closed[0].seq, f"{serial.upper()} tidak melayani lagi: panggilan {names} ditutup. "
                                                   "Mesin harus menekan tombol lagi.")
        self.save()
        self.traffic.release_absent(serial, now)
        self._save_traffic()
        return True

    def _move(self, call):
        self.log.event("call_moved", seq=call.seq, machine=call.machine, order_id=call.order_id,
                       **{"from": call.agv}, to=self.owner.get(call.machine))
        self.calls.unassign(call)

    def _move_calls(self, now):
        """Waiting calls given to an AGV that no longer serves their machine go to the one that does. An order that was
        sent is no longer resent (_dispatch), and moves once its AGV, in contact, has not shown it for CANCEL_WATCH_S: a
        later copy it refuses (section 8, check 4). Out of contact it may have the order: then only _release_off."""
        moved = False
        for call in self.calls.open_calls():
            if (call.state != c.QUEUED or call.agv is None or call.adopted or call.cancelling or call.shown
                    or self.owner.get(call.machine) in (None, call.agv)):
                continue
            if call.order_id:
                sent = self.last_send.get(call.order_id)
                quiet = now - (sent["t"] if sent else self.link_up_t)
                if quiet <= contract.CANCEL_WATCH_S or self._presence(call.agv, now)[0] not in ("idle", "trip"):
                    continue
            self._move(call)
            moved = True
        if moved:
            self.save()

    def _serving_row(self, now):
        """For the Layanan tab. None with one AGV: there is nothing to choose."""
        if len(self.agvs) < 2:
            return None
        off = []
        for serial in [s for s in self.agvs if self._off(s)]:
            presence, left = self._presence(serial, now)
            off.append({"serial": serial, "presence": presence, "wait_s": None if left is None else round(left),
                        "machines": [x.machine or "?" for x in self.calls.open_calls() if x.agv == serial],
                        "blocks": self.traffic.blocks(serial, now)})
        return {"serve_all": self.calls.serve_all, "off": off,
                "choices": [{"serial": s, "allowed": self._serving_problem(s) is None} for s in self.agvs]}

    # -- ending a trip under way (owner, 2026-12-16; docs/agv/agv-prompt-end-trip.md) --
    def _end_trip_block(self, serial, now):
        """Why this AGV's order cannot be ended from here now, or None. The AGV itself has the last word."""
        view = self.views[serial]
        state = view.last_state
        if not self._can_send() or self._link_name(view, now) != "fresh" or view.connection != "ONLINE":
            return "offline"
        if state["operatingMode"] == "STARTUP" or not state["orderId"] or not state["nodeStates"]:
            return "no_order"
        if state["driving"]:
            return "moving"
        if (self.trip_ends.get(serial) or {}).get("result") == "asked":
            return "asked"
        return None

    def _end_trip_command(self, serial, order_id):
        """Asks the AGV to end its order where it stands. `order_id` is the one the operator was asked about. The calls
        end only by the AGV's own state (mapping row 5), so the station never forgets an order that the AGV has."""
        if serial not in self.agvs:
            return 404, {"ok": False, "error": f"unknown AGV {serial}"}
        now = self.clock()
        why = self._end_trip_block(serial, now)
        if why is None and self.views[serial].last_state["orderId"] != order_id:
            why = "other_order"
        if why:
            return 409, {"ok": False, "error": why}
        action_id = orders.end_action_id(order_id, int(datetime.now(timezone.utc).timestamp() * 1000))
        self.trip_ends[serial] = {"order_id": order_id, "action_id": action_id, "result": "asked", "since": now,
                                  "sent": None}
        self.log.event("end_trip_requested", serial=serial, order_id=order_id, action_id=action_id)
        self._send_end_trip(serial, now)
        return 200, {"ok": True, "result": "asked"}

    def _send_end_trip(self, serial, now):
        end = self.trip_ends[serial]
        if not self._can_send() or (end["sent"] is not None and now - end["sent"] < contract.RESEND_S):
            return
        message = orders.build_end_trip(end["order_id"], end["action_id"], self.agvs[serial], 0,
                                        datetime.now(timezone.utc))
        if self.link.publish(serial, "instantActions", message):
            end["sent"] = now

    def _end_trip_step(self, serial, doc, now):
        """One state of an AGV that was asked to end its trip."""
        end = self.trip_ends.get(serial)
        if not end or end["result"] != "asked":
            return
        result = dispatch.end_trip_result(doc, end["action_id"])
        ended = doc["orderId"] != end["order_id"] or not doc["nodeStates"]
        if ended:
            result = "finished"  # whoever ended it, the order is gone
        elif result == "finished":
            return  # the state that shows the order gone is still to come
        if result:
            self._end_trip_over(serial, result)
        elif not doc["driving"]:  # never asked again once it moves
            self._send_end_trip(serial, now)

    def _end_trip_over(self, serial, result):
        end = self.trip_ends[serial]
        end["result"] = result
        self.log.event("end_trip_result", serial=serial, order_id=end["order_id"], action_id=end["action_id"],
                       result=result)

    def _ack_command(self, banner_id):
        try:
            banner = self.calls.ack_banner(banner_id)
        except UnknownBanner:
            return 404, {"ok": False, "error": f"no banner {banner_id}"}
        self.log.event("banner_acked", id=banner_id, kind=banner["kind"], seq=banner["seq"])
        if banner["kind"] == "send_stopped":
            self.log.event("send_resumed", seq=banner["seq"])
        self.save()
        return 200, {"ok": True}

    def _banner(self, kind, seq, text):
        banner = self.calls.add_banner(kind, seq, text, self.wall())
        self.log.event("banner_raised", id=banner["id"], kind=kind, seq=seq)
        return banner

    # -- MQTT messages -------------------------------------------------------
    def _dropped(self, topic, why):
        kind = (topic, why)
        now = self.clock()
        if kind not in self.dropped or now - self.dropped[kind] >= DROPPED_LOG_S:
            self.dropped[kind] = now
            self.log.event("message_dropped", topic=topic, why=why)

    def _on_message(self, topic, payload, t):
        parts = topic.split("/")
        if len(parts) != 5 or parts[3] not in self.agvs or self.agvs[parts[3]]["manufacturer"] != parts[2]:
            self._dropped(topic, "not a configured AGV")
            return
        serial, name = parts[3], parts[4]
        agv = self.agvs[serial]
        try:
            doc = json.loads(payload)
        except (ValueError, RecursionError):
            self._dropped(topic, "not valid JSON")
            return
        if name == "connection":
            problem = dispatch.connection_problem(doc, agv["manufacturer"], serial)
            if problem:
                self._dropped(topic, problem)
                return
            view = self.views[serial]
            if view.connection != doc["connectionState"]:
                self.log.event("agv_link", serial=serial, **{"from": view.connection, "to": doc["connectionState"]})
                view.state_since_link = False  # a repeated ONLINE changes nothing, so it never lands here
            view.connection = doc["connectionState"]
            self.traffic.on_connection(serial, doc["connectionState"], self.clock())
        elif name == "state":
            problem = dispatch.state_problem(doc, agv["manufacturer"], serial)
            if problem:
                self._dropped(topic, problem)
                return
            self._on_state(self.views[serial], doc, t)
            self.records.on_state(serial, doc, self.calls)
        else:
            self._dropped(topic, "unexpected topic")

    def _on_state(self, view, doc, t):
        view.state_since_link = True
        view.last_state = doc
        view.last_state_t = t
        view.last_header_id = doc["headerId"]
        self.log.state(doc, t)
        self._log_agv_changes(view, doc)
        self._log_holds(view.serial, doc, t)
        self._zone_responses(view.serial, doc, t)
        if doc["operatingMode"] == "STARTUP":
            return
        view.confirmed = True
        self._end_trip_step(view.serial, doc, t)
        for call in [x for x in self.calls.open_calls() if x.agv == view.serial and x.order_id]:
            if call not in self.calls.calls:
                continue  # ended with its pair's other call in this same state
            if doc["orderId"] == call.order_id and not call.shown:
                self._mark_shown(call)
            if call.cancelling:
                self._cancel_step(call, view, doc, t)
            else:
                self._apply_row(call, map_state(call.order_id, call.shown, doc, call.machine), doc)
                self._read_refusal(call, doc)
        self._maybe_adopt(view, doc)
        self._drop_ended_warnings()

    def _can_send(self):
        return bool(self.cc.send_orders and self.link and self.link.connected())

    def _zone_responses(self, serial, doc, t):
        """Contract v1.6 section 13: answers the CLUSTER requests listed in this state."""
        items = self.traffic.on_state(serial, doc, t, self._can_send())
        # Saved before it is sent (hardening plan H9): a power cut in between must not leave an AGV with a grant that
        # the station has forgotten. While it cannot be saved the AGV waits; its next state asks again.
        if not self._save_traffic():
            items = [(request_id, tr.QUEUED if grant == tr.GRANTED else grant) for request_id, grant in items]
        if items:
            message = tr.build_responses(self.agvs[serial], items, datetime.now(timezone.utc))
            if not self.link.publish(serial, "responses", message):
                self.log.event("zone_response_not_sent", serial=serial, responses=items)

    def _orders_out(self):
        """{serial: orderId} formed for that AGV and not shown yet: sent, being resent, or about to be. Z1 holds it
        (section 12). Not only what this run has sent: an order sent before a station restart is saved this way."""
        out = {}
        for call in self.calls.open_calls():
            if call.agv and call.order_id and not call.shown:
                out.setdefault(call.agv, call.order_id)
        return out

    def _not_free(self, view, open_calls, now):
        """Every reason this AGV takes no order now: the contract's checks, then Z1, 13.9 and 13.10 (v1.6)."""
        unsaved = [] if self.save_ok and self.traffic_save_ok else ["NOT_SAVED"]
        return (["NOT_SERVING"] * self._off(view.serial) + dispatch.agv_free(view, open_calls, now) + unsaved
                + self.traffic.dispatch_holds(view.serial, now, self._orders_out()))

    def _save_traffic(self):
        """True when everything is on disk."""
        if not self.traffic.dirty:
            return True
        if self.next_traffic_retry is not None and self.clock() < self.next_traffic_retry:
            return False
        try:
            persist.save_json(self.traffic_path, self.traffic.to_dict())
        except OSError as error:
            self.log.event("save_failed", path=str(self.traffic_path), error=str(error))
            self.traffic_save_ok = False
            self.next_traffic_retry = self.clock() + SAVE_RETRY_S
            return False
        self.traffic.dirty = False
        self.traffic_save_ok = True
        self.next_traffic_retry = None
        return True

    def _log_agv_changes(self, view, doc):
        serial = view.serial
        if self.logged_mode.get(serial) != doc["operatingMode"]:
            self.logged_mode[serial] = doc["operatingMode"]
            self.log.event("agv_mode", serial=serial, value=doc["operatingMode"])
        errors = [e.get("errorType") for e in doc["errors"]]
        if self.logged_errors.get(serial) != errors:
            self.logged_errors[serial] = errors
            self.log.event("agv_errors", serial=serial, value=errors)

    def _log_holds(self, serial, doc, t):
        """One agv_hold and one agv_hold_end for each hold: what stopped the AGV, where, and for how long."""
        listed = set()
        for error in doc["errors"]:
            if error.get("errorType") == "AGV_HOLD":
                cause = ", ".join(str(x) for x in refs(error, "holdCause")) or "unknown"
                listed.add((cause, ", ".join(str(x) for x in refs(error, "code"))))
        held = self.holds.setdefault(serial, {})
        for key in [key for key in held if key not in listed]:
            fields, since = held.pop(key)
            self.log.event("agv_hold_end", **fields, seconds=round(t - since, 1))
        for cause, code in sorted(listed - set(held)):
            fields = {"serial": serial, "cause": cause, "code": code, "order_id": doc["orderId"],
                      "last_node": doc["lastNodeId"]}
            held[(cause, code)] = (fields, t)
            self.log.event("agv_hold", **fields)

    def _mark_shown(self, call):
        """Saved before any other effect: contract 6.1 depends on it across a restart."""
        call.shown = True
        self.save()
        sent = self.last_send.get(call.order_id)
        self.log.event("order_accepted", order_id=call.order_id, send_count=sent["count"] if sent else 0,
                       seconds=self.clock() - sent["first"] if sent else None)

    def _apply_row(self, call, row, doc):
        before = call.state
        if row.number == 1:
            return
        if row.call_state == c.ABORTED or (row.number == 4 and call.adopted):
            self._abort(call, doc, row.number)
        elif row.number == 4:
            reason = self._departure_reason(call, doc)
            order_id = call.order_id
            self.calls.requeue(call, reason, self.wall())
            self.save()
            self.log.event("call_requeued", seq=call.seq, machine=call.machine, type=call.type, order_id=order_id,
                           row=4, requeues=call.requeues)
            if call.send_stop:
                self.log.event("send_stopped", seq=call.seq, machine=call.machine, order_id=order_id,
                               why=call.send_stop, requeues=call.requeues)
        elif row.call_state == c.CLOSED:
            self.calls.finish(call, c.CLOSED)
            self.save()
            self.log.event("call_closed", seq=call.seq, machine=call.machine, type=call.type,
                           order_id=call.order_id, **{"from": before}, to=c.CLOSED, row=row.number)
        elif call.state != row.call_state:
            call.state = row.call_state
            self.save()
            self.log.event("call_state", seq=call.seq, machine=call.machine, type=call.type,
                           order_id=call.order_id, **{"from": before}, to=call.state, row=row.number)

    def _departure_reason(self, call, doc):
        for error in doc["errors"]:
            if error.get("errorType") == "DEPARTURE_CANCELLED" and call.order_id in refs(error, "orderId"):
                reason = refs(error, "reason")
                return reason[0] if reason else "DEPARTURE_CANCELLED"
        return "DEPARTURE_CANCELLED"

    def _abort(self, call, doc, row_number):
        """One trip, one banner: a pair's two calls end together."""
        ended = [call, *self.calls.mates(call)]
        names = " dan ".join(x.machine or f"Mesin tidak diketahui (order {x.order_id})" for x in ended)
        if len(ended) > 1:
            tail = "AGV mungkin masih membawa trolley. Kedua mesin harus menekan tombol lagi."
        else:
            tail = "AGV mungkin masih membawa trolley. Mesin harus menekan tombol lagi."
        for x in ended:
            before = x.state
            self.calls.finish(x, c.ABORTED)
            self.log.event("call_aborted", seq=x.seq, machine=x.machine, type=x.type, order_id=x.order_id,
                           **{"from": before}, to=c.ABORTED, row=row_number)
        self._banner("aborted", call.seq,
                     f"Trip {names} terhenti di {doc['lastNodeId'] or 'tidak diketahui'}. Pulihkan AGV secara manual. {tail}")
        self.save()

    def _read_refusal(self, call, doc):
        if call.state != c.QUEUED or call.shown or not call.order_id:
            return
        refusal = dispatch.find_refusal(doc, call.order_id)
        if refusal is None:
            return
        kind, reason, retryable = refusal
        if self.refusal_seen.get(call.order_id) != (kind, reason):
            self.refusal_seen[call.order_id] = (kind, reason)
            self.log.event("order_refused", order_id=call.order_id, error_type=kind, reason=reason)
        text = f"{kind} {reason}".strip()
        if call.note != text:
            call.note = text
            self.save()
        if retryable or call.send_stop:
            return
        stopped = next((m for m in self.calls.mates(call) if m.send_stop), None)
        if stopped:  # a pair: one banner, raised for the first of its calls
            call.send_stop = stopped.send_stop
            self.save()
            return
        names = " dan ".join(x.machine for x in [call, *self.calls.mates(call)])
        banner = self.calls.stop_sending(
            call, text, f"{names} ditolak AGV: {text}. Batalkan panggilan, atau perbaiki lalu tekan OK untuk mencoba lagi.",
            self.wall())
        self.log.event("banner_raised", id=banner["id"], kind=banner["kind"], seq=call.seq)
        self.log.event("send_stopped", seq=call.seq, machine=call.machine, order_id=call.order_id, why=text,
                       requeues=call.requeues)
        self.save()

    def _cancel_step(self, call, view, doc, now):
        """Contract section 9. The cancel result is read first, so 'Cancelled' does not look like an abort."""
        watch_from = self.cancel_watch.setdefault(call.seq, now)
        result = dispatch.cancel_result(doc, call.order_id)
        if result in ("finished", "no_order"):
            self._cancelled(call, result)
        elif result == "refused":
            call.cancelling = False
            self.cancel_watch.pop(call.seq, None)
            self.save()
            self.log.event("cancel_result", seq=call.seq, order_id=call.order_id, result="too late")
            self.notes[call.machine] = (self.clock() + TOO_LATE_SHOWN_S, f"{call.machine}: terlambat untuk dibatalkan")
            self._apply_row(call, map_state(call.order_id, call.shown, doc, call.machine), doc)
        elif doc["orderId"] == call.order_id:
            if doc["nodeStates"]:
                self._send_cancel(call, view)
            else:
                row = map_state(call.order_id, call.shown, doc, call.machine)
                if row.number == 4:
                    self._cancelled(call, "departure cancelled")
                else:
                    self._apply_row(call, row, doc)
        elif now - watch_from > contract.CANCEL_WATCH_S:
            self._cancelled(call, "never accepted")

    def _cancelled(self, call, result):
        self.calls.finish(call, c.CANCELLED)
        self.cancel_watch.pop(call.seq, None)
        self.save()
        self.log.event("cancel_result", seq=call.seq, order_id=call.order_id, result=result)
        self.log.event("call_cancelled", seq=call.seq, machine=call.machine, type=call.type,
                       order_id=call.order_id, to=c.CANCELLED)

    def _send_cancel(self, call, view):
        """No other path publishes cancelOrder. Only for a cancelling call whose order has been shown."""
        if not self.cc.send_orders or not self.link or not self.link.connected():
            return
        now = self.clock()
        last = self.last_cancel_send.get(call.order_id)
        if last is not None and now - last < contract.RESEND_S:
            return
        message = orders.build_cancel(call.order_id, self.agvs[view.serial], 0, datetime.now(timezone.utc))
        if self.link.publish(view.serial, "instantActions", message):
            self.last_cancel_send[call.order_id] = now

    def _maybe_adopt(self, view, doc):
        """An active order nobody here knows. Nothing is ever sent because of this."""
        order_id = doc["orderId"]
        if not order_id or not doc["nodeStates"]:
            return
        if any(call.order_id == order_id for call in self.calls.open_calls()):
            return
        for machine in orders.machines_of(order_id) or [None]:  # a pair: one call per machine
            other = self.calls.open_for(machine) if machine else None
            row = map_state(order_id, True, doc, machine)
            state = row.call_state if row.call_state in c.OPEN_STATES else c.TO_PICKUP
            call = self.calls.adopt(machine, order_id, state, view.serial, self.wall())
            self.save()
            self.log.event("call_new", seq=call.seq, machine=machine, type=None, order_id=order_id, to=state,
                           adopted=True)
            if other:
                self.warnings[call.seq] = (f"{machine}: order {order_id} diambil alih di samping panggilan #{other.seq}. "
                                           "Perlu dicek operator.")

    def _drop_ended_warnings(self):
        for seq in [s for s in self.warnings if s not in {x.seq for x in self.calls.open_calls()}]:
            del self.warnings[seq]

    # -- tick ----------------------------------------------------------------
    # Waiting calls are kept through a link loss (owner, 2026-11-11). Nothing is sent without a fresh state (the
    # free check). An order already sent is resent with the same id and a current seenStateHeaderId, and the AGV
    # refuses a copy delayed by the outage (contract section 8, check 4).
    def _tick(self, now):
        for serial, end in self.trip_ends.items():
            if end["result"] == "asked" and now - end["since"] > contract.END_TRIP_WATCH_S:
                self._end_trip_over(serial, "no_answer")
        if not self.save_ok and self.next_save_retry is not None and now >= self.next_save_retry:
            self.save()
        self._move_calls(now)
        self._dispatch(now)
        self._save_traffic()
        self._set_led_intents()
        if self.writers:
            self._periodic_cycle_save(now)
        self.records.tick(now, self.calls, {s: self._link_name(v, now) == "fresh" for s, v in self.views.items()})
        self.snapshot = self._build_snapshot(now)

    def _dispatch(self, now):
        if not self.cc.send_orders or not self.link or not self.link.connected():
            return
        open_calls = self.calls.open_calls()
        for serial, agv in self.agvs.items():
            view = self.views[serial]
            head = self.calls.head(serial, self.serves[serial])
            if head is None or head.send_stop or head.adopted:
                continue  # a stopped head still holds this AGV's queue (Q15), and only this AGV's
            if dispatch.choose_agv(head, self.cc.agvs, self.owner) is not agv or self._not_free(view, open_calls, now):
                continue
            if any(x.agv == serial and x.state == c.QUEUED and x.order_id and self.owner.get(x.machine) != serial
                   for x in open_calls if not x.adopted):
                continue  # an order out to it that it may still accept, for a machine it no longer serves (_move_calls)
            # An order already formed is sent again until the AGV shows it. It need not be the head's (B2).
            head = min((x for x in open_calls if x.state == c.QUEUED and x.order_id and not x.cancelling
                        and not x.send_stop and not x.adopted and self._for_agv(x, serial)),
                       key=lambda x: x.seq, default=None)
            if head is None:
                if self.calls.paused:
                    continue  # Jeda order: no new trip. One formed before the pause is still sent, below
                trip = self._trip_calls(serial, now)
                if trip is None:
                    continue  # no group ready: each waits for a second call of its own group
                head = trip[0]
                machines = orders.circuit_order([x.machine for x in trip])
                order_id = orders.new_order_id(machines, self.local_now(), self.calls.recent_order_ids)
                for x in trip:
                    x.agv, x.order_id = serial, order_id
                self.calls.remember_order_id(order_id)
                self.save()
                if not self.save_ok:
                    continue  # sent only once it is saved: after a power cut the trip would be sent a second time
                self.log.event("trip_formed", order_id=order_id, machines=machines, seqs=[x.seq for x in trip],
                               waited_s=round(self._waited(head, now), 1))
            sent = self.last_send.get(head.order_id)
            if sent is not None and now - sent["t"] < contract.RESEND_S:
                continue
            machines = orders.machines_of(head.order_id) or [head.machine]
            message = orders.build_order(machines, head.order_id, agv, 0, view.last_header_id,
                                         datetime.now(timezone.utc))
            if not self.link.publish(serial, "order", message):
                continue
            if sent is None:
                self.last_send[head.order_id] = {"t": now, "first": now, "count": 1}
                self.log.event("order_first_send", order_id=head.order_id, agv=serial,
                               seenStateHeaderId=view.last_header_id)
            else:
                sent["t"] = now
                sent["count"] += 1

    def _for_agv(self, call, serial):
        """True for a call given to this AGV, or not given to one yet and on a machine this AGV serves."""
        return call.agv == serial or (call.agv is None and call.machine in self.serves.get(serial, ()))

    def _waiting(self, serial):
        """{group: [calls]}: this AGV's calls with no order yet that may go in its next one, oldest first."""
        groups = {}
        for x in sorted(self.calls.open_calls(), key=lambda x: x.seq):
            if (x.state == c.QUEUED and x.order_id is None and not x.cancelling and not x.send_stop and not x.adopted
                    and self._for_agv(x, serial) and orders.group_of(x.machine)):
                groups.setdefault(orders.group_of(x.machine), []).append(x)
        return groups

    def _group_wait(self, group, serial=None):
        """The pair wait of a group, for this AGV. 0: every call goes alone, at once. An AGV set to one machine per
        order never pairs."""
        if serial and self.agvs[serial].get("one_machine_per_order"):
            return 0
        return {"BTU": self.cc.btu_pair_wait_s, "ROW3": self.cc.row3_pair_wait_s,
                "STU": self.cc.stu_pair_wait_s}.get(group, self.cc.pair_wait_s)

    def _trip_calls(self, serial, now):
        """The calls of the next order, or None to wait. Per group (MRU, BTU, ROW3, STU, never mixed): the first two waiting
        calls make a pair at once, and a call alone waits its group's window from its press, then goes alone (owner,
        2026-11-11 and 2026-11-12). The ready group goes first, and among ready groups the oldest first call (B2,
        owner, 2026-11-13)."""
        ready = []
        for group, waiting in self._waiting(serial).items():
            wait = self._group_wait(group, serial)
            if wait <= 0:
                ready.append(waiting[:1])
            elif len(waiting) >= 2:
                ready.append(waiting[:2])
            elif waiting[0].go_alone or self._waited(waiting[0], now) >= wait:
                ready.append(waiting[:1])
        return min(ready, key=lambda trip: trip[0].seq, default=None)

    def _waited(self, call, now):
        """Seconds since the press, on the core clock. After a restart, from the saved press time."""
        since = self.queued_since.get(call.seq)
        if since is None:
            try:
                elapsed = (self.local_now() - datetime.fromisoformat(call.pressed_at)).total_seconds()
            except (TypeError, ValueError):
                elapsed = 0.0
            since = self.queued_since[call.seq] = now - max(0.0, elapsed)
        return now - since

    def _pair_wait_until(self, call, now):
        """For the screen: the local time a call alone in its group leaves alone, or None."""
        group = orders.group_of(call.machine)
        serial = call.agv or self.owner.get(call.machine)
        wait = self._group_wait(group, serial if serial in self.agvs else None)
        if group is None or wait <= 0 or call.go_alone or self._waiting(serial).get(group) != [call]:
            return None
        left = wait - self._waited(call, now)
        return (self.local_now() + timedelta(seconds=left)).strftime("%H:%M") if left > 0 else None

    def save(self):
        """On station-core only. A failed save never stops a press being registered."""
        try:
            persist.save_json(self.calls_path, self.calls.to_dict())
        except OSError as error:
            self.log.event("save_failed", path=str(self.calls_path), error=str(error))
            self.save_ok = False
            self.next_save_retry = self.clock() + SAVE_RETRY_S
        else:
            self.save_ok = True
            self.next_save_retry = None

    # -- LEDs ----------------------------------------------------------------
    def _led_intent(self, machine):
        return leds.intent_for(machine, self.calls.open_calls())

    def _set_led_intents(self):
        for ip, writer in self.writers.items():
            writer.set_intents({channel: self._led_intent(machine) for channel, machine in self.cc.leds[ip].items()})

    def _periodic_cycle_save(self, now):
        if self.next_cycle_save is None:
            self.next_cycle_save = now + LED_CYCLES_SAVE_S
        elif now >= self.next_cycle_save:
            self.next_cycle_save = now + LED_CYCLES_SAVE_S
            self._save_cycles()

    def _cycle_counts(self):
        counts = {}
        for ip, writer in self.writers.items():
            for channel, machine in self.cc.leds[ip].items():
                counts[machine] = self.cycle_base.get(machine, 0) + writer.cycles[channel]
        return counts

    def _load_cycle_base(self):
        """Totals from earlier runs. Losing a few counts does not matter, so a bad file counts as empty."""
        try:
            doc = json.loads(self.cycles_path.read_text(encoding="utf-8"))
            return {machine: int(count) for machine, count in doc.items()}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    def _save_cycles(self):
        if not self.writers:
            return
        try:
            persist.save_json(self.cycles_path, self._cycle_counts())
        except OSError as error:
            self.log.event("save_failed", path=str(self.cycles_path), error=str(error))

    # -- snapshot ------------------------------------------------------------
    def _flags(self):
        return {"mqtt": self.cc.mqtt_enabled, "send_orders": self.cc.send_orders, "led_writes": self.cc.write_enabled}

    def _call_row(self, call):
        return {
            "seq": call.seq, "machine": call.machine, "type": call.type, "state": call.state, "agv": call.agv,
            "order_id": call.order_id, "cancelling": call.cancelling, "adopted": call.adopted,
            "send_stop": call.send_stop, "requeues": call.requeues, "note": call.note,
            "pressed_at": call.pressed_at, "ignored": call.ignored, "led": LED_BY_STATE.get(call.state, "off"),
            "pair": [x.machine for x in self.calls.mates(call)], "go_alone": call.go_alone,
            "source": call.source,
            "owner": call.agv or self.owner.get(call.machine),  # the AGV whose queue it is in
        }

    def _machine_rows(self, now):
        modules = {}
        if self.engine:
            for module, poller in zip(self.engine.modules, self.engine.pollers):
                modules[module["ip"]] = poller.state
        button_ip = {machine: ip for ip, buttons in self.cc.buttons.items() for machine, _ in buttons.values()}
        rows = {}
        for ip, led_map in self.cc.leds.items():
            writer = self.writers.get(ip)
            for channel, machine in led_map.items():
                state = modules.get(ip)
                online = bool(state and state.get("online"))
                buttons_state = modules.get(button_ip.get(machine))
                buttons_online = bool(buttons_state and buttons_state.get("online"))
                note = self.notes.get(machine)
                note_text = note[1] if note and now < note[0] else ""
                if not note_text and machine in self.stuck:
                    note_text = (f"{machine}: tombol {self.stuck[machine]} masih menyala, "
                                 "tombol lain tidak berfungsi sampai tombol itu dilepas")
                call = self.calls.open_for(machine)
                intent = self._led_intent(machine)
                if not online:
                    led_state = "unknown"
                elif writer is None:
                    led_state = "writes_off"
                else:
                    led_state = writer.channel_status(channel)
                rows[machine] = {
                    "led_intent": intent,
                    "led_desired": leds.desired(intent, now, self.cc.blink_on_s, self.cc.blink_off_s),
                    "led_read": state["do"][channel] if online else None,
                    "led_state": led_state,
                    "led_cycles": self.cycle_base.get(machine, 0) + writer.cycles[channel] if writer else 0,
                    "module_online": online and buttons_online,
                    "buttons_online": buttons_online,
                    "led_online": online,
                    "stuck": self.stuck.get(machine),
                    "ignored": call.ignored if call else 0,
                    "note": note_text,
                    **self._order_row(machine, call),
                }
        return {machine: rows[machine] for machine in self.cc.machines}

    def _order_row(self, machine, call):
        """What the Order tab needs to know of a machine (docs/plans/ADD-ORDER-PAGE-PLAN.md)."""
        group, serial = orders.group_of(machine), self.owner.get(machine)
        return {
            "group": group, "agv": serial,
            "pair_wait_s": self._group_wait(group, serial if serial in self.agvs else None),
            "can_call": bool(serial and calls_switched_on(self.cc, machine)),
            "open_call": {"type": call.type, "state": call.state} if call else None,
        }

    def _current_and_trip(self, open_calls):
        """The first call past QUEUED, and its order's calls, closer machine first."""
        current = next((x for x in open_calls if x.state != c.QUEUED), None)
        trip = []
        if current is not None:
            order = orders.CIRCUIT
            trip = sorted([current, *self.calls.mates(current)],
                          key=lambda x: order.index(x.machine) if x.machine in order else len(order))
        return current, trip

    def _agv_row(self, serial, now):
        view = self.views[serial]
        state = view.last_state
        link = self._link_name(view, now)
        row = {
            "serial": serial,
            "link": link,
            "link_reason": self.broker_reason,
            "connection": view.connection,
            "confirmed": view.confirmed,
            "state_age_s": round(now - view.last_state_t, 1) if view.last_state_t is not None else None,
            "operating_mode": None, "free": False,
            "not_free_reasons": self._not_free(view, self.calls.open_calls(), now),
            "order_id": "", "last_node_id": "", "driving": False, "trolley": "unknown",
            "field_violation": None, "emergency_stop": None, "errors": [],
            "supply_v": None, "supply_reason": "link",
        }
        row["free"] = not row["not_free_reasons"]
        current, trip = self._current_and_trip([x for x in self.calls.open_calls() if x.agv == serial])
        row["current"] = current and self._call_row(current)  # this AGV's own current call
        row["trip"] = [self._call_row(x) for x in trip]
        end = self.trip_ends.get(serial)
        row["end_trip"] = {"block": self._end_trip_block(serial, now),
                           "last": end and {"action_id": end["action_id"], "result": end["result"]}}
        if state is not None:
            safety = state["safetyState"] if isinstance(state["safetyState"], dict) else {}
            row.update(
                operating_mode=state["operatingMode"], order_id=state["orderId"], last_node_id=state["lastNodeId"],
                driving=bool(state["driving"]),
                trolley="unknown" if "loads" not in state else ("present" if state["loads"] else "none"),
                field_violation=safety.get("fieldViolation"), emergency_stop=safety.get("activeEmergencyStop"),
                errors=[self._error_row(error) for error in state["errors"]],
            )
            if link == "fresh":
                row["supply_v"], row["supply_reason"] = self._supply(state["powerSupply"])
        return row

    @staticmethod
    def _supply(power):
        """(volts, reason) from powerSupply.batteryVoltage: the lower drive bus voltage (owner, 2026-12-03). Display
        only. stateOfCharge and charging are placeholders and are never read. An AGV that leaves the key out has no
        reading newer than 10 s, or has not been updated yet."""
        if not isinstance(power, dict) or "batteryVoltage" not in power:
            return None, "absent"
        value = power["batteryVoltage"]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 100:
            return None, "bad"  # NaN fails the range check too
        return round(float(value), 1), "ok"

    @staticmethod
    def _error_row(error):
        references = {}
        for reference in error.get("errorReferences") or []:
            references.setdefault(reference.get("referenceKey"), []).append(reference.get("referenceValue"))
        return {"type": error.get("errorType"), "level": error.get("errorLevel"), "refs": references,
                "text": error.get("errorDescription", "")}

    def _link_name(self, view, now):
        if not self.link:
            return "mqtt_off"
        if not self.link.connected():
            return "broker_down"
        if view.last_state_t is None or view.connection is None:
            return "no_state"
        return "fresh" if view.state_since_link and now - view.last_state_t <= contract.FRESH_S else "stale"

    def _alerts(self):
        alerts = []
        if not self.save_ok:
            alerts.append("daftar panggilan tidak tersimpan")
        if not self.traffic_save_ok:
            alerts.append("data lalu lintas tidak tersimpan")
        if not self.log.ok:
            alerts.append("log tidak tersimpan, cek disk PC stasiun")
        for ip, channels in self.unmapped.items():
            if channels:
                names = ", ".join(f"DO{channel:X}" for channel in channels)
                alerts.append(f"{ip}: output tanpa mapping menyala: {names}")
        alerts.extend(self.warnings.values())
        for ip, writer in self.writers.items():
            for channel, machine in self.cc.leds[ip].items():
                status = writer.channel_status(channel)
                if status == "mismatch":
                    alerts.append(f"LED_MISMATCH: {machine}: output tidak sesuai yang ditulis")
                elif status == "stopped":
                    alerts.append(f"WRITER_STOPPED: {ip}: tulis LED berhenti sampai restart, tombol tetap berfungsi")
        if self.cc.cycle_warn:
            for machine, count in self._cycle_counts().items():
                if count >= self.cc.cycle_warn:
                    alerts.append(f"{machine}: relay LED sudah {count} siklus, cek relay")
        return list(dict.fromkeys(alerts))

    def _build_snapshot(self, now):
        open_calls = self.calls.open_calls()
        current, trip = self._current_and_trip(open_calls)  # one AGV: its current call. Two: see each AGV row
        return {
            "enabled": True,
            "core_tick_t": now,
            "flags": self._flags(),
            "paused": self.calls.paused,
            "agvs": [self._agv_row(serial, now) for serial in self.agvs],
            "current": current and self._call_row(current),
            "trip": [self._call_row(x) for x in trip],
            "queue": [dict(self._call_row(x), pair_wait_until=self._pair_wait_until(x, now))
                      for x in sorted(open_calls, key=lambda x: x.seq) if x.state == c.QUEUED],
            "recent": [self._call_row(x) for x in reversed(self.calls.recent)],
            "machines": self._machine_rows(now),
            "banners": [dict(b) for b in self.calls.banners],
            "alerts": self._alerts(),
            "traffic": self.traffic.snapshot(now, self._orders_out()),
            "serving": self._serving_row(now),
            "supply_limits": {"warn_low_v": self.cc.supply_warn_low_v, "trip_low_v": self.cc.supply_trip_low_v},
        }
