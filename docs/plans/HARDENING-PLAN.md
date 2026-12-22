# Station hardening, robustness and ease-of-use upgrade (plan)

Written 2026-12-03.

**Status, 2026-12-09:**
- **Owner decisions:** D1 yes (exit and restart on core death), D3 yes (unattended upgrades off, planned patching),
  D5 yes (UPS). The other decisions are open.
- **M1 is built, not active under systemd.** `python3 app.py --check` (`station/check.py`, tests in
  `tools/tests/test_check.py`). `scripts/start-station.sh` runs it first. `deploy/gvi-station.service` has it as
  `ExecStartPre`, but the installed unit does not yet: it needs someone to copy the file and run `daemon-reload`
  (sudo).
- **H1 is live.** `Traffic.tracked` is saved as `z1_tracked`, and `Traffic.restart_holds` is called from
  `Station.__init__`. There is a new Z1 kind, `unseen`, with an Indonesian label on the screen. Tests are at the end of
  `tools/tests/test_traffic.py`: 11 new, and 7 of them fail with H1 undone. Full `pytest`: 1110 passed.
  - The station rebooted at 08:19 WIB on 2026-12-09 and has run `ac533b4` since, with H1 in it.
  - `state/traffic.json` now holds `z1_tracked`.
  - The floor check for H1 is still to do.

**Status, 2026-12-22** (checked against the code; sections 3 and 3a carry the details):
- **Live:** H1, H4 (PL2), H9 (PL1), H5 (PL4, since the 09:30 restart on 2026-12-22), and the directory fsync from H8.
- **Live since the 09:46 restart on 2026-12-22:** H2, H3 and M1's `ExecStartPre`, with the new unit installed. The floor check for H3 (section 8, `kill -9` with both AGVs at HOME) is still to do.
- **Not built:** H6, H7, H10 (changed, see PL3) and the rest of H8.
- D7 and U7 (adding a call from the screen) are done: the Order tab, 2026-12-16.
- Line numbers in this plan are from 2026-12-03 and no longer match the code.

How this plan was made:
- Four read-only reviews of the live tree, made while the station ran as `gvi-station`:
  - runtime robustness;
  - deployment and security;
  - ease of use;
  - an independent review by a second model (Fable 5.2), which was not shown the other three.
- The two code defects that matter most (H1 and H2) were checked by hand.
- `pytest` passed on this PC: 1070 tests in 4 min.
- The advisor then critiqued the first draft. Its corrections are folded in: the H3 watchdog condition, the H1 gap
  after an AGV restart, the H4 latch persistence, the release order, and H9 and H10.

The system is in good shape. These already work and are not to be redone:
- a single core thread;
- a pure `traffic.py`;
- atomic, fsync'd saves, with bad files set aside;
- a `flock` single-instance lock;
- loopback-only HTTP with Host and Origin checks;
- per-AGV broker ACLs;
- the LED write-approval gate;
- monotonic timing everywhere;
- a clean stop that switches the LEDs off.

The risk is at the edges: what happens around a station restart, a core that has died, a full or read-only disk, and
how code reaches the live PC.

## 0. Ground rules

These hold for every item below. They come from the advisor review and match how v1.6 was brought in.

1. **No rewrites.**
   - No asyncio, web framework, database or message-bus layer.
   - No split of `core.py` as part of this work.
   - The one-core-thread design is the main safety asset, and it is what was tested on the floor.
2. **Fail closed, never open.** Every robustness change makes the station more cautious. The price is a nuisance hold
   that an operator clears. It is never a looser grant.
3. **No convenience changes to safety timers.**
   - `FORCE_AFTER_S`, `LINK_GAP_S`, `OFFLINE_REVOKE_S` and `STARTUP_WAIT_S` stay as they are.
   - Operator holds never clear themselves on a timeout.
4. **No blanket `try/except` to keep the core alive.** An arbiter left half-updated is worse than a restart. External
   input is validated so that it cannot raise. Anything unexpected ends the process, and systemd restarts it from the
   saved state (H3).
5. **No contract change (no v1.7).** Every item is station-only. Neither AGV needs an update.
6. **No QoS or persistence upgrade on the broker.** A replayed stale order or grant is worse than a lost one. The
   resend plus `seenStateHeaderId` design already covers loss.
7. **One change per deploy.** Write the failing test first. Keep `state/` files backward-compatible: a new field is
   read with `.get`, so a rollback never hits `load_bad`.

