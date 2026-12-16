"""python3 app.py --check [config.json]: checks the config, and what the station would find at start, then exits.

Exit 0 when the station would start, 1 when it would not (or would crash on its first press). Hardening plan M1.

It only reads. It opens no socket, takes no lock and writes, moves or deletes no file, so it is safe to run while the
station is running, and systemd runs it before every start (ExecStartPre). That is also why the saved state is parsed
here and not through persist.load_json, which sets an unreadable file aside.

  ERROR  the station would refuse to start, or would start and then fail
  WARN   it would start, but something is likely wrong: read it before a deploy
"""
import ipaddress
import json
import os
from pathlib import Path

import engine

from . import config as station_config
from .calls import CallList
from .traffic import Traffic


class Report:
    def __init__(self):
        self.errors = []
        self.warnings = []
        self.notes = []

    def error(self, text):
        self.errors.append(text)

    def warn(self, text):
        self.warnings.append(text)

    def note(self, text):
        self.notes.append(text)

    def lines(self, path):
        head = f"{path}: OK" if not self.errors else f"{path}: NOT OK, {len(self.errors)} error(s)"
        if self.warnings:
            head += f", {len(self.warnings)} warning(s)"
        out = [head]
        out += [f"  ERROR  {text}" for text in self.errors]
        out += [f"  WARN   {text}" for text in self.warnings]
        out += [f"  ok     {text}" for text in self.notes]
        return out


def check(path, app_dir):
    """A Report for the config at `path`. Never raises for anything wrong in the config or the state files."""
    report = Report()
    config = _load(path, report)
    if config is None:
        return report
    _check_top(config, report)
    try:
        cc = station_config.parse(config, app_dir)
    except station_config.ConfigError as error:
        report.error(f"calling: {error}")
        return report
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        report.error(f"calling: wrong shape ({type(error).__name__}: {error})")
        return report
    if cc is None:
        report.note(f"calling off: the DIO monitor only, {len(config['modules'])} modules")
        return report
    report.note(
        f"calling on: {len(cc.agvs)} AGV(s) ({', '.join(agv['serial'] for agv in cc.agvs)}), "
        f"{len(cc.machines)} machines, {len(cc.owner)} of them calling; "
        f"MQTT {'on, ' + f'{cc.mqtt_host}:{cc.mqtt_port}' if cc.mqtt_enabled else 'off'}; "
        f"orders {'on' if cc.send_orders else 'off'}; LED writes {'on' if cc.write_enabled else 'off'}")
    report.note(f"state {cc.state_dir}, logs {cc.log_dir}")
    _check_mqtt(config["calling"]["mqtt"], cc, report)
    _check_folders(cc, report)
    _check_led_approval(cc, report)
    _check_calls(cc.state_dir / "calls.json", report)
    _check_traffic(cc.state_dir / "traffic.json", report, len(cc.agvs))
    return report


def _load(path, report):
    try:
        return engine.load_config(path)
    except FileNotFoundError:
        report.error(f"no config file at {path}")
    except json.JSONDecodeError as error:
        report.error(f"not valid JSON: {error.msg} at line {error.lineno}, column {error.colno}")
    except OSError as error:
        report.error(f"cannot read it: {error}")
    except KeyError as error:
        report.error(f"a required key is missing: {error} (every module needs an ip; the file needs modules)")
    except ValueError as error:
        report.error(f"modules: {error}")
    except (TypeError, AttributeError) as error:
        report.error(f"modules: wrong shape ({type(error).__name__}: {error})")
    return None


def _positive_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _port(value):
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def _check_top(config, report):
    """The engine reads these with no check of its own: a negative poll_s, for one, makes every module look offline."""
    if not isinstance(config.get("host"), str) or not config["host"]:
        report.error(f"host: {config.get('host')!r} is not an address")
    if not _port(config.get("port")):
        report.error(f"port: {config.get('port')!r} must be a whole number from 1 to 65535")
    for key in ("poll_s", "timeout_s"):
        if not _positive_number(config.get(key)):
            report.error(f"{key}: {config.get(key)!r} must be a number above 0")
    if not config["modules"]:
        report.error("modules: the list is empty")
    for module in config["modules"]:
        try:
            ipaddress.IPv4Address(module["ip"])
        except ValueError:
            report.error(f"modules: {module['ip']!r} is not an IPv4 address")


