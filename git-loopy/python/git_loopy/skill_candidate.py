"""Judge live snapshot inputs and compatibility contracts offline in one checkout (#1076).

Validates the reviewed root snapshot inputs (`skills/`, `profiles/`, `LICENSE`)
and compatibility contracts (`README.md` Skill references and the setup label
vocabulary template) without Git metadata, acquisition, an installed catalog,
Node, Ruby, or network access.

Three properties are load-bearing:

* **It reads a directory.** A combined checkout, extracted archive, or disposable
  candidate is judged as it stands on disk, uncommitted edits included. Nothing
  is fetched, committed, pushed, or published, and the check reaches no network.
* **It changes nothing.** A pass proves the snapshot and compatibility contracts
  on disk without modifying a pin, working files, Config, or the active
  installation.
* **Every broken input or missing authority fails by name.** An unsafe path or
  symlink, malformed layout or canonical name mismatch, altered dual-MIT notice,
  invalid or incomplete seven-profile set, unresolved front-door reference, or
  dropped triage-label mapping fails with an actionable breach rather than
  skipping or falling back to a cached copy.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from git_loopy.agent_profiles import (
    AgentProfileError,
    load_planning_profile,
    load_session_profile,
    validate_profiles,
)
from git_loopy.config import EXECUTION_TASK_TYPE_KEYS
from git_loopy.labels import TRIAGE_ROLES
from git_loopy.skill_catalog import SkillCatalogError, read_skill_metadata


#: The one documented command. Named here so guidance and failures cannot drift.
VERIFY_COMMAND = (
    "uv run --project git-loopy/python python -m git_loopy.skill_candidate"
)

SKILLS_DIRECTORY = "skills"
PROFILES_DIRECTORY = "profiles"
LICENSE_FILENAME = "LICENSE"

#: Required dual-MIT and provenance markers for the combined Skills project and
#: every redistributed Catalog snapshot (#1068, ADR-0109).
REQUIRED_NOTICE_MARKERS: tuple[str, ...] = (
    "MIT License",
    "Copyright (c) 2026 Brad Stevens",
    "https://github.com/mattpocock/skills",
    "Copyright (c) 2026 Matt Pocock",
    "The above copyright notice and this permission notice shall be included in all",
)

#: Skills that must never enter any in-Run Agent profile (#767).
OUTSIDE_RUN_SKILLS: tuple[str, ...] = ("release-assessment", "release", "next")

CONTRACT_SKILL_LAYOUT = "Skill layout"
CONTRACT_LICENSE_NOTICE = "License notice"
CONTRACT_SKILL_REFERENCE = "Skill reference"
CONTRACT_LABEL_VOCABULARY = "Label vocabulary"
CONTRACT_AGENT_PROFILE = "Agent profile"

_DOCUMENTED_SKILL = re.compile(r"\|\s*\[`/([a-z0-9-]+)`\]\([^)]+\)\s*\|")
_LABEL_TEMPLATE = Path("setup-git-loopy-skills") / "triage-labels.md"
_MAPPING_ROW = re.compile(
    r"^\|\s*`(?P<role>[^`]+)`\s*\|\s*`(?P<label>[^`]+)`\s*\|",
    re.MULTILINE,
)
_MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
_SKILL_LOCAL_PATH = re.compile(
    r"(?:<skill-dir>|<installed-[a-z0-9-]+>|<routing>|\$\{?[A-Z_]*SKILL_DIR\}?|\$\(dirname\s+\"?\$0\"?\))/"
    r"((?:scripts|references|agents)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+|[A-Za-z0-9_.-]+\.(?:py|sh|ps1|json|yaml|md|bicep))"
    r"|(?:bash|sh|python3?|pwsh)\s+(?:-[A-Za-z]+\s+)*(?:\./)?((?:scripts|references)/[A-Za-z0-9_./-]+\.(?:py|sh|ps1))"
    r"|`((?:scripts|references|agents)/[A-Za-z0-9_./-]+\.(?:py|sh|ps1|json|yaml|md|bicep)|template\.sh|discover-skills\.py|git-loopy-agent-stop\.py|profiles\.json)`"
)
_SHELL_SCRIPT_REF = re.compile(
    r"(?:\$\{?script_dir\}?|\$\(dirname\s+\"?\$0\"?\))/([A-Za-z0-9_./-]+\.(?:py|sh))"
)
_GENERATED_PROVENANCE = re.compile(
    r"^(?:<!--\s*|#\s*)Generated from `([^`]+)` by `scripts/sync-shared-skill-resources\.py`; do not edit directly\.(?:\s*-->)?$",
    re.MULTILINE,
)
_EXTERNAL_PYTHON_PACKAGES: frozenset[str] = frozenset(
    set(sys.stdlib_module_names)
    | {
        "__future__",
        "azure",
        "copilot",
        "git_loopy",
        "httpx",
        "openai",
        "playwright",
        "pydantic",
        "pytest",
        "requests",
        "rich",
        "textual",
        "yaml",
    }
)
_FORBIDDEN_SNAPSHOT_FILENAMES: frozenset[str] = frozenset({".DS_Store", ".git"})
_FORBIDDEN_SNAPSHOT_DIRNAMES: frozenset[str] = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".git",
        ".venv",
        "venv",
        "node_modules",
    }
)

#: Root-level `.gitignore` local-only Skill directories and maintainer scratch
#: that must never be walked, validated as public Skills, or staged into a
#: Catalog snapshot when building from a checkout — without calling `git` so
#: Git-free source archives and `sdist` builds behave identically.
LOCAL_ONLY_SKILL_SUBPATHS: frozenset[str] = frozenset(
    {
        "azure-mcaps-resource-deployment",
    }
)
EXCLUDED_MAINTAINER_SCRATCH_DIRNAMES: frozenset[str] = frozenset(
    {
        ".git-loopy",
        ".copilot",
        ".scratch",
        ".references",
        ".reference",
        ".worktrees",
        ".wiki",
        ".tools",
        ".test-tmp",
    }
)
EXCLUDED_MAINTAINER_SCRATCH_FILENAMES: frozenset[str] = frozenset(
    {
        "git-loopy.env",
        "WAYFINDER-MAP.md",
        "OPERATIONAL-SURFACES.md",
    }
)


def is_excluded_local_only_skill(rel_to_skills: str) -> bool:
    """True when ``rel_to_skills`` (POSIX path under ``skills/``) is a designated local-only Skill."""
    normalized = rel_to_skills.strip("/")
    return any(
        normalized == prefix or normalized.startswith(f"{prefix}/")
        for prefix in LOCAL_ONLY_SKILL_SUBPATHS
    )


class CandidateCheckoutError(ValueError):
    """The named path cannot be judged: an authoritative root or input is absent or unsafe."""


@dataclass(frozen=True)
class ContractBreach:
    """One snapshot or compatibility contract a candidate broke, named so an operator can act."""

    contract: str
    subject: str

    def __str__(self) -> str:
        if self.contract == CONTRACT_SKILL_REFERENCE:
            return f"Skill reference does not resolve: {self.subject}"
        if self.contract == CONTRACT_LABEL_VOCABULARY:
            return f"Label vocabulary stopped providing: {self.subject}"
        return f"{self.contract}: {self.subject}"


@dataclass(frozen=True)
class SnapshotInputs:
    """Verified Git-free root inputs (`skills/`, `profiles/`, `LICENSE`) for #1077's build."""

    root: Path
    skills_dir: Path
    profiles_dir: Path
    license_path: Path
    top_level_skills: tuple[str, ...]
    selectable_skills: tuple[str, ...]


