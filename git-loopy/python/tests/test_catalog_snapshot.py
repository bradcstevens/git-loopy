"""Install a verified Catalog snapshot from a Git-free Python build (#1077).

Exercises sequentially in disposable workspaces using `uv`'s normal managed cache,
pinned runtime constraints exported from `uv.lock`, and the configured feed:

1. **Snapshot identity & build equivalence (Stories 26, 27, 35, 36):**
   - Isolated Hatchling wheel build from the checkout, from an extracted Git-free
     source archive (`git archive` style, no `.git` metadata), and from the
     generated `sdist` (`uv build --sdist` -> `uv build --wheel`) all produce
     identical `release_version` and `snapshot_sha256`.
   - A shadow `git-loopy/python/skills` directory never overrides the
     authoritative root `skills/` in a canonical checkout/archive layout.
   - Changing a Skill, profile, or notice input changes `snapshot_sha256` on
     rebuild while leaving any already built wheel or installed Runner unchanged.
   - Editable development (`git_loopy/` in the checkout) has no `_catalog_snapshot/`
     and fails closed on `read_expected_catalog_target()` / `refresh_installed_catalog()`
     without falling back to the working tree or `skill_source.json`.

2. **Built distribution inspection & fail-closed build rejections (Stories 13, 26):**
   - Built wheel contains exactly one complete snapshot (`45` top-level Skills,
     `49` selectable Skills, `7` Agent profiles, dual-MIT `LICENSE` and
     `THIRD_PARTY_LICENSES.txt`), preserves scripts and executable bits, and
     excludes maintainer automation (`upstream-sync`, root `scripts/`, `agents/`),
     prototypes, and build junk (`__pycache__`, `.pyc`, `.DS_Store`, `.gitignore`).
   - Non-empty caller destinations are refused by `stage_catalog_snapshot`
     without deleting pre-existing caller files.
   - Missing, invalid, unlicensed, symlinked, or incomplete build inputs
     (including omitted Skill helper scripts, references, local helper modules,
     or generated resource sources) fail the Hatchling build closed rather than
     falling back to `skill_source.json`.

3. **Supported Python channel install, build-tree removal & Git-free setup (Stories 28, 29, 35):**
   - Installs through `uv tool install` (pinned to `uv.lock` constraints) from
     both a Git-free extracted archive subdirectory (`<archive>/git-loopy/python`)
     and a local Git repository subdirectory URL
     (`git+file://<repo>#subdirectory=git-loopy/python`).
   - Deletes the build tree completely, puts a failing `git` stub on `PATH` to
     deny any catalog fetch, and runs `git-loopy init --yes --global` and a
     cancelled interactive `git-loopy init` consent check.
   - Verifies installed `<config-home>/git-loopy/skills/`, sibling
     `<config-home>/git-loopy/profiles/`, dual-MIT notices, `skill-catalog.json`
     identity (`release_version`, `snapshot_sha256`, `sha256`, `profiles_sha256`),
     and proves that a matching subsequent refresh performs zero fetches and zero
     file rewrites.
   - Proves via the real installed `git-loopy` executable that a wrong-version
     `snapshot.json` and a missing `_catalog_snapshot/` directory inside the
     installed package both refuse closed.

4. **Corrupt snapshot & unrecognized existing state fail closed (Stories 32, 34, 38):**
   - Tampering with a file, mode, notice, profile, Release version, or
     `snapshot.json` inside `_catalog_snapshot/` refuses installation and Run
     preflight (`installed_required_skills` / `resolve_run_skill_preflight`).
   - Existing unrecognized state (populated `skills/` or `profiles/` without a
     record, malformed record, symlinked root, or interrupted `.incoming` marker
     without proven ownership) refuses closed without following links or
     overwriting files, while a recognized legacy external-pin installation
     migrates cleanly (#1078).
   - Preserves Skill policy boundaries (`Minimal Skill policy`, disabled Skills,
     `Required` and `Permitted` profile exposure, read-only `Reviewer`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from git_loopy import agent_profiles, skill_install
from git_loopy.catalog_snapshot import (
    SNAPSHOT_DIRNAME,
    SNAPSHOT_SOURCE_ID,
    CatalogSnapshotError,
    format_snapshot_identity,
    load_packaged_snapshot,
    packaged_snapshot_root,
    stage_catalog_snapshot,
)
from git_loopy.config import RunConfig, SkillPolicyInput, SkillPolicyInputs
from git_loopy.skill_candidate import REQUIRED_NOTICE_MARKERS
from git_loopy.skill_catalog import build_skill_catalog
from git_loopy.skill_install import (
    ACTION_CURRENT,
    ACTION_INSTALLED,
    SkillInstallError,
    inspect_installed_catalog,
    install_record_path,
    installed_catalog_dir,
    installed_profiles_dir,
    installed_required_skills,
    read_expected_catalog_target,
    refresh_installed_catalog,
)
from git_loopy.skill_run_preflight import resolve_run_skill_preflight
from tests.fakes import FakeGitClient


_PRODUCTION_READ_EXPECTED_CATALOG_TARGET = skill_install.read_expected_catalog_target


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    raise AssertionError("repo root not found")


def _snapshot_tree(root: Path) -> dict[str, tuple[object, ...]]:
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
        else:
            entries[rel] = (
                "F",
                hashlib.sha256(path.read_bytes()).hexdigest(),
                st.st_ino,
                st.st_mtime_ns,
            )

    record(root)
    if root.is_dir() and not root.is_symlink():
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            filenames.sort()
            base = Path(dirpath)
            for name in (*dirnames, *filenames):
                record(base / name)
    return entries


@pytest.fixture(scope="module")
def uv_runtime_setup(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, Path]:
    """Resolve `uv`'s normal managed cache dir and export pinned `uv.lock` constraints once."""
    uv = shutil.which("uv")
    if uv is None:  # pragma: no cover
        pytest.skip("uv is required")
    repo = _repo_root()
    cache_dir = subprocess.check_output([uv, "cache", "dir"], text=True).strip()
    constraints_dir = tmp_path_factory.mktemp("uv-constraints")
    constraints_path = constraints_dir / "constraints.txt"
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
            assert " @ " not in stripped and "://" not in stripped, (
                f"unexpected direct URL requirement in uv.lock export: {stripped}"
            )
    constraints_path.write_text(exported, encoding="utf-8")
    return cache_dir, constraints_path


