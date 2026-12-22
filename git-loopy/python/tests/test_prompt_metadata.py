from __future__ import annotations

from pathlib import Path

import pytest

from git_loopy.prompt import (
    PromptMetadataError,
    PromptMetadataFailure,
    minimal_skill_policy,
    parse_required_skills,
    resolve_required_skills,
)
from git_loopy.agent_profiles import (
    load_planning_profile,
    load_session_profile,
    required_profile_skills,
    validate_profiles,
)
from git_loopy.config import EXECUTION_TASK_TYPE_KEYS
from git_loopy.skill_install import installed_required_skills
from tests.pinned_catalog import live_checkout_snapshot

EXPECTED_PROFILE_REQUIRED_SKILLS = (
    "code-review",
    "diagnosing-bugs",
    "tdd",
)


def test_parse_required_skills_from_leading_frontmatter() -> None:
    prompt = """\
---
required-skills:
  - tdd
  - code-review
---
# Instructions
"""

    assert parse_required_skills(prompt) == ("code-review", "tdd")


def test_required_skills_allows_other_metadata_and_blank_lines() -> None:
    prompt = """\
---
title: Run instructions
required-skills:
  - "tdd"

# Future metadata remains independent.
owner: git-loopy
---
"""

    assert parse_required_skills(prompt) == ("tdd",)


@pytest.mark.parametrize("empty_sequence", ["[]  ", "[ ]"])
def test_explicit_empty_required_skills_is_retired(
    empty_sequence: str,
) -> None:
    prompt = f"---\nrequired-skills: {empty_sequence}\n---\n# Instructions\n"

    with pytest.raises(PromptMetadataError, match="Remove.*required-skills"):
        resolve_required_skills(prompt)


@pytest.mark.parametrize(
    "prompt",
    [
        "# Legacy instructions\n",
        "---\ntitle: Legacy instructions\n---\n# Instructions\n",
    ],
)
def test_custom_prompt_without_required_skills_uses_profiles(
    prompt: str,
) -> None:
    result = resolve_required_skills(prompt)

    assert result.required_skills == EXPECTED_PROFILE_REQUIRED_SKILLS
    assert result.migration_warning is False


def test_unterminated_frontmatter_is_a_typed_failure() -> None:
    with pytest.raises(PromptMetadataError) as raised:
        parse_required_skills("---\nrequired-skills:\n  - tdd\n")

    assert raised.value.failure is PromptMetadataFailure.MALFORMED_FRONTMATTER


def test_non_string_required_skill_is_a_typed_failure() -> None:
    prompt = "---\nrequired-skills:\n  - 42\n---\n"

    with pytest.raises(PromptMetadataError) as raised:
        parse_required_skills(prompt)

    assert raised.value.failure is PromptMetadataFailure.NON_STRING_REQUIRED_SKILL


def test_duplicate_required_skill_is_a_typed_failure() -> None:
    prompt = "---\nrequired-skills:\n  - tdd\n  - tdd\n---\n"

    with pytest.raises(PromptMetadataError) as raised:
        parse_required_skills(prompt)

    assert raised.value.failure is PromptMetadataFailure.DUPLICATE_REQUIRED_SKILL


def test_non_canonical_required_skill_name_is_a_typed_failure() -> None:
    prompt = "---\nrequired-skills:\n  - Code Review\n---\n"

    with pytest.raises(PromptMetadataError) as raised:
        parse_required_skills(prompt)

    assert raised.value.failure is PromptMetadataFailure.INVALID_REQUIRED_SKILL_NAME


@pytest.mark.parametrize(
    "frontmatter",
    [
        "---\nrequired-skills:\n---\n",
        "---\nrequired-skills: tdd\n---\n",
        "---\nrequired-skills:\n  tdd\n---\n",
        "---\nrequired-skills:\n  - tdd\n  nope\n---\n",
        "---\nnot yaml\n---\n",
    ],
)
def test_unsupported_or_invalid_frontmatter_is_malformed(frontmatter: str) -> None:
    with pytest.raises(PromptMetadataError) as raised:
        parse_required_skills(frontmatter)

    assert raised.value.failure is PromptMetadataFailure.MALFORMED_FRONTMATTER


def test_installed_profiles_define_the_minimal_skill_policy() -> None:
    assert installed_required_skills() == EXPECTED_PROFILE_REQUIRED_SKILLS
    assert minimal_skill_policy() == EXPECTED_PROFILE_REQUIRED_SKILLS


def test_legacy_custom_prompt_uses_profiles_without_a_migration_warning() -> None:
    result = resolve_required_skills("# Legacy custom instructions\n")

    assert result.required_skills == EXPECTED_PROFILE_REQUIRED_SKILLS
    assert result.migration_warning is False



def _repo_root() -> Path | None:
    """First ancestor holding both ``docs/adr/`` and ``GLOSSARY.md`` (else None)."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None

def test_every_required_skill_exists_at_the_pinned_revision() -> None:
    """The seven Agent profiles resolve against the live combined checkout offline (#1076).

    Validates all seven profiles (`planning`, `review`, `implementation`,
    `bugfix`, `test`, `docs`, `chore`), their Required and Permitted Skills,
    access levels, the read-only Reviewer, and the outside-Run exclusions directly
    from the authoritative root `profiles/` and `skills/` directories without
    any external acquisition, network call, or skip.
    """
    root = _repo_root()
    if root is None:  # pragma: no cover - installed wheel, no source checkout
        pytest.skip("no source checkout")
    snapshot = live_checkout_snapshot(root)
    skills_root = snapshot.skills_dir
    profiles_root = snapshot.profiles_dir
    assert validate_profiles(
        root,
        profiles_directory="profiles",
        skills_directory="skills",
    ) == ()

    planner = load_planning_profile(profiles_root, skills=skills_root)
    assert planner.access == "full"
    assert "to-tickets" in planner.required

    required_union = required_profile_skills(profiles_root, skills=skills_root)
    assert required_union == EXPECTED_PROFILE_REQUIRED_SKILLS
    missing = [
        name
        for name in required_union
        if not (skills_root / name / "SKILL.md").is_file()
    ]
    assert missing == [], (
        f"the profiles require Skills missing from root skills/: {missing}"
    )

    reviewer = load_session_profile(profiles_root, "review", skills=skills_root)
    assert reviewer.access == "read-only"
    assert "code-review" in reviewer.required

    # Catalog membership and even an operator enable do not expose these
    # outside-Run Skills through any in-Run Agent profile (#767).
    outside_run = ("release-assessment", "release", "next")
    for key in (*EXECUTION_TASK_TYPE_KEYS, "review"):
        profile = load_session_profile(
            profiles_root, key, skills=skills_root,
        )
        if key != "review":
            assert profile.access == "full", key
        assert not set(outside_run) & set(profile.required), key
        assert not set(outside_run) & set(profile.permitted), key
        assert not set(outside_run) & profile.exposure(outside_run), key
