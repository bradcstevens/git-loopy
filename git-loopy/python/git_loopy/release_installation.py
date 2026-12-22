"""Credential-free Installation proof of a Rehearsal's Publication input.

This release-only entry point installs the proved archive, removes the build
tree, denies catalog fetches, and exercises setup, unchanged refresh, legacy
migration, read-only inspection, update, repair, Planner preparation, Run
preflight, profile access, and fail-closed snapshot/ownership/interruption
refusals and recovery in disposable homes with substitute external services.
It neither runs nor confirms a Release smoke, and never publishes anything.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

from git_loopy._installation_proof_fakes import (
    install_substitute_tools,
    write_executable,
)
from git_loopy.catalog_snapshot import (
    SNAPSHOT_DIRNAME,
    SNAPSHOT_SOURCE_ID,
    CatalogSnapshot,
    CatalogSnapshotError,
    format_snapshot_identity,
    load_packaged_snapshot,
    stage_catalog_snapshot,
)
from git_loopy.labels import read_run_required_vocabulary
from git_loopy.release_smoke import (
    BLOCKED,
    EXIT_CODES,
    FAILED,
    INCONCLUSIVE,
    OBSERVED,
    PASSED,
    BoundCandidate,
    CandidateInstallationError,
    CandidateInstaller,
    InstalledCandidate,
    Observation,
    SmokeBlocked,
    SmokeCandidateError,
    UvToolInstaller,
    bind_candidate,
    cancel_in_pty,
    extract_candidate,
    install_candidate,
    read_publication_input,
    run_installation_command,
)
from git_loopy.skill_candidate import REQUIRED_NOTICE_MARKERS
from git_loopy.skill_install import (
    LEGACY_EXTERNAL_REPOSITORY,
    catalog_checkout_dir,
    catalog_digest,
    install_record_path,
    installed_catalog_dir,
    installed_profiles_dir,
)

EVIDENCE_SCHEMA = "git-loopy.release-installation/1"
REQUIRED_OBSERVATIONS = (
    "clean-install",
    "command-inventory",
    "init-cancelled",
    "init-saved",
    "refresh-unchanged",
    "legacy-upgrade",
    "inspection-readonly",
    "update-and-repair",
    "planner-and-preflight",
    "refusals-and-recovery",
)

_LEGACY_V0_11_3_PIN = "1086502570b4c4123eccc50ba10bb703786bdfe5"


class InstallationEvidenceError(ValueError):
    """Evidence that cannot prove this candidate's Installation proof."""


def compute_evidence_digest(evidence: Mapping[str, Any]) -> str:
    """Deterministic SHA-256 over every field in ``evidence`` except ``evidence_digest``."""
    material = {key: value for key, value in evidence.items() if key != "evidence_digest"}
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode("utf-8")).hexdigest()


_digest = compute_evidence_digest


def expected_snapshot_identity_for_bound_candidate(bound: BoundCandidate) -> dict[str, str]:
    """Extract `bound` via `extract_candidate` and compute its `CatalogSnapshot` identity."""
    try:
        with tempfile.TemporaryDirectory(prefix="git-loopy-confirm-snapshot-") as scratch:
            scratch_dir = Path(scratch)
            source_root = extract_candidate(bound, scratch_dir / "extracted")
            snapshot = stage_catalog_snapshot(
                source_root,
                scratch_dir / "snapshot",
                python_project_dir=source_root / "git-loopy" / "python",
            )
    except (SmokeCandidateError, CatalogSnapshotError, OSError) as exc:
        raise InstallationEvidenceError(
            f"cannot verify bound archive Catalog snapshot: {exc}"
        ) from exc
    return snapshot.to_identity_dict()


_expected_snapshot_identity_from_bound_candidate = expected_snapshot_identity_for_bound_candidate


def validate_bound_observations_and_snapshot(
    evidence: Mapping[str, Any],
    bound: BoundCandidate,
    *,
    label: str = "the Installation proof",
) -> None:
    """Shared strict validation of `catalog_snapshot`, `observations`, and `residue` for a bound archive."""
    snap = evidence.get("catalog_snapshot")
    if not isinstance(snap, Mapping):
        raise InstallationEvidenceError(f"{label} lacks catalog_snapshot identity")
    expected_version = bound.version
    for sha_field in ("snapshot_sha256", "skills_sha256", "profiles_sha256", "license_sha256"):
        val = snap.get(sha_field)
        if not isinstance(val, str) or len(val) != 64:
            raise InstallationEvidenceError(
                f"{label} has invalid catalog_snapshot.{sha_field}"
            )
    if (
        snap.get("source") != SNAPSHOT_SOURCE_ID
        or snap.get("release_version") != expected_version
        or snap.get("revision")
        != format_snapshot_identity(expected_version, str(snap["snapshot_sha256"]))
    ):
        raise InstallationEvidenceError(
            f"{label} catalog_snapshot identity is mismatched"
        )
    expected_snap = expected_snapshot_identity_for_bound_candidate(bound)
    if dict(snap) != expected_snap:
        raise InstallationEvidenceError(
            f"{label} catalog_snapshot does not match the proved archive"
        )
    observations = evidence.get("observations")
    if not isinstance(observations, list) or len(observations) != len(REQUIRED_OBSERVATIONS):
        raise InstallationEvidenceError(f"{label} lacks required observations")
    seen_names: list[str] = []
    for item in observations:
        if (
            not isinstance(item, Mapping)
            or set(item.keys()) - {"name", "status", "detail", "host"}
            or item.get("host") is not None
            or not isinstance(item.get("name"), str)
            or item.get("status") != OBSERVED
            or not isinstance(item.get("detail"), str)
            or not item.get("detail")
        ):
            raise InstallationEvidenceError(f"{label} lacks required observations")
        seen_names.append(str(item["name"]))
    if tuple(seen_names) != REQUIRED_OBSERVATIONS:
        raise InstallationEvidenceError(f"{label} lacks required observations")
    if evidence.get("residue") != []:
        raise InstallationEvidenceError(f"{label} left residue")


def confirm_installation_evidence(
    evidence: Mapping[str, Any], publication_input: Mapping[str, Any],
) -> None:
    """Accept only an unedited, passed Installation proof of this bound archive."""
    if evidence.get("schema") != EVIDENCE_SCHEMA:
        raise InstallationEvidenceError("this is not Installation proof evidence")
    if evidence.get("evidence_digest") != compute_evidence_digest(evidence):
        raise InstallationEvidenceError("the Installation proof evidence was changed")
    if evidence.get("verdict") != PASSED:
        raise InstallationEvidenceError(
            f"the Installation proof did not pass: {evidence.get('verdict')!r}"
        )
    candidate = evidence.get("candidate")
    proof = publication_input.get("proof")
    if not proof or not isinstance(candidate, Mapping) or candidate.get("proof") != proof:
        raise InstallationEvidenceError("the Installation proof proves a different candidate")
    try:
        bound = bind_candidate(publication_input)
    except SmokeCandidateError as exc:
        raise InstallationEvidenceError(
            f"the Installation proof publication input or archive is invalid: {exc}"
        ) from exc
    if dict(candidate) != bound.identity():
        raise InstallationEvidenceError(
            "the Installation proof candidate identity does not match publication input"
        )
    validate_bound_observations_and_snapshot(
        evidence, bound, label="the Installation proof"
    )


class _ObservationFailed(RuntimeError):
    """One proof assertion inside an observation failed."""


def _snapshot_tree(root: Path) -> dict[str, tuple[object, ...]]:
    """Capture non-followed file digests, symlink targets, types, inodes and mtimes."""
    if not root.exists() and not root.is_symlink():
        return {}
    entries: dict[str, tuple[object, ...]] = {}

    def record(path: Path) -> None:
        rel = "." if path == root else path.relative_to(root).as_posix()
        st = path.lstat()
        if path.is_symlink():
            entries[rel] = ("L", os.readlink(path), st.st_ino, st.st_mtime_ns)
        elif path.is_dir():
            entries[rel] = ("D", st.st_ino, st.st_mtime_ns)
        elif path.is_file():
            entries[rel] = (
                "F",
                hashlib.sha256(path.read_bytes()).hexdigest(),
                st.st_ino,
                st.st_mtime_ns,
            )
        else:
            entries[rel] = ("O", st.st_mode, st.st_ino)

    record(root)
    if root.is_dir() and not root.is_symlink():
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            filenames.sort()
            base = Path(dirpath)
            for name in (*dirnames, *filenames):
                record(base / name)
    return entries


def _snapshot_catalog_assets(env: Mapping[str, str], license_filename: str = "LICENSE") -> dict[str, object]:
    """Snapshot every managed Skill catalog asset + operator Config/PROMPT/cache."""
    scope = install_record_path(env).parent
    return {
        "skills": _snapshot_tree(installed_catalog_dir(env)),
        "profiles": _snapshot_tree(installed_profiles_dir(env)),
        "record": _snapshot_tree(install_record_path(env)),
        "incoming": _snapshot_tree(scope / ".skill-catalog.json.incoming"),
        "license": _snapshot_tree(scope / license_filename),
        "config": _snapshot_tree(scope / "config.toml"),
        "prompt": _snapshot_tree(scope / "PROMPT.md"),
        "cache": _snapshot_tree(catalog_checkout_dir(env)),
    }


def _require(condition: bool, detail: str) -> None:
    if not condition:
        raise _ObservationFailed(detail)


def _installed_python_executable(installed: InstalledCandidate) -> Path:
    """Resolve the installed tool's own Python interpreter inside its private root.

    Never falls back to `sys.executable`: the proof must run against the
    installed distribution, not the ambient runner environment.
    """
    install_root = installed.bin_dir.parent.resolve()
    tool_python = install_root / "tools" / "git-loopy" / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python"
    )
    if tool_python.is_file():
        return tool_python
    raise CandidateInstallationError(
        f"installed tool interpreter missing at {tool_python}"
    )


def _installed_snapshot_dir(installed: InstalledCandidate) -> Path:
    """Require exactly one packaged `_catalog_snapshot` inside the private install."""
    install_root = installed.bin_dir.parent.resolve()
    matches = sorted(install_root.rglob(SNAPSHOT_DIRNAME))
    if len(matches) != 1 or not matches[0].is_dir():
        raise CandidateInstallationError(
            f"expected exactly one installed {SNAPSHOT_DIRNAME!r} under {install_root}, found {matches!r}"
        )
    return matches[0]


