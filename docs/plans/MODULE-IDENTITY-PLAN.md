# Module identity: MAC + UID check and automatic IP repair (plan)

Status (2026-11-17): **plan only, nothing built.** Asked for by the owner after `.51` (BTU17-20 buttons) was found
on `.12`, clashing with the STU7-8 module (PROTOCOL.md section 3).

Goal:
- The station never trusts an IP on its own. It confirms each module by **MAC and UID** before using it.
- At station start, it moves a known module that has drifted to the wrong IP back to its listed IP, without
  tripping the MCB. It does this only when every guard passes, and only in cases tested on the floor.

## Owner decisions (2026-11-17)

| # | Question | Decision |
|---|---|---|
| I1 | Known module found on the wrong IP at station start | **Fix automatically**, with every guard in section 4 passing. This is an exception to PROTOCOL.md rule 2, recorded as NET-WRITE-1 (section 6) |
| I2 | What identifies a module | **MAC and UID, both must match.** The UID is 12 bytes and may be the chip's factory ID (inferred, [OPEN]). The MAC sits in the identity registers and may be stored in flash |
| I3 | A problem that can't be safely fixed | **Start without that module, plus a banner.** Its machines show offline; every other module works |
| I4 | When the check runs | **At start, and on every reconnect.** A full UDP check at start. A Modbus identity read on every new connection to a module |

Assumed, not asked, so correct me if wrong:
- **A1. No automatic fix mid-shift.** On reconnect the station checks, quarantines and shows a banner, but never
  writes. A restart interrupts that module's IO, may clear a TP5163's LEDs, and may cut off the modules chained
  behind it (open question T3). The repair happens at the next station start. A later switch could allow it.
- **A2. "Start" means every `app.py` start,** with calling on or off, since both poll the same modules.
- **A3. The `tools/` scripts don't get the identity gate** in this plan. They're run by a person who is watching.
  Adding it later would be cheap, through the same `ckdz.read_identity`.
- **A4. A fix writes DHCP off.** It writes the tested layout from section 7.6: reg 2 = 0, then IP, mask, gateway
  and DNS from `hardware.json`. See T4 on why DHCP matters here.
- **A5. Two modules each sitting on the other's IP are not fixed.** Each target is taken, so both get a banner.
  This is rare, and fixing it needs a temporary third address. Not worth the risk.

## 1. What is proven and what isn't

The case that matters most, an accidental reset, is **not proven yet**. A reset reportedly sends a module to its
factory address `192.168.1.30` ([DOC]), on a different subnet from the PC's `192.168.2.5`.

| Case | Status | How this plan handles it |
|---|---|---|
| UDP search finds a module whatever its IP, including another subnet | [TESTED] | Used at start |
| Set IP, commit, restart, all on the same subnet (`.12` to `.51`), no power cycle | [TESTED] on one CK-TP5321 | Tier A, enabled for the TP5321 |
| Same, on a CK-TP5163 | Write and commit [TESTED]; restart **never sent** (moved by power cycle) | Off until T1 passes |
| Set IP on a module on another subnet (`192.168.1.30`) | [OPEN], PROTOCOL.md section 10 | Tier B, off until T2 passes |
| If B fails: PC briefly adds `192.168.1.5`, fixes, then removes it | Untested; needs an admin prompt | Tier C, built only if T2 fails |
| Modules behind a restarting module stay reachable | [OPEN] | T3; affects A1 only |

Until Phase 0 says otherwise, an unproven case gets a banner with the exact problem and no write.

## 2. Phase 0: supervised field tests (owner approval for each, station stopped)

Each is one approved write session. Use the least critical module of each model. Results go into PROTOCOL.md
sections 7.6 and 10. Each result switches on one row of the proven-cases table in section 5.

| Test | Steps | Pass |
|---|---|---|
| T1 TP5163 restart | Same-subnet IP change on one TP5163 (for example `.13` to `.14` and back) using the restart command `0x5AA2`, no power cycle | Answers on the new IP within 15 s, both ways |
| T2 Other-subnet write | Move one module to `192.168.1.30`. Then, with the PC only on `192.168.2.5`, search, write `.x`, commit and restart | Back on `.x`, found by search and Modbus. If not, decide whether to build Tier C |
| T3 Chain during restart | Restart `.51` while polling `.52` and `.53` | Record how long `.52` and `.53` were unreachable, if at all |
| T4 DHCP (read only) | Read reg 2 of `0xA100` on all 15 modules. Read the ICS DHCP range on this PC | If ICS hands out `192.168.2.x` addresses that overlap module IPs, that is a likely cause of the `.12` clash. Report it to the owner, whatever the result |

## 3. Data: one source of truth

- **Move `docs/hardware.json` to `hardware.json`** in the repo root, beside `config.json`, and commit it. Code
  will read it, and it is untracked today.
- **Add to every entry:** `uid` (24 hex characters). Add once at the top: `network` with mask `255.255.255.0`,
  gateway `192.168.2.1` and the two DNS addresses read from the modules.
