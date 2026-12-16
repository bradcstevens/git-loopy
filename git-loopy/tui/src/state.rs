//! The pure Dashboard state: Events in, per-Run ledger out.
//!
//! Nothing here knows about a terminal, a zone, or a transport. Every instant
//! is UTC, every duration is derived from Event timestamps, and the whole
//! structure is a plain value the projection reads. That is what lets the same
//! reducer serve the standalone helper, the future in-process Rust
//! Orchestrator, and a replay of a JSONL Log.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::Value;

use crate::activity::ActivityAgents;
use crate::drain::SerialDrainTracker;
use crate::event::{
    AutoClosed, CommitRecorded, ContextWindowSample, ContributionEnd, ContributionIdentity, Event,
    EventPayload, ExecutionHostDeclaration, InsightCapabilities, IssueRef, IterationEnd,
    IterationIssue, IterationSummary, LaneSlot, Pickup, PrAdvanced, ReleaseAdvanced,
    RoutingDelivery, RoutingDeliveryStatus, RoutingPrepared, RoutingResolved, StopRequested,
    SubagentLifecycle, ToolCall, ROUTE_ELECTED, ROUTE_PREPARATION_PROPOSED,
    ROUTE_PREPARATION_REUSABLE, ROUTE_PREPARATION_STATIC, ROUTE_PREPARATION_UNAVAILABLE,
    ROUTE_REVALIDATED,
};
use crate::timestamp::Timestamp;

/// Issue lifecycle statuses within a Run (`GLOSSARY.md` glossary).
pub(crate) const STATUS_QUEUED: &str = "queued";
pub(crate) const STATUS_ACTIVE: &str = "active";
/// Finished, still holding its Lane, waiting for the Integration backlog.
pub(crate) const STATUS_PARKED: &str = "parked";
/// In the Integration backlog, waiting its turn.
pub(crate) const STATUS_ADMITTED: &str = "admitted";
/// Holding Integration's serialization: the private stage is being cut,
/// merged, and gated. Phase age starts here, not at admission.
pub(crate) const STATUS_INTEGRATING: &str = "integrating";
/// A Recovery attempt is in its Agent session. Phase age restarts here.
pub(crate) const STATUS_RECOVERING: &str = "recovering";
pub(crate) const STATUS_GONE: &str = "gone";
pub(crate) const STATUS_NO_PROGRESS: &str = "no-progress";
pub(crate) const STATUS_CLOSED: &str = "closed";
pub(crate) const STATUS_ADVANCED: &str = "advanced";

/// Run statuses shown in the header band.
pub(crate) const RUN_STARTING: &str = "starting";
pub(crate) const RUN_RUNNING: &str = "running";
pub(crate) const RUN_DRAINING: &str = "draining";
/// The second operator Stop: cancellation requested, salvage and finalization
/// still running. Not terminal — the Run's own outcome ends it.
pub(crate) const RUN_STOPPING: &str = "stopping";

/// The active Wind-down as Events, rather than the local Dashboard, established it.
#[derive(Clone, Debug)]
pub(crate) struct WindDown {
    pub(crate) cause: String,
    pub(crate) stage: String,
    pub(crate) draining: i64,
}

/// The Log-line kind for a key structured Event (a commit, a tool call).
const LOG_EVENT: &str = "event";

/// The Log-line kind for an Agent's own message, as the Python core names it.
const LOG_MESSAGE: &str = "message";

/// The Log-line kind for an Agent's reasoning, opened by [`THINKING_MARKER`].
const LOG_REASONING: &str = "reasoning";

/// The line that opens a reasoning block, matching the Python core.
const THINKING_MARKER: &str = "✻ Thinking:";

/// The cap on one rendered tool-argument value, matching the Python core, so
/// a tool line stays one tidy row.
const COMPACT_VALUE_CHARS: usize = 60;

/// The short-SHA width the Log line prints, matching the Python core.
const SHORT_SHA_LENGTH: usize = 10;

/// Bounded per-issue Log tail. The complete record stays in the JSONL replay
/// Log on disk (ADR-0003), so a long Run cannot grow memory without limit.
pub(crate) const LOG_TAIL_LINES: usize = 200;

/// The Run-scoped inputs the Event stream does not carry.
#[derive(Clone, Debug, Default)]
pub struct RunInputs {
    /// The resolved model for the Run.
    pub model: Option<String>,
    /// The resolved reasoning effort for the Run.
    pub reasoning_effort: Option<String>,
}

/// Execution-host provenance folded from the Event stream.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ExecutionHostProvenance {
    pub placement: String,
    pub isolation_grade: String,
    pub capacity: Option<i64>,
    pub starting_lane_limit: Option<i64>,
}

impl Default for ExecutionHostProvenance {
    fn default() -> Self {
        Self {
            placement: "unknown".to_string(),
            isolation_grade: "unknown".to_string(),
            capacity: None,
            starting_lane_limit: None,
        }
    }
}

impl From<&ExecutionHostDeclaration> for ExecutionHostProvenance {
    fn from(declaration: &ExecutionHostDeclaration) -> Self {
        Self {
            placement: declaration
                .placement
                .clone()
                .unwrap_or_else(|| "unknown".to_string()),
            isolation_grade: declaration
                .isolation_grade
                .clone()
                .unwrap_or_else(|| "unknown".to_string()),
            capacity: declaration.capacity,
            starting_lane_limit: declaration.starting_lane_limit,
        }
    }
}

impl RunInputs {
    /// The inputs for a Run resolved to `model` at `reasoning_effort`.
    pub fn new(model: impl Into<String>, reasoning_effort: impl Into<String>) -> Self {
        Self {
            model: Some(model.into()),
            reasoning_effort: Some(reasoning_effort.into()),
        }
    }
}

/// One line of an issue's bounded Log.
#[derive(Clone, Debug)]
pub(crate) struct LogLine {
    /// Position in this issue's Log, including lines no longer retained.
    pub(crate) ordinal: usize,
    pub(crate) at: Option<Timestamp>,
    pub(crate) kind: String,
    pub(crate) content: LogContent,
}

#[derive(Clone, Debug)]
pub(crate) enum LogContent {
    Text(String),
    Preparation(Box<RoutingPrepared>),
    Resolution(Box<RoutingResolved>),
}

/// A running billed total that latches to *unknown* the moment a term is
/// missing.
///
/// Mirrors the Python `UsageTally`'s latched totals: a sum missing one of its
/// terms understates the work rather than describing it. Reporting a zero would
/// say the Iteration was free rather than that nobody reported what it cost, so
/// a single missing term latches the whole total to unknown, permanently, and
/// it projects as `null`. A total that was never observed at all is likewise
/// unknown.
#[derive(Clone, Copy, Debug, Default)]
pub(crate) struct BilledTotal {
    total: f64,
    observed: bool,
    unknown: bool,
}

#[derive(Clone, Debug, Default)]
pub(crate) struct RunConsumption {
    pub(crate) tokens_in: i64,
    pub(crate) tokens_out: i64,
    pub(crate) credits: BilledTotal,
    pub(crate) premium_requests: BilledTotal,
}

impl BilledTotal {
    /// Fold one reported term in, or latch to unknown when the term is missing.
    fn add(&mut self, sample: Option<f64>) {
        match sample {
            Some(value) => {
                self.total += value;
                self.observed = true;
            }
            None => self.unknown = true,
        }
    }

    /// Fold another latched total in, carrying its unknown across.
    fn merge(&mut self, other: BilledTotal) {
        if other.unknown {
            self.unknown = true;
        }
        if other.observed {
            self.total += other.total;
            self.observed = true;
        }
    }

    /// The total, or `None` when unknown or never observed.
    pub(crate) fn value(&self) -> Option<f64> {
        if self.unknown || !self.observed {
            None
        } else {
            Some(self.total)
        }
    }
}

/// The **Routing resolution** one **Pickup** reached, as the Dashboard reads
/// it: the gated pair, context tier, and **Routing source** that chose it.
///
/// A reported null Dynamic effort means no dial. Keep it distinct from an
/// unreported effort so historical sparse records retain their interpretation.
/// `effort_configurable` is a recorded observation; absence is not a claim.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct ResolvedRoute {
    pub(crate) model: Option<String>,
    pub(crate) effort: Option<Option<String>>,
    pub(crate) context_tier: Option<String>,
    pub(crate) source: Option<String>,
    pub(crate) lifecycle_position: Option<String>,
    pub(crate) effort_configurable: Option<bool>,
}

impl ResolvedRoute {
    /// Read a resolution off a bound **Pickup**, or `None` if it carried none.
    ///
    /// Every routing field is optional-when-present (contract 1.21), so a
    /// Runner that routes nothing emits the binding exactly as it always did
    /// and must not be read as having routed to a null pair.
    pub(crate) fn from_pickup(pickup: &Pickup) -> Option<Self> {
        if pickup.model.is_none()
            && pickup.effort.is_none()
            && pickup.context_tier.is_none()
            && pickup.routing_source.is_none()
            && pickup.lifecycle_position.is_none()
        {
            return None;
        }
        Some(Self {
            model: pickup.model.clone().flatten(),
            effort: pickup.effort.clone(),
            // `default` was historically implicit in the Dashboard. Retain that
            // compact projection while making an explicit non-default tier visible.
            context_tier: pickup
                .context_tier
                .clone()
                .filter(|context_tier| context_tier != "default"),
            source: pickup.routing_source.clone(),
            lifecycle_position: pickup.lifecycle_position.clone(),
            effort_configurable: pickup.effort_configurable,
        })
    }
}

/// The delivery state of publishing one final route to an external tracker.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct RouteDelivery {
    pub(crate) status: RoutingDeliveryStatus,
    pub(crate) identity: Option<String>,
    pub(crate) label: Option<String>,
}

