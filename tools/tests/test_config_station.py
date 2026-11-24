import json

import pytest

import engine
from helpers import ROOT, clone, load, raw_config
from station import config as sc


def parse(tmp_path, doc, app_dir=None):
    return sc.parse(load(tmp_path, doc), app_dir or ROOT)


def rename(doc, ip_index, kind, key, name):
    doc["modules"][ip_index][kind][key] = name


def test_calling_absent_is_off(tmp_path):
    assert sc.parse(load(tmp_path, raw_config(tmp_path, calling=False)), ROOT) is None
    doc = raw_config(tmp_path)
    doc["calling"]["enabled"] = False
    doc["calling"]["nonsense"] = 1          # with calling off, the block is not read
    assert parse(tmp_path, doc) is None


def test_good_config_gives_the_maps(tmp_path):
    doc = raw_config(tmp_path)
    cc = parse(tmp_path, doc)
    ip = doc["modules"][1]["ip"]
    assert cc.buttons[ip][0xD] == ("MRU4", "G")
    assert cc.leds[ip] == {0: "MRU3", 6: "MRU4"}
    assert sum(len(b) for b in cc.buttons.values()) == 24


@pytest.mark.parametrize("path", [
    ("typo",), ("press", "typo"), ("mqtt", "typo"), ("dispatch", "typo"), ("leds", "write_enable"), ("agvs", 0, "typo"),
])
def test_unknown_key_is_fatal(tmp_path, path):
    doc = raw_config(tmp_path)
    node = doc["calling"]
    for part in path[:-1]:
        node = node[part]
    node[path[-1]] = True
    with pytest.raises(sc.ConfigError, match=str(path[-1])):
        parse(tmp_path, doc)


def test_d_button_is_refused(tmp_path):
    doc = raw_config(tmp_path)
    rename(doc, 0, "di", "3", "MRU1.D")
    with pytest.raises(sc.ConfigError, match="MRU1.D"):
        parse(tmp_path, doc)


def test_duplicate_button_is_refused(tmp_path):
    doc = raw_config(tmp_path)
    rename(doc, 0, "di", "1", "MRU1.A")
    with pytest.raises(sc.ConfigError, match="MRU1.A"):
        parse(tmp_path, doc)


def test_missing_button_is_refused(tmp_path):
    doc = raw_config(tmp_path)
    del doc["modules"][0]["di"]["1"]
    with pytest.raises(sc.ConfigError, match="MRU1.B"):
        parse(tmp_path, doc)


def test_three_leds_is_refused(tmp_path):
    doc = raw_config(tmp_path)
    del doc["modules"][0]["do"]["6"]
    with pytest.raises(sc.ConfigError, match="LED"):
        parse(tmp_path, doc)


def test_led_on_channel_1_is_refused(tmp_path):
    doc = raw_config(tmp_path)
    del doc["modules"][0]["do"]["6"]
    rename(doc, 0, "do", "1", "MRU2.LED")
    with pytest.raises(sc.ConfigError, match="channel"):
        parse(tmp_path, doc)


@pytest.mark.parametrize("kind,key,name", [("di", "6", "spare"), ("do", "1", "lamp"), ("di", "0", "MRU5.A")])
def test_bad_name_is_refused(tmp_path, kind, key, name):
    doc = raw_config(tmp_path)
    rename(doc, 0, kind, key, name)
    with pytest.raises(sc.ConfigError, match=name):
        parse(tmp_path, doc)


@pytest.mark.parametrize("key", ["blink_on_s", "blink_off_s"])
def test_blink_below_half_second_is_refused(tmp_path, key):
    doc = raw_config(tmp_path)
    doc["calling"]["leds"][key] = 0.4
    with pytest.raises(sc.ConfigError, match=key):
        parse(tmp_path, doc)


def test_min_on_must_be_below_held_warn(tmp_path):
    doc = raw_config(tmp_path)
    doc["calling"]["press"]["min_on_s"] = 20
    with pytest.raises(sc.ConfigError, match="min_on_s"):
        parse(tmp_path, doc)


def test_send_orders_needs_mqtt(tmp_path):
    doc = raw_config(tmp_path, mqtt=False, send_orders=True)
    with pytest.raises(sc.ConfigError, match="send_orders"):
        parse(tmp_path, doc)


def two_agvs(doc, first=("MRU1", "MRU2"), second=("MRU3", "MRU4"), **changes):
    agv1 = doc["calling"]["agvs"][0]
    agv1["machines"] = list(first)
    doc["calling"]["agvs"].append(dict(agv1, serial="agv2", home_node="HOME-N2", machines=list(second), **changes))
    return doc


def test_one_agv_with_no_machines_serves_every_machine(tmp_path):
    cc = parse(tmp_path, raw_config(tmp_path))
    assert set(cc.owner) == set(sc.SERVABLE) and set(cc.owner.values()) == {"agv1"}


def test_two_agvs_each_serve_their_listed_machines(tmp_path):
    cc = parse(tmp_path, two_agvs(raw_config(tmp_path)))
    assert cc.owner == {"MRU1": "agv1", "MRU2": "agv1", "MRU3": "agv2", "MRU4": "agv2"}
    assert [agv["serial"] for agv in cc.agvs] == ["agv1", "agv2"]


