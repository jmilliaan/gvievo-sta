"""S4: the order and cancelOrder messages, against the contract's own examples."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from contract_examples import block_after, example_starting
from helpers import ROOT
from station import orders

AGV = {"serial": "agv1", "manufacturer": "gvi", "home_node": "HOME-N", "attach_node": "ATT"}
NOW = datetime(2026, 11, 5, 1, 15, 31, 200000, tzinfo=timezone.utc)
MRU3_ID = "MRU3-20261105T081530"


def build(machine="MRU3", order_id=MRU3_ID, header=12, seen=1042, now=NOW):
    return orders.build_order(machine, order_id, AGV, header, seen, now)


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_each_machine_matches_contract_table(n):
    order = build(f"MRU{n}", f"MRU{n}-20261105T081530")
    assert [(x["nodeId"], x["sequenceId"]) for x in order["nodes"]] == [
        ("HOME-N", 0), ("ATT", 2), (f"MW-{n}", 4), (f"ME-{n}", 6), ("HOME-N", 8)]
    assert [(x["edgeId"], x["sequenceId"]) for x in order["edges"]] == [
        ("HOME-N:ATT", 1), (f"ATT:MW-{n}", 3), (f"MW-{n}:ME-{n}", 5), (f"ME-{n}:HOME-N", 7)]
    assert [len(x["actions"]) for x in order["nodes"]] == [0, 1, 1, 1, 0]
    assert all(x["released"] is True and x["actions"] == [] for x in order["edges"])
    assert order["orderUpdateId"] == 0


def test_mru3_matches_contract_example():
    assert build() == example_starting("Order for MRU3")


@pytest.mark.parametrize("kind", list("ABCEFG"))
def test_order_never_contains_the_trolley_type(kind):
    # The builder has no type input at all. The text search looks for it as a value on the wire.
    text = json.dumps(build())
    assert not re.search(rf'"{kind}"', text)
    assert "type" not in {key.lower() for key in build()}


def test_resend_changes_only_the_header_and_seen_state():
    first = build(header=1, seen=100)
    second = build(header=2, seen=105, now=NOW.replace(second=40))
    assert first["nodes"] == second["nodes"] and first["edges"] == second["edges"]
    changed = {key for key in first if first[key] != second[key]}
    assert changed == {"headerId", "timestamp", "seenStateHeaderId"}


def test_order_id_format():
    order_id = orders.new_order_id("MRU2", datetime(2026, 11, 5, 8, 15, 30), [])
    assert order_id == "MRU2-20261105T081530"


def test_order_id_unique_in_one_second():
    when = datetime(2026, 11, 5, 8, 15, 30)
    first = orders.new_order_id("MRU2", when, [])
    second = orders.new_order_id("MRU2", when, [first])
    third = orders.new_order_id("MRU2", when, [first, second])
    assert second == "MRU2-20261105T081531" and third == "MRU2-20261105T081532"


def test_order_id_clock_stepped_back():
    used = ["MRU1-20261105T081530"]
    assert orders.new_order_id("MRU1", datetime(2026, 11, 5, 8, 15, 30), used) == "MRU1-20261105T081531"


def test_timestamp_format():
    assert orders.utc_stamp(NOW) == "2026-11-05T01:15:31.200Z"
    assert orders.utc_stamp(NOW.replace(microsecond=0)) == "2026-11-05T01:15:31.000Z"


def test_cancel_matches_contract_example():
    now = datetime(2026, 11, 5, 1, 15, 33, tzinfo=timezone.utc)
    example = block_after("### 4. instantActions")
    assert orders.build_cancel(MRU3_ID, AGV, 3, now) == example


def test_schema_valid():
    jsonschema = pytest.importorskip("jsonschema")
    folder = ROOT / "VDA5050" / "json_schemas"
    if not folder.exists():
        pytest.skip("VDA5050/json_schemas is not here")
    order_schema = json.loads(Path(folder / "order.schema").read_text(encoding="utf-8"))
    jsonschema.validate(build(), order_schema)
    instant_schema = json.loads(Path(folder / "instantActions.schema").read_text(encoding="utf-8"))
    jsonschema.validate(orders.build_cancel(MRU3_ID, AGV, 3, NOW), instant_schema)
