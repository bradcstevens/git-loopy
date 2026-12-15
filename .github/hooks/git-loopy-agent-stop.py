#!/usr/bin/env python3
import os
import sys

directory = os.path.dirname(__file__)
roots = (
    os.path.join(os.environ.get("COPILOT_HOME") or os.path.expanduser("~/.copilot"), "skills"),
    os.path.join(directory, "../..", "skills"),
)
candidates = tuple(os.path.join(root, "setup-git-loopy-skills", "scripts") for root in roots)
scripts = next(
    (path for path in candidates if os.access(os.path.join(path, "chain.sh"), os.X_OK)),
    candidates[-1],
)
if __name__ == "__main__":
    os.execv(os.path.join(scripts, "chain.sh"), ["chain.sh", "reenter"])
sys.path.insert(0, scripts)
from chain_ledger import (  # noqa: E402
    acquire_lock as acquire_lock,
    lock_is_stale as lock_is_stale,
    release_lock as release_lock,
)
