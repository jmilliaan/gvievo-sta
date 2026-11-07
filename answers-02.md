# Station behaviour when the AGV's link drops

Checked on the station PC on 2026-11-07. Nothing was sent to the real AGV or written to the DIO modules, and the contract text wasn't changed. Tests used fake links and private brokers on loopback.

**Result:** 3 of the 7 points were already correct, 4 needed fixes, and all fixes are built and tested offline. None of it has run against the real AGV.

**Not live yet:** the running app (PID 20352) started at 08:15, before the fixes at 08:22. It serves the new page, but still runs the old core until someone restarts it. The fixes aren't committed.

## The 7 points

| # | Point | Result | Where |
|---|---|---|---|
| 1 | Never queue, hold or auto-retry a press during an outage | **Fixed** | `station/core.py:295`, `:622`, `:491` |
| 2 | Reachable only with a `state` under 3 s old; show "AGV not reachable" | **Fixed** | `station/core.py:615`, `index.html:386` |
| 3 | A trip with no link shows "out of contact" | **Fixed** | `index.html:387`, `:140` |
| 4 | Read how a trip ended from the `state` on reconnect | Already correct, tests added | `station/mapping.py:54` |
| 5 | Show an aborted order clearly, and don't resend it | Already correct, test added | `station/core.py:511` |
| 6 | Repeating ONLINE is not a reconnect | Already correct, tests added | `station/core.py:423` |
| 7 | Order names a `state` received since the link came back | **Fixed** | `station/dispatch.py:75`, `station/core.py:340`, `:348`, `:423` |

### 1. Presses during an outage (fixed)
- **Press:** with the AGV unreachable, a press makes no call and is forgotten. The machine's tile shows "AGV not reachable, press again when it is back" for 30 s.
- **Waiting calls:** they're withdrawn when the link goes, with a red banner. A station restart counts as an outage too.
- **Order sent but not confirmed:** never resent. If the `state` on return shows the AGV took it, the station sends `cancelOrder`. If the AGV is already moving, the cancel is refused and the call returns to the screen at its real stage.
- **Gap found and closed:** a departure cancelled during an outage was requeued on reconnect and then sent again automatically. It's now withdrawn instead, and someone has to press again.
- **No late delivery from the station:** orders use QoS 0 with no retain, and nothing is kept while disconnected (`station/link.py:69`, `:75`). `tests/test_link_broker.py:118` and `:135` pin this.
- **Broker:** `persistence false` in the live config, and the broker's QoS 0 queueing setting is left at its default.

**What the AGV must still cover:** an order already in the TCP path from the broker to the AGV can arrive late. The station can't recall it, so check 4 (state older than 5 s) is what refuses it.

### 2. Reachable means a fresh `state` (fixed)
The refusal rule was already built. This pass changed the wording: the top strip now says `AGV1 not reachable for 4 min 05 s: CONNECTION_BROKEN`, and with no call the panel says `AGV not reachable for 12 s`. A retained or repeated ONLINE doesn't count as reachable.

Right after the station starts, before any `state` has arrived, the strip says "Waiting for AGV state" rather than "not reachable". Presses are still refused then, with the "AGV not reachable" note.

### 3. Trip with no link (fixed)
The panel now says `Out of contact for 4 min 05 s. The AGV keeps driving.` The stage shows as `Last known: Going to MRU3`. I removed the strikethrough, because it made a live trip look failed.

### 4. How a trip ended (already correct)
The link dropping never closes a call. The first `state` after reconnecting sets the result, even if the whole trip was missed. New tests cover a trip that finished, one that was aborted, and one that was still running after a 124 s drop.

### 5. Aborted orders (already correct)
An aborted call closes and raises a red banner: "MRU3 trip aborted at MW-3. Recover the AGV by hand. It may be holding a trolley. The machine must press again." It's never resent. On 2026-11-06 the real abort at `MW-3` raised this banner after a 126 s link drop.

### 6. Repeating ONLINE (already correct)
The `headerId` on `connection` isn't compared, and only a change of value counts as a link change. A repeat causes no log entry, no reconnect handling and no change to the free check. It also can't keep a silent AGV reachable. A missing `loads` isn't an error either; the screen shows the trolley as unknown.

### 7. Current `seenStateHeaderId` (fixed)
**Gap found and closed:** after a quick broker or AGV reconnect, a `state` from before the drop could still be under 3 s old, so an order could name it. Now any link change marks the AGV stale until the next `state`, and a repeated ONLINE doesn't. The order uses the header of that newest `state` (`station/core.py:675`).

## Behaviour you should know about
- **Retries with the link up still happen:** while a call isn't confirmed, its order is resent every 2 s. A departure cancelled with the link up gets a new order, up to 3 times. `DEPARTURE_REFUSED` and `STALE_ORDER` also keep retrying. With `no_trolley_run` on, any of these can start the AGV from home.
- **The queue doesn't survive an outage:** if a call is waiting behind a trip and the link drops, as it does on trips, that call is withdrawn. A drop just over 3 s is enough.
- **Contract differences, for the later update in both repos:**
  - Section 9 says "Queue waits" and "reloads its saved call list"; the station now withdraws those calls.
  - Row 11 says the LED blinks at `ATT`; the owner chose solid.
  - The text still says `HOME-N` and "no bypass".

## Tests

| Run | Result |
|---|---|
| Last full suite | 524 passed, 1 skipped, 1 failed |
| `tests/test_end_to_end.py`, 3 runs in a row | 20 of 20 each time |
| `tests/test_no_held_over.py` (new, 22 tests) | All pass, including an outage press through a real private broker |

- **The 1 failure:** `test_committed_config_has_everything_off`. This is expected, because the local `config.json` has MQTT, orders and LED writes on. Don't commit that file as it is.
- **1 skipped:** the test that needs `jsonschema`.
- **1 intermittent failure, cause not found:** `test_refused_route_stops_the_queue_and_banner_names_the_call` timed out waiting for its banner in one full run. It then passed 3 times alone, in all 3 file runs and in the next full run. A press refused because the state went stale under load would fit, but that's only a guess.
- **Files changed:**
  - Code: `station/core.py`, `station/dispatch.py`, `station/mapping.py`, `index.html`
  - Tests: `tests/test_dispatch.py`, `tests/test_restart.py`, `tests/test_screen.py`, `tests/test_mapping.py`, `tests/test_leds.py`, `tests/test_no_held_over.py`
  - Docs: `CODING-PLAN.md`

## Could not check without the real AGV
- A real link drop on a trip, with the new messages on screen.
- The real repeating ONLINE and its timing against the 3 s rule.
- A real press refused during an outage, and a real call withdrawn.
- Check 4 refusing an order that arrives late through the broker.
- `cancelOrder` on the real AGV for an order it took just before a drop.
- Real LEDs following the sequence on a trip, now that LED writes are on in the local config.
