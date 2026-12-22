"""Verify the history-preserving Skills project import (#1069, ADR-0109)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath

import pytest


PROVENANCE_RELPATH = "docs/skills/import-provenance.json"
_CLOSING_KEYWORD = re.compile(
    r"\b(?:close|closes|closed|fix|fixes|fixed|resolve|resolves|resolved)"
    r"(?:\s*:\s*|\s+)(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#(\d+)\b",
    re.IGNORECASE,
)


def _find_repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        text=True,
    ).stdout


def _git_bytes(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
    ).stdout


def verify_history_preserving_import(
    repo: Path,
    *,
    candidate: str = "HEAD",
    destination_base: str,
    source_commit: str,
) -> tuple[str, tuple[str, ...]]:
    """Prove both original commits are reachable ancestors of a genuine merge."""
    head = _git(repo, "rev-parse", "--verify", f"{candidate}^{{commit}}").strip()
    for label, rev in (("destination base", destination_base), ("source commit", source_commit)):
        if not re.fullmatch(r"[0-9a-f]{40}", rev):
            raise AssertionError(f"{label} must be a 40-char lowercase SHA, got {rev!r}")
        probe = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--verify", f"{rev}^{{commit}}"],
            capture_output=True,
            text=True,
        )
        if probe.returncode != 0:
            raise AssertionError(
                f"{label} {rev} is not an ancestor of candidate {head}: "
                "commit object is absent from repository history "
                "(snapshot, squashed or rebased imports are rejected)"
            )
        resolved = probe.stdout.strip()
        if resolved != rev:
            raise AssertionError(f"{label} resolved to {resolved!r}, expected {rev!r}")
        check = subprocess.run(
            ["git", "-C", str(repo), "merge-base", "--is-ancestor", rev, head],
            capture_output=True,
            text=True,
        )
        if check.returncode != 0:
            raise AssertionError(
                f"{label} {rev} is not an ancestor of candidate {head} "
                "(snapshot, squashed or rebased imports are rejected)"
            )

    merges = [
        line.split()
        for line in _git(repo, "rev-list", "--merges", "--parents", head).splitlines()
        if line.strip()
    ]
    joining = [
        tuple(parts[1:])
        for parts in merges
        if len(parts) >= 3
        and subprocess.run(
            ["git", "-C", str(repo), "merge-base", "--is-ancestor", destination_base, parts[1]],
            capture_output=True,
        ).returncode
        == 0
        and any(
            subprocess.run(
                ["git", "-C", str(repo), "merge-base", "--is-ancestor", source_commit, parent],
                capture_output=True,
            ).returncode
            == 0
            for parent in parts[2:]
        )
    ]
    if not joining:
        raise AssertionError(
            f"candidate {head} lacks a two-parent merge joining destination base "
            f"{destination_base} and published source {source_commit}"
        )
    return head, joining[0]


def _resolve_source_path_in_candidate(src_path: str, provenance: dict) -> str | None:
    reconciled = provenance["reconciled_collisions"]
    if src_path in reconciled["omitted_os_metadata"]:
        return None
    if src_path == reconciled["adopted_dual_mit_notice"]:
        return "LICENSE"
    if src_path in reconciled["merged_paths"]:
        return src_path
    if src_path in reconciled["retained_source_material"]:
        return reconciled["retained_source_material"][src_path]
    if src_path in reconciled["preserved_destination"]:
        return None
    if src_path == ".github/skills/upstream-sync/SKILL.md":
        return "scripts/upstream-sync/skills/upstream-sync/SKILL.archived.md"

    for src_prefix, dst_prefix in provenance["relocated_outside_automatic_discovery"].items():
        if src_prefix.endswith("/"):
            if src_path.startswith(src_prefix):
                return dst_prefix + src_path.removeprefix(src_prefix)
        elif src_path == src_prefix:
            return dst_prefix

    if src_path.startswith("docs/adr/"):
        return "docs/skills/adr/" + src_path.removeprefix("docs/adr/")
    if src_path.startswith("docs/subagents/"):
        return "docs/skills/subagents/" + src_path.removeprefix("docs/subagents/")
    if src_path.startswith("docs/research/"):
        return src_path
    if src_path.startswith("docs/"):
        return "docs/skills/" + src_path.removeprefix("docs/")
    if src_path.startswith(("skills/", "profiles/", "scripts/")):
        return src_path
    raise AssertionError(f"unaccounted source path: {src_path}")


@pytest.fixture(scope="module")
def repo_root() -> Path:
    if shutil.which("git") is None:  # pragma: no cover - git toolchain
        pytest.skip("git is required to inspect import history")
    root = _find_repo_root()
    if root is None:  # pragma: no cover - installed wheel
        pytest.skip("repo root not found (installed-wheel run)")
    return root


@pytest.fixture(scope="module")
def provenance(repo_root: Path) -> dict:
    path = repo_root / PROVENANCE_RELPATH
    assert path.is_file(), f"missing import provenance manifest: {PROVENANCE_RELPATH}"
    return json.loads(path.read_text(encoding="utf-8"))


def _has_full_import_history(repo_root: Path, provenance: dict) -> bool:
    revisions = [
        provenance["destination_base_commit"],
        provenance["source_commit"],
    ]
    for optional_key in ("current_destination_commit", "current_source_commit"):
        if optional_key in provenance:
            revisions.append(provenance[optional_key])
    for rev in revisions:
        probe = subprocess.run(
            ["git", "-C", str(repo_root), "cat-file", "-e", f"{rev}^{{commit}}"],
            capture_output=True,
        )
        if probe.returncode != 0:
            return False
    return True


def test_provenance_records_published_source_tip_and_ancestry(
    repo_root: Path, provenance: dict
) -> None:
    assert provenance["source_repository"] == "bradcstevens/git-loopy-skills"
    assert provenance["source_ref"] == "refs/heads/main"
    assert provenance["source_read_only"] is True
    assert provenance["issues_migrated"] == 0
    assert provenance["proxy_tickets_created"] == 0

    if not _has_full_import_history(repo_root, provenance):  # pragma: no cover - shallow CI clone
        pytest.skip("shallow clone without import parent commits")

    # 1. Preserve proof of the initial two-parent import merge.
    head, initial_parents = verify_history_preserving_import(
        repo_root,
        destination_base=provenance["destination_base_commit"],
        source_commit=provenance["source_commit"],
    )
    assert len(initial_parents) == 2

    initial_source_commits = [
        sha
        for sha in _git(repo_root, "rev-list", provenance["source_commit"]).splitlines()
        if sha
    ]
    assert len(initial_source_commits) == provenance["source_commit_count"]
    head_commits = set(_git(repo_root, "rev-list", head).splitlines())
    assert set(initial_source_commits) <= head_commits

    # 2. Prove the current reconciled destination and source tips are also merged with full history.
    current_dest = provenance["current_destination_commit"]
    current_src = provenance["current_source_commit"]
    _, current_parents = verify_history_preserving_import(
        repo_root,
        destination_base=current_dest,
        source_commit=current_src,
    )
    assert len(current_parents) == 2

    current_source_commits = [
        sha
        for sha in _git(repo_root, "rev-list", current_src).splitlines()
        if sha
    ]
    assert len(current_source_commits) == provenance["current_source_commit_count"]
    assert set(current_source_commits) <= head_commits

    for rec in provenance.get("reconciliation_merges", []):
        for merge_key, parents_key in (
            ("destination_merge_commit", "destination_parents"),
            ("source_merge_commit", "source_parents"),
        ):
            merge_sha = rec[merge_key]
            assert merge_sha in head_commits
            recorded_parents = _git(
                repo_root, "show", "-s", "--format=%P", merge_sha
            ).strip().split()
            assert recorded_parents == rec[parents_key]
        for delta_sha in rec["source_delta_commits"]:
            assert delta_sha in head_commits


def test_import_accounts_for_every_published_file_and_both_mit_notices(
    repo_root: Path, provenance: dict
) -> None:
    tracked = {
        path
        for path in _git(repo_root, "ls-files", "-z").split("\0")
        if path
    }
    layout = provenance["layout"]

    top_skills = sorted(
        {
            PurePosixPath(path).parts[1]
            for path in tracked
            if path.startswith("skills/") and PurePosixPath(path).name == "SKILL.md"
        }
    )
    assert len(top_skills) == layout["top_level_public_skill_count"]
    for nested in layout["nested_public_skill_prompts"]:
        assert nested in tracked

    tracked_profiles = sorted(path for path in tracked if path.startswith("profiles/"))
    assert tracked_profiles == sorted(layout["profiles"])

    assert any(path.startswith("scripts/") for path in tracked)
    assert any(path.startswith("docs/skills/") for path in tracked)
    assert len([p for p in tracked if p.startswith("docs/skills/adr/") and PurePosixPath(p).name != "README.md"]) == 10

    license_bytes = (repo_root / layout["license_path"]).read_bytes()
    assert hashlib.sha256(license_bytes).hexdigest() == layout["license_sha256"]
    license_text = license_bytes.decode("utf-8")
    for required in layout["notices"]:
        assert required in license_text

    if not _has_full_import_history(repo_root, provenance):  # pragma: no cover - shallow CI clone
        return

    src_commit = provenance["source_commit"]
    src_paths = [
        path
        for path in _git(repo_root, "ls-tree", "-r", "--name-only", src_commit).splitlines()
        if path
    ]
    assert len(src_paths) == provenance["source_tree_file_count"]
    for src_path in src_paths:
        dst_path = _resolve_source_path_in_candidate(src_path, provenance)
        if dst_path is None:
            continue
        assert dst_path in tracked, f"{src_path} expected at tracked {dst_path}"
        if dst_path == ".gitignore":
            continue
        if (repo_root / dst_path).read_bytes() == _git_bytes(
            repo_root, "show", f"{src_commit}:{src_path}"
        ):
            continue
        # Later integration tickets under #1068 may intentionally edit imported files;
        # the initial import commit itself must still match the published source blob.
        import_commit = _git(
            repo_root,
            "rev-list",
            "--merges",
            "--ancestry-path",
            f"{src_commit}..HEAD",
        ).splitlines()[-1]
        import_dst_path = (
            "scripts/upstream-sync/skills/upstream-sync/SKILL.md"
            if src_path == ".github/skills/upstream-sync/SKILL.md"
            else dst_path
        )
        assert _git_bytes(
            repo_root, "show", f"{import_commit}:{import_dst_path}"
        ) == _git_bytes(repo_root, "show", f"{src_commit}:{src_path}"), (
            f"{src_path} -> {import_dst_path} did not match published source at import merge {import_commit}"
        )

    # Also verify every file in the current published source tree is accounted for
    # at its combined destination path, including newly added files in the source delta.
    current_src = provenance["current_source_commit"]
    current_src_paths = [
        path
        for path in _git(repo_root, "ls-tree", "-r", "--name-only", current_src).splitlines()
        if path
    ]
    assert len(current_src_paths) == provenance["current_source_tree_file_count"]
    for src_path in current_src_paths:
        dst_path = _resolve_source_path_in_candidate(src_path, provenance)
        if dst_path is None:
            continue
        assert dst_path in tracked, f"current source {src_path} expected at tracked {dst_path}"
    for new_helper in (
        "skills/model-scorecard/scripts/run_default.py",
        "skills/model-routing/scripts/run_default.py",
    ):
        assert new_helper in tracked
        assert (repo_root / new_helper).read_bytes() == _git_bytes(
            repo_root, "show", f"{current_src}:{new_helper}"
        )

    # Confirm ADR-0109 is tracked with its accepted decision body preserved and cutover status updated (#1083).
    assert "docs/adr/0109-git-loopy-owns-the-skills-project.md" in tracked
    adr_109_now = (repo_root / "docs/adr/0109-git-loopy-owns-the-skills-project.md").read_text(encoding="utf-8")
    adr_109_orig = _git_bytes(
        repo_root,
        "show",
        f"{provenance['current_destination_commit']}:docs/adr/0109-git-loopy-owns-the-skills-project.md",
    ).decode("utf-8")
    assert "not yet implemented" not in adr_109_now
    assert "cutover implemented in [#1068]" in adr_109_now
    # Everything from the opening design paragraph onward stays byte-for-byte identical to the published ADR-0109 design.
    anchor = "`bradcstevens/git-loopy` will be the sole place"
    assert adr_109_now[adr_109_now.index(anchor) :] == adr_109_orig[adr_109_orig.index(anchor) :]
    push_skill = (repo_root / "skills/push/SKILL.md").read_text(encoding="utf-8")
    assert "### Cleanup" in push_skill
    assert "Publication alone never grants implicit merge or deletion authority" in push_skill
    assert "Merge only when separately authorized" in push_skill
    assert "Session-owned cleanup only" in push_skill
    assert "merge any PR created from this skill run into the `main` branch" not in push_skill


def test_collisions_preserve_destination_and_keep_imported_automation_inactive(
    repo_root: Path, provenance: dict
) -> None:
    tracked = {
        path
        for path in _git(repo_root, "ls-files", "-z").split("\0")
        if path
    }
    for forbidden_prefix in (
        ".github/agents/",
        ".github/skills/",
        ".github/agent-memory/",
        ".github/agent-prompts/",
    ):
        leaked = sorted(path for path in tracked if path.startswith(forbidden_prefix))
        assert leaked == [], f"imported material leaked into {forbidden_prefix}: {leaked}"
    assert ".github/upstream-sync.json" not in tracked
    for inactive_workflow in (
        ".github/workflows/agent-upstream-sync.yml",
        ".github/workflows/upstream-sync-compat.yml",
        ".github/workflows/validate-skills.yml",
    ):
        assert inactive_workflow not in tracked

    agents_files = sorted(path for path in tracked if path.startswith("agents/"))
    assert agents_files and all(path.endswith(".agent.md") for path in agents_files)
    assert "scripts/upstream-sync/skills/upstream-sync/SKILL.archived.md" in tracked
    assert "scripts/upstream-sync/skills/upstream-sync/SKILL.md" not in tracked

    hook_chain = (repo_root / ".github/hooks/git-loopy-chain.sh").read_text(encoding="utf-8")
    assert 'copilot_skills="${COPILOT_HOME:-$HOME/.copilot}/skills"' in hook_chain
    assert 'checkout_skills="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/skills"' in hook_chain
    assert hook_chain.index("$copilot_skills/setup-git-loopy-skills/scripts/chain.sh") < hook_chain.index(
        "$checkout_skills/setup-git-loopy-skills/scripts/chain.sh"
    )

    if not _has_full_import_history(repo_root, provenance):  # pragma: no cover - shallow CI clone
        return

    base = provenance["destination_base_commit"]
    src_commit = provenance["source_commit"]
    import_commit = _git(
        repo_root,
        "rev-list",
        "--merges",
        "--ancestry-path",
        f"{src_commit}..HEAD",
    ).splitlines()[-1]
    for preserved in provenance["reconciled_collisions"]["preserved_destination"]:
        assert _git_bytes(repo_root, "show", f"{import_commit}:{preserved}") == _git_bytes(
            repo_root, "show", f"{base}:{preserved}"
        ), f"import merge overwrote destination-owned {preserved}"


def test_source_remains_untouched_and_historical_closing_references_are_recorded(
    repo_root: Path, provenance: dict
) -> None:
    remotes = _git(repo_root, "remote", "-v")
    assert "git-loopy-skills" not in remotes, (
        "do not configure a remote capable of pushing to bradcstevens/git-loopy-skills"
    )

    audit = provenance["historical_closing_reference_audit"]
    assert audit["open_destination_targets_among_bare_numbers"] == []

    if not _has_full_import_history(repo_root, provenance):  # pragma: no cover - shallow CI clone
        return

    src_commit = provenance["source_commit"]
    initial_raw_log = _git(repo_root, "log", "--format=%H%x00%B%x1e", src_commit)
    initial_commits = [entry for entry in initial_raw_log.split("\x1e") if entry.strip()]
    assert len(initial_commits) == audit["initial_source_commits_scanned"]

    current_src = provenance["current_source_commit"]
    raw_log = _git(repo_root, "log", "--format=%H%x00%B%x1e", current_src)
    commits = [entry for entry in raw_log.split("\x1e") if entry.strip()]
    assert len(commits) == audit["source_commits_scanned"]

    occurrences = 0
    bare_numbers: set[int] = set()
    for entry in commits:
        _, _, body = entry.strip().partition("\x00")
        for match in _CLOSING_KEYWORD.finditer(body):
            occurrences += 1
            repo_qualifier = match.group(1)
            if not repo_qualifier or repo_qualifier.lower() == "bradcstevens/git-loopy":
                bare_numbers.add(int(match.group(2)))
    assert occurrences == audit["closing_keyword_occurrences"]
    assert sorted(bare_numbers) == audit["distinct_bare_target_numbers"]

    import_commit = _git(
        repo_root,
        "rev-list",
        "--merges",
        "--ancestry-path",
        f"{src_commit}..HEAD",
    ).splitlines()[-1]
    for merge_commit in (
        import_commit,
        *(
            rec[key]
            for rec in provenance.get("reconciliation_merges", [])
            for key in ("destination_merge_commit", "source_merge_commit")
        ),
    ):
        merge_message = _git(repo_root, "log", "-1", "--format=%B", merge_commit)
        assert _CLOSING_KEYWORD.search(merge_message) is None, (
            f"merge commit {merge_commit} must carry no closing instruction"
        )


def _init_disposable_repo(path: Path, files: dict[str, str], message: str) -> str:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.name", "Import Test")
    _git(path, "config", "user.email", "import-test@example.invalid")
    _git(path, "config", "commit.gpgsign", "false")
    for rel, content in files.items():
        full = path / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content, encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", message)
    return _git(path, "rev-parse", "HEAD").strip()


def test_ancestry_check_accepts_two_parent_merge_and_rejects_snapshot_or_squash_imports(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    source_sha = _init_disposable_repo(
        source,
        {
            "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
            "LICENSE": "MIT License\nCopyright (c) 2026 Matt Pocock\n",
        },
        "publish skills",
    )

    # 1. Snapshot-only import (copies files onto destination without source parent) is rejected.
    snapshot_dest = tmp_path / "snapshot-dest"
    snapshot_base = _init_disposable_repo(
        snapshot_dest,
        {"GLOSSARY.md": "# Glossary\n", "docs/adr/0001-init.md": "# ADR\n"},
        "initial destination",
    )
    (snapshot_dest / "skills" / "tdd").mkdir(parents=True)
    (snapshot_dest / "skills" / "tdd" / "SKILL.md").write_text(
        (source / "skills" / "tdd" / "SKILL.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    _git(snapshot_dest, "add", "-A")
    _git(snapshot_dest, "commit", "-q", "-m", "snapshot copy without source ancestry")

    with pytest.raises(AssertionError, match="source commit .* is not an ancestor"):
        verify_history_preserving_import(
            snapshot_dest,
            destination_base=snapshot_base,
            source_commit=source_sha,
        )

    # 2. Squash merge (`git merge --squash`) is also rejected because original commit IDs are lost.
    squash_dest = tmp_path / "squash-dest"
    squash_base = _init_disposable_repo(
        squash_dest,
        {"GLOSSARY.md": "# Glossary\n", "docs/adr/0001-init.md": "# ADR\n"},
        "initial destination",
    )
    _git(squash_dest, "fetch", "--no-tags", str(source), "refs/heads/main")
    _git(squash_dest, "merge", "--squash", "--allow-unrelated-histories", "FETCH_HEAD")
    _git(squash_dest, "commit", "-q", "-m", "squashed import")

    with pytest.raises(AssertionError, match="source commit .* is not an ancestor"):
        verify_history_preserving_import(
            squash_dest,
            destination_base=squash_base,
            source_commit=source_sha,
        )

    # 3. Genuine two-parent history-preserving merge passes with original commit IDs intact.
    merge_dest = tmp_path / "merge-dest"
    merge_base = _init_disposable_repo(
        merge_dest,
        {"GLOSSARY.md": "# Glossary\n", "docs/adr/0001-init.md": "# ADR\n"},
        "initial destination",
    )
    _git(merge_dest, "fetch", "--no-tags", str(source), "refs/heads/main")
    _git(
        merge_dest,
        "merge",
        "--no-ff",
        "--allow-unrelated-histories",
        "-m",
        "chore: import published skills (#1069)",
        "FETCH_HEAD",
    )

    head, parents = verify_history_preserving_import(
        merge_dest,
        destination_base=merge_base,
        source_commit=source_sha,
    )
    assert parents == (merge_base, source_sha)
    assert head != merge_base

    # 4. Subsequent published main movements on both sides fail until merged with two-parent ancestry.
    moved_source = _init_disposable_repo(
        source,
        {"skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Updated skill.\n---\n"},
        "advance published source",
    )
    with pytest.raises(AssertionError, match="source commit .* is not an ancestor"):
        verify_history_preserving_import(
            merge_dest,
            destination_base=merge_base,
            source_commit=moved_source,
        )

    _git(merge_dest, "fetch", "--no-tags", str(source), "refs/heads/main")
    _git(
        merge_dest,
        "merge",
        "--no-ff",
        "-m",
        "chore: reconcile moved source tip (#1069)",
        "FETCH_HEAD",
    )
    reconciled_head, reconciled_parents = verify_history_preserving_import(
        merge_dest,
        destination_base=merge_base,
        source_commit=moved_source,
    )
    assert reconciled_parents == (head, moved_source)
    assert reconciled_head != head
