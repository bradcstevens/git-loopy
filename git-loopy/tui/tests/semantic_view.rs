//! Semantic-Dashboard tests driven through the public library boundary.

use git_loopy_tui::{
    project_run_view, DashboardState, Event, EventPayload, IssueRef, RunInputs,
    TerminalCapabilities, Timestamp, ViewContext, Zone,
};
use serde_json::Value;

fn at(rfc3339: &str) -> Timestamp {
    Timestamp::parse_rfc3339(rfc3339).expect("fixture timestamp parses")
}

#[test]
fn account_control_is_run_level_and_retains_budgets_without_issue_status() {
    let mut state = DashboardState::new(RunInputs::new("work-model", "high"));
    let ctx = context("2026-05-16T00:00:01Z", 0);
    assert!(
        view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]
            .get("account")
            .is_none()
    );
    for (phase, cause, opened) in [
        ("cooldown", "rate_refusal", false),
        ("probing", "probe_admitted", false),
        ("probing", "probe_succeeded", true),
        ("stopping", "terminal_refusal", false),
    ] {
        let payload = serde_json::json!({
            "type": "wrapper.account.state", "iter": null, "state": phase,
            "kind": "rate_limited", "cause": cause, "retries_remaining": 1,
            "wait_remaining_seconds": 90.0, "admission_open": opened,
        });
        state.apply(&Event::from_jsonl_line(&payload.to_string()).unwrap());
        let projected = view(&state, &ctx, IssueRef::number(42));
        assert_eq!(
            projected["dashboard"]["header"]["account"],
            serde_json::json!({
                "state": phase, "kind": "rate_limited", "cause": cause,
                "retries_remaining": 1, "wait_remaining_seconds": 90.0,
                "admission_open": opened,
            })
        );
        assert_eq!(
            projected["dashboard"]["queue"]["rows"],
            serde_json::json!([])
        );
    }
}

fn context(now: &str, offset_minutes: i32) -> ViewContext {
    ViewContext {
        now: at(now),
        now_monotonic: None,
        zone: Zone::from_offset_minutes(offset_minutes),
        capabilities: TerminalCapabilities::default(),
    }
}

fn view(state: &DashboardState, ctx: &ViewContext, drill_in: IssueRef) -> Value {
    serde_json::to_value(project_run_view(state, ctx, &drill_in)).expect("view serializes")
}

fn keys(value: &Value) -> Vec<String> {
    value
        .as_object()
        .expect("object")
        .keys()
        .map(String::from)
        .collect()
}

#[test]
fn routing_consumption_belongs_to_the_run_not_the_open_work() {
    let mut state = DashboardState::new(RunInputs::new("work-model", "high"));
    for raw in [
        r#"{"type":"wrapper.iteration.start","iter":1}"#,
        r#"{"type":"usage.tokens","run_id":"run-1","iter":null,"input":100,"output":20,"credits":0.2}"#,
        r#"{"type":"wrapper.issue.activated","iter":1,"issue":42,"activated_at":"2026-05-16T00:00:00Z","binding_source":"pickup"}"#,
        r#"{"type":"usage.tokens","iter":1,"input":7,"output":3,"credits":0.1}"#,
        r#"{"type":"usage.tokens","run_id":"run-1","iter":null,"input":100,"output":20,"credits":0.3}"#,
    ] {
        state.apply(&Event::from_jsonl_line(raw).expect("event decodes"));
    }
    let projected = view(
        &state,
        &context("2026-05-16T00:00:01Z", 0),
        IssueRef::number(42),
    );
    let work = &projected["dashboard"]["queue"]["rows"][0];
    assert_eq!(work["tokens_in"], 7);
    assert_eq!(work["credits"], 0.1);
    let run = &projected["dashboard"]["summary"]["run_consumption"];
    assert_eq!(run["tokens_in"], 200);
    assert_eq!(run["tokens_out"], 40);
    assert_eq!(run["credits"], 0.5);
    assert!(run["premium_requests"].is_null());
    assert_eq!(
        projected["dashboard"]["summary"]["rows"],
        serde_json::json!([])
    );

    state.apply(
        &Event::from_jsonl_line(
            r#"{"type":"usage.tokens","run_id":"run-1","iter":null,"input":10,"output":2}"#,
        )
        .expect("unbilled event decodes"),
    );
    let projected = view(
        &state,
        &context("2026-05-16T00:00:02Z", 0),
        IssueRef::number(42),
    );
    assert_eq!(
        projected["dashboard"]["summary"]["run_consumption"]["tokens_in"],
        210
    );
    assert!(projected["dashboard"]["summary"]["run_consumption"]["credits"].is_null());
    assert_eq!(projected["dashboard"]["queue"]["rows"][0]["credits"], 0.1);
}

#[test]
fn a_run_projects_the_canonical_band_inventory_before_any_event() {
    let state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    let ctx = context("2026-05-16T00:00:00.000Z", -360);

    let projected = view(&state, &ctx, IssueRef::number(42));

    assert_eq!(
        keys(&projected["dashboard"]),
        ["header", "queue", "activity", "summary"]
    );
    assert_eq!(
        keys(&projected["drill_in"]),
        ["detail_header", "iteration_breakdown", "log"]
    );
    assert_eq!(
        projected["dashboard"]["queue"]["columns"],
        serde_json::json!([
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
            "premium_requests"
        ])
    );
}

#[test]
fn a_two_stage_stop_stays_live_until_the_run_records_its_operator_outcome() {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    let start = Event::from_jsonl_line(
        r#"{"type":"wrapper.run.start","run_id":"run-1","ts":"2026-05-16T00:00:00.000Z"}"#,
    )
    .expect("start event decodes");
    let drain = Event::from_jsonl_line(
        r#"{"type":"wrapper.stop.requested","cause":"operator_stop","stage":"drain","draining":0,"run_id":"run-1","ts":"2026-05-16T00:00:01.000Z"}"#,
    )
    .expect("stop event decodes");
    let end = Event::from_jsonl_line(
        r#"{"type":"wrapper.run.end","outcome":"operator_stop","run_id":"run-1","ts":"2026-05-16T00:00:02.000Z"}"#,
    )
    .expect("end event decodes");

    state.apply(&start);
    state.apply(&drain);
    let ctx = context("2026-05-16T00:00:01.000Z", 0);
    assert_eq!(
        view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]["status"],
        "draining"
    );
    let cancel = Event::from_jsonl_line(
        r#"{"type":"wrapper.stop.requested","cause":"operator_stop","stage":"cancel","draining":0,"run_id":"run-1","ts":"2026-05-16T00:00:01.500Z"}"#,
    )
    .expect("cancel event decodes");
    state.apply(&cancel);
    assert_eq!(
        view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]["status"],
        "stopping"
    );
    state.apply(&end);
    assert_eq!(
        view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]["status"],
        "operator_stop"
    );
}

#[test]
fn a_strike_wind_down_lifts_only_when_the_trace_says_so() {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    let ctx = context("2026-05-16T00:00:01.000Z", 0);

    // A legacy interruption is not an operator Stop or a Wind-down.
    state.apply(
        &Event::from_jsonl_line(
            r#"{"type":"wrapper.run.end","outcome":"interrupted","run_id":"run-1"}"#,
        )
        .expect("legacy end decodes"),
    );
    assert!(state.wind_down().is_none());
    assert!(!state.wind_down_observed());

    state.apply(
        &Event::from_jsonl_line(
            r#"{"type":"wrapper.stop.requested","cause":"strike_limit","stage":"drain","draining":2,"run_id":"run-2"}"#,
        )
        .expect("strike drain decodes"),
    );
    assert_eq!(
        view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]["status"],
        "draining"
    );
    state.apply(
        &Event::from_jsonl_line(
            r#"{"type":"wrapper.stop.lifted","cause":"strike_limit","draining":1,"run_id":"run-2"}"#,
        )
        .expect("lift decodes"),
    );
    assert_eq!(
        view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]["status"],
        "running"
    );
    assert!(state.wind_down().is_none());
    assert!(state.wind_down_observed());
}

#[test]
fn a_spent_iteration_cap_stays_draining_until_its_run_ends() {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    let ctx = context("2026-05-16T00:00:01.000Z", 0);

    state.apply(
        &Event::from_jsonl_line(
            r#"{"type":"wrapper.stop.requested","cause":"iteration_cap","stage":"drain","draining":0,"run_id":"run-1"}"#,
        )
        .expect("cap drain decodes"),
    );
    state.apply(
        &Event::from_jsonl_line(
            r#"{"type":"wrapper.stop.lifted","cause":"strike_limit","draining":0,"run_id":"run-1"}"#,
        )
        .expect("unrelated lift decodes"),
    );

    assert_eq!(state.wind_down(), Some(("iteration_cap", "drain", 0)));
    assert_eq!(
        view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]["status"],
        "draining"
    );

    state.apply(
        &Event::from_jsonl_line(
            r#"{"type":"wrapper.run.end","outcome":"iteration_cap","run_id":"run-1"}"#,
        )
        .expect("cap end decodes"),
    );
    assert_eq!(
        view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]["status"],
        "iteration_cap"
    );
}

#[test]
fn a_per_issue_strike_count_follows_the_issue_at_stake() {
    // ADR-0070: the Python Runner names the issue it charged, and the Header's
    // count is that issue's budget, never a sum across issues.
    let header = |events: &[&str]| {
        reduce_jsonl(events, IssueRef::number(7))["dashboard"]["header"]["strikes"].clone()
    };
    let start = r#"{"type":"wrapper.run.start","run_id":"r1","max_nmt_strikes":3}"#;
    let charge_7 = r#"{"type":"wrapper.strike","run_id":"r1","iter":1,"issue":7,"ending":"no_more_tasks","strikes":2,"max_strikes":3,"outcome":"warn"}"#;
    let charge_8 = r#"{"type":"wrapper.strike","run_id":"r1","iter":2,"issue":8,"ending":"timeout","strikes":1,"max_strikes":3,"outcome":"warn"}"#;
    let activate_7 = r#"{"type":"wrapper.issue.activated","run_id":"r1","iter":3,"issue":7}"#;
    let activate_9 = r#"{"type":"wrapper.issue.activated","run_id":"r1","iter":3,"issue":9}"#;

    assert_eq!(
        header(&[start, charge_7]),
        serde_json::json!({"current": 2, "limit": 3})
    );
    assert_eq!(
        header(&[start, charge_7, charge_8]),
        serde_json::json!({"current": 1, "limit": 3})
    );
    assert_eq!(
        header(&[start, charge_7, charge_8, activate_7]),
        serde_json::json!({"current": 2, "limit": 3})
    );
    assert_eq!(
        header(&[start, charge_7, charge_8, activate_9]),
        serde_json::json!({"current": 0, "limit": 3})
    );
}

#[test]
fn a_strike_naming_no_issue_is_the_run_wide_count() {
    // The shell and PowerShell Orchestrators count consecutive no-progress
    // Iterations for the whole Run and name no issue.
    let projected = reduce_jsonl(
        &[
            r#"{"type":"wrapper.run.start","run_id":"r1","max_nmt_strikes":3}"#,
            r#"{"type":"wrapper.issue.activated","run_id":"r1","iter":1,"issue":7}"#,
            r#"{"type":"wrapper.strike","run_id":"r1","iter":1,"strikes":2,"max_strikes":3,"outcome":"warn"}"#,
        ],
        IssueRef::number(7),
    );
    assert_eq!(
        projected["dashboard"]["header"]["strikes"],
        serde_json::json!({"current": 2, "limit": 3})
    );
}

/// Drive a fresh Run through a sequence of raw Events and project it.
fn reduce(events: &[Value], drill_in: IssueRef) -> Value {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    for event in events {
        if let Some(decoded) = Event::from_json(event) {
            state.apply(&decoded);
        }
    }
    let ctx = context("2026-05-16T00:01:00.000Z", 0);
    view(&state, &ctx, drill_in)
}

/// Drive raw JSONL Events through the public decoder and reducer.
fn reduce_jsonl(events: &[&str], drill_in: IssueRef) -> Value {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    for line in events {
        let event = Event::from_jsonl_line(line).expect("fixture Event line decodes");
        state.apply(&event);
    }
    let ctx = context("2026-05-16T00:01:00.000Z", 0);
    view(&state, &ctx, drill_in)
}

