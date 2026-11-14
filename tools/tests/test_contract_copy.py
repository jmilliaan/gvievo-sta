"""S4: the contract text cannot drift between the two repos, and its examples are usable."""
import re

import pytest

from contract_examples import AGV_PLAN, contract_text, examples
from helpers import ROOT


def test_the_contract_here_equals_the_agv_plan():
    if not AGV_PLAN.exists():
        pytest.skip("gvievo-01 is not here")
    assert contract_text() == contract_text(AGV_PLAN)


def test_examples_parse():
    found = examples()
    for needed in ("Order for MRU3", "Online, retained", "TO_PICKUP (warning horn, `driving` becomes true after 2 s)",
                   "AT_PICKUP", "RETURNING"):
        assert needed in found, sorted(found)
    assert len(found) >= 19


def test_the_fake_agv_sends_the_contracts_fields():
    from fake_agv import FakeAgv

    example = examples()["QUEUED, AGV free"]
    assert set(FakeAgv(0, "unused").state_doc()) == set(example)


def test_no_compliance_claim():
    # Every mention of compliance must be a statement that it is not compliant.
    paths = [ROOT / "README.md", ROOT / "web" / "index.html", ROOT / "app.py", *sorted((ROOT / "station").glob("*.py"))]
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"[^.\n]*\bcomplian[a-z]*\b[^.\n]*", text, re.IGNORECASE):
            assert re.search(r"\bnot\b|\bnever\b|\bnon-compliant\b", match.group(0), re.IGNORECASE), f"{path}: {match.group(0)}"
