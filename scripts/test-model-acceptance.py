#!/usr/bin/env python3
"""Run #199's offline examples; missing prepared readers and skips are not passes."""

import argparse
import importlib.util
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SUITES = ("family", "scorecard", "roster", "decisions", "routing", "routing-apply")
STORIES = {
    1: ("family.ModelFamilyCommands.test_discovery_exposes_only_the_three_public_operations",),
    2: ("routing-apply.RuntimeReplay.test_ordinary_runtime_scope_matches_saved_application_without_catalog_writes",
        "routing-apply.RuntimeReplay.test_ordinary_blind_runtime_scope_reconciles_every_profile_without_widening_writes"),
    3: ("family.ModelFamilyCommands.test_each_standalone_install_exposes_its_commands_without_starting_work",
        "scorecard.BuildCommand.test_installed_build_previews_then_projects_only_into_the_target_checkout",
        "roster.AuditCommand.test_missing_source_and_environment_gate_before_capture",
        "routing.RoutingCommand.test_source_is_resolved_before_reading_research_and_existing_runs_are_not_overwritten"),
    4: ("roster.AuditCommand.test_isolated_clean_audit_uses_only_pinned_listing_and_changes_nothing",),
    5: ("roster.AuditCommand.test_retained_rows_are_explained_without_claiming_entitlement",
        "roster.AuditCommand.test_roster_only_plan_apply_and_repeat_preserve_unrelated_source_and_config"),
    6: ("roster.AuditCommand.test_pin_change_is_not_mislabeled_as_backend_drift_and_mirrors_are_independent",
        "roster.AuditCommand.test_failed_repair_verification_rolls_back_without_config_write"),
    7: ("roster.AuditCommand.test_one_config_scope_preserves_comments_policy_routes_and_explains_effective_override",
        "roster.AuditCommand.test_scope_and_unsupported_values_gate_without_any_source_or_config_write"),
    8: ("scorecard.InventoryCommand.test_separate_authenticated_harnesses_capture_once_and_ignore_inherited_override",
        "scorecard.InventoryCommand.test_reuse_gates_changed_or_stale_provenance_without_refresh_or_output_changes",
        "scorecard.BuildCommand.test_build_reuses_the_shared_run_capture_without_relisting_either_harness",
        "roster.AuditCommand.test_audit_reuses_the_run_capture_and_rechecks_account_without_listing_again"),
    9: ("scorecard.BuildCommand.test_report_only_stages_outside_targets_and_matches_normal_refresh",),
    10: ("scorecard.BuildCommand.test_build_applies_fresh_picks_to_skills_and_agents",
         "routing.RefreshCommand.test_refresh_joins_available_sources_to_the_inventory_without_a_browser",
         "routing.RefreshCommand.test_a_conflicting_sample_only_excludes_its_variant_from_the_preview",
         "scorecard.Capture.test_public_capture_uses_optional_browser_checks_and_isolates_conflicting_rows",
         "scorecard.Capture.test_capture_checks_the_rendered_time_columns_not_hidden_speed_or_first_token",
         "scorecard.BuildCommand.test_recorded_build_rechecks_browser_rows_instead_of_trusting_success_counts"),
    11: ("scorecard.BuildCommand.test_role_priorities_choose_quality_for_planning_and_speed_for_commands",
         "scorecard.BuildCommand.test_quality_floor_precedes_speed_and_no_qualifier_preserves_targets"),
    12: ("scorecard.BuildCommand.test_inconclusive_evidence_keeps_only_a_qualifying_supported_incumbent",
         "scorecard.BuildCommand.test_unmeasured_role_can_only_keep_an_allowed_supported_incumbent",
         "scorecard.BuildCommand.test_report_names_unmet_prompt_demand_without_claiming_a_larger_cap"),
    13: ("scorecard.BuildCommand.test_context_fit_uses_observations_threshold_and_the_decided_model",
         "scorecard.BuildCommand.test_report_names_unmet_prompt_demand_without_claiming_a_larger_cap"),
    14: ("decisions.ManifestTests.test_cli_accepts_one_usable_evaluation_without_a_site_quota",
         "decisions.ManifestTests.test_cli_does_not_count_mirrors_or_uncited_summaries_as_corroboration",
         "decisions.ManifestTests.test_cli_counts_cited_experiments_not_websites_or_experiments_per_candidate",
         "routing.RoutingCommand.test_incomplete_evidence_saves_private_blocked_findings_not_an_eligible_decision"),
    15: ("routing.RoutingCommand.test_shared_profile_intersects_both_harnesses_and_reports_unsatisfied_constraint",
         "routing.RoutingCommand.test_effort_control_is_per_harness_not_the_union_of_candidate_capabilities",
         "routing.RefreshCommand.test_conflicting_role_access_stops_before_discovery",
         "routing-apply.RuntimeReplay.test_profile_evidence_uses_the_pinned_pair_not_linked_skills_or_catalog_head",
         "routing-apply.RuntimeReplay.test_uncontrolled_and_advertised_none_stay_distinct_in_real_readback_and_catalog",
         "scorecard.BuildCommand.test_uncontrolled_effort_is_null_not_advertised_none_through_projection_and_repeat"),
    16: ("routing.RoutingCommand.test_standalone_research_without_reviewer_records_new_builtin_and_changes_nothing",
         "routing-apply.RuntimeReplay.test_blind_retries_and_no_change_apply_do_not_purchase_another_review"),
    17: ("routing-apply.ReplayGuards.test_expired_decision_cannot_refresh_itself_or_call_a_service",
         "routing-apply.RuntimeReplay.test_changed_account_refuses_without_writes_or_research",
         "routing-apply.RuntimeReplay.test_bound_prerequisites_changed_during_inventory_revalidation_cannot_be_applied"),
    18: ("routing.RoutingCommand.test_runtime_only_intent_survives_divergent_harness_capabilities_without_review",
         "routing-apply.RuntimeReplay.test_refresh_comparison_drives_shared_runtime_routes_and_skill_projection",
         "routing-apply.RuntimeReplay.test_project_is_source_previews_its_proposed_recipe_before_any_write",
         "routing-apply.RuntimeReplay.test_apply_real_readers_and_session_arguments_then_safe_replay"),
    19: ("routing.ReviewerSetupCommand.test_setup_installed_alone_saves_only_after_confirmed_sample_and_status_costs_nothing",
         "routing.ReviewerSetupCommand.test_noninteractive_denied_consent_and_cancellation_never_spend_or_replace"),
    20: ("routing.RoutingCommand.test_blind_single_profile_support_is_private_bound_and_requires_reconciliation",
         "routing.RoutingCommand.test_blind_preflights_late_profile_fields_before_any_request"),
    21: ("routing.RoutingCommand.test_blind_disagreement_abstention_and_insufficient_support_use_original_evidence",
         "routing.RoutingCommand.test_failed_or_changed_review_never_produces_an_eligible_decision",
         "routing.RoutingCommand.test_guard_rejects_missing_incomplete_malformed_and_changed_requested_review"),
    22: ("routing-apply.RuntimeReplay.test_ordinary_runtime_scope_matches_saved_application_without_catalog_writes",
         "routing-apply.RuntimeReplay.test_ordinary_blind_runtime_scope_reconciles_every_profile_without_widening_writes"),
    23: ("routing-apply.RuntimeReplay.test_full_scope_rechecks_actual_roles_observed_caps_and_last_agent_before_runtime_writes",
         "routing-apply.RuntimeReplay.test_concurrent_reader_edit_stops_replacement_and_restores_owned_targets",
         "routing-apply.RuntimeReplay.test_partial_failure_retains_newer_content_and_identifies_unapplied_targets",
         "routing-apply.RuntimeReplay.test_interrupted_replay_recovers_only_owned_changes_without_stale_lock"),
    24: ("roster.AuditCommand.test_actual_source_reader_observes_repaired_roster_and_scope_override",
         "routing-apply.RuntimeReplay.test_project_override_prevents_writes_to_every_target",
         "routing-apply.RuntimeReplay.test_installed_readers_consume_global_choices_while_source_defaults_remain_distinct",
         "routing-apply.RuntimeReplay.test_common_long_context_reaches_real_sessions_and_source_defaults_on_replay"),
    25: ("routing-apply.RuntimeReplay.test_full_scope_projects_current_caps_and_reproduces_without_private_decision",
         "scorecard.BuildCommand.test_decision_is_reproducible_without_the_private_run"),
    26: ("routing-apply.RuntimeReplay.test_links_permissions_and_comments_survive_all_projections",
         "routing-apply.RuntimeReplay.test_full_scope_projects_current_caps_and_reproduces_without_private_decision"),
    27: ("family.ModelFamilyCommands.test_each_standalone_install_exposes_its_commands_without_starting_work",
         "routing.RoutingCommand.test_requested_blind_review_checks_readiness_before_reading_research",
         "routing-apply.ReplayGuards.test_requested_unfinished_review_is_not_an_ordinary_replay"),
    28: ("family.ModelFamilyCommands.test_acceptance_requires_explicit_prepared_readers_instead_of_reporting_skips_as_passes",
         "family.ModelFamilyCommands.test_bundle_command_detects_and_repairs_only_generated_copy_drift"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--story", type=int, action="append", choices=range(1, 29),
                        help="Run the mapped command examples for one story (repeatable)")
    parser.add_argument("--list", action="store_true", help="List evidence IDs without running acceptance")
    args = parser.parse_args()
    if args.list:
        for number, cases in STORIES.items():
            print(f"{number}: " + ", ".join(cases))
        return 0
    for key in ("MODEL_ROUTING_RUNTIME_SOURCE", "MODEL_ROSTER_REAL_SOURCE",
                "MODEL_ROUTING_RUNTIME_PYTHON", "MODEL_ROUTING_COPILOT"):
        value = os.environ.get(key)
        if not value or not Path(value).exists():
            parser.error(f"{key} must name an explicitly selected prepared local reader; "
                         "see docs/model-skills-acceptance.md (no downloads or skipped passes)")
    os.environ.update(UV_OFFLINE="1", npm_config_offline="true",
                      COPILOT_AUTO_UPDATE="false", COPILOT_DISABLE_TELEMETRY="1")
    modules = {}
    for name in SUITES:
        spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/test-model-{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        modules[name] = module
    loader = unittest.TestLoader()
    selected = args.story or list(STORIES)
    evidence = {case for number in selected for case in STORIES[number]}
    mapped = loader.loadTestsFromNames(sorted(evidence))
    if loader.errors:
        parser.error("story evidence does not resolve:\n" + "\n".join(loader.errors))
    suite = mapped if args.story else unittest.TestSuite(
        loader.loadTestsFromModule(modules[name]) for name in SUITES)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped:
        print("INCOMPLETE: skipped examples cannot satisfy acceptance.", file=sys.stderr)
    failed = {test.id() for test, _ in result.failures + result.errors + result.skipped}
    for number in selected:
        status = "FAIL" if any(case in failed for case in STORIES[number]) else "PASS"
        print(f"Story {number}: {status}")
    return 0 if result.wasSuccessful() and not result.skipped else 1


if __name__ == "__main__":
    raise SystemExit(main())
