# gvievo-sta

Software for the AGV Evoty station PC, which will act as the station and dispatch controller for two AGVs. Only one AGV will be used for the next few weeks.

This project is a read-only monitor for the station's digital IO, plus a machine-call system behind a config switch that defaults off. The call system has only been run against simulated modules and a fake AGV, and the AGV side is not built.

## Network

Everything is on `192.168.2.0/24`. See [network-diagram.html](network-diagram.html) for the drawing.

| Device | IP | Connection | Notes |
|---|---|---|---|
| Station PC | `192.168.2.5` | Switch | Windows 11 |
| DIO 1 | `192.168.2.10` | Switch, daisy chained | CK-TP5163 |
| DIO 2 | `192.168.2.11` | Switch, daisy chained | CK-TP5163 |
| DIO 3 | `192.168.2.51` | Planned | 32 DI, model not recorded yet. BTU17 to BTU20 buttons |
| DIO 4 | `192.168.2.52` | Planned | 32 DI, model not recorded yet. BTU21 to BTU24 buttons |
| DIO 5 | `192.168.2.53` | Planned | 16 DI 12 DO. BTU17 to BTU24 LEDs, DI unused |
| Access point | `192.168.2.254` | Switch | SSID `agv_field` |
| AGV 1 | `192.168.2.20` | Wi-Fi through `agv_field` | Ubuntu 22 industrial PC |
| AGV 2 | `192.168.2.30` | Planned | |