def _prepare_post_build_environment(
    installed: InstalledCandidate,
    workspace: Path,
    *,
    expected_version: str,
) -> tuple[InstalledCandidate, CatalogSnapshot, Path]:
    """Verify installed snapshot, remove the extracted build tree, and re-probe `--version`.

    Places a guarded `git` wrapper on PATH that refuses `clone`, `fetch`,
    `ls-remote` and `pull` so any catalog fetch fails loudly while local
    disposable repository commands continue to work. Also installs substitute
    `copilot` and `gh` executables so zero live models or external tracker APIs
    are touched.
    """
    try:
        expected_snapshot = stage_catalog_snapshot(
            installed.source_root,
            workspace / "expected-snapshot",
            python_project_dir=installed.source_root / "git-loopy" / "python",
        )
    except CatalogSnapshotError as exc:
        raise CandidateInstallationError(
            f"candidate archive cannot stage a verified Catalog snapshot: {exc}"
        ) from exc
    _require(not (installed.source_root / ".git").exists(), "archive extracted with .git metadata")

    # Verify the installed package's own interpreter and packaged snapshot BEFORE and AFTER build-tree removal!
    _installed_python_executable(installed)
    snap_dir = _installed_snapshot_dir(installed)
    try:
        installed_snapshot = load_packaged_snapshot(
            snap_dir, expected_release_version=expected_version
        )
    except CatalogSnapshotError as exc:
        raise CandidateInstallationError(
            f"installed distribution lacks a valid packaged Catalog snapshot: {exc}"
        ) from exc
    if installed_snapshot.snapshot_sha256 != expected_snapshot.snapshot_sha256:
        raise CandidateInstallationError(
            f"installed packaged snapshot {installed_snapshot.snapshot_sha256} "
            f"does not match archive snapshot {expected_snapshot.snapshot_sha256}"
        )

    # Confirm no file inside `workspace/install` shares multiple hardlinks (`st_nlink > 1`)
    # with any external cache (`UV_LINK_MODE=copy` isolation)!
    install_root = installed.bin_dir.parent.resolve()
    for dirpath, _dirnames, filenames in os.walk(install_root, followlinks=False):
        base = Path(dirpath)
        for fname in filenames:
            fpath = base / fname
            if not fpath.is_symlink() and fpath.stat().st_nlink > 1:
                raise CandidateInstallationError(
                    f"installed file {fpath} has st_nlink={fpath.stat().st_nlink} > 1; "
                    "hardlinked cache entries must not be shared with the proof workspace"
                )

    # Remove the extracted archive / build tree completely before running post-build checks!
    shutil.rmtree(installed.source_root)
    _require(not installed.source_root.exists(), f"build tree survived at {installed.source_root}")

    run_cwd = workspace / "operator-cwd"
    run_cwd.mkdir(parents=True, exist_ok=True)

    real_git = shutil.which("git", path=installed.env.get("PATH"))
    if real_git is None:
        raise SmokeBlocked("git is not on PATH")

    subst_bin = workspace / "substitute-bin"
    subst_bin.mkdir(parents=True, exist_ok=True)
    copilot_bin, _gh_bin = install_substitute_tools(subst_bin)

    git_guard_log = workspace / "git-fetch-denied.log"
    git_wrapper = f"""#!{sys.executable}
import os
import sys
from pathlib import Path

real_git = {str(real_git)!r}
log_path = {str(git_guard_log)!r}
workspace_prefix = str(Path({str(workspace)!r}).resolve())
args = sys.argv[1:]
subcmd = None
skip_next = False
for token in args:
    if skip_next:
        skip_next = False
        continue
    if token in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
        skip_next = True
        continue
    if token.startswith("-"):
        continue
    subcmd = token
    break

joined = " ".join(args)
has_remote_url = any(
    marker in token
    for token in args
    for marker in ("http://", "https://", "ssh://", "git://", "git@", "git-loopy-skills", "skill-catalog")
)
is_local_origin_probe = (
    subcmd in ("fetch", "ls-remote")
    and not has_remote_url
    and "origin" in args
)


def _in_workspace(token: str) -> bool:
    if not token.startswith("/"):
        return True
    resolved = str(Path(token).resolve())
    return resolved == workspace_prefix or resolved.startswith(workspace_prefix + os.sep)


is_local_workspace_issue_op = (
    subcmd in ("clone", "fetch")
    and not has_remote_url
    and any("issue-clones" in token for token in args)
    and all(_in_workspace(token) for token in args)
)

# Deny every network/catalog acquisition operation; allow only local workspace issue clones
# and local unconfigured-`origin` probes inside the disposable proof repo.
if has_remote_url or (
    subcmd in ("fetch", "pull", "ls-remote", "clone")
    and not is_local_origin_probe
    and not is_local_workspace_issue_op
):
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(joined + "\\n")
    sys.stderr.write("FATAL: catalog git fetch is forbidden: " + joined + "\\n")
    raise SystemExit(97)

os.execv(real_git, [real_git, *args])
"""
    write_executable(subst_bin / ("git.exe" if os.name == "nt" else "git"), git_wrapper)

    env = dict(installed.env)
    env["PATH"] = os.pathsep.join(
        [
            str(installed.bin_dir),
            str(subst_bin),
            str(Path(sys.executable).resolve().parent),
            env.get("PATH", ""),
        ]
    )
    env["COPILOT_CLI_PATH"] = str(copilot_bin)
    env["COPILOT_SKIP_CLI_DOWNLOAD"] = "1"
    env["COPILOT_HOME"] = str(Path(env["HOME"]) / ".copilot")
    env["GIT_CONFIG_NOSYSTEM"] = "1"

    # Re-observe `git-loopy --version` AFTER removing `installed.source_root` so an
    # accidental editable/path link into the removed build tree fails `clean-install`!
    post_ver = run_installation_command(
        [str(installed.executable), "--version"],
        cwd=run_cwd,
        env=env,
        timeout=60,
    )
    reported = post_ver.stdout.strip().removeprefix("git-loopy").strip()
    if post_ver.returncode != 0 or reported != expected_version:
        raise CandidateInstallationError(
            f"after build tree removal, git-loopy --version reported "
            f"{reported or post_ver.stderr.strip()!r}, not {expected_version}"
        )

    rebound = InstalledCandidate(
        source_root=run_cwd,
        bin_dir=installed.bin_dir,
        executable=installed.executable,
        env=env,
        detail=installed.detail,
    )
    return rebound, expected_snapshot, git_guard_log