## 1. Decisions for the owner

| # | Decision | Recommended | Why it matters |
|---|---|---|---|
| D1 | When the core thread dies: exit the process so systemd restarts it (new), or stay up and show "STASIUN TIDAK BERJALAN" (CODING-PLAN 3.4, today). **Owner, 2026-12-03: exit and restart.** | **Exit and restart** | Today nothing restarts a dead core. Calls, grants and releases stop until someone notices. |
| D2 | Restart limit | **Keep 5 in 300 s**, with `RestartSec=5` | A crash loop is a bug. More restarts only mean more restart windows, and each one breaks the CLUSTER link. It should stop, and a person should look. |
| D3 | OS updates on the floor PC. **Owner, 2026-12-03: yes, off.** | **Turn unattended upgrades off.** Patch monthly at a floor stop. Hold the Chromium snap. | 144 security updates are queued and are held back only because the Wi-Fi is metered. One batch would restart `mosquitto` mid-shift. |
| D4 | The AGVs' internet through this PC (`~/nexcom-nat.sh`, `ip_forward=1`) | Keep it only if it is needed, write it down, and limit it | The README says the AGVs have no internet through this PC. That is no longer true. |
| D5 | A UPS for the station PC (and the switch). **Owner, 2026-12-03: yes.** | **Yes**, with a clean stop on low battery | The PC came back up from 3 unclean stops (25 Nov twice, 3 Dec). The LEDs keep their last state while it is down, and the logs have NUL tails. |
| D6 | A separate unprivileged `hmi` user for the kiosk | Yes, but it can wait (Phase 2) | Today the kiosk logs in as the admin user, who is in `sudo` and `lxd`. |
| D7 | Let operators add a call from the screen (for a broken button) | Yes, kiosk only, with a confirm | Today it needs a terminal (`tools/add_call.py`). |
| D8 | How long to keep `logs/state-*.jsonl` | 90 days | Up to 31 MB a day, and nothing deletes them. |

## 2. Phase 0: safe deploys (no behaviour change)

All later phases depend on this one, so it comes first.

### P0.1 Run the service from a release directory, not the development tree

**Found:**
- `gvi-station.service` runs `~/gvievo-sta/app.py`, which is the tree that development sessions edit.
- `Restart=on-failure` starts whatever is on disk at that moment.
- `app.py:53-62` (`page_version`) makes the kiosk reload whenever `web/index.html` changes on disk. A half-saved page
  therefore reaches the operator's screen within about 200 ms.

**Change:**
- Create `/opt/gvi-station/releases/<tag>/`, a `git worktree` or an export of a tag, with a `current` symlink.
- Move `state/` and `logs/` out of the code tree, to `/var/lib/gvi-station` and `/var/log/gvi-station` or `~/gvi-data`.
  `config.py` already takes `state_dir` and `log_dir`.
- `config.json` lives beside the data, not in the release. The committed copy is the template.
- Development stays in `~/gvievo-sta`. Edits there no longer touch the floor.

### P0.2 Deploy, rollback and "safe to restart now"

`scripts/deploy.sh <tag>`. It needs M1 first.
1. Run `pytest` on the tag beforehand, on a development machine or with the station stopped, never during the
   deploy. A 4-minute test run on the live PC competes with 0.1 s polling and 0.08 s press detection.
2. Run `app.py --check` against the live config (M1).
3. Check that `calls.json` and `traffic.json` exist at the configured `state_dir`. A wrong path starts the station
   silently with no holder, no holds and no calls, which also removes H1's data.
4. Ask the running station whether it is safe to restart. It is safe only when:
   - no AGV holds CLUSTER;
   - no AGV is leaving or settling (Z1 is clear);
   - no order is out and not yet shown;
   - every AGV is either at HOME, or offline with no open trip. An AGV that is switched off must not force
     `--force` into a habit.
5. If it is not safe, refuse, unless `--force` is given with a reason, which is logged.
6. Switch the symlink, restart, and wait for `/api/state` to show the core alive and the modules online.

`scripts/rollback.sh` switches the symlink to the previous release.

The safe-to-restart answer comes from a new read-only field in the snapshot: `restart_safe: true/false + why`. The
screen shows it in the footer too (U6).

### P0.3 A baseline and a replay check

