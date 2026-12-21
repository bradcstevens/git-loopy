> **Historical acceptance map (`bradcstevens/git-loopy-skills#199`).** Issue
> numbers below (`#199`, `#212`) refer to `bradcstevens/git-loopy-skills`. In the
> combined `bradcstevens/git-loopy` checkout, `bash scripts/validate-skills.sh`
> requires prepared runtime Python and Copilot CLI readers by default and runs
> `python3 -B scripts/test-model-acceptance.py` fail-closed.

# Model skills: offline acceptance for #199

The shared seam is the public helper command in a disposable target, with
recorded inputs at external boundaries. Assertions check exit status, reports,
private artifacts, exact file changes, actual configuration readers and session
request arguments. The ordinary and saved-decision paths use the same commands.
The suite does not use live accounts, network services, private research,
billable requests, dependency installation or deliberate host load.

## Reproduce

Use an existing, prepared git-loopy source checkout and an already-installed
runtime Python containing git-loopy and its SDK. The selected Copilot executable
must support the local `config subagents.agents` reader. These are explicit
read-only inputs, not permission to rebuild, download or change live settings.
The examples copy source and substitute recorded SDK/reviewer responses inside
disposable targets. The real CLI runs only local version/configuration commands;
the real runtime constructs session requests without connecting to a service.

From the skills repository root:

```sh
export MODEL_ROUTING_RUNTIME_SOURCE="<absolute-prepared-git-loopy-source>"
export MODEL_ROSTER_REAL_SOURCE="$MODEL_ROUTING_RUNTIME_SOURCE"
export MODEL_ROUTING_RUNTIME_PYTHON="<absolute-prepared-installed-runtime-python>"
export MODEL_ROUTING_COPILOT="<absolute-installed-copilot>"
export COPILOT_AUTO_UPDATE=false COPILOT_DISABLE_TELEMETRY=1
export UV_OFFLINE=1 npm_config_offline=true
export npm_config_registry=https://packagefeedproxy.microsoft.io/npm/
export UV_DEFAULT_INDEX=https://packagefeedproxy.microsoft.io/pypi/simple/
export PIP_INDEX_URL=https://packagefeedproxy.microsoft.io/pypi/simple/
mkdir -p .model-acceptance-scratch
export TMPDIR="$PWD/.model-acceptance-scratch"
python3 -B scripts/test-model-acceptance.py
scripts/validate-skills.sh
node scripts/build-readme.mjs --check
rmdir .model-acceptance-scratch
```

Keep the configured corporate feeds in isolated HOME/XDG environments too.
The suites create disposable targets under the repository root, not under
`skills/`, and clean them after each test. `TMPDIR` also confines scratch made
by the actual readers; it does not relocate explicitly placed fixture targets.
Do not put scratch under `skills/`, where it can change skill discovery.
These checks do not install packages or sync a lockfile. A missing dependency,
reader, checkout or executable is a blocker; prepare it separately through the
configured feeds rather than bypassing an index or changing pinned versions.

The acceptance command requires all four reader opt-ins before tests start,
fails if any example is skipped, validates that every mapped test exists, and
prints an individual result for each story. The normal repository loop can run
without reader opt-ins, but its optional-reader skips are **not** acceptance.
The full acceptance command also runs existing unit regression cases; those
cases are not substitutes for the command evidence mapped below.

For a focused diagnostic, run
`python3 -B scripts/test-model-acceptance.py --story 15` (repeat `--story` as
needed). `--list` prints the exact file/class/method evidence IDs without running
tests. A focused run is not acceptance of the other stories.

## Individual story map

The executable map is `STORIES` in
[`scripts/test-model-acceptance.py`](../../scripts/test-model-acceptance.py).
Each row below names its principal existing or added command example; the
executable map includes the complementary negative cases. Test names are in
`scripts/test-model-<suite>.py`.

