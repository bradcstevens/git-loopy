"""Real scratch git-loopy distributions to rehearse and publish from.

A **Rehearsal** and a **Publication** both operate on committed history, so the
only useful fixture for either is a real repository carrying a real source
distribution. Building one is not a small amount of code — every Release-version
copy the writer maintains has to be present and agreeing — and a second copy of
it is exactly how a version copy gets left behind (the v0.10.0 defect
[ADR-0059](https://github.com/bradcstevens/git-loopy/blob/9d33e78b8aba97ae16ee5a133aae1fca78905ed0/docs/adr/0059-verify-the-promoted-snapshot-before-publishing-an-immutable-tag.md)
records). So it lives here once and both suites read it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).parents[3]
_SKILL_NAMES = ("code-review", "diagnosing-bugs", "tdd", "to-tickets")
_README_MD = """# git-loopy

| Skill | Purpose |
| --- | --- |
| [`/tdd`](skills/tdd/SKILL.md) | Test-driven slices |
| [`/code-review`](skills/code-review/SKILL.md) | Two-axis review |
| [`/to-tickets`](skills/to-tickets/SKILL.md) | Plan tickets |
"""

#: A gate table with one loop that is green on any tree carrying a `VERSION`.
AGENTS_MD = """# Agents

## Feedback loops