- Tag the current field-tested code as the baseline.
- Extend `tools/tests/replay_state_log.py` into a `Traffic`-level smoke replay. It feeds recorded
  `logs/state-*.jsonl` (24 Nov, 25 Nov and 3 Dec, with NUL lines skipped) through `Traffic`, using the documents' own
  timestamps, and compares grants, releases and Z1 decisions with the baseline.
- It cannot check dispatch at the `Station` level. The state log has no receive times, presses or commands
  (`applog.py:42`). Station behaviour stays covered by the existing tests.
- Every traffic change must keep the replay output the same, except where the change means to differ, and each such
  difference is listed in its PR.

**Effort:** M in total.

## 3. Phase 1: fail-closed fixes (safety, one per release)

Order: H1, H2, H9, H5, H4, then H3, then H6, H7, H10 and H8. Each item comes with the test that fails today.

H5 and H4 must come before H3:
- With a read-only disk, `acquire_lock` (`core.py:45`) raises at start. H3 would turn today's zombie into a crash
  loop.
- A latch that is not saved would vanish on H3's automatic restart.

### H1. Z1 is treated as clear after a restart, for an AGV with no state yet (fail-open) (S)

**Found, checked by hand:**
- `Traffic.z1()` (`station/traffic.py:442-446`) returns "not held" when `docs[serial]` is `None` and no order is out
  to it.
- `docs` and `tracked` are not saved (`traffic.py:115-121`).
- `starting()` (`:296`) gates only CLUSTER grants. `dispatch_holds()` (`:464`) and `_dispatch()` (`core.py:788`) never
  check it.

**Scenario:**
1. AGV1 has accepted its order and is leaving HOME, or waits at ATT.
2. The station restarts: a power cut, a crash restart (more likely after D1) or a deploy.
3. AGV1's Wi-Fi drops, or AGV2's first state simply arrives first.
4. AGV2 is fresh and free, so it gets an order into Z1.

The contract's "not fresh while its last fresh state had Z1 held → held" is lost across the restart. The logs show 11
starts in 3 operating days and 59 `CONNECTION_BROKEN` events on 25 Nov, so both conditions are routine.

**Fix:**
- Save each AGV's Z1 summary (`tracked`: orderId, ATT status, leaving or settling) in `traffic.json`.
  - Mark the file dirty only when the summary changes, not on every 1 Hz state, because each save is an fsync on the
    core thread.
  - Read it with `.get`, so that the baseline release can still load the file (ground rule 7).
- On start, an AGV holds Z1 (kind `restarted`) if either:
  - its saved summary held Z1; or
  - it has an open call past QUEUED.
- The open-call information comes in from core, as `_orders_out` does (`core.py:583`), so `traffic.py` stays pure.
- The hold lasts until a fresh state decides it, or until an operator presses **Bebaskan Z1**.
- **Seed `tracked` from the saved summary.** Without that, there is a gap: if B itself restarted while the station
  was down, its first state has `orderId ""`, and `z1()` returns clear (`traffic.py:445`). With `tracked` seeded,
  that state raises the existing "restarted mid-order" operator hold (`traffic.py:424-426`) instead.
- Keep `traffic.on_state` ahead of `_mark_shown` (`core.py:554` before `:558`). Then the summary is updated before
  `shown` releases the order-out hold.
- An AGV saved as clear, with no open trip, is clear. This way a switched-off AGV2 does not block AGV1 every morning.

**Tests:**
- Restart while B is leaving and B stays silent: A gets no order.
- Restart while B is leaving and B's first state shows ATT FINISHED and settled: A gets its order.
- Restart while B is leaving, and B's first state has an empty orderId (B restarted too): an operator hold.
- B saved as clear: no hold.

### H2. One malformed AGV message kills the core (S)

**Built 2026-12-22, not as written below.** Skipping a bad entry would be unsafe: an AGV releases CLUSTER by no longer
listing its entry, so a skipped one would look like a release. The whole message is dropped instead
(`dispatch.state_problem`), and the zone stays held. None of 137,385 logged states would have been dropped. The fuzz test
(`tools/tests/test_bad_messages.py`) found four more ways to stop the core, fixed with it.

**Found, checked by hand:** a `zoneRequests` entry with status `REQUESTED` and a non-string `requestId` (a list or a
dict):
- is marked `"malformed requestId"` correctly;
- is then used in the key `(serial, request_id)` at `traffic.py:229`;
- which raises `TypeError: unhashable`, and the core dies.

Nothing before `traffic.py` validates `zoneRequests`.