#[test]
fn a_release_line_advance_replaces_the_headers_placeholder_with_its_latest_value() {
    let no_advance = reduce_jsonl(
        &[r#"{"type":"wrapper.run.start","run_id":"run-1"}"#],
        IssueRef::number(42),
    );
    assert!(
        no_advance["dashboard"]["header"]["release_target"].is_null(),
        "a Run has no Release target until a successful advance records one"
    );
    assert!(
        no_advance["dashboard"]["header"]["release_version"].is_null(),
        "a Run has no Release version until a successful advance records one"
    );

    let advanced = reduce_jsonl(
        &[
            r#"{"type":"wrapper.release.advanced","bump_class":"patch","issue":42,"release_target":"1.2.4","release_version":"1.2.4-alpha.1"}"#,
            r#"{"type":"wrapper.release.advanced","bump_class":"minor","issue":43,"release_target":"1.3.0","release_version":"1.3.0-alpha.2"}"#,
        ],
        IssueRef::number(42),
    );
    assert_eq!(
        advanced["dashboard"]["header"]["release_target"],
        serde_json::json!("1.3.0")
    );
    assert_eq!(
        advanced["dashboard"]["header"]["release_version"],
        serde_json::json!("1.3.0-alpha.2")
    );
}

#[test]
fn the_header_names_the_release_version_that_started_the_run() {
    let before = reduce_jsonl(&[], IssueRef::number(42));
    assert!(before["dashboard"]["header"]["run_release_version"].is_null());

    let started = reduce_jsonl(
        &[r#"{"type":"wrapper.run.start","run_id":"run-1","release_version":"0.11.2"}"#],
        IssueRef::number(42),
    );
    assert_eq!(
        started["dashboard"]["header"]["run_release_version"],
        serde_json::json!("0.11.2")
    );
    assert!(
        started["dashboard"]["header"]["release_version"].is_null(),
        "the Release line's advance is a different fact and stays separate"
    );

    for undeclared in [
        r#"{"type":"wrapper.run.start","run_id":"run-1"}"#,
        r#"{"type":"wrapper.run.start","run_id":"run-1","release_version":""}"#,
    ] {
        let projected = reduce_jsonl(&[undeclared], IssueRef::number(42));
        assert!(
            projected["dashboard"]["header"]["run_release_version"].is_null(),
            "{undeclared}"
        );
    }

    let malformed = reduce_jsonl(
        &[
            r#"{"type":"wrapper.run.start","run_id":"run-1","release_version":7,"max_nmt_strikes":5}"#,
        ],
        IssueRef::number(42),
    );
    assert!(malformed["dashboard"]["header"]["run_release_version"].is_null());
    assert_eq!(
        malformed["dashboard"]["header"]["strikes"]["limit"],
        serde_json::json!(5),
        "a malformed version must not discard the rest of the Run start"
    );
}

fn queue_row(projected: &Value, issue: i64) -> &Value {
    projected["dashboard"]["queue"]["rows"]
        .as_array()
        .expect("rows is a list")
        .iter()
        .find(|row| row["issue"] == serde_json::json!(issue))
        .expect("the Active issue has a Queue row")
}

#[test]
fn a_reported_bill_reaches_the_queue_row_and_the_drill_in() {
    let events = vec![
        serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
        serde_json::json!({"type": "wrapper.issue.activated", "iter": 1, "issue": 42}),
        serde_json::json!({
            "type": "usage.tokens",
            "iter": 1,
            "input": 100,
            "output": 50,
            "credits": 1.5,
            "premium_requests": 2.0,
            "cache_read": 10,
            "cache_write": 4
        }),
    ];
    let projected = reduce(&events, IssueRef::number(42));

    let row = queue_row(&projected, 42);
    assert_eq!(row["credits"], serde_json::json!(1.5));
    assert_eq!(row["premium_requests"], serde_json::json!(2.0));
}

#[test]
fn a_reported_cache_split_reaches_the_drill_in_consumption() {
    let events = vec![
        serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
        serde_json::json!({"type": "wrapper.issue.activated", "iter": 1, "issue": 42}),
        serde_json::json!({
            "type": "wrapper.iteration.end",
            "iter": 1,
            "outcome": "closed",
            "issues": [{
                "issue": 42,
                "status": "closed",
                "consumption": {
                    "tokens_in": 100,
                    "tokens_out": 50,
                    "credits": 1.5,
                    "premium_requests": 2.0,
                    "cache_read": 10,
                    "cache_write": 4
                }
            }]
        }),
    ];
    let projected = reduce(&events, IssueRef::number(42));

    let contribution = &projected["drill_in"]["iteration_breakdown"]["rows"][0];
    assert_eq!(contribution["credits"], serde_json::json!(1.5));
    assert_eq!(contribution["premium_requests"], serde_json::json!(2.0));
    assert_eq!(
        contribution["consumption"]["cache_read"],
        serde_json::json!(10)
    );
    assert_eq!(
        contribution["consumption"]["cache_write"],
        serde_json::json!(4)
    );
    // And the reported bill folds up to the Queue row for the issue.
    assert_eq!(queue_row(&projected, 42)["credits"], serde_json::json!(1.5));
}

#[test]
fn a_reported_bill_sums_across_samples_on_the_active_issue() {
    let events = vec![
        serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
        serde_json::json!({"type": "wrapper.issue.activated", "iter": 1, "issue": 42}),
        serde_json::json!({
            "type": "usage.tokens", "iter": 1,
            "credits": 1.0, "premium_requests": 1.0
        }),
        serde_json::json!({
            "type": "usage.tokens", "iter": 1,
            "credits": 0.25, "premium_requests": 1.0
        }),
    ];
    let projected = reduce(&events, IssueRef::number(42));

    let row = queue_row(&projected, 42);
    assert_eq!(row["credits"], serde_json::json!(1.25));
    assert_eq!(row["premium_requests"], serde_json::json!(2.0));
}

#[test]
fn one_unbilled_sample_latches_the_issue_total_to_unknown_never_zero() {
    let events = vec![
        serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
        serde_json::json!({"type": "wrapper.issue.activated", "iter": 1, "issue": 42}),
        serde_json::json!({
            "type": "usage.tokens", "iter": 1,
            "credits": 1.5, "premium_requests": 2.0
        }),
        // A later sample the harness could not price latches every billed
        // total to unknown: a sum missing one term understates the work, and
        // a zero would say the Iteration was free rather than unmeasured.
        serde_json::json!({"type": "usage.tokens", "iter": 1, "input": 5, "output": 5}),
    ];
    let projected = reduce(&events, IssueRef::number(42));

    let row = queue_row(&projected, 42);
    assert!(
        row["credits"].is_null(),
        "a missing billing term latches the Credits total to unknown, not the partial sum"
    );
    assert!(
        row["premium_requests"].is_null(),
        "and never to an observed zero"
    );
}

#[test]
fn an_orchestrator_that_cannot_report_cost_declares_it_rather_than_leaving_one_unknown() {
    // Two facts arrive as the same `null` Credits cell: *no billing telemetry*
    // and *this Orchestrator cannot report Cost at all*. Only the second is a
    // property of the Run, so the projection states it once (ADR-0026).
    let events = vec![
        serde_json::json!({
            "type": "wrapper.run.start",
            "insight_capabilities": {"agent_output": true, "cost": false}
        }),
        serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
        serde_json::json!({"type": "wrapper.issue.activated", "iter": 1, "issue": 42}),
    ];
    let projected = reduce(&events, IssueRef::number(42));

    assert_eq!(
        projected["dashboard"]["header"]["cost"]["availability"],
        serde_json::json!("unavailable")
    );
    // The Cost figure itself is unknown either way — never an observed zero.
    assert!(queue_row(&projected, 42)["credits"].is_null());
}

#[test]
fn an_absent_rate_card_is_declared_on_its_own_and_never_costs_a_figure() {
    // The **Rate card** is provenance, not arithmetic: its prices are
    // denominated in the same **AI Credits** the harness already billed, so
    // nothing is derived from it and a Run without one still reports Cost in
    // full (ADR-0026). It is a separate declaration precisely so *no rate card*
    // cannot be mistaken for *no Cost*.
    let events = vec![
        serde_json::json!({
            "type": "wrapper.run.start",
            "insight_capabilities": {"cost": true, "rate_card": false},
            "rate_card": null
        }),
        serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
        serde_json::json!({"type": "wrapper.issue.activated", "iter": 1, "issue": 42}),
        serde_json::json!({
            "type": "usage.tokens", "iter": 1,
            "credits": 1.5, "premium_requests": 2.0
        }),
    ];
    let projected = reduce(&events, IssueRef::number(42));

    let header = &projected["dashboard"]["header"];
    assert_eq!(
        header["rate_card"]["availability"],
        serde_json::json!("unavailable")
    );
    assert_eq!(
        header["cost"]["availability"],
        serde_json::json!("available")
    );
    let row = queue_row(&projected, 42);
    assert_eq!(row["credits"], serde_json::json!(1.5));
    assert_eq!(row["premium_requests"], serde_json::json!(2.0));
}

#[test]
fn a_resolved_rate_card_and_an_undeclared_one_are_different_facts() {
    let with_card = reduce(
        &[serde_json::json!({
            "type": "wrapper.run.start",
            "insight_capabilities": {"cost": true, "rate_card": true},
            "rate_card": {"models": {}}
        })],
        IssueRef::number(42),
    );
    assert_eq!(
        with_card["dashboard"]["header"]["rate_card"]["availability"],
        serde_json::json!("available")
    );

    // A run-scoped capability is required of no producer, so silence is its own
    // answer: an Orchestrator that never declared the card has not refused it.
    let silent = reduce(
        &[serde_json::json!({
            "type": "wrapper.run.start",
            "insight_capabilities": {"cost": true}
        })],
        IssueRef::number(42),
    );
    assert_eq!(
        silent["dashboard"]["header"]["rate_card"]["availability"],
        serde_json::json!("not_declared")
    );
    // And a Run that has not yet seen a manifest at all has been told nothing
    // about Cost either — which is not the same as being told it is absent.
    let before_any_event = reduce(&[], IssueRef::number(42));
    assert_eq!(
        before_any_event["dashboard"]["header"]["cost"]["availability"],
        serde_json::json!("not_declared")
    );
}

#[test]
fn one_issue_the_harness_could_not_price_leaves_every_other_row_reported() {
    // The all-or-nothing latch is per row, never per Run. #335 asks it of a
    // model the **Rate card** does not list; ADR-0026 removed the card from the
    // arithmetic, and what survives is the same rule about the figure itself —
    // an issue whose bill never arrived renders unavailable *for that row
    // only*, so one unreportable issue cannot take down a **Summary** whose
    // other rows were billed in full.
    let events = vec![
        serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
        serde_json::json!({
            "type": "wrapper.iteration.end", "iter": 1, "outcome": "closed",
            "issues": [
                {
                    "issue": 42, "status": "closed",
                    "consumption": {
                        "model": "gpt-5.6-sol", "tokens_in": 100, "tokens_out": 50,
                        "credits": 1.5, "premium_requests": 2.0
                    }
                },
                {
                    "issue": 43, "status": "no-progress",
                    "consumption": {"model": "gpt-5.6-sol", "tokens_in": 10, "tokens_out": 5}
                }
            ]
        }),
    ];
    let projected = reduce(&events, IssueRef::number(42));

    let billed = queue_row(&projected, 42);
    assert_eq!(
        billed["credits"],
        serde_json::json!(1.5),
        "a row the harness billed keeps its figure, whatever its neighbour reported"
    );
    assert_eq!(billed["premium_requests"], serde_json::json!(2.0));

    let unbilled = queue_row(&projected, 43);
    assert!(
        unbilled["credits"].is_null(),
        "and the row nobody billed is unknown rather than free"
    );
    assert!(unbilled["premium_requests"].is_null());
    assert_eq!(
        unbilled["tokens_in"],
        serde_json::json!(10),
        "an unreported bill costs only the Cost figures: what *was* reported \
         for that row still reaches the operator"
    );
}

#[test]
fn a_membership_read_only_adds_queued_rows_to_the_queue() {
    let projected = reduce_jsonl(
        &[
            r#"{"type":"wrapper.iteration.start","iter":1}"#,
            r#"{"type":"wrapper.afk_ready.collected","iter":1,"issues":[42,43,44,45,47,48]}"#,
            r#"{"type":"wrapper.issue.activated","iter":1,"issue":42}"#,
            r#"{"type":"wrapper.iteration.end","iter":1,"issues":[{"issue":42,"status":"closed"},{"issue":43,"status":"advanced"},{"issue":44,"status":"no-progress"}]}"#,
            r#"{"type":"agent.output","lane_issue":47,"text":"working"}"#,
            r#"{"type":"usage.tokens","lane_issue":47,"input":8,"output":3,"credits":1.5,"premium_requests":2.0}"#,
            r#"{"type":"wrapper.afk_ready.collected","iter":2,"issues":[42,43,44,47,48]}"#,
            r#"{"type":"wrapper.pool.refreshed","issues":[42,43,44,45,46,47]}"#,
        ],
        IssueRef::number(47),
    );

    assert_eq!(queue_row(&projected, 42)["status"], "closed");
    assert_eq!(queue_row(&projected, 43)["status"], "advanced");
    assert_eq!(queue_row(&projected, 44)["status"], "no-progress");
    assert_eq!(queue_row(&projected, 45)["status"], "gone");
    assert_eq!(queue_row(&projected, 47)["status"], "active");
    assert_eq!(queue_row(&projected, 47)["tokens_in"], 8);
    assert_eq!(queue_row(&projected, 47)["tokens_out"], 3);
    assert_eq!(queue_row(&projected, 47)["credits"], 1.5);
    assert_eq!(queue_row(&projected, 47)["premium_requests"], 2.0);
    assert_eq!(log_texts(&projected), ["working"]);
    assert_eq!(
        queue_row(&projected, 48)["status"],
        "queued",
        "a Membership read never sweeps a queued row it does not list"
    );
    let queued = queue_row(&projected, 46);
    assert_eq!(queued["status"], "queued");
    assert!(queued["started_at"].is_null());
    assert_eq!(queued["active_seconds"], 0.0);
    assert_eq!(queued["iteration_count"], 0);
    assert!(queued["tokens_in"].is_null());
    assert!(queued["tokens_out"].is_null());
}

#[test]
fn run_end_refusals_neither_add_queue_rows_nor_sweep_existing_ones() {
    let projected = reduce_jsonl(
        &[
            r#"{"type":"wrapper.afk_ready.collected","issues":[42,43]}"#,
            r#"{"type":"wrapper.run.end","outcome":"all_skipped","refusals":[{"issue":99,"reason":"not_ready"}]}"#,
        ],
        IssueRef::number(42),
    );
    let rows = projected["dashboard"]["queue"]["rows"]
        .as_array()
        .expect("Queue rows are a list");
    assert_eq!(rows.len(), 2);
    assert_eq!(queue_row(&projected, 42)["status"], "queued");
    assert_eq!(queue_row(&projected, 43)["status"], "queued");
    assert!(rows.iter().all(|row| row["issue"] != 99));
    assert_eq!(projected["dashboard"]["header"]["status"], "all_skipped");
}

#[test]
fn a_membership_read_keeps_source_order_and_leaves_new_rows_unworked() {
    let projected = reduce_jsonl(
        &[r#"{"type":"wrapper.pool.refreshed","issues":[49,10,51]}"#],
        IssueRef::number(10),
    );

    let issues: Vec<Value> = projected["dashboard"]["queue"]["rows"]
        .as_array()
        .expect("rows is a list")
        .iter()
        .map(|row| row["issue"].clone())
        .collect();
    assert_eq!(
        issues,
        vec![
            serde_json::json!(49),
            serde_json::json!(10),
            serde_json::json!(51)
        ]
    );

    let queued = queue_row(&projected, 10);
    assert_eq!(queued["status"], "queued");
    assert!(queued["started_at"].is_null());
    assert_eq!(queued["active_seconds"], 0.0);
    assert_eq!(queued["iteration_count"], 0);
    assert!(queued["tokens_in"].is_null());
    assert!(queued["tokens_out"].is_null());
    assert!(queued["credits"].is_null());
    assert!(queued["premium_requests"].is_null());
    assert_eq!(
        projected["drill_in"]["iteration_breakdown"]["rows"],
        serde_json::json!([]),
        "a queued-only row has no contribution or Consumption"
    );
}

#[test]
fn a_membership_read_naming_one_unusable_ref_still_adds_the_rest() {
    let projected = reduce_jsonl(
        &[r#"{"type":"wrapper.pool.refreshed","issues":[61,null,63]}"#],
        IssueRef::number(61),
    );

    let issues: Vec<Value> = projected["dashboard"]["queue"]["rows"]
        .as_array()
        .expect("rows is a list")
        .iter()
        .map(|row| row["issue"].clone())
        .collect();
    assert_eq!(
        issues,
        vec![serde_json::json!(61), serde_json::json!(63)],
        "an incomplete Membership read is simply a smaller one (ADR-0042): the \
         ref it could not name costs only itself, never the rest of the read"
    );
    assert_eq!(queue_row(&projected, 61)["status"], "queued");
    assert_eq!(queue_row(&projected, 63)["status"], "queued");
}

#[test]
fn an_authoritative_pool_still_retires_a_row_only_a_membership_read_had_seen() {
    let swept = reduce_jsonl(
        &[
            r#"{"type":"wrapper.iteration.start","iter":1}"#,
            r#"{"type":"wrapper.pool.refreshed","issues":[70,71]}"#,
            r#"{"type":"wrapper.afk_ready.collected","iter":1,"issues":[70]}"#,
            r#"{"type":"wrapper.pool.refreshed","issues":[71]}"#,
        ],
        IssueRef::number(70),
    );

    assert_eq!(queue_row(&swept, 70)["status"], "queued");
    assert_eq!(
        queue_row(&swept, 71)["status"],
        "gone",
        "a row only a Membership read had seen still leaves the Run's view when \
         the authoritative Pool stops listing it: one authority, one sweep"
    );

    let revived = reduce_jsonl(
        &[
            r#"{"type":"wrapper.iteration.start","iter":1}"#,
            r#"{"type":"wrapper.pool.refreshed","issues":[70,71]}"#,
            r#"{"type":"wrapper.afk_ready.collected","iter":1,"issues":[70]}"#,
            r#"{"type":"wrapper.iteration.start","iter":2}"#,
            r#"{"type":"wrapper.afk_ready.collected","iter":2,"issues":[70,71]}"#,
        ],
        IssueRef::number(70),
    );

    assert_eq!(
        queue_row(&revived, 71)["status"],
        "queued",
        "and only the authoritative Pool brings it back"
    );
}

// --------------------------------------------------------------------------
// Pickup and skip records (#397)
// --------------------------------------------------------------------------

fn log_texts(projected: &Value) -> Vec<String> {
    projected["drill_in"]["log"]["lines"]
        .as_array()
        .expect("the drill-in Log is a list")
        .iter()
        .map(|line| line["text"].as_str().unwrap_or_default().to_string())
        .collect()
}

#[test]
fn a_pickup_binding_reaches_the_issue_it_bound() {
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "run_id": "r1",
            "iter": 1,
            "type": "wrapper.pickup.bound",
            "issue": 7,
            "reason": "order",
            "position": 1,
            "considered": 4
        })],
        IssueRef::number(7),
    );

    assert_eq!(
        log_texts(&projected),
        ["Pickup: bound #7 (order, position 1 of 4)"]
    );
}

