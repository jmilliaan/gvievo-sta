# Cancel by buttons (C+F hold): station plan

Status (2026-11-12): plan only, nothing built.

## Owner request (2026-11-12)

Holding buttons C and F of a machine together for more than 1 s cancels that machine's call. It works only while the
machine's LED still blinks and the AGV has not left home.

## What changes for the operator

- **To cancel:** hold C and F together, about 1 s. No other button may be pressed. The LED goes off when the call is
  cancelled. Release both buttons. Releasing makes no new call.
- **Solid LED, or AGV already moving:** nothing happens and the trip carries on. The screen says
  "MRU3: too late to cancel".
- **Nothing to cancel:** if the machine has no call, nothing happens.
- **On the screen:** the machine's note shows the result for 30 s ("cancelled by buttons", "cancelling...", "too
  late to cancel", "nothing to cancel"). The "two buttons pressed, press one" note no longer shows for a C+F pair.

## When it works

A blinking LED means the call is `QUEUED` (rows 1 and 4) or `TO_PICKUP` (row 12, "accepted, horn or driving to ATT").
"Not departed" cuts row 12 down to the horn at home.

| Call state when the hold completes | Result |
|---|---|
| `QUEUED`, no order sent (waiting for the AGV, for a pair, or stopped) | `CANCELLED` at once, nothing sent. Same as the screen's Cancel |
| `QUEUED`, order sent and not yet seen | `cancelling`, existing contract section 9 path. The AGV decides |
| `TO_PICKUP`, latest state shows the order at home (`lastNodeSequenceId` 0, `driving` false), or no fresh state | `cancelling`, and `cancelOrder` is sent. The AGV decides: horn still running gives `FINISHED` and the call is cancelled; already moving gives `CANCEL_REFUSED` and the trip carries on with "too late to cancel" |
| `TO_PICKUP`, fresh state shows it has left (`driving` true or `lastNodeSequenceId` above 0) | Too late. Nothing sent |
| Any later state (LED solid or off) | Too late. Nothing sent |
| Already `cancelling` | Nothing more. The note shows "cancelling..." |
| Adopted call | Not cancelled: the station did not send it. "Cancel on the AGV screen" |
| No open call, or a BTU machine | "Nothing to cancel" |

The AGV's refusal stays the real guard: the station's departed check only saves a message the AGV would refuse.
Nothing about AGV behaviour changes, because its `cancelOrder` rule already matches this (section 9: in the warning,
`FINISHED`; moving, `CANCEL_REFUSED`).

**Timing in practice:** once the AGV accepts, the horn lasts about 2 s, so the 1 s hold plus the trip through MQTT
leaves little time. The gesture is mainly useful while the call waits: for the AGV, or for a pair partner.

## Press detection (`station/presses.py`)

New event `CancelHold(machine, t_start, held_s)`. Per machine with both a C and an F channel:

- **Counts as held:** C and F are both `HELD` or `BLOCKED` with a seen rise, and the machine's other four channels are
  `IDLE`. Using channel states, not raw samples, means a one-sample bounce doesn't reset the timer.
- **Seen rise:** a new per-channel flag `edge`. It's set on `IDLE` to `RISING`, kept when the ambiguity rule blocks
  the channel, and cleared on `IDLE`, `UNKNOWN` and start-up. A button that was already on at start-up or when the
  module came back can't take part, the same as for a press today.
- **Firing:** the timer starts when the hold condition first holds. Once it reaches `cancel_hold_s` (1.0), it fires
  once. It re-arms only after both C and F are back to `IDLE`. Another button going on, or C or F going off, resets the
  timer.
- **Effect on presses:** none. The existing ambiguity rule already blocks both channels when the second one confirms,
  so letting go makes no press.
- **Module offline:** clears all hold timers.

At 0.1 s polling, the hold fires between 1.0 and about 1.15 s after both are on.

**Staggered landing.** People won't press both within one poll. If C confirms before F lands, C is a normal press:
- With an open call, that press is ignored, as today.
- With no open call, it makes a new call, and the hold then cancels it, so the net result is no call. Decision C1
  below.

## Station core (`station/core.py`, `station/calls.py`)

- `_on_event` handles `CancelHold` with the table above. It logs `cancel_hold` with machine, seq, state before and
  result. Successful cancels go through the existing path, adding `by="buttons"` to `cancel_requested` and
  `call_cancelled`. An Ambiguous of exactly C+F logs as today, but sets no "press one" note.
- `CallList.request_cancel(seq, departing_ok=False)`: the buttons pass `True`, which also allows `TO_PICKUP`. The
  screen keeps `QUEUED` only (decision C2).