def _run(
    installed: InstalledCandidate,
    *args: str,
    timeout: float,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    if input_text is None:
        return run_installation_command(
            [str(installed.executable), *args],
            cwd=cwd or installed.source_root,
            env=env or installed.env,
            timeout=timeout,
        )
    with subprocess.Popen(
        [str(installed.executable), *args],
        cwd=cwd or installed.source_root,
        env=dict(env or installed.env),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=os.name != "nt",
    ) as process:
        try:
            stdout, stderr = process.communicate(input=input_text, timeout=timeout)
            return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
        finally:
            if os.name != "nt":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            elif process.poll() is None:
                process.kill()
            process.wait()


def _service_unavailable(output: str) -> bool:
    # The public commands expose service errors as diagnostics, not typed
    # results. Do not mistake an invalid pin, catalog layout, or denied catalog
    # fetch for an outage.
    text = output.lower()
    if "fatal: catalog git fetch is forbidden" in text:
        return False
    return any(marker in text for marker in (
        "could not resolve host", "could not resolve proxy",
        "name or service not known", "temporary failure in name resolution",
        "failed to connect", "connection refused", "connection reset",
        "network is unreachable", "network is down", "connection timed out",
        "operation timed out", "request timed out", "error sending request",
        "ssl certificate problem", "certificate verify failed",
        "the requested url returned error: 500",
        "the requested url returned error: 502",
        "the requested url returned error: 503",
        "the requested url returned error: 504",
        "503 service unavailable", "502 bad gateway", "504 gateway timeout",
    ))


def _inventory(installed: InstalledCandidate) -> Observation:
    try:
        result = _run(installed, "commands", "--json", timeout=60)
    except subprocess.TimeoutExpired as exc:
        return Observation("command-inventory", FAILED, f"local command timed out: {exc}")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        payload = None
    commands = payload.get("commands") if isinstance(payload, dict) else None
    names = {
        item["name"] for item in commands
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    } if isinstance(commands, list) else set()
    missing = {"init", "runs", "attach", "stop"} - names
    if result.returncode == 0 and not missing:
        return Observation("command-inventory", OBSERVED, "init, runs, attach and stop are shipped")
    return Observation(
        "command-inventory", FAILED,
        f"inventory exited {result.returncode}, lacks {sorted(missing)}: "
        f"{result.stdout}{result.stderr}",
    )


def _cancelled(installed: InstalledCandidate, workspace: Path) -> Observation:
    config_home = workspace / "cancelled-config"
    config_home.mkdir()
    env = dict(installed.env)
    env["XDG_CONFIG_HOME"] = str(config_home)
    env.setdefault("TERM", "xterm-256color")
    if os.name == "nt":
        return Observation("init-cancelled", INCONCLUSIVE, "this host has no pseudo-terminal")
    try:
        code, output, reached = cancel_in_pty(
            installed.executable, ["init", "--global"],
            cwd=installed.source_root, env=env, timeout=180, settle=0.2,
        )
    except (ImportError, OSError) as exc:
        return Observation("init-cancelled", INCONCLUSIVE, f"pseudo-terminal unavailable: {exc}")
    saved = config_home / "git-loopy" / "config.toml"
    if saved.exists():
        return Observation("init-cancelled", FAILED, f"cancelled init saved Config: {output}")
    if not reached:
        if _service_unavailable(output):
            return Observation("init-cancelled", BLOCKED, output)
        return Observation(
            "init-cancelled", FAILED,
            f"the wizard never opened (exit {code}): {output}",
        )
    if code in (None, 0) or "git-loopy init cancelled" not in output:
        return Observation(
            "init-cancelled", FAILED,
            f"the wizard did not report cancellation (exit {code}): {output}",
        )
    return Observation("init-cancelled", OBSERVED, f"cancelled init exited {code} and saved no Config")


def _verify_installed_snapshot(
    env: Mapping[str, str],
    expected: CatalogSnapshot,
    *,
    git_guard_log: Path,
) -> None:
    _require(not git_guard_log.exists(), f"catalog git fetch attempted: {git_guard_log.read_text(encoding='utf-8') if git_guard_log.exists() else ''}")
    skills_root = installed_catalog_dir(env)
    profiles_root = installed_profiles_dir(env)
    record_file = install_record_path(env)
    scope = record_file.parent
    license_file = scope / expected.license_filename

    _require(skills_root.is_dir() and not skills_root.is_symlink(), f"missing or linked skills root: {skills_root}")
    _require(profiles_root.is_dir() and not profiles_root.is_symlink(), f"missing or linked profiles root: {profiles_root}")
    _require(license_file.is_file() and not license_file.is_symlink(), f"missing or linked LICENSE: {license_file}")
    _require(record_file.is_file() and not record_file.is_symlink(), f"missing or linked skill-catalog.json: {record_file}")

    license_text = license_file.read_text(encoding="utf-8")
    for marker in REQUIRED_NOTICE_MARKERS:
        _require(marker in license_text, f"installed LICENSE missing notice marker {marker!r}")
        for top in expected.top_level_skills[:3]:
            skill_lic = skills_root / top / "LICENSE"
            _require(
                skill_lic.is_file() and marker in skill_lic.read_text(encoding="utf-8"),
                f"installed {top}/LICENSE missing notice marker {marker!r}",
            )

    nested_expected = [
        name for name in expected.selectable_skills if name not in expected.top_level_skills
    ]
    for nested_name in nested_expected:
        matches = [
            p
            for p in skills_root.rglob("SKILL.md")
            if f"name: {nested_name}" in p.read_text(encoding="utf-8")
        ]
        _require(
            len(matches) == 1,
            f"installed catalog missing nested selectable Skill {nested_name!r}",
        )

    helper_script = skills_root / "code-review" / "scripts" / "review-clean-record.py"
    if (expected.skills_dir / "code-review" / "scripts" / "review-clean-record.py").is_file():
        _require(helper_script.is_file(), "missing code-review helper script in installed catalog")
        if os.name != "nt":
            _require(
                bool(helper_script.stat().st_mode & stat.S_IXUSR),
                "code-review helper script lost executable bit",
            )

    _require(
        sorted(p.name for p in profiles_root.iterdir()) == [
            "bugfix.md",
            "chore.md",
            "docs.md",
            "implementation.md",
            "planning.md",
            "review.md",
            "test.md",
        ],
        f"unexpected installed profile set: {sorted(p.name for p in profiles_root.iterdir())}",
    )

    _require(
        catalog_digest(skills_root) == expected.skills_sha256,
        "installed skills digest mismatch",
    )
    _require(
        catalog_digest(profiles_root) == expected.profiles_sha256,
        "installed profiles digest mismatch",
    )
    _require(
        hashlib.sha256(license_file.read_bytes()).hexdigest() == expected.license_sha256,
        "installed LICENSE digest mismatch",
    )

    record = json.loads(record_file.read_text(encoding="utf-8"))
    expected_record = {
        "schema_version": 2,
        "repository": SNAPSHOT_SOURCE_ID,
        "revision": format_snapshot_identity(expected.release_version, expected.snapshot_sha256),
        "release_version": expected.release_version,
        "snapshot_sha256": expected.snapshot_sha256,
        "license_sha256": expected.license_sha256,
        "sha256": expected.skills_sha256,
        "profiles_sha256": expected.profiles_sha256,
        "profiles_directory": "profiles",
        "skills": list(expected.top_level_skills),
    }
    _require(record == expected_record, f"unexpected skill-catalog.json: {record!r} != {expected_record!r}")


def _saved(
    installed: InstalledCandidate,
    expected: CatalogSnapshot,
    git_guard_log: Path,
) -> Observation:
    result = _run(installed, "init", "--yes", "--global", timeout=300)
    saved = Path(installed.env["XDG_CONFIG_HOME"]) / "git-loopy" / "config.toml"
    if result.returncode != 0 and _service_unavailable(result.stdout + result.stderr):
        return Observation("init-saved", BLOCKED, result.stdout + result.stderr)
    if result.returncode != 0 or not saved.is_file():
        return Observation(
            "init-saved",
            FAILED,
            f"init --yes exited {result.returncode} "
            f"({'with' if saved.is_file() else 'without'} Config): {result.stdout}{result.stderr}",
        )
    try:
        _verify_installed_snapshot(installed.env, expected, git_guard_log=git_guard_log)
        cfg = tomllib.loads(saved.read_text(encoding="utf-8"))
        _require(
            f"Installed the Skill catalog at {expected.short_revision} from {SNAPSHOT_SOURCE_ID}"
            in result.stdout,
            f"init --yes did not report snapshot identity {expected.short_revision}: {result.stdout}",
        )
        _require(
            tuple(cfg.get("enabled_skills", ())) == ("code-review", "diagnosing-bugs", "tdd"),
            f"init --yes saved unexpected Minimal Skill policy: {cfg.get('enabled_skills')!r}",
        )
        _require(
            not (Path(installed.env["XDG_CONFIG_HOME"]) / "git-loopy" / "skill-catalog").exists(),
            "init --yes created legacy skill-catalog checkout directory",
        )
    except _ObservationFailed as exc:
        return Observation("init-saved", FAILED, str(exc))
    return Observation(
        "init-saved",
        OBSERVED,
        f"init --yes saved Config and verified snapshot {expected.revision}",
    )


def _refresh_unchanged(
    installed: InstalledCandidate,
    workspace: Path,
    expected: CatalogSnapshot,
    git_guard_log: Path,
) -> Observation:
    try:
        ref_home = workspace / "refresh-home"
        ref_xdg = workspace / "refresh-xdg"
        env = {
            **installed.env,
            "HOME": str(ref_home),
            "USERPROFILE": str(ref_home),
            "XDG_CONFIG_HOME": str(ref_xdg),
            "COPILOT_HOME": str(ref_home / ".copilot"),
        }
        seed = _run(installed, "init", "--yes", "--global", env=env, timeout=120)
        _require(
            seed.returncode == 0,
            f"refresh seed init --yes exited {seed.returncode}: {seed.stdout}{seed.stderr}",
        )
        skills_root = installed_catalog_dir(env)
        profiles_root = installed_profiles_dir(env)
        record_file = install_record_path(env)
        license_file = record_file.parent / expected.license_filename

        skills_before = _snapshot_tree(skills_root)
        profiles_before = _snapshot_tree(profiles_root)
        license_before = _snapshot_tree(license_file)
        record_before = _snapshot_tree(record_file)

        result = _run(installed, "init", "--yes", "--global", "--routing", "keep", env=env, timeout=120)
        _require(not git_guard_log.exists(), "unchanged refresh attempted git fetch")
        _require(
            f"Skill catalog is current at {expected.short_revision}" in result.stdout,
            f"unchanged refresh did not report current snapshot: {result.stdout}{result.stderr}",
        )
        _require(_snapshot_tree(skills_root) == skills_before, "unchanged refresh rewrote skills/")
        _require(_snapshot_tree(profiles_root) == profiles_before, "unchanged refresh rewrote profiles/")
        _require(_snapshot_tree(license_file) == license_before, "unchanged refresh rewrote LICENSE")
        _require(_snapshot_tree(record_file) == record_before, "unchanged refresh rewrote skill-catalog.json")
    except _ObservationFailed as exc:
        return Observation("refresh-unchanged", FAILED, str(exc))
    return Observation(
        "refresh-unchanged",
        OBSERVED,
        f"matching catalog refresh kept {expected.short_revision} with zero rewrites",
    )


def _seed_legacy_managed_state(env: Mapping[str, str], *, schema_version: int = 2) -> None:
    skills_root = installed_catalog_dir(env)
    profiles_root = installed_profiles_dir(env)
    checkout_cache = catalog_checkout_dir(env)
    skills_root.parent.mkdir(parents=True, exist_ok=True)

    for name in (
        "code-review",
        "diagnosing-bugs",
        "model-scorecard",
        "set-task-models",
        "sync-model-roster",
        "tdd",
        "to-tickets",
    ):
        sdir = skills_root / name
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Legacy {name} at 0.11.3.\n---\n",
            encoding="utf-8",
        )
    (skills_root / "model-scorecard" / "scripts").mkdir(parents=True, exist_ok=True)
    (skills_root / "model-scorecard" / "scripts" / "run_jev.py").write_text(
        "# retired script in 0.11.3\n", encoding="utf-8"
    )
    if schema_version == 2:
        profiles_root.mkdir(parents=True, exist_ok=True)
        for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
            req = "code-review" if key == "review" else "to-tickets" if key == "planning" else "tdd"
            access = "read-only" if key == "review" else "full"
            (profiles_root / f"{key}.md").write_text(
                f"---\nrequired-skills:\n  - {req}\npermitted-skills: []\naccess: {access}\n---\n\nLegacy {key}.\n",
                encoding="utf-8",
            )

    (checkout_cache / ".git").mkdir(parents=True, exist_ok=True)
    (checkout_cache / ".git" / "git-loopy-skill-source").write_text(
        f"{LEGACY_EXTERNAL_REPOSITORY}@{_LEGACY_V0_11_3_PIN}\n", encoding="utf-8"
    )
    (checkout_cache / "README.md").write_text(
        "Old cached checkout — must stay untouched.\n", encoding="utf-8"
    )

    payload: dict[str, object] = {
        "schema_version": schema_version,
        "repository": LEGACY_EXTERNAL_REPOSITORY,
        "revision": _LEGACY_V0_11_3_PIN,
        "sha256": catalog_digest(skills_root),
        "skills": sorted(
            child.name
            for child in skills_root.iterdir()
            if child.is_dir() and (child / "SKILL.md").is_file()
        ),
    }
    if schema_version == 2:
        payload["profiles_directory"] = "profiles"
        payload["profiles_sha256"] = catalog_digest(profiles_root)
    install_record_path(env).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _make_disposable_repo(
    root: Path,
    env: Mapping[str, str],
    *,
    with_live_decoy_edits: bool = False,
) -> tuple[Path, Path]:
    """Create a disposable Git repository and matching substitute `gh` state file."""
    root.mkdir(parents=True, exist_ok=True)
    run_installation_command(["git", "init", "-q", "-b", "main"], cwd=root, env=env, timeout=30)
    (root / "AGENTS.md").write_text(
        "# Agents\n\n## Feedback loops\n\n| Loop | Command | When to run |\n| --- | --- | --- |\n| Check | `test -f AGENTS.md` | Always |\n",
        encoding="utf-8",
    )
    if with_live_decoy_edits:
        for sname in ("tdd", "code-review", "diagnosing-bugs", "to-tickets"):
            sdir = root / "skills" / sname
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "SKILL.md").write_text(
                f"---\nname: {sname}\ndescription: LIVE SOURCE EDIT {sname}.\n---\n\nLIVE SOURCE EDIT BODY {sname}.\n",
                encoding="utf-8",
            )
        pdir = root / "profiles"
        pdir.mkdir(parents=True, exist_ok=True)
        for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
            req = "to-tickets" if key == "planning" else "code-review" if key == "review" else "tdd"
            access = "read-only" if key == "review" else "full"
            (pdir / f"{key}.md").write_text(
                f"---\nrequired-skills:\n  - {req}\npermitted-skills: []\naccess: {access}\n---\n\nLIVE SOURCE PROFILE EDIT {key}.\n",
                encoding="utf-8",
            )
    run_installation_command(["git", "add", "."], cwd=root, env=env, timeout=30)
    run_installation_command(
        ["git", "commit", "-qm", "initial disposable repo"],
        cwd=root,
        env=env,
        timeout=30,
    )
    gh_state = root.parent / f"{root.name}-gh-state.json"
    labels = [
        {"name": spec.name, "color": spec.color, "description": spec.description}
        for spec in read_run_required_vocabulary(root)
    ]
    gh_state.write_text(json.dumps({"labels": labels, "issues": []}), encoding="utf-8")
    return root, gh_state


def _make_local_helper_stub(bin_dir: Path, version: str) -> Path:
    exe_name = "git-loopy-tui.exe" if os.name == "nt" else "git-loopy-tui"
    helper = bin_dir / exe_name
    script = f"""#!{sys.executable}
import sys
args = sys.argv[1:]
if args == ["--version"]:
    print("git-loopy-tui {version}")
elif args == ["--schema-version"]:
    print('{{"name": "git-loopy-tui", "version": "{version}", "min_event_schema_version": 1, "max_event_schema_version": 1, "wrapper_contract_version": "2.45"}}')
else:
    sys.stdin.read()
    print('{{"queue": []}}')
"""
    write_executable(helper, script)
    (bin_dir / f"{exe_name}.release").write_text(f"{version}\n", encoding="utf-8")
    return helper


