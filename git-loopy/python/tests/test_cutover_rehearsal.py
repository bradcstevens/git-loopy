"""Tests for the #1084 history-preserving cutover rehearsal and pre-merge check."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from git_loopy import cutover_rehearsal, release_installation, release_smoke
from git_loopy.catalog_snapshot import SNAPSHOT_DIRNAME, stage_catalog_snapshot
from git_loopy.cutover_rehearsal import (
    PROVENANCE_RELPATH,
    REHEARSAL_EVIDENCE_SCHEMA,
    CutoverRehearsalError,
    confirm_cutover_rehearsal_evidence,
    prepare_cutover_archive,
    run_cutover_rehearsal,
    verify_cutover_state,
)
from git_loopy.skill_candidate import verify_candidate
from tests.release_fixtures import REPOSITORY_ROOT


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()


def _has_full_import_history(repo: Path, provenance: dict[str, Any]) -> bool:
    for key in (
        "destination_base_commit",
        "source_commit",
        "current_destination_commit",
        "current_source_commit",
    ):
        sha = provenance.get(key)
        if not sha:
            return False
        res = subprocess.run(
            ["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
        )
        if res.returncode != 0:
            return False
    return True


def _build_disposable_cutover_fixture(root: Path) -> dict[str, Any]:
    """Create disposable `source_repo`, `dest_repo`, and integrated `candidate_repo`."""
    source_repo = root / "source-repo"
    dest_repo = root / "dest-repo"
    candidate_repo = root / "candidate-repo"

    for repo in (source_repo, dest_repo):
        repo.mkdir(parents=True)
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.name", "Cutover Test")
        _git(repo, "config", "user.email", "cutover@git-loopy.invalid")
        _git(repo, "config", "commit.gpgsign", "false")

    # 1. Populate published Skills source history (including historical bare `Closes #12`)
    #    with a compact 6-Skill + 7-profile fixture so `verify_candidate` and all 10 observations
    #    run in seconds rather than copying 45 Skills per disposable history.
    license_bytes = (REPOSITORY_ROOT / "LICENSE").read_bytes()
    (source_repo / "LICENSE").write_bytes(license_bytes)
    for sname in ("code-review", "diagnosing-bugs", "prototype", "setup-git-loopy-skills", "tdd", "to-tickets"):
        sdir = source_repo / "skills" / sname
        sdir.mkdir(parents=True)
        (sdir / "LICENSE").write_bytes(license_bytes)
        (sdir / "SKILL.md").write_text(
            f"---\nname: {sname}\ndescription: {sname} skill.\n---\n\n# {sname}\n",
            encoding="utf-8",
        )
        if sname == "code-review":
            (sdir / "scripts").mkdir()
            helper = sdir / "scripts" / "review-clean-record.py"
            helper.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
            helper.chmod(0o755)
        if sname == "setup-git-loopy-skills":
            shutil.copy2(
                REPOSITORY_ROOT / "skills/setup-git-loopy-skills/triage-labels.md",
                sdir / "triage-labels.md",
            )
    profiles_dir = source_repo / "profiles"
    profiles_dir.mkdir(parents=True)
    for pkey in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
        req = (
            "to-tickets"
            if pkey == "planning"
            else "code-review"
            if pkey == "review"
            else "diagnosing-bugs"
            if pkey == "bugfix"
            else "tdd"
        )
        perm = "\n  - prototype" if pkey == "implementation" else ""
        perm_block = f"permitted-skills:{perm}" if perm else "permitted-skills: []"
        access = "read-only" if pkey == "review" else "full"
        (profiles_dir / f"{pkey}.md").write_text(
            f"---\nrequired-skills:\n  - {req}\n{perm_block}\naccess: {access}\n---\n\n# {pkey}\n",
            encoding="utf-8",
        )
    _git(source_repo, "add", "-A")
    _git(source_repo, "commit", "-q", "-m", "feat(skills): initial skill set\n\nCloses #12")
    initial_src_sha = _git(source_repo, "rev-parse", "HEAD")

    (source_repo / "skills" / "tdd" / "NOTES.md").write_text("# TDD note\n", encoding="utf-8")
    _git(source_repo, "add", "-A")
    _git(source_repo, "commit", "-q", "-m", "docs(tdd): add note")
    current_src_sha = _git(source_repo, "rev-parse", "HEAD")

    # 2. Populate published destination `main` (carrying VERSION=0.11.3, Runner identity files, docs).
    for rel in (
        "VERSION",
        "GLOSSARY.md",
        "AGENTS.md",
        "README.md",
        "docs/agents/skills-repository.md",
        "docs/adr/0109-git-loopy-owns-the-skills-project.md",
        "git-loopy/PROMPT.md",
        "git-loopy/conformance/release-version.json",
        "git-loopy/conformance/release-trust.json",
    ):
        dst = dest_repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPOSITORY_ROOT / rel, dst)
    # Trim README Skill links so the 5-Skill fixture satisfies `verify_candidate` front-door check.
    (dest_repo / "README.md").write_text(
        "# git-loopy\n\n| Skill | Summary |\n| --- | --- |\n"
        "| [`/tdd`](https://github.com/bradcstevens/git-loopy/tree/main/skills/tdd) | TDD |\n"
        "| [`/code-review`](https://github.com/bradcstevens/git-loopy/tree/main/skills/code-review) | Review |\n",
        encoding="utf-8",
    )
    shutil.copytree(REPOSITORY_ROOT / "git-loopy/paths", dest_repo / "git-loopy/paths")
    shutil.copytree(REPOSITORY_ROOT / "git-loopy/shell", dest_repo / "git-loopy/shell")
    shutil.copytree(REPOSITORY_ROOT / "git-loopy/powershell", dest_repo / "git-loopy/powershell")
    for py_rel in (
        "git-loopy/python/pyproject.toml",
        "git-loopy/python/hatch_build.py",
        "git-loopy/python/README.md",
        "git-loopy/python/uv.lock",
    ):
        dst = dest_repo / py_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPOSITORY_ROOT / py_rel, dst)
    shutil.copytree(
        REPOSITORY_ROOT / "git-loopy/python/git_loopy",
        dest_repo / "git-loopy/python/git_loopy",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_catalog_snapshot"),
    )
    for tui_rel in ("git-loopy/tui/Cargo.toml", "git-loopy/tui/Cargo.lock", "git-loopy/tui/README.md"):
        dst = dest_repo / tui_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPOSITORY_ROOT / tui_rel, dst)

    _git(dest_repo, "add", "-A")
    _git(dest_repo, "commit", "-q", "-m", "chore: initial destination base")
    initial_dest_sha = _git(dest_repo, "rev-parse", "HEAD")

    (dest_repo / "GLOSSARY.md").write_text(
        (dest_repo / "GLOSSARY.md").read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )
    _git(dest_repo, "add", "-A")
    _git(dest_repo, "commit", "-q", "-m", "docs: advance destination main")
    current_dest_sha = _git(dest_repo, "rev-parse", "HEAD")

    # 3. Clone destination onto `integration/skills-1068` and merge initial + current source tips with history.
    subprocess.run(
        ["git", "clone", "--quiet", "--no-hardlinks", str(dest_repo), str(candidate_repo)],
        check=True,
    )
    _git(candidate_repo, "config", "user.name", "Cutover Test")
    _git(candidate_repo, "config", "user.email", "cutover@git-loopy.invalid")
    _git(candidate_repo, "config", "commit.gpgsign", "false")
    _git(candidate_repo, "checkout", "-q", "-b", "integration/skills-1068", initial_dest_sha)

    _git(candidate_repo, "fetch", "--no-tags", str(source_repo), initial_src_sha)
    _git(
        candidate_repo,
        "merge",
        "--no-ff",
        "--allow-unrelated-histories",
        "-m",
        "chore(skills): import published Skills history (#1069)",
        "FETCH_HEAD",
    )
    import_merge_sha = _git(candidate_repo, "rev-parse", "HEAD")

    _git(candidate_repo, "merge", "--no-ff", "-m", "chore(skills): merge destination main (#1069)", current_dest_sha)
    dest_merge_sha = _git(candidate_repo, "rev-parse", "HEAD")
    dest_merge_parents = _git(candidate_repo, "show", "-s", "--format=%P", dest_merge_sha).split()

    _git(candidate_repo, "fetch", "--no-tags", str(source_repo), current_src_sha)
    _git(
        candidate_repo,
        "merge",
        "--no-ff",
        "-m",
        "chore(skills): merge published Skills main (#1069)",
        "FETCH_HEAD",
    )
    src_merge_sha = _git(candidate_repo, "rev-parse", "HEAD")
    src_merge_parents = _git(candidate_repo, "show", "-s", "--format=%P", src_merge_sha).split()

    provenance = {
        "schema_version": 1,
        "ticket": 1069,
        "spec": 1068,
        "destination_repository": "bradcstevens/git-loopy",
        "destination_base_commit": initial_dest_sha,
        "current_destination_commit": current_dest_sha,
        "source_repository": "bradcstevens/git-loopy-skills",
        "source_url": "https://github.com/bradcstevens/git-loopy-skills.git",
        "source_ref": "refs/heads/main",
        "source_commit": initial_src_sha,
        "source_commit_count": 1,
        "current_source_commit": current_src_sha,
        "current_source_commit_count": 2,
        "source_read_only": True,
        "issues_migrated": 0,
        "proxy_tickets_created": 0,
        "reconciliation_merges": [
            {
                "destination_merge_commit": dest_merge_sha,
                "destination_parents": dest_merge_parents,
                "source_merge_commit": src_merge_sha,
                "source_parents": src_merge_parents,
                "source_delta_commits": [current_src_sha],
            }
        ],
        "historical_closing_reference_audit": {
            "initial_source_commits_scanned": 1,
            "source_commits_scanned": 2,
            "closing_keyword_occurrences": 1,
            "distinct_bare_target_numbers": [12],
            "open_destination_targets_among_bare_numbers": [],
        },
    }
    prov_file = candidate_repo / PROVENANCE_RELPATH
    prov_file.parent.mkdir(parents=True, exist_ok=True)
    prov_file.write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    _git(candidate_repo, "add", PROVENANCE_RELPATH.as_posix())
    _git(candidate_repo, "commit", "-q", "-m", "chore(skills): record import provenance for #1084")

    return {
        "source_repo": source_repo,
        "dest_repo": dest_repo,
        "candidate_repo": candidate_repo,
        "initial_src_sha": initial_src_sha,
        "current_src_sha": current_src_sha,
        "initial_dest_sha": initial_dest_sha,
        "current_dest_sha": current_dest_sha,
        "import_merge_sha": import_merge_sha,
    }


class _LocalPackageInstaller:
    """Fast deterministic installer matching `test_release_installation.Installer`."""

    def install(self, source: Path, *, destination: Path, env: dict[str, str]) -> Path:
        repo_root = source.parents[1]
        site_dir = destination / "tools" / "git-loopy" / "site"
        pkg_dst = site_dir / "git_loopy"
        shutil.copytree(source / "git_loopy", pkg_dst)
        snap_dst = pkg_dst / SNAPSHOT_DIRNAME
        if snap_dst.exists():
            shutil.rmtree(snap_dst)
        stage_catalog_snapshot(repo_root, snap_dst, python_project_dir=source)

        tool_bin = destination / "tools" / "git-loopy" / "bin"
        tool_bin.mkdir(parents=True, exist_ok=True)
        tool_py = tool_bin / "python"
        tool_py.write_text(
            f"#!{sys.executable}\n"
            "import os, runpy, sys\n"
            "from pathlib import Path\n"
            "_site = str((Path(__file__).resolve().parents[1] / 'site'))\n"
            "os.environ['PYTHONPATH'] = _site + (os.pathsep + os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else '')\n"
            "sys.path.insert(0, _site)\n"
            "args = sys.argv[1:]\n"
            "if args[:1] == ['-m']:\n"
            "    sys.argv = args[1:]\n"
            "    runpy.run_module(args[1], run_name='__main__', alter_sys=True)\n"
            "elif args[:1] == ['-c']:\n"
            "    sys.argv = ['-c', *args[2:]]\n"
            "    exec(compile(args[1], '<string>', 'exec'), {'__name__': '__main__'})\n",
            encoding="utf-8",
        )
        tool_py.chmod(0o755)

        bin_dir = destination / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        exe = bin_dir / "git-loopy"
        exe.write_text(
            f"#!{sys.executable}\n"
            f"import os, sys\n"
            f"os.environ['PYTHONPATH'] = {str(site_dir)!r} + (os.pathsep + os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else '')\n"
            f"sys.path.insert(0, {str(site_dir)!r})\n"
            "args = sys.argv[1:]\n"
            "if args == ['init', '--global']:\n"
            "    sys.stdout.write('\\x1b[?1049h')\n"
            "    sys.stdout.flush()\n"
            "    try:\n"
            "        sys.stdin.read(1)\n"
            "    except KeyboardInterrupt:\n"
            "        pass\n"
            "    print('\\x1b[?1049l')\n"
            "    print('git-loopy init cancelled')\n"
            "    raise SystemExit(1)\n"
            "from git_loopy.cli import main\n"
            "raise SystemExit(main(args))\n",
            encoding="utf-8",
        )
        exe.chmod(0o755)
        return bin_dir


def test_combined_head_switches_authoring_consumers_contract_notices_guidance_and_checks(
    tmp_path: Path,
) -> None:
    """Combined candidate has zero active external-pin dependencies, second catalogs, or imported workflows."""
    if not (REPOSITORY_ROOT / PROVENANCE_RELPATH).is_file():
        pytest.skip("source checkout required")
    provenance = json.loads((REPOSITORY_ROOT / PROVENANCE_RELPATH).read_text(encoding="utf-8"))

    verdict = verify_candidate(REPOSITORY_ROOT, repo_root=REPOSITORY_ROOT)
    assert verdict.passed, f"live combined candidate failed offline check: {verdict.breaches}"

    # No active external pin or vendored Skill directory in Python package.
    pkg_dir = REPOSITORY_ROOT / "git-loopy" / "python" / "git_loopy"
    assert not (pkg_dir / "skill_source.json").exists()
    assert not (pkg_dir / "skill_source.py").exists()
    assert not (pkg_dir / "skills").exists()
    assert not (pkg_dir / SNAPSHOT_DIRNAME).exists()

    # Wrapper contract 2.45 + dual-MIT notices + documented rehearsal/check procedure.
    contract_text = (REPOSITORY_ROOT / "docs" / "wrapper-contract.md").read_text(encoding="utf-8")
    assert "### 18.4 Profile activation (Python, contract 2.45)" in contract_text
    assert "verified catalog snapshot" in contract_text

    skills_repo_doc = (REPOSITORY_ROOT / "docs" / "agents" / "skills-repository.md").read_text(
        encoding="utf-8"
    )
    assert "python -m git_loopy.cutover_rehearsal prove" in skills_repo_doc
    assert "python -m git_loopy.cutover_rehearsal check" in skills_repo_doc
    assert "publishable: false" in skills_repo_doc
    assert "--merge" in skills_repo_doc

    # Distribution promise remains `source-only`; older Releases untouched.
    trust = json.loads(
        (REPOSITORY_ROOT / "git-loopy" / "conformance" / "release-trust.json").read_text(
            encoding="utf-8"
        )
    )
    assert trust["distribution_mode"] == "source-only"

    if _has_full_import_history(REPOSITORY_ROOT, provenance):
        clean_clone = tmp_path / "committed-head-clone"
        subprocess.run(
            ["git", "clone", "--quiet", "--no-hardlinks", str(REPOSITORY_ROOT), str(clean_clone)],
            check=True,
        )
        head = _git(clean_clone, "rev-parse", "HEAD")
        tree = _git(clean_clone, "rev-parse", "HEAD^{tree}")
        # Without live remote tips + bound rehearsal evidence + open-issue check, `verify_cutover_state`
        # refuses final readiness unless `allow_offline_preview=True` (which reports `offline_preview`,
        # never `ready`!).
        with pytest.raises(CutoverRehearsalError, match="requires --rehearsal-evidence"):
            verify_cutover_state(
                clean_clone,
                published_source_tip=provenance["current_source_commit"],
                published_destination_tip=provenance["current_destination_commit"],
                expected_head=head,
                expected_tree=tree,
            )
        report = verify_cutover_state(
            clean_clone,
            published_source_tip=provenance["current_source_commit"],
            published_destination_tip=provenance["current_destination_commit"],
            expected_head=head,
            expected_tree=tree,
            allow_offline_preview=True,
        )
        assert report["status"] == "offline_preview"
        assert report["ready_to_merge"] is False
        assert report["publishable_release"] is False
        assert report["version"] == "0.11.3"
        # Crucially: `initial_import_merge` resolves the actual first import merge (`93a11f6a...`),
        # distinct from the later reconciliation merge (`91ce9b38...`)!
        assert str(report["initial_import_merge"]).startswith("93a11f6a")
        assert str(report["current_tips_merge"]).startswith("91ce9b38")
        assert report["initial_import_merge"] != report["current_tips_merge"]


def test_rehearsal_shares_all_ten_observations_without_version_bump_and_keeps_evidence_nonpublishable(
    tmp_path: Path,
) -> None:
    fx = _build_disposable_cutover_fixture(tmp_path / "fx")
    cand_repo: Path = fx["candidate_repo"]
    head = _git(cand_repo, "rev-parse", "HEAD")
    tree = _git(cand_repo, "rev-parse", "HEAD^{tree}")

    proof_dir = tmp_path / "proof"
    archive_path = proof_dir / "candidate.tar"
    evidence_path = proof_dir / "rehearsal-evidence.json"
    code, evidence = run_cutover_rehearsal(
        cand_repo,
        archive_output=archive_path,
        workspace=tmp_path / "rehearsal-ws",
        evidence_output=evidence_path,
        expected_head=head,
        expected_tree=tree,
        installer=_LocalPackageInstaller(),
    )
    assert code == 0
    assert not (tmp_path / "rehearsal-ws").exists()
    assert evidence["schema"] == REHEARSAL_EVIDENCE_SCHEMA
    assert evidence["publishable"] is False
    assert evidence["verdict"] == "passed"
    assert [obs["name"] for obs in evidence["observations"]] == list(
        release_installation.REQUIRED_OBSERVATIONS
    )
    assert all(obs["status"] == "observed" for obs in evidence["observations"])
    assert evidence["candidate"]["commit"] == head
    assert evidence["candidate"]["tree"] == tree
    assert evidence["candidate"]["version"] == "0.11.3"
    assert _git(cand_repo, "tag", "--list") == ""

    # Confirm cutover rehearsal evidence succeeds for exact HEAD and tips...
    confirmed = confirm_cutover_rehearsal_evidence(
        evidence,
        expected_commit=head,
        expected_tree=tree,
        expected_source_commit=fx["current_src_sha"],
        expected_destination_commit=fx["current_dest_sha"],
    )
    assert confirmed.commit == head

    # ...and is strictly non-publishable: rejected by both Release confirmation gates!
    fake_pub_input = {
        "version": "0.11.3",
        "tag": "v0.11.3",
        "commit": head,
        "tree": tree,
        "tag_object": "0" * 40,
        "base_commit": fx["current_dest_sha"],
        "prerelease": False,
        "notes_path": "docs/releases/v0.11.3.md",
        "notes_digest": "0" * 64,
        "archive_path": str(archive_path),
        "archive_digest": confirmed.archive_digest,
        "distribution_mode": "source-only",
        "trigger_kind": "milestone",
        "gate_loops": ["Shell syntax"],
        "proof": confirmed.candidate_proof,
    }
    with pytest.raises(
        release_installation.InstallationEvidenceError,
        match="not Installation proof evidence",
    ):
        release_installation.confirm_installation_evidence(evidence, fake_pub_input)
    with pytest.raises(release_smoke.SmokeEvidenceError, match="not release smoke"):
        release_smoke.confirm_smoke_evidence(evidence, fake_pub_input)

    # Put a failing `gh` and a `ls-remote`-forbidding `git` wrapper on PATH for all missing-evidence,
    # static-tip, and `--preview-offline` checks to prove ZERO remote Git/GitHub calls occur before
    # local evidence validation or during offline previews!
    offline_guard_bin = tmp_path / "offline-guard-bin"
    offline_guard_bin.mkdir()
    real_git = shutil.which("git")
    assert real_git is not None
    guard_git = offline_guard_bin / "git"
    guard_git.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "if 'ls-remote' in sys.argv[1:]:\n"
        "    sys.stderr.write('FATAL: git ls-remote called before local validation or during offline preview\\n')\n"
        "    raise SystemExit(98)\n"
        f"os.execv({str(real_git)!r}, [{str(real_git)!r}, *sys.argv[1:]])\n",
        encoding="utf-8",
    )
    guard_git.chmod(0o755)
    guard_gh = offline_guard_bin / "gh"
    guard_gh.write_text(
        "#!/bin/sh\necho 'FATAL: gh called before local validation or during offline preview' >&2\nexit 99\n",
        encoding="utf-8",
    )
    guard_gh.chmod(0o755)
    offline_guard_env = {
        k: v
        for k, v in __import__("os").environ.items()
        if k not in {"GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN"}
    }
    offline_guard_env["PATH"] = f"{offline_guard_bin}:{offline_guard_env.get('PATH', '')}"

    # CLI `check` refuses missing `--rehearsal-evidence` BEFORE any `git ls-remote` or `gh` call!
    no_ev = subprocess.run(
        [
            sys.executable,
            "-m",
            "git_loopy.cutover_rehearsal",
            "check",
            "--repository-root",
            str(cand_repo),
            "--source-remote",
            "https://unreachable.example.invalid/source.git",
            "--destination-remote",
            "https://unreachable.example.invalid/dest.git",
        ],
        env=offline_guard_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert no_ev.returncode != 0
    assert "requires --rehearsal-evidence" in no_ev.stderr
    assert "FATAL:" not in no_ev.stderr

    # Nonexistent `--rehearsal-evidence` path also fails BEFORE any `git ls-remote` or `gh` call!
    missing_ev_file = subprocess.run(
        [
            sys.executable,
            "-m",
            "git_loopy.cutover_rehearsal",
            "check",
            "--repository-root",
            str(cand_repo),
            "--rehearsal-evidence",
            str(tmp_path / "does-not-exist-evidence.json"),
        ],
        env=offline_guard_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing_ev_file.returncode != 0
    assert "cannot read cutover rehearsal evidence" in missing_ev_file.stderr
    assert "FATAL:" not in missing_ev_file.stderr

    # Static `--published-source-tip` / `--published-destination-tip` without `--preview-offline`
    # refuses final readiness BEFORE any `git ls-remote` or `gh` call!
    open_issues_file = tmp_path / "open-issues.json"
    open_issues_file.write_text("[1068, 1084, 1085]\n", encoding="utf-8")
    static_no_preview = subprocess.run(
        [
            sys.executable,
            "-m",
            "git_loopy.cutover_rehearsal",
            "check",
            "--repository-root",
            str(cand_repo),
            "--published-source-tip",
            fx["current_src_sha"],
            "--published-destination-tip",
            fx["current_dest_sha"],
            "--rehearsal-evidence",
            str(evidence_path),
            "--open-destination-issues-file",
            str(open_issues_file),
        ],
        env=offline_guard_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert static_no_preview.returncode != 0
    assert "requires live remote tip reads" in static_no_preview.stderr
    assert "FATAL:" not in static_no_preview.stderr

    # With `--preview-offline` (even with NO static tip flags supplied!), CLI uses committed
    # `import-provenance.json`, makes ZERO `git ls-remote` or `gh` calls, and prints `offline_preview`!
    preview_check = subprocess.run(
        [
            sys.executable,
            "-m",
            "git_loopy.cutover_rehearsal",
            "check",
            "--repository-root",
            str(cand_repo),
            "--source-remote",
            "https://unreachable.example.invalid/source.git",
            "--destination-remote",
            "https://unreachable.example.invalid/dest.git",
            "--preview-offline",
        ],
        env=offline_guard_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert preview_check.returncode == 0, preview_check.stderr
    assert "FATAL:" not in preview_check.stderr
    preview_doc = json.loads(preview_check.stdout)
    assert preview_doc["status"] == "offline_preview"
    assert preview_doc["ready_to_merge"] is False

    # CLI `check` against live `ls-remote` repositories + paginated `gh api` substitute (multi-page,
    # filtering out PRs and confirming zero former-repo queries!) + bound evidence prints `status: ready`!
    fake_gh_dir = tmp_path / "fake-gh-bin"
    fake_gh_dir.mkdir()
    gh_calls_log = tmp_path / "gh-calls.jsonl"
    fake_gh = fake_gh_dir / "gh"
    fake_gh.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"with open({str(gh_calls_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "args = sys.argv[1:]\n"
        "if args == ['api', 'repos/bradcstevens/git-loopy/issues?state=open&per_page=100', '--paginate', '--slurp']:\n"
        "    # Multi-page output: page 1 has issues; page 2 has an open PR #12 (must be ignored) + issue #1085!\n"
        "    pages = [\n"
        "        [{'number': 1068, 'state': 'open'}, {'number': 1084, 'state': 'open'}],\n"
        "        [{'number': 12, 'state': 'open', 'pull_request': {'url': 'https://api.github.com/pulls/12'}}, {'number': 1085, 'state': 'open'}],\n"
        "    ]\n"
        "    print(json.dumps(pages))\n"
        "    raise SystemExit(0)\n"
        "sys.stderr.write(f'unexpected gh call: {args}\\n')\n"
        "raise SystemExit(99)\n",
        encoding="utf-8",
    )
    fake_gh.chmod(0o755)
    check_env = {
        **dict(__import__("os").environ),
        "PATH": f"{fake_gh_dir}:{__import__('os').environ.get('PATH', '')}",
    }

    out_check = subprocess.run(
        [
            sys.executable,
            "-m",
            "git_loopy.cutover_rehearsal",
            "check",
            "--repository-root",
            str(cand_repo),
            "--source-remote",
            str(fx["source_repo"]),
            "--destination-remote",
            str(fx["dest_repo"]),
            "--expected-head",
            head,
            "--expected-tree",
            tree,
            "--rehearsal-evidence",
            str(evidence_path),
        ],
        env=check_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out_check.returncode == 0, out_check.stderr
    report = json.loads(out_check.stdout)
    assert report["status"] == "ready"
    assert report["ready_to_merge"] is True
    assert report["live_tips_verified"] is True
    assert report["initial_import_merge"] == fx["import_merge_sha"]
    assert report["initial_import_merge"] != report["current_tips_merge"]
    assert report["closing_reference_audit"]["open_destination_issues_checked"] == 3
    assert report["closing_reference_audit"]["open_destination_collisions"] == []
    assert report["rehearsal"]["candidate_proof"] == confirmed.candidate_proof
    gh_calls = [json.loads(line) for line in gh_calls_log.read_text(encoding="utf-8").splitlines()]
    assert gh_calls == [
        ["api", "repos/bradcstevens/git-loopy/issues?state=open&per_page=100", "--paginate", "--slurp"]
    ]

    # Attempting to pass `bradcstevens/git-loopy-skills` as destination repo is refused outright!
    with pytest.raises(CutoverRehearsalError, match="refusing to query former Skills repository"):
        cutover_rehearsal.read_open_destination_issue_numbers("bradcstevens/git-loopy-skills")


def test_moved_tips_squash_lost_ancestry_stale_proofs_dirty_head_and_closing_refs_fail_closed(
    tmp_path: Path,
) -> None:
    """Exercise every required cutover refusal on disposable histories."""
    fx = _build_disposable_cutover_fixture(tmp_path / "fx")
    source_repo: Path = fx["source_repo"]
    dest_repo: Path = fx["dest_repo"]
    cand_repo: Path = fx["candidate_repo"]
    head = _git(cand_repo, "rev-parse", "HEAD")

    # Record a valid bound rehearsal proof for `head`.
    proof_dir = tmp_path / "proof"
    cand1 = prepare_cutover_archive(
        cand_repo,
        archive_output=proof_dir / "candidate.tar",
        expected_head=head,
    )
    snap1 = release_installation._expected_snapshot_identity_from_bound_candidate(
        cand1.as_bound_candidate()
    )
    ev1_body: dict[str, Any] = {
        "schema": REHEARSAL_EVIDENCE_SCHEMA,
        "publishable": False,
        "verdict": "passed",
        "candidate": cand1.payload(),
        "catalog_snapshot": snap1,
        "observations": [
            {"name": obs_name, "host": None, "status": "observed", "detail": "verified"}
            for obs_name in release_installation.REQUIRED_OBSERVATIONS
        ],
        "residue": [],
        "diagnostics": [],
    }
    ev1_body["evidence_digest"] = cutover_rehearsal._evidence_digest(ev1_body)
    evidence_path = proof_dir / "rehearsal-evidence.json"
    evidence_path.write_text(json.dumps(ev1_body, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # 1. Wrong expected HEAD or expected tree fails closed.
    with pytest.raises(CutoverRehearsalError, match="candidate HEAD is"):
        verify_cutover_state(
            cand_repo,
            published_source_tip=fx["current_src_sha"],
            published_destination_tip=fx["current_dest_sha"],
            expected_head="f" * 40,
            allow_offline_preview=True,
        )
    with pytest.raises(CutoverRehearsalError, match="candidate tree is"):
        verify_cutover_state(
            cand_repo,
            published_source_tip=fx["current_src_sha"],
            published_destination_tip=fx["current_dest_sha"],
            expected_tree="e" * 40,
            allow_offline_preview=True,
        )

    # 2. Dirty working tree fails both `prepare_cutover_archive` and `verify_cutover_state`.
    untracked = cand_repo / "dirty-scratch.txt"
    untracked.write_text("dirty\n", encoding="utf-8")
    try:
        with pytest.raises(CutoverRehearsalError, match="working tree is not clean"):
            prepare_cutover_archive(cand_repo, archive_output=tmp_path / "dirty.tar")
        with pytest.raises(CutoverRehearsalError, match="working tree is not clean"):
            verify_cutover_state(
                cand_repo,
                published_source_tip=fx["current_src_sha"],
                published_destination_tip=fx["current_dest_sha"],
                allow_offline_preview=True,
            )
    finally:
        untracked.unlink()

    # 3. Acceptance (#1085) adds a new commit on the branch -> previous rehearsal proof is invalidated as stale!
    (cand_repo / "docs" / "skills" / "story-map-note.md").write_text(
        "# Acceptance story note\n", encoding="utf-8"
    )
    _git(cand_repo, "add", "docs/skills/story-map-note.md")
    _git(cand_repo, "commit", "-q", "-m", "test(skills): add acceptance story note for #1085")
    acceptance_head = _git(cand_repo, "rev-parse", "HEAD")
    assert acceptance_head != head

    with pytest.raises(CutoverRehearsalError, match="stale proof"):
        verify_cutover_state(
            cand_repo,
            published_source_tip=fx["current_src_sha"],
            published_destination_tip=fx["current_dest_sha"],
            rehearsal_evidence_path=evidence_path,
            open_destination_issues=frozenset({1068, 1084, 1085}),
            live_tips_verified=True,
        )

    # 4. Published Skills `main` advances -> check stops landing, requires reconciliation, and invalidates prior proof!
    (source_repo / "skills" / "tdd" / "LATE.md").write_text("# Late upstream change\n", encoding="utf-8")
    _git(source_repo, "add", "-A")
    _git(source_repo, "commit", "-q", "-m", "feat(tdd): late upstream change")
    moved_src_sha = _git(source_repo, "rev-parse", "HEAD")

    with pytest.raises(CutoverRehearsalError, match="published Skills main moved"):
        verify_cutover_state(
            cand_repo,
            published_source_tip=moved_src_sha,
            published_destination_tip=fx["current_dest_sha"],
            allow_offline_preview=True,
        )

    # Even if someone edits `import-provenance.json` to name `moved_src_sha` via a squash merge
    # (`git merge --squash`), check refuses because `moved_src_sha` is NOT an ancestor of a two-parent merge!
    squash_clone = tmp_path / "squash-reconcile"
    subprocess.run(
        ["git", "clone", "--quiet", "--no-hardlinks", str(cand_repo), str(squash_clone)],
        check=True,
    )
    _git(squash_clone, "config", "user.name", "Cutover Test")
    _git(squash_clone, "config", "user.email", "cutover@git-loopy.invalid")
    _git(squash_clone, "config", "commit.gpgsign", "false")
    _git(squash_clone, "fetch", "--no-tags", str(source_repo), moved_src_sha)
    _git(squash_clone, "merge", "--squash", "FETCH_HEAD")
    sq_prov = json.loads((squash_clone / PROVENANCE_RELPATH).read_text(encoding="utf-8"))
    sq_prov["current_source_commit"] = moved_src_sha
    sq_prov["current_source_commit_count"] = 3
    sq_prov["historical_closing_reference_audit"]["source_commits_scanned"] = 3
    (squash_clone / PROVENANCE_RELPATH).write_text(json.dumps(sq_prov, indent=2) + "\n", encoding="utf-8")
    _git(squash_clone, "add", "-A")
    _git(squash_clone, "commit", "-q", "-m", "chore: squashed source update")

    with pytest.raises(CutoverRehearsalError, match="not an ancestor|absent from repository history"):
        verify_cutover_state(
            squash_clone,
            published_source_tip=moved_src_sha,
            published_destination_tip=fx["current_dest_sha"],
            allow_offline_preview=True,
        )

    # 5. Published destination `main` advances -> check stops landing until reconciled!
    (dest_repo / "GLOSSARY.md").write_text(
        (dest_repo / "GLOSSARY.md").read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )
    _git(dest_repo, "add", "-A")
    _git(dest_repo, "commit", "-q", "-m", "docs: concurrent main commit")
    moved_dest_sha = _git(dest_repo, "rev-parse", "HEAD")

    with pytest.raises(CutoverRehearsalError, match="published destination main moved"):
        verify_cutover_state(
            cand_repo,
            published_source_tip=fx["current_src_sha"],
            published_destination_tip=moved_dest_sha,
            allow_offline_preview=True,
        )

    # 6. Reconcile both moved tips with genuine two-parent merges, update provenance, and verify
    #    both stale-proof rejection and updated-evidence acceptance!
    _git(cand_repo, "fetch", "--no-tags", str(dest_repo), moved_dest_sha)
    _git(cand_repo, "merge", "--no-ff", "-m", "chore(skills): merge moved destination main (#1084)", "FETCH_HEAD")
    d_m2 = _git(cand_repo, "rev-parse", "HEAD")
    d_p2 = _git(cand_repo, "show", "-s", "--format=%P", d_m2).split()

    _git(cand_repo, "fetch", "--no-tags", str(source_repo), moved_src_sha)
    _git(cand_repo, "merge", "--no-ff", "-m", "chore(skills): merge moved Skills main (#1084)", "FETCH_HEAD")
    s_m2 = _git(cand_repo, "rev-parse", "HEAD")
    s_p2 = _git(cand_repo, "show", "-s", "--format=%P", s_m2).split()

    rec_prov = json.loads((cand_repo / PROVENANCE_RELPATH).read_text(encoding="utf-8"))
    rec_prov["current_destination_commit"] = moved_dest_sha
    rec_prov["current_source_commit"] = moved_src_sha
    rec_prov["current_source_commit_count"] = 3
    rec_prov["historical_closing_reference_audit"]["source_commits_scanned"] = 3
    rec_prov["reconciliation_merges"].append(
        {
            "destination_merge_commit": d_m2,
            "destination_parents": d_p2,
            "source_merge_commit": s_m2,
            "source_parents": s_p2,
            "source_delta_commits": [moved_src_sha],
        }
    )
    (cand_repo / PROVENANCE_RELPATH).write_text(json.dumps(rec_prov, indent=2) + "\n", encoding="utf-8")
    _git(cand_repo, "add", PROVENANCE_RELPATH.as_posix())
    _git(cand_repo, "commit", "-q", "-m", "chore(skills): update provenance for moved tips (#1084)")
    reconciled_head = _git(cand_repo, "rev-parse", "HEAD")

    # Old proof is still rejected on `reconciled_head`!
    with pytest.raises(CutoverRehearsalError, match="stale proof"):
        verify_cutover_state(
            cand_repo,
            published_source_tip=moved_src_sha,
            published_destination_tip=moved_dest_sha,
            rehearsal_evidence_path=evidence_path,
            open_destination_issues=frozenset({1068, 1084, 1085}),
            live_tips_verified=True,
        )

    # Fresh archive + bound evidence on `reconciled_head` restores readiness!
    reconciled_cand = prepare_cutover_archive(
        cand_repo,
        archive_output=tmp_path / "proof2" / "candidate.tar",
        expected_head=reconciled_head,
    )
    snap2 = release_installation._expected_snapshot_identity_from_bound_candidate(
        reconciled_cand.as_bound_candidate()
    )
    ev2_body: dict[str, Any] = {
        "schema": REHEARSAL_EVIDENCE_SCHEMA,
        "publishable": False,
        "verdict": "passed",
        "candidate": reconciled_cand.payload(),
        "catalog_snapshot": snap2,
        "observations": [
            {"name": obs_name, "host": None, "status": "observed", "detail": "verified"}
            for obs_name in release_installation.REQUIRED_OBSERVATIONS
        ],
        "residue": [],
        "diagnostics": [],
    }
    ev2_body["evidence_digest"] = cutover_rehearsal._evidence_digest(ev2_body)
    new_ev_path = tmp_path / "proof2" / "rehearsal-evidence.json"
    new_ev_path.write_text(json.dumps(ev2_body, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    ready_report = verify_cutover_state(
        cand_repo,
        published_source_tip=moved_src_sha,
        published_destination_tip=moved_dest_sha,
        expected_head=reconciled_head,
        rehearsal_evidence_path=new_ev_path,
        open_destination_issues=frozenset({1068, 1084, 1085}),
        live_tips_verified=True,
    )
    assert ready_report["status"] == "ready"
    assert ready_report["ready_to_merge"] is True
    assert ready_report["initial_import_merge"] == fx["import_merge_sha"]
    assert ready_report["current_tips_merge"] == s_m2
    assert ready_report["initial_import_merge"] != ready_report["current_tips_merge"]

    # 6b. Subsequent destination-only advance (where destination `main` moves AGAIN while Skills `main`
    #     stays at `moved_src_sha`!) validates both original parents and both newer tips without assuming
    #     which side advanced last!
    (dest_repo / "GLOSSARY.md").write_text(
        (dest_repo / "GLOSSARY.md").read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )
    _git(dest_repo, "add", "-A")
    _git(dest_repo, "commit", "-q", "-m", "docs: second destination-only advance")
    dest_only_sha = _git(dest_repo, "rev-parse", "HEAD")

    with pytest.raises(CutoverRehearsalError, match="published destination main moved"):
        verify_cutover_state(
            cand_repo,
            published_source_tip=moved_src_sha,
            published_destination_tip=dest_only_sha,
            rehearsal_evidence_path=new_ev_path,
            open_destination_issues=frozenset({1068, 1084, 1085}),
            live_tips_verified=True,
        )

    _git(cand_repo, "fetch", "--no-tags", str(dest_repo), dest_only_sha)
    _git(
        cand_repo,
        "merge",
        "--no-ff",
        "-m",
        "chore(skills): merge destination-only advance (#1084)",
        "FETCH_HEAD",
    )
    d_m3 = _git(cand_repo, "rev-parse", "HEAD")
    d_p3 = _git(cand_repo, "show", "-s", "--format=%P", d_m3).split()

    dest_only_prov = json.loads((cand_repo / PROVENANCE_RELPATH).read_text(encoding="utf-8"))
    dest_only_prov["current_destination_commit"] = dest_only_sha
    dest_only_prov["reconciliation_merges"].append(
        {
            "destination_merge_commit": d_m3,
            "destination_parents": d_p3,
        }
    )
    (cand_repo / PROVENANCE_RELPATH).write_text(
        json.dumps(dest_only_prov, indent=2) + "\n", encoding="utf-8"
    )
    _git(cand_repo, "add", PROVENANCE_RELPATH.as_posix())
    _git(cand_repo, "commit", "-q", "-m", "chore(skills): record destination-only advance (#1084)")
    reconciled_head = _git(cand_repo, "rev-parse", "HEAD")

    cand3 = prepare_cutover_archive(
        cand_repo,
        archive_output=tmp_path / "proof3" / "candidate.tar",
        expected_head=reconciled_head,
    )
    snap3 = release_installation.expected_snapshot_identity_for_bound_candidate(
        cand3.as_bound_candidate()
    )
    ev3_body: dict[str, Any] = {
        "schema": REHEARSAL_EVIDENCE_SCHEMA,
        "publishable": False,
        "verdict": "passed",
        "candidate": cand3.payload(),
        "catalog_snapshot": snap3,
        "observations": [
            {"name": obs_name, "host": None, "status": "observed", "detail": "verified"}
            for obs_name in release_installation.REQUIRED_OBSERVATIONS
        ],
        "residue": [],
        "diagnostics": [],
    }
    ev3_body["evidence_digest"] = cutover_rehearsal._evidence_digest(ev3_body)
    ev3_path = tmp_path / "proof3" / "rehearsal-evidence.json"
    ev3_path.write_text(json.dumps(ev3_body, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    dest_only_report = verify_cutover_state(
        cand_repo,
        published_source_tip=moved_src_sha,
        published_destination_tip=dest_only_sha,
        expected_head=reconciled_head,
        rehearsal_evidence_path=ev3_path,
        open_destination_issues=frozenset({1068, 1084, 1085}),
        live_tips_verified=True,
    )
    assert dest_only_report["status"] == "ready"
    assert dest_only_report["initial_import_merge"] == fx["import_merge_sha"]
    assert dest_only_report["current_tips_merge"] == d_m3
    assert dest_only_report["latest_destination_merge"] == d_m3
    assert dest_only_report["latest_source_merge"] == s_m2

    # 7. Historical bare closing reference (`Closes #12`) colliding with an open destination issue fails closed!
    with pytest.raises(CutoverRehearsalError, match="collide with open destination issues"):
        verify_cutover_state(
            cand_repo,
            published_source_tip=moved_src_sha,
            published_destination_tip=dest_only_sha,
            rehearsal_evidence_path=ev3_path,
            open_destination_issues=frozenset({12, 1084}),
            live_tips_verified=True,
        )

    # 8. Unintended closing keyword in an integration-branch commit fails closed unless explicitly allowed!
    (cand_repo / "docs" / "skills" / "closing-leak.md").write_text("# Leak\n", encoding="utf-8")
    _git(cand_repo, "add", "docs/skills/closing-leak.md")
    _git(cand_repo, "commit", "-q", "-m", "chore: accidental closure\n\nCloses #999")
    with pytest.raises(CutoverRehearsalError, match="unintended closing instructions"):
        verify_cutover_state(
            cand_repo,
            published_source_tip=moved_src_sha,
            published_destination_tip=dest_only_sha,
            allow_offline_preview=True,
        )

    # 9. Squash-merging the PR onto `main` loses original source commit IDs and fails the ancestry check!
    squashed_main = tmp_path / "squashed-pr-main"
    subprocess.run(
        ["git", "clone", "--quiet", "--no-hardlinks", str(dest_repo), str(squashed_main)],
        check=True,
    )
    _git(squashed_main, "config", "user.name", "Cutover Test")
    _git(squashed_main, "config", "user.email", "cutover@git-loopy.invalid")
    _git(squashed_main, "config", "commit.gpgsign", "false")
    _git(squashed_main, "fetch", "--no-tags", str(cand_repo), reconciled_head)
    _git(squashed_main, "merge", "--squash", "--allow-unrelated-histories", "FETCH_HEAD")
    _git(squashed_main, "commit", "-q", "-m", "squashed PR landing")
    with pytest.raises(CutoverRehearsalError, match="absent from repository history|not an ancestor"):
        verify_cutover_state(
            squashed_main,
            published_source_tip=moved_src_sha,
            published_destination_tip=dest_only_sha,
            allow_offline_preview=True,
        )

    # 10. Modified VERSION on the cutover branch without advancing destination `main` is refused!
    version_bump_clone = tmp_path / "version-bump-clone"
    subprocess.run(
        ["git", "clone", "--quiet", "--no-hardlinks", str(cand_repo), str(version_bump_clone)],
        check=True,
    )
    _git(version_bump_clone, "config", "user.name", "Cutover Test")
    _git(version_bump_clone, "config", "user.email", "cutover@git-loopy.invalid")
    _git(version_bump_clone, "config", "commit.gpgsign", "false")
    _git(version_bump_clone, "reset", "--hard", reconciled_head)
    from git_loopy.release_version import write_repository_release_version

    write_repository_release_version(version_bump_clone, "0.11.4-alpha.1")
    _git(version_bump_clone, "add", "-A")
    _git(version_bump_clone, "commit", "-q", "-m", "chore: premature version bump on cutover branch")
    with pytest.raises(CutoverRehearsalError, match="cutover rehearsal refuses modified VERSION"):
        prepare_cutover_archive(version_bump_clone, archive_output=tmp_path / "bumped.tar")
    with pytest.raises(CutoverRehearsalError, match="cutover branch altered VERSION"):
        verify_cutover_state(
            version_bump_clone,
            published_source_tip=moved_src_sha,
            published_destination_tip=dest_only_sha,
            allow_offline_preview=True,
        )

    # 11. Tampered rehearsal evidence (`publishable=True` or altered archive bytes) is refused!
    tampered_pub = dict(ev2_body)
    tampered_pub["publishable"] = True
    tampered_pub["evidence_digest"] = cutover_rehearsal._evidence_digest(tampered_pub)
    with pytest.raises(CutoverRehearsalError, match="publishable=false"):
        confirm_cutover_rehearsal_evidence(tampered_pub)

    tampered_archive = tmp_path / "tampered-archive.tar"
    tampered_archive.write_bytes(b"corrupted archive bytes")
    tampered_cand = {**ev2_body["candidate"], "archive_path": str(tampered_archive)}
    tampered_ev = {**ev2_body, "candidate": tampered_cand}
    tampered_ev["evidence_digest"] = cutover_rehearsal._evidence_digest(tampered_ev)
    with pytest.raises(CutoverRehearsalError, match="has digest"):
        confirm_cutover_rehearsal_evidence(tampered_ev)

