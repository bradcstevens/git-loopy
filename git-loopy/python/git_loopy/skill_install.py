"""git-loopy's Skill catalog: installed into the config directory, not shipped.

git-loopy's authoring workflow is written in Skills, but the Skills are not
git-loopy's to redistribute — they are an external catalog with its own
repository, its own history, and its own licence (ADR-0023). So a distribution
of git-loopy carries **no** Skills at all. A machine gets them by installing the
catalog into git-loopy's own global config scope::

    <config-home>/git-loopy/skills/          the installed catalog, the Skill root
    <config-home>/git-loopy/skill-catalog/   the private checkout it was cut from
    <config-home>/git-loopy/skill-catalog.json   what is installed, and from where

``git-loopy init`` installs it, and every Run re-checks it before starting, so
a machine cannot drift from the revision this repository stands behind.

Three properties make that re-check something a Run can afford to do every time:

* **The pin decides, not the network.** The recorded revision is compared with
  the pinned one first; an unchanged pin never opens a connection.
* **An install is a replacement.** A bumped pin, or a catalog someone edited in
  place, is re-cut wholesale — so a Skill withdrawn upstream stops resolving,
  and the installed directory is never a place work can accumulate.
* **A failed refresh preserves an intact install.** The operator is told once.
  Preservation is not Run authorization: preflight still requires profiles
  matching the active pin.

Installation goes through :mod:`git_loopy.skill_source`, so the revision, the
layout, the licence, and the provenance are all proven before anything reaches
the directory a Run reads.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Literal, Mapping

from .agent_profiles import AgentProfileError, required_profile_skills, validate_profiles
from .catalog_snapshot import (
    SNAPSHOT_SOURCE_ID,
    CatalogSnapshot,
    CatalogSnapshotError,
    load_packaged_snapshot,
    parse_snapshot_identity,
)
from .skill_candidate import LICENSE_FILENAME
from .settings import global_dir
from .skill_source import (
    SkillSourceError,
    SkillSourcePin,
    acquire_skill_source,
    validate_skill_source,
)

#: The installed catalog: the Skill root a session is handed, holding Skills and
#: nothing else, so no arithmetic stands between the config scope and a lookup.
CATALOG_DIRNAME = "skills"

#: Agent profiles are not Skills and are never placed in the Skill root.
PROFILES_DIRNAME = "profiles"

#: The checkout the catalog is cut from. Machinery — a git working tree — kept
#: out of the Skill root so nothing in there can be mistaken for a Skill.
CHECKOUT_DIRNAME = "skill-catalog"

#: What is installed and where it came from, beside the Skill root rather than
#: inside it, for the same reason.
RECORD_FILENAME = "skill-catalog.json"
_PENDING_RECORD_FILENAME = f".{RECORD_FILENAME}.incoming"

LEGACY_EXTERNAL_REPOSITORY = "bradcstevens/git-loopy-skills"
_REPO_SLUG = re.compile(r"\A[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")

_RECORD_SCHEMA_VERSION = 2
_HEX_40 = re.compile(r"\A[0-9a-f]{40}\Z")
_HEX_64 = re.compile(r"\A[0-9a-f]{64}\Z")

#: Named in failures so an operator never has to reconstruct it from a module path.
SETUP_COMMAND = "git-loopy init"

#: Exact condition codes on ``CatalogInstallStatus`` for ``#1078``/``#1079``/``#1080``.
CONDITION_ABSENT = "absent"
CONDITION_MATCHING = "matching"
CONDITION_LEGACY_MIGRATABLE = "legacy_migratable"
CONDITION_STALE_SNAPSHOT = "stale_snapshot"
CONDITION_DRIFTED_MANAGED = "drifted_managed"
CONDITION_INTERRUPTED_REPLACEMENT = "interrupted_replacement"
CONDITION_SYMLINKED_PATH = "symlinked_path"
CONDITION_AMBIGUOUS_OWNERSHIP = "ambiguous_ownership"
CONDITION_UNSAFE_PATH = "unsafe_path"

CatalogCondition = Literal[
    "absent",
    "matching",
    "legacy_migratable",
    "stale_snapshot",
    "drifted_managed",
    "interrupted_replacement",
    "symlinked_path",
    "ambiguous_ownership",
    "unsafe_path",
]

#: What one refresh did, for callers that report it.
ACTION_INSTALLED = "installed"
ACTION_UPDATED = "updated"
ACTION_REPAIRED = "repaired"
ACTION_CURRENT = "current"
ACTION_KEPT = "kept"

AcquireFn = Callable[..., Path]


class SkillInstallError(RuntimeError):
    """No usable Skill catalog is installed, and this refresh could not install one."""


@dataclass(frozen=True)
class InstalledCatalog:
    """A catalog on disk, and the snapshot or pinned revision it was cut from."""

    root: Path
    repository: str
    revision: str
    skills: tuple[str, ...]
    sha256: str
    profile_root: Path | None = None
    profiles_sha256: str | None = None
    profiles_directory: str | None = None
    schema_version: int = _RECORD_SCHEMA_VERSION
    release_version: str | None = None
    snapshot_sha256: str | None = None
    license_sha256: str | None = None

    @property
    def identity(self) -> str:
        """Observed catalog identity (`<ver>+sha256:<hex>` or `<repo>@<sha>`)."""
        if self.repository == SNAPSHOT_SOURCE_ID:
            return self.revision
        return f"{self.repository}@{self.revision}"

    @property
    def short_revision(self) -> str:
        """The installed identity abbreviated for human-facing summaries only."""
        parsed = parse_snapshot_identity(self.revision)
        if parsed is not None:
            ver, digest = parsed
            return f"{ver} ({digest[:12]})"
        return self.revision[:12]


CatalogTarget = SkillSourcePin | CatalogSnapshot


@dataclass(frozen=True)
class CatalogInstallStatus:
    """Whether the installed catalog is the intact catalog named by a snapshot or pin."""

    state: Literal["absent", "drifted", "matching"]
    installed: InstalledCatalog | None
    pin: CatalogTarget
    skills_state: Literal["absent", "drifted", "matching"]
    profiles_state: Literal["absent", "drifted", "matching", "not pinned"]
    profile_root: Path
    condition: CatalogCondition = CONDITION_ABSENT
    unsafe_paths: tuple[Path, ...] = ()
    detail: str | None = None
    recovery_step: str | None = None
    recorded: InstalledCatalog | None = None
    pending: InstalledCatalog | None = None
    license_state: Literal["absent", "drifted", "matching", "not pinned"] = "not pinned"
    skills_detail: str | None = None
    profiles_detail: str | None = None

    @property
    def expected_identity(self) -> str:
        """Expected snapshot or pin identity."""
        return self.pin.revision

    @property
    def observed_identity(self) -> str:
        """Observed local identity without following symbolic links."""
        if self.is_interrupted:
            parts = [
                f"committed {self.recorded.identity}"
                if self.recorded is not None
                else "no committed record"
            ]
            if self.pending is not None:
                parts.append(f"pending {self.pending.identity}")
            return ", ".join(parts)
        if self.recorded is not None:
            return self.recorded.identity
        if self.is_unsafe:
            return "unproven"
        return "none"

    @property
    def is_unsafe(self) -> bool:
        """True when ownership cannot be proved or a managed path is linked/unsafe."""
        return self.condition in {
            CONDITION_SYMLINKED_PATH,
            CONDITION_AMBIGUOUS_OWNERSHIP,
            CONDITION_UNSAFE_PATH,
        }

    @property
    def is_interrupted(self) -> bool:
        """True when an uncommitted replacement left staging or superseded residue."""
        return self.condition == CONDITION_INTERRUPTED_REPLACEMENT

    @property
    def ownership_proven(self) -> bool:
        """True when existing managed contents carry a valid recognized install record."""
        return self.condition in {
            CONDITION_MATCHING,
            CONDITION_LEGACY_MIGRATABLE,
            CONDITION_STALE_SNAPSHOT,
            CONDITION_DRIFTED_MANAGED,
            CONDITION_INTERRUPTED_REPLACEMENT,
        }

    @property
    def can_replace_safely(self) -> bool:
        """True when refresh/repair may safely stage and replace the managed roots."""
        return self.condition in {
            CONDITION_ABSENT,
            CONDITION_MATCHING,
            CONDITION_LEGACY_MIGRATABLE,
            CONDITION_STALE_SNAPSHOT,
            CONDITION_DRIFTED_MANAGED,
            CONDITION_INTERRUPTED_REPLACEMENT,
        }


@dataclass(frozen=True)
class RefreshOutcome:
    """What one start-of-Run refresh found, did, and needs the operator told.

    ``catalog`` is never ``None`` on a successful return: a refresh that cannot
    leave a usable catalog behind raises instead, because the alternative is a
    Run that starts with no Skills and discovers it one Iteration later.
    """

    catalog: InstalledCatalog
    action: str
    warning: str | None = None

    @property
    def changed(self) -> bool:
        """True when this refresh rewrote the installed catalog."""
        return self.action in {ACTION_INSTALLED, ACTION_UPDATED, ACTION_REPAIRED}


def installed_catalog_dir(env: Mapping[str, str]) -> Path:
    """The Skill root: ``<config-home>/git-loopy/skills/``.

    Follows the same ``$XDG_CONFIG_HOME`` rule as the rest of the global scope
    (:func:`git_loopy.settings.global_dir`), so the catalog is a neighbour of
    the ``config.toml`` that governs it rather than a second convention.
    """
    return global_dir(env) / CATALOG_DIRNAME


def catalog_checkout_dir(env: Mapping[str, str]) -> Path:
    """The private checkout the installed catalog is cut from."""
    return global_dir(env) / CHECKOUT_DIRNAME


def installed_profiles_dir(env: Mapping[str, str]) -> Path:
    """The profile root, beside (never inside) the installed Skill root."""
    return global_dir(env) / PROFILES_DIRNAME


def read_expected_catalog_target(
    snapshot_root: Path | None = None,
    *,
    expected_release_version: str | None = None,
) -> CatalogTarget:
    """Resolve and strictly verify the packaged Catalog snapshot for this Runner.

    Always loads ``git_loopy/_catalog_snapshot/`` (or an explicit ``snapshot_root``)
    and verifies its Release version against ``git_loopy/VERSION`` plus its
    complete file/digest manifest. Never falls back to ``read_skill_source_pin()``
    or a working tree when the packaged snapshot is absent or invalid.
    """
    try:
        return load_packaged_snapshot(
            snapshot_root,
            expected_release_version=expected_release_version,
        )
    except CatalogSnapshotError as exc:
        raise SkillInstallError(
            f"packaged Catalog snapshot is invalid or corrupt ({exc}); "
            "build and install git-loopy from a verified Release build."
        ) from exc


def installed_required_skills(
    env: Mapping[str, str] | None = None,
    *,
    expected_target: CatalogTarget | None = None,
) -> tuple[str, ...]:
    """Read the in-Run union only from profiles matching the active snapshot or pin."""
    environment = os.environ if env is None else env
    expected = (
        read_expected_catalog_target()
        if expected_target is None
        else expected_target
    )
    status = inspect_installed_catalog(expected, environment)
    needs_strict_both_roots = isinstance(expected, CatalogSnapshot) or status.is_unsafe or status.is_interrupted
    if status.profiles_state != "matching" or (
        needs_strict_both_roots and status.state != "matching"
    ):
        if status.is_unsafe and status.detail:
            raise SkillInstallError(
                f"refused to read installed catalog or Agent profiles ({status.condition}): "
                f"{status.detail} {status.recovery_step or ''}".strip()
            )
        if status.is_interrupted:
            raise SkillInstallError(
                f"installed catalog and Agent profiles at {status.profile_root} are not matching "
                f"expected {status.pin.revision} ({status.condition}); "
                f"{status.recovery_step or 'repair with `git-loopy doctor --apply` before starting a Run.'}"
            )
        if status.profiles_state != "matching":
            raise SkillInstallError(
                f"Agent profiles at {status.profile_root} are not matching the pinned "
                f"revision {status.pin.revision} ({status.profiles_state}); "
                f"{status.recovery_step or 'repair with `git-loopy doctor --apply` before starting a Run.'}"
            )
        raise SkillInstallError(
            f"installed Skill catalog at {installed_catalog_dir(environment)} is not matching "
            f"expected {status.pin.revision} ({status.condition}: {status.detail}); "
            f"{status.recovery_step or 'repair with `git-loopy doctor --apply` before starting a Run.'}"
        )
    try:
        return required_profile_skills(
            status.profile_root, skills=installed_catalog_dir(environment),
        )
    except AgentProfileError as exc:
        raise SkillInstallError(
            f"Installed Agent profiles are invalid: {exc}; "
            "repair with `git-loopy doctor --apply`."
        ) from exc


def install_record_path(env: Mapping[str, str]) -> Path:
    """Where the install record lives — beside the Skill root, not inside it."""
    return global_dir(env) / RECORD_FILENAME


def _catalog_skills(root: Path) -> tuple[str, ...]:
    """The Skill names an installed catalog actually holds, sorted, without following links."""
    if root.is_symlink() or not root.is_dir():
        return ()
    names: list[str] = []
    try:
        children = sorted(root.iterdir(), key=lambda child: child.name)
    except OSError:
        return ()
    for child in children:
        if child.is_symlink() or not child.is_dir():
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.is_symlink() and skill_md.is_file():
            names.append(child.name)
    return tuple(names)


def catalog_digest(root: Path) -> str:
    """A digest over the installed catalog's layout and content without following symlinks.

    What makes "the installed catalog is a copy of the pin" checkable rather
    than asserted: a Run compares this against the recorded digest, so a Skill
    edited in place is repaired on the next start instead of quietly becoming
    guidance nobody pinned. A symlink contributes its *target* rather than what
    it points at, and linked directories are never descended into, so nothing
    outside the catalog can be read or absorbed into the digest. Any unreadable
    directory or file raises ``OSError`` rather than silently omitting entries.
    """
    def _onerror(err: OSError) -> None:
        raise err

    lines: list[str] = []
    if not root.is_symlink() and root.is_dir():
        for dirpath, dirnames, filenames in os.walk(
            root, followlinks=False, onerror=_onerror
        ):
            dirnames.sort()
            filenames.sort()
            current = Path(dirpath)
            kept_dirs: list[str] = []
            entries: list[tuple[str, bool]] = []
            for dname in dirnames:
                dpath = current / dname
                if dpath.is_symlink():
                    entries.append((dname, False))
                else:
                    kept_dirs.append(dname)
                    entries.append((dname, True))
            dirnames[:] = kept_dirs
            for fname in filenames:
                entries.append((fname, False))
            for name, is_dir_entry in entries:
                path = current / name
                relative = path.relative_to(root).as_posix()
                if path.is_symlink():
                    lines.append(f"l {relative} {path.readlink().as_posix()}")
                elif is_dir_entry:
                    lines.append(f"d {relative}")
                elif path.is_file():
                    lines.append(
                        f"f {relative} {hashlib.sha256(path.read_bytes()).hexdigest()}"
                    )
                else:
                    lines.append(f"o {relative}")
        lines.sort(key=lambda row: row.split(" ", 2)[1])
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _find_scope_chain_symlink(scope: Path) -> Path | None:
    """Return the first symlink along ``scope`` or its existing ancestors, if any."""
    chain: list[Path] = []
    current = scope
    while True:
        chain.append(current)
        if current.parent == current:
            break
        current = current.parent
    for ancestor in reversed(chain):
        if ancestor.is_symlink():
            return ancestor
    return None


def _scan_subtree_hazards(root: Path) -> tuple[list[Path], list[Path]]:
    """Walk ``root`` with ``followlinks=False`` to detect nested symlinks, non-regular entries, and unreadable dirs/files."""
    symlinks: list[Path] = []
    non_regular: list[Path] = []

    def _onerror(err: OSError) -> None:
        bad = Path(err.filename) if err.filename else root
        non_regular.append(bad)

    for dirpath, dirnames, filenames in os.walk(
        root, followlinks=False, onerror=_onerror
    ):
        dirnames.sort()
        filenames.sort()
        current = Path(dirpath)
        kept_dirs: list[str] = []
        for dname in dirnames:
            child = current / dname
            if child.is_symlink():
                symlinks.append(child)
            elif child.is_dir():
                if not os.access(child, os.R_OK | os.X_OK):
                    non_regular.append(child)
                else:
                    kept_dirs.append(dname)
            else:
                non_regular.append(child)
        dirnames[:] = kept_dirs
        for fname in filenames:
            child = current / fname
            if child.is_symlink():
                symlinks.append(child)
            elif not child.is_file():
                non_regular.append(child)
            elif not os.access(child, os.R_OK):
                non_regular.append(child)
    return symlinks, non_regular


@dataclass(frozen=True)
class _ManagedFilesystemScan:
    symlink_paths: tuple[Path, ...]
    unsafe_paths: tuple[Path, ...]
    staging_paths: tuple[Path, ...]
    has_pending_record: bool


def _scan_managed_filesystem(
    env: Mapping[str, str],
    *,
    license_filename: str = LICENSE_FILENAME,
) -> _ManagedFilesystemScan:
    """Inspect managed paths before reading records, computing digests, or displacing files."""
    scope = global_dir(env)
    skills_root = installed_catalog_dir(env)
    profiles_root = installed_profiles_dir(env)
    record_path = install_record_path(env)
    pending_path = scope / _PENDING_RECORD_FILENAME
    license_path = scope / license_filename

    staging_candidates = (
        pending_path,
        skills_root.with_name(f".{skills_root.name}.incoming"),
        skills_root.with_name(f".{skills_root.name}.superseded"),
        profiles_root.with_name(f".{profiles_root.name}.incoming"),
        profiles_root.with_name(f".{profiles_root.name}.superseded"),
        license_path.with_name(f".{license_path.name}.incoming"),
        license_path.with_name(f".{license_path.name}.superseded"),
    )

    symlinks: list[Path] = []
    unsafe: list[Path] = []
    staging_present: list[Path] = []

    ancestor_link = _find_scope_chain_symlink(scope)
    if ancestor_link is not None:
        symlinks.append(ancestor_link)
        return _ManagedFilesystemScan(
            symlink_paths=tuple(symlinks),
            unsafe_paths=(),
            staging_paths=(),
            has_pending_record=False,
        )

    if scope.exists():
        if not scope.is_dir() or not os.access(scope, os.R_OK | os.X_OK):
            unsafe.append(scope)
            return _ManagedFilesystemScan(
                symlink_paths=(),
                unsafe_paths=tuple(unsafe),
                staging_paths=(),
                has_pending_record=False,
            )

    # Check direct managed roots, record, license, and staging paths for symlinks / wrong file kinds / unreadable permissions.
    for dir_candidate in (skills_root, profiles_root):
        if dir_candidate.is_symlink():
            symlinks.append(dir_candidate)
        elif dir_candidate.exists():
            if not dir_candidate.is_dir() or not os.access(dir_candidate, os.R_OK | os.X_OK):
                unsafe.append(dir_candidate)
            else:
                nested_links, nested_non_reg = _scan_subtree_hazards(dir_candidate)
                symlinks.extend(nested_links)
                unsafe.extend(nested_non_reg)

    for file_candidate in (record_path, license_path):
        if file_candidate.is_symlink():
            symlinks.append(file_candidate)
        elif file_candidate.exists() and (
            not file_candidate.is_file() or not os.access(file_candidate, os.R_OK)
        ):
            unsafe.append(file_candidate)

    for stage_path in staging_candidates:
        if stage_path.is_symlink():
            symlinks.append(stage_path)
            staging_present.append(stage_path)
        elif stage_path.exists():
            staging_present.append(stage_path)
            if stage_path in (
                pending_path,
                license_path.with_name(f".{license_path.name}.incoming"),
                license_path.with_name(f".{license_path.name}.superseded"),
            ):
                if not stage_path.is_file() or not os.access(stage_path, os.R_OK):
                    unsafe.append(stage_path)
            elif stage_path.is_dir():
                if not os.access(stage_path, os.R_OK | os.X_OK):
                    unsafe.append(stage_path)
                else:
                    nested_links, nested_non_reg = _scan_subtree_hazards(stage_path)
                    symlinks.extend(nested_links)
                    unsafe.extend(nested_non_reg)
            else:
                unsafe.append(stage_path)

    return _ManagedFilesystemScan(
        symlink_paths=tuple(dict.fromkeys(symlinks)),
        unsafe_paths=tuple(dict.fromkeys(unsafe)),
        staging_paths=tuple(dict.fromkeys(staging_present)),
        has_pending_record=pending_path.exists() and not pending_path.is_symlink(),
    )


def _validate_record_payload(
    raw: object,
    *,
    strict_snapshot_migration: bool = False,
    allowed_profiles_directories: frozenset[str] = frozenset({PROFILES_DIRNAME}),
) -> tuple[
    str,
    str,
    str,
    int,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
] | None:
    """Validate an install record's schema, source identity, profile directory, and digest syntax."""
    if not isinstance(raw, dict):
        return None
    schema = raw.get("schema_version", 1)
    if type(schema) is not int or schema not in (1, _RECORD_SCHEMA_VERSION):
        return None
    revision = raw.get("revision")
    repository = raw.get("repository")
    digest = raw.get("sha256")
    if not all(isinstance(v, str) and v for v in (revision, repository, digest)):
        return None
    assert isinstance(revision, str)
    assert isinstance(repository, str)
    assert isinstance(digest, str)
    if not _HEX_64.fullmatch(digest):
        return None

    raw_skills = raw.get("skills")
    if raw_skills is not None and (
        not isinstance(raw_skills, list)
        or not all(isinstance(item, str) and item for item in raw_skills)
    ):
        return None

    profiles_digest = raw.get("profiles_sha256") if schema == 2 else None
    profiles_directory = raw.get("profiles_directory") if schema == 2 else None
    release_version = raw.get("release_version") if schema == 2 else None
    snapshot_sha256 = raw.get("snapshot_sha256") if schema == 2 else None
    license_sha256 = raw.get("license_sha256") if schema == 2 else None
    if profiles_digest is not None and (
        not isinstance(profiles_digest, str) or not _HEX_64.fullmatch(profiles_digest)
    ):
        return None
    if profiles_directory is not None and (
        not isinstance(profiles_directory, str)
        or not profiles_directory.strip()
        or "/" in profiles_directory
        or "\\" in profiles_directory
        or profiles_directory in {".", ".."}
        or profiles_directory not in allowed_profiles_directories
    ):
        return None
    if (profiles_digest is None) != (profiles_directory is None):
        return None
    if release_version is not None and not isinstance(release_version, str):
        return None
    if snapshot_sha256 is not None and not isinstance(snapshot_sha256, str):
        return None
    if license_sha256 is not None and (
        not isinstance(license_sha256, str) or not _HEX_64.fullmatch(license_sha256)
    ):
        return None

    if repository == SNAPSHOT_SOURCE_ID:
        if (
            schema != 2
            or profiles_digest is None
            or profiles_directory != PROFILES_DIRNAME
        ):
            return None
        parsed = parse_snapshot_identity(revision)
        if parsed is None:
            return None
        if release_version is not None and release_version != parsed[0]:
            return None
        if snapshot_sha256 is not None and snapshot_sha256 != parsed[1]:
            return None
    else:
        if strict_snapshot_migration and repository != LEGACY_EXTERNAL_REPOSITORY:
            return None
        if not _REPO_SLUG.fullmatch(repository) or not _HEX_40.fullmatch(revision):
            return None
        if (
            release_version is not None
            or snapshot_sha256 is not None
            or license_sha256 is not None
        ):
            return None

    return (
        repository,
        revision,
        digest,
        schema,
        profiles_digest,
        profiles_directory,
        release_version,
        snapshot_sha256,
        license_sha256,
    )


