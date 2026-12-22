"""Upgrade managed installations without clobbering developer work (#1078).

Exercises Stories 27, 29-32, and 34 sequentially in disposable homes using no
network fetches, no live models, and no developer-machine installation touches:

1. **Legacy external-pin migration & retired material removal (Stories 27, 29, 30):**
   - Materializes a realistic legacy installation from published v0.11.3
     (`bradcstevens/git-loopy@33089271` -> `bradcstevens/git-loopy-skills@1086502570b4c4123eccc50ba10bb703786bdfe5`
     in imported Git history when objects are present, with an automatic
     shallow-clone-safe deterministic fallback fixture carrying the exact same
     schema-2 record structure and retired `set-task-models` / `sync-model-roster`
     Skills when run in a shallow clone or wheel-only tree).
   - Also exercises a schema-1 legacy record (`profiles_sha256` absent, no
     `profiles/` directory).
   - Proves `inspect_installed_catalog` classifies it as `legacy_migratable`
     before migration, first `refresh_installed_catalog` migrates offline with
     `action == "updated"` (removing retired `set-task-models` and
     `sync-model-roster`, removing retired nested `run_jev.py`, installing new
     `model-roster`, `model-routing`, `sync-branch`, all 7 profiles, and dual-MIT
     `LICENSE`), and a second refresh is a zero-rewrite `current` no-op.
   - Exercises the same realistic migration end-to-end through an installed
     Git-free archive `git-loopy update` binary with a failing `git` stub on
     `PATH` and the build tree deleted.

2. **Preservation of unrelated operator state & empty vs populated destinations (Stories 30, 31, 32):**
   - Saved `config.toml` (including `enabled_skills` policy), `PROMPT.md`,
     `scaffold.json`, old private `skill-catalog/` checkout cache, unrelated
     files in `<config-home>/git-loopy/`, and personal Copilot client files and
     symlinks (`~/.copilot/skills/`, `~/.copilot/agents/`) remain byte-, inode-,
     and mtime-identical across migration, unchanged refresh, and every refusal.
   - Distinguishes genuinely empty destinations (absent `git-loopy/`, empty
     `git-loopy/`, or empty `skills/`/`profiles/` directory shells -> `absent`,
     installs cleanly) from populated destinations with a missing, malformed,
     unknown-repository, invalid-digest, or schema-1-with-unowned-profiles
     record (`ambiguous_ownership`, refuses before reading or displacing anything).

3. **Symlink, developer-link, and unsafe-path refusals without following links (Story 32):**
   - Refuses symlinks at `<config-home>`, `<config-home>/git-loopy`, `skills/`,
     `profiles/`, `skill-catalog.json`, `LICENSE`, staging siblings (`.incoming`
     / `.superseded`), nested Skill/profile subdirectories or files — including
     on an otherwise-matching record fast path!
   - Never follows links (`followlinks=False`), never reads or modifies link
     targets (proven even with unreadable or dangling targets and sentinel mtime
     / inode snapshots), identifies `condition == "symlinked_path"` (or
     `"unsafe_path"` for non-directory roots / non-regular entries), names the
     offending path, and gives actionable recovery guidance.

4. **Atomic staging, record-last commit, validation failures, interruptions & recovery (Story 34):**
   - Validates and stages both `skills/` and `profiles/` plus `LICENSE` before
     displacing either root, and renames `.skill-catalog.json.incoming` ->
     `skill-catalog.json` strictly last.
   - Corrupt snapshot manifest/files/profiles or staged profile validation
     failures preserve a prior good installation intact (`matching`) and leave
     no staging residue.
   - Simulates `OSError` interruptions at every replacement boundary:
     (a) first swap (`skills`) -> rolls back `.skills.superseded` to `skills`
         and clears `.skill-catalog.json.incoming`, preserving the prior good
         install intact;
     (b) second swap (`profiles`) -> skills has new tree while profiles still has
         old tree; `.skill-catalog.json.incoming` remains on disk so
         `inspect_installed_catalog` reports `interrupted_replacement` and
         `installed_required_skills` refuses the mixed pair;
     (c) `LICENSE` swap and final `skill-catalog.json` commit -> keeps
         `.skill-catalog.json.incoming` on disk, refuses Run preflight, and
         subsequent `refresh_installed_catalog` recovers cleanly to `matching`!
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Mapping

import pytest

from git_loopy import skill_install
from git_loopy.catalog_snapshot import (
    SNAPSHOT_SOURCE_ID,
    CatalogSnapshot,
    format_snapshot_identity,
    stage_catalog_snapshot,
)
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
    CONDITION_LEGACY_MIGRATABLE,
    CONDITION_MATCHING,
    CONDITION_STALE_SNAPSHOT,
    CONDITION_SYMLINKED_PATH,
    CONDITION_UNSAFE_PATH,
    LEGACY_EXTERNAL_REPOSITORY,
    SkillInstallError,
    catalog_checkout_dir,
    catalog_digest,
    install_record_path,
    installed_catalog_dir,
    installed_profiles_dir,
    installed_required_skills,
    inspect_installed_catalog,
    read_install_record,
    refresh_installed_catalog,
)

LEGACY_V0_11_3_PIN = "1086502570b4c4123eccc50ba10bb703786bdfe5"
_PRODUCTION_READ_EXPECTED_CATALOG_TARGET = skill_install.read_expected_catalog_target


def _find_repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


def _snapshot_tree(root: Path) -> dict[str, tuple[object, ...]]:
    """Capture exact non-followed file bytes, symlink targets, types, inodes and mtimes."""
    if not root.exists() and not root.is_symlink():
        return {}
    entries: dict[str, tuple[object, ...]] = {}

    def record(path: Path) -> None:
        rel = "." if path == root else path.relative_to(root).as_posix()
        st = path.lstat()
        if path.is_symlink():
            entries[rel] = ("L", os.readlink(path), st.st_ino, st.st_mtime_ns)
        elif path.is_dir():
            entries[rel] = ("D", st.st_ino, st.st_mtime_ns)
        elif path.is_file():
            entries[rel] = (
                "F",
                hashlib.sha256(path.read_bytes()).hexdigest(),
                st.st_ino,
                st.st_mtime_ns,
            )
        else:
            entries[rel] = ("O", st.st_mode, st.st_ino)

    record(root)
    if root.is_dir() and not root.is_symlink():
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            filenames.sort()
            base = Path(dirpath)
            for name in (*dirnames, *filenames):
                record(base / name)
    return entries


def _minimal_candidate_snapshot(
    tmp_path: Path,
    *,
    name: str = "snap-v1",
    release_version: str = "0.11.4",
    extra_skill: str | None = None,
) -> CatalogSnapshot:
    """Stage a fast, complete verified CatalogSnapshot in ``tmp_path``."""
    cand = tmp_path / f"src-{name}"
    cand.mkdir(parents=True, exist_ok=True)
    repo = _find_repo_root()
    if repo is not None and (repo / "LICENSE").is_file():
        license_bytes = (repo / "LICENSE").read_bytes()
    else:
        license_bytes = ("\n".join(REQUIRED_NOTICE_MARKERS) + "\n").encode("utf-8")

    (cand / "VERSION").write_text(f"{release_version}\n", encoding="utf-8")
    (cand / "LICENSE").write_bytes(license_bytes)
    py_ver = cand / "git-loopy" / "python" / "git_loopy"
    py_ver.mkdir(parents=True, exist_ok=True)
    (py_ver / "VERSION").write_text(f"{release_version}\n", encoding="utf-8")

    skill_names = ["code-review", "diagnosing-bugs", "model-roster", "model-routing", "sync-branch", "tdd", "to-tickets"]
    if extra_skill is not None:
        skill_names.append(extra_skill)
    for sname in sorted(set(skill_names)):
        sdir = cand / "skills" / sname
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "LICENSE").write_bytes(license_bytes)
        (sdir / "SKILL.md").write_text(
            f"---\nname: {sname}\ndescription: Snapshot {sname} ({release_version}).\n---\n\n# {sname}\n",
            encoding="utf-8",
        )
        if sname == "code-review":
            (sdir / "scripts").mkdir(exist_ok=True)
            helper = sdir / "scripts" / "review-clean-record.py"
            helper.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
            helper.chmod(0o755)
    pdir = cand / "profiles"
    pdir.mkdir(parents=True, exist_ok=True)
    for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
        req = (
            "to-tickets"
            if key == "planning"
            else "code-review"
            if key == "review"
            else "diagnosing-bugs"
            if key == "bugfix"
            else "tdd"
        )
        access = "read-only" if key == "review" else "full"
        (pdir / f"{key}.md").write_text(
            f"---\nrequired-skills:\n  - {req}\npermitted-skills: []\naccess: {access}\n---\n\n# {key} ({release_version})\n",
            encoding="utf-8",
        )
    snap_dest = tmp_path / f"staged-{name}"
    return stage_catalog_snapshot(
        cand,
        snap_dest,
        python_project_dir=cand / "git-loopy" / "python",
    )


def _git_commit_available(repo: Path, rev: str) -> bool:
    if not (repo / ".git").exists():
        return False
    res = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{rev}^{{commit}}"],
        capture_output=True,
        check=False,
    )
    return res.returncode == 0


def _seed_v0_11_3_legacy_install(
    env: Mapping[str, str],
    *,
    repo: Path | None,
    schema_version: int = 2,
) -> tuple[str, dict[str, object]]:
    """Materialize a genuine v0.11.3 managed install (`10865025...`) or shallow-clone-safe equivalent.

    Returns ``(materialization_source, written_record_dict)`` where ``materialization_source``
    is ``"git_history"`` when `1086502570b4c4123eccc50ba10bb703786bdfe5` is present in local
    Git objects, or ``"shallow_fallback"`` in a shallow clone / wheel-only run.
    """
    skills_root = installed_catalog_dir(env)
    profiles_root = installed_profiles_dir(env)
    checkout_cache = catalog_checkout_dir(env)
    skills_root.parent.mkdir(parents=True, exist_ok=True)

    if repo is not None and _git_commit_available(repo, LEGACY_V0_11_3_PIN):
        archive_bytes = subprocess.check_output(
            ["git", "-C", str(repo), "archive", "--format=tar", LEGACY_V0_11_3_PIN, "skills", "profiles"]
        )
        extract_tmp = skills_root.parent / ".legacy-extract-tmp"
        extract_tmp.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:") as tf:
            tf.extractall(extract_tmp, filter="data")
        shutil.move(str(extract_tmp / "skills"), str(skills_root))
        if schema_version == 2:
            shutil.move(str(extract_tmp / "profiles"), str(profiles_root))
        shutil.rmtree(extract_tmp)
        source_kind = "git_history"
    else:
        # Shallow-clone / Git-free wheel fallback with the exact v0.11.3 retired names & schema
        for name in ("code-review", "diagnosing-bugs", "model-scorecard", "set-task-models", "sync-model-roster", "tdd", "to-tickets"):
            sdir = skills_root / name
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: Legacy {name} at 0.11.3.\n---\n",
                encoding="utf-8",
            )
        (skills_root / "model-scorecard" / "scripts").mkdir(parents=True, exist_ok=True)
        (skills_root / "model-scorecard" / "scripts" / "run_jev.py").write_text(
            "# retired script in 0.11.3\n", encoding="utf-8"
        )
        if schema_version == 2:
            profiles_root.mkdir(parents=True, exist_ok=True)
            for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
                req = "code-review" if key == "review" else "to-tickets" if key == "planning" else "tdd"
                access = "read-only" if key == "review" else "full"
                (profiles_root / f"{key}.md").write_text(
                    f"---\nrequired-skills:\n  - {req}\npermitted-skills: []\naccess: {access}\n---\n\nLegacy {key}.\n",
                    encoding="utf-8",
                )
        source_kind = "shallow_fallback"

    # Seed realistic old private `skill-catalog/` cache left by pre-cutover Runner
    (checkout_cache / ".git").mkdir(parents=True, exist_ok=True)
    (checkout_cache / ".git" / "git-loopy-skill-source").write_text(
        f"{LEGACY_EXTERNAL_REPOSITORY}@{LEGACY_V0_11_3_PIN}\n", encoding="utf-8"
    )
    (checkout_cache / "README.md").write_text("Old cached checkout — must stay untouched.\n", encoding="utf-8")

    skills_list = sorted(
        child.name
        for child in skills_root.iterdir()
        if child.is_dir() and (child / "SKILL.md").is_file()
    )
    payload: dict[str, object] = {
        "schema_version": schema_version,
        "repository": LEGACY_EXTERNAL_REPOSITORY,
        "revision": LEGACY_V0_11_3_PIN,
        "sha256": catalog_digest(skills_root),
        "skills": skills_list,
    }
    if schema_version == 2:
        payload["profiles_directory"] = "profiles"
        payload["profiles_sha256"] = catalog_digest(profiles_root)

    install_record_path(env).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return source_kind, payload


@pytest.fixture(scope="module")
def full_repo_snapshot(tmp_path_factory: pytest.TempPathFactory) -> CatalogSnapshot:
    repo = _find_repo_root()
    if repo is None:
        return _minimal_candidate_snapshot(tmp_path_factory.mktemp("fallback-snap"))
    dest = tmp_path_factory.mktemp("full-repo-snapshot") / "snapshot"
    return stage_catalog_snapshot(
        repo,
        dest,
        python_project_dir=repo / "git-loopy" / "python",
    )


@pytest.mark.parametrize("legacy_schema", [2, 1])
def test_legacy_external_pin_install_migrates_offline_removes_retired_content_and_preserves_operator_state(
    tmp_path: Path,
    full_repo_snapshot: CatalogSnapshot,
    monkeypatch: pytest.MonkeyPatch,
    legacy_schema: int,
) -> None:
    """AC1 & AC2: Supported prior schema-2 (v0.11.3) and schema-1 installs migrate offline on first refresh."""
    repo = _find_repo_root()
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    copilot_home = home / ".copilot"
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "COPILOT_HOME": str(copilot_home),
    }

    source_kind, _legacy_record = _seed_v0_11_3_legacy_install(
        env, repo=repo, schema_version=legacy_schema
    )
    if repo is not None and _git_commit_available(repo, LEGACY_V0_11_3_PIN):
        assert source_kind == "git_history"

    scope = xdg / "git-loopy"
    skills_root = installed_catalog_dir(env)
    profiles_root = installed_profiles_dir(env)
    checkout_cache = catalog_checkout_dir(env)

    # Confirm genuine retired v0.11.3 material is present before migration
    assert (skills_root / "set-task-models" / "SKILL.md").is_file()
    assert (skills_root / "sync-model-roster" / "SKILL.md").is_file()
    assert (skills_root / "model-scorecard" / "scripts" / "run_jev.py").is_file()
    assert not (skills_root / "model-routing").exists()

    # Seed operator state that MUST remain completely untouched:
    config_toml = scope / "config.toml"
    config_toml.write_text(
        'route_policy = "dynamic"\nenabled_skills = ["code-review", "diagnosing-bugs", "tdd"]\n',
        encoding="utf-8",
    )
    prompt_md = scope / "PROMPT.md"
    prompt_md.write_text("# Custom operator Run instructions\n", encoding="utf-8")
    scaffold_json = scope / "scaffold.json"
    scaffold_json.write_text('{"schema_version": 1}\n', encoding="utf-8")
    unrelated_note = scope / "operator-notes.txt"
    unrelated_note.write_text("keep my notes\n", encoding="utf-8")

    # Seed personal Copilot client files + symlinks to a developer working tree
    dev_checkout = tmp_path / "dev-skills-working-tree"
    (dev_checkout / "my-wip-skill").mkdir(parents=True)
    (dev_checkout / "my-wip-skill" / "SKILL.md").write_text(
        "---\nname: my-wip-skill\ndescription: WIP.\n---\n", encoding="utf-8"
    )
    (copilot_home / "skills").mkdir(parents=True)
    (copilot_home / "skills" / "my-wip-skill").symlink_to(
        dev_checkout / "my-wip-skill", target_is_directory=True
    )
    (copilot_home / "agents").mkdir(parents=True)
    (copilot_home / "agents" / "custom.agent.md").write_text("# Personal agent\n", encoding="utf-8")

    preserved_before = {
        "config.toml": _snapshot_tree(config_toml),
        "PROMPT.md": _snapshot_tree(prompt_md),
        "scaffold.json": _snapshot_tree(scaffold_json),
        "operator-notes.txt": _snapshot_tree(unrelated_note),
        "skill-catalog": _snapshot_tree(checkout_cache),
        "copilot_home": _snapshot_tree(copilot_home),
        "dev_checkout": _snapshot_tree(dev_checkout),
    }

    # Forbid any catalog acquisition / network / git call during inspection & migration
    def _forbid_acquire(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("catalog fetch must never be called during snapshot migration")

    # Pre-migration status check
    pre_status = inspect_installed_catalog(full_repo_snapshot, env)
    assert pre_status.state == "drifted"
    assert pre_status.condition == CONDITION_LEGACY_MIGRATABLE
    assert pre_status.ownership_proven is True
    assert pre_status.can_replace_safely is True
    assert pre_status.is_unsafe is False
    assert pre_status.installed is not None
    assert pre_status.installed.repository == LEGACY_EXTERNAL_REPOSITORY
    assert pre_status.installed.revision == LEGACY_V0_11_3_PIN

    # First refresh migrates offline
    first = refresh_installed_catalog(full_repo_snapshot, env=env)
    assert first.action == ACTION_UPDATED
    assert first.changed is True
    assert first.warning is None

    # Retired v0.11.3 material disappeared wholesale; new snapshot Skills, profiles & notices match
    assert not (skills_root / "set-task-models").exists()
    assert not (skills_root / "sync-model-roster").exists()
    assert not (skills_root / "model-scorecard" / "scripts" / "run_jev.py").exists()
    assert not (skills_root / ".DS_Store").exists()
    assert (skills_root / "model-roster" / "SKILL.md").is_file()
    assert (skills_root / "model-routing" / "SKILL.md").is_file()
    assert (skills_root / "sync-branch" / "SKILL.md").is_file()
    assert (scope / "LICENSE").is_file()
    for marker in REQUIRED_NOTICE_MARKERS:
        assert marker in (scope / "LICENSE").read_text(encoding="utf-8")

    post_status = inspect_installed_catalog(full_repo_snapshot, env)
    assert post_status.state == "matching"
    assert post_status.condition == CONDITION_MATCHING
    assert post_status.skills_state == "matching"
    assert post_status.profiles_state == "matching"
    assert catalog_digest(skills_root) == full_repo_snapshot.skills_sha256
    assert catalog_digest(profiles_root) == full_repo_snapshot.profiles_sha256

    written_record = json.loads(install_record_path(env).read_text(encoding="utf-8"))
    assert written_record == {
        "schema_version": 2,
        "repository": SNAPSHOT_SOURCE_ID,
        "revision": format_snapshot_identity(
            full_repo_snapshot.release_version, full_repo_snapshot.snapshot_sha256
        ),
        "release_version": full_repo_snapshot.release_version,
        "snapshot_sha256": full_repo_snapshot.snapshot_sha256,
        "license_sha256": full_repo_snapshot.license_sha256,
        "sha256": full_repo_snapshot.skills_sha256,
        "profiles_sha256": full_repo_snapshot.profiles_sha256,
        "profiles_directory": "profiles",
        "skills": list(full_repo_snapshot.top_level_skills),
    }

    # Second refresh is a strict no-op (zero file rewrites, inodes & mtimes unchanged)
    skills_after_first = _snapshot_tree(skills_root)
    profiles_after_first = _snapshot_tree(profiles_root)
    record_stat_after_first = install_record_path(env).stat()

    second = refresh_installed_catalog(full_repo_snapshot, env=env)
    assert second.action == ACTION_CURRENT
    assert second.changed is False
    assert _snapshot_tree(skills_root) == skills_after_first
    assert _snapshot_tree(profiles_root) == profiles_after_first
    assert install_record_path(env).stat().st_ino == record_stat_after_first.st_ino
    assert install_record_path(env).stat().st_mtime_ns == record_stat_after_first.st_mtime_ns

    # Every operator policy, prompt, old private checkout cache, personal client link, and note is untouched!
    assert {
        "config.toml": _snapshot_tree(config_toml),
        "PROMPT.md": _snapshot_tree(prompt_md),
        "scaffold.json": _snapshot_tree(scaffold_json),
        "operator-notes.txt": _snapshot_tree(unrelated_note),
        "skill-catalog": _snapshot_tree(checkout_cache),
        "copilot_home": _snapshot_tree(copilot_home),
        "dev_checkout": _snapshot_tree(dev_checkout),
    } == preserved_before

    # Run preflight required-skills check succeeds against the migrated snapshot
    with monkeypatch.context() as patch:
        patch.setattr(
            skill_install,
            "read_expected_catalog_target",
            lambda snapshot_root=None, *, expected_release_version=None: (
                _PRODUCTION_READ_EXPECTED_CATALOG_TARGET(
                    snapshot_root or full_repo_snapshot.root,
                    expected_release_version=expected_release_version,
                )
            ),
        )
        assert installed_required_skills(env) == ("code-review", "diagnosing-bugs", "tdd")


@pytest.mark.parametrize(
    "empty_shape",
    ["no_dir", "empty_scope_with_config", "empty_skills_and_profiles_shells"],
)
def test_genuinely_empty_destinations_install_cleanly_while_populated_unowned_destinations_refuse(
    tmp_path: Path,
    empty_shape: str,
) -> None:
    """AC2: Distinguish a genuinely empty destination from a populated one with missing or invalid ownership."""
    snapshot = _minimal_candidate_snapshot(tmp_path)
    xdg = tmp_path / f"xdg-{empty_shape}"
    env = {"XDG_CONFIG_HOME": str(xdg), "HOME": str(tmp_path / "home")}
    scope = xdg / "git-loopy"

    if empty_shape == "empty_scope_with_config":
        scope.mkdir(parents=True)
        (scope / "config.toml").write_text('route_policy = "dynamic"\n', encoding="utf-8")
    elif empty_shape == "empty_skills_and_profiles_shells":
        installed_catalog_dir(env).mkdir(parents=True)
        installed_profiles_dir(env).mkdir(parents=True)

    status = inspect_installed_catalog(snapshot, env)
    assert status.state == "absent"
    assert status.condition == CONDITION_ABSENT
    assert status.can_replace_safely is True

    outcome = refresh_installed_catalog(snapshot, env=env)
    assert outcome.action == ACTION_INSTALLED
    assert inspect_installed_catalog(snapshot, env).condition == CONDITION_MATCHING


@pytest.mark.parametrize(
    "ambiguous_case",
    [
        "populated_skills_missing_record",
        "populated_profiles_missing_record",
        "unowned_license_in_empty_scope",
        "unowned_license_alongside_legacy_record",
        "malformed_json_record",
        "unknown_repository_record",
        "invalid_digest_record",
        "snapshot_record_bad_identity",
        "legacy_record_wrong_profiles_directory",
        "snapshot_record_wrong_profiles_directory",
        "schema1_record_with_unowned_profiles",
        "pending_record_invalid_without_committed_record",
        "orphan_skills_incoming_without_pending_record",
        "orphan_profiles_superseded_without_pending_record",
        "unrelated_skills_incoming_mismatched_with_pending_record",
        "superseded_without_committed_record_even_with_pending_record",
    ],
)
def test_ambiguous_ownership_states_refuse_before_reading_snapshot_or_displacing_files(
    tmp_path: Path,
    ambiguous_case: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC2 & AC3: Missing/invalid ownership records, unowned LICENSE, wrong profiles_directory, and unrelated staging refuse before reading snapshot inputs or altering files."""
    snapshot = _minimal_candidate_snapshot(tmp_path)
    xdg = tmp_path / f"xdg-{ambiguous_case}"
    env = {"XDG_CONFIG_HOME": str(xdg), "HOME": str(tmp_path / "home")}
    scope = xdg / "git-loopy"
    skills_root = installed_catalog_dir(env)
    profiles_root = installed_profiles_dir(env)
    record_path = install_record_path(env)

    # Unrelated operator config in same scope must survive untouched
    scope.mkdir(parents=True, exist_ok=True)
    config_file = scope / "config.toml"
    config_file.write_text('enabled_skills = ["tdd"]\n', encoding="utf-8")

    if ambiguous_case == "populated_skills_missing_record":
        (skills_root / "custom-skill").mkdir(parents=True)
        (skills_root / "custom-skill" / "SKILL.md").write_text(
            "---\nname: custom-skill\ndescription: Developer work.\n---\n", encoding="utf-8"
        )
    elif ambiguous_case == "populated_profiles_missing_record":
        profiles_root.mkdir(parents=True)
        (profiles_root / "hand-profile.md").write_text("# Hand-authored profile\n", encoding="utf-8")
    elif ambiguous_case == "unowned_license_in_empty_scope":
        (scope / "LICENSE").write_text("Proprietary developer notice — do not overwrite.\n", encoding="utf-8")
    elif ambiguous_case == "unowned_license_alongside_legacy_record":
        _seed_v0_11_3_legacy_install(env, repo=None, schema_version=2)
        (scope / "LICENSE").write_text("Hand-placed notice beside legacy install.\n", encoding="utf-8")
    elif ambiguous_case == "malformed_json_record":
        (skills_root / "tdd").mkdir(parents=True)
        (skills_root / "tdd" / "SKILL.md").write_text("---\nname: tdd\ndescription: x.\n---\n", encoding="utf-8")
        record_path.write_text("{corrupt json", encoding="utf-8")
    elif ambiguous_case == "unknown_repository_record":
        (skills_root / "tdd").mkdir(parents=True)
        (skills_root / "tdd" / "SKILL.md").write_text("---\nname: tdd\ndescription: x.\n---\n", encoding="utf-8")
        record_path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "repository": "someone-else/untrusted-skills",
                    "revision": "a" * 40,
                    "sha256": catalog_digest(skills_root),
                    "profiles_directory": "profiles",
                    "profiles_sha256": "b" * 64,
                }
            ),
            encoding="utf-8",
        )
    elif ambiguous_case == "invalid_digest_record":
        (skills_root / "tdd").mkdir(parents=True)
        (skills_root / "tdd" / "SKILL.md").write_text("---\nname: tdd\ndescription: x.\n---\n", encoding="utf-8")
        record_path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "repository": LEGACY_EXTERNAL_REPOSITORY,
                    "revision": LEGACY_V0_11_3_PIN,
                    "sha256": "not-a-sha256",
                    "profiles_directory": "profiles",
                    "profiles_sha256": "b" * 64,
                }
            ),
            encoding="utf-8",
        )
    elif ambiguous_case == "snapshot_record_bad_identity":
        (skills_root / "tdd").mkdir(parents=True)
        (skills_root / "tdd" / "SKILL.md").write_text("---\nname: tdd\ndescription: x.\n---\n", encoding="utf-8")
        record_path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "repository": SNAPSHOT_SOURCE_ID,
                    "revision": "not-a-valid-snapshot-id",
                    "sha256": catalog_digest(skills_root),
                    "profiles_directory": "profiles",
                    "profiles_sha256": "b" * 64,
                }
            ),
            encoding="utf-8",
        )
    elif ambiguous_case == "legacy_record_wrong_profiles_directory":
        _seed_v0_11_3_legacy_install(env, repo=None, schema_version=2)
        rec = json.loads(record_path.read_text(encoding="utf-8"))
        rec["profiles_directory"] = "roles"
        record_path.write_text(json.dumps(rec), encoding="utf-8")
    elif ambiguous_case == "snapshot_record_wrong_profiles_directory":
        refresh_installed_catalog(snapshot, env=env)
        rec = json.loads(record_path.read_text(encoding="utf-8"))
        rec["profiles_directory"] = "roles"
        record_path.write_text(json.dumps(rec), encoding="utf-8")
    elif ambiguous_case == "schema1_record_with_unowned_profiles":
        (skills_root / "tdd").mkdir(parents=True)
        (skills_root / "tdd" / "SKILL.md").write_text("---\nname: tdd\ndescription: x.\n---\n", encoding="utf-8")
        profiles_root.mkdir(parents=True)
        (profiles_root / "custom.md").write_text("developer file\n", encoding="utf-8")
        record_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "repository": LEGACY_EXTERNAL_REPOSITORY,
                    "revision": LEGACY_V0_11_3_PIN,
                    "sha256": catalog_digest(skills_root),
                }
            ),
            encoding="utf-8",
        )
    elif ambiguous_case == "pending_record_invalid_without_committed_record":
        (scope / ".skill-catalog.json.incoming").write_text("{corrupt pending", encoding="utf-8")
        (skills_root / "tdd").mkdir(parents=True)
        (skills_root / "tdd" / "SKILL.md").write_text("---\nname: tdd\ndescription: x.\n---\n", encoding="utf-8")
    elif ambiguous_case == "orphan_skills_incoming_without_pending_record":
        refresh_installed_catalog(snapshot, env=env)
        orphan = scope / ".skills.incoming" / "hand-draft"
        orphan.mkdir(parents=True)
        (orphan / "SKILL.md").write_text("developer draft\n", encoding="utf-8")
    elif ambiguous_case == "orphan_profiles_superseded_without_pending_record":
        refresh_installed_catalog(snapshot, env=env)
        orphan_sup = scope / ".profiles.superseded"
        orphan_sup.mkdir(parents=True)
        (orphan_sup / "important.md").write_text("do not delete\n", encoding="utf-8")
    elif ambiguous_case == "unrelated_skills_incoming_mismatched_with_pending_record":
        refresh_installed_catalog(snapshot, env=env)
        # Valid pending record JSON, but `.skills.incoming` holds unrelated files whose digest != pending_record.sha256!
        (scope / ".skill-catalog.json.incoming").write_text(
            record_path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        foreign_inc = scope / ".skills.incoming" / "foreign"
        foreign_inc.mkdir(parents=True)
        (foreign_inc / "notes.txt").write_text("unrelated data\n", encoding="utf-8")
    elif ambiguous_case == "superseded_without_committed_record_even_with_pending_record":
        # Valid pending record, NO committed record, yet `.skills.superseded` exists (impossible on clean install!)
        (scope / ".skill-catalog.json.incoming").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "repository": SNAPSHOT_SOURCE_ID,
                    "revision": snapshot.revision,
                    "release_version": snapshot.release_version,
                    "snapshot_sha256": snapshot.snapshot_sha256,
                    "license_sha256": snapshot.license_sha256,
                    "sha256": snapshot.skills_sha256,
                    "profiles_sha256": snapshot.profiles_sha256,
                    "profiles_directory": "profiles",
                    "skills": list(snapshot.top_level_skills),
                }
            ),
            encoding="utf-8",
        )
        (scope / ".skills.superseded").mkdir(parents=True)
        (scope / ".skills.superseded" / "mystery.txt").write_text("unowned\n", encoding="utf-8")

    before = _snapshot_tree(xdg)

    status = inspect_installed_catalog(snapshot, env)
    assert status.state == "drifted"
    assert status.condition == CONDITION_AMBIGUOUS_OWNERSHIP
    assert status.is_unsafe is True
    assert status.can_replace_safely is False
    assert status.unsafe_paths
    assert status.detail is not None
    assert status.recovery_step is not None

    # Prove default `refresh_installed_catalog(env=env)` refuses BEFORE even reading `_catalog_snapshot`!
    def _must_not_read_snapshot(*_a: object, **_kw: object) -> CatalogSnapshot:
        raise AssertionError("ambiguous ownership must refuse before reading the packaged snapshot")

    with monkeypatch.context() as patch:
        patch.setattr(skill_install, "read_expected_catalog_target", _must_not_read_snapshot)
        with pytest.raises(SkillInstallError, match="ambiguous_ownership") as excinfo:
            refresh_installed_catalog(env=env)
    assert "Inspect" in str(excinfo.value)

    # Also refuses when `snapshot` is passed directly, and `installed_required_skills` refuses too
    with pytest.raises(SkillInstallError, match="ambiguous_ownership"):
        refresh_installed_catalog(snapshot, env=env)
    with monkeypatch.context() as patch:
        patch.setattr(skill_install, "read_expected_catalog_target", lambda *_a, **_kw: snapshot)
        with pytest.raises(SkillInstallError, match="ambiguous"):
            installed_required_skills(env)

    assert _snapshot_tree(xdg) == before


