# BTU9-16: station plan

Status (2026-11-17): **station side built for contract v1.5, waiting for the AGV to apply it.** The patch for the AGV
is `docs/agv/station-call-plan-v1.5.patch`, and the AGV session is told only on the owner's go-ahead.
- **Orders (contract v1.5):** `station/orders.py`: BTU16 stops alone at R2-0, BTU n (9-15) at R2-(16-n) with
  BTU n+9, and BTU17 is alone at R2-8. Two facing machines are one stop, one wait, one START. A stop's wait names its
  machines (`machines` parameter) unless it serves only its own machine (BTU17-24, or BTU16 at R2-0), so every v1.3
  order is unchanged. `final_seq` counts stops.
- **Config:** `station/config.py` (`BTU9_16`, `WIRED_LED_CHANNELS`): all 48 buttons and 8 LEDs or none.
  `btu9_16_calls` needs `btu.calls` and the LEDs. With LEDs in the config, BTU9-16 are on the screen.
- **Core:** presses are served only with both switches on; otherwise `press_not_served` says which switch. Dispatch,
  mapping and adoption needed no change beyond `orders.py`.
- **Screen:** `web/index.html` shows a face-to-face pair as one stop: "Swap both trolleys ... press START once".
- **LED writes:** DIO-WRITE-4 recorded (`docs/CODING-PLAN.md` section 21, `state/dio_write_approved.json`): .43
  DO0-3 and DO6-9.
- **Tests:** `tools/tests/test_btu9_16.py` (shapes, shared stop, cross-row pair, states, config, dispatch, adoption,
  an end-to-end face-to-face lap on FakeAgv, the contract example), plus updates in `test_btu_io.py`.
- **Contract v1.4:** in `docs/CODING-PLAN.md`, sha256 `c916efed...`. Sent to the AGV session on 2026-11-14 as
  `docs/agv/agv-reply-contract-v1.4.md` (patch from v1.3 `8644565e...`). **Applied on the AGV on 2026-11-14,
  hash matched.** The AGV side of v1.4 is not built: the live AGV refuses any `machines` parameter
  (INVALID_ORDER_ACTION), so `btu9_16_calls` stays false until it is built and deployed.
- **Buttons walked, all 48 seen:** 2026-11-13 and 2026-11-14 (`reports/button-tests/`). LEDs on .43 checked by the
  owner with `tools/btu9_16_leds_on.py` and `tools/btu9_16_leds_walk.py`.
- **Still to do:** the AGV applies v1.4 and builds its side; the owner deploys it (`amr.service` restart); a station
  restart; a floor test with no trolleys (one BTU9-16, a face-to-face pair such as 15+23, a cross-row pair such as
  10+23); then `btu9_16_calls` true.

**LEDs (2026-11-14):** connected on 192.168.2.43, now in `config.json`:

| Output | DO0 | DO1 | DO2 | DO3 | DO6 | DO7 | DO8 | DO9 |
|---|---|---|---|---|---|---|---|---|
| LED | BTU9 | BTU10 | BTU13 | BTU14 | BTU11 | BTU12 | BTU15 | BTU16 |

- DO4, DO5, DOA and DOB are unused.
- `station/config.py` `WIRED_LED_CHANNELS` refuses any other output for these LEDs.
- With no BTU9-16 call, the station only ever holds them off.
- DIO-WRITE-4 approved 2026-11-14 ("ok implement all"): the station writes them from its next start.
- LED walk tool: `tools/btu9_16_leds_walk.py`. Station stopped; one LED at a time 9 to 16 and back, 1 s per step.

**I/O sheet (owner, 2026-11-13):**
- On .41: BTU9 on DI 0-5, BTU10 on 8-D, BTU11 on 10-15, BTU12 on 18-1D (hex). .42 has BTU13-16 the same way.
- Each BTU's six inputs are A B C E F G, in that order.
- **Exception, BTU11.G on .41 DI 16, not 15.** The walk of 2026-11-13 found it there
  (`btu9-16-buttons-20261113-160013-report.pdf`), and the owner said "move it" on 2026-11-14.
- **BTU14 and BTU16:** they gave no signal on the 2026-11-13 walk. They passed on 2026-11-14, on the inputs in the sheet
  (.42 DI 8-D and 18-1D).

## Site facts (owner, 2026-11-13)

- **Superseded 2026-11-17 (owner's drawing, contract v1.5): the BTU9-16 side shifted by one.** BTU*n* (9-15) now
  stops at `R2-(16-n)`, the same stop as BTU*n+9*. BTU16 has its own stop `R2-0`, 4.74 m before R2-1 and first on
  the lap, and BTU17 is alone at R2-8. The stops themselves also moved forward along row 2 that day (AGV tape graph
  g13). On 2026-11-13 the table was BTU*n* at `R2-(17-n)` with BTU*n+8*.

  | Stop | R2-0 | R2-1 | R2-2 | R2-3 | R2-4 | R2-5 | R2-6 | R2-7 | R2-8 |
  |---|---|---|---|---|---|---|---|---|---|
  | BTU17-24 side | | BTU24 | BTU23 | BTU22 | BTU21 | BTU20 | BTU19 | BTU18 | BTU17 |
  | BTU9-16 side | BTU16 | BTU15 | BTU14 | BTU13 | BTU12 | BTU11 | BTU10 | BTU9 | |

- BTU15 + BTU24 called: the AGV stops once, at R2-1.
- BTU10 + BTU23 called: closer stop first, R2-2 (BTU23), then R2-6 (BTU10), as in v1.3 (L3, B1).
- BTU16 + BTU24 called: R2-0 (BTU16) first, then R2-1 (BTU24).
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
