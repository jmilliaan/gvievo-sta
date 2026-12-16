# Add orders from the station panel (plan)

Written 2026-12-16. **Status: built 2026-12-16.** The owner said yes to the recommendations A1-A4. The tab
stays hidden until the station runs the new code, so the page can be saved before the restart.

## 1. Aim

Someone at the kiosk can make a call for any machine without its button, for example when a button or its module is
broken. Today that takes a terminal (`tools/add_call.py`).

A call made here **is a real call**: the AGV goes to the machine. It joins the back of the queue and gets the same
checks, the same wait for a second machine and the same LED as a button press. The page never sends an order itself
and never jumps the queue.

## 2. What exists already

- `POST /api/calls/add` with `{"machine": "BTU13", "type": "A"}`. It is taken only from the station PC, and the kiosk
  is on that PC, so it works for the page as it is.
- The station refuses a machine that has an open call, is switched off in the config, or has no AGV.
- The wait for a second machine applies by itself:

| Group | Machines | AGV | Wait |
|---|---|---|---|
| MRU | MRU1-4 | agv1 | 5 min |
| BTU | BTU9-24 | agv1 | 4 min |
| ROW3 | BTU1-8, STU1-6 | agv2 | 4 min |
| STU | STU7-10 | agv2 | 5 min |

## 3. The page

A new technician tab, **Order**, first behind **Teknisi**. Operasi doesn't change.

```
 Operasi   Lalu lintas                                        Teknisi
 [Order]   Status   Mesin   IO   Riwayat   PC
+-- Pilih mesin -----------------------------+-- Order baru --------+
| MRU       [1] [2] [3] [4]                  |  BTU13               |
| BTU 1-8   [1] [2] [3] [4] [5] [6] [7] [8]  |  Type trolley        |
| BTU 9-16  [9] [10] ...              [16]   |  [A] [B] [C]         |
| BTU 17-24 [17] [18] ...             [24]   |  [E] [F] [G]         |
| STU 1-6   [1] [2] [3] [4] [5] [6]          |  Jalan bersama BTU20 |
| STU 7-10  [7] [8] [9] [10]                 |  [ Tambah order ]    |
+--------------------------------------------+----------------------+
| #471 BTU13 A masuk antrian                   [Hapus semua order]  |
+-------------------------------------------------------------------+
```

1. Tap a machine. A machine with an open call is grey, shows its state (antri or jalan), and can't be chosen.
2. Tap a trolley type. Nothing is preselected, and the type is required (A2).
3. A line says what will happen: "Jalan bersama BTU20" when a call of the same group is waiting alone, otherwise
   "Menunggu mesin kedua, paling lama 4 menit".
4. Tap **Tambah order**. It works only with both chosen, and is off while a request is out, so a double tap makes one
   call.
5. The result shows on the page, and the choice is cleared for the next machine. For a pair, add two machines of one
   group one after the other.

When the AGV is not free, the page says so before the tap: the call waits, **then goes by itself** when the AGV is
free, also if that is after someone switches it to AUTOMATIC.

**Hapus semua order moves here** from the tab row. Measured at 1024 px: with badges on the tabs, the row with that
button already wraps to two lines (110 px instead of 52). Six tabs with badges and without the button fit on one line.

The kiosk still returns to Operasi after 30 s without a touch. That also clears a half-made choice.

## 4. Changes

| File | Change |
|---|---|
| `web/index.html` | The tab, the page, and moving Hapus semua order. Error text in Indonesian per reply |
| `station/core.py` | Each machine row in the snapshot also gets `group`, `agv`, `pair_wait_s` and `can_call`, so the page holds no copy of the rules |
| `station/calls.py` | A3 only: new saved field `source` (`button` or `panel`). Files saved before it still load |
| `station/records.py` | A3 only: the same as a column in the calls CSV |
| `app.py` | None: no new route |

## 5. When adding fails

| Reply | The page says |
|---|---|
| 409, open call | Mesin ini sudah punya panggilan |
| 409, switched off or no AGV | Mesin ini tidak dilayani, with the station's reason |
| 503 or no answer | Belum pasti masuk: cek antrian dulu. The page does not try again by itself |
| Station dead or unreachable | All buttons off |

## 6. Tests and going live

- `test_api.py`, `test_pairs.py`: a panel call and a button call of one group pair; alone, it waits the full window.
- `test_screen.py`: nothing is posted until machine, type and Tambah are tapped; one post per double tap; a machine
  with an open call can't be chosen; nothing works with the core dead.
- `test_kiosk_fit.py`: the page at 1024x768 without scrolling, every button at least 56 px high, and the Teknisi row on
  one line **with badges on every tab**, which is not tested today.
- Build and test in a copy. Then copy the Python first, restart, and copy the page last, so that the kiosk never shows
  a button that the running station doesn't know.
- First live use: one call with the AGV at home and someone on the floor, then a pair.

## 7. Decisions

| # | Question | Recommendation |
|---|---|---|
| A1 | Who may use it? | Anyone at the kiosk, no PIN: it is behind Teknisi, and any machine button does the same |
| A2 | Is the trolley type required? | Yes. Without it, the operator doesn't know which trolley to take |
| A3 | Mark panel calls in Riwayat and the CSV? | Yes, so that the button statistics stay honest |
| A4 | A confirmation popup as well? | No. Machine, type and Tambah are already three separate taps |