def test_no_agvs_is_refused(tmp_path):
    doc = raw_config(tmp_path)
    doc["calling"]["agvs"] = []
    with pytest.raises(sc.ConfigError, match="at least one"):
        parse(tmp_path, doc)


def test_two_agvs_need_machines(tmp_path):
    doc = raw_config(tmp_path)
    doc["calling"]["agvs"].append(dict(doc["calling"]["agvs"][0], serial="agv2", home_node="HOME-N2"))
    with pytest.raises(sc.ConfigError, match="needs machines"):
        parse(tmp_path, doc)


@pytest.mark.parametrize("changes, match", [
    ({"serial": "agv1"}, "same serial"),
    ({"home_node": "HOME-N"}, "same home_node"),
])
def test_two_agvs_never_share_a_serial_or_a_bay(tmp_path, changes, match):
    doc = two_agvs(raw_config(tmp_path))
    doc["calling"]["agvs"][1].update(changes)
    with pytest.raises(sc.ConfigError, match=match):
        parse(tmp_path, doc)


@pytest.mark.parametrize("first, second, match", [
    (("MRU1", "MRU2", "MRU3"), ("MRU3", "MRU4"), "MRU3 is listed for both agv1 and agv2"),
    (("MRU1", "MRU2"), ("MRU3",), "no AGV serves MRU4"),
    (("MRU1", "MRU2"), ("MRU3", "MRU4", "BTU25"), "'BTU25' is not a machine the station can serve"),
    (("MRU1", "MRU2"), ("MRU3", "MRU4", "STU11"), "'STU11' is not a machine the station can serve"),
])
def test_machine_split_mistakes_are_refused(tmp_path, first, second, match):
    with pytest.raises(sc.ConfigError, match=match):
        parse(tmp_path, two_agvs(raw_config(tmp_path), first, second))


def test_machines_must_be_a_list_of_names(tmp_path):
    doc = two_agvs(raw_config(tmp_path))
    doc["calling"]["agvs"][1]["machines"] = "MRU3, MRU4"
    with pytest.raises(sc.ConfigError, match="list of machine names"):
        parse(tmp_path, doc)


def test_bad_serial_is_refused(tmp_path):
    doc = raw_config(tmp_path)
    doc["calling"]["agvs"][0]["serial"] = "agv/1"
    with pytest.raises(sc.ConfigError, match="serial"):
        parse(tmp_path, doc)


def test_mqtt_needs_a_credentials_file(tmp_path):
    doc = raw_config(tmp_path, mqtt=True, credentials=tmp_path / "missing.json")
    with pytest.raises(sc.ConfigError, match="credentials"):
        parse(tmp_path, doc)


def test_credentials_need_username_and_password(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"username": "station"}), encoding="utf-8")
    doc = raw_config(tmp_path, mqtt=True, credentials=bad)
    with pytest.raises(sc.ConfigError, match="password"):
        parse(tmp_path, doc)


def test_credentials_inside_repo_is_refused(tmp_path):
    doc = raw_config(tmp_path, mqtt=True)  # creds file is in tmp_path
    with pytest.raises(sc.ConfigError, match="outside"):
        parse(tmp_path, doc, app_dir=tmp_path)


def test_password_never_in_repr(tmp_path):
    cc = parse(tmp_path, raw_config(tmp_path, mqtt=True))
    assert cc.password == "s3cret-test-pw"
    assert "s3cret" not in repr(cc) and "s3cret" not in json.dumps(cc.public_dict())


def test_committed_config_is_the_floor_setting(tmp_path):
    """The owner switched everything on for the floor runs (2026-11-17). This pins it, so a change is deliberate."""
    config = engine.load_config(ROOT / "config.json")
    block = config["calling"]
    assert block["enabled"] is True
    assert block["mqtt"]["enabled"] is True
    assert (block["mqtt"]["host"], block["mqtt"]["port"]) == ("192.168.2.250", 1883)
    assert block["mqtt"]["credentials_file"] == "/etc/gvi-station/station-mqtt.json"  # Ubuntu, outside the repo
    assert block["dispatch"]["send_orders"] is True
    assert block["leds"]["write_enabled"] is True
    assert config["host"] == "127.0.0.1"  # the page stays on this PC (CODING-PLAN Q6)
    # and the block is valid, with a stand-in password file: the real one exists on the station PC alone.
    check = clone(config)
    creds = tmp_path / "station-mqtt.json"
    creds.write_text(json.dumps({"username": "station", "password": "x"}), encoding="utf-8")
    check["calling"]["mqtt"]["credentials_file"] = str(creds)
    cc = sc.parse(check, ROOT)
    assert cc.mqtt_enabled and cc.send_orders and cc.write_enabled and cc.btu9_16_calls


def test_relative_state_dir_resolves_against_the_app_folder(tmp_path):
    doc = raw_config(tmp_path)
    doc["calling"]["state_dir"] = "state"
    doc["calling"]["log_dir"] = "logs"
    cc = parse(tmp_path, doc, app_dir=tmp_path / "somewhere")
    assert cc.state_dir == tmp_path / "somewhere" / "state"
    assert cc.log_dir == tmp_path / "somewhere" / "logs"
