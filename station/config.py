"""Parses and strictly checks the `calling` block. Read only when calling.enabled is true."""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

_MACHINE = r"(MRU[1-4]|BTU[1-9]|BTU1[0-9]|BTU2[0-4]|STU[1-9]|STU10)"
BUTTON_RE = re.compile(rf"^{_MACHINE}\.([ABCEFG])$")
LED_RE = re.compile(rf"^{_MACHINE}\.LED$")
SERIAL_RE = re.compile(r"^agv[0-9]+$")
MRU_MACHINES = ("MRU1", "MRU2", "MRU3", "MRU4")
BTU_MACHINES = tuple(f"BTU{number}" for number in range(17, 25))
MACHINES = MRU_MACHINES + BTU_MACHINES
# BTU9-16 face BTU17-24 and share their stops (contract v1.4, docs/plans/BTU9-16-PLAN.md). Served only with
# calling.dispatch.btu.btu9_16_calls on, and only when their buttons and LEDs are all in the config.
BTU9_16 = tuple(f"BTU{number}" for number in range(9, 17))
# BTU9-16 LEDs on 192.168.2.43, owner's sheet of 2026-11-14 ("PL"). DO4, DO5, DOA and DOB are unused.
WIRED_LED_CHANNELS = {"BTU9": 0, "BTU10": 1, "BTU13": 2, "BTU14": 3, "BTU11": 6, "BTU12": 7, "BTU15": 8, "BTU16": 9}
# BTU1-8: AGV-02's row (owner, 2026-11-14), wired as BTU9-16 are: buttons on 192.168.2.31 (BTU1-4) and .32 (BTU5-8),
# LEDs on .33, owner's sheet of 2026-11-14. All 48 buttons and 8 LEDs, or none. Served by contract v1.6 (group ROW3,
# with STU1-6), with calling.dispatch.row3.calls on.
BTU1_8 = tuple(f"BTU{number}" for number in range(1, 9))
BTU1_8_LED_CHANNELS = {"BTU1": 0, "BTU2": 1, "BTU5": 2, "BTU6": 3, "BTU3": 6, "BTU4": 7, "BTU7": 8, "BTU8": 9}
# STU1-6: AGV-02's, facing BTU1-6 (owner, 2026-11-14). Buttons on 192.168.2.21 (STU1-4, 32 DI) and .22 (STU5-6, DI 0-5
# and 8-D), LEDs on .22's outputs as wired (owner, 2026-12-23: STU1 is on DO1 and DO0 is empty; the sheet of 2026-11-14
# had each one output lower). Each STU's six inputs are taken as A B C E F G, as on a BTU. All 36 buttons and 6 LEDs, or none. Served by contract v1.6 (group ROW3), with calling.dispatch.row3.calls on.
STU1_6 = tuple(f"STU{number}" for number in range(1, 7))
STU1_6_LED_CHANNELS = {"STU1": 1, "STU2": 2, "STU3": 3, "STU4": 7, "STU5": 8, "STU6": 9}
# STU7-10: AGV-02's, release and take with the U-turn on the AGV, like MRU1-4 (contract v1.6, group STU). Sheet of
# 2026-11-14 (tools/stu7_10_button_log.py): buttons on 192.168.2.12 (STU7 DI 0-5, STU8 DI 8-D) and .13 (STU9, STU10),
# LEDs on .12 DO0 (STU7) and DO6 (STU8), .13 DO0 (STU9) and DO6 (STU10). All 24 buttons and 4 LEDs, or none.
STU7_10 = ("STU7", "STU8", "STU9", "STU10")
STU7_10_LED_CHANNELS = {"STU7": 0, "STU8": 6, "STU9": 0, "STU10": 6}
# AGV-02's rows, each all there or all absent: (name, machines, {machine: LED output}).
SOUTH_ROWS = (("BTU1-8", BTU1_8, BTU1_8_LED_CHANNELS), ("STU1-6", STU1_6, STU1_6_LED_CHANNELS),
              ("STU7-10", STU7_10, STU7_10_LED_CHANNELS))
