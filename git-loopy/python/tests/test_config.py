"""Tests for :mod:`git_loopy.config`.

* :class:`RunConfig` is a frozen dataclass with sensible defaults.
* ``__post_init__`` validation rejects malformed configs eagerly.
* :class:`RunConfig` structurally satisfies
  :class:`git_loopy.session.SessionConfig` (the runtime-checkable
  Protocol used by :class:`~git_loopy.session.IterationSession`).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from git_loopy.config import RunConfig, SkillPolicyInputs
from git_loopy.session import SessionConfig


def test_run_config_defaults_are_safe() -> None:
    """A default :class:`RunConfig` constructs and exposes the expected fields."""
    cfg = RunConfig()
    assert cfg.model is None
    assert cfg.reasoning_effort is None
    assert cfg.issue_source == "github"
    assert cfg.max_iterations == 0
    assert cfg.max_nmt_strikes == 3
    assert cfg.deny_tools == frozenset()
    assert cfg.deny_skills == frozenset()
    assert cfg.verbosity == 0
    assert cfg.render_reasoning is True
    assert cfg.otel_enabled is False
    assert cfg.send_timeout_seconds == 7200.0


def test_run_config_send_timeout_default_matches_constant() -> None:
    """The default ``send_timeout_seconds`` is the module's shared constant."""
    from git_loopy.config import DEFAULT_SEND_TIMEOUT_SECONDS

    assert RunConfig().send_timeout_seconds == DEFAULT_SEND_TIMEOUT_SECONDS


def test_run_config_accepts_custom_send_timeout() -> None:
    """A resolved per-run timeout is preserved verbatim (now flows from the resolver)."""
    cfg = RunConfig(send_timeout_seconds=3600.0)
    assert cfg.send_timeout_seconds == 3600.0


def test_run_config_is_frozen() -> None:
    """Reassignment after construction is rejected (frozen dataclass)."""
    cfg = RunConfig()
    with pytest.raises(Exception):
        cfg.verbosity = 2  # type: ignore[misc]


def test_skill_policy_overlays_copy_mutable_inputs() -> None:
    """Frozen Skill-policy inputs do not retain mutable caller-owned sets."""
    enabled = {"alpha"}
    disabled = {"beta"}
    inputs = SkillPolicyInputs(  # type: ignore[arg-type]
        enable_skills=enabled,
        disable_skills=disabled,
    )

    enabled.add("later")
    disabled.add("later")

    assert inputs.enable_skills == frozenset({"alpha"})
    assert inputs.disable_skills == frozenset({"beta"})


def test_run_config_satisfies_session_config_protocol() -> None:
    """A :class:`RunConfig` is structurally a :class:`SessionConfig`.

    The Protocol is :func:`runtime_checkable`, so this is a real
    ``isinstance`` check, not just a type-checker promise. The loop
    slice depends on this — :class:`~git_loopy.session.IterationSession`
    takes a ``config: SessionConfig`` parameter, and the loop passes a
    bare :class:`RunConfig` to it.
    """
    cfg = RunConfig(
        deny_tools=frozenset({"a"}),
        deny_skills=frozenset({"b"}),
        verbosity=2,
        render_reasoning=False,
    )
    assert isinstance(cfg, SessionConfig)


@pytest.mark.parametrize(
    "field,value",
    [
        ("issue_source", "gitlab"),
        ("max_iterations", -1),
        ("max_nmt_strikes", 0),
        ("send_timeout_seconds", 0),
        ("send_timeout_seconds", -1.0),
        ("verbosity", 4),
        ("verbosity", -1),
        ("reasoning_effort", "medium-high"),
        ("reasoning_effort", "XHIGH"),
        ("reasoning_effort", ""),
    ],
)
def test_run_config_validation_rejects_invalid_values(field: str, value: object) -> None:
    """``__post_init__`` validates the load-bearing knobs."""
    kwargs: dict[str, object] = {field: value}
    with pytest.raises(ValueError):
        RunConfig(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "effort", ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
)
def test_run_config_accepts_valid_reasoning_effort(effort: str) -> None:
    """The documented reasoning-effort literals construct without raising."""
    cfg = RunConfig(reasoning_effort=effort)
    assert cfg.reasoning_effort == effort


def test_run_config_has_no_pricing_file_knob() -> None:
    """#330 deleted the price table, so there is no override left to preserve.

    Kept as a fence rather than simply removed: re-adding the field would mean
    re-adding a hand-maintained price table, which ADR-0026 forbids.
    """
    with pytest.raises(TypeError):
        RunConfig(pricing_file=Path("/nowhere/pricing.toml"))  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# routing: the frozen per-issue-type map (issue #146). Built once by the
