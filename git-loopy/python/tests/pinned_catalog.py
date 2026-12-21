"""Mandatory offline Skills and Agent profile checks against the live combined checkout (#1076)."""

from __future__ import annotations

import re
from pathlib import Path

from git_loopy.skill_candidate import SnapshotInputs, validate_snapshot_inputs


_SKILL_ROW = re.compile(r"^\|\s*\[`/([a-z0-9-]+)`\]\(([^)]+)\)\s*\|", re.MULTILINE)


def documented_skill_links(document: Path) -> dict[str, str]:
    """Skill name to link target from a document's Skill table."""
    return dict(_SKILL_ROW.findall(document.read_text(encoding="utf-8")))


def live_checkout_snapshot(repo_root: Path) -> SnapshotInputs:
    """Validate and return the authoritative root snapshot inputs; never skips."""
    return validate_snapshot_inputs(repo_root)

