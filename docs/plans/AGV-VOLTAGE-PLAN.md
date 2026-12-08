# AGV supply voltage on the station screen

Owner request, 2026-12-03: show each AGV's drive voltage on the station screen, at the right-hand end of the
"Lalu lintas HOME" box: AGV1 first, then AGV2. AGV-1 implements its side first. AGV-2 copies AGV-1's
pattern only after AGV-1 is done and working.

## What the voltage is

The voltage is the drive bus voltage, not a battery state. Neither AGV has a battery gauge. Each drive already
polls its main supply (CANopen 40A4h, 0.1 V) at about 1 Hz in drive_node's monitor. On 2026-12-03 at 08:38 both
AGVs read about 49 V.

| AGV | Left | Right |
|---|---|---|
| AGV-1 (idle) | 49.1 V | 48.9 V |
| AGV-2 (enabled, not moving) | 49.2 V | 48.8–48.9 V |

The AGV profiles warn below 48.0 V. Below 46.0 V the AGV refuses a new run; 46.0 V is still a placeholder value.

## Contract change (v1.6, section 5, `powerSupply` row)

This uses VDA5050's existing optional field `powerSupply.batteryVoltage`, so the topic and schema stay the same.

| Field | Value |
|---|---|
| `stateOfCharge`, `charging` | Unchanged: placeholders, `0` and `false`. The station never shows them. |
| `batteryVoltage` | The lower of the two drives' main-supply readings (40A4h), in volts, rounded to 0.1 V. It comes from drive_node's existing monitor poll; no extra CAN traffic. Leave the key out when no reading newer than 10 s exists (drive_node down, CAN down, a drive not answering). Never send 0 or a stale value. |
| Publishing | `batteryVoltage` rides on the normal state messages (at least 1 Hz). A change in it alone must **not** trigger the 200 ms publish rule, because 0.1 V jitter would flood the link. |
| Use | Display only. The station never decides anything from it. Dispatch, the free check and the traffic rules stay as they are. |

AGV-1's report, 2026-12-03. The 10 s age applies to drive_node's `/drives/status` message, not to the reading
itself. 40A4h is 1 of 22 monitor slots, and `DriveStatus` carries no read time. So the voltage shown is up to
about 6 s old when the AGV is still, and up to about 22 s old while it moves. It is always the latest real reading,
never 0. A strict 10 s limit would need a read time added to `DriveStatus` (an amr_interfaces change plus a colcon
build). Since the voltage is display only, the recommendation is to accept the looser limit. The key also drops when
the link is disarmed or a drive reads NaN.

An AGV that doesn't send the key still conforms. The station shows "tegangan tidak dikirim" for it, so AGV-2 keeps
working unchanged until its turn.

## Station side

1. **`station/core.py` `_agv_row`.** Add `supply_v`. It is `powerSupply.batteryVoltage` when all of these hold:
   - the link is `fresh`;
   - the value is a finite number;
   - the value is greater than 0 and less than 100.

   Otherwise `supply_v` is `None`. Add `supply_reason` to say why it is missing: `"absent"` when the AGV doesn't
   send it, `"link"` when the link isn't fresh, or `"bad"` when the value is unusable. A stale reading is never
   shown as current, which is the same rule as section 14.3's "stale is never normal".
2. **Thresholds in `config.json`.**
   - Add `"agv_supply": {"warn_low_v": 48.0, "trip_low_v": 46.0}` for screen colour only.
   - These values mirror `monitor.bus_v_warn_low` and `monitor.bus_v_trip_low` in `profiles/agv-0x.json`. A
     comment says so, and that they must be changed together.
   - The snapshot carries them as `supply_limits`.
3. **`web/index.html`.**
   - The first line of the traffic box becomes a flex header. The title stays on the left, and a new
     `.traffic-power` group sits on the right (`margin-left: auto`), with one chip per AGV in `data.agvs` order.
   - The chip text and colour:

     | Condition | Chip | Colour |
     |---|---|---|
     | `supply_v >= warn_low_v` | `AGV1 49.1 V` | ok |
     | `trip_low_v <= supply_v < warn_low_v` | `AGV1 47.6 V rendah` | warn |
     | `supply_v < trip_low_v` | `AGV1 45.8 V: charge, tidak bisa start` | bad |
     | `supply_reason` is `link` | `AGV1 -- V` | bad |
     | `supply_reason` is `absent` | `AGV1 -- V` | grey, with a small "tidak dikirim" note |

   - The voltage sags under load, so a reading below 48.0 V during a run is normal. The amber and red colours
     apply only while `driving` is false. While the AGV drives, the chip shows the number in a neutral colour
     with "jalan".
   - The chips are rebuilt in their own `ifChanged("power", ...)`. A 0.1 V change then never rebuilds the
     cluster row, so its floor buttons don't move under a finger.
   - The box is hidden when fewer than 2 AGVs are configured and nothing is busy. That rule stays; with 2 AGVs
     the box always shows. `showDead` hides the chips along with the rest.
4. **Tests.**
   - **`test_core` or `test_dispatch`:** `supply_v` is set for a fresh state carrying the key, and `None` with the
     right reason when:
     - the key is absent;
     - the link is stale or down;
     - the value is 0, negative, NaN or a string.

     Dispatch and the free check are unchanged whatever the voltage is.
   - **`test_screen`:** add cases for a normal, low, trip, link-down and absent voltage, checking the chip text and
     tone and that AGV1 comes before AGV2.
   - **`test_power_supply_never_displayed`:** narrow it so it still bans `stateOfCharge`, "charge" percentages and
     a charging state, while voltage is allowed.
   - **`fake_agv.py`:** gains an optional `batteryVoltage`.
5. **Docs.**
   - In CODING-PLAN, update the three places that say `powerSupply` is never shown: lines about 633, 1264 and
     2332.
   - Add an amendment note to `docs/agv/agv-reply-contract-v1.6.md`.

## Status, 2026-12-03

- **AGV-1:** live since 09:05:47 WIB, after the owner's restart. The station's state log shows `batteryVoltage`
  48.9 at the normal 1 s rate.
- **Station:** built and tested (`tools/tests/test_agv_supply.py`, 4 new cases in `test_screen.py`). It goes live with
  a station restart; the owner chooses when.
- Differences from the plan above:
  - the red chip reads "isi baterai, tidak bisa start";
  - the bad-value chip reads "-- V (nilai salah)";
  - the AGV-not-sending chip is neutral, "-- V (tidak dikirim)";
  - `test_power_supply_never_displayed` stays as it is: the page never reads `powerSupply` itself, because the core
    maps the voltage to `supply_v`.
- **AGV-2:** spec and AGV-1's build sent 2026-12-03, after AGV-1 was confirmed working. Waiting for its report.

## Order

1. AGV-1 prepares its side and reports the final field semantics.
2. The station side is built against that report and tested with the fake AGV.
3. The owner chooses when to restart each service.
4. On the floor, AGV-1's chip reads within 0.2 V of its drive_node `/drives/status` and goes to `--` when its
   link is pulled.
5. Only after that is the same spec sent to AGV-2.
