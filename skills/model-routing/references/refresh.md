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
   the actual main model, not `auto`. Confirm authority for all three stages:
   roster files only, scorecard and managed skill/agent files, then the
   [four runtime targets](apply.md). Inspect existing edits and overrides.
   A runtime-only request by itself does **not** authorize refresh.
2. Verify the prepared source SDK, cached pinned CLI, installed CLI, `uv`,
   browser and model readers. For profile access use [pinned role evidence](roles.md#pinned-role-evidence),
   not a Planner or Run launch check. Keep configured feeds; install or download no tools.
   Only with explicit `--blind`, disclose one billable request per distinct
   profile and check `scripts/reviewer.py status` before collecting evidence.
   Missing readiness stops refresh; setup is a separate operation.
3. Prepare [binary-bound installed built-ins](inventory.md#shipped-built-ins-are-a-separate-prerequisite),
   [current role constraints](roles.md) and the completed browser observation
   described in `<catalog>/skills/model-scorecard/references/browser-verification.md`.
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
  --builtin-agents "<builtins.json>" --browser-evidence "<browser.json>" \
  --role-constraints "<role-constraints.json>"
```

Require exit 0. Preflight compares both readers' pinned contracts before
model discovery. Check `profile-evidence.json` against the revisions and
hashes used for the constraints. Report installation drift separately from
model readiness. Inspect `roster-plan.json`, `scorecard/scorecard.md`, proposed
`scorecard/skill-headers.json` and `runtime-before.json` in `<run>`. Resolve
gaps in [routing evidence](evidence.md), actor identity and role eligibility
before writing. Keep `copilot-cli.json` and `sdk.json` unchanged: one discovery
per harness for the entire refresh. Reauthentication and the routing writer's
mandatory live revalidation are not optional.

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

Follow [research](research.md) with `target_scope: "runtime-only"`. Use the
two original observations under their matching keys instead of capturing
again. Inspect the **repaired** source before recording the [decision](decision.md):
roster repair can change `config.py` and its hash. The scorecard is a lead,
not independent corroboration. Do not reuse a pre-repair decision.

Only for `refresh --blind`, complete [blind review and reconciliation](blind-review.md)
once. Preview and then [apply](apply.md) the resulting decision with
`--scope runtime-only`, without `--skills-repo` on `apply.py`. Require effective
readback, an unchanged second comparison and no further catalog changes.

## Combined report

Return one table: stage, status, before → after, changed paths and verification.
Include roster drift and retained rows, skill/agent picks, effective runtime
choices, differences from the scorecard, uncertainty and actual review cost
in requests. Mark unchanged, partial, restored and not-started work explicitly.
For a stop, name the failed prerequisite, unapplied targets and first safe
resume step. Reuse an eligible saved decision for application; never repeat
a paid review on retry. Keep evidence private. Do not commit or restart jobs.