**Fix for pairs, which the screen cancel needs too.** Today `request_cancel` clears the partner call's `order_id` the
moment cancel is asked. If the AGV then refuses ("too late"), the trip carries on while the partner has been cut
loose from it:
- Its LED keeps blinking.
- The AGV doesn't stop at its machine for it in the station's records.
- After the trip it is sent again.

With the button cancel during the horn, this race becomes likely. The change:
- `request_cancel` marks **every call of the order** `cancelling`. New saved field `cancel_asked` is true only on the
  call whose machine asked.
- `_cancel_step` runs per call on the same state, as today, and reads the same result:
  - **`FINISHED`, `NO_ORDER_TO_CANCEL`, or never seen in 6 s:** the asking call becomes `CANCELLED`. The partner goes
    back to `QUEUED` with no order and its press time kept, so it waits again or pairs again.
  - **`CANCEL_REFUSED`:** both stop `cancelling` and return to their real row.
  - **Row 3, 4 or 5:** unchanged, both together.
- Marking both calls also stops the partner from running the mapping table on the cancelled order's empty state. That
  would hit row 5 and raise a false "trip aborted" banner.
- `test_cancelling_one_call_before_it_is_seen_frees_its_partner` changes: the partner is freed when the cancel
  concludes, not at the request. Dispatch holds back while `cancelling` anyway (`CANCEL_PENDING`), so freeing early
  gained nothing.

## Config

`calling.press.cancel_hold_s`, required, 1.0. Setting it to 0 switches the gesture off. It must be above `min_on_s`
and below `held_warn_s`. The C and F channels are fixed in code, not config.

## Docs and contract

- **`CODING-PLAN.md`:**
  - 5.4: C+F exception to the ambiguity note.
  - New 5.8: cancel hold.
  - 6.4: allowed states per source.
  - 14.4: the screen is unchanged.
- **Contract section 9:** currently says "Calls are cancelled from the screen only while QUEUED". Add: "or by holding
  C+F at the machine, while QUEUED or TO_PICKUP before departure", plus the pair rule above. This is text only, with
  no AGV code change. Because the two copies are compared (`test_the_contract_here_equals_the_agv_plan`), it goes out
  as v1.3 with a patch file for the AGV, as v1.2 did.
- **`README.md`:** an operator line, "Hold C and F 1 s to cancel while the LED blinks". The same text goes on the
  label at the buttons.

## Tests

**Presses (pure):**
- Held 1.0 s gives exactly one `CancelHold`.
- Held 0.9 s gives none.
- C+F plus a third button gives none.
- A third button during the hold resets the timer.
- One off-sample bounce on F doesn't reset the timer.
- C on at start-up, then F pressed: none.
- Module offline mid-hold: none.
- Still held after firing: no second hold. After releasing both: re-armed.
- Releasing makes no `Press`.
- C confirms, then F lands 0.3 s later: one `Press(C)`, then `CancelHold` 1 s after F.
- `cancel_hold_s` 0: never fires.

**Core:**
- Each row of the "When it works" table, including:
  - with `send_orders` false;
  - `TO_PICKUP` cancelled in the horn through the fake AGV (`FINISHED`, LED off);
  - `TO_PICKUP` refused by the AGV (state restored, note shown);
  - departed: no `cancelOrder` published.

**Pairs:**
- Cancel one call while `QUEUED` and sent: the partner waits again only after the result.
- Cancel refused in `TO_PICKUP`: both keep the order and carry on.
- Cancel `FINISHED`: no "aborted" banner, and the partner is `QUEUED` with no order.
- Restart while a pair is `cancelling`.

**Screen:** a `TO_PICKUP` row while `cancelling` shows "cancelling..." and no button.

**Config:** the new key is required, and its bounds are checked.

## Rollout

1. Build and run the full test suite.
2. Restart the station on the new code, which needs the owner.
3. Site test with no trolley:
   - Press MRU3 B and hold C+F while it waits. Expect the LED off, `cancel_hold` result `cancelled` in
     `logs/station.log`, and no order sent.
   - Hold C+F while the AGV is in its horn. Expect `cancelled` or `too late`, depending on timing.
   - Hold C+F after it leaves. Expect `too late` and nothing sent.
4. Read `press_samples` for how far apart people's C and F land in practice.

## Decisions for the owner

| # | Question | Recommendation |
|---|---|---|
| C1 | C+F held on a machine with **no** call, where C landed first and made one: cancel that new call too? | Yes. Net result is no call. If the AGV is free and pairing is off, the order may already be sent, and it is then stopped in the horn by `cancelOrder` |
| C2 | Should the screen's [Cancel] also work in `TO_PICKUP` before departure? | No. The confirm dialog takes longer than the horn |
| C3 | A distinct LED signal for "too late" (for example 3 quick flashes)? | No. The relay rating is still unchecked (contract item 4), and the LED staying on already says the call is live |
