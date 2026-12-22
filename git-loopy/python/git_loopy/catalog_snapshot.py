"""Catalog snapshot packaging, deterministic identity, and artifact verification (#1077).

Captures and verifies one Git-free **Catalog snapshot** of public Skills, seven
Agent profiles, and dual-MIT notices for the Python Runner distribution.

Load-bearing properties:

* **No Git metadata required.** Snapshot validation and digest calculation read
  only regular files and POSIX executable bits from ``skills/``, ``profiles/``,
  ``LICENSE``, and ``VERSION`` — never commit SHAs, Git refs, or network URLs.
  Building from a checkout and building from its extracted Git-free source
  archive produce the exact same ``(release_version, snapshot_sha256)``.
* **No working-tree fallback.** Installed runtime verification reads only the
  built package's embedded snapshot (`git_loopy/_catalog_snapshot/`), even in
  editable development. Editing ``skills/`` or ``profiles/`` in a checkout never
  changes an already built Runner's snapshot identity or contents until rebuild.
* **Fail closed.** Missing, invalid, unlicensed, incomplete, symlinked, or
  corrupted snapshot contents raise :class:`CatalogSnapshotError` rather than
  falling back to an external pin or an unverified directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .release_version import (
    ReleaseVersionError,
    parse_release_version,
    read_release_version,
    read_runtime_release_version,
)
from .skill_candidate import (
    EXCLUDED_MAINTAINER_SCRATCH_DIRNAMES,
    EXCLUDED_MAINTAINER_SCRATCH_FILENAMES,
    LICENSE_FILENAME,
    PROFILES_DIRECTORY,
    SKILLS_DIRECTORY,
    CandidateCheckoutError,
    SnapshotInputs,
    is_excluded_local_only_skill,
    validate_snapshot_inputs,
)


SNAPSHOT_SCHEMA_VERSION = 1
SNAPSHOT_SCHEMA_ID = "git-loopy.catalog-snapshot/1"
SNAPSHOT_SOURCE_ID = "packaged-snapshot"
SNAPSHOT_DIRNAME = "_catalog_snapshot"
SNAPSHOT_MANIFEST_FILENAME = "snapshot.json"

_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")

#: Junk files and directories excluded when staging a clean snapshot from a
#: working tree so local `.pyc` caches or `.DS_Store` files never enter wheels,
#: sdists, or snapshot digests.
EXCLUDED_SNAPSHOT_DIRNAMES: frozenset[str] = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".git",
        ".venv",
        "venv",
        "node_modules",
        *EXCLUDED_MAINTAINER_SCRATCH_DIRNAMES,
    }
)
EXCLUDED_SNAPSHOT_FILENAMES: frozenset[str] = frozenset(
    {
        ".DS_Store",
        ".git",
        ".gitignore",
        *EXCLUDED_MAINTAINER_SCRATCH_FILENAMES,
    }
)
EXCLUDED_SNAPSHOT_SUFFIXES: tuple[str, ...] = (
    ".pyc",
    ".pyo",
    ".pyd",
    ".swp",
    ".swo",
    "~",
    ".log",
)
_TEXT_SCRIPT_SUFFIXES: frozenset[str] = frozenset({".py", ".sh", ".ps1"})


class CatalogSnapshotError(ValueError):
    """The packaged or staged Catalog snapshot is missing, invalid, or corrupt."""


@dataclass(frozen=True)
class SnapshotFileEntry:
    """One verified regular file in a Catalog snapshot."""

    path: str
    sha256: str
    mode: str


@dataclass(frozen=True)
class CatalogSnapshot:
    """Verified Catalog snapshot identity and filesystem roots."""

    root: Path
    release_version: str
    snapshot_sha256: str
    skills_sha256: str
    profiles_sha256: str
    license_sha256: str
    skills_directory: str
    profiles_directory: str
    license_filename: str
    top_level_skills: tuple[str, ...]
    selectable_skills: tuple[str, ...]
    files: tuple[SnapshotFileEntry, ...]
    schema_version: int = SNAPSHOT_SCHEMA_VERSION
    repository: str = SNAPSHOT_SOURCE_ID

    @property
    def revision(self) -> str:
        """Canonical identity string ``<release_version>+sha256:<snapshot_sha256>``."""
        return format_snapshot_identity(self.release_version, self.snapshot_sha256)

    @property
    def short_revision(self) -> str:
        """Compact human-readable identity ``<release_version> (<12-hex-digest>)``."""
        return f"{self.release_version} ({self.snapshot_sha256[:12]})"

    @property
    def skills_dir(self) -> Path:
        return self.root / self.skills_directory

    @property
    def profiles_dir(self) -> Path:
        return self.root / self.profiles_directory

    @property
    def license_path(self) -> Path:
        return self.root / self.license_filename

    @property
    def manifest_path(self) -> Path:
        return self.root / SNAPSHOT_MANIFEST_FILENAME

    def to_identity_dict(self) -> dict[str, str]:
        """Canonical identity mapping recorded in installation and rehearsal evidence."""
        return {
            "source": SNAPSHOT_SOURCE_ID,
            "revision": self.revision,
            "release_version": self.release_version,
            "snapshot_sha256": self.snapshot_sha256,
            "skills_sha256": self.skills_sha256,
            "profiles_sha256": self.profiles_sha256,
            "license_sha256": self.license_sha256,
        }

    def to_manifest_dict(self) -> dict[str, object]:
        return {
            "schema": SNAPSHOT_SCHEMA_ID,
            "schema_version": self.schema_version,
            "release_version": self.release_version,
            "snapshot_sha256": self.snapshot_sha256,
            "skills_sha256": self.skills_sha256,
            "profiles_sha256": self.profiles_sha256,
            "license_sha256": self.license_sha256,
            "skills_directory": self.skills_directory,
            "profiles_directory": self.profiles_directory,
            "license_filename": self.license_filename,
            "top_level_skills": list(self.top_level_skills),
            "selectable_skills": list(self.selectable_skills),
            "files": [
                {"path": entry.path, "sha256": entry.sha256, "mode": entry.mode}
                for entry in self.files
            ],
        }


def format_snapshot_identity(release_version: str, snapshot_sha256: str) -> str:
    """Format the canonical Git-free snapshot identity."""
    return f"{release_version}+sha256:{snapshot_sha256}"


def parse_snapshot_identity(identity: str) -> tuple[str, str] | None:
    """Parse ``<release_version>+sha256:<64-hex>``, or return ``None``."""
    version_part, sep, digest_part = identity.partition("+sha256:")
    if not sep or not _SHA256.fullmatch(digest_part):
        return None
    try:
        parsed_version = parse_release_version(version_part, label="Snapshot Release version")
    except ReleaseVersionError:
        return None
    return parsed_version, digest_part


def packaged_snapshot_root(package_dir: Path | None = None) -> Path:
    """Return the packaged snapshot directory inside ``git_loopy/``.

    Never resolves outside the package to a repository checkout, so editable
    development cannot silently bypass or substitute for a built snapshot.
    """
    base = package_dir if package_dir is not None else Path(__file__).resolve().parent
    return base / SNAPSHOT_DIRNAME


def is_excluded_snapshot_dirname(name: str) -> bool:
    return name in EXCLUDED_SNAPSHOT_DIRNAMES or name.endswith(".egg-info")


def is_excluded_snapshot_filename(name: str) -> bool:
    return (
        name in EXCLUDED_SNAPSHOT_FILENAMES
        or name.endswith(EXCLUDED_SNAPSHOT_SUFFIXES)
        or name == "SKILL.archived.md"
    )


def _normalized_mode_label(path: Path) -> str:
    """Platform-independent executable bit classification for deterministic digests."""
    if os.name != "nt":
        if path.stat().st_mode & stat.S_IXUSR:
            return "0755"
        return "0644"
    # On Windows filesystems without POSIX mode bits, infer executable bit for
    # shebang-bearing scripts under skills/ so digests remain consistent.
    if path.suffix in _TEXT_SCRIPT_SUFFIXES:
        try:
            with path.open("rb") as handle:
                if handle.read(2) == b"#!":
                    return "0755"
        except OSError:
            pass
    return "0644"


def regular_tree_digest_lines(
    root: Path,
    *,
    reject_non_regular: bool = False,
) -> list[str]:
    """Canonical ``d <rel>`` / ``f <rel> <sha256>`` lines shared by snapshot and install digests.

    When ``reject_non_regular`` is ``True``, symlinks or special entries raise
    :class:`CatalogSnapshotError` immediately (strict snapshot staging/loading).
    When ``False`` (legacy/installed :func:`git_loopy.skill_install.catalog_digest`),
    symlinks record their target without descending (`l <rel> <target>`) and
    special entries record `o <rel>`, preserving explicit legacy semantics while
    sharing one identical regular-file digest format.
    """
    if root.is_symlink():
        if reject_non_regular:
            raise CatalogSnapshotError(f"Catalog snapshot root {root} is a symlink")
        return []

    def _onerror(err: OSError) -> None:
        if reject_non_regular:
            raise CatalogSnapshotError(
                f"cannot traverse Catalog snapshot directory {root}: {err}"
            ) from err
        raise err

    lines: list[str] = []
    if root.is_dir():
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
                    if reject_non_regular:
                        relative = dpath.relative_to(root).as_posix()
                        raise CatalogSnapshotError(
                            f"Catalog snapshot contains forbidden symlink: {relative}"
                        )
                    entries.append((dname, False))
                else:
                    kept_dirs.append(dname)
                    entries.append((dname, True))
            dirnames[:] = kept_dirs
            for fname in filenames:
                entries.append((fname, False))
            entries.sort(key=lambda item: item[0])
            for name, is_dir_entry in entries:
                path = current / name
                relative = path.relative_to(root).as_posix()
                if path.is_symlink():
                    if reject_non_regular:
                        raise CatalogSnapshotError(
                            f"Catalog snapshot contains forbidden symlink: {relative}"
                        )
                    lines.append(f"l {relative} {path.readlink().as_posix()}")
                elif is_dir_entry:
                    lines.append(f"d {relative}")
                elif path.is_file():
                    try:
                        file_bytes = path.read_bytes()
                    except OSError as exc:
                        if reject_non_regular:
                            raise CatalogSnapshotError(
                                f"cannot read Catalog snapshot file {relative}: {exc}"
                            ) from exc
                        raise
                    lines.append(
                        f"f {relative} {hashlib.sha256(file_bytes).hexdigest()}"
                    )
                else:
                    if reject_non_regular:
                        raise CatalogSnapshotError(
                            f"Catalog snapshot contains non-regular entry: {relative}"
                        )
                    lines.append(f"o {relative}")
        lines.sort(key=lambda row: row.split(" ", 2)[1])
    return lines


def tree_content_digest(root: Path) -> str:
    """Deterministic digest over a clean snapshot directory's regular layout and bytes."""
    lines = regular_tree_digest_lines(root, reject_non_regular=True)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def compute_snapshot_entries(
    snapshot_root: Path,
    *,
    skills_directory: str = SKILLS_DIRECTORY,
    profiles_directory: str = PROFILES_DIRECTORY,
    license_filename: str = LICENSE_FILENAME,
    expected_modes: Mapping[str, str] | None = None,
) -> tuple[tuple[SnapshotFileEntry, ...], str]:
    """Compute canonical file entries and aggregate ``snapshot_sha256``."""
    entries: list[SnapshotFileEntry] = []

    license_file = snapshot_root / license_filename
    if license_file.is_symlink() or not license_file.is_file():
        raise CatalogSnapshotError(
            f"Catalog snapshot {license_filename} at {license_file} must be a regular file"
        )
    license_rel = Path(license_filename).as_posix()
    license_mode = (
        expected_modes[license_rel]
        if expected_modes is not None and license_rel in expected_modes
        else _normalized_mode_label(license_file)
    )
    def _walk_err(err: OSError) -> None:
        raise CatalogSnapshotError(
            f"cannot traverse Catalog snapshot {snapshot_root}: {err}"
        ) from err

    try:
        license_bytes = license_file.read_bytes()
    except OSError as exc:
        raise CatalogSnapshotError(
            f"cannot read Catalog snapshot {license_filename} at {license_file}: {exc}"
        ) from exc
    entries.append(
        SnapshotFileEntry(
            path=license_rel,
            sha256=hashlib.sha256(license_bytes).hexdigest(),
            mode=license_mode,
        )
    )

    for subtree_name in (skills_directory, profiles_directory):
        subtree = snapshot_root / subtree_name
        if subtree.is_symlink() or not subtree.is_dir():
            raise CatalogSnapshotError(
                f"Catalog snapshot {subtree_name} at {subtree} must be a regular directory"
            )
        for dirpath, dirnames, filenames in os.walk(
            subtree, followlinks=False, onerror=_walk_err
        ):
            dirnames.sort()
            filenames.sort()
            current = Path(dirpath)
            for dname in dirnames:
                dpath = current / dname
                if dpath.is_symlink():
                    raise CatalogSnapshotError(
                        f"Catalog snapshot contains forbidden symlink: "
                        f"{dpath.relative_to(snapshot_root).as_posix()}"
                    )
            for fname in filenames:
                path = current / fname
                if path.is_symlink():
                    raise CatalogSnapshotError(
                        f"Catalog snapshot contains forbidden symlink: "
                        f"{path.relative_to(snapshot_root).as_posix()}"
                    )
                if not path.is_file():
                    raise CatalogSnapshotError(
                        f"Catalog snapshot contains non-regular entry: "
                        f"{path.relative_to(snapshot_root).as_posix()}"
                    )
                rel = path.relative_to(snapshot_root).as_posix()
                try:
                    file_bytes = path.read_bytes()
                except OSError as exc:
                    raise CatalogSnapshotError(
                        f"cannot read Catalog snapshot file {rel}: {exc}"
                    ) from exc
                mode = (
                    expected_modes[rel]
                    if expected_modes is not None and rel in expected_modes
                    else _normalized_mode_label(path)
                )
                entries.append(
                    SnapshotFileEntry(
                        path=rel,
                        sha256=hashlib.sha256(file_bytes).hexdigest(),
                        mode=mode,
                    )
                )

    entries.sort(key=lambda item: item.path)
    canonical_lines = [
        f"{entry.mode} {entry.sha256} {entry.path}" for entry in entries
    ]
    digest = hashlib.sha256("\n".join(canonical_lines).encode("utf-8")).hexdigest()
    return tuple(entries), digest


