#!/usr/bin/env python3
"""Generate and verify deterministic private shared resources across public Skills (#1071).

Maintains one authoritative definition per shared procedure, template, helper or
notice while committing deterministic private projections inside each consuming
Skill package so direct Git installs need no Python build step, sibling Skill or
checkout lookup.

Usage:
    python3 scripts/sync-shared-skill-resources.py --check
    python3 scripts/sync-shared-skill-resources.py --write
    python3 scripts/sync-shared-skill-resources.py --manifest
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
from typing import Sequence


REPO_ROOT = Path(__file__).resolve().parents[1]
GENERATOR_RELPATH = "scripts/sync-shared-skill-resources.py"

REQUIRED_LICENSE_NOTICES: tuple[str, ...] = (
    "MIT License",
    "Copyright (c) 2026 Brad Stevens",
    "https://github.com/mattpocock/skills",
    "Copyright (c) 2026 Matt Pocock",
)

_MARKDOWN_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")


class SharedResourceDriftError(AssertionError):
    """Raised when a source or generated private resource is missing, invalid or drifted."""

    def __init__(self, issues: Sequence[str]) -> None:
        self.issues = tuple(issues)
        remediation = f"run `python3 {GENERATOR_RELPATH} --write` to regenerate"
        joined = "\n  - ".join(self.issues)
        super().__init__(f"shared Skill resource drift detected ({len(self.issues)} issue(s)); {remediation}:\n  - {joined}")


@dataclass(frozen=True)
class SharedResourceRule:
    """Declarative rule projecting one authoritative source into consuming Skill path(s)."""

    rule_id: str
    source: str
    targets: tuple[str, ...]
    transform: str = "verbatim_file"  # "verbatim_file" | "skill_body" | "license_notice"
    executable: bool = False


PUBLIC_SKILL_DIRECTORIES: tuple[str, ...] = (
    "skills/ask",
    "skills/chief-of-staff",
    "skills/code-review",
    "skills/codebase-design",
    "skills/diagnosing-bugs",
    "skills/domain-modeling",
    "skills/ghcp-handoff",
    "skills/git-workflow-and-versioning",
    "skills/github-repo-setup",
    "skills/grill-me",
    "skills/grill-with-docs",
    "skills/grilling",
    "skills/handoff",
    "skills/implement",
    "skills/implement-spec",
    "skills/improve-codebase-architecture",
    "skills/loop-me",
    "skills/mermaid-diagrams",
    "skills/microsoft-code-reference",
    "skills/microsoft-docs",
    "skills/microsoft-foundry",
    "skills/microsoft-foundry/models/deploy-model",
    "skills/microsoft-foundry/models/deploy-model/capacity",
    "skills/microsoft-foundry/models/deploy-model/customize",
    "skills/microsoft-foundry/models/deploy-model/preset",
    "skills/model-roster",
    "skills/model-routing",
    "skills/model-scorecard",
    "skills/perfect-docs",
    "skills/playwright-cli",
    "skills/pr",
    "skills/prototype",
    "skills/push",
    "skills/research",
    "skills/retro",
    "skills/setup-git-loopy-skills",
    "skills/show-me",
    "skills/software-factory",
    "skills/sync-branch",
    "skills/tdd",
    "skills/teach",
    "skills/to-questionnaire",
    "skills/to-spec",
    "skills/to-tickets",
    "skills/triage",
    "skills/wait-what",
    "skills/wayfinder",
    "skills/wizard",
    "skills/writing-for-agents",
)

SHARED_RESOURCE_RULES: tuple[SharedResourceRule, ...] = (
    SharedResourceRule(
        rule_id="dual-mit-license-notices",
        source="LICENSE",
        targets=tuple(f"{skill_dir}/LICENSE" for skill_dir in PUBLIC_SKILL_DIRECTORIES),
        transform="license_notice",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="grilling-procedure",
        source="skills/grilling/SKILL.md",
        targets=(
            "skills/grill-me/references/grilling.md",
            "skills/grill-with-docs/references/grilling.md",
            "skills/improve-codebase-architecture/references/grilling.md",
            "skills/loop-me/references/grilling.md",
            "skills/triage/references/grilling.md",
            "skills/wayfinder/references/grilling.md",
        ),
        transform="skill_body",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="domain-modeling-procedure",
        source="skills/domain-modeling/SKILL.md",
        targets=(
            "skills/grill-with-docs/references/domain-modeling/procedure.md",
            "skills/improve-codebase-architecture/references/domain-modeling/procedure.md",
            "skills/triage/references/domain-modeling/procedure.md",
            "skills/wayfinder/references/domain-modeling/procedure.md",
        ),
        transform="skill_body",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="domain-modeling-glossary-format",
        source="skills/domain-modeling/GLOSSARY-FORMAT.md",
        targets=(
            "skills/grill-with-docs/references/domain-modeling/GLOSSARY-FORMAT.md",
            "skills/improve-codebase-architecture/references/domain-modeling/GLOSSARY-FORMAT.md",
            "skills/triage/references/domain-modeling/GLOSSARY-FORMAT.md",
            "skills/wayfinder/references/domain-modeling/GLOSSARY-FORMAT.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="domain-modeling-adr-format",
        source="skills/domain-modeling/ADR-FORMAT.md",
        targets=(
            "skills/grill-with-docs/references/domain-modeling/ADR-FORMAT.md",
            "skills/improve-codebase-architecture/references/domain-modeling/ADR-FORMAT.md",
            "skills/triage/references/domain-modeling/ADR-FORMAT.md",
            "skills/wayfinder/references/domain-modeling/ADR-FORMAT.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="codebase-design-procedure",
        source="skills/codebase-design/SKILL.md",
        targets=("skills/improve-codebase-architecture/references/codebase-design/procedure.md",),
        transform="skill_body",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="codebase-design-deepening",
        source="skills/codebase-design/DEEPENING.md",
        targets=("skills/improve-codebase-architecture/references/codebase-design/DEEPENING.md",),
        transform="verbatim_file_rewrite_skill_md",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="codebase-design-design-it-twice",
        source="skills/codebase-design/DESIGN-IT-TWICE.md",
        targets=("skills/improve-codebase-architecture/references/codebase-design/DESIGN-IT-TWICE.md",),
        transform="verbatim_file_rewrite_skill_md",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="writing-for-agents-procedure",
        source="skills/writing-for-agents/SKILL.md",
        targets=(
            "skills/retro/references/writing-for-agents/procedure.md",
            "skills/chief-of-staff/references/writing-for-agents/procedure.md",
        ),
        transform="skill_body",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="writing-for-agents-skill-mechanics",
        source="skills/writing-for-agents/SKILL-MECHANICS.md",
        targets=(
            "skills/retro/references/writing-for-agents/SKILL-MECHANICS.md",
            "skills/chief-of-staff/references/writing-for-agents/SKILL-MECHANICS.md",
        ),
        transform="verbatim_file_rewrite_skill_md",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="retro-procedure",
        source="skills/retro/SKILL.md",
        targets=("skills/chief-of-staff/references/retro/procedure.md",),
        transform="skill_body_nested_refs",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="research-procedure",
        source="skills/research/SKILL.md",
        targets=("skills/wayfinder/references/research.md",),
        transform="skill_body",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="prototype-procedure",
        source="skills/prototype/SKILL.md",
        targets=("skills/wayfinder/references/prototype/procedure.md",),
        transform="skill_body",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="prototype-logic-guide",
        source="skills/prototype/LOGIC.md",
        targets=("skills/wayfinder/references/prototype/LOGIC.md",),
        transform="verbatim_file_rewrite_skill_md",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="prototype-ui-guide",
        source="skills/prototype/UI.md",
        targets=("skills/wayfinder/references/prototype/UI.md",),
        transform="verbatim_file_rewrite_skill_md",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="review-clean-record-helper",
        source="skills/setup-git-loopy-skills/scripts/review-clean-record.py",
        targets=(
            "skills/code-review/scripts/review-clean-record.py",
            "skills/implement/scripts/review-clean-record.py",
        ),
        transform="verbatim_file",
        executable=True,
    ),
    SharedResourceRule(
        rule_id="target-holders-helper",
        source="skills/setup-git-loopy-skills/scripts/target-holders.py",
        targets=("skills/implement/scripts/target-holders.py",),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="target-identity-helper",
        source="skills/setup-git-loopy-skills/scripts/target-identity.py",
        targets=("skills/implement/scripts/target-identity.py",),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="chain-ledger-helper",
        source="skills/setup-git-loopy-skills/scripts/chain_ledger.py",
        targets=("skills/implement/scripts/chain_ledger.py",),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="tdd-procedure",
        source="skills/tdd/SKILL.md",
        targets=(
            "skills/implement/references/tdd/procedure.md",
            "skills/implement-spec/references/tdd/procedure.md",
        ),
        transform="skill_body",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="tdd-tests-reference",
        source="skills/tdd/tests.md",
        targets=(
            "skills/implement/references/tdd/tests.md",
            "skills/implement-spec/references/tdd/tests.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="tdd-mocking-reference",
        source="skills/tdd/mocking.md",
        targets=(
            "skills/implement/references/tdd/mocking.md",
            "skills/implement-spec/references/tdd/mocking.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="code-review-procedure",
        source="skills/code-review/SKILL.md",
        targets=(
            "skills/implement/references/code-review.md",
            "skills/implement-spec/references/code-review.md",
        ),
        transform="skill_body",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="pr-body-template",
        source="skills/pr/SKILL.md",
        targets=(
            "skills/implement/references/pr-template.md",
            "skills/push/references/pr-template.md",
        ),
        transform="skill_body",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-quota-guide",
        source="skills/microsoft-foundry/quota/quota.md",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/references/quota/quota.md",
            "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/quota.md",
            "skills/microsoft-foundry/models/deploy-model/customize/references/quota/quota.md",
            "skills/microsoft-foundry/models/deploy-model/preset/references/quota/quota.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-quota-workflows",
        source="skills/microsoft-foundry/quota/references/workflows.md",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/references/quota/references/workflows.md",
            "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/references/workflows.md",
            "skills/microsoft-foundry/models/deploy-model/customize/references/quota/references/workflows.md",
            "skills/microsoft-foundry/models/deploy-model/preset/references/quota/references/workflows.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-quota-error-resolution",
        source="skills/microsoft-foundry/quota/references/error-resolution.md",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/references/quota/references/error-resolution.md",
            "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/references/error-resolution.md",
            "skills/microsoft-foundry/models/deploy-model/customize/references/quota/references/error-resolution.md",
            "skills/microsoft-foundry/models/deploy-model/preset/references/quota/references/error-resolution.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-quota-troubleshooting",
        source="skills/microsoft-foundry/quota/references/troubleshooting.md",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/references/quota/references/troubleshooting.md",
            "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/references/troubleshooting.md",
            "skills/microsoft-foundry/models/deploy-model/customize/references/quota/references/troubleshooting.md",
            "skills/microsoft-foundry/models/deploy-model/preset/references/quota/references/troubleshooting.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-quota-optimization",
        source="skills/microsoft-foundry/quota/references/optimization.md",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/references/quota/references/optimization.md",
            "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/references/optimization.md",
            "skills/microsoft-foundry/models/deploy-model/customize/references/quota/references/optimization.md",
            "skills/microsoft-foundry/models/deploy-model/preset/references/quota/references/optimization.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-quota-capacity-planning",
        source="skills/microsoft-foundry/quota/references/capacity-planning.md",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/references/quota/references/capacity-planning.md",
            "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/references/capacity-planning.md",
            "skills/microsoft-foundry/models/deploy-model/customize/references/quota/references/capacity-planning.md",
            "skills/microsoft-foundry/models/deploy-model/preset/references/quota/references/capacity-planning.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-quota-ptu-guide",
        source="skills/microsoft-foundry/quota/references/ptu-guide.md",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/references/quota/references/ptu-guide.md",
            "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/references/ptu-guide.md",
            "skills/microsoft-foundry/models/deploy-model/customize/references/quota/references/ptu-guide.md",
            "skills/microsoft-foundry/models/deploy-model/preset/references/quota/references/ptu-guide.md",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-deploy-model-project-selection",
        source="skills/microsoft-foundry/models/deploy-model/SKILL.md",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/capacity/references/project-selection.md",
            "skills/microsoft-foundry/models/deploy-model/customize/references/project-selection.md",
            "skills/microsoft-foundry/models/deploy-model/preset/references/project-selection.md",
        ),
        transform="skill_body_strip_subskill_links",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-generate-deployment-name-sh",
        source="skills/microsoft-foundry/models/deploy-model/scripts/generate_deployment_name.sh",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/preset/scripts/generate_deployment_name.sh",
            "skills/microsoft-foundry/models/deploy-model/customize/scripts/generate_deployment_name.sh",
        ),
        transform="verbatim_file",
        executable=True,
    ),
    SharedResourceRule(
        rule_id="foundry-generate-deployment-name-ps1",
        source="skills/microsoft-foundry/models/deploy-model/scripts/generate_deployment_name.ps1",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/preset/scripts/generate_deployment_name.ps1",
            "skills/microsoft-foundry/models/deploy-model/customize/scripts/generate_deployment_name.ps1",
        ),
        transform="verbatim_file",
        executable=False,
    ),
    SharedResourceRule(
        rule_id="foundry-generate-deployment-url-sh",
        source="skills/microsoft-foundry/models/deploy-model/scripts/generate_deployment_url.sh",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/preset/scripts/generate_deployment_url.sh",
            "skills/microsoft-foundry/models/deploy-model/customize/scripts/generate_deployment_url.sh",
        ),
        transform="verbatim_file",
        executable=True,
    ),
    SharedResourceRule(
        rule_id="foundry-generate-deployment-url-ps1",
        source="skills/microsoft-foundry/models/deploy-model/scripts/generate_deployment_url.ps1",
        targets=(
            "skills/microsoft-foundry/models/deploy-model/preset/scripts/generate_deployment_url.ps1",
            "skills/microsoft-foundry/models/deploy-model/customize/scripts/generate_deployment_url.ps1",
        ),
        transform="verbatim_file",
        executable=False,
    ),
)


def _validate_relpath(relpath: str, *, allow_skill_md: bool) -> None:
    if not relpath or relpath.startswith("/") or "\\" in relpath:
        raise ValueError(f"invalid repository-relative path {relpath!r}")
    parts = relpath.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"unsafe path traversal segment in {relpath!r}")
    if not allow_skill_md and parts[-1].lower() == "skill.md":
        raise ValueError(
            f"generated private resource target {relpath!r} must never use basename SKILL.md"
        )


def strip_yaml_frontmatter(markdown_text: str, *, source_label: str) -> str:
    """Strip YAML frontmatter from a ``SKILL.md`` source so private copies carry no Skill header."""
    normalized = markdown_text.replace("\r\n", "\n")
    lines = normalized.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\n") != "---":
        raise ValueError(f"{source_label}: expected opening YAML frontmatter delimiter '---'")
    closing_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].rstrip("\n") == "---":
            closing_idx = idx
            break
    if closing_idx is None:
        raise ValueError(f"{source_label}: unclosed YAML frontmatter")
    body = "".join(lines[closing_idx + 1 :]).lstrip("\n")
    if not body.strip():
        raise ValueError(f"{source_label}: empty Skill body after stripping frontmatter")
    if not body.endswith("\n"):
        body += "\n"
    return body


def render_generated_markdown(body_text: str, *, source_relpath: str) -> bytes:
    """Attach a deterministic HTML provenance comment without adding YAML frontmatter."""
    normalized = body_text.replace("\r\n", "\n")
    if normalized.startswith("---\n"):
        raise ValueError(
            f"generated Markdown from {source_relpath} must not start with YAML frontmatter"
        )
    if not normalized.endswith("\n"):
        normalized += "\n"
    banner = (
        f"<!-- Generated from `{source_relpath}` by `{GENERATOR_RELPATH}`; "
        "do not edit directly. -->\n"
    )
    return (banner + normalized).encode("utf-8")


def render_rule_bytes(repo_root: Path, rule: SharedResourceRule) -> bytes:
    """Deterministically render the expected byte content for ``rule`` from ``repo_root``."""
    _validate_relpath(rule.source, allow_skill_md=True)
    src_path = repo_root / rule.source
    if src_path.is_symlink() or not src_path.is_file():
        raise FileNotFoundError(
            f"{rule.rule_id}: authoritative source {rule.source} is missing or a symlink"
        )
    raw = src_path.read_bytes()

    if rule.transform == "license_notice":
        text = raw.decode("utf-8").replace("\r\n", "\n")
        missing = [notice for notice in REQUIRED_LICENSE_NOTICES if notice not in text]
        if missing:
            raise ValueError(
                f"{rule.rule_id}: source {rule.source} is missing required notice text: {missing}"
            )
        return text.encode("utf-8")

    if rule.transform == "skill_body_nested_refs":
        text = raw.decode("utf-8")
        body = strip_yaml_frontmatter(text, source_label=rule.source)
        rewritten = re.sub(
            r"(\]\()(?:\./)?references/",
            r"\1../",
            body,
        )
        return render_generated_markdown(rewritten, source_relpath=rule.source)

    if rule.transform == "skill_body_strip_subskill_links":
        text = raw.decode("utf-8")
        body = strip_yaml_frontmatter(text, source_label=rule.source)
        # Convert parent->child SKILL.md Markdown links into inline code spans and
        # rewrite parent-level references/... links to ../... for child references/.
        rewritten = re.sub(
            r"\[([^\]]+)\]\((?:preset|customize|capacity)/SKILL\.md\)",
            r"`\1`",
            body,
        )
        rewritten = re.sub(
            r"(\]\()(?:\./)?references/",
            r"\1",
            rewritten,
        )
        return render_generated_markdown(rewritten, source_relpath=rule.source)

    if rule.transform == "skill_body":
        text = raw.decode("utf-8")
        body = strip_yaml_frontmatter(text, source_label=rule.source)
        return render_generated_markdown(body, source_relpath=rule.source)

    if rule.transform == "verbatim_file_rewrite_skill_md":
        if not rule.source.lower().endswith(".md"):
            raise ValueError(
                f"{rule.rule_id}: verbatim_file_rewrite_skill_md requires a Markdown source"
            )
        text = raw.decode("utf-8")
        rewritten = re.sub(
            r"(\]\()(?:\./)?SKILL\.md([#?)])",
            r"\1procedure.md\2",
            text,
        )
        return render_generated_markdown(rewritten, source_relpath=rule.source)

    if rule.transform == "verbatim_file":
        if rule.source.lower().endswith(".md"):
            text = raw.decode("utf-8")
            return render_generated_markdown(text, source_relpath=rule.source)
        if rule.source.endswith((".py", ".sh", ".ps1")):
            text = raw.decode("utf-8").replace("\r\n", "\n")
            if not text.endswith("\n"):
                text += "\n"
            provenance = (
                f"# Generated from `{rule.source}` by `{GENERATOR_RELPATH}`; "
                "do not edit directly.\n"
            )
            lines = text.splitlines(keepends=True)
            if lines and lines[0].startswith("#!"):
                return (lines[0] + provenance + "".join(lines[1:])).encode("utf-8")
            return (provenance + text).encode("utf-8")
        return raw

    raise ValueError(f"{rule.rule_id}: unsupported transform {rule.transform!r}")


def _extract_relative_markdown_links(markdown_text: str) -> tuple[str, ...]:
    in_fence = False
    fence_marker = ""
    found: list[str] = []
    for line in markdown_text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif stripped.startswith(fence_marker):
                in_fence = False
            continue
        if in_fence:
            continue
        unspanned = re.sub(r"`[^`]*`", "", line)
        for match in _MARKDOWN_LINK_RE.finditer(unspanned):
            raw = match.group(1).strip()
            if not raw or raw.startswith(("#", "//")) or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw):
                continue
            cleaned = raw.split("#", 1)[0].split("?", 1)[0].strip()
            if cleaned:
                found.append(cleaned)
    return tuple(found)


def _owning_skill_root(repo_root: Path, target_relpath: str) -> Path | None:
    best: str | None = None
    for skill_dir in PUBLIC_SKILL_DIRECTORIES:
        if target_relpath == skill_dir or target_relpath.startswith(f"{skill_dir}/"):
            if best is None or len(skill_dir) > len(best):
                best = skill_dir
    return (repo_root / best) if best is not None else None


def _verify_generated_markdown_links(
    repo_root: Path,
    target_relpath: str,
    rendered_bytes: bytes,
) -> list[str]:
    if not target_relpath.lower().endswith(".md"):
        return []
    skill_root = _owning_skill_root(repo_root, target_relpath)
    if skill_root is None:
        return [f"{target_relpath}: target does not belong to a known public Skill directory"]
    target_path = repo_root / target_relpath
    resolved_skill_root = skill_root.resolve()
    text = rendered_bytes.decode("utf-8")
    issues: list[str] = []
    for link in _extract_relative_markdown_links(text):
        candidate = (target_path.parent / link).resolve()
        try:
            candidate.relative_to(resolved_skill_root)
        except ValueError:
            issues.append(
                f"{target_relpath}: relative link {link!r} escapes owning Skill package {skill_root.relative_to(repo_root).as_posix()}"
            )
            continue
        if not candidate.exists():
            issues.append(
                f"{target_relpath}: relative link {link!r} points to missing resource {candidate.relative_to(repo_root).as_posix()}"
            )
    return issues


def sync_shared_resources(
    repo_root: Path = REPO_ROOT,
    *,
    rules: Sequence[SharedResourceRule] = SHARED_RESOURCE_RULES,
    write: bool = False,
) -> list[str]:
    """Check or write every shared resource rule under ``repo_root``.

    When ``write=False``, raises ``SharedResourceDriftError`` if any source or
    target is missing, symlinked, has drifted bytes/executable mode, or has
    broken/escaping relative Markdown links.
    When ``write=True``, writes updated targets and verifies the resulting tree,
    returning the sorted repository-relative paths modified.
    """
    seen_targets: dict[str, str] = {}
    issues: list[str] = []
    modified: list[str] = []
    planned: list[tuple[SharedResourceRule, str, bytes]] = []

    for rule in rules:
        try:
            expected_bytes = render_rule_bytes(repo_root, rule)
        except (OSError, ValueError) as exc:
            issues.append(str(exc))
            continue

        for target_rel in rule.targets:
            try:
                _validate_relpath(target_rel, allow_skill_md=False)
            except ValueError as exc:
                issues.append(f"{rule.rule_id}: {exc}")
                continue
            prior_owner = seen_targets.get(target_rel)
            if prior_owner is not None:
                issues.append(
                    f"{target_rel}: duplicate target claimed by both {prior_owner!r} and {rule.rule_id!r}"
                )
                continue
            seen_targets[target_rel] = rule.rule_id
            planned.append((rule, target_rel, expected_bytes))

    if issues:
        raise SharedResourceDriftError(issues)

    for rule, target_rel, expected_bytes in planned:
        target_path = repo_root / target_rel
        if target_path.is_symlink():
            issues.append(
                f"{target_rel} (from {rule.source}): target must be a regular file, found symlink"
            )
            continue

        needs_write = False
        if not target_path.is_file():
            if write:
                needs_write = True
            else:
                issues.append(
                    f"{target_rel} (from {rule.source}): missing generated resource"
                )
                continue
        else:
            actual_bytes = target_path.read_bytes()
            if actual_bytes != expected_bytes:
                if write:
                    needs_write = True
                else:
                    issues.append(
                        f"{target_rel} (from {rule.source}): stale generated content differs from authoritative source"
                    )
                    continue

        if os.name != "nt" and target_path.exists():
            is_exec = bool(target_path.stat().st_mode & stat.S_IXUSR)
            if is_exec != rule.executable:
                if write:
                    needs_write = True
                else:
                    expected_mode = "executable" if rule.executable else "non-executable"
                    issues.append(
                        f"{target_rel} (from {rule.source}): expected {expected_mode} file mode"
                    )
                    continue

        if write and needs_write:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(expected_bytes)
            if os.name != "nt":
                target_path.chmod(0o755 if rule.executable else 0o644)
            modified.append(target_rel)

    # Second pass: verify relative Markdown links inside every generated Markdown target.
    for rule, target_rel, expected_bytes in planned:
        target_path = repo_root / target_rel
        if target_path.is_file() and not target_path.is_symlink():
            issues.extend(_verify_generated_markdown_links(repo_root, target_rel, expected_bytes))

    if issues:
        raise SharedResourceDriftError(issues)

    return sorted(modified)


def copy_minimal_shared_resource_candidate(
    source_repo: Path,
    dest_repo: Path,
    *,
    rules: Sequence[SharedResourceRule] = SHARED_RESOURCE_RULES,
) -> None:
    """Populate a minimal disposable candidate tree covering all active shared resource rules."""
    shutil.copy2(source_repo / "LICENSE", dest_repo / "LICENSE")
    full_copy_skills: set[str] = set()
    for rule in rules:
        src_owner = _owning_skill_root(source_repo, rule.source)
        if src_owner is not None:
            full_copy_skills.add(src_owner.relative_to(source_repo).as_posix())
        for target_rel in rule.targets:
            if target_rel.endswith("/LICENSE"):
                continue
            dst_owner = _owning_skill_root(source_repo, target_rel)
            if dst_owner is not None:
                full_copy_skills.add(dst_owner.relative_to(source_repo).as_posix())

    for skill_rel in PUBLIC_SKILL_DIRECTORIES:
        src_skill = source_repo / skill_rel
        dst_skill = dest_repo / skill_rel
        if skill_rel in full_copy_skills:
            shutil.copytree(src_skill, dst_skill, dirs_exist_ok=True)
        else:
            dst_skill.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_skill / "SKILL.md", dst_skill / "SKILL.md")
            shutil.copy2(src_skill / "LICENSE", dst_skill / "LICENSE")


def export_manifest(
    repo_root: Path = REPO_ROOT,
    *,
    rules: Sequence[SharedResourceRule] = SHARED_RESOURCE_RULES,
) -> dict:
    """Export deterministic metadata describing all shared resource rules and digests."""
    entries = []
    for rule in rules:
        rendered = render_rule_bytes(repo_root, rule)
        entries.append(
            {
                "rule_id": rule.rule_id,
                "source": rule.source,
                "transform": rule.transform,
                "executable": rule.executable,
                "sha256": hashlib.sha256(rendered).hexdigest(),
                "targets": list(rule.targets),
            }
        )
    return {
        "generator": GENERATOR_RELPATH,
        "public_skill_count": len(PUBLIC_SKILL_DIRECTORIES),
        "rule_count": len(entries),
        "rules": entries,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo",
        type=Path,
        default=REPO_ROOT,
        help="Repository root to inspect or update (defaults to this checkout).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="Verify all generated private resources match their authoritative sources (default).",
    )
    mode.add_argument(
        "--write",
        action="store_true",
        help="Regenerate out-of-date or missing private resources deterministically.",
    )
    mode.add_argument(
        "--manifest",
        action="store_true",
        help="Print JSON manifest of rules, targets and expected SHA-256 digests.",
    )
    args = parser.parse_args(argv)
    repo_root = args.repo.resolve()

    try:
        if args.manifest:
            print(json.dumps(export_manifest(repo_root), indent=2))
            return 0
        if args.write:
            updated = sync_shared_resources(repo_root, write=True)
            if updated:
                print(
                    f"updated {len(updated)} generated resource(s): {', '.join(updated)}"
                )
            else:
                print("ok: all shared Skill resources already up to date")
            return 0
        sync_shared_resources(repo_root, write=False)
        print(f"ok: {len(SHARED_RESOURCE_RULES)} shared Skill resource rule(s) in sync")
        return 0
    except SharedResourceDriftError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
