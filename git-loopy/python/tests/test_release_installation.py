"""Offline and archive-installed proof of `git_loopy.release_installation`."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from git_loopy import release_installation, release_smoke
from git_loopy.catalog_snapshot import SNAPSHOT_DIRNAME, stage_catalog_snapshot
from git_loopy.gate import AgentsMdGateRunner, GateResult
from git_loopy.release_rehearsal import (
    SOURCE_ONLY,
    ReleaseRehearsalError,
    milestone_promotion,
    rehearse_promotion,
)
from tests.release_fixtures import trunk_repository

if shutil.which("git") is None:
    pytest.fail("git is required for release_installation tests")
if shutil.which("uv") is None:
    pytest.fail("uv is required for release_installation tests")
if os.name == "nt":
    pytest.fail("POSIX pty is required on this host for release_installation tests")


class _FastGate:
    def run(self, workspace: Path) -> GateResult:
        return GateResult(passed=True, ran=("Shell syntax",), failure=None)


@pytest.fixture(scope="module")
def publication_input(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("installation-candidate")
    trunk = trunk_repository(root / "trunk", "0.11.0-alpha.2")
    proved = rehearse_promotion(
        trunk,
        milestone_promotion("v0.11.0"),
        workspace=root / "candidate",
        archive_output=root / "candidate.tar",
        gate_runner=AgentsMdGateRunner(timeout_seconds=120),
        distribution_mode="source-only",
    )
    path = root / "publication-input.json"
    path.write_text(json.dumps(proved.payload()), encoding="utf-8")
    return path


_SHIM_COMMAND = r"""
import os
import sys
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("git-loopy @VERSION@")
    raise SystemExit(0)
if args == ["commands", "--json"]:
    from git_loopy.cli import main
    raise SystemExit(main(args))
if args == ["init", "--global"]:
    config = Path(os.environ["XDG_CONFIG_HOME"]) / "git-loopy" / "config.toml"
    sys.stdout.write("\x1b[?1049h")
    sys.stdout.flush()
    try:
        sys.stdin.read(1)
    except KeyboardInterrupt:
        pass
    print("\x1b[?1049l")
    print("git-loopy init cancelled")
    raise SystemExit(1)
if args == ["init", "--yes", "--global"] and os.environ.get("XDG_CONFIG_HOME", "").endswith("/config"):
    # Primary `init-saved` observation hook so fault-injection tests can target `init-saved` independently.
    from git_loopy.cli import main
    rc = main(args)
    config = Path(os.environ["XDG_CONFIG_HOME"]) / "git-loopy" / "config.toml"
    @INIT_SAVED_HOOK@
    raise SystemExit(rc)

