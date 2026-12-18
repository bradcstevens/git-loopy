"""``git_loopy.config`` — frozen per-invocation configuration.

The :class:`RunConfig` dataclass is the single load-bearing config seam
between :mod:`git_loopy.cli` (which composes it from CLI flags + env
vars + defaults) and :mod:`git_loopy.loop` (which consumes it).

It also satisfies — structurally, via Python's :pep:`544` Protocol
machinery — the :class:`git_loopy.session.SessionConfig` Protocol, so
the loop can pass the same object to :class:`~git_loopy.session.IterationSession`
without an explicit conversion. The Protocol-conformance contract is:

- ``deny_tools: frozenset[str]``
- ``deny_skills: frozenset[str]``
- ``verbosity: int``
- ``render_reasoning: bool``

Design notes:

* **Frozen.** The loop reuses the same config across every iteration;
  freezing makes accidental mid-run mutation impossible.
* **No I/O at construction time.** Every field is a value or a :class:`Path`
  reference; opening anything is :func:`git_loopy.loop.run`'s job.
* **``otel_enabled`` is plumbed but inert in this slice.** Issue #12
  wires it; this slice just makes sure the flag survives the CLI →
  RunConfig → loop pipe so #12 doesn't have to re-touch the dataclass.
* **stdlib only.** Enforced by ``tests/test_config.py``'s import-guard
  test.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from types import MappingProxyType
from typing import Any, Callable, Iterable, Literal, Mapping

from git_loopy.static_route import RoutePolicy
from git_loopy.host_yield import default_host_yield

# One hang-catching bound for every feedback-loop row, not a performance budget.
DEFAULT_GATE_TIMEOUT_SECONDS = 3600.0

__all__ = [
    "RunConfig",
    "SkillPolicyInput",
    "SkillPolicyInputs",
    "REASONING_EFFORT_ORDER",
    "REASONING_EFFORTS",
    "MODEL_REASONING_EFFORTS",
    "MODEL_ROSTER_CLI_VERSION",
    "SUPPORTED_MODELS",
    "DEFAULT_MAX_NMT_STRIKES",
    "DEFAULT_SEND_TIMEOUT_SECONDS",
    "DEFAULT_GATE_TIMEOUT_SECONDS",
    "TASK_TYPE_LABEL_PREFIX",
    "TASK_TYPE_KEYS",
    "EXECUTION_TASK_TYPE_KEYS",
    "RECOMMENDED_ROUTING",
    "TaskTypeError",
    "validate_task_type_key",
    "task_type_refusal",
    "EffortGateWarning",
    "ContextTierGateWarning",
    "GateWarning",
    "GatedEffort",
    "gate_reasoning_effort",
    "CONTEXT_TIERS",
    "DEFAULT_CONTEXT_TIER",
    "MODEL_CONTEXT_TIERS",
    "gate_context_tier",
    "RoutingSource",
    "RoutingLifecyclePosition",
    "RoutingResolution",
    "resolve_iteration_model",
    "static_route_applies",
]

#: The triage-label prefix the runner reads to route an Active issue. The key
#: *after* the prefix (e.g. ``task-type:docs`` -> ``docs``) indexes
#: :attr:`RunConfig.routing`. The runner **reads** this label and **never**
#: infers the task type from issue content (mirroring ``parallel-safe`` /
#: ``independent``); the ``[routing]`` table is the source of truth for valid keys.
TASK_TYPE_LABEL_PREFIX = "task-type:"

#: Per-model reasoning-effort capability matrix for the models the kit
#: officially supports. Maps each Copilot model id to the set of
#: reasoning-effort values that model accepts. An **empty set** means the
#: model does not support reasoning-effort configuration at all — the
#: live Copilot CLI hard-rejects ``session.create`` with
#: "does not support reasoning effort configuration" if a non-null
#: ``reasoningEffort`` is sent for such a model, so :mod:`git_loopy.cli`
#: forces ``reasoning_effort=None`` for them. Models absent from this
#: table are treated as "unknown": the CLI warns and passes them through
#: unchanged (the Copilot CLI is the final authority on model validity).
#:
#: Refresh observed rows from the SDK-pinned CLI's ``models.list`` output.
#: Compatibility rows retained for saved Config are not account-availability claims.
MODEL_REASONING_EFFORTS: dict[str, frozenset[str]] = {
    "auto": frozenset(),
    "claude-sonnet-5": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "claude-sonnet-5.5": frozenset(
        {"low", "medium", "high", "xhigh", "max"}
    ),
    "claude-sonnet-4.6": frozenset({"low", "medium", "high", "max"}),
    "claude-sonnet-4.5": frozenset(),
    "claude-haiku-5.5": frozenset(
        {"low", "medium", "high", "xhigh", "max"}
    ),
    "claude-haiku-4.5": frozenset(),
    "claude-opus-5.5": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "claude-opus-5": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "claude-opus-4.8": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "claude-opus-4.7": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "claude-opus-4.6": frozenset({"low", "medium", "high", "max"}),
    "gpt-6-astra": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "gpt-6.1-sol": frozenset(
        {"low", "medium", "high", "xhigh", "max"}
    ),
    "gpt-6-luna": frozenset(
        {"none", "low", "medium", "high", "xhigh", "max"}
    ),
    "gpt-6-sol": frozenset(
        {"none", "low", "medium", "high", "xhigh", "max"}
    ),
    "gpt-5.5": frozenset({"none", "low", "medium", "high", "xhigh"}),
    "gpt-5.4": frozenset({"none", "low", "medium", "high", "xhigh"}),
    "gpt-5.3-codex": frozenset({"low", "medium", "high", "xhigh"}),
    "gpt-5.4-mini": frozenset({"none", "low", "medium", "high", "xhigh"}),
    "gpt-5-mini": frozenset({"low", "medium", "high"}),
    "gemini-3.1-pro-preview": frozenset({"low", "medium", "high"}),
    "gemini-3.6-flash": frozenset({"minimal", "low", "medium", "high"}),
    "gemini-3.5-flash": frozenset({"minimal", "low", "medium", "high"}),
    "gpt-5.6-luna": frozenset(
        {"none", "low", "medium", "high", "xhigh", "max"}
    ),
    "gpt-5.6-sol": frozenset(
        {"none", "low", "medium", "high", "xhigh", "max"}
    ),
    "gpt-5.6-sol-fast": frozenset(
        {"none", "low", "medium", "high", "xhigh", "max"}
    ),
    "gpt-5.6-terra": frozenset(
        {"none", "low", "medium", "high", "xhigh", "max"}
    ),
    "grok-4.5": frozenset({"low", "medium", "high"}),
    "grok-4.6": frozenset({"low", "medium", "high", "xhigh"}),
    "grok-4.7": frozenset({"low", "medium", "high", "xhigh"}),
    "mai-code-1.1-flash": frozenset({"low", "medium", "high"}),
    "mai-code-2-flash": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "mai-code-1-flash-picker": frozenset({"low", "medium", "high"}),
    "gpt-6.1-terra": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "gemini-4-carbon": frozenset({"low", "medium", "high"}),
    "gemini-4-argon": frozenset({"low", "medium", "high"}),
    "gemini-4-hydrogen": frozenset({"low", "medium", "high"}),
    "gemini-4-neon": frozenset({"low", "medium", "high"}),
    "gpt-6.2-astra": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "gpt-6.2-sol": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "mai-code-2": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "gpt-6.3-astra": frozenset({"low", "medium", "high", "xhigh", "max"}),
}

#: The Copilot CLI version used to refresh the observed rows in
#: :data:`MODEL_REASONING_EFFORTS` — the stamp
#: ``conformance/model-roster.json`` already carries, restated in-language so a
#: **Run** can read it without reaching for a fixture that is not packaged
#: (#410). The Conformance suite holds the two in lockstep. Account-unlisted
#: compatibility rows retain their earlier effort values; context-tier fallback
#: rows are populated only when captured against this exact version.
#:
#: The roster is a **function of CLI version** (ADR-0019): ``models.list``
#: discards the vendor's advertised reasoning-effort array and substitutes a
#: table hardcoded in the CLI's own bundle. So this is not decoration — where it
#: differs from the CLI the SDK actually spawns, every gate verdict in the Run
#: was reached against a description of some *other* binary, and the divergence
#: is what the **Run readback** reports at Run start.
MODEL_ROSTER_CLI_VERSION = "1.0.112"

#: The model ids the kit officially supports (the keys of
#: :data:`MODEL_REASONING_EFFORTS`). :mod:`git_loopy.cli` uses this to
#: decide whether a requested model is "known" (full per-model effort
#: gating) or "unknown" (warn-and-pass-through).
SUPPORTED_MODELS: frozenset[str] = frozenset(MODEL_REASONING_EFFORTS)

#: Reasoning-effort values the kit accepts for the ``reasoning_effort``
#: knob, in stable low-to-high display order. Used by :mod:`git_loopy.cli`
#: help and :mod:`git_loopy.init` so operator-facing choices stay aligned.
#:
#: The live Copilot CLI vocabulary includes ``none`` and ``minimal`` as well
#: as the existing levels. ``reasoning_effort`` is forwarded to the SDK as a
#: plain ``str`` so values accepted by the CLI remain usable when an SDK type
#: stub lags. The per-model subset each model actually accepts lives in
#: :data:`MODEL_REASONING_EFFORTS`.
REASONING_EFFORT_ORDER: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)
#: Membership form of :data:`REASONING_EFFORT_ORDER`, used as the shared
#: syntactic gate (for example, to reject ``"ultra"``).
REASONING_EFFORTS: frozenset[str] = frozenset(REASONING_EFFORT_ORDER)

#: The root-session context tiers the Copilot CLI exposes. ``inherit`` is a
#: subagent-only setting and has no meaning for an Iteration.
CONTEXT_TIERS: frozenset[str] = frozenset({"default", "long_context"})
DEFAULT_CONTEXT_TIER = "default"

#: Per-model **context tier** capability, the tier half of the model roster
#: (:data:`MODEL_REASONING_EFFORTS` is the effort half). Maps a model id to the
#: root-session tiers it offers. A model **absent** from this table is
#: "unknown": the tier passes through untouched, exactly as an off-roster model
#: keeps its effort, because the live Copilot CLI is the authority.
#:
#: Captured from the SDK-pinned CLI (ADR-0019), not inferred from a model's
#: maximum window. A retained tier is not evidence of current availability.
#: ``auto`` is model-dependent.
#: Compatibility-only models have no tier row: their earlier effort data does
#: not establish current tier support.
MODEL_CONTEXT_TIERS: dict[str, frozenset[str]] = {
    "claude-sonnet-5": frozenset({"default", "long_context"}),
    "claude-haiku-4.5": frozenset({"default"}),
    "gpt-5.6-sol": frozenset({"default", "long_context"}),
    "gpt-5.6-sol-fast": frozenset({"default", "long_context"}),
    "gpt-5.6-luna": frozenset({"default", "long_context"}),
    "gpt-5.3-codex": frozenset({"default"}),
    "mai-code-1.1-flash": frozenset({"default"}),
    "mai-code-2-flash": frozenset({"default"}),
    "claude-haiku-5.5": frozenset({"default", "long_context"}),
    "claude-sonnet-5.5": frozenset({"default", "long_context"}),
    "gpt-6.1-sol": frozenset({"default", "long_context"}),
    "gpt-6-luna": frozenset({"default", "long_context"}),
    "gpt-6-sol": frozenset({"default", "long_context"}),
    "grok-4.6": frozenset({"default", "long_context"}),
    "grok-4.7": frozenset({"default", "long_context"}),
    "claude-opus-5.5": frozenset({"default", "long_context"}),
    "gpt-6-astra": frozenset({"default", "long_context"}),
    "gpt-6.1-terra": frozenset({"default", "long_context"}),
    "gemini-4-carbon": frozenset({"default", "long_context"}),
    "gemini-4-argon": frozenset({"default", "long_context"}),
    "gemini-4-hydrogen": frozenset({"default"}),
    "gemini-4-neon": frozenset({"default", "long_context"}),
    "gpt-6.2-astra": frozenset({"default", "long_context"}),
    "gpt-6.2-sol": frozenset({"default", "long_context"}),
    "mai-code-2": frozenset({"default"}),
    "gpt-6.3-astra": frozenset({"default", "long_context"}),
}

#: The seven permitted ``task-type`` -> ``(model, effort)`` routes
#: (decision #110). The guided setup surfaces, seeds, and renders this fixed
#: taxonomy; no operator-defined task-type key is accepted.
#:
#: Keyed by the bare task-type key (the part *after* :data:`TASK_TYPE_LABEL_PREFIX`,
#: matching :attr:`RunConfig.routing` and the ``[routing]`` config table), in the
#: fixed **presentation order** the guided walk surfaces. A 7-type core:
#:
#: ==================  ====================  ========
#: task-type key       Model                 Effort
#: ==================  ====================  ========
#: ``planning``        ``gpt-6-astra``       ``medium``
#: ``review``          ``claude-opus-5.5``   ``high``
#: ``implementation``  ``gpt-6.1-sol``       ``medium``
#: ``test``            ``gpt-6.1-sol``       ``medium``
#: ``docs``            ``gpt-6-astra``       ``low``
#: ``chore``           ``gpt-6.1-sol``       ``low``
#: ``bugfix``          ``gpt-6-astra``       ``medium``
#: ==================  ====================  ========
#:
#: **Provenance.** The maintainer's speed-first retune of **2026-11-06**,
#: recorded in ADR-0048, supersedes the 2026-10-12 evidence-calibrated values.
#: Each row is the fastest pair inside its Task type's Intelligence Index band,
#: scored by ``/model-scorecard`` with time to first answer token ranked first
#: and task-fit success second. Availability, efforts and tiers were verified
#: against the SDK-pinned harness (CLI 1.0.98); model quality rests on public
#: leaderboard evidence, not a routing measurement. Every chosen model supports
#: the authored preset's ``long_context`` tier.
#:
#: * **No routed pair holds** ``max``. The built-in legacy escalation rung is
#:   ``gpt-6.1-sol @ max``, a real pair change from every recommended route.
#:   ADR-0056 still spends that rung on the independent run-wide default.
#: * **A reasoning-incapable model is unroutable through** ``[routing]``. An
#:   effort supplied to an effort-incapable model — ``claude-haiku-4.5``,
#:   ``claude-sonnet-4.5``, ``auto``, whose roster entries are the empty set —
#:   **hard-rejects session creation** rather than downgrading (ADR-0019), so
#:   ``claude-haiku-4.5 @ none`` is not a configuration that exists. Invariant
#:   at four layers: this mapping's ``tuple[str, str]`` type,
#:   ``settings.table_routing``'s exactly-``{model, effort}`` demand, ``init``'s
#:   ``supported_efforts`` filter, and ``tests/test_config.py``'s uniform
#:   gates-clean assertion.
#: * **Review stays cross-vendor from the code-writing rows.** ``review`` is
#:   Anthropic while every other row is OpenAI, and ``review`` is never
#:   ``gpt-5.6-sol`` (ADR-0035's exclusion from a write-capable review Lane).
#:   The 2026-11-06 retune restores the property for ``docs``, ``planning`` and
#:   ``bugfix``, which the 2026-10-12 retune had given review's vendor. No vendor
#:   map or cross-entry mechanism enforces either property.
RECOMMENDED_ROUTING: Mapping[str, tuple[str, str]] = MappingProxyType(
    {
        "planning": ("gpt-6-astra", "medium"),
        "review": ("claude-opus-5.5", "high"),
        "implementation": ("gpt-6.1-sol", "medium"),
        "test": ("gpt-6.1-sol", "medium"),
        "docs": ("gpt-6-astra", "low"),
        "chore": ("gpt-6.1-sol", "low"),
        "bugfix": ("gpt-6-astra", "medium"),
    }
)

#: The closed task-type taxonomy in its stable presentation order.
TASK_TYPE_KEYS: tuple[str, ...] = tuple(RECOMMENDED_ROUTING)
# ADR-0088: Planning and Review never act as an issue's own Agent.
EXECUTION_TASK_TYPE_KEYS: tuple[str, ...] = tuple(
    key for key in TASK_TYPE_KEYS if key not in ("planning", "review")
)


class TaskTypeError(ValueError):
    """A task type outside :data:`TASK_TYPE_KEYS` was supplied.

    Carries the offending ``key`` alongside the message so a caller can name the
    remedy — a refusal an operator cannot act on locks them out of the Config
    they need to correct (#375).
    """

    def __init__(
        self, message: str, *, key: str, scope: Literal["global", "project"] | None = None
    ) -> None:
        super().__init__(message)
        self.key = key
        self.scope = scope


def validate_task_type_key(
    key: str, *, scope: Literal["global", "project"] | None = None
) -> str:
    """Return ``key`` when it belongs to the closed task-type taxonomy."""
    if key not in TASK_TYPE_KEYS:
        raise TaskTypeError(
            f"unsupported task type {key!r}; permitted keys: "
            f"{', '.join(TASK_TYPE_KEYS)}",
            key=key,
            scope=scope,
        )
    return key


def task_type_refusal(exc: TaskTypeError) -> str:
    """Render a *persisted* out-of-taxonomy **Task type** with the way to clear it.

    Lives beside the taxonomy because complying with a closed set is part of the
    set: the closure (#375) refuses an unknown key at every write seam, but a
    Config written before it already carries one, and every surface that reads
    that file — a Run, ``config list``, ``config get``, ``config routing set`` —
    is refused by the same key. ``git-loopy update`` repairs the Release-caused
    violation before those surfaces resolve the Config again.

    The offending key is named because it is usually **not** the one that was
    typed: ``routing set docs`` against a Config carrying a legacy ``custom`` is
    refused by ``custom``, and a message naming only that reads as the tool
    rejecting ``docs``.
    """
    if exc.scope is not None:
        remedy = f"`git-loopy update --{exc.scope}`"
    else:
        remedy = "`git-loopy update --project` or `git-loopy update --global`"
    return f"{exc}. Run {remedy} to repair the retired Config key."


#: Default SDK ``send_and_wait`` timeout (seconds). AFK iterations can run for
#: an hour or more, so the SDK's own 60s default is far too aggressive. Lives
#: here (not in :mod:`git_loopy.loop`) because it is now a persisted, resolver-fed
#: :class:`RunConfig` knob (issue #51): the loop reads
#: :attr:`RunConfig.send_timeout_seconds` rather than the env directly.
DEFAULT_SEND_TIMEOUT_SECONDS: float = 7200.0

#: How many **Strikes** an issue may be charged in one Run before it is skipped
#: (ADR-0070). The one default the CLI resolver, :class:`RunConfig` and the
#: attempt ledger share.
DEFAULT_MAX_NMT_STRIKES = 3


@dataclass(frozen=True)
class SkillPolicyInput:
    """One Skill-policy source, preserving absent versus explicit empty."""

    present: bool = False
    names: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.present and self.names:
            raise ValueError("an absent Skill-policy input cannot contain names")
        object.__setattr__(self, "names", tuple(sorted(set(self.names))))


@dataclass(frozen=True)
class SkillPolicyInputs:
    """Uncombined configured and invocation inputs for Skill-policy resolution."""

    project: SkillPolicyInput = field(default_factory=SkillPolicyInput)
    global_: SkillPolicyInput = field(default_factory=SkillPolicyInput)
    environment: SkillPolicyInput = field(default_factory=SkillPolicyInput)
    enable_skills: frozenset[str] = field(default_factory=frozenset)
    disable_skills: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "enable_skills", frozenset(self.enable_skills))
        object.__setattr__(self, "disable_skills", frozenset(self.disable_skills))


class EffortGateWarning(Enum):
    """Why :func:`gate_reasoning_effort` would warn — the caller owns surfacing it.

    A *signal*, not a rendered message: the gate stays presentation-free and pure
    so every caller (the run-wide resolver, the ``init`` seed, the per-issue
    routing seam #147) can phrase the warning in its own voice and apply its own
    suppression (e.g. the resolver only nags about a reasoning-incapable model
    when the operator asked for the effort *explicitly*).
    """

    #: The model id is not in the kit's roster; the pair is passed through
    #: unchanged (the Copilot CLI is the final authority on model validity).
    UNKNOWN_MODEL = "unknown_model"
    #: The model accepts no reasoning-effort configuration at all, but an effort
    #: was requested; it was dropped to ``None``.
    INCAPABLE_MODEL = "incapable_model"
    #: A known model was asked for an effort it does not accept; it was dropped
    #: to ``None`` (rather than passed through to a doomed ``session.create``).
    DROPPED_EFFORT = "dropped_effort"


class ContextTierGateWarning(Enum):
    """Why a requested context tier was downgraded by the model gate."""

    UNSUPPORTED_CONTEXT_TIER = "unsupported_context_tier"


GateWarning = EffortGateWarning | ContextTierGateWarning


@dataclass(frozen=True)
class GatedEffort:
    """The result of gating a ``(model, effort)`` pair against the roster.

    Attributes:
        model: The model id, returned verbatim — the gate never rewrites it.
        effort: The gated reasoning effort: the input effort when accepted (or
            when the model is unknown), otherwise ``None``.
        warning: The :class:`EffortGateWarning` signal, or ``None`` when the pair
            gated cleanly.
    """

    model: str
    effort: str | None
    warning: EffortGateWarning | None = None


def gate_reasoning_effort(model: str, effort: str | None) -> GatedEffort:
    """Gate a ``(model, effort)`` pair against the roster (:data:`MODEL_REASONING_EFFORTS`).

    The single shared effort gate (issue #145). Pure — no I/O — and exhaustively
    table-testable. Implements the locked policy:

    * **Unknown model** (not in the roster): pass the pair through unchanged and
      signal :attr:`~EffortGateWarning.UNKNOWN_MODEL`. Checked *first*, so an
      unknown model still signals even when ``effort`` is already ``None`` (the
      model itself is the concern) — matching the run-wide resolver's behaviour.
    * **Reasoning-incapable model** (empty effort set): force ``effort`` to
      ``None`` (the live CLI hard-rejects ``session.create`` otherwise) and signal
      :attr:`~EffortGateWarning.INCAPABLE_MODEL` *only* when an effort was set.
    * **Known model, effort accepted** (or ``effort`` already ``None``): keep the
      pair, no warning.
    * **Known model, effort not accepted**: drop ``effort`` to ``None`` and signal
      :attr:`~EffortGateWarning.DROPPED_EFFORT`.

    Args:
        model: The (base) model id.
        effort: The requested reasoning effort, or ``None``.

    Returns:
        A :class:`GatedEffort` carrying the gated pair and the warning signal.
    """
    allowed = MODEL_REASONING_EFFORTS.get(model)
    if allowed is None:
        return GatedEffort(
            model=model, effort=effort, warning=EffortGateWarning.UNKNOWN_MODEL
        )
    if not allowed:
        warning = EffortGateWarning.INCAPABLE_MODEL if effort is not None else None
        return GatedEffort(model=model, effort=None, warning=warning)
    if effort is None or effort in allowed:
        return GatedEffort(model=model, effort=effort, warning=None)
    return GatedEffort(
        model=model, effort=None, warning=EffortGateWarning.DROPPED_EFFORT
    )


def gate_context_tier(
    model: str | None, context_tier: str
) -> tuple[str, ContextTierGateWarning | None]:
    """Return the root-session context tier the resolved model actually offers.

    The run-level tier (ADR-0017) meets a per-task-type model, so tier validity
    is model-dependent and can only be settled *after* the model resolves — the
    same seam where reasoning effort is already gated. A model with no
    :data:`MODEL_CONTEXT_TIERS` row is left untouched; a model whose row omits
    the requested tier is **downgraded** to :data:`DEFAULT_CONTEXT_TIER` with a
    signal the resolver carries on its record, because the harness silently
    ignores an unavailable tier and erroring would make git-loopy stricter than
    the thing it wraps.
    """
    offered = MODEL_CONTEXT_TIERS.get(model) if model is not None else None
    if offered is not None and context_tier not in offered:
        return DEFAULT_CONTEXT_TIER, ContextTierGateWarning.UNSUPPORTED_CONTEXT_TIER
    return context_tier, None


class RoutingSource(Enum):
    """The closed provenance vocabulary of a :class:`RoutingResolution`.

    Why a pair was selected, and nothing else: it is deliberately silent about
    whether this is an issue's first attempt (that is
    :class:`RoutingLifecyclePosition`). ``ESCALATED`` is the one value that makes
    a rung pair's provenance true, and it cannot express a same-pair crash retry
    — which is exactly why the two axes are separate fields rather than one
    merged vocabulary.

    ``DEFAULTED_UNKNOWN_TASK_TYPE_KEY`` is a **Task type** the ``[routing]``
    table does not configure. A key outside the closed taxonomy never reaches a
    resolution at all: it is refused (#375, ADR-0029) before a source is chosen,
    because that key is one an unattended writer could mint as a real tracker
    label.

    ``DYNAMIC`` is the **Route selector**'s own answer (#561, ADR-0057), and it
    is a source rather than a flavour of ``ROUTED`` because the two are
    different claims about who decided: ``ROUTED`` says an operator wrote this
    pair down, ``DYNAMIC`` says a bounded assessment of live evidence elected
    it. Reading the second as the first would let a routing decision be quoted
    back as a human instruction.
    """

    ROUTED = "routed"
    DEFAULTED_NO_TASK_TYPE_LABEL = "defaulted_no_task_type_label"
    DEFAULTED_UNKNOWN_TASK_TYPE_KEY = "defaulted_unknown_task_type_key"
    DEFAULTED_CONFLICTING_TASK_TYPE_KEYS = "defaulted_conflicting_task_type_keys"
    DEFAULTED_EXPLICIT_OVERRIDE = "defaulted_explicit_override"
    ESCALATED = "escalated"
    DYNAMIC = "dynamic"


#: The **Routing sources** under which the operator's own authored choice
#: already settled the route, so **Dynamic routing** has nothing to add and no
#: **Route selector** call to buy (#561, ADR-0057). ``ROUTED`` is a
#: ``[routing]`` entry the operator wrote for this **Task type**;
#: ``DEFAULTED_EXPLICIT_OVERRIDE`` is a run-wide flag or environment pin, which
#: ADR-0057 keeps suppressing dynamic routing outright; ``ESCALATED`` is a rung
#: the operator explicitly configured, and an inherited built-in one never
#: reaches here because a selected policy drops it at Config resolution.
#:
#: Every *other* source is a route **nobody chose** — the run-wide default
#: standing in for an absent, unconfigured or ambiguous label — which is
#: precisely the unpinned work ADR-0057 hands to the selector.
_STATIC_ROUTE_SOURCES: frozenset[RoutingSource] = frozenset(
    {
        RoutingSource.ROUTED,
        RoutingSource.DEFAULTED_EXPLICIT_OVERRIDE,
        RoutingSource.ESCALATED,
    }
)


def static_route_applies(resolution: "RoutingResolution") -> bool:
    """Whether this resolution is already an operator-authored **Static route**.

    The question **Dynamic routing** asks before it spends anything: a
    selector call bought for an issue whose route the operator had already
    written is a credit spent to re-derive a decision that was not the
    runner's to make.

    Asked of the *resolution* rather than of the Config and the labels
    separately, because "which source chose this pair" is exactly what the
    resolution exists to record — and asking twice is how the two answers
    eventually disagree.
    """
    return resolution.source in _STATIC_ROUTE_SOURCES


class RoutingLifecyclePosition(Enum):
    """Where a resolution sits in an issue's per-Run attempt lifecycle."""

    FRESH = "fresh"
    RETRYING = "retrying"


@dataclass(frozen=True)
class RoutingResolution:
    """What one **Pickup** resolved, and why — the single source of routing truth.

    Every surface that reports a Pickup's model settings reads this record rather
    than recomputing the decision from labels and config, which is what made the
    provenance and the gate warnings unavailable everywhere but inside the
    resolver.

    Attributes:
        model: The gated model id, or ``None`` where the default defers the
            choice to the SDK.
        reasoning_effort: The gated effort, or ``None`` for "let the backend
            pick" — including where the gate dropped an effort the model rejects.
        context_tier: The run-level tier (ADR-0017) after gating against
            ``model``. A **triple** here while ``[routing]`` stays pairs: the
            tier does not vary by **Task type**, but its validity depends on the
            model the Task type selected.
        source: Why these settings were chosen.
        task_type_keys: The ``task-type`` label suffixes **exactly** as the
            tracker spelled them, in label order and unnormalised, so a readback
            shows what arrived rather than what was inferred.
        gate_warnings: Every signal the effort and tier gates raised. Carried
            here rather than discarded, which is why per-issue routing had no
            gate diagnostic in any stream.
        lifecycle_position: The attempt's position, independent of ``source``.
        effort_configurable: Whether the harness listing reported an effort
            dial for ``model``. ``None`` means the caller did not observe one:
            a null effort then stays the historical backend placeholder, and
            is not a no-dial claim. ``False`` is that observation — the model
            has no dial — and is distinct from deliberate omission (``True``
            with a null effort). Never inferred from the model name.
    """

    model: str | None
    reasoning_effort: str | None
    context_tier: str
    source: RoutingSource
    task_type_keys: tuple[str, ...]
    gate_warnings: tuple[GateWarning, ...]
    lifecycle_position: RoutingLifecyclePosition
    effort_configurable: bool | None = None

    def as_pickup_payload(self) -> dict[str, Any]:
        """This record as the routing half of a ``wrapper.pickup.bound`` payload.

        The record projects itself (#407) because a serial **Iteration** and a
        **Lane** both publish the pair they resolved, and two hand-written
        projections of one record is how the same Pickup ends up described two
        ways on one wire.

        The pair travels as ``model`` / ``effort``, the family's existing wire
        vocabulary for a **Routed pair** — a reader that can read a
        Contribution's pair reads a Pickup's the same way. The provenance
        travels as ``routing_source`` rather than ``source`` because the same
        payload's ``reason`` already answers "why" in the unrelated Pickup
        vocabulary (``order`` / ``priority`` / ``pin``), and one record
        carrying two differently-scoped answers to one word is unreadable.

        Every value is a JSON scalar or a list of them, and ``None`` is
        **kept** rather than dropped: a null ``effort`` is the gate having left
        the choice to the backend, which is a fact about the Pickup and not an
        absent field. ``effort_configurable`` is the exception: it is omitted
        unless the caller observed a listing, so an unobserved resolution stays
        wire-identical to a historical Pickup and absence supplies no no-dial
        claim.
        """
        payload = {
            "model": self.model,
            "effort": self.reasoning_effort,
            "context_tier": self.context_tier,
            "routing_source": self.source.value,
            "task_type_keys": list(self.task_type_keys),
            "gate_warnings": [warning.value for warning in self.gate_warnings],
            "lifecycle_position": self.lifecycle_position.value,
        }
        if self.effort_configurable is not None:
            payload["effort_configurable"] = self.effort_configurable
        return payload


@dataclass(frozen=True)
class RunConfig:
    """Frozen per-invocation configuration for the ``git-loopy`` runner.

    Attributes:
        model: Optional Copilot model id override. ``None`` lets the SDK
            pick its default (which respects ``~/.copilot`` config).
        reasoning_effort: Optional reasoning-effort override forwarded to
            ``copilot.CopilotClient.create_session``. One of ``"none"`` /
            ``"minimal"`` / ``"low"`` / ``"medium"`` / ``"high"`` /
            ``"xhigh"`` / ``"max"``, or ``None``. The string ``"none"``
            explicitly requests no reasoning; ``None`` lets the backend pick.
            Model id and reasoning effort are **separate axes**: the value here
            is sent verbatim while :attr:`model` carries a bare base id. Not
            every model accepts every effort — some accept no configuration at
            all — so :mod:`git_loopy.cli`
            gates this against :data:`MODEL_REASONING_EFFORTS` before
            composing the config. ``GIT_LOOPY_REASONING_EFFORT`` overrides the
            value derived from a ``GIT_LOOPY_MODEL`` suffix or the kit default.
        issue_source: ``"github"`` (default) for the GitHub-issue-backed
            collector or ``"prds"`` for the legacy local-markdown layout.
            This slice (#10) only implements ``"github"``; ``"prds"``
            lands in #11 and the loop raises :class:`NotImplementedError`
            for it.
        include_prs: Whether ``ready-for-agent`` pull requests (with an
            agent brief) join the AFK-ready pool alongside issues. ``None``
            (default) means "no explicit override" — the loop auto-detects
            the PR surface from ``docs/agents/issue-tracker.md`` (the
            ``PRs as a request surface: yes/no`` flag that
            ``/setup-git-loopy-skills`` writes and ``/triage`` reads). ``True`` /
            ``False`` force the behaviour regardless of that file. Only
            meaningful for ``issue_source == "github"``.
        max_iterations: Cap on iterations. ``0`` (the default) means
            unlimited.
        max_nmt_strikes: How many **Strikes** each issue gets in a Run before
            it is skipped (ADR-0070). Every Session outcome charges its issue
            one, except one a terminal account refusal caused; the Run never
            stops on Strikes. Must be ≥ 1.
        demotion_threshold: How many no-progress **Lane contributions** one
            **Routed pair** may accumulate in a Run before **Demotion** replaces
            its **Measured routing** entry with the next pair up the price
            staircase (#366, ADR-0030). Counted per pair, so it is unrelated to
            ``max_nmt_strikes`` — that one is charged per issue, and skips
            the issue. Must be ≥ 1.
        deny_tools: Tool names to reject at the SDK permission gate.
        deny_skills: Skill names (the ``arguments.skill`` value passed
            to the ``skill`` meta-tool) to reject.
        verbosity: 0 (default) / 1 (``-v``) / 2 (``-vv``) / 3 (``-vvv``).
        render_reasoning: ``False`` suppresses assistant reasoning output
            regardless of verbosity. Default ``True``.
        otel_enabled: ``True`` when OpenTelemetry tracing is enabled
            (either ``GIT_LOOPY_OTEL_ENABLED=1`` or
            ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set). The OTel wiring
            itself lands in issue #12; this slice just plumbs the flag.
        execution_host: The requested **Execution host** placement for this
            Run. ``"local"`` is the default; a distribution refuses an
            unsupported placement during preflight rather than silently falling
            back to local.
        host_yield: The local **Host yield policy**: ``utility`` on macOS by
            default, ``none`` elsewhere. Inherited by Run work, not its
            foreground Dashboard client.
        issue_pin: The invocation-scoped **Pin** (#396, ADR-0032): the single
            issue ``--issue N`` named, or ``None``. It bypasses the §3.2
            selection **order** and nothing else — an issue pinned here still
            has to be eligible, and one that is not fails the invocation at
            preflight rather than falling back to the head of the order.
            Deliberately not expressible as a label or an env var: both are
            globally scoped, and would point every concurrent Run at the same
            issue. Exactly one issue may be pinned; :mod:`git_loopy.cli`
            rejects a second ``--issue`` as a usage error.
        send_timeout_seconds: SDK ``send_and_wait`` timeout in seconds. A
            persisted knob (issue #51) resolved through the precedence chain
            (``GIT_LOOPY_SEND_TIMEOUT_SECONDS`` env > project Config > global
            Config > :data:`DEFAULT_SEND_TIMEOUT_SECONDS`) rather than read from
            the env inside the loop. Must be > 0.
        routing: Per-issue-type model routing (issue #146), a frozen map of
            ``task-type key -> (model, effort)`` built **once** by the config
            resolver from the ``[routing]`` config table (project overriding
            global per key). Empty when there is no ``[routing]`` block, or when
            an explicit ``--model`` / ``--reasoning-effort`` override (flag or
            env) suppresses routing run-wide — in which case every issue keeps
            resolving to the single global default, byte-for-byte as before.
            Stored as a read-only :class:`~types.MappingProxyType` so the frozen
            dataclass stays genuinely immutable across Iterations. The per-issue
            resolver (#147) reads this map and gates each pair; nothing consumes
            it in this slice.
        context_tier: Root-session context tier (ADR-0017). Run-level rather than
            a ``[routing]`` entry — it does not vary by **Task type** — and gated
            per-Iteration once the routed model resolves, because its validity
            depends on that model. ``--context-tier`` / ``GIT_LOOPY_CONTEXT_TIER``
            / Config resolve it through the ordinary precedence chain, but it is
            not a model/effort override and therefore never suppresses routing.
        context_tier_override: Whether a context-tier flag or environment override
            fixes Dynamic work to ``context_tier``. It does not constrain the
            Route selector's own tier or suppress model/effort selection.
        route_policy: Which **Route policy** the operator selected (#560, #561,
            ADR-0057). :attr:`~git_loopy.static_route.RoutePolicy.UNSELECTED` —
            the default — is the *absence* of a decision. Local saved Config without
            that decision is refused before work. Non-local activation remains
            deferred. A genuinely unconfigured local Run is not that legacy
            path: resolution marks :attr:`config_absent`, and shared preflight
            refuses before work. A hand-built config leaves the mark unset, so
            historical unselected callers keep the roster gates and the
            built-in **Escalation rung**. Non-local absence stays on that
            legacy path. ``STATIC`` selects ADR-0057's Static route, under
            which the selected model/effort/tier travel verbatim and are
            verified against the authenticated harness instead. ``DYNAMIC``
            selects **Dynamic routing**, under which an issue with no Static
            route for its **Task type** gets its route from the **Route
            selector** — and which is refused at preflight unless the four
            fields below and the Artificial Analysis key are all supplied.
        saved_config_present: Whether a nonempty project or global Config was
            loaded. Run-local startup state, not a Config key: an unselected
            policy on local saved Config requires explicit keep-or-migrate authority.
            Kept through detached startup so the worker uses the same verdict.
        config_absent: Whether resolution found no nonempty project or global
            Config. Also run-local, and not a Config key. Local absence with no
            named policy refuses before work. Defaults false so a hand-built
            config is not inferred as that absence. Kept through detached
            startup beside :attr:`saved_config_present`.
        route_policy_supplied: Whether a flag, environment variable, or saved
            table named the policy, including an explicit ``unselected``.
            Naming ``unselected`` keeps the legacy path for one Run. Leaving
            the name off a local no-Config Run is the refusal, not that path.
        routing_deadline_seconds: The finite wall-clock budget one Run may spend
            on routing work (#561, ADR-0057), or ``None`` for "not supplied".
            ``None`` is not a default of "unbounded": ADR-0057 requires an
            *explicit finite* value, so the absence refuses the policy rather
            than choosing a deadline on the operator's behalf. Must be > 0.
        routing_credit_allowance: The per-Run routing-credit allowance
            classification and selector calls are admitted against, or ``None``
            for "not supplied". A :class:`~decimal.Decimal` for the reason every
            other **Consumption** figure is one. It is an *admission* bound
            rather than a prepaid ceiling: a call already in flight when the
            allowance runs out still completes and still bills, and the
            overshoot is disclosed rather than described away. Must be ≥ 0.
        selector_concurrency: How many **Route selector** calls may be in flight
            at once, or ``None`` for "not supplied". Bounded rather than
            unbounded because a **Lane** per issue would otherwise buy one
            selector call per Lane simultaneously. Must be ≥ 1.
        route_associations: The operator-owned mapping from an Artificial
            Analysis model identity to the Copilot configuration it scored,
            spelled ``<copilot model>@<effort>`` (or a bare model where the
            model has no effort dial). ADR-0057 excludes a similar name and a
            model's own recollection as proof of identity, so there is
            deliberately no inference here: an identity this table does not
            carry is unevidenced and excluded, never guessed at. Stored as a
            read-only view for the reason :attr:`routing` is.

            The Artificial Analysis **API key is deliberately not a field**. It
            is operator-owned authorization held outside versioned Config and
            read from the environment at the point of use, and a
            :class:`RunConfig` is serialized verbatim into the detached Run's
            control payload — which is exactly the "exposing credentials" the
            policy rules out.
        swe_bench_associations: Optional exact mappings from official SWE-bench
            Verified model identities to Copilot configurations. They admit
            supporting assessment evidence only; they never participate in
            Artificial Analysis selector election.
        routing_suppressed: ``True`` only when an explicit model or effort
            override suppressed routing run-wide. Kept on the effective config
            so the per-issue resolver can report that distinct fallback source.
        skill_policy: Presence-aware project/global Config values, optional exact
            environment replacement, and temporary enable/disable overlays. These
            remain uncombined until the Effective Skill policy resolver consumes
            them at Run preflight.
        classifier_model: The model the **Task-type classifier** runs on
            (#377, ADR-0029), or ``None`` for "not configured". Deliberately a
            *separate* knob from :attr:`model`: borrowing the run-wide default
            would let it determine the **Task type**, and so the **Routed pair**,
            for every issue — an unmeasured prior governing every routing
            decision, and one that would appear nowhere as a routing input.
            ``None`` is an **absence, not a default**; the default is the
            cheapest pair on the live roster and is resolved from the price
            staircase by
            :func:`git_loopy.task_type_classifier.resolve_classifier_pair`, which
            is the only place that knows it.
        classifier_effort: The reasoning effort resolved alongside
            :attr:`classifier_model`, on the same terms.
        escalation_rung: The **Escalation rung** (#408) — the single
            ``(model, effort)`` pair an issue whose session ended in silent
            no-progress is retried at, once, for the rest of the Run — or
            ``None`` when escalation is not in force. ``None`` covers both
            ``[escalation] enabled = false`` and an explicit ``--model`` /
            ``--reasoning-effort`` pin, which suppresses escalation for the same
            reason it suppresses :attr:`routing`: an operator who named a model
            has taken that choice away from the runner. A **config-file-only**
            tier with no env var of its own, resolved by :mod:`git_loopy.cli`
            from the ``[escalation]`` block over its built-in
            ``_DEFAULT_ESCALATION_RUNG``. The pair is
            carried as authored; it is gated at resolution like a routed and a
            default pair, never before.
    """

    model: str | None = None
    reasoning_effort: str | None = None
    issue_source: Literal["github", "prds"] = "github"
    include_prs: bool | None = None
    max_iterations: int = 0
    max_nmt_strikes: int = DEFAULT_MAX_NMT_STRIKES
    demotion_threshold: int = 3
    deny_tools: frozenset[str] = field(default_factory=frozenset)
    deny_skills: frozenset[str] = field(default_factory=frozenset)
    verbosity: int = 0
    render_reasoning: bool = True
    otel_enabled: bool = False
    execution_host: str = "local"
    host_yield: str = field(default_factory=default_host_yield)
    #: Local macOS Runs hold a process-owned idle-system-sleep assertion.
    prevent_idle_sleep: bool = True
    send_timeout_seconds: float = DEFAULT_SEND_TIMEOUT_SECONDS
    #: None derives min(900 seconds, one tenth of the host's send timeout).
    wrap_up_lead_seconds: float | None = None
    gate_timeout_seconds: float = DEFAULT_GATE_TIMEOUT_SECONDS
    routing: Mapping[str, tuple[str, str | None]] = field(default_factory=dict)
    context_tier: str = DEFAULT_CONTEXT_TIER
    context_tier_override: bool = False
    route_policy: RoutePolicy = RoutePolicy.UNSELECTED
    saved_config_present: bool = False
    config_absent: bool = False
    route_policy_supplied: bool = False
    routing_deadline_seconds: float | None = None
    routing_credit_allowance: Decimal | None = None
    selector_concurrency: int | None = None
    route_associations: Mapping[str, str] = field(default_factory=dict)
    swe_bench_associations: Mapping[str, str] = field(default_factory=dict)
    routing_suppressed: bool = False
    skill_policy: SkillPolicyInputs = field(default_factory=SkillPolicyInputs)
    classifier_model: str | None = None
    classifier_effort: str | None = None
    issue_pin: int | None = None
    escalation_rung: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        from .lane_session import resolve_lead_time

        resolve_lead_time(self.send_timeout_seconds, self.wrap_up_lead_seconds)
        if (
            isinstance(self.gate_timeout_seconds, bool)
            or not math.isfinite(self.gate_timeout_seconds)
            or self.gate_timeout_seconds <= 0
        ):
            raise ValueError("gate_timeout_seconds must be a positive finite number")
        if self.issue_source not in ("github", "prds"):
            raise ValueError(
                f"issue_source must be 'github' or 'prds', got "
                f"{self.issue_source!r}"
            )
        if self.max_iterations < 0:
            raise ValueError(
                f"max_iterations must be ≥ 0 (0 = unlimited), got "
                f"{self.max_iterations}"
            )
        if self.max_nmt_strikes < 1:
            raise ValueError(
                f"max_nmt_strikes must be ≥ 1, got {self.max_nmt_strikes}"
            )
        if self.demotion_threshold < 1:
            raise ValueError(
                f"demotion_threshold must be ≥ 1, got {self.demotion_threshold}"
            )
        if self.verbosity < 0 or self.verbosity > 3:
            raise ValueError(
                f"verbosity must be in 0..3, got {self.verbosity}"
            )
        if self.issue_pin is not None and self.issue_pin < 1:
            raise ValueError(
                f"issue_pin must be a positive issue number, got {self.issue_pin}"
            )
        if self.send_timeout_seconds <= 0:
            raise ValueError(
                f"send_timeout_seconds must be > 0, got "
                f"{self.send_timeout_seconds}"
            )
        if (
            self.reasoning_effort is not None
            and self.reasoning_effort not in REASONING_EFFORTS
        ):
            raise ValueError(
                f"reasoning_effort must be one of "
                f"{list(REASONING_EFFORT_ORDER)} or None, got "
                f"{self.reasoning_effort!r}"
            )
        if self.context_tier not in CONTEXT_TIERS:
            raise ValueError(
                f"context_tier must be one of {sorted(CONTEXT_TIERS)}, got "
                f"{self.context_tier!r}"
            )
        # Normalize `routing` to a read-only view over a *private* copy so the
        # frozen dataclass is genuinely immutable (no aliasing back to the
        # caller's dict, no post-construction mutation) and stays safe to reuse
        # across every Iteration. Built once by the resolver (issue #146).
        routing = dict(self.routing)
        for key in routing:
            validate_task_type_key(key)
        object.__setattr__(self, "routing", MappingProxyType(routing))
        if (
            self.routing_deadline_seconds is not None
            and self.routing_deadline_seconds <= 0
        ):
            raise ValueError(
                f"routing_deadline_seconds must be > 0 when set, got "
                f"{self.routing_deadline_seconds}"
            )
        if (
            self.routing_credit_allowance is not None
            and self.routing_credit_allowance < 0
        ):
            raise ValueError(
                f"routing_credit_allowance must be ≥ 0 when set, got "
                f"{self.routing_credit_allowance}"
            )
        if self.selector_concurrency is not None and self.selector_concurrency < 1:
            raise ValueError(
                f"selector_concurrency must be ≥ 1 when set, got "
                f"{self.selector_concurrency}"
            )
        object.__setattr__(
            self, "route_associations", MappingProxyType(dict(self.route_associations))
        )
        object.__setattr__(
            self,
            "swe_bench_associations",
            MappingProxyType(dict(self.swe_bench_associations)),
        )


def _ignore_routing_warning(_message: str) -> None:
    """Default no-op ``warn`` sink so :func:`resolve_iteration_model` stays pure."""


def _gate_pair(
    pair: tuple[str | None, str | None],
    context_tier: str,
    route_policy: RoutePolicy = RoutePolicy.UNSELECTED,
) -> tuple[str | None, str | None, str, tuple[GateWarning, ...]]:
    """Gate a source pair and the run-level context tier against the model roster.

    A ``None`` model means "let the SDK pick its default"; it has nothing to gate,
    so the effort and the tier pass through untouched. A concrete model id is
    gated for effort against :data:`MODEL_REASONING_EFFORTS` and then — the model
    being settled — for tier against :data:`MODEL_CONTEXT_TIERS`. Both signals are
    returned rather than dropped; the caller carries them on its record.

    **A selected Route policy is not gated here at all** (#560, #561,
    ADR-0057). These tables are a hardcoded roster, and the accepted policy
    excludes a hardcoded roster as the source of a selected route's verdict:
    the authenticated harness the Run actually spawns is. Gating first would
    also make the two answers disagree in the one case that matters — a stale
    roster row would drop an effort the live harness accepts, and the route
    that then ran would not be the route selected. So the selected settings
    travel verbatim and
    :func:`git_loopy.static_route.validate_static_route` reaches the verdict
    before work. Under ``DYNAMIC`` the same holds for a second reason: every
    candidate the **Route selector** may propose was elected *from* that
    harness listing, so the roster's second opinion could only overrule a
    fresher one.
    """
    model, effort = pair
    if model is None or route_policy is not RoutePolicy.UNSELECTED:
        return model, effort, context_tier, ()
    gated_effort = gate_reasoning_effort(model, effort)
    gated_context_tier, context_warning = gate_context_tier(
        gated_effort.model, context_tier
    )
    warnings = tuple(
        warning
        for warning in (gated_effort.warning, context_warning)
        if warning is not None
    )
    return gated_effort.model, gated_effort.effort, gated_context_tier, warnings


def resolve_iteration_model(
    run_config: RunConfig,
    issue_labels: Iterable[str],
    *,
    warn: Callable[[str], None] = _ignore_routing_warning,
    lifecycle_position: RoutingLifecyclePosition = RoutingLifecyclePosition.FRESH,
    escalated_pair: tuple[str | None, str | None] | None = None,
    dynamic_route: tuple[str, str | None, str] | None = None,
    effort_configurable: bool | None = None,
) -> RoutingResolution:
    """Resolve the **Routing resolution** for one Iteration attempt (issue #147).

    The single load-bearing seam per-issue routing hangs off. A call site invokes
    it at **Active-issue pickup**: it filters the issue's ``task-type:<key>`` labels
    (:data:`TASK_TYPE_LABEL_PREFIX`), refuses any key outside the fixed
    :data:`TASK_TYPE_KEYS` taxonomy,
    selects a source pair per the locked table below, gates that pair
    (:func:`gate_reasoning_effort`, #145) and the run-level context tier
    (:func:`gate_context_tier`, ADR-0017), and returns all of it as one record.
    The global default is the run config's top-level ``(model, effort)``.

    This resolver is a pure reader of supplied routing inputs and labels; it does
    not infer Task type from issue content. The separate **Task-type classifier**
    (:mod:`git_loopy.task_type_classifier`) may infer a missing Task type before
    those labels reach this seam.

    It answers a record rather than a bare pair (#402) because *why* a pair was
    chosen is not recoverable from the pair: two surfaces reporting the same
    Pickup would each have to redo the decision, and the gate warnings raised on
    the way were computed and dropped, which is why per-issue routing had no gate
    diagnostic anywhere.

    Source-pair selection (decision #109):

    A key the table omits resolves to the global default as a *value*, so it is
    compared like any other rather than short-circuiting the comparison:

    ======================================  ===============  =============================
    ``task-type:`` labels on the issue      Source pair      :class:`RoutingSource`
    ======================================  ===============  =============================
    none                                    global default   ``DEFAULTED_NO_TASK_TYPE_LABEL``
    keys agreeing, all configured           that pair        ``ROUTED``
    keys agreeing, any one omitted          that pair        ``DEFAULTED_UNKNOWN_TASK_TYPE_KEY``
    >=2 keys, differing resolved values     global default   ``DEFAULTED_CONFLICTING_TASK_TYPE_KEYS``
    ======================================  ===============  =============================

    Only the conflict warns: it is the one case where the operator's own labelling
    is ambiguous. Every other fallback is *stated* on the record instead, and a
    gate correction is carried as a :data:`GateWarning` rather than narrated —
    surfacing either is a display decision, and the record is what a display reads.

    An **out-of-taxonomy** key never reaches a source at all: it is refused ahead
    of selection, including where routing is suppressed run-wide, because the
    refusal guards the label an unattended writer could mint (#375, ADR-0029).

    **Suppression.** An explicit ``--model`` / ``--reasoning-effort`` override
    (flag or env) suppresses routing for the whole Run: every issue resolves to
    the gated explicit pair under ``DEFAULTED_EXPLICIT_OVERRIDE``, which is a
    different fact from an issue that carried no label, and is recorded as one.

    **No I/O.** This function is pure and exhaustively unit-testable; the one
    warning it can emit surfaces through the injected ``warn`` callback (default
    no-op), which a call site wires to its per-issue warning channel.

    Args:
        run_config: The frozen run configuration carrying the routing map, the
            global-default ``(model, reasoning_effort)``, the run-level context
            tier, and whether an explicit override suppressed routing.
        issue_labels: The Active issue's labels (only ``task-type:`` ones matter).
        warn: Sink for the non-fatal conflicting-label advisory.
        lifecycle_position: The issue's attempt position, independent of source.
        escalated_pair: The configured escalation rung when this is an escalated
            retry. A later lifecycle owner (#408) supplies it; this resolver only
            gates and records it.
        dynamic_route: The complete ``(model, effort, context tier)`` a
            **Route selector** elected for this issue (#561, ADR-0057), or
            ``None``. Supplied on the same terms ``escalated_pair`` is — the
            caller does the I/O, this resolver does the provenance — and a
            *triple* rather than a pair because the selector elects the context
            tier too. It wins over every label-derived source, which is the
            whole of what "the selector decided this one" means, and it is
            never roster-gated: it was elected from the live harness listing.
        effort_configurable: Whether the caller observed an effort dial on the
            model this resolution will name, or ``None`` when it observed
            nothing. Recorded as supplied. This resolver does not read a
            listing and does not infer the fact from a null effort or a model
            name.

    Returns:
        The :class:`RoutingResolution` for this attempt.

    Raises:
        TaskTypeError: A ``task-type:`` label carries a key outside the closed
            taxonomy. The message names the key and the permitted set.
    """
    default: tuple[str | None, str | None] = (
        run_config.model,
        run_config.reasoning_effort,
    )
    routing = run_config.routing

    raw_keys: list[str] = []
    for label in issue_labels:
        if label.startswith(TASK_TYPE_LABEL_PREFIX):
            key = label[len(TASK_TYPE_LABEL_PREFIX) :]
            try:
                validate_task_type_key(key)
            except TaskTypeError:
                raise TaskTypeError(
                    f"unsupported task-type label {label!r} with key {key!r}; "
                    f"permitted keys: "
                    f"{', '.join(TASK_TYPE_KEYS)}",
                    key=key,
                ) from None
            raw_keys.append(key)

    keys = tuple(dict.fromkeys(raw_keys))
    if dynamic_route is not None:
        dynamic_model, dynamic_effort, dynamic_tier = dynamic_route
        return RoutingResolution(
            model=dynamic_model,
            reasoning_effort=dynamic_effort,
            context_tier=dynamic_tier,
            source=RoutingSource.DYNAMIC,
            task_type_keys=tuple(raw_keys),
            gate_warnings=(),
            lifecycle_position=lifecycle_position,
            effort_configurable=effort_configurable,
        )
    if escalated_pair is not None:
        pair = escalated_pair
        source = RoutingSource.ESCALATED
    elif run_config.routing_suppressed:
        pair = default
        source = RoutingSource.DEFAULTED_EXPLICIT_OVERRIDE
    elif not keys:
        pair = default
        source = RoutingSource.DEFAULTED_NO_TASK_TYPE_LABEL
    else:
        # An omitted key resolves to the global default as a *value*, so it takes
        # part in the comparison rather than short-circuiting it: `docs` routed
        # somewhere and an unconfigured `chore` disagree, and that ambiguity is
        # the one thing §14 asks for a warning about.
        resolved = [routing.get(key, default) for key in keys]
        if all(candidate == resolved[0] for candidate in resolved[1:]):
            pair = resolved[0]
            source = (
                RoutingSource.ROUTED
                if all(key in routing for key in keys)
                else RoutingSource.DEFAULTED_UNKNOWN_TASK_TYPE_KEY
            )
        else:
            labels = sorted(TASK_TYPE_LABEL_PREFIX + key for key in keys)
            warn(
                f"issue carries conflicting task-type labels {labels}; their "
                f"[routing] entries resolve to different (model, effort) pairs — "
                f"using the global default."
            )
            pair = default
            source = RoutingSource.DEFAULTED_CONFLICTING_TASK_TYPE_KEYS

    model, effort, context_tier, gate_warnings = _gate_pair(
        pair, run_config.context_tier, run_config.route_policy
    )
    return RoutingResolution(
        model=model,
        reasoning_effort=effort,
        context_tier=context_tier,
        source=source,
        task_type_keys=tuple(raw_keys),
        gate_warnings=gate_warnings,
        lifecycle_position=lifecycle_position,
        effort_configurable=effort_configurable,
    )
