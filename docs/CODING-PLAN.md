# Station coding plan: machine calls, MQTT dispatch and LEDs (station side)

Status: plan only, written 2026-11-06. Nothing here is implemented. Paths and line numbers are for
`gvievo-sta` at commit `5c533d1`. I opened `engine.py`, `app.py`, `index.html`, `config.json`,
`README.md` and the cited parts of `PROTOCOL.md`. Facts about the module come from `PROTOCOL.md` and
keep its `[TESTED]` and `[DOC]` tags. Facts about Mosquitto and paho on Windows come from general
knowledge, are marked "verify", and each has a step or test that proves it.

The owner's decisions of 2026-11-05 are final. This plan designs to them and does not re-open them.

References:

- The interface contract, embedded word for word at the end of this file. "Contract section N" means
  that text. The same text is at the end of the AGV plan. If the two ever differ, stop and ask.
- The AGV plan, `gvievo-01/manuals/station-call-plan.md`. Its phases are P0 to P9. Phases here are S0
  to S9, so they cannot be confused. `gvievo-01/` is a separate repo, ignored by this one.
- The spec and schemas in `VDA5050/`, also a separate repo and ignored here.
- `PROTOCOL.md`, especially section 2 (safety rules) and section 5 (Modbus).

Rules for whoever implements this:

- Do not call this system VDA5050 compliant. It is a subset (contract section 10).
- Do not commit or push unless the owner asks.
- Do not write to a DIO module, by any route, until the approval that covers that write in section 21
  (`DIO-WRITE-1`, then `DIO-WRITE-2`) is recorded. Any other output needs a fresh approval.
  `PROTOCOL.md:52` requires it.
- The station never judges a motion precondition. It reads `NOT_READY` and holds back (contract
  section 8). The AGV is the only authority on motion.
- With `calling` absent or off, `python3.11 app.py` must behave exactly as it does today.
- Write the tests first, in the phase that names them, and run them failing before the code exists.

## 0. Open decisions for the owner

Each item has a default, so software work can go on. Nothing here re-opens a decision of 2026-11-05.
These are the gaps those decisions left on the station side. The rear field while towing, the FX3 and
the risk assessment of automatic departure are AGV plan O1 to O3. They block the real departure, not
the station code.

| # | Decision | Recommended default | Blocks |
|---|---|---|---|
| Q1 | **LED off point (assumption, contract 11.1).** Off from arrival at the machine onward | Keep it. `station/mapping.py` holds it as one table column, so changing it is one line and one test | Nothing |
| Q2 | **Relay rating and LED wiring.** No rating was found (`PROTOCOL.md:29` says only "12 DO, relay"), and the LED load is not documented. Section 13.5 shows that blinking can use up a relay in weeks if its rated life is low | **Owner decided 2026-11-06: skip the relay check.** The datasheet is no longer needed before `DIO-WRITE-1`, and relay wear from blinking is an accepted risk. Start at 1 s on, 1 s off. The owner also confirmed the buttons and LEDs on the real modules that day | S7 |
| Q3 | **Are the buttons momentary?** Press logic assumes a spring return. A latching switch would give one call and then never re-arm | Owner confirms. S1's human step shows it at once | S1 human step |
| Q4 | **Aborted calls (contract 11.6).** Close with no retry; the machine must press again | Accept. The screen holds a banner until someone acknowledges it | Nothing |
| Q5 | **Late cancel (contract 11.7).** A cancel that loses the race is refused and the trip continues | Accept. The screen says "too late to cancel" | Nothing |
| Q6 | **Where the warehouse operator looks.** `config.json:2` binds the page to `127.0.0.1`, so only a screen on the station PC can see it. The page has no login, and it gains a cancel action | Keep `127.0.0.1` and put the screen on the station PC. Changing it needs a login decision first | S2 floor use |
| Q7 | **LEDs when the station exits cleanly.** Off is honest ("nobody is listening"), though a call stays saved | Off. A killed process cannot do this and leaves the LED as it was (`PROTOCOL.md:53`) | S6 |
| Q8 | **How the station starts.** Since the Ubuntu handover: `scripts/start-station.sh` by hand, then `deploy/gvi-station.service` (handover plan, D5). On Windows it was to be a Task Scheduler entry at logon | By hand until S9 and a floor run on Ubuntu, then enable the systemd service | S9 |
| Q9 | **Ethernet down at boot.** The broker binds to 192.168.2.250. On Windows the address went away while the adapter had no link. On Ubuntu it sits on bridge `br0` with `ignore-carrier: true` (handover plan, D8), so it should stay | Mosquitto override: restart every 5 s on failure (section 11.4). A red "broker not reachable" on the screen covers the rest | S3 |
| Q10 | **Press timing.** Two consecutive on-samples, at least 80 ms apart, at `poll_s` 0.1. A very quick tap can be missed (section 5.3) | Keep it, and measure real presses in S1 before the floor uses it | S1 human step |
| Q11 | **`manufacturer` = `gvi` (contract 11.9).** It is part of every topic and every ACL line | Keep it. Change it before S3, because later it means editing both ends | S3 |
| Q12 | **Broker passwords on plain MQTT (contract 11.8).** Anyone with the Wi-Fi PSK can read them | Accept for now and protect the PSK. TLS is a later contract change | S3 |
| Q13 | **A stuck button.** A button on past `held_warn_s` shows on screen. While it stays on, that machine's other five buttons make no call (section 5.4), and the screen says so. Other machines are not affected | Warn at 10 s. No alarm output exists | Nothing |
| Q14 | **Requeue limit (contract 11.11).** After 3 consecutive row 4 requeues of one call, the station stops sending that call until someone acknowledges a banner (section 6.3) | Keep 3. Each attempt is up to one horn cycle at home | Nothing |
| Q15 | **Do later calls overtake a stopped call?** A call whose sending has stopped (a refusal that cannot be retried, section 8.2, or the requeue limit) stays at the head of the queue | No overtaking: the machines behind it wait, and the banner names the call. Allowing it would break first come, first served, so it is your choice | Nothing |

Readings of the contract that the code forces, so the owner can object:

| # | Point | Reading |
|---|---|---|
| R1 | LED while a call is `cancelling` (contract section 9 is silent) | Keep blinking. The call may yet be restored |
| R2 | The 6 s cancel watch with no `state` arriving | Cannot conclude. The call stays `cancelling` until one fresh `state` arrives after the 6 s, then the rule runs |
| R3 | A `cancelling` call hits mapping row 4 or row 5 | Row 4: delete it, since the owner asked to cancel and the AGV never moved. Row 5: Aborted, as the table says |
| R4 | Dispatch while a sent call is `cancelling` | Held back. The order might still be accepted, and free check 6 cannot see that yet |
| R5 | Two buttons of one machine in the same press | No call. The type is ambiguous, so the screen says so |
| R6 | `seenStateHeaderId` when the AGV restarts and its `headerId` goes back to 0 | "Newest" means last received, never largest. No numeric comparison of `headerId` anywhere |
| R7 | A second `orderId` for one machine in the same second (contract section 2 requires uniqueness) | Bump the seconds field until the id differs from the last 50 saved ids |
| R8 | A `state` whose JSON is bad, or whose `manufacturer` or `serialNumber` is wrong | Discarded. It does not count as fresh |

## 1. Scope and goals

**The flow, as the owner decided it.**

1. A machine operator presses a button. The type pressed (A, B, C, E, F or G; there is no D) is the
   empty trolley the machine wants. The full trolley sent back may be another type, and nobody tracks
   that.
2. The AGV leaves home by itself for the attach point `ATT` and waits. This is the one automatic move.
   It keeps the 2 s horn and all scanner stops, and the AGV decides whether it may happen.
3. The warehouse operator reads the type on the station screen, hitches that empty trolley and presses
   physical START on the AGV. The AGV drives to the machine.
4. At release stop `MW-n` the operator takes the empty trolley and presses START. The AGV moves a
   little, U-turns empty, and stops at `ME-n`. The operator hitches the full trolley and presses START.
   The AGV returns home.
5. The call closes when the AGV reaches home.

One open call per machine. First come, first served. One machine per trip. A call can be cancelled
from the screen only while still queued. The type is shown on the screen and never sent to the AGV.

**In scope, on the station:**

- Press detection from the existing Modbus reads.
- A saved call list and queue, with reconciliation after a restart.
- An MQTT client that speaks the contract, with the order table, sending and resending, and the
  contract 6.1 mapping table.
- Mosquitto install and configuration on this PC.
- An LED driver behind a flag that defaults off, and the named first write.
- The operator screen on the existing page, and a small HTTP API.
- Logging, a module simulator and a fake AGV in this repo, and named tests.
- README, network diagram and config updates.

**Out of scope:**

| Item | Where it belongs |
|---|---|
| Automatic departure, rear lidar, interlocks, MQTT bridge on the vehicle | AGV plan P1 to P9 |
| Scanner safety configuration, FX3 logic, wiring | Owner and safety engineer (AGV plan O1, O2) |
| Proving a manual trip | AGV plan P0, by hand on the AGV's own screen. A prerequisite here (section 20) |
| BTU trips | Stay on the AGV's own screen (contract section 10). BTU17 to BTU24 buttons and LEDs are mapped (2026-11-07), but a press makes no call and logs `press_not_served`, until the contract and the AGV take a BTU order. BTU9 to BTU16 are not active |
| Factsheet, `startPause`, `stopPause`, `trigger`, traffic control | Not built (contract section 10). Section 18 keeps traffic control possible |
| Any claim of compliance with VDA5050 or a safety standard | Not made |
| Any screen route that creates a call or moves the vehicle | Must not exist. Pinned by `test_no_route_can_create_a_call_or_send_an_order` |

**Goals, in order:**

1. The monitor keeps working exactly as today while all of this is off.
2. A press becomes exactly one call. An outage, a restart or a held button creates none.
3. The screen is never falsely reassuring. Offline, unknown and stale never look normal.
4. An order cannot wait anywhere: if the station stops sending, no order can start the AGV more than
   5 s later (contract section 8). The station's part is to send only on fresh state, keep no queue,
   and never retain.
5. Each output write is deliberate, limited to four coils, and read back.

## 2. What the code does today

| Fact | Where | What it means here |
|---|---|---|
| One daemon thread per module, one persistent socket held as a local variable | `engine.py:74-111` | Only the poller thread can use the socket. Writes must go through that thread (section 13.2) |
| One loop: FC02 for 16 DI, FC01 for 12 DO, replace `self.state`, sleep `poll_s` | `engine.py:103-111` | DI is sampled once per cycle. No edge, debounce, latch or timestamp exists |
| State is `{"online","di","do","error"}`, replaced by reference | `engine.py:86`, `:110` | A consumer that polls `snapshot()` can miss samples, so press detection takes a callback (section 3.3) |
| On `OSError` or `ValueError`, `di` and `do` become `None`, retry after `RETRY_S` 1.0 s | `engine.py:92-96` | After an outage the sequence is `None` then values. A held button would look new unless handled. Any other exception kills the thread, so a callback must never raise out |
| `read_bits` takes one in-flight request and checks transaction, function and length | `engine.py:55-71` | A write must not overlap a read on one socket. It cannot be reused for FC05 replies |
| `load_config` rejects duplicate IPs and out-of-range channels. Unknown top-level keys are ignored | `engine.py:21-31` | A `calling` block does not break the monitor. Its own validation is new |
| `Engine.snapshot` is in-memory | `engine.py:128-140` | A safe place to add keys for the screen |
| `app.py` has only `do_GET`, re-reads `index.html` per GET, catches only `KeyboardInterrupt`, and pollers are daemon threads | `app.py:14`, `:16`, `:42-45` | POST routes and shutdown handling are new |
| Host `127.0.0.1`, port 8080, `poll_s` 0.1, `timeout_s` 1.0 | `config.json:2-5` | Keep these |
| Mapped channels: DI 0 to 5 and 8 to D on each module, DO 0 and DO 6 | `config.json:9-21` | DI 6, 7, E, F and the other 10 DOs are unassigned. There is no `.D` |
| Page: one file, no external assets, no controls. Polls `/api/state` at 200 ms and shows `NO SERVER` on failure | `index.html:97`, `:149-168` | The calls view is added to this page and reuses its colour variables |
| Claims that become false: "read-only", "cannot change a module", "standard library only", "no code that can switch an output" | `engine.py:1-5`, `README.md:5`, `:27`, `:42`, `:82` | Reworded only as far as is true (section 19) |
| Inputs have only ever read 0 on real modules. Bit order and polarity are unproven | `README.md:69`, `PROTOCOL.md:105`, `:136`, `:580` | S1 has a human step before any floor use |
| All Modbus writes are `[DOC]`, never run by the protocol's author. Whether `_obsolete-code/do_on.py` has run on real modules is not recorded | `PROTOCOL.md:108`, `:125` | The first write is treated as unproven |
| How many Modbus TCP clients can connect at once is an open question | `PROTOCOL.md:584` | One connection only (section 13.2) |
| No tests in the repo. Earlier scripts are in Temp, outside git, and at risk of cleanup | See below | S0 rescues them first |

Earlier scripts, not read in this plan's preparation beyond the map's description, to be read and
copied in S0:

- `C:\Users\joymi\AppData\Local\Temp\claude\d870abb7d1d4b20c\efa2bdcf-e208-4732-ab02-96ecce7355d2\scratchpad\sim.py`
  (fake modules on `127.0.0.x:502`; any non-FC01/02 is logged `FORBIDDEN` and the connection dropped)
- `...\scratchpad\check.py` (`/api/state`, bad replies, config rejection)
- `...\scratchpad\recover.py` (module loss and return)
- `...\scratchpad\dying_server.py` (`NO SERVER` page)
- `...\scratchpad\test_config.json` (port 8099, ten modules)
- `C:\Users\joymi\AppData\Local\Temp\claude\1bc7862860310283\3b13c2e0-d18f-4df8-b5f8-ff17dc47f1df\scratchpad\test_do_on.py`
  (fake-server test of `do_on.py`)

**This PC, when last checked.** `python3.11` is 3.11.9 (Store build). `python` is a stub, and `py` is
absent. `pymodbus` 3.12.1 and `pytest` 9.1.1 are installed. `paho` and `jsonschema` are not importable.
Mosquitto is not installed, and nothing listens on 1883. The Ethernet adapter was "Media disconnected",
so 192.168.2.5 was absent.

**The AGV today.** The AGV plan's section 2 records what exists. For the station the points that matter
are: no MQTT or VDA5050 code exists on the AGV yet, `tape_loc.live` is `false` in the repo profile, no
MRU trip has been run, and until the rear lidar is fitted every order is refused (contract section 7).
So the station can be built and proved only against the fake AGV until AGV P7.

## 3. Architecture and module layout

### 3.1 Parts

```text
 buttons, LEDs            station PC (192.168.2.250)                         AGV (192.168.2.110)
 +-----------+   Modbus   +---------------------------------------------+
 | DIO 1, 2  |<---------->| engine.py pollers (one thread per module)   |
 +-----------+   TCP 502  |   | samples         ^ between-cycles hook   |
                          |   v                 | (only if LEDs enabled)|
                          | station/presses  station/dio_write          |
                          |   | press events    ^ desired coils         |
                          |   v                 |                       |
                          | station/core.py: the one thread that owns   |
                          |   calls, dispatch, mapping, LED intent      |
                          |   ^ events          | snapshot              |
                          |   |                 v                       |
                          | station/link  (paho)    app.py + index.html |
                          +---|-----------------------------------------+
                              | MQTT, 192.168.2.250:1883
                          +---v------+   Wi-Fi via agv_field   +----------------------+
                          | Mosquitto|<----------------------->| station_bridge_node  |
                          +----------+                         +----------------------+
```

### 3.2 Files

The repo's flat layout stays for the three existing entry files. New code goes in a package, so the
monitor's files stay small.

| Path | State | Holds | Imports |
|---|---|---|---|
| `engine.py` | Changed, small | Adds `on_sample`, `on_offline` and `between_cycles` to `ModulePoller`. No write code. See 3.3 | Standard library |
| `app.py` | Changed | Starts the station when enabled, POST routes, shutdown handling | Standard library, `station.core` lazily |
| `index.html` | Changed | Calls view, then the existing IO view. Calls view hidden when `calling` is off | None |
| `config.json` | Changed | `calling` block with everything off (section 4) | None |
| `station/__init__.py` | New | Empty | None |
| `station/config.py` | New | Parses and validates the `calling` block, strictly | Standard library |
| `station/contract.py` | New | Contract constants: topics, 3 s, 2 s, 6 s, keepalive, reconnect | Standard library |
| `station/presses.py` | New | `PressDetector`. Pure, driven by samples and a time value | Standard library |
| `station/calls.py` | New | `Call`, `CallList`. Pure state machine | Standard library |
| `station/persist.py` | New | Atomic JSON save and load | Standard library |
| `station/mapping.py` | New | Contract 6.1 table as a pure function, with the LED column | Standard library |
| `station/orders.py` | New | Order and `cancelOrder` builders, `orderId` generator. Pure | Standard library |
| `station/dispatch.py` | New | `agv_free()`, head selection, resend timing. Pure | Standard library |
| `station/link.py` | New | paho wrapper. Injected client, lazy paho import | `paho-mqtt`, lazily |
| `station/leds.py` | New | Desired LED value from intent and clock, cycle counter. Pure | Standard library |
| `station/dio_write.py` | New | `write_coil`, `CoilWriter`. The only code in the repo, outside `_obsolete-code`, that can write | Standard library |
| `station/core.py` | New | The owner thread: event loop, glue, snapshot | All of the above |
| `station/applog.py` | New | Logging set-up (section 16) | Standard library |
| `tests/` | New | Section 17 | `pytest`, optional `jsonschema` |
| `broker/mosquitto.conf.example`, `broker/acl.example` | New | Section 11. No passwords | None |
| `requirements-station.txt` | New | `paho-mqtt==2.1.0`, only needed with `mqtt.enabled` | None |
| `tools/test_sender.py` | New, S5 | Hardware test tool, never run by the station. Reads the newest `state` and publishes one chosen order or `cancelOrder` with a fresh or a chosen `seenStateHeaderId`. Own client id `gvi-test-sender`, never `gvi-station`, which the broker would kick off. User `station`. Refuses any broker other than `127.0.0.1` without `--real`. Each send is logged. Options: `--retain` for the retained-order rows; `--raw <file> --topic order\|instantActions` publishes a given body unchanged, so bad JSON, wrong shapes and other instant actions can be sent. The `--real` rules still apply. Not for starting the real AGV moving (section 20.1) | `paho-mqtt`, `station.orders` |
| `tools/led_test.py` | New, S7 | Hardware test tool. Sets one mapped LED to solid, blink or off. App stopped: it takes the lock of section 3.4, runs one `ModulePoller` with a `CoilWriter` as its hook, so the allow-list, the approval file and the read-back all apply. Each change is logged. Covered by `DIO-WRITE-2` | `engine`, `station.dio_write` |
| `state/`, `logs/` | New, ignored by git | Call list, LED cycle counts, logs, instance lock | None |

`.gitignore` already has an uncommitted change that adds `/VDA5050/`. Leave it alone apart from adding
`/state/` and `/logs/`, and do not commit it unless the owner asks.

### 3.3 Changes to `engine.py`

Three optional arguments, all defaulting to `None`, so `Engine(config)` behaves as today. Nothing in
`engine.py` knows about calls or writes.

```python
class ModulePoller(threading.Thread):
    def __init__(self, ip, poll_s, timeout_s, on_sample=None, on_offline=None, between_cycles=None):
        ...

# in _poll_until_failure, after self.state = {...}, before time.sleep:
if self.on_sample:
    self._guarded(self.on_sample, di, do, time.monotonic())
if self.between_cycles:
    transaction = self.between_cycles(sock, transaction, do)

# in run(), in the except branch, after self.state = {...}:
if self.on_offline:
    self._guarded(self.on_offline)
```

- `_guarded` catches `Exception`, prints it once and carries on. A bug in a callback must not kill
  polling, because today's `run()` only catches `OSError` and `ValueError` (`engine.py:92`).
- `between_cycles` is not guarded in `engine.py`. An `OSError` or `ValueError` from it takes the module
  offline, the same as a bad read. `dio_write` turns repeated write faults into a stopped writer (section
  13.6), so a coil that keeps failing cannot take button reads down with it. Any other exception would kill
  the thread, with `online` left true and the page showing stale data as live. So `CoilWriter`, the only
  such hook, catches `Exception`, re-raises `OSError` and `ValueError`, and on anything else logs it, sets
  `WRITER_STOPPED` and returns the transaction unchanged.
  `test_writer_bug_stops_writer_and_polling_continues` pins this.
- `on_connect` is not needed. The first good sample after `on_offline`, or at start-up, is the baseline.
- `Engine.__init__` gains `hooks=None`, a dict of `ip` to those three callables.
- Add `"cycle_s"` to the state dict only for a poller that was given hooks, measured with
  `time.monotonic()` between good cycles. An engine with no hooks gives today's keys exactly. The page
  ignores keys it does not know. S1 needs it to measure real timing.
- `engine.py:1-5` stays true for reads. Reword it to say that this file implements only FC01 and FC02 and
  that a caller can supply a hook (section 19).

### 3.4 Threads and ownership

| Thread | Owns | Talks through |
|---|---|---|
| Pollers (one per module) | Socket, its own `PressDetector` | Puts `Press` events on the core queue. Reads the desired coils through `CoilWriter`, a dict replaced by reference |
| `station-core` | `CallList`, AGV view, LED intent, all saves | `queue.Queue` with a 50 ms `get` timeout, which doubles as the tick. Publishes one immutable snapshot dict by reference |
| paho network thread | The MQTT socket | `on_message` and `on_connect` only put events on the core queue. No logic runs on it. Publish calls are made from `station-core` |
| HTTP threads (`ThreadingHTTPServer`) | Nothing | Read the snapshot. POSTs put a command on the core queue and wait up to 2 s on a reply queue |

Only `station-core` changes a call. There is therefore no lock around the call list. This matches the
engine's style of replacing state by reference.

**Core liveness.** Nothing else notices if `station-core` dies, and the HTTP threads would go on serving the
last snapshot with its old `state_age_s`. So the snapshot carries `core_tick_t`, a `time.monotonic()` value
from the tick that built it. `app.py` computes its age on each request, and over 2 s it replaces `calling`
with `{"core":"dead"}`. The core loop is wrapped: an exception is logged as `core_died`, and the thread ends, so
the same state shows. Nothing restarts it, and nothing is sent, until a person restarts the app. Pollers go on, so
LEDs keep their last desired value. `test_core_death_is_shown` pins this.

**One instance.** `HTTPServer` sets `allow_reuse_address`, so on Windows a second `app.py` binds the same port with no
error. Two instances would mean two pollers per module, two saved lists, one client id kicking the other off every
2 s, and each press becoming a call in both lists, so one press could cause a second real trip. With calling on,
`app.py` takes an exclusive lock on `state/station.lock` (`msvcrt.locking`) before starting any poller. A second
instance prints a message and exits. The system frees the lock if the process is killed.
`test_second_instance_refuses` pins this. With calling off, no lock is taken, as today.

### 3.5 What stays off, and how

| Flag | Default | When false |
|---|---|---|
| `calling.enabled` | `false` | `station` is not imported. `/api/state` has no `calling` key. The page looks as it does today |
| `calling.mqtt.enabled` | `false` | `paho` is not imported. No connection. Screen says "MQTT off" |
| `calling.dispatch.send_orders` | `false` | The station listens and maps, but publishes nothing. Screen says "Orders off" |
| `calling.leds.write_enabled` | `false` | `dio_write` is not imported and no hook is installed. Screen shows what the LED would do, labelled "LED writes off" |

Each is tested for real, not just by the flag's value. For example,
`test_write_flag_off_never_imports_dio_write` and `test_write_flag_off_sends_only_fc01_fc02` (the
simulator reports any other function as `FORBIDDEN`).

## 4. Configuration

`config.json` keeps every existing key. The new block, with S0 to S9 defaults:

```json
"calling": {
  "enabled": false,
  "state_dir": "state",
  "log_dir": "logs",
  "press": { "min_on_s": 0.08, "release_s": 0.08, "held_warn_s": 10 },
  "mqtt": {
    "enabled": false,
    "host": "192.168.2.250",
    "port": 1883,
    "credentials_file": "/etc/gvi-station/station-mqtt.json"
  },
  "dispatch": { "send_orders": false },
  "agvs": [
    { "serial": "agv1", "manufacturer": "gvi", "home_node": "HOME-N", "attach_node": "ATT" }
  ],
  "leds": {
    "write_enabled": false,
    "blink_on_s": 1.0,
    "blink_off_s": 1.0,
    "cycle_warn": 0
  }
}
```

**Validation, in `station/config.py`, only when `calling.enabled` is true.** Any failure stops start-up
with a message naming the key. The monitor's own keys keep today's rules.

| Rule | Why |
|---|---|
| An unknown key inside `calling`, at any depth, is fatal | A typo such as `write_enable` must not silently leave a surprising state |
| Each mapped DI name matches `^MRU[1-4]\.[ABCEFG]$`, and each mapped DO name matches `^MRU[1-4]\.LED$` | Names drive the mapping. `.D` is refused |
| Exactly one DI per machine and type, across all modules | A duplicate would make one press two |
| Exactly four LEDs, one per machine, each on channel 0 or 6 | The write allow-list (section 13.3) |
| A non-empty DI or DO name that does not match is fatal | Blank means unassigned. Any other name is a mistake |
| `min_on_s` at least 0, and below `held_warn_s`. `blink_on_s` and `blink_off_s` at least 0.5 | A config typo cannot wear out a relay |
| `agvs` has one entry today. `serial` matches `^agv[0-9]+$` | Section 18 explains how this grows |
| `mqtt.enabled` needs the credentials file to exist and have `username` and `password` | A clear message at start-up |
| `send_orders` needs `mqtt.enabled` | Otherwise it could never act |
| `credentials_file` must be outside the repo directory | Keeps the password out of git (contract section 1) |

`state_dir` and `log_dir`, when relative, resolve against `app.py`'s folder (`HERE`, `app.py:9`), never the
working directory. A Task Scheduler start from another folder would otherwise read an empty list as a normal first
run (section 6.5). `test_relative_state_dir_resolves_against_the_app_folder` pins this.

Contract values are constants in `station/contract.py`, not config: topic form, `version`, freshness 3 s,
resend 2 s, cancel watch 6 s, keepalive 10 s, reconnect 2 s. Changing one is a contract change. The requeue limit
of 3 (Q14) is also a constant there, so changing it is one line and contract 11.11.

`cycle_warn` is 0 until the owner has the relay rating. A positive value shows a maintenance warning when
a saved LED cycle count passes it (section 13.5).

## 5. Press detection

### 5.1 Where it runs