#[test]
fn a_priority_binding_says_the_label_is_why() {
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "run_id": "r1",
            "iter": 1,
            "type": "wrapper.pickup.bound",
            "issue": 31,
            "reason": "priority",
            "position": 1,
            "considered": 9
        })],
        IssueRef::number(31),
    );

    assert_eq!(
        log_texts(&projected),
        ["Pickup: bound #31 (priority, position 1 of 9)"]
    );
}

#[test]
fn a_passed_over_issue_carries_the_reason_it_was_passed_over() {
    // The whole point of #397: being skipped used to leave no trace at all, so
    // an issue could be passed over indefinitely and the only evidence was
    // that it was still in the backlog.
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "run_id": "r1",
            "iter": 1,
            "type": "wrapper.pickup.skipped",
            "issue": 7,
            "reason": "routing refused: unsupported task-type label",
            "position": 1,
            "considered": 2
        })],
        IssueRef::number(7),
    );

    assert_eq!(
        log_texts(&projected),
        ["Pickup: skipped #7 at position 1 of 2 \
             (routing refused: unsupported task-type label)"]
    );
}

#[test]
fn an_awaiting_merge_skip_renders_distinctly_from_a_blocked_skip() {
    // #694: the Dashboard prints a skip's reason verbatim, so waiting on a
    // merge and waiting on a dependency cannot collapse into one line.
    let awaiting = "awaiting_pull_request_merge: bradcstevens/git-loopy#688";
    let blocked = "blocked_by_open_dependency: bradcstevens/git-loopy#679";
    let awaiting_view = reduce(
        &[serde_json::json!({
            "ts": "2026-09-26T16:00:01.000Z",
            "run_id": "r1",
            "iter": 1,
            "type": "wrapper.pickup.skipped",
            "issue": 679,
            "reason": awaiting,
            "position": 1,
            "considered": 2
        })],
        IssueRef::number(679),
    );
    let blocked_view = reduce(
        &[serde_json::json!({
            "ts": "2026-09-26T16:00:01.000Z",
            "run_id": "r1",
            "iter": 1,
            "type": "wrapper.pickup.skipped",
            "issue": 680,
            "reason": blocked,
            "position": 2,
            "considered": 2
        })],
        IssueRef::number(680),
    );

    let awaiting_lines = log_texts(&awaiting_view);
    let blocked_lines = log_texts(&blocked_view);
    assert_ne!(awaiting_lines, blocked_lines);
    assert_eq!(
        awaiting_lines,
        [format!(
            "Pickup: skipped #679 at position 1 of 2 ({awaiting})"
        )]
    );
    assert_eq!(
        blocked_lines,
        [format!(
            "Pickup: skipped #680 at position 2 of 2 ({blocked})"
        )]
    );
    assert!(
        !awaiting_lines[0].contains("blocked_by_open_dependency"),
        "an Awaiting-merge skip must not be shown as Blocked"
    );
    assert!(
        !blocked_lines[0].contains("awaiting_pull_request_merge"),
        "a Blocked skip must not be shown as Awaiting merge"
    );
}

#[test]
fn a_skip_lands_on_the_issue_it_passed_over_not_on_the_active_one() {
    // The record is attributable or it is worthless: a skip folded into
    // whichever issue happened to be Active would say a Run passed over the
    // issue it was working.
    let events = vec![
        serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z", "run_id": "r1", "iter": 1,
            "type": "wrapper.pickup.skipped", "issue": 7,
            "reason": "routing refused", "position": 1, "considered": 2
        }),
        serde_json::json!({
            "ts": "2026-05-16T00:00:02.000Z", "run_id": "r1", "iter": 1,
            "type": "wrapper.pickup.bound", "issue": 31,
            "reason": "order", "position": 2, "considered": 2
        }),
        serde_json::json!({
            "ts": "2026-05-16T00:00:03.000Z", "run_id": "r1", "iter": 1,
            "type": "wrapper.issue.activated", "issue": 31,
            "activated_at": "2026-05-16T00:00:03.000Z",
            "binding_source": "serial_pickup"
        }),
    ];

    let skipped = reduce(&events, IssueRef::number(7));
    assert_eq!(
        log_texts(&skipped),
        ["Pickup: skipped #7 at position 1 of 2 (routing refused)"]
    );

    let bound = reduce(&events, IssueRef::number(31));
    assert_eq!(
        log_texts(&bound),
        ["Pickup: bound #31 (order, position 2 of 2)"]
    );
}

#[test]
fn a_passed_over_issue_earns_a_queue_row_of_its_own() {
    // Visible in the Queue, not only in a Log: an issue the runner never took
    // is still an issue the Run considered, and an operator watching the
    // Dashboard has to be able to see it sitting there.
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z", "run_id": "r1", "iter": 1,
            "type": "wrapper.pickup.skipped", "issue": 7,
            "reason": "routing refused", "position": 1, "considered": 1
        })],
        IssueRef::number(7),
    );

    assert_eq!(queue_row(&projected, 7)["status"], "queued");
}

#[test]
fn a_pickup_record_naming_no_issue_is_unusable_telemetry_not_a_crash() {
    let projected = reduce(
        &[
            serde_json::json!({
                "ts": "2026-05-16T00:00:01.000Z", "run_id": "r1", "iter": 1,
                "type": "wrapper.pickup.bound", "reason": "order"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z", "run_id": "r1", "iter": 1,
                "type": "wrapper.pickup.skipped", "position": 1
            }),
        ],
        IssueRef::number(7),
    );

    assert!(log_texts(&projected).is_empty());
}

#[test]
fn a_pickup_record_missing_its_order_still_names_the_issue() {
    // A port that emits the binding without the order is degraded telemetry,
    // and degraded is not the same as absent: the issue and the reason are
    // still worth showing.
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z", "run_id": "r1", "iter": 1,
            "type": "wrapper.pickup.bound", "issue": 7, "reason": "order"
        })],
        IssueRef::number(7),
    );

    assert_eq!(log_texts(&projected), ["Pickup: bound #7 (order)"]);
}

#[test]
fn a_routed_pickup_projects_its_context_tier() {
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "run_id": "r1",
            "iter": 1,
            "type": "wrapper.pickup.bound",
            "issue": 7,
            "reason": "order",
            "model": "gpt-5-mini",
            "effort": "medium",
            "context_tier": "long_context",
            "routing_source": "routed",
            "lifecycle_position": "fresh"
        })],
        IssueRef::number(7),
    );

    assert_eq!(
        projected["dashboard"]["queue"]["rows"][0]["route"],
        serde_json::json!({
            "model": "gpt-5-mini",
            "effort": "medium",
            "context_tier": "long_context",
            "source": "routed",
            "lifecycle_position": "fresh"
        })
    );
    assert_eq!(
        queue_row(&projected, 7)["route"]
            .as_object()
            .expect("route fields")
            .keys()
            .map(String::as_str)
            .collect::<Vec<_>>(),
        [
            "model",
            "effort",
            "source",
            "context_tier",
            "lifecycle_position"
        ]
    );
}

#[test]
fn a_same_configuration_dynamic_retry_preserves_each_contributions_position() {
    let mut events = Vec::new();
    for (iteration, position, outcome) in [(1, "fresh", "no-progress"), (2, "retrying", "closed")] {
        events.extend([
            serde_json::json!({
                "type": "wrapper.iteration.start", "iter": iteration
            }),
            serde_json::json!({
                "type": "wrapper.pickup.bound", "iter": iteration, "issue": 42,
                "reason": "order", "model": "gpt-5-mini", "effort": "medium",
                "context_tier": "long_context", "routing_source": "dynamic",
                "lifecycle_position": position
            }),
            serde_json::json!({
                "type": "wrapper.issue.activated", "iter": iteration, "issue": 42
            }),
            serde_json::json!({
                "type": "wrapper.iteration.end", "iter": iteration,
                "outcome": outcome, "duration_seconds": 1.0,
                "issues": [{"issue": 42, "status": outcome}]
            }),
        ]);
    }

    let projected = reduce(&events, IssueRef::number(42));
    let rows = projected["drill_in"]["iteration_breakdown"]["rows"]
        .as_array()
        .expect("contribution rows");
    assert_eq!(rows.len(), 2);
    for (row, position) in rows.iter().zip(["fresh", "retrying"]) {
        assert_eq!(
            row["route"],
            serde_json::json!({
                "model": "gpt-5-mini", "effort": "medium",
                "context_tier": "long_context", "source": "dynamic",
                "lifecycle_position": position
            })
        );
    }
    assert_eq!(queue_row(&projected, 42)["route"], rows[1]["route"]);
}

#[test]
fn a_legacy_pickup_projects_no_unobserved_lifecycle_position_or_tier() {
    let projected = reduce_jsonl(
        &[
            r#"{"type":"wrapper.pickup.bound","iter":1,"issue":42,"model":"gpt-5-mini","effort":"medium","routing_source":"routed"}"#,
        ],
        IssueRef::number(42),
    );

    assert_eq!(
        queue_row(&projected, 42)["route"],
        serde_json::json!({
            "model": "gpt-5-mini", "effort": "medium", "source": "routed"
        })
    );
}

#[test]
fn a_route_delivery_projects_separately_from_the_route() {
    let projected = reduce(
        &[
            serde_json::json!({
                "ts": "2026-05-16T00:00:01.000Z",
                "run_id": "r1",
                "iter": 1,
                "type": "wrapper.pickup.bound",
                "issue": 7,
                "reason": "order",
                "model": "gpt-5-mini",
                "effort": "medium",
                "routing_source": "routed"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z",
                "run_id": "r1",
                "type": "wrapper.routing.delivery",
                "issue": 7,
                "identity": "route-7-v1",
                "label": "route:gpt-5-mini@medium",
                "status": "pending"
            }),
        ],
        IssueRef::number(7),
    );

    assert_eq!(
        queue_row(&projected, 7)["route"],
        serde_json::json!({
            "model": "gpt-5-mini",
            "effort": "medium",
            "source": "routed"
        })
    );
    assert_eq!(
        queue_row(&projected, 7)["delivery"],
        serde_json::json!({
            "status": "pending",
            "identity": "route-7-v1",
            "label": "route:gpt-5-mini@medium"
        })
    );
    assert_eq!(
        projected["drill_in"]["detail_header"]["delivery"],
        serde_json::json!({
            "status": "pending",
            "identity": "route-7-v1",
            "label": "route:gpt-5-mini@medium"
        })
    );
    assert_eq!(
        log_texts(&projected),
        [
            "Pickup: bound #7 (order)",
            "Route delivery: pending (route:gpt-5-mini@medium)"
        ]
    );
}

