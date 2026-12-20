"""This repository maintains one authoritative public Skill collection (#340, #1069).

#338 and #340 retired the unmaintained `.copilot/skills/` checkout catalog so a
Run reads only its verified installed catalog (`<config-home>/git-loopy/skills/`,
ADR-0025). Under ADR-0109 (#1069), `skills/` at the repository root is the one
authoritative authoring home for the public Skill collection, while private
maintainer automation lives under `scripts/upstream-sync/skills/` outside
automatic client discovery.

These guards check the git-tracked file list so a second editable catalog
(`.copilot/`, `.github/skills/`, `.agents/skills/`, `.claude/skills/`, or stray
`SKILL.md` prompts outside `skills/` and `scripts/upstream-sync/skills/`) cannot
re-establish itself, and a checkout is never used as a Run's live Skill source.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest


_AUTHORITATIVE_PUBLIC_SKILLS_PREFIX = "skills/"
_MAINTENANCE_ONLY_SKILLS_PREFIX = "scripts/upstream-sync/skills/"
_FORBIDDEN_DISCOVERY_TREES: tuple[str, ...] = (
    ".copilot",
    ".github/skills",
    ".github/agents",
    ".agents",
    ".claude",
)


def _find_repo_root() -> Path | None:
    """The first ancestor holding both ``docs/adr/`` and ``GLOSSARY.md``."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


def _tracked(repo_root: Path, *pathspec: str) -> list[str]:
    """Repo-relative POSIX paths of every git-tracked file under a pathspec."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-z", "--", *pathspec],
            capture_output=True,
            check=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):  # pragma: no cover - no git
        return []
    return [path for path in completed.stdout.split("\0") if path]


def find_stray_tracked_skill_catalog_entries(repo_root: Path) -> list[str]:
    """Return tracked discovery-root files or ``SKILL.md`` prompts outside the one public collection."""
    offenders = set(_tracked(repo_root, *_FORBIDDEN_DISCOVERY_TREES))
    for prompt in _tracked(repo_root, "*SKILL.md"):
        name = PurePosixPath(prompt).name
        if name != "SKILL.md":
            offenders.add(prompt)
            continue
        if prompt.startswith(_AUTHORITATIVE_PUBLIC_SKILLS_PREFIX) and len(PurePosixPath(prompt).parts) >= 3:
            continue
        if prompt.startswith(_MAINTENANCE_ONLY_SKILLS_PREFIX) and len(PurePosixPath(prompt).parts) == 5:
            continue
        offenders.add(prompt)
    return sorted(offenders)


@pytest.fixture(scope="module")
def repo_root() -> Path:
    root = _find_repo_root()
    if root is None:  # pragma: no cover - installed-wheel run
        pytest.skip("repo root not found (installed-wheel run) -- nothing to scan")
    if not _tracked(root, "*.md"):  # pragma: no cover - no git
        pytest.skip("git-tracked file list unavailable -- nothing to scan")
    return root


def test_the_repository_tracks_no_automatic_client_discovery_trees(repo_root: Path) -> None:
    """Automatic client discovery roots stay empty so opening the checkout activates nothing."""
    tracked = _tracked(repo_root, *_FORBIDDEN_DISCOVERY_TREES)

    assert tracked == [], (
        "this repository tracks automatic client discovery files again "
        "(`.copilot`, `.github/skills`, `.github/agents`, `.agents`, `.claude`). "
        "Keep the public Skill collection under `skills/`, interactive agents "
        "opt-in under `agents/`, and runs isolated to the installed catalog "
        f"(ADR-0025, ADR-0109): {tracked[:10]}"
    )


def test_the_repository_tracks_one_authoritative_public_skill_collection(
    repo_root: Path,
) -> None:
    """Every public Skill prompt lives under ``skills/<name>/``, with no second editable catalog."""
    public_prompts = [
        path
        for path in _tracked(repo_root, "skills")
        if PurePosixPath(path).name == "SKILL.md"
    ]
    assert public_prompts, "expected the authoritative public Skill collection under `skills/`"

    stray = find_stray_tracked_skill_catalog_entries(repo_root)
    assert stray == [], (
        "tracked Skill definitions outside the one authoritative public `skills/` "
        "collection (and the inactive `scripts/upstream-sync/skills/` maintainer "
        f"archive) establish a second editable catalog: {stray}"
    )


def test_stray_skill_catalog_guard_rejects_second_editable_catalogs(
    tmp_path: Path,
) -> None:
    """A disposable repository with a second editable catalog fails naming each stray path."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    files = {
        "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Public.\n---\n",
        "scripts/upstream-sync/skills/upstream-sync/SKILL.md": "---\nname: upstream-sync\ndescription: Private.\n---\n",
        ".copilot/skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Duplicate.\n---\n",
        ".github/skills/extra/SKILL.md": "---\nname: extra\ndescription: Hidden.\n---\n",
        "git-loopy/python/git_loopy/skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Vendored.\n---\n",
    }
    for rel, content in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)

    assert find_stray_tracked_skill_catalog_entries(tmp_path) == [
        ".copilot/skills/tdd/SKILL.md",
        ".github/skills/extra/SKILL.md",
        "git-loopy/python/git_loopy/skills/tdd/SKILL.md",
    ]


