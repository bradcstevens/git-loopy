# Generated from `skills/setup-git-loopy-skills/scripts/chain_ledger.py` by `scripts/sync-shared-skill-resources.py`; do not edit directly.
"""Repository lookup, ledger storage and interoperable ledger locks."""

import datetime
from contextlib import ExitStack, contextmanager
import fcntl
import glob
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import uuid
from typing import Optional


LEDGER_RELATIVE_PATH = os.path.join(".git-loopy", "subagents.jsonl")


def repository_root(cwd: str) -> str:
    def git(*args: str, directory: str = cwd) -> str:
        return subprocess.check_output(
            ["git", "-C", directory, *args], text=True, stderr=subprocess.PIPE,
        ).strip()

    def resolved(directory: str, path: str) -> str:
        return os.path.realpath(os.path.join(directory, path))

    worktrees = git("worktree", "list", "--porcelain")
    main = next(
        (line[len("worktree "):] for line in worktrees.splitlines()
         if line.startswith("worktree ")), None,
    )
    if not main:
        raise ValueError("could not resolve repository root")
    common = resolved(cwd, git("rev-parse", "--git-common-dir"))
    if os.path.realpath(main) != common:
        return main

    git_dir = resolved(cwd, git("rev-parse", "--git-dir"))
    current = resolved(cwd, git("rev-parse", "--show-toplevel"))
    anchor = os.path.join(common, "git-loopy-worktree-root")
    if not os.path.lexists(anchor):
        if git_dir != common:
            raise ValueError("repository root is not recorded for this separate-git-dir repository")
        try:
            os.symlink(current, anchor)
        except FileExistsError:
            if not os.path.islink(anchor):
                raise ValueError("could not record repository root: " + anchor)
    if not os.path.islink(anchor):
        raise ValueError("could not read repository root: " + anchor)
    recorded = os.readlink(anchor)
    recorded_common = resolved(recorded, git("rev-parse", "--git-common-dir", directory=recorded))
    if recorded_common != common:
        raise ValueError("recorded repository root belongs to a different repository: " + recorded)
    return recorded


