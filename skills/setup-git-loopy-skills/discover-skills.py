#!/usr/bin/env python3
"""List installed skill files without installing or activating them."""

import json
import os
from pathlib import Path


def discover():
    home = Path.home()
    copilot = Path(os.environ.get("COPILOT_HOME", home / ".copilot"))
    roots = (
        Path.cwd() / ".github/skills",
        Path.cwd() / ".agents/skills",
        copilot / "skills",
        home / ".agents/skills",
        Path(__file__).absolute().parent.parent,
    )
    found = {}
    for root in roots:
        if root.is_dir():
            for path in sorted(root.glob("*/SKILL.md")):
                if path.is_file():
                    found.setdefault(path.parent.name, []).append(str(path.resolve()))
    return found


if __name__ == "__main__":
    print(json.dumps(discover(), sort_keys=True))