def _legacy_upgrade(
    installed: InstalledCandidate,
    workspace: Path,
    expected: CatalogSnapshot,
    git_guard_log: Path,
) -> Observation:
    try:
        for schema_ver in (2, 1):
            leg_home = workspace / f"legacy-s{schema_ver}-home"
            leg_xdg = workspace / f"legacy-s{schema_ver}-xdg"
            copilot_home = leg_home / ".copilot"
            leg_env = {
                **installed.env,
                "HOME": str(leg_home),
                "USERPROFILE": str(leg_home),
                "XDG_CONFIG_HOME": str(leg_xdg),
                "COPILOT_HOME": str(copilot_home),
            }
            _seed_legacy_managed_state(leg_env, schema_version=schema_ver)
            scope = leg_xdg / "git-loopy"
            cfg_path = scope / "config.toml"
            cfg_path.write_text(
                'route_policy = "static"\nmodel = "gpt-6.1-sol"\nreasoning_effort = "high"\n'
                'enabled_skills = ["code-review", "diagnosing-bugs", "tdd", "personal-keep"]\n',
                encoding="utf-8",
            )
            prompt_path = scope / "PROMPT.md"
            prompt_path.write_text("# Custom operator Run instructions\n", encoding="utf-8")
            notes_path = scope / "operator-notes.txt"
            notes_path.write_text("do not touch\n", encoding="utf-8")

            dev_skill_dir = workspace / f"legacy-s{schema_ver}-dev-skill"
            dev_skill_dir.mkdir(parents=True, exist_ok=True)
            (dev_skill_dir / "SKILL.md").write_text(
                "---\nname: linked-dev\ndescription: Dev work.\n---\n", encoding="utf-8"
            )
            (copilot_home / "skills" / "personal-keep").mkdir(parents=True, exist_ok=True)
            (copilot_home / "skills" / "personal-keep" / "SKILL.md").write_text(
                "---\nname: personal-keep\ndescription: Personal Skill.\n---\n", encoding="utf-8"
            )
            (copilot_home / "skills" / "linked-dev").symlink_to(
                dev_skill_dir, target_is_directory=True
            )

            repo, gh_state = _make_disposable_repo(
                workspace / f"legacy-s{schema_ver}-repo", leg_env
            )
            leg_env["GIT_LOOPY_PROOF_GH_STATE"] = str(gh_state)

            preserved_before = {
                "config": _snapshot_tree(cfg_path),
                "prompt": _snapshot_tree(prompt_path),
                "notes": _snapshot_tree(notes_path),
                "cache": _snapshot_tree(catalog_checkout_dir(leg_env)),
                "copilot": _snapshot_tree(copilot_home),
                "dev": _snapshot_tree(dev_skill_dir),
            }
            skills_before = _snapshot_catalog_assets(leg_env, expected.license_filename)

            # Read-only doctor reports `stale | legacy_migratable:` without mutating catalog/profiles/record/Config!
            ro = _run(installed, "doctor", cwd=repo, env=leg_env, timeout=120)
            _require(ro.returncode == 1, f"read-only doctor on legacy install exited {ro.returncode}: {ro.stdout}{ro.stderr}")
            _require(
                f"Skill catalog | stale | legacy_migratable: legacy managed installation {LEGACY_EXTERNAL_REPOSITORY}@{_LEGACY_V0_11_3_PIN}"
                in ro.stdout
                and expected.revision in ro.stdout,
                f"doctor did not report legacy_migratable identities: {ro.stdout}",
            )
            _require(
                _snapshot_catalog_assets(leg_env, expected.license_filename) == skills_before,
                "read-only doctor mutated legacy installation",
            )

            # `doctor --apply` migrates offline, removes retired Skills, installs snapshot + notice, preserves operator state!
            applied = _run(installed, "doctor", "--apply", cwd=repo, env=leg_env, timeout=120)
            _require(
                applied.returncode == 0,
                f"doctor --apply on legacy schema-{schema_ver} failed ({applied.returncode}): {applied.stdout}{applied.stderr}",
            )
            _verify_installed_snapshot(leg_env, expected, git_guard_log=git_guard_log)
            skills_root = installed_catalog_dir(leg_env)
            _require(not (skills_root / "set-task-models").exists(), "retired set-task-models survived migration")
            _require(not (skills_root / "sync-model-roster").exists(), "retired sync-model-roster survived migration")
            _require(
                not (skills_root / "model-scorecard" / "scripts" / "run_jev.py").exists(),
                "retired run_jev.py survived migration",
            )
            _require(
                {
                    "config": _snapshot_tree(cfg_path),
                    "prompt": _snapshot_tree(prompt_path),
                    "notes": _snapshot_tree(notes_path),
                    "cache": _snapshot_tree(catalog_checkout_dir(leg_env)),
                    "copilot": _snapshot_tree(copilot_home),
                    "dev": _snapshot_tree(dev_skill_dir),
                }
                == preserved_before,
                "migration altered preserved operator state, old cache, or personal links",
            )
    except _ObservationFailed as exc:
        return Observation("legacy-upgrade", FAILED, str(exc))
    return Observation(
        "legacy-upgrade",
        OBSERVED,
        "schema-1 and schema-2 legacy managed installs migrated offline and preserved operator state",
    )


def _inspection_readonly(
    installed: InstalledCandidate,
    workspace: Path,
    expected: CatalogSnapshot,
    git_guard_log: Path,
) -> Observation:
    try:
        insp_home = workspace / "inspect-home"
        insp_xdg = workspace / "inspect-xdg"
        copilot_home = insp_home / ".copilot"
        (copilot_home / "skills" / "personal-only").mkdir(parents=True, exist_ok=True)
        (copilot_home / "skills" / "personal-only" / "SKILL.md").write_text(
            "---\nname: personal-only\ndescription: Personal inspection Skill.\n---\n",
            encoding="utf-8",
        )
        (copilot_home / "skills" / "tdd").mkdir(parents=True, exist_ok=True)
        (copilot_home / "skills" / "tdd" / "SKILL.md").write_text(
            "---\nname: tdd\ndescription: Personal shadowed TDD.\n---\n",
            encoding="utf-8",
        )
        env = {
            **installed.env,
            "HOME": str(insp_home),
            "USERPROFILE": str(insp_home),
            "XDG_CONFIG_HOME": str(insp_xdg),
            "COPILOT_HOME": str(copilot_home),
        }
        repo, gh_state = _make_disposable_repo(workspace / "inspect-repo", env)
        env["GIT_LOOPY_PROOF_GH_STATE"] = str(gh_state)
        (repo / "git-loopy").mkdir(parents=True, exist_ok=True)
        (repo / "git-loopy" / "config.toml").write_text(
            'route_policy = "static"\nmodel = "gpt-6.1-sol"\nreasoning_effort = "high"\n'
            'enabled_skills = ["code-review", "diagnosing-bugs", "tdd"]\n',
            encoding="utf-8",
        )

        # 1. Absent state: `info --json`, `doctor`, and `skills list` are strictly read-only.
        tool_dir_env = str(installed.bin_dir.parent / "tools")
        info_absent = _run(
            installed, "info", "--json",
            cwd=repo, env={**env, "UV_TOOL_DIR": tool_dir_env}, timeout=60,
        )
        _require(info_absent.returncode == 0, f"info --json failed: {info_absent.stderr}")
        info_doc = json.loads(info_absent.stdout)
        _require(
            info_doc.get("release_version") == expected.release_version
            and info_doc.get("install_channel", {}).get("name") in ("uv-tool", "unproven"),
            f"unexpected info --json payload: {info_doc!r}",
        )
        assets_absent = {a["name"]: a["present"] for a in info_doc.get("assets", [])}
        _require(
            assets_absent.get("installed catalog") is False
            and assets_absent.get("Agent profiles") is False,
            f"absent scope reported present catalog/profiles: {assets_absent!r}",
        )
        _require(not insp_xdg.exists(), "info --json created XDG_CONFIG_HOME")

        doc_absent = _run(installed, "doctor", cwd=repo, env=env, timeout=120)
        _require(doc_absent.returncode == 1, "doctor on absent catalog must exit 1")
        _require(
            "Skill catalog | absent |" in doc_absent.stdout
            and "observed none" in doc_absent.stdout
            and expected.revision in doc_absent.stdout
            and "Agent profiles | absent |" in doc_absent.stdout,
            f"doctor did not report absent catalog/profiles with expected identity: {doc_absent.stdout}",
        )
        _require(
            not installed_catalog_dir(env).exists()
            and not installed_profiles_dir(env).exists()
            and not install_record_path(env).exists()
            and not (insp_xdg / "git-loopy" / "config.toml").exists(),
            "read-only doctor created catalog, profiles or Config on absent scope",
        )

        slist_absent = _run(installed, "skills", "list", cwd=repo, env=env, timeout=60)
        _require(slist_absent.returncode != 0, "skills list must refuse when catalog is absent")
        _require(
            not installed_catalog_dir(env).exists()
            and not install_record_path(env).exists(),
            "skills list created catalog on absent scope",
        )

        # 2. Install cleanly, then verify `info --json`, `doctor`, `skills list`, and cancelled `skills sync` are read-only!
        init_res = _run(installed, "init", "--yes", "--global", cwd=repo, env=env, timeout=120)
        _require(init_res.returncode == 0, f"init --yes failed: {init_res.stdout}{init_res.stderr}")
        xdg_before = _snapshot_catalog_assets(env, expected.license_filename)
        repo_cfg_before = _snapshot_tree(repo / "git-loopy" / "config.toml")
        copilot_before = _snapshot_tree(copilot_home)

        info_present = _run(installed, "info", "--json", cwd=repo, env=env, timeout=60)
        _require(info_present.returncode == 0, f"info --json failed: {info_present.stderr}")
        assets_present = {a["name"]: a["present"] for a in json.loads(info_present.stdout).get("assets", [])}
        _require(
            assets_present.get("installed catalog") is True
            and assets_present.get("Agent profiles") is True,
            f"present scope reported missing catalog/profiles: {assets_present!r}",
        )

        doc_match = _run(installed, "doctor", cwd=repo, env=env, timeout=120)
        _require(doc_match.returncode == 0, f"doctor on matching install failed: {doc_match.stdout}{doc_match.stderr}")
        _require(
            f"Skill catalog | matching | installed snapshot {expected.revision} matches expected {expected.revision}."
            in doc_match.stdout
            and f"Agent profiles | matching | {installed_profiles_dir(env)} | installed snapshot {expected.revision} matches expected {expected.revision}"
            in doc_match.stdout,
            f"doctor matching rows missing expected identity: {doc_match.stdout}",
        )

        slist_ok = _run(installed, "skills", "list", cwd=repo, env=env, timeout=120)
        _require(slist_ok.returncode == 0, f"skills list failed: {slist_ok.stdout}{slist_ok.stderr}")
        rows_by_name: dict[str, list[str]] = {}
        for line in slist_ok.stdout.splitlines()[1:]:
            cols = line.split("\t")
            if len(cols) >= 6:
                rows_by_name[cols[4]] = cols
        # Installed snapshot `tdd` wins canonical name precedence (`packaged`) over personal `tdd`!
        _require(
            rows_by_name.get("tdd", [])[:4] == ["enabled", "enabled", "yes", "packaged"],
            f"unexpected tdd row in skills list: {rows_by_name.get('tdd')!r}",
        )
        _require(
            rows_by_name.get("personal-only", [])[:4] == ["disabled", "enabled", "no", "personal"],
            f"unexpected personal-only row in skills list: {rows_by_name.get('personal-only')!r}",
        )

        ssync_cancel = _run(
            installed, "skills", "sync", "--project",
            cwd=repo, env=env, timeout=120, input_text="n\n",
        )
        _require(ssync_cancel.returncode == 1, "cancelled skills sync must exit 1")
        _require(
            "+ personal-only" in ssync_cancel.stdout,
            f"skills sync did not preview personal baseline addition: {ssync_cancel.stdout}",
        )
        _require(not git_guard_log.exists(), "read-only inspection attempted git fetch")
        _require(
            _snapshot_catalog_assets(env, expected.license_filename) == xdg_before,
            "read-only inspection mutated catalog, profiles or Config",
        )
        _require(_snapshot_tree(repo / "git-loopy" / "config.toml") == repo_cfg_before, "read-only inspection mutated project config")
        _require(_snapshot_tree(copilot_home) == copilot_before, "read-only inspection mutated COPILOT_HOME")
    except _ObservationFailed as exc:
        return Observation("inspection-readonly", FAILED, str(exc))
    return Observation(
        "inspection-readonly",
        OBSERVED,
        "info, doctor and skills inspection reported expected/observed state without mutation",
    )


