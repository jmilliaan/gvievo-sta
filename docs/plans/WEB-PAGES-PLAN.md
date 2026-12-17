# Station screen: one operator page, the rest behind tabs (plan)

Written 2026-12-08.

**Status, 2026-12-09:**
- The owner has decided D1 to D5 (section 9).
- The plan is built in `web/index.html`, and its tests are in `tools/tests/test_screen.py`.
- **Live.** The station serves `web/index.html` straight from this repo's working tree, and the kiosk reloads when
  `X-Page-Version` changes. So the tabbed page reached the kiosk when the file was written on 2026-12-08. Any later
  save to that file reaches the kiosk at once too.
- The look on the real kiosk was checked on 2026-12-09 from the owner's photo: the text was too small. The kiosk
  sizes in section 10 went **live on 2026-12-09** when the owner copied them in (page version `54716e723f62`).
  The owner checked it from 2 m on the real kiosk on 2026-12-09: readable.

## 1. Why

The kiosk on HDMI-1 shows everything on one page, top to bottom:

- the status strip;
- alerts and banners;
- the traffic panel with the voltages;
- the current call of each AGV;
- the queue;
- the machine tiles;
- the recent calls;
- the full IO view of all 15 modules.

The operator at the store needs a few things from that page, and has to find them among engineering detail.

The aim: one **Operasi** page with only what the operator acts on, read from a few metres away. Everything else
moves to tabs across the top.

## 2. The operator's questions

The operator stands at the store and home position, hitching trolleys and pressing START on the AGV.

| # | Question | On the screen |
|---|---|---|
| Q1 | Does anything need me *now*? | the global zone: banners (OK), alerts, "Lalu lintas perlu tindakan", station dead or no server |
| Q2 | What do I do right now? | the current panel: machine, state, instruction, **trolley type tiles** |
| Q3 | Why is the AGV not going? | the idle block's reasons; the abnormal facts (E-stop, holds, faults, unknown trolley, field) |
| Q4 | What comes next, and which trolleys do I prepare? | the queue: type tile, machine, Batal, and Kirim sekarang on a call waiting for a second machine. Nothing else (owner, 2026-12-17): why a call waits and its number are in the log |
| Q6 | Does an AGV need charging? | a voltage chip on Operasi, only when low |

**Q5, "can I trust the screen?", is not the operator's question** (owner, 2026-12-08). It covers the status strip:

- each AGV's link and mode;
- `Module n/n`;
- orders on or off;
- LED writes on or off.

The strip moves to the **Status** tab. When something there is wrong, the Status tab shows a badge.

The dead-core and no-server states are not status chips. In those states every call, queue and instruction on
Operasi would be false, so they still replace that content and show in the global zone.

**The AGV's name is not the operator's concern** (owner, 2026-12-08). The operator needs the trolley types, not
which AGV goes. Operasi therefore names no AGV on a call panel or in the queue. A name stays only where the
operator must walk to one AGV in particular:
- an idle panel whose AGV is not free, or has lost contact (for example "Selector AGV tidak di AUTO");
- a low-voltage chip (charge *that* AGV).

## 3. Rule: a problem is never hidden behind a tab

1. **A global zone on every tab**, under the tab bar. It holds:
   - the dead-core and no-server line;
   - alerts;
   - banners, with their OK button;
   - "Lalu lintas perlu tindakan: …", with a **Buka Lalu lintas** button;
   - the answer to a refused action (`#post-note`).

   This zone is Q1. Since it is on every tab, nothing that needs the operator now can be hidden behind a tab.
2. **Tab badges** for everything that is not Q1:
   - Lalu lintas: the count of traffic items that need an operator;
   - Status: the count of red or amber status tags;
   - Mesin: the count of bad machines;
   - IO: the count of offline modules.

   A badge is red if any of its items is bad, otherwise amber.
3. **Auto-return to Operasi after 30 s without a touch** (D2, section 9).

## 4. What goes where

| Element today | Operasi | Elsewhere |
|---|---|---|
| Header "DIO Monitor" + `n/n` | The tab bar replaces `n/n` | Module count on **Status**, offline count on the **IO** badge |
| Strip (AGV links, modules, orders, LED writes) | — | **Status** (Q5) |
| Alerts, banners, post-note | — | **Global zone** |
| Traffic panel | — | **Lalu lintas**. The floor-check buttons are only there (D1) |
| Traffic that needs an operator | — | **Global zone**: a red line + **Buka Lalu lintas** |
| Voltage chips | Only low (warn or bad) while stopped, with the AGV's name (D4) | **Lalu lintas** header, **Status** |
| Current call panel(s) | **Yes.** No AGV name in the title | — |
| Idle block with the not-free reasons | **Yes.** The AGV's name is in the title while it is not free or out of contact | — |
| Facts row | Only abnormal: unknown trolley, field, E-stop, errors. "Trolley: ada / tidak ada" and "Field: bersih" go (D5) | **Status**, all facts |
| Queue | **Yes.** No AGV name on a row | — |
| Machine tiles | — | **Mesin** |
| Recent (5) | — | **Riwayat**: all 20 the station keeps |
| IO view | — | **IO** |