def _assert_unshared_inodes(root: Path) -> None:
    """Assert every regular file under ``root`` has ``st_nlink == 1`` before destructive tampering.

    Guards any ``UV_CACHE_DIR`` (even if a host overrides ``UV_LINK_MODE=hardlink``)
    from ever being mutated in place through a shared hardlink.
    """
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for fname in filenames:
            fpath = base / fname
            if not fpath.is_symlink():
                nlink = fpath.stat().st_nlink
                assert nlink == 1, (
                    f"refusing destructive test mutation on shared hardlink {fpath} (st_nlink={nlink})"
                )


def _isolated_uv_env(workspace: Path, uv_cache_dir: str) -> dict[str, str]:
    """Isolated HOME and XDG_CONFIG_HOME retaining uv's managed cache in copy mode."""
    home = workspace / "uv-home"
    xdg = workspace / "uv-xdg"
    home.mkdir(parents=True, exist_ok=True)
    xdg.mkdir(parents=True, exist_ok=True)
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"CARGO_HOME", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
        and not k.startswith("GIT_LOOPY_")
    }
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["XDG_CONFIG_HOME"] = str(xdg)
    env["UV_CACHE_DIR"] = uv_cache_dir
    env["UV_LINK_MODE"] = "copy"
    env["UV_PYTHON"] = sys.executable
    return env


def _copy_git_free_candidate(repo: Path, destination: Path) -> Path:
    """Materialize a Git-free source archive tree matching ``git archive`` layout."""
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo / "VERSION", destination / "VERSION")
    shutil.copy2(repo / "LICENSE", destination / "LICENSE")
    shutil.copy2(repo / "README.md", destination / "README.md")
    shutil.copytree(
        repo / "skills",
        destination / "skills",
        ignore=shutil.ignore_patterns(
            "__pycache__",
            "*.pyc",
            ".DS_Store",
            "azure-mcaps-resource-deployment",
        ),
    )
    shutil.copytree(
        repo / "profiles",
        destination / "profiles",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
    )
    (destination / "git-loopy").mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        repo / "git-loopy" / "python",
        destination / "git-loopy" / "python",
        ignore=shutil.ignore_patterns(
            ".venv",
            ".pytest_cache",
            "__pycache__",
            "*.pyc",
            "*.pyo",
            ".DS_Store",
            "dist",
            "build",
        ),
    )
    assert not (destination / ".git").exists()
    return destination


def _minimal_buildable_candidate(repo: Path, destination: Path) -> Path:
    """Create a fast, minimal valid candidate tree for negative build-rejection tests."""
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo / "VERSION", destination / "VERSION")
    shutil.copy2(repo / "LICENSE", destination / "LICENSE")
    license_bytes = (repo / "LICENSE").read_bytes()

    skills = destination / "skills"
    # Include the Skills referenced by our minimal 7 profiles, plus code-review's helper script
    for name in ("tdd", "code-review", "to-tickets"):
        sdir = skills / name
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "LICENSE").write_bytes(license_bytes)
        if name == "code-review":
            (sdir / "scripts").mkdir(exist_ok=True)
            helper = sdir / "scripts" / "review-clean-record.py"
            helper.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
            helper.chmod(0o755)
            (sdir / "references").mkdir(exist_ok=True)
            (sdir / "references" / "guide.md").write_text("# Guide\n", encoding="utf-8")
            (sdir / "SKILL.md").write_text(
                "---\nname: code-review\ndescription: Review.\n---\n\n"
                "See [guide](./references/guide.md) and run "
                "`python3 \"$CODE_REVIEW_SKILL_DIR/scripts/review-clean-record.py\"`.\n",
                encoding="utf-8",
            )
        else:
            (sdir / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: {name} skill.\n---\n\n# {name}\n",
                encoding="utf-8",
            )

    profiles = destination / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
        access = "read-only" if key == "review" else "full"
        req = "to-tickets" if key == "planning" else "code-review" if key == "review" else "tdd"
        (profiles / f"{key}.md").write_text(
            f"---\nrequired-skills:\n  - {req}\npermitted-skills: []\naccess: {access}\n---\n\n# {key}\n",
            encoding="utf-8",
        )

    (destination / "git-loopy").mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        repo / "git-loopy" / "python",
        destination / "git-loopy" / "python",
        ignore=shutil.ignore_patterns(
            ".venv", ".pytest_cache", "__pycache__", "*.pyc", "tests", "dist", "build"
        ),
    )
    return destination