def _copy_clean_subtree(
    source_dir: Path,
    dest_dir: Path,
    *,
    root_resolved: Path,
    label: str,
) -> None:
    if source_dir.is_symlink():
        raise CatalogSnapshotError(f"{label} source {source_dir} is a symlink")
    if not source_dir.is_dir():
        raise CatalogSnapshotError(f"{label} source {source_dir} does not exist")
    dest_dir.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(source_dir, followlinks=False):
        current = Path(dirpath)
        rel_dir = current.relative_to(source_dir)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            child_dir = current / dname
            rel_sub = (rel_dir / dname).as_posix()
            if label == SKILLS_DIRECTORY and is_excluded_local_only_skill(rel_sub):
                continue
            if is_excluded_snapshot_dirname(dname):
                continue
            if child_dir.is_symlink():
                raise CatalogSnapshotError(
                    f"{label} contains symlink directory {rel_sub}"
                )
            if not child_dir.resolve().is_relative_to(root_resolved):
                raise CatalogSnapshotError(
                    f"{label} directory {rel_sub} resolves outside {root_resolved}"
                )
            kept_dirs.append(dname)
            (dest_dir / rel_dir / dname).mkdir(parents=True, exist_ok=True)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            child_file = current / fname
            if is_excluded_snapshot_filename(fname):
                continue
            if child_file.is_symlink():
                raise CatalogSnapshotError(
                    f"{label} contains symlink file {(rel_dir / fname).as_posix()}"
                )
            if not child_file.resolve().is_relative_to(root_resolved):
                raise CatalogSnapshotError(
                    f"{label} file {(rel_dir / fname).as_posix()} resolves outside {root_resolved}"
                )
            if not child_file.is_file():
                raise CatalogSnapshotError(
                    f"{label} entry {(rel_dir / fname).as_posix()} is not a regular file"
                )
            target_file = dest_dir / rel_dir / fname
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_bytes(child_file.read_bytes())
            if os.name != "nt":
                mode = 0o755 if _normalized_mode_label(child_file) == "0755" else 0o644
                target_file.chmod(mode)