@dataclass(frozen=True)
class CandidateVerdict:
    """The proofs against one checkout. Writes nothing and changes no runtime state."""

    checkout: Path
    breaches: tuple[ContractBreach, ...]

    @property
    def passed(self) -> bool:
        return not self.breaches


def _validate_relative_directory(value: str, *, label: str) -> Path:
    relative = Path(value)
    if (
        not value.strip()
        or "\\" in value
        or relative.is_absolute()
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise CandidateCheckoutError(
            f"{label} must be a safe relative path inside the checkout, not {value!r}."
        )
    return relative


def _ensure_regular_root(checkout: Path) -> Path:
    if checkout.is_symlink():
        raise CandidateCheckoutError(
            f"unsafe Skills checkout {checkout}: root path is a symlink; "
            "pass a regular directory."
        )
    if not checkout.exists():
        raise CandidateCheckoutError(
            f"no Skills checkout at {checkout}: that path does not exist. "
            "Name a directory that holds the combined checkout or candidate tree. "
            "The check reads that directory and reaches no network."
        )
    if not checkout.is_dir():
        raise CandidateCheckoutError(
            f"{checkout} is not a Skills checkout: it is not a directory."
        )
    return checkout.resolve()


def _walk_safe_subtree(
    base: Path,
    *,
    root_resolved: Path,
    contract: str,
    prefix: str,
    forbid_build_junk: bool = False,
) -> list[ContractBreach]:
    """Verify every descendant under ``base`` is regular/directory content inside ``root_resolved``."""
    breaches: list[ContractBreach] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames.sort()
        filenames.sort()
        current = Path(dirpath)
        kept_dirs: list[str] = []
        for dname in dirnames:
            child = current / dname
            rel_sub = child.relative_to(base).as_posix()
            rel = f"{prefix}/{rel_sub}"
            if prefix == SKILLS_DIRECTORY and is_excluded_local_only_skill(rel_sub):
                if forbid_build_junk:
                    breaches.append(
                        ContractBreach(
                            contract,
                            f"{rel} is a local-only Skill and must be excluded from snapshots",
                        )
                    )
                continue
            if dname in EXCLUDED_MAINTAINER_SCRATCH_DIRNAMES:
                if forbid_build_junk:
                    breaches.append(
                        ContractBreach(
                            contract,
                            f"{rel} is maintainer scratch and must be excluded from snapshots",
                        )
                    )
                continue
            if child.is_symlink():
                breaches.append(
                    ContractBreach(contract, f"{rel} is a symlink; snapshot inputs must be regular content")
                )
                continue
            resolved = child.resolve()
            if not resolved.is_relative_to(root_resolved):
                breaches.append(
                    ContractBreach(contract, f"{rel} resolves outside {root_resolved}")
                )
                continue
            if dname in _FORBIDDEN_SNAPSHOT_DIRNAMES or dname.endswith(".egg-info"):
                if forbid_build_junk:
                    breaches.append(
                        ContractBreach(contract, f"{rel} is build/VCS junk and must be excluded from snapshots")
                    )
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs
        for fname in filenames:
            child = current / fname
            rel_sub = child.relative_to(base).as_posix()
            rel = f"{prefix}/{rel_sub}"
            if fname in EXCLUDED_MAINTAINER_SCRATCH_FILENAMES or fname.endswith(".log"):
                if forbid_build_junk:
                    breaches.append(
                        ContractBreach(
                            contract,
                            f"{rel} is maintainer scratch and must be excluded from snapshots",
                        )
                    )
                continue
            if child.is_symlink():
                breaches.append(
                    ContractBreach(contract, f"{rel} is a symlink; snapshot inputs must be regular content")
                )
                continue
            resolved = child.resolve()
            if not resolved.is_relative_to(root_resolved):
                breaches.append(
                    ContractBreach(contract, f"{rel} resolves outside {root_resolved}")
                )
                continue
            if not child.is_file():
                breaches.append(
                    ContractBreach(contract, f"{rel} is not a regular file")
                )
                continue
            if forbid_build_junk and (
                fname in _FORBIDDEN_SNAPSHOT_FILENAMES
                or fname.endswith((".pyc", ".pyo", ".pyd", ".swp", ".swo", "~"))
                or fname == "SKILL.archived.md"
            ):
                breaches.append(
                    ContractBreach(contract, f"{rel} is build/maintainer junk and must be excluded from snapshots")
                )
    return breaches


def _check_skills_tree(
    root: Path,
    *,
    skills_directory: str = SKILLS_DIRECTORY,
    require_skill_notices: bool = True,
    expected_notice_bytes: bytes | None = None,
    forbid_build_junk: bool = False,
) -> tuple[Path, tuple[str, ...], tuple[str, ...], list[ContractBreach]]:
    rel_skills = _validate_relative_directory(skills_directory, label="skills_directory")
    cursor = root
    for part in rel_skills.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise CandidateCheckoutError(
                f"{root} is not a safe Skills checkout: {cursor} is a symlink."
            )
    if not cursor.exists() or not cursor.is_dir():
        raise CandidateCheckoutError(
            f"{root} is not a Skills checkout: it has no Skill directory "
            f"at {skills_directory!r}. The check reads that directory and reaches no network."
        )
    skills_dir = cursor
    if not skills_dir.resolve().is_relative_to(root):
        raise CandidateCheckoutError(
            f"{skills_dir} resolves outside {root}."
        )

    breaches = _walk_safe_subtree(
        skills_dir,
        root_resolved=root,
        contract=CONTRACT_SKILL_LAYOUT,
        prefix=rel_skills.as_posix(),
        forbid_build_junk=forbid_build_junk,
    )

    entries = [
        child
        for child in sorted(skills_dir.iterdir(), key=lambda p: p.name)
        if not child.name.startswith(".")
        and not is_excluded_local_only_skill(child.name)
        and child.name not in EXCLUDED_MAINTAINER_SCRATCH_DIRNAMES
        and child.name not in EXCLUDED_MAINTAINER_SCRATCH_FILENAMES
        and not child.name.endswith(".log")
    ]
    if not entries:
        raise CandidateCheckoutError(
            f"{root} is not a Skills checkout: {skills_dir} holds no Skill directories."
        )

    top_level: list[str] = []
    selectable: dict[str, Path] = {}
    has_any_skill_dir = False

    for child in entries:
        rel_child = f"{rel_skills.as_posix()}/{child.name}"
        if child.is_symlink():
            continue
        if not child.is_dir():
            breaches.append(
                ContractBreach(
                    CONTRACT_SKILL_LAYOUT,
                    f"{rel_child} is a loose file; every entry under {rel_skills.as_posix()}/ must be a Skill directory",
                )
            )
            continue
        has_any_skill_dir = True
        skill_md = child / "SKILL.md"
        if skill_md.is_symlink():
            continue
        if not skill_md.is_file():
            breaches.append(
                ContractBreach(CONTRACT_SKILL_LAYOUT, f"{rel_child} has no SKILL.md")
            )
            continue
        try:
            metadata = read_skill_metadata(skill_md)
        except (SkillCatalogError, UnicodeError) as exc:
            breaches.append(
                ContractBreach(CONTRACT_SKILL_LAYOUT, f"{rel_child}/SKILL.md: {exc}")
            )
            continue
        if metadata.name != child.name:
            breaches.append(
                ContractBreach(
                    CONTRACT_SKILL_LAYOUT,
                    f"{rel_child}/SKILL.md declares Skill name {metadata.name!r} "
                    f"but lives in directory {child.name!r}; canonical name must match its directory",
                )
            )
            continue
        top_level.append(metadata.name)

    if not has_any_skill_dir and not breaches:
        raise CandidateCheckoutError(
            f"{root} is not a Skills checkout: {skills_dir} holds no Skill directories."
        )

    # Also validate every nested SKILL.md prompt inside regular Skill directories
    # (for example skills/microsoft-foundry/models/deploy-model/*/SKILL.md) and forbid
    # maintenance-only `upstream-sync` inside the public `skills/` root.
    for dirpath, dirnames, filenames in os.walk(skills_dir, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not d.startswith(".")
            and d not in EXCLUDED_MAINTAINER_SCRATCH_DIRNAMES
            and not is_excluded_local_only_skill((current / d).relative_to(skills_dir).as_posix())
            and not (current / d).is_symlink()
        )
        if current != skills_dir and is_excluded_local_only_skill(
            current.relative_to(skills_dir).as_posix()
        ):
            continue
        if "SKILL.md" not in filenames:
            continue
        skill_md = current / "SKILL.md"
        if skill_md.is_symlink() or not skill_md.is_file():
            continue
        rel_skill_dir = f"{rel_skills.as_posix()}/{current.relative_to(skills_dir).as_posix()}"
        if current.name == "upstream-sync":
            breaches.append(
                ContractBreach(
                    CONTRACT_SKILL_LAYOUT,
                    f"{rel_skill_dir} exposes maintenance-only upstream-sync in public skills/",
                )
            )
            continue
        is_top_level = current.parent == skills_dir
        try:
            metadata = read_skill_metadata(skill_md)
        except (SkillCatalogError, UnicodeError) as exc:
            if not is_top_level:
                breaches.append(
                    ContractBreach(CONTRACT_SKILL_LAYOUT, f"{rel_skill_dir}/SKILL.md: {exc}")
                )
            continue
        if metadata.name != current.name:
            if not is_top_level:
                breaches.append(
                    ContractBreach(
                        CONTRACT_SKILL_LAYOUT,
                        f"{rel_skill_dir}/SKILL.md declares Skill name {metadata.name!r} "
                        f"but lives in directory {current.name!r}; canonical name must match its directory",
                    )
                )
            continue
        prior = selectable.get(metadata.name)
        if prior is not None and prior != current:
            breaches.append(
                ContractBreach(
                    CONTRACT_SKILL_LAYOUT,
                    f"duplicate canonical Skill name {metadata.name!r} at "
                    f"{rel_skills.as_posix()}/{prior.relative_to(skills_dir).as_posix()} and {rel_skill_dir}",
                )
            )
            continue
        selectable[metadata.name] = current

        if require_skill_notices:
            skill_license = current / LICENSE_FILENAME
            if skill_license.is_symlink():
                breaches.append(
                    ContractBreach(
                        CONTRACT_LICENSE_NOTICE,
                        f"{rel_skill_dir}/{LICENSE_FILENAME} is a symlink",
                    )
                )
            elif not skill_license.is_file():
                breaches.append(
                    ContractBreach(
                        CONTRACT_LICENSE_NOTICE,
                        f"{rel_skill_dir}/{LICENSE_FILENAME} is missing",
                    )
                )
            else:
                notice_breaches = _check_notice_file(
                    skill_license,
                    display_path=f"{rel_skill_dir}/{LICENSE_FILENAME}",
                    expected_bytes=expected_notice_bytes,
                )
                breaches.extend(notice_breaches)

    breaches.extend(
        _check_skill_resources(
            root,
            skills_dir,
            tuple(selectable.values()),
            prefix=rel_skills.as_posix(),
        )
    )

    return (
        skills_dir,
        tuple(sorted(top_level)),
        tuple(sorted(selectable)),
        breaches,
    )


def _owning_skill_root(path: Path, skill_roots: Sequence[Path]) -> Path | None:
    best: Path | None = None
    for candidate in skill_roots:
        if path == candidate or candidate in path.parents:
            if best is None or len(candidate.parts) > len(best.parts):
                best = candidate
    return best


def _check_skill_resources(
    root: Path,
    skills_dir: Path,
    selectable_roots: Sequence[Path],
    *,
    prefix: str,
) -> list[ContractBreach]:
    """Verify every Skill's internal Markdown links, helper paths, imports and generated sources."""
    breaches: list[ContractBreach] = []
    resolved_roots = [sr.resolve() for sr in selectable_roots]
    if not resolved_roots:
        return breaches

    for dirpath, dirnames, filenames in os.walk(skills_dir, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not d.startswith(".")
            and d not in _FORBIDDEN_SNAPSHOT_DIRNAMES
            and d not in EXCLUDED_MAINTAINER_SCRATCH_DIRNAMES
            and not is_excluded_local_only_skill((current / d).relative_to(skills_dir).as_posix())
            and not d.endswith(".egg-info")
            and not (current / d).is_symlink()
        )
        for fname in sorted(filenames):
            if (
                fname in _FORBIDDEN_SNAPSHOT_FILENAMES
                or fname in EXCLUDED_MAINTAINER_SCRATCH_FILENAMES
                or fname.endswith((".pyc", ".pyo", ".pyd", ".swp", ".swo", "~", ".log"))
            ):
                continue
            path = Path(dirpath) / fname
            if path.is_symlink() or not path.is_file():
                continue
            owner = _owning_skill_root(path.resolve(), resolved_roots)
            if owner is None:
                continue
            rel_display = f"{prefix}/{path.relative_to(skills_dir).as_posix()}"
            if path.suffix not in {".md", ".py", ".sh", ".ps1"}:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                breaches.append(
                    ContractBreach(CONTRACT_SKILL_LAYOUT, f"{rel_display}: cannot read UTF-8 resource: {exc}")
                )
                continue

            gen_match = _GENERATED_PROVENANCE.search(text[:300])
            is_generated = gen_match is not None
            if gen_match is not None:
                source_rel = gen_match.group(1)
                source_path = (root / source_rel)
                if source_path.is_symlink() or not source_path.is_file():
                    breaches.append(
                        ContractBreach(
                            CONTRACT_SKILL_LAYOUT,
                            f"{rel_display} names missing generated resource source {source_rel!r}",
                        )
                    )

            if path.suffix == ".md":
                in_fence = False
                fence_marker = ""
                for line in text.splitlines():
                    stripped = line.lstrip()
                    if stripped.startswith(("```", "~~~")):
                        marker = stripped[:3]
                        if not in_fence:
                            in_fence = True
                            fence_marker = marker
                        elif stripped.startswith(fence_marker):
                            in_fence = False
                        continue
                    if in_fence:
                        continue
                    unspanned = re.sub(r"`[^`]*`", "", line)
                    for match in _MARKDOWN_LINK.finditer(unspanned):
                        raw = match.group(1).strip()
                        if (
                            not raw
                            or raw.startswith(("#", "//"))
                            or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw)
                        ):
                            continue
                        target = raw.split("#", 1)[0].split("?", 1)[0].strip()
                        if not target:
                            continue
                        candidate = (path.parent / target).resolve()
                        if not candidate.is_relative_to(owner):
                            breaches.append(
                                ContractBreach(
                                    CONTRACT_SKILL_LAYOUT,
                                    f"{rel_display} links outside its Skill package: {target!r}",
                                )
                            )
                        elif candidate.is_symlink() or not candidate.is_file():
                            breaches.append(
                                ContractBreach(
                                    CONTRACT_SKILL_LAYOUT,
                                    f"{rel_display} references missing Skill resource {target!r}",
                                )
                            )

            for line in text.splitlines():
                if (
                    "Generated from `" in line
                    or "sync-model-inventory.py" in line
                    or "sync-shared-skill-resources.py" in line
                ):
                    continue
                for match in _SKILL_LOCAL_PATH.finditer(line):
                    rel_ref = match.group(1) or match.group(2) or match.group(3)
                    if (
                        is_generated
                        and rel_ref == "scripts/review-clean-record.py"
                        and owner.name == "implement-spec"
                    ):
                        continue
                    c_owner = (owner / rel_ref).resolve()
                    c_local = (path.parent / rel_ref).resolve()
                    owner_ok = (
                        c_owner.is_relative_to(owner)
                        and not c_owner.is_symlink()
                        and c_owner.is_file()
                    )
                    local_ok = (
                        c_local.is_relative_to(owner)
                        and not c_local.is_symlink()
                        and c_local.is_file()
                    )
                    if not (owner_ok or local_ok):
                        breaches.append(
                            ContractBreach(
                                CONTRACT_SKILL_LAYOUT,
                                f"{rel_display} references missing Skill helper or resource {rel_ref!r}",
                            )
                        )

            if path.suffix == ".py":
                try:
                    module_ast = ast.parse(text, filename=str(path))
                except SyntaxError as exc:
                    breaches.append(
                        ContractBreach(
                            CONTRACT_SKILL_LAYOUT,
                            f"{rel_display} has invalid Python syntax: {exc.msg}",
                        )
                    )
                else:
                    search_dirs = [path.parent]
                    if (path.parent / "scripts").is_dir():
                        search_dirs.append(path.parent / "scripts")
                    for node in ast.walk(module_ast):
                        imported: list[str] = []
                        if isinstance(node, ast.Import):
                            imported = [alias.name.split(".")[0] for alias in node.names]
                        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                            imported = [node.module.split(".")[0]]
                        for mod in imported:
                            if mod in _EXTERNAL_PYTHON_PACKAGES:
                                continue
                            if not any(
                                not (d / f"{mod}.py").is_symlink() and (d / f"{mod}.py").is_file()
                                for d in search_dirs
                            ):
                                breaches.append(
                                    ContractBreach(
                                        CONTRACT_SKILL_LAYOUT,
                                        f"{rel_display} imports missing local helper module {mod!r}",
                                    )
                                )

            if path.suffix == ".sh":
                for match in _SHELL_SCRIPT_REF.finditer(text):
                    rel_ref = match.group(1)
                    c_local = (path.parent / rel_ref).resolve()
                    c_owner = (owner / rel_ref).resolve()
                    local_ok = (
                        c_local.is_relative_to(owner)
                        and not c_local.is_symlink()
                        and c_local.is_file()
                    )
                    owner_ok = (
                        c_owner.is_relative_to(owner)
                        and not c_owner.is_symlink()
                        and c_owner.is_file()
                    )
                    if not (local_ok or owner_ok):
                        breaches.append(
                            ContractBreach(
                                CONTRACT_SKILL_LAYOUT,
                                f"{rel_display} invokes missing Skill script {rel_ref!r}",
                            )
                        )

    return breaches