#[test]
fn a_revalidated_route_reads_differently_from_a_fresh_assessment() {
    // #565 AC8. The Pickup line says which pair a Lane runs on; it cannot say
    // whether a Route selector was paid for it. Reuse, a first assessment and
    // a reassessment of a route that stopped validating are three different
    // bills, so the Lane log has to tell them apart -- and each phrase is read
    // off the canonical record rather than worked out from Dashboard state.
    let projected = reduce(
        &[
            serde_json::json!({
                "ts": "2026-05-16T00:00:01.000Z",
                "run_id": "r1",
                "iter": 1,
                "type": "wrapper.routing.resolved",
                "issue": 7,
                "proposal_id": "decision-2",
                "routing_reuse": "revalidated",
                "reused_proposal_id": "decision-1",
                "reused_validated_at": "2026-05-15T00:00:00.000Z",
                "superseded_proposal_id": null
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z",
                "run_id": "r1",
                "iter": 1,
                "type": "wrapper.pickup.bound",
                "issue": 7,
                "reason": "order",
                "model": "gpt-5-mini",
                "effort": "medium",
                "routing_source": "dynamic"
            }),
        ],
        IssueRef::number(7),
    );

    assert_eq!(
        log_texts(&projected),
        [
            "Route revalidated: reused decision-1, no new assessment; decided: 2026-05-15T00:00:00+00:00",
            "Pickup: bound #7 (order)"
        ]
    );
    // Provenance is not a second route authority: the pair still comes from
    // the Pickup that bound it.
    assert_eq!(
        queue_row(&projected, 7)["route"],
        serde_json::json!({
            "model": "gpt-5-mini",
            "effort": "medium",
            "source": "dynamic"
        })
    );
}

#[test]
fn a_reassessment_names_the_recorded_route_that_stopped_validating() {
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "run_id": "r1",
            "iter": 1,
            "type": "wrapper.routing.resolved",
            "issue": 7,
            "proposal_id": "decision-2",
            "routing_reuse": "elected",
            "reused_proposal_id": null,
            "superseded_proposal_id": "decision-1"
        })],
        IssueRef::number(7),
    );

    assert_eq!(
        log_texts(&projected),
        ["Route assessed: decision-1 no longer validates"]
    );
}

#[test]
fn a_routing_record_written_before_reuse_existed_still_replays() {
    // Historical compatibility: a Run log from before #565 carries no
    // `routing_reuse` at all. Saying nothing is the only honest reading --
    // inventing "assessed" would report a fact that record does not carry.
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "run_id": "r1",
            "iter": 1,
            "type": "wrapper.routing.resolved",
            "issue": 7,
            "proposal_id": "decision-1",
            "model": "gpt-5-mini",
            "effort": "medium"
        })],
        IssueRef::number(7),
    );

    assert_eq!(log_texts(&projected), Vec::<String>::new());
}

#[test]
fn a_prepared_route_is_a_proposal_and_never_a_binding() {
    // #566 AC4. Preparation has to be visible without being mistaken for a
    // decision, a Lease or evidence the Pool is empty. The Lane log says
    // "proposed" and the Queue row's `route` stays absent until an actual
    // Pickup binds one -- a proposal that populated it would show an issue as
    // routed that no session has been opened for.
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "run_id": "r1",
            "iter": null,
            "type": "wrapper.routing.prepared",
            "issue": 7,
            "state": "proposed",
            "proposal_id": "proposal-1",
            "model": "gpt-5-mini",
            "effort": "medium",
            "context_tier": "default",
            "summary": "best verified match",
            "prepared_at": "2026-05-15T23:59:00.000Z",
            "selector_model": "gpt-5.6-terra",
            "selector_effort": "high",
            "selector_context_tier": "long_context",
            "evidence_source": "benchmark-index",
            "source_model_identity": "claude-opus-5@2026-05",
            "evidence_retrieved_at": "2026-05-16T00:00:00.000Z",
            "capabilities_retrieved_at": "2026-05-16T00:00:00.500Z",
            "measurement_at": "2026-05-15T00:00:00.000Z",
            "benchmark_version": "swe-bench-verified-2",
            "conditions": "repository coding",
            "routing_overshot": true,
            "valid_until": "2026-05-16T00:05:01.000Z"
        })],
        IssueRef::number(7),
    );

    assert_eq!(
        log_texts(&projected),
        [
            "Route proposed: gpt-5-mini@medium (not bound); proposal: proposal-1; rationale: best verified match; prepared: 2026-05-15T23:59:00+00:00; valid until: 2026-05-16T00:05:01+00:00; evidence source: benchmark-index; source model: claude-opus-5@2026-05; evidence retrieved: 2026-05-16T00:00:00+00:00; capabilities retrieved: 2026-05-16T00:00:00.500000+00:00; measured: 2026-05-15T00:00:00+00:00; benchmark: swe-bench-verified-2; conditions: repository coding; selector: gpt-5.6-terra@high/long_context; overshot"
        ]
    );
    assert_eq!(queue_row(&projected, 7)["route"], serde_json::Value::Null);
    let fixture: Value =
        serde_json::from_str(include_str!("../../conformance/dashboard-insights.json"))
            .expect("shared Dashboard contract decodes");
    let contract = &fixture["semantic_contract"];
    let required = contract["preparation_projection"]["required_fields"]
        .as_array()
        .expect("required preparation fields");
    let optional = contract["optional_projection_fields"]["preparation"]
        .as_array()
        .expect("optional preparation fields");
    let preparation = &queue_row(&projected, 7)["preparation"];
    for field in keys(preparation) {
        let declared = Value::String(field);
        assert!(required.contains(&declared) || optional.contains(&declared));
    }
    for field in required {
        assert!(preparation
            .get(field.as_str().expect("field name"))
            .is_some());
    }
    assert_eq!(
        queue_row(&projected, 7)["preparation"],
        serde_json::json!({
            "state": "proposed",
            "model": "gpt-5-mini",
            "effort": "medium",
            "context_tier": "default",
            "summary": "best verified match",
            "proposal_id": "proposal-1",
            "prepared_at": "2026-05-15T23:59:00+00:00",
            "selector_model": "gpt-5.6-terra",
            "selector_effort": "high",
            "selector_context_tier": "long_context",
            "evidence_source": "benchmark-index",
            "source_model_identity": "claude-opus-5@2026-05",
            "evidence_retrieved_at": "2026-05-16T00:00:00+00:00",
            "capabilities_retrieved_at": "2026-05-16T00:00:00.500000+00:00",
            "measurement_at": "2026-05-15T00:00:00+00:00",
            "benchmark_version": "swe-bench-verified-2",
            "conditions": "repository coding",
            "routing_overshot": true,
            "valid_until": "2026-05-16T00:05:01+00:00"
        })
    );
}

#[test]
fn a_candidate_not_prepared_says_which_of_the_three_reasons_it_was() {
    // "No proposal" has three causes and an operator is owed which: their own
    // Static route made the selector unnecessary, an earlier decision
    // revalidates for free, or routing could not propose at all. Only the last
    // is worth acting on, so collapsing them into silence would hide it.
    let projected = reduce(
        &[
            serde_json::json!({
                "ts": "2026-05-16T00:00:01.000Z",
                "run_id": "r1",
                "iter": null,
                "type": "wrapper.routing.prepared",
                "issue": 7,
                "state": "static"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z",
                "run_id": "r1",
                "iter": null,
                "type": "wrapper.routing.prepared",
                "issue": 7,
                "state": "reusable"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:03.000Z",
                "run_id": "r1",
                "iter": null,
                "type": "wrapper.routing.prepared",
                "issue": 7,
                "state": "unavailable",
                "detail": "preparation cancelled; Pickup must validate its own route",
                "routing_overshot": true
            }),
        ],
        IssueRef::number(7),
    );

    assert_eq!(
        log_texts(&projected),
        [
            "Route preparation: static route applies, no selector call",
            "Route preparation: an earlier decision is available for Pickup revalidation",
            "Route not prepared: preparation cancelled; Pickup must validate its own route; available for Pickup revalidation; overshot"
        ]
    );
}

#[test]
fn a_prepared_route_leaves_an_unpicked_issue_queued() {
    // AC4's other half: a proposal is not evidence the issue was taken. An
    // issue this Run only prepared is still waiting, exactly as it was before
    // preparation existed.
    let projected = reduce(
        &[
            serde_json::json!({
                "ts": "2026-05-16T00:00:01.000Z",
                "run_id": "r1",
                "iter": 1,
                "type": "wrapper.afk_ready.collected",
                "issues": [7, 8]
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z",
                "run_id": "r1",
                "iter": null,
                "type": "wrapper.routing.prepared",
                "issue": 8,
                "state": "proposed",
                "proposal_id": "proposal-1",
                "model": "gpt-5-mini",
                "effort": "medium"
            }),
        ],
        IssueRef::number(8),
    );

    assert_eq!(queue_row(&projected, 8)["status"], "queued");
}

#[test]
fn a_pickup_clears_its_superseded_preparation_without_rewriting_history() {
    let projected = reduce(
        &[
            serde_json::json!({
                "ts": "2026-05-16T00:00:01.000Z",
                "run_id": "r1",
                "iter": 1,
                "type": "wrapper.afk_ready.collected",
                "issues": [7]
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z",
                "run_id": "r1",
                "iter": null,
                "type": "wrapper.routing.prepared",
                "issue": 7,
                "state": "proposed",
                "model": "gpt-5-mini",
                "effort": "medium"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:03.000Z",
                "run_id": "r1",
                "iter": 1,
                "type": "wrapper.pickup.bound",
                "issue": 7,
                "model": "claude-opus-5",
                "effort": "high",
                "routing_source": "routed"
            }),
        ],
        IssueRef::number(7),
    );

    assert_eq!(
        queue_row(&projected, 7)["preparation"],
        serde_json::Value::Null
    );
    assert_eq!(
        queue_row(&projected, 7)["route"],
        serde_json::json!({
            "model": "claude-opus-5",
            "effort": "high",
            "source": "routed"
        })
    );
    assert_eq!(
        log_texts(&projected),
        [
            "Route proposed: gpt-5-mini@medium (not bound)",
            "Pickup: bound #7"
        ]
    );
}

#[test]
fn a_prepared_record_without_a_state_says_nothing() {
    // A Runner that predates this state, or a torn line. Inventing a phrase
    // would report a fact the record does not carry.
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "run_id": "r1",
            "iter": null,
            "type": "wrapper.routing.prepared",
            "issue": 7
        })],
        IssueRef::number(7),
    );

    assert_eq!(log_texts(&projected), Vec::<String>::new());
}

#[test]
fn a_sparse_historical_preparation_keeps_only_its_recorded_fields() {
    let projected = reduce(
        &[serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "run_id": "r1",
            "iter": null,
            "type": "wrapper.routing.prepared",
            "issue": 7,
            "state": "proposed",
            "model": "gpt-5-mini"
        })],
        IssueRef::number(7),
    );

    assert_eq!(
        queue_row(&projected, 7)["preparation"],
        serde_json::json!({"state": "proposed", "model": "gpt-5-mini"})
    );
    assert_eq!(
        log_texts(&projected),
        ["Route proposed: gpt-5-mini@default (not bound)"]
    );
}

#[test]
fn a_new_route_clears_the_previous_delivery_state() {
    let projected = reduce(
        &[
            serde_json::json!({
                "ts": "2026-05-16T00:00:01.000Z",
                "run_id": "r1",
                "iter": 1,
                "type": "wrapper.pickup.bound",
                "issue": 7,
                "reason": "order",
                "model": "gpt-5-mini",
                "effort": "medium",
                "routing_source": "routed"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z",
                "run_id": "r1",
                "type": "wrapper.routing.delivery",
                "issue": 7,
                "identity": "route-7-v1",
                "label": "route:gpt-5-mini@medium",
                "status": "published"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:03.000Z",
                "run_id": "r1",
                "iter": 2,
                "type": "wrapper.pickup.bound",
                "issue": 7,
                "reason": "priority",
                "model": "gpt-5.6-sol",
                "effort": "high",
                "routing_source": "escalated"
            }),
        ],
        IssueRef::number(7),
    );

    assert_eq!(
        queue_row(&projected, 7)["route"],
        serde_json::json!({
            "model": "gpt-5.6-sol",
            "effort": "high",
            "source": "escalated"
        })
    );
    assert_eq!(queue_row(&projected, 7)["delivery"], Value::Null);
}

#[test]
fn a_malformed_delivery_event_never_corrupts_the_route() {
    let projected = reduce(
        &[
            serde_json::json!({
                "ts": "2026-05-16T00:00:01.000Z",
                "run_id": "r1",
                "iter": 1,
                "type": "wrapper.pickup.bound",
                "issue": 7,
                "reason": "order",
                "model": "gpt-5-mini",
                "effort": "medium",
                "routing_source": "routed"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z",
                "run_id": "r1",
                "type": "wrapper.routing.delivery",
                "issue": 7,
                "identity": "route-7-v1",
                "label": ["bad"],
                "status": "mystery"
            }),
        ],
        IssueRef::number(7),
    );

    assert_eq!(
        queue_row(&projected, 7)["route"],
        serde_json::json!({
            "model": "gpt-5-mini",
            "effort": "medium",
            "source": "routed"
        })
    );
    assert_eq!(queue_row(&projected, 7)["delivery"], Value::Null);
    assert_eq!(log_texts(&projected), ["Pickup: bound #7 (order)"]);
}

