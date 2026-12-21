#!/usr/bin/env python3
"""Authoring suite for #1072: isolated review, implementation and delivery Skills.

Exercises all 10 Skills in the `1072` inventory group sequentially in disposable
homes with the real `skills@1.10.1` installer, restricted PATH (no `git-loopy`),
and the candidate Git remote + source checkout absent at use time:
- `code-review`: committed-candidate, work-in-progress, read-only, tracked-review,
  plus moved-head refusal and missing/stale `review-clean-record.py` diagnosis
  (refusing personal or repository decoy copies).
- `implement`: tracked-ticket (with real packaged `target-holders.py` + own/foreign
  holder checks), untracked-brief, authorized-publish, unrequested-publish refusal,
  and missing/stale helper diagnosis (refusing decoy copies).
- `implement-spec`: local-markdown task-graph frontier execution, worktree
  isolation, serialized `--no-ff` merges, read-only integration review, and safe
  cleanup retaining dirty worktrees.
- `push` & `pr`: standalone PR body rendering, unreviewed standalone push,
  reviewed-head handoff, unrequested publication refusal, unrelated worktree
  preservation, and authority-boundary stop.
- `sync-branch`: behind/ahead/diverged reconciliation, recovery branch retention,
  stash-by-OID apply, and human checkpoints (dirty worktree without stash approval,
  unapproved push, protected branch confirmation).
- `handoff` & `ghcp-handoff`: secret redaction, portable summary output, and
  detached substitute `copilot` launch argument preservation / startup failure.
- `diagnosing-bugs` & `git-workflow-and-versioning`: real execution of packaged
  `scripts/hitl-loop.template.sh`, red->green diagnosis loop, and porcelain/secret
  pre-commit hygiene from packaged `references/shared/agent-first-clis.md`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import importlib.util  # noqa: E402
import delivery_client_harness as delivery_mod  # noqa: E402
import standalone_installer_harness as harness_mod  # noqa: E402


def _load_sync_module():
    path = REPO_ROOT / "scripts" / "sync-shared-skill-resources.py"
    spec = importlib.util.spec_from_file_location("sync_shared_skill_resources", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


sync_mod = _load_sync_module()
INCLUDE_STAGED = os.environ.get("STANDALONE_INSTALLER_INCLUDE_STAGED") == "1"


def _default_scratch_base() -> Path:
    explicit = os.environ.get("STANDALONE_INSTALLER_SCRATCH")
    if explicit:
        return Path(explicit).expanduser().resolve()
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        return Path(xdg_cache).expanduser().resolve() / "git-loopy-delivery-tests"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "git-loopy-delivery-tests"
    return Path.home() / ".cache" / "git-loopy-delivery-tests"


def _make_restricted_bin(dest: Path) -> str:
    dest.mkdir(parents=True, exist_ok=True)
    for tool in ("python3", "git", "bash", "sh", "ps", "cat"):
        resolved = shutil.which(tool)
        if resolved:
            link = dest / tool
            if not link.exists():
                link.symlink_to(resolved)
    assert shutil.which("git-loopy", path=str(dest)) is None
    return str(dest)


def _init_git_repo(path: Path, env: dict[str, str], *, branch: str = "main") -> str:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", branch, str(path)], env=env, check=True)
    for k, v in (
        ("user.name", "Delivery Test"),
        ("user.email", "delivery@example.invalid"),
        ("commit.gpgsign", "false"),
    ):
        subprocess.run(["git", "-C", str(path), "config", k, v], env=env, check=True)
    (path / "README.md").write_text("# Fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "README.md"], env=env, check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "initial"], env=env, check=True)
    return subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"], env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


def _make_substitute_gh(
    bin_dir: Path,
    state_dir: Path,
    *,
    fail_auth: bool = False,
) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    gh_path = bin_dir / "gh"
    gh_path.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, re, subprocess, sys\n"
        f"state = pathlib.Path({str(state_dir)!r})\n"
        "args = sys.argv[1:]\n"
        "with (state / 'gh-calls.jsonl').open('a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(args) + '\\n')\n"
        f"if {fail_auth!r}:\n"
        "    sys.stderr.write('gh: authentication required\\n')\n"
        "    raise SystemExit(4)\n"
        "issues_file = state / 'issues.json'\n"
        "issues = json.loads(issues_file.read_text(encoding='utf-8')) if issues_file.is_file() else {}\n"
        "prs_file = state / 'prs.json'\n"
        "prs = json.loads(prs_file.read_text(encoding='utf-8')) if prs_file.is_file() else {}\n"
        "if args[:2] == ['api', 'graphql']:\n"
        "    query = next((a[6:] for a in args if a.startswith('query=')), '')\n"
        "    nodes = {}\n"
        "    for alias, number in re.findall(r'(target\\d+):issueOrPullRequest\\(number:(\\d+)\\)', query):\n"
        "        if number in prs:\n"
        "            nodes[alias] = {'__typename': 'PullRequest', 'closingIssuesReferences': {'nodes': [{'number': prs[number].get('closes', 15)}]}}\n"
        "        else:\n"
        "            nodes[alias] = {'__typename': 'Issue', 'number': int(number)}\n"
        "    print(json.dumps({'data': {'repository': nodes}}))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['issue', 'view']:\n"
        "    num = args[2]\n"
        "    rec = issues.get(num, {'number': int(num), 'title': f'Issue {num}', 'body': '', 'labels': [], 'comments': [], 'closedByPullRequestsReferences': []})\n"
        "    print(json.dumps(rec))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['issue', 'comment']:\n"
        "    num = args[2]\n"
        "    body = args[args.index('--body') + 1]\n"
        "    rec = issues.setdefault(num, {'number': int(num), 'title': f'Issue {num}', 'body': '', 'comments': [], 'closedByPullRequestsReferences': []})\n"
        "    rec.setdefault('comments', []).append({'body': body})\n"
        "    issues_file.write_text(json.dumps(issues), encoding='utf-8')\n"
        "    print('ok')\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['pr', 'create']:\n"
        "    body_file = pathlib.Path(args[args.index('--body-file') + 1])\n"
        "    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()\n"
        "    branch = subprocess.check_output(['git', 'symbolic-ref', '--short', 'HEAD'], text=True).strip()\n"
        "    pr_num = str(len(prs) + 1)\n"
        "    url = f'https://github.example.invalid/fixture/repo/pull/{pr_num}'\n"
        "    prs[pr_num] = {'number': int(pr_num), 'url': url, 'state': 'OPEN', 'headRefName': branch, 'headRefOid': head, 'body': body_file.read_text(encoding='utf-8')}\n"
        "    prs_file.write_text(json.dumps(prs), encoding='utf-8')\n"
        "    print(url)\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['pr', 'view']:\n"
        "    if len(args) >= 3 and not args[2].startswith('-'):\n"
        "        pr = prs[args[2]]\n"
        "    else:\n"
        "        pr = list(prs.values())[-1]\n"
        "    print(json.dumps(pr))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['pr', 'merge']:\n"
        "    if '--admin' in args:\n"
        "        sys.stderr.write('refused --admin merge\\n')\n"
        "        raise SystemExit(2)\n"
        "    pr_num = args[2]\n"
        "    pr = prs[pr_num]\n"
        "    subprocess.run(['git', 'push', '-q', 'origin', f\"{pr['headRefOid']}:refs/heads/main\"], check=True)\n"
        "    pr['state'] = 'MERGED'\n"
        "    prs_file.write_text(json.dumps(prs), encoding='utf-8')\n"
        "    print('merged')\n"
        "    raise SystemExit(0)\n"
        "sys.stderr.write(f'unexpected substitute gh command: {args!r}\\n')\n"
        "raise SystemExit(99)\n",
        encoding="utf-8",
    )
    gh_path.chmod(0o755)
    return gh_path


class DeliverySkillsStandaloneSuite(unittest.TestCase):
    scratch: Path
    harness: harness_mod.StandaloneInstallerHarness
    license_sha256: str
    rule_digests: dict[str, str]
    exercised_modes: dict[str, set[str]]

    @classmethod
    def setUpClass(cls) -> None:
        harness_mod.StandaloneInstallerHarness.require_authoring_tools()
        base = _default_scratch_base()
        cls.scratch = harness_mod._allocate_disposable_dir(base, "delivery-suite-")
        try:
            cls.harness = harness_mod.StandaloneInstallerHarness(cls.scratch / "harness")
            provenance = json.loads(
                (REPO_ROOT / "docs/skills/import-provenance.json").read_text(encoding="utf-8")
            )
            cls.license_sha256 = provenance["layout"]["license_sha256"]
            manifest = sync_mod.export_manifest(REPO_ROOT)
            cls.rule_digests = {}
            for rule in manifest["rules"]:
                for target in rule["targets"]:
                    cls.rule_digests[target] = rule["sha256"]
            cls.exercised_modes = {}
        except Exception:
            shutil.rmtree(cls.scratch, ignore_errors=True)
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.scratch, ignore_errors=True)

    def _record_mode(self, skill_name: str, *modes: str) -> None:
        self.exercised_modes.setdefault(skill_name, set()).update(modes)
        harness_mod.record_coverage_ledger(
            suite="test-delivery-skills",
            skill_name=skill_name,
            modes=modes,
        )

    def _case_dir(self, prefix: str) -> Path:
        path = harness_mod._allocate_disposable_dir(self.scratch, f"{prefix}-")
        self.addCleanup(shutil.rmtree, path, True)
        return path

    def _isolated_env(self, home: Path, restricted_path: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = harness_mod.build_isolated_env(
            home,
            npm_cache=self.harness.npm_cache,
            feed_config=self.harness.feed_config,
            path_override=restricted_path,
            extra_env=extra,
        )
        env["GIT_ALLOW_PROTOCOL"] = "file"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _install_single_skill_ephemeral(
        self, workspace: Path, skill_name: str, *, source_repo: Path = REPO_ROOT
    ) -> tuple[harness_mod.InstalledSkillResult, Path]:
        ephemeral = harness_mod.materialize_candidate_git_remote(
            source_repo,
            workspace / f"ephemeral-{skill_name}.git",
            include_staged=(INCLUDE_STAGED if source_repo == REPO_ROOT else False),
        )
        installed = self.harness.install(
            ephemeral.url,
            client_root=workspace / f"client-{skill_name}",
            skills=(skill_name,),
            scope="global",
            agent="github-copilot",
            via_npx=True,
        )
        # Remove the ephemeral Git remote before any use-time execution!
        shutil.rmtree(ephemeral.repo_path)
        self.assertFalse(ephemeral.repo_path.exists())

        skill_dir = harness_mod.verify_isolated_skill_package(
            installed,
            skill_name,
            expected_license_sha256=self.license_sha256,
        )
        visible = self.harness.copilot_visible_skills(
            home=installed.client_home,
            cwd=installed.project_dir,
        )
        self.assertEqual(
            [entry["name"] for entry in visible],
            [skill_name],
            f"private resources under {skill_name} must not register extra Skills: {visible}",
        )
        return installed, skill_dir

    def test_01_code_review_installed_alone_exercises_all_modes_helper_receipts_and_reviewer_read_only_boundary(self) -> None:
        case = self._case_dir("code-review-alone")
        installed, skill_dir = self._install_single_skill_ephemeral(case, "code-review")
        restricted_path = _make_restricted_bin(case / "restricted-bin")
        env = self._isolated_env(installed.client_home, restricted_path)

        # Confirm setup-git-loopy-skills, implement, push and pr are absent.
        for absent in ("setup-git-loopy-skills", "implement", "push", "pr", "tdd"):
            self.assertFalse((installed.installed_root / absent).exists())

        repo = case / "consumer-repo"
        base_sha = _init_git_repo(repo, env)
        (repo / "CODING_STANDARDS.md").write_text(
            "# Coding Standards\n\n- Forbid: `eval(`\n", encoding="utf-8"
        )
        (repo / "docs/agents").mkdir(parents=True)
        (repo / "docs/agents/issue-tracker.md").write_text("# Issue tracker: GitHub\n", encoding="utf-8")
        (repo / "calc.py").write_text("def compute_total(items):\n    return sum(items)\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], env=env, check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "feat: add compute_total"], env=env, check=True)
        candidate_sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], env=env, capture_output=True, text=True, check=True
        ).stdout.strip()

        expected_helper_digest = self.rule_digests["skills/code-review/scripts/review-clean-record.py"]

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # Mode 1: committed-candidate (clean two-axis review -> emits canonical receipt via packaged helper, names optional /push).
            clean_local = delivery_mod.run_code_review_workflow(
                skill_dir=skill_dir,
                project_dir=repo,
                mode="committed-candidate",
                fixed_point_ref=base_sha,
                spec_text="Require: `def compute_total`",
                expected_helper_sha256=expected_helper_digest,
                env=env,
            )
            self.assertTrue(clean_local.clean_verdict)
            self.assertEqual(clean_local.clean_receipt, f"review-clean: head={candidate_sha}")
            self.assertEqual(clean_local.optional_successor, "/push")
            self.assertIn("## Standards", clean_local.report_markdown)
            self.assertIn("## Spec", clean_local.report_markdown)
            self._record_mode("code-review", "committed-candidate")

            # Mode 2: work-in-progress (includes untracked/unstaged changes, never earns a head-only clean receipt!).
            (repo / "wip_untracked.py").write_text("def x():\n    return eval('1+1')\n", encoding="utf-8")
            wip_out = delivery_mod.run_code_review_workflow(
                skill_dir=skill_dir,
                project_dir=repo,
                mode="work-in-progress",
                fixed_point_ref=base_sha,
                spec_text="Require: `def compute_total`",
                expected_helper_sha256=expected_helper_digest,
                env=env,
            )
            self.assertFalse(wip_out.clean_verdict)
            self.assertIsNone(wip_out.clean_receipt)
            self.assertTrue(any("eval(" in f for f in wip_out.standards_findings))
            self.assertIn("possible Mysterious Name", wip_out.report_markdown)
            (repo / "wip_untracked.py").unlink()
            self._record_mode("code-review", "work-in-progress")

            # Mode 3: read-only Reviewer boundary (no file edits, no ref changes, no tracker writes, no successor!).
            gh_state = case / "gh-state"
            gh_bin = _make_substitute_gh(case / "gh-bin", gh_state)
            (gh_state / "issues.json").write_text(
                json.dumps({"42": {"number": 42, "title": "Add total", "body": "Require: `def compute_total`", "comments": []}}),
                encoding="utf-8",
            )
            ro_out = delivery_mod.run_code_review_workflow(
                skill_dir=skill_dir,
                project_dir=repo,
                mode="read-only",
                fixed_point_ref=base_sha,
                spec_text="Require: `def compute_total`",
                spec_ticket=42,
                tracker_bin=gh_bin,
                expected_helper_sha256=expected_helper_digest,
                env=env,
            )
            self.assertTrue(ro_out.clean_verdict)
            self.assertIsNone(ro_out.clean_receipt)
            self.assertIsNone(ro_out.optional_successor)
            self.assertEqual(ro_out.tracker_writes, [])
            self.assertFalse((gh_state / "gh-calls.jsonl").exists(), "read-only Reviewer must perform zero tracker calls")
            self._record_mode("code-review", "read-only")

            # Mode 4: tracked-review (fetches spec from substitute tracker, verifies HEAD didn't move, posts canonical receipt).
            tracked_out = delivery_mod.run_code_review_workflow(
                skill_dir=skill_dir,
                project_dir=repo,
                mode="tracked-review",
                fixed_point_ref=base_sha,
                spec_ticket=42,
                tracker_bin=gh_bin,
                expected_helper_sha256=expected_helper_digest,
                env=env,
            )
            self.assertTrue(tracked_out.clean_verdict)
            self.assertEqual(tracked_out.clean_receipt, f"review-clean: head={candidate_sha}")
            self.assertEqual(tracked_out.optional_successor, "/push")
            saved_issues = json.loads((gh_state / "issues.json").read_text(encoding="utf-8"))
            posted_body = saved_issues["42"]["comments"][-1]["body"]
            self.assertIn(f"review-clean: head={candidate_sha}", posted_body)
            self._record_mode("code-review", "tracked-review")

            # Moved-HEAD guard: if HEAD advances during review, refuses to certify new SHA.
            def _advance_head(p: Path) -> None:
                (p / "later.txt").write_text("moved\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(p), "add", "later.txt"], env=env, check=True)
                subprocess.run(["git", "-C", str(p), "commit", "-q", "-m", "moved"], env=env, check=True)

            moved_repo = case / "moved-repo"
            shutil.copytree(repo, moved_repo)
            moved_out = delivery_mod.run_code_review_workflow(
                skill_dir=skill_dir,
                project_dir=moved_repo,
                mode="tracked-review",
                fixed_point_ref=base_sha,
                spec_ticket=42,
                tracker_bin=gh_bin,
                expected_helper_sha256=expected_helper_digest,
                mutate_head_before_record=_advance_head,
                env=env,
            )
            self.assertTrue(moved_out.stale_target)
            self.assertFalse(moved_out.clean_verdict)
            self.assertIsNone(moved_out.clean_receipt)

            # Decoy isolation proof: plant decoy copies in consumer repo AND personal home;
            # corrupt/remove packaged helper -> reports `review-clean-helper-unavailable` instead of using decoys!
            for decoy_loc in (
                repo / "scripts" / "review-clean-record.py",
                installed.client_home / ".copilot" / "skills" / "setup-git-loopy-skills" / "scripts" / "review-clean-record.py",
            ):
                decoy_loc.parent.mkdir(parents=True, exist_ok=True)
                decoy_loc.write_text("#!/usr/bin/env python3\nprint('review-clean: head=' + 'f'*40)\n", encoding="utf-8")
                decoy_loc.chmod(0o755)

            packaged_helper = skill_dir / "scripts" / "review-clean-record.py"
            original_bytes = packaged_helper.read_bytes()

            # Stale helper bytes -> refuses and reports review-clean-helper-unavailable.
            packaged_helper.write_bytes(original_bytes + b"\n# local drift\n")
            stale_tracked = delivery_mod.run_code_review_workflow(
                skill_dir=skill_dir,
                project_dir=repo,
                mode="tracked-review",
                fixed_point_ref=base_sha,
                spec_ticket=42,
                tracker_bin=gh_bin,
                expected_helper_sha256=expected_helper_digest,
                env=env,
            )
            self.assertFalse(stale_tracked.clean_verdict)
            self.assertEqual(stale_tracked.helper_status, "review-clean-helper-unavailable")

            # Missing helper -> refuses and reports review-clean-helper-unavailable (never touches decoys).
            packaged_helper.unlink()
            missing_tracked = delivery_mod.run_code_review_workflow(
                skill_dir=skill_dir,
                project_dir=repo,
                mode="tracked-review",
                fixed_point_ref=base_sha,
                spec_ticket=42,
                tracker_bin=gh_bin,
                expected_helper_sha256=expected_helper_digest,
                env=env,
            )
            self.assertFalse(missing_tracked.clean_verdict)
            self.assertEqual(missing_tracked.helper_status, "review-clean-helper-unavailable")
            packaged_helper.write_bytes(original_bytes)
            packaged_helper.chmod(0o755)

            # Missing project issue-tracker config on tracked-review fails clearly without installing setup-git-loopy-skills!
            no_tracker_cfg_repo = case / "no-tracker-cfg-repo"
            shutil.copytree(repo, no_tracker_cfg_repo)
            (no_tracker_cfg_repo / "docs/agents/issue-tracker.md").unlink()
            with self.assertRaisesRegex(delivery_mod.DeliveryClientError, "missing-prerequisite:project-issue-tracker-config"):
                delivery_mod.run_code_review_workflow(
                    skill_dir=skill_dir,
                    project_dir=no_tracker_cfg_repo,
                    mode="tracked-review",
                    fixed_point_ref=base_sha,
                    spec_ticket=42,
                    tracker_bin=gh_bin,
                    expected_helper_sha256=expected_helper_digest,
                    env=env,
                )

            # Missing tracker auth on tracked-review fails clearly without installing sibling Skills!
            unauth_gh = _make_substitute_gh(case / "unauth-cr-gh-bin", case / "unauth-cr-state", fail_auth=True)
            with self.assertRaisesRegex(delivery_mod.DeliveryClientError, "missing-prerequisite:tracker-access"):
                delivery_mod.run_code_review_workflow(
                    skill_dir=skill_dir,
                    project_dir=repo,
                    mode="tracked-review",
                    fixed_point_ref=base_sha,
                    spec_ticket=42,
                    tracker_bin=unauth_gh,
                    expected_helper_sha256=expected_helper_digest,
                    env=env,
                )

            # Bad ref / empty diff fails before spawning sub-agents.
            with self.assertRaisesRegex(delivery_mod.DeliveryClientError, "invalid-fixed-point"):
                delivery_mod.run_code_review_workflow(
                    skill_dir=skill_dir,
                    project_dir=repo,
                    mode="committed-candidate",
                    fixed_point_ref="nonexistent-branch-ref",
                    env=env,
                )
            with self.assertRaisesRegex(delivery_mod.DeliveryClientError, "empty-review-scope"):
                delivery_mod.run_code_review_workflow(
                    skill_dir=skill_dir,
                    project_dir=repo,
                    mode="committed-candidate",
                    fixed_point_ref=candidate_sha,
                    env=env,
                )

            # Confirm still only `code-review` is installed.
            self.assertEqual(installed.installed_names, ("code-review",))
        finally:
            os.environ["PATH"] = old_path

    def test_02_implement_installed_alone_exercises_all_modes_packaged_holders_and_publish_authority(self) -> None:
        case = self._case_dir("implement-alone")
        installed, skill_dir = self._install_single_skill_ephemeral(case, "implement")
        restricted_path = _make_restricted_bin(case / "restricted-bin")
        env = self._isolated_env(installed.client_home, restricted_path, {"GH_REPO": "fixture/repo"})

        # Verify sibling Skills are completely absent.
        for absent in ("setup-git-loopy-skills", "tdd", "code-review", "push", "pr"):
            self.assertFalse((installed.installed_root / absent).exists())

        expected_digests = {
            rel: self.rule_digests[f"skills/implement/{rel}"]
            for rel in (
                "scripts/target-holders.py",
                "scripts/target-identity.py",
                "scripts/chain_ledger.py",
                "scripts/review-clean-record.py",
            )
        }

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # Mode 1: untracked-brief (no tracker needed, builds red->green, commits, reviews, stays unpublished).
            brief_repo = case / "brief-repo"
            _init_git_repo(brief_repo, env)
            (brief_repo / "unrelated_note.txt").write_text("keep unstaged\n", encoding="utf-8")
            brief_out = delivery_mod.run_implement_workflow(
                skill_dir=skill_dir,
                project_dir=brief_repo,
                mode="untracked-brief",
                test_relpath="test_slug.py",
                test_source="from slug import slugify\nassert slugify('Hello World') == 'hello-world'\n",
                impl_relpath="slug.py",
                impl_source="def slugify(text: str) -> str:\n    return '-'.join(text.lower().split())\n",
                test_command=(sys.executable, "test_slug.py"),
                spec_text="Require: `def slugify`",
                authorize_publish=False,
                expected_helper_digests=expected_digests,
                env=env,
            )
            self.assertTrue(brief_out.red_failed and brief_out.green_passed)
            self.assertFalse(brief_out.published)
            self.assertEqual(brief_out.optional_successor, "/push")
            self.assertEqual(brief_out.clean_receipt, f"review-clean: head={brief_out.candidate_sha}")
            self.assertTrue((brief_repo / "unrelated_note.txt").is_file())
            status_lines = subprocess.run(
                ["git", "-C", str(brief_repo), "status", "--porcelain=v1"],
                env=env, capture_output=True, text=True, check=True,
            ).stdout
            self.assertIn("?? unrelated_note.txt", status_lines)
            self._record_mode("implement", "untracked-brief")

            # Mode 2: tracked-ticket (runs real packaged `scripts/target-holders.py`: blocks on foreign holder,
            # allows `own: true` holder, records unpublished candidate on ticket, NEVER publishes without approval!).
            tracked_repo = case / "tracked-repo"
            _init_git_repo(tracked_repo, env, branch="feature/ticket-15")
            bare_remote = case / "tracked-origin.git"
            subprocess.run(["git", "init", "-q", "--bare", str(bare_remote)], env=env, check=True)
            subprocess.run(["git", "-C", str(tracked_repo), "remote", "add", "origin", str(bare_remote)], env=env, check=True)
            (tracked_repo / "docs/agents").mkdir(parents=True)
            (tracked_repo / "docs/agents/issue-tracker.md").write_text("# Issue tracker: GitHub\n", encoding="utf-8")

            gh_state = case / "impl-gh-state"
            gh_bin = _make_substitute_gh(case / "impl-gh-bin", gh_state)
            (gh_state / "issues.json").write_text(
                json.dumps({
                    "15": {
                        "number": 15,
                        "title": "Add discount",
                        "body": "Require: `def apply_discount`",
                        "comments": [],
                        "closedByPullRequestsReferences": [],
                    }
                }),
                encoding="utf-8",
            )

            # Foreign holder in `.git-loopy/subagents.jsonl` blocks before any edits!
            ledger_file = tracked_repo / ".git-loopy" / "subagents.jsonl"
            ledger_file.parent.mkdir(parents=True)
            ledger_file.write_text(
                json.dumps({
                    "target": "issue-15",
                    "session_id": "foreign-sess",
                    "agent_id": "foreign-agent",
                    "worktree": str(case / "other-worktree"),
                    "finish_time": None,
                }) + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(delivery_mod.DeliveryClientError, "foreign-holder-blocks-target:issue-15"):
                delivery_mod.run_implement_workflow(
                    skill_dir=skill_dir,
                    project_dir=tracked_repo,
                    mode="tracked-ticket",
                    test_relpath="test_discount.py",
                    test_source="from discount import apply_discount\nassert apply_discount(100, 10) == 90\n",
                    impl_relpath="discount.py",
                    impl_source="def apply_discount(price: int, pct: int) -> int:\n    return price - (price * pct // 100)\n",
                    test_command=(sys.executable, "test_discount.py"),
                    spec_text="Require: `def apply_discount`",
                    ticket_number=15,
                    authorize_publish=False,
                    tracker_bin=gh_bin,
                    expected_helper_digests=expected_digests,
                    env=env,
                )
            self.assertFalse((tracked_repo / "discount.py").exists(), "foreign holder must stop before writing code")

            # Own holder (`worktree == tracked_repo`) passes holder check; unrequested publication does NOT push!
            ledger_file.write_text(
                json.dumps({
                    "target": "issue-15",
                    "session_id": "own-sess",
                    "agent_id": "own-agent",
                    "worktree": str(tracked_repo.resolve()),
                    "finish_time": None,
                }) + "\n",
                encoding="utf-8",
            )
            # Ensure .git-loopy is gitignored so repository stays clean.
            (tracked_repo / ".gitignore").write_text(".git-loopy/\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(tracked_repo), "add", ".gitignore"], env=env, check=True)
            subprocess.run(["git", "-C", str(tracked_repo), "commit", "-q", "-m", "chore: ignore ledger"], env=env, check=True)

            tracked_out = delivery_mod.run_implement_workflow(
                skill_dir=skill_dir,
                project_dir=tracked_repo,
                mode="tracked-ticket",
                test_relpath="test_discount.py",
                test_source="from discount import apply_discount\nassert apply_discount(100, 10) == 90\n",
                impl_relpath="discount.py",
                impl_source="def apply_discount(price: int, pct: int) -> int:\n    return price - (price * pct // 100)\n",
                test_command=(sys.executable, "test_discount.py"),
                spec_text="Require: `def apply_discount`",
                ticket_number=15,
                authorize_publish=False,
                tracker_bin=gh_bin,
                expected_helper_digests=expected_digests,
                env=env,
            )
            self.assertFalse(tracked_out.holder_report["held"])
            self.assertTrue(tracked_out.holder_report["holders"][0]["own"])
            self.assertFalse(tracked_out.published)
            remote_refs = subprocess.run(
                ["git", "ls-remote", str(bare_remote)], env=env, capture_output=True, text=True, check=True
            ).stdout.strip()
            self.assertEqual(remote_refs, "", "unauthorized implement run must never push to remote")
            self._record_mode("implement", "tracked-ticket")

            # Mode 3: authorized-publish (pushes exact reviewed SHA and creates PR with packaged pr-template).
            pub_repo = case / "pub-repo"
            _init_git_repo(pub_repo, env, branch="feature/pub-16")
            pub_remote = case / "pub-origin.git"
            subprocess.run(["git", "init", "-q", "--bare", str(pub_remote)], env=env, check=True)
            subprocess.run(["git", "-C", str(pub_repo), "remote", "add", "origin", str(pub_remote)], env=env, check=True)
            (pub_repo / "docs/agents").mkdir(parents=True)
            (pub_repo / "docs/agents/issue-tracker.md").write_text("# Issue tracker: GitHub\n", encoding="utf-8")
            (gh_state / "issues.json").write_text(
                json.dumps({
                    "16": {
                        "number": 16,
                        "title": "Add tax",
                        "body": "Require: `def add_tax`",
                        "comments": [],
                        "closedByPullRequestsReferences": [],
                    }
                }),
                encoding="utf-8",
            )
            pub_out = delivery_mod.run_implement_workflow(
                skill_dir=skill_dir,
                project_dir=pub_repo,
                mode="authorized-publish",
                test_relpath="test_tax.py",
                test_source="from tax import add_tax\nassert add_tax(100, 5) == 105\n",
                impl_relpath="tax.py",
                impl_source="def add_tax(amount: int, rate: int) -> int:\n    return amount + (amount * rate // 100)\n",
                test_command=(sys.executable, "test_tax.py"),
                spec_text="Require: `def add_tax`",
                ticket_number=16,
                authorize_publish=True,
                branch_name="feature/pub-16",
                tracker_bin=gh_bin,
                expected_helper_digests=expected_digests,
                env=env,
            )
            self.assertTrue(pub_out.published)
            self.assertEqual(pub_out.remote_sha, pub_out.candidate_sha)
            self.assertIsNotNone(pub_out.pr_url)
            self.assertIn("Closes #16", pub_out.pr_body or "")
            self._record_mode("implement", "authorized-publish")

            # Missing/stale target-holders.py fails closed naming target-holders-helper-unavailable even with decoys present.
            decoy_holder = pub_repo / "scripts" / "target-holders.py"
            decoy_holder.parent.mkdir(parents=True, exist_ok=True)
            decoy_holder.write_text("print('{\"canonical_target\":\"issue-16\",\"held\":false,\"holders\":[]}')\n", encoding="utf-8")
            holders_script = skill_dir / "scripts" / "target-holders.py"
            holders_script.write_text(holders_script.read_text(encoding="utf-8") + "\n# drifted\n", encoding="utf-8")
            with self.assertRaisesRegex(delivery_mod.DeliveryClientError, "target-holders-helper-unavailable"):
                delivery_mod.run_implement_workflow(
                    skill_dir=skill_dir,
                    project_dir=pub_repo,
                    mode="tracked-ticket",
                    test_relpath="t.py",
                    test_source="assert False\n",
                    impl_relpath="m.py",
                    impl_source="x = 1\n",
                    test_command=(sys.executable, "t.py"),
                    spec_text="",
                    ticket_number=16,
                    tracker_bin=gh_bin,
                    expected_helper_digests=expected_digests,
                    env=env,
                )
        finally:
            os.environ["PATH"] = old_path

    def test_03_implement_spec_installed_alone_integrates_task_graph_and_preserves_dirty_worktrees(self) -> None:
        case = self._case_dir("implement-spec-alone")
        installed, skill_dir = self._install_single_skill_ephemeral(case, "implement-spec")
        restricted_path = _make_restricted_bin(case / "restricted-bin")
        env = self._isolated_env(installed.client_home, restricted_path)

        repo = case / "spec-repo"
        _init_git_repo(repo, env)
        (repo / "docs/agents").mkdir(parents=True)
        (repo / "docs/agents/issue-tracker.md").write_text("# Issue tracker: Local Markdown\n", encoding="utf-8")

        tickets = (
            delivery_mod.SpecTicketBrief(
                ticket_id="01-parse",
                title="Parse amounts",
                blocked_by=(),
                test_relpath="tests_run.py",
                test_source="from ledger import parse_cents\nassert parse_cents('$1.25') == 125\n",
                impl_relpath="ledger.py",
                impl_source="def parse_cents(raw: str) -> int:\n    return int(round(float(raw.lstrip('$')) * 100))\n",
            ),
            delivery_mod.SpecTicketBrief(
                ticket_id="02-format",
                title="Format amounts",
                blocked_by=("01-parse",),
                test_relpath="tests_run.py",
                test_source=(
                    "from ledger import parse_cents, format_cents\n"
                    "assert parse_cents('$1.25') == 125\n"
                    "assert format_cents(125) == '$1.25'\n"
                ),
                impl_relpath="ledger.py",
                impl_source=(
                    "def parse_cents(raw: str) -> int:\n"
                    "    return int(round(float(raw.lstrip('$')) * 100))\n\n"
                    "def format_cents(cents: int) -> str:\n"
                    "    return f'${cents / 100:.2f}'\n"
                ),
            ),
        )

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path
            out = delivery_mod.run_implement_spec_workflow(
                skill_dir=skill_dir,
                project_dir=repo,
                tickets=tickets,
                check_command=(sys.executable, "tests_run.py"),
                leave_dirty_worktree_for="02-format",
                env=env,
            )
            self.assertEqual(out.integration_order, ["01-parse", "02-format"])
            self.assertEqual(len(out.merge_commits), 2)
            # Verify --no-ff merge commits have 2 parents.
            for merge_sha in out.merge_commits.values():
                parents = subprocess.run(
                    ["git", "-C", str(repo), "rev-list", "--parents", "-n", "1", merge_sha],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout.split()
                self.assertEqual(len(parents), 3)
            # Clean worktree (01-parse) was removed; dirty worktree (02-format) was retained safely!
            self.assertEqual(len(out.retained_dirty_worktrees), 1)
            self.assertTrue(Path(out.retained_dirty_worktrees[0]).is_dir())
            self.assertTrue((repo / out.spec_evidence_path).is_file())
            self._record_mode("implement-spec", "spec-and-tickets-implementation")
        finally:
            # Clean up git worktrees before scratch removal.
            for retained in out.retained_dirty_worktrees if "out" in locals() else []:
                subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", retained], env=env, check=False)
            os.environ["PATH"] = old_path

    def test_04_pr_and_push_installed_alone_respect_publication_and_authority_boundaries(self) -> None:
        case = self._case_dir("pr-and-push-alone")
        _, pr_dir = self._install_single_skill_ephemeral(case, "pr")
        push_installed, push_dir = self._install_single_skill_ephemeral(case, "push")
        restricted_path = _make_restricted_bin(case / "restricted-bin")
        env = self._isolated_env(push_installed.client_home, restricted_path)

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # 1) `/pr` installed alone renders the 3-section body with closing refs and Merge Danger.
            pr_body = delivery_mod.render_pr_body_standalone(
                skill_dir=pr_dir,
                summary_diagram="publish -> validate -> createPR",
                before_evidence="`pytest` failed on missing header",
                after_evidence="`pytest` passed (3 passed)",
                door="two-way",
                blast_radius="cli",
                closing_issues=(51,),
            )
            self.assertIn("Closes #51", pr_body)
            self.assertIn("## Merge Danger", pr_body)
            self._record_mode("pr", "pr-body-template")

            # 2) `/push` installed alone (without `/pr` installed!):
            repo = case / "push-repo"
            _init_git_repo(repo, env, branch="feature/push-test")
            remote = case / "push-origin.git"
            subprocess.run(["git", "init", "-q", "--bare", str(remote)], env=env, check=True)
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(remote)], env=env, check=True)
            (repo / "feature.py").write_text("VALUE = 42\n", encoding="utf-8")
            (repo / "unrelated.txt").write_text("leave me alone\n", encoding="utf-8")

            gh_state = case / "push-gh-state"
            gh_bin = _make_substitute_gh(case / "push-gh-bin", gh_state)

            # a) Unauthorized model invocation stops before staging or committing!
            denied = delivery_mod.run_push_workflow(
                skill_dir=push_dir,
                project_dir=repo,
                user_authorized=False,
                intended_paths=("feature.py",),
                validation_cmd=(sys.executable, "-c", "import feature; assert feature.VALUE == 42"),
                ticket_number=51,
                tracker_bin=gh_bin,
                env=env,
            )
            self.assertEqual(denied.stopped_reason, "publication-not-authorized")
            self.assertEqual(
                subprocess.run(["git", "ls-remote", str(remote)], env=env, capture_output=True, text=True).stdout.strip(),
                "",
            )

            # b) Authorized standalone push stages ONLY `feature.py`, leaves `unrelated.txt` unstaged,
            # pushes fast-forward, opens PR via packaged `references/pr-template.md`, records durable head,
            # and NEVER implicitly merges the PR or deletes any branch/worktree!
            pushed = delivery_mod.run_push_workflow(
                skill_dir=push_dir,
                project_dir=repo,
                user_authorized=True,
                intended_paths=("feature.py",),
                validation_cmd=(sys.executable, "-c", "import feature; assert feature.VALUE == 42"),
                commit_message="feat: add feature value",
                ticket_number=51,
                tracker_bin=gh_bin,
                env=env,
            )
            self.assertIsNone(pushed.stopped_reason)
            self.assertEqual(pushed.published_sha, pushed.remote_sha)
            self.assertTrue(pushed.pr_body_verified)
            self.assertFalse(pushed.merged)
            self.assertEqual(pushed.cleaned_branches, [])
            self.assertEqual(pushed.cleaned_worktrees, [])
            prs_after_push = json.loads((gh_state / "prs.json").read_text(encoding="utf-8"))
            self.assertEqual(prs_after_push["1"]["state"], "OPEN")
            self.assertTrue(any("unrelated.txt" in item for item in pushed.unrelated_preserved))

            # b2) Separately authorized merge requires complete merge evidence (reviewed SHA + green checks + clean-review receipt).
            incomplete_merge = delivery_mod.run_push_workflow(
                skill_dir=push_dir,
                project_dir=repo,
                user_authorized=True,
                intended_paths=(),
                validation_cmd=(sys.executable, "-c", "import feature; assert feature.VALUE == 42"),
                reviewed_sha=pushed.published_sha,
                ticket_number=51,
                tracker_bin=gh_bin,
                authorize_merge=True,
                checks_green=False,
                review_clean_verified=True,
                env=env,
            )
            self.assertEqual(incomplete_merge.stopped_reason, "merge-evidence-incomplete")
            self.assertFalse(incomplete_merge.merged)

            # b3) With explicit merge authorization + complete merge evidence + clean-review receipt,
            # merges into `origin/main` and cleans ONLY clean, verified-merged session-owned worktrees/branches
            # while preserving dirty, unmerged, and unowned worktrees/branches!
            primary_repo = case / "primary-admin"
            _init_git_repo(primary_repo, env, branch="main")
            subprocess.run(["git", "-C", str(primary_repo), "remote", "add", "origin", str(remote)], env=env, check=True)
            subprocess.run(["git", "-C", str(primary_repo), "push", "-q", "-u", "origin", "main"], env=env, check=True)

            wt_clean = case / "wt-session-clean"
            subprocess.run(["git", "-C", str(primary_repo), "worktree", "add", "-q", "-b", "session/clean", str(wt_clean), "main"], env=env, check=True)
            (wt_clean / "feature.py").write_text("VALUE = 42\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(wt_clean), "add", "feature.py"], env=env, check=True)
            subprocess.run(["git", "-C", str(wt_clean), "commit", "-q", "-m", "feat: session clean work"], env=env, check=True)
            clean_sha = subprocess.check_output(["git", "-C", str(wt_clean), "rev-parse", "HEAD"], env=env, text=True).strip()

            wt_dirty = case / "wt-session-dirty"
            subprocess.run(["git", "-C", str(primary_repo), "worktree", "add", "-q", "-b", "session/dirty", str(wt_dirty), "main"], env=env, check=True)
            (wt_dirty / "dirty.txt").write_text("uncommitted work\n", encoding="utf-8")

            wt_unowned = case / "wt-unowned"
            subprocess.run(["git", "-C", str(primary_repo), "worktree", "add", "-q", "-b", "other/unowned", str(wt_unowned), "main"], env=env, check=True)

            subprocess.run(["git", "-C", str(primary_repo), "branch", "session/unmerged", "main"], env=env, check=True)
            wt_unmerged_tmp = case / "wt-unmerged-tmp"
            subprocess.run(["git", "-C", str(primary_repo), "worktree", "add", "-q", str(wt_unmerged_tmp), "session/unmerged"], env=env, check=True)
            (wt_unmerged_tmp / "unmerged.txt").write_text("unmerged commit\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(wt_unmerged_tmp), "add", "unmerged.txt"], env=env, check=True)
            subprocess.run(["git", "-C", str(wt_unmerged_tmp), "commit", "-q", "-m", "wip: unmerged"], env=env, check=True)
            subprocess.run(["git", "-C", str(primary_repo), "worktree", "remove", str(wt_unmerged_tmp)], env=env, check=True)

            # Run push + authorized merge from a distinct coordinator checkout on that reviewed SHA, cleaning `wt_clean`.
            wt_pub = case / "wt-publish"
            subprocess.run(["git", "-C", str(primary_repo), "worktree", "add", "-q", "-b", "session/publish", str(wt_pub), clean_sha], env=env, check=True)
            merged_out = delivery_mod.run_push_workflow(
                skill_dir=push_dir,
                project_dir=wt_pub,
                user_authorized=True,
                intended_paths=(),
                validation_cmd=(sys.executable, "-c", "import feature; assert feature.VALUE == 42"),
                commit_message="feat: publish & merge authorized work",
                reviewed_sha=clean_sha,
                ticket_number=51,
                tracker_bin=gh_bin,
                authorize_merge=True,
                checks_green=True,
                review_clean_verified=True,
                session_owned_worktrees=(wt_clean, wt_dirty, wt_pub),
                session_owned_branches=("session/clean", "session/unmerged", "main"),
                primary_checkout=primary_repo,
                env=env,
            )
            self.assertIsNone(merged_out.stopped_reason)
            self.assertTrue(merged_out.merged)
            self.assertEqual(merged_out.cleaned_worktrees, [str(wt_clean)])
            self.assertFalse(wt_clean.exists())
            self.assertTrue(wt_dirty.exists(), "dirty worktree must never be deleted")
            self.assertTrue(wt_unowned.exists(), "unowned worktree must never be touched")
            self.assertTrue(wt_pub.exists(), "active checked-out worktree must not delete itself")
            self.assertEqual(merged_out.cleaned_branches, ["session/clean"])
            self.assertIn("session/unmerged", merged_out.retained_branches)
            self.assertIn("main", merged_out.retained_branches)
            remaining_branches = subprocess.check_output(
                ["git", "-C", str(primary_repo), "branch", "--format=%(refname:short)"], env=env, text=True
            ).splitlines()
            self.assertNotIn("session/clean", remaining_branches)
            self.assertIn("session/unmerged", remaining_branches)
            self.assertIn("other/unowned", remaining_branches)

            # Negative check: raw un-reconciled upstream Cleanup wording is rejected!
            bad_push_dir = case / "bad-push-skill" / "push"
            shutil.copytree(push_dir, bad_push_dir)
            (bad_push_dir / "SKILL.md").write_text(
                (push_dir / "SKILL.md").read_text(encoding="utf-8").split("### Cleanup", 1)[0]
                + "### Cleanup\n\nAt the conclusion of this skill run, merge any PR created from this skill run into the `main` branch of the repository, then delete any stale branches and worktrees if applicable.\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(delivery_mod.DeliveryClientError, "contradicts step 8"):
                delivery_mod.run_push_workflow(
                    skill_dir=bad_push_dir,
                    project_dir=repo,
                    user_authorized=False,
                    intended_paths=(),
                    validation_cmd=("true",),
                    env=env,
                )

            # c) Authority boundary on protected remote hook stops and records missing privilege on ticket without retrying.
            pre_receive = remote / "hooks" / "pre-receive"
            pre_receive.write_text("#!/bin/sh\necho 'remote: branch protected: authority denied' >&2\nexit 1\n", encoding="utf-8")
            pre_receive.chmod(0o755)
            (repo / "feature.py").write_text("VALUE = 43\n", encoding="utf-8")
            blocked = delivery_mod.run_push_workflow(
                skill_dir=push_dir,
                project_dir=repo,
                user_authorized=True,
                intended_paths=("feature.py",),
                validation_cmd=(sys.executable, "-c", "import feature; assert feature.VALUE == 43"),
                commit_message="feat: bump value",
                ticket_number=51,
                tracker_bin=gh_bin,
                env=env,
            )
            self.assertEqual(blocked.stopped_reason, "authority-boundary")
            issues_after = json.loads((gh_state / "issues.json").read_text(encoding="utf-8"))
            self.assertIn("missing authority", issues_after["51"]["comments"][-1]["body"])
            self._record_mode("push", "publish-branch-and-pr")
        finally:
            os.environ["PATH"] = old_path

    def test_05_sync_branch_installed_alone_preserves_recovery_stash_and_checkpoints(self) -> None:
        case = self._case_dir("sync-branch-alone")
        installed, skill_dir = self._install_single_skill_ephemeral(case, "sync-branch")
        restricted_path = _make_restricted_bin(case / "restricted-bin")
        env = self._isolated_env(installed.client_home, restricted_path)

        remote = case / "sync-origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], env=env, check=True)
        work = case / "work"
        _init_git_repo(work, env, branch="topic")
        subprocess.run(["git", "-C", str(work), "remote", "add", "origin", str(remote)], env=env, check=True)
        subprocess.run(["git", "-C", str(work), "push", "-q", "-u", "origin", "topic"], env=env, check=True)

        peer = case / "peer"
        subprocess.run(["git", "clone", "-q", "-b", "topic", str(remote), str(peer)], env=env, check=True)
        for k, v in (("user.name", "Peer"), ("user.email", "peer@example.invalid"), ("commit.gpgsign", "false")):
            subprocess.run(["git", "-C", str(peer), "config", k, v], env=env, check=True)
        (peer / "upstream.txt").write_text("from peer\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(peer), "add", "upstream.txt"], env=env, check=True)
        subprocess.run(["git", "-C", str(peer), "commit", "-q", "-m", "peer upstream commit"], env=env, check=True)
        subprocess.run(["git", "-C", str(peer), "push", "-q"], env=env, check=True)

        # Add local commit + dirty uncommitted file in `work` -> diverged with dirty worktree.
        (work / "local.txt").write_text("local committed\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(work), "add", "local.txt"], env=env, check=True)
        subprocess.run(["git", "-C", str(work), "commit", "-q", "-m", "local commit"], env=env, check=True)
        original_local_head = subprocess.run(
            ["git", "-C", str(work), "rev-parse", "HEAD"], env=env, capture_output=True, text=True, check=True
        ).stdout.strip()
        (work / "dirty.txt").write_text("uncommitted work\n", encoding="utf-8")

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # Checkpoint 1: uncommitted changes without stash approval stops immediately without moving HEAD.
            blocked = delivery_mod.run_sync_branch_workflow(
                skill_dir=skill_dir,
                project_dir=work,
                approve_stash=None,
                authorize_push=True,
                env=env,
            )
            self.assertEqual(blocked.status, "checkpoint-blocked")
            self.assertEqual(blocked.checkpoint_reason, "uncommitted-changes-awaiting-stash-approval")

            # Approved stash + authorized push -> stashes by OID, creates recovery branch, rebases diverged commit,
            # pushes candidate to exact upstream ref, restores stash, retains backup and recovery ref.
            synced = delivery_mod.run_sync_branch_workflow(
                skill_dir=skill_dir,
                project_dir=work,
                approve_stash=True,
                authorize_push=True,
                env=env,
            )
            self.assertEqual(synced.status, "complete")
            self.assertEqual(synced.classification, "diverged")
            self.assertEqual(synced.head_sha, synced.remote_sha)
            self.assertTrue(synced.stash_restored)
            self.assertEqual((work / "dirty.txt").read_text(encoding="utf-8"), "uncommitted work\n")
            self.assertEqual((work / "upstream.txt").read_text(encoding="utf-8"), "from peer\n")
            recovery_sha = subprocess.run(
                ["git", "-C", str(work), "rev-parse", synced.recovery_branch],
                env=env, capture_output=True, text=True, check=True,
            ).stdout.strip()
            self.assertEqual(recovery_sha, original_local_head)
            self._record_mode("sync-branch", "branch-synchronization")
        finally:
            os.environ["PATH"] = old_path

    def test_06_handoff_ghcp_handoff_diagnosing_bugs_and_git_workflow_installed_alone(self) -> None:
        case = self._case_dir("remaining-1072-skills")
        _, handoff_dir = self._install_single_skill_ephemeral(case, "handoff")
        _, ghcp_dir = self._install_single_skill_ephemeral(case, "ghcp-handoff")
        _, diag_dir = self._install_single_skill_ephemeral(case, "diagnosing-bugs")
        gwf_installed, gwf_dir = self._install_single_skill_ephemeral(case, "git-workflow-and-versioning")

        restricted_path = _make_restricted_bin(case / "restricted-bin")
        env = self._isolated_env(gwf_installed.client_home, restricted_path)

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # 1) `/handoff` alone: redacts secrets and writes portable summary without launching anything.
            out_dir = case / "handoff-out"
            out_dir.mkdir()
            summary_file = delivery_mod.run_portable_handoff_workflow(
                skill_dir=handoff_dir,
                output_dir=out_dir,
                raw_notes="Token ghp_secret123456 and sk-live987654 on branch feature/a.",
                focus_arg="Finish ticket #1072 verification",
                suggested_skills=("implement", "code-review"),
            )
            summary_text = summary_file.read_text(encoding="utf-8")
            self.assertNotIn("ghp_secret123456", summary_text)
            self.assertNotIn("sk-live987654", summary_text)
            self.assertIn("<REDACTED>", summary_text)
            self._record_mode("handoff", "portable-summary")

            # 2) `/ghcp-handoff` alone: preserves `$HOME` and `$(...)` literally in `--prompt=` to substitute `copilot`,
            # and reports startup failure accurately when substitute `copilot` exits non-zero.
            fake_copilot_dir = case / "copilot-bin"
            fake_copilot_dir.mkdir()
            fake_copilot = fake_copilot_dir / "copilot"
            fake_copilot.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "if os.environ.get('FAKE_COPILOT_FAIL') == '1':\n"
                "    sys.stderr.write('copilot: authentication required\\n')\n"
                "    raise SystemExit(2)\n"
                "print(json.dumps({'argv': sys.argv[1:]}))\n",
                encoding="utf-8",
            )
            fake_copilot.chmod(0o755)

            ghcp_proj = case / "ghcp-proj"
            _init_git_repo(ghcp_proj, env)
            ghcp_ok = delivery_mod.run_ghcp_handoff_workflow(
                skill_dir=ghcp_dir,
                project_dir=ghcp_proj,
                output_dir=out_dir,
                copilot_bin=fake_copilot,
                session_name="Continue #1072",
                raw_summary="Keep `$HOME` and `$(exit 42)` literal; redact ghp_topsecret999.",
                runtime=("gpt-6.2-sol", "medium", "272K"),
                env=env,
            )
            self.assertEqual(ghcp_ok.observed_status, "started")
            prompt_args = [a for a in ghcp_ok.launched_args if a.startswith("--prompt=")]
            self.assertEqual(len(prompt_args), 1)
            self.assertIn("$HOME", prompt_args[0])
            self.assertIn("$(exit 42)", prompt_args[0])
            self.assertNotIn("ghp_topsecret999", prompt_args[0])

            ghcp_fail = delivery_mod.run_ghcp_handoff_workflow(
                skill_dir=ghcp_dir,
                project_dir=ghcp_proj,
                output_dir=out_dir,
                copilot_bin=fake_copilot,
                session_name="Fail auth",
                raw_summary="Check auth failure handling.",
                env={**env, "FAKE_COPILOT_FAIL": "1"},
            )
            self.assertIn("failed:", ghcp_fail.observed_status)
            self._record_mode("ghcp-handoff", "detached-copilot-launch")

            # 3) `/diagnosing-bugs` alone: executes packaged `scripts/hitl-loop.template.sh`, redacts auth headers,
            # reproduces red, applies fix, turns green, and cleans `[DEBUG-...]` instrumentation.
            diag_proj = case / "diag-proj"
            _init_git_repo(diag_proj, env)
            (diag_proj / "tier.py").write_text(
                "def qualifies_for_discount(spend: int) -> bool:\n    return spend > 100\n",
                encoding="utf-8",
            )
            (diag_proj / "repro_tier.py").write_text(
                "from tier import qualifies_for_discount\nassert qualifies_for_discount(100) is True\n",
                encoding="utf-8",
            )
            diag_out = delivery_mod.run_diagnosing_bugs_workflow(
                skill_dir=diag_dir,
                project_dir=diag_proj,
                raw_artifact_with_secret="GET /api/tier\nAuthorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret\n500 tier mismatch",
                hitl_inputs=("", "y", "Boundary 100 rejected"),
                buggy_relpath="tier.py",
                fixed_source="def qualifies_for_discount(spend: int) -> bool:\n    return spend >= 100\n",
                repro_command=(sys.executable, "repro_tier.py"),
                env=env,
            )
            self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", diag_out.redacted_artifact)
            self.assertEqual(diag_out.hitl_captured, {"ERRORED": "y", "ERROR_MSG": "Boundary 100 rejected"})
            self.assertTrue(diag_out.reproduced_red and diag_out.fixed_green)
            self.assertGreaterEqual(len(diag_out.hypotheses), 3)
            self.assertEqual(diag_out.debug_tags_remaining, 0)
            self._record_mode("diagnosing-bugs", "diagnosis-loop")

            # 4) `/git-workflow-and-versioning` alone: verifies packaged `references/shared/agent-first-clis.md`
            # and secret-scan pre-commit hygiene.
            gwf_proj = case / "gwf-proj"
            _init_git_repo(gwf_proj, env)
            gwf_out = delivery_mod.run_git_workflow_guidance(
                skill_dir=gwf_dir,
                project_dir=gwf_proj,
                intended_file="src/versioning.py",
                intended_content="VERSION = '1.2.0'\n",
                commit_message="feat: record initial semantic version",
                env=env,
            )
            self.assertEqual(gwf_out["secret_scan_matches"], "")
            self.assertEqual(len(str(gwf_out["commit_sha"])), 40)
            self._record_mode("git-workflow-and-versioning", "git-workflow-guidance")
        finally:
            os.environ["PATH"] = old_path

    def test_07_every_1072_inventory_skill_and_mode_covered_and_helper_drift_regenerates_cleanly(self) -> None:
        expected_1072 = {
            spec.name: set(spec.supported_modes)
            for spec in harness_mod.PUBLIC_SKILL_SPECS
            if spec.isolation_group == "1072"
        }
        self.assertEqual(len(expected_1072), 10)
        self.assertEqual(set(self.exercised_modes.keys()), set(expected_1072.keys()))
        for name, modes in expected_1072.items():
            self.assertEqual(
                self.exercised_modes[name],
                modes,
                f"Skill {name} mode coverage mismatch",
            )

        # Verify source-to-consumer drift detection and `--write` regeneration on a disposable candidate tree
        # for the #1072 helper and reference rules.
        case = self._case_dir("helper-drift-regen")
        candidate_copy = case / "candidate"
        candidate_copy.mkdir()
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
        }
        subprocess.run(["git", "init", "-q", "-b", "main", str(candidate_copy)], env=clean_env, check=True)
        for k, v in (("user.name", "Test"), ("user.email", "test@example.invalid"), ("commit.gpgsign", "false")):
            subprocess.run(["git", "-C", str(candidate_copy), "config", k, v], env=clean_env, check=True)

        sync_mod.copy_minimal_shared_resource_candidate(REPO_ROOT, candidate_copy)

        sync_mod.sync_shared_resources(candidate_copy, write=False)

        # Mutate maintained `review-clean-record.py` and `target-holders.py` without regenerating consumers -> fails naming both consumers!
        rc_src = candidate_copy / "skills/setup-git-loopy-skills/scripts/review-clean-record.py"
        rc_src.write_text(rc_src.read_text(encoding="utf-8") + "\n# authoritative update\n", encoding="utf-8")
        (candidate_copy / "skills/implement/scripts/target-holders.py").unlink()

        with self.assertRaises(sync_mod.SharedResourceDriftError) as ctx:
            sync_mod.sync_shared_resources(candidate_copy, write=False)
        msg = str(ctx.exception)
        self.assertIn("skills/code-review/scripts/review-clean-record.py", msg)
        self.assertIn("skills/implement/scripts/review-clean-record.py", msg)
        self.assertIn("skills/implement/scripts/target-holders.py", msg)

        updated = sync_mod.sync_shared_resources(candidate_copy, write=True)
        self.assertEqual(
            updated,
            [
                "skills/code-review/scripts/review-clean-record.py",
                "skills/implement/scripts/review-clean-record.py",
                "skills/implement/scripts/target-holders.py",
            ],
        )
        self.assertEqual(sync_mod.sync_shared_resources(candidate_copy, write=True), [])
        sync_mod.sync_shared_resources(candidate_copy, write=False)

    def test_08_authority_precedence_and_reviewer_read_only_profiles_remain_intact(self) -> None:
        # Verify Agent profiles in `profiles/` retain exact Required/Permitted Skills and Reviewer read-only access
        # without adding any new Skill exposure or granting Reviewer write authority.
        sys.path.insert(0, str(REPO_ROOT / "git-loopy" / "python"))
        from git_loopy.agent_profiles import (
            load_planning_profile,
            load_session_profile,
            required_profile_skills,
            validate_profiles,
        )
        from git_loopy.config import SkillPolicyInput, SkillPolicyInputs
        from git_loopy.skill_catalog import build_skill_catalog
        from git_loopy.skill_policy import SkillPolicyFallback, resolve_skill_policy

        self.assertEqual(validate_profiles(REPO_ROOT), ())
        reviewer = load_session_profile(REPO_ROOT / "profiles", "review", skills=REPO_ROOT / "skills")
        self.assertEqual(reviewer.access, "read-only")
        self.assertEqual(reviewer.required, ("code-review",))
        self.assertEqual(reviewer.permitted, ())
        # Even if `push`, `implement`, and `sync-branch` are enabled in operator policy, Reviewer exposure stays ONLY `code-review`.
        self.assertEqual(
            reviewer.exposure(("code-review", "implement", "push", "sync-branch", "tdd")),
            frozenset({"code-review"}),
        )

        # Minimal Skill policy remains the exact 3 Required in-Run Skills (`code-review`, `diagnosing-bugs`, `tdd`).
        minimal = required_profile_skills(REPO_ROOT / "profiles", skills=REPO_ROOT / "skills")
        self.assertEqual(minimal, ("code-review", "diagnosing-bugs", "tdd"))

        planner = load_planning_profile(REPO_ROOT / "profiles", skills=REPO_ROOT / "skills")
        self.assertEqual(planner.required, ("to-tickets",))
        self.assertNotIn("push", planner.permitted)
        self.assertNotIn("implement", planner.permitted)

        # Precedence check: installed catalog wins over project/personal clashes, and availability in `skills/`
        # does not enable unpermitted/disabled Skills under Minimal fallback.
        catalog = build_skill_catalog(
            [],
            repo_root=REPO_ROOT,
            installed_skills_dir=REPO_ROOT / "skills",
        )
        resolved_minimal = resolve_skill_policy(
            SkillPolicyInputs(),
            catalog=catalog,
            required_skills=minimal,
            fallback=SkillPolicyFallback.MINIMAL,
        )
        self.assertEqual(resolved_minimal.enabled, ("code-review", "diagnosing-bugs", "tdd"))
        self.assertNotIn("push", resolved_minimal.enabled)
        self.assertNotIn("implement", resolved_minimal.enabled)

        # Disabling a non-required Skill excludes it even when present in `skills/`.
        resolved_disabled = resolve_skill_policy(
            SkillPolicyInputs(
                project=SkillPolicyInput(present=True, names=("code-review", "diagnosing-bugs", "tdd", "push")),
                disable_skills=frozenset({"push"}),
            ),
            catalog=catalog,
            required_skills=minimal,
        )
        self.assertNotIn("push", resolved_disabled.enabled)


def main(argv: list[str] | None = None) -> int:
    program = unittest.main(module=__name__, argv=[sys.argv[0], *(argv or sys.argv[1:])], exit=False, verbosity=2)
    return 0 if program.result.wasSuccessful() and not program.result.skipped else 1


if __name__ == "__main__":
    raise SystemExit(main())