def _check_notice_file(
    license_path: Path,
    *,
    display_path: str,
    expected_bytes: bytes | None = None,
) -> list[ContractBreach]:
    if license_path.is_symlink():
        return [ContractBreach(CONTRACT_LICENSE_NOTICE, f"{display_path} is a symlink")]
    if not license_path.exists():
        return [ContractBreach(CONTRACT_LICENSE_NOTICE, f"missing required {display_path}")]
    if not license_path.is_file():
        return [ContractBreach(CONTRACT_LICENSE_NOTICE, f"{display_path} is not a regular file")]
    try:
        raw = license_path.read_bytes()
    except OSError as exc:
        return [ContractBreach(CONTRACT_LICENSE_NOTICE, f"cannot read {display_path}: {exc}")]
    if not raw.strip():
        return [ContractBreach(CONTRACT_LICENSE_NOTICE, f"{display_path} is empty")]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return [ContractBreach(CONTRACT_LICENSE_NOTICE, f"{display_path} is not valid UTF-8: {exc}")]

    missing = [marker for marker in REQUIRED_NOTICE_MARKERS if marker not in text]
    if missing:
        return [
            ContractBreach(
                CONTRACT_LICENSE_NOTICE,
                f"{display_path} is missing required notice text: {', '.join(repr(m) for m in missing)}",
            )
        ]
    if expected_bytes is not None and raw.replace(b"\r\n", b"\n") != expected_bytes.replace(b"\r\n", b"\n"):
        return [
            ContractBreach(
                CONTRACT_LICENSE_NOTICE,
                f"{display_path} differs from root {LICENSE_FILENAME}",
            )
        ]
    return []