#[test]
fn a_parallel_capable_orchestrator_running_serially_declares_no_posture() {
    // The Header's `parallel` posture answers *what is this Run doing*, not
    // *what could this Orchestrator do* (ADR-0063), so a Run-start manifest
    // that declares Parallel mode leaves the posture undeclared on its own: a
    // Wave trace from a Parallel-capable Runner never filled a second Lane,
    // and a Header that announced one would be describing the product rather
    // than the Run.
    let capable_but_serial = reduce(
        &[
            serde_json::json!({
                "type": "wrapper.run.start",
                "parallel_capabilities": {"parallel_mode": true}
            }),
            serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
        ],
        IssueRef::number(42),
    );
    assert_eq!(
        capable_but_serial["dashboard"]["header"]["parallel"]["availability"],
        serde_json::json!("not_declared")
    );

    // ...and an Orchestrator that declares it cannot fill a second Lane reads
    // the same way, rather than as a third state: there is no posture either
    // way, and `unavailable` would put a fact in the Header that no Lane, cap
    // or pressure stands behind.
    let incapable = reduce(
        &[serde_json::json!({
            "type": "wrapper.run.start",
            "parallel_capabilities": {"parallel_mode": false}
        })],
        IssueRef::number(42),
    );
    assert_eq!(
        incapable["dashboard"]["header"]["parallel"]["availability"],
        serde_json::json!("not_declared")
    );

    // One posture Event is what declares it, and it carries the Lane ceilings
    // the manifest never could.
    let running_parallel = reduce(
        &[
            serde_json::json!({
                "type": "wrapper.run.start",
                "parallel_capabilities": {"parallel_mode": true}
            }),
            serde_json::json!({
                "type": "wrapper.concurrency.changed",
                "configured_lane_limit": 3,
                "effective_lane_limit": 2,
                "pressure": "integration_backlog"
            }),
        ],
        IssueRef::number(42),
    );
    let posture = &running_parallel["dashboard"]["header"]["parallel"];
    assert_eq!(posture["availability"], serde_json::json!("available"));
    assert_eq!(posture["configured_lane_limit"], serde_json::json!(3));
    assert_eq!(posture["effective_lane_limit"], serde_json::json!(2));
}

#[test]
fn rolling_finalization_keeps_the_canonical_issue_bill_and_skill_observations() {
    for credits in [serde_json::json!(1.25), Value::Null] {
        let projected = reduce(
            &[
                serde_json::json!({
                    "type": "wrapper.contribution.start", "iter": null,
                    "contribution_id": "c-billed", "issue": 42, "lane_id": "lane-1"
                }),
                serde_json::json!({
                    "type": "wrapper.contribution.end", "iter": null,
                    "contribution_id": "c-billed", "issue": 42, "lane_id": "lane-1",
                    "reason": "published", "published": true,
                    "summary": {
                        "tokens_in": 100, "tokens_out": 20, "cost_usd": 999,
                        "closure_outcome": "closed", "tool_count": 3,
                        "skill_call_count": 1, "skills_consulted": ["tdd"]
                    },
                    "issues": [{
                        "issue": 42, "consumption": {
                            "tokens_in": 100, "tokens_out": 20, "credits": credits,
                            "premium_requests": 0.25, "cache_read": 40, "cache_write": 10
                        }
                    }]
                }),
            ],
            IssueRef::number(42),
        );
        assert_eq!(queue_row(&projected, 42)["credits"], credits);
        let detail = &projected["drill_in"]["iteration_breakdown"]["rows"][0];
        assert_eq!(detail["credits"], credits);
        assert_eq!(detail["premium_requests"], serde_json::json!(0.25));
        assert_eq!(detail["consumption"]["cache_read"], serde_json::json!(40));
        assert_eq!(detail["consumption"]["cache_write"], serde_json::json!(10));
        let summary = &projected["dashboard"]["summary"]["rows"][0];
        assert_eq!(summary["credits"], credits);
        assert_eq!(summary["premium_requests"], serde_json::json!(0.25));
        assert_eq!(summary["tool_count"], serde_json::json!(3));
        assert_eq!(summary["skill_call_count"], serde_json::json!(1));
        assert_eq!(summary["skills_consulted"], serde_json::json!(["tdd"]));
    }
}

fn queue_issues(projected: &Value) -> Vec<Value> {
    projected["dashboard"]["queue"]["rows"]
        .as_array()
        .expect("rows is a list")
        .iter()
        .map(|row| row["issue"].clone())
        .collect()
}

#[test]
fn a_whole_identity_with_a_null_iteration_key_is_recognised_as_a_contribution() {
    let projected = reduce(
        &[
            serde_json::json!({
                "ts": "2026-05-16T00:00:03.000Z", "run_id": "r1", "iter": null,
                "type": "wrapper.contribution.start",
                "contribution_id": "c-0001", "issue": 42, "lane_id": "lane-1"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:18.000Z", "run_id": "r1", "iter": null,
                "type": "wrapper.contribution.end",
                "contribution_id": "c-0001", "issue": 42, "lane_id": "lane-1",
                "reason": "published",
                "summary": {
                    "model": "claude-opus-4.8-max", "tokens_in": 1200, "tokens_out": 340,
                    "closure_outcome": "closed", "agent_seconds": 61.5,
                    "lifecycle_seconds": 94.25
                }
            }),
        ],
        IssueRef::number(42),
    );

    let row = &projected["drill_in"]["iteration_breakdown"]["rows"][0];
    assert_eq!(row["kind"], serde_json::json!("contribution"));
    assert_eq!(row["lane"], serde_json::json!("lane-1"));
    assert_eq!(row["outcome"], serde_json::json!("published"));
    assert_eq!(
        projected["dashboard"]["summary"]["rows"][0]["kind"],
        serde_json::json!("contribution")
    );
}

#[test]
fn an_issue_alone_is_not_a_contribution_and_never_reaches_the_rolling_path() {
    // An auto-close is a `contribution_identity.stamped_types` member, so an
    // issue-only one is exactly the serial record a decode keyed on `issue`
    // alone would misread as a Contribution and attribute a Lane of its own.
    let projected = reduce(
        &[
            serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z", "run_id": "r1", "iter": 1,
                "type": "wrapper.issue.activated", "issue": 42,
                "activated_at": "2026-05-16T00:00:02.000Z", "binding_source": "working_marker"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:04.000Z", "run_id": "r1", "iter": 1,
                "type": "wrapper.auto_close", "issue": 99,
                "closed_at": "2026-05-16T00:00:04.000Z"
            }),
        ],
        IssueRef::number(42),
    );

    assert_eq!(
        queue_issues(&projected),
        [serde_json::json!(42)],
        "an issue-only auto-close opens no Lane of its own"
    );
}

#[test]
fn a_stamped_type_naming_an_issue_alone_lands_on_the_active_issue() {
    // The shape only the triple can refuse: a `stamped_types` member that
    // states Run scope with `"iter": null` and names an issue, but carries
    // neither a `contribution_id` nor a Lane slot — the serial form
    // `rolling_stream_cases` really contains. The Iteration gate cannot
    // exclude it, so without the whole-triple rule this usage would open a
    // Lane for the issue it names instead of landing on the Active issue.
    let projected = reduce(
        &[
            serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z", "run_id": "r1", "iter": 1,
                "type": "wrapper.issue.activated", "issue": 42,
                "activated_at": "2026-05-16T00:00:02.000Z", "binding_source": "working_marker"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:05.000Z", "run_id": "r1", "iter": null,
                "type": "usage.tokens", "input": 100, "output": 50, "issue": 99
            }),
        ],
        IssueRef::number(42),
    );

    assert_eq!(
        queue_issues(&projected),
        [serde_json::json!(42)],
        "an issue alone opens no Lane of its own"
    );
    assert_eq!(
        queue_row(&projected, 42)["tokens_in"],
        serde_json::json!(100),
        "the usage stays on the serial arm's Active issue"
    );
}

#[test]
fn an_iteration_scoped_record_is_not_a_contribution_however_whole_its_triple() {
    // A Wave trace's records carry an Iteration number, so they stay on the
    // serial arm: this usage lands on the Active issue, not on the issue the
    // triple names.
    let projected = reduce(
        &[
            serde_json::json!({"type": "wrapper.iteration.start", "iter": 1}),
            serde_json::json!({
                "ts": "2026-05-16T00:00:02.000Z", "run_id": "r1", "iter": 1,
                "type": "wrapper.issue.activated", "issue": 42,
                "activated_at": "2026-05-16T00:00:02.000Z", "binding_source": "working_marker"
            }),
            serde_json::json!({
                "ts": "2026-05-16T00:00:05.000Z", "run_id": "r1", "iter": 1,
                "type": "usage.tokens", "input": 100, "output": 50,
                "contribution_id": "c-0001", "issue": 99, "lane_id": "lane-1"
            }),
        ],
        IssueRef::number(42),
    );

    assert_eq!(queue_issues(&projected), [serde_json::json!(42)]);
    assert_eq!(
        queue_row(&projected, 42)["tokens_in"],
        serde_json::json!(100)
    );
}

#[test]
fn a_zero_reservation_refill_turn_is_posture_until_the_next_posture_event() {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    let incomplete = Event::from_json(&serde_json::json!({
        "type": "wrapper.rolling.refill_turn",
        "issue": 42,
    }))
    .expect("an incomplete refill turn still decodes");
    assert!(
        matches!(incomplete.payload, EventPayload::Other),
        "a missing count is not a zero-reservation turn"
    );
    let negative = Event::from_json(&serde_json::json!({
        "type": "wrapper.rolling.refill_turn",
        "reservations": -1,
        "effective_lane_limit": 2,
    }))
    .expect("a negative count still decodes");
    assert!(matches!(negative.payload, EventPayload::Other));

    state.apply(
        &Event::from_json(&serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "type": "wrapper.rolling.refill_turn",
            "reservations": 0,
            "effective_lane_limit": 2,
        }))
        .expect("a zero-reservation turn decodes"),
    );
    let projected = view(
        &state,
        &context("2026-05-16T00:00:02Z", 0),
        IssueRef::number(42),
    );
    let parallel = &projected["dashboard"]["header"]["parallel"];
    assert_eq!(parallel["availability"], "available");
    assert_eq!(parallel["refill_turn"]["reservations"], 0);
    assert_eq!(parallel["refill_turn"]["effective_lane_limit"], 2);

    state.apply(
        &Event::from_json(&serde_json::json!({
            "ts": "2026-05-16T00:00:03.000Z",
            "type": "wrapper.concurrency.changed",
            "configured_lane_limit": 3,
            "effective_lane_limit": 2,
            "pressure": null,
        }))
        .expect("a later posture event decodes"),
    );
    let cleared = view(
        &state,
        &context("2026-05-16T00:00:04Z", 0),
        IssueRef::number(42),
    );
    assert!(cleared["dashboard"]["header"]["parallel"]["refill_turn"].is_null());
    assert_eq!(
        cleared["dashboard"]["header"]["parallel"]["availability"],
        "available"
    );
}

#[test]
fn a_serial_drain_whose_latch_instant_is_unobserved_has_no_elapsed_wait() {
    // The Python replay oracle always has a clock, so this branch of the
    // Serial drain (ADR-0074) is pinned here rather than in the shared fixture.
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    let apply = |state: &mut DashboardState, value: serde_json::Value| {
        state.apply(&Event::from_json(&value).expect("a drain Event decodes"));
    };
    apply(
        &mut state,
        serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "iter": null,
            "type": "wrapper.contribution.start",
            "contribution_id": "c-1", "issue": 42, "lane_id": "lane-1",
        }),
    );
    apply(
        &mut state,
        serde_json::json!({
            "type": "wrapper.serial.requested",
            "issue": 45, "serial_required": 1, "refill_stopped": true,
        }),
    );
    let latched = view(
        &state,
        &context("2026-05-16T00:00:05Z", 0),
        IssueRef::number(42),
    );
    let drain = &latched["dashboard"]["header"]["parallel"]["serial_drain"];
    assert!(drain["elapsed_seconds"].is_null(), "no instant, no wait");
    assert_eq!(drain["oldest_lane_age_seconds"], 4.0);
    assert_eq!(drain["cohort"]["setup"], 1);

    // A malformed refill turn is not a spent one, so it grants nothing.
    apply(
        &mut state,
        serde_json::json!({"type": "wrapper.rolling.refill_turn", "issue": 42}),
    );
    let still = view(
        &state,
        &context("2026-05-16T00:00:06Z", 0),
        IssueRef::number(42),
    );
    assert!(!still["dashboard"]["header"]["parallel"]["serial_drain"].is_null());

    apply(
        &mut state,
        serde_json::json!({"ts": "2026-05-16T00:00:07.000Z", "type": "wrapper.iteration.start", "iter": 1}),
    );
    let granted = view(
        &state,
        &context("2026-05-16T00:00:08Z", 0),
        IssueRef::number(42),
    );
    assert!(granted["dashboard"]["header"]["parallel"]["serial_drain"].is_null());
}

#[test]
fn a_serial_request_that_keeps_refilling_latches_no_drain() {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    state.apply(
        &Event::from_json(&serde_json::json!({
            "ts": "2026-05-16T00:00:01.000Z",
            "type": "wrapper.serial.requested",
            "issue": 45, "serial_required": 1, "refill_stopped": false,
        }))
        .expect("a serial request decodes"),
    );
    let projected = view(
        &state,
        &context("2026-05-16T00:00:02Z", 0),
        IssueRef::number(42),
    );
    assert!(projected["dashboard"]["header"]["parallel"]["serial_drain"].is_null());
}

#[test]
fn an_unmodelled_event_type_still_degrades_to_the_additive_fallback() {
    // Tightening the identity must not turn a record this core does not model
    // into a decode failure: an unreadable line is a diagnostic — a record
    // `Event::from_json` refuses outright — and an additive schema extension
    // is not. Every shape below is one the whole-identity rule *refuses* an
    // identity for, so the guard runs through the refusal itself: a refused
    // identity must leave the record decodable and additive, never unreadable.
    let opening = serde_json::json!({"type": "wrapper.iteration.start", "run_id": "r1", "iter": 1});
    let without = reduce(std::slice::from_ref(&opening), IssueRef::number(42));

    let issue_alone = serde_json::json!({
        "ts": "2026-05-16T00:00:06.000Z", "run_id": "r1", "iter": null,
        "type": "wrapper.rolling.unmodelled", "issue": 42
    });
    let mut empty_key = issue_alone.clone();
    empty_key["contribution_id"] = serde_json::json!("");
    empty_key["lane_id"] = serde_json::json!("lane-1");
    let mut absent_iteration = issue_alone.clone();
    absent_iteration
        .as_object_mut()
        .expect("object")
        .remove("iter");

    for refused in [issue_alone, empty_key, absent_iteration] {
        let decoded = Event::from_json(&refused).expect("an unmodelled type still decodes");
        assert!(matches!(decoded.payload, EventPayload::Other));
        assert!(
            decoded.contribution.is_none(),
            "the identity is refused: {refused}"
        );

        let with = reduce(&[opening.clone(), refused], IssueRef::number(42));

        assert_eq!(with, without, "an additive record changes no projection");
    }
}