| Loop | Command | When to run |
| --- | --- | --- |
| Release identity | `test -s VERSION` | Any change |
"""


def git(root: Path, *args: str) -> str:
    """Run one `git` command in ``root`` and return its trimmed stdout."""
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def python_distribution_version(version: str) -> str:
    """The PEP 440 spelling of one Release version."""
    stable, _, prerelease = version.partition("-")
    if not prerelease:
        return stable
    stage, _, counter = prerelease.partition(".")
    return f"{stable}{ {'alpha': 'a', 'beta': 'b', 'rc': 'rc'}[stage] }{counter}"


def write_release_metadata(root: Path, version: str) -> None:
    """Write every checked-in Release-version copy the writer maintains."""
    python_version = python_distribution_version(version)
    (root / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    (root / "git-loopy/python/git_loopy/VERSION").write_text(
        f"{version}\n", encoding="utf-8"
    )
    source = root / "git-loopy/python/git_loopy/__init__.py"
    source.write_text(
        f'"""git-loopy."""\n\n__version__ = "{version}"\n',
        encoding="utf-8",
    )
    pyproject_template = (
        REPOSITORY_ROOT / "git-loopy/python/pyproject.toml"
    ).read_text(encoding="utf-8")
    current_version = (REPOSITORY_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    (root / "git-loopy/python/pyproject.toml").write_text(
        pyproject_template.replace(
            f'version = "{current_version}"',
            f'version = "{version}"',
            1,
        ),
        encoding="utf-8",
    )
    lock_template = (REPOSITORY_ROOT / "git-loopy/python/uv.lock").read_text(
        encoding="utf-8"
    )
    current_python_version = python_distribution_version(current_version)
    (root / "git-loopy/python/uv.lock").write_text(
        lock_template.replace(
            f'name = "git-loopy"\nversion = "{current_python_version}"',
            f'name = "git-loopy"\nversion = "{python_version}"',
            1,
        ),
        encoding="utf-8",
    )
    (root / "git-loopy/tui/Cargo.toml").write_text(
        "\n".join(
            ("[package]", 'name = "git-loopy-tui"', f'version = "{version}"', "")
        ),
        encoding="utf-8",
    )
    (root / "git-loopy/tui/Cargo.lock").write_text(
        "\n".join(
            ("[[package]]", 'name = "git-loopy-tui"', f'version = "{version}"', "")
        ),
        encoding="utf-8",
    )
    (root / "git-loopy/tui/README.md").write_text(
        f'{{"name": "git-loopy-tui", "version": "{version}"}}\n',
        encoding="utf-8",
    )
    (root / "git-loopy/conformance/release-version.json").write_text(
        json.dumps(
            {
                "expected_release_version": version,
                "expected_python_distribution_version": python_version,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def commit_release_version(root: Path, version: str) -> str:
    """Declare a Release version, retaining any already-committed notes."""
    write_release_metadata(root, version)
    notes = root / f"docs/releases/v{version}.md"
    if not notes.exists():
        notes.write_text(f"# git-loopy {version}\n\nAdvance.\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", f"Declare {version}")
    return git(root, "rev-parse", "HEAD")


@dataclass(frozen=True)
class ReopenWalkCase:
    """Named history steps and literal expectations at both entry points."""

    versions: dict[str, str]
    remaining: tuple[str, ...]
    withdrawn: tuple[str, ...]

    def commit_history(self, root: Path) -> dict[str, str]:
        commits = {"original": git(root, "rev-parse", "HEAD")}
        for name, version in self.versions.items():
            commits[name] = commit_release_version(root, version)
        return commits


# Each history starts with an unpublished 0.11.3.
REOPEN_WALK_CASES = [
    ReopenWalkCase(
        {"reopen": "0.11.3-rc.1", "repromotion": "0.11.3"},
        ("repromotion",), ("original",),
    ),
    ReopenWalkCase(
        {"advance": "0.12.0-alpha.1", "restored": "0.11.3", "reopen": "0.11.3-rc.1"},
        (), ("original", "restored"),
    ),
    ReopenWalkCase(
        {"next_target": "0.12.0", "advance": "0.13.0-alpha.1"},
        ("original", "next_target"), (),
    ),
    ReopenWalkCase(
        {"next_target": "0.12.0", "restored": "0.11.3"},
        ("original", "next_target", "restored"), (),
    ),
    ReopenWalkCase(
        {
            "reopen": "0.11.3-rc.1", "repromotion": "0.11.3",
            "reopen_again": "0.11.3-rc.2", "final_promotion": "0.11.3",
        },
        ("final_promotion",), ("original", "repromotion"),
    ),
    ReopenWalkCase(
        {
            "reopen": "0.11.3-rc.1", "repromotion": "0.11.3",
            "next_target": "0.12.0", "advance": "0.13.0-alpha.1",
        },
        ("repromotion", "next_target"), ("original",),
    ),
]


def trunk_repository(
    root: Path,
    version: str,
    *,
    agents_md: str = AGENTS_MD,
    distribution_mode: str = "source-only",
) -> Path:
    """A real scratch clone carrying a complete source distribution and history.

    The scratch repository declares its **own** distribution mode rather than
    inheriting this repository's. A scenario's promise is part of the scenario:
    were it copied verbatim, every publication case here would silently change
    meaning the day git-loopy itself flipped modes, and the case that proves a
    source-only promise is refused an artifact-bearing input would fail for a
    reason that has nothing to do with the behaviour it pins.
    """
    (root / "git-loopy/python").mkdir(parents=True)
    (root / "git-loopy/tui").mkdir(parents=True)
    (root / "git-loopy/conformance").mkdir(parents=True)
    (root / "docs/releases").mkdir(parents=True)
    for tree in (
        "git-loopy/python/git_loopy",
        "git-loopy/shell",
        "git-loopy/powershell",
        "git-loopy/paths",
    ):
        shutil.copytree(
            REPOSITORY_ROOT / tree,
            root / tree,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    license_bytes = (REPOSITORY_ROOT / "LICENSE").read_bytes()
    (root / "LICENSE").write_bytes(license_bytes)
    (root / "README.md").write_text(_README_MD, encoding="utf-8")
    shutil.copy2(
        REPOSITORY_ROOT / "git-loopy/python/README.md",
        root / "git-loopy/python/README.md",
    )
    shutil.copy2(
        REPOSITORY_ROOT / "git-loopy/python/hatch_build.py",
        root / "git-loopy/python/hatch_build.py",
    )
    for skill_name in _SKILL_NAMES:
        skill_dir = root / "skills" / skill_name
        skill_dir.mkdir(parents=True)
        (skill_dir / "LICENSE").write_bytes(license_bytes)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {skill_name}\ndescription: {skill_name} skill.\n---\n\n# {skill_name}\n",
            encoding="utf-8",
        )
        if skill_name == "code-review":
            scripts_dir = skill_dir / "scripts"
            scripts_dir.mkdir()
            helper = scripts_dir / "review-clean-record.py"
            helper.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
            helper.chmod(0o755)
    setup_skill = root / "skills" / "setup-git-loopy-skills"
    setup_skill.mkdir(parents=True)
    (setup_skill / "LICENSE").write_bytes(license_bytes)
    (setup_skill / "SKILL.md").write_text(
        "---\nname: setup-git-loopy-skills\ndescription: Setup.\n---\n\n# Setup\n",
        encoding="utf-8",
    )
    shutil.copy2(
        REPOSITORY_ROOT / "skills/setup-git-loopy-skills/triage-labels.md",
        setup_skill / "triage-labels.md",
    )
    profiles_dir = root / "profiles"
    profiles_dir.mkdir(parents=True)
    for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
        required = (
            "to-tickets"
            if key == "planning"
            else "code-review"
            if key == "review"
            else "diagnosing-bugs"
            if key == "bugfix"
            else "tdd"
        )
        access = "read-only" if key == "review" else "full"
        (profiles_dir / f"{key}.md").write_text(
            f"---\nrequired-skills:\n  - {required}\npermitted-skills: []\naccess: {access}\n---\n\n# {key}\n",
            encoding="utf-8",
        )
    (root / "git-loopy/conformance/event-schema.json").write_text(
        '{"contract_version": "2.8"}\n', encoding="utf-8"
    )
    policy = json.loads(
        (REPOSITORY_ROOT / "git-loopy/conformance/release-trust.json").read_text(
            encoding="utf-8"
        )
    )
    policy["distribution_mode"] = distribution_mode
    (root / "git-loopy/conformance/release-trust.json").write_text(
        json.dumps(policy, indent=2) + "\n", encoding="utf-8"
    )
    (root / "AGENTS.md").write_text(agents_md, encoding="utf-8")

    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Release Rehearsal")
    git(root, "config", "user.email", "release-rehearsal@example.invalid")

    write_release_metadata(root, "0.11.0-alpha.1")
    (root / "docs/releases/v0.11.0-alpha.1.md").write_text(
        "# git-loopy 0.11.0-alpha.1\n\nFirst advance.\n", encoding="utf-8"
    )
    git(root, "add", ".")
    git(root, "commit", "-qm", "chore(release): advance Release line to 0.11.0-alpha.1")

    write_release_metadata(root, version)
    (root / f"docs/releases/v{version}.md").write_text(
        f"# git-loopy {version}\n\nSecond advance.\n", encoding="utf-8"
    )
    git(root, "add", ".")
    git(root, "commit", "-qm", f"chore(release): advance Release line to {version}")
    return root