# resolver; RunConfig only stores it as an immutable, read-only mapping.
# ---------------------------------------------------------------------------


def test_run_config_routing_defaults_empty() -> None:
    """A default :class:`RunConfig` carries an empty routing map (back-compat)."""
    assert dict(RunConfig().routing) == {}


def test_run_config_routing_preserves_entries() -> None:
    cfg = RunConfig(
        routing={
            "planning": ("claude-opus-4.8", "max"),
            "docs": ("gpt-5-mini", "medium"),
        }
    )
    assert cfg.routing["planning"] == ("claude-opus-4.8", "max")
    assert cfg.routing["docs"] == ("gpt-5-mini", "medium")


def test_run_config_routing_is_read_only_mapping() -> None:
    """The stored routing map rejects mutation (a genuine frozen map)."""
    cfg = RunConfig(routing={"planning": ("claude-opus-4.8", "max")})
    with pytest.raises(TypeError):
        cfg.routing["docs"] = ("gpt-5-mini", "low")  # type: ignore[index]


def test_run_config_routing_copies_input_not_aliased() -> None:
    """Mutating the source dict after construction never leaks into the config."""
    src = {"planning": ("claude-opus-4.8", "max")}
    cfg = RunConfig(routing=src)
    src["planning"] = ("changed", "low")
    assert cfg.routing["planning"] == ("claude-opus-4.8", "max")


