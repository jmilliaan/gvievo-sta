"""Parses and strictly checks the `calling` block. Read only when calling.enabled is true."""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

_MACHINE = r"(MRU[1-4]|BTU1[7-9]|BTU2[0-4])"
_WIRED = r"(MRU[1-4]|BTU9|BTU1[0-9]|BTU2[0-4])"  # BTU9-16: buttons wired, not served yet (BTU9-16-PLAN.md)
BUTTON_RE = re.compile(rf"^{_WIRED}\.([ABCEFG])$")
LED_RE = re.compile(rf"^{_MACHINE}\.LED$")
SERIAL_RE = re.compile(r"^agv[0-9]+$")
MRU_MACHINES = ("MRU1", "MRU2", "MRU3", "MRU4")
BTU_MACHINES = tuple(f"BTU{number}" for number in range(17, 25))
MACHINES = MRU_MACHINES + BTU_MACHINES
WIRED_ONLY = tuple(f"BTU{number}" for number in range(9, 17))  # read and logged, never a call: no LEDs, no contract yet
TYPES = "ABCEFG"
LED_CHANNELS = (0, 6)  # MRU. A BTU has one fixed output: BTU17 is DO4, up to BTU24 on DO11 (hex B), the last output. Nothing is on DO0 to DO3

SHAPE = {
    "enabled": None,
    "state_dir": None,
    "log_dir": None,
    "press": {"min_on_s": None, "release_s": None, "held_warn_s": None},
    "mqtt": {"enabled": None, "host": None, "port": None, "credentials_file": None},
    "dispatch": {"send_orders": None,
                 "mru": {"calls": None, "pair_wait_s": None},
                 "btu": {"calls": None, "pair_wait_s": None}},
    "agvs": [{"serial": None, "manufacturer": None, "home_node": None, "attach_node": None}],
    "leds": {"write_enabled": None, "blink_on_s": None, "blink_off_s": None, "cycle_warn": None},
}


class ConfigError(ValueError):
    pass


class WriteNotApproved(RuntimeError):
    """Raised by dio_write, here so that a read-only run can catch it without importing dio_write."""


@dataclass
class CallingConfig:
    state_dir: Path
    log_dir: Path
    min_on_s: float
    release_s: float
    held_warn_s: float
    mqtt_enabled: bool
    mqtt_host: str
    mqtt_port: int
    credentials_file: str
    send_orders: bool  # calling.dispatch.send_orders: any order to the AGV at all, MRU or BTU
    mru_calls: bool  # calling.dispatch.mru.calls: an MRU1-4 press makes a call. Off: press_not_served
    pair_wait_s: float  # calling.dispatch.mru.pair_wait_s. 0: every MRU call goes alone, at once
    btu_calls: bool  # calling.dispatch.btu.calls: a BTU17-24 press makes a call (contract v1.3). Off: press_not_served
    btu_pair_wait_s: float  # calling.dispatch.btu.pair_wait_s. 0: every BTU call goes alone, at once
    agvs: list
    write_enabled: bool
    blink_on_s: float
    blink_off_s: float
    cycle_warn: int
    buttons: dict      # {ip: {channel: (machine, type)}}
    leds: dict         # {ip: {channel: machine}}
    machines: tuple    # the machines in this config, in screen order
    username: str = field(default="", repr=False)
    password: str = field(default="", repr=False)

    def public_dict(self):
        """For the start-up log. Never holds a password."""
        return {
            "state_dir": str(self.state_dir), "log_dir": str(self.log_dir), "min_on_s": self.min_on_s,
            "release_s": self.release_s, "held_warn_s": self.held_warn_s, "mqtt_enabled": self.mqtt_enabled,
            "mqtt_host": self.mqtt_host, "mqtt_port": self.mqtt_port, "send_orders": self.send_orders,
            "mru": {"calls": self.mru_calls, "pair_wait_s": self.pair_wait_s},
            "btu": {"calls": self.btu_calls, "pair_wait_s": self.btu_pair_wait_s},
            "agvs": self.agvs, "write_enabled": self.write_enabled, "blink_on_s": self.blink_on_s,
            "blink_off_s": self.blink_off_s, "cycle_warn": self.cycle_warn,
        }


