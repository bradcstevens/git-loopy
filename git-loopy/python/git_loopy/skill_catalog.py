"""Discover and normalize the metadata-only Skill catalog."""

from __future__ import annotations

import ast
import inspect
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Iterable

from .skill_policy import SkillCatalog, SkillCatalogWinner, is_canonical_skill_name

_SOURCE_KINDS = {
    "project": "project",
    "inherited": "inherited",
    "personal-copilot": "personal",
    "personal-agents": "personal",
    "plugin": "plugin",
    "custom": "custom",
    # Provider-backed Skills are custom, not trusted runtime built-ins.
    "sdk": "custom",
    "mcp": "custom",
    "builtin": "builtin",
}
_SDK_SKILL_SOURCES = frozenset(_SOURCE_KINDS)
_SDK_SKILL_FIELDS = frozenset(
    {
        "name",
        "description",
        "enabled",
        "source",
        "user_invocable",
        "path",
        "command_name",
    }
)


class SkillCatalogError(ValueError):
    """Raised when catalog metadata cannot be normalized safely."""


class SdkSkillSurfaceError(RuntimeError):
    """Raised when the pinned SDK's Skill-discovery contract has drifted."""


@dataclass(frozen=True)
class SkillMetadata:
    """One Skill's leading metadata block, read without its instructions."""

    name: str
    description: str
    user_invocable: bool
    path: Path


def _scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        try:
            parsed = ast.literal_eval(value)
        except (SyntaxError, ValueError) as exc:
            raise SkillCatalogError(f"invalid quoted Skill metadata: {value!r}") from exc
        if not isinstance(parsed, str):
            raise SkillCatalogError(f"Skill metadata must be text: {value!r}")
        return parsed
    return value


def read_skill_metadata(skill_md: Path) -> SkillMetadata:
    """Read only a Skill's leading metadata block, never its instructions."""
    try:
        with skill_md.open(encoding="utf-8") as stream:
            if stream.readline().rstrip("\r\n") != "---":
                raise SkillCatalogError(f"{skill_md} has no Skill metadata")
            frontmatter: list[str] = []
            for line in stream:
                stripped = line.rstrip("\r\n")
                if stripped == "---":
                    break
                frontmatter.append(stripped)
            else:
                raise SkillCatalogError(f"{skill_md} has unclosed Skill metadata")
    except OSError as exc:
        raise SkillCatalogError(f"cannot read Skill metadata at {skill_md}: {exc}") from exc

    values: dict[str, str] = {}
    index = 0
    while index < len(frontmatter):
        line = frontmatter[index]
        index += 1
        if not line or line.startswith((" ", "\t", "#")) or ":" not in line:
            continue
        key, raw = line.split(":", 1)
        key = key.strip()
        raw = raw.strip()
        if key not in {"name", "description", "user-invocable"}:
            continue
        if raw in {">", "|", ">-", "|-"}:
            parts: list[str] = []
            while index < len(frontmatter):
                continuation = frontmatter[index]
                if continuation and not continuation.startswith((" ", "\t")):
                    break
                index += 1
                parts.append(continuation.strip())
            raw = " ".join(part for part in parts if part)
        values[key] = _scalar(raw)

    name = values.get("name", "")
    if not is_canonical_skill_name(name):
        raise SkillCatalogError(f"{skill_md} has invalid canonical Skill name {name!r}")
    description = values.get("description", "").strip()
    invocable = values.get("user-invocable", "true").strip().lower()
    if invocable not in {"true", "false"}:
        raise SkillCatalogError(
            f"{skill_md} has invalid user-invocable value {invocable!r}"
        )
    return SkillMetadata(
        name=name,
        description=description,
        user_invocable=invocable == "true",
        path=skill_md,
    )


def _filesystem_skills(root: Path) -> dict[str, SkillMetadata]:
    if not root.is_dir():
        return {}
    result: dict[str, SkillMetadata] = {}
    for child in sorted(root.iterdir(), key=lambda path: path.name):
        skill_md = child / "SKILL.md"
        if not child.is_dir() or not skill_md.is_file():
            continue
        metadata = read_skill_metadata(skill_md)
        if metadata.name in result:
            raise SkillCatalogError(
                f"duplicate canonical Skill name {metadata.name!r} under {root}"
            )
        result[metadata.name] = metadata
    return result


def _source_value(source: Any) -> str:
    value = getattr(source, "value", source)
    if not isinstance(value, str) or value not in _SOURCE_KINDS:
        raise SkillCatalogError(f"unsupported Copilot Skill source: {value!r}")
    return value


def _copilot_winners(skills: Iterable[Any]) -> dict[str, SkillCatalogWinner]:
    winners: dict[str, SkillCatalogWinner] = {}
    for skill in skills:
        name = skill.name
        if not is_canonical_skill_name(name):
            raise SkillCatalogError(f"invalid Copilot Skill name: {name!r}")
        if name in winners:
            raise SkillCatalogError(f"duplicate Copilot Skill winner: {name!r}")
        source = _source_value(skill.source)
        raw_path = getattr(skill, "path", None)
        plugin_name = getattr(skill, "plugin_name", None)
        if source == "plugin" and not plugin_name:
            command_name = getattr(skill, "command_name", None)
            # Global metadata names the owner through its canonical plugin:skill command.
            if isinstance(command_name, str):
                owner, separator, command_skill = command_name.rpartition(":")
                if owner and separator and command_skill == name:
                    plugin_name = owner
        winners[name] = SkillCatalogWinner(
            name=name,
            source_kind=_SOURCE_KINDS[source],
            description=skill.description,
            copilot_enabled=skill.enabled,
            user_invocable=skill.user_invocable,
            plugin_name=plugin_name,
            path=Path(raw_path) if raw_path else None,
        )
    return winners


