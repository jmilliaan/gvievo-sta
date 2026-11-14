# Station to AGV: contract v1.3, BTU17-24 laps

From the station session (gvievo-sta), 2026-11-13. Apply to `manuals/station-call-plan.md` in gvievo-01. Change
nothing else on the vehicle; deploying stays the owner's.

## Check before applying

The contract is the text from the line `## Interface contract` to the end of the file, with CRLF turned into LF and
the end stripped. Its sha256 must be the station's v1.2:

    python3 -c "import re,hashlib;t=open('manuals/station-call-plan.md',encoding='utf-8').read();m=re.search(r'^## Interface contract$',t,re.M);print(hashlib.sha256(t[m.start():].rstrip().encode()).hexdigest())"

(Text mode already turns CRLF into LF.)

- Expected before: `d2c37e9843af39ce89c891d7a626d76f313dce6ecce19671c990b94bffbe656b` (v1.2, with the section 7
  `no_trolley_run` sentence ending "...a reported trolley still holds the AGV before a U-turn.").
- If it differs, don't apply. Send the station your hash and `git diff` of the contract part instead.

## Apply

1. Save the patch below as `/tmp/contract-v1.3.patch`.
2. In the repo root: `git apply --check /tmp/contract-v1.3.patch`, then `git apply /tmp/contract-v1.3.patch`.
3. Run the same command again. Expected after:
   `8644565e0736f672096b218a83cb1bee13abc8e5820a876896fdf7949a7bd5d1` (v1.3).
4. Don't hand-edit the contract. If a sentence must change, propose it, and the station sends a new patch.

## What v1.3 adds

- **Section 2:** the BTU order shapes. One BTU: HOME, ATT, R2-j, HOME, final sequence 6. Two BTUs: HOME, ATT, R2-j,
  R2-k, HOME, with j < k, final sequence 8. `R2-k` = BTU(25-k). Action id suffix = node id. Shapes are told apart by
  node ids. There's also an example, "Order for BTU24 and BTU19, a BTU pair", which the station's builder equals
  byte for byte (`test_the_builder_equals_the_contracts_btu_pair_example`).
- **Section 6.1:** rows 14 (swap FINISHED, RETURNING, off) and 15 (swap RUNNING, AT_SWAP, off), and a two-BTU
  call-by-call table.
- **Section 7:** no trolley check at a swap stop (O10).
- **Section 8, check 3:** exactly one section 2 shape: one MRU, MRU pair, one BTU, or BTU pair.
- **Section 10:** BTU removed from the refusal list. One queue: with calling on, Run -> Calls takes no new calls; a
  waiting call is never removed until served or cancelled, and station orders get `LOCAL_TRIP` meanwhile.
- **Section 11:** items 14 to 16 (BTU wait and queue rule, no swap interlock, HIGH on row 2).

## Reply with

1. Whether the patch applied, and the hash after.
2. Your side's status: built, tests, and what the owner must restart.

## The patch

