//! The git-loopy semantic Dashboard core.
//!
//! This library turns the shared git-loopy Event stream into the same
//! renderer-neutral Dashboard and drill-in view the Python runner projects,
//! pinned by `git-loopy/conformance/dashboard-insights.json`.
//!
//! The public boundary is deliberately free of transport: it takes decoded
//! [`Event`] values and an injected [`ViewContext`] (instant, [`Zone`], and
//! [`TerminalCapabilities`]) and returns a [`RunView`]. It opens no process,
//! reads no file, and touches no terminal, so the standalone `git-loopy-tui`
//! helper and the future in-process Rust Orchestrator embed the same core
//! rather than forking its behaviour (ADR-0013).

mod activity;
mod band;
mod drain;
mod event;
mod input;
mod navigation;
mod notice;
mod python_printable;
mod render;
mod session;
mod state;
mod timestamp;
mod unread_pin_notice;
mod view;
mod zoneinfo;

pub use band::{
    ActivityBand, ACTIVITY_BAND_COLLAPSED_HEIGHT, ACTIVITY_BAND_HEIGHT, ACTIVITY_BAND_MIN_HEIGHT,
    QUEUE_MIN_HEIGHT,
};
pub use event::{Event, EventPayload, InsightCapabilities, IssueRef, LaneSlot};
pub use input::{Admission, Input, InputQueue, Pointer, PointerAction};
pub use navigation::{Flow, Key, LogPosition, Screen};
pub use notice::unbound_run_outcomes;
pub use render::{
    activity_ceiling, dashboard_bands, draw_dashboard, draw_drill_in, draw_frame, DashboardBands,
};
pub use session::{
    drive_dashboard, DashboardFrame, DashboardSession, DashboardSurface, Diagnostics,
};
pub use state::{DashboardState, ExecutionHostProvenance, RunInputs};
pub use timestamp::{
    Timestamp, Zone, ZoneDaylightRule, ZoneRuleDate, ZoneTailRule, ZoneTransition,
};
pub use view::{
    project_run_view, Activity, ActivityWindow, ConsumptionView, ContextFill, ContributionRow,
    Dashboard, DeliveryView, DetailHeader, DrainCohortView, DrillIn, ExecutionHostView, Header,
    IssueLog, IterationBreakdown, LogLineView, ParallelDeclaration, PeakContext, Queue, QueueRow,
    RecoveryView, RefillTurn, RunView, SerialDrainView, Strikes, Summary, SummaryRow,
    TerminalCapabilities, ViewContext, WindDownDeclaration,
};
pub use zoneinfo::{zone_from_posix_tz, zone_from_tz_data};

/// The Event-schema major version this core decodes.
pub const SUPPORTED_EVENT_SCHEMA_VERSION: u32 = 1;

/// The Wrapper-contract version whose Dashboard seam this core implements.
///
/// Derived from `git-loopy/conformance/dashboard-insights.json`'s
/// `wrapper_contract_version` and gated against it
/// (`tests/wrapper_contract_version.rs`, ADR-0044): the Wrapper contract went
/// to 2.0 when Continuation was decommissioned (ADR-0046), a breaking change
/// no minor bump could honestly encode.
pub const WRAPPER_CONTRACT_VERSION: &str = "2.41";
