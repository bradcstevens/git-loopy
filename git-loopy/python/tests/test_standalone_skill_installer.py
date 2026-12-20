"""Prove standalone installation of the public Skill set from the combined Git tree (#1070).

Exercises the real supported ``skills`` CLI (``npx skills``) in disposable client
environments against the candidate Git repository, verifying:
- Full discovery and installation of all 45 top-level public Skills, preserving
  nested resources under ``microsoft-foundry`` and both MIT notices
  (including the ``mattpocock/skills`` attribution), with zero Runner profiles,
  upstream-sync automation, interactive agents or active hooks installed.
- Individual discovery and working isolated use of ``/tdd`` (with no siblings,
  Runner or source checkout available at use time), including real ``copilot
  skill list`` discovery and ``npx skills use`` prompt loading plus a scripted
  isolated client exercise reading ``tests.md`` and ``mocking.md`` while
  treating ``codebase-design`` and ``code-review`` as optional references.
- Exact comparison of offered names across default and ``--full-depth``
  discovery (45 top-level + 4 nested Foundry Skills = 49 selectable names),
  proving every advertised name is individually selectable.
- Fail-closed negative fixtures where a missing public Skill, a leaked private
  or maintenance-only capability, or an unselectable advertised name fails
  naming the offending Skill.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


PROVENANCE_RELPATH = "docs/skills/import-provenance.json"


def _find_repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


def _load_harness(repo_root: Path):
    harness_path = repo_root / "scripts" / "standalone_installer_harness.py"
    spec = importlib.util.spec_from_file_location("standalone_installer_harness", harness_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def repo_root() -> Path:
    root = _find_repo_root()
    if root is None:  # pragma: no cover - installed-wheel run
        pytest.skip("repo root not found (installed-wheel run)")
    if shutil.which("npx") is None or shutil.which("node") is None:  # pragma: no cover - host without Node
        pytest.skip("node/npx required to run the supported standalone skills installer")
    return root


@pytest.fixture(scope="module")
def harness_mod(repo_root: Path):
    return _load_harness(repo_root)


@pytest.fixture(scope="module")
def installer_session(
    repo_root: Path, harness_mod, tmp_path_factory: pytest.TempPathFactory
):
    """Shared disposable scratch outside Git and .copilot, cleaned up on teardown."""
    scratch = tmp_path_factory.mktemp("standalone-skills-1070")
    try:
        harness = harness_mod.StandaloneInstallerHarness(scratch / "harness")
        candidate_url = harness_mod.materialize_candidate_git_remote(
            repo_root, scratch / "candidate.git"
        )
        provenance = json.loads(
            (repo_root / PROVENANCE_RELPATH).read_text(encoding="utf-8")
        )
        yield {
            "scratch": scratch,
            "harness": harness,
            "candidate_url": candidate_url,
            "provenance": provenance,
            "license_sha256": provenance["layout"]["license_sha256"],
        }
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _init_disposable_candidate(root: Path, files: dict[str, str]) -> str:
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    work = root / "work"
    bare = root / "remote.git"
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(work), "config", "user.name", "Test"], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(work), "config", "user.email", "test@example.invalid"], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(work), "config", "commit.gpgsign", "false"], env=clean_env, check=True)
    for rel, content in files.items():
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(work), "add", "-A"], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-q", "-m", "fixture"], env=clean_env, check=True)
    subprocess.run(["git", "clone", "--bare", "-q", str(work), str(bare)], env=clean_env, check=True)
    shutil.rmtree(work)
    return bare.resolve().as_uri()


def test_isolated_environment_preserves_corporate_feeds_and_disables_telemetry(
    tmp_path: Path, harness_mod
) -> None:
    home = tmp_path / "home"
    cache = tmp_path / "npm-cache"
    env = harness_mod.build_isolated_env(home, npm_cache=cache)

    assert env["HOME"] == str(home)
    assert env["XDG_CONFIG_HOME"] == str(home / ".config")
    assert env["COPILOT_HOME"] == str(home / ".copilot")
    assert env["npm_config_registry"] == "https://packagefeedproxy.microsoft.io/npm/"
    assert env["UV_DEFAULT_INDEX"] == "https://packagefeedproxy.microsoft.io/pypi/simple/"
    assert env["DO_NOT_TRACK"] == "1"
    assert env["DISABLE_TELEMETRY"] == "1"
    assert not any(key.startswith("GIT_CONFIG_") and key != "GIT_CONFIG_NOSYSTEM" for key in env)

    npmrc = (home / ".npmrc").read_text(encoding="utf-8")
    assert "registry=https://packagefeedproxy.microsoft.io/npm/" in npmrc
    assert "registry.npmjs.org" not in npmrc


def test_public_inventory_captures_supported_modes_and_matches_real_installer_offerings(
    repo_root: Path, installer_session: dict, harness_mod
) -> None:
    harness = installer_session["harness"]
    candidate_url: str = installer_session["candidate_url"]
    provenance: dict = installer_session["provenance"]

    manifest = harness_mod.export_inventory_manifest()
    assert manifest["top_level_count"] == provenance["layout"]["top_level_public_skill_count"] == 45
    assert manifest["nested_selectable_count"] == len(provenance["layout"]["nested_public_skill_prompts"]) == 4
    assert manifest["total_selectable_count"] == 49

    # Every public SKILL.md tracked in the candidate repository is accounted for with >=1 supported mode.
    tracked_prompts = sorted(
        path
        for path in subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(repo_root), "ls-files", "*SKILL.md"],
            capture_output=True,
            check=True,
            text=True,
        ).stdout.splitlines()
        if path.strip()
    )
    spec_prompts = sorted(f"{spec.source_dir}/SKILL.md" for spec in harness_mod.PUBLIC_SKILL_SPECS)
    assert tracked_prompts == spec_prompts

    for spec in harness_mod.PUBLIC_SKILL_SPECS:
        assert spec.supported_modes, f"public Skill {spec.name} declares no supported modes"
        assert spec.isolation_group in {"1070", "1071", "1072", "1073", "1074"}

    # Candidate root must not rely on arbitrary recursive discovery or plugin manifests.
    for discovery_override in (
        "SKILL.md",
        "skills.sh.json",
        ".claude-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
    ):
        assert not (repo_root / discovery_override).exists(), (
            f"candidate must not rely on root discovery override {discovery_override}"
        )

    verified = harness_mod.verify_public_inventory_and_selection(
        harness, candidate_url
    )
    assert len(verified["default_listed"]) == 45
    assert set(verified["default_listed"]) == set(harness_mod.top_level_public_names())
    assert len(verified["full_depth_listed"]) == 49
    assert set(verified["full_depth_listed"]) - set(verified["default_listed"]) == {
        "deploy-model",
        "capacity",
        "customize",
        "preset",
    }
    assert len(verified["selectable"]) == 49


def test_full_public_install_preserves_notices_and_nested_resources_without_private_material(
    tmp_path: Path, installer_session: dict, harness_mod
) -> None:
    harness = installer_session["harness"]
    candidate_url: str = installer_session["candidate_url"]
    license_sha256: str = installer_session["license_sha256"]

    client_root = tmp_path / "full-install"
    result = harness.install(
        candidate_url,
        client_root=client_root,
        scope="global",
        agent="github-copilot",
        via_npx=True,
    )
    assert len(result.records) == 45
    assert all(record["status"] == "installed" for record in result.records)

    harness_mod.verify_full_public_install_surface(
        result,
        expected_license_sha256=license_sha256,
    )

    # Verify client discovery sees the exact 45 top-level public Skills and zero leaked entries.
    visible = harness.copilot_visible_skills(
        home=result.client_home,
        cwd=result.project_dir,
    )
    visible_names = sorted(entry["name"] for entry in visible)
    assert visible_names == sorted(harness_mod.top_level_public_names())
    assert not (set(visible_names) & set(harness_mod.FORBIDDEN_STANDALONE_NAMES))

    # Also verify project-scoped `--copy` mode in a clean client project.
    project_client_root = tmp_path / "project-copy"
    project_result = harness.install(
        candidate_url,
        client_root=project_client_root,
        skills=("tdd",),
        scope="project",
        agent="github-copilot",
        copy_files=True,
    )
    assert project_result.records[0]["scope"] == "project"
    assert project_result.records[0]["mode"] == "copy"
    harness_mod.verify_isolated_skill_package(
        project_result,
        "tdd",
        expected_license_sha256=license_sha256,
    )
    assert (project_result.project_dir / "skills-lock.json").is_file()
    project_visible = harness.copilot_visible_skills(
        home=project_result.client_home,
        cwd=project_result.project_dir,
    )
    assert [entry["name"] for entry in project_visible] == ["tdd"]
    assert project_visible[0]["source"] == "project"


def test_individual_tdd_install_works_with_no_siblings_runner_or_checkout_at_use_time(
    tmp_path: Path, repo_root: Path, installer_session: dict, harness_mod
) -> None:
    harness = installer_session["harness"]
    license_sha256: str = installer_session["license_sha256"]

    workspace = tmp_path / "isolated-tdd"
    workspace.mkdir(parents=True, exist_ok=True)
    # Build a separate ephemeral bare remote so we can delete it before use time.
    ephemeral_url = harness_mod.materialize_candidate_git_remote(
        repo_root, workspace / "ephemeral-candidate.git"
    )

    # Verify `npx skills use` loads /tdd prompt directly from the candidate Git source.
    use_proc = harness.run_skills_cli(
        ["use", ephemeral_url, "--skill", "tdd"],
        home=workspace / "use-home",
        cwd=workspace / "use-cwd",
        via_npx=True,
    )
    assert use_proc.returncode == 0, use_proc.stderr
    assert "<SKILL.md>" in use_proc.stdout
    assert "# Test-Driven Development" in use_proc.stdout

    # Install ONLY `tdd` into an isolated client.
    client_root = workspace / "client"
    installed = harness.install(
        ephemeral_url,
        client_root=client_root,
        skills=("tdd",),
        scope="global",
        agent="github-copilot",
        via_npx=True,
    )

    # Delete the candidate Git repository before exercising the installed Skill at use time!
    shutil.rmtree(workspace / "ephemeral-candidate.git")
    assert not (workspace / "ephemeral-candidate.git").exists()

    skill_dir = harness_mod.verify_isolated_skill_package(
        installed,
        "tdd",
        expected_license_sha256=license_sha256,
    )

    # Construct a PATH that explicitly excludes any `git-loopy` Runner executable.
    filtered_bin = workspace / "filtered-bin"
    filtered_bin.mkdir()
    for tool in ("python3", "git", "bash", "sh"):
        resolved = shutil.which(tool)
        if resolved:
            (filtered_bin / tool).symlink_to(resolved)
    restricted_path = str(filtered_bin)
    assert shutil.which("git-loopy", path=restricted_path) is None

    # Verify real Copilot CLI (if available) discovers ONLY `tdd` in this isolated client.
    visible = harness.copilot_visible_skills(
        home=installed.client_home,
        cwd=installed.project_dir,
    )
    assert [entry["name"] for entry in visible] == ["tdd"]

    # Exercise /tdd in an isolated consumer project with no siblings, Runner, or source checkout:
    consumer = installed.project_dir
    (consumer / "GLOSSARY.md").write_text(
        "# Glossary\n\n- **Line total**: sum of item prices in cents.\n",
        encoding="utf-8",
    )
    (consumer / "cart.py").write_text(
        "def line_total(prices: list[int]) -> int:\n    return 0\n",
        encoding="utf-8",
    )

    client_script = workspace / "run_tdd_client.py"
    client_script.write_text(
        "import pathlib, shutil, subprocess, sys\n"
        "skill_dir = pathlib.Path(sys.argv[1])\n"
        "project = pathlib.Path(sys.argv[2])\n"
        "assert shutil.which('git-loopy') is None, 'Runner must not be on PATH'\n"
        "installed_siblings = [p.name for p in skill_dir.parent.iterdir() if p.is_dir()]\n"
        "assert installed_siblings == ['tdd'], f'unexpected siblings: {installed_siblings}'\n"
        "skill_text = (skill_dir / 'SKILL.md').read_text(encoding='utf-8')\n"
        "tests_ref = (skill_dir / 'tests.md').read_text(encoding='utf-8')\n"
        "mocking_ref = (skill_dir / 'mocking.md').read_text(encoding='utf-8')\n"
        "license_text = (skill_dir / 'LICENSE').read_text(encoding='utf-8')\n"
        "assert 'What a good test is' in skill_text and 'Red before green.' in skill_text\n"
        "assert 'Integration-style' in tests_ref and 'Tautological tests' in tests_ref\n"
        "assert 'Mock at **system boundaries** only' in mocking_ref\n"
        "assert 'mattpocock/skills' in license_text\n"
        "glossary = (project / 'GLOSSARY.md').read_text(encoding='utf-8')\n"
        "assert 'Line total' in glossary\n"
        "(project / 'test_cart.py').write_text(\n"
        "    'from cart import line_total\\n'\n"
        "    'assert line_total([120, 80]) == 200\\n',\n"
        "    encoding='utf-8',\n"
        ")\n"
        "red = subprocess.run([sys.executable, 'test_cart.py'], cwd=project, capture_output=True, text=True)\n"
        "assert red.returncode != 0, 'red step must fail before implementation'\n"
        "(project / 'cart.py').write_text(\n"
        "    'def line_total(prices: list[int]) -> int:\\n    return sum(prices)\\n',\n"
        "    encoding='utf-8',\n"
        ")\n"
        "green = subprocess.run([sys.executable, 'test_cart.py'], cwd=project, capture_output=True, text=True)\n"
        "assert green.returncode == 0, green.stderr\n"
        "print('tdd-red-green-ok')\n",
        encoding="utf-8",
    )
    run_env = harness_mod.build_isolated_env(
        installed.client_home,
        npm_cache=harness.npm_cache,
        path_override=restricted_path,
    )
    completed = subprocess.run(
        [sys.executable, str(client_script), str(skill_dir), str(consumer)],
        cwd=str(consumer),
        env=run_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    assert completed.stdout.strip() == "tdd-red-green-ok"


def test_negative_fixtures_fail_closed_naming_leaked_missing_or_unselectable_skills(
    tmp_path: Path, installer_session: dict, harness_mod
) -> None:
    harness = installer_session["harness"]

    mini_specs = (
        harness_mod.PublicSkillSpec(
            "tdd", "skills/tdd", True, None, True, True, True, "user-or-model", ("red-green-loop",), "1070"
        ),
        harness_mod.PublicSkillSpec(
            "ask", "skills/ask", True, None, True, True, True, "user-only", ("workflow-selection",), "1073"
        ),
    )

    # 1. Missing public entry (`ask` absent from candidate) fails naming `ask`.
    url_missing = _init_disposable_candidate(
        tmp_path / "neg-missing",
        {
            "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
        },
    )
    with pytest.raises(harness_mod.StandaloneInstallError, match=r"\bask\b"):
        harness_mod.verify_public_inventory_and_selection(
            harness, url_missing, expected_specs=mini_specs
        )

    # 2. Private maintenance capability (`upstream-sync` exposed as live SKILL.md) fails naming `upstream-sync`.
    url_leak = _init_disposable_candidate(
        tmp_path / "neg-leak",
        {
            "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
            "skills/ask/SKILL.md": "---\nname: ask\ndescription: Ask skill.\n---\n",
            "scripts/upstream-sync/skills/upstream-sync/SKILL.md": (
                "---\nname: upstream-sync\ndescription: Private sync.\n---\n"
            ),
        },
    )
    with pytest.raises(harness_mod.StandaloneInstallError, match=r"\bupstream-sync\b"):
        harness_mod.verify_public_inventory_and_selection(
            harness, url_leak, expected_specs=mini_specs
        )

    # 3. Unintended Runner profile / non-public entry under skills/ fails naming `review`.
    url_profile = _init_disposable_candidate(
        tmp_path / "neg-profile",
        {
            "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
            "skills/ask/SKILL.md": "---\nname: ask\ndescription: Ask skill.\n---\n",
            "skills/review/SKILL.md": "---\nname: review\ndescription: Leaked profile.\n---\n",
        },
    )
    with pytest.raises(harness_mod.StandaloneInstallError, match=r"\breview\b"):
        harness_mod.verify_public_inventory_and_selection(
            harness, url_profile, expected_specs=mini_specs
        )

    # 4. Advertised / expected selectable Skill that cannot be selected individually fails naming that Skill.
    unselectable_specs = (
        *mini_specs,
        harness_mod.PublicSkillSpec(
            "ghost-skill",
            "skills/tdd/a/b/c/d/e/ghost-skill",
            False,
            "tdd",
            False,
            False,
            True,
            "user-or-model",
            ("default",),
            "1074",
        ),
    )
    url_unselectable = _init_disposable_candidate(
        tmp_path / "neg-unselectable",
        {
            "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
            "skills/ask/SKILL.md": "---\nname: ask\ndescription: Ask skill.\n---\n",
            "skills/tdd/a/b/c/d/e/ghost-skill/SKILL.md": (
                "---\nname: ghost-skill\ndescription: Too deep to select.\n---\n"
            ),
        },
    )
    with pytest.raises(harness_mod.StandaloneInstallError, match=r"\bghost-skill\b"):
        harness_mod.verify_public_inventory_and_selection(
            harness, url_unselectable, expected_specs=unselectable_specs
        )

    # 5. Missing or altered dual-MIT notice in an installed Skill fails naming the Skill.
    notice_base = tmp_path / "neg-notice"
    url_notice = _init_disposable_candidate(
        notice_base / "repo",
        {
            "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
            "skills/tdd/LICENSE": "MIT License\nCopyright (c) 2026 Someone Else\n",
        },
    )
    installed = harness.install(
        url_notice,
        client_root=notice_base / "client",
        skills=("tdd",),
        scope="global",
        agent="github-copilot",
    )
    with pytest.raises(harness_mod.StandaloneInstallError, match=r"\btdd\b"):
        harness_mod.verify_isolated_skill_package(installed, "tdd")

    # 6. Arbitrary recursive discovery marker (e.g. skills.sh.json) exposing non-public paths fails naming the leaked entry.
    url_recursive = _init_disposable_candidate(
        tmp_path / "neg-recursive",
        {
            "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
            "skills/ask/SKILL.md": "---\nname: ask\ndescription: Ask skill.\n---\n",
            "skills.sh.json": '{"paths":["./scripts/private"]}\n',
            "scripts/private/recursive-leak/SKILL.md": (
                "---\nname: recursive-leak\ndescription: Leaked via skills.sh.json.\n---\n"
            ),
        },
    )
    with pytest.raises(harness_mod.StandaloneInstallError, match=r"\brecursive-leak\b"):
        harness_mod.verify_public_inventory_and_selection(
            harness, url_recursive, expected_specs=mini_specs
        )