| Story | Observable acceptance evidence |
| ---: | --- |
| 1 | `family.ModelFamilyCommands.test_discovery_exposes_only_the_three_public_operations`: catalog discovery returns exactly model-roster, model-scorecard and model-routing. Generated agents/indexes are additionally checked by the repository loops. |
| 2 | `routing-apply.RuntimeReplay.test_ordinary_runtime_scope_matches_saved_application_without_catalog_writes` and `test_ordinary_blind_runtime_scope_reconciles_every_profile_without_widening_writes`: the migrated runtime-only path keeps scope and review independent. The migration/cost table was delivered in `1b09912` (#212); see the instruction evidence below. |
| 3 | `family.ModelFamilyCommands.test_each_standalone_install_exposes_its_commands_without_starting_work`, `scorecard.BuildCommand.test_installed_build_previews_then_projects_only_into_the_target_checkout`, roster missing-source gates, and standalone routing research: no sibling installation is needed; unresolved prerequisites fail before work. |
| 4 | `roster.AuditCommand.test_isolated_clean_audit_uses_only_pinned_listing_and_changes_nothing`: installed-alone audit reports pinned capabilities and leaves source bytes unchanged. |
| 5 | `roster.AuditCommand.test_retained_rows_are_explained_without_claiming_entitlement` and roster repair/repeat: compatibility rows survive without becoming live account evidence. |
| 6 | `roster.AuditCommand.test_pin_change_is_not_mislabeled_as_backend_drift_and_mirrors_are_independent` and `test_failed_repair_verification_rolls_back_without_config_write`: fixture, effort/tier maps, CLI stamp and provenance agree before Config can change. |
| 7 | `roster.AuditCommand.test_one_config_scope_preserves_comments_policy_routes_and_explains_effective_override` plus ambiguous/unsupported-scope rejection: only requested values in one scope change. |
| 8 | `scorecard.InventoryCommand.test_separate_authenticated_harnesses_capture_once_and_ignore_inherited_override`, scorecard shared-capture reuse, roster shared-capture reuse and changed-account gates: distinct harness provenance survives reuse with one listing per harness. |
| 9 | `scorecard.BuildCommand.test_report_only_stages_outside_targets_and_matches_normal_refresh`: preview changes no managed target and its proposed picks match refresh. |
| 10 | `scorecard.BuildCommand.test_build_applies_fresh_picks_to_skills_and_agents` and `routing.RefreshCommand.test_refresh_joins_available_sources_to_the_inventory_without_a_browser`: optional spot checks use displayed metrics, conflicting variants stay out of scoring and recorded-input changes cannot forge verification. |
| 11 | `scorecard.BuildCommand.test_role_priorities_choose_quality_for_planning_and_speed_for_commands` and quality-floor rejection: the same inputs yield role-specific choices; fast inadequate candidates cannot win. |
| 12 | `scorecard.BuildCommand.test_inconclusive_evidence_keeps_only_a_qualifying_supported_incumbent`: missing/proxy evidence, incomparable conditions and near ties remain visible, and only eligible incumbents can survive uncertainty. |
| 13 | `scorecard.BuildCommand.test_context_fit_uses_observations_threshold_and_the_decided_model` and unmet-demand reporting: five-observation fallback, exact compaction threshold, unsupported long tiers and refitting use the same rule as projection. |
| 14 | `decisions.ManifestTests.test_cli_accepts_one_usable_evaluation_without_a_site_quota` and `test_cli_does_not_count_mirrors_or_uncited_summaries_as_corroboration`: one attributable experiment suffices; mirrors, summaries and uncited experiments do not manufacture independence. |
| 15 | `routing.RoutingCommand.test_shared_profile_intersects_both_harnesses_and_reports_unsatisfied_constraint` and per-harness effort tests; `routing-apply.RuntimeReplay.test_uncontrolled_and_advertised_none_stay_distinct_in_real_readback_and_catalog`: shared jobs intersect safely, command execution stays distinct, and `null` is not the advertised effort `"none"`. |
| 16 | `routing.RoutingCommand.test_standalone_research_without_reviewer_records_new_builtin_and_changes_nothing` and `routing-apply.RuntimeReplay.test_blind_retries_and_no_change_apply_do_not_purchase_another_review`: private reusable decisions preserve original evidence, and successful replay/retry buys no new review. |
| 17 | `routing-apply.ReplayGuards.test_expired_decision_cannot_refresh_itself_or_call_a_service`, changed-account rejection and bound-prerequisite revalidation: stale, changed and unsupported choices stop without writes, date refresh or new research. |
| 18 | `routing.RoutingCommand.test_runtime_only_intent_survives_divergent_harness_capabilities_without_review` and real-reader application/replay: ordinary research/application needs no reviewer account. |
| 19 | `routing.ReviewerSetupCommand.test_setup_installed_alone_saves_only_after_confirmed_sample_and_status_costs_nothing` and denied/cancelled consent: terminal-only credentials, private storage and explicit sample spending are separate from free readiness. |
| 20 | `routing.RoutingCommand.test_blind_single_profile_support_is_private_bound_and_requires_reconciliation` and late-profile preflight: recorded outbound bodies contain only randomized anonymous public task/results, never private findings or proposed identities; invalid later jobs cause zero requests. |
| 21 | `routing.RoutingCommand.test_blind_disagreement_abstention_and_insufficient_support_use_original_evidence`, changed-proposal and malformed/missing-review cases: every profile is reconciled against original evidence; failed or mismatched bundles cannot apply. |
| 22 | Ordinary runtime-only replay with and without blind mode verifies exact runtime targets and unchanged catalog bytes. `--blind` never widens scope. |
| 23 | `routing-apply.RuntimeReplay.test_full_scope_rechecks_actual_roles_observed_caps_and_last_agent_before_runtime_writes`, concurrent-reader rejection, partial-failure reporting and interrupted-replay recovery: all-target preflight precedes writes; rollback owns only this run's unchanged content. |
| 24 | `roster.AuditCommand.test_actual_source_reader_observes_repaired_roster_and_scope_override`, project-override rejection, distinct installed/source readers and common-long-context replay: persisted values, actual readers and session arguments agree or application stops. |
| 25 | `routing-apply.RuntimeReplay.test_full_scope_projects_current_caps_and_reproduces_without_private_decision` and `scorecard.BuildCommand.test_decision_is_reproducible_without_the_private_run`: a decision different from the last scorecard materializes public effective picks; ordinary comparison works without private files and repeat application changes nothing. |
| 26 | `routing-apply.RuntimeReplay.test_links_permissions_and_comments_survive_all_projections` and full-scope projection: unrelated settings, ignored skills, independent agents, hand-written instructions and modes survive exact managed-target changes. |
| 27 | Standalone command help, early blind-readiness gates and unfinished-review replay rejection exercise operation stopping points. Mode-specific instruction loading and explicit user invocation are documented in the three SKILL.md files delivered by `1b09912`; see below. |
| 28 | Every row runs offline at the shared seam. `family.ModelFamilyCommands.test_acceptance_requires_explicit_prepared_readers_instead_of_reporting_skips_as_passes` rejects absent opt-ins; bundled-copy drift detection and the strict runner prevent missing/retired dependencies or skipped examples from becoming passes. |

## Instruction evidence and limits

Stories 1, 2 and 27 also require instruction review, not a claim that a program
can prove a human understood or authorized an invocation. The three
`skills/model-{roster,scorecard,routing}/SKILL.md` files and the bundled
`references/modes.md` are the reviewed instruction evidence: explicit invocation,
no automatic chain, independent install, authority/cost migration table,
mode-local references, setup-only stop, research-only stop, and saved apply with
no repeat research/review. The generated persona and README checks verify their
consumers; command examples verify the corresponding write/spending boundaries.

Live account entitlement, browser operation against today's public site, service
availability, actual paid reviewer quality and human consent are not asserted
by offline recordings. None was used or needed for this acceptance. Current
real-world inputs must still be captured and independently judged before a
real application; fixture quality values are not model recommendations.
