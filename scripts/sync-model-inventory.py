#!/usr/bin/env python3
"""Project shared inventory and decision contracts into independently installed consumers."""

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECTIONS = {
    ROOT / "skills/model-scorecard/scripts/list_models.py":
        (ROOT / "skills/model-roster/scripts/list_models.py",
         ROOT / "skills/model-routing/scripts/list_models.py"),
    ROOT / "skills/model-scorecard/references/inventory.md":
        (ROOT / "skills/model-roster/references/inventory.md",
         ROOT / "skills/model-routing/references/inventory.md"),
    ROOT / "skills/model-scorecard/references/modes.md":
        (ROOT / "skills/model-roster/references/modes.md",
         ROOT / "skills/model-routing/references/modes.md"),
    ROOT / "skills/model-scorecard/scripts/sync_skill_headers.py":
        (ROOT / "skills/model-routing/scripts/sync_skill_headers.py",),
    ROOT / "skills/model-scorecard/scripts/run_default.py":
        (ROOT / "skills/model-routing/scripts/run_default.py",),
    ROOT / "skills/model-routing/references/roles.md":
        (ROOT / "skills/model-scorecard/references/roles.md",),
    ROOT / "skills/model-routing/scripts/profile_evidence.py":
        (ROOT / "skills/model-scorecard/scripts/profile_evidence.py",),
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
