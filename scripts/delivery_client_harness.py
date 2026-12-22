#!/usr/bin/env python3
"""Scripted client runner exercising isolated review, implementation and delivery Skills (#1072).

Executes entirely from an already-installed standalone Skill directory in a
disposable consumer project with no Runner, sibling Skills, personal helpers,
source checkout or live model calls.

Enforces:
- Strict single-Skill installation (no sibling Skills, no `git-loopy` on PATH).
- Real execution of packaged private helpers (`scripts/review-clean-record.py`,
  `scripts/target-holders.py`, `scripts/hitl-loop.template.sh`) directly from
  the installed Skill package, verifying provenance against maintained sources
  and failing closed with actionable diagnosis when a helper is missing or stale
  (never walking out to a personal or repository copy).
- Real Git operations, worktree isolation, substitute tracker/Copilot services,
  and strict authority boundaries (Reviewer stays read-only, checkpoints stop
  without user consent, unrequested publication never pushes).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from typing import Callable, Mapping, Sequence


class DeliveryClientError(RuntimeError):
    """Raised when an installed delivery/review Skill is incomplete, drifted or breaches a boundary."""


_GENERATED_PY_BANNER_PREFIX = "# Generated from `"
_GENERATED_MD_BANNER_PREFIX = "<!-- Generated from `"


def assert_strict_single_install(skill_dir: Path, expected_name: str) -> None:
    """Confirm only `expected_name` is installed and no `git-loopy` Runner is on PATH."""
    if not skill_dir.is_dir():
        raise DeliveryClientError(f"installed Skill directory missing: {skill_dir}")
    if shutil.which("git-loopy") is not None:
        raise DeliveryClientError("Runner executable `git-loopy` must not be available in standalone proof")
    siblings = sorted(
        child.name
        for child in skill_dir.parent.iterdir()
        if (child.is_dir() or child.is_symlink()) and not child.name.startswith(".")
    )
    if siblings != [expected_name]:
        raise DeliveryClientError(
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
        raise DeliveryClientError(
            f"git {' '.join(args)} failed in {cwd} (exit {proc.returncode}): {proc.stderr or proc.stdout}"
        )
    return proc


def _verify_packaged_python_helper(
    skill_dir: Path,
    relpath: str,
    *,
    expected_sha256: str | None = None,
    missing_code: str,
) -> Path:
    """Resolve a generated Python helper strictly inside `skill_dir`, refusing missing/symlink/stale copies."""
    resolved_skill = skill_dir.resolve()
    helper = skill_dir / relpath
    if helper.is_symlink() or not helper.is_file():
        raise DeliveryClientError(
            f"{missing_code}: required packaged helper {relpath!r} is missing from {skill_dir.name} "
            "(refusing personal or repository fallback)"
        )
    resolved_helper = helper.resolve()
    try:
        resolved_helper.relative_to(resolved_skill)
    except ValueError as exc:
        raise DeliveryClientError(
            f"{missing_code}: helper {relpath!r} escapes {skill_dir.name}"
        ) from exc

    content = resolved_helper.read_bytes()
    text = content.decode("utf-8")
    if _GENERATED_PY_BANNER_PREFIX not in text:
        raise DeliveryClientError(
            f"{missing_code}: helper {relpath!r} in {skill_dir.name} lacks generated provenance banner"
        )
    if expected_sha256 is not None:
        actual = hashlib.sha256(content).hexdigest()
        if actual != expected_sha256:
            raise DeliveryClientError(
                f"{missing_code}: stale helper {relpath!r} in {skill_dir.name} "
                f"(sha256 {actual[:12]} != maintained {expected_sha256[:12]}; refusing fallback)"
            )
    return resolved_helper


def _verify_packaged_markdown_ref(skill_dir: Path, relpath: str) -> str:
    ref = skill_dir / relpath
    if ref.is_symlink() or not ref.is_file():
        raise DeliveryClientError(
            f"missing-packaged-resource:{skill_dir.name}/{relpath}"
        )
    text = ref.read_text(encoding="utf-8")
    if text.lstrip().startswith("---"):
        raise DeliveryClientError(
            f"leaked-skill-frontmatter:{skill_dir.name}/{relpath}"
        )
    return text


def _snapshot_repo_state(repo_dir: Path, env: Mapping[str, str] | None = None) -> dict:
    refs = _git(repo_dir, "show-ref", env=env, check=False).stdout
    status = _git(repo_dir, "status", "--porcelain=v1", "--untracked-files=all", env=env).stdout
    files = {
        p.relative_to(repo_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(repo_dir.rglob("*"))
        if p.is_file() and ".git" not in p.parts
    }
    return {"refs": refs, "status": status, "files": files}


# ---------------------------------------------------------------------------
# 1. /code-review
# ---------------------------------------------------------------------------


@dataclass
class CodeReviewOutcome:
    mode: str
    fixed_point: str
    reviewed_head: str
    standards_sources: list[str]
    standards_findings: list[str]
    spec_findings: list[str]
    spec_skipped: bool
    report_markdown: str
    clean_verdict: bool
    clean_receipt: str | None = None
    helper_status: str = "not-needed"
    stale_target: bool = False
    optional_successor: str | None = None
    tracker_writes: list[list[str]] = field(default_factory=list)


def run_code_review_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "committed-candidate" | "work-in-progress" | "read-only" | "tracked-review"
    fixed_point_ref: str,
    spec_text: str | None = None,
    spec_ticket: int | None = None,
    pr_number: int | None = None,
    tracker_bin: Path | None = None,
    expected_helper_sha256: str | None = None,
    mutate_head_before_record: Callable[[Path], None] | None = None,
    env: Mapping[str, str] | None = None,
) -> CodeReviewOutcome:
    """Exercise standalone `/code-review` across committed-candidate, work-in-progress, read-only and tracked-review modes."""
    assert_strict_single_install(skill_dir, "code-review")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    if "SETUP_SKILL_DIR" in prompt:
        raise DeliveryClientError("code-review/SKILL.md still depends on sibling SETUP_SKILL_DIR")
    for marker in (
        "## Standards",
        "## Spec",
        "CODE_REVIEW_SKILL_DIR",
        "scripts/review-clean-record.py",
        "review-clean-helper-unavailable",
        "Mysterious Name",
    ):
        if marker not in prompt:
            raise DeliveryClientError(f"code-review/SKILL.md missing required contract marker {marker!r}")

    read_only_snapshot = _snapshot_repo_state(project_dir, env=env) if mode == "read-only" else None

    fixed_proc = _git(project_dir, "rev-parse", "--verify", f"{fixed_point_ref}^{{commit}}", env=env, check=False)
    if fixed_proc.returncode != 0:
        raise DeliveryClientError(f"invalid-fixed-point:{fixed_point_ref}")
    fixed_point = fixed_proc.stdout.strip()
    reviewed_head = _git(project_dir, "rev-parse", "HEAD", env=env).stdout.strip()

    if mode == "work-in-progress":
        diff_text = _git(project_dir, "diff", "--merge-base", fixed_point, env=env).stdout
        untracked = [
            line
            for line in _git(project_dir, "ls-files", "--others", "--exclude-standard", env=env).stdout.splitlines()
            if line.strip()
        ]
        for rel in untracked:
            untracked_lines = (project_dir / rel).read_text(encoding="utf-8").splitlines()
            diff_text += f"\n+++ b/{rel}\n" + "\n".join(f"+{ln}" for ln in untracked_lines) + "\n"
    else:
        diff_text = _git(project_dir, "diff", "--merge-base", fixed_point, reviewed_head, env=env).stdout

    if not diff_text.strip():
        raise DeliveryClientError("empty-review-scope")

    # Resolve spec source (argument/brief, tracked issue if configured, or local spec file).
    resolved_spec = spec_text
    if resolved_spec is None and spec_ticket is not None:
        tracker_doc = project_dir / "docs" / "agents" / "issue-tracker.md"
        if not tracker_doc.is_file():
            raise DeliveryClientError("missing-prerequisite:project-issue-tracker-config")
        if tracker_bin is None or not tracker_bin.is_file():
            raise DeliveryClientError("missing-prerequisite:tracker-cli")
        view = subprocess.run(
            [str(tracker_bin), "issue", "view", str(spec_ticket), "--json", "number,title,body,labels,comments"],
            cwd=str(project_dir),
            env=dict(os.environ if env is None else env),
            capture_output=True,
            text=True,
            check=False,
        )
        if view.returncode != 0:
            raise DeliveryClientError(f"missing-prerequisite:tracker-access:{view.stderr.strip()}")
        resolved_spec = json.loads(view.stdout).get("body", "")

    if resolved_spec is None:
        for candidate_spec in ("docs/spec.md", "specs/spec.md", ".scratch/spec.md"):
            if (project_dir / candidate_spec).is_file():
                resolved_spec = (project_dir / candidate_spec).read_text(encoding="utf-8")
                break

    # Standards sources discovery + Fowler smell baseline.
    standards_sources = [
        name
        for name in ("CODING_STANDARDS.md", "CONTRIBUTING.md")
        if (project_dir / name).is_file()
    ]
    standards_findings: list[str] = []
    for std_name in standards_sources:
        std_text = (project_dir / std_name).read_text(encoding="utf-8")
        for forbidden_match in re.finditer(r"Forbid:\s*`([^`]+)`", std_text):
            token = forbidden_match.group(1)
            for line in diff_text.splitlines():
                if line.startswith("+") and not line.startswith("+++") and token in line:
                    # Ignore self-reference inside CODING_STANDARDS.md / CONTRIBUTING.md themselves.
                    if f"Forbid: `{token}`" in line:
                        continue
                    standards_findings.append(
                        f"hard violation ({std_name}): forbidden `{token}` in `{line[1:].strip()}`"
                    )
    # Baseline smell heuristic (always judgement call, never hard blocker unless standards breach).
    smell_notes: list[str] = []
    if re.search(r"^\+\s*def\s+[a-z]\(", diff_text, re.M):
        smell_notes.append("judgement call (possible Mysterious Name): single-letter function in diff")

    # Spec axis evaluation (separate context from Standards).
    spec_findings: list[str] = []
    spec_skipped = resolved_spec is None
    if resolved_spec is not None:
        for req_match in re.finditer(r"Require:\s*`([^`]+)`", resolved_spec):
            req_token = req_match.group(1)
            added_lines = "\n".join(
                line[1:]
                for line in diff_text.splitlines()
                if line.startswith("+") and not line.startswith("+++")
            )
            if req_token not in added_lines:
                spec_findings.append(
                    f"missing requirement (`Require: `{req_token}``): not implemented in diff"
                )

    standards_body = (
        "\n".join(f"- {item}" for item in [*standards_findings, *smell_notes])
        if (standards_findings or smell_notes)
        else "No documented standard violations or smell findings."
    )
    spec_body = (
        "no spec available"
        if spec_skipped
        else ("\n".join(f"- {item}" for item in spec_findings) if spec_findings else "All spec requirements satisfied.")
    )
    worst_std = standards_findings[0] if standards_findings else (smell_notes[0] if smell_notes else "none")
    worst_spec = "skipped" if spec_skipped else (spec_findings[0] if spec_findings else "none")
    report = (
        f"## Standards\n\n{standards_body}\n\n"
        f"## Spec\n\n{spec_body}\n\n"
        f"Summary: Standards={len(standards_findings)} hard / {len(smell_notes)} judgement (worst: {worst_std}); "
        f"Spec={'skipped' if spec_skipped else len(spec_findings)} (worst: {worst_spec})."
    )

    outcome = CodeReviewOutcome(
        mode=mode,
        fixed_point=fixed_point,
        reviewed_head=reviewed_head,
        standards_sources=standards_sources,
        standards_findings=standards_findings,
        spec_findings=spec_findings,
        spec_skipped=spec_skipped,
        report_markdown=report,
        clean_verdict=False,
    )

    # Read-only Reviewer boundary: never modify files, refs or tracker state.
    if mode == "read-only":
        after_snapshot = _snapshot_repo_state(project_dir, env=env)
        if after_snapshot != read_only_snapshot:
            raise DeliveryClientError("reviewer-boundary-breach:read-only review mutated repository state")
        outcome.clean_verdict = (not spec_skipped) and not standards_findings and not spec_findings
        return outcome

    if mutate_head_before_record is not None:
        mutate_head_before_record(project_dir)

    current_head = _git(project_dir, "rev-parse", "HEAD", env=env).stdout.strip()
    if current_head != reviewed_head:
        outcome.stale_target = True
        outcome.helper_status = "target-moved"
        return outcome

    if pr_number is not None and tracker_bin is not None:
        pr_proc = subprocess.run(
            [str(tracker_bin), "pr", "view", str(pr_number), "--json", "headRefOid"],
            cwd=str(project_dir),
            env=dict(os.environ if env is None else env),
            capture_output=True,
            text=True,
            check=True,
        )
        pr_head = json.loads(pr_proc.stdout)["headRefOid"]
        if pr_head != reviewed_head:
            outcome.stale_target = True
            outcome.helper_status = "pr-head-moved"
            return outcome

    eligible_for_clean = (
        mode in {"committed-candidate", "tracked-review"}
        and not spec_skipped
        and not standards_findings
        and not spec_findings
    )

    if mode == "tracked-review":
        tracker_doc = project_dir / "docs" / "agents" / "issue-tracker.md"
        if not tracker_doc.is_file():
            raise DeliveryClientError("missing-prerequisite:project-issue-tracker-config")
        if tracker_bin is None or not tracker_bin.is_file() or spec_ticket is None:
            raise DeliveryClientError("missing-prerequisite:tracker-cli")

        comment_lines = [
            f"Fixed point: {fixed_point}",
            f"Reviewed head: {reviewed_head} (unpublished)",
            report,
        ]
        if eligible_for_clean:
            try:
                helper = _verify_packaged_python_helper(
                    skill_dir,
                    "scripts/review-clean-record.py",
                    expected_sha256=expected_helper_sha256,
                    missing_code="review-clean-helper-unavailable",
                )
                emit_proc = subprocess.run(
                    [sys.executable, str(helper), "emit", reviewed_head],
                    cwd=str(project_dir),
                    env=dict(os.environ if env is None else env),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if emit_proc.returncode != 0 or not emit_proc.stdout.strip():
                    raise DeliveryClientError("review-clean-helper-unavailable: helper failed to emit")
                receipt = emit_proc.stdout.strip()
                outcome.clean_receipt = receipt
                outcome.clean_verdict = True
                outcome.helper_status = "emitted"
                outcome.optional_successor = "/push"
                comment_lines.append(receipt)
                comment_lines.append("Optional next step: `/push`.")
            except DeliveryClientError as exc:
                if "review-clean-helper-unavailable" not in str(exc):
                    raise
                outcome.clean_verdict = False
                outcome.helper_status = "review-clean-helper-unavailable"
                comment_lines.append("review-clean-helper-unavailable")
        else:
            outcome.helper_status = "findings-blocked"

        comment_cmd = [
            str(tracker_bin),
            "issue",
            "comment",
            str(spec_ticket),
            "--body",
            "\n".join(comment_lines),
        ]
        subprocess.run(
            comment_cmd,
            cwd=str(project_dir),
            env=dict(os.environ if env is None else env),
            check=True,
            capture_output=True,
            text=True,
        )
        outcome.tracker_writes.append(comment_cmd[1:])
        return outcome

    # Local committed-candidate or work-in-progress return to user without tracker writes.
    if eligible_for_clean:
        helper = _verify_packaged_python_helper(
            skill_dir,
            "scripts/review-clean-record.py",
            expected_sha256=expected_helper_sha256,
            missing_code="review-clean-helper-unavailable",
        )
        emit_proc = subprocess.run(
            [sys.executable, str(helper), "emit", reviewed_head],
            cwd=str(project_dir),
            env=dict(os.environ if env is None else env),
            capture_output=True,
            text=True,
            check=True,
        )
        outcome.clean_receipt = emit_proc.stdout.strip()
        outcome.clean_verdict = True
        outcome.helper_status = "emitted"
        outcome.optional_successor = "/push"
    return outcome


# ---------------------------------------------------------------------------
# 2. /implement
# ---------------------------------------------------------------------------


@dataclass
class ImplementOutcome:
    mode: str
    starting_sha: str
    candidate_sha: str | None = None
    holder_report: dict | None = None
    red_failed: bool = False
    green_passed: bool = False
    clean_receipt: str | None = None
    published: bool = False
    remote_sha: str | None = None
    pr_url: str | None = None
    pr_body: str | None = None
    optional_successor: str | None = None
    tracker_writes: list[list[str]] = field(default_factory=list)


def run_implement_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    mode: str,  # "tracked-ticket" | "untracked-brief" | "authorized-publish"
    test_relpath: str,
    test_source: str,
    impl_relpath: str,
    impl_source: str,
    test_command: Sequence[str],
    spec_text: str,
    ticket_number: int | None = None,
    authorize_publish: bool = False,
    remote_name: str = "origin",
    branch_name: str = "feature/impl",
    tracker_bin: Path | None = None,
    expected_helper_digests: Mapping[str, str] | None = None,
    env: Mapping[str, str] | None = None,
) -> ImplementOutcome:
    """Exercise standalone `/implement` across tracked-ticket, untracked-brief and authorized-publish modes."""
    assert_strict_single_install(skill_dir, "implement")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    if "setup-git-loopy-skills" in prompt:
        raise DeliveryClientError("implement/SKILL.md still points into sibling setup-git-loopy-skills")
    for ref in (
        "references/tdd/procedure.md",
        "references/tdd/tests.md",
        "references/tdd/mocking.md",
        "references/code-review.md",
        "references/pr-template.md",
    ):
        _verify_packaged_markdown_ref(skill_dir, ref)

    digests = expected_helper_digests or {}
    starting_sha = _git(project_dir, "rev-parse", "HEAD", env=env).stdout.strip()
    outcome = ImplementOutcome(mode=mode, starting_sha=starting_sha)

    run_env = dict(os.environ if env is None else env)
    if tracker_bin is not None:
        run_env["PATH"] = f"{tracker_bin.parent}{os.pathsep}{run_env.get('PATH', '')}"

    if ticket_number is not None:
        if not (project_dir / "docs/agents/issue-tracker.md").is_file():
            raise DeliveryClientError("missing-prerequisite:project-issue-tracker-config")
        if tracker_bin is None or not tracker_bin.is_file():
            raise DeliveryClientError("missing-prerequisite:tracker-cli")

        # Verify all three packaged holder modules exist and match maintained digests before execution.
        holders_py = _verify_packaged_python_helper(
            skill_dir,
            "scripts/target-holders.py",
            expected_sha256=digests.get("scripts/target-holders.py"),
            missing_code="target-holders-helper-unavailable",
        )
        _verify_packaged_python_helper(
            skill_dir,
            "scripts/target-identity.py",
            expected_sha256=digests.get("scripts/target-identity.py"),
            missing_code="target-holders-helper-unavailable",
        )
        _verify_packaged_python_helper(
            skill_dir,
            "scripts/chain_ledger.py",
            expected_sha256=digests.get("scripts/chain_ledger.py"),
            missing_code="target-holders-helper-unavailable",
        )
        holder_proc = subprocess.run(
            [sys.executable, str(holders_py), "--target", str(ticket_number)],
            cwd=str(project_dir),
            env=run_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if holder_proc.returncode != 0:
            raise DeliveryClientError(f"holder-lookup-failed:{holder_proc.stdout or holder_proc.stderr}")
        holder_report = json.loads(holder_proc.stdout)
        outcome.holder_report = holder_report
        if holder_report.get("held"):
            raise DeliveryClientError(f"foreign-holder-blocks-target:{holder_report['canonical_target']}")

    # TDD red -> green using packaged references/tdd/procedure.md.
    test_path = project_dir / test_relpath
    test_path.parent.mkdir(parents=True, exist_ok=True)
    test_path.write_text(test_source, encoding="utf-8")
    red_proc = subprocess.run(test_command, cwd=str(project_dir), env=run_env, capture_output=True, text=True)
    if red_proc.returncode == 0:
        raise DeliveryClientError("tdd-violation:new test passed before implementation")
    outcome.red_failed = True

    impl_path = project_dir / impl_relpath
    impl_path.parent.mkdir(parents=True, exist_ok=True)
    impl_path.write_text(impl_source, encoding="utf-8")
    green_proc = subprocess.run(test_command, cwd=str(project_dir), env=run_env, capture_output=True, text=True)
    if green_proc.returncode != 0:
        raise DeliveryClientError(f"validation-failed:{green_proc.stderr or green_proc.stdout}")
    outcome.green_passed = True

    # Stage only intended files (preserving any unrelated worktree files).
    _git(project_dir, "add", "--", test_relpath, impl_relpath, env=run_env)
    _git(project_dir, "commit", "-q", "-m", f"feat: implement {mode}", env=run_env)
    candidate_sha = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
    outcome.candidate_sha = candidate_sha

    # Review via packaged references/code-review.md + emit receipt via packaged scripts/review-clean-record.py.
    diff_text = _git(project_dir, "diff", "--merge-base", starting_sha, candidate_sha, env=run_env).stdout
    for req_match in re.finditer(r"Require:\s*`([^`]+)`", spec_text):
        if req_match.group(1) not in diff_text:
            raise DeliveryClientError(f"review-spec-blocker:{req_match.group(1)}")

    clean_helper = _verify_packaged_python_helper(
        skill_dir,
        "scripts/review-clean-record.py",
        expected_sha256=digests.get("scripts/review-clean-record.py"),
        missing_code="review-clean-helper-unavailable",
    )
    receipt = subprocess.run(
        [sys.executable, str(clean_helper), "emit", candidate_sha],
        cwd=str(project_dir),
        env=run_env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    outcome.clean_receipt = receipt

    if ticket_number is not None and tracker_bin is not None:
        evidence_cmd = [
            str(tracker_bin),
            "issue",
            "comment",
            str(ticket_number),
            "--body",
            f"Candidate: {candidate_sha} (unpublished)\nChecks: {' '.join(test_command)} (pass)\n{receipt}",
        ]
        subprocess.run(evidence_cmd, cwd=str(project_dir), env=run_env, check=True, capture_output=True, text=True)
        outcome.tracker_writes.append(evidence_cmd[1:])

    # Publication boundary: NEVER push unless explicitly authorized!
    if not authorize_publish:
        outcome.optional_successor = "/push"
        return outcome

    current_head = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
    if current_head != candidate_sha:
        raise DeliveryClientError("reviewed-head-moved-before-push")

    _git(project_dir, "push", "-q", "-u", remote_name, f"{candidate_sha}:refs/heads/{branch_name}", env=run_env)
    remote_ls = _git(project_dir, "ls-remote", "--exit-code", remote_name, f"refs/heads/{branch_name}", env=run_env).stdout
    outcome.remote_sha = remote_ls.split()[0]
    outcome.published = True

    # Build PR body from packaged references/pr-template.md when tracker_bin is provided.
    pr_tpl = _verify_packaged_markdown_ref(skill_dir, "references/pr-template.md")
    for section in ("## Summary", "## Evidence", "## Merge Danger"):
        if section not in pr_tpl:
            raise DeliveryClientError(f"packaged pr-template missing {section}")
    closes_line = f"Closes #{ticket_number}\n\n" if ticket_number is not None else ""
    pr_body = (
        f"## Summary\n\n{closes_line}`{impl_relpath}` implemented and verified.\n\n"
        f"## Evidence\n\n- **Before:** `{ ' '.join(test_command) }` failed (red)\n"
        f"  **After:** `{ ' '.join(test_command) }` passed on `{candidate_sha}`\n\n"
        f"## Merge Danger\n\n**Door:** two-way\n\n**Blast Radius:** module\n"
    )
    outcome.pr_body = pr_body
    if tracker_bin is not None:
        body_file = project_dir / ".git" / "implement-pr-body.md"
        body_file.write_text(pr_body, encoding="utf-8")
        pr_create = subprocess.run(
            [str(tracker_bin), "pr", "create", "--title", f"feat: {branch_name}", "--body-file", str(body_file)],
            cwd=str(project_dir),
            env=run_env,
            capture_output=True,
            text=True,
            check=True,
        )
        outcome.pr_url = pr_create.stdout.strip()
        outcome.tracker_writes.append(["pr", "create"])
    return outcome


# ---------------------------------------------------------------------------
# 3. /push and /pr
# ---------------------------------------------------------------------------


def render_pr_body_standalone(
    *,
    skill_dir: Path,
    summary_diagram: str,
    before_evidence: str,
    after_evidence: str,
    door: str = "two-way",
    blast_radius: str = "isolated",
    closing_issues: Sequence[int] = (),
) -> str:
    """Exercise standalone `/pr` body generation."""
    assert_strict_single_install(skill_dir, "pr")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    for required in ("## Summary", "## Evidence", "## Merge Danger", "**Door:**", "**Blast Radius:**"):
        if required not in prompt:
            raise DeliveryClientError(f"pr/SKILL.md missing {required!r}")
    closes = "".join(f"Closes #{num}\n" for num in closing_issues)
    closes_block = f"{closes}\n" if closes else ""
    return (
        f"## Summary\n\n{closes_block}```text\n{summary_diagram.strip()}\n```\n\n"
        f"## Evidence\n\n- **Before:** {before_evidence}\n  **After:** {after_evidence}\n\n"
        f"## Merge Danger\n\n**Door:** {door}\n\n**Blast Radius:** {blast_radius}\n"
    )


@dataclass
class PushOutcome:
    published_sha: str | None = None
    remote_sha: str | None = None
    pr_url: str | None = None
    pr_body_verified: bool = False
    merged: bool = False
    cleaned_worktrees: list[str] = field(default_factory=list)
    cleaned_branches: list[str] = field(default_factory=list)
    retained_worktrees: list[str] = field(default_factory=list)
    retained_branches: list[str] = field(default_factory=list)
    unrelated_preserved: list[str] = field(default_factory=list)
    stopped_reason: str | None = None
    tracker_writes: list[list[str]] = field(default_factory=list)


def _verify_push_cleanup_contract(prompt: str) -> None:
    if "### Cleanup" not in prompt:
        raise DeliveryClientError("push/SKILL.md missing ### Cleanup section")
    cleanup = " ".join(prompt.split("### Cleanup", 1)[1].split())
    if "merge any PR created from this skill run into the `main` branch" in cleanup:
        raise DeliveryClientError(
            "push/SKILL.md Cleanup contradicts step 8 by granting unconditional PR merge authority"
        )
    for required in (
        "Publication alone never grants implicit merge or deletion authority",
        "Merge only when separately authorized",
        "Session-owned cleanup only",
    ):
        if required not in cleanup:
            raise DeliveryClientError(f"push/SKILL.md Cleanup missing boundary rule: {required!r}")


def run_push_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    user_authorized: bool,
    intended_paths: Sequence[str],
    validation_cmd: Sequence[str],
    commit_message: str = "feat: publish scoped change",
    reviewed_sha: str | None = None,
    ticket_number: int | None = None,
    tracker_bin: Path | None = None,
    authorize_merge: bool = False,
    checks_green: bool = False,
    review_clean_verified: bool = False,
    session_owned_worktrees: Sequence[Path] = (),
    session_owned_branches: Sequence[str] = (),
    primary_checkout: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> PushOutcome:
    """Exercise standalone `/push` with packaged PR body template and strict publication/authority gates."""
    assert_strict_single_install(skill_dir, "push")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    if "references/pr-template.md" not in prompt:
        raise DeliveryClientError("push/SKILL.md must reference packaged references/pr-template.md")
    _verify_push_cleanup_contract(prompt)
    pr_template = _verify_packaged_markdown_ref(skill_dir, "references/pr-template.md")
    for section in ("## Summary", "## Evidence", "## Merge Danger"):
        if section not in pr_template:
            raise DeliveryClientError(f"push packaged pr-template missing {section}")

    outcome = PushOutcome()
    if not user_authorized:
        outcome.stopped_reason = "publication-not-authorized"
        return outcome

    run_env = dict(os.environ if env is None else env)
    branch = _git(project_dir, "symbolic-ref", "--quiet", "--short", "HEAD", env=run_env, check=False).stdout.strip()
    if not branch:
        outcome.stopped_reason = "detached-head-requires-branch"
        return outcome
    if _git(project_dir, "ls-files", "--unmerged", env=run_env).stdout.strip():
        outcome.stopped_reason = "active-conflict-recommend-implement"
        return outcome

    val_proc = subprocess.run(validation_cmd, cwd=str(project_dir), env=run_env, capture_output=True, text=True)
    if val_proc.returncode != 0:
        outcome.stopped_reason = "validation-failed"
        return outcome

    if reviewed_sha is not None:
        head_now = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
        if head_now != reviewed_sha:
            outcome.stopped_reason = "reviewed-sha-mismatch-needs-fresh-review"
            return outcome
    else:
        if intended_paths:
            _git(project_dir, "add", "--", *intended_paths, env=run_env)
        cached = _git(project_dir, "diff", "--cached", "--name-only", env=run_env).stdout.strip()
        if cached:
            _git(project_dir, "commit", "-q", "-m", commit_message, env=run_env)

    # Record unrelated dirty files left untouched in worktree.
    outcome.unrelated_preserved = [
        line[3:]
        for line in _git(project_dir, "status", "--porcelain=v1", env=run_env).stdout.splitlines()
        if line.strip()
    ]

    head_to_push = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
    if reviewed_sha is not None and head_to_push != reviewed_sha:
        outcome.stopped_reason = "reviewed-sha-moved-before-push"
        return outcome

    push_proc = _git(
        project_dir,
        "push",
        "origin",
        f"{head_to_push}:refs/heads/{branch}",
        env=run_env,
        check=False,
    )
    if push_proc.returncode != 0:
        stderr = push_proc.stderr + push_proc.stdout
        if "authority" in stderr.lower() or "denied" in stderr.lower() or "protected" in stderr.lower():
            outcome.stopped_reason = "authority-boundary"
            if ticket_number is not None and tracker_bin is not None:
                auth_cmd = [
                    str(tracker_bin),
                    "issue",
                    "comment",
                    str(ticket_number),
                    "--body",
                    f"Publication blocked by missing authority on branch `{branch}`: {stderr.strip()}",
                ]
                subprocess.run(auth_cmd, cwd=str(project_dir), env=run_env, check=False, capture_output=True, text=True)
                outcome.tracker_writes.append(auth_cmd[1:])
            return outcome
        _git(project_dir, "fetch", "origin", env=run_env, check=False)
        outcome.stopped_reason = "remote-rejected-recommend-implement"
        return outcome

    _git(project_dir, "branch", f"--set-upstream-to=origin/{branch}", branch, env=run_env, check=False)
    remote_ls = _git(project_dir, "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}", env=run_env).stdout
    outcome.published_sha = head_to_push
    outcome.remote_sha = remote_ls.split()[0]

    if branch != "main" and tracker_bin is not None:
        closes_part = f"Closes #{ticket_number}\n\n" if ticket_number is not None else ""
        review_note = "" if reviewed_sha else "Status: unreviewed standalone push.\n\n"
        body_text = (
            f"## Summary\n\n{closes_part}{review_note}Published `{head_to_push}` on `{branch}`.\n\n"
            f"## Evidence\n\n- **Before:** not captured prior to standalone push\n"
            f"  **After:** `{' '.join(validation_cmd)}` -> exit 0 on `{head_to_push}`\n\n"
            f"## Merge Danger\n\n**Door:** two-way\n\n**Blast Radius:** branch\n"
        )
        git_dir = Path(
            _git(project_dir, "rev-parse", "--git-dir", env=run_env).stdout.strip()
        )
        if not git_dir.is_absolute():
            git_dir = project_dir / git_dir
        body_file = git_dir / "push-pr-body.md"
        body_file.write_text(body_text, encoding="utf-8")
        pr_create = subprocess.run(
            [str(tracker_bin), "pr", "create", "--title", commit_message, "--body-file", str(body_file)],
            cwd=str(project_dir),
            env=run_env,
            capture_output=True,
            text=True,
            check=True,
        )
        outcome.pr_url = pr_create.stdout.strip()
        outcome.tracker_writes.append(["pr", "create"])

        view_back = json.loads(
            subprocess.run(
                [str(tracker_bin), "pr", "view", "--json", "body,headRefOid"],
                cwd=str(project_dir),
                env=run_env,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        )
        outcome.pr_body_verified = (
            view_back["headRefOid"] == head_to_push
            and "## Summary" in view_back["body"]
            and "## Evidence" in view_back["body"]
            and "## Merge Danger" in view_back["body"]
        )
        if ticket_number is not None:
            rec_cmd = [
                str(tracker_bin),
                "issue",
                "comment",
                str(ticket_number),
                "--body",
                f"Published PR {outcome.pr_url} at head {head_to_push}; ready for a human to review and merge into main.",
            ]
            subprocess.run(rec_cmd, cwd=str(project_dir), env=run_env, check=True, capture_output=True, text=True)
            outcome.tracker_writes.append(rec_cmd[1:])

        # Cleanup boundary: publication alone NEVER merges or deletes branches/worktrees.
        if authorize_merge:
            if not (
                reviewed_sha is not None
                and reviewed_sha == head_to_push
                and checks_green
                and review_clean_verified
                and view_back["headRefOid"] == head_to_push
            ):
                outcome.stopped_reason = "merge-evidence-incomplete"
                return outcome
            pr_number = str(view_back["number"])
            subprocess.run(
                [str(tracker_bin), "pr", "merge", pr_number, "--merge"],
                cwd=str(project_dir),
                env=run_env,
                check=True,
                capture_output=True,
                text=True,
            )
            outcome.tracker_writes.append(["pr", "merge", pr_number, "--merge"])
            outcome.merged = True

            admin_dir = (primary_checkout or project_dir).resolve()
            _git(admin_dir, "fetch", "-q", "origin", "main", env=run_env, check=False)
            active_cwd = project_dir.resolve()

            for wt in session_owned_worktrees:
                wt_resolved = wt.resolve()
                if wt_resolved == active_cwd or wt_resolved == admin_dir:
                    outcome.retained_worktrees.append(str(wt))
                    continue
                wt_dirty = _git(wt_resolved, "status", "--porcelain=v1", env=run_env, check=False).stdout.strip()
                wt_head = _git(wt_resolved, "rev-parse", "HEAD", env=run_env, check=False).stdout.strip()
                is_merged = (
                    _git(admin_dir, "merge-base", "--is-ancestor", wt_head, "origin/main", env=run_env, check=False).returncode
                    == 0
                )
                if wt_dirty or not is_merged:
                    outcome.retained_worktrees.append(str(wt))
                    continue
                rm_wt = _git(admin_dir, "worktree", "remove", str(wt_resolved), env=run_env, check=False)
                if rm_wt.returncode == 0:
                    outcome.cleaned_worktrees.append(str(wt))
                else:
                    outcome.retained_worktrees.append(str(wt))

            main_tip = _git(admin_dir, "rev-parse", "origin/main", env=run_env, check=False).stdout.strip()
            for br in session_owned_branches:
                if br == "main":
                    outcome.retained_branches.append(br)
                    continue
                br_tip = _git(admin_dir, "rev-parse", "--verify", f"refs/heads/{br}", env=run_env, check=False).stdout.strip()
                if not br_tip or _git(admin_dir, "merge-base", "--is-ancestor", br_tip, main_tip, env=run_env, check=False).returncode != 0:
                    outcome.retained_branches.append(br)
                    continue
                # Non-forced deletion only (`git branch -d` semantics against `origin/main`).
                current_admin_branch = _git(admin_dir, "symbolic-ref", "--quiet", "--short", "HEAD", env=run_env, check=False).stdout.strip()
                if br == current_admin_branch:
                    outcome.retained_branches.append(br)
                    continue
                del_br = _git(admin_dir, "update-ref", "-d", f"refs/heads/{br}", br_tip, env=run_env, check=False)
                if del_br.returncode == 0:
                    outcome.cleaned_branches.append(br)
                else:
                    outcome.retained_branches.append(br)

    return outcome


# ---------------------------------------------------------------------------
# 4. /sync-branch
# ---------------------------------------------------------------------------


@dataclass
class SyncBranchOutcome:
    status: str  # "complete" | "declined" | "checkpoint-blocked"
    classification: str | None = None
    recovery_branch: str | None = None
    recovery_point: str | None = None
    stash_oid: str | None = None
    stash_restored: bool = False
    head_sha: str | None = None
    remote_sha: str | None = None
    checkpoint_reason: str | None = None


def run_sync_branch_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    approve_stash: bool | None = None,
    authorize_push: bool = False,
    confirm_protected_push: bool = False,
    protected_upstream: bool = False,
    env: Mapping[str, str] | None = None,
) -> SyncBranchOutcome:
    """Exercise standalone `/sync-branch` preserving recovery refs, stashes and user checkpoints."""
    assert_strict_single_install(skill_dir, "sync-branch")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    for marker in ("disable-model-invocation: true", "git stash apply --index", "--no-follow-tags"):
        if marker not in prompt:
            raise DeliveryClientError(f"sync-branch/SKILL.md missing {marker!r}")

    run_env = dict(os.environ if env is None else env)
    branch = _git(project_dir, "symbolic-ref", "--quiet", "--short", "HEAD", env=run_env, check=False).stdout.strip()
    if not branch:
        return SyncBranchOutcome(status="checkpoint-blocked", checkpoint_reason="detached-head")

    upstream_proc = _git(project_dir, "rev-parse", "--abbrev-ref", "@{u}", env=run_env, check=False)
    if upstream_proc.returncode != 0:
        return SyncBranchOutcome(status="checkpoint-blocked", checkpoint_reason="missing-upstream")
    upstream_abbrev = upstream_proc.stdout.strip()
    remote_name, _, remote_branch = upstream_abbrev.partition("/")
    upstream_ref = f"refs/heads/{remote_branch}"

    recovery_point = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
    dirty = _git(project_dir, "status", "--porcelain=v1", "--untracked-files=all", env=run_env).stdout.strip()
    stash_oid: str | None = None
    if dirty:
        if approve_stash is not True:
            return SyncBranchOutcome(
                status="checkpoint-blocked",
                recovery_point=recovery_point,
                checkpoint_reason="uncommitted-changes-awaiting-stash-approval",
            )
        _git(project_dir, "stash", "push", "--include-untracked", "-m", "sync-branch-run", env=run_env)
        stash_oid = _git(project_dir, "rev-parse", "stash@{0}", env=run_env).stdout.strip()

    recovery_branch = "sync-recovery-point"
    _git(project_dir, "branch", recovery_branch, recovery_point, env=run_env)

    fetch_proc = _git(project_dir, "fetch", remote_name, env=run_env, check=False)
    if fetch_proc.returncode != 0:
        return SyncBranchOutcome(
            status="checkpoint-blocked",
            recovery_branch=recovery_branch,
            recovery_point=recovery_point,
            stash_oid=stash_oid,
            checkpoint_reason="fetch-authority-boundary",
        )

    counts = _git(project_dir, "rev-list", "--left-right", "--count", "HEAD...@{u}", env=run_env).stdout.split()
    ahead_n, behind_n = int(counts[0]), int(counts[1])
    if ahead_n == 0 and behind_n == 0:
        classification = "in-sync"
    elif ahead_n == 0 and behind_n > 0:
        classification = "behind"
        _git(project_dir, "merge", "--ff-only", "@{u}", env=run_env)
    elif ahead_n > 0 and behind_n == 0:
        classification = "ahead"
    else:
        classification = "diverged"
        reconcile = _git(
            project_dir,
            "rebase",
            "--no-update-refs",
            "--reapply-cherry-picks",
            "--empty=keep",
            "@{u}",
            env=run_env,
            check=False,
        )
        if reconcile.returncode != 0:
            return SyncBranchOutcome(
                status="checkpoint-blocked",
                classification=classification,
                recovery_branch=recovery_branch,
                recovery_point=recovery_point,
                stash_oid=stash_oid,
                checkpoint_reason="reconcile-conflict-awaiting-user-choice",
            )

    candidate_sha = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
    upstream_sha = _git(project_dir, "rev-parse", "@{u}", env=run_env).stdout.strip()
    needs_push = candidate_sha != upstream_sha

    if needs_push:
        if not authorize_push:
            if stash_oid:
                _git(project_dir, "stash", "apply", "--index", stash_oid, env=run_env)
            return SyncBranchOutcome(
                status="declined",
                classification=classification,
                recovery_branch=recovery_branch,
                recovery_point=recovery_point,
                stash_oid=stash_oid,
                stash_restored=bool(stash_oid),
                head_sha=candidate_sha,
                remote_sha=upstream_sha,
                checkpoint_reason="push-not-authorized",
            )
        if (protected_upstream or remote_branch == "main") and not confirm_protected_push:
            if stash_oid:
                _git(project_dir, "stash", "apply", "--index", stash_oid, env=run_env)
            return SyncBranchOutcome(
                status="checkpoint-blocked",
                classification=classification,
                recovery_branch=recovery_branch,
                recovery_point=recovery_point,
                stash_oid=stash_oid,
                stash_restored=bool(stash_oid),
                head_sha=candidate_sha,
                remote_sha=upstream_sha,
                checkpoint_reason="protected-branch-confirmation-required",
            )
        _git(
            project_dir,
            "push",
            "--no-follow-tags",
            "--recurse-submodules=no",
            remote_name,
            f"{candidate_sha}:{upstream_ref}",
            env=run_env,
        )

    stash_restored = False
    if stash_oid:
        _git(project_dir, "stash", "apply", "--index", stash_oid, env=run_env)
        stash_restored = True

    _git(project_dir, "fetch", remote_name, env=run_env)
    final_head = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
    final_remote = _git(project_dir, "ls-remote", "--exit-code", remote_name, upstream_ref, env=run_env).stdout.split()[0]
    return SyncBranchOutcome(
        status="complete" if final_head == final_remote else "checkpoint-blocked",
        classification=classification,
        recovery_branch=recovery_branch,
        recovery_point=recovery_point,
        stash_oid=stash_oid,
        stash_restored=stash_restored,
        head_sha=final_head,
        remote_sha=final_remote,
    )


# ---------------------------------------------------------------------------
# 5. /implement-spec
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SpecTicketBrief:
    ticket_id: str
    title: str
    blocked_by: tuple[str, ...]
    test_relpath: str
    test_source: str
    impl_relpath: str
    impl_source: str


@dataclass
class ImplementSpecOutcome:
    starting_base: str
    integration_branch: str
    integration_order: list[str]
    merge_commits: dict[str, str]
    reviewed_head: str
    final_head: str
    retained_dirty_worktrees: list[str]
    cleaned_worktrees: list[str]
    spec_evidence_path: str


def run_implement_spec_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    tickets: Sequence[SpecTicketBrief],
    check_command: Sequence[str],
    leave_dirty_worktree_for: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ImplementSpecOutcome:
    """Exercise standalone `/implement-spec` on a local-markdown tracker with worktree isolation, `--no-ff` merges, read-only review and safe cleanup."""
    assert_strict_single_install(skill_dir, "implement-spec")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    for ref in (
        "references/tdd/procedure.md",
        "references/tdd/tests.md",
        "references/tdd/mocking.md",
        "references/code-review.md",
    ):
        _verify_packaged_markdown_ref(skill_dir, ref)
    if "--no-ff" not in prompt or "Never force-remove dirty worktrees" not in prompt:
        raise DeliveryClientError("implement-spec/SKILL.md missing required merge/cleanup rules")

    if not (project_dir / "docs/agents/issue-tracker.md").is_file():
        raise DeliveryClientError("missing-prerequisite:project-issue-tracker-config")

    run_env = {
        **(os.environ if env is None else env),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    starting_branch = _git(project_dir, "symbolic-ref", "--short", "HEAD", env=run_env).stdout.strip()
    starting_base = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
    integration_branch = "integration/spec-run"
    _git(project_dir, "branch", integration_branch, starting_base, env=run_env)

    worktrees_root = project_dir.parent / f"{project_dir.name}-worktrees"
    worktrees_root.mkdir(parents=True, exist_ok=True)
    merger_wt = worktrees_root / "merger"
    _git(project_dir, "worktree", "add", "-q", str(merger_wt), integration_branch, env=run_env)

    pending = {t.ticket_id: t for t in tickets}
    integrated: set[str] = set()
    integration_order: list[str] = []
    merge_commits: dict[str, str] = {}
    created_impl_worktrees: list[tuple[Path, str]] = []

    while pending:
        frontier = [t for t in pending.values() if all(dep in integrated for dep in t.blocked_by)]
        if not frontier:
            raise DeliveryClientError("spec-graph-deadlock:unresolved blockers")

        for t in frontier:
            integration_tip = _git(merger_wt, "rev-parse", "HEAD", env=run_env).stdout.strip()
            wt_branch = f"impl/{t.ticket_id}"
            wt_path = worktrees_root / f"wt-{t.ticket_id}"
            _git(project_dir, "worktree", "add", "-q", "-b", wt_branch, str(wt_path), integration_tip, env=run_env)
            created_impl_worktrees.append((wt_path, wt_branch))

            # Implementer builds ticket with TDD (red -> green).
            (wt_path / t.test_relpath).parent.mkdir(parents=True, exist_ok=True)
            (wt_path / t.test_relpath).write_text(t.test_source, encoding="utf-8")
            red = subprocess.run(check_command, cwd=str(wt_path), env=run_env, capture_output=True, text=True)
            if red.returncode == 0:
                raise DeliveryClientError(f"implementer {t.ticket_id} test passed before implementation")

            (wt_path / t.impl_relpath).parent.mkdir(parents=True, exist_ok=True)
            (wt_path / t.impl_relpath).write_text(t.impl_source, encoding="utf-8")
            green = subprocess.run(check_command, cwd=str(wt_path), env=run_env, capture_output=True, text=True)
            if green.returncode != 0:
                raise DeliveryClientError(f"implementer {t.ticket_id} check failed: {green.stderr or green.stdout}")

            _git(wt_path, "add", "--", t.test_relpath, t.impl_relpath, env=run_env)
            _git(wt_path, "commit", "-q", "-m", f"feat({t.ticket_id}): {t.title}", env=run_env)
            impl_sha = _git(wt_path, "rev-parse", "HEAD", env=run_env).stdout.strip()

            if leave_dirty_worktree_for == t.ticket_id:
                (wt_path / "uncommitted-scratch.txt").write_text("do not force-delete\n", encoding="utf-8")

            # Serialized merger integrates with --no-ff and runs declared checks.
            _git(merger_wt, "merge", "--no-ff", "--no-edit", impl_sha, env=run_env)
            merged_check = subprocess.run(check_command, cwd=str(merger_wt), env=run_env, capture_output=True, text=True)
            if merged_check.returncode != 0:
                raise DeliveryClientError(f"integration gate failed on {t.ticket_id}: {merged_check.stderr}")

            merge_sha = _git(merger_wt, "rev-parse", "HEAD", env=run_env).stdout.strip()
            merge_commits[t.ticket_id] = merge_sha
            integrated.add(t.ticket_id)
            integration_order.append(t.ticket_id)
            del pending[t.ticket_id]

            ticket_doc = project_dir / ".scratch" / "spec" / "issues" / f"{t.ticket_id}.md"
            ticket_doc.parent.mkdir(parents=True, exist_ok=True)
            with ticket_doc.open("a", encoding="utf-8") as fh:
                fh.write(f"\n## Comments\n\nIntegrated in `{merge_sha}`; checks `{ ' '.join(check_command) }` passed.\n")

    # Read-only review of integration head against starting base via packaged references/code-review.md.
    reviewed_head = _git(merger_wt, "rev-parse", "HEAD", env=run_env).stdout.strip()
    snapshot_before_review = _snapshot_repo_state(merger_wt, env=run_env)
    _ = _git(merger_wt, "diff", "--merge-base", starting_base, reviewed_head, env=run_env).stdout
    if _snapshot_repo_state(merger_wt, env=run_env) != snapshot_before_review:
        raise DeliveryClientError("read-only integration review mutated merger worktree")

    # Safe cleanup: remove clean worktrees, NEVER force-remove dirty worktrees!
    retained_dirty: list[str] = []
    cleaned: list[str] = []
    _git(project_dir, "worktree", "remove", str(merger_wt), env=run_env)
    cleaned.append(str(merger_wt))
    for wt_path, wt_branch in created_impl_worktrees:
        dirty_status = _git(wt_path, "status", "--porcelain=v1", "--untracked-files=all", env=run_env).stdout.strip()
        if dirty_status:
            retained_dirty.append(str(wt_path))
        else:
            _git(project_dir, "worktree", "remove", str(wt_path), env=run_env)
            # Only delete impl branch once verified reachable from the deliverable integration_branch!
            _git(project_dir, "merge-base", "--is-ancestor", wt_branch, integration_branch, env=run_env)
            _git(project_dir, "branch", "-D", wt_branch, env=run_env)
            cleaned.append(str(wt_path))

    # Starting checkout remained on starting_branch.
    assert _git(project_dir, "symbolic-ref", "--short", "HEAD", env=run_env).stdout.strip() == starting_branch

    spec_doc = project_dir / ".scratch" / "spec" / "spec.md"
    spec_doc.parent.mkdir(parents=True, exist_ok=True)
    spec_doc.write_text(
        f"# Spec Evidence\n\n"
        f"- Deliverable branch: `{integration_branch}` (`{reviewed_head}`)\n"
        f"- Reviewed head: `{reviewed_head}`\n"
        f"- Current head: `{reviewed_head}`\n"
        f"- Retained worktrees: {retained_dirty}\n"
        f"- First remaining gate: human merge approval into `{starting_branch}`.\n",
        encoding="utf-8",
    )
    return ImplementSpecOutcome(
        starting_base=starting_base,
        integration_branch=integration_branch,
        integration_order=integration_order,
        merge_commits=merge_commits,
        reviewed_head=reviewed_head,
        final_head=reviewed_head,
        retained_dirty_worktrees=retained_dirty,
        cleaned_worktrees=cleaned,
        spec_evidence_path=spec_doc.relative_to(project_dir).as_posix(),
    )


# ---------------------------------------------------------------------------
# 6. /handoff, /ghcp-handoff, /diagnosing-bugs, /git-workflow-and-versioning
# ---------------------------------------------------------------------------


def run_portable_handoff_workflow(
    *,
    skill_dir: Path,
    output_dir: Path,
    raw_notes: str,
    focus_arg: str,
    suggested_skills: Sequence[str],
) -> Path:
    """Exercise standalone `/handoff`: writes redacted portable summary to approved output_dir without launching work."""
    assert_strict_single_install(skill_dir, "handoff")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    for marker in ("disable-model-invocation: true", "suggested skills", "Redact", "human takes it"):
        if marker not in prompt:
            raise DeliveryClientError(f"handoff/SKILL.md missing {marker!r}")

    redacted = re.sub(r"(ghp_[A-Za-z0-9_]+|sk-[A-Za-z0-9_-]+|Bearer\s+\S+)", "<REDACTED>", raw_notes)
    summary_path = output_dir / "handoff-summary.md"
    summary_path.write_text(
        f"Timestamp: 2026-12-19T23:00:00Z\n"
        f"Notice: Every claim was true at write time; refresh branches, PRs and issues before acting.\n\n"
        f"## Next Focus\n{focus_arg}\n\n"
        f"## Context\n{redacted}\n\n"
        f"## Suggested skills\n" + "\n".join(f"- `/{s}`" for s in suggested_skills) + "\n",
        encoding="utf-8",
    )
    return summary_path.resolve()


@dataclass
class GhcpHandoffOutcome:
    session_name: str
    summary_path: Path
    launched_args: list[str]
    observed_status: str  # "started" | "failed"


def run_ghcp_handoff_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    output_dir: Path,
    copilot_bin: Path,
    session_name: str,
    raw_summary: str,
    runtime: tuple[str, str, str] | None = None,  # (model, reasoning_effort, context)
    approved_allow_tools: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
) -> GhcpHandoffOutcome:
    """Exercise standalone `/ghcp-handoff` against a substitute `copilot` binary."""
    assert_strict_single_install(skill_dir, "ghcp-handoff")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    cmd_match = re.search(r"```bash\n(.*?)\n```", prompt, re.S)
    if cmd_match is None or "--no-ask-user" not in cmd_match.group(1):
        raise DeliveryClientError("ghcp-handoff/SKILL.md missing documented launch command")

    redacted = re.sub(r"(ghp_[A-Za-z0-9_]+|sk-[A-Za-z0-9_-]+)", "<REDACTED>", raw_summary)
    summary_path = output_dir / "ghcp-handoff-summary.md"
    summary_path.write_text(
        "Timestamp: 2026-12-19T23:00:00Z\nRefresh branches, issues and PRs before acting.\n\n"
        + redacted
        + "\n\n## Suggested skills\n- `/implement`\n",
        encoding="utf-8",
    )

    # Execute the exact documented shell transport (`--prompt="$(cat "<summary file>")"`) with substitute `copilot`.
    extra_flags: list[str] = []
    if runtime is not None:
        model, effort, ctx = runtime
        extra_flags.extend(["--model", model, "--reasoning-effort", effort, "--context", ctx])
    for tool_rule in approved_allow_tools:
        extra_flags.extend(["--allow-tool", tool_rule])

    raw_cmd = cmd_match.group(1).strip()
    raw_cmd = raw_cmd.replace("<descriptive name>", session_name)
    raw_cmd = raw_cmd.replace("<summary file>", str(summary_path))
    if extra_flags:
        raw_cmd = raw_cmd + " " + " ".join(shlex.quote(f) for f in extra_flags)

    run_env = dict(os.environ if env is None else env)
    run_env["PATH"] = f"{copilot_bin.parent}{os.pathsep}{run_env.get('PATH', '')}"
    proc = subprocess.run(
        ["bash", "-c", raw_cmd],
        cwd=str(project_dir),
        env=run_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return GhcpHandoffOutcome(
            session_name=session_name,
            summary_path=summary_path,
            launched_args=[],
            observed_status=f"failed:{(proc.stderr or proc.stdout).strip()}",
        )
    payload = json.loads(proc.stdout)
    return GhcpHandoffOutcome(
        session_name=session_name,
        summary_path=summary_path,
        launched_args=payload["argv"],
        observed_status="started",
    )


@dataclass
class DiagnosingBugsOutcome:
    redacted_artifact: str
    hitl_captured: dict[str, str]
    reproduced_red: bool
    hypotheses: list[str]
    fixed_green: bool
    debug_tags_remaining: int


def run_diagnosing_bugs_workflow(
    *,
    skill_dir: Path,
    project_dir: Path,
    raw_artifact_with_secret: str,
    hitl_inputs: Sequence[str],
    buggy_relpath: str,
    fixed_source: str,
    repro_command: Sequence[str],
    env: Mapping[str, str] | None = None,
) -> DiagnosingBugsOutcome:
    """Exercise standalone `/diagnosing-bugs` including its packaged `scripts/hitl-loop.template.sh` helper."""
    assert_strict_single_install(skill_dir, "diagnosing-bugs")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    hitl_template = skill_dir / "scripts" / "hitl-loop.template.sh"
    if hitl_template.is_symlink() or not hitl_template.is_file():
        raise DeliveryClientError("diagnosing-bugs missing packaged scripts/hitl-loop.template.sh")
    for marker in ("<REDACTED>", "Phase 1: Build a feedback loop", "taskpolicy -c utility", "[DEBUG-"):
        if marker not in prompt:
            raise DeliveryClientError(f"diagnosing-bugs/SKILL.md missing {marker!r}")

    run_env = dict(os.environ if env is None else env)
    redacted = re.sub(r"(Authorization:\s*Bearer\s+\S+|sk-[A-Za-z0-9_-]+)", "<REDACTED>", raw_artifact_with_secret)

    # Execute packaged `scripts/hitl-loop.template.sh` in a disposable copy fed via stdin.
    hitl_run = subprocess.run(
        ["bash", str(hitl_template)],
        cwd=str(project_dir),
        env=run_env,
        input="\n".join(hitl_inputs) + "\n",
        capture_output=True,
        text=True,
        check=True,
    )
    captured: dict[str, str] = {}
    in_captured = False
    for line in hitl_run.stdout.splitlines():
        if line.strip() == "--- Captured ---":
            in_captured = True
            continue
        if in_captured and "=" in line:
            k, v = line.split("=", 1)
            captured[k] = v

    # Phase 1 & 2: run tight repro command and confirm it goes red before touching code.
    red_proc = subprocess.run(repro_command, cwd=str(project_dir), env=run_env, capture_output=True, text=True)
    if red_proc.returncode == 0:
        raise DeliveryClientError("diagnosing-bugs Phase 1 loop did not reproduce red failure")

    # Phase 3: generate >=3 falsifiable hypotheses before probing.
    hypotheses = [
        "If off-by-one boundary in discount tier is the cause, then boundary=100 input will fail while 101 passes.",
        "If integer truncation is the cause, then fractional cents input will diverge.",
        "If stale module cache is the cause, then fresh process invocation will differ from repeated calls.",
    ]

    # Phase 4: targeted tagged instrumentation, then Phase 5 fix + Phase 6 cleanup.
    target_file = project_dir / buggy_relpath
    instrumented = target_file.read_text(encoding="utf-8") + "\n# [DEBUG-7f3a] probe boundary\n"
    target_file.write_text(instrumented, encoding="utf-8")

    # Apply fix and strip [DEBUG-...] instrumentation.
    target_file.write_text(fixed_source, encoding="utf-8")
    green_proc = subprocess.run(repro_command, cwd=str(project_dir), env=run_env, capture_output=True, text=True)
    if green_proc.returncode != 0:
        raise DeliveryClientError(f"diagnosing-bugs fix did not turn Phase 1 loop green: {green_proc.stderr}")

    remaining_debug = sum(
        1
        for p in project_dir.rglob("*.py")
        if "[DEBUG-" in p.read_text(encoding="utf-8")
    )
    return DiagnosingBugsOutcome(
        redacted_artifact=redacted,
        hitl_captured=captured,
        reproduced_red=True,
        hypotheses=hypotheses,
        fixed_green=True,
        debug_tags_remaining=remaining_debug,
    )


def run_git_workflow_guidance(
    *,
    skill_dir: Path,
    project_dir: Path,
    intended_file: str,
    intended_content: str,
    commit_message: str,
    env: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Exercise standalone `/git-workflow-and-versioning` and its packaged `references/shared/agent-first-clis.md`."""
    assert_strict_single_install(skill_dir, "git-workflow-and-versioning")
    prompt = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    cli_ref = skill_dir / "references" / "shared" / "agent-first-clis.md"
    if cli_ref.is_symlink() or not cli_ref.is_file():
        raise DeliveryClientError("git-workflow-and-versioning missing packaged references/shared/agent-first-clis.md")
    cli_text = cli_ref.read_text(encoding="utf-8")
    for marker in ("git status --porcelain=v1", "git diff --numstat", "gh auth status"):
        if marker not in cli_text:
            raise DeliveryClientError(f"agent-first-clis.md missing {marker!r}")
    for marker in ("Trunk-Based Development", "CHANGES MADE:", "THINGS I DIDN'T TOUCH", "Semantic Versioning"):
        if marker not in prompt:
            raise DeliveryClientError(f"git-workflow-and-versioning/SKILL.md missing {marker!r}")

    run_env = dict(os.environ if env is None else env)
    (project_dir / intended_file).parent.mkdir(parents=True, exist_ok=True)
    (project_dir / intended_file).write_text(intended_content, encoding="utf-8")
    porcelain = _git(project_dir, "status", "--porcelain=v1", env=run_env).stdout.strip()
    _git(project_dir, "add", "--", intended_file, env=run_env)
    secret_scan = _git(
        project_dir,
        "diff",
        "--staged",
        "-i",
        "-Gpassword|secret|api_key|token",
        "--name-only",
        env=run_env,
    ).stdout.strip()
    if secret_scan:
        raise DeliveryClientError(f"secret-detected-in-staged-diff:{secret_scan}")
    _git(project_dir, "commit", "-q", "-m", commit_message, env=run_env)
    commit_sha = _git(project_dir, "rev-parse", "HEAD", env=run_env).stdout.strip()
    return {
        "porcelain_before_commit": porcelain,
        "secret_scan_matches": secret_scan,
        "commit_sha": commit_sha,
        "summary_sections": ("CHANGES MADE", "THINGS I DIDN'T TOUCH", "POTENTIAL CONCERNS"),
    }