def test_supported_models_matrix_covers_pinned_catalog_and_compatibility_ids() -> None:
    """Pin CLI 1.0.112's observed capabilities without dropping compatibility IDs."""
    from git_loopy.config import (
        MODEL_REASONING_EFFORTS,
        REASONING_EFFORTS,
        SUPPORTED_MODELS,
    )

    expected = {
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

    assert tuple(MODEL_REASONING_EFFORTS) == tuple(expected)
    assert MODEL_REASONING_EFFORTS == expected
    assert SUPPORTED_MODELS == frozenset(expected)
    for model, efforts in MODEL_REASONING_EFFORTS.items():
        assert efforts <= REASONING_EFFORTS, model


@pytest.mark.parametrize("model", ["mai-code-2-flash", "mai-code-2"])
def test_mai_code_2_accepts_max_but_not_long_context(model: str) -> None:
    from git_loopy.config import (
        ContextTierGateWarning,
        gate_context_tier,
        gate_reasoning_effort,
    )

    gated = gate_reasoning_effort(model, "max")
    assert (gated.model, gated.effort, gated.warning) == (
        model, "max", None,
    )
    assert gate_context_tier(model, "default") == ("default", None)
    assert gate_context_tier(model, "long_context") == (
        "default", ContextTierGateWarning.UNSUPPORTED_CONTEXT_TIER,
    )


@pytest.mark.parametrize(
    ("model", "effort", "context_tier", "expected_tier"),
    [
        ("gemini-4-carbon", "high", "long_context", "long_context"),
        ("gemini-4-argon", "high", "long_context", "long_context"),
        ("gemini-4-neon", "high", "long_context", "long_context"),
        ("gemini-4-hydrogen", "high", "long_context", "default"),
        ("gpt-6.1-terra", "max", "long_context", "long_context"),
        ("gpt-6.2-astra", "max", "long_context", "long_context"),
        ("gpt-6.2-sol", "max", "long_context", "long_context"),
    ],
)
def test_new_pinned_models_gate_observed_efforts_and_context(
    model: str, effort: str, context_tier: str, expected_tier: str,
) -> None:
    from git_loopy.config import gate_context_tier, gate_reasoning_effort

    gated = gate_reasoning_effort(model, effort)
    assert (gated.model, gated.effort, gated.warning) == (model, effort, None)
    tier, warning = gate_context_tier(model, context_tier)
    assert tier == expected_tier
    assert (warning is not None) == (context_tier != expected_tier)


@pytest.mark.parametrize(
    ("effort", "expected_effort", "warning"),
    [("none", None, "dropped_effort"), (None, None, None), ("max", "max", None)],
)
def test_gpt_6_1_sol_gates_against_the_pinned_harness(
    effort: str | None, expected_effort: str | None, warning: str | None,
) -> None:
    from git_loopy.config import gate_reasoning_effort

    gated = gate_reasoning_effort("gpt-6.1-sol", effort)
    assert gated.model == "gpt-6.1-sol"
    assert gated.effort == expected_effort
    assert (gated.warning.value if gated.warning else None) == warning


def test_recommended_routing_is_the_locked_core() -> None:
    """The recommended core is the 7-type mapping in presentation order.

    Keyed by the bare ``task-type`` key (matching :attr:`RunConfig.routing` and
    the ``[routing]`` config table), in the fixed key order the guided-setup
    surfaces present. ``bugfix`` is the seventh key (#294) and is **appended**,
    so the original six keep the sequence the guided walk shipped with.

    These are ADR-0048's 2026-11-06 speed-first values. Review stays on
    Anthropic, every other row on OpenAI, and no row spends the ``max``
    escalation rung.
    """
    from git_loopy.config import RECOMMENDED_ROUTING

    assert dict(RECOMMENDED_ROUTING) == {
        "planning": ("gpt-6-astra", "medium"),
        "review": ("claude-opus-5.5", "high"),
        "implementation": ("gpt-6.1-sol", "medium"),
        "test": ("gpt-6.1-sol", "medium"),
        "docs": ("gpt-6-astra", "low"),
        "chore": ("gpt-6.1-sol", "low"),
        "bugfix": ("gpt-6-astra", "medium"),
    }
    # Ladder order is load-bearing: the guided walk presents the core in this
    # sequence, so a plain set/dict-equality check is not enough.
    assert tuple(RECOMMENDED_ROUTING) == (
        "planning",
        "review",
        "implementation",
        "test",
        "docs",
        "chore",
        "bugfix",
    )


def test_recommended_routing_is_a_read_only_mapping() -> None:
    """The shared recommended core rejects mutation (one canonical constant)."""
    from git_loopy.config import RECOMMENDED_ROUTING

    with pytest.raises(TypeError):
        RECOMMENDED_ROUTING["planning"] = ("gpt-5-mini", "low")  # type: ignore[index]


def test_recommended_routing_pairs_are_valid_against_the_roster() -> None:
    """Every recommended pair gates clean — no row is merely tolerated.

    "Valid against the roster's per-model accepted-effort sets" means the pair
    passes :func:`gate_reasoning_effort` without being rewritten or warned — the
    same gate a routed pair flows through at Active-issue pickup.

    Until #401 one row was deliberately not clean: ``chore`` routed to
    ``claude-haiku-4.5``, whose roster entry is the empty set, so the gate
    dropped the effort and warned :attr:`EffortGateWarning.INCAPABLE_MODEL`.
    That is now understood to be worse than untidy — an effort supplied to an
    effort-incapable model **hard-rejects session creation** rather than
    downgrading (ADR-0019), so the shipped table would have aborted every
    ``task-type:chore`` Iteration the moment the corpus carried the label. The
    carve-out is gone and the assertion is uniform: a reasoning-incapable model
    is **unroutable** through ``[routing]``.
    """
    from git_loopy.config import (
        MODEL_REASONING_EFFORTS,
        RECOMMENDED_ROUTING,
        gate_reasoning_effort,
    )

    for key, (model, effort) in RECOMMENDED_ROUTING.items():
        assert model in MODEL_REASONING_EFFORTS, key
        assert MODEL_REASONING_EFFORTS[model] != frozenset(), key
        assert effort in MODEL_REASONING_EFFORTS[model], key
        gated = gate_reasoning_effort(model, effort)
        assert (gated.model, gated.effort) == (model, effort), key
        assert gated.warning is None, key


@pytest.mark.parametrize(
    ("task_type", "model", "effort"),
    [
        ("planning", "gpt-6-astra", "medium"),
        ("review", "claude-opus-5.5", "high"),
        ("implementation", "gpt-6.1-sol", "medium"),
        ("test", "gpt-6.1-sol", "medium"),
        ("docs", "gpt-6-astra", "low"),
        ("chore", "gpt-6.1-sol", "low"),
        ("bugfix", "gpt-6-astra", "medium"),
    ],
)
def test_recommended_routes_resolve_with_explicit_long_context(
    task_type: str, model: str, effort: str,
) -> None:
    from git_loopy import cli
    from git_loopy.config import (
        MODEL_CONTEXT_TIERS,
        RECOMMENDED_ROUTING,
        resolve_iteration_model,
    )

    warnings: list[str] = []
    run = cli.resolve_config(
        cli.build_parser().parse_args([]),
        {},
        project={
            "context_tier": "long_context",
            "routing": {
                key: {"model": pair[0], "effort": pair[1]}
                for key, pair in RECOMMENDED_ROUTING.items()
            },
        },
        global_={},
        warn=warnings.append,
    ).run
    resolution = resolve_iteration_model(run, [f"task-type:{task_type}"])

    assert (
        resolution.model, resolution.reasoning_effort, resolution.context_tier,
    ) == (model, effort, "long_context")
    assert resolution.gate_warnings == ()
    assert warnings == []
    assert "long_context" in MODEL_CONTEXT_TIERS[model]


def test_the_default_pair_spends_the_ceiling_and_no_routed_pair_does() -> None:
    """The run-wide default is ``gpt-6.1-sol @ max`` — the top of the ladder.

    ADR-0056 supersedes ADR-0036, which held the default one rung *below* the
    escalation rung so that unclassified work had somewhere to escalate to.
    That rung is now spent up front: the first attempt is the one that matters,
    and a retry that only fires after a wasted session is worth less than the
    strength it withheld.

    The consequence is asserted rather than hidden — the **default pair equals
    the escalation rung**, so escalation on *unclassified* work is a no-op. It
    is a real pair change for every classified issue, because ADR-0048's rule
    survives untouched: **no** recommended routed pair holds ``max``.
    """
    from git_loopy import cli
    from git_loopy.config import RECOMMENDED_ROUTING, REASONING_EFFORT_ORDER

    assert (cli._DEFAULT_MODEL, cli._DEFAULT_REASONING_EFFORT) == (
        "gpt-6.1-sol",
        "max",
    )
    rung_effort = "max"
    ladder = REASONING_EFFORT_ORDER
    assert ladder.index(cli._DEFAULT_REASONING_EFFORT) == len(ladder) - 1
    assert cli._DEFAULT_ESCALATION_RUNG == (
        cli._DEFAULT_MODEL,
        cli._DEFAULT_REASONING_EFFORT,
    )
    for key, (_model, effort) in RECOMMENDED_ROUTING.items():
        assert effort != rung_effort, key


def _tracked_project_config() -> dict[str, object]:
    """This repository's own tracked ``git-loopy/config.toml``, or a skip.

    The file is *tracked in git*, so it is effectively shipped: it is the
    flagship consumer of everything ``[routing]`` promises, and an operator
    reading it learns what the kit's own maintainers run on.
    """
    import tomllib

    for parent in Path(__file__).resolve().parents:
        tracked = parent / "git-loopy" / "config.toml"
        if tracked.is_file():
            return tomllib.loads(tracked.read_text(encoding="utf-8"))
    pytest.skip("tracked project Config not found (installed-wheel run)")


def _pin_built_in_roster(monkeypatch: pytest.MonkeyPatch) -> None:
    """Judge the tracked Config against the built-in roster alone.

    The supported set is the built-in roster unioned with whatever this machine's
    harness was last observed to offer (ADR-0019 amendment). A developer whose
    harness serves the tracked model would therefore see no warning while CI,
    which has no harness and no cache, would see one. Pinning the built-in roster
    keeps this a statement about the shipped file rather than about the machine
    the suite happens to run on.
    """
    from git_loopy import cli
    from git_loopy.config import MODEL_REASONING_EFFORTS

    monkeypatch.setattr(
        cli,
        "supported_models",
        lambda *_args, **_kwargs: frozenset(MODEL_REASONING_EFFORTS),
    )


def test_the_tracked_project_config_selects_its_run_level_triple(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tracked static preset explicitly selects its run-level triple."""
    from git_loopy import cli
    from git_loopy.static_route import RoutePolicy

    _pin_built_in_roster(monkeypatch)
    warnings: list[str] = []
    run = cli.resolve_config(
        cli.build_parser().parse_args([]),
        {},
        project=_tracked_project_config(),
        global_={},
        warn=warnings.append,
    ).run

    assert (run.model, run.reasoning_effort, run.context_tier) == (
        "claude-opus-5.5", "high", "long_context",
    )
    assert run.route_policy is RoutePolicy.STATIC
    assert warnings == []


def test_the_tracked_project_config_preserves_all_task_type_routes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every route survives resolution, and every pair is on the roster.

    The tracked Config routes ``implementation`` to an on-roster model, so
    resolution is silent. The off-roster warning-and-pass-through path this
    file used to exercise incidentally is covered directly, against a synthetic
    Config, in ``test_config_resolver.py``.

    The built-in roster is still pinned, so the silence is a statement about the
    shipped file rather than about the harness this machine last observed.
    """
    from git_loopy import cli

    _pin_built_in_roster(monkeypatch)
    warnings: list[str] = []
    run = cli.resolve_config(
        cli.build_parser().parse_args([]),
        {},
        project=_tracked_project_config(),
        global_={},
        warn=warnings.append,
    ).run

    assert dict(run.routing) == {
        "planning": ("gpt-6-astra", "medium"),
        "review": ("claude-opus-5.5", "high"),
        "implementation": ("gpt-6.1-sol", "medium"),
        "test": ("gpt-6.1-sol", "medium"),
        "docs": ("gpt-6-astra", "low"),
        "chore": ("gpt-6.1-sol", "low"),
        "bugfix": ("gpt-6-astra", "medium"),
    }
    assert warnings == []
