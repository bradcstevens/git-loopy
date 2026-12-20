"""Built Python distributions ship one verified Catalog snapshot (#1077).

Replaces ADR-0025's former no-Skills distribution guard under ADR-0109 (#1068):

* **No unbuilt working-tree copy.** ``git_loopy/`` in the editable checkout
  carries no ``skills/`` or ``_catalog_snapshot/`` directory, so live working
  tree edits never act as an implicit runtime source.
* **One complete snapshot in built artifacts.** Normal isolated Hatchling builds
  from a checkout, from an extracted Git-free source archive, and from the built
  ``sdist`` all produce the exact same ``(release_version, snapshot_sha256)``
  identity, including all 45 top-level Skills, 4 nested selectable Skills,
  scripts/executable bits, 7 Agent profiles, and both MIT notices — while
  excluding maintainer automation (`upstream-sync`, root `scripts/`, `agents/`,
  `docs/`), build junk (`__pycache__`, `.pyc`, `.DS_Store`), and prototypes.
* **A Run resolves from the installed catalog alone.** Sessions still read only
  ``<config-home>/git-loopy/skills/`` and ``<config-home>/git-loopy/profiles/``,
  never a consumer project's or checkout's ``skills/`` or ``~/.copilot/skills/``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

import git_loopy
from git_loopy import catalog_snapshot
from git_loopy import session as session_module
from git_loopy import skill_install
from git_loopy.skill_candidate import REQUIRED_NOTICE_MARKERS, validate_snapshot_inputs
from git_loopy.skill_source import read_skill_source_pin

_THIRD_PARTY_LICENSES_FILENAME = "THIRD_PARTY_LICENSES.txt"


def _package_root() -> Path:
    return Path(git_loopy.__file__).resolve().parent


def _repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


# ---------------------------------------------------------------------------
# No second editable source in the working tree
# ---------------------------------------------------------------------------


def test_the_editable_package_carries_no_unbuilt_skill_or_snapshot_tree() -> None:
    """Editable development never embeds a working-tree snapshot or second Skill tree."""
    assert not (_package_root() / "skills").exists()
    assert not (_package_root() / catalog_snapshot.SNAPSHOT_DIRNAME).exists()


def test_no_vendoring_script_survives() -> None:
    """Snapshot staging runs only during package build, not via a manual sync script."""
    scripts = _package_root().parent / "scripts"
    if not scripts.is_dir():
        return
    assert not (scripts / "sync_skills.py").exists()


def test_the_historical_pin_remains_readable_until_cutover() -> None:
    pin_path = _package_root() / "skill_source.json"
    assert pin_path.is_file()

    pin = read_skill_source_pin(pin_path)

    assert pin.repository
    assert pin.url.startswith("https://")
    assert len(pin.revision) == 40


# ---------------------------------------------------------------------------
# A Run resolves from the installed catalog alone
# ---------------------------------------------------------------------------


def test_a_session_is_handed_only_the_installed_catalog(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The managed installed catalog is what runs, not whatever a checkout or host carries."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    directories = session_module._skill_directories(str(tmp_path / "project"))

    assert directories == [str(tmp_path / "config" / "git-loopy" / "skills")]
    assert not any(".copilot" in entry for entry in directories)


def test_the_installed_catalog_is_a_neighbour_of_the_global_config(
    tmp_path: Path,
) -> None:
    """One global scope: the catalog sits beside the config that governs it."""
    from git_loopy.settings import global_config_path

    env = {"XDG_CONFIG_HOME": str(tmp_path)}

    assert (
        skill_install.installed_catalog_dir(env).parent
        == global_config_path(env).parent
    )


# ---------------------------------------------------------------------------
# Provenance and notices
# ---------------------------------------------------------------------------


def test_the_third_party_notice_names_the_catalog_snapshot_and_both_mit_notices() -> None:
    notice = _package_root() / _THIRD_PARTY_LICENSES_FILENAME
    assert notice.is_file()
    text = notice.read_text(encoding="utf-8")

    assert "Catalog snapshot" in text
    assert "Copyright (c) 2026 Brad Stevens" in text
    assert "https://github.com/mattpocock/skills" in text
    assert "Copyright (c) 2026 Matt Pocock" in text
    assert "vendor" not in text.lower()


# ---------------------------------------------------------------------------
# The built wheel and sdist artifacts
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def built_artifacts(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Build both wheel and sdist once via isolated ``uv build``."""
    uv = shutil.which("uv")
    if uv is None:  # pragma: no cover
        pytest.skip("uv not available to build distributions")
    package_dir = _package_root().parent
    if not (package_dir / "pyproject.toml").is_file():  # pragma: no cover
        pytest.skip("git-loopy is not a source checkout")
    out = tmp_path_factory.mktemp("dist")
    result = subprocess.run(
        [uv, "build", "--wheel", "--sdist", "--out-dir", str(out)],
        cwd=str(package_dir),
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert result.returncode == 0, (
        f"uv build failed (exit {result.returncode}):\n"
        f"stdout={result.stdout}\nstderr={result.stderr}"
    )
    wheels = list(out.glob("*.whl"))
    sdists = list(out.glob("*.tar.gz"))
    assert len(wheels) == 1 and len(sdists) == 1
    return wheels[0], sdists[0]


def test_the_built_wheel_ships_exactly_one_complete_snapshot_without_junk_or_maintainer_automation(
    built_artifacts: tuple[Path, Path], tmp_path: Path
) -> None:
    wheel_path, _sdist_path = built_artifacts
    repo = _repo_root()
    assert repo is not None
    expected_inputs = validate_snapshot_inputs(repo)

    with zipfile.ZipFile(wheel_path) as zf:
        names = set(zf.namelist())
        # No second Skill location outside git_loopy/_catalog_snapshot/skills/.
        skill_mds = sorted(n for n in names if n.endswith("/SKILL.md") or n == "SKILL.md")
        assert skill_mds
        assert all(
            n.startswith("git_loopy/_catalog_snapshot/skills/") for n in skill_mds
        ), skill_mds
        assert len(skill_mds) == len(expected_inputs.selectable_skills) == 49

        # All 7 Agent profiles and both notices are present inside the snapshot.
        for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
            assert f"git_loopy/_catalog_snapshot/profiles/{key}.md" in names
        assert "git_loopy/_catalog_snapshot/LICENSE" in names
        assert "git_loopy/_catalog_snapshot/snapshot.json" in names
        assert f"git_loopy/{_THIRD_PARTY_LICENSES_FILENAME}" in names

        # Maintainer automation, interactive agents, docs, prototypes and build junk stay out.
        assert not any("upstream-sync" in n for n in names)
        assert not any(n.endswith("SKILL.archived.md") for n in names)
        assert not any(n.endswith(".agent.md") for n in names)
        assert not any("prototypes" in n or n.endswith(".prototype.html") for n in names)
        assert not any("__pycache__" in n or n.endswith((".pyc", ".pyo", ".DS_Store")) for n in names)

        # Executable mode bits are preserved on helper scripts inside the wheel archive.
        exec_info = zf.getinfo(
            "git_loopy/_catalog_snapshot/skills/code-review/scripts/review-clean-record.py"
        )
        assert ((exec_info.external_attr >> 16) & 0o111) != 0

        # Extract and verify the packaged snapshot through the production loader
        # (restoring zip external_attr POSIX modes the way wheel installers do).
        extracted = tmp_path / "extracted-wheel"
        for info in zf.infolist():
            target = extracted / info.filename
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info.filename))
            mode = (info.external_attr >> 16) & 0o777
            if os.name != "nt" and mode:
                target.chmod(mode)

    loaded = catalog_snapshot.load_packaged_snapshot(
        extracted / "git_loopy" / catalog_snapshot.SNAPSHOT_DIRNAME,
        expected_release_version=(repo / "VERSION").read_text(encoding="utf-8").strip(),
    )
    assert loaded.top_level_skills == expected_inputs.top_level_skills
    assert loaded.selectable_skills == expected_inputs.selectable_skills
    license_text = loaded.license_path.read_text(encoding="utf-8")
    for marker in REQUIRED_NOTICE_MARKERS:
        assert marker in license_text


def test_the_built_sdist_carries_clean_snapshot_inputs_for_git_free_wheel_builds(
    built_artifacts: tuple[Path, Path],
) -> None:
    wheel_path, sdist_path = built_artifacts
    with zipfile.ZipFile(wheel_path) as zf:
        wheel_manifest = json.loads(zf.read("git_loopy/_catalog_snapshot/snapshot.json"))

    with tarfile.open(sdist_path, "r:gz") as tf:
        sdist_names = set(tf.getnames())

    prefix = f"git_loopy-{wheel_manifest['release_version']}"
    assert f"{prefix}/LICENSE" in sdist_names
    assert f"{prefix}/VERSION" in sdist_names
    assert f"{prefix}/hatch_build.py" in sdist_names
    assert any(n.startswith(f"{prefix}/skills/") for n in sdist_names)
    assert any(n.startswith(f"{prefix}/profiles/") for n in sdist_names)
    assert not any("_catalog_snapshot" in n for n in sdist_names)
    assert not any("upstream-sync" in n for n in sdist_names)
    assert not any("prototypes" in n or n.endswith(".prototype.html") for n in sdist_names)
    assert not any("__pycache__" in n or n.endswith((".pyc", ".DS_Store")) for n in sdist_names)

