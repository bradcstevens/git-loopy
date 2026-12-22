---
name: model-routing
description: Research and apply model profiles, replay a saved decision, or refresh the roster, scorecard and runtime settings together.
model: gpt-6.2-sol
effort: medium
context: 272K
disable-model-invocation: true
---

# Model routing

Run only when explicitly invoked. No sibling installation or prior operation
is required. See [selection, migration and costs](references/modes.md).

## Mode and authority

| Mode | Authority and stopping point |
| --- | --- |
| No mode argument | Research, decide, optionally review only with `--blind`, then apply the explicitly authorized plan. |
| `refresh` | Repair the roster, publish the scorecard, then apply runtime routing including git-loopy's run-wide default. Return one change report. |
| `research-only` | Save private research and a decision; change no managed target. |
| `apply <run>` | Revalidate and apply a saved decision; do not research, rerank or buy review. |
| `setup` | Follow only [terminal reviewer setup](references/reviewer-setup.md), report readiness and stop. No research or application. |

For ordinary routing and `research-only`, `--runtime-only` narrows the default
full scope (runtime plus authorized catalog projection). To reproduce the former
runtime-only reviewed workflow use `/model-routing --runtime-only --blind`,
or `/model-routing research-only --runtime-only --blind` then `apply <run>`.
Ordinary non-blind work needs no reviewer account or credentials.

`--blind` authorizes **one billable request per distinct profile**, including
research-only. Check free local readiness **before research** and read the
[blind-review guide](references/blind-review.md) only for that explicit option.
Requested but unavailable/failed review stops application. Setup's separately
confirmed billable sample does not authorize later review.

## Ordered actions

For `/model-routing refresh` or `refresh --blind`, follow only
[coordinated refresh](references/refresh.md) and stop. Reject combinations
with other modes or scope flags before doing any work.

1. Resolve explicit absolute git-loopy source and skills catalog paths, the
   intended runtime/configuration targets and exact scope. Never infer sibling
   clones or confuse edited source with the installed runtime.
2. For `apply`, follow only [application and writes](references/apply.md).
   Preview every target before `--write`; verify all authorized readbacks and
   a no-change second comparison. Stop here; do not buy another review.
3. Otherwise follow [research operations](references/research.md). Read the
   bundled [inventory](references/inventory.md), [evidence](references/evidence.md)
   and [current role constraints](references/roles.md) when collecting inputs.
   Capture each harness once, reuse authenticated observations and preserve
   configured feeds. Install/download nothing.
4. Save the private [versioned input/decision](references/decision.md), using
   structured outputs for facts/comparisons and the
   [findings template](references/findings-template.md) for judgments.
   Bind every discovered built-in and all seven task types. Intersect shared
   roles' current constraints. Verify the separate [run-wide default](references/decision.md#run-wide-default)
   for both git-loopy Config files.
5. If blind review was requested, freeze, preflight public-only anonymous
   fields, review and reconcile every profile against original evidence.
   Reviewer opinion cannot establish eligibility or choose configuration.
6. For `research-only`, report scope, rationale, confidence, gaps and blockers
   and stop. For ordinary invocation, follow the application guide in the same
   invocation; never fall back from blocked full scope to runtime-only success.

## Completion and failure

Research exit `0` means saved research, not application. Application requires
effective readback for **every** authorized target and a no-change comparison.
Exit `2` identifies blocked prerequisites/decisions or failed application.
Keep incomplete research private with its blockers; report partial writes and
unapplied targets exactly. Preserve unrelated work and concurrent edits.

Never edit the Copilot main session, restart jobs, commit targets, publish private
evidence, or silently widen scope. No fourth workflow or unpublished reviewer
is required.
