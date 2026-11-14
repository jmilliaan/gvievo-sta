# Station to AGV: contract v1.4, BTU9-16 and face-to-face stops

From the station session (gvievo-sta), 2026-11-14. Apply to `manuals/station-call-plan.md` in gvievo-01. Change
nothing else on the vehicle; deploying stays the owner's.

## Check before applying

The contract is the text from the line `## Interface contract` to the end of the file, with CRLF turned into LF and
the end stripped. Its sha256 must be the station's v1.3:

    python3 -c "import re,hashlib;t=open('manuals/station-call-plan.md',encoding='utf-8').read();m=re.search(r'^## Interface contract$',t,re.M);print(hashlib.sha256(t[m.start():].rstrip().encode()).hexdigest())"

- Expected before: `8644565e0736f672096b218a83cb1bee13abc8e5820a876896fdf7949a7bd5d1` (v1.3).
- If it differs, don't apply. Send the station your hash and `git diff` of the contract part instead.

## Apply

1. Save the patch below as `/tmp/contract-v1.4.patch`.
2. In the repo root: `git apply --check /tmp/contract-v1.4.patch`, then `git apply /tmp/contract-v1.4.patch`.
3. Run the same command again. Expected after:
   `c916efed142748533ed14e5b1e1982caadf514963a4df9d310e1e8a95adce274` (v1.4).
4. Don't hand-edit the contract. If a sentence must change, propose it, and the station sends a new patch.

## What v1.4 adds (answers to your six points)

1. **Machines from the order body.**
   - R2-k may name BTU(25-k), its own machine, and BTU(17-k), the machine facing it. For example R2-1 is BTU24 and
     BTU16, and R2-8 is BTU17 and BTU9.
   - Any other name is refused, VALIDATION_FAILURE (section 10).
   - A wait with no parameter means the own machine, exactly as in v1.3, so every v1.3 order is unchanged byte for
     byte.
2. **Exact form.** Every case uses one spelling:
   - `actionParameters` is `[{"key": "triggerType", "value": ["LOCAL"]}, {"key": "machines", "value": [...]}]`, with
     `machines` second.
   - The list is in stop order, own machine first: `["BTU23", "BTU15"]`.
   - The parameter is present only when the stop serves anything other than just its own machine. So `["BTU15"]`
     alone is sent, but `["BTU23"]` alone never is.
3. **One stop.**
   - A face-to-face pair is the 4-node one-stop shape, with both machines on the R2-k wait. There is an example:
     "Order for BTU23 and BTU15, a face-to-face pair at one stop". The station's builder equals it byte for byte
     (`test_the_builder_equals_the_contracts_face_to_face_example`).
   - L1 holds: a face-to-face pair counts as 2 BTUs and fills the lap.
   - A two-stop lap may mix sides, closer stop first. For example BTU16 at R2-1, then BTU19 at R2-6, is
     `BTU16+BTU19-...`.
4. **State.**
   - Action ids stay `<orderId>:R2-k`, one wait per node.
   - Section 6.1 gains "Two BTUs at one stop": both calls follow the same `O:R2-k`, from AT_SWAP to RETURNING
     together, and close at `lastNodeSequenceId` 6.
5. **Interlocks.** These are unchanged. The owner decided (N2) that one START releases a shared stop, after both
   trolleys are swapped (section 11, item 17). There are no two waits at one node.
6. **Your side.** The `vda_order` validation, `job._order_recs` and tests, as you listed. The station side is built
   and tested, and switched off (`calling.dispatch.btu.btu9_16_calls` false) until you deploy.

## Patch