def _read_validated_record(
    record_path: Path,
    env: Mapping[str, str],
    *,
    strict_snapshot_migration: bool = False,
    allowed_profiles_directories: frozenset[str] = frozenset({PROFILES_DIRNAME}),
    require_populated_skills: bool = True,
) -> InstalledCatalog | None:
    if record_path.is_symlink() or not record_path.is_file():
        return None
    try:
        raw = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    validated = _validate_record_payload(
        raw,
        strict_snapshot_migration=strict_snapshot_migration,
        allowed_profiles_directories=allowed_profiles_directories,
    )
    if validated is None:
        return None
    (
        repository,
        revision,
        digest,
        schema,
        profiles_digest,
        profiles_directory,
        release_version,
        snapshot_sha256,
        license_sha256,
    ) = validated
    root = installed_catalog_dir(env)
    skills = _catalog_skills(root)
    if require_populated_skills and not skills:
        return None
    return InstalledCatalog(
        root=root,
        repository=repository,
        revision=revision,
        skills=skills,
        sha256=digest,
        profile_root=installed_profiles_dir(env) if profiles_digest is not None else None,
        profiles_sha256=profiles_digest,
        profiles_directory=profiles_directory,
        schema_version=schema,
        release_version=release_version,
        snapshot_sha256=snapshot_sha256,
        license_sha256=license_sha256,
    )