impl RouteDelivery {
    fn from_event(delivery: &RoutingDelivery) -> Self {
        Self {
            status: delivery.status,
            identity: non_empty(delivery.identity.as_deref()),
            label: non_empty(delivery.label.as_deref()),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct RoutePreparation {
    pub(crate) state: String,
    pub(crate) model: Option<String>,
    pub(crate) effort: Option<Option<String>>,
    pub(crate) context_tier: Option<String>,
    pub(crate) summary: Option<String>,
    pub(crate) proposal_id: Option<String>,
    pub(crate) prepared_at: Option<String>,
    pub(crate) valid_until: Option<String>,
    pub(crate) relevant_input_identity: Option<String>,
    pub(crate) selector_model: Option<String>,
    pub(crate) selector_effort: Option<Option<String>>,
    pub(crate) selector_context_tier: Option<String>,
    pub(crate) evidence_source: Option<String>,
    pub(crate) source_model_identity: Option<String>,
    pub(crate) evidence_retrieved_at: Option<String>,
    pub(crate) capabilities_retrieved_at: Option<String>,
    pub(crate) measurement_at: Option<String>,
    pub(crate) benchmark_version: Option<String>,
    pub(crate) conditions: Option<String>,
    pub(crate) routing_overshot: Option<bool>,
    pub(crate) detail: Option<String>,
    pub(crate) reason: Option<String>,
}

impl RoutePreparation {
    fn from_event(prepared: &RoutingPrepared) -> Option<Self> {
        let effort = |value| {
            non_empty_reported(value).filter(|value| {
                value.is_some() || prepared.state.as_deref() == Some(ROUTE_PREPARATION_PROPOSED)
            })
        };
        Some(Self {
            state: non_empty(prepared.state.as_deref())?,
            model: non_empty(prepared.model.as_deref()),
            effort: effort(&prepared.effort),
            context_tier: non_empty(prepared.context_tier.as_deref()),
            summary: non_empty(prepared.summary.as_deref()),
            proposal_id: non_empty(prepared.proposal_id.as_deref()),
            prepared_at: non_empty(prepared.prepared_at.as_deref()),
            valid_until: non_empty(prepared.valid_until.as_deref()),
            relevant_input_identity: non_empty(prepared.relevant_input_identity.as_deref()),
            selector_model: non_empty(prepared.selector_model.as_deref()),
            selector_effort: effort(&prepared.selector_effort),
            selector_context_tier: non_empty(prepared.selector_context_tier.as_deref()),
            evidence_source: non_empty(prepared.evidence_source.as_deref()),
            source_model_identity: non_empty(prepared.source_model_identity.as_deref()),
            evidence_retrieved_at: non_empty(prepared.evidence_retrieved_at.as_deref()),
            capabilities_retrieved_at: non_empty(prepared.capabilities_retrieved_at.as_deref()),
            measurement_at: non_empty(prepared.measurement_at.as_deref()),
            benchmark_version: non_empty(prepared.benchmark_version.as_deref()),
            conditions: non_empty(prepared.conditions.as_deref()),
            routing_overshot: prepared.routing_overshot,
            detail: non_empty(prepared.detail.as_deref()),
            reason: non_empty(prepared.reason.as_deref()),
        })
    }
}

/// One finalized Iteration or Lane contribution for an issue.
#[derive(Clone, Debug)]
pub(crate) struct IssueContribution {
    pub(crate) kind: &'static str,
    pub(crate) contribution_id: String,
    pub(crate) iteration: Option<i64>,
    pub(crate) lane: Option<LaneSlot>,
    pub(crate) outcome: Option<String>,
    pub(crate) duration_seconds: Option<f64>,
    pub(crate) status: String,
    pub(crate) ending: Option<String>,
    pub(crate) commits: Option<i64>,
    pub(crate) pr_advances: Option<i64>,
    pub(crate) active_seconds: f64,
    /// The pair this contribution's own Pickup resolved, never a later one:
    /// an escalated issue is a *change between rows*, so a row that inherited
    /// the issue's newest pair would erase the change it exists to show.
    pub(crate) route: Option<ResolvedRoute>,
    pub(crate) model: Option<String>,
    pub(crate) tokens_in: i64,
    pub(crate) tokens_out: i64,
    pub(crate) usage_observed: bool,
    pub(crate) credits: Option<f64>,
    pub(crate) premium_requests: Option<f64>,
    pub(crate) cache_read: Option<i64>,
    pub(crate) cache_write: Option<i64>,
    pub(crate) peak_context_window: Option<ContextWindowSample>,
    /// Publications since the Lane cut, or unknown when unobserved.
    pub(crate) drift: Option<i64>,
}

/// The refill turn currently occupying the Header, until the next posture Event.
#[derive(Clone, Debug)]
pub(crate) struct RefillTurn {
    pub(crate) reservations: i64,
    pub(crate) effective_lane_limit: i64,
}

/// The Header's `parallel` Declaration data, folded from the Run-scoped
/// posture Events ADR-0044 collapses into one Declaration rather than a band
/// of its own. `wrapper.rolling.refill_turn` is one of them (#686).
#[derive(Clone, Debug, Default)]
pub(crate) struct ParallelPosture {
    /// Whether any posture Event has been folded yet, which is
    /// what the Header's `availability` gate reports (ADR-0063).
    pub(crate) observed: bool,
    /// The immutable configured Lane cap, once a signal has named one.
    pub(crate) configured_lane_limit: Option<i64>,
    /// The Lane limit currently in effect.
    pub(crate) effective_lane_limit: Option<i64>,
    /// What is narrowing the effective limit below the configured cap.
    pub(crate) pressure: Option<String>,
    /// Whether Parallel mode degraded entirely to the serial path this Run.
    pub(crate) degraded: bool,
    /// Why it degraded.
    pub(crate) degraded_reason: Option<String>,
    /// The reason the most recent serial-Iteration fallback named.
    pub(crate) serial_fallback_reason: Option<String>,
    /// How many serial-required items the latest latching peek saw.
    pub(crate) serial_required: Option<i64>,
    /// Whether Lane refill is currently stopped for serial-required work.
    pub(crate) refill_stopped: bool,
    /// Set by the first admission or park, and never cleared (ADR-0020).
    pub(crate) integration_observed: bool,
    /// Contribution ids admitted and not yet ended.
    admitted_open: BTreeSet<String>,
    /// Contribution ids parked and not yet admitted.
    parked_open: BTreeSet<String>,
    /// Set by a spent refill turn and cleared by the next posture Event.
    pub(crate) refill_turn: Option<RefillTurn>,
}

/// The contract's fixed Integration high-water (ADR-0020): H = 2.
const INTEGRATION_HIGH_WATER: i64 = 2;

impl ParallelPosture {
    /// Admitted contributions that have not ended, once the backlog is observed.
    pub(crate) fn integration_wip(&self) -> Option<i64> {
        self.integration_observed
            .then_some(self.admitted_open.len() as i64)
    }

    /// The fixed high-water, once the backlog is observed.
    pub(crate) fn integration_high_water(&self) -> Option<i64> {
        self.integration_observed.then_some(INTEGRATION_HIGH_WATER)
    }

    /// Parked contributions not yet admitted, once the backlog is observed.
    pub(crate) fn parked_count(&self) -> Option<i64> {
        self.integration_observed
            .then_some(self.parked_open.len() as i64)
    }
}

impl DashboardState {
    /// A posture Event makes the Declaration available and ends the refill-turn phrase.
    fn note_posture_event(&mut self) {
        self.parallel.observed = true;
        self.parallel.refill_turn = None;
    }
}

/// One issue's lifecycle within a Run.
#[derive(Clone, Debug)]
pub(crate) struct IssueLedgerEntry {
    pub(crate) status: String,
    pub(crate) ending: Option<String>,
    pub(crate) skipped: bool,
    pub(crate) commits: Option<i64>,
    pub(crate) pr_advances: Option<i64>,
    attempt_commit_shas: BTreeSet<String>,
    attempt_pr_advances: i64,
    pub(crate) started_at: Option<Timestamp>,
    /// The open Active stint's start on the monotonic axis.
    pub(crate) active_since: Option<f64>,
    /// When the row entered its current Integration Status, on the monotonic axis.
    pub(crate) phase_since: Option<f64>,
    pub(crate) active_duration: f64,
    pub(crate) closed_at: Option<Timestamp>,
    pub(crate) issue_elapsed_seconds: Option<f64>,
    pub(crate) contributions: Vec<IssueContribution>,
    pub(crate) usage_observed: bool,
    pub(crate) tokens_in: i64,
    pub(crate) tokens_out: i64,
    /// Billed **AI Credits** accrued across this issue's work, latched to
    /// unknown the moment a sample or contribution failed to report one.
    pub(crate) credits: BilledTotal,
    /// Premium requests accrued across this issue's work, latched likewise.
    pub(crate) premium_requests: BilledTotal,
    /// The most recent pair any **Pickup** resolved for this issue, latched:
    /// the Queue answers "what is this issue costing *now*", which outlives
    /// the Iteration that resolved it.
    pub(crate) route: Option<ResolvedRoute>,
    /// The most recent tracker-delivery observation for that final route.
    pub(crate) delivery: Option<RouteDelivery>,
    pub(crate) preparation: Option<RoutePreparation>,
    pub(crate) log: Vec<LogLine>,
}

impl IssueLedgerEntry {
    fn queued() -> Self {
        Self {
            status: STATUS_QUEUED.to_string(),
            ending: None,
            skipped: false,
            commits: None,
            pr_advances: None,
            attempt_commit_shas: BTreeSet::new(),
            attempt_pr_advances: 0,
            started_at: None,
            active_since: None,
            phase_since: None,
            active_duration: 0.0,
            closed_at: None,
            issue_elapsed_seconds: None,
            contributions: Vec::new(),
            usage_observed: false,
            tokens_in: 0,
            tokens_out: 0,
            credits: BilledTotal::default(),
            premium_requests: BilledTotal::default(),
            route: None,
            delivery: None,
            preparation: None,
            log: Vec::new(),
        }
    }

    /// Total agent-work seconds, still ticking while the issue is Active.
    pub(crate) fn active_seconds(&self, now_monotonic: Option<f64>) -> f64 {
        let mut total = self.active_duration;
        if let (Some(since), Some(now)) = (self.active_since, now_monotonic) {
            total += (now - since).max(0.0);
        }
        total
    }

    /// Seconds since the row entered parked, admitted, integrating, or recovering.
    pub(crate) fn phase_age_seconds(&self, now_monotonic: Option<f64>) -> Option<f64> {
        if !matches!(
            self.status.as_str(),
            STATUS_PARKED | STATUS_ADMITTED | STATUS_INTEGRATING | STATUS_RECOVERING
        ) {
            return None;
        }
        let since = self.phase_since?;
        let now = now_monotonic?;
        Some((now - since).max(0.0))
    }
}

/// One finalized Iteration row for the Summary band.
#[derive(Clone, Debug)]
pub(crate) struct IterationRow {
    pub(crate) iteration: Option<i64>,
    pub(crate) outcome: Option<String>,
    pub(crate) duration_seconds: Option<f64>,
    pub(crate) summary: IterationSummary,
}

/// One finalized **Lane contribution** row for the Summary band (ADR-0044).
///
/// Named on the contribution's own terms, matching [`IssueContribution`]: the
/// optional tool and Skill observations come from the summary, while billed
/// Consumption comes from the canonical issue row rather than `cost_usd`.
#[derive(Clone, Debug)]
pub(crate) struct ContributionSummaryEntry {
    pub(crate) lane: Option<LaneSlot>,
    pub(crate) outcome: Option<String>,
    pub(crate) duration_seconds: Option<f64>,
    pub(crate) model: Option<String>,
    pub(crate) tokens_in: Option<i64>,
    pub(crate) tokens_out: Option<i64>,
    pub(crate) observed_tokens: Option<i64>,
    pub(crate) credits: Option<f64>,
    pub(crate) premium_requests: Option<f64>,
    pub(crate) tool_count: Option<i64>,
    pub(crate) skill_call_count: Option<i64>,
    pub(crate) skills_consulted: Option<Vec<String>>,
    pub(crate) commits: i64,
    pub(crate) auto_closures: i64,
    pub(crate) peak_context_window: Option<ContextWindowSample>,
}

/// Which of the two Summary vectors one row belongs to, and at what index —
/// the Summary band's actual row order (ADR-0044).
#[derive(Clone, Copy, Debug)]
pub(crate) enum SummaryEntryRef {
    Iteration(usize),
    Contribution(usize),
}

/// The complete live Dashboard state for one Run.
#[derive(Clone, Debug)]
pub struct DashboardState {
    pub(crate) agents: ActivityAgents,
    inputs: RunInputs,
    pub(crate) run_id: Option<String>,
    pub(crate) status: String,
    /// The Run-wide Strike count a producer that names no issue reports.
    pub(crate) strikes: i64,
    pub(crate) max_strikes: i64,
    /// Each issue's Strikes, once any Strike has named its issue (ADR-0070).
    pub(crate) issue_strikes: Option<BTreeMap<IssueRef, i64>>,
    /// The issue the Header's Strike count follows: the one named by
    /// whichever came last, a serial binding or a Strike. A Lane's binding
    /// does not move it.
    pub(crate) strike_focus: Option<IssueRef>,
    pub(crate) started_at: Option<Timestamp>,
    pub(crate) ended_at: Option<Timestamp>,
    /// The Run's start on the monotonic axis, paired with [`Self::started_at`].
    started_monotonic: Option<f64>,
    /// The Run's end on the monotonic axis, paired with [`Self::ended_at`].
    ended_monotonic: Option<f64>,
    /// The first Event's wall instant: the origin the monotonic axis is
    /// derived from when an Orchestrator declares no reading of its own.
    first_ts: Option<Timestamp>,
    /// The open Iteration's start on the monotonic axis, which a retroactive
    /// binding rewinds its Active timer to.
    iteration_started_monotonic: Option<f64>,
    pub(crate) iteration: i64,
    pub(crate) capabilities: InsightCapabilities,
    execution_host: ExecutionHostProvenance,
    pub(crate) sandbox: Option<String>,
    pub(crate) account: Option<crate::event::AccountState>,
    contribution_hosts: BTreeMap<String, String>,
    /// Issues whose open contribution is past its Lane-work boundary
    /// (ADR-0065, #681).
    ///
    /// Keyed by issue, not contribution: a Recovery session stamps only
    /// `lane_issue`. Its later records — Recovery usage, the landing
    /// closure — still reach the issue's Log and Consumption, but no longer
    /// its Active timer: a Parallel issue's Active time is its Lane work only.
    lane_work_finished: BTreeSet<IssueRef>,
    /// `base_publications_since_cut` by contribution, including an observed
    /// unknown (`None`). Absent means the stream never said.
    branch_drift: BTreeMap<String, Option<i64>>,
    pub(crate) wind_down: Option<WindDown>,
    pub(crate) wind_down_observed: bool,
    /// The folded `parallel` Declaration (ADR-0044).
    pub(crate) parallel: ParallelPosture,
    /// The latched **Serial drain** and the cohort it waits for (ADR-0074).
    pub(crate) serial_drain: SerialDrainTracker,
    pub(crate) context_window: Option<ContextWindowSample>,
    /// The Release version that started this Run, from its Run start. Not the
    /// Release line's advance, which names what Integration moved *to*.
    pub(crate) run_release_version: Option<String>,
    /// The last successfully committed **Release line** this Run announced.
    pub(crate) release_line: Option<ReleaseAdvanced>,
    pub(crate) active_ref: Option<IssueRef>,
    /// Ledger entries keyed by identity, with first-seen order preserved.
    pub(crate) order: Vec<IssueRef>,
    pub(crate) ledger: BTreeMap<IssueRef, IssueLedgerEntry>,
    pub(crate) completed_iterations: Vec<IterationRow>,
    pub(crate) run_usage: Option<RunConsumption>,
    /// Finalized **Lane contribution** rows (ADR-0044), in their own
    /// insertion order.
    pub(crate) completed_contributions: Vec<ContributionSummaryEntry>,
    /// The Summary band's row order across both vectors above, since a
    /// Parallel-mode Run interleaves serial Iterations with Lane
    /// contributions and neither may reorder the other's rows.
    pub(crate) summary_order: Vec<SummaryEntryRef>,
    /// Pool membership for the open Iteration.
    iteration_pool: Vec<IssueRef>,
    /// Output produced before this Iteration named its Active issue.
    pending_log: Vec<LogLine>,
    /// Commits awaiting the serial Iteration's authoritative issue binding.
    pending_commits: BTreeSet<String>,
    /// Consumption observed before this Iteration named its Active issue.
    pending_usage: (i64, i64),
    /// Whether any pre-marker Consumption was truthfully observed.
    pending_usage_observed: bool,
    /// Billed **AI Credits** observed before the Active marker, latched to
    /// unknown when a pre-marker sample failed to report one.
    pending_credits: BilledTotal,
    /// Premium requests observed before the Active marker, latched likewise.
    pending_premium_requests: BilledTotal,
    /// The pair each issue's Pickup resolved *within the open Iteration*,
    /// cleared at every Iteration start so a re-picked issue whose second
    /// Pickup carried no resolution stamps no contribution with the first.
    iteration_routes: BTreeMap<IssueRef, ResolvedRoute>,
    /// The issues this Iteration worked as Lanes (issue #66, ADR-0008).
    iteration_lane_refs: BTreeSet<IssueRef>,
    /// Whether the open Iteration has an authoritative activation binding.
    authoritative_binding: bool,
    /// Whether an Iteration is currently open (a Summary row needs one).
    iteration_open: bool,
}

impl DashboardState {
    /// A Run that has emitted no Event yet.
    pub fn new(inputs: RunInputs) -> Self {
        Self {
            agents: ActivityAgents::default(),
            inputs,
            run_id: None,
            status: RUN_STARTING.to_string(),
            strikes: 0,
            max_strikes: 0,
            issue_strikes: None,
            strike_focus: None,
            started_at: None,
            ended_at: None,
            started_monotonic: None,
            ended_monotonic: None,
            first_ts: None,
            iteration_started_monotonic: None,
            iteration: 0,
            capabilities: InsightCapabilities::default(),
            execution_host: ExecutionHostProvenance::default(),
            sandbox: None,
            account: None,
            contribution_hosts: BTreeMap::new(),
            lane_work_finished: BTreeSet::new(),
            branch_drift: BTreeMap::new(),
            wind_down: None,
            wind_down_observed: false,
            parallel: ParallelPosture::default(),
            serial_drain: SerialDrainTracker::default(),
            context_window: None,
            run_release_version: None,
            release_line: None,
            active_ref: None,
            order: Vec::new(),
            ledger: BTreeMap::new(),
            completed_iterations: Vec::new(),
            run_usage: None,
            completed_contributions: Vec::new(),
            summary_order: Vec::new(),
            iteration_pool: Vec::new(),
            pending_log: Vec::new(),
            pending_commits: BTreeSet::new(),
            pending_usage: (0, 0),
            pending_usage_observed: false,
            pending_credits: BilledTotal::default(),
            pending_premium_requests: BilledTotal::default(),
            iteration_routes: BTreeMap::new(),
            iteration_lane_refs: BTreeSet::new(),
            authoritative_binding: false,
            iteration_open: false,
        }
    }

    /// The Run's resolved model.
    pub fn model(&self) -> Option<&str> {
        self.inputs.model.as_deref()
    }

    /// The Run's resolved reasoning effort.
    pub fn reasoning_effort(&self) -> Option<&str> {
        self.inputs.reasoning_effort.as_deref()
    }

    /// The selected host, or `unknown` where a legacy trace did not declare one.
    pub fn execution_host(&self) -> &ExecutionHostProvenance {
        &self.execution_host
    }

    /// One contribution's placement, or `unknown` where its legacy stamp is absent.
    pub fn contribution_host(&self, contribution_id: &str) -> &str {
        self.contribution_hosts
            .get(contribution_id)
            .map(String::as_str)
            .unwrap_or("unknown")
    }

    /// The trace-derived Wind-down, or `None` for an observed lift or legacy silence.
    pub fn wind_down(&self) -> Option<(&str, &str, i64)> {
        self.wind_down.as_ref().map(|wind_down| {
            (
                wind_down.cause.as_str(),
                wind_down.stage.as_str(),
                wind_down.draining,
            )
        })
    }

    /// Whether this trace has made any Wind-down assertion.
    pub fn wind_down_observed(&self) -> bool {
        self.wind_down_observed
    }

    /// Fold one Event into the live model.
    ///
    /// An Event type this core does not model contributes only its Run
    /// identity, so an additive schema extension reduces cleanly.
    pub fn apply(&mut self, event: &Event) {
        self.agents.apply(event);
        if self.run_id.is_none() {
            if let Some(run_id) = &event.run_id {
                self.run_id = Some(run_id.clone());
            }
        }
        let now = event.ts;
        if self.first_ts.is_none() {
            self.first_ts = now;
        }
        let now_monotonic = self.monotonic_at_option(now, event.observed_monotonic);
        self.serial_drain.apply(event, now_monotonic);
        if let EventPayload::ContributionStart(start) = &event.payload {
            if let Some(contribution_id) = &start.contribution_id {
                self.contribution_hosts.insert(
                    contribution_id.clone(),
                    start.host.clone().unwrap_or_else(|| "unknown".to_string()),
                );
            }
        }
        // Multi-active dispatch (issue #66, ADR-0008): a runner-stamped
        // `lane_issue` routes this Lane's output to its own timer / Log /
        // Consumption, bypassing the serial single-Active inference. Without
        // the stamp the serial path below runs unchanged.
        if let Some(lane) = event.lane_issue.clone() {
            if let EventPayload::IssueActivated(activated) = &event.payload {
                self.authoritative_binding = true;
                self.lane_touch(
                    &activated.issue,
                    now_monotonic,
                    activated.activated_at.or(now),
                );
                return;
            }
            if is_lane_event(&event.kind) {
                self.render_lane_event(&lane, event, now, now_monotonic);
                return;
            }
        }
        // The rolling-dispatch counterpart (ADR-0044): every
        // `contribution_identity`-stamped or lifecycle record carries its own
        // `issue`, so attribution reads it directly — no `contribution_id` →
        // issue lookup is needed, and the ledger stays keyed by issue exactly
        // as the legacy `lane_issue` arm above leaves it. A record reaches
        // this arm only by carrying the whole identity, so an ordinary serial
        // record naming an issue alone falls through to the serial path
        // below, unchanged.
        if let Some(contribution) = event.contribution.clone() {
            match &event.payload {
                EventPayload::ContributionStart(_) => {
                    self.lane_work_finished.remove(&contribution.issue);
                    self.begin_lane_attempt(&contribution.issue);
                    self.lane_touch(&contribution.issue, now_monotonic, now);
                    return;
                }
                EventPayload::ContributionWorkFinished(_) => {
                    // The Active timer stops here; Status stays active until
                    // parking or admission names the Integration Status.
                    self.lane_work_finished.insert(contribution.issue.clone());
                    self.deactivate(&contribution.issue, now_monotonic, None);
                    return;
                }
                EventPayload::IntegrationParked(_) => {
                    self.note_integration_parked(&contribution.contribution_id);
                    if self
                        .parallel
                        .admitted_open
                        .contains(&contribution.contribution_id)
                    {
                        return;
                    }
                    self.enter_integration_status(
                        &contribution.issue,
                        STATUS_PARKED,
                        now_monotonic,
                    );
                    return;
                }
                EventPayload::IntegrationAdmitted(_) => {
                    self.note_integration_admitted(&contribution.contribution_id);
                    self.enter_integration_status(
                        &contribution.issue,
                        STATUS_ADMITTED,
                        now_monotonic,
                    );
                    return;
                }
                EventPayload::IntegrationStarted(_) => {
                    self.enter_integration_status(
                        &contribution.issue,
                        STATUS_INTEGRATING,
                        now_monotonic,
                    );
                    return;
                }
                EventPayload::IntegrationBranchObserved(observed) => {
                    self.branch_drift.insert(
                        contribution.contribution_id.clone(),
                        observed.base_publications_since_cut,
                    );
                    return;
                }
                EventPayload::IntegrationRecoveryStarted(started) => {
                    // Still admitted WIP. Phase age restarts at the attempt,
                    // and the log keeps every earlier attempt.
                    self.enter_integration_status(
                        &contribution.issue,
                        STATUS_RECOVERING,
                        now_monotonic,
                    );
                    self.append_lane_log(
                        &contribution.issue,
                        LOG_EVENT,
                        &recovery_attempt_text(started.attempt, started.max_attempts),
                        now,
                    );
                    return;
                }
                EventPayload::ContributionEnd(end) => {
                    self.lane_work_finished.remove(&contribution.issue);
                    self.note_contribution_left_integration(&contribution.contribution_id);
                    self.record_contribution_end(&contribution, end, now, now_monotonic);
                    return;
                }
                _ => {
                    if is_contribution_stamped_event(&event.kind) {
                        self.render_lane_event(&contribution.issue, event, now, now_monotonic);
                        return;
                    }
                }
            }
        }
        match &event.payload {
            EventPayload::SandboxResolved(disclosure) => {
                self.sandbox = Some(
                    disclosure
                        .state
                        .as_deref()
                        .filter(|state| matches!(*state, "local" | "off" | "remote"))
                        .unwrap_or("unknown")
                        .to_string(),
                );
            }
            EventPayload::RunStart(start) => {
                self.mark_started(now, now_monotonic);
                self.status = RUN_RUNNING.to_string();
                if let Some(capabilities) = start.insight_capabilities {
                    self.capabilities = capabilities;
                }
                if let Some(limit) = start.max_nmt_strikes {
                    self.max_strikes = limit;
                }
                if let Some(execution_host) = &start.execution_host {
                    self.execution_host = ExecutionHostProvenance::from(execution_host);
                }
                if let Some(version) = &start.release_version {
                    self.run_release_version = Some(version.clone());
                }
            }
            EventPayload::ContributionStart(start) => {
                if let Some(contribution_id) = &start.contribution_id {
                    self.contribution_hosts.insert(
                        contribution_id.clone(),
                        start.host.clone().unwrap_or_else(|| "unknown".to_string()),
                    );
                }
            }
            EventPayload::IterationStart => {
                self.mark_started(now, now_monotonic);
                self.status = RUN_RUNNING.to_string();
                if let Some(iteration) = event.iter {
                    self.iteration = iteration;
                }
                self.begin_iteration(now_monotonic);
            }
            EventPayload::AfkReadyCollected(pool) => self.record_pool(&pool.issues),
            EventPayload::PoolRefreshed(membership) => self.record_membership(&membership.issues),
            EventPayload::ReleaseAdvanced(advance)
                if advance.release_target.is_some() && advance.release_version.is_some() =>
            {
                self.release_line = Some(advance.clone());
            }
            EventPayload::ReleaseAdvanced(_) => {}
            EventPayload::IssueActivated(activated) => {
                self.authoritative_binding = true;
                if self.active_ref.is_none() {
                    // A retroactive binding (a late closure, a commit, or a
                    // single-member Pool) names an issue the Iteration was
                    // already working, so its Active timer starts at the
                    // Iteration, not at the moment the binding was learned.
                    let since = if is_retroactive_binding(activated.binding_source.as_deref()) {
                        self.iteration_started_monotonic.or(now_monotonic)
                    } else {
                        now_monotonic
                    };
                    self.activate(&activated.issue, since, activated.activated_at.or(now));
                }
            }
            EventPayload::PickupBound(pickup) => {
                self.append_lane_log(&pickup.issue, LOG_EVENT, &pickup_bound_text(pickup), now);
                self.clear_route_preparation(&pickup.issue);
                self.record_route(&pickup.issue, ResolvedRoute::from_pickup(pickup));
            }
            EventPayload::PickupSkipped(pickup) => {
                self.append_lane_log(&pickup.issue, LOG_EVENT, &pickup_skipped_text(pickup), now)
            }
            EventPayload::RoutingResolved(resolved) => self.record_route_resolution(resolved, now),
            EventPayload::RoutingPrepared(prepared) => self.record_route_preparation(prepared, now),
            EventPayload::RoutingDelivery(delivery) => self.record_route_delivery(delivery, now),
            EventPayload::AgentOutput(output) => {
                self.append_log_block(&output.kind, &output.text, now)
            }
            EventPayload::AssistantMessage(_)
            | EventPayload::AssistantReasoning(_)
            | EventPayload::ToolCall(_) => {
                for (kind, text) in agent_event_blocks(&event.payload) {
                    self.append_log_block(kind, &text, now);
                }
            }
            EventPayload::UsageContextWindow(sample) => {
                if sample.current_tokens.is_some_and(|tokens| tokens >= 0) {
                    self.capabilities.context_window = Some(true);
                    if event.lane_issue.is_none() {
                        self.context_window = Some(*sample);
                    }
                }
            }
            EventPayload::UsageTokens(usage) => {
                if event.run_scoped_usage {
                    let run = self.run_usage.get_or_insert_with(RunConsumption::default);
                    run.tokens_in += usage.input.unwrap_or(0).max(0);
                    run.tokens_out += usage.output.unwrap_or(0).max(0);
                    run.credits.add(usage.credits);
                    run.premium_requests.add(usage.premium_requests);
                } else {
                    self.record_usage(usage);
                }
            }
            EventPayload::SubagentLifecycle(lifecycle) => self.append_log_block(
                LOG_EVENT,
                &subagent_lifecycle_text(&event.kind, lifecycle),
                now,
            ),
            EventPayload::CommitRecorded(commit) => {
                self.record_commit(self.active_ref.clone().as_ref(), commit);
                self.append_log_block(LOG_EVENT, &commit_log_text(commit), now)
            }
            EventPayload::PrAdvanced(advance) => {
                self.record_pr_advance(&advance.pr);
                self.append_log_block(LOG_EVENT, &pr_advance_log_text(advance), now);
            }
            EventPayload::AutoClosed(closure) => {
                self.append_log_block(LOG_EVENT, &auto_close_log_text(closure), now)
            }
            EventPayload::Strike(strike) => {
                match (&strike.issue, strike.strikes) {
                    (Some(issue), Some(strikes)) => {
                        self.issue_strikes
                            .get_or_insert_with(BTreeMap::new)
                            .insert(issue.clone(), strikes);
                        self.strike_focus = Some(issue.clone());
                        if strike.outcome.as_deref() == Some("skip") {
                            self.insert_entry(issue.clone());
                            if let Some(entry) = self.ledger.get_mut(issue) {
                                entry.skipped = true;
                            }
                        }
                    }
                    (None, Some(strikes)) => self.strikes = strikes,
                    _ => {}
                }
                if let Some(limit) = strike.max_strikes {
                    self.max_strikes = limit;
                }
            }
            EventPayload::IterationEnd(rollup) => {
                self.finalize_iteration(now_monotonic);
                self.record_iteration_row(event.iter, rollup);
                self.record_normalized_contributions(event.iter, rollup);
            }
            EventPayload::RunEnd(end) => {
                self.status = end.outcome.clone().unwrap_or_else(|| "ended".to_string());
                self.ended_at = now.or(self.ended_at);
                self.ended_monotonic = now_monotonic.or(self.ended_monotonic);
            }
            EventPayload::StopRequested(stop) => self.record_wind_down(stop),
            EventPayload::AccountState(account) => {
                if matches!(account.state.as_str(), "cooldown" | "probing" | "stopping")
                    && account.wait_remaining_seconds >= 0.0
                {
                    self.account = Some(account.clone());
                }
            }
            EventPayload::StopLifted(stop)
                if self
                    .wind_down
                    .as_ref()
                    .is_some_and(|wind_down| wind_down.cause == "strike_limit")
                    && stop.cause.as_deref() == Some("strike_limit") =>
            {
                if stop.draining.is_some_and(|count| count >= 0) {
                    self.wind_down = None;
                    self.wind_down_observed = true;
                    self.status = RUN_RUNNING.to_string();
                }
            }
            EventPayload::StopLifted(_) => {}
            EventPayload::ContributionWorkFinished(_) => {
                // Reached only when the record carries no whole identity
                // (`event.contribution` was `None` above); no timer to stop.
            }
            EventPayload::IntegrationParked(_) | EventPayload::IntegrationAdmitted(_) => {
                // Reached only without a whole identity; an Integration Status
                // with no contribution to attach it to changes nothing.
            }
            EventPayload::IntegrationStarted(_)
            | EventPayload::IntegrationBranchObserved(_)
            | EventPayload::IntegrationRecoveryStarted(_) => {
                // Same rule: no identity, nothing to attach the phase, the
                // drift, or the attempt to.
            }
            EventPayload::ContributionEnd(_) => {
                // Reached only when the record carries no whole identity
                // (`event.contribution` was `None` above); nothing to fold.
            }
            EventPayload::ConcurrencyChanged(changed) => {
                self.note_posture_event();
                self.parallel.configured_lane_limit = changed
                    .configured_lane_limit
                    .or(self.parallel.configured_lane_limit);
                self.parallel.effective_lane_limit = changed
                    .effective_lane_limit
                    .or(self.parallel.effective_lane_limit);
                if let Some(pressure) = changed.pressure.clone() {
                    self.parallel.pressure = pressure;
                }
            }
            EventPayload::ParallelDegraded(degraded) => {
                self.note_posture_event();
                self.parallel.degraded = true;
                self.parallel.degraded_reason = degraded.reason.clone();
                self.parallel.configured_lane_limit =
                    degraded.lane_cap.or(self.parallel.configured_lane_limit);
            }
            EventPayload::ParallelSerialFallback(fallback) => {
                self.note_posture_event();
                self.parallel.serial_fallback_reason = fallback.reason.clone();
                self.parallel.configured_lane_limit =
                    fallback.lane_cap.or(self.parallel.configured_lane_limit);
            }
            EventPayload::SerialRequested(requested) => {
                self.note_posture_event();
                if let Some(refill_stopped) = requested.refill_stopped {
                    self.parallel.refill_stopped = refill_stopped;
                }
                if let Some(seen) = requested.serial_required {
                    self.parallel.serial_required = seen;
                }
            }
            EventPayload::RefillTurn(turn) => {
                self.note_posture_event();
                self.parallel.refill_turn = Some(RefillTurn {
                    reservations: turn.reservations,
                    effective_lane_limit: turn.effective_lane_limit,
                });
            }
            EventPayload::Other | EventPayload::PoolExcluded(_) | EventPayload::PinUnread(_) => {}
        }
    }

    fn record_wind_down(&mut self, stop: &StopRequested) {
        let (Some(cause), Some(stage), Some(draining)) =
            (stop.cause.as_deref(), stop.stage.as_deref(), stop.draining)
        else {
            return;
        };
        if !matches!(cause, "operator_stop" | "strike_limit" | "iteration_cap")
            || !matches!(stage, "drain" | "cancel")
            || draining < 0
            || (stage == "cancel" && cause != "operator_stop")
        {
            return;
        }
        if self
            .wind_down
            .as_ref()
            .is_some_and(|current| current.stage == "cancel" && stage == "drain")
        {
            return;
        }
        self.wind_down = Some(WindDown {
            cause: cause.to_string(),
            stage: stage.to_string(),
            draining,
        });
        self.wind_down_observed = true;
        self.status = match stage {
            "drain" => RUN_DRAINING.to_string(),
            "cancel" => RUN_STOPPING.to_string(),
            _ => unreachable!("validated above"),
        };
    }

    /// Resolve an instant onto the monotonic axis.
    ///
    /// An Orchestrator that declares its own reading is authoritative; without
    /// one the axis is derived from the first Event's wall instant, so the two
    /// advance together and a Run with no monotonic telemetry behaves exactly
    /// as it did before the axis existed.
    pub(crate) fn monotonic_at(&self, wall: Timestamp, declared: Option<f64>) -> Option<f64> {
        declared.or_else(|| self.first_ts.map(|base| wall.seconds_since(base)))
    }

    fn monotonic_at_option(&self, wall: Option<Timestamp>, declared: Option<f64>) -> Option<f64> {
        declared.or_else(|| match (self.first_ts, wall) {
            (Some(base), Some(wall)) => Some(wall.seconds_since(base)),
            _ => None,
        })
    }

    /// Fold one runner-stamped Lane Event into that Lane's own view (#66).
    fn render_lane_event(
        &mut self,
        lane: &IssueRef,
        event: &Event,
        now: Option<Timestamp>,
        now_monotonic: Option<f64>,
    ) {
        if !self.lane_work_finished.contains(lane) {
            self.lane_touch(lane, now_monotonic, now);
        } else {
            self.insert_entry(lane.clone());
        }
        match &event.payload {
            EventPayload::AgentOutput(output) => {
                self.append_lane_log(lane, &output.kind, &output.text, now)
            }
            EventPayload::AssistantMessage(_)
            | EventPayload::AssistantReasoning(_)
            | EventPayload::ToolCall(_) => {
                for (kind, text) in agent_event_blocks(&event.payload) {
                    self.append_lane_log(lane, kind, &text, now);
                }
            }
            EventPayload::SubagentLifecycle(lifecycle) => self.append_lane_log(
                lane,
                LOG_EVENT,
                &subagent_lifecycle_text(&event.kind, lifecycle),
                now,
            ),
            EventPayload::CommitRecorded(commit) => {
                self.record_commit(Some(lane), commit);
                self.append_lane_log(lane, LOG_EVENT, &commit_log_text(commit), now)
            }
            EventPayload::PrAdvanced(advance) => {
                self.record_pr_advance(lane);
                self.append_lane_log(lane, LOG_EVENT, &pr_advance_log_text(advance), now);
            }
            EventPayload::AutoClosed(closure) => {
                self.append_lane_log(lane, LOG_EVENT, &auto_close_log_text(closure), now)
            }
            EventPayload::UsageTokens(usage) => {
                if let Some(entry) = self.ledger.get_mut(lane) {
                    entry.tokens_in += usage.input.unwrap_or(0).max(0);
                    entry.tokens_out += usage.output.unwrap_or(0).max(0);
                    entry.usage_observed = true;
                    entry.credits.add(usage.credits);
                    entry.premium_requests.add(usage.premium_requests);
                }
            }
            _ => {}
        }
    }

    fn begin_lane_attempt(&mut self, issue: &IssueRef) {
        self.insert_entry(issue.clone());
        let entry = self.ledger.get_mut(issue).expect("just inserted");
        entry.ending = None;
        entry.commits = None;
        entry.pr_advances = None;
        entry.attempt_commit_shas.clear();
        entry.attempt_pr_advances = 0;
    }

    /// Activate a Lane's ledger entry **without** disturbing sibling Lanes.
    ///
    /// Unlike [`Self::activate`] this never moves `active_ref`, so the serial
    /// single-Active header signal stays `None` under a pure Wave. A Lane
    /// already at a terminal status is left untouched: a late delta never
    /// resurrects a closed Lane.
    fn lane_touch(
        &mut self,
        lane: &IssueRef,
        now_monotonic: Option<f64>,
        started_wall: Option<Timestamp>,
    ) {
        self.iteration_lane_refs.insert(lane.clone());
        self.insert_entry(lane.clone());
        let entry = self
            .ledger
            .get_mut(lane)
            .expect("entry inserted immediately above");
        if matches!(
            entry.status.as_str(),
            STATUS_CLOSED | STATUS_ADVANCED | STATUS_NO_PROGRESS | STATUS_GONE
        ) {
            return;
        }
        if entry.started_at.is_none() {
            entry.started_at = started_wall;
        }
        if entry.active_since.is_none() {
            entry.active_since = now_monotonic;
        }
        entry.status = STATUS_ACTIVE.to_string();
        entry.phase_since = None;
    }

    /// Enter parked, admitted, integrating, or recovering, starting phase age.
    fn enter_integration_status(&mut self, issue: &IssueRef, status: &str, at: Option<f64>) {
        self.insert_entry(issue.clone());
        let entry = self
            .ledger
            .get_mut(issue)
            .expect("entry inserted immediately above");
        entry.status = status.to_string();
        entry.phase_since = at;
    }

    fn mark_started(&mut self, now: Option<Timestamp>, now_monotonic: Option<f64>) {
        if self.started_at.is_none() {
            self.started_at = now;
            self.started_monotonic = now_monotonic;
        }
    }

    fn begin_iteration(&mut self, now_monotonic: Option<f64>) {
        if let Some(active) = self.active_ref.clone() {
            self.deactivate(&active, now_monotonic, None);
        }
        self.iteration_started_monotonic = now_monotonic;
        self.iteration_pool.clear();
        self.pending_log.clear();
        self.pending_commits.clear();
        self.pending_usage = (0, 0);
        self.pending_usage_observed = false;
        self.pending_credits = BilledTotal::default();
        self.pending_premium_requests = BilledTotal::default();
        self.iteration_routes.clear();
        self.iteration_lane_refs.clear();
        self.authoritative_binding = false;
        self.context_window = None;
        self.iteration_open = true;
    }

    /// Latch a **Routing resolution** onto the issue and onto the open
    /// Iteration.
    ///
    /// Two homes because they answer two questions: the ledger's entry is what
    /// the issue is priced at *now* (the Queue), and the Iteration's map is
    /// what the contribution about to be finalized ran on (the breakdown).
    /// A Pickup carrying no resolution clears neither, because "this Runner
    /// does not route" must not read as "the pair was withdrawn".
    fn record_route(&mut self, issue: &IssueRef, route: Option<ResolvedRoute>) {
        let Some(route) = route else {
            return;
        };
        self.insert_entry(issue.clone());
        if let Some(entry) = self.ledger.get_mut(issue) {
            entry.route = Some(route.clone());
            entry.delivery = None;
        }
        self.iteration_routes.insert(issue.clone(), route);
    }

    fn record_route_resolution(&mut self, resolved: &RoutingResolved, now: Option<Timestamp>) {
        // A Lane log line and nothing else: the pair itself reaches the ledger
        // from the Pickup that bound it, and a provenance record that also
        // wrote the route would be a second authority for it. A record from
        // before reuse existed says nothing here rather than guessing.
        if routing_resolution_text(resolved).is_some() {
            self.append_routing_log(
                &resolved.issue,
                LogContent::Resolution(Box::new(resolved.clone())),
                now,
            );
        }
    }

    fn record_route_preparation(&mut self, prepared: &RoutingPrepared, now: Option<Timestamp>) {
        if let Some(preparation) = RoutePreparation::from_event(prepared) {
            self.insert_entry(prepared.issue.clone());
            if let Some(entry) = self.ledger.get_mut(&prepared.issue) {
                entry.preparation = Some(preparation);
            }
        }
        if routing_preparation_text(prepared).is_some() {
            self.append_routing_log(
                &prepared.issue,
                LogContent::Preparation(Box::new(prepared.clone())),
                now,
            );
        }
    }

    fn append_routing_log(&mut self, issue: &IssueRef, content: LogContent, at: Option<Timestamp>) {
        self.insert_entry(issue.clone());
        let entry = self.ledger.get_mut(issue).expect("entry inserted above");
        push_bounded(
            &mut entry.log,
            LogLine {
                ordinal: 0,
                at,
                kind: LOG_EVENT.to_string(),
                content,
            },
        );
    }

    fn clear_route_preparation(&mut self, issue: &IssueRef) {
        self.insert_entry(issue.clone());
        if let Some(entry) = self.ledger.get_mut(issue) {
            entry.preparation = None;
        }
    }

    fn record_route_delivery(&mut self, delivery: &RoutingDelivery, now: Option<Timestamp>) {
        self.insert_entry(delivery.issue.clone());
        if let Some(entry) = self.ledger.get_mut(&delivery.issue) {
            entry.delivery = Some(RouteDelivery::from_event(delivery));
        }
        self.append_lane_log(
            &delivery.issue,
            LOG_EVENT,
            &routing_delivery_text(delivery),
            now,
        );
    }

    fn record_pool(&mut self, issues: &[IssueRef]) {
        self.iteration_pool = issues.to_vec();
        for issue in issues {
            match self.ledger.get_mut(issue) {
                Some(entry) if entry.status == STATUS_GONE => {
                    entry.status = STATUS_QUEUED.to_string()
                }
                Some(_) => {}
                None => self.insert_entry(issue.clone()),
            }
        }
        // A still-queued issue absent from this Pool left without ever being
        // worked (decision D4b).
        for (issue, entry) in self.ledger.iter_mut() {
            if entry.status == STATUS_QUEUED && !issues.contains(issue) {
                entry.status = STATUS_GONE.to_string();
            }
        }
    }

    fn record_membership(&mut self, issues: &[IssueRef]) {
        for issue in issues {
            self.insert_entry(issue.clone());
        }
    }

    fn insert_entry(&mut self, issue: IssueRef) {
        if !self.ledger.contains_key(&issue) {
            self.order.push(issue.clone());
            self.ledger.insert(issue, IssueLedgerEntry::queued());
        }
    }

    fn activate(&mut self, issue: &IssueRef, since: Option<f64>, started_wall: Option<Timestamp>) {
        self.insert_entry(issue.clone());
        let pending = std::mem::take(&mut self.pending_log);
        let pending_commits = std::mem::take(&mut self.pending_commits);
        let (pending_in, pending_out) = std::mem::take(&mut self.pending_usage);
        let pending_observed = std::mem::take(&mut self.pending_usage_observed);
        let pending_credits = std::mem::take(&mut self.pending_credits);
        let pending_premium = std::mem::take(&mut self.pending_premium_requests);
        let entry = self
            .ledger
            .get_mut(issue)
            .expect("entry inserted immediately above");
        if entry.started_at.is_none() {
            entry.started_at = started_wall;
        }
        if entry.active_since.is_none() {
            entry.active_since = since;
        }
        entry.status = STATUS_ACTIVE.to_string();
        entry.ending = None;
        entry.attempt_commit_shas = pending_commits;
        entry.commits = positive_commit_count(entry.attempt_commit_shas.len() as i64);
        entry.pr_advances = positive_commit_count(entry.attempt_pr_advances);
        entry.phase_since = None;
        for line in pending {
            push_bounded(&mut entry.log, line);
        }
        // The Consumption analogue of the pending pre-marker Log buffer: the
        // whole Iteration's tokens follow the issue the marker finally names.
        entry.tokens_in += pending_in;
        entry.tokens_out += pending_out;
        entry.usage_observed = entry.usage_observed || pending_observed;
        entry.credits.merge(pending_credits);
        entry.premium_requests.merge(pending_premium);
        self.active_ref = Some(issue.clone());
        self.strike_focus = Some(issue.clone());
    }

    fn record_commit(&mut self, issue: Option<&IssueRef>, commit: &CommitRecorded) {
        let Some(sha) = non_empty(commit.sha.as_deref()) else {
            return;
        };
        match issue {
            Some(issue) => {
                self.insert_entry(issue.clone());
                let entry = self.ledger.get_mut(issue).expect("just inserted");
                entry.attempt_commit_shas.insert(sha);
                entry.commits = positive_commit_count(entry.attempt_commit_shas.len() as i64);
            }
            None => {
                self.pending_commits.insert(sha);
            }
        }
    }

    fn record_pr_advance(&mut self, issue: &IssueRef) {
        self.insert_entry(issue.clone());
        let entry = self.ledger.get_mut(issue).expect("just inserted");
        entry.attempt_pr_advances = entry.attempt_pr_advances.saturating_add(1);
        entry.pr_advances = Some(entry.attempt_pr_advances);
    }

    /// The Strike count the Header shows: the focused issue's when Strikes are
    /// charged per issue, else the Run-wide count.
    pub(crate) fn header_strikes(&self) -> i64 {
        match &self.issue_strikes {
            Some(by_issue) => self
                .strike_focus
                .as_ref()
                .and_then(|issue| by_issue.get(issue))
                .copied()
                .unwrap_or(0),
            None => self.strikes,
        }
    }

    fn deactivate(&mut self, issue: &IssueRef, at: Option<f64>, status: Option<&str>) {
        if let Some(entry) = self.ledger.get_mut(issue) {
            if let (Some(since), Some(at)) = (entry.active_since, at) {
                entry.active_duration += (at - since).max(0.0);
            }
            entry.active_since = None;
            if let Some(status) = status {
                entry.status = status.to_string();
            }
        }
        if self.active_ref.as_ref() == Some(issue) {
            self.active_ref = None;
        }
    }

    /// Attribute one `usage.tokens` sample to the Active issue's tally.
    ///
    /// Before the Iteration's working marker is known the tokens accrue to the
    /// pending bucket and are flushed on [`Self::activate`], so a late
    /// `Closes #N` or single-member-Pool backstop attributes the whole
    /// Iteration's Consumption too.
    fn record_usage(&mut self, usage: &crate::event::UsageTokens) {
        let tokens_in = usage.input.unwrap_or(0).max(0);
        let tokens_out = usage.output.unwrap_or(0).max(0);
        if let Some(active) = self.active_ref.clone() {
            if let Some(entry) = self.ledger.get_mut(&active) {
                entry.tokens_in += tokens_in;
                entry.tokens_out += tokens_out;
                entry.usage_observed = true;
                entry.credits.add(usage.credits);
                entry.premium_requests.add(usage.premium_requests);
            }
            return;
        }
        self.pending_usage.0 += tokens_in;
        self.pending_usage.1 += tokens_out;
        self.pending_usage_observed = true;
        self.pending_credits.add(usage.credits);
        self.pending_premium_requests.add(usage.premium_requests);
    }

    fn finalize_iteration(&mut self, now_monotonic: Option<f64>) {
        self.context_window = None;
        if let Some(active) = self.active_ref.clone() {
            if self
                .ledger
                .get(&active)
                .is_some_and(|entry| entry.status == STATUS_ACTIVE)
            {
                // The normalized rollup below is the authority on the terminal
                // status; without one, an Iteration that named an Active issue
                // and produced nothing durable is no-progress.
                self.ledger
                    .get_mut(&active)
                    .expect("entry checked immediately above")
                    .status = STATUS_NO_PROGRESS.to_string();
            }
            self.deactivate(&active, now_monotonic, None);
        }
        // Each Lane the Wave worked is reconciled by the rollup below; fold its
        // live timer so no stint runs past the Wave, and apply the same
        // no-progress fallback the serial path uses when no rollup row names it.
        for lane in self.iteration_lane_refs.clone() {
            let unreconciled = self
                .ledger
                .get(&lane)
                .is_some_and(|entry| entry.status == STATUS_ACTIVE);
            self.deactivate(
                &lane,
                now_monotonic,
                unreconciled.then_some(STATUS_NO_PROGRESS),
            );
        }
        self.iteration_pool.clear();
    }

    fn record_iteration_row(&mut self, iteration: Option<i64>, rollup: &IterationEnd) {
        if !self.iteration_open {
            return;
        }
        self.iteration_open = false;
        let Some(summary) = rollup.summary.clone() else {
            return;
        };
        self.completed_iterations.push(IterationRow {
            iteration,
            outcome: rollup.outcome.clone(),
            duration_seconds: rollup.duration_seconds,
            summary,
        });
        self.summary_order.push(SummaryEntryRef::Iteration(
            self.completed_iterations.len() - 1,
        ));
    }

    fn record_normalized_contributions(&mut self, iteration: Option<i64>, rollup: &IterationEnd) {
        for row in &rollup.issues {
            self.insert_entry(row.issue.clone());
            let is_lane = self.iteration_lane_refs.contains(&row.issue);
            let route = self.iteration_routes.get(&row.issue).cloned();
            let raw_commits = self
                .ledger
                .get(&row.issue)
                .and_then(|entry| positive_commit_count(entry.attempt_commit_shas.len() as i64));
            let commits = (rollup.issues.len() == 1)
                .then(|| rollup.summary.as_ref().and_then(|summary| summary.commits))
                .flatten()
                .filter(|count| *count >= 0)
                .or(raw_commits)
                .and_then(positive_commit_count);
            let raw_pr_advances = self
                .ledger
                .get(&row.issue)
                .and_then(|entry| positive_commit_count(entry.attempt_pr_advances));
            let pr_advances = (rollup.issues.len() == 1)
                .then(|| {
                    rollup
                        .summary
                        .as_ref()
                        .and_then(|summary| summary.pr_advances)
                })
                .flatten()
                .filter(|count| *count >= 0)
                .or(raw_pr_advances)
                .and_then(positive_commit_count);
            let contribution =
                contribution_from(iteration, rollup, row, is_lane, route, commits, pr_advances);
            let entry = self
                .ledger
                .get_mut(&row.issue)
                .expect("entry inserted immediately above");
            entry.status = contribution.status.clone();
            entry.ending = contribution.ending.clone();
            entry.commits = contribution.commits;
            entry.pr_advances = contribution.pr_advances;
            entry.contributions.push(contribution);
            entry.attempt_commit_shas.clear();
            entry.attempt_pr_advances = 0;
            if let Some(cumulative) = row.cumulative_active_seconds {
                entry.active_duration = cumulative.max(0.0);
            }
            if let Some(started) = row.first_started_at {
                entry.started_at = Some(started);
            }
            entry.closed_at = row.closed_at;
            entry.issue_elapsed_seconds = row.issue_elapsed_seconds.map(|value| value.max(0.0));
            recompute_contribution_totals(entry);
        }
    }

    /// A finished contribution waiting on a full backlog. It holds a Lane and
    /// is not yet WIP.
    fn note_integration_parked(&mut self, contribution_id: &str) {
        self.parallel.integration_observed = true;
        if !self.parallel.admitted_open.contains(contribution_id) {
            self.parallel
                .parked_open
                .insert(contribution_id.to_string());
        }
    }

    /// Admission, direct or from the parked FIFO. A parked contribution leaves
    /// the parked count and joins WIP until it ends.
    fn note_integration_admitted(&mut self, contribution_id: &str) {
        self.parallel.integration_observed = true;
        self.parallel.parked_open.remove(contribution_id);
        self.parallel
            .admitted_open
            .insert(contribution_id.to_string());
    }

    /// A contribution that ended is neither parked nor WIP. The observation
    /// stays: zero after the first admission or park is an empty backlog.
    fn note_contribution_left_integration(&mut self, contribution_id: &str) {
        self.parallel.parked_open.remove(contribution_id);
        self.parallel.admitted_open.remove(contribution_id);
    }

    /// Fold one finalized **Lane contribution**'s authoritative row
    /// (`wrapper.contribution.end`, ADR-0044) onto its issue's ledger entry.
    ///
    /// The ledger stays keyed by issue: `contribution_id` earns its place only
    /// in the drill-in, where it would separate two contributions on the same
    /// issue — a shape the Wave stream could not produce.
    fn record_contribution_end(
        &mut self,
        contribution: &ContributionIdentity,
        end: &ContributionEnd,
        now: Option<Timestamp>,
        now_monotonic: Option<f64>,
    ) {
        let issue = &contribution.issue;
        self.insert_entry(issue.clone());
        // This contribution's own Pickup resolution, never a later one: an
        // escalated issue is a change between rows, so a row inheriting the
        // issue's newest pair would erase the change it exists to show.
        let route = self.iteration_routes.get(issue).cloned();
        let drift = self
            .branch_drift
            .get(&contribution.contribution_id)
            .copied()
            .flatten();
        let raw_commits = self
            .ledger
            .get(issue)
            .and_then(|entry| positive_commit_count(entry.attempt_commit_shas.len() as i64));
        let commits = end
            .summary
            .as_ref()
            .and_then(|summary| summary.commits)
            .filter(|count| *count >= 0)
            .or(raw_commits)
            .and_then(positive_commit_count);
        let pr_advances = self
            .ledger
            .get(issue)
            .and_then(|entry| positive_commit_count(entry.attempt_pr_advances));
        let row = contribution_from_rolling(contribution, end, route, drift, commits, pr_advances);
        let summary_row = contribution_summary_entry(contribution, end, &row);
        let status = row.status.clone();
        self.deactivate(issue, now_monotonic, Some(status.as_str()));
        let entry = self
            .ledger
            .get_mut(issue)
            .expect("entry inserted immediately above");
        entry.status = status.clone();
        entry.ending = row.ending.clone();
        entry.commits = row.commits;
        entry.pr_advances = row.pr_advances;
        entry.contributions.push(row);
        entry.attempt_commit_shas.clear();
        entry.attempt_pr_advances = 0;
        entry.phase_since = None;
        if status == STATUS_CLOSED {
            entry.closed_at = now;
        }
        recompute_contribution_totals(entry);
        // The Summary band's own row for this contribution (ADR-0044): it
        // reuses the home the Iteration rollup already has rather than a
        // fourth render surface.
        self.completed_contributions.push(summary_row);
        self.summary_order.push(SummaryEntryRef::Contribution(
            self.completed_contributions.len() - 1,
        ));
    }

    /// Append a Lane's own output to that Lane's Log, bypassing `active_ref`.
    fn append_lane_log(&mut self, lane: &IssueRef, kind: &str, text: &str, at: Option<Timestamp>) {
        if text.is_empty() {
            return;
        }
        self.insert_entry(lane.clone());
        let entry = self
            .ledger
            .get_mut(lane)
            .expect("entry inserted immediately above");
        for line in split_log_block(kind, text, at) {
            push_bounded(&mut entry.log, line);
        }
    }

    fn append_log_block(&mut self, kind: &str, text: &str, at: Option<Timestamp>) {
        if text.is_empty() {
            return;
        }
        let lines = split_log_block(kind, text, at);
        match self.active_ref.clone() {
            Some(active) => {
                let entry = self
                    .ledger
                    .entry(active.clone())
                    .or_insert_with(IssueLedgerEntry::queued);
                for line in lines {
                    push_bounded(&mut entry.log, line);
                }
                if !self.order.contains(&active) {
                    self.order.push(active);
                }
            }
            None => {
                for line in lines {
                    push_bounded(&mut self.pending_log, line);
                }
            }
        }
    }

    /// The live Activity tail: the Active issue's Log, else this Iteration's
    /// not-yet-attributed output.
    pub(crate) fn live_log(&self) -> &[LogLine] {
        match &self.active_ref {
            Some(active) => self
                .ledger
                .get(active)
                .map(|entry| entry.log.as_slice())
                .unwrap_or_default(),
            None => &self.pending_log,
        }
    }

    /// One issue's accumulated Log across every Iteration that worked it.
    pub(crate) fn issue_log(&self, issue: &IssueRef) -> &[LogLine] {
        self.ledger
            .get(issue)
            .map(|entry| entry.log.as_slice())
            .unwrap_or_default()
    }

    /// Seconds since the Run started, frozen once it has ended.
    pub(crate) fn elapsed_seconds(&self, now_monotonic: Option<f64>) -> f64 {
        let Some(started) = self.started_monotonic else {
            return 0.0;
        };
        let Some(now) = self.ended_monotonic.or(now_monotonic) else {
            return 0.0;
        };
        (now - started).max(0.0)
    }
}

/// The Event types a runner may stamp with a `lane_issue` (issue #66).
///
/// Run- and Iteration-boundary Events are deliberately excluded: they are
/// Run-scoped, not the work of any one Lane.
fn is_lane_event(kind: &str) -> bool {
    matches!(
        kind,
        "tool.call"
            | "wrapper.commit.recorded"
            | "wrapper.checkpoint.recorded"
            | "wrapper.auto_close"
            | "wrapper.issue.closed"
            | "wrapper.issue.close_failed"
            | "wrapper.pr.advanced"
            | "assistant.reasoning"
            | "assistant.message"
            | "agent.output"
            | "usage.tokens"
            | "subagent.started"
            | "subagent.completed"
            | "subagent.failed"
    )
}

/// `contribution_identity.stamped_types` (ADR-0044): the Event types a
/// rolling-dispatch Runner stamps with the contribution triple, routed to the
/// issue the triple's own `issue` names rather than through the serial
/// single-Active inference.
fn is_contribution_stamped_event(kind: &str) -> bool {
    matches!(
        kind,
        "agent.output"
            | "assistant.message"
            | "assistant.reasoning"
            | "tool.call"
            | "tool.result"
            | "usage.context_window"
            | "usage.tokens"
            | "subagent.started"
            | "subagent.completed"
            | "subagent.failed"
            | "wrapper.auto_close"
            | "wrapper.issue.closed"
            | "wrapper.issue.close_failed"
            | "wrapper.pr.advanced"
            | "wrapper.checkpoint.recorded"
            | "wrapper.commit.recorded"
    )
}

/// Whether a binding source names work the Iteration had already begun.
fn is_retroactive_binding(source: Option<&str>) -> bool {
    matches!(source, Some("closure" | "commit" | "single_member_pool"))
}

/// A recorded commit as a Log `event` line.
fn commit_log_text(commit: &CommitRecorded) -> String {
    let sha = commit.sha.as_deref().unwrap_or_default();
    let short: String = sha.chars().take(SHORT_SHA_LENGTH).collect();
    let mut text = format!("✓ commit {short}");
    if let Some(subject) = commit.subject.as_deref().filter(|s| !s.is_empty()) {
        text.push_str("  ");
        text.push_str(subject.split('\n').next().unwrap_or(subject));
    }
    text
}

/// The Log blocks one structured Agent Event contributes, as `(kind, text)`
/// in order, matching the Python core (#1043). A message is one block, a
/// reasoning block opens with [`THINKING_MARKER`], and a tool call is one
/// `event` line. Any other payload contributes nothing.
fn agent_event_blocks(payload: &EventPayload) -> Vec<(&'static str, String)> {
    match payload {
        EventPayload::AssistantMessage(message) => vec![(LOG_MESSAGE, message.content.clone())],
        EventPayload::AssistantReasoning(reasoning) if !reasoning.content.is_empty() => vec![
            (LOG_REASONING, THINKING_MARKER.to_string()),
            (LOG_REASONING, reasoning.content.clone()),
        ],
        EventPayload::ToolCall(call) => vec![(LOG_EVENT, tool_call_text(call))],
        _ => Vec::new(),
    }
}

/// A tool call as one Log `event` line: `◇ skill <name>` for the skill tool,
/// else `» <tool>  k=v …`, as the Python core's line printer writes it.
fn tool_call_text(call: &ToolCall) -> String {
    if call.tool_name == "skill" {
        let skill = call
            .arguments
            .as_ref()
            .and_then(|arguments| arguments.get("skill"))
            .and_then(Value::as_str)
            .filter(|skill| !skill.is_empty())
            .unwrap_or("(unknown)");
        return format!("◇ skill {skill}");
    }
    let arguments = match &call.arguments {
        Some(Value::Object(map)) => map
            .iter()
            .map(|(key, value)| format!("{key}={}", compact_value(value)))
            .collect::<Vec<_>>()
            .join(" "),
        Some(other) => compact_value(other),
        None => String::new(),
    };
    if arguments.is_empty() {
        format!("» {}", call.tool_name)
    } else {
        format!("» {}  {arguments}", call.tool_name)
    }
}

/// One argument value on one line, capped at [`COMPACT_VALUE_CHARS`]
/// characters.
fn compact_value(value: &Value) -> String {
    let text = python_str(value).replace('\n', " ");
    if text.chars().count() <= COMPACT_VALUE_CHARS {
        return text;
    }
    let kept: String = text.chars().take(COMPACT_VALUE_CHARS - 3).collect();
    format!("{kept}...")
}

/// Python's `str()` of a JSON-decoded value, so a non-string argument reads
/// as it does in the Python core's tool lines (`True`, `None`, `[1, 50]`).
fn python_str(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        other => python_repr(other),
    }
}

fn python_repr(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::Number(number) if number.is_f64() => {
            python_float_repr(number.as_f64().expect("a JSON float is finite"))
        }
        Value::Number(number) => number.to_string(),
        Value::String(text) => python_string_repr(text),
        Value::Array(items) => format!(
            "[{}]",
            items.iter().map(python_repr).collect::<Vec<_>>().join(", ")
        ),
        Value::Object(map) => format!(
            "{{{}}}",
            map.iter()
                .map(|(key, value)| format!("{}: {}", python_string_repr(key), python_repr(value)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

fn python_float_repr(number: f64) -> String {
    // Rust's shortest Debug form uses Python's fixed/scientific thresholds;
    // Python additionally signs and zero-pads scientific exponents.
    let text = format!("{number:?}");
    match text.split_once('e') {
        Some((mantissa, exponent)) => {
            let exponent: i32 = exponent.parse().expect("a float exponent is an integer");
            format!("{mantissa}e{exponent:+03}")
        }
        None => text,
    }
}

/// Python's `repr()` of a string: single-quoted, unless the text holds a
/// single quote and no double quote.
fn python_string_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut repr = String::with_capacity(text.len() + 2);
    repr.push(quote);
    for character in text.chars() {
        match character {
            '\\' => repr.push_str("\\\\"),
            '\n' => repr.push_str("\\n"),
            '\r' => repr.push_str("\\r"),
            '\t' => repr.push_str("\\t"),
            other if other == quote => {
                repr.push('\\');
                repr.push(other);
            }
            other if python_nonprintable(other) => {
                let code = other as u32;
                let escaped = match code {
                    0..=0xff => format!("\\x{code:02x}"),
                    0x100..=0xffff => format!("\\u{code:04x}"),
                    _ => format!("\\U{code:08x}"),
                };
                repr.push_str(&escaped);
            }
            other => repr.push(other),
        }
    }
    repr.push(quote);
    repr
}

fn python_nonprintable(character: char) -> bool {
    if character.is_ascii() {
        return character.is_ascii_control();
    }
    // String Debug uses Unicode printability. A prefix prevents it from also
    // escaping a printable combining mark solely because that mark comes first.
    let prefixed = format!(" {character}");
    prefixed.escape_debug().skip(1).take(3).eq("\\u{".chars())
}

fn subagent_lifecycle_text(kind: &str, lifecycle: &SubagentLifecycle) -> String {
    let name = lifecycle
        .agent_display_name
        .as_deref()
        .or(lifecycle.agent_name.as_deref())
        .unwrap_or("(unknown)");
    let identity = lifecycle
        .model
        .as_deref()
        .filter(|model| !model.is_empty())
        .map_or_else(|| name.to_string(), |model| format!("{name} @ {model}"));
    match kind {
        "subagent.started" => format!("Subagent started: {identity}"),
        "subagent.failed" => lifecycle.error.as_deref().map_or_else(
            || format!("Subagent failed: {identity}"),
            |error| format!("Subagent failed: {identity}: {error}"),
        ),
        _ => {
            let mut details = Vec::new();
            if let Some(duration) = lifecycle.duration_seconds {
                details.push(format!("{duration:.2}s"));
            }
            if let Some(tokens) = lifecycle.total_tokens {
                details.push(format!("{tokens} tokens"));
            }
            if let Some(calls) = lifecycle.total_tool_calls {
                details.push(format!("{calls} tool calls"));
            }
            let detail = if details.is_empty() {
                String::new()
            } else {
                format!(" ({})", details.join(", "))
            };
            format!("Subagent completed: {identity}{detail}")
        }
    }
}

fn auto_close_log_text(closure: &AutoClosed) -> String {
    let mut text = format!("✓ auto-closed {}", pickup_issue_label(&closure.issue));
    if let Some(sha) = closure.sha.as_deref().filter(|sha| !sha.is_empty()) {
        let short: String = sha.chars().take(SHORT_SHA_LENGTH).collect();
        text.push_str(&format!("  ({short})"));
    }
    text
}

fn pr_advance_log_text(advance: &PrAdvanced) -> String {
    let mut text = format!("↑ advanced PR {}", pickup_issue_label(&advance.pr));
    if let Some(sha) = advance.sha.as_deref().filter(|sha| !sha.is_empty()) {
        let short: String = sha.chars().take(SHORT_SHA_LENGTH).collect();
        text.push_str(&format!("  ({short})"));
    }
    text
}

/// The Log line one **Pickup** binding leaves on the issue it bound (#397).
///
/// Names the order as well as the issue, because "the runner took the oldest"
/// and "the runner took the only one left" are different facts about a backlog
/// and position alone cannot tell them apart.
/// Held identical in the Python reader: `Recovery: attempt N/K`.
fn recovery_attempt_text(attempt: u32, max_attempts: u32) -> String {
    format!("Recovery: attempt {attempt}/{max_attempts}")
}

fn pickup_bound_text(pickup: &Pickup) -> String {
    let mut text = format!("Pickup: bound {}", pickup_issue_label(&pickup.issue));
    let detail = [
        pickup.reason.clone().filter(|reason| !reason.is_empty()),
        pickup_order_phrase(pickup),
    ]
    .into_iter()
    .flatten()
    .collect::<Vec<_>>()
    .join(", ");
    if !detail.is_empty() {
        text.push_str(&format!(" ({detail})"));
    }
    text
}

/// The Log line one passed-over candidate earns, on its own ledger entry.
///
/// Attributed to the issue it names rather than to whichever issue happened to
/// be Active: a skip folded into the Active issue would say a Run passed over
/// the issue it was working.
fn pickup_skipped_text(pickup: &Pickup) -> String {
    let mut text = format!("Pickup: skipped {}", pickup_issue_label(&pickup.issue));
    if let Some(order) = pickup_order_phrase(pickup) {
        text.push_str(&format!(" at {order}"));
    }
    if let Some(reason) = pickup.reason.as_deref().filter(|reason| !reason.is_empty()) {
        text.push_str(&format!(" ({reason})"));
    }
    text
}

/// `position N of M`, or nothing when the Orchestrator reported no order.
fn pickup_order_phrase(pickup: &Pickup) -> Option<String> {
    match (pickup.position, pickup.considered) {
        (Some(position), Some(considered)) => Some(format!("position {position} of {considered}")),
        (Some(position), None) => Some(format!("position {position}")),
        _ => None,
    }
}

fn pickup_issue_label(issue: &IssueRef) -> String {
    match issue {
        IssueRef::Number(number) => format!("#{number}"),
        IssueRef::Path(path) => path.clone(),
    }
}

pub(crate) fn routing_resolution_text(resolved: &RoutingResolved) -> Option<String> {
    let origin = non_empty(resolved.reused_proposal_id.as_deref());
    let superseded = non_empty(resolved.superseded_proposal_id.as_deref());
    match resolved.routing_reuse.as_deref()? {
        ROUTE_REVALIDATED => {
            let mut text = match origin {
                Some(origin) => format!("Route revalidated: reused {origin}, no new assessment"),
                None => "Route revalidated: no new assessment".to_string(),
            };
            if let Some(at) = non_empty(resolved.reused_validated_at.as_deref()) {
                text.push_str(&format!("; decided: {at}"));
            }
            Some(text)
        }
        ROUTE_ELECTED => Some(match superseded {
            Some(superseded) => format!("Route assessed: {superseded} no longer validates"),
            None => "Route assessed: no reusable route for this issue".to_string(),
        }),
        // A spelling this Dashboard does not know is reported as it arrived
        // rather than translated into one of the two it does: guessing would
        // make a newer Orchestrator's provenance read as something it is not.
        other => Some(format!("Route resolved: {other}")),
    }
}

fn non_empty_reported(value: &Option<Option<String>>) -> Option<Option<String>> {
    match value {
        Some(Some(value)) => non_empty(Some(value)).map(Some),
        value => value.clone(),
    }
}

pub(crate) fn preparation_effort_text(effort: &Option<Option<String>>, missing: &str) -> String {
    match non_empty_reported(effort) {
        Some(Some(effort)) => effort,
        Some(None) => "not configurable".to_string(),
        None => missing.to_string(),
    }
}

pub(crate) fn routing_preparation_text(prepared: &RoutingPrepared) -> Option<String> {
    match prepared.state.as_deref()? {
        ROUTE_PREPARATION_PROPOSED => {
            let model = non_empty(prepared.model.as_deref())?;
            let effort = preparation_effort_text(&prepared.effort, "default");
            // "not bound" is carried in the line itself rather than left to the
            // reader: this is the one Dashboard phrase that could be mistaken
            // for a Pickup, and the Queue row it must not have written is the
            // only other place an operator would check.
            let mut text = format!("Route proposed: {model}@{effort} (not bound)");
            for (label, value) in [
                ("proposal", non_empty(prepared.proposal_id.as_deref())),
                ("rationale", non_empty(prepared.summary.as_deref())),
                (
                    "identity",
                    non_empty(prepared.relevant_input_identity.as_deref()),
                ),
                ("prepared", non_empty(prepared.prepared_at.as_deref())),
                ("valid until", non_empty(prepared.valid_until.as_deref())),
                (
                    "evidence source",
                    non_empty(prepared.evidence_source.as_deref()),
                ),
                (
                    "source model",
                    non_empty(prepared.source_model_identity.as_deref()),
                ),
                (
                    "evidence retrieved",
                    non_empty(prepared.evidence_retrieved_at.as_deref()),
                ),
                (
                    "capabilities retrieved",
                    non_empty(prepared.capabilities_retrieved_at.as_deref()),
                ),
                ("measured", non_empty(prepared.measurement_at.as_deref())),
                (
                    "benchmark",
                    non_empty(prepared.benchmark_version.as_deref()),
                ),
                ("conditions", non_empty(prepared.conditions.as_deref())),
            ] {
                if let Some(value) = value {
                    text.push_str(&format!("; {label}: {value}"));
                }
            }
            if let Some(model) = non_empty(prepared.selector_model.as_deref()) {
                let effort = preparation_effort_text(&prepared.selector_effort, "backend default");
                text.push_str(&format!("; selector: {model}@{effort}"));
                if let Some(tier) = non_empty(prepared.selector_context_tier.as_deref()) {
                    text.push_str(&format!("/{tier}"));
                }
            }
            if prepared.routing_overshot == Some(true) {
                text.push_str("; overshot");
            }
            Some(text)
        }
        ROUTE_PREPARATION_STATIC => {
            Some("Route preparation: static route applies, no selector call".to_string())
        }
        ROUTE_PREPARATION_REUSABLE => Some(
            "Route preparation: an earlier decision is available for Pickup revalidation"
                .to_string(),
        ),
        ROUTE_PREPARATION_UNAVAILABLE => {
            let text = match non_empty(prepared.detail.as_deref())
                .or_else(|| non_empty(prepared.reason.as_deref()))
            {
                Some(why) => {
                    format!("Route not prepared: {why}; available for Pickup revalidation")
                }
                None => "Route not prepared; available for Pickup revalidation".to_string(),
            };
            Some(if prepared.routing_overshot == Some(true) {
                format!("{text}; overshot")
            } else {
                text
            })
        }
        // A spelling this Dashboard does not know is reported as it arrived
        // rather than translated into one it does.
        other => Some(format!("Route preparation: {other}")),
    }
}

fn routing_delivery_text(delivery: &RoutingDelivery) -> String {
    let mut text = format!("Route delivery: {}", delivery.status.as_str());
    if let Some(label) = delivery.label.as_deref().filter(|label| !label.is_empty()) {
        text.push_str(&format!(" ({label})"));
    }
    text
}

fn non_empty(value: Option<&str>) -> Option<String> {
    value.filter(|value| !value.is_empty()).map(str::to_string)
}

fn split_log_block(kind: &str, text: &str, at: Option<Timestamp>) -> Vec<LogLine> {
    text.split('\n')
        .map(|line| LogLine {
            ordinal: 0,
            at,
            kind: kind.to_string(),
            content: LogContent::Text(line.to_string()),
        })
        .collect()
}

fn contribution_from(
    iteration: Option<i64>,
    rollup: &IterationEnd,
    row: &IterationIssue,
    is_lane: bool,
    route: Option<ResolvedRoute>,
    commits: Option<i64>,
    pr_advances: Option<i64>,
) -> IssueContribution {
    // An Orchestrator without token telemetry sends a `consumption` record
    // whose counters are null. The Wrapper contract forbids re-reporting that
    // as an observed zero, so Consumption stays unknown until at least one
    // counter is a real number.
    let consumption = row.consumption.clone().unwrap_or_default();
    let usage_observed = consumption.tokens_in.is_some() || consumption.tokens_out.is_some();
    IssueContribution {
        // A Lane's work is named by the Lane it ran in, not by the serial
        // Iteration number it happened to share with its siblings.
        kind: if is_lane { "lane" } else { "iteration" },
        contribution_id: String::new(),
        iteration: if is_lane { None } else { iteration },
        lane: is_lane.then(|| LaneSlot::from(row.issue.clone())),
        outcome: rollup.outcome.clone(),
        duration_seconds: rollup.duration_seconds.map(|value| value.max(0.0)),
        status: row
            .status
            .clone()
            .unwrap_or_else(|| STATUS_NO_PROGRESS.to_string()),
        ending: row.ending.clone(),
        commits,
        pr_advances,
        active_seconds: row.active_seconds.unwrap_or(0.0).max(0.0),
        route,
        model: usage_observed
            .then(|| consumption.model.clone())
            .flatten()
            .filter(|model| !model.is_empty()),
        tokens_in: if usage_observed {
            consumption.tokens_in.unwrap_or(0).max(0)
        } else {
            0
        },
        tokens_out: if usage_observed {
            consumption.tokens_out.unwrap_or(0).max(0)
        } else {
            0
        },
        usage_observed,
        credits: consumption.credits,
        premium_requests: consumption.premium_requests,
        cache_read: consumption.cache_read.map(|value| value.max(0)),
        cache_write: consumption.cache_write.map(|value| value.max(0)),
        peak_context_window: row.peak_context_window,
        drift: None,
    }
}

/// One finalized **Lane contribution** row from its authoritative
/// `wrapper.contribution.end` record (ADR-0044).
///
/// Named on the contribution's own terms — `reason` for how it ended,
/// `closure_outcome` for its terminal status — rather than the Iteration
/// vocabulary `contribution_from` reads: a contribution answers "what did
/// this piece of work cost and achieve", not "what happened this round".
/// `cost_usd` is retired on the same terms as the Iteration rollup's (#330),
/// so Credits and Premium requests are never populated from it.
fn contribution_from_rolling(
    contribution: &ContributionIdentity,
    end: &ContributionEnd,
    route: Option<ResolvedRoute>,
    drift: Option<i64>,
    commits: Option<i64>,
    pr_advances: Option<i64>,
) -> IssueContribution {
    let summary = end.summary.clone().unwrap_or_default();
    let issue_row = end
        .issues
        .iter()
        .find(|row| row.issue == contribution.issue);
    let consumption = issue_row.and_then(|row| row.consumption.as_ref());
    let usage_observed = summary.tokens_in.is_some() || summary.tokens_out.is_some();
    // The issue row is the Dashboard status (`no-progress`). `closure_outcome`
    // keeps the rollup's own spelling (`no_progress`) and is only the fallback
    // a record without an issue row already used.
    let status = issue_row
        .and_then(|row| row.status.clone())
        .filter(|status| !status.is_empty())
        .or(summary.closure_outcome.clone())
        .unwrap_or_else(|| STATUS_NO_PROGRESS.to_string());
    IssueContribution {
        kind: "contribution",
        contribution_id: contribution.contribution_id.clone(),
        iteration: None,
        lane: Some(contribution.lane_id.clone()),
        outcome: end.reason.clone(),
        duration_seconds: summary.lifecycle_seconds.map(|value| value.max(0.0)),
        status,
        ending: end.ending.clone(),
        commits,
        pr_advances,
        active_seconds: summary.agent_seconds.unwrap_or(0.0).max(0.0),
        route,
        model: usage_observed
            .then(|| summary.model.clone())
            .flatten()
            .filter(|model| !model.is_empty()),
        tokens_in: if usage_observed {
            summary.tokens_in.unwrap_or(0).max(0)
        } else {
            0
        },
        tokens_out: if usage_observed {
            summary.tokens_out.unwrap_or(0).max(0)
        } else {
            0
        },
        usage_observed,
        credits: consumption.and_then(|usage| usage.credits),
        premium_requests: consumption.and_then(|usage| usage.premium_requests),
        cache_read: consumption
            .and_then(|usage| usage.cache_read)
            .map(|value| value.max(0)),
        cache_write: consumption
            .and_then(|usage| usage.cache_write)
            .map(|value| value.max(0)),
        peak_context_window: summary.peak_context_window,
        drift,
    }
}

fn positive_commit_count(count: i64) -> Option<i64> {
    (count > 0).then_some(count)
}

/// Project one finalized **Lane contribution**'s Summary row (ADR-0044).
fn contribution_summary_entry(
    contribution: &ContributionIdentity,
    end: &ContributionEnd,
    row: &IssueContribution,
) -> ContributionSummaryEntry {
    let summary = end.summary.clone().unwrap_or_default();
    ContributionSummaryEntry {
        lane: Some(contribution.lane_id.clone()),
        outcome: end.reason.clone(),
        duration_seconds: summary.lifecycle_seconds.map(|value| value.max(0.0)),
        model: summary.model.clone().filter(|model| !model.is_empty()),
        tokens_in: summary.tokens_in.map(|value| value.max(0)),
        tokens_out: summary.tokens_out.map(|value| value.max(0)),
        observed_tokens: summary.observed_tokens.map(|value| value.max(0)),
        credits: row.credits,
        premium_requests: row.premium_requests,
        tool_count: summary.tool_count.map(|value| value.max(0)),
        skill_call_count: summary.skill_call_count.map(|value| value.max(0)),
        skills_consulted: summary.skills_consulted,
        commits: summary.commits.unwrap_or(0).max(0),
        auto_closures: summary.closures.unwrap_or(0).max(0),
        peak_context_window: summary.peak_context_window,
    }
}

/// Recompute one issue's aggregate Consumption from its own accumulated
/// contributions.
///
/// Shared by the Wave rollup path and the rolling-contribution path so the
/// Queue's all-or-nothing billed-total rule — a total missing one
/// contribution's term latches to unknown rather than understating the work —
/// is enforced identically by both.
fn recompute_contribution_totals(entry: &mut IssueLedgerEntry) {
    entry.usage_observed = entry
        .contributions
        .iter()
        .any(|contribution| contribution.usage_observed);
    entry.tokens_in = entry
        .contributions
        .iter()
        .map(|contribution| contribution.tokens_in)
        .sum();
    entry.tokens_out = entry
        .contributions
        .iter()
        .map(|contribution| contribution.tokens_out)
        .sum();
    let mut credits = BilledTotal::default();
    let mut premium_requests = BilledTotal::default();
    for contribution in &entry.contributions {
        credits.add(contribution.credits);
        premium_requests.add(contribution.premium_requests);
    }
    entry.credits = credits;
    entry.premium_requests = premium_requests;
}

fn push_bounded(buffer: &mut Vec<LogLine>, mut line: LogLine) {
    line.ordinal = buffer
        .last()
        .map_or(0, |last| last.ordinal.saturating_add(1));
    if buffer.len() == LOG_TAIL_LINES {
        buffer.remove(0);
    }
    buffer.push(line);
}

#[cfg(test)]
mod ending_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn finished_attempts_keep_their_own_facts_after_serial_and_rolling_reactivation() {
        for rolling in [false, true] {
            let mut state = DashboardState::new(RunInputs::default());
            let mut record = |kind: &str, attempt: i64, mut fields: serde_json::Value| {
                fields["type"] = json!(kind);
                fields["iter"] = if rolling { json!(null) } else { json!(attempt) };
                if rolling {
                    fields["issue"] = json!(42);
                    fields["contribution_id"] = json!(format!("c-{attempt}"));
                    fields["lane_id"] = json!("lane-1");
                }
                state.apply(&Event::from_json(&fields).unwrap());
            };
            for attempt in [1, 2] {
                if rolling {
                    record("wrapper.contribution.start", attempt, json!({}));
                } else {
                    record("wrapper.iteration.start", attempt, json!({}));
                    record("wrapper.issue.activated", attempt, json!({"issue": 42}));
                }
                if attempt == 1 {
                    record("wrapper.commit.recorded", attempt, json!({"sha": "first"}));
                    record("wrapper.pr.advanced", attempt, json!({"pr": 42}));
                }
                let mut outcome = json!({"issues": [{"issue": 42, "status": "no-progress"}]});
                if attempt == 1 {
                    if rolling {
                        outcome["ending"] = json!("crash");
                    } else {
                        outcome["issues"][0]["ending"] = json!("crash");
                    }
                }
                record(
                    if rolling {
                        "wrapper.contribution.end"
                    } else {
                        "wrapper.iteration.end"
                    },
                    attempt,
                    outcome,
                );
            }
            let entry = &state.ledger[&IssueRef::number(42)];
            assert_eq!(entry.ending, None);
            assert_eq!(entry.commits, None);
            assert_eq!(entry.pr_advances, None);
            assert_eq!(entry.contributions[0].ending.as_deref(), Some("crash"));
            assert_eq!(entry.contributions[0].commits, Some(1));
            assert_eq!(entry.contributions[0].pr_advances, Some(1));
            assert_eq!(entry.contributions[1].ending, None);
            assert_eq!(entry.contributions[1].commits, None);
            assert_eq!(entry.contributions[1].pr_advances, None);
        }
    }
}
