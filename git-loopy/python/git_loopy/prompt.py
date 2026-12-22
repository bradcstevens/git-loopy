"""Run instructions and the Skill-list syntax shared by Agent profiles."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Mapping

from . import settings

if TYPE_CHECKING:
    from .catalog_snapshot import CatalogSnapshot

__all__ = [
    "PromptMetadataError",
    "PromptMetadataFailure",
    "RequiredSkills",
    "load_prompt",
    "minimal_skill_policy",
    "packaged_prompt_path",
    "parse_required_skills",
    "resolve_required_skills",
    "validate_run_instructions",
]

_SKILL_NAME = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_YAML_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)")
_FRONTMATTER_KEY = re.compile(r"([A-Za-z][A-Za-z0-9_-]*):[ \t]*(.*)")
_EMPTY_YAML_SEQUENCE = re.compile(r"\[[ \t]*\]")


class PromptMetadataFailure(str, Enum):
    """Stable failure categories suitable for Run preflight diagnostics."""

    MALFORMED_FRONTMATTER = "malformed_frontmatter"
    NON_STRING_REQUIRED_SKILL = "non_string_required_skill"
    DUPLICATE_REQUIRED_SKILL = "duplicate_required_skill"
    INVALID_REQUIRED_SKILL_NAME = "invalid_required_skill_name"
    RETIRED_REQUIRED_SKILLS = "retired_required_skills"


class PromptMetadataError(ValueError):
    """A typed prompt-metadata validation failure."""

    def __init__(self, failure: PromptMetadataFailure, message: str) -> None:
        super().__init__(message)
        self.failure = failure


@dataclass(frozen=True)
class RequiredSkills:
    """Required Skills resolved from the installed in-Run profiles."""

    required_skills: tuple[str, ...]
    migration_warning: bool


def _malformed(message: str) -> PromptMetadataError:
    return PromptMetadataError(
        PromptMetadataFailure.MALFORMED_FRONTMATTER,
        message,
    )


def _parse_required_skill(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        value = value[1:-1]
    elif value.startswith(("'", '"')):
        raise _malformed("Required Skill string has an unmatched quote")

    if (
        value.lower() in {"null", "true", "false", "~"}
        or _YAML_NUMBER.fullmatch(value)
        or value.startswith(("[", "{"))
    ):
        raise PromptMetadataError(
            PromptMetadataFailure.NON_STRING_REQUIRED_SKILL,
            f"Required Skill entries must be strings, got {value!r}",
        )
    if not _SKILL_NAME.fullmatch(value):
        raise PromptMetadataError(
            PromptMetadataFailure.INVALID_REQUIRED_SKILL_NAME,
            f"Required Skill names must be canonical, got {value!r}",
        )
    return value


def parse_required_skills(prompt_text: str) -> tuple[str, ...] | None:
    """Parse a leading ``required-skills`` frontmatter sequence when present."""
    lines = prompt_text.splitlines()
    if not lines or lines[0] != "---":
        return None

    try:
        closing_index = lines.index("---", 1)
    except ValueError as exc:
        raise PromptMetadataError(
            PromptMetadataFailure.MALFORMED_FRONTMATTER,
            "prompt frontmatter is missing its closing '---'",
        ) from exc

    frontmatter = lines[1:closing_index]
    required_skills: tuple[str, ...] | None = None
    required_key_seen = False
    index = 0
    while index < len(frontmatter):
        line = frontmatter[index]
        if not line or line.startswith("#"):
            index += 1
            continue
        if line[0].isspace():
            raise _malformed(f"unexpected indented frontmatter line: {line!r}")

        key_match = _FRONTMATTER_KEY.fullmatch(line)
        if key_match is None:
            raise _malformed(f"invalid frontmatter line: {line!r}")
        key, inline_value = key_match.groups()
        inline_value = inline_value.rstrip()
        index += 1

        if key != "required-skills":
            while index < len(frontmatter) and (
                not frontmatter[index] or frontmatter[index][0].isspace()
            ):
                index += 1
            continue
        if required_key_seen:
            raise _malformed("required-skills may be declared only once")
        required_key_seen = True
        if _EMPTY_YAML_SEQUENCE.fullmatch(inline_value):
            required_skills = ()
            continue
        if inline_value:
            raise _malformed("required-skills must be a block sequence or []")

        names: list[str] = []
        while index < len(frontmatter) and frontmatter[index].startswith("  - "):
            name = _parse_required_skill(
                frontmatter[index].removeprefix("  - ").strip()
            )
            if name in names:
                raise PromptMetadataError(
                    PromptMetadataFailure.DUPLICATE_REQUIRED_SKILL,
                    f"Required Skill {name!r} is listed more than once",
                )
            names.append(name)
            index += 1
        if not names:
            raise _malformed("required-skills must contain a sequence or explicit []")
        while index < len(frontmatter) and (
            not frontmatter[index] or frontmatter[index].startswith("#")
        ):
            index += 1
        if index < len(frontmatter) and frontmatter[index][0].isspace():
            raise _malformed(
                f"invalid required-skills sequence line: {frontmatter[index]!r}"
            )
        required_skills = tuple(sorted(names))

    return required_skills


def validate_run_instructions(prompt_text: str) -> None:
    """Refuse the retired contract before interpreting its value."""
    lines = prompt_text.splitlines()
    if lines and lines[0] == "---":
        for line in lines[1:]:
            if line == "---":
                break
            if re.match(r"""(?:required-skills|'required-skills'|"required-skills")\s*:""", line):
                raise PromptMetadataError(
                    PromptMetadataFailure.RETIRED_REQUIRED_SKILLS,
                    "Remove 'required-skills' from PROMPT.md; Required Skills "
                    "come only from the installed Agent profiles.",
                )
    parse_required_skills(prompt_text)


def resolve_required_skills(
    prompt_text: str,
    *,
    env: Mapping[str, str] | None = None,
    expected_target: CatalogSnapshot | None = None,
) -> RequiredSkills:
    """Validate Run instructions and read the installed profiles' contract."""
    from .skill_install import installed_required_skills

    validate_run_instructions(prompt_text)
    return RequiredSkills(
        required_skills=installed_required_skills(
            env, expected_target=expected_target
        ),
        migration_warning=False,
    )


def minimal_skill_policy(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Return exactly the installed in-Run profiles' Required Skills."""
    from .skill_install import installed_required_skills

    return installed_required_skills(env)


def packaged_prompt_path() -> Path:
    """The Run instructions this distribution ships, as a filesystem path.

    The last candidate in :func:`load_prompt`'s precedence chain, published
    because ``update`` replaces an untouched override with exactly this content
    (ADR-0054). Locating it a second time is how a refresh comes to record
    provenance for a file no Run reads.
    """
    return Path(str(files("git_loopy") / settings.PROMPT_FILENAME))


def load_prompt(repo_root: Path, env: Mapping[str, str]) -> str:
    """Load Run instructions with project, global, then packaged precedence."""
    candidates = (
        repo_root / "git-loopy" / "prompt.md",
        repo_root / "git-loopy" / settings.PROMPT_FILENAME,
        settings.global_prompt_path(env),
        packaged_prompt_path(),
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate.read_text(encoding="utf-8")
    raise FileNotFoundError(
        "prompt file not found: no project override "
        f"(under {repo_root}/git-loopy/), no global override "
        f"({settings.global_prompt_path(env)}), and no packaged default"
    )