#[test]
fn an_identity_key_present_but_empty_is_not_a_whole_identity() {
    // The reference Runner's producer refuses to emit an empty identity key,
    // listing it alongside a missing one, so a record carrying one is not a
    // Contribution any member of the family could have produced.
    for (key, empty) in [
        ("contribution_id", serde_json::json!("")),
        ("issue", serde_json::json!("")),
        ("lane_id", serde_json::json!("")),
    ] {
        let mut end = serde_json::json!({
            "ts": "2026-05-16T00:00:18.000Z", "run_id": "r1", "iter": null,
            "type": "wrapper.contribution.end",
            "contribution_id": "c-0001", "issue": 42, "lane_id": "lane-1",
            "reason": "published",
            "summary": {"closure_outcome": "closed", "lifecycle_seconds": 94.25}
        });
        end[key] = empty;
        let projected = reduce(&[end], IssueRef::number(42));

        assert_eq!(
            projected["dashboard"]["summary"]["rows"],
            serde_json::json!([]),
            "an empty {key} names no contribution"
        );
    }
}

#[test]
fn an_iteration_key_absent_or_unreadable_keeps_a_record_off_the_rolling_path() {
    // A contribution states its scope: the envelope is on every line and a
    // contribution-scoped record's `iter` MUST be `null`, so a missing key is
    // a malformed record rather than an implied Run scope. Reading the
    // absence as a contribution would be exactly the inference the contract
    // forbids.
    let whole_but_for_iter = serde_json::json!({
        "ts": "2026-05-16T00:00:18.000Z", "run_id": "r1",
        "type": "wrapper.contribution.end",
        "contribution_id": "c-0001", "issue": 42, "lane_id": "lane-1",
        "reason": "published",
        "summary": {"closure_outcome": "closed", "lifecycle_seconds": 94.25}
    });
    let absent = whole_but_for_iter.clone();
    let mut unreadable = whole_but_for_iter;
    unreadable["iter"] = serde_json::json!("1");

    for record in [absent, unreadable] {
        let projected = reduce(&[record], IssueRef::number(42));

        assert_eq!(
            projected["dashboard"]["summary"]["rows"],
            serde_json::json!([])
        );
    }
}

#[test]
fn the_header_carries_the_wind_down_cause_stage_and_in_flight_count() {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    let ctx = context("2026-05-16T00:00:01.000Z", 0);

    // Silence is `not_declared`, and it is not a Stop: a Run that never spoke
    // about winding down must not be rendered as one that did and cleared.
    let quiet = view(&state, &ctx, IssueRef::number(42));
    assert_eq!(
        quiet["dashboard"]["header"]["wind_down"],
        serde_json::json!({
            "availability": "not_declared",
            "cause": null,
            "stage": null,
            "draining": null,
        })
    );

    state.apply(
        &Event::from_jsonl_line(
            r#"{"type":"wrapper.stop.requested","cause":"operator_stop","stage":"drain","draining":2,"run_id":"run-1"}"#,
        )
        .expect("drain decodes"),
    );
    let draining = view(&state, &ctx, IssueRef::number(42));
    assert_eq!(draining["dashboard"]["header"]["status"], "draining");
    assert_eq!(
        draining["dashboard"]["header"]["wind_down"],
        serde_json::json!({
            "availability": "available",
            "cause": "operator_stop",
            "stage": "drain",
            "draining": 2,
        })
    );
}

#[test]
fn a_lifted_drain_is_an_observed_wind_down_with_nothing_latched() {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    let ctx = context("2026-05-16T00:00:01.000Z", 0);
    for raw in [
        r#"{"type":"wrapper.stop.requested","cause":"strike_limit","stage":"drain","draining":1,"run_id":"run-1"}"#,
        r#"{"type":"wrapper.stop.lifted","cause":"strike_limit","draining":0,"run_id":"run-1"}"#,
    ] {
        state.apply(&Event::from_jsonl_line(raw).expect("wind-down event decodes"));
    }
    let lifted = view(&state, &ctx, IssueRef::number(42));
    // The Run is healthy again, and the Header says so twice: a `status` back
    // to running, and a declaration that stays `available` because this trace
    // has spoken about winding down — which a legacy trace never has.
    assert_eq!(lifted["dashboard"]["header"]["status"], "running");
    assert_eq!(
        lifted["dashboard"]["header"]["wind_down"],
        serde_json::json!({
            "availability": "available",
            "cause": null,
            "stage": null,
            "draining": null,
        })
    );
}

#[test]
fn sandbox_is_a_separate_header_fact_and_never_an_inferred_grade() {
    for sandbox in ["local", "off", "remote"] {
        let mut state = DashboardState::new(RunInputs::new("work", "high"));
        let ctx = context("2026-05-16T00:00:01.000Z", 0);
        state.apply(&Event::from_jsonl_line(
            r#"{"type":"wrapper.run.start","execution_host":{"placement":"local","isolation_grade":"workspace separation only"}}"#,
        ).unwrap());
        assert!(
            view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]
                .get("sandbox")
                .is_none()
        );
        state.apply(
            &Event::from_jsonl_line(&format!(
                r#"{{"type":"wrapper.sandbox.resolved","state":"{sandbox}"}}"#
            ))
            .unwrap(),
        );
        let projected = view(&state, &ctx, IssueRef::number(42));
        let header = &projected["dashboard"]["header"];
        assert_eq!(header["sandbox"], sandbox);
        assert_eq!(
            header["execution_host"]["isolation_grade"],
            "workspace separation only"
        );
    }
}

#[test]
fn the_header_carries_the_execution_host_and_its_isolation_grade() {
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    let ctx = context("2026-05-16T00:00:01.000Z", 0);

    // An absent declaration is an old trace's unknown, never an inferred local
    // placement (`event-schema.json`'s `execution_host.legacy_value`).
    let legacy = view(&state, &ctx, IssueRef::number(42));
    assert_eq!(
        legacy["dashboard"]["header"]["execution_host"],
        serde_json::json!({
            "placement": "unknown",
            "isolation_grade": "unknown",
            "capacity": null,
            "starting_lane_limit": null,
        })
    );

    state.apply(
        &Event::from_jsonl_line(
            r#"{"type":"wrapper.run.start","run_id":"run-1","execution_host":{"placement":"github-actions","isolation_grade":"machine boundary","capacity":20,"starting_lane_limit":4}}"#,
        )
        .expect("run start decodes"),
    );
    assert_eq!(
        view(&state, &ctx, IssueRef::number(42))["dashboard"]["header"]["execution_host"],
        serde_json::json!({
            "placement": "github-actions",
            "isolation_grade": "machine boundary",
            "capacity": 20,
            "starting_lane_limit": 4,
        })
    );
}

#[test]
fn the_lane_work_boundary_decodes_to_its_own_typed_payload() {
    let event = Event::from_jsonl_line(
        r#"{"type":"wrapper.contribution.work_finished","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":1}"#,
    )
    .expect("a Lane-work boundary decodes");
    match &event.payload {
        EventPayload::ContributionWorkFinished(finished) => {
            assert_eq!(finished.contribution_id.as_deref(), Some("c-0001"));
        }
        other => panic!("expected a typed Lane-work boundary, got {other:?}"),
    }
    assert!(event.contribution.is_some(), "it carries the whole triple");
}

#[test]
fn active_time_stops_at_the_lane_work_boundary_and_the_status_stays() {
    let stamp = |ts: &str, kind: &str, extra: &str| {
        format!(
            r#"{{"ts":"{ts}","type":"{kind}","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":1{extra}}}"#
        )
    };
    let lines = [
        r#"{"ts":"2026-05-16T00:00:00.000Z","type":"wrapper.run.start","run_id":"run-1","iter":null}"#
            .to_string(),
        stamp("2026-05-16T00:00:03.000Z", "wrapper.contribution.start", ""),
        stamp("2026-05-16T00:00:06.000Z", "wrapper.contribution.work_finished", ""),
        // Integration's own records for the same contribution: its Recovery
        // usage and the landing closure are not Lane work (ADR-0065).
        stamp(
            "2026-05-16T00:00:09.000Z",
            "usage.tokens",
            r#","input":10,"output":5"#,
        ),
        stamp(
            "2026-05-16T00:00:12.000Z",
            "wrapper.auto_close",
            r#","closed":true"#,
        ),
    ];
    let lines: Vec<&str> = lines.iter().map(String::as_str).collect();
    let projected = reduce_jsonl(&lines, IssueRef::number(42));
    let row = queue_row(&projected, 42);
    assert_eq!(row["active_seconds"], serde_json::json!(3.0));
    assert_eq!(
        row["status"],
        serde_json::json!("active"),
        "the Status waits for the Integration Statuses (#682)"
    );
    assert_eq!(
        projected["drill_in"]["detail_header"]["active_seconds"],
        serde_json::json!(3.0)
    );
}

#[test]
fn parking_and_admission_show_in_the_queue_with_phase_age() {
    let parked = Event::from_jsonl_line(
        r#"{"type":"wrapper.integration.parked","run_id":"run-1","iter":null,"contribution_id":"c-0003","issue":44,"lane_id":"lane-1"}"#,
    )
    .expect("parked decodes");
    assert!(
        matches!(parked.payload, EventPayload::IntegrationParked(_)),
        "parked is a typed payload, not the additive fallback"
    );
    let admitted = Event::from_jsonl_line(
        r#"{"type":"wrapper.integration.admitted","run_id":"run-1","iter":null,"contribution_id":"c-0002","issue":43,"lane_id":"lane-2"}"#,
    )
    .expect("admitted decodes");
    assert!(matches!(
        admitted.payload,
        EventPayload::IntegrationAdmitted(_)
    ));

    let stamp = |ts: &str, kind: &str, id: &str, issue: i64, lane: &str| {
        format!(
            r#"{{"ts":"{ts}","type":"{kind}","run_id":"run-1","iter":null,"contribution_id":"{id}","issue":{issue},"lane_id":"{lane}"}}"#
        )
    };
    let mut lines = vec![
        r#"{"ts":"2026-05-16T00:00:00.000Z","type":"wrapper.run.start","run_id":"run-1"}"#
            .to_string(),
        stamp(
            "2026-05-16T00:00:04.000Z",
            "wrapper.contribution.start",
            "c-0002",
            43,
            "lane-2",
        ),
        stamp(
            "2026-05-16T00:00:08.000Z",
            "wrapper.contribution.start",
            "c-0003",
            44,
            "lane-1",
        ),
        stamp(
            "2026-05-16T00:00:11.000Z",
            "wrapper.contribution.work_finished",
            "c-0002",
            43,
            "lane-2",
        ),
        stamp(
            "2026-05-16T00:00:12.000Z",
            "wrapper.integration.admitted",
            "c-0002",
            43,
            "lane-2",
        ),
        stamp(
            "2026-05-16T00:00:13.000Z",
            "wrapper.contribution.work_finished",
            "c-0003",
            44,
            "lane-1",
        ),
        stamp(
            "2026-05-16T00:00:14.000Z",
            "wrapper.integration.parked",
            "c-0003",
            44,
            "lane-1",
        ),
    ];
    let borrowed: Vec<&str> = lines.iter().map(String::as_str).collect();
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    for line in &borrowed {
        state.apply(&Event::from_jsonl_line(line).expect("decodes"));
    }
    let at_park = view(
        &state,
        &context("2026-05-16T00:00:18.000Z", 0),
        IssueRef::number(43),
    );
    let row_43 = queue_row(&at_park, 43);
    let row_44 = queue_row(&at_park, 44);
    assert_eq!(row_43["status"], serde_json::json!("admitted"));
    assert_eq!(row_43["phase_age_seconds"], serde_json::json!(6.0));
    assert_eq!(row_43["active_seconds"], serde_json::json!(7.0));
    assert_eq!(row_44["status"], serde_json::json!("parked"));
    assert_eq!(row_44["phase_age_seconds"], serde_json::json!(4.0));
    assert_eq!(row_44["active_seconds"], serde_json::json!(5.0));

    lines.push(stamp(
        "2026-05-16T00:00:19.000Z",
        "wrapper.integration.admitted",
        "c-0003",
        44,
        "lane-1",
    ));
    state.apply(&Event::from_jsonl_line(lines.last().expect("just pushed")).expect("decodes"));
    let at_admit = view(
        &state,
        &context("2026-05-16T00:00:19.000Z", 0),
        IssueRef::number(44),
    );
    assert_eq!(
        queue_row(&at_admit, 44)["status"],
        serde_json::json!("admitted")
    );
    assert_eq!(
        queue_row(&at_admit, 44)["phase_age_seconds"],
        serde_json::json!(0.0)
    );
    assert_eq!(
        queue_row(&at_admit, 43)["phase_age_seconds"],
        serde_json::json!(7.0)
    );

    state.apply(
        &Event::from_jsonl_line(
            r#"{"ts":"2026-05-16T00:00:30.000Z","type":"wrapper.contribution.end","run_id":"run-1","iter":null,"contribution_id":"c-0003","issue":44,"lane_id":"lane-1","outcome":"closed","reason":"published"}"#,
        )
        .expect("end decodes"),
    );
    let ended = view(
        &state,
        &context("2026-05-16T00:00:30.000Z", 0),
        IssueRef::number(44),
    );
    assert!(
        queue_row(&ended, 44).get("phase_age_seconds").is_none(),
        "phase age ends when the contribution does"
    );
}