def _check_profiles_contract(
    root: Path,
    *,
    profiles_directory: str = PROFILES_DIRECTORY,
    skills_directory: str = SKILLS_DIRECTORY,
) -> list[ContractBreach]:
    profile_breaches = validate_profiles(
        root,
        profiles_directory=profiles_directory,
        skills_directory=skills_directory,
    )
    if profile_breaches:
        return [
            ContractBreach(CONTRACT_AGENT_PROFILE, str(breach))
            for breach in profile_breaches
        ]

    profiles_dir = root / profiles_directory
    skills_dir = root / skills_directory
    breaches: list[ContractBreach] = []

    try:
        load_planning_profile(profiles_dir, skills=skills_dir)
    except AgentProfileError as exc:
        breaches.append(ContractBreach(CONTRACT_AGENT_PROFILE, f"planning.md [planning]: {exc}"))

    for key in (*EXECUTION_TASK_TYPE_KEYS, "review"):
        try:
            profile = load_session_profile(profiles_dir, key, skills=skills_dir)
        except AgentProfileError as exc:
            breaches.append(ContractBreach(CONTRACT_AGENT_PROFILE, f"{key}.md [access]: {exc}"))
            continue
        exposed_outside = sorted(set(OUTSIDE_RUN_SKILLS) & profile.exposure(OUTSIDE_RUN_SKILLS))
        if exposed_outside:
            breaches.append(
                ContractBreach(
                    CONTRACT_AGENT_PROFILE,
                    f"{key}.md [outside-run]: in-Run profile must not expose {', '.join(exposed_outside)}",
                )
            )
    return breaches


