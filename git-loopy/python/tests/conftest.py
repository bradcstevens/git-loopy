"""Shared pytest fixtures for the git-loopy test suite.

Two autouse fixtures here, and both exist to stop a test reading something real.

The first isolates the **global** persisted-Config scope
(issue #51, ADR-0006). Once :func:`git_loopy.cli.main` loads
``$XDG_CONFIG_HOME/git-loopy/config.toml`` (or ``$HOME/.config/...``), any test
that drives ``main`` — in-process *or* via the console-script subprocess — could
otherwise read the developer's real global ``config.toml`` and see
non-deterministic values. Pointing ``$XDG_CONFIG_HOME`` at a fresh empty
directory guarantees the global scope resolves to "no config" unless a test
opts in by writing one there.

``monkeypatch.setenv`` mutates the real ``os.environ``, so the isolation is
inherited by the smoke suite's ``subprocess`` invocations as well.

The second closes the network. Since ADR-0025 git-loopy installs its Skill
catalog from an external repository at setup and at the start of every Run, so a
test that drives either one would otherwise clone from GitHub — slow, flaky,
and silently different depending on who is running it. Acquisition from a
``file://`` remote stays open, because that is how the acquisition and install
suites build a real upstream in a temporary directory.
"""

from __future__ import annotations

import importlib
import os
import time
from collections.abc import Iterator
from functools import partial
from pathlib import Path

import pytest

from git_loopy import model_listing, sdk_feed, skill_install
from git_loopy.skill_source import SkillSourceError, SkillSourcePin
from tests.profile_fixtures import seed_profile_install


# The suite's fixtures build many real git repositories and subprocesses across
# thousands of tests. A host whose default soft ``RLIMIT_NOFILE`` is low (256 is
# the common macOS shell default) can start failing teardown with ``OSError:
# [Errno 24] Too many open files`` partway through the run, for a reason that
# has nothing to do with what any test asserts. Raising the soft limit toward
# the hard limit once, at import time, removes that host-dependent ceiling so
# the Python suite Feedback loop (AGENTS.md) behaves the same regardless of the
# shell's ambient ulimit.
_MINIMUM_OPEN_FILE_CEILING = 8192


def _raised_open_file_ceiling(soft: int, hard: int, *, rlim_infinity: int) -> int | None:
    """Return the soft ``RLIMIT_NOFILE`` to request, or ``None`` if none is needed.

    An unbounded hard limit (``RLIM_INFINITY``) is capped to
    :data:`_MINIMUM_OPEN_FILE_CEILING` rather than requested as-is, since a
    literally unlimited soft limit is not a value most platforms accept.
    """
    target = _MINIMUM_OPEN_FILE_CEILING if hard == rlim_infinity else hard
    if soft >= target:
        return None
    return target


_UNRESOLVED = object()  # sentinel: "resolve the real `resource` module"


def _raise_open_file_limit(*, resource_module: object = _UNRESOLVED) -> None:
    """Raise this process's file-descriptor ceiling toward its hard limit.

    Best-effort and silent: Windows has no ``resource`` module, and a host that
    refuses the raise (a sandbox pinning the hard limit, say) is left exactly
    as it was rather than failing every test that imports this module.
    ``resource_module`` is an injection seam for tests; production always
    resolves the real module.
    """
    resource = resource_module
    if resource is _UNRESOLVED:
        try:
            import resource  # type: ignore[no-redef]
        except ImportError:  # pragma: no cover - resource is POSIX-only
            return
    if resource is None:
        return
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    target = _raised_open_file_ceiling(soft, hard, rlim_infinity=resource.RLIM_INFINITY)
    if target is None:
        return
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
    except (ValueError, OSError):
        pass


_raise_open_file_limit()


_RUN_TEST_MODULES = frozenset(
    {
        "test_conformance.py",
        "test_contribution_events_gate.py",
        "test_iteration_end_to_end.py",
        "test_loop_parallel.py",
        "test_account_run.py",
        "test_membership_cadence.py",
        "test_integration_gate_conformance.py",
        "test_parallel_publication.py",
        "test_publication_reconciliation.py",
        "test_lane_checkpoints.py",
        "test_rate_card_run_start.py",
        "test_recorded_setup_flow.py",
        "test_routing_durability_conformance.py",
        "test_routing_effort_conformance.py",
        "test_routing_pool_conformance.py",
        "test_routing_retry_conformance.py",
        "test_saved_routing_consumption.py",
        "test_attach_command.py",
        "test_stop_command.py",
        "test_sweep_run_start.py",
        "test_sandbox_run.py",
    }
)


@pytest.fixture(autouse=True)
def _keep_in_process_cli_tests_in_pytest(monkeypatch: pytest.MonkeyPatch) -> None:
    """Native Host yield proofs opt in inside disposable subprocesses instead."""
    monkeypatch.setenv("GIT_LOOPY_HOST_YIELD", "none")


