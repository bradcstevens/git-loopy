#!/usr/bin/env python3
"""Offline execution fixtures plus checks of the instructions that consume them.

These are deterministic contract traces, not live skill or harness executions.
All git state and tracker responses stay in disposable fixture directories.
"""

import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
CHAIN = ROOT / "skills/setup-git-loopy-skills/scripts/chain.sh"
RECORD = ROOT / "scripts/review-clean-record.py"


def skill(name):
    return (ROOT / "skills" / name / "SKILL.md").read_text()


class ExecutionContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix="skill-execution-")
        cls.addClassCleanup(directory.cleanup)
        cls.fixture = Path(directory.name).resolve()

    def setUp(self):
        self.repo = self.fixture / self._testMethodName
        self.repo.mkdir()
        self.env = {
            **os.environ,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_EDITOR": "true",
            "GIT_TERMINAL_PROMPT": "0",
        }
        self.run_command("git", "init", "--quiet", "-b", "main")
        for key, value in (
            ("user.name", "Execution fixture"),
            ("user.email", "fixture@example.invalid"),
            ("core.hooksPath", str(self.repo / "no-hooks")),
        ):
            self.git("config", key, value)
        (self.repo / "behavior.txt").write_text("base\n")
        self.git("add", "behavior.txt")
        self.git("commit", "--quiet", "-m", "base")
        self.bin = self.repo / "bin"
        self.bin.mkdir()
        tracker = self.bin / "gh"
        tracker.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            "root = pathlib.Path(os.environ['EXECUTION_FIXTURE'])\n"
            "args = sys.argv[1:]\n"
            "with (root / 'tracker-calls.jsonl').open('a') as log:\n"
            "    log.write(json.dumps(args) + '\\n')\n"
            "if args[:2] == ['issue', 'view']:\n"
            "    if 'number' in args:\n"
            "        print(json.dumps({'number': 42}))\n"
            "    elif 'comments' in args:\n"
            "        print(json.dumps({'comments': [{'body': (root / 'review.txt').read_text()}]}))\n"
            "    else:\n"
            "        sys.exit('unexpected issue fields')\n"
            "elif args[:2] == ['pr', 'view']:\n"
            "    print(json.dumps({'isDraft': False, 'mergeable': 'MERGEABLE',\n"
            "        'headRefOid': (root / 'pr-head.txt').read_text().strip(),\n"
            "        'statusCheckRollup': [{'status': 'COMPLETED', 'conclusion': 'SUCCESS'}]}))\n"
            "else:\n"
            "    sys.exit('offline tracker refuses this operation: ' + repr(args))\n"
        )
        tracker.chmod(0o755)
        self.env.update({
            "EXECUTION_FIXTURE": str(self.repo),
            "CHAIN_TRACKER_BIN": str(tracker),
            "PATH": str(self.bin) + os.pathsep + self.env["PATH"],
        })

    def run_command(self, *args, check=True, input=None):
        result = subprocess.run(
            args, cwd=self.repo, env=self.env, input=input,
            capture_output=True, text=True, timeout=30,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def git(self, *args, **kwargs):
        return self.run_command("git", *args, **kwargs).stdout.strip()

    def plan(self, route):
        result = self.run_command(
            str(CHAIN), "plan", "--route", route, "--target", "issue-fixture",
            "--safety", "AFK-safe", "--agent", route[1:] + "-agent",
            "--model", "inherit", "--effort", "inherit", "--context-tier", "inherit",
            "--worktree", str(self.repo / "proposed"),
        )
        return json.loads(result.stdout)

    def test_model_invocation_does_not_enable_legacy_implementation_routes(self):
        frontmatter = skill("implement").split("---", 2)[1].splitlines()
        self.assertIn("disable-model-invocation: false", frontmatter)
        metadata = ROOT / "skills/implement/agents/openai.yaml"
        self.assertIn("  allow_implicit_invocation: true", metadata.read_text().splitlines())
        for route in ("/implement", "/implement-spec", "/handoff", "/ghcp-handoff"):
            with self.subTest(route=route):
                result = self.plan(route)
                self.assertEqual(result["reason"], "route-not-allowlisted")
        self.assertFalse((self.repo / "tracker-calls.jsonl").exists())
        carrier_path = ROOT / "agents/implement-agent.agent.md"
        if not carrier_path.is_file():
            carrier_path = ROOT / ".github/agents/implement-agent.agent.md"
        carrier = carrier_path.read_text()
        self.assertIn("HITL recommendation", carrier)
        self.assertNotIn("Invoke the `/implement` skill", carrier)

    def test_implementation_hands_only_the_authorized_reviewed_head_to_push(self):
        implementation = " ".join(skill("implement").split())
        self.assertLess(implementation.index('Call the Skill tool with "code-review"'),
                        implementation.index('call the Skill tool with "push"'))
        self.assertIn("both review axes are clean for the current HEAD", implementation)
        self.assertIn("if the user authorized publication", implementation)
        self.assertIn("Pass the reviewed SHA", implementation)
        publication = " ".join(skill("push").split())
        self.assertIn("must not grant missing publication authority", publication)
        self.assertIn("If the SHAs match, skip staging and committing", publication)
        self.assertIn("Push the reviewed SHA itself", publication)
        self.assertIn("Publication alone never grants implicit merge or deletion authority", publication)
        self.assertIn("Merge only when separately authorized", publication)
        self.assertIn("Session-owned cleanup only", publication)
        self.assertNotIn("merge any PR created from this skill run into the `main` branch", publication)

    def test_review_route_and_completed_legacy_run_reenter_once(self):
        self.assertEqual(self.plan("/code-review")["decision"], "spawn")
        ledger = self.repo / ".git-loopy/subagents.jsonl"
        legacy = {
            "route": "/implement", "target": "issue-fixture",
            "session_id": "routing-parent", "agent_id": "legacy-agent",
            "agent_type": "implement-agent", "finish_time": "2026-12-12T20:00:00Z",
        }
        ledger.write_text(json.dumps(legacy) + "\n")
        payload = {"cwd": str(self.repo), "sessionId": "routing-parent"}
        first = self.run_command(str(CHAIN), "reenter", input=json.dumps(payload))
        self.assertEqual(json.loads(first.stdout)["decision"], "block")
        self.assertNotIn("routed", json.loads(ledger.read_text()))
        confirmed = self.run_command(
            str(CHAIN), "reenter",
            input=json.dumps({**payload, "stop_hook_active": True}),
        )
        self.assertEqual(json.loads(confirmed.stdout)["decision"], "allow")
        self.assertTrue(json.loads(ledger.read_text())["routed"])

    def test_implementation_conflicts_preserve_both_intents(self):
        self.resolve_conflict("merge")

    def test_rebase_conflicts_preserve_both_intents(self):
        self.resolve_conflict("rebase")

    def test_cherry_pick_conflicts_preserve_both_intents(self):
        self.resolve_conflict("cherry-pick")

    def resolve_conflict(self, operation):
        guidance = " ".join(skill("implement").split())
        self.assertIn("operation's continue command", guidance)
        self.assertIn("without rewriting published history", guidance)
        self.git("branch", "feature")
        (self.repo / "behavior.txt").write_text("upstream intent\n")
        self.git("commit", "--quiet", "-am", "upstream")
        self.git("switch", "--quiet", "feature")
        (self.repo / "behavior.txt").write_text("ticket intent\n")
        self.git("commit", "--quiet", "-am", "ticket")
        ticket_head = self.git("rev-parse", "HEAD")
        (self.repo / "unrelated.txt").write_text("preserve me\n")
        if operation == "cherry-pick":
            self.git("switch", "--quiet", "main")
        result = self.run_command(
            "git", operation, ticket_head if operation == "cherry-pick" else "main",
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.git("ls-files", "--unmerged"))
        (self.repo / "behavior.txt").write_text("upstream intent\nticket intent\n")
        self.git("add", "--", "behavior.txt")
        self.git(operation, "--continue")
        self.assertFalse(self.git("ls-files", "--unmerged"))
        self.assertEqual((self.repo / "unrelated.txt").read_text(), "preserve me\n")
        self.assertEqual((self.repo / "behavior.txt").read_text(),
                         "upstream intent\nticket intent\n")
        if operation == "merge":
            self.assertEqual(len(self.git("rev-list", "--parents", "-n", "1", "HEAD").split()), 3)

    def test_review_clean_evidence_refuses_an_advanced_head(self):
        reviewed = self.git("rev-parse", "HEAD")
        record = self.run_command(sys.executable, str(RECORD), "emit", reviewed).stdout
        (self.repo / "review.txt").write_text(record)
        (self.repo / "pr-head.txt").write_text(reviewed)
        accepted = self.run_command(
            str(CHAIN), "gate", "--pull-request", "7", "--ticket", "42",
        )
        self.assertEqual(json.loads(accepted.stdout)["headRefOid"], reviewed)
        (self.repo / "behavior.txt").write_text("changed after review\n")
        self.git("commit", "--quiet", "-am", "later candidate")
        (self.repo / "pr-head.txt").write_text(self.git("rev-parse", "HEAD"))
        stale = self.run_command(
            str(CHAIN), "gate", "--pull-request", "7", "--ticket", "42", check=False,
        )
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("review-clean", stale.stdout)
        review = skill("code-review")
        self.assertLess(review.index('reviewed_head="$(git rev-parse HEAD)"'),
                        review.index('current_head="$(git rev-parse HEAD)"'))
        self.assertIn("work-in-progress", review)
        self.assertIn("both axes complete", review)

    def test_pushed_candidate_still_reaches_missing_pr_resolution(self):
        remote = self.repo / "origin.git"
        self.git("init", "--quiet", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("switch", "--quiet", "-c", "candidate")
        (self.repo / "behavior.txt").write_text("candidate\n")
        self.git("commit", "--quiet", "-am", "candidate")
        self.git("push", "--quiet", "-u", "origin", "candidate")
        self.assertEqual(self.git("rev-list", "@{u}..HEAD"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "@{u}"))
        publication = " ".join(skill("push").split())
        self.assertIn("already-pushed non-default head still needs its PR", publication)
        self.assertIn("check HEAD against the reviewed SHA again immediately before pushing", publication)
        self.assertIn("recommend `/implement` (HITL)", publication)

    def test_single_skill_gate_uses_its_bundled_canonical_helper(self):
        installed = self.repo / "installed/skills/setup-git-loopy-skills/scripts"
        shutil.copytree(
            CHAIN.parent, installed, ignore=shutil.ignore_patterns("__pycache__"),
        )
        reviewed = self.git("rev-parse", "HEAD")
        (self.repo / "review.txt").write_text(
            self.run_command(sys.executable, str(RECORD), "emit", reviewed).stdout
        )
        (self.repo / "pr-head.txt").write_text(reviewed)
        result = self.run_command(
            str(installed / "chain.sh"), "gate",
            "--pull-request", "7", "--ticket", "42",
        )
        self.assertEqual(json.loads(result.stdout)["headRefOid"], reviewed)
        log = self.repo / "tracker-calls.jsonl"
        calls = log.read_text()
        (installed / "review-clean-record.py").unlink()
        missing = self.run_command(
            str(installed / "chain.sh"), "gate",
            "--pull-request", "7", "--ticket", "42", check=False,
        )
        self.assertEqual(missing.returncode, 2)
        self.assertEqual(json.loads(missing.stdout)["reason"],
                         "review-clean-helper-unavailable")
        self.assertEqual(log.read_text(), calls)
        self.assertIn("review-clean-helper-unavailable", skill("code-review"))

    def test_upstream_sync_can_gate_a_reviewed_candidate_without_the_router(self):
        reviewed = self.git("rev-parse", "HEAD")
        (self.repo / "review.txt").write_text(
            self.run_command(sys.executable, str(RECORD), "emit", reviewed).stdout
        )
        (self.repo / "pr-head.txt").write_text(reviewed)
        run_gate = runpy.run_path(str(ROOT / "scripts/upstream-sync.py"))["run_gate"]
        with patch.dict(os.environ, self.env):
            decision = run_gate("fixture/repo", 7, 42, ROOT)
        self.assertEqual(decision["exit_status"], 0)
        self.assertEqual(decision["headRefOid"], reviewed)

    def test_spec_frontier_review_and_cleanup_have_single_owners(self):
        text = " ".join(skill("implement-spec").split())
        for required in (
            "not the tracker's open blocked-by count",
            "at most one merger",
            "`git merge --no-ff`",
            "read-only",
            "Do not start another broad review",
            "new head is unreviewed",
            "Never force-remove dirty worktrees",
            "sole copy of the work",
            "rather than starting another skill",
        ):
            with self.subTest(required=required):
                self.assertIn(required, text)


if __name__ == "__main__":
    unittest.main()
