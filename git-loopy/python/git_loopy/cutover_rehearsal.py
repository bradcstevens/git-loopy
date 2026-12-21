"""Cutover rehearsal and final pre-merge check for the Skills project (#1084).

Provides two separate, non-publishing boundaries for #1068's single
history-preserving pull request (ADR-0109):

1. ``prove`` / ``confirm``: generate the exact clean-HEAD source archive via
   :func:`git_loopy.source_release.write_source_archive` without editing
   ``VERSION``, faking an annotated Release tag, or fabricating a Promotion's
   ``VerifiedPublicationInput``, then run all ten real installed-archive
   observations shared with :mod:`git_loopy.release_installation` after build
   tree removal and with catalog fetches denied. The resulting
   ``git-loopy.cutover-rehearsal/1`` evidence is explicitly ``publishable:
   False`` and rejected by both :func:`confirm_installation_evidence` and
   :func:`confirm_smoke_evidence`.

2. ``check``: repeatable, strictly read-only final comparison against the
   published ``bradcstevens/git-loopy-skills`` and ``bradcstevens/git-loopy``
   ``refs/heads/main`` tips immediately before merge (including after #1085
   Acceptance commits). Fails closed on dirty/wrong HEAD or tree, moved
   published tips, lost two-parent merge ancestry (snapshot, squash, or rebase),
   unintended GitHub closing references in merged commits, or stale rehearsal
   evidence that proves an older commit or archive.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from git_loopy import release_installation
from git_loopy.catalog_snapshot import (
    SNAPSHOT_SOURCE_ID,
    CatalogSnapshotError,
    format_snapshot_identity,
    stage_catalog_snapshot,
)
from git_loopy.release_smoke import (
    BLOCKED,
    EXIT_CODES,
    FAILED,
    INCONCLUSIVE,
    OBSERVED,
    PASSED,
    BoundCandidate,
    CandidateInstaller,
    Observation,
    SmokeCandidateError,
    UvToolInstaller,
    extract_candidate,
)
from git_loopy.release_version import (
    ReleaseVersionError,
    validate_repository_release_version,
)
from git_loopy.skill_candidate import CandidateCheckoutError, verify_candidate
from git_loopy.source_release import (
    SourceReleaseError,
    verify_source_tree_identity,
    write_source_archive,
)

REHEARSAL_EVIDENCE_SCHEMA = "git-loopy.cutover-rehearsal/1"
PROVENANCE_RELPATH = Path("docs/skills/import-provenance.json")

_HEX_SHA = re.compile(r"^[0-9a-f]{40}$")
_CLOSING_KEYWORD = re.compile(
    r"\b(?:close|closes|closed|fix|fixes|fixed|resolve|resolves|resolved)"
    r"(?:\s*:\s*|\s+)(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#(\d+)\b",
    re.IGNORECASE,
)


class CutoverRehearsalError(ValueError):
    """The integrated candidate or its cutover rehearsal failed verification."""


@dataclass(frozen=True)
class CutoverCandidate:
    """Clean committed HEAD bound to its exact `write_source_archive` tarball."""

    commit: str
    tree: str
    version: str
    archive_path: Path
    archive_digest: str
    source_commit: str
    destination_commit: str

    @property
    def candidate_proof(self) -> str:
        material = json.dumps(
            {
                "archive_digest": self.archive_digest,
                "commit": self.commit,
                "destination_commit": self.destination_commit,
                "publishable": False,
                "schema": REHEARSAL_EVIDENCE_SCHEMA,
                "source_commit": self.source_commit,
                "tree": self.tree,
                "version": self.version,
            },
            sort_keys=True,
        )
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def payload(self) -> dict[str, object]:
        return {
            "commit": self.commit,
            "tree": self.tree,
            "version": self.version,
            "archive_path": self.archive_path.as_posix(),
            "archive_digest": self.archive_digest,
            "source_commit": self.source_commit,
            "destination_commit": self.destination_commit,
            "publishable": False,
            "candidate_proof": self.candidate_proof,
        }

    def as_bound_candidate(self) -> BoundCandidate:
        return BoundCandidate(
            payload={
                "version": self.version,
                "tag": None,
                "commit": self.commit,
                "tree": self.tree,
                "tag_object": None,
                "archive_digest": self.archive_digest,
                "proof": self.candidate_proof,
                "publishable": False,
            },
            archive_path=self.archive_path,
            version=self.version,
        )


def _git_run(
    repo: Path, *args: str, timeout: float = 60.0
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CutoverRehearsalError(
            f"git {' '.join(args)} could not be run in {repo}: {exc}"
        ) from exc


def _git_text(repo: Path, *args: str, timeout: float = 60.0) -> str:
    res = _git_run(repo, *args, timeout=timeout)
    if res.returncode != 0:
        raise CutoverRehearsalError(
            f"git {' '.join(args)} failed in {repo}: "
            f"{res.stderr.strip() or 'no diagnostic'}"
        )
    return res.stdout.strip()


def _evidence_digest(evidence: Mapping[str, Any]) -> str:
    material = {k: v for k, v in evidence.items() if k != "evidence_digest"}
    return hashlib.sha256(
        json.dumps(material, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _require_clean_committed_head(
    repo: Path, *, expected_head: str | None = None, expected_tree: str | None = None
) -> tuple[str, str]:
    status = _git_text(repo, "status", "--porcelain=v1", "--untracked-files=normal")
    if status:
        raise CutoverRehearsalError(
            f"working tree is not clean at {repo}; commit or clean before rehearsing:\n{status}"
        )
    head = _git_text(repo, "rev-parse", "--verify", "HEAD^{commit}")
    tree = _git_text(repo, "rev-parse", "--verify", "HEAD^{tree}")
    if expected_head is not None:
        if not _HEX_SHA.fullmatch(expected_head):
            raise CutoverRehearsalError(
                f"expected-head must be a 40-char lowercase SHA, got {expected_head!r}"
            )
        if head != expected_head:
            raise CutoverRehearsalError(
                f"candidate HEAD is {head}, expected {expected_head} (stale proof or wrong checkout)"
            )
    if expected_tree is not None:
        if not _HEX_SHA.fullmatch(expected_tree):
            raise CutoverRehearsalError(
                f"expected-tree must be a 40-char lowercase SHA, got {expected_tree!r}"
            )
        if tree != expected_tree:
            raise CutoverRehearsalError(
                f"candidate tree is {tree}, expected {expected_tree} (tree mismatch)"
            )
    return head, tree


def _load_provenance(repo: Path, commit: str) -> dict[str, Any]:
    res = _git_run(repo, "show", f"{commit}:{PROVENANCE_RELPATH.as_posix()}")
    if res.returncode != 0:
        raise CutoverRehearsalError(
            f"commit {commit} does not carry {PROVENANCE_RELPATH.as_posix()}"
        )
    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise CutoverRehearsalError(
            f"invalid JSON in {PROVENANCE_RELPATH.as_posix()} at {commit}: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise CutoverRehearsalError(
            f"{PROVENANCE_RELPATH.as_posix()} must contain a JSON object"
        )
    return data


def _verify_two_parent_join(
    repo: Path, *, head: str, first_tip: str, second_tip: str, label: str
) -> str:
    for tip_label, sha in (
        (f"{label} destination tip", first_tip),
        (f"{label} source tip", second_tip),
    ):
        if not _HEX_SHA.fullmatch(sha):
            raise CutoverRehearsalError(
                f"{tip_label} must be a 40-char lowercase SHA, got {sha!r}"
            )
        probe = _git_run(repo, "rev-parse", "--verify", f"{sha}^{{commit}}")
        if probe.returncode != 0 or probe.stdout.strip() != sha:
            raise CutoverRehearsalError(
                f"{tip_label} {sha} is absent from repository history at {head} "
                "(snapshot, squashed or rebased imports are refused)"
            )
        anc = _git_run(repo, "merge-base", "--is-ancestor", sha, head)
        if anc.returncode != 0:
            raise CutoverRehearsalError(
                f"{tip_label} {sha} is not an ancestor of candidate {head} "
                "(moved tip, squash or lost ancestry stops landing)"
            )

    merges = [
        line.split()
        for line in _git_text(repo, "rev-list", "--merges", "--parents", head).splitlines()
        if line.strip()
    ]
    for parts in merges:
        if len(parts) < 3:
            continue
        p1_ok = (
            _git_run(repo, "merge-base", "--is-ancestor", first_tip, parts[1]).returncode
            == 0
        )
        p2_ok = any(
            _git_run(repo, "merge-base", "--is-ancestor", second_tip, parent).returncode
            == 0
            for parent in parts[2:]
        )
        if p1_ok and p2_ok:
            return parts[0]

    raise CutoverRehearsalError(
        f"candidate {head} lacks a history-preserving two-parent merge joining "
        f"{first_tip} and {second_tip} ({label})"
    )


def _read_published_tip(remote_url: str, ref: str = "refs/heads/main") -> str:
    try:
        res = subprocess.run(
            ["git", "ls-remote", "--exit-code", remote_url, ref],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            env={
                **os.environ,
                "GIT_TERMINAL_PROMPT": "0",
            },
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CutoverRehearsalError(
            f"cannot read published {ref} from {remote_url}: {exc}"
        ) from exc
    if res.returncode != 0:
        raise CutoverRehearsalError(
            f"cannot read published {ref} from {remote_url}: "
            f"{res.stderr.strip() or f'exit {res.returncode}'}"
        )
    lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    if len(lines) != 1:
        raise CutoverRehearsalError(
            f"expected 1 ref line for {ref} from {remote_url}, got {lines!r}"
        )
    sha = lines[0].split()[0]
    if not _HEX_SHA.fullmatch(sha):
        raise CutoverRehearsalError(
            f"unexpected SHA {sha!r} for {ref} from {remote_url}"
        )
    return sha


def _audit_closing_references(
    repo: Path,
    *,
    head: str,
    provenance: Mapping[str, Any],
    allowed_closing_issues: frozenset[int] = frozenset(),
    open_destination_issues: frozenset[int] | None = None,
) -> dict[str, object]:
    dest_repo = str(provenance.get("destination_repository", "bradcstevens/git-loopy")).lower()
    current_dest = str(provenance["current_destination_commit"])
    current_src = str(provenance["current_source_commit"])

    # 1. Verify own integration-branch commits (`current_dest..head --not current_src`)
    #    carry no unintended GitHub closing keywords.
    own_raw = _git_text(
        repo,
        "log",
        "--format=%H%x00%B%x1e",
        f"{current_dest}..{head}",
        "--not",
        current_src,
    )
    unintended_own: list[str] = []
    for entry in own_raw.split("\x1e"):
        if not entry.strip():
            continue
        commit_sha, _, body = entry.strip().partition("\x00")
        for match in _CLOSING_KEYWORD.finditer(body):
            qualifier = (match.group(1) or "").lower()
            target_num = int(match.group(2))
            if not qualifier or qualifier == dest_repo:
                if target_num not in allowed_closing_issues:
                    unintended_own.append(f"{commit_sha[:12]}:{match.group(0).strip()}")
            else:
                unintended_own.append(f"{commit_sha[:12]}:{match.group(0).strip()}")
    if unintended_own:
        raise CutoverRehearsalError(
            "integration branch commits carry unintended closing instructions: "
            + ", ".join(unintended_own)
        )

    # 2. Verify every recorded import/reconciliation merge commit has zero closing keywords.
    initial_src = str(provenance["source_commit"])
    import_merges = _git_text(
        repo, "rev-list", "--merges", "--ancestry-path", f"{initial_src}..{head}"
    ).splitlines()
    if not import_merges:
        raise CutoverRehearsalError(
            f"cannot locate initial import merge between {initial_src} and {head}"
        )
    merge_commits = [
        import_merges[-1],
        *(
            str(rec[key])
            for rec in provenance.get("reconciliation_merges", ())
            for key in ("destination_merge_commit", "source_merge_commit")
        ),
    ]
    for msha in merge_commits:
        msg = _git_text(repo, "log", "-1", "--format=%B", msha)
        found = _CLOSING_KEYWORD.search(msg)
        if found is not None:
            raise CutoverRehearsalError(
                f"merge commit {msha} carries closing instruction {found.group(0)!r}"
            )

    # 3. Audit historical closing keywords across all reachable source commits against provenance
    #    and optional live open destination issues.
    src_raw = _git_text(repo, "log", "--format=%H%x00%B%x1e", current_src)
    src_entries = [entry for entry in src_raw.split("\x1e") if entry.strip()]
    bare_targets: set[int] = set()
    occurrences = 0
    for entry in src_entries:
        _, _, body = entry.strip().partition("\x00")
        for match in _CLOSING_KEYWORD.finditer(body):
            occurrences += 1
            qualifier = (match.group(1) or "").lower()
            if not qualifier or qualifier == dest_repo:
                bare_targets.add(int(match.group(2)))

    audit = provenance.get("historical_closing_reference_audit")
    if not isinstance(audit, Mapping):
        raise CutoverRehearsalError(
            "import-provenance.json lacks historical_closing_reference_audit"
        )
    if (
        len(src_entries) != audit.get("source_commits_scanned")
        or occurrences != audit.get("closing_keyword_occurrences")
        or sorted(bare_targets) != audit.get("distinct_bare_target_numbers")
    ):
        raise CutoverRehearsalError(
            "historical closing-reference audit in import-provenance.json is stale "
            f"for source tip {current_src}"
        )

    colliding_open: list[int] = []
    if open_destination_issues is not None:
        colliding_open = sorted(bare_targets & set(open_destination_issues))
        if colliding_open:
            raise CutoverRehearsalError(
                "historical bare closing references in imported Skills commits "
                f"collide with open destination issues: {colliding_open}"
            )
    return {
        "source_commits_scanned": len(src_entries),
        "closing_keyword_occurrences": occurrences,
        "distinct_bare_targets": len(bare_targets),
        "open_destination_collisions": colliding_open,
        "own_closing_references": 0,
    }


def verify_cutover_state(
    repository_root: Path,
    *,
    published_source_tip: str,
    published_destination_tip: str,
    expected_head: str | None = None,
    expected_tree: str | None = None,
    rehearsal_evidence_path: Path | None = None,
    allowed_closing_issues: frozenset[int] = frozenset(),
    open_destination_issues: frozenset[int] | None = None,
) -> dict[str, object]:
    """Read-only verification of HEAD, provenance, ancestry, tips, closing refs and proof."""
    repo = Path(repository_root).resolve()
    head, tree = _require_clean_committed_head(
        repo, expected_head=expected_head, expected_tree=expected_tree
    )

    remotes = _git_text(repo, "remote", "-v")
    if "git-loopy-skills" in remotes:
        raise CutoverRehearsalError(
            "repository configures a git-loopy-skills remote; source repository must stay read-only"
        )

    provenance = _load_provenance(repo, head)
    if provenance.get("source_read_only") is not True:
        raise CutoverRehearsalError("import-provenance.json does not assert source_read_only=true")
    if provenance.get("issues_migrated") != 0 or provenance.get("proxy_tickets_created") != 0:
        raise CutoverRehearsalError(
            "import-provenance.json records migrated or proxy issues; backlog migration is forbidden"
        )

    recorded_source = str(provenance.get("current_source_commit") or provenance.get("source_commit") or "")
    recorded_dest = str(
        provenance.get("current_destination_commit") or provenance.get("destination_base_commit") or ""
    )
    if not _HEX_SHA.fullmatch(published_source_tip):
        raise CutoverRehearsalError(
            f"published source tip must be a 40-char lowercase SHA, got {published_source_tip!r}"
        )
    if not _HEX_SHA.fullmatch(published_destination_tip):
        raise CutoverRehearsalError(
            f"published destination tip must be a 40-char lowercase SHA, got {published_destination_tip!r}"
        )

    if recorded_source != published_source_tip:
        raise CutoverRehearsalError(
            f"published Skills main moved to {published_source_tip}, but candidate {head} "
            f"records {recorded_source}; stop landing, reconcile with a history-preserving merge, "
            "and repeat the proofs"
        )
    if recorded_dest != published_destination_tip:
        raise CutoverRehearsalError(
            f"published destination main moved to {published_destination_tip}, but candidate {head} "
            f"records {recorded_dest}; stop landing, merge main without squashing, "
            "and repeat the proofs"
        )

    initial_merge = _verify_two_parent_join(
        repo,
        head=head,
        first_tip=str(provenance["destination_base_commit"]),
        second_tip=str(provenance["source_commit"]),
        label="initial import",
    )
    current_merge = _verify_two_parent_join(
        repo,
        head=head,
        first_tip=recorded_dest,
        second_tip=recorded_source,
        label="current published tips",
    )

    # Confirm HEAD did not mutate VERSION without a Release-line commit or create a fake Release tag.
    try:
        committed_version = validate_repository_release_version(repo)
    except ReleaseVersionError as exc:
        raise CutoverRehearsalError(f"invalid repository Release version: {exc}") from exc
    dest_version = _git_text(repo, "show", f"{recorded_dest}:VERSION")
    if committed_version != dest_version:
        raise CutoverRehearsalError(
            f"cutover branch altered VERSION from {dest_version!r} to {committed_version!r}"
        )

    closing_report = _audit_closing_references(
        repo,
        head=head,
        provenance=provenance,
        allowed_closing_issues=allowed_closing_issues,
        open_destination_issues=open_destination_issues,
    )

    rehearsal_summary: dict[str, object] | None = None
    if rehearsal_evidence_path is not None:
        try:
            evidence = json.loads(Path(rehearsal_evidence_path).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise CutoverRehearsalError(
                f"cannot read cutover rehearsal evidence {rehearsal_evidence_path}: {exc}"
            ) from exc
        if not isinstance(evidence, dict):
            raise CutoverRehearsalError("cutover rehearsal evidence is not a JSON object")
        confirmed = confirm_cutover_rehearsal_evidence(
            evidence,
            expected_commit=head,
            expected_tree=tree,
            expected_source_commit=published_source_tip,
            expected_destination_commit=published_destination_tip,
        )
        rehearsal_summary = {
            "evidence_path": Path(rehearsal_evidence_path).resolve().as_posix(),
            "evidence_digest": evidence["evidence_digest"],
            "candidate_proof": confirmed.candidate_proof,
            "archive_digest": confirmed.archive_digest,
            "catalog_snapshot": evidence["catalog_snapshot"]["revision"],
        }

    return {
        "status": "ready",
        "publishable_release": False,
        "merge_strategy_required": "merge-commit-only (--merge; never --squash or --rebase)",
        "head": head,
        "tree": tree,
        "version": committed_version,
        "published_source_tip": published_source_tip,
        "published_destination_tip": published_destination_tip,
        "initial_import_merge": initial_merge,
        "current_tips_merge": current_merge,
        "closing_reference_audit": closing_report,
        "rehearsal": rehearsal_summary,
    }


def prepare_cutover_archive(
    repository_root: Path,
    *,
    archive_output: Path,
    expected_head: str | None = None,
    expected_tree: str | None = None,
) -> CutoverCandidate:
    """Write and verify the exact clean-HEAD `write_source_archive` tarball without tagging."""
    repo = Path(repository_root).resolve()
    head, tree = _require_clean_committed_head(
        repo, expected_head=expected_head, expected_tree=expected_tree
    )
    provenance = _load_provenance(repo, head)
    recorded_source = str(provenance["current_source_commit"])
    recorded_dest = str(provenance["current_destination_commit"])
    _verify_two_parent_join(
        repo,
        head=head,
        first_tip=str(provenance["destination_base_commit"]),
        second_tip=str(provenance["source_commit"]),
        label="initial import",
    )
    _verify_two_parent_join(
        repo,
        head=head,
        first_tip=recorded_dest,
        second_tip=recorded_source,
        label="current recorded tips",
    )

    try:
        version = validate_repository_release_version(repo)
    except ReleaseVersionError as exc:
        raise CutoverRehearsalError(f"invalid Release version at {head}: {exc}") from exc
    dest_version = _git_text(repo, "show", f"{recorded_dest}:VERSION")
    if version != dest_version:
        raise CutoverRehearsalError(
            f"cutover rehearsal refuses modified VERSION ({version!r} != {dest_version!r})"
        )

    archive_path = Path(archive_output).resolve()
    if archive_path.exists():
        raise CutoverRehearsalError(f"archive output already exists: {archive_path}")
    archive_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        write_source_archive(repo, head, version, archive_path)
    except SourceReleaseError as exc:
        raise CutoverRehearsalError(f"cannot generate source archive for {head}: {exc}") from exc

    archive_digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    candidate = CutoverCandidate(
        commit=head,
        tree=tree,
        version=version,
        archive_path=archive_path,
        archive_digest=archive_digest,
        source_commit=recorded_source,
        destination_commit=recorded_dest,
    )

    # Verify the Git-free archive's Runner-family `--version` surfaces, offline Skill
    # candidate contract, and staged CatalogSnapshot before installing it.
    with tempfile.TemporaryDirectory(prefix="git-loopy-cutover-archive-") as scratch:
        scratch_dir = Path(scratch)
        try:
            source_root = extract_candidate(candidate.as_bound_candidate(), scratch_dir / "src")
        except SmokeCandidateError as exc:
            raise CutoverRehearsalError(f"generated archive failed extraction check: {exc}") from exc
        if (source_root / ".git").exists():
            raise CutoverRehearsalError("generated archive retained .git metadata")
        if (source_root / "git-loopy" / "python" / "git_loopy" / "skill_source.json").exists():
            raise CutoverRehearsalError("generated archive retained retired skill_source.json")
        try:
            verify_source_tree_identity(source_root, version)
        except SourceReleaseError as exc:
            raise CutoverRehearsalError(
                f"generated archive failed source tree identity check: {exc}"
            ) from exc
        try:
            verdict = verify_candidate(source_root, repo_root=source_root)
        except CandidateCheckoutError as exc:
            raise CutoverRehearsalError(
                f"generated archive failed Skill candidate check: {exc}"
            ) from exc
        if not verdict.passed:
            joined = "; ".join(str(b) for b in verdict.breaches)
            raise CutoverRehearsalError(
                f"generated archive failed Skill candidate check: {joined}"
            )
        try:
            stage_catalog_snapshot(
                source_root,
                scratch_dir / "snapshot",
                python_project_dir=source_root / "git-loopy" / "python",
            )
        except CatalogSnapshotError as exc:
            raise CutoverRehearsalError(
                f"generated archive cannot stage a Catalog snapshot: {exc}"
            ) from exc

    return candidate


def confirm_cutover_rehearsal_evidence(
    evidence: Mapping[str, Any],
    *,
    expected_commit: str | None = None,
    expected_tree: str | None = None,
    expected_source_commit: str | None = None,
    expected_destination_commit: str | None = None,
) -> CutoverCandidate:
    """Confirm unedited, passed, non-publishable rehearsal evidence against its on-disk archive."""
    if evidence.get("schema") != REHEARSAL_EVIDENCE_SCHEMA:
        raise CutoverRehearsalError("this is not cutover rehearsal evidence")
    if evidence.get("publishable") is not False:
        raise CutoverRehearsalError(
            "cutover rehearsal evidence must explicitly declare publishable=false"
        )
    if evidence.get("evidence_digest") != _evidence_digest(evidence):
        raise CutoverRehearsalError("cutover rehearsal evidence was modified after recording")
    if evidence.get("verdict") != PASSED:
        raise CutoverRehearsalError(
            f"cutover rehearsal did not pass: {evidence.get('verdict')!r}"
        )

    cand_raw = evidence.get("candidate")
    if not isinstance(cand_raw, Mapping) or cand_raw.get("publishable") is not False:
        raise CutoverRehearsalError("cutover rehearsal candidate metadata is invalid")
    try:
        candidate = CutoverCandidate(
            commit=str(cand_raw["commit"]),
            tree=str(cand_raw["tree"]),
            version=str(cand_raw["version"]),
            archive_path=Path(str(cand_raw["archive_path"])),
            archive_digest=str(cand_raw["archive_digest"]),
            source_commit=str(cand_raw["source_commit"]),
            destination_commit=str(cand_raw["destination_commit"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise CutoverRehearsalError(f"cutover rehearsal candidate metadata is incomplete: {exc}") from exc

    if candidate.candidate_proof != cand_raw.get("candidate_proof"):
        raise CutoverRehearsalError(
            "cutover rehearsal candidate_proof does not match its bound fields"
        )
    if expected_commit is not None and candidate.commit != expected_commit:
        raise CutoverRehearsalError(
            f"cutover rehearsal evidence proves commit {candidate.commit}, "
            f"not current candidate {expected_commit} (stale proof)"
        )
    if expected_tree is not None and candidate.tree != expected_tree:
        raise CutoverRehearsalError(
            f"cutover rehearsal evidence proves tree {candidate.tree}, "
            f"not current tree {expected_tree} (stale proof)"
        )
    if expected_source_commit is not None and candidate.source_commit != expected_source_commit:
        raise CutoverRehearsalError(
            f"cutover rehearsal evidence recorded source tip {candidate.source_commit}, "
            f"not published source tip {expected_source_commit} (moved tip invalidates proof)"
        )
    if (
        expected_destination_commit is not None
        and candidate.destination_commit != expected_destination_commit
    ):
        raise CutoverRehearsalError(
            f"cutover rehearsal evidence recorded destination tip {candidate.destination_commit}, "
            f"not published destination tip {expected_destination_commit} (moved tip invalidates proof)"
        )

    try:
        actual_digest = hashlib.sha256(candidate.archive_path.read_bytes()).hexdigest()
    except OSError as exc:
        raise CutoverRehearsalError(
            f"cannot read rehearsed archive {candidate.archive_path}: {exc}"
        ) from exc
    if actual_digest != candidate.archive_digest:
        raise CutoverRehearsalError(
            f"archive {candidate.archive_path} has digest {actual_digest}, "
            f"not rehearsed digest {candidate.archive_digest}"
        )

    snap = evidence.get("catalog_snapshot")
    if not isinstance(snap, Mapping):
        raise CutoverRehearsalError("cutover rehearsal evidence lacks catalog_snapshot")
    expected_snap = release_installation._expected_snapshot_identity_from_bound_candidate(
        candidate.as_bound_candidate()
    )
    if dict(snap) != expected_snap or snap.get("revision") != format_snapshot_identity(
        candidate.version, str(snap.get("snapshot_sha256", ""))
    ):
        raise CutoverRehearsalError(
            "cutover rehearsal catalog_snapshot does not match the bound archive"
        )

    observations = evidence.get("observations")
    if not isinstance(observations, list) or len(observations) != len(
        release_installation.REQUIRED_OBSERVATIONS
    ):
        raise CutoverRehearsalError("cutover rehearsal lacks required observations")
    seen_names: list[str] = []
    for item in observations:
        if (
            not isinstance(item, Mapping)
            or set(item.keys()) - {"name", "status", "detail", "host"}
            or item.get("host") is not None
            or item.get("status") != OBSERVED
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("detail"), str)
            or not item.get("detail")
        ):
            raise CutoverRehearsalError("cutover rehearsal observation entry is invalid")
        seen_names.append(str(item["name"]))
    if tuple(seen_names) != release_installation.REQUIRED_OBSERVATIONS:
        raise CutoverRehearsalError("cutover rehearsal observations do not match REQUIRED_OBSERVATIONS")
    if evidence.get("residue") != []:
        raise CutoverRehearsalError("cutover rehearsal left workspace residue")
    return candidate


def run_cutover_rehearsal(
    repository_root: Path,
    *,
    archive_output: Path,
    workspace: Path,
    evidence_output: Path,
    expected_head: str | None = None,
    expected_tree: str | None = None,
    installer: CandidateInstaller | None = None,
) -> tuple[int, dict[str, Any]]:
    """Generate exact HEAD archive and run all ten `release_installation` observations."""
    workspace = Path(workspace).resolve()
    output = Path(evidence_output).resolve()
    archive_path = Path(archive_output).resolve()
    if output.is_relative_to(workspace) or archive_path.is_relative_to(workspace):
        raise CutoverRehearsalError(
            "archive-output and evidence-output must be outside the private workspace"
        )
    if workspace.exists():
        raise CutoverRehearsalError(f"the private workspace already exists: {workspace}")

    candidate = prepare_cutover_archive(
        repository_root,
        archive_output=archive_path,
        expected_head=expected_head,
        expected_tree=expected_tree,
    )
    observations: list[Observation] = []
    diagnostics: list[str] = []
    residue: list[str] = []
    snapshot_identity: dict[str, object] | None = None
    status = INCONCLUSIVE
    current = "clean-install"
    owned = False
    chosen_installer = installer if installer is not None else UvToolInstaller()

    try:
        with release_installation._interruptions_block():
            workspace.mkdir(parents=True)
            owned = True
            installed = release_installation.install_candidate(
                candidate.as_bound_candidate(),
                workspace=workspace,
                installer=chosen_installer,
                ambient=os.environ,
            )
            (
                installed,
                expected_snapshot,
                git_guard_log,
            ) = release_installation._prepare_post_build_environment(
                installed, workspace, expected_version=candidate.version
            )
            snapshot_identity = {
                "source": SNAPSHOT_SOURCE_ID,
                "revision": expected_snapshot.revision,
                "release_version": expected_snapshot.release_version,
                "snapshot_sha256": expected_snapshot.snapshot_sha256,
                "skills_sha256": expected_snapshot.skills_sha256,
                "profiles_sha256": expected_snapshot.profiles_sha256,
                "license_sha256": expected_snapshot.license_sha256,
            }
            observations.append(
                Observation(
                    current,
                    OBSERVED,
                    f"{installed.detail}; build tree removed; post-removal --version verified; catalog fetches denied",
                )
            )
            steps = (
                ("command-inventory", lambda: release_installation._inventory(installed)),
                ("init-cancelled", lambda: release_installation._cancelled(installed, workspace)),
                (
                    "init-saved",
                    lambda: release_installation._saved(
                        installed, expected_snapshot, git_guard_log
                    ),
                ),
                (
                    "refresh-unchanged",
                    lambda: release_installation._refresh_unchanged(
                        installed, workspace, expected_snapshot, git_guard_log
                    ),
                ),
                (
                    "legacy-upgrade",
                    lambda: release_installation._legacy_upgrade(
                        installed, workspace, expected_snapshot, git_guard_log
                    ),
                ),
                (
                    "inspection-readonly",
                    lambda: release_installation._inspection_readonly(
                        installed, workspace, expected_snapshot, git_guard_log
                    ),
                ),
                (
                    "update-and-repair",
                    lambda: release_installation._update_and_repair(
                        installed, workspace, expected_snapshot, git_guard_log
                    ),
                ),
                (
                    "planner-and-preflight",
                    lambda: release_installation._planner_and_preflight(
                        installed, workspace, expected_snapshot, git_guard_log
                    ),
                ),
                (
                    "refusals-and-recovery",
                    lambda: release_installation._refusals_and_recovery(
                        installed, workspace, expected_snapshot, git_guard_log
                    ),
                ),
            )
            for step_name, run_step in steps:
                current = step_name
                observations.append(run_step())
    except release_installation._ObservationFailed as exc:
        status = FAILED
        observations.append(Observation(current, FAILED, str(exc)))
    except release_installation.SmokeBlocked as exc:
        status = BLOCKED
        observations.append(Observation(current, BLOCKED, str(exc)))
    except release_installation.CandidateInstallationError as exc:
        status = (
            BLOCKED
            if (
                isinstance(exc.__cause__, subprocess.TimeoutExpired)
                or release_installation._service_unavailable(str(exc))
            )
            else FAILED
        )
        observations.append(Observation(current, status, str(exc)))
    except SmokeCandidateError as exc:
        status = FAILED
        observations.append(Observation(current, FAILED, str(exc)))
    except subprocess.TimeoutExpired as exc:
        status = FAILED if current == "clean-install" else BLOCKED
        observations.append(Observation(current, status, f"command timed out: {exc}"))
    except Exception as exc:
        status = FAILED
        observations.append(Observation(current, FAILED, f"{type(exc).__name__}: {exc}"))
    finally:
        if owned:
            try:
                release_installation._reclaim_workspace(workspace)
            except OSError as exc:
                status = BLOCKED
                residue.append(str(workspace))
                diagnostics.append(f"could not reclaim the private workspace: {exc}")

    if any(item.status == FAILED for item in observations):
        status = FAILED
    elif any(item.status == BLOCKED for item in observations):
        status = BLOCKED
    elif status != BLOCKED:
        status = (
            PASSED
            if (
                len(observations) == len(release_installation.REQUIRED_OBSERVATIONS)
                and all(item.status == OBSERVED for item in observations)
            )
            else INCONCLUSIVE
        )

    evidence: dict[str, Any] = {
        "schema": REHEARSAL_EVIDENCE_SCHEMA,
        "publishable": False,
        "verdict": status,
        "candidate": candidate.payload(),
        "catalog_snapshot": snapshot_identity,
        "observations": [item.payload() for item in observations],
        "residue": residue,
        "diagnostics": diagnostics,
    }
    evidence["evidence_digest"] = _evidence_digest(evidence)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return EXIT_CODES[status], evidence


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="subcommand", required=True)

    prove = sub.add_parser(
        "prove",
        help="Generate exact clean-HEAD archive and run the 10 installed observations (non-publishable).",
    )
    prove.add_argument("--repository-root", type=Path, default=Path.cwd())
    prove.add_argument("--archive-output", type=Path, required=True)
    prove.add_argument("--workspace", type=Path, required=True)
    prove.add_argument("--evidence-output", type=Path, required=True)
    prove.add_argument("--expected-head", help="optional 40-char SHA guard")
    prove.add_argument("--expected-tree", help="optional 40-char tree SHA guard")

    confirm = sub.add_parser(
        "confirm",
        help="Confirm non-publishable cutover rehearsal evidence against its archive and expected commit.",
    )
    confirm.add_argument("--evidence", type=Path, required=True)
    confirm.add_argument("--expected-head", help="optional 40-char SHA guard")
    confirm.add_argument("--expected-tree", help="optional 40-char tree SHA guard")
    confirm.add_argument("--expected-source-commit", help="optional 40-char source SHA guard")
    confirm.add_argument(
        "--expected-destination-commit", help="optional 40-char destination SHA guard"
    )

    check = sub.add_parser(
        "check",
        help="Repeatable read-only final comparison against published Skills and destination main tips.",
    )
    check.add_argument("--repository-root", type=Path, default=Path.cwd())
    check.add_argument(
        "--source-remote",
        default="https://github.com/bradcstevens/git-loopy-skills.git",
        help="Git URL or local repository path for published Skills main (read-only ls-remote)",
    )
    check.add_argument(
        "--destination-remote",
        default="https://github.com/bradcstevens/git-loopy.git",
        help="Git URL or local repository path for published destination main (read-only ls-remote)",
    )
    check.add_argument("--published-source-tip", help="explicit 40-char published source SHA")
    check.add_argument(
        "--published-destination-tip", help="explicit 40-char published destination SHA"
    )
    check.add_argument("--expected-head", help="optional 40-char candidate HEAD SHA")
    check.add_argument("--expected-tree", help="optional 40-char candidate tree SHA")
    check.add_argument(
        "--rehearsal-evidence",
        type=Path,
        help="optional cutover-rehearsal evidence JSON that must bind this exact HEAD and tips",
    )
    check.add_argument(
        "--allow-closing-issue",
        type=int,
        action="append",
        default=[],
        help="explicitly permitted destination issue number in own branch closing keywords",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.subcommand == "prove":
            code, evidence = run_cutover_rehearsal(
                args.repository_root,
                archive_output=args.archive_output,
                workspace=args.workspace,
                evidence_output=args.evidence_output,
                expected_head=args.expected_head,
                expected_tree=args.expected_tree,
            )
            stream = sys.stdout if code == 0 else sys.stderr
            print(f"Cutover rehearsal (publishable=false): {evidence['verdict']}", file=stream)
            for item in evidence["observations"]:
                print(f"  {item['name']}: {item['status']}: {item['detail']}", file=stream)
            for diag in evidence["diagnostics"]:
                print(f"  {diag}", file=stream)
            return code

        if args.subcommand == "confirm":
            evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
            candidate = confirm_cutover_rehearsal_evidence(
                evidence,
                expected_commit=args.expected_head,
                expected_tree=args.expected_tree,
                expected_source_commit=args.expected_source_commit,
                expected_destination_commit=args.expected_destination_commit,
            )
            print(json.dumps(candidate.payload(), sort_keys=True))
            return 0

        if args.subcommand == "check":
            src_tip = args.published_source_tip or _read_published_tip(args.source_remote)
            dst_tip = args.published_destination_tip or _read_published_tip(
                args.destination_remote
            )
            report = verify_cutover_state(
                args.repository_root,
                published_source_tip=src_tip,
                published_destination_tip=dst_tip,
                expected_head=args.expected_head,
                expected_tree=args.expected_tree,
                rehearsal_evidence_path=args.rehearsal_evidence,
                allowed_closing_issues=frozenset(args.allow_closing_issue),
            )
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0
    except (CutoverRehearsalError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"cutover check failed: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
