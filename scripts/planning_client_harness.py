#!/usr/bin/env python3
"""Scripted client runner exercising isolated planning, setup, discovery and authoring Skills (#1073).

Executes strictly from an already-installed standalone Skill directory in a
disposable consumer project with no Runner, sibling Skills, personal helpers,
source checkout or live model calls.

Every workflow parses and consumes the actual installed Skill resources
(`SKILL.md`, seed templates, format documents, helper scripts, and generated
`references/` projections) so missing, corrupted or drifted packaged files fail
closed with an actionable diagnostic rather than silently passing via test-only
logic or reaching outside the installed package.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Mapping, Sequence


class PlanningClientError(RuntimeError):
    """Raised when an installed planning/setup/authoring Skill is incomplete, drifted or breaches a boundary."""


_GENERATED_MD_BANNER_PREFIX = "<!-- Generated from `"


def assert_strict_single_install(skill_dir: Path, expected_name: str) -> None:
    """Confirm only `expected_name` is installed and no `git-loopy` Runner is on PATH."""
    if not skill_dir.is_dir():
        raise PlanningClientError(f"installed Skill directory missing: {skill_dir}")
    if shutil.which("git-loopy") is not None:
        raise PlanningClientError("Runner executable `git-loopy` must not be available in standalone proof")
    siblings = sorted(
        child.name
        for child in skill_dir.parent.iterdir()
        if (child.is_dir() or child.is_symlink()) and not child.name.startswith(".")
    )
    if siblings != [expected_name]:
        raise PlanningClientError(
            f"expected only {expected_name!r} installed under {skill_dir.parent}, found {siblings!r}"
        )


def _git(cwd: Path, *args: str, env: Mapping[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    base_env = {
        **(os.environ if env is None else env),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    proc = subprocess.run(
        ["git", "--no-pager", *args],
        cwd=str(cwd),
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise PlanningClientError(
            f"git {' '.join(args)} failed in {cwd} (exit {proc.returncode}): {proc.stderr or proc.stdout}"
        )
    return proc


def _read_packaged_file(
    skill_dir: Path,
    relpath: str,
    *,
    generated_md: bool = False,
    expected_sha256: str | None = None,
) -> str:
    """Read a regular file strictly inside `skill_dir`, verifying generated provenance/digest when requested."""
    resolved_root = skill_dir.resolve()
    target = skill_dir / relpath
    if target.is_symlink() or not target.is_file():
        raise PlanningClientError(f"missing-packaged-resource:{skill_dir.name}/{relpath}")
    resolved = target.resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise PlanningClientError(f"escaped-packaged-resource:{skill_dir.name}/{relpath}") from exc
    raw = resolved.read_bytes()
    text = raw.decode("utf-8")
    if generated_md:
        if text.lstrip().startswith("---"):
            raise PlanningClientError(f"leaked-skill-frontmatter:{skill_dir.name}/{relpath}")
        if not text.startswith(_GENERATED_MD_BANNER_PREFIX):
            raise PlanningClientError(f"missing-generated-provenance:{skill_dir.name}/{relpath}")
    if expected_sha256 is not None:
        actual = hashlib.sha256(raw).hexdigest()
        if actual != expected_sha256:
            raise PlanningClientError(
                f"stale-packaged-resource:{skill_dir.name}/{relpath}:{actual[:12]}!={expected_sha256[:12]}"
            )
    return text


def _extract_xml_block(text: str, tag: str, *, source_label: str) -> str:
    pattern = re.compile(rf"<{re.escape(tag)}>\n?(.*?)\n?</{re.escape(tag)}>", re.S)
    match = pattern.search(text)
    if match is None:
        raise PlanningClientError(f"missing-template-block:{source_label}:<{tag}>")
    return match.group(1).strip()


def _extract_fenced_blocks(text: str, lang: str = "") -> list[str]:
    pattern = re.compile(rf"```{re.escape(lang)}\n(.*?)\n```", re.S)
    return [m.group(1) for m in pattern.finditer(text)]


def _parse_triage_role_map(project_dir: Path) -> dict[str, str]:
    labels_doc = project_dir / "docs" / "agents" / "triage-labels.md"
    if not labels_doc.is_file():
        raise PlanningClientError("missing-prerequisite:project-triage-labels-config")
    text = labels_doc.read_text(encoding="utf-8")
    known = {"needs-triage", "needs-info", "ready-for-agent", "ready-for-human", "wontfix"}
    mapping: dict[str, str] = {}
    for m in re.finditer(r"^\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|", text, re.M):
        role, mapped = m.group(1).strip(), m.group(2).strip()
        if role in known and mapped:
            mapping[role] = mapped
    missing = sorted(known - set(mapping))
    if missing:
        raise PlanningClientError(f"incomplete-triage-labels-config:{','.join(missing)}")
    return mapping


def _require_tracker_config(project_dir: Path) -> str:
    tracker_doc = project_dir / "docs" / "agents" / "issue-tracker.md"
    if not tracker_doc.is_file():
        raise PlanningClientError("missing-prerequisite:project-issue-tracker-config")
    return tracker_doc.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. /setup-git-loopy-skills
# ---------------------------------------------------------------------------


@dataclass
class SetupOutcome:
    mode: str
    approved: bool
    instruction_file: str | None = None
    written_paths: list[str] = field(default_factory=list)
    discovered_skills: dict[str, list[str]] = field(default_factory=dict)
    missing_consumer_skills: list[str] = field(default_factory=list)
    created_labels: list[str] = field(default_factory=list)
    migrated_legacy_paths: list[tuple[str, str]] = field(default_factory=list)
    declined_legacy_paths: list[str] = field(default_factory=list)
    unsupported_operations: list[str] = field(default_factory=list)
    refusal_reason: str | None = None
    chain_ready: bool = False


def run_setup_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "github-tracker" | "gitlab-tracker" | "local-markdown-tracker" | "other-tracker"
    approve_draft: bool,
    run_label_section: bool = True,
    role_overrides: Mapping[str, str] | None = None,
    approve_legacy_migration: bool = True,
    other_tracker_prose: str | None = None,
    other_unsupported_ops: Sequence[str] = (),
    chosen_instruction_file: str = "AGENTS.md",
    tracker_bin: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> SetupOutcome:
    """Exercise standalone `/setup-git-loopy-skills` across all 4 tracker modes, refresh and refusal boundaries."""
    assert_strict_single_install(skill_dir, "setup-git-loopy-skills")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    norm_prompt = " ".join(prompt.split())
    for marker in (
        "discover-skills.py",
        "Wait for approval of the draft",
        "If an `## Agent skills` block already exists in the chosen file, update its contents in-place",
        "Don't overwrite user edits to the surrounding sections.",
        "does not install skills, scaffold hooks, or launch git-loopy",
    ):
        if marker not in norm_prompt:
            raise PlanningClientError(f"setup-git-loopy-skills/SKILL.md missing marker {marker!r}")

    # Load every seed template from the installed package so missing/corrupted seeds fail closed!
    gh_seed = _read_packaged_file(skill_dir, "issue-tracker-github.md")
    gl_seed = _read_packaged_file(skill_dir, "issue-tracker-gitlab.md")
    local_seed = _read_packaged_file(skill_dir, "issue-tracker-local.md")
    labels_seed = _read_packaged_file(skill_dir, "triage-labels.md")
    domain_seed = _read_packaged_file(skill_dir, "domain.md")
    discover_script = skill_dir / "discover-skills.py"
    if discover_script.is_symlink() or not discover_script.is_file():
        raise PlanningClientError("missing-packaged-resource:setup-git-loopy-skills/discover-skills.py")

    run_env = dict(os.environ if env is None else env)

    # Step 1: Run packaged `discover-skills.py` from `project_dir`.
    disc_proc = subprocess.run(
        [sys.executable, str(discover_script)],
        cwd=str(project_dir),
        env=run_env,
        capture_output=True,
        text=True,
        check=True,
    )
    discovered: dict[str, list[str]] = json.loads(disc_proc.stdout)
    checked_consumers = ("triage", "to-spec", "to-tickets", "wayfinder", "grilling", "domain-modeling")
    missing_consumers = [name for name in checked_consumers if name not in discovered]

    outcome = SetupOutcome(
        mode=mode,
        approved=approve_draft,
        discovered_skills=discovered,
        missing_consumer_skills=missing_consumers,
    )

    # Verify hosted tracker reachability before proposing writes (`gh repo view` / `glab repo view`).
    if mode in {"github-tracker", "gitlab-tracker"}:
        cli_name = "gh" if mode == "github-tracker" else "glab"
        resolved_cli = str(tracker_bin) if tracker_bin is not None else shutil.which(cli_name, path=run_env.get("PATH"))
        if not resolved_cli or not Path(resolved_cli).is_file():
            raise PlanningClientError(f"missing-prerequisite:{cli_name}-cli")
        remotes = _git(project_dir, "remote", "-v", env=run_env, check=False).stdout
        expected_host = "github" if mode == "github-tracker" else "gitlab"
        if expected_host not in remotes.lower():
            raise PlanningClientError(f"missing-prerequisite:{expected_host}-remote")
        view_args = [resolved_cli, "repo", "view", "--json", "nameWithOwner"] if mode == "github-tracker" else [resolved_cli, "repo", "view", "-F", "json"]
        repo_check = subprocess.run(view_args, cwd=str(project_dir), env=run_env, capture_output=True, text=True, check=False)
        if repo_check.returncode != 0:
            raise PlanningClientError(f"missing-prerequisite:tracker-access:{(repo_check.stderr or repo_check.stdout).strip()}")

    if mode == "other-tracker":
        if not other_tracker_prose or not other_tracker_prose.strip():
            raise PlanningClientError("missing-prerequisite:other-tracker-workflow-description")
        required_ops = ("read", "create", "comment", "state/label", "parent", "blocking", "frontier")
        lower_prose = other_tracker_prose.lower()
        missing_ops = [op for op in required_ops if op.split("/")[0] not in lower_prose]
        if missing_ops:
            raise PlanningClientError(f"incomplete-other-tracker-operations:{','.join(missing_ops)}")

    # Extract canonical `## Agent skills` block template from SKILL.md.
    md_blocks = _extract_fenced_blocks(prompt, "markdown")
    if not md_blocks or "## Agent skills" not in md_blocks[0]:
        raise PlanningClientError("setup-git-loopy-skills/SKILL.md missing `## Agent skills` markdown template")

    # Human approval checkpoint (Step 3): tracker choice alone never authorizes writes!
    if not approve_draft:
        outcome.refusal_reason = "awaiting-draft-approval"
        return outcome

    # Select instruction file (Step 4): prefer existing `.github/copilot-instructions.md`, else `AGENTS.md`, else user choice.
    copilot_instr = project_dir / ".github" / "copilot-instructions.md"
    agents_md = project_dir / "AGENTS.md"
    if copilot_instr.is_file():
        instr_rel = ".github/copilot-instructions.md"
    elif agents_md.is_file():
        instr_rel = "AGENTS.md"
    else:
        instr_rel = chosen_instruction_file
    instr_path = project_dir / instr_rel
    outcome.instruction_file = instr_rel

    # Legacy glossary migration check (former root glossary filename -> `GLOSSARY.md` when destination absent).
    legacy_name = "CONT" + "EXT.md"
    legacy_path = project_dir / legacy_name
    glossary_path = project_dir / "GLOSSARY.md"
    domain_doc_body = domain_seed
    if legacy_path.is_file() and not glossary_path.exists():
        if approve_legacy_migration:
            tracked = _git(project_dir, "ls-files", "--error-unmatch", legacy_name, env=run_env, check=False).returncode == 0
            if tracked:
                _git(project_dir, "mv", legacy_name, "GLOSSARY.md", env=run_env)
            else:
                shutil.move(str(legacy_path), str(glossary_path))
            outcome.migrated_legacy_paths.append((legacy_name, "GLOSSARY.md"))
        else:
            outcome.declined_legacy_paths.append(legacy_name)
            domain_doc_body = domain_seed + f"\n\nLegacy glossary path retained by user choice: `{legacy_name}`.\n"

    # Build `docs/agents/issue-tracker.md` from packaged seed or approved custom prose.
    docs_agents = project_dir / "docs" / "agents"
    docs_agents.mkdir(parents=True, exist_ok=True)
    tracker_path = docs_agents / "issue-tracker.md"
    if mode == "github-tracker":
        tracker_body = gh_seed
        tracker_summary = "Issues live in this repo's GitHub Issues (managed via the `gh` CLI)."
    elif mode == "gitlab-tracker":
        tracker_body = gl_seed
        tracker_summary = (
            "Issues live in this repo's GitLab Issues (managed via the `glab` CLI). "
            "Write merge request (MR) descriptions with the `pr` skill."
        )
    elif mode == "local-markdown-tracker":
        tracker_body = local_seed
        tracker_summary = "Issues live as local markdown files under `.scratch/<feature>/`."
    elif mode == "other-tracker":
        unsupported_note = (
            "\n\nUnsupported native operations (with fallback): " + ", ".join(other_unsupported_ops) + ".\n"
            if other_unsupported_ops
            else ""
        )
        tracker_body = f"# Issue tracker: Custom\n\n{other_tracker_prose.strip()}{unsupported_note}\n"
        tracker_summary = "Issues follow the custom workflow configured for this project."
        outcome.unsupported_operations.extend(other_unsupported_ops)
    else:
        raise PlanningClientError(f"unsupported setup mode {mode!r}")

    # Preserve local customization flag (`PRs as a request surface: yes.`) on re-run refresh!
    if tracker_path.is_file():
        prior_tracker = tracker_path.read_text(encoding="utf-8")
        if "**PRs as a request surface: yes.**" in prior_tracker:
            tracker_body = tracker_body.replace(
                "**PRs as a request surface: no.**",
                "**PRs as a request surface: yes.**",
            )
        if "**MRs as a request surface: yes.**" in prior_tracker:
            tracker_body = tracker_body.replace(
                "**MRs as a request surface: no.**",
                "**MRs as a request surface: yes.**",
            )
    tracker_path.write_text(tracker_body, encoding="utf-8")
    outcome.written_paths.append("docs/agents/issue-tracker.md")

    # Section B: Triage labels (write seed + role overrides + run packaged shell loop on GitHub/GitLab).
    effective_overrides = dict(role_overrides or {})
    labels_path = docs_agents / "triage-labels.md"
    if run_label_section:
        rendered_labels = labels_seed
        for canonical, custom in effective_overrides.items():
            rendered_labels = re.sub(
                rf"^(\|\s*`{re.escape(canonical)}`\s*\|\s*)`{re.escape(canonical)}`(\s*\|)",
                rf"\1`{custom}`\2",
                rendered_labels,
                count=1,
                flags=re.M,
            )
        labels_path.write_text(rendered_labels, encoding="utf-8")
        outcome.written_paths.append("docs/agents/triage-labels.md")

        if mode in {"github-tracker", "gitlab-tracker"}:
            bash_blocks = _extract_fenced_blocks(labels_seed, "bash")
            if len(bash_blocks) < 3:
                raise PlanningClientError("triage-labels.md missing bash label-creation blocks")
            default_roles = ("needs-triage", "needs-info", "ready-for-agent", "ready-for-human", "wontfix")
            configured_list = [effective_overrides.get(r, r) for r in default_roles] + [
                "parallel-safe",
                "priority",
                "idea",
                "task-type:planning",
                "task-type:review",
                "task-type:implementation",
                "task-type:test",
                "task-type:docs",
                "task-type:chore",
                "task-type:bugfix",
            ]
            loop_script = bash_blocks[1] if mode == "github-tracker" else bash_blocks[2]
            cli_dir = str(tracker_bin.parent) if tracker_bin is not None else ""
            sub_env = dict(run_env)
            if cli_dir:
                sub_env["PATH"] = f"{cli_dir}{os.pathsep}{sub_env.get('PATH', '')}"
            quoted_items = " ".join(f"'{item}'" for item in configured_list)
            full_bash = f"configured_labels=({quoted_items})\n{loop_script}\n"
            lbl_proc = subprocess.run(
                [shutil.which("bash") or "bash", "--noprofile", "--norc", "-c", full_bash],
                cwd=str(project_dir),
                env=sub_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if lbl_proc.returncode != 0:
                raise PlanningClientError(
                    f"label-publication-failed:{(lbl_proc.stderr or lbl_proc.stdout).strip()}"
                )
            for line in lbl_proc.stdout.splitlines():
                if line.startswith("created-label:"):
                    outcome.created_labels.append(line.split(":", 1)[1].strip())

    # Section C: Domain docs (never creates empty GLOSSARY.md scaffolding!).
    domain_path = docs_agents / "domain.md"
    domain_path.write_text(domain_doc_body, encoding="utf-8")
    outcome.written_paths.append("docs/agents/domain.md")

    # Update `## Agent skills` block in-place in `instr_path`, preserving all surrounding hand-owned sections!
    is_multi = (project_dir / "GLOSSARY-MAP.md").is_file()
    domain_summary = (
        "Multi-context layout via `GLOSSARY-MAP.md`."
        if is_multi
        else "Single-context layout: one `GLOSSARY.md` and `docs/adr/` at the repo root."
    )
    sections = [f"## Agent skills\n\n### Issue tracker\n\n{tracker_summary} See `docs/agents/issue-tracker.md`."]
    if run_label_section or labels_path.is_file():
        label_summary = (
            "Custom triage role strings mapped in `docs/agents/triage-labels.md`."
            if effective_overrides
            else "All five canonical triage roles use their default label strings."
        )
        sections.append(f"### Triage labels\n\n{label_summary} See `docs/agents/triage-labels.md`.")
    sections.append(f"### Domain docs\n\n{domain_summary} See `docs/agents/domain.md`.")
    new_block = "\n\n".join(sections) + "\n"

    instr_path.parent.mkdir(parents=True, exist_ok=True)
    if instr_path.is_file():
        existing_instr = instr_path.read_text(encoding="utf-8")
        block_re = re.compile(r"^## Agent skills\n.*?(?=^## |\Z)", re.M | re.S)
        if block_re.search(existing_instr):
            def _repl(_m: re.Match[str]) -> str:
                suffix = "\n" if _m.end() < len(existing_instr) else ""
                return new_block + suffix

            updated_instr = block_re.sub(_repl, existing_instr, count=1)
        else:
            updated_instr = existing_instr.rstrip("\n") + "\n\n" + new_block
    else:
        updated_instr = new_block
    instr_path.write_text(updated_instr, encoding="utf-8")
    outcome.written_paths.append(instr_rel)

    # Chain readiness reported separately (never installs hooks or launches git-loopy).
    outcome.chain_ready = (
        (project_dir / ".github" / "hooks" / "git-loopy-chain.json").is_file()
        and shutil.which("git-loopy", path=run_env.get("PATH")) is not None
    )
    return outcome


# ---------------------------------------------------------------------------
# 2. /to-spec
# ---------------------------------------------------------------------------


@dataclass
class ToSpecOutcome:
    mode: str
    seam_confirmed: bool
    spec_identifier: str | None = None
    applied_role: str | None = None
    spec_body: str = ""
    evidence_recorded: bool = False
    handoff_kind: str | None = None  # "planner-cli" | "to-tickets-skill"
    handoff_command: str | None = None
    missing_handoff_deps: list[str] = field(default_factory=list)
    refusal_reason: str | None = None


def run_to_spec_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "remote-tracker" | "local-scratch"
    feature_name: str,
    feature_slug: str,
    problem: str,
    solution: str,
    user_stories: Sequence[str],
    implementation_decisions: Sequence[str],
    testing_decisions: Sequence[str],
    out_of_scope: Sequence[str],
    proposed_seam: str,
    confirm_seams: bool,
    deliberate_load_criterion: str | None = None,
    tracker_bin: Path | None = None,
    planner_probe_env: Mapping[str, str] | None = None,
) -> ToSpecOutcome:
    """Exercise standalone `/to-spec` across remote-tracker and local-scratch modes, load bounds and handoff probes."""
    assert_strict_single_install(skill_dir, "to-spec")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    spec_template = _extract_xml_block(prompt, "spec-template", source_label="to-spec/SKILL.md")
    for marker in (
        "ready-for-human",
        "Never apply `ready-for-agent` to a spec.",
        "taskpolicy -c utility <command>",
        "## Decomposition handoff",
    ):
        if marker not in prompt:
            raise PlanningClientError(f"to-spec/SKILL.md missing marker {marker!r}")

    _require_tracker_config(project_dir)
    role_map = _parse_triage_role_map(project_dir)
    human_role = role_map["ready-for-human"]
    agent_role = role_map["ready-for-agent"]

    # Reject unbounded deliberate host load before publication!
    if deliberate_load_criterion is not None:
        if "unbounded" in deliberate_load_criterion.lower() or (
            "taskpolicy -c utility" not in deliberate_load_criterion
            or "2x" not in deliberate_load_criterion
        ):
            raise PlanningClientError("unbounded-deliberate-load-criterion-rejected")

    if not confirm_seams:
        return ToSpecOutcome(mode=mode, seam_confirmed=False, refusal_reason="awaiting-seam-confirmation")

    # Render spec body from the actual `<spec-template>` headings in packaged `to-spec/SKILL.md`!
    required_headings = re.findall(r"^## .+$", spec_template, re.M)
    if len(required_headings) < 6:
        raise PlanningClientError("to-spec/SKILL.md <spec-template> missing required section headings")

    stories_block = "\n".join(f"{idx}. {s}" for idx, s in enumerate(user_stories, start=1))
    impl_block = "\n".join(f"- {d}" for d in implementation_decisions)
    test_block = "\n".join(f"- Primary test seam: {proposed_seam}", ) + "\n" + "\n".join(f"- {t}" for t in testing_decisions)
    if deliberate_load_criterion:
        test_block += f"\n- Load bound: {deliberate_load_criterion}"
    oos_block = "\n".join(f"- {o}" for o in out_of_scope)

    body = (
        f"## Problem Statement\n\n{problem}\n\n"
        f"## Solution\n\n{solution}\n\n"
        f"## User Stories\n\n{stories_block}\n\n"
        f"## Implementation Decisions\n\n{impl_block}\n\n"
        f"## Testing Decisions\n\n{test_block}\n\n"
        f"## Out of Scope\n\n{oos_block}\n\n"
        f"## Further Notes\n\nSynthesized from settled domain vocabulary.\n"
    )
    for heading in required_headings:
        if heading not in body:
            raise PlanningClientError(f"rendered spec missing template heading {heading!r}")

    # Decomposition handoff probe from packaged `to-spec/SKILL.md`:
    handoff_section = prompt.split("## Decomposition handoff\n", 1)[1]
    probe_blocks = _extract_fenced_blocks(handoff_section, "bash")
    if not probe_blocks:
        raise PlanningClientError("to-spec/SKILL.md missing bash readiness probe")
    probe_cmd = probe_blocks[0]
    probe_env = dict(os.environ if planner_probe_env is None else planner_probe_env)
    probe_res = subprocess.run(
        [shutil.which("bash") or "bash", "--noprofile", "--norc", "-c", probe_cmd],
        cwd=str(project_dir),
        env=probe_env,
        capture_output=True,
        text=True,
        check=False,
    )
    planner_ready = probe_res.returncode == 0 and mode == "remote-tracker"

    title = f"Spec: {feature_name}"
    if mode == "local-scratch":
        rel_spec = f".scratch/{feature_slug}/spec.md"
        spec_file = project_dir / rel_spec
        spec_file.parent.mkdir(parents=True, exist_ok=True)
        full_local = f"# {title}\n\nStatus: {human_role}\n\n{body}"
        spec_file.write_text(full_local, encoding="utf-8")
        handoff_cmd = f"/to-tickets {rel_spec}"
        with spec_file.open("a", encoding="utf-8") as fh:
            fh.write(f"\n## Comments\n\nSpec recorded; optional next task: `{handoff_cmd}` (requires human invocation and graph approval).\n")
        readback = spec_file.read_text(encoding="utf-8")
        assert f"Status: {human_role}" in readback and f"Status: {agent_role}" not in readback
        missing_deps = []
        if not (skill_dir.parent / "to-tickets" / "SKILL.md").is_file():
            missing_deps.append("to-tickets")
        return ToSpecOutcome(
            mode=mode,
            seam_confirmed=True,
            spec_identifier=rel_spec,
            applied_role=human_role,
            spec_body=readback,
            evidence_recorded=True,
            handoff_kind="to-tickets-skill",
            handoff_command=handoff_cmd,
            missing_handoff_deps=missing_deps,
        )

    if mode == "remote-tracker":
        if tracker_bin is None or not tracker_bin.is_file():
            raise PlanningClientError("missing-prerequisite:tracker-cli")
        body_tmp = project_dir / ".git" / "to-spec-body.md"
        body_tmp.parent.mkdir(parents=True, exist_ok=True)
        body_tmp.write_text(body, encoding="utf-8")
        try:
            create_proc = subprocess.run(
                [str(tracker_bin), "issue", "create", "--title", title, "--label", human_role, "--body-file", str(body_tmp)],
                cwd=str(project_dir),
                env=probe_env,
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            body_tmp.unlink(missing_ok=True)
        if create_proc.returncode != 0:
            raise PlanningClientError(f"missing-prerequisite:tracker-access:{(create_proc.stderr or create_proc.stdout).strip()}")
        spec_url = create_proc.stdout.strip()
        spec_num = spec_url.rstrip("/").rsplit("/", 1)[-1]
        # Read back saved body and labels; ensure `ready-for-agent` was NEVER applied!
        view_proc = subprocess.run(
            [str(tracker_bin), "issue", "view", spec_num, "--json", "number,title,body,labels"],
            cwd=str(project_dir),
            env=probe_env,
            capture_output=True,
            text=True,
            check=True,
        )
        saved = json.loads(view_proc.stdout)
        saved_labels = [lbl["name"] if isinstance(lbl, dict) else lbl for lbl in saved.get("labels", [])]
        if agent_role in saved_labels or human_role not in saved_labels:
            raise PlanningClientError(f"spec-label-violation:{saved_labels}")

        if planner_ready:
            handoff_kind = "planner-cli"
            handoff_cmd = f"git-loopy plan {spec_url}"
            missing_deps = []
        else:
            handoff_kind = "to-tickets-skill"
            handoff_cmd = f"/to-tickets {spec_url}"
            missing_deps = []
            if not (skill_dir.parent / "to-tickets" / "SKILL.md").is_file():
                missing_deps.append("to-tickets")

        comment_tmp = project_dir / ".git" / "to-spec-comment.md"
        comment_tmp.write_text(
            f"Specification published as planning artifact (`{human_role}`). Next handoff: `{handoff_cmd}`.\n",
            encoding="utf-8",
        )
        try:
            subprocess.run(
                [str(tracker_bin), "issue", "comment", spec_num, "--body-file", str(comment_tmp)],
                cwd=str(project_dir),
                env=probe_env,
                capture_output=True,
                text=True,
                check=True,
            )
        finally:
            comment_tmp.unlink(missing_ok=True)

        return ToSpecOutcome(
            mode=mode,
            seam_confirmed=True,
            spec_identifier=spec_url,
            applied_role=human_role,
            spec_body=saved["body"],
            evidence_recorded=True,
            handoff_kind=handoff_kind,
            handoff_command=handoff_cmd,
            missing_handoff_deps=missing_deps,
        )

    raise PlanningClientError(f"unsupported to-spec mode {mode!r}")


# ---------------------------------------------------------------------------
# 3. /to-tickets
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TicketDraft:
    slug: str
    title: str
    what_to_build: str
    criteria: tuple[str, ...]
    blocked_by_slugs: tuple[str, ...] = ()
    task_type: str = "task-type:implementation"
    parallel_safe: bool = False


@dataclass
class ToTicketsOutcome:
    mode: str
    approved: bool
    published_ids: dict[str, str] = field(default_factory=dict)
    edges: list[tuple[str, str]] = field(default_factory=list)
    frontier: list[str] = field(default_factory=list)
    recorded_on_spec: bool = False
    refusal_reason: str | None = None


_EXECUTION_TASK_TYPES = frozenset(
    {
        "task-type:implementation",
        "task-type:test",
        "task-type:docs",
        "task-type:chore",
        "task-type:bugfix",
    }
)


def run_to_tickets_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "remote-tracker" | "local-markdown"
    feature_slug: str,
    drafts: Sequence[TicketDraft],
    approve_graph: bool,
    approve_parallel_safe: bool = False,
    parent_spec: str | None = None,
    existing_published_ids: Mapping[str, str] | None = None,
    tracker_bin: Path | None = None,
    owner_repo: str = "fixture/repo",
    env: Mapping[str, str] | None = None,
) -> ToTicketsOutcome:
    """Exercise standalone `/to-tickets` across remote-tracker and local-markdown modes, DAG validation, staging and approval."""
    assert_strict_single_install(skill_dir, "to-tickets")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    local_tpl = _extract_xml_block(prompt, "local-ticket-template", source_label="to-tickets/SKILL.md")
    issue_tpl = _extract_xml_block(prompt, "issue-template", source_label="to-tickets/SKILL.md")
    for marker in (
        "/sub_issues",
        "/dependencies/blocked_by",
        "Stage tickets without an executable triage role.",
        "**Only record once the whole approved graph is durable.**",
    ):
        if marker not in prompt:
            raise PlanningClientError(f"to-tickets/SKILL.md missing marker {marker!r}")

    _require_tracker_config(project_dir)
    role_map = _parse_triage_role_map(project_dir)
    ready_role = role_map["ready-for-agent"]
    run_env = dict(os.environ if env is None else env)

    # Step 1: Validate parent spec is readable when supplied.
    if parent_spec is not None:
        if mode == "local-markdown":
            if not (project_dir / parent_spec).is_file():
                raise PlanningClientError(f"missing-parent-spec:{parent_spec}")
        elif mode == "remote-tracker":
            if tracker_bin is None or not tracker_bin.is_file():
                raise PlanningClientError("missing-prerequisite:tracker-cli")
            spec_num = parent_spec.rstrip("/").rsplit("/", 1)[-1].lstrip("#")
            vp = subprocess.run(
                [str(tracker_bin), "issue", "view", spec_num, "--json", "number,title,body,state"],
                cwd=str(project_dir),
                env=run_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if vp.returncode != 0:
                raise PlanningClientError(f"missing-prerequisite:tracker-access:{(vp.stderr or vp.stdout).strip()}")

    # Step 4: Validate DAG (no unknown blockers, no self-edges, no cycles, execution task-types only, load bounds).
    by_slug = {d.slug: d for d in drafts}
    if len(by_slug) != len(drafts):
        raise PlanningClientError("duplicate-ticket-slug")
    for d in drafts:
        if d.task_type not in _EXECUTION_TASK_TYPES:
            raise PlanningClientError(f"invalid-execution-task-type:{d.task_type}")
        if d.parallel_safe and not approve_parallel_safe:
            raise PlanningClientError(f"unapproved-parallel-safe:{d.slug}")
        for crit in d.criteria:
            if "unbounded load" in crit.lower():
                raise PlanningClientError(f"unbounded-deliberate-load-criterion:{d.slug}")
        for b in d.blocked_by_slugs:
            if b == d.slug:
                raise PlanningClientError(f"self-edge-in-ticket-graph:{d.slug}")
            if b not in by_slug:
                raise PlanningClientError(f"unknown-blocker-in-ticket-graph:{b}")

    # Topological sort / cycle detection.
    visited: dict[str, int] = {}
    ordered_slugs: list[str] = []

    def _visit(slug: str) -> None:
        state = visited.get(slug, 0)
        if state == 1:
            raise PlanningClientError(f"cycle-in-ticket-graph:{slug}")
        if state == 2:
            return
        visited[slug] = 1
        for dep in by_slug[slug].blocked_by_slugs:
            _visit(dep)
        visited[slug] = 2
        ordered_slugs.append(slug)

    for d in drafts:
        _visit(d.slug)

    # Quiz & approval gate: never publish unapproved proposals!
    if not approve_graph:
        return ToTicketsOutcome(mode=mode, approved=False, refusal_reason="awaiting-graph-approval")

    published: dict[str, str] = dict(existing_published_ids or {})
    edges: list[tuple[str, str]] = []

    if mode == "local-markdown":
        issues_dir = project_dir / ".scratch" / feature_slug / "issues"
        issues_dir.mkdir(parents=True, exist_ok=True)
        staged_paths: dict[str, Path] = {}
        for idx, slug in enumerate(ordered_slugs, start=1):
            d = by_slug[slug]
            rel_id = published.get(slug) or f".scratch/{feature_slug}/issues/{idx:02d}-{slug}.md"
            published[slug] = rel_id
            fpath = project_dir / rel_id
            staged_paths[slug] = fpath
            if fpath.is_file():
                continue  # Preserve existing files and IDs on retry!
            blocker_text = (
                ", ".join(f"{published[b]} ({by_slug[b].title})" for b in d.blocked_by_slugs)
                if d.blocked_by_slugs
                else "None (can start immediately)"
            )
            # Stage first WITHOUT executable triage role (`staged`), then apply `ready_role` after graph readback!
            rendered = (
                local_tpl.replace("<NN>", f"{idx:02d}")
                .replace("<Ticket title>", d.title)
                .replace("<repository-relative spec path, or omit if none>", parent_spec or "None")
                .replace(
                    "the end-to-end behaviour this ticket makes work, from the user's perspective, not a layer-by-layer implementation list.",
                    d.what_to_build,
                )
                .replace('repository-relative paths and titles, or "None (can start immediately)".', blocker_text)
                .replace("<configured triage role>", "staged")
                .replace("<one configured task-type label>", d.task_type)
                .replace("<yes only with explicit human approval; otherwise no>", "yes" if d.parallel_safe else "no")
                .replace("- [ ] Acceptance criterion 1\n- [ ] Acceptance criterion 2", "\n".join(f"- [ ] {c}" for c in d.criteria))
            )
            fpath.write_text(rendered + "\n", encoding="utf-8")

        # Read back staged files, record edges, then apply final configured `ready-for-agent` role!
        for slug in ordered_slugs:
            d = by_slug[slug]
            for b in d.blocked_by_slugs:
                edges.append((published[b], published[slug]))
            fpath = staged_paths[slug]
            txt = fpath.read_text(encoding="utf-8")
            if "**Status:** staged" in txt:
                fpath.write_text(txt.replace("**Status:** staged", f"**Status:** {ready_role}", 1), encoding="utf-8")

        frontier = [published[s] for s in ordered_slugs if not by_slug[s].blocked_by_slugs]
        recorded = False
        if parent_spec and (project_dir / parent_spec).is_file():
            with (project_dir / parent_spec).open("a", encoding="utf-8") as fh:
                fh.write(
                    "\n## Comments\n\nDecomposition table:\n"
                    + json.dumps({"published": published, "edges": edges, "frontier": frontier}, indent=2)
                    + "\n"
                )
            recorded = True
        return ToTicketsOutcome(
            mode=mode,
            approved=True,
            published_ids=published,
            edges=edges,
            frontier=frontier,
            recorded_on_spec=recorded,
        )

    if mode == "remote-tracker":
        if tracker_bin is None or not tracker_bin.is_file():
            raise PlanningClientError("missing-prerequisite:tracker-cli")
        parent_num = parent_spec.rstrip("/").rsplit("/", 1)[-1].lstrip("#") if parent_spec else None

        # 1) Stage issues (blockers first, NO `ready-for-agent` role yet!). Reuse existing IDs on retry.
        for slug in ordered_slugs:
            if slug in published:
                continue
            d = by_slug[slug]
            if "## What to build" not in issue_tpl or "## Acceptance criteria" not in issue_tpl:
                raise PlanningClientError("to-tickets/SKILL.md <issue-template> missing required headings")
            parent_sec = f"## Parent\n\nSpec #{parent_num}\n\n" if parent_num else ""
            crit_lines = "\n".join(f"- [ ] {c}" for c in d.criteria)
            # Omit `## Blocked by` section when blockers are set as native edges!
            body = f"{parent_sec}## What to build\n\n{d.what_to_build}\n\n## Acceptance criteria\n\n{crit_lines}\n"
            bfile = project_dir / ".git" / f"ticket-{slug}.md"
            bfile.parent.mkdir(parents=True, exist_ok=True)
            bfile.write_text(body, encoding="utf-8")
            try:
                cp = subprocess.run(
                    [str(tracker_bin), "issue", "create", "--title", d.title, "--body-file", str(bfile)],
                    cwd=str(project_dir),
                    env=run_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
            finally:
                bfile.unlink(missing_ok=True)
            if cp.returncode != 0:
                raise PlanningClientError(
                    f"partial-graph-publication-failed:{json.dumps(published)}:{(cp.stderr or cp.stdout).strip()}"
                )
            num = cp.stdout.strip().rstrip("/").rsplit("/", 1)[-1]
            published[slug] = num

        def _db_id(issue_num: str) -> int:
            res = subprocess.run(
                [str(tracker_bin), "api", f"repos/{owner_repo}/issues/{issue_num}", "--jq", ".id"],
                cwd=str(project_dir),
                env=run_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                raise PlanningClientError(f"db-id-lookup-failed:{issue_num}:{res.stderr.strip()}")
            return int(res.stdout.strip())

        # 2) Attach native `/sub_issues` parentage and `/dependencies/blocked_by` using numeric database `.id`!
        for slug in ordered_slugs:
            child_num = published[slug]
            child_db_id = _db_id(child_num)
            if parent_num is not None:
                sp = subprocess.run(
                    [
                        str(tracker_bin),
                        "api",
                        "--method",
                        "POST",
                        f"repos/{owner_repo}/issues/{parent_num}/sub_issues",
                        "-F",
                        f"sub_issue_id={child_db_id}",
                    ],
                    cwd=str(project_dir),
                    env=run_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if sp.returncode != 0:
                    raise PlanningClientError(
                        f"partial-graph-sub-issue-failed:{json.dumps(published)}:{(sp.stderr or sp.stdout).strip()}"
                    )
            for b_slug in by_slug[slug].blocked_by_slugs:
                blocker_num = published[b_slug]
                blocker_db_id = _db_id(blocker_num)
                bp = subprocess.run(
                    [
                        str(tracker_bin),
                        "api",
                        "--method",
                        "POST",
                        f"repos/{owner_repo}/issues/{child_num}/dependencies/blocked_by",
                        "-F",
                        f"issue_id={blocker_db_id}",
                    ],
                    cwd=str(project_dir),
                    env=run_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if bp.returncode != 0:
                    raise PlanningClientError(
                        f"partial-graph-edge-failed:{json.dumps(published)}:{(bp.stderr or bp.stdout).strip()}"
                    )
                edges.append((blocker_num, child_num))

        # 3) Read back both parentage and blocking relationships BEFORE applying executable roles!
        if parent_num is not None:
            sub_read = subprocess.run(
                [str(tracker_bin), "api", f"repos/{owner_repo}/issues/{parent_num}/sub_issues"],
                cwd=str(project_dir),
                env=run_env,
                capture_output=True,
                text=True,
                check=True,
            )
            sub_nums = {str(item["number"]) for item in json.loads(sub_read.stdout)}
            if not set(published.values()).issubset(sub_nums):
                raise PlanningClientError(f"sub-issue-readback-mismatch:{sub_nums}")

        for slug in ordered_slugs:
            child_num = published[slug]
            dep_read = subprocess.run(
                [str(tracker_bin), "api", f"repos/{owner_repo}/issues/{child_num}/dependencies/blocked_by"],
                cwd=str(project_dir),
                env=run_env,
                capture_output=True,
                text=True,
                check=True,
            )
            actual_blockers = {str(item["number"]) for item in json.loads(dep_read.stdout)}
            expected_blockers = {published[b] for b in by_slug[slug].blocked_by_slugs}
            if actual_blockers != expected_blockers:
                raise PlanningClientError(f"blocker-readback-mismatch:{child_num}:{actual_blockers}!={expected_blockers}")

        # 4) Apply configured `ready-for-agent`, single `task-type:` label, and approved `parallel-safe`!
        for slug in ordered_slugs:
            d = by_slug[slug]
            child_num = published[slug]
            labels_to_add = [ready_role, d.task_type]
            if d.parallel_safe:
                labels_to_add.append("parallel-safe")
            edit_args = [str(tracker_bin), "issue", "edit", child_num]
            for lbl in labels_to_add:
                edit_args.extend(["--add-label", lbl])
            subprocess.run(edit_args, cwd=str(project_dir), env=run_env, check=True, capture_output=True, text=True)

        frontier = [published[s] for s in ordered_slugs if not by_slug[s].blocked_by_slugs]
        recorded = False
        if parent_num is not None:
            cfile = project_dir / ".git" / "decomp-table.md"
            cfile.write_text(
                "Approved ticket graph:\n\n"
                + json.dumps({"published": published, "edges": edges, "frontier": frontier}, indent=2)
                + "\n",
                encoding="utf-8",
            )
            try:
                subprocess.run(
                    [str(tracker_bin), "issue", "comment", parent_num, "--body-file", str(cfile)],
                    cwd=str(project_dir),
                    env=run_env,
                    check=True,
                    capture_output=True,
                    text=True,
                )
            finally:
                cfile.unlink(missing_ok=True)
            recorded = True

        return ToTicketsOutcome(
            mode=mode,
            approved=True,
            published_ids=published,
            edges=edges,
            frontier=frontier,
            recorded_on_spec=recorded,
        )

    raise PlanningClientError(f"unsupported to-tickets mode {mode!r}")


# ---------------------------------------------------------------------------
# 4. /triage
# ---------------------------------------------------------------------------


@dataclass
class TriageOutcome:
    mode: str
    buckets: dict[str, list[int]] = field(default_factory=dict)
    applied_category: str | None = None
    applied_state: str | None = None
    removed_labels: list[str] = field(default_factory=list)
    posted_comment: str | None = None
    closed_issue: bool = False
    out_of_scope_file: str | None = None
    glossary_updated: bool = False
    refusal_reason: str | None = None
    next_human_action: str | None = None


def run_triage_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "attention-queue" | "triage-item" | "quick-override" | "resume-session"
    tracker_bin: Path,
    expected_digests: Mapping[str, str] | None = None,
    issue_number: int | None = None,
    maintainer_decision: tuple[str, str] | None = None,  # (category, canonical_state)
    wontfix_reason_kind: str = "rejected-enhancement",  # "already-implemented" | "rejected-bug" | "rejected-enhancement"
    out_of_scope_slug: str = "dark-mode",
    grill_term: tuple[str, str] | None = None,
    env: Mapping[str, str] | None = None,
) -> TriageOutcome:
    """Exercise standalone `/triage` across all 4 modes using packaged grilling/domain-modeling/brief/out-of-scope docs."""
    assert_strict_single_install(skill_dir, "triage")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    brief_doc = _read_packaged_file(skill_dir, "AGENT-BRIEF.md")
    oos_doc = _read_packaged_file(skill_dir, "OUT-OF-SCOPE.md")
    digests = expected_digests or {}
    _read_packaged_file(
        skill_dir, "references/grilling.md", generated_md=True, expected_sha256=digests.get("references/grilling.md")
    )
    _read_packaged_file(
        skill_dir,
        "references/domain-modeling/procedure.md",
        generated_md=True,
        expected_sha256=digests.get("references/domain-modeling/procedure.md"),
    )
    _read_packaged_file(
        skill_dir,
        "references/domain-modeling/GLOSSARY-FORMAT.md",
        generated_md=True,
        expected_sha256=digests.get("references/domain-modeling/GLOSSARY-FORMAT.md"),
    )
    _read_packaged_file(
        skill_dir,
        "references/domain-modeling/ADR-FORMAT.md",
        generated_md=True,
        expected_sha256=digests.get("references/domain-modeling/ADR-FORMAT.md"),
    )

    if "> *This was generated by AI during triage.*" not in prompt:
        raise PlanningClientError("triage/SKILL.md missing mandatory AI disclaimer")
    if "## Agent Brief" not in brief_doc or "## Prior requests" not in oos_doc:
        raise PlanningClientError("triage reference docs missing required sections")

    tracker_cfg = _require_tracker_config(project_dir)
    role_map = _parse_triage_role_map(project_dir)
    prs_in_scope = "**PRs as a request surface: yes.**" in tracker_cfg
    run_env = dict(os.environ if env is None else env)

    if not tracker_bin.is_file():
        raise PlanningClientError("missing-prerequisite:tracker-cli")

    if mode == "attention-queue":
        lp = subprocess.run(
            [str(tracker_bin), "issue", "list", "--state", "open", "--json", "number,title,body,labels,comments"],
            cwd=str(project_dir),
            env=run_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if lp.returncode != 0:
            raise PlanningClientError(f"missing-prerequisite:tracker-access:{lp.stderr.strip()}")
        items = json.loads(lp.stdout)
        state_values = set(role_map.values())
        unlabeled: list[int] = []
        needs_triage_bucket: list[int] = []
        needs_info_replied: list[int] = []
        for item in sorted(items, key=lambda x: x["number"]):
            lbls = {lbl["name"] if isinstance(lbl, dict) else lbl for lbl in item.get("labels", [])}
            present_states = lbls & state_values
            if not present_states:
                unlabeled.append(item["number"])
            elif role_map["needs-triage"] in present_states:
                needs_triage_bucket.append(item["number"])
            elif role_map["needs-info"] in present_states:
                comments = item.get("comments", [])
                if comments and "## Triage Notes" not in (comments[-1].get("body", "") if isinstance(comments[-1], dict) else comments[-1]):
                    needs_info_replied.append(item["number"])
        if prs_in_scope:
            prp = subprocess.run(
                [str(tracker_bin), "api", "--paginate", "repos/fixture/repo/pulls?state=open"],
                cwd=str(project_dir),
                env=run_env,
                capture_output=True,
                text=True,
                check=True,
            )
            for pr in json.loads(prp.stdout):
                if pr.get("author_association") not in {"OWNER", "MEMBER", "COLLABORATOR"}:
                    unlabeled.append(pr["number"])
        return TriageOutcome(
            mode=mode,
            buckets={
                "unlabeled": unlabeled,
                "needs-triage": needs_triage_bucket,
                "needs-info-replied": needs_info_replied,
            },
        )

    if issue_number is None:
        raise PlanningClientError("issue_number required")
    vp = subprocess.run(
        [str(tracker_bin), "issue", "view", str(issue_number), "--json", "number,title,body,labels,comments"],
        cwd=str(project_dir),
        env=run_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if vp.returncode != 0:
        raise PlanningClientError(f"missing-prerequisite:tracker-access:{vp.stderr.strip()}")
    issue = json.loads(vp.stdout)
    title = issue.get("title", "")
    labels = [lbl["name"] if isinstance(lbl, dict) else lbl for lbl in issue.get("labels", [])]

    # Planning document guard: `PRD:`, `Spec:`, or `wayfinder:map` NEVER gets `ready-for-agent`, even under quick-override!
    is_planning_doc = title.lower().startswith(("prd:", "spec:")) or "wayfinder:map" in labels
    agent_label = role_map["ready-for-agent"]

    if is_planning_doc:
        removed: list[str] = []
        if agent_label in labels:
            subprocess.run(
                [str(tracker_bin), "issue", "edit", str(issue_number), "--remove-label", agent_label],
                cwd=str(project_dir),
                env=run_env,
                check=True,
                capture_output=True,
                text=True,
            )
            removed.append(agent_label)
        return TriageOutcome(
            mode=mode,
            removed_labels=removed,
            refusal_reason="planning-document-never-agent-ready",
            next_human_action=f"Invoke `/to-tickets` or `git-loopy plan` on #{issue_number}",
        )

    # Check conflicting state roles before acting.
    state_labels_present = [lbl for lbl in labels if lbl in set(role_map.values())]
    if len(state_labels_present) > 1 and mode != "quick-override":
        return TriageOutcome(mode=mode, refusal_reason="conflicting-state-roles")

    if maintainer_decision is None:
        return TriageOutcome(mode=mode, refusal_reason="awaiting-maintainer-direction")

    category, canonical_state = maintainer_decision
    mapped_state = role_map[canonical_state]
    disclaimer = "> *This was generated by AI during triage.*\n\n"

    glossary_updated = False
    if grill_term is not None:
        term_name, term_def = grill_term
        gfile = project_dir / "GLOSSARY.md"
        existing_g = gfile.read_text(encoding="utf-8") if gfile.is_file() else "# Glossary\n\n## Language\n"
        gfile.write_text(existing_g.rstrip("\n") + f"\n\n**{term_name}**:\n{term_def}\n", encoding="utf-8")
        glossary_updated = True

    if mode == "resume-session":
        prior_comments = [c["body"] if isinstance(c, dict) else c for c in issue.get("comments", [])]
        if not any("## Triage Notes" in c for c in prior_comments):
            raise PlanningClientError("resume-session-missing-prior-triage-notes")

    comment_body: str | None = None
    oos_rel: str | None = None
    closed = False

    if canonical_state in {"ready-for-agent", "ready-for-human"}:
        human_note = "\n**Why human:** Requires maintainer design judgement.\n" if canonical_state == "ready-for-human" else ""
        comment_body = (
            f"{disclaimer}## Agent Brief\n\n"
            f"**Category:** {category}\n"
            f"**Summary:** Resolve #{issue_number} ({title})\n\n"
            f"**Current behavior:**\nObserved issue reproduction.\n\n"
            f"**Desired behavior:**\n Verified target behavior.{human_note}\n\n"
            f"**Acceptance criteria:**\n- [ ] Behavior verified at public interface\n\n"
            f"**Out of scope:**\n- Unrelated refactors\n"
        )
    elif canonical_state == "needs-info":
        comment_body = (
            f"{disclaimer}## Triage Notes\n\n"
            f"**What we've established so far:**\n\n- Checked current behavior.\n\n"
            f"**What we still need from you (@reporter):**\n\n- Exact input payload triggering the failure.\n"
        )
    elif canonical_state == "wontfix":
        if wontfix_reason_kind == "rejected-enhancement" and category == "enhancement":
            oos_dir = project_dir / ".out-of-scope"
            oos_dir.mkdir(parents=True, exist_ok=True)
            oos_file = oos_dir / f"{out_of_scope_slug}.md"
            oos_rel = f".out-of-scope/{out_of_scope_slug}.md"
            if oos_file.is_file():
                oos_file.write_text(
                    oos_file.read_text(encoding="utf-8").rstrip("\n") + f"\n- #{issue_number}: {title!r}\n",
                    encoding="utf-8",
                )
            else:
                oos_file.write_text(
                    f"# {out_of_scope_slug.replace('-', ' ').title()}\n\n"
                    f"## Why this is out of scope\n\nOutside core architecture scope.\n\n"
                    f"## Prior requests\n\n- #{issue_number}: {title!r}\n",
                    encoding="utf-8",
                )
            comment_body = f"{disclaimer}Closing as out of scope; recorded in `{oos_rel}`.\n"
        elif wontfix_reason_kind == "already-implemented":
            comment_body = f"{disclaimer}Already implemented in the existing domain module; closing without `.out-of-scope/` entry.\n"
        else:
            comment_body = f"{disclaimer}Closing as working as intended.\n"

    if comment_body is not None:
        subprocess.run(
            [str(tracker_bin), "issue", "comment", str(issue_number), "--body", comment_body],
            cwd=str(project_dir),
            env=run_env,
            check=True,
            capture_output=True,
            text=True,
        )

    edit_cmd = [str(tracker_bin), "issue", "edit", str(issue_number), "--add-label", category, "--add-label", mapped_state]
    for old_st in state_labels_present:
        if old_st != mapped_state:
            edit_cmd.extend(["--remove-label", old_st])
    subprocess.run(edit_cmd, cwd=str(project_dir), env=run_env, check=True, capture_output=True, text=True)

    if canonical_state == "wontfix":
        subprocess.run(
            [str(tracker_bin), "issue", "close", str(issue_number)],
            cwd=str(project_dir),
            env=run_env,
            check=True,
            capture_output=True,
            text=True,
        )
        closed = True

    return TriageOutcome(
        mode=mode,
        applied_category=category,
        applied_state=mapped_state,
        posted_comment=comment_body,
        closed_issue=closed,
        out_of_scope_file=oos_rel,
        glossary_updated=glossary_updated,
        next_human_action="/implement" if canonical_state == "ready-for-agent" else "human-review",
    )


# ---------------------------------------------------------------------------
# 5. /wayfinder
# ---------------------------------------------------------------------------


@dataclass
class WayfinderOutcome:
    mode: str
    map_id: str | None = None
    ticket_ids: dict[str, str] = field(default_factory=dict)
    edges: list[tuple[str, str]] = field(default_factory=list)
    frontier: list[str] = field(default_factory=list)
    claimed_ticket: str | None = None
    resolved_ticket: str | None = None
    recommended_handoff: str | None = None
    refusal_reason: str | None = None


def run_wayfinder_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "chart-the-map" | "work-through-the-map"
    effort_slug: str,
    expected_digests: Mapping[str, str] | None = None,
    destination: str = "Spec for unified billing ledger",
    approve_chart: bool = True,
    initial_questions: Sequence[tuple[str, str, str, tuple[str, ...]]] = (),  # (slug, title, wf_type, blocked_by_slugs)
    fog_items: Sequence[str] = (),
    human_answer: str | None = None,
    graduated_question: tuple[str, str, str] | None = None,  # (slug, title, wf_type)
) -> WayfinderOutcome:
    """Exercise standalone `/wayfinder` across `chart-the-map` and `work-through-the-map` modes."""
    assert_strict_single_install(skill_dir, "wayfinder")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    digests = expected_digests or {}
    for rel in (
        "references/grilling.md",
        "references/domain-modeling/procedure.md",
        "references/domain-modeling/GLOSSARY-FORMAT.md",
        "references/domain-modeling/ADR-FORMAT.md",
        "references/research.md",
        "references/prototype/procedure.md",
        "references/prototype/LOGIC.md",
        "references/prototype/UI.md",
    ):
        _read_packaged_file(skill_dir, rel, generated_md=True, expected_sha256=digests.get(rel))

    for marker in ("## Destination", "## Decisions so far", "## Not yet specified", "## Out of scope"):
        if marker not in prompt:
            raise PlanningClientError(f"wayfinder/SKILL.md missing map section {marker!r}")

    tracker_cfg = _require_tracker_config(project_dir)
    if "## Wayfinding operations" not in tracker_cfg:
        raise PlanningClientError("missing-prerequisite:wayfinding-operations-in-tracker-config")

    map_rel = f".scratch/{effort_slug}/map.md"
    map_path = project_dir / map_rel
    issues_dir = project_dir / ".scratch" / effort_slug / "issues"

    if mode == "chart-the-map":
        if not initial_questions and not fog_items:
            return WayfinderOutcome(mode=mode, refusal_reason="no-fog-skip-map")
        if not approve_chart:
            return WayfinderOutcome(mode=mode, refusal_reason="awaiting-map-approval")

        issues_dir.mkdir(parents=True, exist_ok=True)
        fog_lines = "\n".join(f"- {f}" for f in fog_items) if fog_items else "None"
        map_path.write_text(
            f"# Wayfinder: {effort_slug}\n\n"
            f"Labels: wayfinder:map\n\n"
            f"## Destination\n\n{destination}\n\n"
            f"## Notes\n\nDomain decisions only; never apply ready-for-agent.\n\n"
            f"## Decisions so far\n\n"
            f"## Not yet specified\n\n{fog_lines}\n\n"
            f"## Out of scope\n\n",
            encoding="utf-8",
        )
        t_ids: dict[str, str] = {}
        num_by_slug: dict[str, str] = {}
        for idx, (slug, title, wf_type, _) in enumerate(initial_questions, start=1):
            if wf_type not in {"research", "prototype", "grilling", "task"}:
                raise PlanningClientError(f"invalid-wayfinder-type:{wf_type}")
            nn = f"{idx:02d}"
            rel = f".scratch/{effort_slug}/issues/{nn}-{slug}.md"
            t_ids[slug] = rel
            num_by_slug[slug] = nn

        edges: list[tuple[str, str]] = []
        for slug, title, wf_type, blockers in initial_questions:
            rel = t_ids[slug]
            blocker_nums = ", ".join(num_by_slug[b] for b in blockers) if blockers else "None"
            for b in blockers:
                edges.append((t_ids[b], rel))
            (project_dir / rel).write_text(
                f"# {title}\n\n"
                f"Parent: {map_rel}\n"
                f"Type: {wf_type}\n"
                f"Status: open\n"
                f"Blocked by: {blocker_nums}\n\n"
                f"## Question\n\n{title}?\n",
                encoding="utf-8",
            )
        frontier = [t_ids[slug] for slug, _, _, blockers in initial_questions if not blockers]
        return WayfinderOutcome(
            mode=mode,
            map_id=map_rel,
            ticket_ids=t_ids,
            edges=edges,
            frontier=frontier,
        )

    if mode == "work-through-the-map":
        if not map_path.is_file():
            raise PlanningClientError(f"missing-wayfinder-map:{map_rel}")
        ticket_files = sorted(issues_dir.glob("[0-9][0-9]-*.md"))
        statuses: dict[str, str] = {}
        parsed: list[tuple[str, Path, str, str, list[str]]] = []
        for tf in ticket_files:
            nn = tf.name[:2]
            txt = tf.read_text(encoding="utf-8")
            st = re.search(r"^Status:\s*(\S+)", txt, re.M).group(1)
            tp = re.search(r"^Type:\s*(\S+)", txt, re.M).group(1)
            title = re.search(r"^#\s+(.+)$", txt, re.M).group(1).strip()
            blk_raw = re.search(r"^Blocked by:\s*(.+)$", txt, re.M).group(1).strip()
            blks = [] if blk_raw == "None" else [b.strip() for b in blk_raw.split(",") if b.strip()]
            statuses[nn] = st
            parsed.append((nn, tf, title, tp, blks))

        # Frontier: open, unclaimed, all blockers resolved!
        frontier_candidates = [
            (nn, tf, title, tp)
            for nn, tf, title, tp, blks in parsed
            if statuses[nn] == "open" and all(statuses.get(b) == "resolved" for b in blks)
        ]
        if not frontier_candidates:
            return WayfinderOutcome(mode=mode, map_id=map_rel, frontier=[], recommended_handoff=f"/to-spec {map_rel}")

        nn, chosen_path, chosen_title, chosen_type = frontier_candidates[0]
        chosen_rel = chosen_path.relative_to(project_dir).as_posix()

        # Claim FIRST (`Status: claimed`) before any work!
        claimed_txt = re.sub(r"^Status:\s*open$", "Status: claimed", chosen_path.read_text(encoding="utf-8"), count=1, flags=re.M)
        chosen_path.write_text(claimed_txt, encoding="utf-8")

        # HITL boundary: never answer human's side of a grilling/prototype ticket!
        if chosen_type in {"grilling", "prototype"} and not human_answer:
            return WayfinderOutcome(
                mode=mode,
                map_id=map_rel,
                claimed_ticket=chosen_rel,
                refusal_reason="awaiting-human-decision-exchange",
            )

        answer_text = human_answer or "Confirmed primary-source API limit."
        resolved_txt = re.sub(r"^Status:\s*claimed$", "Status: resolved", chosen_path.read_text(encoding="utf-8"), count=1, flags=re.M)
        chosen_path.write_text(resolved_txt.rstrip("\n") + f"\n\n## Answer\n\n{answer_text}\n", encoding="utf-8")
        statuses[nn] = "resolved"

        # Update map Decisions-so-far by title (refer by name, never bare ID!) and graduate fog if provided.
        map_txt = map_path.read_text(encoding="utf-8")
        decision_line = f"- [{chosen_title}]({chosen_rel}): {answer_text}"
        map_txt = map_txt.replace("## Decisions so far\n\n", f"## Decisions so far\n\n{decision_line}\n\n", 1)

        if graduated_question is not None:
            g_slug, g_title, g_type = graduated_question
            next_idx = len(ticket_files) + 1
            g_nn = f"{next_idx:02d}"
            g_rel = f".scratch/{effort_slug}/issues/{g_nn}-{g_slug}.md"
            (project_dir / g_rel).write_text(
                f"# {g_title}\n\nParent: {map_rel}\nType: {g_type}\nStatus: open\nBlocked by: None\n\n## Question\n\n{g_title}?\n",
                encoding="utf-8",
            )
            # Clear graduated fog from Not yet specified.
            map_txt = re.sub(r"## Not yet specified\n\n- [^\n]+\n", "## Not yet specified\n\nNone\n", map_txt, count=1)
            statuses[g_nn] = "open"
            parsed.append((g_nn, project_dir / g_rel, g_title, g_type, []))

        map_path.write_text(map_txt, encoding="utf-8")

        remaining_frontier = [
            tf.relative_to(project_dir).as_posix()
            for p_nn, tf, _, _, blks in parsed
            if statuses[p_nn] == "open" and all(statuses.get(b) == "resolved" for b in blks)
        ]
        handoff = f"/to-spec {map_rel}" if not remaining_frontier else None
        return WayfinderOutcome(
            mode=mode,
            map_id=map_rel,
            claimed_ticket=chosen_rel,
            resolved_ticket=chosen_rel,
            frontier=remaining_frontier,
            recommended_handoff=handoff,
        )

    raise PlanningClientError(f"unsupported wayfinder mode {mode!r}")


# ---------------------------------------------------------------------------
# 6. /github-repo-setup
# ---------------------------------------------------------------------------


@dataclass
class GithubRepoSetupOutcome:
    mode: str
    visibility: str | None = None
    repo_name: str = ""
    owner: str = ""
    scaffold_files: list[str] = field(default_factory=list)
    published_sha: str | None = None
    remote_sha: str | None = None
    refusal_reason: str | None = None


def run_github_repo_setup_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "private-visibility" | "public-visibility"
    explicit_visibility_answer: str | None,
    license_choice: str = "MIT",  # "MIT" | "defer"
    copyright_holder: str = "Fixture Maintainer",
    tracker_bin: Path,
    remote_bare_repo: Path,
    staged_secret_text: str | None = None,
    env: Mapping[str, str] | None = None,
) -> GithubRepoSetupOutcome:
    """Exercise standalone `/github-repo-setup` across private and public visibility, mandatory ask and secret guard."""
    assert_strict_single_install(skill_dir, "github-repo-setup")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    for marker in (
        'Always ask the user: "Should this repository be private or public?"',
        "gh repo create",
        ".github/CODEOWNERS",
        "SECURITY.md",
    ):
        if marker not in prompt:
            raise PlanningClientError(f"github-repo-setup/SKILL.md missing marker {marker!r}")

    # Parse required scaffold table paths directly from packaged `github-repo-setup/SKILL.md`!
    table_paths = re.findall(r"^\|\s*`([^`]+)`\s*\|", prompt, re.M)
    if len(table_paths) < 9:
        raise PlanningClientError("github-repo-setup/SKILL.md scaffold table incomplete")

    repo_name = project_dir.name
    run_env = dict(os.environ if env is None else env)
    if not tracker_bin.is_file():
        raise PlanningClientError("missing-prerequisite:gh-cli")

    auth_proc = subprocess.run([str(tracker_bin), "auth", "status"], cwd=str(project_dir), env=run_env, capture_output=True, text=True)
    if auth_proc.returncode != 0:
        raise PlanningClientError(f"missing-prerequisite:gh-auth:{auth_proc.stderr.strip()}")
    login_proc = subprocess.run(
        [str(tracker_bin), "api", "user", "--jq", ".login"],
        cwd=str(project_dir),
        env=run_env,
        capture_output=True,
        text=True,
        check=True,
    )
    owner = login_proc.stdout.strip()

    # Step 2: Mandatory visibility checkpoint on EVERY invocation!
    if explicit_visibility_answer not in {"private", "public"}:
        return GithubRepoSetupOutcome(
            mode=mode,
            repo_name=repo_name,
            owner=owner,
            refusal_reason="awaiting-explicit-visibility-choice",
        )
    expected_vis = "private" if mode == "private-visibility" else "public"
    if explicit_visibility_answer != expected_vis:
        raise PlanningClientError(f"visibility-mode-mismatch:{explicit_visibility_answer}!={expected_vis}")

    # Step 3: Create scaffold files matching table_paths, preserving existing files!
    defaults = {
        "README.md": f"# {repo_name}\n\nInitial repository scaffold.\n",
        ".gitignore": ".env\n*.pem\n__pycache__/\n!.env.example\n",
        ".editorconfig": "root = true\n\n[*]\nend_of_line = lf\ninsert_final_newline = true\n",
        ".gitattributes": "* text=auto eol=lf\n",
        "CONTRIBUTING.md": "# Contributing\n\nOpen a pull request and run repository checks.\n",
        "SECURITY.md": "# Security Policy\n\nReport vulnerabilities privately to security@example.invalid.\n",
        ".github/pull_request_template.md": "## Summary\n\n## Validation\n\n## Related Issues\n",
        ".github/CODEOWNERS": f"* @{owner}\n",
    }
    written: list[str] = []
    for rel in table_paths:
        if rel == "LICENSE":
            if license_choice == "defer":
                continue
            lpath = project_dir / "LICENSE"
            if not lpath.exists():
                lpath.write_text(f"MIT License\n\nCopyright (c) 2026 {copyright_holder}\n", encoding="utf-8")
            written.append("LICENSE")
        elif rel.endswith("/"):
            tpl_dir = project_dir / rel.rstrip("/")
            tpl_dir.mkdir(parents=True, exist_ok=True)
            for fname, fbody in (
                ("bug_report.yml", "name: Bug Report\ndescription: Report a defect (see SECURITY.md for vulnerabilities)\n"),
                ("feature_request.yml", "name: Feature Request\ndescription: Propose an improvement\n"),
            ):
                fp = tpl_dir / fname
                if not fp.exists():
                    fp.write_text(fbody, encoding="utf-8")
                written.append(f"{rel.rstrip('/')}/{fname}")
        else:
            fp = project_dir / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            if not fp.exists():
                fp.write_text(defaults.get(rel, f"# {rel}\n"), encoding="utf-8")
            written.append(rel)

    # Step 4: Git init if absent, whitespace & secret check, focused commit (preserving unrelated unstaged files!).
    if not (project_dir / ".git").exists():
        _git(project_dir, "init", "--initial-branch=main", env=run_env)
        _git(project_dir, "config", "user.name", "Setup User", env=run_env)
        _git(project_dir, "config", "user.email", "setup@example.invalid", env=run_env)
        _git(project_dir, "config", "commit.gpgsign", "false", env=run_env)

    if staged_secret_text is not None:
        sec_path = project_dir / "config_probe.txt"
        sec_path.write_text(staged_secret_text, encoding="utf-8")
        _git(project_dir, "add", "--", "config_probe.txt", env=run_env)

    for rel in written:
        _git(project_dir, "add", "--", rel, env=run_env)

    staged_diff = _git(project_dir, "diff", "--cached", env=run_env).stdout
    if re.search(r"(ghp_[A-Za-z0-9]{10,}|sk-[A-Za-z0-9]{10,}|PRIVATE KEY)", staged_diff):
        return GithubRepoSetupOutcome(
            mode=mode,
            visibility=explicit_visibility_answer,
            repo_name=repo_name,
            owner=owner,
            scaffold_files=written,
            refusal_reason="credential-exposure-in-staged-diff",
        )

    _git(project_dir, "diff", "--cached", "--check", env=run_env)
    if staged_diff.strip():
        _git(project_dir, "commit", "-q", "-m", "chore: initial repository scaffold", env=run_env)

    branch = _git(project_dir, "symbolic-ref", "--short", "HEAD", env=run_env).stdout.strip()
    local_head = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()

    # Step 5 & 6: Create remote via substitute `gh repo create`, push branch, verify remote SHA matches local HEAD.
    create_env = {**run_env, "SUBSTITUTE_BARE_REMOTE": str(remote_bare_repo)}
    cp = subprocess.run(
        [
            str(tracker_bin),
            "repo",
            "create",
            f"{owner}/{repo_name}",
            f"--{explicit_visibility_answer}",
            f"--source={project_dir}",
            "--remote=origin",
        ],
        cwd=str(project_dir),
        env=create_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if cp.returncode != 0:
        raise PlanningClientError(f"repo-create-failed:{(cp.stderr or cp.stdout).strip()}")

    _git(project_dir, "push", "--set-upstream", "origin", branch, env=run_env)
    remote_sha_proc = subprocess.run(
        [str(tracker_bin), "api", f"repos/{owner}/{repo_name}/commits/{branch}", "--jq", ".sha"],
        cwd=str(project_dir),
        env=create_env,
        capture_output=True,
        text=True,
        check=True,
    )
    remote_sha = remote_sha_proc.stdout.strip()
    if remote_sha != local_head:
        raise PlanningClientError(f"remote-sha-mismatch:{remote_sha}!={local_head}")

    return GithubRepoSetupOutcome(
        mode=mode,
        visibility=explicit_visibility_answer,
        repo_name=repo_name,
        owner=owner,
        scaffold_files=written,
        published_sha=local_head,
        remote_sha=remote_sha,
    )


# ---------------------------------------------------------------------------
# 7. Remaining discovery, architecture, research, prototyping, coordinator & authoring Skills
# ---------------------------------------------------------------------------


def run_ask_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    goal: str,  # "new-feature-in-repo" | "foggy-effort" | "phase-boundary" | "hard-bug"
) -> dict[str, object]:
    """Exercise standalone `/ask`: parses packaged `SKILL.md` + `PHASE-BOUNDARIES.md`, suggests workflow without running it."""
    assert_strict_single_install(skill_dir, "ask")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    boundaries = _read_packaged_file(skill_dir, "PHASE-BOUNDARIES.md")
    for required in ("Continue", "`/clear`", "`/handoff`", "Subagent", "`/compact`"):
        if required not in boundaries:
            raise PlanningClientError(f"ask/PHASE-BOUNDARIES.md missing option {required!r}")
    if "do not run the workflow from\nthis skill" not in prompt and "do not run the workflow from this skill" not in prompt:
        raise PlanningClientError("ask/SKILL.md missing non-execution boundary")

    routes = {
        "new-feature-in-repo": ("/grill-with-docs", ("docs/agents/domain.md",)),
        "foggy-effort": ("/wayfinder", ("docs/agents/issue-tracker.md",)),
        "hard-bug": ("/diagnosing-bugs", ()),
        "phase-boundary": ("Continue", ()),
    }
    recommended, prereq_files = routes[goal]
    missing_prereqs = [p for p in prereq_files if not (project_dir / p).is_file()]
    target_skill_name = recommended.lstrip("/")
    target_installed = (skill_dir.parent / target_skill_name / "SKILL.md").is_file() if recommended.startswith("/") else True
    return {
        "recommended": recommended,
        "executed_recommended": False,
        "target_installed": target_installed,
        "missing_prerequisites": missing_prereqs,
        "phase_options_count": 5,
    }


def run_improve_architecture_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "directed-scan" | "hotspot-scan"
    report_dir: Path,
    expected_digests: Mapping[str, str] | None = None,
    target_module: str | None = None,
    picked_candidate: str | None = None,
    new_glossary_term: tuple[str, str] | None = None,
    rejected_adr_reason: tuple[str, str, bool] | None = None,  # (slug, reason, load_bearing)
    env: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Exercise standalone `/improve-codebase-architecture` across directed-scan and hotspot-scan modes."""
    assert_strict_single_install(skill_dir, "improve-codebase-architecture")
    _read_packaged_file(skill_dir, "SKILL.md")
    html_spec = _read_packaged_file(skill_dir, "HTML-REPORT.md")
    digests = expected_digests or {}
    for rel in (
        "references/codebase-design/procedure.md",
        "references/codebase-design/DEEPENING.md",
        "references/codebase-design/DESIGN-IT-TWICE.md",
        "references/grilling.md",
        "references/domain-modeling/procedure.md",
        "references/domain-modeling/GLOSSARY-FORMAT.md",
        "references/domain-modeling/ADR-FORMAT.md",
    ):
        _read_packaged_file(skill_dir, rel, generated_md=True, expected_sha256=digests.get(rel))

    html_scaffolds = _extract_fenced_blocks(html_spec, "html")
    if not html_scaffolds or 'class="dark"' not in html_scaffolds[0]:
        raise PlanningClientError("HTML-REPORT.md missing dark-mode HTML scaffold")

    # Record initial tracked file hashes to prove application code is NEVER modified!
    code_before = {
        p.relative_to(project_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(project_dir.rglob("*.py"))
        if ".git" not in p.parts
    }

    if mode == "directed-scan":
        if not target_module:
            raise PlanningClientError("directed-scan requires target_module")
        scanned_focus = target_module
    elif mode == "hotspot-scan":
        log_out = _git(project_dir, "log", "--name-only", "--pretty=format:", env=env).stdout.splitlines()
        counts: dict[str, int] = {}
        for ln in log_out:
            if ln.strip().endswith(".py"):
                counts[ln.strip()] = counts.get(ln.strip(), 0) + 1
        scanned_focus = max(counts, key=counts.get) if counts else "src/"
    else:
        raise PlanningClientError(f"unsupported mode {mode!r}")

    glossary_term = "Order"
    if (project_dir / "GLOSSARY.md").is_file():
        m = re.search(r"^\*\*([^*\n]+)\*\*:", (project_dir / "GLOSSARY.md").read_text(encoding="utf-8"), re.M)
        if m:
            glossary_term = m.group(1)

    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"architecture-review-{mode}.html"
    candidate_html = (
        f"<article><h2>Collapse {glossary_term} intake module</h2>"
        f"<span class='badge'>Strong</span><p class='font-mono text-sm'>{scanned_focus}</p>"
        f"<p>Shallow module interface leaks across the seam; deepen for locality and leverage.</p></article>"
    )
    rendered_html = (
        html_scaffolds[0]
        .replace("{{repo name}}", project_dir.name)
        .replace("<section id=\"candidates\" class=\"space-y-10\">...</section>", f"<section id=\"candidates\">{candidate_html}</section>")
    )
    report_path.write_text(rendered_html, encoding="utf-8")
    if report_path.resolve().is_relative_to(project_dir.resolve()):
        raise PlanningClientError("HTML report must be written outside the repository")

    # Stop after writing report unless user picks a candidate!
    adr_written: str | None = None
    if picked_candidate is not None:
        if new_glossary_term is not None:
            t_name, t_def = new_glossary_term
            gp = project_dir / "GLOSSARY.md"
            prev = gp.read_text(encoding="utf-8") if gp.is_file() else "# Glossary\n\n## Language\n"
            gp.write_text(prev.rstrip("\n") + f"\n\n**{t_name}**:\n{t_def}\n", encoding="utf-8")
        if rejected_adr_reason is not None:
            slug, reason, load_bearing = rejected_adr_reason
            if load_bearing:
                adr_dir = project_dir / "docs" / "adr"
                adr_dir.mkdir(parents=True, exist_ok=True)
                adr_file = adr_dir / f"0001-{slug}.md"
                adr_file.write_text(f"# Do not collapse {picked_candidate}\n\n{reason}\n", encoding="utf-8")
                adr_written = adr_file.relative_to(project_dir).as_posix()

    code_after = {
        p.relative_to(project_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(project_dir.rglob("*.py"))
        if ".git" not in p.parts
    }
    if code_before != code_after:
        raise PlanningClientError("improve-codebase-architecture modified application code")

    return {
        "mode": mode,
        "scanned_focus": scanned_focus,
        "report_path": str(report_path),
        "stopped_for_selection": picked_candidate is None,
        "adr_written": adr_written,
    }


def run_loop_me_workflow(
    *,
    skill_dir: Path,
    workspace_dir: Path,
    mode: str,  # "named-workflow" | "discover-workflows"
    expected_grilling_sha256: str | None = None,
    workflow_slug: str | None = None,
    human_answers: Sequence[str] = (),
) -> dict[str, object]:
    """Exercise standalone `/loop-me` across `named-workflow` and `discover-workflows` modes."""
    assert_strict_single_install(skill_dir, "loop-me")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    _read_packaged_file(
        skill_dir, "references/grilling.md", generated_md=True, expected_sha256=expected_grilling_sha256
    )
    for term in ("Trigger", "Checkpoint", "Push right", "Brief", "workflows/*.md", "NOTES.md"):
        if term not in prompt:
            raise PlanningClientError(f"loop-me/SKILL.md missing vocabulary {term!r}")

    workspace_dir.mkdir(parents=True, exist_ok=True)
    notes_path = workspace_dir / "NOTES.md"

    if not human_answers:
        return {"mode": mode, "refusal_reason": "awaiting-human-grilling-answers", "spec_written": None}

    if mode == "discover-workflows":
        # When NOTES.md is absent/thin, interview about the user's world first and record NOTES.md.
        notes_path.write_text(
            "# World Notes\n\n- Channels: GitHub notifications, morning calendar.\n"
            f"- Settled from interview: {human_answers[0]}\n",
            encoding="utf-8",
        )
        slug = workflow_slug or "morning-inbox-triage"
    elif mode == "named-workflow":
        if not workflow_slug:
            raise PlanningClientError("named-workflow requires workflow_slug")
        slug = workflow_slug
        if not notes_path.is_file():
            notes_path.write_text(f"# World Notes\n\n- Context: {human_answers[0]}\n", encoding="utf-8")
    else:
        raise PlanningClientError(f"unsupported loop-me mode {mode!r}")

    wf_dir = workspace_dir / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    spec_path = wf_dir / f"{slug}.md"
    spec_path.write_text(
        f"# Workflow: {slug}\n\n"
        f"- **Trigger**: Event ({human_answers[0]})\n"
        f"- **Push right**: Prepare full diff summary before checkpoint.\n"
        f"- **Checkpoint**: Human approves final brief.\n",
        encoding="utf-8",
    )
    return {
        "mode": mode,
        "notes_exists": notes_path.is_file(),
        "spec_written": spec_path.relative_to(workspace_dir).as_posix(),
        "refusal_reason": None,
    }


def run_prototype_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "logic-branch" | "ui-branch" | "direct-ticket" | "nested"
    question: str,
    resolved: bool = True,
    ticket_number: int | None = None,
    tracker_bin: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Exercise standalone `/prototype` across logic-branch, ui-branch, direct-ticket and nested modes."""
    assert_strict_single_install(skill_dir, "prototype")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    logic_doc = _read_packaged_file(skill_dir, "LOGIC.md")
    ui_doc = _read_packaged_file(skill_dir, "UI.md")
    if "## Owning the transition, or not" not in prompt:
        raise PlanningClientError("prototype/SKILL.md missing transition ownership section")
    if "Guided walkthroughs" not in logic_doc or "PrototypeSwitcher" not in ui_doc:
        raise PlanningClientError("prototype branch guides missing required structure")

    run_env = dict(os.environ if env is None else env)
    orig_branch = _git(project_dir, "symbolic-ref", "--short", "HEAD", env=run_env).stdout.strip()
    proto_branch = f"prototype/{mode}"
    _git(project_dir, "checkout", "-q", "-b", proto_branch, env=run_env)

    if mode in {"logic-branch", "nested", "direct-ticket"}:
        artifact = project_dir / "order-state.prototype.html"
        artifact.write_text(
            f"<!doctype html><html><body><h1>{question}</h1>"
            "<script>export function reduce(state, action) { return state; }</script>"
            "<div id='state'>idle</div><button>Advance</button></body></html>\n",
            encoding="utf-8",
        )
        rel_artifact = artifact.name
    elif mode == "ui-branch":
        artifact = project_dir / "settings.prototype.tsx"
        artifact.write_text(
            f"// {question} (3 structurally distinct variants via ?variant=)\n"
            "export const VariantA = () => '<main>Table</main>';\n"
            "export const VariantB = () => '<aside>Split</aside>';\n"
            "export const VariantC = () => '<section>Timeline</section>';\n"
            "export const PrototypeSwitcher = () => '<nav>?variant=A|B|C</nav>';\n",
            encoding="utf-8",
        )
        rel_artifact = artifact.name
    else:
        raise PlanningClientError(f"unsupported prototype mode {mode!r}")

    _git(project_dir, "add", "--", rel_artifact, env=run_env)
    _git(project_dir, "commit", "-q", "-m", f"prototype: {question}", env=run_env)
    proto_sha = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
    _git(project_dir, "checkout", "-q", orig_branch, env=run_env)

    tracker_writes: list[str] = []
    if mode == "nested":
        # Nested prototype records NOTHING on tracker!
        pass
    elif mode == "direct-ticket":
        if ticket_number is None or tracker_bin is None or not tracker_bin.is_file():
            raise PlanningClientError("missing-prerequisite:tracker-cli")
        subprocess.run(
            [str(tracker_bin), "issue", "comment", str(ticket_number), "--body", f"Prototype `{proto_branch}@{proto_sha}` verdict: {'resolved' if resolved else 'inconclusive'}"],
            cwd=str(project_dir),
            env=run_env,
            check=True,
            capture_output=True,
            text=True,
        )
        tracker_writes.append("comment")
        if resolved:
            subprocess.run(
                [str(tracker_bin), "issue", "close", str(ticket_number)],
                cwd=str(project_dir),
                env=run_env,
                check=True,
                capture_output=True,
                text=True,
            )
            tracker_writes.append("close")

    return {
        "mode": mode,
        "branch": proto_branch,
        "sha": proto_sha,
        "artifact": rel_artifact,
        "tracker_writes": tracker_writes,
    }


def run_research_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "direct-ticket" | "nested"
    question: str,
    primary_source_file: Path,
    answered: bool = True,
    ticket_number: int | None = None,
    tracker_bin: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Exercise standalone `/research` across `direct-ticket` and `nested` modes."""
    assert_strict_single_install(skill_dir, "research")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    if "## Owning the transition, or not" not in prompt or "primary sources" not in prompt:
        raise PlanningClientError("research/SKILL.md missing primary-source or transition contract")
    if not primary_source_file.is_file():
        raise PlanningClientError(f"missing-primary-source:{primary_source_file}")

    run_env = dict(os.environ if env is None else env)
    fact = primary_source_file.read_text(encoding="utf-8").strip().splitlines()[0]
    notes_dir = project_dir / "docs" / "research"
    notes_dir.mkdir(parents=True, exist_ok=True)
    out_file = notes_dir / "findings.md"
    out_file.write_text(
        f"# Research: {question}\n\n"
        f"- Claim: `{fact}` (Source: `{primary_source_file.name}`)\n"
        f"- Status: {'answered' if answered else 'partial'}\n",
        encoding="utf-8",
    )
    rel_out = out_file.relative_to(project_dir).as_posix()

    if mode == "nested":
        return {
            "mode": mode,
            "findings_path": rel_out,
            "tracker_writes": [],
            "optional_successor": None,
        }

    if mode == "direct-ticket":
        if ticket_number is None or tracker_bin is None or not tracker_bin.is_file():
            raise PlanningClientError("missing-prerequisite:tracker-cli")
        _git(project_dir, "add", "--", rel_out, env=run_env)
        _git(project_dir, "commit", "-q", "-m", "docs(research): record primary-source findings", env=run_env)
        sha = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
        writes = ["commit"]
        subprocess.run(
            [str(tracker_bin), "issue", "comment", str(ticket_number), "--body", f"Findings in `{rel_out}` at `{sha}`."],
            cwd=str(project_dir),
            env=run_env,
            check=True,
            capture_output=True,
            text=True,
        )
        writes.append("comment")
        if answered:
            subprocess.run(
                [str(tracker_bin), "issue", "close", str(ticket_number)],
                cwd=str(project_dir),
                env=run_env,
                check=True,
                capture_output=True,
                text=True,
            )
            writes.append("close")
        return {
            "mode": mode,
            "findings_path": rel_out,
            "commit_sha": sha,
            "tracker_writes": writes,
            "optional_successor": "/to-spec",
        }

    raise PlanningClientError(f"unsupported research mode {mode!r}")


def run_retro_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    copilot_home: Path,
    session_id: str | None,
    expected_digests: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Exercise standalone `/retro` using packaged `writing-for-agents` references and exact session-ID lookup."""
    assert_strict_single_install(skill_dir, "retro")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    digests = expected_digests or {}
    wfa_proc = _read_packaged_file(
        skill_dir,
        "references/writing-for-agents/procedure.md",
        generated_md=True,
        expected_sha256=digests.get("references/writing-for-agents/procedure.md"),
    )
    _read_packaged_file(
        skill_dir,
        "references/writing-for-agents/SKILL-MECHANICS.md",
        generated_md=True,
        expected_sha256=digests.get("references/writing-for-agents/SKILL-MECHANICS.md"),
    )
    if "do not substitute another session" not in prompt or "Context pointers" not in wfa_proc:
        raise PlanningClientError("retro or packaged writing-for-agents contract incomplete")

    if not session_id:
        return {"refusal_reason": "missing-session-id", "candidates": []}
    events_file = copilot_home / "session-state" / session_id / "events.jsonl"
    if not events_file.is_file():
        # Never substitute a newer session log sitting beside it!
        return {"refusal_reason": f"unreadable-session-log:{session_id}", "candidates": []}

    events = [json.loads(ln) for ln in events_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    candidates: list[dict[str, str]] = []
    has_ci = (project_dir / ".github" / "workflows").is_dir() or (project_dir / ".git" / "hooks" / "pre-commit").is_file()
    if not has_ci:
        candidates.append({"category": "Automated checks", "proposal": "Connect lint/test guardrail in CI."})
    if sum(1 for e in events if e.get("tool") == "grep") >= 5:
        candidates.append({"category": "Navigation", "proposal": "Add a concise context pointer in AGENTS.md."})
    return {
        "refusal_reason": None,
        "session_id": session_id,
        "candidates": candidates,
        "mutated_repo": False,
    }


def run_chief_of_staff_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    copilot_home: Path,
    wiki_dir: Path | None,
    agreed_wiki_dir: Path | None,
    subagent_session_id: str | None,
    commit_ref: str,
    claim_date: str = "2026-12-20",
    expected_digests: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Exercise standalone `/chief-of-staff`: dated wiki ingest/query, packaged retro sampling, and location agreement."""
    assert_strict_single_install(skill_dir, "chief-of-staff")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    digests = expected_digests or {}
    retro_ref = _read_packaged_file(
        skill_dir,
        "references/retro/procedure.md",
        generated_md=True,
        expected_sha256=digests.get("references/retro/procedure.md"),
    )
    _read_packaged_file(
        skill_dir,
        "references/writing-for-agents/procedure.md",
        generated_md=True,
        expected_sha256=digests.get("references/writing-for-agents/procedure.md"),
    )
    _read_packaged_file(
        skill_dir,
        "references/writing-for-agents/SKILL-MECHANICS.md",
        generated_md=True,
        expected_sha256=digests.get("references/writing-for-agents/SKILL-MECHANICS.md"),
    )
    if "agree a location with the user before the first write" not in prompt or "events.jsonl" not in retro_ref:
        raise PlanningClientError("chief-of-staff or packaged retro reference incomplete")

    target_wiki = wiki_dir if (wiki_dir and wiki_dir.is_dir()) else agreed_wiki_dir
    if target_wiki is None:
        return {"refusal_reason": "awaiting-wiki-location-agreement", "wiki_updated": False}

    target_wiki.mkdir(parents=True, exist_ok=True)
    page_path = target_wiki / "allocation-seam.md"
    page_body = (
        f"# Allocation Seam\n\n"
        f"On {claim_date}, as of `{commit_ref}`, the subagent verified the order allocation adapter.\n"
    )
    # Guard against bare undated present-tense claims ("currently", "now").
    if re.search(r"\b(currently|now)\b", page_body, re.I):
        raise PlanningClientError("undated-present-claim-in-wiki")
    page_path.write_text(page_body, encoding="utf-8")
    index_path = target_wiki / "index.md"
    index_path.write_text(
        "# Wiki Index\n\n## Architecture\n\n- [Allocation Seam](./allocation-seam.md): Dated seam verification.\n",
        encoding="utf-8",
    )

    retro_status = "not-run"
    if subagent_session_id is not None:
        ev = copilot_home / "session-state" / subagent_session_id / "events.jsonl"
        retro_status = "sampled" if ev.is_file() else "gap-unreadable-subagent-log"

    return {
        "refusal_reason": None,
        "wiki_updated": True,
        "index_path": str(index_path),
        "retro_status": retro_status,
        "environment_offer_only": True,
    }


def run_teach_workflow(
    *,
    skill_dir: Path,
    workspace_dir: Path,
    topic: str,
    mission_why: str | None,
    lesson_slug: str = "ownership-borrowing",
) -> dict[str, object]:
    """Exercise standalone `/teach` using all 4 packaged `*-FORMAT.md` files."""
    assert_strict_single_install(skill_dir, "teach")
    _read_packaged_file(skill_dir, "SKILL.md")
    mission_fmt = _read_packaged_file(skill_dir, "MISSION-FORMAT.md")
    resources_fmt = _read_packaged_file(skill_dir, "RESOURCES-FORMAT.md")
    lr_fmt = _read_packaged_file(skill_dir, "LEARNING-RECORD-FORMAT.md")
    glossary_fmt = _read_packaged_file(skill_dir, "GLOSSARY-FORMAT.md")
    for needle, doc in (
        ("## Success looks like", mission_fmt),
        ("## Wisdom (Communities)", resources_fmt),
        ("0001-slug.md", lr_fmt),
        ("_Avoid_:", glossary_fmt),
    ):
        if needle not in doc:
            raise PlanningClientError(f"teach format doc missing {needle!r}")

    workspace_dir.mkdir(parents=True, exist_ok=True)
    mission_path = workspace_dir / "MISSION.md"
    if not mission_path.is_file() and not mission_why:
        return {"refusal_reason": "awaiting-mission-clarification", "lesson_path": None}

    if mission_why:
        mission_path.write_text(
            f"# Mission: {topic}\n\n## Why\n{mission_why}\n\n## Success looks like\n- Ship one CLI tool\n\n"
            "## Constraints\n- 30 min/day\n\n## Out of scope\n- Unsafe FFI\n",
            encoding="utf-8",
        )
    (workspace_dir / "RESOURCES.md").write_text(
        f"# {topic} Resources\n\n## Knowledge\n- [Official Book](https://doc.rust-lang.org/book/) — primary reference.\n\n"
        "## Wisdom (Communities)\n- Users forum — code review.\n",
        encoding="utf-8",
    )
    assets = workspace_dir / "assets"
    assets.mkdir(exist_ok=True)
    (assets / "course.css").write_text("body { max-width: 42rem; margin: 2rem auto; }\n", encoding="utf-8")
    ref_dir = workspace_dir / "reference"
    ref_dir.mkdir(exist_ok=True)
    (ref_dir / "glossary.html").write_text("<!doctype html><link rel='stylesheet' href='../assets/course.css'><h1>Glossary</h1>\n", encoding="utf-8")
    lr_dir = workspace_dir / "learning-records"
    lr_dir.mkdir(exist_ok=True)
    existing_lrs = sorted(lr_dir.glob("[0-9][0-9][0-9][0-9]-*.md"))
    next_lr = len(existing_lrs) + 1
    (lr_dir / f"{next_lr:04d}-{lesson_slug}.md").write_text(f"# {lesson_slug}\n\nDemonstrated borrow-checker rules.\n", encoding="utf-8")
    lessons_dir = workspace_dir / "lessons"
    lessons_dir.mkdir(exist_ok=True)
    lesson_path = lessons_dir / f"{next_lr:04d}-{lesson_slug}.html"
    lesson_path.write_text(
        "<!doctype html><html><head><link rel='stylesheet' href='../assets/course.css'></head>"
        "<body><a href='../reference/glossary.html'>Glossary</a>"
        "<p>Primary source: <a href='https://doc.rust-lang.org/book/'>The Book</a>. Ask follow-up questions!</p></body></html>\n",
        encoding="utf-8",
    )
    return {
        "refusal_reason": None,
        "lesson_path": lesson_path.relative_to(workspace_dir).as_posix(),
        "learning_record": f"learning-records/{next_lr:04d}-{lesson_slug}.md",
    }


def run_to_questionnaire_workflow(
    *,
    skill_dir: Path,
    workspace_dir: Path,
    slug: str,
    recipient: str | None,
    needed_decisions: Sequence[str],
) -> dict[str, object]:
    """Exercise standalone `/to-questionnaire` using packaged `<questionnaire-template>`."""
    assert_strict_single_install(skill_dir, "to-questionnaire")
    prompt = _read_packaged_file(skill_dir, "SKILL.md")
    tpl = _extract_xml_block(prompt, "questionnaire-template", source_label="to-questionnaire/SKILL.md")
    if "## Context" not in tpl or "## Anything else?" not in tpl:
        raise PlanningClientError("to-questionnaire template missing required sections")
    if not recipient or not needed_decisions:
        return {"refusal_reason": "awaiting-send-interview", "output_path": None}

    workspace_dir.mkdir(parents=True, exist_ok=True)
    out = workspace_dir / f"to-questionnaire-{slug}.md"
    q_blocks = "\n\n".join(f"### {q}\n\n_Why this matters: unblocks architecture scope._\n\n>\n" for q in needed_decisions)
    out.write_text(
        f"# {slug.replace('-', ' ').title()} Questionnaire\n\n"
        f"**Purpose:** Settle external constraints.\n\n"
        f"**From:** Engineering, **To:** {recipient}, **How your answers will be used:** Input to `/to-spec`.\n\n"
        f"## Context\n\nAligning integration boundaries.\n\n"
        f"## How to answer\n\nAsync before Friday; 'I don't know' is welcome.\n\n"
        f"## Core Questions\n\n{q_blocks}\n## Anything else?\n\n>\n",
        encoding="utf-8",
    )
    return {"refusal_reason": None, "output_path": out.name, "question_count": len(needed_decisions)}


def run_guidance_and_visual_skills(
    *,
    skill_name: str,
    skill_dir: Path,
    project_dir: Path,
) -> dict[str, object]:
    """Exercise standalone reference/guidance/visual Skills from their packaged resources."""
    assert_strict_single_install(skill_dir, skill_name)
    prompt = _read_packaged_file(skill_dir, "SKILL.md")

    if skill_name == "codebase-design":
        deep = _read_packaged_file(skill_dir, "DEEPENING.md")
        dit = _read_packaged_file(skill_dir, "DESIGN-IT-TWICE.md")
        for term in ("**Module**:", "**Interface**:", "**Depth**:", "**Seam**", "**Adapter**:", "**Leverage**:", "**Locality**:"):
            if term not in prompt:
                raise PlanningClientError(f"codebase-design missing term {term!r}")
        if "Ports & Adapters" not in deep or "Spawn 3+ sub-agents" not in dit:
            raise PlanningClientError("codebase-design sub-guides incomplete")
        return {"mode": "vocabulary-reference", "optional_handoffs": ("/to-spec", "/implement"), "started_successor": False}

    if skill_name == "mermaid-diagrams":
        _read_packaged_file(skill_dir, "README.md")
        refs = (
            "references/class-diagrams.md",
            "references/sequence-diagrams.md",
            "references/flowcharts.md",
            "references/erd-diagrams.md",
            "references/c4-diagrams.md",
            "references/architecture-diagrams.md",
            "references/advanced-features.md",
        )
        for r in refs:
            _read_packaged_file(skill_dir, r)
        diagram = "sequenceDiagram\n    participant Client\n    participant Ledger\n    Client->>Ledger: reserve(line)\n"
        return {"mode": "diagram-authoring", "references_verified": len(refs), "diagram": diagram}

    if skill_name == "perfect-docs":
        for topic_file in ("learn.md", "guides.md", "reference.md", "examples.md", "links.md", "style.md"):
            _read_packaged_file(skill_dir, topic_file)
        # Audit a sample docs directory in project_dir for missing Reference entries.
        exports = ("createLedger", "closePeriod")
        ref_page = (project_dir / "docs" / "reference.md").read_text(encoding="utf-8") if (project_dir / "docs" / "reference.md").is_file() else ""
        missing_entries = [ex for ex in exports if f"## {ex}" not in ref_page]
        return {"mode": "docs-audit-and-authoring", "missing_reference_entries": missing_entries}

    if skill_name == "show-me":
        if "sequenceDiagram" not in prompt or "```diff" not in prompt:
            raise PlanningClientError("show-me/SKILL.md missing visual patterns")
        return {"mode": "visual-explanation", "visual": "```text\nsubmitOrder\n  allocateLine\n```"}

    if skill_name == "software-factory":
        for sub in ("EXAMPLE-TASKS.md", "TICKET-TRACKERS.md", "GIT-HOSTS.md", "RUNNERS.md", "OBSERVABILITY-PLATFORMS.md"):
            _read_packaged_file(skill_dir, sub)
        for slot in ("Ticket tracker", "Ticket source", "Git host", "Orchestrator", "Runner", "Observability platform"):
            if slot not in prompt:
                raise PlanningClientError(f"software-factory missing slot {slot!r}")
        return {"mode": "factory-vocabulary", "slots_verified": 6}

    if skill_name == "wait-what":
        if "ASD-STE100" not in prompt or "GLOSSARY.md" not in prompt:
            raise PlanningClientError("wait-what/SKILL.md missing STE100 or GLOSSARY contract")
        terms = re.findall(r"^\*\*([^*\n]+)\*\*:", (project_dir / "GLOSSARY.md").read_text(encoding="utf-8"), re.M) if (project_dir / "GLOSSARY.md").is_file() else []
        return {"mode": "re-pitch", "glossary_terms_used": terms}

    if skill_name == "writing-for-agents":
        mech = _read_packaged_file(skill_dir, "SKILL-MECHANICS.md")
        if "disable-model-invocation: true" not in mech or "## Context pointers" not in prompt:
            raise PlanningClientError("writing-for-agents resources incomplete")
        return {"mode": "agent-document-guidance", "mechanics_verified": True}

    raise PlanningClientError(f"unsupported skill {skill_name!r}")
