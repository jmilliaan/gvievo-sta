# One AGV serves every machine: checks on the station (for Claude on the station PC)

Written 2026-12-31 on the Windows laptop, with fake AGVs only. How it works: `SERVE-ALL-PLAN.md`. The AGVs' own list is
`manuals/serve-all-vehicle-checks.md` in `gvievo-01`. `CLAUDE.md` here applies: restarts and commits are the owner's.

**Order: AGV-2 is updated first, then this station, then (later) AGV-1.** With the station first, AGV-2 refuses the MRU
and BTU9-24 orders, and a red banner says so.

Report only what you saw. A pass with a fake AGV is not a floor test.

## 1. Before going live (the station keeps running)

No AGV may be driving or have an order while tests run (`curl -s http://127.0.0.1:8080/api/state`). Work in a copy:

```
cd ~/gvievo-sta && git status --short && git log --oneline -1    # local changes: stop and ask
git fetch origin && git worktree add --detach ~/serve-all-check origin/contract-v1.6 && cd ~/serve-all-check
T="nice -n 19 ionice -c3 python3 -m pytest -q"
```

| # | Run | Proves |
|---|---|---|
| 1 | `$T tools/tests/test_serve_all.py` (32 tests) | The switch: calls move or close, Z1 and CLUSTER are let go only when safe, restart, back to Normal |
| 2 | `$T tools/tests/test_api.py tools/tests/test_screen.py tools/tests/test_kiosk_fit.py` | The button's request, the texts, and that every tab fits 1024 x 768 |
| 3 | `$T` (all, about 5 minutes) | Nothing else broke: traffic, orders, restart recovery |

On the laptop three tests failed with and without this change, for reasons of Windows. Here every failure counts.

## 2. Go live (the owner restarts; no AGV on a trip)

```
cd ~/gvievo-sta && git pull --ff-only && python3 app.py --check      # no ERROR line
sudo systemctl restart gvi-station                                   # the owner's
```

The page changes at the pull, the rest at the restart, so do them together. `Layanan` stays hidden until the restart.

## 3. Checks on the screen (nothing moves: both AGVs at home, no calls waiting, Jeda order on)

| # | Do | Expect |
|---|---|---|
| 1 | Teknisi, Layanan | `Normal` is AKTIF. `AGV1 semua mesin` is open too. Use it only once AGV-1 has its own update |
| 2 | `AGV2 semua mesin`, then cancel the question | Nothing changes |
| 3 | The same, confirm | AKTIF, and a blue line on every tab. `serving` in `/api/state` says `"serve_all": "agv2"` |
| 4 | With AGV-1 on and at home | "AGV1 tidak melayani dan tidak menghalangi" |
| 5 | The owner restarts `gvi-station` | Still AGV2: the choice is saved |
| 6 | Press one MRU button | The call waits in the queue, held by Jeda order. Cancel it |
| 7 | `Normal`, confirm. Then Lanjutkan order | The blue line is gone, and each AGV has its own machines |

Then the floor runs, section 3 of the AGV's list. With AGV-1 off for more than 60 s, also check that its calls close, that
the banner says the machine must press again, and that nothing of it holds Z1 or CLUSTER.

The log has `serving`, `call_moved` and `call_aborted` for each switch.

## 4. AGV-1

This version has the unlock for `AGV1 semua mesin`: `can_serve_all` in `config.json`, from the branch `serve-all-agv1`.
Take it only after AGV-1 runs its own update and its map check says `OK: every machine`:

```
cd ~/gvievo-sta && git pull --ff-only origin serve-all-agv1 && python3 app.py --check
```

The owner restarts. Check 1 of section 3 then shows both AGV buttons open. AGV-1 has never driven ROW3 and STU7-10: its
first runs are supervised.

## 5. Going back

Set `Normal` first. Then `git checkout --detach 73bdbc3` (code and config together: the old code refuses `can_serve_all`)
and the owner restarts. `git checkout contract-v1.6` returns. Clean up: `git worktree remove ~/serve-all-check`.