def read_install_record(env: Mapping[str, str]) -> InstalledCatalog | None:
    """What is installed on this machine, or ``None`` if nothing usable is.

    Refuses symlinks and unreadable/unsafe paths before reading files.
    """
    scan = _scan_managed_filesystem(env)
    if scan.symlink_paths or scan.unsafe_paths:
        return None
    # Allow explicit SkillSourcePin tests that used custom profile directory names in `read_install_record`,
    # while `inspect_installed_catalog` / `_evaluate_managed_ownership` enforce the target's exact directory.
    if install_record_path(env).is_file() and not install_record_path(env).is_symlink():
        try:
            raw = json.loads(install_record_path(env).read_text(encoding="utf-8"))
            custom_pdir = raw.get("profiles_directory") if isinstance(raw, dict) else None
        except (OSError, ValueError):
            custom_pdir = None
    else:
        custom_pdir = None
    allowed_pdirs = (
        frozenset({PROFILES_DIRNAME, custom_pdir})
        if isinstance(custom_pdir, str) and custom_pdir and raw.get("repository") != SNAPSHOT_SOURCE_ID  # type: ignore[union-attr]
        else frozenset({PROFILES_DIRNAME})
    )
    return _read_validated_record(
        install_record_path(env),
        env,
        strict_snapshot_migration=False,
        allowed_profiles_directories=allowed_pdirs,
        require_populated_skills=True,
    )


