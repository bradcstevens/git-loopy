"""Offline catalog checks stand down only when the pinned acquisition is absent."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from git_loopy.skill_source import (
    ACQUIRE_COMMAND,
    SkillSourceCheckout,
    SkillSourcePin,
    SkillSourceRevisionError,
    is_previous_acquisition,
    validate_skill_source,
)


_SKILL_ROW = re.compile(r"^\|\s*\[`/([a-z0-9-]+)`\]\(([^)]+)\)\s*\|", re.MULTILINE)


def documented_skill_links(document: Path) -> dict[str, str]:
    """Skill name to link target from a document's Skill table."""
    return dict(_SKILL_ROW.findall(document.read_text(encoding="utf-8")))


def documented_skills_at_pin(repo_root: Path, pin: SkillSourcePin) -> set[str]:
    """Count historical entries only at the exact pin they document."""
    routes = documented_skill_links(repo_root / "README.md")
    history_path = repo_root / "docs/skill-catalog-source.md"
    history = documented_skill_links(history_path) if history_path.is_file() else {}
    pin_url = f"https://github.com/{pin.repository}/tree/{pin.revision}/skills/"
    retired = {name for name, target in history.items() if target == pin_url + name}
    assert not routes.keys() & retired, "retired entries must not be front-door routes"
    return routes.keys() | retired


def local_pinned_catalog(
    pin: SkillSourcePin, checkout: Path, *, missing_reason: str
) -> SkillSourceCheckout:
    """Skip absent or stale acquisitions; fail on unprovable or invalid content."""
    if not is_previous_acquisition(checkout):
        pytest.skip(missing_reason)

    try:
        head = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD^{commit}"],
            cwd=checkout,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SkillSourceRevisionError(
            f"cannot prove the revision of {checkout}: {exc}"
        ) from exc
    if head != pin.revision:
        pytest.skip(
            f"{checkout} is at revision {head}, not the pinned {pin.revision}; "
            f"re-acquire it with `{ACQUIRE_COMMAND}`"
        )

    return validate_skill_source(pin, checkout)
