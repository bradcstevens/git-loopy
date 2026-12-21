"""Smoke tests for the ``git-loopy`` console script.

These tests cover only the CLI-surface contracts that survive
across slices:

* ``git-loopy --help`` exits 0 and surfaces the documented flags.
* Negative ``<max-iterations>`` is rejected before any I/O.
* Unknown ``ISSUE_SOURCE`` is rejected via argparse-style stderr.
* A repo with **no** ``git-loopy/`` folder runs off the **packaged default**
  prompt — the "run from anywhere" story (issue #52, ADR-0006) — rather than
  aborting on a missing prompt file.

Deeper behaviour (the iteration driver itself) is covered by
:mod:`tests.test_iteration_end_to_end`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


RELEASE_VERSION_FIXTURE = json.loads(
    (
        Path(__file__).parents[2] / "conformance" / "release-version.json"
    ).read_text(encoding="utf-8")
)


def _isolate_empty_pool_subprocess() -> None:
    """Inject only external seams into the real console-script subprocess."""
    from functools import partial

    from git_loopy import loop, model_listing, skill_install
    from git_loopy.skill_catalog import build_skill_catalog
    from git_loopy.skill_source import read_skill_source_pin
    from tests.profile_fixtures import seed_profile_install
    from tests.test_run_sandbox import Runtime

    class EmptyPoolClient(Runtime):
        async def start(self) -> None:
            pass

        async def stop(self) -> None:
            pass

    async def models() -> list[object]:
        return []

    async def discover(_client: object, **kwargs: object):
        return build_skill_catalog(
            (),
            repo_root=Path(str(kwargs["repo_root"])),
            installed_skills_dir=Path(str(kwargs["installed_skills_dir"])),
        )

    pin = read_skill_source_pin()
    real_read_expected = skill_install.read_expected_catalog_target
    catalog = seed_profile_install(os.environ)
    patch = pytest.MonkeyPatch()
    patch.setattr(model_listing, "fetch_live_models", models)
    patch.setattr(loop, "_make_client", EmptyPoolClient)
    patch.setattr(loop, "_discover_skill_catalog", discover)
    patch.setattr(
        skill_install,
        "read_expected_catalog_target",
        lambda snapshot_root=None, *, expected_release_version=None: (
            real_read_expected(
                snapshot_root,
                expected_release_version=expected_release_version,
            )
            if snapshot_root is not None
            else pin
        ),
    )
    patch.setattr(
        loop,
        "refresh_installed_catalog",
        lambda: skill_install.RefreshOutcome(
            catalog=catalog, action=skill_install.ACTION_CURRENT
        ),
    )
    patch.setattr(
        loop,
        "resolve_run_environment_preflight",
        partial(
            loop.resolve_run_environment_preflight,
            executable_finder=lambda name: (
                sys.executable if name == "copilot" else shutil.which(name)
            ),
        ),
    )


@pytest.fixture
def offline_empty_pool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed_skill_catalog
) -> None:
    """Carry the in-process suite's isolation across the subprocess boundary."""
    bootstrap = tmp_path / "bootstrap"
    bootstrap.mkdir()
    (bootstrap / "sitecustomize.py").write_text(
        "from tests.test_smoke import _isolate_empty_pool_subprocess\n"
        "_isolate_empty_pool_subprocess()\n",
        encoding="utf-8",
    )
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join((str(bootstrap), str(Path(__file__).parents[1]))),
    )


def _current_environment_console_script() -> str | None:
    for name in ("git-loopy", "git-loopy.exe"):
        candidate = Path(sys.executable).parent / name
        if candidate.is_file():
            return str(candidate)
    return shutil.which("git-loopy")


def _git_loopy_command() -> list[str]:
    """Prefer the installed console script; fall back to ``python -m``.

    ``uv sync --project git-loopy/python`` puts ``git-loopy`` on the venv's
    PATH via ``[project.scripts]``. If the test happens to run in an
    environment where the script isn't on PATH yet (e.g. partial
    install), fall back to invoking the module directly so the smoke
    remains meaningful.
    """
    if executable := _current_environment_console_script():
        return [executable]
    return [sys.executable, "-m", "git_loopy.cli"]


def _installed_git_loopy_executable() -> str:
    executable = _current_environment_console_script()
    assert executable is not None, (
        "the public-boundary smoke requires the installed git-loopy console script"
    )
    return executable