One `PressDetector` per module, fed on the poller thread by `on_sample(di, do, t)` and reset by
`on_offline()`. It sees every sample, which polling `snapshot()` would not. It is pure: tests feed it
lists and times. It only looks at channels with a valid name from config, so DI 6, 7, E, F and any
future blank channel cannot produce anything, and there is no `D` to map.

### 5.2 One channel's states

| State | Meaning | Next |
|---|---|---|
| `UNKNOWN` | Module offline or no sample yet | First sample: on goes to `BLOCKED`, off goes to `IDLE`. No press in either case |
| `BLOCKED` | On, but the rise was never seen, or the press was refused (5.4) | Off for `release_s` goes to `IDLE`. A channel stays here for as long as it is held. On past `held_warn_s`: set the stuck flag for the screen, once |
| `IDLE` | Seen off | On goes to `RISING`, stamps `t_first` |
| `RISING` | One on-sample seen | Next sample on, and `t - t_first >= min_on_s`: confirm (5.4), go to `HELD`. Next sample on, too soon: stay in `RISING`. Next sample off: go to `IDLE`, log `press_too_short` |
| `HELD` | Confirmed press still on | Off for `release_s` goes to `IDLE`. On past `held_warn_s`: set the stuck flag for the screen, once |

"Off for `release_s`" means two consecutive off-samples at least that far apart, so a bounce cannot
re-arm. `on_offline()` sets all channels to `UNKNOWN` and clears any `RISING`.

The state table gives the behaviours the owner asked about:

| Case | Result |
|---|---|
| Rising edge, held for two samples | One `Press` |
| Bounce: on, off, on within one cycle | Not visible, or one press. It cannot be two, because re-arming needs two off-samples |
| Single on-sample between two off-samples | No press. Logged as `press_too_short` |
| Button held for a long time | One press. Never repeats. Stuck flag at `held_warn_s` |
| Button already on at station start-up | `BLOCKED`. No press until released and pressed again |
| Module comes back online with a button on | `BLOCKED`. No press |
| Module comes back online with nothing on | `IDLE`. No press |
| Button pressed and released entirely during an outage | Not seen. No call. The press is lost, and the screen shows the module `OFFLINE` during it |
| Button pressed during an outage and held past the return | `BLOCKED`. No call. The operator must release and press again |
| Held through a whole trip and still held at close | No new call, because there is no new edge |
| Unassigned channel goes on | Nothing happens. The IO view still shows it, as today |

### 5.3 A press shorter than a poll

Nothing latches an input on the module that `PROTOCOL.md` documents, so the station sees only what is on
at the instant of the FC02 read. One cycle is `poll_s` 0.1 s plus two round trips.

| Press length | Result |
|---|---|
| Longer than two cycles (over about 0.25 s, to be measured) | Always seen as at least two on-samples. Always a call |
| Between one and two cycles | One or two on-samples. May or may not make a call |
| Shorter than one cycle | May be missed outright, with no record anywhere |

This is accepted, because the alternative is faster polling on a module with unknown limits. The operator
feedback is the LED or the screen: if neither responds, press again and hold slightly longer. A second
press is harmless, since one open call per machine means it is ignored once a call exists.

Do not lower `poll_s` to compensate without testing on the real modules. Reads are not known to be
limited, but nothing has measured the module at higher rates.

**S1 human step.** Read `press_samples` and `cycle_time` (section 16) for real presses by real operators. If
people's ordinary presses fall under two cycles, change the instruction printed by the button ("press and hold 1
second") before changing any timing.

### 5.4 Confirming a press

When a channel reaches its confirmation sample, the detector checks the other five buttons of that
machine in the same sample:

| Others of this machine | Result |
|---|---|
| All off | `Press(machine, type, t_first)` |
| Any on | No press. All on buttons of that machine go to `BLOCKED`. Log `press_ambiguous`, and the screen shows "MRU3: two buttons pressed, press one" for 10 s (R5) |

This is the only rule, and "on" counts `HELD` and `BLOCKED` alike. So a second button pressed while the first is
still on makes no press, and a stuck button disables that machine's other five buttons until it is released (Q13).
The screen says so: "MRU3: button C still on, other buttons do nothing until it is released". It needs no extra
state. `test_stuck_button_blocks_that_machines_other_buttons` pins this.

Different machines at once are independent presses, even on one module. Each creates its own call.

### 5.5 Ordering across modules

Polls of the two modules are not synchronised, so `t_first` values are up to one cycle apart.
`station-core` drains its queue each tick, sorts the batch by `(t_first, machine)`, and gives each its
sequence number at that point. Two presses within about 100 ms may come out in either real order. That
is accepted. Ties always resolve the same way, so tests are repeatable.

### 5.6 Ignored presses

A confirmed press from a machine with an open call is ignored, including while it is `cancelling`
(contract section 9). It is logged as `press_ignored` with the open call's sequence number, and the screen
counts it on that machine's row. It changes nothing else.

### 5.7 Polarity

The code assumes `True` means pressed. That is unproven on real inputs (`README.md:69`). If S1 finds them
inverted, add a `calling.press.active_low` key at that point and not before. With inverted inputs, every
button would show `BLOCKED` at start-up, which creates no calls and is visible on the IO view.

## 6. Call list and first come, first served queue

### 6.1 A call

```python
@dataclass
class Call:
    seq: int             # press order, never reused
    machine: str         # "MRU1".."MRU4", or None for an adopted id that cannot be parsed
    type: str | None     # "A".."G" without D; None only for an adopted call
    agv: str | None      # "agv1" once sent
    state: str           # see 6.2
    order_id: str | None # None until first sent
    shown: bool          # contract 6.1: state.orderId has equalled order_id. Saved at once
    cancelling: bool     # contract section 9
    adopted: bool        # section 9. Never sent, never requeued
    requeues: int        # consecutive mapping row 4 requeues, see 6.3
    send_stop: str | None # why sending has stopped until a person acts, see 6.3 and 8.2
    pressed_at: str      # wall clock, for display and logs only
    note: str            # last reason shown on screen
```

### 6.2 States

Open states (in the list, and blocking that machine's button):

| State | Meaning | LED | Cancel from screen |
|---|---|---|---|
| `QUEUED` | Waiting, or an order sent but not yet accepted | blink | Yes |
| `TO_PICKUP` | Accepted, horn or driving to `ATT` | blink | No |
| `AT_PICKUP` | At `ATT`, waiting for trolley and START | blink | No |
| `TO_MACHINE` | First START passed | solid | No |
| `AT_RELEASE` | At `MW-n`, waiting for trolley removal and START | off | No |
| `TURNING` | Second START passed, through the U-turn | off | No |
| `AT_ATTACH` | At `ME-n`, waiting for full trolley and START | off | No |
| `RETURNING` | Third START passed, going home | off | No |

Terminal states (moved to `recent`, LED off, button live again):

| State | Reached by |
|---|---|
| `CLOSED` | Mapping row 3 |
| `ABORTED` | Mapping row 2 or 5, or row 4 on an adopted call (section 9). Raises a screen banner until acknowledged, saved across a restart (6.5) |
| `CANCELLED` | Deleted from the queue on a cancel, with or without a sent order |

Transitions out of an open state come only from the mapping table (section 7) and the cancel rules in
6.4. There is no way to edit a state from the screen. A state can jump: QoS 0 may lose messages, and each
row reads one message, so `TO_PICKUP` to `AT_RELEASE` is legal. The code must not check for "valid next
state". `test_any_state_may_jump_to_any_row` pins this.

### 6.3 Queue

- A confirmed press with no open call for that machine appends a `QUEUED` call with the next `seq`, and
  saves before anything else happens.
- The head is the lowest `seq` in `QUEUED` with `cancelling` false. A call with `send_stop` set is still the
  head: it is not sent, and later calls do not overtake it (Q15).
- Requeue (mapping row 4) keeps `seq`, so the call keeps its place. It sets `shown` false and clears
  `order_id` so that a new one is generated at the next send. It also adds 1 to `requeues`.
- **Requeue limit.** With an E-stop pressed or the chain open at home, `NOT_READY` can stay empty, so without a limit a
  waiting call could cycle horn, cancel and `HOLDOFF` until a person clears it. The AGV latches `TORQUE_TIMEOUT` for
  that case, and this is the station's own layer for any other cause. When `requeues` reaches 3 (Q14), set `send_stop`,
  stop sending that call, and raise a red banner: "MRU3: departure cancelled 3 times: <reason>. Check the AGV, then
  acknowledge to retry." Acknowledging clears `requeues` and `send_stop`. A call that gets past the warning cannot
  reach row 4 again, so "consecutive" needs no other reset. `requeues` and `send_stop` are saved.
- Only one call per AGV can be past `QUEUED` (free check 6).
- The `recent` list keeps the last 20 terminal calls, for the screen.

### 6.4 Cancel (contract section 9)

Cancel is accepted only for a call in `QUEUED`. Anything else returns 409 and the screen shows why.

```text
cancel request
  order_id is None             -> CANCELLED, saved. Done.
  else                         -> cancelling=True, saved. Stop sending. t0 = monotonic now.

while cancelling, on each fresh non-STARTUP state for this AGV, first match wins:
  instantActionStates has cancel-<orderId> with a final status
       FINISHED                -> CANCELLED
       FAILED, CANCEL_REFUSED  -> cancelling=False, restore real state from the table,
                                  note "too late to cancel"
       FAILED, NO_ORDER_TO_CANCEL -> CANCELLED
  state.orderId == order_id, nodeStates not empty
                               -> send cancelOrder every 2 s, same actionId, until the rule above fires
  state.orderId == order_id, nodeStates empty
                               -> run the mapping table. Row 3 closes; row 4 gives CANCELLED (R3);
                                  row 5 gives ABORTED
  state.orderId != order_id, now - t0 > 6 s
                               -> CANCELLED
no fresh state                 -> wait. Nothing concludes without a state (R2)
```

The cancel result is read before `nodeStates`, because the contract's "Cancelled" example has them empty and would
otherwise reach row 5 and tell a person who cancelled a call to recover a trip by hand. It is also why a restart with
`cancelling` saved ends correctly. A `STARTUP` state can carry `orderId ""` while the order may still be active on the
job, so it counts as neither result nor absence. `test_cancelling_call_with_finished_cancel_is_cancelled` and
`test_cancel_watch_ignores_startup` pin these.

`cancelOrder`'s `actionId` is `cancel-<orderId>`, so the AGV acts once however many times it is resent. If
the station restarts while `cancelling`, `cancelling` is saved and `t0` restarts, which only makes the
watch longer. While any sent call is `cancelling`, dispatch holds back (R4).

`cancelOrder` is not a stop command, and no other path sends it.
`test_cancel_order_only_for_a_cancelling_call_with_order_shown` pins this. Stopping is physical (contract
section 9).

### 6.5 Persistence

File: `state/calls.json`. Saved by `station/persist.py` on every change to a call, on `station-core` only.

```json
{
  "schema": 1,
  "next_seq": 17,
  "calls": [
    { "seq": 16, "machine": "MRU3", "type": "C", "agv": "agv1", "state": "TO_MACHINE",
      "order_id": "MRU3-20261105T081530", "shown": true, "cancelling": false,
      "adopted": false, "requeues": 0, "send_stop": null,
      "pressed_at": "2026-11-05T08:15:29", "note": "" }
  ],
  "recent": [],
  "recent_order_ids": ["MRU3-20261105T081530"],
  "next_banner_id": 4,
  "banners": [
    { "id": 3, "kind": "aborted", "seq": 15, "text": "MRU2 trip aborted at ATT. ...",
      "raised_at": "2026-11-05T08:02:11" }
  ]
}
```

`banners` holds every banner that waits for an acknowledge (trip aborted, sending stopped, bad saved file), saved like
a call, so a restart cannot clear one silently. `test_abort_banner_survives_restart` pins this. Banners that clear
themselves when the condition ends, such as `LED_MISMATCH`, are not saved.

**Atomic write.** Write `calls.json.tmp` in the same directory, `flush`, `os.fsync`, then
`os.replace` onto `calls.json`. On Windows `os.replace` can fail with `PermissionError` while another
process (a virus scanner, an editor) holds the file. Retry up to 5 times over 500 ms. If it still fails,
keep running in memory, show a red "call list not saved" banner, and retry on the next change and every
10 s. A failed save never stops a press being registered.

**Load.** At start-up, before any poller starts:

| File | Result |
|---|---|
| Missing | Empty list. Normal first run |
| Valid | Load it. Delete any leftover `.tmp` |
| Bad JSON, wrong `schema`, or a call failing validation | Rename to `calls.bad-<timestamp>.json`, start empty, and show a banner until acknowledged: "saved call list could not be read". An active order is then adopted (section 9). Machines whose calls were lost must press again |

Monotonic times are never saved. `shown` is saved before the mapping's other effects, since contract 6.1
depends on it across a restart. `test_shown_is_saved_before_the_state_change_is_published` pins it.

## 7. Mapping AGV state to call state

`station/mapping.py` codes contract 6.1 as written, first match wins. It is a pure function:

```python
def map_state(call_order_id, shown, state) -> Row  # Row(number, call_state, led, what)
```

Do not re-derive the table here. The contract is the source. These are the points an implementer can get
wrong:

| Point | Rule |
|---|---|
| Which call | Only the one call with `order_id` set and not terminal. A queued call that has no `order_id` is not mapped |
| `STARTUP` | The table does not run. The `state` still counts as fresh for link display, but free check 3 fails, so nothing is sent. The screen shows "AGV starting" |
| AGV plan R3 | While the bridge has no fresh job data it publishes `STARTUP`, so a bridge restart cannot look like row 2 |
| `shown` | Set and saved the first time `state.orderId` equals `O`, before running the rows |
| Rows 1 and 2 | `state.orderId != O`. Row 2 fires only with `shown` true |
| Row 3 | `nodeStates` empty and `lastNodeSequenceId == 8`. This closes the call even if `NOT_READY` shows, as in the "Closed" example |
| Row 4 | Match `DEPARTURE_CANCELLED` by its `orderId` reference equal to `O`. An error for an older id does not count. The requeue limit (6.3) and the adopted-call rule (section 9) act on the result, outside the table |
| Rows 6 to 12 | Read by action id: `O:ATT`, `O:MW`, `O:ME`. A missing action reads as "any other", which gives row 12 |
| Row order | ME before MW before ATT, so the latest stage wins |
| Lost message | A later message catches up, even as far as `CLOSED`. No code may wait for an intermediate state |
| No fresh state | No row runs. The call state freezes, and the screen shows "AGV link lost" over it |
| `AGV_HOLD` and `fieldViolation` | Never change the call state. Shown beside it |
| `START_REFUSED` | Never changes the call state. The reason is shown (section 14.5) |
| AGV plan R2 | The real abort message also carries `AGV_FAULT` and a `FAULT` reason. Row 5 reads the same with or without them. Test both |
| `powerSupply` | `stateOfCharge` and `charging` ignored and never displayed (contract section 5). `batteryVoltage`, when sent, is displayed only, as the AGV's drive voltage (owner, 2026-12-03, section 14 below). The station decides nothing from it |
| `loads` | Displayed only: three values, "no trolley", "trolley", "unknown". The station takes no decision from it |

The table is pinned twice: `test_mapping_every_contract_example` runs each JSON example of contract 6.2
through the function, and the fake AGV runs a whole trip through it (`test_full_trip_call_states_in_order`). The
function does not know about `cancelling`, so that test expects row 5 for the "Cancelled" example, as contract 6.1
says. The rule that reads the cancel result first is in section 6.4, with its own test. The tests parse the examples
out of the contract text in this file, between the heading line that matches `^## Interface contract$` in multiline
mode and the end of the file, so they cannot drift from it.

## 8. Dispatch and the AGV-free check

### 8.1 The AGV view

`station-core` keeps one `AgvView` per configured serial, fed only by messages on that AGV's topics:

| Field | Set by |
|---|---|
| `connection` | Latest retained `connection` message. `None` until one is seen, and after the broker restarts until a new one arrives. Cleared on each station reconnect, so only a message from the current session counts |
| `last_state` | Latest valid `state` |
| `last_state_t` | `time.monotonic()` at receipt, on the station. Never the message `timestamp` |
| `last_header_id` | `headerId` of the latest valid `state`, used as `seenStateHeaderId` (R6) |
| `link` | `mqtt_off`, `broker_down`, `no_state`, `stale`, `fresh` |

### 8.2 AGV free (contract section 8)

Pure function: `agv_free(view, calls, now) -> list[str]`, returning the reasons it is not free. An empty
list means free. The reasons appear on the screen word for word.

| # | Condition | Reason when false |
|---|---|---|
| 1 | `connection.connectionState == "ONLINE"` | `CONNECTION_NOT_ONLINE` |
| 2 | `now - last_state_t <= 3.0` | `STATE_STALE` |
| 3 | `operatingMode == "AUTOMATIC"` | `NOT_AUTOMATIC` |
| 4 | `nodeStates` and `edgeStates` empty | `ORDER_ACTIVE` |
| 5 | `errors` has no `NOT_READY` | `NOT_READY` plus each `reason` reference |
| 6 | No call on this AGV past `QUEUED` | `CALL_ACTIVE` |
| Plan R4 | No sent call on this AGV is `cancelling` | `CANCEL_PENDING` |

There are deliberately no further checks. The station does not read `loads`, `safetyState` or any other
field to decide. `test_free_ignores_loads_and_safety_state` pins this. If such a field looks wrong, the
AGV refuses, which is safer and has one authority.

The refusal errors are not in the list. The station reads a refusal whose `orderId` reference equals the head call's
id, and acts on its `errorType`:

| Refusal | Station |
|---|---|
| `DEPARTURE_REFUSED`, `STALE_ORDER` | Retryable. Shown on the screen, and the station keeps resending, because contract section 8 says refused means nothing is stored. Resending cannot cause more than a refusal. Either one is a race or a passing condition, and `NOT_READY` holds it back if it lasts |
| Any other: `VALIDATION_FAILURE`, `INVALID_ORDER_ACTION`, `SAME_ORDER_UPDATE_ID`, `OTHER_ORDER_ACTIVE`, `MOBILE_ROBOT_NOT_AVAILABLE`, `START_NODE_OUT_OF_RANGE`, `NO_ROUTE_TO_TARGET` | Not retryable. Set `send_stop` on the call, stop sending it, and raise a red banner: "MRU3 refused by the AGV: <errorType> <reason>. Cancel the call, or fix it and acknowledge to retry." |

Without this, a refusal with no matching `NOT_READY` reason, such as `NO_ROUTE_TO_TARGET`, leaves the AGV reading as free,
so the head call is resent every 2 s for ever and each resend compiles a route in the AGV's tick. No call behind it
could go, and nothing would say so. Later calls do not overtake a stopped call (Q15).

Sending resumes only after a person acts. Cancel works as usual (6.4). Acknowledge clears `send_stop` and `order_id`, so
the next send is a new attempt with a new id (contract section 2): the old error stays in `errors` until the next
accepted order, and only an error with the current id counts. A race such as the selector leaving AUTO just before a
send also stops sending until someone acknowledges. That is accepted, because it costs a look and moves nothing.

The AGV plan (section 9.2) notes the compile may run per message. S8 measures that with the AGV plan's P7 step 10.

### 8.3 Sending

On each `station-core` tick, and at once on a press or a `state`:

```text
if not send_orders or not mqtt connected: do nothing
for each configured AGV:
    head = lowest seq QUEUED call, not cancelling, for which this AGV is chosen
    if head is None or head.send_stop or head.adopted or agv_free(...) is not empty: continue
    if head.order_id is None: generate and SAVE it, then proceed
    if never sent, or now - last_send_t >= 2.0: publish the order
```

- Each publish has `headerId` +1, a new `timestamp`, the same `orderId`, and the newest
  `seenStateHeaderId`. The `nodes` and `edges` are built from the table once and are identical on every
  send, so a duplicate is ignored by contract section 8, check 2.
- Sending stops when `state.orderId` equals the id (the call is then shown and past `QUEUED` on the next
  rows), when the AGV stops being free, or on cancel. It resumes with the same id when free again. It also
  stops, until a person acts, on `send_stop` (6.3, 8.2).
- The first send is at most one tick after the AGV becomes free. Since `agv_free` needs a state within 3 s
  and the AGV publishes at least once per second, a current `seenStateHeaderId` is always available.
- `last_send_t` is in memory only. After a restart the first send can happen as soon as the AGV is free.
- The station never sends to a non-free AGV, even once, for a test. `tools/test_sender.py` is the tool for the
  AGV plan's refusal tests (section 3.2).
- Log the first send of each id and each change of refusal reason, not every resend (section 16).

### 8.4 Which AGV

`choose_agv(call, views)` returns the first configured AGV. It is one function with one line today, and
exists so that section 18 has a place to grow. Nothing else in the code names `agv1`.

### 8.5 The `orderId` generator

`MRUn-YYYYMMDDTHHMMSS`, local station time as in the contract's example, when the order is created (first
send of an attempt). If the id is in `recent_order_ids` (last 50), add one second and check again (R7). This
covers both a repeat within a second and the station clock being stepped backward. The AGV treats the id
as opaque (AGV plan R7), and only the station reads the machine from it (section 9).

## 9. Reconciling after a restart

The AGV notices nothing when the station restarts, and the station sends nothing until it has a fresh
`state` (contract section 9). The sequence at start-up:

1. Load `state/calls.json` (section 6.5). No call changes state yet.
2. Start the pollers. Baselines set every button to `BLOCKED` or `IDLE`, so nothing held creates a call.
3. Compute LED intent from the saved states and assert it (section 13.4).
4. Connect to the broker and subscribe. The retained `connection` arrives. The screen shows "waiting for
   AGV state". All saved calls show their saved state, marked "not confirmed yet".
5. On the first valid non-`STARTUP` `state`, reconcile as below. After that, normal running.

| Saved situation | First fresh `state` | Result |
|---|---|---|
| No call past `QUEUED`, AGV idle | `orderId` is old or empty, no `nodeStates` | Nothing changes. Dispatch starts |
| Call past `QUEUED`, `shown` | Same `orderId`, order active | Table gives its real state, however far it moved |
| Call past `QUEUED`, `shown` | Same `orderId`, `nodeStates` empty, `lastNodeSequenceId` 8 | Row 3, `CLOSED`, even though nobody watched |
| Call past `QUEUED`, `shown` | Same `orderId`, `nodeStates` empty, `errors` has `DEPARTURE_CANCELLED` for this `orderId` | Row 4, requeued: same `seq`, new id. The error stays until the next accepted order, so this is how a restart after a cancelled warning looks. `test_restart_after_cancelled_warning_requeues` pins it |
| Call past `QUEUED`, `shown` | Same `orderId`, `nodeStates` empty, any other sequence | Row 5, `ABORTED` |
| Call past `QUEUED`, `shown` | Different or empty `orderId` | Row 2, `ABORTED`: the AGV restarted and lost it |
| `QUEUED` with `order_id` set, not `shown` | Same `orderId` | Now shown. The table gives its real state |
| `QUEUED` with `order_id` set, not `shown` | Different or empty `orderId` | Row 1, stays `QUEUED`. Resumes with the same id. The AGV rejects a stale copy by check 4 |
| Saved `cancelling` | Any | Section 6.4, with a new 6 s watch |
| No matching call | `orderId` set, `nodeStates` not empty | Adopt, below |
| No matching call | `orderId` set, `nodeStates` empty | Nothing. It is an old finished order |

**Adopting an active order the station does not know** (contract section 9). The saved list was lost or
bad, or someone sent an order by hand. Parse `^MRU([1-4])-\d{8}T\d{6}$`.

| Parse | Result |
|---|---|
| Matches | New call, `adopted` true, `machine` from the id, `type` `None` (screen: "type unknown"), `shown` true, first in the list, state from the table |
| No match | New call, `adopted` true, `machine` `None` (screen: "unknown machine", order id shown). LED intent none |

If that machine already has another open call, keep both and show a warning. Do not close either: a person
must look. Free check 6 and 4 still hold dispatch back until the adopted call ends. Adoption is by machine
and id only. The station never sends anything because it adopted a call. So an adopted call that reaches row 4 closes
as `ABORTED` with a banner and never requeues, and the machine presses again if it still wants a trolley.
`test_adopted_call_row_4_does_not_send` pins this.

**The AGV restarts** with the station running: the `state` shows `STARTUP`, and the table does not run. Then
`orderId` is `""`, and row 2 aborts a shown call. Queued calls wait. The AGV is "not at home" until someone
presses At home, which shows as `NOT_READY` with `NOT_AT_HOME`.

**The broker restarts.** Retained messages are gone (`persistence false`). Free check 1 fails until the AGV
reconnects and republishes `ONLINE`. Call states freeze until state returns.

## 10. MQTT client

### 10.1 Dependency: paho-mqtt 2.1.0

| Option | For | Against | Verdict |
|---|---|---|---|
| `paho-mqtt` | Pure Python, one package, widely used, supports MQTT 3.1.1, QoS 0 and 1, keepalive and reconnect. The AGV plan picks the same version (O12), so both ends behave alike | One new dependency | **Chosen** |
| Writing a small MQTT client on `socket` | Stays standard library only | QoS 1 subscribe, retained delivery, keepalive and reconnect are a protocol implementation to own and test, in a system where an order moves a vehicle | No |
| Subprocess around `mosquitto_pub` and `mosquitto_sub` | No Python dependency | A process per order, no real link state | No |

`paho-mqtt==2.1.0` comes from general knowledge. Verify it on S4's first install, and if it changes,
change the AGV plan too. Paho's version 1 and 2 callback APIs differ, so the client is created with
`mqtt.CallbackAPIVersion.VERSION2`.

**The standard-library claim.** The monitor stays standard library only. `paho` is imported only inside
`station/link.py`, and that module is imported only when `calling.mqtt.enabled` is true. `README.md:27`
changes to: "Python 3.11. The monitor uses only the standard library. Calling with MQTT also needs
`requirements-station.txt`." `test_monitor_imports_only_the_standard_library` starts `app.py` in a
subprocess with `calling` off, and checks `sys.modules` for `paho`, `station` and `dio_write`.

Install: `python3.11 -m pip install -r requirements-station.txt`. The PC has internet through the hotspot.
`python3.11` is a Store build, so `pip` installs to the user site. If the app later runs from Task
Scheduler, it must run as that same user (Q8).

### 10.2 Client settings (contract section 1)

| Setting | Value |
|---|---|
| Client id | `gvi-station` |
| Username, password | `station`, from `credentials_file`, never logged |
| Protocol | `mqtt.MQTTv311` |
| Clean session | true |
| Keepalive | 10 s |
| Reconnect | `reconnect_delay_set(2, 2)` |
| Last will | None. The station has none |
| Subscriptions | `vda5050/v3/gvi/+/state` QoS 0, `vda5050/v3/gvi/+/connection` QoS 1 |
| Publishes | `.../<serial>/order` QoS 0 retain false, `.../<serial>/instantActions` QoS 0 retain false |