def _check_shape(node, shape, where):
    if isinstance(shape, dict):
        if not isinstance(node, dict):
            raise ConfigError(f"{where}: expected an object")
        for key in node:
            if key not in shape:
                raise ConfigError(f"{where}.{key}: unknown key")
        for key, sub in shape.items():
            if key not in node:
                raise ConfigError(f"{where}.{key}: missing")
            if sub is not None:
                _check_shape(node[key], sub, f"{where}.{key}")
    elif isinstance(shape, list):
        if not isinstance(node, list):
            raise ConfigError(f"{where}: expected a list")
        for index, item in enumerate(node):
            _check_shape(item, shape[0], f"{where}[{index}]")


def _number(block, key, where, minimum):
    value = block[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}.{key}: expected a number")
    if value < minimum:
        raise ConfigError(f"{where}.{key}: must be at least {minimum}")
    return value


def _flag(block, key, where):
    if not isinstance(block[key], bool):
        raise ConfigError(f"{where}.{key}: expected true or false")
    return block[key]


def _led_channels(machine):
    return LED_CHANNELS if machine in MRU_MACHINES else (BTU_MACHINES.index(machine) + 4,)  # BTU17 is DO4: nothing on DO0 to DO3


def _io_maps(config):
    """The MRUs are always required. BTU17-24 are all there or all absent, and so are the BTU9-16 buttons."""
    buttons, leds = {}, {}
    seen = {}
    lamps = {}
    button_module = {}
    for module in config["modules"]:
        ip = module["ip"]
        buttons[ip], leds[ip] = {}, {}
        for channel, name in enumerate(module["di"]):
            if not name:
                continue
            match = BUTTON_RE.match(name)
            if not match:
                raise ConfigError(f"{ip} DI {channel:X}: {name} is not a button name (MRU1 to MRU4, BTU9 to BTU24, A B C E F G)")
            if name in seen:
                raise ConfigError(f"{name} is on two channels")
            seen[name] = True
            # Two buttons held at once are only noticed within one module's sample.
            if button_module.setdefault(match.group(1), ip) != ip:
                raise ConfigError(f"{name}: all of a machine's buttons must be on one module")
            buttons[ip][channel] = (match.group(1), match.group(2))
        for channel, name in enumerate(module["do"]):
            if not name:
                continue
            match = LED_RE.match(name)
            if not match:
                raise ConfigError(f"{ip} DO {channel:X}: {name} is not an LED name (MRU1.LED to MRU4.LED, BTU17.LED to BTU24.LED)")
            allowed = _led_channels(match.group(1))
            if channel not in allowed:
                raise ConfigError(f"{ip} DO {channel:X}: {name} must be on channel {' or '.join(map(str, allowed))}")
            if match.group(1) in lamps:
                raise ConfigError(f"{name} is on two channels")
            lamps[match.group(1)] = True
            leds[ip][channel] = match.group(1)
    has_btu = any(name.split(".")[0] in BTU_MACHINES for name in [*seen, *lamps])
    machines = MACHINES if has_btu else MRU_MACHINES
    wired = [name for name in seen if name.split(".")[0] in WIRED_ONLY]
    if wired and len(wired) != len(WIRED_ONLY) * len(TYPES):
        raise ConfigError(f"BTU9-16 buttons: found {len(wired)}, expected all {len(WIRED_ONLY) * len(TYPES)} or none")
    for machine in machines:
        for kind in TYPES:
            if f"{machine}.{kind}" not in seen:
                raise ConfigError(f"button {machine}.{kind} has no channel")
    if set(lamps) != set(machines):
        raise ConfigError(f"expected exactly one LED per machine, found {sorted(lamps)}")
    return buttons, leds, machines