```diff
diff --git a/manuals/station-call-plan.md b/manuals/station-call-plan.md
index b5109c2..cf69eee 100644
--- a/manuals/station-call-plan.md
+++ b/manuals/station-call-plan.md
@@ -1515,7 +1515,11 @@ not part of it and is left out.
 
 ## Interface contract
 
-**Contract version 1.2, 2026-11-11.** Between the station (`gvievo-sta`) and the AGV (`gvievo-01`).
+**Contract version 1.3, 2026-11-13.** Between the station (`gvievo-sta`) and the AGV (`gvievo-01`).
+
+**Changes from 1.2.** BTU17 to BTU24 are served by station orders: one BTU, or two in one lap, closer first (sections
+2, 6.1, 7, 8, 10, 11). With the calling switch on, the AGV's own screen takes no new calls (section 10). MRU orders
+are unchanged.
 
 **Changes from 1.1.** A pair order serves two MRU machines in one trip (sections 2, 5, 6.1, 7, 8, 10). The home node
 is named by the site (section 2). MRU4 turns mid-line. Row 11's LED is solid. A waiting call is kept through a link
@@ -1608,7 +1612,47 @@ In a pair the action id ends in the node id (`:MW-1`), because there are two rel
 
 **Fixed values.** All nodes and edges are `released: true`. `orderUpdateId` is always 0. `waitForTrigger` is always `blockingType: "HARD"` with `triggerType: ["LOCAL"]`, and each one is one physical START press. No `nodePosition`, `trajectory`, descriptors or other optional fields are sent.
 
-**orderId.** `MRUn-YYYYMMDDTHHMMSS` for one machine, `MRUa+MRUb-YYYYMMDDTHHMMSS` for a pair (closer machine first), from the station clock when the order is created. It is unique and opaque to the AGV, which reads the machines from the nodes. Only the station reads the machines out of it. A resend keeps the orderId (section 8). A new attempt, after `DEPARTURE_CANCELLED`, gets a new one.
+**orderId.** `MRUn-YYYYMMDDTHHMMSS` or `BTUn-YYYYMMDDTHHMMSS` for one machine, `MRUa+MRUb-YYYYMMDDTHHMMSS` or `BTUa+BTUb-YYYYMMDDTHHMMSS` for a pair (closer machine first), from the station clock when the order is created. It is unique and opaque to the AGV, which reads the machines from the nodes. Only the station reads the machines out of it. A resend keeps the orderId (section 8). A new attempt, after `DEPARTURE_CANCELLED`, gets a new one.
+
+**BTU order (since v1.3).** BTU17 to BTU24 sit on row 2 of circuit C-BTU. Each has one swap stop, where the operator
+swaps the trolley and presses START. `R2-k` means BTU(25 − k):
+
+| Machine | BTU24 | BTU23 | BTU22 | BTU21 | BTU20 | BTU19 | BTU18 | BTU17 |
+|---|---|---|---|---|---|---|---|---|
+| Swap node | `R2-1` | `R2-2` | `R2-3` | `R2-4` | `R2-5` | `R2-6` | `R2-7` | `R2-8` |
+
+The AGV reads the machine from the node. BTU9 to BTU16 share these stops, so the AGV cannot tell them apart and the
+station never puts them in an order. A BTU order serves one BTU, or two different BTUs with the closer one first: the
+first met on the lap, `R2-1` first and `R2-8` last, whoever called first. There is no U-turn. After the last swap the
+AGV drives home without stopping. One BTU, `j`, has exactly this shape:
+
+| sequenceId | Item | Action |
+|---|---|---|
+| 0 | node `HOME-N` | none |
+| 1 | edge `HOME-N:ATT` | none |
+| 2 | node `ATT` | `waitForTrigger`, id `<orderId>:ATT` |
+| 3 | edge `ATT:R2-j` | none |
+| 4 | node `R2-j` | `waitForTrigger`, id `<orderId>:R2-j` |
+| 5 | edge `R2-j:HOME-N` | none |
+| 6 | node `HOME-N` | none |
+
+Two BTUs, `R2-j` and `R2-k` with `j` < `k`, have exactly this shape:
+
+| sequenceId | Item | Action |
+|---|---|---|
+| 0 | node `HOME-N` | none |
+| 1 | edge `HOME-N:ATT` | none |
+| 2 | node `ATT` | `waitForTrigger`, id `<orderId>:ATT` |
+| 3 | edge `ATT:R2-j` | none |
+| 4 | node `R2-j` | `waitForTrigger`, id `<orderId>:R2-j` |
+| 5 | edge `R2-j:R2-k` | none |
+| 6 | node `R2-k` | `waitForTrigger`, id `<orderId>:R2-k` |
+| 7 | edge `R2-k:HOME-N` | none |
+| 8 | node `HOME-N` | none |
+
+A BTU action id ends in the node id. An order never mixes MRU and BTU. Shapes are told apart by their node ids, not
+their node count: one BTU has 4 nodes, while two BTUs and one MRU both have 5. Which calls make a lap, and how long
+the station waits for a second BTU call, is the station's business and outside this contract.
 
 **`seenStateHeaderId` (extension, not in the spec).** The `headerId` of the newest `state` the station has received. It proves freshness without clocks (section 8).
 
@@ -1672,6 +1716,34 @@ Order for MRU1 and MRU3, a pair:
 }
 ```
 