**Fix:**
- Skip non-string `requestId`s, logging them once, before they are used as keys.
- Add a **fuzz test**: feed random and garbage-shaped `state`, `connection` and `zoneRequests` documents through
  `Station` and `Traffic`, and assert that nothing raises.
- This is how ground rule 4 is met: input cannot raise, so an exception means a real bug, and H3 restarts the process.

### H3. Core death leaves a zombie process, and a hang is never detected (S-M, needs D1 and D2)

**Built 2026-12-22** as below (`station/sdnotify.py`, `tools/tests/test_core_death.py`, tested with a real systemd). The
restart after a core death works with the old unit too; the restart after a hang needs the new one. New unit with older
station code does not start: put the old unit back first.

**Found:**
- `core.py:296-303` logs `core_died` and the thread ends. The HTTP server and the pollers keep the process alive, so
  `Restart=on-failure` never fires.
- The LED writers keep blinking the last intents.
- MQTT events pile up in the queue without limit.
- `WatchdogSec` is 0.

**Fix:**
- On `core_died`, switch the LEDs off and call `os._exit(1)`. systemd restarts the process into the saved,
  conservative state (`link_broken`, plus the H1 holds).
  - The LEDs-off step needs a time limit, as `_all_leds_off` has (`core.py:271`), because the writers run on poller
    threads.
- Use `Type=notify` and `WatchdogSec=30`. A few-line stdlib `sd_notify` sends `WATCHDOG=1` from the core tick.
  - **The watchdog reflects the core tick only, never the module pollers.** An offline module is routine: on 25 Nov
    all 13 timed out at once. If the watchdog depended on the pollers, one unplugged module would make systemd kill
    the arbiter every 30 s until the start limit.
  - H6 handles poller liveness.
- Move `engine.start()`, `station.start()` and the HTTP bind inside the `try/finally` in `app.py:226-233`, so that a
  startup failure also switches the LEDs off.

**Cost:** every automatic restart while an AGV holds CLUSTER sets `link_broken` (`traffic.py:129`). If that AGV then
releases, an operator must confirm it. This cost is accepted: it is the conservative side.

**Testing:** a unit test for the death path. On the floor, use `kill -9`. No "kill the core" hook goes into
production code.

### H4. A bad `traffic.json` does not stop grants (S)

**Live (PL2).**

**Found:**
- When `traffic.json` will not load, `core.py:176-187` raises a banner, but arbitration carries on.
- If the former holder is silent, CLUSTER goes to the other AGV after 3 s.
- `_save_traffic` failures (`core.py:597-605`) are only logged. The `save_ok` alert covers calls only.

**Fix:**
- After `load_bad` on traffic, latch a hold: no grants and no dispatch until an operator confirms "checked on the
  floor". This is a new 13.8-style action with the same dialog.
- **The latch is a saved field, written at once.** Otherwise the first save writes a clean `traffic.json`, and the
  next restart, which is automatic under H3, loses the latch.
- Also latch when `traffic.json` is **missing** but `calls.json` exists. Today a missing file loads as `(None, None)`
  with no banner (`persist.py`).
- While latched, the station still answers QUEUED and still processes releases. Only new grants and dispatch stop.
- Add the traffic save to `save_ok` and to its alert.
- If saving traffic keeps failing, no new grants are made. An alert alone breaks ground rule 2.

### H5. A full or read-only disk kills the core (S)

**2026-12-22: built as PL4, section 3a.** It logs again by itself once the disk takes writes. The `_last_state` fix was
already in.

**Found:** `AppLog.state()` (`station/applog.py:42`) writes without catching `OSError`, and it runs on the core thread
before each AGV state is handled. After an I/O error, ext4 remounts read-only.

**Fix:**
- Catch `OSError` in all `AppLog` writes. On the first failure, stop state logging and raise a screen alert
  ("log tidak bisa ditulis").
- Fix `AppLog._last_state`, which is a single slot shared by both AGVs (`applog.py:32-35`), so de-duplication works
  with two AGVs.

### H6. A dead poller looks online (S)

**Found:** `engine.py:358-368` `run()` catches only `OSError` and `ValueError`. If the thread dies another way,
`state` stays `online: True` with frozen DI. Presses are then never seen, while the screen says the module is online.

**Fix:**
- Catch `Exception` in `run()`, log it and back off.
- Add a sample time to each poller state. A sample older than 3× `timeout_s` counts as offline, both on the screen and
  for the press logic.
