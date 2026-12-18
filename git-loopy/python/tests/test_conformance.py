"""Python reference adapter for the language-neutral Conformance fixtures."""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import re
import tomllib
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from decimal import Decimal
from typing import Any, Callable, Mapping, Sequence

import pytest
from rich.console import Console

from git_loopy.calibration_search import (
    PROMOTION_TRIALS,
    SearchBudget,
    SearchStop,
    TrialRequest,
    TrialResult,
    TrialRunner,
    search_price_staircase,
)
from git_loopy.trial_concurrency import InlineTrialDispatcher
from git_loopy.denomination import BilledCreditsDenomination
from git_loopy import dynamic_route
from git_loopy import route_preparation
from git_loopy import events as events_module
from git_loopy import cli as cli_module
from git_loopy import config as config_module
from git_loopy import gh as gh_module
from git_loopy import loop as loop_module
from git_loopy import version as version_module
from git_loopy import wrapper as wrapper_module
from git_loopy.release_version import read_runtime_release_version
from git_loopy.run_routing_preflight import routing_choice_refusal
from git_loopy.config import (
    CONTEXT_TIERS,
    DEFAULT_MAX_NMT_STRIKES,
    MODEL_CONTEXT_TIERS,
    MODEL_REASONING_EFFORTS,
    EffortGateWarning,
    RoutingLifecyclePosition,
    RoutingResolution,
    RoutingSource,
    TASK_TYPE_KEYS,
    RunConfig,
    SkillPolicyInput,
    SkillPolicyInputs,
    TaskTypeError,
    gate_reasoning_effort,
    resolve_iteration_model,
)
from git_loopy.attempt_evidence import AttemptEvidenceLedger
from git_loopy.attempt_lifecycle import AttemptLedger, AttemptState
from git_loopy.escalation import EscalationLedger
from git_loopy.session_outcome import SessionOutcome
from git_loopy.interactive.state import RETROACTIVE_BINDING_SOURCES, LiveRunState
from git_loopy.run_readback import run_start_payload
from git_loopy.static_route import (
    HarnessCapabilities,
    HarnessModel,
    RoutePolicy,
    StaticRoute,
    StaticRouteError,
    StaticRouteRefusal,
    validate_static_route,
)
from git_loopy.gh import (
    LIST_MAX_LIMIT,
    LIST_PAGE_LIMIT,
    ReadOutcome,
    ReadStep,
    next_read_step,
)
from git_loopy.readiness import (
    SKIP_AWAITING_PULL_REQUEST_MERGE,
    SKIP_BLOCKED_BY_OPEN_DEPENDENCY,
    SKIP_READINESS_UNPROVABLE,
    BlockedByRead,
    BlockerNode,
    ClosingPullRequestNode,
    ClosingPullRequestRead,
    Readiness,
    closing_connection_complete,
    decide_readiness,
    state_failure_scope,
    state_request_count,
)
from git_loopy.issue_order import (
    LABEL_PRIORITY,
    MAX_ACCEPTED_YEAR,
    MIN_ACCEPTED_YEAR,
    OrderableIssue,
    TimestampDefect,
    order_issues,
    promote_pinned,
)
from git_loopy.issue_pin import PIN_READS, pin_live_after
from git_loopy.serial_pickup import reason_for
from git_loopy.measured_routing import ProvingTask
from git_loopy import measured_routing as measured_routing_module
from git_loopy.staircase import Candidate
from git_loopy.interactive.view_model import project_run_view
from git_loopy import rolling_scheduler as rolling_scheduler_module
from git_loopy import serial_pickup
from git_loopy.repository_identity import repository_from_remote_url
from git_loopy.rollup import IterationRollupAccumulator
from git_loopy import rollup as rollup_module
from git_loopy.skill_exposure import SkillExposure
from git_loopy.skill_policy import (
    MissingEnabledSkills,
    MissingRequiredSkills,
    SKILL_SOURCE_KINDS,
    SkillCatalog,
    SkillCatalogWinner,
    SkillInventoryUnavailable,
    SkillPolicyFallback,
    SkillPolicyResolutionError,
    SkillPolicyScope,
    SkillPolicyStartupState,
    UntrackedProjectSkills,
    classify_skill_policy_startup,
    resolve_skill_policy,
)
from git_loopy.skill_run_preflight import RunSkillPreflight
from git_loopy.sources import (
    confirms_empty_pool,
    is_afk_ready,
    unbound_pool_outcome,
)
from git_loopy.ui import RunSummary
from git_loopy.ui.renderer import Renderer
from git_loopy.wrapper import (
    CLOSE_KEYWORD_RE,
    did_iteration_make_progress,
    extract_close_refs,
)


CONFORMANCE_DIR = Path(__file__).parents[2] / "conformance"


def _load_fixture(name: str) -> dict[str, Any]:
    return json.loads((CONFORMANCE_DIR / name).read_text(encoding="utf-8"))


_DISCRIMINATOR = _load_fixture("discriminator.json")


@pytest.mark.parametrize(
    "case",
    [
        case for case in _DISCRIMINATOR["cases"]
        if "python" in case.get("distributions", _DISCRIMINATOR["distributions"])
    ],
    ids=lambda case: case["id"],
)
def test_discriminator_fixture(case: dict[str, Any]) -> None:
    from git_loopy.sources import afk_ready_exclusion

    title = case.get("title", "")
    labels = tuple(case.get("labels", ()))
    assert is_afk_ready(case["body"], title=title, labels=labels) is case["eligible"]
    assert (
        afk_ready_exclusion(case["body"], title=title, labels=labels)
        == case["exclusion_reason"]
    )


def test_discriminator_reason_vocabulary_and_dormant_baseline() -> None:
    from git_loopy.sources import EXCLUSION_REASONS

    assert tuple(_DISCRIMINATOR["exclusion_reasons"]) == EXCLUSION_REASONS
    assert _DISCRIMINATOR["baseline_exclusion_reasons"] == [
        "missing_what_to_build", "missing_acceptance_criteria",
        "missing_both_sections", "planning_document",
    ]
    for distribution in ("python", "shell", "powershell"):
        cases = [
            case for case in _DISCRIMINATOR["cases"]
            if distribution in case.get("distributions", _DISCRIMINATOR["distributions"])
        ]
        vocabulary = _DISCRIMINATOR[
            "exclusion_reasons" if distribution == "python" else "baseline_exclusion_reasons"
        ]
        assert {case["exclusion_reason"] for case in cases if not case["eligible"]} == set(
            vocabulary
        )


def test_pool_exclusion_events_carry_the_discriminator_vocabulary() -> None:
    from git_loopy.sources import EXCLUSION_REASONS

    contract = _EVENT_SCHEMA["payload_contracts"]["wrapper.pool.excluded"]
    assert tuple(contract["reason_values"]) == EXCLUSION_REASONS
    assert contract["reason_distributions"] == {
        "non_execution_task_type": ["python"],
    }


_ISSUE_ORDERING = _load_fixture("issue-ordering.json")
ISSUE_ORDERING_FIXTURE = CONFORMANCE_DIR / "issue-ordering.json"


def _orderable(candidate: Mapping[str, Any]) -> OrderableIssue:
    """One fixture record as the seam's own input type.

    Translation only, per the Conformance README: the adapter may shape fixture
    records into native values but must call the production seam rather than
    reproduce it.
    """
    return OrderableIssue(
        number=candidate["number"],
        created_at=candidate["created_at"],
        labels=tuple(candidate["labels"]),
    )


@pytest.mark.parametrize(
    "case",
    _ISSUE_ORDERING["cases"],
    ids=lambda case: case["id"],
)
def test_issue_ordering_fixture(case: dict[str, Any]) -> None:
    """The total order over eligible issues, pinned language-neutrally (§3.2).

    Selection order is a contract term rather than each member's own sort: three
    Orchestrators that agree on eligibility and disagree on *which* eligible
    issue comes first would pick different work from identical input, and
    nothing in the Event stream would say why.
    """
    result = order_issues(_orderable(candidate) for candidate in case["issues"])
    # The **Pin** (#396) is applied to the finished order rather than folded
    # into the sort key, so the fixture composes the two seams exactly as a
    # Pool read does. `pin` is absent on every pre-1.14 case, which is what
    # keeps them a regression test for the unpinned path.
    order = promote_pinned(result.order, case.get("pin"))

    assert [issue.number for issue in order] == case["expected"]["order"]
    assert (
        order[0].number if order else None
    ) == case["expected"]["selected"]
    assert [
        {"issue": undated.number, "defect": undated.defect.value}
        for undated in result.undated
    ] == case["expected"]["undated"]


def test_issue_ordering_fixture_pins_the_priority_label() -> None:
    """**Priority** is carried on a label, so its *name* is a contract term.

    A port reading a different string would order a Pool nobody labelled.
    """
    assert _ISSUE_ORDERING["priority_label"] == LABEL_PRIORITY


def test_issue_ordering_fixture_pins_the_accepted_year_range() -> None:
    """The narrow grammar is declared, not discovered from a rejection.

    A port that accepted years outside it would date an issue the reference
    member reports as undated — and undated issues sort last, so the two would
    disagree about the head of the order.
    """
    assert _ISSUE_ORDERING["accepted_year_range"] == {
        "min": MIN_ACCEPTED_YEAR,
        "max": MAX_ACCEPTED_YEAR,
    }


def test_every_timestamp_defect_is_covered_by_an_ordering_case() -> None:
    """A declared vocabulary no case exercises is a vocabulary nothing pins.

    Same shape as the discriminator's exclusion reasons: the two defects send an
    operator to different places, so both have to be reachable from the fixture.
    """
    declared = set(_ISSUE_ORDERING["timestamp_defects"])

    assert declared == {defect.value for defect in TimestampDefect}

    covered = {
        undated["defect"]
        for case in _ISSUE_ORDERING["cases"]
        for undated in case["expected"]["undated"]
    }
    assert covered == declared


def test_issue_ordering_fixture_pins_that_the_pin_outranks_priority() -> None:
    """Two overrides of the order meet, and the fixture says which wins.

    Declared rather than left to be inferred from one case: a port that ranked
    **Priority** above a **Pin** would honour ``--issue N`` on most repositories
    and silently ignore it on exactly the ones that use the label.
    """
    assert _ISSUE_ORDERING["pin_outranks_priority"] is True

    ordered = order_issues(
        (
            OrderableIssue(
                number=1, created_at="2024-01-01T00:00:00Z", labels=(LABEL_PRIORITY,)
            ),
            OrderableIssue(number=2, created_at="2025-01-01T00:00:00Z", labels=()),
        )
    ).order

    assert [issue.number for issue in promote_pinned(ordered, 2)] == [2, 1]


def test_the_pin_is_exercised_by_an_ordering_case() -> None:
    """A dimension the fixture declares and no case drives pins nothing."""
    assert any(case.get("pin") is not None for case in _ISSUE_ORDERING["cases"])


def test_ordering_cases_are_named_uniquely() -> None:
    """Case ids are the parametrize ids every port reports failures by."""
    ids = [case["id"] for case in _ISSUE_ORDERING["cases"]]

    assert len(ids) == len(set(ids))


_PIN_DURATION = _load_fixture("pin-duration.json")


@pytest.mark.parametrize(
    "case",
    _PIN_DURATION["cases"],
    ids=lambda case: case["id"],
)
def test_pin_duration_fixture(case: dict[str, Any]) -> None:
    """How long a **Pin** lasts: the first Pickup that reads it spends it (#644).

    Each step is one Pickup. It orders the Pool with the Pin still live before
    it, names what a binding of the Pin would report, then asks the production
    spend decision whether the Pin is live afterwards. The read outcome is an
    input, so eligibility stays out of the fixture.
    """
    pin = case["pin"]
    live = True
    for index, pickup in enumerate(case["pickups"], start=1):
        live_pin = pin if live else None
        issues = [_orderable(candidate) for candidate in pickup["issues"]]
        order = promote_pinned(order_issues(issues).order, live_pin)
        pinned = next((issue for issue in issues if issue.number == pin), None)
        reason = (
            None
            if pinned is None
            else reason_for(pinned.number, pinned.labels, pin=live_pin)
        )
        live = pin_live_after(
            live,
            listed=pinned is not None,
            complete=pickup["complete"],
            read=pickup["pin_read"],
        )

        assert {
            "order": [issue.number for issue in order],
            "pin_reason": reason,
            "live_after": live,
        } == pickup["expected"], f"Pickup {index}"


def test_pin_duration_fixture_declares_the_production_read_vocabulary() -> None:
    """The read outcomes a step may name are the ones the spend decision knows."""
    assert set(_PIN_DURATION["pin_reads"]) == PIN_READS
    used = {
        pickup["pin_read"]
        for case in _PIN_DURATION["cases"]
        for pickup in case["pickups"]
        if pickup["pin_read"] is not None
    }
    assert used == PIN_READS


def test_pin_duration_fixture_covers_every_named_case() -> None:
    """Cases (a)-(f) of #644 are each driven by at least one row."""
    covered = {case["covers"] for case in _PIN_DURATION["cases"]}

    assert covered == set(_PIN_DURATION["covers"]) == set("abcdef")
    ids = [case["id"] for case in _PIN_DURATION["cases"]]
    assert len(ids) == len(set(ids))


# --------------------------------------------------------------------------- #
# Fetch completeness (§2.1) — the read the order is computed over              #
# --------------------------------------------------------------------------- #


def _walk_read(case: Mapping[str, Any]) -> tuple[dict[str, Any], list[ReadStep]]:
    """Drive ``next_read_step`` over a fixture backlog and report the walk.

    Translation only, per the Conformance README. The adapter simulates the
    *source* — a backlog of ``backlog`` issues answers an ask of ``limit`` with
    ``min(backlog, limit)`` rows, and a ``null`` backlog is one no limit can
    exhaust — and the production seam makes every decision about what that page
    means. Simulating the source rather than ``gh`` is what keeps the case
    offline and identical in three languages.

    Returns the terminal observation the fixture compares against *and* every
    step the walk took, because a fixture that only checked the last one would
    accept a seam that reported the wrong outcome on every page before it.
    """
    backlog = case["backlog"]
    asks: list[int] = []
    steps: list[ReadStep] = []
    limit = LIST_PAGE_LIMIT
    while True:
        asks.append(limit)
        rows = limit if backlog is None else min(backlog, limit)
        step = next_read_step(limit=limit, rows=rows)
        steps.append(step)
        if step.next_limit is None:
            break
        limit = step.next_limit
    head_at_index = case["head_at_index"]
    observed = {
        "asks": asks,
        "rows_read": rows,
        "outcome": step.outcome.value,
        "authoritative": step.authoritative,
        "head_read": None if head_at_index is None else head_at_index < rows,
    }
    return observed, steps


@pytest.mark.parametrize(
    "case",
    _ISSUE_ORDERING["read_cases"],
    ids=lambda case: case["id"],
)
def test_issue_ordering_read_case(case: dict[str, Any]) -> None:
    """The candidate read reaches the whole backlog, or says that it did not.

    §2.1 is §3.2's input, which is why this lives in the ordering fixture rather
    than in one of its own: a page boundary falling mid-order decides *which
    issues were ordered at all*, and a member whose read stopped a page early
    would pass every ordering case above while selecting a different head from
    the same repository.
    """
    observed, steps = _walk_read(case)

    assert observed == case["expected"]
    # Every page before the last was ambiguous, and none of them established
    # anything. Asserted rather than assumed: a seam that answered `complete`
    # while still handing back a doubled limit would reach the same terminal
    # step and be indistinguishable from a correct one.
    for step in steps[:-1]:
        assert step.outcome is ReadOutcome.CONTINUE
        assert step.authoritative is False
        assert step.next_limit is not None


def test_issue_ordering_fixture_pins_the_read_schedule() -> None:
    """The doubling schedule is a family decision, not each member's own.

    ``100`` and ``1600`` were three private constants agreeing by convention.
    Two members walking different limits read different backlogs, and a backlog
    is exactly what §3.2 orders — so a divergent ceiling is a divergent head of
    the order, reached without either member sorting anything differently.
    """
    schedule = _ISSUE_ORDERING["read_schedule"]

    assert schedule["first_limit"] == LIST_PAGE_LIMIT
    assert schedule["max_limit"] == LIST_MAX_LIMIT
    assert set(schedule["outcomes"]) == {outcome.value for outcome in ReadOutcome}


def test_every_read_outcome_is_covered_by_a_read_case() -> None:
    """A declared outcome no case reaches is an outcome nothing pins.

    ``continue`` is reached mid-walk rather than at its end, so it is covered by
    a case whose ``asks`` runs to more than one entry rather than by a terminal
    ``outcome``.
    """
    cases = _ISSUE_ORDERING["read_cases"]
    terminal = {case["expected"]["outcome"] for case in cases}

    assert terminal == {ReadOutcome.COMPLETE.value, ReadOutcome.INCOMPLETE.value}
    assert any(len(case["expected"]["asks"]) > 1 for case in cases)


def test_a_read_case_pins_a_page_boundary_falling_mid_order() -> None:
    """The adversarial case the PRD names: the head sits beyond the first page.

    Under the newest-first order this replaced, a fixed page limit hid the
    *oldest* candidates and nothing was about to select those. Under §3.2 the
    head of the order is the oldest issue, so the first page is precisely where
    it is *not* — completeness became a correctness requirement rather than a
    nicety, and this is the case that says so.
    """
    first_limit = _ISSUE_ORDERING["read_schedule"]["first_limit"]

    assert any(
        case["head_at_index"] is not None
        and case["head_at_index"] >= first_limit
        and case["expected"]["head_read"] is True
        and len(case["expected"]["asks"]) > 1
        for case in _ISSUE_ORDERING["read_cases"]
    )


def test_a_truncated_read_is_pinned_as_unauthoritative_for_the_head() -> None:
    """An incomplete read establishes neither emptiness nor the head (§2.1).

    The other half of the same fact: the walk ends, the issues it did read are
    still usable, and the one thing it may not do is claim the head.
    """
    truncated = [
        case
        for case in _ISSUE_ORDERING["read_cases"]
        if case["expected"]["outcome"] == ReadOutcome.INCOMPLETE.value
    ]

    assert truncated
    assert all(case["expected"]["authoritative"] is False for case in truncated)
    assert any(case["expected"]["head_read"] is False for case in truncated)


def test_read_cases_are_named_uniquely() -> None:
    """Case ids are the parametrize ids every port reports failures by."""
    ids = [case["id"] for case in _ISSUE_ORDERING["read_cases"]]

    assert len(ids) == len(set(ids))


_CLOSE_REFERENCES = _load_fixture("close-references.json")


def test_close_reference_fixture_pins_reference_regex() -> None:
    assert CLOSE_KEYWORD_RE.pattern == _CLOSE_REFERENCES["reference_regex"]


@pytest.mark.parametrize(
    "case",
    _CLOSE_REFERENCES["cases"],
    ids=lambda case: case["id"],
)
def test_close_reference_fixture(case: dict[str, Any]) -> None:
    refs = extract_close_refs(case["commit_messages"])
    assert refs == case["extracted_refs"]
    pool = [(ref, "issue") for ref in case["issue_pool"]]
    pool += [(ref, "pr") for ref in case["pr_pool"]]
    assert (
        wrapper_module.actionable_close_refs(case["commit_messages"], pool)
        == case["actionable_refs"]
    )


_REPOSITORY_IDENTITY = _load_fixture("repository-identity.json")


@pytest.mark.parametrize(
    "case",
    _REPOSITORY_IDENTITY["cases"],
    ids=lambda case: case["id"],
)
def test_repository_identity_fixture(case: dict[str, Any]) -> None:
    """Drive the production resolver, not a copy of its rules.

    Translation only, per the Conformance README: the fixture supplies the URL
    a clone's ``origin`` carries and the name every member must reduce it to,
    and ``null`` is as much an expected answer as a name — a member that
    guessed one would contend on a **Lease** ref belonging to another
    repository (ADR-0033).
    """
    assert repository_from_remote_url(case["url"]) == case["expected"]


def test_repository_identity_fixture_case_ids_are_unique() -> None:
    ids = [case["id"] for case in _REPOSITORY_IDENTITY["cases"]]
    assert len(ids) == len(set(ids))


_PROGRESS_STRIKES = _load_fixture("progress-strikes.json")


def _cases_for(fixture: dict[str, Any], distribution: str) -> list[dict[str, Any]]:
    """The fixture cases this distribution runs (fixture schema 2).

    A case naming no ``distributions`` is family-wide; one that names some runs
    only for the members it names. #413 forked ``progress-strikes.json`` this
    way because the **Strike** stopped counting unproductive **Iterations** —
    true of a Runner with an **Attempt lifecycle**, which since ADR-0070 charges
    it to the issue a Session worked, and false of the two Orchestrators that
    hold none,
    so the retained cases keep pinning them to what they implement rather than
    being deleted.
    """
    return [
        case
        for case in fixture["cases"]
        if distribution in case.get("distributions", fixture["distributions"])
    ]


_PYTHON_PROGRESS_STRIKES = _cases_for(_PROGRESS_STRIKES, "python")


@pytest.mark.parametrize(
    "case",
    _PYTHON_PROGRESS_STRIKES,
    ids=lambda case: case["id"],
)
def test_progress_strikes_fixture_pins_the_progress_predicate(
    case: dict[str, Any],
) -> None:
    """The progress predicate a Runner with an **Attempt lifecycle** feeds its Session outcome.

    The Python Runner charges a **Strike** to an issue from a **Session
    outcome** (ADR-0070), and this predicate is one input to that ending, not
    the Strike itself: :func:`~git_loopy.session_outcome.resolve_session_outcome`
    also weighs how the session terminated and what the Agent declared, none of
    which a step carries. So this adapter asserts ``progress`` alone and reads
    no ``max_strikes``, ``strikes`` or ``outcome`` — the Iteration-counting
    accounting only the shell and PowerShell Orchestrators implement, which a
    family-wide case carries for them. The per-issue accounting is pinned
    through its own seams by ``attempt-lifecycle.json``.
    """
    for step in case["steps"]:
        assert (
            did_iteration_make_progress(**step["signals"])
            is step["expected"]["progress"]
        )


def test_the_progress_strike_fork_leaves_every_member_something_to_run() -> None:
    """A selector that narrowed a case to nobody would be a silently dead case.

    The fork is only honest if all three members still drive the fixture, and if
    both halves it separates are *actually* pinned: the Python Runner's cases
    pin its progress predicate both ways and claim nothing about its Strikes —
    every case it runs is family-wide, so each ``strikes`` and ``outcome`` it
    passes over is the shell and PowerShell Orchestrators' and none is its own
    for a reader to mistake for one — while a Run without an **Attempt lifecycle** still
    charges the unproductive Iteration and aborts at the limit.
    """
    for distribution in _PROGRESS_STRIKES["distributions"]:
        assert _cases_for(_PROGRESS_STRIKES, distribution), distribution

    def strike_totals(distribution: str) -> set[int]:
        return {
            step["expected"]["strikes"]
            for case in _cases_for(_PROGRESS_STRIKES, distribution)
            for step in case["steps"]
            if step["expected"]["progress"] is False
        }

    def outcomes(distribution: str) -> set[str]:
        return {
            step["expected"]["outcome"]
            for case in _cases_for(_PROGRESS_STRIKES, distribution)
            for step in case["steps"]
        }

    for case in _PYTHON_PROGRESS_STRIKES:
        assert "distributions" not in case, case["id"]
    assert {
        step["expected"]["progress"]
        for case in _PYTHON_PROGRESS_STRIKES
        for step in case["steps"]
    } == {True, False}
    assert "aborted" in outcomes("shell")
    assert "aborted" in outcomes("powershell")
    assert 0 not in strike_totals("shell")
    assert 0 not in strike_totals("powershell")


_CHECKPOINT_MESSAGES = _load_fixture("checkpoint-messages.json")


@pytest.mark.parametrize(
    "case",
    _CHECKPOINT_MESSAGES["author_cases"],
    ids=lambda case: case["id"],
)
def test_checkpoint_message_author_fixture(case: dict[str, Any]) -> None:
    message = wrapper_module.checkpoint_message(case["active_ref"])
    assert message == case["expected_message"]
    assert extract_close_refs(message) == []
    assert wrapper_module.is_checkpoint_message(message) is True
    assert "#" not in message


@pytest.mark.parametrize(
    "case",
    _CHECKPOINT_MESSAGES["detection_cases"],
    ids=lambda case: case["id"],
)
def test_checkpoint_message_detection_fixture(case: dict[str, Any]) -> None:
    assert (
        wrapper_module.is_checkpoint_message(case["message"]) is case["is_checkpoint"]
    )


_EXIT_CODES = _load_fixture("exit-codes.json")


@pytest.mark.parametrize(
    "case",
    _EXIT_CODES["cases"],
    ids=lambda case: case["id"],
)
def test_exit_code_fixture(case: dict[str, Any]) -> None:
    assert wrapper_module.exit_code_for(case["reason"]) == case["exit_code"]


@pytest.mark.parametrize(
    "case",
    _EXIT_CODES["pool_emptiness_cases"],
    ids=lambda case: case["id"],
)
def test_pool_emptiness_fixture(case: dict[str, Any]) -> None:
    """Which read may claim the exit-`0` empty Pool (§2.2, #541).

    Rides `exit-codes.json` rather than a fixture of its own because it decides
    the same thing those cases map: a read that proved nothing is not entitled
    to `empty_pool`, and the family's disagreement about that would show up as
    one member exiting `0` where another exits `1` over identical data.
    """
    assert (
        confirms_empty_pool(
            complete=case["complete"], remaining=case["remaining"]
        )
        is case["confirms_empty"]
    )


@pytest.mark.parametrize(
    "case",
    _EXIT_CODES["unbound_pool_cases"],
    ids=lambda case: case["id"],
)
def test_unbound_pool_fixture(case: dict[str, Any]) -> None:
    """Which terminal reason a Pool that bound nothing is entitled to (#542).

    The refusal-side companion to `pool_emptiness_cases`, on the same fixture
    for the same reason: an unresolved candidate reports a read that failed,
    not work the Run could not take, so the family must agree that it outranks
    both `all_skipped` and `all_blocked` and ends the Run under
    `preflight_failed`. Three members restating that rule would be three places
    for a failed read to quietly become a terminal Pool fact again.
    """
    assert (
        unbound_pool_outcome(
            candidates=case["candidates"],
            waiting=case["waiting"],
            unresolved=case["unresolved"],
        )
        == case["outcome"]
    )


_EVENT_SCHEMA = _load_fixture("event-schema.json")
_HOST_YIELD = _load_fixture("host-yield.json")
_DASHBOARD_INSIGHTS = _load_fixture("dashboard-insights.json")


def _dashboard_case(case_id: str) -> dict[str, Any]:
    """One Dashboard fixture case by identity, never by positional index."""
    return next(
        case for case in _DASHBOARD_INSIGHTS["cases"] if case["id"] == case_id
    )


_PYTHON_ROLLUP_CASES = [
    case
    for case in _EVENT_SCHEMA["normalized_rollup_cases"]
    if case["orchestrator"] == "python"
]


class _FixtureClock:
    value = 0.0

    def __call__(self) -> float:
        return self.value


class _FixtureWallClock:
    """The Orchestrator's wall clock, sampled independently of its monotonic one.

    Keeping the two clocks separate is what lets a fixture case pin the contract's
    rule that a mid-Run wall-clock adjustment never changes a monotonic duration.
    """

    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


def _fixture_monotonic(
    observed: Any, at: datetime, run_started: datetime
) -> float:
    """One monotonic reading: declared by the case, else derived from ``ts``."""
    if isinstance(observed, (int, float)) and not isinstance(observed, bool):
        return float(observed)
    return (at - run_started).total_seconds()


def test_event_fixture_covers_python_normalized_rollup() -> None:
    assert _PYTHON_ROLLUP_CASES


@pytest.mark.parametrize(
    "case",
    _PYTHON_ROLLUP_CASES,
    ids=lambda case: case["id"],
)
def test_python_normalized_rollup_fixture(case: dict[str, Any]) -> None:
    assert case["input"]["pricing"] == {"models": {}}
    clock = _FixtureClock()
    rollup = IterationRollupAccumulator(
        denomination=BilledCreditsDenomination(),
        monotonic=clock,
    )
    actual = []
    for iteration in case["input"]["iterations"]:
        for fixture_event in iteration["events"]:
            event = dict(fixture_event)
            clock.value = float(event.pop("observed_monotonic"))
            rollup.observe(event)
        finish = iteration["finish"]
        clock.value = float(finish["finished_monotonic"])
        actual.append(
            rollup.finish(
                iter_num=finish["iteration"],
                strikes=finish["strikes"],
                outcome=finish.get("terminal_outcome"),
            )
        )

    assert actual == case["expected"]


def test_wind_down_vocabulary_has_one_declaration() -> None:
    """#457: the two **Wind-down** axes are declared once and pinned here.

    ``cause``, the ordered ``stage`` ladder, the cancel rung's sole cause and
    the single liftable cause all live in ``events`` beside the two literals
    that carry them, so a port copying the family's vocabulary copies the
    constraints with it. Before this they were fixture-only prose, pinned
    against nothing — which is how a producer drifts from the schema a
    Dashboard reads without any suite noticing.

    The ``stage`` assertion is on a *list*, not a set: the ladder's order is
    the contract that makes "non-decreasing" mean anything, and a set would
    let ``cancel`` and ``drain`` swap places silently.
    """
    contract = _EVENT_SCHEMA["payload_contracts"]["wrapper.stop.requested"]
    assert tuple(contract["cause_values"]) == events_module.WIND_DOWN_CAUSES
    assert tuple(contract["stage_order"]) == events_module.WIND_DOWN_STAGES
    assert set(contract["stage_values"]) == set(events_module.WIND_DOWN_STAGES)
    assert contract["cancel_cause"] == events_module.WIND_DOWN_CANCEL_CAUSE

    # The clearing Event's vocabulary is a strict subset of the same causes:
    # only a Strike drain is revocable, so nothing else may ever lift.
    lifted = _EVENT_SCHEMA["payload_contracts"]["wrapper.stop.lifted"]
    assert tuple(lifted["cause_values"]) == events_module.WIND_DOWN_LIFTABLE_CAUSES
    assert set(events_module.WIND_DOWN_LIFTABLE_CAUSES) < set(
        events_module.WIND_DOWN_CAUSES
    )

    # Both are Run control, never Insight and never contribution-scoped.
    assert set(_EVENT_SCHEMA["run_control_types"]) == {
        events_module.WRAPPER_STOP_REQUESTED,
        events_module.WRAPPER_STOP_LIFTED,
    }


def test_pickup_reason_vocabulary_has_one_declaration() -> None:
    """#397: the reason an operator reads is the reason the runner produced.

    ``serial_pickup.PICKUP_REASONS`` is the only place the vocabulary is
    written down in Python, and this is what holds the fixture to it — the
    same discipline ``CONTRIBUTION_TERMINAL_REASONS`` gets. Both Pickup Events
    are pinned against the one declaration, so a reason cannot be added to a
    port without the schema and the Dashboard reader learning it.
    """
    contract = _EVENT_SCHEMA["payload_contracts"]["wrapper.pickup.bound"]
    assert tuple(contract["reason_values"]) == serial_pickup.PICKUP_REASONS

    # A skip's reason is deliberately open: it originates in whatever admission
    # the port applied, so closing it would date the vocabulary to today.
    skip = _EVENT_SCHEMA["payload_contracts"]["wrapper.pickup.skipped"]
    assert skip["reason_values"] is None


def test_pickup_carries_the_routing_resolution_and_mints_no_second_event() -> None:
    """#407: one Pickup, one record — extended rather than joined by a sibling.

    A second Event would put two records on the wire at the same instant, with
    the same key and the same cardinality, and a consumer would have to join
    them to answer one question. So the fixture pins the resolution as *this*
    payload's, and pins its two closed vocabularies against the enums that
    declare them — a Runner cannot invent a source name any more than it can
    invent a Pickup reason.
    """
    contract = _EVENT_SCHEMA["payload_contracts"]["wrapper.pickup.bound"]

    assert contract["routing_optional"] == [
        "model",
        "effort",
        "context_tier",
        "routing_source",
        "task_type_keys",
        "gate_warnings",
        "lifecycle_position",
    ]
    # Observed, never part of the unobserved payload: a missing fact is not a
    # claim, so historical Pickups stay identical when the key is absent.
    assert contract["routing_observed"] == ["effort_configurable"]
    assert not set(contract["routing_observed"]) & set(contract["routing_optional"])
    assert contract["routing_source_values"] == [
        source.value for source in RoutingSource
    ]
    assert contract["lifecycle_position_values"] == [
        position.value for position in RoutingLifecyclePosition
    ]

    # Optional, never required: a Runner that resolves no Routed pair emits
    # the binding exactly as it did at contract 1.13 and stays conforming.
    assert not set(contract["routing_optional"]) & set(
        contract["required_when_present"]
    )
    assert "wrapper.pickup.routed" not in _EVENT_SCHEMA["event_types"].values()


