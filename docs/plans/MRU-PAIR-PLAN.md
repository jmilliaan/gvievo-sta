# MRU pairs: station plan

Status (2026-11-11): station side built and tested, with `pair_wait_s` 0 in `config.json`, so the live station still
sends one machine per trip. The AGV side is built and tested offline (its reply of 2026-11-11), not deployed. It
refuses every pair as `VALIDATION_FAILURE` / `SHAPE` until the owner rebuilds `amr_interfaces` and restarts
`amr.service`. Contract v1.2 is written in `CODING-PLAN.md`. The AGV's copy is sent as a patch in
`agv-reply-contract-v1.2.md`, and `test_the_contract_here_equals_the_agv_plan` fails until it is applied and this
PC's `gvievo-01` copy is updated. Pairing goes on only after the AGV build and the site test.

## Owner decisions (2026-11-11)

| # | Decision |
|---|---|
| P1 | A trip serves at most two MRU machines: the first two to call. |
| P2 | After the first MRU press, wait up to 6 minutes for a second. Counted from the press: if it has already waited that long when the AGV is free, the AGV leaves at once with it alone. A second call before the order is sent makes a pair, and the order goes at once. |
| P3 | One empty trolley in and one full trolley out per machine. At most two trolleys on the AGV. |
| P4 | The closer machine first (circuit order: MW-1 is met first), not the first caller. Release at both, U-turn, take at the farther machine, then the closer one, then home. |
| P5 | Trolleys are towed in a row, in any order. |
| P6 | Waiting calls are kept through a link loss. This replaces the "no call held over" rule for waiting calls. |

## What changes for the operator

- **At the machine:** the LED still blinks from the press and is solid from the AGV's arrival at ATT. It goes off when
  the AGV stops at that machine to release. A press when the AGV is out of contact is now taken, not refused.
- **At ATT:** the screen says "Hitch 2 empty trolleys in a row, any order: MRU1 type F, MRU3 type B. Then press START
  on the AGV."
- **At the closer machine's release:** "Unhitch only the MRU1 trolley (type F). The MRU3 trolley stays on."
- **On the screen:** a waiting MRU call shows "waiting for a second MRU call until 10:21, then goes alone". A pair
  shows "Pair trip: MRU1 then MRU3", the call the AGV is serving now, a line for the other machine, and the steps: To
  pickup, Pickup, MRU1 release, MRU3 release, Turn, MRU3 take, MRU1 take, Home.

## Behaviour

### Dispatch (`core._dispatch`)
When the AGV is free (unchanged free check):
1. Head: the lowest-seq waiting MRU call that isn't cancelling, stopped or adopted.
2. Partner: the next waiting MRU call by seq, under the same conditions.
3. Partner found: send a pair order for both, closer machine first. Both calls get the same orderId.
4. No partner, and the head was pressed at least `pair_wait_s` ago, or the operator pressed **Send now** on its
   queue row (owner, 2026-11-12; `POST /api/calls/<seq>/go`, saved as `go_alone`): send it alone.
5. Otherwise send nothing. The snapshot gives the time the head leaves alone.

A third call waits for the next trip. An order is never changed after it is sent (`orderUpdateId` stays 0).
`pair_wait_s` 0 means no pairing and no waiting, which is today's behaviour.

### Link loss (P6), as built
- A press is always taken. `press_refused_no_link`, `_drop_held_over`, `_withdraw` and the not-reachable screen note
  are gone.
- Nothing is sent without a fresh state (the unchanged free check). A retained ONLINE alone is not enough.
- An order sent and not yet seen when the link goes is not resent during the outage. When a fresh state comes back:
  - the AGV has the order: carry on as normal, no cancel;
  - it doesn't: the **same orderId** is sent again, naming the new state in `seenStateHeaderId`.

  A delayed copy of the old send can't start late: the AGV refuses an order naming a state older than 5 s (check 4),
  and a duplicate orderId is ignored (check 2). Keeping the id keeps one order per call in the logs.
- Departure cancelled (row 4), during an outage or not: the calls wait again, and the next send uses a new orderId.
- A trip under way is never touched. Its result is read from the first state after the link returns.
- Departure still needs a fresh state, AUTO, at home and ready, and still goes through the AGV's horn and departure
  checks.

### The two calls of a pair
- **Cancel from the screen before the order is seen:** the order is cancelled, and the other call waits again with
  its original press time. If it has already waited `pair_wait_s`, it goes alone at the next free state, or pairs
  with the next caller. Once the order is seen, neither can be cancelled from the screen (unchanged rule).
- **Departure cancelled (row 4):** both wait again, in their places.
- **Aborted:** both end as aborted. One banner names both machines and where it stopped.
- **Refused and not retryable:** both stop sending. One banner. Acknowledging retries with a new orderId.
- **Closed:** both close when the AGV is home (`lastNodeSequenceId` 12). A pair that ends with no nodes left at any
  other sequence, 8 included, is aborted.
- **Restart:** a queued pair keeps its id and is resent after a fresh state. A pair under way carries on. An unknown
  pair order on the AGV is adopted as two calls; nothing is ever sent for an adopted call.

### Call states for a pair (mapping)
Each call reads its own actions inside the shared order: `:MW-n` and `:ME-n` for its machine, and `:ATT`.