Built from `agvs[i].manufacturer`. A message for a serial not in config is dropped and logged once. `retain`
is a literal `False` in the only `publish` call in `link.py`, and `test_nothing_is_ever_published_retained`
checks it on a real broker.

### 10.3 `station/link.py`

```python
class MqttLink:
    def __init__(self, settings, on_event, client_factory=None): ...
    def start(self): ...          # connect_async, loop_start
    def stop(self): ...           # disconnect, loop_stop
    def connected(self) -> bool: ...
    def publish(self, serial, topic, payload_dict) -> bool: ...
```

- `on_event` puts `("mqtt_connected")`, `("mqtt_disconnected", reason)` and `("mqtt_message", topic,
  bytes, retain_flag, monotonic_t)` on the core queue. JSON is parsed in `station-core`, not on the paho
  thread.
- `publish` returns `False` without touching paho when not connected. `headerId` counters live per topic in
  `MqttLink`, +1 on each send and starting from 0 at process start.
- On every connect, including reconnects, subscribe again in `on_connect`. Clean session means that the
  broker has forgotten them.
- `client_factory` lets unit tests inject a fake with no broker.

**No offline queue (contract section 1).** The contract says a publish while disconnected is dropped.
`publish` checks `connected()` first, but there is a small window in which paho thinks it is connected, and
paho's own buffering on disconnect is not something I have verified for 2.1.0.
`test_no_publish_while_disconnected_is_delivered_later` proves the real behaviour: stop the broker, publish,
restart the broker, and assert that nothing arrives. If it fails, clear the buffer or recreate the client on
disconnect. Even then the AGV's check 4 refuses it (`STALE_ORDER`), but the station must not depend on that.

### 10.4 Reconnect and what each failure looks like

| Event | Link state | Effect |
|---|---|---|
| Station starts, broker down | `broker_down` | Retry every 2 s. Calls still register from buttons |
| Broker refuses credentials | `broker_down`, with "bad credentials" | Keep retrying at 2 s, log once. Screen shows the reason |
| Connected, no `connection` message yet | `no_state` | Not free |
| Connected, `state` older than 3 s | `stale` | Not free, call state frozen, "AGV link lost" |
| Broker drops | `broker_down` | Same. `AgvView.connection` cleared |
| Reconnected | `no_state` until fresh | Table catches up (contract section 9) |
| `CONNECTION_BROKEN` | `stale` once state ages | Displayed. Arrives about 15 s after silence (contract section 9), so state age is what the screen acts on, within 3 s |

The freshness clock is `time.monotonic()`, so a Windows clock change cannot affect it. No rule compares a
message timestamp with a clock (contract section 1).

### 10.5 Message checks on receipt

| Check | On failure |
|---|---|
| Topic matches a configured serial | Drop, log once |
| JSON object with required fields of the state schema, as a plain key check | Drop, log once per kind, does not refresh freshness (R8) |
| `manufacturer` and `serialNumber` match the topic | Same |
| `version` starts with `3.` | Same |

Full JSON schema validation runs in tests only, with `VDA5050/json_schemas` if present and `jsonschema`
installed, as in the AGV plan's `test_vda_schema.py`. Unknown keys are ignored.

## 11. Broker on Ubuntu

Since the handover (`docs/plans/UBUNTU-HANDOVER-PLAN.md`) the broker runs on the Ubuntu station PC. All of this is a
**human step with sudo**. Not yet run on this PC: correct this section with what actually happened. The Windows
install of 2026-11-06 is kept in 11.6, because B1 to B4, B11 and B12 were passed there.

### 11.1 Install

1. `192.168.2.250/24` must be on `br0` (`ip -4 addr show br0`). The listener cannot start without it. The station PC
   keeps `.250` (owner, 2026-11-24): it does not take over the Windows PC's `.5`.
2. `sudo apt install mosquitto mosquitto-clients` (Ubuntu 22.04: 2.0.11). Installed 2026-11-24, then
   `sudo systemctl disable --now mosquitto`, because the stock config listens on localhost.
3. `sudo mkdir -p /etc/mosquitto/gvi /etc/gvi-station`. Everything secret lives there, outside both repos.

### 11.2 Files

| Repo file | Goes to | Owner, mode |
|---|---|---|
| `broker/mosquitto.conf.example` | `/etc/mosquitto/mosquitto.conf`, replacing the stock file whole | `root:root`, 0644 |
| `broker/acl.example` | `/etc/mosquitto/gvi/acl` | `root:mosquitto`, 0640 |
| (made by `mosquitto_passwd`) | `/etc/mosquitto/gvi/passwd` | `root:mosquitto`, 0640 |
| (written by hand) | `/etc/gvi-station/station-mqtt.json`, `{ "username": "station", "password": "..." }` | `root:gvipc-evo-sta`, 0640 |
| `broker/mosquitto.override.conf` | `sudo systemctl edit mosquitto` | |

The stock `mosquitto.conf` sets `persistence true`, and its `include_dir` would let a file in `conf.d` add a
listener, so the example replaces it whole. Keep the line `listener 1883 192.168.2.250`. It must be the only listener:
no loopback, and no default on all addresses. The PC also has a Wi-Fi link, and the broker must not be on it.

The ACL is the same as on Windows (contract section 1). The `agv2` lines are added when AGV 2 arrives (section 18).
`station` cannot read `order` or `instantActions`, so a watcher logged in as `station` would make "no order sent" pass
whatever happened. For diagnosis and for every hardware test, watch as user `watch`, which reads all four topics and
publishes nothing:

```text
mosquitto_sub -h 192.168.2.250 -u watch -P ... -t "vda5050/v3/gvi/#" -v
```

Passwords: a `passwd` written by Windows' 2.1.2 does **not** work with Ubuntu's 2.0.11 (seen 2026-11-24). Its `$7$`
hashes carry a 64-byte salt and 1000 iterations, and 2.0.11 logs `Unable to decode password salt for user ...,
removing entry` for every user, so nobody can log in. Make the file again with the same passwords: `station`'s from
`/etc/gvi-station/station-mqtt.json`, `agv1`'s from the vehicle's `~/.amr/station-mqtt.json`, so neither end changes.
`watch` got a new password on 2026-11-24. By hand:

```text
sudo mosquitto_passwd -c /etc/mosquitto/gvi/passwd station
sudo mosquitto_passwd /etc/mosquitto/gvi/passwd agv1
sudo mosquitto_passwd /etc/mosquitto/gvi/passwd watch
sudo chown root:mosquitto /etc/mosquitto/gvi/passwd && sudo chmod 640 /etc/mosquitto/gvi/passwd
```

Mosquitto starts as root, reads the files, then runs as user `mosquitto`, and reads them again on a reload, so the
group must be `mosquitto`. On Windows the service could not read a `passwd` made by another user (11.6); check the
same here with `sudo systemctl restart mosquitto` after every password change. Do not put any password in a repo, a
log or a chat.

### 11.3 Firewall

`ufw` is active on this PC. Inbound 1883 only from the two AGV addresses, to this address only:

```text
sudo ufw allow in on br0 proto tcp from 192.168.2.110 to 192.168.2.250 port 1883 comment 'GVI MQTT agv1'
sudo ufw allow in on br0 proto tcp from 192.168.2.120 to 192.168.2.250 port 1883 comment 'GVI MQTT agv2'
sudo ufw status verbose
```

Default incoming must be deny. The station's own connection to 192.168.2.250 stays on the PC (loopback traffic is not
filtered by these rules). Module traffic is outbound and needs no rule (`PROTOCOL.md:95`). Frames bridged between the
old Windows PC on `enp2s0` and the switch are not filtered, because `br_netfilter` is not loaded: keep it that way.

### 11.4 Service

```text
sudo systemctl edit mosquitto        (paste broker/mosquitto.override.conf)
sudo systemctl enable --now mosquitto
systemctl status mosquitto
ss -ltnp | grep 1883
```

The listen line must show `192.168.2.250:1883` and nothing else. With `ignore-carrier: true` on `br0` (handover plan,
D8) the address stays when both cables are out, so the broker should start at boot regardless. If it does not, the
override retries every 5 s without giving up. B8 and B9 test it. Do not add a second listener to work around it.

Also unverified: what a running broker does when the link drops and returns. B10 tests it.

### 11.5 Checks (S3's done-when)

All twelve must be run again on this PC, whatever passed on Windows.

| # | Do | Expected |
|---|---|---|
| B1 | `mosquitto_sub -h 192.168.2.250 -u station -P ... -t vda5050/v3/gvi/agv1/state` | Connects and waits |
| B2 | Same with a wrong password, and with no credentials | Refused |
| B3 | `mosquitto_pub` as `station` to `.../agv1/state`, with a `sub` on it | The publish is dropped by the ACL |
| B4 | Connect from `127.0.0.1` | Refused: no listener |
| B5 | From a phone or laptop on the hotspot, try port 1883 on the PC's Wi-Fi address | Refused or timed out |
| B6 | From a LAN address other than the two AGV addresses, try 192.168.2.250:1883 | Blocked by the `ufw` rule. The old Windows PC on `enp2s0` is such an address |
| B7 | Publish a retained message to `connection` as `agv1`, restart the service, subscribe | Retained message is gone (`persistence false`) |
| B8 | Reboot the PC with the cables in | Listening on 192.168.2.250 after boot |
| B9 | Reboot with the cables out, plug them in | Listening again, or the documented manual step |
| B10 | Pull and refit the switch cable with a client connected | Record what happens |
| B11 | `mosquitto_sub` as `watch` on `vda5050/v3/gvi/#`. `mosquitto_pub` as `station` to `.../agv1/order`, to a test payload with the AGV bridge not connected | The watcher shows it. Without this, no "no order sent" result can be trusted |
| B12 | `mosquitto_pub` as `watch` to `.../agv1/order`, with the watcher still on | The publish is dropped by the ACL: the watcher shows nothing |

**Results on this PC (Mosquitto 2.0.11, listener 192.168.2.250):**

- **Passed, 2026-11-24:** B1 to B4, B11 and B12.
- **B7, 2026-11-24, passed:**
  - With AGV 1 connected, `{"b7test": true}` was published retained to `vda5050/v3/gvi/agv1/connection` as `agv1`, under client id `b7-test`. A `--retained-only` subscribe as `watch` returned it.
  - `sudo systemctl restart mosquitto` at 11:57:52 WIB.
  - Nine seconds later the retained message was AGV 1's own new ONLINE (headerId 17, sent 3 s after the restart). The test message was gone.
  - AGV 1 and the station reconnected on their own. The station showed agv1 ONLINE with a fresh state.
  - The station drops the test payload as an invalid connection message, so it never changed the station's view of agv1.
- **Not yet run:** B5, B6, B8, B9 and B10.

### 11.6 History: the broker on Windows (2026-11-06 to the handover)

Kept for the record. Mosquitto 2.1.2, installed in `C:\Program Files\mosquitto`, with the config there and the
secrets in `C:\ProgramData\gvi-station\mosquitto\`. The same `listener`, ACL and settings as above.

- `mosquitto_passwd` left `passwd` readable only by the user who ran it. The service ran as SYSTEM, so at its next
  start it logged `Unable to open pwfile` and stopped. The fix was `takeown /F "C:\ProgramData\gvi-station" /A /R /D Y`
  and `icacls "C:\ProgramData\gvi-station\*" /reset /T`, then a restart.
- Firewall: `New-NetFirewallRule` inbound TCP 1883 to 192.168.2.5 from 192.168.2.110 and .120, for
  `mosquitto.exe`, any profile.
- Service: `sc.exe config mosquitto start= delayed-auto` and
  `sc.exe failure mosquitto reset= 86400 actions= restart/5000/restart/10000/restart/30000`.
- Passed there: B1 to B4, B11 and B12. Never done: B5 to B10.

## 12. Orders for MRU1 to MRU4

`station/orders.py` builds exactly the shape in contract section 2. The contract's machine table is one
dict, and nothing else knows it:

```python
MACHINES = {
    "MRU1": ("MW-1", "ME-1"),
    "MRU2": ("MW-2", "ME-2"),
    "MRU3": ("MW-3", "ME-3"),
    "MRU4": ("MW-4", "ME-4"),
}
```

| sequenceId | Item | For MRU1 | For MRU2 | For MRU3 | For MRU4 | Action |
|---|---|---|---|---|---|---|
| 0 | Node | `HOME-N` | `HOME-N` | `HOME-N` | `HOME-N` | none |
| 1 | Edge | `HOME-N:ATT` | `HOME-N:ATT` | `HOME-N:ATT` | `HOME-N:ATT` | none |
| 2 | Node | `ATT` | `ATT` | `ATT` | `ATT` | `<orderId>:ATT` |
| 3 | Edge | `ATT:MW-1` | `ATT:MW-2` | `ATT:MW-3` | `ATT:MW-4` | none |
| 4 | Node | `MW-1` | `MW-2` | `MW-3` | `MW-4` | `<orderId>:MW` |
| 5 | Edge | `MW-1:ME-1` | `MW-2:ME-2` | `MW-3:ME-3` | `MW-4:ME-4` | none |
| 6 | Node | `ME-1` | `ME-2` | `ME-3` | `ME-4` | `<orderId>:ME` |
| 7 | Edge | `ME-1:HOME-N` | `ME-2:HOME-N` | `ME-3:HOME-N` | `ME-4:HOME-N` | none |
| 8 | Node | `HOME-N` | `HOME-N` | `HOME-N` | `HOME-N` | none |

Every action is `waitForTrigger`, `blockingType: "HARD"`, `actionParameters: [{"key": "triggerType",
"value": ["LOCAL"]}]`. Note that `value` is an array. All nodes and edges have `released: true`, and every
item has `actions`, `[]` when empty. `orderUpdateId` is always 0.

The U-turn is not on the wire. MRU1 to MRU3 turn mid-line (`UT-MRUn`) and MRU4 turns at the tape end
(`U-MRU`), and the AGV looks this up in its own mission. The trolley type is not on the wire either.
`test_order_never_contains_the_trolley_type` builds an order for each type and compares.

`build_order(machine, order_id, agv, header_id, seen_state_header_id, now_utc)` returns a dict. Header fields
vary per send. `nodes` and `edges` must be identical across sends of one id, and
`test_resend_changes_only_the_header_and_seen_state` pins it, because the AGV's duplicate check compares them
(contract section 8, check 2).

`build_cancel(order_id, agv, header_id, now_utc)` returns the contract section 4 message with `actionId`
`cancel-<orderId>`.

`home_node` and `attach_node` come from the AGV's config entry, not from literals, so that AGV 2 can have its
own (section 18). The AGV checks the shape strictly, and any other shape is refused with
`VALIDATION_FAILURE`.

`timestamp` is UTC, `YYYY-MM-DDTHH:mm:ss.fffZ`, for logs only. Python's `isoformat` does not produce this form
by itself, so `orders.utc_stamp(now)` formats it and `test_timestamp_format` pins it.

## 13. LED driver

### 13.1 What the LED means

| Period | LED | Source |
|---|---|---|
| Order received (button press registered, `QUEUED`), through `TO_PICKUP` and `AT_PICKUP`, until the AGV leaves pickup | Blink | Owner |
| `TO_MACHINE`, while the AGV is coming to the machine | Solid | Owner |
| From arrival at `MW-n` onward, and with no open call | Off | **Assumption (Q1, contract 11.1)** |
| `cancelling` | Blink (R1) | Plan reading |
| Terminal call | Off | Contract 6.1 |
| AGV link lost | Whatever the frozen call state says | Contract 6.1. The screen shows the link loss, not the LED |

"Leaves pickup" on the wire is `O:ATT` `FINISHED`, which the AGV sets when the warning ends and it starts to
move, not at the press (contract section 5). The LED column in `station/mapping.py` is the only place that holds
this. `station/leds.py` turns intent (`off`, `blink`, `solid`) and a clock into a desired boolean.

All blinking LEDs share one phase, taken from `time.monotonic()`, so they do not switch at scattered moments and
the code is simple.

### 13.2 The Modbus connection question

The module's limit on TCP clients is unknown (`PROTOCOL.md:584`). The only proven pattern is one client at a time,
and the polling connection is open all the time (`engine.py:100`).

| Option | Result |
|---|---|
| Second connection for writes | Untested with the module, and would run concurrently with the poller. **No** |
| Connect per write, as `do_on.py:15` does | Same concern, while the poller is connected, and adds reconnect churn at every blink. **No** |
| Write on the poller's socket, between read cycles | One client, one in-flight request, no change to `read_bits`. **Chosen** |

So writes run on the poller thread through the `between_cycles` hook (section 3.3). A module has two LEDs, so at most
two coil writes add to a cycle, one after the other, each awaiting its echo. Blinking LEDs share a phase, so this
happens at each blink edge. S7's first test measures `cycle_s` with writes running.

### 13.3 `station/dio_write.py`

This module is separate so that a read-only run cannot reach it. The app imports it only if
`calling.leds.write_enabled` is true at start-up, and otherwise only the S7 tools do. `engine.py` never imports it.

```python
FC_WRITE_COIL = 5
ALLOWED_CHANNELS = (0, 6)

def write_coil(sock, transaction, channel, on):
    """FC05. CHANGES A PHYSICAL OUTPUT, and it stays changed after the program exits."""
    if channel not in ALLOWED_CHANNELS:
        raise ValueError(...)     # a second guard; the first is CoilWriter's allow-list
    request = struct.pack(">HHHBBHH", transaction, 0, 6, 1, FC_WRITE_COIL, channel, 0xFF00 if on else 0)
    sock.sendall(request)
    # read header + body with engine._recv_exact; the reply must equal the request exactly.
    # Anything else raises ValueError.