def _installed_snapshot_license_and_modes_match(
    snapshot: CatalogSnapshot, env: Mapping[str, str]
) -> tuple[bool, bool, bool]:
    """Verify installed ``LICENSE`` bytes/mode and POSIX executable modes for ``skills/`` and ``profiles/``.

    Returns ``(license_matches, skills_modes_match, profiles_modes_match)``.
    """
    scope = global_dir(env)
    license_path = scope / snapshot.license_filename
    skills_root = installed_catalog_dir(env)
    profile_root = installed_profiles_dir(env)

    try:
        if license_path.is_symlink() or not license_path.is_file():
            license_ok = False
        else:
            actual_lic_sha = hashlib.sha256(license_path.read_bytes()).hexdigest()
            license_ok = actual_lic_sha == snapshot.license_sha256
            if license_ok and os.name != "nt":
                lic_exec = bool(license_path.stat().st_mode & stat.S_IXUSR)
                if lic_exec:
                    license_ok = False
    except OSError:
        license_ok = False

    if os.name == "nt":
        return license_ok, True, True

    skills_modes_ok = True
    profiles_modes_ok = True
    skills_prefix = f"{snapshot.skills_directory}/"
    profiles_prefix = f"{snapshot.profiles_directory}/"
    for entry in snapshot.files:
        expected_exec = entry.mode == "0755"
        if entry.path.startswith(skills_prefix):
            rel = entry.path[len(skills_prefix) :]
            target = skills_root / rel
            try:
                actual_exec = bool(target.stat().st_mode & stat.S_IXUSR)
            except OSError:
                skills_modes_ok = False
                break
            if actual_exec != expected_exec:
                skills_modes_ok = False
                break
        elif entry.path.startswith(profiles_prefix):
            rel = entry.path[len(profiles_prefix) :]
            target = profile_root / rel
            try:
                actual_exec = bool(target.stat().st_mode & stat.S_IXUSR)
            except OSError:
                profiles_modes_ok = False
                break
            if actual_exec != expected_exec:
                profiles_modes_ok = False
                break
    return license_ok, skills_modes_ok, profiles_modes_ok


@dataclass(frozen=True)
class CatalogOwnershipAssessment:
    """Single source of truth for managed path safety, ownership, and interruption evidence."""

    condition: CatalogCondition | None
    committed_record: InstalledCatalog | None
    pending_record: InstalledCatalog | None
    installed: InstalledCatalog | None
    unsafe_paths: tuple[Path, ...] = ()
    detail: str | None = None
    recovery_step: str | None = None


_OwnershipAssessment = CatalogOwnershipAssessment


def inspect_managed_ownership(
    env: Mapping[str, str],
    *,
    strict_snapshot_migration: bool = True,
    license_filename: str = LICENSE_FILENAME,
) -> CatalogOwnershipAssessment:
    """Inspect managed path safety, ownership, and interruption state without reading the snapshot."""
    return _evaluate_managed_ownership(
        env,
        strict_snapshot_migration=strict_snapshot_migration,
        license_filename=license_filename,
        allowed_profiles_directories=frozenset({PROFILES_DIRNAME}),
    )


def _evaluate_managed_ownership(
    env: Mapping[str, str],
    *,
    strict_snapshot_migration: bool,
    license_filename: str = LICENSE_FILENAME,
    allowed_profiles_directories: frozenset[str] = frozenset({PROFILES_DIRNAME}),
) -> _OwnershipAssessment:
    """Evaluate filesystem hazards, staging recovery evidence, and record/notice ownership once."""
    scan = _scan_managed_filesystem(env, license_filename=license_filename)
    scope = global_dir(env)
    skills_root = installed_catalog_dir(env)
    profile_root = installed_profiles_dir(env)
    record_path = install_record_path(env)
    pending_path = scope / _PENDING_RECORD_FILENAME
    license_path = scope / license_filename

    if scan.symlink_paths:
        joined = ", ".join(str(p) for p in scan.symlink_paths)
        return _OwnershipAssessment(
            condition=CONDITION_SYMLINKED_PATH,
            committed_record=None,
            pending_record=None,
            installed=None,
            unsafe_paths=scan.symlink_paths,
            detail=(
                f"managed installation path contains symbolic link(s): {joined}; "
                "git-loopy will not follow links or displace linked developer work."
            ),
            recovery_step=(
                f"Unlink or move the linked path(s) ({joined}) out of {scope} "
                "(link interactive client directories under ~/.copilot instead), "
                "then run `git-loopy doctor --apply` or `git-loopy update`."
            ),
        )

    if scan.unsafe_paths:
        joined = ", ".join(str(p) for p in scan.unsafe_paths)
        return _OwnershipAssessment(
            condition=CONDITION_UNSAFE_PATH,
            committed_record=None,
            pending_record=None,
            installed=None,
            unsafe_paths=scan.unsafe_paths,
            detail=(
                f"managed installation path contains non-regular or unreadable entry ({joined})."
            ),
            recovery_step=(
                f"Inspect permissions/types and move or repair the unsafe path(s) ({joined}) in {scope}, "
                "then run `git-loopy doctor --apply` or `git-loopy update`."
            ),
        )

    committed_record = _read_validated_record(
        record_path,
        env,
        strict_snapshot_migration=strict_snapshot_migration,
        allowed_profiles_directories=allowed_profiles_directories,
        require_populated_skills=False,
    )
    pending_record = (
        _read_validated_record(
            pending_path,
            env,
            strict_snapshot_migration=strict_snapshot_migration,
            allowed_profiles_directories=allowed_profiles_directories,
            require_populated_skills=False,
        )
        if scan.has_pending_record
        else None
    )
    installed = (
        committed_record
        if committed_record is not None and bool(committed_record.skills)
        else None
    )

    has_skills_entries = _destination_has_entries(skills_root)
    has_profiles_entries = _destination_has_entries(profile_root)
    has_record_file = record_path.exists()
    has_license_file = license_path.exists()

    # Pre-existing `scope/LICENSE` is owned ONLY by a snapshot-era committed record OR
    # an in-progress snapshot interruption bearing `.skill-catalog.json.incoming` with
    # `repository == SNAPSHOT_SOURCE_ID` whose `LICENSE` bytes match the pending snapshot's
    # `license_sha256` (so an interrupted fresh snapshot install that failed after swapping
    # `LICENSE` but before renaming `skill-catalog.json` recovers cleanly, whereas an unowned
    # pre-existing `LICENSE` file in an empty or legacy scope refuses!).
    if has_license_file:
        try:
            current_license_sha = hashlib.sha256(license_path.read_bytes()).hexdigest()
        except OSError:
            current_license_sha = None
    else:
        current_license_sha = None

    snapshot_record_owns_license = (
        committed_record is not None and committed_record.repository == SNAPSHOT_SOURCE_ID
    ) or (
        pending_record is not None
        and pending_record.repository == SNAPSHOT_SOURCE_ID
        and pending_record.license_sha256 is not None
        and current_license_sha == pending_record.license_sha256
    )

    # Staging / interruption check:
    # `.incoming` or `.superseded` siblings are NEVER trusted from `committed_record` alone!
    # Every genuine replacement writes `.skill-catalog.json.incoming` BEFORE creating
    # `.superseded` and cleans up `.incoming` staging directories in `finally`.
    # Therefore any `.incoming` or `.superseded` sibling without a valid `pending_record`
    # is unproven foreign/orphan data and must refuse as `ambiguous_ownership`!
    if scan.staging_paths:
        ownership_ok = pending_record is not None
        if has_record_file and committed_record is None:
            ownership_ok = False
        if (
            committed_record is not None
            and committed_record.profiles_sha256 is None
            and (
                has_profiles_entries
                and pending_record is not None
                and not _root_matches(profile_root, pending_record.profiles_sha256)
                or profile_root.with_name(f".{profile_root.name}.superseded") in scan.staging_paths
            )
        ):
            ownership_ok = False
        # Protect any unowned `scope/LICENSE` during staging/interruption as well!
        if strict_snapshot_migration and has_license_file and not snapshot_record_owns_license:
            ownership_ok = False
        # Verify every staging directory/file actually matches the active replacement evidence:
        if ownership_ok and pending_record is not None:
            skills_inc = skills_root.with_name(f".{skills_root.name}.incoming")
            profiles_inc = profile_root.with_name(f".{profile_root.name}.incoming")
            license_inc = license_path.with_name(f".{license_path.name}.incoming")
            skills_sup = skills_root.with_name(f".{skills_root.name}.superseded")
            profiles_sup = profile_root.with_name(f".{profile_root.name}.superseded")
            license_sup = license_path.with_name(f".{license_path.name}.superseded")

            if skills_inc.exists() and not _root_matches(skills_inc, pending_record.sha256):
                ownership_ok = False
            if profiles_inc.exists() and (
                pending_record.profiles_sha256 is None
                or not _root_matches(profiles_inc, pending_record.profiles_sha256)
            ):
                ownership_ok = False
            if license_inc.exists():
                try:
                    inc_lic_sha = hashlib.sha256(license_inc.read_bytes()).hexdigest()
                except OSError:
                    inc_lic_sha = None
                if (
                    pending_record.license_sha256 is None
                    or inc_lic_sha != pending_record.license_sha256
                ):
                    ownership_ok = False
            if skills_sup.exists() and committed_record is None:
                ownership_ok = False
            if profiles_sup.exists() and (
                committed_record is None or committed_record.profiles_sha256 is None
            ):
                ownership_ok = False
            if license_sup.exists() and (
                committed_record is None
                or committed_record.repository != SNAPSHOT_SOURCE_ID
            ):
                ownership_ok = False

            # When committed_record is absent (interrupted initial install onto an empty scope),
            # any populated live `skills/` or `profiles/` root must have come from `pending_record`!
            if committed_record is None:
                if has_skills_entries and not _root_matches(skills_root, pending_record.sha256):
                    ownership_ok = False
                if has_profiles_entries and (
                    pending_record.profiles_sha256 is None
                    or not _root_matches(profile_root, pending_record.profiles_sha256)
                ):
                    ownership_ok = False

        if not ownership_ok:
            bad_paths = tuple(
                dict.fromkeys(
                    (
                        *scan.staging_paths,
                        *(
                            p
                            for p in (record_path, skills_root, profile_root, license_path)
                            if _destination_has_entries(p) or p.exists()
                        ),
                    )
                )
            )
            joined = ", ".join(str(p) for p in bad_paths)
            return _OwnershipAssessment(
                condition=CONDITION_AMBIGUOUS_OWNERSHIP,
                committed_record=committed_record,
                pending_record=pending_record,
                installed=None,
                unsafe_paths=bad_paths,
                detail=(
                    f"unproven or unrelated staging/install state at {joined}; "
                    "ownership cannot be proved."
                ),
                recovery_step=(
                    f"Inspect {scope}, preserve any hand-authored or unrelated staging files, "
                    f"and remove the unrecognized managed paths ({joined}) before running "
                    f"`{SETUP_COMMAND}` or `git-loopy doctor --apply`."
                ),
            )

        joined_staging = ", ".join(str(p) for p in scan.staging_paths)
        return _OwnershipAssessment(
            condition=CONDITION_INTERRUPTED_REPLACEMENT,
            committed_record=committed_record,
            pending_record=pending_record,
            installed=installed,
            unsafe_paths=scan.staging_paths,
            detail=(
                f"interrupted catalog replacement detected ({joined_staging}); "
                "managed Skills and profiles are uncommitted and must not be used until repaired."
            ),
            recovery_step=(
                "Run `git-loopy doctor --apply` or `git-loopy update` to complete a clean "
                "snapshot replacement."
            ),
        )

    # Unowned `scope/LICENSE` check (when snapshot target manages `scope/LICENSE`):
    if strict_snapshot_migration and has_license_file and not snapshot_record_owns_license:
        return _OwnershipAssessment(
            condition=CONDITION_AMBIGUOUS_OWNERSHIP,
            committed_record=committed_record,
            pending_record=None,
            installed=None,
            unsafe_paths=(license_path,),
            detail=(
                f"ambiguous notice ownership at {license_path}: pre-existing {license_filename} "
                "is not owned by a packaged snapshot installation record; refusing to overwrite it."
            ),
            recovery_step=(
                f"Inspect and move or remove the unowned {license_path} file from {scope}, "
                f"then run `{SETUP_COMMAND}` or `git-loopy update`."
            ),
        )

    # Empty destination (even if empty skills/ or profiles/ directory shells exist).
    if (
        committed_record is None
        and not has_skills_entries
        and not has_profiles_entries
        and not has_record_file
    ):
        return _OwnershipAssessment(
            condition=CONDITION_ABSENT,
            committed_record=None,
            pending_record=None,
            installed=None,
        )

    # Record missing or invalid while managed destinations are populated (or invalid record file exists).
    if committed_record is None:
        occupied: list[Path] = []
        if has_skills_entries:
            occupied.append(skills_root)
        if has_profiles_entries:
            occupied.append(profile_root)
        if has_record_file:
            occupied.append(record_path)
        if strict_snapshot_migration and has_license_file:
            occupied.append(license_path)
        joined = ", ".join(str(p) for p in occupied)
        reason = (
            f"invalid or unrecognized catalog install record at {record_path}"
            if has_record_file
            else f"missing catalog install record {record_path} alongside populated destination ({joined})"
        )
        return _OwnershipAssessment(
            condition=CONDITION_AMBIGUOUS_OWNERSHIP,
            committed_record=None,
            pending_record=None,
            installed=None,
            unsafe_paths=tuple(occupied),
            detail=f"ambiguous catalog ownership ({reason}); refusing to overwrite unproven files.",
            recovery_step=(
                f"Inspect {joined}, preserve any developer work outside {scope}, and remove "
                f"the unrecognized {skills_root.name}/, {profile_root.name}/, and {RECORD_FILENAME} "
                f"entries before running `{SETUP_COMMAND}`."
            ),
        )

    # Schema-1 or profile-free record paired with an unexpectedly populated profiles/ directory:
    if committed_record.profiles_sha256 is None and has_profiles_entries:
        return _OwnershipAssessment(
            condition=CONDITION_AMBIGUOUS_OWNERSHIP,
            committed_record=committed_record,
            pending_record=None,
            installed=None,
            unsafe_paths=(profile_root,),
            detail=(
                f"ambiguous Agent profiles ownership at {profile_root}: install record "
                f"{record_path} ({committed_record.short_revision}) records no managed profiles, "
                "but the profiles directory is populated."
            ),
            recovery_step=(
                f"Inspect and move or remove unproven files in {profile_root}, "
                "then run `git-loopy doctor --apply` or `git-loopy update`."
            ),
        )

    return _OwnershipAssessment(
        condition=None,
        committed_record=committed_record,
        pending_record=None,
        installed=installed,
    )