## 5. The tabs

`Operasi | Lalu lintas | Status | Mesin | IO | Riwayat`. Labels are in Indonesian. Tab buttons are at least 48 px
high, for a finger.

- **Operasi** (default): the current panel(s) and the queue, the same layout as today (D3), plus low-voltage chips.
- **Lalu lintas:** today's traffic panel, the same words and buttons. It is always shown here, "Cluster: kosong"
  included. With no traffic data it says that traffic control is not in use.
- **Status:** the strip, then one card per AGV with:
  - status, mode and the age of the last state;
  - free, and the not-free reasons;
  - order id and last node;
  - driving;
  - all facts;
  - voltage.

  The frozen-call rule (no "Field: bersih" from an old message) holds here too.
- **Mesin:** today's machine tiles.
- **IO:** today's IO view. With calling off (monitor only) the page is exactly today's IO-only page: no tab bar and
  no global zone.
- **Riwayat:** the 20 recent calls (`RECENT_KEPT`), newest first. Each row shows seq, type tile, machine, AGV,
  pressed time and the end state. Terhenti is red, Dibatalkan amber. There is no new storage and no new route.

## 6. How it is built

1. **Still one file, `web/index.html`.** There is no framework and nothing loaded from outside.
   - Each tab is a `<section data-tab="…">`, and only the selected one is shown.
   - The tab is kept in `location.hash` with `replaceState`, so a reload after a page-version change stays on it.
2. **No server change.** `app.py`, its `ROUTES` and `/api/state` are unchanged. The tabs are client-side only.
3. **One poll, every tab rendered.** The 200 ms poll and `ifChanged` stay. A hidden tab is never stale when opened,
   and the badges come from the same data.
4. **The traffic conditions are shared.** `TRAFFIC_ACT` holds the conditions. The row builders use them for their
   buttons, and `trafficAttention` uses them for the global line, so the two cannot drift apart. The routine
   "Cabut izin" of a held cluster with an online holder is a button but not a call for the operator, so it
   raises no line.
5. **The facts are split.** `factsRow(agv, abnormalOnly)`: Operasi passes `true`, Status passes `false`.
6. **Auto-return:**
   - `pointerdown`, `keydown` and `wheel` reset a 30 s timer.
   - When it runs out, the page shows Operasi.
   - For 1 s after that switch, taps are swallowed (section 9, D2).
   - There are no event-driven jumps: Q1 is already in the global zone on every tab, and a jump moves content
     under a finger.

## 7. Tests (`tools/tests/test_screen.py`)

- The harness renders each case, then reads the `innerText` of every tab: `pages[tab]`. `text` is Operasi
  together with the global zone, which is what the operator sees. A test about moved content reads that content's
  tab, so the tests also pin *where* each thing is.
- New tests:
  - nothing from Q5 on Operasi;
  - no AGV name on a call panel or a queue row;
  - the name on a not-free idle panel;
  - normal facts only on Status;
  - the low voltage on Operasi;
  - the parity between `trafficAttention` and the cases that need an operator;
  - a banner on every tab;
  - the tab badges;
  - the tap guard after an automatic return;
  - the hash survives a reload;
  - the auto-return after 30 s, through the real page.
- With calling off: no tab bar and no calls view.

## 8. Order of work

All done in one change:

1. tab bar, pages, global zone;
2. Status tab and the facts split;
3. Lalu lintas tab and the global line;
4. the badges;
5. auto-return and the tap guard;
6. the tests.

## 9. Decisions (owner, 2026-12-08)

