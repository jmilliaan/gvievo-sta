# Ubuntu handover: moving the station from the Windows PC to this Ubuntu PC (plan)

Written 2026-11-24, after pulling `d92a861`. Every finding below was checked on this PC that day, unless it says
otherwise.

**Status, 2026-12-09 (checked on this PC):** the handover is done apart from the items below. This PC has been the
live station since 2026-11-24.
- C1 to C7 are merged: branch `contract-v1.6` contains `ubuntu-handover`.
- **Services.** `gvi-station` and `mosquitto` are both enabled.
  - The service runs `app.py` straight from this repo's working tree.
  - Mosquitto listens only on `192.168.2.250:1883`. Its files are in `/etc/mosquitto/gvi/`, and the station's
    credentials are in `/etc/gvi-station/`.
  - The reboot at 08:19 WIB on 2026-12-09 brought the broker and the station back up without help (P3 step 9).
- **Kiosk (P1 step 5).** Chromium (snap, 158) runs in kiosk mode on `http://127.0.0.1:8080`, started by
  `deploy/hmi-kiosk.sh`.
- **Broker checks (CODING-PLAN section 11.5).** B1 to B4, B7, B11 and B12 passed on this PC. B5, B6, B8, B9 and B10 are
  not yet run. Section 7 needs them.
- **Not checked on 2026-12-09:** these need sudo or the Windows PC.
  - the `ufw` rules (P2 step 6);
  - `ignore-carrier` and `stp` on `br0` (P3 step 3);
  - Mosquitto disabled on the Windows PC (P3 step 1).

The status as written on 2026-11-24, kept for the record: P1 steps 1 to 4 and 6 done (`mosquitto` 2.0.11,
`paho-mqtt` 2.1.0 and `pytest` 9.2.0 in `~/.local`, `jsonschema` 3.2.0 from apt, the port sysctl at 502, time zone
`Asia/Jakarta`). The Chromium snap then lacked `gnome-core26` and `mesa-2604`. Test run: section 5.1.

Found on the way, not in the first findings: on Linux, closing a socket does not wake a thread blocked in `accept()`
or `recv()` on it. The test simulator and mini broker relied on that (fixed in C6 with `shutdown()` first). The
station's own sockets are each closed by the thread that uses them, so the station is not affected. Also: after the
bridge was set up, systemd-resolved lost the Wi-Fi's DNS server (fixed by re-applying the Wi-Fi connection).

## 1. This PC as found

| Item | Found | Needed |
|---|---|---|
| OS | Ubuntu 22.04.5 LTS, x86_64, 4 cores, 7.5 GB, 84 GB free. Standard support ends 2027-04 | OK |
| Ethernet | Since 2026-11-24: bridge `br0` = `enp2s0` + `enp3s0`, `192.168.2.250/24` static (systemd-networkd). `enp2s0` goes to the Windows PC (SSH access to this PC), `enp3s0` to the switch | Stays `192.168.2.250` (D10) |
| Wi-Fi `wlp1s0` | `10.206.83.67/24`, the default route, NetworkManager profile `jmi-wifi`. There is also a profile `usb-tether` | OK. The broker must never listen here |
| On the LAN now | The Windows PC is `192.168.2.5` (MAC `bc:ec:a0:0d:db:11`), reaching the switch through this PC's bridge. DIO 1 and DIO 2 accept TCP on 502 from here | The Windows PC moves off `.5` at cut-over |
| Python | 3.10.12 only. No `pip`, no `venv` (`python3.10-venv` missing), no `pytest`, no `paho` | See section 3, D2 |
| Mosquitto | Not installed (server or clients) | Broker on `192.168.2.250:1883` (D10) |
| Firewall | `ufw` active (rules not read: they need sudo) | Inbound 1883 from the AGVs only |
| Time zone | `Etc/UTC`, NTP synced | Probably `Asia/Jakarta`: see D4 |
| Desktop | `graphical.target`, but no desktop or display server installed. HDMI present. Login is over a terminal only | See D3: the operator screen needs a browser on this PC |
| Browser | None (no Chrome, Chromium, Edge or Firefox) | Needed for the screen, and for the page tests |
| Low ports | `net.ipv4.ip_unprivileged_port_start` = 1024 | The module simulator binds port 502: see C6 |
| Repo | Clean, on `main`, LF line endings throughout, no `.gitattributes` | OK |
| Not in git | `state/`, `logs/`, `gvievo-01/`, `VDA5050/` are absent here | Copy from the Windows PC: section 4 |