def inspect_installed_catalog(
    pin: CatalogTarget, env: Mapping[str, str]
) -> CatalogInstallStatus:
    """Compare the local install to the expected snapshot or pin without reaching upstream."""
    is_snapshot_target = isinstance(pin, CatalogSnapshot)
    license_filename = pin.license_filename if is_snapshot_target else LICENSE_FILENAME
    allowed_pdirs = (
        frozenset({PROFILES_DIRNAME})
        if is_snapshot_target
        else frozenset(
            {PROFILES_DIRNAME, *([pin.profiles_directory] if pin.profiles_directory else [])}
        )
    )
    assessment = _evaluate_managed_ownership(
        env,
        strict_snapshot_migration=is_snapshot_target,
        license_filename=license_filename,
        allowed_profiles_directories=allowed_pdirs,
    )
    profile_root = installed_profiles_dir(env)

    if assessment.condition in {
        CONDITION_SYMLINKED_PATH,
        CONDITION_UNSAFE_PATH,
        CONDITION_AMBIGUOUS_OWNERSHIP,
        CONDITION_INTERRUPTED_REPLACEMENT,
    }:
        if assessment.condition == CONDITION_INTERRUPTED_REPLACEMENT:
            obs_parts = [
                f"committed {assessment.committed_record.identity}"
                if assessment.committed_record is not None
                else "no committed record"
            ]
            if assessment.pending_record is not None:
                obs_parts.append(f"pending {assessment.pending_record.identity}")
            obs_summary = ", ".join(obs_parts)
        else:
            obs_summary = (
                assessment.committed_record.identity
                if assessment.committed_record is not None
                else "unproven"
            )
        enriched_detail = (
            f"{assessment.detail} (observed {obs_summary}; expected {pin.revision})"
            if assessment.detail
            else f"observed {obs_summary}; expected {pin.revision}"
        )
        return CatalogInstallStatus(
            state="drifted",
            installed=assessment.installed,
            pin=pin,
            skills_state="drifted",
            profiles_state="not pinned" if pin.profiles_directory is None else "drifted",
            profile_root=profile_root,
            condition=assessment.condition,
            unsafe_paths=assessment.unsafe_paths,
            detail=enriched_detail,
            recovery_step=assessment.recovery_step,
            recorded=assessment.committed_record,
            pending=assessment.pending_record,
            license_state="drifted" if is_snapshot_target else "not pinned",
            skills_detail=f"{assessment.condition}: {enriched_detail}",
            profiles_detail=f"{assessment.condition}: observed {obs_summary}, expected {pin.revision}",
        )

    if assessment.condition == CONDITION_ABSENT:
        if is_snapshot_target:
            absent_detail = f"no catalog is installed (observed none, expected {pin.revision})"
            absent_profiles_detail = f"observed none, expected {pin.revision}"
            absent_recovery = "refresh with `git-loopy doctor --apply` or `git-loopy update`."
        else:
            absent_detail = f"no catalog is installed for pinned revision {pin.revision}"
            absent_profiles_detail = f"pinned revision {pin.revision}"
            absent_recovery = "refresh with `git-loopy doctor --apply`."
        return CatalogInstallStatus(
            state="absent",
            installed=None,
            pin=pin,
            skills_state="absent",
            profiles_state="not pinned" if pin.profiles_directory is None else "absent",
            profile_root=profile_root,
            condition=CONDITION_ABSENT,
            detail=absent_detail,
            recovery_step=absent_recovery,
            recorded=None,
            pending=None,
            license_state="absent" if is_snapshot_target else "not pinned",
            skills_detail=absent_detail,
            profiles_detail=absent_profiles_detail,
        )

    committed_record = assessment.committed_record
    assert committed_record is not None
    installed = assessment.installed

    same_revision = (
        committed_record.revision == pin.revision
        and committed_record.repository == pin.repository
        and (
            not is_snapshot_target
            or (
                committed_record.sha256 == pin.skills_sha256
                and committed_record.profiles_sha256 == pin.profiles_sha256
            )
        )
    )
    if is_snapshot_target:
        license_ok, skills_modes_ok, profiles_modes_ok = (
            _installed_snapshot_license_and_modes_match(pin, env)
        )
        license_record_ok = committed_record.license_sha256 == pin.license_sha256
    else:
        license_ok, skills_modes_ok, profiles_modes_ok = True, True, True
        license_record_ok = True

    skills_digest_ok = (
        installed is not None
        and _root_matches(installed.root, committed_record.sha256)
    )
    skills_intact = skills_digest_ok and skills_modes_ok
    profiles_digest_ok = (
        committed_record.profiles_sha256 is None
        or _root_matches(profile_root, committed_record.profiles_sha256)
    )
    profiles_intact = profiles_digest_ok and profiles_modes_ok

    skills_state: Literal["absent", "drifted", "matching"] = (
        "matching" if same_revision and skills_intact else "drifted"
    )
    if pin.profiles_directory is None:
        profiles_state: Literal["absent", "drifted", "matching", "not pinned"] = "not pinned"
    else:
        profiles_state = (
            "matching"
            if same_revision
            and committed_record.profiles_directory == pin.profiles_directory
            and committed_record.profiles_sha256 is not None
            and _root_matches(profile_root, committed_record.profiles_sha256)
            and profiles_modes_ok
            else "drifted"
        )
    license_state: Literal["absent", "drifted", "matching", "not pinned"] = (
        "not pinned"
        if not is_snapshot_target
        else "matching"
        if same_revision and license_ok and license_record_ok
        else "drifted"
    )

    if (
        installed is not None
        and _matches_pin(installed, pin)
        and skills_intact
        and profiles_intact
        and license_ok
        and license_record_ok
    ):
        if is_snapshot_target:
            match_skills_detail = f"installed snapshot {installed.revision} matches expected {pin.revision}."
            match_profiles_detail = f"installed snapshot {installed.revision} matches expected {pin.revision}"
        else:
            match_skills_detail = f"installed revision {pin.revision} matches the pinned revision."
            match_profiles_detail = f"pinned revision {pin.revision}"
        return CatalogInstallStatus(
            state="matching",
            installed=installed,
            pin=pin,
            skills_state="matching",
            profiles_state=profiles_state,
            profile_root=profile_root,
            condition=CONDITION_MATCHING,
            detail=match_skills_detail,
            recorded=committed_record,
            license_state=license_state,
            skills_detail=match_skills_detail,
            profiles_detail=match_profiles_detail,
        )

    if committed_record.repository != pin.repository and is_snapshot_target:
        condition: CatalogCondition = CONDITION_LEGACY_MIGRATABLE
        obs_id = committed_record.identity
        obs_prof = f"none ({obs_id})" if committed_record.profiles_sha256 is None else obs_id
        detail = f"legacy managed installation {obs_id} does not match expected snapshot {pin.revision}"
        skills_detail = f"{condition}: {detail}"
        profiles_detail = f"{condition}: observed {obs_prof}, expected {pin.revision}"
        recovery_step = "refresh with `git-loopy doctor --apply` or `git-loopy update`."
    elif committed_record.revision != pin.revision or committed_record.repository != pin.repository:
        condition = CONDITION_STALE_SNAPSHOT
        if is_snapshot_target:
            obs_id = committed_record.identity
            detail = f"installed snapshot {obs_id} does not match expected {pin.revision}"
            skills_detail = f"{condition}: {detail}"
            profiles_detail = f"{condition}: observed {obs_id}, expected {pin.revision}"
            recovery_step = "refresh with `git-loopy doctor --apply` or `git-loopy update`."
        else:
            detail = f"installed revision {committed_record.revision} does not match pinned {pin.revision}"
            skills_detail = f"{condition}: {detail}"
            profiles_detail = f"pinned revision {pin.revision}"
            recovery_step = "refresh with `git-loopy doctor --apply`."
    else:
        condition = CONDITION_DRIFTED_MANAGED
        if is_snapshot_target:
            all_parts: list[str] = []
            skill_parts: list[str] = []
            if not skills_intact:
                label = "Skill file modes" if skills_digest_ok and not skills_modes_ok else "Skills"
                all_parts.append(label)
                skill_parts.append(label)
            if profiles_state != "matching":
                prof_label = (
                    "Agent profile modes"
                    if profiles_digest_ok and not profiles_modes_ok
                    else "Agent profiles"
                )
                all_parts.append(prof_label)
            else:
                prof_label = "Agent profiles"
            if license_state != "matching":
                notice_label = f"notice ({global_dir(env) / pin.license_filename})"
                all_parts.append(notice_label)
                skill_parts.append(notice_label)
            joined_all = ", ".join(all_parts) or "managed contents"
            detail = (
                f"installed {joined_all} drifted from recorded snapshot "
                f"{committed_record.revision} (expected {pin.revision})"
            )
            if skills_state == "matching" and license_state == "matching":
                skills_detail = f"installed snapshot {committed_record.revision} matches expected {pin.revision}."
            else:
                joined_skill = ", ".join(skill_parts) or "Skills"
                skills_detail = (
                    f"{condition}: installed {joined_skill} drifted from recorded snapshot "
                    f"{committed_record.revision} (expected {pin.revision})"
                )
            if profiles_state == "matching":
                profiles_detail = f"installed snapshot {committed_record.revision} matches expected {pin.revision}"
            else:
                profiles_detail = (
                    f"{condition}: installed {prof_label} drifted from recorded snapshot "
                    f"{committed_record.revision} (expected {pin.revision})"
                )
            recovery_step = "refresh with `git-loopy doctor --apply` or `git-loopy update`."
        else:
            detail = f"installed contents no longer match the record for pinned revision {pin.revision}"
            skills_detail = (
                f"installed revision {pin.revision} matches the pinned revision."
                if skills_state == "matching"
                else detail
            )
            profiles_detail = f"pinned revision {pin.revision}"
            recovery_step = "refresh with `git-loopy doctor --apply`."

    return CatalogInstallStatus(
        state="drifted",
        installed=installed,
        pin=pin,
        skills_state=skills_state,
        profiles_state=profiles_state,
        profile_root=profile_root,
        condition=condition,
        detail=detail,
        recovery_step=recovery_step,
        recorded=committed_record,
        license_state=license_state,
        skills_detail=skills_detail,
        profiles_detail=profiles_detail,
    )


