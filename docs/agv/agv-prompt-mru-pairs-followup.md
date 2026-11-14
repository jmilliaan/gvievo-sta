# Follow-up for the AGV agent: MRU pairs, station side built

Paste everything below the line into the same AGV session that is already working from `agv-prompt-mru-pairs.md`.

---

A follow-up to the MRU pair task you started. Keep going with your work. Nothing in your rules changes. This adds what
the station has now built, so you can check your side against it. The order shape is the same as the proposal you
have.

## 1. The station side is built, and switched off
It is tested offline against a fake AGV on a private broker and has not met the real AGV. The station's
`calling.dispatch.pair_wait_s` is 0 on the live station, which means one machine per trip, exactly as today. The owner
sets it to 360 after your side is done and the site test passes.

When it is on, and the AGV is free (fresh state, AUTOMATIC, at home, ready, no order):
- two waiting MRU calls: one pair order at once;
- one call pressed `pair_wait_s` or more ago: a one-machine order, unchanged from today;
- one call pressed less than that ago: nothing yet;
- a third caller waits for the next trip. An order is never updated after it is sent (`orderUpdateId` 0).

## 2. The pair order as built: the same as the proposal
For MRU1 and MRU3 with the live config: nodes `HOME-N2` 0, `ATT` 2, `MW-1` 4, `MW-3` 6, `ME-3` 8, `ME-1` 10,
`HOME-N2` 12, all `released` true. The actions are `waitForTrigger`, `HARD`, `triggerType` `["LOCAL"]`, with ids
`<orderId>:ATT`, `:MW-1`, `:MW-3`, `:ME-3`, `:ME-1`. Edges `HOME-N2:ATT`, `ATT:MW-1`, `MW-1:MW-3`, `MW-3:ME-3`,
`ME-3:ME-1`, `ME-1:HOME-N2`, with sequenceIds 1 to 11, `released` true and `actions` []. The orderId is
`MRU1+MRU3-YYYYMMDDTHHMMSS`, closer machine first. Header as today.

The one-machine order is unchanged: 5 nodes, `:ATT`, `:MW`, `:ME`, closed at 8. The station's
`tools/test_sender.py --machine MRU1+MRU3` sends one pair by hand for a bench test. The owner runs it.

## 3. How the station reads your state for a pair
Each machine reads `:ATT` and its own `:MW-n` and `:ME-n`:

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
| `nodeStates` empty, any other sequence, 8 included | aborted | aborted |
| `DEPARTURE_CANCELLED` naming the orderId | both wait again; the next send has a new orderId | |

So:
- report FINISHED only when the AGV leaves that stop, as today;
- never close a pair at 8;
- give `START_REFUSED` the actionId of the stop where it happened.

After a station restart, an unknown pair orderId in your state becomes two calls. The station never sends anything for
those calls.

## 4. Link loss: the station's behaviour has changed (owner, 2026-11-11)
Presses are no longer refused while you are out of contact, and waiting calls are kept. What you will see:
- Nothing is sent until the station has a fresh state from you after the link returns. An order can arrive a second or
  two after you reconnect, and your departure checks apply as always.
- An order the station sent but never saw in your state is resent with the **same orderId** and a new
  `seenStateHeaderId`, every 2 s, until you take it or refuse it. Before, a new id was used. A delayed copy of the old
  send must still be refused by check 4 (state older than 5 s). A copy of an order you already hold is ignored by
  check 2.
- The station no longer sends `cancelOrder` because a link came back. It still sends one when someone cancels a call
  on the screen before you show the order.
- A trip under way is never touched. The station reads how it ended from your first state after the link returns.

## 5. Add to your reply
- To item 1: whether your accepted pair order matches section 2 field by field. If anything differs, say which side
  should change.
- New item 7: confirm that a resend with the same orderId is accepted when the earlier copy never reached you, and
  ignored when you already hold that order. Also say whether a refused orderId, for example `STALE_ORDER`, can still be
  accepted later under the same id.
