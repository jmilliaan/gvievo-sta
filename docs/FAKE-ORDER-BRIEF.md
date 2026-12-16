# Brief: make a fake order (a machine call without pressing the button)

For a Claude model working on the station PC. Follow it as written.

## Know this first

- **It moves a real AGV.** "Fake" only means nobody pressed the button. The station treats the call as real.
- Add a call only when the user names the machine in this conversation. Never pick a machine, and never add one as a test.
- Use only `tools/add_call.py`. **Never use `tools/send_now.py` or `tools/test_sender.py`**: they bypass the queue and
  talk to the AGV directly.
- Never restart `gvi-station`, edit `config.json`, or touch the `/api/traffic/` or `/api/banners/` routes for this.

## Inputs

| Input | Allowed | If missing |
|---|---|---|
| Machine | `MRU1`-`MRU4`, `BTU1`-`BTU24`, `STU1`-`STU10` | Ask the user |
| Trolley type | `A B C E F G` (there is no `D`) | Leave it out. It is only shown on the screen |

Which AGV goes: **agv1** for MRU1-4 and BTU9-24. **agv2** for BTU1-8 and STU1-10.
(The tool's `--help` says "MRU1-4 or BTU9-24". That text is out of date: all 38 machines work.)

## Steps

Run everything on the station PC, from `/home/gvipc-evo-sta/gvievo-sta`.

**1. Check the state** (reads only):

```
curl -s -m 3 http://127.0.0.1:8080/api/state | python3 -c "
import json, sys
c = json.load(sys.stdin)['calling']
if c.get('core') == 'dead': sys.exit('STATION CORE DEAD')
for a in c['agvs']: print(a['serial'], a['operating_mode'], 'free' if a['free'] else a['not_free_reasons'])
for x in c['queue']: print('queued', x['seq'], x['machine'], x['owner'])
for a in c['agvs']:
    for x in a['trip']: print('on trip', x['seq'], x['machine'], x['state'], a['serial'])
for b in c['banners']: print('BANNER', b['text'])
"
```

- No reply, or `STATION CORE DEAD`: stop and tell the user.
- The machine is already listed: stop and tell the user. A machine can have only one open call.
- The AGV is not free: the call will wait, **then go by itself when the AGV becomes free**, for example when someone
  switches it to AUTOMATIC. Tell the user this and ask before adding.

**2. Add the call** (machine, then the type if there is one):

```
python3 tools/add_call.py BTU13 A
```

Success is exit code 0 and `Queued: call 214, BTU13, type A. ...`. The number is the call's `seq`. Keep it.

**3. Run step 1 again** and report to the user: the seq, the machine, the AGV, and whether it is waiting or on its way.

## When the AGV leaves

- **Two calls of one group waiting for the same AGV:** they go together as one trip, once the AGV is free. The other call may be an operator's real one.
- **One call alone:** it waits for a partner, then goes alone. MRU and STU7-10 wait 5 min. All BTU and STU1-6 wait 4 min.

Groups: MRU1-4 | BTU9-24 | BTU1-8 with STU1-6 | STU7-10.

To end the wait early, only if the user asks (replace `214` with the seq):

```
curl -s -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8080/api/calls/214/go
```

## Cancel a call

```
curl -s -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8080/api/calls/214/cancel
```

| Reply | Meaning |
|---|---|
| `"result": "cancelled"` | Gone. No order is out for this call |
| `"result": "cancelling"` | An order was already sent. The AGV may still go: run step 1 until the call is gone or on a trip, and tell the user |
| 409, call is `TO_PICKUP` or later | **The AGV is under way and this cannot stop it.** Tell the user at once: someone must act on the floor |

Cancel only a call you added.

## If adding fails

| Message | Do this |
|---|---|
| `Not added (409): ... already has an open call` | Nothing to do. Tell the user |
| `Not added (409): ...` anything else | The machine's calls are off. Give the user the message. Do not change the config |
| `Not added (404): unknown machine` | Check the name against Inputs |
| `The station did not answer`, or `Not added (503)` | **Do not retry yet.** The call may have been added: run step 1 first, then tell the user |
| `Not added (403)` | You are not on the station PC. Stop |
