---
name: model-scorecard
description: Compare verified model evidence by role; preview skill sizing or refresh the scorecard, effective picks and matching agents without changing runtime settings.
model: claude-sonnet-5.5
effort: medium
context: 200K
disable-model-invocation: true
---

# Model scorecard

Run only when explicitly invoked. Installation and reading start nothing.
This skill bundles its required helpers and needs no sibling skill installed.
See [selection, migration and costs](references/modes.md).

## Mode and authority

- `report-only`: write proposals only in a private external directory. Leave
  tracked references, effective picks, headers, agents and runtime unchanged.
- No mode argument: refresh the verified scorecard and effective skill picks,
  then synchronize skill headers and matching generated agents in the
  explicitly authorized catalog checkout.

Both modes leave runtime settings, the active session and unrelated edits
unchanged. Neither requests paid review or runs benchmarks. Runtime picks are
recommendations, not enforced settings.

## Ordered actions

1. Resolve explicit absolute paths to the intended git-loopy source checkout
   and skills catalog; distinguish installed runtime from edited source.
   Standalone installs must pass `--skills-repo`. Follow the
   [operation guide](references/operations.md) for prerequisite paths and
   command options. Stop before capture if a required target is missing.
2. Read [current role constraints](references/roles.md) before ranking.
   Fresh and recorded runs use the same dated `role-constraints.json` contract.
   Identify the actual Copilot parent for reviewer diversity. Rank git-loopy's
   [run-wide default](references/roles.md#run-wide-default) separately.
3. For recorded inputs use `build.sh ... --run-dir`; do not capture again.
   For fresh inputs start with the [authenticated inventory](references/inventory.md).
   The build joins public results locally. Use [optional browser checks](references/browser-verification.md)
   only to investigate specific measurements. Preserve configured feeds;
   install or download no dependencies.
4. Run `"<skill-dir>/scripts/build.sh" [report-only]` with both checkout
   paths, the concrete main model and the external run/output directory.
   Inspect the comparison, including the default pair for each tier, uncertainty,
   gaps and proposed sizing.
5. Report role and skill choices, alternatives, constraints, estimates,
   changes and unapplied runtime recommendations. Do not commit targets.

## Completion and failure

Exit `0` requires supported choices for every role and agreement between
the structured facts and report. Report missing sources and unscored
incumbents without assigning them a score. Report-only leaves
managed bytes unchanged. Refresh additionally requires effective-picks
readback and a no-change second projection.

Stop on missing account or target evidence, stale inputs or unsupported choices.
Do not publish incomplete results, recapture silently, rewrite
dates, or treat a preview as application. Report completed and unapplied
targets after write failure; preserve unrelated and concurrent work.