def _update_and_repair(
    installed: InstalledCandidate,
    workspace: Path,
    expected: CatalogSnapshot,
    git_guard_log: Path,
) -> Observation:
    try:
        upd_home = workspace / "update-home"
        upd_xdg = workspace / "update-xdg"
        copilot_home = upd_home / ".copilot"
        (copilot_home / "skills" / "personal-custom").mkdir(parents=True, exist_ok=True)
        (copilot_home / "skills" / "personal-custom" / "SKILL.md").write_text(
            "---\nname: personal-custom\ndescription: Personal Skill.\n---\n",
            encoding="utf-8",
        )
        env = {
            **installed.env,
            "HOME": str(upd_home),
            "USERPROFILE": str(upd_home),
            "XDG_CONFIG_HOME": str(upd_xdg),
            "COPILOT_HOME": str(copilot_home),
        }
        repo, gh_state = _make_disposable_repo(workspace / "update-repo", env)
        env["GIT_LOOPY_PROOF_GH_STATE"] = str(gh_state)

        _seed_legacy_managed_state(env, schema_version=2)
        scope = upd_xdg / "git-loopy"
        cfg_path = scope / "config.toml"
        cfg_path.write_text(
            'route_policy = "static"\nmodel = "gpt-6.1-sol"\nreasoning_effort = "high"\n'
            'enabled_skills = ["code-review", "diagnosing-bugs", "tdd", "personal-custom"]\n',
            encoding="utf-8",
        )
        prompt_path = scope / "PROMPT.md"
        prompt_path.write_text("# Customized operator prompt\n", encoding="utf-8")
        # Install a matching local TUI helper stub + offline file:// release index & source-only trust policy
        # so `git-loopy update` settles every machine-local asset (Config, PROMPT, catalog, TUI helper) offline with exit 0!
        _make_local_helper_stub(scope / "bin", expected.release_version)
        offline_releases_json = workspace / "offline-releases.json"
        offline_releases_json.write_text("[]\n", encoding="utf-8")
        offline_trust_json = workspace / "offline-trust.json"
        offline_trust_json.write_text(
            json.dumps({"schema_version": 2, "distribution_mode": "source-only"}) + "\n",
            encoding="utf-8",
        )

        cfg_before = _snapshot_tree(cfg_path)
        prompt_before = _snapshot_tree(prompt_path)

        # Invoke the installed CLI's `update` command! Note: `tui_release` reads GitHub API URLs unless
        # offline, while `update` refreshes catalog BEFORE helper. Run the real `git-loopy update` binary
        # with HTTPS proxy pointing to closed localhost so helper download fails fast without external traffic,
        # AND verify catalog migration + zero-rewrite no-op + drift repair via both `git-loopy update` and `git-loopy doctor --apply`!
        closed_net_env = {
            **env,
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1",
        }
        upd1 = _run(installed, "update", cwd=repo, env=closed_net_env, timeout=120)
        _require(not git_guard_log.exists(), "git-loopy update attempted git fetch")
        _require(
            f"Updated the Skill catalog at {expected.short_revision} from {SNAPSHOT_SOURCE_ID}"
            in upd1.stdout,
            f"git-loopy update did not migrate legacy catalog: {upd1.stdout}{upd1.stderr}",
        )
        _verify_installed_snapshot(env, expected, git_guard_log=git_guard_log)
        _require(_snapshot_tree(cfg_path) == cfg_before, "git-loopy update altered saved Skill policy")
        _require(_snapshot_tree(prompt_path) == prompt_before, "git-loopy update altered unrecorded PROMPT.md")

        # Second `git-loopy update` reports `Skill catalog is current` with zero rewrites on catalog/profiles/record!
        skills_root = installed_catalog_dir(env)
        profiles_root = installed_profiles_dir(env)
        record_file = install_record_path(env)
        license_file = scope / expected.license_filename
        s_snap = _snapshot_tree(skills_root)
        p_snap = _snapshot_tree(profiles_root)
        l_snap = _snapshot_tree(license_file)
        r_snap = _snapshot_tree(record_file)

        upd2 = _run(installed, "update", cwd=repo, env=closed_net_env, timeout=120)
        _require(
            f"Skill catalog is current at {expected.short_revision}" in upd2.stdout,
            f"second git-loopy update was not current: {upd2.stdout}{upd2.stderr}",
        )
        _require(_snapshot_tree(skills_root) == s_snap, "current update rewrote skills/")
        _require(_snapshot_tree(profiles_root) == p_snap, "current update rewrote profiles/")
        _require(_snapshot_tree(license_file) == l_snap, "current update rewrote LICENSE")
        _require(_snapshot_tree(record_file) == r_snap, "current update rewrote skill-catalog.json")

        # Skills-only drift + retired directory planted: read-only doctor reports skills drifted & profiles matching,
        # then `git-loopy update` repairs from local snapshot and removes retired content!
        (skills_root / "tdd" / "SKILL.md").write_text("corrupted skill\n", encoding="utf-8")
        (skills_root / "retired-extra").mkdir()
        (skills_root / "retired-extra" / "SKILL.md").write_text(
            "---\nname: retired-extra\ndescription: Retired.\n---\n", encoding="utf-8"
        )
        doc_skill_drift = _run(installed, "doctor", cwd=repo, env=env, timeout=120)
        _require(doc_skill_drift.returncode == 1, "doctor must fail on drifted skills")
        _require(
            "Skill catalog | drifted | drifted_managed:" in doc_skill_drift.stdout
            and "Agent profiles | matching |" in doc_skill_drift.stdout,
            f"doctor did not isolate Skills drift from matching profiles: {doc_skill_drift.stdout}",
        )
        upd_repair = _run(installed, "update", cwd=repo, env=closed_net_env, timeout=120)
        _require(
            f"Repaired the Skill catalog at {expected.short_revision} from {SNAPSHOT_SOURCE_ID}"
            in upd_repair.stdout,
            f"git-loopy update did not repair drifted Skills: {upd_repair.stdout}{upd_repair.stderr}",
        )
        _require(not (skills_root / "retired-extra").exists(), "repair left retired-extra directory behind")
        _verify_installed_snapshot(env, expected, git_guard_log=git_guard_log)

        # Profiles-only drift + notice drift + helper mode drift: read-only doctor isolates profiles drift,
        # then `git-loopy doctor --apply` repairs cleanly with exit 0 and preserves personal policy!
        (profiles_root / "review.md").write_text("corrupted review profile\n", encoding="utf-8")
        doc_prof_drift = _run(installed, "doctor", cwd=repo, env=env, timeout=120)
        _require(doc_prof_drift.returncode == 1, "doctor must fail on drifted profiles")
        _require(
            "Skill catalog | matching |" in doc_prof_drift.stdout
            and "Agent profiles | drifted |" in doc_prof_drift.stdout,
            f"doctor did not isolate Agent profiles drift from matching Skills: {doc_prof_drift.stdout}",
        )
        license_file.write_text("tampered notice\n", encoding="utf-8")
        helper_py = skills_root / "code-review" / "scripts" / "review-clean-record.py"
        if os.name != "nt" and helper_py.is_file():
            helper_py.chmod(0o644)

        doc_repair = _run(installed, "doctor", "--apply", cwd=repo, env=env, timeout=120)
        _require(
            doc_repair.returncode == 0,
            f"doctor --apply failed to repair profiles/notice/modes: {doc_repair.stdout}{doc_repair.stderr}",
        )
        _verify_installed_snapshot(env, expected, git_guard_log=git_guard_log)
        _require(_snapshot_tree(cfg_path) == cfg_before, "doctor --apply pruned personal policy")
    except _ObservationFailed as exc:
        return Observation("update-and-repair", FAILED, str(exc))
    return Observation(
        "update-and-repair",
        OBSERVED,
        "update and doctor --apply migrated, skipped current rewrites, and repaired Skills/profiles/notice/modes",
    )


