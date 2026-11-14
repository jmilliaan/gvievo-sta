"""Reads the contract's JSON examples out of CODING-PLAN.md, so that tests cannot drift from the contract."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # tools/tests/ -> the repo
PLAN = ROOT / "docs" / "CODING-PLAN.md"
AGV_PLAN = ROOT / "gvievo-01" / "manuals" / "station-call-plan.md"
_HEADING = re.compile(r"^## Interface contract$", re.MULTILINE)
_BLOCK = re.compile(r"^(?:\*\*(?P<bold>[^\n]*?)\*\*\n\n|(?P<plain>[^\n]+:)\n\n)```json\n(?P<body>.*?)^```$",
                    re.MULTILINE | re.DOTALL)


def contract_text(path=PLAN):
    """From the heading to the end of the file, with line endings normalised and the end stripped."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    match = _HEADING.search(text)
    if not match:
        raise AssertionError(f"{path} has no Interface contract heading")
    return text[match.start():].rstrip()


def examples():
    """{title: parsed JSON} for every titled block in the contract. Titles lose their trailing colon."""
    found = {}
    for match in _BLOCK.finditer(contract_text()):
        title = (match.group("bold") or match.group("plain")).rstrip(":").strip()
        found[title] = json.loads(match.group("body"))
    return found


def block_after(heading):
    """The first JSON block after a heading, for an example the contract does not title."""
    text = contract_text()
    start = text.index(heading)
    fence = "```json" + chr(10)
    open_at = text.index(fence, start) + len(fence)
    return json.loads(text[open_at:text.index(chr(10) + "```", open_at)])


def example_starting(prefix):
    for title, doc in examples().items():
        if title.startswith(prefix):
            return doc
    raise KeyError(prefix)