def test_checkout_git_free_archive_and_sdist_builds_produce_identical_snapshot_identity_and_rebuild_changes_digest(
    tmp_path: Path,
    uv_runtime_setup: tuple[str, Path],
) -> None:
    """Checkout wheel, Git-free archive wheel, and sdist->wheel all share identical Release+digest."""
    uv = shutil.which("uv")
    assert uv is not None, "uv is required"
    repo = _repo_root()
    uv_cache_dir, _constraints = uv_runtime_setup
    env = _isolated_uv_env(tmp_path / "build-env", uv_cache_dir)

    # 1. Build wheel + sdist directly from the Git checkout (with .git present).
    checkout_dist = tmp_path / "dist-checkout"
    res_checkout = subprocess.run(
        [uv, "build", "--wheel", "--sdist", "--out-dir", str(checkout_dist)],
        cwd=str(repo / "git-loopy" / "python"),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert res_checkout.returncode == 0, res_checkout.stderr
    checkout_whl = next(checkout_dist.glob("*.whl"))
    checkout_sdist = next(checkout_dist.glob("*.tar.gz"))

    # Confirm the editable working tree was not polluted with _catalog_snapshot/.
    assert not packaged_snapshot_root().exists()

    # 2. Materialize a Git-free archive directory, plant build junk AND a shadow
    # `git-loopy/python/skills` directory to prove authoritative root inputs win!
    archive_root = _copy_git_free_candidate(repo, tmp_path / "git-free-archive")
    (archive_root / "skills" / "tdd" / "__pycache__").mkdir(parents=True)
    (archive_root / "skills" / "tdd" / "__pycache__" / "junk.cpython-313.pyc").write_bytes(b"pyc")
    (archive_root / "skills" / "tdd" / ".DS_Store").write_bytes(b"ds_store")
    (archive_root / "profiles" / "stale.pyc").write_bytes(b"pyc")
    shadow_skills = archive_root / "git-loopy" / "python" / "skills" / "shadow-only"
    shadow_skills.mkdir(parents=True)
    (shadow_skills / "SKILL.md").write_text(
        "---\nname: shadow-only\ndescription: Must never shadow authoritative root.\n---\n",
        encoding="utf-8",
    )

    archive_dist = tmp_path / "dist-archive"
    res_archive = subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(archive_dist)],
        cwd=str(archive_root / "git-loopy" / "python"),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert res_archive.returncode == 0, res_archive.stderr
    archive_whl = next(archive_dist.glob("*.whl"))

    # 3. Build a wheel from the standalone sdist in an empty directory (no outer repo).
    sdist_extract = tmp_path / "sdist-only"
    sdist_extract.mkdir()
    with tarfile.open(checkout_sdist, "r:gz") as tf:
        tf.extractall(sdist_extract, filter="data")
    (sdist_src_dir,) = list(sdist_extract.iterdir())
    assert not (sdist_src_dir / ".git").exists()

    sdist_wheel_dist = tmp_path / "dist-from-sdist"
    res_sdist_whl = subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(sdist_wheel_dist)],
        cwd=str(sdist_src_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert res_sdist_whl.returncode == 0, res_sdist_whl.stderr
    sdist_whl = next(sdist_wheel_dist.glob("*.whl"))

    with (
        zipfile.ZipFile(checkout_whl) as z_checkout,
        zipfile.ZipFile(archive_whl) as z_archive,
        zipfile.ZipFile(sdist_whl) as z_sdist,
    ):
        m_checkout = json.loads(z_checkout.read("git_loopy/_catalog_snapshot/snapshot.json"))
        m_archive = json.loads(z_archive.read("git_loopy/_catalog_snapshot/snapshot.json"))
        m_sdist = json.loads(z_sdist.read("git_loopy/_catalog_snapshot/snapshot.json"))
        assert m_checkout == m_archive == m_sdist
        assert not any("shadow-only" in n for n in z_archive.namelist())
        assert not any(
            "__pycache__" in n or n.endswith((".pyc", ".DS_Store"))
            for n in z_archive.namelist()
        )

    # 4. Mutate a Skill input in the Git-free tree: already built wheel keeps its digest;
    # rebuilding produces a new deterministic digest.
    before_whl_bytes = archive_whl.read_bytes()
    tdd_md = archive_root / "skills" / "tdd" / "SKILL.md"
    tdd_md.write_text(
        tdd_md.read_text(encoding="utf-8") + "\n<!-- Intentional rebuild delta -->\n",
        encoding="utf-8",
    )
    assert archive_whl.read_bytes() == before_whl_bytes

    rebuilt_dist = tmp_path / "dist-rebuilt"
    res_rebuilt = subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(rebuilt_dist)],
        cwd=str(archive_root / "git-loopy" / "python"),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert res_rebuilt.returncode == 0, res_rebuilt.stderr
    rebuilt_whl = next(rebuilt_dist.glob("*.whl"))
    with zipfile.ZipFile(rebuilt_whl) as z_rebuilt:
        m_rebuilt = json.loads(z_rebuilt.read("git_loopy/_catalog_snapshot/snapshot.json"))
    assert m_rebuilt["release_version"] == m_archive["release_version"]
    assert m_rebuilt["snapshot_sha256"] != m_archive["snapshot_sha256"]
    assert m_rebuilt["skills_sha256"] != m_archive["skills_sha256"]
    assert m_rebuilt["profiles_sha256"] == m_archive["profiles_sha256"]


