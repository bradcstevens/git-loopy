# Choose a model operation

Exactly three public skills exist. Each is explicitly invoked and independently
installable. Reading or installing one starts nothing. There is no required
order and no fourth router. Shared deterministic helpers are bundled, not
runtime dependencies on sibling skill installations.

## Selection, authority and cost

| Invocation | Result and permitted changes | Paid requests |
| --- | --- | --- |
| `/model-roster audit` | Compare SDK-pinned capabilities, fixture, mirrors and provenance; no source or Config writes. | None |
| `/model-roster` | Repair roster, mirrors and provenance; change only requested Config values in one explicit project or global scope. Helper spelling: `audit.py repair`, preview first, then authorized `--apply`. | None |
| `/model-scorecard report-only` | External private comparison and proposed sizing; no managed target writes. | None |
| `/model-scorecard` | Refresh tracked scorecard, effective skill picks, skill headers and matching generated agents in the identified catalog; runtime settings remain advice. | None |
| `/model-routing refresh` | Repair the roster without Config edits, publish the scorecard and skill/agent picks, then apply runtime-only routing. Stop on failure and report all three stages. | None without `--blind`; one billable review request per distinct profile with it |
| `/model-routing research-only` | Private reusable decision and findings; no managed target writes. | None |
| `/model-routing research-only --blind` | Freeze independent proposal, review and reconcile; private artifacts only. | One billable review request per distinct profile |
| `/model-routing apply <run>` | Revalidate and apply saved authorized scope; no new ranking, research or review. | None |
| `/model-routing setup` | Terminal-only optional reviewer configuration/rotation; no ranking or target application. Free local readiness; credentials saved only after separately confirmed sample. | One synthetic setup sample only with explicit terminal confirmation |
| `/model-routing` | Research, decide and apply the authorized plan. `--blind` is never implicit. | None without `--blind`; one billable review request per distinct profile with it |

Ordinary routing defaults to **full** scope: Copilot built-ins, git-loopy runtime
settings and source defaults, plus authorized catalog picks/headers/agents.
`--runtime-only` narrows it to the runtime targets and leaves the catalog
untouched. Both scopes set git-loopy's run-wide `model` and `reasoning_effort`
in global and source checkout Config alongside the seven task routes.
Saved v1 decisions preserve the old pair. Scope and reviewer selection are independent; combine
`--runtime-only --blind` for either ordinary or research-only routing.
Saved application honors the decision's scope and never buys another review.

`refresh` is an explicit write request for all three stages, not the default.
Only its last stage is runtime-only, so routing cannot overwrite the scorecard's
catalog picks. Do not combine `refresh` with `--runtime-only` or another mode.
It uses the roster and scorecard commands in the authorized catalog checkout;
no other skill installation is required.

All managed-target writes require explicit target authorization and complete
preflight. Routing application and roster repair helpers preview until their
documented `--write`/`--apply` flag is given. The ordinary scorecard build writes
the catalog without an additional flag; use `report-only` to prevent it.
Research scope records intent, not write permission. Setup cannot
authorize later review. Paid benchmarking is not part of any operation.
Public API prices do not establish the user's Copilot charge.

No mode changes the active Copilot main session, restarts jobs, installs a rebuilt
runtime, commits targets, or publishes private evidence. Edited source is not
proof that the installed runtime changed. Preserve unrelated custom agents,
handwritten instructions, unrelated settings, separate project overrides and escalation policy.

## Migration

| Previous invocation | Replacement | Preserved boundary |
| --- | --- | --- |
| `/sync-model-roster` | `/model-roster`; use `audit` for comparison only | Roster repair and only requested Config in one explicit scope; no ranking or paid review |
| `/model-scorecard` | `/model-scorecard`; use `report-only` for preview | Catalog refresh, not enforced runtime settings |
| `/set-task-models` | `/model-routing`; retain `research-only` or `apply <run>` as appropriate | Full authorized runtime/catalog scope; review remains opt-in |
| `/model-fit` | `/model-routing --runtime-only --blind` for reviewed research/application; add `research-only` to stop before writes | Runtime-only scope plus independently requested review; no catalog writes |

Old standalone entries and managed personas are retired, not aliases.
Existing local reviewer settings at `git-loopy/model-fit/.env` and
`MODEL_FIT_*` keys remain supported by the bundled reviewer. Do not copy
credentials, private runs or old unpublished code into the catalog. Historical
reports and measurements retain their original identities and timestamps;
the migration does not recapture evidence or rename historical observations.

## Install one and identify its targets

Use exactly one of:

```sh
npx skills add bradcstevens/git-loopy --skill model-roster
npx skills add bradcstevens/git-loopy --skill model-scorecard
npx skills add bradcstevens/git-loopy --skill model-routing
```

Keep the machine's configured corporate package feed. These are installation
instructions, not permission to download dependencies during an operation.
For an offline installation, copy the complete chosen skill directory.
Each skill's `SKILL.md` identifies its bundled public command entry points.

Roster requires an explicitly identified git-loopy source checkout and prepared
SDK environment. Scorecard and routing also require an explicitly identified
skills catalog checkout (the combined `git-loopy` checkout by default) for its
current role policy; full writes require that
catalog's authorization. A standalone installed copy is not the target catalog.
Missing required checkouts stop with a recovery action before expensive work.

Shared authority: model-scorecard owns inventory, this table and the projection
writer; model-routing owns the decision guard, evidence, current-role guide and
reviewer. `scripts/sync-model-inventory.py --write` bundles required copies;
`--check` rejects drift. Never hand-edit a generated copy.