ROW3 = BTU1_8 + STU1_6  # one swap stop each, R3-1 to R3-14 (contract v1.6 section 2a)
TYPES = "ABCEFG"
SERVABLE = MACHINES + BTU9_16 + ROW3 + STU7_10  # every machine an order can name, and so every machine an AGV can be given
LED_CHANNELS = (0, 6)  # MRU. A BTU has one fixed output: BTU17 is DO4, up to BTU24 on DO11 (hex B), the last output. Nothing is on DO0 to DO3

_OPTIONAL = object()  # a key that may be left out
# The AGV profiles' monitor.bus_v_warn_low and bus_v_trip_low (agv-01 and agv-02, 2026-12-03). 46.0 is still the AGV
# side's placeholder until the owner sets it from the battery BMS cut-off.
SUPPLY_WARN_LOW_V = 48.0
SUPPLY_TRIP_LOW_V = 46.0


class _Optional:
    """A block that may be left out. When it is there, its keys are checked like any other block."""

    def __init__(self, shape):
        self.shape = shape


SHAPE = {
    "enabled": None,
    "state_dir": None,
    "log_dir": None,
    "press": {"min_on_s": None, "release_s": None, "held_warn_s": None},
    "mqtt": {"enabled": None, "host": None, "port": None, "credentials_file": None},
    "dispatch": {"send_orders": None,
                 "mru": {"calls": None, "pair_wait_s": None},
                 "btu": {"calls": None, "pair_wait_s": None, "btu9_16_calls": None},
                 # contract v1.6: BTU1-8 and STU1-6 (ROW3) and STU7-10 (STU). Left out: off. pair_wait_s left out: 0
                 "row3": _Optional({"calls": None, "pair_wait_s": _OPTIONAL}),
                 "stu": _Optional({"calls": None, "pair_wait_s": _OPTIONAL})},
    # machines: the machines this AGV serves. Needed with two or more AGVs. With one, leaving it out means all.
    # one_machine_per_order: never a pair for this AGV (contract v1.6 section 2a, agv2). Left out: false.
    # can_serve_all: the Layanan tab may give this AGV every machine (contract v1.6 section 15). Left out: false. On only
    # once the AGV's own profile runs all four groups and it has driven every circuit on the floor.
    "agvs": [{"serial": None, "manufacturer": None, "home_node": None, "attach_node": None, "machines": _OPTIONAL,
              "one_machine_per_order": _OPTIONAL, "can_serve_all": _OPTIONAL}],
    "leds": {"write_enabled": None, "blink_on_s": None, "blink_off_s": None, "cycle_warn": None},
    # Screen colour of each AGV's drive voltage (owner, 2026-12-03). Display only: the station decides nothing from it.
    # Copies of monitor.bus_v_warn_low and bus_v_trip_low in the AGVs' profiles/agv-0x.json: change them together.
    # Left out: 48.0 and 46.0.
    "agv_supply": _Optional({"warn_low_v": None, "trip_low_v": None}),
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
    btu9_16_calls: bool  # calling.dispatch.btu.btu9_16_calls: BTU9-16 presses make calls too (contract v1.4)
    agvs: list
    write_enabled: bool
    blink_on_s: float
    blink_off_s: float
    cycle_warn: int
    buttons: dict      # {ip: {channel: (machine, type)}}
    leds: dict         # {ip: {channel: machine}}
    machines: tuple    # the machines in this config, in screen order
    owner: dict = field(default_factory=dict)  # {machine: serial}: the AGV that serves each machine
    row3_calls: bool = False  # calling.dispatch.row3.calls: a BTU1-8 or STU1-6 press makes a call (contract v1.6)
    stu_calls: bool = False  # calling.dispatch.stu.calls: an STU7-10 press makes a call (contract v1.6)
    row3_pair_wait_s: float = 0  # calling.dispatch.row3.pair_wait_s. 0: every ROW3 call goes alone, at once
    stu_pair_wait_s: float = 0  # calling.dispatch.stu.pair_wait_s. 0: every STU7-10 call goes alone, at once
    supply_warn_low_v: float = SUPPLY_WARN_LOW_V  # calling.agv_supply.warn_low_v: amber below this, AGV stopped
    supply_trip_low_v: float = SUPPLY_TRIP_LOW_V  # calling.agv_supply.trip_low_v: red below this, AGV stopped
    username: str = field(default="", repr=False)
    password: str = field(default="", repr=False)

    def public_dict(self):
        """For the start-up log. Never holds a password."""
        return {
            "state_dir": str(self.state_dir), "log_dir": str(self.log_dir), "min_on_s": self.min_on_s,
            "release_s": self.release_s, "held_warn_s": self.held_warn_s, "mqtt_enabled": self.mqtt_enabled,
            "mqtt_host": self.mqtt_host, "mqtt_port": self.mqtt_port, "send_orders": self.send_orders,
            "mru": {"calls": self.mru_calls, "pair_wait_s": self.pair_wait_s},
            "btu": {"calls": self.btu_calls, "pair_wait_s": self.btu_pair_wait_s, "btu9_16_calls": self.btu9_16_calls},
            "row3": {"calls": self.row3_calls, "pair_wait_s": self.row3_pair_wait_s},
            "stu": {"calls": self.stu_calls, "pair_wait_s": self.stu_pair_wait_s},
            "agvs": self.agvs, "write_enabled": self.write_enabled, "blink_on_s": self.blink_on_s,
            "blink_off_s": self.blink_off_s, "cycle_warn": self.cycle_warn,
            "agv_supply": {"warn_low_v": self.supply_warn_low_v, "trip_low_v": self.supply_trip_low_v},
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
                if sub is _OPTIONAL or isinstance(sub, _Optional):
                    continue
                raise ConfigError(f"{where}.{key}: missing")
            if isinstance(sub, _Optional):
                _check_shape(node[key], sub.shape, f"{where}.{key}")
            elif sub is not None and sub is not _OPTIONAL:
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
    if machine in WIRED_LED_CHANNELS:
        return (WIRED_LED_CHANNELS[machine],)
    for _, _, channels in SOUTH_ROWS:
        if machine in channels:
            return (channels[machine],)
    return LED_CHANNELS if machine in MRU_MACHINES else (BTU_MACHINES.index(machine) + 4,)  # BTU17 is DO4: nothing on DO0 to DO3


def _io_maps(config):
    """The MRUs are always required. BTU17-24 are all there or all absent, and so are the BTU9-16, BTU1-8, STU1-6 and
    STU7-10 buttons."""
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
                raise ConfigError(f"{ip} DI {channel:X}: {name} is not a button name (MRU1 to MRU4, BTU1 to BTU24, STU1 to STU10, A B C E F G)")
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
                raise ConfigError(f"{ip} DO {channel:X}: {name} is not an LED name (MRU1.LED to MRU4.LED, BTU1.LED to BTU24.LED, STU1.LED to STU10.LED)")
            allowed = _led_channels(match.group(1))
            if channel not in allowed:
                raise ConfigError(f"{ip} DO {channel:X}: {name} must be on channel {' or '.join(map(str, allowed))}")
            if match.group(1) in lamps:
                raise ConfigError(f"{name} is on two channels")
            lamps[match.group(1)] = True
            leds[ip][channel] = match.group(1)
    has_btu = any(name.split(".")[0] in BTU_MACHINES for name in [*seen, *lamps])
    machines = MACHINES if has_btu else MRU_MACHINES
    wired = [name for name in seen if name.split(".")[0] in BTU9_16]
    if wired and len(wired) != len(BTU9_16) * len(TYPES):
        raise ConfigError(f"BTU9-16 buttons: found {len(wired)}, expected all {len(BTU9_16) * len(TYPES)} or none")
    for machine in machines:
        for kind in TYPES:
            if f"{machine}.{kind}" not in seen:
                raise ConfigError(f"button {machine}.{kind} has no channel")
    later = {machine for _, row, _ in SOUTH_ROWS for machine in row}
    served = {machine for machine in lamps if machine not in BTU9_16 and machine not in later}
    if served != set(machines):
        raise ConfigError(f"expected exactly one LED per machine, found {sorted(served)}")
    wired_lamps = set(lamps) & set(BTU9_16)
    if wired_lamps and (wired_lamps != set(BTU9_16) or not wired):
        raise ConfigError(f"BTU9-16 LEDs: found {sorted(wired_lamps)}, expected all 8 or none, and their buttons")
    if wired_lamps:
        if not has_btu:
            raise ConfigError("BTU9-16 LEDs need the BTU17-24 buttons and LEDs too: they share the stops")
        machines = machines + BTU9_16  # on the screen, servable once btu9_16_calls is on
    for label, row, _ in SOUTH_ROWS:
        pressed = [name for name in seen if name.split(".")[0] in row]
        if pressed and len(pressed) != len(row) * len(TYPES):
            raise ConfigError(f"{label} buttons: found {len(pressed)}, expected all {len(row) * len(TYPES)} or none")
        lit = set(lamps) & set(row)
        if lit and (lit != set(row) or not pressed):
            raise ConfigError(f"{label} LEDs: found {sorted(lit)}, expected all {len(row)} or none, and their buttons")
        if lit:
            machines = machines + row  # on the screen; a call with its group's calls switched on
    return buttons, leds, machines


def _owners(agvs, machines):
    """{machine: serial}. One AGV with no `machines` serves every machine. Otherwise each AGV lists its own, no
    machine is listed twice, and every machine that can make a call has an AGV (contract section 18, owner
    2026-11-14). `machines`: the machines whose presses make calls with this config's switches."""
    if len(agvs) == 1 and "machines" not in agvs[0]:
        return {machine: agvs[0]["serial"] for machine in SERVABLE}
    owner = {}
    for agv in agvs:
        serial = agv["serial"]
        if "machines" not in agv:
            raise ConfigError(f"calling.agvs: {serial} needs machines when there is more than one AGV")
        listed = agv["machines"]
        if not isinstance(listed, list) or any(not isinstance(machine, str) for machine in listed):
            raise ConfigError(f"calling.agvs: {serial} machines must be a list of machine names")
        for machine in listed:
            if machine not in SERVABLE:
                raise ConfigError(f"calling.agvs: {serial} machines: {machine!r} is not a machine the station can "
                                  "serve (MRU1 to MRU4, BTU1 to BTU24, STU1 to STU10)")
            if machine in owner:
                raise ConfigError(f"calling.agvs: {machine} is listed for both {owner[machine]} and {serial}")
            owner[machine] = serial
    missing = [machine for machine in machines if machine not in owner]
    if missing:
        raise ConfigError(f"calling.agvs: no AGV serves {', '.join(missing)}")
    return owner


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
    if not agvs:
        raise ConfigError("calling.agvs: at least one AGV is needed")
    for agv in agvs:
        if not isinstance(agv["serial"], str) or not SERIAL_RE.match(agv["serial"]):
            raise ConfigError(f"calling.agvs: serial {agv['serial']!r} must look like agv1")
        for key in ("manufacturer", "home_node", "attach_node"):
            if not isinstance(agv[key], str) or not agv[key] or "/" in agv[key]:
                raise ConfigError(f"calling.agvs: {key} {agv[key]!r} is not valid")
        for key in ("one_machine_per_order", "can_serve_all"):
            if not isinstance(agv.get(key, False), bool):
                raise ConfigError(f"calling.agvs: {agv['serial']} {key}: expected true or false")
    for key in ("serial", "home_node"):  # two AGVs never share a serial, nor park in one bay
        values = [agv[key] for agv in agvs]
        if len(set(values)) != len(values):
            raise ConfigError(f"calling.agvs: two AGVs have the same {key}")

    mqtt = block["mqtt"]
    mqtt_enabled = _flag(mqtt, "enabled", "calling.mqtt")
    dispatch = block["dispatch"]
    send_orders = _flag(dispatch, "send_orders", "calling.dispatch")
    mru_calls = _flag(dispatch["mru"], "calls", "calling.dispatch.mru")
    pair_wait = _number(dispatch["mru"], "pair_wait_s", "calling.dispatch.mru", 0)
    btu_calls = _flag(dispatch["btu"], "calls", "calling.dispatch.btu")
    btu_pair_wait = _number(dispatch["btu"], "pair_wait_s", "calling.dispatch.btu", 0)
    btu9_16_calls = _flag(dispatch["btu"], "btu9_16_calls", "calling.dispatch.btu")
    row3_calls = _flag(dispatch["row3"], "calls", "calling.dispatch.row3") if "row3" in dispatch else False
    stu_calls = _flag(dispatch["stu"], "calls", "calling.dispatch.stu") if "stu" in dispatch else False
    row3_pair_wait, stu_pair_wait = (
        _number(dispatch[name], "pair_wait_s", f"calling.dispatch.{name}", 0)
        if name in dispatch and "pair_wait_s" in dispatch[name] else 0 for name in ("row3", "stu"))
    supply = block.get("agv_supply", {"warn_low_v": SUPPLY_WARN_LOW_V, "trip_low_v": SUPPLY_TRIP_LOW_V})
    warn_low = _number(supply, "warn_low_v", "calling.agv_supply", 1)
    trip_low = _number(supply, "trip_low_v", "calling.agv_supply", 1)
    if trip_low >= warn_low:
        raise ConfigError("calling.agv_supply.trip_low_v: must be below warn_low_v")
    if send_orders and not mqtt_enabled:
        raise ConfigError("calling.dispatch.send_orders needs calling.mqtt.enabled")
    username, password = _credentials(mqtt, app_dir) if mqtt_enabled else ("", "")

    buttons, leds, machines = _io_maps(config)
    if btu_calls and machines == MRU_MACHINES:
        raise ConfigError("calling.dispatch.btu.calls needs the BTU17-24 buttons and LEDs in modules")
    if btu9_16_calls and not btu_calls:
        raise ConfigError("calling.dispatch.btu.btu9_16_calls needs calling.dispatch.btu.calls on")
    if btu9_16_calls and BTU9_16[0] not in machines:
        raise ConfigError("calling.dispatch.btu.btu9_16_calls needs the BTU9-16 buttons and LEDs in modules")
    if row3_calls and not set(ROW3) & set(machines):
        raise ConfigError("calling.dispatch.row3.calls needs the BTU1-8 or STU1-6 buttons and LEDs in modules")
    if stu_calls and STU7_10[0] not in machines:
        raise ConfigError("calling.dispatch.stu.calls needs the STU7-10 buttons and LEDs in modules")
    switched_on = {"MRU": mru_calls, "BTU17-24": btu_calls, "BTU9-16": btu9_16_calls, "ROW3": row3_calls,
                   "STU": stu_calls}
    callable_machines = [machine for machine in machines if switched_on[_switch_of(machine)]]
    owner = _owners(agvs, callable_machines)

    def folder(value):
        path = Path(value)
        return path if path.is_absolute() else Path(app_dir) / path

    return CallingConfig(
        state_dir=folder(block["state_dir"]), log_dir=folder(block["log_dir"]),
        min_on_s=min_on, release_s=release, held_warn_s=held,
        mqtt_enabled=mqtt_enabled, mqtt_host=mqtt["host"], mqtt_port=mqtt["port"],
        credentials_file=str(mqtt["credentials_file"]), send_orders=send_orders, mru_calls=mru_calls,
        pair_wait_s=pair_wait, btu_calls=btu_calls, btu_pair_wait_s=btu_pair_wait, btu9_16_calls=btu9_16_calls,
        agvs=agvs,
        write_enabled=_flag(leds_block, "write_enabled", "calling.leds"),
        blink_on_s=blink_on, blink_off_s=blink_off, cycle_warn=cycle_warn,
        buttons=buttons, leds=leds, machines=machines, owner=owner, username=username, password=password,
        row3_calls=row3_calls, stu_calls=stu_calls, row3_pair_wait_s=row3_pair_wait, stu_pair_wait_s=stu_pair_wait,
        supply_warn_low_v=warn_low, supply_trip_low_v=trip_low,
    )


def _switch_of(machine):
    """The calling.dispatch switch that decides whether this machine's presses make calls."""
    if machine in MRU_MACHINES:
        return "MRU"
    if machine in BTU_MACHINES:
        return "BTU17-24"
    if machine in BTU9_16:
        return "BTU9-16"
    return "STU" if machine in STU7_10 else "ROW3"


def calls_switched_on(cc, machine):
    """True when a press of this machine makes a call: its group's switch is on and the machine is on the screen."""
    if machine not in cc.machines:
        return False
    return {"MRU": cc.mru_calls, "BTU17-24": cc.btu_calls, "BTU9-16": cc.btu_calls and cc.btu9_16_calls,
            "ROW3": cc.row3_calls, "STU": cc.stu_calls}[_switch_of(machine)]