- **D1. Traffic buttons only on Lalu lintas**, with a red line and **Buka Lalu lintas** in the global zone. Yes.
- **D2. Auto-return after 30 s.** The owner asked for 30 s instead of 60 s, so its effects were looked at:
  - **Active use is never interrupted.** The timer counts from the last touch, so it only runs out after 30 s with
    no touch at all.
  - **Who it affects.** Someone looking at a tab without touching it. An engineer watching the IO lamps while a
    colleague presses buttons at a machine. Someone reading Status while talking to AGV maintenance. Each of them
    taps once to go back. That costs nothing, but at 30 s it happens about twice as often as at 60 s.
  - **The traffic floor check.** The operator opens Lalu lintas, walks onto the floor to check, and comes back
    after more than 30 s to find Operasi. The red line and its **Buka** button are still in the global zone. It
    costs one extra tap, and nothing is lost: the action still asks "Sudah dicek di lantai?", and its button
    exists only on Lalu lintas.
  - **An open `confirm()` dialog** blocks the page's script, so the switch cannot happen under it. It can happen
    right after the dialog closes. The answer to the action is in the global zone, so it is still seen.
  - **A tap under a finger.** This is the real hazard. The switch can happen just as someone taps, and the tap then
    lands on whatever is at that spot on Operasi:
    - Batal: it asks first, so it is safe.
    - Kirim sekarang: it does **not** ask. It makes a waiting call go alone.

    A shorter timeout makes this more likely. Fix: **for 1 s after an automatic switch, taps are swallowed.** This
    keeps the existing rule that a button must never move under a finger.
  - **A reload after a page-version change** stays on the open tab, and the timer starts again.
  - **Verdict: 30 s is fine with the 1 s guard.** If engineers find it too short, a "tahan" (stay) switch on the
    engineering tabs can be added later. It is not built.
- **D3. Layout: no change.** The operator needs the trolley types, not which AGV goes. So no AGV name on Operasi,
  except where the operator must go to that AGV (section 2).
- **D4. Voltage on Operasi only when low.** Yes.
- **D5. Drop "Trolley: ada / tidak ada" and "Field: bersih" from Operasi.** Yes. They stay on Status.

## 10. Kiosk sizes (owner, 2026-12-09)

The owner's photo of the kiosk showed text too small to read, and half the screen empty. The kiosk is HDMI-1 at
1024x768 on a 15 inch panel (304x228 mm, about 0.3 mm a pixel). Operators stand about 2 m away.

**Size rule.** Bold capitals need about 16 arcminutes to read comfortably: about 9 mm at 2 m, or about 44 px of text
on this panel.

| Read from | Text | Size |
|---|---|---|
| 2 m | call state, idle title, machine, red line | 44 px (64 px for the machine, 32 px for the red line) |
| 2 m | trolley letter | 150 px, 96 px once past the store |
| Stepping up | the instruction, reasons, queue words | 24 to 36 px |
| At the screen | tabs, buttons | 22 to 28 px; buttons at least 56 px tall |
| Up close | Status, Mesin, IO, Riwayat | dense, as before, slightly larger |

**Layout.**
- **Tabs: three.** Operasi, Lalu lintas and Teknisi. Teknisi opens a second row with Status, Mesin, IO and Riwayat,
  and carries the sum of their badges, red if any of them is red. "DIO Monitor" is gone once calling is on.
- **Operasi fills the screen and never scrolls the page.** The call cards are on the left, and the queue is a
  360 px column on the right.
- **The red line** keeps its button on the right of the text. **Buka Lalu lintas** is hidden while Lalu lintas is
  open.
- **The step strip is a progress bar.** Only the current step shows its words, at its place in the bar. The DOM
  still holds every step's label.
- **The queue scrolls inside its own column** (owner, 2026-12-17; before, rows that did not fit were hidden), so that
  the operator can see every trolley still to prepare. The page itself still does not scroll.
  - A button under the list says "+N lagi ▼" for the calls below the edge and pages down. At the end it says
    "▲ Ke atas". It shows only when the queue does not fit.
  - A refresh keeps the calls being read in place. After 30 s without a touch the list goes back to the top, with the
    same 1 s tap guard as the return to Operasi.
  - `fitQueue` runs on every poll, since a red line coming or going changes the room.
- **The call cards are never cut off.** When both AGVs are busy and they do not fit, `fitCurrents` tightens them one
  step at a time:
  - `.tight` drops the step bar, the second machine's line and the type label, and the letters get smaller.
  - `.tighter` makes the words smaller (state 36 px, instruction 30 px).
  - Past that, the card column scrolls. A single call is never tightened.
- **No hover style on touch.** A tapped button no longer stays inverted.

**Tests.**
- `tools/tests/test_kiosk_fit.py` renders the worst cases at exactly 1024x768:
  - both AGVs lost, with a red line (the photo);
  - both busy with a pair and seven queued;
  - the same with two red lines;
  - single and pair pickups;
  - Lalu lintas.
- It checks that:
  - the page never scrolls;
  - no card is cut off;
  - every queued call is in view or counted in "+N lagi", and can be reached with the button;
  - one call is never tightened;
  - text sizes are at least what the table says.
- It fails with the old page. It also fails with queue fitting off, or with card fitting off and the column clipped.
- `test_screen.py` now renders in a 1024x4000 window, so that its content tests are not affected by fitting.

**Not done here:**
- the native `confirm()` dialogs (small system text; hardening plan U4);
- the Indonesian error texts (U2).