def _check_mqtt(mqtt, cc, report):
    if not cc.mqtt_enabled:
        return
    if not isinstance(mqtt["host"], str) or not mqtt["host"]:
        report.error(f"calling.mqtt.host: {mqtt['host']!r} is not an address")
    if not _port(mqtt["port"]):
        report.error(f"calling.mqtt.port: {mqtt['port']!r} must be a whole number from 1 to 65535")


def _check_folders(cc, report):
    for name, folder in (("state_dir", cc.state_dir), ("log_dir", cc.log_dir)):
        if folder.exists():
            if not folder.is_dir():
                report.error(f"calling.{name}: {folder} is not a folder")
            elif not os.access(folder, os.W_OK | os.X_OK):
                report.error(f"calling.{name}: {folder} is not writable by this user")
        elif name == "state_dir":
            report.warn(f"calling.state_dir: {folder} does not exist. The station would start with no calls and no "
                        "traffic memory. Right for a first start only: after a move, check the path")


def _check_led_approval(cc, report):
    if not cc.write_enabled:
        return
    from .dio_write import APPROVAL_FILE, approval_exists, outputs_approved  # the station imports it only to write

    # The same rule as Station._make_writers: with no approval file, an unapproved module stops the station at start;
    # with a file that does not cover a module, that module's LEDs are left alone and the rest carry on.
    wanted = {ip: sorted(channels) for ip, channels in cc.leds.items() if channels}
    unapproved = [ip for ip, channels in wanted.items() if not outputs_approved(ip, channels, cc.state_dir)]
    if unapproved and not approval_exists(cc.state_dir):
        report.error(f"calling.leds.write_enabled is on, but {cc.state_dir / APPROVAL_FILE} does not exist: "
                     f"the station refuses to start ({', '.join(unapproved)} would need it)")
        return
    for ip in unapproved:
        report.warn(f"LED writes not approved for {ip} DO {wanted[ip]}: that module's LEDs are left alone")
    report.note(f"LED writes approved for {len(wanted) - len(unapproved)} of {len(wanted)} modules")


def _read_saved(path, report, what):
    if path.with_name(path.name + ".tmp").exists():
        report.warn(f"{path.name}.tmp is left over from a save that did not finish; the station deletes it at start")
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        report.warn(f"{path.name} cannot be read ({error}). The station sets it aside at start and raises a banner: "
                    f"{what}")
        return None


def _check_calls(path, report):
    if not path.exists() and path.parent.exists():
        report.warn(f"{path} does not exist: the station would start with an empty queue")
    doc = _read_saved(path, report, "the saved calls are lost")
    if doc is None:
        return
    try:
        calls = CallList.from_dict(doc)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        report.warn(f"{path.name} is not a valid call list ({error}). The station sets it aside at start and raises a "
                    "banner: the saved calls are lost")
        return
    for key in ("next_seq", "next_banner_id"):  # from_dict takes these as they are; a press would then crash the core
        value = doc[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            report.error(f"{path.name}: {key} is {value!r}, not a whole number from 1. Fix the file with the station "
                         "stopped")
    report.note(f"{path.name}: {len(calls.calls)} open call(s), {len(calls.banners)} banner(s)")


def _check_traffic(path, report, agvs):
    if agvs > 1 and not path.exists() and (path.parent / "calls.json").exists():
        report.warn(f"{path} does not exist but calls.json does: the station would hold all traffic until an operator "
                    "confirms a floor check")
    doc = _read_saved(path, report, "all traffic is held until an operator confirms a floor check")
    if doc is None:
        return
    try:
        Traffic.parse_saved(doc)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        report.warn(f"{path.name} is not valid traffic data ({error}). The station sets it aside at start and raises "
                    "a banner, and holds all traffic until an operator confirms a floor check")
        return
    holder = doc.get("holder")
    report.note(f"{path.name}: CLUSTER {'held by ' + holder if holder else 'free'}, "
                f"{len(doc.get('z1_holds') or {})} Z1 operator hold(s)")


def main(path, app_dir):
    """Prints the report. Returns the exit code."""
    report = check(Path(path), app_dir)
    print("\n".join(report.lines(path)), flush=True)
    return 1 if report.errors else 0
