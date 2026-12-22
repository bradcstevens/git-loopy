"""Single-repository Skills project guidance replaces cross-repo publish-then-pin (#634, #1083).

Under ADR-0109, ``bradcstevens/git-loopy`` is the sole authoring home of the
**Skills project** (`skills/`, `profiles/`, `scripts/`, `docs/skills/`,
`LICENSE`), replacing ADR-0064's two-repository publish-prove-pin sequence while
keeping ``bradcstevens/git-loopy-skills`` strictly read-only for pre-cutover
Releases and historical links.

These guards pin the active documents an Iteration, contributor, and operator
actually read — ``AGENTS.md``, ``docs/agents/skills-repository.md``, both
``PROMPT.md`` copies, ``docs/skill-catalog-source.md``, and the ADR relationship
— so the retired sibling-clone and pin-bump instructions cannot come back.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from git_loopy.gate import parse_feedback_loops


def _find_repo_root() -> Path | None:
    """First ancestor holding both ``docs/adr/`` and ``GLOSSARY.md`` (else None)."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


@pytest.fixture(scope="module")
def repo_root() -> Path:
    root = _find_repo_root()
    if root is None:  # pragma: no cover - installed wheel, no source checkout
        pytest.skip("no source checkout: this guard is about the repo's own docs")
    return root


