# BTU17-24 laps: station plan

Status (2026-11-13): **station side built, switched off** (`btu_calls` false in `config.json`).
- **Tests:** `tests/test_btu_laps.py`, plus updates to existing tests.
- **Contract v1.3:** written in `CODING-PLAN.md`. It goes to the AGV as `agv-reply-contract-v1.3.md`, a patch
  checked by sha256: v1.2 `d2c37e98…` to v1.3 `8644565e…`.
- **AGV side:** built and tested offline (2026-11-13), not deployed or committed.
  - Tests: amr_station 234 passed, amr_line 318 passed, amr_web 272 passed.
  - It doesn't need a new `amr_interfaces` build, so deploying is just an `amr.service` restart by the owner.
  - **That restart drops calls waiting on Run -> Calls,** which are held in memory. Serve or note them first.
  - A two-BTU order goes through the same `pairs` gate as an MRU pair.
  - **Contract v1.3 applied** on the AGV on 2026-11-13: the hash went from `d2c37e98…` to `8644565e…` as expected.
    The AGV's tests pin the BTU example and the R2-k table.
  - The `pairs` gate is on: it comes from the built `amr_interfaces`, which has `mw2_status`.
  - `test_the_contract_here_equals_the_agv_plan` passes once this PC's `gvievo-01` copy has the AGV's commit.
- **Owner decisions:** B1 to B9 are decided (tables at the end). B6 (DIO-WRITE-3) is recorded in `CODING-PLAN.md`
  section 21 and in `state/dio_write_approved.json`.
- **Cancel:** the pair-cancel fix in `CANCEL-BUTTONS-PLAN.md` is **not** built. Cancelling one call of a BTU pair
  behaves as for an MRU pair today.
- **Station today:** a BTU press makes no call (`press_not_served`).
- **AGV:** answered on 2026-11-13. Its full reply is in the AGV's `manuals/btu-lap-review-2026-11-13.md`, uncommitted;
  summary in "AGV reply" below.
  - It runs BTU trips today from its own screen only, and refuses them as station orders.
  - It agrees the v1.3 shape, with three wording fixes, now in this plan.
  - Its side isn't built.
- **What this plan covers:** the station side only. The order shape below is agreed in substance. It becomes contract
  v1.3 when the patch is written and applied in both copies.

## Owner decisions (2026-11-12)

| # | Decision |
|---|---|
| L1 | A BTU lap serves at most two BTUs, the first two BTU callers, as for MRU (P1). |
| L2 | After the first BTU press, wait up to **4 minutes** for a second BTU call, counted from the press. A second BTU call before the order is sent makes a pair, and the order goes at once. With no second call by then, the call goes alone. |
| L3 | The closer BTU is served first, even if the farther one called first. |

**Closer** means first met on the lap: the AGV's circuit order (site D3 and 3.5, `missions/site-103.json`). The lap
only runs one way, entering row 2 at its west end. So BTU24 (R2-1) is met first and BTU17 (R2-8) last, although BTU17
is physically nearer home. The owner agreed this on 2026-11-13 (B1).

Unchanged, from the AGV's site plan (D3, 3.6, 3.8):
- MRU and BTU are never mixed in one trip.
- At each called BTU, the AGV stops, the operator swaps the trolley and presses START.
- After the last stop, the AGV drives home without stopping, and the trolleys come off there.

## What changes for the operator

- **At the BTU:**
  - The LED blinks from the press until the AGV reaches ATT, and is solid from there.
  - It goes off when the AGV stops at that BTU to swap, the same rule as MRU, which goes off at release.
  - Holding C+F cancels the call, once the cancel plan is built (`CANCEL-BUTTONS-PLAN.md`; it covers every machine).
- **At ATT:** the screen says "Hitch 2 trolleys: BTU24 type F, BTU19 type B. Then press START on the AGV." Every button
  A, B, C, E, F and G is a trolley type: the type to bring to that BTU (B3).