def validate_snapshot_inputs(
    root: Path,
    *,
    skills_directory: str = SKILLS_DIRECTORY,
    profiles_directory: str = PROFILES_DIRECTORY,
    license_filename: str = LICENSE_FILENAME,
    require_skill_notices: bool = True,
    forbid_build_junk: bool = False,
) -> SnapshotInputs:
    """Validate Git-free snapshot build inputs (`skills/`, `profiles/`, `LICENSE`) at ``root``.

    Reusable by ``#1077``'s Python build and archive checks without Git metadata,
    installed state, Node, Ruby, or network access. Raises :class:`CandidateCheckoutError`
    naming every detected breach on failure.
    """
    resolved_root = _ensure_regular_root(root.expanduser())
    rel_license = _validate_relative_directory(license_filename, label="license_filename")
    license_path = resolved_root / rel_license
    if not license_path.is_symlink() and license_path.exists() and not license_path.resolve().is_relative_to(resolved_root):
        raise CandidateCheckoutError(f"{license_path} resolves outside {resolved_root}.")

    notice_breaches = _check_notice_file(
        license_path,
        display_path=rel_license.as_posix(),
    )
    expected_notice_bytes = (
        license_path.read_bytes()
        if not notice_breaches and license_path.is_file() and not license_path.is_symlink()
        else None
    )

    skills_dir, top_level_skills, selectable_skills, layout_breaches = _check_skills_tree(
        resolved_root,
        skills_directory=skills_directory,
        require_skill_notices=require_skill_notices,
        expected_notice_bytes=expected_notice_bytes,
        forbid_build_junk=forbid_build_junk,
    )
    if not top_level_skills and not layout_breaches:
        raise CandidateCheckoutError(
            f"{resolved_root} is not a Skills checkout: {skills_dir} holds no valid top-level Skills."
        )

    rel_profiles = _validate_relative_directory(profiles_directory, label="profiles_directory")
    profiles_dir = resolved_root / rel_profiles
    profile_junk_breaches = (
        _walk_safe_subtree(
            profiles_dir,
            root_resolved=resolved_root,
            contract=CONTRACT_AGENT_PROFILE,
            prefix=rel_profiles.as_posix(),
            forbid_build_junk=True,
        )
        if forbid_build_junk and profiles_dir.is_dir() and not profiles_dir.is_symlink()
        else []
    )
    profile_breaches = _check_profiles_contract(
        resolved_root,
        profiles_directory=rel_profiles.as_posix(),
        skills_directory=_validate_relative_directory(skills_directory, label="skills_directory").as_posix(),
    )

    all_breaches = (*notice_breaches, *layout_breaches, *profile_junk_breaches, *profile_breaches)
    if all_breaches:
        joined = "; ".join(str(b) for b in all_breaches)
        raise CandidateCheckoutError(
            f"{resolved_root} has invalid snapshot inputs: {joined}"
        )

    return SnapshotInputs(
        root=resolved_root,
        skills_dir=skills_dir,
        profiles_dir=profiles_dir,
        license_path=license_path,
        top_level_skills=top_level_skills,
        selectable_skills=selectable_skills,
    )