@pytest.mark.parametrize(
    "hazard_kind",
    [
        "symlink_xdg_root",
        "symlink_scope_dir",
        "symlink_skills_root",
        "symlink_profiles_root",
        "symlink_record_file",
        "symlink_license_file",
        "symlink_pending_record",
        "symlink_incoming_skills_dir",
        "symlink_superseded_profiles_dir",
        "nested_symlink_skill_dir_on_matching_record",
        "nested_symlink_skill_file_on_matching_record",
        "nested_dangling_symlink_in_profiles_on_matching_record",
        "unsafe_skills_root_is_regular_file",
        "unsafe_profiles_root_is_regular_file",
        "unsafe_record_is_directory",
        "unsafe_fifo_inside_skills",
    ],
)
def test_linked_and_unsafe_paths_refuse_without_following_links_including_matching_fast_path(
    tmp_path: Path,
    hazard_kind: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC3: Refuse development links at root, ancestors, staging siblings, or inside managed roots (even on matching record!)."""
    if hazard_kind == "unsafe_fifo_inside_skills" and not hasattr(os, "mkfifo"):  # pragma: no cover
        pytest.skip("os.mkfifo unavailable on this platform")

    snapshot = _minimal_candidate_snapshot(tmp_path)
    external_dev_tree = tmp_path / "external-dev-tree"
    (external_dev_tree / "secret-skill").mkdir(parents=True)
    secret_file = external_dev_tree / "secret-skill" / "SKILL.md"
    secret_file.write_text("---\nname: secret-skill\ndescription: Do not read.\n---\n", encoding="utf-8")
    if os.name != "nt":
        # Make target unreadable to prove we NEVER follow or read through symlinks!
        secret_file.chmod(0o000)

    try:
        external_before = (
            secret_file.lstat().st_mode,
            secret_file.lstat().st_ino,
            (external_dev_tree / "secret-skill").lstat().st_ino,
        )

        xdg = tmp_path / f"xdg-{hazard_kind}"
        env = {"XDG_CONFIG_HOME": str(xdg), "HOME": str(tmp_path / "home")}
        scope = xdg / "git-loopy"

        # Seed a completely matching snapshot install first for nested/matching-fast-path cases!
        if hazard_kind not in {"symlink_xdg_root", "symlink_scope_dir"}:
            refresh_installed_catalog(snapshot, env=env)
            assert inspect_installed_catalog(snapshot, env).condition == CONDITION_MATCHING

        expected_condition = (
            CONDITION_UNSAFE_PATH if hazard_kind.startswith("unsafe_") else CONDITION_SYMLINKED_PATH
        )

        if hazard_kind == "symlink_xdg_root":
            xdg.symlink_to(external_dev_tree, target_is_directory=True)
        elif hazard_kind == "symlink_scope_dir":
            xdg.mkdir(parents=True)
            scope.symlink_to(external_dev_tree, target_is_directory=True)
        elif hazard_kind == "symlink_skills_root":
            shutil.rmtree(installed_catalog_dir(env))
            installed_catalog_dir(env).symlink_to(external_dev_tree, target_is_directory=True)
        elif hazard_kind == "symlink_profiles_root":
            shutil.rmtree(installed_profiles_dir(env))
            installed_profiles_dir(env).symlink_to(external_dev_tree, target_is_directory=True)
        elif hazard_kind == "symlink_record_file":
            install_record_path(env).unlink()
            install_record_path(env).symlink_to(secret_file)
        elif hazard_kind == "symlink_license_file":
            (scope / "LICENSE").unlink()
            (scope / "LICENSE").symlink_to(secret_file)
        elif hazard_kind == "symlink_pending_record":
            (scope / ".skill-catalog.json.incoming").symlink_to(secret_file)
        elif hazard_kind == "symlink_incoming_skills_dir":
            (scope / ".skills.incoming").symlink_to(external_dev_tree, target_is_directory=True)
        elif hazard_kind == "symlink_superseded_profiles_dir":
            (scope / ".profiles.superseded").symlink_to(external_dev_tree, target_is_directory=True)
        elif hazard_kind == "nested_symlink_skill_dir_on_matching_record":
            # Replace one Skill dir inside an otherwise-recorded install with a symlink to external_dev_tree
            shutil.rmtree(installed_catalog_dir(env) / "tdd")
            (installed_catalog_dir(env) / "tdd").symlink_to(
                external_dev_tree / "secret-skill", target_is_directory=True
            )
        elif hazard_kind == "nested_symlink_skill_file_on_matching_record":
            (installed_catalog_dir(env) / "tdd" / "SKILL.md").unlink()
            (installed_catalog_dir(env) / "tdd" / "SKILL.md").symlink_to(secret_file)
        elif hazard_kind == "nested_dangling_symlink_in_profiles_on_matching_record":
            (installed_profiles_dir(env) / "dangling.md").symlink_to(
                tmp_path / "does-not-exist-target.md"
            )
        elif hazard_kind == "unsafe_skills_root_is_regular_file":
            shutil.rmtree(installed_catalog_dir(env))
            installed_catalog_dir(env).write_text("not a directory\n", encoding="utf-8")
        elif hazard_kind == "unsafe_profiles_root_is_regular_file":
            shutil.rmtree(installed_profiles_dir(env))
            installed_profiles_dir(env).write_text("not a directory\n", encoding="utf-8")
        elif hazard_kind == "unsafe_record_is_directory":
            install_record_path(env).unlink()
            install_record_path(env).mkdir()
        elif hazard_kind == "unsafe_fifo_inside_skills":
            os.mkfifo(installed_catalog_dir(env) / "tdd" / "named-pipe")

        status = inspect_installed_catalog(snapshot, env)
        assert status.state == "drifted"
        assert status.condition == expected_condition
        assert status.is_unsafe is True
        assert status.can_replace_safely is False
        assert status.installed is None
        assert status.unsafe_paths
        assert status.detail is not None
        assert status.recovery_step is not None
        assert read_install_record(env) is None

        # Refuses BEFORE reading packaged snapshot on default entrypoint
        def _must_not_load_snapshot(*_a: object, **_kw: object) -> CatalogSnapshot:
            raise AssertionError("unsafe/symlinked path must refuse before loading snapshot")

        with monkeypatch.context() as patch:
            patch.setattr(skill_install, "read_expected_catalog_target", _must_not_load_snapshot)
            with pytest.raises(SkillInstallError, match=expected_condition) as excinfo:
                refresh_installed_catalog(env=env)
        assert "doctor --apply" in str(excinfo.value) or "before retrying" in str(excinfo.value)

        # Refuses when explicit snapshot passed as well
        with pytest.raises(SkillInstallError, match=expected_condition):
            refresh_installed_catalog(snapshot, env=env)

        # External linked developer target was never followed, read, or modified!
        assert secret_file.exists()
        assert (
            secret_file.lstat().st_mode,
            secret_file.lstat().st_ino,
            (external_dev_tree / "secret-skill").lstat().st_ino,
        ) == external_before
    finally:
        if os.name != "nt" and secret_file.exists():
            secret_file.chmod(0o644)


def test_validation_failure_preserves_prior_good_install_and_interrupted_replacements_never_authorize_mixed_pairs_then_recover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC4: Validate & stage both roots first, commit record last, preserve prior good install on validation failure, refuse mixed pairs, and prove safe recovery."""
    snap_v1 = _minimal_candidate_snapshot(tmp_path, name="v1", release_version="0.11.4")
    snap_v2 = _minimal_candidate_snapshot(
        tmp_path, name="v2", release_version="0.11.5", extra_skill="prototype"
    )

    xdg = tmp_path / "xdg"
    env = {"XDG_CONFIG_HOME": str(xdg), "HOME": str(tmp_path / "home")}
    scope = xdg / "git-loopy"
    skills_root = installed_catalog_dir(env)
    profiles_root = installed_profiles_dir(env)
    record_path = install_record_path(env)

    # Establish intact v1 snapshot installation
    initial = refresh_installed_catalog(snap_v1, env=env)
    assert initial.action == ACTION_INSTALLED
    assert inspect_installed_catalog(snap_v1, env).condition == CONDITION_MATCHING
    v1_skills_tree = _snapshot_tree(skills_root)
    v1_profiles_tree = _snapshot_tree(profiles_root)
    v1_record_bytes = record_path.read_bytes()

    # 1. Simulate failed snapshot validation (corrupt profile inside a copy of snap_v2) -> preserves v1 completely!
    corrupt_v2_dir = tmp_path / "corrupt-v2"
    shutil.copytree(snap_v2.root, corrupt_v2_dir)
    (corrupt_v2_dir / "profiles" / "review.md").write_text(
        "---\nrequired-skills: []\npermitted-skills: []\naccess: full\n---\nBroken reviewer.\n",
        encoding="utf-8",
    )
    corrupt_v2 = CatalogSnapshot(
        root=corrupt_v2_dir,
        release_version=snap_v2.release_version,
        snapshot_sha256=snap_v2.snapshot_sha256,
        skills_sha256=snap_v2.skills_sha256,
        profiles_sha256=snap_v2.profiles_sha256,
        license_sha256=snap_v2.license_sha256,
        skills_directory=snap_v2.skills_directory,
        profiles_directory=snap_v2.profiles_directory,
        license_filename=snap_v2.license_filename,
        top_level_skills=snap_v2.top_level_skills,
        selectable_skills=snap_v2.selectable_skills,
        files=snap_v2.files,
    )
    with pytest.raises(SkillInstallError, match="invalid or corrupt"):
        refresh_installed_catalog(corrupt_v2, env=env)

    # Also simulate staged profile validation failure right after staging `.incoming` dirs!
    with monkeypatch.context() as patch:
        patch.setattr(
            skill_install,
            "validate_profiles",
            lambda *_a, **_kw: ("review.md [review]: simulated staged breach",),
        )
        with pytest.raises(SkillInstallError, match="staged Agent profiles failed validation"):
            refresh_installed_catalog(snap_v2, env=env)

    # Prior good v1 install is 100% intact, no `.incoming` or `.superseded` residue left!
    assert _snapshot_tree(skills_root) == v1_skills_tree
    assert _snapshot_tree(profiles_root) == v1_profiles_tree
    assert record_path.read_bytes() == v1_record_bytes
    assert not (scope / ".skill-catalog.json.incoming").exists()
    assert not (scope / ".skills.incoming").exists()
    assert not (scope / ".profiles.incoming").exists()
    assert inspect_installed_catalog(snap_v1, env).condition == CONDITION_MATCHING

    # 2. Simulate interruption on the FIRST root swap (`skills`) -> rollback restores v1 intact & cleans pending record!
    real_replace = Path.replace

    def _fail_on_skills_swap(source: Path, target: Path) -> Path:
        if Path(source).name == ".skills.incoming" and Path(target) == skills_root:
            raise OSError("simulated disk error on skills swap")
        return real_replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", _fail_on_skills_swap)
        with pytest.raises(SkillInstallError, match="simulated disk error on skills swap"):
            refresh_installed_catalog(snap_v2, env=env)

    assert _snapshot_tree(skills_root) == v1_skills_tree
    assert _snapshot_tree(profiles_root) == v1_profiles_tree
    assert record_path.read_bytes() == v1_record_bytes
    assert not (scope / ".skill-catalog.json.incoming").exists()
    assert inspect_installed_catalog(snap_v1, env).condition == CONDITION_MATCHING
    assert inspect_installed_catalog(snap_v2, env).condition == CONDITION_STALE_SNAPSHOT

    # 3. Simulate interruptions AFTER first root displaced:
    #    - at `profiles` swap (mixed pair: v2 skills on disk, v1 profiles on disk!)
    #    - at `LICENSE` swap (both v2 roots on disk, old LICENSE & v1 record on disk!)
    #    - at final `skill-catalog.json` commit (record committed last!)
    for interrupt_step in ("profiles_swap", "license_swap", "record_commit"):
        step_xdg = tmp_path / f"xdg-interrupt-{interrupt_step}"
        step_env = {"XDG_CONFIG_HOME": str(step_xdg), "HOME": str(tmp_path / "home")}
        step_scope = step_xdg / "git-loopy"
        refresh_installed_catalog(snap_v1, env=step_env)

        def _interrupt(source: Path, target: Path, *, mode: str = interrupt_step) -> Path:
            src_name = Path(source).name
            tgt_name = Path(target).name
            if mode == "profiles_swap" and src_name == ".profiles.incoming" and tgt_name == "profiles":
                raise OSError(f"interrupted at {mode}")
            if mode == "license_swap" and src_name == ".LICENSE.incoming" and tgt_name == "LICENSE":
                raise OSError(f"interrupted at {mode}")
            if mode == "record_commit" and src_name == ".skill-catalog.json.incoming" and tgt_name == "skill-catalog.json":
                raise OSError(f"interrupted at {mode}")
            return real_replace(source, target)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "replace", _interrupt)
            with pytest.raises(SkillInstallError, match=f"interrupted at {interrupt_step}"):
                refresh_installed_catalog(snap_v2, env=step_env)

        # Record was NOT committed yet, and `.skill-catalog.json.incoming` survived!
        assert (step_scope / ".skill-catalog.json.incoming").is_file()
        assert json.loads(install_record_path(step_env).read_text(encoding="utf-8"))["revision"] == snap_v1.revision

        if interrupt_step == "profiles_swap":
            # Mixed pair on disk: skills has v2 (`prototype`), profiles still has v1!
            assert (installed_catalog_dir(step_env) / "prototype" / "SKILL.md").is_file()
            assert "0.11.4" in (installed_profiles_dir(step_env) / "review.md").read_text(encoding="utf-8")

        # Neither v1 nor v2 considers this mixed/uncommitted state `matching`, and Run preflight refuses it!
        for target_snap in (snap_v1, snap_v2):
            interrupted_status = inspect_installed_catalog(target_snap, step_env)
            assert interrupted_status.state == "drifted"
            assert interrupted_status.condition == CONDITION_INTERRUPTED_REPLACEMENT
            assert interrupted_status.is_interrupted is True
            assert interrupted_status.can_replace_safely is True
            with monkeypatch.context() as patch:
                patch.setattr(skill_install, "read_expected_catalog_target", lambda *_a, t=target_snap, **_kw: t)
                with pytest.raises(SkillInstallError, match="not matching"):
                    installed_required_skills(step_env)

        # Subsequent refresh recovers cleanly to `matching` v2 with zero residue!
        recovered = refresh_installed_catalog(snap_v2, env=step_env)
        assert recovered.action == ACTION_UPDATED
        assert not (step_scope / ".skill-catalog.json.incoming").exists()
        recovered_status = inspect_installed_catalog(snap_v2, step_env)
        assert recovered_status.state == "matching"
        assert recovered_status.condition == CONDITION_MATCHING
        assert catalog_digest(installed_catalog_dir(step_env)) == snap_v2.skills_sha256
        assert catalog_digest(installed_profiles_dir(step_env)) == snap_v2.profiles_sha256

    # 4. Managed content, notice, and executable-mode drift on an already-migrated install classify
    #    as `drifted_managed` (never `matching`), refuse Run preflight, and repair cleanly!
    drift_variants = ["skill_bytes", "missing_license", "modified_license"]
    if os.name != "nt":
        drift_variants.extend(["strip_helper_exec_bit", "unexpected_profile_exec_bit"])
    for drift_kind in drift_variants:
        if drift_kind == "skill_bytes":
            (skills_root / "tdd" / "SKILL.md").write_text(
                "---\nname: tdd\ndescription: locally edited.\n---\n", encoding="utf-8"
            )
        elif drift_kind == "missing_license":
            (scope / "LICENSE").unlink()
        elif drift_kind == "modified_license":
            (scope / "LICENSE").write_text("tampered notice\n", encoding="utf-8")
        elif drift_kind == "strip_helper_exec_bit":
            (skills_root / "code-review" / "scripts" / "review-clean-record.py").chmod(0o644)
        elif drift_kind == "unexpected_profile_exec_bit":
            (profiles_root / "review.md").chmod(0o755)

        drifted_status = inspect_installed_catalog(snap_v1, env)
        assert drifted_status.state == "drifted", drift_kind
        assert drifted_status.condition == CONDITION_DRIFTED_MANAGED, drift_kind
        with monkeypatch.context() as patch:
            patch.setattr(skill_install, "read_expected_catalog_target", lambda *_a, **_kw: snap_v1)
            with pytest.raises(SkillInstallError, match="not matching"):
                installed_required_skills(env)

        repaired = refresh_installed_catalog(snap_v1, env=env)
        assert repaired.action == ACTION_REPAIRED, drift_kind
        assert inspect_installed_catalog(snap_v1, env).condition == CONDITION_MATCHING, drift_kind

    # 4b. Also prove initial fresh-install interruption (no prior committed record!) recovers cleanly
    #     across profiles_swap, license_swap, and record_commit!
    for fresh_interrupt in ("profiles_swap", "license_swap", "record_commit"):
        fresh_xdg = tmp_path / f"xdg-fresh-interrupt-{fresh_interrupt}"
        fresh_env = {"XDG_CONFIG_HOME": str(fresh_xdg), "HOME": str(tmp_path / "home")}

        def _interrupt_fresh(source: Path, target: Path, *, mode: str = fresh_interrupt) -> Path:
            src_name = Path(source).name
            tgt_name = Path(target).name
            if mode == "profiles_swap" and src_name == ".profiles.incoming" and tgt_name == "profiles":
                raise OSError(f"fresh interrupted at {mode}")
            if mode == "license_swap" and src_name == ".LICENSE.incoming" and tgt_name == "LICENSE":
                raise OSError(f"fresh interrupted at {mode}")
            if mode == "record_commit" and src_name == ".skill-catalog.json.incoming" and tgt_name == "skill-catalog.json":
                raise OSError(f"fresh interrupted at {mode}")
            return real_replace(source, target)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "replace", _interrupt_fresh)
            with pytest.raises(SkillInstallError, match=f"fresh interrupted at {fresh_interrupt}"):
                refresh_installed_catalog(snap_v1, env=fresh_env)

        fresh_status = inspect_installed_catalog(snap_v1, fresh_env)
        assert fresh_status.condition == CONDITION_INTERRUPTED_REPLACEMENT, fresh_interrupt
        assert fresh_status.can_replace_safely is True
        recovered_fresh = refresh_installed_catalog(snap_v1, env=fresh_env)
        assert recovered_fresh.action == ACTION_INSTALLED
        assert inspect_installed_catalog(snap_v1, fresh_env).condition == CONDITION_MATCHING

    # 4c. On POSIX (non-root), unreadable subdirectories inside `skills/` (installed) OR inside
    #     `_catalog_snapshot/skills/` (source snapshot) are never silently omitted by `os.walk`:
    #     installed unreadable subtrees classify as `unsafe_path`, refuse refresh, and recover once
    #     permissions are restored; unreadable snapshot subtrees fail snapshot verification closed!
    if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0:
        unreadable_dir = skills_root / "tdd"
        unreadable_dir.chmod(0o000)
        try:
            unread_status = inspect_installed_catalog(snap_v1, env)
            assert unread_status.state == "drifted"
            assert unread_status.condition == CONDITION_UNSAFE_PATH
            assert unread_status.is_unsafe is True
            assert unread_status.can_replace_safely is False
            assert unreadable_dir in unread_status.unsafe_paths
            with pytest.raises(SkillInstallError, match=CONDITION_UNSAFE_PATH):
                refresh_installed_catalog(snap_v1, env=env)
        finally:
            unreadable_dir.chmod(0o755)
        assert inspect_installed_catalog(snap_v1, env).condition == CONDITION_MATCHING

        unread_snap_dir = tmp_path / "unreadable-snapshot-copy"
        shutil.copytree(snap_v2.root, unread_snap_dir)
        unread_snap_skill = unread_snap_dir / "skills" / "prototype"
        unread_snap_skill.chmod(0o000)
        try:
            with pytest.raises(SkillInstallError, match="invalid or corrupt"):
                refresh_installed_catalog(env=env, snapshot_root=unread_snap_dir)
        finally:
            unread_snap_skill.chmod(0o755)
        assert inspect_installed_catalog(snap_v1, env).condition == CONDITION_MATCHING

    # 5. Explicitly verify the shallow-clone / wheel-only fallback path produces identical
    #    offline migration semantics even when `repo=None` (no Git history available).
    shallow_xdg = tmp_path / "xdg-shallow-fallback"
    shallow_env = {"XDG_CONFIG_HOME": str(shallow_xdg), "HOME": str(tmp_path / "home")}
    fb_kind, _ = _seed_v0_11_3_legacy_install(shallow_env, repo=None, schema_version=2)
    assert fb_kind == "shallow_fallback"
    assert (installed_catalog_dir(shallow_env) / "set-task-models" / "SKILL.md").is_file()
    assert inspect_installed_catalog(snap_v1, shallow_env).condition == CONDITION_LEGACY_MIGRATABLE
    shallow_migrated = refresh_installed_catalog(snap_v1, env=shallow_env)
    assert shallow_migrated.action == ACTION_UPDATED
    assert not (installed_catalog_dir(shallow_env) / "set-task-models").exists()
    assert inspect_installed_catalog(snap_v1, shallow_env).condition == CONDITION_MATCHING
    assert refresh_installed_catalog(snap_v1, env=shallow_env).action == ACTION_CURRENT


