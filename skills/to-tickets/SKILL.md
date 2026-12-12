---
name: to-tickets
description: Break a plan, spec, or the current conversation into a set of tracer-bullet tickets, each declaring its blocking edges, published to the configured tracker (edges as text in one file per ticket locally, or native blocking links on a real tracker).
model: gpt-6-astra
effort: medium
context: 1050K
disable-model-invocation: false
---

# To Tickets

Break a plan, spec, or conversation into a set of **tickets**: tracer-bullet vertical slices, each declaring the tickets that **block** it.

Read `docs/agents/issue-tracker.md` and `docs/agents/triage-labels.md`.
If either is absent, stop and tell the user to run `/setup-git-loopy-skills`.
Use the configured strings for triage roles throughout.
Read `docs/agents/domain.md` when present to find the glossary and ADRs.

## Process

### 1. Gather context

Work from whatever is already in the conversation context. If the user passes a reference (a spec path, an issue number or URL) as an argument, fetch it and read its full body and comments.

In a fresh Planner session, the durable spec is the input, not a prior conversation.
Stop if any part cannot be read. Carry every agreed constraint into the affected
tickets, including tighter bounds on deliberate host load.

Any acceptance criterion that demands deliberate host load must carry bounds
in the ticket itself: on macOS, `taskpolicy -c utility <command>`;
`nice` is not a substitute. Require at most about 2x the logical CPUs counting
child workers and extra command copies; an issue-specific wall-clock cap,
otherwise 30 minutes; cutoff is **inconclusive**, never a pass.
No escalation beyond those bounds or raised inherited priority; record observations and stop.
Require owned-process cleanup after completion, failure, or interruption,
including descendants and survivor checks with `pgrep`; establish ownership
before ending a process by PID. Reject or rewrite an unbounded load criterion
before publication, and preserve tighter bounds from the spec.
Ordinary feedback loops declared in `AGENTS.md` are not deliberate load.
They inherit the Run's Host yield policy and run to completion without those
additional limits; cleanup still applies.

### 2. Explore the codebase (optional)

If you have not already explored the codebase, do so to understand the current state of the code. Ticket titles and descriptions should use the project's domain glossary vocabulary, and respect ADRs in the area you're touching.

Look for opportunities to prefactor the code to make the implementation easier. "Make the change easy, then make the easy change."

### 3. Draft vertical slices

Break the work into **tracer bullet** tickets.

<vertical-slice-rules>

- Each slice cuts a narrow but COMPLETE path through every layer (schema, API, UI, tests): vertical, NOT a horizontal slice of one layer
- A completed slice is demoable or verifiable on its own
- Each slice is sized to fit in a single fresh context window
- Any prefactoring should be done first

</vertical-slice-rules>

Give each ticket its **blocking edges**: the other tickets that must complete before it can start. A ticket with no blockers can start immediately.

**Wide refactors are the exception to vertical slicing.** A **wide refactor** is one mechanical change (rename a column, retype a shared symbol) whose **blast radius** fans across the whole codebase, so a single edit breaks thousands of call sites at once and no vertical slice can land green. Don't force it into a tracer bullet; sequence it as **expand–contract**. First expand: add the new form beside the old so nothing breaks. Then migrate the call sites over in batches sized by blast radius (per package, per directory), each batch its own ticket blocked by the expand, keeping CI green batch to batch because the old form still exists. Finally contract: delete the old form once no caller remains, in a ticket blocked by every migrate batch. When even the batches can't stay green alone, keep the sequence but let them share an integration branch that all block a final integrate-and-verify ticket; green is promised only there.

### 4. Quiz the user

Present the proposed breakdown as a numbered list. For each ticket, show:

- **Title**: short descriptive name
- **Blocked by**: which other tickets (if any) must complete first
- **What it delivers**: the end-to-end behaviour this ticket makes work

Ask the user:

- Does the granularity feel right? (too coarse / too fine)
- Are the blocking edges correct: does each ticket only depend on tickets that genuinely gate it?
- Should any tickets be merged or split further?

Include the proposed task type and any parallel-safety assertion in that review.
Validate that the graph has no cycles, unknown blockers, or self-edges.
Iterate until the user approves the breakdown. Approval is required in both the
fresh Planner and same-conversation fallback.

### 5. Publish the tickets to the configured tracker