def _path_snapshot(root: Path) -> dict[Path, bytes | None]:
    return {
        path.relative_to(root): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


def _run_with_runtime_release_metadata(
    tmp_path: Path,
    *,
    arguments: list[str] | None = None,
    content: str | None = None,
    unavailable_kind: str | None = None,
) -> subprocess.CompletedProcess[str]:
    runtime_root = tmp_path / "runtime"
    shutil.copytree(Path(__file__).parents[1] / "git_loopy", runtime_root / "git_loopy")
    metadata = runtime_root / "git_loopy" / "VERSION"
    if unavailable_kind == "missing":
        metadata.unlink()
    elif unavailable_kind == "directory":
        metadata.unlink()
        metadata.mkdir()
    elif unavailable_kind == "invalid_utf8":
        metadata.write_bytes(b"\xff")
    elif content is not None:
        metadata.write_text(content, encoding="utf-8")

    outside_repository = tmp_path / "outside"
    outside_repository.mkdir()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(runtime_root)
    return subprocess.run(
        [
            _installed_git_loopy_executable(),
            *(arguments or ["--version"]),
        ],
        cwd=outside_repository,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_git_loopy_help_exits_zero() -> None:
    """``git-loopy --help`` prints help and exits 0."""
    cmd = _git_loopy_command() + ["--help"]
    result = subprocess.run(
        cmd, capture_output=True, text=True, check=False, timeout=30
    )
    assert result.returncode == 0, (
        f"git-loopy --help exited {result.returncode}; "
        f"stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    stdout = result.stdout
    # The full deep-module CLI surface must be visible in --help so
    # operators (and wrapper scripts) can discover it.
    for expected in (
        "max-iterations",
        "--no-reasoning",
        "--deny-tool",
        "--deny-skill",
        "--enable-skill",
        "--disable-skill",
        "GIT_LOOPY_MAX_NMT_STRIKES",
        "GIT_LOOPY_ENABLED_SKILLS",
        "GIT_LOOPY_DENY_TOOLS",
        "--version",
    ):
        assert expected in stdout, (
            f"--help missing expected token {expected!r}; stdout was:\n"
            f"{stdout}"
        )
    assert "Deprecated" in stdout


def test_git_loopy_version_reports_shared_release_identity_outside_repository(
    tmp_path: Path,
) -> None:
    outside_repository = tmp_path / "outside"
    outside_repository.mkdir()

    config_home = tmp_path / "config-home"
    config_dir = config_home / "git-loopy"
    config_dir.mkdir(parents=True)
    (config_dir / "config.toml").write_text("invalid = [\n", encoding="utf-8")

    blocked_imports = tmp_path / "blocked-imports"
    blocked_imports.mkdir()
    for module in ("copilot", "opentelemetry", "rich", "textual"):
        (blocked_imports / f"{module}.py").write_text(
            "raise ImportError('Run-only dependency is unavailable')\n",
            encoding="utf-8",
        )

    before = _path_snapshot(tmp_path)
    env = os.environ.copy()
    env.update(
        {
            "PATH": "",
            "PYTHONPATH": str(blocked_imports),
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(tmp_path / "missing-home"),
            "XDG_CONFIG_HOME": str(config_home),
            "GH_TOKEN": "",
            "GITHUB_TOKEN": "",
            "GIT_LOOPY_ISSUE_SOURCE": "unavailable",
            "GIT_LOOPY_ENABLED_SKILLS": "unavailable",
            "GIT_LOOPY_MAX_NMT_STRIKES": "not-an-integer",
            "GIT_LOOPY_MODEL_SELECT": "1",
            "GIT_LOOPY_OTEL_ENABLED": "1",
            "GIT_LOOPY_PRICING_FILE": str(tmp_path / "missing-pricing.toml"),
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "ALL_PROXY": "http://127.0.0.1:1",
        }
    )
    result = subprocess.run(
        [_installed_git_loopy_executable(), "--version"],
        cwd=outside_repository,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0
    assert (
        result.stdout
        == f"git-loopy {RELEASE_VERSION_FIXTURE['expected_release_version']}\n"
    )
    assert result.stderr == ""
    assert _path_snapshot(tmp_path) == before


def test_git_loopy_version_rejects_malformed_shared_release_values(
    tmp_path: Path,
) -> None:
    for case in RELEASE_VERSION_FIXTURE["invalid_versions"]:
        result = _run_with_runtime_release_metadata(
            tmp_path / case["id"],
            content=case["value"],
        )

        assert result.returncode != 0
        assert result.stdout == ""
        assert "Release version error:" in result.stderr
        assert "Semantic Versioning" in result.stderr
        assert "unknown" not in result.stderr.lower()


def test_git_loopy_version_fails_closed_when_release_metadata_is_unavailable(
    tmp_path: Path,
) -> None:
    for case in RELEASE_VERSION_FIXTURE["invalid_authority_inputs"]:
        result = _run_with_runtime_release_metadata(
            tmp_path / case["id"],
            unavailable_kind=case["kind"],
        )

        assert result.returncode != 0
        assert result.stdout == ""
        assert "Release version error:" in result.stderr
        assert "cannot read Python runtime Release metadata" in result.stderr
        assert "unknown" not in result.stderr.lower()


def test_git_loopy_rejects_negative_iterations() -> None:
    """Negative ``max_iterations`` is rejected with a non-zero exit and clear error."""
    cmd = _git_loopy_command() + ["-1"]
    result = subprocess.run(
        cmd, capture_output=True, text=True, check=False, timeout=30
    )
    assert result.returncode != 0, (
        "git-loopy should reject a negative max_iterations argument; "
        f"got exit 0 with stdout={result.stdout!r}"
    )
    assert (
        "max_iterations" in result.stderr or "non-negative" in result.stderr
    ), (
        f"expected a max_iterations validation message on stderr; "
        f"stderr was:\n{result.stderr}"
    )


def test_git_loopy_rejects_unknown_issue_source(tmp_path, monkeypatch) -> None:
    """An unsupported ``ISSUE_SOURCE`` value is rejected with a clear error.

    The validation fires inside the CLI before the loop even runs.
    """
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.setenv("GIT_LOOPY_ISSUE_SOURCE", "gitlab")
    result = subprocess.run(
        _git_loopy_command(),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode != 0, (
        "git-loopy should reject an unknown ISSUE_SOURCE value; "
        f"got exit 0 with stdout={result.stdout!r}"
    )
    assert "GIT_LOOPY_ISSUE_SOURCE" in result.stderr, (
        f"expected ISSUE_SOURCE validation message on stderr; "
        f"stderr was:\n{result.stderr}"
    )


def test_git_loopy_rejects_unknown_max_nmt_strikes(tmp_path, monkeypatch) -> None:
    """A non-integer ``MAX_NMT_STRIKES`` is rejected with a clear error."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.setenv("GIT_LOOPY_MAX_NMT_STRIKES", "fnord")
    result = subprocess.run(
        _git_loopy_command(),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode != 0, (
        f"git-loopy should reject MAX_NMT_STRIKES='fnord'; "
        f"got exit 0 with stdout={result.stdout!r}"
    )
    assert "GIT_LOOPY_MAX_NMT_STRIKES" in result.stderr, (
        f"expected MAX_NMT_STRIKES validation message on stderr; "
        f"stderr was:\n{result.stderr}"
    )


def test_git_loopy_prds_empty_pool_exits_zero(
    tmp_path, monkeypatch, offline_empty_pool
) -> None:
    """``ISSUE_SOURCE=prds`` with no ``prds/`` directory exits 0 cleanly.

    PRDs mode is now implemented (issue #11). Without a ``prds/``
    directory, :meth:`PrdsIssueSource.collect_afk_ready` returns ``[]``
    which the loop treats as the empty-pool fast path → exit 0.
    Naming ``unselected`` keeps that legacy path; a nameless local Run refuses.
    """
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "AGENTS.md").write_text(
        "## Feedback loops\n\n"
        "| Loop | Command |\n"
        "| --- | --- |\n"
        "| Tests | `uv run pytest` |\n",
        encoding="utf-8",
    )
    # Provide a prompt file so we don't fail on prompt resolution.
    (tmp_path / "git-loopy").mkdir()
    (tmp_path / "git-loopy" / "prompt.md").write_text("be the agent", encoding="utf-8")
    monkeypatch.setenv("GIT_LOOPY_ISSUE_SOURCE", "prds")
    monkeypatch.setenv("GIT_LOOPY_ROUTE_POLICY", "unselected")
    result = subprocess.run(
        _git_loopy_command(),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        # Non-interactive stdin: with no config.toml this bare run would
        # otherwise auto-run the first-run `init` wizard on a TTY (#55). DEVNULL
        # keeps the smoke run deterministic (never prompts) wherever pytest runs.
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode == 0, (
        f"expected exit 0 on empty PRDs pool; "
        f"got exit={result.returncode} stderr={result.stderr!r}"
    )


def test_git_loopy_outside_git_repo_fails_cleanly(tmp_path) -> None:
    """``git-loopy`` run outside a git repo exits non-zero with a clean message.

    Verifies the early ``resolve_repo_root()`` failure path fires before
    we import the loop module / pricing / Rich.
    """
    # tmp_path is fresh and has no git repo.
    result = subprocess.run(
        _git_loopy_command(),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode != 0, (
        f"git-loopy should fail outside a git repo; "
        f"got exit 0 with stdout={result.stdout!r}"
    )
    # The error message must be friendly, not a traceback.
    assert "Traceback" not in result.stderr, (
        f"expected friendly error, got traceback:\n{result.stderr}"
    )
    assert "git" in result.stderr.lower(), (
        f"expected mention of git in stderr; stderr was:\n{result.stderr}"
    )


def test_git_loopy_no_git_loopy_folder_runs_off_packaged_prompt(
    tmp_path, monkeypatch, offline_empty_pool
) -> None:
    """A repo with no ``git-loopy/`` folder runs off the packaged default prompt.

    This is the "run from anywhere" contract (issue #52, ADR-0006): prompt
    resolution falls through project > global > **packaged default**, so a bare
    run in an unrelated repo no longer aborts on a missing prompt file. Driven
    with ``ISSUE_SOURCE=prds`` (no ``prds/`` dir -> empty pool) so the run
    reaches the clean empty-pool exit 0 deterministically, proving prompt
    resolution succeeded off the packaged default with zero setup. Naming
    ``unselected`` keeps that legacy path; a nameless local Run refuses.
    """
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "AGENTS.md").write_text(
        "## Feedback loops\n\n"
        "| Loop | Command |\n"
        "| --- | --- |\n"
        "| Tests | `uv run pytest` |\n",
        encoding="utf-8",
    )
    # Deliberately no git-loopy/ directory: force the packaged-default fallback.
    monkeypatch.setenv("GIT_LOOPY_ISSUE_SOURCE", "prds")
    monkeypatch.setenv("GIT_LOOPY_ROUTE_POLICY", "unselected")
    result = subprocess.run(
        _git_loopy_command(),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        # Non-interactive stdin: with no config.toml anywhere this bare run would
        # otherwise auto-run the first-run `init` wizard on a TTY (#55). DEVNULL
        # keeps the smoke run deterministic (never prompts) wherever pytest runs.
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode == 0, (
        "a repo with no git-loopy/ folder should run off the packaged default "
        f"prompt and exit 0 on an empty PRDs pool; got exit={result.returncode} "
        f"stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    # And crucially, it must NOT have failed on prompt resolution.
    assert "prompt" not in result.stderr.lower(), (
        "the packaged default should satisfy prompt resolution with no "
        f"git-loopy/ folder; stderr was:\n{result.stderr}"
    )


def test_disabled_otel_does_not_import_opentelemetry() -> None:
    """OTel posture: with telemetry disabled, ``opentelemetry`` MUST NOT
    appear in ``sys.modules`` after importing the full git-loopy surface.

    This is the load-bearing contract for issue #12: the ``[otel]`` extra
    is opt-in. Operators who haven't installed it (or who haven't set
    ``GIT_LOOPY_OTEL_ENABLED`` / ``OTEL_EXPORTER_OTLP_ENDPOINT``) MUST never
    pay the OTel import cost — and crucially, MUST NOT trip an
    ``ImportError`` traceback at module-load time on the base install.

    Asserted by spawning a fresh Python subprocess (with both env vars
    unset) that imports ``git_loopy.loop`` (the heaviest module that
    touches the telemetry seam) and the telemetry seam itself, then
    exits zero iff ``opentelemetry`` is absent from ``sys.modules``.
    """
    script = (
        "import os, sys\n"
        # Belt-and-braces: ensure no env-var hint that would enable OTel.
        "os.environ.pop('GIT_LOOPY_OTEL_ENABLED', None)\n"
        "os.environ.pop('OTEL_EXPORTER_OTLP_ENDPOINT', None)\n"
        "import git_loopy.loop  # noqa: F401\n"
        "import git_loopy.telemetry.otel  # noqa: F401\n"
        "from git_loopy.telemetry import otel\n"
        # Exercise the public seam — these MUST NOT import opentelemetry
        # when the seam is disabled.
        "assert otel.is_enabled() is False\n"
        "assert otel.build_sdk_telemetry_config() is None\n"
        "with otel.span('smoke') as s:\n"
        "    s.set_attribute('k', 'v')\n"
        "otel.force_flush()\n"
        "leaked = [m for m in sys.modules if m == 'opentelemetry' "
        "or m.startswith('opentelemetry.')]\n"
        "if leaked:\n"
        "    print('LEAK: ' + ','.join(leaked))\n"
        "    sys.exit(2)\n"
        "print('OK')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={
            # Inherit just enough to find the venv; explicitly drop the
            # OTel env vars in case the host shell has them set.
            **{
                k: v
                for k, v in __import__("os").environ.items()
                if k not in ("GIT_LOOPY_OTEL_ENABLED", "OTEL_EXPORTER_OTLP_ENDPOINT")
            },
        },
    )
    assert result.returncode == 0, (
        f"expected exit 0 with 'OK'; got exit {result.returncode}\n"
        f"stdout={result.stdout!r}\n"
        f"stderr={result.stderr!r}"
    )
    assert "OK" in result.stdout, (
        f"expected 'OK' in stdout; got stdout={result.stdout!r}"
    )
    assert "LEAK" not in result.stdout, (
        f"opentelemetry leaked into sys.modules even when disabled:\n"
        f"{result.stdout}"
    )
