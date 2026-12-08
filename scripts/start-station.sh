#!/bin/bash
# Starts the station: checks the network, starts the Mosquitto service if it is stopped, then runs app.py.
# The Ubuntu version of start-station.ps1, with the same checks in the same order.
#   scripts/start-station.sh               check, then start
#   scripts/start-station.sh --check-only  report what it finds and start nothing
#   scripts/start-station.sh other.json    use another config (also with --check-only)
set -u

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repo root: this script is in scripts/
cd "$here" || exit 1
python=/usr/bin/python3  # Ubuntu's own Python, packages in ~/.local (handover plan, D2)

check_only=0
config="$here/config.json"
for arg in "$@"; do
    case "$arg" in
        -c|--check-only|-CheckOnly) check_only=1 ;;
        -h|--help) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) config="$arg" ;;
    esac
done

red=$'\e[31m' yellow=$'\e[33m' plain=$'\e[0m'
[ -t 1 ] || { red=""; yellow=""; plain=""; }

stop_with() {
    echo "${red}NOT STARTED: $1${plain}"
    exit 1
}

port_answers() {  # host port: true if something accepts a TCP connection within 1 s
    timeout 1 bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null
}

[ -f "$config" ] || stop_with "no config file at $config."
# 0. The whole config and the saved state, as the station would read them (hardening plan M1). Reads only.
"$python" "$here/app.py" --check "$config" || stop_with "the config check above found an error."
# One line: app host, app port, whether MQTT is used, broker host, broker port.
read -r app_host app_port use_broker broker_host broker_port < <("$python" -I - "$config" <<'EOF'
import json, sys
config = json.load(open(sys.argv[1], encoding="utf-8"))
calling = config.get("calling") or {}
mqtt = calling.get("mqtt") or {}
use = calling.get("enabled") is True and mqtt.get("enabled") is True
print(config["host"], config["port"], "yes" if use else "no", mqtt.get("host", "-"), mqtt.get("port", "-"))
EOF
) || stop_with "$config could not be read."

# 1. The app's own port: a second copy would turn one press into two trips.
[ "$app_host" = "0.0.0.0" ] && app_host=127.0.0.1
if port_answers "$app_host" "$app_port"; then
    stop_with "something already answers on $app_host:$app_port. The station is probably running already."
fi
echo "App port $app_port: free"

if [ "$use_broker" = "yes" ]; then
    # 2. Mosquitto binds to this address, and stops at once if the PC doesn't have it.
    if ! ip -4 -o addr show | awk '{print $4}' | cut -d/ -f1 | grep -qxF "$broker_host"; then
        stop_with "this PC does not have $broker_host. Check the Ethernet cables and the switch, and that br0 has the address (ip -4 addr show br0)."
    fi
    echo "Address $broker_host: present"

    # 3. The broker.
    if port_answers "$broker_host" "$broker_port"; then
        echo "Broker $broker_host:$broker_port: running"
    elif [ "$check_only" = 1 ]; then
        echo "${yellow}Broker $broker_host:$broker_port: NOT running (service $(systemctl is-active mosquitto))${plain}"
    else
        echo "Broker not running. Starting the Mosquitto service: sudo asks for your password."
        sudo systemctl start mosquitto || stop_with "the Mosquitto service was not started."
        for _ in $(seq 20); do
            port_answers "$broker_host" "$broker_port" && break
            sleep 0.5
        done
        port_answers "$broker_host" "$broker_port" ||
            stop_with "Mosquitto did not start. Its log: /var/log/mosquitto/mosquitto.log, and: journalctl -u mosquitto"
        echo "Broker $broker_host:$broker_port: running"
    fi
else
    echo "MQTT is off in $(basename "$config"): no broker needed"
fi

if [ "$check_only" = 1 ]; then
    echo "Check only: nothing started."
    exit 0
fi

# 4. The station, in this terminal. exec, so Ctrl+C, a closed terminal or a kill reach app.py itself and the LEDs
# are switched off first.
echo "Starting the station. Stop it with Ctrl+C."
if [ "$config" = "$here/config.json" ]; then
    exec "$python" "$here/app.py"
fi
exec "$python" "$here/app.py" "$config"