```

This is the frame from `PROTOCOL.md:128-129`, where DO6 on is `00 01 00 00 00 06 01 05 00 06 FF 00`. A good reply
echoes the request (`PROTOCOL.md:125`, `[DOC]`). FC06, FC0F, FC10 and UDP do not appear in this module.

`CoilWriter(ip, allowed, leds_clock, ...)` is one per module, and it is the `between_cycles` hook. `allowed` is
the module's `{channel: machine}` map, built by `station/config.py` from names validated in section 4: exactly four
LEDs, on channel 0 or 6, named `MRUn.LED`. A request for anything else raises, and
`test_only_the_four_mapped_outputs_can_be_written` tries every other channel on the sim.

`CoilWriter` also refuses to start on a non-loopback address unless `state/dio_write_approved.json` exists, which a
person creates in S7 under `DIO-WRITE-2` (section 20.9, W4). This is added by this plan, so that turning the flag on
is not enough to reach a real module by accident. `tools/led_test.py` uses `CoilWriter`, so the same two checks stop it.

### 13.4 Known state at start-up, reconnect and shutdown

Outputs latch, no watchdog is documented (`PROTOCOL.md:53`), and they reportedly clear on a module reboot
(`PROTOCOL.md:55`, `[DOC]`). So the station never assumes.

| Moment | Action |
|---|---|
| Every new module session: start-up, reconnect, module reboot | After the first good read, force-write both of that module's LEDs to the current desired value, even if the read-back already agrees. Log any mapped output that differed |
| Before that first write | Saved calls have been loaded (section 9), so a restart mid-call gets the right LED, not a flash of off |
| Any unmapped DO reads on | Log and show a warning. Never touch it. `do_on.py` once held DO0 and DO6, and others may be wired |
| Clean exit: Ctrl+C, `SIGBREAK` (console close) | Set all desired to off, give the pollers up to 2 s to write and read back, log the result, exit |
| Process killed, power lost, cable pulled | Nothing can run. The LED stays where it was, possibly on, possibly mid-blink. The next start corrects it. Documented in the README |
| Module offline | Screen shows LED "unknown", never off. No write route exists. Corrected at reconnect |

Signal handling follows the precedent at `_obsolete-code/do_on.py:32-38` and `:50-51`: `SIGBREAK` raises
`KeyboardInterrupt`, and the off step runs in `finally`. `app.py:42-45` already catches `KeyboardInterrupt`, so it
gains the handler and a `finally` that stops the station. Install it only with calling on. With calling off, the
behaviour stays as it is.

`SIGTERM` is not a clean exit on Windows. `os.kill(pid, SIGTERM)` from another process ends the process with no handler
run (seen on this PC: exit code 15, handler not called), so it counts as a kill, and the row above it applies. The
`do_on.py` precedent carries the same assumption. The test uses `CTRL_BREAK_EVENT` and `CREATE_NEW_PROCESS_GROUP`.

### 13.5 Blink timing and wear

Default: 1 s on, 1 s off. That is 0.5 Hz, or 1,800 on-off cycles per hour of blinking, on one relay. `config.py`
refuses less than 0.5 s for either phase. Solid and off do not wear the relay. Blinking is what does.

No rating is known (Q2), so these are the question to answer, not the answer. Relay electrical life at rated
load is often quoted near 100,000 operations and mechanical life near 10 million (general knowledge, not this
module's datasheet).

| Assumed blink time per machine | Cycles per day at 2 s period | Days to 100,000 | Days to 10,000,000 |
|---|---|---|---|
| 1 hour a day | 1,800 | 56 | 5,556 |
| 3 hours a day (say 12 calls of 15 min, because queued calls also blink) | 5,400 | 19 | 1,852 |
| 6 hours a day | 10,800 | 9 | 926 |

A small LED load is likely far kinder than rated load, but the datasheet decides that. It may also state a
minimum switching load, below which contacts become unreliable. **The owner decided on 2026-11-06 to skip this
check (Q2), so none of these numbers is known and relay wear is an accepted risk.** `cycle_warn` stays 0, because there
is no rating to set it from. If the relays do wear, or the numbers are obtained later and are poor,
the choices are a slower blink, a solid-state output, or a flasher lamp driven solid (in
which case "solid" must look different, which is a hardware decision).

`state/led_cycles.json` holds a per-LED count of on-transitions, saved at most once a minute and on exit. The
screen shows it on the IO view, and `cycle_warn` raises a maintenance note. Losing a few counts on a crash does
not matter.

Only a change writes. A desired value equal to the last written value sends nothing, except the forced write of
13.4 and the re-assert in 13.6.

### 13.6 Read-back and faults

FC01 is already read every cycle (`engine.py:107`), so `do` is the read-back.

| Situation | Action |
|---|---|
| Desired equals `do` after a write, on the next read | Normal |
| Differs on the next read | Re-assert once per cycle, up to 3 times |
| Differs after 3 attempts | Status `LED_MISMATCH` for that LED. Screen shows it red, with desired and actual. Keep retrying only at each new desired value |
| Bad echo or exception reply on FC05 (`ValueError`) | Count it. Do not let it take the module offline the first time: catch it in `CoilWriter`, log it, and retry next change. A socket `OSError` passes through, because that is a real link failure |
| 3 consecutive write failures on one module, counting bad echoes and `OSError`s from a write across reconnects | `WRITER_STOPPED` for that module until restart. The hook does nothing from then on. Screen shows red. **Reads continue**, so buttons keep working. A broken write path must never stop calls |

After a bad echo the socket's framing may be off. If so the next read fails on transaction id (`engine.py:64`), the
module reconnects, and the forced write runs. That is the existing recovery path.

### 13.7 Reading the LED truth

The screen reports the output by read-back, not by intent: `on`, `off`, `unknown` (offline), and, with writes off,
"would be blinking". If bit order turns out not to be the standard Modbus order (`PROTOCOL.md:136`, unproven), the
first real write in S7 shows it at once, since a different DO lamp lights on the IO view.

## 14. Operator screen

### 14.1 Layout

One light-theme page, `index.html`, in the design language of `network-diagram.html`: high contrast, square, heavy
rules, simple colours (owner, 2026-11-06). Both views share it, so the monitor's colours changed, and its markup and
behaviour did not. The existing grid stays below the calls view, in a `<details>` the operator can collapse. No new
file, no external asset, no framework, so the diagram's web fonts appear only if installed. When `/api/state` has no
`calling` key, the calls view stays hidden and the page is the monitor alone. The sketch below shows the content, and the built
layout also has a trip progress row and four machine tiles. With no current call, that panel says why the next call would not go.

```text
+----------------------------------------------------------------------------+
| Station calls      AGV1: ONLINE, AUTOMATIC    Modules 2/2    Orders on     |  status strip
+----------------------------------------------------------------------------+
| RED BANNER (only when something needs a person, section 14.3)              |
+------------------------------------+---------------------------------------+
| CURRENT CALL                       | QUEUE                                 |
|  MRU3     Trolley type  [ C ]      |  #17 MRU1  type A  waiting    [Cancel]|
|  AT PICKUP                         |  #18 MRU4  type F  waiting    [Cancel]|
|  Hitch empty trolley C, press      |                                       |
|  START on the AGV.                 | MACHINES                              |
|  Trolley: none   Field: clear      |  MRU1 blink  MRU2 off                 |
|  START refused: no trolley         |  MRU3 blink  MRU4 blink               |
+------------------------------------+---------------------------------------+
| RECENT: #15 MRU2 closed 08:10  ...                                         |
+----------------------------------------------------------------------------+
| IO VIEW (existing modules grid, unchanged)                                 |
+----------------------------------------------------------------------------+
```

The trolley type is the largest thing on the page while a call is `TO_PICKUP` or `AT_PICKUP`, because the warehouse
operator reads it from a distance. It stays visible until the call ends. Use text, not colour alone, for every
state, so nothing depends on seeing a hue.

### 14.2 Instructions per call state

| State | Screen label | Instruction |
|---|---|---|
| `QUEUED` | Waiting | "AGV not free: <reason>", or "sending order", or "orders off", or "not sending: see banner" |
| `TO_PICKUP` | Coming to pickup | "Horn, then AGV drives to the attach point." |
| `AT_PICKUP` | At pickup | "Hitch empty trolley <type>, then press START on the AGV." |
| `TO_MACHINE` | Going to <machine> | "AGV on its way with the trolley." |
| `AT_RELEASE` | At <machine>, release | "Take the empty trolley off and move it clear, then press START." |
| `TURNING` | Turning | "AGV is turning to come back." |
| `AT_ATTACH` | At <machine>, take | "Hitch the full trolley, then press START." |
| `RETURNING` | Returning | "AGV going home." |

The `MW-n` wording "move it clear" comes from AGV plan O9: a trolley still in the detection zone refuses START. The
type is unknown on an adopted call, so the instruction becomes "Type unknown: ask the machine".

### 14.3 Offline and unknown are never normal

| Condition | Status strip | Current call | Machine or LED |
|---|---|---|---|
| Page cannot reach the server | `NO SERVER`, red | Greyed with dashed border, as the IO view does (`index.html:161-166`) | All unknown |
| MQTT off by config | "MQTT off", amber | Label "AGV not connected: MQTT off" | As normal |
| Broker unreachable or bad credentials | "AGVn not reachable: broker down", red, with the reason | Frozen state, "Last known:", plus "Out of contact" on a trip or "AGV not reachable" with no call | As normal |
| Connected, `connection` not `ONLINE` or missing | "AGV1 not online: <value>", red | Same | As normal |
| `state` older than 3 s | "AGV1 link lost, <age> s", red | Same, with the age counting up | As normal |
| `operatingMode` `STARTUP` | "AGV1 starting", amber | Frozen, labelled | As normal |
| `operatingMode` `MANUAL` | "AGV1 not in AUTO", amber | Real state from the table | As normal |
| After restart, before first fresh `state` | "Waiting for AGV state", amber | Saved state, labelled "not confirmed yet" | As normal |
| Module offline | Modules `1/2`, red | Unaffected | "Buttons and LED unknown" on its two machines |
| `AGV_FAULT`, `TRIP_ABORTED`, `AGV_HOLD`, `fieldViolation` | Shown as text beside the call | Unchanged state | Unchanged |
| `loads` key absent | "Trolley: unknown", amber. Never "none" | | |
| `orders off` or `LED writes off` | A persistent amber tag | | "would blink" |
| Call list not saved, bad saved file, `LED_MISMATCH`, `WRITER_STOPPED`, unmapped DO on | Red banner, until cleared or acknowledged | | |
| Trip aborted | Red banner: "MRU3 trip aborted at <lastNodeId>. Recover the AGV by hand. It may be holding a trolley. The machine must press again." `[Acknowledge]` | | |
| Sending stopped on a call (`send_stop`) | Red banner, text in 8.2 or 6.3, naming the call. `[Acknowledge]` | Row marked "not sending". Calls behind it marked "waiting behind MRU3" | Unchanged, so it keeps blinking |
| `station-core` dead (`{"core":"dead"}`, section 3.4) | `STATION NOT RUNNING`, red | Greyed with dashed border, no current call or queue shown. "Calls are not being handled. Restart the station" | All unknown |

A frozen call never looks live: it has the "AGV link lost" text and a dashed border. `stateOfCharge` and `charging`
are never shown (contract section 5). `activeEmergencyStop` is shown only when `MANUAL`, as "hold: E-stop pressed or not yet restarted", since
`NONE` does not prove that no E-stop is pressed (contract section 5). Never display "E-stop clear".

**Drive voltage (owner, 2026-12-03; docs/plans/AGV-VOLTAGE-PLAN.md).** `powerSupply.batteryVoltage` is the lower of the
AGV's two drive bus voltages (40A4h, 0.1 V), up to about 22 s old while driving. It appears as one chip per AGV at the
right of the "Lalu lintas HOME" title, AGV1 first:

- green: at or above `calling.agv_supply.warn_low_v` (48.0);
- amber, "rendah": below it;
- red, "isi baterai, tidak bisa start": below `trip_low_v` (46.0, still the AGVs' placeholder).

While the AGV drives, the chip is neutral with "(jalan)", because the voltage sags under load. A link that is not fresh
shows a red "-- V": a stale voltage is never shown. An AGV that leaves the key out shows "-- V (tidak dikirim)". The
limits copy the AGV profiles' `monitor.bus_v_warn_low` and `bus_v_trip_low`; change them together. Display only.
 An `AGV_HOLD`
with `holdCause` `estop` reads "AGV hold after E-stop: release it, press Reset, then Start on the AGV", and `chain`
reads "AGV hold: drives lost power with the E-stop not pressed (safety chain): press Start on the AGV". Any other
cause is shown raw as "AGV hold: <cause>" (AGV, 2026-11-16).

### 14.4 Cancel and acknowledge

- `[Cancel]` appears only on `QUEUED` calls without `cancelling`. It opens a `confirm()` dialog naming the machine and
  sequence number, then POSTs.
- While `cancelling`, the row shows "cancelling...", and the machine's press stays ignored.
- If it fails ("too late to cancel"), the call returns to its real state, and the note shows for 30 s.
- A call past `QUEUED` has no button. An abort has only `[Acknowledge]`, which clears the banner and nothing else. It
  does not gate dispatch: that depends on the AGV's own checks.
- A sending-stopped banner also has `[Acknowledge]`, and it is the one banner that gates dispatch. It lets the station
  try that call again (6.3, 8.2). It never overrides the AGV, which still decides whether the order is accepted. A
  stopped call keeps its `[Cancel]`, and cancelling it clears its banner.
- There is no button that creates a call, sends an order, resumes the AGV or switches an LED.

### 14.5 Text for the AGV's reasons

A table in the page. An unknown reason is shown raw, never hidden.

| Reason | Text |
|---|---|
| `NOT_AUTO` | AGV selector not in AUTO |
| `NOT_AT_HOME` | AGV not at home, or At home must be pressed again (after a restart, or after the AGV was moved by hand) |
| `LOCALIZATION_NOT_READY` | AGV has not confirmed its position by scan since At home |
| `TAPE_NOT_SEEN` | AGV line sensor does not see the tape |
| `TORQUE_TIMEOUT` | AGV drives did not get power during the warning: check the E-stop, then press Reset on the AGV |
| `FAULT` | AGV in fault: needs Reset |
| `TROLLEY_PRESENT` | Trolley still on the AGV: unhitch it |
| `TROLLEY_UNKNOWN` | AGV cannot tell if a trolley is on (rear lidar not reporting) |
| `REAR_FIELD_NOT_CLEAR` | Something in the rear field |
| `REAR_FIELD_UNKNOWN` | Rear field unknown (rear lidar not reporting) |
| `PREREQUISITE` | AGV not ready: E-stop pressed or not yet reset, low supply, or another prerequisite. See the AGV screen |
| `SITE_NOT_LIVE` | Trip engine not live on this AGV |
| `LOCAL_TRIP` | AGV has a local trip or call |
| `SETTLING` | AGV settling, a few seconds |
| `HOLDOFF` | Waiting after a cancelled departure, up to 15 s |
| `NO_TROLLEY` | START refused: no trolley detected |
| `TROLLEY_STILL_ON` | START refused: trolley still there, move it clear |
| `WARNING_CANCELLED` | START cancelled during the warning |
| `CONNECTION_NOT_ONLINE`, `STATE_STALE`, `NOT_AUTOMATIC`, `ORDER_ACTIVE`, `CALL_ACTIVE`, `CANCEL_PENDING` | Station's own free-check reasons, in plain words |
| `ROUTE` | AGV could not compile the route: see the AGV screen |

Until the rear lidar is fitted, the normal view is "`NOT_READY`: `TROLLEY_UNKNOWN`, `REAR_FIELD_UNKNOWN`" with every
order held back (contract 11.3). That is correct, and the text says so plainly.

### 14.6 Polling

The page keeps its single poll of `/api/state` at `POLL_MS` 200. Add `calling` to the same reply, so the IO view and the
calls view can never disagree about server liveness. Rebuild rows only on change, so a cancel button does not move under
a finger.

**Auto reload (owner, 2026-12-03).** After a station restart, the kiosk kept running its old screen code. With calling
on, each `/api/state` reply now carries `X-Page-Version`, a 12-character hash of `web/index.html` as it is on disk; it
is hashed again only when the file's time or size changes. The page remembers the first version it sees and reloads
itself when a later reply names a different one. A station restart with an unchanged page does not reload it. With
calling off there is no header, so the monitor's reply stays exactly as it was (`test_monitor_unchanged`).

## 15. HTTP API

| Method, path | Calling off | Calling on | Body | Reply |
|---|---|---|---|---|
| `GET /` | As today | Same file | | HTML |
| `GET /api/state` | Exactly as today | Adds `calling` | | JSON |
| `POST /api/calls/<seq>/cancel` | 501, as today | Queues a cancel command | `{}` | 200 `{"ok":true,"result":"cancelled"\|"cancelling"}`; 404 unknown seq; 409 not `QUEUED` or already cancelling |
| `POST /api/calls/cancel-all` | 501, as today | Cancels every `QUEUED` call (Hapus semua order, Teknisi tabs). Calls past `QUEUED` carry on | `{}` | 200 `{"ok":true,"cancelled":n,"cancelling":n}` |
| `POST /api/serving` | 501, as today | Layanan: one AGV serves every machine, or each its own (docs/plans/SERVE-ALL-PLAN.md). Saved in `calls.json` | `{"serve_all":"agv2","floor_checked":true}` or `{"serve_all":null}` | 200 `{"ok":true,"serve_all":"agv2","released":["agv1"]}`; 409 `locked`; 404 unknown AGV |
| `POST /api/orders/pause`, `/api/orders/resume` | 501, as today | Jeda order, Lanjutkan order (Operasi): while paused no new trip is formed. An order already formed is still sent, trips under way and traffic carry on, presses still queue. Saved in `calls.json` | `{}` | 200 `{"ok":true,"paused":true\|false}` |
| `POST /api/agvs/<serial>/end-trip` | 501, as today | Asks an AGV that stands still to end its order (`docs/agv/agv-prompt-end-trip.md`) | `{"order_id": "..."}` | 200 `{"ok":true,"result":"asked"}`; 404 unknown AGV; 409 `offline`, `no_order`, `moving`, `asked` or `other_order` |
| `POST /api/banners/<id>/ack` | 501, as today | Clears one banner, and on a sending-stopped banner the call's stop (14.4) | `{}` | 200; 404 unknown |

With calling off, `app.py` defines no `do_POST`, so every POST gets the standard library's 501, exactly as today.

There are no other routes. `test_no_route_can_create_a_call_or_send_an_order` calls every path and method it can list
from the route table, and asserts that the table has exactly these four.

**The `calling` key:**

```json
{
  "enabled": true,
  "flags": { "mqtt": true, "send_orders": true, "led_writes": false },
  "agvs": [{
    "serial": "agv1",
    "link": "fresh",
    "connection": "ONLINE",
    "state_age_s": 0.4,
    "operating_mode": "AUTOMATIC",
    "free": false,
    "not_free_reasons": ["NOT_READY", "TROLLEY_UNKNOWN", "REAR_FIELD_UNKNOWN"],
    "order_id": "",
    "last_node_id": "",
    "driving": false,
    "trolley": "unknown",
    "field_violation": true,
    "emergency_stop": "NONE",
    "errors": [{"type": "NOT_READY", "level": "WARNING", "refs": {"reason": ["TROLLEY_UNKNOWN", "REAR_FIELD_UNKNOWN"]}, "text": ""}]
  }],
  "current": null,
  "queue": [],
  "recent": [],
  "machines": {
    "MRU1": { "led_intent": "off", "led_desired": false, "led_read": false, "led_state": "ok",
              "module_online": true, "stuck": null, "ignored": 0, "note": "" }
  },
  "banners": []
}
```

`state_age_s` is computed in the snapshot, which is rebuilt each tick, so it is only true while the core is alive.
`app.py` checks `core_tick_t` on each request, removes it from the reply, and over 2 s replies with `calling` as
`{"core":"dead"}` (section 3.4). `trolley` is `none`, `present` or `unknown`,
from the three `loads` values (contract section 7). `led_read` is `true`, `false` or `null`.

**Rules for the POST routes:**

| Rule | Why |
|---|---|
| `Content-Type` must be `application/json`, and the body at most 1 KB | A plain form on another website cannot post this without a preflight. No such preflight is answered |
| `Host` header must be the configured host and port, or `localhost:<port>` | Blocks DNS rebinding from a page in the same browser |
| If `Origin` is present, it must match | Same |
| Handler only queues a command and waits up to 2 s for the core's reply | HTTP threads never touch a call. On timeout: 503, and the page says so |
| `<seq>` matched by `^\d+$` | Nothing else reaches the core |

The page has no login (`README.md:48`). With `host` `127.0.0.1`, only this PC can reach it. If `host` is ever changed
while `calling.enabled` is true, print a start-up warning: someone on the LAN could then cancel a queued call. They could
not create a call or move the vehicle, because no such route exists (Q6).

The existing `Cache-Control: no-store` and the quiet `log_message` stay. POST routes log through section 16.

## 16. Logging

`station/applog.py` sets up standard `logging` with a `TimedRotatingFileHandler` at midnight, 60 days kept, in `logs/`,
one JSON object per line with `t` (UTC stamp), `event` and fields. Console output stays as it is today (`online`,
`offline`), plus warnings. With calling off, nothing here runs and no file is created.

| Event | Fields | When |
|---|---|---|
| `start` | version, flags, the `calling` config without passwords | Start-up |
| `press` | machine, type, on-time | Confirmed press |
| `press_ignored` | machine, type, open seq | Open call exists |
| `press_too_short`, `press_ambiguous` | machine, channel(s) | Refused press |
| `press_samples` | machine, channel, on-samples, on-time, outcome (`call`, `ignored`, `too_short`, `ambiguous`) | Every rise, when the channel goes off or the module goes offline. S1's I5 and Q10 read this |
| `cycle_time` | ip, `cycle_s` (last, min, max since the previous event) | Once per minute per module |
| `button_stuck` | channel, seconds | Once per hold |
| `call_new`, `call_state`, `call_closed`, `call_aborted`, `call_cancelled`, `call_requeued` | seq, machine, type, order id, from, to, mapping row | On change |
| `order_first_send` | order id, agv, `seenStateHeaderId` | First send of an id. Later resends are a counter on the following event |
| `order_accepted` | order id, send count, seconds since first send | `state.orderId` equals it |
| `order_refused` | order id, `errorType`, reason | On change of refusal |
| `send_stopped`, `send_resumed` | seq, machine, order id, why (refusal or requeue limit), `requeues` | Sending stops on a call, or a person acknowledges |
| `banner_raised`, `banner_acked` | id, kind, seq | Each |
| `cancel_requested`, `cancel_result` | seq, order id, result | On change |
| `agv_link` | serial, from, to, reason | On change |
| `agv_mode`, `agv_errors` | serial, value | On change, not on every message |
| `agv_hold`, `agv_hold_end` | serial, cause (`field`, `estop`, `chain`, `traffic`, `drive_fault`...), code, order id, last node; the end adds seconds | An `AGV_HOLD` appears or clears. Seconds include any time the link was down |
| `mqtt_connected`, `mqtt_disconnected` | reason code | On change |
| `message_dropped` | topic, why | Once per kind per hour |
| `module_online`, `module_offline` | ip, error | On change |
| `led_forced`, `led_write_fail`, `led_mismatch`, `writer_stopped` | ip, channel, desired, read | Each write path event. Normal blink writes are counted, not logged |
| `unmapped_do_on` | ip, channel | On change |
| `save_failed`, `load_bad` | path, error | Each |
| `api` | method, path, status | POST routes only |
| `fault` | agv, type, level, code, description, order id, last node, mode, voltage | An AGV error appears, except `NOT_READY` and a `traffic` hold |
| `records_failed` | exception, traceback | `station/records.py` failed. Its CSV files stop until the next start; the station carries on |
| `stop` | LED result, reason | Clean exit |
| `state_log_resumed` | | A `state` could be stored again after a `save_failed` for `state-*.jsonl` |
| `exit` | LED result, reason | After `core_died`: the process ends, and systemd starts it again (hardening plan H3) |
| `core_died` | exception, traceback | `station-core` ended on an exception (section 3.4) |

**Records for people** (`station/records.py`): `calls-`, `faults-` and `agv-time-YYYY-MM.csv` in `logs/`, local time, for
Excel. One row per ended call, per cleared AGV error, and per AGV per hour. Unfinished ones are kept in
`state/records.json` across a restart. A fault's `shown_s` is how long the AGV listed it: some errors stay listed until
the next accepted order, so it is not always the repair time.

**Raw `state`.** A separate file, `logs/state-YYYY-MM-DD.jsonl`, stores each `state` that differs from the previous one
ignoring `headerId`, `timestamp`, plus one heartbeat per minute, for each AGV. Values that prove nothing are not saved:
`stateOfCharge` and `charging` are left out, and `fieldViolation` true and `activeEmergencyStop` `NONE` become null.
For real stops, read `agv_hold`. A trip can then be replayed through `mapping.py`
afterwards. `tests/replay_state_log.py` does that. Passwords, the credentials file and full config secrets are never
logged. `test_log_contains_no_password` checks a run's output.

**A full or damaged disk** never stops the station through its logs (hardening plan PL4): the screen says "log tidak
tersimpan", states are tried again every 10 s, and what falls in between is not logged. Before a log or CSV file is added to,
the NUL bytes or half line that a power cut left at its end are repaired (`persist.repair_tail`).

## 17. Test plan

### 17.1 Rigs, all in `tests/`

Run with `python3.11 -m pytest tests -q`. Tests that need a broker skip cleanly if `mosquitto.exe` is not found, and print
that they skipped.

**`tests/sim_modules.py`, module simulator.** Start from the rescued `sim.py` (S0). Runs fake CK-TP5163 modules on
`127.0.0.x:502`, because `engine.MODBUS_PORT` is fixed. API, in-process:

| Call | Effect |
|---|---|
| `set_di(ch, on)`, `press(ch, seconds)` | Drive inputs, with timing |
| `drop()`, `restore()`, `reboot()` | Link loss. `reboot()` also clears the outputs, as `PROTOCOL.md:55` says they reportedly do |
| `allow_writes(True)` | Default `False`: any function other than FC01 or FC02 is logged `FORBIDDEN` and the connection dropped |
| `writes()`, `forbidden()` | The log of every write and every forbidden frame |
| `fail_write("bad_echo"\|"exception"\|"no_reply")`, `stuck_coil(ch)` | Fault injection |
| `set_do(ch, on)` | Pre-set an output, for "already on at start-up" |
| `cycle_delay(seconds)` | Slow replies |

CLI mode, for a human at the screen: `python3.11 tests/sim_modules.py` with keyboard presses. Use `tests/config_sim.json`
(127.0.0.x addresses).

**`tests/fake_agv.py`, fake AGV.** A real MQTT client that behaves as contract sections 1, 5, 6 and 8 say, with no AGV code.
It builds its messages by filling in the contract's examples. It proves the station against the contract. It does **not**
prove the real AGV, and S8 and S9 still have to happen. API:

| Call | Effect |
|---|---|
| `connect()`, `disconnect_orderly()`, `kill()` | Connection sequence, `OFFLINE`, or abrupt with last will |
| `set_trolley("none"\|"present"\|None)`, `set_rear_field(True\|False\|None)`, `set_mode(...)`, `set_settling(...)`, `set_at_home(...)`, `set_fault(...)` | Inputs behind `NOT_READY` |
| `arrive()` | Reach the next stop |
| `press_start()` | Passes or refuses as contract section 7 says |
| `warning_done()` | The warning ends and it moves. Sets the action `FINISHED` |
| `cancel_warning(reason)`, `abort(reason)`, `restart()` | `DEPARTURE_CANCELLED`, `TRIP_ABORTED`, process restart with `headerId` 0 |
| `refuse_next(error_type, reason)` | The next order is refused with that error, with no matching `NOT_READY` reason |
| `received_orders()`, `received_instant_actions()` | What it saw |
| `pause_publishing()` | No `state`, connection still up |
| `run_trip()` | The whole happy path, stepwise |

CLI mode: `python3.11 tests/fake_agv.py`, so the screen can be driven by hand. Add a banner at start-up: "FAKE AGV".

**`tests/mosquitto_test.conf`.** Port 18830 on `127.0.0.1`, with test users and ACL modelled on `broker/`. The fixture starts
`mosquitto.exe -c` as a subprocess and stops it per test. The real service is not touched.

**`tests/contract_examples.py`.** Reads this file, finds the heading with `^## Interface contract$` in multiline mode and
returns each titled JSON block as a dict. A plain text search is wrong, because that text also appears inside other lines of
this file. `test_the_contract_here_equals_the_agv_plan` compares the contract text with
`gvievo-01/manuals/station-call-plan.md` when that file exists, and fails if they differ. In both files it takes from that
heading to the end of the file, normalises line endings, and strips trailing whitespace at the end, so that only a real
difference in the text fails.

### 17.2 Named tests

| File | Tests | Phase |
|---|---|---|
| `test_monitor_unchanged.py` | `test_state_reply_is_exactly_todays_shape_when_calling_off`, `test_monitor_imports_only_the_standard_library`, `test_offline_shows_none_not_false`, `test_bad_reply_takes_module_offline`, `test_module_recovers`, `test_config_rejects_duplicate_ip`, `test_config_rejects_channel_out_of_range`, `test_page_shows_no_server_when_app_dies`, `test_a_bad_callback_does_not_kill_the_poller`, `test_cycle_s_only_with_hooks_and_page_ignores_it` | S0, S1 |
| `test_presses.py` | `test_rising_edge_held_two_samples_is_one_press`, `test_single_sample_is_too_short`, `test_held_button_presses_once`, `test_held_past_warn_sets_stuck_once`, `test_on_at_start_is_blocked_until_released`, `test_online_again_with_button_on_makes_no_press`, `test_online_again_with_button_off_makes_no_press`, `test_press_during_outage_is_not_seen`, `test_bounce_cannot_make_two_presses`, `test_two_buttons_one_machine_is_ambiguous`, `test_ambiguous_needs_release_of_both`, `test_two_machines_same_sample_are_two_presses`, `test_unassigned_channels_do_nothing[6,7,E,F]`, `test_every_mapped_channel_gives_its_name[12 per module]`, `test_rearm_needs_release_time`, `test_on_too_soon_stays_rising`, `test_stuck_button_blocks_that_machines_other_buttons`, `test_blocked_past_warn_sets_stuck_once`, `test_each_rise_logs_press_samples[call, ignored, too_short, ambiguous]` | S1 |
| `test_config_station.py` | `test_calling_absent_is_off`, `test_unknown_key_is_fatal`, `test_d_button_is_refused`, `test_duplicate_button_is_refused`, `test_three_leds_is_refused`, `test_led_on_channel_1_is_refused`, `test_bad_name_is_refused`, `test_blink_below_half_second_is_refused`, `test_send_orders_needs_mqtt`, `test_credentials_inside_repo_is_refused`, `test_committed_config_is_the_floor_setting`, `test_relative_state_dir_resolves_against_the_app_folder` | S1 |
| `test_calls.py` | `test_press_makes_one_queued_call`, `test_second_press_is_ignored_until_closed`, `test_queue_is_first_come_first_served`, `test_same_tick_order_is_stable`, `test_requeue_keeps_place_and_new_id`, `test_cancel_unsent_deletes`, `test_cancel_past_queued_is_refused`, `test_press_ignored_while_cancelling`, `test_terminal_frees_the_button`, `test_recent_keeps_twenty`, `test_any_state_may_jump_to_any_row`, `test_held_through_the_trip_makes_no_new_call`, `test_requeue_stops_after_limit`, `test_ack_clears_requeue_count_and_resumes`, `test_second_instance_refuses` | S1, S5 |
| `test_persist.py` | `test_save_then_load_is_identical`, `test_crash_before_replace_keeps_old_file`, `test_leftover_tmp_is_removed`, `test_bad_json_is_kept_aside_and_banner_raised`, `test_wrong_schema_is_kept_aside`, `test_permission_error_retries_then_banner`, `test_shown_is_saved_before_the_state_change_is_published`, `test_no_monotonic_time_is_saved`, `test_abort_banner_survives_restart`, `test_send_stop_and_requeues_survive_restart` | S1, S5 |
| `test_api.py` | `test_no_route_can_create_a_call_or_send_an_order`, `test_post_routes_501_when_calling_off`, `test_core_death_is_shown`, `test_cancel_ok`, `test_cancel_409_past_queued`, `test_cancel_404_unknown`, `test_post_needs_json_content_type`, `test_post_rejects_foreign_host`, `test_post_rejects_foreign_origin`, `test_body_over_1kb_is_refused`, `test_ack_clears_only_that_banner`, `test_core_timeout_gives_503`, `test_public_host_warns` | S2 |
| `test_screen.py` (page logic, in Chromium if available, else a JSON shape check) | `test_calling_off_page_has_no_calls_view`, `test_core_dead_shows_station_not_running`, `test_new_reasons_have_text[TORQUE_TIMEOUT, LOCALIZATION_NOT_READY, TAPE_NOT_SEEN]`, `test_type_shown_large_in_pickup`, `test_stale_is_red_never_normal[each row of 14.3]`, `test_unknown_trolley_is_not_none`, `test_power_supply_never_displayed`, `test_no_estop_clear_text`, `test_no_cancel_button_past_queued`, `test_unknown_reason_is_shown_raw` | S2 |
| `test_orders.py` | `test_each_machine_matches_contract_table[MRU1..4]`, `test_mru3_matches_contract_example`, `test_order_never_contains_the_trolley_type[A,B,C,E,F,G]`, `test_resend_changes_only_the_header_and_seen_state`, `test_order_id_format`, `test_order_id_unique_in_one_second`, `test_order_id_clock_stepped_back`, `test_timestamp_format`, `test_cancel_matches_contract_example`, `test_schema_valid` (with `importorskip("jsonschema")`, `VDA5050/json_schemas`) | S4 |
| `test_mapping.py` | `test_mapping_every_contract_example[all of 6.2, "Cancelled" as row 5]`, `test_each_row_alone[1..12]`, `test_startup_does_not_run_the_table`, `test_row3_with_not_ready_still_closes`, `test_row4_needs_this_order_id`, `test_abort_with_and_without_agv_fault`, `test_led_column_is_as_decided`, `test_refused_start_does_not_change_state`, `test_hold_does_not_change_state`, `test_lost_messages_catch_up` | S4 |
| `test_link.py` (injected client) | `test_settings_are_as_the_contract_says`, `test_no_last_will_is_set`, `test_resubscribes_on_every_connect`, `test_publish_returns_false_when_disconnected`, `test_header_ids_count_per_topic`, `test_on_message_only_queues`, `test_bad_state_does_not_refresh_freshness`, `test_wrong_serial_is_dropped`, `test_paho_not_imported_when_mqtt_off` | S4 |
| `test_link_broker.py` (real Mosquitto) | `test_connects_with_password`, `test_wrong_password_is_reported`, `test_retained_connection_arrives_on_subscribe`, `test_nothing_is_ever_published_retained`, `test_no_publish_while_disconnected_is_delivered_later`, `test_reconnect_every_two_seconds_and_resubscribe`, `test_broker_restart_clears_connection_view`, `test_last_will_reaches_the_station`, `test_acl_blocks_station_writing_state`, `test_watch_user_sees_order_and_cannot_publish` | S4 |
| `test_dispatch.py` | `test_free_needs_each_condition[1..6, R4]`, `test_free_ignores_loads_and_safety_state`, `test_order_sent_at_once_then_every_2s`, `test_sending_stops_when_shown`, `test_sending_stops_when_not_free`, `test_resumes_with_same_id`, `test_seen_header_is_last_received_not_largest`, `test_nothing_sent_with_send_orders_off`, `test_nothing_sent_without_fresh_state`, `test_retryable_refusal_keeps_sending_and_shows_reason[DEPARTURE_REFUSED, STALE_ORDER]`, `test_other_refusal_stops_sending_and_raises_banner[each other refusal]`, `test_later_calls_do_not_overtake_a_stopped_call`, `test_ack_of_a_refusal_resumes_with_a_new_id`, `test_cancel_ends_a_stopped_call`, `test_no_second_call_while_one_is_past_queued`, `test_cancel_order_only_for_a_cancelling_call_with_order_shown`, `test_cancel_watch_six_seconds_then_delete`, `test_cancel_waits_for_a_state`, `test_cancel_watch_ignores_startup`, `test_cancelling_call_with_finished_cancel_is_cancelled`, `test_cancel_finished_deletes`, `test_cancel_refused_restores_real_state`, `test_no_order_to_cancel_deletes`, `test_dispatch_held_while_cancelling`, `test_two_views_do_not_share_state` | S5 |
| `test_end_to_end.py` (sim modules, station, real broker, fake AGV) | `test_refused_route_stops_the_queue_and_banner_names_the_call`, `test_full_trip_call_states_in_order`, `test_full_trip_for_each_machine[MRU1..4]`, `test_two_machines_served_in_order`, `test_four_machines_one_at_a_time`, `test_type_on_screen_is_the_button_pressed`, `test_refused_start_shows_reason_and_trip_goes_on`, `test_departure_cancelled_requeues_same_place_new_id`, `test_abort_closes_and_button_live_again`, `test_late_cancel_trip_continues`, `test_trolley_still_on_holds_next_call`, `test_lidar_absent_every_order_held_back`, `test_wifi_drop_mid_trip_catches_up_to_closed`, `test_broker_restart_mid_trip`, `test_agv_restart_mid_trip_aborts_queue_waits` | S5 |
| `test_restart.py` | `test_station_restart_mid_trip_continues`, `test_restart_finds_call_closed`, `test_restart_finds_call_aborted`, `test_restart_queued_not_shown_resumes_same_id`, `test_restart_while_cancelling_watches_again`, `test_adopts_unknown_active_order_type_unknown`, `test_adopts_unparseable_order_id`, `test_adopted_with_another_open_call_warns`, `test_finished_old_order_is_not_adopted`, `test_button_held_over_restart_makes_no_call`, `test_restart_after_cancelled_warning_requeues`, `test_adopted_call_row_4_does_not_send` | S5 |
| `test_leds.py` (sim with writes allowed) | `test_write_flag_off_never_imports_dio_write`, `test_write_flag_off_sends_only_fc01_fc02`, `test_only_the_four_mapped_outputs_can_be_written[every other channel]`, `test_frame_matches_protocol_md`, `test_blink_timing_and_phase`, `test_only_changes_write`, `test_forced_write_each_session`, `test_output_on_at_start_is_corrected`, `test_module_reboot_reasserts`, `test_restart_mid_call_never_flashes_off`, `test_clean_exit_turns_off[Ctrl+C, CTRL_BREAK_EVENT]`, `test_kill_leaves_output_and_next_start_corrects`, `test_readback_mismatch_reasserts_then_flags`, `test_bad_echo_counts_and_module_stays_online`, `test_three_failures_stop_writer_reads_continue`, `test_unmapped_output_on_warns_never_written`, `test_offline_led_is_unknown`, `test_cycle_count_saved`, `test_led_follows_contract_table_through_a_trip`, `test_cycle_time_with_writes`, `test_real_address_without_approval_file_refuses`, `test_writer_bug_stops_writer_and_polling_continues` | S6 |
| `test_tools.py` | `test_test_sender_refuses_a_real_broker_without_the_flag`, `test_test_sender_never_uses_the_station_client_id`, `test_test_sender_logs_each_send`, `test_test_sender_can_send_raw_and_retained`, `test_led_test_goes_through_the_allow_list`, `test_led_test_refuses_without_the_approval_file`, `test_led_test_refuses_while_the_app_holds_the_lock` | S5, S7 |
| `test_logging.py` | `test_no_files_when_calling_off`, `test_log_contains_no_password`, `test_each_call_event_logged`, `test_cycle_time_logged_once_a_minute`, `test_resends_are_counted_not_logged`, `test_state_log_replays_through_mapping` | S1, S4 |
| `test_contract_copy.py` | `test_the_contract_here_equals_the_agv_plan`, `test_examples_parse`, `test_no_compliance_claim` | S4 |