#[test]
fn integrating_shows_phase_age_and_the_drill_in_shows_drift() {
    let started = Event::from_jsonl_line(
        r#"{"type":"wrapper.integration.started","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1"}"#,
    )
    .expect("started decodes");
    assert!(matches!(
        started.payload,
        EventPayload::IntegrationStarted(_)
    ));
    let observed = Event::from_jsonl_line(
        r#"{"type":"wrapper.integration.branch_observed","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1","base_publications_since_cut":0}"#,
    )
    .expect("branch_observed decodes");
    match &observed.payload {
        EventPayload::IntegrationBranchObserved(payload) => {
            assert_eq!(payload.base_publications_since_cut, Some(0));
        }
        other => panic!("branch_observed is a typed payload, got {other:?}"),
    }
    let unknown = Event::from_jsonl_line(
        r#"{"type":"wrapper.integration.branch_observed","run_id":"run-1","iter":null,"contribution_id":"c-0002","issue":43,"lane_id":"lane-2","base_publications_since_cut":null}"#,
    )
    .expect("null drift decodes");
    match &unknown.payload {
        EventPayload::IntegrationBranchObserved(payload) => {
            assert_eq!(payload.base_publications_since_cut, None);
        }
        other => panic!("null drift stays typed, got {other:?}"),
    }

    let lines = [
        r#"{"ts":"2026-05-16T00:00:00.000Z","type":"wrapper.run.start","run_id":"run-1"}"#,
        r#"{"ts":"2026-05-16T00:00:04.000Z","type":"wrapper.contribution.start","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1"}"#,
        r#"{"ts":"2026-05-16T00:00:08.000Z","type":"wrapper.contribution.work_finished","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1"}"#,
        r#"{"ts":"2026-05-16T00:00:09.000Z","type":"wrapper.integration.admitted","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1"}"#,
        r#"{"ts":"2026-05-16T00:00:09.000Z","type":"wrapper.integration.started","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1"}"#,
        r#"{"ts":"2026-05-16T00:00:10.000Z","type":"wrapper.integration.branch_observed","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1","base_publications_since_cut":0}"#,
    ];
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    for line in lines {
        state.apply(&Event::from_jsonl_line(line).expect("decodes"));
    }
    let integrating = view(
        &state,
        &context("2026-05-16T00:00:11.000Z", 0),
        IssueRef::number(42),
    );
    let row = queue_row(&integrating, 42);
    assert_eq!(row["status"], serde_json::json!("integrating"));
    assert_eq!(row["phase_age_seconds"], serde_json::json!(2.0));

    state.apply(
        &Event::from_jsonl_line(
            r#"{"ts":"2026-05-16T00:00:12.000Z","type":"wrapper.contribution.end","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1","outcome":"closed","reason":"published","summary":{"closure_outcome":"closed"}}"#,
        )
        .expect("end decodes"),
    );
    let ended = view(
        &state,
        &context("2026-05-16T00:00:12.000Z", 0),
        IssueRef::number(42),
    );
    assert!(queue_row(&ended, 42).get("phase_age_seconds").is_none());
    let contribution = &ended["drill_in"]["iteration_breakdown"]["rows"][0];
    assert_eq!(contribution["drift"], serde_json::json!(0));
    assert_eq!(contribution["contribution_id"], "c-0001");
}

#[test]
fn recovering_shows_phase_age_and_a_handoff_is_no_progress() {
    let started = Event::from_jsonl_line(
        r#"{"type":"wrapper.integration.recovery_started","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1","attempt":2,"max_attempts":3}"#,
    )
    .expect("recovery_started decodes");
    match &started.payload {
        EventPayload::IntegrationRecoveryStarted(payload) => {
            assert_eq!(payload.attempt, 2);
            assert_eq!(payload.max_attempts, 3);
        }
        other => panic!("recovery_started is a typed payload, got {other:?}"),
    }
    let partial = Event::from_jsonl_line(
        r#"{"type":"wrapper.integration.recovery_started","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1","attempt":1}"#,
    )
    .expect("a partial attempt still decodes");
    assert!(
        matches!(partial.payload, EventPayload::Other),
        "a missing max_attempts must not invent N/K"
    );

    let lines = [
        r#"{"ts":"2026-05-16T00:00:00.000Z","type":"wrapper.run.start","run_id":"run-1"}"#,
        r#"{"ts":"2026-05-16T00:00:01.000Z","type":"wrapper.afk_ready.collected","issues":[42,99]}"#,
        r#"{"ts":"2026-05-16T00:00:04.000Z","type":"wrapper.contribution.start","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1"}"#,
        r#"{"ts":"2026-05-16T00:00:08.000Z","type":"wrapper.contribution.work_finished","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1"}"#,
        r#"{"ts":"2026-05-16T00:00:09.000Z","type":"wrapper.integration.admitted","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1"}"#,
        r#"{"ts":"2026-05-16T00:00:09.000Z","type":"wrapper.integration.started","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1"}"#,
        r#"{"ts":"2026-05-16T00:00:10.000Z","type":"wrapper.integration.recovery_started","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1","attempt":1,"max_attempts":3}"#,
        r#"{"ts":"2026-05-16T00:00:12.000Z","type":"wrapper.integration.recovery_started","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1","attempt":2,"max_attempts":3}"#,
    ];
    let mut state = DashboardState::new(RunInputs::new("gpt-5.6-sol", "high"));
    for line in lines {
        state.apply(&Event::from_jsonl_line(line).expect("decodes"));
    }
    let recovering = view(
        &state,
        &context("2026-05-16T00:00:13.000Z", 0),
        IssueRef::number(42),
    );
    let row = queue_row(&recovering, 42);
    assert_eq!(row["status"], serde_json::json!("recovering"));
    assert_eq!(row["phase_age_seconds"], serde_json::json!(1.0));
    assert_eq!(
        queue_issues(&recovering)[..2],
        [serde_json::json!(42), serde_json::json!(99)],
        "recovering stays with the work in flight, ahead of queued"
    );
    let window = &recovering["dashboard"]["activity"]["windows"]
        .as_array()
        .expect("windows")
        .iter()
        .find(|window| window["kind"] == "integration")
        .expect("integration window");
    assert_eq!(
        window["recovery"],
        serde_json::json!({"attempt": 2, "max_attempts": 3})
    );
    let texts: Vec<_> = window["lines"]
        .as_array()
        .expect("lines")
        .iter()
        .map(|line| line["text"].as_str().unwrap())
        .collect();
    assert_eq!(
        texts,
        ["Recovery: attempt 1/3", "Recovery: attempt 2/3"],
        "each attempt takes the window; earlier attempts stay in the Log"
    );

    state.apply(
        &Event::from_jsonl_line(
            r#"{"ts":"2026-05-16T00:00:14.000Z","type":"agent.output","lane_issue":42,"text":"still red"}"#,
        )
        .expect("lane output decodes"),
    );
    let held = view(
        &state,
        &context("2026-05-16T00:00:14.000Z", 0),
        IssueRef::number(42),
    );
    assert_eq!(
        queue_row(&held, 42)["status"],
        serde_json::json!("recovering"),
        "a Recovery session's lane stamp must not reopen the row as active"
    );

    state.apply(
        &Event::from_jsonl_line(
            r#"{"ts":"2026-05-16T00:00:15.000Z","type":"wrapper.contribution.end","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1","published":false,"reason":"serial_fallback","summary":{"closure_outcome":"no_progress"},"issues":[{"issue":42,"status":"no-progress"}]}"#,
        )
        .expect("end decodes"),
    );
    let handed = view(
        &state,
        &context("2026-05-16T00:00:15.000Z", 0),
        IssueRef::number(42),
    );
    assert_eq!(
        queue_row(&handed, 42)["status"],
        serde_json::json!("no-progress")
    );
    assert!(queue_row(&handed, 42).get("phase_age_seconds").is_none());

    state.apply(
        &Event::from_jsonl_line(
            r#"{"ts":"2026-05-16T00:00:16.000Z","type":"agent.output","lane_issue":42,"text":"late"}"#,
        )
        .expect("late lane output decodes"),
    );
    let untouched = view(
        &state,
        &context("2026-05-16T00:00:16.000Z", 0),
        IssueRef::number(42),
    );
    assert_eq!(
        queue_row(&untouched, 42)["status"],
        serde_json::json!("no-progress"),
        "a lane touch does not reopen a handoff"
    );

    state.apply(
        &Event::from_jsonl_line(
            r#"{"ts":"2026-05-16T00:00:17.000Z","type":"wrapper.issue.activated","issue":42}"#,
        )
        .expect("serial activation decodes"),
    );
    let reopened = view(
        &state,
        &context("2026-05-16T00:00:17.000Z", 0),
        IssueRef::number(42),
    );
    assert_eq!(
        queue_row(&reopened, 42)["status"],
        serde_json::json!("active")
    );
}

