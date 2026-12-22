#!/usr/bin/env python3
"""Scripted client runner exercising isolated nested, tool-backed, model and browser Skills (#1074).

Executes strictly from an already-installed standalone Skill directory in a
disposable consumer project with no Runner (`git-loopy`), sibling Skills,
personal helpers, source checkout or live cloud/model calls.

Every workflow parses and executes the actual installed Skill resources
(`SKILL.md`, sub-skill guides, reference documents, `template.sh`, `.sh`/`.ps1`
deployment and capacity scripts, and `.py` model-family scripts) against
stateful substitute external services and tools so missing, corrupted or drifted
packaged files fail closed with an actionable diagnostic rather than silently
passing via prompt-string checks or reaching outside the installed package.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Mapping, Sequence


class ToolSkillClientError(RuntimeError):
    """Raised when an installed nested/tool-backed Skill is incomplete, drifted or missing prerequisites."""


_GENERATED_MD_BANNER_PREFIX = "<!-- Generated from `"
_GENERATED_SCRIPT_BANNER_PREFIX = "# Generated from `"


def assert_strict_single_install(skill_dir: Path, expected_name: str) -> None:
    """Confirm only `expected_name` is installed and no `git-loopy` Runner is on PATH."""
    if not skill_dir.is_dir():
        raise ToolSkillClientError(f"installed Skill directory missing: {skill_dir}")
    if shutil.which("git-loopy") is not None:
        raise ToolSkillClientError("Runner executable `git-loopy` must not be available in standalone proof")
    siblings = sorted(
        child.name
        for child in skill_dir.parent.iterdir()
        if (child.is_dir() or child.is_symlink()) and not child.name.startswith(".")
    )
    if siblings != [expected_name]:
        raise ToolSkillClientError(
            f"expected only {expected_name!r} installed under {skill_dir.parent}, found {siblings!r}"
        )


def read_packaged_file(
    skill_dir: Path,
    relpath: str,
    *,
    generated_md: bool = False,
    generated_script: bool = False,
    expected_sha256: str | None = None,
) -> str:
    """Read a regular file strictly inside `skill_dir`, checking generated provenance/digest when requested."""
    resolved_root = skill_dir.resolve()
    target = skill_dir / relpath
    if target.is_symlink() or not target.is_file():
        raise ToolSkillClientError(f"missing-packaged-resource:{skill_dir.name}/{relpath}")
    resolved = target.resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ToolSkillClientError(f"escaped-packaged-resource:{skill_dir.name}/{relpath}") from exc
    raw = resolved.read_bytes()
    text = raw.decode("utf-8")
    if generated_md:
        if text.lstrip().startswith("---"):
            raise ToolSkillClientError(f"leaked-skill-frontmatter:{skill_dir.name}/{relpath}")
        if not text.startswith(_GENERATED_MD_BANNER_PREFIX):
            raise ToolSkillClientError(f"missing-generated-provenance:{skill_dir.name}/{relpath}")
    if generated_script and _GENERATED_SCRIPT_BANNER_PREFIX not in text:
        raise ToolSkillClientError(f"missing-generated-script-provenance:{skill_dir.name}/{relpath}")
    if expected_sha256 is not None:
        actual = hashlib.sha256(raw).hexdigest()
        if actual != expected_sha256:
            raise ToolSkillClientError(
                f"stale-packaged-resource:{skill_dir.name}/{relpath}:{actual[:12]}!={expected_sha256[:12]}"
            )
    return text


def _run_tool(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(a) for a in argv],
        cwd=str(cwd),
        env=dict(env),
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
    )


def _require_executable(tool_name: str, env: Mapping[str, str]) -> str:
    found = shutil.which(tool_name, path=env.get("PATH"))
    if found is None:
        raise ToolSkillClientError(f"missing-prerequisite:tool:{tool_name}")
    return found


def _parse_arm_project_id(resource_id: str | None) -> dict[str, str]:
    if not resource_id or not resource_id.strip():
        raise ToolSkillClientError("missing-prerequisite:config:PROJECT_RESOURCE_ID")
    m = re.fullmatch(
        r"/subscriptions/([^/]+)/resourceGroups/([^/]+)/providers/Microsoft\.CognitiveServices/accounts/([^/]+)/projects/([^/?]+)",
        resource_id.strip(),
    )
    if m is None:
        raise ToolSkillClientError(f"invalid-config:PROJECT_RESOURCE_ID:{resource_id}")
    return {
        "subscription": m.group(1),
        "resource_group": m.group(2),
        "account": m.group(3),
        "project": m.group(4),
    }


def _check_az_auth(cwd: Path, env: Mapping[str, str]) -> str:
    az_bin = _require_executable("az", env)
    proc = _run_tool([az_bin, "account", "show", "--query", "id", "-o", "tsv"], cwd=cwd, env=env)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        if "permission" in detail.lower() or "forbidden" in detail.lower() or "unauthorized" in detail.lower():
            raise ToolSkillClientError(f"missing-permission:az:{detail}")
        raise ToolSkillClientError(f"missing-auth:az:{detail or 'az login required'}")
    sub_id = proc.stdout.strip()
    if not sub_id:
        raise ToolSkillClientError("missing-auth:az:no active subscription")
    return sub_id


# ---------------------------------------------------------------------------
# 1. Microsoft Learn Docs & Code Reference (`microsoft-docs`, `microsoft-code-reference`)
# ---------------------------------------------------------------------------


def run_microsoft_learn_workflow(
    *,
    skill_dir: Path,
    skill_name: str,  # "microsoft-docs" | "microsoft-code-reference"
    mode: str,  # "mcp-lookup" | "cli-fallback"
    query: str,
    language: str | None = None,
    fetch_url: str | None = None,
    mcp_driver: Path | None = None,
    project_dir: Path,
    env: Mapping[str, str],
) -> dict:
    """Exercise `microsoft-docs` and `microsoft-code-reference` in MCP and `mslearn` CLI fallback modes."""
    if skill_name not in {"microsoft-docs", "microsoft-code-reference"}:
        raise ValueError(f"unexpected skill_name {skill_name!r}")
    if mode not in {"mcp-lookup", "cli-fallback"}:
        raise ValueError(f"unsupported mode {mode!r}")

    assert_strict_single_install(skill_dir, skill_name)
    prompt = read_packaged_file(skill_dir, "SKILL.md")
    read_packaged_file(skill_dir, "LICENSE")

    required_tools = ["microsoft_docs_search", "microsoft_docs_fetch"]
    if skill_name == "microsoft-code-reference":
        required_tools.append("microsoft_code_sample_search")
    for marker in (*required_tools, "mslearn search", "mslearn fetch"):
        if marker not in prompt:
            raise ToolSkillClientError(f"{skill_name}/SKILL.md missing required contract marker {marker!r}")
    if skill_name == "microsoft-code-reference" and "mslearn code-search" not in prompt:
        raise ToolSkillClientError("microsoft-code-reference/SKILL.md missing `mslearn code-search` mapping")

    if mode == "mcp-lookup":
        if mcp_driver is None or not mcp_driver.is_file():
            raise ToolSkillClientError("missing-prerequisite:mcp:microsoft-learn-mcp")
        search_proc = _run_tool([str(mcp_driver), "microsoft_docs_search", query], cwd=project_dir, env=env)
        if search_proc.returncode != 0:
            raise ToolSkillClientError(f"mcp-error:{(search_proc.stderr or search_proc.stdout).strip()}")
        search_hits = json.loads(search_proc.stdout)
        result: dict = {
            "skill": skill_name,
            "mode": mode,
            "transport": "mcp",
            "search_hits": search_hits,
        }
        target_url = fetch_url or (search_hits[0]["url"] if search_hits else None)
        if target_url:
            fetch_proc = _run_tool([str(mcp_driver), "microsoft_docs_fetch", target_url], cwd=project_dir, env=env)
            if fetch_proc.returncode != 0:
                raise ToolSkillClientError(f"mcp-error:{(fetch_proc.stderr or fetch_proc.stdout).strip()}")
            result["fetched_page"] = json.loads(fetch_proc.stdout)
        if skill_name == "microsoft-code-reference":
            lang = language or "python"
            code_proc = _run_tool(
                [str(mcp_driver), "microsoft_code_sample_search", query, lang],
                cwd=project_dir,
                env=env,
            )
            if code_proc.returncode != 0:
                raise ToolSkillClientError(f"mcp-error:{(code_proc.stderr or code_proc.stdout).strip()}")
            result["code_samples"] = json.loads(code_proc.stdout)
        return result

    # CLI fallback (`mslearn`), never auto-installing packages!
    mslearn_bin = shutil.which("mslearn", path=env.get("PATH"))
    if mslearn_bin is None:
        raise ToolSkillClientError("missing-prerequisite:tool:mslearn")

    search_cmd = [mslearn_bin, "search", query, "--json"]
    search_proc = _run_tool(search_cmd, cwd=project_dir, env=env)
    if search_proc.returncode != 0:
        raise ToolSkillClientError(f"cli-error:mslearn:{(search_proc.stderr or search_proc.stdout).strip()}")
    search_hits = json.loads(search_proc.stdout)
    out: dict = {
        "skill": skill_name,
        "mode": mode,
        "transport": "mslearn-cli",
        "search_hits": search_hits,
    }
    target_url = fetch_url or (search_hits[0]["url"] if search_hits else None)
    if target_url:
        fetch_cmd = [mslearn_bin, "fetch", target_url, "--section", "Overview", "--max-chars", "2000"]
        fetch_proc = _run_tool(fetch_cmd, cwd=project_dir, env=env)
        if fetch_proc.returncode != 0:
            raise ToolSkillClientError(f"cli-error:mslearn:{(fetch_proc.stderr or fetch_proc.stdout).strip()}")
        out["fetched_markdown"] = fetch_proc.stdout.strip()
    if skill_name == "microsoft-code-reference":
        lang = language or "python"
        code_proc = _run_tool(
            [mslearn_bin, "code-search", query, "--language", lang, "--json"],
            cwd=project_dir,
            env=env,
        )
        if code_proc.returncode != 0:
            raise ToolSkillClientError(f"cli-error:mslearn:{(code_proc.stderr or code_proc.stdout).strip()}")
        out["code_samples"] = json.loads(code_proc.stdout)
    return out


# ---------------------------------------------------------------------------
# 2. Browser Automation (`playwright-cli`)
# ---------------------------------------------------------------------------


def run_playwright_cli_workflow(
    *,
    skill_dir: Path,
    mode: str,  # "browser-automation" | "named-sessions"
    url: str,
    project_dir: Path,
    env: Mapping[str, str],
    session_names: Sequence[str] = ("auth", "public"),
    allow_interaction: bool = True,
) -> dict:
    """Exercise standalone `playwright-cli` in default browser-automation and named-sessions modes."""
    if mode not in {"browser-automation", "named-sessions"}:
        raise ValueError(f"unsupported playwright-cli mode {mode!r}")

    assert_strict_single_install(skill_dir, "playwright-cli")
    prompt = read_packaged_file(skill_dir, "SKILL.md")
    read_packaged_file(skill_dir, "LICENSE")
    # Every packaged reference guide must be present inside the installed skill!
    for ref_rel in (
        "references/request-mocking.md",
        "references/running-code.md",
        "references/session-management.md",
        "references/storage-state.md",
        "references/test-generation.md",
        "references/tracing.md",
        "references/video-recording.md",
    ):
        read_packaged_file(skill_dir, ref_rel)

    if not allow_interaction:
        raise ToolSkillClientError("missing-permission:browser-interaction-denied")

    pw_bin = _require_executable("playwright-cli", env)
    if "playwright-cli -s=" not in prompt or "playwright-cli snapshot" not in prompt:
        raise ToolSkillClientError("playwright-cli/SKILL.md missing required CLI command guidance")

    if mode == "browser-automation":
        steps = [
            [pw_bin, "open", url],
            [pw_bin, "route", "**/api/items", "--body=[{\"id\":1}]", "--content-type=application/json"],
            [pw_bin, "fill", "e1", "user@example.com"],
            [pw_bin, "click", "e2"],
            [pw_bin, "snapshot", "--filename=after-login.yaml"],
            [pw_bin, "state-save", "auth-state.json"],
            [pw_bin, "tracing-start"],
            [pw_bin, "tracing-stop"],
            [pw_bin, "close"],
        ]
        for cmd in steps:
            proc = _run_tool(cmd, cwd=project_dir, env=env)
            if proc.returncode != 0:
                raise ToolSkillClientError(f"playwright-cli-error:{(proc.stderr or proc.stdout).strip()}")
        snap_file = project_dir / "after-login.yaml"
        state_file = project_dir / "auth-state.json"
        if not snap_file.is_file() or not state_file.is_file():
            raise ToolSkillClientError("playwright-cli workflow did not materialize snapshot and storage state")
        return {
            "mode": mode,
            "snapshot": snap_file.read_text(encoding="utf-8"),
            "storage_state": json.loads(state_file.read_text(encoding="utf-8")),
        }

    # `named-sessions` mode: independent cookies/storage per `-s=<name>`, `list`, and `close-all` + `delete-data`.
    if len(session_names) < 2:
        raise ValueError("named-sessions mode requires at least two session names")
    s1, s2 = session_names[0], session_names[1]
    cmds = [
        [pw_bin, f"-s={s1}", "open", f"{url}/login", "--persistent"],
        [pw_bin, f"-s={s1}", "cookie-set", "session_token", f"tok-{s1}"],
        [pw_bin, f"-s={s2}", "open", f"{url}/public", "--persistent"],
        [pw_bin, f"-s={s2}", "cookie-set", "session_token", f"tok-{s2}"],
    ]
    for cmd in cmds:
        proc = _run_tool(cmd, cwd=project_dir, env=env)
        if proc.returncode != 0:
            raise ToolSkillClientError(f"playwright-cli-error:{(proc.stderr or proc.stdout).strip()}")

    c1 = json.loads(_run_tool([pw_bin, f"-s={s1}", "cookie-get", "session_token"], cwd=project_dir, env=env).stdout)
    c2 = json.loads(_run_tool([pw_bin, f"-s={s2}", "cookie-get", "session_token"], cwd=project_dir, env=env).stdout)
    listed = json.loads(_run_tool([pw_bin, "list"], cwd=project_dir, env=env).stdout)
    for cleanup_cmd in (
        [pw_bin, "close-all"],
        [pw_bin, f"-s={s1}", "delete-data"],
        [pw_bin, f"-s={s2}", "delete-data"],
    ):
        proc = _run_tool(cleanup_cmd, cwd=project_dir, env=env)
        if proc.returncode != 0:
            raise ToolSkillClientError(f"playwright-cli-cleanup-error:{(proc.stderr or proc.stdout).strip()}")

    return {
        "mode": mode,
        "sessions_listed": listed,
        "session_cookies": {s1: c1["value"], s2: c2["value"]},
    }


# ---------------------------------------------------------------------------
# 3. Interactive Bash Wizard (`wizard`)
# ---------------------------------------------------------------------------


def run_wizard_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    env: Mapping[str, str],
    confirm_stages: bool = True,
    execute_script: bool = True,
    user_inputs: Sequence[str] = (),
) -> dict:
    """Author and verify an interactive bash wizard from packaged `template.sh`, then execute with substitute `gh`/`open`."""
    assert_strict_single_install(skill_dir, "wizard")
    prompt = read_packaged_file(skill_dir, "SKILL.md")
    template_text = read_packaged_file(skill_dir, "template.sh")
    read_packaged_file(skill_dir, "LICENSE")

    marker = "# STAGES: author this section."
    if marker not in template_text or "run_wizard() {" not in template_text:
        raise ToolSkillClientError("wizard/template.sh missing STAGES marker or run_wizard() entrypoint")
    if "Don't touch the library above the marker." not in prompt:
        raise ToolSkillClientError("wizard/SKILL.md missing library immutability rule")

    # Scope from project's `.env.example` and `.github/workflows/*.yml`.
    env_example = project_dir / ".env.example"
    workflow_dir = project_dir / ".github" / "workflows"
    env_keys: list[str] = []
    if env_example.is_file():
        for line in env_example.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                env_keys.append(stripped.split("=", 1)[0].strip())
    ci_secrets: set[str] = set()
    ci_vars: set[str] = set()
    if workflow_dir.is_dir():
        for wf in sorted(workflow_dir.glob("*.yml")):
            wf_txt = wf.read_text(encoding="utf-8")
            ci_secrets.update(re.findall(r"secrets\.([A-Z0-9_]+)", wf_txt))
            ci_vars.update(re.findall(r"vars\.([A-Z0-9_]+)", wf_txt))

    if not env_keys and not ci_secrets:
        raise ToolSkillClientError("missing-prerequisite:project-manual-setup-inputs")

    if not confirm_stages:
        return {
            "mode": "interactive-bash-wizard",
            "status": "awaiting-stage-confirmation",
            "proposed_env_keys": env_keys,
            "proposed_ci_secrets": sorted(ci_secrets),
        }

    # Preserve library above STAGES byte-for-byte!
    library_prefix = template_text.split(marker, 1)[0]
    stages_body = [
        marker,
        "",
        "run_wizard() {",
        "",
        "TOTAL_STAGES=2",
        "",
        'banner "Service credential setup"',
        "",
        'stage "Portal: Public endpoint & variable"',
        'say "Copy the service region and endpoint from the dashboard."',
        'open_url "https://portal.example.invalid/settings"',
        'ask SERVICE_ENDPOINT "Paste service endpoint:"',
        'write_env SERVICE_ENDPOINT "$SERVICE_ENDPOINT"',
    ]
    for var_name in sorted(ci_vars):
        stages_body.append(f'set_var {var_name} "$SERVICE_ENDPOINT"')
    stages_body.extend(
        [
            "",
            'stage "Portal: API secret"',
            'open_url "https://portal.example.invalid/keys"',
            'if confirm "Rotate and store CI secret now?"; then',
            '  ask_secret SERVICE_API_KEY "Paste secret key:"',
            '  write_env SERVICE_API_KEY "$SERVICE_API_KEY"',
        ]
    )
    for sec_name in sorted(ci_secrets):
        stages_body.append(f'  set_secret {sec_name} "$SERVICE_API_KEY"')
    stages_body.extend(
        [
            "fi",
            "",
            "finish",
            "}",
            "",
            'run_wizard "$@"; exit',
            "",
        ]
    )

    out_script = project_dir / "scripts" / "setup-wizard.sh"
    out_script.parent.mkdir(parents=True, exist_ok=True)
    rendered = library_prefix + "\n".join(stages_body)
    out_script.write_text(rendered, encoding="utf-8")
    out_script.chmod(0o755)

    # Verify library prefix was untouched and `bash -n` passes.
    assert out_script.read_text(encoding="utf-8").startswith(library_prefix)
    bash_bin = _require_executable("bash", env)
    syntax = _run_tool([bash_bin, "-n", str(out_script)], cwd=project_dir, env=env)
    if syntax.returncode != 0:
        raise ToolSkillClientError(f"wizard-syntax-error:{syntax.stderr.strip()}")

    exec_summary: dict = {}
    if execute_script:
        feed_stdin = "\n".join(user_inputs) + "\n"
        run_proc = _run_tool([bash_bin, str(out_script)], cwd=project_dir, env=env, input_text=feed_stdin)
        if run_proc.returncode != 0:
            raise ToolSkillClientError(f"wizard-runtime-error:{(run_proc.stderr or run_proc.stdout).strip()}")
        env_file = Path(env.get("ENV_FILE", str(project_dir / ".env")))
        exec_summary = {
            "stdout": run_proc.stdout,
            "env_written": env_file.read_text(encoding="utf-8") if env_file.is_file() else "",
            "env_mode": (env_file.stat().st_mode & 0o777) if env_file.is_file() else None,
        }

    return {
        "mode": "interactive-bash-wizard",
        "status": "generated",
        "script_path": str(out_script),
        "ci_secrets": sorted(ci_secrets),
        "ci_vars": sorted(ci_vars),
        **exec_summary,
    }


# ---------------------------------------------------------------------------
# 4. Nested Foundry Model-Deployment Family (`capacity`, `preset`, `customize`, `deploy-model`)
# ---------------------------------------------------------------------------


def run_capacity_standalone(
    *,
    skill_dir: Path,
    mode: str,  # "single-project" | "multi-project"
    model_name: str,
    model_version: str | None,
    min_capacity: int,
    confirm_project: str | None,
    project_dir: Path,
    env: Mapping[str, str],
    expected_digests: Mapping[str, str] | None = None,
    use_pwsh: bool = False,
) -> dict:
    """Exercise standalone `capacity` without parent `deploy-model` or `microsoft-foundry` installed."""
    if mode not in {"single-project", "multi-project"}:
        raise ValueError(f"unsupported capacity mode {mode!r}")

    assert_strict_single_install(skill_dir, "capacity")
    read_packaged_file(skill_dir, "SKILL.md")
    read_packaged_file(skill_dir, "LICENSE")
    # Verify generated private quota & project-selection guides exist and match digests!
    for rel in (
        "references/project-selection.md",
        "references/quota/quota.md",
        "references/quota/references/workflows.md",
        "references/quota/references/error-resolution.md",
        "references/quota/references/troubleshooting.md",
        "references/quota/references/optimization.md",
        "references/quota/references/capacity-planning.md",
        "references/quota/references/ptu-guide.md",
    ):
        read_packaged_file(
            skill_dir,
            rel,
            generated_md=True,
            expected_sha256=(expected_digests or {}).get(rel),
        )
    for script_rel in (
        "scripts/query_capacity.sh",
        "scripts/discover_and_rank.sh",
        "scripts/query_capacity.ps1",
        "scripts/discover_and_rank.ps1",
    ):
        read_packaged_file(skill_dir, script_rel)

    _check_az_auth(project_dir, env)
    if not use_pwsh:
        _require_executable("jq", env)
        _require_executable("python3", env)
        bash_bin = _require_executable("bash", env)
        if not model_version:
            ver_proc = _run_tool(
                [bash_bin, str(skill_dir / "scripts/query_capacity.sh"), model_name],
                cwd=project_dir,
                env=env,
            )
            if ver_proc.returncode != 0:
                raise ToolSkillClientError(f"capacity-version-query-failed:{ver_proc.stderr or ver_proc.stdout}")
            m_ver = re.findall(r"\b20\d{2}-\d{2}-\d{2}\b", ver_proc.stdout)
            if not m_ver:
                raise ToolSkillClientError(f"no-model-versions-found:{model_name}")
            model_version = m_ver[0]
        rank_proc = _run_tool(
            [bash_bin, str(skill_dir / "scripts/discover_and_rank.sh"), model_name, model_version, str(min_capacity)],
            cwd=project_dir,
            env=env,
        )
    else:
        pwsh_bin = _require_executable("pwsh", env)
        resolved_ver = model_version or "2025-01-31"
        rank_proc = _run_tool(
            [
                pwsh_bin,
                "-NoLogo",
                "-NoProfile",
                "-File",
                str(skill_dir / "scripts/discover_and_rank.ps1"),
                "-ModelName",
                model_name,
                "-ModelVersion",
                resolved_ver,
                "-MinCapacity",
                str(min_capacity),
            ],
            cwd=project_dir,
            env=env,
        )
        model_version = resolved_ver

    if rank_proc.returncode != 0:
        raise ToolSkillClientError(f"capacity-discovery-failed:{(rank_proc.stderr or rank_proc.stdout).strip()}")

    ranked_output = rank_proc.stdout
    quota_exhausted = "With quota: 0" in ranked_output or "Regions with capacity: 0" in ranked_output
    if quota_exhausted:
        quota_guidance = read_packaged_file(skill_dir, "references/quota/quota.md", generated_md=True)
        return {
            "mode": mode,
            "status": "quota-exhausted",
            "ranked_output": ranked_output,
            "quota_remediation_loaded": "Request Quota Increase" in quota_guidance,
            "deployed": False,
        }

    if confirm_project is None:
        return {
            "mode": mode,
            "status": "awaiting-project-confirmation",
            "ranked_output": ranked_output,
            "optional_next_skills": ["/preset", "/customize"],
            "deployed": False,
        }

    return {
        "mode": mode,
        "status": "ready-for-handoff",
        "model_version": model_version,
        "confirmed_project": confirm_project,
        "ranked_output": ranked_output,
        "optional_next_skills": ["/preset", "/customize"],
        "deployed": False,
    }


def _execute_preset_core(
    *,
    preset_root: Path,
    model_name: str,
    model_version: str,
    model_format: str,
    selected_fallback_region: str | None,
    anthropic_industry: str | None,
    confirm_target: bool,
    project_dir: Path,
    env: Mapping[str, str],
    expected_digests: Mapping[str, str] | None = None,
) -> dict:
    read_packaged_file(preset_root, "SKILL.md")
    read_packaged_file(preset_root, "references/workflow.md")
    read_packaged_file(preset_root, "references/preset-workflow.md")
    for rel in (
        "references/project-selection.md",
        "references/quota/quota.md",
        "references/quota/references/workflows.md",
        "references/quota/references/error-resolution.md",
    ):
        read_packaged_file(
            preset_root,
            rel,
            generated_md=True,
            expected_sha256=(expected_digests or {}).get(rel),
        )
    for srel in ("scripts/generate_deployment_name.sh", "scripts/generate_deployment_url.sh"):
        read_packaged_file(
            preset_root,
            srel,
            generated_script=True,
            expected_sha256=(expected_digests or {}).get(srel),
        )

    sub_id = _check_az_auth(project_dir, env)
    bash_bin = _require_executable("bash", env)
    az_bin = _require_executable("az", env)
    _require_executable("xxd", env)

    parsed = _parse_arm_project_id(env.get("PROJECT_RESOURCE_ID"))
    acct_proc = _run_tool(
        [
            az_bin,
            "cognitiveservices",
            "account",
            "show",
            "--name",
            parsed["project"],
            "--resource-group",
            parsed["resource_group"],
            "--query",
            "location",
            "-o",
            "tsv",
        ],
        cwd=project_dir,
        env=env,
    )
    if acct_proc.returncode != 0 or not acct_proc.stdout.strip():
        raise ToolSkillClientError(
            f"missing-project:{parsed['project']}:{(acct_proc.stderr or acct_proc.stdout).strip()}"
        )
    current_region = acct_proc.stdout.strip()

    if not confirm_target:
        return {
            "mode": "optimal-region-preset",
            "status": "awaiting-project-confirmation",
            "project": parsed["project"],
            "region": current_region,
        }

    # Check current region capacity for GlobalStandard
    cap_proc = _run_tool(
        [
            az_bin,
            "rest",
            "--method",
            "GET",
            "--url",
            f"https://management.azure.com/subscriptions/{sub_id}/providers/Microsoft.CognitiveServices/locations/{current_region}/modelCapacities?api-version=2024-10-01&modelFormat={model_format}&modelName={model_name}&modelVersion={model_version}",
        ],
        cwd=project_dir,
        env=env,
    )
    if cap_proc.returncode != 0:
        raise ToolSkillClientError(f"capacity-api-error:{(cap_proc.stderr or cap_proc.stdout).strip()}")
    cap_items = json.loads(cap_proc.stdout).get("value", [])
    current_avail = max(
        [
            int(item["properties"]["availableCapacity"])
            for item in cap_items
            if item.get("properties", {}).get("skuName") == "GlobalStandard"
        ]
        or [0]
    )

    chosen_region = current_region
    chosen_avail = current_avail
    if chosen_avail <= 0:
        all_proc = _run_tool(
            [
                az_bin,
                "rest",
                "--method",
                "GET",
                "--url",
                f"https://management.azure.com/subscriptions/{sub_id}/providers/Microsoft.CognitiveServices/modelCapacities?api-version=2024-10-01&modelFormat={model_format}&modelName={model_name}&modelVersion={model_version}",
            ],
            cwd=project_dir,
            env=env,
        )
        if all_proc.returncode != 0:
            raise ToolSkillClientError(f"capacity-api-error:{(all_proc.stderr or all_proc.stdout).strip()}")
        alternatives = {
            item["location"]: int(item["properties"]["availableCapacity"])
            for item in json.loads(all_proc.stdout).get("value", [])
            if item.get("properties", {}).get("skuName") == "GlobalStandard"
            and int(item.get("properties", {}).get("availableCapacity") or 0) > 0
        }
        if not alternatives:
            quota_doc = read_packaged_file(preset_root, "references/quota/quota.md", generated_md=True)
            raise ToolSkillClientError(
                f"insufficient-quota:all-regions-zero:see-packaged-quota-guide({len(quota_doc)}b)"
            )
        chosen_region = selected_fallback_region or sorted(
            alternatives, key=lambda r: -alternatives[r]
        )[0]
        if chosen_region not in alternatives:
            raise ToolSkillClientError(f"region-unavailable:{chosen_region}")
        chosen_avail = alternatives[chosen_region]

    # Generate collision-safe deployment name via packaged script!
    name_proc = _run_tool(
        [
            bash_bin,
            str(preset_root / "scripts/generate_deployment_name.sh"),
            parsed["account"],
            parsed["resource_group"],
            model_name,
            sub_id,
        ],
        cwd=project_dir,
        env=env,
    )
    if name_proc.returncode != 0:
        raise ToolSkillClientError(f"deployment-name-script-error:{name_proc.stderr or name_proc.stdout}")
    deployment_name = name_proc.stdout.strip()

    if model_format == "OpenAI":
        deploy_capacity = max(50, chosen_avail // 2) if chosen_avail > 50 else chosen_avail
    else:
        deploy_capacity = 1

    if model_format == "Anthropic":
        if not anthropic_industry:
            raise ToolSkillClientError("missing-prerequisite:anthropic-industry-selection-required")
        tenant_proc = _run_tool(
            [
                az_bin,
                "rest",
                "--method",
                "GET",
                "--url",
                "https://management.azure.com/tenants?api-version=2024-11-01",
            ],
            cwd=project_dir,
            env=env,
        )
        tenant = json.loads(tenant_proc.stdout)["value"][0]
        payload = json.dumps(
            {
                "sku": {"name": "GlobalStandard", "capacity": 1},
                "properties": {
                    "model": {"format": "Anthropic", "name": model_name, "version": model_version},
                    "modelProviderData": {
                        "industry": anthropic_industry,
                        "countryCode": tenant["countryCode"],
                        "organizationName": tenant["displayName"],
                    },
                },
            }
        )
        dep_proc = _run_tool(
            [
                az_bin,
                "rest",
                "--method",
                "PUT",
                "--url",
                f"https://management.azure.com/subscriptions/{sub_id}/resourceGroups/{parsed['resource_group']}/providers/Microsoft.CognitiveServices/accounts/{parsed['account']}/deployments/{deployment_name}?api-version=2024-10-01",
                "--body",
                payload,
            ],
            cwd=project_dir,
            env=env,
        )
    else:
        dep_proc = _run_tool(
            [
                az_bin,
                "cognitiveservices",
                "account",
                "deployment",
                "create",
                "--name",
                parsed["account"],
                "--resource-group",
                parsed["resource_group"],
                "--deployment-name",
                deployment_name,
                "--model-name",
                model_name,
                "--model-version",
                model_version,
                "--model-format",
                model_format,
                "--sku-name",
                "GlobalStandard",
                "--sku-capacity",
                str(deploy_capacity),
            ],
            cwd=project_dir,
            env=env,
        )
    if dep_proc.returncode != 0:
        err_text = (dep_proc.stderr or dep_proc.stdout).strip()
        if "forbidden" in err_text.lower() or "unauthorized" in err_text.lower():
            raise ToolSkillClientError(f"missing-permission:deployment-create:{err_text}")
        raise ToolSkillClientError(f"deployment-create-failed:{err_text}")

    # Generate portal URL via packaged `generate_deployment_url.sh`!
    url_proc = _run_tool(
        [
            bash_bin,
            str(preset_root / "scripts/generate_deployment_url.sh"),
            "--subscription",
            sub_id,
            "--resource-group",
            parsed["resource_group"],
            "--foundry-resource",
            parsed["account"],
            "--project",
            parsed["project"],
            "--deployment",
            deployment_name,
        ],
        cwd=project_dir,
        env=env,
    )
    if url_proc.returncode != 0:
        raise ToolSkillClientError(f"portal-url-script-error:{url_proc.stderr or url_proc.stdout}")

    return {
        "mode": "optimal-region-preset",
        "status": "deployed",
        "deployment_name": deployment_name,
        "region": chosen_region,
        "sku": "GlobalStandard",
        "capacity": deploy_capacity,
        "portal_url": url_proc.stdout.strip(),
    }


def run_preset_standalone(
    *,
    skill_dir: Path,
    model_name: str = "gpt-4o",
    model_version: str = "2024-11-20",
    model_format: str = "OpenAI",
    selected_fallback_region: str | None = None,
    anthropic_industry: str | None = None,
    confirm_target: bool = True,
    project_dir: Path,
    env: Mapping[str, str],
    expected_digests: Mapping[str, str] | None = None,
) -> dict:
    """Exercise standalone `preset` without parent `deploy-model` or `microsoft-foundry` installed."""
    assert_strict_single_install(skill_dir, "preset")
    read_packaged_file(skill_dir, "LICENSE")
    return _execute_preset_core(
        preset_root=skill_dir,
        model_name=model_name,
        model_version=model_version,
        model_format=model_format,
        selected_fallback_region=selected_fallback_region,
        anthropic_industry=anthropic_industry,
        confirm_target=confirm_target,
        project_dir=project_dir,
        env=env,
        expected_digests=expected_digests,
    )


def _execute_customize_core(
    *,
    customize_root: Path,
    model_name: str,
    model_version: str,
    model_format: str,
    sku_name: str,
    requested_capacity: int,
    rai_policy: str,
    upgrade_policy: str,
    anthropic_industry: str | None,
    confirm_review: bool,
    project_dir: Path,
    env: Mapping[str, str],
    expected_digests: Mapping[str, str] | None = None,
) -> dict:
    read_packaged_file(customize_root, "SKILL.md")
    read_packaged_file(customize_root, "references/customize-workflow.md")
    read_packaged_file(customize_root, "references/customize-guides.md")
    for rel in (
        "references/project-selection.md",
        "references/quota/quota.md",
        "references/quota/references/ptu-guide.md",
    ):
        read_packaged_file(
            customize_root,
            rel,
            generated_md=True,
            expected_sha256=(expected_digests or {}).get(rel),
        )
    for srel in ("scripts/generate_deployment_name.sh", "scripts/generate_deployment_url.sh"):
        read_packaged_file(
            customize_root,
            srel,
            generated_script=True,
            expected_sha256=(expected_digests or {}).get(srel),
        )

    sub_id = _check_az_auth(project_dir, env)
    az_bin = _require_executable("az", env)
    bash_bin = _require_executable("bash", env)
    _require_executable("xxd", env)
    parsed = _parse_arm_project_id(env.get("PROJECT_RESOURCE_ID"))

    loc_proc = _run_tool(
        [
            az_bin,
            "cognitiveservices",
            "account",
            "show",
            "--name",
            parsed["account"],
            "--resource-group",
            parsed["resource_group"],
            "--query",
            "location",
            "-o",
            "tsv",
        ],
        cwd=project_dir,
        env=env,
    )
    if loc_proc.returncode != 0 or not loc_proc.stdout.strip():
        raise ToolSkillClientError(f"missing-account:{parsed['account']}")
    region = loc_proc.stdout.strip()

    # Phase 6: Dynamic model catalog + subscription quota validation (never hardcoded!)
    catalog_proc = _run_tool(
        [az_bin, "cognitiveservices", "model", "list", "--location", region, "--subscription", sub_id, "-o", "json"],
        cwd=project_dir,
        env=env,
    )
    catalog = json.loads(catalog_proc.stdout)
    supported_skus = {
        sku["name"]
        for item in catalog
        if item.get("model", {}).get("name") == model_name
        and item.get("model", {}).get("version") == model_version
        for sku in item.get("model", {}).get("skus", [])
    }
    if sku_name not in supported_skus:
        raise ToolSkillClientError(f"sku-not-supported:{model_name}:{model_version}:{sku_name}")

    if model_format == "OpenAI":
        usage_proc = _run_tool(
            [az_bin, "cognitiveservices", "usage", "list", "--location", region, "--subscription", sub_id, "-o", "json"],
            cwd=project_dir,
            env=env,
        )
        usages = json.loads(usage_proc.stdout)
        quota_key = f"OpenAI.{sku_name}.{model_name}"
        quota_avail = next(
            (int(u["limit"]) - int(u["currentValue"]) for u in usages if u.get("name", {}).get("value") == quota_key),
            0,
        )
        if quota_avail <= 0:
            raise ToolSkillClientError(f"insufficient-quota:{quota_key}:available=0")

        # Validate min/max/step rules from `references/customize-workflow.md` Phase 7!
        if sku_name == "ProvisionedManaged":
            if requested_capacity < 50 or requested_capacity > min(1000, quota_avail) or requested_capacity % 50 != 0:
                raise ToolSkillClientError(f"invalid-capacity-range:PTU:{requested_capacity}:avail={quota_avail}")
        else:
            if requested_capacity < 1 or requested_capacity > quota_avail:
                raise ToolSkillClientError(f"invalid-capacity-range:TPM:{requested_capacity}:avail={quota_avail}")
        deploy_capacity = requested_capacity
    else:
        deploy_capacity = 1

    name_proc = _run_tool(
        [
            bash_bin,
            str(customize_root / "scripts/generate_deployment_name.sh"),
            parsed["account"],
            parsed["resource_group"],
            model_name,
            sub_id,
        ],
        cwd=project_dir,
        env=env,
    )
    if name_proc.returncode != 0:
        raise ToolSkillClientError(f"deployment-name-error:{name_proc.stderr}")
    deployment_name = name_proc.stdout.strip()

    if not confirm_review:
        return {
            "mode": "guided-custom-deployment",
            "status": "awaiting-review-confirmation",
            "deployment_name": deployment_name,
            "sku": sku_name,
            "capacity": deploy_capacity,
        }

    if model_format == "Anthropic":
        if not anthropic_industry:
            raise ToolSkillClientError("missing-prerequisite:anthropic-industry-selection-required")
        tenant = json.loads(
            _run_tool(
                [az_bin, "rest", "--method", "GET", "--url", "https://management.azure.com/tenants?api-version=2024-11-01"],
                cwd=project_dir,
                env=env,
            ).stdout
        )["value"][0]
        body = json.dumps(
            {
                "sku": {"name": sku_name, "capacity": 1},
                "properties": {
                    "model": {"format": "Anthropic", "name": model_name, "version": model_version},
                    "modelProviderData": {
                        "industry": anthropic_industry,
                        "countryCode": tenant["countryCode"],
                        "organizationName": tenant["displayName"],
                    },
                },
            }
        )
        dep_proc = _run_tool(
            [
                az_bin,
                "rest",
                "--method",
                "PUT",
                "--url",
                f"https://management.azure.com/subscriptions/{sub_id}/resourceGroups/{parsed['resource_group']}/providers/Microsoft.CognitiveServices/accounts/{parsed['account']}/deployments/{deployment_name}?api-version=2024-10-01",
                "--body",
                body,
            ],
            cwd=project_dir,
            env=env,
        )
    else:
        dep_proc = _run_tool(
            [
                az_bin,
                "cognitiveservices",
                "account",
                "deployment",
                "create",
                "--name",
                parsed["account"],
                "--resource-group",
                parsed["resource_group"],
                "--deployment-name",
                deployment_name,
                "--model-name",
                model_name,
                "--model-version",
                model_version,
                "--model-format",
                model_format,
                "--sku-name",
                sku_name,
                "--sku-capacity",
                str(deploy_capacity),
            ],
            cwd=project_dir,
            env=env,
        )
    if dep_proc.returncode != 0:
        raise ToolSkillClientError(f"customize-deploy-failed:{(dep_proc.stderr or dep_proc.stdout).strip()}")

    url_proc = _run_tool(
        [
            bash_bin,
            str(customize_root / "scripts/generate_deployment_url.sh"),
            "--subscription",
            sub_id,
            "--resource-group",
            parsed["resource_group"],
            "--foundry-resource",
            parsed["account"],
            "--project",
            parsed["project"],
            "--deployment",
            deployment_name,
        ],
        cwd=project_dir,
        env=env,
    )
    if url_proc.returncode != 0:
        raise ToolSkillClientError(f"portal-url-error:{url_proc.stderr}")

    return {
        "mode": "guided-custom-deployment",
        "status": "deployed",
        "deployment_name": deployment_name,
        "sku": sku_name,
        "capacity": deploy_capacity,
        "rai_policy": rai_policy if model_format == "OpenAI" else None,
        "upgrade_policy": upgrade_policy if model_format == "OpenAI" else None,
        "portal_url": url_proc.stdout.strip(),
    }


def run_customize_standalone(
    *,
    skill_dir: Path,
    model_name: str = "gpt-4o",
    model_version: str = "2024-11-20",
    model_format: str = "OpenAI",
    sku_name: str = "GlobalStandard",
    requested_capacity: int = 20,
    rai_policy: str = "Microsoft.DefaultV2",
    upgrade_policy: str = "OnceNewDefaultVersionAvailable",
    anthropic_industry: str | None = None,
    confirm_review: bool = True,
    project_dir: Path,
    env: Mapping[str, str],
    expected_digests: Mapping[str, str] | None = None,
) -> dict:
    """Exercise standalone `customize` without parent `deploy-model` or `microsoft-foundry` installed."""
    assert_strict_single_install(skill_dir, "customize")
    read_packaged_file(skill_dir, "LICENSE")
    return _execute_customize_core(
        customize_root=skill_dir,
        model_name=model_name,
        model_version=model_version,
        model_format=model_format,
        sku_name=sku_name,
        requested_capacity=requested_capacity,
        rai_policy=rai_policy,
        upgrade_policy=upgrade_policy,
        anthropic_industry=anthropic_industry,
        confirm_review=confirm_review,
        project_dir=project_dir,
        env=env,
        expected_digests=expected_digests,
    )


def run_deploy_model_router(
    *,
    skill_dir: Path,
    mode: str,  # "preset" | "customize" | "capacity" | "capacity-then-deploy"
    project_dir: Path,
    env: Mapping[str, str],
    confirm_project: bool = True,
    chained_choice: str = "preset",  # "preset" | "customize"
    model_name: str = "gpt-4o",
    model_version: str = "2024-11-20",
    min_capacity: int = 20,
    expected_digests: Mapping[str, str] | None = None,
    standalone_check: bool = True,
) -> dict:
    """Exercise `deploy-model` (installed alone OR inside `microsoft-foundry`) across all 4 modes."""
    if mode not in {"preset", "customize", "capacity", "capacity-then-deploy"}:
        raise ValueError(f"unsupported deploy-model mode {mode!r}")

    if standalone_check:
        assert_strict_single_install(skill_dir, "deploy-model")
    read_packaged_file(skill_dir, "SKILL.md")
    read_packaged_file(skill_dir, "LICENSE")
    read_packaged_file(
        skill_dir,
        "references/quota/quota.md",
        generated_md=True,
        expected_sha256=(expected_digests or {}).get("references/quota/quota.md"),
    )
    # Verify nested sub-skill prompts and scripts remain bundled inside `deploy-model`!
    for sub_rel in (
        "preset/SKILL.md",
        "customize/SKILL.md",
        "capacity/SKILL.md",
        "scripts/generate_deployment_name.sh",
        "scripts/generate_deployment_url.sh",
    ):
        read_packaged_file(skill_dir, sub_rel)

    if mode == "capacity":
        bash_bin = _require_executable("bash", env)
        _check_az_auth(project_dir, env)
        rank_proc = _run_tool(
            [
                bash_bin,
                str(skill_dir / "capacity/scripts/discover_and_rank.sh"),
                model_name,
                model_version,
                str(min_capacity),
            ],
            cwd=project_dir,
            env=env,
        )
        if rank_proc.returncode != 0:
            raise ToolSkillClientError(f"deploy-model-capacity-error:{rank_proc.stderr or rank_proc.stdout}")
        return {
            "mode": mode,
            "routed_to": "capacity",
            "ranked_output": rank_proc.stdout,
        }

    if not confirm_project:
        return {
            "mode": mode,
            "status": "awaiting-project-confirmation",
        }

    if mode == "preset":
        res = _execute_preset_core(
            preset_root=skill_dir / "preset",
            model_name=model_name,
            model_version=model_version,
            model_format="OpenAI",
            selected_fallback_region=None,
            anthropic_industry=None,
            confirm_target=True,
            project_dir=project_dir,
            env=env,
        )
        return {**res, "mode": mode, "routed_to": "preset"}

    if mode == "customize":
        res = _execute_customize_core(
            customize_root=skill_dir / "customize",
            model_name=model_name,
            model_version=model_version,
            model_format="OpenAI",
            sku_name="ProvisionedManaged",
            requested_capacity=100,
            rai_policy="Microsoft.Prompt-Shield",
            upgrade_policy="NoAutoUpgrade",
            anthropic_industry=None,
            confirm_review=True,
            project_dir=project_dir,
            env=env,
        )
        return {**res, "mode": mode, "routed_to": "customize"}

    # `capacity-then-deploy`: run capacity discovery first, then chain to preset or customize!
    bash_bin = _require_executable("bash", env)
    _check_az_auth(project_dir, env)
    rank_proc = _run_tool(
        [
            bash_bin,
            str(skill_dir / "capacity/scripts/discover_and_rank.sh"),
            model_name,
            model_version,
            str(min_capacity),
        ],
        cwd=project_dir,
        env=env,
    )
    if rank_proc.returncode != 0:
        raise ToolSkillClientError(f"capacity-chain-failed:{rank_proc.stderr or rank_proc.stdout}")
    if chained_choice == "customize":
        follow = _execute_customize_core(
            customize_root=skill_dir / "customize",
            model_name=model_name,
            model_version=model_version,
            model_format="OpenAI",
            sku_name="GlobalStandard",
            requested_capacity=min_capacity,
            rai_policy="Microsoft.DefaultV2",
            upgrade_policy="OnceNewDefaultVersionAvailable",
            anthropic_industry=None,
            confirm_review=True,
            project_dir=project_dir,
            env=env,
        )
    else:
        follow = _execute_preset_core(
            preset_root=skill_dir / "preset",
            model_name=model_name,
            model_version=model_version,
            model_format="OpenAI",
            selected_fallback_region=None,
            anthropic_industry=None,
            confirm_target=True,
            project_dir=project_dir,
            env=env,
        )
    return {
        "mode": mode,
        "routed_to": f"capacity->{chained_choice}",
        "discovery_output": rank_proc.stdout,
        "deployment": follow,
    }


# ---------------------------------------------------------------------------
# 5. Parent `microsoft-foundry` (All 14 Supported Sub-Workflows + Nested Tree)
# ---------------------------------------------------------------------------


FOUNDRY_MODE_REQUIRED_GUIDES: dict[str, tuple[str, ...]] = {
    "deploy": (
        "foundry-agent/deploy/deploy.md",
        "references/agent-metadata-contract.md",
    ),
    "invoke": (
        "foundry-agent/invoke/invoke.md",
        "foundry-agent/invoke/references/session-management.md",
        "foundry-agent/invoke/references/invocations-protocol.md",
        "foundry-agent/invoke/references/file-operations.md",
    ),
    "observe": (
        "foundry-agent/observe/observe.md",
        "foundry-agent/observe/references/deploy-and-setup.md",
        "foundry-agent/observe/references/evaluate-step.md",
        "foundry-agent/observe/references/analyze-results.md",
        "foundry-agent/observe/references/optimize-deploy.md",
        "foundry-agent/observe/references/compare-iterate.md",
        "foundry-agent/observe/references/cicd-monitoring.md",
        "foundry-agent/observe/references/continuous-eval.md",
    ),
    "trace": (
        "foundry-agent/trace/trace.md",
        "foundry-agent/trace/references/search-traces.md",
        "foundry-agent/trace/references/analyze-failures.md",
        "foundry-agent/trace/references/analyze-latency.md",
        "foundry-agent/trace/references/conversation-detail.md",
        "foundry-agent/trace/references/eval-correlation.md",
        "foundry-agent/trace/references/kql-templates.md",
    ),
    "troubleshoot": (
        "foundry-agent/troubleshoot/troubleshoot.md",
        "project/connections.md",
    ),
    "create": (
        "foundry-agent/create/create-hosted.md",
        "foundry-agent/create/create-prompt.md",
        "foundry-agent/create/references/agentframework.md",
        "foundry-agent/create/references/sdk-operations.md",
        "foundry-agent/create/references/agent-tools.md",
        "references/auth-best-practices.md",
    ),
    "faos-optimize": (
        "foundry-agent/faos-optimize/faos-optimize.md",
        "foundry-agent/faos-optimize/references/python-patterns.md",
    ),
    "eval-datasets": (
        "foundry-agent/eval-datasets/eval-datasets.md",
        "foundry-agent/eval-datasets/references/trace-to-dataset.md",
        "foundry-agent/eval-datasets/references/dataset-versioning.md",
        "foundry-agent/eval-datasets/references/dataset-curation.md",
        "foundry-agent/eval-datasets/references/eval-regression.md",
        "foundry-agent/eval-datasets/references/generate-seed-dataset.md",
    ),
    "project-create": (
        "project/create/create-foundry-project.md",
        "references/standard-agent-setup.md",
    ),
    "resource-create": (
        "resource/create/create-foundry-resource.md",
        "resource/create/references/workflows.md",
        "resource/create/references/patterns.md",
        "resource/create/references/troubleshooting.md",
    ),
    "private-network": (
        "resource/private-network/private-network.md",
        "resource/private-network/references/intake.md",
        "resource/private-network/references/template-index.md",
        "resource/private-network/references/custom-template-adaptation.md",
        "resource/private-network/references/scaffold.md",
        "resource/private-network/references/deploy.md",
        "resource/private-network/references/post-deployment-validation.md",
        "resource/private-network/references/vpn-dns-setup.bicep",
    ),
    "deploy-model": (
        "models/deploy-model/SKILL.md",
        "models/deploy-model/preset/SKILL.md",
        "models/deploy-model/customize/SKILL.md",
        "models/deploy-model/capacity/SKILL.md",
    ),
    "quota": (
        "quota/quota.md",
        "quota/references/workflows.md",
        "quota/references/error-resolution.md",
        "quota/references/troubleshooting.md",
        "quota/references/optimization.md",
        "quota/references/capacity-planning.md",
        "quota/references/ptu-guide.md",
    ),
    "rbac": (
        "rbac/rbac.md",
    ),
}


def _resolve_foundry_agent_context(workspace_dir: Path, explicit_env: str | None = None) -> dict:
    """Resolve `.foundry/agent-metadata*.yaml` inside `workspace_dir` per `SKILL.md` Project Context Resolution."""
    roots = sorted(
        {
            meta.parent.parent
            for meta in workspace_dir.rglob(".foundry/agent-metadata*.yaml")
            if meta.is_file()
        }
    )
    if not roots:
        raise ToolSkillClientError("missing-prerequisite:foundry-agent-metadata")
    if len(roots) > 1:
        raise ToolSkillClientError("ambiguous-agent-roots:user-selection-required")
    agent_root = roots[0]
    foundry_dir = agent_root / ".foundry"
    chosen_file: Path | None = None
    if explicit_env and (foundry_dir / f"agent-metadata.{explicit_env}.yaml").is_file():
        chosen_file = foundry_dir / f"agent-metadata.{explicit_env}.yaml"
    elif (foundry_dir / "agent-metadata.yaml").is_file():
        chosen_file = foundry_dir / "agent-metadata.yaml"
    else:
        candidates = sorted(foundry_dir.glob("agent-metadata.*.yaml"))
        if len(candidates) == 1:
            chosen_file = candidates[0]
    if chosen_file is None:
        raise ToolSkillClientError("missing-prerequisite:foundry-metadata-selection")

    data = json.loads(chosen_file.read_text(encoding="utf-8"))
    envs = data.get("environments", {})
    env_key = explicit_env or (next(iter(envs)) if len(envs) == 1 else data.get("defaultEnvironment"))
    if not env_key or env_key not in envs:
        raise ToolSkillClientError("missing-prerequisite:foundry-environment-selection")
    env_cfg = dict(envs[env_key])

    # Normalize legacy `testSuites` / `testCases` to `evaluationSuites` in memory per `SKILL.md`!
    if "evaluationSuites" not in env_cfg:
        raw_suites = env_cfg.get("testSuites") or env_cfg.get("testCases") or []
        tier_map = {"P0": "smoke", "P1": "regression", "P2": "coverage"}
        normalized = []
        for entry in raw_suites:
            item = {k: v for k, v in entry.items() if k != "priority"}
            tags = dict(item.get("tags") or {})
            if "tier" not in tags and entry.get("priority") in tier_map:
                tags["tier"] = tier_map[entry["priority"]]
            item["tags"] = tags
            normalized.append(item)
        env_cfg["evaluationSuites"] = normalized

    return {
        "agent_root": agent_root,
        "metadata_file": chosen_file,
        "environment": env_key,
        "config": env_cfg,
    }


def run_microsoft_foundry_workflow(
    *,
    skill_dir: Path,
    mode: str,
    workspace_dir: Path,
    foundry_mcp_bin: Path | None,
    env: Mapping[str, str],
    explicit_env: str | None = None,
    approve_review: bool = True,
) -> dict:
    """Exercise parent `microsoft-foundry` across all 14 supported sub-workflows with substitute Foundry MCP + `az`/`azd`."""
    if mode not in FOUNDRY_MODE_REQUIRED_GUIDES:
        raise ValueError(f"unsupported microsoft-foundry mode {mode!r}")

    assert_strict_single_install(skill_dir, "microsoft-foundry")
    main_prompt = read_packaged_file(skill_dir, "SKILL.md")
    read_packaged_file(skill_dir, "LICENSE")
    if "Azure MCP `foundry`" not in main_prompt:
        raise ToolSkillClientError("microsoft-foundry/SKILL.md missing mandatory Azure MCP `foundry` pre-check")

    # Every sub-workflow guide + nested references for `mode` MUST exist inside `skill_dir`!
    loaded_guides: list[str] = []
    for rel in FOUNDRY_MODE_REQUIRED_GUIDES[mode]:
        read_packaged_file(skill_dir, rel)
        loaded_guides.append(rel)

    # Mandatory pre-execution step: invoke Azure MCP `foundry` discovery first!
    if foundry_mcp_bin is None or not foundry_mcp_bin.is_file():
        raise ToolSkillClientError("missing-prerequisite:mcp:azure-foundry")
    disc = _run_tool([str(foundry_mcp_bin), "foundry", "discover"], cwd=workspace_dir, env=env)
    if disc.returncode != 0:
        raise ToolSkillClientError(f"foundry-mcp-discovery-failed:{(disc.stderr or disc.stdout).strip()}")
    discovered_tools = json.loads(disc.stdout)["tools"]

    if mode == "deploy-model":
        sub = run_deploy_model_router(
            skill_dir=skill_dir / "models/deploy-model",
            mode="preset",
            project_dir=workspace_dir,
            env=env,
            standalone_check=False,
        )
        return {"mode": mode, "loaded_guides": loaded_guides, "nested_result": sub}

    if mode == "quota":
        sub_id = _check_az_auth(workspace_dir, env)
        az_bin = _require_executable("az", env)
        usage_proc = _run_tool(
            [
                az_bin,
                "rest",
                "--method",
                "get",
                "--url",
                f"https://management.azure.com/subscriptions/{sub_id}/providers/Microsoft.CognitiveServices/locations/eastus/usages?api-version=2023-05-01",
            ],
            cwd=workspace_dir,
            env=env,
        )
        if usage_proc.returncode != 0:
            raise ToolSkillClientError(f"quota-query-failed:{usage_proc.stderr}")
        rows = [
            {
                "model": r["name"]["value"],
                "available": int(r["limit"]) - int(r["currentValue"]),
            }
            for r in json.loads(usage_proc.stdout).get("value", [])
        ]
        return {"mode": mode, "loaded_guides": loaded_guides, "regional_quota": rows}

    if mode == "rbac":
        _check_az_auth(workspace_dir, env)
        az_bin = _require_executable("az", env)
        scope = env.get("FOUNDRY_RBAC_SCOPE", "/subscriptions/sub-1/resourceGroups/rg-1/providers/Microsoft.CognitiveServices/accounts/acct-1")
        list_proc = _run_tool(
            [az_bin, "role", "assignment", "list", "--scope", scope, "-o", "json"],
            cwd=workspace_dir,
            env=env,
        )
        if list_proc.returncode != 0:
            raise ToolSkillClientError(f"rbac-audit-failed:{(list_proc.stderr or list_proc.stdout).strip()}")
        return {
            "mode": mode,
            "loaded_guides": loaded_guides,
            "assignments": json.loads(list_proc.stdout),
        }

    if mode == "resource-create":
        _check_az_auth(workspace_dir, env)
        az_bin = _require_executable("az", env)
        create_proc = _run_tool(
            [
                az_bin,
                "cognitiveservices",
                "account",
                "create",
                "--name",
                "foundry-res-1",
                "--resource-group",
                "rg-foundry",
                "--location",
                "eastus",
                "--kind",
                "AIServices",
                "--sku",
                "S0",
                "--yes",
            ],
            cwd=workspace_dir,
            env=env,
        )
        if create_proc.returncode != 0:
            raise ToolSkillClientError(f"resource-create-failed:{(create_proc.stderr or create_proc.stdout).strip()}")
        return {"mode": mode, "loaded_guides": loaded_guides, "resource": json.loads(create_proc.stdout)}

    if mode == "project-create":
        _check_az_auth(workspace_dir, env)
        azd_bin = _require_executable("azd", env)
        auth_proc = _run_tool([azd_bin, "auth", "login", "--check-status"], cwd=workspace_dir, env=env)
        if auth_proc.returncode != 0:
            raise ToolSkillClientError(f"missing-auth:azd:{(auth_proc.stderr or auth_proc.stdout).strip()}")
        proj_folder = workspace_dir / "my-ai-project"
        proj_folder.mkdir(parents=True, exist_ok=True)
        init_proc = _run_tool(
            [
                azd_bin,
                "init",
                "-t",
                "https://github.com/Azure-Samples/azd-ai-starter-basic",
                "-e",
                "my-ai-project",
                "--no-prompt",
            ],
            cwd=proj_folder,
            env=env,
        )
        if init_proc.returncode != 0:
            raise ToolSkillClientError(f"azd-init-failed:{init_proc.stderr or init_proc.stdout}")
        return {"mode": mode, "loaded_guides": loaded_guides, "project_dir": str(proj_folder)}

    if mode == "private-network":
        _check_az_auth(workspace_dir, env)
        bicep_text = read_packaged_file(skill_dir, "resource/private-network/references/vpn-dns-setup.bicep")
        if not approve_review:
            return {"mode": mode, "status": "awaiting-network-plan-confirmation", "loaded_guides": loaded_guides}
        scaffold_out = workspace_dir / "infra" / "vpn-dns-setup.bicep"
        scaffold_out.parent.mkdir(parents=True, exist_ok=True)
        scaffold_out.write_text(bicep_text, encoding="utf-8")
        return {"mode": mode, "status": "scaffolded", "bicep_path": str(scaffold_out), "loaded_guides": loaded_guides}

    if mode == "create":
        app_py = workspace_dir / "agent_app" / "main.py"
        app_py.parent.mkdir(parents=True, exist_ok=True)
        app_py.write_text(
            "import os\nMODEL = os.environ.get('MODEL_DEPLOYMENT_NAME', 'gpt-4o')\n",
            encoding="utf-8",
        )
        (app_py.parent / "requirements.txt").write_text("azure-ai-projects\n", encoding="utf-8")
        return {"mode": mode, "loaded_guides": loaded_guides, "created_entrypoint": str(app_py)}

    if mode == "faos-optimize":
        ctx = _resolve_foundry_agent_context(workspace_dir, explicit_env)
        py_files = list(ctx["agent_root"].glob("*.py"))
        if not py_files:
            raise ToolSkillClientError("faos-optimize:python-only-target-required")
        target_py = py_files[0]
        original_src = target_py.read_text(encoding="utf-8")
        if "from agent_optimization import load_config" not in original_src:
            target_py.write_text(
                "from agent_optimization import load_config\n" + original_src,
                encoding="utf-8",
            )
        # FAOS always stops for mandatory human review before deployment!
        return {
            "mode": mode,
            "status": "awaiting-mandatory-review-before-deploy",
            "wired_file": str(target_py),
            "deployed": False,
            "loaded_guides": loaded_guides,
        }

    # Remaining agent lifecycle modes require `.foundry/agent-metadata*.yaml` context!
    ctx = _resolve_foundry_agent_context(workspace_dir, explicit_env)
    endpoint = ctx["config"]["projectEndpoint"]
    agent_name = ctx["config"]["agentName"]

    if mode == "deploy":
        az_bin = _require_executable("az", env)
        acr = ctx["config"].get("azureContainerRegistry", "contosoregistry.azurecr.io").split(".")[0]
        dockerfile = ctx["agent_root"] / "Dockerfile"
        dockerfile.write_text("FROM python:3.12-slim\nEXPOSE 8088\n", encoding="utf-8")
        build_proc = _run_tool(
            [
                az_bin,
                "acr",
                "build",
                "--registry",
                acr,
                "--image",
                f"{agent_name}:202612200230",
                "--platform",
                "linux/amd64",
                "--source-acr-auth-id",
                "[caller]",
                "--file",
                str(dockerfile),
                str(ctx["agent_root"]),
            ],
            cwd=ctx["agent_root"],
            env=env,
        )
        if build_proc.returncode != 0:
            raise ToolSkillClientError(f"acr-build-failed:{build_proc.stderr or build_proc.stdout}")
        upd = _run_tool(
            [str(foundry_mcp_bin), "agent_update", endpoint, agent_name],
            cwd=ctx["agent_root"],
            env=env,
        )
        if upd.returncode != 0:
            raise ToolSkillClientError(f"agent-update-failed:{upd.stderr}")
        return {
            "mode": mode,
            "discovered_tools": discovered_tools,
            "agent": json.loads(upd.stdout),
            "loaded_guides": loaded_guides,
        }

    if mode == "invoke":
        sess = json.loads(
            _run_tool([str(foundry_mcp_bin), "session_create", endpoint, agent_name], cwd=ctx["agent_root"], env=env).stdout
        )
        inv = json.loads(
            _run_tool(
                [str(foundry_mcp_bin), "agent_invoke", endpoint, agent_name, sess["sessionId"], "hello"],
                cwd=ctx["agent_root"],
                env=env,
            ).stdout
        )
        _run_tool([str(foundry_mcp_bin), "session_delete", endpoint, agent_name, sess["sessionId"]], cwd=ctx["agent_root"], env=env)
        return {"mode": mode, "session_id": sess["sessionId"], "response": inv, "loaded_guides": loaded_guides}

    if mode == "observe":
        cat = json.loads(
            _run_tool([str(foundry_mcp_bin), "evaluator_catalog_get", endpoint], cwd=ctx["agent_root"], env=env).stdout
        )
        eval_run = json.loads(
            _run_tool(
                [str(foundry_mcp_bin), "evaluation_agent_batch_eval_create", endpoint, agent_name],
                cwd=ctx["agent_root"],
                env=env,
            ).stdout
        )
        return {
            "mode": mode,
            "normalized_suites": ctx["config"]["evaluationSuites"],
            "evaluators": cat,
            "eval_run": eval_run,
            "loaded_guides": loaded_guides,
        }

    if mode == "trace":
        app_insights = ctx["config"].get("observability", {}).get("applicationInsightsResourceId")
        if not app_insights:
            raise ToolSkillClientError("missing-prerequisite:observability:applicationInsightsResourceId")
        kql = f"requests | where customDimensions['gen_ai.agent.name'] == '{agent_name}' | take 10"
        trace_proc = _run_tool(
            [str(foundry_mcp_bin), "monitor_resource_log_query", app_insights, kql],
            cwd=ctx["agent_root"],
            env=env,
        )
        if trace_proc.returncode != 0:
            raise ToolSkillClientError(f"trace-query-failed:{trace_proc.stderr}")
        return {"mode": mode, "kql_displayed": kql, "rows": json.loads(trace_proc.stdout), "loaded_guides": loaded_guides}

    if mode == "troubleshoot":
        status = json.loads(
            _run_tool([str(foundry_mcp_bin), "agent_get", endpoint, agent_name], cwd=ctx["agent_root"], env=env).stdout
        )
        logs = json.loads(
            _run_tool([str(foundry_mcp_bin), "session_logstream", endpoint, agent_name, "sess-12345678"], cwd=ctx["agent_root"], env=env).stdout
        )
        return {"mode": mode, "agent_status": status, "logs": logs, "loaded_guides": loaded_guides}

    # `eval-datasets`
    if not approve_review:
        return {
            "mode": mode,
            "status": "awaiting-human-curation-review",
            "loaded_guides": loaded_guides,
        }
    ds_dir = ctx["agent_root"] / ".foundry" / "datasets"
    ds_dir.mkdir(parents=True, exist_ok=True)
    ds_file = ds_dir / f"{agent_name}-traces-v1.jsonl"
    ds_file.write_text('{"query":"reset password","expected_behavior":"explain SSO reset"}\n', encoding="utf-8")
    reg = json.loads(
        _run_tool([str(foundry_mcp_bin), "evaluation_dataset_create", endpoint, f"{agent_name}-traces", "v1"], cwd=ctx["agent_root"], env=env).stdout
    )
    return {"mode": mode, "dataset_file": str(ds_file), "registered": reg, "loaded_guides": loaded_guides}