def test_the_production_resolver_projects_the_pinned_pickup_payload() -> None:
    """The fixture is the contract only while the code actually produces it.

    Driven through ``resolve_iteration_model`` — the one seam every surface
    reads — so a routing key renamed in Python without the fixture moving
    fails here rather than in a native port's replay six months later.
    """
    contract = _EVENT_SCHEMA["payload_contracts"]["wrapper.pickup.bound"]
    resolution = resolve_iteration_model(
        RunConfig(
            model="claude-opus-4.8",
            reasoning_effort="max",
            routing={"docs": ("gpt-5-mini", "medium")},
        ),
        ["task-type:docs"],
    )

    payload = resolution.as_pickup_payload()

    assert list(payload) == contract["routing_optional"]
    assert payload["routing_source"] in contract["routing_source_values"]
    assert payload["lifecycle_position"] in contract["lifecycle_position_values"]


def test_the_production_readback_projects_the_pinned_run_start_payload() -> None:
    """The readback is the *only* validation the ``[routing]`` table can have,
    so the fixture stating its shape has to be the shape production emits.

    Driven through ``run_start_payload`` — the composer all three drive paths
    spread into their Run start Event — rather than through the record, so a
    field added to ``RunReadback`` and never wired into the emit is caught
    here. Both nested projections are checked as well: a route is a pair plus
    the key it was configured under, and nothing else.
    """
    contract = _EVENT_SCHEMA["payload_contracts"]["wrapper.run.start"]
    payload = run_start_payload(
        RunConfig(
            model="claude-opus-4.8",
            reasoning_effort="max",
            routing={"docs": ("gpt-5-mini", "medium")},
            escalation_rung=("claude-opus-5", "max"),
        )
    )

    assert list(payload) == contract["readback_optional"]
    assert list(payload["routes"][0]) == contract["readback_route_keys"]
    assert list(payload["escalation_rung"]) == contract["readback_pair_keys"]

    # The keys themselves, never a count of them — a count reveals neither a
    # misspelling nor the six taxonomy members the table left unconfigured.
    assert payload["routes"][0]["key"] == "docs"
    assert set(payload["unconfigured_task_type_keys"]) == set(
        TASK_TYPE_KEYS
    ) - {"docs"}

    # Optional beside `required`, never in it.
    assert not set(contract["readback_optional"]) & set(contract["required"])


def test_a_pinned_stream_carries_a_run_start_that_reads_its_routing_back() -> None:
    """The shape is stated above; this is the sample that makes a native
    port's serializer produce the bytes — the nested route list, the null
    effort a gate dropped, and the warning array beside it included.

    Deliberately a *failing* route: a case where every pair passed would pin
    the readback's easy half and leave the half an operator actually needs
    unexercised.
    """
    contract = _EVENT_SCHEMA["payload_contracts"]["wrapper.run.start"]
    case = next(
        case
        for case in _EVENT_SCHEMA["serialization_cases"]
        if case["id"] == "run-start-routing-readback"
    )
    event = case["event"]

    assert set(contract["required"]) <= set(event)
    for route in event["routes"]:
        assert list(route) == contract["readback_route_keys"]
        assert route["key"] in TASK_TYPE_KEYS
    assert list(event["escalation_rung"]) == contract["readback_pair_keys"]

    refused = next(route for route in event["routes"] if route["gate_warnings"])
    assert refused["effort"] is None
    assert refused["configured_effort"] is not None
    assert set(refused["gate_warnings"]) <= {
        warning.value for warning in EffortGateWarning
    }


def test_a_pinned_stream_carries_a_pickup_that_says_what_it_routed_to() -> None:
    """A vocabulary nothing exercises is a vocabulary no port has to read.

    ``payload_contracts`` states the shape; this is the sample that makes a
    native port's serializer produce the bytes, arrays and nulls included.
    """
    routed = [
        case["event"]
        for case in _EVENT_SCHEMA["serialization_cases"]
        if case["event"]["type"] == "wrapper.pickup.bound"
    ]
    assert routed, "no serialization case pins a routed Pickup"
    for event in routed:
        assert event["routing_source"] in (
            _EVENT_SCHEMA["payload_contracts"]["wrapper.pickup.bound"][
                "routing_source_values"
            ]
        )


def test_pickup_events_are_run_scoped_not_contribution_scoped() -> None:
    """A Pickup precedes the work it binds, so it can name no contribution."""
    identity = _EVENT_SCHEMA["contribution_identity"]
    for literal in ("wrapper.pickup.bound", "wrapper.pickup.skipped"):
        assert literal in identity["scheduler_scoped_types"]
        assert literal not in identity["lifecycle_types"]
        assert literal not in identity["stamped_types"]
        assert literal not in events_module.CONTRIBUTION_SCOPED_EVENT_TYPES


def test_a_pinned_stream_passes_a_candidate_over_without_binding() -> None:
    """The skip is only meaningful if it can outlive the walk that bound.

    A Pickup that skipped and then bound is the easy case. The one worth
    pinning is the walk that skipped and bound *nothing*, because that is the
    shape an operator sees when a backlog is full of work the runner cannot
    take — and it is the shape a reader that assumes every skip is followed by
    a binding renders wrong.
    """
    unbound = 0
    for case in _EVENT_SCHEMA["rolling_stream_cases"]:
        types = [event["type"] for event in case["events"]]
        if "wrapper.pickup.skipped" not in types:
            continue
        last_skip = len(types) - 1 - types[::-1].index("wrapper.pickup.skipped")
        if "wrapper.pickup.bound" not in types[last_skip:]:
            unbound += 1
    assert unbound, "no pinned stream passes a candidate over without binding"


def test_a_pinned_stream_binds_every_lane_before_its_contribution() -> None:
    """Pickup precedes session start, which is what makes the binding a fact.

    ADR-0032's whole claim is that the runner decides *before* the agent
    speaks. A ``wrapper.contribution.start`` with no ``wrapper.pickup.bound``
    ahead of it would be a contribution whose issue nothing chose.
    """
    for case in _EVENT_SCHEMA["rolling_stream_cases"]:
        bound: set[int | str] = set()
        for event in case["events"]:
            if event["type"] == "wrapper.pickup.bound":
                bound.add(event["issue"])
            elif event["type"] == "wrapper.contribution.start":
                assert event["issue"] in bound, (case["id"], event["issue"])


#: Exported strings that are deliberately not event types. The redaction
#: placeholder is a scrubber output, the **Calibration** prefix (#371) names
#: the *family* a consumer filters by rather than any record something emits,
#: and the degrade reason (#414) is one member of a closed payload vocabulary.
_NOT_EVENT_TYPES = frozenset(
    {
        "REDACTED_SECRET",
        "CALIBRATION_EVENT_PREFIX",
        "PARALLEL_DEGRADE_SOURCE_NOT_ROLLING",
        # A **Wind-down** payload value, not a type literal: the one ``cause``
        # the cancel rung admits. Pinned instead by
        # ``test_wind_down_vocabulary_has_one_declaration``.
        "WIND_DOWN_CANCEL_CAUSE",
        # The two ``routing_reuse`` spellings (#565). Payload values of
        # ``wrapper.routing.resolved``, exported from ``events`` so the writer,
        # the CLI readback and the reuse projection cannot drift apart. Pinned
        # instead by the ``reuse`` clause of that type's payload contract.
        "ROUTE_ELECTED",
        "ROUTE_REVALIDATED",
        # The four ``state`` spellings of ``wrapper.routing.prepared`` (#566),
        # exported from ``events`` for the same reason and pinned instead by
        # that type's ``state_values``, below.
        "ROUTE_PREPARATION_PROPOSED",
        "ROUTE_PREPARATION_STATIC",
        "ROUTE_PREPARATION_REUSABLE",
        "ROUTE_PREPARATION_UNAVAILABLE",
    }
)


def test_the_preparation_state_vocabulary_has_one_declaration() -> None:
    """The four preparation spellings are the fixture's, exactly (#566).

    They are payload values rather than event types, so the literal pin below
    cannot reach them — and a Python rename that left the fixture behind would
    leave a native port replaying a state it has never heard of. This is the
    declaration that closes that gap, exactly as the ``reuse`` clause does for
    ``routing_reuse``.
    """
    declared = (
        events_module.ROUTE_PREPARATION_PROPOSED,
        events_module.ROUTE_PREPARATION_STATIC,
        events_module.ROUTE_PREPARATION_REUSABLE,
        events_module.ROUTE_PREPARATION_UNAVAILABLE,
    )
    contract = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_ROUTING_PREPARED
    ]

    assert list(declared) == contract["state_values"]
    assert [outcome.value for outcome in route_preparation.PreparationOutcome] == (
        contract["state_values"]
    )


def test_event_type_fixture_pins_every_exported_literal() -> None:
    actual = {
        name: value
        for name in events_module.__all__
        if name not in _NOT_EVENT_TYPES
        and isinstance(value := getattr(events_module, name), str)
    }
    assert actual == (_EVENT_SCHEMA["event_types"] | _EVENT_SCHEMA["python_event_types"])


def test_wrapper_dashboard_fault_is_retired_and_unreusable() -> None:
    """A Dashboard fault is not a Run event, and its name is never reused (#459).

    The negative pin is the fixture, not the absence of a constant. A port that
    grows a new ``wrapper.dashboard.fault`` — or exit code 3, which used to mean
    "continued past a Dashboard fault" — has to delete the pin first, which is
    the review the retirement exists to force. Conformance then asserts that
    none of the three Orchestrators emit the pinned literal.
    """
    pin = _EVENT_SCHEMA["retired_event_types"]["WRAPPER_DASHBOARD_FAULT"]
    literal = "wrapper.dashboard.fault"
    retired_exit = 3

    assert pin == {
        "literal": literal,
        "exit_code": retired_exit,
        "reason": (
            "The Run outlives its Dashboard (#459, ADR-0058). A client fault "
            "is not a Run event. Neither this literal nor exit code 3 may be reused."
        ),
    }
    assert literal not in _EVENT_SCHEMA["event_types"].values()
    assert "WRAPPER_DASHBOARD_FAULT" not in events_module.__all__
    assert all(case["exit_code"] != retired_exit for case in _EXIT_CODES["cases"])
    assert _EXIT_CODES["retired"] == [
        {
            "id": "dashboard-fault-exit-is-retired",
            "reason": "dashboard_fault",
            "exit_code": retired_exit,
            "event": literal,
        }
    ]
    from git_loopy.wrapper import exit_code_for

    for case in _EXIT_CODES["cases"]:
        assert exit_code_for(case["reason"]) != retired_exit

    repo = CONFORMANCE_DIR.parent
    vocabularies = (
        repo / "python" / "git_loopy" / "events.py",
        repo / "shell" / "lib" / "events.sh",
        repo / "powershell" / "GitLoopy.Events.psm1",
    )
    for path in vocabularies:
        text = path.read_text(encoding="utf-8")
        assert literal not in text, f"{path} still emits the retired Dashboard fault"
    tui = repo / "tui" / "src"
    for path in tui.rglob("*.rs"):
        assert literal not in path.read_text(encoding="utf-8"), (
            f"{path} still names the retired Dashboard fault"
        )


def test_wrapper_pipeline_quiescent_is_retired_and_unreusable() -> None:
    """ADR-0065 retired it; the parity tests alone would pass a coordinated re-add."""
    assert "WRAPPER_PIPELINE_QUIESCENT" not in events_module.__all__
    assert "wrapper.pipeline.quiescent" not in _EVENT_SCHEMA["event_types"].values()


def test_event_schema_version_is_independent_of_wrapper_contract() -> None:
    """Two axes, and the literals are what keep them from being read as one.

    ``contract_version`` moved to 1.21 with the **Routing resolution** riding on
    ``wrapper.pickup.bound`` (§14, #407), and to 1.19 before it with the two
    SDK-mapped failure literals — a pair the harness has always emitted and the
    family has always dropped — reserved within compatibility schema 1 exactly
    as the **Calibration records** were at 1.16 and the rolling-dispatch family
    before them.

    ``contract_version`` moved again to 1.22 with the **Escalation rung** (§14,
    #408) — an obligation about *which pair a Pickup resolves*, adding no Event,
    no literal and no payload field, which is the cleanest demonstration that
    the two axes are independent in both directions. 1.23 is the same shape
    again: §14.2 gained the four producer obligations on a **Task-type
    classifier** that runs at **Pickup** (#409, ADR-0029), and the label it
    writes reaches routing as a label — indistinguishable on the wire from the
    one a human wrote, which is precisely why no Event had to change.

    ``event_schema_version`` deliberately did not move at any of them, and 1.21
    is the one that sharpens *why*. Up to 1.19 nothing touched an existing
    record at all, so the easy formulation held: an unmodelled type is the
    additive extension every reader already tolerates. 1.21 does touch one — an
    existing record gains seven optional payload fields — and it still does not
    move it, because what breaks a pinned consumer is a field that **changes**,
    not one that **appears**. §12 already requires an unknown payload field to
    be ignored, no existing key changed name, type or meaning, and every added
    one is optional-when-present. A consumer pinned to 1.1 therefore reads a
    1.21 stream exactly as it read a 1.19 one — and a 1.22 or 1.23 one, which
    add nothing to the wire at all, identically again.

    1.24 is 1.21's shape a second time and settles that it was a rule rather
    than one indulgence: §14 gained the **Run readback** (#410), so ten
    optional fields appear on ``wrapper.run.start`` — the record every port
    already emits and every consumer already parses. No existing key changed,
    the Rust ``RunStart`` is not ``deny_unknown_fields``, and a port that
    routes nothing emits the record byte-identically, so a 1.1 consumer is
    again unaffected.

    1.25 is the *third* shape, and the first since 1.19 to add a **required**
    key: ``insight_capabilities.routing`` (#411), which every port must declare
    because the two records above are optional-when-present and silence is the
    one thing a **Dashboard** cannot read on its own. It still leaves
    ``event_schema_version`` where it is — a key that appears on an object whose
    contract has always been "at least these keys" changes nothing an existing
    consumer reads, and a consumer that has never heard of ``routing`` ignores
    it exactly as §12 already requires.

    2.0 removes the four ``wrapper.continuation.*`` literals with the feature
    that reserved them (ADR-0046). They were additive and unmodelled, and a
    consumer pinned to 1.1 already had to skip unknown types, so dropping them
    does not move the wire axis even though the obligation axis takes a major
    bump.

    2.3 is the first bump where **both** axes move, and for unrelated reasons.
    §10.1 gains the two-stage operator **Stop** and its own terminal reason,
    which is an obligation; independently the wind-down adds the
    ``wrapper.stop.requested`` type and widens ``wrapper.contribution.end``'s
    ``reason`` and ``strike_reaction`` enums, and *that* is what moves
    ``event_schema_version`` to 1.2 — a consumer switching on the old reason
    set meets a value it has never seen, which is the one thing an additive
    type never does.
    2.4 adds the remaining Wind-down causes and the Strike-only lift Event. Both
    literals ride the existing 1.2 step because that step already made the
    Stop-event family a schema-visible change.

    2.8 adds the **Route policy** to the Run readback (§14.3). Purely additive
    on an already-optional section, so the wire axis stays at 1.2: a consumer
    pinned to it reads every field it knew and skips one it does not.

    2.9 adds Route publication and Routing preparation (§14.5/§14.6).
    Their Event vocabulary advances the fixture's provenance stamp, not its
    wire compatibility: unknown Event types remain additive extensions.

    2.10 adds the optional ``effort_configurable`` Pickup fact and the
    dimensional Route-label delivery (§14.3/§14.5). Both are additive payload
    fields on known Events, so they too leave the wire axis at 1.2.

    2.11 declares the optional ``issue_source`` on ``wrapper.run.start``
    (§12), which the Unbound-Run notice reads (#642). Python already emitted
    it; the declaration is what lets a consumer rely on it, and it is again an
    additive payload field that leaves the wire axis at 1.2.

    2.12 adds ``refusals`` to Rolling ``wrapper.run.end`` (§12, #643).
    Consumers that do not read the optional field continue unchanged, so
    wire compatibility remains 1.2.

    2.14 retires ``wrapper.pipeline.quiescent`` (ADR-0065). Nothing read it,
    so, as with ADR-0046's removal, the wire axis stays at 1.2.

    2.15 makes a ``contribution_events: true`` declaration an obligation proved
    by emitted behaviour (ADR-0065). No record changes shape, so the wire axis
    stays at 1.2.

    2.16 gives ``wrapper.contribution.work_finished`` its producer (#681), the
    first of ADR-0065's new producers, and *that* moves the wire axis to 1.3:
    a Parallel issue's Active time now ends at the Lane-work boundary rather
    than at ``wrapper.contribution.end``, so a consumer pinned to 1.2 that
    times a contribution from start to end reads a different number than the
    stream means.

    2.18 states the parking and admission emission rules (#682). The payloads
    were already identity-only, so the wire axis stays at 1.3. Neither fixture
    carried 2.17.

    2.19 states Integration start and branch drift (#684). The payloads were
    already declared, so the wire axis stays at 1.3.

    2.20 states Recovery attempts (#685): one ``recovery_started`` before each
    Agent session, ``attempt`` from 1 to immutable ``max_attempts`` K = 3.
    The payload was already declared, so the wire axis stays at 1.3.

    2.21 states the refill turn (#686): one ``refill_turn`` when the turn a
    serial Iteration earns is spent, including a zero-reservation turn.
    The payload was already declared, so the wire axis stays at 1.3.

    2.22 charges each Strike to its issue (ADR-0070), and that moves the wire
    axis to 1.4: ``wrapper.strike``'s ``strikes`` is now the named issue's
    count rather than the Run's, so a 1.3 consumer that reads it as a
    Run-wide ceiling shows a different number than the stream means.

    2.23 makes upstream durability part of Integration publication (#418).
    The additive push-failure record advances the fixture revision to 1.5;
    compatibility schema stays 1 and historical streams retain their meaning.

    2.24 makes Subagent lifecycle observable through the required distribution
    capability and pins the Run-wide Activity total. The three newly produced
    lifecycle types advance the Event fixture revision to 1.6; compatibility
    schema stays 1.

    2.29 adds the Python-only ``non_execution_task_type`` Pool-exclusion reason.
    The closed reason vocabulary advances the Event fixture revision to 1.8;
    compatibility schema stays 1 and dormant producers keep their baseline.
    2.30 selects execution profiles and narrows Skill exposure; 2.31 enforces
    Reviewer read-only access. Permission
    reasons remain open strings, so Event revision 1.8 and schema 1 stay intact.

    2.32 discloses the **Host yield policy** the Run applied (#817). The additive
    ``host_yield`` sibling on ``wrapper.run.start`` advances the Event fixture
    revision to 1.9; compatibility schema stays 1, no envelope key or Event-type
    literal is added, and a trace without the disclosure stays readable as
    ``unknown``.

    2.34 adds the Run-scoped Sandbox Event, moving the fixture to 1.10 while
    retaining envelope compatibility 1 and historical silence as unknown.

    2.37 widens Python's Membership emission cadence without changing the
    existing Event identity, payload, or either schema revision.

    2.40 adds the Python-only ``wrapper.account.state`` Event (§19.1, #676),
    moving the fixture to 1.11 with compatibility schema 1 unchanged.
    """
    assert _EVENT_SCHEMA["schema_version"] == events_module.EVENT_SCHEMA_VERSION
    assert _EVENT_SCHEMA["event_schema_version"] == "1.12"
    assert _EVENT_SCHEMA["contract_version"] == "2.44"
    assert _EVENT_SCHEMA["payload_contracts"]["wrapper.run.end"]["refusals_optional"] == [
        "refusals",
    ]
    assert _EVENT_SCHEMA["payload_contracts"]["wrapper.run.end"]["refusals_entry_keys"] == [
        "issue",
        "reason",
    ]


def test_the_production_run_end_projects_the_pinned_refusal_entry() -> None:
    """``refusals`` is the optional field; each entry requires both keys.

    Driven through the composer the Rolling terminal decision appends, the
    same way the Run-start readback is projected, so a renamed key fails here
    rather than in a notice that silently skips the entry.
    """
    contract = _EVENT_SCHEMA["payload_contracts"]["wrapper.run.end"]
    entry = loop_module.run_end_refusal(42, "blocked_by_open_dependency: x/y#7")

    assert contract["refusals_optional"] == ["refusals"]
    assert list(entry) == contract["refusals_entry_keys"]


def test_event_fixture_pins_the_calibration_record_contract() -> None:
    """A **Calibration** is not a **Run**, pinned as data every port reads.

    The rule that matters is ``run_id: null``. A Trial's records written under a
    Run's identity are folded into that Run's Cost by any consumer summing the
    stream, and give a **Dashboard** a phantom Run to render — so the fixture
    states the null rather than leaving it to each port's reading of §12.
    """
    identity = _EVENT_SCHEMA["calibration_identity"]

    assert identity["keys"] == list(events_module.CALIBRATION_IDENTITY_KEYS)
    assert identity["type_prefix"] == events_module.CALIBRATION_EVENT_PREFIX
    assert identity["run_id"] is None
    assert identity["iter"] is None
    assert set(identity["lifecycle_types"]) == set(
        events_module.CALIBRATION_SCOPED_EVENT_TYPES
    )
    assert {
        "subagent.started",
        "subagent.completed",
        "subagent.failed",
    }.issubset(identity["stamped_types"])
    assert {
        "wrapper.iteration.start",
        "wrapper.iteration.end",
        "wrapper.strike",
    }.issubset(identity["forbidden_types"])

    contracts = _EVENT_SCHEMA["payload_contracts"]
    for literal in identity["lifecycle_types"]:
        required = contracts[literal]["required"]
        assert set(events_module.CALIBRATION_IDENTITY_KEYS).issubset(required), literal
    assert "credits" in contracts[events_module.CALIBRATION_TRIAL_END]["required"]


def test_event_fixture_pins_dashboard_insight_contract() -> None:
    capabilities = _EVENT_SCHEMA["insight_capabilities"]
    assert capabilities["names"] == list(events_module.INSIGHT_CAPABILITY_NAMES)
    assert set(capabilities["orchestrators"]) == {"python", "shell", "powershell"}
    for manifest in capabilities["orchestrators"].values():
        assert set(manifest) == set(events_module.INSIGHT_CAPABILITY_NAMES)
        assert all(isinstance(value, bool) for value in manifest.values())
    assert (
        capabilities["orchestrators"]["python"]
        == events_module.PYTHON_INSIGHT_CAPABILITIES
    )

    scoped_elsewhere = (
        set(_EVENT_SCHEMA["contribution_identity"]["lifecycle_types"])
        | set(_EVENT_SCHEMA["contribution_identity"]["scheduler_scoped_types"])
        | set(_EVENT_SCHEMA["run_control_types"])
        | {"wrapper.release.advanced"}
        | {"wrapper.sandbox.resolved"}
        | {"wrapper.account.state"}
        # Calibration lifecycle records are no **Run**'s Insight (#371): they
        # carry no ``run_id``, and nothing a Calibration buys is delivered work.
        | set(_EVENT_SCHEMA["calibration_identity"]["lifecycle_types"])
    )
    insight_contracts = {
        name: contract
        for name, contract in _EVENT_SCHEMA["payload_contracts"].items()
        if name not in scoped_elsewhere
    }
    assert insight_contracts == {
        "wrapper.run.start": {
            "required": [
                "release_version",
                "schema_version",
                "insight_capabilities",
                "parallel_capabilities",
            ],
            "execution_host_optional": [
                "placement",
                "isolation_grade",
                "capacity",
                "starting_lane_limit",
            ],
            "run_start_disclosures_optional": [
                "host_metering",
                "host_yield",
                "ci_trigger_identity",
            ],
            # #642: the Unbound-Run notice words an empty or refused Pool by
            # the source it came from.
            "source_optional": ["issue_source"],
            "source_note": (
                "Optional-when-present. issue_source names where the Run's Pool"
                " comes from (github or prds), so a consumer can say what an "
                "empty or refused Pool means without guessing: only the github "
                "source's candidates carry the ready-for-agent label. A "
                "consumer MUST read its absence as an undeclared source and "
                "claim no label."
            ),
            # #410: the **Run readback**. Optional beside `required`, never in
            # it: a port that routes nothing has no Config to read back, and
            # obliging it to publish one would make it fabricate a table.
            "readback_optional": [
                "model",
                "effort",
                "context_tier",
                "escalation_rung",
                "routes",
                "unconfigured_task_type_keys",
                "routing_suppressed",
                "harness_version",
                "roster_cli_version",
                "roster_diverged",
                # ADR-0057: under either selected **Route policy**
                # every pair above is published ungated, which a reader cannot
                # tell from a set of pairs that passed the gate unless the
                # policy that ungated them travels beside them.
                "route_policy",
            ],
            "readback_pair_keys": [
                "model",
                "effort",
                "configured_effort",
                "gate_warnings",
            ],
            "readback_route_keys": [
                "key",
                "model",
                "effort",
                "configured_effort",
                "gate_warnings",
            ],
            "readback_note": (
                "Contract 1.24. The Run readback section 14 obliges of an "
                "Orchestrator that routes, published on the Run's own start "
                "record rather than on an Event of its own. Every field is "
                "optional-when-present: a port that routes nothing emits Run "
                "start exactly as before and stays conforming, and a consumer "
                "reads their absence as 'this Runner does not route'. The "
                "PRODUCER is unconditional -- a Run that configured nothing "
                "publishes the readback describing exactly that, because the "
                "Run that puzzles an operator is the one where nothing they "
                "wrote appeared to take effect."
            ),
            "readback_keys_not_a_count": (
                "routes carries the keys THEMSELVES, never a count of them. "
                "No validator for the [routing] table can exist -- its keys "
                "are the operator's vocabulary and its pairs are the "
                "vendor's -- so reading back what the kit parsed is the only "
                "validation available anywhere, and a count reveals neither a "
                "misspelling nor a half-filled table. "
                "unconfigured_task_type_keys is the other half: the taxonomy "
                "members no entry names. Under unsuppressed `dynamic` they await "
                "Dynamic Pickup, not the Default pair; an explicit run-wide "
                "model/effort override remains authoritative. Under `unselected` "
                "or `static` they use the Default pair."
            ),
            "readback_two_efforts": (
                "Under `unselected`, effort is the GATED effort -- what would actually be sent -- "
                "and configured_effort is what Config supplied. Both travel "
                "because a readback carrying only the gated value reports the "
                "outcome and loses the request, and the request is the half "
                "an operator can correct. gate_warnings is the legacy verdict, drawn "
                "from the same vocabulary wrapper.pickup.bound's "
                "gate_warnings carries, including for the escalation rung. "
                "Under `static` or `dynamic`, retained Static routes and explicit "
                "escalation are echoed unchanged; live preflight and Pickup "
                "validate them instead of the offline roster."
            ),
            "readback_route_policy": (
                "Contract 2.8. route_policy names the Route policy this Run "
                "selected (ADR-0057): `unselected` -- the default, preserving "
                "historical behaviour -- `static`, or opt-in `dynamic`. It "
                "travels because under either selected policy the hardcoded "
                "roster is not the authority and every configured pair above is published "
                "UNGATED, which is otherwise indistinguishable from a set of "
                "pairs that merely passed the gate. A consumer MUST NOT read "
                "an empty gate_warnings under `static` or `dynamic` as `the roster approved "
                "this`; it means the roster was not asked. An absent fixed "
                "escalation rung under `dynamic` does not forbid permitted "
                "outcome-aware reselection. A consumer MUST NOT treat an "
                "unrecognised policy name as `unselected`: a Runner "
                "that names a policy this consumer does not know is describing "
                "a Run whose routing it cannot explain."
            ),
            "readback_roster_divergence": (
                "roster_diverged is THREE-valued: true, false, or null for an "
                "unreadable harness_version. Reasoning-effort capability is a "
                "table hardcoded in the Copilot CLI's own bundle, so the "
                "roster is a function of CLI version (ADR-0019) and a Run "
                "gating against one version while spawning another has been "
                "checking its pairs against a description of some other "
                "binary. null is 'nobody knows' and a consumer MUST NOT read "
                "it as agreement."
            ),
        },
        "wrapper.issue.activated": {
            "required_when_present": ["issue", "activated_at", "binding_source"],
        },
        "wrapper.strike": {
            "required_when_present": ["strikes", "max_strikes", "outcome"],
            "optional": ["issue", "ending"],
            "outcome_values": ["warn", "skip", "abort"],
            "ending_values": [
                "no_progress",
                "timeout",
                "crash",
                "no_more_tasks",
                "content_filtered",
            ],
            "strikes": _EVENT_SCHEMA["payload_contracts"]["wrapper.strike"]["strikes"],
            "emitted": _EVENT_SCHEMA["payload_contracts"]["wrapper.strike"]["emitted"],
        },
        "agent.output": {
            "required_when_present": ["text", "kind"],
            "kind_values": ["unclassified"],
        },
        "subagent.started": {
            "required_when_present": [
                "tool_call_id",
                "agent_name",
                "agent_display_name",
                "model",
            ],
            "nullable": ["model"],
        },
        "subagent.completed": {
            "required_when_present": [
                "tool_call_id",
                "agent_name",
                "agent_display_name",
                "model",
            ],
            "nullable": ["model"],
            "optional": ["duration_seconds", "total_tokens", "total_tool_calls"],
        },
        "subagent.failed": {
            "required_when_present": [
                "tool_call_id",
                "agent_name",
                "agent_display_name",
                "model",
                "error",
            ],
            "nullable": ["model"],
            "optional": ["duration_seconds", "total_tokens", "total_tool_calls"],
        },
        "usage.tokens": {
            "optional": ["initiator", "parent_tool_call_id"],
            "attribution_note": (
                "These handles preserve the harness's usage provenance for future "
                "Subagent attribution; they never add the Subagent lifecycle's "
                "self-reported totals to Consumption."
            ),
        },
        "usage.context_window": {
            "required_when_present": [
                "current_tokens",
                "token_limit",
                "effective_target_tokens",
                "effective_ceiling_tokens",
            ],
        },
        "wrapper.iteration.end": {
            "required_when_present": [
                "outcome",
                "duration_seconds",
                "summary",
                "issues",
            ],
            "summary_required": [
                "model",
                "tokens_in",
                "tokens_out",
                "observed_tokens",
                "tool_count",
                "skill_call_count",
                "skills_consulted",
                "commits",
                "auto_closures",
                "pr_advances",
                "strikes",
                "peak_context_window",
            ],
            "strikes_note": _EVENT_SCHEMA["payload_contracts"]["wrapper.iteration.end"][
                "strikes_note"
            ],
            "issue_required": [
                "issue",
                "status",
                "first_started_at",
                "closed_at",
                "issue_elapsed_seconds",
                "active_seconds",
                "cumulative_active_seconds",
                "consumption",
                "peak_context_window",
            ],
            "consumption_required": ["model", "tokens_in", "tokens_out"],
            "issue_optional": ["ending"],
            "ending_values": [outcome.value for outcome in SessionOutcome],
            "ending_note": _EVENT_SCHEMA["payload_contracts"]["wrapper.iteration.end"][
                "ending_note"
            ],
            # #329: the harness's reported billing, declared optional rather
            # than required. An Orchestrator that cannot observe it omits the
            # keys or reports them null; making them required would oblige the
            # shell and PowerShell ports to fabricate a figure neither can see.
            "summary_optional": [
                "credits",
                "premium_requests",
                "cache_read",
                "cache_write",
            ],
            "consumption_optional": [
                "credits",
                "premium_requests",
                "cache_read",
                "cache_write",
            ],
            "billing": (
                "The harness's reported billing, added additively. An "
                "Orchestrator that observes it reports it; one that cannot "
                "omits the keys entirely or reports them null. Null is "
                "unknown, never a zero that would read as free work, and "
                "never an estimate recomputed from tokens. cache_read and "
                "cache_write are components of tokens_in, not figures beside "
                "it: summing them into a token total double-counts."
            ),
            # #330: the list-price estimate is deleted, so no producer derives
            # cost_usd any more. Retired rather than repurposed — a consumer
            # must never read Credits out of a dollar-named key — and still
            # accepted, because a port that has not yet dropped it is emitting
            # a null it can honestly report.
            "retired": ["cost_usd"],
            "retirement": (
                "cost_usd was the list-price estimate, computed by git-loopy "
                "from a price table it hand-maintained. The table is deleted "
                "(#330) and Cost is the AI Credits the harness reported "
                "billing (ADR-0026), so no producer derives the field any "
                "more. It is retired rather than repurposed: a consumer must "
                "never read Credits out of a key whose name says dollars. "
                "Still accepted, not forbidden, because a port that has not "
                "yet dropped it is emitting a null it can honestly report; a "
                "consumer must ignore it."
            ),
        },
        "wrapper.skill_policy.resolved": {
            "required_when_present": [
                "base_scope",
                "enabled",
                "fallback",
                "legacy_denied",
                "migration_warning",
                "required",
                "source_kinds",
            ],
            "base_scope_values": ["project", "global", "minimal"],
            "fallback_values": ["minimal", "migration", None],
            "sorted_projections": [
                "enabled",
                "legacy_denied",
                "required",
                "source_kinds",
            ],
            "redacted": (
                "Skill identity is the canonical name: no absolute path, home "
                "directory, exposure directory, or Skill content may appear."
            ),
        },
        # #643: the candidates a Rolling terminal decision refused, which the
        # Unbound-Run notice reads as the Pool. Optional, so the wire stays 1.2.
        "wrapper.run.end": {
            "account_optional": ["account_error", "account_cause"],
            "account_note": "Python account_failure exits 1. Original Session error identity and stopping cause accompany it. operator_stop stays primary when deliberate, while these fields retain the observed account evidence.",
            "refusals_optional": ["refusals"],
            "refusals_entry_keys": ["issue", "reason"],
            "refusals_note": (
                "Contract 2.12, #643. Rolling Pool-cache all_blocked and "
                "all_skipped endings carry one refusal per surviving candidate, "
                "in selection order, with the wrapper.pickup.skipped reason "
                "vocabulary; no other ending carries it. It is not a Pool "
                "collection. A consumer ignores malformed entries without "
                "losing outcome, and an absent field preserves the old notice. "
                "Event schema compatibility stays 1.2."
            ),
        },
    }
    assert _EVENT_SCHEMA["value_semantics"] == {
        "unknown": None,
        "observed_none": {"counter": 0, "collection": []},
        "timestamp_format": "RFC3339 UTC with trailing Z",
        "duration_source": "monotonic clock",
        "duration_unit": "seconds",
    }