- **At a swap stop:** "BTU24: swap the trolley (type F), then press START."
- **On the screen:**
  - A waiting BTU call shows "waiting for a second BTU call until 10:21, then goes alone".
  - A pair shows "BTU lap: BTU24 then BTU19", with the steps To pickup, Pickup, BTU24 swap, BTU19 swap, Home.
  - The existing **Send now** button (`go_alone`) works for a BTU call as well.

## Behaviour

### Groups (`station/orders.py`)

One table replaces `MACHINES`:

| Group | Machines, in circuit order | Stops per machine | Wait for a second call |
|---|---|---|---|
| MRU | MRU1, MRU2, MRU3, MRU4 | release `MW-n`, take `ME-n` | `dispatch.pair_wait_s` |
| BTU | BTU24, BTU23, ..., BTU17 | swap `R2-1` ... `R2-8` | `dispatch.btu_pair_wait_s` (240) |

Every place that uses `orders.MACHINES` reads the table instead:
- `circuit_order`;
- the order id pattern, which becomes `^((MRU[1-4]|BTU(1[7-9]|2[0-4]))(\+...)?)-\d{8}T\d{6}$` with both machines in one
  group;
- `_on_press`;
- `_trip_calls`;
- the snapshot sort.

**BTU9-16 are inactive, and the station enforces that.** They share stops with BTU17-24 (site D6). An order names only
nodes, and the AGV reads the machine from the node, never from the orderId, so R2-k is the same order for BTU(25-k)
and BTU(17-k). The AGV can't refuse BTU9-16: the contract states that R2-k means BTU(25-k), and the station never
builds an order for BTU9-16 (`orders` raises). If BTU9-16 are ever added, two calls at one shared stop must become one
node, since the same node twice is refused.

### Dispatch (`core._dispatch`, `core._trip_calls`)

When the AGV is free (the free check is unchanged), **the ready group goes first** (owner, 2026-11-13, B2):

1. **Waiting calls:** per group, the waiting calls that aren't cancelling, stopped or adopted.
2. **Ready group:** a group is ready when it has:
   - two waiting calls; or
   - one waiting call that has waited its group's window (MRU `pair_wait_s`, BTU `btu_pair_wait_s`); or
   - one waiting call with `go_alone` set.
3. **No group ready:** send nothing. The snapshot shows when each group's oldest call leaves alone.
4. **One or more ready:** the ready group whose oldest waiting call has the lowest seq goes. So among groups able to
   leave, the earliest first call wins. This is the same rule as the AGV's own `CallQueue.ready_group`.
5. **The trip:** that group's two lowest-seq waiting calls, or its one call, sorted into circuit order. For BTU, the
   higher BTU number goes first.

Today's `_trip_calls` starts from the queue head and waits on it. This replaces that: a call still waiting for its
partner no longer holds up a ready pair of the other group, and an MRU call doesn't hold up a BTU call, nor the
reverse. `CallList.head` stays for the screen's queue order and for `_pair_wait_until`, which becomes per group.

The cost is that a call can be overtaken. A lone MRU call waiting out its window can see a BTU pair pressed after it
leave first. It still leaves at the end of its own window, or at once with Send now, as soon as the AGV is free.

A third call of a group waits for the next trip. An order is never changed after it is sent (`orderUpdateId` 0).

### The order, proposed as contract v1.3 section 2

Order id: `BTU24-20261112T101500`, or for a pair `BTU24+BTU19-20261112T101500`, closer machine first.

| Trip | Nodes (sequenceId) | Actions, all `waitForTrigger` `["LOCAL"]`, HARD |
|---|---|---|
| One BTU | HOME-N2 (0), ATT (2), R2-k (4), HOME-N2 (6) | `<id>:ATT`, `<id>:R2-k` |
| Two BTUs | HOME-N2 (0), ATT (2), R2-j (4), R2-k (6), HOME-N2 (8), j < k | `<id>:ATT`, `<id>:R2-j`, `<id>:R2-k` |

- Edges join consecutive nodes, as today (`<from>:<to>`, odd sequence ids). The AGV fills in the C-BTU route between
  them, as it does with C-MRU.