def _destination_has_entries(path: Path) -> bool:
    if path.is_symlink():
        return True
    if not path.exists():
        return False
    if not path.is_dir():
        return True
    try:
        return any(path.iterdir())
    except OSError:
        return True


def _stage_install_record(env: Mapping[str, str], catalog: InstalledCatalog) -> Path:
    """The pending record marks an uncommitted replacement until renamed last."""
    payload: dict[str, object] = {
        "schema_version": _RECORD_SCHEMA_VERSION,
        "repository": catalog.repository,
        "revision": catalog.revision,
        "sha256": catalog.sha256,
        "skills": list(catalog.skills),
        "profiles_sha256": catalog.profiles_sha256,
        "profiles_directory": catalog.profiles_directory,
    }
    if catalog.release_version is not None:
        payload["release_version"] = catalog.release_version
    if catalog.snapshot_sha256 is not None:
        payload["snapshot_sha256"] = catalog.snapshot_sha256
    if catalog.license_sha256 is not None:
        payload["license_sha256"] = catalog.license_sha256
    path = global_dir(env) / _PENDING_RECORD_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        path.unlink()
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _still_matches_record(record: InstalledCatalog) -> bool:
    """True only when no staging residue exists and both roots match the record."""
    scope = record.root.parent
    pending = scope / _PENDING_RECORD_FILENAME
    staging_siblings = (
        pending,
        record.root.with_name(f".{record.root.name}.incoming"),
        record.root.with_name(f".{record.root.name}.superseded"),
        (scope / PROFILES_DIRNAME).with_name(f".{PROFILES_DIRNAME}.incoming"),
        (scope / PROFILES_DIRNAME).with_name(f".{PROFILES_DIRNAME}.superseded"),
        (scope / LICENSE_FILENAME).with_name(f".{LICENSE_FILENAME}.incoming"),
        (scope / LICENSE_FILENAME).with_name(f".{LICENSE_FILENAME}.superseded"),
    )
    if any(p.exists() or p.is_symlink() for p in staging_siblings):
        return False
    return _root_matches(record.root, record.sha256) and (
        record.profile_root is None
        or _root_matches(record.profile_root, record.profiles_sha256)
    )


