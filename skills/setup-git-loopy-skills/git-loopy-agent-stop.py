#!/usr/bin/env python3
import os
import sys
directory = os.path.dirname(__file__)
suffix = "skills/setup-git-loopy-skills/scripts"
roots = (os.path.join(os.environ.get("COPILOT_HOME") or os.path.expanduser("~/.copilot"), suffix), os.path.join(directory, "scripts"), os.path.join(directory, "../..", suffix))
scripts = next((root for root in roots if os.access(os.path.join(root, "chain.sh"), os.X_OK)), roots[1])
if __name__ == "__main__":
    os.execv(os.path.join(scripts, "chain.sh"), ["chain.sh", "reenter"])
sys.path.insert(0, scripts)
from chain_ledger import acquire_lock, lock_is_stale, release_lock
