"""Hardware test tool: sets one mapped LED to solid, blink or off. App must be stopped.

Takes the station's lock, runs one ModulePoller with a CoilWriter as its hook, so the allow-list, the approval file
and the read-back all apply. Covered by DIO-WRITE-2. Run: python3.11 tools/led_test.py MRU1 blink [config.json] [--seconds N]
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import ModulePoller, load_config  # noqa: E402
from station import config as station_config  # noqa: E402
from station.applog import AppLog  # noqa: E402
from station.core import AlreadyRunning, acquire_lock  # noqa: E402


def find_led(cc, machine):
    for ip, leds in cc.leds.items():
        for channel, name in leds.items():
            if name == machine:
                return ip, channel
    raise SystemExit(f"{machine} has no LED")


def run(config, machine, intent, seconds, app_dir=ROOT):
    from station.dio_write import CoilWriter

    cc = station_config.parse(config, app_dir)
    if cc is None:
        raise SystemExit("calling is not enabled in this config")
    ip, channel = find_led(cc, machine)
    lock = acquire_lock(cc.state_dir)
    log = AppLog(cc.log_dir)
    try:
        writer = CoilWriter(ip, cc.leds[ip], cc.state_dir, cc.blink_on_s, cc.blink_off_s, time.monotonic, log)
        writer.set_intents({channel: intent})
        log.event("led_test", ip=ip, channel=channel, machine=machine, intent=intent)
        poller = ModulePoller(ip, config["poll_s"], config["timeout_s"], on_offline=writer.new_session,
                              between_cycles=writer)
        poller.start()
        time.sleep(seconds)
        writer.set_intents({channel: "off"})
        time.sleep(max(0.5, config["poll_s"] * 4))
        poller.stop()
        poller.join(2)
        log.event("led_test_end", ip=ip, channel=channel, status=writer.channel_status(channel))
        return writer
    finally:
        log.close()
        lock.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("machine", choices=("MRU1", "MRU2", "MRU3", "MRU4"))
    parser.add_argument("intent", choices=("solid", "blink", "off"))
    parser.add_argument("config", nargs="?", default=str(ROOT / "config.json"))
    parser.add_argument("--seconds", type=float, default=10.0)
    args = parser.parse_args(argv)
    try:
        run(load_config(args.config), args.machine, args.intent, args.seconds)
    except AlreadyRunning as error:
        raise SystemExit(f"stop the app first: {error}") from error
    except station_config.WriteNotApproved as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