def test_event_fixture_pins_rolling_contribution_contract() -> None:
    """Rolling dispatch's identity rules are pinned as *relationships* the
    fixture cannot self-check: the shared constructor, the fixture, and the
    written contract must name the same triple, the same lifecycle set, and
    the same terminal dispositions."""
    identity = _EVENT_SCHEMA["contribution_identity"]
    assert tuple(identity["keys"]) == events_module.CONTRIBUTION_IDENTITY_KEYS
    assert identity["iter"] is None
    assert set(identity["lifecycle_types"]) == (
        events_module.CONTRIBUTION_SCOPED_EVENT_TYPES
    )

    literals = set((_EVENT_SCHEMA["event_types"] | _EVENT_SCHEMA["python_event_types"]).values())
    grouped = (
        identity["lifecycle_types"]
        + identity["stamped_types"]
        + identity["scheduler_scoped_types"]
        + _EVENT_SCHEMA["run_control_types"]
        + identity["forbidden_types"]
    )
    assert len(grouped) == len(set(grouped)), "an event type is in two scopes"
    assert set(grouped) <= literals

    # Every contribution-scoped lifecycle type requires the whole triple, and
    # no scheduler-scoped rolling event pretends to carry one.
    contracts = _EVENT_SCHEMA["payload_contracts"]
    for type_name in identity["lifecycle_types"]:
        required = contracts[type_name]["required_when_present"]
        assert required[: len(identity["keys"])] == identity["keys"], type_name
    for type_name in identity["scheduler_scoped_types"]:
        required = contracts[type_name]["required_when_present"]
        assert "contribution_id" not in required, type_name
        assert "lane_id" not in required, type_name

    end = contracts["wrapper.contribution.end"]
    assert tuple(end["reason_values"]) == events_module.CONTRIBUTION_TERMINAL_REASONS
    assert end["strike_reaction_values"] == [
        rolling_scheduler_module.STRIKE_RESET,
        rolling_scheduler_module.STRIKE_ADD,
        rolling_scheduler_module.STRIKE_NONE,
    ]
    assert "strike_reaction" in end["summary_required"]


def test_event_fixture_pins_the_strike_vocabulary_to_the_runner() -> None:
    """ADR-0070: a Strike names the issue it was charged to and why.

    The fixture's two closed sets are pinned as relationships against the
    production declarations, so the Runner cannot grow a Strike outcome or a
    Session ending a Dashboard has never heard of. ``abort`` is in the set
    only for the Orchestrators that still count Strikes Run-wide; the Python
    Runner's Strike never stops its Run.
    """
    contract = _EVENT_SCHEMA["payload_contracts"]["wrapper.strike"]
    assert tuple(contract["outcome_values"]) == events_module.STRIKE_OUTCOMES
    assert contract["ending_values"] == [outcome.value for outcome in SessionOutcome]
    assert set(contract["optional"]).isdisjoint(contract["required_when_present"])
    assert events_module.STRIKE_OUTCOME_ABORT in events_module.STRIKE_OUTCOMES
    assert "STRIKE_OUTCOME_ABORT" not in Path(loop_module.__file__).read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize(
    "case",
    _EVENT_SCHEMA["consumer_compatibility_cases"],
    ids=lambda case: case["id"],
)
def test_an_ending_is_additive_for_a_consumer_that_ignores_it(case) -> None:
    serialization_cases = {row["id"]: row for row in _EVENT_SCHEMA["serialization_cases"]}
    for case_id in case["serialization_case_ids"]:
        event = json.loads(serialization_cases[case_id]["jsonl"])
        legacy = json.loads(serialization_cases[case_id]["jsonl"])
        for field in case["ignored_wire_fields"]:
            if field == "issues[].ending":
                for row in legacy["issues"]:
                    row.pop("ending")
            else:
                legacy.pop(field)
        projections = []
        summaries = []
        for record in (event, legacy):
            state = LiveRunState(
                run_id=record["run_id"], model="work-model", reasoning_effort="high",
                monotonic=lambda: 5.0,
                wall_clock=lambda: datetime(2026, 5, 16, 0, 0, 5, tzinfo=timezone.utc),
            )
            state.render(record)
            summary = RunSummary(denomination=BilledCreditsDenomination())
            if record["type"] == "wrapper.contribution.end":
                summaries.append(summary.on_contribution_end(record))
            else:
                summaries.append(summary.on_iteration_end(record))
            projection = project_run_view(state, summary, issue=42)
            for row in projection["dashboard"]["queue"]["rows"]:
                for field in case["ignored_queue_fields"]:
                    row.pop(field, None)
            # The same ignored outcome fact now reaches each attempt's account.
            for row in projection["drill_in"]["iteration_breakdown"]["rows"]:
                row.pop("ending", None)
            projections.append(projection)
        assert projections[0] == projections[1], case_id
        assert summaries[0] == summaries[1], case_id


def test_event_fixture_pins_the_parallel_serial_fallback_contract() -> None:
    """#304: the fallback report's reason vocabulary is one closed set.

    The runner derives the reason, the fixture pins it, and the operator's
    output is rendered from it — so a reason the fixture has never heard of
    would render as an unexplained fallback in every Orchestrator that replays
    the log. Pinned as a *relationship* against the production constant, the
    way the contribution dispositions are: two data files agreeing with each
    other proves nothing.
    """
    contract = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_PARALLEL_SERIAL_FALLBACK
    ]
    assert contract["required_when_present"] == [
        "eligible",
        "unavailable",
        "worked",
        "reason",
        "lane_cap",
    ]
    assert tuple(contract["reason_values"]) == (
        rolling_scheduler_module.SERIAL_FALLBACK_REASONS
    )
    # Run-scoped, like wrapper.pool.excluded: it names work that never became a
    # Lane contribution, so it carries no contribution identity.
    assert events_module.WRAPPER_PARALLEL_SERIAL_FALLBACK in (
        _EVENT_SCHEMA["contribution_identity"]["scheduler_scoped_types"]
    )
    assert events_module.WRAPPER_PARALLEL_SERIAL_FALLBACK not in (
        events_module.CONTRIBUTION_SCOPED_EVENT_TYPES
    )


def test_event_fixture_pins_the_serial_latch_contract() -> None:
    """#356: the latch report's reason vocabulary is one closed set too.

    Same discipline as the fallback report, and for the same reason: the
    operator's line is rendered from ``reason``, so a value the fixture never
    heard of renders as an unexplained stop in every Orchestrator that replays
    the log. Pinned as a relationship against the production constant that
    :meth:`RollingScheduler.request_serial` itself enforces, so the fixture
    cannot drift from the only code that can create a latch.
    """
    contract = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_SERIAL_REQUESTED
    ]
    assert contract["required_when_present"] == [
        "issue",
        "reason",
        "serial_required",
        "refill_stopped",
    ]
    assert tuple(contract["reason_values"]) == (
        rolling_scheduler_module.SERIAL_LATCH_REASONS
    )
    # A count nobody took is unknown, never zero (ADR-0026's rule for an
    # unobserved quantity): the driver's Pool peek is the only thing that can
    # count the serial half, and an Integration fallback latch never ran one.
    assert "serial_required" in contract["nullable"]
    assert events_module.WRAPPER_SERIAL_REQUESTED in (
        _EVENT_SCHEMA["contribution_identity"]["scheduler_scoped_types"]
    )
    assert events_module.WRAPPER_SERIAL_REQUESTED not in (
        events_module.CONTRIBUTION_SCOPED_EVENT_TYPES
    )


def test_event_fixture_pins_the_unread_pin_contract() -> None:
    contract = _EVENT_SCHEMA["payload_contracts"][events_module.WRAPPER_PIN_UNREAD]
    assert contract["required_when_present"] == [
        "issue", "state", "read", "reason", "first_unread_at",
    ]
    assert contract["state_values"] == ["holding", "lapsed", "ended"]
    assert contract["read_values"] == [
        "tracker", "readiness", "lease", "route_evidence", "route_capabilities",
        "route_selector", "base_revision", "worktree",
    ]
    assert contract["outcome_on_ended_only"] == ["bound", "spent", "stopped"]
    assert events_module.WRAPPER_PIN_UNREAD not in events_module.CONTRIBUTION_SCOPED_EVENT_TYPES
    for case in _EVENT_SCHEMA["serialization_cases"]:
        event = case["event"]
        if event["type"] != events_module.WRAPPER_PIN_UNREAD:
            continue
        assert set(contract["required_when_present"]) <= event.keys()
        assert event["iter"] is None
        assert not {"lane_id", "contribution_id"} & event.keys()
        assert ("outcome" in event) == (event["state"] == "ended")


def test_event_fixture_pins_the_parallel_degrade_contract() -> None:
    """#414: the third closed reason vocabulary on this axis, pinned the same way.

    A **Parallel mode** Run whose **issue source** can never offer **Lane**
    work degrades entirely to the serial path, and the degrade is right — the
    fallback works the same issues to the same outcome and strands nothing. The
    report is what was missing, so what the fixture has to pin is that the
    report cannot become unreadable: the operator's line is rendered from
    ``reason``, and a value nothing has heard of renders as an unexplained
    degrade in every Orchestrator that replays the log.

    Run-scoped for a sharper reason than its two siblings: those name work that
    never became a **Lane contribution**, while this one names a Run in which
    nothing could ever have been a candidate for one, so it carries no issue
    either.
    """
    contract = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_PARALLEL_DEGRADED
    ]
    assert contract["required_when_present"] == ["reason", "lane_cap", "issue_source"]
    assert tuple(contract["reason_values"]) == events_module.PARALLEL_DEGRADE_REASONS
    assert events_module.WRAPPER_PARALLEL_DEGRADED in (
        _EVENT_SCHEMA["contribution_identity"]["scheduler_scoped_types"]
    )
    assert events_module.WRAPPER_PARALLEL_DEGRADED not in (
        events_module.CONTRIBUTION_SCOPED_EVENT_TYPES
    )
    # Neither of the two records it sits between: a **Serial fallback** is one
    # Iteration of a Lane-capable Run and recurs, and a **refusal** never
    # reaches a Run at all.
    assert "issue" not in contract["required_when_present"]
    fallback = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_PARALLEL_SERIAL_FALLBACK
    ]
    assert not set(contract["reason_values"]) & set(fallback["reason_values"])


def _parallel_capability_producers() -> dict[str, bool]:
    """Which rolling capabilities this distribution *actually* has a producer for.

    Read from the package source rather than declared, so the manifest cannot
    stay optimistic after a producer is removed or stay stale after one lands.
    ``contribution_events`` is deliberately absent: a source grep is a mention,
    not a claim (ADR-0049), so that declaration is proved by what faked Parallel
    Runs emit in ``test_contribution_events_gate.py`` (ADR-0065).
    """
    package = Path(events_module.__file__).parent
    sources = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(package.rglob("*.py"))
        if path.name != "events.py"
    )
    return {
        "parallel_mode": (package / "rolling_scheduler.py").exists(),
        "rolling_dispatch": "RollingScheduler" in sources,
        "integration_backlog": "integration_backlog" in sources,
        "adaptive_lane_limit": "ConcurrencyController" in sources,
    }


def test_event_fixture_pins_the_parallel_capability_manifest() -> None:
    """#311 AC3: Parallel mode is advertised, never inferred from silence.

    ``insight_capabilities`` says what an Orchestrator can *observe*; this says
    what it can *schedule*. Without it, a distribution with no scheduler is
    byte-identical to one that simply found no eligible work, and an operator
    who asked for Lanes has no way to tell a serial Run apart from a broken
    flag. Pinned as a relationship against the production constant, so the
    fixture and the manifest cannot drift into agreeing with themselves.
    """
    capabilities = _EVENT_SCHEMA["parallel_capabilities"]
    assert capabilities["names"] == list(events_module.PARALLEL_CAPABILITY_NAMES)
    assert set(capabilities["orchestrators"]) == {"python", "shell", "powershell"}
    for orchestrator, manifest in capabilities["orchestrators"].items():
        assert list(manifest) == list(
            events_module.PARALLEL_CAPABILITY_NAMES
        ), orchestrator
        assert all(isinstance(value, bool) for value in manifest.values()), orchestrator
    assert (
        capabilities["orchestrators"]["python"]
        == events_module.PYTHON_PARALLEL_CAPABILITIES
    )

    # A distribution that cannot fill a second Lane cannot honour any of the
    # rest: refill, backlog, adaptation, and the contribution stream all
    # presuppose Parallel mode. So `parallel_mode: false` is not one false among
    # five -- it is the whole manifest false, and nothing may be advertised
    # above it.
    for orchestrator, manifest in capabilities["orchestrators"].items():
        if not manifest["parallel_mode"]:
            assert not any(manifest.values()), orchestrator


def _execution_host_producers() -> tuple[str, ...]:
    """Execution host placements with a production adapter in this distribution.

    Derived from the source of *every* host module rather than from
    ``execution_host.py`` alone: the seam's whole point is that a second
    placement lands in its own module (#460's
    :mod:`git_loopy.github_actions_host`), and a derivation that only looked at
    the seam's own file would silently stop noticing new adapters — the exact
    drift this guard exists to catch.
    """
    package = Path(events_module.__file__).parent
    # The returned expression must be a statement -- a line-start ``return``,
    # not the word inside a docstring's prose.
    pattern = (
        r"@property\s+def placement\(self\) -> Placement:.*?"
        r"\n[ \t]+return (\"[^\"]+\"|[A-Za-z_][A-Za-z0-9_]*)[ \t]*\n"
    )
    placements: list[str] = []
    for path in sorted(package.glob("*host*.py")):
        module = importlib.import_module(f"{events_module.__package__}.{path.stem}")
        for returned in re.findall(
            pattern, path.read_text(encoding="utf-8"), flags=re.DOTALL
        ):
            placements.append(
                returned[1:-1]
                if returned.startswith('"')
                else getattr(module, returned)
            )
    return tuple(dict.fromkeys(placements))


def test_event_fixture_pins_the_execution_host_declaration() -> None:
    """#450: host placement is declared beside the parallel capabilities.

    The fixture declares only the closed placement vocabulary. It deliberately
    does not prescribe an Orchestrator's selection; each member derives its
    declaration from the hosts it actually implements.
    """
    declaration = _EVENT_SCHEMA["parallel_capabilities"]["execution_hosts"]
    assert declaration["identifiers"] == ["local", "github-actions"]
    assert tuple(events_module.PYTHON_EXECUTION_HOSTS) == _execution_host_producers()

    manifest = events_module.python_parallel_capabilities()
    assert all(host in declaration["identifiers"] for host in manifest["execution_hosts"])
    assert not manifest["execution_hosts"] or manifest["parallel_mode"]


def test_event_fixture_pins_execution_host_event_provenance() -> None:
    """Only the Python producer announces and stamps an Execution host (#453)."""
    provenance = _EVENT_SCHEMA["execution_host"]
    assert provenance["run_start_key"] == "execution_host"
    assert provenance["run_start_fields"] == [
        "placement",
        "isolation_grade",
        "capacity",
        "starting_lane_limit",
    ]
    assert provenance["contribution_start_key"] == "host"
    assert provenance["producers"] == ["python"]
    assert provenance["non_producers"] == ["shell", "powershell"]
    assert provenance["legacy_value"] == "unknown"
    assert (
        _EVENT_SCHEMA["payload_contracts"]["wrapper.run.start"][
            "execution_host_optional"
        ]
        == provenance["run_start_fields"]
    )
    assert (
        _EVENT_SCHEMA["payload_contracts"]["wrapper.contribution.start"][
            "execution_host_stamp"
        ]
        == provenance["contribution_start_key"]
    )


def test_event_fixture_pins_run_start_host_disclosures() -> None:
    """Host metering and CI identity are Run facts, not host-object members."""
    disclosures = _EVENT_SCHEMA["run_start_disclosures"]
    assert disclosures["keys"] == [
        "host_metering",
        "host_yield",
        "ci_trigger_identity",
    ]
    assert disclosures["host_metering_states"] == [
        "not_applicable",
        "free",
        "metered",
    ]
    assert disclosures["host_yield_states"] == ["utility", "none", "unsupported"]
    assert disclosures["producers"] == ["python"]
    assert disclosures["non_producers"] == ["shell", "powershell"]
    assert (
        _EVENT_SCHEMA["payload_contracts"]["wrapper.run.start"][
            "run_start_disclosures_optional"
        ]
        == disclosures["keys"]
    )


def test_python_parallel_manifest_matches_the_producers_it_has() -> None:
    """A declared capability is a claim about this distribution's own code.

    Derived from the source, this fails the moment a structural declaration and
    its producer disagree in either direction. ``contribution_events`` is held
    to behaviour instead, by ``test_contribution_events_gate.py`` (ADR-0065).
    """
    declared = dict(events_module.PYTHON_PARALLEL_CAPABILITIES)
    declared.pop("contribution_events")
    assert declared == _parallel_capability_producers()


_ROLLING_SCHEDULER_SCOPED = tuple(
    literal
    for literal in _EVENT_SCHEMA["contribution_identity"]["scheduler_scoped_types"]
    # `wrapper.pool.excluded` is Run-scoped for every mode, not a rolling
    # addition, so it is not part of the rolling stream this pins.
    # `wrapper.parallel.degraded` (#414) is excluded for the opposite reason and
    # a stronger one: it reports a Run in which Rolling dispatch never ran, so a
    # stream carrying both it and a rolling record is a stream that cannot
    # exist. Its shape is pinned by `payload_contracts` and its bytes by a
    # serialization case, which is all a record that stands alone can be.
    if literal not in {"wrapper.pool.excluded", "wrapper.parallel.degraded"}
)


def test_rolling_stream_fixture_covers_every_rolling_event() -> None:
    """#311 AC2: the rolling Event *stream* is pinned, not just its literals.

    ``contribution_identity`` and ``payload_contracts`` pin each record in
    isolation, which cannot catch the mistakes that only exist between records:
    an ``integration.started`` with no admission, a ``contribution.end`` for a
    publication that never happened, a Lane whose reuse silently rewrites the
    earlier contribution's ``lane_id``. So the fixture carries whole ordered
    streams, and every rolling literal has to appear in one.
    """
    cases = _EVENT_SCHEMA["rolling_stream_cases"]
    assert cases, "no rolling stream is pinned"
    seen = {event["type"] for case in cases for event in case["events"]}
    assert set(_EVENT_SCHEMA["contribution_identity"]["lifecycle_types"]) <= seen
    assert set(_ROLLING_SCHEDULER_SCOPED) <= seen
    for case in cases:
        assert case["events"], case["id"]
        for event in case["events"]:
            assert event["type"] not in (
                _EVENT_SCHEMA["contribution_identity"]["forbidden_types"]
            ), case["id"]


def test_rolling_stream_records_carry_the_scope_they_claim() -> None:
    """Identity is a property of the whole stream, not of one record.

    A Lane is refillable the moment its contribution is admitted, so the only
    thing that keeps a record attributable is the triple it was stamped with
    when it started. The stream proves that: one ``lane_id`` carries more than
    one ``contribution_id``, and the retired contribution's later records —
    Integration, recovery, publication — keep naming the Lane they *started*
    in rather than the one that issue is in now.
    """
    identity = _EVENT_SCHEMA["contribution_identity"]
    contracts = _EVENT_SCHEMA["payload_contracts"]
    reused_lanes = 0
    for case in _EVENT_SCHEMA["rolling_stream_cases"]:
        lane_contributions: dict[str, set[str]] = {}
        for event in case["events"]:
            type_name = event["type"]
            if type_name in identity["scheduler_scoped_types"]:
                assert "contribution_id" not in event, (case["id"], type_name)
                assert "lane_id" not in event, (case["id"], type_name)
            if type_name in identity["lifecycle_types"] or type_name in (
                identity["stamped_types"]
            ):
                assert event["iter"] is None, (case["id"], type_name)
                for key in identity["keys"]:
                    assert event.get(key), (case["id"], type_name, key)
                lane_contributions.setdefault(event["lane_id"], set()).add(
                    event["contribution_id"]
                )
            for key in contracts.get(type_name, {}).get("required_when_present", []):
                assert key in event, (case["id"], type_name, key)
        reused_lanes += sum(
            1 for holders in lane_contributions.values() if len(holders) > 1
        )
    assert reused_lanes, (
        "no pinned stream refills a Lane, so nothing proves a record stays "
        "attributable after its Lane moves on"
    )


def test_rolling_stream_orders_each_contribution_lifecycle() -> None:
    """Rolling dispatch has no barrier, so ordering is per contribution.

    Two contributions interleave freely in the stream; what may not happen is a
    contribution reaching Integration before it started, being admitted after
    it was integrated, or ending before its publication verified.
    """
    ordered_cases = 0
    for case in _EVENT_SCHEMA["rolling_stream_cases"]:
        positions: dict[str, dict[str, int]] = {}
        for index, event in enumerate(case["events"]):
            if "contribution_id" in event:
                positions.setdefault(event["contribution_id"], {})[
                    event["type"]
                ] = index
        if not positions:
            # A Run that requested Parallel mode and never engaged is a real
            # rolling stream with no contribution in it: scheduler-scoped
            # records only, and no lifecycle record to order.
            assert not any(
                event["type"]
                in _EVENT_SCHEMA["contribution_identity"]["lifecycle_types"]
                for event in case["events"]
            ), case["id"]
            continue
        ordered_cases += 1
        for contribution_id, seen in positions.items():
            where = (case["id"], contribution_id)
            assert events_module.WRAPPER_CONTRIBUTION_START in seen, where
            assert seen[events_module.WRAPPER_CONTRIBUTION_START] == min(
                seen.values()
            ), where
            for earlier, later in (
                (
                    events_module.WRAPPER_CONTRIBUTION_WORK_FINISHED,
                    events_module.WRAPPER_INTEGRATION_ADMITTED,
                ),
                (
                    events_module.WRAPPER_INTEGRATION_PARKED,
                    events_module.WRAPPER_INTEGRATION_ADMITTED,
                ),
                (
                    events_module.WRAPPER_INTEGRATION_ADMITTED,
                    events_module.WRAPPER_INTEGRATION_STARTED,
                ),
                (
                    events_module.WRAPPER_INTEGRATION_STARTED,
                    events_module.WRAPPER_INTEGRATION_PUBLISHED,
                ),
                (
                    events_module.WRAPPER_INTEGRATION_PUBLISHED,
                    events_module.WRAPPER_CONTRIBUTION_END,
                ),
            ):
                if earlier in seen and later in seen:
                    assert seen[earlier] < seen[later], (where, earlier, later)
            if events_module.WRAPPER_CONTRIBUTION_END in seen:
                assert seen[events_module.WRAPPER_CONTRIBUTION_END] == max(
                    seen.values()
                ), where
    assert ordered_cases, "no pinned stream contains a Lane contribution"


def test_the_production_router_projects_the_pinned_routing_provenance() -> None:
    """The **Dynamic route**'s provenance record, driven through its own seam.

    The fixture is the contract only while the code actually produces it, so
    this rebuilds the pinned record from a real
    :class:`~git_loopy.dynamic_route.DynamicRouteDecision` rather than trusting
    a hand-written shape. A key renamed in Python without the fixture moving
    fails here, not in a native port's replay six months later.
    """
    (pinned,) = [
        event
        for case in _EVENT_SCHEMA["rolling_stream_cases"]
        for event in case["events"]
        if event["type"] == events_module.WRAPPER_ROUTING_RESOLVED
    ]
    candidate = dynamic_route.AssessmentCandidate(
        stable_identity="d" * 64,
        model=pinned["model"],
        reasoning_effort=pinned["effort"],
        context_tier=pinned["context_tier"],
        source_identity=pinned["evidence_source"],
        source_model_identity=pinned["source_model_identity"],
        intelligence_index=Decimal(pinned["intelligence_index"]),
        public_output_tokens_per_second=Decimal(
            pinned["public_output_tokens_per_second"]
        ),
        measurement_at=None,
        benchmark_version=None,
        conditions=None,
    )
    decision = dynamic_route.DynamicRouteDecision(
        proposal_id=pinned["proposal_id"],
        issue_ref=pinned["issue"],
        route=dynamic_route.WorkRoute(
            model=pinned["model"],
            reasoning_effort=pinned["effort"],
            context_tier=pinned["context_tier"],
        ),
        work_evidence=candidate,
        summary=pinned["summary"],
        selector=dynamic_route.SelectorSettings(
            model=pinned["selector_model"],
            reasoning_effort=pinned["selector_effort"],
            context_tier=pinned["selector_context_tier"],
            evidence=dynamic_route.EvidenceRecord(
                source_identity=pinned["evidence_source"],
                retrieved_at=datetime(2026, 5, 16, tzinfo=timezone.utc),
                model_identity="aa-mini",
                associated_copilot_model="gpt-5.4-mini",
                associated_copilot_effort="low",
                association_verified=True,
                intelligence_index=Decimal("30"),
                speed=Decimal("300"),
                benchmark_version=None,
                conditions=None,
            ),
        ),
        relevant_input_identity=pinned["relevant_input_identity"],
        lifecycle_position=pinned["lifecycle_position"],
        prior_attempts=tuple(
            dynamic_route.PriorAttempt(
                model=row["model"],
                reasoning_effort=row["effort"],
                context_tier=row["context_tier"],
                outcome=dynamic_route.PriorOutcome(row["outcome"]),
                detail=row["detail"],
            )
            for row in pinned["prior_attempts"]
        ),
        repeat_justification=pinned["repeat_justification"],
        validated_at=datetime.fromisoformat(
            pinned["validated_at"].replace("Z", "+00:00")
        ),
        evidence_retrieved_at=datetime.fromisoformat(
            pinned["evidence_retrieved_at"].replace("Z", "+00:00")
        ),
        capabilities_retrieved_at=datetime.fromisoformat(
            pinned["capabilities_retrieved_at"].replace("Z", "+00:00")
        ),
        revalidated=pinned["revalidated"],
        reassessed=pinned["reassessed"],
        superseded_proposal_id=pinned["superseded_proposal_id"],
        reused_proposal_id=pinned["reused_proposal_id"],
        usage=dynamic_route.RoutingUsage(
            routing_credits=Decimal(pinned["routing_credits"]),
            classification_attempts=0,
            selector_attempts=pinned["selector_attempts"],
            in_flight=0,
            overshoot_count=0,
        ),
    )

    projected = dynamic_route.routing_provenance_payload(decision)

    contract = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_ROUTING_RESOLVED
    ]
    for key in contract["required_when_present"]:
        assert key in projected, key
    for key, value in pinned.items():
        if key in ("ts", "run_id", "iter", "type"):
            continue
        assert projected[key] == value, key

    # An unknown the source did not publish is a null, never a zero and never a
    # key the Runner quietly dropped -- AC2's explicit unknowns.
    for key in ("measurement_at", "benchmark_version", "conditions"):
        assert key in projected and projected[key] is None, key


def test_the_reuse_clause_declares_the_literals_the_runner_writes() -> None:
    """#565: the ``routing_reuse`` vocabulary is closed, and this is where.

    ``ROUTE_ELECTED`` and ``ROUTE_REVALIDATED`` are payload values rather than
    event types, so ``event_types`` deliberately does not carry them — which
    would leave two spellings a native port reads off nothing at all. The
    contract's own ``reuse`` clause is their declaration, and this is what
    keeps it honest when one of them is renamed in Python.
    """
    contract = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_ROUTING_RESOLVED
    ]
    clause = contract["reuse"]
    assert f"`{events_module.ROUTE_ELECTED}`" in clause
    assert f"`{events_module.ROUTE_REVALIDATED}`" in clause
    for key in ("reused_proposal_id", "reused_validated_at", "relevant_input_identity"):
        assert key in clause, key


def test_rolling_stream_places_release_advance_after_integration_publication() -> None:
    """A Release line advances only after its contribution reaches base."""
    advances = 0
    required = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_RELEASE_ADVANCED
    ]["required_when_present"]
    for case in _EVENT_SCHEMA["rolling_stream_cases"]:
        for index, event in enumerate(case["events"]):
            if event["type"] != events_module.WRAPPER_RELEASE_ADVANCED:
                continue
            advances += 1
            assert index > 1, case["id"]
            closed = case["events"][index - 1]
            assert closed["type"] == events_module.WRAPPER_AUTO_CLOSE
            assert event["issue"] == closed["issue"]
            published = case["events"][index - 2]
            assert published["type"] == events_module.WRAPPER_INTEGRATION_PUBLISHED
            assert event["issue"] == published["issue"]
            assert all(key in event for key in required)
    assert advances, "no pinned rolling stream advances a Release line"


def test_rolling_stream_respects_the_bounded_integration_backlog() -> None:
    """A pinned stream must be *reachable*, not merely well-ordered.

    Ordering alone accepts a contribution parking against an empty backlog or
    two contributions integrating at once -- states the scheduler cannot
    produce, pinned as if it could. So replay the backlog: admission fills it,
    finalization frees a slot, it never exceeds the H=2 high-water, parking only
    happens while it is full, and Integration only ever holds one contribution.
    """
    high_water = 2
    checked = 0
    for case in _EVENT_SCHEMA["rolling_stream_cases"]:
        admitted: list[str] = []
        integrating: str | None = None
        for event in case["events"]:
            type_name = event["type"]
            where = (case["id"], event.get("contribution_id"), type_name)
            if type_name == events_module.WRAPPER_INTEGRATION_PARKED:
                assert len(admitted) == high_water, where
            elif type_name == events_module.WRAPPER_INTEGRATION_ADMITTED:
                assert event["contribution_id"] not in admitted, where
                admitted.append(event["contribution_id"])
                assert len(admitted) <= high_water, where
                checked += 1
            elif type_name == events_module.WRAPPER_INTEGRATION_STARTED:
                # FIFO: Integration takes the oldest admission, and only one
                # contribution occupies the serialized stage at a time.
                assert integrating is None, where
                assert admitted[0] == event["contribution_id"], where
                integrating = event["contribution_id"]
            elif type_name in (
                events_module.WRAPPER_INTEGRATION_BRANCH_OBSERVED,
                events_module.WRAPPER_INTEGRATION_RECOVERY_STARTED,
                events_module.WRAPPER_INTEGRATION_PUBLISHED,
            ):
                assert integrating == event["contribution_id"], where
            elif type_name == events_module.WRAPPER_CONTRIBUTION_END:
                assert event["contribution_id"] in admitted, where
                admitted.remove(event["contribution_id"])
                if integrating == event["contribution_id"]:
                    integrating = None
        assert not admitted, (case["id"], "backlog never drained")
        assert integrating is None, (case["id"], "Integration never released")
    assert checked, "no pinned stream admits anything to the backlog"


def test_rolling_stream_reports_only_pressure_it_could_have_observed() -> None:
    """`integration_backlog` pressure is a claim about this Run's own state.

    It is the one Pressure signal a Run always sees, precisely because it is
    the Run's own backlog -- which also means a stream that never admitted
    anything cannot have been narrowed by it.
    """
    for case in _EVENT_SCHEMA["rolling_stream_cases"]:
        admissions = sum(
            1
            for event in case["events"]
            if event["type"] == events_module.WRAPPER_INTEGRATION_ADMITTED
        )
        for event in case["events"]:
            if event["type"] != events_module.WRAPPER_CONCURRENCY_CHANGED:
                continue
            assert event["pressure"] in (
                _EVENT_SCHEMA["payload_contracts"][
                    events_module.WRAPPER_CONCURRENCY_CHANGED
                ]["pressure_values"]
            ), case["id"]
            if event["pressure"] == "integration_backlog":
                assert admissions, case["id"]