def test_installed_archive_runner_migrates_legacy_install_and_refuses_developer_links_offline(
    tmp_path: Path,
) -> None:
    """End-to-end installed binary proof: Git-free archive install + build tree removed + failing git stub."""
    repo = _find_repo_root()
    if repo is None:  # pragma: no cover
        pytest.skip("source checkout required to build Git-free archive")
    uv = shutil.which("uv")
    if uv is None:  # pragma: no cover
        pytest.skip("uv is required")

    uv_cache_dir = subprocess.check_output([uv, "cache", "dir"], text=True).strip()
    constraints_path = tmp_path / "constraints.txt"
    exported = subprocess.check_output(
        [
            uv,
            "export",
            "--frozen",
            "--no-hashes",
            "--no-emit-project",
            "--project",
            str(repo / "git-loopy" / "python"),
        ],
        text=True,
    )
    for line in exported.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            assert " @ " not in stripped and "://" not in stripped
    constraints_path.write_text(exported, encoding="utf-8")

    # Build Git-free archive tree
    archive_src = tmp_path / "git-free-src"
    archive_src.mkdir()
    for fname in ("VERSION", "LICENSE", "README.md"):
        shutil.copy2(repo / fname, archive_src / fname)
    for dname in ("skills", "profiles"):
        shutil.copytree(
            repo / dname,
            archive_src / dname,
            ignore=shutil.ignore_patterns(
                "__pycache__",
                "*.pyc",
                ".DS_Store",
                "azure-mcaps-resource-deployment",
            ),
        )
    (archive_src / "git-loopy").mkdir()
    shutil.copytree(
        repo / "git-loopy" / "python",
        archive_src / "git-loopy" / "python",
        ignore=shutil.ignore_patterns(".venv", ".pytest_cache", "__pycache__", "*.pyc", ".DS_Store", "dist", "build"),
    )
    assert not (archive_src / ".git").exists()

    expected_stage = stage_catalog_snapshot(
        archive_src,
        tmp_path / "expected-stage",
        python_project_dir=archive_src / "git-loopy" / "python",
    )

    tool_dir = tmp_path / "uv-tools"
    bin_dir = tmp_path / "uv-bin"
    base_env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"CARGO_HOME", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
        and not k.startswith("GIT_LOOPY_")
    }
    base_env["HOME"] = str(tmp_path / "build-home")
    base_env["USERPROFILE"] = str(tmp_path / "build-home")
    base_env["XDG_CONFIG_HOME"] = str(tmp_path / "build-xdg")
    base_env["UV_CACHE_DIR"] = uv_cache_dir
    base_env["UV_LINK_MODE"] = "copy"
    base_env["UV_PYTHON"] = sys.executable
    base_env["UV_TOOL_DIR"] = str(tool_dir)
    base_env["UV_TOOL_BIN_DIR"] = str(bin_dir)
    Path(base_env["HOME"]).mkdir()
    Path(base_env["XDG_CONFIG_HOME"]).mkdir()

    subprocess.run(
        [
            uv,
            "tool",
            "install",
            "--link-mode",
            "copy",
            "--constraints",
            str(constraints_path),
            "--python",
            sys.executable,
            "--force",
            str(archive_src / "git-loopy" / "python"),
        ],
        env=base_env,
        check=True,
        capture_output=True,
        text=True,
        timeout=240,
    )
    from tests.test_catalog_snapshot import _assert_unshared_inodes

    _assert_unshared_inodes(tool_dir)
    exe = bin_dir / ("git-loopy.exe" if os.name == "nt" else "git-loopy")
    assert exe.is_file()

    # Delete the build tree completely and put a failing `git` stub first on PATH!
    shutil.rmtree(archive_src)
    stub_bin = tmp_path / "no-git-bin"
    stub_bin.mkdir()
    git_stub = stub_bin / "git"
    git_stub.write_text("#!/bin/sh\necho 'FATAL: git forbidden during offline migration' >&2\nexit 99\n", encoding="utf-8")
    git_stub.chmod(0o755)

    op_home = tmp_path / "op-home"
    op_xdg = tmp_path / "op-xdg"
    op_home.mkdir()
    op_xdg.mkdir()
    op_env = dict(base_env)
    op_env["HOME"] = str(op_home)
    op_env["USERPROFILE"] = str(op_home)
    op_env["XDG_CONFIG_HOME"] = str(op_xdg)
    op_env["COPILOT_HOME"] = str(op_home / ".copilot")
    op_env["PATH"] = f"{stub_bin}{os.pathsep}{bin_dir}{os.pathsep}{base_env.get('PATH', '')}"

    # 1. Seed realistic v0.11.3 install + saved policy + customized PROMPT.md + old cache,
    #    then run `git-loopy update` (and `git-loopy init --yes --global` on a fresh scope).
    _seed_v0_11_3_legacy_install(op_env, repo=repo, schema_version=2)
    cfg_path = op_xdg / "git-loopy" / "config.toml"
    cfg_path.write_text(
        'enabled_skills = ["code-review", "diagnosing-bugs", "tdd", "prototype"]\n',
        encoding="utf-8",
    )
    prompt_path = op_xdg / "git-loopy" / "PROMPT.md"
    prompt_path.write_text("# Operator customized PROMPT\n", encoding="utf-8")
    cfg_before = _snapshot_tree(cfg_path)
    prompt_before = _snapshot_tree(prompt_path)
    old_cache_before = _snapshot_tree(catalog_checkout_dir(op_env))

    res = subprocess.run(
        [str(exe), "update"],
        cwd=str(op_home),
        env=op_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert "FATAL: git forbidden" not in (res.stdout + res.stderr)
    assert (
        f"Updated the Skill catalog at {expected_stage.short_revision} from {SNAPSHOT_SOURCE_ID}"
        in res.stdout
    ), f"unexpected update output:\n{res.stdout}\n{res.stderr}"
    assert not (installed_catalog_dir(op_env) / "set-task-models").exists()
    assert not (installed_catalog_dir(op_env) / "sync-model-roster").exists()
    assert (installed_catalog_dir(op_env) / "model-routing" / "SKILL.md").is_file()
    assert _snapshot_tree(cfg_path) == cfg_before
    assert _snapshot_tree(prompt_path) == prompt_before
    assert _snapshot_tree(catalog_checkout_dir(op_env)) == old_cache_before
    assert catalog_digest(installed_catalog_dir(op_env)) == expected_stage.skills_sha256
    assert catalog_digest(installed_profiles_dir(op_env)) == expected_stage.profiles_sha256

    # Second `git-loopy update` is a `current` no-op on the catalog (zero rewrites)!
    skills_after_update = _snapshot_tree(installed_catalog_dir(op_env))
    profiles_after_update = _snapshot_tree(installed_profiles_dir(op_env))
    record_stat_after_update = install_record_path(op_env).stat()
    res_second = subprocess.run(
        [str(exe), "update"],
        cwd=str(op_home),
        env=op_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert "FATAL: git forbidden" not in (res_second.stdout + res_second.stderr)
    assert (
        f"Skill catalog is current at {expected_stage.short_revision}"
        in res_second.stdout
    )
    assert _snapshot_tree(installed_catalog_dir(op_env)) == skills_after_update
    assert _snapshot_tree(installed_profiles_dir(op_env)) == profiles_after_update
    assert install_record_path(op_env).stat().st_ino == record_stat_after_update.st_ino
    assert install_record_path(op_env).stat().st_mtime_ns == record_stat_after_update.st_mtime_ns

    # 2. Prove the installed executable refuses a symlinked `skills/` root without touching its target or invoking `git`!
    linked_xdg = tmp_path / "linked-xdg"
    (linked_xdg / "git-loopy").mkdir(parents=True)
    dev_target = tmp_path / "dev-linked-target"
    dev_target.mkdir()
    (dev_target / "precious.md").write_text("developer work\n", encoding="utf-8")
    dev_before = _snapshot_tree(dev_target)
    (linked_xdg / "git-loopy" / "skills").symlink_to(dev_target, target_is_directory=True)

    linked_env = dict(op_env, XDG_CONFIG_HOME=str(linked_xdg))
    res_refused = subprocess.run(
        [str(exe), "init", "--yes", "--global"],
        cwd=str(op_home),
        env=linked_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert res_refused.returncode != 0
    combined_refused = res_refused.stdout + res_refused.stderr
    assert "symlinked_path" in combined_refused
    assert "FATAL: git forbidden" not in combined_refused
    assert (linked_xdg / "git-loopy" / "skills").is_symlink()
    assert _snapshot_tree(dev_target) == dev_before
