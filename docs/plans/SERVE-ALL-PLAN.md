# One AGV serves every machine (owner, 2026-12-31)

When one AGV is down, the other serves all 38 machines. It is switched on the station screen, and nothing is done at the
AGV that is down. Contract v1.6 section 15.

**Screen: Teknisi, Layanan.** `Normal`, `AGV1 semua mesin`, `AGV2 semua mesin`, each with one confirmation. A blue line on
every tab says so for as long as it lasts. The choice is saved in `calls.json` and survives a restart.

**Which AGV may be chosen:** `can_serve_all` of the AGV in `config.json`. Both are on. `agv1` needs its own
update first (`gvievo-main`, all four `tape_loc.site_groups`): without it, it refuses ROW3 and STU orders. It has not driven
ROW3 and STU7-10 before, so its first runs there are supervised.

## What happens at the switch

| The other AGV | Its calls | Z1 and CLUSTER |
|---|---|---|
| In contact, on a trip | It finishes the trip. Only waiting calls move | As always, until the trip ends |
| In contact, no trip | Waiting calls move | Let go at once |
| Silent for more than 60 s | Waiting calls move. Trips under way end as Aborted, and the machine presses again | Let go at once |
| Silent for less, or starting | Calls with no order yet move | Kept: it may be driving behind a Wi-Fi gap (contract 13.8) |

- What cannot be let go yet stays on the Layanan tab. `Lepaskan AGVn` appears there once it can.
- The station never does this by itself later: a person confirms each time that the AGV is out of the way.
- An order sent and not shown yet moves after 6 s without it, so the same trip never runs on both AGVs.
- An AGV that comes back on its old trip is followed again as an adopted call. A CLUSTER grant it still has is REVOKED.

**Older software.** An older station ignores `serve_all` in `calls.json`, but refuses `can_serve_all` in `config.json`:
roll both back together (`git checkout` does).

Checks before and after going live, for the agent on the station PC: `SERVE-ALL-CHECKS.md`.

Code: `Station._serve_command`, `_presence`, `_release_off`, `_move_calls` in `station/core.py`, and
`Traffic.release_absent` in `station/traffic.py`. Tests: `tools/tests/test_serve_all.py`.