def test_rolling_stream_serializes_through_the_production_seam() -> None:
    """Every member reproduces these bytes with its own serializer.

    Python additionally rebuilds each contribution-scoped record through
    :func:`make_contribution_event`, the only constructor that may stamp the
    triple — so the fixture pins the *constructor's* output, not a hand-written
    shape that happens to look like it.
    """
    identity = _EVENT_SCHEMA["contribution_identity"]
    for case in _EVENT_SCHEMA["rolling_stream_cases"]:
        for event, expected in zip(case["events"], case["jsonl"], strict=True):
            assert events_module.to_jsonl_line(event) == expected, case["id"]
            if event["type"] in identity["lifecycle_types"]:
                payload = {
                    key: value
                    for key, value in event.items()
                    if key not in ("ts", "run_id", "iter", "type", *identity["keys"])
                }
                rebuilt = events_module.make_contribution_event(
                    event["type"],
                    event["run_id"],
                    contribution_id=event["contribution_id"],
                    issue=event["issue"],
                    lane_id=event["lane_id"],
                    ts=datetime.fromisoformat(event["ts"].replace("Z", "+00:00")),
                    **payload,
                )
                assert events_module.to_jsonl_line(rebuilt) == expected, case["id"]


def _pinned_run_start_events() -> list[tuple[str, dict[str, Any]]]:
    """Every ``wrapper.run.start`` any conformance fixture pins, with its source."""
    found: list[tuple[str, dict[str, Any]]] = []
    for name, fixture in (
        ("event-schema.json", _EVENT_SCHEMA),
        ("dashboard-insights.json", _DASHBOARD_INSIGHTS),
    ):
        for case in fixture.get("serialization_cases", []):
            if case["event"].get("type") == events_module.WRAPPER_RUN_START:
                found.append((f"{name}:{case['id']}", case["event"]))
        for case in fixture.get("cases", []):
            for event in case.get("events", []):
                if event.get("type") == events_module.WRAPPER_RUN_START:
                    found.append((f"{name}:{case['id']}", event))
    return found


def test_every_pinned_run_start_satisfies_the_run_start_contract() -> None:
    """A `required` payload field is a claim about every trace, not just one.

    ``payload_contracts["wrapper.run.start"]`` is the producer contract, but
    nothing was checking the ``wrapper.run.start`` records the *other* fixtures
    pin as inputs. That is how a required field arrives in one file and stays
    absent in the traces every renderer is tested against -- a contract no
    fixture violates only because no fixture is asked.
    """
    required = _EVENT_SCHEMA["payload_contracts"]["wrapper.run.start"]["required"]
    parallel = _EVENT_SCHEMA["parallel_capabilities"]
    insight = _EVENT_SCHEMA["insight_capabilities"]
    checked = 0
    for source, event in _pinned_run_start_events():
        for key in required:
            assert key in event, (source, key)
        manifest = event["parallel_capabilities"]
        assert set(manifest) == {*parallel["names"], "execution_hosts"}, source
        assert isinstance(manifest["execution_hosts"], list), source
        assert set(manifest["execution_hosts"]) <= set(
            parallel["execution_hosts"]["identifiers"]
        ), source
        assert not manifest["execution_hosts"] or manifest["parallel_mode"], source
        # An Orchestrator declares one manifest, so a trace may not mix them: a
        # record claiming a real Orchestrator's Insight manifest must carry that
        # same Orchestrator's parallel manifest. A serialization probe carrying
        # a synthetic all-false Insight manifest claims no Orchestrator and is
        # exempt -- it pins bytes, not a distribution.
        claimed = {
            name
            for name, declared in insight["orchestrators"].items()
            if declared == event["insight_capabilities"]
        }
        if claimed:
            assert claimed & {
                name
                for name, declared in parallel["orchestrators"].items()
                if declared == {
                    key: manifest[key] for key in parallel["names"]
                }
            }, source
        checked += 1
    assert checked, "no pinned wrapper.run.start was found to check"


def test_dashboard_fixture_pins_renderer_neutral_semantic_seam() -> None:
    # 1.23 tracks contract/Event provenance 2.31 / 1.8 without projection changes.
    # 1.20 accounts for each attempt and marks Skipped inline.
    # 1.19 adds the Header's run_release_version from Run start. 1.18 adds
    # optional Ending/progress to Status (ADR-0075). 1.17 pins
    # observed zero wait, Lane activation during setup, and a Queue phase
    # that agrees with the drain after admission followed by parking.
    # 1.16 derives the Header's Serial drain (ADR-0074, #719): its cohort,
    # oldest Lane age and elapsed wait. 1.15 adds the Run-wide Subagent count. 1.14 initialized Subagent-capable
    # windows at zero and recorded their lifecycle lines (ADR-0022). 1.13 moved
    # contract/Event provenance to 2.23 / 1.5.
    # 1.12 charges Strikes per issue, so an advance resets none (ADR-0070).
    # 1.11 added the spent refill turn, including a zero reservation. 1.10
    # added Recovery. 1.9 added Integration start. 1.8 added the Header's
    # Integration backlog. 1.7 added optional Queue ``phase_age_seconds``.
    # 1.26 tracks contract 2.37's existing Membership Event cadence; no
    # Dashboard projection or Event schema changes. 1.27 adds the Run-level
    # account state (contract 2.40, #676).
    assert _DASHBOARD_INSIGHTS["fixture_schema_version"] == "1.27"
    # A producer-only transport advance need not advance the Dashboard seam.
    # The provenance test below pins both revisions to their recorded changes.
    assert _version_tuple(_DASHBOARD_INSIGHTS["wrapper_contract_version"]) <= (
        _version_tuple(_EVENT_SCHEMA["contract_version"])
    )
    assert (
        _DASHBOARD_INSIGHTS["event_schema_version"]
        == _EVENT_SCHEMA["event_schema_version"]
    )

    contract = _DASHBOARD_INSIGHTS["semantic_contract"]
    assert contract["dashboard_band_order"] == [
        "header",
        "queue",
        "activity",
        "summary",
    ]
    assert contract["drill_in_band_order"] == [
        "detail_header",
        "iteration_breakdown",
        "log",
    ]
    assert [column["label"] for column in contract["queue_columns"]] == [
        "Issue",
        "Status",
        "Started",
        "Active",
        "Closed",
        "Iters",
        "Route",
        "Tokens in",
        "Tokens out",
        "Credits",
        "Premium",
    ]
    assert [column["key"] for column in contract["queue_columns"]] == [
        "issue",
        "status",
        "started_at",
        "active_seconds",
        "closed_at",
        "iteration_count",
        "route",
        "tokens_in",
        "tokens_out",
        "credits",
        "premium_requests",
    ]
    assert [column["label"] for column in contract["iteration_breakdown_columns"]] == [
        "Contribution",
        "Outcome",
        "Duration",
        "Status",
        "Drift",
        "Active",
        "Route",
        "Tokens in",
        "Tokens out",
        "Cache read",
        "Cache write",
        "Credits",
        "Premium",
        "Peak Context fill",
    ]
    assert contract["placeholders"] == {
        "unknown": "\u2014",
        "observed_zero": 0,
        "observed_empty": [],
    }
    assert contract["scopes"] == {
        "context_fill": "current_iteration",
        "queue_accounting": "issue_across_contributions",
        "summary_row": "iteration_or_lane_contribution",
        "iteration_breakdown": "issue_contributions",
        "activity": "current_active_issue",
        "subagents": "run_total_across_agent_windows",
        "activity_windows": "per_agent_slot",
        "log": "issue_across_contributions",
        "route": "issue_latest_routing_resolution",
    }
    assert contract["projection_fields"]["activity"] == [
        "issue",
        "lines",
        "subagents",
        "windows",
    ]
    assert contract["projection_fields"]["activity_window"] == [
        "kind",
        "lane",
        "issue",
        "task_type",
        "route",
        "context_fill",
        "subagents",
        "live",
        "lines",
    ]
    assert contract["optional_projection_fields"]["activity_window"] == ["recovery"]
    assert contract["activity_window_inventory"]["kinds"] == [
        "serial",
        "lane",
        "integration",
    ]
    assert contract["presentation_exclusions"] == [
        "glyphs",
        "colors",
        "widths",
        "responsive_truncation",
        "keybindings",
        "toolkit_widgets",
    ]

    case = _dashboard_case("baseline-closed-iteration")
    assert case["id"] == "baseline-closed-iteration"
    assert case["inputs"]["local_utc_offset_minutes"] == -360
    assert case["inputs"]["drill_in_issue"] == 42
    reference_run_start = next(
        fixture_case["event"]
        for fixture_case in _EVENT_SCHEMA["serialization_cases"]
        if fixture_case["id"] == "run-start-insight-capabilities"
    )
    assert (
        case["events"][0]["release_version"] == reference_run_start["release_version"]
    )
    assert [event["type"] for event in case["events"]] == [
        "wrapper.run.start",
        "wrapper.iteration.start",
        "wrapper.afk_ready.collected",
        "wrapper.issue.activated",
        "agent.output",
        "usage.context_window",
        "wrapper.iteration.end",
    ]

    live, closed = case["snapshots"]
    assert live["after_event_count"] == 6
    assert live["expected"]["dashboard"]["header"]["context_fill"] == {
        "availability": "available",
        "current_tokens": 12000,
        "token_limit": 32000,
        "percentage": 37.5,
        "effective_target_tokens": 20000,
        "effective_ceiling_tokens": 28000,
    }
    assert live["expected"]["dashboard"]["queue"]["rows"][0] == {
        "issue": 42,
        "status": "active",
        "started_at": "2026-05-15T18:00:01-06:00",
        "active_seconds": 2.0,
        "closed_at": None,
        "iteration_count": 0,
        "route": None,
        "tokens_in": None,
        "tokens_out": None,
        "credits": None,
        "premium_requests": None,
    }

    assert closed["after_event_count"] == len(case["events"])
    expected = closed["expected"]
    assert list(expected["dashboard"]) == contract["dashboard_band_order"]
    assert list(expected["drill_in"]) == contract["drill_in_band_order"]
    queue_row = expected["dashboard"]["queue"]["rows"][0]
    breakdown = expected["drill_in"]["iteration_breakdown"]["rows"]
    assert queue_row["iteration_count"] == len(breakdown) == 1
    assert queue_row["closed_at"] == "2026-05-15T18:00:05-06:00"
    assert expected["drill_in"]["detail_header"]["issue_elapsed_seconds"] == 4.0
    # AC5: a contribution row carries its Iteration's own outcome and monotonic
    # duration alongside the issue-scoped Status and Active time.
    assert breakdown[0]["outcome"] == "closed"
    assert breakdown[0]["duration_seconds"] == 4.0


def test_the_dashboard_fixture_pins_an_unbilled_row_beside_a_billed_sibling() -> None:
    """One issue's missing bill is that issue's, not the **Run**'s (#332).

    ADR-0026 declined #332's USD derivation — the **Rate card**'s prices are
    denominated in the same **AI Credits** the harness already billed — and what
    survives is the rule about the figure: a bill that never arrived is
    unavailable *for that row only*. That rule is only enforceable family-wide if
    a shared case actually reaches the corner, and a fixture can satisfy every
    other Cost gate without ever putting a billed row next to an unbilled one:
    before this gate the whole case set carried exactly one billed row in total,
    so a **Queue** that latched the entire Run off one unpriced Lane would have
    replayed green in every language.

    The sibling must also keep its **Consumption**. An unpriceable bill costs the
    bill, never the token counts beside it — otherwise *the harness sent no
    figure* and *the Orchestrator saw no work* collapse into one blank row.
    """
    found = 0
    for case in _DASHBOARD_INSIGHTS["cases"]:
        for snapshot in case["snapshots"]:
            rows = snapshot["expected"]["dashboard"]["queue"]["rows"]
            billed = [row for row in rows if row["credits"] is not None]
            unbilled = [
                row
                for row in rows
                if row["credits"] is None and row["tokens_in"] is not None
            ]
            if not billed or not unbilled:
                continue
            for row in billed:
                # Unknown is `null`, never a zero that reads as free work.
                assert row["credits"] != 0, case["id"]
            for row in unbilled:
                assert row["credits"] is None, case["id"]
                assert row["tokens_in"] > 0, case["id"]
            found += 1
    assert found, (
        "no Dashboard case pins a billed Queue row beside an unbilled sibling"
    )


def test_the_dashboard_fixture_bills_a_run_that_resolved_no_rate_card() -> None:
    """An absent **Rate card** never costs a figure (ADR-0026, #332).

    Nothing is derived from the card, so *no rate card* is provenance rather than
    a third kind of unknown Cost. The claim is only pinned if some case declares
    the card unavailable **while Cost is available and a row actually carries
    Credits**: with `rate_card` false reachable only on the two native cases —
    which declare Cost false too — the fixture could not tell *this Run resolved
    no prices* from *this Orchestrator reports no Cost*, which is the collapse
    the separate declaration exists to end.
    """
    for case in _DASHBOARD_INSIGHTS["cases"]:
        for snapshot in case["snapshots"]:
            header = snapshot["expected"]["dashboard"]["header"]
            if header["cost"]["availability"] != "available":
                continue
            if header["rate_card"]["availability"] != "unavailable":
                continue
            if any(
                row["credits"] is not None
                for row in snapshot["expected"]["dashboard"]["queue"]["rows"]
            ):
                return
    raise AssertionError(
        "no Dashboard case bills a Run whose Rate card is declared unavailable"
    )


def test_every_pinned_cache_split_stays_inside_its_token_total() -> None:
    """The split decomposes ``tokens_in``; it is never a figure beside it (#333).

    The Event schema says so in prose, and the **Iteration breakdown** now
    renders the two counts next to the total they come out of. A fixture case
    whose split exceeds its own ``tokens_in`` would hand every renderer a
    target that cannot describe a real **Run**, and would let a consumer that
    summed them into a token total look correct here.
    """
    checked = 0
    for case in _DASHBOARD_INSIGHTS["cases"]:
        for snapshot in case["snapshots"]:
            for row in snapshot["expected"]["drill_in"]["iteration_breakdown"]["rows"]:
                consumption = row["consumption"]
                split = [
                    consumption["cache_read"],
                    consumption["cache_write"],
                ]
                if all(value is None for value in split):
                    continue
                where = f"{case['id']} contribution {row['kind']}"
                assert consumption["tokens_in"] is not None, where
                assert sum(value or 0 for value in split) <= consumption["tokens_in"], (
                    where
                )
                checked += 1
    # An inventory sweep that reached no reported split would pass vacuously.
    assert checked > 0


def _resolve_field(row: dict[str, Any], path: str) -> Any:
    value: Any = row
    for part in path.split("."):
        value = value[part]
    return value


def _assert_activity_window_fields(
    window: dict[str, Any], fields: dict[str, Any], where: str
) -> None:
    """Required Activity-window fields, then recovery when both numbers were seen.

    ``recovery`` is absent until a ``recovery_started`` carried both ``attempt``
    and ``max_attempts``. A partial record must not invent N/K, so the field
    cannot be required on every window.
    """
    required = fields["activity_window"]
    optional = _DASHBOARD_INSIGHTS["semantic_contract"][
        "optional_projection_fields"
    ]["activity_window"]
    assert list(window)[: len(required)] == required, where
    assert list(window)[len(required) :] == [
        key for key in optional if key in window
    ], where


def _assert_queue_row_fields(
    row: dict[str, Any], fields: dict[str, Any], where: str
) -> None:
    """Required Queue fields, then any declared optional keys that this row carries.

    ``phase_age_seconds`` is present only while the row is in an Integration Status,
    so it cannot be required without forcing every shared snapshot to invent one.
    """
    required = fields["queue_row"]
    optional = _DASHBOARD_INSIGHTS["semantic_contract"][
        "optional_projection_fields"
    ]["queue_row"]
    assert list(row)[: len(required)] == required, where
    assert list(row)[len(required) :] == [
        key for key in optional if key in row
    ], where


def _assert_route_fields(
    route: dict[str, Any], fields: dict[str, Any], where: str
) -> None:
    required = fields["route"]
    optional = _DASHBOARD_INSIGHTS["semantic_contract"][
        "optional_projection_fields"
    ]["route"]
    assert list(route)[: len(required)] == required, where
    assert list(route)[len(required) :] == [
        key for key in optional if key in route
    ], where


def _empty_inventory_tally() -> dict[str, int]:
    """A zeroed tally of what one inventory sweep reached."""
    return {
        "snapshots": 0,
        "queue_rows": 0,
        "breakdown_rows": 0,
        "summary_rows": 0,
        "log_lines": 0,
        "routes": 0,
        "activity_windows": 0,
        "serial_drains": 0,
    }


def _sweep_snapshot_inventory(
    case: dict[str, Any],
    snapshot: dict[str, Any],
    contract: dict[str, Any],
    counted: dict[str, int],
) -> None:
    """Assert one snapshot against the contract's own field inventory."""
    fields = contract["projection_fields"]
    where = f"{case['id']} @ {snapshot['after_event_count']}"
    expected = snapshot["expected"]
    assert list(expected["dashboard"]) == contract["dashboard_band_order"], where
    assert list(expected["drill_in"]) == contract["drill_in_band_order"], where

    header = expected["dashboard"]["header"]
    assert list(header) == fields["header"], where
    assert list(header["context_fill"]) == fields["context_fill"], where
    # One capability answers exactly one question, so both declarations
    # project the same single field (ADR-0026): a Dashboard that could
    # read *cost* but not *rate_card* would have collapsed the two facts
    # a separate declaration exists to keep apart.
    assert list(header["cost"]) == fields["declaration"], where
    assert list(header["rate_card"]) == fields["declaration"], where
    # The Parallel posture is the one Header entry the Declaration device
    # does *not* fit (ADR-0051): `availability` gates it, but twelve further
    # facts hang off that gate, so it declares an inventory of its own
    # rather than borrowing `declaration`'s single field.
    assert list(header["parallel"]) == fields["parallel"], where
    # The Serial drain is derived, never declared (ADR-0074): null outside a
    # latch, and inside one an inventory of its own whose cohort counts by
    # phase rather than borrowing any Lane or Integration field.
    drain = header["parallel"]["serial_drain"]
    if drain is not None:
        assert list(drain) == fields["serial_drain"], where
        assert list(drain["cohort"]) == fields["drain_cohort"], where
        counted["serial_drains"] += 1
    # The same device, for the two facts Spec #445 §K adds to the Header. The
    # Execution host needs no gate because the wire declares `unknown` as what
    # a legacy trace means; the Wind-down needs one because a lifted drain and
    # a trace that never mentioned one are both a null `cause`.
    assert list(header["execution_host"]) == fields["execution_host"], where
    assert list(header["wind_down"]) == fields["wind_down"], where
    assert list(expected["dashboard"]["activity"]) == fields["activity"], where
    for window in expected["dashboard"]["activity"]["windows"]:
        _assert_activity_window_fields(window, fields, where)
        assert list(window["context_fill"]) == fields["context_fill"], where
        if window["route"] is not None:
            _assert_route_fields(window["route"], fields, where)
        for line in window["lines"]:
            assert list(line) == fields["log_line"], where
            counted["log_lines"] += 1
        counted["activity_windows"] += 1
    assert list(expected["drill_in"]["detail_header"]) == fields["detail_header"], where

    for row in expected["dashboard"]["queue"]["rows"]:
        _assert_queue_row_fields(row, fields, where)
        counted["queue_rows"] += 1
        # A route is nullable where a consumption is not: the record's
        # absence is what "nothing has priced this issue yet" looks
        # like, so its keys are only asserted where one was resolved.
        if row["route"] is not None:
            _assert_route_fields(row["route"], fields, where)
            counted["routes"] += 1
    for row in expected["dashboard"]["summary"]["rows"]:
        assert list(row) == fields["summary_row"], where
        counted["summary_rows"] += 1
    for row in expected["drill_in"]["iteration_breakdown"]["rows"]:
        required = fields["iteration_breakdown_row"]
        optional = contract["optional_projection_fields"]["iteration_breakdown_row"]
        assert list(row) == [*required, *(key for key in optional if key in row)], where
        assert list(row["consumption"]) == fields["consumption"], where
        if row["route"] is not None:
            _assert_route_fields(row["route"], fields, where)
            counted["routes"] += 1
        counted["breakdown_rows"] += 1
    for line in (
        expected["dashboard"]["activity"]["lines"] + expected["drill_in"]["log"]["lines"]
    ):
        assert list(line) == fields["log_line"], where
        counted["log_lines"] += 1


def test_every_dashboard_projection_matches_the_declared_field_inventory() -> None:
    """Every projected band carries exactly the fields the contract declares.

    A renderer in any language reads this fixture to learn what a Dashboard
    *is*. Pinning band order and column labels alone leaves the projection free
    to gain, lose, or reorder a field that no column names, so a second
    implementation could disagree about the payload while agreeing about the
    headings. The inventory is asserted from the fixture's own
    ``projection_fields`` and declared additive fields against every snapshot, and each
    rendered column is required to resolve onto that inventory -- so a new
    column cannot be added without a field to carry it, and a field cannot be
    renamed without the column following.

    The rolling-dispatch case is swept here too. It is deliberately not one of
    the serial/Wave cases, but both Python and Rust compare its full projection.
    The inventory is still a fixture-internal claim: it checks the declared
    shape independently of either member's replay.
    """
    contract = _DASHBOARD_INSIGHTS["semantic_contract"]
    fields = contract["projection_fields"]
    counted = _empty_inventory_tally()
    rolling_counted = _empty_inventory_tally()
    # A collection this sweep never reaches is a collection it cannot fail on,
    # so each one is required to be present and non-empty before it is swept:
    # a fixture that lost its cases would otherwise report a clean inventory.
    # The two collections tally separately for the same reason -- a shared
    # guard the private case could discharge is a guard the shared oracle has
    # stopped carrying.
    shared_cases = _DASHBOARD_INSIGHTS["cases"]
    rolling_cases = _DASHBOARD_INSIGHTS["rolling_dashboard_cases"]
    assert shared_cases
    assert rolling_cases
    for cases, tally in ((shared_cases, counted), (rolling_cases, rolling_counted)):
        for case in cases:
            assert case["snapshots"], case["id"]
            for snapshot in case["snapshots"]:
                _sweep_snapshot_inventory(case, snapshot, contract, tally)
                tally["snapshots"] += 1

    # An empty inventory sweep would pass vacuously.
    assert counted["snapshots"] > 0
    assert counted["queue_rows"] > 0
    assert counted["breakdown_rows"] > 0
    assert counted["summary_rows"] > 0
    assert counted["log_lines"] > 0
    assert counted["activity_windows"] > 0
    # ... and so would a case set where every row's route were null, which is
    # exactly what a fixture updated for the column but not for the payload
    # would look like.
    assert counted["routes"] > 0
    # The private rolling case resolves no route, so it is held to reaching the
    # rows it does carry rather than to the shared set's guards.
    assert rolling_counted["snapshots"] > 0
    assert rolling_counted["queue_rows"] > 0
    assert any(
        "phase_age_seconds" in row
        for case in rolling_cases
        for snapshot in case["snapshots"]
        for row in snapshot["expected"]["dashboard"]["queue"]["rows"]
    ), "the rolling case must pin phase age, or the optional field is unexercised"
    assert any(
        row.get("status") == "recovering"
        for case in rolling_cases
        for snapshot in case["snapshots"]
        for row in snapshot["expected"]["dashboard"]["queue"]["rows"]
    ), "the rolling case must pin recovering"
    assert any(
        row.get("status") == "no-progress"
        for case in rolling_cases
        for snapshot in case["snapshots"]
        for row in snapshot["expected"]["dashboard"]["queue"]["rows"]
    ), "the rolling case must pin a handoff's no-progress"
    assert any(
        (parallel.get("refill_turn") or {}).get("reservations") == 0
        for case in rolling_cases
        for snapshot in case["snapshots"]
        for parallel in [snapshot["expected"]["dashboard"]["header"]["parallel"]]
    ), "the rolling case must pin a zero-reservation refill turn"
    # A latched drain, its known and unknowable oldest Lane, and its grant are
    # each pinned, or the Serial drain derivation is exercised only in part.
    assert rolling_counted["serial_drains"] > 0
    assert counted["serial_drains"] == 0, "no serial/Wave case latches serial demand"
    drains = [
        snapshot["expected"]["dashboard"]["header"]["parallel"]["serial_drain"]
        for case in rolling_cases
        for snapshot in case["snapshots"]
    ]
    assert any(
        drain and drain["oldest_lane_age_seconds"] is not None for drain in drains
    ), "the rolling case must pin a measured oldest Lane"
    assert any(
        drain and drain["cohort"]["open"] and drain["oldest_lane_age_seconds"] is None
        for drain in drains
    ), "the rolling case must pin an oldest Lane whose start was unobserved"
    assert any(
        drain and drain["cohort"]["open"] == 0 for drain in drains
    ), "the rolling case must pin a latch that drains no open contribution"
    assert any(
        drain and drain["elapsed_seconds"] == 0.0 for drain in drains
    ), "the rolling case must pin an observed zero wait, distinct from unknown"
    assert any(
        window.get("recovery")
        for case in _DASHBOARD_INSIGHTS["activity_window_cases"]
        for snapshot in case["snapshots"]
        for window in snapshot["expected"]
    ), "an Integration-window case must pin the Recovery attempt"

    sample_queue = _dashboard_case("ending-advanced-timeout")["snapshots"][-1][
        "expected"
    ]["dashboard"]["queue"]["rows"][0]
    sample_breakdown = _dashboard_case("ending-advanced-timeout")["snapshots"][-1][
        "expected"
    ]["drill_in"]["iteration_breakdown"]["rows"][0]
    for column in contract["queue_columns"]:
        for path in column["fields"]:
            sample_case = {
                "pr_advances": "advanced-explains-a-pr-without-inventing-a-commit",
                "skipped": "ending-no-progress-content_filtered",
            }.get(path)
            sample = (
                _dashboard_case(sample_case)[
                    "snapshots"
                ][-1]["expected"]["dashboard"]["queue"]["rows"][0]
                if sample_case is not None else sample_queue
            )
            _resolve_field(sample, path)
    for column in contract["iteration_breakdown_columns"]:
        for path in column["fields"]:
            sample = (
                _dashboard_case("advanced-explains-a-pr-without-inventing-a-commit")[
                    "snapshots"
                ][-1]["expected"]["drill_in"]["iteration_breakdown"]["rows"][0]
                if path == "pr_advances" else sample_breakdown
            )
            _resolve_field(sample, path)
    # Every declared queue field is rendered by exactly one column; the
    # breakdown additionally carries `consumption.model`, which names the model
    # behind the token counts rather than occupying a column of its own. The
    # cache-read/cache-write split reaches columns of its own (#333).
    assert sorted(
        path for column in contract["queue_columns"] for path in column["fields"]
    ) == sorted([*fields["queue_row"], "ending", "commits", "pr_advances", "skipped"])
    breakdown_paths = {
        path
        for column in contract["iteration_breakdown_columns"]
        for path in column["fields"]
    }
    assert breakdown_paths | {
        "consumption",
        "consumption.model",
    } == set(fields["iteration_breakdown_row"]) | {
        f"consumption.{name}" for name in fields["consumption"]
    } | set(contract["optional_projection_fields"]["iteration_breakdown_row"])


def test_dashboard_fixture_pins_the_attempt_account_and_skip_without_changing_header() -> None:
    """Keep the new account's ambiguous cases in the shared replay oracle."""
    retry = _dashboard_case("dynamic-retry-reprices-an-issue-between-contributions")
    open_attempt = retry["snapshots"][2]["expected"]
    assert open_attempt["drill_in"]["detail_header"]["status"] == "active"
    assert "ending" not in open_attempt["dashboard"]["queue"]["rows"][0]
    rows = open_attempt["drill_in"]["iteration_breakdown"]["rows"]
    assert len(rows) == 1
    assert rows[0]["ending"] == "crash"
    assert rows[0]["route"]["model"] == "gpt-5.4-mini"
    final = retry["snapshots"][-1]["expected"]["drill_in"]["iteration_breakdown"]["rows"]
    assert [row["iteration"] for row in final] == [1, 2]
    assert final[1]["route"]["model"] == "claude-opus-5"
    assert final[1]["commits"] == 1
    assert "ending" not in final[1]

    rolling = next(
        case for case in _DASHBOARD_INSIGHTS["rolling_dashboard_cases"]
        if case["id"] == "rolling-endings-stay-with-their-issue-and-attempt"
    )["snapshots"][-1]["expected"]
    attempts = rolling["drill_in"]["iteration_breakdown"]["rows"]
    assert [row["ending"] for row in attempts] == ["timeout", "crash"]
    queue = {row["issue"]: row for row in rolling["dashboard"]["queue"]["rows"]}
    assert queue[47]["skipped"] is True
    assert queue[47]["ending"] == "content_filtered"
    assert all("skipped" not in row for issue, row in queue.items() if issue != 47)
    assert rolling["dashboard"]["header"]["strikes"] == {"current": 1, "limit": 3}
    absent = _dashboard_case("ending-no-progress-absent")["snapshots"][-1]["expected"]
    assert absent["dashboard"]["queue"]["rows"][0]["skipped"] is True
    assert "ending" not in absent["dashboard"]["queue"]["rows"][0]
    assert "ending" not in absent["drill_in"]["iteration_breakdown"]["rows"][0]


def test_dashboard_fixture_covers_every_family_semantic_dimension() -> None:
    """The case set spans the dimensions a second renderer could get wrong.

    Family-wide parity is only enforceable if the shared cases actually reach
    the ambiguous corners: pre-marker attribution, a conflicting later binding,
    every fallback ``binding_source``, Parallel Lane contributions, non-closure
    terminal outcomes, both unknown-vs-observed-none encodings, a wall clock
    that moves independently of the monotonic clock, and both signs of display
    offset. Without this gate a case can be deleted or watered down and the
    remaining suite still passes.
    """
    cases = _DASHBOARD_INSIGHTS["cases"]
    events = [event for case in cases for event in case["events"]]

    offsets = {case["inputs"]["local_utc_offset_minutes"] for case in cases}
    assert any(offset < 0 for offset in offsets)
    assert any(offset > 0 for offset in offsets)
    # A half-hour zone proves localization is a real conversion.
    assert any(offset % 60 for offset in offsets)

    binding_sources = {
        event["binding_source"]
        for event in events
        if event["type"] == "wrapper.issue.activated"
    }
    vocabulary = _DASHBOARD_INSIGHTS["semantic_contract"]["binding_sources"]
    legal = {source for group in vocabulary.values() for source in group}
    assert binding_sources <= legal, binding_sources - legal
    # A marker binding, a retroactive fallback binding that retains pre-marker
    # time, and a Parallel Lane pickup are three different lifecycle meanings.
    for group in vocabulary.values():
        for source in group:
            assert source in binding_sources, source
    # The reducer's own retroactive set is the contract's, not a private copy.
    assert set(vocabulary["retroactive"]) == set(RETROACTIVE_BINDING_SOURCES)
    # ...and so is the Iteration-end reducer's. The two are separate
    # declarations on purpose — `interactive.state` is import-constrained to
    # stdlib plus `git_loopy.usage` (ADR-0001), so it may not reach into
    # `rollup` for a frozenset — which makes this the only place they can be
    # compared. Before #394 the reducer's copy was an inline literal that
    # nothing pinned at all.
    assert set(vocabulary["retroactive"]) == set(
        rollup_module.RETROACTIVE_BINDING_SOURCES
    )
    # Stated as the retroactive set and never as its complement: the complement
    # is open, so a binding source added later must be prospective by default.
    # `serial_pickup` is the one that proved it — the PowerShell port asked
    # "is it a working_marker?" and back-dated every serial Pickup to the
    # Iteration start, charging each contribution for Pool collection.
    assert "serial_pickup" not in RETROACTIVE_BINDING_SOURCES
    for prospective in ("serial", "marker", "lane"):
        assert set(vocabulary[prospective]) & set(RETROACTIVE_BINDING_SOURCES) == set()

    outcomes = {
        event["outcome"] for event in events if event["type"] == "wrapper.iteration.end"
    }
    # Closure is not the only way an Iteration ends.
    assert {"closed", "advanced", "no-progress", "gone"} <= outcomes, outcomes
    projected_statuses = {
        row["status"]
        for case in cases
        for snapshot in case["snapshots"]
        for row in snapshot["expected"]["dashboard"]["queue"]["rows"]
    }
    assert {"active", "queued", "closed", "advanced", "no-progress", "gone"} <= (
        projected_statuses
    ), projected_statuses

    # A later marker that disagrees with the bound issue must be pinned
    # somewhere, or "first authoritative binding wins" is untested.
    assert any(
        sum(
            1
            for event in case["events"]
            if event["type"] == "wrapper.issue.activated"
            and event.get("iter") == 1
        )
        > 1
        for case in cases
    )

    # Parallel Lane contributions, which carry a lane rather than an Iteration.
    breakdown_kinds = {
        row["kind"]
        for case in cases
        for snapshot in case["snapshots"]
        for row in snapshot["expected"]["drill_in"]["iteration_breakdown"]["rows"]
    }
    assert breakdown_kinds == {"iteration", "lane"}, breakdown_kinds

    # Unknown (`null`) and observed-none (`[]`) are distinct encodings, and a
    # token count without a limit is not the same as no token observation.
    skills = [
        issue_summary["skills_consulted"]
        for event in events
        if event["type"] == "wrapper.iteration.end"
        for issue_summary in [event["summary"]]
    ]
    assert None in skills
    assert [] in skills
    assert any(
        event["token_limit"] is None
        for event in events
        if event["type"] == "usage.context_window"
    )

    # A wall-clock adjustment must not move a monotonic duration.
    assert any(
        "observed_monotonic" in event for case in cases for event in case["events"]
    )
    assert any(
        _dashboard_wall_clock_steps_backwards(case) for case in cases
    ), "no case exercises a wall clock that moves backwards mid-Iteration"

    # Routing (#411) has three corners a second renderer could get wrong, and
    # all three are about *which* route a row claims rather than about parsing
    # one. A fixture that only ever showed a single constant pair would pin the
    # column while leaving every one of them free.
    declarations = {
        snapshot["expected"]["dashboard"]["header"]["routing"]["availability"]
        for case in cases
        for snapshot in case["snapshots"]
    }
    assert declarations == {"available", "unavailable"}, declarations
    escalated = [
        case
        for case in cases
        if len(
            {
                json.dumps(row["route"], sort_keys=True)
                for snapshot in case["snapshots"]
                for row in snapshot["expected"]["drill_in"]["iteration_breakdown"][
                    "rows"
                ]
                if row["route"] is not None
            }
        )
        > 1
    ]
    assert escalated, "no case reprices one issue between two contributions"
    # ...and the other direction: a contribution no Pickup record reached
    # claims no route at all, while the issue's Queue row keeps the last pair
    # anyone resolved for it. A reducer that stamped contributions from the
    # ledger would render this case's second row with the first row's pair.
    assert any(
        rows[-1]["route"] is None
        and any(row["route"] is not None for row in rows[:-1])
        and snapshot["expected"]["dashboard"]["queue"]["rows"][0]["route"] is not None
        for case in cases
        for snapshot in case["snapshots"]
        for rows in [snapshot["expected"]["drill_in"]["iteration_breakdown"]["rows"]]
        if len(rows) > 1
    ), "no case pins a contribution that inherits no route"