The AGV plan has its own `test_mapping_table.py`, which codes the same table. Both are fed from the same contract text.
Neither repo imports the other.

## 18. AGV 2 extension points

**Contract v1.6, built on branch `contract-v1.6` (2026-11-24).** The owner signed off v1.6 on 2026-11-24
([docs/agv/agv-reply-contract-v1.6.md](agv/agv-reply-contract-v1.6.md)), and it supersedes the 2026-11-14 notes below
where they differ: no shared facing stop on row 3.
- **AGV 2's orders** (`station/orders.py`): ROW3 is BTU1-8 and STU1-6, one swap stop each at R3-1 to R3-14, in the
  one-BTU-stop shape; STU7-10 release at SW-n and take at SE-n in the one-MRU shape. `mapping.py` reads them as BTU and
  MRU rows.
- **AGV 2 pairs (amended 2026-11-25, owner; contract 2a).** v1.6 first said one machine per order. AGV 2's code takes
  pairs by shape, as AGV 1's does (`trip_calls` only governs screen calls).
  - ROW3 pairs are the two-stop BTU shape, R3-a then R3-b in travel order.
  - STU7-10 pairs are the MRU pair shape: SW-near, SW-far, SE-far, SE-near, node-named, STU7 met first.
  - Pair waits: `calling.dispatch.row3.pair_wait_s` (240 s) and `calling.dispatch.stu.pair_wait_s` (300 s).
  - `agvs[i].one_machine_per_order` stays as a setting, but agv2 no longer sets it.
- **Config** (`station/config.py`): STU7-10 are valid names (all 24 buttons and 4 LEDs or none, `.12` and `.13`);
  `calling.dispatch.row3.calls` and `calling.dispatch.stu.calls` switch the new groups (both off in the committed
  config until the joint test); `agvs[i].one_machine_per_order` (agv2: true). With two AGVs, every machine whose group
  is switched on needs an AGV. `config.json` lists agv2 (`HOME-N`) with BTU1-8 and STU1-10.
- **Traffic** (`station/traffic.py`, pure; wired in `core.py`): Z1 DEPART as extra not-free reasons (`Z1_HELD`), the
  CLUSTER arbiter answering `zoneRequests` on `responses`, the unbroken-link rule, revoke, the start-up wait, conflict
  (`ZONE_CONFLICT`), and 13.10 (`OTHER_AGV_NOT_ZONE_CAPABLE`). It saves `state/traffic.json` on every change.
