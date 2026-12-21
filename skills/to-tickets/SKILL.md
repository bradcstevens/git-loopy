---
name: to-tickets
description: Break a plan, spec, or the current conversation into a set of tracer-bullet tickets, each declaring its blocking edges, published to the configured tracker (edges as text in one file per ticket locally, or native blocking links on a real tracker).
model: gemini-4-carbon
effort: medium
context: 936K
disable-model-invocation: true
---

# To Tickets

Break a plan, spec, or conversation into a set of **tickets**: tracer-bullet vertical slices, each declaring the tickets that **block** it.

Read `docs/agents/issue-tracker.md` and `docs/agents/triage-labels.md`. If either is
absent, stop and recommend `/setup-git-loopy-skills`. Use the configured role
strings and read `docs/agents/domain.md` when present.

## Process

### 1. Gather context

Work from whatever is already in the conversation context. If the user passes a reference (a spec path, an issue number or URL) as an argument, fetch it and read its full body and comments.

In a fresh Planner session the durable spec is the input, not a prior conversation.
Stop if any required part cannot be read.

Any acceptance criterion that requires deliberate load must carry bounds
in the ticket itself:

- On macOS, require `taskpolicy -c utility <command>`; `nice` is not a substitute. Skip deliberate load if the clamp is unavailable and never raise inherited priority.
- Run at most about 2x the logical CPUs, including child workers. Use the issue's wall-clock cap, otherwise 30 minutes. A cutoff is **inconclusive**, never a pass.
- No escalation beyond those bounds: record observations and stop.
- Reap started processes and descendants after success, failure or interruption. Check survivors with `pgrep` and establish ownership before terminating by PID.

Ordinary feedback loops declared in `AGENTS.md` are not deliberate load. They
inherit the Run's Host yield policy and run to completion with cleanup.
Reject or rewrite an unbounded load criterion before publication, and preserve tighter bounds.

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

Validate the graph has no cycles, unknown blockers, or self-edges. Include
the proposed task type and parallel-safety decision. Get approval before
publishing in both the fresh Planner and same-conversation fallback.

### 5. Publish the tickets to the configured tracker

Publish the approved tickets. **How** depends on the tracker `/setup-git-loopy-skills` configured; the tickets are the same either way, only the shape of the blocking edges changes:

Stage tickets without an executable triage role. Read back the approved graph
before applying the final roles.

- **Local files:** write one file per ticket under `.scratch/<feature-slug>/issues/<NN>-<slug>.md`, starting at `01` in dependency order. Use repository-relative blocker paths and titles. Preserve existing files and IDs on retry.
- **Hosted trackers:** create one issue per ticket, blockers first. On GitHub use `/sub_issues` for parentage, and `/dependencies/blocked_by` for blocking. Fetch each referenced `.id` using `gh api repos/<owner>/<repo>/issues/<number> --jq .id`; issue numbers and node IDs are not database IDs. Make each child a sub-issue of the source when one exists. Read back both relationships; one does not imply the other.

Apply the configured `ready-for-agent` role to executable tickets unless told
otherwise, and exactly one `task-type:` label. Execution types are `implementation`,
`test`, `docs`, `chore`, and `bugfix`; planning and review stay human-only.
Decide independently whether to add the configured `parallel-safe` marker: apply
it only when the human explicitly approves it. Record the same choices in local files.

Use a documented, approved fallback only for unsupported operations. An
authentication, permission or transient API failure blocks publication; it does
not prove a feature is unsupported. Tracker documentation does not guarantee
git-loopy Planner or runner support.

Work the **frontier**: any ticket whose blockers are all done. For a purely linear chain that means top to bottom.

Do NOT close or modify any parent issue beyond the links and evidence comment.

## 6. Record the decomposition

**Only record once the whole approved graph is durable.** Verify all tickets,
labels, parents and edges. Return a draft-to-published ID table with each
blocker-to-dependent edge and the initial frontier.

Record the table once on the spec (`gh issue comment <spec-issue> --body-file <path>`
on GitHub, a configured note or `## Comments` locally). If no spec exists, keep
the table alongside the tickets. Partial graphs are not done: report created IDs
and missing edges, and resume from those IDs instead of creating duplicates.
Stop after recording; implementation is separate.

## Templates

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

## Parent (optional)

The parent issue's title followed by its reference on the tracker.

## What to build

The end-to-end behaviour this ticket makes work, from the user's perspective, not layer-by-layer implementation.

## Acceptance criteria

- [ ] Criterion 1
- [ ] Criterion 2

## Blocked by

- A reference to each blocking ticket, or "None (can start immediately)". Omit this section when blockers were set as native edges.

</issue-template>

In either form, avoid specific file paths or code snippets: they go stale fast. Exception: if a prototype produced a snippet that encodes a decision more precisely than prose can (state machine, reducer, schema, type shape), inline it and note briefly that it came from a prototype. Trim to the decision-rich parts, not a working demo, just the important bits.
