---
name: model-routing
description: Research supported shared model profiles, or apply a saved runtime-only routing decision with scope checks and effective readback.
model: gpt-6.2-sol
effort: medium
context: 272K
disable-model-invocation: true
---

# Model routing

Run only when the user invokes this skill. Select one available operation:

| Operation | Action and stopping point |
| --- | --- |
| `setup` | Read only the [reviewer setup guide](references/reviewer-setup.md). Direct the user to their private interactive terminal for the bundled `scripts/reviewer.py setup` command. Report readiness and stop. |
| `research-only` | Follow the research instructions below. Save a private decision without configuring or applying anything. |
| `research-only --blind` | Check reviewer readiness before research, disclose one billable request per distinct profile, and follow the [blind-review guide](references/blind-review.md) as well as research below. Freeze, review and reconcile; change no managed target. |
| `apply <run>` | Read only the [runtime application guide](references/apply.md). Revalidate the saved runtime-only decision, preview every target, then write only with explicit authorization. Verify effective choices and stop. Do not research or buy review. |

`scripts/reviewer.py status` checks local reviewer readiness without a service
call or charge. Ordinary research and non-blind application need no reviewer account, setup, credentials
or paid request; do not load its setup guide or check its settings. Creating or
installing the skill does not authorize a run. Other operations remain
unavailable. Keep `/set-task-models` usable during migration; do not invoke it
as a hidden second calibration workflow. For `apply`, stop reading this research
procedure and follow the application guide instead.

## 1. Resolve before research

Resolve the intended git-loopy source checkout and skills catalog checkout to
absolute paths supplied or confirmed by the user. Do not infer sibling clones or
confuse an installed runtime with edited source. The bundled command checks
required source files and the catalog role map before reading research inputs.

Resolve the actual settings and Config scopes, active overrides, parent or
implementer, and the installed runtime separately. Record effective values and
their readers, not just persisted defaults. Read [roles and constraints](references/roles.md)
when deciding eligibility. Do not load application instructions. Load reviewer
instructions only for an explicit blind request.

## 2. Capture capabilities, then research

Use the bundled [inventory contract](references/inventory.md). Capture both
`copilot-cli` and `sdk` once per run in the existing prepared SDK environment;
reuse those observations with matching provenance. Request
`--require-builtin-agents` for the installed CLI, with explicit verified,
binary-bound shipped-agent evidence. A custom-agent list is not that evidence.
If the SDK has no shipped listing, capture it separately without that flag.
Never guess `agents.getBuiltins`, shipped names, entitlement, or context support.
Keep corporate package-feed configuration; install or download nothing.

Read [evidence and lineage rules](references/evidence.md) when researching.
Attempt all five named surfaces. Save dates, blocked/partial statuses,
measurements, original experiment lineages, uncertainty, and specific gaps for
every selectable candidate across both harnesses. A scorecard is a lead, not
research or independent corroboration. Do not run paid benchmarks or send
repository content to evaluators.

Create a new private run directory outside source control (`0700`; files
`0600`) under the configured git-loopy config home, for example
`~/.config/git-loopy/model-routing/<run-id>/`. Save collected inputs there,
including incomplete research. Choose a separate new output directory for the
command. Follow the [recorded-input contract](references/decision.md), and use
the [findings template](references/findings-template.md) to record judgments.

## 3. Decide and validate

Bind all discovered installed built-ins and all seven task types. Share one
profile for general-purpose/implementation and one for code-review/review.
Intersect both members' observed capabilities and current constraints.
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

## 4. Report and stop

Read the saved `decision.json` and generated `findings.md` together. Report
current/proposed choices, exact scope, confidence, rationale, gaps and blockers.
Exit `0` means research completed, not application authorization. Exit `2`
means a blocked prerequisite or decision. A structurally readable but
unsatisfied decision is saved as `status: "blocked"` with its findings; a
missing checkout or unverified inventory stops before output creation.

Stop here. Do not load write instructions, apply the decision, configure a
reviewer, buy any additional review, edit Config/source defaults/skill headers/
agents, change the active session, restart jobs, commit, or publish private evidence.