def _resolve_build_release_version(source_root: Path, python_project_dir: Path | None) -> str:
    root_version_path = source_root / "VERSION"
    runtime_version_path = (
        python_project_dir / "git_loopy" / "VERSION"
        if python_project_dir is not None
        else source_root / "git-loopy" / "python" / "git_loopy" / "VERSION"
    )
    try:
        runtime_version = read_runtime_release_version(runtime_version_path)
    except ReleaseVersionError as exc:
        raise CatalogSnapshotError(str(exc)) from exc
    if root_version_path.exists() or root_version_path.is_symlink():
        if root_version_path.is_symlink():
            raise CatalogSnapshotError(f"Release version authority {root_version_path} is a symlink")
        try:
            authority_version = read_release_version(root_version_path)
        except ReleaseVersionError as exc:
            raise CatalogSnapshotError(str(exc)) from exc
        if authority_version != runtime_version:
            raise CatalogSnapshotError(
                f"Release version mismatch between {root_version_path} ({authority_version!r}) "
                f"and {runtime_version_path} ({runtime_version!r})"
            )
    return runtime_version


def stage_catalog_snapshot(
    source_root: Path,
    destination: Path,
    *,
    python_project_dir: Path | None = None,
    release_version: str | None = None,
) -> CatalogSnapshot:
    """Validate ``source_root`` and stage one clean Catalog snapshot into ``destination``.

    Rejects missing, invalid, unlicensed, incomplete, or symlinked inputs via
    :func:`git_loopy.skill_candidate.validate_snapshot_inputs`, strips build/VCS
    junk, re-validates the staged snapshot with ``forbid_build_junk=True``, and
    writes ``snapshot.json``. Never reads Git metadata or network resources.
    """
    try:
        validate_snapshot_inputs(source_root)
    except CandidateCheckoutError as exc:
        raise CatalogSnapshotError(str(exc)) from exc

    resolved_source = source_root.expanduser().resolve()
    resolved_version = (
        parse_release_version(release_version, label="Snapshot Release version")
        if release_version is not None
        else _resolve_build_release_version(resolved_source, python_project_dir)
    )

    if destination.is_symlink():
        raise CatalogSnapshotError(
            f"Snapshot staging destination {destination} must not be a symlink"
        )
    if destination.exists():
        if not destination.is_dir():
            raise CatalogSnapshotError(
                f"Snapshot staging destination {destination} exists and is not a directory"
            )
        if any(destination.iterdir()):
            raise CatalogSnapshotError(
                f"Snapshot staging destination {destination} already exists and is not empty; "
                "pass a fresh or empty staging directory"
            )
    else:
        destination.mkdir(parents=True, exist_ok=False)

    source_license = resolved_source / LICENSE_FILENAME
    if source_license.is_symlink() or not source_license.is_file():
        raise CatalogSnapshotError(f"Missing regular root {LICENSE_FILENAME} at {source_license}")
    dest_license = destination / LICENSE_FILENAME
    dest_license.write_bytes(source_license.read_bytes())
    if os.name != "nt":
        dest_license.chmod(0o644)

    _copy_clean_subtree(
        resolved_source / SKILLS_DIRECTORY,
        destination / SKILLS_DIRECTORY,
        root_resolved=resolved_source,
        label=SKILLS_DIRECTORY,
    )
    _copy_clean_subtree(
        resolved_source / PROFILES_DIRECTORY,
        destination / PROFILES_DIRECTORY,
        root_resolved=resolved_source,
        label=PROFILES_DIRECTORY,
    )

    try:
        staged_inputs: SnapshotInputs = validate_snapshot_inputs(
            destination,
            forbid_build_junk=True,
        )
    except CandidateCheckoutError as exc:
        shutil.rmtree(destination, ignore_errors=True)
        raise CatalogSnapshotError(f"staged Catalog snapshot failed validation: {exc}") from exc

    entries, snapshot_sha256 = compute_snapshot_entries(destination)
    skills_sha256 = tree_content_digest(destination / SKILLS_DIRECTORY)
    profiles_sha256 = tree_content_digest(destination / PROFILES_DIRECTORY)
    license_sha256 = hashlib.sha256(dest_license.read_bytes()).hexdigest()

    snapshot = CatalogSnapshot(
        root=destination,
        release_version=resolved_version,
        snapshot_sha256=snapshot_sha256,
        skills_sha256=skills_sha256,
        profiles_sha256=profiles_sha256,
        license_sha256=license_sha256,
        skills_directory=SKILLS_DIRECTORY,
        profiles_directory=PROFILES_DIRECTORY,
        license_filename=LICENSE_FILENAME,
        top_level_skills=staged_inputs.top_level_skills,
        selectable_skills=staged_inputs.selectable_skills,
        files=entries,
    )
    manifest_text = json.dumps(snapshot.to_manifest_dict(), indent=2, sort_keys=True) + "\n"
    snapshot.manifest_path.write_text(manifest_text, encoding="utf-8")
    if os.name != "nt":
        snapshot.manifest_path.chmod(0o644)
    return snapshot