- Add a heartbeat that each pass of `run()` stamps, including a failed connect. A stale heartbeat means the thread
  itself is dead or stuck, which is different from a module that is offline. Show it as an alert. It is not part of
  the H3 watchdog.

### H7. The LED writer stops for good after 3 timeouts (S)

**Found:** `dio_write.py:148-162` counts `OSError` timeouts toward `MAX_FAILURES`. `stopped` stays set until a restart,
and `new_session()` does not reset the count. On 25 Nov all 13 modules timed out at once. After an event like that, a
module's LEDs can stay stuck "solid".

**Fix:**
- Keep the "3 bad echoes, then stop" rule. A bad echo is a real wiring or approval problem.
- Timeouts stay bounded, but the stop can recover: back off (for example 5 s, 30 s, then 60 s), raise an alert while
  stopped, reset the count on reconnect, and rate-limit `led_write_fail` in the log.
- Retrying at once without a limit is wrong. A module that reads but never accepts FC05 would get a forced rewrite
  and a log line every 2 s, forever.

### H9. Save a grant before publishing it (S)

**Live (PL1).**

**Found, checked by hand:** `_zone_responses` publishes (`core.py:578`), then saves (`core.py:580`). A power cut in
between leaves an AGV holding a GRANTED that `traffic.json` doesn't know about.

**Fix:** save first, then publish. This is safe because `_decide` answers GRANTED again to the saved holder
(`traffic.py:304`).

### H10. Clock sanity at boot (S)

**2026-12-22: replaced by PL3 in section 3a. The dispatch hold below is not to be built.**

**Found:**
- Order ids come from the wall clock (`orders.py:114-124`). Uniqueness is checked only against `recent`.
- `z1_cleared` and `z1_forced` suppress holds by orderId (`traffic.py:429,449`).
- After an unclean power loss (three so far), a clock that has stepped back could reuse an old id and silently skip a
  hold.

**Fix:** at start, compare the clock with the newest timestamp in `calls.json`, `traffic.json` and the log. If the
clock is behind, raise an alert and hold dispatch until NTP sync, or until an operator confirms.

### H8. Smaller items (S each, batch into one release)

- A command that times out on the screen (503) still runs later (`core.py:229-233`). Give each command a deadline,
  and have the core drop expired ones.
- `persist.save_json`: after `os.replace`, fsync the directory too.
- Drop retained `state` messages. They are low risk, because the broker has persistence off.
- Validate at boot:
  - the top-level `poll_s`, `timeout_s`, `host` and `port`;
  - `calling.mqtt.host` and `port`;
  - `next_seq` and `next_banner_id` in `calls.json`.

  Today a negative `poll_s`, for example, makes every module look offline.

## 3a. Unexpected power loss (proposed 2026-12-10, revised 2026-12-22)

A power cut is to be treated as normal: `state/pc.json` counts 14 sudden power-offs from 10 to 22 December. The last four shutdowns before 2026-12-10 were all power cuts. No damage is
visible so far: no file system errors, and the saved state is readable. Four log files have NUL bytes in them.

**What happens today:**
- The PC, the service, the broker and the kiosk come back by themselves, in about half a minute.
- Calls and traffic holds are loaded from `state/`. H1 holds Z1 until each AGV has reported.
- An AGV already inside CLUSTER carries on; one outside does not enter without a link (contract 13.5). If the holder
  left CLUSTER during the outage, its release is unconfirmed and an operator clears it after a floor check.
- A button press during the outage is lost: the operator presses again.

**Gaps, in build order:**

| Step | Change | Why | Status, 2026-12-22 |
|---|---|---|---|
| PL1 | H9, plus the directory fsync (moved here from H8) | A grant can reach an AGV before it is safely on disk. The fsync is needed with it: without it, a save of the last few seconds can be undone by the cut even though it "succeeded" | **Live** |
| PL2 | H4: no grants after an unreadable or missing `traffic.json` until a floor check | A damaged file must stop traffic, not free it | **Live** |
| PL4 | H5: a failed log write never stops the core, and shows on the screen. One clear line when the station starts on a read-only disk. NUL bytes or half a line at the end of a log or CSV file are repaired before anything is added, and the replay tool skips them | A damaged disk or log must not stop the core. A failed `state-*.jsonl` write killed it (reproduced 2026-12-22) | **Live** since the 09:30 restart on 2026-12-22 |
| PL5 | A test that cuts the power of a simulated station at every save and every publish, restarts it, and checks: no second grant, no duplicate trip, no lost call. Scope below | Proves PL1 to PL4 without risk on the floor | Next. `test_power_loss.py` already covers what is on disk when a grant or an order is sent |
| PL3 | **Changed.** Each new order id is later than every id the station remembers (`recent_order_ids`, and those in `traffic.json`). No dispatch hold | See below | After PL5 |

