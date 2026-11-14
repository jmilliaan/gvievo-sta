# Prompt for the AGV agent: two-machine MRU station orders

Paste everything below the line to the Claude Code agent on AGV 1.

---

The owner wants station orders to serve up to two MRU machines per trip. The station side is built and tested (see
"What the station has built" below), but it is switched off: the live station sends one machine per trip until your
side is done and the owner has run the site test. Please build the AGV side, as described below, and report back. This
is a change to how station orders work, so read all of it before you start.

## Rules
- amr.service is running. Don't restart it, deploy, move the AGV, or send anything on MQTT. Offline tests only.
- Don't commit or push until the owner tells you to. Never print passwords or credential contents.
- This is a subset of VDA5050 3.0.0. Never call it compliant.
- Don't edit the contract text embedded in `manuals/station-call-plan.md` yet. The station will send the exact new text
  so both copies stay identical (the station's `tests/test_contract_copy.py` compares them). Propose wording in your
  reply instead.
- A one-machine station order must keep working exactly as it does now: same accepted shape, same action ids, same
  state messages. MRU station trips are running for real on the current code.
- `station.no_trolley_run` is true today. Keep it working, and keep the rear lidar rules correct for when it is false.

## What the owner decided (2026-11-11)
1. A trip serves at most two MRU machines. The station decides which ones and sends one order with both, or one
   order with one. The AGV never waits for or picks a second machine itself.
2. Each machine gets one empty trolley and sends one full trolley. The AGV carries at most two trolleys.
3. The AGV serves the closer machine first, not the first caller. "Closer" is circuit order: MW-1 is met first.
4. The trolleys are towed in a row, in any order. Either empty trolley can come off at either machine.
5. The station waits up to 6 minutes after the first MRU press for a second one. That logic is all on the station.

## What the station has built (2026-11-11)
Everything here is in the station's working tree, tested offline against a fake AGV on a private broker. None of it
has met the real AGV yet.

**Switch.** `calling.dispatch.pair_wait_s` in the station's `config.json`. It is 0 on the live station, which means no
pairing and no waiting: exactly the one-machine orders you get today. The owner sets it to 360 after the site test.

**When a pair is sent.** With `pair_wait_s` above 0, when the AGV is free (fresh state, AUTOMATIC, at home, ready, no
order):
- two waiting MRU calls: one pair order at once, for the two lowest call numbers;
- one waiting call that was pressed `pair_wait_s` or more ago: a one-machine order, unchanged from today;
- one waiting call pressed less than that ago: nothing yet;
- a third caller waits for the next trip. An order is never changed after it is sent (`orderUpdateId` stays 0).

**The pair order as the station builds it** (`station/orders.py`, `build_order`). The header is as today: `version`
3.0.0, `orderUpdateId` 0, `seenStateHeaderId` the last state the station got. For MRU1 and MRU3, from the live config:

| Node | sequenceId | `released` | Action (`waitForTrigger`, `HARD`, the same parameters as today) |
|---|---|---|---|
| HOME-N2 | 0 | true | none |
| ATT | 2 | true | `MRU1+MRU3-20261111T101500:ATT` |
| MW-1 | 4 | true | `MRU1+MRU3-20261111T101500:MW-1` |
| MW-3 | 6 | true | `MRU1+MRU3-20261111T101500:MW-3` |
| ME-3 | 8 | true | `MRU1+MRU3-20261111T101500:ME-3` |
| ME-1 | 10 | true | `MRU1+MRU3-20261111T101500:ME-1` |
| HOME-N2 | 12 | true | none |

Edges: sequenceIds 1, 3, 5, 7, 9, 11, each from one node to the next, built exactly as a one-machine order's edges.
The orderId always names the closer machine first. A one-machine order is unchanged: 5 nodes, `:ATT`, `:MW`, `:ME`,
closed at 8. For a bench test, the station's `tools/test_sender.py --machine MRU1+MRU3` sends one pair order by hand
(the owner runs it, naming your latest state header; it refuses any broker but 127.0.0.1 without `--real`).

**How the station reads your state for a pair** (`station/mapping.py`). Each machine reads `:ATT` and its own
`:MW-n` and `:ME-n` status:

| Your report | Closer machine (a) | Farther machine (b) |
|---|---|---|
| `:ATT` WAITING, then RUNNING | TO_PICKUP, AT_PICKUP | same |
| `:ATT` FINISHED | TO_MACHINE | TO_MACHINE |
| `:MW-a` RUNNING | AT_RELEASE | TO_MACHINE |
| `:MW-a` FINISHED | AWAY (new, LED off) | TO_MACHINE |
| `:MW-b` RUNNING, then FINISHED | AWAY | AT_RELEASE, then TURNING |
| `:ME-b` RUNNING, then FINISHED | AWAY | AT_ATTACH, then RETURNING |
| `:ME-a` RUNNING, then FINISHED | AT_ATTACH, then RETURNING | RETURNING |
| `nodeStates` empty, `lastNodeSequenceId` 12 | CLOSED | CLOSED |
| `nodeStates` empty, any other sequence (8 too) | aborted | aborted |
| `DEPARTURE_CANCELLED` naming the orderId | both wait again; the next send has a new orderId | |

So: a FINISHED status must come only when the AGV leaves that stop, as today, and a pair is never closed at 8. An
unknown pair orderId seen in your state after a station restart is adopted as two calls; the station never sends
anything for it.

**Link loss (owner, 2026-11-11, changed on the station only).** Presses are no longer refused while you are out of
contact; waiting calls are kept. What you will see:
- nothing is sent until the station has a fresh state from you after the link returns, so an order can arrive a
  second or two after you reconnect. Your departure checks apply as always;
- an order the station sent but never saw in your state is resent with the **same orderId** and the new
  `seenStateHeaderId`, every 2 s until you take it or refuse it. A delayed copy of the old send must still be
  refused by your check 4 (state older than 5 s), and a copy of an order you already hold ignored by check 2;
- the station no longer sends `cancelOrder` because a link came back. It still sends one when someone cancels a call
  on the screen before you show the order;
- a trip under way is never touched. The station reads how it ended from your first state after the link returns.

## The trip, for machines a (closer) and b (farther)
HOME-N2 → ATT (hitch both empties, Start) → MW-a (take one empty off, Start) → MW-b (take the other empty off, Start)
→ U-turn → ME-b (hitch b's full trolley, Start) → ME-a (hitch a's full trolley, Start) → HOME-N2.

The AGV stops at machine a twice, because it goes to machine b first. Your `trip.Trip` already plans this: circuit
order, and the U-turn at the farther release's mid-line point (D16), or the tape end for MRU4, which has no
`uturn` (`trip.py`, `Trip.__init__` and `uturn()`).

## The proposed order (contract v1.2, a proposal until both sides agree)
This is what the station now builds (see above). Same header fields and rules as today. Only the nodes, edges and
action ids are new. For MRU1 and MRU3:

| Node | sequenceId | Action |
|---|---|---|
| HOME-N2 | 0 | none |
| ATT | 2 | waitForTrigger HARD, LOCAL, `<orderId>:ATT` |
| MW-1 | 4 | waitForTrigger HARD, LOCAL, `<orderId>:MW-1` |
| MW-3 | 6 | waitForTrigger HARD, LOCAL, `<orderId>:MW-3` |
| ME-3 | 8 | waitForTrigger HARD, LOCAL, `<orderId>:ME-3` |
| ME-1 | 10 | waitForTrigger HARD, LOCAL, `<orderId>:ME-1` |
| HOME-N2 | 12 | none |

Edges, all released, sequenceIds 1 to 11: `HOME-N2:ATT`, `ATT:MW-1`, `MW-1:MW-3`, `MW-3:ME-3`, `ME-3:ME-1`,
`ME-1:HOME-N2`.

- The action id ends in the node id (`:MW-1`), because a pair has two release and two take actions. A one-machine order
  keeps `:MW` and `:ME`, unchanged.
- orderId for a pair: `MRU1+MRU3-20261111T101500`, closer machine first. It is still opaque to you: take the machines
  from the nodes, as `_find_machine` does now.
- Accept a pair only when: 7 nodes and 6 edges exactly as above; both machines in the MRU group and different; the
  closer machine first (its release earlier in circuit order); ATT and HOME from the mission. Anything else:
  `VALIDATION_FAILURE`, as today.
- Closed: `nodeStates` empty and `lastNodeSequenceId` 12. Every other end works as today (aborted, departure cancelled,
  cancelOrder on the whole order).

## What to report in `state` during a pair
- `actionStates`: all five actions with their real statuses, using the new ids.
- `nodeStates` and `edgeStates`: what is left of the order, as today.
- `START_REFUSED`: the `actionId` and `nodeId` of the stop where it happened.
- `loads`: unchanged (present, absent or the key left out). The station only displays it.

## Rear lidar rules for a pair (when `no_trolley_run` is false)
Today `_start_interlock` (`job.py`) wants the trolley absent at any release stop. With two trolleys:
- ATT: present.
- MW-a, the first release: one trolley is still on, so want present. The lidar cannot tell whether one came off. Say so in
  your reply.
- MW-b, the last release: absent. The U-turn guard (`may_pivot`, D9) must still need every release served.
- ME-b and ME-a: present.

## Where the one-machine assumption lives (as I read `373460c`; check your current code)
- `amr_station/vda_order.py`: `machines()`, `canonical_order(site, machine, order_id)`, `_find_machine` (5 nodes only).
- `amr_station/vda_state.py`: `build_state` rebuilds the order from one machine; `_start_refused` maps a node to
  `ATT`, `MW` or `ME`; `ACTION_KEYS`.
- `amr_line/job.py`: `order_request(order_id, machine)`; `_order_start` builds `Trip(..., [req.machine])`;
  `_order_machine`; `_start_interlock`.
- `amr_line/order.py`: `OrderRun` holds one release and one take.
- Route check 8: `_order_start` compiles the trip. Two-machine MRU trips compiled when `trip_calls` was 2, but say whether
  a pair route still compiles today and whether one has ever been driven.

## Reply with
1. Verdict: done, or what blocks it. Say whether your accepted pair order matches the station's table above field for
   field; if anything differs, which side should change.
2. What you changed, file by file, and anything you did differently from this proposal, with the reason.
3. The tests you added, and a full offline test run result.
4. Your answer on the MW-a lidar limit, and any other safety point with two trolleys.
5. Contract wording you propose for the order shape, the action ids and the state rows.
6. The exact site test you would want the owner to run first, with no trolleys (`no_trolley_run`), as panel steps.
7. Link loss: confirm that a resend with the same orderId is accepted when the earlier copy never reached you, and
   ignored when you already hold that order. Say whether a refused orderId (for example `STALE_ORDER`) can still be
   accepted later under the same id.