- **Fill the UIDs with a read-only UDP search** (Phase 1). Only 3 of 15 are on record (PROTOCOL.md sections 3 and
  7.6).
- **Fix the `.51` entry:** `answering: false` and its note predate the fix.
- **How the two files join:**
  - `config.json` keeps channel names. `hardware.json` keeps what a module *is*. They join on `ip`.
  - Every non-loopback module in `config.json` must be in `hardware.json` with a MAC and UID, or the app stops
    with a config error.
  - Modules in `hardware.json` but not in `config.json` (STU7-10 today) are still used by the search. That way
    they are known occupants of their IPs, not "unknown devices".
  - Loopback modules (the simulator) may have no identity. The check is then skipped, as `dio_write` does for
    loopback.
- **Refuse all fixes for the run** if `hardware.json` has a duplicate IP, MAC or UID, or a listed module has no
  UID. The check still runs.

## 4. Design

### 4.1 Read-only client: `ckdz.py` (repo root, new)

- Taken from PROTOCOL.md section 8, read-only parts only:
  - `open_config_socket`
  - `search`
  - `read_network`
  - `decode_identity`
  - `read_identity` (FC03 `0xA000` x35 over Modbus TCP)
- Binds to `192.168.2.5` on Windows. The adapter also carries `192.168.137.1` (ICS), and a broadcast must leave
  on the right address. On Ubuntu (since the handover, `docs/plans/UBUNTU-HANDOVER-PLAN.md`) a socket bound to
  `192.168.2.250` does not receive broadcast replies: bind to `""` with `SO_BROADCAST` and send to the `br0`
  broadcast address `192.168.2.255`, as the UDP socket note in PROTOCOL.md section 8 says. Check that `ufw` lets the replies
  in: they come from the modules' addresses, not as answers conntrack has seen. There is no ICS address on this PC.
- Takes a transport argument so tests can use a fake module. Broadcast on loopback is unreliable.
- If port 52445 is taken (`WinError 10048`, usually the vendor tool open), the start check says so and goes on
  in check-only mode. Nothing is written.

### 4.2 Identity gate on every connection: `engine.py`

- In `ModulePoller._poll_until_failure`, right after connecting and before the first FC02:
  - read the identity (FC03, read-only);
  - compare its MAC and UID with the expected ones;
  - on a mismatch, raise `WrongModule(ValueError)`.
- That reuses the existing offline path. `di` and `do` are `None`, `on_offline` runs, and `error` reads, for
  example: `wrong module: 192.168.2.12 answered as MAC 08-2C-1C-A4-00-00 / UID ..., expected 08-2C-19-C7-27-3E`.
- **Invariant, with its own test:** identity is verified on every new connection before `on_sample` runs and
  before `between_cycles` (the LED writer) can send FC05. A wrong module can never get a relay write.
- No new key in the snapshot. The reason goes in the existing `error` field, so `test_monitor_unchanged.py`
  (`TODAY_KEYS`) keeps passing.
- Mid-connection swaps are covered without extra code: if ARP flips to another MAC, the TCP connection breaks,
  and the reconnect is verified again.
- The mismatch is logged once per episode, not every second while it retries.

### 4.3 Start check: `station/modcheck.py` (new), called from `app.py` before `engine.start()`

1. Search over UDP for 1.4 s. Each reply gives the module's UID, MAC, model, channel counts, and the IP it reports.
2. Sort every reply and every listed module into one of these:

