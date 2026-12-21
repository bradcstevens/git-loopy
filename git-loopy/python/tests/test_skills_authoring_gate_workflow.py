"""Static and behavioral contract for the consolidated Skill authoring CI gate (#1081).

Replaces the retired cross-repo Skills proof (#632) now that git-loopy owns the
Skills project (ADR-0109). Offline Python checks stay inside the Integration gate
(`AGENTS.md` / `runner-family-gate.yml`) without requiring Node or Ruby with
Psych on unrelated hosts, while `skills-authoring-gate.yml` and
`scripts/validate-skills.sh` run the full authoring toolchain, drift checks,
Python 3.9 frozen chain compatibility, and sequential standalone installation
and isolated mode coverage across all selectable public Skills.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import subprocess
from typing import Any

import pytest
import yaml

from git_loopy.gate import parse_feedback_loops


REPOSITORY_ROOT = Path(__file__).parents[3]
WORKFLOW_DIR = REPOSITORY_ROOT / ".github/workflows"
WORKFLOW_PATH = WORKFLOW_DIR / "skills-authoring-gate.yml"
RETIRED_CROSS_REPO_WORKFLOW = WORKFLOW_DIR / "cross-repo-skills-proof.yml"
RETIRED_CROSS_REPO_SCRIPT = (
    REPOSITORY_ROOT / ".github/scripts/assert-no-cross-repo-skill-skips.sh"
)
RETIRED_CROSS_REPO_GUARD = (
    REPOSITORY_ROOT
    / "git-loopy/python/tests/test_cross_repo_skills_proof_workflow.py"
)
VALIDATE_SKILLS_SCRIPT = REPOSITORY_ROOT / "scripts/validate-skills.sh"

_REQUIRED_VALIDATE_CHECKS: tuple[str, ...] = (
    "ruby scripts/lint-skills.rb",
    "scripts/validate-chain-hook.py",
    "scripts/sync-shared-skill-resources.py --check",
    "skills/model-scorecard/scripts/sync_skill_headers.py --skills-repo",
    "scripts/sync-model-inventory.py --check",
    "node scripts/build-readme.mjs --check",
    "scripts/validate-profile-roles.py",
    "scripts/test-lint-skills.py",
    "scripts/test-chain.sh",
    "scripts/test-chain-entry.py",
    "scripts/test-sweep.sh",
    "scripts/test-target-holders.py",
    "scripts/test-link-skills.sh",
    "scripts/test-chain-hook.sh",
    "scripts/test-hook-log.sh",
    "scripts/test-review-clean-record.sh",
    "scripts/test-handoff.sh",
    "scripts/test-skill-runtime.py",
    "scripts/test-plan-handoff.py",
    "scripts/test-planning-guidance.py",
    "scripts/test-execution-contracts.py",
    "scripts/test-sync-branch.py",
    "scripts/test-model-acceptance.py",
    "scripts/test-profile-roles.py",
    "scripts/test-worktree-sessions.py",
    "scripts/test-upstream-sync.py",
    "scripts/test-load-guidance.py",
    "scripts/test-implement-spec.py",
    "scripts/test-skill-sync.py",
    "scripts/test-pr-guidance.py",
    "scripts/test-chief-of-staff.py",
    "scripts/test-retro.py",
    "scripts/test-standalone-installer.py",
    "scripts/test-interview-skills.py",
    "scripts/test-delivery-skills.py",
    "scripts/test-planning-skills.py",
    "scripts/test-tool-skills.py",
    "verify_complete_public_coverage",
)


def _load_workflow() -> dict[Any, Any]:
    if not WORKFLOW_DIR.is_dir():
        pytest.skip(f"no source checkout: {WORKFLOW_DIR} is absent")
    assert WORKFLOW_PATH.is_file(), (
        "skills-authoring-gate.yml must gate Skill authoring and standalone "
        "public installation in CI"
    )
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(workflow, dict)
    return workflow


def _run_text(job: dict[str, Any]) -> str:
    return "\n".join(
        step["run"]
        for step in job["steps"]
        if isinstance(step, dict) and isinstance(step.get("run"), str)
    )


def test_cross_repo_workflow_helpers_and_imported_automations_stay_retired() -> None:
    if not WORKFLOW_DIR.is_dir():
        pytest.skip(f"no source checkout: {WORKFLOW_DIR} is absent")

    assert not RETIRED_CROSS_REPO_WORKFLOW.exists()
    assert not RETIRED_CROSS_REPO_SCRIPT.exists()
    assert not RETIRED_CROSS_REPO_GUARD.exists()

    for inactive in (
        "agent-upstream-sync.yml",
        "upstream-sync-compat.yml",
        "validate-skills.yml",
    ):
        assert not (WORKFLOW_DIR / inactive).exists(), inactive


def test_authoring_gate_runs_on_every_push_and_pull_request_with_read_only_permissions() -> None:
    workflow = _load_workflow()
    trigger = workflow.get("on", workflow.get(True))
    assert isinstance(trigger, dict)
    assert set(trigger) == {"push", "pull_request"}
    assert trigger["push"] is None
    assert trigger["pull_request"] is None
    assert "schedule" not in trigger

    assert workflow["permissions"] == {"contents": "read"}
    raw = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "secrets." not in raw
    assert "git_loopy.skill_source" not in raw
    assert "git-loopy-skills" not in raw.split("\n#")[-1] or "git-loopy-skills" not in "\n".join(
        line for line in raw.splitlines() if not line.lstrip().startswith("#")
    )
    assert "packagefeedproxy" not in raw


def test_authoring_job_provisions_clean_hosted_toolchain_and_runs_consolidated_validator() -> None:
    workflow = _load_workflow()
    job = workflow["jobs"]["skills-authoring"]
    assert job["runs-on"] == "ubuntu-latest"
    assert "continue-on-error" not in job

    uses = [
        step["uses"]
        for step in job["steps"]
        if isinstance(step, dict) and "uses" in step
    ]
    assert any(u.startswith("actions/checkout@") for u in uses)
    assert any(u.startswith("actions/setup-node@") for u in uses)
    assert any(u.startswith("ruby/setup-ruby@") for u in uses)

    run_text = _run_text(job)
    non_comment_run = "\n".join(
        line for line in run_text.splitlines() if not line.lstrip().startswith("#")
    )
    assert 'require "psych"' in non_comment_run
    assert "@github/copilot@1.0.125" in non_comment_run
    assert "@github/copilot@1.0.75" not in non_comment_run
    assert "--global" not in non_comment_run
    assert "config subagents.agents" in non_comment_run
    assert "skill list --json" in non_comment_run
    assert "--disable-client-telemetry" in non_comment_run
    assert "bash scripts/validate-skills.sh" in non_comment_run
    assert "python3 -B scripts/test-model-acceptance.py" not in non_comment_run
    assert "ok: standalone public Skill coverage complete (" in non_comment_run

    env_values = {
        k: v
        for step in job["steps"]
        if isinstance(step, dict) and isinstance(step.get("env"), dict)
        for k, v in step["env"].items()
    }
    assert env_values.get("COPILOT_AUTO_UPDATE") == "false"
    assert env_values.get("COPILOT_DISABLE_TELEMETRY") == "1"


def test_python_39_job_preserves_frozen_chain_cli_compatibility_gate() -> None:
    workflow = _load_workflow()
    job = workflow["jobs"]["chain-python39"]
    assert job["runs-on"] == "ubuntu-24.04"

    python_steps = [
        step
        for step in job["steps"]
        if isinstance(step, dict) and str(step.get("uses", "")).startswith("actions/setup-python@")
    ]
    assert len(python_steps) == 1
    assert str(python_steps[0]["with"]["python-version"]) == "3.9"

    validate_step = next(
        step
        for step in job["steps"]
        if isinstance(step, dict) and "CHAIN_PYTHON" in step.get("env", {})
    )
    assert validate_step["env"]["CHAIN_PYTHON"] == "${{ steps.python.outputs.python-path }}"
    run_text = validate_step["run"]
    for required in (
        "scripts/test-chain.sh",
        '"$CHAIN_PYTHON" scripts/test-chain-entry.py',
        '"$CHAIN_PYTHON" scripts/test-target-holders.py',
        "bash scripts/test-sweep.sh",
        "bash scripts/test-chain-hook.sh",
    ):
        assert required in run_text, required


def test_validate_skills_script_consolidates_all_authoring_and_isolation_checks_outside_integration_gate() -> None:
    if not VALIDATE_SKILLS_SCRIPT.is_file():
        pytest.skip(f"no source checkout: {VALIDATE_SKILLS_SCRIPT} is absent")

    mode = VALIDATE_SKILLS_SCRIPT.stat().st_mode
    assert mode & stat.S_IXUSR, "scripts/validate-skills.sh must be executable"

    text = VALIDATE_SKILLS_SCRIPT.read_text(encoding="utf-8")
    assert "packagefeedproxy" not in text
    for required in _REQUIRED_VALIDATE_CHECKS:
        assert required in text, f"scripts/validate-skills.sh omitted {required!r}"
    # Avoid running the 6 model suites twice now that test-model-acceptance.py runs them fail-closed.
    for deduplicated in (
        "scripts/test-model-decisions.py",
        "scripts/test-model-family.py",
        "scripts/test-model-scorecard.py",
        "scripts/test-model-roster.py",
        "scripts/test-model-routing.py",
        "scripts/test-model-routing-apply.py",
    ):
        assert deduplicated not in text, (
            f"scripts/validate-skills.sh double-runs {deduplicated!r} beside test-model-acceptance.py"
        )

    # Integration gate rows in AGENTS.md must stay offline and free of Node/Ruby/authoring suites.
    agents_text = (REPOSITORY_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    gate_commands = [loop.command for loop in parse_feedback_loops(agents_text)]
    assert gate_commands
    for cmd in gate_commands:
        for forbidden in ("validate-skills.sh", "build-readme.mjs", "lint-skills.rb", "npx", "ruby"):
            assert forbidden not in cmd, (
                f"Integration gate row {cmd!r} must not require {forbidden!r}"
            )


def test_validate_skills_fails_closed_when_authoring_toolchain_is_missing(
    tmp_path: Path,
) -> None:
    if not VALIDATE_SKILLS_SCRIPT.is_file():
        pytest.skip(f"no source checkout: {VALIDATE_SKILLS_SCRIPT} is absent")
    bash_bin = shutil.which("bash")
    if bash_bin is None:  # pragma: no cover
        pytest.skip("bash unavailable")

    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    completed = subprocess.run(
        [bash_bin, str(VALIDATE_SKILLS_SCRIPT)],
        cwd=REPOSITORY_ROOT,
        env={
            "PATH": str(empty_bin),
            "HOME": str(tmp_path / "home"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 2
    assert "missing required authoring tool(s)" in completed.stderr
    for tool in ("git", "ruby", "node", "npm", "npx", "python3", "jq"):
        assert tool in completed.stderr


def test_validate_skills_fails_closed_when_runtime_python_or_copilot_reader_is_missing_or_incompatible(
    tmp_path: Path,
) -> None:
    if not VALIDATE_SKILLS_SCRIPT.is_file():
        pytest.skip(f"no source checkout: {VALIDATE_SKILLS_SCRIPT} is absent")
    for tool in ("bash", "git", "ruby", "node", "npm", "npx", "python3", "jq"):
        if shutil.which(tool) is None:  # pragma: no cover
            pytest.skip(f"{tool} unavailable on this host")

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_CONFIG_")
        and k not in {
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "MODEL_ROUTING_RUNTIME_SOURCE",
            "MODEL_ROSTER_REAL_SOURCE",
            "MODEL_ROUTING_RUNTIME_PYTHON",
            "MODEL_ROUTING_COPILOT",
        }
    }
    base_bin = tmp_path / "base-bin"
    base_bin.mkdir()
    for tool in ("bash", "sh", "git", "ruby", "node", "npm", "npx", "python3", "jq", "mkdir", "rm", "dirname"):
        resolved = shutil.which(tool)
        if resolved is not None:
            (base_bin / tool).symlink_to(resolved)

    # 1. Missing runtime Python path fails closed (exit 2) rather than letting @skipUnless pass.
    missing_py = subprocess.run(
        ["bash", str(VALIDATE_SKILLS_SCRIPT)],
        cwd=REPOSITORY_ROOT,
        env={
            **clean_env,
            "PATH": str(base_bin),
            "HOME": str(tmp_path / "home-1"),
            "XDG_CACHE_HOME": str(tmp_path / "cache-1"),
            "MODEL_ROUTING_RUNTIME_PYTHON": str(tmp_path / "absent-python"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing_py.returncode == 2
    assert "missing prepared runtime Python" in missing_py.stderr

    # 2. Runtime Python lacking `copilot` or `git_loopy` import fails closed (exit 2).
    bare_py = tmp_path / "bare-python"
    bare_py.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    bare_py.chmod(0o755)
    bad_py = subprocess.run(
        ["bash", str(VALIDATE_SKILLS_SCRIPT)],
        cwd=REPOSITORY_ROOT,
        env={
            **clean_env,
            "PATH": str(base_bin),
            "HOME": str(tmp_path / "home-2"),
            "XDG_CACHE_HOME": str(tmp_path / "cache-2"),
            "MODEL_ROUTING_RUNTIME_PYTHON": str(bare_py),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_py.returncode == 2
    assert "cannot import both git_loopy and copilot" in bad_py.stderr

    # 3. Missing Copilot CLI on PATH (and unset MODEL_ROUTING_COPILOT) fails closed (exit 2).
    ok_py = tmp_path / "ok-python"
    ok_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    ok_py.chmod(0o755)
    missing_cli = subprocess.run(
        ["bash", str(VALIDATE_SKILLS_SCRIPT)],
        cwd=REPOSITORY_ROOT,
        env={
            **clean_env,
            "PATH": str(base_bin),
            "HOME": str(tmp_path / "home-3"),
            "XDG_CACHE_HOME": str(tmp_path / "cache-3"),
            "MODEL_ROUTING_RUNTIME_PYTHON": str(ok_py),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing_cli.returncode == 2
    assert "missing prepared Copilot CLI reader" in missing_cli.stderr

    # 4. Old Copilot CLI (e.g. 1.0.75 shape lacking `--disable-client-telemetry` / `config subagents.agents`) fails closed.
    old_cli = tmp_path / "old-copilot"
    old_cli.write_text(
        "#!/bin/sh\n"
        "echo \"error: unknown option '--disable-client-telemetry'\" >&2\n"
        "exit 1\n",
        encoding="utf-8",
    )
    old_cli.chmod(0o755)
    bad_cli = subprocess.run(
        ["bash", str(VALIDATE_SKILLS_SCRIPT)],
        cwd=REPOSITORY_ROOT,
        env={
            **clean_env,
            "PATH": str(base_bin),
            "HOME": str(tmp_path / "home-4"),
            "XDG_CACHE_HOME": str(tmp_path / "cache-4"),
            "MODEL_ROUTING_RUNTIME_PYTHON": str(ok_py),
            "MODEL_ROUTING_COPILOT": str(old_cli),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_cli.returncode == 2
    assert "does not support offline 'config subagents.agents'" in bad_cli.stderr


def test_validate_skills_fails_closed_on_missing_inputs_and_stale_generated_resources(
    tmp_path: Path,
) -> None:
    if not VALIDATE_SKILLS_SCRIPT.is_file():
        pytest.skip(f"no source checkout: {VALIDATE_SKILLS_SCRIPT} is absent")
    for tool in ("bash", "git", "ruby", "node", "npm", "npx", "python3", "jq"):
        if shutil.which(tool) is None:  # pragma: no cover
            pytest.skip(f"{tool} unavailable on this host")

    # Build a minimal disposable repo to prove missing docs/skills/ and missing chain hook
    # fail closed rather than silently skipping when absent.
    repo = tmp_path / "disposable-repo"
    (repo / "scripts").mkdir(parents=True)
    for script_name in ("validate-skills.sh", "lint-skills.rb", "validate-chain-hook.py"):
        shutil.copy2(REPOSITORY_ROOT / "scripts" / script_name, repo / "scripts" / script_name)

    (repo / "git-loopy" / "python" / "git_loopy").mkdir(parents=True)
    ok_py = tmp_path / "stub-runtime-python"
    ok_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    ok_py.chmod(0o755)
    ok_cli = tmp_path / "stub-copilot"
    ok_cli.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        '  *"config subagents.agents"*) printf "{}\\n" ;;\n'
        '  *"skill list --json"*) printf "[]\\n" ;;\n'
        '  *) printf "GitHub Copilot CLI 1.0.125.\\n" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    ok_cli.chmod(0o755)

    (repo / "skills" / "tdd").mkdir(parents=True)
    (repo / "skills" / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Test skill.\nmodel: gpt-6.1-sol\neffort: low\ncontext: 272K\n---\n\n# TDD\n",
        encoding="utf-8",
    )
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], env=clean_env, check=True)

    # Stop right after the header/docs/hook block by stubbing sync-shared-skill-resources.py
    # to fail on stale generated output too, so the script completes fast without running the 49-Skill installer.
    (repo / "scripts" / "sync-shared-skill-resources.py").write_text(
        "import sys\nsys.stderr.write('shared Skill resource drift detected: stale target\\n')\nraise SystemExit(1)\n",
        encoding="utf-8",
    )
    for stub in (
        "scripts/sync-model-inventory.py",
        "scripts/validate-profile-roles.py",
        "scripts/test-lint-skills.py",
        "scripts/test-chain-entry.py",
        "scripts/test-target-holders.py",
        "scripts/test-skill-runtime.py",
        "scripts/test-plan-handoff.py",
        "scripts/test-planning-guidance.py",
        "scripts/test-execution-contracts.py",
        "scripts/test-sync-branch.py",
        "scripts/test-model-acceptance.py",
        "scripts/test-profile-roles.py",
        "scripts/test-worktree-sessions.py",
        "scripts/test-upstream-sync.py",
        "scripts/test-load-guidance.py",
        "scripts/test-implement-spec.py",
        "scripts/test-skill-sync.py",
        "scripts/test-pr-guidance.py",
        "scripts/test-chief-of-staff.py",
        "scripts/test-retro.py",
        "scripts/test-standalone-installer.py",
        "scripts/test-interview-skills.py",
        "scripts/test-delivery-skills.py",
        "scripts/test-planning-skills.py",
        "scripts/test-tool-skills.py",
    ):
        target = repo / stub
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("raise SystemExit(0)\n", encoding="utf-8")
    for sh_stub in (
        "scripts/test-chain.sh",
        "scripts/test-sweep.sh",
        "scripts/test-link-skills.sh",
        "scripts/test-chain-hook.sh",
        "scripts/test-hook-log.sh",
        "scripts/test-review-clean-record.sh",
        "scripts/test-handoff.sh",
    ):
        target = repo / sh_stub
        target.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        target.chmod(0o755)
    (repo / "skills" / "model-scorecard" / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / "skills" / "model-scorecard" / "scripts" / "sync_skill_headers.py").write_text(
        "raise SystemExit(0)\n", encoding="utf-8"
    )
    (repo / "scripts" / "build-readme.mjs").write_text("process.exit(0);\n", encoding="utf-8")
    (repo / "scripts" / "standalone_installer_harness.py").write_text(
        "def verify_complete_public_coverage(repo, ledger):\n"
        "    return {'selectable_skills': 1, 'exercised_modes': 1}\n",
        encoding="utf-8",
    )

    isolated_home = tmp_path / "iso-home"
    isolated_cache = tmp_path / "iso-cache"
    completed = subprocess.run(
        ["bash", str(repo / "scripts" / "validate-skills.sh")],
        cwd=repo,
        env={
            **clean_env,
            "HOME": str(isolated_home),
            "XDG_CACHE_HOME": str(isolated_cache),
            "MODEL_ROSTER_REAL_SOURCE": str(repo),
            "MODEL_ROUTING_RUNTIME_SOURCE": str(repo),
            "MODEL_ROUTING_RUNTIME_PYTHON": str(ok_py),
            "MODEL_ROUTING_COPILOT": str(ok_cli),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode != 0
    assert "missing required Skill documentation directory: docs/skills/" in completed.stderr
    assert "missing required chain hook configuration: .github/hooks/git-loopy-chain.json" in completed.stderr
    assert "shared Skill resource drift detected: stale target" in completed.stderr