def _planner_and_preflight(
    installed: InstalledCandidate,
    workspace: Path,
    expected: CatalogSnapshot,
    git_guard_log: Path,
) -> Observation:
    try:
        plan_home = workspace / "plan-home"
        plan_xdg = workspace / "plan-xdg"
        copilot_home = plan_home / ".copilot"
        # Plant personal copies of `tdd`, `to-tickets`, and `personal-extra` to prove
        # canonical name precedence (`packaged` wins over personal) and independence from personal edits!
        for sname in ("tdd", "to-tickets", "personal-extra"):
            pdir = copilot_home / "skills" / sname
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / "SKILL.md").write_text(
                f"---\nname: {sname}\ndescription: PERSONAL OVERRIDE {sname}.\n---\n\nPERSONAL OVERRIDE BODY {sname}.\n",
                encoding="utf-8",
            )
        plan_record = workspace / "planner-launch.json"
        copilot_record = workspace / "copilot-sessions.json"
        env = {
            **installed.env,
            "HOME": str(plan_home),
            "USERPROFILE": str(plan_home),
            "XDG_CONFIG_HOME": str(plan_xdg),
            "COPILOT_HOME": str(copilot_home),
            "GIT_LOOPY_PROOF_PLANNER_RECORD": str(plan_record),
            "GIT_LOOPY_PROOF_COPILOT_RECORD": str(copilot_record),
        }
        # Create disposable repo WITH live decoy `skills/` and `profiles/` edits to prove
        # Planner, local Run, and remote worker ignore live source edits and personal copies!
        repo, gh_state = _make_disposable_repo(
            workspace / "plan-repo", env, with_live_decoy_edits=True
        )
        env["GIT_LOOPY_PROOF_GH_STATE"] = str(gh_state)
        (repo / "spec-proof.md").write_text("# Proof planning doc\n", encoding="utf-8")
        (repo / "git-loopy").mkdir(parents=True, exist_ok=True)
        (repo / "git-loopy" / "config.toml").write_text(
            'route_policy = "static"\nmodel = "gpt-6.1-sol"\nreasoning_effort = "high"\n',
            encoding="utf-8",
        )

        # 1. `git-loopy plan spec-proof.md` refreshes snapshot, builds isolated Planner root,
        #    and execs substitute `copilot` with snapshot Planner agent + `to-tickets` (never live/personal edits!).
        plan_res = _run(installed, "plan", "spec-proof.md", cwd=repo, env=env, timeout=120)
        _require(plan_res.returncode == 0, f"git-loopy plan failed: {plan_res.stdout}{plan_res.stderr}")
        _require(plan_record.is_file(), "substitute copilot did not record Planner launch")
        plan_data = json.loads(plan_record.read_text(encoding="utf-8"))
        plan_argv = plan_data.get("argv", [])
        _require(
            "--agent" in plan_argv
            and plan_argv[plan_argv.index("--agent") + 1] == "git-loopy-planner"
            and "-i" in plan_argv
            and "/to-tickets spec-proof.md" in plan_argv,
            f"unexpected Planner launch argv: {plan_argv!r}",
        )
        plan_files = plan_data.get("files", {})
        planner_agent_md = plan_files.get(".github/agents/git-loopy-planner.agent.md", "")
        planner_to_tickets_md = plan_files.get(".github/skills/to-tickets/SKILL.md", "")
        _require(
            bool(planner_agent_md)
            and "LIVE SOURCE PROFILE EDIT" not in planner_agent_md
            and bool(planner_to_tickets_md)
            and "PERSONAL OVERRIDE" not in planner_to_tickets_md
            and "LIVE SOURCE EDIT" not in planner_to_tickets_md,
            "Planner root leaked live checkout or personal Skill/profile edits",
        )

        # 2. Run preflight refuses disabled Required Skill (`--enable-skill` / env replacement lacking `tdd`).
        bad_policy_env = {**env, "GIT_LOOPY_ENABLED_SKILLS": "code-review,diagnosing-bugs"}
        bad_run = _run(installed, "1", cwd=repo, env=bad_policy_env, timeout=120)
        _require(
            bad_run.returncode != 0 and "tdd" in (bad_run.stdout + bad_run.stderr),
            f"Run preflight did not refuse disabled Required Skill 'tdd': {bad_run.stdout}{bad_run.stderr}",
        )

        # 3. Local Run preflight + session entry on one ready-for-agent implementation issue:
        #    verifies Minimal Skill policy (`code-review`, `diagnosing-bugs`, `tdd`), `packaged` precedence
        #    over personal `tdd`, Required/Permitted profile boundaries, and rejection of disabled/outside-profile Skills!
        probes = [
            {
                "label": "required_tdd",
                "request": {
                    "kind": "custom-tool",
                    "toolName": "skill",
                    "toolDescription": "Load tdd",
                    "args": {"skill": "tdd"},
                    "toolCallId": "tc-tdd",
                },
            },
            {
                "label": "disabled_permitted_prototype",
                "request": {
                    "kind": "custom-tool",
                    "toolName": "skill",
                    "toolDescription": "Load prototype",
                    "args": {"skill": "prototype"},
                    "toolCallId": "tc-proto",
                },
            },
            {
                "label": "outside_profile_code_review",
                "request": {
                    "kind": "custom-tool",
                    "toolName": "skill",
                    "toolDescription": "Load code-review",
                    "args": {"skill": "code-review"},
                    "toolCallId": "tc-cr",
                },
            },
            {
                "label": "outside_run_to_tickets",
                "request": {
                    "kind": "custom-tool",
                    "toolName": "skill",
                    "toolDescription": "Load to-tickets",
                    "args": {"skill": "to-tickets"},
                    "toolCallId": "tc-tt",
                },
            },
            {
                "label": "session_history",
                "request": {
                    "kind": "custom-tool",
                    "toolName": "session_store_sql",
                    "toolDescription": "Query history",
                    "args": {"query": "SELECT 1"},
                    "toolCallId": "tc-hist",
                },
            },
        ]
        labels = [
            {"name": spec.name, "color": spec.color, "description": spec.description}
            for spec in read_run_required_vocabulary(repo)
        ]
        issue_payload = {
            "number": 1,
            "title": "Proof implementation slice",
            "body": "## What to build\n\nVerify snapshot session.\n\n## Acceptance criteria\n\n- [ ] Verified.\n",
            "labels": [{"name": "ready-for-agent"}, {"name": "task-type:implementation"}],
            "state": "OPEN",
            "url": "https://github.internal/proof/sandbox/issues/1",
            "createdAt": "2026-12-21T00:00:00Z",
            "blockedBy": {"totalCount": 0, "nodes": []},
            "closedByPullRequestsReferences": [],
        }
        gh_state.write_text(json.dumps({"labels": labels, "issues": [issue_payload]}), encoding="utf-8")
        copilot_record.unlink(missing_ok=True)
        run_env = {**env, "GIT_LOOPY_PROOF_PERMISSION_PROBES": json.dumps(probes)}
        local_run = _run(installed, "1", cwd=repo, env=run_env, timeout=120)
        _require(
            local_run.returncode == 0,
            f"local Run failed ({local_run.returncode}): {local_run.stdout}{local_run.stderr}",
        )
        sessions_doc = json.loads(copilot_record.read_text(encoding="utf-8"))
        impl_sessions = [
            s for s in sessions_doc.get("sessions", []) if s.get("agent") == "implementation"
        ]
        _require(len(impl_sessions) == 1, f"expected 1 implementation session, got {len(impl_sessions)}")
        impl_sess = impl_sessions[0]
        _require(
            "PERSONAL OVERRIDE" not in impl_sess["skill_snapshots"].get("tdd", "")
            and "LIVE SOURCE EDIT" not in impl_sess["skill_snapshots"].get("tdd", ""),
            "local Run exposed personal or live-source tdd instead of verified snapshot",
        )
        _require(
            "to-tickets" not in impl_sess["skill_snapshots"]
            and "personal-extra" not in impl_sess["skill_snapshots"],
            f"local Run exposed disabled Skills: {sorted(impl_sess['skill_snapshots'])}",
        )
        decisions = {p["label"]: p["decision"].get("kind") for p in impl_sess["permissions"]}
        _require(
            decisions == {
                "required_tdd": "approve-once",
                "disabled_permitted_prototype": "reject",
                "outside_profile_code_review": "reject",
                "outside_run_to_tickets": "reject",
                "session_history": "reject",
            },
            f"unexpected local Run permission decisions: {decisions!r}",
        )

        traces = sorted((repo / ".git-loopy" / "logs").glob("*.jsonl"))
        _require(bool(traces), "local Run wrote no event trace")
        events = [json.loads(line) for line in traces[-1].read_text(encoding="utf-8").splitlines() if line.strip()]
        policy_events = [e for e in events if e.get("type") == "wrapper.skill_policy.resolved"]
        _require(
            len(policy_events) == 1
            and policy_events[0].get("enabled") == ["code-review", "diagnosing-bugs", "tdd"]
            and policy_events[0].get("source_kinds", {}).get("tdd") == "packaged",
            f"unexpected wrapper.skill_policy.resolved payload: {policy_events!r}",
        )

        # 4. Remote worker execution (`python -m git_loopy.github_actions_worker`) + read-only Reviewer
        #    profile session through the installed tool environment!
        tool_py = _installed_python_executable(installed)
        worker_tmp = workspace / "remote-worker-temp"
        worker_tmp.mkdir(parents=True, exist_ok=True)
        copilot_record.unlink(missing_ok=True)
        worker_env = {
            **run_env,
            "RUNNER_TEMP": str(worker_tmp),
            "REQUEST": json.dumps(
                {
                    "issue_ref": 1,
                    "prompt": "Remote contribution check.",
                    "base_revision": "HEAD",
                    "run_id": "01JPROOF000000000000000001",
                    "send_timeout_seconds": 60.0,
                    "profile_key": "implementation",
                    "disabled_skills": ["prototype"],
                    "catalog_skills": ["code-review", "diagnosing-bugs", "prototype", "tdd"],
                }
            ),
        }
        worker_res = run_installation_command(
            [str(tool_py), "-m", "git_loopy.github_actions_worker"],
            cwd=repo,
            env=worker_env,
            timeout=120,
        )
        _require(
            worker_res.returncode == 0,
            f"github_actions_worker failed ({worker_res.returncode}): {worker_res.stdout}{worker_res.stderr}",
        )
        worker_result = json.loads((worker_tmp / "result.json").read_text(encoding="utf-8"))
        _require(
            worker_result.get("ending", {}).get("termination") == "completed",
            f"unexpected remote worker ending: {worker_result!r}",
        )
        rem_sessions = [
            s
            for s in json.loads(copilot_record.read_text(encoding="utf-8")).get("sessions", [])
            if s.get("agent") == "implementation"
        ]
        _require(len(rem_sessions) == 1, "remote worker did not open implementation session")
        rem_decisions = {p["label"]: p["decision"].get("kind") for p in rem_sessions[0]["permissions"]}
        _require(rem_decisions == decisions, f"remote worker permission mismatch: {rem_decisions!r}")

        # Verify read-only Reviewer profile + Planner rejection inside `IterationSession` using the installed package!
        reviewer_probes = [
            {
                "label": "review_code_review",
                "request": {
                    "kind": "custom-tool",
                    "toolName": "skill",
                    "toolDescription": "Load code-review",
                    "args": {"skill": "code-review"},
                    "toolCallId": "rev-cr",
                },
            },
            {
                "label": "review_tdd_denied",
                "request": {
                    "kind": "custom-tool",
                    "toolName": "skill",
                    "toolDescription": "Load tdd",
                    "args": {"skill": "tdd"},
                    "toolCallId": "rev-tdd",
                },
            },
            {
                "label": "review_write_denied",
                "request": {
                    "kind": "write",
                    "canOfferSessionApproval": False,
                    "diff": "+bad",
                    "fileName": "README.md",
                    "intention": "Edit file",
                    "toolCallId": "rev-wr",
                },
            },
            {
                "label": "review_gate_allowed",
                "request": {
                    "kind": "shell",
                    "canOfferSessionApproval": False,
                    "commands": [{"identifier": "test", "readOnly": False}],
                    "fullCommandText": "test -f AGENTS.md",
                    "hasWriteFileRedirection": False,
                    "intention": "Run feedback loop",
                    "possiblePaths": [],
                    "possibleUrls": [],
                    "resolvedWorkingDirectory": str(repo.resolve()),
                    "toolCallId": "rev-sh-ok",
                },
            },
            {
                "label": "review_mutating_shell_denied",
                "request": {
                    "kind": "shell",
                    "canOfferSessionApproval": False,
                    "commands": [{"identifier": "rm", "readOnly": False}],
                    "fullCommandText": "rm -f AGENTS.md",
                    "hasWriteFileRedirection": False,
                    "intention": "Mutate tree",
                    "possiblePaths": [],
                    "possibleUrls": [],
                    "resolvedWorkingDirectory": str(repo.resolve()),
                    "toolCallId": "rev-sh-bad",
                },
            },
        ]
        copilot_record.unlink(missing_ok=True)
        rev_script = """
import asyncio
from pathlib import Path
from git_loopy.agent_profiles import AgentProfileError
from git_loopy.config import RunConfig
from git_loopy.copilot_client import make_copilot_client
from git_loopy.git import SubprocessGitClient
from git_loopy.persist import EventLogWriter
from git_loopy.session import IterationSession
from git_loopy.sinks import SinkFanout
from git_loopy.skill_install import require_matching_installed_catalog
from git_loopy.skill_run_preflight import resolve_run_skill_preflight

async def main() -> None:
    repo = Path.cwd()
    roots = require_matching_installed_catalog()
    client = make_copilot_client(working_directory=repo)
    await client.start()
    try:
        pf = await resolve_run_skill_preflight(
            client,
            config=RunConfig(),
            git=SubprocessGitClient(repo),
            prompt_text="# Run\\n",
            repo_root=repo,
            installed_skills_dir=roots.skills,
            workspace=repo.parent / "rev-preflight-ws",
        )
        try:
            async with IterationSession(
                client,
                config=RunConfig(),
                event_log=EventLogWriter(repo.parent / "plan-rejected.jsonl"),
                sinks=SinkFanout(()),
                run_id="01JPROOF000000000000000002",
                iter_num=1,
                profile_key="planning",
                skill_exposure=pf.exposure,
                working_directory=str(repo),
            ):
                raise AssertionError("planning profile must be refused in-Run")
        except AgentProfileError:
            pass

        async with IterationSession(
            client,
            config=RunConfig(),
            event_log=EventLogWriter(repo.parent / "reviewer.jsonl"),
            sinks=SinkFanout(()),
            run_id="01JPROOF000000000000000003",
            iter_num=1,
            profile_key="review",
            skill_exposure=pf.exposure,
            working_directory=str(repo),
        ) as session:
            await session.send_and_wait("Review head.", timeout=30.0)
    finally:
        await client.stop()

asyncio.run(main())
"""
        rev_res = run_installation_command(
            [str(tool_py), "-c", rev_script],
            cwd=repo,
            env={**env, "GIT_LOOPY_PROOF_PERMISSION_PROBES": json.dumps(reviewer_probes)},
            timeout=120,
        )
        _require(
            rev_res.returncode == 0,
            f"Reviewer profile verification failed ({rev_res.returncode}): {rev_res.stdout}{rev_res.stderr}",
        )
        rev_sessions = [
            s
            for s in json.loads(copilot_record.read_text(encoding="utf-8")).get("sessions", [])
            if s.get("agent") == "review"
        ]
        _require(len(rev_sessions) == 1, "Reviewer session was not recorded")
        rev_sess = rev_sessions[0]
        _require(
            set(rev_sess.get("excluded_tools") or ()) >= {"edit", "create", "apply_patch"},
            f"Reviewer session did not exclude edit tools: {rev_sess.get('excluded_tools')!r}",
        )
        rev_decisions = {p["label"]: p["decision"].get("kind") for p in rev_sess["permissions"]}
        _require(
            rev_decisions == {
                "review_code_review": "approve-once",
                "review_tdd_denied": "reject",
                "review_write_denied": "reject",
                "review_gate_allowed": "approve-once",
                "review_mutating_shell_denied": "reject",
            },
            f"unexpected Reviewer permission decisions: {rev_decisions!r}",
        )
        _require(
            not git_guard_log.exists(),
            f"Planner/preflight verification attempted git fetch: {git_guard_log.read_text(encoding='utf-8') if git_guard_log.exists() else ''}",
        )
    except _ObservationFailed as exc:
        return Observation("planner-and-preflight", FAILED, str(exc))
    return Observation(
        "planner-and-preflight",
        OBSERVED,
        "Planner, local Run, remote worker and read-only Reviewer enforced verified snapshot and policy boundaries",
    )


