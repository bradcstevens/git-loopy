# Coordinated refresh

Run only for `/model-routing refresh` or `/model-routing refresh --blind`.
Use the commands below in this session, not nested slash commands. The roster
and scorecard helpers come from the **authorized catalog checkout**, not from
assumed sibling installations. The scorecard alone writes catalog picks.

At the first failed command, changed prerequisite, conflicting edit or missing
authorization, **stop** and give the [combined report](#combined-report).
These are three separate writes, not one transaction. Preserve verified earlier
stages and newer edits. Never restart the whole sequence to recover one stage.

## Before any managed write

1. Confirm the absolute git-loopy source, skills catalog, Copilot and XDG
   configuration homes, installed runtime Python and relevant project. Identify
   the active Copilot parent for `--main-model`. For a write, confirm authority for all three stages:
   roster files only, scorecard and managed skill/agent files, then the
   [four runtime targets](apply.md), including the top-level `model` and
   `reasoning_effort` in both git-loopy Config files. Inspect existing edits and overrides.
   A runtime-only request by itself does **not** authorize refresh.
2. Verify the prepared source SDK, cached pinned CLI, installed CLI, `uv`
   and model readers. For profile access use [verified role evidence](roles.md#verified-role-evidence),
   not a Planner or Run launch check. Keep configured feeds; install or download no tools.
   Only with explicit `--blind`, disclose one billable request per distinct
   profile and check `scripts/reviewer.py status` before collecting evidence.
   Missing readiness stops refresh; setup is a separate operation.
3. Record [installed built-ins](inventory.md#shipped-built-ins-are-a-separate-prerequisite)
   and [current role constraints](roles.md), including `work`, `access` and
   `allowed` for each role. Record the actual parent and implementer in
   `actors` using the [decision format](decision.md). Prepare these inputs
   yourself from the confirmed targets. No browser session or site quota is required.
   Use a new private directory outside Git, both checkouts and the installed
   skill. Keep directories `0700`, files `0600` and the same homes throughout.

Run the bundled preflight with a **new** `<run>` path. Append `--blind` only
for requested review (readiness only here). Omit `--project` only for an
explicitly project-independent run.

```sh
python3 -B "<routing>/scripts/prepare_refresh.py" \
  --source "<source>" --skills-repo "<catalog>" --main-model "<main-model>" \
  --copilot-home "<copilot-home>" --config-home "<xdg-config-home>" \
  --runtime-python "<installed-python>" --project "<project>" --run-dir "<run>" \
  --builtin-agents "<builtins.json>" \
  --role-constraints "<role-constraints.json>"
```

The command starts with the authenticated models. It collects public results,
joins them locally and writes `scorecard/comparison.json` for every selectable
model, including gaps. An unavailable site, unmatched public model or missing
browser sample is not a failed prerequisite. With a completed observation,
optionally append `--browser-evidence "<browser.json>"` to check visible metrics.
For a public-data retry, use a new run directory and append
`--reuse "<previous>/copilot-cli.json" --reuse "<previous>/sdk.json"`.
Reuse rechecks identity and freshness without relisting.

Require exit 0. Preflight compares both readers' pinned contracts before
model discovery. Check `profile-evidence.json` against the revisions and
hashes used for the constraints. Report installation drift separately from
model readiness. Inspect `roster-plan.json`, `scorecard/scorecard.md`, proposed
`scorecard/skill-headers.json` and `runtime-before.json` in `<run>`. Check
actor identity, role eligibility and the [evidence for changes](evidence.md).
Compare `runtime-before.json`'s `defaults` with `scorecard/comparison.json`'s
`run_defaults`. At least one tier must have a measured SDK winner.
Keep `copilot-cli.json` and `sdk.json` unchanged: one discovery
per harness for the entire refresh. Reauthentication and the routing writer's
mandatory live revalidation are not optional.

For **preview only**, skip the writes in stages 1 and 2. Build the runtime
proposal below against the current source and run `apply.py` without `--write`.
Report all three previews. If roster repair would change the source, a later
application needs a decision against the repaired source.

## 1. Repair the roster

Check the plan's baseline hashes and exact paths. Apply only that repair:

```sh
python3 -B "<catalog>/skills/model-roster/scripts/audit.py" repair \
  --source "<source>" --reuse "<run>/sdk.json" --apply
```

Require `repaired`, verified mirrors and provenance, and `config: null`.
Repeat **without** `--apply`; require `changes: []`. Retained absent rows
are not evidence of access. Do not change Config or the SDK at this stage.

## 2. Publish the scorecard

Use the verified preview's recorded inputs, not another capture:

```sh
bash "<catalog>/skills/model-scorecard/scripts/build.sh" \
  --git-loopy "<source>" --skills-repo "<catalog>" --main-model "<main-model>" \
  --run-dir "<run>/scorecard" --output-dir "<run>/published"
```

Require exit 0, the previewed skill choices, published scorecard, matching
headers and agents, and an unchanged second projection. Keep the published
catalog as the baseline for the last stage.

## 3. Apply runtime-only routing

Inspect the **repaired** source: roster repair can change `config.py` and its
hash. For ordinary refresh, prepare just the `runtime` object and, if needed,
current `actors` in [contract.json](decision.md#using-a-refresh-comparison).
Use the original observations and comparison without repeating research:

```sh
python3 -B "<routing>/scripts/research.py" research-only --from-refresh "<run>" \
  --source "<source>" --skills-repo "<catalog>" --input "<contract.json>" \
  --run-dir "<private-runtime-decision>"
```

Inspect the private findings, including any departures from the initial
rankings for shared roles, reviewer independence or the common git-loopy tier.
Require the [run-wide default](decision.md#run-wide-default) for that tier.
For `refresh --blind` instead use the full [research input](research.md)
with `target_scope: "runtime-only"` and the same observations and public results.

Only for `refresh --blind`, complete [blind review and reconciliation](blind-review.md)
once. Preview and then [apply](apply.md) the resulting decision with
`--scope runtime-only`, without `--skills-repo` on `apply.py`. Require effective
readback, an unchanged second comparison and no further catalog changes.

## Combined report

Return one table: stage, status, before → after, changed paths and verification.
Include roster drift and retained rows, skill/agent picks, the global and
source Config default pairs, effective routes, differences from the scorecard,
uncertainty and actual review cost in requests. Mark unchanged, partial,
restored and not-started work explicitly.
For a stop, name the failed prerequisite, unapplied targets and first safe
resume step. Reuse an eligible saved decision for application; never repeat
a paid review on retry. Keep evidence private. Do not commit or restart jobs.
