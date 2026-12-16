# Brief for both AGV sessions: end a trip from the station (contract v1.7 proposal)

Written 2026-12-16 by the station session. The owner approved the rule change on 2026-12-16 and asked for both AGVs to
be briefed. The station side is built. AGV-1 and AGV-2 get the same change.

## Goal

When a trip goes wrong at a stop, someone at the station screen can end the AGV's order. Today `cancelOrder` is refused
once the AGV has moved, so people restart the AGV instead: 12 of 25 aborted trips in the station's logs ended
with the AGV having lost its order.

**This is not a stop command.** It ends the order of an AGV that already stands still. Stopping stays physical.

## The message

The existing `instantActions` `cancelOrder`, with one more parameter and another `actionId`:

```json
{"actionId": "end-MRU1+MRU4-20261216T160701-1797412345678", "actionType": "cancelOrder", "blockingType": "NONE",
 "actionParameters": [{"key": "orderId", "value": "MRU1+MRU4-20261216T160701"}, {"key": "endTrip", "value": "true"}]}
```

- Resent every 2 s with the same `actionId`, for 6 s at most. Act once per `actionId`, as now. A new tap has a new one.
- `cancelOrder` without `endTrip` does not change at all.

## What the AGV does

| Situation | Answer | Effect |
|---|---|---|
| This order active, AGV standing still: waiting at a stop, on hold, selector in MANUAL, or FAULT | `FINISHED` | The order ends, see below |
| This order active, wheels turning or a motion command out | `FAILED`, `CANCEL_REFUSED`, with reference `reason` = `MOVING` | None. The trip goes on |
| A start warning (horn) is running, at any stop | `FAILED`, `CANCEL_REFUSED`, `reason` = `MOVING` | None: it is about to move |
| No active order, or another `orderId` | `FAILED`, `NO_ORDER_TO_CANCEL`, as now | None |

"Standing still" must come from the vehicle's own motion state, not from `driving` in the last message.

When the order ends:
- `nodeStates` and `edgeStates` empty, unfinished actions `FAILED`, `lastNodeSequenceId` unchanged, and `TRIP_ABORTED`
  with this `orderId` and a text such as "ended from the station". It is the same end as Reset held 3 s at the panel,
  which AGV-2 already logged on 2026-12-11; reuse that path if it fits.
- **The AGV does not move, and cannot start again by itself.** A START press afterwards must not go on with the trip.
- It is not at home: `NOT_READY` until someone brings it home and sets At home, so that no queued order starts it.
- A fault stays a fault. Ending the order clears no fault and needs no Reset.
- **A CLUSTER grant is not given up by ending the order.** It is released by the existing rules (13.5), because the AGV
  may be standing inside the zone.

## What must never happen

- The AGV moves because of this message.
- `DEPARTURE_CANCELLED` is reported for a trip ended this way. The station reads that as "never moved" and lets the other
  AGV leave (Z1, section 12). The `actionId` starts with `end-` and not `cancel-` for the same reason.

## Done means

1. Built, with tests for every row of the table, the CLUSTER grant staying, and no motion on a later START.
2. The contract text in `manuals/` has this as an amendment, the same words on both AGVs. Tell the station session, which
   copies it.
3. Reply with what changed (files, and the commit if you made one), what you found that does not fit this brief, and whether a restart is owed.

**Do not restart the line layer or the bridge while the AGV has an order.** On 2026-12-16 at 16:10 both did, held in
MANUAL. The restart and the floor test are the owner's to time.

## Floor test, with the owner (one AGV at a time, the other parked)

1. Waiting at a machine: end it. No motion, the call closes, START does nothing, the AGV takes no order until At home.
2. At ATT before START: the same, and the station holds Z1 until someone confirms the floor.
3. In MANUAL in the middle of a trip: the same.
4. While driving: refused, the trip goes on.
