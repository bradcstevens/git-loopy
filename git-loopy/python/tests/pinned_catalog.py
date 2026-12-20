"""Mandatory offline Skills and Agent profile checks against the live combined checkout (#1076)."""

from __future__ import annotations

import re
from pathlib import Path

from git_loopy.skill_candidate import SnapshotInputs, validate_snapshot_inputs
from git_loopy.skill_source import SkillSourcePin


_SKILL_ROW = re.compile(r"^\|\s*\[`/([a-z0-9-]+)`\]\(([^)]+)\)\s*\|", re.MULTILINE)


def documented_skill_links(document: Path) -> dict[str, str]:
    """Skill name to link target from a document's Skill table."""
    return dict(_SKILL_ROW.findall(document.read_text(encoding="utf-8")))


def retired_skill_links_at_pin(repo_root: Path, pin: SkillSourcePin) -> set[str]:
    """Count historical entries only at the exact pin they document."""
    history_path = repo_root / "docs/skill-catalog-source.md"
    history = documented_skill_links(history_path) if history_path.is_file() else {}
    pin_url = f"https://github.com/{pin.repository}/tree/{pin.revision}/skills/"
    return {name for name, target in history.items() if target == pin_url + name}


def live_checkout_snapshot(repo_root: Path) -> SnapshotInputs:
    """Validate and return the authoritative root snapshot inputs; never skips."""
    return validate_snapshot_inputs(repo_root)