def _dashboard_wall_clock_steps_backwards(case: dict[str, Any]) -> bool:
    stamps = [event["ts"] for event in case["events"]]
    return any(later < earlier for earlier, later in zip(stamps, stamps[1:]))


def _native_run_start_manifest() -> dict[str, bool]:
    """The Run-start Insight manifest both native ports put on the wire.

    The frozen per-distribution six, then the run-scoped answers they give on
    every Run (#334): neither port reads a model listing, so its **Rate card**
    declaration is a constant ``false``. Composed from the fixture rather than
    written out, so a native trace stays identified by what the ports emit
    rather than by a literal that can drift away from them.
    """
    insight = _EVENT_SCHEMA["insight_capabilities"]
    manifest = dict(insight["orchestrators"]["shell"])
    assert manifest == insight["orchestrators"]["powershell"]
    run_scoped = insight["run_scoped"]
    assert set(run_scoped["never_resolved_by"]) == {"shell", "powershell"}
    return {**manifest, **{name: False for name in run_scoped["names"]}}


def test_native_dashboard_cases_are_producer_verified() -> None:
    """A native trace in this fixture is producible by both native ports.

    The Python reducer is only one side of parity. A hand-written native
    ``wrapper.iteration.end`` payload can encode a rollup no shell or PowerShell
    Orchestrator would ever emit, and every family adapter would still agree.
    Each case whose Run start declares the native capability manifest therefore
    carries the producer input behind every Iteration end, and the shell and
    PowerShell Event-schema suites rebuild those payloads through their real
    rollup seams.
    """
    native_manifest = _native_run_start_manifest()
    native_cases = [
        case
        for case in _DASHBOARD_INSIGHTS["cases"]
        if case["events"][0].get("insight_capabilities") == native_manifest
    ]
    assert native_cases, "no Dashboard case exercises a native Orchestrator"

    for case in native_cases:
        ends = [
            index
            for index, event in enumerate(case["events"])
            if event["type"] == "wrapper.iteration.end"
        ]
        declared = case.get("producer_rollups", [])
        assert [entry["event_index"] for entry in declared] == ends, case["id"]
        for entry in declared:
            assert sorted(entry["distributions"]) == ["powershell", "shell"], case["id"]
            # Shell rollup arithmetic is integral, so a native fixture value it
            # could not produce would make the case unprovable there.
            assert float(
                case["events"][entry["event_index"]]["duration_seconds"]
            ).is_integer(), case["id"]


@pytest.mark.parametrize(
    "case",
    [
        *_DASHBOARD_INSIGHTS["cases"],
        *_DASHBOARD_INSIGHTS["rolling_dashboard_cases"],
    ],
    ids=lambda case: case["id"],
)
def test_python_semantic_view_matches_every_dashboard_fixture_snapshot(
    case: dict[str, Any],
) -> None:
    offset = timezone(timedelta(minutes=case["inputs"]["local_utc_offset_minutes"]))
    run_started = datetime.fromisoformat(
        case["events"][0]["ts"].replace("Z", "+00:00")
    )
    clock = _FixtureClock()
    wall = _FixtureWallClock(run_started.astimezone(offset))
    state = LiveRunState(
        model=case["inputs"]["model"],
        reasoning_effort=case["inputs"]["reasoning_effort"],
        monotonic=clock,
        wall_clock=wall,
    )
    summary = RunSummary(denomination=BilledCreditsDenomination())
    renderer = Renderer(
        console=Console(file=StringIO(), force_terminal=False),
        summary=summary,
    )

    applied = 0
    for snapshot in case["snapshots"]:
        for event in case["events"][applied : snapshot["after_event_count"]]:
            at = datetime.fromisoformat(event["ts"].replace("Z", "+00:00"))
            # The Orchestrator's two clocks are independent axes of the seam:
            # the envelope ``ts`` is its wall clock, ``observed_monotonic``
            # its monotonic clock. A case that omits the latter advances both
            # together, which is every trace with no wall-clock adjustment.
            wall.value = at.astimezone(offset)
            clock.value = _fixture_monotonic(
                event.get("observed_monotonic"), at, run_started
            )
            state.render(event)
            renderer.render(event)
        applied = snapshot["after_event_count"]
        render_at = datetime.fromisoformat(
            snapshot["render_at_utc"].replace("Z", "+00:00")
        )
        wall.value = render_at.astimezone(offset)
        clock.value = _fixture_monotonic(
            snapshot.get("render_at_monotonic"), render_at, run_started
        )

        actual = project_run_view(
            state,
            summary,
            issue=case["inputs"]["drill_in_issue"],
        )
        assert list(actual["dashboard"]) == _DASHBOARD_INSIGHTS[
            "semantic_contract"
        ]["dashboard_band_order"]
        assert list(actual["drill_in"]) == _DASHBOARD_INSIGHTS[
            "semantic_contract"
        ]["drill_in_band_order"]
        assert actual == snapshot["expected"], (case["id"], snapshot["after_event_count"])


@pytest.mark.parametrize(
    "case",
    _DASHBOARD_INSIGHTS["activity_window_cases"],
    ids=lambda case: case["id"],
)
def test_python_activity_windows_match_the_shared_fixture(
    case: dict[str, Any],
) -> None:
    """Replay each Activity window through the public Event-to-view seam."""
    offset = timezone(timedelta(minutes=case["inputs"]["local_utc_offset_minutes"]))
    run_started = datetime.fromisoformat(case["events"][0]["ts"].replace("Z", "+00:00"))
    clock = _FixtureClock()
    wall = _FixtureWallClock(run_started.astimezone(offset))
    state = LiveRunState(
        model=case["inputs"]["model"],
        reasoning_effort=case["inputs"]["reasoning_effort"],
        monotonic=clock,
        wall_clock=wall,
    )

    applied = 0
    for snapshot in case["snapshots"]:
        for event in case["events"][applied : snapshot["after_event_count"]]:
            at = datetime.fromisoformat(event["ts"].replace("Z", "+00:00"))
            wall.value = at.astimezone(offset)
            clock.value = _fixture_monotonic(
                event.get("observed_monotonic"), at, run_started
            )
            state.render(event)
        applied = snapshot["after_event_count"]
        actual = project_run_view(
            state,
            None,
            issue=case["inputs"]["drill_in_issue"],
        )["dashboard"]["activity"]
        assert actual["windows"] == snapshot["expected"]
        if "expected_subagents" in snapshot:
            assert actual["subagents"] == snapshot["expected_subagents"]


def test_activity_window_fixture_counts_distinct_subagent_lifecycles() -> None:
    """Only observed start/completion identities can reach an observed zero."""
    case = next(
        candidate
        for candidate in _DASHBOARD_INSIGHTS["activity_window_cases"]
        if candidate["id"] == "lane-order-refill-late-end-and-subagent-lifecycle"
    )
    lifecycle = [
        (event["type"], event["tool_call_id"])
        for event in case["events"]
        if event["type"].startswith("subagent.")
        and event.get("lane_issue") == 601
    ]
    assert lifecycle == [
        ("subagent.started", "call-601"),
        ("subagent.started", "call-601"),
        ("subagent.started", "call-601-secondary"),
        ("subagent.completed", "call-601"),
        ("subagent.failed", "call-601-secondary"),
    ]
    assert [
        snapshot["expected"][0]["subagents"] for snapshot in case["snapshots"][:4]
    ] == [1, 2, 1, 0]
    assert [
        snapshot["expected_subagents"] for snapshot in case["snapshots"]
    ] == [2, 3, 2, 1, 1]


@pytest.mark.parametrize(
    "case",
    _EVENT_SCHEMA["serialization_cases"],
    ids=lambda case: case["id"],
)
def test_event_serialization_fixture(case: dict[str, Any]) -> None:
    assert events_module.to_jsonl_line(case["event"]) == case["jsonl"]


_RELEASE_VERSION = _load_fixture("release-version.json")


def test_run_start_release_version_matches_release_version_authority() -> None:
    # event-schema.json's `release_version` sites are synthetic (#487): the
    # wire form doesn't disagree with itself on a value it merely copies, so
    # pinning the live version there would only make every Release bump
    # rewrite the fixture. The live value is asserted here against the
    # production decision seam instead, against the one fixture allowed to
    # name it.
    assert read_runtime_release_version() == _RELEASE_VERSION["expected_release_version"]


_SKILL_CONSULTATION = _load_fixture("skill-consultation.json")


@pytest.mark.parametrize(
    "case",
    _SKILL_CONSULTATION["cases"],
    ids=lambda case: case["id"],
)
def test_skill_consultation_fixture(case: dict[str, Any]) -> None:
    summary = RunSummary(denomination=BilledCreditsDenomination())
    snap = summary.on_iteration_start(iter_num=1)
    for tool_call in case["tool_calls"]:
        summary.record_tool_call(**tool_call)

    assert snap.skill_count == case["expected_skill_calls"]
    assert sorted(snap.skills_consulted) == case["expected_consulted"]
    assert (
        case["expected_render"] in summary.build_iteration_panel(snap).renderable.plain
    )


def test_skill_adoption_rolls_up_replay_derived_iterations() -> None:
    summary = RunSummary(denomination=BilledCreditsDenomination())
    for iter_num, case in enumerate(_SKILL_CONSULTATION["cases"], start=1):
        summary.on_iteration_start(iter_num=iter_num)
        for tool_call in case["tool_calls"]:
            summary.record_tool_call(**tool_call)
        summary.on_iteration_end()

    totals = summary.totals()
    assert totals.iterations_with_skill == 2
    assert totals.skills_seen == ("domain-modeling", "prototype", "tdd")

    table = summary.build_run_table()
    assert table.caption == (
        "Skill adoption: 2/3 iterations • Skills: domain-modeling, prototype, tdd"
    )


_MODEL_ROSTER = _load_fixture("model-roster.json")


def test_model_roster_fixture_matches_python_constant() -> None:
    """The canonical roster fixture is the source of truth; the Python copy can't drift.

    Arrays are order-insensitive sets of accepted efforts, so compare as frozensets
    (§14 phase-3 pin). The fixture's keys are the supported-model set.
    """
    roster = {
        model: frozenset(efforts) for model, efforts in _MODEL_ROSTER["roster"].items()
    }
    assert roster == MODEL_REASONING_EFFORTS


