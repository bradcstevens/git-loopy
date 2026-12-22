# Apply a saved routing run

`/model-routing apply <run>` replays `decision.json`; it does not decide again.
Resolve the exact source checkout, Copilot settings home, git-loopy global
configuration home, prepared SDK Python and relevant project before proceeding.
For full scope, also resolve the exact authorized skills checkout.
Never infer a sibling checkout, inspect a different user's settings, or change
the current session. Preserve corporate package-feed configuration. Install,
download, benchmark and review nothing.

The command supports POSIX hosts and the inspected Python git-loopy contracts:
Copilot's `settings.json`, the global `git-loopy/config.toml`, the source's
`RECOMMENDED_ROUTING` and recipe tier, and its bundled `git-loopy/config.toml`.
Where the source declares `RECOMMENDED_CONTEXT_TIER`, both the writer and
reader use that field and preserve the engine's `DEFAULT_CONTEXT_TIER`.
On an older source with only `DEFAULT_CONTEXT_TIER`, a different recipe tier
gets its own `RECOMMENDED_CONTEXT_TIER` assignment instead of changing the
fallback. Runtime-only scope changes only those four targets.
Full scope also projects catalog skill headers, their matching managed agents
and `skills/model-scorecard/references/skill-headers.json`. Independent agents,
Copilot main-session choices, other projects, measured routing and escalation stay untouched.

For a v2 decision, preview `profiles.run_default` alongside the task routes.
Both `<xdg-config-home>/git-loopy/config.toml` and `<git-loopy-source>/git-loopy/config.toml`
receive that pair at the top-level `model` and `reasoning_effort` keys and
share `context_tier` with all seven routes. Read keys by scope, not line
number. A v1 replay preserves the existing top-level pair in each file.

## Revalidate and preview

Run the bundled command with the existing prepared SDK interpreter:

```bash
"<prepared-sdk-python>" "<skill-dir>/scripts/apply.py" "<private-run>" \
  --scope runtime-only --source "<git-loopy-source>" \
  --copilot-home "<copilot-settings-home>" --config-home "<xdg-config-home>" \
  --runtime-python "<prepared-sdk-python>" --project "<relevant-project>"
```

Omit `--project` only when application is explicitly independent of a project.
The command reads separate project overrides but never edits them. When
`--project` is `--source`, its `git-loopy/config.toml` is already an authorized
recipe target: preview reads that staged recipe with the existing measured
tier. Conflicting project/environment choices block all target writes; resolve the override or
research the intended effective state rather than silently suppressing it.
Per-run flags are not added by this command. A later invocation with flags can
still override git-loopy Config.

For full scope use `--scope full --skills-repo "<authorized-skills-catalog>"`
instead. The path must match the saved decision. Do not pass `--skills-repo`
to runtime-only application. Both scopes use the same transaction and readback.

The original inventory, source, current-state and applicable actor evidence must
be within 24 hours. The shared guard checks the decision and any #207 frozen
review bundle. Full-scope research is not runtime-only authorization (or vice versa). An expired
or changed decision needs a new research run, not edited timestamps.

The command re-authenticates both existing harnesses and compares account,
CLI identity/version and capabilities. These are non-billable inventory calls,
not new research. It never writes their new timestamps into the decision.
Ordinary replay does not read reviewer settings. Requested blind review must
already be complete and bound to the unchanged proposal and response.

Source hashes must include the actual readers and bundled `git-loopy/config.toml`.
Include active profiles, relevant contracts and amended ADRs when researching.
Record the current **recommended Static recipe** restrictions in
`runtime.static_recipe` using the [decision contract](decision.md). Cite the
current source-default reader and applicable amendments with matching source
hashes. Supply sourced `vendor` mappings for every role in `distinct_vendors`.
Research checks reserved efforts, excluded models and vendor separations before
any optional review spend; application uses the same guard, then rechecks actual
source bytes. Missing or stale evidence cannot silently disable these gates.
An amended contract must be inspected and recorded in a new run, not bypassed
with historical literals or edited decision timestamps. These are source-recipe
constraints, not blanket restrictions on the current read-only Reviewer or on
Dynamic routing. Application does not retune the Dynamic engine.

Where diversity applies, add `--actors "<current-actors.json>"`. This input maps
`parent` and/or `implementer` to the actual `model`, `family`, `source` and
`observed_at`, using the decision's actor format. Capture the current caller,
not a historical default. Changed identities require new research; this input
cannot amend the saved decision.

All task types must share one representable run-wide tier. The current routing
reader requires model/effort pairs with explicit effort; a null effort in a
git-loopy route is refused, not converted to `"none"`. Unsupported contexts,
empty shared intersections, unreadable inherited Copilot settings and changed
prerequisites stop before any target write.

Preview saves the complete private `apply-plan.json`. It stages the proposed
source/configuration in the run directory, invokes the actual Copilot settings
reader and both source and installed git-loopy configuration/precedence readers,
and substitutes only
external session creation. The real `IterationSession` must pass every proposed
model, effort and tier to that boundary. No live session starts.

Full scope checks the current catalog role map, saved bindings, every managed
skill and matching agent before any runtime or catalog write. It replaces stale
scorecard capability data with current installed-CLI observations and refits
each skill's working set through the same projection used by scorecard builds.
An unmapped skill, changed role, unsupported effort/cap, insufficient capacity
or invalid last agent blocks the whole plan. Ignored local skills, handwritten
agent content, independent chain carriers and the retired `to-tickets` persona
exception retain the shared writer's behavior.

The writer is bundled with the standalone skill; no sibling install is needed.
Only non-sensitive effective picks enter the catalog. Private sources, review
records, findings and checkout paths stay in the private run. Ordinary catalog
comparison reads the materialized picks without the private decision.

## Authorize, write and verify

Review the plan and authorize these exact targets. Repeat the command with
`--write`; do not widen its scope. It repeats preflight before replacement.

The private journal saves original bytes, modes, resolved targets, links and
the staged inode identity before each replacement.
Edits preserve unrelated settings and comments. Symlink targets are updated
without replacing the links. Hard-linked files and unfamiliar edit syntax are
refused rather than flattened. Rechecks detect concurrent target and reader
changes. An interrupted or failed write is recoverable only while content still
matches this run's own bytes and replacement identity. Matching proposed bytes
alone do not establish ownership of an unwritten target. Newer edits are retained.

Completion requires real persisted/effective readback, session arguments,
equivalent-profile agreement and a no-change second comparison. Full scope
also requires the ordinary catalog `--check` without private inputs and an
unchanged second projection. The report
records both module paths and their recommended triples to distinguish edited
source from the installed runtime. Installed readers must consume the explicit
global choices too; application neither rebuilds nor installs git-loopy.
For v2, verify the unlabeled session too: `effective.defaults` must match
the saved pair and tier at `global`, `recipe` and `project`, and
`effective.installed.defaults` at `global` and `project`. The built-in
no-Config pair and escalation rung stay independent.
Fixed rubber-duck settings no longer adapt when the parent
changes; research again after a parent-family change.

`application.json` records effective choices and limitations. On failure it
identifies restored, unapplied and concurrent-retained targets. Inspect a
reported partial state against the owner-only `apply-journal.json`; never
restore over a newer edit. To recover an interrupted run, repeat `--write` with
the same decision and targets. Do not delete the journal or an active lock.
A completed run can be replayed without writes despite its own source edits:
the journal proves ownership without changing original freshness.

Exit `0` reports `planned`, `applied` or `unchanged`; exit `2` gives a recovery
action. Keep the entire private bundle outside Git. Do not commit target
settings, restart jobs, publish evidence or automatically load another mode.