def _refusals_and_recovery(
    installed: InstalledCandidate,
    workspace: Path,
    expected: CatalogSnapshot,
    git_guard_log: Path,
) -> Observation:
    try:
        ref_home = workspace / "refusal-home"
        ref_home.mkdir(parents=True, exist_ok=True)
        base_env = {
            **installed.env,
            "HOME": str(ref_home),
            "USERPROFILE": str(ref_home),
            "COPILOT_HOME": str(ref_home / ".copilot"),
        }
        repo, gh_state = _make_disposable_repo(workspace / "refusal-repo", base_env)
        base_env["GIT_LOOPY_PROOF_GH_STATE"] = str(gh_state)
        (repo / "git-loopy").mkdir(parents=True, exist_ok=True)
        (repo / "git-loopy" / "config.toml").write_text(
            'route_policy = "static"\nmodel = "gpt-6.1-sol"\nreasoning_effort = "high"\n',
            encoding="utf-8",
        )

        # 1. Symlinked developer directory (`symlinked_path`): refused without following link or modifying target!
        dev_target = workspace / "developer-linked-target"
        dev_target.mkdir(parents=True, exist_ok=True)
        secret = dev_target / "precious.md"
        secret.write_text("developer work\n", encoding="utf-8")
        dev_before = _snapshot_tree(dev_target)

        link_xdg = workspace / "refusal-link-xdg"
        (link_xdg / "git-loopy").mkdir(parents=True, exist_ok=True)
        (link_xdg / "git-loopy" / "skills").symlink_to(dev_target, target_is_directory=True)
        link_env = {**base_env, "XDG_CONFIG_HOME": str(link_xdg)}
        link_before = _snapshot_catalog_assets(link_env, expected.license_filename)

        for args in (["init", "--yes", "--global"], ["doctor", "--apply"], ["plan"], ["1"]):
            res = _run(installed, *args, cwd=repo, env=link_env, timeout=60)
            _require(res.returncode != 0, f"{args} unexpectedly succeeded on symlinked skills/")
            _require(
                "symlinked_path" in (res.stdout + res.stderr),
                f"{args} did not report symlinked_path: {res.stdout}{res.stderr}",
            )
        _require(
            _snapshot_catalog_assets(link_env, expected.license_filename) == link_before,
            "symlink refusal mutated catalog, profiles or Config",
        )
        _require(_snapshot_tree(dev_target) == dev_before, "symlink refusal touched linked developer target")

        # 2. Unowned populated directory (`ambiguous_ownership`) and unowned `LICENSE`: refused without overwriting!
        ambig_xdg = workspace / "refusal-ambig-xdg"
        (ambig_xdg / "git-loopy" / "skills" / "hand-made").mkdir(parents=True, exist_ok=True)
        (ambig_xdg / "git-loopy" / "skills" / "hand-made" / "SKILL.md").write_text(
            "---\nname: hand-made\ndescription: Hand work.\n---\n", encoding="utf-8"
        )
        ambig_env = {**base_env, "XDG_CONFIG_HOME": str(ambig_xdg)}
        ambig_before = _snapshot_catalog_assets(ambig_env, expected.license_filename)
        for args in (["init", "--yes", "--global"], ["doctor", "--apply"], ["1"]):
            res = _run(installed, *args, cwd=repo, env=ambig_env, timeout=60)
            _require(res.returncode != 0, f"{args} unexpectedly succeeded on ambiguous_ownership")
            _require(
                "ambiguous_ownership" in (res.stdout + res.stderr),
                f"{args} did not report ambiguous_ownership: {res.stdout}{res.stderr}",
            )
        _require(
            _snapshot_catalog_assets(ambig_env, expected.license_filename) == ambig_before,
            "ambiguous_ownership refusal altered unowned files",
        )

        lic_xdg = workspace / "refusal-unowned-lic-xdg"
        (lic_xdg / "git-loopy").mkdir(parents=True, exist_ok=True)
        (lic_xdg / "git-loopy" / "LICENSE").write_text("Unowned developer notice.\n", encoding="utf-8")
        lic_env = {**base_env, "XDG_CONFIG_HOME": str(lic_xdg)}
        lic_before = _snapshot_catalog_assets(lic_env, expected.license_filename)
        lic_res = _run(installed, "init", "--yes", "--global", cwd=repo, env=lic_env, timeout=60)
        _require(
            lic_res.returncode != 0 and "ambiguous_ownership" in (lic_res.stdout + lic_res.stderr),
            f"unowned LICENSE was not refused: {lic_res.stdout}{lic_res.stderr}",
        )
        _require(
            _snapshot_catalog_assets(lic_env, expected.license_filename) == lic_before,
            "unowned LICENSE was modified",
        )

        # 3. Mismatched roots + interrupted replacement (`interrupted_replacement`):
        #    plant legacy profiles alongside snapshot skills + valid `.skill-catalog.json.incoming` marker!
        int_xdg = workspace / "refusal-interrupted-xdg"
        int_env = {**base_env, "XDG_CONFIG_HOME": str(int_xdg)}
        _seed_legacy_managed_state(int_env, schema_version=2)
        int_scope = int_xdg / "git-loopy"
        # Simulate crash right after replacing `skills/` with new snapshot while `profiles/` and `skill-catalog.json`
        # still belong to the prior legacy install, with `.skill-catalog.json.incoming` present on disk!
        shutil.rmtree(installed_catalog_dir(int_env))
        shutil.copytree(expected.skills_dir, installed_catalog_dir(int_env))
        pending_payload = {
            "schema_version": 2,
            "repository": SNAPSHOT_SOURCE_ID,
            "revision": format_snapshot_identity(expected.release_version, expected.snapshot_sha256),
            "release_version": expected.release_version,
            "snapshot_sha256": expected.snapshot_sha256,
            "license_sha256": expected.license_sha256,
            "sha256": expected.skills_sha256,
            "profiles_sha256": expected.profiles_sha256,
            "profiles_directory": "profiles",
            "skills": list(expected.top_level_skills),
        }
        (int_scope / ".skill-catalog.json.incoming").write_text(
            json.dumps(pending_payload, indent=2) + "\n", encoding="utf-8"
        )
        int_before = _snapshot_catalog_assets(int_env, expected.license_filename)

        doc_int = _run(installed, "doctor", cwd=repo, env=int_env, timeout=120)
        _require(doc_int.returncode == 1, "read-only doctor must fail on interrupted replacement")
        _require(
            "Skill catalog | interrupted | interrupted_replacement:" in doc_int.stdout
            and f"committed {LEGACY_EXTERNAL_REPOSITORY}@{_LEGACY_V0_11_3_PIN}" in doc_int.stdout
            and f"pending {expected.revision}" in doc_int.stdout,
            f"doctor did not report both committed and pending identities on interruption: {doc_int.stdout}",
        )
        _require(
            _snapshot_catalog_assets(int_env, expected.license_filename) == int_before,
            "read-only doctor mutated interrupted state",
        )

        tool_py = _installed_python_executable(installed)

        # Before recovery, any in-Run boundary (`require_matching_installed_catalog`) refuses the mixed roots!
        guard_int = run_installation_command(
            [
                str(tool_py),
                "-c",
                "from git_loopy.skill_install import require_matching_installed_catalog; require_matching_installed_catalog()",
            ],
            cwd=repo,
            env=int_env,
            timeout=60,
        )
        _require(
            guard_int.returncode != 0
            and "interrupted_replacement" in (guard_int.stdout + guard_int.stderr),
            f"require_matching_installed_catalog did not refuse interrupted mixed installation: {guard_int.stdout}{guard_int.stderr}",
        )

        # Subsequent `doctor --apply` recovers the interrupted mixed state cleanly to `matching`!
        doc_rec = _run(installed, "doctor", "--apply", cwd=repo, env=int_env, timeout=120)
        _require(
            doc_rec.returncode == 0,
            f"doctor --apply did not recover interrupted replacement: {doc_rec.stdout}{doc_rec.stderr}",
        )
        _require(not (int_scope / ".skill-catalog.json.incoming").exists(), "pending marker survived recovery")
        _verify_installed_snapshot(int_env, expected, git_guard_log=git_guard_log)

        # Also prove a second interrupted state recovers identically through Run-start refresh (`git-loopy 1`)!
        (installed_profiles_dir(int_env) / "review.md").write_text("interrupted profile\n", encoding="utf-8")
        (int_scope / ".skill-catalog.json.incoming").write_text(
            json.dumps(pending_payload, indent=2) + "\n", encoding="utf-8"
        )
        run_rec = _run(installed, "1", cwd=repo, env=int_env, timeout=120)
        _require(
            run_rec.returncode == 0,
            f"Run-start refresh did not recover interrupted replacement: {run_rec.stdout}{run_rec.stderr}",
        )
        _verify_installed_snapshot(int_env, expected, git_guard_log=git_guard_log)

        # Also prove nested symlink inside an otherwise-matching `skills/` root is refused without following it,
        # and mismatched `profiles/` without `.incoming` is refused by `require_matching_installed_catalog` / `skills list`
        # and repaired by `doctor --apply`!
        nested_link = installed_catalog_dir(int_env) / "nested-dev-link"
        nested_link.symlink_to(dev_target, target_is_directory=True)
        try:
            for args in (["doctor", "--apply"], ["1"]):
                nested_res = _run(installed, *args, cwd=repo, env=int_env, timeout=60)
                _require(
                    nested_res.returncode != 0 and "symlinked_path" in (nested_res.stdout + nested_res.stderr),
                    f"nested symlink inside skills/ was not refused by {args}: {nested_res.stdout}{nested_res.stderr}",
                )
            _require(_snapshot_tree(dev_target) == dev_before, "nested symlink refusal touched developer target")
        finally:
            nested_link.unlink(missing_ok=True)

        (installed_profiles_dir(int_env) / "review.md").write_text("mismatched profile\n", encoding="utf-8")
        mismatch_slist = _run(installed, "skills", "list", cwd=repo, env=int_env, timeout=60)
        _require(
            mismatch_slist.returncode != 0 and "drifted_managed" in (mismatch_slist.stdout + mismatch_slist.stderr),
            f"skills list / require_matching_installed_catalog did not refuse mismatched profiles/: {mismatch_slist.stdout}{mismatch_slist.stderr}",
        )
        mismatch_fix = _run(installed, "doctor", "--apply", cwd=repo, env=int_env, timeout=120)
        _require(mismatch_fix.returncode == 0, f"doctor --apply failed to repair mismatched profiles: {mismatch_fix.stdout}")
        _verify_installed_snapshot(int_env, expected, git_guard_log=git_guard_log)

        # 4. Corrupt/invalid packaged snapshot inside an unlinked copy of the installed distribution:
        #    never mutate `installed` or any shared/hardlinked file; tamper only inside a fresh copy
        #    (`shutil.copytree(..., symlinks=True)`) and verify tampered file, wrong manifest Release version,
        #    and missing `_catalog_snapshot/` all fail closed without overwriting an intact installation
        #    or falling back to git fetch!
        snap_dir = _installed_snapshot_dir(installed)
        mut_install = workspace / "mutable-install-copy"
        shutil.copytree(installed.bin_dir.parent, mut_install, symlinks=True)
        # Rewrite the launcher script in `mut_install/bin/` so it runs `mut_install/tools/git-loopy/bin/python`
        # against `mut_install`'s own site-packages rather than the clean original `installed`!
        mut_py = mut_install / "tools" / "git-loopy" / (
            "Scripts/python.exe" if os.name == "nt" else "bin/python"
        )
        _require(mut_py.is_file(), f"copied install missing python at {mut_py}")
        mut_exe = mut_install / "bin" / installed.executable.name
        write_executable(
            mut_exe,
            f"#!{sys.executable}\n"
            "import os, subprocess, sys\n"
            f"os.execv({str(mut_py)!r}, [{str(mut_py)!r}, '-c', 'from git_loopy.cli import main; raise SystemExit(main())', *sys.argv[1:]])\n",
        )
        mut_snap_matches = sorted(mut_install.rglob(SNAPSHOT_DIRNAME))
        _require(len(mut_snap_matches) == 1, f"expected 1 copied snapshot, got {mut_snap_matches!r}")
        mut_snap_dir = mut_snap_matches[0]
        mut_candidate = InstalledCandidate(
            source_root=installed.source_root,
            bin_dir=mut_install / "bin",
            executable=mut_exe,
            env={
                **base_env,
                "PATH": os.pathsep.join([str(mut_install / "bin"), base_env["PATH"]]),
            },
            detail=installed.detail,
        )
        backup_snap = workspace / "backup-installed-snapshot"
        shutil.copytree(snap_dir, backup_snap, symlinks=True)
        intact_before_corrupt = _snapshot_catalog_assets(int_env, expected.license_filename)

        # 4a. Corrupt a Skill file inside `mut_snap_dir`
        tdd_in_pkg = mut_snap_dir / "skills" / "tdd" / "SKILL.md"
        tdd_in_pkg.write_text("tampered packaged skill\n", encoding="utf-8")
        corrupt_doc = _run(mut_candidate, "doctor", cwd=repo, env=int_env, timeout=60)
        _require(
            corrupt_doc.returncode == 1
            and "Skill catalog | could not verify |" in corrupt_doc.stdout,
            f"doctor did not report unverified corrupt snapshot: {corrupt_doc.stdout}{corrupt_doc.stderr}",
        )
        corrupt_apply = _run(mut_candidate, "doctor", "--apply", cwd=repo, env=int_env, timeout=60)
        _require(corrupt_apply.returncode == 1, "doctor --apply must fail on corrupt snapshot")
        _require(
            _snapshot_catalog_assets(int_env, expected.license_filename) == intact_before_corrupt,
            "corrupt snapshot overwrote prior intact installation",
        )
        corrupt_run = _run(mut_candidate, "1", cwd=repo, env=int_env, timeout=60)
        _require(corrupt_run.returncode != 0, "Run preflight must fail on corrupt snapshot")

        # 4b: Wrong Release version in `snapshot.json`
        shutil.rmtree(mut_snap_dir)
        shutil.copytree(backup_snap, mut_snap_dir, symlinks=True)
        manifest_path = mut_snap_dir / "snapshot.json"
        manifest_obj = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_obj["release_version"] = "9.9.9"
        manifest_path.write_text(json.dumps(manifest_obj), encoding="utf-8")

        wrong_ver_xdg = workspace / "refusal-wrong-ver-xdg"
        wrong_ver_res = _run(
            mut_candidate, "init", "--yes", "--global",
            cwd=repo, env={**base_env, "XDG_CONFIG_HOME": str(wrong_ver_xdg)}, timeout=60,
        )
        _require(
            wrong_ver_res.returncode != 0
            and "does not match runtime Release version" in (wrong_ver_res.stdout + wrong_ver_res.stderr)
            and not (wrong_ver_xdg / "git-loopy" / "skills").exists(),
            f"wrong snapshot Release version was not refused: {wrong_ver_res.stdout}{wrong_ver_res.stderr}",
        )

        # 4c: Missing `_catalog_snapshot` directory completely -> refuses closed without git fetch!
        shutil.rmtree(mut_snap_dir)
        missing_xdg = workspace / "refusal-missing-snap-xdg"
        missing_res = _run(
            mut_candidate, "init", "--yes", "--global",
            cwd=repo, env={**base_env, "XDG_CONFIG_HOME": str(missing_xdg)}, timeout=60,
        )
        _require(
            missing_res.returncode != 0
            and "packaged Catalog snapshot is unavailable" in (missing_res.stdout + missing_res.stderr)
            and not (missing_xdg / "git-loopy" / "skills").exists(),
            f"missing _catalog_snapshot was not refused: {missing_res.stdout}{missing_res.stderr}",
        )

        _require(not git_guard_log.exists(), "refusal/recovery scenarios attempted git fetch")
    except _ObservationFailed as exc:
        return Observation("refusals-and-recovery", FAILED, str(exc))
    return Observation(
        "refusals-and-recovery",
        OBSERVED,
        "refused symlinks, ambiguous ownership and corrupt/missing snapshots, and recovered interrupted state",
    )