| Finding | Action |
|---|---|
| Listed, MAC+UID match, on its listed IP, no other reply on that IP | OK |
| Listed, MAC+UID match, on the wrong IP | Fix candidate (4.4) |
| Two replies on one IP (today's `.12`) | The one not listed there is a fix candidate. The one listed there is OK after the fix |
| MAC matches but UID doesn't, or the other way round | **No fix.** Banner: "identity conflict". Possibly a copied MAC or a swapped board |
| Unknown device on a listed IP | No fix. Banner names the IP and the unknown MAC |
| Listed module, no reply | No fix. Banner: "not found: check power and link lights" (PROTOCOL.md 7.7) |
| Unknown device on an unlisted IP | Log only |

3. Print a short report to the console (the start window). Log every finding as an event.
4. Pass the findings to the station as banners (calling on). With calling off, the module's `error` text and the
   console are where the reason shows.

`start-station.ps1 -CheckOnly` runs `python3.11 app.py --check-modules`, which searches, reports and never
writes.

### 4.4 Automatic fix: `station/net_write.py` (new, the only code that changes a module's network settings)

It mirrors `dio_write.py`: imported only when `modules.auto_fix_ip` is true. It refuses unless `NET-WRITE-1`
is recorded in `state/net_write_approved.json`.

Every guard must pass, or there is no write, only a banner:
1. MAC **and** UID match exactly one `hardware.json` entry, and no other reply shares either.
2. The reported model and channel counts (identity reg 21) match the entry.
3. The case is on the proven list (section 5): model, and same or other subnet.
4. The target IP is free:
   - no search reply reports it;
   - a 1 s TCP connect to target:502 **times out**. A refused connection means something is there.
5. `hardware.json` passed its own checks (section 3).
6. The module's own processor answers the read of `0xA100`.

Then, one module at a time:
1. Read `0xA100` and log it in full as the record.
2. Write the 27 registers in the tested layout.
3. Commit with `0x5A51`.
4. Restart with `0x5AA2`.
5. Wait up to 15 s.
6. Verify: search shows it on the target, and `read_identity` at the target matches.

There is **one attempt per module per start**. A failure, at any step, means a banner and no retry. The poller
then treats the module like any other offline one. A successful fix also gets a banner: the owner should know
that a module moved, and why.

Start time grows by about 1.5 s for the search, plus up to about 20 s per fixed module. The console prints each
step.

**Tier C (only if T2 fails):**
- `start-station.ps1` (not Python) asks for admin approval once.
- It adds `192.168.1.5/24` to the Ethernet adapter, runs the fix for the modules found on `192.168.1.x`, then
  removes the address in a `finally`.
- If the admin prompt is refused, the start goes on with a banner.

### 4.5 Station core

- New events: `module_identity` (ip, finding, text) from the start check and from the gate.
- Each gets a `_banner`, one per module per episode. A banner stays until someone acknowledges it, as today.
- The machines of a quarantined module already show offline through `module_online`. No new screen code beyond
  the banner text.

## 5. Config and switches

```json
"modules_check": { "auto_fix_ip": true }
```

- `auto_fix_ip: false` keeps the check and the gate, and never writes. It is the rollback.
- Proven cases are a constant in `net_write.py`, changed only with a Phase 0 result and a line in this plan:
  `PROVEN = {("CK-TP5321", "same_subnet")}` today. T1 adds `("CK-TP5163", "same_subnet")`. T2 adds the
  `other_subnet` rows.

## 6. Approval record and docs

- **NET-WRITE-1** goes in `docs/CODING-PLAN.md` beside DIO-WRITE-n:
  - owner, date and words;
  - scope: UDP FC10 to `0xA100` and `0x051F` only, by UID, only through `net_write.py` with the section 4.4
    guards.
- PROTOCOL.md rule 2 gets one line: "Exception: NET-WRITE-1, automatic IP repair at station start (see
  MODULE-IDENTITY-PLAN.md)."
- PROTOCOL.md section 10: record the T1 to T4 results as they come.
- README: one paragraph on what the start check prints and what its banners mean.

## 7. Phases

| Phase | Work | Writes to modules |
|---|---|---|
| 0 | T1 to T4 (section 2) | Yes, supervised, approved one by one |
| 1 | UID capture (read-only search); move and fix `hardware.json`; config join and validation | No |
| 2 | `ckdz.py` read-only client and fake transport | No |
| 3 | Engine identity gate, simulator FC03, gate tests | No |
| 4 | Start check, report only; `--check-modules`; banners | No |
| 5 | `net_write.py`, NET-WRITE-1, auto-fix for the proven cases | Yes, guarded |
| 6 | Field acceptance: with approval, move one TP5321 to a wrong same-subnet IP, start the station, watch it repair; repeat for each case Phase 0 proved | Yes, approved |

Phases 1 to 4 are safe to ship before Phase 0 finishes. They detect problems and never write.

## 8. Tests (`tools/tests/`)

**Simulator** (`sim_modules.py`):
- answers FC03 at `0xA000` (35 registers) with a configurable identity;
- other FC03 addresses, and all writes, keep today's behaviour.

**`test_identity_gate.py`:**
- right identity polls normally;
- wrong MAC, wrong UID, or no FC03 reply means offline with the reason in `error`, and `on_sample` is never
  called;
- **a wrong module with an LED intent on and writes allowed receives no FC05**;
- a reconnect is verified again;
- loopback with no identity skips the check;
- a real address with no identity is a config error.

**`test_modcheck.py`** (fake transport), one test per row of the 4.3 table:
- includes today's `.12` clash;
- includes a module on `192.168.1.30`;
- port 52445 busy means check only.

**`test_net_write.py`** (fake transport):
- each guard on its own blocks the write;
- the frame sequence and bytes match PROTOCOL.md 7.6 (write, commit, restart);
- the `0xA100` record is logged before the write;
- one attempt only;
- a verify failure gives a banner;
- no approval file means it refuses;
- `auto_fix_ip: false` never imports the module.

**Existing tests:** `test_monitor_unchanged.py` passes with no edits. That is the check that the monitor didn't
change.

## 9. Not in scope

- Gating the `tools/` scripts (A3).
- Fixing mid-shift (A1).
- Writing config registers over Modbus TCP (PROTOCOL.md section 10, untested).
- Changing the AP or the ICS DHCP setup. T4 only reports.
