# BTU9-16: station plan

Status (2026-11-13): **buttons wired in config, no calls.**
- **Config:** `config.json` has .41 and .42 with the owner's I/O sheet.
- **Station:** reads those buttons and logs each press as `press_not_served`. It never makes a BTU9-16 call,
  whatever `dispatch.btu.calls` says. It needs a restart to start reading them.
- **Code:** `station/config.py` (`WIRED_ONLY`; all 48 BTU9-16 buttons or none; no BTU9-16 LED names yet) and the
  `press_not_served` note in `station/core.py`. Tests are in `tests/test_btu_io.py`.
- **Tools:** `tools/btu9_16_button_log.py` reads the modules directly, so the station must be stopped.
  `tools/btu9_16_button_check.py` reads through the running station. Tests are in
  `tests/test_btu9_16_button_log.py`. BTU17-24 keep their own tools, now fixed to BTU17-24.
- **Not walked yet:** the buttons haven't been walked on the floor.
- **Still to build:** everything else below (orders, LEDs, contract v1.4).

**I/O sheet (owner, 2026-11-13):**
- On .41: BTU9 on DI 0-5, BTU10 on 8-D, BTU11 on 10-15, BTU12 on 18-1D (hex). .42 has BTU13-16 the same way.
- Each BTU's six inputs are A B C E F G, in that order.
- **Exception, BTU11.G on .41 DI 16, not 15.** The walk of 2026-11-13 found it there
  (`btu9-16-buttons-20261113-160013-report.pdf`), and the owner said "move it" on 2026-11-14.
- **Not seen yet:** BTU14 (.42 DI 8-D) and BTU16 (.42 DI 18-1D) gave no signal on that walk.

## Site facts (owner, 2026-11-13)

- BTU9-16 face BTU17-24 across the row: 9 faces 17, 10 faces 18, ... 16 faces 24. Machines face to face share one
  swap stop. So BTU*n* (9-16) stops at `R2-(17-n)`, the same stop as BTU*n+8*:

  | Stop | R2-1 | R2-2 | R2-3 | R2-4 | R2-5 | R2-6 | R2-7 | R2-8 |
  |---|---|---|---|---|---|---|---|---|
  | BTU17-24 side | BTU24 | BTU23 | BTU22 | BTU21 | BTU20 | BTU19 | BTU18 | BTU17 |
  | BTU9-16 side | BTU16 | BTU15 | BTU14 | BTU13 | BTU12 | BTU11 | BTU10 | BTU9 |

- BTU15 + BTU23 called: the AGV stops once, at R2-2.
- BTU10 + BTU23 called: closer stop first, R2-2 (BTU23), then R2-7 (BTU10), as in v1.3 (L3, B1).
- I/O:
  - Buttons (A B C E F G): two 32 DI modules, 192.168.2.41 and .42. Both answered on port 502 on 2026-11-13.
  - LEDs: 192.168.2.43, with 16 DI (unused) and 12 DO. Not connected yet, so it did not answer.
  - Which input is which button isn't known yet. The walk tool finds out.

## Owner decisions (2026-11-13)

| # | Question | Decision |
|---|---|---|
| N1 | Most per lap | **2 machines**, as today. A face-to-face pair (15+23) fills the lap and is served at one stop. 10+23 is a two-stop lap. |
| N2 | Releasing a shared stop | **One START covers both sides.** The operator swaps both trolleys, then presses START once. One wait action at the stop, and both calls close together. |
| N3 | Does the AGV know the side? | **Yes.** The order says which machines each stop serves, so the AGV screen and log name BTU15, not BTU23. Needs contract v1.4 and AGV work. |
| N4 | Calls before the LEDs work | **No.** BTU9-16 calls stay off until .43 is wired, mapped and its writes approved (DIO-WRITE-4). |

Assumed, not asked, so correct me if wrong:
- BTU9-24 are one group, sharing the 4 minute wait (`btu_pair_wait_s`).
- BTU10 + BTU18 pair just like any two BTUs.
- The lap picks the two oldest BTU calls (ready group first, B2). It doesn't hunt for a face-to-face pair among three waiting calls.

## Order shape (proposal for contract v1.4, to agree with the AGV)

Nodes don't change: BTU9-16 reuse the R2-k stops.

- **Node shapes:** a lap visits one stop or two:
  - one stop: `HOME 0, ATT 2, R2-k 4, HOME 6`
  - two stops: `HOME 0, ATT 2, R2-j 4, R2-k 6, HOME 8`, with j < k
  - A face-to-face pair is the one-stop shape.
- **Which machine (N3):** every R2 wait action gets a second parameter beside `triggerType`:
  `{"key": "machines", "value": ["BTU15", "BTU23"]}`.
  - It is required on every BTU stop from v1.4, BTU17-24 included, so the AGV never has to guess from the node.
  - The AGV refuses an order whose `machines` don't sit on that stop (VALIDATION_FAILURE).