from git_loopy.cli import main
raise SystemExit(main(args))
"""


class Installer:
    """Fast local package-copy installer for fault-injection unit tests.

    Copies `git_loopy` + staged `_catalog_snapshot` into `destination/tools/git-loopy/...`
    and binds `destination/bin/git-loopy` to the active Python environment; dedicated
    end-to-end tests below run the real `UvToolInstaller` and every extended observation.
    """

    def __init__(self, *, full_observations: bool = False) -> None:
        self.calls: list[Path] = []
        self.command = _SHIM_COMMAND.replace("@INIT_SAVED_HOOK@", "pass")
        self.full_observations = full_observations

    def install(self, source: Path, *, destination: Path, env: dict[str, str]) -> Path:
        self.calls.append(source)
        assert not any(key.startswith("GIT_LOOPY_SMOKE_") for key in env)
        repo_root = source.parents[1]
        version = (repo_root / "VERSION").read_text(encoding="utf-8").strip()

        site_dir = destination / "tools" / "git-loopy" / "site"
        pkg_dst = site_dir / "git_loopy"
        shutil.copytree(Path(__file__).resolve().parents[1] / "git_loopy", pkg_dst)
        # Stamp candidate version into the copied package (`VERSION` + `__init__.py`) and stage the archive's exact snapshot!
        (pkg_dst / "VERSION").write_text(f"{version}\n", encoding="utf-8")
        init_py = pkg_dst / "__init__.py"
        init_py.write_text(
            f'"""git-loopy test package."""\n__version__ = "{version}"\n',
            encoding="utf-8",
        )
        snap_dst = pkg_dst / SNAPSHOT_DIRNAME
        if snap_dst.exists():
            shutil.rmtree(snap_dst)
        stage_catalog_snapshot(repo_root, snap_dst, python_project_dir=source)

        tool_bin = destination / "tools" / "git-loopy" / "bin"
        tool_bin.mkdir(parents=True, exist_ok=True)
        tool_py = tool_bin / "python"
        tool_py.write_text(
            f"#!{sys.executable}\n"
            "import os, sys\n"
            "from pathlib import Path\n"
            "_site = str((Path(__file__).resolve().parents[1] / 'site'))\n"
            "os.environ['PYTHONPATH'] = _site + (os.pathsep + os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else '')\n"
            "sys.path.insert(0, _site)\n"
            "import runpy\n"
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
        command = bin_dir / "git-loopy"
        command.write_text(
            f"#!{sys.executable}\n"
            f"import os, sys\n"
            f"os.environ['PYTHONPATH'] = {str(site_dir)!r} + (os.pathsep + os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else '')\n"
            f"sys.path.insert(0, {str(site_dir)!r})\n"
            + self.command.replace("@VERSION@", version),
            encoding="utf-8",
        )
        command.chmod(0o755)
        return bin_dir


@pytest.fixture
def installer(monkeypatch: pytest.MonkeyPatch) -> Installer:
    service = Installer()
    monkeypatch.setattr(release_installation, "UvToolInstaller", lambda: service)

    def forbidden(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Installation proof entered the Release smoke")

    for name in ("resolve_authorization", "resolve_limits", "_make_sandbox", "_Smoke"):
        monkeypatch.setattr(release_smoke, name, forbidden)

    class UnreadableCredentials(dict[str, str]):
        def __getitem__(self, key: str) -> str:
            if key.startswith("GIT_LOOPY_SMOKE_") or key in (
                "GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN",
            ):
                pytest.fail(f"Installation proof read {key}")
            return super().__getitem__(key)

        def get(self, key: str, default: Any = None) -> Any:
            return self[key] if key in self else default

    ambient = UnreadableCredentials(os.environ)
    ambient.update({
        "GIT_LOOPY_SMOKE_TOKEN": "must-not-be-read",
        "GIT_LOOPY_SMOKE_REPOSITORY": "must-not-be-read",
        "GIT_LOOPY_SMOKE_MAX_RUNS": "must-not-be-read",
        "GIT_LOOPY_SMOKE_DEADLINE_SECONDS": "must-not-be-read",
        "GIT_LOOPY_SMOKE_SPEND_LIMIT_PREMIUM_REQUESTS": "must-not-be-read",
        "GH_TOKEN": "must-not-be-read",
        "GITHUB_TOKEN": "must-not-be-read",
        "COPILOT_GITHUB_TOKEN": "must-not-be-read",
    })
    monkeypatch.setattr(os, "environ", ambient)
    def _maybe_fast_observed(real_fn: Any, name: str):
        def wrapper(*args: Any, **kwargs: Any) -> release_smoke.Observation:
            if service.full_observations:
                return real_fn(*args, **kwargs)
            return release_smoke.Observation(name, "observed", "stubbed for fault-injection")
        return wrapper

    for helper_name, obs_name in (
        ("_refresh_unchanged", "refresh-unchanged"),
        ("_legacy_upgrade", "legacy-upgrade"),
        ("_inspection_readonly", "inspection-readonly"),
        ("_update_and_repair", "update-and-repair"),
        ("_planner_and_preflight", "planner-and-preflight"),
        ("_refusals_and_recovery", "refusals-and-recovery"),
    ):
        monkeypatch.setattr(
            release_installation,
            helper_name,
            _maybe_fast_observed(getattr(release_installation, helper_name), obs_name),
        )

    return service


def prove(publication_input: Path, tmp_path: Path) -> tuple[int, dict[str, Any]]:
    output = tmp_path / "evidence.json"
    code = release_installation.main([
        "--publication-input", str(publication_input),
        "--workspace", str(tmp_path / "private"),
        "--evidence-output", str(output),
    ])
    assert not (tmp_path / "private").exists()
    return code, json.loads(output.read_text(encoding="utf-8"))


def test_proves_the_rehearsed_archive_without_a_smoke(
    publication_input: Path, tmp_path: Path, installer: Installer,
) -> None:
    installer.full_observations = True
    code, evidence = prove(publication_input, tmp_path)
    assert code == 0
    assert evidence["schema"] == "git-loopy.release-installation/1"
    assert evidence["verdict"] == "passed"
    assert {item["name"]: item["status"] for item in evidence["observations"]} == dict.fromkeys(
        release_installation.REQUIRED_OBSERVATIONS, "observed"
    )
    assert evidence["catalog_snapshot"]["source"] == "packaged-snapshot"
    assert evidence["catalog_snapshot"]["release_version"] == "0.11.0"
    assert len(installer.calls) == 1
    assert evidence["residue"] == []
    payload = json.loads(publication_input.read_text())
    release_installation.confirm_installation_evidence(evidence, payload)
    with pytest.raises(release_smoke.SmokeEvidenceError, match="not release smoke"):
        release_smoke.confirm_smoke_evidence(evidence, payload)


@pytest.mark.parametrize(("before", "after", "name"), [
    ("git-loopy @VERSION@", "git-loopy 0.0.0", "clean-install"),
    (
        "if args == [\"commands\", \"--json\"]:\n    from git_loopy.cli import main\n    raise SystemExit(main(args))",
        "if args == [\"commands\", \"--json\"]:\n    print('{\"commands\": [{\"name\": \"init\"}]}')\n    raise SystemExit(0)",
        "command-inventory",
    ),
    (
        'sys.stdout.write("\\x1b[?1049h")',
        'config.parent.mkdir(parents=True)\n'
        '    config.write_text("saved on cancel")\n'
        '    sys.stdout.write("\\x1b[?1049h")',
        "init-cancelled",
    ),
    ("    pass\n    raise SystemExit(rc)", "    config.unlink()\n    raise SystemExit(rc)", "init-saved"),
])
def test_each_candidate_observation_fails_independently(
    publication_input: Path, tmp_path: Path, installer: Installer,
    before: str, after: str, name: str,
) -> None:
    assert before in installer.command
    installer.command = installer.command.replace(before, after)
    code, evidence = prove(publication_input, tmp_path)
    assert code == 1
    assert evidence["verdict"] == "failed"
    assert [
        item["name"] for item in evidence["observations"] if item["status"] == "failed"
    ] == [name]
    with pytest.raises(release_installation.InstallationEvidenceError, match="did not pass"):
        release_installation.confirm_installation_evidence(
            evidence, json.loads(publication_input.read_text()),
        )


def test_a_candidate_that_attempts_forbidden_catalog_git_fetch_fails_not_blocks(
    publication_input: Path, tmp_path: Path, installer: Installer,
) -> None:
    installer.command = installer.command.replace(
        "    pass\n    raise SystemExit(rc)",
        "    import subprocess\n"
        "    p = subprocess.run(['git', 'fetch', 'https://github.com/bradcstevens/git-loopy-skills.git'], capture_output=True, text=True)\n"
        "    sys.stderr.write(p.stderr)\n"
        "    raise SystemExit(p.returncode)",
    )
    code, evidence = prove(publication_input, tmp_path)
    assert code == 1
    assert evidence["verdict"] == "failed"
    failed = [item for item in evidence["observations"] if item["status"] == "failed"]
    assert failed and failed[0]["name"] == "init-saved"
    assert "catalog git fetch is forbidden" in failed[0]["detail"].lower()


def test_no_pseudo_terminal_is_inconclusive_not_a_candidate_failure(
    publication_input: Path, tmp_path: Path, installer: Installer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable(*args: Any, **kwargs: Any) -> None:
        raise OSError(errno.ENOSYS, "no pseudo-terminal")

    monkeypatch.setattr(release_installation, "cancel_in_pty", unavailable)
    code, evidence = prove(publication_input, tmp_path)
    assert code == 3
    assert evidence["verdict"] == "inconclusive"
    expected = dict.fromkeys(release_installation.REQUIRED_OBSERVATIONS, "observed")
    expected["init-cancelled"] = "inconclusive"
    assert {item["name"]: item["status"] for item in evidence["observations"]} == expected


@pytest.mark.parametrize("fault", ["edited-input", "replaced-archive", "invalid-json"])
def test_rebinds_the_publication_input_before_installing(
    publication_input: Path, tmp_path: Path, installer: Installer, fault: str,
) -> None:
    payload = json.loads(publication_input.read_text())
    if fault == "edited-input":
        payload["version"] = "0.0.0"
    elif fault == "replaced-archive":
        replacement = tmp_path / "replacement.tar"
        replacement.write_bytes(b"not the proved archive")
        payload["archive_path"] = str(replacement)
    path = tmp_path / "input.json"
    path.write_text("{" if fault == "invalid-json" else json.dumps(payload))
    code, evidence = prove(path, tmp_path)
    assert code == 1
    assert evidence["verdict"] == "failed"
    assert len(evidence["evidence_digest"]) == 64
    assert not installer.calls


@pytest.mark.parametrize(("problem", "verdict", "exit_code"), [
    (release_smoke.SmokeBlocked("uv unavailable"), "blocked", 2),
    (RuntimeError("Failed to connect to package index"), "blocked", 2),
    (RuntimeError("invalid build backend"), "failed", 1),
    (subprocess.TimeoutExpired("uv tool install", 900), "blocked", 2),
])
def test_installation_errors_write_evidence_and_reclaim_private_files(
    publication_input: Path, tmp_path: Path, installer: Installer,
    problem: Exception, verdict: str, exit_code: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable(source: Path, *, destination: Path, env: dict[str, str]) -> Path:
        destination.mkdir()
        (destination / "partial-install").write_text("unfinished")
        raise problem

    monkeypatch.setattr(installer, "install", unavailable)
    code, evidence = prove(publication_input, tmp_path)
    assert code == exit_code
    assert evidence["verdict"] == verdict
    assert evidence["observations"][0]["status"] == verdict


@pytest.mark.parametrize("output", ["null", '{"commands": [null, {}]}', '{"commands": 7}'])
def test_malformed_inventory_is_a_visible_candidate_failure(
    publication_input: Path, tmp_path: Path, installer: Installer, output: str,
) -> None:
    installer.command = installer.command.replace(
        'if args == ["commands", "--json"]:\n    from git_loopy.cli import main\n    raise SystemExit(main(args))',
        f'if args == ["commands", "--json"]:\n    print({output!r})\n    raise SystemExit(0)',
    )
    code, evidence = prove(publication_input, tmp_path)
    assert code == 1
    assert evidence["observations"][1]["name"] == "command-inventory"
    assert evidence["observations"][1]["status"] == "failed"
    assert evidence["observations"][-1]["status"] == "observed"


def test_invalid_catalog_is_not_misreported_as_an_outage(
    publication_input: Path, tmp_path: Path, installer: Installer,
) -> None:
    installer.command = installer.command.replace(
        'config = Path(os.environ["XDG_CONFIG_HOME"]) / "git-loopy" / "config.toml"',
        'print("packaged Catalog snapshot is invalid or corrupt: catalog licence digest does not match")\n'
        '    raise SystemExit(1)',
    )
    code, evidence = prove(publication_input, tmp_path)
    assert code == 1
    assert evidence["verdict"] == "failed"


def test_confirmation_refuses_edited_borrowed_or_smoke_evidence(
    publication_input: Path, tmp_path: Path, installer: Installer,
) -> None:
    _, evidence = prove(publication_input, tmp_path)
    payload = json.loads(publication_input.read_text())
    with pytest.raises(release_installation.InstallationEvidenceError, match="different candidate"):
        release_installation.confirm_installation_evidence(
            evidence, {**payload, "proof": "a different proof"},
        )
    with pytest.raises(release_installation.InstallationEvidenceError, match="changed"):
        release_installation.confirm_installation_evidence(
            {**evidence, "residue": ["edited after recording"]}, payload,
        )
    with pytest.raises(release_installation.InstallationEvidenceError, match="not Installation"):
        release_installation.confirm_installation_evidence(
            {**evidence, "schema": release_smoke.EVIDENCE_SCHEMA}, payload,
        )
    evidence["observations"].pop()
    material = {key: value for key, value in evidence.items() if key != "evidence_digest"}
    evidence["evidence_digest"] = hashlib.sha256(
        json.dumps(material, sort_keys=True).encode("utf-8")
    ).hexdigest()
    with pytest.raises(release_installation.InstallationEvidenceError, match="lacks required"):
        release_installation.confirm_installation_evidence(evidence, payload)


def test_existing_workspace_is_not_owned_or_removed(
    publication_input: Path, tmp_path: Path, installer: Installer,
) -> None:
    workspace = tmp_path / "private"
    workspace.mkdir()
    marker = workspace / "not-ours"
    marker.write_text("preserve")
    output = tmp_path / "evidence.json"
    code = release_installation.main([
        "--publication-input", str(publication_input),
        "--workspace", str(workspace),
        "--evidence-output", str(output),
    ])
    assert code == 2
    assert marker.read_text() == "preserve"
    assert not installer.calls
    assert json.loads(output.read_text())["verdict"] == "blocked"


def test_isolated_commands_keep_corporate_feed_settings(
    publication_input: Path, tmp_path: Path, installer: Installer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feeds = {
        "UV_DEFAULT_INDEX": "https://packagefeedproxy.microsoft.io/pypi/simple/",
        "PIP_INDEX_URL": "https://packagefeedproxy.microsoft.io/pypi/simple/",
        "npm_config_registry": "https://packagefeedproxy.microsoft.io/npm/",
    }
    for key, value in feeds.items():
        monkeypatch.setenv(key, value)
    installer.command = installer.command.replace(
        "args = sys.argv[1:]",
        f"assert all(os.environ[k] == v for k, v in {feeds!r}.items())\n"
        "assert not any(k.startswith('GIT_LOOPY_SMOKE_') for k in os.environ)\n"
        "assert not any(k in os.environ for k in ('GH_TOKEN', 'GITHUB_TOKEN', "
        "'COPILOT_GITHUB_TOKEN', 'GH_REPO', 'GH_CONFIG_DIR'))\n"
        f"assert Path(os.environ['HOME']).is_relative_to({str(tmp_path)!r})\n"
        "args = sys.argv[1:]",
    )
    code, _ = prove(publication_input, tmp_path)
    assert code == 0


def test_the_installation_proof_is_a_module_entry_point() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "git_loopy.release_installation", "--help"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0
    assert "--publication-input" in result.stdout
    assert "--evidence-output" in result.stdout
    assert "--sandbox" not in result.stdout
    assert "--spend" not in result.stdout


def test_interruption_writes_blocked_evidence_and_reclaims_the_installation(
    publication_input: Path, tmp_path: Path, installer: Installer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def interrupted(source: Path, *, destination: Path, env: dict[str, str]) -> Path:
        destination.mkdir()
        signal.raise_signal(signal.SIGTERM)
        raise RuntimeError("Installation proof did not intercept termination")

    monkeypatch.setattr(installer, "install", interrupted)
    previous = signal.signal(signal.SIGTERM, lambda *_: None)
    try:
        code, evidence = prove(publication_input, tmp_path)
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert code == 2
    assert evidence["verdict"] == "blocked"
    assert "SIGTERM" in evidence["observations"][0]["detail"]


@pytest.mark.parametrize("boundary", ["installer-timeout", "cancelled-init"])
def test_reclaims_setup_children_not_just_their_parent(
    publication_input: Path, tmp_path: Path, installer: Installer,
    monkeypatch: pytest.MonkeyPatch, boundary: str,
) -> None:
    pid_file = tmp_path / "child.pid"
    spawn = (
        "import subprocess\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"Path({str(pid_file)!r}).write_text(str(child.pid))\n"
    )
    if boundary == "installer-timeout":
        def timeout(source: Path, *, destination: Path, env: dict[str, str]) -> Path:
            release_smoke.run_installation_command(
                [sys.executable, "-c",
                 "import sys, time\nfrom pathlib import Path\n" + spawn + "time.sleep(60)"],
                env=env, timeout=1,
            )
            raise AssertionError("unbounded installation")

        monkeypatch.setattr(installer, "install", timeout)
    else:
        installer.command = installer.command.replace(
            'sys.stdout.write("\\x1b[?1049h")',
            spawn.replace("\n", "\n    ") + 'sys.stdout.write("\\x1b[?1049h")',
        )
    code, evidence = prove(publication_input, tmp_path)
    assert code == (2 if boundary == "installer-timeout" else 0)
    assert evidence["residue"] == []
    pid = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        os.kill(pid, signal.SIGKILL)
        pytest.fail(f"setup child {pid} survived the Installation proof")


@pytest.mark.parametrize(("args", "observation"), [
    (["--version"], "clean-install"),
    (["commands", "--json"], "command-inventory"),
])
def test_local_command_timeouts_are_candidate_failures(
    publication_input: Path, tmp_path: Path, installer: Installer,
    monkeypatch: pytest.MonkeyPatch, args: list[str], observation: str,
) -> None:
    installer.command = installer.command.replace(
        "args = sys.argv[1:]",
        f"args = sys.argv[1:]\nif args == {args!r}:\n"
        "    import time\n    time.sleep(60)",
    )
    real_command = release_smoke.run_installation_command

    def bounded(command: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if list(command[1:]) == args:
            kwargs["timeout"] = 0.2
        return real_command(command, **kwargs)

    monkeypatch.setattr(release_smoke, "run_installation_command", bounded)
    monkeypatch.setattr(release_installation, "run_installation_command", bounded)
    code, evidence = prove(publication_input, tmp_path)
    assert code == 1
    assert evidence["verdict"] == "failed"
    assert next(
        item for item in evidence["observations"] if item["name"] == observation
    )["status"] == "failed"
    if observation == "command-inventory":
        assert {
            item["name"]: item["status"] for item in evidence["observations"]
            if item["name"].startswith("init-")
        } == {"init-cancelled": "observed", "init-saved": "observed"}


def test_a_wizard_that_never_opens_in_an_available_terminal_fails(
    publication_input: Path, tmp_path: Path, installer: Installer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    installer.command = installer.command.replace(
        'sys.stdout.write("\\x1b[?1049h")', "import time; time.sleep(60)",
    )
    real_terminal = release_installation.cancel_in_pty

    def bounded(*args: Any, **kwargs: Any) -> tuple[int | None, str, bool]:
        kwargs["timeout"] = 1
        return real_terminal(*args, **kwargs)

    monkeypatch.setattr(release_installation, "cancel_in_pty", bounded)
    code, evidence = prove(publication_input, tmp_path)
    assert code == 1
    assert evidence["verdict"] == "failed"
    assert {
        item["name"]: item["status"] for item in evidence["observations"]
        if item["name"].startswith("init-")
    } == {"init-cancelled": "failed", "init-saved": "observed"}


def test_real_uv_tool_installer_proves_repository_archive_after_build_tree_removal(
    tmp_path: Path,
) -> None:
    """End-to-end proof through real `rehearse_promotion` + `UvToolInstaller`."""
    repo_root = Path(__file__).resolve().parents[3]
    clone = tmp_path / "candidate-clone"
    subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", str(repo_root), str(clone)], check=True)
    from git_loopy.release_version import write_repository_release_version

    write_repository_release_version(clone, "0.11.4-alpha.1")
    (clone / "docs" / "releases" / "v0.11.4.md").write_text(
        "# v0.11.4\n\n- Packaged Catalog snapshot cutover.\n", encoding="utf-8"
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=clone, check=True)
    subprocess.run(["git", "config", "user.email", "test@git-loopy.invalid"], cwd=clone, check=True)
    subprocess.run(["git", "add", "."], cwd=clone, check=True)
    subprocess.run(
        ["git", "commit", "-qm", "chore(release): advance Release line to 0.11.4-alpha.1"],
        cwd=clone,
        check=True,
    )

    proved = rehearse_promotion(
        clone,
        milestone_promotion("v0.11.4"),
        workspace=tmp_path / "reh-ws",
        archive_output=tmp_path / "git-loopy-0.11.4.tar.gz",
        gate_runner=_FastGate(),
        distribution_mode=SOURCE_ONLY,
    )
    pub_json = tmp_path / "publication-input.json"
    pub_json.write_text(json.dumps(proved.payload()), encoding="utf-8")

    evidence_path = tmp_path / "evidence.json"
    install_ws = tmp_path / "install-ws"
    code = release_installation.main([
        "--publication-input", str(pub_json),
        "--workspace", str(install_ws),
        "--evidence-output", str(evidence_path),
    ])
    assert code == 0
    assert not install_ws.exists()
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert evidence["verdict"] == "passed"
    assert {item["name"]: item["status"] for item in evidence["observations"]} == dict.fromkeys(
        release_installation.REQUIRED_OBSERVATIONS, "observed"
    )
    assert "build tree removed; post-removal --version verified; catalog fetches denied" in evidence["observations"][0]["detail"]
    release_installation.confirm_installation_evidence(evidence, proved.payload())


def _redigest(evidence: dict[str, Any]) -> dict[str, Any]:
    material = {k: v for k, v in evidence.items() if k != "evidence_digest"}
    return {
        **material,
        "evidence_digest": hashlib.sha256(
            json.dumps(material, sort_keys=True).encode("utf-8")
        ).hexdigest(),
    }


def test_confirm_installation_evidence_rejects_duplicate_reordered_borrowed_or_mismatched_snapshot(
    publication_input: Path, tmp_path: Path, installer: Installer,
) -> None:
    code, base_evidence = prove(publication_input, tmp_path)
    assert code == 0
    payload = json.loads(publication_input.read_text(encoding="utf-8"))
    release_installation.confirm_installation_evidence(base_evidence, payload)

    # Duplicate observation name (even with observed status) is rejected
    dup_obs = [*base_evidence["observations"], dict(base_evidence["observations"][0])]
    with pytest.raises(release_installation.InstallationEvidenceError, match="lacks required"):
        release_installation.confirm_installation_evidence(
            _redigest({**base_evidence, "observations": dup_obs}), payload
        )

    # Reordered observation list is rejected
    reordered = list(reversed(base_evidence["observations"]))
    with pytest.raises(release_installation.InstallationEvidenceError, match="lacks required"):
        release_installation.confirm_installation_evidence(
            _redigest({**base_evidence, "observations": reordered}), payload
        )

    # Host-scoped observation borrowed from smoke shape (`host != None`) or blank detail is rejected
    borrowed_obs = [dict(item) for item in base_evidence["observations"]]
    borrowed_obs[0]["host"] = "macos"
    with pytest.raises(release_installation.InstallationEvidenceError, match="lacks required"):
        release_installation.confirm_installation_evidence(
            _redigest({**base_evidence, "observations": borrowed_obs}), payload
        )

    blank_detail = [dict(item) for item in base_evidence["observations"]]
    blank_detail[0]["detail"] = ""
    with pytest.raises(release_installation.InstallationEvidenceError, match="lacks required"):
        release_installation.confirm_installation_evidence(
            _redigest({**base_evidence, "observations": blank_detail}), payload
        )

    # Missing or mismatched `catalog_snapshot` identity is rejected
    with pytest.raises(release_installation.InstallationEvidenceError, match="lacks catalog_snapshot"):
        release_installation.confirm_installation_evidence(
            _redigest({**base_evidence, "catalog_snapshot": None}), payload
        )

    wrong_snap = {
        **base_evidence["catalog_snapshot"],
        "snapshot_sha256": "0" * 64,
        "revision": f"{payload['version']}+sha256:{'0' * 64}",
    }
    with pytest.raises(release_installation.InstallationEvidenceError, match="catalog_snapshot"):
        release_installation.confirm_installation_evidence(
            _redigest({**base_evidence, "catalog_snapshot": wrong_snap}), payload
        )

    # Mismatched candidate field despite copied proof string is rejected
    wrong_cand = {**base_evidence["candidate"], "commit": "f" * 40}
    with pytest.raises(release_installation.InstallationEvidenceError, match="candidate identity"):
        release_installation.confirm_installation_evidence(
            _redigest({**base_evidence, "candidate": wrong_cand}), payload
        )

    # Missing `archive_path` key or deleted archive on disk is rejected via `bind_candidate`
    no_archive_key = {k: v for k, v in payload.items() if k != "archive_path"}
    with pytest.raises(release_installation.InstallationEvidenceError, match="archive_path"):
        release_installation.confirm_installation_evidence(base_evidence, no_archive_key)

    deleted_archive_path = tmp_path / "deleted-candidate.tar"
    with pytest.raises(release_installation.InstallationEvidenceError, match="cannot read the proved archive"):
        release_installation.confirm_installation_evidence(
            base_evidence, {**payload, "archive_path": str(deleted_archive_path)}
        )

    # Changed non-catalog archive bytes (identical `skills/`, `profiles/`, `LICENSE`, so `CatalogSnapshot`
    # matches, while non-catalog file `AGENTS.md` inside the tar is modified!) is rejected via `bind_candidate`!
    import tarfile

    tampered_tar = tmp_path / "tampered-non-catalog.tar"
    extract_dir = tmp_path / "tamper-extract"
    extract_dir.mkdir()
    with tarfile.open(Path(payload["archive_path"])) as src_tar:
        src_tar.extractall(extract_dir, filter="data")
    root_name = f"git-loopy-{payload['version']}"
    (extract_dir / root_name / "AGENTS.md").write_text(
        (extract_dir / root_name / "AGENTS.md").read_text(encoding="utf-8") + "\n# tampered non-catalog byte\n",
        encoding="utf-8",
    )
    with tarfile.open(tampered_tar, "w") as dst_tar:
        dst_tar.add(extract_dir / root_name, arcname=root_name)
    assert tampered_tar.read_bytes() != Path(payload["archive_path"]).read_bytes()
    with pytest.raises(release_installation.InstallationEvidenceError, match="is not the candidate"):
        release_installation.confirm_installation_evidence(
            base_evidence, {**payload, "archive_path": str(tampered_tar)}
        )


def test_clean_install_fails_when_installed_interpreter_snapshot_or_post_removal_version_breaks(
    publication_input: Path, tmp_path: Path, installer: Installer, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Missing installed tool interpreter (`tools/git-loopy/bin/python`) -> fails closed, no sys.executable fallback!
    orig_install = installer.install

    def no_tool_python(source: Path, *, destination: Path, env: dict[str, str]) -> Path:
        bin_dir = orig_install(source, destination=destination, env=env)
        (destination / "tools" / "git-loopy" / "bin" / "python").unlink()
        return bin_dir

    monkeypatch.setattr(installer, "install", no_tool_python)
    code1, ev1 = prove(publication_input, tmp_path / "case1")
    assert code1 == 1
    assert ev1["verdict"] == "failed"
    assert ev1["observations"][0]["name"] == "clean-install"
    assert "installed tool interpreter missing" in ev1["observations"][0]["detail"]

    # 2. Missing `_catalog_snapshot` in installed package -> fails closed at `clean-install`!
    def no_snapshot(source: Path, *, destination: Path, env: dict[str, str]) -> Path:
        bin_dir = orig_install(source, destination=destination, env=env)
        for p in sorted(destination.rglob(SNAPSHOT_DIRNAME)):
            shutil.rmtree(p)
        return bin_dir

    monkeypatch.setattr(installer, "install", no_snapshot)
    code2, ev2 = prove(publication_input, tmp_path / "case2")
    assert code2 == 1
    assert ev2["verdict"] == "failed"
    assert ev2["observations"][0]["name"] == "clean-install"
    assert SNAPSHOT_DIRNAME in ev2["observations"][0]["detail"]

    # 3. Hardlinked file (`st_nlink > 1`) inside `install` -> fails closed at `clean-install`!
    external_shared = tmp_path / "shared-cache-file.txt"
    external_shared.write_text("shared cache content\n", encoding="utf-8")

    def with_hardlink(source: Path, *, destination: Path, env: dict[str, str]) -> Path:
        bin_dir = orig_install(source, destination=destination, env=env)
        os.link(external_shared, destination / "tools" / "hardlinked.txt")
        return bin_dir

    monkeypatch.setattr(installer, "install", with_hardlink)
    code3, ev3 = prove(publication_input, tmp_path / "case3")
    assert code3 == 1
    assert ev3["verdict"] == "failed"
    assert ev3["observations"][0]["name"] == "clean-install"
    assert "st_nlink" in ev3["observations"][0]["detail"]
    # External shared file must keep its original permissions and contents untouched!
    assert external_shared.read_text(encoding="utf-8") == "shared cache content\n"

    # 4. Editable-style candidate whose `--version` depends on `installed.source_root` -> fails after build-tree removal!
    def build_tree_dependent(source: Path, *, destination: Path, env: dict[str, str]) -> Path:
        repo_root = source.parents[1]
        bin_dir = orig_install(source, destination=destination, env=env)
        exe = bin_dir / "git-loopy"
        exe.write_text(
            f"#!{sys.executable}\n"
            f"from pathlib import Path\n"
            f"ver = (Path({str(repo_root)!r}) / 'VERSION').read_text(encoding='utf-8').strip()\n"
            "print(f'git-loopy {ver}')\n",
            encoding="utf-8",
        )
        exe.chmod(0o755)
        return bin_dir

    monkeypatch.setattr(installer, "install", build_tree_dependent)
    code4, ev4 = prove(publication_input, tmp_path / "case4")
    assert code4 == 1
    assert ev4["verdict"] == "failed"
    assert ev4["observations"][0]["name"] == "clean-install"
    assert "after build tree removal" in ev4["observations"][0]["detail"]


def test_unexpected_verification_exception_still_writes_fail_closed_evidence_and_reclaims_workspace(
    publication_input: Path, tmp_path: Path, installer: Installer, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> release_smoke.Observation:
        raise ValueError("unexpected verification crash")

    monkeypatch.setattr(release_installation, "_inventory", boom)
    code, evidence = prove(publication_input, tmp_path)
    assert code == 1
    assert evidence["verdict"] == "failed"
    assert evidence["residue"] == []
    assert any(
        item["name"] == "command-inventory"
        and item["status"] == "failed"
        and "ValueError: unexpected verification crash" in item["detail"]
        for item in evidence["observations"]
    )


@pytest.mark.parametrize(
    ("broken_cmd", "expected_obs"),
    [
        ("update", "update-and-repair"),
        ("doctor", "legacy-upgrade"),
        ("plan", "planner-and-preflight"),
        ("skills", "inspection-readonly"),
    ],
)
def test_extended_observations_fail_loudly_on_broken_candidate_commands(
    publication_input: Path,
    tmp_path: Path,
    installer: Installer,
    broken_cmd: str,
    expected_obs: str,
) -> None:
    installer.full_observations = True
    installer.command = installer.command.replace(
        "args = sys.argv[1:]",
        f"args = sys.argv[1:]\nif args[:1] == [{broken_cmd!r}]:\n"
        f"    sys.stderr.write('simulated broken {broken_cmd}\\n')\n"
        "    raise SystemExit(42)",
    )
    code, evidence = prove(publication_input, tmp_path)
    assert code == 1
    assert evidence["verdict"] == "failed"
    failed_names = {
        item["name"] for item in evidence["observations"] if item["status"] == "failed"
    }
    assert expected_obs in failed_names


@pytest.mark.parametrize(
    ("fault", "expected_match"),
    [
        ("missing-license-marker", "missing required notice text"),
        ("broken-profile-skill", "nonexistent-skill"),
        ("retired-skill-source-json", "skill_source.json"),
    ],
)
def test_rehearsal_refuses_candidates_with_invalid_archive_catalog_snapshot(

    tmp_path: Path, fault: str, expected_match: str,
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", "0.11.0-alpha.2")
    if fault == "missing-license-marker":
        (trunk / "LICENSE").write_text("MIT License\nCopyright (c) 2026 Brad Stevens\n", encoding="utf-8")
    elif fault == "broken-profile-skill":
        (trunk / "profiles" / "implementation.md").write_text(
            "---\nrequired-skills:\n  - nonexistent-skill\npermitted-skills: []\naccess: full\n---\n\nImpl.\n",
            encoding="utf-8",
        )
    elif fault == "retired-skill-source-json":
        (trunk / "git-loopy" / "python" / "git_loopy" / "skill_source.json").write_text(
            "{}\n", encoding="utf-8"
        )
    subprocess.run(["git", "add", "."], cwd=trunk, check=True)
    subprocess.run(["git", "commit", "-qm", f"inject {fault}"], cwd=trunk, check=True)

    with pytest.raises(ReleaseRehearsalError, match=expected_match):
        rehearse_promotion(
            trunk,
            milestone_promotion("v0.11.0"),
            workspace=tmp_path / "candidate",
            archive_output=tmp_path / "candidate.tar",
            gate_runner=_FastGate(),
            distribution_mode=SOURCE_ONLY,
        )