- **13.10, station reading:** with mixed versions the station keeps one AGV out at a time in both directions: the
  v1.6 AGV is held while the v1.5 AGV is ONLINE and away from home (the contract's rule), and the v1.5 AGV likewise
  while the other is away, which gives the contract's stated effect.
- **Z1, station reading:** an order ended by the station's own `cancelOrder` (FINISHED) counts as "never moved", like
  `DEPARTURE_CANCELLED`: v1.5 section 9 accepts a cancel only during the warning.
- **Screen:** a "Lalu lintas HOME" panel (holder, queue, Z1 holds, waiting for trolleys off) with the three operator
  actions of 13.8, each behind a floor-check confirmation; HTTP routes `POST /api/traffic/...` need
  `{"floor_checked": true}`.
- **Tests:** `test_traffic.py`, plus updated `test_two_agvs.py`, `test_btu1_8.py`, `test_stu1_6.py`, `test_stu7_10.py`,
  `test_screen.py`, `test_api.py`.
- **Done 2026-11-24:**
  - the `agv2` broker user and the v1.6 ACL (`scripts/add-agv2-to-broker.sh`);
  - the station running this branch;
  - both AGVs on v1.6 AGV code (`gvievo-main` 0cc8aa1 and later), AGV 2 with its live station link on.
- **Joint no-motion test, 2026-11-24 09:13-09:30Z: T1-T6 passed.** It ran with AGV 2's `zone_probe` and a test bridge
  (an isolated ROS domain, agv2's login), not with AGV 2's live code. Covered:
  - grant and release;
  - AGV restart while holding (link broken, so release unconfirmed, then Bebaskan cluster);
  - station restart while held (holder restored from `traffic.json`);
  - broker restart while held (`cluster_link_broken` "station reconnected");
  - revoke of a holder outside the zone (the AGV asks again with the next n);
  - revoke of a holder inside the zone (`ZONE_RELEASE_LOST`, freed on the REVOKED entry);
  - revoke of a holder offline for more than 60 s (freed at once; REVOKED answers its leftover GRANTED on return);
  - REJECTED for a wrong zoneSetId, zoneId or requestId.

  A revoke within 60 s of going offline was not seen live; `test_traffic.py` covers it.
- **Screen fixes found by the test:**
  - **Cabut izin** shows for any held cluster (13.8 allows revoking a holder that lists GRANTED), and again for a
    revoke stuck on a holder offline for more than 60 s;
  - `ZONE_RELEASE_LOST` and `ZONE_REQUEST_REJECTED` have their own words.
- **Fixed 2026-11-25, found by the test** (each with a test in `test_traffic.py` or `test_screen.py`):
  - `on_state` handles the holder's dropped entry before it decides new requests, so a re-request in the same state as
    the release is answered at once instead of waiting one state in QUEUED;
  - loading a saved holder logs `cluster_link_broken` ("station restarted");
  - `zone_request_rejected` is logged once while the entry stays listed REQUESTED (the REJECTED answer still repeats
    once a second);
  - the Cabut izin confirmation says that an AGV outside the cluster asks again at once and gets it back if nobody
    waits;
  - found while fixing these: a revoked holder that drops its entry on a broken link was left "unconfirmed" (one more
    Bebaskan cluster), because the revoked entry was forgotten before the release check. It now frees CLUSTER, as 13.7
    says.
- **Force free (owner, 2026-11-25; a station rule, not the contract's).** For when the departing AGV never reports the
  area clear. Both buttons show only once the hold has lasted `FORCE_AFTER_S` (60 s, `station/traffic.py`), each
  confirmation asks for the floor check, and each use is logged and saved:
  - **Paksa bebaskan cluster** (`POST /api/traffic/cluster/force`): for a holder revoked 60 s ago that still lists
    GRANTED. CLUSTER is freed, but the entry stays revoked: the station keeps answering REVOKED to it, and its listing
    is no conflict, until the AGV drops it. A station restart counts the 60 s again;
  - **Paksa bebaskan Z1** (`POST /api/traffic/z1/<serial>/force`): for Z1 held "leaving" for 60 s, when the AGV has
    left but its ATT never reports FINISHED, or it went quiet on its way out. That order raises no Z1 hold again;
  - the risk: a forced-free AGV that is still driving believes it holds CLUSTER. The confirmation asks that it is
    stopped and out of the area.
- **Open:** for the contract (owner's sign-off): home-bound from `<orderId>:ATT` FINISHED only. `n >= 2` also
  promotes an outbound re-request after REVOKED or REJECTED.
- **Readiness check, 2026-11-25** (each AGV's Claude session, read-only):
  - Both run v1.6 and are zone-capable. Their traffic unit tests pass: AGV 1 211, AGV 2 103.
  - Neither AGV has a rear scanner, so `station.no_trolley_run` is now on for both. On both, the green START at HOME confirms trolleys off and releases a home-bound CLUSTER.
  - AGV 2's Wi-Fi watchdog pinged the old station `.5` and reconnected every 10 min. Both AGVs now run the fixed watchdog, which probes `.250:1883` and never restarts a connected link.
  - Neither AGV's live code can ask for CLUSTER without motion.
  - `stop_distance_m` 0.5 is configured, not measured.
- **Map difference accepted (user, 2026-11-25):**
  - Both AGVs draw CLUSTER as the same box, (-13.6,-3.3) to (-5.0,2.2), but AGV 1 is on map rev4/g13 and AGV 2 on rev8/g3.
  - Their shared junctions differ by 0.11-0.23 m, outside the contract's 0.10 m: J-N 0.16, J-S 0.15, X2 0.23, J-SMERGE 0.11, J-SPLIT 0.14.
  - Every junction is at least 0.41 m inside the box on both maps, so the difference is accepted as it is.
- **Not yet done:**
  - a test of both AGVs' real code, including simultaneous requests;
  - then `row3.calls` on.

AGV 2 is planned at 192.168.2.120 (owner, 2026-11-14; the AGV docs say the same since that day). The rest of this section
is the plan as written on 2026-11-14, before v1.6.

**Owner decisions, 2026-11-14.** One contract document covers both AGVs: AGV-02's stops and order shapes are added to it
as a new version, not kept in a second contract. AGV-02's machines follow the existing patterns, so no new kind of stop work is
needed. STU1-6 face BTU1-6 on row 3, BTU1 facing STU1 through BTU6 facing STU6, and are served the way BTU9-16 and BTU17-24 are (v1.4): one swap stop per facing pair, one
START. BTU7 and BTU8 face no machine, so they have a stop of their own. Row 3 is 8 BTU against 6 STU, not 8 against 8. STU7-10
are served like MRU1-4: release the empty trolley and take the full one back. Two of them can share a trip, as two MRUs
do, and the AGV U-turns after the release point, as on the MRU line. Not mapped or run yet: the release points of BTU1-8,
STU1-6 and STU7-10, and the road to and from BTU1-8 and STU1-6. The station does not know STU yet. Also decided, typed by the
owner in the AGV session and relayed: `agv1` serves MRU1-4 and BTU9-24; `agv2` serves BTU1-8 and STU1-10. AGV-01 keeps
`HOME-N2`, the right bay; AGV-02 parks at `HOME-N`, the left bay, so its `agvs` entry gets `home_node` `HOME-N`. STU7-10 are
the separate line off the HOME area (the AGV's `layout-projection.svg` now says so). Still open: the rule for the shared tape,
AGV-02 node ids, and the STU7-10 module channels. BTU1-8 are wired (owner's sheet, 2026-11-14), laid out as BTU9-16
are: buttons on `192.168.2.31` and `.32`, LEDs on `.33`. STU1-6 too: buttons on `192.168.2.21` (STU1-4) and `.22`
(STU5-6), LEDs on `.22`. Both rows are in `config.json`, shown and logged, and never make a call
(`docs/plans/BTU1-8-PLAN.md`).

| Point | Now | With AGV 2 |
|---|---|---|
| Topics | Built from `agvs[i].serial`. Subscribed with `+`, and unknown serials dropped. **Built now** | Add an entry to `agvs` |
| `AgvView` | One per configured serial. **Built now** | Second instance |
| Free check | Takes a view, and calls on that AGV. **Built now** | Unchanged |
| `Call.agv` | Saved per call. **Built now** | Unchanged |
| `headerId` counters | Per serial and topic. **Built now** | Unchanged |
| `home_node`, `attach_node` | In the AGV's entry. **Built now** | AGV-02 has its own site mission and home bay (AGV plan section 20) |
| `choose_agv` | Returns the AGV the call is given to, else the one whose `machines` lists the call's machine. **Built now** (2026-11-14) | Unchanged |
| `config.py` AGV rules | One AGV with no `machines` serves every machine. With two or more, each lists its `machines`: no machine twice, every configured machine served, names only those an order can name (MRU1-4, BTU9-24), no shared serial or `home_node`. **Built now** (2026-11-14), `test_config_station.py` | Add `agv2` with `home_node` `HOME-N` and BTU1-8, STU1-10 once orders can name them |
| Dispatch loop | Runs per AGV on that AGV's own queue: `calls.head(serial, machines)`, pairs only within one AGV, and a stopped call holds only its own AGV's queue. **Built now** (2026-11-14), `test_two_agvs.py` | Unchanged |
| Broker | `agv2` user has no password or ACL lines yet | Add password, ACL lines per section 11.2, firewall already allows .120 (owner, 2026-11-14) |
| Screen | Status strip built from a list of AGVs. With two or more, a current panel per AGV, from each AGV row's `current` and `trip`, and each queue row names its AGV (`owner`). **Built now** (2026-11-14), `test_screen.py` | Unchanged |
| Traffic control | **Built** (v1.6, 2026-11-24): `station/traffic.py`, see the start of this section | Unchanged |

Do not write a traffic control stub. Do not write code that assumes there is exactly one current call globally: use "the
current call of this AGV". `test_two_views_do_not_share_state` keeps this honest with two fake serials on the pure functions.

## 19. README, network diagram and other documents

Update these in the phase that makes them true, not before.

| File | Where | Change | Phase |
|---|---|---|---|
| `README.md` | `:5` | "A read-only monitor for the station's digital IO, plus a machine-call system behind a config switch that defaults off." | S1 |
| `README.md` | `:18` | AGV 2: `192.168.2.120`, Planned | S3 |
| `README.md` | `:23` | Broker status: Mosquitto on this PC, bound to 192.168.2.250, TCP 1883. Name the service. State that the protocol is a VDA5050 subset and not compliant | S3 |
| `README.md` | `:27` | Section 10.1's wording | S4 |
| `README.md` | `:42` | "With `calling.leds.write_enabled` off, as shipped, the monitor only reads (FC01 and FC02). `station/dio_write.py` can switch the four LED outputs, and only they, once that flag is on. Read `PROTOCOL.md` section 2 first." | S6 |
| `README.md` | `:46-48` | Add the `calling` block, and the warning on `host` | S2 |
| `README.md` | `:59-71` | Status list. "Confirm channel mapping" moves to done after S1's human step | Each |
| `README.md` | `:75` | Add: outputs may stay as they were after a killed process, and the next start corrects them | S6 |
| `README.md` | `:77-87` | Add new files. Change `engine.py`'s line only if its meaning changes | Each |
| `README.md` | New section | How to run with calling on, what each flag does, how to acknowledge, what to do if the AGV is aborted, how to run tests | S2, then each |
| `engine.py` | `:1-5` | "Implements only FC01 and FC02. A caller may pass hooks." Add "See `station/dio_write.py`." in S6 | S1, S6 |
| `config.json` | New block | Section 4. Shipped all off; on since the floor runs of 2026-11-17. `test_committed_config_is_the_floor_setting` | S1 |
| `.gitignore` | New lines | `/state/`, `/logs/` | S1 |
| `network-diagram.html` | `:124` label, cards around `:216` and `:253` | MQTT from planned to actual, broker bound to 192.168.2.250, AGV 2 at 192.168.2.120 planned, hotspot excluded from the broker. Add a note that DO writes exist behind a flag. Read the file's drawing code first: I only searched it for addresses | S3 |
| `PROTOCOL.md` | Section 5 and `:580` | With real results only: FC05 observed, echo observed, polarity observed. Change `[DOC]` to `[TESTED]` where earned. `:611` still places `do_on.py` in the root, so correct it | S1, S7 |
| `PROTOCOL.md` | `:584` | Note that the station uses one connection per module and has still not tested more | S7 |
| `broker/` | New | Section 11's example files | S3 |

**Outside this repo, for the owner.** `gvievo-01/alpha-setup.md:174`, `:451` and `:456` list the Wi-Fi gateway as 192.168.2.10, which is now DIO 1. Traffic from the AGV to the broker stays on the subnet, so it does not
depend on the gateway. It should still be corrected on the vehicle, so that the AGV does not send off-subnet traffic to a module. The
AGV repo owns that document, and this plan does not edit it. On 2026-11-14 the owner set the gateway to 192.168.2.5, then the station PC, for both
units, and the AGV session was asked to correct its document. Since the Ubuntu handover the station PC is
192.168.2.250 and `.5` stays the old Windows PC: the AGV's gateway and broker address are open items for the AGV repo
(handover plan, D11).

**Wording rule.** Nowhere in the README, the diagram, the screen, or a log is this system called VDA5050 compliant. Say
"a subset of VDA5050 3.0.0 over MQTT, not compliant". `test_no_compliance_claim` greps tracked text files for
`compliant` not preceded by `not`, with this plan and `VDA5050/` excluded.

## 20. Phases

### 20.1 Order and gates

Each phase leaves something useful, and each leaves the monitor unchanged while its flag is off.

| Phase | What | Useful by itself because | Needs | Real hardware or human |
|---|---|---|---|---|
| S0 | Rescue the tests, pin the monitor | The monitor gets a test suite, and the scripts stop being at risk | This PC | None |
| S1 | Press detection, call list, persistence, logs | Real presses are logged, and the inputs are proved for the first time | S0 | **Human**, real modules, read only (hardware group B) |
| S2 | Operator screen and API | People can see calls with no AGV involved | S1 | Human review of the screen (hardware group B) |
| S3 | Broker on this PC | Link is ready for the AGV plan's P5 and P7 | Nothing in code | **Human**, administrator (hardware group D). Real install after AGV P0 |
| S4 | MQTT link and mapping, listen only | Live AGV state on the screen, as soon as the bridge exists | S2, S3 | Human check on the fake AGV. None on real hardware until the bridge is on |
| S5 | Dispatch against the fake AGV | Whole flow proved on the bench | S4 | Human check on the fake AGV. Never sends to the real AGV |
| S6 | LED driver against the simulator | Write path proved with no real write | S2, S4 | Human check on the simulator |
| S7 | First real LED write | Machine operators get feedback | S2, S6, Q2, approvals `DIO-WRITE-1` and `DIO-WRITE-2`, **AGV P0 done** | **Human, named approval, real module** (hardware group C) |
| S8 | Link test with the real AGV, orders refused | Real end-to-end link | **AGV P0 done**, S5, AGV P5 | **Human, real AGV** (hardware group D). Runs with AGV P7 |
| S9 | First real call from a button | The system does its job | **AGV P0**, S7 (or LEDs off), S8, AGV P8, AGV O1 to O3 closed | **Human, witnessed, named approval on the AGV side** (hardware groups G to J). Runs with AGV P9 |

**Order on real hardware.** Code may proceed in parallel on simulators, and every bench test uses loopback addresses and
the fake AGV, so it cannot reach the real AGV. On real hardware the order is:

| Order | What | Why |
|---|---|---|
| Any time | Hardware group B (S1 and S2 on real modules, read only) | It cannot move anything |
| First, before all below | Hardware group S, the hand trip | It is AGV plan P0: two MRU1 trips in a row, the second without At home, and one MRU4 trip, by hand with START and the AGV's own screen, `calling` off and no MQTT. Passing S means P0 is done. No MRU machine run has been done yet |
| After S | Hardware groups C (S7) and D (S3, S8 with AGV P7), and everything later | The owner's order: hand trip first, then MQTT and the station on top |
| First send, real station to real AGV | AGV plan P7 step 5 (hardware D7 to D9), in S8 L3, through `tools/test_sender.py --real` | Every order there is refused, because the lidar is absent |
| First send that can turn the wheels | Hardware G3, with the wheels lifted, then G4 on the floor. Both start from a real button through the station | `send_orders` true on the real AGV starts at S8 L4, where the free check holds every order back |

**The manual trip gate.** **Until P0 is recorded as done, `send_orders` must not be true on any setup that reaches the real AGV, and
no automatic departure test may run.** `mosquitto_pub` and `tools/test_sender.py` are never used to start the real AGV moving.

Record P0 in section 21. The station has no code check for this gate. It is a human rule, which the phases below restate.

### 20.2 S0: rescue the tests, pin the monitor

**Scope.** No behaviour change. Before anything else, because Temp can be cleaned.

**Files.** `tests/sim_modules.py`, `tests/config_sim.json`, `tests/test_monitor_unchanged.py` (from the rescued `sim.py`, `check.py`,
`recover.py`, `dying_server.py`, `test_config.json`). Read each before copying. The old `test_do_on.py` is not needed.

**Behaviour.** Simulator as in section 17.1, with writes forbidden by default.

**Tests first.** `test_monitor_unchanged.py`, except the two that need S1's changes. These pin existing code, so they pass on arrival, and
each must be seen to fail once by breaking the code on purpose, and then restoring it.

**Done when.** `python3.11 -m pytest tests -q` passes, and `git status` shows only new test files, the plan, and the existing
`.gitignore` change. **Human:** none.

### 20.3 S1: press detection and the call list

**Scope.** Buttons become saved calls, with no screen beyond the log and `/api/state`, and no MQTT.

**Files.** `engine.py` (3.3), `app.py` (starts the station when enabled), `config.json`, `.gitignore`, `README.md:5`, `station/config.py`,
`contract.py`, `presses.py`, `calls.py`, `persist.py`, `core.py`, `applog.py`.

**Behaviour.** Sections 3.3, 3.4, 4, 5, 6 and 16. With `calling.enabled` true and everything else off, a press appears in the saved file and in
`calling.queue`. Calls do not advance, since no AGV view exists.

**Tests first.** `test_presses.py`, `test_config_station.py`, `test_calls.py` (S1 subset), `test_persist.py`, `test_logging.py` (S1 subset),
and the two remaining in `test_monitor_unchanged.py`.

**Human step on real modules, read only.** No write is involved. S1 has no way to close a call, since cancel arrives in S2, and a
machine with an open call ignores its next press. So before I4 and I6, stop the app and delete `state/calls.json`. I2 and I5 do not
need that, because `press_samples` logs every rise, whatever its outcome.

| # | Do | Pass |
|---|---|---|
| I1 | Confirm the buttons are momentary (Q3) and ask what is wired on each DI | Noted |
| I2 | Press each of the 24 buttons in turn, watching the IO view | The named channel lights and no other. Records that bit order and polarity are proved. Update `README.md:69` and `PROTOCOL.md:105`, `:136`, `:580` |
| I3 | Check that DI 6, 7, E and F stay off | Noted, unless something else is wired |
| I4 | With an empty call list: hold a button and restart the app. Hold a button and pull the module's cable, then refit | `state/calls.json` has no call in either case |
| I5 | Several people press in their ordinary way, 20 presses each. Read `press_samples` and `cycle_time` from the log | Result recorded. Q10 is decided from it |
| I6 | With an empty call list: two buttons on one machine at once | `press_ambiguous` in the log, no call. The screen text is checked in S2 |

**Done when.** The tests pass, `app.py` with committed config behaves as today, and I1 to I6 are recorded. **Human:** I1 to I6.

### 20.4 S2: operator screen and API

**Scope.** Sections 14 and 15. All the AGV areas show "MQTT off", in amber.

**Files.** `index.html`, `app.py` (POST, section 15), `station/core.py` (snapshot, commands), `README.md`.

**Behaviour.** Cancel works on unsent calls, so it deletes at once. The rest is display, driven by a test double of the AGV view for the
pure rendering checks.

**Tests first.** `test_api.py`, `test_screen.py`. If no browser driver is installed, the screen tests assert on the JSON the page reads, and the
visual checks below stay human.

**Done when.** The tests pass. With `calling` off, the `/api/state` reply has today's keys, the rendered DOM with no `calling` key has no
calls-view element, and POST routes reply 501. A person has run the simulator's CLI and seen each row of section 14.3 that can be reached with
MQTT off (the rows for the page, MQTT off, modules, saved file, `STATION NOT RUNNING`) at a viewing distance agreed with the warehouse operator, and
the type is legible. The AGV rows move to S4's human check, and the LED rows to S6's. **Human:** screen review.

### 20.5 S3: broker on this PC

**Scope.** Section 11. A human step, with no station code. Q9, Q11 and Q12 should be answered first.

**Files.** `broker/mosquitto.conf.example`, `broker/acl.example`, `README.md:18`, `:23`, `network-diagram.html`. Everything else lives on the PC,
outside the repos.

**Behaviour.** Mosquitto is a service, bound to 192.168.2.250:1883, with passwords and ACL.

**Tests first.** B1 to B12 in section 11.5 are written down before the install. `tests/mosquitto_test.conf` is separate and can precede it.

**Done when.** B1 to B12 are recorded, with any corrections to section 11. **Human:** all of it, with administrator rights.

### 20.6 S4: MQTT link and mapping, listen only

**Scope.** The station hears the AGV, maps state to calls and shows it. It publishes nothing. `send_orders` stays false.

**Files.** `station/link.py`, `orders.py` (no publish yet), `mapping.py`, `core.py`, `requirements-station.txt`, `README.md:27`,
`tests/fake_agv.py`, `tests/mosquitto_test.conf`, `tests/contract_examples.py`.

**Behaviour.** Sections 7, 8.1, 9, 10 and 12. Adopted calls appear from a fake AGV's active order.

**Tests first.** `test_orders.py`, `test_mapping.py`, `test_link.py`, `test_link_broker.py`, `test_contract_copy.py`.

**Done when.** The tests pass, and a person has run `tests/fake_agv.py` by hand through a trip, watched the screen follow it, and seen each AGV
row of section 14.3 (broker, connection, stale `state`, `STARTUP`, `MANUAL`, restart, faults, `loads`). **Human:** that check. Also install
`paho-mqtt` and record the version.

### 20.7 S5: dispatch against the fake AGV

**Scope.** Sections 8 and 6.4, in full. `send_orders` is true only in `tests/config_sim.json`. The committed config keeps it false.

**Files.** `station/dispatch.py`, `core.py`, `tools/test_sender.py`, `tests/`.

**Behaviour.** A simulated button press, a real local broker and a fake AGV run a whole call and close it. Cancels, refusals, requeues,
aborts and restarts all behave as sections 6 to 9 say. `tools/test_sender.py` as in section 3.2, proved against the fake AGV only.

**Tests first.** `test_dispatch.py`, `test_end_to_end.py`, `test_restart.py`, the rest of `test_calls.py`, the `test_sender` part of `test_tools.py`.

**Done when.** All pass, three runs in a row with no flaky result, and a person has played a full queue of four machines on the screen. **Human:** that
check. **This phase never touches the real AGV.** The test config's broker is `127.0.0.1:18830`.

### 20.8 S6: LED driver against the simulator

**Scope.** Section 13, with all writes to the simulator. `write_enabled` stays false in the committed config. **No write to a real module.**

**Files.** `station/leds.py`, `station/dio_write.py`, `core.py`, `engine.py` (`hooks` only), `app.py` (shutdown), `README.md:42`, `:75`.

**Behaviour.** As in section 13. The test config uses `127.0.0.x` addresses. Add one guard: `CoilWriter` refuses to start if its target address is not
a loopback address unless `state/dio_write_approved.json` exists. That file is written by a person in S7. It is not in git, because `/state/` is ignored.
The flag alone is therefore not enough to reach a real module by accident. Add `test_real_address_without_approval_file_refuses`.

**Tests first.** `test_leds.py`.

**Done when.** The tests pass, and `sim_modules.forbidden()` is empty in every run with writes off. A person has seen each LED row of section 14.3 on the
simulator (`LED_MISMATCH`, `WRITER_STOPPED`, unmapped DO on, "would blink"). **Human:** that check.

### 20.9 S7: first real LED write (named approval)

**Scope.** The first write to a real module by this code. `PROTOCOL.md:52` requires explicit human approval and asking what is wired first. FC05 itself is proven
on these outputs: the owner confirmed on 2026-11-06 that `_obsolete-code/do_on.py` lights all four LEDs, and `tests/test_first_write.py` pins that this code sends the same frames.
Still unproven: the FC01 read-back of a real output, and that each output lights only its own LED when switched alone.

**Prerequisite.** AGV P0 recorded in section 21 (hardware group S, section 20.1). S2 and S6 done.

**Files.** `config.json` (locally, `write_enabled` true), `state/dio_write_approved.json`, `tools/led_test.py`, section 21 of this file, `PROTOCOL.md` section 5 with the results.

**Before asking for approval, the owner supplies (Q2):**

| Item | Recorded in section 21 |
|---|---|
| What is physically wired to DO0 and DO6 on each module, and to every other DO | Yes |
| Relay rating, life at the real load, minimum load | Skipped by the owner, 2026-11-06 (Q2) |
| LED voltage and current | Yes |
| Agreed blink period from section 13.5 | Yes |
| Someone standing at the LEDs, and how to cut output power | Yes |

**Before each approval:** the call list is empty (`state/calls.json` has no open calls, and every call from earlier tests is cancelled). The forced write of
13.4 follows the saved calls, so one left over would blink an LED beyond what the owner was told.

**Steps, under the two approvals named in section 21. Each approval is asked for and recorded on its own (`[OWNER GO]`, hardware C3 and C4):**

| Step | Do | Pass |
|---|---|---|
| W1 | Machines idle. App running with writes off. Call list empty. Read DO on the IO view | All mapped outputs read off, or the difference is explained before going on |
| W2 | `DIO-WRITE-1`: write DO0 on `192.168.2.10` on, then off, once, with `tools/first_write.py MRU1`, which uses `dio_write.write_coil`. The app is stopped first, so only one client is connected | LED `MRU1.LED` lights and goes off. The reply echoes. FC01 reads it back in the right bit |
| W3 | Same for DO6 on `.10`, DO0 and DO6 on `.11`: `tools/first_write.py MRU2`, `MRU3`, `MRU4`, or `all` for W2 and W3 together | Each lights its own LED |
| W4 | `DIO-WRITE-2`: a person creates `state/dio_write_approved.json`. Call list empty. `tools/led_test.py` on each LED: solid, blink at the measured period, off. Then the app with `write_enabled` true, one call by button, no MQTT | Only that machine's LED changes. Then the LED blinks. `cycle_s` with writes is recorded. Buttons still work during blinking |
| W5 | Cancel the call | LED off |
| W6 | Pull the module's cable while blinking, refit | LED unknown on screen. On return, forced write gives the right value |
| W7 | Power-cycle the module while blinking | Record whether outputs clear (`PROTOCOL.md:55`). Forced write gives the right value |
| W8 | Close the console, then Ctrl+C on a new run | LEDs off |
| W9 | Kill the process in Task Manager while LED is on, then restart | LED stays on after the kill, and start-up corrects it. Record this |
| W10 | Blink for 1 hour on the bench | Cycle count as computed. No read-back mismatches |

**Tests first.** `test_leds.py` and the `led_test` part of `test_tools.py` pass on the same build.

**Done when.** W1 to W10 are recorded in section 21, and `PROTOCOL.md` tags are updated to `[TESTED]` where earned. After this, `write_enabled` can stay on, with the
owner's agreement. **Human:** all of it.

### 20.10 S8: link test with the real AGV (orders refused)

**Scope.** The station part of AGV plan P7. The rear lidar is absent, so every order must be refused.

**Prerequisite.** AGV P0 recorded in section 21. AGV plan P5 done, with `station.enabled` true only for this test.

**Files.** `config.json` locally, with `mqtt.enabled` true. No code unless a step fails.

**Watcher.** A `mosquitto_sub` as user `watch` (section 11.2) runs on the station PC throughout, and its output is kept.

**Steps.**

| Step | Do | Pass |
|---|---|---|
| L1 | AGV plan P7 steps 1 to 3 | AGV side |
| L2 | AGV plan step 4 (selector MANUAL, At home, confirm READY, AUTO, wait 5 s), `send_orders` false. Watch the screen | `ONLINE`. Trolley "unknown". `NOT_READY`: `TROLLEY_UNKNOWN`, `REAR_FIELD_UNKNOWN` in plain words. Call queued by a real button stays `QUEUED`, not free |
| L3 | AGV plan steps 5 to 7. Step 5 (hardware D7 to D9) is the first time the real station PC sends to the real AGV, through `tools/test_sender.py --real`. Person at the E-stop | As it says. The station's own client takes no part. **AGV does not move, no horn** |
| L4 | `send_orders` true, with a real button. Person at the E-stop | Free check holds back. The station log has no `order_first_send`, the AGV's `state` shows no `DEPARTURE_REFUSED`, and the watcher shows no message on `order` |
| L5 | AGV plan steps 8 and 8b: Wi-Fi off 8 to 12 s, then 30 s | Screen: link lost within about 3 s. After 30 s, last will about 15 s after silence. Recovers on return |
| L6 | Stop the Mosquitto service, then start it | "Broker not reachable", then recovers. Calls unchanged |
| L7 | Restart `app.py` with a queued call | Call still there, nothing sent while not free |
| L8 | AGV plan step 10: route compile time | Recorded. Section 8.2's resend load is judged from it |
| L9 | AGV plan step 11, `station.enabled` false, then back to `send_orders` false | Screen shows "AGV not online" |

**Tests first.** `test_end_to_end.py` passes on the same build.

**Done when.** All steps are recorded, and the owner has seen L3. **Human:** all of it, with the real AGV.

### 20.11 S9: first real call from a button

**Scope.** The station part of AGV plan P9. The real button and the station are the only way the real AGV is started: `mosquitto_pub` and
`tools/test_sender.py` are never used for it.

**Prerequisites.** AGV P0 and P8 are done, with AGV O1 to O3 closed and the owner's named approval recorded in the AGV plan. S8 is done, and the P7 steps are
repeated as AGV plan P9 says. S7 is done, or LEDs stay off and the owner accepts that for the test. Q8 is decided.

**Files.** `config.json` locally: `calling.enabled`, `mqtt.enabled`, `send_orders` true. Section 21.

**Steps (witnessed: one person at the E-stop, nobody in the bay but the test team).** Hardware groups G and J are the single acceptance list, shared with AGV P9,
and the first send that can turn the wheels is G3 (section 20.1). J5 to J8 run before J1 to J3, and **no person goes to the hitch with a call waiting and the selector in AUTO
until the J rehearsal has passed**. The rows below add only what the station must show as those groups and groups H and I run, and they are not a separate test run.

| Step | Do | Pass |
|---|---|---|
| R1 | Press MRU1 type A at the machine (G4) | Screen: call, type A. LED blinks. Horn 2 s, AGV goes to `ATT` by itself. LED solid on arrival at `ATT` |
| R2 | Press again | Ignored, counted on screen |
| R3 | Press START at `ATT` with no trolley | Refused. Screen shows "no trolley" |
| R4 | Hitch type A, START | LED stays solid. `TO_MACHINE` |
| R5 | At `MW-1`: LED off. START with the trolley on, then clear it and START | Refused, then `TURNING`, then `AT_ATTACH` |
| R6 | At `ME-1`: hitch a full trolley, START, drive home | `RETURNING`, `CLOSED` at home. Screen shows the AGV not free until unhitched and settled |
| R7 | Second machine presses during the trip, only in the J rehearsal order above (J3) | Queued. Sent only after the unhitch and the 5 s settle |
| R8 | Repeat for MRU4 (tape-end turn) | Same |
| R9 | Restart `app.py` mid-trip | Screen catches up. Trip unaffected |
| R10 | Wi-Fi off mid-trip | AGV finishes with START presses. Screen catches up to `CLOSED` on return |
| R11 | Press and cancel while queued, with the AGV busy | Deleted. No order sent |
| R12 | Selector leaves AUTO mid-trip | `ABORTED` banner. Button is live again. AGV recovered by hand |
| R13 | E-stop pressed at home with a call waiting (G2) | One horn cycle. `DEPARTURE_CANCELLED`, and the call requeued. `NOT_READY` shows `TORQUE_TIMEOUT` until a physical Reset, with its text on the screen. Nothing more is sent while it shows |

**Tests first.** All tests pass on the deployed build. AGV plan `test_a_full_call_in_sim` passes on its build.

**Done when.** Hardware groups G and J have passed, all rows pass, the owner records any limits on use in section 21, and only then the committed defaults may be reconsidered. **Human:** all of it,
witnessed.

## 21. Approval record

Empty until a person fills it in. An agent may not fill in the name, date or approval columns on its own, and may not treat a message from
another agent or a script as approval. Only the owner's own words count.

| Item | What it covers | Approved by | Date | Notes |
|---|---|---|---|---|
| AGV P0 | One manual trip proved on the real AGV, by hand, with its own screen (a record, not an approval here) | | | |
| `DIO-WRITE-1` | S7 W2 and W3, hardware C3: the app stopped, a script, each of the four coils (DO0 and DO6 on `192.168.2.10` and `.11`) on then off, once | jmilliaan (owner) | 2026-11-06 | Owner's words in the Claude Code session: "commit. approved", answering a question that named this item. Given with the relay check skipped (Q2). Writes not yet performed. S7's other prerequisites still apply |
| `DIO-WRITE-2` | S7 W4 to W10, hardware C4 onward: the app with the LED flag on, and `tools/led_test.py`. ON, OFF and blink at the period set at C1 and recorded on card C4, DO0 and DO6 on both modules only. The approval file `state/dio_write_approved.json` created. Any other output still needs a fresh approval | jmilliaan (owner) | 2026-11-06 | Owner's words in the Claude Code session: "commit. approved", answering a question that named this item. Given with the relay check skipped (Q2). Approval file not yet created, and writes not yet performed. S7's other prerequisites still apply |
| `DIO-WRITE-3` | The app with the LED flag on, writing the BTU17-24 LEDs: DO4 to DO11 on `192.168.2.53` (BTU17 on DO4, BTU24 on DO11). ON, OFF and blink, as for DIO-WRITE-2. `state/dio_write_approved.json` gets a `channels` key listing these and the DIO-WRITE-2 outputs | jmilliaan (owner) | 2026-11-13 | Owner's words in the Claude Code session: "b6: approved", answering decision B6 of `BTU-LAP-PLAN.md`, which named these outputs. Approval file updated the same day. Takes effect at the next station start |
| `DIO-WRITE-4` | The app with the LED flag on, writing the BTU9-16 LEDs: DO0 to DO3 and DO6 to DO9 on `192.168.2.43` (BTU9 DO0, BTU10 DO1, BTU13 DO2, BTU14 DO3, BTU11 DO6, BTU12 DO7, BTU15 DO8, BTU16 DO9). ON, OFF and blink, as for DIO-WRITE-2 | jmilliaan (owner) | 2026-11-14 | Owner's words in the Claude Code session: "ok implement all", answering a list whose item 4 asked for this approval by these outputs. Approval file updated the same day. Takes effect at the next station start |
| Keep `write_enabled` on | LED writes in daily use | | | |
| First real button call | S9, after the AGV plan's approval for P9 | | | |

Facts to record for S7:

| Fact | Value |
|---|---|
| Wired to DO0 and DO6, each module | The `MRUn.LED` lamps. Owner, 2026-11-06: "wiring is all good" |
| Wired to any other DO | Not itemised. Same statement from the owner. `first_write.py` notes any that read on, and never touches them |
| Relay part or datasheet | Skipped by the owner, 2026-11-06 |
| Rated life at the real load | Skipped by the owner, 2026-11-06 |
| Minimum switching load | Skipped by the owner, 2026-11-06 |
| LED voltage and current | |
| Blink period chosen | |
| Mosquitto version | 2.1.2 |
| `paho-mqtt` version | 2.1.0 |
| Measured `cycle_s` without and with writes | |

Facts from the AGV, 2026-11-06. Reported by the Claude Code agent on the vehicle at `9e40330`, plus the station's own checks where the last column says so. They are readings, not approvals: AGV P0 above stays blank.

| Fact | Value | Effect here | Checked by |
|---|---|---|---|
| AGV P0 | Not proven. No logged trip has reached home in the right lane. Two MRU1 trips and one MRU4 are still owed | The manual trip gate in section 20 stands | Vehicle trip logs |
| Taught stops | `HOME-N`, `ATT`, `MW-1` to `MW-4`, `ME-1` to `ME-4` all taught, and MRU1 to MRU4 compile offline. The AGV plan's "`HOME-N` is not taught" is out of date | Node ids match section 12 | Vehicle |
| Rear scanner | Not fitted, `rear.source` is `none`. Every order is refused with `TROLLEY_UNKNOWN` and `REAR_FIELD_UNKNOWN` | `fieldViolation` is true and `loads` is left out until it is fitted. The AGV's report says false; the code gives true | Vehicle; AGV code run on the station PC |
| `STARTUP` with the base in fault | Lasts as long as the fault, with no reason in the message. AGV plan R3 makes this deliberate, so a live order is not read as Aborted | A shown call stays frozen and the screen says "AGV starting" | AGV code run on the station PC |
| False arrival | At 11:25 an MRU4 trip ended 1.26 m off, on the south bay, and reported "served". Not known to be fixed | The station trusts arrival: row 3 closes the call and the next one can go. Check during P0 | Vehicle plan-4 section 11.1 |
| Wi-Fi firmware crashes | During trips, at least 10 s without link, on 3 of the last 4 boots before the check. No link data exists from a moving AGV | Expect link lost on screen during trips. Section 9 of the contract covers it | Vehicle journal |
| AGV default gateway | 192.168.2.5, the then station PC, not the 192.168.2.10 in `alpha-setup.md`. Owner confirmed for both units, 2026-11-14. Since the handover `.5` is the old Windows PC and the station is `.250` (handover plan, D11) | MQTT stays on the subnet, so it does not depend on this | Vehicle |
| Ping to this PC | No replies, while TCP to 1883 worked 302 of 302: median 8.1 ms, worst 88 ms, AGV at rest. Dropped ICMP is inferred | Check the link with a TCP connect, not ping | Vehicle |
| DIO MAC addresses | 192.168.2.10 is `08:2c:14:ac:00:00` and 192.168.2.11 is `08:2c:18:46:00:00`. The AGV's panel DIO at 192.168.1.30 also reports the first one, on another network | No clash here unless those networks are bridged | This PC's ARP table; vehicle |
| Departure warning | 2.0 s measured. Torque wait up to 4.0 s for a station order | The 6 s cancel watch is check 4's 5 s plus 1 s, not the warning, so it stands | Vehicle trip logs |
| Trip times, MRU1 | HOME to `ATT` about 57 s, `ATT` to `MW-1` about 142 s, `MW-1` to `ME-1` 29 to 33 s, `ME-1` to HOME at least 135 s, never logged to arrival. Time at stops is extra | The station has no trip time limit, so nothing needs changing | Vehicle trip logs |
| E-stop | Inferred from torque loss, not read. **AGV O13, owner's decision 2026-11-06: "does not abort trip".** Reset after an E-stop must not abort the trip. The AGV code still aborts it today, and contract item 10 still describes that | AGV side, 2026-11-16, uncommitted and not yet on the vehicle: `MANUAL` comes from the panel E-stop (Flexi Soft Q3) or a run still held as `estop`; Release, Reset, Start continues the trip; torque lost with the E-stop not pressed is hold cause `chain`, `MANUAL` not set. The screen says "hold: E-stop pressed or not yet restarted" and words both causes (section 14.3). No station code depends on it. Contract item 10 changes in both copies when the AGV code does | Vehicle; AGV plan; owner |
| AGV 2 | `.30` does not answer and there is no `agv-02` profile. Plans not confirmed | Nothing changes | Vehicle |
| LED sequence, owner 2026-11-06 | Blinking from the press until the AGV reaches `ATT`, solid from arrival at `ATT` until it stops at `MW-n`, then off | Built in `station/mapping.py`, row 11. **This differs from row 11 of the contract's mapping table, which says blink.** The contract text changes in both copies later. Writes stay off until `tools/first_write.py` and W4 are done | `tests/test_mapping.py`, `tests/test_leds.py` |
| Link rule, asked for by the AGV side | With MQTT on, the AGV counts as reachable only with a state under 3 s old. A press otherwise makes no call. Every waiting call is withdrawn when the link goes, and after a station restart. A trip under way is never touched. A departure cancelled during an outage is not retried. An order names a state received since the last link change, and a repeated `ONLINE` is not a link change | Built in `station/core.py` and `station/dispatch.py`. **This differs from contract section 9 ("Queue waits", "reloads its saved call list") and sections 6 and 8 on the queue.** The contract text changes in both copies later | `tests/test_no_held_over.py` |

## Interface contract

**Contract version 1.6, 2026-11-24, signed off by the owner.** Between the station (`gvievo-sta`) and the AGV (`gvievo-01`).

**Changes from 1.5** are in [`contract-v1.6.md`](contract-v1.6.md), which is part of this contract:
- traffic control at HOME (zone Z1 DEPART and the RELEASE zone CLUSTER);
- the `responses` topic and `state.zoneRequests`;
- AGV 2's order shapes;
- the broker at 192.168.2.250 with its ACL.

Where the text below and that file differ, that file wins. The v1.5 text follows, with the broker address and topic list updated.

**Changes from 1.4.** The BTU9-16 side of the stop table shifted by one (owner's drawing, 2026-11-17). `R2-k` serves
BTU(25 − k) and BTU(16 − k) for k 1 to 7. `R2-8` serves BTU17 alone. BTU16 alone has a new stop, `R2-0`, the first met on
the lap, before `R2-1`. A wait at `R2-0` for BTU16 alone has no `machines` parameter (section 2). The face-to-face
example is now BTU24 and BTU15 at `R2-1`. Every BTU17-24 order is unchanged, byte for byte, and so is every MRU order.

**Changes from 1.3.** BTU9 to BTU16 are served too. They face BTU17 to BTU24 and share their swap stops. Two BTUs
facing each other are one stop, released by one START. A swap wait names its machines in a `machines` parameter
whenever they are not just the stop's own BTU17-24 machine (sections 2, 6.1, 8, 10, 11). Every v1.3 order is
unchanged, byte for byte.

**Changes from 1.2.** BTU17 to BTU24 are served by station orders: one BTU, or two in one lap, closer first (sections
2, 6.1, 7, 8, 10, 11). With the calling switch on, the AGV's own screen takes no new calls (section 10). MRU orders
are unchanged.

**Changes from 1.1.** A pair order serves two MRU machines in one trip (sections 2, 5, 6.1, 7, 8, 10). The home node
is named by the site (section 2). MRU4 turns mid-line. Row 11's LED is solid. A waiting call is kept through a link
loss, and an unseen order is resent with the same orderId (sections 8 and 9). `station.no_trolley_run` is described
(section 7). A one-machine order is unchanged.

**Status.** This is a subset of VDA5050 3.0.0 over MQTT. It is not VDA5050 compliant and must not be called compliant. Section 10 lists what is missing and where it deviates. Buttons, trolley types, LEDs, the screen and the call list are outside this contract and stay on the station. The trolley type is never sent to the AGV.

### 1. Transport

**Broker.** Mosquitto on the station PC, MQTT 3.1.1, TCP `192.168.2.250:1883` (since v1.6; it was `192.168.2.5`), listener bound to that address only. Settings: `persistence false`, `allow_anonymous false`, a password file and an ACL file kept outside both repos.

**Topics.** `manufacturer` is `gvi`. `serialNumber` is `agv1`, and `agv2` for AGV 2. The `version` field in every message is `"3.0.0"`.

| Topic | Published by | Subscribed by | QoS | Retain |
|---|---|---|---|---|
| `vda5050/v3/gvi/agv1/order` | station | AGV | 0 | no |
| `vda5050/v3/gvi/agv1/instantActions` | station | AGV | 0 | no |
| `vda5050/v3/gvi/agv1/state` | AGV | station | 0 | no |
| `vda5050/v3/gvi/agv1/connection` | AGV, and the broker for the last will | station | 1 | yes |

AGV 2 uses the same topics with `agv2` in place of `agv1`. Since v1.6 each AGV also has `vda5050/v3/gvi/agvN/responses` (station → AGV, QoS 0, no retain; [`contract-v1.6.md`](contract-v1.6.md) section 1). No other topic exists.

**Clients.**

| Client id | Username | Address | May publish | May subscribe |
|---|---|---|---|---|
| `gvi-station` | `station` | 192.168.2.250 | `.../+/order`, `.../+/instantActions`, `.../+/responses` | `.../+/state`, `.../+/connection` |
| `gvi-agv1` | `agv1` | 192.168.2.110 | own `state`, `connection` | own `order`, `instantActions`, `responses` (v1.6) |
| `gvi-agv2` | `agv2` | 192.168.2.120 | own `state`, `connection` | own `order`, `instantActions`, `responses` |
| any test tool id, never a client id above | `watch` | the station PC (the firewall allows only the two AGV addresses from elsewhere) | nothing | `vda5050/v3/gvi/#`, read only, for test watchers and logs |

**Session.** Clean session true, keepalive 10 s, reconnect every 2 s. Neither client keeps an offline queue: a publish while disconnected is dropped.

**Connect order on the AGV.** (1) Connect with the last will set. (2) Subscribe. (3) Publish `ONLINE`. (4) Publish `state`. The last will is on the `connection` topic, QoS 1, retain true. To leave in an orderly way, publish `OFFLINE`, then disconnect. The station has no last will.

**Receive rules on the AGV.** An `order` or `instantActions` message with the MQTT retain flag set is discarded with no effect and no report.

**Clocks.** `timestamp` is UTC, `YYYY-MM-DDTHH:mm:ss.fffZ`, for logs only. No rule on either side compares a timestamp with a clock. `headerId` is per topic, +1 on each send, and restarts at 0 when the process restarts.

### 2. Order

The station builds an order from this table. The AGV owns its route, its junctions and its U-turn.

| Machine | Release node | Take node | U-turn, on the AGV only, never sent |
|---|---|---|---|
| MRU1 | `MW-1` | `ME-1` | mid-line `UT-MRU1` |
| MRU2 | `MW-2` | `ME-2` | mid-line `UT-MRU2` |
| MRU3 | `MW-3` | `ME-3` | mid-line `UT-MRU3` |
| MRU4 | `MW-4` | `ME-4` | mid-line `UT-MRU4` (since 2026-11-11, was the tape end `U-MRU`) |

**Home node.** The examples use `HOME-N`. The live site's home node is `HOME-N2`. The station takes it from its
config (`home_node`) and the AGV checks it against its own mission, so the name is the site's, not the contract's.

A one-machine order has exactly this shape, with `n` = 1 to 4:

| sequenceId | Item | Action |
|---|---|---|
| 0 | node `HOME-N` | none |
| 1 | edge `HOME-N:ATT` | none |
| 2 | node `ATT` | `waitForTrigger`, id `<orderId>:ATT` |
| 3 | edge `ATT:MW-n` | none |
| 4 | node `MW-n` | `waitForTrigger`, id `<orderId>:MW` |
| 5 | edge `MW-n:ME-n` | none |
| 6 | node `ME-n` | `waitForTrigger`, id `<orderId>:ME` |
| 7 | edge `ME-n:HOME-N` | none |
| 8 | node `HOME-N` | none |

**U-turn.** The U-turn lies inside edge `MW-n:ME-n`. There is no U-turn node or action. The AGV looks up how to turn in its own mission, so every turn looks the same on the wire.

**Pair order.** Two different MRU machines, `a` and `b`, where `a` is the closer one: its release comes first in circuit order (`MW-1`, `MW-2`, `MW-3`, `MW-4`), whoever called first. The AGV releases at both, turns, takes at `b`, then at `a`, and goes home. It stops at `a` twice. The shape is exactly:

| sequenceId | Item | Action |
|---|---|---|
| 0 | node `HOME-N` | none |
| 1 | edge `HOME-N:ATT` | none |
| 2 | node `ATT` | `waitForTrigger`, id `<orderId>:ATT` |
| 3 | edge `ATT:MW-a` | none |
| 4 | node `MW-a` | `waitForTrigger`, id `<orderId>:MW-a` |
| 5 | edge `MW-a:MW-b` | none |
| 6 | node `MW-b` | `waitForTrigger`, id `<orderId>:MW-b` |
| 7 | edge `MW-b:ME-b` | none |
| 8 | node `ME-b` | `waitForTrigger`, id `<orderId>:ME-b` |
| 9 | edge `ME-b:ME-a` | none |
| 10 | node `ME-a` | `waitForTrigger`, id `<orderId>:ME-a` |
| 11 | edge `ME-a:HOME-N` | none |
| 12 | node `HOME-N` | none |

In a pair the action id ends in the node id (`:MW-1`), because there are two releases and two takes. The U-turn lies inside edge `MW-b:ME-b`, at `b`'s turn point. Each machine gets one empty trolley and sends one full trolley, so at most two trolleys are towed, in a row, in any order. Which calls make a pair, and how long the station waits for a second call, is the station's business and outside this contract. The AGV never waits for or picks a second machine.

**Fixed values.** All nodes and edges are `released: true`. `orderUpdateId` is always 0. `waitForTrigger` is always `blockingType: "HARD"` with `triggerType: ["LOCAL"]`, and each one is one physical START press. No `nodePosition`, `trajectory`, descriptors or other optional fields are sent.

**orderId.** `MRUn-YYYYMMDDTHHMMSS` or `BTUn-YYYYMMDDTHHMMSS` for one machine, `MRUa+MRUb-YYYYMMDDTHHMMSS` or `BTUa+BTUb-YYYYMMDDTHHMMSS` for a pair (closer machine first; at one stop the BTU17-24 side first), from the station clock when the order is created. It is unique and opaque to the AGV, which reads the machines from the nodes and the `machines` parameters. Only the station reads the machines out of it. A resend keeps the orderId (section 8). A new attempt, after `DEPARTURE_CANCELLED`, gets a new one.

**BTU order (since v1.3).** BTU17 to BTU24 sit on row 2 of circuit C-BTU. Each has one swap stop, where the operator
swaps the trolley and presses START. `R2-k` means BTU(25 − k), and since v1.4 also a machine facing it across the row.
Since v1.5 that is BTU(16 − k) for k 1 to 7, `R2-8` has no facing machine, and BTU16 has its own stop `R2-0`, 4.74 m
before `R2-1`:

| Swap node | `R2-0` | `R2-1` | `R2-2` | `R2-3` | `R2-4` | `R2-5` | `R2-6` | `R2-7` | `R2-8` |
|---|---|---|---|---|---|---|---|---|---|
| Own machine | BTU16 | BTU24 | BTU23 | BTU22 | BTU21 | BTU20 | BTU19 | BTU18 | BTU17 |
| Facing machine (BTU9-16 side, v1.5) | none | BTU15 | BTU14 | BTU13 | BTU12 | BTU11 | BTU10 | BTU9 | none |

A BTU order serves one BTU, or two different BTUs with the closer stop first: the first met on the lap, `R2-0` first
and `R2-8` last, whoever called first. Two BTUs facing each other share one stop, so their order has the one-stop
shape with both named at it. There is no U-turn. After the last swap the AGV drives home without stopping.

**`machines` (v1.4).** A swap wait carries a second action parameter, after `triggerType`, exactly
`{"key": "machines", "value": [...]}`, whenever the stop serves anything other than just its own machine. The list
holds the stop's machines in order, own machine first: `["BTU15"]`, `["BTU24", "BTU15"]`. A stop serving only its own
machine has no `machines` parameter, so a wait without one means the own machine, exactly as in v1.3, and
`["BTU24"]` alone is never sent. At `R2-0` the own machine is BTU16 and there is no other, so a wait at `R2-0` never
has a `machines` parameter (v1.5). Every name must sit at that very node. One spelling only: the AGV builds the
canonical order and compares it.

One BTU stop, `j`, has exactly this shape:

| sequenceId | Item | Action |
|---|---|---|
| 0 | node `HOME-N` | none |
| 1 | edge `HOME-N:ATT` | none |
| 2 | node `ATT` | `waitForTrigger`, id `<orderId>:ATT` |
| 3 | edge `ATT:R2-j` | none |
| 4 | node `R2-j` | `waitForTrigger`, id `<orderId>:R2-j`, with `machines` as above |
| 5 | edge `R2-j:HOME-N` | none |
| 6 | node `HOME-N` | none |

Two BTU stops, `R2-j` and `R2-k` with `j` < `k`, have exactly this shape. `j` and `k` run from 0 to 8, so `R2-0` is
always the closer stop:

| sequenceId | Item | Action |
|---|---|---|
| 0 | node `HOME-N` | none |
| 1 | edge `HOME-N:ATT` | none |
| 2 | node `ATT` | `waitForTrigger`, id `<orderId>:ATT` |
| 3 | edge `ATT:R2-j` | none |
| 4 | node `R2-j` | `waitForTrigger`, id `<orderId>:R2-j` |
| 5 | edge `R2-j:R2-k` | none |
| 6 | node `R2-k` | `waitForTrigger`, id `<orderId>:R2-k` |
| 7 | edge `R2-k:HOME-N` | none |
| 8 | node `HOME-N` | none |

A BTU action id ends in the node id: one wait per stop, whatever machines it serves. An order serves at most two
BTUs, so a face-to-face pair is a whole lap. An order never mixes MRU and BTU. Shapes are told apart by their node ids,
not their node count: one BTU stop has 4 nodes, while two BTU stops and one MRU both have 5. Which calls make a lap, and how long
the station waits for a second BTU call, is the station's business and outside this contract.

**`seenStateHeaderId` (extension, not in the spec).** The `headerId` of the newest `state` the station has received. It proves freshness without clocks (section 8).

Order for MRU3:

```json
{
  "headerId": 12,
  "timestamp": "2026-11-05T01:15:31.200Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "seenStateHeaderId": 1042,
  "nodes": [
    {"nodeId": "HOME-N", "sequenceId": 0, "released": true, "actions": []},
    {"nodeId": "ATT", "sequenceId": 2, "released": true, "actions": [{"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "MW-3", "sequenceId": 4, "released": true, "actions": [{"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "ME-3", "sequenceId": 6, "released": true, "actions": [{"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "HOME-N", "sequenceId": 8, "released": true, "actions": []}
  ],
  "edges": [
    {"edgeId": "HOME-N:ATT", "sequenceId": 1, "released": true, "actions": []},
    {"edgeId": "ATT:MW-3", "sequenceId": 3, "released": true, "actions": []},
    {"edgeId": "MW-3:ME-3", "sequenceId": 5, "released": true, "actions": []},
    {"edgeId": "ME-3:HOME-N", "sequenceId": 7, "released": true, "actions": []}
  ]
}
```

Order for MRU1 and MRU3, a pair:

```json
{
  "headerId": 12,
  "timestamp": "2026-11-11T03:15:01.200Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU1+MRU3-20261111T101500",
  "orderUpdateId": 0,
  "seenStateHeaderId": 1042,
  "nodes": [
    {"nodeId": "HOME-N", "sequenceId": 0, "released": true, "actions": []},
    {"nodeId": "ATT", "sequenceId": 2, "released": true, "actions": [{"actionId": "MRU1+MRU3-20261111T101500:ATT", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "MW-1", "sequenceId": 4, "released": true, "actions": [{"actionId": "MRU1+MRU3-20261111T101500:MW-1", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "MW-3", "sequenceId": 6, "released": true, "actions": [{"actionId": "MRU1+MRU3-20261111T101500:MW-3", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "ME-3", "sequenceId": 8, "released": true, "actions": [{"actionId": "MRU1+MRU3-20261111T101500:ME-3", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "ME-1", "sequenceId": 10, "released": true, "actions": [{"actionId": "MRU1+MRU3-20261111T101500:ME-1", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "HOME-N", "sequenceId": 12, "released": true, "actions": []}
  ],
  "edges": [
    {"edgeId": "HOME-N:ATT", "sequenceId": 1, "released": true, "actions": []},
    {"edgeId": "ATT:MW-1", "sequenceId": 3, "released": true, "actions": []},
    {"edgeId": "MW-1:MW-3", "sequenceId": 5, "released": true, "actions": []},
    {"edgeId": "MW-3:ME-3", "sequenceId": 7, "released": true, "actions": []},
    {"edgeId": "ME-3:ME-1", "sequenceId": 9, "released": true, "actions": []},
    {"edgeId": "ME-1:HOME-N", "sequenceId": 11, "released": true, "actions": []}
  ]
}
```

Order for BTU24 and BTU15, a face-to-face pair at one stop:

```json
{
  "headerId": 14,
  "timestamp": "2026-11-17T03:20:00.500Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "BTU24+BTU15-20261117T102000",
  "orderUpdateId": 0,
  "seenStateHeaderId": 2210,
  "nodes": [
    {"nodeId": "HOME-N", "sequenceId": 0, "released": true, "actions": []},
    {"nodeId": "ATT", "sequenceId": 2, "released": true, "actions": [{"actionId": "BTU24+BTU15-20261117T102000:ATT", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "R2-1", "sequenceId": 4, "released": true, "actions": [{"actionId": "BTU24+BTU15-20261117T102000:R2-1", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}, {"key": "machines", "value": ["BTU24", "BTU15"]}]}]},
    {"nodeId": "HOME-N", "sequenceId": 6, "released": true, "actions": []}
  ],
  "edges": [
    {"edgeId": "HOME-N:ATT", "sequenceId": 1, "released": true, "actions": []},
    {"edgeId": "ATT:R2-1", "sequenceId": 3, "released": true, "actions": []},
    {"edgeId": "R2-1:HOME-N", "sequenceId": 5, "released": true, "actions": []}
  ]
}
```

Order for BTU24 and BTU19, a BTU pair:

```json
{
  "headerId": 12,
  "timestamp": "2026-11-13T03:15:01.200Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "BTU24+BTU19-20261113T101500",
  "orderUpdateId": 0,
  "seenStateHeaderId": 1042,
  "nodes": [
    {"nodeId": "HOME-N", "sequenceId": 0, "released": true, "actions": []},
    {"nodeId": "ATT", "sequenceId": 2, "released": true, "actions": [{"actionId": "BTU24+BTU19-20261113T101500:ATT", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "R2-1", "sequenceId": 4, "released": true, "actions": [{"actionId": "BTU24+BTU19-20261113T101500:R2-1", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "R2-6", "sequenceId": 6, "released": true, "actions": [{"actionId": "BTU24+BTU19-20261113T101500:R2-6", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
    {"nodeId": "HOME-N", "sequenceId": 8, "released": true, "actions": []}
  ],
  "edges": [
    {"edgeId": "HOME-N:ATT", "sequenceId": 1, "released": true, "actions": []},
    {"edgeId": "ATT:R2-1", "sequenceId": 3, "released": true, "actions": []},
    {"edgeId": "R2-1:R2-6", "sequenceId": 5, "released": true, "actions": []},
    {"edgeId": "R2-6:HOME-N", "sequenceId": 7, "released": true, "actions": []}
  ]
}
```

### 3. Connection messages

Online, retained:

```json
{
  "headerId": 0,
  "timestamp": "2026-11-05T00:58:02.100Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "connectionState": "ONLINE"
}
```

Orderly offline, retained:

```json
{
  "headerId": 1,
  "timestamp": "2026-11-05T09:30:00.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "connectionState": "OFFLINE"
}
```

Last will, set at connect, so its `headerId` and `timestamp` are old by the time it is delivered:

```json
{
  "headerId": 0,
  "timestamp": "2026-11-05T00:58:02.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "connectionState": "CONNECTION_BROKEN"
}
```

The station treats a missing retained message, after a broker restart, as not online.

### 4. instantActions

`cancelOrder` is the only instant action, and its `orderId` parameter is required. The rules are in section 9.

```json
{
  "headerId": 3,
  "timestamp": "2026-11-05T01:15:33.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "actions": [{"actionId": "cancel-MRU3-20261105T081530", "actionType": "cancelOrder", "blockingType": "NONE", "actionParameters": [{"key": "orderId", "value": "MRU3-20261105T081530"}]}]
}
```

### 5. How the AGV fills state

**Publishing.** Within 200 ms of a change to any field below, and at least once per second. Related changes go in one message.

| Field | Value |
|---|---|
| `orderId`, `orderUpdateId` | Current or last accepted order. `""` and 0 after a restart. Kept after the order ends. |
| `lastNodeId`, `lastNodeSequenceId` | Last order node reached at rest. `HOME-N` and 0 on acceptance. `""` and 0 after a restart. Not blanked by a mode change. |
| `nodeStates`, `edgeStates` | Nodes and edges not yet passed. A node and the edge leading to it go together on arrival. Both are empty when no order is active. |
| `loads` | Section 7. |
| `driving` | True when the commanded `v_mps` or `omega_rad_s` is not zero. This is commanded speed, not measured speed. False during the warning horn and any hold. |
| `actionStates` | The order's wait actions, three for one machine and five for a pair, kept until the next accepted order. `WAITING` until the AGV stops at the node. `RUNNING` while stopped there. `FINISHED` when the warning ends and the AGV starts to move, not at the press. `FAILED` if the order ends first. |
| `instantActionStates` | The last 5 cancel results. Cleared on an accepted order. |
| `powerSupply` | **`stateOfCharge: 0`, `charging: false`, fixed.** The AGV has no battery reading and no charge detection. The schema requires both fields, so these are placeholders. The station must ignore `powerSupply` and must not display it. |
| `operatingMode` | `AUTOMATIC` when the line layer is running, the panel is valid and the selector is AUTO. `STARTUP` while the supervisor is starting, changing layer or stopping. `MANUAL` in every other case. Other enum values are not used. |
| `errors` | Section 6.3. |
| `safetyState.activeEmergencyStop` | **`MANUAL` only while the hold cause is `estop`, otherwise `NONE`.** The AGV infers this from drive torque being gone with the field clear. It does not read the E-stop chain, so `NONE` does not prove that no E-stop is pressed. Display only. |
| `safetyState.fieldViolation` | True when a protective field is violated or its state is unknown. Display only. |

Not sent: `paused`, `maps`, `zoneSets`, `mobileRobotPosition`, `velocity`, `information`, and all other optional fields.

### 6. State and call states

#### 6.1 Mapping rule

The station runs this table on every `state` message whose `operatingMode` is not `STARTUP`. `O` is the call's current orderId. ATT, MW and ME are the `actionStatus` of `O:ATT`, `O:MW` and `O:ME`. In a pair, each of the two calls runs the table on its own, with `O:MW-n` and `O:ME-n` of its own machine as MW and ME, and `O:ATT` shared. A BTU call reads SW, the `actionStatus` of `O:R2-k` for its own swap node, and runs rows 1 to 5, 14, 15 and 10 to 12 in that order. It never reaches rows 6 to 9 or 13. The first matching row wins. Each row reads one message only, so a lost QoS 0 message can delay a call state but cannot make it wrong. "Shown" is set and saved the first time `state.orderId` equals `O`.

| # | Condition | Call state | What happened | LED |
|---|---|---|---|---|
| 1 | `orderId != O`, not shown | QUEUED | No order sent, or not yet accepted | blink |
| 2 | `orderId != O`, shown | Aborted | AGV restarted and lost the order | off |
| 3 | `nodeStates` empty, `lastNodeSequenceId` is the order's last: 8, or 12 for a pair; BTU 6, or 8 for two | Closed | AGV reached home | off |
| 4 | `nodeStates` empty, `errors` has `DEPARTURE_CANCELLED` for `O` | QUEUED with a new orderId, same queue place | Warning at home was cancelled, AGV never moved | blink |
| 5 | `nodeStates` empty, any other case | Aborted | Trip ended early | off |
| 6 | ME is `FINISHED` | RETURNING | Third START passed, AGV moving | off |
| 7 | ME is `RUNNING` | AT_ATTACH | Stopped at `ME-n`, waiting for full trolley and START | off |
| 8 | MW is `FINISHED` | TURNING, or AWAY (row 13) for the closer machine of a pair | Second START passed, moving through the U-turn | off |
| 9 | MW is `RUNNING` | AT_RELEASE | Stopped at `MW-n`, waiting for trolley removal and START | off |
| 10 | ATT is `FINISHED` | TO_MACHINE | First START passed, AGV left pickup | solid |
| 11 | ATT is `RUNNING` | AT_PICKUP | Stopped at `ATT`, waiting for trolley and START | solid |
| 12 | any other case | TO_PICKUP | Accepted, warning horn or driving to `ATT` | blink |
| 13 | (in row 8) the closer machine of a pair, MW is `FINISHED` | AWAY | Released here, AGV serving the other machine, back later for the full trolley | off |
| 14 | BTU: SW is `FINISHED` | RETURNING | Swap START passed here, AGV moving on | off |
| 15 | BTU: SW is `RUNNING` | AT_SWAP | Stopped at `R2-k`, waiting for the swap and START | off |

**A pair, call by call.** `a` is the closer machine, `b` the farther one.

| AGV reports | Call for `a` | Call for `b` |
|---|---|---|
| ATT `WAITING`, then `RUNNING` | TO_PICKUP, AT_PICKUP | TO_PICKUP, AT_PICKUP |
| ATT `FINISHED` | TO_MACHINE | TO_MACHINE |
| `O:MW-a` `RUNNING` | AT_RELEASE | TO_MACHINE |
| `O:MW-a` `FINISHED` | AWAY | TO_MACHINE |
| `O:MW-b` `RUNNING`, then `FINISHED` | AWAY | AT_RELEASE, then TURNING |
| `O:ME-b` `RUNNING`, then `FINISHED` | AWAY | AT_ATTACH, then RETURNING |
| `O:ME-a` `RUNNING`, then `FINISHED` | AT_ATTACH, then RETURNING | RETURNING |
| `nodeStates` empty, `lastNodeSequenceId == 12` | Closed | Closed |
| `nodeStates` empty, any other sequence, 8 included | Aborted, both | Aborted, both |
| `nodeStates` empty, `DEPARTURE_CANCELLED` for `O` | QUEUED, both, and the next send has a new orderId | |

The two calls of a pair end together: one aborted trip is one abort for both.

**Two BTUs, call by call.** `j` is the closer BTU, `k` the farther one.

| AGV reports | Call for `j` | Call for `k` |
|---|---|---|
| ATT `WAITING`, then `RUNNING` | TO_PICKUP, AT_PICKUP | TO_PICKUP, AT_PICKUP |
| ATT `FINISHED` | TO_MACHINE | TO_MACHINE |
| `O:R2-j` `RUNNING`, then `FINISHED` | AT_SWAP, then RETURNING | TO_MACHINE |
| `O:R2-k` `RUNNING`, then `FINISHED` | RETURNING | AT_SWAP, then RETURNING |
| `nodeStates` empty, `lastNodeSequenceId == 8` | Closed | Closed |
| `nodeStates` empty, any other sequence | Aborted, both | Aborted, both |
| `nodeStates` empty, `DEPARTURE_CANCELLED` for `O` | QUEUED, both, and the next send has a new orderId | |

**Two BTUs at one stop (v1.4).** Both calls read the same `O:R2-k` and move together: TO_PICKUP, AT_PICKUP,
TO_MACHINE, AT_SWAP, RETURNING, and Closed at `lastNodeSequenceId == 6`. Any other end aborts both.

The LED going off at arrival at the machine (row 9) is an assumption. See section 11.

**Refused START.** The action stays `RUNNING`, so the call state does not change. `errors` gains `START_REFUSED`, published at once and cleared by the next START press. The station shows the reason. A START that passes but whose warning is then cancelled reports the same way, with reason `WARNING_CANCELLED`.

**Holds while moving.** A field stop or other hold does not change the call state. The station shows the `AGV_HOLD` error and `fieldViolation` beside it.

**No fresh state.** The call state freezes and the screen shows "AGV link lost". When state returns, the table catches up, even as far as Closed.

**Aborted.** The call closes as aborted and leaves the open list. The station does not retry, and the machine's button is live again. The AGV may be anywhere, may be holding a trolley, and is recovered by hand. It is not free until its own checks pass at home.

**Cancelling.** For a call the station has marked cancelling (section 9), including one saved that way across a restart, the station first looks in `instantActionStates` on each fresh `state`. If `cancel-O` has a final status, that result applies as in section 9 and the table is not run. The "Cancelled" example in 6.2 therefore deletes the call. Without the cancelling mark, the same message is row 5.

**Station restart.** The table reads the same after a restart. `DEPARTURE_CANCELLED` stays until the next accepted order, so a saved call with `O` that finds it is row 4, not row 5: requeued with a new orderId, same queue place.

**Examples.** The examples in 6.2 are for one machine. A pair reports the same fields, with five wait actions.

#### 6.2 State at each stage

Each message is the complete message. Values that vary in real use are the header fields and `driving`. `NOT_READY` also varies: `SETTLING` is present for 5 s after each event listed in section 8, and an example shows it only where its stage always starts one.

**QUEUED, AGV free:**

```json
{
  "headerId": 1042,
  "timestamp": "2026-11-05T01:15:31.010Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "",
  "orderUpdateId": 0,
  "lastNodeId": "",
  "lastNodeSequenceId": 0,
  "nodeStates": [],
  "edgeStates": [],
  "loads": [],
  "driving": false,
  "actionStates": [],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**QUEUED, AGV not free (rear lidar not fitted or data stale):**

```json
{
  "headerId": 1050,
  "timestamp": "2026-11-05T01:15:39.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "",
  "orderUpdateId": 0,
  "lastNodeId": "",
  "lastNodeSequenceId": 0,
  "nodeStates": [],
  "edgeStates": [],
  "driving": false,
  "actionStates": [],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [{"errorType": "NOT_READY", "errorLevel": "WARNING", "errorReferences": [{"referenceKey": "reason", "referenceValue": "TROLLEY_UNKNOWN"}, {"referenceKey": "reason", "referenceValue": "REAR_FIELD_UNKNOWN"}]}],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": true}
}
```

**QUEUED, order refused (a race: the station sent it just before seeing `NOT_READY`):**

```json
{
  "headerId": 1051,
  "timestamp": "2026-11-05T01:15:39.300Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "",
  "orderUpdateId": 0,
  "lastNodeId": "",
  "lastNodeSequenceId": 0,
  "nodeStates": [],
  "edgeStates": [],
  "driving": false,
  "actionStates": [],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [
    {"errorType": "NOT_READY", "errorLevel": "WARNING", "errorReferences": [{"referenceKey": "reason", "referenceValue": "TROLLEY_UNKNOWN"}, {"referenceKey": "reason", "referenceValue": "REAR_FIELD_UNKNOWN"}]},
    {"errorType": "DEPARTURE_REFUSED", "errorLevel": "WARNING", "errorReferences": [{"referenceKey": "orderId", "referenceValue": "MRU3-20261105T081530"}, {"referenceKey": "orderUpdateId", "referenceValue": "0"}, {"referenceKey": "reason", "referenceValue": "TROLLEY_UNKNOWN"}]}
  ],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": true}
}
```

**TO_PICKUP (warning horn, `driving` becomes true after 2 s):**

```json
{
  "headerId": 1043,
  "timestamp": "2026-11-05T01:15:31.300Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "HOME-N",
  "lastNodeSequenceId": 0,
  "nodeStates": [
    {"nodeId": "ATT", "sequenceId": 2, "released": true},
    {"nodeId": "MW-3", "sequenceId": 4, "released": true},
    {"nodeId": "ME-3", "sequenceId": 6, "released": true},
    {"nodeId": "HOME-N", "sequenceId": 8, "released": true}
  ],
  "edgeStates": [
    {"edgeId": "HOME-N:ATT", "sequenceId": 1, "released": true},
    {"edgeId": "ATT:MW-3", "sequenceId": 3, "released": true},
    {"edgeId": "MW-3:ME-3", "sequenceId": 5, "released": true},
    {"edgeId": "ME-3:HOME-N", "sequenceId": 7, "released": true}
  ],
  "loads": [],
  "driving": false,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "WAITING"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "WAITING"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "WAITING"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**AT_PICKUP:**

```json
{
  "headerId": 1101,
  "timestamp": "2026-11-05T01:16:40.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "ATT",
  "lastNodeSequenceId": 2,
  "nodeStates": [
    {"nodeId": "MW-3", "sequenceId": 4, "released": true},
    {"nodeId": "ME-3", "sequenceId": 6, "released": true},
    {"nodeId": "HOME-N", "sequenceId": 8, "released": true}
  ],
  "edgeStates": [
    {"edgeId": "ATT:MW-3", "sequenceId": 3, "released": true},
    {"edgeId": "MW-3:ME-3", "sequenceId": 5, "released": true},
    {"edgeId": "ME-3:HOME-N", "sequenceId": 7, "released": true}
  ],
  "loads": [],
  "driving": false,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "RUNNING"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "WAITING"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "WAITING"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**AT_PICKUP, START refused (no trolley detected):**

```json
{
  "headerId": 1130,
  "timestamp": "2026-11-05T01:17:05.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "ATT",
  "lastNodeSequenceId": 2,
  "nodeStates": [
    {"nodeId": "MW-3", "sequenceId": 4, "released": true},
    {"nodeId": "ME-3", "sequenceId": 6, "released": true},
    {"nodeId": "HOME-N", "sequenceId": 8, "released": true}
  ],
  "edgeStates": [
    {"edgeId": "ATT:MW-3", "sequenceId": 3, "released": true},
    {"edgeId": "MW-3:ME-3", "sequenceId": 5, "released": true},
    {"edgeId": "ME-3:HOME-N", "sequenceId": 7, "released": true}
  ],
  "loads": [],
  "driving": false,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "RUNNING"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "WAITING"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "WAITING"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [{"errorType": "START_REFUSED", "errorLevel": "WARNING", "errorReferences": [{"referenceKey": "nodeId", "referenceValue": "ATT"}, {"referenceKey": "actionId", "referenceValue": "MRU3-20261105T081530:ATT"}, {"referenceKey": "reason", "referenceValue": "NO_TROLLEY"}]}],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**TO_MACHINE:**

```json
{
  "headerId": 1190,
  "timestamp": "2026-11-05T01:18:12.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "ATT",
  "lastNodeSequenceId": 2,
  "nodeStates": [
    {"nodeId": "MW-3", "sequenceId": 4, "released": true},
    {"nodeId": "ME-3", "sequenceId": 6, "released": true},
    {"nodeId": "HOME-N", "sequenceId": 8, "released": true}
  ],
  "edgeStates": [
    {"edgeId": "ATT:MW-3", "sequenceId": 3, "released": true},
    {"edgeId": "MW-3:ME-3", "sequenceId": 5, "released": true},
    {"edgeId": "ME-3:HOME-N", "sequenceId": 7, "released": true}
  ],
  "loads": [{"loadType": "TROLLEY", "loadPosition": "rear"}],
  "driving": true,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "WAITING"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "WAITING"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**AT_RELEASE:**

```json
{
  "headerId": 1320,
  "timestamp": "2026-11-05T01:20:30.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "MW-3",
  "lastNodeSequenceId": 4,
  "nodeStates": [
    {"nodeId": "ME-3", "sequenceId": 6, "released": true},
    {"nodeId": "HOME-N", "sequenceId": 8, "released": true}
  ],
  "edgeStates": [
    {"edgeId": "MW-3:ME-3", "sequenceId": 5, "released": true},
    {"edgeId": "ME-3:HOME-N", "sequenceId": 7, "released": true}
  ],
  "loads": [{"loadType": "TROLLEY", "loadPosition": "rear"}],
  "driving": false,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "RUNNING"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "WAITING"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**TURNING:**

```json
{
  "headerId": 1402,
  "timestamp": "2026-11-05T01:21:50.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "MW-3",
  "lastNodeSequenceId": 4,
  "nodeStates": [
    {"nodeId": "ME-3", "sequenceId": 6, "released": true},
    {"nodeId": "HOME-N", "sequenceId": 8, "released": true}
  ],
  "edgeStates": [
    {"edgeId": "MW-3:ME-3", "sequenceId": 5, "released": true},
    {"edgeId": "ME-3:HOME-N", "sequenceId": 7, "released": true}
  ],
  "loads": [],
  "driving": true,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "WAITING"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**AT_ATTACH:**

```json
{
  "headerId": 1440,
  "timestamp": "2026-11-05T01:22:30.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "ME-3",
  "lastNodeSequenceId": 6,
  "nodeStates": [{"nodeId": "HOME-N", "sequenceId": 8, "released": true}],
  "edgeStates": [{"edgeId": "ME-3:HOME-N", "sequenceId": 7, "released": true}],
  "loads": [],
  "driving": false,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "RUNNING"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**RETURNING:**

```json
{
  "headerId": 1510,
  "timestamp": "2026-11-05T01:23:40.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "ME-3",
  "lastNodeSequenceId": 6,
  "nodeStates": [{"nodeId": "HOME-N", "sequenceId": 8, "released": true}],
  "edgeStates": [{"edgeId": "ME-3:HOME-N", "sequenceId": 7, "released": true}],
  "loads": [{"loadType": "TROLLEY", "loadPosition": "rear"}],
  "driving": true,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "FINISHED"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**Closed (full trolley still hitched, so the AGV is not free yet):**

```json
{
  "headerId": 1690,
  "timestamp": "2026-11-05T01:26:40.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "HOME-N",
  "lastNodeSequenceId": 8,
  "nodeStates": [],
  "edgeStates": [],
  "loads": [{"loadType": "TROLLEY", "loadPosition": "rear"}],
  "driving": false,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "FINISHED"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [{"errorType": "NOT_READY", "errorLevel": "WARNING", "errorReferences": [{"referenceKey": "reason", "referenceValue": "TROLLEY_PRESENT"}, {"referenceKey": "reason", "referenceValue": "SETTLING"}]}],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**Aborted (selector left AUTO on the way to the machine):**

```json
{
  "headerId": 1250,
  "timestamp": "2026-11-05T01:19:15.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "ATT",
  "lastNodeSequenceId": 2,
  "nodeStates": [],
  "edgeStates": [],
  "loads": [{"loadType": "TROLLEY", "loadPosition": "rear"}],
  "driving": false,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "FINISHED"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "FAILED"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "FAILED"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "MANUAL",
  "errors": [
    {"errorType": "TRIP_ABORTED", "errorLevel": "CRITICAL", "errorReferences": [{"referenceKey": "orderId", "referenceValue": "MRU3-20261105T081530"}], "errorDescription": "Selector left AUTO during a trip"},
    {"errorType": "NOT_READY", "errorLevel": "WARNING", "errorReferences": [{"referenceKey": "reason", "referenceValue": "NOT_AUTO"}, {"referenceKey": "reason", "referenceValue": "NOT_AT_HOME"}, {"referenceKey": "reason", "referenceValue": "TROLLEY_PRESENT"}]}
  ],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

**Requeued (departure cancelled during the warning):**

```json
{
  "headerId": 1046,
  "timestamp": "2026-11-05T01:15:33.000Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "HOME-N",
  "lastNodeSequenceId": 0,
  "nodeStates": [],
  "edgeStates": [],
  "loads": [],
  "driving": false,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "FAILED"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "FAILED"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "FAILED"}
  ],
  "instantActionStates": [],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [
    {"errorType": "DEPARTURE_CANCELLED", "errorLevel": "WARNING", "errorReferences": [{"referenceKey": "orderId", "referenceValue": "MRU3-20261105T081530"}, {"referenceKey": "reason", "referenceValue": "PREREQUISITE"}], "errorDescription": "Front field not clear during the warning"},
    {"errorType": "NOT_READY", "errorLevel": "WARNING", "errorReferences": [{"referenceKey": "reason", "referenceValue": "PREREQUISITE"}, {"referenceKey": "reason", "referenceValue": "SETTLING"}, {"referenceKey": "reason", "referenceValue": "HOLDOFF"}]}
  ],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": true}
}
```

**Cancelled (cancelOrder accepted during the warning; the call is already gone from the station's list):**

```json
{
  "headerId": 1047,
  "timestamp": "2026-11-05T01:15:33.200Z",
  "version": "3.0.0",
  "manufacturer": "gvi",
  "serialNumber": "agv1",
  "orderId": "MRU3-20261105T081530",
  "orderUpdateId": 0,
  "lastNodeId": "HOME-N",
  "lastNodeSequenceId": 0,
  "nodeStates": [],
  "edgeStates": [],
  "loads": [],
  "driving": false,
  "actionStates": [
    {"actionId": "MRU3-20261105T081530:ATT", "actionType": "waitForTrigger", "actionStatus": "FAILED"},
    {"actionId": "MRU3-20261105T081530:MW", "actionType": "waitForTrigger", "actionStatus": "FAILED"},
    {"actionId": "MRU3-20261105T081530:ME", "actionType": "waitForTrigger", "actionStatus": "FAILED"}
  ],
  "instantActionStates": [{"actionId": "cancel-MRU3-20261105T081530", "actionType": "cancelOrder", "actionStatus": "FINISHED"}],
  "powerSupply": {"stateOfCharge": 0, "charging": false},
  "operatingMode": "AUTOMATIC",
  "errors": [{"errorType": "NOT_READY", "errorLevel": "WARNING", "errorReferences": [{"referenceKey": "reason", "referenceValue": "SETTLING"}]}],
  "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": false}
}
```

#### 6.3 Errors

Each error's references use exactly these keys. `errorDescription` is free text for the screen and is never used in logic.

| errorType | Level | Active | References |
|---|---|---|---|
| `NOT_READY` | WARNING | While no order is active and the AGV could not accept one | one `reason` per cause (section 8) |
| `VALIDATION_FAILURE`, `INVALID_ORDER_ACTION`, `SAME_ORDER_UPDATE_ID`, `STALE_ORDER`, `OTHER_ORDER_ACTIVE`, `MOBILE_ROBOT_NOT_AVAILABLE`, `START_NODE_OUT_OF_RANGE`, `NO_ROUTE_TO_TARGET`, `DEPARTURE_REFUSED` | WARNING | Until the next accepted order. A new refusal replaces the old one, so at most one is present | `orderId`, `orderUpdateId`, `reason` |
| `DEPARTURE_CANCELLED` | WARNING | Until the next accepted order | `orderId`, `reason` |
| `START_REFUSED` | WARNING | Until the next START press | `nodeId`, `actionId`, `reason`: `NO_TROLLEY`, `TROLLEY_STILL_ON`, `TROLLEY_UNKNOWN`, `PREREQUISITE`, `WARNING_CANCELLED` |
| `AGV_HOLD` | WARNING | While a hold is active, except the normal stop at an order node | `holdCause`, `code` |
| `AGV_FAULT` | CRITICAL | While the job is in FAULT | `code` |
| `TRIP_ABORTED` | CRITICAL | Until the next accepted order | `orderId` |
| `CANCEL_REFUSED`, `NO_ORDER_TO_CANCEL` | WARNING | Until the next accepted order | `actionId`, `orderId` |
| `INVALID_INSTANT_ACTION` | WARNING | Until the next accepted order | `actionId` |

### 7. Trolley state in loads

| Rear lidar reports | `loads` |
|---|---|
| No trolley | `"loads": []` |
| Trolley | `"loads": [{"loadType": "TROLLEY", "loadPosition": "rear"}]` |
| Unknown, stale, or lidar not fitted | The `loads` key is left out |

These are three different values, as the spec requires. `loadType` is always `TROLLEY`, and never A to G. `loadId` is never sent. `loads` does not say whether a trolley is empty or full.

**Interlocks, all on the AGV, active only with the calling switch on.**

| Moment | Needs | Refused with |
|---|---|---|
| Departure from home | No trolley, and rear safety field clear | `TROLLEY_PRESENT`, `TROLLEY_UNKNOWN`, `REAR_FIELD_NOT_CLEAR`, `REAR_FIELD_UNKNOWN` |
| START at `ATT` and `ME-n` | Trolley present | `NO_TROLLEY`, `TROLLEY_UNKNOWN` |
| START at `MW-n`, the last release of the order | No trolley | `TROLLEY_STILL_ON`, `TROLLEY_UNKNOWN` |
| START at `MW-a`, the first release of a pair | Trolley present, because `b`'s trolley stays on | `NO_TROLLEY`, `TROLLEY_UNKNOWN` |
| START at `R2-k`, a BTU swap stop | Nothing: no trolley check (AGV plan O10) | never refused for the trolley |

`loads` is the same for a pair: one `TROLLEY` entry, present or absent, or the key left out. It never counts trolleys.

Trolley detection is not personnel protection. The rear safety field does that job. Until the rear lidar is fitted, `loads` is always left out.

**`station.no_trolley_run`** (AGV profile, owner's decision of 2026-11-06, on today for runs with no rear scanner): an unknown trolley and an unknown rear field no longer block departure from home or a U-turn, and no START at a stop checks the trolley at all, whatever the sensor reports. A sensor that reports a trolley or a violated rear field still refuses departure from home, and a reported trolley still holds the AGV before a U-turn. With it off, every check above stands, and with the lidar not fitted every order is refused.

### 8. Order acceptance

The AGV is the only authority on motion. It runs these checks once per received order, in this order. The first failure ends processing.

| # | Check | On failure |
|---|---|---|
| 0 | MQTT retain flag not set | Discard, no report |
| 1 | Valid JSON, required fields present, `manufacturer` and `serialNumber` are this AGV's, `version` starts with `3.` | `VALIDATION_FAILURE` |
| 2 | `orderId` differs from `state.orderId` | Same id, same `nodes` and `edges`: ignore with no error. Same id, different `nodes` or `edges`: ignore and report `SAME_ORDER_UPDATE_ID`. Neither can restart anything. |
| 3 | Exactly one of the shapes of section 2, told apart by node ids: one MRU, an MRU pair of two different machines with the closer one first, one BTU stop, or two BTU stops with the closer one first, each wait naming its machines as in section 2. Every machine in the mission's machines of that group | Shape: `VALIDATION_FAILURE`. Action type or parameters: `INVALID_ORDER_ACTION` |
| 4 | `seenStateHeaderId` matches a `state` this AGV sent in the last 5 s of its own monotonic clock | `STALE_ORDER` |
| 5 | No active order, no local trip, no local queued call | `OTHER_ORDER_ACTIVE` |
| 6 | `operatingMode` is `AUTOMATIC` | `MOBILE_ROBOT_NOT_AVAILABLE` |
| 7 | At home, by the AGV's existing at-home check | `START_NODE_OUT_OF_RANGE` |
| 8 | Route compiles (all stops taught) | `NO_ROUTE_TO_TARGET` |
| 9 | Every other `NOT_READY` reason is clear | `DEPARTURE_REFUSED` with the first `reason` |
| 10 | Enter the same path as a physical START at home: prerequisites, 2 s horn, torque check | Prerequisite failure: `DEPARTURE_REFUSED`, `reason` `PREREQUISITE` |

**Refused** means nothing is stored and nothing is retried by the AGV. There is no separate reject message: the refusal appears in `errors`, in a `state` published at once.

**Accepted** means the AGV entered the warning. Acceptance and the warning start together, so an accepted order never sits at home waiting. `state.orderId` shows it at once.

**Cancelled warning.** If the warning stops because a field, the trolley, the torque wait or any prerequisite fails, the order ends with no motion: all actions `FAILED`, arrays empty, `DEPARTURE_CANCELLED` raised, `SETTLING` restarted, and `HOLDOFF` set for 15 s so the horn cannot repeat quickly. A cancel because torque did not arrive also latches `TORQUE_TIMEOUT` until a physical Reset edge, so an E-stop that stays pressed gives one horn cycle only.

**After departure** the AGV finishes the order with its existing scanner stops and holds. Only the three STARTs release it from a wait.

**Where each precondition is checked.** The station never judges a motion precondition. It reads `NOT_READY` and holds back.

| Precondition | Station | AGV | `NOT_READY` reason |
|---|---|---|---|
| Calling switch on | Sees no fresh state, so AGV not free | Switch off: the MQTT client does not start at all, and behaviour is the P0 baseline (AGV plan 4.2) | none |
| Selector AUTO on a valid panel | Reads `operatingMode` | Check 6, rechecked through the warning. A stale panel gives `NOT_AUTO` | `NOT_AUTO` |
| At home. Any wheel movement under MANUAL or jog after At home or after a trip's arrival clears this until a person presses At home again. Heading is not measured | Reads `NOT_READY` | Check 7, rechecked through the warning | `NOT_AT_HOME` |
| Scan match confirmed since At home | Reads `NOT_READY` | Check 9 | `LOCALIZATION_NOT_READY` |
| Tape seen by the line sensor | Reads `NOT_READY` | Check 9 | `TAPE_NOT_SEEN` |
| No fault | Reads `NOT_READY` | Check 9 | `FAULT` |
| Physical Reset edge since a torque-wait cancel | Reads `NOT_READY` | Check 9 | `TORQUE_TIMEOUT` |
| No trolley | Reads `NOT_READY` | Check 9, rechecked through the warning | `TROLLEY_PRESENT`, `TROLLEY_UNKNOWN` |
| Rear safety field clear | Reads `NOT_READY` | Check 9, rechecked through the warning | `REAR_FIELD_NOT_CLEAR`, `REAR_FIELD_UNKNOWN` |
| Front field, drives, lease, track | Reads `NOT_READY` | Checks 9 and 10, as for a physical START | `PREREQUISITE` |
| Trip engine live on this profile | Reads `NOT_READY` | Check 9 | `SITE_NOT_LIVE` |
| No local trip or call | Reads `NOT_READY` | Check 5 | `LOCAL_TRIP` |
| 5 s since the selector entered AUTO, a Reset, a web Clear, a local call being cancelled, a mission being selected, the trolley going absent, the rear field clearing, the front field clearing, arrival at home, or a warning ending by a cancel or `cancelOrder` | Reads `NOT_READY` | Check 9 | `SETTLING` |
| 15 s since a cancelled warning | Reads `NOT_READY` | Check 9 | `HOLDOFF` |
| One open call per machine, first come first served, cancel rules | Station only | Not known | none |

**AGV free, on the station.** All of these must hold:

1. The retained `connection` shows `ONLINE`.
2. A `state` arrived in the last 3 s by the station's monotonic clock.
3. `operatingMode` is `AUTOMATIC`.
4. `nodeStates` and `edgeStates` are empty.
5. `errors` has no `NOT_READY`.
6. No call on this AGV is past QUEUED.

**Sending and resending.** When the head call is QUEUED and the AGV is free, the station sends the order at once, then every 2 s. Each send has `headerId` +1, a new `timestamp` and the newest `seenStateHeaderId`. Sending stops as soon as `state.orderId` equals the orderId, the AGV stops being free, or the call is cancelled. It resumes with the same orderId and the newest `seenStateHeaderId` when the AGV is free again, after a link loss too. The AGV takes that resend if no earlier copy reached it, ignores it if it holds that orderId already (check 2), and can take an id it refused before, because nothing is stored on refusal. After `DEPARTURE_CANCELLED` the AGV treats the id as held, so the station always uses a new orderId then. A pair's two calls share one order and one orderId. It also stops, until a person acts on the station screen, after a refusal other than `DEPARTURE_REFUSED` and `STALE_ORDER`, or at the requeue limit in section 11.

**Stale orders.** Check 4 stops an old order that was held in a TCP buffer during a Wi-Fi drop: only an order written after the station saw a recent `state` passes. Neither side compares clocks. State goes out at least once per second, so a live link always passes.

**An order cannot wait anywhere.** QoS 0, retain off, clean sessions, `persistence false`, no client offline queue, retain-flag discard, nothing stored on refusal, and check 4 all apply. If the station stops sending, no order can start the AGV more than 5 s later.

### 9. Failures and cancel

| Event | AGV | Station | Later motion from it |
|---|---|---|---|
| Wi-Fi loss, order active | Finishes the released order. START, stops and scanners are all local. | After 3 s: link lost, call state frozen, no sends. Broker delivers the last will about 15 s after silence. | None |
| Wi-Fi loss, no order | Stays put | Queue waits. Presses are still taken and queued. An order sent but not yet shown is not resent until a fresh `state`, then resent with the same orderId (section 8) | None |
| Wi-Fi returns | Reconnects, `ONLINE`, `state`. Buffered old orders fail check 4. | Table catches up | None |
| AGV reboot or line layer restart | Order lost, `STARTUP`, then `orderId ""`. Not at home until someone presses At home. | Shown call goes to Aborted (row 2). Queued calls wait. | Only a new fresh order, after all checks |
| Station restart | Notices nothing | Reloads its saved call list (orderId, machine, type, shown, press order), waits for a fresh `state`, runs the table. An active order it does not know is adopted with the machine from the orderId (two calls for a pair) and type shown as unknown. Nothing is ever sent for an adopted call. | None: sends had stopped |
| Broker restart or broker down | Same as Wi-Fi loss. Reconnects and republishes `ONLINE`. | Same as Wi-Fi loss | None |

**Cancel.** Calls are cancelled from the screen only while QUEUED. If no order was ever sent, the call is deleted. If one was sent:

1. The station stops sending and marks the call cancelling. Presses from that machine stay ignored.
2. It watches `state` for 6 s (the 5 s window plus 1 s).
3. If `state.orderId` never equals the orderId, the call is deleted.
4. If it does, with `nodeStates` not empty, the station sends `cancelOrder` every 2 s with the same `actionId` until `instantActionStates` shows the result. The AGV acts once per `actionId`.

| AGV situation | Result | Station |
|---|---|---|
| In the warning, not yet moving | Stops the warning. `cancelOrder` `FINISHED`, wait actions `FAILED`, arrays empty, no `DEPARTURE_CANCELLED` and no `HOLDOFF`. `SETTLING` restarts, so `NOT_READY` shows it for 5 s | Deletes the call |
| Already moving | `cancelOrder` `FAILED`, `CANCEL_REFUSED`. The order continues. | Restores the call at its real state, screen says "too late to cancel" |
| No active order or a different orderId | `cancelOrder` `FAILED`, `NO_ORDER_TO_CANCEL` | Deletes the call |

Cancelling one call of a pair cancels the order. The other call waits again with its press time.

No other case sends `cancelOrder`, a link coming back included. It is not a stop command: stopping is physical.

**Two AGVs later.** Each AGV has its own topics, client, `headerId` counters and free check. Traffic control is not built, and nothing in this contract assumes there is only one AGV. Today the station sends to `agv1` only.

### 10. Not implemented

| Received or expected | AGV behaviour |
|---|---|
| Any order not exactly a shape in section 2: other nodes, more than two machines, a pair with the farther machine first, the same machine twice, machines from two groups, a `machines` parameter naming a machine not at that stop or out of order, or naming only the own machine, takes in call order, `released: false`, `orderUpdateId` above 0, `nodePosition`, `trajectory`, edge actions, zones | Refused, `VALIDATION_FAILURE`. No motion. |
| Any order action other than `waitForTrigger` with `["LOCAL"]`, including `FLEET_CONTROL` | Refused, `INVALID_ORDER_ACTION`. No motion. |
| `startPause`, `stopPause`, `trigger`, `factsheetRequest`, `stateRequest`, `initPosition` and every other instant action | No effect. Reported in `instantActionStates` as `FAILED`, with `INVALID_INSTANT_ACTION`. |
| `factsheet`, `visualization`, `zoneSet`, `responses` topics | Not published, not subscribed |

**One queue (owner, 2026-11-13).** With the calling switch on, the AGV's own screen (Run → Calls) takes no new
calls, MRU or BTU: every call comes from the station's buttons. A call already waiting there when this is deployed is
never removed. It stays until the AGV serves it or a person cancels it, and while it waits, station orders are refused
with `OTHER_ORDER_ACTIVE` and reason `LOCAL_TRIP`. With the station PC or the broker down, no trip can start until the
calling switch is turned off on the AGV (owner: "the station is the lifeline").

**Why this is not compliant, and other deviations:**

- `factsheet`, `startPause` and `stopPause` are mandatory in the spec and absent here.
- `cancelOrder` is refused once the AGV moves. The spec says to stop as soon as possible.
- Any trip abort clears the order, including a fault in AUTOMATIC. The spec clears an order on a mode change or cancel, not on an error.
- `NOT_READY` and the other custom error types use the spec's extensible `errorType`, and `NOT_READY` is a WARNING even though it blocks new orders.
- `seenStateHeaderId` is a custom field in `order`.
- `stateOfCharge` is a placeholder.
- `instantActionStates` are cleared on an accepted order and there is no `clearInstantActions`.
- `order` content comparison ignores the header and `seenStateHeaderId`.
- `waitForTrigger` becomes `FINISHED` when the warning ends and the AGV starts to move, not at the press. The spec says `FINISHED` means the trigger has been triggered.
- The spec makes fleet control responsible for the wait timeout and for cancelling a wait. This station has no wait timeout, and `cancelOrder` is refused once the AGV has moved.
- The spec says `connection` is not for checking mobile robot health. Check 1 of AGV free on the station gates on it.
- `INVALID_INSTANT_ACTION` and `MOBILE_ROBOT_NOT_AVAILABLE` clear on the next accepted order. The spec clears them when a new instant action is accepted and when the operating mode allows new orders.

### 11. Flagged for the owner

Each item below is a value this contract picks so that work can go on, or a decision that is not software's to make.

1. **LED off point.** Off from arrival at the machine onward is an assumption.
2. **Rear field while towing.** The trolley sits in the rear scanner's view. How that field behaves when towing is a safety hardware decision. The rear scanner also has no safe inputs reserved on the FX3 today. This contract only reports what the field says.
3. **No lidar, no automatic departure, unless `no_trolley_run`.** With it off, unknown trolley state refuses every order, so the MQTT flow cannot move the real AGV until the rear lidar is fitted. With it on (section 7, on today), orders run with no trolley detection. Hand trips with the calling switch off behave as the P0 baseline.
4. **Relay rating.** No rating for the DO relays was found, and the LED load wiring is not documented. Slow blink is the station's job. The blink rate must be checked against the rating before the named first-write approval.
5. **Added by this contract, for your risk assessment:** the 5 s `SETTLING` wait and the 15 s `HOLDOFF`. Your decisions did not name them. They stop a waiting call from leaving the moment someone returns the selector to AUTO, presses Reset, unhitches a trolley, clears a block from the web, or walks out of a field, or the moment the AGV arrives home. The 2 s horn and scanners still apply.
6. **Aborted calls** close with no retry, and the machine must press again.
7. **Late cancel.** A cancel that loses the race to departure is refused and the trip continues.
8. **Broker passwords and ACL** go beyond your decisions, because an order now moves the vehicle by itself. Plain MQTT is not encrypted, so Wi-Fi security still matters.
9. **`manufacturer` = `gvi`** is a label chosen from the repo names. Change it before first use if you want another one, because it is part of every topic.
10. **Reset after an E-stop on a station trip.** By current code, the Reset needed after an E-stop aborts the trip, so the call ends Aborted and is recovered by hand. Item O13 of the AGV plan keeps this as the default and asks you to confirm it.
11. **Requeue limit.** After 3 consecutive row 4 requeues of one call, the station stops sending that call and raises a banner that needs an acknowledge. The number 3 is yours to change.
12. **Two trolleys, one sensor.** The rear lidar cannot count trolleys. At the first release of a pair it wants a trolley present, because one stays on, so the AGV cannot tell whether the release there really happened. The operator's START is the only proof.
13. **Pair wait.** The station waits up to `pair_wait_s` (6 minutes, owner, 2026-11-11) from the first MRU press for a second one. It is 0, one machine per trip, until the AGV's pair build and a site test with no trolleys are done.
14. **BTU lap wait.** The station waits up to `btu_pair_wait_s` (4 minutes, owner, 2026-11-12) from the first BTU press for a second one. When MRU and BTU calls wait at once, the group able to leave goes first, and among those the one with the oldest call (owner, 2026-11-13). This is the station's business, listed here so that both sides know it.
15. **No trolley check at a BTU swap stop** (AGV plan O10, accepted for now). The operator's START is the only proof that the swap happened.
16. **Speed on row 2.** HIGH over all eight swap stops with trolleys on (owner, 2026-11-13).
17. **One START at a shared stop** (owner, 2026-11-13, N2). At a face-to-face stop the operator swaps both trolleys,
    then presses START once. A face-to-face pair counts as two BTUs, so it fills the lap (N1).