**PL5 must also cover what was added after this plan was written:**
- passing an AGV parked at HOME (`parked` in `traffic.json`);
- Hentikan order AGV (the request itself is not saved, on purpose);
- Jeda order (`paused` in `calls.json`);
- a cut between the save of `calls.json` and that of `traffic.json`.

**Why PL3 no longer holds dispatch:**
- `new_order_id` already checks the last 50 ids. A repeat would need the same machines at the same second.
- A hold until NTP sync could stop orders for a whole shift. No sync was logged at all on 18 and 21 December, and on
  22 December the first came 65 minutes after boot.
- Ids that only go up close the gap with nothing for an operator to do.

**Outside the software (owner):**
- **UPS (D5, S10)** for the PC and the switch, on the feed the panel switch does not cut. 5 to 10 minutes is enough.
  After 1 minute on battery: `gvi-station` stops cleanly, then the PC shuts down. The BIOS must power on when mains
  returns, also when that happens during the shutdown. The module supply stays on until the LEDs are off.
- **Until then:** at the end of a shift, shut the PC down before switching the panel off.
- **Backup (S6)**, and a cloned spare SSD: the fix for the case where a power cut does destroy the disk.

**Floor test:** both AGVs at HOME and idle, then cut the power 10 times. Each time the station must come back alone with
its calls and holds. Then once with an AGV on a trip outside CLUSTER, with a person beside it.

PL1 to PL5 are worth doing even with a UPS: batteries age and cables get pulled.

## 4. Phase 2: platform hardening (mostly sudo, by a person, at a floor stop)

| # | Change | Effort |
|---|---|---|
| S1 | D3: `Unattended-Upgrade "0"` (or blacklist `mosquitto*`, `python3*`, `chromium`), `snap refresh --hold=forever chromium`, and a monthly patch window written into the runbook. Check `/etc/needrestart` so that it never restarts services on its own. | S |
| S2 | SSH: key-only (`PasswordAuthentication no` once a key is in `authorized_keys`). `ufw` allows 22 only on `br0` or from the admin hosts. Remove the `cups` snap (it listens on `0.0.0.0:631`). Record `sudo ufw status verbose` here. | S |
| S3 | Confirm that `ufw` limits 1883 to `.110` and `.120`, and that the `agv_field` passphrase is strong and known only to the AGVs. MQTT TLS is not planned; see section 7. | S |
| S4 | systemd sandboxing, checked with `systemd-analyze security gvi-station`: `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome=read-only`, `ReadWritePaths=` (the data dirs from P0.1), `PrivateTmp`, `ProtectKernelTunables/Modules`, `RestrictAddressFamilies=AF_UNIX AF_INET`, `IPAddressAllow=localhost 192.168.2.0/24`, `IPAddressDeny=any`. **Its own release, not H3's:** otherwise a failure from `ProtectSystem` or `ReadWritePaths` can't be told apart from one from `Type=notify`. No `MemoryMax`: an OOM kill would be a restart during traffic. | S |
| S5 | Kiosk: a managed Chromium policy with `URLAllowlist` set to `http://127.0.0.1:8080` and the local fallback page (U3), `URLBlocklist` set to `*`, and `DeveloperToolsAvailability=2`. D6: an `hmi` user later. | S |
| S6 | Backup: `scripts/backup.sh` (nightly, from a root cron job) to USB or the old Windows PC. It covers `config.json`, `state/`, `/etc/gvi-station/`, `/etc/mosquitto/gvi/`, the systemd units and drop-ins, the kiosk files, netplan and ufw rules, and a wheel of `paho-mqtt==2.1.0`. The runbook gets a one-page restore. | S-M |
| S7 | Retention: delete `state-*.jsonl` older than D8 days at the day switch (in `AppLog`, so no cron is needed). Make the replay and report tools skip NUL lines. | S |
| S8 | D4: write down why the AGVs are NATed and what may pass through. If they only need it for updates or Claude Code, enable it per session instead of permanently. | S |
| S9 | HTTP: refuse to start with a non-loopback `host` while calling is on. Alternatively, apply the `/add` loopback check to every POST route. Today `/force` relies on the bind address alone. | S |
| S10 | D5: a UPS, with NUT or the vendor daemon running `systemctl stop gvi-station` (which switches the LEDs off) on low battery. Separately, ask the module vendor whether the CK-TP5163 can drop its outputs on loss of communication. If it can, set that up. | M (hardware) |
| S11 | Ubuntu 22.04 standard support ends 2027-04. Decide on Ubuntu Pro ESM (free for a few machines) or plan an upgrade to 24.04 as its own project. | Note |