def parse_process_start(value: str) -> Optional[datetime.datetime]:
    normalized = " ".join(value.split())
    try:
        parsed = datetime.datetime.strptime(normalized, "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None
    if normalized.split()[0] != parsed.strftime("%a"):
        return None
    return parsed


def process_start(pid: int) -> str:
    return " ".join(subprocess.check_output(
        ["ps", "-o", "lstart=", "-p", str(pid)],
        text=True, env={**os.environ, "TZ": "UTC"},
    ).split())


def owner_is_gone(pid: int, owner_start: str) -> bool:
    try:
        if pid <= 0:
            raise ProcessLookupError
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    try:
        current_start = process_start(pid)
    except subprocess.CalledProcessError:
        return False
    recorded = parse_process_start(owner_start)
    current = parse_process_start(current_start)
    if recorded is None or current is None:
        return False
    return current != recorded


def claim_is_stale(claim_dir: str, stale_after_seconds: int) -> bool:
    try:
        with open(os.path.join(claim_dir, "pid"), encoding="utf-8") as owner:
            pid_text, owner_start = owner.read().rstrip("\n").split("\t", 1)
            pid = int(pid_text)
    except (FileNotFoundError, ValueError):
        try:
            return (
                stale_after_seconds >= 0
                and time.time() - os.stat(claim_dir).st_mtime >= stale_after_seconds
            )
        except FileNotFoundError:
            return False
    return owner_is_gone(pid, owner_start)


def lock_is_stale(lock_dir: str) -> bool:
    try:
        stale_after = int(os.environ.get("CHAIN_LOCK_STALE_SECONDS", "300"))
    except ValueError:
        stale_after = -1
    return claim_is_stale(lock_dir, stale_after)


def release_lock(lock_dir: str) -> None:
    try:
        os.unlink(os.path.join(lock_dir, "pid"))
    except FileNotFoundError:
        pass
    try:
        os.rmdir(lock_dir)
    except FileNotFoundError:
        pass


def write_owner(lock_dir: str) -> None:
    start = process_start(os.getpid())
    with open(os.path.join(lock_dir, "pid"), "w", encoding="utf-8") as owner:
        owner.write(f"{os.getpid()}\t{start}\n")


def reclaim(lock_dir: str) -> None:
    claimed = f"{lock_dir}.reclaim.{os.getpid()}.{uuid.uuid4().hex}"
    try:
        os.rename(lock_dir, claimed)
    except FileNotFoundError:
        return
    release_lock(claimed)


def recovery_guard(command, directory, pid, start, stale_after_seconds):
    recovery = Path(directory + ".recovery")
    owner = f"{pid}\t{start}\n"
    # Never unlink the guard: every contender must lock the same inode.
    with open(str(recovery) + ".guard", "a") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        if command == "recovery-release":
            try:
                if (recovery / "pid").read_text() != owner:
                    return False
            except FileNotFoundError:
                return not recovery.exists()
        elif recovery.exists():
            try:
                # A busy release can leave this same live owner's marker behind.
                if (
                    (recovery / "pid").read_text() == owner
                    and parse_process_start(start) is not None
                ):
                    return True
            except FileNotFoundError:
                pass
            if not claim_is_stale(str(recovery), stale_after_seconds):
                return False
        if recovery.exists():
            (recovery / "pid").unlink(missing_ok=True)
            recovery.rmdir()
        if command == "recovery-acquire":
            created = False
            try:
                with defer_interrupts():
                    try:
                        recovery.mkdir()
                    except FileExistsError:
                        raise
                    except BaseException:
                        release_lock(str(recovery))
                        raise
                    created = True
                    (recovery / "pid").write_text(owner)
            except BaseException:
                # Roll back before releasing the stable guard, never a successor's directory.
                with defer_interrupts():
                    if created:
                        release_lock(str(recovery))
                raise
        return True


def try_acquire_lock(lock_dir: str, on_acquired=None) -> bool:
    """Serialize creation and stale checks so a successor cannot be reclaimed."""
    start = process_start(os.getpid())
    try:
        stale_after = int(os.environ.get("CHAIN_LOCK_STALE_SECONDS", "300"))
    except ValueError:
        stale_after = -1
    recovery_pending = False
    created = False
    transferred = False
    try:
        with defer_interrupts():
            recovery_pending = True
            guarded = recovery_guard("recovery-acquire", lock_dir, os.getpid(), start, stale_after)
        if not guarded:
            return False
        try:
            with defer_interrupts():
                try:
                    os.mkdir(lock_dir)
                except FileExistsError:
                    raise
                except BaseException:
                    release_lock(lock_dir)
                    raise
                created = True
        except FileExistsError:
            if lock_is_stale(lock_dir):
                reclaim(lock_dir)
            return False
        write_owner(lock_dir)
        with defer_interrupts():
            recovery_guard("recovery-release", lock_dir, os.getpid(), start, stale_after)
            recovery_pending = False
            if on_acquired is not None:
                # The command must own cleanup before a pending signal can be delivered.
                on_acquired()
                transferred = True
        return True
    except BaseException:
        with defer_interrupts():
            if created and not transferred:
                release_lock(lock_dir)
        raise
    finally:
        with defer_interrupts():
            if recovery_pending:
                recovery_guard("recovery-release", lock_dir, os.getpid(), start, stale_after)


def acquire_lock(lock_dir: str, timeout: Optional[float] = 1, on_acquired=None) -> bool:
    """Create under the shared recovery guard; None waits indefinitely."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        if try_acquire_lock(lock_dir, on_acquired):
            return True
        if deadline is not None and time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def cleanup_replacements(ledger_path: str) -> None:
    for replacement in glob.glob(os.path.join(os.path.dirname(ledger_path), ".subagents.*")):
        try:
            os.unlink(replacement)
        except FileNotFoundError:
            pass


def read_ledger(ledger_path: str) -> Optional[list]:
    try:
        return load_ledger(ledger_path, missing_ok=False)
    except (OSError, json.JSONDecodeError):
        return None


def load_ledger(ledger_path: str, missing_ok: bool = True) -> list:
    """Strict command-side load; unlike reenter, missing ledgers start empty."""
    if missing_ok and not os.path.exists(ledger_path):
        return []
    with open(ledger_path, encoding="utf-8") as ledger:
        return [json.loads(line) for line in ledger if line.strip()]


@contextmanager
def defer_interrupts():
    """Deliver graceful interrupts after ownership updates or cleanup finish."""
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


@contextmanager
def locked_ledger(ledger_path: str):
    lock_dir = ledger_path + ".lock"
    os.makedirs(os.path.dirname(ledger_path) or ".", exist_ok=True)
    acquired = False

    def own_lock():
        nonlocal acquired
        acquired = True

    try:
        acquire_lock(lock_dir, timeout=None, on_acquired=own_lock)
        yield
    finally:
        with defer_interrupts():
            if acquired:
                release_lock(lock_dir)


@contextmanager
def ledger_rewrite(ledger_path: str, rows: list):
    """Stage rows before worktree cleanup, then publish under the caller's lock."""
    replacement = None
    try:
        with ExitStack() as resources:
            with defer_interrupts():
                temporary = resources.enter_context(tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=os.path.dirname(ledger_path) or ".",
                    prefix=".subagents.", delete=False,
                ))
                replacement = temporary.name
            for row in rows:
                temporary.write(json.dumps(row, separators=(",", ":")) + "\n")
        yield
        os.replace(replacement, ledger_path)
    finally:
        with defer_interrupts():
            if replacement is not None:
                try:
                    os.unlink(replacement)
                except FileNotFoundError:
                    pass


def write_ledger(ledger_path: str, rows: list) -> bool:
    try:
        with ledger_rewrite(ledger_path, rows):
            pass
        return True
    except OSError:
        return False


def is_open(row: dict) -> bool:
    return not row.get("finish_time")


def matches_worktree(row: dict, worktree: str) -> bool:
    return (
        isinstance(row.get("worktree"), str)
        and bool(row["worktree"])
        and os.path.realpath(row["worktree"]) == os.path.realpath(worktree)
    )


def matches_run(row: dict, payload: dict) -> bool:
    if not is_open(row) or row.get("session_id") != payload["sessionId"]:
        return False
    if "agentId" in payload:
        return (
            row.get("agent_id") == payload["agentId"]
            and row.get("agent_type") == payload["agentType"]
        )
    return matches_worktree(row, payload["cwd"]) and row.get("agent_type") == payload["agentName"]
