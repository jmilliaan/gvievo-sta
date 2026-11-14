"""S7 W2 and W3, approval DIO-WRITE-1: switches each LED output on, then off, once, with a person watching.

THIS CHANGES PHYSICAL OUTPUTS on the modules in the config. Stop the app first. Stand at the LEDs and know how to
cut output power. Only the four outputs named MRUn.LED can be touched, and each one needs a typed confirmation.

  python3.11 tools/first_write.py MRU1
  python3.11 tools/first_write.py all
"""
import argparse
import itertools
import json
import signal
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import DO_COUNT, FC_READ_OUTPUTS, MODBUS_PORT, load_config, read_bits  # noqa: E402
from station.config import LED_CHANNELS, LED_RE, MRU_MACHINES as MACHINES  # noqa: E402
from station.core import AlreadyRunning, acquire_lock  # noqa: E402
from station.dio_write import write_coil  # noqa: E402
from station.orders import utc_stamp  # noqa: E402

HOLD_S = 2.0


class Refused(RuntimeError):
    """A precondition failed, and nothing was written."""


def led_outputs(config):
    """{machine: (ip, channel)} for the four MRU LEDs. BTU and STU LEDs are skipped: DIO-WRITE-1 never covered them.
    Anything else in the config is refused, not skipped."""
    outputs = {}
    for module in config["modules"]:
        for channel, name in enumerate(module["do"]):
            if not name:
                continue
            match = LED_RE.match(name)
            if match and match.group(1).startswith(("BTU", "STU")):
                continue
            if not match or channel not in LED_CHANNELS:
                raise Refused(f"{module['ip']} DO{channel:X} is named {name}: this script only knows MRUn.LED on DO0 or DO6")
            outputs[match.group(1)] = (module["ip"], channel)
    if sorted(outputs) != list(MACHINES):
        raise Refused(f"expected four LEDs in the config, found {sorted(outputs)}")
    return outputs


def _folder(config, key, default, app_dir):
    path = Path(config.get("calling", {}).get(key, default))
    return path if path.is_absolute() else Path(app_dir) / path


def _check_app_is_stopped(config):
    # With calling off the app takes no lock, so its web port is the only sign that it is polling the modules.
    host = "127.0.0.1" if config["host"] == "0.0.0.0" else config["host"]
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex((host, config["port"])) == 0:
            raise Refused(f"something is listening on {host}:{config['port']}. Stop the app first: one client per module")


def _check_call_list_is_empty(state_dir):
    path = state_dir / "calls.json"
    if not path.exists():
        return
    try:
        open_calls = json.loads(path.read_text(encoding="utf-8"))["calls"]
    except (ValueError, KeyError, TypeError) as error:
        raise Refused(f"{path} could not be read: {error}") from error
    if open_calls:
        raise Refused(f"{path} has {len(open_calls)} open call(s). The call list must be empty first")


class _Output:
    """One LED on its own connection. Every step that fails is recorded, so the person sees all of them."""

    def __init__(self, ip, channel, timeout_s, say):
        self.ip, self.channel, self.timeout_s, self.say = ip, channel, timeout_s, say
        self.sock = None
        self.numbers = itertools.count(1)
        self.problems = []

    def connect(self):
        self.close()
        self.sock = socket.create_connection((self.ip, MODBUS_PORT), timeout=self.timeout_s)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock = None

    def _next(self):
        return next(self.numbers) & 0xFFFF

    def read(self):
        return read_bits(self.sock, self._next(), FC_READ_OUTPUTS, DO_COUNT)

    def write(self, on):
        write_coil(self.sock, self._next(), self.channel, on)

    def switch_off(self):
        """Tried again on a new connection if the first attempt fails. True once it has read back off."""
        for attempt in (1, 2):
            try:
                if attempt == 2:
                    self.connect()
                self.write(False)
                if not self.read()[self.channel]:
                    return True
                self.problems.append("read back on after the off write")
            except (OSError, ValueError, AttributeError) as error:
                self.problems.append(f"off write: {error}")
        return False


