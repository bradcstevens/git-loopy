"""Offline installed snapshot fixtures for tests that exercise setup, Planner, and Run preflight."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
import shutil
import tempfile

from git_loopy import skill_install
from git_loopy.catalog_snapshot import CatalogSnapshot, stage_catalog_snapshot
from git_loopy.release_version import read_runtime_release_version
from git_loopy.skill_candidate import REQUIRED_NOTICE_MARKERS

RUN_REQUIRED_SKILLS = ("code-review", "diagnosing-bugs", "tdd")
DEFAULT_SYNTHETIC_SKILLS = ("code-review", "setup-agent-skills")

_PRODUCTION_READ_EXPECTED_CATALOG_TARGET = skill_install.read_expected_catalog_target
_SNAPSHOT_CACHE_DIR: tempfile.TemporaryDirectory[str] | None = None
_SNAPSHOT_CACHE: dict[tuple[object, ...], CatalogSnapshot] = {}


def _cache_root() -> Path:
    global _SNAPSHOT_CACHE_DIR
    if _SNAPSHOT_CACHE_DIR is None:
        _SNAPSHOT_CACHE_DIR = tempfile.TemporaryDirectory(prefix="git-loopy-test-snapshots-")
    return Path(_SNAPSHOT_CACHE_DIR.name)


def _dual_mit_license_bytes() -> bytes:
    for parent in Path(__file__).resolve().parents:
        lic = parent / "LICENSE"
        if lic.is_file() and (parent / "GLOSSARY.md").is_file():
            return lic.read_bytes()
    return ("\n".join(REQUIRED_NOTICE_MARKERS) + "\n").encode("utf-8")


def build_synthetic_snapshot(
    *,
    required: Sequence[str] = RUN_REQUIRED_SKILLS,
    extra_skills: Sequence[str] = (),
    release_version: str | None = None,
    role_overrides: Mapping[str, tuple[Sequence[str], Sequence[str], str, str]] | None = None,
    skill_bodies: Mapping[str, str] | None = None,
    staging_parent: Path | None = None,
) -> CatalogSnapshot:
    """Build and verify a deterministic synthetic ``CatalogSnapshot``."""
    ver = release_version or read_runtime_release_version()
    req_tuple = tuple(required)
    extra_tuple = tuple(sorted(set(extra_skills)))
    overrides_key = tuple(
        sorted(
            (
                k,
                tuple(v[0]),
                tuple(v[1]),
                v[2],
                v[3],
            )
            for k, v in (role_overrides or {}).items()
        )
    )
    bodies_key = tuple(sorted((skill_bodies or {}).items()))
    cache_key = (ver, req_tuple, extra_tuple, overrides_key, bodies_key)
    if staging_parent is None and cache_key in _SNAPSHOT_CACHE:
        return _SNAPSHOT_CACHE[cache_key]

    base = staging_parent if staging_parent is not None else (_cache_root() / f"snap-{len(_SNAPSHOT_CACHE)}")
    src = base / "src"
    dst = base / "staged"
    src.mkdir(parents=True, exist_ok=True)
    license_bytes = _dual_mit_license_bytes()
    (src / "VERSION").write_text(f"{ver}\n", encoding="utf-8")
    (src / "LICENSE").write_bytes(license_bytes)

    names = sorted(
        set(DEFAULT_SYNTHETIC_SKILLS)
        | set(req_tuple)
        | set(extra_tuple)
        | {"to-tickets"}
        | {
            sname
            for role_spec in (role_overrides or {}).values()
            for sname in (*role_spec[0], *role_spec[1])
        }
        | set((skill_bodies or {}).keys())
    )
    for name in names:
        sdir = src / "skills" / name
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "LICENSE").write_bytes(license_bytes)
        custom_body = (skill_bodies or {}).get(name)
        if custom_body is not None:
            (sdir / "SKILL.md").write_text(custom_body, encoding="utf-8")
        else:
            (sdir / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: A stand-in {name} Skill.\n---\n\n# {name}\n",
                encoding="utf-8",
            )
        if name == "code-review":
            scripts = sdir / "scripts"
            scripts.mkdir(exist_ok=True)
            helper = scripts / "review-clean-record.py"
            helper.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
            helper.chmod(0o755)

    pdir = src / "profiles"
    pdir.mkdir(parents=True, exist_ok=True)
    for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
        if role_overrides and key in role_overrides:
            r_skills, p_skills, access, body = role_overrides[key]
            req_names = tuple(r_skills)
            perm_names = tuple(p_skills)
        else:
            req_names = (
                ("to-tickets",) if key == "planning" and "to-tickets" in names
                else ("setup-agent-skills",) if key == "planning"
                else ("code-review",) if key == "review"
                else tuple(name for name in req_tuple if name != "code-review")
                if key in ("implementation", "bugfix", "test")
                else ()
            )
            perm_names = ()
            access = "read-only" if key == "review" else "full"
            body = f"{key} role delta."
        req_seq = "\n" + "".join(f"  - {n}\n" for n in req_names) if req_names else " []\n"
        perm_seq = "\n" + "".join(f"  - {n}\n" for n in perm_names) if perm_names else " []\n"
        (pdir / f"{key}.md").write_text(
            f"---\nrequired-skills:{req_seq}permitted-skills:{perm_seq}"
            f"access: {access}\n---\n{body}\n",
            encoding="utf-8",
        )

    snapshot = stage_catalog_snapshot(src, dst, release_version=ver)
    if staging_parent is None:
        _SNAPSHOT_CACHE[cache_key] = snapshot
    return snapshot


def bind_expected_snapshot(monkeypatch: object, snapshot: CatalogSnapshot) -> None:
    """Bind ``read_expected_catalog_target`` across production readers to ``snapshot``."""
    from git_loopy import doctorcmd

    patch_fn = getattr(monkeypatch, "setattr")
    patch_fn(
        skill_install,
        "read_expected_catalog_target",
        lambda snapshot_root=None, *, expected_release_version=None: (
            _PRODUCTION_READ_EXPECTED_CATALOG_TARGET(
                snapshot_root,
                expected_release_version=expected_release_version,
            )
            if snapshot_root is not None
            else snapshot
        ),
    )
    patch_fn(
        doctorcmd,
        "read_expected_catalog_target",
        lambda snapshot_root=None, *, expected_release_version=None: (
            skill_install.read_expected_catalog_target(
                snapshot_root,
                expected_release_version=expected_release_version,
            )
        ),
    )


def seed_snapshot_install(
    env: Mapping[str, str],
    required: Sequence[str] = RUN_REQUIRED_SKILLS,
    *,
    extra_skills: Sequence[str] = (),
    release_version: str | None = None,
    role_overrides: Mapping[str, tuple[Sequence[str], Sequence[str], str, str]] | None = None,
    skill_bodies: Mapping[str, str] | None = None,
    monkeypatch: object = None,
) -> tuple[CatalogSnapshot, skill_install.InstalledCatalog]:
    """Install a verified synthetic ``CatalogSnapshot`` at the production-resolved locations."""
    snapshot = build_synthetic_snapshot(
        required=required,
        extra_skills=extra_skills,
        release_version=release_version,
        role_overrides=role_overrides,
        skill_bodies=skill_bodies,
    )
    scope = skill_install.installed_catalog_dir(env).parent
    for child_name in (
        "skills",
        "profiles",
        "LICENSE",
        "skill-catalog.json",
        ".skill-catalog.json.incoming",
    ):
        target = scope / child_name
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)

    outcome = skill_install.refresh_installed_catalog(snapshot, env=env)
    if monkeypatch is not None:
        bind_expected_snapshot(monkeypatch, snapshot)
    return snapshot, outcome.catalog


def seed_profile_install(
    env: Mapping[str, str],
    required: Sequence[str] = RUN_REQUIRED_SKILLS,
    *,
    extra_skills: Sequence[str] = (),
    release_version: str | None = None,
    role_overrides: Mapping[str, tuple[Sequence[str], Sequence[str], str, str]] | None = None,
    skill_bodies: Mapping[str, str] | None = None,
    monkeypatch: object = None,
) -> skill_install.InstalledCatalog:
    """Write a complete verified snapshot install at the production-resolved locations."""
    _snapshot, catalog = seed_snapshot_install(
        env,
        required=required,
        extra_skills=extra_skills,
        release_version=release_version,
        role_overrides=role_overrides,
        skill_bodies=skill_bodies,
        monkeypatch=monkeypatch,
    )
    return catalog
