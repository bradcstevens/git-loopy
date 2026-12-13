#!/usr/bin/env python3
"""Schedule concurrent recoverers across a ledger-lock ownership handoff."""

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
    def test_stale_check_cannot_reclaim_a_successors_lock(self):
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
                ledger.write_text(json.dumps({
                    "route": "/research", "target": "issue-42",
                    "spawn_time": "2026-08-22T00:00:00Z",
                    "worktree": str(fixture), "chain_depth": 1,
                    "parent_pid": int(owner[0]), "parent_start": owner[1],
                    "finish_time": "", "outcome": "", "in_place": True,
                }) + "\n")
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
if command == "mkdir" and sys.argv[1:] in ([lock], [lock + ".recovery"]):
    if not (root / "contender-ready").exists():
        pause("contender-ready", "acquire-contender")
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
import os
from pathlib import Path
import sys
import time
original_kill = os.kill
def scheduled_kill(pid, number):
    if (number == 0 and pid == int(os.environ["HOLDER_PID"])
            and len(sys.argv) > 2 and sys.argv[1] == "claim-stale"
            and sys.argv[2] == os.environ["LOCK_PATH"]):
        root = Path(os.environ["LOCK_FIXTURE"])
        (root / "owner-read").touch()
        while not (root / "check-owner").exists():
            time.sleep(0.01)
    return original_kill(pid, number)
os.kill = scheduled_kill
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
                contender = launch(arguments, {
                    **env, "PATH": str(commands) + os.pathsep + env["PATH"],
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
                reclaimer_output, reclaimer_error = reclaimer.communicate(timeout=10)
                (fixture / "finish-contender").touch()
                contender_output, contender_error = contender.communicate(timeout=10)
                self.assertEqual(reclaimer.returncode, 0, reclaimer_error)
                self.assertEqual(contender.returncode, 0, contender_error)
                results = [json.loads(reclaimer_output), json.loads(contender_output)]
                self.assertEqual(sorted(row["recovered"] for row in results), [0, 1])
                rows = [json.loads(line) for line in ledger.read_text().splitlines()]
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["outcome"], "reclaimed")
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