+Order for BTU24 and BTU19, a BTU pair:
+
+```json
+{
+  "headerId": 12,
+  "timestamp": "2026-11-13T03:15:01.200Z",
+  "version": "3.0.0",
+  "manufacturer": "gvi",
+  "serialNumber": "agv1",
+  "orderId": "BTU24+BTU19-20261113T101500",
+  "orderUpdateId": 0,
+  "seenStateHeaderId": 1042,
+  "nodes": [
+    {"nodeId": "HOME-N", "sequenceId": 0, "released": true, "actions": []},
+    {"nodeId": "ATT", "sequenceId": 2, "released": true, "actions": [{"actionId": "BTU24+BTU19-20261113T101500:ATT", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
+    {"nodeId": "R2-1", "sequenceId": 4, "released": true, "actions": [{"actionId": "BTU24+BTU19-20261113T101500:R2-1", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
+    {"nodeId": "R2-6", "sequenceId": 6, "released": true, "actions": [{"actionId": "BTU24+BTU19-20261113T101500:R2-6", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
+    {"nodeId": "HOME-N", "sequenceId": 8, "released": true, "actions": []}
+  ],
+  "edges": [
+    {"edgeId": "HOME-N:ATT", "sequenceId": 1, "released": true, "actions": []},
+    {"edgeId": "ATT:R2-1", "sequenceId": 3, "released": true, "actions": []},
+    {"edgeId": "R2-1:R2-6", "sequenceId": 5, "released": true, "actions": []},
+    {"edgeId": "R2-6:HOME-N", "sequenceId": 7, "released": true, "actions": []}
+  ]
+}
+```
+
 ### 3. Connection messages
 
 Online, retained:
