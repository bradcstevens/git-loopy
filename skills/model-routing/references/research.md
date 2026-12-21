# Research operations

Run only when the user invokes this skill. Select one available operation:

| Operation | Action and stopping point |
| --- | --- |
| No operation argument | Research and decide as below, optionally review only with `--blind`, then follow the [application guide](apply.md) for the authorized scope. Completion requires verified application, not just research. |
| `refresh` | Enter here only from [refresh stage 3](refresh.md#3-apply-runtime-only-routing). Use the shared observations, inspect the repaired source and select `runtime-only`. Return to refresh for the combined report. |
| `setup` | Read only the [reviewer setup guide](reviewer-setup.md). Direct the user to their private interactive terminal for the bundled `scripts/reviewer.py setup` command. Report readiness and stop. |
| `research-only` | Follow the research instructions below. Save a private decision without configuring or applying anything. |
| `research-only --blind` | Check reviewer readiness before research, disclose one billable request per distinct profile, and follow the [blind-review guide](blind-review.md) as well as research below. Freeze, review and reconcile; change no managed target. |
| `apply <run>` | Read only the [application guide](apply.md). Revalidate the saved full or runtime-only decision, preview every target, then write only with explicit authorization. Verify effective choices and stop. Do not research or buy review. |

`scripts/reviewer.py status` checks local reviewer readiness without a service
call or charge. Ordinary research and non-blind application need no reviewer account, setup, credentials
or paid request; do not load its setup guide or check its settings. Creating or
installing the skill does not authorize a run. Do not invoke a hidden second
calibration workflow. For `apply`, stop reading this research
procedure and follow the application guide instead.

## 1. Resolve before research

Resolve the intended git-loopy source checkout and skills catalog checkout to
absolute paths supplied or confirmed by the user. Do not infer sibling clones or
confuse an installed runtime with edited source. The bundled command checks
required source files and the catalog role map before reading research inputs.

Resolve the actual settings and Config scopes, active overrides, parent or
implementer, and the installed runtime separately. Record effective values and
their readers, not just persisted defaults. Use [pinned role evidence](roles.md#pinned-role-evidence)
for profile access and the [current constraints](roles.md) for eligibility.
During refresh reuse `profile-evidence.json` if the pins and readers are unchanged.
Load application instructions only after deciding, or for saved application. Load reviewer
instructions only for an explicit blind request.

## 2. Capture capabilities, then research

Use the bundled [inventory contract](inventory.md). Capture both
`copilot-cli` and `sdk` once per run in the existing prepared SDK environment;
reuse those observations with matching provenance. Request
`--require-builtin-agents` for the installed CLI, with explicit verified,
binary-bound shipped-agent evidence. A custom-agent list is not that evidence.
If the SDK has no shipped listing, capture it separately without that flag.
Never guess `agents.getBuiltins`, shipped names, entitlement, or context support.
Keep corporate package-feed configuration; install or download nothing.

Read [evidence and lineage rules](evidence.md) when researching. Start with
the authenticated inventory and use the best available public results for
each model. Try another source on failure; stop collecting when you can
explain the choices and gaps, not after a fixed number of sites. Save dates, blocked/partial statuses,
measurements, original experiment lineages, uncertainty, and specific gaps for
every selectable candidate across both harnesses. A scorecard is a lead, not
research or independent corroboration. Do not run paid benchmarks or send
repository content to evaluators.

Create a new private run directory outside source control (`0700`; files
`0600`) under the configured git-loopy config home, for example
`~/.config/git-loopy/model-routing/<run-id>/`. Save collected inputs there,
including incomplete research. Choose a separate new output directory for the
command. Follow the [recorded-input contract](decision.md), and use
the [findings template](findings-template.md) to record judgments.

## 3. Decide and validate

Bind all discovered installed built-ins and all seven task types. Share one
profile for general-purpose/implementation and one for code-review/review.
Intersect both members' observed capabilities and current constraints.
For the separate [run-wide default](decision.md#run-wide-default), record
both Config scopes and exact-effort measurements before invoking research.
Distinguish command execution (`task`) from authoring tests (`test`).
Select exact fixed IDs, supported effort (null for no control), and concrete
tiers. Record consumption/headroom and the real session context path.
Apply current diversity rules against the actual parent or implementer.
When no common safe choice exists, stop with the unsatisfied constraint.

Select `full` or `runtime-only` intent independently of reviewer selection.
Ordinary research records `review.status: "not-requested"`.
Blind research starts with the same independent input; its frozen proposal and
recorded responses must be reconciled before a final decision can be eligible.
Use the blind-review guide's `reconcile` command, which never buys another review.

```bash
python3 "<skill-dir>/scripts/research.py" research-only \
  --source "<git-loopy-source>" --skills-repo "<skills-catalog>" \
  --input "<private-input-dir>/research.json" --run-dir "<new-private-output-dir>"
```

The standard-library command imports only bundled helpers. Without `--blind`,
it performs no capture, service request, dependency sync, reviewer call or target
write. Explicit blind mode uses the bundled reviewer transport after preflight
and still writes no managed target.
It preserves observation timestamps; replaying recorded input is not a new
authentication check. Do not use stale inputs or alter dates to pass a gate.

## 4. Report or apply

Read the saved `decision.json` and generated `findings.md` together. Report
current/proposed choices, exact scope, confidence, rationale, gaps and blockers.
Exit `0` means research completed, not application authorization. Exit `2`
means a blocked prerequisite or decision. A structurally readable but
unsatisfied decision is saved as `status: "blocked"` with its findings; a
missing checkout or unverified inventory stops before output creation.

For `research-only`, stop here. Do not load write instructions or apply.
For ordinary invocation, follow the application guide, preserving the selected
scope (`full` by default; `runtime-only` only when explicitly selected).
Never fall back from blocked full application to runtime-only success.
Review selection and scope are independent. If review was requested, reconcile
the complete frozen bundle before application; never purchase another review
during replay.

The bundled `scripts/route.py` composes the same commands for already recorded
research input and, in blind mode, explicit original-evidence reconciliation
input. It previews by default; `--write` authorizes application. Interactive
judgment uses research, optional reconciliation, and apply in this invocation,
not an automatic reviewer-selected winner.

Do not configure a reviewer during research/application, change the active
session, restart jobs, commit targets, or publish private evidence.
