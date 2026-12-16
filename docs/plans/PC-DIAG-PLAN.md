# PC diagnostics page (plan)

Written 2026-12-10. **Status: built, and live since the restart at 11:56 on 2026-12-10.** The owner said yes to P1-P3.

## 1. Aim

A technician can see at the kiosk whether the station PC itself is healthy: heat, SSD, memory, network, power.
Today that takes SSH and a terminal.

The page covers the station PC only, not the AGVs' computers: the contract carries no such data from them. It only
displays; it has no buttons (no reboot or restart).

## 2. What this PC reports today

Read on 2026-12-10 at about 11:45, without sudo and without installing anything:

| Reading | Now | Comes from |
|---|---|---|
| CPU temperature (Intel N97) | 55-58 °C, one short peak of 69. Hardware limit 105 | `/sys/class/hwmon` (`coretemp`) |
| CPU slowed by heat | 0 times since boot | `thermal_throttle/package_throttle_count` |
| **SSD temperature** | **61 °C** | UDisks over D-Bus (`busctl`) |
| SSD health | SMART OK, 0 bad sectors, 100 % endurance left | UDisks |
| Disk | 18 % used, 78 GB free, 0 file system errors | `statvfs`, `/sys/fs/ext4` |
| Memory | 5.9 of 7.7 GB available | `/proc/meminfo` |
| Network | `enp3s0` (switch) and `enp2s0` (Windows PC) up at 1 Gb/s | `/sys/class/net` |
| Clock | synchronised | `/run/systemd/timesync/synchronized` |

There is no fan sensor, so the page can't show fan speed.

Two findings:

- **The SSD runs hotter than the CPU.** One reading, 4 hours after boot. The usual limit for a commercial SSD is
  70 °C; check the datasheet for this one (Transcend TS250GMTS425S).
- **The PC loses power instead of shutting down.** The journals of the last four boots (8 and 9 December) stop without
  a shutdown. In two of them the last line is the switch's network link dropping, as when a whole panel is switched
  off. This is the case for the UPS (hardening plan D5, S10), and the page should count it.

## 3. The page

A fifth tab behind **Teknisi**, after Riwayat: **PC**. Operasi doesn't change.

```
 Operasi   Lalu lintas                                    Teknisi (1)
 Status   Mesin   IO   Riwayat   [PC (1)]
+-- Suhu ------------------------+-- Penyimpanan -----------------+
| CPU     57 °C   [####......]   | Terpakai    18 %  (sisa 78 GB) |
|   tertinggi 69 °C              | Kesehatan SSD      baik        |
| SSD     61 °C   [######....]   | Sektor rusak       0           |
|   tertinggi 61 °C              | Bisa ditulis       ya          |
| Melambat karena panas   0 kali |                                |
+-- Beban -----------------------+-- Jaringan --------------------+
| CPU     12 %                   | Switch (enp3s0)    1 Gb/s      |
| Memori  5,9 GB bebas           | PC Windows (enp2s0) 1 Gb/s     |
+-- Daya ------------------------+-- Sistem ----------------------+
| Menyala sejak  10 Des 07.53    | Jam tersinkron     ya          |
| Mati mendadak  4 kali / 30 hari| Stasiun jalan      3 j 54 m    |
+--------------------------------+--------------------------------+
```

It fits 1024x768 without scrolling, with the text sizes of the Status tab. "Tertinggi" is the highest since the
station started.

| Reading | Amber | Red |
|---|---|---|
| CPU temperature, 1-minute average | 85 °C | 95 °C |
| SSD temperature | 65 °C | 70 °C (confirm on the datasheet) |
| Slowed by heat | the count rose in the last hour | - |
| Disk used | 80 % | 90 %, or read-only, or file system errors |
| SSD health | any bad sector | SMART failing |
| Memory available | under 1 GB | under 500 MB |
| Switch link (`enp3s0`) | under 1 Gb/s | down |
| Clock | not synchronised for 1 hour | - |
| Windows PC link, CPU load, sudden power-offs | shown only | shown only |

- The PC tab's badge counts amber and red items, and adds to the Teknisi badge.
- A reading that fails shows a grey **tidak terbaca**, never a green or old value. So does everything once the last
  sample is older than 30 s.
- Only three conditions also raise a red line on every tab: PC too hot, disk full or read-only, SSD failing. Each ends
  in "Panggil teknisi".

## 4. How it is built

1. **`station/pcdiag.py`, new.** One daemon thread of its own samples every 5 s (SMART every 60 s, with a 2 s timeout).
   It uses only the standard library and never touches the core thread, so a slow or hung disk read can't delay an AGV.
   Each reading is caught separately.
2. **`app.py`** starts the thread when calling is on, and adds its latest result to `/api/state` as `pc`. It sits
   **beside** `calling`, not inside it, so the page still works when the station core has died. No new route.
3. **`web/index.html`** gets the tab and its badge. If the reply has no `pc`, the tab is hidden.
4. **History:** one row every 10 minutes in `logs/pc-YYYY-MM.csv`, to answer "was it hot yesterday afternoon?".
5. **Sudden power-offs:** a marker in `state/pc.json` holds the boot id and whether the station was stopped cleanly. A
   new boot id without a clean stop counts as one. The count starts when this goes live.

`station/core.py` and `traffic.py` are not changed. This page covers the PC part of hardening plan item U6.

## 5. Tests

- `test_pcdiag.py`, against a fake `/sys` and `/proc`: normal values; each limit; each source missing, garbage or
  hanging; the power-off marker.
- `test_screen.py`: the tab and badge; "tidak terbaca"; stale data; the core dead; no `pc` in the reply; the three red
  lines.
- `test_kiosk_fit.py`: the page fits, with everything red and with the longest values.

## 6. Going live

It is built on a copy, not the live tree. Then:

1. The Python files go in, and the owner restarts `gvi-station` with both AGVs idle at HOME.
2. `web/index.html` goes in, and the kiosk reloads by itself.

Undo: put back the old `app.py` and `index.html`, and restart.

## 7. Decisions for the owner

| # | Question | Recommended |
|---|---|---|
| P1 | Where does it go? | Behind Teknisi, since operators can't act on it |
| P2 | Should the three serious conditions show a red line on Operasi too? | Yes |
| P3 | Keep the history file? | Yes |