@@ -1755,13 +1827,13 @@ Not sent: `paused`, `maps`, `zoneSets`, `mobileRobotPosition`, `velocity`, `info
 
 #### 6.1 Mapping rule
 
-The station runs this table on every `state` message whose `operatingMode` is not `STARTUP`. `O` is the call's current orderId. ATT, MW and ME are the `actionStatus` of `O:ATT`, `O:MW` and `O:ME`. In a pair, each of the two calls runs the table on its own, with `O:MW-n` and `O:ME-n` of its own machine as MW and ME, and `O:ATT` shared. The first matching row wins. Each row reads one message only, so a lost QoS 0 message can delay a call state but cannot make it wrong. "Shown" is set and saved the first time `state.orderId` equals `O`.
+The station runs this table on every `state` message whose `operatingMode` is not `STARTUP`. `O` is the call's current orderId. ATT, MW and ME are the `actionStatus` of `O:ATT`, `O:MW` and `O:ME`. In a pair, each of the two calls runs the table on its own, with `O:MW-n` and `O:ME-n` of its own machine as MW and ME, and `O:ATT` shared. A BTU call reads SW, the `actionStatus` of `O:R2-k` for its own swap node, and runs rows 1 to 5, 14, 15 and 10 to 12 in that order. It never reaches rows 6 to 9 or 13. The first matching row wins. Each row reads one message only, so a lost QoS 0 message can delay a call state but cannot make it wrong. "Shown" is set and saved the first time `state.orderId` equals `O`.
 
 | # | Condition | Call state | What happened | LED |
 |---|---|---|---|---|
 | 1 | `orderId != O`, not shown | QUEUED | No order sent, or not yet accepted | blink |
 | 2 | `orderId != O`, shown | Aborted | AGV restarted and lost the order | off |
-| 3 | `nodeStates` empty, `lastNodeSequenceId == 8`, or `== 12` for a pair | Closed | AGV reached home | off |
+| 3 | `nodeStates` empty, `lastNodeSequenceId` is the order's last: 8, or 12 for a pair; BTU 6, or 8 for two | Closed | AGV reached home | off |
 | 4 | `nodeStates` empty, `errors` has `DEPARTURE_CANCELLED` for `O` | QUEUED with a new orderId, same queue place | Warning at home was cancelled, AGV never moved | blink |
 | 5 | `nodeStates` empty, any other case | Aborted | Trip ended early | off |
 | 6 | ME is `FINISHED` | RETURNING | Third START passed, AGV moving | off |
@@ -1772,6 +1844,8 @@ The station runs this table on every `state` message whose `operatingMode` is no
 | 11 | ATT is `RUNNING` | AT_PICKUP | Stopped at `ATT`, waiting for trolley and START | solid |
 | 12 | any other case | TO_PICKUP | Accepted, warning horn or driving to `ATT` | blink |
 | 13 | (in row 8) the closer machine of a pair, MW is `FINISHED` | AWAY | Released here, AGV serving the other machine, back later for the full trolley | off |
+| 14 | BTU: SW is `FINISHED` | RETURNING | Swap START passed here, AGV moving on | off |
+| 15 | BTU: SW is `RUNNING` | AT_SWAP | Stopped at `R2-k`, waiting for the swap and START | off |
 
 **A pair, call by call.** `a` is the closer machine, `b` the farther one.
 
@@ -1790,6 +1864,18 @@ The station runs this table on every `state` message whose `operatingMode` is no
 
 The two calls of a pair end together: one aborted trip is one abort for both.
 
+**Two BTUs, call by call.** `j` is the closer BTU, `k` the farther one.
+
+| AGV reports | Call for `j` | Call for `k` |
+|---|---|---|
+| ATT `WAITING`, then `RUNNING` | TO_PICKUP, AT_PICKUP | TO_PICKUP, AT_PICKUP |
+| ATT `FINISHED` | TO_MACHINE | TO_MACHINE |
+| `O:R2-j` `RUNNING`, then `FINISHED` | AT_SWAP, then RETURNING | TO_MACHINE |
+| `O:R2-k` `RUNNING`, then `FINISHED` | RETURNING | AT_SWAP, then RETURNING |
+| `nodeStates` empty, `lastNodeSequenceId == 8` | Closed | Closed |
+| `nodeStates` empty, any other sequence | Aborted, both | Aborted, both |
+| `nodeStates` empty, `DEPARTURE_CANCELLED` for `O` | QUEUED, both, and the next send has a new orderId | |
+
 The LED going off at arrival at the machine (row 9) is an assumption. See section 11.
 
 **Refused START.** The action stays `RUNNING`, so the call state does not change. `errors` gains `START_REFUSED`, published at once and cleared by the next START press. The station shows the reason. A START that passes but whose warning is then cancelled reports the same way, with reason `WARNING_CANCELLED`.
@@ -2335,6 +2421,7 @@ These are three different values, as the spec requires. `loadType` is always `TR
 | START at `ATT` and `ME-n` | Trolley present | `NO_TROLLEY`, `TROLLEY_UNKNOWN` |
 | START at `MW-n`, the last release of the order | No trolley | `TROLLEY_STILL_ON`, `TROLLEY_UNKNOWN` |
 | START at `MW-a`, the first release of a pair | Trolley present, because `b`'s trolley stays on | `NO_TROLLEY`, `TROLLEY_UNKNOWN` |
+| START at `R2-k`, a BTU swap stop | Nothing: no trolley check (AGV plan O10) | never refused for the trolley |
 
 `loads` is the same for a pair: one `TROLLEY` entry, present or absent, or the key left out. It never counts trolleys.
 
@@ -2351,7 +2438,7 @@ The AGV is the only authority on motion. It runs these checks once per received
 | 0 | MQTT retain flag not set | Discard, no report |
 | 1 | Valid JSON, required fields present, `manufacturer` and `serialNumber` are this AGV's, `version` starts with `3.` | `VALIDATION_FAILURE` |
 | 2 | `orderId` differs from `state.orderId` | Same id, same `nodes` and `edges`: ignore with no error. Same id, different `nodes` or `edges`: ignore and report `SAME_ORDER_UPDATE_ID`. Neither can restart anything. |
