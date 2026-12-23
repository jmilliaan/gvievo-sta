# gvievo-sta

Software for the AGV Evoty station PC, which will act as the station and dispatch controller for two AGVs. Only one AGV will be used for the next few weeks.

This project is a read-only monitor for the station's digital IO, plus a machine-call system behind a config switch that defaults off. The call system has only been run against simulated modules and a fake AGV, and the AGV side is not built.

## Network

Everything is on `192.168.2.0/24`. See [docs/network-diagram.html](docs/network-diagram.html) for the drawing.

| Device | IP | Connection | Notes |
|---|---|---|---|
| Station PC | `192.168.2.250` | Switch | Ubuntu 22.04 since the handover ([plan](docs/plans/UBUNTU-HANDOVER-PLAN.md)). Bridge `br0`: `enp3s0` to the switch, `enp2s0` to the old Windows PC |
| Old Windows PC | `192.168.2.5` | Through the station PC's `enp2s0` | The station PC until the handover. Kept for SSH and the vendor's module tool. Must not run the station or Mosquitto |
| DIO 1 | `192.168.2.10` | Switch, daisy chained | CK-TP5163 |
| DIO 2 | `192.168.2.11` | Switch, daisy chained | CK-TP5163 |
| DIO 3 | `192.168.2.51` | Planned | 32 DI, model not recorded yet. BTU17 to BTU20 buttons |
| DIO 4 | `192.168.2.52` | Planned | 32 DI, model not recorded yet. BTU21 to BTU24 buttons |
| DIO 5 | `192.168.2.53` | Planned | 16 DI 12 DO. BTU17 to BTU24 LEDs, DI unused |
| Access point | `192.168.2.254` | Switch | SSID `agv_field` |
| AGV 1 | `192.168.2.110` | Wi-Fi through `agv_field` | Ubuntu 22 industrial PC |
| AGV 2 | `192.168.2.120` | Planned | |