- **orderId:** the machines in lap order, `+`-joined, for example `BTU23+BTU15-20261113T101500` or
  `BTU23+BTU10-...`. At a shared stop, the BTU17-24 side is named first.
  - It stays opaque to the AGV (R7). The station reads it only for adoption after a restart.
- **Action ids:** unchanged, `<orderId>:R2-k`, one per stop. Both calls of a face-to-face pair read the same action:
  - RUNNING gives row 15, AT_SWAP.
  - FINISHED gives row 14, RETURNING.
- **Final sequenceId:** 2 × (stops + 2). For a face-to-face pair that is 6, not 8.

**AGV side, to ask:**
- Accept and validate `machines`.
- Show the machines on the stop screen ("Swap BTU15 and BTU23, then START").
- Log them.
- Run → Calls stays closed to station-served machines (decision B5).

The homing button (`checkHomePosition`) is also waiting for v1.4. Both could ship together, as one patch.

## Station changes

| File | Change |
|---|---|
| `config.json` | Three modules:<br>• .41 and .42: `di_count` 32, `do_count` 0, button names from the walk tool's output.<br>• .43: `di_count` 16, `do_count` 12, `BTU9.LED` to `BTU16.LED`.<br>New `calling.dispatch.btu9_16_calls`, default false. |
| `station/config.py` | `BTU_MACHINES` becomes BTU9-24, with `BTU_ROWS` for each side. `_io_maps` checks all-or-none per row, not for all BTUs.<br>LED channels come from the config's `BTUn.LED` names, not the `index + 4` formula (17-24 keep DO4 to DO11).<br>`btu9_16_calls` true is refused unless .43 maps all 8 LEDs (N4). |
| `station/orders.py` | `SWAPS` adds BTU*n* → `R2-(17-n)`, and `_NAME` takes BTU9-16.<br>`circuit_order` sorts by stop, then side.<br>`_stops` merges machines on one stop into one node and adds `machines`.<br>`final_seq` counts stops, not machines. `machines_of` and the adoption parse take the new ids. |
| `station/mapping.py` | No new rows. Row 3 uses the new `final_seq`. Both calls of a shared stop read the same swap action. |
| `station/calls.py` | `_MACHINE_RE` takes BTU9-16. |
| `station/core.py` | `_on_press`: BTU9-16 are served only with both `btu_calls` and `btu9_16_calls` on. Otherwise `press_not_served`, with a note saying which switch.<br>Dispatch is unchanged: the two oldest BTU calls, ready group first. |
| `station/dio_write.py`, `state/dio_write_approved.json` | DIO-WRITE-4 adds the .43 LED channels, once they're known and approved. |
| `index.html` | A shared-stop trip shows one stop, labelled "BTU23 and BTU15, one stop, one START".<br>BTU9-16 instructions, and the order of the stepper by stop. |
| `CODING-PLAN.md` | Contract v1.4 (sections 2, 6.1, 8 check 3, 10), section 21 DIO-WRITE-4, and the `press_not_served` text. |
| `tools/test_sender.py` | Takes BTU9-16 and shared-stop pairs. |
| New `tools/btu9_16_leds.py` | Once .43 is connected: lights one DO at a time on a key press, to map the LEDs. It writes outputs, so it is approved first. |

Tests, new `tests/test_btu9_16.py`:
- the order shape for each BTU9-16 machine, and for each face-to-face pair (one node, one action, both machines)
- a cross-row two-stop pair (10+23 gives R2-2 then R2-7, whoever called first)
- final_seq is 6 for a shared stop
- rows 14 and 15 reach both calls
- presses refused while `btu9_16_calls` is off
- the config refuses the switch without the LEDs
- adoption of the new ids
- an end-to-end face-to-face lap on FakeAgv

The v1.3 BTU17-24 tests still pass, except where `machines` is added to the order.

## Rollout

1. **Button walk now:** `python3.11 tools/btu9_16_button_log.py`.
   - Walk BTU9 A B C E F G up to BTU16 G.
   - On a PASS, the file ends with the two `modules` entries to paste into `config.json`.
   - It's read-only, and may run beside the station while .41 and .42 aren't in `config.json`.
2. Connect .43, then map and approve its LEDs (DIO-WRITE-4).
3. Agree contract v1.4 with the AGV session on the AGV PC, and apply it in both copies by patch and sha256.
4. Build the station side and the AGV side. Deploying is an `amr.service` restart on the AGV, and a station restart.
5. Floor check, then a site test with no trolleys:
   - one BTU9-16 call
   - a face-to-face pair (one stop, one START)
   - a cross-row pair, for example 10+23
6. Set `btu9_16_calls` true.