## 5. Phase 3: operators (page-only releases, each rolled back by symlink)

| # | Change | Evidence | Effort |
|---|---|---|---|
| U1 | **Banner buttons say what they do.** A send-stopped banner gets "Coba kirim lagi", with a confirm, because it moves the AGV. An abort banner gets "Sudah dipulihkan". Show `raised_at`. Style banners (need a person) differently from alerts (information). | `index.html:502-503`, `core.py:699` | S |
| U2 | **Errors in Indonesian, next to the panel that was used, and cleared after a timeout.** Map server error codes to text. Today English refusals all land in `#post-note` in the queue panel. | `traffic.py:505`, `core.py:464,476`, `app.py:150`, `index.html:490-495` | S |
| U3 | **The kiosk never shows a black or "can't be reached" screen.** Add a local `file://` waiting page ("Stasiun belum berjalan…") that polls and redirects, and use it on every Chromium relaunch. | `deploy/hmi-kiosk.sh:26-36` | S |
| U4 | **Each hold tells the operator what to check and which button to press** (Z1 ended early, release unconfirmed, revoking, conflict, and the new H1 `restarted` and H4 holds). Replace the native `confirm()` with a touch-sized dialog that names the AGV and the zone. | `index.html:817,870-876` | M |
| U5 | **One language, readable from a distance.** Translate the remaining English: "DIO Monitor", "Last known", "IO view", "MQTT off", "LED_MISMATCH", "WRITER_STOPPED", "NO SERVER", "ONLINE, AUTOMATIC". Buttons go from 40px to about 56px, with space between **Kirim sekarang** and **Batal**. Put `:hover` under `@media (hover:hover)`, so a tapped button doesn't stay inverted. Machine tiles go above 14px. The DIO grid starts collapsed when calling is on. | `index.html:134,138,155,243,269,454,470,481,834,1076` | S |
| U6 | **A health line in the footer:** broker, AGV1 and AGV2 (link age), modules n/15, saves OK, disk, and `restart_safe` (P0.2). Green when everything is normal. Otherwise it names the first problem. | new | S |
| U7 | D7: **Tambah panggilan** on the kiosk only (`/api/calls/add` is already loopback-only), with a machine and type grid and a confirm. | `app.py:131-133` | M |

## 6. Phase 4: maintainers

| # | Change | Effort |
|---|---|---|
| M1 | `python3 app.py --check [config]`: parse everything (the engine config, the calling block, the approval-file coverage, readable credentials, the H8 boot checks), print a clear message, and exit 0 or 1. Used by `start-station.sh --check-only`, by `ExecStartPre=` and by `deploy.sh`. Wrap the raw `KeyError` and `ValueError` from `engine.load_config` so they name the module. | S |
| M2 | `tools/status.py` (read-only, over `/api/state` and `systemctl`): core alive, service, AGVs (link, mode, free reasons, voltage), modules, queue, banners, traffic, disk, and the last 20 `banner_raised` and `call_aborted` events. | S |
| M3 | `tools/timeline.py`: for each call, press → formed → sent → accepted → states → closed or aborted, with the traffic events in between. Also a `--day` summary: trips closed, aborted and requeued, operator actions, and link-loss minutes per AGV. The logs show 16 `call_aborted` against 36 `order_accepted`. This tool shows how much of that was testing and where the real downtime is. | M |
| M4 | **`docs/RUNBOOK.md`**, with an Indonesian part for operators. Cover: an AGV offline; a module offline; a black screen or "SERVER TIDAK TERHUBUNG"; a trip abort; "ditolak AGV"; when to use Bebaskan Z1, Cabut izin and Paksa bebaskan; a safe restart and deploy (P0.2); which tools need the station stopped; swapping a DIO module; backup and restore (S6); the monthly patch window (S1). Link it from the top of the README and from the dead-screen text. | M |
| M5 | **Bring the docs up to date.** Wrong today: the README says one AGV, "AGV side not built", "all off as shipped", "no internet for the AGVs", AGV 2 "Planned", and "has not run on real modules". The status lines in CODING-PLAN, BTU-LAP, BTU1-8 and MRU-PAIR are also stale. Split the README into "Current state (date)" and "History". Add `docs/plans/INDEX.md` with a status per plan. | S |
| M6 | **Deferred** (advisor: a rewrite of 29 tools that write outputs is not worth its risk now). Do it later, if at all. **One hardware tool.** Replace the ~29 scripts in `tools/` with `tools/station_tool.py buttons {log,check} \| leds {on,walk} --group BTU1-8\|…\|all \| --machines …`. The groups come from `station/config.py`. Each mode says up front whether the station must be stopped and whether it writes outputs. Keep the old names as thin wrappers for one release, then delete them along with their duplicate tests. | M |
| M7 | **Tests:** move the checks of live floor settings (`test_btu_laps.py:194-199`, `test_config_station.py:209-224`) into `test_floor_config.py`, so that changing `pair_wait_s` on the floor isn't mistaken for a regression. Add the H2 fuzz test and the P0.3 replay test. | S |
| M8 | **Repo tidy-up:** stop tracking `runlogs-18nov/` (54 MB; archive it outside the repo). Delete `draft-cfg.json` (wrong schema) and `_obsolete-code/do_on.py` (it switches real outputs). Archive the Windows launchers once the handover is closed. Ignore newly generated `reports/`. | S |