@pytest.fixture(scope="module")
def agents_md(repo_root: Path) -> str:
    return (repo_root / "AGENTS.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def skills_repository_reference(repo_root: Path) -> str:
    return (repo_root / "docs/agents/skills-repository.md").read_text(
        encoding="utf-8"
    )


def test_agents_md_points_skill_changes_to_the_reference(agents_md: str) -> None:
    assert (
        "When changing a Skill or Agent profile, follow [Skills repository "
        "guidance](docs/agents/skills-repository.md)."
        in agents_md
    )
    assert "skill_source.json" not in agents_md
    assert "npx skills add bradcstevens/git-loopy-skills" not in agents_md
    assert "npx skills add bradcstevens/git-loopy" in agents_md
    assert "--skill <name>" in agents_md
    assert "--full-depth" in agents_md
    assert "wins on a name clash" in agents_md


def _section(text: str, heading: str) -> str:
    """Body of ``heading`` until the next heading at the same or higher level."""
    lines = text.splitlines()
    start = next(
        (index for index, line in enumerate(lines) if line.strip() == heading),
        None,
    )
    assert start is not None, f"missing heading {heading!r}"
    level = len(heading) - len(heading.lstrip("#"))
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.startswith("#"):
            line_level = len(line) - len(line.lstrip("#"))
            if line_level <= level:
                end = index
                break
    return "\n".join(lines[start:end])


def test_skills_repository_reference_describes_combined_authoring_home(
    skills_repository_reference: str,
) -> None:
    """`bradcstevens/git-loopy` is the sole authoring home; sibling clone and pin-last are gone (#1083)."""
    collapsed = " ".join(skills_repository_reference.split())
    for required in (
        "bradcstevens/git-loopy",
        "sole authoring home",
        "skills/<name>/SKILL.md",
        "profiles/*.md",
        "Catalog snapshot",
        "sync-shared-skill-resources.py --write",
        "sync-model-inventory.py --write",
        "sync_skill_headers.py --skills-repo . --write",
        "build-readme.mjs",
        "python -m git_loopy.skill_candidate",
        "bash scripts/validate-skills.sh",
        "scripts/link-skills.sh",
        "read-only",
    ):
        assert required in collapsed, required
    for retired in (
        "git clone https://github.com/bradcstevens/git-loopy-skills.git",
        "../git-loopy-skills",
        "skill_source.json",
        "Pin last",
    ):
        assert retired not in collapsed, retired


@pytest.fixture(scope="module")
def run_instructions(repo_root: Path) -> str:
    """The Run instructions an Iteration reads (``git-loopy/PROMPT.md``)."""
    return (repo_root / "git-loopy" / "PROMPT.md").read_text(encoding="utf-8")


def test_run_instructions_authorize_in_repo_skill_changes_and_forbid_former_repo(
    run_instructions: str,
) -> None:
    """An Iteration edits `skills/` or `profiles/` here and never touches the former repo (#1083)."""
    assert "# PAIRED SKILL CHANGE" not in run_instructions
    text = " ".join(_section(run_instructions, "# SKILL AND PROFILE CHANGES").split())
    for required in (
        "edit `skills/` or `profiles/` directly in this checkout",
        "bound issue only",
        "do not touch the historical read-only `bradcstevens/git-loopy-skills` repository",
        "python -m git_loopy.skill_candidate",
        "Catalog snapshot",
        "until that Runner is rebuilt",
    ):
        assert required in text, required
    for retired in ("does not move the pin", "upstream revision", "sibling clone", "pin bump"):
        assert retired not in text, retired


def test_adr_cutover_relationships_and_preserved_history_are_recorded(repo_root: Path) -> None:
    """ADR-0109 and the amended ADRs record what changed at cutover and preserve historical text."""
    adr_109 = (repo_root / "docs/adr/0109-git-loopy-owns-the-skills-project.md").read_text(
        encoding="utf-8"
    )
    for ref in ("ADR-0023", "ADR-0025", "ADR-0064", "ADR-0086"):
        assert ref in adr_109, ref

    adr_64 = " ".join(
        (repo_root / "docs/adr/0064-a-paired-skill-change-is-published-proved-then-pinned.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "ADR-0109" in adr_64
    assert "Contract-carrying Skill" in adr_64

    for earlier in (
        "0023-pinned-external-skill-catalog.md",
        "0025-installed-skill-catalog.md",
        "0086-agent-profiles-are-markdown-beside-the-skills-proved-and-installed-with-the-catalog.md",
        "0087-the-planner-is-generated-from-the-pin-and-launched-into-the-loop-engineers-harness.md",
        "0094-a-promotion-proves-the-installation-it-ships-and-declares-the-live-proof-it-cannot-obtain.md",
    ):
        earlier_text = (repo_root / "docs" / "adr" / earlier).read_text(encoding="utf-8")
        assert "ADR-0109" in earlier_text, earlier

    adr_94 = " ".join(
        (
            repo_root
            / "docs"
            / "adr"
            / "0094-a-promotion-proves-the-installation-it-ships-and-declares-the-live-proof-it-cannot-obtain.md"
        )
        .read_text(encoding="utf-8")
        .split()
    )
    assert "ten observations" in adr_94
    assert "denies catalog network fetches" in adr_94
    assert "no live spend" in adr_94

    glossary = " ".join((repo_root / "GLOSSARY.md").read_text(encoding="utf-8").split())
    assert "ten observations with substitute external services and no live spend" in glossary
    assert "denies catalog network fetches" in glossary

    gitignore_comments = "\n".join(
        line
        for line in (repo_root / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.lstrip().startswith("#")
    )
    assert "checks the pinned revision out here" not in gitignore_comments
    assert "installs from the pin" not in gitignore_comments
    assert "ADR-0109" in gitignore_comments


def test_the_gate_still_runs_from_this_repository_alone(
    agents_md: str, skills_repository_reference: str
) -> None:
    """Gate rows reach no network and require neither Node nor Ruby on every Integration host."""
    commands = [
        loop.command
        for loop in parse_feedback_loops(agents_md)
        if loop.runnable
    ]
    assert commands, "the gate has no runnable loop to run from this repository"
    offenders = [
        command
        for command in commands
        if any(
            token in command
            for token in (
                "git-loopy-skills",
                "skill_source",
                "skill_candidate",
                "validate-skills.sh",
                "https://",
                "git clone",
            )
        )
    ]
    assert not offenders, (
        "a declared feedback loop leaves this checkout or reaches the network: "
        f"{offenders}"
    )
    surface = " ".join(skills_repository_reference.split())
    assert "reaches no network" in surface
    assert "this repository alone" in surface


def test_catalog_source_guidance_explains_cutover_and_retires_pin_last(repo_root: Path) -> None:
    """Operator/maintainer catalog guidance removes publish-then-pin and explains ADR-0023/0025/0064 cutover."""
    guidance = (
        repo_root / "docs" / "skill-catalog-source.md"
    ).read_text(encoding="utf-8")
    cutover = " ".join(
        _section(guidance, "## What changed at cutover, and what stays true").split()
    )
    for required in (
        "ADR-0023",
        "ADR-0025",
        "ADR-0064",
        "ADR-0086",
        "ADR-0087",
        "Existing Releases",
        "Personal installs",
        "Minimal Skill policy",
        "Planner",
    ):
        assert required in cutover, required
    authoring = " ".join(
        _section(guidance, "## Authoring, validating and rebuilding in one repository").split()
    )
    assert "no external pin to bump last" in authoring
    assert "python -m git_loopy.skill_candidate" in authoring
    assert "bash scripts/validate-skills.sh" in authoring
    assert "Rebuild to update an installed Runner" in authoring
    assert "unbuilt editable checkout" in authoring
    when_installed = " ".join(
        _section(guidance, "## When it installs, and how upgrade and recovery work").split()
    )
    assert "catalog setup and repair open no network connection" in when_installed
    assert "no network connection is opened" not in guidance
    assert "## Acquiring it by hand" not in guidance
    assert "## Refreshing the catalog" not in guidance
