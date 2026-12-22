"""Cutover rehearsal and final pre-merge check for the Skills project (#1084).

Provides two separate, non-publishing boundaries for #1068's single
history-preserving pull request (ADR-0109):

1. ``prove`` / ``confirm``: generate the exact clean-HEAD source archive via
   :func:`git_loopy.source_release.write_source_archive` without editing
   ``VERSION``, faking an annotated Release tag, or fabricating a Promotion's
   ``VerifiedPublicationInput``, then run all ten real installed-archive
   observations via :func:`git_loopy.release_installation.execute_bound_installation_observations`
   after build-tree removal and with catalog fetches denied. The resulting
   ``git-loopy.cutover-rehearsal/1`` evidence is explicitly ``publishable:
   False`` and rejected by both :func:`confirm_installation_evidence` and
   :func:`confirm_smoke_evidence`.

2. ``check``: repeatable, strictly read-only final comparison against the
   published ``bradcstevens/git-loopy-skills`` and ``bradcstevens/git-loopy``
   ``refs/heads/main`` tips, every paginated open destination issue number, and
   bound rehearsal evidence immediately before merge (including after #1085
   Acceptance commits). ``status == "ready"`` is emitted ONLY when live tip
   checks, full paginated open destination issue checks (or an explicitly
   supplied fresh open-issue file), and bound ``rehearsal-evidence`` all pass.
   An explicit ``--preview-offline`` run reports ``status == "offline_preview"``
   and ``ready_to_merge == False``.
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

from git_loopy.catalog_snapshot import (
    CatalogSnapshotError,
    stage_catalog_snapshot,
)
from git_loopy.release_installation import (
    InstallationEvidenceError,
    compute_evidence_digest,
    execute_bound_installation_observations,
    validate_bound_observations_and_snapshot,
)
from git_loopy.release_smoke import (
    EXIT_CODES,
    PASSED,
    BoundCandidate,
    CandidateInstaller,
    SmokeCandidateError,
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

DEFAULT_SOURCE_REMOTE = "https://github.com/bradcstevens/git-loopy-skills.git"
DEFAULT_DESTINATION_REMOTE = "https://github.com/bradcstevens/git-loopy.git"
DEFAULT_DESTINATION_REPO = "bradcstevens/git-loopy"

_HEX_SHA = re.compile(r"^[0-9a-f]{40}$")
_REPO_SLUG = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_CLOSING_KEYWORD = re.compile(
    r"\b(?:close|closes|closed|fix|fixes|fixed|resolve|resolves|resolved)"
    r"(?:\s*:\s*|\s+)(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#(\d+)\b",
    re.IGNORECASE,
)

_evidence_digest = compute_evidence_digest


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


def _is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    return (
        _git_run(repo, "merge-base", "--is-ancestor", ancestor, descendant).returncode
        == 0
    )


def _require_reachable_ancestor(
    repo: Path, *, head: str, sha: str, label: str
) -> None:
    if not _HEX_SHA.fullmatch(sha):
        raise CutoverRehearsalError(
            f"{label} must be a 40-char lowercase SHA, got {sha!r}"
        )
    probe = _git_run(repo, "rev-parse", "--verify", f"{sha}^{{commit}}")
    if probe.returncode != 0 or probe.stdout.strip() != sha:
        raise CutoverRehearsalError(
            f"{label} {sha} is absent from repository history at {head} "
            "(snapshot, squashed or rebased imports are refused)"
        )
    if not _is_ancestor(repo, sha, head):
        raise CutoverRehearsalError(
            f"{label} {sha} is not an ancestor of candidate {head} "
            "(moved tip, squash or lost ancestry stops landing)"
        )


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


def _verify_merge_ancestry(
    repo: Path,
    *,
    head: str,
    provenance: Mapping[str, Any],
) -> dict[str, object]:
    """Verify exact initial two-parent import merge, reconciliation merges, and current tips.

    - Requires the exact initial two-parent merge whose parents are ``(destination_base_commit,
      source_commit)`` (or finds the earliest chronological two-parent merge joining them,
      never the latest tip merge!).
    - Validates every recorded entry in ``reconciliation_merges`` (supporting two or more
      reconciliations as well as subsequent destination-only or source-only advances, so
      either side may advance last without assuming order).
    - Requires both ``current_destination_commit`` and ``current_source_commit`` to be
      reachable ancestors of ``head`` joined by two-parent merge history.
    """
    initial_dest = str(provenance.get("destination_base_commit") or "")
    initial_src = str(provenance.get("source_commit") or "")
    current_dest = str(provenance.get("current_destination_commit") or initial_dest)
    current_src = str(provenance.get("current_source_commit") or initial_src)

    _require_reachable_ancestor(
        repo, head=head, sha=initial_dest, label="initial destination base"
    )
    _require_reachable_ancestor(
        repo, head=head, sha=initial_src, label="initial source commit"
    )
    _require_reachable_ancestor(
        repo, head=head, sha=current_dest, label="current destination tip"
    )
    _require_reachable_ancestor(
        repo, head=head, sha=current_src, label="current source tip"
    )

    # Walk merges oldest-first (`--reverse`) so `initial_import_merge` resolves the actual
    # first two-parent import merge (`93a11f6a...`), never a later tip reconciliation merge!
    merges_oldest_first = [
        line.split()
        for line in _git_text(
            repo, "rev-list", "--reverse", "--merges", "--parents", head
        ).splitlines()
        if line.strip()
    ]

    exact_initial = [
        parts[0]
        for parts in merges_oldest_first
        if len(parts) == 3 and parts[1] == initial_dest and parts[2] == initial_src
    ]
    if exact_initial:
        initial_import_merge = exact_initial[0]
    else:
        joining_initial = [
            parts[0]
            for parts in merges_oldest_first
            if len(parts) >= 3
            and _is_ancestor(repo, initial_dest, parts[1])
            and any(_is_ancestor(repo, initial_src, p) for p in parts[2:])
        ]
        if not joining_initial:
            raise CutoverRehearsalError(
                f"candidate {head} lacks a two-parent merge joining initial destination "
                f"base {initial_dest} and initial source {initial_src}"
            )
        initial_import_merge = joining_initial[0]

    # Verify every recorded reconciliation merge entry (supports destination+source pairs,
    # destination-only advances, or source-only advances in any order).
    verified_reconciliations: list[dict[str, str]] = []
    merge_commits_to_audit: list[str] = [initial_import_merge]
    raw_reconciliations = provenance.get("reconciliation_merges") or ()
    if not isinstance(raw_reconciliations, Sequence) or isinstance(
        raw_reconciliations, (str, bytes)
    ):
        raise CutoverRehearsalError("reconciliation_merges must be a JSON array")

    for index, rec in enumerate(raw_reconciliations):
        if not isinstance(rec, Mapping):
            raise CutoverRehearsalError(
                f"reconciliation_merges[{index}] must be a JSON object"
            )
        verified_entry: dict[str, str] = {}
        has_side = False
        for merge_key, parents_key, side_label in (
            ("destination_merge_commit", "destination_parents", "destination"),
            ("source_merge_commit", "source_parents", "source"),
        ):
            msha = rec.get(merge_key)
            if msha is None:
                continue
            has_side = True
            msha_str = str(msha)
            _require_reachable_ancestor(
                repo,
                head=head,
                sha=msha_str,
                label=f"reconciliation_merges[{index}].{merge_key}",
            )
            expected_parents = rec.get(parents_key)
            if (
                not isinstance(expected_parents, list)
                or len(expected_parents) < 2
                or not all(
                    isinstance(p, str) and _HEX_SHA.fullmatch(p)
                    for p in expected_parents
                )
            ):
                raise CutoverRehearsalError(
                    f"reconciliation_merges[{index}].{parents_key} must list >=2 40-char parent SHAs"
                )
            actual_parents = _git_text(
                repo, "show", "-s", "--format=%P", msha_str
            ).split()
            if actual_parents != expected_parents:
                raise CutoverRehearsalError(
                    f"reconciliation_merges[{index}].{merge_key} ({side_label}) has parents "
                    f"{actual_parents!r}, expected {expected_parents!r}"
                )
            verified_entry[merge_key] = msha_str
            merge_commits_to_audit.append(msha_str)

        if not has_side:
            raise CutoverRehearsalError(
                f"reconciliation_merges[{index}] must record destination_merge_commit and/or source_merge_commit"
            )
        for delta_sha in rec.get("source_delta_commits", ()):
            _require_reachable_ancestor(
                repo,
                head=head,
                sha=str(delta_sha),
                label=f"reconciliation_merges[{index}].source_delta_commits",
            )
        verified_reconciliations.append(verified_entry)

    # Find the earliest merge joining BOTH `current_dest` and `current_src` regardless of
    # which side advanced last (`(dest_branch, src_branch)` OR `(merged_src_branch, newer_dest)`).
    joining_current = [
        parts[0]
        for parts in merges_oldest_first
        if len(parts) >= 3
        and (
            (
                _is_ancestor(repo, current_dest, parts[1])
                and any(_is_ancestor(repo, current_src, p) for p in parts[2:])
            )
            or (
                _is_ancestor(repo, current_src, parts[1])
                and any(_is_ancestor(repo, current_dest, p) for p in parts[2:])
            )
        )
    ]
    if not joining_current:
        raise CutoverRehearsalError(
            f"candidate {head} lacks a history-preserving two-parent merge joining "
            f"current destination tip {current_dest} and current source tip {current_src}"
        )

    latest_dest_merge = (
        initial_import_merge
        if current_dest == initial_dest
        else next(
            (
                parts[0]
                for parts in merges_oldest_first
                if len(parts) >= 3
                and any(_is_ancestor(repo, current_dest, p) for p in parts[2:])
            ),
            joining_current[0],
        )
    )
    latest_src_merge = (
        initial_import_merge
        if current_src == initial_src
        else next(
            (
                parts[0]
                for parts in merges_oldest_first
                if len(parts) >= 3
                and any(_is_ancestor(repo, current_src, p) for p in parts[2:])
            ),
            joining_current[0],
        )
    )

    return {
        "initial_import_merge": initial_import_merge,
        "current_tips_merge": joining_current[0],
        "latest_destination_merge": latest_dest_merge,
        "latest_source_merge": latest_src_merge,
        "reconciliation_merges": verified_reconciliations,
        "merge_commits_to_audit": tuple(dict.fromkeys(merge_commits_to_audit)),
    }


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


def read_open_destination_issue_numbers(
    destination_repository: str = DEFAULT_DESTINATION_REPO,
    *,
    former_source_repository: str = "bradcstevens/git-loopy-skills",
) -> frozenset[int]:
    """Read every open issue number in `destination_repository` via paginated read-only `gh api`.

    Strictly read-only (`GET repos/<owner>/<repo>/issues?state=open&per_page=100`
    with `--paginate --slurp`), excludes pull requests the REST issues endpoint
    mixes in, and refuses to query `former_source_repository`.
    """
    target = destination_repository.strip()
    if not _REPO_SLUG.fullmatch(target):
        raise CutoverRehearsalError(
            f"destination repository must be owner/repo, got {destination_repository!r}"
        )
    if target.lower() == former_source_repository.strip().lower():
        raise CutoverRehearsalError(
            f"refusing to query former Skills repository {target}; only destination issues are checked"
        )
    query = f"repos/{target}/issues?state=open&per_page=100"
    try:
        res = subprocess.run(
            ["gh", "api", query, "--paginate", "--slurp"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
            env={
                **os.environ,
                "GH_PROMPT_DISABLED": "1",
            },
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CutoverRehearsalError(
            f"cannot query paginated open destination issues for {target}: {exc}"
        ) from exc
    if res.returncode != 0:
        raise CutoverRehearsalError(
            f"paginated open destination issue read failed for {target}: "
            f"{res.stderr.strip() or f'exit {res.returncode}'}"
        )
    try:
        pages = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise CutoverRehearsalError(
            f"malformed JSON from gh api {query}: {exc}"
        ) from exc
    if not isinstance(pages, list):
        raise CutoverRehearsalError(
            f"expected paginated list of pages from gh api {query}, got {type(pages).__name__}"
        )
    numbers: set[int] = set()
    for page in pages:
        if not isinstance(page, list):
            raise CutoverRehearsalError(
                f"expected list page from gh api {query}, got {type(page).__name__}"
            )
        for item in page:
            if not isinstance(item, dict) or not isinstance(item.get("number"), int):
                raise CutoverRehearsalError(
                    f"malformed issue entry from gh api {query}: {item!r}"
                )
            if "pull_request" in item:
                continue
            numbers.add(int(item["number"]))
    return frozenset(numbers)


def read_open_issue_numbers_file(path: Path) -> frozenset[int]:
    """Read an explicit JSON array or newline-delimited file of open destination issue numbers."""
    raw = Path(path).read_text(encoding="utf-8").strip()
    if not raw:
        return frozenset()
    if raw.startswith("["):
        parsed = json.loads(raw)
        if not isinstance(parsed, list) or not all(
            isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in parsed
        ):
            raise CutoverRehearsalError(
                f"{path} must contain a JSON array of positive integer issue numbers"
            )
        return frozenset(parsed)
    nums: set[int] = set()
    for line in raw.splitlines():
        token = line.strip()
        if not token:
            continue
        if not token.isdigit() or int(token) <= 0:
            raise CutoverRehearsalError(
                f"invalid issue number {token!r} in {path}"
            )
        nums.add(int(token))
    return frozenset(nums)


def _audit_closing_references(
    repo: Path,
    *,
    head: str,
    provenance: Mapping[str, Any],
    merge_commits_to_audit: Sequence[str],
    allowed_closing_issues: frozenset[int] = frozenset(),
    open_destination_issues: frozenset[int] | None = None,
    open_issues_source: str = "unchecked",
) -> dict[str, object]:
    dest_repo = str(provenance.get("destination_repository", DEFAULT_DESTINATION_REPO)).lower()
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
    for msha in merge_commits_to_audit:
        msg = _git_text(repo, "log", "-1", "--format=%B", msha)
        found = _CLOSING_KEYWORD.search(msg)
        if found is not None:
            raise CutoverRehearsalError(
                f"merge commit {msha} carries closing instruction {found.group(0)!r}"
            )

    # 3. Audit historical closing keywords across all reachable source commits against provenance
    #    and destination open issues.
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

    if open_destination_issues is None:
        return {
            "source_commits_scanned": len(src_entries),
            "closing_keyword_occurrences": occurrences,
            "distinct_bare_targets": len(bare_targets),
            "open_destination_issues_checked": None,
            "open_destination_issues_source": "unchecked",
            "open_destination_collisions": None,
            "own_closing_references": 0,
        }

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
        "open_destination_issues_checked": len(open_destination_issues),
        "open_destination_issues_source": open_issues_source,
        "open_destination_collisions": [],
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
    open_issues_source: str = "supplied",
    live_tips_verified: bool = False,
    allow_offline_preview: bool = False,
) -> dict[str, object]:
    """Read-only verification of HEAD, provenance, ancestry, tips, closing refs and proof.

    Emits ``status == "ready"`` and ``ready_to_merge == True`` ONLY when
    ``rehearsal_evidence_path`` is confirmed, ``open_destination_issues`` was
    checked, and ``live_tips_verified`` is ``True`` (never on ``allow_offline_preview``).
    """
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

    recorded_source = str(
        provenance.get("current_source_commit") or provenance.get("source_commit") or ""
    )
    recorded_dest = str(
        provenance.get("current_destination_commit")
        or provenance.get("destination_base_commit")
        or ""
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

    ancestry = _verify_merge_ancestry(repo, head=head, provenance=provenance)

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

    if not allow_offline_preview:
        if rehearsal_evidence_path is None:
            raise CutoverRehearsalError(
                "final readiness check requires --rehearsal-evidence bound to this exact HEAD "
                "(pass --preview-offline only for a non-ready offline preview)"
            )
        if open_destination_issues is None:
            raise CutoverRehearsalError(
                "final readiness check requires paginated destination open-issue verification "
                "(live gh api or explicit --open-destination-issues-file)"
            )
        if not live_tips_verified:
            raise CutoverRehearsalError(
                "final readiness check requires live remote tip reads via git ls-remote "
                "(pass --preview-offline when supplying static tip SHAs offline)"
            )

    closing_report = _audit_closing_references(
        repo,
        head=head,
        provenance=provenance,
        merge_commits_to_audit=ancestry["merge_commits_to_audit"],  # type: ignore[arg-type]
        allowed_closing_issues=allowed_closing_issues,
        open_destination_issues=open_destination_issues,
        open_issues_source=open_issues_source if open_destination_issues is not None else "unchecked",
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

    is_ready = (
        not allow_offline_preview
        and live_tips_verified
        and rehearsal_summary is not None
        and open_destination_issues is not None
    )
    return {
        "status": "ready" if is_ready else "offline_preview",
        "ready_to_merge": is_ready,
        "live_tips_verified": live_tips_verified,
        "publishable_release": False,
        "merge_strategy_required": "merge-commit-only (--merge; never --squash or --rebase)",
        "head": head,
        "tree": tree,
        "version": committed_version,
        "published_source_tip": published_source_tip,
        "published_destination_tip": published_destination_tip,
        "initial_import_merge": ancestry["initial_import_merge"],
        "current_tips_merge": ancestry["current_tips_merge"],
        "latest_destination_merge": ancestry["latest_destination_merge"],
        "latest_source_merge": ancestry["latest_source_merge"],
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
    recorded_source = str(
        provenance.get("current_source_commit") or provenance["source_commit"]
    )
    recorded_dest = str(
        provenance.get("current_destination_commit")
        or provenance["destination_base_commit"]
    )
    _verify_merge_ancestry(repo, head=head, provenance=provenance)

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
    """Confirm unedited, passed, non-publishable rehearsal evidence via shared observation validation."""
    if evidence.get("schema") != REHEARSAL_EVIDENCE_SCHEMA:
        raise CutoverRehearsalError("this is not cutover rehearsal evidence")
    if evidence.get("publishable") is not False:
        raise CutoverRehearsalError(
            "cutover rehearsal evidence must explicitly declare publishable=false"
        )
    if evidence.get("evidence_digest") != compute_evidence_digest(evidence):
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
        raise CutoverRehearsalError(
            f"cutover rehearsal candidate metadata is incomplete: {exc}"
        ) from exc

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

    try:
        validate_bound_observations_and_snapshot(
            evidence,
            candidate.as_bound_candidate(),
            label="cutover rehearsal",
        )
    except InstallationEvidenceError as exc:
        raise CutoverRehearsalError(str(exc)) from exc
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
    """Generate exact HEAD archive and delegate all ten observations to `release_installation`."""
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
    run_res = execute_bound_installation_observations(
        lambda: (candidate.as_bound_candidate(), candidate.payload()),
        workspace=workspace,
        protected_outputs=(output, archive_path),
        installer=installer,
        initial_identity=candidate.payload(),
    )

    evidence: dict[str, Any] = {
        "schema": REHEARSAL_EVIDENCE_SCHEMA,
        "publishable": False,
        "verdict": run_res.verdict,
        "candidate": run_res.candidate_identity,
        "catalog_snapshot": run_res.catalog_snapshot,
        "observations": [item.payload() for item in run_res.observations],
        "residue": list(run_res.residue),
        "diagnostics": list(run_res.diagnostics),
    }
    evidence["evidence_digest"] = compute_evidence_digest(evidence)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return EXIT_CODES[run_res.verdict], evidence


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
        help="Repeatable read-only final comparison against published tips, open destination issues, and proof.",
    )
    check.add_argument("--repository-root", type=Path, default=Path.cwd())
    check.add_argument(
        "--source-remote",
        default=DEFAULT_SOURCE_REMOTE,
        help="Git URL or local repository path for published Skills main (read-only ls-remote)",
    )
    check.add_argument(
        "--destination-remote",
        default=DEFAULT_DESTINATION_REMOTE,
        help="Git URL or local repository path for published destination main (read-only ls-remote)",
    )
    check.add_argument(
        "--destination-repo",
        default=DEFAULT_DESTINATION_REPO,
        help="GitHub owner/repo for paginated read-only open destination issue check",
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
        help="cutover-rehearsal evidence JSON bound to this exact HEAD and tips (required unless --preview-offline)",
    )
    check.add_argument(
        "--open-destination-issues-file",
        type=Path,
        help="explicit fresh JSON/line list of open destination issue numbers (replaces live gh api query)",
    )
    check.add_argument(
        "--preview-offline",
        action="store_true",
        help="run an offline ancestry/provenance preview (`status: offline_preview`, never `ready`)",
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
            # 1. Validate local preflight requirements BEFORE any remote `git ls-remote` or `gh api`
            #    calls so missing/unreadable rehearsal evidence or static-tip misuse fails immediately
            #    without reaching remote services or requiring GitHub credentials!
            if not args.preview_offline:
                if args.rehearsal_evidence is None:
                    raise CutoverRehearsalError(
                        "final readiness check requires --rehearsal-evidence bound to this exact HEAD "
                        "(pass --preview-offline only for a non-ready offline preview)"
                    )
                if not Path(args.rehearsal_evidence).is_file():
                    raise CutoverRehearsalError(
                        f"cannot read cutover rehearsal evidence {args.rehearsal_evidence}: file does not exist"
                    )
                if args.published_source_tip is not None or args.published_destination_tip is not None:
                    raise CutoverRehearsalError(
                        "final readiness check requires live remote tip reads via git ls-remote "
                        "(pass --preview-offline when supplying static tip SHAs offline)"
                    )
                # Confirm local HEAD/tree/provenance and bound rehearsal evidence against local archive
                # BEFORE touching remote services!
                head_pre, tree_pre = _require_clean_committed_head(
                    args.repository_root,
                    expected_head=args.expected_head,
                    expected_tree=args.expected_tree,
                )
                pre_ev = json.loads(Path(args.rehearsal_evidence).read_text(encoding="utf-8"))
                if not isinstance(pre_ev, dict):
                    raise CutoverRehearsalError("cutover rehearsal evidence is not a JSON object")
                confirm_cutover_rehearsal_evidence(
                    pre_ev,
                    expected_commit=head_pre,
                    expected_tree=tree_pre,
                )
            else:
                # `--preview-offline` MUST NEVER reach remote Git or GitHub services:
                # default unspecified tips to the candidate's committed `import-provenance.json`!
                head_pre, _ = _require_clean_committed_head(
                    args.repository_root,
                    expected_head=args.expected_head,
                    expected_tree=args.expected_tree,
                )
                prov_pre = _load_provenance(Path(args.repository_root).resolve(), head_pre)
                src_tip = args.published_source_tip or str(
                    prov_pre.get("current_source_commit") or prov_pre["source_commit"]
                )
                dst_tip = args.published_destination_tip or str(
                    prov_pre.get("current_destination_commit")
                    or prov_pre["destination_base_commit"]
                )
                open_issues = (
                    read_open_issue_numbers_file(args.open_destination_issues_file)
                    if args.open_destination_issues_file is not None
                    else None
                )
                open_source = (
                    f"file:{Path(args.open_destination_issues_file).resolve().as_posix()}"
                    if args.open_destination_issues_file is not None
                    else "unchecked"
                )
                report = verify_cutover_state(
                    args.repository_root,
                    published_source_tip=src_tip,
                    published_destination_tip=dst_tip,
                    expected_head=args.expected_head,
                    expected_tree=args.expected_tree,
                    rehearsal_evidence_path=args.rehearsal_evidence,
                    allowed_closing_issues=frozenset(args.allow_closing_issue),
                    open_destination_issues=open_issues,
                    open_issues_source=open_source,
                    live_tips_verified=False,
                    allow_offline_preview=True,
                )
                print(json.dumps(report, indent=2, sort_keys=True))
                return 0

            # 2. Live pre-merge check: read published `main` tips via `git ls-remote`, then
            #    paginated open destination issues via `gh api` (or explicit fresh file).
            src_tip = _read_published_tip(args.source_remote)
            dst_tip = _read_published_tip(args.destination_remote)

            if args.open_destination_issues_file is not None:
                open_issues = read_open_issue_numbers_file(args.open_destination_issues_file)
                open_source = f"file:{Path(args.open_destination_issues_file).resolve().as_posix()}"
            else:
                open_issues = read_open_destination_issue_numbers(args.destination_repo)
                open_source = f"gh-api:{args.destination_repo}"

            report = verify_cutover_state(
                args.repository_root,
                published_source_tip=src_tip,
                published_destination_tip=dst_tip,
                expected_head=args.expected_head,
                expected_tree=args.expected_tree,
                rehearsal_evidence_path=args.rehearsal_evidence,
                allowed_closing_issues=frozenset(args.allow_closing_issue),
                open_destination_issues=open_issues,
                open_issues_source=open_source,
                live_tips_verified=True,
                allow_offline_preview=False,
            )
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0
    except (CutoverRehearsalError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"cutover check failed: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
