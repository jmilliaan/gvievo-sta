#!/bin/bash
# Adds the agv2 login to the station's Mosquitto and installs the contract v1.6 ACL (responses, agv2). Run once, on the
# station PC, as the station user: sudo asks for the password. It restarts Mosquitto at the end, so AGV 1 and the
# station drop off the broker for a few seconds and reconnect by themselves.
#   scripts/add-agv2-to-broker.sh
#
# The new password never appears on a command line or on the screen. It is written to
# ~/handover-from-windows/agv2-mqtt.json (mode 0600), in the same form as the AGV's ~/.amr/station-mqtt.json. Copy that
# file to AGV 2 as ~/.amr/station-mqtt.json; the AGV-2 side sets its own permissions.
# Run again only to replace agv2's password: the old agv2 line is removed first.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
passwd_file=/etc/mosquitto/gvi/passwd
acl_file=/etc/mosquitto/gvi/acl
out_dir="$HOME/handover-from-windows"
out="$out_dir/agv2-mqtt.json"
stamp="$(date +%Y%m%d-%H%M%S)"

command -v mosquitto_passwd >/dev/null || { echo "mosquitto_passwd not found (apt install mosquitto)"; exit 1; }
sudo test -f "$passwd_file" || { echo "no $passwd_file: set up the broker first (CODING-PLAN section 11)"; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
chmod 700 "$work"

# 1. A new password, kept only in a private file.
umask 077
mkdir -p "$out_dir"
python3 -I -c '
import json, secrets, sys
password = secrets.token_urlsafe(24)
json.dump({"username": "agv2", "password": password}, open(sys.argv[1], "w"))
open(sys.argv[2], "w").write("agv2:" + password + "\n")
' "$out" "$work/agv2.plain"
chmod 600 "$out"

# 2. Hash it with this PC's own mosquitto_passwd (2.0.x: the hash Mosquitto here can read), in the private folder.
mosquitto_passwd -U "$work/agv2.plain"
hashed="$(cat "$work/agv2.plain")"

# 3. The broker's files: backups first, then agv2's line replaced, then the v1.6 ACL.
sudo cp -p "$passwd_file" "$passwd_file.before-agv2-$stamp"
sudo cp -p "$acl_file" "$acl_file.before-v1.6-$stamp"
{ sudo grep -v '^agv2:' "$passwd_file" || true; printf '%s\n' "$hashed"; } > "$work/passwd.new"
sudo install -m 640 -o root -g mosquitto "$work/passwd.new" "$passwd_file"
sudo install -m 640 -o root -g mosquitto "$here/broker/acl.example" "$acl_file"
echo "Users in $passwd_file now: $(sudo cut -d: -f1 "$passwd_file" | tr '\n' ' ')"

# 4. Restart, and check that it listens again.
sudo systemctl restart mosquitto
for _ in $(seq 20); do
    timeout 1 bash -c 'exec 3<>/dev/tcp/192.168.2.250/1883' 2>/dev/null && break
    sleep 0.5
done
if timeout 1 bash -c 'exec 3<>/dev/tcp/192.168.2.250/1883' 2>/dev/null; then
    echo "Mosquitto is back on 192.168.2.250:1883."
else
    echo "Mosquitto did not come back: journalctl -u mosquitto, /var/log/mosquitto/mosquitto.log."
    echo "To undo: sudo cp -p $passwd_file.before-agv2-$stamp $passwd_file;" \
         "sudo cp -p $acl_file.before-v1.6-$stamp $acl_file; sudo systemctl restart mosquitto"
    exit 1
fi
echo "agv2's credentials: $out (mode 0600). Copy it to AGV 2 as ~/.amr/station-mqtt.json."