#[test]
fn a_lane_issue_stamp_after_the_lane_work_boundary_does_not_restart_active_time() {
    // The production shape: a Lane or Recovery session stamps only
    // `lane_issue`, and the landing closure carries both that stamp and the
    // contribution triple (#681 review).
    let triple = r#""contribution_id":"c-0001","issue":42,"lane_id":1"#;
    let lines = [
        r#"{"ts":"2026-05-16T00:00:00.000Z","type":"wrapper.run.start","run_id":"run-1","iter":null}"#.to_string(),
        format!(r#"{{"ts":"2026-05-16T00:00:03.000Z","type":"wrapper.contribution.start","run_id":"run-1","iter":null,{triple}}}"#),
        r#"{"ts":"2026-05-16T00:00:05.000Z","type":"usage.tokens","run_id":"run-1","iter":null,"lane_issue":42,"input":1,"output":1}"#.to_string(),
        format!(r#"{{"ts":"2026-05-16T00:00:06.000Z","type":"wrapper.contribution.work_finished","run_id":"run-1","iter":null,{triple}}}"#),
        r#"{"ts":"2026-05-16T00:00:09.000Z","type":"usage.tokens","run_id":"run-1","iter":null,"lane_issue":42,"input":10,"output":5}"#.to_string(),
        format!(r#"{{"ts":"2026-05-16T00:00:12.000Z","type":"wrapper.auto_close","run_id":"run-1","iter":null,"lane_issue":42,"closed":true,{triple}}}"#),
    ];
    let lines: Vec<&str> = lines.iter().map(String::as_str).collect();
    let projected = reduce_jsonl(&lines, IssueRef::number(42));
    let row = queue_row(&projected, 42);
    assert_eq!(row["active_seconds"], serde_json::json!(3.0));
    assert_eq!(row["status"], serde_json::json!("active"));
    assert_eq!(
        projected["drill_in"]["detail_header"]["active_seconds"],
        serde_json::json!(3.0)
    );
}

fn parallel(projected: &Value) -> &Value {
    &projected["dashboard"]["header"]["parallel"]
}

/// The Integration part of the Header's `parallel` Declaration (ADR-0020, #683).
///
/// Absent until the Run admits or parks a contribution. A posture Event alone
/// does not invent an empty backlog.
#[test]
fn the_integration_backlog_is_absent_until_the_first_admission_or_park() {
    let projected = reduce_jsonl(
        &[
            r#"{"ts":"2026-05-16T00:00:00.000Z","type":"wrapper.run.start","run_id":"run-1"}"#,
            r#"{"ts":"2026-05-16T00:00:01.000Z","type":"wrapper.concurrency.changed","run_id":"run-1","iter":null,"configured_lane_limit":3,"effective_lane_limit":1,"pressure":"integration_backlog"}"#,
        ],
        IssueRef::number(42),
    );
    let header = parallel(&projected);
    assert_eq!(header["availability"], serde_json::json!("available"));
    assert_eq!(header["integration_observed"], serde_json::json!(false));
    assert!(header["integration_wip"].is_null());
    assert!(header["integration_high_water"].is_null());
    assert!(header["parked_count"].is_null());
}

/// WIP is admitted-and-not-ended, against the contract's high-water of two.
/// Parked is parked-and-not-yet-admitted. Ending a contribution leaves zero
/// observed, not absent.
#[test]
fn the_integration_backlog_counts_admitted_wip_and_parked_against_two() {
    let stamp = |ts: &str, kind: &str, id: &str, issue: i64| {
        format!(
            r#"{{"ts":"{ts}","type":"{kind}","run_id":"run-1","iter":null,"contribution_id":"{id}","issue":{issue},"lane_id":"lane-1"}}"#
        )
    };
    let mut lines = vec![
        r#"{"ts":"2026-05-16T00:00:00.000Z","type":"wrapper.run.start","run_id":"run-1"}"#
            .to_string(),
        r#"{"ts":"2026-05-16T00:00:01.000Z","type":"wrapper.concurrency.changed","run_id":"run-1","iter":null,"configured_lane_limit":3,"effective_lane_limit":1,"pressure":"integration_backlog"}"#
            .to_string(),
    ];
    let project = |lines: &[String]| {
        let borrowed: Vec<&str> = lines.iter().map(String::as_str).collect();
        parallel(&reduce_jsonl(&borrowed, IssueRef::number(42))).clone()
    };

    lines.push(stamp(
        "2026-05-16T00:00:02.000Z",
        "wrapper.integration.admitted",
        "c-0001",
        42,
    ));
    let admitted = project(&lines);
    assert_eq!(admitted["integration_observed"], serde_json::json!(true));
    assert_eq!(admitted["integration_wip"], serde_json::json!(1));
    assert_eq!(admitted["integration_high_water"], serde_json::json!(2));
    assert_eq!(admitted["parked_count"], serde_json::json!(0));

    lines.push(stamp(
        "2026-05-16T00:00:03.000Z",
        "wrapper.integration.parked",
        "c-0002",
        43,
    ));
    lines.push(stamp(
        "2026-05-16T00:00:04.000Z",
        "wrapper.integration.admitted",
        "c-0003",
        44,
    ));
    let full = project(&lines);
    assert_eq!(full["integration_wip"], serde_json::json!(2));
    assert_eq!(full["parked_count"], serde_json::json!(1));

    // Integrating and recovering stay in WIP: they were admitted and have not ended.
    lines.push(stamp(
        "2026-05-16T00:00:05.000Z",
        "wrapper.integration.started",
        "c-0001",
        42,
    ));
    lines.push(
        r#"{"ts":"2026-05-16T00:00:06.000Z","type":"wrapper.integration.recovery_started","run_id":"run-1","iter":null,"contribution_id":"c-0003","issue":44,"lane_id":"lane-1","attempt":1,"max_attempts":3}"#
            .to_string(),
    );
    let working = project(&lines);
    assert_eq!(working["integration_wip"], serde_json::json!(2));
    assert_eq!(working["parked_count"], serde_json::json!(1));

    // Admission moves a parked contribution into WIP and off the parked count.
    lines.push(stamp(
        "2026-05-16T00:00:07.000Z",
        "wrapper.integration.admitted",
        "c-0002",
        43,
    ));
    let drained = project(&lines);
    assert_eq!(drained["integration_wip"], serde_json::json!(3));
    assert_eq!(drained["parked_count"], serde_json::json!(0));

    lines.push(
        r#"{"ts":"2026-05-16T00:00:08.000Z","type":"wrapper.contribution.end","run_id":"run-1","iter":null,"contribution_id":"c-0001","issue":42,"lane_id":"lane-1","outcome":"closed","reason":"published"}"#
            .to_string(),
    );
    lines.push(
        r#"{"ts":"2026-05-16T00:00:09.000Z","type":"wrapper.contribution.end","run_id":"run-1","iter":null,"contribution_id":"c-0002","issue":43,"lane_id":"lane-1","outcome":"closed","reason":"published"}"#
            .to_string(),
    );
    lines.push(
        r#"{"ts":"2026-05-16T00:00:10.000Z","type":"wrapper.contribution.end","run_id":"run-1","iter":null,"contribution_id":"c-0003","issue":44,"lane_id":"lane-1","outcome":"closed","reason":"published"}"#
            .to_string(),
    );
    let empty = project(&lines);
    assert_eq!(empty["integration_observed"], serde_json::json!(true));
    assert_eq!(empty["integration_wip"], serde_json::json!(0));
    assert_eq!(empty["integration_high_water"], serde_json::json!(2));
    assert_eq!(empty["parked_count"], serde_json::json!(0));
}

#[test]
fn parking_after_admission_preserves_queue_and_drain_phase() {
    for (phase, status) in [
        ("wrapper.integration.admitted", "admitted"),
        ("wrapper.integration.started", "integrating"),
        ("wrapper.integration.recovery_started", "recovering"),
    ] {
        let lines = [
            r#"{"ts":"2026-05-16T00:00:00.000Z","type":"wrapper.run.start","run_id":"run-1"}"#.to_string(),
            r#"{"ts":"2026-05-16T00:00:01.000Z","type":"wrapper.serial.requested","run_id":"run-1","iter":null,"issue":45,"refill_stopped":true,"serial_required":1}"#.to_string(),
            r#"{"ts":"2026-05-16T00:00:02.000Z","type":"wrapper.integration.admitted","run_id":"run-1","iter":null,"issue":42,"contribution_id":"c-42","lane_id":"lane-1"}"#.to_string(),
            format!(r#"{{"ts":"2026-05-16T00:00:03.000Z","type":"{phase}","run_id":"run-1","iter":null,"issue":42,"contribution_id":"c-42","lane_id":"lane-1","attempt":1,"max_attempts":3}}"#),
            r#"{"ts":"2026-05-16T00:00:04.000Z","type":"wrapper.integration.parked","run_id":"run-1","iter":null,"issue":42,"contribution_id":"c-42","lane_id":"lane-1"}"#.to_string(),
        ];
        let borrowed: Vec<&str> = lines.iter().map(String::as_str).collect();
        let before = reduce_jsonl(&borrowed[..4], IssueRef::number(42));
        let after = reduce_jsonl(&borrowed, IssueRef::number(42));
        let row = &after["dashboard"]["queue"]["rows"][0];
        assert_eq!(row["status"], status);
        assert_eq!(
            row["phase_age_seconds"],
            before["dashboard"]["queue"]["rows"][0]["phase_age_seconds"]
        );
        let posture = parallel(&after);
        assert_eq!(posture["serial_drain"]["cohort"][status], 1);
        assert_eq!(posture["serial_drain"]["cohort"]["parked"], 0);
        assert_eq!(posture["parked_count"], 0);
    }
}

#[test]
fn a_run_start_carrying_the_host_yield_disclosure_still_reads() {
    // Contract 2.32 (#817): `host_yield` is an additive Run-start disclosure the
    // Dashboard does not consume, like `host_metering` before it. The proof that
    // matters is equivalence, not mere absence of a panic: a trace that discloses
    // its Host yield policy must reduce to exactly what the same trace without the
    // disclosure reduces to, so an additive contract field never costs a reader.
    let with_yield = r#"{"type":"wrapper.run.start","run_id":"r1","max_nmt_strikes":3,"host_yield":{"state":"utility","message":"This Run yields to your foreground work: it and every process it starts run under the macOS utility QoS clamp."}}"#;
    let without_yield = r#"{"type":"wrapper.run.start","run_id":"r1","max_nmt_strikes":3}"#;
    let charge = r#"{"type":"wrapper.strike","run_id":"r1","iter":1,"issue":7,"ending":"no_more_tasks","strikes":2,"max_strikes":3,"outcome":"warn"}"#;

    let header = |events: &[&str]| {
        reduce_jsonl(events, IssueRef::number(7))["dashboard"]["header"]["strikes"].clone()
    };

    assert_eq!(
        header(&[with_yield, charge]),
        header(&[without_yield, charge])
    );
    assert_eq!(
        header(&[with_yield, charge]),
        serde_json::json!({"current": 2, "limit": 3})
    );
}

// --------------------------------------------------------------------------
// Structured Agent Events reach the issue Log (#1043)
//
// The Python Runner records the Agent's own words as `assistant.message`,
// `assistant.reasoning` and `tool.call`, never `agent.output`. Expected lines
// are what the Python core's `LiveRunState` renders for the same Events.
// --------------------------------------------------------------------------

fn log_kinds_and_texts(projected: &Value) -> Vec<(String, String)> {
    projected["drill_in"]["log"]["lines"]
        .as_array()
        .expect("the drill-in Log is a list")
        .iter()
        .map(|line| {
            (
                line["kind"].as_str().unwrap_or_default().to_string(),
                line["text"].as_str().unwrap_or_default().to_string(),
            )
        })
        .collect()
}

fn owned(lines: &[(&str, &str)]) -> Vec<(String, String)> {
    lines
        .iter()
        .map(|(kind, text)| (kind.to_string(), text.to_string()))
        .collect()
}

#[test]
fn a_serial_iterations_agent_events_reach_the_active_issue_log() {
    let projected = reduce_jsonl(
        &[
            r#"{"ts":"2026-05-16T00:00:01.000Z","run_id":"r1","iter":1,"type":"wrapper.iteration.start"}"#,
            r#"{"ts":"2026-05-16T00:00:01.000Z","run_id":"r1","iter":1,"type":"wrapper.issue.activated","issue":42,"activated_at":"2026-05-16T00:00:01.000Z","binding_source":"pickup"}"#,
            r#"{"ts":"2026-05-16T00:00:02.000Z","run_id":"r1","iter":1,"type":"assistant.reasoning","content":""}"#,
            r#"{"ts":"2026-05-16T00:00:03.000Z","run_id":"r1","iter":1,"type":"assistant.reasoning","content":"Plan\nthen act"}"#,
            r#"{"ts":"2026-05-16T00:00:04.000Z","run_id":"r1","iter":1,"type":"tool.call","tool_name":"view","arguments":{"path":"src/app.rs","view_range":[1,50]}}"#,
            r#"{"ts":"2026-05-16T00:00:05.000Z","run_id":"r1","iter":1,"type":"assistant.message","content":"Done."}"#,
        ],
        IssueRef::number(42),
    );

    // An empty reasoning block opens no marker.
    assert_eq!(
        log_kinds_and_texts(&projected),
        owned(&[
            ("reasoning", "✻ Thinking:"),
            ("reasoning", "Plan"),
            ("reasoning", "then act"),
            ("event", "» view  path=src/app.rs view_range=[1, 50]"),
            ("message", "Done."),
        ])
    );
}

#[test]
fn contribution_stamped_agent_events_reach_the_issue_their_triple_names() {
    let projected = reduce_jsonl(
        &[
            r#"{"ts":"2026-05-16T00:00:01.000Z","run_id":"r1","iter":null,"type":"wrapper.contribution.start","contribution_id":"c-1","issue":42,"lane_id":"lane-1"}"#,
            r#"{"ts":"2026-05-16T00:00:02.000Z","run_id":"r1","iter":null,"type":"assistant.message","contribution_id":"c-1","issue":42,"lane_id":"lane-1","content":"Working on it"}"#,
            r#"{"ts":"2026-05-16T00:00:03.000Z","run_id":"r1","iter":null,"type":"tool.call","contribution_id":"c-1","issue":42,"lane_id":"lane-1","tool_name":"skill","arguments":{"skill":"tdd"}}"#,
        ],
        IssueRef::number(42),
    );

    assert_eq!(
        log_kinds_and_texts(&projected),
        owned(&[("message", "Working on it"), ("event", "◇ skill tdd")])
    );
}

#[test]
fn a_tool_lines_arguments_read_as_the_python_core_writes_them() {
    let projected = reduce_jsonl(
        &[
            r#"{"ts":"2026-05-16T00:00:01.000Z","run_id":"r1","iter":1,"type":"tool.call","lane_issue":7,"tool_name":"grep","arguments":{"-n":true,"head_limit":null,"paths":["src","tests"],"options":{"mode":"it's"},"command":"echo a\necho b"}}"#,
            r#"{"ts":"2026-05-16T00:00:02.000Z","run_id":"r1","iter":1,"type":"tool.call","lane_issue":7,"tool_name":"skill","arguments":{}}"#,
            r#"{"ts":"2026-05-16T00:00:03.000Z","run_id":"r1","iter":1,"type":"tool.call","lane_issue":7,"tool_name":"report_intent"}"#,
        ],
        IssueRef::number(7),
    );

    assert_eq!(
        log_texts(&projected),
        [
            r#"» grep  -n=True head_limit=None paths=['src', 'tests'] options={'mode': "it's"} command=echo a echo b"#,
            "◇ skill (unknown)",
            "» report_intent",
        ]
    );
}

#[test]
fn nested_tool_strings_follow_python_unicode_categories_in_every_attribution() {
    let fixture: Value =
        serde_json::from_str(include_str!("../../conformance/dashboard-insights.json")).unwrap();
    let case = &fixture["agent_log_parity"];
    let examples = [
        ("\u{0301}", "'\u{0301}'"),
        ("e\u{0301}", "'e\u{0301}'"),
        ("\u{05b0}", "'\u{05b0}'"),
        ("\u{093e}", "'\u{093e}'"),
        ("\u{20dd}", "'\u{20dd}'"),
        ("\u{034f}", "'\u{034f}'"),
        ("\u{fe0f}", "'\u{fe0f}'"),
        ("\u{e0100}", "'\u{e0100}'"),
        ("\u{115f}", "'\u{115f}'"),
        ("\u{3164}", "'\u{3164}'"),
        ("\u{ffa0}", "'\u{ffa0}'"),
        ("雪😀 ", "'雪😀 '"),
        ("it's", "\"it's\""),
        ("say \"hi\"", "'say \"hi\"'"),
        ("\\", "'\\\\'"),
        ("\n\r\t", "'\\n\\r\\t'"),
        ("\0\u{08}\u{1b}\u{7f}\u{85}", "'\\x00\\x08\\x1b\\x7f\\x85'"),
        ("\u{00a0}", "'\\xa0'"),
        ("\u{00ad}", "'\\xad'"),
        ("\u{061c}", "'\\u061c'"),
        ("\u{1680}", "'\\u1680'"),
        ("\u{200d}", "'\\u200d'"),
        ("\u{2028}", "'\\u2028'"),
        ("\u{2029}", "'\\u2029'"),
        ("\u{2060}", "'\\u2060'"),
        ("\u{3000}", "'\\u3000'"),
        ("\u{feff}", "'\\ufeff'"),
        ("\u{0378}", "'\\u0378'"),
        ("\u{e000}", "'\\ue000'"),
        ("\u{f0000}", "'\\U000f0000'"),
    ];
    for attribution in case["attributions"].as_array().unwrap() {
        for (text, repr) in examples {
            let mut events = attribution["setup"].as_array().unwrap().clone();
            let mut event = serde_json::json!({
                "type": "tool.call", "tool_name": "inspect",
                "arguments": {"value": {text: [text]}},
            });
            event
                .as_object_mut()
                .unwrap()
                .extend(attribution["stamp"].as_object().unwrap().clone());
            events.push(event);
            for event in &mut events {
                event["ts"] = serde_json::json!("2026-05-16T00:00:01.000Z");
                event["run_id"] = serde_json::json!("r1");
            }
            let projected = reduce(&events, IssueRef::from_value(&case["issue"]).unwrap());
            assert_eq!(
                log_kinds_and_texts(&projected),
                vec![(
                    "event".to_string(),
                    format!("» inspect  value={{{repr}: [{repr}]}}")
                )],
                "{} attribution, input {text:?}",
                attribution["id"]
            );
        }
    }
}

#[test]
fn all_agent_log_attributions_match_the_python_replay_oracle() {
    let fixture: Value =
        serde_json::from_str(include_str!("../../conformance/dashboard-insights.json"))
            .expect("the shared fixture is valid JSON");
    let case = &fixture["agent_log_parity"];
    let expected: Vec<_> = case["expected_lines"]
        .as_array()
        .unwrap()
        .iter()
        .map(|line| {
            (
                line["kind"].as_str().unwrap().to_string(),
                line["text"].as_str().unwrap().to_string(),
            )
        })
        .collect();
    for attribution in case["attributions"].as_array().unwrap() {
        let mut events = attribution["setup"].as_array().unwrap().clone();
        for event in case["events"].as_array().unwrap() {
            let mut event = event.clone();
            event
                .as_object_mut()
                .unwrap()
                .extend(attribution["stamp"].as_object().unwrap().clone());
            events.push(event);
        }
        for event in &mut events {
            event["ts"] = serde_json::json!("2026-05-16T00:00:01.000Z");
            event["run_id"] = serde_json::json!("r1");
        }
        let projected = reduce(&events, IssueRef::from_value(&case["issue"]).unwrap());
        assert_eq!(
            log_kinds_and_texts(&projected),
            expected,
            "{} attribution",
            attribution["id"]
        );
    }
}