def _skill_present(skills: Path, name: str) -> bool:
    """True when the Skill's own ``SKILL.md`` is regular content in the checkout."""
    skill = skills / name
    metadata = skill / "SKILL.md"
    if skill.is_symlink() or metadata.is_symlink():
        return False
    if not metadata.is_file():
        return False
    try:
        return read_skill_metadata(metadata).name == name
    except (SkillCatalogError, UnicodeError):
        return False


def _documented_skill_references(repo_root: Path) -> tuple[str, ...]:
    """Skill names the front door routes to, in table order, without duplicates."""
    resolved_repo = _ensure_regular_root(repo_root)
    readme = resolved_repo / "README.md"
    if readme.is_symlink():
        raise CandidateCheckoutError(
            f"unsafe front-door README at {readme}: path is a symlink."
        )
    try:
        text = readme.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise CandidateCheckoutError(
            f"{readme} cannot be read ({exc}), so Skill references cannot be "
            "judged. Run the check from a git-loopy checkout."
        ) from exc
    names: list[str] = []
    seen: set[str] = set()
    for name in _DOCUMENTED_SKILL.findall(text):
        if name not in seen:
            seen.add(name)
            names.append(name)
    if not names:
        raise CandidateCheckoutError(
            f"{readme} documents no Skill references, so a candidate cannot be "
            "judged against the front door. The check reads a git-loopy "
            "checkout and reaches no network."
        )
    return tuple(names)