def _matches_pin(record: InstalledCatalog, pin: CatalogTarget) -> bool:
    if isinstance(pin, CatalogSnapshot):
        return (
            record.repository == pin.repository
            and record.revision == pin.revision
            and record.sha256 == pin.skills_sha256
            and record.profiles_sha256 == pin.profiles_sha256
            and record.license_sha256 == pin.license_sha256
            and record.profiles_directory == pin.profiles_directory
            and record.profile_root is not None
        )
    return (
        record.repository == pin.repository
        and record.revision == pin.revision
        and record.profiles_directory == pin.profiles_directory
        and (record.profile_root is not None) == (pin.profiles_directory is not None)
    )


def _root_matches(root: Path, digest: str | None) -> bool:
    try:
        return (
            root.is_dir()
            and not root.is_symlink()
            and catalog_digest(root) == digest
        )
    except OSError:
        return False


def _install(
    pin: SkillSourcePin, env: Mapping[str, str], acquire: AcquireFn
) -> InstalledCatalog:
    """Cut the installed catalog from a proven checkout of the pinned revision.

    Wholesale: the Skill root is replaced rather than merged into, so a Skill
    withdrawn upstream stops resolving and a locally edited one is repaired.
    Every failure here is a :class:`SkillSourceError`, which the caller turns
    into either a warning or a fatal error depending on what is already
    installed.
    """
    checkout_dir = catalog_checkout_dir(env)
    acquire(pin, checkout_dir)
    checkout = validate_skill_source(pin, checkout_dir)
    if pin.profiles_directory is not None:
        breaches = validate_profiles(
            checkout.root,
            profiles_directory=pin.profiles_directory,
            skills_directory=pin.skills_directory,
        )
        if breaches:
            raise SkillSourceError(
                "invalid Agent profiles: " + "; ".join(str(breach) for breach in breaches)
            )
    source = checkout.root / pin.skills_directory

    root = installed_catalog_dir(env)
    profile_root = installed_profiles_dir(env)
    roots = [(root, source)]
    if pin.profiles_directory is not None:
        roots.append((profile_root, checkout.root / pin.profiles_directory))
    previous = read_install_record(env)
    previous_intact = previous is not None and _still_matches_record(previous)
    staged_roots: dict[Path, Path] = {}
    try:
        # Finish validation and copying for *both* roots before displacing either.
        # Copy links as links so nothing outside the pin is read, then refuse them.
        for destination, origin in roots:
            staged = destination.with_name(f".{destination.name}.incoming")
            _remove_root(staged)
            shutil.copytree(origin, staged, symlinks=True)
            _reject_symlinks(staged, pin)
            staged_roots[destination] = staged
        catalog = InstalledCatalog(
            root=root,
            repository=pin.repository,
            revision=checkout.revision,
            skills=_catalog_skills(staged_roots[root]),
            sha256=catalog_digest(staged_roots[root]),
            profile_root=profile_root if pin.profiles_directory is not None else None,
            profiles_sha256=(
                catalog_digest(staged_roots[profile_root])
                if pin.profiles_directory is not None else None
            ),
            profiles_directory=pin.profiles_directory,
        )
        pending = _stage_install_record(env, catalog)
        for index, (destination, staged) in enumerate(staged_roots.items()):
            try:
                _replace_root(destination, staged)
            except OSError:
                # A failed *first* rename that restored the old tree changed no
                # root. Preserve the existing intact fallback in that one case.
                # Once any replacement succeeded, keep the interruption marker.
                if (
                    index == 0
                    and previous_intact
                    and previous is not None
                    and _root_matches(root, previous.sha256)
                    and not root.with_name(f".{root.name}.superseded").exists()
                ):
                    pending.unlink(missing_ok=True)
                raise
        if pin.profiles_directory is None:
            _remove_root(profile_root)
        # A pending record survives every interruption, even when the two revisions
        # have identical Skill contents. Only this final atomic commit clears it.
        pending.replace(install_record_path(env))
        return catalog
    finally:
        for staged in staged_roots.values():
            if staged.exists() or staged.is_symlink():
                _remove_root(staged)


