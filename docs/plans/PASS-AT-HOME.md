# Leaving ATT past an AGV parked at HOME (owner, 2026-12-10)

If one AGV is parked at HOME, with its trolleys confirmed off or not, the other may leave ATT without waiting. This is a
station-side exception to contract v1.6 section 13.4 rule 3 ("never granted to two AGVs"). The contract text itself is
unchanged: it is a copy that must match the AGVs' one.

- It applies only to the request of an AGV standing at ATT with ATT `RUNNING`. A home-bound AGV still waits for the
  confirmation: it drives the bay lanes where the parked train stands.
- The parked AGV must be in contact, `AUTOMATIC`, stopped at its own HOME, with its trip Closed and no `NOT_AT_HOME`.
- While the other goes out, it is the holder. When it releases, CLUSTER goes back to the parked AGV, until its
  operator confirms. `traffic.json` saves this under `parked`.
- Code: `Traffic._may_pass` in `station/traffic.py`. Tests: `tools/tests/test_pass_at_home.py`.
