#!/usr/bin/env python3
"""Scripted client runner exercising isolated interview and domain-modeling Skills (#1071).

Executes entirely from an already-installed standalone Skill directory in a
disposable consumer project with no Runner, sibling Skills, source checkout or
live model calls. Enforces the human decision boundary (never answering its own
frontier questions, refusing unconfirmed answers, keeping spec/build parents
open, and stopping at nested handoffs).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Callable, Mapping, Sequence


class InterviewClientError(RuntimeError):
    """Raised when an installed Skill package is incomplete or a human boundary is breached."""


@dataclass(frozen=True)
class FrontierQuestion:
    qid: str
    title: str
    body: str
    recommendation: str
    depends_on: tuple[str, ...] = ()
    fact_lookup: Callable[[Path], str] | None = None


@dataclass(frozen=True)
class TermCandidate:
    context: str | None  # None for single-context
    term: str
    definition: str
    avoid: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdrProposal:
    context: str | None  # None for root docs/adr/
    slug: str
    title: str
    summary: str
    hard_to_reverse: bool
    surprising_without_context: bool
    real_tradeoff: bool


@dataclass
class InterviewOutcome:
    skill_name: str
    mode: str
    rounds_rendered: list[str] = field(default_factory=list)
    facts_looked_up: dict[str, str] = field(default_factory=dict)
    settled_answers: dict[str, str] = field(default_factory=dict)
    confirmed: bool = False
    acted: bool = False
    refusal_reason: str | None = None
    glossary_paths: list[str] = field(default_factory=list)
    adr_paths: list[str] = field(default_factory=list)
    skipped_adrs: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    nested_handoff_payload: dict | None = None
    tracker_writes: list[list[str]] = field(default_factory=list)


def _assert_strict_single_install(skill_dir: Path, expected_name: str) -> None:
    if not skill_dir.is_dir():
        raise InterviewClientError(f"installed Skill directory missing: {skill_dir}")
    if shutil.which("git-loopy") is not None:
        raise InterviewClientError("Runner executable `git-loopy` must not be available in standalone proof")
    siblings = sorted(
        child.name
        for child in skill_dir.parent.iterdir()
        if (child.is_dir() or child.is_symlink()) and not child.name.startswith(".")
    )
    if siblings != [expected_name]:
        raise InterviewClientError(
            f"expected only {expected_name!r} installed under {skill_dir.parent}, found {siblings!r}"
        )


def _load_grilling_contract(skill_dir: Path, skill_name: str) -> str:
    skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    if 'Call the Skill tool' in skill_md:
        raise InterviewClientError(
            f"{skill_name}/SKILL.md still delegates via Skill tool instead of packaged resources"
        )
    if skill_name == "grilling":
        grilling_text = skill_md
    else:
        ref = skill_dir / "references" / "grilling.md"
        if not ref.is_file() or ref.is_symlink():
            raise InterviewClientError(
                f"{skill_name} is missing packaged interview procedure {ref}"
            )
        grilling_text = ref.read_text(encoding="utf-8")
        if grilling_text.lstrip().startswith("---"):
            raise InterviewClientError(
                f"{ref} leaked YAML frontmatter and could register an extra Skill"
            )

    for marker in (
        "design tree",
        "rounds",
        "frontier",
        "❓ **Q1**",
        "➡️",
        "Finding _facts_ is your job, never the user's.",
        "Do not act on it until the user confirms you have reached a shared understanding.",
    ):
        if marker not in grilling_text:
            raise InterviewClientError(
                f"{skill_name} interview procedure is missing required contract marker {marker!r}"
            )
    return grilling_text


def _load_domain_contracts(skill_dir: Path, skill_name: str) -> tuple[str, str, str]:
    skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    if 'Call the Skill tool' in skill_md:
        raise InterviewClientError(
            f"{skill_name}/SKILL.md still delegates via Skill tool instead of packaged resources"
        )
    if skill_name == "domain-modeling":
        proc = skill_md
        glossary_fmt_path = skill_dir / "GLOSSARY-FORMAT.md"
        adr_fmt_path = skill_dir / "ADR-FORMAT.md"
    elif skill_name == "grill-with-docs":
        base = skill_dir / "references" / "domain-modeling"
        proc_path = base / "procedure.md"
        glossary_fmt_path = base / "GLOSSARY-FORMAT.md"
        adr_fmt_path = base / "ADR-FORMAT.md"
        for p in (proc_path, glossary_fmt_path, adr_fmt_path):
            if not p.is_file() or p.is_symlink():
                raise InterviewClientError(
                    f"{skill_name} is missing packaged domain resource {p}"
                )
            if p.read_text(encoding="utf-8").lstrip().startswith("---"):
                raise InterviewClientError(
                    f"{p} leaked YAML frontmatter and could register an extra Skill"
                )
        proc = proc_path.read_text(encoding="utf-8")
    else:
        raise InterviewClientError(f"unsupported domain Skill {skill_name!r}")

    if not glossary_fmt_path.is_file() or not adr_fmt_path.is_file():
        raise InterviewClientError(f"{skill_name} is missing GLOSSARY-FORMAT.md or ADR-FORMAT.md")
    glossary_fmt = glossary_fmt_path.read_text(encoding="utf-8")
    adr_fmt = adr_fmt_path.read_text(encoding="utf-8")

    for required, text, label in (
        ("docs/agents/domain.md", proc, "procedure"),
        ("GLOSSARY-MAP.md", proc, "procedure"),
        ("_Avoid_:", glossary_fmt, "GLOSSARY-FORMAT.md"),
        ("Hard to reverse", adr_fmt, "ADR-FORMAT.md"),
        ("Surprising without context", adr_fmt, "ADR-FORMAT.md"),
        ("The result of a real trade-off", adr_fmt, "ADR-FORMAT.md"),
    ):
        if required not in text:
            raise InterviewClientError(f"{skill_name} {label} missing {required!r}")
    return proc, glossary_fmt, adr_fmt


def _format_round(questions: Sequence[FrontierQuestion], facts: Mapping[str, str]) -> str:
    blocks: list[str] = []
    for index, q in enumerate(questions, start=1):
        fact_note = f" (Observed fact: {facts[q.qid]})" if q.qid in facts else ""
        blocks.append(
            f"❓ **Q{index}** - **{q.title}**: {q.body}{fact_note}\n\n"
            f"➡️ {q.recommendation}"
        )
    return "\n\n---\n\n".join(blocks)


def _resolve_domain_layout(project_dir: Path) -> tuple[dict[str | None, Path], dict[str | None, Path]]:
    """Resolve configured or default glossary and ADR paths from docs/agents/domain.md and GLOSSARY-MAP.md."""
    domain_cfg = project_dir / "docs" / "agents" / "domain.md"
    configured_glossary = "GLOSSARY.md"
    configured_adr_dir = "docs/adr"
    if domain_cfg.is_file():
        cfg_text = domain_cfg.read_text(encoding="utf-8")
        custom_glossary = re.search(r"Glossary path:\s*`([^`]+)`", cfg_text)
        if custom_glossary:
            configured_glossary = custom_glossary.group(1).strip()
        custom_adr = re.search(r"ADR directory:\s*`([^`]+)`", cfg_text)
        if custom_adr:
            configured_adr_dir = custom_adr.group(1).strip()

    map_file = project_dir / "GLOSSARY-MAP.md"
    if map_file.is_file():
        glossaries: dict[str | None, Path] = {}
        adr_dirs: dict[str | None, Path] = {None: project_dir / configured_adr_dir}
        for match in re.finditer(r"^-\s+\[([^\]]+)\]\(\./([^)]+)\)", map_file.read_text(encoding="utf-8"), re.M):
            ctx_name = match.group(1).strip().lower()
            rel_glossary = Path(match.group(2).strip())
            glossaries[ctx_name] = project_dir / rel_glossary
            adr_dirs[ctx_name] = (project_dir / rel_glossary).parent / "docs" / "adr"
        return glossaries, adr_dirs

    return {None: project_dir / configured_glossary}, {None: project_dir / configured_adr_dir}


def _write_glossary_term(
    glossary_path: Path,
    *,
    context_title: str,
    context_summary: str,
    term: TermCandidate,
) -> None:
    glossary_path.parent.mkdir(parents=True, exist_ok=True)
    entry_lines = [f"**{term.term}**:", term.definition]
    if term.avoid:
        entry_lines.append(f"_Avoid_: {', '.join(term.avoid)}")
    entry_block = "\n".join(entry_lines)

    if not glossary_path.exists():
        content = (
            f"# {context_title}\n\n"
            f"{context_summary}\n\n"
            f"## Language\n\n"
            f"{entry_block}\n"
        )
        glossary_path.write_text(content, encoding="utf-8")
        return

    existing = glossary_path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"^\*\*{re.escape(term.term)}\*\*:\n.*?(?=\n\n|\Z)",
        re.M | re.S,
    )
    if pattern.search(existing):
        updated = pattern.sub(entry_block, existing)
    else:
        updated = existing.rstrip("\n") + "\n\n" + entry_block + "\n"
    glossary_path.write_text(updated, encoding="utf-8")


def _evaluate_and_write_adr(
    adr_dir: Path,
    proposal: AdrProposal,
) -> tuple[Path | None, tuple[str, ...]]:
    missing_gates: list[str] = []
    if not proposal.hard_to_reverse:
        missing_gates.append("hard_to_reverse")
    if not proposal.surprising_without_context:
        missing_gates.append("surprising_without_context")
    if not proposal.real_tradeoff:
        missing_gates.append("real_tradeoff")
    if missing_gates:
        return None, tuple(missing_gates)

    adr_dir.mkdir(parents=True, exist_ok=True)
    highest = 0
    for existing in adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md"):
        try:
            highest = max(highest, int(existing.name[:4]))
        except ValueError:
            continue
    next_num = highest + 1
    adr_path = adr_dir / f"{next_num:04d}-{proposal.slug}.md"
    adr_path.write_text(f"# {proposal.title}\n\n{proposal.summary}\n", encoding="utf-8")
    return adr_path, ()


def run_interview_workflow(
    *,
    skill_dir: Path,
    skill_name: str,
    project_dir: Path,
    questions: Sequence[FrontierQuestion],
    scripted_round_answers: Sequence[Mapping[str, str]],
    human_confirms: bool,
    mode: str = "interview",
    context_title: str = "Order Fulfillment",
    context_summary: str = "Receives, allocates and ships customer orders.",
    terms_on_answer: Mapping[str, Sequence[TermCandidate]] | None = None,
    adr_proposals: Sequence[AdrProposal] = (),
    tracked_issue_number: int | None = None,
    tracked_issue_kind: str = "decision",  # "decision" | "spec" | "build"
    approve_close: bool = False,
    tracker_bin: Path | None = None,
) -> InterviewOutcome:
    """Drive an installed interview Skill through scripted human rounds and confirmation."""
    _assert_strict_single_install(skill_dir, skill_name)
    _load_grilling_contract(skill_dir, skill_name)
    has_docs = skill_name == "grill-with-docs"
    if has_docs:
        _load_domain_contracts(skill_dir, skill_name)

    outcome = InterviewOutcome(skill_name=skill_name, mode=mode)
    pending = list(questions)
    round_idx = 0
    glossaries, adr_dirs = _resolve_domain_layout(project_dir) if has_docs else ({}, {})

    while pending:
        frontier = [
            q for q in pending if all(dep in outcome.settled_answers for dep in q.depends_on)
        ]
        if not frontier:
            raise InterviewClientError("design tree deadlock: unresolved prerequisites remain")

        # Agent looks up facts itself before asking the frontier.
        for q in frontier:
            if q.fact_lookup is not None:
                outcome.facts_looked_up[q.qid] = q.fact_lookup(project_dir)

        outcome.rounds_rendered.append(_format_round(frontier, outcome.facts_looked_up))

        # Human boundary: never self-answer when no human round answer arrives.
        if round_idx >= len(scripted_round_answers):
            outcome.refusal_reason = "awaiting-human-round-answers"
            return outcome

        provided = scripted_round_answers[round_idx]
        round_idx += 1
        missing_qids = [q.qid for q in frontier if q.qid not in provided or not str(provided[q.qid]).strip()]
        if missing_qids:
            outcome.refusal_reason = f"awaiting-human-answer:{','.join(missing_qids)}"
            return outcome

        for q in frontier:
            raw_answer = str(provided[q.qid]).strip()
            resolved = q.recommendation if raw_answer.lower() == "yes" else raw_answer
            outcome.settled_answers[q.qid] = resolved
            pending.remove(q)

            # Inline glossary updates happen as terms settle during the session, only in grill-with-docs.
            if has_docs and terms_on_answer and q.qid in terms_on_answer:
                for term in terms_on_answer[q.qid]:
                    key = term.context.lower() if term.context else None
                    if key not in glossaries:
                        raise InterviewClientError(f"unknown domain context {term.context!r}")
                    g_path = glossaries[key]
                    _write_glossary_term(
                        g_path,
                        context_title=term.context or context_title,
                        context_summary=context_summary,
                        term=term,
                    )
                    rel = g_path.relative_to(project_dir).as_posix()
                    if rel not in outcome.glossary_paths:
                        outcome.glossary_paths.append(rel)

    # Frontier is empty; require explicit human confirmation of shared understanding before acting/recording.
    if not human_confirms:
        outcome.refusal_reason = "unconfirmed-shared-understanding"
        return outcome

    outcome.confirmed = True
    outcome.acted = True

    if has_docs:
        for proposal in adr_proposals:
            key = proposal.context.lower() if proposal.context else None
            target_adr_dir = adr_dirs.get(key) or adr_dirs[None]
            written, failed_gates = _evaluate_and_write_adr(target_adr_dir, proposal)
            if written is not None:
                rel_adr = written.relative_to(project_dir).as_posix()
                outcome.adr_paths.append(rel_adr)
            else:
                outcome.skipped_adrs.append((proposal.slug, failed_gates))

        if mode == "nested-interview":
            # Nested interview returns evidence pointers to its caller and stops without tracker mutation.
            outcome.nested_handoff_payload = {
                "decisions": dict(outcome.settled_answers),
                "glossary_paths": list(outcome.glossary_paths),
                "adr_paths": list(outcome.adr_paths),
                "remaining_limits": [],
            }
            return outcome

        if tracked_issue_number is not None:
            if tracker_bin is None or not tracker_bin.is_file():
                raise InterviewClientError("missing-prerequisite:tracker-cli")
            view_proc = subprocess.run(
                [str(tracker_bin), "issue", "view", str(tracked_issue_number), "--json", "number,title,body,comments"],
                cwd=str(project_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            if view_proc.returncode != 0:
                raise InterviewClientError(
                    f"missing-prerequisite:tracker-access:{view_proc.stderr.strip()}"
                )
            summary_body = json.dumps(
                {
                    "decisions": outcome.settled_answers,
                    "glossary_paths": outcome.glossary_paths,
                    "adr_paths": outcome.adr_paths,
                },
                sort_keys=True,
            )
            comment_cmd = [
                str(tracker_bin),
                "issue",
                "comment",
                str(tracked_issue_number),
                "--body",
                summary_body,
            ]
            subprocess.run(comment_cmd, cwd=str(project_dir), check=True, capture_output=True, text=True)
            outcome.tracker_writes.append(comment_cmd[1:])

            # Close ONLY a resolved decision ticket with explicit human approval; keep spec/build parents open.
            if tracked_issue_kind == "decision" and approve_close:
                close_cmd = [str(tracker_bin), "issue", "close", str(tracked_issue_number)]
                subprocess.run(close_cmd, cwd=str(project_dir), check=True, capture_output=True, text=True)
                outcome.tracker_writes.append(close_cmd[1:])

    return outcome


def run_domain_modeling_session(
    *,
    skill_dir: Path,
    project_dir: Path,
    terms: Sequence[TermCandidate],
    adr_proposals: Sequence[AdrProposal] = (),
    context_title: str = "Core Domain",
    context_summary: str = "Authoritative domain model.",
) -> InterviewOutcome:
    """Exercise standalone ``/domain-modeling`` across single-context, multi-context and ADR bars."""
    _assert_strict_single_install(skill_dir, "domain-modeling")
    _load_domain_contracts(skill_dir, "domain-modeling")

    outcome = InterviewOutcome(skill_name="domain-modeling", mode="domain-modeling", confirmed=True, acted=True)
    glossaries, adr_dirs = _resolve_domain_layout(project_dir)

    for term in terms:
        key = term.context.lower() if term.context else None
        if key not in glossaries:
            raise InterviewClientError(f"unknown domain context {term.context!r}")
        g_path = glossaries[key]
        _write_glossary_term(
            g_path,
            context_title=term.context or context_title,
            context_summary=context_summary,
            term=term,
        )
        rel = g_path.relative_to(project_dir).as_posix()
        if rel not in outcome.glossary_paths:
            outcome.glossary_paths.append(rel)

    for proposal in adr_proposals:
        key = proposal.context.lower() if proposal.context else None
        target_adr_dir = adr_dirs.get(key) or adr_dirs[None]
        written, failed_gates = _evaluate_and_write_adr(target_adr_dir, proposal)
        if written is not None:
            outcome.adr_paths.append(written.relative_to(project_dir).as_posix())
        else:
            outcome.skipped_adrs.append((proposal.slug, failed_gates))

    return outcome