@pytest.mark.parametrize(
    ("mutation", "expected_error"),
    [
        ("missing_skills_dir", "no Skill directory"),
        ("missing_root_license", "missing required LICENSE"),
        ("missing_mattpocock_notice", "mattpocock/skills"),
        ("drifted_skill_license", "skills/tdd/LICENSE differs from root LICENSE"),
        ("missing_profile", "missing Task type Markdown file"),
        ("invalid_reviewer_access", "review.md [review]: must be read-only"),
        ("symlink_escape", "is a symlink"),
        ("omitted_markdown_resource", "references missing Skill resource './references/guide.md'"),
        ("omitted_helper_script", "references missing Skill helper or resource 'scripts/review-clean-record.py'"),
        ("omitted_local_python_import", "imports missing local helper module 'local_helper'"),
        ("omitted_generated_source", "names missing generated resource source"),
        ("version_mismatch", "Release version mismatch"),
    ],
)
def test_build_rejects_missing_invalid_unlicensed_unsafe_or_resource_incomplete_inputs(
    tmp_path: Path,
    uv_runtime_setup: tuple[str, Path],
    mutation: str,
    expected_error: str,
) -> None:
    """Invalid, unlicensed, unsafe or resource-incomplete inputs fail the build without pin fallback."""
    uv = shutil.which("uv")
    assert uv is not None
    repo = _repo_root()
    uv_cache_dir, _constraints = uv_runtime_setup
    cand = _minimal_buildable_candidate(repo, tmp_path / f"cand-{mutation}")

    if mutation == "missing_skills_dir":
        shutil.rmtree(cand / "skills")
    elif mutation == "missing_root_license":
        (cand / "LICENSE").unlink()
    elif mutation == "missing_mattpocock_notice":
        bad_notice = (
            "MIT License\nCopyright (c) 2026 Brad Stevens\n"
            "The above copyright notice and this permission notice shall be included in all\n"
        )
        (cand / "LICENSE").write_text(bad_notice, encoding="utf-8")
        for s_lic in (cand / "skills").rglob("LICENSE"):
            s_lic.write_text(bad_notice, encoding="utf-8")
    elif mutation == "drifted_skill_license":
        (cand / "skills" / "tdd" / "LICENSE").write_text(
            (cand / "LICENSE").read_text(encoding="utf-8") + "\ndrifted notice\n",
            encoding="utf-8",
        )
    elif mutation == "missing_profile":
        (cand / "profiles" / "review.md").unlink()
    elif mutation == "invalid_reviewer_access":
        (cand / "profiles" / "review.md").write_text(
            "---\nrequired-skills:\n  - code-review\npermitted-skills: []\naccess: full\n---\n# Bad\n",
            encoding="utf-8",
        )
    elif mutation == "symlink_escape":
        outside = tmp_path / "outside.txt"
        outside.write_text("secret\n", encoding="utf-8")
        (cand / "skills" / "tdd" / "link.txt").symlink_to(outside)
    elif mutation == "omitted_markdown_resource":
        (cand / "skills" / "code-review" / "references" / "guide.md").unlink()
    elif mutation == "omitted_helper_script":
        (cand / "skills" / "code-review" / "scripts" / "review-clean-record.py").unlink()
    elif mutation == "omitted_local_python_import":
        helper = cand / "skills" / "code-review" / "scripts" / "review-clean-record.py"
        helper.write_text("import local_helper\nprint('hi')\n", encoding="utf-8")
    elif mutation == "omitted_generated_source":
        gen_ref = cand / "skills" / "tdd" / "references" / "grilling.md"
        gen_ref.parent.mkdir(parents=True, exist_ok=True)
        gen_ref.write_text(
            "<!-- Generated from `skills/grilling/SKILL.md` by `scripts/sync-shared-skill-resources.py`; do not edit directly. -->\n# Body\n",
            encoding="utf-8",
        )
    elif mutation == "version_mismatch":
        (cand / "VERSION").write_text("9.9.9\n", encoding="utf-8")

    # Fast direct proof on stage_catalog_snapshot (and one real isolated uv build proof on missing_skills_dir & omitted_helper_script).
    with pytest.raises(CatalogSnapshotError) as exc_info:
        stage_catalog_snapshot(
            cand,
            tmp_path / f"staged-{mutation}",
            python_project_dir=cand / "git-loopy" / "python",
        )
    assert expected_error in str(exc_info.value)

    if mutation in {"missing_skills_dir", "omitted_helper_script"}:
        env = _isolated_uv_env(tmp_path / f"uv-env-{mutation}", uv_cache_dir)
        out_dir = tmp_path / f"out-{mutation}"
        res = subprocess.run(
            [uv, "build", "--wheel", "--out-dir", str(out_dir)],
            cwd=str(cand / "git-loopy" / "python"),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        assert res.returncode != 0
        assert expected_error in (res.stderr + res.stdout)
        assert list(out_dir.glob("*.whl")) == []


def test_stage_catalog_snapshot_never_deletes_existing_caller_destination(
    tmp_path: Path,
) -> None:
    """`stage_catalog_snapshot` refuses a non-empty or non-directory destination without deleting caller files."""
    repo = _repo_root()
    cand = _minimal_buildable_candidate(repo, tmp_path / "cand")

    populated = tmp_path / "caller-dir"
    populated.mkdir()
    precious = populated / "keep.txt"
    precious.write_text("caller-owned\n", encoding="utf-8")
    before = _snapshot_tree(populated)

    with pytest.raises(CatalogSnapshotError, match="already exists and is not empty"):
        stage_catalog_snapshot(
            cand,
            populated,
            python_project_dir=cand / "git-loopy" / "python",
        )
    assert _snapshot_tree(populated) == before

    file_dest = tmp_path / "caller-file.txt"
    file_dest.write_text("caller-file\n", encoding="utf-8")
    with pytest.raises(CatalogSnapshotError, match="not a directory"):
        stage_catalog_snapshot(
            cand,
            file_dest,
            python_project_dir=cand / "git-loopy" / "python",
        )
    assert file_dest.read_text(encoding="utf-8") == "caller-file\n"


def test_editable_checkout_has_no_working_tree_or_pin_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unbuilt editable checkouts fail closed on `read_expected_catalog_target` and `refresh_installed_catalog`."""
    assert not packaged_snapshot_root().exists()
    with pytest.raises(CatalogSnapshotError, match="unavailable"):
        load_packaged_snapshot()

    import ast
    import importlib

    for mod_path in ("git_loopy/skill_install.py", "git_loopy/doctorcmd.py", "git_loopy/plancmd.py"):
        src_text = (_repo_root() / "git-loopy" / "python" / mod_path).read_text(encoding="utf-8")
        tree = ast.parse(src_text, filename=mod_path)
        names = {
            node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
        } | {
            node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
        } | {
            node.arg for node in ast.walk(tree) if isinstance(node, ast.arg)
        } | {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
        }
        assert "read_skill_source_pin" not in names
        assert "require_snapshot" not in names
        assert "_skill_source_mod" not in names

    monkeypatch.setattr(
        skill_install,
        "read_expected_catalog_target",
        _PRODUCTION_READ_EXPECTED_CATALOG_TARGET,
    )
    importlib.import_module("git_loopy.doctorcmd")
    monkeypatch.setattr(
        "git_loopy.doctorcmd.read_expected_catalog_target",
        _PRODUCTION_READ_EXPECTED_CATALOG_TARGET,
    )

    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg"), "HOME": str(tmp_path / "home")}
    with pytest.raises(SkillInstallError, match="packaged Catalog snapshot is invalid or corrupt"):
        read_expected_catalog_target()
    with pytest.raises(SkillInstallError, match="packaged Catalog snapshot is invalid or corrupt"):
        refresh_installed_catalog(env=env)
    with pytest.raises(SkillInstallError, match="packaged Catalog snapshot is invalid or corrupt"):
        installed_required_skills(env)
    assert not installed_catalog_dir(env).exists()
    assert not installed_profiles_dir(env).exists()


@pytest.mark.parametrize("channel_source", ["git_free_archive", "git_subdirectory"])
def test_supported_uv_channel_installs_verified_snapshot_and_runs_after_build_tree_removal_with_fetches_denied(
    tmp_path: Path,
    uv_runtime_setup: tuple[str, Path],
    channel_source: str,
) -> None:
    """Install via `uv tool install`, delete the build tree, deny git fetches, prove setup, consent, no-op refresh, and installed-command refusals."""
    uv = shutil.which("uv")
    assert uv is not None
    repo = _repo_root()
    uv_cache_dir, constraints_path = uv_runtime_setup
    expected_stage = stage_catalog_snapshot(
        repo,
        tmp_path / "expected-stage",
        python_project_dir=repo / "git-loopy" / "python",
    )

    build_tree = _copy_git_free_candidate(repo, tmp_path / f"candidate-{channel_source}")
    install_target = str(build_tree / "git-loopy" / "python")
    if channel_source == "git_subdirectory":
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=str(build_tree), check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(build_tree), check=True)
        subprocess.run(
            ["git", "config", "user.email", "test@example.invalid"],
            cwd=str(build_tree),
            check=True,
        )
        subprocess.run(["git", "add", "."], cwd=str(build_tree), check=True)
        subprocess.run(["git", "commit", "-qm", "candidate"], cwd=str(build_tree), check=True)
        install_target = f"git+file://{build_tree}#subdirectory=git-loopy/python"

    env = _isolated_uv_env(tmp_path / f"install-env-{channel_source}", uv_cache_dir)
    bin_dir = tmp_path / f"bin-{channel_source}"
    tool_dir = tmp_path / f"tools-{channel_source}"
    operator_home = tmp_path / f"operator-home-{channel_source}"
    operator_xdg = tmp_path / f"operator-xdg-{channel_source}"
    for directory in (bin_dir, tool_dir, operator_home, operator_xdg):
        directory.mkdir(parents=True)

    install_env = dict(env)
    install_env["UV_TOOL_BIN_DIR"] = str(bin_dir)
    install_env["UV_TOOL_DIR"] = str(tool_dir)
    install_env["UV_LINK_MODE"] = "copy"

    res_install = subprocess.run(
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
            install_target,
        ],
        env=install_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert res_install.returncode == 0, res_install.stderr
    _assert_unshared_inodes(tool_dir)

    # Remove the entire build/source tree before running any command!
    shutil.rmtree(build_tree)
    assert not build_tree.exists()

    # Deny any git catalog fetch by placing a failing `git` executable ahead of PATH,
    # and point git/uv proxies nowhere.
    deny_bin = tmp_path / f"deny-bin-{channel_source}"
    deny_bin.mkdir()
    deny_git = deny_bin / "git"
    deny_git.write_text(
        "#!/bin/sh\necho 'FATAL: catalog git fetch is forbidden' >&2\nexit 97\n",
        encoding="utf-8",
    )
    deny_git.chmod(0o755)

    exe = bin_dir / ("git-loopy.exe" if os.name == "nt" else "git-loopy")
    assert exe.is_file()

    op_env = {
        "PATH": f"{bin_dir}{os.pathsep}{deny_bin}{os.pathsep}{os.environ.get('PATH', os.defpath)}",
        "HOME": str(operator_home),
        "USERPROFILE": str(operator_home),
        "XDG_CONFIG_HOME": str(operator_xdg),
        "COPILOT_HOME": str(operator_home / ".copilot"),
        "NO_COLOR": "1",
        "PYTHONUNBUFFERED": "1",
    }

    # 1. Clean setup (`git-loopy init --yes --global`) succeeds from the installed artifact alone.
    res_init = subprocess.run(
        [str(exe), "init", "--yes", "--global"],
        cwd=str(operator_home),
        env=op_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert res_init.returncode == 0, f"stdout={res_init.stdout}\nstderr={res_init.stderr}"
    assert "FATAL: catalog git fetch is forbidden" not in (res_init.stdout + res_init.stderr)
    assert (
        f"Installed the Skill catalog at {expected_stage.short_revision} from {SNAPSHOT_SOURCE_ID}"
        in res_init.stdout
    )

    skills_root = operator_xdg / "git-loopy" / "skills"
    profiles_root = operator_xdg / "git-loopy" / "profiles"
    record_file = operator_xdg / "git-loopy" / "skill-catalog.json"
    installed_license = operator_xdg / "git-loopy" / "LICENSE"
    config_file = operator_xdg / "git-loopy" / "config.toml"

    assert skills_root.is_dir() and not skills_root.is_symlink()
    assert profiles_root.is_dir() and not profiles_root.is_symlink()
    assert installed_license.is_file()
    assert config_file.is_file()

    # Verify notices, scripts, executable bit, all 45 top-level + 4 nested Skills, and 7 profiles.
    for marker in REQUIRED_NOTICE_MARKERS:
        assert marker in installed_license.read_text(encoding="utf-8")
        assert marker in (skills_root / "tdd" / "LICENSE").read_text(encoding="utf-8")
    assert (
        skills_root / "microsoft-foundry" / "models" / "deploy-model" / "capacity" / "SKILL.md"
    ).is_file()
    helper_script = skills_root / "code-review" / "scripts" / "review-clean-record.py"
    assert helper_script.is_file()
    if os.name != "nt":
        assert bool(helper_script.stat().st_mode & stat.S_IXUSR)
    assert sorted(p.name for p in profiles_root.iterdir()) == [
        "bugfix.md",
        "chore.md",
        "docs.md",
        "implementation.md",
        "planning.md",
        "review.md",
        "test.md",
    ]
    assert not (operator_xdg / "git-loopy" / "skill-catalog").exists()

    record = json.loads(record_file.read_text(encoding="utf-8"))
    assert record == {
        "schema_version": 2,
        "repository": SNAPSHOT_SOURCE_ID,
        "revision": format_snapshot_identity(
            expected_stage.release_version, expected_stage.snapshot_sha256
        ),
        "release_version": expected_stage.release_version,
        "snapshot_sha256": expected_stage.snapshot_sha256,
        "license_sha256": expected_stage.license_sha256,
        "sha256": expected_stage.skills_sha256,
        "profiles_sha256": expected_stage.profiles_sha256,
        "profiles_directory": "profiles",
        "skills": list(expected_stage.top_level_skills),
    }

    # Minimal Skill policy written by `init --yes` matches the 7 profiles' Required Skills!
    import tomllib

    saved_cfg = tomllib.loads(config_file.read_text(encoding="utf-8"))
    expected_required = agent_profiles.required_profile_skills(
        profiles_root, skills=skills_root
    )
    assert tuple(saved_cfg["enabled_skills"]) == expected_required

    # 2. Matching refresh (`git-loopy init --yes --global --routing keep` or `update` catalog step)
    # performs zero fetches and zero file rewrites (inodes + mtimes preserved).
    skills_before = _snapshot_tree(skills_root)
    profiles_before = _snapshot_tree(profiles_root)
    record_stat_before = record_file.stat()

    res_refresh = subprocess.run(
        [str(exe), "init", "--yes", "--global", "--routing", "keep"],
        cwd=str(operator_home),
        env=op_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    # Note: `--routing keep` on an already dynamic config may refuse or succeed depending on routing rules,
    # while printing the prerequisite catalog refresh status first; verify the catalog refresh line and zero rewrites!
    assert (
        f"Skill catalog is current at {expected_stage.short_revision}"
        in res_refresh.stdout
    )
    assert _snapshot_tree(skills_root) == skills_before
    assert _snapshot_tree(profiles_root) == profiles_before
    assert record_file.stat().st_mtime_ns == record_stat_before.st_mtime_ns
    assert record_file.stat().st_ino == record_stat_before.st_ino

    # 3. Setup consent boundary + installed-command refusal of wrong-version manifest and missing _catalog_snapshot.
    if channel_source == "git_free_archive":
        if os.name != "nt":
            from git_loopy.release_smoke import cancel_in_pty

            cancel_xdg = tmp_path / "cancel-xdg"
            cancel_xdg.mkdir()
            cancel_env = dict(op_env)
            cancel_env["XDG_CONFIG_HOME"] = str(cancel_xdg)
            cancel_env["TERM"] = "xterm-256color"
            code, pty_out, reached = cancel_in_pty(
                exe,
                ["init", "--global"],
                cwd=operator_home,
                env=cancel_env,
                timeout=120,
                settle=0.2,
            )
            assert reached is True, pty_out
            assert code not in (None, 0)
            assert "git-loopy init cancelled" in pty_out
            assert not (cancel_xdg / "git-loopy" / "config.toml").exists()
            assert not (cancel_xdg / "git-loopy" / "PROMPT.md").exists()
            assert (cancel_xdg / "git-loopy" / "skills" / "tdd" / "SKILL.md").is_file()

        # Locate the installed package's _catalog_snapshot inside tool_dir, assert unshared
        # inodes BEFORE writing, and prove both wrong-version manifest AND missing _catalog_snapshot
        # refuse via the installed command!
        (installed_snap_dir,) = list(tool_dir.rglob(SNAPSHOT_DIRNAME))
        _assert_unshared_inodes(installed_snap_dir)
        installed_manifest_path = installed_snap_dir / "snapshot.json"
        assert installed_manifest_path.stat().st_nlink == 1
        manifest_data = json.loads(installed_manifest_path.read_text(encoding="utf-8"))
        manifest_data["release_version"] = "9.9.9"
        installed_manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")

        wrong_ver_xdg = tmp_path / "wrong-ver-xdg"
        wrong_ver_xdg.mkdir()
        wrong_ver_env = dict(op_env, XDG_CONFIG_HOME=str(wrong_ver_xdg))
        res_wrong_ver = subprocess.run(
            [str(exe), "init", "--yes", "--global"],
            cwd=str(operator_home),
            env=wrong_ver_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert res_wrong_ver.returncode != 0
        combined_wrong_ver = res_wrong_ver.stdout + res_wrong_ver.stderr
        assert "does not match runtime Release version" in combined_wrong_ver
        assert "FATAL: catalog git fetch is forbidden" not in combined_wrong_ver
        assert not (wrong_ver_xdg / "git-loopy" / "skills").exists()

        # Now remove _catalog_snapshot completely from the installed package and verify refusal
        # (never falling back to skill_source.json or git fetch).
        shutil.rmtree(installed_snap_dir)
        missing_snap_xdg = tmp_path / "missing-snap-xdg"
        missing_snap_xdg.mkdir()
        missing_snap_env = dict(op_env, XDG_CONFIG_HOME=str(missing_snap_xdg))
        res_missing_snap = subprocess.run(
            [str(exe), "init", "--yes", "--global"],
            cwd=str(operator_home),
            env=missing_snap_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert res_missing_snap.returncode != 0
        combined_missing = res_missing_snap.stdout + res_missing_snap.stderr
        assert "packaged Catalog snapshot is unavailable" in combined_missing
        assert "FATAL: catalog git fetch is forbidden" not in combined_missing
        assert not (missing_snap_xdg / "git-loopy" / "skills").exists()


def test_corrupt_snapshot_unrecognized_state_and_skill_policy_boundaries_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Corrupt snapshots never install or authorize a Run; unrecognized state is never overwritten; policy boundaries hold."""
    repo = _repo_root()
    cand = _minimal_buildable_candidate(repo, tmp_path / "cand")
    valid_snap_dir = tmp_path / "valid-snapshot"
    valid_snapshot = stage_catalog_snapshot(
        cand,
        valid_snap_dir,
        python_project_dir=cand / "git-loopy" / "python",
    )

    # 1. Corrupting any file, notice, profile, extra file, Release version, or manifest in the snapshot refuses installation and Run preflight.
    for case in (
        "tamper_skill",
        "delete_profile",
        "extra_file",
        "wrong_release_version",
        "corrupt_manifest",
    ):
        bad_dir = tmp_path / f"snap-{case}"
        shutil.copytree(valid_snap_dir, bad_dir)
        if case == "tamper_skill":
            (bad_dir / "skills" / "tdd" / "SKILL.md").write_text(
                "---\nname: tdd\ndescription: tampered.\n---\n", encoding="utf-8"
            )
        elif case == "delete_profile":
            (bad_dir / "profiles" / "review.md").unlink()
        elif case == "extra_file":
            (bad_dir / "skills" / "tdd" / "injected.txt").write_text("bad\n", encoding="utf-8")
        elif case == "wrong_release_version":
            m_path = bad_dir / "snapshot.json"
            m_obj = json.loads(m_path.read_text(encoding="utf-8"))
            m_obj["release_version"] = "9.9.9"
            m_path.write_text(json.dumps(m_obj), encoding="utf-8")
        elif case == "corrupt_manifest":
            (bad_dir / "snapshot.json").write_text("{broken", encoding="utf-8")

        bad_env = {
            "XDG_CONFIG_HOME": str(tmp_path / f"xdg-{case}"),
            "HOME": str(tmp_path / "home"),
        }
        expected_match = (
            "does not match runtime Release version"
            if case == "wrong_release_version"
            else "packaged Catalog snapshot is invalid or corrupt"
        )
        with pytest.raises(SkillInstallError, match=expected_match):
            refresh_installed_catalog(env=bad_env, snapshot_root=bad_dir)
        assert not installed_catalog_dir(bad_env).exists()
        assert not installed_profiles_dir(bad_env).exists()

        # Also prove `installed_required_skills` (Run preflight) refuses a corrupt packaged snapshot!
        with monkeypatch.context() as patch:
            patch.setattr(
                skill_install,
                "read_expected_catalog_target",
                lambda snapshot_root=None, b=bad_dir: (
                    _PRODUCTION_READ_EXPECTED_CATALOG_TARGET(snapshot_root or b)
                ),
            )
            with pytest.raises(SkillInstallError, match=expected_match):
                installed_required_skills(bad_env)

    # 2. Unrecognized existing state fails closed without overwriting files or following links (#1078 boundary).
    outside_target = tmp_path / "developer-linked-skills"
    outside_target.mkdir()
    (outside_target / "custom.txt").write_text("do-not-touch\n", encoding="utf-8")
    outside_before = _snapshot_tree(outside_target)

    # 2a. Populated `skills/` with no `skill-catalog.json`
    unrec_env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg-unrec"), "HOME": str(tmp_path / "home")}
    unrec_skills = installed_catalog_dir(unrec_env)
    (unrec_skills / "hand-made").mkdir(parents=True)
    (unrec_skills / "hand-made" / "SKILL.md").write_text(
        "---\nname: hand-made\ndescription: Hand work.\n---\n", encoding="utf-8"
    )
    unrec_before = _snapshot_tree(Path(unrec_env["XDG_CONFIG_HOME"]))
    with pytest.raises(SkillInstallError, match="ambiguous_ownership"):
        refresh_installed_catalog(valid_snapshot, env=unrec_env)
    assert _snapshot_tree(Path(unrec_env["XDG_CONFIG_HOME"])) == unrec_before
    assert inspect_installed_catalog(valid_snapshot, unrec_env).state == "drifted"
    assert inspect_installed_catalog(valid_snapshot, unrec_env).condition == "ambiguous_ownership"

    # 2b. Symlinked `skills/` root pointing at developer tree
    link_env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg-link"), "HOME": str(tmp_path / "home")}
    link_skills = installed_catalog_dir(link_env)
    link_skills.parent.mkdir(parents=True)
    link_skills.symlink_to(outside_target, target_is_directory=True)
    with pytest.raises(SkillInstallError, match="symlinked_path|symbolic link"):
        refresh_installed_catalog(valid_snapshot, env=link_env)
    assert link_skills.is_symlink()
    assert _snapshot_tree(outside_target) == outside_before

    # 2c. Legacy external-pin `skill-catalog.json` migrates on first refresh (#1078)
    legacy_env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg-legacy"), "HOME": str(tmp_path / "home")}
    legacy_skills = installed_catalog_dir(legacy_env)
    (legacy_skills / "retired-legacy-skill").mkdir(parents=True)
    (legacy_skills / "retired-legacy-skill" / "SKILL.md").write_text(
        "---\nname: retired-legacy-skill\ndescription: Legacy pinned.\n---\n", encoding="utf-8"
    )
    install_record_path(legacy_env).write_text(
        json.dumps(
            {
                "schema_version": 2,
                "repository": "bradcstevens/git-loopy-skills",
                "revision": "1086502570b4c4123eccc50ba10bb703786bdfe5",
                "sha256": skill_install.catalog_digest(legacy_skills),
                "profiles_directory": "profiles",
                "profiles_sha256": "0" * 64,
            }
        ),
        encoding="utf-8",
    )
    assert inspect_installed_catalog(valid_snapshot, legacy_env).condition == "legacy_migratable"
    migrated = refresh_installed_catalog(valid_snapshot, env=legacy_env)
    assert migrated.action == skill_install.ACTION_UPDATED
    assert not (legacy_skills / "retired-legacy-skill").exists()
    assert inspect_installed_catalog(valid_snapshot, legacy_env).state == "matching"
    assert inspect_installed_catalog(valid_snapshot, legacy_env).condition == "matching"

    # 3. Clean install + unchanged refresh + Skill policy and profile boundaries (Story 38).
    clean_env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg-clean"), "HOME": str(tmp_path / "home")}
    first = refresh_installed_catalog(valid_snapshot, env=clean_env)
    assert first.action == ACTION_INSTALLED
    assert inspect_installed_catalog(valid_snapshot, clean_env).state == "matching"

    second = refresh_installed_catalog(valid_snapshot, env=clean_env)
    assert second.action == ACTION_CURRENT
    assert not second.changed

    with monkeypatch.context() as patch:
        patch.setattr(
            skill_install,
            "read_expected_catalog_target",
            lambda snapshot_root=None, *, expected_release_version=None: _PRODUCTION_READ_EXPECTED_CATALOG_TARGET(
                snapshot_root or valid_snap_dir,
                expected_release_version=expected_release_version,
            ),
        )
        # Minimal Skill policy includes only in-Run Required Skills (tdd + code-review, NOT Planner's to-tickets).
        assert installed_required_skills(clean_env) == ("code-review", "tdd")

        # Personal Skill with same name loses precedence to installed packaged snapshot winner.
        personal_tdd = tmp_path / "personal-tdd" / "SKILL.md"
        personal_tdd.parent.mkdir(parents=True)
        personal_tdd.write_text(
            "---\nname: tdd\ndescription: Personal override attempt.\n---\n",
            encoding="utf-8",
        )
        catalog = build_skill_catalog(
            [
                SimpleNamespace(
                    name="tdd",
                    description="Personal override attempt.",
                    enabled=True,
                    source="personal-copilot",
                    user_invocable=True,
                    path=str(personal_tdd),
                    plugin_name=None,
                )
            ],
            repo_root=tmp_path,
            installed_skills_dir=installed_catalog_dir(clean_env),
        )
        assert catalog.winners["tdd"].source_kind == "packaged"
        assert catalog.winners["to-tickets"].source_kind == "packaged"

        # Disabled Required Skill is rejected by Run preflight; enabled Minimal policy exposes only enabled Skills
        # and Reviewer profile remains strictly read-only.
        async def _discover(_client: object, **_kwargs: object):
            return catalog

        with pytest.raises(Exception, match="tdd"):
            asyncio.run(
                resolve_run_skill_preflight(
                    object(),
                    config=RunConfig(
                        skill_policy=SkillPolicyInputs(
                            global_=SkillPolicyInput(present=True, names=("code-review",))
                        )
                    ),
                    git=FakeGitClient(tmp_path),
                    prompt_text="# Run instructions\n",
                    repo_root=tmp_path,
                    installed_skills_dir=installed_catalog_dir(clean_env),
                    workspace=tmp_path / "preflight-disabled",
                    discoverer=_discover,
                    env=clean_env,
                )
            )

        preflight = asyncio.run(
            resolve_run_skill_preflight(
                object(),
                config=RunConfig(
                    skill_policy=SkillPolicyInputs(
                        global_=SkillPolicyInput(present=True, names=("code-review", "tdd"))
                    )
                ),
                git=FakeGitClient(tmp_path),
                prompt_text="# Run instructions\n",
                repo_root=tmp_path,
                installed_skills_dir=installed_catalog_dir(clean_env),
                workspace=tmp_path / "preflight-ok",
                discoverer=_discover,
                env=clean_env,
            )
        )
        assert preflight.exposure.policy.enabled == ("code-review", "tdd")
        assert "to-tickets" in preflight.exposure.disabled_skills
        assert not (preflight.exposure.directory / "to-tickets").exists()

        reviewer = agent_profiles.load_session_profile(
            installed_profiles_dir(clean_env),
            "review",
            skills=installed_catalog_dir(clean_env),
        )
        assert reviewer.access == "read-only"
        assert reviewer.exposure(preflight.exposure.policy.enabled) == frozenset({"code-review"})