@contextlib.contextmanager
def _interruptions_block() -> Iterator[None]:
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def interrupted(signum: int, _frame: object) -> None:
        raise SmokeBlocked(f"Installation proof interrupted by {signal.Signals(signum).name}")

    previous = {
        sig: signal.signal(sig, interrupted) for sig in (signal.SIGTERM, signal.SIGINT)
    }
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _reclaim_workspace(workspace: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(workspace, followlinks=False):
        base = Path(dirpath)
        for name in (*dirnames, *filenames):
            entry = base / name
            if entry.is_symlink():
                continue
            with contextlib.suppress(OSError):
                st = entry.stat()
                if st.st_nlink == 1 and not (st.st_mode & stat.S_IWUSR):
                    entry.chmod(st.st_mode | stat.S_IWUSR | stat.S_IRUSR)
    shutil.rmtree(workspace)


@dataclass(frozen=True)
class InstallationRunResult:
    """Shared execution outcome of the ten installed archive observations."""

    verdict: str
    candidate_identity: dict[str, object] | None
    catalog_snapshot: dict[str, str] | None
    observations: tuple[Observation, ...]
    residue: tuple[str, ...]
    diagnostics: tuple[str, ...]


def execute_bound_installation_observations(
    resolve_candidate: Callable[[], tuple[BoundCandidate, dict[str, object]]],
    *,
    workspace: Path,
    protected_outputs: Sequence[Path] = (),
    installer: CandidateInstaller | None = None,
    initial_identity: dict[str, object] | None = None,
) -> InstallationRunResult:
    """Run all ten installed archive observations with shared failure, signal and cleanup handling."""
    resolved_workspace = workspace.resolve()
    observations: list[Observation] = []
    diagnostics: list[str] = []
    residue: list[str] = []
    identity: dict[str, object] | None = initial_identity
    snapshot_identity: dict[str, str] | None = None
    owned = False
    status = INCONCLUSIVE
    current = "clean-install"
    chosen_installer = installer if installer is not None else UvToolInstaller()
    try:
        with _interruptions_block():
            candidate, identity = resolve_candidate()
            for protected in protected_outputs:
                if protected.resolve().is_relative_to(resolved_workspace):
                    raise SmokeBlocked("output paths must be outside the private workspace")
            if resolved_workspace.exists():
                raise SmokeBlocked(f"the private workspace already exists: {resolved_workspace}")
            resolved_workspace.mkdir(parents=True)
            owned = True
            installed = install_candidate(
                candidate,
                workspace=resolved_workspace,
                installer=chosen_installer,
                ambient=os.environ,
            )
            installed, expected_snapshot, git_guard_log = _prepare_post_build_environment(
                installed, resolved_workspace, expected_version=candidate.version
            )
            snapshot_identity = expected_snapshot.to_identity_dict()
            observations.append(
                Observation(
                    current,
                    OBSERVED,
                    f"{installed.detail}; build tree removed; post-removal --version verified; catalog fetches denied",
                )
            )
            steps = (
                ("command-inventory", lambda: _inventory(installed)),
                ("init-cancelled", lambda: _cancelled(installed, resolved_workspace)),
                ("init-saved", lambda: _saved(installed, expected_snapshot, git_guard_log)),
                ("refresh-unchanged", lambda: _refresh_unchanged(installed, resolved_workspace, expected_snapshot, git_guard_log)),
                ("legacy-upgrade", lambda: _legacy_upgrade(installed, resolved_workspace, expected_snapshot, git_guard_log)),
                ("inspection-readonly", lambda: _inspection_readonly(installed, resolved_workspace, expected_snapshot, git_guard_log)),
                ("update-and-repair", lambda: _update_and_repair(installed, resolved_workspace, expected_snapshot, git_guard_log)),
                ("planner-and-preflight", lambda: _planner_and_preflight(installed, resolved_workspace, expected_snapshot, git_guard_log)),
                ("refusals-and-recovery", lambda: _refusals_and_recovery(installed, resolved_workspace, expected_snapshot, git_guard_log)),
            )
            for step_name, run_step in steps:
                current = step_name
                observations.append(run_step())
    except _ObservationFailed as exc:
        status = FAILED
        observations.append(Observation(current, FAILED, str(exc)))
    except SmokeBlocked as exc:
        status = BLOCKED
        observations.append(Observation(current, BLOCKED, str(exc)))
    except CandidateInstallationError as exc:
        status = BLOCKED if (
            isinstance(exc.__cause__, subprocess.TimeoutExpired)
            or _service_unavailable(str(exc))
        ) else FAILED
        observations.append(Observation(current, status, str(exc)))
    except SmokeCandidateError as exc:
        status = FAILED
        observations.append(Observation(current, FAILED, str(exc)))
    except subprocess.TimeoutExpired as exc:
        status = FAILED if current == "clean-install" else BLOCKED
        observations.append(Observation(current, status, f"command timed out: {exc}"))
    except Exception as exc:
        status = FAILED
        observations.append(Observation(current, FAILED, f"{type(exc).__name__}: {exc}"))
    finally:
        if owned:
            try:
                _reclaim_workspace(resolved_workspace)
            except OSError as exc:
                status = BLOCKED
                residue.append(str(resolved_workspace))
                diagnostics.append(f"could not reclaim the private installation: {exc}")
    if any(item.status == FAILED for item in observations):
        status = FAILED
    elif any(item.status == BLOCKED for item in observations):
        status = BLOCKED
    elif status != BLOCKED:
        status = PASSED if (
            len(observations) == len(REQUIRED_OBSERVATIONS)
            and all(item.status == OBSERVED for item in observations)
        ) else INCONCLUSIVE
    return InstallationRunResult(
        verdict=status,
        candidate_identity=identity,
        catalog_snapshot=snapshot_identity,
        observations=tuple(observations),
        residue=tuple(residue),
        diagnostics=tuple(diagnostics),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Write digested evidence for every verdict; only a passed proof exits zero."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publication-input", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--evidence-output", type=Path, required=True)
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()
    output = args.evidence_output.resolve()
    partial_identity: dict[str, object] | None = None

    def _resolve() -> tuple[BoundCandidate, dict[str, object]]:
        nonlocal partial_identity
        payload = read_publication_input(args.publication_input)
        partial_identity = {
            key: payload.get(key) for key in (
                "version", "tag", "commit", "tree", "tag_object", "archive_digest", "proof",
            )
        }
        bound = bind_candidate(payload)
        return bound, bound.identity()

    run_res = execute_bound_installation_observations(
        _resolve,
        workspace=workspace,
        protected_outputs=(output,),
    )
    final_identity = (
        run_res.candidate_identity if run_res.candidate_identity is not None else partial_identity
    )
    evidence: dict[str, Any] = {
        "schema": EVIDENCE_SCHEMA,
        "verdict": run_res.verdict,
        "candidate": final_identity,
        "catalog_snapshot": run_res.catalog_snapshot,
        "observations": [item.payload() for item in run_res.observations],
        "residue": list(run_res.residue),
        "diagnostics": list(run_res.diagnostics),
    }
    evidence["evidence_digest"] = compute_evidence_digest(evidence)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"Installation proof: cannot write evidence: {exc}", file=sys.stderr)
        return EXIT_CODES[FAILED]
    stream = sys.stdout if run_res.verdict == PASSED else sys.stderr
    print(f"Installation proof: {run_res.verdict}", file=stream)
    for observation in run_res.observations:
        print(f"  {observation.name}: {observation.status}: {observation.detail}", file=stream)
    for diagnostic in run_res.diagnostics:
        print(f"  {diagnostic}", file=stream)
    return EXIT_CODES[run_res.verdict]


if __name__ == "__main__":
    raise SystemExit(main())