### 1.1 The bridge (since 2026-11-24)

On first check this PC was on `192.168.2.10`, DIO 1's address. That is fixed: it is now `192.168.2.250` on `br0`, and
`.10` resolves to DIO 1's MAC `08:2C:14:AC:00:00`. `.250` is not in `docs/hardware.json` or `config.json`.

What the bridge means while the Windows PC still runs the station:

- **This PC is now in the Windows station's path** to every module, the access point and the AGV. Rebooting it, a
  netplan change, or `ufw` mistakes can cut the running station off. Do those only when the floor can stop.
- After a boot, the bridge may forward nothing for up to about 30 s if STP is on (netplan's default for bridges).
  Set `parameters: {stp: false}` on `br0` unless the switch side needs it: there is no loop here.
- `ufw` filters traffic to and from this PC only. Bridged frames between the Windows PC and the LAN are not filtered
  (`br_netfilter` is not loaded), which is what we want. Keep it unloaded.
- Do not run `app.py` against the real modules from here while the Windows station runs: two stations would poll the
  same modules, and both would turn one press into a call.

## 2. What breaks on Linux

Checked by importing every `station` module under Python 3.10 on this PC. All `.py` files compile on 3.10, and every
module imports. These are the failures:

| # | Where | What happens on Linux | Severity |
|---|---|---|---|
| W1 | `station/core.py:38` `acquire_lock` uses `msvcrt.locking` | `ModuleNotFoundError: msvcrt`. **With the committed config (`calling.enabled` true) the station does not start at all.** Verified | Blocker |
| W2 | `app.py:171` `signal.SIGBREAK` | `AttributeError`, right after W1 is fixed. Also, nothing handles `SIGTERM` or `SIGHUP`, so a `systemctl stop` or a closed terminal kills the station without switching the LEDs off | Blocker |
| W3 | `SIGBREAK` in 7 tools: `all_leds_on.py`, `all_38_leds_on.py`, `first_write.py`, `btu_button_log.py`, `btu9_16_button_log.py`, `stu7_10_leds_on.py`, `stu7_10_leds_walk.py` | Each one crashes at start. The LED tools would also leave LEDs on if killed | High |
| W4 | `config.json:132` `credentials_file` `C:/ProgramData/gvi-station/station-mqtt.json` | MQTT cannot log in. Same in `tools/tests/fixtures/config_sim.json:33` | Blocker |
| W5 | `start-station.cmd`, `scripts/start-station.ps1` | No PowerShell here. The README's "start here" does not exist on Linux | High |
| W6 | `broker/mosquitto.conf.example`, `broker/acl.example`, `docs/CODING-PLAN.md` section 11 | Windows paths, `sc.exe`, `icacls`, `New-NetFirewallRule`. The checks B1 to B12 were done on Windows only | High |
| W7 | `tools/tests/sim_modules.py` binds `127.x.x.x:502` | `PermissionError` for a normal user: ports below 1024 need root. Almost every test uses the simulator | High (tests) |
| W8 | `tools/tests/test_leds.py:249,266` `CREATE_NEW_PROCESS_GROUP`, `CTRL_BREAK_EVENT` | `AttributeError`. The "ctrl_break" case has no meaning here; the Linux case is `SIGTERM` | Tests |
| W9 | `tools/tests/broker_fixture.py:18,23,44` looks for `C:/Program Files/mosquitto/mosquitto.exe`, and finds `mosquitto_passwd.exe` beside it | On Ubuntu `mosquitto` is in `/usr/sbin` and `mosquitto_passwd` in `/usr/bin`, with no `.exe`. The real-Mosquitto ACL tests would crash instead of running | Tests |
| W10 | `tools/tests/helpers.py:84` `find_browser` | Windows paths only. The page tests skip or fail | Tests |
| W11 | Docs: README (Station PC "Windows 11", `python3.11`, Windows Firewall), PROTOCOL.md, network diagram label, CODING-PLAN Q6, Q8, Q9, section 11 | Wrong for this PC | Docs |
| W12 | README says `tests/`. The tests are in `tools/tests/` (already wrong before this handover) | Commands in the README fail | Docs |

Not a problem, checked: line endings (all LF), `persist.save_json` (`os.replace` and `fsync` are fine on Linux), all
text files opened with `encoding="utf-8"`, and `datetime.fromisoformat` only reads the station's own naive timestamps
(fine on 3.10). Compiling and importing cannot catch every 3.11-only call made at run time: the full test run in step
P1.7 is what confirms 3.10.

## 3. Decisions for the owner

Each has a default, so the coding can go on.

| # | Decision | Recommended default |
|---|---|---|
| D1 | **Keep Windows support in the code?** | Yes, cheaply: each fix picks the right call per platform, so the tests still run on a Windows laptop. Remove `start-station.cmd`/`.ps1` only after the Ubuntu launcher has run on the floor |
| D2 | **Python version.** Ubuntu's `python3.11` package on 22.04 is `3.11.0~rc1`, a release candidate | **Decided by the owner, 2026-11-24: no venv.** Use Ubuntu's own Python 3.10.12, `/usr/bin/python3` (security-patched by Canonical). Packages that apt lacks or has too old go into the station user's `~/.local` with `python3 -m pip install --user`, never `sudo pip`. Every command becomes `python3` instead of `python3.11` |
| D3 | **Where the operator screen is shown.** CODING-PLAN Q6: the page binds to `127.0.0.1` and the screen is on the station PC. This PC has no desktop, and `POST /api/calls/add` works only from loopback | Install a minimal desktop and a browser in kiosk mode on the HDMI screen, auto-login, opening `http://127.0.0.1:8080`. Showing the page on another device instead needs the login decision first (Q6) |
| D4 | **Time zone.** The clock is UTC. `orderId`s, `pressed_at`, the log and report file names all use the station's local clock | Set `Asia/Jakarta`, if that is what the Windows PC used (check it before the cut-over). Message `timestamp`s are UTC either way |
| D5 | **How the station starts** (replaces Q8: "Task Scheduler entry at logon") | **Decided by the owner, 2026-11-24: a systemd service, now.** The PC's only purpose is the station. `deploy/gvi-station.service`: after `mosquitto.service`, stopped with `SIGINT` so the LEDs go off first, restarted 5 s after a crash (at most 5 times in 5 minutes), never after a clean stop. A second copy is still refused by the lock. `scripts/start-station.sh` stays for a start by hand while the service is stopped |
| D6 | **Mosquitto version.** Ubuntu ships 2.0.11. The Windows PC had 2.1.2 | Ubuntu's 2.0.11: the station uses only plain listeners, passwords and ACLs. The Mosquitto PPA if a newer one turns out to be needed |
| D7 | **Low ports for the simulator** (W7) | `net.ipv4.ip_unprivileged_port_start=502` in `/etc/sysctl.d/`. It lets any user on this PC bind ports 502 to 1023, which is acceptable on a dedicated station PC. It keeps `engine.MODBUS_PORT` fixed, as the plan pins the monitor. The alternative is a code change to the engine and the simulator |
| D8 | **Ethernet down at boot** (replaces Q9) | `192.168.2.250` sits on `br0`. A bridge stays up while it has a port. Add `ignore-carrier: true` on `br0` so it keeps its address even with both cables out, and `stp: false`. The Mosquitto override restarts every 5 s on failure. Re-run B8 to B10 to prove it |
| D10 | **Station PC address. Decided by the owner, 2026-11-24: this PC stays `192.168.2.250`**, and the Windows PC keeps `192.168.2.5` | The Windows PC stays on `enp2s0` for SSH and the vendor tool. It must never run the station or Mosquitto again: stop and disable its `mosquitto` service at the cut-over, so an AGV still pointed at `.5` finds no broker rather than the wrong one. `ufw` allows 1883 only from the AGVs, to `.250` |
| D11 | **The AGV side of D10.** `gvievo-01/profiles/agv-01.json:235` and `agv-02.json:235` have `broker_host` `192.168.2.5`, and both units' Wi-Fi gateway is `.5` (`alpha-setup.md:467`, CODING-PLAN section 18) | Change `broker_host` to `192.168.2.250` on both profiles, in the AGV repo, on the AGV, and restart its bridge. The gateway: no route through this PC is set up (the station PC does not share its Wi-Fi), so it is harmless either way; set it to `.250` or leave it, the owner's choice. Not this repo's change |
| D9 | **The vendor's module tool** `ckConfTool2022 V3.51.exe` is Windows-only. It is how module IPs and settings were changed | Keep one Windows laptop for it. Wine is untested. The reconstructed UDP protocol in PROTOCOL.md is a later option |

## 4. Files to bring over from the Windows PC

None of these are in git. Copy them before the Windows PC is wiped or removed.

| From (Windows) | To (Ubuntu) | Why |
|---|---|---|
| `state\` in the repo, above all `state\dio_write_approved.json` | `state/` | With `leds.write_enabled` true, as committed, the station refuses to start without the named approval file (`station/dio_write.py:20`). Also `calls.json` and the saved LED cycles |
| `logs\` in the repo | `logs/` | History of presses, calls and orders |
| `C:\ProgramData\gvi-station\station-mqtt.json` | `/etc/gvi-station/station-mqtt.json`, owner `root:gvipc-evo-sta`, mode 0640 | The station's MQTT login |
| `C:\ProgramData\gvi-station\mosquitto\passwd` | `/etc/mosquitto/gvi/passwd`, owner `root:mosquitto`, mode 0640 | The `agv1` password must stay the same, or the AGV's `station-mqtt.json` must be changed too. **It cannot (2026-11-24): 2.0.11 rejects 2.1.2's salt.** Re-created with the same `station` and `agv1` passwords, and a new `watch` one (CODING-PLAN 11.2) |
| `gvievo-01\`, `VDA5050\` clones | `gvievo-01/`, `VDA5050/` (or clone again from GitHub) | Reference. `VDA5050/json_schemas` feeds `test_schema_valid` |
| The time zone and the Mosquitto log | Notes only | D4, and a record of B1 to B12 |

Do not put any of these in the repo or in a chat. `scripts/copy-to-ubuntu.ps1` copies them all over SSH: run it on the
Windows PC in an administrator PowerShell. It lands in `~/handover-from-windows/gvi-handover-<time>/` here (mode 0700),
with `repo.tgz` (`state`, `logs`, the clones), `secrets/`, `info.txt` (the Windows time zone and Mosquitto version)
and checked `SHA256SUMS`. Run it again at the cut-over, after the station is stopped, so `state/` is final.

## 5. Coding plan

One branch, `ubuntu-handover`, one commit per item. The tests must pass on this PC after each one.

### C1. Process lock on Linux (W1)

`station/core.py` `acquire_lock`: on POSIX, `fcntl.flock(handle.fileno(), LOCK_EX | LOCK_NB)`, which raises
`BlockingIOError` (an `OSError`) when another station holds it. Keep `msvcrt` on Windows. The lock is released by the
kernel however the process ends, as on Windows. Tests: the existing second-station tests in `test_calls.py` and
`test_api.py` must pass unchanged.

### C2. Stop signals (W2, W3)

Add one small helper, for example `station/stopsignals.py` or a function beside `_raise_interrupt` in `app.py`,
that registers a handler for `SIGBREAK` where it exists, and for `SIGTERM` and `SIGHUP` on POSIX. Every handler raises
`KeyboardInterrupt` in the main thread, so the existing clean exit (LEDs off, `stop` logged) runs. Use it in `app.py` and
the 7 tools. The tools must not import the `station` package for it if they do not already, so a copy of the 3-line
function per tool is acceptable.

Tests: `test_leds.py::test_clean_exit_turns_off` gets a `sigterm` case on POSIX in place of `ctrl_break`; `ctrl_c` stays.
Add a `sighup` case. On Windows the old case stays.

### C3. Paths (W4)

- `config.json`: `credentials_file` becomes `/etc/gvi-station/station-mqtt.json`.
- `tools/tests/fixtures/config_sim.json`: `/etc/gvi-station/sim-mqtt.json`. `station/config.py:241` does not expand
  `~`, and refuses a file inside the repo, so the path must be absolute and outside it.
- Check `station/config.py` for anything that assumes a drive letter. Nothing was found, but confirm with a test that loads
  the committed `config.json` on Linux (`test_config_station.py`).

### C4. Launcher (W5, D5)

- `scripts/start-station.sh`, doing what `start-station.ps1` does, in the same order with the same messages:
  1. The app port answers already: stop ("the station is probably running already").
  2. With MQTT on: `192.168.2.250` is on `br0` (`ip -4 -o addr show`), or stop.
  3. The broker port answers, or `sudo systemctl start mosquitto` and wait 10 s, or stop and name the log
     (`/var/log/mosquitto/mosquitto.log`, `journalctl -u mosquitto`).
  4. `-c` / `--check-only` reports and starts nothing.
  5. `exec /usr/bin/python3 app.py`, so Ctrl+C reaches the station directly.
- `deploy/gvi-station.service`: `User=gvipc-evo-sta`, `WorkingDirectory=` the repo, `ExecStart=/usr/bin/python3 app.py`,
  `After=` and `Wants=mosquitto.service network-online.target`, `KillSignal=SIGINT`, `TimeoutStopSec=15`. Shipped, not
  enabled (D5).
- Keep the `.cmd`/`.ps1` until D1 says otherwise. The README "start here" points at the `.sh`.

### C5. Broker files (W6, D6, D8)

- `broker/mosquitto.conf.example` becomes the Linux file, `/etc/mosquitto/conf.d/gvi.conf`: the same lines, with
  `password_file /etc/mosquitto/gvi/passwd`, `acl_file /etc/mosquitto/gvi/acl`, and `log_dest file
  /var/log/mosquitto/mosquitto.log`. `listener 1883 192.168.2.250` stays the only listener (`test_tools.py:127` checks it).
- Ubuntu's own `/etc/mosquitto/mosquitto.conf` sets `persistence true` and its own `log_dest`. Settings in both files
  conflict, so the plan replaces the main file with one that holds only `pid_file`, `include_dir /etc/mosquitto/conf.d`,
  and nothing else. Record that in the comment at the top of the example.
- `broker/acl.example`: only the comment changes (destination path).
- `broker/mosquitto.override.conf` for `systemctl edit mosquitto`: `Restart=on-failure`, `RestartSec=5`.
- `broker/ufw.md` or a section in CODING-PLAN: the rules in section 6, step P2.6.

### C6. Tests on Linux (W7 to W10)

- `broker_fixture.py`: find `mosquitto` with `shutil.which`, then `/usr/sbin/mosquitto`, then the Windows path. Find
  `mosquitto_passwd` the same way, on its own, never as a sibling of `mosquitto`. Drop the stale docstring ("Never run
  yet: this PC has no Mosquitto").
- `mosquitto_test.conf`: only the comment (`mosquitto.exe`).
- `helpers.find_browser`: add `google-chrome`, `google-chrome-stable`, `chromium`, `chromium-browser` from `PATH`, and
  `/snap/bin/chromium`. Note: a snap Chromium has its own `/tmp`. If `--user-data-dir` under pytest's `tmp_path` fails,
  use a profile folder under the home directory instead.
- `test_leds.py`: as C2.
- `sim_modules.py`: with D7 nothing changes. Add a clear message when the bind fails with `PermissionError`, naming the
  sysctl, so nobody chases it again.
- Add `requirements-dev.txt`: `pytest`, `jsonschema`, with pinned versions, installed with `pip install --user`.
  `jsonschema` 3.2.0 from apt (`python3-jsonschema`) knows schema drafts up to 7. If the VDA5050 schemas declare a
  later draft, `test_schema_valid` needs a newer one from pip. Not checked yet: `VDA5050/` is not on this PC.

### C7. Docs (W11, W12)

- README: the Station PC row (Ubuntu 22.04), run commands (`python3`, `scripts/start-station.sh`), `ufw` in
  place of Windows Firewall, `tools/tests/` in place of `tests/`, the files table (new launcher, `deploy/`), and the
  handover in Status.
- CODING-PLAN: section 11 becomes "Broker on Ubuntu", with the Windows text kept under a short "history" heading,
  since B1 to B4, B11 and B12 were run there. Q6, Q8, Q9 updated to point at D3, D5, D8.
- PROTOCOL.md: the "On Windows" notes stay true for Windows. Add the Linux line where one is missing (the UDP socket
  note at line 473 already says "Linux: pass `""`").
- MODULE-IDENTITY-PLAN.md line 90: on Linux a socket bound to `192.168.2.250` does not receive broadcast replies. Bind to
  `""` with `SO_BROADCAST`, send out of `br0`, and check that `ufw` lets the replies in. The ICS address
  `192.168.137.1` does not exist on this PC, so its DHCP is no longer a suspect for the `.12` clash (T4).
- `docs/network-diagram.html`: "Windows station PC" in the label and drawing.

### 5.1 Test run on this PC, 2026-11-24

`python3 -m pytest -q` on Ubuntu 22.04, Python 3.10.12, with C1 to C7, the port sysctl at 502, Mosquitto 2.0.11 and
the Chromium snap: **952 passed, 4 failed, 2 skipped**, in about 4 minutes. Before the changes, on the same PC: 41
failed, 12 errors.

- The 4 failures were the `test_committed_config_*` tests, which expected calling and BTU9-16 off in `config.json`.
  The owner switched them on before the handover. Fixed afterwards on the owner's word: the tests now pin the floor
  setting (calling, MQTT, orders, LED writes and BTU9-16 all on, credentials at `/etc/gvi-station/`). Those four
  files then gave 229 passed.
- Real Mosquitto ran: the ACL tests in `test_link_broker.py` passed, not skipped.
- Skipped: `test_schema_valid` (no `VDA5050/` clone on this PC) and `test_contract_copy` (no `gvievo-01/` clone). Both run once the clones from section 4 are here.
- C6 also had to make `dump_dom` serve `file://` pages over loopback HTTP: the Chromium snap has its own `/tmp` and
  cannot open pytest's files.

## 6. Steps on this PC (sudo, by a person)

Run in this order. Steps P1 work with the Ethernet cable out. Commands assume the repo at
`/home/gvipc-evo-sta/gvievo-sta`.

### P1. Software (no hardware needed)

1. `sudo apt update && sudo apt install python3-pip mosquitto mosquitto-clients`. **Done.**
2. `sudo systemctl disable --now mosquitto` until C5's config is in place: the stock config listens on localhost. **Done.**
3. `python3 -m pip install --user -r requirements-station.txt -r requirements-dev.txt`, as the station user, without
   `sudo` (D2). **Done** by hand (`requirements-dev.txt` does not exist yet). `paho-mqtt==2.1.0` must come from pip:
   Ubuntu's `python3-paho-mqtt` is 1.5.1, which has no `CallbackAPIVersion`. Never install that apt package: it would
   be shadowed by `~/.local` for the station user, but not for root or other users.
4. `echo 'net.ipv4.ip_unprivileged_port_start=502' | sudo tee /etc/sysctl.d/60-gvi-modbus-sim.conf && sudo sysctl --system` (D7).
5. A browser: `sudo apt install chromium-browser` (a snap) or Google Chrome's `.deb`. For D3, a minimal desktop
   with auto-login and a kiosk start-up entry.
6. `sudo timedatectl set-timezone Asia/Jakarta` (D4, once confirmed).
7. After C1 to C6: `python3 -m pytest -q`. All pass. Note which tests used real Mosquitto: the ACL tests must
   run, not skip.

### P2. Broker (after C5)

1. `sudo mkdir -p /etc/mosquitto/gvi /etc/gvi-station`.
2. Copy the ACL and the conf as C5 says. Copy `passwd` and `station-mqtt.json` from section 4.
3. `sudo chown root:mosquitto /etc/mosquitto/gvi/* && sudo chmod 640 /etc/mosquitto/gvi/*`
4. `sudo chown root:gvipc-evo-sta /etc/gvi-station/station-mqtt.json && sudo chmod 640 /etc/gvi-station/station-mqtt.json`
5. `sudo systemctl edit mosquitto` with `broker/mosquitto.override.conf`.
6. Firewall:
   `sudo ufw allow in on br0 proto tcp from 192.168.2.110 to 192.168.2.250 port 1883 comment 'GVI MQTT agv1'`,
   the same for `192.168.2.120` (agv2), then `sudo ufw status verbose`. Default incoming must be deny.
   Modbus to the modules is outbound and needs no rule.

### P3. Cut-over (the floor stops for this)

This PC keeps `192.168.2.250` (D10), so no address moves.

1. On the Windows PC: stop the station with Ctrl+C (LEDs off). Then, in an administrator PowerShell,
   `Stop-Service mosquitto; Set-Service mosquitto -StartupType Disabled`. Copy `state\` again only if a call was
   made after the copy of 2026-11-24.
2. On the AGV (D11): `broker_host` `192.168.2.250`, then restart its station bridge.
3. On this PC: in the netplan file, `br0` gets `ignore-carrier: true` and `stp: false` (D8). `sudo netplan try` from
   this PC's own console, since the Windows PC's SSH runs over this bridge.
4. `sudo systemctl enable --now mosquitto`, then `ss -ltnp | grep 1883` shows `192.168.2.250:1883` and nothing else.
5. Broker checks B1 to B12 from CODING-PLAN section 11.5, in full, on this PC. B5 to B10 were never done on Windows.
   B6 now tests the `ufw` rule: the Windows PC at `.5` is a good "other LAN address".
6. The AGV connects: the station's screen shows AGV1 online, and `mosquitto_sub -u watch` shows its `state`.
7. Monitor only: with `calling.enabled` false in a copy of the config, `python3 app.py that-copy.json`. All 13
   modules online.
8. Then `scripts/start-station.sh` with the committed config. Watch one MRU and one BTU call end to end, with the AGV
   bridge connected, as the last Windows run did. Check that the LEDs go off on Ctrl+C, and after `kill -TERM`.
9. Only after that: enable `gvi-station.service` (D5), and reboot once to prove the whole chain starts.

## 7. Done when

- The station starts on this PC with the committed config and serves a real MRU and BTU call.
- `pytest` passes on this PC, with the real-Mosquitto ACL tests running.
- B1 to B12 pass on this PC and are recorded in CODING-PLAN section 11.5.
- Ctrl+C, `SIGTERM` and closing the terminal all switch the LEDs off.
- The README describes this PC, and nothing in it tells a person to run a Windows command.
