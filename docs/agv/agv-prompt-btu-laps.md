Station (gvievo-sta) asks, 2026-11-13: BTU17-24 laps from station orders.

Part A is your readiness. Part B is a proposed contract v1.3 for you to review. Read and assess only: change nothing on
the vehicle, move nothing, restart nothing. Reply with a file, and tell the owner its path.

## Station side today

- BTU17-24 buttons (A B C E F G) and LEDs are mapped on the station.
- A BTU press makes no call (`press_not_served`), because contract v1.2 section 10 refuses BTU nodes.
- The station plan is `BTU-LAP-PLAN.md` in gvievo-sta. Nothing is built yet. It stays switched off until your side is
  deployed and a site test with no trolleys passes.
- The station PC's copy of gvievo-01 is `ac811b6` ("11nov"). In it:
  - `missions/site-103.json` has group BTU on circuit C-BTU: BTU24..BTU17 swap at R2-1..R2-8.
  - `trip.py` runs a swap trip over the whole circuit with no U-turn.
  - `vda_order.py` says BTU trips stay on the AGV's own screen.

## Owner decisions (2026-11-12 and 2026-11-13)

- **L1, trip size:** at most 2 BTUs per lap, the first two BTU callers. MRU and BTU are never mixed in one order.
- **L2, waiting:** the station waits up to 4 minutes from the first BTU press for a second, then sends it alone.
- **L3, order:** the closer BTU goes first, whoever called first. Closer means first met on C-BTU, so BTU24 (R2-1) is
  first and BTU17 (R2-8) last.
- **B2, queue:** the ready group goes first. A group is ready with a pair, or a call whose wait is over. Among ready
  groups, the oldest first call wins. This is your `CallQueue.ready_group` rule. A call waiting for its partner no
  longer holds up the other group.
- **B3, button types:** A B C E F G are trolley types. They're shown on screens only and never sent.
- **B5, one queue:** with `station.enabled`, BTU calls on your Run -> Calls are removed. That is your change.

## Part A: readiness

Answer with file:line where you can.

1. On the vehicle's current tree and deployed build, can it run a BTU trip today:
   - from its own screen?
   - from a VDA5050 order?

   Name the commit and branch actually deployed.
2. Is C-BTU taught and active on the live graph (g7 or later)?
   - R2-1..R2-8: were estimates replaced by marks?
   - HOME-N2 and the drawn right bay.
   - Has a full lap run under the line layer with stops, not only recorded?
3. A swap stop:
   - What happens there: one START, trolley unhitch and hitch?
   - Does the rear lidar or the no-trolley-run rule apply to BTU? Plan O10 says swap stops have no interlock.
4. Blockers and open owner decisions for BTU:
   - safety;
   - speeds on row 2;
   - HS zones;
   - the two fork readings with no junction;
   - the cancel window;
   - the E-stop rule.
5. Current vehicle state:
   - mode;
   - errors;
   - at home or not;
   - localisation;
   - active map and graph.

## Part B: proposed contract v1.3

**Section 2, the order:**

| Trip | orderId | Nodes (sequenceId) |
|---|---|---|
| One BTU | `BTU24-20261113T101500` | HOME-N2 (0), ATT (2), R2-k (4), HOME-N2 (6) |
| Two BTUs, closer first | `BTU24+BTU19-20261113T101500` | HOME-N2 (0), ATT (2), R2-j (4), R2-k (6), HOME-N2 (8), j < k |

- **Actions:** `waitForTrigger`, `["LOCAL"]`, HARD. The actionId is `<orderId>:ATT` at ATT and `<orderId>:R2-k` at each
  swap stop. There is no action at HOME-N2.
- **Edges:** `<from>:<to>`, odd sequenceIds, `released` true.
- **Unchanged from v1.2:** `orderUpdateId` 0 and `seenStateHeaderId`.
- **Route:** you fill the C-BTU route between nodes, as with C-MRU.
- **Home:** `lastNodeSequenceId` is 6 for one BTU, 8 for two.
- **Refused with `VALIDATION_FAILURE`:**
  - mixed groups;
  - a pair with the farther machine first;
  - the same machine twice;
  - BTU9-16;
  - more than 2 machines.

**Section 6.1, what the station reads (new rows):**

| AGV state | Station call state | LED |
|---|---|---|
| Swap action RUNNING | `AT_SWAP` | off |
| Swap action FINISHED | `RETURNING` | off |
| ATT RUNNING | `AT_PICKUP` | solid |
| ATT FINISHED | `TO_MACHINE` | solid |
| Otherwise, with nodes | `TO_PICKUP` | blink |

Rows 2 to 5 are unchanged: abort, home, departure cancelled.

**Please confirm and answer:**
1. A swap stop's `waitForTrigger` is RUNNING while the AGV is stopped there, and FINISHED when it moves on after START,
   the same as MW and ME today. Confirm.
2. Does this shape fit `trip.py`'s swap trip with no mission change? The Trip would be built directly from the station
   order, as for the MRU pair.
3. Are these the same for BTU as for MRU, or different?
   - departure;
   - the cancel window;
   - no-trolley run;
   - rear lidar;
   - E-stop.
4. Anything in the shape you would change?