def validate_sdk_skill_surface(
    *,
    client_type: type[Any] | None = None,
    skill_type: type[Any] | None = None,
    source_type: type[Any] | None = None,
    skills_api_type: type[Any] | None = None,
    skill_list_type: type[Any] | None = None,
) -> None:
    """Fail deliberately if the exact pinned discovery seam changes."""
    if any(
        value is None
        for value in (
            client_type,
            skill_type,
            source_type,
            skills_api_type,
            skill_list_type,
        )
    ):
        from copilot import CopilotClient
        from copilot.generated.rpc import (
            ServerSkill,
            ServerSkillList,
            ServerSkillsApi,
            SkillSource,
        )

        client_type = client_type or CopilotClient
        skill_type = skill_type or ServerSkill
        source_type = source_type or SkillSource
        skills_api_type = skills_api_type or ServerSkillsApi
        skill_list_type = skill_list_type or ServerSkillList

    assert client_type is not None
    assert skill_type is not None
    assert source_type is not None
    assert skills_api_type is not None
    assert skill_list_type is not None

    create_parameters = inspect.signature(client_type.create_session).parameters
    for option in ("disabled_skills", "skill_directories"):
        if option not in create_parameters:
            raise SdkSkillSurfaceError(
                f"CopilotClient.create_session no longer exposes {option}"
            )
    if not hasattr(skills_api_type, "discover"):
        raise SdkSkillSurfaceError(
            "typed ServerSkillsApi.discover metadata RPC is unavailable"
        )
    source_values = frozenset(member.value for member in source_type)
    if source_values != _SDK_SKILL_SOURCES:
        raise SdkSkillSurfaceError(
            "Copilot SkillSource values drifted: "
            f"expected {sorted(_SDK_SKILL_SOURCES)}, got {sorted(source_values)}"
        )
    skill_fields = frozenset(field.name for field in fields(skill_type))
    missing_fields = _SDK_SKILL_FIELDS.difference(skill_fields)
    if missing_fields:
        raise SdkSkillSurfaceError(
            f"Copilot Skill response fields drifted: missing {sorted(missing_fields)}"
        )
    list_fields = frozenset(field.name for field in fields(skill_list_type))
    if not {"skills", "errors"} <= list_fields:
        raise SdkSkillSurfaceError(
            "Copilot ServerSkillList response no longer contains skills and errors"
        )


def build_skill_catalog(
    copilot_skills: Iterable[Any],
    *,
    repo_root: Path,
    installed_skills_dir: Path,
) -> SkillCatalog:
    """Resolve Copilot and installed-catalog metadata into stable winners.

    git-loopy resolves every Skill from the catalog installed in its own config
    scope (ADR-0025). A consumer project's ``.copilot/skills/`` is deliberately
    *not* a source here: the catalog a Run executes is the pinned one this
    repository stands behind, identical on every machine, rather than whatever
    the checkout happens to carry.

    ``repo_root`` is retained because a caller identifies a Run by it, and the
    winners it returns are reported against it.
    """
    del repo_root
    copilot = _copilot_winners(copilot_skills)
    installed = _filesystem_skills(installed_skills_dir)
    winners = dict(copilot)

    for name, metadata in installed.items():
        copilot_winner = copilot.get(name)
        winners[name] = SkillCatalogWinner(
            name=name,
            # The Conformance vocabulary's ``packaged`` kind, which every member
            # of the Runner family shares, now means "from the catalog git-loopy
            # installed" rather than "from inside the wheel". Renaming the token
            # would be a cross-language contract change for no behavioural gain.
            source_kind="packaged",
            description=metadata.description,
            copilot_enabled=(
                copilot_winner.copilot_enabled if copilot_winner is not None else None
            ),
            user_invocable=(
                copilot_winner.user_invocable
                if copilot_winner is not None
                else metadata.user_invocable
            ),
            path=metadata.path,
        )
    return SkillCatalog(winners=winners)


async def discover_skill_catalog(
    client: Any,
    *,
    repo_root: Path,
    installed_skills_dir: Path,
    discovery_directory: Path,
    validate_surface: bool = True,
) -> SkillCatalog:
    """Discover global Skill metadata without creating an extension-hosting session."""
    from copilot.generated.rpc import SkillsDiscoverRequest

    if validate_surface:
        validate_sdk_skill_surface()
    isolated_directory = discovery_directory.resolve()
    if isolated_directory == repo_root.resolve():
        raise SkillCatalogError(
            "Copilot catalog discovery requires an isolated working directory"
        )
    result = await client.rpc.skills.discover(SkillsDiscoverRequest(project_paths=[]))
    if result.errors:
        raise SkillCatalogError(
            "Copilot Skill discovery failed: " + "; ".join(result.errors)
        )
    return build_skill_catalog(
        result.skills,
        repo_root=repo_root,
        installed_skills_dir=installed_skills_dir,
    )