```diff
diff --git a/manuals/station-call-plan.md b/manuals/station-call-plan.md
index 4037298..25659bd 100644
--- a/manuals/station-call-plan.md
+++ b/manuals/station-call-plan.md
@@ -1,6 +1,11 @@
 ## Interface contract
 
-**Contract version 1.3, 2026-11-13.** Between the station (`gvievo-sta`) and the AGV (`gvievo-01`).
+**Contract version 1.4, 2026-11-14.** Between the station (`gvievo-sta`) and the AGV (`gvievo-01`).
+
+**Changes from 1.3.** BTU9 to BTU16 are served too. They face BTU17 to BTU24 and share their swap stops. Two BTUs
+facing each other are one stop, released by one START. A swap wait names its machines in a `machines` parameter
+whenever they are not just the stop's own BTU17-24 machine (sections 2, 6.1, 8, 10, 11). Every v1.3 order is
+unchanged, byte for byte.
 
 **Changes from 1.2.** BTU17 to BTU24 are served by station orders: one BTU, or two in one lap, closer first (sections
 2, 6.1, 7, 8, 10, 11). With the calling switch on, the AGV's own screen takes no new calls (section 10). MRU orders
@@ -97,19 +102,29 @@ In a pair the action id ends in the node id (`:MW-1`), because there are two rel
 
 **Fixed values.** All nodes and edges are `released: true`. `orderUpdateId` is always 0. `waitForTrigger` is always `blockingType: "HARD"` with `triggerType: ["LOCAL"]`, and each one is one physical START press. No `nodePosition`, `trajectory`, descriptors or other optional fields are sent.
 
-**orderId.** `MRUn-YYYYMMDDTHHMMSS` or `BTUn-YYYYMMDDTHHMMSS` for one machine, `MRUa+MRUb-YYYYMMDDTHHMMSS` or `BTUa+BTUb-YYYYMMDDTHHMMSS` for a pair (closer machine first), from the station clock when the order is created. It is unique and opaque to the AGV, which reads the machines from the nodes. Only the station reads the machines out of it. A resend keeps the orderId (section 8). A new attempt, after `DEPARTURE_CANCELLED`, gets a new one.
+**orderId.** `MRUn-YYYYMMDDTHHMMSS` or `BTUn-YYYYMMDDTHHMMSS` for one machine, `MRUa+MRUb-YYYYMMDDTHHMMSS` or `BTUa+BTUb-YYYYMMDDTHHMMSS` for a pair (closer machine first; at one stop the BTU17-24 side first), from the station clock when the order is created. It is unique and opaque to the AGV, which reads the machines from the nodes and the `machines` parameters. Only the station reads the machines out of it. A resend keeps the orderId (section 8). A new attempt, after `DEPARTURE_CANCELLED`, gets a new one.
 
 **BTU order (since v1.3).** BTU17 to BTU24 sit on row 2 of circuit C-BTU. Each has one swap stop, where the operator
-swaps the trolley and presses START. `R2-k` means BTU(25 − k):
+swaps the trolley and presses START. `R2-k` means BTU(25 − k), and since v1.4 also BTU(17 − k), the machine facing
+it across the row:
 
-| Machine | BTU24 | BTU23 | BTU22 | BTU21 | BTU20 | BTU19 | BTU18 | BTU17 |
-|---|---|---|---|---|---|---|---|---|
 | Swap node | `R2-1` | `R2-2` | `R2-3` | `R2-4` | `R2-5` | `R2-6` | `R2-7` | `R2-8` |
+|---|---|---|---|---|---|---|---|---|
+| Own machine (BTU17-24 side) | BTU24 | BTU23 | BTU22 | BTU21 | BTU20 | BTU19 | BTU18 | BTU17 |
+| Facing machine (BTU9-16 side, v1.4) | BTU16 | BTU15 | BTU14 | BTU13 | BTU12 | BTU11 | BTU10 | BTU9 |
 
-The AGV reads the machine from the node. BTU9 to BTU16 share these stops, so the AGV cannot tell them apart and the
-station never puts them in an order. A BTU order serves one BTU, or two different BTUs with the closer one first: the
-first met on the lap, `R2-1` first and `R2-8` last, whoever called first. There is no U-turn. After the last swap the
-AGV drives home without stopping. One BTU, `j`, has exactly this shape:
+A BTU order serves one BTU, or two different BTUs with the closer stop first: the first met on the lap, `R2-1` first
+and `R2-8` last, whoever called first. Two BTUs facing each other share one stop, so their order has the one-stop
+shape with both named at it. There is no U-turn. After the last swap the AGV drives home without stopping.
+
+**`machines` (v1.4).** A swap wait carries a second action parameter, after `triggerType`, exactly
+`{"key": "machines", "value": [...]}`, whenever the stop serves anything other than just its own machine. The list
+holds the stop's machines in order, own machine first: `["BTU15"]`, `["BTU23", "BTU15"]`. A stop serving only its own
+machine has no `machines` parameter, so a wait without one means the own machine, exactly as in v1.3, and
+`["BTU23"]` alone is never sent. Every name must sit at that very node. One spelling only: the AGV builds the
+canonical order and compares it.
+
+One BTU stop, `j`, has exactly this shape:
 
 | sequenceId | Item | Action |
 |---|---|---|
@@ -117,11 +132,11 @@ AGV drives home without stopping. One BTU, `j`, has exactly this shape:
 | 1 | edge `HOME-N:ATT` | none |
 | 2 | node `ATT` | `waitForTrigger`, id `<orderId>:ATT` |
 | 3 | edge `ATT:R2-j` | none |
-| 4 | node `R2-j` | `waitForTrigger`, id `<orderId>:R2-j` |
+| 4 | node `R2-j` | `waitForTrigger`, id `<orderId>:R2-j`, with `machines` as above |
 | 5 | edge `R2-j:HOME-N` | none |
 | 6 | node `HOME-N` | none |
 
-Two BTUs, `R2-j` and `R2-k` with `j` < `k`, have exactly this shape:
+Two BTU stops, `R2-j` and `R2-k` with `j` < `k`, have exactly this shape:
 
 | sequenceId | Item | Action |
 |---|---|---|
@@ -135,8 +150,9 @@ Two BTUs, `R2-j` and `R2-k` with `j` < `k`, have exactly this shape:
 | 7 | edge `R2-k:HOME-N` | none |
 | 8 | node `HOME-N` | none |
 
-A BTU action id ends in the node id. An order never mixes MRU and BTU. Shapes are told apart by their node ids, not
-their node count: one BTU has 4 nodes, while two BTUs and one MRU both have 5. Which calls make a lap, and how long
+A BTU action id ends in the node id: one wait per stop, whatever machines it serves. An order serves at most two
+BTUs, so a face-to-face pair is a whole lap. An order never mixes MRU and BTU. Shapes are told apart by their node ids,
+not their node count: one BTU stop has 4 nodes, while two BTU stops and one MRU both have 5. Which calls make a lap, and how long
 the station waits for a second BTU call, is the station's business and outside this contract.
 
 **`seenStateHeaderId` (extension, not in the spec).** The `headerId` of the newest `state` the station has received. It proves freshness without clocks (section 8).
@@ -201,6 +217,32 @@ Order for MRU1 and MRU3, a pair:
 }
 ```
 