- The switch has 8 ports, and 3 are in use.
- The station PC gets internet over Wi-Fi from a mobile hotspot. That connection is not shared with the LAN, so the AGV has no internet through this PC.
- AGV 1 runs [gvievo-01](https://github.com/jmilliaan/gvievo-01), branch `gvievo-main`. It can be reached over SSH and has Claude Code installed.
- The PC and AGV will communicate over MQTT. The broker is Mosquitto on the station PC, service `mosquitto`, bound to `192.168.2.5`, TCP 1883. The protocol is a subset of VDA5050 3.0.0, not compliant. The station's side is written, and the AGV's side is not built.

## Run the DIO monitor

Python 3.11. The monitor uses only the standard library. Calling with MQTT also needs [requirements-station.txt](requirements-station.txt). The PC needs an address on `192.168.2.x`.

```
python3.11 app.py
```

Then open http://127.0.0.1:8080. On Windows, `python` may be a Microsoft Store stub, so use `python3.11`.

The page shows every channel of every module:

- **DI:** green when on
- **DO:** amber when on
- **Module offline:** dashed lamps and a red `OFFLINE`, so a lost module never looks like its signals are off
- **Top right:** modules online, such as `2/2`, or `NO SERVER` if `app.py` has stopped

With `calling.leds.write_enabled` off, as shipped, the monitor only reads (Modbus FC01 and FC02). `station/dio_write.py` can switch the mapped LED outputs, and only they, once that flag is on and an approval file covers them. A module the approval doesn't cover is left alone, and the log says so. Read [section 2 of PROTOCOL.md](PROTOCOL.md#2-safety-rules) first.

## Configuration

[config.json](config.json) holds the web address, poll timing and one entry per module. To add a module, add an entry with its IP and channel names. Channel keys are hex, as on the IO sheet. Each module gets its own polling thread, so one offline module doesn't delay the others. A module has 16 DI and 12 DO unless its entry sets `di_count` and `do_count`. A module with `do_count` 0 is never asked for outputs.

To open the page from another device, set `host` to `0.0.0.0` and allow the port through Windows Firewall. The page has no login. With calling on, anyone who can reach the page can cancel a queued call or acknowledge a banner, and `app.py` prints a warning at start-up. No route can create a call or move the vehicle.

The `calling` block is all off as shipped:

| Flag | When false |
|---|---|
| `calling.enabled` | The `station` package is not imported, and the page looks as it always has |
| `calling.mqtt.enabled` | No MQTT library loaded and no connection. The screen says "MQTT off" |
| `calling.dispatch.send_orders` | Master switch for MRU and BTU alike. The station listens and maps, and publishes nothing. The screen says "Orders off" |
| `calling.dispatch.mru.calls` | An MRU1-4 press is shown and logged and makes no call. On (the normal setting): it makes a call |
| `calling.dispatch.mru.pair_wait_s` (a number, not on/off) | 0: one MRU machine per trip. Above 0: the first two MRU callers share one trip, and a lone call waits this many seconds from its press, then goes alone. **Send now** on its queue row ends the wait. Needs the AGV's pair support (`MRU-PAIR-PLAN.md`) |
| `calling.dispatch.btu.calls` | A BTU17-24 press is shown and logged and makes no call. On: it makes a call, served by a BTU lap (contract v1.3, `BTU-LAP-PLAN.md`). Needs the AGV's BTU support |
| `calling.dispatch.btu.pair_wait_s` (a number) | 240: the first two BTU callers share one lap, closer first (BTU24 end first), and a lone BTU call waits this many seconds from its press, then goes alone. 0: one BTU per lap. When MRU and BTU calls wait at once, the group able to leave goes first |
| `calling.leds.write_enabled` | No write code loaded. The screen says what each LED would do |

## Machine calls

A button press queues one call per machine, first come, first served. The trolley type is shown on the screen and never sent to the AGV. The call ends when the AGV is home.

**On the screen:** a call waiting in the queue can be cancelled. A red banner needs a person: read it, act, then press Acknowledge.

**If a trip aborts:** the AGV may be anywhere and may be holding a trolley. Recover it by hand. The machine must press again, because nothing is retried. Acknowledging only clears the banner.

**If sending stops on a call:** the banner gives the AGV's reason, and later calls wait behind it. Either cancel the call, or fix the cause and acknowledge, which tries again with a new order.

To try it with no hardware, run the module simulator with `python3.11 tests/sim_modules.py`, then `python3.11 app.py tests/config_sim.json`. That config also expects a broker on `127.0.0.1:18830`, and the fake AGV in `tests/fake_agv.py` to play the vehicle. It is not the vehicle: a pass here says nothing about the real AGV.

Tests: `python3.11 -m pytest tests -q`. They use loopback only and never reach a real module or the AGV. They use Mosquitto when it is installed, and otherwise `tests/mini_broker.py`, in which case the ACL tests skip. The design and the interface contract are in [CODING-PLAN.md](CODING-PLAN.md).

## IO mapping

| Module | DI 0 to 5 | DI 8 to D | DO 0 | DO 6 |
|---|---|---|---|---|
| `192.168.2.10` | `MRU1.A`, `.B`, `.C`, `.E`, `.F`, `.G` | `MRU2.A`, `.B`, `.C`, `.E`, `.F`, `.G` | `MRU1.LED` | `MRU2.LED` |
| `192.168.2.11` | `MRU3.A`, `.B`, `.C`, `.E`, `.F`, `.G` | `MRU4.A`, `.B`, `.C`, `.E`, `.F`, `.G` | `MRU3.LED` | `MRU4.LED` |

Each block of six inputs is `.A`, `.B`, `.C`, `.E`, `.F`, `.G`, in that order.

| Module | DI 0 to 5 | DI 8 to D | DI 10 to 15 | DI 18 to 1D |
|---|---|---|---|---|
| `192.168.2.51` | `BTU17` | `BTU19` | `BTU18` | `BTU20` |
| `192.168.2.52` | `BTU21` | `BTU23` | `BTU22` | `BTU24` |

`192.168.2.53` drives the LEDs: DO 4 is `BTU17.LED`, up to DO 11 (hex `B`, the last output) for `BTU24.LED`. Nothing is on DO 0 to DO 3.

A BTU press makes a call only with `calling.dispatch.btu.calls` on (off in the committed config until the AGV's BTU
support is deployed and a site test with no trolleys passes). Otherwise it is shown and logged, and makes no call.

All other channels are unassigned. The IO sheet has no `.D` signal.

## Status

Done:

- The monitor reads both real modules and shows `2/2`.
- Offline handling, recovery and rejection of bad replies were tested against a simulator.
- Both modules were moved to `192.168.2.x` and confirmed after a power cycle.
- The station's call system is written and passes its tests against simulated modules, Mosquitto and a fake AGV. It has not run on real modules or the real AGV.
- Mosquitto is installed and passes broker checks B1 to B4, B11 and B12 from section 11.5 of the plan.
- The owner confirmed the buttons and LEDs on the real modules on 2026-11-06.

Still open:

- **Finish broker checks B5 to B10**: section 11.5 of the plan.
- **Build the AGV side**, in gvievo-01, on the AGV.
- **Get named approval before the station writes to the real LED outputs.** The owner decided on 2026-11-06 to skip the relay rating check. No rated life is known, so blinking wear on the relays is an accepted risk.
- **Add AGV 2** when it arrives.

## Safety

Read [section 2 of PROTOCOL.md](PROTOCOL.md#2-safety-rules) before sending anything to a DIO module. Outputs can be wired to real equipment and stay on after a program exits, so any write needs explicit human approval first. After a clean exit the station turns its LEDs off. After a killed process or a power cut, an output may stay as it was, and the next start corrects it.

## Files

| Path | Purpose |
|---|---|
| [app.py](app.py) | Web server and entry point |
| [engine.py](engine.py) | Modbus poller. Reads only, with optional hooks |
| [station/](station/) | The call system: presses, calls, mapping, orders, dispatch, MQTT link, LEDs, and `dio_write.py`, the only live code that can write |
| [tools/](tools/) | Hardware test tools: `test_sender.py`, `led_test.py`, and `first_write.py`, which switches each real LED once with a person watching. Not run by the station |
| [tests/](tests/) | Tests, module simulator, fake AGV and test broker |
| [broker/](broker/) | Example Mosquitto config and ACL, no passwords |
| [requirements-station.txt](requirements-station.txt) | The MQTT library, needed only with `calling.mqtt.enabled` |
| [index.html](index.html) | The monitor page |
| [config.json](config.json) | Modules and channel names |
| [network-diagram.html](network-diagram.html) | Network drawing, with PNG export |
| [PROTOCOL.md](PROTOCOL.md) | Full DIO module protocol reference |
| [_obsolete-code/do_on.py](_obsolete-code/do_on.py) | Old script that holds DO0 and DO6 on, on both modules. It switches real outputs, and is confirmed to light all four LEDs |