- `lastNodeSequenceId` at home is 6 or 8. `FINAL_SEQ` becomes `2 × (nodes − 1)` for any shape, which gives 8 and 12
  for MRU as today.
- **Refusal rule for the AGV:** any order that is **not exactly one of the section 2 shapes** gives
  `VALIDATION_FAILURE`. That includes mixed groups, a pair in the wrong order, the same node twice and more than two
  machines.
  - Shapes are told apart by node ids, not node counts: one BTU has 4 nodes, while two BTUs and one MRU both have 5.
  - The contract adds: R2-k means BTU(25-k) (see BTU9-16 above).
- **Action ids:** the suffix is the node id (`:ATT`, `:R2-k`), as in the v1.2 pair. One MRU keeps `:ATT`, `:MW`,
  `:ME`.

### Mapping, new rows 14 and 15 (`station/mapping.py`)

A BTU call reads its own swap action `<id>:R2-k`. Rows 1 to 5 and 10 to 12 are shared with MRU and keep their meaning.

| Row | When | Call state | LED |
|---|---|---|---|
| 14 | Its swap action is `FINISHED` | `RETURNING` | off |
| 15 | Its swap action is `RUNNING` | `AT_SWAP` (new) | off |
| 10 | `<id>:ATT` `FINISHED` (and its swap still waiting) | `TO_MACHINE` | solid |
| 11 | `<id>:ATT` `RUNNING` | `AT_PICKUP` | solid |
| 12 | Otherwise, with nodes | `TO_PICKUP` | blink |

The checks run in this order, so a BTU call never reaches the MRU rows 6 to 9 or 13.

In a pair:
- The first BTU is `RETURNING` (LED off) while the AGV serves the second.
- The second is `TO_MACHINE` (solid) until its own stop.
- Both close at home (row 3). An abort ends both, with one banner, as for MRU.

`AT_SWAP` joins `OPEN_STATES`. The screen text is "At BTU24, swap", and the instruction is "Swap the trolley, then
press START."

### LEDs

- **Intent:** BTU LED intents come from the same `LED_BY_STATE` table, so nothing in `leds.py` changes.
- **Writes:** approved as DIO-WRITE-3 on 2026-11-13 (B6). `state/dio_write_approved.json` now has a `channels` key
  covering `.53` DO4-DO11 along with the MRU outputs.
- **At the next station start:**
  - With `write_enabled` true, the station builds a writer for `.53` and holds DO4-DO11 at their intent. That's off
    until BTU calls exist.
  - From then on, `tools/btu_leds_on.py` must not run while the station does: the station would switch its LEDs back
    off.
  - DO0-DO3 stay unwritable.

### Presses

- `_on_press` takes a BTU17-24 press as a call when `dispatch.btu_calls` is true, with one open call per machine as
  for MRU.