def _unresolved_references(skills: Path, repo_root: Path) -> tuple[ContractBreach, ...]:
    return tuple(
        ContractBreach(contract=CONTRACT_SKILL_REFERENCE, subject=name)
        for name in _documented_skill_references(repo_root)
        if not _skill_present(skills, name)
    )


def _dropped_labels(skills: Path) -> tuple[ContractBreach, ...]:
    """Provisioned triage labels the candidate template no longer maps."""
    template = skills / _LABEL_TEMPLATE
    mapping: dict[str, str] = {}
    if not template.is_symlink() and template.is_file():
        try:
            text = template.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            text = ""
        known = {spec.role for spec in TRIAGE_ROLES}
        mapping = {
            match["role"]: match["label"].strip()
            for match in _MAPPING_ROW.finditer(text)
            if match["role"] in known and match["label"].strip()
        }
    return tuple(
        ContractBreach(contract=CONTRACT_LABEL_VOCABULARY, subject=spec.name)
        for spec in TRIAGE_ROLES
        if mapping.get(spec.role) != spec.name
    )


def verify_candidate(
    checkout: Path | None = None,
    *,
    repo_root: Path | None = None,
    require_notices: bool = True,
) -> CandidateVerdict:
    """Judge ``checkout`` (defaulting to the combined checkout) offline. Writes nothing."""
    resolved_repo_source = (
        repo_root.expanduser() if repo_root is not None else discover_repo_root()
    )
    if resolved_repo_source is None:
        if checkout is None:
            raise CandidateCheckoutError(
                "cannot find the git-loopy checkout whose contracts to judge against "
                "(a directory holding docs/adr and GLOSSARY.md). Run from that checkout, "
                "or pass checkout / --repo-root. The check reaches no network."
            )
        resolved_repo_source = checkout.expanduser()

    target_checkout = (
        checkout.expanduser() if checkout is not None else resolved_repo_source
    )
    resolved_checkout = _ensure_regular_root(target_checkout)
    resolved_repo = _ensure_regular_root(resolved_repo_source)

    # Validate front-door references up front so a missing/empty authoritative README
    # fails closed instead of silently skipping.
    documented_refs = _documented_skill_references(resolved_repo)

    notice_breaches: list[ContractBreach] = []
    expected_notice_bytes: bytes | None = None
    if require_notices:
        license_path = resolved_checkout / LICENSE_FILENAME
        notice_breaches = _check_notice_file(
            license_path,
            display_path=LICENSE_FILENAME,
        )
        if not notice_breaches and license_path.is_file() and not license_path.is_symlink():
            expected_notice_bytes = license_path.read_bytes()

    skills, _top_level, _selectable, layout_breaches = _check_skills_tree(
        resolved_checkout,
        skills_directory=SKILLS_DIRECTORY,
        require_skill_notices=require_notices,
        expected_notice_bytes=expected_notice_bytes,
    )
    reference_breaches = tuple(
        ContractBreach(contract=CONTRACT_SKILL_REFERENCE, subject=name)
        for name in documented_refs
        if not _skill_present(skills, name)
    )
    label_breaches = _dropped_labels(skills)
    profile_breaches = _check_profiles_contract(
        resolved_checkout,
        profiles_directory=PROFILES_DIRECTORY,
        skills_directory=SKILLS_DIRECTORY,
    )

    breaches = (
        *layout_breaches,
        *notice_breaches,
        *reference_breaches,
        *label_breaches,
        *profile_breaches,
    )
    return CandidateVerdict(checkout=target_checkout, breaches=breaches)


