# BTU1-8 and STU1-6: station plan

Status (2026-11-14): **wired and in `config.json`, never served.** BTU1-8 and STU1-6 are AGV-02's row 3, STU k facing
BTU k (plan section 18). No order can name them until contract v1.5 gives AGV-02's nodes, and their road and release
points are not mapped yet. STU7-10 (the MRU-like line) have no module channels yet.

## I/O (owner's sheet, 2026-11-14)

Laid out exactly as BTU9-16 on .41, .42 and .43:

| Module | DI 0 to 5 | DI 8 to D | DI 10 to 15 | DI 18 to 1D |
|---|---|---|---|---|
| `192.168.2.31` (32 DI) | BTU1 | BTU2 | BTU3 | BTU4 |
| `192.168.2.32` (32 DI) | BTU5 | BTU6 | BTU7 | BTU8 |

Each BTU's six inputs are A B C E F G, in that order.

| `192.168.2.33` (16 DI unused, 12 DO) | DO0 | DO1 | DO2 | DO3 | DO6 | DO7 | DO8 | DO9 |
|---|---|---|---|---|---|---|---|---|
| LED ("PL") | BTU1 | BTU2 | BTU5 | BTU6 | BTU3 | BTU4 | BTU7 | BTU8 |

DO4, DO5, DOA and DOB are unused. The sheet's picture heads both 32 DI tables ".2.32"; the owner's message says the
first is .31, and that is what `config.json` uses. All three modules answered a read on 2026-11-14, with no input on.

## STU1-6 I/O (owner's sheet, 2026-11-14)

| Module | DI 0 to 5 | DI 8 to D | DI 10 to 15 | DI 18 to 1D |
|---|---|---|---|---|
| `192.168.2.21` (32 DI) | STU1 | STU2 | STU3 | STU4 |
| `192.168.2.22` (16 DI, 12 DO) | STU5 | STU6 | | |

| `192.168.2.22` outputs | DO0 | DO1 | DO2 | DO6 | DO7 | DO8 |
|---|---|---|---|---|---|---|
| LED ("PL") | STU1 | STU2 | STU3 | STU4 | STU5 | STU6 |

**Corrected 2026-12-23 (owner):** the LEDs are wired one output higher than this sheet: DO1, DO2, DO3, DO7, DO8, DO9. DO0 is empty.

- **Button letters are assumed.** The sheet gives each STU six inputs with no letters. They are taken as A B C E F G
  in input order, as on every BTU. The walk will show a mismatch.
- Both modules answered a read on 2026-11-14, with no input on.
- **Tools:** `tools/stu1_6_button_log.py` and `tools/stu1_6_button_check.py`, which are the BTU9-16 walk with an
  explicit layout (`use_layout`: STU5-6 sit on a 16 DI module). Also `tools/stu1_6_leds_on.py` and
  `tools/stu1_6_leds_walk.py`.
- **Config and core:** the same rules and behaviour as BTU1-8 below (`station/config.py` `NOT_YET_SERVED`).
- **Tests:** `tools/tests/test_stu1_6.py`.
- **LED writes: not approved.** That would be DIO-WRITE-6: DO0 to DO2 and DO6 to DO8 on `192.168.2.22`.

## Built (2026-11-14)

- **Tools**, the BTU9-16 ones with this row (`use_bank`):
  - `tools/btu1_8_button_log.py`: the button walk, station stopped. Read only. CONFIG mode checks `config.json`.
  - `tools/btu1_8_button_check.py`: the same walk through the running station's `/api/state`.
  - `tools/btu1_8_leds_on.py`: all eight LEDs on until Ctrl+C, then off. Writes outputs.
  - `tools/btu1_8_leds_walk.py`: one LED at a time, BTU1 to BTU8 and back, 1 s each. Writes outputs.
  - Both LED tools refuse while the station runs, and running one is the approval for its writes.
- **Config** (`station/config.py` `BTU1_8`, `BTU1_8_LED_CHANNELS`): all 48 buttons and 8 LEDs, or none; LEDs need
  their buttons; each LED only on its sheet output. They need neither BTU9-16 nor BTU17-24. With the LEDs in the
  config, BTU1-8 are on the screen. With two AGVs, no `machines` list may name them yet.
- **Core:** a press is logged (`press`, `press_not_served`) and the machine's tile says "press seen, no call made.
  BTU1-8 have no AGV route yet". No call, so the station only ever holds their LEDs off.
- **Tests:** `tools/tests/test_btu1_8.py`.

## Not done

- **LED writes from the station: not approved.** `state/dio_write_approved.json` does not cover `.33`, so the station
  logs `led_writes_not_approved` for it and leaves its outputs alone. The buttons work without it. Approving would be
  DIO-WRITE-5: DO0 to DO3 and DO6 to DO9 on `192.168.2.33`.
- **Button walk:** `python3.11 tools/btu1_8_button_log.py` with the station stopped, then the LED walk.
- **Calls:** contract v1.5 (AGV-02 nodes and order shapes), then a `btu1_8_calls` switch like `btu9_16_calls`, and
  `agv2`'s `machines`.