- With it false (the default, and today's behaviour), the press stays `press_not_served`, with the note pointing to
  the AGV screen.

### Link loss, restart, cancel, adoption

The same code serves both groups, with no BTU special case:
- **Link loss:** waiting calls are kept, and the same orderId is resent after a fresh state.
- **Restart:** reloading and reading the table.
- **Cancel:** only while `QUEUED`. Cancelling one call of a pair cancels the order, and the other call waits again.
  This rides on the pair fix in `CANCEL-BUTTONS-PLAN.md`.
- **Adoption:** `machines_of` reads BTU ids, so a station BTU order the station has lost track of is adopted per
  machine.

BTU calls on the AGV's own screen go away when `station.enabled` (owner, 2026-11-13, B5), leaving one queue. That is
the AGV's change. Until it ships, an AGV-screen BTU trip has no station orderId: it is adopted with no machine, as
today, and blocks dispatch while it runs.

## Config

New keys in `calling.dispatch`. Both are required, so a config that forgets them is refused.

| Key | Value | Meaning |
|---|---|---|
| `btu_calls` | `false` until the site test | true: a BTU17-24 press makes a call |
| `btu_pair_wait_s` | 240 | 0: every BTU call goes alone, at once |

`pair_wait_s` stays the MRU window. The local `config.json` has it at 600, while decision P2 says 6 minutes (360). That
should be fixed separately.

## Files

| File | Change |
|---|---|
| `station/orders.py` | Group table, id pattern, `_stops` for BTU, `FINAL_SEQ` by node count, `swap_action_id(order_id, machine)` |
| `station/mapping.py` | Rows 14 and 15, chosen by the call's group |
| `station/calls.py` | `AT_SWAP` state |
| `station/core.py` | `_on_press` switch, ready-group dispatch, per-group wait, snapshot sort by circuit order within the group, `pair_wait_until` per group |
| `station/config.py` | Two keys, `CallingConfig` fields, bounds |
| `index.html` | `AT_SWAP` text and instruction, BTU lap stepper, BTU pair head and ATT line, waiting text naming the group |
| `config.json`, `tests/config_sim.json` | The new keys (`btu_calls` false) |
| `tests/fake_agv.py` | Accepts the BTU shapes, runs swap stops: START at each R2 stop, ends home with `lastNodeSequenceId` 6 or 8 |
| `CODING-PLAN.md` | Contract v1.3 sections 2, 6.1 and 10, plus plan sections 6 and 14 |
| `README.md` | A BTU line for operators |

## Tests

**Orders:**
- Each BTU alone gives the right nodes, edges, actions and final seq.
- Every BTU pair comes out closer first, whatever the call order.
- A mixed MRU and BTU pair raises.
- BTU9-16 raise.
- Ids parse back with `machines_of`.
- MRU orders are unchanged, byte for byte (the existing golden tests).

**Mapping:**
- Rows 14 and 15 for one BTU.
- A pair through every stage, both calls.
- A BTU call never maps to MRU rows 6 to 9 or 13.

**Dispatch:**
- A BTU call waits 240 s, then goes alone.
- A second BTU call pairs at once.
- BTU17 calls, then BTU22: the order is `BTU22+BTU17`.
- **Ready group first:** an MRU call waiting for its partner doesn't hold back a BTU pair pressed after it. The BTU
  pair goes, and the MRU call stays waiting, keeping its own window. The same holds the other way round.
- Both groups ready: the group with the older first call goes.
- Neither ready: nothing is sent. Each group's leave-alone time is in the snapshot.
- MRU1, BTU20, MRU3: MRU1 and MRU3 pair at once. BTU20 waits its 4 minutes, or for a second BTU call.
- A third BTU waits for the next lap.
- Send now on a BTU call.
- `btu_pair_wait_s` 0 means one BTU per trip, at once.

**Presses:**
- `btu_calls` false: `press_not_served`, no call.
- `btu_calls` true: a call.
- A second press while one is open is ignored.

**End to end with the fake AGV:**
- One BTU, home to home.
- A BTU pair, with the LED intents at each stage.
- An abort mid-lap ends both calls.
- Departure cancelled requeues.
- A restart mid-lap.
- Link loss while a BTU order is sent but not yet seen.

**Screen:** `AT_SWAP` text, the BTU pair stepper, and the waiting text.

**Config:** the new keys are required, and their bounds are checked.

**Contract:** `test_the_contract_here_equals_the_agv_plan` fails until the AGV's copy carries v1.3, as for v1.2.

## Rollout

1. **Contract:** the shape is agreed in substance (2026-11-13). Write contract v1.3 here and send the AGV a patch,
   with a sha256, like `agv-reply-contract-v1.2.md`.
2. **Station build:** build the station side with `btu_calls` false. Run the full suite.
3. **AGV build:** the AGV builds its side (its B5) offline, with tests. Deploying is an `amr.service` restart by the
   owner. No `amr_interfaces` build is needed if it reuses the existing status fields, which is its recommendation.
4. **LEDs:** DIO-WRITE-3 is approved (2026-11-13). The station drives the BTU LEDs from its next start.
5. **Floor work, owner, before step 6:**
   - stop at R2-2..R2-8 at least once each, since only R2-1 has been stopped at;
   - run one lap with two swaps from the AGV screen;
   - check the R2 marks against the machines.
6. **Site test:** restart the station, switch `btu_calls` on, and run with no trolleys:
   - one BTU;
   - a pair called far first;
   - a single call left to time out at 4 minutes;
   - a cancel while waiting.

## AGV reply (2026-11-13)

**State:**
- **Deployed:** `gvievo-main` `7295543` ("12nov trials"), one commit past this PC's copy, with web changes only.
- **Graph:** g11, rev4. The C-BTU legs are unchanged since g7.
- **Vehicle:** at 08:14 it was at HOME-N2, AUTO, localised, with no errors.

**What it can do today:**
- BTU from its screen: yes, one machine per trip. BTU24 was served on 2026-11-11, and that's the only full lap under
  the line layer with stops.
- BTU from a station order: refused, both by the bridge (`SHAPE`) and by the job (`MACHINE`).

**Confirmed by the AGV:**
- A swap wait is RUNNING at rest and FINISHED on moving off, as for MW and ME. Rows 14 and 15 hold.
- The shape compiles on g11 for one BTU, for pairs and for adjacent stops. No mission change is needed, and the trip
  puts stops in circuit order by itself.
- These are the same as for MRU: departure from HOME, the cancel window (warning only), the E-stop rule, and the
  no-trolley run.
- There is no trolley interlock at swap stops (O10), and no U-turn.

**Today's hazard.** With `station.enabled`, a BTU call left pending on the AGV's Run -> Calls makes every station order
refuse with `OTHER_ORDER_ACTIVE` / `LOCAL_TRIP` until it's served or cancelled. B5 removes this.

**Not built on the AGV:**
- `vda_order.py`, `vda_state.py`, `order.py` `wait_plan`, and `job.py` order checks;
- hiding BTU on Run -> Calls, with `trip_call` refusing BTU while calling is on;
- the `run.html` stage.

**The two fork readings with no junction** (about 4.6 m before J-LV and 7.7 m before J-ML): the engine re-armed both
times. No change; watch them on the next laps.

## Owner decisions (2026-11-13)

| # | Question | Decision |
|---|---|---|
| B1 | "Closer" means first met on the lap, so BTU24 is served first and BTU17 last | Agreed |
| B2 | MRU and BTU calls waiting at once | **The ready group goes first**, oldest first call first among ready groups (dispatch above). First decided as strict FIFO, changed by the owner the same day |
| B3 | The BTU button type | Correct: every button A, B, C, E, F and G is a trolley type, the type to bring to that BTU |
| B4 | BTU LED off on arrival at its swap stop | Yes, the same rule as MRU |
| B5 | BTU calls on the AGV's own screen once the station sends BTU orders | Removed when `station.enabled`, for one queue. AGV side |
| B6 | Writing `.53` outputs DO4-DO11 (DIO-WRITE-3) | Approved. Recorded in `CODING-PLAN.md` section 21 and the approval file |

### Open, raised by the AGV's reply

| # | Question | Notes |
|---|---|---|
| B7 | HIGH speed on row 2 with trolleys on? | **Yes** (owner, 2026-11-13). The AGV keeps HIGH in BTU9-24_STRAIGHT over all eight swap stops, as used on 2026-11-11 |
| B8 | With B5, should MRU calls also leave the AGV's Run -> Calls, so there's one queue for both? | **Yes** (owner, 2026-11-13). With `station.enabled`, the AGV screen takes no new calls at all. A call already waiting there is never removed until served |
| B9 | With B5, BTU trips can't start at all while the station PC or broker is down, unless calling is switched off on the AGV (a profile change and a restart). Accept? | **Yes** (owner, 2026-11-13): "the station is the lifeline" |

**Owner's rule for B5 (2026-11-13): a waiting call is never thrown away.** When B5 ships:
- The AGV screen stops taking **new** BTU calls.
- A BTU call already waiting there stays until the AGV serves it or someone cancels it.
- While it waits, station orders are refused with `LOCAL_TRIP`, as today.
