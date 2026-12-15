"""End-to-end integration tests for Parallel mode (#219, ADR-0008/0009/0020).

Drives the Rolling-dispatch orchestrator (retiring the Wave barrier, #306)
through the public :func:`git_loopy.loop.run` seam with the SDK + git / gh /
gate seams faked, asserting the **observable effects** of concurrent isolated
execution — one worktree + branch per Lane created under the common git dir,
each session pinned to its Lane's worktree via ``working_directory``,
per-Lane commits landing on Lane branches, and a Lane's worktree torn down
the moment ITS OWN contribution finishes (never waiting on any other Lane) —
not internal call ordering.

Focused seam tests complement those Runs where the claim is only a formatter,
Event-ingest transformation or composed eligibility predicate.

The fakes here (unlike the serial ``test_iteration_end_to_end`` client) record
the per-session ``working_directory`` and route each Lane's simulated agent
commit to the *right* worktree's child :class:`~tests.fakes.FakeGitClient`, so
the test can prove per-Lane isolation. As each Lane contribution finishes,
**Integration** (#62, #307) merges its branch in a **private Integration
stage** worktree in ascending issue-number order (serialized across
concurrently-admitted contributions via an internal lock, never blocking any
OTHER Lane's setup or session), gates it *there* via the injected
:class:`~git_loopy.gate.GateRunner`, and only a green stage is published to
base and its issue closed with the serial closure semantics (ADR-0020); a red
or conflicting stage never touches base and is handed to bounded
auto-resolution before falling back to a serial Iteration.

**A single eligible ``parallel-safe`` issue starts a Lane immediately**
(#219 §1.4) — the retired Wave's ">= 2 eligible" threshold is gone; see
:func:`test_parallel_single_eligible_issue_starts_lane_immediately`.

**No barrier — continuous refill (#219 §1.3, criteria #2/#3).** A finished
Lane's slot becomes available for refill the instant its contribution is
admitted or terminates, without waiting for any other Lane; one Lane's
worktree setup may freely overlap another Lane's agent session. See
:func:`test_parallel_lane_refills_without_waiting_for_sibling` and
:func:`test_parallel_lane_cap_never_exceeded_under_bursty_refill`.

**Integration is serialized and costs no Lane (#219 §4.11, #307 criteria
#4/#8).** At most one contribution is ever being integrated — a private
**Integration stage** is cut from base and published back to it on the strength
of base not moving in between, so a second concurrent Integration would publish
a result verified against a base that no longer exists. Recovery, meanwhile,
occupies no **Lane**: a contribution's Lane frees at admission and refills while
its bounded auto-resolution sessions are still in flight. See
:func:`test_parallel_integration_never_overlaps_another_contribution` and
:func:`test_parallel_auto_resolution_does_not_consume_the_lane_cap`.

**Membership is never authority (#219 §2.10).** Candidate discovery reads the
cheap **Pool** membership cache and pays the authoritative per-issue read only
at pickup; a candidate that fails that read costs no **Lane** and no
``max_iterations`` unit. See
:func:`test_parallel_stale_candidate_never_consumes_a_lane`.

**Per-Lane Checkpoint (ADR-0004).** A Lane whose agent leaves the tree dirty is
Checkpointed in *its own* worktree, on its own branch, attributed to its own
issue — never on the shared main worktree. See
:func:`test_parallel_lane_checkpoint_commits_in_its_own_worktree`.

**Drain-everything (#67, ADR-0008).** A Parallel run interleaves Lane work for
the ``parallel-safe`` issues with serial Iterations for every other
``ready-for-agent`` issue, in one run, draining all eligible work. Under
Rolling dispatch the shared Strike machine reacts once per **finalized Lane
contribution** (not once per round, since there is no round) — see
:func:`test_parallel_run_drains_lanes_then_serial_in_one_run`. The other
direction — a **serial-required** issue's latch releasing so held-back
Parallel-safe work refills a Lane, with the serial Iteration owning base alone
while it runs — is
:func:`test_parallel_lanes_resume_refilling_after_an_interleaved_serial_iteration`.

**Truthful termination (#308, #219 §2.13, §7.7).** A **Pool** the Run could not
fully read is not an empty Pool, and the serial-required half is only ever
visible to the driver's own reading of it — see
:func:`test_parallel_never_ends_empty_on_a_partial_pool_read`. The Strike
machine is shared with serial Iterations, so a serial Iteration reaching its
limit latches the same drain-confirmed abort a Lane contribution does — see
:func:`test_parallel_serial_iteration_strike_abort_stops_the_run_stuck`.

**Bounded adaptive Lane concurrency (#309, #219 §6).** The configured **Lane
cap** is a safety ceiling, not a utilization promise: under sustained
**Integration** backpressure, API rate limiting, AI-credit burn, or host/setup
pressure the Run narrows its own **Effective Lane limit** and says which signal
governed, and an operator who turns adaptation off keeps the static-safe
``min(cap, 3)`` however hard the same telemetry is throttled. See
:func:`test_parallel_narrows_lane_concurrency_under_sustained_rate_limits` and
:func:`test_parallel_with_adaptation_disabled_never_moves_the_lane_limit`.

**Per-Lane worktree setup (#65, ADR-0008).** Before a Lane's session starts the
runner prepares its worktree via the injected
:class:`~git_loopy.worktree.WorktreeSetup` (``GIT_LOOPY_WORKTREE_SETUP`` or a
best-effort auto-detect); the setup runs once per Lane creation, before that
Lane's session, and a failure is surfaced (in the diagnostics log) rather than
aborting the Lane: see the ``test_parallel_*worktree_setup*`` tests.
"""

from __future__ import annotations

import asyncio
import inspect
import itertools
import json
import logging
import re
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from dataclasses import replace as dataclass_replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

import pytest
from copilot.generated.session_events import (
    AssistantMessageData,
    AssistantUsageData,
    SessionEvent,
    SessionEventType,
    SessionUsageInfoData,
)

from git_loopy import gh as gh_module
from git_loopy import git as git_module
from git_loopy import cli as cli_module
from git_loopy import loop as loop_module
from git_loopy import rolling_pressure
from git_loopy import rolling_scheduler
from git_loopy.attempt_lifecycle import AttemptState
from git_loopy.config import RunConfig
from git_loopy.execution_host import (
    ContributionFailure,
    ContributionOutcome,
    ContributionRequest,
    ContributionSuccess,
    HostPreflight,
    IsolationGrade,
    Placement,
)
from git_loopy.gate import LoopFailure
from git_loopy.interactive.state import LiveRunState, issue_detail, queue_rows
from git_loopy.issue_lease import lease_ref
from git_loopy.readiness import BlockedByRead, BlockerNode
from git_loopy.release_version import (
    RELEASE_VERSION_PATHS,
    ReleaseLine,
    read_runtime_release_version,
    validate_repository_release_version,
)
from git_loopy.session_outcome import (
    SessionOutcome,
    SessionOutcomeRecord,
    SessionTermination,
)
from git_loopy.skill_catalog import build_skill_catalog
from git_loopy import dynamic_route
from git_loopy import static_route
from git_loopy.static_route import RoutePolicy
from git_loopy.sources import Pickup, PoolCandidate
from git_loopy.staircase import Candidate, PriceStaircase
from git_loopy.wrapper import (
    CHECKPOINT_TRAILER_KEY,
    CLOSE_KEYWORD_RE,
    checkpoint_message,
)
from git_loopy.worktree import SetupResult
from git_loopy import persist as persist_module
from git_loopy.route_publication import RouteDeliveryError
from tests.fakes import FakeGateRunner, FakeGitClient, FakeGitHubClient


@pytest.fixture(autouse=True)
def _declare_two_local_lane_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep local-host capacity explicit in tests that exercise scheduler shape."""
    monkeypatch.setattr(
        loop_module.execution_host_module,
        "local_execution_host_capacity",
        lambda: 2,
    )


EXPECTED_RELEASE_VERSION = json.loads(
    (
        Path(__file__).parents[2] / "conformance" / "release-version.json"
    ).read_text(encoding="utf-8")
)["expected_release_version"]

_ROUTING_RESOLUTION = json.loads(
    (Path(__file__).parents[2] / "conformance" / "routing-resolution.json").read_text(
        encoding="utf-8"
    )
)
_EXECUTION_HOST_REFUSAL = _ROUTING_RESOLUTION["execution_host_refusal"]
_EXECUTION_HOST_REPORT = _ROUTING_RESOLUTION["execution_host_report"]


# ---------------------------------------------------------------------------
# Parallel-aware SDK fakes — record working_directory + route per-Lane commits.
# ---------------------------------------------------------------------------


def _is_serial_directory(directory: str | None) -> bool:
    return directory is not None and Path(directory).parent.name == "serial"


class _ParallelFakeSession:
    """A per-Lane SDK session stub pinned to one worktree.

    ``send_and_wait`` models the Lane's agent committing *into its own
    worktree* — it looks the live child :class:`FakeGitClient` up on the parent
    fake by ``working_directory`` and advances that Lane's log — so per-Lane
    commit accounting sees exactly that Lane's commit and no other. Serial
    Iterations likewise commit in their own Issue clone.
    """

    def __init__(
        self,
        *,
        on_event: Callable[[SessionEvent], None] | None,
        working_directory: str | None,
        fake_git: FakeGitClient,
        scripted_events: list[SessionEvent],
        serial_closes: bool = False,
    ) -> None:
        self._on_event = on_event
        self._working_directory = working_directory
        self._fake_git = fake_git
        self._scripted_events = scripted_events
        self._serial_closes = serial_closes
        self.session_id = f"fake-session-{working_directory}"
        self.send_and_wait_calls: list[tuple[str, float]] = []

    async def send_and_wait(
        self, prompt: str, *, timeout: float = 60.0, **_extra: Any
    ) -> SessionEvent | None:
        self.send_and_wait_calls.append((prompt, timeout))
        assert self._working_directory is not None
        target = self._fake_git.worktree_client(Path(self._working_directory))
        assert target is not None
        if not _is_serial_directory(self._working_directory):
            # The Lane's agent commit references its issue so the reused serial
            # closure path fires at Integration. The worktree dir is named
            # ``issue-<N>`` (see ``_issue_clone_path``), so parse N from it.
            ref = Path(self._working_directory).name.removeprefix("issue-")
            body = f"Closes #{ref}"
        else:
            # The serial-fallback agent "picks one" issue and closes it. Parse
            # the pool from the rendered ``=== Issue #N:`` block HEADERS only
            # (never the Previous-commits block, which can carry a stale
            # ``Closes #N``), pick the lowest, and reference it so the reused
            # serial closure path fires — enough to drain a plain
            # ``ready-for-agent`` issue and let a multi-round run reach an empty
            # pool. Opt-in so the no-progress serial fakes keep their behaviour.
            body = ""
            if self._serial_closes:
                refs = [
                    int(n) for n in re.findall(r"=== Issue #(\d+):", prompt)
                ]
                if refs:
                    body = f"Closes #{min(refs)}"
        target.simulate_agent_commit(
            subject="feat(lane): implement issue",
            body=body,
        )
        last: SessionEvent | None = None
        for evt in self._scripted_events:
            if self._on_event is not None:
                self._on_event(evt)
            last = evt
        return last

    async def disconnect(self) -> None:
        return None


class _ParallelFakeClient:
    """One long-lived client hosting N concurrent Lane sessions (in-process).

    Records every ``create_session`` call's ``working_directory`` (the seam
    the loop pins each Lane to its worktree with) and hands back a
    :class:`_ParallelFakeSession` bound to it. Subclasses override
    :attr:`_session_cls` to change what an agent session *does* without
    restating this bookkeeping.
    """

    _session_cls: type[_ParallelFakeSession] = _ParallelFakeSession

    def __init__(
        self,
        *,
        fake_git: FakeGitClient,
        scripted_events: list[SessionEvent],
        serial_closes: bool = False,
    ) -> None:
        self._fake_git = fake_git
        self._scripted_events = scripted_events
        self._serial_closes = serial_closes
        self.create_calls: list[dict[str, Any]] = []
        self.created: list[_ParallelFakeSession] = []
        self.start_call_count = 0
        self.stop_call_count = 0

    async def start(self) -> None:
        self.start_call_count += 1

    async def create_session(
        self,
        *,
        on_permission_request: Any,
        on_event: Callable[[SessionEvent], None] | None = None,
        on_user_input_request: Any = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        working_directory: str | None = None,
        **extra: Any,
    ) -> _ParallelFakeSession:
        self.create_calls.append(
            {
                "working_directory": working_directory,
                "model": model,
                "reasoning_effort": reasoning_effort,
                **extra,
            }
        )
        session = self._session_cls(
            on_event=on_event,
            working_directory=working_directory,
            fake_git=self._fake_git,
            scripted_events=self._scripted_events,
            serial_closes=self._serial_closes,
        )
        self.created.append(session)
        return session

    async def stop(self) -> None:
        self.stop_call_count += 1


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _usage_event(model: str) -> SessionEvent:
    return SessionEvent(
        data=AssistantUsageData(
            input_tokens=100, output_tokens=50, model=model
        ),
        id=uuid4(),
        timestamp=datetime(2026, 5, 16, tzinfo=timezone.utc),
        type=SessionEventType.ASSISTANT_USAGE,
    )


_AFK_BODY = (
    "## Parent\n#49\n\n## What to build\nthing\n\n## Acceptance criteria\nbar"
)


def _no_more_tasks_event() -> SessionEvent:
    """An Agent turn carrying the **NMT sentinel**, charged like every ending."""
    return SessionEvent(
        data=AssistantMessageData(
            content=(
                "nothing here is workable.\n<promise>NO MORE TASKS</promise>"
            ),
            message_id="nmt",
        ),
        id=uuid4(),
        timestamp=datetime(2026, 5, 16, tzinfo=timezone.utc),
        type=SessionEventType.ASSISTANT_MESSAGE,
    )


@pytest.fixture(autouse=True)
def _stub_run_skill_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    async def discover(_client: object, **kwargs: object):
        return build_skill_catalog(
            (),
            repo_root=Path(str(kwargs["repo_root"])),
            installed_skills_dir=Path(str(kwargs["installed_skills_dir"])),
        )

    monkeypatch.setattr(loop_module, "_discover_skill_catalog", discover)


def _make_issue(
    number: int,
    *,
    labels: list[str],
    body: str = _AFK_BODY,
    blocked_by: BlockedByRead | None = None,
) -> gh_module.Issue:
    return gh_module.Issue(
        number=number,
        title=f"Test issue {number}",
        body=body,
        labels=labels,
        state="OPEN",
        url=f"https://github.com/x/y/issues/{number}",
        comments=(),
        blocked_by=blocked_by
        if blocked_by is not None
        else BlockedByRead(total_count=0),
    )


def _logged_events(tmp_path: Path) -> list[dict[str, Any]]:
    logs_dir = tmp_path / ".git-loopy" / "logs"
    lines = (
        next(logs_dir.glob("*.jsonl"))
        .read_text(encoding="utf-8")
        .splitlines()
    )
    return [json.loads(raw) for raw in lines]


def _work_finished(tmp_path: Path) -> list[dict[str, Any]]:
    """The Run's ``wrapper.contribution.work_finished`` records (#681)."""
    return [
        event
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.contribution.work_finished"
    ]


def _run_id(tmp_path: Path) -> str:
    """Recover the run's ULID from the logged event envelopes.

    Every event carries ``run_id`` (see ``events._envelope``), so the Lane /
    integration branch names a test needs to assert on can be reconstructed via
    ``git.lane_branch_name`` / ``git.integration_branch_name`` without the test
    having to know the run id a priori.
    """
    return _logged_events(tmp_path)[0]["run_id"]


def _run_summary(tmp_path: Path) -> dict[str, Any]:
    runs_dir = tmp_path / ".git-loopy" / "runs"
    return json.loads(next(runs_dir.glob("*.json")).read_text(encoding="utf-8"))


def _lane_worktree_adds(fake_git: FakeGitClient) -> list[tuple[Path, str, str]]:
    """The **Lane** adds only, dropping Integration stages and serial clones.

    Under ADR-0020 every admitted **Lane contribution** also opens a private
    ``_IntegrationStage`` worktree (``.../integrate/issue-<N>``) to merge and
    gate in before base is published, so raw ``worktree_adds`` no longer counts
    Lanes. Filtering on the branch keeps these assertions about dispatch rather
    than about Integration's internals.
    """
    return [
        add for add in fake_git.worktree_adds
        if "/integrate/" not in add[1] and "/serial/" not in add[1]
    ]


def _lane_worktree_removes(fake_git: FakeGitClient) -> list[Path]:
    """The **Lane** worktree teardowns only (see :func:`_lane_worktree_adds`)."""
    return [
        p for p in fake_git.worktree_removes
        if "integrate" not in p.parts and p.parent.name != "serial"
    ]


def test_run_refuses_the_retired_lane_adaptation_environment_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#456: the removed toggle cannot silently become an ineffective no-op."""
    monkeypatch.setenv("GIT_LOOPY_LANE_ADAPT", "0")
    config = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(config)) == 1


def _capture_parallel_loops(monkeypatch) -> list["loop_module._ParallelLoop"]:
    """Hand a test the live Rolling driver, so it can gesture a **Stop** at it.

    The two Stop stages are a control surface the Dashboard drives, not
    something a Run reaches on its own, so a test that means to prove what a
    Stop does has to be able to press the key.
    """
    built: list[loop_module._ParallelLoop] = []
    real_parallel_loop = loop_module._ParallelLoop

    def capture(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(*args, **kwargs)
        built.append(instance)
        return instance

    monkeypatch.setattr(loop_module, "_ParallelLoop", capture)
    return built


def _lane_branch_deletes(fake_git: FakeGitClient) -> list[str]:
    """The **Lane** branch deletions only (see :func:`_lane_worktree_adds`).

    Every contribution's throwaway private Integration branch is reaped on every
    path, so a Lane branch's fate -- deleted on publication, kept as a
    breadcrumb otherwise -- is only readable with those filtered out.
    """
    return [b for b in fake_git.branch_deletes if "/integrate/" not in b]


def _wire_repo(
    tmp_path: Path,
    *,
    merge_conflicts: Sequence[int] = (),
    release_versions: Sequence[str] = (),
) -> FakeGitClient:
    (tmp_path / "git-loopy").mkdir(exist_ok=True)
    (tmp_path / "git-loopy" / "prompt.md").write_text(
        "You are the agent. Implement the AFK-ready issues.\n", encoding="utf-8"
    )
    (tmp_path / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    return FakeGitClient(
        tmp_path,
        commits=[
            git_module.Commit(
                sha="0000000000000000000000000000000000000001",
                subject="prior commit",
                body="",
                date="2026-05-16",
            )
        ],
        dirty=False,
        untracked=False,
        merge_conflicts=merge_conflicts,
        release_versions=release_versions,
    )


def _wire_release_distribution(root: Path, version: str = "1.2.3") -> None:
    (root / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    package_dir = root / "git-loopy" / "python" / "git_loopy"
    package_dir.mkdir(parents=True, exist_ok=True)
    (package_dir / "__init__.py").write_text(
        f'__version__ = "{version}"\n', encoding="utf-8"
    )
    (package_dir / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    (package_dir.parent / "pyproject.toml").write_text(
        f'[project]\nname = "git-loopy"\nversion = "{version}"\n',
        encoding="utf-8",
    )
    (package_dir.parent / "uv.lock").write_text(
        '\n'.join(
            (
                "[[package]]",
                'name = "git-loopy"',
                f'version = "{version.replace("-alpha.", "a")}"',
                'source = { editable = "." }',
                "",
            )
        ),
        encoding="utf-8",
    )
    tui_dir = root / "git-loopy" / "tui"
    tui_dir.mkdir()
    (tui_dir / "Cargo.toml").write_text(
        f'[package]\nname = "git-loopy-tui"\nversion = "{version}"\n',
        encoding="utf-8",
    )
    (tui_dir / "Cargo.lock").write_text(
        f'[[package]]\nname = "git-loopy-tui"\nversion = "{version}"\n',
        encoding="utf-8",
    )
    (tui_dir / "README.md").write_text(
        f'{{"name": "git-loopy-tui", "version": "{version}"}}\n',
        encoding="utf-8",
    )
    conformance_dir = root / "git-loopy" / "conformance"
    conformance_dir.mkdir()
    (conformance_dir / "release-version.json").write_text(
        json.dumps({
            "expected_release_version": version,
            "expected_python_distribution_version": version.replace("-alpha.", "a"),
        }) + "\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_parallel_run_dispatches_two_lanes(tmp_path, monkeypatch) -> None:
    """Two eligible Lanes run concurrently; Integration lands + closes both.

    Both issues carry ``ready-for-agent`` + ``parallel-safe``, so with
    host capacity 2, both start a Lane (#219 §1.4 — no "wait for a second
    issue" threshold; see also
    :func:`test_parallel_single_eligible_issue_starts_lane_immediately`).
    Asserts (observable effects only): one worktree + Lane branch per issue
    created under the common git directory, each session pinned to its Lane's
    worktree via ``working_directory``, each Lane's commit landing on its own
    branch, the worktrees torn down once each Lane's own contribution
    finishes, then Integration (#62) merging both green Lanes onto base and
    closing their issues in ascending issue-number order with the integrated
    branches deleted.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)

    fake_gate = FakeGateRunner()
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: fake_gate
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # Two Lanes dispatched concurrently, one session each.
    assert len(fake_client.created) == 2
    assert fake_client.stop_call_count == 1

    # One workspace + branch per Lane, created under this clone's common git
    # directory, one directory per issue.
    adds = _lane_worktree_adds(fake_git)
    assert len(adds) == 2, f"expected two Lane worktrees, got {adds}"
    add_paths = {p for (p, _b, _base) in adds}
    branches = sorted(b for (_p, b, _base) in adds)
    bases = {base for (_p, _b, base) in adds}
    assert all(base != "main" for base in bases)
    for path in add_paths:
        assert path.is_relative_to(tmp_path.parent / f"{tmp_path.name}.issue-clones")
        assert path.name.startswith("issue-")
    # Deterministic ``git-loopy/<run_id>/issue-<N>`` branch names, one run_id.
    assert branches[0].startswith("git-loopy/")
    assert branches[0].endswith("/issue-42")
    assert branches[1].endswith("/issue-43")
    run_segs = {b.split("/issue-")[0] for b in branches}
    assert len(run_segs) == 1, "all Lanes share one run_id branch prefix"

    # Each session is pinned to its Lane's worktree via working_directory,
    # and the set of pinned dirs equals the set of created worktrees.
    pinned = {c["working_directory"] for c in fake_client.create_calls}
    assert None not in pinned, "every Lane session is worktree-pinned"
    assert {Path(p) for p in pinned} == add_paths

    # Each Lane's commit advanced its OWN branch: two commit.recorded events.
    events = _logged_events(tmp_path)
    membership_reads = [
        event for event in events if event["type"] == "wrapper.pool.refreshed"
    ]
    assert len(membership_reads) == 1
    assert membership_reads[0]["issues"] == [42, 43]
    assert membership_reads[0]["iter"] is None
    assert not {
        "contribution_id",
        "issue",
        "lane_id",
        "lane_issue",
    }.intersection(membership_reads[0])
    assert events.index(membership_reads[0]) < next(
        index
        for index, event in enumerate(events)
        if event["type"] == "wrapper.contribution.start"
    )
    commit_events = [e for e in events if e["type"] == "wrapper.commit.recorded"]
    assert len(commit_events) == 2, (
        f"expected one commit per Lane, got {len(commit_events)}"
    )

    # Each Lane's worktree is torn down once its OWN contribution finishes
    # (no barrier — see `_run_lane_lifecycle`), and none are left live.
    assert len(_lane_worktree_removes(fake_git)) == 2
    assert set(_lane_worktree_removes(fake_git)) == add_paths
    assert fake_git.active_worktrees == []

    # Integration (#62) landed both green Lanes on base — base advanced past the
    # prior commit — and closed both issues via the serial closure path, in
    # ascending issue-number order.
    assert fake_git.head_sha() != "0000000000000000000000000000000000000001"
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [42, 43]
    # One wrapper.issue.closed event per landed + closed Lane, same order.
    auto_closes = [e for e in events if e["type"] == "wrapper.issue.closed"]
    assert [e["issue"] for e in auto_closes] == [42, 43]
    # Both integrated Lane branches deleted (breadcrumbs are for failures only),
    # alongside the throwaway private Integration branch each one was gated on.
    assert sorted(_lane_branch_deletes(fake_git)) == sorted(branches)


def test_parallel_lanes_open_sessions_with_per_issue_routed_model(
    tmp_path, monkeypatch
) -> None:
    """Each Lane resolves its own (model, effort) at Active-issue pickup (#148).

    A two-Lane Run where issue 42 carries ``task-type:docs`` — routed to
    ``gpt-6-luna @ medium`` by the run config's ``[routing]`` map — and issue 43
    is unlabelled (so it keeps the global default ``claude-opus-4.8 @ max``).
    Asserts, at the session-creation seam, that each Lane opens its session on
    ITS OWN resolved pair: Lanes resolve independently and never contend over a
    shared model choice.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42,
                labels=["ready-for-agent", "parallel-safe", "task-type:docs"],
            ),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("gpt-6-luna")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)

    fake_gate = FakeGateRunner()
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: fake_gate)

    cfg = RunConfig(
        model="claude-opus-4.8",
        reasoning_effort="max",
        routing={"docs": ("gpt-6-luna", "medium")},
        context_tier="long_context",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # Map each Lane's work-session create_session call by its worktree.
    by_dir = {
        Path(c["working_directory"]).name: c
        for c in fake_client.create_calls
        if c["working_directory"]
    }
    # The routed Lane (task-type:docs) opened on the routed (model, effort)...
    assert by_dir["issue-42"]["model"] == "gpt-6-luna"
    assert by_dir["issue-42"]["reasoning_effort"] == "medium"
    assert by_dir["issue-42"]["context_tier"] == "long_context"
    # ...while the unlabelled Lane opened on the global default.
    assert by_dir["issue-43"]["model"] == "claude-opus-4.8"
    assert by_dir["issue-43"]["reasoning_effort"] == "max"
    assert by_dir["issue-43"]["context_tier"] == "long_context"


def test_parallel_auto_resolution_session_reuses_lane_routed_model(
    tmp_path, monkeypatch, installed_execution_profiles,
) -> None:
    """A Lane's auto-resolution session reuses that Lane's routed pair (#148).

    Issue 42 (``task-type:docs`` -> ``gpt-5-mini @ medium``) goes red on its
    private Integration gate, so Integration runs a bounded auto-resolution
    agent for it in that same stage; that attempt is green and publishes. Asserts the auto-resolution
    session opened in 42's dedicated integration worktree used the SAME resolved
    ``(model, effort)`` the Lane resolved once at pickup — not the global
    default — so a Lane resolves its route exactly once.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42,
                labels=["ready-for-agent", "parallel-safe", "task-type:docs"],
            ),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("gpt-5-mini")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    # 42 is red on its initial landing, green on its first auto-resolution
    # attempt; 43 (default) is green on its first landing.
    monkeypatch.setattr(
        loop_module,
        "_make_gate_runner",
        lambda **_kwargs: FakeGateRunner(outcomes=[False, True], default=True),
    )

    cfg = RunConfig(
        model="claude-opus-4.8",
        reasoning_effort="max",
        routing={"docs": ("gpt-5-mini", "medium")},
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # The auto-resolution agent ran in 42's dedicated integration worktree on
    # the Lane's routed pair (never the global default).
    resolution_calls = [
        c
        for c in fake_client.create_calls
        if c["working_directory"] and "/integrate/" in c["working_directory"]
    ]
    assert resolution_calls, "expected an auto-resolution session for the Lane"
    assert all(
        call["memory"] == {"enabled": False} for call in fake_client.create_calls
    ), "Lane and Recovery sessions must both disable harness memory"
    for c in resolution_calls:
        assert c["working_directory"].endswith("/issue-42")
        assert c["model"] == "gpt-5-mini"
        assert c["reasoning_effort"] == "medium"
        assert c["agent"] == "docs"
    for call in fake_client.create_calls:
        expected = "docs" if call["working_directory"].endswith("/issue-42") else "implementation"
        assert call["agent"] == expected
        assert call["custom_agents"][0]["name"] == expected

    # Both issues still landed and closed.
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [42, 43]


def test_parallel_lane_with_an_unconfigured_canonical_task_type_uses_default(
    tmp_path, monkeypatch
) -> None:
    """A canonical key without a configured route uses the global default.

    Issue 42 carries ``task-type:chore``, one of the seven accepted keys, but
    this Run configures only ``docs``. The Lane therefore uses the global
    default without a routing diagnostic.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42,
                labels=["ready-for-agent", "parallel-safe", "task-type:chore"],
            ),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8",
        reasoning_effort="max",
        routing={"docs": ("gpt-5-mini", "medium")},
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # An accepted-but-unconfigured key is not a routing error.
    diag = _diag_log(tmp_path)
    assert "lane #42 routing:" not in diag
    # The unconfigured canonical key falls back to the gated global default.
    by_dir = {
        Path(c["working_directory"]).name: c
        for c in fake_client.create_calls
        if c["working_directory"]
    }
    assert by_dir["issue-42"]["model"] == "claude-opus-4.8"
    assert by_dir["issue-42"]["reasoning_effort"] == "max"


def test_ingested_remote_events_carry_the_actual_run_id() -> None:
    """A retry Lane's host saw ``<run>-attempt-N``; the stream is the Run's."""
    from types import SimpleNamespace

    dispatched: list[dict[str, Any]] = []
    stub = SimpleNamespace(
        _run_id="RUN1",
        _serial=SimpleNamespace(
            _emitter=SimpleNamespace(dispatch=dispatched.append),
            _observe_ingested_consumption=lambda _envelope: None,
        ),
    )
    contribution = SimpleNamespace(contribution_id="c1", lane_id=0, ref=42)

    loop_module._ParallelLoop._ingest_contribution_events(
        stub, contribution, [{"type": "x", "run_id": "RUN1-attempt-2"}]
    )

    assert dispatched[0]["run_id"] == "RUN1"


def test_parallel_lanes_stamp_events_with_lane_issue(tmp_path, monkeypatch) -> None:
    """Each Lane's streamed events carry the deterministic ``lane_issue`` (#66).

    The multi-active Dashboard (ADR-0008) folds each Lane's output by an
    explicit runner stamp rather than the ``<working issue=N>`` marker: the Lane
    session stamps its recorded events (here the per-turn ``usage.tokens``), and
    the runner stamps the per-Lane ``commit.recorded`` / ``auto_close`` emits.
    This pins that end-to-end — every per-Lane event names its issue.

    Under Rolling dispatch (#219, ADR-0020) a Lane contribution has no
    "round", so it never emits ``wrapper.iteration.start``/``.end`` (that
    would corrupt the single-slot rollup accumulator if two Lanes were
    in flight at once) — a known, deliberate scope limitation of #306; this
    test also pins that gap so a future rollup slice has a clear before/after.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    events = _logged_events(tmp_path)

    activations = [
        e for e in events if e["type"] == "wrapper.issue.activated"
    ]
    assert {e["issue"] for e in activations} == {42, 43}
    assert {e["binding_source"] for e in activations} == {"lane_pickup"}
    assert all(e["lane_issue"] == e["issue"] for e in activations)
    assert all(e["activated_at"] == e["ts"] for e in activations)

    # Each Lane's per-turn usage is session-stamped with its own issue (proving
    # the Lane session was created with ``issue_ref``).
    usage_events = [e for e in events if e["type"] == "usage.tokens"]
    assert usage_events, "expected per-Lane usage events"
    assert {e["lane_issue"] for e in usage_events} == {42, 43}

    # Each per-Lane commit is runner-stamped with its Lane's issue.
    commit_events = [e for e in events if e["type"] == "wrapper.commit.recorded"]
    assert {e["lane_issue"] for e in commit_events} == {42, 43}

    # Each landed closure is stamped, and the stamp matches the closed issue.
    auto_closes = [e for e in events if e["type"] == "wrapper.issue.closed"]
    assert auto_closes, "expected per-Lane closures"
    for e in auto_closes:
        assert e["lane_issue"] == e["issue"]

    # Run-scope envelopes stay unstamped.
    for e in events:
        if e["type"] in ("wrapper.run.start", "wrapper.run.end"):
            assert "lane_issue" not in e
    run_start = next(e for e in events if e["type"] == "wrapper.run.start")
    assert run_start["schema_version"] == 1
    assert run_start["release_version"] == EXPECTED_RELEASE_VERSION
    assert run_start["insight_capabilities"] == {
        "agent_output": True,
        "structured_agent_events": True,
        "token_usage": True,
        "context_window": True,
        "skill_consultation": True,
        "cost": True,
        # Run-scoped (#331): this Run reached no live model listing, so it holds
        # no Rate card. Declared `false` rather than omitted -- and beside a
        # `cost: True` it does not disturb, because nothing derives from a card.
        "rate_card": False,
        # Per-distribution (#411): this binary always publishes a Routing
        # resolution on a bound Pickup -- a `--model` pin makes the source
        # `defaulted_explicit_override` rather than silencing it -- so unlike
        # the card, the answer cannot differ between two Runs of it.
        "routing": True,
        "subagents": True,
    }
    # #311 AC3: what this Orchestrator can *schedule*, declared alongside what
    # it can observe. `contribution_events` is true now that a contribution
    # keeps its own books (#310) -- exactly the honesty the manifest exists for.
    assert run_start["parallel_capabilities"] == {
        "parallel_mode": True,
        "rolling_dispatch": True,
        "integration_backlog": True,
        "adaptive_lane_limit": True,
        "contribution_events": True,
        "execution_hosts": ["local", "github-actions"],
    }
    assert run_start["execution_host"] == {
        "placement": "local",
        "isolation_grade": "workspace separation only",
        "capacity": run_start["execution_host"]["capacity"],
        "starting_lane_limit": run_start["execution_host"]["capacity"],
    }
    assert run_start["execution_host"]["capacity"] >= 1
    contribution_starts = [
        event for event in events if event["type"] == "wrapper.contribution.start"
    ]
    assert contribution_starts
    assert {event["host"] for event in contribution_starts} == {"local"}
    # No "round" exists under Rolling dispatch, so a Lane contribution never
    # emits `wrapper.iteration.start`/`.end` (see this test's docstring).
    assert [
        e for e in events if e["type"] in ("wrapper.iteration.start", "wrapper.iteration.end")
    ] == []


def test_parallel_single_eligible_issue_starts_lane_immediately(
    tmp_path, monkeypatch
) -> None:
    """One eligible ``parallel-safe`` issue starts a Lane immediately (#219 §1.4).

    #306 retires the Wave's ">= 2 eligible" threshold entirely: with a single
    ``parallel-safe`` issue in the pool, that issue starts working in a Lane
    right away — no waiting for a second parallel-safe issue to appear. The
    pool also carries a plain ``ready-for-agent`` issue (no ``parallel-safe``
    label); it is never Lane work (eligibility is a human assertion, never
    inferred), so the scheduler's serial-latch protocol
    (:meth:`~git_loopy.rolling_scheduler.RollingScheduler.request_serial`)
    grants it exactly one serial Iteration, worked by the shared ``_Loop``.
    Neither issue is stranded.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
        serial_closes=True,
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,  # unlimited: drive until the pool drains
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # Exactly one Lane: the single eligible parallel-safe issue (42) started
    # working immediately, in its own worktree + branch.
    adds = _lane_worktree_adds(fake_git)
    assert len(adds) == 1, f"expected exactly one Lane worktree, got {adds}"
    (lane_path, lane_branch, _base) = adds[0]
    assert lane_branch.endswith("/issue-42")

    # Exactly one Lane session and one serial session, each clone-pinned —
    # the plain issue (43) was never a Lane, but still worked and drained.
    working_dirs = [c["working_directory"] for c in fake_client.create_calls]
    assert all(wd is not None for wd in working_dirs)
    assert sum(_is_serial_directory(wd) for wd in working_dirs) == 1
    assert len(working_dirs) == 2

    # The serial session's prompt carries only the plain issue — the Lane
    # issue is worked (and closed) through Integration, not the serial path.
    serial_idx = next(i for i, wd in enumerate(working_dirs) if _is_serial_directory(wd))
    serial_prompt, _timeout = fake_client.created[serial_idx].send_and_wait_calls[0]
    assert "Issue #43" in serial_prompt

    # Neither issue is stranded: both closed, and the run drained the pool.
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [42, 43]
    for n in (42, 43):
        assert fake_gh.issue_view(n).state == "CLOSED", f"#{n} was not closed"
    events = _logged_events(tmp_path)
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "empty_pool"
    assert "refusals" not in run_end  # #643: only a Rolling all_blocked/all_skipped


def test_a_lane_session_window_updates_that_issues_model_context(
    tmp_path, monkeypatch
) -> None:
    """A Lane's harness window fills that issue's label and does not reroute."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    window = SessionEvent(
        data=SessionUsageInfoData(
            current_tokens=9_000,
            messages_length=2,
            token_limit=256_000,
        ),
        id=uuid4(),
        timestamp=datetime(2026, 5, 16, tzinfo=timezone.utc),
        type=SessionEventType.SESSION_USAGE_INFO,
    )
    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[window],
        serial_closes=True,
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    assert asyncio.run(loop_module.run(RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    ))) == 0

    assert any(call["working_directory"] is not None for call in fake_client.create_calls)
    assert "model_context:256K" in fake_gh.issue_labels(42)
    assert "model_context:9K" not in fake_gh.issue_labels(42)
    assert len(fake_gh.route_comment_calls) == 1


def _capacity_window(limit: int, *, used: int) -> SessionEvent:
    return SessionEvent(
        data=SessionUsageInfoData(
            current_tokens=used,
            messages_length=2,
            token_limit=limit,
        ),
        id=uuid4(),
        timestamp=datetime(2026, 5, 16, tzinfo=timezone.utc),
        type=SessionEventType.SESSION_USAGE_INFO,
    )


def test_lane_windows_correct_each_issue_without_crossing(
    tmp_path, monkeypatch
) -> None:
    """Concurrent Lane windows stay on the assignment that session is running."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe", "priority"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    class _PerIssueWindows(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            worktree = str(kwargs.get("working_directory") or "")
            if worktree.endswith("issue-42"):
                self._scripted_events = [
                    _capacity_window(128_000, used=9_000),
                    _capacity_window(256_000, used=40_000),
                ]
            else:
                self._scripted_events = [_capacity_window(512_000, used=3_000)]
            return await super().create_session(**kwargs)

    fake_client = _PerIssueWindows(fake_git=fake_git, scripted_events=[])
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    assert asyncio.run(loop_module.run(RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    ))) == 0

    assert "model_context:256K" in fake_gh.issue_labels(42)
    assert "model_context:128K" not in fake_gh.issue_labels(42)
    assert "model_context:9K" not in fake_gh.issue_labels(42)
    assert "model_context:512K" in fake_gh.issue_labels(43)
    assert "model_context:3K" not in fake_gh.issue_labels(43)
    assert "model_context:256K" not in fake_gh.issue_labels(43)
    assert "priority" in fake_gh.issue_labels(43)
    assert len(fake_gh.route_comment_calls) == 2
    for session in fake_client.created:
        prompt, _timeout = session.send_and_wait_calls[0]
        assert "model_context:" not in prompt
        assert "git-loopy-route:v1:" not in prompt
        assert "Time budget: 7200 seconds" in prompt
        assert "Send deadline (local time):" in prompt


def test_a_failed_lane_window_is_retried_without_blocking_the_lane(
    tmp_path, monkeypatch
) -> None:
    """A Lane capacity failure stays local; the next Run delivers it."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    original = fake_gh.replace_route_label

    def fail_capacity(number, *, remove, add):
        if any(label.startswith("model_context:") for label in add):
            raise RouteDeliveryError("HTTP 503")
        return original(number, remove=remove, add=add)

    fake_gh.replace_route_label = fail_capacity
    window = _capacity_window(256_000, used=9_000)
    fake_client = _ParallelFakeClient(fake_git=fake_git, scripted_events=[window])
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    config = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(config)) == 0
    assert len(fake_client.created) == 1
    assert "model_context:256K" not in fake_gh.issue_labels(42)
    assert len(fake_gh.route_comment_calls) == 1

    fake_gh.replace_route_label = original
    fake_client._scripted_events = []
    assert asyncio.run(loop_module.run(config)) == 0
    assert "model_context:256K" in fake_gh.issue_labels(42)
    assert "model_context:9K" not in fake_gh.issue_labels(42)
    assert len(fake_gh.route_comment_calls) == 1


def test_parallel_lane_refills_without_waiting_for_sibling(
    tmp_path, monkeypatch
) -> None:
    """One Lane's worktree setup overlaps a sibling Lane's still-running session.

    Direct proof of #219 criteria #2/#3 (no barrier): issue 42's simulated agent
    session is gated on an :class:`asyncio.Event` that this test controls, so it
    cannot finish until told to. Both 42 and 43 are eligible ``parallel-safe``
    issues, so both are reserved and their Lane lifecycles are launched as
    concurrent tasks in the same turn. This test awaits, from OUTSIDE the run,
    a second event that only fires once issue 43's worktree setup actually
    runs -- proving the event loop reached Lane 43's setup while Lane 42's
    session was still blocked, unfinished, mid-flight. Only then does the test
    release Lane 42's session, letting the run complete normally. If the old
    Wave barrier were still in effect, Lane 43's setup could never observably
    run before Lane 42's session had already returned, since a barrier makes
    "session in flight" and "sibling's setup running" mutually exclusive.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    hold_42 = asyncio.Event()

    class _GatedClient(_ParallelFakeClient):
        """Blocks issue 42's session on ``hold_42`` until the test releases it."""

        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            working_directory = kwargs.get("working_directory")
            if working_directory is not None and str(
                working_directory
            ).endswith("issue-42"):
                real_send_and_wait = session.send_and_wait

                async def gated_send_and_wait(
                    prompt: str, *, timeout: float = 60.0, **extra: Any
                ) -> SessionEvent | None:
                    await hold_42.wait()
                    return await real_send_and_wait(
                        prompt, timeout=timeout, **extra
                    )

                session.send_and_wait = gated_send_and_wait  # type: ignore[method-assign]
            return session

    fake_client = _GatedClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    setup_43_started = asyncio.Event()
    setup_calls: list[Path] = []

    class _SignalingSetup:
        def run(self, worktree: Path) -> SetupResult:
            setup_calls.append(Path(worktree))
            if str(worktree).endswith("issue-43"):
                setup_43_started.set()
            return SetupResult(command="echo prepared")

    monkeypatch.setattr(
        loop_module, "_make_worktree_setup", lambda: _SignalingSetup()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> int:
        run_task = asyncio.create_task(loop_module.run(cfg))
        # Lane 43's setup fires while Lane 42's session is still gated --
        # i.e. genuinely mid-flight, not merely "not yet started".
        await asyncio.wait_for(setup_43_started.wait(), timeout=5)
        assert not run_task.done(), (
            "the run must still be in flight (Lane 42's session gated) when "
            "Lane 43's setup runs -- this is the overlap criteria #2/#3 proves"
        )
        hold_42.set()
        return await asyncio.wait_for(run_task, timeout=5)

    exit_code = asyncio.run(scenario())

    assert exit_code == 0, f"expected exit 0, got {exit_code}"
    assert sorted(str(p) for p in setup_calls) == sorted(
        str(p) for (p, _b, _base) in _lane_worktree_adds(fake_git)
    )
    assert len(fake_client.created) == 2, "both Lane sessions still dispatched"


def test_parallel_lane_cap_never_exceeded_under_bursty_refill(
    tmp_path, monkeypatch
) -> None:
    """Concurrent Lane worktrees never exceed declared host capacity, even transiently.

    Direct proof of #219 criterion #5: four ``parallel-safe`` issues are all
    eligible at once (a "bursty" pool -- everything ready simultaneously) but
    The test host declares capacity 2, which caps Lane concurrency at 2. Each Lane's simulated
    session is gated on its own :class:`asyncio.Event`, held until this test
    explicitly releases it, so genuine overlap (not just fast sequential
    completion) is forced and observable. This instruments
    :meth:`~tests.fakes.FakeGitClient.add_worktree` /
    :meth:`~tests.fakes.FakeGitClient.remove_worktree` (excluding auto-
    resolution's separate ``integrate/`` worktrees, which are not Lane slots)
    to record the live Lane-worktree count at every add/remove. The test
    drives the run turn by turn: once 2 Lanes are held open, it asserts a 3rd
    reservation has NOT happened yet (the cap -- enforced by
    :attr:`~git_loopy.rolling_scheduler.RollingScheduler.refillable` /
    ``effective_limit`` -- withholds refill while both slots are occupied);
    only after releasing one does the 3rd Lane open, proving refill happens
    promptly as slots free rather than waiting for every open Lane to drain.
    The live-worktree high-water mark never exceeds 2, and all four issues
    eventually get a Lane -- nothing is stranded behind the cap.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(n, labels=["ready-for-agent", "parallel-safe"])
            for n in (42, 43, 44, 45)
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    holds = {n: asyncio.Event() for n in (42, 43, 44, 45)}
    opened: list[int] = []

    class _GatedClient(_ParallelFakeClient):
        """Blocks every Lane's session on its own per-issue hold event."""

        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            working_directory = kwargs.get("working_directory")
            if working_directory is not None:
                ref = int(Path(str(working_directory)).name.removeprefix("issue-"))
                opened.append(ref)
                real_send_and_wait = session.send_and_wait

                async def gated_send_and_wait(
                    prompt: str,
                    *,
                    timeout: float = 60.0,
                    _ref: int = ref,
                    **extra: Any,
                ) -> SessionEvent | None:
                    await holds[_ref].wait()
                    return await real_send_and_wait(
                        prompt, timeout=timeout, **extra
                    )

                session.send_and_wait = gated_send_and_wait  # type: ignore[method-assign]
            return session

    fake_client = _GatedClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    real_add_worktree = fake_git.add_worktree
    real_remove_worktree = fake_git.remove_worktree
    live_lane_worktrees: set[Path] = set()
    high_water_mark = 0

    def tracked_add_worktree(
        path: Path, *, branch: str, base: str
    ) -> FakeGitClient:
        child = real_add_worktree(path, branch=branch, base=base)
        if "/integrate/" not in str(path):
            live_lane_worktrees.add(Path(path))
            nonlocal high_water_mark
            high_water_mark = max(high_water_mark, len(live_lane_worktrees))
        return child

    def tracked_remove_worktree(path: Path, *, force: bool = False) -> None:
        real_remove_worktree(path, force=force)
        live_lane_worktrees.discard(Path(path))

    monkeypatch.setattr(fake_git, "add_worktree", tracked_add_worktree)
    monkeypatch.setattr(fake_git, "remove_worktree", tracked_remove_worktree)

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,  # unlimited: drive until the pool drains
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> int:
        run_task = asyncio.create_task(loop_module.run(cfg))

        # Exactly 2 Lanes open (the cap), both held mid-session.
        while len(opened) < 2:
            await asyncio.sleep(0)
        assert len(opened) == 2, f"expected exactly 2 Lanes open, got {opened}"
        assert len(live_lane_worktrees) == 2

        # Give the driver every chance to (wrongly) over-reserve a 3rd Lane
        # while both slots are occupied -- it must not.
        for _ in range(50):
            await asyncio.sleep(0)
        assert len(opened) == 2, (
            f"a 3rd Lane opened while the cap (2) was still fully occupied: "
            f"{opened}"
        )

        # Release one held Lane; its slot frees and refill promptly opens a
        # 3rd Lane without waiting for the other held Lane to finish too.
        first_ref = opened[0]
        holds[first_ref].set()
        while len(opened) < 3:
            await asyncio.sleep(0)
        assert len(opened) == 3

        # Release everything else and let the run finish.
        for ref in (43, 44, 45, 42):
            holds[ref].set()
        return await asyncio.wait_for(run_task, timeout=5)

    exit_code = asyncio.run(scenario())

    assert exit_code == 0, f"expected exit 0, got {exit_code}"
    # The cap was actually exercised (not trivially satisfied by underuse)...
    assert high_water_mark == 2, (
        f"expected the Lane cap (2) to actually bind at some point, "
        f"saw high water mark {high_water_mark}"
    )
    # ...and never exceeded, even transiently during refill.
    assert high_water_mark <= 2
    # All four eligible issues got a Lane -- refill drained the whole pool,
    # nothing stranded behind the cap.
    adds = _lane_worktree_adds(fake_git)
    lane_issues = sorted(int(b.split("/issue-")[1]) for (_p, b, _base) in adds)
    assert lane_issues == [42, 43, 44, 45]
    events = _logged_events(tmp_path)
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "empty_pool"


def test_parallel_contribution_survives_lane_reuse(
    tmp_path, monkeypatch
) -> None:
    """A contribution's accounting survives its Lane slot being reused (#219 §criterion #7).

    Three ``parallel-safe`` issues on a host with capacity 2: issues 42 and 43
    take the two Lane slots first; issue 44 can only start once one of them
    frees up. Issue 42's Lane worktree is torn down (and its slot freed for
    reuse) as soon as its own commit is checkpointed -- well before its
    Contribution is finalized by Integration (merge + gate + close) -- so
    issue 44's Lane can legitimately reuse that freed slot while issue 42's
    Contribution is still being carried through Integration. This asserts
    that despite the Lane slot moving on to issue 44, issue 42's own
    Contribution still lands and closes correctly: all three issues land and
    close, keyed by their own ``contribution_id`` / issue ref, not by which
    physical Lane slot they happened to run in.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(n, labels=["ready-for-agent", "parallel-safe"])
            for n in (42, 43, 44)
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,  # unlimited: drive until the pool drains
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # Only two Lane worktrees ever live concurrently (the cap), but all three
    # issues eventually got their own Lane -- 44's reused a slot freed by
    # whichever of 42/43 checkpointed first.
    adds = _lane_worktree_adds(fake_git)
    assert len(adds) == 3
    laned = sorted(int(b.split("/issue-")[1]) for (_p, b, _base) in adds)
    assert laned == [42, 43, 44]

    # All three Contributions landed and closed -- the one whose Lane slot
    # was reused by #44 is still tracked correctly through to Integration.
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [42, 43, 44]
    for n in (42, 43, 44):
        assert fake_gh.issue_view(n).state == "CLOSED", f"#{n} was not closed"
    events = _logged_events(tmp_path)
    auto_closes = sorted(
        e["issue"] for e in events if e["type"] == "wrapper.issue.closed"
    )
    assert auto_closes == [42, 43, 44]
    # No stranding, no strikes -- every Contribution made progress regardless
    # of which physical Lane slot it ran in.
    assert [e for e in events if e["type"] == "wrapper.strike"] == []
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "empty_pool"


class _StaleOnPickupGitHubClient(FakeGitHubClient):
    """A candidate a human closed between the membership read and pickup.

    Models the one divergence Rolling dispatch's two-read seam is built for
    (#219 §2.10): the cheap ``issue_list`` snapshot that put a
    candidate in the **Pool** cache is never authority to start a **Lane
    contribution**, because the issue may have moved on since. ``issue_view``
    — the authoritative read :meth:`~git_loopy.sources.GitHubIssueSource.pickup`
    pays — reports the ``stale_refs`` ``CLOSED``, and once observed they stop
    appearing in later membership reads, exactly as ``gh`` behaves once the
    issue is really closed. Both halves matter: a fake that kept listing a
    permanently-closed issue would model a divergence real ``gh`` never
    produces, and would leave the Run with a candidate it can neither dispatch
    nor retire.
    """

    def __init__(self, *, stale_refs: Sequence[int], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._stale_refs = set(stale_refs)
        self._observed_stale: set[int] = set()

    def issue_view(self, number: int) -> gh_module.Issue:
        issue = super().issue_view(number)
        if number not in self._stale_refs:
            return issue
        self._observed_stale.add(number)
        return replace(issue, state="CLOSED")

    def issue_list(
        self, label: str, state: str = "open"
    ) -> gh_module.IssueListPage:
        page = super().issue_list(label, state)
        return replace(
            page,
            issues=tuple(
                issue
                for issue in page.issues
                if issue.number not in self._observed_stale
            ),
        )


def test_parallel_stale_candidate_never_consumes_a_lane(
    tmp_path, monkeypatch
) -> None:
    """A candidate that fails pickup costs no Lane and no iteration unit (#219 §2.10).

    Candidate discovery reads the shallow **Pool** membership cache and pays
    the authoritative per-issue read only at pickup. Issues 41 and 42 are in
    that cache carrying ``ready-for-agent`` + ``parallel-safe``, but a human
    closed them since — so pickup rejects both as *stale*. #306's criterion is
    that such a candidate is dropped "without consuming a Lane": with the whole
    ``max_iterations`` budget set to exactly one unit, if either stale candidate
    had consumed it the genuinely eligible issue 43 would never have run at all.
    It does — one worktree, one Lane session, one closure — and the two stale
    candidates leave no worktree, no branch, no session, and no closure behind.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = _StaleOnPickupGitHubClient(
        stale_refs=(41, 42),
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(n, labels=["ready-for-agent", "parallel-safe"])
            for n in (41, 42, 43)
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        # Exactly one unit for the whole Run: a stale candidate that consumed
        # one would strand issue 43 entirely.
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    # Both stale candidates were re-read authoritatively before any Lane was
    # committed to them -- membership alone never dispatched them.
    assert 41 in fake_gh.issue_view_calls
    assert 42 in fake_gh.issue_view_calls

    # ...and neither cost a Lane: exactly one worktree + branch exists, and it
    # belongs to the one candidate that actually validated.
    adds = _lane_worktree_adds(fake_git)
    assert len(adds) == 1, f"a stale candidate consumed a Lane: {adds}"
    (_path, lane_branch, _base) = adds[0]
    assert lane_branch.endswith("/issue-43")

    # ...nor an iteration unit: the single unit reached issue 43's session.
    working_dirs = [c["working_directory"] for c in fake_client.create_calls]
    assert len(working_dirs) == 1, f"expected one session, got {working_dirs}"
    assert str(working_dirs[0]).endswith("issue-43")

    # The runner closed only the issue it actually worked.
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [43]


def test_parallel_lane_checkpoint_commits_in_its_own_worktree(
    tmp_path, monkeypatch
) -> None:
    """Uncommitted Lane work is Checkpointed on the Lane's own branch (ADR-0004).

    #306 preserves the per-Lane **Checkpoint**: a Lane whose agent leaves the
    tree dirty gets its work captured before the worktree is torn down, in
    *that Lane's* worktree and attributed to *that Lane's* issue -- never on the
    shared main worktree, where it would mix two Lanes' work into one commit.
    The Checkpoint commit's SHA carries the Lane worktree's own ``wt`` prefix
    (:class:`~tests.fakes.FakeGitClient` gives each child worktree a distinct
    one), which is the observable proof of where it was authored.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    class _DirtyingClient(_ParallelFakeClient):
        """Leaves the Lane's worktree dirty after its agent session."""

        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            working_directory = kwargs.get("working_directory")
            if working_directory is None:
                return session
            real_send_and_wait = session.send_and_wait

            async def dirtying_send_and_wait(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                result = await real_send_and_wait(prompt, timeout=timeout, **extra)
                lane_git = fake_git.worktree_client(Path(working_directory))
                assert lane_git is not None, "Lane worktree must still be live"
                lane_git.dirty = True
                return result

            session.send_and_wait = dirtying_send_and_wait  # type: ignore[method-assign]
            return session

    fake_client = _DirtyingClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    checkpoints = [
        e
        for e in _logged_events(tmp_path)
        if e["type"] == "wrapper.checkpoint.recorded"
    ]
    assert len(checkpoints) == 1, f"expected one Lane Checkpoint, got {checkpoints}"
    (checkpoint,) = checkpoints
    # Attributed to the Lane's issue, on both the Active-issue and the
    # Lane-attribution channels.
    assert checkpoint["issue"] == 42
    assert checkpoint["lane_issue"] == 42
    # Authored in the Lane's OWN worktree: only a child worktree client mints
    # ``wt``-prefixed SHAs, and the main worktree wrote no commit at all.
    assert checkpoint["sha"].startswith("ab")
    assert fake_git.commit_messages == []


@pytest.mark.parametrize(
    ("dirty", "commit_fails", "salvaged", "reclaimed"),
    [
        pytest.param(True, False, True, True, id="dirty-is-salvaged"),
        pytest.param(True, True, True, False, id="failed-salvage-preserves"),
        pytest.param(False, False, False, True, id="clean-needs-no-salvage"),
    ],
)
def test_parallel_cancellation_salvages_a_dirty_lane_workspace_before_reclaim(
    tmp_path,
    monkeypatch,
    dirty: bool,
    commit_fails: bool,
    salvaged: bool,
    reclaimed: bool,
) -> None:
    """Cancelling a Lane saves its dirty work without leaking its workspace (#452).

    A cancelled session does not return through the ordinary Lane-work boundary,
    so its dirty tree must be salvaged from the Run-exit path.  That salvage uses
    the ordinary Checkpoint commit message but emits no Checkpoint Event: the
    Run did not finish the contribution, and a later Run must not inherit a
    trace row for work it never touched.

    Salvage is also what retires the retention policy.  A workspace is preserved
    on exactly one condition -- the salvage commit itself failing, the one case
    where reclaiming would destroy work -- so a clean workspace is reclaimed
    without a commit and a salvaged one is reclaimed with it.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    started = asyncio.Event()
    hold = asyncio.Event()
    lane_git: FakeGitClient | None = None

    class _CancellableClient(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            nonlocal lane_git
            session = await super().create_session(**kwargs)
            working_directory = kwargs.get("working_directory")
            if working_directory is None:
                return session

            async def wait_at_the_session(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                nonlocal lane_git
                lane_git = fake_git.worktree_client(Path(working_directory))
                assert lane_git is not None
                lane_git.dirty = dirty
                started.set()
                await hold.wait()
                return await session.send_and_wait(prompt, timeout=timeout, **extra)

            session.send_and_wait = wait_at_the_session  # type: ignore[method-assign]
            return session

    fake_client = _CancellableClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> None:
        run_task = asyncio.create_task(loop_module.run(cfg))
        await asyncio.wait_for(started.wait(), timeout=5)
        assert lane_git is not None
        if commit_fails:
            lane_git.commit_error = git_module.GitError(
                ["git", "commit", "-m", "checkpoint"], 1, "index.lock exists"
            )
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task

    asyncio.run(scenario())

    assert lane_git is not None
    # Indistinguishable from an ordinary Checkpoint: the same message builder,
    # so the same subject, body and `GitLoopy-Checkpoint` trailer -- and, like
    # every Checkpoint, no close keyword for the auto-close backstop to fire on.
    assert lane_git.commit_messages == ([checkpoint_message(42)] if salvaged else [])
    assert lane_git.add_all_calls == (1 if salvaged else 0)
    for message in lane_git.commit_messages:
        assert f"{CHECKPOINT_TRAILER_KEY}: 42" in message
        assert CLOSE_KEYWORD_RE.search(message) is None
    assert bool(_lane_worktree_removes(fake_git)) is reclaimed
    assert bool(fake_git.active_worktrees) is not reclaimed
    events = _logged_events(tmp_path)
    assert not [e for e in events if e["type"] == "wrapper.checkpoint.recorded"]
    # Interrupted, not stranded: the contribution the Run cancelled is closed
    # out on the way past, unpublished, exactly once.
    ends = [e for e in events if e["type"] == "wrapper.contribution.end"]
    assert len(ends) == 1
    assert ends[0]["published"] is False


def test_parallel_a_cancelled_contribution_is_not_demotion_evidence(
    tmp_path, monkeypatch
) -> None:
    """A Run cancelled mid-Lane demotes nobody for the Lane it interrupted (#452).

    ADR-0043 §J: a stopped contribution is *visible and blameless* — Summary row
    yes, **demotion no**. Before this path existed that fell out for free:
    :func:`~git_loopy.demotion.tally_no_progress` skips a row whose ``reason``
    is still ``None`` because that reads "has not finished" rather than "did not
    publish", and an interrupted contribution was never finalized at all. But
    the unfinalized contribution *is* the residue #452 removes, so once the Run
    closes it out the exclusion has to become deliberate — otherwise pressing
    Stop becomes evidence against the **Routed pair** that was still working.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    started = asyncio.Event()
    hold = asyncio.Event()

    class _CancellableClient(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            if kwargs.get("working_directory") is None:
                return session

            async def wait_at_the_session(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                started.set()
                await hold.wait()
                return await session.send_and_wait(prompt, timeout=timeout, **extra)

            session.send_and_wait = wait_at_the_session  # type: ignore[method-assign]
            return session

    fake_client = _CancellableClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    evidence: list[tuple[Any, ...]] = []

    def spy_on_demotion(
        config: Any, git: Any, loop: Any, staircase: Any, diag: Any
    ) -> None:
        evidence.append(loop.finalized_contributions)

    monkeypatch.setattr(loop_module, "_demote_after_run", spy_on_demotion)
    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> None:
        run_task = asyncio.create_task(loop_module.run(cfg))
        await asyncio.wait_for(started.wait(), timeout=5)
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task

    asyncio.run(scenario())

    assert evidence == [()]
    # Visible, though: the contribution is still closed out on the wire.
    ends = [
        e
        for e in _logged_events(tmp_path)
        if e["type"] == "wrapper.contribution.end"
    ]
    assert [e["issue"] for e in ends] == [42]


def test_parallel_operator_stop_drains_then_cancels_only_the_lane_agent(
    tmp_path, monkeypatch
) -> None:
    """The second Stop salvages an active Lane as a visible, blameless stop."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    started = asyncio.Event()
    lane_git: FakeGitClient | None = None

    class _StoppingClient(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            nonlocal lane_git
            session = await super().create_session(**kwargs)
            working_directory = kwargs.get("working_directory")
            if working_directory is None:
                return session

            async def wait_for_stop(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                nonlocal lane_git
                lane_git = fake_git.worktree_client(Path(working_directory))
                assert lane_git is not None
                lane_git.dirty = True
                started.set()
                await asyncio.Event().wait()
                return await session.send_and_wait(prompt, timeout=timeout, **extra)

            session.send_and_wait = wait_for_stop  # type: ignore[method-assign]
            return session

    fake_client = _StoppingClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    built = _capture_parallel_loops(monkeypatch)
    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> int:
        run_task = asyncio.create_task(loop_module.run(cfg))
        await asyncio.wait_for(started.wait(), timeout=5)
        assert built
        built[0].request_stop_drain()
        await asyncio.sleep(0)
        assert not run_task.done()
        built[0].request_stop_cancel()
        return await asyncio.wait_for(run_task, timeout=5)

    assert asyncio.run(scenario()) == 1
    assert lane_git is not None
    assert lane_git.commit_messages == [checkpoint_message(42)]
    assert bool(_lane_worktree_removes(fake_git))
    events = _logged_events(tmp_path)
    assert [
        (event["cause"], event["stage"], event["draining"])
        for event in events
        if event["type"] == "wrapper.stop.requested"
    ] == [
        ("operator_stop", "drain", 1),
        ("operator_stop", "cancel", 1),
    ]
    (end,) = [event for event in events if event["type"] == "wrapper.contribution.end"]
    assert end["reason"] == "operator_stop"
    assert end["summary"]["strike_reaction"] == "none"
    assert [event for event in events if event["type"] == "wrapper.strike"] == []
    # Run-exit reclamation ends the contribution before its session returned.
    assert _work_finished(tmp_path) == []


def test_second_stop_before_lane_send_starts_no_agent_session(
    tmp_path, monkeypatch
) -> None:
    """A cancellation request that wins Lane setup must prevent its agent turn."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    monkeypatch.setattr(
        loop_module,
        "_make_github_client",
        lambda: FakeGitHubClient(
            repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
            issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
        ),
    )
    built = _capture_parallel_loops(monkeypatch)

    class _StoppingBeforeSendClient(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            if kwargs.get("working_directory") is not None:
                assert built
                built[0].request_stop_drain()
                built[0].request_stop_cancel()
            return session

    fake_client = _StoppingBeforeSendClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 1
    assert fake_client.created[0].send_and_wait_calls == []
    events = _logged_events(tmp_path)
    assert [event for event in events if event["type"] == "wrapper.strike"] == []
    (end,) = [event for event in events if event["type"] == "wrapper.contribution.end"]
    assert end["reason"] == "operator_stop"


def test_each_lane_setup_hands_a_host_a_distinct_remote_run_identity() -> None:
    loop = object.__new__(loop_module._ParallelLoop)
    loop._run_id = "run-1"
    loop._lane_setup_attempts = {}
    ids = []
    for attempt in (1, 2, 3):
        loop._lane_setup_attempts[42] = attempt
        ids.append(loop._lane_remote_run_id(42))
    assert ids == ["run-1", "run-1-attempt-2", "run-1-attempt-3"]
    assert not any("/" in i for i in ids)


def test_second_stop_before_host_dispatch_starts_no_host_contribution(
    tmp_path, monkeypatch
) -> None:
    """A cancellation latch applies before every Execution-host dispatch."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    monkeypatch.setattr(
        loop_module,
        "_make_github_client",
        lambda: FakeGitHubClient(
            repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
            issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
        ),
    )
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    class _NeverRunHost:
        placement = "test-host"
        isolation_grade = "machine boundary"
        capacity = 1

        def __init__(self) -> None:
            self.calls = 0

        async def run_contribution(
            self, request: ContributionRequest
        ) -> ContributionFailure:
            self.calls += 1
            return ContributionFailure(
                reason="unexpected_dispatch",
                classification="never_started",
                ending=None,
            )

    host = _NeverRunHost()
    real_parallel_loop = loop_module._ParallelLoop
    real_request = real_parallel_loop._build_contribution_request

    def inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        return real_parallel_loop(*args, **{**kwargs, "execution_host": host})

    monkeypatch.setattr(loop_module, "_ParallelLoop", inject_host)

    def stop_before_dispatch(
        self: loop_module._ParallelLoop, *args: Any, **kwargs: Any
    ) -> ContributionRequest:
        request = real_request(self, *args, **kwargs)
        self.request_stop_drain()
        self.request_stop_cancel()
        return request

    monkeypatch.setattr(
        real_parallel_loop, "_build_contribution_request", stop_before_dispatch
    )

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    ) == 1
    assert host.calls == 0
    events = _logged_events(tmp_path)
    assert [event for event in events if event["type"] == "wrapper.strike"] == []
    (end,) = [event for event in events if event["type"] == "wrapper.contribution.end"]
    assert end["reason"] == "operator_stop"
    assert _work_finished(tmp_path) == []


def test_first_stop_before_host_dispatch_still_runs_and_publishes_contribution(
    tmp_path, monkeypatch
) -> None:
    """The first Stop drains a dispatched Lane on an external host too."""
    fake_git = _wire_repo(tmp_path)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module, "_make_client",
        lambda: _ParallelFakeClient(fake_git=fake_git, scripted_events=[]),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    class _RecordingHost(_RemoteBranchExecutionHost):
        calls = 0

        async def run_contribution(self, request: ContributionRequest) -> ContributionOutcome:
            self.calls += 1
            return await super().run_contribution(request)

    host = _RecordingHost(fake_git)
    real_parallel_loop = loop_module._ParallelLoop
    real_request = real_parallel_loop._build_contribution_request

    def inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        return real_parallel_loop(*args, **{**kwargs, "execution_host": host})

    monkeypatch.setattr(loop_module, "_ParallelLoop", inject_host)

    def stop_before_dispatch(
        self: loop_module._ParallelLoop, *args: Any, **kwargs: Any
    ) -> ContributionRequest:
        request = real_request(self, *args, **kwargs)
        self.request_stop_drain()
        return request

    monkeypatch.setattr(real_parallel_loop, "_build_contribution_request", stop_before_dispatch)

    assert asyncio.run(loop_module.run(RunConfig(
        model="claude-opus-4.8-max", max_iterations=5, verbosity=0, render_reasoning=False,
    ))) == 1
    assert host.calls == 1
    events = _logged_events(tmp_path)
    (end,) = [event for event in events if event["type"] == "wrapper.contribution.end"]
    assert end["published"] is True
    assert end["reason"] != "account_failure"
    assert fake_gh.issue_view(42).state == "CLOSED"
    run_end = next(event for event in events if event["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "operator_stop"
    assert "account_cause" not in run_end and "account_error" not in run_end
    assert not [event for event in events if event["type"] == "wrapper.account.state"]
    assert len(_work_finished(tmp_path)) == 1


def test_parallel_the_first_stop_stops_refill_and_still_integrates_started_work(
    tmp_path, monkeypatch
) -> None:
    """Stage one is a latch, not an interruption (#454, ADR-0043).

    Refill stops *at once* — the immediate, honest feedback the first stage
    exists to buy — while every contribution that had already started runs to
    completion and integrates. The third issue therefore never gets a Lane
    even though a Lane frees and units remain, and both started contributions
    publish and close.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    both_started = asyncio.Event()
    release = asyncio.Event()
    live = 0

    class _HeldClient(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            if kwargs.get("working_directory") is None:
                return session
            work = session.send_and_wait

            async def hold_until_stopped(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                nonlocal live
                live += 1
                if live == 2:
                    both_started.set()
                await release.wait()
                return await work(prompt, timeout=timeout, **extra)

            session.send_and_wait = hold_until_stopped  # type: ignore[method-assign]
            return session

    fake_client = _HeldClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    built = _capture_parallel_loops(monkeypatch)
    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=3,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> int:
        run_task = asyncio.create_task(loop_module.run(cfg))
        await asyncio.wait_for(both_started.wait(), timeout=5)
        assert built
        built[0].request_stop_drain()
        release.set()
        return await asyncio.wait_for(run_task, timeout=5)

    assert asyncio.run(scenario()) == 1

    # The two started contributions finished and integrated in full.
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [42, 43]
    events = _logged_events(tmp_path)
    ends = [e for e in events if e["type"] == "wrapper.contribution.end"]
    assert sorted(e["issue"] for e in ends) == [42, 43]
    assert {e["reason"] for e in ends} == {"published"}

    # Refill stopped at the gesture: the third issue never got a Lane, and the
    # Run never reached the second stage.
    branches = [b for (_p, b, _base) in _lane_worktree_adds(fake_git)]
    assert len(branches) == 2
    assert not any(b.endswith("/issue-44") for b in branches)
    assert fake_git.active_worktrees == []
    assert [
        (event["cause"], event["stage"], event["draining"])
        for event in events
        if event["type"] == "wrapper.stop.requested"
    ] == [("operator_stop", "drain", 2)]
    (run_end,) = [e for e in events if e["type"] == "wrapper.run.end"]
    assert run_end["outcome"] == "operator_stop"
    assert "refusals" not in run_end  # #643: only a Rolling all_blocked/all_skipped


def test_parallel_a_stop_never_interrupts_the_publish_transaction(
    tmp_path, monkeypatch
) -> None:
    """Both gestures land mid-publish; base still advances and the issue closes.

    The publish transaction — merging an already-verified stage, closing the
    issue, deleting the branch — is the one genuinely destructive act a Stop
    could interrupt, and ADR-0043 refuses it: a Run torn open mid-merge is the
    state #419 records that *nothing* reconciles. Cancellation reaches agent
    sessions at their round boundaries and nothing else, so a Stop issued
    inside the transaction costs the operator the wait and nothing more.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    built = _capture_parallel_loops(monkeypatch)
    stopped_during: list[str] = []
    cancellation_requests: list[int] = []
    publish_merge = fake_git.merge

    def stop_mid_publish(branch: str) -> None:
        """Both Stop gestures, delivered inside the transaction itself."""
        if not stopped_during:
            stopped_during.append(branch)
            assert built
            built[0].request_stop_drain()
            built[0].request_stop_cancel()
            owner = asyncio.current_task()
            assert owner is not None
            cancellation_requests.append(owner.cancelling())
        publish_merge(branch)

    monkeypatch.setattr(fake_git, "merge", stop_mid_publish)
    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 1

    # The Stop really did land inside the transaction, and neither gesture
    # asked the task that owns it to cancel: the second stage reaches agent
    # sessions, never a Lane lifecycle.
    assert stopped_during, "the Stop never reached the publish merge"
    assert cancellation_requests == [0]

    # The transaction still completed: base advanced past the merge, the issue
    # closed, and the integrated Lane branch was reaped.
    assert fake_git.merge_calls == stopped_during
    assert fake_git.head_sha() != "0000000000000000000000000000000000000001"
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [42]
    assert len(_lane_branch_deletes(fake_git)) == 1
    assert fake_git.active_worktrees == []

    events = _logged_events(tmp_path)
    (end,) = [e for e in events if e["type"] == "wrapper.contribution.end"]
    assert end["reason"] == "published"
    # A publication charges its issue nothing (ADR-0070); nothing is reset.
    assert end["summary"]["strike_reaction"] == "none"
    (run_end,) = [e for e in events if e["type"] == "wrapper.run.end"]
    assert run_end["outcome"] == "operator_stop"


def test_parallel_a_second_stop_gesture_still_reclaims_the_lane_workspace(
    tmp_path, monkeypatch
) -> None:
    """A repeated Stop must not strand the work the first one was salvaging (#452).

    Reclamation is the last thing a Run does, so it must not sit behind an
    ``await``.  The driver drains its cancelled Lane tasks first, and a second
    cancellation landing during that drain would otherwise abandon the drain
    *and* the salvage behind it -- re-creating, from the one gesture an operator
    is most likely to repeat, exactly the abnormal-termination residue this path
    exists to remove.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    started = asyncio.Event()
    draining = asyncio.Event()
    hold = asyncio.Event()
    lane_git: FakeGitClient | None = None

    class _SlowToCancelClient(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            working_directory = kwargs.get("working_directory")
            if working_directory is None:
                return session

            async def wait_then_drain_slowly(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                nonlocal lane_git
                lane_git = fake_git.worktree_client(Path(working_directory))
                assert lane_git is not None
                lane_git.dirty = True
                started.set()
                try:
                    await hold.wait()
                except asyncio.CancelledError:
                    # The Lane task takes long enough to unwind that the driver
                    # is parked on its drain when the second Stop arrives.
                    draining.set()
                    await asyncio.sleep(0.05)
                    raise
                return await session.send_and_wait(prompt, timeout=timeout, **extra)

            session.send_and_wait = wait_then_drain_slowly  # type: ignore[method-assign]
            return session

    fake_client = _SlowToCancelClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> None:
        run_task = asyncio.create_task(loop_module.run(cfg))
        await asyncio.wait_for(started.wait(), timeout=5)
        run_task.cancel()
        await asyncio.wait_for(draining.wait(), timeout=5)
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task

    asyncio.run(scenario())

    assert lane_git is not None
    assert lane_git.commit_messages == [checkpoint_message(42)]
    assert bool(_lane_worktree_removes(fake_git))
    assert fake_git.active_worktrees == []


def test_parallel_exception_salvages_and_reclaims_a_dirty_lane_workspace(
    tmp_path, monkeypatch
) -> None:
    """A crashing Lane uses the same Run-exit salvage path as cancellation (#452)."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    crashed_lane: FakeGitClient | None = None

    async def crash_local_lane(
        self: loop_module._ParallelLoop,
        request: ContributionRequest,
        contribution: object,
        lane_work: object,
    ) -> object:
        del self, request, contribution
        nonlocal crashed_lane
        crashed_lane = lane_work.git
        crashed_lane.dirty = True
        raise RuntimeError("simulated Lane crash")

    monkeypatch.setattr(
        loop_module._ParallelLoop, "_run_local_contribution", crash_local_lane
    )
    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) != 0

    assert crashed_lane is not None
    assert crashed_lane.commit_messages == [checkpoint_message(42)]
    assert fake_git.active_worktrees == []
    events = _logged_events(tmp_path)
    assert not [e for e in events if e["type"] == "wrapper.checkpoint.recorded"]
    assert [e["type"] for e in events].count("wrapper.contribution.end") == 1


def test_parallel_workspace_paths_separate_issue_clones_from_integration(
    tmp_path: Path,
) -> None:
    """ADR-0093 supersedes #449's Lane placement, not the private stage."""
    common_git_dir = _wire_repo(tmp_path).common_git_dir()
    run_id = "01JAX7QZ8K9M"

    lane = loop_module._issue_clone_path(common_git_dir, run_id, 42)
    stage = loop_module._integration_worktree_path(common_git_dir, run_id, 42)

    assert lane == tmp_path.parent / f"{tmp_path.name}.issue-clones" / run_id / "issue-42"
    assert stage == common_git_dir / "git-loopy" / run_id / "integrate" / "issue-42"
    assert lane != stage


def test_parallel_workspace_root_failure_refuses_the_run_at_preflight(
    tmp_path, monkeypatch
) -> None:
    """A git that cannot name its own directory refuses the Run, not crashes it (#449).

    Where a **Lane workspace** goes is a fact about the clone, not about any
    one issue, so a git that will not give it up would fail identically for
    every Lane — retrying per Lane would only spin. Parallel mode therefore
    resolves it once, up front, and a failure is a preflight refusal: a named
    exit code and a released SDK subprocess rather than a traceback.
    """
    fake_git = _wire_repo(tmp_path)

    def refuse() -> Path:
        raise git_module.GitError(
            ["git", "rev-parse", "--git-common-dir"], 128, "not a git repository"
        )

    monkeypatch.setattr(fake_git, "common_git_dir", refuse)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == loop_module.exit_code_for("preflight_failed")
    # Refused before any work: no workspace cut, no session created, no issue
    # closed — and the SDK subprocess was released rather than leaked.
    assert _lane_worktree_adds(fake_git) == []
    assert fake_client.create_calls == []
    assert fake_gh.issue_close_calls == []
    assert fake_client.stop_call_count == 1


@pytest.mark.parametrize("execution_host", ["kubernetes", "GitHub-Actions", ""])
def test_unsupported_execution_host_refuses_the_run_at_preflight(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    execution_host: str,
) -> None:
    """A host placement this distribution cannot drive is never downgraded.

    ``github-actions`` left this list when #460 gave it a production adapter,
    which is the point: the refusal is derived from the declared manifest, so
    it narrows exactly as the distribution grows and never guesses. A near-miss
    spelling is refused like any other undeclared identifier.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        execution_host=execution_host,
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == loop_module.exit_code_for("preflight_failed")
    error = capsys.readouterr().err
    assert "execution_hosts" in error
    assert "Python" in error
    assert "GIT_LOOPY_EXECUTION_HOST" in error


def test_parallel_lane_checkpoint_failure_keeps_its_terminal_reason(
    tmp_path, monkeypatch
) -> None:
    """A failed Lane **Checkpoint** still ends as ``checkpoint_failed`` (#447).

    Routing the failure through the **Execution host** seam must not cost the
    wire the distinction it already publishes: ``docs/wrapper-contract.md``
    requires ``wrapper.contribution.end``'s ``reason`` to tell
    ``checkpoint_failed`` apart from ``unchanged_branch``, and #447 promised a
    Run's Events stay byte-identical. The host reports the refusal
    (``checkpoint_failed``) and the Run — not the host — turns it into that
    terminal reason, so a contribution whose work could not be captured is
    never mistaken for one whose branch simply carried nothing.

    The existing retention rule rides along unchanged (#219 §3.10): a failed
    Checkpoint preserves the Lane's worktree instead of tearing it down.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    class _UncheckpointableClient(_ParallelFakeClient):
        """Leaves the Lane dirty AND makes its Checkpoint commit fail."""

        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            working_directory = kwargs.get("working_directory")
            if working_directory is None:
                return session
            real_send_and_wait = session.send_and_wait

            async def failing_send_and_wait(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                result = await real_send_and_wait(prompt, timeout=timeout, **extra)
                lane_git = fake_git.worktree_client(Path(working_directory))
                assert lane_git is not None, "Lane worktree must still be live"
                lane_git.dirty = True
                lane_git.commit_error = git_module.GitError(
                    ["git", "commit", "-m", "checkpoint"], 1, "index.lock exists"
                )
                return result

            session.send_and_wait = failing_send_and_wait  # type: ignore[method-assign]
            return session

    fake_client = _UncheckpointableClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    ends = [
        e
        for e in _logged_events(tmp_path)
        if e["type"] == "wrapper.contribution.end"
    ]
    assert [e["reason"] for e in ends] == ["checkpoint_failed"]
    # A Checkpoint failure is a host failure: the Lane-work boundary was never
    # reached, so nothing announces it (#681).
    assert _work_finished(tmp_path) == []
    # §3.10's retention rule is untouched: the dirty worktree is preserved.
    assert fake_git.worktree_removes == []
    assert fake_git.merge_calls == []


def test_parallel_inline_reclaim_salvages_a_lane_its_checkpoint_left_dirty(
    tmp_path, monkeypatch
) -> None:
    """The inline reclaim reclaims whenever salvage succeeds (#452).

    §3.10's retention rule and salvage are the same rule stated twice, so the
    inline reclaim on a normal finish asks salvage rather than asking whether
    the Lane's ordinary Checkpoint happened to succeed.  A workspace is kept
    only when committing its tree fails -- so a Checkpoint that failed for a
    reason that has since cleared leaves nothing behind, and the work is on the
    Lane branch either way.

    The terminal reason is deliberately *not* revised by the retry: the Run's
    own Checkpoint did fail, that failure is already on the wire, and salvage is
    Event-free by design.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    lane_git: FakeGitClient | None = None

    class _FlakyCheckpointClient(_ParallelFakeClient):
        """Fails the Lane's own Checkpoint once, then lets the retry through."""

        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            working_directory = kwargs.get("working_directory")
            if working_directory is None:
                return session
            real_send_and_wait = session.send_and_wait

            async def dirty_send_and_wait(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                nonlocal lane_git
                result = await real_send_and_wait(prompt, timeout=timeout, **extra)
                lane_git = fake_git.worktree_client(Path(working_directory))
                assert lane_git is not None, "Lane worktree must still be live"
                lane_git.dirty = True
                real_commit = lane_git.commit
                attempts = itertools.count()

                def commit_once_contended(message: str) -> str:
                    if next(attempts) == 0:
                        # Mirrors the fake's own commit: the attempt is recorded
                        # before it fails, so both attempts are observable.
                        assert lane_git is not None
                        lane_git.commit_messages.append(message)
                        raise git_module.GitError(
                            ["git", "commit", "-m", "checkpoint"],
                            1,
                            "index.lock exists",
                        )
                    return real_commit(message)

                lane_git.commit = commit_once_contended  # type: ignore[method-assign]
                return result

            session.send_and_wait = dirty_send_and_wait  # type: ignore[method-assign]
            return session

    fake_client = _FlakyCheckpointClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    assert lane_git is not None
    assert lane_git.commit_messages == [checkpoint_message(42)] * 2
    assert bool(_lane_worktree_removes(fake_git))
    assert fake_git.active_worktrees == []
    events = _logged_events(tmp_path)
    assert not [e for e in events if e["type"] == "wrapper.checkpoint.recorded"]
    ends = [e for e in events if e["type"] == "wrapper.contribution.end"]
    assert [e["reason"] for e in ends] == ["checkpoint_failed"]


def test_parallel_integration_lands_and_closes_both_lanes(
    tmp_path, monkeypatch
) -> None:
    """Integration merges + closes every green Lane, each as it finishes.

    Rolling dispatch integrates each contribution the instant its own Lane
    session finishes (#219 §4) rather than batching a Wave's Lanes together
    and sorting them before Integration -- so, unlike the retired Wave
    barrier, there is no scheduler-wide "ascending issue order" guarantee to
    assert on; completion order follows each contribution's own finish time,
    not issue number. With an all-green gate both Lanes still land on base and
    both issues close, and both integrated branches are deleted -- assertions
    are on the (order-independent) set of observable effects, not call order.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    # All-green gate: every Lane's feedback loops pass, so every Lane lands.
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # Both Lanes dispatched and both issues closed, order-independent.
    assert len(fake_client.created) == 2
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [42, 43]
    # Serial closure semantics: both issues actually flipped CLOSED in the store.
    assert fake_gh.issue_view(42).state == "CLOSED"
    assert fake_gh.issue_view(43).state == "CLOSED"

    # One wrapper.issue.closed event per landed Lane.
    events = _logged_events(tmp_path)
    auto_closes = [e for e in events if e["type"] == "wrapper.issue.closed"]
    assert sorted(e["issue"] for e in auto_closes) == [42, 43]

    # A successful Integration counts as Strike progress: both contributions
    # landed, so the shared Strike machine saw progress on each and recorded
    # no strike for either.
    assert [e for e in events if e["type"] == "wrapper.strike"] == []

    # Both green Lanes landed on base (base advanced past the prior commit) and
    # both integrated branches were deleted.
    assert fake_git.head_sha() != "0000000000000000000000000000000000000001"
    deleted = sorted(_lane_branch_deletes(fake_git))
    assert len(deleted) == 2
    assert deleted[0].endswith("/issue-42")
    assert deleted[1].endswith("/issue-43")

    # No worktrees left live once Integration has processed every contribution.
    assert fake_git.active_worktrees == []


@pytest.mark.parametrize(
    ("bump_class", "labels", "expected_version", "expected_commit", "expected_note_paths"),
    (
        (
            "patch",
            ["v1.2.4"],
            "1.2.4-alpha.1",
            "chore(release): advance Release line to 1.2.4-alpha.1",
            ("docs/releases/v1.2.4-alpha.1.md",),
        ),
        (
            "major",
            ["v2.0.0"],
            "2.0.0-alpha.1",
            "chore(release): advance Release line to 2.0.0-alpha.1",
            ("docs/releases/v2.0.0-alpha.1.md",),
        ),
        ("none", [], "1.2.3", None, ()),
    ),
)
def test_parallel_integration_applies_only_bumped_release_lines_after_publication(
    bump_class: str,
    labels: list[str],
    expected_version: str,
    expected_commit: str | None,
    expected_note_paths: tuple[str, ...],
    tmp_path, monkeypatch
) -> None:
    """Only a bumped green contribution commits a post-Integration Release line."""
    fake_git = _wire_repo(tmp_path)
    _wire_release_distribution(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42,
                labels=["ready-for-agent", "parallel-safe", *labels],
            )
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    exit_code = asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    )

    assert exit_code == 0
    assert validate_repository_release_version(tmp_path) == expected_version
    release_advanced = [
        event
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.release.advanced"
    ]
    if expected_commit is None:
        assert fake_git.commit_paths_calls == []
        assert release_advanced == []
    else:
        assert fake_git.commit_paths_calls == [
            (
                expected_commit,
                (
                    "VERSION",
                    "git-loopy/python/git_loopy/__init__.py",
                    "git-loopy/python/git_loopy/VERSION",
                    "git-loopy/python/pyproject.toml",
                    "git-loopy/python/uv.lock",
                    "git-loopy/tui/Cargo.toml",
                    "git-loopy/tui/Cargo.lock",
                    "git-loopy/tui/README.md",
                    "git-loopy/conformance/release-version.json",
                    *expected_note_paths,
                ),
            )
        ]
        fragment_path = tmp_path / expected_note_paths[0]
        assert fragment_path.read_text(encoding="utf-8") == (
            f"# git-loopy {expected_version}\n\n"
            "This development fragment advances the Release line to "
            f"`{expected_version}` "
            f"on the way to stable `{expected_version.split('-', 1)[0]}`.\n"
        )
        assert len(release_advanced) == 1
        assert {
            key: release_advanced[0][key]
            for key in ("issue", "bump_class", "release_target", "release_version")
        } == {
            "issue": 42,
            "bump_class": bump_class,
            "release_target": expected_version.split("-", 1)[0],
            "release_version": expected_version,
        }
        event_types = [event["type"] for event in _logged_events(tmp_path)]
        release_index = event_types.index("wrapper.release.advanced")
        assert event_types[release_index - 1] == "wrapper.issue.closed"
        assert (
            event_types.index("wrapper.integration.published") < release_index
        )
    assert fake_gh.issue_view(42).state == "CLOSED"


def test_parallel_integration_never_promotes_a_major_to_stable(
    tmp_path, monkeypatch
) -> None:
    """A `major` starts an alpha line; only a closed milestone cuts stable (ADR-0066).

    The exemption that once let an agent's inferred label publish a breaking
    Release unattended is gone, so a stable note a human already wrote is
    neither composed over nor committed by the Run.
    """
    fake_git = _wire_repo(tmp_path)
    _wire_release_distribution(tmp_path)
    essay = "# git-loopy 2.0.0\n\nA human release essay.\n"
    stable_note = tmp_path / "docs/releases/v2.0.0.md"
    stable_note.parent.mkdir(parents=True, exist_ok=True)
    stable_note.write_text(essay, encoding="utf-8")
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe", "v2.0.0"])
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    ) == 0

    assert validate_repository_release_version(tmp_path) == "2.0.0-alpha.1"
    assert stable_note.read_text(encoding="utf-8") == essay
    committed_paths = [paths for _message, paths in fake_git.commit_paths_calls]
    assert len(committed_paths) == 1
    assert "docs/releases/v2.0.0.md" not in committed_paths[0]
    assert "docs/releases/v2.0.0-alpha.1.md" in committed_paths[0]


def test_parallel_integration_restores_the_release_line_when_its_commit_fails(
    tmp_path, monkeypatch
) -> None:
    """A release commit failure leaves base with its prior complete version."""
    fake_git = _wire_repo(tmp_path)
    _wire_release_distribution(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42,
                labels=["ready-for-agent", "parallel-safe", "v1.2.4"],
            )
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    def reject_release_commit(message: str, paths: Sequence[Path | str]) -> str:
        fake_git.commit_paths_calls.append((message, tuple(str(path) for path in paths)))
        raise git_module.GitError(["git", "commit"], 1, "pre-commit rejected release")

    monkeypatch.setattr(fake_git, "commit_paths", reject_release_commit)

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    ) == 1

    assert validate_repository_release_version(tmp_path) == "1.2.3"
    # Both halves of the refused `commit_paths` are undone -- the working tree by
    # the rewrite above, the index it had already staged by this. `git merge`
    # aborts while any index entry differs from HEAD, so skipping this would
    # demote every later Integration in the Run (see test_git.py's real-git
    # proof of the same rule).
    assert fake_git.unstage_paths_calls == [
        (
            *(str(path) for path in RELEASE_VERSION_PATHS),
            "docs/releases/v1.2.4-alpha.1.md",
        )
    ]
    assert not (tmp_path / "docs/releases/v1.2.4-alpha.1.md").exists()
    # #419: the merge alone cannot certify the unresolved final publication.
    assert fake_gh.issue_view(42).state == "OPEN"
    assert _lane_branch_deletes(fake_git) == []
    assert (tmp_path / ".git-loopy/publication.json").exists()


def test_parallel_integration_preserves_publication_when_release_tag_read_fails(
    tmp_path, monkeypatch
) -> None:
    """#419: an unreadable required Release result cannot certify completion."""
    fake_git = _wire_repo(tmp_path)
    _wire_release_distribution(tmp_path, version="1.3.0-alpha.7")
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42,
                labels=["ready-for-agent", "parallel-safe", "v1.2.4"],
            )
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    def refuse_tag_read() -> str | None:
        raise git_module.GitError(["git", "tag"], 128, "not a git repository")

    monkeypatch.setattr(fake_git, "latest_release_version", refuse_tag_read)

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    ) == 1

    assert validate_repository_release_version(tmp_path) == "1.3.0-alpha.7"
    assert fake_git.commit_paths_calls == []
    assert fake_gh.issue_view(42).state == "OPEN"
    assert _lane_branch_deletes(fake_git) == []
    assert (tmp_path / ".git-loopy/publication.json").exists()


def test_parallel_integration_continues_a_prerelease_release_line(
    tmp_path, monkeypatch
) -> None:
    """A new Run retains a persisted dev counter and its stable Release base."""
    fake_git = _wire_repo(tmp_path, release_versions=("1.2.3",))
    _wire_release_distribution(tmp_path, version="1.3.0-alpha.7")
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42,
                labels=["ready-for-agent", "parallel-safe", "v1.2.4"],
            )
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    ) == 0

    assert validate_repository_release_version(tmp_path) == "1.3.0-alpha.8"
    assert fake_gh.issue_view(42).state == "CLOSED"


def test_parallel_integration_advances_the_release_line_holding_the_integration_lock(
    tmp_path, monkeypatch
) -> None:
    """Serialization is proved at the lock, not by racing two Lanes and hoping.

    ADR-0052 places the advance inside the section ADR-0009 already serializes,
    so the shared main worktree never sees two. The assertion reads the existing
    Integration seam -- ``_integration_lock`` -- at the moment the advance runs.
    """
    fake_git = _wire_repo(tmp_path)
    _wire_release_distribution(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42, labels=["ready-for-agent", "parallel-safe", "v1.2.4"]
            )
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    held: list[bool] = []
    advance = loop_module._ParallelLoop._advance_release_line

    def watch_the_lock(self: Any, item: Any):
        held.append(self._integration_lock.locked())
        return advance(self, item)

    monkeypatch.setattr(
        loop_module._ParallelLoop, "_advance_release_line", watch_the_lock
    )

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    ) == 0

    assert held == [True]
    assert validate_repository_release_version(tmp_path) == "1.2.4-alpha.1"


def test_parallel_no_lane_contribution_carries_a_release_version_change(
    tmp_path, monkeypatch
) -> None:
    """Version files and Release notes move on base only -- never in a Lane.

    Bumping inside a Lane's contribution would have every Lane touch the same
    version-bearing files, conflicting on every Integration on hunks whose
    conflict carries no meaning and spending the bounded auto-resolution budget
    reconciling version numbers (ADR-0052). The prerelease notes fragment each
    advance authors rides in that same Release commit and inherits the rule: a
    Lane that wrote its own fragment would collide with every sibling Lane the
    same way, and the fragment names a Release version a Lane cannot know.
    """
    fake_git = _wire_repo(tmp_path)
    _wire_release_distribution(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42, labels=["ready-for-agent", "parallel-safe", "v1.3.0"]
            ),
            _make_issue(
                43, labels=["ready-for-agent", "parallel-safe", "v1.2.4"]
            ),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    release_write_roots: list[Path] = []
    write_release = loop_module.write_repository_release_version

    def record_write(root: Path, version: str) -> None:
        release_write_roots.append(Path(root))
        write_release(root, version)

    monkeypatch.setattr(
        loop_module, "write_repository_release_version", record_write
    )

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=2,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    ) == 0

    # Every version write was addressed at the shared base, never at a Lane
    # workspace or a private Integration stage.
    lane_roots = {path for path, _branch, _base in fake_git.worktree_adds}
    assert len(lane_roots) == 4  # two Lane workspaces, two Integration stages
    assert release_write_roots == [tmp_path, tmp_path]
    # Both Lane workspaces and both private Integration stages: none of them
    # ever staged a version-bearing path either.
    lane_side_writes = [
        (branch, message)
        for (_path, branch, _base), client in zip(
            fake_git.worktree_adds, fake_git.worktree_clients
        )
        for message, _paths in client.commit_paths_calls
    ]
    assert lane_side_writes == []
    # Base did, twice -- one per bumped contribution, each carrying the version
    # copies and the one prerelease fragment that advance authored.
    assert [paths for _message, paths in fake_git.commit_paths_calls] == [
        (
            *(str(path) for path in RELEASE_VERSION_PATHS),
            f"docs/releases/v{version}.md",
        )
        for version in ("1.3.0-alpha.1", "1.3.0-alpha.2")
    ]


#: The Release-target label each Bump class names from the fixture's stable 1.2.3.
_TARGET_LABELS = {"major": "v2.0.0", "minor": "v1.3.0", "patch": "v1.2.4"}


def _release_line_after_run(
    root: Path, monkeypatch, *, bump_classes: dict[int, str]
) -> tuple[str, list[str]]:
    """Run every issue in ``bump_classes`` to green; report the resulting line.

    Runs in its own repository ``root`` so one test can replay the same Bump
    classes in two Integration orders. Returns the trunk's resulting Release
    version and the ordered Release-commit subjects, so a caller can read back
    **which order** Integration applied the classes in as well as where the line
    ended up.
    """
    root.mkdir(parents=True, exist_ok=True)
    # Reuse conftest's synthetic Integration contract rather than restating it.
    (root / "AGENTS.md").write_text(
        (root.parent / "AGENTS.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    fake_git = _wire_repo(root)
    _wire_release_distribution(root)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                ref, labels=["ready-for-agent", "parallel-safe", _TARGET_LABELS[key]]
            )
            for ref, key in bump_classes.items()
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=len(bump_classes),
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    ) == 0
    assert sorted(fake_gh.issue_view(ref).state for ref in bump_classes) == [
        "CLOSED"
    ] * len(bump_classes)
    return (
        validate_repository_release_version(root),
        [message for message, _paths in fake_git.commit_paths_calls],
    )


def test_parallel_integration_order_does_not_change_the_resulting_release_line(
    tmp_path, monkeypatch
) -> None:
    """One minor and one patch land one version whichever integrates first.

    The target is a running maximum and the counter a count, so neither folds
    the previous version -- the property the whole scheme exists to preserve
    (ADR-0052). The two runs are shown to have applied the classes in *opposite*
    orders by their differing intermediate line, so the equal endpoint is the
    ratchet and not a coincidence.
    """
    minor_first, minor_first_commits = _release_line_after_run(
        tmp_path / "minor-first",
        monkeypatch,
        bump_classes={42: "minor", 43: "patch"},
    )
    patch_first, patch_first_commits = _release_line_after_run(
        tmp_path / "patch-first",
        monkeypatch,
        bump_classes={42: "patch", 43: "minor"},
    )

    assert minor_first == patch_first == "1.3.0-alpha.2"
    assert minor_first_commits[0].endswith("1.3.0-alpha.1")
    assert patch_first_commits[0].endswith("1.2.4-alpha.1")


def test_parallel_major_stays_on_its_alpha_line_rather_than_promoting(
    tmp_path, monkeypatch
) -> None:
    """A major is a prerelease like any other bump; a later patch joins it (ADR-0066)."""
    version, commits = _release_line_after_run(
        tmp_path / "major-then-patch",
        monkeypatch,
        bump_classes={42: "major", 43: "patch"},
    )

    assert version == "2.0.0-alpha.2"
    assert commits[0].endswith("2.0.0-alpha.1")
    assert commits[1].endswith("2.0.0-alpha.2")


def test_git_loopy_version_reports_the_line_a_run_advanced(
    tmp_path, monkeypatch, capsys
) -> None:
    """``git-loopy --version`` reads the value Integration just committed."""
    fake_git = _wire_repo(tmp_path)
    _wire_release_distribution(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42, labels=["ready-for-agent", "parallel-safe", "v1.3.0"]
            )
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    ) == 0
    capsys.readouterr()

    # The Run advanced the tree under ``tmp_path``; ``--version`` reads the
    # Python distribution's own runtime copy, so point the reader at that tree's
    # copy and otherwise exercise the real command surface.
    runtime_version = tmp_path / "git-loopy" / "python" / "git_loopy" / "VERSION"
    monkeypatch.setattr(
        cli_module,
        "read_runtime_release_version",
        lambda path=None: read_runtime_release_version(path or runtime_version),
    )

    assert cli_module.main(["--version"]) == 0
    assert capsys.readouterr().out == "git-loopy 1.3.0-alpha.1\n"


class _BaseWatchingGateRunner(FakeGateRunner):
    """A gate that records the **base** head SHA at the moment it runs.

    #219 §4.7 / ADR-0020 require each candidate to be "prepared and fully gated
    in private Integration state based on the latest published green base", and
    the base to advance "only after the candidate passes the full relevant
    feedback loop". That is an assertion about *when* base moves relative to the
    gate, which no after-the-fact inspection of base can make — so the gate
    itself samples base as it runs.
    """

    def __init__(self, base: FakeGitClient, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._base = base
        self.base_heads: list[str] = []
        self.verified_heads: list[str] = []

    def run(self, worktree: Path):  # type: ignore[no-untyped-def]
        self.base_heads.append(self._base.head_sha())
        result = super().run(worktree)
        if result.passed:
            stage = self._base.worktree_client(worktree)
            assert stage is not None
            self.verified_heads.append(stage.head_sha())
        return result


def test_parallel_integration_gates_privately_before_publishing(
    tmp_path, monkeypatch
) -> None:
    """Base never carries an ungated merge (#219 §4.7-4.8, ADR-0020).

    ADR-0020 supersedes ADR-0009 precisely for "publishing an unverified merge
    before reverting it": a Lane branch is merged and gated in a **private**
    Integration worktree cut from the latest published green base, and base
    advances only once that gate is green. The load-bearing evidence is the base
    head *sampled by the gate itself* — it must still be the pre-run base — plus
    the worktree the gate was handed, which is the private Integration worktree
    and never the shared repository root that concurrent Lanes branch from.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    gate = _BaseWatchingGateRunner(fake_git)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: gate)

    exit_code = asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    )

    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # The gate ran once, in the private Integration worktree -- never in the
    # shared repository root a concurrent Lane would branch from.
    int_path = loop_module._integration_worktree_path(
        fake_git.common_git_dir(), _run_id(tmp_path), 42
    )
    assert gate.calls == [int_path]
    # ...and base had not moved when it ran.
    assert gate.base_heads == ["0000000000000000000000000000000000000001"]

    # Only after green does base advance and the issue close.
    assert fake_git.head_sha() != "0000000000000000000000000000000000000001"
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [42]
    # Base received exactly one merge: the verified private Integration result,
    # never the raw Lane branch.
    assert fake_git.merge_calls == gate.verified_heads


def test_parallel_rollup_preserves_published_unclosed_contribution_and_stops(
    tmp_path, monkeypatch
) -> None:
    """Durable advancement counts, but pending closure stops fresh execution."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
        issue_close_errors={
            42: gh_module.GhError(
                ["gh", "issue", "close", "42"],
                1,
                "closure failed",
            )
        },
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    exit_code = asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-opus-4.8-max",
                issue_source="github",
                max_iterations=2,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
            )
        )
    )

    assert exit_code == 1
    # #42 published (base advanced) but its close call failed -> stays open,
    # retried once. Pending publication stops #43 before its Integration.
    assert [n for (n, _msg) in fake_gh.issue_close_calls] == [42, 42]
    assert fake_gh.issue_view(42).state == "OPEN"
    assert fake_gh.issue_view(43).state == "OPEN"

    events = _logged_events(tmp_path)
    assert [e for e in events if e["type"] == "wrapper.strike"] == []
    published = {
        e["issue"]: e["published"]
        for e in events
        if e["type"] == "wrapper.contribution.end"
    }
    assert published[42] is True
    assert not published.get(43, False)
    assert (tmp_path / ".git-loopy/publication.json").exists()
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "crashed"
    assert "refusals" not in run_end  # #643: only a Rolling all_blocked/all_skipped
    assert len(fake_client.created) == 2  # No extra serial-fallback session.


def test_parallel_integration_red_gate_keeps_branch_and_publishes_nothing(
    tmp_path, monkeypatch
) -> None:
    """Red-throughout Integration: base is never touched, falls back to serial.

    Evolves the #62/#63 contract deliberately (#219, ADR-0020, criterion #5).
    With every Lane's gate red *and* every auto-resolution attempt red, each
    Lane: merges and gates **privately**, stays red, runs the bounded K=3
    auto-resolution agent in that same private stage (all red), then falls back
    to a serial Iteration with **exactly one** breadcrumb comment — its Lane
    branch **kept** (only the throwaway Integration branch is deleted). Because
    nothing unverified is ever published, base is not merged and there is no
    revert to make — which is precisely what ADR-0020 supersedes ADR-0009's
    publish-then-revert for. Nothing lands, so each contribution finalizes
    **unpublished** (#219 §7.9: the scheduler records the reaction
    per-contribution, not once per round) — two Lanes, two unpublished rows.
    Since contract 1.27 neither charges a **Strike**: the ceiling counts the
    issues the Run has given up on, and a red gate is not an ending that defeats
    one. Both Lanes already spent their ``max_iterations`` unit at pickup, so —
    even though each fallback latches a serial request — the cap is already
    exhausted and the run ends via ``iteration_cap`` without a further serial
    Iteration ever running. Assertions are on observable effects only.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    # All-red gate: every Lane's feedback loops fail on the initial landing AND
    # on every auto-resolution attempt, so no Lane ever lands.
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner(default=False)
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))

    # Two warn strikes (2 < 3) do not abort the run; the iteration cap ends it.
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # Nothing landed: no issue closed and both remain OPEN for a later serial
    # round (never run here since both Lanes already spent the iteration cap).
    assert fake_gh.issue_close_calls == []
    assert fake_gh.issue_view(42).state == "OPEN"
    assert fake_gh.issue_view(43).state == "OPEN"

    # Base was never made to carry an unverified merge, so it never needed
    # unwinding: no merge reached base at all, and its head is still the
    # pre-run commit.
    assert fake_git.merge_calls == []
    assert fake_git.head_sha() == "0000000000000000000000000000000000000001"

    # Both Lane branches are KEPT as breadcrumbs; only the two throwaway
    # integration branches are deleted (a fallback deletes no Lane branch).
    assert len(fake_git.branch_deletes) == 2
    assert all("/integrate/" in b for b in fake_git.branch_deletes)

    # Exactly one breadcrumb comment per terminal fallback (one per Lane), and
    # the comment resolves nothing (both issues stay OPEN, asserted above).
    assert sorted(n for n, _ in fake_gh.issue_comment_calls) == [42, 43]

    # Each no-progress contribution finalizes unpublished -- two Lanes, two
    # unpublished rows -- and Integration closed nothing. Since contract 1.27 an
    # unpublished contribution charges no **Strike** of its own: the ceiling
    # counts the issues the Run has *given up on*, and both of these are still
    # on their first attempt.
    events = _logged_events(tmp_path)
    assert [e for e in events if e["type"] == "wrapper.strike"] == []
    contributions = [e for e in events if e["type"] == "wrapper.contribution.end"]
    assert [c["published"] for c in contributions] == [False, False]
    assert sorted(c["issue"] for c in contributions) == [42, 43]
    assert [e for e in events if e["type"] == "wrapper.issue.closed"] == []
    # No serial Iteration ever ran: both Lane sessions already spent the
    # `max_iterations=2` budget, so the run ends via `iteration_cap` before
    # either fallback's latched serial request could be granted.
    assert [e for e in events if e["type"] == "wrapper.iteration.end"] == []
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "iteration_cap"
    assert run_end["iterations_run"] == 2


def test_parallel_integration_auto_resolves_red_lane_then_lands(
    tmp_path, monkeypatch
) -> None:
    """A red Lane is auto-resolved on a later attempt and lands (#63, ADR-0020).

    Issue 42's Lane merges cleanly into its **private** Integration stage but
    gates red there AND on the first auto-resolution attempt, then passes on the
    second; issue 43 is green throughout. The scripted gate is a global
    call-ordered queue ``[42-postmerge=red, 42-att1=red, 42-att2=green]`` with
    the default (green) covering 43. Asserts (observable effects only): base is
    never reverted -- it never carried the red result in the first place -- the
    K-bounded auto-resolution agent runs exactly twice for 42 in that same
    private stage, both issues end CLOSED with one ``auto_close`` each, no
    breadcrumb is posted, and -- because two Integrations landed -- no strike is
    recorded.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    # 42 is red on its initial landing and its first auto-resolution attempt,
    # green on the second; 43 (default) is green.
    gate = _BaseWatchingGateRunner(fake_git, outcomes=[False, False, True], default=True)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: gate)

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # Base stayed green without any unwinding: 42's red result lived and died in
    # its private stage, so base only ever received the two verified Integration
    # SHAs, not mutable branch names.
    assert fake_git.merge_calls == gate.verified_heads

    # The K-bounded auto-resolution agent ran exactly twice for 42, each session
    # pinned to 42's dedicated integration worktree (never 43's).
    resolution_dirs = [
        c["working_directory"]
        for c in fake_client.create_calls
        if c["working_directory"] and "/integrate/" in c["working_directory"]
    ]
    assert len(resolution_dirs) == 2
    assert all(wd.endswith("/issue-42") for wd in resolution_dirs)

    # Both issues landed and closed — 42 via auto-resolution, 43 via the happy
    # path — with exactly one auto_close each and no breadcrumb (no fallback).
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [42, 43]
    assert fake_gh.issue_view(42).state == "CLOSED"
    assert fake_gh.issue_view(43).state == "CLOSED"
    assert fake_gh.issue_comment_calls == []

    events = _logged_events(tmp_path)
    assert [
        e["issue"] for e in events if e["type"] == "wrapper.issue.closed"
    ] == [42, 43]
    # Two Integrations landed = progress, so the round records no strike.
    assert [e for e in events if e["type"] == "wrapper.strike"] == []


def test_parallel_auto_resolution_does_not_consume_the_lane_cap(
    tmp_path, monkeypatch
) -> None:
    """Recovery never occupies a **Lane** slot (#219 §4.11, criterion #8).

    A contribution's Lane frees the instant it is admitted to **Integration**
    (§3.9), and its Integration cascade — up to K=3 bounded auto-resolution
    *agent sessions* — then runs without a Lane. So a freed slot must refill
    while recovery is still in flight; if it could not, recovery would silently
    consume the **Lane cap** it is defined not to, and a single red
    contribution would idle a Lane for three whole agent sessions.

    The scenario makes the freed slot the *only* thing that can start #44. Lane
    cap is 2, so #42 and #44 cannot both be dispatched up front; #43 holds the
    other Lane with a session this test gates shut, so no other Lane lifecycle
    can end and wake the driver. #42's private stage gates red once, parking it
    in auto-resolution, which this test also gates shut. From outside the run,
    the test then waits for #44's *worktree setup* — which only runs after the
    scheduler reserved a Lane for it — while both the resolution session and
    #43's session are provably still mid-flight.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    hold_43 = asyncio.Event()
    hold_resolution = asyncio.Event()
    resolution_started = asyncio.Event()

    class _GatedClient(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            working_directory = str(kwargs.get("working_directory") or "")
            if working_directory.endswith("issue-43"):
                gate_on, announce = hold_43, None
            elif "/integrate/" in working_directory:
                gate_on, announce = hold_resolution, resolution_started
            else:
                return session
            real_send_and_wait = session.send_and_wait

            async def gated_send_and_wait(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                if announce is not None:
                    announce.set()
                await gate_on.wait()
                return await real_send_and_wait(prompt, timeout=timeout, **extra)

            session.send_and_wait = gated_send_and_wait  # type: ignore[method-assign]
            return session

    fake_client = _GatedClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module,
        "_make_gate_runner",
        # #42's private stage gates red once, which is what puts it into bounded
        # auto-resolution; every other stage (including #42's recovery attempt)
        # is green.
        lambda **_kwargs: FakeGateRunner(by_issue={42: [False]}),
    )

    setup_44_started = asyncio.Event()

    class _SignalingSetup:
        def run(self, worktree: Path) -> SetupResult:
            if str(worktree).endswith("issue-44"):
                setup_44_started.set()
            return SetupResult(command="echo prepared")

    monkeypatch.setattr(
        loop_module, "_make_worktree_setup", lambda: _SignalingSetup()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,  # unbounded: drive until the pool drains
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> int:
        run_task = asyncio.create_task(loop_module.run(cfg))
        await asyncio.wait_for(resolution_started.wait(), timeout=5)
        # The load-bearing wait: #44 can only be here because #42's admission
        # freed its Lane, since #43's Lane is held and #42's own lifecycle task
        # has not returned.
        await asyncio.wait_for(setup_44_started.wait(), timeout=5)
        assert not run_task.done(), (
            "the run must still be in flight -- #42's recovery session and "
            "#43's Lane session are both gated shut"
        )
        hold_resolution.set()
        hold_43.set()
        return await asyncio.wait_for(run_task, timeout=10)

    exit_code = asyncio.run(scenario())

    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # All three took a Lane, and the cap was still a cap: only two Lane
    # worktrees ever existed at once (see the bursty-refill test), which is
    # what makes "#44 started in #42's freed slot" the only reading.
    assert sorted(
        int(Path(p).name.removeprefix("issue-"))
        for (p, _b, _base) in _lane_worktree_adds(fake_git)
    ) == [42, 43, 44]
    assert fake_gh.issue_view(42).state == "CLOSED"
    assert fake_gh.issue_view(43).state == "CLOSED"
    assert fake_gh.issue_view(44).state == "CLOSED"


def test_parallel_integration_never_overlaps_another_contribution(
    tmp_path, monkeypatch
) -> None:
    """At most one contribution is being integrated at a time (criterion #4).

    Serialization is load-bearing well beyond "no two merges at once": a
    private **Integration stage** is cut from base and published back to it on
    the strength of base *not having moved in between* (:meth:`_publish_stage`),
    so a second concurrent Integration would publish a result verified against a
    base that no longer exists.

    Nothing pinned it before, because the green Integration path holds
    ``_integration_lock`` across only synchronous work and so cannot interleave
    even without the lock. Bounded auto-resolution is what makes the window
    real: it awaits *agent sessions* inside the lock. So #42's private stage
    gates red once and its recovery session is gated shut by this test, and #43
    is released to finish its whole Lane arc — worktree torn down, contribution
    admitted — while #42 still holds Integration. The timeline then reads the
    ordering directly: #43 was ready to integrate before #42's stage was reaped,
    yet #43's stage was not cut until after.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    timeline: list[tuple[str, str]] = []
    lane_43_finished = asyncio.Event()
    real_add_worktree = fake_git.add_worktree
    real_remove_worktree = fake_git.remove_worktree

    def _kind(path: Path) -> str:
        return "stage" if "integrate" in Path(path).parts else "lane"

    def tracked_add_worktree(path: Path, *, branch: str, base: str):
        timeline.append((f"{_kind(path)}-add", Path(path).name))
        return real_add_worktree(path, branch=branch, base=base)

    def tracked_remove_worktree(path: Path, *, force: bool = False) -> None:
        real_remove_worktree(path, force=force)
        timeline.append((f"{_kind(path)}-remove", Path(path).name))
        if _kind(path) == "lane" and Path(path).name == "issue-43":
            lane_43_finished.set()

    monkeypatch.setattr(fake_git, "add_worktree", tracked_add_worktree)
    monkeypatch.setattr(fake_git, "remove_worktree", tracked_remove_worktree)

    hold_43 = asyncio.Event()
    hold_resolution = asyncio.Event()
    resolution_started = asyncio.Event()

    class _GatedClient(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            working_directory = str(kwargs.get("working_directory") or "")
            if working_directory.endswith("issue-43"):
                gate_on, announce = hold_43, None
            elif "/integrate/" in working_directory:
                gate_on, announce = hold_resolution, resolution_started
            else:
                return session
            real_send_and_wait = session.send_and_wait

            async def gated_send_and_wait(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                if announce is not None:
                    announce.set()
                await gate_on.wait()
                return await real_send_and_wait(prompt, timeout=timeout, **extra)

            session.send_and_wait = gated_send_and_wait  # type: ignore[method-assign]
            return session

    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _GatedClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(
        loop_module,
        "_make_gate_runner",
        lambda **_kwargs: FakeGateRunner(by_issue={42: [False]}),
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> int:
        run_task = asyncio.create_task(loop_module.run(cfg))
        await asyncio.wait_for(resolution_started.wait(), timeout=5)
        hold_43.set()
        # #43's whole Lane arc completes while #42 still owns Integration, so
        # its own Integration is genuinely contending — not merely late.
        await asyncio.wait_for(lane_43_finished.wait(), timeout=5)
        hold_resolution.set()
        return await asyncio.wait_for(run_task, timeout=10)

    exit_code = asyncio.run(scenario())
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    stages = [entry for entry in timeline if entry[0].startswith("stage-")]
    assert stages == [
        ("stage-add", "issue-42"),
        ("stage-remove", "issue-42"),
        ("stage-add", "issue-43"),
        ("stage-remove", "issue-43"),
    ], f"Integration stages overlapped: {timeline}"
    # Non-vacuity: #43 was finished and waiting well before #42 let go.
    assert timeline.index(("lane-remove", "issue-43")) < timeline.index(
        ("stage-remove", "issue-42")
    ), f"#43 was not contending for Integration: {timeline}"

    assert fake_gh.issue_view(42).state == "CLOSED"
    assert fake_gh.issue_view(43).state == "CLOSED"


class _HeldGateRunner(FakeGateRunner):
    """A gate row on one issue's stage that holds its caller like a long loop.

    It blocks on a :class:`threading.Event`, never the event loop, so a Runner
    that awaits the gate off the loop keeps running around it while a Runner
    that calls it inline freezes until ``cap`` expires. The test releases it
    from the Run's own event loop, which a frozen Run can never reach.
    """

    def __init__(
        self,
        *,
        hold_issue: int,
        cap: float,
        on_start: Callable[[], None] = lambda: None,
        on_release: Callable[[], None] = lambda: None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._hold = f"issue-{hold_issue}"
        self._cap = cap
        self._on_start = on_start
        self._on_release = on_release
        self.release = threading.Event()
        self.started_at: float | None = None
        self.returned_at: float | None = None

    def run(self, worktree: Path):  # type: ignore[no-untyped-def]
        if Path(worktree).name == self._hold and self.started_at is None:
            self.started_at = time.monotonic()
            self._on_start()
            self.release.wait(self._cap)
            self._on_release()
            self.returned_at = time.monotonic()
        return super().run(worktree)


def _issue_43_event_count(tmp_path: Path) -> int:
    """Complete Event-log lines naming issue 43, read from outside the loop."""
    count = 0
    for path in (tmp_path / ".git-loopy" / "logs").glob("*.jsonl"):
        for raw in path.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if 43 in (event.get("issue"), event.get("lane_issue")):
                count += 1
    return count


def test_parallel_lane_send_timeout_fires_while_a_gate_row_runs(
    tmp_path, monkeypatch
) -> None:
    """A gate row longer than a Lane's send timeout does not stall that Lane (#901).

    #42 finishes at once and its Integration gate row then runs far past #43's
    send timeout. #43's agent never answers, so the Runner must end its session
    at the timeout — within seconds of it, not when the gate returns — and #43's
    Events must keep reaching the Event stream while the row is still running.
    No real loop runs: the row is a held thread, so no host load is involved.
    """
    fake_git, fake_gh, _client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    send_timeout = 1.0
    cfg = dataclass_replace(cfg, send_timeout_seconds=send_timeout, max_iterations=0)

    session_43_started_at: list[float] = []
    session_43_ended_at: list[float] = []
    events_at_gate: dict[str, int] = {}
    gate = _HeldGateRunner(
        hold_issue=42,
        cap=8.0,
        on_start=lambda: events_at_gate.__setitem__(
            "start", _issue_43_event_count(tmp_path)
        ),
        on_release=lambda: events_at_gate.__setitem__(
            "release", _issue_43_event_count(tmp_path)
        ),
    )

    class _UnansweredSession(_ParallelFakeSession):
        async def send_and_wait(
            self, prompt: str, *, timeout: float = 60.0, **extra: Any
        ) -> SessionEvent | None:
            working = str(self._working_directory or "")
            if not working.endswith("/issue-43") or session_43_started_at:
                return await super().send_and_wait(prompt, timeout=timeout, **extra)
            session_43_started_at.append(time.monotonic())
            # Stands in for the SDK's own timer, which lives on the event loop.
            await asyncio.wait_for(asyncio.Event().wait(), timeout)
            raise AssertionError("unreachable")

        async def disconnect(self) -> None:
            if str(self._working_directory or "").endswith("/issue-43") and not (
                session_43_ended_at
            ):
                session_43_ended_at.append(time.monotonic())
                gate.release.set()

    class _Client(_ParallelFakeClient):
        _session_cls = _UnansweredSession

    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _Client(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: gate)

    exit_code = asyncio.run(asyncio.wait_for(loop_module.run(cfg), timeout=30))

    assert gate.started_at is not None and gate.returned_at is not None
    assert session_43_started_at and session_43_ended_at
    ended = session_43_ended_at[0]
    overrun = ended - (session_43_started_at[0] + send_timeout)
    assert overrun < 2.0, f"#43 overran its send timeout by {overrun:.1f}s"
    assert ended < gate.returned_at, "#43 was ended only once the gate returned"
    assert gate.returned_at - gate.started_at < 5.0, "the gate row ran to its cap"
    assert events_at_gate["release"] > events_at_gate["start"], (
        f"no #43 Event reached the stream while the row ran: {events_at_gate}"
    )
    assert exit_code == 0, f"expected exit 0, got {exit_code}"
    assert fake_gh.issue_view(42).state == "CLOSED"


def test_parallel_contribution_waits_behind_a_running_gate_row(
    tmp_path, monkeypatch
) -> None:
    """Off-loop gating keeps Integration serial (#901, ADR-0009/0020).

    While #42's gate row runs, the rest of the Run keeps working: #43's whole
    Lane arc completes and its contribution is admitted. It still must not be
    staged, gated or published until #42's Integration has let go.
    """
    fake_git, fake_gh, _client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    cfg = dataclass_replace(cfg, max_iterations=0)

    timeline: list[tuple[str, str]] = []
    real_add_worktree = fake_git.add_worktree
    real_remove_worktree = fake_git.remove_worktree
    gate = _HeldGateRunner(hold_issue=42, cap=5.0)

    def _kind(path: Path) -> str:
        return "stage" if "integrate" in Path(path).parts else "lane"

    def tracked_add_worktree(path: Path, *, branch: str, base: str):
        timeline.append((f"{_kind(path)}-add", Path(path).name))
        return real_add_worktree(path, branch=branch, base=base)

    def tracked_remove_worktree(path: Path, *, force: bool = False) -> None:
        real_remove_worktree(path, force=force)
        timeline.append((f"{_kind(path)}-remove", Path(path).name))
        if _kind(path) == "lane" and Path(path).name == "issue-43":
            gate.release.set()

    monkeypatch.setattr(fake_git, "add_worktree", tracked_add_worktree)
    monkeypatch.setattr(fake_git, "remove_worktree", tracked_remove_worktree)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: gate)

    hold_43 = asyncio.Event()

    class _Client(_ParallelFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            if not str(kwargs.get("working_directory") or "").endswith("/issue-43"):
                return session
            real_send_and_wait = session.send_and_wait

            async def held_send_and_wait(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                await hold_43.wait()
                return await real_send_and_wait(prompt, timeout=timeout, **extra)

            session.send_and_wait = held_send_and_wait  # type: ignore[method-assign]
            return session

    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _Client(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )

    async def scenario() -> int:
        run_task = asyncio.create_task(loop_module.run(cfg))
        while gate.started_at is None:
            await asyncio.sleep(0.01)
        # #43 finishes only once #42's row is already running.
        hold_43.set()
        return await asyncio.wait_for(run_task, timeout=30)

    exit_code = asyncio.run(asyncio.wait_for(scenario(), timeout=40))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    stages = [entry for entry in timeline if entry[0].startswith("stage-")]
    assert stages == [
        ("stage-add", "issue-42"),
        ("stage-remove", "issue-42"),
        ("stage-add", "issue-43"),
        ("stage-remove", "issue-43"),
    ], f"Integration stages overlapped: {timeline}"
    # Non-vacuity: #43's Lane finished while #42's row was still running.
    assert timeline.index(("lane-remove", "issue-43")) < timeline.index(
        ("stage-remove", "issue-42")
    ), f"#43 was not contending for Integration: {timeline}"
    assert gate.returned_at is not None and gate.started_at is not None
    assert gate.returned_at - gate.started_at < 4.0, "the gate row ran to its cap"

    published = [
        event["issue"]
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.integration.published"
    ]
    assert published == [42, 43]
    assert fake_gh.issue_view(42).state == "CLOSED"
    assert fake_gh.issue_view(43).state == "CLOSED"


@pytest.mark.parametrize("timeout_then_red", [False, True])
def test_parallel_integration_aborts_conflicting_merge_then_auto_resolves(
    tmp_path, monkeypatch, timeout_then_red
) -> None:
    """A conflicting Lane merge is aborted *privately*, then auto-resolved (#63).

    Issue 42's Lane branch is scripted to *conflict* on merge; issue 43 merges
    cleanly. Under ADR-0020 the conflicting merge is attempted in 42's private
    Integration stage, never on base — so the ``git merge --abort`` that unwinds
    it fires **in that stage**, base is never left mid-merge, and there is
    nothing to ``git revert``. Recovery runs in that same stage, either gating
    green immediately or reaching a timeout then a red gate-only re-run before
    the last Agent repairs the current red row. Asserts where the abort happened,
    that base recorded none of it, that both issues closed, and that the Run made
    progress (no strike).
    """
    fake_git = _wire_repo(tmp_path, merge_conflicts=[42])
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    # Either the first Recovery gates green, or its gate times out, a gate-only
    # re-run is red, and the last remaining Recovery attempt fixes that red row.
    results: list[bool | loop_module.gate_module.GateResult] = [True]
    if timeout_then_red:
        results = [
            _gate_timeout(),
            loop_module.gate_module.GateResult.red(
                ("Shell syntax",),
                LoopFailure("Shell syntax", "bash -n check.sh", 2, "syntax error"),
            ),
            True,
        ]
    monkeypatch.setattr(
        loop_module, "_make_gate_runner",
        lambda **_kwargs: FakeGateRunner(by_issue={42: results}),
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # The conflict was aborted inside 42's private Integration stage -- base
    # never attempted the Lane merge, so it recorded no abort of its own.
    int_path = loop_module._integration_worktree_path(
        fake_git.common_git_dir(), _run_id(tmp_path), 42
    )
    assert fake_git.repo_merge_aborts == [int_path]
    assert fake_git.merge_aborts == 0

    # Recovery stays in the same stage; the timeout never buys an Agent.
    resolution_dirs = [
        c["working_directory"]
        for c in fake_client.create_calls
        if c["working_directory"] and "/integrate/" in c["working_directory"]
    ]
    assert resolution_dirs == [
        str(
            loop_module._integration_worktree_path(
                fake_git.common_git_dir(), _run_id(tmp_path), 42
            )
        )
    ] * (2 if timeout_then_red else 1)
    recovery = next(
        session for session in fake_client.created
        if session._working_directory in resolution_dirs
    )
    prompt = recovery.send_and_wait_calls[0][0]
    for procedure in (
        "resolve what the diff and the brief settle",
        "keep both sides' intent",
        "rerun the feedback loops",
        "comment the blocker and end the turn",
        "=== Issue #42:",
    ):
        assert procedure in prompt

    # Both issues closed; no breadcrumb (no fallback); the round made progress.
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [42, 43]
    assert fake_gh.issue_view(42).state == "CLOSED"
    assert fake_gh.issue_view(43).state == "CLOSED"
    assert fake_gh.issue_comment_calls == []
    events = _logged_events(tmp_path)
    assert [
        e["attempt"] for e in events
        if e["type"] == "wrapper.integration.recovery_started" and e["issue"] == 42
    ] == ([1, 3] if timeout_then_red else [1])
    if timeout_then_red:
        briefs = [
            session.send_and_wait_calls[0][0]
            for session in fake_client.created
            if session._working_directory in resolution_dirs
        ]
        assert "feedback loops are red" in briefs[-1]
        assert "Shell syntax" in briefs[-1] and "exited 2" in briefs[-1]
        assert "could not be merged" not in briefs[-1]
        assert "Python suite" not in briefs[-1] and "timed out" not in briefs[-1]
    assert [e for e in events if e["type"] == "wrapper.strike"] == []


def test_parallel_integration_falls_back_to_serial_after_k_attempts(
    tmp_path, monkeypatch
) -> None:
    """K=3 terminal failure falls back to a serial Iteration with one breadcrumb (#63).

    Issue 42's gate is red on its initial landing AND on all K=3 auto-resolution
    attempts (four reds), so it terminally fails Integration; issue 43 is green.
    With ``max_iterations=0`` and ``serial_closes`` the run then drains: the Lane
    lands 43, 42 falls back to a serial Iteration, and a later serial round works
    42 to closure. Asserts base was never published red (nothing to revert), the
    auto-resolution agent ran exactly K=3 times, exactly ONE breadcrumb comment
    was posted on 42, 42's Lane branch was KEPT (only its throwaway private
    Integration branch deleted), and the run drained the pool (both issues
    CLOSED, ``empty_pool``).
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
        serial_closes=True,
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    original_session = loop_module.IterationSession
    exposures: list[object] = []

    class RecordingIterationSession(original_session):
        def __init__(self, *args: object, **kwargs: object) -> None:
            exposures.append(kwargs["skill_exposure"])
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(loop_module, "IterationSession", RecordingIterationSession)
    # 42 red on its landing + all K=3 attempts (four reds); 43 (default) green.
    monkeypatch.setattr(
        loop_module,
        "_make_gate_runner",
        lambda **_kwargs: FakeGateRunner(outcomes=[False, False, False, False], default=True),
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,  # unlimited: drive until the pool drains
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected a clean drain (exit 0), got {exit_code}"

    # Base stayed green with nothing to unwind: 42's red result never left its
    # private Integration stage, so base never merged the Lane branch.
    assert git_module.lane_branch_name(_run_id(tmp_path), 42) not in (
        fake_git.merge_calls
    )

    # The auto-resolution agent ran exactly K=3 times for 42 (the bound holds),
    # each session pinned to 42's dedicated integration worktree.
    resolution_dirs = [
        c["working_directory"]
        for c in fake_client.create_calls
        if c["working_directory"] and "/integrate/" in c["working_directory"]
    ]
    assert len(resolution_dirs) == loop_module._AUTO_RESOLUTION_MAX_ATTEMPTS
    assert all(wd.endswith("/issue-42") for wd in resolution_dirs)
    assert len(exposures) == len(fake_client.create_calls)
    assert all(exposure is exposures[0] for exposure in exposures)

    # Exactly ONE automated breadcrumb was posted on 42 for the fallback.
    assert [n for (n, _b) in fake_gh.issue_comment_calls] == [42]

    # 42's Lane branch is KEPT as a breadcrumb; only its throwaway integration
    # branch was deleted (the fallback deletes no Lane branch).
    lane_42 = git_module.lane_branch_name(_run_id(tmp_path), 42)
    assert lane_42 not in fake_git.branch_deletes
    assert (
        git_module.integration_branch_name(_run_id(tmp_path), 42)
        in fake_git.branch_deletes
    )

    # The run drained the pool: 42 closed via the serial fallback round, 43 via
    # Integration; the run ended on empty_pool, not the iteration cap.
    assert fake_gh.issue_view(42).state == "CLOSED"
    assert fake_gh.issue_view(43).state == "CLOSED"
    events = _logged_events(tmp_path)
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "empty_pool"

    # #356: this latch stops refill too, so it is reported on the same terms as
    # the peek's — but it counted nothing. Only the driver's Pool peek can
    # count the serial half, and it is skipped once demand is latched, so the
    # count is unknown rather than a 1 nobody measured (ADR-0026).
    latches = [e for e in events if e["type"] == "wrapper.serial.requested"]
    assert [latch["reason"] for latch in latches] == ["serial_fallback"]
    assert latches[0]["issue"] == 42
    assert latches[0]["serial_required"] is None
    assert latches[0]["refill_stopped"] is True


def test_parallel_run_drains_lanes_then_serial_in_one_run(
    tmp_path, monkeypatch
) -> None:
    """Drain-everything (#67, ADR-0008): Lanes for parallel-safe, serial for the rest.

    A Parallel run must never strand eligible work: it interleaves Rolling-
    dispatched **Lanes** for the ``parallel-safe`` issues with normal serial
    **Iterations** for every other ``ready-for-agent`` issue, in one run, until
    the pool is drained. The pool mixes two ``parallel-safe`` issues (42, 43)
    with one plain ``ready-for-agent`` issue (44). Driven through
    ``run(config)`` with ``max_iterations=0`` (run until the pool empties) and
    an all-green gate, this asserts (observable effects only):

    * **Only the parallel-safe issues become Lanes** — 42 and 43 (the
      human-asserted ``parallel-safe`` issues) each get their own worktree +
      branch; 44 never does.
    * **The plain issue is worked serially** — exactly one unpinned session,
      whose prompt carries the plain issue 44 and no longer carries the
      already-closed 42/43 (eligibility is a human assertion, so 44 is worked
      serially, not dropped).
    * **No stranding** — all three issues close (42/43 via Integration, 44 via the
      serial closure path) and the run terminates by draining the pool
      (``empty_pool``), not by hitting the iteration cap or a strike abort.
    * **Correct per-contribution Strike accounting** — both landed Lane
      contributions and the serial Iteration each made progress, so nothing
      records a strike.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    # serial_closes: the serial-fallback session "picks one" issue and closes it,
    # so a plain ``ready-for-agent`` issue actually drains and the run can reach
    # an empty pool rather than looping until a strike abort.
    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
        serial_closes=True,
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    # All-green gate: every landed Lane's feedback loops pass, so both parallel-
    # safe Lanes land at Integration.
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,  # unlimited: drive until the pool drains
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0, f"expected a clean drain (exit 0), got {exit_code}"

    # --- Only the two parallel-safe issues became Lanes, each with its own
    #     worktree + branch. The plain issue 44 never did — eligibility is a
    #     human assertion, never inferred.
    adds = _lane_worktree_adds(fake_git)
    assert len(adds) == 2, f"expected exactly two Lane worktrees (42,43), got {adds}"
    laned = sorted(int(b.split("/issue-")[1]) for (_p, b, _base) in adds)
    assert laned == [42, 43], "only the parallel-safe issues become Lanes"

    # --- A later turn was serial. All three sessions were clone-pinned.
    working_dirs = [c["working_directory"] for c in fake_client.create_calls]
    assert all(wd is not None for wd in working_dirs)
    assert sum(_is_serial_directory(wd) for wd in working_dirs) == 1
    assert len(working_dirs) == 3

    # --- The serial turn worked the plain issue AFTER the Lanes closed 42/43:
    #     its prompt carries #44 and no longer carries the closed parallel-safe
    #     issues, so opting into Parallel mode strands nothing.
    serial_idx = next(i for i, wd in enumerate(working_dirs) if _is_serial_directory(wd))
    serial_session = fake_client.created[serial_idx]
    serial_prompt, _timeout = serial_session.send_and_wait_calls[0]
    assert "=== Issue #44:" in serial_prompt
    assert "=== Issue #42:" not in serial_prompt
    assert "=== Issue #43:" not in serial_prompt

    # --- No stranding: all three issues closed — 42/43 via Integration, 44 via
    #     the serial closure path — and each actually flipped CLOSED in the store.
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [42, 43, 44]
    for n in (42, 43, 44):
        assert fake_gh.issue_view(n).state == "CLOSED", f"#{n} was not closed"

    events = _logged_events(tmp_path)

    # --- Correct per-contribution Strike accounting across BOTH kinds of work:
    #     the two landed Lanes and the serial Iteration (a commit + a closure)
    #     each made progress, so nothing recorded a strike.
    assert [e for e in events if e["type"] == "wrapper.strike"] == []

    # --- The run terminated by draining the pool, not by the iteration cap or a
    #     strike abort.
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "empty_pool"

    # --- One auto_close per issue: the parallel-safe pair first (Lanes /
    #     Integration, in this deterministic fake's completion order), then the
    #     plain issue (serial turn).
    auto_closes = [
        e["issue"] for e in events if e["type"] == "wrapper.issue.closed"
    ]
    assert auto_closes == [42, 43, 44]


# ---------------------------------------------------------------------------
# Per-Lane worktree setup (#65, ADR-0008)
# ---------------------------------------------------------------------------


class _SpyWorktreeSetup:
    """A scripted :class:`~git_loopy.worktree.WorktreeSetup` for the Lane e2e.

    Records each ``run(worktree)`` call together with how many sessions the fake
    client had created *at that moment* — used to prove a given Lane's own setup
    ran before that same Lane's own session started (matched by working
    directory). Under Rolling dispatch there is no global ordering across
    Lanes: one Lane's setup may overlap a sibling Lane's already-running
    session (#219 criteria #2/#3), so the snapshot is only meaningful when
    compared against the matching Lane's own session index, not in aggregate.
    Returns a scripted :class:`~git_loopy.worktree.SetupResult` so a test can
    drive the green path or a surfaced-failure path without touching a real
    subprocess.
    """

    def __init__(
        self, client: _ParallelFakeClient, *, result: SetupResult | None = None
    ) -> None:
        self._client = client
        self._result = result or SetupResult(command="echo prepared")
        self.calls: list[tuple[Path, int]] = []

    def run(self, worktree: Path) -> SetupResult:
        self.calls.append((Path(worktree), len(self._client.created)))
        return self._result


def _diag_log(tmp_path: Path) -> str:
    """The run's human-readable diagnostics log (``.git-loopy/logs/<...>.log``)."""
    logs_dir = tmp_path / ".git-loopy" / "logs"
    return next(logs_dir.glob("*.log")).read_text(encoding="utf-8")


def _wire_two_lane_rolling(
    tmp_path: Path, monkeypatch
) -> tuple[FakeGitClient, FakeGitHubClient, _ParallelFakeClient, RunConfig]:
    """Wire a green two-Lane Run (issues 42/43, ``parallel-safe``) via ``run``.

    Returns the fakes so a test can assert on them and inject its own
    ``_make_worktree_setup`` seam (else the real factory's auto-detect no-op runs
    against the fake's on-disk-absent worktrees).
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner()
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )
    return fake_git, fake_gh, fake_client, cfg


@dataclass
class _TerminalFailureExecutionHost:
    """A complete host double that never starts an Agent session."""

    git: FakeGitClient
    placement: Placement = "fake"
    isolation_grade: IsolationGrade = "workspace separation only"
    capacity: int = 4
    calls: list[ContributionRequest] = field(default_factory=list)

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        self.calls.append(request)
        calls_for_issue = sum(
            call.issue_ref == request.issue_ref for call in self.calls
        )
        if calls_for_issue > 1:
            path = self.git.root / "host" / f"issue-{request.issue_ref}"
            branch = f"host/contribution/issue-{request.issue_ref}"
            self.git.add_worktree(path, branch=branch, base=request.base_revision)
            self.git.remove_worktree(path)
            return ContributionSuccess(
                branch=branch,
                sha="0000000000000000000000000000000000000001",
                events=(),
                placement=self.placement,
                isolation_grade=self.isolation_grade,
                ending=SessionOutcomeRecord(
                    outcome=None,
                    progressed=True,
                    termination=SessionTermination.COMPLETED,
                ),
            )
        if request.issue_ref == 42:
            return ContributionFailure(
                reason="fake_never_started",
                classification="never_started",
                ending=None,
            )
        return ContributionFailure(
            reason="fake_stall",
            classification="stall",
            ending=None,
        )


@dataclass
class _RepeatedDispatchFailureHost(_TerminalFailureExecutionHost):
    """A remote host that refuses enough dispatches to strain its capacity."""

    failures_remaining: int = 14

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        if self.failures_remaining:
            self.failures_remaining -= 1
            return ContributionFailure(
                reason="fake_dispatch_refused",
                classification="never_started",
                ending=None,
            )
        self.calls.append(request)
        return await super().run_contribution(request)


def test_repeated_never_started_dispatches_narrow_the_existing_host_pressure(
    tmp_path, monkeypatch
) -> None:
    """Dispatch refusal reuses host/setup pressure; it is not a Strike signal."""
    _fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    host = _RepeatedDispatchFailureHost(git=_fake_git)
    built: list[loop_module._ParallelLoop] = []
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(*args, **{**kwargs, "execution_host": host})
        built.append(instance)
        return instance

    _wire_production_pressure(monkeypatch)
    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    assert asyncio.run(loop_module.run(cfg)) == 0

    assert built[0]._scheduler is not None
    assert built[0]._scheduler.effective_limit < host.capacity
    assert [built[0]._serial._attempts.strikes(ref) for ref in (42, 43)] == [0, 0]
    assert any(
        event["pressure"] == "host"
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.concurrency.changed"
    )


def test_sustained_dispatch_refusal_ends_the_run_as_an_environment_failure(
    tmp_path, monkeypatch
) -> None:
    """A host that cannot start work must not keep a zero-Lane Run alive."""
    _fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    host = _RepeatedDispatchFailureHost(git=_fake_git, failures_remaining=15)
    built: list[loop_module._ParallelLoop] = []
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(*args, **{**kwargs, "execution_host": host})
        built.append(instance)
        return instance

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    assert asyncio.run(loop_module.run(cfg)) == loop_module.exit_code_for(
        "preflight_failed"
    )
    assert [built[0]._serial._attempts.strikes(ref) for ref in (42, 43)] == [0, 0]


def test_parallel_loop_finalizes_a_substituted_host_failure_without_a_session(
    tmp_path, monkeypatch
) -> None:
    """A fake host is complete when exercised by ``_ParallelLoop`` itself (#447).

    Drives the whole blameless cycle ADR-0050 describes with no Agent session
    and no network: a ``never_started`` and a ``stall`` are terminal for their
    contribution, spend neither an **Attempt** nor a **Strike**, hand back the
    placeholder branch they never ran on, and leave their issue eligible — so
    the ordinary **Pool** re-offers it, and the host's second, succeeding
    contribution travels on into **Integration** exactly as a local one would.
    """
    fake_git, _fake_gh, fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    host = _TerminalFailureExecutionHost(git=fake_git)
    built: list[loop_module._ParallelLoop] = []
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(*args, **{**kwargs, "execution_host": host})
        built.append(instance)
        return instance

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0
    # Each issue was offered twice: the blameless failure spent no unit, so it
    # stayed eligible and the ordinary Pool re-offered it.
    assert [request.issue_ref for request in host.calls].count(42) == 2
    assert [request.issue_ref for request in host.calls].count(43) == 2
    assert {request.base_revision for request in host.calls} == {
        "0000000000000000000000000000000000000001"
    }
    # No Agent session, on any path -- the seam is substitutable in fact.
    assert fake_client.created == []
    assert fake_git.active_worktrees == []
    events = _logged_events(tmp_path)
    run_start = next(event for event in events if event["type"] == "wrapper.run.start")
    assert run_start["execution_host"] == {
        "placement": "fake",
        "isolation_grade": "workspace separation only",
        "capacity": 4,
        "starting_lane_limit": 4,
    }
    starts = [
        event for event in events if event["type"] == "wrapper.contribution.start"
    ]
    assert starts
    assert {event["host"] for event in starts} == {"fake"}
    # Both setups use distinct placeholders; the host owns its returned branch.
    run_id = _run_id(tmp_path)
    assert sorted(_lane_branch_deletes(fake_git)) == sorted(
        git_module.lane_branch_name(namespace, ref)
        for namespace in (run_id, f"{run_id}/attempt-2") for ref in (42, 43)
    )
    assert len(built) == 1
    assert built[0]._serial._attempts.state(42) is AttemptState.FRESH
    assert built[0]._serial._attempts.state(43) is AttemptState.FRESH
    assert [built[0]._serial._attempts.strikes(ref) for ref in (42, 43)] == [0, 0]
    # Both blameless failures finalize terminally and ahead of the re-offered
    # contributions, which the host then carried into Integration.
    reasons = [
        contribution.reason for contribution in built[0].finalized_contributions
    ]
    assert len(reasons) == 4
    assert reasons[:2] == ["unchanged_branch", "unchanged_branch"]
    assert len(fake_git.merge_calls) == 2
    # Only the two contributions whose host returned a captured outcome reached
    # the Lane-work boundary; a bare ``unchanged_branch`` end is a host failure
    # (#681).
    finished = {event["contribution_id"] for event in _work_finished(tmp_path)}
    failed = {
        event["contribution_id"]
        for event in events
        if event["type"] == "wrapper.contribution.end"
        and event["reason"] == "unchanged_branch"
    }
    assert len(finished) == 2
    assert len(failed) == 2
    assert finished.isdisjoint(failed)


@dataclass
class _DefeatThenPublishExecutionHost:
    """One issue defeated outright, and one held until that defeat is charged.

    The **Execution host** seam is the deterministic way to stage the one
    ordering this test is about: the defeated issue's last **Strike** has to be
    charged *while another contribution is still in flight*, so a Run that
    still wound down on Strikes would have work to drain. With a ceiling of one
    Strike, the timeout ending defeats its issue in a single attempt.
    """

    git: FakeGitClient
    loops: list[Any]
    held_ref: int
    defeated_ref: int
    placement: Placement = "fake"
    isolation_grade: IsolationGrade = "workspace separation only"
    capacity: int = 4
    #: Bound on the hold, so a Run that never charges the defeat fails as a
    #: readable assertion rather than as a test-suite timeout.
    hold_limit: int = 5000

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        branch = git_module.lane_branch_name(request.run_id, request.issue_ref)
        if request.issue_ref != self.held_ref:
            return ContributionSuccess(
                branch=branch,
                sha=request.base_revision,
                events=(),
                placement=self.placement,
                isolation_grade=self.isolation_grade,
                ending=SessionOutcomeRecord(
                    outcome=SessionOutcome.TIMEOUT,
                    progressed=False,
                    termination=SessionTermination.COMPLETED,
                ),
            )
        for _ in range(self.hold_limit):
            if any(
                loop._serial._attempts.skipped(self.defeated_ref)
                for loop in self.loops
            ):
                break
            await asyncio.sleep(0.001)
        else:  # pragma: no cover - only on a regression that never charges it
            raise AssertionError("the defeat was never charged while work was open")
        source = self.git.add_worktree(
            self.git.root / f"host-source-{request.issue_ref}",
            branch=branch,
            base=request.base_revision,
        )
        source.simulate_agent_commit(
            subject=f"feat: issue {request.issue_ref}",
            body=f"Closes #{request.issue_ref}",
        )
        self.git.remove_worktree(source.root)
        return ContributionSuccess(
            branch=branch,
            sha=source.head_sha(),
            events=(),
            placement=self.placement,
            isolation_grade=self.isolation_grade,
            ending=SessionOutcomeRecord(
                outcome=None,
                progressed=True,
                termination=SessionTermination.COMPLETED,
            ),
        )


def test_a_defeated_issue_never_winds_the_parallel_run_down(
    tmp_path, monkeypatch
) -> None:
    """A Strike skips its issue and nothing else (ADR-0070).

    Before ADR-0070 a defeat in one Lane latched a Run-wide abort that drained
    every sibling and had to be lifted again by a green publication (#457). A
    Strike is now the issue's own: one issue is defeated while another is still
    in flight, and the sibling publishes into a Run that never announced a
    **Wind-down** at all.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    built: list[loop_module._ParallelLoop] = []
    host = _DefeatThenPublishExecutionHost(
        git=fake_git, loops=built, held_ref=42, defeated_ref=43
    )
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(*args, **{**kwargs, "execution_host": host})
        built.append(instance)
        return instance

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    async def _bounded() -> int:
        return await asyncio.wait_for(
            loop_module.run(
                RunConfig(
                    model="claude-opus-4.8-max",
                    issue_source="github",
                    max_iterations=0,
                    max_nmt_strikes=1,
                    verbosity=0,
                    render_reasoning=False,
                )
            ),
            timeout=60,
        )

    asyncio.run(_bounded())

    events = _logged_events(tmp_path)
    assert [
        (event["issue"], event["ending"], event["strikes"], event["outcome"])
        for event in events
        if event["type"] == "wrapper.strike"
    ] == [(43, "timeout", 1, "skip")]
    assert not any(
        event["type"] in {"wrapper.stop.requested", "wrapper.stop.lifted"}
        for event in events
    )
    assert [ref for ref, _ in fake_gh.issue_close_calls] == [42]


@dataclass
class _ForeignBranchExecutionHost:
    """A host double that contributes on a branch it named itself."""

    placement: Placement = "fake"
    isolation_grade: IsolationGrade = "workspace separation only"
    capacity: int = 4
    calls: list[ContributionRequest] = field(default_factory=list)

    def contributed_branch(self, issue_ref: int | str) -> str:
        return f"host/contributed/issue-{issue_ref}"

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        self.calls.append(request)
        return ContributionSuccess(
            branch=self.contributed_branch(request.issue_ref),
            sha=request.base_revision,
            events=(),
            placement=self.placement,
            isolation_grade=self.isolation_grade,
            ending=SessionOutcomeRecord(
                outcome=SessionOutcome.NO_PROGRESS,
                progressed=False,
                termination=SessionTermination.COMPLETED,
            ),
        )


def test_parallel_loop_reclaims_the_placeholder_a_substituted_host_did_not_use(
    tmp_path, monkeypatch
) -> None:
    """A Lane branch no host ever contributed on is reaped (#447, ADR-0050 §F).

    Dispatch always cuts the deterministic Lane branch locally, because that is
    what the ``local`` placement needs. A substituted host that contributes on
    a branch of its own leaves that placeholder behind holding nothing — and
    §F's collection rule cannot reach it, since it is neither merged into base
    nor named by the closing issue. So the Run reclaims it at the seam, exactly
    as it already does for a host failure that never ran.

    The branch a host *did* contribute on is untouched: only a placeholder the
    host declined to use is discarded.
    """
    fake_git, _fake_gh, fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    host = _ForeignBranchExecutionHost()
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        return real_parallel_loop(*args, **{**kwargs, "execution_host": host})

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0
    run_id = _run_id(tmp_path)
    placeholders = {
        git_module.lane_branch_name(run_id, ref) for ref in (42, 43)
    }
    assert set(_lane_branch_deletes(fake_git)) == placeholders
    # The host's own branches are never touched by the placeholder reclamation.
    assert not any(
        host.contributed_branch(ref) in fake_git.branch_deletes for ref in (42, 43)
    )
    assert fake_git.active_worktrees == []
    assert fake_client.created == []


@pytest.mark.parametrize("salvage_fails", [False, True], ids=["salvaged", "unsalvaged"])
def test_parallel_loop_discards_a_dirty_placeholder_branch_the_host_declined(
    tmp_path, monkeypatch, salvage_fails: bool
) -> None:
    """Salvage must not strand the deterministic Lane branch (#452, #447).

    **Salvage** exists so no reclamation destroys work, and it commits a dirty
    tree before reclaiming it. A placeholder a substituted host declined holds
    no work to protect — setup residue at most — so the salvage commit does not
    buy the branch a reprieve. Retaining it would be actively harmful: the
    re-offer that a blameless failure asks for cuts the *same* deterministic
    branch, and a survivor makes that dispatch fail for the rest of the Run,
    passing the issue over every time it comes up.

    So the branch goes whenever the workspace was reclaimed. The one case that
    keeps it is the one case salvage keeps the workspace for — a salvage that
    failed, where the branch is still checked out and still holds the work.
    """
    fake_git, _fake_gh, fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    real_add_worktree = fake_git.add_worktree
    lanes: list[FakeGitClient] = []

    def _dirty_worktree(path, *, branch: str, base: str) -> FakeGitClient:
        child = real_add_worktree(path, branch=branch, base=base)
        child.dirty = True
        if salvage_fails:
            child.commit_error = git_module.GitError(
                ["git", "commit", "-m", "checkpoint"], 1, "index.lock exists"
            )
        lanes.append(child)
        return child

    monkeypatch.setattr(fake_git, "add_worktree", _dirty_worktree)
    host = _ForeignBranchExecutionHost()
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        return real_parallel_loop(*args, **{**kwargs, "execution_host": host})

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0
    run_id = _run_id(tmp_path)
    placeholders = {git_module.lane_branch_name(run_id, ref) for ref in (42, 43)}
    if salvage_fails:
        # Nothing is discarded while the work is still only on disk, and the
        # workspace stays claimable, so the Run-exit actor retries the salvage.
        assert set(_lane_branch_deletes(fake_git)) == set()
        assert sorted(fake_git.active_worktrees) == sorted(
            add[0] for add in _lane_worktree_adds(fake_git)
        )
        assert [lane.commit_messages for lane in lanes] == [
            [checkpoint_message(ref)] * 2 for ref in (42, 43)
        ]
    else:
        # Salvaged once, then the placeholder and its branch both go.
        assert [lane.commit_messages for lane in lanes] == [
            [checkpoint_message(ref)] for ref in (42, 43)
        ]
        assert set(_lane_branch_deletes(fake_git)) == placeholders
        assert fake_git.active_worktrees == []


@dataclass
class _RemoteBranchExecutionHost:
    """A host double whose completed branches must be fetched before Integration."""

    git: FakeGitClient
    placement: Placement = "github-actions"
    isolation_grade: IsolationGrade = "machine boundary"
    capacity: int = 4
    preflight_calls: list[tuple[str, str]] = field(default_factory=list)

    async def run_preflight(
        self, *, run_id: str, base_revision: str
    ) -> HostPreflight:
        self.preflight_calls.append((run_id, base_revision))
        return HostPreflight(passed=True)

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        ref = f"refs/heads/host/contribution/issue-{request.issue_ref}"
        source = self.git.add_worktree(
            self.git.root / f"host-source-{request.issue_ref}",
            branch=f"host/source/issue-{request.issue_ref}",
            base=request.base_revision,
        )
        source.simulate_agent_commit(
            subject=f"feat: remote issue {request.issue_ref}",
            body=f"Closes #{request.issue_ref}",
        )
        self.git.remove_worktree(source.root)
        remote = "https://example.test/owner/repo.git"
        self.git.remote_refs[(remote, ref)] = source
        return ContributionSuccess(
            branch=None,
            remote=remote,
            ref=ref,
            sha=source.head_sha(),
            events=(),
            placement=self.placement,
            isolation_grade=self.isolation_grade,
            ending=SessionOutcomeRecord(
                outcome=None,
                progressed=True,
                termination=SessionTermination.COMPLETED,
            ),
        )


def test_run_start_discloses_host_metering_and_ci_identity_once(
    tmp_path, monkeypatch
) -> None:
    """Run-start retains the source's visibility without another GitHub read."""
    fake_git, fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    fake_gh.repo = gh_module.Repo(
        owner="x", name="y", default_branch="main", visibility="PUBLIC"
    )
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    host = _RemoteBranchExecutionHost(fake_git)
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        return real_parallel_loop(*args, **{**kwargs, "execution_host": host})

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    assert asyncio.run(loop_module.run(cfg)) == 0

    starts = [
        event
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.run.start"
    ]
    assert len(starts) == 1
    assert starts[0]["execution_host"]["placement"] == "github-actions"
    assert starts[0]["host_metering"]["state"] == "free"
    assert starts[0]["ci_trigger_identity"]["can_trigger_downstream_ci"] is False
    # The Parallel path emits its own `wrapper.run.start` (#817): a disclosure
    # wired on only one of the two call sites is the drift this catches.
    expected_yield = "utility" if sys.platform == "darwin" else "unsupported"
    assert starts[0]["host_yield"]["state"] == expected_yield


def test_parallel_loop_materializes_remote_contributions_before_integration(
    tmp_path, monkeypatch
) -> None:
    fake_git, _fake_gh, fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    host = _RemoteBranchExecutionHost(fake_git)
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        return real_parallel_loop(*args, **{**kwargs, "execution_host": host})

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0
    run_id = _run_id(tmp_path)
    materialized = {
        f"git-loopy/{run_id}/materialized/issue-{ref}" for ref in (42, 43)
    }
    assert {branch for _remote, _sha, branch in fake_git.fetch_calls} == materialized
    assert materialized <= set(fake_git.branch_deletes)
    assert fake_client.created == []


@dataclass
class _AbsentRemoteExecutionHost:
    """A host double that promises a remote ref it never published."""

    placement: Placement = "github-actions"
    isolation_grade: IsolationGrade = "machine boundary"
    capacity: int = 4

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        return ContributionSuccess(
            branch=None,
            remote="https://example.test/owner/repo.git",
            ref=f"refs/heads/host/contribution/issue-{request.issue_ref}",
            sha="a" * 40,
            events=(),
            placement=self.placement,
            isolation_grade=self.isolation_grade,
            ending=SessionOutcomeRecord(
                outcome=SessionOutcome.TIMEOUT,
                progressed=False,
                termination=SessionTermination.TIMED_OUT,
            ),
        )


def test_parallel_loop_treats_a_proven_missing_remote_ref_as_a_breach(
    tmp_path, monkeypatch
) -> None:
    fake_git, _fake_gh, fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    built: list[loop_module._ParallelLoop] = []
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(
            *args, **{**kwargs, "execution_host": _AbsentRemoteExecutionHost()}
        )
        built.append(instance)
        return instance

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0
    assert fake_git.fetch_calls == []
    assert fake_client.created == []
    assert len(built) == 1
    # Each breach charges its own issue one Strike (ADR-0070).
    assert [built[0]._serial._attempts.strikes(ref) for ref in (42, 43)] == [1, 1]


@dataclass
class _RemoteStallThenLocalExecutionHost:
    """A remote host whose unresponsive first attempt is retried by the Run."""

    git: FakeGitClient
    placement: Placement = "github-actions"
    isolation_grade: IsolationGrade = "machine boundary"
    capacity: int = 4
    calls: list[ContributionRequest] = field(default_factory=list)

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        self.calls.append(request)
        ending = SessionOutcomeRecord(
            outcome=None,
            progressed=True,
            termination=SessionTermination.COMPLETED,
        )
        if sum(call.issue_ref == request.issue_ref for call in self.calls) == 1:
            return ContributionSuccess(
                branch=None,
                remote="https://example.test/owner/repo.git",
                ref=f"refs/heads/host/contribution/issue-{request.issue_ref}",
                sha="a" * 40,
                events=(),
                placement=self.placement,
                isolation_grade=self.isolation_grade,
                ending=ending,
            )
        path = self.git.root / "host" / f"issue-{request.issue_ref}"
        branch = f"host/contribution/issue-{request.issue_ref}"
        self.git.add_worktree(path, branch=branch, base=request.base_revision)
        self.git.remove_worktree(path)
        return ContributionSuccess(
            branch=branch,
            sha=request.base_revision,
            events=(),
            placement="local",
            isolation_grade="workspace separation only",
            ending=ending,
        )


def test_parallel_loop_reoffers_an_unreachable_remote_without_a_strike(
    tmp_path, monkeypatch
) -> None:
    fake_git, _fake_gh, fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )

    def _unreachable(remote: str, ref: str) -> str | None:
        raise git_module.GitError(
            ["git", "ls-remote", remote, ref], 128, "connection timed out"
        )

    monkeypatch.setattr(fake_git, "probe_remote_ref", _unreachable)
    host = _RemoteStallThenLocalExecutionHost(git=fake_git)
    built: list[loop_module._ParallelLoop] = []
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(*args, **{**kwargs, "execution_host": host})
        built.append(instance)
        return instance

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0
    assert [request.issue_ref for request in host.calls].count(42) == 2
    assert [request.issue_ref for request in host.calls].count(43) == 2
    assert fake_client.created == []
    assert len(built) == 1
    assert [built[0]._serial._attempts.strikes(ref) for ref in (42, 43)] == [0, 0]


@dataclass
class _NoProgressEndingExecutionHost:
    """A host whose branch head moved but whose ending reports no progress."""

    placement: Placement = "fake"
    isolation_grade: IsolationGrade = "workspace separation only"
    capacity: int = 4

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        return ContributionSuccess(
            branch=git_module.lane_branch_name(request.run_id, request.issue_ref),
            sha="0000000000000000000000000000000000000009",
            events=(),
            placement=self.placement,
            isolation_grade=self.isolation_grade,
            ending=SessionOutcomeRecord(
                outcome=SessionOutcome.NO_PROGRESS,
                progressed=False,
                termination=SessionTermination.COMPLETED,
            ),
        )


def test_parallel_contribution_disposition_agrees_with_the_ending_it_reports(
    tmp_path, monkeypatch
) -> None:
    """One progress fact per contribution, carried on the outcome (#447, #403).

    A **Lane contribution**'s ending and its scheduler disposition answer the
    same question, and the Run must not answer it twice: before the
    **Execution host** seam, one ``changed`` drove both, so "the ending agrees
    with what the scheduler was told about the same contribution". The seam
    keeps that invariant by reading the progress fact off the ending the
    outcome already carries rather than re-deriving it from the completion SHA
    — a second derivation the local runner's own commit accounting can
    contradict, and which no host can be held to.

    So a contribution the Run has just reported as no-progress is finalized
    ``unchanged_branch`` and never reaches **Integration**, however far its
    branch head appears to have moved.
    """
    fake_git, fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    built: list[loop_module._ParallelLoop] = []
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(
            *args, **{**kwargs, "execution_host": _NoProgressEndingExecutionHost()}
        )
        built.append(instance)
        return instance

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == 0
    assert fake_git.merge_calls == []
    assert fake_gh.issue_close_calls == []
    assert [
        contribution.reason for contribution in built[0].finalized_contributions
    ] == ["unchanged_branch", "unchanged_branch"]


def test_parallel_lane_runs_worktree_setup_before_own_session(
    tmp_path, monkeypatch
) -> None:
    """Each Lane's worktree is prepared once, strictly before ITS OWN session.

    Acceptance (#65, and #219 §criterion #2/#3): ``GIT_LOOPY_WORKTREE_SETUP`` runs
    in each newly created Lane worktree before that same Lane's agent session.
    Under Rolling dispatch there is no barrier forcing every Lane's setup to
    precede every other Lane's session — one Lane's setup may legitimately
    overlap a sibling Lane's already-running session (the retired Wave-barrier
    guarantee this test used to assert no longer holds and is not a bug) — so
    this asserts the narrower, still-true invariant: matched by working
    directory, a Lane's own setup call always sees strictly fewer sessions
    created than the index of that same Lane's own session.
    """
    fake_git, _fake_gh, fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    spy = _SpyWorktreeSetup(fake_client)
    monkeypatch.setattr(loop_module, "_make_worktree_setup", lambda: spy)

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # Setup ran exactly once per Lane worktree (once per Lane creation)...
    add_paths = {p for (p, _b, _base) in _lane_worktree_adds(fake_git)}
    assert len(add_paths) == 2
    setup_paths = [wt for (wt, _n) in spy.calls]
    assert sorted(setup_paths) == sorted(add_paths)
    assert len(fake_client.created) == 2, "both Lane sessions still dispatched"

    # ...and, matched by working directory, each Lane's OWN setup call ran
    # before that SAME Lane's OWN session was created (no barrier across
    # Lanes is asserted or required).
    create_dirs = [
        call["working_directory"] for call in fake_client.create_calls
    ]
    for worktree, sessions_at_setup in spy.calls:
        own_session_index = create_dirs.index(str(worktree))
        assert own_session_index >= sessions_at_setup


def test_parallel_gate_timeout_then_pass_needs_no_recovery_agent(
    tmp_path, monkeypatch
) -> None:
    """An inconclusive gate is re-run in place, not described as red to an Agent."""
    _git, gh, client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    gate = FakeGateRunner(by_issue={42: [_gate_timeout(), True]})
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: gate)

    assert asyncio.run(loop_module.run(cfg)) == 0

    endings = [
        e for e in _logged_events(tmp_path)
        if e["type"] == "wrapper.contribution.end" and e["issue"] == 42
    ]
    assert len(endings) == 1
    assert endings[0]["published"] is True
    assert endings[0]["summary"]["recovery_attempts"] == 0
    assert len([p for p in gate.calls if p.name == "issue-42"]) == 2
    assert not [
        c for c in client.create_calls
        if "/integrate/" in c["working_directory"]
    ]
    assert gh.issue_view(42).state == "CLOSED"


@pytest.mark.parametrize("first_result", ["timeout", "red"])
def test_parallel_green_rerun_publication_refusal_does_not_start_recovery(
    tmp_path, monkeypatch, first_result
) -> None:
    """A publication refusal is not evidence that a passing gate needs repair."""
    git, gh, _client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)

    def unreadable_history(_pre, _head):
        raise git_module.GitError(["git", "log"], 1, "unreadable publication history")

    class PublicationHistoryFailureGate(FakeGateRunner):
        def run(self, worktree):
            result = super().run(worktree)
            if worktree.name == "issue-42" and result.passed:
                stage_git = git.worktree_client(worktree)
                assert stage_git is not None
                monkeypatch.setattr(stage_git, "commits_between", unreadable_history)
            return result

    gate = PublicationHistoryFailureGate(
        by_issue={42: [_gate_timeout() if first_result == "timeout" else False, True]}
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: gate)
    assert asyncio.run(loop_module.run(cfg)) == 0

    events = [
        e for e in _logged_events(tmp_path) if e.get("issue") == 42
    ]
    ending = next(e for e in events if e["type"] == "wrapper.contribution.end")
    assert ending["published"] is False
    assert ending["reason"] == "serial_fallback"
    assert "gate_timeout" not in ending
    expected_agents = 0 if first_result == "timeout" else 1
    assert ending["summary"]["recovery_attempts"] == expected_agents
    assert len([
        e for e in events if e["type"] == "wrapper.integration.recovery_started"
    ]) == expected_agents
    assert len([path for path in gate.calls if path.name == "issue-42"]) == 2
    assert gh.issue_view(42).state == "OPEN"
    assert "integration #42: publication history read failed" in _diag_log(tmp_path)


def _gate_timeout():
    return loop_module.gate_module.GateResult.red(
        ("Python suite",),
        LoopFailure(
            name="Python suite",
            command="uv run pytest",
            returncode=None,
            output_tail="",
            timed_out=True,
            timeout_seconds=1800.0,
        ),
    )


def test_parallel_gate_timeouts_exhaust_shared_bound_and_name_row(
    tmp_path, monkeypatch
) -> None:
    """Exhaustion is a Recovery handoff, explicitly caused by a gate timeout."""
    _git, gh, client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    gate = FakeGateRunner(by_issue={42: [_gate_timeout()] * 4})
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: gate)

    assert asyncio.run(loop_module.run(cfg)) == 0

    events = _logged_events(tmp_path)
    ending = next(
        e for e in events
        if e["type"] == "wrapper.contribution.end" and e["issue"] == 42
    )
    assert ending["published"] is False
    assert ending["reason"] == "serial_fallback"
    assert ending["gate_timeout"] == {
        "name": "Python suite", "timeout_seconds": 1800.0,
    }
    assert ending["summary"]["recovery_attempts"] == 0
    assert len([p for p in gate.calls if p.name == "issue-42"]) == 4
    assert not [
        c for c in client.create_calls
        if "/integrate/" in c["working_directory"]
    ]
    assert not [e for e in events if e["type"] == "wrapper.integration.recovery_started"]
    assert any(
        e["type"] == "wrapper.serial.requested" and e["issue"] == 42
        for e in events
    )
    assert gh.issue_view(42).state == "OPEN"
    comments = [body for ref, body in gh.issue_comment_calls if ref == 42]
    assert len(comments) == 1
    assert "Python suite" in comments[0] and "timed out" in comments[0]
    reports = [
        line for line in _diag_log(tmp_path).splitlines()
        if "integration #42:" in line and "Recovery handoff" in line
    ]
    assert len(reports) == 1
    assert "Python suite" in reports[0] and "timed out after 1800s" in reports[0]


@pytest.mark.parametrize("timeouts", [0, 1, 2])
def test_parallel_red_gate_gets_recovery_from_current_result(
    tmp_path, monkeypatch, timeouts
) -> None:
    """A red result, with or without earlier timeouts, buys one truthful brief."""
    _git, gh, client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    red = loop_module.gate_module.GateResult.red(
        ("Shell syntax",),
        LoopFailure("Shell syntax", "bash -n check.sh", 2, "syntax error"),
    )
    gate = FakeGateRunner(by_issue={42: [_gate_timeout()] * timeouts + [red, True]})
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: gate)

    assert asyncio.run(loop_module.run(cfg)) == 0

    events = _logged_events(tmp_path)
    recovery = [e for e in events if e["type"] == "wrapper.integration.recovery_started"]
    assert [(e["issue"], e["attempt"], e["max_attempts"]) for e in recovery] == [
        (42, timeouts + 1, 3)
    ]
    briefs = [
        session.send_and_wait_calls[0][0]
        for call, session in zip(client.create_calls, client.created)
        if "/integrate/" in call["working_directory"]
    ]
    assert len(briefs) == 1
    assert "feedback loops are red" in briefs[0]
    assert "Shell syntax" in briefs[0] and "exited 2" in briefs[0]
    assert "Python suite" not in briefs[0]
    assert "timed out" not in briefs[0]
    ending = next(
        e for e in events
        if e["type"] == "wrapper.contribution.end" and e["issue"] == 42
    )
    assert ending["published"] is True
    assert ending["summary"]["recovery_attempts"] == 1
    assert "gate_timeout" not in ending
    assert gh.issue_view(42).state == "CLOSED"


def test_parallel_timeout_after_recovery_does_not_buy_another_agent(
    tmp_path, monkeypatch
) -> None:
    _git, _gh, client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    gate = FakeGateRunner(by_issue={42: [False, _gate_timeout(), True]})
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: gate)

    assert asyncio.run(loop_module.run(cfg)) == 0

    ending = next(
        e for e in _logged_events(tmp_path)
        if e["type"] == "wrapper.contribution.end" and e["issue"] == 42
    )
    assert ending["published"] is True
    assert ending["summary"]["recovery_attempts"] == 1
    assert "gate_timeout" not in ending
    assert len([
        c for c in client.create_calls if "/integrate/" in c["working_directory"]
    ]) == 1


def test_parallel_gate_that_cannot_run_hands_off_without_a_red_brief(
    tmp_path, monkeypatch
) -> None:
    _git, gh, client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)

    class UnavailableGate(FakeGateRunner):
        def run(self, worktree):
            raise loop_module.gate_module.GateError("no runnable feedback loops")

    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: UnavailableGate())
    assert asyncio.run(loop_module.run(cfg)) == 0
    assert not [
        c for c in client.create_calls if "/integrate/" in c["working_directory"]
    ]
    assert all("could not run" in body for _, body in gh.issue_comment_calls)
    assert len(gh.issue_comment_calls) == 2


def test_parallel_integration_reports_a_timed_out_loop_as_a_timeout(
    tmp_path, monkeypatch
) -> None:
    """A loop that exceeds its bound is reported as a timeout (#374, #904).

    A timeout is not a test failure and must not read as one in the record an
    operator reads to explain an inconclusive Integration: the diagnostic names the loop
    **and** says it timed out, so a hung toolchain is not mistaken for a
    contribution that broke the suite.
    """
    _fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    timed_out = LoopFailure(
        name="Python suite",
        command="uv run pytest",
        returncode=None,
        output_tail="",
        timed_out=True,
        timeout_seconds=1800.0,
    )
    monkeypatch.setattr(
        loop_module,
        "_make_gate_runner",
        lambda **_kwargs: FakeGateRunner(default=False, failure=timed_out),
    )

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    diag = _diag_log(tmp_path)
    assert "Python suite" in diag
    assert "timed out after 1800s" in diag


def test_parallel_lane_surfaces_worktree_setup_failure_and_continues(
    tmp_path, monkeypatch
) -> None:
    """A failed setup is surfaced (not swallowed) and never aborts the Run.

    Acceptance (#65): a setup failure is surfaced rather than silently ignored.
    The spy returns a red :class:`SetupResult`; the failure is written to the
    run's diagnostics log for each Lane, yet both Lanes are still dispatched (a
    broken environment does not stop other Lanes' concurrent refill).
    """
    fake_git, _fake_gh, fake_client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    failing = _SpyWorktreeSetup(
        fake_client,
        result=SetupResult(command="./setup.sh", returncode=3, output_tail="boom"),
    )
    monkeypatch.setattr(loop_module, "_make_worktree_setup", lambda: failing)

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    # The failure is surfaced in the diagnostics log for BOTH Lanes...
    diag = _diag_log(tmp_path)
    assert "worktree setup for issue #42 FAILED" in diag
    assert "worktree setup for issue #43 FAILED" in diag
    assert "./setup.sh" in diag and "boom" in diag

    # ...but the Run still dispatched both Lanes (setup failure is non-fatal).
    assert len(failing.calls) == 2
    assert len(fake_client.created) == 2
    assert len(_lane_worktree_adds(fake_git)) == 2



def test_make_worktree_setup_binds_env_command(tmp_path, monkeypatch) -> None:
    """The ``_make_worktree_setup`` factory binds ``GIT_LOOPY_WORKTREE_SETUP``.

    Proves the env-only knob (like ``GIT_LOOPY_SEND_TIMEOUT_SECONDS``) reaches the
    adapter: the configured command runs in the target worktree.
    """
    monkeypatch.setenv("GIT_LOOPY_WORKTREE_SETUP", "  touch fromenv.marker  ")
    setup = loop_module._make_worktree_setup()
    result = setup.run(tmp_path)

    assert (tmp_path / "fromenv.marker").exists()
    assert result.command == "touch fromenv.marker"
    assert result.passed is True


def test_make_worktree_setup_blank_env_treated_as_unset(tmp_path, monkeypatch) -> None:
    """A blank ``GIT_LOOPY_WORKTREE_SETUP`` falls back to auto-detect, not a stub.

    On an empty worktree the auto-detect finds nothing, so a blank env yields a
    passing no-op (``command is None``) — had the factory not treated blank as
    unset, a whitespace command would have been run and ``command`` set instead.
    """
    monkeypatch.setenv("GIT_LOOPY_WORKTREE_SETUP", "   ")
    setup = loop_module._make_worktree_setup()

    assert setup.run(tmp_path).command is None


# ---------------------------------------------------------------------------
# Parallel-mode visibility (#304): saying that Parallel mode is on, and saying
# when it fell back to a serial Iteration for want of eligible Parallel-safe
# work.
# ---------------------------------------------------------------------------


def test_parallel_run_start_reports_parallel_mode_and_lane_cap(
    tmp_path, monkeypatch
) -> None:
    """A Parallel-mode Run says so at Run start, with the resolved Lane cap (#304).

    Requesting Parallel mode used to produce output byte-identical to a serial
    Run, so an operator whose tracker carried no ``parallel-safe`` issue
    reasonably concluded the flag was broken. ``wrapper.run.start`` now carries
    the configured **Lane cap** and the effective Lane limit the Run actually
    resolved (#219 §6 starts at ``min(cap, 3)``), which is what the operator's
    own output is rendered from.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    run_start = next(
        e for e in _logged_events(tmp_path) if e["type"] == "wrapper.run.start"
    )
    assert run_start["parallel_mode"] is True
    assert run_start["lane_cap"] == 2
    assert run_start["effective_lane_limit"] == 2


def test_parallel_over_a_non_rolling_source_reports_the_degrade(
    tmp_path, monkeypatch
) -> None:
    """A source that can never offer Lane work says so, once, at Run start (#414).

    The PRDs backend does not implement
    :class:`~git_loopy.sources.RollingIssueSource` — it has no ``parallel-safe``
    label concept — so **Parallel mode** degrades entirely to the serial path.
    The degrade is correct and strands nothing (#348 §5); until this Event it
    was also invisible, leaving the Run-start banner's **Lane cap** as the
    operator's only signal and a Run byte-identical to a serial one underneath
    it.

    Asserted on the Event log rather than the rendered line, and with an empty
    Pool, because the degrade is a fact about *dispatch* — it holds before any
    candidate is read.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(fake_git=fake_git, scripted_events=[]),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="prds",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 0

    events = _logged_events(tmp_path)
    degrades = [e for e in events if e["type"] == "wrapper.parallel.degraded"]
    assert len(degrades) == 1
    assert degrades[0]["reason"] == "source_not_rolling_capable"
    assert degrades[0]["lane_cap"] == 2
    assert degrades[0]["issue_source"] == "prds"
    assert degrades[0]["iter"] is None
    # Immediately after the banner it qualifies, and before any Iteration.
    types = [e["type"] for e in events]
    assert types.index("wrapper.run.start") < types.index(
        "wrapper.parallel.degraded"
    )
    # A backend with no **Membership read** is not a backend with an empty one:
    # ``shallow_membership`` lives on ``RollingIssueSource``, which ``prds``
    # does not implement, so the Run emits no read at all (ADR-0042).
    assert "wrapper.pool.refreshed" not in types


def test_parallel_over_a_rolling_source_reports_no_degrade(
    tmp_path, monkeypatch
) -> None:
    """A Rolling-capable source never reports a degrade, even with nothing eligible.

    #414's third criterion: a **Pool** carrying no ``parallel-safe`` issue is
    #304's **Serial fallback**, already reported per serial **Iteration** with
    its own counted reason. Reporting it as a degrade too would tell the
    operator the source cannot do Lanes when the answer is triage.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
            serial_closes=True,
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    events = _logged_events(tmp_path)
    assert [e for e in events if e["type"] == "wrapper.parallel.degraded"] == []
    assert [
        e for e in events if e["type"] == "wrapper.parallel.serial_fallback"
    ] != []


def test_parallel_reports_serial_fallback_when_nothing_carries_parallel_safe(
    tmp_path, monkeypatch
) -> None:
    """Parallel mode requested, nothing eligible: the Run says so and why (#304).

    The whole pool is plain ``ready-for-agent`` work, so every round falls back
    to a serial **Iteration**. That used to be byte-identical to a serial Run.
    Now the Run names the fallback, the eligible count it found, and the cause
    an operator can act on — nobody applied ``parallel-safe``.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(43, labels=["ready-for-agent"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
            serial_closes=True,
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 0

    events = _logged_events(tmp_path)
    fallbacks = [
        e for e in events if e["type"] == "wrapper.parallel.serial_fallback"
    ]
    assert len(fallbacks) == 1, f"expected one fallback report, got {fallbacks}"
    (fallback,) = fallbacks
    assert fallback["reason"] == "no_parallel_safe_candidates"
    assert fallback["eligible"] == 0
    assert fallback["unavailable"] == 0
    assert fallback["worked"] == 0
    # Run-scoped, not contribution-scoped: it names work that never became a
    # Lane contribution, so it carries no contribution identity.
    assert "contribution_id" not in fallback
    assert "lane_id" not in fallback
    # It precedes the serial Iteration it explains.
    types = [e["type"] for e in events]
    assert types.index("wrapper.parallel.serial_fallback") < types.index(
        "wrapper.iteration.start"
    )
    assert "wrapper.pool.refreshed" not in types
    # Dispatch is unchanged: the plain issue was still worked and closed.
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [43]


def test_parallel_serial_fallback_separates_already_worked_from_unlabelled(
    tmp_path, monkeypatch
) -> None:
    """"Already worked this Run" is a different situation from "none labelled".

    #304's second distinction. Issue 42 carries ``parallel-safe`` and IS worked
    in a Lane; by the time the plain issue 43 gets its serial Iteration the
    eligible count is zero again — but because the Run already worked it, not
    because nobody triaged one. Telling the operator to go label something
    would be wrong.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
            serial_closes=True,
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 0

    fallbacks = [
        e
        for e in _logged_events(tmp_path)
        if e["type"] == "wrapper.parallel.serial_fallback"
    ]
    assert [f["reason"] for f in fallbacks] == ["all_parallel_safe_worked"]
    assert fallbacks[0]["eligible"] == 0
    assert fallbacks[0]["worked"] == 1


def test_parallel_reports_latched_serial_demand_when_it_latches(
    tmp_path, monkeypatch
) -> None:
    """A mixed Pool says its serial half is queued at latch time (#356).

    #304 covered the Pool that carries no ``parallel-safe`` label at all. The
    case it deliberately left out is the **mixed** Pool, where the serial half
    is latched on the driver's first peek and then goes unmentioned for as long
    as the open **Lanes** take to drain — the only signal in that window being
    a Run-start banner that reads as a claim those issues are excluded.

    So the latch itself is reported, and it names how many serial-required
    items the peek saw: "one" and "forty" are different situations, and a
    single latched ref cannot tell them apart.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
            _make_issue(45, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
            serial_closes=True,
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 0

    events = _logged_events(tmp_path)
    latches = [e for e in events if e["type"] == "wrapper.serial.requested"]
    # One report per latch, and the count is re-read each time: the latch
    # releases when its serial turn is granted, so the next peek sees a Pool
    # with one fewer serial-required item and says so.
    assert [latch["issue"] for latch in latches] == [44, 45]
    assert [latch["serial_required"] for latch in latches] == [2, 1]
    assert {latch["reason"] for latch in latches} == {"not_parallel_safe"}
    assert all(latch["refill_stopped"] is True for latch in latches)
    # Scheduler-scoped: it names work that never became a Lane contribution.
    assert all("contribution_id" not in latch for latch in latches)
    assert all("lane_id" not in latch for latch in latches)

    # The first lands when refill stops, not when the serial turn is finally
    # granted: before the Lane it held back finished its own work, and before
    # the fallback report that precedes the serial Iteration.
    types = [e["type"] for e in events]
    lane_closure = next(
        index
        for index, event in enumerate(events)
        if event["type"] == "wrapper.issue.closed" and event.get("issue") == 42
    )
    assert types.index("wrapper.serial.requested") < lane_closure
    assert types.index("wrapper.serial.requested") < types.index(
        "wrapper.iteration.start"
    )
    # Dispatch is unchanged: the Lane still ran and both plain issues drained.
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [42, 44, 45]


def test_parallel_latched_serial_demand_is_visible_even_when_stranded(
    tmp_path, monkeypatch
) -> None:
    """A cap that strands the serial half still leaves the strand in the log (#356).

    ``max_iterations`` is spent by the Lane, so the latched serial demand is
    left latched and un-run: a drain finishes started work rather than starting
    more. Without a latch-time report the whole fact is invisible — the serial
    turn that would have mentioned it never happens.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
            serial_closes=True,
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    events = _logged_events(tmp_path)
    latches = [e for e in events if e["type"] == "wrapper.serial.requested"]
    assert len(latches) == 1, f"the strand must still be reported, got {latches}"
    assert latches[0]["serial_required"] == 1
    # The strand is exactly the case #304's report cannot cover: no serial
    # Iteration ever ran, so nothing else in the log mentions #44.
    assert [e for e in events if e["type"] == "wrapper.iteration.start"] == []


# ---------------------------------------------------------------------------
# The Pin goes first under Rolling dispatch (#430)
# ---------------------------------------------------------------------------


def _wire_rolling_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    issues: list[gh_module.Issue],
    *,
    client_cls: type[_ParallelFakeClient] = _ParallelFakeClient,
    gh_cls: type[FakeGitHubClient] = FakeGitHubClient,
    **gh_kwargs: Any,
) -> FakeGitHubClient:
    """Wire a Rolling Run over ``issues``; the default serial agent closes its issue.

    ``gh_cls`` and ``gh_kwargs`` substitute a tracker fake that fails or hides
    particular reads.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = gh_cls(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=issues,
        **gh_kwargs,
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: client_cls(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
            serial_closes=True,
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    return fake_gh


def _pinned_config(
    pin: int, *, max_iterations: int, max_nmt_strikes: int = 3
) -> RunConfig:
    return RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=max_iterations,
        max_nmt_strikes=max_nmt_strikes,
        verbosity=0,
        render_reasoning=False,
        issue_pin=pin,
    )


def _first_work(events: list[dict[str, Any]]) -> dict[str, Any]:
    """The first unit of work the Run started: a serial Iteration or a Lane."""
    return next(
        event
        for event in events
        if event["type"]
        in {"wrapper.iteration.start", "wrapper.contribution.start"}
    )


def _bindings(events: list[dict[str, Any]]) -> list[tuple[int, str]]:
    return [
        (event["issue"], event["reason"])
        for event in events
        if event["type"] == "wrapper.pickup.bound"
    ]


@pytest.mark.parametrize(
    "case",
    json.loads(
        (Path(__file__).resolve().parents[2] / "conformance" / "rolling-priority.json")
        .read_text(encoding="utf-8")
    )["cases"],
    ids=lambda case: case["name"],
)
def test_rolling_priority_fixture_at_the_complete_run_seam(
    tmp_path, monkeypatch, case
) -> None:
    fake_gh = _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            dataclass_replace(
                _make_issue(issue["number"], labels=issue["labels"]),
                created_at=issue.get("created_at"),
            )
            for issue in case["issues"]
        ],
    )
    cfg = dataclass_replace(_pinned_config(44, max_iterations=1), issue_pin=case["pin"])

    asyncio.run(loop_module.run(cfg))

    events = _logged_events(tmp_path)
    assert _bindings(events) == [tuple(case["expected_binding"])]
    assert _first_work(events)["type"] == case["first_work"]
    assert [n for n, _comment in fake_gh.issue_close_calls] == [case["expected_binding"][0]]
    if case["first_work"] == "wrapper.iteration.start":
        assert not any(e["type"] == "wrapper.contribution.start" for e in events)
        latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
        assert latch["issue"] == case["expected_binding"][0]
        assert events.index(latch) < events.index(_first_work(events))


def test_priority_serial_iterations_still_earn_a_full_lane_refill_turn(
    tmp_path, monkeypatch
) -> None:
    fake_gh = _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "priority"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "priority"]),
        ],
        client_cls=_TimelineFakeClient,
    )
    cfg = dataclass_replace(_pinned_config(44, max_iterations=0), issue_pin=None)
    assert asyncio.run(loop_module.run(cfg)) == 0
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(41, "priority"), (42, "order"), (44, "priority")]
    refill = next(e for e in events if e["type"] == "wrapper.rolling.refill_turn")
    assert refill["reservations"] == 1
    second_latch = [e for e in events if e["type"] == "wrapper.serial.requested"][1]
    assert events.index(refill) < events.index(second_latch)
    lane_end = next(e for e in events if e["type"] == "wrapper.contribution.end")
    second_serial = [e for e in events if e["type"] == "wrapper.iteration.start"][1]
    assert events.index(lane_end) < events.index(second_serial)
    assert [n for n, _comment in fake_gh.issue_close_calls] == [41, 42, 44]


def test_refill_tail_priority_serial_latch_never_binds_over_capacity_priority_lanes(
    tmp_path, monkeypatch
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(40, labels=["ready-for-agent", "priority"]),
            *[
                _make_issue(ref, labels=["ready-for-agent", "priority", "parallel-safe"])
                for ref in (41, 42, 43)
            ],
            _make_issue(44, labels=["ready-for-agent", "priority"]),
        ],
    )
    cfg = dataclass_replace(_pinned_config(44, max_iterations=5), issue_pin=None)
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    bindings = [e for e in events if e["type"] == "wrapper.pickup.bound"]
    assert [(e["issue"], e["iter"] is None) for e in bindings] == [
        (40, False), (41, True), (42, True), (44, False), (43, True),
    ]
    assert len([e for e in events if e["type"] == "wrapper.rolling.refill_turn"]) == 2


@pytest.mark.parametrize("lane_first", [False, True])
@pytest.mark.parametrize("progress", [False, True])
def test_mixed_priority_keeps_parallel_safe_work_in_lanes_and_preserves_order(
    tmp_path, monkeypatch, lane_first, progress
) -> None:
    lane = 41 if lane_first else 44
    serial = 44 if lane_first else 41
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(lane, labels=["ready-for-agent", "priority", "parallel-safe"]),
            _make_issue(serial, labels=["ready-for-agent", "priority"]),
            _make_issue(46, labels=["ready-for-agent", "parallel-safe"]),
        ],
        client_cls=_ParallelFakeClient if progress else _NoProgressFakeClient,
    )
    cfg = dataclass_replace(
        _pinned_config(serial, max_iterations=5, max_nmt_strikes=2), issue_pin=None
    )
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    bindings = [
        e for e in events if e["type"] == "wrapper.pickup.bound"
    ]
    assert bindings[0]["issue"] == (lane if lane_first else serial)
    lane_bindings = [e for e in bindings if e["issue"] == lane]
    assert lane_bindings
    assert all(e["iter"] is None for e in lane_bindings)
    serial_bindings = [e for e in bindings if e["issue"] == serial]
    assert serial_bindings
    assert all(e["iter"] is not None for e in serial_bindings)
    latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
    ordinary = [
        e for e in events if e["type"] == "wrapper.contribution.start" and e["issue"] == 46
    ]
    if ordinary:
        grant = next(e for e in events if e["type"] == "wrapper.iteration.start")
        assert events.index(latch) < events.index(grant) < events.index(ordinary[0])
    if not progress and lane_first:
        lane_end = next(
            e for e in events
            if e["type"] == "wrapper.contribution.end" and e["issue"] == lane
        )
        grant = next(e for e in events if e["type"] == "wrapper.iteration.start")
        assert events.index(latch) < events.index(lane_end) < events.index(grant)
        assert events.index(grant) < events.index(lane_bindings[1])


def test_unread_priority_lane_is_not_taken_serially_when_its_read_recovers(
    tmp_path, monkeypatch
) -> None:
    class UnreadPriorityLane(FakeGitHubClient):
        unread = True

        def issue_view(self, number):
            if (
                number == 41 and self.unread
                and any(frame.function == "refresh_for_preparation" for frame in inspect.stack())
            ):
                self.unread = False
                raise gh_module.GhError(["gh", "issue", "view"], 1, "tracker unavailable")
            return super().issue_view(number)

    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "priority", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "priority"]),
        ],
        gh_cls=UnreadPriorityLane,
    )
    cfg = dataclass_replace(_pinned_config(44, max_iterations=2), issue_pin=None)
    asyncio.run(loop_module.run(cfg))
    bindings = [e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pickup.bound"]
    assert [(e["issue"], e["iter"] is None) for e in bindings] == [
        (44, False), (41, True),
    ]
    assert "Priority peek could not prove admission for #41" in _diag_log(tmp_path)


def test_priority_lane_prefix_larger_than_capacity_preserves_selection_order(
    tmp_path, monkeypatch
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            *[
                _make_issue(ref, labels=["ready-for-agent", "priority", "parallel-safe"])
                for ref in (41, 42, 43)
            ],
            _make_issue(44, labels=["ready-for-agent", "priority"]),
            _make_issue(46, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    cfg = dataclass_replace(_pinned_config(44, max_iterations=4), issue_pin=None)
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [
        (41, "priority"), (42, "priority"), (43, "priority"), (44, "priority"),
    ]
    latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
    grant = next(e for e in events if e["type"] == "wrapper.iteration.start")
    assert latch["issue"] == 44
    assert all(
        events.index(e) < events.index(grant)
        for e in events if e["type"] == "wrapper.contribution.end"
    )


@pytest.mark.parametrize("cached", ["absent", "blocked", "quarantined"])
def test_priority_lane_prefix_refreshes_even_with_an_ordinary_cache_surplus(
    tmp_path, monkeypatch, cached
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "priority", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "priority"]),
            *[
                _make_issue(ref, labels=["ready-for-agent", "parallel-safe"])
                for ref in (46, 47, 48, 49)
            ],
        ],
    )
    original = loop_module.GitHubIssueSource.shallow_membership
    reads = 0

    def membership(source, *, report_failure=True):
        nonlocal reads
        reads += 1
        snapshot = original(source)
        if reads != 1:
            return snapshot
        if cached == "absent":
            return dataclass_replace(
                snapshot, candidates=tuple(c for c in snapshot.candidates if c.ref != 41)
            )
        if cached == "blocked":
            return dataclass_replace(
                snapshot, candidates=tuple(
                    dataclass_replace(c, blocked_by=BlockedByRead(
                        total_count=1, nodes=(BlockerNode(ref="x/y#99", state="open"),)
                    )) if c.ref == 41 else c
                    for c in snapshot.candidates
                ),
            )
        return snapshot

    monkeypatch.setattr(loop_module.GitHubIssueSource, "shallow_membership", membership)
    pickup = loop_module.GitHubIssueSource.pickup
    unread = cached == "quarantined"

    def transient_pickup(source, ref, *, report_failure=True):
        nonlocal unread
        if ref == 41 and unread:
            unread = False
            return Pickup(outcome=loop_module.PICKUP_UNAVAILABLE)
        return pickup(source, ref)

    monkeypatch.setattr(loop_module.GitHubIssueSource, "pickup", transient_pickup)
    cfg = dataclass_replace(_pinned_config(44, max_iterations=2), issue_pin=None)

    async def bounded_run():
        return await asyncio.wait_for(loop_module.run(cfg), timeout=5)

    asyncio.run(bounded_run())
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(41, "priority"), (44, "priority")]
    assert reads >= 2
    latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
    grant = next(e for e in events if e["type"] == "wrapper.iteration.start")
    assert events.index(latch) < events.index(grant)
    assert not any(
        e["type"] == "wrapper.contribution.start" and e["issue"] >= 46 for e in events
    )


def test_refused_priority_serial_pickup_still_refills_deferred_priority_lanes(
    tmp_path, monkeypatch
) -> None:
    class RefusedAtSerialPickup(FakeGitHubClient):
        def issue_view(self, number):
            issue = super().issue_view(number)
            if (
                number == 41
                and any(frame.function == "_iterate" for frame in inspect.stack())
            ):
                return dataclass_replace(
                    issue, labels=[*issue.labels, "task-type:not-a-route"]
                )
            return issue

    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "priority"]),
            _make_issue(44, labels=["ready-for-agent", "priority", "parallel-safe"]),
        ],
        gh_cls=RefusedAtSerialPickup,
    )
    cfg = dataclass_replace(_pinned_config(44, max_iterations=2), issue_pin=None)
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "priority")]
    serial_end = next(e for e in events if e["type"] == "wrapper.iteration.end")
    assert serial_end["outcome"] == "all_skipped"
    lane = next(e for e in events if e["type"] == "wrapper.contribution.start")
    assert events.index(serial_end) < events.index(lane)
    refill = next(e for e in events if e["type"] == "wrapper.rolling.refill_turn")
    assert refill["reservations"] == 1


def test_refused_priority_lane_cannot_suppress_terminal_serial_refusal_forever(
    tmp_path, monkeypatch
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "priority", "task-type:not-a-route"]),
            _make_issue(
                44, labels=[
                    "ready-for-agent", "priority", "parallel-safe", "task-type:not-a-route"
                ],
            ),
        ],
    )
    cfg = dataclass_replace(_pinned_config(44, max_iterations=0), issue_pin=None)

    async def bounded_run():
        return await asyncio.wait_for(loop_module.run(cfg), timeout=3)

    asyncio.run(bounded_run())
    events = _logged_events(tmp_path)
    assert _bindings(events) == []
    assert len([e for e in events if e["type"] == "wrapper.iteration.start"]) == 1
    assert next(e for e in events if e["type"] == "wrapper.run.end")["outcome"] == "all_skipped"


def test_retained_priority_lane_ownership_cannot_suppress_terminal_forever(
    tmp_path, monkeypatch
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            dataclass_replace(
                _make_issue(41, labels=["ready-for-agent", "priority"]),
                blocked_by=BlockedByRead(
                    total_count=1, nodes=(BlockerNode(ref="x/y#99", state="open"),)
                ),
            ),
            _make_issue(44, labels=["ready-for-agent", "priority", "parallel-safe"]),
        ],
    )
    fake_git = loop_module._make_git_client()

    class Uncheckpointable(_ParallelFakeClient):
        async def create_session(self, **kwargs):
            session = await super().create_session(**kwargs)
            working_directory = kwargs.get("working_directory")
            if working_directory is None:
                return session
            real_send = session.send_and_wait

            async def send(prompt, **options):
                result = await real_send(prompt, **options)
                lane_git = fake_git.worktree_client(Path(working_directory))
                assert lane_git is not None
                lane_git.dirty = True
                lane_git.commit_error = git_module.GitError(
                    ["git", "commit"], 1, "checkpoint cannot commit"
                )
                return result

            session.send_and_wait = send
            return session

    client = Uncheckpointable(
        fake_git=fake_git, scripted_events=[_usage_event("claude-opus-4.8-max")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: client)
    cfg = dataclass_replace(_pinned_config(44, max_iterations=0), issue_pin=None)

    async def bounded_run():
        return await asyncio.wait_for(loop_module.run(cfg), timeout=3)

    asyncio.run(bounded_run())
    events = _logged_events(tmp_path)
    assert len([e for e in events if e["type"] == "wrapper.iteration.start"]) == 1
    assert next(e for e in events if e["type"] == "wrapper.contribution.end")["reason"] == "checkpoint_failed"


@pytest.mark.parametrize(
    "refusal",
    ["blocked", "awaiting_merge", "route", "unread_readiness", "malformed",
     "planning", "stale", "unread_view", "lost_ready", "lost_priority"],
)
def test_inadmissible_priority_serial_candidates_do_not_take_the_lane_turn(
    tmp_path, monkeypatch, refusal
) -> None:
    priority = _make_issue(44, labels=["ready-for-agent", "priority"])
    kwargs = {}
    if refusal == "blocked":
        priority = dataclass_replace(priority, blocked_by=BlockedByRead(
            total_count=1, nodes=(BlockerNode(ref="x/y#7", state="open"),)
        ))
    elif refusal == "awaiting_merge":
        priority = dataclass_replace(priority, closing_references=gh_module.ClosingReferences(
            complete=True,
            nodes=(gh_module.ClosingReference(node_id="PR_90", ref="x/y#90"),),
        ))
        kwargs["pull_request_states_by_id"] = {"PR_90": "open"}
    elif refusal == "route":
        priority = dataclass_replace(
            priority, labels=[*priority.labels, "task-type:not-a-route"]
        )
    elif refusal == "unread_readiness":
        priority = dataclass_replace(priority, blocked_by=BlockedByRead(
            total_count=1, nodes=()
        ))
    elif refusal == "malformed":
        priority = dataclass_replace(priority, body="not executable")
    elif refusal == "planning":
        priority = dataclass_replace(priority, title="Spec: a planning document")

    class ChangedPriority(FakeGitHubClient):
        def issue_view(self, number):
            issue = super().issue_view(number)
            if number != 44:
                return issue
            if refusal == "stale":
                return dataclass_replace(issue, state="CLOSED")
            if refusal == "unread_view":
                raise gh_module.GhError(["gh", "issue", "view"], 1, "tracker unavailable")
            if refusal in ("lost_ready", "lost_priority"):
                label = "ready-for-agent" if refusal == "lost_ready" else "priority"
                return dataclass_replace(issue, labels=[v for v in issue.labels if v != label])
            return issue

    _wire_rolling_run(
        tmp_path, monkeypatch,
        [_make_issue(42, labels=["ready-for-agent", "parallel-safe"]), priority],
        gh_cls=ChangedPriority, **kwargs,
    )
    cfg = dataclass_replace(_pinned_config(44, max_iterations=1), issue_pin=None)
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(42, "order")]
    assert _first_work(events)["type"] == "wrapper.contribution.start"
    assert not any(e["type"] == "wrapper.iteration.start" for e in events)


def test_unread_serial_pin_still_holds_priority_and_lanes_back(
    tmp_path, monkeypatch
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "priority"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
        gh_cls=_UnreadableViewGitHubClient, unreadable=44, nth=3,
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=2)))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "pin")]
    assert not any(e["type"] == "wrapper.contribution.start" for e in events)


@pytest.mark.parametrize("unread", [False, True])
def test_priority_peek_takes_no_lease_and_preserves_refused_lease_semantics(
    tmp_path, monkeypatch, unread
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "priority"]),
        ],
    )
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:bradcstevens/git-loopy.git"}
    rival_sha = _rival_lease(fake_git, 44)
    real_probe = fake_git.probe_remote_ref

    def probe(remote, ref):
        if unread and ref == lease_ref(44):
            raise git_module.GitError(["git", "ls-remote"], 128, "no route")
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe)
    cfg = dataclass_replace(_pinned_config(44, max_iterations=0), issue_pin=None)
    exit_code = asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(42, "order")]
    assert _first_work(events)["type"] == "wrapper.contribution.start"
    assert _lease_swaps(fake_git, 44) == []
    assert real_probe("origin", lease_ref(44)) == rival_sha
    end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert end["outcome"] == ("preflight_failed" if unread else "all_skipped")
    assert exit_code == loop_module.exit_code_for(end["outcome"])
    if unread:
        assert "could not be read" in _diag_log(tmp_path)


def test_later_priority_demand_withholds_retry_until_serial_and_refill(
    tmp_path, monkeypatch
) -> None:
    fake_gh = _wire_rolling_run(
        tmp_path, monkeypatch,
        [_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )

    class DemandDuringLane(_NoProgressFakeSession):
        async def send_and_wait(self, prompt, *, timeout=60.0, **extra):
            if self._working_directory:
                fake_gh.seed_issue(_make_issue(
                    44, labels=["ready-for-agent", "priority"]
                ))
            return await super().send_and_wait(prompt, timeout=timeout, **extra)

    client = _TimelineFakeClient(
        fake_git=loop_module._make_git_client(),
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    client._session_cls = DemandDuringLane
    monkeypatch.setattr(loop_module, "_make_client", lambda: client)
    cfg = dataclass_replace(
        _pinned_config(44, max_iterations=3, max_nmt_strikes=2), issue_pin=None
    )
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(42, "order"), (44, "priority"), (42, "order")]
    lanes = [e for e in events if e["type"] == "wrapper.contribution.start"]
    ends = [e for e in events if e["type"] == "wrapper.contribution.end"]
    serial_end = next(e for e in events if e["type"] == "wrapper.iteration.end")
    latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
    assert latch["issue"] == 44
    assert events.index(lanes[0]) < events.index(ends[0]) < events.index(latch)
    assert events.index(ends[0]) < events.index(serial_end) < events.index(lanes[1])
    assert [
        e["strikes"] for e in events if e["type"] == "wrapper.strike" and e["issue"] == 42
    ] == [1, 2]
    (serial_wd, live), = [
        (wd, live) for wd, live in client.live_worktrees if _is_serial_directory(wd)
    ]
    assert live == (serial_wd,)
    refill = next(e for e in events if e["type"] == "wrapper.rolling.refill_turn")
    assert refill["reservations"] == 1


@pytest.mark.parametrize("route_ready", [False, True])
def test_priority_dynamic_admission_prepares_without_binding_and_pickup_revalidates(
    tmp_path, monkeypatch, route_ready
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]),
            _make_issue(44, labels=["ready-for-agent", "priority", "task-type:implementation"]),
        ],
    )
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(
        monkeypatch,
        answer=_elects_lane_model("claude-opus-5") if route_ready else lambda _request: None,
    )
    cfg = _dynamic_parallel_config(
        max_iterations=1, routing={"docs": ("gpt-5.6-terra", "high")}
    )
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    assert _bindings(events) == ([(44, "priority")] if route_ready else [(42, "order")])
    assert len(spied["assessments"]) == 1
    prepared = [
        e for e in events if e["type"] == "wrapper.routing.prepared" and e["issue"] == 44
    ]
    assert prepared
    if route_ready:
        latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
        binding = next(e for e in events if e["type"] == "wrapper.pickup.bound")
        assert events.index(prepared[0]) < events.index(latch) < events.index(binding)
        assert binding["model"] == "claude-opus-5"
        assert not any(e["type"] == "wrapper.contribution.start" for e in events)
    else:
        assert _first_work(events)["type"] == "wrapper.contribution.start"


@pytest.mark.parametrize("slower_refill_lane", [41, 46])
def test_mixed_priority_dynamic_routes_keep_proposals_for_their_own_pickups(
    tmp_path, monkeypatch, slower_refill_lane
) -> None:
    # One refill turn starts #41's retry and #46 as two Lanes whose setups
    # interleave on thread hops, so either may bind first (#741). Holding one
    # refill Lane's pre-Pickup refresh until the other has bound drives each
    # order deterministically.
    other_lane, other_bindings = (46, 1) if slower_refill_lane == 41 else (41, 2)
    refresh = loop_module.GitHubIssueSource.refresh_for_preparation

    def bound(ref):
        return sum(
            e["type"] == "wrapper.pickup.bound" and e["issue"] == ref
            for e in _logged_events(tmp_path)
        )

    def held_refresh(self, item, *, report_failure=True):
        if item.ref == slower_refill_lane and bound(44):
            deadline = time.monotonic() + 10
            while bound(other_lane) < other_bindings:
                assert time.monotonic() < deadline, "the other refill Lane never bound"
                time.sleep(0.005)
        return refresh(self, item)

    monkeypatch.setattr(
        loop_module.GitHubIssueSource, "refresh_for_preparation", held_refresh
    )
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(
                41, labels=[
                    "ready-for-agent", "priority", "parallel-safe", "task-type:implementation"
                ],
            ),
            _make_issue(44, labels=["ready-for-agent", "priority", "task-type:implementation"]),
            _make_issue(46, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]),
        ],
        client_cls=_NoProgressFakeClient,
    )
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))
    cfg = _dynamic_parallel_config(
        max_iterations=4, max_nmt_strikes=2,
        routing={"docs": ("gpt-5.6-terra", "high")},
    )
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    bindings = [e for e in events if e["type"] == "wrapper.pickup.bound"]
    pickups = [(e["issue"], e["iter"] is None) for e in bindings]
    assert pickups[:2] == [(41, True), (44, False)]
    assert sorted(pickups[2:]) == [(41, True), (46, True)]
    assert pickups[3][0] == slower_refill_lane
    assert all(e["model"] == "claude-opus-5" for e in bindings if e["issue"] != 46)
    assert [e["model"] for e in bindings if e["issue"] == 46] == ["gpt-5.6-terra"]
    assert sum("#44:" in request.issue for _, request in spied["assessments"]) == 1
    latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
    lane_end = next(e for e in events if e["type"] == "wrapper.contribution.end")
    assert events.index(latch) < events.index(lane_end) < events.index(bindings[1])


def test_priority_dynamic_prefix_wait_revalidates_without_rebuying_assessments(
    tmp_path, monkeypatch
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            *[
                _make_issue(ref, labels=[
                    "ready-for-agent", "priority", "parallel-safe", "task-type:implementation"
                ])
                for ref in (41, 42, 43)
            ],
            _make_issue(44, labels=["ready-for-agent", "priority", "task-type:implementation"]),
            _make_issue(46, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]),
        ],
    )
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))
    cfg = _dynamic_parallel_config(
        max_iterations=4, routing={"docs": ("gpt-5.6-terra", "high")}
    )
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    bindings = _bindings(events)
    assert sorted(bindings[:-1]) == [(ref, "priority") for ref in (41, 42, 43)]
    assert bindings[-1] == (44, "priority")
    for ref in (41, 42, 43, 44):
        assert sum(f"#{ref}:" in request.issue for _, request in spied["assessments"]) == 1
        assert sum(
            e["type"] == "wrapper.routing.prepared" and e["issue"] == ref for e in events
        ) == 1


@pytest.mark.parametrize("change", ["expired", "unread"])
def test_priority_proposal_recovers_after_expiry_or_transient_revalidation(
    tmp_path, monkeypatch, change
) -> None:
    now = datetime.now(timezone.utc)
    disrupted_proposal = None
    fake_gh = _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            *[
                _make_issue(ref, labels=[
                    "ready-for-agent", "priority", "parallel-safe", "task-type:implementation"
                ])
                for ref in (41, 42, 43, 45, 46)
            ],
            _make_issue(49, labels=["ready-for-agent", "priority", "task-type:implementation"]),
            _make_issue(50, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]),
        ],
    )
    original_init = dynamic_route.DynamicRouter.__init__

    def router_init(router, **kwargs):
        original_init(router, **{**kwargs, "clock": lambda: now})

    monkeypatch.setattr(dynamic_route.DynamicRouter, "__init__", router_init)
    original_available = dynamic_route.DynamicRouter.proposal_available

    async def available(router, proposal, request):
        nonlocal now, disrupted_proposal
        if request.issue_ref == 49 and disrupted_proposal is None:
            disrupted_proposal = proposal
            assert now <= proposal.valid_until
            if change == "expired":
                # Expire this prepared proposal, not whichever Lane sends first.
                now = proposal.valid_until + timedelta(seconds=1)
                result = await original_available(router, proposal, request)
                assert result is False
                return result
            return dynamic_route.RoutingUnavailable(
                reason=dynamic_route.RoutingUnavailableReason.SOURCE_UNAVAILABLE,
                usage=router.usage,
            )
        return await original_available(router, proposal, request)

    monkeypatch.setattr(dynamic_route.DynamicRouter, "proposal_available", available)

    client = _ParallelFakeClient(
        fake_git=loop_module._make_git_client(), scripted_events=[_usage_event("claude-opus-5")],
        serial_closes=True,
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: client)
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))
    cfg = _dynamic_parallel_config(
        max_iterations=8, routing={"docs": ("gpt-5.6-terra", "high")}
    )
    assert asyncio.run(loop_module.run(cfg)) == 0
    events = _logged_events(tmp_path)
    bindings = [
        (e["issue"], e["iter"] is None)
        for e in events if e["type"] == "wrapper.pickup.bound" and e["issue"] != 50
    ]
    assert set(bindings) == {(ref, ref != 49) for ref in (41, 42, 43, 45, 46, 49)}
    if change == "expired":
        assert sorted(bindings[:-1]) == [(ref, True) for ref in (41, 42, 43, 45, 46)]
        assert bindings[-1] == (49, False)
    assert disrupted_proposal is not None
    (resolved,) = [
        event for event in events
        if event["type"] == "wrapper.routing.resolved" and event["issue"] == 49
    ]
    if change == "expired":
        assert resolved["proposal_id"] != disrupted_proposal.proposal_id
    else:
        assert resolved["proposal_id"] == disrupted_proposal.proposal_id
    assert sum("#49:" in request.issue for _, request in spied["assessments"]) == (
        2 if change == "expired" else 1
    )
    assert 49 in [ref for ref, _ in fake_gh.issue_close_calls]
    if change == "expired":
        latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
        ordinary = next(e for e in events if e["type"] == "wrapper.contribution.start" and e["issue"] == 50)
        assert events.index(latch) < events.index(ordinary)


def test_dynamic_priority_peek_recovers_its_second_unread_candidate_read(
    tmp_path, monkeypatch
) -> None:
    original = loop_module.GitHubIssueSource.refresh_for_preparation
    unread = False
    reads = 0

    def refresh(source, item, *, report_failure=True):
        nonlocal unread, reads
        if item.ref == 49:
            reads += 1
        if item.ref == 49 and reads == 2:
            unread = True
            return Pickup(outcome=loop_module.PICKUP_UNAVAILABLE)
        return original(source, item)

    monkeypatch.setattr(loop_module.GitHubIssueSource, "refresh_for_preparation", refresh)
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            *[
                _make_issue(ref, labels=["ready-for-agent", "parallel-safe", "task-type:docs"])
                for ref in (41, 42, 43, 45)
            ],
            _make_issue(49, labels=["ready-for-agent", "priority", "task-type:implementation"]),
            _make_issue(50, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]),
        ],
    )
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))
    cfg = _dynamic_parallel_config(
        max_iterations=5, routing={"docs": ("gpt-5.6-terra", "high")}
    )
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    assert unread
    assert (49, "priority") in _bindings(events)
    assert sum("#49:" in request.issue for _, request in spied["assessments"]) == 1
    assert any(
        e["type"] == "wrapper.routing.prepared" and e["issue"] == 49
        and e["state"] == "unavailable" for e in events
    )


def test_first_priority_routing_source_failure_does_not_settle_admission(
    tmp_path, monkeypatch
) -> None:
    original = dynamic_route.DynamicRouter.prepare
    failed = False

    async def prepare(router, request):
        nonlocal failed
        if request.issue_ref == 49 and not failed:
            failed = True
            return dynamic_route.RoutingUnavailable(
                reason=dynamic_route.RoutingUnavailableReason.SOURCE_UNAVAILABLE,
                usage=router.usage,
            )
        return await original(router, request)

    monkeypatch.setattr(dynamic_route.DynamicRouter, "prepare", prepare)
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]),
            _make_issue(49, labels=["ready-for-agent", "priority", "task-type:implementation"]),
        ],
    )
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))
    cfg = _dynamic_parallel_config(
        max_iterations=3, routing={"docs": ("gpt-5.6-terra", "high")}
    )
    asyncio.run(loop_module.run(cfg))
    events = _logged_events(tmp_path)
    assert failed
    assert (49, "priority") in _bindings(events)
    assert sum("#49:" in request.issue for _, request in spied["assessments"]) == 1


@pytest.mark.parametrize("unexpected", [False, True])
def test_refused_priority_preparation_is_not_rebought_or_allowed_to_crash_lanes(
    tmp_path, monkeypatch, unexpected
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            *[
                _make_issue(ref, labels=["ready-for-agent", "parallel-safe", "task-type:docs"])
                for ref in (41, 42, 43, 45)
            ],
            _make_issue(44, labels=["ready-for-agent", "priority", "task-type:implementation"]),
        ],
    )
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(monkeypatch, answer=lambda _request: None)
    if unexpected:
        async def broken_prepare(_router, _request):
            raise RuntimeError("injected preparation failure")
        monkeypatch.setattr(dynamic_route.DynamicRouter, "prepare", broken_prepare)
    cfg = _dynamic_parallel_config(
        max_iterations=2, routing={"docs": ("gpt-5.6-terra", "high")}
    )
    assert asyncio.run(loop_module.run(cfg)) == 0
    events = _logged_events(tmp_path)
    assert {e["issue"] for e in events if e["type"] == "wrapper.pickup.bound"} == {
        41, 42,
    }
    assert len(spied["assessments"]) == (0 if unexpected else 1)
    prepared = [
        e for e in events if e["type"] == "wrapper.routing.prepared" and e["issue"] == 44
    ]
    assert len(prepared) == 1
    assert prepared[0]["state"] == "unavailable"
    if unexpected:
        assert "injected preparation failure" in _diag_log(tmp_path)


def test_priority_reusable_route_needs_no_new_selector_credit(
    tmp_path, monkeypatch
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]),
            _make_issue(44, labels=["ready-for-agent", "priority", "task-type:implementation"]),
        ],
        client_cls=_NoProgressFakeClient,
    )
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))
    cfg = _dynamic_parallel_config(
        max_iterations=1, routing={"docs": ("gpt-5.6-terra", "high")}
    )
    asyncio.run(loop_module.run(cfg))
    assert len(spied["assessments"]) == 1
    first_log = next((tmp_path / ".git-loopy" / "logs").glob("*.jsonl"))

    asyncio.run(loop_module.run(dataclass_replace(cfg, routing_credit_allowance=Decimal("0"))))

    logs = list((tmp_path / ".git-loopy" / "logs").glob("*.jsonl"))
    second_log = next(path for path in logs if path != first_log)
    events = [json.loads(line) for line in second_log.read_text().splitlines()]
    assert _bindings(events) == [(44, "priority")]
    assert len(spied["assessments"]) == 1
    assert not any(e["type"] == "wrapper.contribution.start" for e in events)
    resolved = next(e for e in events if e["type"] == "wrapper.routing.resolved")
    assert resolved["reused_proposal_id"]


def test_priority_discovered_beside_started_setup_drains_it_before_serial(
    tmp_path, monkeypatch
) -> None:
    import threading
    from git_loopy.interactive.state import LiveRunState

    fake_gh = _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    started = asyncio.Event()
    release = threading.Event()
    completed = threading.Event()
    observations = []

    class DemandDuringSession(_ParallelFakeSession):
        async def send_and_wait(self, prompt, *, timeout=60.0, **extra):
            if str(self._working_directory).endswith("issue-42"):
                await asyncio.wait_for(started.wait(), timeout=5)
                fake_gh.seed_issue(_make_issue(45, labels=["ready-for-agent", "priority"]))
                fake_gh.seed_issue(_make_issue(44, labels=["ready-for-agent", "parallel-safe"]))
            return await super().send_and_wait(prompt, timeout=timeout, **extra)

    client = _TimelineFakeClient(
        fake_git=loop_module._make_git_client(),
        scripted_events=[_usage_event("claude-opus-4.8-max")], serial_closes=True,
    )
    client._session_cls = DemandDuringSession
    monkeypatch.setattr(loop_module, "_make_client", lambda: client)

    class ObservingState(LiveRunState):
        def render(self, event):
            super().render(event)
            if event["type"] == "wrapper.serial.requested":
                observations.append((started.is_set(), completed.is_set()))
                release.set()

    async def scenario():
        event_loop = asyncio.get_running_loop()

        class HeldSetup:
            def run(self, worktree):
                if Path(worktree).name == "issue-43":
                    event_loop.call_soon_threadsafe(started.set)
                    if not release.wait(timeout=5):
                        raise RuntimeError("Priority demand did not release started setup")
                    completed.set()
                return SetupResult(command="prepared")

        monkeypatch.setattr(loop_module, "_make_worktree_setup", lambda: HeldSetup())
        cfg = dataclass_replace(_pinned_config(45, max_iterations=4), issue_pin=None)
        return await asyncio.wait_for(
            loop_module.run(cfg, driver=_ObservingDriver(ObservingState())), timeout=15
        )

    try:
        assert asyncio.run(scenario()) == 0
    finally:
        release.set()
    events = _logged_events(tmp_path)
    assert observations == [(True, False)]
    assert _bindings(events) == [(42, "order"), (43, "order"), (45, "priority"), (44, "order")]
    grant = next(e for e in events if e["type"] == "wrapper.iteration.start")
    for issue in (42, 43):
        end = next(
            e for e in events if e["type"] == "wrapper.contribution.end" and e["issue"] == issue
        )
        assert events.index(end) < events.index(grant)
        assert end["reason"] == "published"
    (serial_wd, live), = [
        (wd, live) for wd, live in client.live_worktrees if _is_serial_directory(wd)
    ]
    assert live == (serial_wd,)


def test_the_run_built_source_accepts_a_serial_required_pin(
    tmp_path, monkeypatch
) -> None:
    """The source the Run builds never refuses a Pin for lacking ``parallel-safe``.

    #396 once refused such a Pin in Parallel mode, and after #458 every Run is
    one — so a refusal keyed on the mode would refuse the most common targeted
    invocation there is (#430).
    """
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(44, labels=["ready-for-agent"])],
    )
    source = loop_module._make_issue_source(
        _pinned_config(44, max_iterations=0),
        tmp_path,
        logging.getLogger("test.pin"),
        github_client=fake_gh,
    )

    assert source.preflight() is None


def test_a_serial_required_pin_is_worked_before_any_lane_is_reserved(
    tmp_path, monkeypatch
) -> None:
    """A serial-required Pin takes serial ownership at Run start (#430).

    Rolling dispatch reserves every refillable Lane first and latches serial
    demand second, so without the Pin's exception the ``parallel-safe`` issue
    would open a Lane ahead of the issue the operator named.
    """
    fake_gh = _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
    )

    assert asyncio.run(loop_module.run(_pinned_config(44, max_iterations=0))) == 0

    events = _logged_events(tmp_path)
    assert _first_work(events)["type"] == "wrapper.iteration.start"
    assert _bindings(events)[0] == (44, "pin")
    # No Lane is reserved until the Pin's serial Iteration ends.
    types = [e["type"] for e in events]
    assert types.index("wrapper.contribution.start") > types.index(
        "wrapper.iteration.end"
    )
    # The latch that held Lanes back is the existing one, naming the Pin.
    latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
    assert (latch["issue"], latch["reason"]) == (44, "not_parallel_safe")
    assert types.index("wrapper.serial.requested") < types.index(
        "wrapper.iteration.start"
    )
    # Closing the Pin does not end a healthy Run: the Lane still works #42.
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [44, 42]


def test_a_serial_required_pin_with_a_cap_of_one_works_only_the_pin(
    tmp_path, monkeypatch
) -> None:
    """``--issue N 1`` spends its only unit on the Pin (#430).

    On the reserve-first order a Lane took the ``parallel-safe`` issue and spent
    the unit, the serial turn was never granted, and the Pin was never worked —
    the silent "worked the head of the order instead" #396 guards against.
    """
    fake_gh = _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
    )

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=1)))

    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "pin")]
    assert [e for e in events if e["type"] == "wrapper.contribution.start"] == []
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [44]


def test_a_pin_that_stays_open_rejoins_the_order_once_spent(
    tmp_path, monkeypatch
) -> None:
    """A Pin is spent by its first binding, not when its issue leaves (#430).

    Every read used to promote the Pin, so a Pin that made no progress headed
    the next serial latch too and was handed a second pinned turn ahead of the
    older serial-required issue.
    """
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
        client_cls=_NoProgressFakeClient,
    )

    # Two Strikes apiece (ADR-0070): #41 is skipped after its retry, which is
    # what lets #44's own retry reach the head of the serial order.
    asyncio.run(
        loop_module.run(_pinned_config(44, max_iterations=6, max_nmt_strikes=2))
    )

    bindings = _bindings(_logged_events(tmp_path))
    assert bindings[:3] == [(44, "pin"), (42, "order"), (41, "order")]
    # Its retry comes back in order, reported as `order`, never `pin` again.
    assert (44, "order") in bindings
    assert [reason for _issue, reason in bindings].count("pin") == 1


def test_a_blocked_pin_is_spent_by_the_serial_iteration_that_skips_it(
    tmp_path, monkeypatch
) -> None:
    """A Blocked Pin still takes the first serial Iteration, and a skip spends it (#430).

    The Pin never bypasses **Readiness** (ADR-0047), so that Iteration records
    the Pin as skipped and binds the next candidate in order. Once spent, the
    Pin no longer heads the next serial latch, however long its blocker stays
    open.
    """
    blocked = BlockedByRead(
        total_count=1, nodes=(BlockerNode(ref="x/y#7", state="open"),)
    )
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent"]),
            _make_issue(42, labels=["ready-for-agent"]),
            _make_issue(44, labels=["ready-for-agent"], blocked_by=blocked),
        ],
    )

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=3)))

    events = _logged_events(tmp_path)
    assert _first_work(events)["type"] == "wrapper.iteration.start"
    skipped = [e["issue"] for e in events if e["type"] == "wrapper.pickup.skipped"]
    assert skipped[0] == 44
    latches = [e["issue"] for e in events if e["type"] == "wrapper.serial.requested"]
    assert latches[:2] == [44, 42]
    assert _bindings(events)[:2] == [(41, "order"), (42, "order")]


def test_an_awaiting_merge_pin_is_spent_by_the_serial_iteration_that_skips_it(
    tmp_path, monkeypatch
) -> None:
    """An Awaiting-merge Pin is passed over and spent, like a Blocked Pin (#695)."""
    awaiting = dataclass_replace(
        _make_issue(44, labels=["ready-for-agent"]),
        closing_references=gh_module.ClosingReferences(
            complete=True,
            nodes=(gh_module.ClosingReference(node_id="PR_90", ref="x/y#90"),),
        ),
    )
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent"]),
            _make_issue(42, labels=["ready-for-agent"]),
            awaiting,
        ],
        pull_request_states_by_id={"PR_90": "open"},
    )

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=3)))

    events = _logged_events(tmp_path)
    skipped = [event for event in events if event["type"] == "wrapper.pickup.skipped"]
    assert skipped[0]["issue"] == 44
    assert skipped[0]["reason"] == "awaiting_pull_request_merge: x/y#90"
    latches = [event["issue"] for event in events if event["type"] == "wrapper.serial.requested"]
    assert latches[:2] == [44, 42]
    assert _bindings(events)[:2] == [(41, "order"), (42, "order")]
    assert not any(
        event["type"] == "wrapper.strike" and event.get("issue") == 44
        for event in events
    )


def _wire_unreadable_pin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    nth: int,
    persistent: bool = False,
) -> None:
    # A Pin's first view is its preflight read, which must pass for the Run to
    # start; the second is the driver's startup peek, the third its own Iteration.
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
        gh_cls=_UnreadableViewGitHubClient,
        unreadable=44,
        nth=nth,
        persistent=persistent,
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)


def test_a_pin_the_startup_peek_could_not_read_is_still_worked_first(
    tmp_path, monkeypatch
) -> None:
    """One failed read must not let a Lane spend ``--issue N 1``'s only unit (#430)."""
    _wire_unreadable_pin(tmp_path, monkeypatch, nth=2)

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=1)))

    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "pin")]
    latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
    # The peek never saw the serial-required half, so it does not count it.
    assert (latch["issue"], latch["serial_required"]) == (44, None)


def test_a_pin_its_own_iteration_could_not_read_keeps_serial_ownership(
    tmp_path, monkeypatch
) -> None:
    """The Pin's Iteration binds the Pin or nothing (#430).

    Its read of the Pin failed while the rest of the Pool answered. Binding the
    head of the order instead would be #396's silent substitution, so it binds
    nothing and keeps serial ownership for the Pin.
    """
    _wire_unreadable_pin(tmp_path, monkeypatch, nth=3)

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=2)))

    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "pin")]
    assert [e for e in events if e["type"] == "wrapper.contribution.start"] == []


class _PinOutsidePoolGitHubClient(FakeGitHubClient):
    """Every Pool listing omits one issue that preflight can still read open.

    The shape of a Pin closed or relabelled between preflight and the Run's
    first Pool read.
    """

    def __init__(self, *, missing: int, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._missing = missing

    def issue_list(self, label: str, state: str = "open") -> gh_module.IssueListPage:
        page = super().issue_list(label, state)
        return dataclass_replace(
            page,
            issues=tuple(i for i in page.issues if i.number != self._missing),
        )


def test_an_unread_pin_does_not_end_the_run_on_the_rest_of_the_pool(
    tmp_path, monkeypatch
) -> None:
    """A Pool whose only other issue is Blocked cannot end the Run before the Pin.

    Binding from the rest of the Pool would find it all Blocked and end
    ``all_blocked``, abandoning a Pin the Run was about to read (#430).
    """
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    blocked = BlockedByRead(
        total_count=1, nodes=(BlockerNode(ref="x/y#44", state="open"),)
    )
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(44, labels=["ready-for-agent"]),
            _make_issue(45, labels=["ready-for-agent"], blocked_by=blocked),
        ],
        gh_cls=_UnreadableViewGitHubClient,
        unreadable=44,
        nth=3,
    )

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=2)))

    assert _bindings(_logged_events(tmp_path))[0] == (44, "pin")


def test_a_serial_pin_lapses_instead_of_draining_the_cap(
    tmp_path, monkeypatch
) -> None:
    """One hold costs one unit; after its bound the remaining unit works a Lane."""
    _wire_unreadable_pin(tmp_path, monkeypatch, nth=2, persistent=True)
    monkeypatch.setattr(loop_module, "_PIN_UNREAD_HOLD_SECONDS", 0.05)

    asyncio.run(
        asyncio.wait_for(
            loop_module.run(_pinned_config(44, max_iterations=2)), timeout=30
        )
    )

    events = _logged_events(tmp_path)
    assert _bindings(events) == [(42, "order")]
    assert [
        e["outcome"] for e in events if e["type"] == "wrapper.iteration.end"
    ] == ["pin_unread"]
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [(e["state"], e["read"]) for e in unread] == [
        ("holding", "tracker"), ("lapsed", "tracker"),
    ]
    assert events.index(unread[-1]) < next(
        i for i, e in enumerate(events) if e["type"] == "wrapper.contribution.start"
    )
    run_ends = [e["outcome"] for e in events if e["type"] == "wrapper.run.end"]
    assert run_ends == ["iteration_cap"]


def test_a_serial_hold_that_spends_the_last_unit_does_not_poll(tmp_path, monkeypatch) -> None:
    class Tracker(FakeGitHubClient):
        views = 0

        def issue_view(self, number: int) -> gh_module.Issue:
            if number == 44:
                self.views += 1
                assert self.views <= 3, "no retry can start work after the cap"
                if self.views == 3:
                    raise gh_module.GhError(["gh", "issue", "view"], 1, "offline")
            return super().issue_view(number)

    _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
        _make_issue(44, labels=["ready-for-agent"]),
    ], gh_cls=Tracker)
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(44, max_iterations=1)), timeout=15,
    ))
    events = _logged_events(tmp_path)
    assert _bindings(events) == []
    assert [e["outcome"] for e in events if e["type"] == "wrapper.iteration.end"] == [
        "pin_unread",
    ]
    assert [e["outcome"] for e in events if e["type"] == "wrapper.run.end"] == [
        "iteration_cap",
    ]
    assert [(e["state"], e.get("outcome")) for e in events if e["type"] == "wrapper.pin.unread"] == [
        ("holding", None), ("ended", "stopped"),
    ]


def test_a_pin_whose_lease_read_fails_keeps_its_serial_iteration(
    tmp_path, monkeypatch
) -> None:
    """A failed Lease read of the Pin binds nothing rather than the next issue (#430).

    An unreadable Lease remote is a read that did not happen, not the Pin
    refused, so its Iteration may not hand the Pin's turn to #42.
    """
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    real_probe = fake_git.probe_remote_ref
    failures = {"left": 1}

    def probe_once_unreadable(remote: str, ref: str) -> str | None:
        if ref == lease_ref(44) and failures["left"]:
            failures["left"] -= 1
            raise git_module.GitError(["git", "ls-remote", remote, ref], 128, "no route")
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe_once_unreadable)

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=2)))

    assert failures["left"] == 0
    assert _bindings(_logged_events(tmp_path)) == [(44, "pin")]


def test_a_pin_that_left_the_pool_is_spent_and_lanes_reopen(
    tmp_path, monkeypatch
) -> None:
    """A complete read without the Pin spends it rather than hold Lanes back (#430)."""
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
        gh_cls=_PinOutsidePoolGitHubClient,
        missing=44,
    )

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=0)))

    events = _logged_events(tmp_path)
    latches = [e["issue"] for e in events if e["type"] == "wrapper.serial.requested"]
    assert latches == [44]
    # The Iteration already granted to the Pin binds the head of the order;
    # after it Lanes reopen instead of re-latching for a Pin that is gone.
    assert _bindings(events)[0] == (42, "order")
    lanes = [e["issue"] for e in events if e["type"] == "wrapper.contribution.start"]
    assert lanes == [43]


def _wire_unlistable_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, failing: frozenset[int]
) -> FakeGitHubClient:
    # A pinned Rolling Run lists three times before any Lane can start: the
    # startup membership refresh, the startup peek, and the Pin's own Iteration.
    fake_gh = _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
        gh_cls=_ListRefusesWhenArmedGitHubClient,
        failing=failing,
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    return fake_gh


def test_a_serial_required_pin_goes_first_when_startup_reads_fail(
    tmp_path, monkeypatch
) -> None:
    """The Pin is classified at preflight, so failed startup reads cannot reorder it.

    The startup membership refresh and the startup peek both fail; the first
    reservation's own refresh would then have given a Lane the only unit (#430).
    """
    fake_gh = _wire_unlistable_pin(tmp_path, monkeypatch, failing=frozenset({1, 2}))

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=1)))

    assert isinstance(fake_gh, _ListRefusesWhenArmedGitHubClient)
    assert fake_gh.list_refusals == 2
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "pin")]
    assert [e for e in events if e["type"] == "wrapper.contribution.start"] == []


def test_a_pin_whose_iteration_read_nothing_keeps_serial_ownership(
    tmp_path, monkeypatch
) -> None:
    """A Pin Iteration whose whole Pool read failed hands no turn to Lanes (#430).

    Its only listing gave out, so the Iteration ends ``pin_unread``
    without having been offered the Pin; the refill turn after it would
    otherwise give the Run's other unit to a Lane.
    """
    _wire_unlistable_pin(tmp_path, monkeypatch, failing=frozenset({3}))

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=2)))

    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "pin")]
    assert [e for e in events if e["type"] == "wrapper.contribution.start"] == []


def test_a_tracker_outage_in_the_pins_iteration_costs_one_unit(
    tmp_path, monkeypatch
) -> None:
    """The Pin waits for the tracker on reads, not on spent Iterations (#430).

    Listings 3-5 fail: the Pin's own Iteration and two polls behind it. Only
    the unread Iteration spends a unit, so a cap of 2 still works the Pin.
    """
    _wire_unlistable_pin(tmp_path, monkeypatch, failing=frozenset({3, 4, 5}))

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=2)))

    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "pin")]
    iterations = [e for e in events if e["type"] == "wrapper.iteration.start"]
    assert len(iterations) == 2


def test_a_parallel_safe_pin_whose_first_read_fails_still_takes_the_first_lane(
    tmp_path, monkeypatch
) -> None:
    """One failed validation read holds the Lanes for the Pin (#430).

    The Pin's first view is its preflight read; the second, failing here, is
    the first Lane walk's validation. Without the hold the walk quarantines
    the Pin and gives the cap's only unit to the next candidate.
    """
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
        gh_cls=_UnreadableViewGitHubClient,
        unreadable=43,
        nth=2,
    )

    asyncio.run(loop_module.run(_pinned_config(43, max_iterations=1)))

    assert _bindings(_logged_events(tmp_path)) == [(43, "pin")]


def test_a_parallel_safe_pin_takes_the_first_lane_reservation(
    tmp_path, monkeypatch
) -> None:
    """A ``parallel-safe`` Pin that is not the oldest still takes Lane one (#430)."""
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )

    assert asyncio.run(loop_module.run(_pinned_config(43, max_iterations=0))) == 0

    events = _logged_events(tmp_path)
    first = _first_work(events)
    assert (first["type"], first["issue"]) == ("wrapper.contribution.start", 43)
    # Only the Pin is promoted: the others keep the oldest-first order.
    assert _bindings(events) == [(43, "pin"), (41, "order"), (42, "order")]


def test_a_parallel_safe_pin_that_stays_open_is_named_once(
    tmp_path, monkeypatch
) -> None:
    """The Lane that binds a ``parallel-safe`` Pin spends it (#430).

    A serial Pickup walks the whole Pool, ``parallel-safe`` members included,
    so an unspent Pin that made no progress in its Lane would head the serial
    Iteration latched for the older serial-required issue.
    """
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
        client_cls=_NoProgressFakeClient,
    )

    asyncio.run(
        loop_module.run(_pinned_config(43, max_iterations=3, max_nmt_strikes=10))
    )

    bindings = _bindings(_logged_events(tmp_path))
    assert bindings[0] == (43, "pin")
    assert set(bindings[:2]) == {(43, "pin"), (42, "order")}
    # The Pin is spent by its first Lane; its retry is an ordinary election
    # (ADR-0070), and the third unit goes to it before the serial issue.
    assert bindings[2] == (43, "order")
    assert (41, "order") not in bindings


def test_a_parallel_safe_pin_with_a_cap_of_one_works_only_the_pin(
    tmp_path, monkeypatch
) -> None:
    """With one unit, the Pin's Lane is the whole Run (#430)."""
    fake_gh = _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )

    asyncio.run(loop_module.run(_pinned_config(43, max_iterations=1)))

    events = _logged_events(tmp_path)
    assert _bindings(events) == [(43, "pin")]
    assert [e for e in events if e["type"] == "wrapper.iteration.start"] == []
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [43]


# ---------------------------------------------------------------------------
# The first Pickup that reads a Pin spends it (#644)
# ---------------------------------------------------------------------------


class _TrackerChangesOnceGitHubClient(FakeGitHubClient):
    """A tracker that changes once, right after the ``nth`` view of ``trigger``.

    ``change`` replaces issues in the store. ``hidden`` is left out of every
    listing until then: the shape of an issue closed after preflight and
    reopened later.
    """

    def __init__(
        self,
        *,
        trigger: int,
        nth: int = 1,
        change: Sequence[gh_module.Issue] = (),
        hidden: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._trigger = trigger
        self._nth = nth
        self._views = 0
        self._change = tuple(change)
        self._hidden = hidden
        self.changed = False

    def issue_view(self, number: int) -> gh_module.Issue:
        issue = super().issue_view(number)
        if number == self._trigger:
            self._views += 1
        if self._views >= self._nth and not self.changed:
            self.changed = True
            for replacement in self._change:
                self.seed_issue(replacement)
        return issue

    def issue_list(self, label: str, state: str = "open") -> gh_module.IssueListPage:
        page = super().issue_list(label, state)
        if self._hidden is None or self.changed:
            return page
        return dataclass_replace(
            page,
            issues=tuple(i for i in page.issues if i.number != self._hidden),
        )


_OPEN_BLOCKER = BlockedByRead(
    total_count=1, nodes=(BlockerNode(ref="x/y#7", state="open"),)
)
_PARALLEL_SAFE = ["ready-for-agent", "parallel-safe"]


def _run_parallel_safe_pin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    first_43: gh_module.Issue,
    hidden: int | None = None,
) -> list[tuple[int, str]]:
    """``--issue 43`` over #41-#43; N=1 isolates Pin spending from Lane retries."""
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=_PARALLEL_SAFE),
            _make_issue(42, labels=_PARALLEL_SAFE),
            first_43,
        ],
        client_cls=_NoProgressFakeClient,
        gh_cls=_TrackerChangesOnceGitHubClient,
        trigger=41,
        change=[_make_issue(43, labels=_PARALLEL_SAFE)],
        hidden=hidden,
    )
    asyncio.run(
        asyncio.wait_for(
            loop_module.run(
                _pinned_config(43, max_iterations=4, max_nmt_strikes=1)
            ),
            timeout=30,
        )
    )
    return _bindings(_logged_events(tmp_path))


def test_a_parallel_safe_pin_the_lane_walk_passes_over_as_blocked_is_spent(
    tmp_path, monkeypatch
) -> None:
    """A Blocked Pin the walk passes over is spent; unblocked later it binds `order` (#644)."""
    bindings = _run_parallel_safe_pin(
        tmp_path,
        monkeypatch,
        first_43=_make_issue(43, labels=_PARALLEL_SAFE, blocked_by=_OPEN_BLOCKER),
    )

    assert (43, "order") in bindings
    assert (43, "pin") not in bindings


def test_a_parallel_safe_pin_absent_from_a_complete_read_is_spent(
    tmp_path, monkeypatch
) -> None:
    """A Pin closed after preflight and reopened later binds `order` (#644)."""
    bindings = _run_parallel_safe_pin(
        tmp_path,
        monkeypatch,
        first_43=_make_issue(43, labels=_PARALLEL_SAFE),
        hidden=43,
    )

    assert (43, "order") in bindings
    assert (43, "pin") not in bindings


def test_a_parallel_safe_pin_whose_readiness_was_unread_stays_live(
    tmp_path, monkeypatch
) -> None:
    """Readiness recovery releases the hold, not work behind the Pin (#995)."""
    class Tracker(FakeGitHubClient):
        lists = 0

        def issue_list(self, label: str, state: str = "open") -> gh_module.IssueListPage:
            page = super().issue_list(label, state)
            self.lists += 1
            if self.lists >= 2:
                self.seed_issue(_make_issue(43, labels=_PARALLEL_SAFE))
            return page

    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(41, labels=_PARALLEL_SAFE),
            _make_issue(43, labels=_PARALLEL_SAFE, blocked_by=BlockedByRead.unprovable()),
        ],
        gh_cls=Tracker,
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=1)), timeout=15
    ))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(43, "pin")]
    assert [
        (e["state"], e["read"]) for e in events if e["type"] == "wrapper.pin.unread"
    ] == [("holding", "readiness"), ("ended", "readiness")]


def test_a_serial_pickup_that_skips_a_blocked_parallel_safe_pin_spends_it(
    tmp_path, monkeypatch
) -> None:
    """The serial Pickup for #44 skips Blocked #43, and that skip spends the Pin (#644)."""
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(43, labels=_PARALLEL_SAFE, blocked_by=_OPEN_BLOCKER),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
        client_cls=_NoProgressFakeClient,
        gh_cls=_TrackerChangesOnceGitHubClient,
        # #44's first view is the startup peek; its second, the serial Pickup's.
        trigger=44,
        nth=2,
        change=[_make_issue(43, labels=_PARALLEL_SAFE)],
    )
    asyncio.run(
        asyncio.wait_for(
            loop_module.run(
                _pinned_config(43, max_iterations=3, max_nmt_strikes=10)
            ),
            timeout=30,
        )
    )

    events = _logged_events(tmp_path)
    skips = [
        (e["issue"], e["reason"])
        for e in events
        if e["type"] == "wrapper.pickup.skipped"
    ]
    assert skips[0][0] == 43
    assert skips[0][1].startswith("blocked_by_open_dependency")
    bindings = _bindings(events)
    assert bindings[0] == (44, "order")
    assert (43, "order") in bindings
    assert [reason for _issue, reason in bindings].count("pin") == 0


# ---------------------------------------------------------------------------
# Truthful termination (#308)
# ---------------------------------------------------------------------------


class _UnreadableViewGitHubClient(FakeGitHubClient):
    """A tracker whose authoritative read of one issue fails, once by default.

    Models the ordinary transient ``gh issue view`` failure (a 502, a dropped
    connection) that :meth:`~git_loopy.sources.GitHubIssueSource.collect_pool`
    has always survived by *skipping* the candidate. By default it self-heals
    on the second ask, which proves the Run waits for evidence and then acts on
    it. ``nth`` picks which read fails, the first by default; ``persistent``
    makes every read from the ``nth`` on fail, for a test that proves what
    bounds a Run whose issue never answers.
    """

    def __init__(
        self, *, unreadable: int, nth: int = 1, persistent: bool = False, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self._unreadable = unreadable
        self._nth = nth
        self._persistent = persistent
        self._views = 0
        self.refusals = 0

    def issue_view(self, number: int) -> gh_module.Issue:
        if number == self._unreadable:
            self._views += 1
        failing = self._views >= self._nth if self._persistent else self._views == self._nth
        if number == self._unreadable and failing:
            self.refusals += 1
            self.issue_view_calls.append(number)
            raise gh_module.GhError(
                ["gh", "issue", "view", str(number)], 1, "HTTP 502"
            )
        return super().issue_view(number)


def test_parallel_never_ends_empty_on_a_partial_pool_read(
    tmp_path, monkeypatch
) -> None:
    """A Pool the Run could not fully read is not an empty Pool (#308, #219 §2.13).

    The **Pool** of a Parallel-mode Run has two halves, and only one of them is
    the **Rolling dispatch** membership cache. Plain (non-``parallel-safe``)
    serial-required work is invisible to that cache — ``RollingPool`` filters
    membership down to Parallel-safe candidates — so the driver's own
    ``collect_pool`` peek is the *only* thing that can see it. When a
    candidate's authoritative read fails, ``collect_pool`` skips it, and the
    resulting collection is byte-identical to the one a genuinely empty tracker
    produces.

    So the Run here holds exactly one eligible issue — plain ``ready-for-agent``
    #44 — and the very first read of it fails. Nothing is Parallel-safe, so no
    **Lane** is ever reserved and the driver reaches its terminal check
    immediately, on that one partial read. Ending there would exit 0 having
    silently abandoned #44.

    Instead the Run withholds the empty-Pool claim, re-reads, finds #44, and
    works it serially — then terminates ``empty_pool`` on evidence.
    """
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = _UnreadableViewGitHubClient(
        unreadable=44,
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(44, labels=["ready-for-agent"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
            serial_closes=True,
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def _bounded() -> int:
        # A Run that never re-reads would spin forever rather than terminate
        # early, so bound it: hanging is a failure, not a pass.
        return await asyncio.wait_for(loop_module.run(cfg), timeout=60)

    exit_code = asyncio.run(_bounded())

    # --- Non-vacuity: the read the terminal decision would have rested on
    #     really did fail.
    assert fake_gh.refusals == 1, "the partial read never happened"

    # --- #44 was not abandoned. It is the whole Pool, so a Run that treated
    #     the partial read as empty would have exited 0 with it still open.
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [44]
    assert fake_gh.issue_view(44).state == "CLOSED"

    # --- And the Run still terminates truthfully once it HAS read the Pool.
    assert exit_code == 0
    run_end = next(
        e for e in _logged_events(tmp_path) if e["type"] == "wrapper.run.end"
    )
    assert run_end["outcome"] == "empty_pool"


class _ListRefusesWhenArmedGitHubClient(FakeGitHubClient):
    """A tracker whose ``gh issue list`` refuses once, on demand.

    The peer of :class:`_UnreadableViewGitHubClient` for the *other* read
    ``collect_pool`` makes. Armed rather than counted so a test can put the
    refusal on one exact call — which is the whole point of #541's Parallel
    half: the same transient failure means something different depending on
    whether it lands on the driver's peek or inside the serial Iteration the
    peek's evidence went on to grant. ``failing`` instead names the 1-based
    listing calls that refuse without arming, for a test that knows the call
    order.
    """

    def __init__(self, *, failing: frozenset[int] = frozenset(), **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._armed = False
        self._failing = failing
        self._lists = 0
        self.list_refusals = 0

    def arm(self) -> None:
        self._armed = True

    def issue_list(self, label: str, state: str = "open"):
        self._lists += 1
        if self._armed or self._lists in self._failing:
            self._armed = False
            self.list_refusals += 1
            self.issue_list_calls.append((label, state))
            raise gh_module.GhError(["gh", "issue", "list"], 1, "HTTP 502")
        return super().issue_list(label, state)


def test_parallel_recovers_when_a_granted_serial_turn_cannot_read_the_pool(
    tmp_path, monkeypatch
) -> None:
    """Proof of work waiting outlives one refused read (#541, #219 §2.13).

    A serial turn is granted only *after* the driver's peek latched serial
    demand — so by the time the Iteration runs, the Run positively knows #44 is
    in the **Pool**. If that Iteration's own ``gh issue list`` then gives out, it
    has disproved nothing: it may not claim the Pool is empty (that is the #541
    bug), and it equally may not end the Run, because the issue it would abandon
    is one the Run can name.

    The unreadable-Pool outcome is therefore terminal only where the serial
    Iteration *is* the Run's whole view of the Pool. Here it is not, so the
    driver polls, re-reads, and works #44 — otherwise a single 502 would decide
    a Run's fate purely on which of two reads it happened to land on.
    """
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = _ListRefusesWhenArmedGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(44, labels=["ready-for-agent"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
            serial_closes=True,
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    # Put the refusal inside the first serial Iteration's own collection —
    # after the peek that proved #44 exists, before the Pickup that would bind
    # it. A call counter could not name that moment; this can.
    real_run_one_iteration = loop_module._Loop._run_one_iteration
    armed = itertools.count(1)

    async def _arm_then_iterate(self, iter_num: int, **kwargs: Any):
        if next(armed) == 1:
            fake_gh.arm()
        return await real_run_one_iteration(self, iter_num, **kwargs)

    monkeypatch.setattr(
        loop_module._Loop, "_run_one_iteration", _arm_then_iterate
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def _bounded() -> int:
        # A Run that never re-reads would spin forever rather than terminate
        # early, so bound it: hanging is a failure, not a pass.
        return await asyncio.wait_for(loop_module.run(cfg), timeout=60)

    exit_code = asyncio.run(_bounded())

    # --- Non-vacuity: the serial Iteration's own Pool read really did refuse,
    #     and that Iteration really did see nothing.
    assert fake_gh.list_refusals == 1, "the serial Iteration's read never failed"
    events = _logged_events(tmp_path)
    collected = [e for e in events if e["type"] == "wrapper.afk_ready.collected"]
    assert collected and collected[0]["issues"] == [], (
        f"expected the first Iteration to collect nothing, got {collected}"
    )

    # --- The #541 regression itself, read off the Iteration that hit the failed
    #     `gh issue list`: it must not record an empty Pool. Before the fix this
    #     Iteration reported `empty_pool`, which the rollup normalizes to
    #     `no_progress` — a Pool that was never read, filed as one that held
    #     nothing.
    iteration_ends = [e for e in events if e["type"] == "wrapper.iteration.end"]
    assert iteration_ends, "expected the refused Iteration to still close"
    assert iteration_ends[0]["outcome"] == "preflight_failed", (
        f"the unread Pool was recorded as {iteration_ends[0]['outcome']!r}"
    )

    # --- #44 was not abandoned over one refused read.
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [44]
    assert fake_gh.issue_view(44).state == "CLOSED"

    # --- And the Run still ends truthfully, on a read that did complete.
    assert exit_code == 0
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "empty_pool"


def test_parallel_keeps_its_proven_empty_pool_when_the_fallback_read_gives_out(
    tmp_path, monkeypatch
) -> None:
    """A proven-empty Pool survives a later read giving out (#541).

    The other end of the same rule. When a Rolling Run finds no Lane work before
    spending a unit, it hands the serial driver a **fallback** Iteration so the
    Run ends on a collection rather than on a scheduler-only outcome. By then
    the Pool's emptiness is already established twice over — the peek that read
    the whole serial-required half, and the authoritative membership refresh the
    terminal outcome rests on — so that Iteration is the accounting for a proven
    fact, not the inquiry into it.

    If *its* ``gh issue list`` gives out, nothing is overturned: a read that
    proved nothing cannot unseat two reads that proved something. Ending at exit
    ``1`` here would tell an operator to go repair a tracker that had just
    answered the question twice.
    """
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = _ListRefusesWhenArmedGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(fake_git=fake_git, scripted_events=[])
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    # Arm on the announcement the driver makes immediately before the fallback
    # Iteration, so the refusal lands on that Iteration's collection and on no
    # earlier read — the two reads that proved the Pool empty must stay intact
    # for this test to be about anything.
    real_report = loop_module._ParallelLoop._report_serial_fallback

    def _arm_then_report(self, scheduler):
        fake_gh.arm()
        return real_report(self, scheduler)

    monkeypatch.setattr(
        loop_module._ParallelLoop, "_report_serial_fallback", _arm_then_report
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def _bounded() -> int:
        return await asyncio.wait_for(loop_module.run(cfg), timeout=60)

    exit_code = asyncio.run(_bounded())

    # --- Non-vacuity: the fallback Iteration's own read really did refuse.
    assert fake_gh.list_refusals == 1, "the fallback Iteration's read never failed"

    # --- The Run reports what it proved, not what the last read failed to see.
    assert exit_code == 0
    events = _logged_events(tmp_path)
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "empty_pool"
    assert fake_client.created == []


class _TimelineFakeClient(_ParallelFakeClient):
    """A client that snapshots the live worktrees as each session is created.

    Under **Rolling dispatch** "a serial **Iteration** ran exclusively" is an
    absence, and an absence is only assertable against a moment. Session
    creation is that moment: the runner creates a session immediately before
    running it, so the worktrees live *then* are the work genuinely overlapping
    it — Lane worktrees and private **Integration stages** alike.
    """

    def __init__(self, *, fake_git: FakeGitClient, **kwargs: Any) -> None:
        super().__init__(fake_git=fake_git, **kwargs)
        self._git = fake_git
        self.live_worktrees: list[tuple[str | None, tuple[str, ...]]] = []

    async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
        live = {path for (path, _b, _base) in self._git.worktree_adds}
        live -= set(self._git.worktree_removes)
        self.live_worktrees.append(
            (kwargs.get("working_directory"), tuple(sorted(str(p) for p in live)))
        )
        return await super().create_session(**kwargs)




def test_parallel_lanes_resume_refilling_after_an_interleaved_serial_iteration(
    tmp_path, monkeypatch
) -> None:
    """Neither class of work starves, and the serial turn owns base alone (#308).

    The existing drain-everything test proves the Lanes-then-serial direction.
    This pins the other one, which is where starvation would actually live: a
    latched serial demand stops **Rolling dispatch** refilling
    (:attr:`RollingScheduler.refillable`), so if the latch never released, every
    **Parallel-safe** issue behind the ones already in flight would sit eligible
    and unworked for the rest of the Run.

    The Pool is #41 (serial-required) plus #42, #43 and #44 (all
    ``parallel-safe``) with a **Lane cap** of 2 — so #44 has no Lane to start
    in when the latch goes on, and is *forced* behind the serial Iteration
    rather than merely happening to follow it. The sequence the Run must
    produce is Lane(#42) + Lane(#43) -> serial(#41) -> Lane(#44):

    * #44's Lane exists at all, which is #219 §5.9's granted refill turn — the
      thing that makes the serial latch a handoff rather than a stop.
    * The serial Iteration ran with only its own Issue clone live: no Lane,
      no private **Integration stage**. §5.5 still grants the serial turn only
      at full Parallel quiescence.
    * The serial Iteration re-collected and rendered its *own* authoritative
      Pool — including #44, which Rolling dispatch had not yet dispatched — and
      chose its own Active issue from it, exactly as a serial Run does (§5.6).
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(41, labels=["ready-for-agent"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    # `serial_closes` picks the LOWEST issue its prompt offers, so numbering the
    # serial-required issue #41 is what makes the serial turn work #41 rather
    # than reaching past Rolling dispatch for the still-undispatched #44.
    fake_client = _TimelineFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
        serial_closes=True,
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def _bounded() -> int:
        return await asyncio.wait_for(loop_module.run(cfg), timeout=60)

    assert asyncio.run(_bounded()) == 0

    # --- Lane(#42) + Lane(#43), serial, Lane(#44): the Run refilled a Lane
    #     AFTER the interleaved serial Iteration, so neither class starved.
    def _issue_of(working_directory: str | None) -> int | None:
        if _is_serial_directory(working_directory):
            return None
        assert working_directory is not None
        return int(Path(working_directory).name.removeprefix("issue-"))

    order = [_issue_of(wd) for (wd, _live) in fake_client.live_worktrees]
    assert order == [42, 43, None, 44], (
        f"expected Lanes -> serial -> a refilled Lane, got {order}"
    )

    # No Lane or Integration stage remains beside the serial Issue clone.
    (serial_wd, live_during_serial) = fake_client.live_worktrees[2]
    assert live_during_serial == (serial_wd,), (
        f"serial Iteration overlapped live worktrees: {live_during_serial}"
    )
    for issue, live in (
        (issue, live)
        for issue, (_wd, live) in zip(order, fake_client.live_worktrees)
        if issue is not None
    ):
        assert any(f"issue-{issue}" in path for path in live), (
            f"expected #{issue}'s own Lane worktree live during its session, "
            f"got {live}"
        )

    # --- It collected its OWN authoritative Pool and performed a serial
    #     **Pickup** over it (#394): #44 was still eligible and undispatched, so
    #     it was in the Pool the runner ordered — but the prompt carries exactly
    #     the one issue the runner bound, not the menu it chose from.
    serial_prompt, _timeout = fake_client.created[2].send_and_wait_calls[0]
    assert "=== Issue #41:" in serial_prompt
    assert "=== Issue #44:" not in serial_prompt, (
        "a serial Iteration is handed one issue, not the whole Pool"
    )
    assert "=== Issue #42:" not in serial_prompt, "#42 was closed by its Lane"
    collected = [
        e
        for e in _logged_events(tmp_path)
        if e["type"] == "wrapper.afk_ready.collected" and 41 in e["issues"]
    ]
    assert collected, "the serial Iteration collected a Pool of its own"
    assert 44 in collected[-1]["issues"], (
        "#44 was still eligible: it is in the Pool, behind the bound head"
    )

    # --- Nothing stranded, and the Run ended on a drained Pool.
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [41, 42, 43, 44]
    run_end = next(
        e for e in _logged_events(tmp_path) if e["type"] == "wrapper.run.end"
    )
    assert run_end["outcome"] == "empty_pool"


class _NoProgressFakeSession(_ParallelFakeSession):
    """An agent session that ends without committing or closing anything.

    The **Strike** machine's whole input is progress, so a fake that always
    commits can never drive one. This one returns its scripted usage and
    nothing else — the "agent thought about it and stopped" shape.
    """

    async def send_and_wait(
        self, prompt: str, *, timeout: float = 60.0, **_extra: Any
    ) -> SessionEvent | None:
        self.send_and_wait_calls.append((prompt, timeout))
        last: SessionEvent | None = None
        for evt in self._scripted_events:
            if self._on_event is not None:
                self._on_event(evt)
            last = evt
        return last


class _NoProgressFakeClient(_ParallelFakeClient):
    _session_cls = _NoProgressFakeSession


@pytest.mark.parametrize(
    ("routing_refused", "lane_refused_first"),
    [(False, False), (True, False), (True, True)],
    ids=["all_blocked", "lane_refused_last", "lane_refused_first"],
)
def test_rolling_terminal_end_records_ordered_refusals_and_notice(
    tmp_path, monkeypatch, routing_refused, lane_refused_first
) -> None:
    from git_loopy.unbound_run_notice import unbound_run_notice

    fake_git, fake_gh, _client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    if lane_refused_first:
        # The Lane-refused candidate is first in §3.2 order. A cache that
        # appends it on release would record #43 ahead of #42.
        fake_gh.seed_issue(_make_issue(
            42,
            labels=["ready-for-agent", "parallel-safe", "task-type:bogus"],
            blocked_by=BlockedByRead(total_count=0),
        ))
        fake_gh.seed_issue(_make_issue(
            43,
            labels=["ready-for-agent", "parallel-safe"],
            blocked_by=BlockedByRead(
                total_count=1, nodes=(BlockerNode(ref="x/y#7", state="open"),)
            ),
        ))
    else:
        fake_gh.seed_issue(_make_issue(
            42,
            labels=["ready-for-agent", "parallel-safe"],
            blocked_by=BlockedByRead(
                total_count=1, nodes=(BlockerNode(ref="x/y#7", state="open"),)
            ),
        ))
        fake_gh.seed_issue(_make_issue(
            43,
            labels=[
                "ready-for-agent", "parallel-safe",
                *(["task-type:bogus"] if routing_refused else []),
            ],
            blocked_by=(
                BlockedByRead(total_count=0)
                if routing_refused
                else BlockedByRead(
                    total_count=2,
                    nodes=(
                        BlockerNode(ref="other/repo#9", state="open"),
                        BlockerNode(ref="x/y#42", state="open"),
                    ),
                )
            ),
        ))
    assert asyncio.run(asyncio.wait_for(loop_module.run(cfg), timeout=20)) == (
        loop_module.exit_code_for("all_skipped" if routing_refused else "all_blocked")
    )
    events = _logged_events(tmp_path)
    end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert end["outcome"] == ("all_skipped" if routing_refused else "all_blocked")
    assert [entry["issue"] for entry in end["refusals"]] == [42, 43]
    skips = [e for e in events if e["type"] == "wrapper.pickup.skipped"]
    if lane_refused_first:
        assert len(skips) == 1 and skips[0]["issue"] == 42
        assert skips[0]["reason"].startswith("routing refused:")
        assert end["refusals"] == [
            {"issue": 42, "reason": skips[0]["reason"]},
            {"issue": 43, "reason": "blocked_by_open_dependency: x/y#7"},
        ]
        assert unbound_run_notice(events, repository="x/y") == [
            "No workable issues: this Run bound nothing and ended all_skipped.",
            "The Run ended because all 2 ready-for-agent issues were skipped: "
            "blocked_by_open_dependency (1), routing refused (1).",
        ]
    elif routing_refused:
        assert end["refusals"][0] == {
            "issue": 42, "reason": "blocked_by_open_dependency: x/y#7"
        }
        assert len(skips) == 1 and skips[0]["issue"] == 43
        assert skips[0]["reason"].startswith("routing refused:")
        assert end["refusals"][1]["reason"] == skips[0]["reason"]
        assert unbound_run_notice(events, repository="x/y") == [
            "No workable issues: this Run bound nothing and ended all_skipped.",
            "The Run ended because all 2 ready-for-agent issues were skipped: "
            "blocked_by_open_dependency (1), routing refused (1).",
        ]
    else:
        assert skips == []
        assert end["refusals"][0] == {
            "issue": 42, "reason": "blocked_by_open_dependency: x/y#7"
        }
        assert end["refusals"][1] == {
            "issue": 43,
            "reason": "blocked_by_open_dependency: other/repo#9, x/y#42",
        }
        assert unbound_run_notice(events, repository="x/y") == [
            "No workable issues: this Run bound nothing and ended all_blocked.",
            "The Run ended because all 2 ready-for-agent issues wait on open blockers.",
            "Blockers outside the Pool: x/y#7, other/repo#9 — resolve them, "
            "or label other work ready-for-agent.",
        ]


@pytest.mark.parametrize("parallel_safe_43", [False, True], ids=["serial", "mixed"])
def test_serial_all_blocked_end_records_its_skips_and_no_refusals(
    tmp_path, monkeypatch, parallel_safe_43
) -> None:
    """#643 scenario (c): a serial Iteration already collects the whole Pool.

    Its collection and Pickup skips are the record, exactly as before, so its
    ``wrapper.run.end`` carries no ``refusals`` — only a Rolling terminal
    decision does.
    """
    from git_loopy.unbound_run_notice import unbound_run_notice

    _fake_git, fake_gh, _client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    fake_gh.seed_issue(_make_issue(
        42,
        labels=["ready-for-agent"],
        blocked_by=BlockedByRead(
            total_count=1, nodes=(BlockerNode(ref="x/y#7", state="open"),)
        ),
    ))
    fake_gh.seed_issue(_make_issue(
        43,
        labels=["ready-for-agent", *(["parallel-safe"] if parallel_safe_43 else [])],
        blocked_by=BlockedByRead(
            total_count=2,
            nodes=(
                BlockerNode(ref="other/repo#9", state="open"),
                BlockerNode(ref="x/y#42", state="open"),
            ),
        ),
    ))
    assert asyncio.run(asyncio.wait_for(loop_module.run(cfg), timeout=20)) == (
        loop_module.exit_code_for("all_blocked")
    )
    events = _logged_events(tmp_path)
    (end,) = [e for e in events if e["type"] == "wrapper.run.end"]
    assert end["outcome"] == "all_blocked"
    assert "refusals" not in end
    collections = [e for e in events if e["type"] == "wrapper.afk_ready.collected"]
    assert collections and collections[-1]["issues"] == [42, 43]
    skips = {
        e["issue"]: e["reason"]
        for e in events
        if e["type"] == "wrapper.pickup.skipped"
    }
    assert skips == {
        42: "blocked_by_open_dependency: x/y#7",
        43: "blocked_by_open_dependency: other/repo#9, x/y#42",
    }
    assert unbound_run_notice(events, repository="x/y") == [
        "No workable issues: this Run bound nothing and ended all_blocked.",
        "The Run ended because all 2 ready-for-agent issues wait on open blockers.",
        "Blockers outside the Pool: x/y#7, other/repo#9 — resolve them, "
        "or label other work ready-for-agent.",
    ]


def test_parallel_serial_iteration_defeat_ends_the_run_all_skipped_never_stuck(
    tmp_path, monkeypatch
) -> None:
    """A serial Iteration's defeat skips its issue; it never stops the Run (ADR-0070).

    #308 once had a serial Iteration's **Strike** latch the same drain-confirmed
    abort a Lane contribution did, ending a Parallel-mode Run ``stuck``. A
    Strike is now charged to the issue that earned it and only skips that
    issue, so the Run carries on until it runs out of eligible work — which,
    with one serial-required issue and an agent that never commits or closes,
    is the very next serial turn.

    With ``max_nmt_strikes=1`` the first no-progress **Iteration** charges the
    issue's only Strike and skips it; the second walks a Pool with nothing left
    to bind and ends the Run ``all_skipped`` — never ``stuck``, and never after
    a **Wind-down** announcement.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(44, labels=["ready-for-agent"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _NoProgressFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,  # unbounded: only running out of work can stop this Run
        max_nmt_strikes=1,
        verbosity=0,
        render_reasoning=False,
    )

    async def _bounded() -> int:
        return await asyncio.wait_for(loop_module.run(cfg), timeout=60)

    exit_code = asyncio.run(_bounded())

    events = _logged_events(tmp_path)
    strikes = [e for e in events if e["type"] == "wrapper.strike"]
    assert [(s["issue"], s["strikes"], s["outcome"]) for s in strikes] == [
        (44, 1, "skip")
    ], f"expected the issue's defeat to skip it, got {strikes}"
    assert not any(e["type"] == "wrapper.stop.requested" for e in events)

    # One worked Iteration, then the serial turn that found nothing to bind.
    starts = [e for e in events if e["type"] == "wrapper.iteration.start"]
    assert len(starts) == 2, f"expected exactly two Iterations, got {len(starts)}"

    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "all_skipped"
    assert exit_code == loop_module.exit_code_for("all_skipped")


@pytest.mark.parametrize(
    ("max_iterations", "ending"),
    [(n, "no_progress") for n in (0, 1, 2, 3, 4)]
    + [(0, ending) for ending in ("timeout", "crash", "no_more_tasks", "content_filtered")],
)
def test_a_parallel_safe_issue_is_retried_in_lanes_until_n_strikes_then_skipped(
    tmp_path, monkeypatch, max_iterations, ending
) -> None:
    """Rolling dispatch honours the per-issue Strike budget (#703, ADR-0070).

    A ``parallel-safe`` issue whose Lane ends without advancing is charged one
    Strike and, while under ``max_nmt_strikes``, takes another Lane in the same
    Run — never two at once. At N Strikes it is skipped and the Run ends
    ``all_skipped`` because nothing else is bindable.
    """
    class EndingSession(_NoProgressFakeSession):
        async def send_and_wait(self, prompt, *, timeout=60.0, **extra):
            if ending == "timeout":
                raise TimeoutError("fixture: lost session")
            if ending == "crash":
                raise ConnectionError("fixture: lost transport")
            if ending == "no_more_tasks":
                self._scripted_events = [_no_more_tasks_event()]
            elif ending == "content_filtered":
                self._scripted_events = [
                    SessionEvent(
                        data=AssistantUsageData(
                            content_filter_triggered=True,
                            finish_reason="content_filter",
                            model="claude-opus-4.8-max",
                        ),
                        id=uuid4(),
                        timestamp=datetime(2026, 5, 16, tzinfo=timezone.utc),
                        type=SessionEventType.ASSISTANT_USAGE,
                    )
                ]
            return await super().send_and_wait(prompt, timeout=timeout, **extra)

    class EndingClient(_NoProgressFakeClient):
        _session_cls = EndingSession

    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
        client_cls=EndingClient,
    )
    cfg = replace(_pinned_config(42, max_iterations=max_iterations), issue_pin=None)

    exit_code = asyncio.run(asyncio.wait_for(loop_module.run(cfg), timeout=60))

    events = _logged_events(tmp_path)
    strikes = [e for e in events if e["type"] == "wrapper.strike"]
    attempts = min(max_iterations, 3) if max_iterations else 3
    assert [(s["issue"], s["strikes"], s["outcome"]) for s in strikes] == [
        (42, 1, "warn"),
        (42, 2, "warn"),
        (42, 3, "skip"),
    ][:attempts]
    assert [s["ending"] for s in strikes] == [ending] * attempts
    ends = [e for e in events if e["type"] == "wrapper.contribution.end"]
    assert [(e["issue"], e["ending"]) for e in ends] == [(42, ending)] * attempts
    assert [e["issues"][0]["ending"] for e in ends] == [ending] * attempts
    starts = [e for e in events if e["type"] == "wrapper.contribution.start"]
    assert len(starts) == attempts
    assert not [e for e in events if e["type"] == "wrapper.iteration.start"]
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    expected = "iteration_cap" if 0 < max_iterations <= 3 else "all_skipped"
    assert run_end["outcome"] == expected
    assert run_end["iterations_run"] == attempts
    assert exit_code == loop_module.exit_code_for(expected)


@pytest.mark.parametrize("ending", [None, "timeout", "crash"])
@pytest.mark.parametrize("closes", [False, True])
def test_a_real_lane_keeps_a_lost_session_beside_its_published_progress(
    tmp_path, monkeypatch, ending, closes
) -> None:
    class Session(_ParallelFakeSession):
        async def send_and_wait(self, prompt, *, timeout=60.0, **extra):
            target = self._fake_git.worktree_client(Path(self._working_directory))
            assert target is not None
            target.simulate_agent_commit(
                subject="advance issue", body="Closes #42" if closes else "",
            )
            if ending == "timeout":
                raise TimeoutError("lost advancing session")
            if ending == "crash":
                raise ConnectionError("lost advancing transport")

    class Client(_ParallelFakeClient):
        _session_cls = Session

    _wire_rolling_run(
        tmp_path, monkeypatch, [_make_issue(42, labels=_PARALLEL_SAFE)],
        client_cls=Client,
    )
    asyncio.run(loop_module.run(_pinned_config(42, max_iterations=1)))
    (end,) = [e for e in _logged_events(tmp_path) if e["type"] == "wrapper.contribution.end"]
    assert end["published"] is True
    assert end["issues"][0]["status"] == ("closed" if closes else "advanced")
    if ending is None:
        assert "ending" not in end
        assert "ending" not in end["issues"][0]
    else:
        assert end["ending"] == ending
        assert end["issues"][0]["ending"] == ending


@pytest.mark.parametrize(
    ("cancelled", "offline", "leave_dirty"),
    [(False, False, False), (True, False, True), (False, True, False), (False, True, True)],
    ids=["integration", "exit-salvage", "offline-integration", "offline-checkpoint"],
)
def test_lane_commits_in_an_issue_clone_without_changing_source_refs(
    tmp_path, monkeypatch, cancelled, offline, leave_dirty
) -> None:
    """ADR-0093: a Lane owns its refs/config, borrowing only source objects."""
    observed = []

    class CloneSession(_NoProgressFakeSession):
        async def send_and_wait(self, prompt, *, timeout=60.0, **extra):
            path = Path(self._working_directory)
            lane = git_module.SubprocessGitClient(path)
            assert (path / ".git").is_dir()
            assert lane.common_git_dir() != source.common_git_dir()
            assert source.common_git_dir() not in path.parents
            before = subprocess.check_output(
                ["git", "-C", str(tmp_path), "show-ref"]
            )
            (path / "contribution.txt").write_text("issue 42\n", encoding="utf-8")
            if cancelled or offline:
                subprocess.run(
                    ["git", "-C", str(tmp_path), "remote", "add", "origin", str(origin)],
                    check=True,
                )
            if cancelled:
                # Simulate a cancellation before commit accounting can run.
                observed.append(path)
                raise asyncio.CancelledError
            if not leave_dirty:
                lane.add_all()
                lane.commit("Implement isolated contribution\n\nCloses #42")
            assert subprocess.check_output(
                ["git", "-C", str(tmp_path), "show-ref"]
            ) == before
            assert source.head_sha() == base
            assert (lane.head_sha() != base) is not leave_dirty
            observed.append(path)
            return await super().send_and_wait(prompt, timeout=timeout, **extra)

    class CloneClient(_NoProgressFakeClient):
        _session_cls = CloneSession

    _wire_rolling_run(
        tmp_path, monkeypatch, [_make_issue(42, labels=_PARALLEL_SAFE)],
        client_cls=CloneClient,
    )
    origin = tmp_path / "origin.git"
    if cancelled:
        # Keep the local test remote outside the source's tracked tree.
        origin = tmp_path.parent / f"{tmp_path.name}.origin.git"
        subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    for key, value in (
        ("user.name", "Tester"), ("user.email", "tester@example.com"),
        ("commit.gpgsign", "false"),
    ):
        subprocess.run(["git", "-C", str(tmp_path), "config", key, value], check=True)
    (tmp_path / ".gitignore").write_text(".git-loopy/\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text(
        "## Feedback loops\n\n| Loop | Command | When |\n| --- | --- | --- |\n"
        f'| Proof | `{sys.executable} -c "from pathlib import Path; '
        "assert Path('contribution.txt').read_text() == 'issue 42\\n'; "
        f"assert not Path('{tmp_path}/contribution.txt').exists()\"` | Always |\n",
        encoding="utf-8",
    )
    source = git_module.SubprocessGitClient(tmp_path)
    source.add_all()
    source.commit("initial")
    base = source.head_sha()
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: source)
    monkeypatch.setattr(
        loop_module, "_make_gate_runner", loop_module.gate_module.AgentsMdGateRunner
    )

    asyncio.run(loop_module.run(dataclass_replace(
        _pinned_config(42, max_iterations=1), gate_timeout_seconds=123.5,
    )))

    if not cancelled and not leave_dirty:
        log = "\n".join(
            path.read_text() for path in (tmp_path / ".git-loopy" / "logs").glob("*.log")
        )
        assert "Gate row 'Proof': passed; duration=" in log
        assert "bound=123.5s" in log
    assert len(observed) == 1
    if cancelled:
        assert source.head_sha() == base
        branch = git_module.lane_branch_name(_run_id(tmp_path), 42)
        tip = source.branch_tip(branch)
        assert source.commit_message(tip.sha).strip() == checkpoint_message(42)
        assert source.probe_remote_ref("origin", f"refs/heads/{branch}") == tip.sha
        assert not any(
            e["type"] == "wrapper.checkpoint.recorded" for e in _logged_events(tmp_path)
        )
    elif leave_dirty:
        assert source.head_sha() == base
        assert not (tmp_path / "contribution.txt").exists()
    else:
        assert (tmp_path / "contribution.txt").read_text() == "issue 42\n"
    if offline and leave_dirty:
        assert observed[0].exists()
        assert len(source.list_issue_clones()) == 1
    else:
        assert not observed[0].exists()
        assert source.list_issue_clones() == []


@pytest.mark.parametrize("residue", ["clean", "dirty", "committed_timeout", "committed_crash"])
def test_lane_retries_use_distinct_branches_with_real_git(
    tmp_path, monkeypatch, residue
) -> None:
    preserve_dirty_workspace = residue != "clean"

    class DirtySession(_NoProgressFakeSession):
        async def send_and_wait(self, prompt, *, timeout=60.0, **extra):
            assert self._working_directory is not None
            path = Path(self._working_directory)
            if residue.startswith("committed"):
                (path / "durable.txt").write_text("unlanded commit\n", encoding="utf-8")
                agent_git = git_module.SubprocessGitClient(path)
                agent_git.add_all()
                agent_git.commit("unlanded durable work")
            (path / "unlanded.txt").write_text(
                "work that salvage could not commit\n", encoding="utf-8"
            )
            if residue == "committed_timeout":
                raise TimeoutError("fixture: lost advancing session")
            if residue == "committed_crash":
                raise ConnectionError("fixture: lost advancing transport")
            return await super().send_and_wait(prompt, timeout=timeout, **extra)

    class DirtyClient(_NoProgressFakeClient):
        _session_cls = DirtySession

    class CheckpointRefusedGit(git_module.SubprocessGitClient):
        def commit(self, message: str) -> str:
            raise git_module.GitError(("git", "commit"), 1, "fixture checkpoint failure")

    class RealGit(git_module.SubprocessGitClient):
        def add_issue_clone(self, path, *, branch, base):
            child = super().add_issue_clone(path, branch=branch, base=base)
            return CheckpointRefusedGit(child.root) if preserve_dirty_workspace else child

    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [_make_issue(42, labels=_PARALLEL_SAFE)],
        client_cls=DirtyClient if preserve_dirty_workspace else _NoProgressFakeClient,
    )
    subprocess.run(
        ["git", "init", "-q", "-b", "main", str(tmp_path)], check=True
    )
    git = RealGit(tmp_path)
    for key, value in (
        ("user.name", "Tester"),
        ("user.email", "tester@example.com"),
        ("commit.gpgsign", "false"),
    ):
        subprocess.run(
            ["git", "-C", str(tmp_path), "config", key, value], check=True
        )
    (tmp_path / ".gitignore").write_text(".git-loopy/\n", encoding="utf-8")
    git.add_all()
    git.commit("initial")
    base = git.head_sha()
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: git)
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)

    exit_code = asyncio.run(
        asyncio.wait_for(
            loop_module.run(_pinned_config(42, max_iterations=0)), timeout=10
        )
    )

    events = _logged_events(tmp_path)
    starts = [e for e in events if e["type"] == "wrapper.contribution.start"]
    assert len(starts) == 3
    active = set()
    for event in events:
        if event["type"] == "wrapper.contribution.start":
            assert event["issue"] not in active
            active.add(event["issue"])
        elif event["type"] == "wrapper.contribution.end":
            active.remove(event["issue"])
    assert not active
    assert [e["strikes"] for e in events if e["type"] == "wrapper.strike"] == [1, 2, 3]
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "all_skipped"
    assert exit_code == loop_module.exit_code_for("all_skipped")
    branches = [b for b in git.list_branches() if b.startswith("git-loopy/")]
    clones = git.list_issue_clones()
    assert len(branches) == (0 if preserve_dirty_workspace else 3)
    assert len(clones) == (3 if preserve_dirty_workspace else 0)
    assert git.head_sha() == base
    if residue.startswith("committed"):
        for clone in clones:
            commits = git.open_worktree(clone.path).commits_between(base, "HEAD")
            assert [commit.subject for commit in commits] == ["unlanded durable work"]
    assert len(git.list_worktrees()) == 1
    for clone in clones:
        assert (clone.path / "unlanded.txt").read_text() == (
            "work that salvage could not commit\n"
        )


def test_a_historical_lane_skip_does_not_turn_an_empty_pool_into_all_skipped(
    tmp_path, monkeypatch
) -> None:
    tracker = _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [_make_issue(42, labels=_PARALLEL_SAFE)],
        client_cls=_NoProgressFakeClient,
    )
    original_send = _NoProgressFakeSession.send_and_wait
    calls = 0

    async def send_then_close(self, prompt, *, timeout=60.0, **extra):
        nonlocal calls
        calls += 1
        result = await original_send(self, prompt, timeout=timeout, **extra)
        if calls == 3:
            tracker.seed_issue(replace(tracker.issue_view(42), state="CLOSED"))
        return result

    monkeypatch.setattr(_NoProgressFakeSession, "send_and_wait", send_then_close)
    exit_code = asyncio.run(loop_module.run(_pinned_config(42, max_iterations=4)))

    events = _logged_events(tmp_path)
    assert not [e for e in events if e["type"] == "wrapper.iteration.start"]
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "empty_pool"
    assert run_end["iterations_run"] == 3
    assert exit_code == 0


def test_parallel_serial_iteration_that_binds_nothing_ends_the_run_all_skipped(
    tmp_path, monkeypatch
) -> None:
    """Rolling dispatch's own livelock, ended on the spot (#413, ADR-0041).

    The sibling of
    :func:`test_parallel_serial_iteration_defeat_ends_the_run_all_skipped_never_stuck`,
    with a retry in between. A single serial-required issue is defeated by two
    no-progress Iterations — its two Strikes (ADR-0070) — and the third serial
    turn walks a Pool that still holds it and binds nothing — charging nothing,
    since #413, so it would be granted again and again for as long as the Run
    had units.

    Terminal *here* rather than latched for the idle-check is safe for a reason
    the serial-only driver does not need: the scheduler grants a serial turn only
    once every **Lane** has drained, so a serial **Pickup** that binds nothing at
    that moment has walked the whole Pool — both halves — with nothing in flight
    behind it.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(44, labels=["ready-for-agent"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _NoProgressFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,  # unbounded: only the all-skipped outcome can stop this
        max_nmt_strikes=2,
        verbosity=0,
        render_reasoning=False,
    )

    async def _bounded() -> int:
        return await asyncio.wait_for(loop_module.run(cfg), timeout=60)

    exit_code = asyncio.run(_bounded())

    assert exit_code == loop_module.exit_code_for("all_skipped")
    events = _logged_events(tmp_path)
    run_end = next(e for e in events if e["type"] == "wrapper.run.end")
    assert run_end["outcome"] == "all_skipped"
    assert "refusals" not in run_end
    starts = [e for e in events if e["type"] == "wrapper.iteration.start"]
    assert len(starts) == 3, (
        f"expected two worked Iterations then the one that took nothing, "
        f"got {len(starts)}"
    )
    assert [s["strikes"] for s in events if s["type"] == "wrapper.strike"] == [1, 2]


# ---------------------------------------------------------------------------
# #309 — bounded adaptive Lane concurrency, end to end
# ---------------------------------------------------------------------------


class _SteppingClock:
    """A monotonic clock that advances one observation interval per read.

    The driver's turns are event-driven, so a real Run's observation cadence is
    a fact about wall time. Making every read land in a new interval turns each
    driver turn into exactly one observation, which is what lets a test pin the
    reaction table's arithmetic without sleeping.
    """

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += rolling_pressure.OBSERVATION_INTERVAL_SECONDS
        return self.now


@dataclass
class _ThrottledTelemetry:
    """Telemetry for a Run GitHub is rate-limiting hard."""

    rate_limited_calls: int = 0
    burst: int = 3

    def read(self) -> rolling_pressure.PressureReading:
        seen = self.rate_limited_calls
        # Every read after the baseline reports a fresh burst, so the window
        # carries the ">=3 observed 429s" the -2 reaction is stated over.
        self.rate_limited_calls += self.burst
        return rolling_pressure.PressureReading(
            rate_limited_calls=seen,
            credit_spent_usd=1.0,
            host_pressure=0.5,
        )


def _wire_pressure(
    monkeypatch: pytest.MonkeyPatch,
    telemetry: object,
    *,
    budgets: rolling_pressure.PressureBudgets | None = None,
) -> None:
    """Inject a deterministic clock + telemetry into the Run's monitor."""
    monkeypatch.setattr(
        loop_module,
        "_make_pressure_monitor",
        lambda *, lane_cap, diag, **_seams: rolling_pressure.PressureMonitor(
            budgets=budgets or rolling_pressure.PressureBudgets(),
            telemetry=telemetry,
            clock=_SteppingClock(),
            controller=rolling_pressure.adaptive_controller(
                budgets or rolling_pressure.PressureBudgets(), lane_cap=lane_cap
            ),
            diag=diag,
        ),
    )


def _run_under_pressure(tmp_path, monkeypatch) -> int:
    """One two-issue Parallel Run, with every seam but pressure left alone."""
    monkeypatch.setattr(
        loop_module.execution_host_module,
        "local_execution_host_capacity",
        lambda: 6,
    )
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )
    return asyncio.run(loop_module.run(cfg))


def _throttled_read(number: int) -> gh_module.GhError:
    """The failure ``gh`` raises when GitHub is rate-limiting a read."""
    return gh_module.GhError(
        ["gh", "issue", "view", str(number)],
        1,
        "HTTP 403: API rate limit exceeded for user ID 1 "
        "(https://api.github.com/graphql)",
    )


def _wire_production_pressure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Inject only the clock, leaving the real telemetry chain in place.

    The point of the end-to-end 429 test is that a throttle observed by the
    ``gh`` seam reaches the policy *through production code* — the source's
    relay, :class:`~git_loopy.rolling_pressure.RunPressureTelemetry`, and the
    cumulative-to-per-observation differencing. Only the cadence is faked,
    because the driver's turns are event-driven and a real Run's observation
    window is a claim about wall time (#219 §6).
    """
    real = loop_module._make_pressure_monitor
    monkeypatch.setattr(
        loop_module,
        "_make_pressure_monitor",
        lambda **kwargs: replace_clock(real(**kwargs)),
    )


def replace_clock(
    monitor: rolling_pressure.PressureMonitor,
) -> rolling_pressure.PressureMonitor:
    """Re-pace ``monitor`` on a clock that steps one interval per read."""
    monitor.clock = _SteppingClock()
    return monitor


def test_parallel_narrows_lane_concurrency_under_sustained_rate_limits(
    tmp_path, monkeypatch
) -> None:
    """#219 §6: a throttled Run gives Lanes back and says which signal did it.

    The whole point of the adaptive controller reaching production: a Run that
    GitHub is rate-limiting must stop asking for more Lanes, and an operator
    reading the replay must be able to see *why* concurrency moved. The
    configured **Lane cap** never moves — only the effective limit does.

    Driven through the ``gh`` seam rather than through injected telemetry,
    because the 429 **Pressure signal** has a production path or it has
    nothing: ``gh`` exits 1 for a throttle exactly as it does for a closed
    issue, so a Run that does not classify the failure can never observe the
    one signal #219 §6 contracts hardest on. Here the two **serial-required**
    candidates fail their authoritative ``issue_view`` on every **Pool** read,
    which is what a rate-limited Run really looks like — and leaves the
    ``parallel-safe`` half free to keep working, so the throttle is the only
    thing under test.
    """
    monkeypatch.setattr(
        loop_module.execution_host_module,
        "local_execution_host_capacity",
        lambda: 6,
    )
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(70, labels=["ready-for-agent"]),
            _make_issue(71, labels=["ready-for-agent"]),
            _make_issue(72, labels=["ready-for-agent"]),
        ],
        # Three, because #219 §6's -2 reaction is ">=3 observed 429s in 6
        # observations" and one **Pool** validation pass is what a rate-limited
        # Run throttles on.
        issue_view_errors={
            number: _throttled_read(number) for number in (70, 71, 72)
        },
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _wire_production_pressure(monkeypatch)

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )
    asyncio.run(loop_module.run(cfg))

    events = _logged_events(tmp_path)
    changes = [e for e in events if e["type"] == "wrapper.concurrency.changed"]
    assert changes, "expected the throttled Run to narrow its Lane concurrency"
    first = changes[0]
    assert first["pressure"] == "rate_limit"
    run_start = next(e for e in _logged_events(tmp_path) if e["type"] == "wrapper.run.start")
    assert first["configured_lane_limit"] == run_start["execution_host"]["capacity"]
    # 429 is the -2 reaction from the declared host capacity while this
    # injected telemetry has no host-observability declaration.
    assert first["effective_lane_limit"] == max(
        0, run_start["execution_host"]["capacity"] - 2
    )
    assert first["rate_limit_state"] >= 3
    # Run-scoped, like every other scheduler-level record: it names the Run's
    # capacity, not any one contribution's work.
    assert first["iter"] is None
    assert "contribution_id" not in first


def test_parallel_concurrency_change_matches_the_pinned_wire_shape(
    tmp_path, monkeypatch
) -> None:
    """#219 §8: the emitted payload is exactly what the Wrapper contract pins.

    Read off ``event-schema.json`` rather than restated here, so a contract the
    two ported runner families also honour cannot drift away from what this
    runner actually writes.
    """
    _wire_pressure(monkeypatch, _ThrottledTelemetry())
    _run_under_pressure(tmp_path, monkeypatch)

    contract = json.loads(
        (
            Path(__file__).parents[2] / "conformance" / "event-schema.json"
        ).read_text(encoding="utf-8")
    )["payload_contracts"]["wrapper.concurrency.changed"]
    (change, *_rest) = [
        e
        for e in _logged_events(tmp_path)
        if e["type"] == "wrapper.concurrency.changed"
    ]

    for key in contract["required_when_present"]:
        assert key in change, f"{key} missing from {change}"
    assert change["pressure"] in contract["pressure_values"]


def _dashboard_projection(state: LiveRunState) -> dict[str, Any]:
    return {
        "queue": [(row.ref, row.status) for row in queue_rows(state)],
        "contributions": {
            ref: [
                (item.kind, item.lane, item.iteration, item.outcome, item.status)
                for item in issue_detail(state, ref).contributions
            ]
            for ref in state.ledger
        },
    }


def test_a_rolling_run_replays_from_its_own_record_to_the_same_dashboard(
    tmp_path, monkeypatch
) -> None:
    """Persistence round-trips a rolling Run (#310).

    The replay JSONL is the durable record, and a **Lane contribution** is only
    reconstructible from it if every fact the Dashboard shows about that
    contribution -- its issue, status, timing, **Consumption**, Cost, and Log --
    is carried *in the record*, attributed to the contribution rather than to
    the reusable **Lane** slot. Drives a real rolling Run with a live
    ``LiveRunState`` attached, then rebuilds a second one from the written log
    alone and asserts the two agree.
    """
    from git_loopy.interactive.state import LiveRunState

    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    live = LiveRunState()
    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=3,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg, driver=_ObservingDriver(live))) == 0

    replayed = LiveRunState()
    for event in _logged_events(tmp_path):
        replayed.render(event)

    live_view = _dashboard_projection(live)
    assert [ref for (ref, _status) in live_view["queue"]] == [42, 43, 44]
    assert all(status == "closed" for (_ref, status) in live_view["queue"])
    assert [
        (c[0], c[1], c[2], c[3], c[4])
        for c in live_view["contributions"][42]
    ] == [("contribution", "L1", None, "published", "closed")]
    assert _dashboard_projection(replayed) == live_view


def test_parallel_accounts_consumption_per_contribution_end_to_end(
    tmp_path, monkeypatch
) -> None:
    """Every **Lane contribution** carries its own Consumption to the record (#310).

    A **Lane** slot is reused many times per Run while a Lane contribution
    outlives the slot that started it, so accounting keyed by the slot -- or by
    a single Run-wide "current Iteration" slot -- attributes a contribution's
    tokens to whichever issue happens to occupy that slot when the numbers are
    read. Asserts the contribution-centric shape end to end at the two durable
    seams a replaying reader has: one ``wrapper.iteration.end`` per finalized
    contribution in the replay JSONL, each naming its own issue and carrying
    only its own **Consumption**, and the same one row per contribution in the
    Run summary JSON. Three issues over a cap of two force at least one slot
    reuse, so a slot-keyed accumulator cannot pass by accident.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=3,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 0

    events = _logged_events(tmp_path)
    ends = [e for e in events if e["type"] == "wrapper.contribution.end"]
    assert [e["issue"] for e in ends] == [42, 43, 44], (
        "one finalized row per Lane contribution, named by its own issue"
    )
    lanes = [e["lane_id"] for e in ends]
    assert len(set(lanes)) < len(lanes), (
        "non-vacuity: a Lane slot really was reused, so slot-keyed accounting "
        "could not have passed by accident"
    )
    for end in ends:
        assert [row["issue"] for row in end["issues"]] == [end["issue"]], (
            "a contribution accounts for its own issue and no sibling's"
        )
        assert end["issues"][0]["consumption"] == {
            "model": "claude-opus-4.8-max",
            "tokens_in": 100,
            "tokens_out": 50,
            # The billed half of the accrual (#329). A producer that reported
            # none latches them to unknown rather than to a zero, which is what
            # a fake harness emitting only tokens produces here.
            "cache_read": None,
            "cache_write": None,
            "credits": None,
            "premium_requests": None,
        }
        assert end["issues"][0]["status"] == "closed"
        assert end["summary"]["tokens_in"] == 100
        assert end["summary"]["commits"] == 1
        assert end["summary"]["closure_outcome"] == "closed"
        assert end["published"] is True
        assert end["reason"] == "published"

    summary = _run_summary(tmp_path)
    assert [
        row["issues"][0]["issue"] for row in summary["iterations"]
    ] == [42, 43, 44]
    assert [row["tokens_in"] for row in summary["iterations"]] == [100, 100, 100]


def test_parallel_summary_carries_no_row_for_an_in_flight_contribution(
    tmp_path, monkeypatch
) -> None:
    """The Summary reports finalized contributions only (#310).

    A contribution's row is cut at the one seam where it is finalized -- the
    shared Strike reaction -- so a contribution still parked, integrating, or
    recovering has no partial row to be read as finished. Gating #43's
    **Integration** open while #42 publishes proves the distinction: at the
    moment #42's row exists, #43 has started, consumed tokens, and committed,
    and still contributes no row.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)

    gate_open = asyncio.Event()
    rows_when_43_gated: list[Any] = []
    fake_gate = FakeGateRunner()
    inner_run = fake_gate.run

    def gated_run(cwd: Path, *args: Any, **kwargs: Any):
        if cwd.name == "issue-43":
            rows_when_43_gated.extend(
                _logged_events(tmp_path)
            )
        return inner_run(cwd, *args, **kwargs)

    fake_gate.run = gated_run  # type: ignore[method-assign]
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: fake_gate)

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 0
    assert gate_open is not None

    mid_run_ends = [
        e for e in rows_when_43_gated if e["type"] == "wrapper.contribution.end"
    ]
    assert [e["issue"] for e in mid_run_ends] == [42], (
        "#43 is mid-Integration and has no Summary row yet, though its session "
        "has already run, consumed tokens, and committed"
    )
    assert any(
        e["type"] == "wrapper.commit.recorded" and e.get("lane_issue") == 43
        for e in rows_when_43_gated
    ), "non-vacuity: #43 really was in flight, not merely un-started"


# ---------------------------------------------------------------------------
# The durable record replays to the same Dashboard (#310)
# ---------------------------------------------------------------------------


class _ObservingDriver:
    """Attaches a real :class:`LiveRunState` as the Run's sink, then drives.

    The interactive seam (ADR-0001) with the Textual half removed: enough to
    capture the **Dashboard** a live operator would have watched, so it can be
    compared against the one a reader rebuilds from the durable record alone.
    """

    def __init__(self, state: Any) -> None:
        self.state = state

    def attach_panes(self, *, summary: Any, log_source: Any) -> None:
        return None

    def attach_detach(
        self, *, sinks: Any, line_printer: Any, console: Any, record: Any = None
    ) -> None:
        return None

    async def run(self, drive: Callable[[], Any]) -> int:
        return await drive()


def test_a_lane_binding_publishes_the_same_routing_record_serial_does(
    tmp_path, monkeypatch
) -> None:
    """#407: one Pickup vocabulary, whichever unit of work produced it.

    A **Lane** resolves its pair at the same seam a serial **Iteration** does,
    so the record it publishes is the same record — a replay that had to read
    the pair one way in serial and another in Parallel would be two contracts
    wearing one Event literal.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]
            ),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                verbosity=0,
                render_reasoning=False,
                routing={"docs": ("gpt-5-mini", "medium")},
            )
        )
    ) == 0

    (bound,) = [
        e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pickup.bound"
    ]
    assert bound["model"] == "gpt-5-mini"
    assert bound["effort"] == "medium"
    assert bound["routing_source"] == "routed"
    assert bound["task_type_keys"] == ["docs"]
    assert bound["lifecycle_position"] == "fresh"


def test_a_lane_that_stalled_escalates_at_its_next_serial_pickup(
    tmp_path, monkeypatch
) -> None:
    """The **Escalation rung** is per issue, not per mode (#408).

    A silent no-progress Lane charges a Strike. Once its contribution finalizes,
    serial demand in this mixed Pool makes the next Pickup serial; it hears that
    ending and elects the rung. A ledger that listened only to serial Iterations
    would lose the evidence. This interleaving does not prohibit a retry Lane.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _NoProgressFakeClient(
            fake_git=fake_git, scripted_events=[_usage_event("claude-sonnet-5")]
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-sonnet-5",
                reasoning_effort="low",
                issue_source="github",
                max_iterations=2,
                max_nmt_strikes=9,
                verbosity=0,
                render_reasoning=False,
                escalation_rung=("claude-opus-5", "max"),
            )
        )
    )

    bound = [
        e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pickup.bound"
    ]
    assert [(e["issue"], e["model"], e["routing_source"]) for e in bound] == [
        (42, "claude-sonnet-5", "defaulted_no_task_type_label"),
        (42, "claude-opus-5", "escalated"),
    ]
    assert sum(
        e["type"] == "wrapper.contribution.start" for e in _logged_events(tmp_path)
    ) == 1


def test_a_lane_stall_and_a_serial_stall_skip_one_issue_at_its_strike_budget(
    tmp_path, monkeypatch
) -> None:
    """Lane and serial stalls charge the same issue's Strike budget (#703).

    Serial demand in this mixed Pool grants a serial turn after the Lane drains.
    Both endings feed one ledger; ownership release does not refund either
    Strike. The next serial Pickup refuses a third attempt before binding the
    Serial-required issue.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _NoProgressFakeClient(
            fake_git=fake_git, scripted_events=[_usage_event("claude-sonnet-5")]
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-sonnet-5",
                reasoning_effort="low",
                issue_source="github",
                max_iterations=3,
                max_nmt_strikes=2,
                verbosity=0,
                render_reasoning=False,
                escalation_rung=("claude-opus-5", "max"),
            )
        )
    )

    pickups = [
        e
        for e in _logged_events(tmp_path)
        if e["type"] in ("wrapper.pickup.bound", "wrapper.pickup.skipped")
    ]
    assert [(e["type"], e["issue"]) for e in pickups] == [
        ("wrapper.pickup.bound", 42),
        ("wrapper.pickup.bound", 42),
        ("wrapper.pickup.skipped", 42),
        ("wrapper.pickup.bound", 43),
    ]
    assert sum(
        e["type"] == "wrapper.contribution.start" for e in _logged_events(tmp_path)
    ) == 1


def test_an_issue_at_its_strike_budget_is_not_a_lane_candidate(tmp_path, monkeypatch) -> None:
    """The lifecycle refuses Lane candidacy independently of ownership (#703).

    A serial charge can skip an issue that has never held a Lane, and releasing
    a finalized charged Lane must not admit an issue at its budget either.
    This predicate refuses reservation while retaining membership, so terminal
    classification distinguishes skipped work from an empty Pool.
    """
    fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    built: list[loop_module._ParallelLoop] = []
    real_parallel_loop = loop_module._ParallelLoop

    def _capture(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(*args, **kwargs)
        built.append(instance)
        return instance

    monkeypatch.setattr(loop_module, "_ParallelLoop", _capture)

    asyncio.run(loop_module.run(cfg))

    assert len(built) == 1
    pool = built[0]._pool
    assert pool is not None

    def _candidate(ref: int) -> PoolCandidate:
        return PoolCandidate(
            ref=ref,
            title=f"#{ref}",
            labels=("ready-for-agent", "parallel-safe"),
            blocked_by=BlockedByRead(total_count=0),
        )

    # Neither issue was ever worked, so the collision guard admits both.
    assert pool.eligible(_candidate(98)) is True
    assert pool.eligible(_candidate(99)) is True

    ledger = built[0]._serial._attempts
    for _ in range(ledger.max_strikes):
        ledger.observe(98, SessionOutcome.TIMEOUT)

    assert pool.eligible(_candidate(98)) is False
    assert pool.eligible(_candidate(99)) is True
    # Refused Pickup, not removed membership: a terminal read must be able to
    # distinguish an all-skipped Pool from an empty one.
    assert pool.cacheable(_candidate(98)) is True


def test_a_blocked_issue_stops_being_a_lane_candidate_but_stays_cached(
    tmp_path, monkeypatch
) -> None:
    """**Readiness** joins Lane candidacy, and only candidacy (#439, ADR-0047).

    The **Attempt lifecycle** established the shape (#412): the Lane path's only
    way to decline a reservation hands the candidate straight back to the list it
    came from, so a candidate the runner will refuse every turn is refused
    *candidacy* instead — said once, rather than reserved, skipped and released
    once per scheduler turn for the rest of the Run.

    Readiness and the Attempt lifecycle both narrow ``eligible`` without
    removing Pool membership. An issue at its Strike budget stays refused for
    the Run. A Blocked issue instead becomes eligible when the next Membership
    read proves its last blocker closed. That read already carries blockers,
    so readiness needs neither a separate tracker call nor a cache eviction.

    Asserted on the predicates the Run actually composed rather than through a
    dispatched Lane, because #438 already refuses a blocked candidate at the
    authoritative **Pickup**: an end-to-end Run reaches the same worktrees and
    the same ``wrapper.pickup.bound`` records either way. Whether the candidate
    was ever *offered* a Lane is exactly the fact this ticket changes, and this
    is where it is visible.
    """
    fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    built: list[loop_module._ParallelLoop] = []
    real_parallel_loop = loop_module._ParallelLoop

    def _capture(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        instance = real_parallel_loop(*args, **kwargs)
        built.append(instance)
        return instance

    monkeypatch.setattr(loop_module, "_ParallelLoop", _capture)

    asyncio.run(loop_module.run(cfg))

    assert len(built) == 1
    pool = built[0]._pool
    assert pool is not None

    def _candidate(ref: int, blocked_by: BlockedByRead) -> PoolCandidate:
        return PoolCandidate(
            ref=ref,
            title=f"#{ref}",
            labels=("ready-for-agent", "parallel-safe"),
            blocked_by=blocked_by,
        )

    ready = _candidate(98, BlockedByRead(total_count=0))
    blocked = _candidate(
        98,
        BlockedByRead(total_count=1, nodes=(BlockerNode(ref="x/y#7", state="open"),)),
    )
    unprovable = _candidate(98, BlockedByRead.unprovable())

    assert pool.eligible(ready) is True
    assert pool.eligible(blocked) is False
    # An unprovable read is not readiness: a refresh that could not determine
    # blockers must not promote the candidate it failed to read.
    assert pool.eligible(unprovable) is False

    # Refused candidacy, not evicted: all three stay cached, so the refresh that
    # sees the blocker closed is the only thing needed to promote them.
    assert pool.cacheable(blocked) is True
    assert pool.cacheable(unprovable) is True

    # Composed with the existing predicates rather than replacing them: a
    # candidate no human called Parallel-safe is still not Lane work, Ready or
    # not, and the Attempt lifecycle still refuses a defeated one.
    assert (
        pool.eligible(
            PoolCandidate(
                ref=98,
                title="#98",
                labels=("ready-for-agent",),
                blocked_by=BlockedByRead(total_count=0),
            )
        )
        is False
    )
    ledger = built[0]._serial._attempts
    for _ in range(ledger.max_strikes):
        ledger.observe(98, SessionOutcome.TIMEOUT)
    assert pool.eligible(ready) is False


class _ClassifyingLaneSession(_ParallelFakeSession):
    """The classifying session: one marker, no commit, no worktree.

    Deliberately *not* :class:`_ParallelFakeSession` with an empty script — that
    one models an agent and commits — because the whole claim under test is that
    a classification is not an **Iteration** and leaves nothing behind.
    """

    async def send_and_wait(
        self, prompt: str, *, timeout: float = 60.0, **_extra: Any
    ) -> SessionEvent | None:
        self.send_and_wait_calls.append((prompt, timeout))
        event = SessionEvent(
            data=AssistantMessageData(
                content="<task-type>bugfix</task-type>", message_id="c1"
            ),
            id=uuid4(),
            timestamp=datetime(2026, 5, 16, tzinfo=timezone.utc),
            type=SessionEventType.ASSISTANT_MESSAGE,
        )
        if self._on_event is not None:
            self._on_event(event)
        return event


class _ClassifyingLaneClient(_ParallelFakeClient):
    """A harness that answers the classifier's prompt and works otherwise."""

    def __init__(
        self,
        *,
        classifier_model: str,
        classifier_session: type[_ParallelFakeSession] = _ClassifyingLaneSession,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._classifier_model = classifier_model
        self._classifier_session = classifier_session

    async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
        classifying = kwargs.get("model") == self._classifier_model
        previous = type(self)._session_cls
        self._session_cls = (  # type: ignore[misc]
            self._classifier_session if classifying else previous
        )
        try:
            return await super().create_session(**kwargs)
        finally:
            self._session_cls = previous  # type: ignore[misc]


class _RecordingTaskTypeLabelClient:
    """The classifier's tracker seam, without a tracker."""

    def __init__(self) -> None:
        self.applied: list[tuple[int, str]] = []

    def read_issue_labels(self, number: int) -> list[str]:
        return ["ready-for-agent", "parallel-safe"]

    def apply_issue_label(self, number: int, spec: Any) -> None:
        self.applied.append((number, spec.name))


def test_a_lane_classifies_its_unlabelled_issue_before_it_routes(
    tmp_path, monkeypatch
) -> None:
    """The **Task-type classifier** is per issue, not per mode (#409, ADR-0029).

    ADR-0029 left "does the classifier run in serial?" undecided while routing
    was Parallel-only; ADR-0037 settled the premise, so the answer is *both*, and
    the seam is shared with the serial **Pickup** rather than copied. Here is the
    Lane half: a ``parallel-safe`` issue nobody labelled acquires its **Task
    type** before the worktree exists, because what the Task type decides is the
    pair the Lane is created for.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    monkeypatch.setattr(
        loop_module,
        "_make_github_client",
        lambda: FakeGitHubClient(
            repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
            issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
        ),
    )
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ClassifyingLaneClient(
            classifier_model="gpt-5-mini",
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.7")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    tracker = _RecordingTaskTypeLabelClient()
    monkeypatch.setattr(loop_module, "_make_task_type_label_client", lambda: tracker)

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-sonnet-5",
                reasoning_effort="low",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                routing={"bugfix": ("claude-opus-4.7", "high")},
            ),
            staircase=PriceStaircase(
                candidates=(
                    Candidate(model="gpt-5-mini", effort=None, multiplier=0.33),
                    Candidate(model="claude-opus-5", effort="max", multiplier=10.0),
                )
            ),
        )
    ) == 0

    assert tracker.applied == [(42, "task-type:bugfix")]
    bound = [
        e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pickup.bound"
    ]
    assert [(e["issue"], e["model"], e["routing_source"]) for e in bound] == [
        (42, "claude-opus-4.7", "routed")
    ]


class _BumpClassifyingLaneSession(_ClassifyingLaneSession):
    """A classifying session that also answers the Bump class."""

    async def send_and_wait(
        self, prompt: str, *, timeout: float = 60.0, **_extra: Any
    ) -> SessionEvent | None:
        if "Bump class" not in prompt:
            return await super().send_and_wait(prompt, timeout=timeout, **_extra)
        self.send_and_wait_calls.append((prompt, timeout))
        event = SessionEvent(
            data=AssistantMessageData(
                content="<bump-class>patch</bump-class>", message_id="b1"
            ),
            id=uuid4(),
            timestamp=datetime(2026, 5, 16, tzinfo=timezone.utc),
            type=SessionEventType.ASSISTANT_MESSAGE,
        )
        if self._on_event is not None:
            self._on_event(event)
        return event


def test_a_lane_pickup_labels_against_the_baseline_integration_advances_from(
    tmp_path, monkeypatch
) -> None:
    """Pickup and Integration read one Release line, never two (ADR-0066).

    Integration caches the last stable Release the Run started from, because a
    committed but untagged Promotion is invisible to a tag read once the next
    advance makes ``VERSION`` a prerelease again. A Pickup that re-read the
    repository instead would label against the older tagged Release, so a
    `minor` could be written as that Release's patch successor.
    """
    fake_git = _wire_repo(tmp_path)
    _wire_release_distribution(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    monkeypatch.setattr(
        loop_module,
        "_make_github_client",
        lambda: FakeGitHubClient(
            repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
            issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
        ),
    )
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ClassifyingLaneClient(
            classifier_model="gpt-5-mini",
            classifier_session=_BumpClassifyingLaneSession,
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.7")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    tracker = _RecordingTaskTypeLabelClient()
    monkeypatch.setattr(loop_module, "_make_task_type_label_client", lambda: tracker)
    monkeypatch.setattr(
        loop_module._ParallelLoop,
        "_read_release_line",
        lambda self: ("1.9.9", ReleaseLine(target="1.9.9", counter=0)),
    )

    assert asyncio.run(
        loop_module.run(
            RunConfig(
                model="claude-sonnet-5",
                reasoning_effort="low",
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                routing={"bugfix": ("claude-opus-4.7", "high")},
            ),
            staircase=PriceStaircase(
                candidates=(
                    Candidate(model="gpt-5-mini", effort=None, multiplier=0.33),
                    Candidate(model="claude-opus-5", effort="max", multiplier=10.0),
                )
            ),
        )
    ) == 0

    assert (42, "v1.9.10") in tracker.applied


# ---------------------------------------------------------------------------
# Run readback (#410): a Lane's Run start reads back the same Config a serial
# Run's does, because the table it validates is one table.
# ---------------------------------------------------------------------------


def test_a_parallel_run_start_reads_back_the_routing_it_parsed(
    tmp_path, monkeypatch
) -> None:
    """The readback is a fact about **Config**, not about the mode reading it.

    A Lane resolves its **Routed pair** through the same seam a serial
    **Iteration** does, so an operator who mistyped a key has to see it in
    either mode. Asserted through a real Parallel-mode Run rather than through
    the composer, because the failure this guards against is an emit site that
    was never wired — which a test of the composer cannot see.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]
            )
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("gpt-5-mini")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    asyncio.run(
        loop_module.run(
            RunConfig(
                issue_source="github",
                max_iterations=1,
                max_nmt_strikes=3,
                routing={
                    "docs": ("gpt-5-mini", "medium"),
                    "chore": ("claude-haiku-4.5", "high"),
                },
                escalation_rung=("claude-opus-5", "max"),
            )
        )
    )

    run_start = next(
        e for e in _logged_events(tmp_path) if e["type"] == "wrapper.run.start"
    )
    assert [route["key"] for route in run_start["routes"]] == ["docs", "chore"]
    assert run_start["escalation_rung"]["model"] == "claude-opus-5"

    # `chore` is never picked up by this Run, and is gate-checked anyway.
    refused = next(r for r in run_start["routes"] if r["key"] == "chore")
    assert refused["configured_effort"] == "high"
    assert refused["effort"] is None
    assert refused["gate_warnings"] == ["incapable_model"]


class _SupervisionClock:
    """A monotonic clock a host double can advance to model a long remote job."""

    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value


@dataclass
class _BackdatedEventExecutionHost(_RemoteBranchExecutionHost):
    """A remote host whose Events arrive batched, late and backdated (#460).

    Actions publishes no supported live log stream, so a remote contribution's
    Events cannot arrive as it works: they are uploaded as an end-of-job
    artifact and read in one go once the job completes. The host double
    reproduces exactly that — a whole stream, produced hours before the
    orchestrator ever sees it, on a machine whose own clock the orchestrator
    cannot read.
    """

    clock: _SupervisionClock | None = None
    remote_seconds: float = 0.0

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        outcome = await super().run_contribution(request)
        if self.clock is not None:
            self.clock.value += self.remote_seconds
        assert isinstance(outcome, ContributionSuccess)
        return dataclass_replace(
            outcome,
            events=(
                {
                    "ts": "2026-09-09T18:00:00.000Z",
                    "run_id": request.run_id,
                    "iter": None,
                    "type": "assistant.message",
                    "text": f"remote work on {request.issue_ref}",
                },
                {
                    "ts": "2026-09-09T21:45:00.000Z",
                    "run_id": request.run_id,
                    "iter": None,
                    "type": "assistant.message",
                    "text": f"remote finish on {request.issue_ref}",
                },
            ),
        )


def test_remote_contribution_events_reach_the_runs_stream_backdated(
    tmp_path, monkeypatch
) -> None:
    """A remote contribution's Events are the Run's Events, late but attributed.

    Ingest re-stamps nothing: the backdated wall clock the remote machine wrote
    survives, and the identity triple is added so the Dashboard and a replaying
    reader attribute the stream to the issue that produced it rather than to
    whichever Lane slot is free by the time the artifact is read.
    """
    fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    host = _BackdatedEventExecutionHost(fake_git)
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        return real_parallel_loop(*args, **{**kwargs, "execution_host": host})

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    assert asyncio.run(loop_module.run(cfg)) == 0

    ingested = [
        event
        for event in _logged_events(tmp_path)
        if event.get("type") == "assistant.message"
    ]
    assert len(ingested) == 4
    assert {event["ts"] for event in ingested} == {
        "2026-09-09T18:00:00.000Z",
        "2026-09-09T21:45:00.000Z",
    }
    for event in ingested:
        assert event["iter"] is None
        assert event["run_id"] == _run_id(tmp_path)
        assert event["issue"] in (42, 43)
        assert isinstance(event["contribution_id"], str) and event["contribution_id"]
        assert "observed_monotonic" not in event
    assert {event["issue"] for event in ingested} == {42, 43}


def test_a_remote_contributions_duration_is_never_rendered_as_near_zero(
    tmp_path, monkeypatch
) -> None:
    """Local agent time is measured in-process, and a remote session is not.

    ``agent_seconds`` is accumulated by the local agent-session path, so a
    contribution that ran on another machine would report zero for work that
    took hours — the Summary and the Dashboard would then render a six-hour
    remote contribution as instantaneous. What the orchestrator *can* honestly
    measure is the span it supervised the host across, so that is what a
    non-local placement reports.
    """
    fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )

    clock = _SupervisionClock()
    monkeypatch.setattr(loop_module.time, "monotonic", clock)
    host = _BackdatedEventExecutionHost(
        fake_git, clock=clock, remote_seconds=6 * 60 * 60
    )
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        return real_parallel_loop(*args, **{**kwargs, "execution_host": host})

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    assert asyncio.run(loop_module.run(cfg)) == 0

    ends = [
        event
        for event in _logged_events(tmp_path)
        if event.get("type") == "wrapper.contribution.end"
    ]
    assert len(ends) == 2
    assert [end["summary"]["agent_seconds"] for end in ends] == [6 * 60 * 60.0] * 2


@pytest.mark.parametrize("saved_config", [None, "legacy", "selected", "cli-absent"])
def test_the_run_builds_the_github_actions_host_the_operator_named(
    tmp_path, monkeypatch, capsys, saved_config
) -> None:
    """A declared placement is *constructed*, never merely tolerated at preflight."""
    built: list[tuple[str, int]] = []
    timeouts: list[float] = []
    hosts: list[_RemoteBranchExecutionHost] = []

    class _RecordingHost(_RemoteBranchExecutionHost):
        pass

    def _fake_factory(
        placement: str, *, send_timeout_seconds: float, gate_timeout_seconds: float,
        wrap_up_lead_seconds: float | None,
    ) -> Any:
        assert placement == "github-actions"
        assert gate_timeout_seconds == cfg.gate_timeout_seconds
        assert wrap_up_lead_seconds == cfg.wrap_up_lead_seconds
        # The Run's own send timeout has to cross the machine boundary on the
        # request: the job is a fresh process elsewhere and inherits none of
        # this Run's configuration, so a host built without it would leave the
        # SDK's one-minute default standing over an hours-long contribution.
        timeouts.append(send_timeout_seconds)
        host = _RecordingHost(fake_git)
        hosts.append(host)
        built.append((host.placement, host.capacity))
        return host

    fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    initial_base = fake_git.head_sha()
    cfg = dataclass_replace(cfg, execution_host="github-actions")
    monkeypatch.setattr(loop_module, "_make_execution_host", _fake_factory)

    if saved_config:
        from git_loopy import cli, settings

        settings.write_config_atomic(settings.project_config_path(tmp_path), {
            "model": "claude-opus-4.8", "reasoning_effort": "max",
            **({"route_policy": "static"} if saved_config == "selected" else {}),
        })
        monkeypatch.delenv("GIT_LOOPY_ROUTE_POLICY", raising=False)
        monkeypatch.setattr(cli, "resolve_repo_root", lambda: tmp_path)
        monkeypatch.setattr(cli, "_should_run_interactive", lambda: False)
        monkeypatch.setattr("sys.stdin.isatty", lambda: False)
        args = ["2", "--execution-host", "github-actions"]
        if saved_config == "selected":
            args += ["--route-policy", "unselected"]
        code = cli.main(args)
    elif saved_config == "cli-absent":
        from git_loopy import cli

        monkeypatch.delenv("GIT_LOOPY_ROUTE_POLICY", raising=False)
        monkeypatch.setattr(cli, "resolve_repo_root", lambda: tmp_path)
        monkeypatch.setattr(cli, "_should_run_interactive", lambda: False)
        monkeypatch.setattr("sys.stdin.isatty", lambda: False)
        monkeypatch.setattr("sys.stdout.isatty", lambda: False)
        code = cli.main(["2", "--execution-host", "github-actions"])
        assert "No Config is recorded" not in capsys.readouterr().err
    else:
        code = asyncio.run(loop_module.run(cfg))
    assert code == 0

    assert built == [("github-actions", 4)]
    assert timeouts == [cfg.send_timeout_seconds]
    assert hosts[0].preflight_calls == [(_run_id(tmp_path), initial_base)]
    run_start = next(
        event
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.run.start"
    )
    assert run_start["execution_host"] == {
        "placement": "github-actions",
        "isolation_grade": "machine boundary",
        "capacity": 4,
        "starting_lane_limit": run_start["execution_host"]["starting_lane_limit"],
    }
    assert all(
        event["host"] == "github-actions"
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.contribution.start"
    )


@pytest.mark.parametrize("entrypoint", _EXECUTION_HOST_REFUSAL["entrypoints"])
@pytest.mark.parametrize(
    "case", _EXECUTION_HOST_REFUSAL["cases"], ids=lambda case: case["id"],
)
def test_selected_remote_routing_refuses_before_local_listing_or_host_dispatch(
    tmp_path, monkeypatch, capsys, entrypoint, case,
) -> None:
    import os

    from git_loopy import model_listing, settings, skillscmd

    fixture = _EXECUTION_HOST_REFUSAL
    fake_git, fake_gh, fake_client, _cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    host = _RemoteBranchExecutionHost(fake_git)
    builds = []

    def host_factory(placement, **_kwargs):
        builds.append(placement)
        return host

    monkeypatch.setattr(loop_module, "_make_execution_host", host_factory)
    listings = []

    async def local_listing():
        listings.append("local")
        return []

    monkeypatch.setattr(model_listing, "fetch_live_models", local_listing)

    async def forbidden_assessment(*_args, **_kwargs):
        pytest.fail("an unverifiable placement must not request Dynamic evidence")

    monkeypatch.setattr(dynamic_route.ArtificialAnalysisSource, "fetch", forbidden_assessment)
    monkeypatch.setattr(
        skillscmd, "run_skill_policy_migration",
        lambda **_kwargs: pytest.fail("routing refusal must precede Skill migration"),
    )

    async def forbidden_detachment(*_args, **_kwargs):
        pytest.fail("routing refusal must precede interactive detachment")

    monkeypatch.setattr(cli_module, "_drive_interactive", forbidden_detachment)
    for name in (
        "GIT_LOOPY_ROUTE_POLICY", "GIT_LOOPY_MODEL", "GIT_LOOPY_REASONING_EFFORT",
        "GIT_LOOPY_CONTEXT_TIER",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in {**fixture["environment"], **case.get("environment", {})}.items():
        monkeypatch.setenv(name, value)
    path = settings.project_config_path(tmp_path)
    settings.write_config_atomic(path, {
        **fixture["saved_config"], **case.get("project", {}),
    })
    global_path = settings.global_config_path(os.environ)
    if "global" in case:
        settings.write_config_atomic(global_path, case["global"])
    original = {
        candidate: candidate.read_bytes() if candidate.exists() else None
        for candidate in (path, global_path)
    }
    args = ["2", *case.get("args", [])]
    monkeypatch.setattr(cli_module, "resolve_repo_root", lambda: tmp_path)
    monkeypatch.setattr("sys.stdin.isatty", lambda: entrypoint == "interactive")
    monkeypatch.setattr("sys.stdout.isatty", lambda: entrypoint == "interactive")
    if entrypoint != "run":
        code = cli_module.main(args)
    else:
        tables = settings.load_configs(tmp_path, os.environ)
        config = cli_module.resolve_config(
            cli_module.build_parser().parse_args(args), os.environ,
            project=tables.project, global_=tables.global_,
        ).run
        code = asyncio.run(loop_module.run(config))

    assert code == fixture["expected"]["exit_code"]
    error = capsys.readouterr().err
    for diagnostic in fixture["expected"]["diagnostics"]:
        assert diagnostic in error
    from git_loopy.host_capability import remote_static_execution

    tables = settings.load_configs(tmp_path, os.environ)
    resolved = cli_module.resolve_config(
        cli_module.build_parser().parse_args(args), os.environ,
        project=tables.project, global_=tables.global_,
    ).run
    # Static and a model/effort pin may construct the host to observe its
    # listing. That is not green-base. Dynamic election must not construct it.
    # No case here returns a report, so none may list locally or dispatch work.
    if remote_static_execution(resolved):
        assert builds == ["github-actions"]
    else:
        assert builds == []
    assert host.preflight_calls == []
    assert listings == []
    assert fake_client.create_calls == []
    assert fake_gh.issue_close_calls == [] and fake_gh.issue_comment_calls == []
    assert fake_gh.route_comment_calls == [] and fake_gh.route_label_calls == []
    assert fake_git.worktree_adds == [] and fake_git.push_ref_calls == []
    assert list((tmp_path / ".git-loopy" / "logs").glob("*.jsonl")) == []
    for candidate, content in original.items():
        assert (candidate.read_bytes() if candidate.exists() else None) == content


def _dial(configurable: bool):
    from git_loopy.static_route import HarnessCapabilities, HarnessModel

    model = HarnessModel(
        model="claude-opus-4.8-max",
        eligible=True,
        effort_configurable=configurable,
        efforts=frozenset({"high"}) if configurable else frozenset(),
        context_tiers=frozenset({"default"}),
    )
    return HarnessCapabilities(models={model.model: model})


def test_a_lane_session_uses_the_host_report_not_the_local_listing(
    tmp_path, monkeypatch
) -> None:
    """The contribution request and the Lane Pickup record the host's dial.

    The local listing accepts the same model and reports the opposite dial.
    That disagreement must not become the Lane's fact, and it must not be
    what the host is asked to run.
    """
    from git_loopy.host_capability import HostCapabilityReport

    fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    cfg = dataclass_replace(
        cfg, execution_host="github-actions", route_policy=RoutePolicy.STATIC
    )
    remote = HostCapabilityReport(
        placement="github-actions", capabilities=_dial(False)
    )
    order: list[str] = []
    requests: list[ContributionRequest] = []

    class _ReportingHost(_RemoteBranchExecutionHost):
        async def observe_capabilities(self, *, observation_id: str):
            del observation_id
            order.append("observe")
            return remote

        async def run_preflight(self, *, run_id: str, base_revision: str):
            order.append("preflight")
            return await super().run_preflight(
                run_id=run_id, base_revision=base_revision
            )

        async def run_contribution(self, request: ContributionRequest):
            order.append("contribution")
            requests.append(request)
            return await super().run_contribution(request)

    host = _ReportingHost(fake_git)

    async def local_listing(**_kwargs):
        order.append("local")
        return _dial(True)

    monkeypatch.setattr(loop_module, "_make_execution_host", lambda *_a, **_k: host)
    monkeypatch.setattr(loop_module, "_refresh_harness_capabilities", local_listing)

    assert asyncio.run(loop_module.run(cfg)) == 0
    assert order[0] == "observe"
    assert "local" in order and order.index("local") < order.index("preflight")
    assert order.index("preflight") < order.index("contribution")
    assert requests
    assert {request.model for request in requests} == {"claude-opus-4.8-max"}
    assert {request.reasoning_effort for request in requests} == {None}
    pickups = [
        event
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.pickup.bound"
    ]
    assert pickups
    assert {event["effort_configurable"] for event in pickups} == {False}


def test_a_rejecting_host_report_starts_no_contribution_when_local_would_accept(
    tmp_path, monkeypatch, capsys
) -> None:
    """Remote rejection is the verdict. The local listing cannot overrule it."""
    from git_loopy.host_capability import HostCapabilityReport
    from git_loopy.static_route import HarnessCapabilities

    fake_git, _fake_gh, fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    cfg = dataclass_replace(
        cfg, execution_host="github-actions", route_policy=RoutePolicy.STATIC
    )
    remote = HostCapabilityReport(
        placement="github-actions",
        capabilities=HarnessCapabilities(models={}),
    )
    calls: list[str] = []

    class _RejectingHost(_RemoteBranchExecutionHost):
        async def observe_capabilities(self, *, observation_id: str):
            del observation_id
            calls.append("observe")
            return remote

        async def run_preflight(self, *, run_id: str, base_revision: str):
            calls.append("preflight")
            return await super().run_preflight(
                run_id=run_id, base_revision=base_revision
            )

        async def run_contribution(self, request: ContributionRequest):
            calls.append("contribution")
            raise AssertionError(request.issue_ref)

    async def local_listing(**_kwargs):
        calls.append("local")
        return _dial(True)

    monkeypatch.setattr(
        loop_module, "_make_execution_host", lambda *_a, **_k: _RejectingHost(fake_git)
    )
    monkeypatch.setattr(loop_module, "_refresh_harness_capabilities", local_listing)

    assert asyncio.run(loop_module.run(cfg)) == loop_module.exit_code_for(
        "preflight_failed"
    )
    error = capsys.readouterr().err
    assert "executing host's model listing" in error
    assert "preflight" not in calls and "contribution" not in calls
    assert fake_client.create_calls == []


def _listed_model_info(identifier: str, *, configurable: bool):
    """A duck-typed listing row. ``configurable=False`` omits the effort dial."""
    from types import SimpleNamespace

    return SimpleNamespace(
        id=identifier,
        policy=SimpleNamespace(state="enabled"),
        supported_reasoning_efforts=["high"] if configurable else None,
        billing=SimpleNamespace(token_prices=SimpleNamespace(long_context=None)),
    )


@pytest.mark.parametrize(
    "case", _EXECUTION_HOST_REPORT["cases"], ids=lambda case: case["id"],
)
def test_present_host_report_authorizes_static_actions_through_cli_and_doctor(
    tmp_path, monkeypatch, capsys, case,
) -> None:
    """CLI and doctor share the host report. The local listing is not a substitute.

    The Lane contribution and canonical Pickup record the host dial. A
    rejecting report, from either listing, stops before green-base work.
    """
    import os

    from git_loopy import model_listing, settings, skillscmd
    from git_loopy.host_capability import HostCapabilityReport
    from git_loopy.static_route import RoutePolicy
    from tests.test_doctorcmd import _catalog, _run as run_doctor

    fixture = _EXECUTION_HOST_REPORT
    model = fixture["model"]
    fake_git, fake_gh, fake_client, _cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    (tmp_path / "git-loopy" / "prompt.md").write_text(
        "You are the agent.\n",
        encoding="utf-8",
    )
    host_models = [
        _listed_model_info(
            model if case["host_lists_model"] else "other-host-model",
            configurable=case["host_effort_configurable"],
        )
    ]
    local_models = [
        _listed_model_info(
            model if case["local_lists_model"] else "other-local-model",
            configurable=case["local_effort_configurable"],
        )
    ]
    report = HostCapabilityReport.from_listing("github-actions", host_models)
    requests: list[ContributionRequest] = []
    preflights: list[str] = []

    class _ReportingHost(_RemoteBranchExecutionHost):
        async def observe_capabilities(self, *, observation_id: str):
            del observation_id
            return report

        async def run_preflight(self, *, run_id: str, base_revision: str):
            preflights.append("preflight")
            return await super().run_preflight(
                run_id=run_id, base_revision=base_revision
            )

        async def run_contribution(self, request: ContributionRequest):
            requests.append(request)
            return await super().run_contribution(request)

    monkeypatch.setattr(
        loop_module, "_make_execution_host", lambda *_args, **_kwargs: _ReportingHost(fake_git)
    )

    async def local_listing():
        return local_models

    monkeypatch.setattr(model_listing, "fetch_live_models", local_listing)

    async def forbidden_assessment(*_args, **_kwargs):
        pytest.fail("Static host authority must not request Dynamic evidence")

    monkeypatch.setattr(
        dynamic_route.ArtificialAnalysisSource, "fetch", forbidden_assessment
    )
    monkeypatch.setattr(
        skillscmd,
        "run_skill_policy_migration",
        lambda **_kwargs: pytest.fail(
            "host-report verdict must precede Skill migration"
        ),
    )

    async def forbidden_detachment(*_args, **_kwargs):
        pytest.fail("host-report verdict must precede interactive detachment")

    monkeypatch.setattr(cli_module, "_drive_interactive", forbidden_detachment)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    for name in (
        "GIT_LOOPY_ROUTE_POLICY",
        "GIT_LOOPY_MODEL",
        "GIT_LOOPY_REASONING_EFFORT",
        "GIT_LOOPY_CONTEXT_TIER",
        "GIT_LOOPY_ISSUE_SOURCE",
        "GIT_LOOPY_MODEL_SELECT",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in fixture["environment"].items():
        monkeypatch.setenv(name, value)
    path = settings.project_config_path(tmp_path)
    settings.write_config_atomic(path, dict(fixture["saved_config"]))
    saved = path.read_bytes()
    monkeypatch.setattr(cli_module, "resolve_repo_root", lambda: tmp_path)
    monkeypatch.setattr(cli_module, "_should_run_interactive", lambda: False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    monkeypatch.setattr(
        "builtins.input", lambda _prompt: pytest.fail("unattended host report prompted")
    )
    args = ["2"]
    tables = settings.load_configs(tmp_path, os.environ)
    resolved = cli_module.resolve_config(
        cli_module.build_parser().parse_args(args),
        os.environ,
        project=tables.project,
        global_=tables.global_,
    ).run
    assert resolved.model == model
    assert resolved.reasoning_effort == fixture["resolved_effort"]
    assert resolved.route_policy is RoutePolicy.STATIC
    assert resolved.execution_host == "github-actions"

    code = cli_module.main(args)
    error = capsys.readouterr().err

    assert code == case["expect_exit"], error
    for diagnostic in case.get("expect_diagnostics", []):
        assert diagnostic in error
    for diagnostic in case.get("forbid_diagnostics", []):
        assert diagnostic not in error
    if case["expect_exit"] != 0:
        assert requests == [] and preflights == []
        assert fake_client.create_calls == []
        assert fake_gh.issue_close_calls == [] and fake_gh.issue_comment_calls == []
        assert fake_gh.route_comment_calls == [] and fake_gh.route_label_calls == []
        assert list((tmp_path / ".git-loopy" / "logs").glob("*.jsonl")) == []
    else:
        assert requests
        assert {request.model for request in requests} == {model}
        assert {request.reasoning_effort for request in requests} == {
            case["expect_lane_effort"]
        }
        assert preflights
        pickups = [
            event
            for event in _logged_events(tmp_path)
            if event["type"] == "wrapper.pickup.bound"
        ]
        assert pickups
        assert {event["model"] for event in pickups} == {model}
        assert {event["effort"] for event in pickups} == {case["expect_lane_effort"]}
        assert {event["effort_configurable"] for event in pickups} == {
            case["expect_effort_configurable"]
        }
        assert not any(
            event["type"] == "wrapper.strike" for event in _logged_events(tmp_path)
        )

    doctor_code, doctor_output = run_doctor(
        tmp_path, config=resolved, catalog=_catalog()
    )
    assert doctor_code == case["expect_doctor_exit"]
    assert any(case["expect_doctor_contains"] in line for line in doctor_output)
    assert path.read_bytes() == saved
    assert not settings.global_config_path(os.environ).exists()


def test_a_failed_remote_green_base_preflight_starts_no_lane_or_strike(
    tmp_path, monkeypatch, capsys
) -> None:
    """A broken remote environment ends the Run before issue accounting begins."""
    fake_git, fake_gh, fake_client, cfg = _wire_two_lane_rolling(tmp_path, monkeypatch)
    initial_base = fake_git.head_sha()

    @dataclass
    class _FailingPreflightHost(_RemoteBranchExecutionHost):
        async def run_preflight(
            self, *, run_id: str, base_revision: str
        ) -> HostPreflight:
            self.preflight_calls.append((run_id, base_revision))
            return HostPreflight(passed=False, detail="target toolchain is unavailable")

        async def run_contribution(
            self, request: ContributionRequest
        ) -> ContributionOutcome:
            raise AssertionError(f"preflight should have blocked {request.issue_ref}")

    host = _FailingPreflightHost(fake_git)
    cfg = dataclass_replace(cfg, execution_host="github-actions")
    monkeypatch.setattr(
        loop_module, "_make_execution_host", lambda *_args, **_kwargs: host
    )

    assert asyncio.run(loop_module.run(cfg)) == loop_module.exit_code_for(
        "preflight_failed"
    )

    assert len(host.preflight_calls) == 1
    assert host.preflight_calls[0][1] == initial_base
    assert fake_client.created == []
    assert fake_gh.issue_close_calls == []
    assert "green-base preflight failed" in capsys.readouterr().err


def test_an_execution_host_that_cannot_be_built_refuses_the_run_at_preflight(
    tmp_path, monkeypatch, capsys
) -> None:
    """A declared host with no account ceiling is refused, never downgraded."""
    _fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    cfg = dataclass_replace(cfg, execution_host="github-actions")

    def _refuse(placement: str, **_kwargs: object) -> Any:
        raise ValueError(
            "GIT_LOOPY_GITHUB_ACTIONS_CAPACITY must be a finite positive integer"
        )

    monkeypatch.setattr(loop_module, "_make_execution_host", _refuse)

    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code == loop_module.exit_code_for("preflight_failed")
    error = capsys.readouterr().err
    assert "github-actions" in error
    assert "GIT_LOOPY_GITHUB_ACTIONS_CAPACITY" in error


@dataclass
class _UnfetchableRemoteHost(_BackdatedEventExecutionHost):
    """A host whose branch cannot be fetched, but whose Events already arrived.

    The two facts are independent: the artifact is read in full before any
    fetch is attempted, so a remote that has gone away afterwards says nothing
    about what the session did.
    """

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        outcome = await super().run_contribution(request)
        assert isinstance(outcome, ContributionSuccess)
        return dataclass_replace(outcome, remote="https://example.test/gone.git")


def test_a_contribution_whose_branch_cannot_be_fetched_keeps_its_events(
    tmp_path, monkeypatch
) -> None:
    """Materialization failing must not erase the account of the work it failed on.

    The host has already read the complete artifact by the time the fetch is
    attempted --- Events, ending and all. Ingesting only after a successful
    fetch means a remote that has gone away takes hours of observable Events
    with it, leaving the operator a terminal failure with nothing preceding it
    on the stream and no way to tell a stall from real work that could not be
    collected.
    """
    fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    host = _UnfetchableRemoteHost(fake_git)
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        return real_parallel_loop(*args, **{**kwargs, "execution_host": host})

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    asyncio.run(loop_module.run(cfg))

    messages = [
        event
        for event in _logged_events(tmp_path)
        if event.get("type") == "assistant.message"
        and str(event.get("text", "")).startswith("remote ")
    ]
    assert messages, "a failed fetch discarded the contribution's whole Event stream"
    assert {message["issue"] for message in messages} == {42, 43}


def test_remote_consumption_reaches_the_runs_ai_credit_meter(
    tmp_path, monkeypatch
) -> None:
    """A Run that spends its allowance remotely must still feel the pressure.

    Consumption has two accountants: the Iteration rollup that fills the
    Summary, and the Run-scoped cost meter AI-credit pressure is judged
    against. Ingest reaches the first through the emitter; if it does not also
    reach the second, a Run could burn every credit it has on remote
    contributions while reporting credit pressure as unknown --- and keep
    opening Lanes on the strength of that.

    Asserted on the meter's own billed total rather than on the fact that an
    observer was called, because the payload has to survive the meter's
    *parsing* too: a Consumption Event whose token fields are misspelled is
    observed just as dutifully and bills nothing.
    """
    fake_git, _fake_gh, _fake_client, cfg = _wire_two_lane_rolling(
        tmp_path, monkeypatch
    )
    host = _ConsumingRemoteHost(fake_git)
    meters: list[Any] = []
    real_parallel_loop = loop_module._ParallelLoop

    def _inject_host(*args: Any, **kwargs: Any) -> loop_module._ParallelLoop:
        loop = real_parallel_loop(*args, **{**kwargs, "execution_host": host})
        meters.append(loop._cost_meter)
        return loop

    monkeypatch.setattr(loop_module, "_ParallelLoop", _inject_host)

    assert asyncio.run(loop_module.run(cfg)) == 0

    assert meters, "the parallel loop was never constructed"
    billed = meters[0]()
    assert billed == pytest.approx(1.5), (
        "each remote contribution's billed Credits must reach the Run's meter"
    )

    # And the *same* Events reach the Iteration rollup exactly once. The
    # emitter already fed it on the way to the log, so an ingest that fed it
    # again would double every remote token in the Summary while fixing the
    # meter --- which the per-contribution accrual is what shows.
    ends = [
        event
        for event in _logged_events(tmp_path)
        if event.get("type") == "wrapper.contribution.end"
    ]
    assert ends, "expected a finalized row per Lane contribution"
    for end in ends:
        consumption = end["issues"][0]["consumption"]
        assert consumption["tokens_in"] == 1000, (
            "the remote accrual is counted once, on its canonical field names"
        )
        assert consumption["tokens_out"] == 500


@dataclass
class _ConsumingRemoteHost(_RemoteBranchExecutionHost):
    """A remote host whose contribution spent real tokens on another machine."""

    async def run_contribution(
        self, request: ContributionRequest
    ) -> ContributionOutcome:
        outcome = await super().run_contribution(request)
        assert isinstance(outcome, ContributionSuccess)
        return dataclass_replace(
            outcome,
            events=(
                {
                    "ts": "2026-09-09T18:00:00.000Z",
                    "run_id": request.run_id,
                    "iter": None,
                    "type": "usage.tokens",
                    "input": 1000,
                    "output": 500,
                    "credits": "0.75",
                },
            ),
        )


def test_a_static_route_reaches_each_lanes_own_work_session(
    tmp_path, monkeypatch
) -> None:
    """Rolling dispatch honours the same verified triple, at the same seam (#560).

    The serial Iteration and a Lane contribution resolve the same **Routing
    resolution** and must open the same request with it — one route/capability
    boundary, two dispatch modes, not two routing implementations.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                42, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]
            ),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch,
        ("wide-model", ["low", "high"], True),
        ("narrow-model", None, True),
    )

    cfg = RunConfig(
        model="wide-model",
        reasoning_effort="high",
        routing={"docs": ("narrow-model", None)},
        context_tier="long_context",
        route_policy=RoutePolicy.STATIC,
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(loop_module.run(cfg))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    by_dir = {
        Path(c["working_directory"]).name: c
        for c in fake_client.create_calls
        if c["working_directory"]
    }
    # The routed Lane runs on a model with no effort dial, so it is sent no
    # effort argument at all — and keeps the tier the harness prices for it.
    assert by_dir["issue-42"]["model"] == "narrow-model"
    assert by_dir["issue-42"]["reasoning_effort"] is None
    assert by_dir["issue-42"]["context_tier"] == "long_context"
    # ...and the unlabelled Lane runs on the verified run-wide default.
    assert by_dir["issue-43"]["model"] == "wide-model"
    assert by_dir["issue-43"]["reasoning_effort"] == "high"
    assert by_dir["issue-43"]["context_tier"] == "long_context"


def test_a_refused_static_route_opens_no_lane_at_all(tmp_path, monkeypatch) -> None:
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(monkeypatch, ("wide-model", ["low", "high"], False))

    cfg = RunConfig(
        model="wide-model",
        reasoning_effort="high",
        context_tier="long_context",
        route_policy=RoutePolicy.STATIC,
        issue_source="github",
        max_iterations=2,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 1
    assert fake_client.create_calls == []
    assert fake_git.active_worktrees == []


def test_a_dynamic_policy_override_reaches_lanes_without_routing_access(
    tmp_path, monkeypatch
) -> None:
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(
                number, labels=["ready-for-agent", "parallel-safe", "task-type:docs"]
            )
            for number in (42, 43)
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(monkeypatch, ("gpt-5-mini", ["max"], True))
    monkeypatch.delenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, raising=False)

    def forbidden_router(*_args, **_kwargs):
        pytest.fail("a run-wide Static override must construct no Route selector")

    monkeypatch.setattr(loop_module, "_make_dynamic_router", forbidden_router)
    config = cli_module.resolve_config(
        cli_module.build_parser().parse_args(["--context-tier", "long_context", "2"]),
        {"GIT_LOOPY_MODEL": "gpt-5-mini", "GIT_LOOPY_REASONING_EFFORT": "max"},
        project={
            "route_policy": "dynamic",
            "routing": {"docs": {"model": "unavailable-static-model", "effort": "high"}},
        },
        global_={},
    ).run

    assert asyncio.run(loop_module.run(config)) == 0
    work = {
        Path(call["working_directory"]).name: call
        for call in fake_client.create_calls
        if call["working_directory"]
    }
    assert set(work) == {"issue-42", "issue-43"}
    for call in work.values():
        assert (call["model"], call["reasoning_effort"], call["context_tier"]) == (
            "gpt-5-mini", "max", "long_context",
        )
    bound = [
        event for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.pickup.bound"
    ]
    assert len(bound) == 2
    assert all(
        (event["model"], event["effort"], event["context_tier"], event["routing_source"])
        == ("gpt-5-mini", "max", "long_context", "defaulted_explicit_override")
        for event in bound
    )


def _script_harness(monkeypatch, *models) -> None:
    """Answer the Run's capability refresh with a scripted harness listing.

    ``models`` are ``(id, efforts, long_context)`` triples; ``efforts=None`` is
    the harness's own spelling of a model with no effort dial.
    """
    from types import SimpleNamespace

    listing = [
        SimpleNamespace(
            id=identifier,
            name=identifier,
            policy=SimpleNamespace(state="enabled", terms=""),
            billing=SimpleNamespace(
                multiplier=1.0,
                token_prices=SimpleNamespace(
                    long_context=SimpleNamespace(max_prompt_tokens=400_000)
                    if long_context
                    else None
                ),
            ),
            supported_reasoning_efforts=efforts,
            default_reasoning_effort=(efforts or [None])[0],
        )
        for identifier, efforts, long_context in models
    ]

    async def _refresh(**_kwargs):
        return static_route.HarnessCapabilities.from_listing(listing)

    monkeypatch.setattr(loop_module, "_refresh_harness_capabilities", _refresh)


def _dynamic_lane_ports(
    monkeypatch, *, answer, capabilities_available=lambda: True,
    long_context_models=(),
) -> dict[str, list[Any]]:
    """Substitute only the two ports a **Dynamic route** takes to the network.

    A real :class:`~git_loopy.dynamic_route.DynamicRouter` over scripted inputs
    — AC13's "injected external ports" — so what a Lane exercises here is the
    Run's own routing boundary rather than a stand-in for it.
    """
    from types import SimpleNamespace
    from decimal import Decimal

    spied: dict[str, list[Any]] = {"assessments": [], "evidence": [], "capabilities": []}

    async def _fetch(method, url, headers):
        spied["evidence"].append(url)
        return json.dumps(
            {
                "data": [
                    {
                        "id": "aa-opus",
                        "name": "aa-opus",
                        "slug": "aa-opus",
                        "evaluations": {
                            "artificial_analysis_intelligence_index": 70.0
                        },
                        "median_output_tokens_per_second": 90.0,
                    },
                    {
                        "id": "aa-terra",
                        "name": "aa-terra",
                        "slug": "aa-terra",
                        "evaluations": {
                            "artificial_analysis_intelligence_index": 40.0
                        },
                        "median_output_tokens_per_second": 200.0,
                    },
                ],
                "prompt_options": {"parallel_queries": 1},
            }
        ).encode("utf-8")

    async def _capabilities(*, warn=None):
        spied["capabilities"].append("listing")
        wide_models = (
            long_context_models() if callable(long_context_models) else long_context_models
        )
        if not capabilities_available():
            return dynamic_route.FreshHarnessCapabilities(
                retrieved_at=datetime(2026, 9, 18, 12, 0, tzinfo=timezone.utc),
                capabilities=static_route.HarnessCapabilities.from_listing([]),
                tier_capacities={},
            )
        return dynamic_route.FreshHarnessCapabilities(
            retrieved_at=datetime(2026, 9, 18, 12, 0, tzinfo=timezone.utc),
            capabilities=static_route.HarnessCapabilities.from_listing(
                [
                    SimpleNamespace(
                        id=identifier,
                        name=identifier,
                        policy=SimpleNamespace(state="enabled", terms=""),
                        billing=SimpleNamespace(
                            multiplier=1.0,
                            token_prices=SimpleNamespace(
                                max_prompt_tokens=400_000,
                                long_context=(
                                    SimpleNamespace(max_prompt_tokens=800_000)
                                    if identifier in wide_models else None
                                ),
                            ),
                        ),
                        supported_reasoning_efforts=["high"],
                        default_reasoning_effort="high",
                    )
                    for identifier in ("claude-opus-5", "gpt-5.6-terra")
                ]
            ),
            tier_capacities={
                (identifier, tier): capacity
                for identifier in ("claude-opus-5", "gpt-5.6-terra")
                for tier, capacity in (
                    ("default", 400_000),
                    ("long_context", 800_000 if identifier in wide_models else 0),
                )
                if capacity
            },
        )

    monkeypatch.setattr(dynamic_route, "_stdlib_fetch", _fetch)
    monkeypatch.setattr(loop_module, "_fetch_harness_evidence", _capabilities)

    async def _assess(selector, request):
        spied["assessments"].append((selector, request))
        output = answer(request)
        if inspect.isawaitable(output):
            output = await output
        return dynamic_route.SelectorCallResult(
            output=output, routing_credits=Decimal("0.25")
        )

    # Unwrap any router a previous call in this test already installed, so a
    # second Run's assessments are counted against its own spy rather than the
    # first Run's closure (#565's multi-Run tests).
    real_router = getattr(
        loop_module._make_dynamic_router, "_real_router", loop_module._make_dynamic_router
    )

    def _router(prerequisites, *, selector_assess, recorder, admission_ledger, warn):
        del selector_assess
        return real_router(
            prerequisites, selector_assess=_assess, recorder=recorder,
            admission_ledger=admission_ledger,
            warn=warn,
        )

    _router._real_router = real_router  # type: ignore[attr-defined]
    monkeypatch.setattr(loop_module, "_make_dynamic_router", _router)
    return spied


def _elects_lane_model(model: str, tier: str = "default"):
    def _answer(request) -> str:
        (chosen,) = [
            c for c in request.candidates if c.model == model and c.context_tier == tier
        ]
        answer = {
            "candidate_identity": chosen.stable_identity,
            "summary": "strongest verified index for this Lane's work",
        }
        if any(
            attempt.capability_evidence
            and attempt.configuration
            == (chosen.model, chosen.reasoning_effort, chosen.context_tier)
            for attempt in request.prior_attempts
        ):
            answer["repeat_justification"] = (
                "no eligible candidate scores higher on this evidence"
            )
        return json.dumps(answer)

    return _answer


def test_a_dynamic_route_reaches_each_lanes_own_work_session(
    tmp_path, monkeypatch
) -> None:
    """AC13's second mode: rolling dispatch routes at the same Pickup seam.

    The serial Iteration and a Lane contribution share one
    ``_classify_at_pickup``, so a **Dynamic route** that works serially and not
    in a Lane would mean two routing implementations rather than one boundary.
    Both Lanes are routed independently — each buys its own assessment, because
    a route is elected for *an issue* and not for a Run.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))

    exit_code = asyncio.run(loop_module.run(_dynamic_parallel_config()))
    assert exit_code == 0, f"expected exit 0, got {exit_code}"

    by_dir = {
        Path(c["working_directory"]).name: c
        for c in fake_client.create_calls
        if c["working_directory"]
    }
    assert by_dir["issue-42"]["model"] == "claude-opus-5"
    assert by_dir["issue-42"]["reasoning_effort"] == "high"
    assert by_dir["issue-43"]["model"] == "claude-opus-5"
    assert len(spied["assessments"]) == 2


@pytest.mark.parametrize("entrypoint", ["update", "init", "upgrade"])
@pytest.mark.parametrize(
    ("choice", "saved_route", "outage", "expected_model", "expected_source"),
    [
        ("keep", False, None, "gpt-5.6-terra", "routed"),
        ("migrate", False, None, "claude-opus-5", "dynamic"),
        ("migrate", True, None, "gpt-5.6-terra", "routed"),
        ("migrate", False, "source", None, None),
        ("migrate", True, "source", "gpt-5.6-terra", "routed"),
        ("migrate", False, "access", None, None),
        ("migrate", True, "access", "gpt-5.6-terra", "routed"),
    ],
)
def test_a_saved_routing_choice_reaches_lanes_only_after_fresh_readiness(
    tmp_path, monkeypatch, entrypoint, choice, saved_route, outage,
    expected_model, expected_source
) -> None:
    import os

    from git_loopy import cli, settings
    from tests.test_config_cmd import _write_measured
    from tests.test_init_routing import _first_setup_for_run
    from tests.test_routing_migration import _authorized_values, _listing, _update
    from tests.test_upgrade_routing import _upgrade_and_update

    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    tracker = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(ref, labels=[
                "ready-for-agent", "parallel-safe", "task-type:implementation",
            ])
            for ref in (42, 43)
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: tracker)
    client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    _listing(monkeypatch)
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))
    values = _authorized_values()
    values["route_associations"] = {
        "aa-opus": "claude-opus-5@high", "aa-terra": "gpt-5.6-terra@high",
    }
    if saved_route:
        values["routing"] = {
            "implementation": {"model": "gpt-5.6-terra", "effort": "high"}
        }
    path = settings.project_config_path(tmp_path)
    _write_measured(tmp_path, implementation=("gpt-5.6-terra", "high"))
    if entrypoint == "upgrade":
        path = settings.global_config_path(os.environ)
        settings.write_config_atomic(path, values)
        if choice == "keep":
            monkeypatch.delenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV)
        assert _upgrade_and_update(tmp_path, choice=choice) == 0
        assert not settings.project_config_path(tmp_path).exists()
    elif entrypoint == "update":
        settings.write_config_atomic(path, values)
        assert _update(tmp_path, routing_choice=choice) == 0
    else:
        assert not path.exists()
        assert _first_setup_for_run(
            tmp_path, monkeypatch, choice=choice, saved_route=saved_route
        ) == 0
        if not saved_route:
            assert "routing" not in settings.load_config_table(path)
    assert client.create_calls == [] and spied["assessments"] == []
    saved = path.read_bytes()
    if outage == "source":
        async def unavailable(*_args):
            raise OSError("source unavailable after migration")
        monkeypatch.setattr(dynamic_route, "_stdlib_fetch", unavailable)
    elif outage == "access":
        monkeypatch.delenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV)

        async def forbidden_evidence(*_args):
            pytest.fail("missing access must not start a leaderboard request")

        monkeypatch.setattr(dynamic_route, "_stdlib_fetch", forbidden_evidence)
    tables = settings.load_configs(tmp_path, os.environ)
    config = cli.resolve_config(
        cli.build_parser().parse_args(["2"]),
        {},
        project=tables.project,
        global_=tables.global_,
        measured=tables.measured,
    ).run

    code = asyncio.run(loop_module.run(config))

    assert path.read_bytes() == saved
    bound = [e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pickup.bound"]
    if expected_model is None:
        assert code != 0
        assert client.create_calls == [] and bound == [] and spied["assessments"] == []
        return
    assert code == 0
    assert len(client.create_calls) == len(bound) == 2
    assert {Path(call["working_directory"]).name for call in client.create_calls} == {
        "issue-42", "issue-43",
    }
    assert {
        (call["model"], call["reasoning_effort"], call["context_tier"])
        for call in client.create_calls
    } == {(expected_model, "high", "default")}
    assert {
        (e["model"], e["effort"], e["context_tier"], e["routing_source"])
        for e in bound
    } == {(expected_model, "high", "default", expected_source)}
    assert len(spied["assessments"]) == (2 if expected_source == "dynamic" else 0)
    assert config.escalation_rung is None


def test_a_lane_whose_dynamic_route_is_unavailable_opens_no_session(
    tmp_path, monkeypatch
) -> None:
    """AC11 in rolling dispatch: refuse the Lane, never fall back to a default.

    The Lane's reservation goes back to the scheduler rather than being held by
    an issue that cannot start, and the run-wide default — which under this
    policy was never verified, precisely because the selector was meant to
    replace it — does not quietly take the route's place.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    _dynamic_lane_ports(
        monkeypatch,
        answer=lambda _request: json.dumps(
            {"candidate_identity": "nine", "summary": "not on the list"}
        ),
    )

    exit_code = asyncio.run(loop_module.run(_dynamic_parallel_config()))

    # Nonzero because the only candidate could not be routed and nothing ran —
    # the same answer the serial path gives, and the point of AC11: a Run that
    # silently succeeded here would have succeeded by taking the unverified
    # run-wide default the selector was meant to replace.
    assert exit_code != 0
    assert fake_client.create_calls == []
    assert fake_git.active_worktrees == []


def _dynamic_retry_lane_run(
    tmp_path, monkeypatch, *, outcome="no_progress", setup_entrypoint=None, **overrides
):
    """A Lane and a later serial Pickup, sharing the real Run's ledgers."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    class OutcomeSession(_NoProgressFakeSession):
        async def send_and_wait(self, prompt, *, timeout=60.0, **extra):
            if outcome == "crash":
                raise ConnectionError("offline harness transport failed")
            if outcome == "advanced":
                target = (
                    fake_git.worktree_client(Path(self._working_directory))
                    if self._working_directory else fake_git
                )
                target.simulate_agent_commit(subject="feat: advance without closing")
            return await super().send_and_wait(prompt, timeout=timeout, **extra)

    fake_client = _NoProgressFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    fake_client._session_cls = OutcomeSession
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(
        monkeypatch,
        answer=overrides.pop("answer", _elects_lane_model("claude-opus-5")),
        capabilities_available=overrides.pop("capabilities_available", lambda: True),
    )
    if setup_entrypoint is None:
        config = _dynamic_parallel_config(**overrides)
    else:
        from git_loopy import settings
        from tests.test_routing_migration import _saved_routing_config

        config = _saved_routing_config(
            tmp_path, monkeypatch, entrypoint=setup_entrypoint,
            **{"max_iterations": 2, **overrides},
        )
        assert fake_client.create_calls == [] and spied["assessments"] == []
        path = settings.project_config_path(tmp_path)
        saved = path.read_bytes()
    exit_code = asyncio.run(loop_module.run(config))
    if setup_entrypoint is not None:
        assert path.read_bytes() == saved
    return fake_client, spied, exit_code


@pytest.mark.parametrize("ready_at_preflight", [False, True])
def test_lane_pickup_rechecks_readiness_instead_of_inheriting_the_preflight(
    tmp_path, monkeypatch, ready_at_preflight
) -> None:
    reads = 0

    def available():
        nonlocal reads
        reads += 1
        return ready_at_preflight if reads == 1 else not ready_at_preflight

    client, spied, _code = _dynamic_retry_lane_run(
        tmp_path,
        monkeypatch,
        capabilities_available=available,
        max_iterations=1,
    )

    assert reads >= 2
    resolved = [
        row for row in _logged_events(tmp_path)
        if row["type"] == "wrapper.routing.resolved"
    ]
    if ready_at_preflight:
        assert client.create_calls == []
        assert spied["assessments"] == []
        assert resolved == []
    else:
        assert len(spied["assessments"]) == 1
        assert len(client.create_calls) == 1
        assert client.create_calls[0]["model"] == "claude-opus-5"
        assert Path(client.create_calls[0]["working_directory"]).name == "issue-42"
        assert resolved[0]["model"] == "claude-opus-5"


@pytest.mark.parametrize(
    ("outcome", "prior_outcome", "position"),
    [
        ("no_progress", dynamic_route.PriorOutcome.DID_NOT_SOLVE, "retrying"),
        ("crash", dynamic_route.PriorOutcome.INFRASTRUCTURE_FAILURE, "retrying"),
        ("advanced", dynamic_route.PriorOutcome.ADVANCED, "fresh"),
    ],
)
@pytest.mark.parametrize("retry_model", ["claude-opus-5", "gpt-5.6-terra"])
@pytest.mark.parametrize("entrypoint", [None, "init", "update"])
def test_a_lane_outcome_reaches_its_next_dynamic_pickup(
    tmp_path, monkeypatch, outcome, prior_outcome, position, retry_model, entrypoint
) -> None:
    """Both dispatch paths read one history without manufacturing Attempts."""
    fake_client, spied, _exit_code = _dynamic_retry_lane_run(
        tmp_path, monkeypatch, outcome=outcome, max_nmt_strikes=9,
        answer=lambda request: _elects_lane_model(
            retry_model if request.prior_attempts else "claude-opus-5"
        )(request),
        setup_entrypoint=entrypoint,
    )

    lane, retry = (
        request
        for _selector, request in spied["assessments"]
        if "Test issue 42" in request.issue
    )
    assert lane.prior_attempts == ()
    (evidence,) = retry.prior_attempts
    assert evidence.model == "claude-opus-5"
    assert evidence.outcome is prior_outcome
    assert evidence.capability_evidence is (outcome == "no_progress")

    resolved = [
        e for e in _logged_events(tmp_path) if e["type"] == "wrapper.routing.resolved"
    ]
    assert [(e["issue"], e["attempt"], e["lifecycle_position"]) for e in resolved] == [
        (42, 1, "fresh"),
        (42, 2, position),
    ]
    assert [call["model"] for call in fake_client.create_calls] == [
        "claude-opus-5", retry_model
    ]
    assert [event["model"] for event in resolved] == ["claude-opus-5", retry_model]


@pytest.mark.parametrize("outcome", ["no_progress", "crash"])
@pytest.mark.parametrize("entrypoint", [None, "init", "update"])
def test_dynamic_lane_retry_exhaustion_starts_no_third_attempt(
    tmp_path, monkeypatch, outcome, entrypoint
) -> None:
    fake_client, spied, exit_code = _dynamic_retry_lane_run(
        tmp_path, monkeypatch, outcome=outcome, max_iterations=5, max_nmt_strikes=2,
        setup_entrypoint=entrypoint,
    )

    assert exit_code == 1
    assert len([
        request for _, request in spied["assessments"] if "Test issue 42" in request.issue
    ]) == 2
    events = _logged_events(tmp_path)
    # #42's defeat stops nothing but #42 (ADR-0070): #43 takes its own two
    # Strikes, and the Run ends once neither has any left.
    assert [
        e["issue"] for e in events if e["type"] == "wrapper.pickup.bound"
    ].count(42) == 2
    assert [
        (e["strikes"], e["outcome"])
        for e in events
        if e["type"] == "wrapper.strike" and e["issue"] == 42
    ] == [(1, "warn"), (2, "skip")]
    assert [e["outcome"] for e in events if e["type"] == "wrapper.run.end"] == [
        "all_skipped"
    ]
    assert {
        (call["model"], call["reasoning_effort"], call["context_tier"])
        for call in fake_client.create_calls
    } == {("claude-opus-5", "high", "default")}
    assert Path(fake_client.create_calls[0]["working_directory"]).name == "issue-42"
    first, retry = [
        request for _, request in spied["assessments"] if "Test issue 42" in request.issue
    ]
    assert first.prior_attempts == ()
    assert retry.prior_attempts[0].outcome is (
        dynamic_route.PriorOutcome.INFRASTRUCTURE_FAILURE
        if outcome == "crash" else dynamic_route.PriorOutcome.DID_NOT_SOLVE
    )


def test_explicit_default_equal_rung_wins_after_a_dynamic_lane(
    tmp_path, monkeypatch
) -> None:
    fake_client, spied, exit_code = _dynamic_retry_lane_run(
        tmp_path, monkeypatch, escalation_rung=("gpt-5.6-terra", "high")
    )

    assert exit_code == 0
    assert len([
        request for _, request in spied["assessments"] if "Test issue 42" in request.issue
    ]) == 1
    assert [call["model"] for call in fake_client.create_calls] == [
        "claude-opus-5", "gpt-5.6-terra"
    ]
    bound = [e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pickup.bound"]
    assert [(e["routing_source"], e["lifecycle_position"]) for e in bound] == [
        ("dynamic", "fresh"), ("escalated", "retrying")
    ]


def test_a_run_wide_override_remains_authoritative_after_a_lane_retry(
    tmp_path, monkeypatch
) -> None:
    fake_client, spied, exit_code = _dynamic_retry_lane_run(
        tmp_path, monkeypatch, routing_suppressed=True,
    )

    assert exit_code == 0
    assert spied["assessments"] == []
    assert [call["model"] for call in fake_client.create_calls] == [
        "gpt-5.6-terra", "gpt-5.6-terra"
    ]
    bound = [e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pickup.bound"]
    assert [e["routing_source"] for e in bound] == [
        "defaulted_explicit_override", "defaulted_explicit_override"
    ]


@pytest.mark.parametrize("refusal", ["invalid_output", "allowance", "eligibility"])
@pytest.mark.parametrize("entrypoint", [None, "init", "update"])
def test_unavailable_dynamic_retry_after_a_lane_spends_no_attempt(
    tmp_path, monkeypatch, refusal, entrypoint
) -> None:
    eligible = True

    def answer(request):
        if request.prior_attempts:
            return None
        return _elects_lane_model("claude-opus-5")(request)

    # Withdraw eligibility after the first session, not while binding its route.
    if refusal == "eligibility":
        original_send = _NoProgressFakeSession.send_and_wait

        async def send_then_withdraw(session, *args, **kwargs):
            nonlocal eligible
            result = await original_send(session, *args, **kwargs)
            eligible = False
            return result

        monkeypatch.setattr(_NoProgressFakeSession, "send_and_wait", send_then_withdraw)

    config = {"routing_credit_allowance": Decimal("0.25")} if refusal == "allowance" else {}
    fake_client, spied, exit_code = _dynamic_retry_lane_run(
        tmp_path, monkeypatch, answer=answer,
        capabilities_available=lambda: eligible, setup_entrypoint=entrypoint, **config
    )

    expected_sessions = 2 if refusal == "invalid_output" else 1
    assert exit_code == (0 if refusal == "invalid_output" else 1)
    assert len(fake_client.create_calls) == expected_sessions
    events = _logged_events(tmp_path)
    # Only the sessions that ran charge a Strike (ADR-0070); the refused retry
    # opened none, so #42 keeps the one its Lane stall cost it.
    assert sorted(
        (e["issue"], e["strikes"]) for e in events if e["type"] == "wrapper.strike"
    ) == ([(42, 1), (43, 1)] if refusal == "invalid_output" else [(42, 1)])
    resolutions = [e for e in events if e["type"] == "wrapper.routing.resolved"]
    assert len(resolutions) == expected_sessions
    assert len([e for e in resolutions if e["issue"] == 42]) == 1
    refused = [e for e in events if e["type"] == "wrapper.pickup.skipped"]
    assert any(e["issue"] == 42 and "dynamic route unavailable" in e["reason"] for e in refused)
    if refusal != "invalid_output":
        assert len(spied["assessments"]) == 1
    assert fake_client.create_calls[0]["model"] == "claude-opus-5"
    assert Path(fake_client.create_calls[0]["working_directory"]).name == "issue-42"
    if refusal == "allowance":
        assert any("quota_exhausted" in event["reason"] for event in refused)
        assert resolutions[0]["routing_credits"] == "0.25"


def _dynamic_parallel_config(**overrides) -> RunConfig:
    from decimal import Decimal

    base: dict[str, Any] = dict(
        model="gpt-5.6-terra",
        reasoning_effort="high",
        context_tier="default",
        route_policy=RoutePolicy.DYNAMIC,
        routing_deadline_seconds=30,
        routing_credit_allowance=Decimal("5"),
        selector_concurrency=1,
        route_associations={
            "aa-opus": "claude-opus-5@high",
            "aa-terra": "gpt-5.6-terra@high",
        },
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )
    base.update(overrides)
    return RunConfig(**base)


def test_a_pins_failed_preparation_read_binds_nothing_under_a_dynamic_route(
    tmp_path, monkeypatch
) -> None:
    """A failed preparation read of the Pin is the Pin unread, not refused (#430).

    The **Dynamic route** re-reads the bound candidate before it routes. One
    failed read of the Pin there used to pass it over and bind #42 in the
    Pin's own Iteration.
    """
    fake_gh = _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
        gh_cls=_UnreadableViewGitHubClient,
        unreadable=44,
        nth=4,
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))

    asyncio.run(
        loop_module.run(_dynamic_parallel_config(issue_pin=44, max_iterations=2))
    )

    assert isinstance(fake_gh, _UnreadableViewGitHubClient)
    assert fake_gh.refusals == 1
    assert _bindings(_logged_events(tmp_path)) == [(44, "pin")]


def test_a_transient_selector_failure_on_the_pin_binds_nothing(
    tmp_path, monkeypatch
) -> None:
    """A router call that did not happen is the Pin unread, not refused (#430).

    The selector fails once while routing the Pin. ``selector_unavailable``
    says nothing about the Pin, so its Iteration binds nothing rather than #42.
    """
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    elect = _elects_lane_model("claude-opus-5")
    failures = {"left": 1}

    def _flaky(request):
        if failures["left"]:
            failures["left"] -= 1
            raise RuntimeError("selector endpoint returned 502")
        return elect(request)

    _dynamic_lane_ports(monkeypatch, answer=_flaky)

    asyncio.run(
        loop_module.run(_dynamic_parallel_config(issue_pin=44, max_iterations=2))
    )

    events = _logged_events(tmp_path)
    assert failures["left"] == 0
    assert _bindings(events) == [(44, "pin")]


# ---------------------------------------------------------------------------
# A parallel-safe Pin keeps the next Lane through a failure that is not an
# answer about it (#645)
# ---------------------------------------------------------------------------


def _wire_parallel_safe_pin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    pin_labels: Sequence[str] = (),
    gh_cls: type[FakeGitHubClient] = FakeGitHubClient,
    **gh_kwargs: Any,
) -> tuple[FakeGitHubClient, FakeGitClient]:
    """#41-#43 all ``parallel-safe``, with Leases in force; #43 is the Pin."""
    fake_gh = _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(
                43, labels=["ready-for-agent", "parallel-safe", *pin_labels]
            ),
        ],
        gh_cls=gh_cls,
        **gh_kwargs,
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    return fake_gh, fake_git


def _fail_lease_probes(
    monkeypatch: pytest.MonkeyPatch, fake_git: FakeGitClient, issue: int, *, times: int
) -> dict[str, Any]:
    """Make the first ``times`` probes of ``issue``'s **Lease** remote fail.

    Returns a record of the failures still to come and when each probe ran.
    """
    real_probe = fake_git.probe_remote_ref
    record: dict[str, Any] = {"left": times, "at": []}

    def probe(remote: str, ref: str) -> str | None:
        if ref == lease_ref(issue):
            record["at"].append(time.monotonic())
            if record["left"]:
                record["left"] -= 1
                raise git_module.GitError(
                    ["git", "ls-remote", remote, ref], 128, "no route to host"
                )
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe)
    return record


class _PreparationReadFailsGitHubClient(FakeGitHubClient):
    """A tracker whose **Dynamic route** preparation read of one issue fails once.

    Only the read ``refresh_for_preparation`` makes fails, so the failure lands
    at the same step whatever order the driver and the Lane threads read in.
    Pair it with :func:`_no_preparation_ahead`, so that read is the Lane
    Pickup's own.
    """

    def __init__(self, *, unreadable: int, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._unreadable = unreadable
        self.refusals = 0

    def issue_view(self, number: int) -> gh_module.Issue:
        preparing = any(
            frame.function == "refresh_for_preparation"
            for frame in inspect.stack(context=0)
        )
        if number == self._unreadable and preparing and not self.refusals:
            self.refusals += 1
            raise gh_module.GhError(
                ["gh", "issue", "view", str(number)], 1, "HTTP 502"
            )
        return super().issue_view(number)


def _no_preparation_ahead(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prepare no route ahead of a Lane, so each preparation read is a Pickup's."""
    monkeypatch.setattr(
        loop_module._ParallelLoop, "_prepare_rolling_pool_ahead", lambda self: None
    )


def _record_pin_spends(monkeypatch: pytest.MonkeyPatch) -> list[int | None]:
    """Record the Pin each :meth:`spend_pin` call spends, in order."""
    spent: list[int | None] = []
    real_spend = loop_module._Loop.spend_pin

    def spend(self: Any) -> None:
        spent.append(self.live_pin)
        real_spend(self)

    monkeypatch.setattr(loop_module._Loop, "spend_pin", spend)
    return spent


def _lane_starts(events: list[dict[str, Any]]) -> list[int]:
    return [e["issue"] for e in events if e["type"] == "wrapper.contribution.start"]


def test_a_failed_lease_probe_of_a_parallel_safe_pin_keeps_its_lane(
    tmp_path, monkeypatch
) -> None:
    """An unread Lease is not an answer about the Pin, so it keeps the Lane (#645).

    The walk had already taken the Pin out of the Rolling cache when its Lease
    probe failed, and that used to refuse it for the Run: ``--issue 43 1``
    spent its only unit on #41.
    """
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    probes = _fail_lease_probes(monkeypatch, fake_git, 43, times=1)

    asyncio.run(loop_module.run(_pinned_config(43, max_iterations=1)))

    assert probes["left"] == 0
    assert _bindings(_logged_events(tmp_path)) == [(43, "pin")]


def test_a_lane_pin_read_within_the_bound_announces_only_transitions(
    tmp_path, monkeypatch
) -> None:
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    _fail_lease_probes(monkeypatch, fake_git, 43, times=3)

    asyncio.run(loop_module.run(_pinned_config(43, max_iterations=1)))

    events = _logged_events(tmp_path)
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [(e["state"], e.get("outcome")) for e in unread] == [
        ("holding", None), ("ended", "bound"),
    ]
    assert {e["read"] for e in unread} == {"lease"}
    assert len({e["first_unread_at"] for e in unread}) == 1
    assert all(e["issue"] == 43 and e["iter"] is None for e in unread)
    assert all("lane_id" not in e and "contribution_id" not in e for e in unread)
    assert _bindings(events) == [(43, "pin")]
    assert len([e for e in events if e["type"] == "wrapper.contribution.start"]) == 1
    log = _diag_log(tmp_path)
    lines = [line for line in log.splitlines() if "Unread Pin #43" in line]
    assert len(lines) == 2
    assert "the Pin was not read" not in log
    assert unread[0]["reason"] == (
        "Lease could not be taken (remote unreadable): no route to host"
    )
    assert "WARNING issue #43: Lease" not in log
    assert "serial-required Pool read was partial" not in log


def test_a_lane_pin_keeps_one_clock_when_its_read_changes_after_lapse(
    tmp_path, monkeypatch
) -> None:
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    monkeypatch.setattr(loop_module, "_PIN_UNREAD_HOLD_SECONDS", 0.01)
    _fail_lease_probes(monkeypatch, fake_git, 43, times=3)
    real_add = fake_git.add_worktree
    failures = 3

    def add(path: Path, *, branch: str, base: str):
        nonlocal failures
        if Path(path).name == "issue-43" and failures:
            failures -= 1
            raise git_module.GitError(
                ["git", "worktree", "add"], 128, "disk full\nstorage unavailable"
            )
        return real_add(path, branch=branch, base=base)

    monkeypatch.setattr(fake_git, "add_worktree", add)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=3)), timeout=15
    ))
    events = _logged_events(tmp_path)
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [(e["state"], e["read"]) for e in unread] == [
        ("holding", "lease"), ("lapsed", "lease"),
        ("lapsed", "worktree"), ("ended", "worktree"),
    ]
    assert unread[-1]["outcome"] == "bound"
    assert len({e["first_unread_at"] for e in unread}) == 1
    assert _bindings(events) == [(41, "order"), (42, "order"), (43, "pin")]
    assert "Issue clone setup for issue #43 failed" not in _diag_log(tmp_path)
    assert "disk full\nstorage unavailable" in unread[2]["reason"]
    assert "\nstorage unavailable" not in _diag_log(tmp_path)


def test_a_lane_pin_changing_reads_does_not_restart_the_monotonic_bound(
    tmp_path, monkeypatch
) -> None:
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    now = 0.0
    monkeypatch.setattr(loop_module, "_pin_unread_clock", lambda: now, raising=False)
    _fail_lease_probes(monkeypatch, fake_git, 43, times=1)
    real_add = fake_git.add_worktree
    attempts = 0

    def add(path: Path, *, branch: str, base: str):
        nonlocal now, attempts
        if Path(path).name == "issue-43":
            attempts += 1
            if attempts <= 2:
                now = 599.0 if attempts == 1 else 600.0
                raise git_module.GitError(["git", "worktree", "add"], 128, "disk full")
        return real_add(path, branch=branch, base=base)

    monkeypatch.setattr(fake_git, "add_worktree", add)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=3)), timeout=15
    ))
    events = _logged_events(tmp_path)
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [(e["state"], e["read"]) for e in unread] == [
        ("holding", "lease"), ("holding", "worktree"),
        ("lapsed", "worktree"), ("ended", "worktree"),
    ]
    assert len({e["first_unread_at"] for e in unread}) == 1
    assert events.index(unread[2]) < events.index(_first_work(events))


def test_a_lapsed_pin_read_again_binds_before_priority_serial(
    tmp_path, monkeypatch
) -> None:
    _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(42, labels=["ready-for-agent", "priority"]),
        _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
    ])
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    _fail_lease_probes(monkeypatch, fake_git, 43, times=1)
    now = 0.0

    def clock() -> float:
        nonlocal now
        result = now
        now = 600.0
        return result

    monkeypatch.setattr(loop_module, "_pin_unread_clock", clock)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=1)), timeout=15
    ))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(43, "pin")]
    assert next(
        e for e in events if e["type"] == "wrapper.pin.unread" and e["state"] == "ended"
    )["outcome"] == "bound"


@pytest.mark.parametrize("serial", [False, True], ids=["lane", "serial"])
def test_a_partial_read_does_not_restart_the_pins_first_unread_clock(
    tmp_path, monkeypatch, serial
) -> None:
    now = 0.0
    partial = False

    class Tracker(FakeGitHubClient):
        def issue_list(self, label: str, state: str = "open") -> gh_module.IssueListPage:
            nonlocal now, partial
            page = super().issue_list(label, state)
            unread = [
                e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pin.unread"
            ]
            if unread and not any(e["state"] == "lapsed" for e in unread):
                now = 0.9 if not partial else 1.0
                if not partial:
                    partial = True
                    return dataclass_replace(
                        page, issues=tuple(i for i in page.issues if i.number != 43),
                        complete=False,
                    )
            return page

    _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(41, labels=_PARALLEL_SAFE),
        _make_issue(43, labels=["ready-for-agent", *([] if serial else ["parallel-safe"])]),
    ], gh_cls=Tracker)
    monkeypatch.setattr(loop_module, "_pin_unread_clock", lambda: now)
    monkeypatch.setattr(loop_module, "_PIN_UNREAD_HOLD_SECONDS", 1.0)
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    real_probe = fake_git.probe_remote_ref

    def probe(remote, ref):
        if ref == lease_ref(43) and not any(
            e["type"] == "wrapper.pin.unread" and e["state"] == "lapsed"
            for e in _logged_events(tmp_path)
        ):
            raise git_module.GitError(["git", "ls-remote"], 128, "offline")
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=3)), timeout=5,
    ))
    events = _logged_events(tmp_path)
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    lapse = next(e for e in unread if e["state"] == "lapsed")
    assert partial and now == 1.0
    assert unread[0]["state"] == "holding"
    assert len({e["first_unread_at"] for e in unread}) == 1
    assert events.index(lapse) < next(
        i for i, e in enumerate(events) if e["type"] == "wrapper.pickup.bound"
    )
    assert (43, "pin") in _bindings(events)
    assert unread[-1]["outcome"] == "bound"
    assert not any(e["state"] == "holding" for e in unread[unread.index(lapse):])


@pytest.mark.parametrize("serial", [False, True], ids=["lane", "serial"])
@pytest.mark.parametrize(
    "refusal", ["blocked", "awaiting_merge", "leased", "task_type", "stale"],
)
def test_a_pin_read_and_refused_after_a_hold_is_spent(
    tmp_path, monkeypatch, serial, refusal
) -> None:
    labels = ["ready-for-agent", *([] if serial else ["parallel-safe"])]
    pin = _make_issue(43, labels=labels)
    fake_gh = _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(41, labels=_PARALLEL_SAFE),
        _make_issue(42, labels=_PARALLEL_SAFE),
        pin,
    ], pull_request_states_by_id={"PR_90": "open"})
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    real_probe = fake_git.probe_remote_ref
    failed = False

    def probe(remote: str, ref: str) -> str | None:
        nonlocal failed
        if ref == lease_ref(43) and not failed:
            failed = True
            if refusal == "blocked":
                fake_gh.seed_issue(dataclass_replace(pin, blocked_by=_OPEN_BLOCKER))
            elif refusal == "awaiting_merge":
                fake_gh.seed_issue(dataclass_replace(
                    pin, closing_references=gh_module.ClosingReferences(
                        complete=True,
                        nodes=(gh_module.ClosingReference(node_id="PR_90", ref="x/y#90"),),
                    ),
                ))
            elif refusal == "leased":
                _rival_lease(fake_git, 43, repository="x/y")
            elif refusal == "task_type":
                fake_gh.seed_issue(dataclass_replace(
                    pin, labels=[*labels, "task-type:bogus"],
                ))
            else:
                fake_gh.seed_issue(dataclass_replace(pin, state="CLOSED"))
            raise git_module.GitError(["git", "ls-remote"], 128, "offline")
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=3 if serial else 2)),
        timeout=15,
    ))
    events = _logged_events(tmp_path)
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [(e["state"], e.get("outcome")) for e in unread] == [
        ("holding", None), ("ended", "spent"),
    ]
    assert _bindings(events) == [(41, "order"), (42, "order")]
    assert events.index(unread[-1]) < next(
        i for i, e in enumerate(events) if e["type"] == "wrapper.pickup.bound"
    )
    assert not any(
        e["type"] == "wrapper.strike" and e.get("issue") == 43 for e in events
    )


@pytest.mark.parametrize("end", ["stopped", "spent"])
def test_a_lane_pin_announces_the_end_of_an_unread_hold(
    tmp_path, monkeypatch, end
) -> None:
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    built = _capture_parallel_loops(monkeypatch)
    real_probe = fake_git.probe_remote_ref
    attempts = 0

    def probe(remote: str, ref: str) -> str | None:
        nonlocal attempts
        if ref == lease_ref(43):
            attempts += 1
            if attempts == 1:
                raise git_module.GitError(["git", "ls-remote"], 128, "offline")
            if end == "stopped":
                built[0].request_stop_drain()
                raise git_module.GitError(["git", "ls-remote"], 128, "offline")
            _rival_lease(fake_git, 43, repository="x/y")
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=2)), timeout=15
    ))
    events = _logged_events(tmp_path)
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [(e["state"], e.get("outcome")) for e in unread] == [
        ("holding", None), ("ended", end),
    ]
    if end == "stopped":
        assert _bindings(events) == []
        assert next(e for e in events if e["type"] == "wrapper.run.end")["outcome"] == (
            "operator_stop"
        )
    else:
        assert _bindings(events) == [(41, "order"), (42, "order")]


@pytest.mark.parametrize("serial", [False, True], ids=["lane", "serial"])
def test_a_lapsed_pin_cannot_bind_under_another_runs_lease(
    tmp_path, monkeypatch, serial
) -> None:
    _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(41, labels=_PARALLEL_SAFE),
        _make_issue(43, labels=["ready-for-agent", *([] if serial else ["parallel-safe"])]),
    ])
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(loop_module, "_PIN_UNREAD_HOLD_SECONDS", 1.0)

    def clock():
        return 1.0 if any(
            e["type"] == "wrapper.pin.unread" for e in _logged_events(tmp_path)
        ) else 0.0

    monkeypatch.setattr(loop_module, "_pin_unread_clock", clock)
    real_probe = fake_git.probe_remote_ref
    rival = False

    def probe(remote, ref):
        nonlocal rival
        if ref == lease_ref(43) and not rival:
            if not any(
                e["type"] == "wrapper.pin.unread" and e["state"] == "lapsed"
                for e in _logged_events(tmp_path)
            ):
                raise git_module.GitError(["git", "ls-remote"], 128, "offline")
            rival = True
            _rival_lease(fake_git, 43, repository="x/y")
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=0)), timeout=15,
    ))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(41, "order")]
    assert [(e["state"], e.get("outcome")) for e in events if e["type"] == "wrapper.pin.unread"] == [
        ("holding", None), ("lapsed", None), ("ended", "spent"),
    ]
    assert any(
        e["type"] == "wrapper.pickup.skipped" and e["issue"] == 43
        and e["reason"] == "held by another Run's live Lease"
        for e in events
    )


@pytest.mark.parametrize("failure", ["tracker", "readiness", "membership"])
def test_a_lane_pin_announces_tracker_and_readiness_holds(
    tmp_path, monkeypatch, failure
) -> None:
    class Tracker(FakeGitHubClient):
        failures = 0
        views = 0

        def issue_view(self, number: int) -> gh_module.Issue:
            issue = super().issue_view(number)
            if number == 43:
                self.views += 1
                if self.views > 1 and self.failures < 3:
                    self.failures += 1
                    if failure == "tracker":
                        raise gh_module.GhError(["gh", "issue", "view"], 1, "HTTP 502")
                    if failure == "readiness":
                        return dataclass_replace(issue, blocked_by=BlockedByRead.unprovable())
            return issue

        def issue_list(self, label: str, state: str = "open") -> gh_module.IssueListPage:
            page = super().issue_list(label, state)
            if failure == "membership" and self.failures < 3:
                self.failures += 1
                return dataclass_replace(page, complete=False)
            return page

    _wire_parallel_safe_pin(tmp_path, monkeypatch, gh_cls=Tracker)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=1)), timeout=15
    ))
    events = _logged_events(tmp_path)
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [(e["state"], e["read"]) for e in unread] == [
        ("holding", "readiness" if failure == "readiness" else "tracker"),
        ("ended", "readiness" if failure == "readiness" else "tracker"),
    ]
    assert unread[-1]["outcome"] == "bound"
    assert _bindings(events) == [(43, "pin")]
    if failure == "tracker":
        assert "HTTP 502" in unread[0]["reason"]
    log = _diag_log(tmp_path)
    assert len([line for line in log.splitlines() if "Unread Pin #43" in line]) == 2
    assert "quarantin" not in log
    assert "serial-required Pool read was partial" not in log


@pytest.mark.parametrize(
    "case",
    json.loads(
        (Path(__file__).resolve().parents[2] / "conformance" / "rolling-unread-pin.json")
        .read_text(encoding="utf-8")
    )["cases"],
    ids=lambda case: case["name"],
)
def test_rolling_unread_pin_fixture_at_the_complete_run_seam(
    tmp_path, monkeypatch, case
) -> None:
    _wire_rolling_run(
        tmp_path, monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(42, labels=[
                "ready-for-agent", "priority",
                *([] if case.get("priority_serial") else ["parallel-safe"]),
            ]),
            _make_issue(43, labels=[
                "ready-for-agent", *([] if case.get("serial_pin") else ["parallel-safe"]),
            ]),
        ],
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(loop_module, "_PIN_UNREAD_HOLD_SECONDS", case["bound_seconds"])
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    _fail_lease_probes(monkeypatch, fake_git, 43, times=case["failed_lease_reads"])

    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=case.get("max_iterations", 3))),
        timeout=15,
    ))

    events = _logged_events(tmp_path)
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [e["state"] for e in unread] == case["expected_states"]
    assert unread[-1].get("outcome") == case["outcome"]
    assert _bindings(events) == [tuple(binding) for binding in case["expected_bindings"]]
    assert len({e["first_unread_at"] for e in unread}) == 1
    contract = json.loads(
        (Path(__file__).parents[2] / "conformance/event-schema.json").read_text()
    )["payload_contracts"]["wrapper.pin.unread"]
    for event in unread:
        assert set(contract["required_when_present"]) <= event.keys()
        assert event["state"] in contract["state_values"]
        assert event["read"] in contract["read_values"]
        assert event["read"] == "lease" and "no route to host" in event["reason"]
        assert event["issue"] == 43 and event["iter"] is None
        assert not {"lane_id", "contribution_id"} & event.keys()
        assert event["first_unread_at"].endswith("Z")
        assert datetime.fromisoformat(event["first_unread_at"]).utcoffset() == timedelta(0)
        assert ("outcome" in event) == (event["state"] == "ended")
        if event["state"] == "ended":
            assert event["outcome"] in contract["outcome_on_ended_only"]
    if case.get("serial_pin"):
        ends = [e for e in events if e["type"] == "wrapper.iteration.end"]
        assert len(ends) == case["expected_iterations"]
        assert [e["outcome"] for e in ends].count("pin_unread") == 1
        if case.get("priority_serial"):
            lapse = next(e for e in unread if e["state"] == "lapsed")
            priority = next(
                e for e in events if e["type"] == "wrapper.serial.requested"
                and e["issue"] == 42
            )
            assert events.index(lapse) < events.index(priority)
    elif not case.get("priority_serial"):
        assert not any(e["type"] == "wrapper.iteration.start" for e in events)
    if "lapsed" in case["expected_states"]:
        assert events.index(next(e for e in unread if e["state"] == "lapsed")) < (
            next(i for i, e in enumerate(events) if e["type"] == "wrapper.pickup.bound")
        )


def test_serial_work_waits_while_a_parallel_safe_pin_is_paced(
    tmp_path, monkeypatch
) -> None:
    """Serial-required work does not take the turn a paced Pin is waiting for (#645).

    Putting the Pin back frees its Lane, which leaves the pipeline quiescent
    until the paced retry. A serial Iteration latched in that gap would spend
    ``--issue 43 1``'s only unit before the Pin gets its Lane.
    """
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(41, labels=["ready-for-agent"]),
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.05)
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    probes = _fail_lease_probes(monkeypatch, fake_git, 43, times=2)

    asyncio.run(loop_module.run(_pinned_config(43, max_iterations=1)))

    events = _logged_events(tmp_path)
    assert probes["left"] == 0
    assert _bindings(events) == [(43, "pin")]
    assert _lane_starts(events) == [43]


def test_a_failed_worktree_add_for_a_parallel_safe_pin_keeps_its_lane(
    tmp_path, monkeypatch
) -> None:
    """A worktree that could not be cut says nothing about the Pin (#645)."""
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    real_add = fake_git.add_worktree
    failures = {"left": 1}

    def add_once_failing(path: Path, *, branch: str, base: str):
        if Path(path).name == "issue-43" and failures["left"]:
            failures["left"] -= 1
            raise git_module.GitError(["git", "worktree", "add"], 128, "disk full")
        return real_add(path, branch=branch, base=base)

    monkeypatch.setattr(fake_git, "add_worktree", add_once_failing)

    asyncio.run(loop_module.run(_pinned_config(43, max_iterations=1)))

    assert failures["left"] == 0
    assert _bindings(_logged_events(tmp_path)) == [(43, "pin")]


def test_a_failed_base_revision_read_for_a_parallel_safe_pin_keeps_its_lane(
    tmp_path, monkeypatch
) -> None:
    """A base revision that could not be read says nothing about the Pin (#645)."""
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    real_head = fake_git.head_sha
    failures = {"left": 1}

    def head_once_failing_for_a_lane() -> str:
        caller = inspect.currentframe().f_back.f_code.co_name
        if caller == "_drive_lane_lifecycle" and failures["left"]:
            failures["left"] -= 1
            raise git_module.GitError(["git", "rev-parse", "HEAD"], 128, "busy")
        return real_head()

    monkeypatch.setattr(fake_git, "head_sha", head_once_failing_for_a_lane)

    asyncio.run(loop_module.run(_pinned_config(43, max_iterations=1)))

    assert failures["left"] == 0
    assert _bindings(_logged_events(tmp_path)) == [(43, "pin")]


def test_a_failed_lease_probe_of_an_uncapped_pin_still_works_it_first(
    tmp_path, monkeypatch
) -> None:
    """With no cap the Pin binds first, and the Run works everything (#645).

    It used to refuse the Pin for the Run, work #41 and #42, and end
    ``preflight_failed`` over a Pin it never worked.
    """
    fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    _fail_lease_probes(monkeypatch, fake_git, 43, times=1)

    exit_code = asyncio.run(loop_module.run(_pinned_config(43, max_iterations=0)))

    events = _logged_events(tmp_path)
    assert _bindings(events) == [(43, "pin"), (41, "order"), (42, "order")]
    assert _lane_starts(events)[0] == 43
    assert sorted(n for (n, _c) in fake_gh.issue_close_calls) == [41, 42, 43]
    run_ends = [e["outcome"] for e in events if e["type"] == "wrapper.run.end"]
    assert "preflight_failed" not in run_ends
    assert exit_code == 0


def test_a_pin_whose_lease_probe_keeps_failing_is_retried_at_a_paced_rate(
    tmp_path, monkeypatch
) -> None:
    """A Pin re-cached after an unread failure is probed at most once per poll (#645).

    While its Lease probe keeps failing, no other candidate takes a Lane in its
    place, and no retry follows another sooner than one idle poll interval.
    """
    interval = 0.05
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", interval)
    failing = 4
    probes = _fail_lease_probes(monkeypatch, fake_git, 43, times=failing)

    asyncio.run(
        asyncio.wait_for(
            loop_module.run(_pinned_config(43, max_iterations=0)), timeout=30
        )
    )

    events = _logged_events(tmp_path)
    assert probes["left"] == 0
    # The failing probes and the one that finally answered.
    attempts = probes["at"][: failing + 1]
    gaps = [later - earlier for earlier, later in itertools.pairwise(attempts)]
    assert all(gap >= interval * 0.99 for gap in gaps), gaps
    assert len(attempts) <= (attempts[-1] - attempts[0]) / interval + 1
    assert _bindings(events)[0] == (43, "pin")
    assert _lane_starts(events)[0] == 43


def test_a_pin_another_run_holds_is_spent_on_the_lane_path(
    tmp_path, monkeypatch
) -> None:
    """A rival's live Lease is an answer about the Pin, so it spends it (#645).

    It is spent before any other Lane binds, so later walks hold no Lane for
    it, and nothing names it ``pin`` again.
    """
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    _rival_lease(fake_git, 43, repository="x/y")
    spent = _record_pin_spends(monkeypatch)

    asyncio.run(
        asyncio.wait_for(
            loop_module.run(_pinned_config(43, max_iterations=0)), timeout=30
        )
    )

    events = _logged_events(tmp_path)
    assert spent[:1] == [43]
    assert _bindings(events) == [(41, "order"), (42, "order")]
    skips = [
        e["reason"]
        for e in events
        if e["type"] == "wrapper.pickup.skipped" and e["issue"] == 43
    ]
    assert skips == ["held by another Run's live Lease"]


def test_a_pin_routing_refuses_is_spent_on_the_lane_path(
    tmp_path, monkeypatch
) -> None:
    """A ``task-type:`` label routing refuses is an answer about the Pin (#645)."""
    _wire_parallel_safe_pin(tmp_path, monkeypatch, pin_labels=["task-type:bogus"])
    spent = _record_pin_spends(monkeypatch)

    asyncio.run(
        asyncio.wait_for(
            loop_module.run(_pinned_config(43, max_iterations=0)), timeout=30
        )
    )

    events = _logged_events(tmp_path)
    assert spent[:1] == [43]
    assert _bindings(events) == [(41, "order"), (42, "order")]
    skips = [
        e["reason"]
        for e in events
        if e["type"] == "wrapper.pickup.skipped" and e["issue"] == 43
    ]
    assert len(skips) == 1 and skips[0].startswith("routing refused:")


def test_a_non_pin_whose_lease_probe_fails_is_still_refused_for_the_run(
    tmp_path, monkeypatch
) -> None:
    """Only the Pin is re-cached: any other unread Lease still passes it over (#645)."""
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    probes = _fail_lease_probes(monkeypatch, fake_git, 41, times=1)

    asyncio.run(
        asyncio.wait_for(
            loop_module.run(_pinned_config(43, max_iterations=0)), timeout=30
        )
    )

    events = _logged_events(tmp_path)
    assert probes["left"] == 0
    assert _bindings(events) == [(43, "pin"), (42, "order")]
    skips = [
        e["reason"]
        for e in events
        if e["type"] == "wrapper.pickup.skipped" and e["issue"] == 41
    ]
    assert skips == ["Lease could not be taken (remote unreadable): no route to host"]


def test_a_serial_pins_lease_outage_costs_one_unit(tmp_path, monkeypatch) -> None:
    """The Pin waits for the Lease remote on reads, not on spent Iterations (#645).

    The tracker still shows the Pin while only the Lease remote is down, so a
    wait that polled the tracker alone returned at once and each retry spent a
    unit. Three failed probes now cost one: a cap of 2 still works the Pin.
    """
    _wire_rolling_run(
        tmp_path,
        monkeypatch,
        [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    probes = _fail_lease_probes(monkeypatch, fake_git, 44, times=3)

    asyncio.run(loop_module.run(_pinned_config(44, max_iterations=2)))

    events = _logged_events(tmp_path)
    assert probes["left"] == 0
    assert _bindings(events) == [(44, "pin")]
    iterations = [e for e in events if e["type"] == "wrapper.iteration.start"]
    assert len(iterations) == 2
    assert [
        e["outcome"] for e in events if e["type"] == "wrapper.iteration.end"
    ][0] == "pin_unread"
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert unread[0]["read"] == "lease"
    assert unread[0]["reason"] == (
        "Lease could not be taken (remote unreadable): no route to host"
    )


@pytest.mark.parametrize("serial", [False, True], ids=["lane", "serial"])
def test_a_pin_whose_lease_write_fails_preserves_its_turn_and_reports_the_cause(
    tmp_path, monkeypatch, serial
) -> None:
    _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(41, labels=["ready-for-agent", "parallel-safe"]),
        _make_issue(
            43, labels=["ready-for-agent"] + ([] if serial else ["parallel-safe"]),
        ),
    ])
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    fake_git.push_ref_errors = [
        git_module.GitError(
            ["git", "push"], 1,
            "pre-push: use the approved branch namespace\n"
            "error: failed to push some refs to 'origin'\n",
        )
    ]
    probes: dict[str, Any] = {}

    def after_write() -> None:
        nonlocal probes
        probes = _fail_lease_probes(monkeypatch, fake_git, 43, times=2)

    fake_git.push_ref_interceptor = after_write

    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(43, max_iterations=2 if serial else 1)),
        timeout=15,
    ))

    events = _logged_events(tmp_path)
    assert _bindings(events) == [(43, "pin")]
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [(e["state"], e.get("outcome")) for e in unread] == [
        ("holding", None), ("ended", "bound"),
    ]
    assert {e["read"] for e in unread} == {"lease"}
    assert unread[0]["reason"] == (
        "Lease write was refused: pre-push: use the approved branch namespace"
    )
    assert len(probes["at"]) >= 3
    assert probes["left"] == 0
    if serial:
        assert [
            e["outcome"] for e in events if e["type"] == "wrapper.iteration.end"
        ][0] == "pin_unread"
        assert len([e for e in events if e["type"] == "wrapper.iteration.start"]) == 2
    log = _diag_log(tmp_path)
    assert "Lease write was refused: pre-push: use the approved branch namespace" in log
    assert "failed to push some refs" not in log
    assert "WARNING issue #43: Lease" not in log


def test_serial_readiness_retries_use_the_pool_read_without_opening_iterations(
    tmp_path, monkeypatch
) -> None:
    class Tracker(FakeGitHubClient):
        reads: list[float] = []

        def issue_view(self, number: int) -> gh_module.Issue:
            issue = super().issue_view(number)
            if number == 44:
                self.reads.append(time.monotonic())
                if 2 < len(self.reads) <= 6:
                    return dataclass_replace(issue, blocked_by=BlockedByRead.unprovable())
            return issue

    tracker = _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
        _make_issue(44, labels=["ready-for-agent"]),
    ], gh_cls=Tracker)
    interval = 0.02
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", interval)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(44, max_iterations=2)), timeout=15,
    ))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "pin")]
    assert len([e for e in events if e["type"] == "wrapper.iteration.start"]) == 2
    assert [
        e["outcome"] for e in events if e["type"] == "wrapper.iteration.end"
    ][0] == "pin_unread"
    unread = [e for e in events if e["type"] == "wrapper.pin.unread"]
    assert [(e["state"], e["read"], e.get("outcome")) for e in unread] == [
        ("holding", "readiness", None), ("ended", "readiness", "bound"),
    ]
    assert isinstance(tracker, Tracker)
    assert all(
        later - earlier >= interval * 0.99
        for earlier, later in itertools.pairwise(tracker.reads[2:7])
    )
    log = _diag_log(tmp_path)
    assert len([line for line in log.splitlines() if "Unread Pin #44" in line]) == 2
    assert "serial-required Pool read was partial" not in log


@pytest.mark.parametrize("serial", [False, True], ids=["lane", "serial"])
@pytest.mark.parametrize("pinned", [False, True], ids=["ordinary", "pin"])
def test_a_lapsed_pin_alone_follows_the_ordinary_unreadable_candidate(
    tmp_path, monkeypatch, serial, pinned
) -> None:
    class Tracker(FakeGitHubClient):
        views = 0
        retries_after_lapse = 0

        def issue_view(self, number: int) -> gh_module.Issue:
            issue = super().issue_view(number)
            self.views += 1
            if not serial and (not pinned or any(
                e["type"] == "wrapper.pin.unread" and e["state"] == "lapsed"
                for e in _logged_events(tmp_path)
            )):
                self.retries_after_lapse += 1
                if self.retries_after_lapse > 4:
                    return issue
            if self.views > (1 if pinned else 0):
                return dataclass_replace(issue, blocked_by=BlockedByRead.unprovable())
            return issue

    _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(44, labels=["ready-for-agent", *([] if serial else ["parallel-safe"])]),
    ], gh_cls=Tracker)
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(loop_module, "_PIN_UNREAD_HOLD_SECONDS", 0.03)
    rc = asyncio.run(asyncio.wait_for(
        loop_module.run(dataclass_replace(
            _pinned_config(44, max_iterations=0), issue_pin=44 if pinned else None,
        )), timeout=15,
    ))
    events = _logged_events(tmp_path)
    if not serial:
        assert rc == 0
        assert _bindings(events) == [(44, "pin" if pinned else "order")]
        assert not any(e["type"] == "wrapper.iteration.start" for e in events)
        assert [
            e["outcome"] for e in events if e["type"] == "wrapper.run.end"
        ] == ["empty_pool"]
        assert [(e["state"], e.get("outcome")) for e in events if e["type"] == "wrapper.pin.unread"] == (
            [("holding", None), ("lapsed", None), ("ended", "bound")] if pinned else []
        )
        return
    assert rc == 1
    assert _bindings(events) == []
    iteration_outcomes = [
        e["outcome"] for e in events if e["type"] == "wrapper.iteration.end"
    ]
    assert iteration_outcomes == (
        ["pin_unread", "preflight_failed"] if pinned and serial else ["preflight_failed"]
    )
    assert [
        e["outcome"] for e in events if e["type"] == "wrapper.run.end"
    ] == ["preflight_failed"]
    assert [(e["state"], e["read"]) for e in events if e["type"] == "wrapper.pin.unread"] == (
        [("holding", "readiness"), ("lapsed", "readiness")] if pinned else []
    )


@pytest.mark.parametrize("end", ["stopped", "spent"])
def test_a_serial_pin_announces_the_end_of_its_hold(tmp_path, monkeypatch, end) -> None:
    tracker = _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
        _make_issue(44, labels=["ready-for-agent"]),
    ])
    built = _capture_parallel_loops(monkeypatch)
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    real_probe = fake_git.probe_remote_ref
    attempts = 0

    def probe(remote, ref):
        nonlocal attempts
        if ref == lease_ref(44):
            attempts += 1
            if attempts == 2:
                if end == "stopped":
                    built[0].request_stop_drain()
                else:
                    tracker.seed_issue(dataclass_replace(
                        _make_issue(44, labels=["ready-for-agent"]), state="CLOSED",
                    ))
            raise git_module.GitError(["git", "ls-remote"], 128, "offline")
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_pinned_config(44, max_iterations=2)), timeout=15,
    ))
    events = _logged_events(tmp_path)
    assert [(e["state"], e.get("outcome")) for e in events if e["type"] == "wrapper.pin.unread"] == [
        ("holding", None), ("ended", end),
    ]
    assert _bindings(events) == ([] if end == "stopped" else [(42, "order")])
    if end == "stopped":
        assert [
            e["outcome"] for e in events if e["type"] == "wrapper.run.end"
        ] == ["operator_stop"]


@pytest.mark.parametrize("read", ["route_evidence", "route_capabilities", "route_selector"])
def test_serial_route_reads_wait_without_repeating_pickup_or_spending_units(
    tmp_path, monkeypatch, read
) -> None:
    _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
        _make_issue(44, labels=["ready-for-agent"]),
    ])
    interval = 0.02
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", interval)
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    real_probe = fake_git.probe_remote_ref
    pickups = 0

    def probe(remote, ref):
        nonlocal pickups
        if ref == lease_ref(44):
            pickups += 1
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe)
    attempts: list[float] = []
    probe_counts: list[int] = []
    elect = _elects_lane_model("claude-opus-5")

    def failing() -> bool:
        if pickups and len(attempts) < 4:
            attempts.append(time.monotonic())
            probe_counts.append(pickups)
            return True
        return False

    def answer(request):
        if read == "route_selector" and failing():
            raise RuntimeError("selector endpoint returned 502")
        return elect(request)

    spied = _dynamic_lane_ports(monkeypatch, answer=answer)
    real_fetch = dynamic_route._stdlib_fetch
    real_capabilities = loop_module._fetch_harness_evidence

    async def fetch(*args, **kwargs):
        if read == "route_evidence" and failing():
            raise OSError("evidence endpoint returned 502")
        return await real_fetch(*args, **kwargs)

    async def capabilities(**kwargs):
        if read == "route_capabilities" and failing():
            kwargs["warn"]("capability listing failed")
            return None
        return await real_capabilities(**kwargs)

    monkeypatch.setattr(dynamic_route, "_stdlib_fetch", fetch)
    monkeypatch.setattr(loop_module, "_fetch_harness_evidence", capabilities)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_dynamic_parallel_config(issue_pin=44, max_iterations=2)),
        timeout=15,
    ))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(44, "pin")]
    assert len([e for e in events if e["type"] == "wrapper.iteration.start"]) == 2
    assert [(e["state"], e["read"]) for e in events if e["type"] == "wrapper.pin.unread"] == [
        ("holding", read), ("ended", read),
    ]
    if read != "route_selector":
        # Failed feed/listing polls do not re-take the Pin's Lease.
        assert len(set(probe_counts[1:])) == 1
        assert len(spied["assessments"]) == 1
    else:
        assert len(spied["assessments"]) == 5
        route = next(
            e for e in events if e.get("issue") == 44
            and "selector_attempts" in e and e.get("routing_credits") == "0.25"
        )
        assert route["selector_attempts"] == 5
        assert route["routing_credits"] == "0.25"
    assert all(
        later - earlier >= interval * 0.99
        for earlier, later in itertools.pairwise(attempts)
    )


def test_a_failed_preparation_read_of_a_parallel_safe_pin_keeps_its_lane(
    tmp_path, monkeypatch
) -> None:
    """A Dynamic route preparation read of the Pin that failed keeps its Lane (#645).

    It used to refuse the Pin with ``dynamic route unavailable: current
    candidate eligibility unavailable`` and bind #41 with the only unit.
    """
    fake_gh, _fake_git = _wire_parallel_safe_pin(
        tmp_path,
        monkeypatch,
        gh_cls=_PreparationReadFailsGitHubClient,
        unreadable=43,
    )
    _no_preparation_ahead(monkeypatch)
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))

    asyncio.run(
        loop_module.run(_dynamic_parallel_config(issue_pin=43, max_iterations=1))
    )

    assert isinstance(fake_gh, _PreparationReadFailsGitHubClient)
    assert fake_gh.refusals == 1
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(43, "pin")]
    assert [(e["state"], e["read"]) for e in events if e["type"] == "wrapper.pin.unread"] == [
        ("holding", "tracker"), ("ended", "tracker"),
    ]


@pytest.mark.parametrize("read", ["route_evidence", "route_capabilities", "route_selector"])
def test_a_lane_pin_names_each_dynamic_read_that_failed(
    tmp_path, monkeypatch, read
) -> None:
    _fake_gh, fake_git = _wire_parallel_safe_pin(tmp_path, monkeypatch)
    _no_preparation_ahead(monkeypatch)
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    elect = _elects_lane_model("claude-opus-5")
    failed = False
    at_pickup = False
    real_probe = fake_git.probe_remote_ref

    def probe(remote: str, ref: str) -> str | None:
        nonlocal at_pickup
        if ref == lease_ref(43):
            at_pickup = True
        return real_probe(remote, ref)

    monkeypatch.setattr(fake_git, "probe_remote_ref", probe)

    def answer(request):
        nonlocal failed
        if read == "route_selector" and not failed:
            failed = True
            raise RuntimeError("selector endpoint returned 502")
        return elect(request)

    _dynamic_lane_ports(monkeypatch, answer=answer)
    real_fetch = dynamic_route._stdlib_fetch
    real_capabilities = loop_module._fetch_harness_evidence

    async def fetch(*args, **kwargs):
        nonlocal failed
        if read == "route_evidence" and at_pickup and not any(
            e["type"] == "wrapper.pin.unread" for e in _logged_events(tmp_path)
        ):
            failed = True
            raise OSError("evidence endpoint returned 502")
        return await real_fetch(*args, **kwargs)

    async def capabilities(**kwargs):
        nonlocal failed
        if read == "route_capabilities" and at_pickup and not any(
            e["type"] == "wrapper.pin.unread" for e in _logged_events(tmp_path)
        ):
            failed = True
            kwargs["warn"]("capability listing failed")
            return None
        return await real_capabilities(**kwargs)

    monkeypatch.setattr(dynamic_route, "_stdlib_fetch", fetch)
    monkeypatch.setattr(loop_module, "_fetch_harness_evidence", capabilities)
    asyncio.run(asyncio.wait_for(
        loop_module.run(_dynamic_parallel_config(issue_pin=43, max_iterations=1)),
        timeout=15,
    ))
    events = _logged_events(tmp_path)
    assert _bindings(events) == [(43, "pin")]
    assert [(e["state"], e["read"]) for e in events if e["type"] == "wrapper.pin.unread"] == [
        ("holding", read), ("ended", read),
    ]
    unread = next(e for e in events if e["type"] == "wrapper.pin.unread")
    assert unread["reason"] == {
        "route_evidence": "Artificial Analysis evidence retrieval failed",
        "route_capabilities": "capability listing failed",
        "route_selector": "selector endpoint returned 502",
    }[read]


@pytest.mark.parametrize("serial", [False, True], ids=["lane", "serial"])
@pytest.mark.parametrize(
    "refusal", ["quota_exhausted", "deadline_exhausted", "no_runnable_candidate"],
)
def test_a_dynamic_route_refusal_spends_an_unread_pin(
    tmp_path, monkeypatch, serial, refusal
) -> None:
    _wire_rolling_run(tmp_path, monkeypatch, [
        _make_issue(43, labels=[
            "ready-for-agent", "task-type:implementation",
            *([] if serial else ["parallel-safe"]),
        ]),
    ])
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    monkeypatch.setattr(loop_module, "_ROLLING_EMPTY_POLL_INTERVAL", 0.01)
    _fail_lease_probes(monkeypatch, fake_git, 43, times=1)
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    elect = _elects_lane_model("claude-opus-5")

    async def answer(request):
        if refusal == "deadline_exhausted":
            await asyncio.sleep(10)
        return elect(request)

    _dynamic_lane_ports(
        monkeypatch, answer=answer,
        capabilities_available=lambda: refusal != "no_runnable_candidate",
    )
    asyncio.run(asyncio.wait_for(
        loop_module.run(_dynamic_parallel_config(
            issue_pin=43, max_iterations=0,
            routing_credit_allowance=Decimal("0" if refusal == "quota_exhausted" else "10"),
            routing_deadline_seconds=1 if refusal == "deadline_exhausted" else 30,
        )),
        timeout=15,
    ))
    events = _logged_events(tmp_path)
    assert [(e["state"], e.get("outcome")) for e in events if e["type"] == "wrapper.pin.unread"] == [
        ("holding", None), ("ended", "spent"),
    ]
    assert _bindings(events) == []
    assert any(
        e["type"] == "wrapper.pickup.skipped" and e["issue"] == 43
        and refusal in e["reason"]
        for e in events
    )


def test_a_non_pin_whose_preparation_read_fails_is_still_refused_for_the_run(
    tmp_path, monkeypatch
) -> None:
    """Only the Pin is re-cached after a failed preparation read (#645)."""
    fake_gh, _fake_git = _wire_parallel_safe_pin(
        tmp_path,
        monkeypatch,
        gh_cls=_PreparationReadFailsGitHubClient,
        unreadable=41,
    )
    _no_preparation_ahead(monkeypatch)
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))

    asyncio.run(
        asyncio.wait_for(
            loop_module.run(_dynamic_parallel_config(issue_pin=43, max_iterations=0)),
            timeout=30,
        )
    )

    assert isinstance(fake_gh, _PreparationReadFailsGitHubClient)
    assert fake_gh.refusals == 1
    events = _logged_events(tmp_path)
    assert 41 not in [issue for issue, _reason in _bindings(events)]
    skips = [
        e["reason"]
        for e in events
        if e["type"] == "wrapper.pickup.skipped" and e["issue"] == 41
    ]
    assert skips == [
        "dynamic route unavailable: current candidate eligibility unavailable"
    ]


def test_each_lanes_final_dynamic_route_is_published_to_its_own_issue(
    tmp_path, monkeypatch
) -> None:
    """Rolling dispatch projects per issue, never per Run (#563, AC10).

    Both Lanes elect the same triple here, which is the case a Run-scoped
    projection would pass by accident: the delivery record is keyed on the
    issue, so each Lane's own issue gets its own comment and its own single
    owned Route label beside the labels a human put there.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))

    assert asyncio.run(loop_module.run(_dynamic_parallel_config())) == 0

    assert sorted(number for number, _body in fake_gh.route_comment_calls) == [42, 43]
    for number in (42, 43):
        labels = fake_gh.issue_labels(number)
        owned = [
            label for label in labels
            if label.startswith(("model_id:", "model_context:", "model_effort:"))
        ]
        assert owned
        assert not any(label.startswith("git-loopy-route:") for label in labels)
        assert {"ready-for-agent", "parallel-safe"} <= set(labels)
    deliveries = [
        event
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.routing.delivery"
    ]
    assert sorted(event["issue"] for event in deliveries) == [42, 43]
    assert {event["status"] for event in deliveries} == {"published"}


def test_one_lanes_refused_projection_does_not_hold_up_the_other(
    tmp_path, monkeypatch
) -> None:
    """A tracker refusal is scoped to the issue it refused (#563, AC6).

    Delivery is non-blocking, so a Lane whose comment the tracker rejected
    still runs the route already recorded for it, and the Lane beside it still
    publishes. The refusal is reported as pending — never as published.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
        route_comment_errors={43: RouteDeliveryError("HTTP 403")},
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))

    assert asyncio.run(loop_module.run(_dynamic_parallel_config())) == 0

    assert len(fake_client.created) == 2, "both recorded routes still ran"
    assert [number for number, _body in fake_gh.route_comment_calls] == [42]
    deliveries = {
        event["issue"]: event["status"]
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.routing.delivery"
    }
    assert deliveries == {42: "published", 43: "pending"}


def test_a_lane_whose_binding_cannot_be_recorded_opens_no_session(
    tmp_path, monkeypatch
) -> None:
    """Canonical local persistence precedes Lane work too (#563, AC5).

    A Lane that could not write down what it bound has no record of which pair
    its Agent would have run on, so it must not open the session and must not
    tell the tracker about a route it could not write down. The serial half of
    this rule is
    ``test_a_final_route_that_cannot_be_recorded_locally_starts_no_work``; the
    two share one ``_emit_pickup_bound``, which is the point.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    original = persist_module.EventLogWriter.write

    def refuse_the_binding(self, envelope: dict[str, Any]) -> None:
        if envelope.get("type") == "wrapper.pickup.bound":
            raise OSError("event log is unwritable")
        original(self, envelope)

    monkeypatch.setattr(persist_module.EventLogWriter, "write", refuse_the_binding)

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )
    exit_code = asyncio.run(loop_module.run(cfg))

    assert exit_code != 0
    assert fake_client.created == []
    assert fake_gh.route_comment_calls == []


# --- Dynamic routing: reuse across Runs (#565, ADR-0057) --------------------


def _rolling_dynamic_run(
    tmp_path, monkeypatch, *, setup_entrypoint=None, tracker=None, **overrides
):
    """A two-Lane rolling dynamic Run, repeatable inside one test."""
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = tracker if tracker is not None else FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=overrides.pop("issues", [
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ]),
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    on_work = overrides.pop("on_work", None)
    if on_work is not None:
        class ScriptedSession(_ParallelFakeSession):
            async def send_and_wait(self, prompt, **kwargs):
                await on_work(self, fake_gh)
                return await super().send_and_wait(prompt, **kwargs)
        fake_client._session_cls = ScriptedSession
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch,
        *overrides.pop(
            "harness",
            (("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)),
        ),
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    spied = _dynamic_lane_ports(
        monkeypatch,
        answer=overrides.pop("answer", _elects_lane_model("claude-opus-5")),
        long_context_models=overrides.pop("long_context_models", ()),
    )
    before_run = overrides.pop("before_run", None)
    if setup_entrypoint is None:
        config = _dynamic_parallel_config(**overrides)
    else:
        from git_loopy import settings
        from tests.test_routing_migration import _saved_routing_config

        config = _saved_routing_config(
            tmp_path, monkeypatch, entrypoint=setup_entrypoint,
            **{"max_iterations": 2, **overrides},
        )
        assert fake_client.create_calls == [] and spied["assessments"] == []
        path = settings.project_config_path(tmp_path)
        saved = path.read_bytes()
    if before_run is not None:
        before_run()
    exit_code = asyncio.run(loop_module.run(config))
    if setup_entrypoint is not None:
        assert path.read_bytes() == saved
    return fake_client, spied, exit_code


@pytest.mark.parametrize("entrypoint", ["init", "update"])
@pytest.mark.parametrize(
    ("run_args", "run_env", "expected"),
    [
        (["--model", "gpt-5-mini"], {}, ("gpt-5-mini", "high", "long_context")),
        (["--reasoning-effort", "low"], {}, ("gpt-5.6-terra", "low", "long_context")),
        (
            [],
            {"GIT_LOOPY_MODEL": "gpt-5-mini", "GIT_LOOPY_REASONING_EFFORT": "max"},
            ("gpt-5-mini", "max", "long_context"),
        ),
    ],
)
def test_saved_dynamic_authorization_preserves_lane_override_authority(
    tmp_path, monkeypatch, entrypoint, run_args, run_env, expected
) -> None:
    async def forbidden_evidence(*_args):
        pytest.fail("a saved-policy override must need no leaderboard access")

    def without_access():
        monkeypatch.delenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV)
        monkeypatch.setattr(dynamic_route, "_stdlib_fetch", forbidden_evidence)

    client, spied, code = _rolling_dynamic_run(
        tmp_path, monkeypatch, setup_entrypoint=entrypoint,
        run_args=[*run_args, "--context-tier", "long_context"], run_env=run_env,
        before_run=without_access,
        harness=(
            ("gpt-5-mini", ["high", "max"], True),
            ("gpt-5.6-terra", ["low", "high"], True),
        ),
    )

    assert code == 0
    assert len(client.create_calls) == 2
    assert {Path(call["working_directory"]).name for call in client.create_calls} == {
        "issue-42", "issue-43",
    }
    assert {
        (call["model"], call["reasoning_effort"], call["context_tier"])
        for call in client.create_calls
    } == {expected}
    bound = [e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pickup.bound"]
    assert len(bound) == 2
    assert {(e["model"], e["effort"], e["context_tier"]) for e in bound} == {expected}
    assert {e["routing_source"] for e in bound} == {"defaulted_explicit_override"}
    assert spied["assessments"] == [] and _lane_routing_records(tmp_path) == []


@pytest.mark.parametrize("entrypoint", ["init", "update"])
@pytest.mark.parametrize("supported", [True, False])
def test_saved_dynamic_policy_applies_context_only_control_to_lane_work(
    tmp_path, monkeypatch, entrypoint, supported
) -> None:
    client, spied, code = _rolling_dynamic_run(
        tmp_path, monkeypatch, setup_entrypoint=entrypoint,
        run_env={"GIT_LOOPY_CONTEXT_TIER": "long_context"},
        long_context_models=("gpt-5.6-terra",) if supported else (),
        answer=_elects_lane_model("gpt-5.6-terra", "long_context"),
    )

    if not supported:
        assert code != 0
        assert client.create_calls == [] and spied["assessments"] == []
        assert _lane_routing_records(tmp_path) == []
        assert not any(e["type"] == "wrapper.pickup.bound" for e in _logged_events(tmp_path))
        return
    assert code == 0
    assert len(client.create_calls) == 2
    assert {Path(call["working_directory"]).name for call in client.create_calls} == {
        "issue-42", "issue-43",
    }
    assert {
        (call["model"], call["reasoning_effort"], call["context_tier"])
        for call in client.create_calls
    } == {("gpt-5.6-terra", "high", "long_context")}
    assert len(spied["assessments"]) == 2
    for selector, request in spied["assessments"]:
        assert (selector.model, selector.reasoning_effort, selector.context_tier) == (
            "claude-opus-5", "high", "default",
        )
        assert {(c.model, c.context_tier) for c in request.candidates} == {
            ("gpt-5.6-terra", "long_context"),
        }
    bound = [e for e in _logged_events(tmp_path) if e["type"] == "wrapper.pickup.bound"]
    assert len(bound) == 2
    for record in [*bound, *_lane_routing_records(tmp_path)]:
        assert (record["model"], record["effort"], record["context_tier"]) == (
            "gpt-5.6-terra", "high", "long_context",
        )


@pytest.mark.parametrize("entrypoint", ["init", "update"])
def test_saved_context_control_refuses_a_lane_when_its_proposed_tier_is_withdrawn(
    tmp_path, monkeypatch, entrypoint
) -> None:
    assessed = False
    first_assessment = asyncio.Event()

    def serialize_withdrawal():
        fetch = loop_module._fetch_harness_evidence
        listings = 0

        async def fetch_after_withdrawal(**kwargs):
            nonlocal listings
            listings += 1
            # Preflight and the first proposal see support. Later candidates
            # must observe the withdrawal, not race the first selector call.
            if listings > 2:
                await asyncio.wait_for(first_assessment.wait(), timeout=2)
            return await fetch(**kwargs)

        monkeypatch.setattr(
            loop_module, "_fetch_harness_evidence", fetch_after_withdrawal
        )

    def answer(request):
        nonlocal assessed
        assessed = True
        first_assessment.set()
        return _elects_lane_model("claude-opus-5", "long_context")(request)

    client, spied, code = _rolling_dynamic_run(
        tmp_path, monkeypatch, setup_entrypoint=entrypoint,
        run_args=["--context-tier", "long_context"],
        long_context_models=lambda: () if assessed else ("claude-opus-5",),
        answer=answer,
        before_run=serialize_withdrawal,
    )

    assert code != 0
    assert client.create_calls == [] and _lane_routing_records(tmp_path) == []
    assert len(spied["assessments"]) == 1
    assert all(
        {c.context_tier for c in request.candidates} == {"long_context"}
        for _, request in spied["assessments"]
    )
    events = _logged_events(tmp_path)
    assert not any(e["type"] == "wrapper.pickup.bound" for e in events)
    assert {
        e["issue"]
        for e in events
        if e["type"] == "wrapper.pickup.skipped"
        and "no_runnable_candidate" in e["reason"]
    } == {42, 43}


def _lane_routing_records(tmp_path) -> list[dict[str, Any]]:
    """Every ``wrapper.routing.resolved`` record in this clone, oldest Run first."""
    logs = sorted(
        (tmp_path / ".git-loopy" / "logs").glob("*.jsonl"), key=lambda p: p.name
    )
    return [
        event
        for path in logs
        for raw in path.read_text(encoding="utf-8").splitlines()
        if (event := json.loads(raw))["type"] == "wrapper.routing.resolved"
    ]


def test_each_lane_revalidates_its_own_issues_recorded_route(
    tmp_path, monkeypatch
) -> None:
    """#565 AC1/AC3 in rolling dispatch: reuse is per issue, not per Run.

    A route is elected for *an issue*, so reuse has to be keyed the same way —
    and a rolling Run is where a shared one would show, because two Lanes read
    the history concurrently and would otherwise race for whichever record
    happened to be newest. Both Lanes revalidate, neither buys a selector call,
    and each points at the decision its own issue got.
    """
    _fake, first, first_exit = _rolling_dynamic_run(tmp_path, monkeypatch)
    assert first_exit == 0, f"the first Run failed: {first_exit}"
    assert len(first["assessments"]) == 2

    fake_client, second, second_exit = _rolling_dynamic_run(tmp_path, monkeypatch)

    assert second_exit == 0, f"the reusing Run failed: {second_exit}"
    assert second["assessments"] == [], "a Lane paid for a route it already had"
    by_dir = {
        Path(c["working_directory"]).name: c
        for c in fake_client.create_calls
        if c["working_directory"]
    }
    assert by_dir["issue-42"]["model"] == "claude-opus-5"
    assert by_dir["issue-43"]["model"] == "claude-opus-5"

    records = _lane_routing_records(tmp_path)
    elected = {r["issue"]: r for r in records if r["routing_reuse"] == "elected"}
    revalidated = {
        r["issue"]: r for r in records if r["routing_reuse"] == "revalidated"
    }
    assert set(revalidated) == {42, 43}, "a Lane was left out of the reuse"
    for issue, record in revalidated.items():
        assert record["reused_proposal_id"] == elected[issue]["proposal_id"], (
            f"Lane #{issue} revalidated against another issue's decision"
        )
        assert record["selector_attempts"] == 0


@pytest.mark.parametrize("entrypoint", ["init", "update"])
def test_saved_dynamic_policy_replays_each_lane_and_recovers_only_pending_publication(
    tmp_path, monkeypatch, entrypoint
) -> None:
    from git_loopy import settings
    from tests.test_iteration_end_to_end import _delivery_events

    tracker = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(ref, labels=[
                "ready-for-agent", "parallel-safe", "task-type:implementation",
            ])
            for ref in (42, 43)
        ],
        route_comment_errors={43: RouteDeliveryError("HTTP 429")},
    )
    first_client, first, code = _rolling_dynamic_run(
        tmp_path, monkeypatch, setup_entrypoint=entrypoint, tracker=tracker,
    )
    assert code == 0
    assert len(first["assessments"]) == len(first_client.create_calls) == 2
    assert {
        event["issue"]: event["status"] for event in _delivery_events(tmp_path)
    } == {42: "published", 43: "pending"}
    saved = settings.project_config_path(tmp_path).read_bytes()

    tracker._route_comment_errors.clear()
    for _ in range(2):
        for ref in (42, 43):
            tracker.seed_issue(dataclass_replace(tracker.issue_view(ref), state="OPEN"))
        client, replay, code = _rolling_dynamic_run(
            tmp_path, monkeypatch, setup_entrypoint="recorded", tracker=tracker,
        )
        assert code == 0
        assert replay["assessments"] == []
        assert len(replay["evidence"]) >= 2 and len(replay["capabilities"]) >= 2
        assert {
            (
                Path(call["working_directory"]).name,
                call["model"], call["reasoning_effort"], call["context_tier"],
            )
            for call in client.create_calls
        } == {
            ("issue-42", "claude-opus-5", "high", "default"),
            ("issue-43", "claude-opus-5", "high", "default"),
        }
        assert len(client.create_calls) == 2
        assert settings.project_config_path(tmp_path).read_bytes() == saved

    records = _lane_routing_records(tmp_path)
    for ref in (42, 43):
        initial, *replayed = [record for record in records if record["issue"] == ref]
        assert initial["routing_reuse"] == "elected"
        assert len(replayed) == 2
        assert all(
            record["routing_reuse"] == "revalidated"
            and record["reused_proposal_id"] == initial["proposal_id"]
            and record["selector_attempts"] == 0
            and record["routing_credits"] == "0"
            for record in replayed
        )
        owned = [
            label for label in tracker.issue_labels(ref)
            if label.startswith(("model_id:", "model_context:", "model_effort:"))
        ]
        assert owned
        assert not any(
            label.startswith("git-loopy-route:") for label in tracker.issue_labels(ref)
        )
        assert {"ready-for-agent", "parallel-safe", "task-type:implementation"} <= set(
            tracker.issue_labels(ref)
        )
    assert sorted(ref for ref, _ in tracker.route_comment_calls) == [42, 43]
    assert all(
        all(value in comment for value in ("claude-opus-5", "high", "default"))
        for _, comment in tracker.route_comment_calls
    )
    recovered = _delivery_events(tmp_path)[2:]
    assert recovered and all(event["status"] == "published" for event in recovered)


def _hold_lanes_for_preparation(client, tmp_path, ref):
    class PreparingSession(_ParallelFakeSession):
        async def send_and_wait(self, prompt, **kwargs):
            async def prepared():
                while not any(
                    event["type"] == "wrapper.routing.prepared"
                    and event["issue"] == ref
                    for event in _logged_events(tmp_path)
                ):
                    await asyncio.sleep(0)
            await asyncio.wait_for(prepared(), timeout=2)
            return await super().send_and_wait(prompt, **kwargs)
    client._session_cls = PreparingSession


@pytest.mark.parametrize("changed", [False, True])
def test_rolling_pickup_uses_current_inputs_without_waiting_for_the_tail(
    tmp_path, monkeypatch, changed
) -> None:
    tail_started = asyncio.Event()
    next_work = asyncio.Event()
    timed_out = False

    async def answer(request):
        nonlocal timed_out
        if "#45:" in request.issue:
            tail_started.set()
            try:
                await asyncio.wait_for(next_work.wait(), timeout=1)
            except TimeoutError:
                timed_out = True
                raise
        model = "gpt-5.6-terra" if "changed work" in request.issue else "claude-opus-5"
        return _elects_lane_model(model)(request)

    async def work(session, tracker):
        ref = Path(session._working_directory).name
        if ref in {"issue-42", "issue-43"}:
            await asyncio.wait_for(tail_started.wait(), timeout=2)
            if changed:
                tracker.seed_issue(dataclass_replace(
                    tracker.issue_view(44),
                    body="## What to build\nchanged work\n\n## Acceptance criteria\n- pass",
                ))
        elif ref == "issue-44":
            next_work.set()

    client, spied, exit_code = _rolling_dynamic_run(
        tmp_path, monkeypatch,
        issues=[
            _make_issue(ref, labels=["ready-for-agent", "parallel-safe"])
            for ref in (42, 43, 44, 45)
        ],
        answer=answer, on_work=work, max_iterations=3,
    )
    assert exit_code == 0
    assert next_work.is_set() and not timed_out
    calls = {
        Path(call["working_directory"]).name: call
        for call in client.create_calls if call["working_directory"]
    }
    assert set(calls) == {"issue-42", "issue-43", "issue-44"}
    assert calls["issue-44"]["model"] == (
        "gpt-5.6-terra" if changed else "claude-opus-5"
    )
    assert calls["issue-44"]["reasoning_effort"] == "high"
    assert sum("#44:" in request.issue for _, request in spied["assessments"]) == (
        2 if changed else 1
    )
    cancelled = [
        event for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.routing.prepared" and event["issue"] == 45
    ]
    assert cancelled[-1]["state"] == "unavailable"
    assert "cancelled" in cancelled[-1]["detail"]


@pytest.mark.parametrize("unreadable", [False, True])
def test_rolling_preparation_rereads_queued_readiness_without_spending(
    tmp_path, monkeypatch, unreadable
) -> None:
    tracker_ready = asyncio.Event()
    tracker = None

    async def answer(request):
        if "#44:" in request.issue:
            await tracker_ready.wait()
            assert tracker is not None
            readiness = (
                BlockedByRead.unprovable() if unreadable else BlockedByRead(
                    total_count=1,
                    nodes=(BlockerNode(ref="x/y#99", state="open"),),
                )
            )
            tracker.seed_issue(dataclass_replace(
                tracker.issue_view(45), blocked_by=readiness
            ))
        return _elects_lane_model("claude-opus-5")(request)

    async def work(_session, current_tracker):
        nonlocal tracker
        tracker = current_tracker
        tracker_ready.set()

        async def prepared():
            while not any(
                event["type"] == "wrapper.routing.prepared" and event["issue"] == 45
                for event in _logged_events(tmp_path)
            ):
                await asyncio.sleep(0)

        await asyncio.wait_for(prepared(), timeout=2)

    client, spied, exit_code = _rolling_dynamic_run(
        tmp_path, monkeypatch,
        issues=[
            _make_issue(ref, labels=["ready-for-agent", "parallel-safe"])
            for ref in (42, 43, 44, 45)
        ],
        answer=answer, on_work=work, max_iterations=2,
    )
    assert exit_code == 0
    assert len(client.create_calls) == 2
    assert all(call["model"] == "claude-opus-5" for call in client.create_calls)
    assert not any("#45:" in request.issue for _, request in spied["assessments"])
    (pending,) = [
        event for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.routing.prepared" and event["issue"] == 45
    ]
    assert pending["state"] == "unavailable"
    assert not any(
        event["type"] == "wrapper.pickup.bound" and event["issue"] == 45
        for event in _logged_events(tmp_path)
    )


@pytest.mark.parametrize("priority", [False, True])
@pytest.mark.parametrize("discovering_lane", [42, 43])
def test_serial_required_work_is_prepared_while_existing_lanes_drain(
    tmp_path, monkeypatch, priority, discovering_lane
) -> None:
    draining_lane = 43 if discovering_lane == 42 else 42
    draining_started = asyncio.Event()
    observed_during_work = []

    async def work(session, tracker):
        if _is_serial_directory(session._working_directory):
            return
        lane = Path(session._working_directory).name
        if lane == f"issue-{discovering_lane}":
            # Both Lanes must be running before Priority serial work is visible.
            await asyncio.wait_for(draining_started.wait(), timeout=2)
            tracker.seed_issue(_make_issue(
                44, labels=["ready-for-agent", *(["priority"] if priority else [])]
            ))
            return

        assert lane == f"issue-{draining_lane}"
        draining_started.set()

        async def prepared():
            while not any(
                event["type"] == "wrapper.routing.prepared" and event["issue"] == 44
                for event in _logged_events(tmp_path)
            ):
                await asyncio.sleep(0)

        await asyncio.wait_for(prepared(), timeout=2)
        observed_during_work.append(lane)

    client, spied, exit_code = _rolling_dynamic_run(
        tmp_path, monkeypatch, on_work=work, max_iterations=3,
    )
    assert exit_code == 0
    assert [_is_serial_directory(call["working_directory"]) for call in client.create_calls] == [
        False, False, True
    ]
    assert client.create_calls[-1]["model"] == "claude-opus-5"
    assert sum("#44:" in request.issue for _, request in spied["assessments"]) == 1
    assert observed_during_work == [f"issue-{draining_lane}"]
    events = _logged_events(tmp_path)
    (prepared,) = [
        event for event in events
        if event["type"] == "wrapper.routing.prepared" and event["issue"] == 44
    ]
    assert prepared["state"] == "proposed"
    draining_end = next(
        event for event in events
        if event["type"] == "wrapper.contribution.end" and event["issue"] == draining_lane
    )
    serial_bound = next(
        event for event in events
        if event["type"] == "wrapper.pickup.bound" and event["issue"] == 44
    )
    assert events.index(prepared) < events.index(draining_end) < events.index(serial_bound)


def test_priority_serial_discovery_interrupts_speculative_lane_preparation(
    tmp_path, monkeypatch
) -> None:
    tail_started = asyncio.Event()
    tail_cancelled = asyncio.Event()
    serial_started = asyncio.Event()

    async def answer(request):
        if "#45:" in request.issue:
            tail_started.set()
            try:
                await asyncio.wait_for(serial_started.wait(), timeout=2)
            except asyncio.CancelledError:
                tail_cancelled.set()
                raise
        return _elects_lane_model("claude-opus-5")(request)

    async def work(session, tracker):
        if _is_serial_directory(session._working_directory):
            serial_started.set()
        elif Path(session._working_directory).name == "issue-42":
            await asyncio.wait_for(tail_started.wait(), timeout=2)
            tracker.seed_issue(_make_issue(44, labels=["ready-for-agent", "priority"]))
        else:
            await asyncio.wait_for(tail_cancelled.wait(), timeout=2)

    client, spied, exit_code = _rolling_dynamic_run(
        tmp_path, monkeypatch,
        issues=[
            _make_issue(ref, labels=["ready-for-agent", "parallel-safe"])
            for ref in (42, 43, 45)
        ],
        answer=answer, on_work=work, max_iterations=3,
    )
    assert exit_code == 0
    assert tail_cancelled.is_set() and serial_started.is_set()
    assert [_is_serial_directory(call["working_directory"]) for call in client.create_calls] == [
        False, False, True,
    ]
    assert sum("#44:" in request.issue for _, request in spied["assessments"]) == 1
    events = _logged_events(tmp_path)
    latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
    grant = next(e for e in events if e["type"] == "wrapper.iteration.start")
    assert latch["issue"] == 44
    assert all(
        events.index(e) < events.index(grant)
        for e in events if e["type"] == "wrapper.contribution.end"
    )


def test_a_rolling_run_prepares_the_candidates_no_lane_has_taken(
    tmp_path, monkeypatch
) -> None:
    """AC1 in **Rolling** dispatch: the cache behind the Lanes is prepared too.

    Two Lane slots and three **Parallel-safe** candidates, so exactly one stays
    in the **Pool** while the other two are worked. It is prepared beside them,
    which is the whole point: its **Pickup** arrives when a slot frees and
    finds an assessment already made.

    The Lanes are what must not change. Preparation reserves nothing and
    reorders nothing, so both open sessions on the elected route exactly as
    they did before this slice existed.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(number, labels=["ready-for-agent", "parallel-safe"])
            for number in (42, 43, 44)
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))
    _hold_lanes_for_preparation(fake_client, tmp_path, 44)

    assert asyncio.run(loop_module.run(_dynamic_parallel_config())) == 0

    prepared = [
        event
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.routing.prepared"
    ]
    assert prepared, "the candidate behind the Lanes was never prepared"
    assert {event["issue"] for event in prepared} <= {42, 43, 44}
    assert {event["state"] for event in prepared} == {"proposed"}
    worked = {
        event["issue"]
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.routing.resolved"
    }
    assert {event["issue"] for event in prepared}.isdisjoint(worked), (
        "a candidate a Lane was working was prepared beside it"
    )


def test_preparation_reserves_nothing_and_opens_no_session(
    tmp_path, monkeypatch
) -> None:
    """AC7 and AC4: a proposal is not a **Lease** and not evidence of work.

    The sharpest way a preparation desk could go wrong in **Rolling** dispatch
    is to behave like a second dispatcher — taking a candidate out of the Pool,
    claiming a Lane slot, or making the Run look busier than it is. Here the
    prepared candidate must still be worked by an ordinary Lane, and the
    session count must equal the number of issues rather than the number of
    proposals.
    """
    fake_git = _wire_repo(tmp_path)
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="x", name="y", default_branch="main"),
        issues=[
            _make_issue(number, labels=["ready-for-agent", "parallel-safe"])
            for number in (42, 43, 44)
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git, scripted_events=[_usage_event("gpt-5-mini")]
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())
    _script_harness(
        monkeypatch, ("claude-opus-5", ["high"], True), ("gpt-5.6-terra", ["high"], True)
    )
    monkeypatch.setenv(dynamic_route.ARTIFICIAL_ANALYSIS_API_KEY_ENV, "aa-token")
    _dynamic_lane_ports(monkeypatch, answer=_elects_lane_model("claude-opus-5"))
    _hold_lanes_for_preparation(fake_client, tmp_path, 44)

    assert asyncio.run(loop_module.run(_dynamic_parallel_config())) == 0

    events = _logged_events(tmp_path)
    prepared = [e for e in events if e["type"] == "wrapper.routing.prepared"]
    resolved = [e for e in events if e["type"] == "wrapper.routing.resolved"]
    assert prepared, "nothing was prepared, so nothing is being asserted"
    # `max_iterations=2` caps the Run at two sessions. A proposal is not one.
    assert len(fake_client.create_calls) == len(resolved) == 2, (
        f"{len(fake_client.create_calls)} sessions for {len(resolved)} routes "
        f"and {len(prepared)} proposals"
    )
    assert all(event["proposal_id"] for event in prepared), prepared
    # A proposal names no binding: the Pickup's record is the only one that
    # reports a **Routing source**.
    assert all("routing_source" not in event for event in prepared), prepared


def test_a_real_run_takes_and_gives_back_the_lease_on_the_issue_it_works(
    tmp_path, monkeypatch
) -> None:
    """Activation (#390, ADR-0033): the Lease is reached by a Run, not a fixture.

    A serial **Iteration** against a clone whose ``origin`` names a GitHub
    repository must take that issue's Lease ref before the session starts and
    delete it when the Iteration ends. Asserted at the compare-and-swap seam,
    because the ref is gone again by the time the Run finishes — a Lease that
    were never taken and one released correctly both leave no ref behind.
    """
    fake_git = _wire_repo(tmp_path)
    fake_git.remote_urls = {"origin": "git@github.com:bradcstevens/git-loopy.git"}
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(owner="bradcstevens", name="git-loopy",
                            default_branch="main"),
        issues=[_make_issue(42, labels=["ready-for-agent"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
            serial_closes=True,
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 0

    swaps = [call for call in fake_git.push_ref_calls if call[1] == lease_ref(42)]
    assert [(remote, sha is not None, expected) for remote, _, sha, expected in swaps] == [
        ("origin", True, None),
        ("origin", False, swaps[0][2]),
    ]
    assert fake_git.probe_remote_ref("origin", lease_ref(42)) is None


def _lease_swaps(fake_git: FakeGitClient, issue: int) -> list[tuple[str, str | None, str | None]]:
    """Every compare-and-swap this Run attempted on ``issue``'s **Lease** ref.

    Asserted at the swap rather than on the surviving ref, because a Lease
    correctly released and one never taken at all both leave nothing behind.
    """
    return [
        (remote, sha, expected)
        for remote, ref, sha, expected in fake_git.push_ref_calls
        if ref == lease_ref(issue)
    ]


def test_a_lane_takes_and_gives_back_the_lease_on_the_issue_it_works(
    tmp_path, monkeypatch
) -> None:
    """Lane **Pickup** takes a Lease, exactly as a serial one does (#390, ADR-0033).

    Parallel mode is the mode that most needs cross-Run exclusivity — it is the
    one that works several issues at once — and until now a **Lane** took no
    Lease at all, so every ``parallel-safe`` issue was worked unguarded while
    the serial path was protected.
    """
    fake_git = _wire_repo(tmp_path)
    fake_git.remote_urls = {"origin": "git@github.com:bradcstevens/git-loopy.git"}
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(
            owner="bradcstevens", name="git-loopy", default_branch="main"
        ),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    monkeypatch.setattr(
        loop_module,
        "_make_client",
        lambda: _ParallelFakeClient(
            fake_git=fake_git,
            scripted_events=[_usage_event("claude-opus-4.8-max")],
        ),
    )
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    assert asyncio.run(loop_module.run(cfg)) == 0

    swaps = _lease_swaps(fake_git, 42)
    assert [(remote, sha is not None, expected) for remote, sha, expected in swaps] == [
        ("origin", True, None),
        ("origin", False, swaps[0][1]),
    ], swaps
    assert fake_git.probe_remote_ref("origin", lease_ref(42)) is None


def _rival_lease(
    fake_git: FakeGitClient,
    issue: int,
    *,
    run_id: str = "01M316V0C65NX886W39WH0J2RQ",
    age_seconds: int = 0,
    repository: str = "bradcstevens/git-loopy",
) -> str:
    """Stage another Run's **Lease** on ``issue`` and return its ref SHA.

    Writes the remote directly, bypassing the compare-and-swap, so a test can
    put a rival in possession without pretending to be that rival.
    """
    now = int(time.time())
    return fake_git.seed_remote_ref(
        "origin",
        lease_ref(issue),
        json.dumps(
            {
                "run_id": run_id,
                "issue": issue,
                "repository": repository,
                "claimed_at": now - age_seconds,
                "heartbeat_at": now - age_seconds,
                "ttl_seconds": 300,
                "host": "rival-host",
                "pid": 4321,
            }
        ),
    )


def test_a_lane_whose_issue_another_run_holds_opens_no_session(
    tmp_path, monkeypatch
) -> None:
    """The loser of a Lane race costs nothing (#390, ADR-0033 §2.3).

    Exclusivity is only worth having if it is cheap to lose: the Lease is taken
    before the worktree is cut and before the **Agent** is asked for anything,
    so a contended candidate is passed over having spent one round trip. A
    Lease another Run holds live is the mechanism working, not a conflict
    (§8.2), so the Run carries on rather than failing.

    "Cheap" includes writing nothing on the issue. The Lease is taken *before*
    ``_classify_at_pickup``, which applies ``task-type:`` and ``vX.Y.Z``
    labels and buys a classifier session to decide them — irreversible tracker
    writes onto an issue that belongs, right now, to somebody else.
    """
    fake_git = _wire_repo(tmp_path)
    fake_git.remote_urls = {"origin": "git@github.com:bradcstevens/git-loopy.git"}
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    _rival_lease(fake_git, 42)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(
            owner="bradcstevens", name="git-loopy", default_branch="main"
        ),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    assert fake_client.created == []
    assert _lane_worktree_adds(fake_git) == []
    assert fake_gh.issue_close_calls == []
    # Nothing was written on the rival's issue -- no classifier label, no
    # comment. The Lease is taken before classification for exactly this.
    assert fake_gh.route_label_calls == []
    assert fake_gh.issue_comment_calls == []
    # The rival's ref is untouched: refused, never stolen, never deleted.
    assert fake_git.probe_remote_ref("origin", lease_ref(42)) is not None
    skips = [
        event
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.pickup.skipped" and event.get("issue") == 42
    ]
    assert [event["reason"] for event in skips] == [
        "held by another Run's live Lease"
    ], skips


class _StealingClient(_ParallelFakeClient):
    """A client that lets a rival steal the Lane's **Lease** during its session.

    The steal is staged the moment the **Agent** session opens — after the
    Lane took its Lease and before it has written anything — which is exactly
    the window §4.4's fence exists for.
    """

    def __init__(self, *, steal_issue: int, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._steal_issue = steal_issue
        self.stolen_sha: str | None = None

    async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
        session = await super().create_session(**kwargs)
        if self.stolen_sha is None:
            self.stolen_sha = _rival_lease(self._fake_git, self._steal_issue)
        return session


def test_a_lane_whose_lease_was_stolen_publishes_nothing_and_closes_nothing(
    tmp_path, monkeypatch
) -> None:
    """**The fence**, on the Lane path (#390, ADR-0033 §4.4).

    A false steal must cost duplicated *effort* and never corrupted *state*,
    and that holds only if every write is individually gated on a fresh read.
    For a Lane the loudest write is its publication onto base: that is the
    moment its commits become the Run's trunk, and the very next serial
    **Iteration**'s auto-push sends them to the remote under a *different*
    issue's fence. An unfenced Lane publication would launder a lost Lease's
    work onto the remote through a fence that never asked about it.

    Asserted on the absence of calls, which is the only way to assert a write
    did not happen.
    """
    fake_git = _wire_repo(tmp_path)
    fake_git.remote_urls = {"origin": "git@github.com:bradcstevens/git-loopy.git"}
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    base_before = fake_git.head_sha()

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(
            owner="bradcstevens", name="git-loopy", default_branch="main"
        ),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _StealingClient(
        steal_issue=42,
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    # The Lane ran — this is a fence test, not a Pickup test.
    assert len(fake_client.created) == 1
    # ...and then wrote nothing at all over the Lease it no longer held.
    assert fake_gh.issue_close_calls == []
    assert fake_gh.issue_comment_calls == []
    assert fake_git.head_sha() == base_before
    events = _logged_events(tmp_path)
    assert [e for e in events if e["type"] == "wrapper.issue.closed"] == []
    # The thief's ref is left exactly as the thief wrote it: a Lease this Run
    # no longer owns is never deleted, or it would free an issue another Run
    # is now working (§5.4).
    assert fake_git.probe_remote_ref("origin", lease_ref(42)) == fake_client.stolen_sha


def test_each_lane_holds_its_own_lease_and_one_contention_frees_no_other(
    tmp_path, monkeypatch
) -> None:
    """Leases are per **Lane**, never per Run (#390, ADR-0033 §3.5).

    The property Parallel mode turns on: a Run works several issues at once,
    so a Lease it holds has to name one issue rather than the Run. A rival
    holding one candidate must pass over exactly that candidate — the sibling
    Lane keeps its own Lease, works, lands and gives its own back, and nothing
    about the contended issue reaches it.
    """
    fake_git = _wire_repo(tmp_path)
    fake_git.remote_urls = {"origin": "git@github.com:bradcstevens/git-loopy.git"}
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)
    rival_sha = _rival_lease(fake_git, 42)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(
            owner="bradcstevens", name="git-loopy", default_branch="main"
        ),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=2,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    asyncio.run(loop_module.run(cfg))

    # #43 was taken and released on its own ref; #42 was never swapped at all.
    swaps_43 = _lease_swaps(fake_git, 43)
    assert [(sha is not None, expected) for _remote, sha, expected in swaps_43] == [
        (True, None),
        (False, swaps_43[0][1]),
    ], swaps_43
    assert _lease_swaps(fake_git, 42) == []
    assert fake_git.probe_remote_ref("origin", lease_ref(42)) == rival_sha
    assert fake_git.probe_remote_ref("origin", lease_ref(43)) is None

    # The sibling Lane did its whole job; the contended one never started.
    assert [n for (n, _c) in fake_gh.issue_close_calls] == [43]
    assert [add[1].rsplit("/", 1)[-1] for add in _lane_worktree_adds(fake_git)] == [
        "issue-43"
    ]


@pytest.mark.parametrize("serial", [False, True], ids=["lane", "serial"])
@pytest.mark.parametrize("other_failure", [None, "read", "readiness"])
def test_unbound_run_groups_lease_writes_without_losing_other_unresolved_candidates(
    tmp_path, monkeypatch, serial, other_failure
) -> None:
    labels = ["ready-for-agent"] + ([] if serial else ["parallel-safe"])
    issues = [_make_issue(ref, labels=labels) for ref in (43, 44)]
    if other_failure:
        issues.insert(0, _make_issue(
            42, labels=labels,
            blocked_by=BlockedByRead.unprovable() if other_failure == "readiness" else None,
        ))
    _wire_rolling_run(tmp_path, monkeypatch, issues)
    fake_git = loop_module._make_git_client()
    fake_git.remote_urls = {"origin": "git@github.com:x/y.git"}
    if other_failure == "read":
        _fail_lease_probes(monkeypatch, fake_git, 42, times=1)
    fake_git.push_ref_errors = [
        git_module.GitError(
            ["git", "push"], 1,
            "pre-push: use the approved branch namespace\n"
            "error: failed to push some refs to 'origin'\n",
        )
        for _ in range(2)
    ]

    exit_code = asyncio.run(asyncio.wait_for(loop_module.run(RunConfig(
        model="claude-opus-4.8-max", issue_source="github",
        max_iterations=5, verbosity=0, render_reasoning=False,
    )), timeout=15))

    events = _logged_events(tmp_path)
    assert _bindings(events) == []
    assert _lane_starts(events) == []
    assert [e["outcome"] for e in events if e["type"] == "wrapper.run.end"] == [
        "preflight_failed",
    ]
    assert exit_code == loop_module.exit_code_for("preflight_failed")
    assert len(fake_git.push_ref_calls) == 2
    log = _diag_log(tmp_path)
    errors = [line for line in log.splitlines() if " ERROR " in line]
    assert len(errors) == 1
    [error] = errors
    assert "Lease write was refused (#43, #44; example cause: " in error
    assert error.count("pre-push: use the approved branch namespace") == 1
    assert "core.hooksPath" in error
    assert "failed to push some refs" not in log
    if other_failure == "read":
        assert "Lease read failed (remote unreadable) (#42; example cause: " in error
        assert "no route to host" in error
    elif other_failure == "readiness":
        assert "Readiness could not be read (#42; readiness_unprovable)" in error
    else:
        assert "gh auth status" not in error
    if other_failure:
        assert "gh auth status" in error
        assert "network path" in error
        assert "blockers" in error
    skips = [e for e in events if e["type"] == "wrapper.pickup.skipped"]
    for ref in (43, 44):
        assert [e["reason"] for e in skips if e["issue"] == ref] == [
            "Lease write was refused: pre-push: use the approved branch namespace",
        ]


@pytest.mark.parametrize("phase", ["read", "write"])
def test_a_lane_whose_lease_take_is_unavailable_passes_over_and_ends(
    tmp_path, monkeypatch, phase
) -> None:
    """An unreadable Lease remote denies a Lane candidate, once (#390, §8.3).

    A read that did not happen is never absence — absence admits a claim, so
    inferring it would hand one issue to two Runs — and **Pickup** is
    unattended, so a candidate it cannot take it passes over rather than
    failing the Run.

    Passing it over has to refuse its *candidacy* for the rest of this Run,
    which is the Rolling half of the decision and the reason this test exists.
    A bare reservation release consumes no ``max_iterations`` unit, so the
    scheduler would refill from the same ordered pool and the Run would spin
    on the unreadable remote forever. The bound is what makes the refusal
    safe; the diagnostic is what keeps it honest.

    And a bounded refusal must not then *misreport* itself. A candidate left
    behind by a failed read is unknown, not refused, so the Run ends
    ``preflight_failed`` — what the serial path returns for the identical
    fault — and never ``all_skipped``, which would assert a claim about the
    work that no read established.
    """
    fake_git = _wire_repo(tmp_path)
    fake_git.remote_urls = {"origin": "git@github.com:bradcstevens/git-loopy.git"}
    probes: list[tuple[str, str]] = []

    def unreadable(remote: str, ref: str) -> str | None:
        probes.append((remote, ref))
        raise git_module.GitError(["git", "ls-remote", remote, ref], 128, "no route")

    if phase == "read":
        monkeypatch.setattr(fake_git, "probe_remote_ref", unreadable)
        expected_reason = "Lease could not be taken (remote unreadable): no route"
    else:
        fake_git.push_ref_errors = [
            git_module.GitError(
                ["git", "push"], 1,
                "pre-push: use the approved branch namespace\n"
                "error: failed to push some refs to 'origin'\n",
            )
        ]
        expected_reason = "Lease write was refused: pre-push: use the approved branch namespace"
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(
            owner="bradcstevens", name="git-loopy", default_branch="main"
        ),
        issues=[_make_issue(42, labels=["ready-for-agent", "parallel-safe"])],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)
    fake_client = _ParallelFakeClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(loop_module, "_make_gate_runner", lambda **_kwargs: FakeGateRunner())

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=1,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    exit_code = asyncio.run(asyncio.wait_for(loop_module.run(cfg), timeout=30))

    assert fake_client.created == []
    assert _lane_worktree_adds(fake_git) == []
    events = _logged_events(tmp_path)
    # An unread Lease is unknown, not refused: the Run must not claim it could
    # take no work from this Pool on the strength of a read that failed.
    # Asserted on the outcome rather than the exit code, which cannot tell
    # `preflight_failed` from `all_skipped` -- both are 1.
    run_ends = [event for event in events if event["type"] == "wrapper.run.end"]
    assert [event["outcome"] for event in run_ends] == ["preflight_failed"], run_ends
    assert all("refusals" not in event for event in run_ends)  # #643
    assert exit_code == loop_module.exit_code_for("preflight_failed"), exit_code
    lease_probes = [probe for probe in probes if probe[1] == lease_ref(42)]
    if phase == "read":
        assert len(lease_probes) == 1, lease_probes
    else:
        assert len(fake_git.push_ref_calls) == 1
    skips = [
        event
        for event in _logged_events(tmp_path)
        if event["type"] == "wrapper.pickup.skipped" and event.get("issue") == 42
    ]
    assert [event["reason"] for event in skips] == [expected_reason], skips
    warnings = [line for line in _diag_log(tmp_path).splitlines() if " WARNING " in line]
    assert any(expected_reason in line for line in warnings)
    error = next(line for line in _diag_log(tmp_path).splitlines() if " ERROR " in line)
    if phase == "write":
        assert "Lease write was refused" in error
        assert "pre-push: use the approved branch namespace" in error
        assert "core.hooksPath" in error
        assert "could not be read" not in error
        assert "gh auth status" not in error
    else:
        assert "remote unreadable" in error
        assert "no route" in error


@pytest.mark.parametrize("priority_arrives", [False, True])
def test_a_parked_contribution_keeps_its_lease_until_it_is_integrated(
    tmp_path, monkeypatch, priority_arrives
) -> None:
    """A Lease outlives the Lane task when the contribution does (ADR-0033 §5.1).

    §3.9 frees a Lane the instant its contribution is **admitted**, and §4.1
    caps the **Integration backlog** at two. A contribution that finishes its
    session against a full backlog therefore *parks*: its Lane lifecycle task
    returns, and the contribution is integrated later from inside whichever
    other contribution's ``finalize()`` drains the FIFO.

    So "the Lane task returned" is not "the issue is done with", and releasing
    the Lease there would be wrong twice over. It would free the issue for a
    rival Run while this Run still intends to publish and close it — the very
    collision this design exists to prevent — and it would then trip this
    Run's *own* fence, so the parked contribution could never land.

    The timeline is forced rather than raced: #42's stage gates red once and
    its recovery session is held, so #42 stays admitted and holds Integration.
    #44 takes #42's freed Lane and is released first, filling the backlog to
    its high-water. Only then is #43 released, so its ``finish_work`` is the
    one that finds H full and parks.
    """
    fake_git = _wire_repo(tmp_path)
    fake_git.remote_urls = {"origin": "git@github.com:bradcstevens/git-loopy.git"}
    monkeypatch.setattr(loop_module, "_make_git_client", lambda: fake_git)

    fake_gh = FakeGitHubClient(
        repo=gh_module.Repo(
            owner="bradcstevens", name="git-loopy", default_branch="main"
        ),
        issues=[
            _make_issue(42, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(43, labels=["ready-for-agent", "parallel-safe"]),
            _make_issue(44, labels=["ready-for-agent", "parallel-safe"]),
        ],
    )
    monkeypatch.setattr(loop_module, "_make_github_client", lambda: fake_gh)

    hold_43 = asyncio.Event()
    hold_44 = asyncio.Event()
    hold_resolution = asyncio.Event()
    resolution_started = asyncio.Event()
    admitted_44 = asyncio.Event()
    parked_43 = asyncio.Event()

    real_finish_work = rolling_scheduler.RollingScheduler.finish_work

    def spy_finish_work(self, contribution, **kwargs: Any) -> str:
        disposition = real_finish_work(self, contribution, **kwargs)
        if contribution.ref == 44 and disposition == rolling_scheduler.ADMITTED:
            admitted_44.set()
        if contribution.ref == 43 and disposition == rolling_scheduler.PARKED:
            parked_43.set()
        return disposition

    monkeypatch.setattr(
        rolling_scheduler.RollingScheduler, "finish_work", spy_finish_work
    )

    class _GatedClient(_TimelineFakeClient):
        async def create_session(self, **kwargs: Any) -> _ParallelFakeSession:
            session = await super().create_session(**kwargs)
            working_directory = str(kwargs.get("working_directory") or "")
            if working_directory.endswith("issue-43"):
                gate_on, announce = hold_43, None
            elif working_directory.endswith("issue-44"):
                gate_on, announce = hold_44, None
            elif "/integrate/" in working_directory:
                gate_on, announce = hold_resolution, resolution_started
            else:
                return session
            real_send_and_wait = session.send_and_wait

            async def gated_send_and_wait(
                prompt: str, *, timeout: float = 60.0, **extra: Any
            ) -> SessionEvent | None:
                if announce is not None:
                    announce.set()
                await gate_on.wait()
                if priority_arrives and working_directory.endswith("issue-44"):
                    fake_gh.seed_issue(_make_issue(
                        45, labels=["ready-for-agent", "priority"]
                    ))
                    fake_gh.seed_issue(_make_issue(
                        46, labels=["ready-for-agent", "parallel-safe"]
                    ))
                return await real_send_and_wait(prompt, timeout=timeout, **extra)

            session.send_and_wait = gated_send_and_wait  # type: ignore[method-assign]
            return session

    fake_client = _GatedClient(
        fake_git=fake_git,
        scripted_events=[_usage_event("claude-opus-4.8-max")],
        serial_closes=True,
    )
    monkeypatch.setattr(loop_module, "_make_client", lambda: fake_client)
    monkeypatch.setattr(
        loop_module,
        "_make_gate_runner",
        lambda **_kwargs: FakeGateRunner(by_issue={42: [False]}),
    )

    cfg = RunConfig(
        model="claude-opus-4.8-max",
        issue_source="github",
        max_iterations=0,
        max_nmt_strikes=3,
        verbosity=0,
        render_reasoning=False,
    )

    async def scenario() -> int:
        run_task = asyncio.create_task(loop_module.run(cfg))
        await asyncio.wait_for(resolution_started.wait(), timeout=5)
        hold_44.set()
        await asyncio.wait_for(admitted_44.wait(), timeout=5)
        hold_43.set()
        await asyncio.wait_for(parked_43.wait(), timeout=5)
        hold_resolution.set()
        return await asyncio.wait_for(run_task, timeout=15)

    exit_code = asyncio.run(scenario())

    assert exit_code == 0, f"expected exit 0, got {exit_code}"
    # The load-bearing assertion: the parked contribution still landed. With
    # its Lease released when its Lane task returned, its own fence would have
    # denied the publication and #43 would never have closed.
    assert fake_gh.issue_view(43).state == "CLOSED"
    assert fake_gh.issue_view(42).state == "CLOSED"
    assert fake_gh.issue_view(44).state == "CLOSED"
    # And the Lease was still given back once the contribution was done.
    assert _lease_swaps(fake_git, 43), "#43 never took a Lease"
    assert fake_git.probe_remote_ref("origin", lease_ref(43)) is None
    if priority_arrives:
        events = _logged_events(tmp_path)
        latch = next(e for e in events if e["type"] == "wrapper.serial.requested")
        assert latch["issue"] == 45
        grant = next(e for e in events if e["type"] == "wrapper.iteration.start")
        for issue in (42, 43, 44):
            end = next(
                e for e in events
                if e["type"] == "wrapper.contribution.end" and e["issue"] == issue
            )
            assert events.index(end) < events.index(grant)
            assert end["reason"] == "published"
        assert any(
            e["type"] == "wrapper.integration.parked" and e["issue"] == 43
            for e in events
        )
        assert any(e["type"] == "wrapper.integration.recovery_started" for e in events)
        assert events.index(latch) < events.index(grant)
        serial_end = next(e for e in events if e["type"] == "wrapper.iteration.end")
        next_lane = next(
            e for e in events
            if e["type"] == "wrapper.contribution.start" and e["issue"] == 46
        )
        assert events.index(serial_end) < events.index(next_lane)
        assert (45, "priority") in _bindings(events)
        (serial_wd, live), = [
            (wd, live) for wd, live in fake_client.live_worktrees if _is_serial_directory(wd)
        ]
        assert live == (serial_wd,)
        assert sorted(n for n, _comment in fake_gh.issue_close_calls) == [42, 43, 44, 45, 46]