def _credentials(mqtt, app_dir):
    path = Path(mqtt["credentials_file"])
    resolved = path.resolve()
    if resolved.is_relative_to(Path(app_dir).resolve()):
        raise ConfigError(f"calling.mqtt.credentials_file must be outside the repo directory: {path}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ConfigError(f"calling.mqtt.credentials_file: cannot read {path}: {error}") from error
    except ValueError as error:
        raise ConfigError(f"calling.mqtt.credentials_file: {path} is not valid JSON") from error
    for key in ("username", "password"):
        if not isinstance(doc.get(key), str) or not doc[key]:
            raise ConfigError(f"calling.mqtt.credentials_file: {path} has no {key}")
    return doc["username"], doc["password"]


def parse(config, app_dir):
    """A CallingConfig, or None when calling is absent or off. Raises ConfigError naming the key."""
    block = config.get("calling")
    if not block or block.get("enabled") is not True:
        return None
    _check_shape(block, SHAPE, "calling")

    press = block["press"]
    held = _number(press, "held_warn_s", "calling.press", 0)
    min_on = _number(press, "min_on_s", "calling.press", 0)
    if min_on >= held:
        raise ConfigError("calling.press.min_on_s: must be below held_warn_s")
    release = _number(press, "release_s", "calling.press", 0)

    leds_block = block["leds"]
    blink_on = _number(leds_block, "blink_on_s", "calling.leds", 0.5)
    blink_off = _number(leds_block, "blink_off_s", "calling.leds", 0.5)
    cycle_warn = _number(leds_block, "cycle_warn", "calling.leds", 0)

    agvs = block["agvs"]
    if len(agvs) != 1:
        raise ConfigError(f"calling.agvs: one entry today, found {len(agvs)}")
    for agv in agvs:
        if not isinstance(agv["serial"], str) or not SERIAL_RE.match(agv["serial"]):
            raise ConfigError(f"calling.agvs: serial {agv['serial']!r} must look like agv1")
        for key in ("manufacturer", "home_node", "attach_node"):
            if not isinstance(agv[key], str) or not agv[key] or "/" in agv[key]:
                raise ConfigError(f"calling.agvs: {key} {agv[key]!r} is not valid")

    mqtt = block["mqtt"]
    mqtt_enabled = _flag(mqtt, "enabled", "calling.mqtt")
    dispatch = block["dispatch"]
    send_orders = _flag(dispatch, "send_orders", "calling.dispatch")
    mru_calls = _flag(dispatch["mru"], "calls", "calling.dispatch.mru")
    pair_wait = _number(dispatch["mru"], "pair_wait_s", "calling.dispatch.mru", 0)
    btu_calls = _flag(dispatch["btu"], "calls", "calling.dispatch.btu")
    btu_pair_wait = _number(dispatch["btu"], "pair_wait_s", "calling.dispatch.btu", 0)
    if send_orders and not mqtt_enabled:
        raise ConfigError("calling.dispatch.send_orders needs calling.mqtt.enabled")
    username, password = _credentials(mqtt, app_dir) if mqtt_enabled else ("", "")

    buttons, leds, machines = _io_maps(config)
    if btu_calls and machines == MRU_MACHINES:
        raise ConfigError("calling.dispatch.btu.calls needs the BTU17-24 buttons and LEDs in modules")

    def folder(value):
        path = Path(value)
        return path if path.is_absolute() else Path(app_dir) / path

    return CallingConfig(
        state_dir=folder(block["state_dir"]), log_dir=folder(block["log_dir"]),
        min_on_s=min_on, release_s=release, held_warn_s=held,
        mqtt_enabled=mqtt_enabled, mqtt_host=mqtt["host"], mqtt_port=mqtt["port"],
        credentials_file=str(mqtt["credentials_file"]), send_orders=send_orders, mru_calls=mru_calls,
        pair_wait_s=pair_wait, btu_calls=btu_calls, btu_pair_wait_s=btu_pair_wait, agvs=agvs,
        write_enabled=_flag(leds_block, "write_enabled", "calling.leds"),
        blink_on_s=blink_on, blink_off_s=blink_off, cycle_warn=cycle_warn,
        buttons=buttons, leds=leds, machines=machines, username=username, password=password,
    )
