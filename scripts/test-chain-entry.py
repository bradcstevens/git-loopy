#!/usr/bin/env python3
"""Exercise the Python strangler through the frozen chain CLI."""

import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


REPO = Path(__file__).resolve().parent.parent
CHAIN = REPO / "skills/setup-git-loopy-skills/scripts/chain.sh"


class ChainEntryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.env = {**os.environ, "TZ": "America/Denver"}
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True)
        self.ledger = self.root / ".git-loopy/subagents.jsonl"

    def chain(self, *args, payload=None, **env):
        return subprocess.run(
            [str(CHAIN), *args],
            cwd=self.root,
            env={**self.env, **env},
            input=json.dumps(payload) if payload is not None else "",
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_selected_interpreter_rejects_old_python_before_state_changes(self):
        interpreter = self.root / "old-python"
        interpreter.write_text(
            "#!/bin/sh\n"
            'exec python3 -c \'import runpy, sys; sys.version_info = (3, 8, 20); '
            'runpy.run_path(sys.argv[1], run_name="__main__")\' "$@"\n',
            encoding="utf-8",
        )
        interpreter.chmod(0o755)
        for command in ("reenter", "plan"):
            with self.subTest(command=command):
                result = self.chain(
                    command, payload={"cwd": str(self.root)},
                    CHAIN_PYTHON=str(interpreter),
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Python 3.9", result.stderr)
                self.assertFalse((self.root / ".git-loopy").exists())

    def write_rows(self, rows):
        self.ledger.parent.mkdir(exist_ok=True)
        self.ledger.write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8",
        )

    def rows(self):
        return [json.loads(line) for line in self.ledger.read_text().splitlines()]

    def reenter(self, **payload):
        result = self.chain("reenter", payload={"cwd": str(self.root), **payload})
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_route_request_is_confirmed_only_by_the_forced_turn(self):
        self.write_rows([{"target": "issue-done", "finish_time": "2026-10-12T00:00:00Z"}])
        self.assertEqual(self.reenter(), {
            "decision": "block",
            "reason": "A run completed. Read its evidence and report the outcome without starting another run.",
            "targets": ["issue-done"],
        })
        self.assertEqual(self.rows()[0]["route_attempts"], 1)
        self.assertNotIn("routed", self.rows()[0])
        self.assertEqual(self.reenter(stop_hook_active=True), {
            "decision": "allow", "reason": "stop-hook-active", "confirmed": "issue-done",
        })
        self.assertTrue(self.rows()[0]["routed"])

    def test_selected_interpreter_runs_both_python_and_bash_bodies(self):
        interpreter = self.root / "selected-python"
        log = self.root / "interpreter.log"
        interpreter.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$1" >> "$INTERPRETER_LOG"\n'
            'exec "$REAL_PYTHON" "$@"\n', encoding="utf-8",
        )
        interpreter.chmod(0o755)
        env = {
            "CHAIN_PYTHON": str(interpreter), "REAL_PYTHON": sys.executable,
            "INTERPRETER_LOG": str(log),
        }
        self.assertEqual(self.chain("reenter", payload={}, **env).returncode, 0)
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.assertEqual(self.chain(
            "owner", "--worktree", str(self.root), **env,
        ).returncode, 0)
        self.assertGreater(len(log.read_text().splitlines()), 2)
        # The default resolves python3 from PATH, rather than ignoring the shim.
        (self.root / "python3").symlink_to(interpreter)
        self.assertEqual(self.chain(
            "reenter", payload={}, **{**env, "CHAIN_PYTHON": "",
                                     "PATH": str(self.root) + os.pathsep + self.env["PATH"]},
        ).returncode, 0)
        self.assertTrue(log.read_text().splitlines()[-1].endswith("chain_entry.py"))

    def test_shim_prefers_copilot_home_then_bundled_runtime(self):
        helper = REPO / "skills/setup-git-loopy-skills/git-loopy-agent-stop.py"
        home = self.root / "copilot"
        scripts = home / "skills/setup-git-loopy-skills/scripts"
        scripts.mkdir(parents=True)
        (scripts / "chain.sh").write_text(
            '#!/bin/sh\nprintf "%s\\n" "$1"\n', encoding="utf-8",
        )
        (scripts / "chain.sh").chmod(0o755)
        result = subprocess.run(
            [sys.executable, str(helper)], env={**self.env, "COPILOT_HOME": str(home)},
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout, "reenter\n")
        (scripts / "chain.sh").unlink()
        result = subprocess.run(
            [sys.executable, str(helper)], env={**self.env, "COPILOT_HOME": str(home)},
            input="{}", capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(result.stdout), {
            "decision": "allow", "reason": "repository-not-found",
        })
        self.assertLessEqual(len(helper.read_text().splitlines()), 10)

    def test_completion_and_recovery_start_the_selected_interpreter_once(self):
        self.write_rows([])
        interpreter = self.root / "selected-python"
        log = self.root / "interpreter.log"
        interpreter.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$1" >> "$INTERPRETER_LOG"\n'
            'exec "$REAL_PYTHON" "$@"\n', encoding="utf-8",
        )
        interpreter.chmod(0o755)
        env = {
            "CHAIN_PYTHON": str(interpreter), "REAL_PYTHON": sys.executable,
            "INTERPRETER_LOG": str(log),
        }
        for args, status in (
            (("recover", "--stale-after-seconds", "300"), 0),
            (("complete",), 2),
        ):
            with self.subTest(command=args[0]):
                log.write_text("")
                result = self.chain(*args, payload={}, **env)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_separate_git_dir_anchor_is_shared_with_a_linked_worktree(self):
        main = self.root / "separate"
        metadata = self.root / "metadata"
        linked = self.root / "linked"
        subprocess.run(
            ["git", "init", "--quiet", "--separate-git-dir", str(metadata), str(main)],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(main), "-c", "user.name=test", "-c",
             "user.email=test@example.com", "commit", "--quiet", "--allow-empty", "-m", "initial"],
            check=True,
        )
        self.ledger = main / ".git-loopy/subagents.jsonl"
        self.write_rows([{"target": "issue-done", "finish_time": "2026-10-12T00:00:00Z"}])
        self.assertEqual(self.reenter(cwd=str(main))["targets"], ["issue-done"])
        self.assertEqual(os.readlink(metadata / "git-loopy-worktree-root"), str(main))
        subprocess.run(
            ["git", "-C", str(main), "worktree", "add", "--quiet", "-b", "linked", str(linked)],
            check=True,
        )
        self.assertEqual(self.reenter(cwd=str(linked), stop_hook_active=True), {
            "decision": "allow", "reason": "stop-hook-active", "confirmed": "issue-done",
        })
        self.assertTrue(self.rows()[0]["routed"])
        self.assertFalse((metadata / ".git-loopy").exists())
        self.assertFalse((linked / ".git-loopy").exists())

    def test_installed_shim_finds_repository_local_runtime(self):
        hooks = self.root / ".github/hooks"
        hooks.mkdir(parents=True)
        helper = hooks / "git-loopy-agent-stop.py"
        shutil.copy2(REPO / "skills/setup-git-loopy-skills/git-loopy-agent-stop.py", helper)
        skills = self.root / "skills"
        skills.mkdir()
        (skills / "setup-git-loopy-skills").symlink_to(
            REPO / "skills/setup-git-loopy-skills", target_is_directory=True,
        )
        self.write_rows([{"target": "issue-done", "finish_time": "2026-10-12T00:00:00Z"}])
        result = subprocess.run(
            [sys.executable, str(helper)],
            cwd=self.root,
            env={**self.env, "COPILOT_HOME": str(self.root / "missing-home")},
            input=json.dumps({"cwd": str(self.root)}),
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["targets"], ["issue-done"])
        self.assertEqual(self.rows()[0]["route_attempts"], 1)

    def test_live_unknown_start_and_parsed_start_are_not_reclaimed(self):
        self.write_rows([{"target": "issue-done", "finish_time": "2026-10-12T00:00:00Z"}])
        lock = Path(str(self.ledger) + ".lock")
        lock.mkdir()
        start = subprocess.check_output(
            ["ps", "-o", "lstart=", "-p", str(os.getpid())],
            text=True, env={**self.env, "TZ": "UTC"},
        ).strip()
        for recorded in ("not a timestamp", start.replace(" ", "  ")):
            with self.subTest(start=recorded):
                owner = f"{os.getpid()}\t{recorded}\n"
                (lock / "pid").write_text(owner, encoding="utf-8")
                self.assertEqual(self.reenter()["reason"], "ledger-busy")
                self.assertEqual((lock / "pid").read_text(), owner)
                self.assertNotIn("route_attempts", self.rows()[0])

    def test_recovery_guard_serializes_stale_reclaim(self):
        self.write_rows([{"target": "issue-done", "finish_time": "2026-10-12T00:00:00Z"}])
        lock = Path(str(self.ledger) + ".lock")
        guard = Path(str(lock) + ".recovery")
        lock.mkdir()
        os.utime(lock, (0, 0))
        guard.mkdir()
        (guard / "pid").write_text(f"{os.getpid()}\tunknown\n", encoding="utf-8")
        self.assertEqual(self.reenter()["reason"], "ledger-busy")
        self.assertTrue(lock.exists())
        self.assertNotIn("route_attempts", self.rows()[0])
        os.utime(guard, (0, 0))
        (guard / "pid").unlink()
        os.utime(guard, (0, 0))
        self.assertEqual(self.reenter()["targets"], ["issue-done"])
        self.assertFalse(lock.exists())
        self.assertFalse(guard.exists())
        self.assertFalse(list(self.ledger.parent.glob("*.reclaim.*")))

    def test_busy_recovery_file_guard_preserves_the_hook_deadline(self):
        self.write_rows([{"target": "issue-done", "finish_time": "2026-10-12T00:00:00Z"}])
        guard = Path(str(self.ledger) + ".lock.recovery.guard")
        with guard.open("a") as descriptor:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            self.assertEqual(self.reenter()["reason"], "ledger-busy")
        self.assertNotIn("route_attempts", self.rows()[0])

    def wait_for_checkpoint(self, checkpoint, process):
        deadline = time.monotonic() + 5
        while not checkpoint.exists():
            if process.poll() is not None:
                output, error = process.communicate()
                self.fail("hook exited before checkpoint: " + error + output)
            if time.monotonic() >= deadline:
                self.fail("hook did not reach " + checkpoint.name)
            time.sleep(0.01)

    def scheduled_hook(self, script):
        commands = self.root / "scheduled-bin"
        commands.mkdir()
        ps = commands / "ps"
        ps.write_text(
            "#!" + sys.executable + "\n"
            "import os\nfrom pathlib import Path\nimport sys\nimport time\n"
            + script + "\n"
            + f"os.execv({shutil.which('ps')!r}, ['ps', *sys.argv[1:]])\n"
        )
        ps.chmod(0o755)
        payload = self.root / "payload.json"
        payload.write_text(json.dumps({"cwd": str(self.root)}))
        with payload.open() as source:
            process = subprocess.Popen(
                [str(CHAIN), "reenter"], cwd=self.root, stdin=source,
                env={**self.env, "PATH": str(commands) + os.pathsep + self.env["PATH"]},
                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                start_new_session=True,
            )

        def stop():
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
            process.communicate(timeout=10)

        self.addCleanup(stop)
        return process

    def test_recovery_release_is_bounded_while_a_contender_holds_the_guard(self):
        self.write_rows([{"target": "issue-done", "finish_time": "2026-10-12T00:00:00Z"}])
        lock = Path(str(self.ledger) + ".lock")
        recovery = Path(str(lock) + ".recovery")
        ready, proceed = self.root / "owner-ready", self.root / "publish-owner"
        process = self.scheduled_hook(f"""
lock = Path({str(lock)!r})
if lock.is_dir() and not (lock / "pid").exists():
    Path({str(ready)!r}).touch()
    while not Path({str(proceed)!r}).exists():
        time.sleep(0.01)
""")
        self.wait_for_checkpoint(ready, process)
        owner = (recovery / "pid").read_bytes()
        guard = Path(str(recovery) + ".guard")
        with guard.open("a") as descriptor:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            proceed.touch()
            try:
                output, error = process.communicate(timeout=4)
            except subprocess.TimeoutExpired:
                self.fail("reenter blocked while releasing recovery ownership")
            self.assertEqual(process.returncode, 0, error)
            self.assertEqual(json.loads(output)["targets"], ["issue-done"])
            self.assertFalse(lock.exists())
            self.assertEqual((recovery / "pid").read_bytes(), owner)
        self.assertEqual(self.rows()[0]["route_attempts"], 1)
        self.assertEqual(self.reenter()["targets"], ["issue-done"])
        self.assertFalse(recovery.exists())
        self.assertFalse(lock.exists())

    def test_reenter_can_reuse_its_deferred_recovery_ownership(self):
        self.write_rows([{"target": "issue-done", "finish_time": "2026-10-12T00:00:00Z"}])
        lock = Path(str(self.ledger) + ".lock")
        recovery = Path(str(lock) + ".recovery")
        lock.mkdir()
        start = subprocess.check_output(
            ["ps", "-o", "lstart=", "-p", str(os.getpid())],
            text=True, env={**self.env, "TZ": "UTC"},
        ).strip()
        (lock / "pid").write_text(f"{os.getpid()}\t{start}\n")
        ready, proceed = self.root / "owner-ready", self.root / "retry"
        retry_ready, resume = self.root / "retry-ready", self.root / "resume"
        process = self.scheduled_hook(f"""
ready, proceed = Path({str(ready)!r}), Path({str(proceed)!r})
retry_ready, resume = Path({str(retry_ready)!r}), Path({str(resume)!r})
if sys.argv[1:] == ["-o", "lstart=", "-p", {str(os.getpid())!r}]:
    ready.touch()
    while not proceed.exists():
        time.sleep(0.01)
elif ready.exists() and not retry_ready.exists():
    retry_ready.touch()
    while not resume.exists():
        time.sleep(0.01)
""")
        self.wait_for_checkpoint(ready, process)
        owner = (recovery / "pid").read_bytes()
        with Path(str(recovery) + ".guard").open("a") as descriptor:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            proceed.touch()
            self.wait_for_checkpoint(retry_ready, process)
            self.assertEqual((recovery / "pid").read_bytes(), owner)
            (lock / "pid").unlink()
            lock.rmdir()
        resume.touch()
        output, error = process.communicate(timeout=4)
        self.assertEqual(process.returncode, 0, error)
        self.assertEqual(json.loads(output).get("targets"), ["issue-done"], output)
        self.assertEqual(self.rows()[0]["route_attempts"], 1)
        self.assertFalse(recovery.exists())
        self.assertFalse(lock.exists())

    def test_bash_reservation_and_reenter_share_the_non_utc_ledger_lock(self):
        self.write_rows([{"target": "issue-done", "finish_time": "2026-10-12T00:00:00Z"}])
        before = self.ledger.read_bytes()
        tracker = self.root / "tracker"
        tracker.write_text('#!/bin/sh\nprintf \'{"number":1}\\n\'\n', encoding="utf-8")
        tracker.chmod(0o755)
        writer = subprocess.Popen(
            [str(CHAIN), "reserve", "--route", "/implement", "--target", "issue-new",
             "--spawn-time", "2026-10-12T00:01:00Z", "--worktree", str(self.root),
             "--chain-depth", "1", "--parent-pid", str(os.getpid()),
             "--session-id", "parent", "--in-place"],
            cwd=self.root,
            env={**self.env, "CHAIN_TRACKER_BIN": str(tracker),
                 "CHAIN_RESERVE_PAUSE_BEFORE_COMMIT": "4"},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 30
            while not any(
                b"issue-new" in path.read_bytes()
                for path in self.ledger.parent.glob(".subagents.*")
            ):
                if writer.poll() is not None or time.monotonic() >= deadline:
                    self.fail("bash reservation did not reach its pre-commit pause")
                time.sleep(0.02)
            owner = Path(str(self.ledger) + ".lock/pid")
            owner_before = owner.read_bytes()
            start = time.monotonic()
            self.assertEqual(self.reenter(), {"decision": "allow", "reason": "ledger-busy"})
            self.assertGreaterEqual(time.monotonic() - start, 0.9)
            self.assertEqual(owner.read_bytes(), owner_before)
            self.assertEqual(self.ledger.read_bytes(), before)
            stdout, stderr = writer.communicate(timeout=15)
            self.assertEqual(writer.returncode, 0, stdout + stderr)
        finally:
            if writer.poll() is None:
                writer.terminate()
            writer.communicate(timeout=15)
        self.assertEqual(self.reenter()["targets"], ["issue-done"])
        rows = self.rows()
        self.assertEqual([row["target"] for row in rows], ["issue-done", "issue-new"])
        self.assertEqual(rows[0]["route_attempts"], 1)
        self.assertFalse(rows[1]["finish_time"])
        self.assertFalse(Path(str(self.ledger) + ".lock").exists())

    def completion_fixture(self):
        self.write_rows([{
            "target": "issue-completing", "spawn_time": "2026-10-12T00:00:00Z",
            "worktree": str(self.root), "session_id": "parent", "agent_id": "child",
            "agent_type": "implement-agent", "finish_time": "", "in_place": True,
        }])
        self.tracker = self.root / "tracker"
        self.tracker.write_text(
            '#!/bin/sh\n'
            'if [ "$5" = "comments" ]; then\n'
            '  if [ -n "${TRACKER_GATE:-}" ]; then\n'
            '    touch "$TRACKER_GATE.ready"\n'
            '    while [ -e "$TRACKER_GATE" ]; do sleep 0.02; done\n'
            '  fi\n'
            '  printf \'{"comments":[{"createdAt":"2026-10-12T00:00:30Z"}]}\\n\'\n'
            'else\n'
            '  printf \'{"number":1}\\n\'\n'
            'fi\n', encoding="utf-8",
        )
        self.tracker.chmod(0o755)
        self.env["CHAIN_TRACKER_BIN"] = str(self.tracker)
        return {
            "sessionId": "parent", "agentId": "child", "agentType": "implement-agent",
            "timestamp": "2026-10-12T00:01:00Z", "cwd": str(self.root),
        }

    def start_chain(self, *args, payload=None, **env):
        child = subprocess.Popen(
            [str(CHAIN), *args], cwd=self.root, env={**self.env, **env},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        if payload is not None:
            child.stdin.write(json.dumps(payload))
        child.stdin.close()
        child.stdin = None

        def cleanup():
            if child.poll() is None:
                child.terminate()
            child.communicate(timeout=15)

        self.addCleanup(cleanup)
        return child

    def wait_for(self, condition, child):
        deadline = time.monotonic() + 30
        while not condition():
            if child.poll() is not None or time.monotonic() >= deadline:
                self.fail("chain command did not reach its pause")
            time.sleep(0.02)

    def reserve_other(self, **env):
        return self.start_chain(
            "reserve", "--route", "/implement", "--target", "issue-new",
            "--spawn-time", "2026-10-12T00:01:00Z", "--worktree", str(self.root / "other"),
            "--chain-depth", "1", "--parent-pid", str(os.getpid()),
            "--session-id", "parent", "--in-place", **env,
        )

    def assert_finished(self, child):
        stdout, stderr = child.communicate(timeout=30)
        self.assertEqual(child.returncode, 0, stdout + stderr)
        return stdout

    def assert_both_writes_survived(self):
        rows = self.rows()
        self.assertEqual([row["target"] for row in rows], ["issue-completing", "issue-new"])
        self.assertEqual(rows[0]["outcome"], "published")
        self.assertEqual(rows[0]["finish_time"], "2026-10-12T00:01:00Z")
        self.assertFalse(rows[1]["finish_time"])
        self.assertFalse(Path(str(self.ledger) + ".lock").exists())

    def observe_lock_check(self, owner):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        ps = bin_dir / "ps"
        ps.write_text(
            '#!/bin/sh\n'
            'if [ "$4" = "$LOCK_HOLDER_PID" ]; then touch "$LOCK_CHECKED"; fi\n'
            'exec "$REAL_PS" "$@"\n', encoding="utf-8",
        )
        ps.chmod(0o755)
        checked = self.root / "lock-checked"
        return checked, {
            "PATH": str(bin_dir) + os.pathsep + self.env["PATH"],
            "REAL_PS": shutil.which("ps"), "LOCK_CHECKED": str(checked),
            "LOCK_HOLDER_PID": owner.read_text().split("\t")[0],
        }

    def test_completion_waits_for_bash_reservation_without_losing_either_write(self):
        payload = self.completion_fixture()
        before = self.ledger.read_bytes()
        writer = self.reserve_other(CHAIN_RESERVE_PAUSE_BEFORE_COMMIT="6")
        self.wait_for(lambda: any(
            b"issue-new" in path.read_bytes() for path in self.ledger.parent.glob(".subagents.*")
        ), writer)
        owner = Path(str(self.ledger) + ".lock/pid")
        owner_before = owner.read_bytes()
        checked, env = self.observe_lock_check(owner)
        waiter = self.start_chain("complete", payload=payload, **env)
        self.wait_for(checked.exists, waiter)
        self.assertIsNone(waiter.poll())
        self.assertEqual(owner.read_bytes(), owner_before)
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assert_finished(writer)
        self.assertEqual(json.loads(self.assert_finished(waiter)), {
            "continue": True, "outcome": "published", "target": "issue-completing",
        })
        self.assert_both_writes_survived()

    def test_bash_binding_waits_for_completion_without_losing_either_write(self):
        payload = self.completion_fixture()
        self.assert_finished(self.reserve_other())
        gate = self.root / "tracker-gate"
        gate.touch()
        writer = self.start_chain("complete", payload=payload, TRACKER_GATE=str(gate))
        self.addCleanup(lambda: gate.unlink(missing_ok=True))
        self.wait_for(lambda: Path(str(gate) + ".ready").exists(), writer)
        before = self.ledger.read_bytes()
        owner = Path(str(self.ledger) + ".lock/pid")
        owner_before = owner.read_bytes()
        checked, env = self.observe_lock_check(owner)
        waiter = self.start_chain(
            "bind", "--worktree", str(self.root / "other"), "--session-id", "parent",
            "--agent-id", "next-child", "--agent-type", "implement-agent",
            "--agent-name", "descriptive name", **env,
        )
        self.wait_for(checked.exists, waiter)
        self.assertIsNone(waiter.poll())
        self.assertEqual(owner.read_bytes(), owner_before)
        self.assertEqual(self.ledger.read_bytes(), before)
        gate.unlink()
        self.assertEqual(json.loads(self.assert_finished(writer)), {
            "continue": True, "outcome": "published", "target": "issue-completing",
        })
        self.assert_finished(waiter)
        self.assert_both_writes_survived()
        self.assertEqual(self.rows()[1]["agent_id"], "next-child")

    def linked_completion_fixture(self):
        payload = self.completion_fixture()
        subprocess.run(
            ["git", "-C", str(self.root), "-c", "user.name=test", "-c",
             "user.email=test@example.com", "commit", "--quiet", "--allow-empty", "-m", "initial"],
            check=True,
        )
        worktree = self.root / "linked"
        subprocess.run(
            ["git", "-C", str(self.root), "worktree", "add", "--quiet", "-b", "linked", str(worktree)],
            check=True,
        )
        marker = worktree / ".git-loopy/worktree-owner"
        marker.parent.mkdir()
        marker.write_bytes(b"123\toriginal owner\n")
        row = self.rows()[0]
        row.update(worktree=str(worktree), in_place=False)
        self.write_rows([row])
        return payload, worktree, marker

    @unittest.skipIf(os.geteuid() == 0, "root bypasses filesystem permission checks")
    def test_completion_retains_unreadable_marker_but_releases_the_slot(self):
        payload, worktree, marker = self.linked_completion_fixture()
        marker.chmod(0)
        self.addCleanup(lambda: marker.chmod(0o644) if marker.exists() else None)
        result = self.chain("complete", payload=payload)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "continue": True, "outcome": "published", "target": "issue-completing",
            "retained_worktree": str(worktree),
        })
        self.assertIn("retaining it", result.stderr)
        self.assertEqual(self.rows()[0]["finish_time"], "2026-10-12T00:01:00Z")
        self.assertFalse(Path(str(self.ledger) + ".lock").exists())
        marker.chmod(0o644)
        self.assertEqual(marker.read_bytes(), b"123\toriginal owner\n")

    @unittest.skipIf(os.geteuid() == 0, "root bypasses filesystem permission checks")
    def test_recovery_restores_marker_after_directory_cleanup_fails(self):
        _, worktree, marker = self.linked_completion_fixture()
        row = self.rows()[0]
        row["agent_id"] = ""
        self.write_rows([row])
        worktree.chmod(0o555)
        self.addCleanup(lambda: worktree.chmod(0o755) if worktree.exists() else None)
        result = self.chain(
            "recover", "--stale-after-seconds", "300", "--now", "2026-10-12T00:05:00Z",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "recovered": 1, "targets": ["issue-completing"],
            "retained_worktrees": [str(worktree)],
        })
        self.assertIn("retaining it", result.stderr)
        self.assertEqual(self.rows()[0]["outcome"], "reclaimed")
        self.assertEqual(self.rows()[0]["finish_time"], "2026-10-12T00:05:00Z")
        self.assertEqual(marker.read_bytes(), b"123\toriginal owner\n")
        self.assertFalse(Path(str(self.ledger) + ".lock").exists())

    def test_interrupted_owner_record_does_not_leave_an_ownerless_ledger_lock(self):
        payload = self.completion_fixture()
        before = self.ledger.read_bytes()
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        ps = bin_dir / "ps"
        ps.write_text(
            '#!/bin/sh\n'
            'if [ -d "$LOCK_PATH" ]; then kill -"$INTERRUPT_SIGNAL" "$4"; fi\n'
            'exec "$REAL_PS" "$@"\n', encoding="utf-8",
        )
        ps.chmod(0o755)
        for args in (("complete",), ("recover", "--stale-after-seconds", "300")):
            for interrupt in ("INT", "TERM"):
                with self.subTest(command=args[0], signal=interrupt):
                    result = self.chain(
                        *args, payload=payload,
                        PATH=str(bin_dir) + os.pathsep + self.env["PATH"],
                        REAL_PS=shutil.which("ps"), INTERRUPT_SIGNAL=interrupt,
                        LOCK_PATH=str(self.ledger) + ".lock",
                    )
                    self.assertEqual(result.returncode, 130, result.stderr)
                    self.assertEqual(self.ledger.read_bytes(), before)
                    self.assertFalse(Path(str(self.ledger) + ".lock").exists())
                    self.assertFalse(Path(str(self.ledger) + ".lock.recovery").exists())
        self.assertEqual(self.chain("complete", payload=payload).returncode, 0)

    def interrupt_at_checkpoint(self, child, ready, release, interrupt):
        self.addCleanup(release.touch)
        self.wait_for(ready.exists, child)
        child.send_signal(interrupt)
        try:
            child.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            pass
        finally:
            release.touch()
        output, error = child.communicate(timeout=10)
        status = child.returncode
        if status < 0:
            status = 128 - status
        self.assertEqual(status, 130, output + error)
        self.assertNotIn("Traceback", error)

    def test_command_signals_cover_default_ledger_discovery(self):
        payload = self.completion_fixture()
        before = self.ledger.read_bytes()
        commands = self.root / "discovery-bin"
        commands.mkdir()
        ready, release = self.root / "discovery-ready", self.root / "discovery-release"
        wrapper = commands / "git"
        wrapper.write_text(
            "#!" + sys.executable + "\n"
            "import os\nfrom pathlib import Path\nimport sys\nimport time\n"
            "args = sys.argv[1:]\n"
            "if any(args[i:i+2] == ['worktree', 'list'] for i in range(len(args))):\n"
            f"    Path({str(ready)!r}).touch()\n"
            f"    while not Path({str(release)!r}).exists():\n"
            "        time.sleep(0.01)\n"
            f"os.execv({shutil.which('git')!r}, ['git', *args])\n"
        )
        wrapper.chmod(0o755)
        for args in (("complete",), ("recover", "--stale-after-seconds", "300")):
            for interrupt in (signal.SIGINT, signal.SIGTERM):
                with self.subTest(command=args[0], signal=interrupt):
                    ready.unlink(missing_ok=True)
                    release.unlink(missing_ok=True)
                    child = self.start_chain(
                        *args, payload=payload, CHAIN_LEDGER="",
                        PATH=str(commands) + os.pathsep + self.env["PATH"],
                    )
                    self.interrupt_at_checkpoint(child, ready, release, interrupt)
                    self.assertEqual(self.ledger.read_bytes(), before)
                    self.assertFalse(Path(str(self.ledger) + ".lock").exists())
                    self.assertFalse(list(self.ledger.parent.glob(".subagents.*")))

    def test_command_signals_finish_ledger_lock_cleanup(self):
        payload = self.completion_fixture()
        schedule = self.root / "cleanup-schedule"
        schedule.mkdir()
        ready, release = self.root / "cleanup-ready", self.root / "cleanup-release"
        lock = Path(str(self.ledger) + ".lock")
        (schedule / "sitecustomize.py").write_text(
            "import os\nfrom pathlib import Path\nimport time\n"
            "original_rmdir = os.rmdir\n"
            "def scheduled_rmdir(path, *args, **kwargs):\n"
            f"    if os.fspath(path) == {str(lock)!r}:\n"
            f"        Path({str(ready)!r}).touch()\n"
            f"        while not Path({str(release)!r}).exists():\n"
            "            time.sleep(0.01)\n"
            "    return original_rmdir(path, *args, **kwargs)\n"
            "os.rmdir = scheduled_rmdir\n"
        )
        for args in (("complete",), ("recover", "--stale-after-seconds", "300")):
            for interrupt in (signal.SIGINT, signal.SIGTERM):
                with self.subTest(command=args[0], signal=interrupt):
                    ready.unlink(missing_ok=True)
                    release.unlink(missing_ok=True)
                    child = self.start_chain(
                        *args, payload=payload, PYTHONPATH=str(schedule),
                    )
                    try:
                        self.interrupt_at_checkpoint(child, ready, release, interrupt)
                        self.assertFalse(lock.exists())
                        self.assertFalse(Path(str(lock) + ".recovery").exists())
                        self.assertFalse(list(self.ledger.parent.glob(".subagents.*")))
                    finally:
                        release.touch()
                        if child.poll() is None:
                            child.terminate()
                        child.communicate(timeout=10)
                        if lock.exists():
                            shutil.rmtree(lock)

    def cleanup_handoff_environment(self):
        schedule = self.root / "cleanup-handoff"
        schedule.mkdir()
        (schedule / "sitecustomize.py").write_text("""
import builtins
import errno
import os
from pathlib import Path
import signal
import tempfile

root = Path(os.environ["CLEANUP_ROOT"])
stage = os.environ["CLEANUP_STAGE"]
fired = root / "cleanup-fired"

def fault():
    if not fired.exists():
        fired.touch()
        os.kill(os.getpid(), getattr(signal, "SIG" + os.environ["CLEANUP_SIGNAL"]))

marker = os.environ.get("CLEANUP_MARKER")
original_unlink = os.unlink
def scheduled_unlink(path, *args, **kwargs):
    result = original_unlink(path, *args, **kwargs)
    if (stage == "marker-unlink" and os.fspath(path) == marker
            or stage == "temporary-unlink" and Path(path).name.startswith(".subagents.")):
        fault()
    return result
os.unlink = scheduled_unlink

original_rmdir = os.rmdir
def scheduled_rmdir(path, *args, **kwargs):
    if marker and os.fspath(path) == os.path.dirname(marker):
        if stage in ("marker-restore", "marker-restore-close"):
            raise OSError(errno.EACCES, "scheduled metadata retention")
        result = original_rmdir(path, *args, **kwargs)
        if stage == "metadata-remove":
            fault()
        return result
    return original_rmdir(path, *args, **kwargs)
os.rmdir = scheduled_rmdir

class MarkerFile:
    def __init__(self, stream):
        self.stream = stream
    def __getattr__(self, name):
        return getattr(self.stream, name)
    def __enter__(self):
        self.stream.__enter__()
        return self
    def __exit__(self, *args):
        result = self.stream.__exit__(*args)
        if stage == "marker-restore-close" and "w" in self.stream.mode:
            fault()
        return result
    def read(self, *args):
        result = self.stream.read(*args)
        if stage == "marker-read":
            fault()
        return result
    def write(self, data):
        result = self.stream.write(data)
        if stage == "marker-restore":
            fault()
        return result

original_open = builtins.open
def scheduled_open(path, *args, **kwargs):
    stream = original_open(path, *args, **kwargs)
    if isinstance(path, (str, bytes, os.PathLike)) and os.fsdecode(path) == marker:
        return MarkerFile(stream)
    return stream
builtins.open = scheduled_open

class TemporaryFile:
    def __init__(self, stream):
        self.stream = stream
    def __getattr__(self, name):
        return getattr(self.stream, name)
    def __enter__(self):
        self.stream.__enter__()
        return self
    def __exit__(self, *args):
        result = self.stream.__exit__(*args)
        if stage == "temporary-close":
            fault()
        return result
    def write(self, data):
        result = self.stream.write(data)
        if stage == "temporary-write":
            fault()
        if stage == "temporary-unlink":
            raise OSError(errno.EIO, "scheduled write failure before temporary cleanup")
        return result
    def close(self):
        result = self.stream.close()
        if stage == "temporary-close":
            fault()
        return result

original_temporary = tempfile.NamedTemporaryFile
def scheduled_temporary(*args, **kwargs):
    result = original_temporary(*args, **kwargs)
    if Path(result.name).name.startswith(".subagents."):
        if stage == "temporary-allocate":
            fault()
        return TemporaryFile(result)
    return result
tempfile.NamedTemporaryFile = scheduled_temporary

original_replace = os.replace
def scheduled_replace(source, destination, *args, **kwargs):
    result = original_replace(source, destination, *args, **kwargs)
    if stage == "temporary-replace" and os.fspath(destination) == os.environ["CLEANUP_LEDGER"]:
        fault()
    return result
os.replace = scheduled_replace
""")
        return {
            "PYTHONPATH": str(schedule), "CLEANUP_ROOT": str(self.root),
            "CLEANUP_LEDGER": str(self.ledger),
        }

    def test_marker_unlink_registers_restoration_before_in_memory_signals(self):
        payload, worktree, marker = self.linked_completion_fixture()
        environment = self.cleanup_handoff_environment()
        original_row = self.rows()[0]
        for args in (("complete",), ("recover", "--stale-after-seconds", "0")):
            for stage in ("marker-read", "marker-unlink", "metadata-remove",
                          "marker-restore", "marker-restore-close"):
                for interrupt in ("INT", "TERM"):
                    with self.subTest(command=args[0], stage=stage, signal=interrupt):
                        self.write_rows([original_row])
                        before = self.ledger.read_bytes()
                        (self.root / "cleanup-fired").unlink(missing_ok=True)
                        try:
                            result = self.chain(
                                *args, payload=payload, **environment,
                                CLEANUP_STAGE=stage, CLEANUP_SIGNAL=interrupt,
                                CLEANUP_MARKER=str(marker),
                            )
                            self.assertTrue((self.root / "cleanup-fired").exists(), result.stderr)
                            self.assertEqual(result.returncode, 130, result.stderr)
                            self.assertEqual(self.ledger.read_bytes(), before)
                            self.assertTrue(worktree.is_dir())
                            self.assertTrue(marker.exists(), "interrupted cleanup lost the owner marker")
                            self.assertEqual(marker.read_bytes(), b"123\toriginal owner\n")
                            self.assertFalse(Path(str(self.ledger) + ".lock").exists())
                            self.assertFalse(Path(str(self.ledger) + ".lock.recovery").exists())
                            self.assertFalse(list(self.ledger.parent.glob(".subagents.*")))
                            self.assertEqual(self.chain(
                                "recover", "--stale-after-seconds", "999999999",
                                "--now", "2026-10-12T00:00:01Z",
                            ).returncode, 0)
                        finally:
                            if worktree.exists():
                                marker.parent.mkdir(exist_ok=True)
                                marker.write_bytes(b"123\toriginal owner\n")

    def test_temporary_allocation_registers_cleanup_before_in_memory_signals(self):
        environment = self.cleanup_handoff_environment()
        for args in (("complete",), ("recover", "--stale-after-seconds", "0",
                                       "--now", "2026-10-12T00:05:00Z")):
            for stage in ("temporary-allocate", "temporary-write", "temporary-close",
                          "temporary-replace", "temporary-unlink"):
                for interrupt in ("INT", "TERM"):
                    with self.subTest(command=args[0], stage=stage, signal=interrupt):
                        payload = self.completion_fixture()
                        before = self.ledger.read_bytes()
                        (self.root / "cleanup-fired").unlink(missing_ok=True)
                        try:
                            result = self.chain(
                                *args, payload=payload, **environment,
                                CLEANUP_STAGE=stage, CLEANUP_SIGNAL=interrupt,
                            )
                            self.assertTrue((self.root / "cleanup-fired").exists(), result.stderr)
                            self.assertEqual(result.returncode, 130, result.stderr)
                            if stage == "temporary-replace":
                                row = self.rows()[0]
                                self.assertEqual(row["outcome"], "published" if args[0] == "complete"
                                                 else "reclaimed")
                                self.assertEqual(row["finish_time"], "2026-10-12T00:01:00Z"
                                                 if args[0] == "complete" else "2026-10-12T00:05:00Z")
                            else:
                                self.assertEqual(self.ledger.read_bytes(), before)
                            self.assertFalse(Path(str(self.ledger) + ".lock").exists())
                            self.assertFalse(Path(str(self.ledger) + ".lock.recovery").exists())
                            self.assertFalse(list(self.ledger.parent.glob(".subagents.*")))
                            self.assertEqual(self.chain(
                                "recover", "--stale-after-seconds", "999999999",
                                "--now", "2026-10-12T00:00:01Z",
                            ).returncode, 0)
                        finally:
                            for path in self.ledger.parent.glob(".subagents.*"):
                                path.unlink()

    def guard_fault_environment(self):
        schedule = self.root / "guard-fault-schedule"
        schedule.mkdir(exist_ok=True)
        (schedule / "sitecustomize.py").write_text("""
import builtins
import errno
import os
from pathlib import Path
import signal
import time

root = Path(os.environ["FAULT_ROOT"])
lock = os.environ["FAULT_LOCK"]
recovery = lock + ".recovery"
stage = os.environ["FAULT_STAGE"]
failure = os.environ["FAULT_FAILURE"]
fired = root / "fault-fired"
closed = 0

def fault():
    if fired.exists():
        return
    fired.touch()
    if failure == "error":
        raise OSError(errno.EIO, "scheduled acquisition failure")
    os.kill(os.getpid(), getattr(signal, "SIG" + failure))

original_mkdir = os.mkdir
def scheduled_mkdir(path, *args, **kwargs):
    result = original_mkdir(path, *args, **kwargs)
    if os.fspath(path) == lock and stage == "ledger-mkdir":
        fault()
    return result
os.mkdir = scheduled_mkdir

original_path_mkdir = Path.mkdir
def scheduled_path_mkdir(path, *args, **kwargs):
    result = original_path_mkdir(path, *args, **kwargs)
    if os.fspath(path) == recovery and stage == "mkdir":
        fault()
    return result
Path.mkdir = scheduled_path_mkdir

original_write_text = Path.write_text
def scheduled_write_text(path, data, *args, **kwargs):
    if os.fspath(path) == recovery + "/pid" and stage in ("owner", "rollback-recovery"):
        original_write_text(path, data[:3], *args, **kwargs)
        fault()
    return original_write_text(path, data, *args, **kwargs)
Path.write_text = scheduled_write_text

class ScheduledFile:
    def __init__(self, stream, path):
        self.stream, self.path = stream, path
    def __getattr__(self, name):
        return getattr(self.stream, name)
    def __enter__(self):
        self.stream.__enter__()
        return self
    def __exit__(self, *args):
        global closed
        result = self.stream.__exit__(*args)
        if self.path == recovery + ".guard":
            closed += 1
            if (stage == "guard-return" and closed == 1
                    or stage == "ledger-return" and closed == 2):
                fault()
            target = 1 if stage == "rollback-recovery" else 2
            if stage.startswith("rollback-") and closed == target:
                (root / "fault-paused").touch()
                while not (root / "fault-resume").exists():
                    time.sleep(0.01)
        return result
    def write(self, data):
        if self.path == lock + "/pid" and stage in ("ledger-owner", "rollback-ledger"):
            self.stream.write(data[:3])
            self.stream.flush()
            fault()
        return self.stream.write(data)

original_open = builtins.open
def scheduled_open(path, *args, **kwargs):
    stream = original_open(path, *args, **kwargs)
    if isinstance(path, (str, bytes, os.PathLike)):
        spelling = os.fsdecode(path)
        if spelling in (recovery + ".guard", lock + "/pid"):
            return ScheduledFile(stream, spelling)
    return stream
builtins.open = scheduled_open
""")
        return {
            "PYTHONPATH": str(schedule), "FAULT_ROOT": str(self.root),
            "FAULT_LOCK": str(self.ledger) + ".lock",
        }

    def reset_guard_fault(self):
        for name in ("fault-fired", "fault-paused", "fault-resume"):
            (self.root / name).unlink(missing_ok=True)

    def assert_next_writers_progress(self):
        result = self.chain(
            "bind", "--worktree", str(self.root), "--session-id", "parent",
            "--agent-id", "next-writer", "--agent-type", "research-agent",
            "--agent-name", "research",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.rows()[0]["agent_id"], "next-writer")
        result = self.chain(
            "recover", "--stale-after-seconds", "300", "--now", "2026-10-12T00:00:01Z",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["recovered"], 0)

    def check_guard_faults(self, stages, failures):
        environment = self.guard_fault_environment()
        lock = Path(str(self.ledger) + ".lock")
        recovery = Path(str(lock) + ".recovery")
        for args in (("complete",), ("recover", "--stale-after-seconds", "300")):
            for stage in stages:
                for failure in failures:
                    with self.subTest(command=args[0], stage=stage, failure=failure):
                        payload = self.completion_fixture()
                        row = self.rows()[0]
                        row["agent_id"] = ""
                        self.write_rows([row])
                        before = self.ledger.read_bytes()
                        self.reset_guard_fault()
                        try:
                            result = self.chain(
                                *args, payload=payload, **environment,
                                FAULT_STAGE=stage, FAULT_FAILURE=failure,
                            )
                            self.assertTrue((self.root / "fault-fired").exists())
                            self.assertEqual(result.returncode, 1 if failure == "error" else 130,
                                             result.stderr)
                            self.assertEqual(self.ledger.read_bytes(), before)
                            self.assertFalse(recovery.exists())
                            self.assertFalse(lock.exists())
                            self.assert_next_writers_progress()
                        finally:
                            for path in (lock, recovery):
                                if path.exists():
                                    shutil.rmtree(path)

    def test_partial_recovery_acquisition_handles_signals_and_io_errors(self):
        self.check_guard_faults(
            ("mkdir", "owner", "ledger-mkdir", "ledger-owner"), ("INT", "TERM", "error"),
        )

    def test_published_guard_and_ledger_transfer_interrupt_cleanup_ownership(self):
        self.check_guard_faults(("guard-return", "ledger-return"), ("INT", "TERM", "error"))

    def test_failed_acquisition_cannot_remove_a_successor(self):
        environment = self.guard_fault_environment()
        lock = Path(str(self.ledger) + ".lock")
        recovery = Path(str(lock) + ".recovery")
        commands = self.root / "successor-bin"
        commands.mkdir()
        wrapper = commands / "wrapper"
        wrapper.write_text("#!" + sys.executable + "\n" + """
import os
from pathlib import Path
import sys
import time
root = Path(os.environ["FAULT_ROOT"])
command = Path(sys.argv[0]).name
if (command == "mkdir" and os.environ["SUCCESSOR_STAGE"] == "recovery"
        and sys.argv[1:] == [os.environ["FAULT_LOCK"]]
        or command == "mv" and os.environ["SUCCESSOR_STAGE"] == "ledger"
        and sys.argv[-1] == os.environ["SUCCESSOR_LEDGER"]):
    (root / "successor-ready").touch()
    while not (root / "successor-resume").exists():
        time.sleep(0.01)
os.execv(os.environ["REAL_" + command.upper()], [command, *sys.argv[1:]])
""")
        wrapper.chmod(0o755)
        for command in ("mkdir", "mv"):
            (commands / command).symlink_to(wrapper)
        for args in (("complete",), ("recover", "--stale-after-seconds", "300")):
            for resource in ("recovery", "ledger"):
                with self.subTest(command=args[0], resource=resource):
                    payload = self.completion_fixture()
                    row = self.rows()[0]
                    row["agent_id"] = ""
                    self.write_rows([row])
                    self.reset_guard_fault()
                    for name in ("successor-ready", "successor-resume"):
                        (self.root / name).unlink(missing_ok=True)
                    failed = self.start_chain(
                        *args, payload=payload, **environment,
                        FAULT_STAGE="rollback-" + resource, FAULT_FAILURE="error",
                    )
                    successor = None
                    try:
                        self.wait_for((self.root / "fault-paused").exists, failed)
                        successor = self.start_chain(
                            "bind", "--worktree", str(self.root), "--session-id", "parent",
                            "--agent-id", "successor", "--agent-type", "research-agent",
                            "--agent-name", "research", CHAIN_LOCK_STALE_SECONDS="0",
                            PATH=str(commands) + os.pathsep + self.env["PATH"],
                            FAULT_ROOT=str(self.root), FAULT_LOCK=str(lock),
                            SUCCESSOR_STAGE=resource, SUCCESSOR_LEDGER=str(self.ledger),
                            REAL_MKDIR=shutil.which("mkdir"), REAL_MV=shutil.which("mv"),
                        )
                        self.wait_for((self.root / "successor-ready").exists, successor)
                        owner = (recovery if resource == "recovery" else lock) / "pid"
                        expected_owner = owner.read_bytes()
                        (self.root / "fault-resume").touch()
                        output, error = failed.communicate(timeout=10)
                        self.assertEqual(failed.returncode, 1, output + error)
                        self.assertEqual(owner.read_bytes(), expected_owner)
                        self.assertIsNone(successor.poll())
                        (self.root / "successor-resume").touch()
                        self.assert_finished(successor)
                        self.assertEqual(self.rows()[0]["agent_id"], "successor")
                        self.assertFalse(lock.exists())
                        self.assertFalse(recovery.exists())
                    finally:
                        (self.root / "fault-resume").touch()
                        (self.root / "successor-resume").touch()
                        for child in (failed, successor):
                            if child is not None:
                                if child.poll() is None:
                                    child.terminate()
                                child.communicate(timeout=10)
                        for path in (lock, recovery):
                            if path.exists():
                                shutil.rmtree(path)


if __name__ == "__main__":
    unittest.main()