-| 3 | Exact shape of section 2: one machine (5 nodes), or a pair (7 nodes) of two different machines with the closer one first. Every machine in the mission's MRU machines | Shape: `VALIDATION_FAILURE`. Action type or parameters: `INVALID_ORDER_ACTION` |
+| 3 | Exactly one of the shapes of section 2, told apart by node ids: one MRU, an MRU pair of two different machines with the closer one first, one BTU, or two different BTUs with the closer one first. Every machine in the mission's machines of that group | Shape: `VALIDATION_FAILURE`. Action type or parameters: `INVALID_ORDER_ACTION` |
 | 4 | `seenStateHeaderId` matches a `state` this AGV sent in the last 5 s of its own monotonic clock | `STALE_ORDER` |
 | 5 | No active order, no local trip, no local queued call | `OTHER_ORDER_ACTIVE` |
 | 6 | `operatingMode` is `AUTOMATIC` | `MOBILE_ROBOT_NOT_AVAILABLE` |
@@ -2437,12 +2524,16 @@ No other case sends `cancelOrder`, a link coming back included. It is not a stop
 
 | Received or expected | AGV behaviour |
 |---|---|
-| Any order not exactly a shape in section 2: BTU or other nodes, more than two machines, a pair with the farther machine first, the same machine twice, machines from two groups, takes in call order, `released: false`, `orderUpdateId` above 0, `nodePosition`, `trajectory`, edge actions, zones | Refused, `VALIDATION_FAILURE`. No motion. |
+| Any order not exactly a shape in section 2: other nodes, more than two machines, a pair with the farther machine first, the same machine twice, machines from two groups, takes in call order, `released: false`, `orderUpdateId` above 0, `nodePosition`, `trajectory`, edge actions, zones | Refused, `VALIDATION_FAILURE`. No motion. |
 | Any order action other than `waitForTrigger` with `["LOCAL"]`, including `FLEET_CONTROL` | Refused, `INVALID_ORDER_ACTION`. No motion. |
 | `startPause`, `stopPause`, `trigger`, `factsheetRequest`, `stateRequest`, `initPosition` and every other instant action | No effect. Reported in `instantActionStates` as `FAILED`, with `INVALID_INSTANT_ACTION`. |
 | `factsheet`, `visualization`, `zoneSet`, `responses` topics | Not published, not subscribed |
 
-BTU trips stay on the AGV's own screen and are not part of this contract.
+**One queue (owner, 2026-11-13).** With the calling switch on, the AGV's own screen (Run → Calls) takes no new
+calls, MRU or BTU: every call comes from the station's buttons. A call already waiting there when this is deployed is
+never removed. It stays until the AGV serves it or a person cancels it, and while it waits, station orders are refused
+with `OTHER_ORDER_ACTIVE` and reason `LOCAL_TRIP`. With the station PC or the broker down, no trip can start until the
+calling switch is turned off on the AGV (owner: "the station is the lifeline").
 
 **Why this is not compliant, and other deviations:**
 
@@ -2476,3 +2567,6 @@ Each item below is a value this contract picks so that work can go on, or a deci
 11. **Requeue limit.** After 3 consecutive row 4 requeues of one call, the station stops sending that call and raises a banner that needs an acknowledge. The number 3 is yours to change.
 12. **Two trolleys, one sensor.** The rear lidar cannot count trolleys. At the first release of a pair it wants a trolley present, because one stays on, so the AGV cannot tell whether the release there really happened. The operator's START is the only proof.
 13. **Pair wait.** The station waits up to `pair_wait_s` (6 minutes, owner, 2026-11-11) from the first MRU press for a second one. It is 0, one machine per trip, until the AGV's pair build and a site test with no trolleys are done.
+14. **BTU lap wait.** The station waits up to `btu_pair_wait_s` (4 minutes, owner, 2026-11-12) from the first BTU press for a second one. When MRU and BTU calls wait at once, the group able to leave goes first, and among those the one with the oldest call (owner, 2026-11-13). This is the station's business, listed here so that both sides know it.
+15. **No trolley check at a BTU swap stop** (AGV plan O10, accepted for now). The operator's START is the only proof that the swap happened.
+16. **Speed on row 2.** HIGH over all eight swap stops with trolleys on (owner, 2026-11-13).
```
