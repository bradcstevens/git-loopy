# Apply a saved runtime-only run

`/model-routing apply <run>` replays `decision.json`; it does not decide again.
Resolve the exact source checkout, Copilot settings home, git-loopy global
configuration home, prepared SDK Python and relevant project before proceeding.
Never infer a sibling checkout, inspect a different user's settings, or change
the current session. Preserve corporate package-feed configuration. Install,
download, benchmark and review nothing.

The command supports POSIX hosts and the inspected Python git-loopy contracts:
Copilot's `settings.json`, the global `git-loopy/config.toml`, the source's
`RECOMMENDED_ROUTING` and `DEFAULT_CONTEXT_TIER`, and its bundled
`git-loopy/config.toml`. These are the only managed targets. Catalog files,
custom agents, main-session choices, project Config, measured routing and
escalation stay untouched.

## Revalidate and preview

Run the bundled command with the existing prepared SDK interpreter:

```bash
"<prepared-sdk-python>" "<skill-dir>/scripts/apply.py" "<private-run>" \
  --scope runtime-only --source "<git-loopy-source>" \
  --copilot-home "<copilot-settings-home>" --config-home "<xdg-config-home>" \
  --runtime-python "<prepared-sdk-python>" --project "<relevant-project>"
```

Omit `--project` only when application is explicitly independent of a project.
The command reads relevant overrides but never edits them. Conflicting
project/environment choices block all target writes; resolve the override or
research the intended effective state rather than silently suppressing it.
Per-run flags are not added by this command. A later invocation with flags can
still override git-loopy Config.

The original inventory, source, current-state and applicable actor evidence must
be within 24 hours. The shared guard checks the decision and any #207 frozen
review bundle. Full-scope research is not runtime-only authorization. An expired
or changed decision needs a new research run, not edited timestamps.

The command re-authenticates both existing harnesses and compares account,
CLI identity/version and capabilities. These are non-billable inventory calls,
not new research. It never writes their new timestamps into the decision.
Ordinary replay does not read reviewer settings. Requested blind review must
already be complete and bound to the unchanged proposal and response.

Source hashes must include the actual readers and bundled `git-loopy/config.toml`.
Include active profiles, relevant contracts and amended ADRs when researching.
For the retained **recommended Static recipe**, record a sourced `vendor` in
each `model_families` entry used by review, implementation and test. That recipe
still requires cross-vendor implementation/test review, excludes `gpt-5.6-sol`
from its review row and reserves `max` for escalation. These are source-recipe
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
equivalent-profile agreement and a no-change second comparison. The report
records both module paths and their recommended triples to distinguish edited
source from the installed runtime. Installed readers must consume the explicit
global choices too; application neither rebuilds nor installs git-loopy.
Independent unlabeled-run model/effort defaults
remain independent; do not copy the implementation pair onto their ceiling or
escalation policy. Fixed rubber-duck settings no longer adapt when the parent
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