+Order for BTU23 and BTU15, a face-to-face pair at one stop:
+
+```json
+{
+  "headerId": 14,
+  "timestamp": "2026-11-14T03:20:00.500Z",
+  "version": "3.0.0",
+  "manufacturer": "gvi",
+  "serialNumber": "agv1",
+  "orderId": "BTU23+BTU15-20261114T102000",
+  "orderUpdateId": 0,
+  "seenStateHeaderId": 2210,
+  "nodes": [
+    {"nodeId": "HOME-N", "sequenceId": 0, "released": true, "actions": []},
+    {"nodeId": "ATT", "sequenceId": 2, "released": true, "actions": [{"actionId": "BTU23+BTU15-20261114T102000:ATT", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}]}]},
+    {"nodeId": "R2-2", "sequenceId": 4, "released": true, "actions": [{"actionId": "BTU23+BTU15-20261114T102000:R2-2", "actionType": "waitForTrigger", "blockingType": "HARD", "actionParameters": [{"key": "triggerType", "value": ["LOCAL"]}, {"key": "machines", "value": ["BTU23", "BTU15"]}]}]},
+    {"nodeId": "HOME-N", "sequenceId": 6, "released": true, "actions": []}
+  ],
+  "edges": [
+    {"edgeId": "HOME-N:ATT", "sequenceId": 1, "released": true, "actions": []},
+    {"edgeId": "ATT:R2-2", "sequenceId": 3, "released": true, "actions": []},
+    {"edgeId": "R2-2:HOME-N", "sequenceId": 5, "released": true, "actions": []}
+  ]
+}
+```
+
 Order for BTU24 and BTU19, a BTU pair:
 
 ```json
@@ -361,6 +403,9 @@ The two calls of a pair end together: one aborted trip is one abort for both.
 | `nodeStates` empty, any other sequence | Aborted, both | Aborted, both |
 | `nodeStates` empty, `DEPARTURE_CANCELLED` for `O` | QUEUED, both, and the next send has a new orderId | |
 
+**Two BTUs at one stop (v1.4).** Both calls read the same `O:R2-k` and move together: TO_PICKUP, AT_PICKUP,
+TO_MACHINE, AT_SWAP, RETURNING, and Closed at `lastNodeSequenceId == 6`. Any other end aborts both.
+
 The LED going off at arrival at the machine (row 9) is an assumption. See section 11.
 
 **Refused START.** The action stays `RUNNING`, so the call state does not change. `errors` gains `START_REFUSED`, published at once and cleared by the next START press. The station shows the reason. A START that passes but whose warning is then cancelled reports the same way, with reason `WARNING_CANCELLED`.
@@ -923,7 +968,7 @@ The AGV is the only authority on motion. It runs these checks once per received
 | 0 | MQTT retain flag not set | Discard, no report |
 | 1 | Valid JSON, required fields present, `manufacturer` and `serialNumber` are this AGV's, `version` starts with `3.` | `VALIDATION_FAILURE` |
 | 2 | `orderId` differs from `state.orderId` | Same id, same `nodes` and `edges`: ignore with no error. Same id, different `nodes` or `edges`: ignore and report `SAME_ORDER_UPDATE_ID`. Neither can restart anything. |
-| 3 | Exactly one of the shapes of section 2, told apart by node ids: one MRU, an MRU pair of two different machines with the closer one first, one BTU, or two different BTUs with the closer one first. Every machine in the mission's machines of that group | Shape: `VALIDATION_FAILURE`. Action type or parameters: `INVALID_ORDER_ACTION` |
+| 3 | Exactly one of the shapes of section 2, told apart by node ids: one MRU, an MRU pair of two different machines with the closer one first, one BTU stop, or two BTU stops with the closer one first, each wait naming its machines as in section 2. Every machine in the mission's machines of that group | Shape: `VALIDATION_FAILURE`. Action type or parameters: `INVALID_ORDER_ACTION` |
 | 4 | `seenStateHeaderId` matches a `state` this AGV sent in the last 5 s of its own monotonic clock | `STALE_ORDER` |
 | 5 | No active order, no local trip, no local queued call | `OTHER_ORDER_ACTIVE` |
 | 6 | `operatingMode` is `AUTOMATIC` | `MOBILE_ROBOT_NOT_AVAILABLE` |
@@ -1009,7 +1054,7 @@ No other case sends `cancelOrder`, a link coming back included. It is not a stop
 
 | Received or expected | AGV behaviour |
 |---|---|
-| Any order not exactly a shape in section 2: other nodes, more than two machines, a pair with the farther machine first, the same machine twice, machines from two groups, takes in call order, `released: false`, `orderUpdateId` above 0, `nodePosition`, `trajectory`, edge actions, zones | Refused, `VALIDATION_FAILURE`. No motion. |
+| Any order not exactly a shape in section 2: other nodes, more than two machines, a pair with the farther machine first, the same machine twice, machines from two groups, a `machines` parameter naming a machine not at that stop or out of order, or naming only the own machine, takes in call order, `released: false`, `orderUpdateId` above 0, `nodePosition`, `trajectory`, edge actions, zones | Refused, `VALIDATION_FAILURE`. No motion. |
 | Any order action other than `waitForTrigger` with `["LOCAL"]`, including `FLEET_CONTROL` | Refused, `INVALID_ORDER_ACTION`. No motion. |
 | `startPause`, `stopPause`, `trigger`, `factsheetRequest`, `stateRequest`, `initPosition` and every other instant action | No effect. Reported in `instantActionStates` as `FAILED`, with `INVALID_INSTANT_ACTION`. |
 | `factsheet`, `visualization`, `zoneSet`, `responses` topics | Not published, not subscribed |
@@ -1055,3 +1100,5 @@ Each item below is a value this contract picks so that work can go on, or a deci
 14. **BTU lap wait.** The station waits up to `btu_pair_wait_s` (4 minutes, owner, 2026-11-12) from the first BTU press for a second one. When MRU and BTU calls wait at once, the group able to leave goes first, and among those the one with the oldest call (owner, 2026-11-13). This is the station's business, listed here so that both sides know it.
 15. **No trolley check at a BTU swap stop** (AGV plan O10, accepted for now). The operator's START is the only proof that the swap happened.
 16. **Speed on row 2.** HIGH over all eight swap stops with trolleys on (owner, 2026-11-13).
+17. **One START at a shared stop** (owner, 2026-11-13, N2). At a face-to-face stop the operator swaps both trolleys,
+    then presses START once. A face-to-face pair counts as two BTUs, so it fills the lap (N1).
```
