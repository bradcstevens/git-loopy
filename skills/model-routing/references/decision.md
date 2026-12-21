# Recorded research input and saved decision

## Using a refresh comparison

`research.py research-only --from-refresh <prepared-run>` consumes the private
`scorecard/comparison.json`, original inputs and runtime baseline. Its `--input`
is `{"runtime": {...}}` using the current contract below. Add `actors` only to
supply current identities in place of those in `role-constraints.json`.
For this route, `family` is the vendor. The main actor must match the preview.

This command binds every discovered built-in and all seven task types to a
runtime-only decision. It intersects ranked model, effort and tier choices
for shared work, reserves compaction headroom, and selects a single supported
git-loopy tier under the inspected Static recipe. It checks the [run-wide default](#run-wide-default)
against `comparison.json`'s `run_defaults` for that tier. It derives evidence, gaps,
role bindings and rationales; do not transcribe the comparison into another
manifest. A changed route needs an evaluation of the chosen variant. A
retained unscored choice must match every bound role's current triple.
Use the full input for explicit blind review or a separately researched plan.

## Full research input

`scripts/research.py research-only` accepts one UTF-8 JSON object. Use
`schema_version: 1` from the bundled evidence manifest and `routing_version: 2`.
Keep its `sources`, `evidence`, `coverage_gaps`, `profiles`, `copilot`,
`git_loopy` and `equivalence_groups`. The command derives `inventory`; do not
construct a merged inventory as eligibility evidence.

Additional input fields:

| Field | Contract |
| --- | --- |
| `observations` | Map with exactly `copilot-cli` and `sdk`, each a complete single-harness inventory observation. Preserve raw rows, CLI identity/version, fingerprint, original timestamp and capabilities. Installed CLI built-ins require explicit recorded evidence. |
| `target_scope` | `full` (runtime plus authorized catalog projection intent) or `runtime-only` (built-ins, global routing and source defaults only). Neither grants write permission. |
| `review` | Research input uses `{"status": "not-requested"}`. Only explicit `--blind` authorizes paid review; the command freezes the independent proposal and records the requested review separately. |
| `runtime` | `observed_at`, `notes`, `context_mode` (`run-wide` or verified `per-role`), `static_recipe` (below), and `source_files`: relative git-loopy source paths to SHA-256 digests. Include config.py, cli.py, session.py, agent_profiles.py and relevant active contracts. |
| `constraints` | Every qualified role (`copilot:<name>` or `git_loopy:<type>`) to the role contract below. No extra roles. |
| `current` | Every qualified role to effective `model`, `effort` (nullable), `context`, exact readback `source`, and `observed_at`, plus `run_default` below. These are observations, not recommendations. |
| `actors` | Actual `parent` and/or `implementer` where diversity applies: exact `model`, `family`, `source`, `observed_at`. Not historical defaults. |
| `model_families` | When family diversity applies, candidate ID to `family` and first-party mapping `source`. |
| `findings` | Nonempty `conflicts`, `uncertainty`, `review_disposition`; additional named findings are permitted. Explain missing role metrics, conflicting snapshots and uncertainty here. |

Every source additionally records `snapshot_date` as an ISO date or explicit
null (unknown), independently of its access time. Every evaluation finding has
a `measurement` object retaining `variant`, `effort`, `workload`, `metric`,
`value`, `unit`, `sample_count`, `confidence_interval`, `harness`, `evaluator`,
`estimated`, `url` and a bounded `excerpt`. Unknown effort, measurement values,
sample counts, intervals and estimated status can be explicit null. Explain
unknowns; do not manufacture certainty or drop disagreeing measurements.

### Run-wide default

For a standard refresh the helper supplies these inputs. For ordinary or
blind research:

1. Record `current.run_default` with `source`, `observed_at` and three
   `{model, effort, context}` objects: `global` (global alone), `recipe`
   (source checkout Config alone) and `project` (effective project, or global
   for a project-independent run). Use the source `runtime_probe.py` output's
   `defaults` field; check `global` and `project` against the installed reader.
2. Include the comparable [SDK variant measurements](roles.md#run-wide-default)
   in `evidence`, including efforts outside the task bands. Record `source: "aa"`,
   `kind: "evaluation"`, the experiment lineage, and `measurement` with
   `metric: "Artificial Analysis Intelligence Index"`, `unit: "index"`, the
   numeric `value`, exact `effort` and `estimated` flag. Keep the provenance
   fields above. Guidance and estimates cannot win.
3. Leave `profiles.run_default` to `research.py`. Check its cited winner and
   all three before/after rows in `findings.md`. Keep `git_loopy` and its
   constraints at seven task types. The default is a separate profile.

To read the three scopes without starting a live session, run the source
probe below, then repeat with `--installed` appended. Pass an empty string
for the project only for a project-independent run.

```sh
"<installed-python>" -I -B "<skill-dir>/scripts/runtime_probe.py" \
  "<git-loopy-source>" "<xdg-config-home>" "<project>"
```

A legacy `routing_version: 1` replay preserves the existing model and
effort in both Config files. To change them, collect a fresh v2 decision.

### Task and subagent constraints

A role contract has:

- `allowed`: explicit triples of `model`, `effort` and `context`, after applying
  current restrictions. `[]` records an unsatisfied contract.
- `work`, `access`, `escalation`, `context`: sourced descriptions of the actual
  job, available tools, reserved escalation and the real context reader/path.
- `need_tokens`: nonnegative prompt need including headroom;
  `context_usage`: measurement source or explicitly labeled estimate.
- `diversity`: null when not applicable, or
  `{"against": "parent", "kind": "family"}`. `against` can also be `implementer`;
  `kind` can also be `model`. Always supply `diversity_notes`.

Both application scopes change source defaults, so `runtime.static_recipe` is
required independently of Dynamic role access. Record exactly:

- `observed_at`: timezone-qualified inspection time within 24 hours.
- `source`: nonempty explanation of the current source-default contract and
  any amendments that supersede older restrictions.
- `source_files`: relative paths to SHA-256 digests, including
  `git-loopy/python/git_loopy/config.py` and every cited active contract or
  amendment. Each must match `runtime.source_files`; research checks the actual
  bytes and application rechecks them, including safe replay after its own edits.
- `reserved_efforts`: effort strings forbidden for source-default routes.
- `excluded_models`: every git-loopy task type to its excluded exact model IDs.
- `distinct_vendors`: pairs of git-loopy task types whose chosen models must
  have different sourced `vendor` values in `model_families`.

All three restriction fields are mandatory. Use explicit empty arrays only
when the inspected contract permits them, not when evidence is missing. For
example, a current recipe can reserve `["max"]`, exclude a model from `review`
and require `[["review", "implementation"], ["review", "test"]]`; a sourced
amendment can change those values without changing the application code.
Include every applicable role pair, not just the example pairs. Hashes bind
the recorded interpretation to source bytes; they do not prove that the human
or agent interpreted the contracts correctly. The shared guard enforces the
recorded restrictions before optional review spending and again on application.
Missing, stale, incomplete or unbound evidence blocks eligibility.

The guard verifies exact selectable IDs, effort control and tiers separately
for each role's harness. The union inventory is only for candidate evidence
coverage. Full-scope catalog profiles also require installed-CLI model/effort
eligibility; SDK-only candidates do not become runnable skill choices.
Empty effort controls use null, not an invented `"none"` value.
Equivalent groups must share one profile and a nonempty permitted intersection.
The selected tier must fit the recorded need in each harness. Run-wide
git-loopy context cannot express different tiers for different task types.

The output preserves the raw observations and timestamps, uses the current
[inventory interpretation](inventory.md) and adds derived `inventory`, checkout paths,
`created_at` and `status` (`research-complete` or `blocked` with `blockers`).
It also records catalog role bindings for full-scope proposals. Both the
decision and its generated current/proposed report stay private. A complete
decision is reviewable research, not verified application or write authority.
Freshness is 24 hours. Saved observations are checked for consistency, not
re-authenticated by research. The separate [application command](apply.md)
revalidates account/runtime identity and all applicable target contracts without
changing the saved decision or freshness. Include the bundled runtime Config in
source evidence, the current Static-recipe constraint record, and any required
sourced vendor mappings.

For explicit blind runs, see [blind review](blind-review.md). The frozen
`proposal.json` has `review_requested: true` and `review.status: "pending"`.
Review alone does not create `decision.json`. After evidence-based
reconciliation, the final decision has `review.status: "complete"`, the exact
proposal and response SHA-256 digests, and `review.profiles` containing every
profile's action, original evidence and reasoning. The guard requires the
unchanged proposal and `decision-review.json` beside it. In-process callers pass
that directory as `validate(manifest, now, run_dir)`; omitting it fails closed
for requested reviews. Standalone guard invocations resolve it from the
manifest's directory. Review never relaxes the ordinary evidence or role gates.

The authoritative decision guard is
`skills/model-routing/scripts/validate_manifest.py`; evidence and reviewer
operations are maintained in model-routing too. The authoritative
inventory is `skills/model-scorecard/scripts/list_models.py`.
The shared effective-picks writer is
`skills/model-scorecard/scripts/sync_skill_headers.py`. Its `--plan-json` interface
provides a complete preflighted projection to the routing transaction without
writing catalog targets; ordinary scorecard refresh still uses its `--write`.
`scripts/sync-model-inventory.py --write` bundles exact copies and their shared
guides into this independent install; `--check` rejects drift. Do not hand-edit
generated copies or import a sibling skill at runtime.