def test_supported_models_reference_lists_the_fallback_efforts() -> None:
    readme = (CONFORMANCE_DIR.parent / "python/README.md").read_text(encoding="utf-8")
    section = readme.split("\n## Supported models\n", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\|\s*`([^`]+)`\s*\|([^|]+)\|$", section, re.M)
    documented = [(model, re.findall(r"`([^`]+)`", efforts)) for model, efforts in rows]
    assert documented == list(_MODEL_ROSTER["roster"].items())


def test_the_model_roster_fixture_names_the_harness_it_describes() -> None:
    """An unstamped roster cannot tell a correction from a defect (#401).

    ``models.list`` does not report the vendor's reasoning-effort array — the
    Copilot CLI overwrites it from a table hardcoded in its own bundle — so the
    roster is a **function of CLI version** (ADR-0019). The fixture named no
    version at all, which is how it was twice "fixed" toward a binary the kit
    does not run while every assertion stayed green.

    The SDK pin and roster stamp must move together. Checking the installed
    SDK's published pin is offline: no account or live catalogue is needed.
    """
    from copilot._cli_version import CLI_VERSION

    assert _MODEL_ROSTER["cli_version"] == CLI_VERSION


def test_current_roster_record_matches_the_pinned_sdk_and_fallback() -> None:
    """An SDK release can keep the CLI pin, and the catalog can change under both."""
    import copilot

    from git_loopy.sdk_feed import SDK_DISTRIBUTION, read_pinned_sdk_version

    project = CONFORMANCE_DIR.parent / "python"
    pin = read_pinned_sdk_version(project / "pyproject.toml")
    lock = tomllib.loads((project / "uv.lock").read_text(encoding="utf-8"))
    locked = {p["version"] for p in lock["package"] if p["name"] == SDK_DISTRIBUTION}
    assert locked == {pin}
    assert copilot.__version__ == pin

    adr = CONFORMANCE_DIR.parents[1] / "docs/adr/0019-roster-derived-from-the-pinned-harness.md"
    records = [
        (heading, body)
        for heading, body in re.findall(
            r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", adr.read_text(encoding="utf-8"), re.M | re.S
        )
        if re.search(r"record|refresh", heading, re.I) and not body.lstrip().startswith("**Historical:")
    ]
    recovery = "Refresh ADR-0019 and the fallback together with /model-roster"
    assert records, recovery
    heading, body = records[-1]
    assert re.findall(r"\bSDK\s+`?([0-9][\w.+-]*)", heading) == [pin], recovery
    stamps = re.findall(r"""CLI_VERSION\s*=\s*["']([^"']+)["']""", body)
    assert stamps == [_MODEL_ROSTER["cli_version"]], recovery
    digest = hashlib.sha256(json.dumps(_MODEL_ROSTER, sort_keys=True).encode()).hexdigest()
    assert re.findall(r"^Roster SHA-256: `([^`]+)`", body, re.M) == [digest], recovery


def test_the_in_language_roster_stamp_tracks_the_fixture_it_restates() -> None:
    """The **Run readback** reads the stamp; the fixture is not packaged (#410).

    ``conformance/`` ships with the repository, not with an installed
    distribution, so a Run that reported the stamp by loading the fixture would
    report nothing wherever the kit is actually installed —
    ``MODEL_ROSTER_CLI_VERSION`` restates it in-language for the same reason
    ``MODEL_REASONING_EFFORTS`` restates the roster itself.

    Restating is duplicating, and this is the assertion that makes the
    duplicate safe: the stamp is the version every gate verdict in a Run was
    reached against, so one moved without the other would make the readback
    report the divergence of some third binary that exists nowhere.
    """
    assert config_module.MODEL_ROSTER_CLI_VERSION == _MODEL_ROSTER["cli_version"]


def test_the_roster_preserves_compatibility_efforts_alongside_pinned_models() -> None:
    """A pinned-harness refresh does not erase saved Config's compatibility rows.

    ADR-0019 recorded that CLI ``1.0.67`` lacked the later Gemini capabilities.
    CLI ``1.0.112`` verified the current observed rows. The upgrade account did
    not list the earlier Gemini models, so those rows are retained compatibility
    data, not a live capture.
    """
    roster = _MODEL_ROSTER["roster"]
    assert "minimal" in roster["gemini-3.5-flash"]
    assert "minimal" in roster["gemini-3.6-flash"]
    assert "max" in roster["gpt-6-astra"]
    assert "gemini-3.8-flash" not in roster


def test_the_roster_fixture_pins_the_context_tier_half_of_the_roster() -> None:
    """Tier capability lives **on** the roster, not in a parallel table (ADR-0017).

    One lockstep point with the live catalog, not two. ADR-0017 requires a
    pinned-harness capture before a tier row is added. The CLI ``1.0.112``
    capture lists Opus 5.5 and Astra with long context and both MAI Code 2
    models with only the default tier. Effort-only compatibility rows have
    no tier claim.
    """
    tiers = {
        model: frozenset(offered)
        for model, offered in _MODEL_ROSTER["context_tiers"].items()
    }
    assert tiers == MODEL_CONTEXT_TIERS
    assert set(tiers) <= set(_MODEL_ROSTER["roster"])
    assert all(offered <= CONTEXT_TIERS for offered in tiers.values())
    for relisted in ("claude-opus-5.5", "gpt-6-astra"):
        assert tiers[relisted] == frozenset({"default", "long_context"})
    assert tiers["mai-code-2-flash"] == frozenset({"default"})
    for unlisted in (
        "claude-opus-5", "claude-opus-4.8", "claude-opus-4.7", "gpt-5.5",
        "gpt-5.4", "gpt-5.4-mini", "gpt-5-mini", "grok-4.5", "gpt-5.6-terra",
    ):
        assert unlisted not in tiers


_EFFORT_GATE = _load_fixture("effort-gate.json")


@pytest.mark.parametrize(
    "case",
    _EFFORT_GATE["cases"],
    ids=lambda case: case["id"],
)
def test_effort_gate_fixture(case: dict[str, Any]) -> None:
    gated = gate_reasoning_effort(case["model"], case["effort"])
    assert gated.model == case["expected_model"]
    assert gated.effort == case["expected_effort"]
    assert (gated.warning is not None) is case["warns"]


_ROUTING_RESOLUTION = _load_fixture("routing-resolution.json")


@pytest.mark.parametrize(
    "case",
    _ROUTING_RESOLUTION["cases"],
    ids=lambda case: case["id"],
)
def test_routing_resolution_fixture(case: dict[str, Any]) -> None:
    routing = {
        key: (entry["model"], entry["effort"]) for key, entry in case["routing"].items()
    }
    config = RunConfig(
        model=case["default"]["model"],
        reasoning_effort=case["default"]["effort"],
        routing=routing,
        context_tier=case.get("context_tier", "default"),
        route_policy=RoutePolicy.parse(case.get("route_policy")),
        routing_suppressed=case.get("routing_suppressed", False),
    )
    warnings: list[str] = []
    escalated = case.get("escalated")
    elected = case.get("dynamic_route")
    result = resolve_iteration_model(
        config,
        case["labels"],
        warn=warnings.append,
        lifecycle_position=RoutingLifecyclePosition(
            case["expected"]["lifecycle_position"]
        ),
        escalated_pair=(
            None
            if escalated is None
            else (escalated["model"], escalated["effort"])
        ),
        dynamic_route=(
            None
            if elected is None
            else (elected["model"], elected["effort"], elected["context_tier"])
        ),
    )

    assert result.model == case["expected"]["model"]
    assert result.reasoning_effort == case["expected"]["effort"]
    assert result.context_tier == case["expected"]["context_tier"]
    assert result.source.value == case["expected"]["source"]
    assert list(result.task_type_keys) == case["expected"]["task_type_keys"]
    assert [warning.value for warning in result.gate_warnings] == case["expected"][
        "gate_warnings"
    ]
    assert result.lifecycle_position.value == case["expected"]["lifecycle_position"]
    assert bool(warnings) is case["warns"]


def test_routing_resolution_fixture_pins_the_closed_source_vocabulary() -> None:
    """Every Runner imports the same source names instead of minting its own."""
    assert [source.value for source in RoutingSource] == _ROUTING_RESOLUTION[
        "routing_sources"
    ]

    exercised = {
        case["expected"]["source"] for case in _ROUTING_RESOLUTION["cases"]
    }
    assert exercised == set(_ROUTING_RESOLUTION["routing_sources"])


_ROUTING_PRECEDENCE = _ROUTING_RESOLUTION["precedence_cases"]


@pytest.mark.parametrize(
    "case",
    _ROUTING_PRECEDENCE,
    ids=lambda case: case["id"],
)
def test_routing_precedence_fixture(case: dict[str, Any], monkeypatch) -> None:
    """The **Measured routing** tier sits below global **Config** (#361, ADR-0028).

    Drives the production Config resolver, so the fixture pins the chain a Run
    actually walks — CLI flag > env > project > global > **measured** > built-in
    default — rather than a restatement of it. Every case declares the roster it
    runs against and names only synthetic models (ADR-0019's fixture correction),
    so a vendor catalogue change cannot silently invalidate a precedence test.

    A measured entry may declare ``"status": "provisional"`` — a pair in force
    that nobody measured (#376, ADR-0030). It routes exactly as a measured one
    does, so precedence is unchanged; what a case pins through ``expected_tiers``
    is that it is *attributed* apart, because an unmeasured pair must look
    unmeasured.
    """
    roster = {
        model: frozenset(efforts) for model, efforts in case["roster"].items()
    }
    monkeypatch.setattr(config_module, "MODEL_REASONING_EFFORTS", roster)
    # The case declares the roster it runs against, so the harness-aware
    # supported set is pinned to it too (ADR-0019 amendment): neither a vendor
    # catalogue change nor this machine's observed-roster cache may reach a
    # precedence case.
    monkeypatch.setattr(
        cli_module, "supported_models", lambda *_args, **_kwargs: frozenset(roster)
    )

    def _table(entries: Mapping[str, Any]) -> dict[str, Any]:
        return {"routing": dict(entries)} if entries else {}

    override = case.get("override", {})
    argv = (
        [f"--{override['flag'].replace('_', '-')}", override["value"]]
        if "flag" in override
        else []
    )
    env = {override["env"]: override["value"]} if "env" in override else {}

    warnings: list[str] = []
    resolved = cli_module.resolve_config(
        cli_module.build_parser().parse_args(argv),
        env,
        project=_table(case["project"]),
        global_=_table(case["global"]),
        measured={
            key: (entry["model"], entry["effort"])
            for key, entry in case["measured"].items()
        },
        measured_provisional=frozenset(
            key
            for key, entry in case["measured"].items()
            if entry.get("status", "measured") == "provisional"
        ),
        warn=warnings.append,
    )

    assert dict(resolved.run.routing) == {
        key: (entry["model"], entry["effort"])
        for key, entry in case["expected"].items()
    }
    if "expected_tiers" in case:
        assert {
            key: str(tier) for key, tier in resolved.routing_provenance.items()
        } == case["expected_tiers"]
    # The declared roster is load-bearing, not decorative: every model these
    # cases name is on it, so the off-roster typo-catch advisory stays silent.
    assert [w for w in warnings if "not in the kit's supported set" in w] == []


def test_routing_precedence_fixture_pins_the_provisional_measured_state() -> None:
    """The measured tier's fixture covers the fourth status (#376), not only three.

    A schema state no fixture exercises is a state the family gate cannot see —
    the same gap ADR-0028 closed by adding measured cases here in the first place.
    """
    provisional = [
        case
        for case in _ROUTING_PRECEDENCE
        if any(
            entry.get("status") == "provisional"
            for entry in case["measured"].values()
        )
    ]
    assert provisional, "no precedence case exercises a provisional measured entry"
    for case in provisional:
        assert "expected_tiers" in case, case["id"]
        # Whatever else a case pins, none of its provisional keys may be
        # attributed to the measured tier.
        for key, entry in case["measured"].items():
            if entry.get("status") == "provisional":
                assert case["expected_tiers"].get(key) != "measured", case["id"]


def test_routing_precedence_fixture_names_no_real_model() -> None:
    """A behavioural fixture that names a live model is a vendor-timed failure.

    ADR-0019 corrected ``effort-gate.json`` for exactly this; the precedence
    cases are born correct rather than corrected later, and this pins it.
    """
    for case in _ROUTING_PRECEDENCE:
        declared = set(case["roster"])
        assert declared and not (declared & set(MODEL_REASONING_EFFORTS)), case["id"]
        for tier in ("measured", "global", "project"):
            for entry in case[tier].values():
                assert entry["model"] in declared, case["id"]


def test_dashboard_fixture_pins_unavailable_capability_semantics() -> None:
    """The fixture separates an unavailable measurement from an observed none.

    A native Orchestrator declares token, Context-fill, Skill, and Cost
    telemetry unavailable in its Run-start capability manifest and sends those
    normalized measurements as ``null``. The semantic view must project them as
    unknown while the counters it *can* observe stay exact, and while the
    SDK-backed baseline case keeps its observed-empty ``[]`` Skills list.
    """
    baseline = _dashboard_case("baseline-closed-iteration")
    native = _dashboard_case("native-orchestrator-unavailable-capabilities")

    capabilities = native["events"][0]["insight_capabilities"]
    # Exactly the family contract's native-Orchestrator manifest.
    assert capabilities == _native_run_start_manifest()
    assert set(capabilities) == set(
        _EVENT_SCHEMA["insight_capabilities"]["names"]
    ) | set(_EVENT_SCHEMA["insight_capabilities"]["run_scoped"]["names"])
    assert capabilities["token_usage"] is False
    assert capabilities["context_window"] is False
    assert capabilities["skill_consultation"] is False
    assert capabilities["cost"] is False
    # Two facts, not one: a port that cannot report Cost also resolves no
    # **Rate card**, and it says so rather than going silent (#334).
    assert capabilities["rate_card"] is False
    assert native["events"][0]["rate_card"] is None

    # A half-hour display zone proves localization is a real conversion rather
    # than an hour-granular offset.
    assert native["inputs"]["local_utc_offset_minutes"] == 330

    live, final = native["snapshots"]
    assert live["expected"]["dashboard"]["header"]["context_fill"] == {
        "availability": "unavailable",
        "current_tokens": None,
        "token_limit": None,
        "percentage": None,
        "effective_target_tokens": None,
        "effective_ceiling_tokens": None,
    }
    # Queue ordering: the active issue first, then queued, then history.
    assert [row["status"] for row in live["expected"]["dashboard"]["queue"]["rows"]] == [
        "active",
        "queued",
    ]
    expected = final["expected"]
    assert [row["status"] for row in expected["dashboard"]["queue"]["rows"]] == [
        "queued",
        "closed",
    ]

    closed_row = expected["dashboard"]["queue"]["rows"][1]
    assert closed_row["issue"] == 7
    # Unavailable Consumption stays unknown; Iters and Active time do not.
    assert closed_row["tokens_in"] is None
    assert closed_row["tokens_out"] is None
    assert closed_row["credits"] is None
    assert closed_row["iteration_count"] == 2
    assert closed_row["active_seconds"] == 48.0

    summary_rows = expected["dashboard"]["summary"]["rows"]
    breakdown = expected["drill_in"]["iteration_breakdown"]["rows"]
    # The Iteration breakdown is the same contribution set counted by Iters.
    assert len(summary_rows) == len(breakdown) == closed_row["iteration_count"]
    for row in summary_rows:
        for unavailable in (
            "model",
            "tokens_in",
            "tokens_out",
            "observed_tokens",
            "credits",
            "premium_requests",
            "tool_count",
            "skill_call_count",
            "skills_consulted",
            "peak_context_window",
        ):
            assert row[unavailable] is None, unavailable
    # Observed counters stay exact, including an observed zero.
    assert [(row["commits"], row["auto_closures"], row["pr_advances"]) for row in summary_rows] == [
        (2, 0, 1),
        (1, 1, 0),
    ]
    assert [(row["outcome"], row["duration_seconds"]) for row in breakdown] == [
        ("advanced", 29),
        ("closed", 19),
    ]
    assert all(
        row["consumption"]
        == {
            "model": None,
            "tokens_in": None,
            "tokens_out": None,
            "cache_read": None,
            "cache_write": None,
        }
        for row in breakdown
    )

    # Observed-empty is not unavailable: the SDK-backed case keeps `[]`.
    baseline_summary = baseline["snapshots"][-1]["expected"]["dashboard"]["summary"]
    assert baseline_summary["rows"][0]["skills_consulted"] == []
    assert baseline_summary["rows"][0]["tool_count"] == 0


_SKILL_POLICY = _load_fixture("skill-policy.json")

_SKILL_POLICY_ERRORS: Mapping[str, type[SkillPolicyResolutionError]] = {
    "inventory_unavailable": SkillInventoryUnavailable,
    "missing_enabled_skills": MissingEnabledSkills,
    "missing_required_skills": MissingRequiredSkills,
    "untracked_project_skills": UntrackedProjectSkills,
}


def _skill_policy_catalog(case: Mapping[str, Any]) -> SkillCatalog:
    fixture = case["catalog"]
    return SkillCatalog(
        winners={
            winner["name"]: SkillCatalogWinner(
                name=winner["name"],
                source_kind=winner["source_kind"],
            )
            for winner in fixture["winners"]
        },
        inventory_available=fixture.get("inventory_available", True),
    )


def _skill_policy_inputs(case: Mapping[str, Any]) -> SkillPolicyInputs:
    fixture = case["inputs"]

    def scope(key: str) -> SkillPolicyInput:
        entry = fixture.get(key)
        if entry is None:
            return SkillPolicyInput()
        return SkillPolicyInput(present=True, names=tuple(entry))

    return SkillPolicyInputs(
        project=scope("project"),
        global_=scope("global"),
        environment=scope("environment"),
        enable_skills=frozenset(fixture.get("enable_skills", ())),
        disable_skills=frozenset(fixture.get("disable_skills", ())),
    )


@pytest.mark.parametrize(
    "case",
    _SKILL_POLICY["resolution_cases"],
    ids=lambda case: case["id"],
)
def test_skill_policy_resolution_fixture(case: dict[str, Any]) -> None:
    """Every policy case runs through the production resolver, not a restatement."""
    kwargs: dict[str, Any] = {
        "catalog": _skill_policy_catalog(case),
        "required_skills": tuple(case["required_skills"]),
        "legacy_denied": tuple(case.get("legacy_denied", ())),
        "tracked_project_skills": tuple(
            winner["name"]
            for winner in case["catalog"]["winners"]
            if winner.get("tracked", False)
        ),
    }
    if "fallback" in case:
        kwargs["fallback"] = SkillPolicyFallback(case["fallback"])

    if "expected_error" in case:
        expected = _SKILL_POLICY_ERRORS[case["expected_error"]]
        with pytest.raises(expected) as raised:
            resolve_skill_policy(_skill_policy_inputs(case), **kwargs)
        assert list(raised.value.names) == case["expected_error_names"]
        return

    policy = resolve_skill_policy(_skill_policy_inputs(case), **kwargs)
    expected = case["expected"]
    assert policy.base_scope.value == expected["base_scope"]
    assert list(policy.enabled) == expected["enabled"]
    assert list(policy.required) == expected["required"]
    assert list(policy.legacy_denied) == expected["legacy_denied"]
    assert dict(policy.source_kinds) == expected["source_kinds"]
    assert (
        policy.fallback.value if policy.fallback is not None else None
    ) == expected["fallback"]


@pytest.mark.parametrize(
    "case",
    _SKILL_POLICY["startup_cases"],
    ids=lambda case: case["id"],
)
def test_skill_policy_startup_fixture(case: dict[str, Any]) -> None:
    """Absent Config and a Config that predates the key are different answers.

    Both currently resolve to the Minimal Skill policy, so the resolver cannot
    tell them apart; the classifier is where the family draws the line that
    decides whether a Run offers a one-time migration.
    """
    state = classify_skill_policy_startup(
        _skill_policy_inputs(case),
        config_present=case["config_present"],
    )
    assert state.value == case["expected"]


@pytest.mark.parametrize(
    "case",
    _SKILL_POLICY["event_payload_cases"],
    ids=lambda case: case["id"],
)
def test_skill_policy_event_payload_fixture(case: dict[str, Any], tmp_path: Path) -> None:
    """The redacted audit projection is built from the frozen Run policy itself."""
    resolution = next(
        entry
        for entry in _SKILL_POLICY["resolution_cases"]
        if entry["id"] == case["resolution_case"]
    )
    catalog = _skill_policy_catalog(resolution)
    policy = resolve_skill_policy(
        _skill_policy_inputs(resolution),
        catalog=catalog,
        required_skills=tuple(resolution["required_skills"]),
        fallback=SkillPolicyFallback(resolution.get("fallback", "minimal")),
        legacy_denied=tuple(resolution.get("legacy_denied", ())),
        tracked_project_skills=tuple(
            winner["name"]
            for winner in resolution["catalog"]["winners"]
            if winner.get("tracked", False)
        ),
    )
    preflight = RunSkillPreflight(
        exposure=SkillExposure(policy=policy, catalog=catalog, directory=tmp_path),
        migration_warning=case["migration_warning"],
    )

    payload = preflight.event_payload
    assert payload == case["expected_payload"]
    assert list(payload) == sorted(payload), "payload keys are emitted sorted"
    # Dict equality above is order-blind, and `source_kinds` is the one nested
    # object here: without this, a projection that emitted discovery order would
    # still pass while producing a line no other Run could reproduce byte for byte.
    assert list(payload["source_kinds"]) == sorted(payload["source_kinds"])
    contract = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_SKILL_POLICY_RESOLVED
    ]
    assert sorted(payload) == contract["required_when_present"]
    for projection in contract["sorted_projections"]:
        assert list(payload[projection]) == sorted(payload[projection]), projection
        # The fixture is what the native ports copy, so an unsorted expectation
        # would teach them the wrong lesson even while Python stayed correct.
        expected_projection = case["expected_payload"][projection]
        assert list(expected_projection) == sorted(expected_projection), projection


def test_skill_policy_event_payload_carries_no_filesystem_location() -> None:
    """A Skill is identified by canonical name, so no path can reach the replay log.

    ``SkillCatalogWinner`` knows the absolute ``path`` a Skill was resolved from
    and the exposure knows the Run-scoped directory it was copied into. Neither
    is a policy identity, and both would leak an operator's home directory into
    a shared replay log, so the projection must reduce to names and source kinds.
    """
    home = Path("/Users/operator/.copilot/skills/tdd")
    catalog = SkillCatalog(
        winners={
            "tdd": SkillCatalogWinner(
                name="tdd",
                source_kind="personal",
                description="Test-driven development",
                path=home,
            )
        }
    )
    policy = resolve_skill_policy(
        SkillPolicyInputs(global_=SkillPolicyInput(present=True, names=("tdd",))),
        catalog=catalog,
        required_skills=("tdd",),
    )
    payload = RunSkillPreflight(
        exposure=SkillExposure(
            policy=policy,
            catalog=catalog,
            directory=Path("/tmp/run-workspace/exposure"),
        ),
        migration_warning=False,
    ).event_payload

    rendered = json.dumps(payload)
    assert str(home) not in rendered
    assert "/Users/" not in rendered
    assert "exposure" not in rendered


def test_skill_policy_fixture_exercises_every_scope_fallback_and_failure() -> None:
    """A new resolution outcome cannot land with no case pinning it.

    The parametrized cases prove the outcomes the fixture *names*; this proves
    the fixture names them all. Without it a fifth validation failure — or a
    third fallback reason — could ship green, and the ports built against this
    suite would inherit a hole rather than a contract.
    """
    cases = _SKILL_POLICY["resolution_cases"]
    assert {case["expected"]["base_scope"] for case in cases if "expected" in case} == {
        scope.value for scope in SkillPolicyScope
    }
    assert {case["expected"]["fallback"] for case in cases if "expected" in case} == {
        None,
        *(reason.value for reason in SkillPolicyFallback),
    }
    assert {
        case["expected_error"] for case in cases if "expected_error" in case
    } == set(_SKILL_POLICY_ERRORS)
    assert set(_SKILL_POLICY_ERRORS.values()) == {
        subclass
        for subclass in SkillPolicyResolutionError.__subclasses__()
    }
    assert {case["expected"] for case in _SKILL_POLICY["startup_cases"]} == {
        state.value for state in SkillPolicyStartupState
    }
    assert set(_SKILL_POLICY["source_kinds"]) >= {
        winner["source_kind"]
        for case in cases
        for winner in case["catalog"]["winners"]
    }


def test_run_skill_policy_and_iteration_consultation_stay_separate_facts() -> None:
    """Availability is Run-level; consultation is per-Iteration observed behaviour.

    Deriving either from the other would be the cheap mistake: a Run that
    *enabled* six Skills and consulted one is not a Run that consulted six, and
    an Iteration that consulted a Skill proves nothing about the boundary the
    next Iteration inherits. The two fixtures therefore share no seam, and this
    pins that they disagree freely.
    """
    catalog = SkillCatalog(
        winners={
            name: SkillCatalogWinner(name=name, source_kind="packaged")
            for name in ("code-review", "prototype", "tdd")
        }
    )
    policy = resolve_skill_policy(
        SkillPolicyInputs(
            global_=SkillPolicyInput(
                present=True, names=("code-review", "prototype", "tdd")
            )
        ),
        catalog=catalog,
        required_skills=("tdd",),
    )
    payload = RunSkillPreflight(
        exposure=SkillExposure(
            policy=policy, catalog=catalog, directory=Path("/tmp/exposure")
        ),
        migration_warning=False,
    ).event_payload

    summary = RunSummary(denomination=BilledCreditsDenomination())
    snap = summary.on_iteration_start(iter_num=1)
    summary.record_tool_call(tool_name="skill", arguments={"skill": "tdd"})

    # Available but never consulted; consulted is a strict subset here and need
    # not be one at all — the policy payload is unchanged by either.
    assert payload["enabled"] == ["code-review", "prototype", "tdd"]
    assert sorted(snap.skills_consulted) == ["tdd"]
    assert snap.skill_count == 1


def test_skill_policy_fixture_declares_no_vocabulary_of_its_own() -> None:
    """§17.1 says the vocabularies are *exact*, so the fixture cannot invent one.

    ``source_kind`` is the one catalog fact the redacted audit projection
    carries besides the name, and the native ports copy this fixture to learn
    it. A fixture free to declare a kind — or a startup state, or a fallback
    reason — Python never resolves would teach a port to expect a value the
    reference Orchestrator cannot produce. The parametrized cases prove the
    values the fixture *uses*; this proves the values it *declares*.
    """
    assert set(_SKILL_POLICY["source_kinds"]) == set(SKILL_SOURCE_KINDS)
    assert set(_SKILL_POLICY["startup_states"]) == {
        state.value for state in SkillPolicyStartupState
    }
    assert set(_SKILL_POLICY["fallback_reasons"]) == {
        reason.value for reason in SkillPolicyFallback
    }


def _resolved_skill_policy_inputs(
    argv: list[str] | None = None,
    *,
    env: dict[str, str] | None = None,
    project: dict[str, Any] | None = None,
) -> SkillPolicyInputs:
    """Drive the production Config resolver the way ``main`` does."""
    return cli_module.resolve_config(
        cli_module.build_parser().parse_args(argv or []),
        env or {},
        project=project or {},
        global_={},
        warn=lambda _message: None,
    ).run.skill_policy


@pytest.mark.parametrize("surface", _SKILL_POLICY["native_transition"]["policy_surfaces"])
def test_every_declared_policy_surface_is_one_python_actually_honours(
    surface: str,
) -> None:
    """The fail-closed list is only safe if these are the real surface names.

    #233/#234 make the shell and PowerShell Orchestrators abort when they detect
    any of these, so a stale name here would be a port failing closed on a
    surface that no longer exists while ignoring the one that replaced it. Each
    is therefore supplied to the production Config resolver and must arrive.
    """
    supplied = {
        "GIT_LOOPY_ENABLED_SKILLS": lambda: _resolved_skill_policy_inputs(
            env={surface: "tdd"}
        ),
        "--enable-skill": lambda: _resolved_skill_policy_inputs([surface, "tdd"]),
        "--disable-skill": lambda: _resolved_skill_policy_inputs([surface, "tdd"]),
        "enabled_skills": lambda: _resolved_skill_policy_inputs(
            project={surface: ["tdd"]}
        ),
    }[surface]()

    observed = {
        "GIT_LOOPY_ENABLED_SKILLS": supplied.environment.present,
        "--enable-skill": "tdd" in supplied.enable_skills,
        "--disable-skill": "tdd" in supplied.disable_skills,
        "enabled_skills": supplied.project.present,
    }
    assert observed[surface], f"{surface} did not reach the resolved Skill policy"
    # A surface that also lit up every *other* input would make the fail-closed
    # detection meaningless, so the detection must be surface-specific.
    assert [name for name, seen in observed.items() if seen] == [surface]


def test_native_transition_partitions_the_declared_runner_family() -> None:
    """Every family member is either resolving a policy or failing closed.

    The Python-first transition (§17.6) is only safe while the set of ports that
    *ignore* a configured policy is empty. Deriving both lists from the same
    roster the Event-schema fixture declares means a fourth Orchestrator cannot
    join the family and silently be neither — which is exactly the state that
    would run an agent with a wider capability set than the operator configured.
    """
    transition = _SKILL_POLICY["native_transition"]
    family = set(_EVENT_SCHEMA["insight_capabilities"]["orchestrators"])
    implemented = set(transition["implemented"])
    fail_closed = set(transition["fail_closed"])

    assert implemented | fail_closed == family
    assert implemented & fail_closed == set()
    assert "python" in implemented, "the reference Orchestrator resolves the policy"


def test_a_run_supplying_no_policy_surface_records_none_of_them() -> None:
    """The fail-closed ports need a negative case, or aborting is unfalsifiable.

    A port that aborted on *every* Run would satisfy "abort when you detect a
    policy surface" while making the Orchestrator unusable, so the contract's
    detection has to be able to say no.
    """
    inputs = _resolved_skill_policy_inputs()

    assert not inputs.project.present
    assert not inputs.global_.present
    assert not inputs.environment.present
    assert not inputs.enable_skills
    assert not inputs.disable_skills


_CONTRACT_VERSION_LINE = re.compile(
    r"^\*\*Contract version:\*\*\s+(?P<version>\d+\.\d+)", re.MULTILINE
)


def _written_contract_text() -> str:
    """The written Wrapper contract, or a skip on an installed-wheel run."""
    for parent in Path(__file__).resolve().parents:
        contract = parent / "docs" / "wrapper-contract.md"
        if contract.is_file():
            return contract.read_text(encoding="utf-8")
    pytest.skip("written contract not found (installed-wheel run)")


def _written_contract_version() -> str:
    """The Wrapper contract version the written contract declares."""
    match = _CONTRACT_VERSION_LINE.search(_written_contract_text())
    assert match is not None, "the contract declares no Contract version"
    return match["version"]


def _version_tuple(version: str) -> tuple[int, ...]:
    """A dotted contract version as a comparable tuple of its parts."""
    return tuple(int(part) for part in version.split("."))


def _declared_fixture_contract_versions() -> dict[str, str]:
    """Every fixture's declared Wrapper contract version, by file name."""
    declared: dict[str, str] = {}
    for path in sorted(CONFORMANCE_DIR.glob("*.json")):
        fixture = json.loads(path.read_text(encoding="utf-8"))
        version = fixture.get("wrapper_contract_version") or fixture.get(
            "contract_version"
        )
        if version is not None:
            declared[path.name] = version
    return declared


_FIXTURE_CLAIMS_FILENAME = "fixture-claims.json"
_FIXTURE_CLAIM_MEMBERS = ("python", "shell", "powershell", "rust")
_FIXTURE_CLAIM_KINDS = frozenset(
    {"claimed", "waived_out_of_scope", "waived_owed"}
)


def _assert_fixture_claims_are_complete(
    conformance_dir: Path, manifest: Mapping[str, Any]
) -> None:
    """Assert the Fixture-claim register accounts for the fixture directory."""
    assert manifest.get("schema_version") == 1
    assert re.fullmatch(r"\d+\.\d+", str(manifest.get("contract_version")))
    assert manifest["members"] == list(_FIXTURE_CLAIM_MEMBERS)

    fixture_names = {
        path.name
        for path in conformance_dir.glob("*.json")
        if path.name != _FIXTURE_CLAIMS_FILENAME
    }
    claims = manifest.get("fixtures")
    assert isinstance(claims, Mapping)
    assert fixture_names == set(claims), (
        "fixture claims do not match the Conformance directory: "
        f"missing={sorted(fixture_names - set(claims))}, "
        f"unknown={sorted(set(claims) - fixture_names)}"
    )

    for fixture_name, member_claims in claims.items():
        assert isinstance(member_claims, Mapping), (
            f"{fixture_name} does not account for every Runner-family member"
        )
        assert set(member_claims) == set(_FIXTURE_CLAIM_MEMBERS), (
            f"{fixture_name} does not account for every Runner-family member"
        )
        for member, claim in member_claims.items():
            assert isinstance(claim, Mapping), (
                f"{fixture_name}/{member} is not a Fixture claim or waiver"
            )
            kind = claim.get("kind")
            assert kind in _FIXTURE_CLAIM_KINDS, (
                f"{fixture_name}/{member} has an unknown Fixture-claim kind"
            )
            reason = claim.get("reason")
            assert isinstance(reason, str) and reason.strip(), (
                f"{fixture_name}/{member} has no reason"
            )
            if kind == "waived_owed":
                issue = claim.get("issue")
                assert isinstance(issue, int) and issue > 0, (
                    f"{fixture_name}/{member} owes a tracking issue"
                )
            else:
                assert "issue" not in claim, (
                    f"{fixture_name}/{member} has an issue without owed work"
                )


def test_fixture_claims_gate_discovers_an_unaccounted_fixture(tmp_path: Path) -> None:
    """A fixture added to disk cannot bypass the family-accounting ratchet."""
    (tmp_path / "added-after-manifest.json").write_text("{}\n", encoding="utf-8")

    with pytest.raises(AssertionError, match="added-after-manifest.json"):
        _assert_fixture_claims_are_complete(
            tmp_path,
            {
                "schema_version": 1,
                "contract_version": "2.0",
                "members": ["python", "shell", "powershell", "rust"],
                "fixtures": {},
            },
        )


def test_fixture_claims_gate_rejects_a_waiver_without_a_reason(tmp_path: Path) -> None:
    """A waiver records the decision behind it rather than silent missing work."""
    (tmp_path / "waived-fixture.json").write_text("{}\n", encoding="utf-8")
    claims = {
        member: {"kind": "claimed", "reason": "test fixture"}
        for member in _FIXTURE_CLAIM_MEMBERS
    }
    claims["rust"] = {"kind": "waived_out_of_scope", "reason": ""}

    with pytest.raises(AssertionError, match="waived-fixture.json/rust has no reason"):
        _assert_fixture_claims_are_complete(
            tmp_path,
            {
                "schema_version": 1,
                "contract_version": "2.0",
                "members": list(_FIXTURE_CLAIM_MEMBERS),
                "fixtures": {"waived-fixture.json": claims},
            },
        )


def test_fixture_claims_manifest_accounts_for_the_conformance_directory() -> None:
    """The Integration gate accepts only a complete family decision register."""
    _assert_fixture_claims_are_complete(
        CONFORMANCE_DIR, _load_fixture(_FIXTURE_CLAIMS_FILENAME)
    )


def test_no_fixture_claims_a_contract_version_the_contract_has_not_reached() -> None:
    """AC3's together-bump is mechanical, not a reviewer's memory.

    A fixture declares the contract version its decision last changed at, so an
    old fixture legitimately sits below the current one. What is never
    legitimate is a fixture *ahead* of the written contract: that is a decision
    pinned against a contract nobody can read, and the ports built from it would
    be conforming to a version that does not exist.
    """
    written = _written_contract_version()
    ceiling = _version_tuple(written)

    ahead = {
        name: version
        for name, version in _declared_fixture_contract_versions().items()
        if _version_tuple(version) > ceiling
    }
    assert ahead == {}, f"fixtures ahead of written contract {written}: {ahead}"


def test_bumping_the_contract_requires_bumping_an_affected_fixture() -> None:
    """The other half: a version the written contract reached alone changed nothing.

    Contract 1.4 exists because closed-world Skill policy became a family
    requirement. If no fixture pins it, the bump is prose — every Orchestrator
    stays green while implementing 1.3, which is the drift ADR-0013's fixture
    backbone exists to prevent.
    """
    written = _written_contract_version()
    declared = _declared_fixture_contract_versions()

    assert written in declared.values(), (
        f"no Conformance fixture pins contract {written}; "
        f"declared versions are {sorted(set(declared.values()))}"
    )


def test_the_python_capability_manifest_declares_the_written_contract() -> None:
    """A runtime capability answer is the contract a caller is actually offered.

    The published Wrapper contract version is what a Skill negotiates against, so
    a stale constant here would advertise a contract the Orchestrator no longer
    implements — the one drift a fixture comparison cannot catch, because both
    sides of that comparison are data.
    """
    assert version_module.WRAPPER_CONTRACT_VERSION == _written_contract_version()


def test_the_contract_distinguishes_producer_and_consumer_stream_obligations() -> None:
    """A distribution list obliges each role without making the Dashboard an emitter."""
    contract = " ".join(_written_contract_text().split())

    assert "producer" in contract
    assert "drive the stream through its own production serializer" in contract
    assert "match the pinned lines" in contract
    assert "consumer" in contract
    assert "fold the stream without diagnostics" in contract
    assert "three Orchestrator suites" in contract
    assert "unchanged" in contract


def _selection_order_section() -> str:
    """The written §3.2, so a coincidence elsewhere in the contract cannot pass."""
    contract = _written_contract_text()
    return contract.split("### 3.2 Selection order", 1)[1].split("\n## ", 1)[0]


def test_the_contract_records_that_selection_order_is_part_of_it() -> None:
    """Selection order is a contract term, not each member's own sort (#391).

    Three Orchestrators that agree on eligibility and disagree on which eligible
    issue comes first pick different work from identical input. Before ADR-0032
    the order was ``gh``'s undeclared default, which is precisely a decision no
    contract stated — so the section existing at all is the thing to pin.
    """
    section = _selection_order_section()

    assert "MUST" in section
    assert "total" in section
    assert f"`{LABEL_PRIORITY}`" in section
    assert "created_at" in section


def test_the_contract_names_the_ordering_fixture_that_pins_it() -> None:
    """§3.2 is the only place a future port learns which fixture pins the order.

    Derived from the fixture actually on disk rather than restated, so renaming
    the file fails here instead of leaving the contract naming nothing.
    """
    assert ISSUE_ORDERING_FIXTURE.is_file()
    assert ISSUE_ORDERING_FIXTURE.name in _selection_order_section()


def test_the_contract_classifies_every_timestamp_defect() -> None:
    """A defect a reader cannot classify is a defect with no rule.

    The vocabulary is closed and each member reports one of it, so a port that
    met a third value would have to invent a rule. Iterating the enum means a
    new defect cannot be added without the contract describing it.
    """
    section = _selection_order_section()

    for defect in TimestampDefect:
        assert f"`{defect.value}`" in section, (
            f"§3.2 does not describe the {defect.value} timestamp defect"
        )


def test_the_contract_states_that_ordering_never_changes_eligibility() -> None:
    """**Priority** reorders work; it does not change what is eligible (ADR-0032).

    Left implied, the first port to implement §3.2 could reasonably read a
    Priority label as a reason to admit an issue the discriminator rejected —
    which would make a label a way past the AFK-ready bar.
    """
    section = _selection_order_section()

    assert "without changing eligibility" in section
    assert "ready-for-agent" in section
    assert "parallel-safe" in section


def test_the_contract_forbids_ordering_by_task_type() -> None:
    """A **Task type** selects a **Routed pair** and nothing else (`GLOSSARY.md`).

    ADR-0032 rejected ``(task_type_rank, created_at)`` twice over — it relocates
    starvation to the bottom tier, and the glossary already forbids it. Stating
    the rejection is what stops a port from re-deriving the rejected design.
    """
    section = _selection_order_section()

    assert "Task type" in section
    assert "MUST NOT affect the order" in section


def test_the_contract_records_the_measured_tier_in_the_precedence_chain() -> None:
    """A new precedence tier is a contract change, not a Python implementation detail.

    The chain ADR-0006 shipped gained one rung (#361, ADR-0028), and a port that
    reads only the written contract would otherwise implement the chain the
    contract still states — five tiers where the reference member has six. Pinning
    the ordered tier names means the rung cannot be described in prose that
    happens to omit it.
    """
    contract = _written_contract_text()
    chain = [
        "CLI flag",
        "env var",
        "project Config",
        "global Config",
        "**measured**",
        "built-in default",
    ]
    assert " > ".join(chain) in contract, (
        "the contract does not state the measured routing precedence chain"
    )


def test_the_contract_names_the_measured_artifact_the_code_actually_writes() -> None:
    """The port implements against the contract, not against a Python module.

    §14 is the only place a future Orchestrator can learn *which file* supplies
    the tier, so the filename is a contract term. Deriving it from
    :mod:`git_loopy.measured_routing` rather than restating it is what stops a
    rename from leaving the contract naming a file nothing writes.
    """
    contract = _written_contract_text()

    assert measured_routing_module.MEASURED_ROUTING_FILENAME in contract
    assert "committed" in contract
    assert "never hand-edited" in contract


def test_the_contract_classifies_every_measured_status() -> None:
    """A row a reader cannot classify is a row with no rule (ADR-0029, ADR-0030).

    The artifact carries four states, and two of them supply a **Routed pair**.
    An Orchestrator that meets ``provisional`` without a contract rule for it has
    to guess whether the row routes — so every status the loader can parse must
    be nameable from the contract alone.
    """
    contract = _written_contract_text()

    for status in measured_routing_module.MeasuredStatus:
        assert f"`{status.value}`" in contract, (
            f"the contract does not describe the {status.value} status"
        )


def test_the_contract_scopes_the_measured_tier_to_the_python_member() -> None:
    """An unimplemented requirement is declared, never left to implication.

    The ports implement no routing at all, so a contract that stated the measured
    tier unqualified would hold them to a tier nobody meant to impose. The
    Orchestrators the Event-schema fixture declares beside ``python`` are the set
    that must be named as not implementing it.
    """
    contract = _written_contract_text()
    ports = set(_EVENT_SCHEMA["insight_capabilities"]["orchestrators"]) - {"python"}
    assert ports, "the fixture declares no native port to scope against"

    section = contract.split("## 14. Per-issue model routing", 1)[1].split("\n## ", 1)[
        0
    ]
    assert "Python-only" in section
    for port in sorted(ports):
        assert port in section.lower(), f"§14 does not name the {port} Orchestrator"


def test_the_contract_states_a_task_type_labels_origin_is_unobservable() -> None:
    """ADR-0029 made a ``task-type:`` label machine-writable.

    Routing still reads a label and never infers from content at routing time,
    but an Orchestrator that branched on *who wrote* the label would be depending
    on a fact the tracker does not carry: a human-set and a classifier-written
    label are the same string on the same issue.
    """
    section = _written_contract_text().split("## 14. Per-issue model routing", 1)[
        1
    ].split("\n## ", 1)[0]

    assert "origin" in section
    assert "Task-type classifier" in section


def test_routing_provenance_names_the_same_later_advances_as_the_contract() -> None:
    """The fixture note and §14.4 state one fact about the two advanced fixtures.

    ``routing-resolution.json`` declared that provenance at 2.10 and moved to
    2.22 for its retry cases, then to 2.24 with the Subagent contract update.
    Its sentence about
    ``event-schema.json`` and ``dashboard-insights.json`` must name the same
    later advances the contract names, or a bump leaves the notes disagreeing,
    and the latest common advance named must be the Dashboard fixture's version.
    The headless transport's Event-only advance is recorded separately.
    """
    clause = (
        "have since advanced to 2.11 with the Run-start issue source, "
        "2.12 with Run-end refusals and 2.14 with the retirement of "
        "`wrapper.pipeline.quiescent`"
    )
    policy = " ".join(_ROUTING_RESOLUTION["static_route_notes"]["policy"].split())
    written = " ".join(_written_contract_text().split())

    assert clause in policy
    assert clause in written

    # The shared clause is a prefix, so a later advance can be added to one
    # note and not the other. Compare every advance each note names, and bind
    # the latest to the version both advanced fixtures actually declare.
    advance = re.compile(r"\b(2\.\d+) with\b")
    policy_history, anchor, _ = policy.split("carried it at 2.10", 1)[1].partition(
        "The Event fixture"
    )
    assert anchor, "routing provenance must delimit contract advances from Event revisions"
    written_history = written.split("carried it at 2.10", 1)[1].split(
        "`discriminator.json` reached", 1
    )[0]
    policy_advances = advance.findall(policy_history)
    written_advances = advance.findall(written_history)

    assert policy_advances == written_advances
    declared = _declared_fixture_contract_versions()
    latest = max(policy_advances, key=_version_tuple)
    assert declared["dashboard-insights.json"] == latest
    transport_note = _ROUTING_RESOLUTION["static_route_notes"]["session_interface_provenance"]
    assert transport_note in written
    match = re.search(r"only `event-schema.json` advances to (2\.\d+) for", transport_note)
    assert match is not None
    assert declared["event-schema.json"] == match[1]


@pytest.mark.parametrize(("fixture", "expected"), [
    ("routing-resolution.json", "2.24"),
    ("calibration-search.json", "2.5"),
])
def test_routing_and_calibration_fixtures_pin_the_contracts_that_changed_them(
    fixture: str, expected: str,
) -> None:
    """Only an affected fixture advances with its decision (§19).

    Both gained measured-tier obligations at 2.5. Routing also owns 2.9's
    staged migration and preflight deadlines, and 2.10's Python-local Dynamic
    default, no-Config refusal and exact-dimension publication, and 2.22's
    per-issue Strike accounting of its retry cases (ADR-0070); Calibration has
    not changed. Pin each decision's revision, not whichever version the header
    later reaches.
    """
    written = _written_contract_version()
    declared = _declared_fixture_contract_versions()

    # Non-vacuity: the revision these fixtures name is one the contract reached.
    assert _version_tuple(expected) <= _version_tuple(written)
    assert declared[fixture] == expected, (
        f"{fixture} declares contract {declared[fixture]}, not {expected}"
    )


def test_python_local_dynamic_default_activation_is_declared() -> None:
    """#567 activates the Python-local Dynamic default, not the other members.

    The declaration is not a substitute for the session matrices. It must
    agree with the shared no-Config refusal: absence is not a legacy session.
    """
    activation = _ROUTING_RESOLUTION["dynamic_default_activation"]
    assert activation == {
        "status": "python_local_activated",
        "shell": "deferred",
        "powershell": "deferred",
        "subagent": "not_supported",
        "integration": "not_supported",
        "remote_dynamic_election": "not_authorized",
        "event_schema_version": "1.2",
    }

    section = _written_contract_text().split("### 14.3", 1)[1].split("### 14.4", 1)[0]
    assert "Activated Python-local Dynamic default" in section
    assert "Shell and PowerShell routing remain deferred" in section
    assert "does not imply Subagent or Integration routing" in section
    assert "This is not final Dynamic-default activation." not in section

    refusal = routing_choice_refusal(
        RunConfig(
            config_absent=True,
            route_policy=RoutePolicy.UNSELECTED,
            route_policy_supplied=False,
        )
    )
    assert refusal is not None
    assert "defaults to Dynamic routing" in refusal
    assert "writes nothing" in refusal

    readme = Path(__file__).resolve().parents[1] / "README.md"
    if readme.is_file():
        text = readme.read_text(encoding="utf-8")
        assert "retains its previous path" not in text
        assert "It is opt-in, off by default" not in text


_TASK_TYPE_TAXONOMY = _ROUTING_RESOLUTION["task_type_taxonomy"]


def test_task_type_taxonomy_fixture_is_the_closed_set() -> None:
    """The seven keys are pinned language-neutrally, in presentation order (#375).

    The taxonomy is closed (Wrapper contract §14), which means the permitted keys
    are a *contract* rather than one Orchestrator's constant: a native port has
    to refuse the same values the Python reference refuses. Stating them in the
    fixture is what makes "closed" checkable from outside any one language.
    """
    assert tuple(_TASK_TYPE_TAXONOMY) == TASK_TYPE_KEYS


@pytest.mark.parametrize(
    "case",
    _ROUTING_RESOLUTION["refusal_cases"],
    ids=lambda case: case["id"],
)
def test_routing_refusal_fixture(case: dict[str, Any]) -> None:
    """An unknown ``task-type:`` key is refused, naming it and the permitted keys.

    The refusal is the load-bearing half of the closure: an unattended writer
    creates a label before attaching it, so a key that merely warned-and-defaulted
    would become a real tracker label that routes to the default forever (#375,
    ADR-0029). These cases pin that it is refused rather than absorbed — including
    where routing is suppressed run-wide, which is the one path that returns
    before consulting the routing map. Widening the return type to a **Routing
    resolution** does not widen the tracker vocabulary: a refused key never
    reaches a record, so ``defaulted_unknown_task_type_key`` names a *taxonomy*
    key the ``[routing]`` table does not configure, never an invalid one.
    """
    routing = {
        key: (entry["model"], entry["effort"]) for key, entry in case["routing"].items()
    }
    config = RunConfig(
        model=case["default"]["model"],
        reasoning_effort=case["default"]["effort"],
        routing=routing,
    )
    warnings: list[str] = []

    with pytest.raises(TaskTypeError) as refusal:
        resolve_iteration_model(config, case["labels"], warn=warnings.append)

    assert refusal.value.key == case["refused"]
    message = str(refusal.value)
    assert repr(case["refused"]) in message
    for key in _TASK_TYPE_TAXONOMY:
        assert key in message
    assert warnings == []


# ---------------------------------------------------------------------------
# The **Static route** (#560, ADR-0057)
# ---------------------------------------------------------------------------


def _harness_from_fixture(listing: list[dict[str, Any]] | None):
    """Build **Harness capabilities** from a fixture's model listing.

    ``None`` is the read that did not complete — not an empty harness. The
    distinction is the whole of the ``unverifiable`` verdict: an empty listing
    is a harness that offers nothing, and a missing one is a harness nobody
    managed to ask.
    """
    if listing is None:
        return None
    return HarnessCapabilities(
        models={
            entry["model"]: HarnessModel(
                model=entry["model"],
                eligible=entry["eligible"],
                effort_configurable=entry["efforts"] is not None,
                efforts=tuple(entry["efforts"] or ()),
                context_tiers=tuple(entry["context_tiers"]),
            )
            for entry in listing
        }
    )


@pytest.mark.parametrize(
    "case",
    _ROUTING_RESOLUTION["static_route_cases"],
    ids=lambda case: case["id"],
)
def test_static_route_fixture(case: dict[str, Any]) -> None:
    """One route, one harness, one verdict — checkable from outside any language.

    The **Static route** is the first routing decision the hardcoded roster does
    not get a vote in (ADR-0057): eligibility, the effort dial and the context
    tier all come from the authenticated harness the Run actually spawns. That
    makes these cases the only cross-member statement of *what the harness's
    answer means*, and in particular of the two distinctions a member is most
    likely to collapse — a model with no effort dial versus one whose dial
    offers the value ``none``, and a harness that answered "no" versus one that
    did not answer at all.
    """
    route = StaticRoute(
        model=case["route"]["model"],
        reasoning_effort=case["route"]["reasoning_effort"],
        context_tier=case["route"]["context_tier"],
    )
    capabilities = _harness_from_fixture(case["harness"])

    if case["verdict"] == "accepted":
        validate_static_route(route, capabilities)
        return

    with pytest.raises(StaticRouteError) as refusal:
        validate_static_route(route, capabilities)
    assert refusal.value.refusal.value == case["verdict"]


def test_the_static_route_fixture_exercises_every_refusal_it_names() -> None:
    """A vocabulary a case never reaches is a rule no port has to implement."""
    named = set(_ROUTING_RESOLUTION["static_route_refusals"])
    reached = {case["verdict"] for case in _ROUTING_RESOLUTION["static_route_cases"]}

    assert named == {refusal.value for refusal in StaticRouteRefusal}
    assert named <= reached
    assert "accepted" in reached


def test_the_static_route_fixture_names_the_policies_the_kit_can_parse() -> None:
    assert set(_ROUTING_RESOLUTION["static_route_policies"]) == {
        policy.value for policy in RoutePolicy
    }


def test_first_setup_exercises_its_declared_dynamic_readiness_refusals() -> None:
    from git_loopy.dynamic_route import RoutingUnavailableReason

    fixture = _ROUTING_RESOLUTION["first_setup"]
    reached = {
        case["expected_refusal"]["routing_reason"]
        for case in fixture["cases"]
        if "routing_reason" in case.get("expected_refusal", {})
    }
    assert reached == set(fixture["routing_refusals"])
    assert reached <= {reason.value for reason in RoutingUnavailableReason}


_DYNAMIC_RETRY = _ROUTING_RESOLUTION["dynamic_retry_cases"]

#: The one configuration every retry case is bound with. Held still on purpose:
#: what a member has to get right is the ending's *meaning*, and a fixture that
#: also varied the route would let a wrong classification pass by agreeing with
#: the wrong row.
_RESOLUTION_FOR_RETRY_CASES = RoutingResolution(
    model="synthetic-cheap-1",
    reasoning_effort="low",
    context_tier="default",
    source=RoutingSource.DYNAMIC,
    task_type_keys=("implementation",),
    gate_warnings=(),
    lifecycle_position=RoutingLifecyclePosition.FRESH,
)


@pytest.mark.parametrize(
    "case", _DYNAMIC_RETRY, ids=lambda case: case["id"]
)
def test_dynamic_retry_fixture(case: dict[str, Any]) -> None:
    """What one ending tells the *next* election, driven through the ledger.

    ADR-0057's sharpest rule and the one a native port is most likely to get
    wrong: a harness that fell over says nothing about the configuration it fell
    on, and a Runner that demoted a route for a transport failure would spend
    the rest of its life avoiding whatever was running when the network blinked.
    So the fixture pins the whole classification rather than an example of it —
    a member that maps four endings correctly and the fifth by accident is a
    member that blacklists a capable configuration on the fifth.

    The route is the same in every case because the route is not the variable:
    exactly one thing changes between these rows, and it is the ending.
    """
    ledger = AttemptEvidenceLedger()
    ledger.bound(7, _RESOLUTION_FOR_RETRY_CASES)
    outcome = None if case["outcome"] is None else SessionOutcome(case["outcome"])
    ledger.observe(7, outcome)

    (recorded,) = ledger.prior_attempts(7)
    assert recorded.outcome.value == case["prior_outcome"]
    assert recorded.capability_evidence is case["capability_evidence"]
    assert recorded.configuration == (
        _RESOLUTION_FOR_RETRY_CASES.model,
        _RESOLUTION_FOR_RETRY_CASES.reasoning_effort,
        _RESOLUTION_FOR_RETRY_CASES.context_tier,
    )
    lifecycle = AttemptLedger()
    lifecycle.observe(7, outcome)
    assert lifecycle.strikes(7) == case["strikes_charged"]


def test_the_dynamic_retry_fixture_classifies_every_ending_there_is() -> None:
    """A vocabulary a case never reaches is a rule no port has to implement.

    Stated over the **Session outcome** enum rather than over the fixture, so an
    ending added to the kit without a row here fails at the fixture instead of
    being silently classified by whatever default the next member happens to
    write. The absent ending — an **Iteration** that advanced its issue and so
    reached no ending at all — is the ``null`` row, and it is required for the
    same reason: a Runner that dropped it would reroute an issue three commits
    into being solved.
    """
    named = {case["outcome"] for case in _DYNAMIC_RETRY}

    assert named == {outcome.value for outcome in SessionOutcome} | {None}
    assert set(_ROUTING_RESOLUTION["prior_outcomes"]) == {
        verdict.value for verdict in dynamic_route.PriorOutcome
    }
    assert {case["prior_outcome"] for case in _DYNAMIC_RETRY} == set(
        _ROUTING_RESOLUTION["prior_outcomes"]
    )
    assert [
        case["prior_outcome"]
        for case in _DYNAMIC_RETRY
        if case["capability_evidence"]
    ] == ["did_not_solve"]


_CALIBRATION_SEARCH = _load_fixture("calibration-search.json")


class _FixtureTrialRunner:
    """A **Trial runner** answering from a fixture case's per-rung script.

    The only fake the search needs, because everything expensive sits behind the
    :class:`~git_loopy.calibration_search.TrialRunner` seam. A script entry of
    ``{"interrupt": true}`` raises instead of answering, which is how a fixture
    expresses an operator's Ctrl-C without a clock or a signal.
    """

    def __init__(self, script: Sequence[Sequence[Mapping[str, Any]]]) -> None:
        self._script = [list(rung) for rung in script]
        self._order: list[tuple[str, str | None]] = []
        self.trials_run: list[int] = [0] * len(script)

    def index_staircase(self, candidates: Sequence[Candidate]) -> None:
        self._order = [(rung.model, rung.effort) for rung in candidates]

    def run(self, request: TrialRequest) -> TrialResult:
        candidate = request.candidate
        rung = self._order.index((candidate.model, candidate.effort))
        scripted = self._script[rung][self.trials_run[rung]]
        self.trials_run[rung] += 1
        if scripted.get("interrupt"):
            raise KeyboardInterrupt
        credits = scripted["credits"]
        return TrialResult(
            passed=scripted["passed"],
            credits=None if credits is None else Decimal(str(credits)),
            wall_clock_seconds=scripted["wall_clock_seconds"],
            failure=scripted.get("failure"),
        )


class _RecordingDispatcher:
    """An inline dispatcher that records how many **Trials** were bought at a time.

    The dispatch sizes are the whole of the probe rule (#381) — one Trial alone,
    then the remainder at the operator's width — and a fixture that could not see
    them would pin a concurrent search's *totals* while leaving the rule that
    produced them to convention.
    """

    def __init__(self, width: int) -> None:
        self._inner = InlineTrialDispatcher(width)
        self.width = width
        self.sizes: list[int] = []

    def dispatch(
        self, runner: TrialRunner, requests: Sequence[TrialRequest]
    ) -> tuple[TrialResult, ...]:
        self.sizes.append(len(requests))
        assert len({request.slot for request in requests}) == len(requests)
        assert all(request.slot < self.width for request in requests)
        return self._inner.dispatch(runner, requests)


def _search_staircase(case: Mapping[str, Any]) -> tuple[Candidate, ...]:
    """The case's staircase, priced from the fixture's declared synthetic roster."""
    roster = _CALIBRATION_SEARCH["roster"]
    return tuple(
        Candidate(
            model=rung["model"],
            effort=rung["effort"],
            multiplier=roster[rung["model"]]["multiplier"],
        )
        for rung in case["staircase"]
    )


@pytest.mark.parametrize(
    "case",
    _CALIBRATION_SEARCH["cases"],
    ids=lambda case: case["id"],
)
def test_calibration_search_fixture(case: dict[str, Any]) -> None:
    """The **Calibration** search walks the staircase cheapest-first (#365, ADR-0027).

    Drives the production :func:`~git_loopy.calibration_search.search_price_staircase`
    over scripted **Trial** results, so the fixture pins the walk a Calibration
    actually performs — five-of-five unanimity, early rung abandonment, both
    ceilings and the record a stopped search publishes — rather than a
    restatement of the rules. Every case names only synthetic models from the
    fixture's own declared roster (ADR-0019's fixture correction), so a vendor
    catalogue change cannot invalidate a behavioural test.
    """
    candidates = _search_staircase(case)
    runner = _FixtureTrialRunner(case["trials"])
    runner.index_staircase(candidates)
    budget = SearchBudget(
        credit_ceiling=Decimal(str(case["budget"]["credits"])),
        wall_clock_ceiling_seconds=case["budget"]["wall_clock_seconds"],
    )
    dispatcher = _RecordingDispatcher(case.get("concurrency", 1))

    result = search_price_staircase(
        candidates=candidates,
        proving_set=tuple(
            ProvingTask(issue=issue, base_commit=f"base{issue}", oracle_commit=f"fix{issue}")
            for issue in case["proving_set"]
        ),
        budget=budget,
        runner=runner,
        dispatcher=dispatcher,
    )

    expected = case["expected"]
    assert result.stop.value == expected["stop"]
    if expected["winner"] is None:
        assert result.winner is None
    else:
        assert result.winner is not None
        assert (result.winner.model, result.winner.effort) == (
            expected["winner"]["model"],
            expected["winner"]["effort"],
        )
    assert result.stopped_at_rung == expected["stopped_at_rung"]
    assert result.rungs_available == expected["rungs_available"]
    assert runner.trials_run == expected["trials_run"]
    assert [task.issue for task in result.proving_tasks] == expected["proving_tasks"]
    assert result.credits == (
        None if expected["credits"] is None else Decimal(str(expected["credits"]))
    )
    assert result.wall_clock_seconds == pytest.approx(expected["wall_clock_seconds"])
    assert [
        {
            "model": rung.candidate.model,
            "effort": rung.candidate.effort,
            "passed": rung.passed,
            "total": rung.total,
            "credits": None if rung.credits is None else float(rung.credits),
            "wall_clock_seconds": rung.wall_clock_seconds,
        }
        for rung in result.rungs
    ] == expected["rungs"]
    assert result.concurrency == dispatcher.width
    if "dispatches" in expected:
        assert dispatcher.sizes == expected["dispatches"]


def test_calibration_search_fixture_declares_the_promotion_rule_it_walks() -> None:
    """The fixture states five-of-five itself, so a second Orchestrator can read it.

    A member implementing the search from this fixture must know the bar as well
    as the cases; deriving it by counting the Trials in a winning case would make
    the rule an accident of the sample rather than the decision it is (ADR-0027).
    """
    assert _CALIBRATION_SEARCH["promotion_trials"] == PROMOTION_TRIALS

    unanimous = [
        case
        for case in _CALIBRATION_SEARCH["cases"]
        if case["expected"]["stop"] == "winner"
    ]
    assert unanimous, "no case promotes a pair"
    for case in unanimous:
        winning = case["expected"]["rungs"][-1]
        assert winning["passed"] == winning["total"] == PROMOTION_TRIALS, case["id"]


def test_calibration_search_fixture_names_no_real_model() -> None:
    """A behavioural fixture that names a live model is a vendor-timed failure.

    ADR-0019 corrected ``effort-gate.json`` for exactly this; these cases are
    born correct rather than corrected later, and this pins it.
    """
    declared = set(_CALIBRATION_SEARCH["roster"])
    assert declared and not (declared & set(MODEL_REASONING_EFFORTS))
    for case in _CALIBRATION_SEARCH["cases"]:
        for rung in case["staircase"]:
            assert rung["model"] in declared, case["id"]
            assert rung["effort"] in _CALIBRATION_SEARCH["roster"][rung["model"]]["efforts"], (
                case["id"]
            )


def test_calibration_search_fixture_pins_every_way_a_search_can_stop() -> None:
    """No stop reason ships without a case, and only a winner carries a pair.

    A stop the family gate never exercises is a stop a second Orchestrator can
    get wrong silently — and *"an incomplete result publishes no winner"* is the
    one rule that must hold across every one of them, so it is asserted over the
    whole fixture rather than case by case.
    """
    stops = {case["expected"]["stop"] for case in _CALIBRATION_SEARCH["cases"]}
    assert stops == {stop.value for stop in SearchStop}

    for case in _CALIBRATION_SEARCH["cases"]:
        if case["expected"]["stop"] != "winner":
            assert case["expected"]["winner"] is None, case["id"]


def test_the_dashboard_fixture_makes_a_passed_over_issue_visible() -> None:
    """A skip reaches the **Dashboard** through the issue it passed over (#397).

    The starvation ADR-0032 fixes was invisible because being passed over left
    no trace, so the fixture has to reach the corner the Event exists for: a
    candidate the runner declined, drilled into by an operator who wants to know
    *why*. Pinning only a binding would leave every renderer free to drop the
    skip and still replay green -- which is exactly the hole this ticket closes.
    """
    case = _dashboard_case("pickup-records-make-a-passed-over-issue-visible")
    skipped = next(
        event
        for event in case["events"]
        if event["type"] == events_module.WRAPPER_PICKUP_SKIPPED
    )
    bound = next(
        event
        for event in case["events"]
        if event["type"] == events_module.WRAPPER_PICKUP_BOUND
    )
    # The passed-over candidate is not the bound one, and the Run drills into
    # it: a case that skipped the issue it went on to work would pin nothing.
    assert skipped["issue"] != bound["issue"]
    assert case["inputs"]["drill_in_issue"] == skipped["issue"]
    assert bound["reason"] in serial_pickup.PICKUP_REASONS

    for snapshot in case["snapshots"]:
        drill_in = snapshot["expected"]["drill_in"]
        assert drill_in["log"]["issue"] == skipped["issue"]
        assert [line["text"] for line in drill_in["log"]["lines"]] == [
            "Pickup: skipped #46 at position 1 of 2 "
            "(routing refused: unsupported task-type label)"
        ]
        # Considered, never worked: a skip opens no Active stint.
        assert drill_in["detail_header"]["active_seconds"] == 0.0
        assert drill_in["detail_header"]["status"] == "queued"
        # ...and still earns a Queue row, so it is visible without drilling in.
        rows = snapshot["expected"]["dashboard"]["queue"]["rows"]
        assert skipped["issue"] in [row["issue"] for row in rows]


@pytest.mark.parametrize(
    "attribution",
    _DASHBOARD_INSIGHTS["agent_log_parity"]["attributions"],
    ids=lambda attribution: attribution["id"],
)
def test_both_dashboard_reducers_render_structured_agent_events(
    attribution: dict[str, Any],
) -> None:
    case = _DASHBOARD_INSIGHTS["agent_log_parity"]
    state = LiveRunState()
    events = [
        *attribution["setup"],
        *({**event, **attribution["stamp"]} for event in case["events"]),
    ]
    for event in events:
        state.render({"ts": "2026-05-16T00:00:01.000Z", "run_id": "r1", **event})
    assert [
        {"kind": line.kind, "text": line.text} for line in state.log(case["issue"])
    ] == case["expected_lines"]


def test_both_dashboard_reducers_render_one_pickup_record() -> None:
    """The Textual reducer emits the text the Rust reader's fixture pins.

    ``dashboard-insights.json`` is consumed as a projection oracle by the Rust
    core alone, so nothing was holding the Python **Dashboard** to the same
    strings -- two renderers of one Event stream, one of them unpinned. Replaying
    the fixture's own events through :class:`LiveRunState` and comparing against
    the fixture's own expected Log lines closes that, without the Textual side
    needing a full projection adapter.
    """
    case = _dashboard_case("pickup-records-make-a-passed-over-issue-visible")
    expected: dict[int, list[str]] = {}
    for snapshot in case["snapshots"]:
        drill_in = snapshot["expected"]["drill_in"]
        expected[drill_in["log"]["issue"]] = [
            line["text"] for line in drill_in["log"]["lines"]
        ]
        activity = snapshot["expected"]["dashboard"]["activity"]
        if activity["issue"] is not None:
            expected.setdefault(
                activity["issue"],
                [
                    line["text"]
                    for line in activity["lines"]
                    if line["text"].startswith("Pickup: ")
                ],
            )

    state = LiveRunState()
    for event in case["events"]:
        state.render(event)

    for issue, texts in expected.items():
        rendered = [
            line.text for line in state.log(issue) if line.text.startswith("Pickup: ")
        ]
        assert rendered == [text for text in texts if text.startswith("Pickup: ")], (
            issue
        )
    # Vacuously true over an empty inventory is not a parity claim.
    assert any(texts for texts in expected.values())


# ---------------------------------------------------------------------------
# The **Attempt lifecycle** (#412): how many attempts one issue gets, and which
# ending spends them.
# ---------------------------------------------------------------------------

_ATTEMPT_LIFECYCLE = _load_fixture("attempt-lifecycle.json")


def test_attempt_states_fixture_is_the_closed_ordered_vocabulary() -> None:
    """The three states are a contract, not one Orchestrator's enum.

    Stated in order, because the order *is* the machine: "monotonic" is only
    checkable from outside a language if the sequence an issue may move along is
    written down.
    """
    assert [state.value for state in AttemptState] == _ATTEMPT_LIFECYCLE[
        "attempt_states"
    ]


def test_every_session_outcome_has_exactly_one_disposition() -> None:
    """A closed vocabulary needs a total table, or an ending disposes of itself.

    An ending with no row would arrive at the lifecycle with nothing to do, and
    the state it fell through to would be a guess about work nobody watched —
    the same argument that closed :class:`SessionOutcome` to five members in the
    first place (#403).
    """
    assert [row["ending"] for row in _ATTEMPT_LIFECYCLE["dispositions"]] == [
        outcome.value for outcome in SessionOutcome
    ]


def test_the_fixture_strike_budget_default_is_the_runners() -> None:
    """N is one number: the ledger's default and the configured default agree.

    The budget is ``max_nmt_strikes`` (ADR-0070), so a ledger built without one
    and a Run built from an unconfigured :class:`RunConfig` must both give an issue
    the fixture's default number of Strikes.
    """
    assert _ATTEMPT_LIFECYCLE["max_strikes_default"] == DEFAULT_MAX_NMT_STRIKES
    assert AttemptLedger().max_strikes == DEFAULT_MAX_NMT_STRIKES
    assert RunConfig.__dataclass_fields__["max_nmt_strikes"].default == (
        DEFAULT_MAX_NMT_STRIKES
    )


@pytest.mark.parametrize(
    "row",
    _ATTEMPT_LIFECYCLE["dispositions"] + [_ATTEMPT_LIFECYCLE["advance_disposition"]],
    ids=lambda row: row["ending"] or "advanced",
)
def test_each_ending_disposes_as_the_fixture_states(row: dict[str, Any]) -> None:
    """The ending-to-disposition table, driven through both production ledgers.

    Two dials, two seams, one ending: :class:`AttemptLedger` answers how many
    Strikes the issue has spent and :class:`EscalationLedger` answers whether
    the pair changes. Driving them from one row is what keeps them from drifting
    apart — a crash that started escalating, or a stall that stopped, would fail
    here rather than in whichever Run first paid for it. Every ending charges
    the same Strike from every state that still has budget (ADR-0070), so the
    charge is asked of a fresh issue and of one already retrying.
    """
    outcome = (
        None if row["ending"] is None else SessionOutcome(row["ending"])
    )
    rung = ("claude-opus-5", "max")

    for prior in range(DEFAULT_MAX_NMT_STRIKES):
        attempts = AttemptLedger(max_strikes=DEFAULT_MAX_NMT_STRIKES)
        for _ in range(prior):
            attempts.observe(412, SessionOutcome.CRASH)
        attempts.observe(412, outcome)
        assert attempts.strikes(412) == prior + row["strikes_charged"]

    escalation = EscalationLedger(rung=rung)
    escalation.observe(412, outcome)
    assert (escalation.owed(412) == rung) is row["escalates"]


@pytest.mark.parametrize(
    "case", _ATTEMPT_LIFECYCLE["cases"], ids=lambda case: case["id"]
)
def test_attempt_lifecycle_walks(case: dict[str, Any]) -> None:
    """Each scripted Run of endings, step by step, through both ledgers.

    ``admitted_at_next_pickup`` is the fact the whole ticket exists for, and it
    is asked of :meth:`AttemptLedger.skipped` — the predicate a **Pickup**'s own
    admission calls — rather than recomputed from the state, so a filter that
    read the state and decided what it meant could not pass this while
    disagreeing with production. A step may name its own ``issue``, which is
    how a case proves one issue's endings leave another's Strikes alone.
    """
    rung = (
        None if case["escalation_rung"] is None else tuple(case["escalation_rung"])
    )
    attempts = AttemptLedger(max_strikes=case["max_strikes"])
    escalation = EscalationLedger(rung=rung)

    for index, step in enumerate(case["steps"]):
        ref = step.get("issue", case["issue"])
        outcome = (
            None if step["outcome"] is None else SessionOutcome(step["outcome"])
        )
        attempts.observe(ref, outcome)
        escalation.observe(ref, outcome)

        assert attempts.strikes(ref) == step["strikes"], f"step {index}"
        assert attempts.state(ref).value == step["state"], f"step {index}"
        defeated_by = attempts.defeated_by(ref)
        assert (
            None if defeated_by is None else defeated_by.value
        ) == step["defeated_by"], f"step {index}"
        assert (escalation.owed(ref) == rung and rung is not None) is step[
            "owed_rung"
        ], f"step {index}"
        assert attempts.skipped(ref) is not step[
            "admitted_at_next_pickup"
        ], f"step {index}"


# ---------------------------------------------------------------------------
# **Readiness** (#437): a candidate blocked by an open native tracker dependency
# is not **Pickup**-admissible. ADR-0047, Wrapper contract section 3.3.1.
#
# These tests pin the *fixture* -- its vocabulary, and that every case's verdict
# follows from its blocker set. They deliberately drive no runner: the members
# implement readiness in #438-#441, and this decision lands one slice ahead of
# them so they implement one decision rather than four compatible guesses.
# ---------------------------------------------------------------------------

_ISSUE_READINESS = _load_fixture("issue-readiness.json")

_BLOCKED_BY_OPEN_DEPENDENCY = "blocked_by_open_dependency"
_READINESS_UNPROVABLE = "readiness_unprovable"


def _readiness_cases() -> list[dict[str, Any]]:
    return _ISSUE_READINESS["cases"]


def _read_open_blockers(case: Mapping[str, Any]) -> list[str]:
    """Blockers positively read as open -- the only ones a member may name."""
    return [
        node["ref"]
        for node in case["blocked_by"]["nodes"]
        if node.get("readable", True) and node["state"] == "open"
    ]


def _read_is_incomplete(case: Mapping[str, Any]) -> bool:
    """The connection under-delivered, or a node came back unreadable."""
    connection = case["blocked_by"]
    if len(connection["nodes"]) < connection["total_count"]:
        return True
    return any(not node.get("readable", True) for node in connection["nodes"])


def test_readiness_skip_reasons_are_a_closed_vocabulary() -> None:
    """Two reasons, and the fixture is where they are closed.

    They are not synonyms. `blocked_by_open_dependency` reports an assertion that
    was read; `readiness_unprovable` reports that none could be. Collapsing them
    would have a member assert the very thing its read failed to establish.
    """
    reasons = [entry["reason"] for entry in _ISSUE_READINESS["skip_reasons"]]

    assert reasons == [_BLOCKED_BY_OPEN_DEPENDENCY, _READINESS_UNPROVABLE]
    assert len(set(reasons)) == len(reasons)
    assert _ISSUE_READINESS["verdicts"] == ["ready", "blocked"]


def test_the_readiness_read_is_graphql_one_hop_and_a_full_page() -> None:
    """The three properties of the read that a member cannot choose for itself.

    GraphQL because REST undercounts cross-repository dependencies *silently*,
    and a member that undercounts reports a blocked issue as ready. One hop
    because traversal computes a property of the graph rather than reading an
    assertion. Fifty because that is GitHub's cap, so one page is always a
    complete read and an incomplete one is never "the list is long".
    """
    read = _ISSUE_READINESS["read"]

    assert read["transport"] == "graphql"
    assert read["connection"] == "blockedBy"
    assert read["hops"] == 1
    assert read["min_page_size"] == 50
    assert read["fetched_at"] == "collection"
    assert read["decided_at"] == "pickup"


def test_every_readiness_case_declares_a_verdict_in_the_vocabulary() -> None:
    """`ready` and `admissible` and "no reason" are one fact stated three ways."""
    reasons = {entry["reason"] for entry in _ISSUE_READINESS["skip_reasons"]}

    for case in _readiness_cases():
        expected = case["expected"]
        assert expected["verdict"] in _ISSUE_READINESS["verdicts"], case["id"]

        ready = expected["verdict"] == "ready"
        assert expected["admissible"] is ready, case["id"]
        assert (expected["skip_reason"] is None) is ready, case["id"]

        if not ready:
            assert expected["skip_reason"] in reasons, case["id"]


def test_every_readiness_verdict_follows_from_its_blocker_set() -> None:
    """The fixture is a pure table, so its rows must be derivable from its inputs.

    A row whose verdict does not follow from its own blocker set would pin three
    ports to a decision nobody made.
    """
    for case in _readiness_cases():
        expected = case["expected"]
        open_blockers = _read_open_blockers(case)
        incomplete = _read_is_incomplete(case)

        if open_blockers:
            # A blocker positively read as open outranks an incomplete read:
            # the verdict is the same either way, and only the proven fact is
            # worth reporting.
            assert expected["verdict"] == "blocked", case["id"]
            assert expected["skip_reason"] == _BLOCKED_BY_OPEN_DEPENDENCY, case["id"]
            assert expected["blockers"] == open_blockers, case["id"]
        elif incomplete:
            assert expected["verdict"] == "blocked", case["id"]
            assert expected["skip_reason"] == _READINESS_UNPROVABLE, case["id"]
            assert expected["blockers"] == [], case["id"]
        else:
            assert expected["verdict"] == "ready", case["id"]


def test_an_unprovable_readiness_case_names_no_blocker() -> None:
    """It could not read one, so it must not claim one.

    Naming a blocker here would send an operator to wait for something to close
    that nothing established exists -- a wait that never ends.
    """
    unprovable = [
        case
        for case in _readiness_cases()
        if case["expected"]["skip_reason"] == _READINESS_UNPROVABLE
    ]

    assert unprovable, "the unprovable read must be pinned, not left to guess"
    for case in unprovable:
        assert case["expected"]["blockers"] == [], case["id"]
        assert _read_open_blockers(case) == [], case["id"]


def test_a_cross_repository_blocker_is_decided_by_state_not_by_repository() -> None:
    """Both directions, or the fixture only pins half the decision.

    A member that treated every cross-repository edge as blocking would pass a
    fixture that only carried the open case.
    """
    candidate_repo = "acme/widgets"

    def crosses(case: dict[str, Any]) -> bool:
        return any(
            node["ref"].split("#", 1)[0] != candidate_repo
            and node.get("readable", True)
            for node in case["blocked_by"]["nodes"]
        )

    crossing = [case for case in _readiness_cases() if crosses(case)]
    verdicts = {case["expected"]["verdict"] for case in crossing}

    assert verdicts == {"ready", "blocked"}, "pin the closed case as well as the open"

    for case in crossing:
        open_blockers = _read_open_blockers(case)
        if open_blockers:
            # The reason carries the full owner/repo#number, never a bare number.
            assert all("/" in ref and "#" in ref for ref in case["expected"]["blockers"])


def test_a_self_edge_is_an_ordinary_blocker() -> None:
    """No cycle rule, because one hop cannot see a cycle and will not look.

    Pinned explicitly all the same, so no port treats "blocked by self" as
    vacuously ready.
    """
    self_edged = [
        case
        for case in _readiness_cases()
        if case["candidate"] in [node["ref"] for node in case["blocked_by"]["nodes"]]
    ]

    assert self_edged, "the self-edge must be pinned, not left to guess"
    for case in self_edged:
        assert case["expected"]["verdict"] == "blocked", case["id"]
        assert case["expected"]["skip_reason"] == _BLOCKED_BY_OPEN_DEPENDENCY, case["id"]
        assert case["expected"]["blockers"] == [case["candidate"]], case["id"]


def test_the_readiness_fixture_covers_every_case_the_decision_names() -> None:
    """AC#4's five cases, plus the two the decision forced while it was made."""
    ids = {case["id"] for case in _readiness_cases()}

    assert {
        "no-blockers-is-ready",
        "every-blocker-closed-is-ready",
        "one-open-blocker-among-closed-is-blocked",
        "incomplete-connection-is-unprovable",
        "open-cross-repository-blocker-blocks",
        "self-edge-is-an-ordinary-blocker",
        "a-read-open-blocker-outranks-an-unreadable-node",
    } <= ids


def test_readiness_case_ids_are_unique() -> None:
    ids = [case["id"] for case in _readiness_cases()]

    assert len(set(ids)) == len(ids)


def _blocked_by_read(case: dict[str, Any]) -> BlockedByRead:
    """One fixture case's ``blocked_by`` object as the seam's own input type.

    Translation only, per the Conformance README: the adapter shapes the
    fixture record into :class:`~git_loopy.readiness.BlockedByRead` but calls
    the production seam (:func:`~git_loopy.readiness.decide_readiness`) rather
    than reproducing its decision.
    """
    connection = case["blocked_by"]
    return BlockedByRead(
        total_count=connection["total_count"],
        nodes=tuple(
            BlockerNode(
                ref=node["ref"],
                state=node["state"],
                readable=node.get("readable", True),
            )
            for node in connection["nodes"]
        ),
    )


@pytest.mark.parametrize(
    "case",
    _readiness_cases(),
    ids=lambda case: case["id"],
)
def test_readiness_fixture_drives_the_python_readiness_seam(
    case: dict[str, Any],
) -> None:
    """#438: the pure readiness seam is *driven by* the fixture, not re-derived.

    Every one of the fixture's ten cases must reach the exact verdict, skip
    reason, and blocker set :func:`decide_readiness` produces -- the adapter
    translates the fixture record into the seam's own input type and calls the
    production decision, never a second copy of it.
    """
    expected = case["expected"]
    verdict = decide_readiness(_blocked_by_read(case))

    assert verdict.verdict == expected["verdict"], case["id"]
    assert verdict.admissible is expected["admissible"], case["id"]
    assert verdict.skip_reason == expected["skip_reason"], case["id"]
    assert list(verdict.blockers) == expected.get("blockers", []), case["id"]


# ---------------------------------------------------------------------------
# **Awaiting merge** (#692): a candidate an open pull request will close is not
# **Pickup**-admissible. ADR-0069 (amending ADR-0047), Wrapper contract section
# 3.3.1, contract 2.17.
#
# The tests above this production adapter pin the fixture against itself.
# The adapter below is Python's claim (#695): it drives the production
# Readiness decision, the unbound-Pool rule, and the read's pure halves.
# The shell (#697) and PowerShell (#698) claim it.
# ---------------------------------------------------------------------------

_AWAITING_MERGE = _load_fixture("awaiting-merge.json")

_AWAITING_PULL_REQUEST_MERGE = "awaiting_pull_request_merge"
_AWAITING_MERGE_CASE_LISTS = (
    "cases",
    "completeness_cases",
    "state_request_cases",
    "state_failure_cases",
    "unbound_pool_cases",
)
_AWAITING_MERGE_OPEN_QUESTIONS = [
    "more_than_100_references",
    "connection_completeness",
    "authoritative_re_reads",
    "unprovable_blocker_beside_open_pull_request",
]
#: Refusals §3.3's admissible set makes today that are not Readiness verdicts.
#: Each still counts toward the Pool that bound nothing, and toward nothing else.
_NON_READINESS_REFUSALS = ("attempt_lifecycle_defeated", "routing_refused")
_FULL_REF_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*")


def _awaiting_merge_skip_reasons() -> dict[str, dict[str, Any]]:
    return {entry["reason"]: entry for entry in _AWAITING_MERGE["skip_reasons"]}


def _awaiting_merge_state_read() -> dict[str, Any]:
    return _AWAITING_MERGE["read"]["state_read"]


def _awaiting_merge_reason(skip_reason: str, names: list[str]) -> str:
    """`<skip_reason>: <ref>, <ref>` when it names something, else the bare skip reason."""
    return f"{skip_reason}: {', '.join(names)}" if names else skip_reason


def _awaiting_merge_case_ids() -> list[str]:
    return [
        case["id"]
        for key in _AWAITING_MERGE_CASE_LISTS
        for case in _AWAITING_MERGE[key]
    ]


def _awaiting_merge_case(case_id: str) -> dict[str, Any]:
    return next(case for case in _AWAITING_MERGE["cases"] if case["id"] == case_id)


def _closing_nodes(case: Mapping[str, Any]) -> list[dict[str, Any]]:
    return case["closing_pull_requests"]["nodes"]


def _repository_of(ref: str) -> str:
    return ref.split("#", 1)[0]


def _awaiting_merge_established(case: Mapping[str, Any]) -> dict[str, list[str]]:
    """What one case's reads establish, keyed by the reason each fact supports.

    An oracle over the fixture's own inputs, never a Runner's decision. Each
    value is what that reason would name. Precedence is applied afterwards, from
    the fixture, so reordering `precedence` there is a change these tests see.
    """
    if case["candidate_kind"] == "pull_request":
        return {}
    established: dict[str, list[str]] = {}
    blockers = _read_open_blockers(case)
    if blockers:
        established[_BLOCKED_BY_OPEN_DEPENDENCY] = blockers
    refusing = _awaiting_merge_state_read()["refusing_states"]
    references = case["closing_pull_requests"]
    awaiting = [node["ref"] for node in references["nodes"] if node["state"] in refusing]
    if awaiting:
        established[_AWAITING_PULL_REQUEST_MERGE] = awaiting
    if (
        _read_is_incomplete(case)
        or not references["complete"]
        or any(node["state"] is None for node in references["nodes"])
    ):
        established[_READINESS_UNPROVABLE] = []
    return established


def _awaiting_merge_expected_from_reads(case: Mapping[str, Any]) -> dict[str, Any]:
    """The result a case's reads entitle it to, under the fixture's precedence."""
    established = _awaiting_merge_established(case)
    for skip_reason in _AWAITING_MERGE["precedence"]:
        if skip_reason in established:
            names = established[skip_reason]
            return {
                "admissible": False,
                "skip_reason": skip_reason,
                "reason": _awaiting_merge_reason(skip_reason, names),
                "names": names,
                "unbound_pool_class": _awaiting_merge_skip_reasons()[skip_reason][
                    "unbound_pool_class"
                ],
            }
    return {
        "admissible": True,
        "skip_reason": None,
        "reason": None,
        "names": [],
        "unbound_pool_class": "admitted",
    }


def _awaiting_merge_unbound_outcome(refusals: Sequence[str]) -> str:
    """The ending a Pool that bound nothing reaches, by the fixture's own rule."""
    rule = _AWAITING_MERGE["unbound_pool_rule"]
    counted = [rule["counted_as"][refusal] for refusal in refusals]
    holds = {
        "any_unresolved": "unresolved" in counted,
        "every_refusal_waiting": bool(counted)
        and all(kind == "waiting" for kind in counted),
        "otherwise": True,
    }
    for step in rule["outcomes"]:
        if holds[step["when"]]:
            return step["outcome"]
    raise AssertionError("the unbound-Pool rule has no step for this Pool")


def _awaiting_merge_state_requests(distinct: int) -> int:
    """The state requests a read of `distinct` ids makes.

    One per `max_ids_per_request` ids, rounded up, so no ids cost no request.
    """
    per_request = _awaiting_merge_state_read()["max_ids_per_request"]
    return -(-distinct // per_request)


def test_awaiting_merge_skip_reasons_are_a_closed_vocabulary() -> None:
    """One reason joins the vocabulary, and nothing else about it moves.

    The fixture's vocabulary is `issue-readiness.json`'s plus
    `awaiting_pull_request_merge`, in precedence order. Blocked stays first so
    every candidate Blocked today keeps its reason, and both waits outrank the
    unproven read that names nothing.
    """
    reasons = [entry["reason"] for entry in _AWAITING_MERGE["skip_reasons"]]
    today = [entry["reason"] for entry in _ISSUE_READINESS["skip_reasons"]]

    assert reasons == [
        _BLOCKED_BY_OPEN_DEPENDENCY,
        _AWAITING_PULL_REQUEST_MERGE,
        _READINESS_UNPROVABLE,
    ]
    assert len(set(reasons)) == len(reasons)
    assert [reason for reason in reasons if reason not in today] == [
        _AWAITING_PULL_REQUEST_MERGE
    ]
    assert set(today) <= set(reasons)
    assert _AWAITING_MERGE["precedence"] == reasons
    assert _AWAITING_MERGE["unbound_pool_classes"] == ["admitted", "waiting", "unresolved"]
    entries = _awaiting_merge_skip_reasons()
    assert {reason: entry["unbound_pool_class"] for reason, entry in entries.items()} == {
        _BLOCKED_BY_OPEN_DEPENDENCY: "waiting",
        _AWAITING_PULL_REQUEST_MERGE: "waiting",
        _READINESS_UNPROVABLE: "unresolved",
    }
    assert {reason: entry["names"] for reason, entry in entries.items()} == {
        _BLOCKED_BY_OPEN_DEPENDENCY: "open_blockers",
        _AWAITING_PULL_REQUEST_MERGE: "open_closing_pull_requests",
        _READINESS_UNPROVABLE: "nothing",
    }


def test_an_awaiting_merge_pin_is_spent_and_an_unprovable_one_stays_live() -> None:
    """The Pin reads each reason in `pin-duration.json`'s own vocabulary.

    An Awaiting-merge Pin is an answer about the Pin itself, so it is passed
    over and spent exactly as a Blocked one is (`refused`). An unproven read
    is not an answer, so it leaves the Pin live (`unread`).
    """
    pin_reads = set(_PIN_DURATION["pin_reads"])

    for entry in _AWAITING_MERGE["skip_reasons"]:
        assert entry["pin_read"] in pin_reads - {"bound"}, entry["reason"]
        assert entry["pin_read"] == (
            "unread" if entry["unbound_pool_class"] == "unresolved" else "refused"
        ), entry["reason"]


def test_the_awaiting_merge_read_rides_existing_reads_and_bounds_its_state_reads() -> None:
    """The properties of the read a member cannot choose for itself.

    The references ride every read that already decides blocker Readiness, one
    hop and never traversed. Completeness turns on the carrier, because gh
    projects no `totalCount`. States come from GraphQL `nodes(ids:)` at most
    100 ids a request, and only an open pull request refuses.
    """
    read = _AWAITING_MERGE["read"]

    assert read["transport"] == "graphql"
    assert read["connection"] == "closedByPullRequestsReferences"
    assert read["hops"] == _ISSUE_READINESS["read"]["hops"] == 1
    assert read["rides"] == ["collection", "membership", "authoritative_re_read"]
    for ride in read["rides"]:
        assert f"`{ride}`" in read["rides_note"], ride
    assert read["candidate_kinds"] == ["issue", "pull_request"]
    placeholders = re.findall(r"<([^>]+)>", read["ref_format"])
    assert placeholders
    assert set(placeholders) <= set(read["reference_fields"])
    assert read["state_key"] in read["reference_fields"]
    assert read["zero_valued_fields"]
    assert set(read["zero_valued_fields"]) <= set(read["reference_fields"])
    carriers = read["carriers"]
    assert set(carriers) == {"view", "list"}
    assert carriers["view"]["pages_to_completion"] is True
    assert carriers["list"]["pages_to_completion"] is False
    assert carriers["view"]["page_size"] == carriers["list"]["page_size"] == 100
    state_read = read["state_read"]
    assert state_read["transport"] == "graphql"
    assert state_read["field"] == "nodes(ids:)"
    assert state_read["max_ids_per_request"] == 100
    assert state_read["states"] == ["open", "merged", "closed"]
    assert state_read["refusing_states"] == ["open"]
    assert read["unread_causes"] == [
        "reference_unreadable",
        "state_request_failed",
        "state_node_null",
    ]


def test_awaiting_merge_case_ids_are_unique_across_every_case_list() -> None:
    ids = _awaiting_merge_case_ids()

    assert len(set(ids)) == len(ids)


# Every case #692's acceptance criteria name, keyed to what the case must
# exercise. Its keys are the `cases` the fixture owes, so no named case can
# pass on its id alone.
_AWAITING_MERGE_CASE_SHAPES: dict[str, Callable[[Mapping[str, Any]], bool]] = {
    "an-open-closing-pull-request-awaits-merge": lambda case: any(
        node["state"] == "open" and not node["draft"] for node in _closing_nodes(case)
    ),
    "a-draft-closing-pull-request-awaits-merge": lambda case: any(
        node["state"] == "open" and node["draft"] for node in _closing_nodes(case)
    ),
    "a-merged-closing-pull-request-on-an-open-issue-is-ready": lambda case: [
        node["state"] for node in _closing_nodes(case)
    ]
    == ["merged"],
    "a-closed-unmerged-closing-pull-request-is-ready": lambda case: [
        node["state"] for node in _closing_nodes(case)
    ]
    == ["closed"],
    "a-closing-pull-request-in-another-repository-awaits-merge": lambda case: any(
        _repository_of(ref) != _repository_of(case["candidate"])
        for ref in case["expected"]["names"]
    ),
    "an-open-blocker-outranks-an-open-closing-pull-request": lambda case: set(
        _awaiting_merge_established(case)
    )
    == {_BLOCKED_BY_OPEN_DEPENDENCY, _AWAITING_PULL_REQUEST_MERGE},
    "a-failed-state-read-is-unprovable": lambda case: bool(_closing_nodes(case))
    and all(node.get("unread") == "state_request_failed" for node in _closing_nodes(case)),
    "several-open-closing-pull-requests-are-named-in-connection-order": lambda case: len(
        case["expected"]["names"]
    )
    >= 2
    and case["expected"]["names"] != sorted(case["expected"]["names"]),
    # The unproven read must be the *blocker* read, or this is a different case.
    "an-open-pull-request-outranks-an-unprovable-blocker-read": lambda case: set(
        _awaiting_merge_established(case)
    )
    == {_AWAITING_PULL_REQUEST_MERGE, _READINESS_UNPROVABLE}
    and case["closing_pull_requests"]["complete"]
    and all(node["state"] is not None for node in _closing_nodes(case)),
    "a-pull-request-candidate-is-never-awaiting-merge": lambda case: case[
        "candidate_kind"
    ]
    == "pull_request",
}


_AWAITING_MERGE_REQUIRED_CASES: dict[str, frozenset[str]] = {
    "cases": frozenset(_AWAITING_MERGE_CASE_SHAPES),
    "completeness_cases": frozenset({"a-list-carried-full-page-is-incomplete"}),
    "state_request_cases": frozenset(
        {
            "no-reference-costs-no-request",
            "a-hundred-and-one-distinct-references-cost-two-requests",
        }
    ),
    "state_failure_cases": frozenset(
        {"a-failed-request-leaves-unread-only-the-ids-it-carried"}
    ),
    "unbound_pool_cases": frozenset(
        {
            "every-refusal-awaiting-merge-is-all-blocked",
            "awaiting-merge-beside-blocked-is-all-blocked",
            "awaiting-merge-beside-a-defeated-candidate-is-all-skipped",
            "an-unprovable-refusal-outranks-awaiting-merge",
        }
    ),
}


def test_awaiting_merge_fixture_carries_every_case_the_decision_names() -> None:
    """#692's acceptance criteria name these cases; an id alone is not the case."""
    for key, required in _AWAITING_MERGE_REQUIRED_CASES.items():
        present = {case["id"] for case in _AWAITING_MERGE[key]}
        assert required <= present, f"{key} lacks {sorted(required - present)}"


@pytest.mark.parametrize("case_id", sorted(_AWAITING_MERGE_CASE_SHAPES))
def test_each_named_awaiting_merge_case_exercises_what_it_is_named_for(
    case_id: str,
) -> None:
    """A draft case carries a draft, a cross-repository case another repository."""
    assert _AWAITING_MERGE_CASE_SHAPES[case_id](_awaiting_merge_case(case_id))


def _awaiting_merge_pointer_resolves(pointer: str) -> bool:
    if pointer.startswith("case:"):
        return pointer.removeprefix("case:") in _awaiting_merge_case_ids()
    node: Any = _AWAITING_MERGE
    for key in pointer.split("."):
        if not isinstance(node, Mapping) or key not in node:
            return False
        node = node[key]
    return True


def test_awaiting_merge_answers_each_open_question_with_data_that_pins_it() -> None:
    """#692's four open questions, each answered by data a member is held to.

    An answer that pointed at nothing would be prose a port could ignore, so
    every `pinned_by` entry must resolve to a fixture key or a case id.
    """
    answers = _AWAITING_MERGE["answers"]

    assert [answer["question"] for answer in answers] == _AWAITING_MERGE_OPEN_QUESTIONS
    # The pointer grammar the resolver above accepts is the one the fixture states.
    assert "`pinned_by`" in _AWAITING_MERGE["answers_note"]
    assert "`case:<id>`" in _AWAITING_MERGE["answers_note"]
    for answer in answers:
        assert answer["asked"].strip(), answer["question"]
        assert answer["answer"].strip(), answer["question"]
        assert answer["pinned_by"], answer["question"]
        for pointer in answer["pinned_by"]:
            assert _awaiting_merge_pointer_resolves(pointer), (answer["question"], pointer)


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_case_inputs_speak_the_fixture_vocabularies(
    case: dict[str, Any],
) -> None:
    """Every node state, unread cause and reference is one the fixture defines.

    A state is `null` exactly when the reference was not read, and the cause
    says why. Only an unreadable reference node lacks a ref of its own.
    """
    read = _AWAITING_MERGE["read"]

    assert case["candidate_kind"] in read["candidate_kinds"]
    assert _FULL_REF_RE.fullmatch(case["candidate"])
    if case["candidate_kind"] == "pull_request":
        assert case["blocked_by"] is None
        assert case["closing_pull_requests"] is None
        return
    assert isinstance(case["closing_pull_requests"]["complete"], bool)
    for node in _closing_nodes(case):
        assert set(node) <= {"ref", "state", "draft", "unread"}
        # Whether a pull request is a draft is known only once it was read.
        assert ("draft" in node) is (node["state"] is not None)
        assert isinstance(node.get("draft", False), bool)
        if node["state"] is None:
            assert node["unread"] in read["unread_causes"]
            assert (node["ref"] is None) is (node["unread"] == "reference_unreadable")
        else:
            assert "unread" not in node
            assert node["state"] in _awaiting_merge_state_read()["states"]
        if node["ref"] is not None:
            assert _FULL_REF_RE.fullmatch(node["ref"])


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_expected_results_are_self_consistent(
    case: dict[str, Any],
) -> None:
    """Admissible, admitted, no reason: one fact, never three that disagree.

    A reason that names something is `<skip_reason>: <ref>, <ref>` in full
    `owner/repo#N` form, the one shape `blocked_by_open_dependency` already
    writes. A reason that names nothing is the bare skip reason.
    """
    expected = case["expected"]
    admitted = expected["unbound_pool_class"] == "admitted"

    assert expected["admissible"] is admitted
    assert (expected["skip_reason"] is None) is admitted
    assert (expected["reason"] is None) is admitted
    if admitted:
        assert expected["names"] == []
        return
    entry = _awaiting_merge_skip_reasons()[expected["skip_reason"]]
    assert expected["unbound_pool_class"] == entry["unbound_pool_class"]
    if entry["names"] == "nothing":
        assert expected["names"] == []
        assert expected["reason"] == expected["skip_reason"]
    else:
        assert expected["names"]
        assert expected["reason"] == _awaiting_merge_reason(
            expected["skip_reason"], expected["names"]
        )
        assert all(_FULL_REF_RE.fullmatch(ref) for ref in expected["names"])


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_expected_result_follows_from_the_case_reads(
    case: dict[str, Any],
) -> None:
    """Every expected result is what the reads and the precedence entitle it to.

    A proven wait outranks an unproven read in both directions, and Blocked
    outranks Awaiting merge. Only a pull request read open refuses: merged and
    closed never do, and a draft is open.
    """
    assert _awaiting_merge_expected_from_reads(case) == case["expected"]


@pytest.mark.parametrize(
    "case",
    _readiness_cases(),
    ids=lambda case: case["id"],
)
def test_awaiting_merge_changes_no_issue_readiness_answer(
    case: dict[str, Any],
) -> None:
    """A candidate no pull request closes reports exactly what it reports today.

    `issue-readiness.json` stays as it is, and the widened decision, given each
    of its cases with no closing reference, reaches that case's own answer.
    """
    derived = _awaiting_merge_expected_from_reads(
        {
            **case,
            "candidate_kind": "issue",
            "closing_pull_requests": {"complete": True, "nodes": []},
        }
    )
    expected = case["expected"]

    assert derived["admissible"] is expected["admissible"]
    assert derived["skip_reason"] == expected["skip_reason"]
    assert derived["names"] == expected.get("blockers", [])


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["completeness_cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_connection_completeness_follows_its_carrier(
    case: dict[str, Any],
) -> None:
    """A read that paged to its end is complete; an unpaged full page is not."""
    carrier = _AWAITING_MERGE["read"]["carriers"][case["carrier"]]

    assert case["nodes"] >= 0
    assert (
        carrier["pages_to_completion"] or case["nodes"] < carrier["page_size"]
    ) is case["complete"]


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["state_request_cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_state_reads_cost_a_request_per_hundred_distinct_ids(
    case: dict[str, Any],
) -> None:
    """Cost grows with a read's distinct references, never with its candidates."""
    assert 0 <= case["distinct"] <= case["carried"]
    assert (case["distinct"] == 0) is (case["carried"] == 0)
    assert case["requests"] == _awaiting_merge_state_requests(case["distinct"])


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["state_failure_cases"],
    ids=lambda case: case["id"],
)
def test_a_failed_awaiting_merge_state_request_leaves_unread_only_the_ids_it_carried(
    case: dict[str, Any],
) -> None:
    """Open question 1: a failure is scoped to its own request, never the read.

    Each case's split is forced -- every request full, or every request failed
    -- so the count a failure leaves unread is the same however a member
    batches its ids. A member that let one failed request unread the whole read
    would leave every id unread.
    """
    per_request = _awaiting_merge_state_read()["max_ids_per_request"]
    every_request_full = case["distinct"] == case["requests"] * per_request
    every_request_failed = case["failed_requests"] == case["requests"]
    if every_request_full:
        unread = case["failed_requests"] * per_request
    else:
        unread = case["distinct"]

    assert 0 < case["distinct"] <= case["carried"]
    assert case["requests"] == _awaiting_merge_state_requests(case["distinct"])
    assert 0 < case["failed_requests"] <= case["requests"]
    assert every_request_full or every_request_failed
    assert case["expected"] == {
        "unread": unread,
        "read": case["distinct"] - unread,
        "unread_cause": "state_request_failed",
    }
    assert case["expected"]["unread_cause"] in _AWAITING_MERGE["read"]["unread_causes"]


def test_the_awaiting_merge_unbound_pool_rule_counts_each_refusal_by_reason() -> None:
    """The count-shaped rule, restated by the reason that decides each count.

    A Readiness reason counts as its own unbound-Pool class; a refusal that is
    not a Readiness verdict counts toward the Pool alone. An unresolved refusal
    outranks everything, and only a Pool of waits is `all_blocked`.
    """
    rule = _AWAITING_MERGE["unbound_pool_rule"]
    entries = _awaiting_merge_skip_reasons()

    assert set(rule["counted_as"]) == set(entries) | set(_NON_READINESS_REFUSALS)
    for reason, entry in entries.items():
        assert rule["counted_as"][reason] == entry["unbound_pool_class"], reason
    for refusal in _NON_READINESS_REFUSALS:
        assert rule["counted_as"][refusal] is None, refusal
    assert [step["when"] for step in rule["outcomes"]] == [
        "any_unresolved",
        "every_refusal_waiting",
        "otherwise",
    ]
    # A port learns what each `when` means from the note, not from this file.
    for step in rule["outcomes"]:
        assert f"`{step['when']}`" in rule["note"], step["when"]
    assert [step["outcome"] for step in rule["outcomes"]] == [
        "preflight_failed",
        "all_blocked",
        "all_skipped",
    ]
    assert {step["outcome"] for step in rule["outcomes"]} <= {
        case["reason"] for case in _EXIT_CODES["cases"]
    }


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["unbound_pool_cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_unbound_pool_case_follows_the_rule(
    case: dict[str, Any],
) -> None:
    assert case["refusals"]
    assert set(case["refusals"]) <= set(_AWAITING_MERGE["unbound_pool_rule"]["counted_as"])
    assert _awaiting_merge_unbound_outcome(case["refusals"]) == case["outcome"]


@pytest.mark.parametrize(
    "case",
    _EXIT_CODES["unbound_pool_cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_unbound_pool_rule_restates_the_count_shaped_rule(
    case: dict[str, Any],
) -> None:
    """`exit-codes.json` stays as it is, and the reason-shaped rule agrees with it.

    Whichever waiting reason fills its `waiting` count, and whichever refusal
    that is not a Readiness verdict fills the rest, each count-shaped case
    reaches its own outcome. So an Awaiting-merge refusal counts exactly as a
    Blocked one does.
    """
    counted_as = _AWAITING_MERGE["unbound_pool_rule"]["counted_as"]
    waiting_kinds = [kind for kind, counted in counted_as.items() if counted == "waiting"]
    unresolved_kinds = [
        kind for kind, counted in counted_as.items() if counted == "unresolved"
    ]
    rest = case["candidates"] - case["waiting"] - case["unresolved"]

    assert waiting_kinds and unresolved_kinds
    for waiting_kind in waiting_kinds:
        for unresolved_kind in unresolved_kinds:
            for other_kind in _NON_READINESS_REFUSALS:
                refusals = (
                    [waiting_kind] * case["waiting"]
                    + [unresolved_kind] * case["unresolved"]
                    + [other_kind] * rest
                )
                assert _awaiting_merge_unbound_outcome(refusals) == case["outcome"], (
                    waiting_kind,
                    other_kind,
                )


def _readiness_section() -> str:
    """The written §3.3.1, so a coincidence elsewhere in the contract cannot pass."""
    contract = _written_contract_text()
    return contract.split("### 3.3.1 Readiness", 1)[1].split("\n## ", 1)[0]


def test_the_contract_names_the_awaiting_merge_fixture_and_every_reason_it_pins() -> None:
    """§3.3.1 is where a port learns the new reason and which fixture pins it.

    Derived from the fixture on disk rather than restated, so renaming the file
    or adding a reason to it fails here instead of leaving the contract behind.
    """
    section = _readiness_section()

    assert (CONFORMANCE_DIR / "awaiting-merge.json").is_file()
    assert "`awaiting-merge.json`" in section
    assert "#### Awaiting merge" in section
    for reason in _awaiting_merge_skip_reasons():
        assert f"`{reason}`" in section, f"§3.3.1 does not describe {reason}"


def _awaiting_merge_blocked_by(case: Mapping[str, Any]) -> BlockedByRead:
    connection = case["blocked_by"]
    if connection is None:
        return BlockedByRead.unprovable()
    return BlockedByRead(
        total_count=connection["total_count"],
        nodes=tuple(
            BlockerNode(
                ref=node["ref"],
                state=node["state"],
                readable=node.get("readable", True),
            )
            for node in connection["nodes"]
        ),
    )


def _awaiting_merge_closing(case: Mapping[str, Any]) -> ClosingPullRequestRead:
    raw = case["closing_pull_requests"]
    if raw is None:
        return ClosingPullRequestRead.none()
    return ClosingPullRequestRead(
        complete=raw["complete"],
        nodes=tuple(
            ClosingPullRequestNode(
                ref=node.get("ref"),
                state=node.get("state"),
                readable=node.get("unread") != "reference_unreadable",
                unread=node.get("unread"),
            )
            for node in raw["nodes"]
        ),
    )


def _refusal_pool_class(reason: str) -> str | None:
    """The production verdict's class, or ``None`` for a non-Readiness refusal."""
    if reason == SKIP_BLOCKED_BY_OPEN_DEPENDENCY:
        return Readiness.blocked(reason, ("acme/widgets#1",)).pool_class
    if reason == SKIP_AWAITING_PULL_REQUEST_MERGE:
        return Readiness.blocked(
            reason, closing_pull_requests=("acme/widgets#1",)
        ).pool_class
    if reason == SKIP_READINESS_UNPROVABLE:
        return Readiness.blocked(reason).pool_class
    return None


def _awaiting_merge_production_outcome(refusals: Sequence[str]) -> str:
    waiting = 0
    unresolved = 0
    for reason in refusals:
        pool_class = _refusal_pool_class(reason)
        if pool_class == "waiting":
            waiting += 1
        elif pool_class == "unresolved":
            unresolved += 1
    return unbound_pool_outcome(
        candidates=len(refusals), waiting=waiting, unresolved=unresolved
    )


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_fixture_drives_the_python_readiness_decision(
    case: dict[str, Any],
) -> None:
    """#695: the production decision, not a second copy of the fixture's oracle."""
    expected = case["expected"]
    verdict = decide_readiness(
        _awaiting_merge_blocked_by(case),
        _awaiting_merge_closing(case),
        candidate_kind=case["candidate_kind"],
    )

    assert verdict.admissible is expected["admissible"], case["id"]
    assert verdict.skip_reason == expected["skip_reason"], case["id"]
    assert verdict.refusal_reason == expected["reason"], case["id"]
    assert list(verdict.names) == expected["names"], case["id"]
    assert verdict.pool_class == expected["unbound_pool_class"], case["id"]


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["completeness_cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_fixture_drives_connection_completeness(
    case: dict[str, Any],
) -> None:
    assert closing_connection_complete(
        carrier=case["carrier"], nodes=case["nodes"]
    ) is case["complete"]


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["state_request_cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_fixture_drives_the_state_request_count(
    case: dict[str, Any],
) -> None:
    assert state_request_count(case["distinct"]) == case["requests"]


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["state_failure_cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_fixture_drives_the_state_failure_scope(
    case: dict[str, Any],
) -> None:
    assert state_failure_scope(case["distinct"], case["failed_requests"]) == case["expected"]


@pytest.mark.parametrize(
    "case",
    _AWAITING_MERGE["unbound_pool_cases"],
    ids=lambda case: case["id"],
)
def test_awaiting_merge_fixture_drives_the_unbound_pool_rule(
    case: dict[str, Any],
) -> None:
    assert _awaiting_merge_production_outcome(case["refusals"]) == case["outcome"]


def test_the_contract_reason_table_is_in_the_fixtures_precedence_order() -> None:
    """The contract says a candidate reports the first reason in its table.

    So the table's row order *is* the precedence, and it must be the fixture's.
    A port reading only the contract would otherwise rank the reasons however
    the table happened to list them.
    """
    section = _readiness_section()
    rows = re.findall(r"^\| `([a-z_]+)` \|", section, flags=re.MULTILINE)

    assert rows == _AWAITING_MERGE["precedence"]
    assert "reports the first in the table's order" in section


# ---------------------------------------------------------------------------
# #482: a scheduling distribution is obliged to emit the Membership read.
# ---------------------------------------------------------------------------


def _distributions_that_schedule_lanes() -> set[str]:
    """Distributions this Run obliges to emit ``wrapper.pool.refreshed``.

    Derived from ``parallel_capabilities`` -- the manifest every distribution
    already declares under #311 AC3 -- rather than from a second,
    hand-maintained list that could silently drift from it. A distribution
    that cannot fill a second Lane (``parallel_mode: false``) collapses the
    whole manifest false with it (pinned by
    ``test_event_fixture_pins_the_parallel_capability_manifest``), so
    ``parallel_mode`` alone is the obligation.
    """
    return {
        name
        for name, manifest in _EVENT_SCHEMA["parallel_capabilities"][
            "orchestrators"
        ].items()
        if manifest["parallel_mode"]
    }


def test_membership_read_obligation_selects_at_least_one_distribution() -> None:
    """#482: the gate cannot pass by sweeping an empty set.

    If no distribution ever declared ``parallel_mode: true``, the obligation
    below would vacuously hold whether or not the Membership read was ever
    wired -- exactly the hole #481 fell through, where every encoding
    assertion passed over an Event nothing produced.
    """
    assert _distributions_that_schedule_lanes(), (
        "no distribution declares parallel_mode: true, so the Membership "
        "read obligation would sweep nothing"
    )


def test_membership_read_obligation_excludes_non_scheduling_distributions() -> None:
    """A distribution that does not schedule Lanes is not obliged to read it.

    Both non-Python Orchestrators declare ``parallel_mode: false`` (they take
    no rolling read at all), so getting this condition wrong in the
    permissive direction would make the gate below false-positive the moment
    either grows *any* scheduler-shaped code that happens to mention the
    literal.
    """
    obliged = _distributions_that_schedule_lanes()
    for name, manifest in _EVENT_SCHEMA["parallel_capabilities"][
        "orchestrators"
    ].items():
        if not manifest["parallel_mode"]:
            assert name not in obliged, name


def test_a_lane_scheduling_distribution_emits_the_membership_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#482: obliges the Membership read to *happen*, not merely encode.

    ``wrapper.pool.refreshed`` was pinned with a payload contract, a
    source-order case, and a rolling-stream case -- and #481 found it emitted
    by nothing, because every one of those assertions reads a fixture record
    rather than this distribution's own runtime. This drives a real Parallel
    Run end to end (the same harness :mod:`test_loop_parallel` uses) and
    fails if no ``wrapper.pool.refreshed`` reaches the log, whichever
    distribution the fixture obliges: today that is Python alone, and this
    test would have failed against #481's silenced producer or before it
    existed.
    """
    obliged = _distributions_that_schedule_lanes()
    assert "python" in obliged, (
        "the reference Runner no longer declares parallel_mode: true, so "
        "this test's own harness would not exercise the obligation"
    )

    from tests.fakes import FakeGateRunner, FakeGitHubClient
    from tests.test_loop_parallel import (
        _ParallelFakeClient,
        _logged_events,
        _make_issue,
        _usage_event,
        _wire_repo,
    )
    from git_loopy.skill_catalog import build_skill_catalog

    async def _stub_discover_skill_catalog(_client: object, **kwargs: object):
        return build_skill_catalog(
            (),
            repo_root=Path(str(kwargs["repo_root"])),
            installed_skills_dir=Path(str(kwargs["installed_skills_dir"])),
        )

    monkeypatch.setattr(
        loop_module, "_discover_skill_catalog", _stub_discover_skill_catalog
    )
    monkeypatch.setattr(
        loop_module.execution_host_module,
        "local_execution_host_capacity",
        lambda: 2,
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
    membership_reads = [
        event
        for event in events
        if event["type"] == events_module.WRAPPER_POOL_REFRESHED
    ]
    assert membership_reads, (
        "python declares parallel_mode: true and scheduled Lanes here, so "
        "it is obliged to emit wrapper.pool.refreshed -- none was observed"
    )
    contract = _EVENT_SCHEMA["payload_contracts"][
        events_module.WRAPPER_POOL_REFRESHED
    ]
    for key in contract["required_when_present"]:
        assert key in membership_reads[0], key


# ---------------------------------------------------------------------------
# host-yield.json: the Host yield policy and what the Run discloses (#817)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case", _HOST_YIELD["cases"], ids=lambda case: case["id"]
)
def test_host_yield_fixture_pins_the_policy_and_the_state_disclosed(
    case: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The resolved policy and the disclosed state are two facts, not one.

    A port that published its resolved Config value would pass every ``darwin``
    case here and still be wrong, because off macOS the Config resolves to
    ``none`` while the contract requires ``unsupported`` (§12). The fixture
    carries both columns so that collapse cannot hide.
    """
    from git_loopy.host_yield import (
        default_host_yield,
        host_yield_disclosure,
        parse_host_yield,
    )

    monkeypatch.setattr("sys.platform", case["platform"])
    policy = (
        default_host_yield()
        if case["configured"] is None
        else parse_host_yield(case["configured"])
    )
    assert policy == case["expected_policy"]
    assert host_yield_disclosure(policy) == case["expected_disclosure"]


@pytest.mark.parametrize("value", _HOST_YIELD["refused_values"])
def test_host_yield_fixture_pins_what_the_contract_refuses(value: str) -> None:
    """`nice` and the background clamp are refused, never silently downgraded."""
    from git_loopy.host_yield import parse_host_yield

    with pytest.raises(ValueError):
        parse_host_yield(value)


def test_host_yield_fixture_pins_what_the_contract_normalizes() -> None:
    from git_loopy.host_yield import parse_host_yield

    for raw, expected in _HOST_YIELD["normalized_values"].items():
        assert parse_host_yield(raw) == expected


def test_host_yield_fixture_and_event_schema_declare_one_vocabulary() -> None:
    """Two files naming the disclosure's states drift invisibly."""
    assert (
        _HOST_YIELD["disclosure_states"]
        == _EVENT_SCHEMA["run_start_disclosures"]["host_yield_states"]
    )
    # A later Sandbox Event advances the Event fixture, not Host yield policy.
    assert _HOST_YIELD["contract_version"] == "2.32"


def test_host_yield_fixture_pins_which_platforms_declare_a_policy() -> None:
    """`clamped_platforms` is answered by the code, not merely asserted in prose.

    Without this the key reads as normative while pinning nothing: a port could
    contradict it and still pass, which is the "green for never having heard of
    it" the Conformance rule exists to prevent (§13).
    """
    from git_loopy.host_yield import platform_declares_a_policy

    clamped = _HOST_YIELD["clamped_platforms"]
    assert clamped
    for platform in ("darwin", "linux", "win32"):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("sys.platform", platform)
            assert platform_declares_a_policy() is (platform in clamped)

    # The same list, read off the cases: a platform that declares a policy is
    # exactly one whose disclosure is something other than `unsupported`.
    for case in _HOST_YIELD["cases"]:
        declares = case["expected_disclosure"] != "unsupported"
        assert declares is (case["platform"] in clamped), case["id"]


def test_host_yield_fixture_pins_the_mechanisms_that_do_not_qualify() -> None:
    """§4 names `nice` and the background clamp; both must be refused, not taken.

    The binding that gives this key weight is the containment: a mechanism §4
    disqualifies must also appear in the values the parser refuses, so the two
    keys cannot drift into disagreeing about the same word. The refusals
    themselves are proved once, by the `refused_values` test above; repeating
    them here would only restate it.
    """
    disqualified = set(_HOST_YIELD["disqualified_mechanisms"])
    assert disqualified
    assert disqualified <= set(_HOST_YIELD["refused_values"])
