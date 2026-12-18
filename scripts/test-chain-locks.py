#!/usr/bin/env python3
"""Schedule concurrent recoverers across a ledger-lock ownership handoff."""

import fcntl
from concurrent.futures import ThreadPoolExecutor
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


ROOT = Path(__file__).resolve().parents[1]
CHAIN = ROOT / "skills/setup-git-loopy-skills/scripts/chain.sh"


class ConcurrentRecovery(unittest.TestCase):
    def test_recovery_stale_check_cannot_remove_a_successor(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory).resolve()
            ledger = fixture / "subagents.jsonl"
            lock = Path(str(ledger) + ".lock")
            recovery = Path(str(lock) + ".recovery")
            recovery.mkdir()
            (recovery / "pid").write_text("999999\tstale process\n")
            ledger.write_text("")
            children = []

            def wait_for(name, timeout=10):
                deadline = time.monotonic() + timeout
                while not (fixture / name).exists():
                    if time.monotonic() >= deadline:
                        self.fail("timed out waiting for " + name)
                    time.sleep(0.01)

            schedule = fixture / "schedule"
            schedule.mkdir()
            (schedule / "sitecustomize.py").write_text("""
import os
from pathlib import Path
import sys
import time
original_kill = os.kill
def scheduled_kill(pid, number):
    if number == 0 and pid == 999999:
        root = Path(os.environ["LOCK_FIXTURE"])
        (root / "owner-read").touch()
        while not (root / "check-owner").exists():
            time.sleep(0.01)
    return original_kill(pid, number)
os.kill = scheduled_kill
""")
            commands = fixture / "bin"
            commands.mkdir()
            wrapper = commands / "mkdir"
            wrapper.write_text("#!" + sys.executable + "\n" + """
import os
from pathlib import Path
import sys
import time
root = Path(os.environ["LOCK_FIXTURE"])
if sys.argv[1:] == [os.environ["LOCK_PATH"]]:
    (root / "successor-ready").touch()
    while not (root / "release-successor").exists():
        time.sleep(0.01)
os.execv(os.environ["REAL_MKDIR"], ["mkdir", *sys.argv[1:]])
""")
            wrapper.chmod(0o755)
            env = {
                **os.environ, "LOCK_FIXTURE": str(fixture), "LOCK_PATH": str(lock),
                "REAL_MKDIR": shutil.which("mkdir"),
            }
            arguments = [str(CHAIN), "recover", "--ledger", str(ledger),
                         "--stale-after-seconds", "3600"]

            def launch(environment):
                child = subprocess.Popen(
                    arguments, env=environment, text=True, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, start_new_session=True,
                )
                children.append(child)
                return child

            try:
                stale_reader = launch({**env, "PYTHONPATH": str(schedule)})
                wait_for("owner-read")
                successor = launch({
                    **env, "PATH": str(commands) + os.pathsep + env["PATH"],
                })
                deadline = time.monotonic() + 10
                while not (fixture / "successor-ready").exists():
                    guard = Path(str(recovery) + ".guard")
                    if guard.exists():
                        with guard.open("a") as descriptor:
                            try:
                                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            except BlockingIOError:
                                break
                    if time.monotonic() >= deadline:
                        self.fail("successor neither reached acquisition nor met a held guard")
                    time.sleep(0.01)
                (fixture / "check-owner").touch()
                output, error = stale_reader.communicate(timeout=10)
                (fixture / "release-successor").touch()
                successor_output, successor_error = successor.communicate(timeout=10)
                self.assertEqual(stale_reader.returncode, 0, error)
                self.assertEqual(successor.returncode, 0, successor_error)
                self.assertEqual(json.loads(output)["recovered"], 0)
                self.assertEqual(json.loads(successor_output)["recovered"], 0)
                self.assertFalse(lock.exists())
                self.assertFalse(recovery.exists())
            finally:
                for name in ("check-owner", "release-successor"):
                    (fixture / name).touch()
                for child in children:
                    try:
                        child.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGTERM)
                        child.communicate(timeout=10)

    def test_stale_check_cannot_reclaim_a_successors_lock(self):
        self.check_handoff(bash_writer=False)

    def test_stale_check_cannot_reclaim_a_bash_successors_lock(self):
        self.check_handoff(bash_writer=True)

    def check_handoff(self, bash_writer):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory).resolve()
            ledger = fixture / "subagents.jsonl"
            lock = Path(str(ledger) + ".lock")
            children = []

            def wait_for(name, timeout=10):
                deadline = time.monotonic() + timeout
                while not (fixture / name).exists():
                    if time.monotonic() >= deadline:
                        self.fail("timed out waiting for " + name)
                    time.sleep(0.01)

            def launch(arguments, env=None):
                process = subprocess.Popen(
                    arguments, env=env, text=True, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, start_new_session=True,
                )
                children.append(process)
                return process

            holder = launch([sys.executable, "-c", """
import os
from pathlib import Path
import subprocess
import sys
import time
root = Path(sys.argv[1])
lock = Path(sys.argv[2])
lock.mkdir()
start = " ".join(subprocess.check_output(
    ["ps", "-o", "lstart=", "-p", str(os.getpid())],
    text=True, env={**os.environ, "TZ": "UTC"},
).split())
(lock / "pid").write_text(f"{os.getpid()}\\t{start}\\n")
(root / "holder-ready").touch()
while not (root / "release-holder").exists():
    time.sleep(0.01)
(lock / "pid").unlink()
lock.rmdir()
""", str(fixture), str(lock)])
            try:
                wait_for("holder-ready")
                owner = (lock / "pid").read_text().rstrip("\n").split("\t", 1)
                rows = [{
                    "route": "/research", "target": "issue-42",
                    "spawn_time": "2026-08-22T00:00:00Z",
                    "worktree": str(fixture), "chain_depth": 1,
                    "parent_pid": int(owner[0]), "parent_start": owner[1],
                    "finish_time": "", "outcome": "", "in_place": True,
                }]
                if bash_writer:
                    start = " ".join(subprocess.check_output(
                        ["ps", "-o", "lstart=", "-p", str(os.getpid())],
                        text=True, env={**os.environ, "TZ": "UTC"},
                    ).split())
                    rows.append({
                        "route": "/research", "target": "issue-43",
                        "spawn_time": "2026-08-22T00:00:00Z",
                        "worktree": str(fixture / "other"), "chain_depth": 1,
                        "parent_pid": os.getpid(), "parent_start": start,
                        "finish_time": "", "outcome": "", "in_place": True,
                    })
                ledger.write_text("".join(json.dumps(row) + "\n" for row in rows))
                commands = fixture / "bin"
                commands.mkdir()
                wrapper = commands / "wrapper"
                wrapper.write_text("#!" + sys.executable + "\n" + """
import os
from pathlib import Path
import sys
import time
root = Path(os.environ["LOCK_FIXTURE"])
lock = os.environ["LOCK_PATH"]
command = Path(sys.argv[0]).name
def pause(ready, proceed):
    (root / ready).touch()
    while not (root / proceed).exists():
        time.sleep(0.01)
if command == "mv" and sys.argv[-1] == os.environ["LEDGER_PATH"]:
    pause("contender-writing", "finish-contender")
os.execv(os.environ["REAL_" + command.upper()], [command, *sys.argv[1:]])
""")
                wrapper.chmod(0o755)
                for command in ("mkdir", "mv"):
                    (commands / command).symlink_to(wrapper)
                schedule = fixture / "schedule"
                schedule.mkdir()
                (schedule / "sitecustomize.py").write_text("""
import fcntl
import os
from pathlib import Path
import sys
import time
original_flock = fcntl.flock
def scheduled_flock(fd, operation):
    root = Path(os.environ["LOCK_FIXTURE"])
    if (os.environ.get("PAUSE_CONTENDER")
            and not (root / "contender-ready").exists()):
        (root / "contender-ready").touch()
        while not (root / "acquire-contender").exists():
            time.sleep(0.01)
    return original_flock(fd, operation)
fcntl.flock = scheduled_flock
original_kill = os.kill
original_replace = os.replace
def scheduled_replace(source, destination, *args, **kwargs):
    root = Path(os.environ["LOCK_FIXTURE"])
    if (os.environ.get("PAUSE_CONTENDER")
            and os.fspath(destination) == os.environ["LEDGER_PATH"]):
        (root / "contender-writing").touch()
        while not (root / "finish-contender").exists():
            time.sleep(0.01)
    return original_replace(source, destination, *args, **kwargs)
def scheduled_kill(pid, number):
    if number == 0 and pid == int(os.environ["HOLDER_PID"]):
        root = Path(os.environ["LOCK_FIXTURE"])
        (root / "owner-read").touch()
        while not (root / "check-owner").exists():
            time.sleep(0.01)
    return original_kill(pid, number)
os.kill = scheduled_kill
os.replace = scheduled_replace
""")
                env = {
                    **os.environ, "LOCK_FIXTURE": str(fixture),
                    "LOCK_PATH": str(lock), "LEDGER_PATH": str(ledger),
                    "HOLDER_PID": str(holder.pid),
                    "REAL_MKDIR": shutil.which("mkdir"),
                    "REAL_MV": shutil.which("mv"),
                }
                arguments = [
                    str(CHAIN), "recover", "--ledger", str(ledger),
                    "--stale-after-seconds", "3600", "--now", "2026-08-22T00:00:01Z",
                ]
                contender_arguments = arguments
                if bash_writer:
                    contender_arguments = [
                        str(CHAIN), "bind", "--ledger", str(ledger),
                        "--worktree", str(fixture / "other"), "--session-id", "parent",
                        "--agent-id", "child", "--agent-type", "research-agent",
                        "--agent-name", "research",
                    ]
                contender = launch(contender_arguments, {
                    **env, "PATH": str(commands) + os.pathsep + env["PATH"],
                    "PYTHONPATH": str(schedule), "PAUSE_CONTENDER": "1",
                })
                wait_for("contender-ready")
                reclaimer = launch(arguments, {**env, "PYTHONPATH": str(schedule)})
                wait_for("owner-read")
                (fixture / "release-holder").touch()
                self.assertEqual(holder.wait(timeout=10), 0)
                (fixture / "acquire-contender").touch()
                deadline = time.monotonic() + 1
                while not (fixture / "contender-writing").exists():
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.01)
                if not (fixture / "contender-writing").exists():
                    (fixture / "finish-contender").touch()
                (fixture / "check-owner").touch()
                # Reap either exited owner even while the other waits on its marker.
                with ThreadPoolExecutor(max_workers=2) as waiters:
                    reclaimer_done = waiters.submit(reclaimer.communicate, timeout=10)
                    contender_done = waiters.submit(contender.communicate, timeout=10)
                    try:
                        reclaimer_output, reclaimer_error = reclaimer_done.result()
                    finally:
                        (fixture / "finish-contender").touch()
                    contender_output, contender_error = contender_done.result()
                self.assertEqual(reclaimer.returncode, 0, reclaimer_error)
                self.assertEqual(contender.returncode, 0, contender_error)
                if bash_writer:
                    self.assertEqual(json.loads(reclaimer_output)["recovered"], 1)
                else:
                    results = [json.loads(reclaimer_output), json.loads(contender_output)]
                    self.assertEqual(sorted(row["recovered"] for row in results), [0, 1])
                rows = [json.loads(line) for line in ledger.read_text().splitlines()]
                self.assertEqual(len(rows), 2 if bash_writer else 1)
                self.assertEqual(rows[0]["outcome"], "reclaimed")
                if bash_writer:
                    self.assertEqual(rows[1]["agent_id"], "child")
                    self.assertFalse(rows[1]["finish_time"])
                self.assertFalse(lock.exists())
                self.assertFalse(Path(str(lock) + ".recovery").exists())
            finally:
                for name in ("release-holder", "acquire-contender", "check-owner",
                             "finish-contender"):
                    (fixture / name).touch()
                for child in children:
                    try:
                        child.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGTERM)
                        child.communicate(timeout=10)


if __name__ == "__main__":
    unittest.main()
