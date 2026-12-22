"""The Skill catalog and Agent profiles are installed from the verified Catalog snapshot (#338, #1077, #1078, #1080).

Each built Python Runner packages one verified ``CatalogSnapshot`` and installs
it into git-loopy's own global config scope:

* **The install lands where a Run can find it.** ``<config-home>/git-loopy/
  skills/`` and ``<config-home>/git-loopy/profiles/`` follow ``$XDG_CONFIG_HOME``
  beside ``config.toml``, ``LICENSE``, and ``skill-catalog.json``.
* **A matching snapshot costs nothing.** When both roots and ``LICENSE`` match
  the expected snapshot, refresh rewrites nothing and opens no connection.
* **An install is a wholesale atomic replacement.** A newer snapshot or legacy
  managed record replaces stale/retired Skills and profiles wholesale, validates
  staged profiles before swapping, and commits ``skill-catalog.json`` last.
* **No stale or linked fallback.** Corrupt snapshots, interrupted replacements,
  symbolic links, and unproven directories refuse closed before work.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from unittest import mock

import pytest

from git_loopy import cli, skill_install
from git_loopy.catalog_snapshot import CatalogSnapshot, stage_catalog_snapshot
from git_loopy.skill_candidate import REQUIRED_NOTICE_MARKERS
from git_loopy.skill_install import (
    ACTION_CURRENT,
    ACTION_INSTALLED,
    ACTION_REPAIRED,
    ACTION_UPDATED,
    CONDITION_ABSENT,
    CONDITION_AMBIGUOUS_OWNERSHIP,
    CONDITION_DRIFTED_MANAGED,
    CONDITION_INTERRUPTED_REPLACEMENT,
    CONDITION_MATCHING,
    CONDITION_STALE_SNAPSHOT,
    CONDITION_SYMLINKED_PATH,
    SkillInstallError,
    inspect_installed_catalog,
    install_record_path,
    installed_catalog_dir,
    installed_profiles_dir,
    installed_required_skills,
    read_install_record,
    refresh_installed_catalog,
    require_matching_installed_catalog,
)
from tests.profile_fixtures import (
    _PRODUCTION_READ_EXPECTED_CATALOG_TARGET,
    bind_expected_snapshot,
)


def _dual_mit_bytes() -> bytes:
    for parent in Path(__file__).resolve().parents:
        lic = parent / "LICENSE"
        if lic.is_file() and (parent / "GLOSSARY.md").is_file():
            return lic.read_bytes()
    return ("\n".join(REQUIRED_NOTICE_MARKERS) + "\n").encode("utf-8")


def _build_snapshot(
    tmp_path: Path,
    name: str,
    *,
    release_version: str = "0.11.3",
    skills: tuple[str, ...] = ("tdd", "triage", "code-review", "to-tickets"),
    extra_profile_note: str = "",
) -> CatalogSnapshot:
    src = tmp_path / f"src-{name}"
    dst = tmp_path / f"staged-{name}"
    src.mkdir(parents=True, exist_ok=True)
    lic = _dual_mit_bytes()
    (src / "VERSION").write_text(f"{release_version}\n", encoding="utf-8")
    (src / "LICENSE").write_bytes(lic)
    for sname in sorted(set(skills) | {"tdd", "code-review", "to-tickets"}):
        sdir = src / "skills" / sname
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "LICENSE").write_bytes(lic)
        (sdir / "SKILL.md").write_text(
            f"---\nname: {sname}\ndescription: Snapshot {sname}.\n---\n\n# {sname}\n",
            encoding="utf-8",
        )
        if sname == "tdd":
            (sdir / "reference").mkdir(parents=True, exist_ok=True)
            (sdir / "reference" / "red-green.md").write_text(
                "# red, green, refactor\n", encoding="utf-8"
            )
    pdir = src / "profiles"
    pdir.mkdir(parents=True, exist_ok=True)
    for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
        req = "to-tickets" if key == "planning" else "code-review" if key == "review" else "tdd"
        access = "read-only" if key == "review" else "full"
        note = f"\n{extra_profile_note}\n" if extra_profile_note and key == "docs" else "\n"
        (pdir / f"{key}.md").write_text(
            f"---\nrequired-skills:\n  - {req}\npermitted-skills: []\n"
            f"access: {access}\n---\n\n# {key} role{note}",
            encoding="utf-8",
        )
    return stage_catalog_snapshot(src, dst, release_version=release_version)


@pytest.fixture
def config_home(tmp_path: Path) -> Path:
    home = tmp_path / "config"
    home.mkdir()
    return home


def _env(config_home: Path) -> dict[str, str]:
    return {"XDG_CONFIG_HOME": str(config_home), "HOME": str(config_home.parent)}


def test_the_catalog_installs_under_the_global_config_scope(tmp_path: Path) -> None:
    xdg = tmp_path / "xdg"
    assert installed_catalog_dir({"XDG_CONFIG_HOME": str(xdg)}) == xdg / "git-loopy" / "skills"
    assert installed_profiles_dir({"XDG_CONFIG_HOME": str(xdg)}) == xdg / "git-loopy" / "profiles"


def test_the_install_path_falls_back_to_the_xdg_default(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert installed_catalog_dir({"HOME": str(home)}) == home / ".config" / "git-loopy" / "skills"


def test_a_blank_xdg_setting_does_not_win(tmp_path: Path) -> None:
    home = tmp_path / "home"
    resolved = installed_catalog_dir({"XDG_CONFIG_HOME": "  ", "HOME": str(home)})
    assert resolved == home / ".config" / "git-loopy" / "skills"


def test_snapshot_installs_both_roots_and_records_their_digests(
    tmp_path: Path, config_home: Path
) -> None:
    snap = _build_snapshot(tmp_path, "v1")
    env = _env(config_home)

    outcome = refresh_installed_catalog(snap, env=env)

    assert outcome.action == ACTION_INSTALLED
    assert outcome.warning is None
    profiles = config_home / "git-loopy" / "profiles"
    skills = installed_catalog_dir(env)
    assert outcome.catalog.profile_root == profiles
    assert len(list(profiles.iterdir())) == 7
    assert (skills / "tdd" / "reference" / "red-green.md").read_text(encoding="utf-8") == (
        "# red, green, refactor\n"
    )
    status = inspect_installed_catalog(snap, env)
    assert status.state == "matching"
    assert status.condition == CONDITION_MATCHING
    assert status.roots.skills == skills
    assert status.roots.profiles == profiles
    assert status.roots.license_path == config_home / "git-loopy" / "LICENSE"
    record = json.loads(install_record_path(env).read_text(encoding="utf-8"))
    assert record["schema_version"] == 2
    assert record["sha256"] == snap.skills_sha256
    assert record["profiles_sha256"] == snap.profiles_sha256
    assert record["license_sha256"] == snap.license_sha256


@pytest.mark.parametrize("damage", ["none", "missing_profiles", "drifted_profile", "drifted_skill", "stale_snapshot"])
def test_required_skills_need_both_roots_matching_the_active_snapshot(
    tmp_path: Path, config_home: Path, monkeypatch: pytest.MonkeyPatch, damage: str,
) -> None:
    snap = _build_snapshot(tmp_path, "req-v1")
    env = _env(config_home)
    refresh_installed_catalog(snap, env=env)
    active = snap
    if damage == "missing_profiles":
        shutil.rmtree(installed_profiles_dir(env))
    elif damage == "drifted_profile":
        (installed_profiles_dir(env) / "docs.md").write_text("edited\n", encoding="utf-8")
    elif damage == "drifted_skill":
        (installed_catalog_dir(env) / "tdd" / "SKILL.md").write_text("edited\n", encoding="utf-8")
    elif damage == "stale_snapshot":
        active = _build_snapshot(tmp_path, "req-v2", skills=("tdd", "code-review", "to-tickets", "prototype"))
    bind_expected_snapshot(monkeypatch, active)

    if damage == "none":
        assert installed_required_skills(env) == ("code-review", "tdd")
        roots = require_matching_installed_catalog(env)
        assert roots.skills == installed_catalog_dir(env)
        assert roots.profiles == installed_profiles_dir(env)
    else:
        with pytest.raises(SkillInstallError, match="doctor --apply"):
            installed_required_skills(env)
        with pytest.raises(SkillInstallError):
            require_matching_installed_catalog(env)


def test_corrupt_snapshot_is_refused_without_changing_prior_install(
    tmp_path: Path, config_home: Path
) -> None:
    snap_v1 = _build_snapshot(tmp_path, "good-v1", release_version="0.11.3")
    snap_v2 = _build_snapshot(tmp_path, "bad-v2", release_version="0.11.4", skills=("tdd", "code-review", "to-tickets", "prototype"))
    env = _env(config_home)
    first = refresh_installed_catalog(snap_v1, env=env)
    record_before = install_record_path(env).read_bytes()

    corrupt_root = tmp_path / "corrupt-v2"
    shutil.copytree(snap_v2.root, corrupt_root)
    (corrupt_root / "profiles" / "review.md").write_text(
        "---\nrequired-skills: []\npermitted-skills: []\naccess: full\n---\nWrong role\n",
        encoding="utf-8",
    )

    with pytest.raises(SkillInstallError, match="invalid or corrupt"):
        _PRODUCTION_READ_EXPECTED_CATALOG_TARGET(corrupt_root, expected_release_version="0.11.4")

    assert install_record_path(env).read_bytes() == record_before
    assert not (first.catalog.root / "prototype").exists()
    assert inspect_installed_catalog(snap_v1, env).condition == CONDITION_MATCHING


@pytest.mark.parametrize("damage", ["edit_profile", "missing_profiles", "edit_skill", "extra_profile"])
def test_managed_drift_is_detected_and_repaired_while_symlinks_refuse_closed(
    tmp_path: Path, config_home: Path, damage: str
) -> None:
    snap = _build_snapshot(tmp_path, "drift")
    env = _env(config_home)
    refresh_installed_catalog(snap, env=env)
    profiles = installed_profiles_dir(env)
    skills = installed_catalog_dir(env)
    if damage == "missing_profiles":
        shutil.rmtree(profiles)
    elif damage == "edit_profile":
        (profiles / "review.md").write_text("edit\n", encoding="utf-8")
    elif damage == "edit_skill":
        (skills / "tdd" / "SKILL.md").write_text("edit\n", encoding="utf-8")
    else:
        (profiles / "extra.md").write_text("edit\n", encoding="utf-8")

    status = inspect_installed_catalog(snap, env)
    assert status.state == "drifted"
    assert status.condition == CONDITION_DRIFTED_MANAGED
    outcome = refresh_installed_catalog(snap, env=env)
    assert outcome.action == ACTION_REPAIRED
    assert inspect_installed_catalog(snap, env).condition == CONDITION_MATCHING

    # A developer symlink inside or at the managed root refuses closed instead of overwriting!
    link_env = _env(tmp_path / "link-config")
    refresh_installed_catalog(snap, env=link_env)
    shutil.rmtree(installed_profiles_dir(link_env))
    installed_profiles_dir(link_env).symlink_to(snap.profiles_dir, target_is_directory=True)
    assert inspect_installed_catalog(snap, link_env).condition == CONDITION_SYMLINKED_PATH
    with pytest.raises(SkillInstallError, match="symlinked_path"):
        refresh_installed_catalog(snap, env=link_env)


@pytest.mark.parametrize("previous_install", [False, True])
@pytest.mark.parametrize("interrupt_at", ["profiles", "skill-catalog.json"])
def test_an_interrupted_replacement_is_drifted_until_both_roots_are_committed(
    tmp_path: Path,
    config_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    previous_install: bool,
    interrupt_at: str,
) -> None:
    snap_v1 = _build_snapshot(tmp_path, "int-v1")
    snap_v2 = _build_snapshot(tmp_path, "int-v2", extra_profile_note="A new pinned role delta.")
    env = _env(config_home)
    record_path = install_record_path(env)
    if previous_install:
        refresh_installed_catalog(snap_v1, env=env)
    original_record = record_path.read_bytes() if record_path.exists() else None
    real_replace = Path.replace

    def interrupt(source: Path, target: Path) -> Path:
        if Path(target).name == interrupt_at:
            raise OSError("simulated interrupted replacement")
        return real_replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", interrupt)
        with pytest.raises(SkillInstallError, match="simulated interrupted replacement"):
            refresh_installed_catalog(snap_v2, env=env)

    assert (record_path.read_bytes() if record_path.exists() else None) == original_record
    interrupted = inspect_installed_catalog(snap_v2, env)
    assert interrupted.state == "drifted"
    assert interrupted.condition == CONDITION_INTERRUPTED_REPLACEMENT
    with pytest.raises(SkillInstallError, match="interrupted_replacement"):
        require_matching_installed_catalog(env, expected_target=snap_v2)

    refresh_installed_catalog(snap_v2, env=env)
    assert inspect_installed_catalog(snap_v2, env).condition == CONDITION_MATCHING
    assert json.loads(record_path.read_text(encoding="utf-8"))["revision"] == snap_v2.revision


def test_an_unchanged_snapshot_costs_a_run_nothing_and_bumped_snapshot_replaces_wholesale(
    tmp_path: Path, config_home: Path
) -> None:
    snap_v1 = _build_snapshot(tmp_path, "noop-v1", skills=("tdd", "triage", "code-review", "to-tickets", "retired"))
    snap_v2 = _build_snapshot(tmp_path, "noop-v2", skills=("tdd", "triage", "code-review", "to-tickets", "prototype"))
    env = _env(config_home)
    refresh_installed_catalog(snap_v1, env=env)
    mtime_before = install_record_path(env).stat().st_mtime_ns

    noop = refresh_installed_catalog(snap_v1, env=env)
    assert noop.action == ACTION_CURRENT
    assert install_record_path(env).stat().st_mtime_ns == mtime_before

    updated = refresh_installed_catalog(snap_v2, env=env)
    assert updated.action == ACTION_UPDATED
    installed = installed_catalog_dir(env)
    assert not (installed / "retired").exists()
    assert (installed / "prototype" / "SKILL.md").is_file()
    assert inspect_installed_catalog(snap_v1, env).condition == CONDITION_STALE_SNAPSHOT
    assert inspect_installed_catalog(snap_v2, env).condition == CONDITION_MATCHING


def test_a_failed_first_swap_restores_the_catalog_it_displaced(
    tmp_path: Path, config_home: Path
) -> None:
    snap_v1 = _build_snapshot(tmp_path, "swap-v1")
    snap_v2 = _build_snapshot(tmp_path, "swap-v2", skills=("tdd", "triage", "code-review", "to-tickets", "prototype"))
    env = _env(config_home)
    refresh_installed_catalog(snap_v1, env=env)
    before = sorted(path.name for path in installed_catalog_dir(env).iterdir())

    real_replace = Path.replace
    failed_once = False

    def fail_on_the_first_swap(self: Path, target: object) -> object:
        nonlocal failed_once
        if not failed_once and Path(target) == installed_catalog_dir(env):
            failed_once = True
            raise OSError("no space left on device")
        return real_replace(self, target)

    with mock.patch.object(Path, "replace", fail_on_the_first_swap):
        with pytest.raises(SkillInstallError, match="no space left on device"):
            refresh_installed_catalog(snap_v2, env=env)

    assert failed_once
    assert sorted(path.name for path in installed_catalog_dir(env).iterdir()) == before
    assert inspect_installed_catalog(snap_v1, env).condition == CONDITION_MATCHING


def test_no_install_and_malformed_records_are_distinguished_accurately(
    tmp_path: Path, config_home: Path
) -> None:
    snap = _build_snapshot(tmp_path, "rec")
    env = _env(config_home)
    assert read_install_record(env) is None
    assert inspect_installed_catalog(snap, env).condition == CONDITION_ABSENT

    refresh_installed_catalog(snap, env=env)
    record = install_record_path(env)
    assert record.parent == installed_catalog_dir(env).parent
    assert not any(child.name.endswith(".json") for child in installed_catalog_dir(env).iterdir())

    # Corrupting the record alongside populated roots refuses as ambiguous_ownership!
    record.write_text("{not json", encoding="utf-8")
    assert read_install_record(env) is None
    assert inspect_installed_catalog(snap, env).condition == CONDITION_AMBIGUOUS_OWNERSHIP
    with pytest.raises(SkillInstallError, match="ambiguous_ownership"):
        refresh_installed_catalog(snap, env=env)


def test_the_documented_setup_command_is_a_real_command() -> None:
    parser = cli.build_subcommand_parser()
    accepted = {
        name
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
        for name in action.choices
    }
    tool, subcommand = skill_install.SETUP_COMMAND.split()
    assert tool == "git-loopy"
    assert subcommand in accepted