## 7. Considered and not planned

- **MQTT TLS with per-AGV certificates.** The AGV passwords cross the AP in plain text, but the ACL limits a stolen
  password to that AGV's own `state` and `connection` topics, and the station's password never goes over the air.
  Revisit if the AP is ever shared with other devices.
- **Moving machine names, LED channels and groups from `station/config.py` into `config.json`.** Large, and touches
  tested code. The runbook says plainly that adding a machine needs a developer.
- **A login on the web page.** The page is loopback-only (S9 keeps it that way), and the kiosk is the only client.
- **Exception handling per event in the core.** See ground rule 4. H2 and H3 cover the need.
- **Pruning the per-order dicts** (`queued_since`, `last_send`, `last_cancel_send`, `refusal_seen`, and
  `traffic.finished_at` and `leaving_since`). They grow by a few KB a day, and pruning them touches tested timing
  state.
- **`MemoryMax` on the unit.** See S4.

## 8. Rollout and verification

- **When:** only when both AGVs are idle at HOME, CLUSTER is free, Z1 is clear (`deploy.sh` checks this), and at a
  shift boundary.
- **Order:**
  1. M1 (P0.2 needs it).
  2. Phase 0.
  3. H1.
  4. H2 with the fuzz test.
  5. H9.
  6. H5.
  7. H4.
  8. H3, with the D1 and D2 unit changes.
  9. H6, H7, H10 and H8.
  10. Phase 2, at floor stops. S4 is its own release.
  11. Phase 3 page releases.
  12. The rest of Phase 4, any time. It doesn't touch the running station.
- **Each Phase 1 release:**
  - the new failing test passes;
  - the whole `pytest` run passes;
  - the replay check (P0.3) shows only the intended differences.
- **After each safety-relevant release:** a short floor check. Run the joint probe T1, T2 and T6, then restart the
  station while an AGV is leaving HOME with no trolley (this proves H1), and run `kill -9` on the station with both
  AGVs at HOME (this proves the H3 restart).
- **Watch for a week afterwards:**
  - Z1-held time;
  - operator traffic actions per day;
  - `core_died`, `writer_stopped` and `restart`.

  M3 reports all three. A jump in operator actions means a fail-closed change is too strict, so look at it before
  the next release.
- **Rollback:** `scripts/rollback.sh`. `state/` stays readable by the previous release (ground rule 7).

## 9. Done when

- The service runs from `/opt/gvi-station/current`, and a deploy refuses while traffic is live.
- H1 to H10 are in, each with its test. The replay check passes, and a week on the floor shows no rise in operator
  holds.
- A killed core, a hung core and a filled disk each end in a systemd restart, never a zombie.
- Unattended upgrades are off, SSH is key-only on `br0`, the unit scores "OK" or better in `systemd-analyze security`,
  and a backup from last night exists.
- An operator can handle every banner and hold from the screen and the runbook, without a terminal.
- The README and plan status lines describe the station as it is.
