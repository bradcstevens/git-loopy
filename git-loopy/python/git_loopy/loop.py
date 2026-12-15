"""``git_loopy.loop`` — async iteration driver for the AFK runner.

This is the orchestrator that ties every previously-merged module
together into a working ``git-loopy`` invocation. It owns:

* The long-running :class:`copilot.CopilotClient` (one per ``git-loopy``
  invocation; reused across iterations).
* The per-run :class:`~git_loopy.persist.WritersBundle`
  (:class:`~git_loopy.persist.EventLogWriter`,
  :class:`~git_loopy.persist.RunSummaryWriter`, and the diagnostics
  logger).
* The per-run :class:`~git_loopy.ui.RunSummary` and
  :class:`~git_loopy.ui.Renderer`.
* The per-issue :class:`~git_loopy.attempt_lifecycle.AttemptLedger`, which
  holds each issue's **Strikes** (ADR-0070).
* The :class:`~git_loopy.sources.IssueSource` — the per-invocation
  backend that discovers AFK-ready work and applies the
  source-specific completion backstop. Constructed from
  :attr:`RunConfig.issue_source` via the module-level
  :func:`_make_issue_source` factory so the loop body is unaware
  whether it is feeding off GitHub issues or local-markdown PRDs.

The per-iteration :class:`~git_loopy.session.IterationSession` is opened
inside :func:`run` once per iteration.

Per-iteration sequence:

1. Cap check on ``max_iterations``.
2. Collect AFK-ready pool via :meth:`IssueSource.collect_afk_ready`.
3. Clean-exit on empty pool.
4. Build prompt: ``"Previous commits: <last5> Issues: <blocks> " + prompt_md``
   where each ``<block>`` is the source-rendered
   :attr:`AfkReadyItem.rendered_block`.
5. Capture ``pre_sha`` *immediately* before invoking the SDK — so a slow
   ``gh issue_view`` call before this point cannot affect the
   ``commits_between(pre_sha, head)`` accounting after.
6. Create and prepare a fresh **Issue clone** on the Iteration's Reserved
   branch, with or without a Sandbox. Open
   :class:`~git_loopy.session.IterationSession` in that clone and
   ``await session.send_and_wait(prompt, timeout=long)``.
7. Read the clone's agent commits from ``pre_sha`` through its current head,
   before making any runner Checkpoint.
8. **Runner Checkpoint** (ADR-0004) and publication via
   :meth:`_Loop._finish_serial_clone`: Checkpoint dirty or untracked work in
   the clone, import it, then merge onto base when publication is allowed.
   Never Checkpoint the operator's checkout. The Checkpoint emits
   ``wrapper.checkpoint.recorded`` but is excluded from both the agent-commit
   tally and the progress predicate. Failed publication preserves the branch
   and contributes no commits to the Iteration's accounting.
9. **Publication and closure** (#918). The Orchestrator alone publishes and
   closes: it re-reads the issue, merges the clone's head onto base, pushes,
   and only then closes the issue and emits ``wrapper.issue.closed``. A merge
   or push that cannot land publishes and closes nothing and emits
   ``wrapper.issue.close_failed`` (stage ``publication``). The source's
   ``handle_completions`` now reports PR advances only; the PRDs backend
   returns an empty list (the agent owns ``git mv ... prds/<feat>/done/``).
10. Emit one ``wrapper.commit.recorded`` per published agent commit so the
    renderer increments the Iteration's commit count.
11. **Auto-push** (ADR-0004) via :meth:`_maybe_push`: whenever the iteration
    published new commits — agent commits (step 7) and/or the Checkpoint from
    step 8 — the current branch is pushed to its upstream
    (``wrapper.push.recorded`` on success) so the work reaches the remote.
    Non-fatal: a missing remote/upstream, an auth failure, or a
    non-fast-forward warns and the loop carries on, so a local-only repo
    completes normally.
12. **Strike accounting** (ADR-0070): a **Strike** is charged to the issue a
    session worked, once per **Session outcome**, at
    :meth:`_Loop._observe_session_ending` (the one seam a serial Iteration and
    a **Lane** share). An issue that has taken ``max_nmt_strikes`` of them is
    skipped for the rest of the Run; the Run itself never stops on Strikes.
    An Iteration that advanced its issue charges nothing unless its session
    timed out or crashed, which progress never launders, and nothing is ever
    refunded. Checkpoints and pushes are still
    *not* progress, which is what the §6 predicate reports on the Summary row.
13. Emit ``wrapper.iteration.end`` (renderer closes snapshot panel) and
    persist :class:`~git_loopy.persist.IterationCounters` from the
    closed snapshot.

Design notes:

* **Source-agnostic loop body.** The loop holds one
  :class:`IssueSource` and dispatches the three Protocol methods
  through it. Issue #11 lifts the PRDs backend; #10 introduced the
  GitHub backend. Adding a new backend (e.g. a remote API) means
  adding one ``IssueSource`` impl and one factory branch — the
  iteration body never changes.
* **Inter-module fan-out via the shared ``EventEmitter``.** Every
  wrapper-level event (``wrapper.run.start``, ``wrapper.iteration.start``,
  etc.) goes through :meth:`_emit`, a one-line delegator onto the shared
  :class:`~git_loopy.emit.EventEmitter` (issue #45). The emitter:
  1. Constructs an envelope via :func:`git_loopy.events.make_event`.
  2. Scrubs it **once**, then writes that scrubbed dict as the JSONL line via
     the event log writer — always-on and independent of which sinks are
     registered.
  3. Hands the *same scrubbed* dict to the :class:`~git_loopy.sinks.SinkFanout`,
     which dispatches to every registered sink (issue #22) — so the sinks
     receive an already-scrubbed envelope (the sink contract), closing the
     pre-#45 scrub gap. For the non-interactive path the sole sink is the
     line-printer :class:`~git_loopy.ui.renderer.Renderer`, which drives the
     Rich terminal output and RunSummary accumulator updates; the same fan-out
     is handed to each :class:`~git_loopy.session.IterationSession` so SDK
     events and streaming deltas flow through the identical seam.
* **SDK + source failure containment.** ``send_and_wait`` failures are
  caught and treated as no-progress. Per-issue ``gh.issue_close`` failures are
  logged via the diagnostics logger inside the source impl and the
  loop continues — losing one closure is preferable to skipping the
  rest of the iteration's bookkeeping.
* **One ``CopilotClient`` per invocation.** Constructed lazily inside
  :func:`run` via the module-level :func:`_make_client` factory (which
  tests monkeypatch). Disconnected via ``await client.stop()`` in a
  ``finally`` block so even an early-loop crash releases the SDK's
  subprocess.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import sys
import time
from time import monotonic as _membership_clock
from time import monotonic as _pin_unread_clock
from dataclasses import dataclass, replace as dataclass_replace
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import (
    cast,
    Any,
    Awaitable,
    Callable,
    Coroutine,
    Iterable,
    Mapping,
    Protocol,
    Sequence,
)

from copilot import CopilotClient
from rich.console import Console

from git_loopy import events as events_module
from git_loopy import contribution_materialization as materialization_module
from git_loopy import execution_host as execution_host_module
from git_loopy import gate as gate_module
from git_loopy import gh as gh_module
from git_loopy import git as git_module
from git_loopy import github_actions_host as actions_host_module
from git_loopy import rolling_pressure
from git_loopy import rolling_scheduler
from git_loopy import sources as sources_module
from git_loopy import session_outcome as session_outcome_module
from git_loopy.account_control import (
    AccountClient, AccountControl, account_interruption, account_refusal,
    session_error_for_control,
)
from git_loopy import sweep as sweep_module
from git_loopy.publication import PendingPublication, PublicationError, PublicationJournal
from git_loopy.staircase import PriceStaircase, StaircaseRefusal
from git_loopy import rollup as rollup_module
from git_loopy import worktree as worktree_module
from git_loopy.active_issue import ActiveIssueBinding
from git_loopy.issue_order import LABEL_PRIORITY
from git_loopy.attempt_evidence import AttemptEvidenceLedger
from git_loopy.attempt_lifecycle import AttemptLedger
from git_loopy.config import (
    RoutingResolution,
    RoutingSource,
    RunConfig,
    TaskTypeError,
    resolve_iteration_model,
    static_route_applies,
)
from git_loopy.copilot_client import make_copilot_client
from git_loopy.dynamic_route import (
    routing_provenance_payload,
    ArtificialAnalysisSource,
    DynamicRouteDecision,
    DynamicRoutePrerequisites,
    DynamicRouter,
    ReusableRoute,
    FreshEvidence,
    FreshHarnessCapabilities,
    RoutingAdmissionLedger,
    RoutingCallCancelled,
    RoutingProposal,
    RoutingRequest,
    RoutingUnavailable,
    RoutingUnavailableReason,
    SelectorCallResult,
    refresh_harness_evidence as _fetch_harness_evidence,
    SupportingEvidence,
    SupportingEvidenceSource,
    SupportingEvidenceStatus,
)
from git_loopy.swe_bench import SWE_BENCH_VERIFIED_URL, SWEbenchVerifiedSource
from git_loopy.emit import EventEmitter
from git_loopy.live_read import SharedLiveRead
from git_loopy.gate import FeedbackLoop, parse_feedback_loops
from git_loopy.measured_routing import (
    MeasuredRouting,
    load_measured_routing,
    measured_routing_path,
)
from git_loopy.routing_input import build_routing_request
from git_loopy.host_capability import (
    HostCapabilityReport,
    observe_executing_host_capabilities,
    remote_static_execution,
)
from git_loopy.run_routing_preflight import (
    RunRoutingPreflight,
    resolve_run_routing_preflight,
    routing_choice_refusal,
)
from git_loopy.route_publication import (
    RouteDeliveryResult,
    RouteDeliveryStatus,
    RoutePublicationStore,
    RoutePublisher,
)
from git_loopy.route_reuse import ReusableRouteHistory, read_reusable_routes
from git_loopy.route_preparation import (
    PreparationOutcome,
    PreparedRoute,
    RoutePreparation,
)
from git_loopy.selector_session import RoutingCostMeter, SessionRouteSelector
from git_loopy.escalation import EscalationLedger
from git_loopy.persist import (
    IterationCounters,
    WritersBundle,
    create_writers,
)
from git_loopy.denomination import (
    BilledCreditsDenomination,
    CostDenomination,
)
from git_loopy.prompt import PromptMetadataError, load_prompt
from git_loopy.readiness import (
    POOL_CLASS_UNRESOLVED,
    POOL_CLASS_WAITING,
    decide_readiness,
)
from git_loopy.rate_card import RateCard
from git_loopy.release_version import (
    RELEASE_VERSION_PATHS,
    ReleaseLine,
    ReleaseLineAlreadyReportedError,
    ReleaseNotesWrite,
    ReleaseVersionError,
    advance_release_line,
    is_prerelease,
    read_release_version,
    read_runtime_release_version,
    release_line_commit_subject,
    release_line_from_version,
    resolve_bump_class,
    restore_repository_release_notes,
    write_repository_release_notes,
    write_repository_release_version,
)
from git_loopy.run_control import RunControlArtifact
from git_loopy import stop_request
from git_loopy.run_environment_preflight import resolve_run_environment_preflight
from git_loopy.run_sandbox import RunResidenceName, resolve_run_sandbox, sandbox_state
from git_loopy.static_route import (
    HarnessCapabilities,
    RoutePolicy,
    refresh_harness_capabilities,
)
from git_loopy.skill_install import (
    SkillInstallError,
    describe_refresh,
    installed_catalog_dir,
    refresh_installed_catalog,
)
from git_loopy.rolling_pool import RollingPool, is_parallel_safe
from git_loopy.rollup import IterationRollupAccumulator
from git_loopy.run_readback import run_start_payload
from git_loopy.host_yield import host_yield_disclosure
from git_loopy.host_sleep import IdleSleepAssertion, SuspensionClock
from git_loopy.run_start_disclosures import run_start_disclosures
from git_loopy.issue_pin import (
    PIN_READ_BOUND,
    PIN_READ_REFUSED,
    PIN_READ_UNREAD,
    pin_live_after,
)
from git_loopy.serial_pickup import (
    AdmissionRefusal,
    SerialPickup,
    pick_serial,
    reason_for,
    unresolved_pickup_detail,
)
from git_loopy.session import IterationSession, SandboxError, SandboxPolicy
from git_loopy.sinks import EventSink, SinkFanout
from git_loopy.sources import (
    AfkReadyItem,
    Completion,
    GitHubIssueSource,
    IssueSource,
    LABEL_PARALLEL_SAFE,
    PICKUP_UNAVAILABLE,
    PICKUP_VALIDATED,
    PoolCandidate,
    PoolCollection,
    PrdsIssueSource,
    RollingIssueSource,
    confirms_empty_pool,
    is_lane_candidate,
    unbound_pool_outcome,
)
from git_loopy.skill_catalog import discover_skill_catalog as _discover_skill_catalog
from git_loopy.skill_exposure import SkillExposureError
from git_loopy.skill_policy import SkillPolicyResolutionError
from git_loopy.agent_profiles import execution_profile_key
from git_loopy.skill_run_preflight import (
    RunSkillPreflight,
    resolve_run_skill_preflight,
)
from git_loopy.bump_class_pickup import PickupBumpClassifier
from git_loopy.lease_lifecycle import LeaseLifecycle, build_lease_lifecycle
from git_loopy.bump_class_session import SessionBumpClassProposer
from git_loopy.task_type_classifier import ClassifierPair
from git_loopy.task_type_pickup import (
    PickupClassifier,
    resolve_pickup_classifier_pair,
)
from git_loopy.task_type_session import SessionTaskTypeProposer
from git_loopy.task_type_writer import TaskTypeLabelClient
from git_loopy.telemetry import otel as telemetry
from git_loopy.ui import Renderer, RunSummary, get_console
from git_loopy.wrapper import (
    CHECKPOINT_COMMENT_MARKER,
    checkpoint_message,
    is_checkpoint_message,
    did_iteration_make_progress,
    exit_code_for,
    extract_close_refs,
    filter_to_pool,
)

__all__ = ["run"]


def _build_telemetry_config() -> dict[str, Any] | None:
    """Construct the SDK telemetry config used by :func:`_make_client`.

    Factored out so the OTel telemetry seam is the **single switch** —
    the loop body and the production :func:`_make_client` do not contain
    ``if otel_enabled`` branches. When OTel is disabled,
    :func:`telemetry.build_sdk_telemetry_config` returns ``None`` and
    the SDK skips its telemetry env-var setup; when enabled, the SDK
    sets ``COPILOT_OTEL_ENABLED=true`` and forwards ``OTLP_ENDPOINT``
    when present.

    Returns:
        A :class:`~copilot.client.TelemetryConfig`-shaped dict (or
        ``None`` when OTel is disabled) passed verbatim to the
        ``telemetry`` keyword of :class:`copilot.CopilotClient`. All
        other client knobs (``connection``, ``log_level``, etc.) are
        left at SDK defaults; operators who need custom values can set
        the SDK's documented env vars (e.g. ``COPILOT_CLI_PATH``) — the
        SDK reads them during subprocess setup.
    """
    return telemetry.build_sdk_telemetry_config()


def read_repository_release_line(
    repo_root: Path, git: git_module.GitClient
) -> tuple[str, ReleaseLine]:
    """Return the repository's last stable Release version and its current line.

    A prerelease line's own target is where the ratchet has already reached, so
    the stable base it ratchets *from* is the newest published stable Release.
    """
    current_version = read_release_version(repo_root / "VERSION")
    last_stable = git.latest_release_version() if is_prerelease(current_version) else None
    return release_line_from_version(current_version, last_stable_version=last_stable)


def _make_client() -> CopilotClient:
    """Construct the per-invocation :class:`CopilotClient`.

    Factored to its own module-level function so tests can monkeypatch
    it (``monkeypatch.setattr("git_loopy.loop._make_client", ...)``) to
    return a fake. Production callers get the SDK's default
    construction with the telemetry config produced by
    :func:`_build_telemetry_config` — which is ``None`` (a no-op) when
    OTel is disabled.
    """
    return make_copilot_client(telemetry_config=_build_telemetry_config())


def _make_git_client() -> git_module.SubprocessGitClient:
    """Construct the per-invocation root-bound git client.

    Factored to its own module-level function — mirroring :func:`_make_client`
    — so tests can monkeypatch it
    (``monkeypatch.setattr("git_loopy.loop._make_git_client", ...)``) to inject
    a single fake object (``tests.fakes.FakeGitClient``) instead of
    monkeypatching a dozen ``git.*`` free functions. Production callers get a
    :class:`~git_loopy.git.SubprocessGitClient` discovered from the process cwd:
    it resolves the repository root once (``git rev-parse --show-toplevel``) and
    binds every subsequent git call to it.

    Returns the concrete :class:`~git_loopy.git.SubprocessGitClient` rather than
    the :class:`~git_loopy.git.GitClient` protocol so :func:`run` can read
    ``.root`` (a construction detail, not part of the injected seam) for the
    writers/prompt/source setup before injecting the client into :class:`_Loop`.

    Raises:
        git.GitError: If ``git`` is not on PATH or the cwd is not inside a git
            repository. :func:`run` catches this and exits 1 cleanly.
    """
    return git_module.SubprocessGitClient.discover()


def _make_github_client() -> gh_module.SubprocessGitHubClient:
    """Construct the per-invocation GitHub client.

    Factored to its own module-level function — mirroring :func:`_make_git_client`
    — so tests can monkeypatch it
    (``monkeypatch.setattr("git_loopy.loop._make_github_client", ...)``) to inject
    a single fake object (``tests.fakes.FakeGitHubClient``) instead of
    monkeypatching a handful of ``gh.*`` free functions. Production callers get a
    :class:`~git_loopy.gh.SubprocessGitHubClient`.

    Unlike :func:`_make_git_client` there is **no cwd binding** — ``gh`` runs in
    the process cwd — so the client is stateless and takes no construction
    arguments. Only the ``github`` :class:`IssueSource` backend needs it; the
    ``prds`` backend has no GitHub dependency.
    """
    return gh_module.SubprocessGitHubClient()


def _make_execution_host(
    placement: str,
    *,
    send_timeout_seconds: float,
    wrap_up_lead_seconds: float | None = None,
    gate_timeout_seconds: float | None = None,
) -> execution_host_module.ExecutionHost | None:
    """Construct the **Execution host** the operator named, or ``None`` for local.

    ``None`` is the local placement, and it means "let each Lane build its own
    :class:`~git_loopy.execution_host.LocalExecutionHost` bound to its own
    worktree" — a local host is per-contribution by construction, so there is
    nothing Run-scoped to build here.

    A non-local placement is built once, at preflight, precisely so it fails
    *there*: a host that cannot name the account's concurrency ceiling, or
    cannot resolve the repository it dispatches into, must refuse the Run
    rather than discover it at the first reservation, by which point Lanes are
    already open and the failure looks like a contribution's rather than the
    environment's.

    Raises:
        ValueError: the placement is undeclared, or its host cannot be built.
        github_actions_host.ActionsError: the Actions repository could not be
            resolved by the authenticated CLI.
    """
    if placement == execution_host_module.LOCAL_EXECUTION_HOST_PLACEMENT:
        return None
    if placement == actions_host_module.GITHUB_ACTIONS_PLACEMENT:
        client = actions_host_module.SubprocessActionsClient.discover()
        actions_host_module.assert_workflow_installed(client)
        return actions_host_module.GitHubActionsExecutionHost(
            client=client,
            capacity=actions_host_module.github_actions_capacity(),
            workflow_ref=actions_host_module.workflow_ref(client),
            send_timeout_seconds=send_timeout_seconds,
            wrap_up_lead_seconds=wrap_up_lead_seconds,
            gate_timeout_seconds=gate_timeout_seconds,
        )
    raise ValueError(f"no adapter exists for execution host {placement!r}")


def _make_label_client() -> gh_module.SubprocessLabelClient:
    """Construct the per-invocation **Label vocabulary** reader for Run preflight.

    Its own factory for the reason :func:`_make_task_type_label_client` has one:
    the loop reads issues through the GitHub client, and every Pool-collecting
    fake in the suite is asserted against exactly that seam. Preflight needs to
    read the repository's labels as well, and widening the issue-reading seam to
    carry it would make every such fake answer for a question it has nothing to
    do with. Monkeypatchable on the same terms as its neighbours.
    """
    return gh_module.SubprocessLabelClient()


def _make_task_type_label_client() -> gh_module.SubprocessTaskTypeLabelClient:
    """Construct the per-invocation **Task-type classifier** label writer (#409).

    Its own factory rather than a reuse of :func:`_make_github_client`, for the
    reason :class:`~git_loopy.gh.SubprocessTaskTypeLabelClient` exists at all:
    the loop *reads* issues through the GitHub client, and every Pool-collecting
    fake in the suite is asserted against that seam. Widening it would make an
    irreversible tracker write a requirement of reading one. Monkeypatchable on
    the same terms as its neighbours, so a test that drives a whole **Run** can
    watch the one write the classifier makes without a tracker.
    """
    return gh_module.SubprocessTaskTypeLabelClient()


def _make_gate_runner(
    *,
    timeout_seconds: float | None = None,
    diagnostics: logging.Logger | None = None,
) -> gate_module.AgentsMdGateRunner:
    """Construct the per-invocation runner-side Integration gate (#60, ADR-0009).

    Factored to its own module-level function — mirroring :func:`_make_git_client`
    / :func:`_make_github_client` — so the Parallel-mode orchestrator (#61,
    now Rolling-dispatch #219/ADR-0020) and Integration slices (#62/#63)
    inject it, and their tests monkeypatch it
    (``monkeypatch.setattr("git_loopy.loop._make_gate_runner", ...)``) to a scripted
    ``tests.fakes.FakeGateRunner``. Production callers get a
    :class:`~git_loopy.gate.AgentsMdGateRunner`, which runs a worktree's ``AGENTS.md``
    feedback loops as the load-bearing Integration gate.

    **Unused by the serial path.** Integration only exists in Parallel mode; the
    serial loop never gates from the runner side (the agent runs the loops inside its
    own session), so :func:`run` does not call this factory. It ships now purely as
    the injectable seam the parallel slices consume.

    A Run supplies its resolved Config bound and Run log. Standalone callers
    retain the environment/default resolution.
    """
    return gate_module.AgentsMdGateRunner(
        timeout_seconds=(
            gate_module.resolve_gate_timeout_seconds(os.environ)
            if timeout_seconds is None else timeout_seconds
        ),
        diagnostics=diagnostics,
    )


def _make_worktree_setup() -> worktree_module.WorktreeSetup:
    """Construct the per-Lane environment setup seam (#65, ADR-0093).

    Factored to its own module-level function — mirroring :func:`_make_gate_runner`
    — so the Parallel-mode orchestrator (#61, now Rolling-dispatch #219/ADR-0020)
    injects it and tests monkeypatch it
    (``monkeypatch.setattr("git_loopy.loop._make_worktree_setup", ...)``) to a
    scripted fake. Production callers get a
    :class:`~git_loopy.worktree.CommandWorktreeSetup` bound to the
    ``GIT_LOOPY_WORKTREE_SETUP`` command when one is set (env-only, like
    :attr:`~git_loopy.config.RunConfig.send_timeout_seconds`'s
    ``GIT_LOOPY_SEND_TIMEOUT_SECONDS``); when it is
    unset or blank the adapter falls back to
    :func:`~git_loopy.worktree.detect_setup_command`'s best-effort auto-detect.

    Every Issue clone needs its environment prepared, including serial
    Iterations with the Sandbox off. ``_ParallelLoop`` shares this setup with
    its embedded serial driver.
    """
    raw = os.environ.get("GIT_LOOPY_WORKTREE_SETUP")
    command = raw.strip() if raw else None
    return worktree_module.CommandWorktreeSetup(command=command or None)


def _make_pressure_monitor(
    *,
    lane_cap: int,
    diag: logging.Logger,
    credit_spent: Callable[[], float | None],
    rate_limits: Callable[[], int | None],
    host_setup_pressure: Callable[[], float | None] = lambda: None,
) -> rolling_pressure.PressureMonitor:
    """Construct the bounded adaptive Lane-concurrency seam (#219 §6, #309).

    Factored to its own module-level function — mirroring
    :func:`_make_gate_runner` / :func:`_make_worktree_setup` — so tests
    monkeypatch it
    (``monkeypatch.setattr("git_loopy.loop._make_pressure_monitor", ...)``) and
    drive the reaction table with an injected clock and scripted telemetry
    instead of real time and a live API, which #219 §6 requires.

    Production wires the three injected halves the PRD names: pressure budgets
    from the operator's environment, the process run queue for host/setup
    pressure, this Run's own priced Consumption for AI-credit burn, and the
    ``gh`` seam's count of the reads GitHub throttled for the 429 **Pressure
    signal**.
    """
    budgets = rolling_pressure.PressureBudgets.from_env(os.environ)
    return rolling_pressure.PressureMonitor.for_run(
        budgets=budgets,
        lane_cap=lane_cap,
        telemetry=rolling_pressure.RunPressureTelemetry(
            budgets=budgets,
            credit_spent=credit_spent,
            rate_limits=rate_limits,
            host_setup_pressure=host_setup_pressure,
        ),
        clock=time.monotonic,
        diag=diag,
    )


def _execution_host_capacity(
    host: execution_host_module.ExecutionHost | None,
) -> int:
    """Return the finite positive capacity the bound Execution host declared."""
    capacity = (
        execution_host_module.local_execution_host_capacity()
        if host is None
        else host.capacity
    )
    if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
        raise ValueError(
            "execution host capacity must be a finite positive integer"
        )
    return capacity


def _make_lease_lifecycle(
    config: RunConfig,
    git: git_module.GitClient,
    *,
    run_id: str,
    diag: logging.Logger,
    residence: RunResidenceName = "local",
) -> LeaseLifecycle | None:
    """Construct this Run's **Lease** lifecycle, or ``None`` when it holds none.

    Dispatches on :attr:`RunConfig.issue_source` before anything else, because
    the ``prds`` backend's issues are files in this worktree: there is no
    shared remote ref two Runs could contend on, so there is no Lease to take.
    A ``github`` Run delegates to
    :func:`~git_loopy.lease_lifecycle.build_lease_lifecycle`, which answers
    ``None`` for a clone whose remote names no repository.

    ``None`` never fails the Run — it restores exactly the pre-ADR-0033
    behaviour of one Run, unguarded — but it is always accompanied by a
    diagnostic, because a Run that has quietly stopped guarding its issues is
    indistinguishable from one that is guarding them.

    Factored to module scope alongside :func:`_make_issue_source` for the same
    reason: the composition :func:`run` performs is then a decision a test can
    reach without standing up a whole Run.
    """
    if config.issue_source != "github":
        return None
    try:
        suspension_clock = SuspensionClock.for_local_macos(
            local=residence == "local" and config.execution_host == "local",
        )
    except OSError as exc:
        diag.warning("Run suspension diagnostics unavailable: %s", exc)
        suspension_clock = None
    return build_lease_lifecycle(
        git,
        run_id=run_id,
        env=os.environ,
        warn=lambda message: diag.warning("%s", message),
        suspension_clock=suspension_clock,
    )


def _make_issue_source(
    config: RunConfig,
    repo_root: Path,
    diag: logging.Logger,
    *,
    include_prs: bool = False,
    github_client: gh_module.GitHubClient | None = None,
) -> IssueSource:
    """Construct the per-invocation :class:`IssueSource`.

    Dispatches on :attr:`RunConfig.issue_source`. Factored to module
    scope so tests can monkeypatch it for end-to-end fakes. Returns a
    :class:`GitHubIssueSource` for ``"github"`` and a
    :class:`PrdsIssueSource` for ``"prds"``.

    Args:
        config: The frozen run configuration.
        repo_root: The resolved repository root (used by the PRDs backend).
        diag: Diagnostics logger handed to the source.
        include_prs: Whether the GitHub backend should also collect
            ``ready-for-agent`` PRs (see :func:`_resolve_include_prs`). The
            PRDs backend ignores it — local-markdown has no PRs.

    Raises:
        ValueError: If ``config.issue_source`` is neither known value.
            Should not happen in practice — :class:`RunConfig` rejects
            unknown values at construction time — but defence-in-depth
            in case the config grows new variants without a matching
            branch here.
    """
    if config.issue_source == "github":
        return GitHubIssueSource(
            diag,
            gh=github_client if github_client is not None else _make_github_client(),
            include_prs=include_prs,
            pin=config.issue_pin,
        )
    if config.issue_source == "prds":
        return PrdsIssueSource(repo_root, diag)
    raise ValueError(
        f"unknown issue_source {config.issue_source!r}; expected "
        f"'github' or 'prds'"
    )


def _repository_visibility(source: IssueSource) -> str | None:
    """Read the visibility already captured by a source's successful preflight."""
    if isinstance(source, sources_module.RepositoryVisibilityReporting):
        return source.repository_visibility
    return None


def _publishing_from_ci(env: Mapping[str, str]) -> bool:
    """Whether this GitHub Actions deployment uses its non-triggering job identity."""
    return env.get("GITHUB_ACTIONS", "").lower() == "true"


# Matches the PR-surface flag ``/setup-git-loopy-skills`` writes into
# ``docs/agents/issue-tracker.md`` — e.g. ``**PRs as a request surface: yes.**``.
_RE_PR_SURFACE: re.Pattern[str] = re.compile(
    r"PRs as a request surface:\s*(yes|no)", re.IGNORECASE
)


def _resolve_include_prs(config: RunConfig, repo_root: Path) -> bool:
    """Resolve whether ``ready-for-agent`` PRs join the AFK-ready pool.

    Precedence:

    1. :attr:`RunConfig.include_prs` when not ``None`` — the ``INCLUDE_PRS``
       env override resolved by the CLI.
    2. Otherwise auto-detect from ``docs/agents/issue-tracker.md``: PRs are
       included only when it carries ``PRs as a request surface: yes`` (the
       exact flag ``/setup-git-loopy-skills`` writes and ``/triage`` reads).
    3. ``False`` when the file is missing or the flag is absent / ``no`` — so
       PR support stays off unless a repo has explicitly opted in.

    Only ``issue_source == "github"`` can collect PRs; for ``"prds"`` the
    flag is meaningless (the factory hands it a PRDs source that ignores it).
    """
    if config.include_prs is not None:
        return config.include_prs
    tracker = repo_root / "docs" / "agents" / "issue-tracker.md"
    try:
        text = tracker.read_text(encoding="utf-8")
    except OSError:
        return False
    match = _RE_PR_SURFACE.search(text)
    if match is None:
        return False
    return match.group(1).lower() == "yes"


def _packaged_prompt_path() -> Path:
    """Resolve the packaged default ``PROMPT.md`` to a real filesystem path.

    The wheel ships a default prompt as package data so a bare run in a repo
    with no ``git-loopy/`` folder still has a working prompt — the "run from
    anywhere" story (ADR-0006).
    """
    return Path(str(files("git_loopy") / "PROMPT.md"))


def _installed_skills_path() -> Path:
    """Resolve the Skill catalog installed in the global config scope (ADR-0025)."""
    return installed_catalog_dir(os.environ)


def _read_prompt(repo_root: Path, env: Mapping[str, str]) -> str:
    """Load the runner's prompt, resolving **project > global > packaged** (ADR-0006).

    Resolution order (first hit wins):

    1. **project** — ``<repo>/git-loopy/prompt.md`` then ``<repo>/git-loopy/PROMPT.md``.
       The kit ships the uppercase variant; the lowercase probe keeps
       case-sensitive filesystems (most Linux setups) working while
       case-insensitive ones (HFS+/APFS on macOS) accept either.
    2. **global** — :func:`git_loopy.settings.global_prompt_path` (i.e.
       ``$XDG_CONFIG_HOME/git-loopy/PROMPT.md``, else
       ``$HOME/.config/git-loopy/PROMPT.md``).
    3. **packaged** — the default ``PROMPT.md`` shipped inside the wheel, so a
       fresh install runs anywhere with zero setup.

    ``env`` is injected (rather than read from ``os.environ`` here) so the
    resolver is fully unit-testable against tmp directories. Only raises
    :exc:`FileNotFoundError` if even the packaged default is absent — a
    defensive last resort, since the wheel always ships it.
    """
    return load_prompt(repo_root, env)


def _format_recent_commits(commits: Iterable[git_module.Commit]) -> str:
    """Render the last-5-commits block fed into the prompt prefix.

    One line per commit: sha, date, then the message body terminated by
    ``---``.
    """
    parts: list[str] = []
    for c in commits:
        parts.append(f"{c.sha}\n{c.date}\n{c.message}---")
    if not parts:
        return "No commits found"
    return "\n".join(parts)


def _issue_clone_path(
    common_git_dir: Path, run_id: str, issue_number: int | str
) -> Path:
    """Issue clone keyed by Run, setup attempt and issue (ADR-0093).

    Outside the source checkout and shared git directory; Integration alone
    continues using private worktrees. The Reserved branch decides ownership.
    """
    return git_module.issue_clone_root(common_git_dir) / run_id / f"issue-{issue_number}"


_AUTO_RESOLUTION_MAX_ATTEMPTS = 3
"""K — the bound on auto-resolution attempts before serial fallback (#63)."""


_AUTO_RESOLUTION_FALLBACK_COMMENT = (
    "Automated Integration could not land this issue's parallel Lane after "
    f"{_AUTO_RESOLUTION_MAX_ATTEMPTS} auto-resolution attempts (merge conflict "
    "or feedback-loop failure). Base stayed green; falling back to a serial "
    "Iteration and keeping the Lane branch as a breadcrumb. -- git-loopy"
)
"""The single automated breadcrumb left on an issue that fell back to serial."""

_LEASE_HELD_ELSEWHERE = "held by another Run's live Lease"
"""**Pickup** skip reason: a rival Run answered, and its answer was no."""

def _integration_worktree_path(
    common_git_dir: Path, run_id: str, issue_number: int | str
) -> Path:
    """Compute a private **Integration stage** worktree path (#307, ADR-0020).

    *Every* Lane contribution is merged and gated in
    ``<common-git-dir>/git-loopy/<run_id>/integrate/issue-<N>`` before anything
    reaches base. Unlike the sibling Issue clones, stages remain inside the
    source's git directory in an ``integrate/`` subgroup. The leaf stays
    ``issue-<N>`` (matching
    :func:`_issue_clone_path`) so the workspace still addresses exactly one
    issue. Bounded auto-resolution for a red / conflicting contribution reuses
    the stage that contribution was already staged in, so recovery costs no
    extra workspace.

    ``run_id`` is the Lane's workspace namespace, so a retry Lane passes
    ``<run_id>/attempt-<A>`` and its stage nests beneath that.
    """
    return (
        common_git_dir / "git-loopy" / run_id / "integrate" / f"issue-{issue_number}"
    )


@dataclass(frozen=True)
class _LaneSessionSignals:
    """The half of a Lane's ending only its session can see (#403, #405).

    A Lane's ending needs two facts and they are known in two places: how the
    wait on the session came back, and whether the Lane's branch ended up
    carrying anything. This carries the first back to the caller that learns the
    second, so neither has to guess the other.

    The stream's two detections ride here for the same reason: a filtered call
    and a declared end of work are both observed inside the session and mean
    nothing until the branch has been accounted.
    """

    termination: session_outcome_module.SessionTermination
    error: session_outcome_module.SessionError | None
    content_filtered: bool = False
    no_more_tasks: bool = False


def _report_session_outcome(
    diag: logging.Logger,
    *,
    ref: int | str,
    record: session_outcome_module.SessionOutcomeRecord,
) -> None:
    """Say one **Session outcome** once, in the operator's diagnostics.

    A session that advanced its issue reached no ending and says nothing here:
    its productivity is already the Run's own report, and a second line about it
    would be noise on the common good path. What does print is the ending
    together with the **Session error** identity behind it, which is precisely
    what the three flattened warnings this replaced could not say — they knew a
    session had produced nothing and never knew the account had been refused.
    """
    if record.outcome is None and not account_interruption(record.error):
        return
    error = record.error
    detail = ""
    if error is not None:
        where = error.origin
        if error.status_code is not None:
            where = f"{where} {error.status_code}"
        detail = (
            f"; {error.kind.value} ({where}): "
            f"{error.message or error.error_type or 'no detail reported'}"
        )
    diag.warning(
        "session for #%s ended %s [termination=%s]%s",
        ref,
        record.outcome.value if record.outcome is not None else "preserved_progress",
        record.termination.value,
        detail,
    )


def _terminal_reason_for(
    outcome: execution_host_module.ContributionFailure,
) -> str:
    """Map an **Execution host**'s terminal failure onto a published reason.

    The host reports *why it refused*; the Run decides what that means on the
    wire (ADR-0050). The three-class failure vocabulary is not published yet —
    #453 owns widening ``wrapper.contribution.end``'s ``reason`` — so a
    failure lands on one of the terminal reasons the wire already carries.

    The distinction that must survive is ``checkpoint_failed``: a contribution
    whose work could not be *captured* is not a contribution whose branch
    simply carried nothing, ``docs/wrapper-contract.md`` requires readers to
    tell them apart, and it is the one refusal every placement can report.
    Everything else is a branch with nothing to integrate.
    """
    if outcome.reason == execution_host_module.REASON_CHECKPOINT_FAILED:
        return rolling_scheduler.REASON_CHECKPOINT_FAILED
    return rolling_scheduler.REASON_UNCHANGED_BRANCH


class _EventObserver(Protocol):
    """Anything that folds raw Events into its own accounting."""

    def observe(self, event: Mapping[str, Any]) -> object:
        """Fold one raw, unscrubbed Event."""
        ...


@dataclass(frozen=True)
class _ChainedObserver:
    """Fan one raw Event out to several accumulators, in order.

    An :class:`~git_loopy.session.IterationSession` takes a single observer,
    and two different questions now need the same stream: the per-**Iteration**
    rollup that builds the Summary, and the Run-scoped Consumption meter
    AI-credit pressure is measured against (#309). Composing beats widening the
    session's seam to a list, which every other caller would then have to
    satisfy.
    """

    observers: tuple[_EventObserver, ...]

    def observe(self, event: Mapping[str, Any]) -> None:
        for observer in self.observers:
            observer.observe(event)


class _HarnessCapacityObserver:
    """Apply one work session's verified window to that assignment's label.

    The number is the harness ``token_limit`` for the assignment this session
    started under. Usage, remaining tokens, the compaction ceiling, and a
    later roster are not capacity. A superseded assignment is not updated,
    even when the model id matches. A tracker failure must not escape into
    session dispatch.
    """

    def __init__(
        self,
        publisher: RoutePublisher,
        *,
        issue: int,
        model: str | None,
        effort: str | None,
        context_tier: str,
        assignment_identity: str,
        on_result: Callable[[RouteDeliveryResult], None],
        warn: Callable[[str], None],
    ) -> None:
        self._publisher = publisher
        self._issue = issue
        self._model = model
        self._effort = effort
        self._context_tier = context_tier
        self._assignment_identity = assignment_identity
        self._on_result = on_result
        self._warn = warn
        self._applied: int | None = None

    def observe(self, event: Mapping[str, Any]) -> None:
        if event.get("type") != events_module.USAGE_CONTEXT_WINDOW:
            return
        limit = event.get("token_limit")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            return
        if limit == self._applied:
            return
        try:
            result = self._publisher.refresh_context_capacity(
                issue=self._issue,
                model=self._model,
                effort=self._effort,
                context_tier=self._context_tier,
                context_capacity=limit,
                assignment_identity=self._assignment_identity,
            )
        except Exception as exc:
            self._warn(
                f"route capacity refresh for issue #{self._issue} failed: {exc}"
            )
            return
        if result.status is RouteDeliveryStatus.STALE:
            return
        if result.published:
            self._applied = limit
        try:
            self._on_result(result)
        except Exception as exc:
            self._warn(
                f"route capacity refresh for issue #{self._issue} "
                f"could not be recorded: {exc}"
            )


#: ``wrapper.run.end`` outcome for a Run that left through a
#: :class:`BaseException` — an operator's ``Ctrl+C``, the ``SIGHUP`` of a closed
#: terminal, or an :class:`asyncio.CancelledError` from the Dashboard driver.
#:
#: It exists because a driver's ``finally`` has to name an outcome for an exit
#: nobody decided, and every other value it could name is a claim about the Run
#: that is not true. ``iteration_cap`` was that value until #398: a Run
#: configured ``max_iterations=0`` — the cap disabled entirely — reported
#: ``iteration_cap`` when its terminal was closed, so the one outcome the
#: configuration made impossible was the one an interrupted Run recorded, and
#: an operator reading the log could not tell a Run that finished its work from
#: a Run that was killed mid-iteration.
#:
#: Deliberately **not** a :data:`~git_loopy.wrapper.ExitReason`. An interrupted
#: Run does not choose its exit status — the propagating ``KeyboardInterrupt``
#: does — so pinning an exit code to this name would invent a contract for a
#: path the process never returns through, and would owe every other member of
#: the Runner family a ``conformance/exit-codes.json`` case for it.
RUN_OUTCOME_INTERRUPTED = "interrupted"
RUN_OUTCOME_OPERATOR_STOP = "operator_stop"

#: Outcomes whose Run stopped *during* iteration ``iter_num`` rather than after
#: it, so the iteration in flight was never finished and must not be counted.
#: ``iteration_cap`` breaks the loop on the round that would have exceeded the
#: cap, before it runs; an interrupt lands inside one.
_RUN_OUTCOMES_MID_ITERATION = frozenset({"iteration_cap", RUN_OUTCOME_INTERRUPTED})

#: The Iteration-scoped label :meth:`_Loop._finish_unworked_iteration` returns
#: when it walked a non-empty Pool, bound nothing, and at least one candidate
#: refused only because its **Readiness** could not be read (#542). It is
#: *reported* as ``preflight_failed`` — same operator action, same vocabulary as
#: #541 — and returned under its own name only so a driver can tell the two
#: apart. The evidence is opposite: an unreadable Pool proved nothing about
#: work a driver may already be able to name, while this one read the Pool,
#: named every candidate, and found the tracker unable to say whether any of
#: them may start — so a driver's independent evidence of remaining work does
#: not overrule it. It asked about exactly that work.
_ITERATION_POOL_UNRESOLVED = "pool_unresolved"

class _PinUnreadAtPickup(Exception):
    """The Pin's own Iteration could not read the Pin at Pickup (#430).

    Its **Readiness** or **Lease** read did not happen.

    Raised out of the ordered walk so that Iteration binds nothing rather than
    the next candidate in order.
    """


#: Serial-Iteration outcomes that end the Run on a **proven** fact about the
#: Pool: it was walked to completion and every candidate in it was defeated
#: (#413), or named and left unresolvable (#542). Terminal wherever they arrive
#: — including inside a Parallel Run's granted serial turn — because no later
#: turn could read anything different, so carrying on would re-walk the same
#: Pool until the iteration cap.
_SERIAL_DEFEATED_OUTCOMES = frozenset(
    {"all_skipped", "all_blocked", _ITERATION_POOL_UNRESOLVED}
)

#: The above plus #541's unreadable Pool, which proves nothing and so is
#: terminal only where the serial Iteration *is* the Run's whole view of the
#: Pool — :meth:`_Loop.drive` and :meth:`_ParallelLoop._drive_serial_only`.
#: There, a driver that carried on would re-ask a source that just refused until
#: the iteration cap turned the refusal into exit ``0``.
#:
#: Deliberately **not** consulted anywhere inside :meth:`_ParallelLoop._drive_rolling`,
#: because that driver always holds evidence the Iteration's refusal must not
#: overturn. At a *granted* serial turn it has latched proof that specific issues
#: are waiting; at the serial *fallback* it has two complete same-turn reads
#: proving the Pool empty. Ending on the refusal would make a Run's outcome
#: depend on which of several reads a transient ``gh`` failure landed on.
_SERIAL_TERMINAL_OUTCOMES = _SERIAL_DEFEATED_OUTCOMES | {"preflight_failed"}

#: Iteration labels a Run reports under a different reason. The Run-level
#: vocabulary is closed by Wrapper contract §10 and pinned by
#: ``conformance/exit-codes.json``, so an Iteration-scoped routing label never
#: reaches ``wrapper.run.end`` or :func:`exit_code_for` under its own name.
_ITERATION_RUN_REASONS: dict[str, str] = {
    _ITERATION_POOL_UNRESOLVED: "preflight_failed",
}


def _routing_delivery_payload(delivery: RouteDeliveryResult) -> dict[str, Any]:
    """The delivery event. ``labels`` is additive; historical events omit it."""
    payload: dict[str, Any] = {
        "issue": delivery.issue,
        "identity": delivery.identity,
        "label": delivery.label,
        "status": delivery.status.value,
    }
    if delivery.labels:
        payload["labels"] = list(delivery.labels)
    if delivery.incomplete:
        payload["incomplete"] = list(delivery.incomplete)
    return payload


def _run_reason_for(iteration_outcome: str) -> str:
    """Return the Run reason one Iteration outcome ends the Run under."""
    return _ITERATION_RUN_REASONS.get(iteration_outcome, iteration_outcome)


async def _refresh_harness_capabilities(
    *, warn: Callable[[str], None] = lambda _message: None
) -> HarnessCapabilities | None:
    """The Run's capability read, as a module seam tests substitute.

    A function here rather than a call into
    :mod:`git_loopy.static_route` inline, on the discipline ``_make_client`` /
    ``_make_git_client`` already keep: the one place a Run reaches the network
    for capabilities is named, so an offline suite replaces it and every Run
    refreshes the operator's available-model roster through the same seam.
    """
    return await refresh_harness_capabilities(warn=warn)


#: The two refusals a **Routing preparation** proposal may draw at its own
#: **Pickup** that say something about *the proposal* rather than about routing:
#: it aged past its validity window while the Run worked something else, or the
#: router no longer holds it as canonical. Both mean "assess again", never "do
#: not work this issue" — preparing ahead is an optimisation over a Pickup that
#: has always been able to prepare for itself, so nothing preparation does may
#: turn a workable issue into a refused one (#566).
_DISCARDABLE_PROPOSAL_REFUSALS: frozenset[RoutingUnavailableReason] = frozenset(
    {
        RoutingUnavailableReason.STALE_PROPOSAL,
        RoutingUnavailableReason.INVALID_PROPOSAL,
    }
)


class DynamicRouteUnavailable(RuntimeError):
    """A **Dynamic route** could not be elected, and there is no second answer.

    Carries the router's own closed reason
    (:class:`~git_loopy.dynamic_route.RoutingUnavailableReason`) as its message,
    so the **Pickup skip** an operator reads names which half of the decision
    failed rather than merely that one did.
    """


class _CandidateUnread(DynamicRouteUnavailable):
    """A read routing needed did not happen: not a refusal of the candidate.

    The candidate's own record at preparation, or one of the router's external
    reads (:data:`_TRANSIENT_ROUTING_REFUSALS`) (#542). Callers that do not
    tell them apart handle it as :class:`DynamicRouteUnavailable`; the Pin's
    own Iteration treats it as the Pin unread (#430).
    """

    def __init__(
        self, reason: str, *, read: str = "tracker", detail: str | None = None
    ) -> None:
        super().__init__(reason)
        self.read = read
        self.detail = detail or reason


#: Dynamic-routing refusals caused by an external read or call that did not
#: happen — the evidence feed, the capability listing, the selector — rather
#: than by anything proven about the candidate (#430).
_TRANSIENT_ROUTING_REFUSALS: frozenset[RoutingUnavailableReason] = frozenset(
    {
        RoutingUnavailableReason.SOURCE_UNAVAILABLE,
        RoutingUnavailableReason.CAPABILITIES_UNAVAILABLE,
        RoutingUnavailableReason.SELECTOR_UNAVAILABLE,
    }
)


def _routing_refusal(
    reason: RoutingUnavailableReason, *, detail: str | None = None
) -> DynamicRouteUnavailable:
    """The exception a router refusal raises: unread when transient (#430)."""
    if reason in _TRANSIENT_ROUTING_REFUSALS:
        return _CandidateUnread(
            reason.value,
            read={
                RoutingUnavailableReason.SOURCE_UNAVAILABLE: "route_evidence",
                RoutingUnavailableReason.CAPABILITIES_UNAVAILABLE: "route_capabilities",
                RoutingUnavailableReason.SELECTOR_UNAVAILABLE: "route_selector",
            }[reason],
            detail=detail,
        )
    return DynamicRouteUnavailable(reason.value)


def _assessed_task_type(resolution: RoutingResolution) -> str:
    """The **Task type** the assessment is told this issue is, never a guess.

    A resolution that settled on exactly one key reports it. Anything else —
    no ``task-type:`` label the classifier could supply, several conflicting
    ones, a key outside the ``[routing]`` table — reports ``unclassified``,
    which is the honest word for it: ADR-0057 excludes similar names as proof
    of identity, and picking one of two conflicting labels to show the selector
    would be exactly that kind of guess wearing a fact's clothes.
    """
    if len(resolution.task_type_keys) == 1:
        return resolution.task_type_keys[0]
    return "unclassified"


@dataclass(frozen=True)
class _DynamicRoutingSetup:
    """The Run's authorized routing budget and any complete selector prerequisites.

    Classification may discover a Static route without leaderboard access. It
    still needs explicit limits and shares their ledger with any Route selector.
    Missing prerequisites permit no selector, not an unmetered classifier.
    """

    prerequisites: DynamicRoutePrerequisites | None
    admission_ledger: RoutingAdmissionLedger
    feedback_loops: tuple[FeedbackLoop, ...]
    measured: MeasuredRouting | None


def _declared_feedback_loops(repo_root: Path | None) -> tuple[FeedbackLoop, ...]:
    if repo_root is None:
        return ()
    try:
        markdown = (repo_root / "AGENTS.md").read_text(encoding="utf-8")
    except OSError:
        return ()
    try:
        return tuple(parse_feedback_loops(markdown))
    except Exception:
        return ()


def _declared_measured_routing(repo_root: Path | None) -> MeasuredRouting | None:
    if repo_root is None:
        return None
    try:
        return load_measured_routing(measured_routing_path(repo_root))
    except Exception:
        return None


def _make_dynamic_router(
    prerequisites: DynamicRoutePrerequisites,
    *,
    selector_assess: Callable[..., Awaitable[SelectorCallResult]],
    recorder: Callable[[DynamicRouteDecision], Awaitable[object]],
    admission_ledger: RoutingAdmissionLedger,
    warn: Callable[[str], None],
) -> DynamicRouter:
    """Assemble the Run's router, as a module seam tests substitute.

    A function here rather than a constructor call inline, on the discipline
    ``_make_client`` / ``_refresh_harness_capabilities`` already keep: the two
    ports that reach the network are named in one place, so an offline suite
    replaces *this* and gets a real router driving real decisions over
    scripted inputs — which is what AC13's "injected external ports" asks for
    and what a substituted ``DynamicRouter`` would not give.

    Both ports are wrapped in a :class:`SharedLiveRead` (#566, AC5). Under
    **Routing preparation** several assessments are in flight at once and each
    re-reads live evidence and live capabilities; two that overlap are asking
    the identical question of the identical source, and answering it twice
    costs the operator a second round-trip for an answer that cannot have
    changed between them. It is deliberately *not* a cache: a read that has
    already finished is never handed to a later caller, because the whole
    authority of a Dynamic route is that its evidence is current.
    """
    source = ArtificialAnalysisSource(
        prerequisites.api_key, associations=prerequisites.associations
    )

    async def evidence_fetch() -> FreshEvidence:
        """Combine required AA and optional official SWE-bench reads."""
        artificial_analysis = await source.fetch()
        if not prerequisites.swe_bench_associations:
            return FreshEvidence(
                source_identity=artificial_analysis.source_identity,
                retrieved_at=artificial_analysis.retrieved_at,
                records=artificial_analysis.evidence,
                supporting_sources=(
                    SupportingEvidenceSource(
                        source_identity=SWE_BENCH_VERIFIED_URL,
                        status=SupportingEvidenceStatus.NOT_CONFIGURED,
                        retrieved_at=None,
                    ),
                ),
            )
        try:
            supporting = await SWEbenchVerifiedSource(
                associations=prerequisites.swe_bench_associations or {}
            ).fetch()
        except Exception:
            return FreshEvidence(
                source_identity=artificial_analysis.source_identity,
                retrieved_at=artificial_analysis.retrieved_at,
                records=artificial_analysis.evidence,
                supporting_sources=(
                    SupportingEvidenceSource(
                        source_identity=SWE_BENCH_VERIFIED_URL,
                        status=SupportingEvidenceStatus.SOURCE_UNAVAILABLE,
                        retrieved_at=None,
                    ),
                ),
            )
        status = (
            SupportingEvidenceStatus.AVAILABLE
            if supporting.available
            else SupportingEvidenceStatus.MISSING_COMPARABLE_ROWS
        )
        return FreshEvidence(
            source_identity=artificial_analysis.source_identity,
            retrieved_at=artificial_analysis.retrieved_at,
            records=artificial_analysis.evidence,
            supporting_sources=(
                SupportingEvidenceSource(
                    source_identity=supporting.source_identity,
                    status=status,
                    retrieved_at=supporting.retrieved_at,
                ),
            ),
            supporting_records=tuple(
                SupportingEvidence(
                    source_identity=record.source_identity,
                    source_model_identity=record.source_model_identity,
                    associated_copilot_model=record.associated_copilot_model,
                    associated_copilot_effort=record.associated_copilot_effort,
                    association_provenance=record.association_provenance,
                    score=record.resolved,
                    benchmark_version=record.benchmark_version,
                    harness=record.harness,
                    harness_version=record.harness_version,
                    conditions=record.conditions,
                )
                for record in supporting.records
            ),
        )

    async def capabilities_fetch() -> FreshHarnessCapabilities | None:
        failures: list[str] = []

        def report(message: str) -> None:
            failures.append(message)
            warn(message)

        evidence = await _fetch_harness_evidence(warn=report)
        if evidence is None and failures:
            raise DynamicRouteUnavailable(failures[-1])
        return evidence

    return DynamicRouter(
        evidence_fetch=SharedLiveRead(evidence_fetch),
        capabilities_fetch=SharedLiveRead(capabilities_fetch),
        selector_assess=selector_assess,
        recorder=recorder,
        admission_ledger=admission_ledger,
    )


#: The **Wind-down** ladder as a rung lookup, derived from the family's ordered
#: wire vocabulary so the order lives in one place (``events.WIND_DOWN_STAGES``)
#: and this is only the index into it.
_WIND_DOWN_STAGE_ORDER: dict[str, int] = {
    stage: rung for rung, stage in enumerate(events_module.WIND_DOWN_STAGES)
}
_WIND_DOWN_CAUSES: frozenset[str] = frozenset(events_module.WIND_DOWN_CAUSES)


class _Loop:
    """Stateful orchestrator for one ``git-loopy`` invocation.

    Bundles the long-lived per-run state — writers, summary, sink
    fan-out, SDK client, source, strike state machine — so the public
    :func:`run` function stays small and the per-iteration helper
    methods can read self instead of threading every value through
    their signatures.
    """

    def __init__(
        self,
        *,
        config: RunConfig,
        release_version: str,
        git: git_module.GitClient,
        prompt_text: str,
        denomination: CostDenomination,
        writers: WritersBundle,
        sinks: SinkFanout,
        summary: RunSummary,
        client: CopilotClient,
        skill_preflight: RunSkillPreflight,
        source: IssueSource,
        diag: logging.Logger,
        include_prs: bool = False,
        usage_observer: _EventObserver | None = None,
        rate_card: RateCard | None = None,
        classifier_pair: ClassifierPair | None = None,
        task_type_client: TaskTypeLabelClient | None = None,
        route_tracker: gh_module.GitHubClient | None = None,
        dynamic_routing: "_DynamicRoutingSetup | None" = None,
        lease: LeaseLifecycle | None = None,
        static_capabilities: HarnessCapabilities | None = None,
        host_capabilities: HarnessCapabilities | None = None,
        release_line_reader: Callable[[], tuple[str, ReleaseLine]] | None = None,
        sandbox_settings: Mapping[str, Any] | None = None,
        residence: RunResidenceName = "local",
        issue_clone_setup: Callable[[Path, int | str], None] | None = None,
    ) -> None:
        self._config = config
        self._release_version = release_version
        # The **Rate card** resolved once at Run start and held fixed for the
        # whole Run (#331, ADR-0026), or `None` when the listing could not be
        # read. Nothing derives from it -- it is published so a replay can audit
        # the bill rather than merely total it.
        self._rate_card = rate_card
        self._git = git
        self._prompt_text = prompt_text
        self._writers = writers
        self._sinks = sinks
        self._account = AccountControl(emit=self._emit)
        self._client = cast(CopilotClient, AccountClient(client, self._account, ordinary=True))
        self._auxiliary_client = cast(
            CopilotClient, AccountClient(client, self._account, ordinary=False)
        )
        self._sandbox_settings = sandbox_settings
        self._sandbox_state = sandbox_state(sandbox_settings, residence=residence)
        self._issue_clone_setup = issue_clone_setup
        self._serial_pushed = False
        self._skill_preflight = skill_preflight
        self._skill_exposure = skill_preflight.exposure
        self._source = source
        self._account_tracker = route_tracker
        self._account_issues: set[int | str] = set()
        self._account_base_issues: set[int | str] = set()
        self._diag = diag
        #: The invocation's **Pin** until it is spent, then ``None`` (#430).
        #: Read wherever a Pickup names or promotes the Pin, so a Pin whose
        #: Iteration made no progress rejoins the order instead of heading
        #: every later read.
        self._live_pin: int | None = config.issue_pin
        self._pin_unread = False
        self._on_pin_end: Callable[[str], None] | None = None
        self._on_pin_unread: Callable[[str, str], None] | None = None
        self._priority_lanes_deferred = False
        self._priority_lane_eligible: Callable[[PoolCandidate], bool] | None = None
        self._pin_lease_unread = False
        #: This Run's **Lease**s, or ``None`` when Leases are not in force —
        #: the PRDs backend has no remote to contend on, and a clone with no
        #: resolvable GitHub repository cannot address a Lease ref. ``None``
        #: restores exactly the pre-ADR-0033 behaviour: one Run, unguarded.
        self._lease = lease
        #: The listing preflight verified selected Static routes against.
        #: ``None`` on the unselected path, which never reads a harness.
        #: Serial sessions run on this machine, so this is the local listing
        #: even when a remote host authorized the Lane half.
        self._static_capabilities = static_capabilities
        #: The executing host's listing, when a report authorized that
        #: placement. Lane dial presence is read from it. Never a copy of
        #: the local listing.
        self._host_capabilities = host_capabilities
        self._include_prs = include_prs
        self._rollup = IterationRollupAccumulator(denomination=denomination)
        # An extra, Run-scoped Consumption observer (#309). The rollup owns one
        # *current Iteration* slot, so it cannot answer "what has this whole
        # Run spent" — which is what AI-credit pressure is measured against.
        # Chained rather than replacing, so the serial Summary is untouched.
        self._usage_observer = usage_observer
        self._session_observer: _EventObserver = (
            self._rollup
            if usage_observer is None
            else _ChainedObserver((self._rollup, usage_observer))
        )
        # Base branch to restore to after a PR iteration (captured in
        # ``drive`` only when PRs are in scope). ``None`` = unknown / detached
        # HEAD, which disables the defensive restore.
        self._base_branch: str | None = None
        # Stop is deliberately a request, not cancellation of the orchestration
        # task: a first gesture ends after this Iteration and a second one can
        # interrupt only the agent task currently at its round boundary.
        self._stop_drain_requested = False
        self._stop_cancel_requested = False
        #: The **Wind-down** rung this Run has announced, or ``None`` before it
        #: latches one. Held beside the two gesture flags because the ladder is
        #: a fact about the *Run*, not about the operator's input: the rolling
        #: driver latches the same ladder for a spent iteration cap, which is
        #: not a gesture.
        self._wind_down_stage: str | None = None
        #: The cause the announced rung was latched for.
        self._wind_down_cause: str | None = None
        self._active_agent_task: asyncio.Task[object] | None = None
        # A serial Strike releases retained Lane ownership, not the issue's
        # lifecycle verdict; Pickup still refuses an issue at its budget.
        self._release_lane_ownership: Callable[[int | str], None] | None = None
        # The last Iteration's **Session outcome** (#403). Held as the record
        # rather than as the line it prints, because the per-issue attempt
        # lifecycle is keyed off the ending; recording it is all that happens
        # here, and no Run-level reaction reads it yet.
        self._last_session_outcome: (
            session_outcome_module.SessionOutcomeRecord | None
        ) = None
        # The **Routing resolution** each candidate reached at the last serial
        # **Pickup** (#394). Refreshed per Iteration by ``_pick_active_issue``:
        # a pair is a fact about one Pool's admission pass, and carrying one
        # across Iterations would run a session on a pair resolved from labels
        # the issue may no longer have. The whole record rather than the bare
        # pair since #407 — the Pickup publishes *why* it resolved what it did,
        # and provenance recomputed at the emit site is provenance that can
        # disagree with the pair the session was built with.
        self._routes: dict[int | str, RoutingResolution] = {}
        # Which issues this Run owes the **Escalation rung** (#408). Run-scoped
        # and in memory: nothing about an issue that stalled tonight is written
        # to the tracker or to a persisted artifact, so a fresh Run re-tests the
        # cheap pair on purpose — the repository has moved. Constructed from the
        # rung the Config resolved, which is ``None`` when escalation is off or
        # an explicit model pin suppressed it, so *"does this Run escalate?"* is
        # answered once here rather than at each Pickup.
        self._escalation = EscalationLedger(rung=config.escalation_rung)
        # How many **Strikes** each issue has taken this Run (#412, ADR-0070).
        # The second dial one **Session outcome** turns: the ledger above
        # decides whether the *pair* changes, and this one decides whether the
        # issue is worked at all. Every ending charges its issue one Strike,
        # except one a terminal account refusal caused (§19.1),
        # and an issue out of Strikes is skipped; the Run itself never stops on
        # them. Run-scoped and in memory for the same reason and with the same
        # consequence — a bad night must never permanently demote an issue, and
        # a **Status** the runner wrote back to the tracker would put it inside
        # the triage state machine it is only ever a consumer of.
        self._attempts = AttemptLedger(max_strikes=config.max_nmt_strikes)
        # What each issue's earlier attempts ran on, and what their endings are
        # evidence of (#562, ADR-0057). The third dial one ending turns, and it
        # is a third ledger because the question is a third one: the rung asks
        # whether the pair changes, the lifecycle asks whether the issue is
        # worked at all, and this asks what the *next election* is told. A crash
        # moves the lifecycle, leaves the rung alone, and lands here classified
        # as evidence about the harness rather than about the route.
        self._attempt_evidence = AttemptEvidenceLedger()
        # The **Task-type classifier**, as this Run's Pickups call it (#409,
        # ADR-0029). Assembled here rather than injected whole because the one
        # thing it must not get wrong is where its **Consumption** goes: the
        # classifying session takes `self._session_observer` as its cost meter,
        # so its credits reach the Run's total exactly as an Iteration's do —
        # ADR-0026 forbids an unknown cost rendering as zero, and a per-issue
        # call billed to nobody is that failure. The observer only exists once
        # this constructor has run, which is why the caller supplies the *pair*
        # and the *tracker seam* and this class supplies the wiring.
        #
        # A `None` pair makes the whole object inert, so neither Pickup carries
        # a second copy of "does this Run classify?".
        self._classification_denials: dict[int | str, RoutingUnavailable] = {}
        self._classifier = PickupClassifier(
            pair=classifier_pair,
            propose=self._propose_task_type,
            client=(
                task_type_client
                if task_type_client is not None
                else _make_task_type_label_client()
            ),
            diag=self._diag,
        )
        self._bump_classifier = PickupBumpClassifier(
            pair=classifier_pair,
            propose=SessionBumpClassProposer(
                client=self._auxiliary_client,
                config=self._config,
                event_log=self._writers.event_log,
                sinks=self._sinks,
                run_id=self._writers.run_id,
                working_directory=None,
                send_timeout_seconds=config.send_timeout_seconds,
                skill_exposure=self._skill_exposure,
                cost_meter=self._session_observer,
                warn=self._diag.warning,
            ),
            client=(
                task_type_client
                if task_type_client is not None
                else _make_task_type_label_client()
            ),
            # A Parallel Run passes Integration's cached reader, so Pickup labels
            # against the baseline the line advances from even once an untagged
            # Promotion has been followed by a prerelease advance.
            release_line=(
                release_line_reader
                if release_line_reader is not None
                else lambda: read_repository_release_line(git.root, self._git)
            ),
            diag=self._diag,
        )
        # The one scrub-and-fan-out seam (issue #43): compose -> scrub once ->
        # write the replay JSONL + fan out to the sinks. Built here so ``_emit``
        # is a one-line delegator and the sinks receive the *scrubbed* envelope
        # by construction — #45 closed the loop's scrub gap (the pre-#45 inline
        # copy fanned the raw envelope out to the sinks). ``diag=self._diag``
        # preserves the loop's warn-and-continue policy on a write / sink failure.
        self._emitter = EventEmitter(
            run_id=self._writers.run_id,
            event_log=self._writers.event_log,
            sinks=self._sinks,
            diag=self._diag,
            observer=self._rollup,
        )
        self._route_publisher = (
            None
            if route_tracker is None
            else RoutePublisher(
                store=RoutePublicationStore(
                    self._writers.event_log.path.parent.parent / "route-delivery.json"
                ),
                tracker=route_tracker,
            )
        )
        # The **Route selector**'s router, or `None` when not selected or its
        # prerequisites are unavailable. Absence buys no assessment; it is not
        # authority for uncovered Dynamic work to use the run-wide default.
        #
        # Assembled here for the classifier's reason, doubled. Two of its four
        # ports need things that exist only once this constructor has run: the
        # selector session needs `self._session_observer`, so routing spend
        # reaches the Run's **Consumption** exactly as an Iteration's does
        # (AC10); and the recorder needs `self._emit`, because the provenance
        # AC9 requires before work is an Event on this Run's own log.
        self._dynamic_router = (
            None
            if dynamic_routing is None or dynamic_routing.prerequisites is None
            else _make_dynamic_router(
                dynamic_routing.prerequisites,
                selector_assess=SessionRouteSelector(
                    client=self._auxiliary_client,
                    config=self._config,
                    event_log=self._writers.event_log,
                    sinks=self._sinks,
                    run_id=self._writers.run_id,
                    # The repository root, for the classifier's reason: the
                    # assessment reads the issue, not a Lane's Issue clone, and a
                    # Lane is routed before its Issue clone exists.
                    working_directory=None,
                    send_timeout_seconds=config.send_timeout_seconds,
                    skill_exposure=self._skill_exposure,
                    cost_meter=self._session_observer,
                    on_routing_credits=dynamic_routing.admission_ledger.observe_credits,
                    warn=self._diag.warning,
                ),
                recorder=self._record_dynamic_route,
                admission_ledger=dynamic_routing.admission_ledger,
                warn=self._diag.warning,
            )
        )
        self._dynamic_routing = dynamic_routing
        self._reusable_routes: ReusableRouteHistory | None = None
        # **Routing preparation** exists only where routing does, and is bounded
        # by the operator's own selector concurrency (#566, AC1). The desk is
        # given the router's `prepare` through `self._prepare_route` rather than
        # the router itself: what preparation may do is classify, check the
        # Static route, check reuse, and propose — and handing it a router would
        # be handing it `bind`, which is the binding preparation must never make.
        self._preparation = (
            None
            if self._dynamic_router is None
            else RoutePreparation(
                prepare=self._prepare_route,
                concurrency=dynamic_routing.prerequisites.selector_concurrency,
                on_prepared=self._emit_route_prepared,
                diag=self._diag,
            )
        )
        #: The Run's in-flight preparation pass, independent of Iteration endings.
        self._preparation_pass: asyncio.Task[None] | None = None

    @property
    def finalized_contributions(self) -> tuple[rolling_scheduler.Contribution, ...]:
        """Always ``()``: serial finalizes no **Lane contribution** (#366).

        Stated in code rather than left to a ``getattr`` default, so *"serial
        demotes nothing"* is a property of this class and not an accident of
        spelling: a later rename of the Parallel property would otherwise switch
        **Demotion** silently off there too, and the only symptom would be a
        tally that is always empty.

        Serial has nothing to offer even in principle, and since ADR-0037 that
        is a fact about the *record* rather than about the pair. A
        :class:`~git_loopy.rolling_scheduler.Contribution` is a **Lane
        contribution** — opened when a Lane's session starts and closed at its
        terminal disposition — and a serial Run opens none. The **Routed pair**
        a serial **Iteration** runs on is now genuinely the one its **Pickup**
        resolved, so a **Demotion** would have something true to measure; what
        it lacks is the row to measure it on. Building one is its own slice.
        """
        return ()

    def request_stop_drain(self, *, draining: int = 0) -> None:
        """Latch a deliberate wind-down without interrupting started work."""
        if getattr(self, "_stop_drain_requested", False):
            return
        self._stop_drain_requested = True
        if hasattr(self, "_account"):
            self._account.interrupt()
        self._announce_wind_down(cause="operator_stop", stage="drain", draining=draining)

    def request_stop_cancel(
        self, *, drain_already_announced: bool = False, draining: int = 0
    ) -> None:
        """Cancel the active serial agent task, if a Stop already drained."""
        if drain_already_announced:
            self._stop_drain_requested = True
        else:
            self.request_stop_drain(draining=draining)
        if self._stop_cancel_requested:
            return
        self._stop_cancel_requested = True
        self._announce_wind_down(cause="operator_stop", stage="cancel", draining=draining)
        if self._active_agent_task is not None and not self._active_agent_task.done():
            self._active_agent_task.cancel()

    def _announce_wind_down(self, *, cause: str, stage: str, draining: int) -> None:
        """Write the current, Run-scoped Wind-down transition once it is latched.

        The one seam that writes ``wrapper.stop.requested``, and therefore the
        one place the two axes #445 §J closed are enforced. ``stage`` is an
        ordered, non-decreasing ladder and ``cancel`` is legal only with
        ``operator_stop``, so a descent or a mis-caused cancellation is refused
        *here* rather than left to each announcing site to remember. The rolling
        driver announces the iteration cap from a path that never consults the
        operator's own latch, so without this a Run cancelled while it was
        pending would tell a Dashboard it had climbed back down to ``drain``.

        Refusing a transition loses no fact: a Run already at ``cancel`` has
        said the strongest thing the ladder can say, and the Event records the
        **latch** rather than the request that reached it.
        """
        if stage not in _WIND_DOWN_STAGE_ORDER or cause not in _WIND_DOWN_CAUSES:
            return
        if (
            stage == events_module.WIND_DOWN_STAGES[-1]
            and cause != events_module.WIND_DOWN_CANCEL_CAUSE
        ):
            return
        latched = self._wind_down_stage
        if (
            latched is not None
            and _WIND_DOWN_STAGE_ORDER[stage] <= _WIND_DOWN_STAGE_ORDER[latched]
        ):
            return
        self._wind_down_stage = stage
        self._wind_down_cause = cause
        self._emit(
            events_module.WRAPPER_STOP_REQUESTED,
            iter_num=None,
            cause=cause,
            stage=stage,
            draining=draining,
        )

    # -- event fan-out ------------------------------------------------------

    def _emit(
        self,
        event_type: str,
        *,
        iter_num: int | None,
        require_persistence: bool = False,
        **payload: Any,
    ) -> dict[str, Any]:
        """Compose, scrub, persist, then fan out one wrapper-level event.

        Delegates to the shared :class:`~git_loopy.emit.EventEmitter` (issue
        #45): it composes the envelope via :func:`git_loopy.events.make_event`,
        scrubs it **once**, writes that scrubbed dict as the replay JSONL line
        (always-on, independent of the sink list), and fans the *same scrubbed*
        dict out to the :class:`~git_loopy.sinks.SinkFanout` — so the on-screen
        sinks receive an already-scrubbed envelope (the sink contract), not the
        raw one the pre-#45 inline copy leaked. The write and render are each
        individually guarded; on failure the emitter warns via the loop's
        ``diag`` (warn-and-continue). Returns the composed **pre-scrub** envelope
        so callers can still read the SHA / subject off their own events.
        """
        return self._emitter.emit(
            event_type,
            iter_num=iter_num,
            require_persistence=require_persistence,
            **payload,
        )

    def _harness_capacity_observer(
        self,
        *,
        issue: int | str,
        model: str | None,
        effort: str | None,
        context_tier: str | None,
        iter_num: int | None,
    ) -> _HarnessCapacityObserver | None:
        """Watch the session that is running this assignment, or nothing.

        Absence is not a roster lookup. A non-issue ref has no tracker label.
        """
        if (
            self._route_publisher is None
            or not isinstance(issue, int)
            or context_tier is None
        ):
            return None
        assignment_identity = self._route_publisher.bound_assignment_identity(
            issue,
            model=model,
            effort=effort,
            context_tier=context_tier,
        )
        if assignment_identity is None:
            return None

        def on_result(result: RouteDeliveryResult) -> None:
            self._emit(
                events_module.WRAPPER_ROUTING_DELIVERY,
                iter_num=iter_num,
                **_routing_delivery_payload(result),
            )
            if result.status is not RouteDeliveryStatus.PUBLISHED:
                self._diag.warning(
                    "route capacity refresh for issue #%s is %s: %s",
                    issue,
                    result.status.value,
                    result.detail or "delivery remains pending",
                )

        return _HarnessCapacityObserver(
            self._route_publisher,
            issue=issue,
            model=model,
            effort=effort,
            context_tier=context_tier,
            assignment_identity=assignment_identity,
            on_result=on_result,
            warn=lambda message: self._diag.warning("%s", message),
        )

    def _retry_route_delivery(self) -> None:
        """Retry only durable pending Route projections; never re-decide a Route."""
        route_publisher = getattr(self, "_route_publisher", None)
        if route_publisher is None:
            return
        for delivery in route_publisher.retry_pending():
            self._emit(
                events_module.WRAPPER_ROUTING_DELIVERY,
                iter_num=None,
                **_routing_delivery_payload(delivery),
            )
            if delivery.status is not RouteDeliveryStatus.PUBLISHED:
                self._diag.warning(
                    "route publication retry for issue #%s is %s: %s",
                    delivery.issue,
                    delivery.status.value,
                    delivery.detail or "delivery remains pending",
                )

    def _report_pool_exclusions(
        self, collection: PoolCollection, *, iter_num: int
    ) -> None:
        """Emit one Event per ``ready-for-agent`` candidate the Pool dropped.

        Issue #303. The AFK-ready discriminator has always made this decision;
        it just never said so, and a human who had deliberately triaged an
        issue had no way to learn the runner was ignoring it. The Event is the
        carrier rather than a log line so the Dashboard and replay see it too.
        """
        for exclusion in collection.exclusions:
            self._emit(
                events_module.WRAPPER_POOL_EXCLUDED,
                iter_num=iter_num,
                issue=exclusion.ref,
                title=exclusion.title,
                reason=exclusion.reason,
            )

    # -- Pickup records (#397) ---------------------------------------------

    def _emit_pickup_bound(
        self,
        *,
        iter_num: int | None,
        issue: int | str,
        reason: str,
        position: int,
        considered: int,
        resolution: RoutingResolution | None = None,
        on_execution_host: bool = False,
    ) -> None:
        """Record which issue a **Pickup** bound, why, and out of what (#397).

        The payload shape is declared here and at
        :meth:`_emit_pickup_skipped`, once each, because both call sites — a
        serial **Iteration** and a **Lane** — have to produce the same record
        for a replay to read them as one vocabulary.

        ``position`` and ``considered`` travel together on purpose. Position
        alone answers "was this the head of the order?", and the question an
        operator actually asks is "did the runner take the oldest, or was this
        the only one left?" — which needs both. Neither is recoverable later:
        afterwards the order that gave them meaning is gone.

        ``resolution`` carries the **Routing resolution** onto the same record
        (#407) rather than onto a second Event: the pair resolves *at* this
        instant, for *this* key, so a second record would be one Pickup
        described twice. It is optional here because the payload is
        optional-when-present on the wire — a Runner that implements no routing
        has nothing to say and stays conformant by saying nothing — and because
        an emit-site default of "no routing" is the only honest one for a
        caller that has not resolved a pair.
        """
        self._emit(
            events_module.WRAPPER_PICKUP_BOUND,
            iter_num=iter_num,
            require_persistence=True,
            issue=issue,
            reason=reason,
            position=position,
            considered=considered,
            **(resolution.as_pickup_payload() if resolution is not None else {}),
        )
        if (
            self._route_publisher is not None
            and isinstance(issue, int)
            and resolution is not None
        ):
            delivery = self._route_publisher.publish(
                issue=issue,
                resolution=resolution,
                context_capacity=self._verified_context_capacity(
                    resolution,
                    issue=issue,
                    on_execution_host=on_execution_host,
                ),
            )
            self._emit(
                events_module.WRAPPER_ROUTING_DELIVERY,
                iter_num=iter_num,
                **_routing_delivery_payload(delivery),
            )
            if delivery.incomplete:
                self._diag.warning(
                    "route publication for issue #%s omitted %s",
                    issue,
                    ", ".join(delivery.incomplete),
                )
            if delivery.status is not RouteDeliveryStatus.PUBLISHED:
                self._diag.warning(
                    "route publication for issue #%s is %s: %s",
                    issue,
                    delivery.status.value,
                    delivery.detail or "delivery remains pending",
                )

    def _emit_pickup_skipped(
        self,
        *,
        iter_num: int | None,
        issue: int | str,
        reason: str,
        position: int,
        considered: int,
    ) -> None:
        """Record one candidate a **Pickup** passed over, and why (#397).

        A record rather than a log line, and that is the entire point: the
        starvation ADR-0032 fixes was invisible *precisely* because being
        passed over left no trace, so an issue could be skipped fifty times and
        the only evidence was that it was still in the backlog. Fifty log lines
        are not evidence a replay or the Dashboard can show.

        Emitted before the :meth:`_emit_pickup_bound` that ended the walk, the
        way an exclusion precedes the collection it explains — so a replay
        reads what was passed over and then what was taken instead.
        """
        self._emit(
            events_module.WRAPPER_PICKUP_SKIPPED,
            iter_num=iter_num,
            issue=issue,
            reason=reason,
            position=position,
            considered=considered,
        )

    def _emit_skill_policy_resolved(self) -> None:
        self._emit(
            events_module.WRAPPER_SKILL_POLICY_RESOLVED,
            iter_num=None,
            **self._skill_preflight.event_payload,
        )

    def _new_active_issue_binding(
        self,
        iter_num: int | None,
        *,
        allowed_refs: Iterable[int | str],
        lane_issue: int | str | None = None,
    ) -> ActiveIssueBinding:
        """Create the immutable Active-issue publisher for one Iteration or Lane.

        ``iter_num`` is ``None`` for a Lane contribution under Rolling
        dispatch (#219, ADR-0020): a contribution outlives any single round
        or session number, so its ``wrapper.issue.activated`` carries
        ``iter: null`` like every other Lane-scoped event, distinguished
        instead by ``lane_issue``.
        """

        def publish(ref: int | str, source: str, at: datetime) -> None:
            envelope = events_module.make_event(
                events_module.WRAPPER_ISSUE_ACTIVATED,
                run_id=self._writers.run_id,
                iter=iter_num,
                ts=at,
                issue=ref,
                activated_at="",
                binding_source=source,
            )
            envelope["activated_at"] = envelope["ts"]
            if lane_issue is not None:
                envelope["lane_issue"] = lane_issue
            self._emitter.dispatch(envelope)

        return ActiveIssueBinding(
            publish=publish,
            warn=lambda message: self._diag.warning("%s", message),
            allowed_refs=allowed_refs,
        )

    # -- iteration body ----------------------------------------------------

    async def _run_one_iteration(
        self, iter_num: int, *, holding_for_pin: bool = False,
        preserve_priority_lanes: bool = False,
        prepared_pickup: tuple[PoolCollection, SerialPickup] | None = None,
    ) -> tuple[str, int, int]:
        """Run one AFK Iteration and give back every **Lease** it took.

        ``holding_for_pin`` marks the serial Iteration the Rolling driver
        latched for the **Pin** (#430): a failed read of the Pin makes it bind
        nothing rather than the next candidate. A Pin it reads and skips (for
        example as **Blocked**) is passed over as in any Pickup.

        ``preserve_priority_lanes`` keeps the Priority exception's serial
        grant from consuming still-open Parallel-safe Priority work on base.

        The release is in a ``finally`` because a Lease must not outlive the
        Iteration that took it *however* that Iteration ends — returned,
        raised, or cancelled by a **Wind-down**. Leaving one behind would park
        its issue for a whole TTL while this Run, still alive, moved on
        (ADR-0033 §5.3). It cannot be guaranteed against ``SIGKILL``, which is
        the one case expiry is for.
        """
        try:
            return await self._iterate(
                iter_num, holding_for_pin=holding_for_pin,
                preserve_priority_lanes=preserve_priority_lanes,
                prepared_pickup=prepared_pickup,
            )
        finally:
            self._release_all_leases()

    async def _iterate(
        self, iter_num: int, *, holding_for_pin: bool = False,
        preserve_priority_lanes: bool = False,
        prepared_pickup: tuple[PoolCollection, SerialPickup] | None = None,
    ) -> tuple[str, int, int]:
        """Run a single AFK iteration.

        Returns:
            ``(outcome, commits_in_iter, auto_closures_in_iter)``.

            ``outcome`` is one of:

            * ``"continue"`` — iteration completed, loop should keep going.
            * ``"empty_pool"`` — AFK-ready pool was empty; clean exit 0.
            * one of the serial terminal outcomes (``all_skipped``,
              ``all_blocked``, the unresolved Pool) — the Pickup bound nothing.

            No outcome reports Strikes: they are charged to an issue, and the
            Run never stops on them (ADR-0070).

        OTel span tree: opens ``git_loopy.iteration`` for the entire body,
        with three children — ``git_loopy.collect_issues`` around the
        pool discovery, ``git_loopy.session`` around the SDK session
        lifecycle, and ``git_loopy.enforce_closures`` around the
        source-specific completion backstop. The empty-pool path emits
        only the partial subtree (no ``session`` / ``enforce_closures``
        spans); see
        ``tests/test_iteration_end_to_end.py::test_loop_emits_otel_span_tree_when_enabled``.
        """
        self._priority_lanes_deferred = False
        with telemetry.span(
            "git_loopy.iteration", iter=iter_num
        ) as iteration_span:
            iteration_started_at = datetime.now(timezone.utc)
            self._emit(
                events_module.WRAPPER_ITERATION_START,
                iter_num=iter_num,
                ts=iteration_started_at,
            )

            # 1) PR branch hygiene. A prior PR iteration may have run
            #     `gh pr checkout <N>` and left HEAD on the PR branch. The
            #     worktree is clean (the guard above just passed), so restore
            #     the captured base branch — otherwise this iteration's
            #     commits and `commits_between` accounting would land on the
            #     PR branch. Gated on `include_prs` so the default (issues-only)
            #     path is byte-for-byte unchanged and never touches branches.
            if self._include_prs and self._base_branch is not None:
                try:
                    on_branch = self._git.current_branch()
                except git_module.GitError as exc:
                    self._diag.warning(
                        "current_branch check failed: %s; skipping base "
                        "restore",
                        exc,
                    )
                    on_branch = None
                if on_branch is not None and on_branch != self._base_branch:
                    try:
                        self._git.switch(self._base_branch)
                        self._diag.info(
                            "restored base branch %s (iteration started on %s)",
                            self._base_branch,
                            on_branch,
                        )
                    except git_module.GitError as exc:
                        self._diag.warning(
                            "could not restore base branch %s: %s; "
                            "continuing on %s",
                            self._base_branch,
                            exc,
                            on_branch,
                        )

            # 2) Collect AFK-ready pool via the source.
            with telemetry.span("git_loopy.collect_issues"):
                collection = (
                    prepared_pickup[0] if prepared_pickup is not None
                    else self._source.collect_pool()
                )
            pool = list(collection.items)
            pool_refs: list[int | str] = [item.ref for item in pool]
            if self._live_pin is not None and self._live_pin not in pool_refs:
                # A complete read without the Pin spends it; an incomplete one
                # could not read it (#644).
                self.observe_pin_read(listed=False, complete=collection.complete)
            self._pin_unread = (
                self._live_pin is not None
                and self._live_pin not in pool_refs
                and not collection.complete
            )
            self._pin_lease_unread = False
            if self._pin_unread:
                self._note_pin_unread("tracker", "Pool read did not show the Pin and was incomplete")
            # Late-bind the iteration span's `issue` / `issues` attributes
            # now that we know the pool. `set_attribute` is no-op-safe so
            # this works whether OTel is enabled or not.
            if pool_refs:
                iteration_span.set_attribute("issue", pool_refs[0])
                iteration_span.set_attribute("issues", pool_refs)
            # Report what the discriminator dropped BEFORE the collection it
            # explains (#303), so a replay reads the exclusions and then the
            # Pool they were taken out of.
            self._report_pool_exclusions(collection, iter_num=iter_num)
            self._emit(
                events_module.WRAPPER_AFK_READY_COLLECTED,
                iter_num=iter_num,
                issues=pool_refs,
                excluded=len(collection.exclusions),
            )
            if preserve_priority_lanes and not holding_for_pin:
                lane_refs = {
                    item.ref for item in pool
                    if LABEL_PRIORITY in item.labels and LABEL_PARALLEL_SAFE in item.labels
                }
                self._priority_lanes_deferred = any(
                    item.ref in lane_refs
                    and self._priority_lane_eligible is not None
                    and self._priority_lane_eligible(PoolCandidate(
                        ref=item.ref, title=item.title, labels=tuple(item.labels),
                        blocked_by=item.blocked_by,
                    ))
                    for item in pool
                )
                if lane_refs:
                    self._diag.info(
                        "serial Priority turn leaves Parallel-safe Priority issues "
                        "to the Lane refill: %s", sorted(lane_refs, key=str),
                    )
                    pool = [item for item in pool if item.ref not in lane_refs]
            if holding_for_pin and self._pin_unread:
                return self._finish_unread_pin_iteration(iter_num)
            if not pool:
                if not confirms_empty_pool(
                    complete=collection.complete, remaining=len(pool)
                ):
                    # #541: a read that failed or stopped short found nothing
                    # *and proved nothing*, so it may not end the Run on the
                    # exit that means the backlog is finished.
                    return self._finish_unreadable_pool_iteration(iter_num)
                # Close the iteration cleanly so the snapshot lifecycle is
                # consistent even on the empty-pool path.
                self._finish_iteration(iter_num, outcome="empty_pool")
                return ("empty_pool", 0, 0)

            # 2a) Serial **Pickup** (#394, ADR-0032). The runner binds one
            #     issue *before* any session exists, taking the head of the
            #     §3.2 order `collect_pool` already put the Pool in. Until this
            #     slice the whole Pool went into one prompt and `PROMPT.md` told
            #     the agent to self-select, so list position was a rendering
            #     hint competing with an instruction to ignore it — an issue
            #     could be passed over indefinitely and nothing noticed.
            if prepared_pickup is None:
                pickup = await self._pick_active_issue(
                    pool, iter_num=iter_num, holding_for_pin=holding_for_pin
                )
            else:
                pickup = prepared_pickup[1]
                self._report_serial_pickup(pickup, iter_num=iter_num)
            if pickup.item is None and holding_for_pin and self._pin_unread:
                return self._finish_unread_pin_iteration(iter_num)
            if pickup.item is None:
                # Not the empty-Pool outcome, and it must not be reported as
                # one: there *was* work and none of it could be taken, which is
                # a Run going nowhere rather than a Run that is finished.
                return self._finish_unworked_iteration(iter_num, pickup)
            active = pickup.item
            resolution = self._routes[active.ref]
            model, reasoning_effort = resolution.model, resolution.reasoning_effort
            context_tier = resolution.context_tier
            iteration_span.set_attribute("issue", active.ref)
            issue_binding = self._new_active_issue_binding(
                iter_num, allowed_refs=(item.ref for item in pool)
            )
            issue_binding.bind(
                active.ref,
                source="serial_pickup",
                at=datetime.now(timezone.utc),
            )
            self._diag.info(
                "serial Pickup bound #%s (%s, position %d of %d)",
                active.ref,
                pickup.reason,
                pickup.position,
                len(pool),
            )
            # Preparation may outlive this Iteration, but never the Run.
            self._start_preparation_pass(pool, beside=active.ref)

            # 3) Build prompt (last-5 commits + the bound issue's block +
            #    prompt body). Exactly one issue: the agent is told which issue
            #    it is working and is not offered a menu.
            try:
                recent = self._git.recent_commits(5)
            except git_module.GitError as exc:
                self._diag.warning("recent_commits failed: %s; using empty prefix", exc)
                recent = []
            commits_block = _format_recent_commits(recent)
            issues_block = active.rendered_block
            prompt = (
                f"Previous commits: {commits_block} "
                f"Issues: {issues_block} {self._prompt_text}"
            )

            # 4) Capture pre_sha *after* the slow source-collection step so
            #    any commit that landed while we were enriching the pool
            #    isn't incorrectly attributed to this iteration.
            try:
                pre_sha = self._git.head_sha()
            except git_module.GitError as exc:
                self._diag.error("git head_sha failed: %s; aborting iteration", exc)
                await self._settle_preparation_pass()
                self._finish_iteration(
                    iter_num, outcome="no_progress", strike_ref=active.ref
                )
                return ("continue", 0, 0)

            # 5) Run the SDK session. How it ends is *data* (#403): the ending
            #    and, where there was a failure, its structured identity are
            #    resolved below rather than spent on a log line. AccountClient
            #    controls Run admission at the endpoint; finalization preserves
            #    the actual session record while exempting account failures
            #    from issue penalties and completion/publication backstops.
            send_timeout = self._config.send_timeout_seconds
            termination = session_outcome_module.SessionTermination.COMPLETED
            raised: session_outcome_module.SessionError | None = None
            operator_cancelled = False
            # The harness reports a refused call on the Event stream and lets the
            # session finish politely, so the `except` clauses below see nothing
            # at all in exactly the case worth explaining. The watch is what
            # reads it, joined to the Run's own observer rather than replacing it.
            session_watch = session_outcome_module.SessionOutcomeWatch()
            issue_git: git_module.GitClient | None = None
            new_commits: list[git_module.Commit] = []
            checkpoint_sha: str | None = None
            closures: list[Completion] = []
            sandbox_failed = False
            clone_branch = f"git-loopy/{self._writers.run_id}/serial/iteration-{iter_num}"
            with telemetry.span("git_loopy.session"):
                try:
                    path = (
                        git_module.issue_clone_root(self._git.common_git_dir())
                        / self._writers.run_id / "serial" / f"iteration-{iter_num}"
                    )
                    issue_git = self._git.add_issue_clone(
                        path, branch=clone_branch, base=pre_sha,
                    )
                    if self._issue_clone_setup is not None:
                        self._issue_clone_setup(path, active.ref)
                    async with IterationSession(
                        self._client,
                        config=self._config,
                        event_log=self._writers.event_log,
                        sinks=self._sinks,
                        run_id=self._writers.run_id,
                        iter_num=iter_num,
                        model=model,
                        reasoning_effort=reasoning_effort,
                        context_tier=context_tier,
                        working_directory=str(issue_git.root),
                        sandbox_policy=self._agent_sandbox_policy(issue_git.root),
                        issue_binding=issue_binding,
                        skill_exposure=self._skill_exposure,
                        profile_key=execution_profile_key(resolution.task_type_keys),
                        event_observer=_ChainedObserver(
                            observers=tuple(
                                observer
                                for observer in (
                                    self._session_observer,
                                    session_watch,
                                    self._harness_capacity_observer(
                                        issue=active.ref,
                                        model=model,
                                        effort=reasoning_effort,
                                        context_tier=context_tier,
                                        iter_num=iter_num,
                                    ),
                                )
                                if observer is not None
                            )
                        ),
                    ) as sdk_session:
                        try:
                            if self._stop_cancel_requested:
                                operator_cancelled = True
                            else:
                                agent_task = asyncio.create_task(
                                    sdk_session.send_and_wait(
                                        prompt, timeout=send_timeout
                                    ),
                                    name=f"git-loopy-iteration-{iter_num}-agent",
                                )
                                self._active_agent_task = agent_task
                                await agent_task
                        except asyncio.TimeoutError:
                            termination = (
                                session_outcome_module.SessionTermination.TIMED_OUT
                            )
                        except asyncio.CancelledError:
                            if not self._stop_cancel_requested:
                                raise
                            operator_cancelled = True
                        except Exception as exc:
                            # Contained exactly as before: the bookkeeping below
                            # still runs and the Iteration is accounted as
                            # no-progress. What changed is that the ending is
                            # now recoverable rather than only readable.
                            termination = (
                                session_outcome_module.SessionTermination.CRASHED
                            )
                            raised = session_outcome_module.SessionError.from_exception(
                                exc, origin="send"
                            )
                        finally:
                            self._active_agent_task = None
                except asyncio.CancelledError:
                    operator_cancelled = True
                    raise
                except Exception as exc:
                    sandbox_failed = isinstance(exc, SandboxError)
                    termination = session_outcome_module.SessionTermination.CRASHED
                    raised = session_outcome_module.SessionError.from_exception(
                        exc, origin="session_lifecycle"
                    )
                finally:
                    ending_error = session_error_for_control(session_watch, raised)
                    if issue_git is not None:
                        account_failed = self._account_affected(ending_error)
                        new_commits, checkpoint_sha, closures = self._finish_serial_clone(
                            issue_git, clone_branch, pre_sha, active, iter_num,
                            publish=not operator_cancelled and not sandbox_failed and not account_failed,
                            account_failed=account_failed,
                        )

            # 6) Account only for published clone commits, never unrelated
            #    changes on base or the clone's runner-authored Checkpoint. An
            #    account-failed session's clone work is counted but never
            #    published (§19.1, #676).
            # 7) Completion backstop — source-specific. Only PR advances are
            #    detected here. An issue is closed solely by the Orchestrator's
            #    own closure after publication (#918), already in ``closures``.
            #    Account health is not task completion: an account-affected
            #    issue stays protected until a fresh closing commit publishes.
            if self._account_affected(ending_error):
                self._account_issues.add(active.ref)
                if issue_git is None and new_commits:
                    self._account_base_issues.add(active.ref)
                self._diagnose_account_closure(active.ref)
            with telemetry.span("git_loopy.enforce_closures"):
                completions = [
                    *self._handle_completions_safely(
                        pool, [], leased_pool=True
                    ),
                    *closures,
                ]
            for closure in closures:
                self._release_account_protection(closure.ref)

            if issue_binding.active_ref is None:
                fallback = self._infer_active_binding(
                    pool, completions, new_commits
                )
                if fallback is not None:
                    ref, source = fallback
                    issue_binding.bind(
                        ref,
                        source=source,
                        at=iteration_started_at,
                    )

            for c in new_commits:
                self._emit(
                    events_module.WRAPPER_COMMIT_RECORDED,
                    iter_num=iter_num,
                    sha=c.sha,
                    subject=c.subject,
                    date=c.date,
                )

            for completion in completions:
                if getattr(completion, "kind", "issue") == "pr":
                    # A PR advance (head SHA moved). Different event so the
                    # renderer says "advanced PR #N" rather than
                    # "auto-closed #N"; still counted toward progress below.
                    self._emit(
                        events_module.WRAPPER_PR_ADVANCED,
                        iter_num=iter_num,
                        pr=completion.ref,
                        sha=completion.sha,
                        shas=list(completion.shas),
                    )
            auto_closures = sum(
                1
                for completion in completions
                if getattr(completion, "kind", "issue") != "pr"
            )
            pr_advances = len(completions) - auto_closures
            completion_count = len(completions)

            # 8) The clone was Checkpointed before import, after its agent
            #    commits were counted. Never Checkpoint the operator's checkout.

            # 9) Auto-push (ADR-0004, second half). Whenever this iteration
            #    produced new commits — agent commits (step 6) and/or the
            #    Checkpoint imported from the clone — push the current branch to its
            #    upstream so the work reaches the remote instead of piling up
            #    locally. Non-fatal: a missing remote/upstream, an auth failure,
            #    or a non-fast-forward warns and the loop carries on. Like the
            #    Checkpoint, a push is NOT Strike progress (it creates no commit).
            if self._serial_pushed:
                self._serial_pushed = False
            elif self._account_base_issues or active.ref in self._account_issues:
                self._diag.warning(
                    "account failure: withholding automatic base push; "
                    "commits and Checkpoint remain recoverable locally"
                )
            else:
                self._maybe_push(
                    iter_num,
                    new_commits,
                    checkpoint_sha,
                    active_ref=active.ref,
                    active_kind=active.kind,
                )

            # 10) Resolve this Iteration's ending; the ending charges its Strike.
            commits_in_iter = len(new_commits)
            checkpoints_in_iter = int(checkpoint_sha is not None)
            made_progress = did_iteration_make_progress(
                commits_in_iter,
                auto_closures,
                checkpoints_in_iter=checkpoints_in_iter,
                pr_advances_in_iter=pr_advances,
            )
            # The **Session outcome** (#403), resolved here because the ending is
            # a joint fact: how the session came back, and whether the Run
            # observed anything durable from it. `made_progress` is §6's own
            # predicate rather than a second notion of progress invented beside
            # it — a Run that scores an Iteration as productive must not describe
            # the same Iteration as having got nowhere.
            #
            # The watch's two detections (#405) are what make the remaining two
            # endings reachable: a turn with a filtered call, and an Agent that
            # declared its issue unworkable.
            session_ending = session_outcome_module.resolve_session_outcome(
                termination=termination,
                progressed=made_progress,
                error=ending_error,
                content_filtered=session_watch.content_filtered,
                no_more_tasks=session_watch.no_more_tasks,
            )
            # Recorded *before* the rollup closes (ADR-0070): the ending is what
            # charges the issue its **Strike**, so a rollup closed first would
            # report the issue's count as it stood before this Iteration's own.
            if not operator_cancelled:
                self._record_session_outcome(
                    active.ref, session_ending, iter_num=iter_num
                )

            # 11) Close the iteration snapshot, persist counters.
            self._finish_iteration(
                iter_num,
                strike_ref=active.ref,
                endings=(
                    {active.ref: session_ending.outcome}
                    if not operator_cancelled and session_ending.outcome is not None
                    else None
                ),
            )

            return ("continue", len(new_commits), completion_count)

    def _agent_sandbox_policy(self, issue_clone: Path) -> SandboxPolicy | None:
        if self._sandbox_settings is None:
            return None
        git_config = Path(os.environ.get("GIT_CONFIG_GLOBAL", str(Path.home() / ".gitconfig")))
        return SandboxPolicy(
            self._sandbox_settings,
            readwrite_paths=(str(issue_clone.resolve()),),
            readonly_paths=(
                str((self._git.common_git_dir() / "objects").resolve()),
                str(git_config.expanduser().resolve()),
            ),
        )

    def _closing_source(self, item: AfkReadyItem) -> sources_module.IssueClosing | None:
        """The source to close ``item`` through, or ``None`` when it closes nothing."""
        if item.kind != "issue" or not isinstance(item.ref, int):
            return None
        source = self._source
        return source if isinstance(source, sources_module.IssueClosing) else None

    def _close_published_issue(
        self,
        ref: int,
        commits: Sequence[git_module.Commit],
        published_sha: str,
        emit: Callable[..., None],
    ) -> Completion | None:
        """The Orchestrator's closure, once publication has landed (#918).

        Only the finishing commit's closing keyword says the issue is done; a
        partial commit (``Refs #N``) leaves it open. The tracker is re-read
        first, so an issue someone else closed is neither commented on nor
        counted. A close is verified by a re-read and retried once; a second
        failure emits ``wrapper.issue.close_failed`` with stage ``tracker``.
        ``emit`` stamps the caller's identity and the issue itself.
        """
        source = self._source
        if not isinstance(source, sources_module.IssueClosing):
            return None
        shas = tuple(c.sha for c in commits if ref in extract_close_refs(c.message))
        if not shas or not self._leased(ref, "issue close"):
            return None
        if source.issue_state(ref) == "CLOSED":
            return None
        comment = f"Published in {published_sha} and closed by the git-loopy Orchestrator."
        for _attempt in (1, 2):
            source.close_issue(ref, comment)
            if source.issue_state(ref) == "CLOSED":
                emit(
                    events_module.WRAPPER_ISSUE_CLOSED,
                    sha=published_sha,
                    shas=list(shas),
                )
                return Completion(ref=ref, sha=published_sha, shas=shas)
        self._diag.error(
            "issue #%s published in %s but the tracker would not close it", ref, published_sha
        )
        emit(
            events_module.WRAPPER_ISSUE_CLOSE_FAILED,
            stage="tracker",
            sha=published_sha,
            reason="the tracker did not report the issue closed after two attempts",
        )
        return None

    def _finish_serial_clone(
        self, clone: git_module.GitClient, branch: str, base: str,
        active: AfkReadyItem, iter_num: int, *, publish: bool, account_failed: bool = False,
    ) -> tuple[list[git_module.Commit], str | None, list[Completion]]:
        """Import durable serial work, then publish and close it (#918).

        Salvage never needs a Sandbox. For an issue the Orchestrator closes, a
        merge that conflicts or a push that cannot land publishes nothing: base
        is put back where it was, the branch is kept, and
        ``wrapper.issue.close_failed`` records stage ``publication``.

        Account health is not task completion (§19.1, #676). An account-failed
        session's work is imported and counted but never published. An issue an
        earlier account failure protects is merged onto local base without its
        own push until its clone carries a fresh closing commit for it; a later
        publication of other work carries that progress upstream, never closed.
        """
        closer = self._closing_source(active)

        def emit(event_type: str, **fields: Any) -> None:
            self._emit(event_type, iter_num=iter_num, issue=active.ref, **fields)

        def fail_publication(reason: str) -> tuple[list[git_module.Commit], None, list[Completion]]:
            self._diag.error("serial publication of #%s failed: %s", active.ref, reason)
            if closer is not None:
                emit(
                    events_module.WRAPPER_ISSUE_CLOSE_FAILED,
                    stage="publication",
                    reason=reason,
                )
            return [], None, []

        try:
            commits = clone.commits_between(base, clone.head_sha())
            checkpoint = self._maybe_checkpoint(iter_num, active.ref, git=clone)
            if clone.is_dirty() or clone.has_untracked():
                self._diag.error("serial Issue clone %s remains dirty; preserving it", clone.root)
                return [], None, []
            self._git.reclaim_issue_clone(
                # Published serial Checkpoints reach origin through the base auto-push.
                clone.root, branch=branch, checkpoint=not publish,
            )
            if account_failed:
                return commits, checkpoint, []
            if not publish or not self._leased(active.ref, "publication onto base", kind=active.kind):
                return [], None, []
            if closer is not None and closer.issue_state(active.ref) == "CLOSED":
                self._diag.warning(
                    "issue #%s was closed by someone else; publishing nothing", active.ref
                )
                return [], None, []
            pre_merge = self._git.head_sha()
            try:
                self._git.merge(branch)
            except git_module.GitError as exc:
                self._git.abort_merge()
                return fail_publication(f"merge onto base conflicted: {exc}")
            # No upstream means the local base is the whole publication. An issue
            # an earlier account failure protects gets no push of its own until its
            # clone carries a fresh closing commit (§19.1, #676).
            protected = active.ref in self._account_issues and not any(
                active.ref in extract_close_refs(commit.message) for commit in commits
            )
            if (
                closer is not None
                and not protected
                and (commits or checkpoint is not None)
                and self._git.upstream() is not None
            ):
                try:
                    self._git.push()
                except git_module.GitError as exc:
                    self._git.reset_hard(pre_merge)
                    return fail_publication(f"push did not land: {exc}")
                self._emit(events_module.WRAPPER_PUSH_RECORDED, iter_num=iter_num)
                self._serial_pushed = True
            try:
                self._git.delete_branch(branch)
            except git_module.GitError as exc:
                self._diag.warning("serial Issue clone branch cleanup failed: %s", exc)
            closures: list[Completion] = []
            if closer is not None and isinstance(active.ref, int):
                closure = self._close_published_issue(
                    active.ref, commits, self._git.head_sha(), emit
                )
                if closure is not None:
                    closures.append(closure)
            return commits, checkpoint, closures
        except git_module.GitError as exc:
            self._diag.error(
                "serial Issue clone %s could not be integrated; work preserved: %s",
                clone.root, exc,
            )
            return [], None, []

    def _maybe_checkpoint(
        self,
        iter_num: int,
        active_ref: int | str | None,
        *,
        git: git_module.GitClient | None = None,
    ) -> str | None:
        """Capture a dirty / untracked worktree in one Checkpoint commit.

        The runner-authored safety net of ADR-0004. If the worktree has any
        uncommitted tracked change (:func:`git.is_dirty`) or any untracked,
        non-ignored file (:func:`git.has_untracked`), stage everything
        (``git add -A``, honouring ``.gitignore``) and make a single
        **close-keyword-free** Checkpoint commit attributed to the Active issue
        (so the auto-close backstop never fires on it), then emit
        ``wrapper.checkpoint.recorded``.

        Every git interaction is wrapped: a missing remote, an empty index, or
        any other :exc:`git.GitError` warns and returns ``None`` rather than
        aborting the run, so a clean tree, a non-repo, and a local-only repo all
        complete normally.

        Returns:
            The new Checkpoint commit SHA, or ``None`` when nothing was
            captured (clean tree) or the Checkpoint could not be made.
        """
        checkpoint_git = self._git if git is None else git
        try:
            dirty = checkpoint_git.is_dirty()
            untracked = checkpoint_git.has_untracked()
        except git_module.GitError as exc:
            self._diag.warning(
                "checkpoint dirty-check failed: %s; skipping checkpoint", exc
            )
            return None
        if not (dirty or untracked):
            return None

        try:
            checkpoint_git.add_all()
            sha = checkpoint_git.commit(checkpoint_message(active_ref))
        except git_module.GitError as exc:
            self._diag.warning(
                "checkpoint commit failed: %s; continuing without it", exc
            )
            return None

        self._emit(
            events_module.WRAPPER_CHECKPOINT_RECORDED,
            iter_num=iter_num,
            sha=sha,
            issue=active_ref,
        )
        self._diag.info(
            "recorded checkpoint %s (attributed to %s)", sha, active_ref
        )
        return sha

    # -- serial Pickup -----------------------------------------------------

    def _resolve_route(
        self, item: AfkReadyItem, *, warn: Callable[[str], None]
    ) -> RoutingResolution:
        """The **Routing resolution** one **Pickup** binds this candidate with.

        The single seam both Pickups — a serial **Iteration**'s and a **Lane**'s
        — resolve through, so an escalated issue is escalated wherever it is
        next picked up rather than only in the mode that stalled it. A silent
        no-progress **Lane** is never auto-resolved and its issue is only ever
        re-taken by a later serial round, so a per-mode rule would put the
        escalation on the side of the boundary that cannot act on it.

        Escalation is **one rung and one lookup** on top of ordinary routing,
        deliberately: the rung is resolved by re-running the same pure resolver
        with the ledger's pair, so a routed, a default and an escalated pair are
        gated by identical code (§14) instead of the escalated one taking a path
        of its own. The ordinary resolution runs first and keeps ``warn``, so an
        escalated Pickup still says its issue carries conflicting ``task-type:``
        labels; the escalated re-resolve takes no sink because a supplied rung
        skips label selection entirely and has no advisory to raise.

        **The no-op rule.** When the rung gates to the pair this issue would
        have run on anyway — ``planning`` already routes to the rung by design
        (ADR-0035) — nothing escalated, and the record says so: the **Routing
        source** stays the one that chose the pair. The comparison is between
        *gated* pairs rather than authored ones, because an effort the model
        rejects is dropped and two different authored pairs can arrive at one
        real pair. What still changes is the **lifecycle position**: this is the
        issue's second attempt whether or not there was anywhere to escalate
        to, and source and position are separate axes precisely so that a
        same-pair retry stays tellable from an escalated one.

        Under the Dynamic policy, an unpinned default is only a placeholder.
        An explicit rung equal to that placeholder still suppresses selection.

        **The position comes from the Attempt lifecycle, not from the rung**
        (#412). Both ledgers read the same ending, but only the lifecycle sees
        every ending — a crash retries the issue on the pair it already had, and
        a position derived from the rung would report that second attempt as a
        first one. It is asked once, before either branch, so the escalated and
        the unescalated resolution state the same fact about the same issue.
        """
        routed = resolve_iteration_model(self._config, item.labels, warn=warn)
        position = self._attempts.lifecycle_position(item.ref)
        rung = self._escalation.owed(item.ref)
        if rung is None:
            if position is routed.lifecycle_position:
                return routed
            return dataclass_replace(routed, lifecycle_position=position)
        escalated = resolve_iteration_model(
            self._config,
            item.labels,
            lifecycle_position=position,
            escalated_pair=rung,
        )
        dynamic_placeholder = (
            self._config.route_policy is RoutePolicy.DYNAMIC
            and not static_route_applies(routed)
        )
        if not dynamic_placeholder and (escalated.model, escalated.reasoning_effort) == (
            routed.model,
            routed.reasoning_effort,
        ):
            return dataclass_replace(routed, lifecycle_position=position)
        self._diag.info(
            "issue #%s escalated to %s @ %s after a no-progress session",
            item.ref,
            escalated.model,
            escalated.reasoning_effort,
        )
        return escalated

    async def _classify_at_pickup(
        self, item: AfkReadyItem, *, routed: RoutingResolution,
        parallel_required: bool = False,
    ) -> tuple[AfkReadyItem, RoutingResolution]:
        try:
            if self._preparation is not None:
                await self._preparation.prioritize(item.ref)
                current = await asyncio.to_thread(
                    self._source.refresh_for_preparation, item,
                    report_failure=not (parallel_required and item.ref == self.live_pin),
                )
                if current.outcome != PICKUP_VALIDATED:
                    self._preparation.take(item.ref)
                    if current.outcome == PICKUP_UNAVAILABLE:
                        raise _CandidateUnread(
                            f"current candidate eligibility {current.outcome}",
                            read=current.unread_source or "tracker",
                            detail=current.reason,
                        )
                    raise DynamicRouteUnavailable(f"current candidate eligibility {current.outcome}")
                assert current.item is not None
                item = current.item
                if parallel_required and LABEL_PARALLEL_SAFE not in item.labels:
                    raise DynamicRouteUnavailable("candidate is no longer parallel-safe")
                try:
                    routed = self._resolve_route(item, warn=self._diag.warning)
                except TaskTypeError as exc:
                    raise DynamicRouteUnavailable(f"current Task type refused: {exc}") from exc
            return await self._classify_pickup(
                item, routed=routed, on_execution_host=parallel_required
            )
        finally:
            if self._preparation is not None:
                await self._preparation.finish_pickup(item.ref)

    async def _classify_pickup(
        self,
        item: AfkReadyItem,
        *,
        routed: RoutingResolution,
        on_execution_host: bool = False,
    ) -> tuple[AfkReadyItem, RoutingResolution]:
        """Read ``item``'s **Task type** off its own content, then re-route on it.

        The **Task-type classifier**'s one production call site (#409, ADR-0029),
        shared by both Pickups for the reason :meth:`_resolve_route` is: an issue
        admitted after the last hand-labelling pass carries no ``task-type:``
        label in *either* mode, and a classifier wired to one of them would leave
        the other permanently on the **Default pair**.

        It runs **after** the candidate is bound, never over the Pool. Admission
        is what decides *which* issue is worked and it decides that from what the
        tracker says; classification only ever changes what the issue *costs*, so
        classifying a candidate the walk then passed over would spend an **AI
        Credit** on an issue this Iteration does not work. That ordering costs a
        second call to the pure resolver on the one issue that gained a label,
        and buys the guarantee that the Run pays for exactly the classifications
        it uses.

        The re-resolution goes through :meth:`_resolve_route` rather than
        patching the pair onto ``routed``, so an inferred label and a
        hand-written one are gated, escalated and provenanced by identical code —
        which is the whole of what "indistinguishable in effect" means once the
        label exists.

        Args:
            item: The bound candidate.
            routed: What :meth:`_resolve_route` already resolved for ``item`` as
                the tracker had it. Kept as the answer wherever classification
                changes nothing, so an inert or already-labelled Pickup is
                byte-for-byte what it was before this seam existed.

        Returns:
            The item to work and the **Routing resolution** to work it on.

        Raises:
            DynamicRouteUnavailable: When this Run selected the **Dynamic
                route** and no Static route can be established within the
                authorized classification limits, or the required selector
                cannot elect a route (#561). Raised rather than
                returned because there is no second answer to return: AC11
                forbids the stale, default and cheaper-selector fallbacks, so
                the only honest outcome is that this issue is not worked this
                time. Classification itself still never raises — a failure to
                acquire a *label* costs the issue nothing.
        """
        if (
            self._config.route_policy is RoutePolicy.DYNAMIC
            and not self._config.routing_suppressed
            and self._dynamic_routing is None
        ):
            task_type_labelled = item
        else:
            task_type_labelled = await self._labelled_for_routing(item)
        if isinstance(task_type_labelled, RoutingUnavailable):
            raise _routing_refusal(task_type_labelled.reason, detail=task_type_labelled.detail)
        resolution = routed
        if task_type_labelled is not item:
            try:
                resolution = self._resolve_route(
                    task_type_labelled, warn=lambda _message: None
                )
            except TaskTypeError as exc:
                self._diag.warning(
                    "issue #%s: inferred task type did not re-route (%s); keeping "
                    "the pair its Pickup admitted it on",
                    item.ref,
                    exc,
                )
                task_type_labelled = item
            else:
                self._diag.info(
                    "issue #%s classified as %s; routed to %s @ %s",
                    task_type_labelled.ref,
                    ", ".join(resolution.task_type_keys) or "nothing",
                    resolution.model,
                    resolution.reasoning_effort,
                )
        self._require_route_selector(resolution)
        labelled = await self._bump_classifier.labelled(task_type_labelled)
        return labelled, await self._bound_route(
            labelled, resolution, on_execution_host=on_execution_host
        )

    def _require_route_selector(self, resolution: RoutingResolution) -> None:
        """Uncovered Dynamic work needs a selector, never a placeholder default."""
        if (
            self._config.route_policy is RoutePolicy.DYNAMIC
            and not self._config.routing_suppressed
            and self._dynamic_router is None
            and not static_route_applies(resolution)
        ):
            raise DynamicRouteUnavailable(
                RoutingUnavailableReason.PREREQUISITE_MISSING.value
            )

    async def _bound_route(
        self,
        item: AfkReadyItem,
        resolution: RoutingResolution,
        *,
        on_execution_host: bool = False,
    ) -> RoutingResolution:
        """Settle this **Pickup**'s route and remember it as the attempt's own.

        One seam for both halves, because they are one moment: the Pickup is the
        only thing that knows which route the session below will run on, and the
        ending that eventually arrives has no business re-deriving it. Wrapping
        :meth:`_routed_dynamically` rather than living inside it is deliberate —
        a **Static route** returns from there untouched, and a stalled Static
        route is evidence about its own pair exactly as an elected one is.

        Nothing is recorded for a route that could not be settled: the
        refusal propagates, and an attempt that never opened a session is not an
        attempt to have evidence about (AC4).
        """
        resolved = await self._routed_dynamically(item, resolution)
        resolved = self._record_static_dial(
            resolved, on_execution_host=on_execution_host
        )
        self._attempt_evidence.bound(item.ref, resolved)
        return resolved

    def _record_static_dial(
        self, resolution: RoutingResolution, *, on_execution_host: bool = False
    ) -> RoutingResolution:
        """Record the dial fact the harness that will execute already observed.

        The resolver stays pure: this caller did the I/O, at preflight, and
        only attaches the fact for the model the Pickup actually named. An
        unselected policy has no listing. A Dynamic election already encodes
        no dial as a null effort under its own source, so it is left alone.
        A default pair is still a Static route: ``static_route_applies``
        answers a different question (whether Dynamic may spend a selector),
        and excluding it would leave the common unlabelled Pickup unobserved.
        A model the listing does not name gets no fact — absence is not a
        no-dial claim, and a model name is not one either.

        A Lane session runs on the executing host, so its fact comes from
        that host's report. A serial session still runs here, so it keeps
        the local listing even when the two disagree.
        """
        if self._config.route_policy is RoutePolicy.UNSELECTED:
            return resolution
        if resolution.source is RoutingSource.DYNAMIC:
            return resolution
        capabilities = self._static_capabilities
        if (
            on_execution_host
            and self._host_capabilities is not None
            and self._config.execution_host
            != execution_host_module.LOCAL_EXECUTION_HOST_PLACEMENT
        ):
            capabilities = self._host_capabilities
        if capabilities is None or resolution.model is None:
            return resolution
        capability = capabilities.get(resolution.model)
        if capability is None:
            return resolution
        if resolution.effort_configurable is capability.effort_configurable:
            return resolution
        return dataclass_replace(
            resolution, effort_configurable=capability.effort_configurable
        )

    def _verified_context_capacity(
        self,
        resolution: RoutingResolution,
        *,
        issue: int | str,
        on_execution_host: bool,
    ) -> int | None:
        """Full prompt capacity for this model and tier, or unverified absence.

        A Dynamic session uses the listing that just authorized that issue.
        A Static Lane reads the executing host's report; a serial Static
        session still runs here. A tier name is not a capacity, and a missing
        listing is not zero.
        """
        if resolution.model is None:
            return None
        if resolution.source is RoutingSource.DYNAMIC:
            router = self._dynamic_router
            if router is None:
                return None
            return router.verified_context_capacity(
                issue, resolution.model, resolution.context_tier
            )
        capabilities = self._static_capabilities
        if (
            on_execution_host
            and self._host_capabilities is not None
            and self._config.execution_host
            != execution_host_module.LOCAL_EXECUTION_HOST_PLACEMENT
        ):
            capabilities = self._host_capabilities
        if capabilities is None:
            return None
        capability = capabilities.get(resolution.model)
        if capability is None:
            return None
        capacity = capability.tier_capacities.get(resolution.context_tier)
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 0:
            return None
        return capacity

    async def _propose_task_type(
        self, pair: ClassifierPair, item: AfkReadyItem
    ) -> str | None:
        """Admit and meter each actual classification, never a cached label read."""
        on_credits = (
            None if self._dynamic_routing is None
            else self._dynamic_routing.admission_ledger.observe_credits
        )
        meter = RoutingCostMeter(self._session_observer, on_routing_credits=on_credits)
        proposer = SessionTaskTypeProposer(
            client=self._auxiliary_client,
            config=self._config,
            event_log=self._writers.event_log,
            sinks=self._sinks,
            run_id=self._writers.run_id,
            working_directory=None,
            send_timeout_seconds=self._config.send_timeout_seconds,
            skill_exposure=self._skill_exposure,
            cost_meter=meter,
            warn=self._diag.warning,
        )

        async def call() -> SelectorCallResult:
            try:
                output = await proposer(pair, item)
            except asyncio.CancelledError:
                reported = meter.reported_routing_credits
                credits = meter.drain()
                raise RoutingCallCancelled(
                    credits, reported,
                ) from None
            reported = meter.reported_routing_credits
            credits = meter.drain()
            return SelectorCallResult(
                output=output, routing_credits=credits,
                reported_routing_credits=reported,
            )

        if self._dynamic_routing is None:
            return await proposer(pair, item)
        result = await self._dynamic_routing.admission_ledger.classify(call)
        if isinstance(result, RoutingUnavailable):
            self._classification_denials[item.ref] = result
            return None
        assert result.output is None or isinstance(result.output, str)
        return result.output

    async def _labelled_for_routing(
        self, item: AfkReadyItem
    ) -> AfkReadyItem | RoutingUnavailable:
        self._classification_denials.pop(item.ref, None)
        labelled = await self._classifier.labelled(item)
        return self._classification_denials.pop(item.ref, None) or labelled

    async def _routed_dynamically(
        self, item: AfkReadyItem, resolution: RoutingResolution
    ) -> RoutingResolution:
        """Elect this issue's route from live evidence, or refuse it outright.

        The last step of a **Pickup**, and deliberately the last: it runs after
        classification so the **Task type** it assesses is settled (AC5), and
        before the Pickup Event so the record publishes the route the session
        below is actually built with.

        **A Static route still wins.** AC5 keeps the selector away from a Task
        type the operator routed, an explicit flag or environment pin, and a
        configured **Escalation rung** — :func:`static_route_applies` is where
        that list lives, so the rule reads the same here as it does on the
        record. Those are the routes ``resolve_run_routing_preflight`` already
        verified against the harness, so the two halves cover the Run between
        them with no gap and no overlap.

        **Prepare then bind, both here.** The router's own two phases are what
        AC8's "current evidence/eligibility checks at preparation and Pickup"
        asks for: ``prepare`` assesses and takes no Lease, and ``bind`` re-reads
        both sources and only buys a second selector call when the verified
        inputs actually changed.

        **A proposal prepared ahead binds here, or is discarded here** (#566).
        Where **Routing preparation** already assessed this issue and its
        proposal is still live, ``bind`` is handed *that* proposal — and does
        exactly what it does for one prepared a line earlier: re-reads both
        sources, compares the relevant input identity, and reassesses only what
        moved. So the Pickup stays authoritative and preparation saves a
        selector call and nothing else. A proposal the desk will not hand over,
        or that the router then refuses as stale or unrecognised, falls through
        to a fresh assessment rather than failing the Pickup: preparing ahead
        is an optimisation on top of a Pickup that still works without it, and
        starting work on a stale proposal is the one thing ADR-0057 rules out
        flatly.

        **A later attempt is the same call with more evidence** (#562). What
        earlier attempts ran on and how they ended rides the request beside the
        issue text, so a permitted retry reassesses rather than inheriting a
        fixed rung — and a proposal prepared before an ending cannot survive it,
        because the ending is part of the identity the router revalidates
        against (AC7).

        **A later Run revalidates rather than re-electing** (#565). Where this
        clone's own Run logs already record a decision whose verified inputs
        still match, ``rebind`` re-reads both live sources and reuses it
        without buying a selector call; where they do not, it decides again
        through the same admission ledger. The history is consulted *after* the
        Static-route check above, because an operator's instruction is not
        something a cache may participate in either.
        """
        router = self._dynamic_router
        self._require_route_selector(resolution)
        if router is None or static_route_applies(resolution):
            return resolution
        request = self._routing_request(item, resolution)
        decision = await self._bound_dynamic_decision(item, request, router)
        if isinstance(decision, RoutingUnavailable):
            raise _routing_refusal(decision.reason, detail=decision.detail)
        self._diag.info(
            "issue #%s %s to %s @ %s (%s): %s",
            item.ref,
            "dynamically revalidated" if decision.reused else "dynamically routed",
            decision.route.model,
            decision.route.reasoning_effort,
            decision.route.context_tier,
            decision.summary,
        )
        return resolve_iteration_model(
            self._config,
            item.labels,
            lifecycle_position=resolution.lifecycle_position,
            dynamic_route=(
                decision.route.model,
                decision.route.reasoning_effort,
                decision.route.context_tier,
            ),
        )

    async def _bound_dynamic_decision(
        self,
        item: AfkReadyItem,
        request: RoutingRequest,
        router: DynamicRouter,
    ) -> DynamicRouteDecision | RoutingUnavailable:
        """Bind this Pickup's route from whichever assessment is available.

        The precedence is the order the three cost the Run. A proposal this
        Run already prepared is spent credit — discarding it would buy a second
        assessment of inputs that have not moved. A **Reusable route** from an
        earlier Run costs nothing either. A fresh prepare-and-bind is what is
        left, and is what every Pickup did before preparation existed.
        """
        prepared = None if self._preparation is None else self._preparation.take(
            item.ref
        )
        if prepared is not None:
            decision = await router.bind(prepared, request)
            if not isinstance(decision, RoutingUnavailable):
                return decision
            if decision.reason not in _DISCARDABLE_PROPOSAL_REFUSALS:
                return decision
            self._diag.info(
                "issue #%s: prepared route was %s at its Pickup; assessing again",
                item.ref,
                decision.reason.value,
            )
        reusable = self._reusable_routes_for(item.ref)
        if reusable:
            return await router.rebind(reusable, request)
        proposal = await router.prepare(request)
        if isinstance(proposal, RoutingUnavailable):
            return proposal
        assert isinstance(proposal, RoutingProposal)
        return await router.bind(proposal, request)

    def _routing_request(
        self, item: AfkReadyItem, resolution: RoutingResolution
    ) -> RoutingRequest:
        """This issue's assessment input, built the one way (#561, #566).

        Shared by the **Pickup** and by **Routing preparation** rather than
        written at each, because the two have to produce the *same* request for
        an unchanged issue: the relevant input identity is what decides whether
        a prepared proposal binds without a second selector call, and two
        builders is two chances for it to differ over nothing.
        """
        return build_routing_request(
            rendered_block=item.rendered_block,
            issue_ref=item.ref,
            task_type=_assessed_task_type(resolution),
            lifecycle_position=resolution.lifecycle_position.value,
            prior_attempts=self._attempt_evidence.prior_attempts(item.ref),
            feedback_loops=_declared_feedback_loops(self._git.root),
            measured=_declared_measured_routing(self._git.root),
            work_context_tier=(
                self._config.context_tier if self._config.context_tier_override else None
            ),
        )

    def _start_preparation_pass(
        self, pool: Sequence[AfkReadyItem], *, beside: int | str | None
    ) -> None:
        """Begin preparing the rest of the Pool beside the bound **Pickup**.

        Fire-and-remember rather than awaited, which is the entire point: the
        caller has already bound work or is draining Lanes for serial work, and
        AC1 asks for the other eligible candidates to be prepared *within* the
        configured concurrency and allowance rather than before the work.
        Settled at Run shutdown, never by an Iteration waiting for the tail.
        """
        if self._preparation is None:
            return
        if self._preparation_pass is not None:
            if not self._preparation_pass.done():
                return
            self._preparation_pass.result()
        self._preparation_pass = asyncio.create_task(
            self.prepare_ahead(
                [item for item in pool if item.ref != beside],
            ),
            name=f"git-loopy-route-preparation-{beside}",
        )

    async def _settle_preparation_pass(self) -> None:
        """Cancel and join preparation before the Run closes its event log."""
        pass_task, self._preparation_pass = self._preparation_pass, None
        if pass_task is None:
            return
        pass_task.cancel()
        try:
            await pass_task
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001 - never worth an Iteration
            self._diag.warning("route preparation pass failed: %s", exc)

    async def prepare_ahead(self, candidates: Sequence[AfkReadyItem]) -> None:
        """Prepare proposals for eligible candidates behind the next **Pickup**.

        The producer half of #566, called beside already-bound work or while
        Lanes drain for serial-required work. Preparation runs beside useful
        work, never as a prerequisite for starting an unrelated session.

        ``candidates`` arrives in the **Pool**'s own order and is filtered, not
        reordered — and it arrives already without whatever the caller is
        working, because *that* is the one exclusion only the caller can make:
        a serial **Iteration** has a single bound Pickup and a rolling driver
        has every reserved **Lane**. Two more are dropped here, each because
        preparing it would spend a classifier or selector call on work this Run
        cannot take: a candidate the **Attempt lifecycle** has already defeated,
        and one whose **Readiness** is not established. That filter asks the
        same questions serial ``admit`` asks and asks them *again* rather than
        remembering an answer — a blocker can close between a Pickup and this
        call.

        Nothing here may reach the Run: preparing ahead is an optimisation, and
        an exception from it would fail an Iteration that needs nothing from it.
        """
        desk = self._preparation
        if desk is None or desk.halted:
            return
        eligible: list[AfkReadyItem] = []
        for item in candidates:
            if self._attempts.defeated_by(item.ref) is not None:
                continue
            try:
                verdict = self._source.readiness(item)
            except Exception as exc:  # noqa: BLE001 - a read is never worth a Run
                self._diag.warning(
                    "route preparation could not read readiness for issue #%s: "
                    "%s; leaving it to its own Pickup",
                    item.ref,
                    exc,
                )
                continue
            if not verdict.admissible:
                continue
            eligible.append(item)
        if not eligible:
            return
        try:
            await desk.prepare_ahead(eligible)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - see the docstring
            self._diag.warning("route preparation pass failed: %s", exc)

    async def _prepare_route(
        self, item: AfkReadyItem, *, priority_parallel_safe: bool | None = None
    ) -> PreparedRoute:
        """Prepare one eligible candidate's proposal, or say why there is none.

        The order is AC3's, exactly: a missing **Task type** is classified
        *first*, because whether an operator's **Static route** applies is a
        question about the settled type and cannot be asked before it; and the
        static check comes *before* any selector call, because a route the
        operator wrote down needs no assessment and must not buy one.

        Three of the four outcomes cost no **Route selector** call, and they
        are kept apart rather than collapsed into "not proposed" because an
        operator reading them is owed the difference: their own static route,
        a **Reusable route** this issue's Pickup will revalidate for free, and
        routing that could not propose at all.
        """
        router = self._dynamic_router
        if router is None:  # pragma: no cover - the desk exists only with one
            return PreparedRoute(ref=item.ref, outcome=PreparationOutcome.UNAVAILABLE)
        current = await asyncio.to_thread(self._source.refresh_for_preparation, item)
        if current.outcome != PICKUP_VALIDATED:
            return PreparedRoute(
                ref=item.ref,
                outcome=PreparationOutcome.UNAVAILABLE,
                detail=f"current candidate eligibility {current.outcome}; no routing call",
                retryable=current.outcome == PICKUP_UNAVAILABLE,
            )
        assert current.item is not None
        item = current.item
        if priority_parallel_safe is not None and (
            LABEL_PRIORITY not in item.labels
            or (LABEL_PARALLEL_SAFE in item.labels) != priority_parallel_safe
        ):
            return PreparedRoute(
                ref=item.ref, outcome=PreparationOutcome.UNAVAILABLE,
                detail="current candidate changed its Priority scheduling class",
            )
        if self._attempts.defeated_by(item.ref) is not None:
            return PreparedRoute(
                ref=item.ref, outcome=PreparationOutcome.UNAVAILABLE,
                detail="Attempt lifecycle no longer admits this candidate",
            )
        labelled = await self._labelled_for_routing(item)
        if isinstance(labelled, RoutingUnavailable):
            return PreparedRoute(
                ref=item.ref,
                outcome=PreparationOutcome.UNAVAILABLE,
                reason=labelled.reason,
                detail=labelled.reason.value,
                retryable=True,
            )
        try:
            resolution = self._resolve_route(labelled, warn=lambda _message: None)
        except TaskTypeError as exc:
            # The candidate's own labelling is broken. Its **Pickup** is where
            # that becomes a skip with a record; preparation only declines to
            # spend on it.
            return PreparedRoute(
                ref=item.ref,
                outcome=PreparationOutcome.UNAVAILABLE,
                detail=f"routing refused: {exc}",
            )
        if static_route_applies(resolution):
            return PreparedRoute(ref=item.ref, outcome=PreparationOutcome.STATIC)
        request = self._routing_request(labelled, resolution)
        cached = (
            self._preparation.peek(item.ref)
            if priority_parallel_safe is not None and self._preparation is not None
            else None
        )
        if cached is not None and cached.outcome is not PreparationOutcome.REUSABLE:
            if cached.proposal is None:
                if not cached.may_retry:
                    return PreparedRoute(
                        ref=item.ref, outcome=PreparationOutcome.UNAVAILABLE,
                        reason=cached.reason,
                        detail=cached.detail or "preparation already settled; leaving to Pickup",
                    )
            else:
                available = await router.proposal_available(cached.proposal, request)
                if isinstance(available, RoutingUnavailable):
                    return PreparedRoute(
                        ref=item.ref, outcome=PreparationOutcome.UNAVAILABLE,
                        reason=available.reason, detail=available.reason.value,
                    )
                if available:
                    return cached
            assert self._preparation is not None
            self._preparation.forget((item.ref,))
        reusable = self._reusable_routes_for(item.ref)
        if reusable:
            available = (
                await router.reusable_available(reusable, request)
                if priority_parallel_safe is not None else True
            )
            if isinstance(available, RoutingUnavailable):
                return PreparedRoute(
                    ref=item.ref, outcome=PreparationOutcome.UNAVAILABLE,
                    reason=available.reason, detail=available.reason.value,
                )
            if available:
                return PreparedRoute(ref=item.ref, outcome=PreparationOutcome.REUSABLE)
        proposal = await router.prepare(request)
        if isinstance(proposal, RoutingUnavailable):
            return PreparedRoute(
                ref=item.ref,
                outcome=PreparationOutcome.UNAVAILABLE,
                reason=proposal.reason,
                detail=proposal.reason.value,
            )
        return PreparedRoute(
            ref=item.ref,
            outcome=PreparationOutcome.PROPOSED,
            proposal=proposal,
        )

    def _emit_route_prepared(self, prepared: PreparedRoute) -> None:
        """Record what preparation reached, as a proposal and never a binding.

        Its own Event type rather than a field on ``wrapper.routing.resolved``,
        because the two answer different questions with different cardinality
        and different authority: the resolution is what a session ran on, this
        is what was assessed in advance for an issue that may never be worked.
        A reader that could not tell them apart would show a **Pool** of
        prepared issues as a Pool of routed ones.
        """
        proposal = prepared.proposal
        evidence = None if proposal is None else proposal.work_evidence
        selector = None if proposal is None else proposal.selector
        usage = (
            proposal.usage if proposal is not None
            else self._dynamic_router.usage if self._dynamic_router is not None
            else None
        )
        self._emit(
            events_module.WRAPPER_ROUTING_PREPARED,
            iter_num=None,
            issue=prepared.ref,
            state=prepared.outcome.value,
            proposal_id=None if proposal is None else proposal.proposal_id,
            model=None if proposal is None else proposal.route.model,
            effort=None if proposal is None else proposal.route.reasoning_effort,
            context_tier=None if proposal is None else proposal.route.context_tier,
            summary=None if proposal is None else proposal.summary,
            reason=None if prepared.reason is None else prepared.reason.value,
            detail=prepared.detail,
            prepared_at=(
                None
                if proposal is None
                else events_module.format_timestamp(proposal.prepared_at)
            ),
            valid_until=(
                None
                if proposal is None
                else events_module.format_timestamp(proposal.valid_until)
            ),
            relevant_input_identity=(
                None if proposal is None else proposal.relevant_input_identity
            ),
            routing_credits=(
                None if usage is None else str(usage.routing_credits)
            ),
            selector_attempts=(
                None if usage is None else usage.selector_attempts
            ),
            classification_attempts=None if usage is None else usage.classification_attempts,
            selector_model=None if selector is None else selector.model,
            selector_effort=None if selector is None else selector.reasoning_effort,
            selector_context_tier=None if selector is None else selector.context_tier,
            evidence_source=None if evidence is None else evidence.source_identity,
            source_model_identity=(
                None if evidence is None else evidence.source_model_identity
            ),
            evidence_retrieved_at=(
                None if proposal is None
                else events_module.format_timestamp(proposal.evidence_retrieved_at)
            ),
            capabilities_retrieved_at=(
                None if proposal is None
                else events_module.format_timestamp(proposal.capabilities_retrieved_at)
            ),
            measurement_at=(
                None if evidence is None or evidence.measurement_at is None
                else events_module.format_timestamp(evidence.measurement_at)
            ),
            benchmark_version=None if evidence is None else evidence.benchmark_version,
            conditions=None if evidence is None else evidence.conditions,
            routing_overshot=None if usage is None else usage.overshot,
        )

    def _reusable_routes_for(self, ref: int | str) -> tuple[ReusableRoute, ...]:
        """What this clone's earlier Runs already decided about ``ref`` (#565).

        Derived once per Run and kept, because the answer cannot change while
        the Run is in progress: the only writer of new routing records is this
        Run, and this Run's own log is deliberately excluded — its decisions
        are already in front of it in memory, and a half-flushed line is a
        corrupt record rather than a reusable one.

        A history that could not be read is *diagnosed and then treated as
        empty* (AC4). Electing afresh is always available, costs a selector
        call, and is what every Run before reuse existed already did — so a
        torn log is a thing to report, not a thing to fail a **Pickup** over.
        """
        if self._reusable_routes is None:
            log_path = self._writers.event_log.path
            self._reusable_routes = read_reusable_routes(
                log_path.parent, exclude=log_path
            )
            diagnosis = self._reusable_routes.diagnosis
            if diagnosis is not None:
                self._diag.warning("reusable routing history: %s", diagnosis)
        return self._reusable_routes.for_issue(ref)

    async def _record_dynamic_route(self, decision: DynamicRouteDecision) -> bool:
        """Persist one **Dynamic route**'s provenance before any work starts.

        The router's recorder port, and the whole of AC9's "persist local
        decision provenance before work": ``bind`` calls this and refuses the
        route under ``recorder_failed`` when it answers ``False``, so a route
        whose provenance could not be written never reaches a session. That
        ordering is the point — provenance written afterwards is provenance
        that is missing exactly when the Run died mid-decision.

        A second Event rather than more columns on ``wrapper.pickup.bound``,
        which is the opposite of the call #407 made for the **Routing
        resolution** and for the opposite reason: the resolution *is* the
        Pickup's own outcome, while this is the audit behind it — which
        evidence, retrieved when, assessed by which selector, at what cost.
        Folding it in would describe one Pickup twice and would have nowhere to
        put a decision the Pickup then refuses.
        """
        try:
            self._emit(
                events_module.WRAPPER_ROUTING_RESOLVED,
                iter_num=None,
                require_persistence=True,
                **routing_provenance_payload(decision),
            )
        except Exception as exc:
            self._diag.error("dynamic route provenance not recorded: %s", exc)
            return False
        return True

    async def _pick_active_issue(
        self,
        pool: list[AfkReadyItem],
        *,
        iter_num: int | None,
        holding_for_pin: bool = False,
    ) -> SerialPickup:
        """Bind one **Active issue** out of the ordered **Pool** (#394).

        The **Pickup** a serial **Iteration** did not have until ADR-0032. The
        Pool arrives in Wrapper contract §3.2 order — sequence is decided at the
        read (:func:`git_loopy.sources.in_selection_order`), never here — so
        this walks it front to back and takes the first candidate it can admit.

        **Admission is where the Routed pair resolves**, which is the only place
        it can: the pair is what the session below is constructed with, and a
        pair resolved after the session started would be a pair the session did
        not run on. It is also what makes a routing refusal a *skip* rather than
        a raise. A **Lane** may raise on one, because releasing its reservation
        leaves the candidate for another Lane to pick up; a serial Iteration has
        no other Lane, so raising would end a whole Run over a single
        mistyped ``task-type:`` label while other work sat eligible behind it.
        §7 settles it: selection is unattended and never blocks, so a candidate
        it cannot take, it passes over.

        The resolved pairs land in :attr:`_routes` rather than in the return
        value because :func:`~git_loopy.serial_pickup.pick_serial` is pinned
        pure — it decides *which* issue, and what that issue costs to run is the
        loop's business.

        **What the pair is allowed to be is ADR-0037's decision, and it is now
        the pair itself.** The resolution happens unconditionally, because that
        is what validates the candidate's ``task-type:`` labels and what turns a
        bad one into a skip; and what it resolves to is what the session below is
        constructed with, in serial exactly as in Parallel.
        :func:`~git_loopy.routing_scope.routing_in_force` is still where that is
        decided, and it now answers ``True`` in both — see that module for the
        reversal and why the reason it replaced had already been falsified.

        **Classification sits between the walk and the record** (#409). The
        walk admits from the labels the tracker has; :meth:`_classify_at_pickup`
        may then give the *bound* candidate the ``task-type:`` label it was
        missing, which re-resolves its pair. The Pickup Event is emitted after
        that, so the pair it publishes is the pair the session below is built
        with — a record written before the classification would name a model
        that never ran.

        **Readiness is asked before routing resolves** (#438, ADR-0047,
        §3.3.1). Like the Attempt-lifecycle filter, it is cheap and answers a
        Pickup-scoped fact; asking it before :meth:`_resolve_route` means a
        candidate the walk is about to pass over never first pays to resolve a
        **Routed pair** it will never run on.
        """
        self._routes = {}
        routing_refusals: dict[int | str, str] = {}

        def admit(item: AfkReadyItem) -> str | AdmissionRefusal | None:
            if item.ref in routing_refusals:
                return routing_refusals[item.ref]
            defeated = self._attempts.defeated_by(item.ref)
            if defeated is not None:
                # The **Attempt lifecycle** filter (#412), asked before routing
                # so a defeated candidate costs nothing to pass over. It sits in
                # `admit` rather than narrowing the Pool handed to `pick_serial`:
                # a candidate the runner *declines* is a **Pickup skip** with a
                # record, and one that silently vanished from consideration
                # would be exactly the indefinite passing-over ADR-0032 exists
                # to make visible.
                return f"already attempted this Run ({defeated.value})"
            # **Readiness** (#438, ADR-0047, §3.3.1), asked before routing for
            # the same reason the Attempt-lifecycle filter is: a candidate the
            # runner is about to pass over must not first pay to resolve a
            # **Routed pair** it will never run on.
            verdict = self._source.readiness(item)
            if not verdict.admissible:
                assert verdict.refusal_reason is not None
                if item.ref == self._live_pin and verdict.pool_class == POOL_CLASS_UNRESOLVED:
                    self._note_pin_unread("readiness", verdict.refusal_reason)
                # The verdict names its own reason and class (#693). An
                # *unprovable* read is not a refusal of this candidate; it is a
                # read that did not happen (#542, ADR-0047). It still skips —
                # the runner may not bind a candidate whose blockers it never
                # checked — but its class keeps the terminal classifier from
                # mistaking it for the Pool refusing work.
                return AdmissionRefusal(
                    reason=verdict.refusal_reason,
                    waiting_on_blocker=verdict.pool_class == POOL_CLASS_WAITING,
                    unresolved=verdict.pool_class == POOL_CLASS_UNRESOLVED,
                )
            try:
                resolution = self._resolve_route(
                    item,
                    warn=lambda message, _ref=item.ref: self._diag.warning(
                        "issue #%s routing: %s", _ref, message
                    ),
                )
            except TaskTypeError as exc:
                return f"routing refused: {exc}"
            self._routes[item.ref] = resolution
            # **Taking the Lease is the last step of Pickup** (ADR-0033 §2.4).
            # Last, so a candidate this Run would have passed over anyway never
            # costs a round trip or a Lease; and *inside* `admit`, because a
            # Lease another Run holds must behave exactly like every other
            # refusal here — a recorded skip that moves the ordered walk to the
            # next candidate (§2.2) — rather than a raise that would end a whole
            # Run over an issue somebody else is simply already working.
            return self._take_lease_at_pickup(item)

        def admit_holding_for_pin(
            item: AfkReadyItem,
        ) -> str | AdmissionRefusal | None:
            refusal = admit(item)
            if (
                item.ref == self._live_pin
                and isinstance(refusal, AdmissionRefusal)
                and refusal.unresolved
            ):
                # A Readiness read or Lease take that did not happen is
                # the Pin unread, not the Pin refused, so the Iteration latched
                # for it binds nothing rather than the next candidate (#430).
                self._pin_lease_unread = refusal.lease_phase is not None
                raise _PinUnreadAtPickup
            return refusal

        unbound = SerialPickup(
            item=None, position=None, reason=None, skipped=(), considered=tuple(pool)
        )
        pin_route_unread = False
        while True:
            try:
                pickup = pick_serial(
                    pool,
                    admit=admit_holding_for_pin if holding_for_pin else admit,
                    pin=self._live_pin,
                )
            except _PinUnreadAtPickup:
                self._pin_unread = True
                return unbound
            if pickup.item is None:
                break
            try:
                bound, resolution = await self._classify_at_pickup(
                    pickup.item, routed=self._routes[pickup.item.ref]
                )
            except DynamicRouteUnavailable as exc:
                if isinstance(exc, _CandidateUnread) and pickup.item.ref == self._live_pin:
                    self._note_pin_unread(exc.read, exc.detail)
                if (
                    isinstance(exc, _CandidateUnread)
                    and holding_for_pin
                    and pickup.item.ref == self._live_pin
                ):
                    # A Dynamic-route read for the Pin did not happen: the Pin
                    # unread, not refused (#430).
                    self._routes.pop(pickup.item.ref, None)
                    self._release_lease(pickup.item.ref)
                    self._pin_unread = True
                    return unbound
                if (
                    isinstance(exc, _CandidateUnread)
                    and pickup.item.ref == self._live_pin
                ):
                    # The walk moves on (§3.3), but the Pin was not read, so
                    # it stays live (#644).
                    pin_route_unread = True
                # Refuse this candidate once, not the useful Static work
                # behind it. The ordered walk remains the only dispatcher.
                routing_refusals[pickup.item.ref] = f"dynamic route unavailable: {exc}"
                self._routes.pop(pickup.item.ref, None)
                # The Lease `admit` took for this candidate must go back, or
                # the walk would leave a Lease on an issue no Run is working
                # and park it for a whole TTL (ADR-0033 §2.5).
                self._release_lease(pickup.item.ref)
                continue
            self._routes[bound.ref] = resolution
            pickup = dataclass_replace(pickup, item=bound)
            break
        if iter_num is not None:
            self._report_serial_pickup(pickup, iter_num=iter_num)
        self._observe_pin_at_serial_pickup(pickup, route_unread=pin_route_unread)
        return pickup

    def _report_serial_pickup(self, pickup: SerialPickup, *, iter_num: int) -> None:
        """Publish a Pickup only once it belongs to an ordinary Iteration."""
        considered = len(pickup.considered)
        for skip in pickup.skipped:
            self._emit_pickup_skipped(
                iter_num=iter_num,
                issue=skip.ref,
                reason=skip.reason,
                position=skip.position,
                considered=considered,
            )
            self._diag.warning(
                "serial Pickup skipped #%s at position %d of %d: %s",
                skip.ref,
                skip.position,
                considered,
                skip.reason,
            )
        if pickup.item is not None:
            assert pickup.position is not None and pickup.reason is not None
            self._emit_pickup_bound(
                iter_num=iter_num,
                issue=pickup.item.ref,
                reason=pickup.reason,
                position=pickup.position,
                considered=considered,
                resolution=self._routes[pickup.item.ref],
            )

    def _note_pin_unread(self, read: str, reason: str) -> None:
        if self._on_pin_unread is not None:
            self._on_pin_unread(read, reason)

    def _observe_pin_at_serial_pickup(
        self, pickup: SerialPickup, *, route_unread: bool
    ) -> None:
        """Report what this serial Pickup read of the live Pin, if it reached it (#644)."""
        pin = self._live_pin
        if pin is None:
            return
        if pickup.item is not None and pickup.item.ref == pin:
            self.observe_pin_read(listed=True, read=PIN_READ_BOUND)
            return
        for skip in pickup.skipped:
            if skip.ref == pin:
                unread = skip.unresolved or route_unread
                self.observe_pin_read(
                    listed=True,
                    read=PIN_READ_UNREAD if unread else PIN_READ_REFUSED,
                )
                return

    @property
    def live_pin(self) -> int | None:
        """The **Pin** a Pickup still promotes and names, or ``None`` once spent."""
        return self._live_pin

    @property
    def pin_unread(self) -> bool:
        """Whether the last Iteration could not read the Pin (#430).

        Its incomplete Pool read never showed the Pin, or, in the Pin's own
        Iteration, the Pin's Readiness, Dynamic-route or **Lease** read failed
        at Pickup.

        Distinct from a Pin a complete read did not find: that one left the
        Pool, and nothing it could still be owed (#430).
        """
        return self._pin_unread

    @property
    def pin_lease_unread(self) -> bool:
        """Whether the Pin went unread because its **Lease** probe failed (#645).

        The tracker still shows such a Pin, so waiting on a Pool read that
        shows it would return at once and spend a unit per retry.
        """
        return self._pin_lease_unread

    def pin_lease_readable(self) -> bool:
        """Whether the Lease remote answers for the live Pin now (#645)."""
        pin = self._live_pin
        if self._lease is None or not isinstance(pin, int):
            return True
        return self._lease.readable(pin)

    def observe_pin_read(
        self, *, listed: bool, complete: bool = True, read: str | None = None
    ) -> None:
        """Apply one Pickup's read of the Pin to its lifetime (Wrapper contract §3.2, #644).

        Every Pickup path, serial or Lane, reports here, and
        :func:`~git_loopy.issue_pin.pin_live_after` alone decides: the first
        Pickup that reads the Pin spends it, and one that could not read it
        leaves it live.
        """
        live = self._live_pin is not None
        if live and not pin_live_after(
            live, listed=listed, complete=complete, read=read
        ):
            if self._on_pin_end is not None:
                self._on_pin_end("bound" if read == PIN_READ_BOUND else "spent")
            self.spend_pin()

    def spend_pin(self) -> None:
        """Spend the Pin: later Pickups neither promote nor name it (#430).

        A Pin is spent by the first Pickup that reads it
        (:meth:`observe_pin_read`, #644), or by the end of the serial Iteration
        latched for it, unless that Iteration could not read it
        (:attr:`pin_unread`).
        """
        self._live_pin = None
        if isinstance(self._source, sources_module.PinnedSource):
            self._source.spend_pin()

    def _take_lease_at_pickup(
        self, item: AfkReadyItem
    ) -> str | AdmissionRefusal | None:
        """Take ``item``'s **Lease**, or say why this **Pickup** may not happen.

        Returns ``None`` to admit the candidate, or the refusal the ordered
        walk records as a **Pickup skip**.

        A Lease is a GitHub *issue's*. A PR candidate and the PRDs backend
        pass through unguarded — and the PR is the trap worth naming, because
        its ``ref`` is an ``int`` exactly like an issue's, so only ``kind``
        separates them. Leasing on the number alone would put PR #412 and
        issue #412 on one ``refs/heads/git-loopy/leases/issue-412``, and each
        would lock the other out of an issue it has nothing to do with.
        """
        if self._lease is None or item.kind != "issue" or not isinstance(item.ref, int):
            return None
        unread_pin = item.ref == self._live_pin and self._on_pin_unread is not None
        take = self._lease.take(item.ref, report_failure=not unread_pin)
        if take.granted:
            return None
        if self._lease.disabled():
            # The refusal that proved this clone can never write a Lease ref
            # also proved a Lease here protects nothing, so refusing the work
            # buys nothing. The lifecycle has already warned that exclusivity
            # is off; admit the candidate unguarded rather than end a Run that
            # would otherwise do every bit of its work.
            return None
        if take.verdict == "refused":
            # Not a conflict: another Run is working it, which is the mechanism
            # working (ADR-0033 §8.2). Skipped silently rather than warned.
            return "held by another Run's live Lease"
        assert take.reason is not None
        if unread_pin:
            self._note_pin_unread("lease", take.reason)
        # A failed Lease read or write is not this candidate refusing work
        # (#542, ADR-0047) — the same distinction the **Readiness** branch
        # above draws. It matters because a systemic
        # failure (network down, credentials expired) refuses *every*
        # candidate this way, and a terminal outcome that called that
        # `all_skipped` would report a fact about the Pool that nobody ever
        # established.
        return AdmissionRefusal(
            reason=take.reason, unresolved=True,
            lease_phase=take.phase, lease_cause=take.cause,
        )

    def _release_lease(self, ref: int | str) -> None:
        """Give back one issue's **Lease**, if this Run holds it.

        Idempotent and never raising: release runs on the success path and on
        every handled failure path alike, so it must not be able to turn a
        finished Iteration into a crashed one.
        """
        if self._lease is None or not isinstance(ref, int):
            return
        self._lease.release(ref)

    def _release_all_leases(self) -> None:
        """Free every issue this Run still holds, at the end of an Iteration."""
        if self._lease is not None:
            self._lease.release_all()

    def _leased(self, ref: int | str, action: str, *, kind: str = "issue") -> bool:
        """**The fence**: may this Run perform ``action`` on ``ref``? (ADR-0033 §4.4)

        Asked immediately before each *individual* side effect, never once for
        a batch. With no Lease in force the answer is yes, which is exactly the
        behaviour that shipped before the Lease existed.

        ``kind`` must be passed for anything that is not a GitHub issue. Only
        issues are Lease-governed, and a PR's ``ref`` is an ``int`` just like
        an issue's, so asking about one by number alone would deny it at
        ``hold is None`` — refusing writes over a Lease that was never its to
        hold.
        """
        if self._lease is None or kind != "issue" or not isinstance(ref, int):
            return True
        if self._lease.disabled():
            # Same answer as no lifecycle at all: a Lease this clone was never
            # allowed to take cannot be lost, so gating writes on one would
            # discard work to protect nothing.
            return True
        return self._lease.fence(ref, action)

    def _finish_unworked_iteration(
        self, iter_num: int, pickup: SerialPickup
    ) -> tuple[str, int, int]:
        """End the Run on an Iteration whose **Pickup** bound nothing (#413).

        Reached only when a non-empty Pool's every candidate was skipped. It is
        deliberately not the ``empty_pool`` outcome: that one exits the Run 0
        because there is no work, and reporting "I could not take any of it" the
        same way would end a Run cleanly over a repairable tracker state. It
        therefore ends as ``all_skipped``, unless every refusal proves an open
        native blocker, in which case it ends as ``all_blocked`` — and unless
        some refusal proves *nothing at all*, in which case
        :func:`~git_loopy.sources.unbound_pool_outcome` withholds both.

        Terminating here rather than recording a **Strike** and carrying on is
        what stops the livelock #413 opened. Once the ceiling counts *skipped
        issues* instead of unproductive Iterations, an Iteration that binds
        nothing charges nothing — every candidate that could charge was charged
        at the ending that defeated it — so a Run whose Pool is entirely
        defeated would re-collect the same Pool, skip the same candidates and
        spin until the iteration cap or the operator stopped it. Nothing about
        the next Iteration could differ: the lifecycle is monotonic and the Pool
        is re-read from a tracker no session is touching.

        **That justification is false for an unresolved candidate** (#542), and
        the outcome changes rather than the termination. A
        ``readiness_unprovable`` skip is a property of the *read*, not of the
        tracker, so the next Iteration genuinely could differ — but a Run that
        kept re-asking a source which just refused would spend its whole
        Iteration budget and then exit ``0`` under ``iteration_cap``, the clean
        exit #541 established this path must withhold. So it still ends here,
        under ``preflight_failed``, naming the candidates whose readiness could
        not be read: that verdict's ``blockers`` are deliberately empty, so the
        refs are the only thing an operator has to act on.
        """
        assert pickup.skipped
        unresolved = tuple(skip.ref for skip in pickup.skipped if skip.unresolved)
        outcome = unbound_pool_outcome(
            candidates=len(pickup.skipped),
            waiting=sum(1 for skip in pickup.skipped if skip.waiting_on_blocker),
            unresolved=len(unresolved),
        )
        if outcome == "preflight_failed":
            self._diag.error(
                "serial Pickup bound nothing, and %d of the %d candidate(s) in "
                "the Pool remain unresolved: %s",
                len(unresolved),
                len(pickup.considered),
                unresolved_pickup_detail(pickup.skipped),
            )
            self._finish_iteration(iter_num, outcome=outcome)
            # Reported as `preflight_failed`, routed under its own name: see
            # `_ITERATION_POOL_UNRESOLVED` for why a Rolling driver's
            # independent evidence overrules #541's ending and not this one.
            return (_ITERATION_POOL_UNRESOLVED, 0, 0)
        if outcome == "all_blocked":
            self._diag.error(
                "serial Pickup bound nothing: all %d candidate(s) in the Pool "
                "wait on open blockers or on pull requests to merge; this Run "
                "is waiting on them",
                len(pickup.considered),
            )
        else:
            self._diag.error(
                "serial Pickup bound nothing: all %d candidate(s) in the Pool "
                "were skipped; this Iteration worked no issue",
                len(pickup.considered),
            )
        self._finish_iteration(iter_num, outcome=outcome)
        return (outcome, 0, 0)

    def _finish_unreadable_pool_iteration(
        self, iter_num: int
    ) -> tuple[str, int, int]:
        """End the Run on an Iteration whose Pool read proved nothing (#541).

        Reached when the collection came back with no items *and* could not
        claim to have seen the whole Pool — a failed ``gh issue list``, a
        candidate whose authoritative read gave out, or a listing still full at
        its ceiling. The data is byte-identical to a finished backlog, which is
        exactly why it must not be reported as one: ``empty_pool`` exits ``0``
        and tells an unattended caller the work is done.

        It ends under ``preflight_failed`` rather than a reason of its own. The
        Wrapper contract already spends that reason on "a precondition this Run
        needs is not satisfied, and an operator can repair it" — which is what
        an unreadable tracker is — and #438 put the *predictable* half of this
        same hazard (a ``gh`` too old to report ``blockedBy``) behind it at
        preflight. A capability that preflight cannot see, because it lives on
        the server rather than in ``gh --version``, fails the same way for the
        same reason; giving it a different reason would split one operator
        action across two vocabularies.

        Terminal on the spot rather than retried, for the reason
        :meth:`_finish_unworked_iteration` is: no session runs, so no **Strike**
        is charged, and a Run that kept re-asking a source which just refused
        would spend its Iteration cap and then exit ``0`` under
        ``iteration_cap`` — the clean exit this method exists to withhold.
        """
        self._diag.error(
            "the Pool read completed no listing and returned no candidates; "
            "an unreadable Pool is unknown, not empty, so this Run will not "
            "report it as finished work. Check `gh auth status`, this host's "
            "network path to the tracker, and whether the repository's host "
            "supports issue dependencies, then re-run."
        )
        self._finish_iteration(iter_num, outcome="preflight_failed")
        return ("preflight_failed", 0, 0)

    def _finish_unread_pin_iteration(self, iter_num: int) -> tuple[str, int, int]:
        """End the Pin's Iteration unbound: it could not read the Pin.

        Either its Pool read never showed the Pin, or the Pin's Readiness,
        Dynamic-route or **Lease** read failed at Pickup.

        This is the hold's only Iteration and unit (#996). The Rolling driver
        retries reads outside Iterations until the Pin answers or the hold lapses.
        """
        self._finish_iteration(iter_num, outcome="pin_unread")
        return ("pin_unread", 0, 0)

    def _infer_active_binding(
        self,
        pool: list[AfkReadyItem],
        completions: list[Any],
        new_commits: list[git_module.Commit],
    ) -> tuple[int | str, str] | None:
        """Select the strongest post-session Active-issue fallback.

        A *degraded* path since #394, and only that. A serial **Pickup** binds
        before the session starts, so on the normal path
        :attr:`ActiveIssueBinding.active_ref` is already set by the time this
        could be reached and it is never called. What is left for it is the case
        Pickup itself could not bind — a Pool the runner never got to, or a
        binding that did not publish — where a closure or a close-keyword is
        still better attribution than none.

        Its ``single_member_pool`` branch is unreachable on the normal path for
        the same reason, and is kept rather than deleted because it is the only
        thing that would still attribute a **Checkpoint** correctly if Pickup
        ever stopped binding. It is deliberately *not* promoted into Pickup:
        inferring the Active issue from the Pool having one member is a guess
        that happens to be right, and Pickup does not have to guess.
        """
        if completions:
            return completions[0].ref, "closure"
        pool_ints = {item.ref for item in pool if isinstance(item.ref, int)}
        if pool_ints:
            joined = "\n".join(c.message for c in new_commits)
            refs = filter_to_pool(extract_close_refs(joined), pool_ints)
            if refs:
                return refs[0], "commit"
        if len(pool) == 1:
            return pool[0].ref, "single_member_pool"
        return None

    def _maybe_push(
        self,
        iter_num: int,
        new_commits: list[git_module.Commit],
        checkpoint_sha: str | None,
        active_ref: int | str | None = None,
        active_kind: str = "issue",
    ) -> bool:
        """Push the current branch to its upstream after an iteration's new commits.

        The remote half of ADR-0004's durability net. Whenever this iteration
        produced new commits — agent commits (``new_commits``) and/or the runner
        Checkpoint just authored (``checkpoint_sha``) — :func:`git.push` sends
        the current branch to its configured upstream so the work reaches the
        remote instead of accumulating locally. An iteration that produced
        neither (a clean tree with no agent commit, or a pure PR advance the
        agent pushed itself) skips the push entirely.

        Non-fatal by construction: a missing upstream, a missing/unreachable
        remote, an auth failure, or a non-fast-forward rejection raises
        :exc:`git.GitError`, which is caught and warned — a local-only repo
        completes normally. A successful push emits ``wrapper.push.recorded``;
        a failure emits nothing (it only warns), mirroring the failed-Checkpoint
        path so the JSONL records pushes that actually landed.

        Returns:
            ``True`` if a push was attempted and succeeded; ``False`` if there
            was nothing to push or the push failed non-fatally.
        """
        if not new_commits and checkpoint_sha is None:
            return False
        if active_ref is not None and not self._leased(
            active_ref, "push", kind=active_kind
        ):
            # **The fence** (ADR-0033 §4.4). A Run that was stolen from must
            # not push the work it did under a Lease it no longer holds.
            return False
        try:
            self._git.push()
        except git_module.GitError as exc:
            self._diag.warning(
                "auto-push failed: %s; continuing (work stays local)", exc
            )
            return False
        self._emit(events_module.WRAPPER_PUSH_RECORDED, iter_num=iter_num)
        self._diag.info("auto-pushed current branch after new commits")
        return True

    def _handle_completions_safely(
        self,
        pool: list[AfkReadyItem],
        new_commits: list[git_module.Commit],
        *,
        leased_pool: bool = False,
    ) -> list[Any]:
        """Call ``source.handle_completions`` with crash containment.

        A source-level crash inside ``handle_completions`` must not
        abort the iteration — the commit accounting and strike
        bookkeeping still need to run. Returns an empty list on
        failure (logged at WARNING via the diagnostics logger).

        ``leased_pool`` says whether ``pool`` is one this Run took **Leases**
        over, and only then is **the fence** applied to it (ADR-0033 §4.4).
        This is the runner's issue *close* and its accompanying *comment*, the
        two loudest writes it makes, and a Run whose Lease was stolen must
        make neither: the Run that took the issue over is the one entitled to
        say it is done. Off by default, because a caller whose pool was never
        Lease-governed — the PRDs backend, or any pool assembled from items no
        **Pickup** took a Lease for — would have every ref denied at ``hold is
        None`` and close nothing at all. Deny-by-default is right for the
        fence and wrong for whether to ask it. A **Lane**'s completion pool
        *is* Lease-governed and passes ``True``.

        It is fenced by narrowing the pool rather than by refusing the call,
        because the pool *is* the whitelist ``_handle_issue_closures`` filters
        stray closing keywords against (``sources.py``): an issue the fence
        denies simply is not closable. Gating the whole batch on one ref would
        be the "never once for a batch" mistake in both directions — it would
        let a Lease on one issue authorise closing another, and in Parallel
        mode it would let one Lane's lost Lease suppress every other Lane's
        completions. Only ``kind == "issue"`` items are asked about: a PR's
        ``ref`` is an ``int`` too, but no Lease ref names one, and dropping PR
        items here would hide every PR-head advance from progress detection
        and earn Strikes for an Iteration that was progressing.
        """
        # Account health is not task completion (§19.1, #676). An issue an
        # account failure protects completes only through the Orchestrator's
        # own closure once a fresh closing commit publishes (#918), never here.
        guarded = [item for item in pool if item.ref not in self._account_issues]
        if leased_pool:
            guarded = [
                item
                for item in guarded
                if item.kind != "issue" or self._leased(item.ref, "issue close")
            ]
        try:
            completions = list(
                self._source.handle_completions(
                    pool=guarded, new_commits=new_commits
                )
            )
            for completion in completions:
                self._release_account_protection(completion.ref)
            return completions
        except Exception as exc:  # pragma: no cover - defensive
            self._diag.warning(
                "source.handle_completions raised %s: %s; "
                "continuing iteration with zero completions",
                type(exc).__name__, exc,
            )
            return []

    def _record_session_outcome(
        self,
        ref: int | str,
        record: session_outcome_module.SessionOutcomeRecord,
        *,
        iter_num: int | None = None,
    ) -> None:
        """Keep this Iteration's **Session outcome**, and say it once (#403).

        Kept as the record rather than as the sentence it prints: the attempt
        lifecycle is keyed off the ending, and a lifecycle that had to parse a
        log line back into a decision would be reading the Run's diagnostics as
        an API. :meth:`_observe_session_ending` is the first reader that keys off
        it for real.
        """
        self._last_session_outcome = record
        before = self._attempts.strikes(ref)
        self._observe_session_ending(ref, record, iter_num=iter_num)
        # A serial Iteration holds exclusive base ownership, so no Lane can
        # still own the issue; a Strike it charges makes the issue retryable.
        if self._release_lane_ownership is not None and self._attempts.strikes(ref) > before:
            self._release_lane_ownership(ref)
        _report_session_outcome(self._diag, ref=ref, record=record)

    def _diagnose_account_closure(self, ref: int | str) -> None:
        """Do not turn an Agent-owned early close into verified completion."""
        if self._account_tracker is None or not isinstance(ref, int):
            return
        try:
            issue = self._account_tracker.issue_view(ref)
        except Exception as exc:
            self._diag.warning("account failure: could not read #%s closure state: %s", ref, exc)
            return
        if issue.state.upper() == "CLOSED":
            self._diag.warning(
                "account failure: issue #%s was already closed; preserving its state, "
                "not verified completion and not reopening", ref,
            )

    def _release_account_protection(self, ref: int | str) -> None:
        """Verified completion releases an issue's account protection (§19.1)."""
        self._account_issues.discard(ref)
        self._account_base_issues.discard(ref)

    def _account_affected(self, error: session_outcome_module.SessionError | None) -> bool:
        return account_interruption(error) or self._account.cause == "probe_unconfirmed"

    def _observe_ingested_consumption(self, event: Mapping[str, Any]) -> None:
        """Charge the Run's AI-credit meter for one **ingested** remote Event.

        A local session's Events reach two accountants: the Iteration rollup
        that fills the Summary, and the Run-scoped cost meter that AI-credit
        pressure is judged against (#309). A remote contribution's Events reach
        only the first, because they arrive through the emitter --- whose
        observer is the rollup alone --- rather than through a session this
        process is running.

        So this is the second half, and only the second half: the emitter has
        already fed the rollup, and feeding it again here would double-count
        every remote token in the Summary while fixing the meter.
        """
        if self._usage_observer is None:
            return
        self._usage_observer.observe(event)

    def _observe_session_ending(
        self,
        ref: int | str,
        record: session_outcome_module.SessionOutcomeRecord,
        *,
        iter_num: int | None = None,
    ) -> None:
        """Offer one ending to the three ledgers that read one (#408, #412, #413, #562).

        Called from a serial **Iteration** and from a **Lane** alike, because
        both ledgers are per issue rather than per mode: neither the pair a
        stalled issue is next picked up on nor whether it is picked up at all
        may depend on which mode stalled it.

        The ending is offered whole to each, and neither decision is duplicated
        here: escalation triggers on silent no-progress alone, the **Attempt
        lifecycle** disposes of all five endings, the **Attempt evidence**
        ledger classifies every one of them for the next election (#562), and a
        condition restated at this call site could disagree with the ones that
        matter.

        **This is also where the issue's Strike is charged** (ADR-0070).
        Every ending charges the issue it belongs to exactly one, except an
        ending a terminal account refusal caused, which returns before the
        charge (§19.1), so "one
        Strike per Session outcome" falls out of the ledger rather than out of
        anyone counting carefully, and it is the same seam in **Parallel mode**,
        where a Lane's ending and the accounting scope that finalizes it are
        different moments.
        """
        if self._account_affected(record.error):
            return
        self._escalation.observe(ref, record.outcome)
        self._attempt_evidence.observe(ref, record.outcome)
        before = self._attempts.strikes(ref)
        self._attempts.observe(ref, record.outcome)
        if record.outcome is not None and self._attempts.strikes(ref) > before:
            self._charge_strike(ref, record.outcome, iter_num=iter_num)

    def _charge_strike(
        self,
        ref: int | str,
        ending: session_outcome_module.SessionOutcome,
        *,
        iter_num: int | None = None,
    ) -> None:
        """Announce the **Strike** one ending has just charged to ``ref``.

        The Event goes out from here rather than from the Iteration boundary
        because a ``wrapper.strike`` announces that a Strike was *recorded*,
        and the ledger records it at the ending. ``outcome`` is ``skip`` on the
        Strike that takes the issue out of this Run and ``warn`` on every one
        before it; nothing a Python Run emits says ``abort``, because the Run
        never stops on Strikes.
        """
        strikes = self._attempts.strikes(ref)
        limit = self._attempts.max_strikes
        skipped = self._attempts.skipped(ref)
        self._diag.warning(
            "issue #%s: strike %d of %d (%s); %s",
            ref, strikes, limit, ending.value,
            "skipped for the rest of this Run"
            if skipped
            else "it stays eligible for a retry",
        )
        self._emit(
            events_module.WRAPPER_STRIKE,
            iter_num=iter_num,
            issue=ref,
            ending=ending.value,
            strikes=strikes,
            max_strikes=limit,
            outcome=(
                events_module.STRIKE_OUTCOME_SKIP
                if skipped
                else events_module.STRIKE_OUTCOME_WARN
            ),
        )

    def _finish_iteration(
        self,
        iter_num: int,
        *,
        outcome: str | None = None,
        advanced_issues: Iterable[int | str] = (),
        strike_ref: int | str | None = None,
        endings: Mapping[int | str, session_outcome_module.SessionOutcome] | None = None,
    ) -> dict[str, Any]:
        """Emit and persist one Orchestrator-owned normalized Iteration rollup.

        ``strike_ref`` is the issue the Iteration worked. Its **Strikes** are
        the rollup's ``strikes`` (ADR-0070); an Iteration that bound nothing
        has no issue to charge and reports ``0``.
        """
        payload = self._rollup.finish(
            iter_num=iter_num,
            strikes=(
                0 if strike_ref is None else self._attempts.strikes(strike_ref)
            ),
            outcome=outcome,
            advanced_issues=advanced_issues,
            endings=endings,
        )
        event = self._emit(
            events_module.WRAPPER_ITERATION_END,
            iter_num=iter_num,
            **payload,
        )
        try:
            self._writers.run_summary.record(
                IterationCounters.from_rollup(
                    iter_num=iter_num,
                    payload=payload,
                )
            )
        except Exception as exc:  # pragma: no cover - defensive
            self._diag.warning(
                "RunSummaryWriter.record failed for iter %d: %s",
                iter_num,
                exc,
            )
        return event

    # -- public driver -----------------------------------------------------

    async def drive(self) -> int:
        """Drive the iteration loop to its terminal outcome."""
        self._emit_skill_policy_resolved()
        # Preflight via the source — GitHub validates gh + repo; PRDs
        # is a no-op (returns None) so an empty / missing prds/ dir is
        # not a preflight failure, just an empty pool.
        rc = self._source.preflight()
        if rc is not None:
            return rc

        # Capture the base branch once, before any iteration can run
        # `gh pr checkout`, so PR iterations can return to it (see the
        # branch-hygiene step in `_run_one_iteration`). Only when PRs are in
        # scope; a detached HEAD or git failure leaves it None, which simply
        # disables the defensive restore.
        if self._include_prs:
            try:
                self._base_branch = self._git.current_branch()
            except git_module.GitError as exc:
                self._diag.warning(
                    "could not determine base branch for PR restore: %s", exc
                )
                self._base_branch = None

        self._emit(
            events_module.WRAPPER_RUN_START,
            iter_num=None,
            issue_source=self._config.issue_source,
            release_version=self._release_version,
            schema_version=events_module.EVENT_SCHEMA_VERSION,
            insight_capabilities=events_module.python_insight_capabilities(
                rate_card=self._rate_card is not None
            ),
            rate_card=(
                None if self._rate_card is None else self._rate_card.to_payload()
            ),
            parallel_capabilities=events_module.python_parallel_capabilities(),
            max_iterations=self._config.max_iterations,
            max_nmt_strikes=self._config.max_nmt_strikes,
            **run_start_disclosures(
                host_placement=execution_host_module.LOCAL_EXECUTION_HOST_PLACEMENT,
                repository_visibility=_repository_visibility(self._source),
                inside_ci=_publishing_from_ci(os.environ),
                host_yield=host_yield_disclosure(self._config.host_yield),
                remote_residence=self._sandbox_state == "remote",
            ),
            # #410: what this Run parsed, gate-checked.
            **run_start_payload(self._config),
        )
        self._emit(
            events_module.WRAPPER_SANDBOX_RESOLVED,
            iter_num=None,
            state=self._sandbox_state,
        )
        self._retry_route_delivery()

        exit_code = exit_code_for("iteration_cap")
        # Not `iteration_cap`: the only ways out of the loop below that skip
        # every assignment to this name are `KeyboardInterrupt` and
        # `CancelledError`, which are `BaseException` and so pass the
        # `except Exception` handler untouched. Whatever this is initialised to
        # is therefore exactly what an interrupted Run reports (#398).
        outcome_label = RUN_OUTCOME_INTERRUPTED
        iter_num = 0
        try:
            try:
                while True:
                    if getattr(self, "_stop_drain_requested", False):
                        outcome_label = RUN_OUTCOME_OPERATOR_STOP
                        exit_code = exit_code_for(RUN_OUTCOME_OPERATOR_STOP)
                        break
                    if getattr(self, "_account", None) is not None and self._account.state:
                        if not await self._account.ready(may_start=(
                            self._config.max_iterations == 0
                            or iter_num < self._config.max_iterations
                        )):
                            outcome_label, exit_code = (
                                RUN_OUTCOME_OPERATOR_STOP if self._stop_drain_requested
                                else "account_failure"
                            ), 1
                            break
                    iter_num += 1
                    if (
                        self._config.max_iterations != 0
                        and iter_num > self._config.max_iterations
                    ):
                        self._announce_wind_down(
                            cause="iteration_cap", stage="drain", draining=0
                        )
                        outcome_label = "iteration_cap"
                        break

                    outcome, _commits, _closures = await self._run_one_iteration(
                        iter_num
                    )
                    if getattr(self, "_stop_drain_requested", False):
                        outcome_label = RUN_OUTCOME_OPERATOR_STOP
                        exit_code = exit_code_for(RUN_OUTCOME_OPERATOR_STOP)
                        break
                    if outcome == "empty_pool":
                        outcome_label = "empty_pool"
                        exit_code = exit_code_for("empty_pool")
                        break
                    if outcome in _SERIAL_TERMINAL_OUTCOMES:
                        # #413: there *was* work and none of it could be taken.
                        # Distinct from `empty_pool` (which exits 0) because a
                        # Run that gave up is not a Run that finished — a single
                        # issue out of Strikes ends a Run whose Pool held only
                        # that one. #541 joins them with the Pool that could not
                        # be read at all, for the same reason: an unknown Pool
                        # is not a finished one.
                        outcome_label = _run_reason_for(outcome)
                        exit_code = exit_code_for(outcome_label)
                        break
            except Exception as exc:
                # An unhandled crash inside an iteration MUST surface in
                # the wrapper.run.end envelope so a replay-side reader
                # doesn't mistake the run for a clean cap-out. Re-raise
                # so the outer ``run()`` can log + return 1.
                outcome_label = "crashed"
                exit_code = 1
                self._diag.error(
                    "git-loopy iteration %d crashed: %s: %s",
                    iter_num, type(exc).__name__, exc,
                )
                raise
        finally:
            await self._settle_preparation_pass()
            if (
                getattr(self, "_account", None) is not None and self._account.state
                and outcome_label not in (RUN_OUTCOME_OPERATOR_STOP, RUN_OUTCOME_INTERRUPTED, "crashed")
            ):
                if self._account.state != "stopping":
                    self._account.stop("no_eligible_probe")
                outcome_label, exit_code = "account_failure", 1
            # Final wrapper.run.end always emits — even on early break or crash.
            try:
                self._emit(
                    events_module.WRAPPER_RUN_END,
                    iter_num=None,
                    outcome=outcome_label,
                    iterations_run=(
                        max(iter_num - 1, 0)
                        if outcome_label in _RUN_OUTCOMES_MID_ITERATION
                        else iter_num
                    ),
                    **(self._account.end_payload() if hasattr(self, "_account") else {}),
                )
            except Exception as exc:  # pragma: no cover - defensive
                self._diag.warning("wrapper.run.end emit failed: %s", exc)
        return exit_code


@dataclass
class _LaneWork:
    """Mutable per-Lane-contribution state: Issue clone, branch, and pre-SHA.

    Keyed by :attr:`~git_loopy.rolling_scheduler.Contribution.contribution_id`
    (never ``lane_id``) in ``_ParallelLoop._lane_work`` — #219 §7 / ADR-0020
    make a Lane contribution outlive the reusable Lane slot it started in:
    admission to **Integration** frees that slot for another issue while this
    state, and the contribution's own Integration handling, continue. The
    resolved ``(model, reasoning_effort)`` pair lives on the
    :class:`~git_loopy.rolling_scheduler.Contribution` itself, not here, since
    the scheduler is the authority that minted it at
    :meth:`~git_loopy.rolling_scheduler.RollingScheduler.start_session`.

    ``reclaimed`` is what makes the layered reclamation actors (#452, #445 §F)
    idempotent and lets an *un*reclaimed workspace be retried. An entry is kept
    in ``_lane_work`` until its workspace is actually gone — including past the
    contribution finalizing — so a workspace salvage could not capture is
    offered to the next actor rather than forgotten with the contribution that
    owned it.
    """

    item: AfkReadyItem
    branch: str
    path: Path
    git: git_module.GitClient
    pre_sha: str | None = None
    reclaimed: bool = False
    source_imported: bool = False
    publication_sha: str | None = None
    account_interrupted: bool = False
    account_error: session_outcome_module.SessionError | None = None
    account_ending: session_outcome_module.SessionOutcomeRecord | None = None
    has_checkpoints: bool = False
    # Publications already on base when this Lane was cut. Drift is the
    # later count minus this snapshot; a cut this Run did not observe has
    # no snapshot, and the observation is null rather than a guessed zero.
    base_publications_at_cut: int | None = None
    profile_key: str = "implementation"


@dataclass
class _ContributionAccounting:
    """One open **Lane contribution**'s accounting scope (#310).

    Keyed by ``contribution_id`` — never ``lane_id`` — for the same reason
    :class:`_LaneWork` is: a contribution outlives the reusable **Lane** slot
    it started in, so a slot-keyed row would be handed to whichever issue
    refilled that slot. Held here rather than on :class:`_LaneWork` because
    Lane state is released the moment the contribution is admitted to
    **Integration**, while its accounting stays open until the contribution
    finalizes and its Summary row is cut.

    Attributes:
        iter_num: The scope number the Lane's agent session and the durable
            Run summary row share.
        started_monotonic: When the contribution opened — the base for
            ``lifecycle_seconds``.
        agent_seconds: Time spent in the Lane's own agent session, which is a
            different quantity from the whole lifecycle: a contribution can
            wait behind the single Integrator long after its agent is done.
        recovery_attempts: Bounded auto-resolution **agent sessions** this
            contribution consumed during Integration.
        strikes_at_open: The issue's **Strikes** when the contribution opened,
            so finalization can say whether *this* contribution charged one
            (ADR-0070) without assuming it was the issue's only session.
    """

    iter_num: int
    started_monotonic: float
    agent_seconds: float = 0.0
    recovery_attempts: int = 0
    strikes_at_open: int = 0
    ending: session_outcome_module.SessionOutcome | None = None
    gate_timeout: gate_module.LoopFailure | None = None


@dataclass
class _IntegrationStage:
    """The **private** worktree one Lane contribution is integrated in.

    #219 §4.7-4.8 / ADR-0020: a candidate is "prepared and fully gated in
    private Integration state based on the latest published green base", and
    base advances "only after the candidate passes the full relevant feedback
    loop". That is what supersedes ADR-0009's publish-then-revert: base is never
    made to carry an unverified merge, so a Lane reserved mid-Integration
    branches from either the prior green base or the newly published green base
    and never from something in between.

    The same worktree carries the whole recovery arc — the initial merge, the
    gate, and every bounded auto-resolution attempt — so a resolution agent sees
    the exact tree that failed rather than a fresh one.

    Attributes:
        branch: The Integration branch; retained when account control interrupts Recovery.
        path: Where that branch is checked out.
        git: A :class:`~git_loopy.git.GitClient` bound to :attr:`path`.
    """

    branch: str
    path: Path
    git: git_module.GitClient
    issue_clone: bool = False
    published: bool = False


_ROLLING_EMPTY_POLL_INTERVAL = 1.0
"""Seconds between idle ``confirm_empty`` retries under Rolling dispatch.

:meth:`~git_loopy.rolling_pool.RollingPool.confirm_empty` always forces an
immediate membership refresh, bypassing its own demand-gated backoff window
(#219 §2.14) — so a driver loop that called it in a tight spin would hammer
the source. This is the guard between retries while genuinely idle (no Lane
work in flight, nothing currently refillable, no serial turn granted).
"""

_MEMBERSHIP_SERVICE_INTERVAL = 1.0
"""Cooperative tick spacing; visibility itself uses ``RefreshBackoff.maximum``."""

_PIN_UNREAD_HOLD_SECONDS = 600.0


@dataclass
class _UnreadPin:
    issue: int
    first_unread: float
    first_unread_at: str
    read: str
    reason: str
    lapsed: bool = False


def run_end_refusal(issue: int | str, reason: str) -> dict[str, int | str]:
    """One ``wrapper.run.end`` ``refusals`` entry (contract 2.12, #643).

    Both keys are required. The field that carries the list is optional;
    this entry is not a partial record.
    """
    return {"issue": issue, "reason": reason}


def _serial_required(items: Sequence[AfkReadyItem]) -> list[AfkReadyItem]:
    """The **serial-required** items of a full-Pool peek, in Pool order.

    The complement of :func:`~git_loopy.rolling_pool.is_parallel_safe` over
    enriched items: an issue without ``parallel-safe``, a pull request, or a
    PRDs-backend item is never Lane work.
    """
    return [
        item
        for item in items
        if not (isinstance(item.ref, int) and LABEL_PARALLEL_SAFE in item.labels)
    ]


class _ParallelLoop:
    """Rolling-dispatch Parallel-mode orchestrator (#219, ADR-0020).

    Retires the **Wave** barrier (#61, ADR-0008): rather than grouping Lanes
    into a cohort, waiting for the slowest, and integrating the batch, a Run
    now owns reusable **Lane** slots that the
    :class:`~git_loopy.rolling_scheduler.RollingScheduler` reserves, fills,
    and releases continuously (:meth:`_drive_rolling`). A single eligible
    ``parallel-safe`` issue starts in a Lane immediately — there is no
    "wait for a second issue" threshold — and a finished Lane's slot refills
    the moment its **Lane contribution** is admitted or terminates, without
    waiting on any other Lane. One Lane's environment setup may freely overlap
    another Lane's agent session, and both may overlap **Integration**.

    Eligibility is still a **human assertion**, never inferred: only pool
    items carrying ``parallel-safe`` (alongside ``ready-for-agent``) may ever
    become a Lane contribution — enforced by
    :func:`~git_loopy.rolling_pool.is_parallel_safe`, the
    :class:`~git_loopy.rolling_pool.RollingPool` cache's default eligibility
    predicate. Candidate discovery reads that cheap, continuously-refreshed
    Pool membership cache and pays the authoritative per-issue read only at
    pickup, immediately before reservation
    (:meth:`~git_loopy.sources.RollingIssueSource.pickup`) — both already
    handled internally by :meth:`~git_loopy.rolling_scheduler.RollingScheduler.reserve`.
    An issue holds at most one Lane at a time (the scheduler's own ``_worked``
    guard, #219 §1.7); one whose Lane ended charging a **Strike** and is still
    under ``max_nmt_strikes`` is released for a new Lane (ADR-0070).

    **Integration (#62, #63, #307, ADR-0020)** merges the Lane branch into a
    private **Integration stage** worktree, re-gates *that stage* from the
    runner side via the injected :class:`~git_loopy.gate.GateRunner`, and
    publishes the verified stage to base and closes on green (the same
    runner-driven closure as serial mode); a red or conflicting stage never
    reaches base and is handed to bounded auto-resolution in the same stage
    (:meth:`_auto_resolve_lane`) before falling back to a serial Iteration. It
    is serialized against every other contribution's Integration via
    ``self._integration_lock`` so the shared main worktree never sees two
    concurrent publishes, but it runs *inline*
    inside whichever Lane's lifecycle task got admitted
    (:meth:`_integrate_contribution`) rather than behind a barrier, so other
    Lanes' setup and sessions are never blocked on it. Because a contribution
    outlives its Lane slot, all of this is threaded by
    :attr:`~git_loopy.rolling_scheduler.Contribution.contribution_id`, never
    by ``lane_id`` (#219 §7). The **Release line** advances in that same
    serialized section once the publication is green
    (:meth:`_advance_release_line`, ADR-0052) — never inside a **Lane**
    contribution, which would have every Lane conflict on the same
    version-bearing files.

    A source that cannot support Rolling dispatch (only
    :class:`~git_loopy.sources.GitHubIssueSource` implements
    :class:`~git_loopy.sources.RollingIssueSource` today — the PRDs backend
    has no ``parallel-safe`` label concept) degrades Parallel mode entirely to
    the serial path (:meth:`_drive_serial_only`), so opting into Parallel mode
    never strands eligible work.

    Composes a serial :class:`_Loop` (``self._serial``) both for serial
    Iterations (serial-required ``ready-for-agent`` work the scheduler's
    serial-latch / quiescence protocol grants exclusive ownership of base,
    :meth:`_service_serial_required_work`) and to share ONE Strike
    machine, event emitter, summary, and Checkpoint policy — so a Lane
    contribution finalizing and a serial Iteration tick the same Strike
    machine and write one consistent event / counter stream. The serial path
    is unaffected: :func:`run` only builds a ``_ParallelLoop`` when
    rolling dispatch.
    """

    def __init__(
        self,
        *,
        config: RunConfig,
        release_version: str,
        git: git_module.GitClient,
        prompt_text: str,
        denomination: CostDenomination,
        writers: WritersBundle,
        sinks: SinkFanout,
        summary: RunSummary,
        client: CopilotClient,
        skill_preflight: RunSkillPreflight,
        source: IssueSource,
        diag: logging.Logger,
        gate_runner: gate_module.GateRunner,
        worktree_setup: worktree_module.WorktreeSetup,
        include_prs: bool = False,
        rate_card: RateCard | None = None,
        classifier_pair: ClassifierPair | None = None,
        task_type_client: TaskTypeLabelClient | None = None,
        route_tracker: gh_module.GitHubClient | None = None,
        execution_host: execution_host_module.ExecutionHost | None = None,
        dynamic_routing: "_DynamicRoutingSetup | None" = None,
        lease: LeaseLifecycle | None = None,
        static_capabilities: HarnessCapabilities | None = None,
        host_capabilities: HarnessCapabilities | None = None,
        sandbox_settings: Mapping[str, Any] | None = None,
        residence: RunResidenceName = "local",
    ) -> None:
        self._config = config
        self._release_version = release_version
        # Held fixed for the whole Run, exactly as the serial path holds it, so
        # a Parallel Summary is denominated by one card too (#331).
        self._rate_card = rate_card
        self._git = git
        self._release_line: ReleaseLine | None = None
        self._release_line_unreadable = False
        self._last_stable_release_version: str | None = None
        self._materializer = materialization_module.ContributionMaterializer(git)
        self._prompt_text = prompt_text
        self._writers = writers
        self._sinks = sinks
        self._summary = summary
        self._client = client
        self._skill_exposure = skill_preflight.exposure
        self._source = source
        self._diag = diag
        # Injected runner-side Integration gate (#60, ADR-0009): re-runs the
        # feedback loops from the runner side as the load-bearing gate when
        # landing a Lane branch on base (:meth:`_integrate_lane`); the
        # conflict / red-gate recovery path is :meth:`_auto_resolve_lane`.
        self._gate_runner = gate_runner
        # Injected per-Lane environment setup (#65): after a Lane's Issue clone
        # is created and before its agent session starts, prepare its
        # environment (the configured ``GIT_LOOPY_WORKTREE_SETUP`` command, or a
        # best-effort auto-detected install) so the feedback loops can run there.
        self._worktree_setup = worktree_setup
        self._run_id = writers.run_id
        self._repo_root = git.root
        # Source identity used to derive both workspace roots, resolved once:
        # Integration stages stay inside the common git directory; Issue clones
        # live beside the source clone (ADR-0093). Neither root is content in
        # the source working tree, and neither needs an ignore entry.
        #
        # Resolved here, at construction, because the answer is a fact about
        # the clone and not about any one issue: a git that cannot give it up
        # would fail identically for every Lane, so retrying per Lane would
        # only spin. ``run`` turns the failure into a preflight refusal.
        self._workspace_root = git.common_git_dir()
        # A supplied host is reusable across contributions. The local adapter is
        # built for each contribution below so its runner can close over the
        # concrete Lane state without smuggling that state through the request.
        self._execution_host = execution_host
        self._host_capacity = _execution_host_capacity(execution_host)

        # Rolling dispatch (#219, ADR-0020) needs the two extra Pool
        # operations `RollingIssueSource` defines. Only the GitHub backend
        # implements them today; a source that does not (the PRDs backend has
        # no `parallel-safe` label concept) can never offer Lane work, so
        # Parallel mode degrades entirely to the serial path (`drive`).
        self._pool: RollingPool | None = None
        self._scheduler: rolling_scheduler.RollingScheduler | None = None
        self._membership_read_visible = False
        self._iteration_cap_announced = False
        # A Lane routing refusal is a **Pickup skip**, not a fatal worker
        # exception. Keep the candidate cached but ineligible for this Run so
        # the terminal classifier can honestly report all_skipped.
        self._rolling_refused: dict[int | str, str] = {}
        self._lane_setup_attempts: dict[int | str, int] = {}
        # The subset of :attr:`_rolling_refused` a **Lease** take could not resolve
        # rather than a rival's answer. Kept apart because the two are not the
        # same fact: a rival holding the issue is the mechanism working, while
        # a take that failed established nothing at all — so only these entries
        # may make the Run's terminal outcome `preflight_failed` rather than
        # the `all_skipped` that would assert a refusal nobody read.
        self._lease_unreadable: dict[int | str, AdmissionRefusal] = {}
        #: This Run's **Lease**s — the *same* lifecycle the embedded serial
        #: driver holds, deliberately, because a Run must not contend with
        #: itself: one object knows every issue this Run holds, whichever path
        #: took it, so a Lane and a serial **Iteration** can never both be
        #: granted one issue. ``None`` when Leases are not in force.
        self._lease = lease
        # Bounded adaptive Lane concurrency (#219 §6, #309). The bound
        # **Execution host** declares the safety ceiling. Under sustained
        # **Integration** backpressure, 429s, AI-credit or host/setup pressure,
        # running at the cap wastes capacity and money. The monitor owns the
        # observation cadence and the operator's budgets; the policy it builds
        # is handed to the scheduler, which supplies the pipeline half of every
        # observation from its own state.
        self._cost_meter = rolling_pressure.RunCostMeter(denomination=denomination)
        self._host_setup_pressure = rolling_pressure.HostSetupPressure()
        # Publication identity and completion use the same injected tracker as
        # the Run's issue source, not a new client hidden inside Integration.
        self._publication_tracker = route_tracker
        self._dispatch_failures_exhausted = False
        self._pressure = _make_pressure_monitor(
            lane_cap=self._host_capacity,
            diag=diag,
            credit_spent=self._cost_meter,
            rate_limits=rolling_pressure.rate_limit_reader(source),
            host_setup_pressure=self._host_setup_pressure,
        )
        if isinstance(source, RollingIssueSource):
            self._pool = RollingPool(
                diag=diag,
                source=source,
                clock=_membership_clock,
                eligible=self._lane_candidate_eligible,
                on_membership_read=self._emit_membership_read,
                on_visibility_read=self._emit_visibility_read,
                read_refused=self._lane_lease_unreadable,
                terminal_refused=lambda c: self._serial._attempts.skipped(c.ref),
                lane_first=self._lane_first_pin,
                lane_first_read=self._lane_first_read,
                lane_first_holds=self._lane_pin_holds,
                lane_first_unread=self._note_unread_pin,
            )
            self._scheduler = rolling_scheduler.RollingScheduler(
                diag=diag,
                pool=self._pool,
                lane_cap=self._host_capacity,
                max_iterations=config.max_iterations,
                concurrency=self._pressure.controller,
            )
        self._rolling_capable = self._scheduler is not None
        self._unread_pin: _UnreadPin | None = None
        # Per-Lane-contribution state, keyed by `contribution_id` (never
        # `lane_id`) so it survives the reusable Lane slot moving on to
        # another issue once this contribution is admitted (#219 §7).
        self._lane_work: dict[str, _LaneWork] = {}
        # At most one **Routing preparation** pass in flight across the whole
        # driver, so the event-driven turn cannot become a routing service.
        self._preparation_pass: asyncio.Task[object] | None = None
        # The contribution that owns each live Lane workspace.  Run-exit
        # reclamation needs this alongside the workspace to close interrupted
        # accounting after salvaging the branch.
        self._open_lane_contributions: dict[str, rolling_scheduler.Contribution] = {}
        # The issues a **Lane** holds a **Lease** on. Recorded at the take and
        # consulted at every release, so a release authorises itself on this
        # Run having actually taken *that* Lane Lease rather than on the bare
        # ref: a Lease the serial path took, or a ref that never carried one,
        # is never deleted from here (ADR-0033 §5.4).
        self._lane_leases: set[int] = set()
        # The contributions Run-exit reclamation closed out rather than the
        # work boundary doing it (#452).  Kept so **Demotion** can tell an
        # interrupted contribution from a failed one — see
        # :attr:`finalized_contributions`.
        self._abandoned_at_exit: set[str] = set()
        # The accounting-scope number each open **Lane contribution** was
        # opened with (#310), keyed the same way and for the same reason: a
        # contribution's Consumption, timing, and Summary row belong to the
        # issue that produced them, not to whichever issue its Lane slot went
        # on to work. Popped when the contribution's row is cut.
        self._contribution_iter: dict[str, _ContributionAccounting] = {}
        # Serializes Integration (merge / gate / land / auto-resolve) across
        # concurrently-admitted contributions, so the shared main worktree
        # never sees two merges at once — without blocking any OTHER Lane's
        # worktree setup or agent session (criteria #2/#3, ADR-0020).
        self._integration_lock = asyncio.Lock()
        # Green publications this Run has landed on base. Snapshotted onto
        # each Lane at its cut, so branch_observed can report how many
        # landed between that cut and the contribution taking Integration.
        self._base_publications = 0
        # Every in-flight Lane lifecycle task (`_run_lane_lifecycle`), tracked
        # so the driver can `asyncio.wait(..., FIRST_COMPLETED)` on the first
        # one to finish and immediately reserve into the capacity it freed —
        # the continuously-refilling replacement for the Wave's
        # `asyncio.gather`-then-proceed barrier.
        self._pending: set[asyncio.Task[None]] = set()
        # Raised whenever a Lane lifecycle task frees Rolling-dispatch capacity
        # **without returning** — admission to Integration releases the
        # contribution's Lane slot (§3.9) and a `finalize` frees an
        # **Integration backlog** slot (§4.4), both from inside a task that then
        # carries on through the rest of its Integration cascade. Waiting only
        # on task completion would therefore hold a freed Lane idle for the
        # whole cascade, which is up to K bounded auto-resolution *agent
        # sessions* long — exactly the "auto-resolution capacity does not
        # consume the **Lane cap**" rule (#219 §4.11) inverted. The driver
        # clears it immediately before each `reserve()`, so a signal raised
        # after that decision always earns another one.
        self._capacity_freed = asyncio.Event()
        # Run-wide monotonic sequence for `IterationSession.iter_num` tagging
        # (raw JSONL / OTel tagging only — Lane contribution accounting is
        # keyed by `contribution_id`, per #219 §7, never by this number).
        # Rolling dispatch has no "round", so there is no natural iteration
        # number to reuse; this keeps every session's tag unique and
        # increasing, mirroring the retired Wave's per-round counter.
        self._iter_seq = 0
        # The first unhandled exception surfaced by a Lane lifecycle task.
        # A bare `asyncio.Task` swallows an exception silently (it only logs
        # "exception was never retrieved") — `_guarded_lane_lifecycle` stashes
        # it here so `_drive_rolling` can re-raise it on its own task and
        # preserve the "crashed" outcome / exit-code contract the retired
        # Wave's single `try/except` around the whole round loop gave.
        self._crash: BaseException | None = None
        # Only these tasks are eligible for a second Stop.  Lifecycle tasks also
        # own merge, close, branch deletion, and push transactions, which must
        # be allowed to complete once they have begun.
        self._active_agent_tasks: set[asyncio.Task[object]] = set()
        self._stop_cancel_requested = False
        self._terminal_refusals: list[dict[str, int | str]] | None = None

        # Compose a serial `_Loop` for serial Iterations AND to share its
        # Strike machine / event emitter / summary counters / Checkpoint
        # policy, so a Lane contribution finalizing and a serial Iteration
        # tick ONE Strike machine and write ONE consistent event + counter
        # stream.
        self._serial = _Loop(
            config=config,
            release_version=release_version,
            git=git,
            prompt_text=prompt_text,
            denomination=denomination,
            writers=writers,
            sinks=sinks,
            summary=summary,
            client=client,
            skill_preflight=skill_preflight,
            source=source,
            diag=diag,
            include_prs=include_prs,
            usage_observer=self._cost_meter,
            classifier_pair=classifier_pair,
            task_type_client=task_type_client,
            route_tracker=route_tracker,
            dynamic_routing=dynamic_routing,
            lease=lease,
            static_capabilities=static_capabilities,
            host_capabilities=host_capabilities,
            release_line_reader=self._read_release_line,
            sandbox_settings=sandbox_settings,
            residence=residence,
            issue_clone_setup=self._setup_issue_clone,
        )
        self._client = self._serial._client
        self._serial._on_pin_end = self._end_unread_pin
        if self._scheduler is not None:
            self._serial._on_pin_unread = self._note_unread_pin
            self._serial._release_lane_ownership = self._scheduler.release_attempt

    def request_stop_drain(self) -> None:
        """Stop refill and serial reservations while live work drains."""
        if self._scheduler is not None:
            self._scheduler.request_stop_drain()
        self._serial.request_stop_drain(draining=self._draining_count())

    def request_stop_cancel(self) -> None:
        """Cancel agent sessions only; never their enclosing Lane lifecycle."""
        if self._stop_cancel_requested:
            return
        drain_already_announced = (
            self._scheduler is not None and self._scheduler.stop_latched
        )
        if self._scheduler is not None:
            self._scheduler.request_stop_drain()
        self._serial.request_stop_cancel(
            drain_already_announced=drain_already_announced,
            draining=self._draining_count(),
        )
        self._stop_cancel_requested = True
        for task in tuple(self._active_agent_tasks):
            task.cancel()

    def _draining_count(self) -> int:
        """The observed open-contribution count, or serial's observed zero."""
        return self._scheduler.open_count if self._scheduler is not None else 0

    def _announce_iteration_cap(self, draining: int) -> None:
        """Record the one cap latch when the scheduler exhausts its budget."""
        if self._iteration_cap_announced:
            return
        self._iteration_cap_announced = True
        self._serial._announce_wind_down(
            cause="iteration_cap", stage="drain", draining=draining
        )

    async def _await_agent(self, awaitable: Awaitable[object], *, name: str) -> object:
        """Make an agent call, retaining the one task the second Stop may cancel."""
        task = asyncio.create_task(awaitable, name=name)
        self._active_agent_tasks.add(task)
        try:
            return await task
        finally:
            self._active_agent_tasks.discard(task)

    def _lane_candidate_eligible(self, candidate: PoolCandidate) -> bool:
        """Is this candidate **Lane** work, Ready, and still owed an attempt?

        The **Lane** half of the **Attempt lifecycle** skip. A Lane Pickup is a
        Pickup, so a defeated issue must not reach one — but the Lane path
        cannot express the refusal the serial ``admit`` closure does. Passing a
        reserved candidate over releases its reservation and leaves it eligible,
        so a defeated issue would be reserved, skipped and released once per
        turn for the rest of the Run. Refusing it *candidacy* says the same
        thing once; either a serial Pickup skip or the finalized Lane contribution
        supplies the evidence for the issue's exhausted budget.

        Composed here rather than written into the scheduler's own collision
        guard (:attr:`~git_loopy.rolling_scheduler.RollingScheduler._worked`):
        that guard answers "is one issue about to take two Lanes at once",
        a worktree question with its own lifetime,
        and a lifecycle answer smuggled into it would be indistinguishable from
        a collision afterwards. The scheduler composes its guard onto whatever
        predicate it is handed, so both hold.

        The guard alone is insufficient: a finalized charged attempt releases
        it even when the issue is skipped. A **Parallel-safe** issue skipped by a
        serial Iteration may never have held Lane ownership at all: serial
        fallback while Lane concurrency is throttled works whatever sits at the
        Pool's head. Without the lifecycle predicate, nothing would stop a Lane
        reserving that issue once concurrency recovered.
        """
        return (
            candidate.ref not in self._rolling_refused
            and not self._serial._attempts.skipped(candidate.ref)
            and is_parallel_safe(candidate)
            and is_lane_candidate(candidate)
        )

    def _prepare_rolling_pool_ahead(self) -> None:
        """Prepare routes for cached candidates no **Lane** has taken (#566).

        The Rolling producer, and one bounded pass at a time: the driver turn
        is event-driven and can come round many times a second, so a pass per
        turn would be a background routing service rather than preparation
        beside work. AC2 rules that out by name.

        Reserved and already-worked candidates are excluded here rather than
        inside the desk, because the driver is the only thing that knows them:
        ``take`` removes a reserved candidate from the cache outright, and
        ``eligible`` is the scheduler's own composed guard, so what is left is
        exactly the set a Lane could still be given. What survives that is
        re-read authoritatively when its bounded preparation starts, without
        a reservation, refusing a candidate that is no longer open, no
        longer labelled, or no longer **Ready** — because AC2 also forbids
        acting on shallow membership, and the cached record carries neither the
        issue's prose nor a current eligibility verdict. The desk is asked
        which refs it has not settled *before* any of that, so the second turn
        onwards costs no tracker read at all.

        Fire-and-remember with no join: the pass is bounded by the desk, and
        the Run's own shutdown cancels whatever is still outstanding.
        """
        desk = self._serial._preparation
        pool = self._pool
        if desk is None or pool is None or desk.halted:
            return
        if self._scheduler is not None and self._scheduler.serial_latched:
            return
        if self._preparation_pass is not None and not self._preparation_pass.done():
            return
        busy = {work.item.ref for work in self._lane_work.values()}
        wanted = desk.unsettled(
            ref
            for ref in pool.candidate_refs
            if ref not in busy and pool.eligible(pool.candidate(ref))
        )
        if not wanted:
            return
        # Only identities enter the desk. Its bounded callback re-reads each
        # issue off the event loop immediately before any routing spend.
        items = [
            AfkReadyItem(
                ref=ref,
                title=pool.candidate(ref).title,
                rendered_block="",
                labels=pool.candidate(ref).labels,
                blocked_by=pool.candidate(ref).blocked_by,
            )
            for ref in wanted
        ]
        self._preparation_pass = asyncio.create_task(
            self._serial.prepare_ahead(items),
            name="git-loopy-route-preparation-rolling",
        )

    def _alloc_iter_num(self) -> int:
        """Allocate the next Run-wide sequence number for session tagging.

        See :attr:`_iter_seq` — shared by Lane work sessions and
        auto-resolution sessions so the whole Run reads as one increasing
        timeline, same as the retired Wave's per-round counter.
        """
        self._iter_seq += 1
        return self._iter_seq

    async def drive(self) -> int:
        """Drive Rolling dispatch (#219, ADR-0020) to its terminal outcome.

        Mirrors :meth:`_Loop.drive` — same preflight, ``wrapper.run.start`` /
        ``wrapper.run.end`` envelope, and exit-code contract — but delegates
        the round loop itself to :meth:`_drive_rolling` when the source
        supports it, else :meth:`_drive_serial_only`. Both own their own
        ``max_iterations`` cap-check and outcome mapping; this method owns
        only the single ``wrapper.run.start``/``.end`` pair (calling
        ``self._serial.drive()`` instead would double-emit both, since it
        carries the identical pair).
        """
        self._serial._emit_skill_policy_resolved()
        rc = self._source.preflight()
        if rc is not None:
            return rc

        start_payload = {
            "issue_source": self._config.issue_source,
            "release_version": self._release_version,
            "schema_version": events_module.EVENT_SCHEMA_VERSION,
            "insight_capabilities": events_module.python_insight_capabilities(
                rate_card=self._rate_card is not None
            ),
            "rate_card": (
                None if self._rate_card is None else self._rate_card.to_payload()
            ),
            "parallel_capabilities": events_module.python_parallel_capabilities(),
            "max_iterations": self._config.max_iterations,
            "max_nmt_strikes": self._config.max_nmt_strikes,
            # #410: what this Run parsed, gate-checked.
            **run_start_payload(self._config),
            # #304: only a Parallel-mode Run carries these, so a serial Run's
            # `wrapper.run.start` is byte-identical to what it always was.
            "parallel_mode": True,
            "lane_cap": self._host_capacity,
            "effective_lane_limit": (
                self._scheduler.effective_limit
                if self._scheduler is not None
                else None
            ),
        }
        if self._rolling_capable:
            execution_host_payload = self._execution_host_payload()
            start_payload["execution_host"] = execution_host_payload
            host_placement = (
                execution_host_module.LOCAL_EXECUTION_HOST_PLACEMENT
                if self._execution_host is None
                else self._execution_host.placement
            )
        else:
            host_placement = execution_host_module.LOCAL_EXECUTION_HOST_PLACEMENT
        start_payload.update(
            run_start_disclosures(
                host_placement=host_placement,
                repository_visibility=_repository_visibility(self._source),
                inside_ci=_publishing_from_ci(os.environ),
                host_yield=host_yield_disclosure(self._config.host_yield),
                remote_residence=self._serial._sandbox_state == "remote",
            )
        )
        self._serial._emit(
            events_module.WRAPPER_RUN_START,
            iter_num=None,
            **start_payload,
        )
        self._serial._emit(
            events_module.WRAPPER_SANDBOX_RESOLVED,
            iter_num=None,
            state=self._serial._sandbox_state,
        )
        self._serial._retry_route_delivery()
        self._report_parallel_degraded()

        # Same reasoning as `_Loop.drive` (#398): an interrupt bypasses the
        # `except Exception` below and reports whatever this name holds, so it
        # must not hold a claim the Run never earned. `iterations_run` stays 0
        # because the completed count lives inside the `_drive_*` return this
        # path never reaches — 0 understates it, but it is not a Run outcome
        # the operator can act on wrongly.
        outcome_label = RUN_OUTCOME_INTERRUPTED
        exit_code = exit_code_for("iteration_cap")
        iterations_run = 0
        try:
            try:
                if self._rolling_capable:
                    outcome_label, exit_code, iterations_run = (
                        await self._drive_with_visibility()
                    )
                else:
                    outcome_label, exit_code, iterations_run = (
                        await self._drive_serial_only()
                    )
            except Exception as exc:
                outcome_label = "crashed"
                exit_code = 1
                self._diag.error(
                    "git-loopy parallel run crashed: %s: %s",
                    type(exc).__name__, exc,
                )
                raise
        finally:
            pass_task, self._preparation_pass = self._preparation_pass, None
            if pass_task is not None:
                pass_task.cancel()
                try:
                    await pass_task
                except asyncio.CancelledError:
                    pass
            await self._serial._settle_preparation_pass()
            if (
                self._serial._account.state
                and outcome_label not in (RUN_OUTCOME_OPERATOR_STOP, RUN_OUTCOME_INTERRUPTED, "crashed")
            ):
                if self._serial._account.state != "stopping":
                    self._serial._account.stop("no_eligible_probe")
                outcome_label, exit_code = "account_failure", 1
            try:
                self._serial._emit(
                    events_module.WRAPPER_RUN_END,
                    iter_num=None,
                    outcome=outcome_label,
                    iterations_run=iterations_run,
                    **self._serial._account.end_payload(),
                    **(
                        {"refusals": self._terminal_refusals}
                        if outcome_label in ("all_blocked", "all_skipped")
                        and self._terminal_refusals is not None
                        else {}
                    ),
                )
            except Exception as exc:  # pragma: no cover - defensive
                self._diag.warning("wrapper.run.end emit failed: %s", exc)
        return exit_code

    async def _drive_with_visibility(self) -> tuple[str, int, int]:
        """Service one Run-wide cadence, including quiet/unattached sessions.

        Reads and Event writes are synchronous on the same event-loop thread
        as the driver, never a thread or one poller per Lane. The timeout is a
        cooperative servicing opportunity, not the Membership interval.
        """
        assert self._pool is not None
        work = asyncio.create_task(self._drive_rolling())
        try:
            while True:
                done, _ = await asyncio.wait(
                    {work}, timeout=_MEMBERSHIP_SERVICE_INTERVAL
                )
                if done:
                    return work.result()
                self._pool.service_visibility()
        finally:
            if not work.done():
                work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    def _report_parallel_degraded(self) -> None:
        """Say that Parallel mode degraded entirely to the serial path (#414).

        The banner emitted immediately above this is three truthful claims
        about the **distribution** — ``parallel_mode``, the **Lane cap**, and
        the ``parallel_capabilities`` manifest — and under a source that cannot
        supply Lane work all three stand unqualified over a Run that is
        byte-identical to a serial one. That is the collapse
        ``parallel_capabilities`` exists to prevent (§12), reached through a
        **source** fact rather than a distribution one: the manifest is
        *correct*, so refusing the cap would be wrong (#348 §5 — the fallback
        reaches the same outcome and strands nothing). Only the report was
        missing.

        Emitted here rather than inside :meth:`_drive_serial_only` because the
        degrade is one fact about the Run, settled before any round: reporting
        it where the rounds are would repeat it, and repetition would read as
        something the Run kept re-deciding. Adjacent to the banner it qualifies
        for the same reason :meth:`_report_serial_fallback` sits immediately
        before the Iteration it explains — a claim and its correction separated
        by a Run's worth of output is not a correction.

        Silent on a Rolling-capable source whose **Pool** carries no
        ``parallel-safe`` issue: that is #304's **Serial fallback**, already
        reported per serial **Iteration** with a counted reason, and the
        operator's move there is triage. No move fixes this one.
        """
        if self._rolling_capable:
            return
        self._serial._emit(
            events_module.WRAPPER_PARALLEL_DEGRADED,
            iter_num=None,
            reason=events_module.PARALLEL_DEGRADE_SOURCE_NOT_ROLLING,
            lane_cap=self._host_capacity,
            issue_source=self._config.issue_source,
        )

    async def _drive_serial_only(self) -> tuple[str, int, int]:
        """Drive every round as a serial Iteration (source not Rolling-capable).

        A source that does not implement
        :class:`~git_loopy.sources.RollingIssueSource` (the PRDs backend) has
        no ``parallel-safe`` label concept and can never offer Lane work, so
        Parallel mode degrades entirely to the proven serial path — every
        round is a plain ``_Loop`` Iteration. Mirrors :meth:`_Loop.drive`'s
        own round loop (cap check, outcome mapping) exactly, but calls
        ``self._serial._run_one_iteration`` directly rather than
        ``self._serial.drive()`` so :meth:`drive` above owns the single
        ``wrapper.run.start``/``.end`` pair.
        """
        iter_num = 0
        while True:
            if self._serial._stop_drain_requested:
                return (
                    RUN_OUTCOME_OPERATOR_STOP,
                    exit_code_for(RUN_OUTCOME_OPERATOR_STOP),
                    iter_num,
                )
            if self._serial._account.state:
                if not await self._serial._account.ready(may_start=(
                    self._config.max_iterations == 0
                    or iter_num < self._config.max_iterations
                )):
                    return (
                        RUN_OUTCOME_OPERATOR_STOP if self._serial._stop_drain_requested
                        else "account_failure"
                    ), 1, iter_num
            iter_num += 1
            if (
                self._config.max_iterations != 0
                and iter_num > self._config.max_iterations
            ):
                self._serial._announce_wind_down(
                    cause="iteration_cap", stage="drain", draining=0
                )
                return "iteration_cap", exit_code_for("iteration_cap"), iter_num - 1
            outcome, _commits, _closures = await self._serial._run_one_iteration(
                iter_num
            )
            if self._serial._stop_drain_requested:
                return (
                    RUN_OUTCOME_OPERATOR_STOP,
                    exit_code_for(RUN_OUTCOME_OPERATOR_STOP),
                    iter_num,
                )
            if outcome == "empty_pool":
                return "empty_pool", exit_code_for("empty_pool"), iter_num
            if outcome in _SERIAL_TERMINAL_OUTCOMES:
                reason = _run_reason_for(outcome)
                return reason, exit_code_for(reason), iter_num

    async def _drive_rolling(self) -> tuple[str, int, int]:
        """Drive Rolling dispatch to its terminal outcome (#219, ADR-0020).

        Each ordinary turn first checks Ready **Priority** serial demand, then
        reserves every currently refillable **Lane**
        (:meth:`~git_loopy.rolling_scheduler.RollingScheduler.reserve`) and
        spawn one lifecycle task per reservation (:meth:`_run_lane_lifecycle`)
        — so without a human Pin or Priority assertion a freshly eligible
        ``parallel-safe`` issue still goes ahead of co-occurring
        **serial-required** work (#219 §1.4, criterion #9). No barrier: a
        finished Lane's slot refills the instant
        its contribution is admitted or terminates, while every other Lane's
        worktree setup and session continue unblocked. THEN latch serial
        demand for any serial-required (non-``parallel-safe``)
        ``ready-for-agent`` work (:meth:`_service_serial_required_work` —
        skipped once already latched): this only ever withholds *new*
        reservations
        (:attr:`~git_loopy.rolling_scheduler.RollingScheduler.refillable`),
        never an already-open Lane, and the scheduler only grants the actual
        serial turn once every open Lane has drained
        (:attr:`~git_loopy.rolling_scheduler.RollingScheduler.quiescent`) — so
        latching it early (as soon as any serial-required work is seen) merely
        stops further refill while in-flight Lanes finish, rather than
        preempting them. Concurrency never exceeds the scheduler's own
        :attr:`~git_loopy.rolling_scheduler.RollingScheduler.effective_limit`,
        since ``reserve`` is the only place a Lane is ever claimed. Drains to
        completion via
        :attr:`~git_loopy.rolling_scheduler.RollingScheduler.quiescent` and
        :meth:`~git_loopy.rolling_scheduler.RollingScheduler.confirm_empty` —
        the latter authoritative about the **Parallel-safe** half of the Pool
        only, which is why the ``empty_pool`` claim also requires
        :meth:`_service_serial_required_work` to have seen the whole other half
        this turn (#219 §2.13, criteria #5/#6).

        A live **Pin** goes first (#430). Otherwise Ready **Priority**
        Serial-required work latches before new reservations (#720), except
        during the full refill turn owed after each serial Iteration.
        """
        assert self._scheduler is not None  # guarded by `self._rolling_capable`
        scheduler = self._scheduler
        self._serial._priority_lane_eligible = scheduler.pool.eligible
        scheduler.start()
        self._crash = None
        priority_serial_latched = False
        pin_iteration_pending = self._latch_serial_required_pin()
        prepared_pickup: tuple[PoolCollection, SerialPickup] | None = None

        try:
            while True:
                if self._crash is not None:
                    raise self._crash
                self._lapse_unread_pin()
                if self._dispatch_failures_exhausted:
                    if self._pending:
                        await self._await_capacity()
                        continue
                    return (
                        "preflight_failed",
                        exit_code_for("preflight_failed"),
                        scheduler._units_spent,
                    )
                if self._serial._account.state:
                    if self._pending:
                        self._capacity_freed.clear()
                        await self._await_capacity()
                        continue
                    if not await self._serial._account.ready(
                        may_start=scheduler.remaining_units != 0,
                    ):
                        return (
                            RUN_OUTCOME_OPERATOR_STOP if self._serial._stop_drain_requested
                            else "account_failure"
                        ), 1, scheduler._units_spent
                if self._serial._stop_drain_requested:
                    return (
                        RUN_OUTCOME_OPERATOR_STOP,
                        exit_code_for(RUN_OUTCOME_OPERATOR_STOP),
                        scheduler._units_spent,
                    )

                # Cleared before the decision it feeds, never after: a slot
                # freed after `reserve()` has read the bounds must still earn
                # its own turn.
                self._capacity_freed.clear()

                # Observe pressure BEFORE reserving, so a contraction this turn
                # bounds this turn's refill rather than the next one's. Paced
                # by the monitor's own clock, not by how often the driver wakes
                # (#219 §6) — driver turns are event-driven and would otherwise
                # pack a six-observation window into a fraction of a second.
                self._report_concurrency_change()

                # The phase is spent inside reserve(), including a turn that
                # reserves nothing, so the observation has to precede the call.
                # A normal reserve is not this turn, and a turn that is granted
                # but never spent — the Run ends, or a Pin keeps serial
                # ownership (#430) — emits nothing.
                spending_refill_turn = (
                    scheduler.phase == rolling_scheduler.PHASE_ROLLING_REFILL_TURN
                )
                collection = None
                priority_demand = None
                if (
                    not spending_refill_turn
                    and not scheduler.serial_latched
                    and scheduler.may_start_work
                    and (self._serial.live_pin is None or not self._lane_pin_holds())
                ):
                    collection = self._collect_pool_safely()
                    priority_demand = await self._priority_serial_work(collection)
                # Earlier Priority Lane work keeps its class and position.
                # Reserve only that prefix before latching; ordinary work never
                # gets a reservation in the gap, which contains no await.
                reservations = (
                    scheduler.reserve(
                        only=priority_demand[0],
                        limit=1 if self._serial._account.state == "probing" else None,
                    )
                    if priority_demand is not None and priority_demand[0]
                    else ()
                )
                if priority_demand is not None:
                    assert collection is not None
                    serial_required = _serial_required(collection.items)
                    if all(scheduler.owns(ref) for ref in priority_demand[0]):
                        self._latch_serial_demand(
                            ref=priority_demand[1], serial_required=len(serial_required)
                        )
                        priority_serial_latched = True
                        self._prepare_serial_drain(serial_required)
                if priority_demand is None or not priority_demand[0]:
                    reservations = scheduler.reserve(
                        limit=1 if self._serial._account.state == "probing" else None,
                    )
                if spending_refill_turn:
                    self._report_refill_turn(
                        reservations=len(reservations),
                        effective_lane_limit=scheduler.effective_limit,
                    )
                for reservation in reservations:
                    task = asyncio.create_task(
                        self._guarded_lane_lifecycle(reservation)
                    )
                    self._pending.add(task)

                self._prepare_rolling_pool_ahead()

                # While the Pin's Lane is in setup, or the Pin waits for its
                # paced retry after an unread setup step, refill waits behind
                # it (#645), so the serial peek waits too: latching serial
                # demand now would stop the refill the Pin's binding releases,
                # or, with the Pin's Lane freed, take the turn it is owed.
                if (
                    collection is None and not scheduler.serial_latched
                    and not scheduler.lane_first_awaited
                ):
                    collection = self._collect_pool_safely()
                serial_pool_seen = (
                    False
                    if scheduler.lane_first_awaited or (
                        priority_demand is not None and not scheduler.serial_latched
                    )
                    else self._service_serial_required_work(collection)
                )
                if (
                    scheduler.serial_latched and collection is not None
                    and any(LABEL_PRIORITY in item.labels for item in _serial_required(collection.items))
                ):
                    priority_serial_latched = True

                # `serial_turn()` itself has neither `max_iterations` nor Stop
                # awareness (it only gates on the serial latch + full
                # quiescence, #219 §5.5-5.6) — unlike `reserve()`, whose
                # `refillable` already folds both in. So the driver pre-checks
                # them itself, mirroring serial mode's own pre-check
                # (`_drive_serial_only`): once the cap is spent or a Stop drain
                # is latched, a newly latched serial demand (e.g. a
                # REASON_SERIAL_FALLBACK from an unpublished Lane) is left
                # latched but un-run — a serial Iteration is NEW work, and a
                # drain finishes started work rather than starting more — and
                # the very next idle-check below reports `iteration_cap` or
                # `operator_stop` instead.
                if scheduler.may_start_work and scheduler.serial_turn():
                    self._report_serial_fallback(scheduler)
                    outcome, _commits, _closures = (
                        await self._serial._run_one_iteration(
                            self._alloc_iter_num(),
                            holding_for_pin=pin_iteration_pending,
                            preserve_priority_lanes=priority_serial_latched,
                            prepared_pickup=prepared_pickup,
                        )
                    )
                    prepared_pickup = None
                    pin_unread = False
                    if pin_iteration_pending:
                        # The Pin is spent whatever its Iteration did with it:
                        # closed it, made no progress, or skipped it (#430). An
                        # Iteration that could not read it did none of those.
                        pin_iteration_pending = False
                        pin_unread = self._serial.pin_unread
                        if not pin_unread:
                            self._serial.spend_pin()
                    # Reconcile the shared `max_iterations` budget into the
                    # scheduler's own ledger: it only spends a unit at
                    # `start_session` (Lane sessions), so a serial
                    # Iteration's unit is folded in here rather than tracked
                    # by a second, divergeable counter. The first unread Pin
                    # Iteration spends one; its retries are reads, not Iterations.
                    scheduler._units_spent += 1
                    if self._serial._stop_drain_requested:
                        return (
                            RUN_OUTCOME_OPERATOR_STOP,
                            exit_code_for(RUN_OUTCOME_OPERATOR_STOP),
                            scheduler._units_spent,
                        )
                    if (
                        outcome in _SERIAL_DEFEATED_OUTCOMES
                        and not self._serial._priority_lanes_deferred
                    ):
                        # #413, and terminal *here* rather than latched for the
                        # idle-check, because the scheduler grants a serial turn
                        # only once every Lane has drained (`quiescent`): a
                        # serial Pickup that binds nothing at that moment has
                        # walked the whole Pool — both halves — unless Priority
                        # Lane work was deliberately deferred to refill. Nothing in
                        # flight behind it. Continuing would re-latch the same
                        # serial demand, run the same Iteration and skip the same
                        # candidates for as long as the Run has units, which is
                        # the livelock this outcome exists to end. #542's
                        # unresolved Pool joins them: the latched evidence that
                        # granted this turn is evidence about the very issues
                        # the Iteration just failed to read, so it overrules
                        # nothing.
                        reason = _run_reason_for(outcome)
                        return (
                            reason,
                            exit_code_for(reason),
                            scheduler._units_spent,
                        )
                    # An `empty_pool` outcome is deliberately NOT terminal here:
                    # it is one Iteration's view of the Pool, and #219 §2.14
                    # ends a Run only on the final authoritative refresh the
                    # idle-check below performs. #541's `preflight_failed` is
                    # not terminal here for a stronger version of the same
                    # reason: this turn was granted because the driver had
                    # already *seen* serial-required work, so an Iteration whose
                    # own read gave out has disproved nothing, and ending the Run
                    # would abandon issues the Run can name over one refused
                    # `gh` call. Both fall through to the idle-check, which polls
                    # until a read completes or the Run runs out of units.
                    if pin_unread:
                        if scheduler.remaining_units == 0:
                            # The hold's one unit can itself exhaust a cap of
                            # one. No retry can fund an ordinary Iteration.
                            self._announce_iteration_cap(scheduler.open_count)
                            self._end_unread_pin("stopped")
                            return (
                                "iteration_cap", exit_code_for("iteration_cap"),
                                scheduler._units_spent,
                            )
                        # Keep the serial grant through the bounded hold, but
                        # spend no further unit until a retry can open an Iteration.
                        pin = self._serial.live_pin
                        assert pin is not None
                        prepared_pickup = await self._retry_serial_pin()
                        if prepared_pickup is not None:
                            pin_iteration_pending = True
                            self._latch_serial_demand(
                                ref=pin,
                                serial_required=None,
                            )
                            continue
                    scheduler.serial_finished()
                    priority_serial_latched = False
                    continue

                if self._pending:
                    await self._await_capacity()
                    continue

                # Fully idle: nothing pending, nothing just reserved, no
                # serial turn granted. `self._pending` empty implies
                # `scheduler.quiescent` — a contribution's Lane task never
                # returns until its whole Integration cascade (including any
                # parked contribution it admits from the FIFO) has finished
                # (see `_integrate_contribution`) — so it is safe to ask the
                # scheduler for a terminal outcome here.
                if scheduler.stop_latched and (
                    scheduler.quiescent
                    or (self._stop_cancel_requested and not self._pending)
                ):
                    return (
                        RUN_OUTCOME_OPERATOR_STOP,
                        exit_code_for(RUN_OUTCOME_OPERATOR_STOP),
                        scheduler._units_spent,
                    )
                if scheduler.remaining_units == 0:
                    self._announce_iteration_cap(scheduler.open_count)
                    if scheduler.quiescent:
                        return (
                            "iteration_cap",
                            exit_code_for("iteration_cap"),
                            scheduler._units_spent,
                        )
                # The terminal read is authoritative for the Lane half. A
                # candidate that became Ready while another Lane ran makes its
                # classifier return ``None``, so the driver reserves it rather
                # than reporting a stale all-blocked/all-skipped outcome.
                terminal_outcome = (
                    scheduler.confirm_terminal_outcome()
                    if serial_pool_seen
                    else None
                )
                if terminal_outcome is not None:
                    # The serial driver owns the Run-level collection and
                    # accounting outcomes, including exclusions. A Rolling
                    # Pool can prove there is no Lane work before that driver
                    # has run at all, so give it the first turn rather than
                    # ending with a scheduler-only outcome.
                    if terminal_outcome == "empty_pool" and scheduler._units_spent == 0:
                        self._report_serial_fallback(scheduler)
                        outcome, _commits, _closures = (
                            await self._serial._run_one_iteration(
                                self._alloc_iter_num()
                            )
                        )
                        scheduler._units_spent += 1
                        if self._serial._stop_drain_requested:
                            return (
                                RUN_OUTCOME_OPERATOR_STOP,
                                exit_code_for(RUN_OUTCOME_OPERATOR_STOP),
                                scheduler._units_spent,
                            )
                        if outcome == "preflight_failed":
                            # #541, and the one place where the Iteration's
                            # refusal must NOT become the Run's answer. This
                            # branch was entered on two complete same-turn reads
                            # that each found nothing — the peek that saw the
                            # whole serial-required half, and the authoritative
                            # membership refresh behind `terminal_outcome` — so
                            # the Pool's emptiness is already proven and this
                            # Iteration was only ever the accounting for it. A
                            # third read giving out overturns neither proof, and
                            # reporting it would send an operator to repair a
                            # tracker that had just answered twice.
                            return (
                                terminal_outcome,
                                exit_code_for(terminal_outcome),
                                scheduler._units_spent,
                            )
                        if outcome in _SERIAL_DEFEATED_OUTCOMES | {"empty_pool"}:
                            reason = _run_reason_for(outcome)
                            return (
                                reason,
                                exit_code_for(reason),
                                scheduler._units_spent,
                            )
                        scheduler.serial_finished()
                        continue
                    if terminal_outcome in ("all_blocked", "all_skipped"):
                        self._terminal_refusals = []
                        for candidate in scheduler.terminal_survivors:
                            defeated = self._serial._attempts.defeated_by(candidate.ref)
                            readiness = decide_readiness(candidate.blocked_by)
                            if defeated is not None:
                                reason = f"already attempted this Run ({defeated.value})"
                            elif readiness.pool_class == POOL_CLASS_WAITING:
                                assert readiness.refusal_reason is not None
                                reason = readiness.refusal_reason
                            else:
                                reason = self._rolling_refused[candidate.ref]
                            self._terminal_refusals.append(
                                run_end_refusal(candidate.ref, reason)
                            )
                    return (
                        terminal_outcome,
                        exit_code_for(terminal_outcome),
                        scheduler._units_spent,
                    )
                if not serial_pool_seen and not scheduler.lane_first_awaited:
                    # #219 §2.13: the **serial-required** half of the Pool was
                    # not fully read this turn, so nothing may claim it empty.
                    # Poll again rather than exit — the Run has no evidence yet,
                    # which is a different thing from evidence of no work.
                    self._diag.warning(
                        "serial-required Pool read was partial; "
                        "not claiming an empty Pool"
                    )
                await asyncio.sleep(_ROLLING_EMPTY_POLL_INTERVAL)
        finally:
            # Reclamation is synchronous and must stay the last thing that
            # happens, *behind* no await: a second Stop gesture landing while
            # the driver drains its cancelled Lane tasks would otherwise
            # abandon the drain and the salvage with it (#452).
            try:
                if self._pending:
                    if not scheduler.stop_latched:
                        for task in self._pending:
                            task.cancel()
                    await asyncio.gather(*self._pending, return_exceptions=True)
                    self._pending.clear()
            finally:
                if self._serial._stop_drain_requested:
                    self._end_unread_pin("stopped")
                self._reclaim_open_lane_workspaces()

    @property
    def finalized_contributions(self) -> tuple[rolling_scheduler.Contribution, ...]:
        """Every **Lane contribution** this Run closed out, for **Demotion** (#366).

        The per-pair, per-progress record ADR-0030 needs and the Run summary
        cannot supply. Each row carries the **Routed pair** bound once at
        **Pickup** (``model`` / ``reasoning_effort``) and the terminal reason set
        at finalization, where ``published`` is the only progress — which is
        exactly the two facts Demotion counts, at the one moment they are both
        known.

        Read at the quiescent point after :meth:`drive` returns, so no Lane is
        still running and no row can arrive after the count was taken. ``()``
        when a Parallel Run never built a scheduler, because a Run must not fail
        at its last step over having had nothing to demote.

        A contribution the Run **abandoned at exit** (#452) is excluded. It was
        interrupted, not defeated, and ADR-0043 §J makes a stopped contribution
        *visible and blameless* — Summary row yes, demotion no.
        :func:`~git_loopy.demotion.tally_no_progress` used to deliver that for
        free, by skipping a row whose ``reason`` is still ``None`` as "has not
        finished" rather than "did not publish". That only held while an
        interrupted contribution stayed open, which is the very residue #452
        removes — so closing it out means saying this here instead.
        """
        if self._scheduler is None:
            return ()
        return tuple(
            contribution
            for contribution in self._scheduler.finalized
            if contribution.contribution_id not in self._abandoned_at_exit
        )

    def _report_concurrency_change(self) -> None:
        """Announce an effective-Lane-limit transition, if this turn caused one.

        #219 §6 emits ``wrapper.concurrency.changed`` "only for authoritative
        state transitions, not every sample", which is precisely the monitor's
        ``None``/:class:`~git_loopy.rolling_concurrency.LimitChange` answer — a
        turn that was not due, a Run with adaptation disabled, and a sampled
        turn with nothing to announce all read the same way here.

        The payload is the change's own, so the wire shape the Wrapper contract
        pins for all three runner families has exactly one author.
        """
        assert self._scheduler is not None
        change = self._pressure.observe(self._scheduler)
        if change is None:
            return
        self._serial._emit(
            events_module.WRAPPER_CONCURRENCY_CHANGED,
            iter_num=None,
            **change.payload,
        )

    async def _await_capacity(self) -> None:
        """Block until Rolling dispatch could reserve differently (#219 §4.4).

        Two distinct things can change the refill decision, and waiting on only
        one of them starves the other. A Lane lifecycle task **returning** frees
        its Lane, which is what the retired Wave's ``gather`` barrier
        approximated. But a task also frees capacity *mid-flight* — admission
        releases the contribution's Lane slot while that same task carries on
        into Integration, and a ``finalize`` frees an **Integration backlog**
        slot, lifting backpressure — and that half can be several bounded
        auto-resolution agent sessions from returning. This waits on both, so
        recovery never quietly occupies the capacity it released.

        Completed lifecycle tasks are retired from :attr:`_pending` here, which
        keeps "``_pending`` is empty" a safe stand-in for full scheduler
        quiescence in :meth:`_drive_rolling`'s terminal checks.
        """
        freed = asyncio.ensure_future(self._capacity_freed.wait())
        try:
            done, _still_pending = await asyncio.wait(
                {*self._pending, freed}, return_when=asyncio.FIRST_COMPLETED,
                timeout=(
                    max(0.0, _PIN_UNREAD_HOLD_SECONDS - (
                        _pin_unread_clock() - self._unread_pin.first_unread
                    ))
                    if self._unread_pin is not None and not self._unread_pin.lapsed
                    else None
                ),
            )
        finally:
            freed.cancel()
        self._pending -= done

    def _report_serial_fallback(
        self, scheduler: rolling_scheduler.RollingScheduler
    ) -> None:
        """Say why this serial **Iteration** is running instead of a **Lane** (#304).

        Emitted immediately before the serial Iteration it explains, so a
        replay — and the operator's own output, which the renderer builds from
        this Event — reads the reason and then the Iteration. A serial turn
        granted while eligible Parallel-safe work remains is #219 §5's
        drain-everything interleaving rather than a fallback, and the scheduler
        answers ``None`` for it, so nothing is emitted.

        Costs no tracker read: the counts come off the **Pool** membership
        cache and the scheduler's history of issues ever Laned this Run, so
        this slice adds visibility and changes no dispatch decision.
        """
        fallback = scheduler.serial_fallback()
        if fallback is None:
            return
        self._serial._emit(
            events_module.WRAPPER_PARALLEL_SERIAL_FALLBACK,
            iter_num=None,
            eligible=fallback.eligible,
            unavailable=fallback.unavailable,
            worked=fallback.worked,
            reason=fallback.reason,
            lane_cap=self._host_capacity,
        )

    def _latch_serial_required_pin(self) -> bool:
        """Give a **Serial-required** Pin serial ownership before any Lane (#430).

        The stronger exception to the reserve-first rule (#219 §1.4) in
        :meth:`_drive_rolling`: the Pin is worked ahead of every other issue in
        the Run (ADR-0032), and reserving Lanes first would let them spend an
        explicit ``max_iterations`` cap before the Pin's serial Iteration is
        ever granted. Latching here, before the first
        :meth:`~git_loopy.rolling_scheduler.RollingScheduler.reserve`, makes the
        first driver pass reserve nothing and grant the Pin's serial Iteration
        at once — even for a **Blocked** Pin, which that Iteration then skips.
        :meth:`_drive_rolling` spends the Pin when the Iteration ends, unless
        it could not read the Pin (Pool, Readiness, Dynamic-route or **Lease**
        read); then the Pin keeps serial ownership for the next one.

        The Pin is classified by the labels preflight read to accept it
        (:attr:`~git_loopy.sources.PinnedSource.pin_parallel_safe`), so a failed
        startup read cannot let Lanes go first. A ``parallel-safe`` Pin needs
        nothing here: membership heads its order with the Pin
        (:func:`~git_loopy.issue_order.promote_pinned`), so it takes the first
        Lane reservation; while it is unspent the Pool walk holds for it
        (:attr:`~git_loopy.rolling_pool.RollingPool.lane_first`), so one failed
        validation read cannot hand that Lane to the next candidate.

        Returns:
            Whether the Pin's serial Iteration was latched.
        """
        pin = self._serial.live_pin
        if pin is None or self._pin_parallel_safe() is not False:
            return False
        collection = self._collect_pool_safely()
        self._latch_serial_demand(
            ref=pin,
            serial_required=(
                len(_serial_required(collection.items))
                if collection.complete
                else None
            ),
        )
        return True

    def _pin_parallel_safe(self) -> bool | None:
        """How preflight classified the Pin, or ``None`` with no Pin (#430)."""
        if isinstance(self._source, sources_module.PinnedSource):
            return self._source.pin_parallel_safe
        return None

    def _lane_first_pin(self) -> int | None:
        """The live Lane Pin, still promoted after its unread hold lapses."""
        return self._serial.live_pin if self._pin_parallel_safe() else None

    def _note_unread_pin(self, read: str, reason: str) -> None:
        pin = self._serial.live_pin
        if pin is None:
            return
        condition = self._unread_pin
        changed = condition is None or condition.read != read
        if condition is None:
            condition = self._unread_pin = _UnreadPin(
                issue=pin,
                first_unread=_pin_unread_clock(),
                first_unread_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                read=read,
                reason=reason,
            )
        condition.read = read
        condition.reason = reason
        if (
            not condition.lapsed
            and _pin_unread_clock() - condition.first_unread >= _PIN_UNREAD_HOLD_SECONDS
        ):
            condition.lapsed = True
            changed = True
        if changed:
            self._emit_unread_pin("lapsed" if condition.lapsed else "holding")

    def _lane_pin_holds(self) -> bool:
        return self._unread_pin is None or not self._unread_pin.lapsed

    def _lapse_unread_pin(self) -> None:
        condition = self._unread_pin
        if (
            condition is not None and not condition.lapsed
            and _pin_unread_clock() - condition.first_unread >= _PIN_UNREAD_HOLD_SECONDS
        ):
            condition.lapsed = True
            self._emit_unread_pin("lapsed")

    def _emit_unread_pin(self, state: str, *, outcome: str | None = None) -> None:
        condition = self._unread_pin
        assert condition is not None
        payload: dict[str, Any] = {
            "issue": condition.issue,
            "state": state,
            "read": condition.read,
            "reason": condition.reason,
            "first_unread_at": condition.first_unread_at,
        }
        if outcome is not None:
            payload["outcome"] = outcome
        self._serial._emit(
            events_module.WRAPPER_PIN_UNREAD,
            iter_num=None,
            **payload,
        )
        self._diag.warning(
            "Unread Pin #%s: %s%s; %s: %s",
            condition.issue, state, f" ({outcome})" if outcome else "",
            condition.read, " ".join(condition.reason.split()),
        )

    def _end_unread_pin(self, outcome: str) -> None:
        if self._unread_pin is not None:
            self._emit_unread_pin("ended", outcome=outcome)
            self._unread_pin = None

    def _lane_first_read(
        self, *, listed: bool, complete: bool, read: str | None
    ) -> None:
        """What the Rolling cache read of the ``parallel-safe`` Pin (#644)."""
        self._serial.observe_pin_read(listed=listed, complete=complete, read=read)

    async def _retry_serial_pin(self) -> tuple[PoolCollection, SerialPickup] | None:
        """Retry outside the trace; only a readable Pickup opens another Iteration."""
        while not self._serial._stop_drain_requested and self._lane_pin_holds():
            collection = await self._await_pin_readable()
            if collection is None:
                return None
            assert self._scheduler is not None
            if not self._scheduler.may_start_work:
                return None
            self._serial._pin_unread = False
            pickup = await self._serial._pick_active_issue(
                list(collection.items), iter_num=None, holding_for_pin=True,
            )
            if not self._serial.pin_unread:
                return collection, pickup
        return None

    async def _await_pin_readable(self) -> PoolCollection | None:
        """Poll until a Pool read shows the Pin or proves it gone (#430).

        A Pin's serial Iteration that could not read the Pin keeps serial
        ownership for it. This waits on reads, not Iterations. It
        asks about the Pin alone, so another issue the tracker keeps refusing
        cannot hold it; a complete read without the Pin ends it too, and the
        next Iteration spends the departed Pin. An operator Stop ends it.

        When the read that failed was the Pin's **Lease** probe, the tracker
        still shows the Pin, so a Pool read would end the wait at once. That
        wait lasts until the Lease remote answers for the Pin instead, or a
        complete Pool read proves the Pin gone (#645).
        """
        pin = self._serial.live_pin
        while not self._serial._stop_drain_requested:
            condition = self._unread_pin
            assert condition is not None
            remaining = _PIN_UNREAD_HOLD_SECONDS - (
                _pin_unread_clock() - condition.first_unread
            )
            await asyncio.sleep(max(0.0, min(_ROLLING_EMPTY_POLL_INTERVAL, remaining)))
            self._lapse_unread_pin()
            if not self._lane_pin_holds() or self._serial._stop_drain_requested:
                return None
            lease_readable = (
                condition.read != "lease" or self._serial.pin_lease_readable()
            )
            collection = self._collect_pool_safely()
            item = next((i for i in collection.items if i.ref == pin), None)
            if item is None:
                if collection.complete:
                    self._serial.observe_pin_read(listed=False, complete=True)
                    return collection
                self._note_unread_pin("tracker", "Pool read did not show the Pin and was incomplete")
                continue
            verdict = self._source.readiness(item)
            if verdict.pool_class == POOL_CLASS_UNRESOLVED:
                self._note_unread_pin("readiness", verdict.refusal_reason or "readiness_unprovable")
                continue
            if not verdict.admissible:
                return collection
            if not lease_readable:
                continue
            if condition.read in ("route_evidence", "route_capabilities"):
                router = self._serial._dynamic_router
                assert router is not None
                unavailable = await router.retry_read(condition.read)
                if unavailable is not None and unavailable.reason in _TRANSIENT_ROUTING_REFUSALS:
                    self._note_unread_pin(
                        condition.read, unavailable.detail or unavailable.reason.value,
                    )
                    continue
            return collection
        return None

    def _latch_serial_demand(
        self, *, ref: int | str, serial_required: int | None
    ) -> None:
        """Stop refill for **Serial-required** work, and report how much waits."""
        assert self._scheduler is not None
        self._scheduler.request_serial(
            ref=ref, reason=rolling_scheduler.SERIAL_LATCH_NOT_PARALLEL_SAFE
        )
        self._report_serial_latch(
            ref=ref,
            reason=rolling_scheduler.SERIAL_LATCH_NOT_PARALLEL_SAFE,
            serial_required=serial_required,
        )

    async def _priority_serial_work(
        self, collection: PoolCollection
    ) -> tuple[frozenset[int | str], int | str] | None:
        """Find Priority demand and its preceding admissible Priority Lane prefix.

        This is a scheduling peek, not a Pickup: it takes no Lease, binds no
        Active issue, and leaves the actual serial walk to revalidate admission
        at full quiescence. Unread and refused candidates retain their normal
        Pickup/terminal paths rather than gaining a scheduling barrier.
        """
        assert self._scheduler is not None
        if not any(
            item.kind == "issue" and LABEL_PRIORITY in item.labels
            for item in _serial_required(collection.items)
        ):
            return None
        preceding_lanes: set[int | str] = set()
        for item in collection.items:
            if item.kind != "issue" or LABEL_PRIORITY not in item.labels:
                continue
            if self._serial._attempts.defeated_by(item.ref) is not None:
                continue
            current = await asyncio.to_thread(self._source.refresh_for_preparation, item)
            if current.outcome != PICKUP_VALIDATED:
                if current.outcome == PICKUP_UNAVAILABLE:
                    self._diag.warning(
                        "Priority peek could not prove admission for #%s; "
                        "leaving it to Pickup",
                        item.ref,
                    )
                continue
            assert current.item is not None
            item = current.item
            if LABEL_PRIORITY not in item.labels:
                continue
            parallel_safe = LABEL_PARALLEL_SAFE in item.labels
            if parallel_safe:
                if item.ref in self._rolling_refused:
                    continue
                if self._scheduler.owns(item.ref):
                    preceding_lanes.add(item.ref)
                    continue
            try:
                resolution = self._serial._resolve_route(
                    item, warn=self._diag.warning
                )
                self._serial._require_route_selector(resolution)
            except (TaskTypeError, DynamicRouteUnavailable) as exc:
                self._diag.warning("Priority peek skipped #%s: %s", item.ref, exc)
                continue
            if (
                self._lease is not None
                and isinstance(item.ref, int)
                and not await asyncio.to_thread(self._lease.claimable, item.ref)
            ):
                continue
            router = self._serial._dynamic_router
            if router is not None and not static_route_applies(resolution):
                desk = self._serial._preparation
                prioritizing = desk is not None and desk.peek(item.ref) is None
                if prioritizing:
                    assert desk is not None
                    await desk.prioritize(item.ref)
                try:
                    async def prepare() -> PreparedRoute:
                        return await self._serial._prepare_route(
                            item, priority_parallel_safe=parallel_safe
                        )
                    prepared = (
                        await desk.prepare_for_peek(item, prepare)
                        if desk is not None else await prepare()
                    )
                finally:
                    if prioritizing:
                        assert desk is not None
                        await desk.finish_pickup(item.ref)
                if prepared.outcome not in (
                    PreparationOutcome.STATIC, PreparationOutcome.PROPOSED,
                    PreparationOutcome.REUSABLE,
                ):
                    self._diag.warning(
                        "Priority peek skipped #%s: %s",
                        item.ref, prepared.detail or prepared.outcome.value,
                    )
                    continue
            if parallel_safe:
                preceding_lanes.add(item.ref)
                continue
            return frozenset(preceding_lanes), item.ref
        return None

    def _prepare_serial_drain(self, items: Sequence[AfkReadyItem]) -> None:
        """Give discovered serial work preparation priority while Lanes drain."""
        assert self._scheduler is not None
        if self._lane_work and self._scheduler.may_start_work:
            if self._serial._preparation is not None:
                self._serial._preparation.interrupt_ahead()
            self._serial._start_preparation_pass(items, beside=None)

    def _service_serial_required_work(
        self, collection: PoolCollection | None = None
    ) -> bool:
        """Latch serial demand for **serial-required** work, and say what was seen.

        #219 §1.4 retires the Wave's ">= 2 eligible" threshold for
        ``parallel-safe`` issues entirely (see :meth:`_drive_rolling`) — but a
        plain ``ready-for-agent`` issue (no ``parallel-safe`` label), a pull
        request, or a PRDs-backend item is never Lane work
        (:func:`~git_loopy.rolling_pool.is_parallel_safe`), and Pool
        membership only ever surfaces Parallel-safe candidates to the
        scheduler — so nothing inside the scheduler can ever discover that
        demand on its own. The driver peeks the full AFK-ready pool once per
        turn (mirroring how often the retired Wave's own
        ``_collect_pool_safely`` ran) and asks the scheduler to latch serial
        ownership (:meth:`~git_loopy.rolling_scheduler.RollingScheduler.request_serial`)
        the moment it finds anything else — and reports that latch
        (:meth:`_report_serial_latch`), since this is the only place in the Run
        that ever knows how big that half of the Pool is (#356).

        Returns:
            Whether this turn saw the **whole** serial-required half of the
            Pool. This peek is the only thing that ever can: the **Rolling
            dispatch** membership cache filters down to Parallel-safe
            candidates, so
            :meth:`~git_loopy.rolling_scheduler.RollingScheduler.confirm_empty`
            is authoritative about one half of a Parallel-mode Pool and silent
            about the other. #219 §2.13 forbids a partial read from
            establishing emptiness, so a turn that skipped the peek (demand is
            already latched) or read it incompletely (a candidate's
            authoritative read failed) answers ``False`` — unknown, which is
            not the same as empty.
        """
        assert self._scheduler is not None
        if self._scheduler.serial_latched:
            # Already latched: the peek would change no decision, and paying a
            # full `collect_pool` per drain turn to learn that would cost real
            # API capacity. Nothing was seen, so nothing may be claimed.
            return False
        if collection is None:
            collection = self._collect_pool_safely()
        serial_required = _serial_required(collection.items)
        if serial_required:
            demand = serial_required[0]
            if not self._lane_pin_holds():
                # Pickup still promotes the live Pin, but after lapse it no
                # longer owns the serial latch ahead of Priority demand.
                demand = next(
                    (item for item in serial_required if LABEL_PRIORITY in item.labels),
                    demand,
                )
            # The whole peek is counted before the latch, not just the first
            # hit: the ref is what the scheduler needs and the count is what
            # the operator needs. One latched issue number cannot tell "one
            # more thing to do after this Lane" from "forty" (#356).
            self._latch_serial_demand(
                ref=demand.ref,
                serial_required=len(serial_required),
            )
            self._prepare_serial_drain(serial_required)
        return collection.complete

    def _report_serial_latch(
        self,
        *,
        ref: int | str | None,
        reason: str,
        serial_required: int | None,
    ) -> None:
        """Say that refill just stopped, and what is waiting behind the drain (#356).

        Emitted where the latch happens rather than where the serial turn is
        finally granted. Those are not the same moment: in between sit every
        in-flight Lane's session, its **Integration** and any bounded
        auto-resolution, and an explicit ``max-iterations`` cap can end the Run
        before the grant ever arrives (:meth:`_drive_rolling`) — in which case
        the grant-time report (:meth:`_report_serial_fallback`) never runs at
        all and the latched half of the **Pool** is never mentioned. The
        Run-start banner is scoped to **Lanes**, so an operator watching that
        window has nothing to correct the impression that non-``parallel-safe``
        work is excluded from the Run.

        Args:
            ref: The issue whose demand latched this.
            reason: One of
                :data:`~git_loopy.rolling_scheduler.SERIAL_LATCH_REASONS`.
            serial_required: How many serial-required items the peek saw, or
                ``None`` when nothing counted them. The driver's peek is the
                only thing that ever can (Pool membership filters down to
                **Parallel-safe** candidates) and it is skipped once demand is
                latched, so an **Integration** fallback latch genuinely does
                not know — and an unknown count is reported as unknown rather
                than as a ``1`` nobody measured.
        """
        self._serial._emit(
            events_module.WRAPPER_SERIAL_REQUESTED,
            iter_num=None,
            issue=ref,
            reason=reason,
            serial_required=serial_required,
            refill_stopped=True,
        )

    def _report_refill_turn(
        self, *, reservations: int, effective_lane_limit: int
    ) -> None:
        """Say that the serial Iteration's refill turn was spent (#686).

        Emitted where the turn is spent, not where it is granted. A zero
        reservation is a spent turn: without the record an operator cannot
        tell it from a turn that never happened. ``effective_lane_limit`` is
        the limit that bounded the decision, not a new authoritative
        transition — ``wrapper.concurrency.changed`` owns those.
        """
        self._serial._emit(
            events_module.WRAPPER_ROLLING_REFILL_TURN,
            iter_num=None,
            reservations=reservations,
            effective_lane_limit=effective_lane_limit,
        )

    def _collect_pool_safely(self) -> PoolCollection:
        """Peek the full AFK-ready pool for the serial-required demand check.

        A source failure degrades to an **incomplete** empty collection (a
        genuine serial Iteration re-collects the pool itself and owns the real
        error path), so a transient collection error never crashes the driver
        loop — and never passes itself off as an empty **Pool** either.

        Deliberately silent about **Pool** exclusions (#303): this is a peek,
        and the serial Iteration this peek may provoke re-collects and reports
        them itself. Reporting here would emit the same exclusion twice for one
        candidate.
        """
        try:
            return self._source.collect_pool()
        except Exception as exc:
            self._diag.warning(
                "parallel pool peek failed: %s: %s; treating as unread",
                type(exc).__name__, exc,
            )
            return PoolCollection(complete=False)

    async def _guarded_lane_lifecycle(
        self, reservation: rolling_scheduler.Reservation
    ) -> None:
        """Run one reservation's lifecycle, capturing any crash for the driver.

        A bare :class:`asyncio.Task` swallows an unhandled exception silently
        (it only logs "exception was never retrieved" once garbage
        collected), which would quietly stop driving that Lane without ever
        surfacing to :meth:`_drive_rolling` — this stashes the first crash in
        :attr:`_crash` for the driver to re-raise on its own task, preserving
        the retired Wave's "crashed" outcome / exit-code contract.
        """
        try:
            await self._run_lane_lifecycle(reservation)
        except asyncio.CancelledError:
            if not self._stop_cancel_requested:
                raise
        except Exception as exc:  # pragma: no cover - defensive
            if self._crash is None:
                self._crash = exc

    async def _run_lane_lifecycle(
        self, reservation: rolling_scheduler.Reservation
    ) -> None:
        """Drive one reservation's lifecycle, releasing a **Lease** it still owes.

        A Lane task returning is *not* the end of the issue's work, which is
        the trap here. §3.9 frees a Lane the instant its contribution is
        admitted, and a contribution that finishes against a full
        **Integration backlog** parks: this task returns while the
        contribution is integrated later, from inside whichever other
        contribution's ``finalize()`` drains the FIFO. Releasing here would
        free the issue for a rival Run while this Run still intends to publish
        and close it — and would then trip this Run's *own* fence, so the
        parked contribution could never land.

        So the Lease is given back where the contribution finishes
        (:meth:`_finalize_contribution`, the single such seam), and this
        ``finally`` is only the net for a Lane that ended *before* it ever
        became a contribution — a failed worktree, a raise, a **Wind-down**
        cancellation. Without that net such a Lease would strand the issue for
        a whole TTL while this Run, still alive, moved on (ADR-0033 §5.3).

        Per Lane rather than per Run, which is the whole point in Parallel
        mode: every other Lane's Lease is untouched, so a Lane that crashes
        frees its own issue and nobody else's.
        """
        try:
            await self._drive_lane_lifecycle(reservation)
        finally:
            ref = reservation.item.ref
            still_owed = any(
                contribution.ref == ref
                for contribution in self._open_lane_contributions.values()
            )
            if not still_owed:
                self._release_lane_lease(ref)

    def _take_lane_lease(self, item: AfkReadyItem) -> str | AdmissionRefusal | None:
        """Take ``item``'s **Lease** — Lane **Pickup**'s last step — or say why not.

        Returns the **Pickup skip** refusal, or ``None`` to admit the item.

        Placed where the serial path places it (§2.4): the last step of
        **Pickup**, after routing has admitted the candidate and *before*
        classification, which is where serial `admit` takes it too. So a
        candidate this Lane would have refused anyway never costs a round trip
        or a Lease; a lost race costs that round trip and nothing else,
        because no worktree exists yet (§2.3); and the classifier's label
        writes — an irreversible tracker side effect — never land on an issue
        a rival Run holds.

        Only issues are Lease-governed, discriminated by ``kind`` and never by
        ref type — a pull request's ``ref`` is an ``int`` exactly like an
        issue's, so leasing on the number alone would put PR #412 and issue
        #412 on one ref (ADR-0033). Today's membership read yields only
        issues; this keeps that a stated precondition rather than a silent one.
        """
        ref = item.ref
        if (
            self._lease is None
            or item.kind != "issue"
            or not isinstance(ref, int)
        ):
            return None
        take = self._lease.take(ref, report_failure=ref != self._lane_first_pin())
        if take.granted:
            self._lane_leases.add(ref)
            return None
        if self._lease.disabled():
            # This clone may never write a Lease ref, so a Lease here protects
            # nothing and refusing the work buys nothing. Same answer as no
            # lifecycle at all — the warning has already been issued once.
            return None
        if take.verdict == "refused":
            return _LEASE_HELD_ELSEWHERE
        assert take.reason is not None
        return AdmissionRefusal(
            reason=take.reason, unresolved=True,
            lease_phase=take.phase, lease_cause=take.cause,
        )

    def _lane_lease_unreadable(self, candidate: PoolCandidate) -> AdmissionRefusal | None:
        """Why ``candidate`` was passed over by a failed **Lease** take.

        The :class:`~git_loopy.rolling_pool.RollingPool`'s ``read_refused``
        seam. A candidate here is unknown rather than refused, so it ends the
        Run under ``preflight_failed`` — what the serial path already returns
        for the identical fault — instead of the ``all_skipped`` that would
        claim this Run could take no work from a Pool it never finished
        reading.
        """
        return self._lease_unreadable.get(candidate.ref)

    def _release_lane_lease(self, ref: int | str) -> None:
        """Give back one Lane's **Lease**, if *this Lane* took it.

        Gated on :attr:`_lane_leases` rather than on the ref alone, which is
        the ``kind`` discrimination in its release-side form. A pull request's
        ``ref`` is an ``int`` exactly like an issue's, so a bare-ref release
        would let a PR #412 contribution finishing delete issue #412's live
        Lease — freeing an issue this Run is still working, which is the
        collision the design exists to prevent. Only a ref a Lane actually
        took a Lease on is in the set, so nothing else can be released
        through here, including a Lease the serial path holds.

        Idempotent and never raising: it runs on every path out of a Lane,
        including the ones that ended before a Lease was ever taken.
        """
        if self._lease is None or not isinstance(ref, int):
            return
        if ref not in self._lane_leases:
            return
        self._lane_leases.discard(ref)
        self._lease.release(ref)

    def _leased(self, item: AfkReadyItem, action: str) -> bool:
        """**The fence**, on the Lane path — may this Lane still write ``action``?

        The same seam a serial **Iteration** asks (:meth:`AfkLoop._leased`),
        deliberately, so one implementation answers for both modes and a Lane
        cannot drift into a weaker reading of ownership than a serial
        Iteration has — including its ``kind`` discrimination, which is why
        this takes the item rather than the bare ref.

        Asked immediately before each individual side effect and never once
        for a batch (ADR-0033 §4.4). A Lane's are its publication onto base,
        the issue close that follows it, and the breadcrumb comment a terminal
        auto-resolution leaves — each separated from the last by a gate, an
        **Agent** session or a merge, so an answer taken at the start of
        Integration is not an answer at the end of it.
        """
        return self._serial._leased(item.ref, action, kind=item.kind)

    async def _drive_lane_lifecycle(
        self, reservation: rolling_scheduler.Reservation
    ) -> None:
        """One reservation's full lifecycle: setup, session, finish, Integration.

        The concurrent unit of Rolling dispatch (#219, ADR-0020): worktree
        creation, per-Lane setup, and the agent session for THIS reservation
        overlap with every other Lane's lifecycle task and any in-flight
        Integration — there is no barrier (criteria #2, #3). A worktree
        creation failure releases the reservation with no trace
        (:meth:`~git_loopy.rolling_scheduler.RollingScheduler.release`, §3.3)
        — no Lane contribution, no Summary row, no consumed
        ``max_iterations`` unit, no Strike, and the candidate stays eligible.
        Everything past that point mints a **Lane contribution** via
        :meth:`~git_loopy.rolling_scheduler.RollingScheduler.start_session`
        and is tracked by ``contribution_id`` — never ``lane_id`` — in
        ``self._lane_work`` (#219 §7), so it survives its Lane slot being
        freed for reuse. A contribution admitted to Integration is finished
        inline, still inside this task, serialized against every other
        contribution's Integration via ``self._integration_lock``.
        """
        assert self._scheduler is not None
        scheduler = self._scheduler
        item = reservation.item
        ref = item.ref

        def passed_over(reason: str) -> None:
            """Record this candidate as passed over before releasing it (#397).

            §3.3 releases a failed setup "with no trace", which was defensible
            while the trace nobody kept was of a candidate that simply stayed
            eligible for the next Lane. It is not defensible as the *only*
            record: a candidate whose ``task-type:`` label never parses is
            refused by every Lane forever, which is precisely the
            indefinitely-passed-over shape ADR-0032 exists to make visible.
            The release itself is unchanged — this leaves the record, not a
            different scheduling decision.
            """
            self._serial._emit_pickup_skipped(
                iter_num=None,
                issue=ref,
                reason=reason,
                position=reservation.position,
                considered=reservation.considered,
            )

        # An unspent `parallel-safe` Pin owns the next Lane (#430), and until a
        # Lane binds it each failure below is one of two things (#645): a read
        # or setup step that did not happen, which puts the Pin back to take
        # the next Lane (`pin_unread`), or an answer about the Pin, which
        # spends it after today's refusal handling (`pin_refused`). Any other
        # candidate keeps exactly today's handling.
        is_pin = ref == self._lane_first_pin()

        def pin_unread(read: str, what: str) -> None:
            self._note_unread_pin(read, what)
            self._release_lane_lease(ref)
            scheduler.release(
                reservation, retry_after=_ROLLING_EMPTY_POLL_INTERVAL
            )

        def pin_refused() -> None:
            if is_pin:
                self._serial.observe_pin_read(listed=True, read=PIN_READ_REFUSED)

        if not isinstance(ref, int):
            # Rolling-eligible candidates are always int refs
            # (`is_parallel_safe` requires it); this only defends a future
            # non-int ref from ever reaching a worktree/branch-name helper
            # that assumes one.
            passed_over("not an issue number")
            scheduler.release(reservation)
            return

        # Resolve this Lane's (model, effort) ONCE at Active-issue pickup —
        # the structural per-Lane seam per-issue routing hangs off (#148). An
        # invalid label is refused before an Issue clone exists. An unlabelled Lane
        # (or routing-off) yields the gated global default. `start_session`
        # binds the pair onto the Contribution, reused for this Lane's work AND
        # its later auto-resolution sessions.
        #
        # Routed *through the serial Pickup's own seam* (#408) so a Lane reads
        # the same **Escalation rung** ledger a serial Iteration does: the
        # ledger is keyed by issue, not by mode, so an issue that stalled
        # silently on either path is retried at the rung on whichever path
        # takes it next.
        try:
            resolution = self._serial._resolve_route(
                item,
                warn=lambda message, _ref=ref: self._diag.warning(
                    "lane #%s routing: %s", _ref, message
                ),
            )
        except TaskTypeError as exc:
            self._diag.error("lane #%s routing refused: %s", ref, exc)
            reason = f"routing refused: {exc}"
            passed_over(reason)
            self._rolling_refused[ref] = reason
            pin_refused()
            scheduler.release(reservation)
            return

        # **Taking the Lease is the last step of Pickup** (ADR-0033 §2.4), and
        # on the Lane path that is here — *before* classification, exactly
        # where serial `admit` takes it (:meth:`AfkLoop._take_lease_at_pickup`
        # runs last inside `admit`, and `_classify_at_pickup` then runs on the
        # candidate that already won). Routing has admitted the candidate, so
        # one this Lane would have refused anyway never costs a round trip or
        # a Lease; and no worktree exists yet, so a lost race costs that round
        # trip and nothing else (§2.3).
        #
        # Ordering it after classification would break the fence's whole
        # point. `_classify_at_pickup` is not a read: it applies `task-type:`
        # and `vX.Y.Z` labels to the issue, and spends a classifier session
        # doing it. A Lane that classified first would write twice onto an
        # issue a rival Run holds a live Lease on, and buy an AI session for
        # work it is about to be refused.
        refusal = self._take_lane_lease(item)
        if isinstance(refusal, AdmissionRefusal) and is_pin:
            pin_unread("lease", refusal.reason)
            return
        if refusal is not None:
            # Refused *candidacy* for the rest of this Run, not merely this
            # reservation. A bare release would hand the candidate straight
            # back to the scheduler, which refills from the same ordered pool
            # — a hot loop spending a remote round trip per turn for as long
            # as the rival holds it, exactly as the dynamic-route refusal
            # below describes. The serial ordered walk moves on by
            # construction (§8.2); the Lane path has to be told to.
            reason = refusal.reason if isinstance(refusal, AdmissionRefusal) else refusal
            self._diag.info("lane #%s passed over: %s", ref, reason)
            passed_over(reason)
            self._rolling_refused[ref] = reason
            if isinstance(refusal, AdmissionRefusal):
                # A failed take proved no refusal of the candidate.
                # Bounding the candidate is still right — see above — but the
                # Run must not then report it as work it was *refused*.
                self._lease_unreadable[ref] = refusal
            pin_refused()
            scheduler.release(reservation)
            return

        # The **Task-type classifier**'s second call site (#409, ADR-0029),
        # through the same shared seam. Deliberately *after* the refusal above:
        # a candidate whose human labelling is already broken is passed over,
        # not spent on. It runs before the worktree exists because what it
        # decides is the pair this Lane is created for.
        try:
            item, resolution = await self._serial._classify_at_pickup(
                item, routed=resolution, parallel_required=True
            )
        except DynamicRouteUnavailable as exc:
            if is_pin and isinstance(exc, _CandidateUnread):
                pin_unread(exc.read, exc.detail)
                return
            # The Lane half of AC11's explicit unavailable decision, and it
            # takes the candidate out of this Run's rolling pool exactly as the
            # routing refusal above does. Leaving it eligible looks kinder and
            # is not: the scheduler refills the freed reservation from the same
            # ordered pool, so the candidate comes straight back, buys another
            # assessment, and is refused again — a hot loop that spends the
            # whole routing-credit allowance and then spins on the exhausted
            # deadline for as long as the Run lasts. Refusing once is also what
            # AC10's "admit no additional routing calls after exhaustion"
            # actually requires of the caller.
            #
            # Releasing the reservation is still what "preserve already-running
            # work where possible" means here: every other Lane keeps its route
            # and its session, and the freed slot goes to a candidate that can
            # be routed rather than being held by one that cannot. The Lease
            # this Lane now holds goes back through
            # :meth:`_run_lane_lifecycle`'s ``finally``, which covers every
            # exit before a contribution exists.
            self._diag.warning("lane #%s dynamic route unavailable: %s", ref, exc)
            reason = f"dynamic route unavailable: {exc}"
            passed_over(reason)
            self._rolling_refused[ref] = reason
            pin_refused()
            scheduler.release(reservation)
            return
        if scheduler.stop_latched or not self._serial._account.ordinary_available:
            scheduler.release(reservation)
            return
        model = resolution.model
        reasoning_effort = resolution.reasoning_effort
        context_tier = resolution.context_tier
        try:
            base = self._git.head_sha()
        except git_module.GitError as exc:
            if is_pin:
                pin_unread("base_revision", str(exc))
                return
            self._diag.warning(
                "base head_sha for issue #%s failed: %s; releasing reservation",
                ref,
                exc,
            )
            passed_over(f"base revision failed: {exc}")
            scheduler.release(reservation)
            return
        # Even a failed setup can leave a branch or workspace behind. Never
        # reuse either: unlanded work belongs to that earlier attempt.
        self._lane_setup_attempts[ref] = self._lane_setup_attempts.get(ref, 0) + 1
        workspace_run_id = self._lane_workspace_run_id(ref)
        branch = git_module.lane_branch_name(workspace_run_id, ref)
        path = _issue_clone_path(self._workspace_root, workspace_run_id, ref)
        try:
            wt_git = self._git.add_issue_clone(path, branch=branch, base=base)
        except git_module.GitError as exc:
            if is_pin:
                pin_unread("worktree", str(exc))
                return
            self._diag.warning(
                "Issue clone setup for issue #%s failed: %s; releasing reservation",
                ref, exc,
            )
            passed_over(f"worktree setup failed: {exc}")
            scheduler.release(reservation)
            return

        lane_work = _LaneWork(
            item=item,
            branch=branch,
            path=path,
            git=wt_git,
            pre_sha=base,
            base_publications_at_cut=self._base_publications,
            profile_key=execution_profile_key(resolution.task_type_keys),
        )

        # Prepare the freshly created Issue clone before its agent session
        # starts (#65). Non-fatal: a broken environment still lets the agent
        # try, and one Lane's setup can never take down another's task.
        self._setup_issue_clone(lane_work.path, lane_work.item.ref)

        contribution = scheduler.start_session(
            reservation,
            model=model,
            reasoning_effort=reasoning_effort,
            context_tier=context_tier,
        )
        self._lane_work[contribution.contribution_id] = lane_work
        self._open_lane_contributions[contribution.contribution_id] = contribution
        host = self._host_for_contribution(contribution, lane_work)
        self._open_contribution_accounting(contribution, host=host)

        lane_binding = self._serial._new_active_issue_binding(
            None, allowed_refs=(ref,), lane_issue=ref
        )
        # The **Pickup** record, written where the binding is published rather
        # than where routing resolved (#397). Everything between those two
        # points can still pass the candidate over, and a Lane that emitted
        # "bound" and then a skip for the same issue would be two facts where
        # there is one. So the binding record is emitted only once the Lane
        # genuinely holds the issue, and every skip precedes it — the
        # resolution resolved above rides along on it (#407), because the pair
        # a Lane runs on is the same fact whether it is being carried to the
        # session or to a reader.
        self._serial._emit_pickup_bound(
            iter_num=None,
            issue=ref,
            reason=reason_for(item.ref, item.labels, pin=self._serial.live_pin),
            position=reservation.position,
            considered=reservation.considered,
            resolution=resolution,
            on_execution_host=True,
        )
        lane_binding.bind(ref, source="lane_pickup", at=datetime.now(timezone.utc))
        if ref == self._serial.live_pin:
            self._serial.observe_pin_read(listed=True, read=PIN_READ_BOUND)
        if is_pin:
            # Refill was held while the Pin's Lane was in setup (#645).
            self._capacity_freed.set()

        try:
            recent = self._git.recent_commits(5)
        except git_module.GitError as exc:
            self._diag.warning(
                "recent_commits failed: %s; using empty prefix", exc
            )
            recent = []
        commits_block = _format_recent_commits(recent)

        request = self._build_contribution_request(
            contribution, lane_work, commits_block, base_revision=base
        )
        if self._stop_cancel_requested:
            self._salvage_and_reclaim_lane_workspace(lane_work)
            disposition = scheduler.finish_terminal_failure(
                contribution,
                reoffer=False,
                reason=rolling_scheduler.REASON_OPERATOR_STOP,
            )
            assert disposition == rolling_scheduler.TERMINAL
            if lane_work.reclaimed:
                self._lane_work.pop(contribution.contribution_id, None)
            self._finalize_contribution(contribution, published=False)
            return
        supervision_started = time.monotonic()
        # Local sessions use AccountClient; an external host's admission is
        # this dispatch boundary, and its positive evidence arrives in Events.
        external_probe = (
            self._serial._account.admit(ordinary=True)
            if self._execution_host is not None else False
        )
        try:
            outcome = await host.run_contribution(request)
        except BaseException:
            self._serial._account.finished(external_probe, successful=False)
            raise
        if self._execution_host is not None:
            interaction = False
            account_watch = session_outcome_module.SessionOutcomeWatch()
            for event in outcome.events:
                account_watch.observe(event)
                error = session_outcome_module.SessionError.from_event(event)
                if error is not None:
                    interaction = False
                elif (
                    event.get("type") == events_module.ASSISTANT_MESSAGE
                    and event.get("content")
                ) or (
                    event.get("type") == events_module.USAGE_TOKENS
                    and (event.get("output") or 0) > 0
                    and not event.get("content_filtered")
                ):
                    interaction = True
            # The remote artifact is one refusal observation, normalized like a
            # local ending: a later descriptive error cannot mask it, and
            # replaying the same Events later is not another cooldown.
            endpoint_error = session_error_for_control(
                account_watch, outcome.ending.error if outcome.ending is not None else None,
            )
            if account_refusal(endpoint_error):
                assert endpoint_error is not None
                lane_work.account_error = endpoint_error
                self._serial._account.refuse(endpoint_error)
                if outcome.ending is not None:
                    outcome = dataclass_replace(
                        outcome, ending=dataclass_replace(outcome.ending, error=endpoint_error),
                    )
            self._serial._account.finished(
                external_probe,
                successful=interaction and outcome.ending is not None
                and outcome.ending.termination is session_outcome_module.SessionTermination.COMPLETED,
            )
        if outcome.ending is not None and account_refusal(outcome.ending.error):
            # Delivery can fail later without disproving that this session ran.
            lane_work.account_error = outcome.ending.error
            lane_work.account_ending = outcome.ending
        self._account_supervised_contribution(
            contribution, host, since=supervision_started
        )
        if isinstance(outcome, execution_host_module.ContributionFailure):
            self._diag.warning(
                "lane #%s execution host (%s) %s: %s (%s)",
                ref, host.placement, outcome.classification, outcome.reason, outcome.detail,
            )
            self._cleanup_injected_host_worktree(
                lane_work,
                discard_branch=outcome.classification != "breach",
            )
            self._finish_terminal_host_failure(
                contribution, lane_work, outcome
            )
            return

        self._host_setup_pressure.record_successful_dispatch()
        if outcome.remote is not None:
            assert outcome.ref is not None
            # Ingested *before* materialization is attempted, because the
            # artifact has already been read and every failure path below
            # returns. A fetch that cannot reach the remote says nothing about
            # what the session did, and erasing hours of Events over it would
            # leave the operator a terminal failure with no account of the work
            # that preceded it.
            self._ingest_contribution_events(contribution, outcome.events)
            materialized = self._materializer.materialize(
                remote=outcome.remote,
                ref=outcome.ref,
                completion_sha=outcome.sha,
                destination_branch=(
                    f"git-loopy/{workspace_run_id}/materialized/issue-{ref}"
                ),
            )
            if not isinstance(materialized, materialization_module.Materialized):
                self._cleanup_injected_host_worktree(lane_work, discard_branch=True)
                if isinstance(materialized, materialization_module.Breach):
                    failure = execution_host_module.ContributionFailure(
                        reason=materialized.reason,
                        classification="breach",
                        ending=outcome.ending,
                        detail=materialized.detail,
                    )
                else:
                    failure = execution_host_module.ContributionFailure(
                        reason="remote_materialization_stalled",
                        classification="stall",
                        ending=None,
                        detail=materialized.detail,
                    )
                self._finish_terminal_host_failure(contribution, lane_work, failure)
                return
            outcome = dataclass_replace(
                outcome, branch=materialized.branch, remote=None, ref=None
            )

        # Reclaim the local placeholder *before* adopting the host's branch: a
        # host that contributed on a branch of its own leaves the deterministic
        # Lane branch holding nothing, and §F's collection rule cannot reach it
        # (it is neither merged into base nor named by the closing issue).
        assert outcome.branch is not None
        self._cleanup_injected_host_worktree(
            lane_work, discard_branch=lane_work.branch != outcome.branch
        )
        lane_work.branch = outcome.branch
        lane_outcome = outcome.ending
        assert lane_outcome is not None
        try:
            lane_outcome = self._prepare_lane_publication(lane_work, lane_outcome)
        except git_module.GitError as exc:
            self._diag.error(
                "lane #%s: cannot separate Checkpoints from publication; "
                "preserving %s unpublished: %s", ref, lane_work.branch, exc,
            )
            self._finish_terminal_host_failure(
                contribution, lane_work,
                execution_host_module.ContributionFailure(
                    reason="checkpoint_publication_unverified",
                    classification="stall", ending=None, detail=str(exc),
                ),
                reoffer=False,
            )
            return
        scope = self._contribution_iter.get(contribution.contribution_id)
        if scope is not None:
            scope.ending = lane_outcome.outcome
        # Offered to the **Escalation rung**'s ledger before it is said out
        # loud (#408): a Lane that stalled silently is evidence about the
        # *issue*, and the Pickup that acts on it may well be a serial one.
        self._serial._observe_session_ending(lane_work.item.ref, lane_outcome)
        _report_session_outcome(
            self._diag, ref=lane_work.item.ref, record=lane_outcome
        )

        # One progress fact per contribution (#403): the ending the outcome
        # carries is what the scheduler is told, so a contribution's
        # disposition can never contradict the ending just reported for it.
        # Preparation excludes Checkpoints for every host before this boundary.
        #
        # The Lane-work boundary (#681, ADR-0065): only a session that returned
        # a captured outcome reaches it, so every host failure, a pre-session
        # Stop and Run-exit reclamation have already returned above. What
        # follows it is exactly one of admitted, parked, or an
        # ``unchanged_branch`` end.
        self._emit_contribution_event(
            contribution, events_module.WRAPPER_CONTRIBUTION_WORK_FINISHED
        )
        if self._serial._account_affected(lane_outcome.error):
            self._serial._account_issues.add(lane_work.item.ref)
            self._serial._diagnose_account_closure(lane_work.item.ref)
            scheduler.finish_terminal_failure(
                contribution, reoffer=False, reason="account_failure",
            )
            scheduler.release_attempt(contribution.ref)
            self._finalize_contribution(contribution, published=False)
            return
        disposition = scheduler.finish_work(
            contribution, changed=lane_outcome.progressed
        )
        if disposition == rolling_scheduler.TERMINAL:
            if lane_work.reclaimed:
                self._lane_work.pop(contribution.contribution_id, None)
            self._finalize_contribution(contribution, published=False)
            return
        if disposition == rolling_scheduler.ADMITTED:
            # Direct admission: said before the Lane is offered again, and
            # before Integration, so the stream never reads a refill as
            # having happened while this contribution was still waiting.
            self._emit_contribution_event(
                contribution, events_module.WRAPPER_INTEGRATION_ADMITTED
            )
            # §3.9: the Lane slot is free again *now*, while this task carries
            # on through Integration (and possibly K auto-resolution sessions).
            self._capacity_freed.set()
            await self._integrate_contribution(contribution)
            return
        # PARKED (§3.9, §4.1): the H=2 Integration backlog is full, so this
        # contribution's Lane is retained and its state stays in
        # `self._lane_work`. It is finalized later, from inside whichever
        # OTHER contribution's `finalize()` drains the FIFO — see
        # `_integrate_contribution`'s recursive admission handling. The
        # parked record is the operator's evidence that the Lane is still
        # held; admission, when a slot frees, is a later event.
        self._emit_contribution_event(
            contribution, events_module.WRAPPER_INTEGRATION_PARKED
        )

    def _setup_issue_clone(self, path: Path, ref: int | str) -> None:
        """Prepare a Lane's freshly created Issue clone before its session (#65).

        Runs the injected :class:`~git_loopy.worktree.WorktreeSetup` — the
        configured ``GIT_LOOPY_WORKTREE_SETUP`` command or a best-effort
        auto-detected install — in ``lane_work.path``. A setup **failure is
        surfaced** (a warning, never silently ignored) but never aborts the
        Lane: a broken environment still lets the agent try (its own feedback
        loops then fail visibly), and one Lane's setup can never take down
        another Lane's concurrent task.
        """
        try:
            result = self._worktree_setup.run(path)
        except Exception as exc:  # never let setup abort the Lane
            self._diag.warning(
                "worktree setup for issue #%s raised %s: %s; continuing",
                ref, type(exc).__name__, exc,
            )
            return
        if not result.ran:
            return
        if result.passed:
            self._diag.info(
                "worktree setup for issue #%s ran %r",
                ref, result.command,
            )
            return
        self._diag.warning(
            "worktree setup for issue #%s FAILED (exit %s): %r; continuing "
            "(agent will still run). Output tail: %s",
            ref, result.returncode, result.command,
            result.output_tail,
        )

    def _build_contribution_request(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
        commits_block: str,
        *,
        base_revision: str,
    ) -> execution_host_module.ContributionRequest:
        """Build the Execution host seam's one input shape for this Lane.

        Carries exactly what spec #445 §A names — issue reference, rendered
        prompt, base revision, resolved model/reasoning pair, the Effective
        Skill policy, and the Run's ``run_id`` — and nothing about *how* the
        host should do the work.
        """
        prompt = (
            f"Previous commits: {commits_block} "
            f"Issues: {lane_work.item.rendered_block} {self._prompt_text}"
        )
        return execution_host_module.ContributionRequest(
            issue_ref=lane_work.item.ref,
            prompt=prompt,
            base_revision=base_revision,
            model=contribution.model,
            reasoning_effort=contribution.reasoning_effort,
            context_tier=contribution.context_tier,
            skill_policy=self._skill_exposure,
            run_id=self._lane_remote_run_id(lane_work.item.ref),
            profile_key=lane_work.profile_key,
        )

    def _host_for_contribution(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
    ) -> execution_host_module.ExecutionHost:
        """Return the supplied host or a local adapter bound to this Lane."""
        if self._execution_host is not None:
            return self._execution_host

        async def runner(
            request: execution_host_module.ContributionRequest,
        ) -> execution_host_module.LocalRunResult:
            return await self._run_local_contribution(
                request, contribution, lane_work
            )

        return execution_host_module.LocalExecutionHost(runner=runner)

    def _finish_terminal_host_failure(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
        outcome: execution_host_module.ContributionFailure,
        *,
        reoffer: bool = True,
    ) -> None:
        """Finalize a host failure before it can reach Integration."""
        assert self._scheduler is not None
        # Whatever the host managed to observe reaches the Run's stream even
        # though the contribution is lost: a terminal failure with no account
        # of the work that preceded it is the one thing an operator cannot
        # debug afterwards, because the machine that held the logs is gone.
        self._ingest_contribution_events(contribution, outcome.events)
        ending = lane_work.account_ending or outcome.ending
        account_failed = self._serial._account_affected(
            lane_work.account_error or (ending.error if ending is not None else None)
        )
        if account_failed:
            self._serial._account_issues.add(lane_work.item.ref)
            self._serial._diagnose_account_closure(lane_work.item.ref)
        if outcome.classification == "never_started":
            self._host_setup_pressure.record_dispatch_failure()
            if self._host_setup_pressure.exhausted:
                self._dispatch_failures_exhausted = True
                self._diag.error(
                    "execution host repeatedly refused Lane dispatch; "
                    "ending the Run as an environment failure"
                )
        if outcome.classification == "breach" or (account_failed and ending is not None):
            # An account-refused session ran and spent its work unit, even if
            # its delivery later failed.
            self._host_setup_pressure.record_successful_dispatch()
            assert ending is not None
            scope = self._contribution_iter.get(contribution.contribution_id)
            if scope is not None:
                scope.ending = ending.outcome
            self._serial._observe_session_ending(lane_work.item.ref, ending)
            _report_session_outcome(
                self._diag, ref=lane_work.item.ref, record=ending
            )

        disposition = self._scheduler.finish_terminal_failure(
            contribution,
            reoffer=reoffer and outcome.classification != "breach" and not account_failed,
            reason=(
                "account_failure"
                if account_failed
                else _terminal_reason_for(outcome)
            ),
        )
        assert disposition == rolling_scheduler.TERMINAL
        if lane_work.reclaimed:
            self._lane_work.pop(contribution.contribution_id, None)
        self._finalize_contribution(contribution, published=False)

    async def _run_local_contribution(
        self,
        request: execution_host_module.ContributionRequest,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
    ) -> execution_host_module.LocalRunResult:
        """The ``local`` Execution host's runner (#447).

        This is exactly today's Lane-contribution mechanics — run the agent
        session (:meth:`_run_lane_session`), then account for it and
        Checkpoint a dirty tree (:meth:`_account_lane`) — reached through
        :class:`~git_loopy.execution_host.LocalExecutionHost` rather than
        called directly, so every Lane contribution now travels through the
        seam with today's behaviour otherwise unchanged. The session ending
        travels back on the outcome itself. The local runner is also the
        **inline reclaim** actor (#452): once the Checkpoint result is known
        and the worktree state is read for the host's verification, it hands
        the workspace to salvage.
        """
        signals = await self._run_lane_session(
            contribution, lane_work, request.prompt
        )
        changed, checkpoint_ok = self._account_lane(contribution, lane_work)
        ending = session_outcome_module.resolve_session_outcome(
            termination=signals.termination,
            progressed=changed,
            error=signals.error,
            content_filtered=signals.content_filtered,
            no_more_tasks=signals.no_more_tasks,
        )
        try:
            sha = lane_work.git.head_sha()
        except git_module.GitError:
            sha = None
        try:
            dirty = lane_work.git.is_dirty()
            untracked = lane_work.git.has_untracked()
            verification_error = None
        except git_module.GitError as exc:
            dirty, untracked = False, False
            verification_error = f"could not verify worktree state: {exc}"
        self._salvage_and_reclaim_lane_workspace(lane_work)
        if not lane_work.source_imported and not dirty and not untracked:
            verification_error = "could not preserve the Issue clone in the source"
        return execution_host_module.LocalRunResult(
            branch=lane_work.branch,
            sha=sha,
            dirty=dirty,
            untracked=untracked,
            ending=ending,
            checkpoint_ok=checkpoint_ok,
            verification_error=verification_error,
        )

    def _cleanup_injected_host_worktree(
        self, lane_work: _LaneWork, *, discard_branch: bool = False
    ) -> None:
        """Reclaim the local placeholder a substituted host did not use.

        Dispatch always cuts the deterministic Issue clone and branch locally,
        because that is what the ``local`` placement needs. A substituted host
        that never ran, or that contributed on a branch of its own, leaves that
        placeholder holding nothing — and ADR-0050 §F's collection rule cannot
        reach it, since it is neither merged into base nor named by the closing
        issue. ``discard_branch`` is how the caller says so; a placeholder the
        host *did* contribute on is the contribution's own branch and is kept.

        **Salvage** runs first all the same, because this method cannot know
        the tree is clean — but a salvage commit does not buy a declined
        placeholder a reprieve. Retaining it would strand the deterministic
        branch that the very re-offer a blameless failure asks for needs to cut
        again. So the branch goes whenever the workspace was reclaimed; the one
        case that keeps it is the one case salvage keeps the workspace for.
        """
        if self._execution_host is not None:
            self._salvage_and_reclaim_lane_workspace(lane_work)
            if discard_branch and lane_work.reclaimed:
                self._delete_branch_safely(lane_work.item.ref, lane_work.branch)

    def _ingest_contribution_events(
        self,
        contribution: rolling_scheduler.Contribution,
        remote_events: Iterable[Mapping[str, Any]],
    ) -> None:
        """Put a remote contribution's batched, late Events on the Run's stream.

        A local contribution emits onto the shared trace as it works, so there
        is nothing to ingest. A remote one cannot: GitHub Actions publishes no
        supported live log stream, so its Events arrive together, after the
        fact, as an end-of-job artifact — **backdated**, and that is the point.
        Their wall-clock ``ts`` is the only honest timing a batched stream
        still carries, so nothing here re-stamps it. The host has already
        stripped the monotonic observation field (a remote machine's monotonic
        clock shares no origin with this one), and re-stamping *that* would
        collapse a six-hour contribution onto the instant its artifact was
        read.

        What ingest does add is the identity triple, exactly as
        :meth:`_emit_contribution_event` does for a locally-produced record:
        without it the Dashboard and a replaying reader would have a stream
        belonging to no issue, arriving long after the Lane slot that started
        it was reused.
        """
        for remote_event in remote_events:
            envelope = dict(remote_event)
            envelope.update(
                contribution_id=contribution.contribution_id,
                lane_id=contribution.lane_id,
                issue=contribution.ref,
                # The key the rollup selects a contribution's scope on. A
                # conforming host is not obliged to have stamped it --- the
                # seam's contract is "this contribution's Events, in whatever
                # form the host produced them" --- so an unstamped stream would
                # be logged and then quietly omitted from the accounting.
                lane_issue=contribution.ref,
                iter=None,
                # A retry Lane's host saw the attempt-suffixed identity; the
                # stream belongs to the actual Run.
                run_id=self._run_id,
            )
            self._serial._emitter.dispatch(envelope)
            # The Run-scoped Consumption observer, which the emitter does not
            # carry (#309): its own observer is the rollup alone, while
            # AI-credit pressure is measured by the cost meter chained into
            # `_session_observer`. A local session reaches that meter through
            # its event observer; a remote one has no session here to reach it
            # with, so ingest is where its tokens have to land -- otherwise a
            # Run could spend its whole allowance remotely and still believe
            # credit pressure was unknown.
            self._serial._observe_ingested_consumption(envelope)

    def _account_supervised_contribution(
        self,
        contribution: rolling_scheduler.Contribution,
        host: execution_host_module.ExecutionHost,
        *,
        since: float,
    ) -> None:
        """Charge a non-local contribution the time the orchestrator supervised it.

        ``agent_seconds`` is accumulated inside
        :meth:`_run_local_agent_session`, which only the ``local`` placement
        reaches. A contribution that ran on another machine would therefore
        report **zero** agent time for work that took hours, and the Summary
        and the Dashboard would render a six-hour remote contribution as
        instantaneous.

        The orchestrator cannot observe a remote session directly — liveness is
        coarse and the Events are late — but it *can* honestly measure the span
        it held the contribution's handle across, which is bounded by the same
        six-hour job cap the session is. So that span is what a non-local
        placement reports. The local placement is untouched: its measurement is
        strictly better, and widening it to the whole seam call would fold
        worktree setup and the **Checkpoint** into agent time.
        """
        if host.placement == execution_host_module.LOCAL_EXECUTION_HOST_PLACEMENT:
            return
        scope = self._contribution_iter.get(contribution.contribution_id)
        if scope is None:  # pragma: no cover - defensive
            return
        scope.agent_seconds += max(0.0, time.monotonic() - since)

    def _salvage_and_reclaim_lane_workspace(self, lane_work: _LaneWork) -> None:
        """**Salvage** a **Lane workspace**, then reclaim it (#452, #445 §F).

        The one rule every reclamation actor applies, so that no actor has to
        know whether some earlier step happened to capture the tree: a dirty
        workspace is committed to its own Lane branch as a **Checkpoint** —
        the same message and trailer an ordinary Checkpoint uses, and so
        close-keyword-free — and only then is the directory reclaimed.

        Because nothing is destroyed, reclamation needs no retention policy.
        A workspace is preserved on exactly one condition: salvage itself
        failed, which is the one case where reclaiming would lose work. That
        is why the inline reclaim on a normal finish comes here too rather
        than reading its caller's Checkpoint outcome — a Checkpoint that
        failed leaves the tree dirty, and salvage is what decides.

        Deliberately **Event-free**, including no ``wrapper.checkpoint.recorded``
        (#445 §F): a Run that was interrupted did not work this issue, and a
        Checkpoint Event would light a **Queue** row for it in a trace that has
        no contribution to attach it to. Salvage makes cancelled work
        *recoverable*, not resumable — a later Run mints a new Lane branch for
        the issue rather than continuing this one.

        The outcome is read off ``lane_work.reclaimed`` rather than returned,
        so a caller cannot act on "salvage said so" while the workspace is
        still on disk.
        """
        if lane_work.reclaimed:
            return
        try:
            dirty = lane_work.git.is_dirty() or lane_work.git.has_untracked()
        except git_module.GitError as exc:
            self._diag.warning(
                "lane #%s salvage state check failed; preserving worktree %s: %s",
                lane_work.item.ref,
                lane_work.path,
                exc,
            )
            return
        if dirty:
            try:
                lane_work.git.add_all()
                lane_work.git.commit(checkpoint_message(lane_work.item.ref))
            except git_module.GitError as exc:
                self._diag.warning(
                    "lane #%s salvage Checkpoint failed; preserving worktree %s: %s",
                    lane_work.item.ref,
                    lane_work.path,
                    exc,
                )
                return
        self._remove_lane_workspace(lane_work)

    def _remove_lane_workspace(self, lane_work: _LaneWork) -> None:
        """Reclaim one **Lane workspace** whose work is already durable.

        Only ever reached from :meth:`_salvage_and_reclaim_lane_workspace`,
        which is what makes "nothing is destroyed" true of the reclaim rather
        than of any individual caller. A failed removal leaves ``reclaimed``
        false so a later actor tries again; it is never fatal, because a
        leftover directory is residue and losing the Run over it would trade a
        recoverable problem for an unrecoverable one.
        """
        if lane_work.reclaimed:
            return
        try:
            checkpoint = is_checkpoint_message(lane_work.git.branch_tip(lane_work.branch).message)
            lane_work.reclaimed = self._git.reclaim_issue_clone(
                lane_work.path, branch=lane_work.branch, checkpoint=checkpoint
            )
            lane_work.source_imported = True
        except git_module.GitError as exc:
            self._diag.warning(
                "Issue clone import/reclaim for %s failed: %s", lane_work.path, exc
            )

    def _reclaim_open_lane_workspaces(self) -> None:
        """Close out every Lane still live when the Rolling driver exits (#452).

        The **Run-exit** reclamation actor, and the one that covers the exits
        nobody planned: an exception out of the driver, and the cancellation a
        **Stop** performs. The inline reclaim only runs when a Lane returns
        through its own work boundary, which a cancelled Lane never does — so
        without this path an abnormally terminated Run stranded both the
        workspace *and* the contribution's accounting.

        Synchronous on purpose, and called from ``drive``'s ``finally`` behind
        no ``await``, so a second Stop gesture cannot abandon it.

        An involuntary interruption uses
        :data:`~git_loopy.rolling_scheduler.REASON_UNCHANGED_BRANCH`, preserving
        #452's contract.  An operator's second Stop instead uses
        :data:`~git_loopy.rolling_scheduler.REASON_OPERATOR_STOP`, making the
        salvaged, unintegrated work visible without treating it as failure.

        An involuntarily interrupted contribution is also recorded as
        **abandoned**, which keeps it out of **Demotion** (see
        :attr:`finalized_contributions`). An operator-stopped contribution stays
        in that record and the explicit terminal-reason exclusion owns its
        blamelessness.
        """
        for contribution_id, lane_work in tuple(self._lane_work.items()):
            self._salvage_and_reclaim_lane_workspace(lane_work)
            if lane_work.reclaimed:
                self._lane_work.pop(contribution_id, None)
        for contribution in tuple(self._open_lane_contributions.values()):
            if contribution.reason is not None:  # pragma: no cover - defensive
                continue
            assert self._scheduler is not None
            reason = (
                rolling_scheduler.REASON_OPERATOR_STOP
                if self._stop_cancel_requested
                else rolling_scheduler.REASON_UNCHANGED_BRANCH
            )
            if reason == rolling_scheduler.REASON_UNCHANGED_BRANCH:
                self._abandoned_at_exit.add(contribution.contribution_id)
            self._scheduler.finish_terminal_failure(
                contribution,
                reoffer=False,
                reason=reason,
            )
            self._finalize_contribution(contribution, published=False)

    async def _run_lane_session(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
        prompt: str,
    ) -> _LaneSessionSignals:
        """Run one Lane contribution's SDK session, pinned to its worktree.

        Concurrent by construction with every other Lane's session and any
        in-flight Integration (#219, ADR-0020) — bulletproof like the retired
        Wave's ``_run_lane_session``: a timeout, a send failure, or a
        session-lifecycle error is swallowed so one Lane can never abort
        another's task or the driver loop; the caller then accounts and finishes
        the contribution as no-progress.

        What it now returns instead of logging (#403): the two halves of the
        ending only this method can see — how the wait came back, and the
        structured identity of any failure the harness reported on the way. The
        ending itself is resolved by the caller, because the missing half is
        whether the Lane's branch carries anything, and that is not known until
        the Lane is accounted.

        ``prompt`` arrives fully rendered (#447): the Execution host seam's
        :class:`~git_loopy.execution_host.ContributionRequest` carries the
        already-assembled prompt
        (:meth:`_ParallelLoop._build_contribution_request`), so this method
        no longer reassembles it from a commit-log fragment.
        """
        send_timeout = self._config.send_timeout_seconds
        termination = session_outcome_module.SessionTermination.COMPLETED
        raised: session_outcome_module.SessionError | None = None
        watch = session_outcome_module.SessionOutcomeWatch()
        scope = self._contribution_iter.get(contribution.contribution_id)
        agent_started = time.monotonic()
        try:
            # `self._serial._session_observer` chains the rollup with the
            # Run-scoped `_cost_meter`. Feeding the rollup used to be unsafe
            # here — it held ONE "current Iteration" slot that concurrent Lane
            # sessions would have corrupted, so Lane Consumption reached
            # neither the Summary nor the durable Run summary (#219/#306). It
            # now holds one scope per **Lane contribution**, keyed by the
            # `lane_issue` every event this session records is stamped with
            # (#310), so each Lane's tokens land in its own contribution's row
            # however many other Lanes are running.
            #
            # The Run-scoped `_cost_meter` half is what AI-credit pressure is
            # judged against (#309): it holds no per-scope slot, only a running
            # total, so without it a Parallel Run could never price itself and
            # credit pressure would stay permanently unknown.
            async with IterationSession(
                self._client,
                config=self._config,
                event_log=self._writers.event_log,
                sinks=self._sinks,
                run_id=self._run_id,
                iter_num=scope.iter_num if scope is not None else 0,
                model=contribution.model,
                reasoning_effort=contribution.reasoning_effort,
                context_tier=contribution.context_tier,
                working_directory=str(lane_work.git.root),
                sandbox_policy=self._serial._agent_sandbox_policy(lane_work.git.root),
                issue_ref=lane_work.item.ref,
                skill_exposure=self._skill_exposure,
                profile_key=lane_work.profile_key,
                event_observer=_ChainedObserver(
                    observers=tuple(
                        observer
                        for observer in (
                            self._serial._session_observer,
                            watch,
                            self._serial._harness_capacity_observer(
                                issue=lane_work.item.ref,
                                model=contribution.model,
                                effort=contribution.reasoning_effort,
                                context_tier=contribution.context_tier,
                                iter_num=scope.iter_num if scope is not None else 0,
                            ),
                        )
                        if observer is not None
                    )
                ),
            ) as sdk_session:
                try:
                    if self._stop_cancel_requested:
                        raise asyncio.CancelledError
                    from .lane_session import run_lane_session

                    await self._await_agent(
                        run_lane_session(
                            sdk_session, prompt, timeout=send_timeout,
                            lead_time=self._config.wrap_up_lead_seconds,
                        ),
                        name=(
                            "git-loopy-lane-"
                            f"{contribution.contribution_id}-agent"
                        ),
                    )
                except asyncio.TimeoutError:
                    termination = session_outcome_module.SessionTermination.TIMED_OUT
                except Exception as exc:
                    termination = session_outcome_module.SessionTermination.CRASHED
                    raised = session_outcome_module.SessionError.from_exception(
                        exc, origin="send"
                    )
        except Exception as exc:
            termination = session_outcome_module.SessionTermination.CRASHED
            raised = session_outcome_module.SessionError.from_exception(
                exc, origin="session_lifecycle"
            )
        if scope is not None:
            scope.agent_seconds += max(0.0, time.monotonic() - agent_started)
        return _LaneSessionSignals(
            termination=termination,
            error=session_error_for_control(watch, raised),
            content_filtered=watch.content_filtered,
            no_more_tasks=watch.no_more_tasks,
        )

    def _account_lane(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
    ) -> tuple[bool, bool]:
        """Post-session per-Lane commit accounting + Issue clone Checkpoint.

        Reads the Lane branch's post-session head, emits one
        ``wrapper.commit.recorded`` per new commit (each Lane's Consumption
        attributed to its own issue), then captures any dirty / untracked
        work in an Issue clone Checkpoint on the Lane branch (ADR-0004).

        Returns:
            ``(changed, checkpoint_ok)`` for
            :meth:`~git_loopy.rolling_scheduler.RollingScheduler.finish_work`
            (#219 §3.7-3.10, amended by #905): ``changed`` is ``True`` iff the
            branch carries agent commits, not Checkpoints. ``checkpoint_ok``
            is ``False`` only on an actual Checkpoint *failure*, never on
            "nothing to checkpoint".
        """
        wt_git = lane_work.git
        ref = lane_work.item.ref
        if lane_work.pre_sha is None:
            new_commits: list[git_module.Commit] = []
        else:
            try:
                head = wt_git.head_sha()
                new_commits = wt_git.commits_between(lane_work.pre_sha, head)
            except git_module.GitError as exc:
                self._diag.warning(
                    "lane #%s commit accounting failed: %s", ref, exc
                )
                new_commits = []

        for c in new_commits:
            event_type = (
                events_module.WRAPPER_CHECKPOINT_RECORDED
                if is_checkpoint_message(c.message)
                else events_module.WRAPPER_COMMIT_RECORDED
            )
            self._serial._emit(
                event_type,
                iter_num=None,
                sha=c.sha,
                subject=c.subject,
                date=c.date,
                issue=ref,
                lane_issue=ref,
            )

        _, checkpoint_ok = self._maybe_checkpoint_lane(lane_work)
        changed = any(not is_checkpoint_message(c.message) for c in new_commits)
        return changed, checkpoint_ok

    def _prepare_lane_publication(
        self, lane_work: _LaneWork,
        ending: session_outcome_module.SessionOutcomeRecord,
    ) -> session_outcome_module.SessionOutcomeRecord:
        """Keep the completed Lane intact; Integration receives only its agent tip."""
        if lane_work.pre_sha is None:
            raise git_module.GitError(["log"], 1, "Lane base revision is unknown")
        tip = self._git.branch_tip(lane_work.branch).sha
        commits = self._git.commits_between(lane_work.pre_sha, tip)
        checkpoints = [c for c in commits if is_checkpoint_message(c.message)]
        if not checkpoints:
            return ending
        lane_work.has_checkpoints = True
        self._preserve_lane_checkpoint(lane_work, checkpoints[0].sha)
        agent_commits = [c for c in commits if not is_checkpoint_message(c.message)]
        if agent_commits:
            lane_work.publication_sha = agent_commits[0].sha
            if any(
                is_checkpoint_message(c.message)
                for c in self._git.commits_between(
                    lane_work.pre_sha, lane_work.publication_sha
                )
            ):
                raise git_module.GitError(
                    ["log"], 1, "agent history includes a Checkpoint; refusing to publish it"
                )
        return session_outcome_module.resolve_session_outcome(
            termination=ending.termination,
            progressed=bool(agent_commits),
            error=ending.error,
            content_filtered=(
                ending.outcome is session_outcome_module.SessionOutcome.CONTENT_FILTERED
            ),
            no_more_tasks=(
                ending.outcome is session_outcome_module.SessionOutcome.NO_MORE_TASKS
            ),
        )

    def _preserve_lane_checkpoint(self, lane_work: _LaneWork, sha: str) -> None:
        """Push an immutable, issue-addressed Breadcrumb, never a base fallback."""
        ref = f"refs/heads/git-loopy-checkpoints/issue-{lane_work.item.ref}/{sha}"
        try:
            upstream = self._git.upstream()
            remote = upstream[0] if upstream is not None else "origin"
            if not self._git.remote_url(remote):
                raise git_module.GitError(["push"], 1, f"no remote {remote!r}")
            if not self._leased(lane_work.item, "Checkpoint preservation push"):
                raise git_module.GitError(["push"], 1, "Checkpoint push Lease fence denied")
            if not self._git.push_ref(remote, ref, sha, None):
                raise git_module.GitError(["push"], 1, "Checkpoint ref already differs")
        except git_module.GitError as exc:
            self._diag.warning(
                "lane #%s: Checkpoint push to %s failed; keeping local branch %s, "
                "never publishing the Checkpoint onto base: %s",
                lane_work.item.ref, ref, lane_work.branch, exc,
            )
            return
        self._diag.info(
            "lane #%s: Checkpoint preserved at %s on %s", lane_work.item.ref, ref, remote
        )
        if self._leased(lane_work.item, "Checkpoint breadcrumb comment"):
            self._source.comment(
                lane_work.item.ref,
                f"{CHECKPOINT_COMMENT_MARKER}\n"
                f"Checkpoint preserved at `{ref}` on remote `{remote}` (commit `{sha}`).\n\n"
                "This is unfinished work, not published onto base. The next attempt starts "
                "from base, not this Checkpoint. Inspect it explicitly if useful:\n\n"
                f"```sh\ngit fetch {remote} {ref}\ngit show FETCH_HEAD\n```",
            )

    def _maybe_checkpoint_lane(
        self, lane_work: _LaneWork
    ) -> tuple[str | None, bool]:
        """Issue clone Checkpoint on a Lane branch (ADR-0004, per-Lane).

        Mirrors :meth:`_Loop._maybe_checkpoint` but scoped to the Lane's own
        Issue clone and attributed to the Lane's issue.

        Returns:
            ``(sha, ok)`` — ``ok`` is ``False`` only when the dirty-check or
            the checkpoint commit itself failed, never when there was simply
            nothing to checkpoint, so :meth:`_run_lane_lifecycle` can tell
            "clean, nothing to do" apart from "a real failure" per §3.10 (a
            Checkpoint failure preserves the dirty worktree instead of
            tearing it down).
        """
        wt_git = lane_work.git
        ref = lane_work.item.ref
        try:
            dirty = wt_git.is_dirty()
            untracked = wt_git.has_untracked()
        except git_module.GitError as exc:
            self._diag.warning(
                "lane #%s checkpoint dirty-check failed: %s; skipping", ref, exc
            )
            return None, False
        if not (dirty or untracked):
            return None, True
        try:
            wt_git.add_all()
            sha = wt_git.commit(checkpoint_message(ref))
        except git_module.GitError as exc:
            self._diag.warning(
                "lane #%s checkpoint commit failed: %s; continuing without it",
                ref, exc,
            )
            return None, False
        self._serial._emit(
            events_module.WRAPPER_CHECKPOINT_RECORDED,
            iter_num=None,
            sha=sha,
            issue=ref,
            lane_issue=ref,
        )
        return sha, True

    async def _integrate_contribution(
        self, contribution: rolling_scheduler.Contribution
    ) -> None:
        """Integrate one admitted contribution, then drain whatever it frees.

        Runs from inside whichever Lane lifecycle task got ``ADMITTED`` (or
        recursively, from inside another contribution's own ``finalize()``,
        for one newly-admitted from the parked FIFO) — serialized against
        every other contribution's Integration via ``self._integration_lock``
        so the shared main worktree never sees two concurrent merges, while
        every OTHER Lane's environment setup and session continue unblocked
        (#219, ADR-0020, criteria #2/#3). A contribution's Lane slot is
        already free the instant it was admitted
        (:meth:`~git_loopy.rolling_scheduler.RollingScheduler.finish_work`);
        this only finishes the contribution itself, tracked by
        ``contribution_id`` — never ``lane_id`` — so it correctly survives
        that Lane moving on to a new issue (#219 §7, criterion #7).
        """
        assert self._scheduler is not None
        async with self._integration_lock:
            # Once per Integration, when this contribution takes the
            # serialization — before the stage is cut, so a stage that
            # cannot be cut still records both. Recovery reuses the stage
            # and does not re-enter here.
            self._emit_contribution_event(
                contribution, events_module.WRAPPER_INTEGRATION_STARTED
            )
            lane_work = self._lane_work.get(contribution.contribution_id)
            self._emit_contribution_event(
                contribution,
                events_module.WRAPPER_INTEGRATION_BRANCH_OBSERVED,
                base_publications_since_cut=self._publications_since_cut(lane_work),
            )
            if lane_work is None:  # pragma: no cover - defensive
                self._diag.error(
                    "integration #%s: missing lane state for contribution %s",
                    contribution.ref, contribution.contribution_id,
                )
                published = False
            else:
                published = await self._integrate_lane(contribution, lane_work)
            # Sampled after the gate's await (#901), so a latch the driver
            # makes meanwhile is not misreported as this contribution's.
            latched_before = self._scheduler.serial_latched
            newly_admitted = self._scheduler.finalize(
                contribution, published=published,
                reason=(
                    "account_failure"
                    if lane_work is not None and lane_work.account_interrupted
                    else None
                ),
            )
            if latched_before != self._scheduler.serial_latched:
                # §5.2: an unpublished contribution requests serial service of
                # its own. Reported on the same terms as the peek's latch —
                # refill has stopped and the operator is owed the reason —
                # with no count, because nothing counted the serial half here.
                # On the transition only: a second failed contribution while
                # demand is already latched stops no refill that is not already
                # stopped, and its own `wrapper.contribution.end` carries the
                # same `serial_fallback` disposition. The peek obeys the same
                # rule by being skipped entirely once latched.
                self._report_serial_latch(
                    ref=contribution.ref,
                    reason=rolling_scheduler.REASON_SERIAL_FALLBACK,
                    serial_required=None,
                )
            self._finalize_contribution(contribution, published=published)
            if PublicationJournal(self._git).path.exists():
                raise PublicationError(
                    "Publication reconciliation required: pending base publication; "
                    "preserving work and stopping before fresh execution"
                )
            # FIFO admission follows the freeing contribution's end, still
            # inside the lock, so the freed Lane cannot be refilled between
            # the two records. Direct admission was already said at the
            # Lane-work boundary; this loop is only the parked FIFO.
            for admitted in newly_admitted:
                self._emit_contribution_event(
                    admitted, events_module.WRAPPER_INTEGRATION_ADMITTED
                )
        # §4.4: this finalize freed an **Integration backlog** slot, lifting
        # backpressure, and each contribution it admitted from the parked FIFO
        # released the Lane that contribution had been retaining (§4.3).
        self._capacity_freed.set()
        for admitted in newly_admitted:
            await self._integrate_contribution(admitted)

    def _open_contribution_accounting(
        self,
        contribution: rolling_scheduler.Contribution,
        *,
        host: execution_host_module.ExecutionHost,
    ) -> None:
        """Open one **Lane contribution**'s own accounting scope (#310).

        Rolling dispatch has no round, so there is no round boundary to hang
        accounting off: several contributions are open at once and each
        outlives the reusable **Lane** slot it started in. Each therefore opens
        its own scope, announced by a ``wrapper.contribution.start`` carrying
        the identity triple, so the rollup, the Dashboard, and a replaying
        reader all attribute this contribution's **Consumption** and timing to
        the issue that produced them rather than to whichever issue occupies
        that slot by the time the row is cut.

        Deliberately *not* a ``wrapper.iteration.start``: a contribution is not
        an Iteration (no barrier round), and the Wrapper contract reserves the
        Iteration pair — and its positive ``iter`` — for serial work.
        """
        self._contribution_iter[contribution.contribution_id] = (
            _ContributionAccounting(
                iter_num=self._alloc_iter_num(),
                started_monotonic=time.monotonic(),
                strikes_at_open=self._serial._attempts.strikes(contribution.ref),
            )
        )
        self._emit_contribution_event(
            contribution,
            events_module.WRAPPER_CONTRIBUTION_START,
            host=host.placement,
        )

    def _execution_host_payload(self) -> dict[str, object]:
        """Describe the single host this rolling Run selected."""
        assert self._scheduler is not None
        if self._execution_host is None:
            placement = execution_host_module.LOCAL_EXECUTION_HOST_PLACEMENT
            isolation_grade = (
                execution_host_module.LOCAL_EXECUTION_HOST_ISOLATION_GRADE
            )
            capacity = self._host_capacity
        else:
            placement = self._execution_host.placement
            isolation_grade = self._execution_host.isolation_grade
            capacity = self._host_capacity
        return {
            "placement": placement,
            "isolation_grade": isolation_grade,
            "capacity": capacity,
            "starting_lane_limit": self._scheduler.effective_limit,
        }

    def _emit_membership_read(self, candidates: tuple[PoolCandidate, ...]) -> None:
        """Publish the cache's add-only Membership read at Run scope.

        Keep the existing suppression of ordinary startup reads with no
        eligible Lane candidates. Once membership has been published, later
        changed reads are news, even when empty. These are add-only sightings,
        never Queue retirement or an emptiness claim. Due visibility reads
        use the unconditional publisher below, including in Serial fallback.
        """
        if not candidates and not self._membership_read_visible:
            return
        self._emit_visibility_read(candidates)

    def _emit_visibility_read(self, candidates: tuple[PoolCandidate, ...]) -> None:
        """A complete due read is observable even when empty or unchanged."""
        self._membership_read_visible = True
        self._serial._emit(
            events_module.WRAPPER_POOL_REFRESHED,
            iter_num=None,
            issues=[candidate.ref for candidate in candidates],
        )

    def _publications_since_cut(self, lane_work: _LaneWork | None) -> int | None:
        """Publications landed on base since this contribution's Lane was cut.

        ``None`` when the cut was not observed. A guessed zero would be a
        different fact from "this Run cannot say".
        """
        if lane_work is None or lane_work.base_publications_at_cut is None:
            return None
        return self._base_publications - lane_work.base_publications_at_cut

    def _emit_contribution_event(
        self,
        contribution: rolling_scheduler.Contribution,
        event_type: str,
        **payload: Any,
    ) -> None:
        """Dispatch one contribution-scoped lifecycle Event.

        Routed through
        :func:`~git_loopy.events.make_contribution_event`, which is the only
        way a Parallel-mode record acquires its identity: it stamps the whole
        triple and forces ``iter`` to ``null``, so replay never needs a mutable
        Lane-to-issue lookup and never mistakes a contribution for an
        Iteration.
        """
        self._serial._emitter.dispatch(
            events_module.make_contribution_event(
                event_type,
                self._run_id,
                contribution_id=contribution.contribution_id,
                issue=contribution.ref,
                lane_id=contribution.lane_id,
                **payload,
            )
        )

    def _finalize_contribution(
        self,
        contribution: rolling_scheduler.Contribution,
        *,
        published: bool,
    ) -> None:
        """Close one finalized **Lane contribution**: release, then its row.

        The single seam a contribution finishes at, whether that is a
        ``TERMINAL`` disposition straight out of
        :meth:`~git_loopy.rolling_scheduler.RollingScheduler.finish_work` or a
        post-Integration
        :meth:`~git_loopy.rolling_scheduler.RollingScheduler.finalize`. Cutting
        the **Summary** row here — and only here — is what keeps the Summary
        finalized-contributions-only (#310): a contribution still parked,
        integrating, or in bounded auto-resolution has no partial row for a
        reader to mistake for a finished one, and the recovery sessions it may
        still run are folded into the row when it does finish.

        ``published`` is the contribution's own progress test. A Lane's commits
        sit on a Lane branch until **Integration** publishes them, so an
        unpublished contribution is honestly *no-progress* however much it
        committed; only a published one is progress (``advanced``, or
        ``closed`` once its ``wrapper.auto_close`` lands).

        Nothing is charged here. A contribution's **Strike** was charged at its
        session's ending (:meth:`_Loop._observe_session_ending`), and the row
        only reports it: ``strike_reaction`` is ``+1`` when that ending charged
        the issue one and ``none`` otherwise. Nothing resets a Strike any more
        (ADR-0070), so ``reset`` is never written.
        """
        self._open_lane_contributions.pop(contribution.contribution_id, None)
        # The contribution is done with the issue, so give back its **Lease**
        # here rather than where its Lane task returned: a parked contribution
        # outlives that task, and this is the one seam every contribution
        # reaches whatever its disposition was (ADR-0033 §5.1).
        self._release_lane_lease(contribution.ref)
        lane_work = self._lane_work.get(contribution.contribution_id)
        if lane_work is not None and lane_work.reclaimed:
            self._lane_work.pop(contribution.contribution_id, None)
        scope = self._contribution_iter.pop(contribution.contribution_id, None)
        if scope is None:  # pragma: no cover - defensive
            return
        strikes = self._serial._attempts.strikes(contribution.ref)
        strike_reaction = (
            rolling_scheduler.STRIKE_ADD
            if strikes > scope.strikes_at_open
            else rolling_scheduler.STRIKE_NONE
        )
        contribution.strike_reaction = strike_reaction
        if (
            (strike_reaction == rolling_scheduler.STRIKE_ADD or contribution.reason == "account_failure")
            and self._scheduler is not None
        ):
            self._scheduler.release_attempt(contribution.ref)
        try:
            rollup = self._serial._rollup.finish(
                iter_num=scope.iter_num,
                strikes=strikes,
                advanced_issues=(contribution.ref,) if published else (),
                lane_issue=contribution.ref,
                endings=(
                    {contribution.ref: scope.ending}
                    if scope.ending is not None else None
                ),
            )
        except Exception as exc:  # pragma: no cover - defensive
            self._diag.warning(
                "contribution #%s accounting rollup failed: %s",
                contribution.ref, exc,
            )
            return
        self._emit_contribution_event(
            contribution,
            events_module.WRAPPER_CONTRIBUTION_END,
            **(
                {"gate_timeout": {
                    "name": scope.gate_timeout.name,
                    "timeout_seconds": scope.gate_timeout.timeout_seconds,
                }}
                if scope.gate_timeout is not None else {}
            ),
            **rollup_module.contribution_end_payload(
                rollup,
                published=published,
                reason=contribution.reason or rolling_scheduler.REASON_UNCHANGED_BRANCH,
                strike_reaction=strike_reaction,
                reasoning_effort=contribution.reasoning_effort,
                recovery_attempts=scope.recovery_attempts,
                agent_seconds=scope.agent_seconds,
            ),
        )
        try:
            self._serial._writers.run_summary.record(
                IterationCounters.from_rollup(
                    iter_num=scope.iter_num, payload=rollup
                )
            )
        except Exception as exc:  # pragma: no cover - defensive
            self._diag.warning(
                "RunSummaryWriter.record failed for contribution #%s: %s",
                contribution.ref, exc,
            )

    async def _integrate_lane(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
    ) -> bool:
        """Integrate one admitted Lane contribution; return whether it landed green.

        **Private until green** (#219 §4.7-4.8, ADR-0020, criterion #5). The
        Lane branch is merged and gated inside a dedicated
        :class:`_IntegrationStage` worktree cut from the latest published green
        base; base is published only once that gate passes, by merging the
        *verified* Integration branch. This is what ADR-0020 supersedes
        ADR-0009's "publish an unverified merge, then revert it" for: a Lane
        reserved while this runs branches from either the prior green base or
        the newly published green base, never from an unverified merge — so
        there is nothing to revert on a red gate, and base cannot be observed
        red even transiently.

        A conflicting merge or red gate hands the same stage to bounded Recovery
        (:meth:`_auto_resolve_lane`, #63). A timeout re-runs the gate without an
        Agent, within that same bound (#904). A gate that cannot run at all hands
        off without claiming the change is red. Cleanup follows every path;
        account-interrupted Recovery retains a salvaged branch, or the
        workspace itself if salvage fails.
        """
        ref = contribution.ref
        stage = self._open_integration_stage(ref)
        if stage is None:
            self._fallback_lane_to_serial(lane_work)
            return False

        try:
            if stage.issue_clone:
                try:
                    stage.git.fetch_sha(
                        str(self._git.root),
                        lane_work.publication_sha or f"refs/heads/{lane_work.branch}",
                        lane_work.branch,
                    )
                except git_module.GitError as exc:
                    self._diag.error("integration #%s: could not import contribution: %s", ref, exc)
                    self._fallback_lane_to_serial(lane_work)
                    return False
            try:
                stage.git.merge(lane_work.publication_sha or lane_work.branch)
            except git_module.GitError as exc:
                # A conflicting merge, unwound inside the private stage — base
                # was never touched, so there is nothing to undo there.
                self._diag.warning(
                    "integration #%s: private merge of %s conflicted: %s; "
                    "aborting and auto-resolving",
                    ref, lane_work.branch, exc,
                )
                self._abort_stage_merge_safely(stage, ref)
                return await self._auto_resolve_lane(
                    contribution, lane_work, stage, conflicted=True
                )

            result = await self._integration_gate(ref, "post-merge", stage.path)
            if result is not None and result.passed:
                return self._publish_stage(contribution, lane_work, stage)

            if result is None:
                self._fallback_lane_to_serial(lane_work, gate_unavailable=True)
                return False
            # Preserve the result until the Recovery decision: a timeout buys
            # a gate re-run, not an Agent tasked with repairing a red change.
            return await self._auto_resolve_lane(
                contribution, lane_work, stage, conflicted=False, gate_result=result
            )
        finally:
            self._reap_integration_stage(
                stage, ref, preserve=lane_work.account_interrupted,
            )

    def _lane_workspace_run_id(self, ref: int | str) -> str:
        attempt = self._lane_setup_attempts.get(ref, 1)
        return (
            self._run_id
            if attempt == 1
            else f"{self._run_id}/attempt-{attempt}"
        )

    def _lane_remote_run_id(self, ref: int | str) -> str:
        """Run identity a host sees; unique per setup so a retry never adopts
        the earlier Lane's dispatch token, artifact name or contribution branch.
        Hyphenated, because Actions artifact names cannot contain ``/``."""
        attempt = self._lane_setup_attempts.get(ref, 1)
        return self._run_id if attempt == 1 else f"{self._run_id}-attempt-{attempt}"

    def _open_integration_stage(self, ref: int | str) -> _IntegrationStage | None:
        """Cut a private Integration worktree from the published green base.

        Returns ``None`` when the worktree cannot be created — the contribution
        then has no private place to be verified in, and #219 §4.14's terminal
        unpublished serial handoff is the honest outcome rather than falling
        back to gating on the shared base.
        """
        if not isinstance(ref, int):
            # The stage's worktree and branch names derive from the issue
            # number; a non-int ref cannot be staged (or recovered).
            return None
        workspace_run_id = self._lane_workspace_run_id(ref)
        branch = git_module.integration_branch_name(workspace_run_id, ref)
        path = _integration_worktree_path(self._workspace_root, workspace_run_id, ref)
        sandboxed = self._serial._sandbox_settings is not None
        if sandboxed:
            path = _issue_clone_path(self._workspace_root, f"{workspace_run_id}/integrate", ref)
        try:
            create = self._git.add_issue_clone if sandboxed else self._git.add_worktree
            git = create(
                path, branch=branch, base=self._resolve_base_ref()
            )
        except git_module.GitError as exc:
            self._diag.warning(
                "integration #%s: could not create private integration "
                "worktree: %s; falling back to serial",
                ref, exc,
            )
            return None
        if sandboxed:
            self._setup_issue_clone(path, ref)
        return _IntegrationStage(branch=branch, path=path, git=git, issue_clone=sandboxed)

    def _reap_integration_stage(
        self, stage: _IntegrationStage, ref: int | str, *, preserve: bool = False,
    ) -> None:
        """Reclaim the stage without discarding account-interrupted Recovery."""
        if stage.issue_clone:
            try:
                if stage.git.is_dirty() or stage.git.has_untracked():
                    stage.git.add_all()
                    stage.git.commit(checkpoint_message(ref))
                reclaimed = self._git.reclaim_issue_clone(
                    stage.path, branch=stage.branch, checkpoint=not stage.published,
                )
                if reclaimed and stage.published:
                    self._delete_branch_safely(ref, stage.branch)
            except git_module.GitError as exc:
                self._diag.error(
                    "integration #%s: Issue clone salvage failed; preserving %s: %s",
                    ref, stage.path, exc,
                )
            return
        if preserve:
            try:
                if stage.git.is_dirty() or stage.git.has_untracked():
                    stage.git.add_all()
                    stage.git.commit(checkpoint_message(ref))
                # This worktree shares the source object store: retaining its
                # branch retains both Recovery commits and any Checkpoint.
                # Never force removal if salvage failed or new dirt appeared.
                self._git.remove_worktree(stage.path, force=False)
            except git_module.GitError as exc:
                self._diag.error(
                    "integration #%s: account-interrupted Recovery salvage failed; "
                    "preserving %s and %s: %s", ref, stage.path, stage.branch, exc,
                )
                return
            self._diag.warning(
                "integration #%s: account-interrupted Recovery retained on %s",
                ref, stage.branch,
            )
            return
        try:
            self._git.remove_worktree(stage.path, force=True)
        except git_module.GitError as exc:
            self._diag.warning(
                "integration #%s: integration worktree remove failed: %s",
                ref, exc,
            )
        self._delete_branch_safely(ref, stage.branch)

    def _publish_stage(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
        stage: _IntegrationStage,
    ) -> bool:
        """Publish a verified-green stage onto base and upstream, then close.

        The only place base advances under Parallel mode, and it advances by
        merging the Integration branch the gate just passed on — never the raw
        Lane branch (#219 §4.8). **Integration** is serialized by
        ``self._integration_lock``, so this Run cannot have moved base since
        the stage was cut. An operator's pull or commit on the shared checkout
        still can, as can a stage rewritten during Recovery, and a ``--no-ff``
        merge can then publish a tree no gate ran on. Publication therefore
        refuses unless the verified stage contains base.
        """
        ref = contribution.ref
        if self._serial._account_base_issues:
            lane_work.account_interrupted = True
            self._diag.warning(
                "integration #%s: withholding publication over unverified "
                "account-failed serial commits; work remains recoverable", ref,
            )
            return False
        if not self._leased(lane_work.item, "publication onto base"):
            # **The fence** (ADR-0033 §4.4), immediately before the write and
            # not once at the start of Integration: a gate, a merge and any
            # bounded auto-resolution sit between those two moments, so an
            # answer taken then is not an answer now.
            #
            # Publication is a Lane's loudest write even though base is local:
            # it is the moment these commits become the Run's trunk, and the
            # next serial **Iteration**'s auto-push sends them to the remote
            # under a *different* issue's fence. Landing them here would
            # launder a lost Lease's work past a fence that never asked about
            # it. The contribution finishes unpublished and its Lane branch
            # stays as the breadcrumb it always was on an unpublished path.
            self._diag.warning(
                "integration #%s: this Run no longer holds the Lease; "
                "abandoning the issue unpublished",
                ref,
            )
            return False
        try:
            pre_base = self._git.head_sha()
            stage_head = stage.git.head_sha()
            # Require ancestry, not merely unchanged base: Recovery can
            # rewrite the stage without moving base.
            missing = stage.git.commits_between(stage_head, pre_base)
            if missing:
                self._diag.warning(
                    "integration #%s: base %s has %d commit(s) the verified stage "
                    "lacks, such as an outside pull; not publishing an unverified merge",
                    ref, pre_base[:12], len(missing),
                )
                return False
            stage_commits = stage.git.commits_between(pre_base, stage_head)
        except git_module.GitError as exc:
            self._diag.warning(
                "integration #%s: publication history read failed: %s; not publishing",
                ref, exc,
            )
            return False
        if any(is_checkpoint_message(c.message) for c in stage_commits):
            self._diag.warning(
                "integration #%s: refusing to publish a Checkpoint from the private stage",
                ref,
            )
            return False
        try:
            publication_upstream = self._git.publication_upstream()
        except git_module.GitError as exc:
            self._diag.warning("integration #%s: publication push failed: %s", ref, exc)
            self._emit_contribution_event(
                contribution, events_module.WRAPPER_INTEGRATION_PUSH_FAILED, message=str(exc),
            )
            raise PublicationError(
                f"Publication reconciliation required for #{ref}: upstream identity "
                "is unreadable; not mutating base or starting fresh work"
            ) from exc
        try:
            record = None
            if stage.issue_clone:
                self._git.fetch_sha(str(stage.path), stage_head, stage.branch)
            if (
                self._config.issue_source == "github"
                and lane_work.item.kind == "issue" and isinstance(ref, int)
            ):
                tracker = self._publication_tracker
                if tracker is None:
                    raise PublicationError("publication tracker identity is unavailable")
                branch = self._git.current_branch()
                if branch is None:
                    raise PublicationError("publication needs a named base branch")
                record = PendingPublication(
                    version=1, run_id=self._run_id, issue=ref,
                    close_requested=any(ref in extract_close_refs(c.message)
                                        for c in stage_commits),
                    repository=tracker.repo_view().nwo, branch=branch,
                    before=pre_base, stage=stage_head,
                    release_required=any(re.fullmatch(r"v\d+\.\d+\.\d+", label)
                                         for label in lane_work.item.labels),
                    leased=self._lease is not None,
                    upstream=publication_upstream,
                )
            # Upstream/tracker reads and clone import can outlive our history
            # snapshot. Refuse observed changes before recording or merging it.
            if self._git.head_sha() != pre_base or stage.git.head_sha() != stage_head:
                self._diag.warning(
                    "integration #%s: base or verified stage changed during "
                    "publication preparation; not publishing an unverified merge",
                    ref,
                )
                return False
            if record is not None:
                PublicationJournal(self._git).begin(record)
            self._git.merge(stage_head)
        except (PublicationError, OSError) as exc:
            raise PublicationError(
                f"Publication reconciliation required for #{ref}: {exc}; "
                "not mutating base or starting fresh work"
            ) from exc
        except git_module.GitError as exc:
            self._diag.warning(
                "integration #%s: publish of verified %s failed: %s; not "
                "publishing",
                ref, stage.branch, exc,
            )
            return False
        if not self._base_advanced(pre_base, ref):
            # A returned, clean no-op is not an interrupted mutation. Keep
            # uncertain/error cases pending; only this proved no-op retires it.
            journal = PublicationJournal(self._git)
            if (
                journal.path.exists() and self._git.head_sha() == pre_base
                and not self._git.merge_in_progress()
                and not self._git.is_dirty() and not self._git.has_untracked()
            ):
                journal.complete()
            return False
        stage.published = True
        self._base_publications += 1
        return self._land_lane(contribution, lane_work, pre_base)

    def _base_advanced(self, pre_base: str, ref: int | str) -> bool:
        """Return whether Integration published a new base head."""
        try:
            advanced = self._git.head_sha() != pre_base
        except git_module.GitError as exc:
            self._diag.warning(
                "integration #%s: post-merge head_sha failed: %s; "
                "publication remains unverified",
                ref,
                exc,
            )
            return False
        if not advanced:
            self._diag.warning(
                "integration #%s: merge produced no base advancement; "
                "not counting publication",
                ref,
            )
        return advanced

    async def _integration_gate(
        self, ref: int | str, phase: str, worktree: Path | None = None
    ) -> gate_module.GateResult | None:
        """Run the gate without collapsing a timeout into a red result.

        ``None`` means the gate could not run at all. Neither that nor a timed-out
        row justifies a Recovery Agent; the caller decides whether to re-run.

        The gate is awaited off the event loop (#901), so Lane send timeouts,
        Events and the Dashboard keep running for the row's whole bound, while
        ``self._integration_lock`` stays held and Integration stays serial.
        """
        target = worktree if worktree is not None else self._repo_root
        try:
            result = await gate_module.run_gate_off_loop(self._gate_runner, target)
        except gate_module.GateError as exc:
            self._diag.warning(
                "integration #%s: %s gate could not run: %s",
                ref, phase, exc,
            )
            return None
        if not result.passed:
            failure = result.failure
            self._diag.warning(
                "integration #%s: %s gate failed on %r (%s)",
                ref, phase,
                failure.name if failure else "unknown",
                failure.summary if failure else "no detail",
            )
        return result

    def _abort_stage_merge_safely(
        self, stage: _IntegrationStage, ref: int | str
    ) -> None:
        """``git merge --abort`` a conflicted **private** merge; failure only warns.

        Runs inside the :class:`_IntegrationStage`, never on base: under
        ADR-0020 base never attempts the Lane merge at all, so there is no
        conflicted base state to unwind.
        """
        try:
            stage.git.abort_merge()
        except git_module.GitError as exc:
            self._diag.warning(
                "integration #%s: private merge --abort failed: %s", ref, exc
            )

    def _land_lane(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
        pre_base: str,
    ) -> bool:
        """Advance the line, ensure durability, then close and reap the branch."""
        advanced = self._advance_release_line(lane_work.item)
        journal = PublicationJournal(self._git)
        record = journal.read()
        if record is not None and record.release_required and advanced is None:
            self._diag.error(
                "integration #%s: final Release-line publication remains unresolved; "
                "preserving pending publication for operator inspection",
                lane_work.item.ref,
            )
            return False
        journal.finalized()
        if not self._push_publication(contribution, lane_work.item):
            return False
        self._emit_contribution_event(
            contribution, events_module.WRAPPER_INTEGRATION_PUBLISHED
        )
        self._close_landed(contribution, lane_work.item, pre_base)
        if journal.path.exists() and isinstance(lane_work.item.ref, int):
            if (
                record is not None and not record.close_requested
                or self._publication_tracker is not None
                and self._publication_tracker.issue_view(lane_work.item.ref).state == "CLOSED"
            ):
                journal.complete()
            else:
                # Durable publication still counts as advancement. Its pending
                # closure stops this Run at the Integration boundary, preserving
                # the Lane branch rather than publishing the work again.
                return True
        if advanced is not None:
            next_line, bump_class = advanced
            self._serial._emit(
                events_module.WRAPPER_RELEASE_ADVANCED,
                iter_num=None,
                issue=lane_work.item.ref,
                bump_class=bump_class,
                release_target=next_line.target,
                release_version=next_line.version,
            )
        if not lane_work.has_checkpoints:
            self._delete_branch_safely(contribution.ref, lane_work.branch)
        return True

    def _push_publication(
        self,
        contribution: rolling_scheduler.Contribution,
        item: AfkReadyItem,
    ) -> bool:
        """Require acknowledged upstream durability before tracker closure (#418).

        No upstream means local is the whole publication. A configured upstream
        that cannot be read or pushed is not absence: preserve the local landing
        and Lane branch, leave the issue open, and record the failed publication.
        No retry or rollback is attempted.
        """
        try:
            upstream = self._git.upstream()
            record = PublicationJournal(self._git).read()
            if record is not None:
                if self._git.publication_upstream() != record.upstream:
                    raise PublicationError("upstream changed during publication")
                if self._git.head_sha() != record.final:
                    raise PublicationError("base changed from final publication")
                if self._git.is_dirty() or self._git.has_untracked():
                    raise PublicationError("final publication left base dirty; inspect index/worktree")
                if record.release_required and record.release_tree is None:
                    raise PublicationError("final Release-line publication remains unresolved")
            if upstream is None:
                return True
            if not self._leased(item, "publication push"):
                message = "this Run no longer holds the Lease; not pushing"
            else:
                self._git.push(upstream=upstream)
                self._emit_contribution_event(
                    contribution, events_module.WRAPPER_PUSH_RECORDED
                )
                return True
        except (git_module.GitError, PublicationError) as exc:
            message = str(exc)
        self._diag.warning(
            "integration #%s: publication push failed: %s; "
            "work stays on local base and the issue stays open",
            item.ref, message,
        )
        self._emit_contribution_event(
            contribution,
            events_module.WRAPPER_INTEGRATION_PUSH_FAILED,
            message=message,
        )
        return False

    def _advance_release_line(
        self, item: AfkReadyItem
    ) -> tuple[ReleaseLine, str] | None:
        """Commit one bumped Release line after Integration has published it.

        Runs post-Integration inside ``self._integration_lock`` (ADR-0052,
        ADR-0009), never inside a **Lane** contribution: every Lane would
        otherwise touch the same version-bearing files and conflict on every
        Integration, on hunks whose conflict carries no meaning, spending the
        bounded auto-resolution budget reconciling version numbers.

        The **Release target** ratchets and the prerelease counter counts, so
        two contributions integrating in either order land the same version. An
        issue with no ``vX.Y.Z`` Release-target label advances nothing
        (ADR-0066).

        Failures cannot retract the merge already on base. The version copies
        are written as one transaction (#491) and restored if the commit is
        refused. Publication reconciliation (#419) nevertheless keeps a required
        but unresolved final Release result pending: the caller will not push,
        close, or dispatch fresh work on the strength of the merge alone.
        """
        try:
            # The label names a Release relative to the last stable one, so the
            # line is read first. `git_module.GitError` reaches here from the tag
            # read behind `_read_release_line`.
            last_stable, current_line = self._read_release_line()
            bump_class = resolve_bump_class(item.labels, last_stable)
        except ReleaseLineAlreadyReportedError:
            return None
        except (ReleaseVersionError, git_module.GitError) as exc:
            # Pickup already named a label fault; a refused label must not
            # silently advance the line either way.
            self._diag.warning(
                "integration #%s: cannot resolve Bump class for Release line: %s",
                item.ref,
                exc,
            )
            return None
        if bump_class == "none":
            return None

        version_written = False
        try:
            next_line = advance_release_line(
                last_stable,
                current_line.target,
                current_line.counter,
                bump_class,
                current_stage=current_line.stage,
            )
            write_repository_release_version(self._repo_root, next_line.version)
            version_written = True
            notes_write = write_repository_release_notes(
                self._repo_root, next_line, next_line
            )
        except (ReleaseVersionError, git_module.GitError) as exc:
            if version_written:
                try:
                    write_repository_release_version(
                        self._repo_root, current_line.version
                    )
                except ReleaseVersionError as rollback_exc:
                    self._diag.error(
                        "integration #%s: Release notes failed and the metadata "
                        "rollback also failed: %s",
                        item.ref,
                        rollback_exc,
                    )
            # Preserve the landed merge. The caller retains its durable identity
            # and refuses completion when the required final result is missing.
            self._diag.warning(
                "integration #%s: Release line did not advance: %s", item.ref, exc
            )
            return None

        try:
            PublicationJournal(self._git).release_intent(
                release_line_commit_subject(next_line.version),
                (*RELEASE_VERSION_PATHS, *notes_write.commit_paths),
            )
            self._git.commit_paths(
                release_line_commit_subject(next_line.version),
                (*RELEASE_VERSION_PATHS, *notes_write.commit_paths),
            )
        except git_module.GitError as exc:
            self._restore_release_line(item.ref, current_line, notes_write, exc)
            return None

        self._release_line = next_line
        return next_line, bump_class

    def _read_release_line(self) -> tuple[str, ReleaseLine]:
        """Return the Run's last stable Release version and its current line.

        The persisted value is the authority the first time and this Run's own
        advances after that, so a Run that closes several issues keeps counting
        against one target rather than re-deriving it per contribution.
        """
        if self._release_line is not None:
            assert self._last_stable_release_version is not None
            return self._last_stable_release_version, self._release_line
        if self._release_line_unreadable:
            raise ReleaseLineAlreadyReportedError("Release line already reported unreadable")
        try:
            (
                self._last_stable_release_version,
                self._release_line,
            ) = read_repository_release_line(self._repo_root, self._git)
        except ReleaseVersionError as exc:
            # Warn once per Run; later Pickups and Integrations stay silent.
            self._release_line_unreadable = True
            self._diag.warning(
                "%s; the Bump class is skipped for this Run", exc
            )
            raise ReleaseLineAlreadyReportedError(str(exc)) from exc
        return self._last_stable_release_version, self._release_line

    def _restore_release_line(
        self,
        ref: int | str,
        current_line: ReleaseLine,
        notes_write: ReleaseNotesWrite,
        cause: git_module.GitError,
    ) -> None:
        """Undo a refused Release commit in both the index and the working tree.

        ``commit_paths`` stages before it commits, so a refused commit leaves its
        ``git add`` behind. Rewriting the files alone would restore the tree and
        leave the index holding the advanced version, and ``git merge`` aborts
        while *any* index entry differs from ``HEAD`` — so every later
        Integration in this Run would fail to publish over one refused
        machine-authored commit. Both halves are undone, and either failing is an
        error an operator has to see: the trunk is then left mid-advance.
        """
        try:
            self._git.unstage_paths((*RELEASE_VERSION_PATHS, *notes_write.commit_paths))
        except git_module.GitError as exc:
            self._diag.error(
                "integration #%s: Release commit failed and its version paths "
                "could not be unstaged: %s",
                ref,
                exc,
            )
        try:
            write_repository_release_version(self._repo_root, current_line.version)
            restore_repository_release_notes(notes_write)
        except ReleaseVersionError as exc:
            self._diag.error(
                "integration #%s: Release commit failed and its metadata rollback "
                "also failed: %s",
                ref,
                exc,
            )
            return
        self._diag.warning(
            "integration #%s: Release commit failed; restored prior Release line: %s",
            ref,
            cause,
        )

    def _close_landed(
        self,
        contribution: rolling_scheduler.Contribution,
        item: AfkReadyItem,
        pre_base: str,
    ) -> None:
        """Close a landed Lane issue through the Orchestrator's closure (#918).

        Reads the commits the landing added to base (``pre_base`` -> current
        head) and closes the issue only for a finishing commit, emitting
        ``wrapper.issue.closed`` stamped with the landing contribution's
        identity as ``contribution_identity.stamped_types`` requires, so a
        replay reads it inside that contribution's lifecycle. Shared by the
        happy-path landing and a successful auto-resolution landing.
        """
        if item.kind != "issue" or not isinstance(item.ref, int):
            return
        try:
            post_base = self._git.head_sha()
            landed = self._git.commits_between(pre_base, post_base)
        except git_module.GitError as exc:
            self._diag.warning(
                "integration #%s: post-merge accounting failed: %s",
                item.ref, exc,
            )
            return

        def emit(event_type: str, **fields: Any) -> None:
            self._emit_contribution_event(
                contribution, event_type, lane_issue=item.ref, **fields
            )

        if self._serial._close_published_issue(item.ref, landed, post_base, emit) is not None:
            self._serial._release_account_protection(item.ref)

    def _delete_branch_safely(self, ref: int | str, branch: str) -> None:
        """``git branch -D`` a discarded Lane branch; a failure only warns."""
        try:
            self._git.delete_branch(branch)
        except git_module.GitError as exc:
            self._diag.warning(
                "lane #%s: delete of %s failed: %s", ref, branch, exc
            )

    async def _auto_resolve_lane(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
        stage: _IntegrationStage,
        *,
        conflicted: bool,
        gate_result: gate_module.GateResult | None = None,
    ) -> bool:
        """Bounded auto-resolution inside the private stage (#63, ADR-0009/0020).

        Up to K=:data:`_AUTO_RESOLUTION_MAX_ATTEMPTS` times after the initial gate,
        re-gates the same :class:`_IntegrationStage`. A conflict or red result
        first gets a fresh Agent (:meth:`_run_resolution_session`); a timeout
        gets only the gate re-run. Both spend one slot of the same bound.
        The first **green**
        attempt publishes that verified stage onto base
        (:meth:`_publish_stage`), closes the issue, deletes the (now-landed)
        Lane branch, and returns ``True``. A publication refusal returns
        ``False`` immediately, whether or not base advanced: publication has its
        own failure handling and a green gate must not buy a Recovery Agent.
        If all K attempts stay red or time out the
        contribution falls back to a serial Iteration
        (:meth:`_fallback_lane_to_serial`) and returns ``False``, keeping its
        Lane branch as a breadcrumb.

        Recovery costs no **Lane cap** capacity (#219 §4.11, criterion #8): it
        runs inside the admitted contribution's own task and never reserves a
        Lane. The stage itself is owned and reaped by :meth:`_integrate_lane`.

        Args:
            conflicted: Whether the Lane branch failed to merge at all (as
                opposed to merging cleanly and gating red) — the two states
                leave very different trees, so the brief must say which.
            gate_result: The preceding gate result, retaining the timeout detail
                until this decision. Absent only for an initial merge conflict.
        """
        ref = contribution.ref
        for attempt in range(1, _AUTO_RESOLUTION_MAX_ATTEMPTS + 1):
            timed_out = (
                gate_result is not None
                and gate_result.failure is not None
                and gate_result.failure.timed_out
            )
            if not timed_out:
                if self._serial._account.state is not None:
                    lane_work.account_interrupted = True
                    return False
                scope = self._contribution_iter.get(contribution.contribution_id)
                if scope is not None:
                    scope.recovery_attempts += 1
                # Only an actual Agent session emits recovery_started. The
                # ordinal counts gate-only re-runs against this same bound.
                self._emit_contribution_event(
                    contribution,
                    events_module.WRAPPER_INTEGRATION_RECOVERY_STARTED,
                    attempt=attempt,
                    max_attempts=_AUTO_RESOLUTION_MAX_ATTEMPTS,
                )
                await self._run_resolution_session(
                    contribution, lane_work, stage, attempt, conflicted=conflicted,
                    gate_failure=gate_result.failure if gate_result else None,
                )
                if self._serial._account.state is not None:
                    lane_work.account_interrupted = True
                    self._serial._account_issues.add(ref)
                    self._serial._diagnose_account_closure(ref)
                    return False
            gate_result = await self._integration_gate(
                ref, f"auto-resolution attempt {attempt}", stage.path
            )
            if gate_result is None:
                break
            if not gate_result.passed:
                continue
            # Leave gate Recovery on green, just as the initial gate does.
            # Publication failure is not a red gate, even before base advances.
            return self._publish_stage(contribution, lane_work, stage)
        failure = gate_result.failure if gate_result is not None else None
        if failure is not None and failure.timed_out:
            scope = self._contribution_iter.get(contribution.contribution_id)
            if scope is not None:
                scope.gate_timeout = failure
            self._diag.warning(
                "integration #%s: Recovery handoff — gate row %r %s; "
                "exhausted %s attempts",
                ref, failure.name, failure.summary, _AUTO_RESOLUTION_MAX_ATTEMPTS,
            )
        self._fallback_lane_to_serial(
            lane_work, failure=failure, gate_unavailable=gate_result is None
        )
        return False

    async def _run_resolution_session(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
        stage: _IntegrationStage,
        attempt: int,
        *,
        conflicted: bool,
        gate_failure: gate_module.LoopFailure | None = None,
    ) -> None:
        """Run one auto-resolution agent session in the private stage (#63).

        A fresh :class:`IterationSession` pinned to the same
        :class:`_IntegrationStage` worktree the merge/gate failed in, tasked to
        get that tree green and commit. Runs on the SAME ``(model, effort)``
        the contribution resolved once at pickup (#148), so a Lane's route is
        bound once and reused for its work and its recovery sessions alike.
        Bulletproof like :meth:`_run_lane_session` — a timeout or error is
        logged and swallowed so the attempt just reads as still-red and the
        bound advances.
        """
        prompt = self._resolution_prompt(
            contribution, lane_work, attempt, conflicted=conflicted,
            gate_failure=gate_failure,
        )
        send_timeout = self._config.send_timeout_seconds
        scope = self._contribution_iter.get(contribution.contribution_id)
        try:
            async with IterationSession(
                self._serial._auxiliary_client,
                config=self._config,
                event_log=self._writers.event_log,
                sinks=self._sinks,
                run_id=self._run_id,
                iter_num=self._alloc_iter_num(),
                model=contribution.model,
                reasoning_effort=contribution.reasoning_effort,
                context_tier=contribution.context_tier,
                working_directory=str(stage.git.root),
                sandbox_policy=self._serial._agent_sandbox_policy(stage.git.root),
                issue_ref=contribution.ref,
                skill_exposure=self._skill_exposure,
                profile_key=lane_work.profile_key,
                event_observer=self._serial._harness_capacity_observer(
                    issue=contribution.ref,
                    model=contribution.model,
                    effort=contribution.reasoning_effort,
                    context_tier=contribution.context_tier,
                    iter_num=None if scope is None else scope.iter_num,
                ),
            ) as sdk_session:
                try:
                    await self._await_agent(
                        sdk_session.send_and_wait(prompt, timeout=send_timeout),
                        name=(
                            "git-loopy-resolution-"
                            f"{contribution.contribution_id}-{attempt}"
                        ),
                    )
                except asyncio.TimeoutError:
                    self._diag.warning(
                        "integration #%s: auto-resolution attempt %s timed out "
                        "after %ss; treating as still-red",
                        contribution.ref, attempt, send_timeout,
                    )
                except Exception as exc:
                    self._diag.warning(
                        "integration #%s: auto-resolution attempt %s raised "
                        "%s: %s; treating as still-red",
                        contribution.ref, attempt, type(exc).__name__, exc,
                    )
        except Exception as exc:
            self._diag.error(
                "integration #%s: auto-resolution session lifecycle failed: "
                "%s: %s",
                contribution.ref, type(exc).__name__, exc,
            )

    def _resolution_prompt(
        self,
        contribution: rolling_scheduler.Contribution,
        lane_work: _LaneWork,
        attempt: int,
        *,
        conflicted: bool,
        gate_failure: gate_module.LoopFailure | None = None,
    ) -> str:
        """The dedicated auto-resolution brief (#63).

        Unlike a Lane / serial prompt this is not issue-collection work: it
        asks the agent to get the private Integration worktree green and commit
        — driving a clean Integration the runner can then publish.

        The first conflict brief asks for the aborted merge to be resolved.
        A subsequent red gate supplies the current failure, even if Integration
        originally conflicted. The gate cannot prove that the Agent completed
        that merge, so retain a verification reminder rather than claiming either
        that it is still aborted or that it has been resolved.
        """
        revision = lane_work.publication_sha or lane_work.branch
        if conflicted and gate_failure is None:
            situation = (
                f"Revision {revision} could not be merged into this "
                "integration worktree (the conflicting merge was aborted). "
                "Merge it, "
            )
        else:
            merge_context = (
                f"The initial merge of revision {revision} conflicted. Verify its "
                "merge resolution in this integration worktree; the current"
                if conflicted else
                f"Revision {revision} is already merged into this integration "
                "worktree, but its"
            )
            detail = (
                f"Gate row {gate_failure.name!r} {gate_failure.summary}. "
                if gate_failure is not None else ""
            )
            situation = (
                f"{merge_context} feedback loops are red. {detail}Fix them, "
            )
        return (
            f"Auto-resolution attempt {attempt} of "
            f"{_AUTO_RESOLUTION_MAX_ATTEMPTS} for issue #{contribution.ref}. "
            f"{situation}make all feedback loops in AGENTS.md pass, and commit "
            f"the result. {lane_work.item.rendered_block} {self._prompt_text}"
            " For conflicts, resolve what the diff and the brief settle, "
            "keep both sides' intent, and rerun the feedback loops. "
            "If they do not settle a conflict, comment the blocker and end the turn."
        )

    def _fallback_lane_to_serial(
        self, lane_work: _LaneWork, *, failure: gate_module.LoopFailure | None = None,
        gate_unavailable: bool = False,
    ) -> None:
        """Terminal auto-resolution failure -> fall back to a serial Iteration (#63).

        Posts exactly one automated breadcrumb comment on the issue and
        leaves it **OPEN**. The scheduler retains ownership through this
        contribution's finalization; a charged ending then releases ownership,
        with the independent lifecycle predicate deciding retry eligibility.
        A later serial Iteration (granted via
        :meth:`~git_loopy.rolling_scheduler.RollingScheduler.request_serial`,
        automatically requested by :meth:`~git_loopy.rolling_scheduler.RollingScheduler.finalize`
        on this exact fallback) re-collects the issue and works it. The
        failed Lane branch is intentionally **kept** (never deleted) as a
        breadcrumb.

        The comment is fenced individually (ADR-0033 §4.4): it is a write on
        an issue, and a Run whose Lease was stolen must not make it. The Run
        that took the issue over owns what is said on it, and a breadcrumb
        promising a serial **Iteration** that this Run will no longer take is
        worse than silence.
        """
        if not self._leased(lane_work.item, "auto-resolution fallback comment"):
            return
        comment = _AUTO_RESOLUTION_FALLBACK_COMMENT
        if gate_unavailable:
            comment = (
                "The Integration gate could not run. No additional Recovery Agent "
                "was started for this inconclusive result. The Lane branch is "
                "preserved for Recovery handoff; the issue remains open for "
                "a serial Iteration."
            )
        elif failure is not None and failure.timed_out:
            comment = (
                f"Integration gate row {failure.name!r} {failure.summary}; "
                f"the {_AUTO_RESOLUTION_MAX_ATTEMPTS}-attempt bound is exhausted. "
                "This is inconclusive, not a red result. The Lane branch is "
                "preserved for Recovery handoff; the issue remains open for "
                "a serial Iteration."
            )
        self._source.comment(lane_work.item.ref, comment)

    def _resolve_base_ref(self) -> str:
        """The base ref new Lane branches are cut from.

        The current branch name when on one (the natural base per ADR-0008),
        else the current commit SHA (detached HEAD), else the literal ``HEAD``
        — so ``git worktree add -b <lane> <path> <base>`` always has a valid
        start point.
        """
        try:
            branch = self._git.current_branch()
        except git_module.GitError:
            branch = None
        if branch:
            return branch
        try:
            return self._git.head_sha()
        except git_module.GitError:
            return "HEAD"


class InteractiveDriver(Protocol):
    """Observer seam used by tests that compare live versus replayed state.

    The production TTY path detached from the Python process in issue #459, but
    some tests still attach a pure observer to the live sink fan-out to compare
    the written record with the state a live reader would have built. This stays
    as a structural Protocol so :mod:`git_loopy.loop` itself remains import-light.

    The contract is deliberately tiny:

    * :attr:`state` is the Textual-agnostic
      :class:`~git_loopy.interactive.state.LiveRunState`, registered by
      :func:`run` as the primary sink on the interactive path.
    * :meth:`attach_panes` receives the loop-owned Summary/Log pane sources
      (issue #26) before :meth:`run` builds the app.
    * :meth:`attach_detach` receives the legacy sink handoff used by those tests.
    * :meth:`run` is handed the loop's ``drive`` coroutine-function and is
      responsible for launching it and the Textual app as **peer asyncio
      tasks** (not parent/child), returning the loop's process exit code.
    """

    state: EventSink

    def attach_panes(
        self,
        *,
        summary: RunSummary | None,
        log_source: Callable[[], str] | None,
    ) -> None: ...

    def attach_detach(
        self,
        *,
        sinks: SinkFanout,
        line_printer: EventSink,
        console: Console,
        record: EventEmitter | None = ...,
    ) -> None: ...

    async def run(self, drive: Callable[[], Coroutine[object, object, int]]) -> int: ...


async def run(
    config: RunConfig,
    *,
    driver: InteractiveDriver | None = None,
    rate_card: RateCard | None = None,
    staircase: "PriceStaircase | None" = None,
    run_id: str | None = None,
    started_at: datetime | None = None,
    mirror_diagnostics_to_stderr: bool = True,
    host_capabilities: HostCapabilityReport | None = None,
    routing_preflight: RunRoutingPreflight | None = None,
    residence: RunResidenceName = "local",
) -> int:
    """Drive one Run, releasing its process-owned idle-sleep assertion on exit."""
    assertion = IdleSleepAssertion(
        enabled=config.prevent_idle_sleep,
        local=residence == "local" and config.execution_host == "local",
    )
    try:
        return await _run_with_sleep_assertion(
            config, assertion=assertion, driver=driver, rate_card=rate_card,
            staircase=staircase, run_id=run_id, started_at=started_at,
            mirror_diagnostics_to_stderr=mirror_diagnostics_to_stderr,
            host_capabilities=host_capabilities, routing_preflight=routing_preflight,
            residence=residence,
        )
    finally:
        assertion.close()


async def _run_with_sleep_assertion(
    config: RunConfig,
    *,
    assertion: IdleSleepAssertion,
    driver: InteractiveDriver | None = None,
    rate_card: RateCard | None = None,
    staircase: "PriceStaircase | None" = None,
    run_id: str | None = None,
    started_at: datetime | None = None,
    mirror_diagnostics_to_stderr: bool = True,
    host_capabilities: HostCapabilityReport | None = None,
    routing_preflight: RunRoutingPreflight | None = None,
    residence: RunResidenceName = "local",
) -> int:
    """Drive one ``git-loopy`` invocation to completion.

    Constructs the long-lived per-run state (writers, summary, renderer,
    client, source), drives the iteration loop, and returns the
    appropriate process exit code.

    Args:
        config: The frozen :class:`RunConfig` composed by
            :func:`git_loopy.cli.main`.
        residence: Where this Orchestrator lives, supplied by its launcher.
            Plain Runs remain local. Remote requires an always-on Sandbox;
            never derive this value from a Lane's Execution host.
        rate_card: The **Rate card** :mod:`git_loopy.cli` resolved once at
            **Run** start from the Run's shared live model listing, or ``None``
            when that listing could not be read or carries no prices (#331,
            ADR-0026). Injected rather than fetched here for ADR-0019's reason:
            a card the loop went and got for itself would be a second round
            trip on the path where the picker already made the first. ``None``
            is not a failure — nothing derives from the card, so an absent one
            only makes the rate-card **Insight capability** declare ``false``.
        staircase: The **price staircase** built from the same listing and card,
            or ``None``. Read only at Run end, by **Demotion** (#366), which
            needs to know which pair sits one rung *above* a failing one.
            Injected for the same reason the card is: the listing it derives from
            belongs to the Run, and building a second one here would order one
            listing's rungs by another listing's prices (ADR-0019).
        driver: Optional interactive driver (ADR-0001 observer model). When
            ``None`` (the default, non-interactive path) the line-printer
            :class:`~git_loopy.ui.renderer.Renderer` is the sole sink and the
            loop is driven directly — **byte-for-byte unchanged**. When
            supplied, the driver's Textual-agnostic ``state``
            (:class:`~git_loopy.interactive.state.LiveRunState`) becomes the
            sole sink and :meth:`InteractiveDriver.run` launches the loop and a
            Textual app as **peer asyncio tasks**; ``q`` / ``Ctrl+C`` (Stop)
            cancels the loop task. The Renderer is still constructed but parked
            so issue #28's Detach can swap it back in via
            :meth:`~git_loopy.sinks.SinkFanout.set_sinks`.

    Returns:
        Process exit code:

        * ``0`` — clean termination (empty AFK-ready pool or
          ``max_iterations`` cap reached).
        * ``1`` — abort (every remaining issue skipped or blocked, or a
          preflight / setup failure). Strikes never end the Run (ADR-0070).
    """
    try:
        rolling_pressure.PressureBudgets.from_env(os.environ)
    except ValueError as exc:
        print(f"git-loopy: {exc}", file=sys.stderr)
        return 1

    try:
        release_version = read_runtime_release_version()
    except ReleaseVersionError as exc:
        print(f"git-loopy: Release version error: {exc}", file=sys.stderr)
        return 1

    # A selected Static route on a remote host is unverifiable until that
    # host reports its own listing. Observation is not green-base and not a
    # contribution. Dynamic election is not asked: a snapshot is not a fresh
    # proposal or Pickup read, and this machine's listing is never substituted.
    observed_host = None
    report = host_capabilities
    if report is None and remote_static_execution(config):
        try:
            observed_host = _make_execution_host(
                config.execution_host,
                send_timeout_seconds=config.send_timeout_seconds,
                wrap_up_lead_seconds=config.wrap_up_lead_seconds,
                gate_timeout_seconds=config.gate_timeout_seconds,
            )
        except (ValueError, actions_host_module.ActionsError) as exc:
            print(
                f"git-loopy: Execution host {config.execution_host!r} could not "
                f"be prepared: {exc}",
                file=sys.stderr,
            )
            return exit_code_for("preflight_failed")
        report = await observe_executing_host_capabilities(
            config, host_factory=_make_execution_host, host=observed_host
        )
    if (refusal := routing_choice_refusal(config, host_capabilities=report)) is not None:
        print(f"git-loopy: {refusal}", file=sys.stderr)
        return exit_code_for("preflight_failed")
    # A present report is judged before writers and before green-base, so a
    # rejecting host listing does not dispatch the gate. The result is reused
    # below: the local listing is not fetched twice, and the remote listing
    # is not recorded as this machine's roster.
    if (
        routing_preflight is None
        and report is not None
        and remote_static_execution(config)
    ):
        routing_preflight = await resolve_run_routing_preflight(
            config,
            os.environ,
            capabilities_fetch=lambda: _refresh_harness_capabilities(
                warn=lambda message: print(
                    f"git-loopy: harness capability read failed: {message}",
                    file=sys.stderr,
                )
            ),
            harness_evidence_fetch=lambda: _fetch_harness_evidence(
                warn=lambda message: print(
                    f"git-loopy: {message}", file=sys.stderr
                )
            ),
            host_capabilities=report,
            refresh_roster=True,
        )
        if routing_preflight.refusal is not None:
            print(f"git-loopy: {routing_preflight.refusal}", file=sys.stderr)
            return exit_code_for("preflight_failed")

    # 1) Git seam (root-bound) + prompt file. The client resolves and binds the
    #    repository root once; ``.root`` feeds the writers / prompt / source setup.
    try:
        git = _make_git_client()
    except git_module.GitError as exc:
        print(
            f"git-loopy: failed to resolve git repository root: {exc}",
            file=sys.stderr,
        )
        return 1
    repo_root = git.root

    # 2) Per-Run artifacts. The control artifact needs the repository root, so
    # release and root resolution above intentionally remain outside its scope.
    # From here, every Run preflight and cleanup path remains liveness-visible.
    try:
        writers = create_writers(
            repo_root,
            run_id=run_id,
            started_at=started_at,
            mirror_diagnostics_to_stderr=mirror_diagnostics_to_stderr,
        )
        control = RunControlArtifact.acquire(writers.event_log.path)
    except Exception as exc:
        print(
            f"git-loopy: failed to construct writers bundle: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    diag = writers.diagnostics
    try:
        assertion.start(diag)
    except OSError as exc:
        diag.error(
            "Run refused: cannot prevent idle system sleep: %s; "
            "set GIT_LOOPY_PREVENT_IDLE_SLEEP=off to opt out", exc,
        )
        control.close()
        return exit_code_for("preflight_failed")

    # Base is not Sweep residue. Never let reclamation or a new Agent hide an
    # unfinished publication, including a pre-protocol, unrecorded merge.
    try:
        if git.merge_in_progress():
            raise RuntimeError(
                "unfinished base merge; inspect MERGE_HEAD, index and worktree "
                "and resolve manually before restarting (nothing was reset)"
            )
        journal = PublicationJournal(git)
        if journal.path.exists():
            reconciliation_lease = _make_lease_lifecycle(
                config, git, run_id=writers.run_id, diag=diag, residence=residence,
            )
            reconciled = journal.reconcile(
                _make_github_client() if config.issue_source == "github" else None,
                reconciliation_lease,
            )
            if reconciled is not None:
                diag.info("Publication reconciliation completed for issue #%s", reconciled)
    except (RuntimeError, git_module.GitError, gh_module.GhError, OSError) as exc:
        diag.error(
            "Publication reconciliation refused: %s; inspect %s and base before "
            "restarting; no Sweep or new work was started",
            exc, repo_root / ".git-loopy" / "publication.json",
        )
        control.close()
        return exit_code_for("preflight_failed")

    # A free control lock proves its Run cannot still own a Lane workspace.
    # This is intentionally Event-free: reclaiming someone else's residue is
    # neither an Iteration nor a contribution of this Run, so it happens here —
    # before the Run announces itself — and never reaches the wire.
    try:
        sweep_report = sweep_module.sweep(
            git=git,
            github=_make_github_client() if config.issue_source == "github" else None,
            control_dir=repo_root / ".git-loopy" / "logs",
            base_branch=sweep_module.resolve_base_ref(git),
            dry_run=False,
        )
    except (git_module.GitError, gh_module.GhError, OSError) as exc:
        diag.warning("start-of-Run sweep skipped: %s", exc)
    else:
        if sweep_report.reclaimed_anything:
            diag.info(
                "start-of-Run sweep reclaimed %d worktree(s), %d branch(es) "
                "and %d director(ies)",
                len(sweep_report.worktrees),
                len(sweep_report.branches),
                len(sweep_report.directories),
            )
            for stem in sweep_report.runs:
                diag.info("start-of-Run sweep reclaimed Run logs: %s", stem)

    if config.execution_host not in events_module.PYTHON_EXECUTION_HOSTS:
        supported = ", ".join(events_module.PYTHON_EXECUTION_HOSTS) or "(none)"
        print(
            f"git-loopy: Execution host {config.execution_host!r} is unsupported: "
            "the Python distribution declares "
            f"parallel_capabilities.execution_hosts as [{supported}]. "
            "Set GIT_LOOPY_EXECUTION_HOST to a declared placement.",
            file=sys.stderr,
        )
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        control.close()
        return exit_code_for("preflight_failed")

    # A declared placement still has to be *buildable* here, at preflight. The
    # Actions host needs the account's concurrency ceiling and the repository it
    # dispatches into; discovering either is missing at the first reservation
    # would strand Lanes that are already open and dress an environment failure
    # up as a contribution's.
    try:
        selected_execution_host = (
            observed_host
            if observed_host is not None
            else _make_execution_host(
                config.execution_host,
                send_timeout_seconds=config.send_timeout_seconds,
                wrap_up_lead_seconds=config.wrap_up_lead_seconds,
                gate_timeout_seconds=config.gate_timeout_seconds,
            )
        )
    except (ValueError, actions_host_module.ActionsError) as exc:
        print(
            f"git-loopy: Execution host {config.execution_host!r} could not be "
            f"prepared: {exc}",
            file=sys.stderr,
        )
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        control.close()
        return exit_code_for("preflight_failed")

    if selected_execution_host is not None:
        try:
            base_revision = git.head_sha()
        except git_module.GitError as exc:
            print(
                "git-loopy: remote host preflight could not resolve the clean "
                f"base revision: {exc}",
                file=sys.stderr,
            )
            try:
                writers.run_summary.flush()
            except Exception as flush_exc:
                diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
            control.close()
            return exit_code_for("preflight_failed")
        host_preflight = await selected_execution_host.run_preflight(
            run_id=writers.run_id, base_revision=base_revision
        )
        if not host_preflight.passed:
            print(
                "git-loopy: remote host green-base preflight failed: "
                f"{host_preflight.detail}",
                file=sys.stderr,
            )
            try:
                writers.run_summary.flush()
            except Exception as flush_exc:
                diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
            control.close()
            return exit_code_for("preflight_failed")

    github_client = (
        _make_github_client() if config.issue_source == "github" else None
    )
    environment_preflight = resolve_run_environment_preflight(
        repo_root=repo_root,
        issue_source=config.issue_source,
        github_client=github_client,
        label_client=(
            _make_label_client() if config.issue_source == "github" else None
        ),
    )
    for warning in environment_preflight.warnings:
        diag.warning("%s", warning.message)
    if not environment_preflight.passed:
        for failure in environment_preflight.failures:
            diag.error("%s", failure.message)
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        control.close()
        return exit_code_for("preflight_failed")

    # A selected route is verified against the authenticated harness *here*:
    # after the host is known to be usable and before a single session is
    # opened, so an unsupported or unverifiable selection costs no work at all
    # (#560, #561, ADR-0057). An unselected Run still performs this read once:
    # it refreshes the operator's available-model roster without making that
    # advisory observation a route gate.
    if routing_preflight is None:
        routing_preflight = await resolve_run_routing_preflight(
            config,
            os.environ,
            capabilities_fetch=lambda: _refresh_harness_capabilities(
                warn=lambda message: diag.warning(
                    "harness capability read failed: %s", message
                )
            ),
            harness_evidence_fetch=lambda: _fetch_harness_evidence(warn=diag.warning),
            host_capabilities=report,
            refresh_roster=True,
        )
    if routing_preflight.refusal is not None:
        print(f"git-loopy: {routing_preflight.refusal}", file=sys.stderr)
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        control.close()
        return exit_code_for("preflight_failed")

    if routing_preflight.dynamic_refusal is not None:
        print(f"git-loopy: {routing_preflight.dynamic_refusal}", file=sys.stderr)
    dynamic_routing = None
    if routing_preflight.admission_ledger is not None:
        dynamic_routing = _DynamicRoutingSetup(
            prerequisites=routing_preflight.prerequisites,
            admission_ledger=routing_preflight.admission_ledger,
            feedback_loops=_declared_feedback_loops(repo_root),
            measured=_declared_measured_routing(repo_root),
    )

    try:
        prompt_text = _read_prompt(repo_root, os.environ)
    except FileNotFoundError as exc:
        print(f"git-loopy: {exc}", file=sys.stderr)
        control.close()
        return 1

    # 3) Cost denomination — resolved once per Run and threaded as one seam
    #    (#328), so every Cost-bearing surface denominates identically. Cost is
    #    the **AI Credits** the harness reported billing (ADR-0026, #329), which
    #    needs nothing loaded and can therefore never stop a Run from starting:
    #    the price-file preflight that could abort here is deleted with the table
    #    it validated (#330).
    denomination = BilledCreditsDenomination()

    # 4) Renderer + sink fan-out.
    summary = RunSummary(
        denomination=denomination,
        # Read off the same declaration published in the Run-start capability
        # block, so "this Orchestrator cannot report Cost" and "no billing
        # telemetry reached us" cannot drift apart from what the stream says.
        cost_reportable=bool(
            events_module.PYTHON_INSIGHT_CAPABILITIES.get("cost", False)
        ),
    )
    console = get_console()
    renderer = Renderer(
        console=console,
        summary=summary,
        verbosity=config.verbosity,
        render_reasoning=config.render_reasoning,
    )
    # The line-printer Renderer is the sole sink on the non-interactive
    # path (issue #22); JSONL logging is written separately and stays
    # always-on regardless of which sinks are registered. On the interactive
    # path (issue #23, ADR-0001) the driver's Textual-agnostic LiveRunState
    # is the primary sink. For #26's Log + Summary tabs a SECOND sink is
    # registered: a Renderer writing the same line-printer output to an
    # in-memory buffer (safe while Textual owns the real terminal). It drives
    # the shared RunSummary (Summary tab) and its buffer feeds the Log tab.
    # The stdout Renderer above stays parked (not in the sink list) so #28's
    # Detach can swap it back in via set_sinks once the TUI tears down.
    if driver is None:
        sinks = SinkFanout([renderer])
    else:
        log_buffer = io.StringIO()
        log_renderer = Renderer(
            console=Console(file=log_buffer, force_terminal=False),
            summary=summary,
            verbosity=config.verbosity,
            render_reasoning=config.render_reasoning,
        )
        sinks = SinkFanout([driver.state, log_renderer])
        driver.attach_panes(summary=summary, log_source=log_buffer.getvalue)
        # Hand the driver the exit-model seam (issue #28): the swappable sink
        # list, the parked stdout Renderer to swap in on Detach, the real
        # console for the Stop / natural-completion scrollback summary, and
        # The observer test seam receives the run's durable record too, so a
        # custom driver can annotate the same JSONL stream if it needs to.
        driver.attach_detach(
            sinks=sinks,
            line_printer=renderer,
            console=console,
            record=EventEmitter(
                run_id=writers.run_id,
                event_log=writers.event_log,
                sinks=sinks,
                diag=writers.diagnostics,
            ),
        )
    # 5) IssueSource (factory dispatches on config.issue_source). A
    #    ValueError here means the config carried a value the loop
    #    doesn't recognise — surface a clean exit 1 rather than letting
    #    the exception escape.
    include_prs = _resolve_include_prs(config, repo_root)
    try:
        source = _make_issue_source(
            config,
            repo_root,
            diag,
            include_prs=include_prs,
            github_client=github_client,
        )
    except ValueError as exc:
        diag.error("issue source construction failed: %s", exc)
        print(f"git-loopy: {exc}", file=sys.stderr)
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        control.close()
        return 1

    # 6) Skill catalog. git-loopy ships no Skills; it installs them from the
    #    pinned external repository and refreshes that install at the start of
    #    every Run (ADR-0025), so a Run always executes the revision this
    #    distribution stands behind rather than whatever was left on disk. An
    #    unreachable upstream is a warning, not a failure — the Run continues on
    #    the installed catalog. Only a machine with *no* catalog at all stops
    #    here, because that Run has no Skills to expose and would otherwise
    #    discover it one Iteration later.
    try:
        skill_refresh = refresh_installed_catalog()
    except SkillInstallError as exc:
        diag.error("Skill catalog install failed: %s", exc)
        print(f"git-loopy: {exc}", file=sys.stderr)
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        control.close()
        return exit_code_for("preflight_failed")
    if skill_refresh.warning:
        diag.warning("Skill catalog refresh: %s", skill_refresh.warning)
        print(f"git-loopy: {skill_refresh.warning}", file=sys.stderr)
    if skill_refresh.changed:
        diag.info("%s", describe_refresh(skill_refresh))
        print(f"git-loopy: {describe_refresh(skill_refresh)}", file=sys.stderr)

    # 7) SDK client (lazy via the factory the tests monkeypatch). If
    #    construction itself raises (SDK install broken, port already
    #    held by another process, etc.) we must surface a clean error
    #    rather than letting the traceback escape ``asyncio.run``.
    client: CopilotClient | None = None
    try:
        client = _make_client()
    except Exception as exc:
        diag.error(
            "CopilotClient construction failed: %s: %s",
            type(exc).__name__, exc,
        )
        print(
            f"git-loopy: failed to construct CopilotClient: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        # Best-effort: still flush the writers so the operator gets at
        # least an empty run-summary JSON pointing at the failure.
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        control.close()
        return 1

    skill_workspace = TemporaryDirectory(prefix="git-loopy-run-skills-")
    try:
        await client.start()
        sandbox_settings = await resolve_run_sandbox(client, residence=residence)
        if sandbox_settings is not None and selected_execution_host is not None:
            if selected_execution_host.placement != execution_host_module.LOCAL_EXECUTION_HOST_PLACEMENT:
                raise SandboxError(
                    f"The {selected_execution_host.placement} Execution host cannot forward "
                    "the required Sandbox policy. Select the local Execution host "
                    "(GIT_LOOPY_EXECUTION_HOST=local); the Run will not dispatch "
                    "unsandboxed Agents."
                )
        skill_preflight = await resolve_run_skill_preflight(
            client,
            config=config,
            git=git,
            prompt_text=prompt_text,
            repo_root=repo_root,
            installed_skills_dir=_installed_skills_path(),
            workspace=Path(skill_workspace.name),
            discoverer=_discover_skill_catalog,
        )
    except SandboxError as exc:
        diag.error("Sandbox preflight failed: %s", exc)
        print(f"git-loopy: Sandbox preflight failed: {exc}", file=sys.stderr)
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        try:
            await client.stop()
        except Exception as stop_exc:
            diag.warning("CopilotClient.stop() failed: %s", stop_exc)
        skill_workspace.cleanup()
        control.close()
        return exit_code_for("preflight_failed")
    except (
        OSError,
        PromptMetadataError,
        SkillInstallError,
        SkillExposureError,
        SkillPolicyResolutionError,
    ) as exc:
        diag.error("Skill policy preflight failed: %s: %s", type(exc).__name__, exc)
        print(
            f"git-loopy: Skill policy preflight failed: {exc}. "
            "Inspect the catalog and configured policy with `git-loopy skills`.",
            file=sys.stderr,
        )
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        try:
            await client.stop()
        except Exception as stop_exc:
            diag.warning("CopilotClient.stop() failed: %s", stop_exc)
        skill_workspace.cleanup()
        control.close()
        # Skill preflight is preflight: it answers to the Wrapper contract's
        # `preflight_failed` reason rather than to a literal that merely
        # happens to equal it today.
        return exit_code_for("preflight_failed")
    except RuntimeError as exc:
        diag.error(
            "CopilotClient start or Skill catalog preflight failed: %s: %s",
            type(exc).__name__,
            exc,
        )
        print(
            "git-loopy: failed to start Copilot or discover the Skill catalog: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        try:
            await client.stop()
        except Exception as stop_exc:
            diag.warning("CopilotClient.stop() failed: %s", stop_exc)
        skill_workspace.cleanup()
        control.close()
        # Skill preflight is preflight: it answers to the Wrapper contract's
        # `preflight_failed` reason rather than to a literal that merely
        # happens to equal it today.
        return exit_code_for("preflight_failed")

    # Dispatch always builds the Rolling-dispatch orchestrator (#219, ADR-0020).
    # Its embedded serial driver owns Runs whose Pool offers no Lane work.
    #
    # The **Task-type classifier**'s pair (#409, ADR-0029) is resolved once here,
    # from the same staircase **Demotion** steps, and handed to whichever
    # orchestrator is built: an issue's Task type is a fact about the issue, so
    # the two modes must not be able to infer it on different models. Absent —
    # no roster, no **Rate card**, no configured pair — leaves the classifier
    # inert and every issue exactly where it was before this slice.
    classifier_pair = resolve_pickup_classifier_pair(
        config, staircase, warn=lambda message: diag.warning("%s", message)
    )
    task_type_client = _make_task_type_label_client()
    # Activation of the **Lease** (#390, ADR-0033). Resolved here, once per
    # Run, so every Lease this Run holds is held by one lifecycle under one
    # `run_id` — which is also what stops a Run contending with itself, since
    # the serial driver and every Lane consult the same object. `None` — the
    # PRDs backend, or a clone whose `origin` names no repository — restores
    # exactly the pre-ADR-0033 behaviour of one Run, unguarded, everywhere.
    lease = _make_lease_lifecycle(
        config, git, run_id=writers.run_id, diag=diag, residence=residence,
    )
    loop: _ParallelLoop
    try:
        loop = _ParallelLoop(
            config=config,
            release_version=release_version,
            git=git,
            prompt_text=prompt_text,
            denomination=denomination,
            writers=writers,
            sinks=sinks,
            summary=summary,
            client=client,
            skill_preflight=skill_preflight,
            source=source,
            diag=diag,
            gate_runner=_make_gate_runner(
                timeout_seconds=config.gate_timeout_seconds, diagnostics=diag,
            ),
            worktree_setup=_make_worktree_setup(),
            include_prs=include_prs,
            rate_card=rate_card,
            classifier_pair=classifier_pair,
            task_type_client=task_type_client,
            route_tracker=github_client,
            execution_host=selected_execution_host,
            dynamic_routing=dynamic_routing,
            lease=lease,
            static_capabilities=routing_preflight.capabilities,
            host_capabilities=routing_preflight.host_capabilities,
            sandbox_settings=sandbox_settings,
            residence=residence,
        )
    except git_module.GitError as exc:
        # Rolling dispatch resolves where its **Lane workspaces** live up front
        # (#449). A clone that cannot name its git directory has nowhere to
        # place them, so this is a preflight refusal before work starts.
        diag.error("Lane workspace preflight failed: %s", exc)
        print(
            f"git-loopy: rolling dispatch could not resolve this repository's "
            f"git directory, so it has nowhere to place a Lane workspace: {exc}",
            file=sys.stderr,
        )
        try:
            writers.run_summary.flush()
        except Exception as flush_exc:
            diag.warning("RunSummaryWriter.flush() failed: %s", flush_exc)
        try:
            await client.stop()
        except Exception as stop_exc:
            diag.warning("CopilotClient.stop() failed: %s", stop_exc)
        skill_workspace.cleanup()
        control.close()
        return exit_code_for("preflight_failed")

    exit_code = 1
    try:
        try:
            with writers.event_log, writers.run_summary:
                # Root OTel span for the entire iteration loop. The
                # SDK's subprocess telemetry (configured via
                # _build_telemetry_config) nests under this span's
                # W3C trace context — see git_loopy.telemetry.otel
                # module docstring for the propagation contract.
                with telemetry.span("git_loopy.run"):
                    try:
                        # Any attached client Stops through the same two entry
                        # points the launching terminal uses. The watcher does
                        # not emit; the Run does, once per latched stage.
                        watcher = asyncio.create_task(
                            stop_request.watch_client_stops(
                                loop, control.path, diag
                            )
                        )
                        suspension_watcher = (
                            asyncio.create_task(lease.watch_suspensions())
                            if lease is not None else None
                        )
                        try:
                            if driver is None:
                                exit_code = await loop.drive()
                            else:
                                # ADR-0001: the app and the loop run as peer
                                # asyncio tasks; the driver owns the peering and
                                # Stop-cancels the loop task.
                                exit_code = await driver.run(loop.drive)
                        finally:
                            watcher.cancel()
                            if suspension_watcher is not None:
                                suspension_watcher.cancel()
                                try:
                                    await suspension_watcher
                                except asyncio.CancelledError:
                                    pass
                            try:
                                await watcher
                            except asyncio.CancelledError:
                                pass
                    except Exception as exc:
                        diag.error(
                            "git-loopy loop crashed: %s: %s",
                            type(exc).__name__, exc,
                        )
                        exit_code = 1
        except Exception as exc:
            # Writer __exit__ raised (disk full, perm denied flushing
            # the run-summary JSON, etc.). The body already ran; we
            # just couldn't persist. Don't let this turn into a
            # tracebacked exit.
            diag.error(
                "writers __exit__ failed: %s: %s",
                type(exc).__name__, exc,
            )
            print(
                f"git-loopy: writers __exit__ failed: "
                f"{type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            exit_code = 1
    finally:
        # **Demotion** (#366, ADR-0030), at the one genuinely quiescent point a
        # Run has: `drive()` has returned, every Lane has finalized, the run
        # summary is flushed, and nothing is in flight to race over the single
        # tracked artifact. In a `finally` so a crashed or Stop-cancelled Run
        # still records what its completed contributions established — the rows
        # are already final, and discarding them would make a Run that ended
        # badly the one Run whose experience is thrown away.
        _demote_after_run(config, git, loop, staircase, diag)
        # Always release the SDK subprocess, even on a body-level crash.
        if client is not None:
            try:
                await client.stop()
            except Exception as exc:
                diag.warning("CopilotClient.stop() failed: %s", exc)
        skill_workspace.cleanup()
        # Drain OTel exporters AFTER the root `git_loopy.run` span has
        # closed. BatchSpanProcessor buffers — without an explicit
        # flush, spans queued near the end of the run could be dropped
        # on process exit. No-op when OTel is disabled.
        try:
            telemetry.force_flush()
        except Exception as exc:  # pragma: no cover - defensive
            diag.warning("telemetry.force_flush() failed: %s", exc)
        control.close()

    return exit_code


def _demote_after_run(
    config: RunConfig,
    git: git_module.Git,
    loop: "_Loop | _ParallelLoop",
    staircase: "PriceStaircase | None",
    diag: logging.Logger,
) -> None:
    """Hand this Run's **Lane contributions** to **Demotion** (#366, ADR-0030).

    A thin adapter and nothing more: the rule, the threshold, the write and the
    commit all live in :mod:`git_loopy.demotion`, which imports no **Trial**, no
    search and no dispatcher — so *"Demotion notifies and starts no search"*
    holds by where the code sits rather than by anything this function
    remembers to do.

    Every failure is swallowed and logged. Rewriting a routing table is never a
    precondition for the work a Run has already finished, and this runs after the
    exit code has been decided, so nothing here can change it.
    """
    contributions = loop.finalized_contributions
    if not contributions:
        return
    try:
        from git_loopy import demotion as demotion_module

        demotion_module.demote_after_run(
            repo_root=git.root,
            config=config,
            staircase=(
                staircase
                if staircase is not None
                else PriceStaircase(refusal=StaircaseRefusal.NO_RATE_CARD)
            ),
            contributions=contributions,
            git=git,
            warn=lambda message: print(
                f"git-loopy: warning: {message}", file=sys.stderr
            ),
        )
    except Exception as exc:  # pragma: no cover - defensive
        diag.warning(
            "Demotion could not run (%s: %s); the Run is unaffected.",
            type(exc).__name__,
            exc,
        )