def test_a_checkout_is_never_used_as_the_runners_live_skill_source(
    repo_root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Pointing a Run at a checkout containing ``skills/`` still resolves only the installed catalog."""
    from git_loopy import session as session_module

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    checkout_with_skills = tmp_path / "checkout"
    (checkout_with_skills / "skills" / "tdd").mkdir(parents=True)
    (checkout_with_skills / "skills" / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Live checkout edit.\n---\n",
        encoding="utf-8",
    )

    for workdir in (repo_root, checkout_with_skills):
        directories = session_module._skill_directories(str(workdir))
        expected_installed = (tmp_path / "config" / "git-loopy" / "skills").resolve()
        assert [Path(os.path.abspath(entry)).resolve() for entry in directories] == [
            expected_installed
        ]
        resolved_workdir = workdir.resolve()
        for entry in directories:
            entry_path = Path(os.path.abspath(entry)).resolve()
            assert entry_path != (resolved_workdir / "skills").resolve()
            assert (resolved_workdir / "skills").resolve() not in entry_path.parents


class _TrackingGit:
    """The narrowest stand-in for the tracking question a policy asks."""

    def __init__(self, tracked: set[Path]) -> None:
        self._tracked = tracked

    def is_tracked(self, path: Path) -> bool:
        return path in self._tracked


def test_a_consumer_repositorys_versioned_project_skill_still_resolves(
    tmp_path: Path,
) -> None:
    """Removing *this* repository's tree says nothing about a consumer's.

    ADR-0025 stopped git-loopy walking `<repo>/.copilot/skills` itself, and
    `test_catalog_resolves_installed_then_copilot_winners` holds that. What it
    did not retire is the **project** Skill source the agent client reports: a
    consuming repository that versions a house Skill still gets it into the
    **Skill catalog**, still has it validated as versioned, and still loses it
    to the **installed catalog** on a name clash -- which is the precedence the
    closed-world **Skill policy** depends on. Deleting the vocabulary alongside
    the tree would take a consumer's Skills with it.
    """
    from git_loopy.skill_catalog import build_skill_catalog
    from git_loopy.skill_policy import collect_project_skill_tracking

    installed = tmp_path / "installed"
    (installed / "shared").mkdir(parents=True)
    (installed / "shared" / "SKILL.md").write_text(
        "---\nname: shared\ndescription: Installed shared\n---\n", encoding="utf-8"
    )

    house = tmp_path / "repo" / ".copilot" / "skills" / "house-style" / "SKILL.md"
    clashing = tmp_path / "repo" / ".copilot" / "skills" / "shared" / "SKILL.md"
    reported = [
        SimpleNamespace(
            name=name,
            description=f"Project {name}",
            enabled=True,
            source="project",
            user_invocable=True,
            path=str(path),
            plugin_name=None,
        )
        for name, path in (("house-style", house), ("shared", clashing))
    ]

    catalog = build_skill_catalog(
        reported,
        repo_root=tmp_path / "repo",
        installed_skills_dir=installed,
    )

    assert catalog.winners["house-style"].source_kind == "project"
    assert catalog.winners["house-style"].description == "Project house-style"
    assert catalog.winners["shared"].source_kind == "packaged", (
        "the installed catalog must still win a name clash, or which Skills ran "
        "goes back to depending on the repository a Run was pointed at"
    )

    versioned = catalog.winners["house-style"].project_path
    assert versioned == house.parent, (
        "a project winner's versioned surface is the Skill directory the "
        "repository tracks, not just its SKILL.md"
    )
    assert collect_project_skill_tracking(
        catalog, _TrackingGit({versioned})
    ) == frozenset({"house-style"}), (
        "a versioned project Skill must still be recognized as versioned"
    )
    assert collect_project_skill_tracking(catalog, _TrackingGit(set())) == frozenset(), (
        "an untracked project Skill is not versioned, so the policy must not "
        "treat it as reproducible"
    )
