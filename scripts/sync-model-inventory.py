#!/usr/bin/env python3
"""Project the authoritative inventory helper into independently installed consumers."""

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECTIONS = {
    ROOT / "skills/model-scorecard/scripts/list_models.py":
        (ROOT / "skills/model-roster/scripts/list_models.py",),
    ROOT / "skills/model-scorecard/references/inventory.md":
        (ROOT / "skills/model-roster/references/inventory.md",),
}

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--write", action="store_true")
parser.add_argument("--check", action="store_true")
args = parser.parse_args()
drift = []
for source, copies in PROJECTIONS.items():
    content = source.read_bytes()
    for path in copies:
        if not path.is_file() or path.read_bytes() != content:
            if args.write:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            else:
                drift.append(str(path.relative_to(ROOT)))
if drift:
    print("inventory copies differ: " + ", ".join(drift) + "; run scripts/sync-model-inventory.py --write")
raise SystemExit(bool(drift))