| Order progress | Closer machine (a) | Farther machine (b) |
|---|---|---|
| ATT waiting or running | TO_PICKUP, AT_PICKUP | TO_PICKUP, AT_PICKUP |
| Driving to MW-a, then MW-a running | TO_MACHINE, AT_RELEASE | TO_MACHINE ("stopping at MRUa first") |
| MW-a finished, MW-b running | AWAY (new: "AGV at MRUb, back for your full trolley") | AT_RELEASE |
| U-turn, ME-b running, ME-b finished | AWAY | TURNING, AT_ATTACH, RETURNING |
| ME-a running | AT_ATTACH | RETURNING |
| ME-a finished | RETURNING | RETURNING |
| Home, sequence 12 | CLOSED | CLOSED |

LED column: unchanged per state, and AWAY is off. A one-machine order maps exactly as today.

## Code changes (built)

The two calls of a pair are linked only by their shared orderId. There is no partner field and no schema change: a
saved call list from before loads unchanged.

| File | Change |
|---|---|
| `config.json`, `tests/config_sim.json`, `station/config.py` | `calling.dispatch.mru.pair_wait_s` (was `calling.dispatch.pair_wait_s` until 2026-11-13), a number of 0 or more. Live value 600 since 2026-11-12. |
| `station/calls.py` | New state `AWAY` (open). `CallList.mates(call)`: the other open calls with the same orderId. Cancelling one call frees its mates (no orderId, not shown). |
| `station/orders.py` | `build_order(machines, ...)` for one or two machines; one machine is unchanged. `new_order_id` gives `MRU1+MRU3-...`. `machines_of(order_id)` reads the machines back, always in circuit order, `[]` for anything else. `action_ids`, `circuit_order`, `FINAL_SEQ = {1: 8, 2: 12}`. |
| `station/mapping.py` | `map_state(order_id, shown, state, machine)`. A pair call reads `:MW-n`/`:ME-n` for its own machine and closes at 12. Row 13: AWAY, LED off, for the closer machine between its release and its take. |
| `station/core.py` | Dispatch with `_trip_calls`, `_waited`, `_pair_wait_until`; log event `trip_formed`. Link-loss changes above. One abort banner and one refusal note per pair. Adopting a pair as two calls (via `orders.machines_of`). Snapshot: `trip` (the current order's calls, closer first), call rows get `pair`, queue rows get `pair_wait_until` (HH:MM). |
| `station/dispatch.py` | Unchanged. |
| `index.html` | Pair block: hitch line, the call being served, the other machine's line, 8-step pair stepper. AWAY label and instruction. Queue: "waiting for a second MRU call until HH:MM", "goes with", "sending order with". |
| `tools/test_sender.py` | `--machine MRU1+MRU3`. |
| `tests/fake_agv.py` | Accepts pair orders. Trolley rule at a release: a trolley stays on while a later release is still waiting. `run_pair_trip()`. |

Contract v1.2 is in `CODING-PLAN.md`, with the four differences already known fixed in the same edit: section 9, row 11
LED, `HOME-N` versus `HOME-N2`, and "no bypass" versus `no_trolley_run`. The AGV's copy follows by the patch.
`tests/agv_pair_order.json` is the AGV builder's own pair, and the station's builder equals it.

## Tests (built)
- `tests/test_pairs.py`: pairing (at once, lone call times out, wait counts from the press, third caller waits,
  `pair_wait_s` 0 unchanged); exact pair order; every stage for both machines; mapping rows; abort, departure
  cancelled, cancel one before seen, refusal note; same-id resend; restart queued, restart mid-trip, adopting a pair;
  bad ids; a full pair trip end to end with the fake AGV on a private broker.
- `tests/test_link_loss.py` (replaces `test_no_held_over.py`): presses during an outage, before any state and with
  the broker gone are taken and wait; waiting calls survive; unseen order resent with the same id after a fresh
  state; taken order carries on; departure cancelled retries with a new id; trip under way untouched; abort during
  an outage shown; repeating ONLINE; quick broker and AGV reconnects; private broker version.
- Changed: `test_dispatch.py`, `test_restart.py`, `test_mapping.py` (row 13), `test_screen.py` (pair cases),
  `test_tools.py` (pair sender), `test_end_to_end.py` (`World(pair_wait_s=...)`).
- With the contract: the pair example equals the builder, and the builder equals the AGV's own JSON.

## Order of work
1. ~~Link-loss change (P6).~~ Built. Live once the station is restarted on this code.
2. ~~Station pairing with `pair_wait_s` 0.~~ Built.
3. ~~The AGV side.~~ Built offline. Waiting for the owner's `amr_interfaces` rebuild and `amr.service` restart.
4. Contract v1.2: written here. The AGV applies the patch, then this PC's `gvievo-01` copy is updated.
5. Site test with no trolleys: one pair trip (`tools/test_sender.py --machine MRU1+MRU3`, then by buttons with
   `pair_wait_s` 360), then a lone call left to time out. Then keep `pair_wait_s` at 360.

## Open
- The rear lidar can't tell that one of two trolleys came off at the first release (the AGV prompt asks for their view).
- Restart rule for a pair, if the AGV reports STARTUP mid-trip: same as today, one rule for both calls.
