#!/usr/bin/env python3
"""Offline instruction contracts and Git recipe traces, not live skill execution."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SKILL = (ROOT / "skills/sync-branch/SKILL.md").read_text()


class SyncGuidance(unittest.TestCase):
    def test_checkpoints_do_not_supply_authority_or_route_more_work(self):
        text = " ".join(SKILL.split())
        for rule in (
            "explicitly user-invoked, not an automatic successor",
            "otherwise report the question and stop",
            "Unattended execution cannot supply consent",
            "If publication was not authorized, stop before pushing",
            "resolved candidate",
            "protection cannot be determined: confirm the push",
            "do not treat it as a divergence retry",
            "Never force-push",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule.lower(), text.lower())
        self.assertIn("disable-model-invocation: true", SKILL)
        metadata = (ROOT / "skills/sync-branch/agents/openai.yaml").read_text()
        self.assertIn("allow_implicit_invocation: false", metadata)
        self.assertNotIn("git stash pop", SKILL)
        self.assertNotIn("/next", SKILL)

    def test_recovery_and_publication_are_not_success_claims(self):
        text = " ".join(SKILL.split())
        for rule in (
            "Remote-tracking refs alone cannot prove",
            "Original commits remain on the recovery branch",
            "rather than treating range-diff's exit status as proof",
            "recheck HEAD immediately before pushing",
            "Retain the stash until the user approves removing",
            "If the remote moved again, do not reconcile with restored changes",
            "it is not an undo of published history",
            "fresh validation and `/code-review` of that exact HEAD",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule.lower(), text.lower())

    def test_successors_keep_current_planning_and_publication_boundaries(self):
        texts = {
            name: " ".join((ROOT / f"skills/{name}/SKILL.md").read_text().split())
            for name in ("codebase-design", "handoff", "implement", "to-spec", "wayfinder")
        }
        for name, text in texts.items():
            with self.subTest(skill=name):
                self.assertNotIn("/next", text)
                self.assertNotIn('Skill tool with "next"', text)
        self.assertIn("Leave the choice to the human", texts["codebase-design"])
        self.assertIn("Mark running work as unfinished", texts["handoff"])
        self.assertIn("both review axes are clean for the current HEAD", texts["implement"])
        self.assertIn("if the user authorized publication", texts["implement"])
        self.assertIn("git-loopy plan <spec>", texts["to-spec"])
        self.assertIn("human invoke `/to-tickets` here", texts["to-spec"])
        self.assertIn("report the remaining frontier and stop", texts["wayfinder"])
        self.assertIn("charting still resolves no tickets", texts["wayfinder"])


class GitRecipes(unittest.TestCase):
    def setUp(self):
        fixtures = ROOT / ".git-loopy"
        fixtures.mkdir(exist_ok=True)
        directory = tempfile.TemporaryDirectory(prefix="sync-branch-fixture-", dir=fixtures)
        self.addCleanup(directory.cleanup)
        self.fixture = Path(directory.name)
        self.repo = self.fixture / "work"
        self.peer = self.fixture / "peer"
        self.remote = self.fixture / "origin.git"
        self.repo.mkdir()
        self.env = {
            **os.environ,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": str(self.fixture / "no-hooks"),
            "GIT_AUTHOR_NAME": "Sync fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "Sync fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
            "GIT_EDITOR": "true",
            "GIT_SEQUENCE_EDITOR": "true",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "file",
        }
        self.git("init", "--quiet", "--bare", str(self.remote))
        self.git("init", "--quiet", "-b", "topic")
        (self.repo / "shared.txt").write_text("base\n")
        (self.repo / "local.txt").write_text("base\n")
        self.git("add", "--", "shared.txt", "local.txt")
        self.git("commit", "--quiet", "-m", "base")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "--quiet", "-u", "origin", "topic")
        self.git("clone", "--quiet", "--branch", "topic", str(self.remote), str(self.peer))
        self.start = self.git("rev-parse", "HEAD")
        self.base = self.start
        self.recovery_created = False

    def run_git(self, *args, cwd=None, check=True):
        result = subprocess.run(
            ["git", *args], cwd=cwd or self.repo, env=self.env,
            capture_output=True, text=True, timeout=30,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def git(self, *args, **kwargs):
        return self.run_git(*args, **kwargs).stdout.strip()

    def recipe(self, command, *, check=True, **values):
        self.assertIn(f"`{command}`", SKILL)
        replacements = {
            "remote": "origin",
            "upstream-ref": "refs/heads/topic",
            "recovery-branch": "sync-recovery",
            "recovery-point": self.start,
            **values,
        }
        for name, value in replacements.items():
            command = command.replace(f"<{name}>", value)
        self.assertNotIn("<", command)
        return self.run_git(*shlex.split(command)[1:], check=check)

    def commit(self, file, content, *, peer=False, message="change"):
        cwd = self.peer if peer else self.repo
        (cwd / file).write_text(content)
        self.git("add", "--", file, cwd=cwd)
        self.git("commit", "--quiet", "-m", message, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def advance_remote(self, file="shared.txt", content="remote\n"):
        head = self.commit(file, content, peer=True, message="upstream")
        self.git("push", "--quiet", cwd=self.peer)
        return head

    def measure(self):
        if not self.recovery_created:
            self.start = self.git("rev-parse", "HEAD")
            self.recipe("git branch <recovery-branch> <recovery-point>")
            self.recovery_created = True
        self.recipe("git fetch <remote>")
        self.recipe("git ls-remote --exit-code <remote> <upstream-ref>")
        return self.recipe("git rev-list --left-right --count 'HEAD...@{u}'").stdout.split()

    def assert_recovery(self):
        self.assertEqual(self.git("rev-parse", "sync-recovery"), self.start)

    def publish(self, *, check=True):
        return self.recipe(
            "git push --no-follow-tags --recurse-submodules=no <remote> <candidate-sha>:<upstream-ref>",
            check=check, **{"candidate-sha": self.git("rev-parse", "HEAD")},
        )

    def test_in_sync_needs_no_reconciliation(self):
        self.assertEqual(self.measure(), ["0", "0"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "@{u}"))
        self.assert_recovery()

    def test_behind_fast_forwards_without_losing_start(self):
        remote_head = self.advance_remote()
        self.assertEqual(self.measure(), ["0", "1"])
        self.recipe("git merge --ff-only '@{u}'")
        self.assertEqual(self.git("rev-parse", "HEAD"), remote_head)
        self.recipe("git merge-base --is-ancestor <recovery-point> HEAD")
        self.assert_recovery()

    def test_ahead_push_uses_only_the_pinned_candidate_and_upstream_ref(self):
        candidate = self.commit("local.txt", "local\n")
        self.assertEqual(self.measure(), ["1", "0"])
        self.publish()
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/topic").split()[0], candidate)
        self.assert_recovery()

    def test_explicit_push_does_not_follow_configured_refspecs_or_tags(self):
        candidate = self.commit("local.txt", "local\n")
        self.git("branch", "unrelated")
        self.git("tag", "-a", "do-not-publish", "-m", "private annotation")
        self.git("config", "push.followTags", "true")
        self.git("config", "remote.origin.push", "refs/heads/unrelated:refs/heads/wrong")
        self.measure()
        self.publish()
        self.assertEqual(self.git("ls-remote", "--heads", "--tags", "origin"),
                         f"{candidate}\trefs/heads/topic")

    def test_unpublished_rebase_accounts_for_each_patch(self):
        original = self.commit("local.txt", "local\n")
        self.git("branch", "before-rebase", original)
        self.git("config", "rebase.updateRefs", "true")
        remote_head = self.advance_remote()
        self.assertEqual(self.measure(), ["1", "1"])
        self.recipe("git rebase --no-update-refs --reapply-cherry-picks --empty=keep '@{u}'")
        comparison = self.recipe(
            "git range-diff <merge-base>..<recovery-point> <upstream-snapshot>..HEAD",
            **{"merge-base": self.base, "recovery-point": original,
               "upstream-snapshot": remote_head},
        ).stdout
        self.assertIn(" = ", comparison)
        self.assertEqual((self.repo / "local.txt").read_text(), "local\n")
        self.assertEqual(self.git("rev-parse", "before-rebase"), original)
        self.assert_recovery()
        self.publish()
        self.assert_recovery()

    def test_rebase_retains_a_patch_already_applied_upstream(self):
        original = self.commit("local.txt", "same\n", message="local patch")
        self.git("branch", "before-rebase", original)
        self.advance_remote("local.txt", "same\n")
        self.advance_remote()
        self.measure()
        self.recipe("git rebase --no-update-refs --reapply-cherry-picks --empty=keep '@{u}'")
        self.assertEqual(self.git("rev-list", "--count", "@{u}..HEAD"), "1")
        self.assertEqual(self.git("show", "-s", "--format=%s", "HEAD"), "local patch")
        self.assertEqual(self.git("rev-parse", "before-rebase"), original)
        self.assert_recovery()

    def test_rebase_can_retain_local_merges(self):
        self.git("switch", "--quiet", "-c", "side")
        self.commit("side.txt", "side\n")
        self.git("switch", "--quiet", "topic")
        self.commit("local.txt", "local\n")
        self.git("merge", "--quiet", "--no-ff", "--no-edit", "side")
        original = self.git("rev-parse", "HEAD")
        self.git("branch", "before-rebase", original)
        self.advance_remote()
        self.measure()
        self.assertIn("--rebase-merges", SKILL)
        self.git("rebase", "--no-update-refs", "--rebase-merges",
                 "--reapply-cherry-picks", "--empty=keep", "@{u}")
        self.assertEqual(len(self.git("rev-list", "--parents", "-1", "HEAD").split()), 3)
        self.assertEqual((self.repo / "side.txt").read_text(), "side\n")
        self.assertEqual((self.repo / "local.txt").read_text(), "local\n")
        self.assertEqual(self.git("rev-parse", "before-rebase"), original)

    def test_merge_preserves_a_local_only_commit_published_on_another_ref(self):
        published = self.commit("local.txt", "published\n")
        self.git("push", "--quiet", "origin", f"{published}:refs/heads/already-published")
        remote_head = self.advance_remote()
        self.assertEqual(self.measure(), ["1", "1"])
        self.recipe("git merge --no-edit '@{u}'")
        self.git("merge-base", "--is-ancestor", published, "HEAD")
        self.git("merge-base", "--is-ancestor", remote_head, "HEAD")
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/already-published").split()[0],
                         published)
        self.publish()

    def test_merge_and_rebase_conflicts_leave_recoverable_operations(self):
        local = self.commit("shared.txt", "local intent\n")
        remote_head = self.advance_remote()
        self.measure()
        for command, operation in (
            ("git merge --no-edit '@{u}'", "merge"),
            ("git rebase --no-update-refs --reapply-cherry-picks --empty=keep '@{u}'", "rebase"),
        ):
            with self.subTest(operation=operation):
                result = self.recipe(command, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(self.git("ls-files", "--unmerged"))
                self.assertEqual(self.git("ls-remote", "origin", "refs/heads/topic").split()[0],
                                 remote_head)
                self.git(operation, "--abort")  # Simulated user approval.
                self.assertEqual(self.git("rev-parse", "HEAD"), local)
                self.assert_recovery()

    def test_stash_restores_index_and_untracked_work_by_id_not_stack_position(self):
        (self.repo / "older.txt").write_text("older stash\n")
        self.git("stash", "push", "--include-untracked", "-m", "older")
        older = self.git("rev-parse", "stash@{0}")
        (self.repo / "local.txt").write_text("staged\n")
        self.git("add", "--", "local.txt")
        (self.repo / "local.txt").write_text("staged\nunstaged\n")
        (self.repo / "untracked.txt").write_bytes(b"untracked\x00bytes\n")
        self.recipe("git stash push --include-untracked -m <unique-label>",
                    **{"unique-label": "sync-fixture"})
        stash = self.git("rev-parse", "stash@{0}")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.advance_remote()
        self.measure()
        self.recipe("git merge --ff-only '@{u}'")
        self.git("stash", "store", "-m", "later unrelated backup", older)
        self.recipe("git stash apply --index <stash-oid>", **{"stash-oid": stash})
        self.assertEqual(self.git("show", ":local.txt"), "staged")
        self.assertEqual((self.repo / "local.txt").read_text(), "staged\nunstaged\n")
        self.assertEqual((self.repo / "untracked.txt").read_bytes(), b"untracked\x00bytes\n")
        self.assertFalse((self.repo / "older.txt").exists())
        self.assertIn(stash, self.git("stash", "list", "--format=%H"))
        self.assertIn(older, self.git("stash", "list", "--format=%H"))
        self.assert_recovery()

    def test_stash_conflict_keeps_backup_and_does_not_claim_clean(self):
        (self.repo / "local.txt").write_text("stashed local\n")
        self.recipe("git stash push --include-untracked -m <unique-label>",
                    **{"unique-label": "sync-fixture"})
        stash = self.git("rev-parse", "stash@{0}")
        self.advance_remote("local.txt", "upstream edit\n")
        self.measure()
        self.recipe("git merge --ff-only '@{u}'")
        result = self.recipe("git stash apply --index <stash-oid>",
                             check=False, **{"stash-oid": stash})
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.git("status", "--porcelain"))
        self.assertIn(stash, self.git("stash", "list", "--format=%H"))
        self.assertEqual(self.git("show", f"{stash}:local.txt"), "stashed local")
        self.assert_recovery()

    def test_concurrent_remote_push_is_rejected_without_overwriting_it(self):
        local = self.commit("local.txt", "local\n")
        self.assertEqual(self.measure(), ["1", "0"])
        remote_head = self.advance_remote()
        result = self.publish(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), local)
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/topic").split()[0], remote_head)
        self.assertEqual(self.measure(), ["1", "1"])
        self.assert_recovery()


if __name__ == "__main__":
    unittest.main()
