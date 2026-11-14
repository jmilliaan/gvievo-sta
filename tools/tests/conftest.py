import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # tools/tests/ -> the repo
for path in (ROOT, ROOT / "tools" / "tests", ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