def _exercise(machine, name, ip, channel, led_channels, config, ask, say, hold_s):
    output = _Output(ip, channel, config["timeout_s"], say)
    wrote = False
    off_ok = None
    lit = None
    try:
        output.connect()
        before = output.read()
        already_on = [c for c in led_channels if before[c]]
        if already_on:
            names = ", ".join(f"DO{c:X}" for c in already_on)
            raise Refused(f"{ip}: mapped output already on: {names}. Explain that before going on (W1)")
        for other, on in enumerate(before):
            if on:
                say(f"  Note: {ip} DO{other:X} is on. It is not mapped, and this script will not touch it.")
        wrote = True
        say(f"  {name}: on")
        output.write(True)
        during = output.read()
        if not during[channel]:
            output.problems.append("read back off after the on write")
        changed = [c for c in range(DO_COUNT) if c != channel and during[c] != before[c]]
        if changed:
            output.problems.append("another output changed: " + ", ".join(f"DO{c:X}" for c in changed))
        time.sleep(hold_s)
        lit = ask(f"  Did {name} light, and nothing else? Type y or n: ").strip().lower() == "y"
        if not lit:
            output.problems.append("the person at the LEDs did not see it light")
    except (OSError, ValueError) as error:
        output.problems.append(f"on write: {error}")
    finally:
        if wrote:
            say(f"  {name}: off")
            off_ok = output.switch_off()
            if not off_ok:
                say(f"  *** {name} MAY STILL BE ON. Check it, and cut output power if needed. ***")
        output.close()
    return {"machine": machine, "ip": ip, "channel": channel, "wrote": wrote, "lit": lit, "off_read_back": off_ok,
            "problems": output.problems, "passed": bool(wrote and lit and off_ok and not output.problems)}


def _log(log_dir, record):
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(log_dir / "first_write.log", "a", encoding="utf-8") as file:
        file.write(json.dumps({"t": utc_stamp(datetime.now(timezone.utc)), **record}) + "\n")


def run(config, machines, ask=input, say=print, hold_s=HOLD_S, app_dir=ROOT):
    """Results for each output tried, in order. Stops at the first output that does not pass."""
    outputs = led_outputs(config)
    _check_app_is_stopped(config)
    state_dir = _folder(config, "state_dir", "state", app_dir)
    log_dir = _folder(config, "log_dir", "logs", app_dir)
    lock = acquire_lock(state_dir)
    results = []
    try:
        _check_call_list_is_empty(state_dir)
        for machine in machines:
            ip, channel = outputs[machine]
            name = f"{machine}.LED"
            led_channels = [c for m, (i, c) in outputs.items() if i == ip]
            answer = ask(f"{name} is {ip} DO{channel:X}. Type {name} to switch it on for {hold_s:g} s, anything else to stop: ")
            if answer.strip() != name:
                say("Stopped. Nothing more was written.")
                break
            result = _exercise(machine, name, ip, channel, led_channels, config, ask, say, hold_s)
            results.append(result)
            _log(log_dir, result)
            say(f"  {name}: {'PASS' if result['passed'] else 'FAIL'} {'; '.join(result['problems'])}".rstrip())
            if not result["passed"]:
                say("Stopped at the first failure.")
                break
    finally:
        lock.close()
    return results


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("machine", choices=[*MACHINES, "all"])
    parser.add_argument("--config", default=str(ROOT / "config.json"))
    parser.add_argument("--hold", type=float, default=HOLD_S, help="seconds each output stays on")
    args = parser.parse_args(argv)
    signal.signal(signal.SIGBREAK, _interrupt)
    print("DIO-WRITE-1: this switches real outputs. Stand at the LEDs, and know how to cut output power.", flush=True)
    machines = list(MACHINES) if args.machine == "all" else [args.machine]
    try:
        results = run(load_config(args.config), machines, hold_s=args.hold)
    except (Refused, AlreadyRunning) as error:
        raise SystemExit(f"Refused, nothing written: {error}") from error
    except KeyboardInterrupt:
        raise SystemExit("Interrupted. The output in progress was switched off first: check the LED.") from None
    if len(results) != len(machines) or not all(r["passed"] for r in results):
        raise SystemExit(1)
    print("All passed. Record the result in section 21 of docs/CODING-PLAN.md.", flush=True)


if __name__ == "__main__":
    main()