Publish the approved tickets. **How** depends on the tracker `/setup-git-loopy-skills` configured; the tickets are the same either way, only the shape of the blocking edges changes:

Stage tickets without an executable triage role. Wire and read back the whole
approved graph before applying the final roles below, so a partially published
dependent cannot be picked up before its blockers are saved.

- **Local files** → write one file per ticket under `.scratch/<feature-slug>/issues/<NN>-<slug>.md`, numbered from `01` in dependency order (blockers first). Each file's "Blocked by" lists its blockers' repository-relative paths and titles. Use the per-ticket file template below: one ticket per file, never a single combined file. Preserve existing files and IDs on retries.
- **A real issue tracker (GitHub, GitLab, Linear, ...)** → publish one issue per ticket in dependency order (blockers first). On GitHub, link each child to the source with `gh api --method POST repos/<owner>/<repo>/issues/<spec>/sub_issues -F sub_issue_id=<child-db-id>` and each dependency with `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`. Obtain numeric database IDs with `gh api repos/<owner>/<repo>/issues/<number> --jq .id`; issue numbers and node IDs are not database IDs. For other trackers, use the configured operations. Parentage (a sub-issue relationship) and blocking are separate relationships.

For each executable ticket, apply the configured `ready-for-agent` role unless
instructed otherwise, and exactly one `task-type:` label from the configured
taxonomy, selected by dominant risk. `implementation`, `test`, `docs`, `chore`,
and `bugfix` are executable types; unresolved `planning` and `review` work stays
human-only. Decide independently whether to add the configured `parallel-safe` marker:
it is a human assertion, so apply it only when the human explicitly approves it
for that ticket. Record these choices as metadata locally too.

Use native relationships when supported. For a confirmed unsupported capability
(for example GitLab Free blocking), use the tracker's documented body-link
fallback and report that automated consumers may not read it. An authentication,
permission, or transient API failure is a blocker, not evidence of no support.
When the configured tracker lacks an operation, obtain human approval for an
explicit fallback before writing. Custom tracker prose alone does not establish
git-loopy Planner or runner support.

Work the **frontier**: any ticket whose blockers are all done. For a purely linear chain that means top to bottom.

Do NOT close or modify any parent issue, except for the evidence comment in step 6.

<local-ticket-template>

# <NN>: <Ticket title>

**Parent:** <repository-relative spec path, or omit if none>

**What to build:** the end-to-end behaviour this ticket makes work, from the user's perspective, not a layer-by-layer implementation list.

**Blocked by:** repository-relative paths and titles, or "None (can start immediately)".

**Status:** <configured triage role>

**Task type:** <one configured task-type label>

**Parallel safe:** <yes only with explicit human approval; otherwise no>

## Acceptance criteria

- [ ] Acceptance criterion 1
- [ ] Acceptance criterion 2

</local-ticket-template>

<issue-template>

## Parent

A reference to the parent issue on the tracker (if the source was an existing issue, otherwise omit this section).

## What to build

The end-to-end behaviour this ticket makes work, from the user's perspective, not layer-by-layer implementation.

## Acceptance criteria

- [ ] Criterion 1
- [ ] Criterion 2

## Blocked by

- A reference to each blocking ticket, or "None (can start immediately)". Omit this section when blockers were set as native edges.

</issue-template>

In either form, avoid specific file paths or code snippets: they go stale fast. Exception: if a prototype produced a snippet that encodes a decision more precisely than prose can (state machine, reducer, schema, type shape), inline it and note briefly that it came from a prototype. Trim to the decision-rich parts, not a working demo, just the important bits.

Tracker artifact paths above are identities, not implementation paths.

## 6. Record the decomposition

**Only record once the whole approved graph is durable.** Read back every ticket,
label, parent relationship, and blocking edge and compare with the approved graph.
Return a table mapping draft numbers to real issue URLs or repository-relative
paths, each blocker-to-dependent edge, and the initial frontier.

Post one evidence comment on the source specification with that table
(`gh issue comment <spec-issue> --body "..."` on GitHub, the configured note or
local `## Comments` entry elsewhere). Without a source, save the evidence
alongside the tickets. Report any partial publication with created IDs and missing
edges; resume from those IDs rather than publishing duplicates. Partial graphs
are not completed decompositions. Stop after recording; ticket execution is separate.