def discover_repo_root(start: Path | None = None) -> Path | None:
    """The combined git-loopy checkout whose contracts a candidate is judged against."""
    origin = (start or Path.cwd()).resolve()
    for parent in (origin, *origin.parents):
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m git_loopy.skill_candidate",
        description=(
            "Judge live Skills, Agent profiles, notices and compatibility contracts "
            "offline without changing a pin, Config, working files or installation."
        ),
    )
    parser.add_argument(
        "checkout",
        nargs="?",
        type=Path,
        default=None,
        help=(
            "candidate checkout to judge as it stands on disk, including uncommitted "
            "edits (defaults to the discovered git-loopy checkout)"
        ),
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="the git-loopy checkout whose front-door contracts the candidate is judged against",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Print a verdict for the combined checkout or a caller-named candidate. Writes nothing."""
    args = _build_parser().parse_args(argv)
    repo_root = (
        args.repo_root.expanduser() if args.repo_root is not None else discover_repo_root()
    )
    if repo_root is None:
        print(
            "candidate check failed: cannot find the git-loopy checkout whose "
            "contracts to judge against (a directory holding docs/adr and "
            "GLOSSARY.md). Run from that checkout, or pass --repo-root. "
            "The check reaches no network.",
            file=sys.stderr,
        )
        return 1
    target_checkout = args.checkout.expanduser() if args.checkout is not None else repo_root
    try:
        verdict = verify_candidate(target_checkout, repo_root=repo_root)
    except CandidateCheckoutError as exc:
        print(f"candidate check failed: {exc}", file=sys.stderr)
        return 1
    if verdict.passed:
        proofs = (
            "Skill layout, License notices, Agent profiles "
            "(Required and Permitted Skills), Skill references, Label vocabulary"
        )
        print(
            f"{verdict.checkout} satisfies the offline Skills and profile proofs "
            f"({proofs}). "
            "This is not a promise about the pin."
        )
        return 0
    print(f"{verdict.checkout} breaks the Skills or profile contract:", file=sys.stderr)
    for breach in verdict.breaches:
        print(f"- {breach}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