@pytest.fixture(autouse=True)
def _isolate_global_config(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point ``$XDG_CONFIG_HOME`` at an empty dir so no real global config leaks."""
    empty = tmp_path_factory.mktemp("xdg-config-home")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(empty))


@pytest.fixture(autouse=True)
def _isolate_copilot_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run preflight must never probe a real operator's sandbox CA (#859)."""
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "copilot-home"))


@pytest.fixture(autouse=True)
def _declare_sandbox_off_for_run_tests(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy Run fakes have no management RPCs; Sandbox tests supply those."""
    if request.path.name not in _RUN_TEST_MODULES or request.path.name == "test_sandbox_run.py":
        return

    async def disabled(_client, *, residence="local"):
        assert residence == "local", "remote Runs must exercise required Sandbox preflight"
        return None

    monkeypatch.setattr(
        importlib.import_module("git_loopy.loop"), "resolve_run_sandbox", disabled,
    )


@pytest.fixture(autouse=True)
def _refuse_remote_skill_acquisition(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly, rather than clone, if a test reaches for the real upstream."""
    real = skill_install.acquire_skill_source

    def _guarded(pin: SkillSourcePin, destination: object) -> object:
        if not pin.url.startswith("file://"):
            raise SkillSourceError(
                f"a test tried to acquire {pin.url}; the suite never reaches the "
                "network. Inject a catalog (`installed_skills=` / a fake "
                "`refresh_installed_catalog`) or build a `file://` upstream."
            )
        return real(pin, destination)  # type: ignore[arg-type]

    monkeypatch.setattr(skill_install, "acquire_skill_source", _guarded)


@pytest.fixture
def installed_execution_profiles() -> Path:
    """Synthetic installed profiles; no acquisition or edit to the real install."""
    catalog = seed_profile_install(os.environ, ("tdd",))
    assert catalog.profile_root is not None
    return catalog.profile_root


@pytest.fixture(autouse=True)
def _refuse_live_sdk_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if a test asks the corporate feed without an injected fetch.

    The SDK-feed report reaches the network, which is why it is not a feedback
    loop. The suite proves the verdict offline; a forgotten injection must not
    become a live request.
    """
    real = sdk_feed.fetch_simple_index

    def _guarded(url: str, *, opener: object = None) -> str:
        if opener is None:
            raise sdk_feed.SdkFeedError(
                f"a test tried to read {url}; the suite never reaches the "
                "network. Inject fetch= or an opener."
            )
        return real(url, opener=opener)  # type: ignore[arg-type]

    monkeypatch.setattr(sdk_feed, "fetch_simple_index", _guarded)


@pytest.fixture(autouse=True)
def _refuse_live_model_listing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the fetch, rather than spawn the harness, if a test lists models live.

    Since #331 every **Run** resolves its **Rate card** from a live
    ``models.list``. The real fetch starts a Copilot client, which spawns the
    pinned CLI and authenticates — slow, flaky, and dependent on who is running
    it. Failing it here also exercises the honest default: a **Run** with no
    reachable listing starts normally and declares the rate-card **Insight
    capability** ``false``. A test that wants a card injects
    ``LiveModelListing(fetch=...)``.
    """

    async def _refuse():
        raise RuntimeError(
            "a test tried to list models live; the suite never spawns the "
            "harness. Inject a LiveModelListing(fetch=...) instead."
        )

    monkeypatch.setattr(model_listing, "fetch_live_models", _refuse)


@pytest.fixture(autouse=True)
def _declare_external_tools_for_run_tests(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve fake Run tools without relying on the developer's installed CLI."""
    if request.path.name not in _RUN_TEST_MODULES:
        return
    loop = importlib.import_module("git_loopy.loop")
    monkeypatch.setattr(
        loop,
        "resolve_run_environment_preflight",
        partial(
            loop.resolve_run_environment_preflight,
            executable_finder=lambda name: str(tmp_path / "tools" / name),
        ),
    )


@pytest.fixture(autouse=True)
def _declare_runnable_feedback_loop_for_run_tests(
    request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    """Give every synthetic Run repository the Integration contract it requires."""
    if request.path.name not in _RUN_TEST_MODULES:
        return
    (tmp_path / "AGENTS.md").write_text(
        "## Feedback loops\n\n"
        "| Loop | Command |\n"
        "| --- | --- |\n"
        "| Tests | `uv run pytest` |\n",
        encoding="utf-8",
    )


@pytest.fixture(autouse=True)
def _close_the_tracker_label_read(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Close the last wire a Run preflight reaches for: the tracker's labels.

    Since #519 every github-source Run reads the repository's labels at
    preflight to check the vocabulary it needs is present, through
    :func:`git_loopy.loop._make_label_client`. Left alone that runs ``gh`` in the
    process cwd — this checkout — so a Run test would read real labels and pass
    for a reason that has nothing to do with the test.

    Unconditional rather than allow-listed, in the shape of
    :func:`_refuse_remote_skill_acquisition` above: a module that drives a Run
    without being listed in :data:`_RUN_TEST_MODULES` fails loudly and says what
    to do, instead of quietly succeeding on whoever's machine has ``gh``
    authenticated.
    """
    from git_loopy import labels

    class _StockedTracker:
        """The vocabulary a synthetic Run repository is entitled to assume."""

        def label_catalog(self) -> list[labels.TrackerLabel]:
            return [
                labels.TrackerLabel(spec.name, spec.color, spec.description)
                for spec in labels.read_tracker_vocabulary(None)
            ]

    class _RefusedTracker:
        def label_catalog(self) -> list[labels.TrackerLabel]:
            raise AssertionError(
                f"{request.path.name} drove a Run that read the tracker's labels; "
                "the suite never reaches the network. Add the module to "
                "tests/conftest.py's _RUN_TEST_MODULES, or inject a label client."
            )

    monkeypatch.setattr(
        importlib.import_module("git_loopy.loop"),
        "_make_label_client",
        _StockedTracker if request.path.name in _RUN_TEST_MODULES else _RefusedTracker,
    )


@pytest.fixture(autouse=True)
def installed_skill_catalog(
    _isolate_global_config: None, monkeypatch: pytest.MonkeyPatch
) -> "skill_install.InstalledCatalog":
    """An already-installed Skill catalog, for every test that drives setup or a Run.

    In an unbuilt editable checkout ``git_loopy/_catalog_snapshot/`` is absent by
    design (no working-tree fallback). This fixture injects the synthetic target
    at the normal ``read_expected_catalog_target`` boundary and seeds a matching
    install inside the isolated ``$XDG_CONFIG_HOME`` so downstream discovery,
    preflight, and exposure run for real. ``test_catalog_snapshot.py`` exercises
    the unpatched ``read_expected_catalog_target`` / ``load_packaged_snapshot``
    seams directly and via built wheels.
    """
    from git_loopy import doctorcmd
    from git_loopy.skill_source import read_skill_source_pin

    pin = read_skill_source_pin()
    real_read_expected = skill_install.read_expected_catalog_target
    catalog = seed_profile_install(os.environ)
    outcome = skill_install.RefreshOutcome(
        catalog=catalog, action=skill_install.ACTION_CURRENT
    )

    def _refresh(*, env=None, **_kwargs: object) -> skill_install.RefreshOutcome:
        environment = os.environ if env is None else env
        if skill_install.installed_catalog_dir(environment) != catalog.root:
            return skill_install.RefreshOutcome(
                catalog=seed_profile_install(environment), action=skill_install.ACTION_CURRENT,
            )
        return outcome

    monkeypatch.setattr(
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
    monkeypatch.setattr(
        doctorcmd,
        "read_expected_catalog_target",
        lambda snapshot_root=None, *, expected_release_version=None: (
            skill_install.read_expected_catalog_target(
                snapshot_root,
                expected_release_version=expected_release_version,
            )
        ),
    )

    for module_name in ("git_loopy.init", "git_loopy.loop"):
        module = importlib.import_module(module_name)
        monkeypatch.setattr(module, "refresh_installed_catalog", _refresh)
    return catalog


@pytest.fixture
def denver_viewer(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Pin the viewing machine to ``America/Denver`` for one test.

    Viewer-local timestamps (#597, ADR-0058) are only assertable to the exact
    character if the test controls the zone the viewing machine reports. Denver
    is the zone the ticket's own reproduction used, and it observes DST, so the
    same fixture proves the summer and winter offsets are resolved per instant
    rather than once.
    """
    if not hasattr(time, "tzset"):  # pragma: no cover - POSIX hosts have it
        pytest.skip("this host cannot pin a local timezone")
    monkeypatch.setenv("TZ", "America/Denver")
    time.tzset()
    try:
        yield
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.fixture
def zoneless_viewer(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Pin the viewing machine to a zone it cannot resolve, for one test.

    The counterpart to :func:`denver_viewer` (#597, ADR-0058). A viewing
    machine whose zone does not resolve still has to render a readback, and the
    one thing it may not do is print UTC as though it were the operator's own
    wall clock. Pinning the failure through ``TZ`` reaches that path the way a
    real host does, rather than by stubbing the conversion so it raises.
    """
    if not hasattr(time, "tzset"):  # pragma: no cover - POSIX hosts have it
        pytest.skip("this host cannot pin a local timezone")
    monkeypatch.setenv("TZ", "Not/AZone")
    time.tzset()
    try:
        yield
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.fixture(autouse=True)
def _detach_run_log_bridge() -> Iterator[None]:
    """Drop the Runner-module bridge a test's Run log installed (#903).

    The bridge is process-wide, so left in place it would forward a later
    test's module warnings into an earlier test's Run log and its captured
    stderr.
    """
    yield
    import logging

    from git_loopy import persist

    parent = logging.getLogger(persist._RUN_LOG_BRIDGE_PARENT)
    for handler in list(parent.handlers):
        if isinstance(handler, persist._RunLogBridge):
            parent.removeHandler(handler)