def _remove_root(path: Path) -> None:
    """Remove only this managed path, never a linked directory's target."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _replace_root(root: Path, staged: Path) -> None:
    superseded = root.with_name(f".{root.name}.superseded")
    _remove_root(superseded)
    displaced = root.exists() or root.is_symlink()
    if displaced:
        root.replace(superseded)
    try:
        staged.replace(root)
    except OSError:
        if displaced:
            superseded.replace(root)
        raise
    _remove_root(superseded)


def _preflight_destination_ownership(
    env: Mapping[str, str],
    *,
    license_filename: str = LICENSE_FILENAME,
    strict_snapshot_migration: bool = True,
) -> None:
    """Refuse symlinks, unsafe entries, or ambiguous ownership before reading snapshot/source."""
    assessment = _evaluate_managed_ownership(
        env,
        strict_snapshot_migration=strict_snapshot_migration,
        license_filename=license_filename,
        allowed_profiles_directories=frozenset({PROFILES_DIRNAME}),
    )
    if assessment.condition in {
        CONDITION_SYMLINKED_PATH,
        CONDITION_UNSAFE_PATH,
        CONDITION_AMBIGUOUS_OWNERSHIP,
    }:
        detail = assessment.detail or f"unsafe catalog state ({assessment.condition})"
        recovery = f" {assessment.recovery_step}" if assessment.recovery_step else ""
        raise SkillInstallError(
            f"refused to modify managed installation ({assessment.condition}): {detail}{recovery}"
        )


def _ensure_safe_managed_destination(
    env: Mapping[str, str],
    status: CatalogInstallStatus,
) -> None:
    """Refuse symlinks, unsafe entries, or unproven ownership before displacing anything."""
    if not status.can_replace_safely:
        detail = status.detail or f"unsafe catalog state ({status.condition})"
        recovery = f" {status.recovery_step}" if status.recovery_step else ""
        raise SkillInstallError(
            f"refused to modify managed installation ({status.condition}): {detail}{recovery}"
        )


def _install_from_snapshot(
    snapshot: CatalogSnapshot,
    env: Mapping[str, str],
    *,
    status: CatalogInstallStatus,
) -> InstalledCatalog:
    """Stage and atomically install verified ``skills/``, ``profiles/``, and ``LICENSE`` from ``snapshot``."""
    _ensure_safe_managed_destination(env, status)
    previous = status.installed
    previous_intact = (
        status.condition
        in {CONDITION_MATCHING, CONDITION_LEGACY_MIGRATABLE, CONDITION_STALE_SNAPSHOT}
        and previous is not None
        and _still_matches_record(previous)
    )

    root = installed_catalog_dir(env)
    profile_root = installed_profiles_dir(env)
    license_dest = global_dir(env) / snapshot.license_filename
    roots = [
        (root, snapshot.skills_dir),
        (profile_root, snapshot.profiles_dir),
    ]
    staged_roots: dict[Path, Path] = {}
    staged_license = license_dest.with_name(f".{license_dest.name}.incoming")
    try:
        for destination, origin in roots:
            staged = destination.with_name(f".{destination.name}.incoming")
            _remove_root(staged)
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(origin, staged, symlinks=True)
            _reject_symlinks(staged, snapshot)
            staged_roots[destination] = staged

        if os.name != "nt":
            skills_prefix = f"{snapshot.skills_directory}/"
            profiles_prefix = f"{snapshot.profiles_directory}/"
            for entry in snapshot.files:
                if entry.path.startswith(skills_prefix):
                    rel = entry.path[len(skills_prefix) :]
                    (staged_roots[root] / rel).chmod(
                        0o755 if entry.mode == "0755" else 0o644
                    )
                elif entry.path.startswith(profiles_prefix):
                    rel = entry.path[len(profiles_prefix) :]
                    (staged_roots[profile_root] / rel).chmod(
                        0o755 if entry.mode == "0755" else 0o644
                    )

        _remove_root(staged_license)
        staged_license.parent.mkdir(parents=True, exist_ok=True)
        staged_license.write_bytes(snapshot.license_path.read_bytes())
        if os.name != "nt":
            staged_license.chmod(0o644)

        # Validate staged roots and profiles together before displacing anything.
        breaches = validate_profiles(
            global_dir(env),
            profiles_directory=f".{profile_root.name}.incoming",
            skills_directory=f".{root.name}.incoming",
        )
        if breaches:
            raise SkillInstallError(
                "staged Agent profiles failed validation: "
                + "; ".join(str(breach) for breach in breaches)
            )

        skills_digest = catalog_digest(staged_roots[root])
        profiles_digest = catalog_digest(staged_roots[profile_root])
        license_digest = hashlib.sha256(staged_license.read_bytes()).hexdigest()
        if (
            skills_digest != snapshot.skills_sha256
            or profiles_digest != snapshot.profiles_sha256
            or license_digest != snapshot.license_sha256
        ):
            raise SkillInstallError(
                "staged Catalog snapshot digests did not match the verified snapshot manifest."
            )

        catalog = InstalledCatalog(
            root=root,
            repository=snapshot.repository,
            revision=snapshot.revision,
            skills=_catalog_skills(staged_roots[root]),
            sha256=skills_digest,
            profile_root=profile_root,
            profiles_sha256=profiles_digest,
            profiles_directory=snapshot.profiles_directory,
            release_version=snapshot.release_version,
            snapshot_sha256=snapshot.snapshot_sha256,
            license_sha256=license_digest,
        )
        pending = _stage_install_record(env, catalog)
        for index, (destination, staged) in enumerate(staged_roots.items()):
            try:
                _replace_root(destination, staged)
            except OSError:
                if (
                    index == 0
                    and previous_intact
                    and previous is not None
                    and _root_matches(root, previous.sha256)
                    and not root.with_name(f".{root.name}.superseded").exists()
                ):
                    pending.unlink(missing_ok=True)
                raise
        _replace_root(license_dest, staged_license)
        # Commit the record last: only this atomic rename clears the pending marker.
        pending.replace(install_record_path(env))
        return catalog
    finally:
        for staged in staged_roots.values():
            if staged.exists() or staged.is_symlink():
                _remove_root(staged)
        if staged_license.exists() or staged_license.is_symlink():
            _remove_root(staged_license)


def _reject_symlinks(staged: Path, pin: CatalogTarget) -> None:
    """Refuse a staged catalog that carries a symbolic link of any kind without following links."""
    links: list[str] = []
    for dirpath, dirnames, filenames in os.walk(staged, followlinks=False):
        dirnames.sort()
        filenames.sort()
        current = Path(dirpath)
        kept_dirs: list[str] = []
        for dname in dirnames:
            child = current / dname
            if child.is_symlink():
                links.append(child.relative_to(staged).as_posix())
            else:
                kept_dirs.append(dname)
        dirnames[:] = kept_dirs
        for fname in filenames:
            child = current / fname
            if child.is_symlink():
                links.append(child.relative_to(staged).as_posix())
    if not links:
        return
    shutil.rmtree(staged, ignore_errors=True)
    raise SkillSourceError(
        f"{pin.repository} at {pin.short_revision} carries symbolic links "
        f"({', '.join(links)}); a Skill catalog is documents, and a link can "
        f"resolve outside the pinned revision, so it is not installed"
    )


def refresh_installed_catalog(
    pin: CatalogTarget | None = None,
    *,
    env: Mapping[str, str] | None = None,
    acquire: AcquireFn | None = None,
    snapshot_root: Path | None = None,
) -> RefreshOutcome:
    """Bring this machine's Skill catalog up to the packaged snapshot (or explicit pin).

    When ``pin`` is omitted (production setup, refresh, update, doctor, Planner,
    and Run start), calls :func:`read_expected_catalog_target` to load and verify
    the Runner's embedded ``CatalogSnapshot`` with zero network or Git fetches.
    Inspects managed paths *before* reading or displacing anything, migrates
    recognized legacy external-pin installations on first refresh, repairs owned
    drift or interrupted replacements, and refuses ambiguous ownership or
    symbolic links with actionable recovery guidance.
    """
    environ = env if env is not None else os.environ
    if isinstance(pin, CatalogSnapshot):
        # Check destination safety & ownership before re-reading anything, then
        # re-verify the snapshot's files and digests on disk when replacement is
        # needed so a damaged snapshot never displaces a working installation.
        pre_status = inspect_installed_catalog(pin, environ)
        _ensure_safe_managed_destination(environ, pre_status)
        if (
            pre_status.condition == CONDITION_MATCHING
            and pre_status.installed is not None
        ):
            return RefreshOutcome(catalog=pre_status.installed, action=ACTION_CURRENT)
        try:
            resolved_target: CatalogTarget = load_packaged_snapshot(
                pin.root,
                expected_release_version=pin.release_version,
            )
        except CatalogSnapshotError as exc:
            raise SkillInstallError(
                f"packaged Catalog snapshot is invalid or corrupt ({exc}); "
                "build and install git-loopy from a verified Release build."
            ) from exc
    elif pin is not None:
        resolved_target = pin
    else:
        # Check destination safety & ownership BEFORE reading the packaged snapshot,
        # so symlinks, unsafe paths, and ambiguous ownership refuse immediately
        # without reading or touching any targets.
        _preflight_destination_ownership(environ, strict_snapshot_migration=True)
        resolved_target = read_expected_catalog_target(snapshot_root)

    status = inspect_installed_catalog(resolved_target, environ)

    if isinstance(resolved_target, CatalogSnapshot):
        _ensure_safe_managed_destination(environ, status)
        if status.condition == CONDITION_MATCHING and status.installed is not None:
            return RefreshOutcome(catalog=status.installed, action=ACTION_CURRENT)

        committed = _read_validated_record(
            install_record_path(environ),
            environ,
            strict_snapshot_migration=True,
            require_populated_skills=False,
        )
        if status.condition == CONDITION_ABSENT:
            action = ACTION_INSTALLED
        elif (
            committed is not None
            and committed.repository == resolved_target.repository
            and committed.revision == resolved_target.revision
        ):
            action = ACTION_REPAIRED
        elif committed is None and status.condition == CONDITION_INTERRUPTED_REPLACEMENT:
            action = ACTION_INSTALLED
        else:
            action = ACTION_UPDATED

        try:
            catalog = _install_from_snapshot(
                resolved_target, environ, status=status
            )
        except SkillInstallError:
            raise
        except (SkillSourceError, OSError) as exc:
            raise SkillInstallError(
                f"could not install verified Catalog snapshot {resolved_target.short_revision} "
                f"into {installed_catalog_dir(environ)}: {exc}"
            ) from exc
        return RefreshOutcome(catalog=catalog, action=action)

    resolved_pin = resolved_target
    acquire_fn = acquire or acquire_skill_source
    installed = read_install_record(environ)

    if status.condition == CONDITION_MATCHING and installed is not None:
        if installed.schema_version == 1:
            installed = replace(installed, schema_version=_RECORD_SCHEMA_VERSION)
            try:
                _stage_install_record(environ, installed).replace(install_record_path(environ))
            except OSError as exc:
                raise SkillInstallError(f"could not upgrade the catalog install record: {exc}") from exc
        return RefreshOutcome(catalog=installed, action=ACTION_CURRENT)

    pin_allowed_pdirs = frozenset(
        {
            PROFILES_DIRNAME,
            *([resolved_pin.profiles_directory] if resolved_pin.profiles_directory else []),
        }
    )
    raw_pin_record = _read_validated_record(
        install_record_path(environ),
        environ,
        strict_snapshot_migration=False,
        allowed_profiles_directories=pin_allowed_pdirs,
        require_populated_skills=False,
    )
    if installed is None and raw_pin_record is None:
        action = ACTION_INSTALLED
    elif (installed or raw_pin_record).revision == resolved_pin.revision:  # type: ignore[union-attr]
        action = ACTION_REPAIRED
    else:
        action = ACTION_UPDATED

    try:
        catalog = _install(resolved_pin, environ, acquire_fn)
    except (SkillSourceError, OSError) as exc:
        if installed is None:
            raise SkillInstallError(
                f"no Skill catalog is installed and {resolved_pin.repository} "
                f"({resolved_pin.url}) could not be reached to install one: {exc}. "
                f"git-loopy resolves its Skills from "
                f"{installed_catalog_dir(environ)}, so a Run cannot start without "
                f"it; restore network access and run `{SETUP_COMMAND}`"
            ) from exc
        if not _still_matches_record(installed):
            raise SkillInstallError(
                f"the Skill catalog in {installed_catalog_dir(environ)} no longer "
                f"matches the revision {installed.short_revision} it records, and "
                f"{resolved_pin.repository} ({resolved_pin.url}) could not be "
                f"reached to repair it: {exc}. git-loopy will not run on a catalog "
                f"it cannot account for; restore network access and run "
                f"`{SETUP_COMMAND}`"
            ) from exc
        return RefreshOutcome(
            catalog=installed,
            action=ACTION_KEPT,
            warning=(
                f"could not refresh the Skill catalog from "
                f"{resolved_pin.repository}: {exc}. Kept the intact installed "
                f"revision {installed.short_revision}, which is not the pinned "
                f"{resolved_pin.short_revision}; a Run still requires matching "
                "Agent profiles."
            ),
        )

    return RefreshOutcome(catalog=catalog, action=action)


def describe_refresh(outcome: RefreshOutcome) -> str:
    """One line an operator can act on, shared by setup and the Run.

    Both callers report the same event, so they say it the same way: what
    happened to the catalog, which revision is now on disk, and how many Skills
    it holds. Setup prints it always; a Run only when something changed.
    """
    catalog = outcome.catalog
    verbs = {
        ACTION_INSTALLED: "Installed",
        ACTION_UPDATED: "Updated",
        ACTION_REPAIRED: "Repaired",
        ACTION_CURRENT: "Skill catalog is current at",
        ACTION_KEPT: "Kept the installed Skill catalog at",
    }
    verb = verbs[outcome.action]
    if outcome.action in {ACTION_CURRENT, ACTION_KEPT}:
        head = f"{verb} {catalog.short_revision}"
    else:
        head = (
            f"{verb} the Skill catalog at {catalog.short_revision} "
            f"from {catalog.repository}"
        )
    return f"{head} ({len(catalog.skills)} Skills in {catalog.root})"