- The switch has 8 ports, and 3 are in use.
- The station PC gets internet over Wi-Fi from a mobile hotspot. That connection is not shared with the LAN, so the AGV has no internet through this PC.
- AGV 1 runs [gvievo-01](https://github.com/jmilliaan/gvievo-01), branch `gvievo-main`. It can be reached over SSH and has Claude Code installed.
- The PC and AGV will communicate over MQTT. The broker is Mosquitto on the station PC, service `mosquitto`, bound to `192.168.2.250`, TCP 1883. The protocol is a subset of VDA5050 3.0.0, not compliant. The station's side is written, and the AGV's side is not built.

## Run the DIO monitor

Ubuntu's own Python 3 (3.10 on 22.04), with no venv. The monitor uses only the standard library. Calling with MQTT also needs [requirements-station.txt](requirements-station.txt), installed for the station user with `python3 -m pip install --user -r requirements-station.txt`, never with `sudo`. The PC needs an address on `192.168.2.x`.

```
python3 app.py
```

To check the config and the saved state without starting anything, run `python3 app.py --check`. It only reads, so it is safe while the station runs, and it exits 1 on an error (`ERROR`). `WARN` lines do not stop a start. The launcher and the service run it before every start.

Then open http://127.0.0.1:8080. To start the whole station, use `scripts/start-station.sh` (see Files). On the old Windows PC the same code ran as `python3.11 app.py`, because `python` there may be a Microsoft Store stub.

The page shows every channel of every module:

- **DI:** green when on
- **DO:** amber when on
- **Module offline:** dashed lamps and a red `OFFLINE`, so a lost module never looks like its signals are off
- **Top right:** modules online, such as `2/2`, or `NO SERVER` if `app.py` has stopped

With `calling.leds.write_enabled` off, as shipped, the monitor only reads (Modbus FC01 and FC02). `station/dio_write.py` can switch the mapped LED outputs, and only they, once that flag is on and an approval file covers them. A module the approval doesn't cover is left alone, and the log says so. Read [section 2 of PROTOCOL.md](docs/PROTOCOL.md#2-safety-rules) first.

## Configuration

[config.json](config.json) holds the web address, poll timing and one entry per module. To add a module, add an entry with its IP and channel names. Channel keys are hex, as on the IO sheet. Each module gets its own polling thread, so one offline module doesn't delay the others. A module has 16 DI and 12 DO unless its entry sets `di_count` and `do_count`. A module with `do_count` 0 is never asked for outputs.

To open the page from another device, set `host` to `0.0.0.0` and allow the port through `ufw`. The page has no login. With calling on, anyone who can reach the page can cancel a queued call or acknowledge a banner, and `app.py` prints a warning at start-up. No route can create a call or move the vehicle.

The `calling` block is all off as shipped:

| Flag | When false |
|---|---|
| `calling.enabled` | The `station` package is not imported, and the page looks as it always has |
| `calling.mqtt.enabled` | No MQTT library loaded and no connection. The screen says "MQTT off" |
| `calling.dispatch.send_orders` | Master switch for MRU and BTU alike. The station listens and maps, and publishes nothing. The screen says "Orders off" |
| `calling.dispatch.mru.calls` | An MRU1-4 press is shown and logged and makes no call. On (the normal setting): it makes a call |
| `calling.dispatch.mru.pair_wait_s` (a number, not on/off) | 0: one MRU machine per trip. Above 0: the first two MRU callers share one trip, and a lone call waits this many seconds from its press, then goes alone. **Send now** on its queue row ends the wait. Needs the AGV's pair support (`docs/plans/MRU-PAIR-PLAN.md`) |
| `calling.dispatch.btu.calls` | A BTU17-24 press is shown and logged and makes no call. On: it makes a call, served by a BTU lap (contract v1.3, `docs/plans/BTU-LAP-PLAN.md`). Needs the AGV's BTU support |
| `calling.dispatch.btu.btu9_16_calls` | A BTU9-16 press is shown and logged and makes no call. On (with `btu.calls` on, and the BTU9-16 buttons and LEDs in `modules`): it makes a call too. BTU9-15 face BTU18-24 and share their stops, BTU16 has its own stop R2-0, and two facing machines are one stop with one START (contract v1.5, `docs/plans/BTU9-16-PLAN.md`). Needs the AGV's v1.5 support |
| `calling.dispatch.btu.pair_wait_s` (a number) | 240: the first two BTU callers share one lap, closer first (BTU24 end first), and a lone BTU call waits this many seconds from its press, then goes alone. 0: one BTU per lap. When MRU and BTU calls wait at once, the group able to leave goes first |
| `calling.dispatch.row3.calls`, `calling.dispatch.stu.calls` | AGV 2's groups (contract v1.6): ROW3 is BTU1-8 and STU1-6, STU is STU7-10. Off: a press is shown and logged and makes no call |
| `calling.dispatch.row3.pair_wait_s`, `calling.dispatch.stu.pair_wait_s` (numbers, left out: 0) | As for BTU and MRU: the first two callers of the group share one trip, closer first. A ROW3 pair stops at both R3 stops in travel order; an STU pair releases at both SW stops, U-turns after the far one, and takes at both SE stops on the way back (contract v1.6 section 2a, amended 2026-11-25) |
| `calling.leds.write_enabled` | No write code loaded. The screen says what each LED would do |

## Machine calls

A button press queues one call per machine, first come, first served. The trolley type is shown on the screen and never sent to the AGV. The call ends when the AGV is home.

**On the screen:** a call waiting in the queue can be cancelled. A red banner needs a person: read it, act, then press Acknowledge.

**Screen tabs:** **Operasi** is the operator's page: the current call with its trolley types, why an AGV is not going,
the queue, and a low voltage. The other tabs are Lalu lintas, Status, Mesin, IO and Riwayat.
- Banners, alerts and "Lalu lintas perlu tindakan" show on every tab.
- A tab with something wrong in it shows a badge.
- After 30 s without a touch the screen returns to Operasi.

See `docs/plans/WEB-PAGES-PLAN.md`.

**If a trip aborts:** the AGV may be anywhere and may be holding a trolley. Recover it by hand. The machine must press again, because nothing is retried. Acknowledging only clears the banner.

**If sending stops on a call:** the banner gives the AGV's reason, and later calls wait behind it. Either cancel the call, or fix the cause and acknowledge, which tries again with a new order.

**Two AGVs at HOME (contract v1.6, [docs/agv/agv-reply-contract-v1.6.md](docs/agv/agv-reply-contract-v1.6.md)):** the station keeps them apart. Z1: an AGV gets its next order only once the other has left ATT, plus 4 s. CLUSTER: the junctions west of HOME take one train at a time; an AGV asks before it enters and waits at the edge until the station grants it, and a train coming home keeps the cluster until its trolleys are off. The "Lalu lintas HOME" panel shows who holds the cluster and who waits. When the station cannot tell what happened (an AGV that restarted or lost contact mid-way), it holds, and the panel offers **Bebaskan Z1** or **Bebaskan cluster**. **Cabut izin** (take the cluster back) is there whenever an AGV holds it; an AGV that has been out of contact for more than 60 s loses it at once. Each asks you to check on the floor first. Until both AGVs run v1.6, only one of them is out at a time.

To try it with no hardware, run the module simulator with `python3 tools/tests/sim_modules.py`, then `python3 app.py tools/tests/fixtures/config_sim.json`. That config also expects a broker on `127.0.0.1:18830`, its credentials in `/etc/gvi-station/sim-mqtt.json`, and the fake AGV in `tools/tests/fake_agv.py` to play the vehicle. It is not the vehicle: a pass here says nothing about the real AGV.

Tests: `python3 -m pytest -q`, after `python3 -m pip install --user -r requirements-dev.txt`. They use loopback only and never reach a real module or the AGV. They use Mosquitto when it is installed, and otherwise `tools/tests/mini_broker.py`, in which case the ACL tests skip. On Linux the module simulator binds port 502, which needs `net.ipv4.ip_unprivileged_port_start=502` (handover plan, D7). The design and the interface contract are in [docs/CODING-PLAN.md](docs/CODING-PLAN.md).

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

BTU9-16 (walk-tested 2026-11-13 and 2026-11-14):

| Module | DI 0 to 5 | DI 8 to D | DI 10 to 15 | DI 18 to 1D |
|---|---|---|---|---|
| `192.168.2.41` | `BTU9` | `BTU10` | `BTU11` (G on DI 16) | `BTU12` |
| `192.168.2.42` | `BTU13` | `BTU14` | `BTU15` | `BTU16` |

`192.168.2.43` drives their LEDs: DO 0 `BTU9`, 1 `BTU10`, 2 `BTU13`, 3 `BTU14`, 6 `BTU11`, 7 `BTU12`, 8 `BTU15`,
9 `BTU16`. DO 4, 5, A and B are unused.

BTU1-8 (AGV-02's row; owner's sheet of 2026-11-14, not walked yet), wired the same way:

| Module | DI 0 to 5 | DI 8 to D | DI 10 to 15 | DI 18 to 1D |
|---|---|---|---|---|
| `192.168.2.31` | `BTU1` | `BTU2` | `BTU3` | `BTU4` |
| `192.168.2.32` | `BTU5` | `BTU6` | `BTU7` | `BTU8` |

`192.168.2.33` (its 16 DI unused) drives their LEDs: DO 0 `BTU1`, 1 `BTU2`, 2 `BTU5`, 3 `BTU6`, 6 `BTU3`, 7 `BTU4`,
8 `BTU7`, 9 `BTU8`. Contract v1.6 serves them as AGV 2's row 3 (one stop each, R3-1 to R3-14): a press makes a call
for agv2 only with `calling.dispatch.row3.calls` on, which is off in the committed config until AGV 2 and the station
have been tested together. Until then a press is shown and logged and makes no call. Tools: `tools/btu1_8_button_log.py` (station stopped), `tools/btu1_8_button_check.py` (station running),
`tools/btu1_8_leds_on.py` and `tools/btu1_8_leds_walk.py` (station stopped; they write the LEDs).

STU1-6 (AGV-02's, facing BTU1-6; owner's sheet of 2026-11-14, not walked yet). Each STU's six inputs are taken as
A B C E F G:

| Module | DI 0 to 5 | DI 8 to D | DI 10 to 15 | DI 18 to 1D |
|---|---|---|---|---|
| `192.168.2.21` (32 DI) | `STU1` | `STU2` | `STU3` | `STU4` |
| `192.168.2.22` (16 DI, 12 DO) | `STU5` | `STU6` | | |

`192.168.2.22` also drives their LEDs: DO 1 `STU1`, 2 `STU2`, 3 `STU3`, 7 `STU4`, 8 `STU5`, 9 `STU6`. Row 3 with
BTU1-8 (contract v1.6), under the same `row3.calls` switch. STU7-10 (release and take at SW-n and SE-n) are on
`192.168.2.12` (STU7 DI 0-5, STU8 DI 8-D, LEDs DO0 and DO6) and `.13` (STU9, STU10, the same layout), in `config.json`
since 2026-11-25, under `calling.dispatch.stu.calls`. Tools: `tools/stu1_6_button_log.py`, `tools/stu1_6_button_check.py`,
`tools/stu1_6_leds_on.py`, `tools/stu1_6_leds_walk.py`.

A BTU press makes a call only with `calling.dispatch.btu.calls` on (off in the committed config until the AGV's BTU
support is deployed and a site test with no trolleys passes). Otherwise it is shown and logged, and makes no call.

All other channels are unassigned. The IO sheet has no `.D` signal.

## Status

Done:

- The monitor reads both real modules and shows `2/2`.
- Offline handling, recovery and rejection of bad replies were tested against a simulator.
- Both modules were moved to `192.168.2.x` and confirmed after a power cycle.
- The station's call system is written and passes its tests against simulated modules, Mosquitto and a fake AGV. It has not run on real modules or the real AGV.
- On the Windows PC, Mosquitto passed broker checks B1 to B4, B11 and B12 from section 11.5 of the plan. On this PC they must all be run again.
- The owner confirmed the buttons and LEDs on the real modules on 2026-11-06.

Still open:

- **Finish the Ubuntu handover**: [docs/plans/UBUNTU-HANDOVER-PLAN.md](docs/plans/UBUNTU-HANDOVER-PLAN.md). The code runs on Linux, and `state/` and the broker files are in place. Still to do: point the AGV at `192.168.2.250`, stop the Windows station and broker, then the broker checks and a floor run.
- **Finish broker checks B5, B6 and B8 to B10**: section 11.5 of the plan.
- **Build the AGV side**, in gvievo-01, on the AGV.
- **Get named approval before the station writes to the real LED outputs.** The owner decided on 2026-11-06 to skip the relay rating check. No rated life is known, so blinking wear on the relays is an accepted risk.
- **AGV 2**: contract v1.6 is built on the station side (branch `contract-v1.6`). Still to do: the `agv2` broker user and the v1.6 ACL on this PC, a joint no-motion test with AGV 2, then `calling.dispatch.row3.calls` on. AGV 1 gets the v1.6 AGV code last.

## Safety

Read [section 2 of PROTOCOL.md](docs/PROTOCOL.md#2-safety-rules) before sending anything to a DIO module. Outputs can be wired to real equipment and stay on after a program exits, so any write needs explicit human approval first. After a clean exit the station turns its LEDs off. After a killed process or a power cut, an output may stay as it was, and the next start corrects it.

## Files

| Path | Purpose |
|---|---|
| [scripts/start-station.sh](scripts/start-station.sh) | Start here: checks the network, starts the broker if needed, then runs `app.py`. `--check-only` reports and starts nothing |
| [deploy/gvi-station.service](deploy/gvi-station.service) | The station as a systemd service: how it runs on the station PC. Install steps in the file |
| [start-station.cmd](start-station.cmd) | The Windows launcher, kept until the handover is done (via [scripts/start-station.ps1](scripts/start-station.ps1)) |
| [app.py](app.py) | Web server and entry point |
| [engine.py](engine.py) | Modbus poller. Reads only, with optional hooks. Kept beside `app.py` because the monitor runs without the `station` package |
| [config.json](config.json) | Modules, channel names and the `calling` switches |
| [requirements-station.txt](requirements-station.txt) | The MQTT library, needed only with `calling.mqtt.enabled` |
| [requirements-dev.txt](requirements-dev.txt) | For the tests only |
| [pytest.ini](pytest.ini) | Runs `tools/tests/` only, never the nested `gvievo-01/` or `VDA5050/` repos |
| [web/index.html](web/index.html) | The monitor page |
| [station/](station/) | The call system: presses, calls, mapping, orders, dispatch, traffic between the two AGVs (`traffic.py`), MQTT link, LEDs, and `dio_write.py`, the only live code that can write |
| [tools/](tools/) | Hardware test tools: `test_sender.py`, `led_test.py`, the BTU button logs and checks, and `first_write.py`, which switches each real LED once with a person watching. Not run by the station |
| [tools/tests/](tools/tests/) | Tests, module simulator, fake AGV and test broker. Data files in [tools/tests/fixtures/](tools/tests/fixtures/) |
| [broker/](broker/) | Mosquitto config, ACL and systemd override for Ubuntu, no passwords. Set-up: CODING-PLAN section 11 |
| [docs/](docs/) | [CODING-PLAN.md](docs/CODING-PLAN.md) (design and the AGV interface contract), [PROTOCOL.md](docs/PROTOCOL.md) (DIO module protocol), [network-diagram.html](docs/network-diagram.html) |
| [docs/plans/](docs/plans/) | Feature plans: MRU pairs, BTU laps, BTU9-16, BTU1-8, cancel buttons |
| [docs/agv/](docs/agv/) | Prompts sent to the AGV agent and its answers, and the station's copy of contract v1.6 |
| [reports/button-tests/](reports/button-tests/) | Dated button-test results and their PDF reports. The button tools write here |
| `state/`, `logs/` | Runtime files, not committed |
| `gvievo-01/`, `VDA5050/` | Local clones of separate repos (the AGV code and the VDA5050 spec), not committed |
| [_obsolete-code/do_on.py](_obsolete-code/do_on.py) | Old script that holds DO0 and DO6 on, on both modules. It switches real outputs, and is confirmed to light all four LEDs |