def _require_str(mapping: Mapping[str, object], key: str, *, where: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CatalogSnapshotError(f"{where} must declare a non-empty string {key!r}")
    return value


def _require_sha256(mapping: Mapping[str, object], key: str, *, where: str) -> str:
    value = _require_str(mapping, key, where=where)
    if not _SHA256.fullmatch(value):
        raise CatalogSnapshotError(f"{where}.{key} must be a 64-character hex SHA-256, got {value!r}")
    return value


def _require_str_list(mapping: Mapping[str, object], key: str, *, where: str) -> tuple[str, ...]:
    raw = mapping.get(key)
    if not isinstance(raw, list) or not raw or not all(isinstance(v, str) and v.strip() for v in raw):
        raise CatalogSnapshotError(f"{where}.{key} must be a non-empty list of strings")
    return tuple(raw)


def load_packaged_snapshot(
    snapshot_root: Path | None = None,
    *,
    expected_release_version: str | None = None,
) -> CatalogSnapshot:
    """Load and verify the installed Runner's embedded Catalog snapshot.

    Fails closed when the snapshot directory is absent (for example an unbuilt
    editable working tree), symlinked, tampered with, incomplete, or mismatched
    against ``git_loopy/VERSION``. Never falls back to a repository checkout or
    an external Git pin.
    """
    target_root = snapshot_root if snapshot_root is not None else packaged_snapshot_root()
    if target_root.is_symlink():
        raise CatalogSnapshotError(
            f"packaged Catalog snapshot at {target_root} is a symlink; "
            "reinstall git-loopy from a verified build"
        )
    if not target_root.is_dir():
        raise CatalogSnapshotError(
            f"packaged Catalog snapshot is unavailable at {target_root}; "
            "build and install the Python Runner package rather than running "
            "against an unbuilt working tree"
        )

    manifest_path = target_root / SNAPSHOT_MANIFEST_FILENAME
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise CatalogSnapshotError(
            f"packaged Catalog snapshot is missing {SNAPSHOT_MANIFEST_FILENAME} at {manifest_path}"
        )

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise CatalogSnapshotError(
            f"cannot read packaged Catalog snapshot manifest {manifest_path}: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise CatalogSnapshotError(f"snapshot manifest {manifest_path} must be a JSON object")

    where = f"snapshot manifest {manifest_path}"
    if raw.get("schema") != SNAPSHOT_SCHEMA_ID:
        raise CatalogSnapshotError(
            f"{where} has unsupported schema {raw.get('schema')!r}; expected {SNAPSHOT_SCHEMA_ID!r}"
        )
    if raw.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise CatalogSnapshotError(
            f"{where} has unsupported schema_version {raw.get('schema_version')!r}"
        )

    try:
        manifest_version = parse_release_version(
            _require_str(raw, "release_version", where=where),
            label=f"{where}.release_version",
        )
    except ReleaseVersionError as exc:
        raise CatalogSnapshotError(str(exc)) from exc

    runtime_version = expected_release_version
    if runtime_version is None:
        try:
            runtime_version = read_runtime_release_version()
        except ReleaseVersionError as exc:
            raise CatalogSnapshotError(str(exc)) from exc
    if manifest_version != runtime_version:
        raise CatalogSnapshotError(
            f"packaged Catalog snapshot Release version {manifest_version!r} "
            f"does not match runtime Release version {runtime_version!r}"
        )

    snapshot_sha256 = _require_sha256(raw, "snapshot_sha256", where=where)
    skills_sha256 = _require_sha256(raw, "skills_sha256", where=where)
    profiles_sha256 = _require_sha256(raw, "profiles_sha256", where=where)
    license_sha256 = _require_sha256(raw, "license_sha256", where=where)
    skills_directory = _require_str(raw, "skills_directory", where=where)
    profiles_directory = _require_str(raw, "profiles_directory", where=where)
    license_filename = _require_str(raw, "license_filename", where=where)
    top_level_skills = _require_str_list(raw, "top_level_skills", where=where)
    selectable_skills = _require_str_list(raw, "selectable_skills", where=where)

    raw_files = raw.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise CatalogSnapshotError(f"{where}.files must be a non-empty list")

    declared_entries: list[SnapshotFileEntry] = []
    declared_modes: dict[str, str] = {}
    for index, item in enumerate(raw_files):
        if not isinstance(item, dict):
            raise CatalogSnapshotError(f"{where}.files[{index}] must be an object")
        rel_path = _require_str(item, "path", where=f"{where}.files[{index}]")
        file_sha = _require_sha256(item, "sha256", where=f"{where}.files[{index}]")
        mode = _require_str(item, "mode", where=f"{where}.files[{index}]")
        if mode not in {"0644", "0755"}:
            raise CatalogSnapshotError(
                f"{where}.files[{index}].mode must be '0644' or '0755', got {mode!r}"
            )
        if rel_path in declared_modes:
            raise CatalogSnapshotError(f"{where}.files contains duplicate path {rel_path!r}")
        declared_modes[rel_path] = mode
        declared_entries.append(SnapshotFileEntry(path=rel_path, sha256=file_sha, mode=mode))

    # Reject any unexpected top-level files or directories inside _catalog_snapshot/.
    expected_top_entries = {
        SNAPSHOT_MANIFEST_FILENAME,
        license_filename,
        skills_directory,
        profiles_directory,
    }
    actual_top_entries = {child.name for child in target_root.iterdir()}
    unexpected_top = sorted(actual_top_entries - expected_top_entries)
    if unexpected_top:
        raise CatalogSnapshotError(
            f"packaged Catalog snapshot at {target_root} contains unexpected entries: "
            + ", ".join(unexpected_top)
        )

    try:
        validated: SnapshotInputs = validate_snapshot_inputs(
            target_root,
            skills_directory=skills_directory,
            profiles_directory=profiles_directory,
            license_filename=license_filename,
            require_skill_notices=True,
            forbid_build_junk=True,
        )
    except CandidateCheckoutError as exc:
        raise CatalogSnapshotError(f"packaged Catalog snapshot failed validation: {exc}") from exc

    if validated.top_level_skills != top_level_skills:
        raise CatalogSnapshotError(
            "packaged Catalog snapshot top-level Skills do not match manifest"
        )
    if validated.selectable_skills != selectable_skills:
        raise CatalogSnapshotError(
            "packaged Catalog snapshot selectable Skills do not match manifest"
        )

    actual_entries, actual_snapshot_sha256 = compute_snapshot_entries(
        target_root,
        skills_directory=skills_directory,
        profiles_directory=profiles_directory,
        license_filename=license_filename,
        expected_modes=declared_modes if os.name == "nt" else None,
    )
    if actual_entries != tuple(declared_entries):
        # On POSIX, also double-check if only file mode differed vs content/list:
        actual_by_path = {e.path: e for e in actual_entries}
        declared_by_path = {e.path: e for e in declared_entries}
        missing = sorted(set(declared_by_path) - set(actual_by_path))
        extra = sorted(set(actual_by_path) - set(declared_by_path))
        altered = sorted(
            path
            for path in set(declared_by_path) & set(actual_by_path)
            if declared_by_path[path] != actual_by_path[path]
        )
        details: list[str] = []
        if missing:
            details.append(f"missing {', '.join(missing[:5])}")
        if extra:
            details.append(f"unexpected {', '.join(extra[:5])}")
        if altered:
            details.append(f"corrupted {', '.join(altered[:5])}")
        raise CatalogSnapshotError(
            "packaged Catalog snapshot files do not match manifest (" + "; ".join(details) + ")"
        )

    if actual_snapshot_sha256 != snapshot_sha256:
        raise CatalogSnapshotError(
            f"packaged Catalog snapshot digest mismatch: expected {snapshot_sha256}, "
            f"computed {actual_snapshot_sha256}"
        )

    actual_license_sha = hashlib.sha256((target_root / license_filename).read_bytes()).hexdigest()
    if actual_license_sha != license_sha256:
        raise CatalogSnapshotError("packaged Catalog snapshot LICENSE digest mismatch")

    actual_skills_sha = tree_content_digest(target_root / skills_directory)
    if actual_skills_sha != skills_sha256:
        raise CatalogSnapshotError("packaged Catalog snapshot skills/ digest mismatch")

    actual_profiles_sha = tree_content_digest(target_root / profiles_directory)
    if actual_profiles_sha != profiles_sha256:
        raise CatalogSnapshotError("packaged Catalog snapshot profiles/ digest mismatch")

    return CatalogSnapshot(
        root=target_root,
        release_version=manifest_version,
        snapshot_sha256=snapshot_sha256,
        skills_sha256=skills_sha256,
        profiles_sha256=profiles_sha256,
        license_sha256=license_sha256,
        skills_directory=skills_directory,
        profiles_directory=profiles_directory,
        license_filename=license_filename,
        top_level_skills=top_level_skills,
        selectable_skills=selectable_skills,
        files=actual_entries,
    )
