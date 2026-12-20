---
name: implement-spec
description: "Implement the result of /to-spec and /to-tickets in code."
model: gemini-4-hydrogen
effort: high
context: 983K
disable-model-invocation: true
---

You have been provided a spec. This spec should have tickets associated with it, describing how to implement the spec.

The issue tracker configuration (`docs/agents/issue-tracker.md`) is a project
prerequisite. If missing, report that prerequisite and suggest running
`/setup-git-loopy-skills`; do not silently install or guess tracker settings.

The goal is the entire spec implemented on a single **integration branch**, with every ticket resolved the way the issue tracker closes work.

The tickets are not a list of steps. They are a **task graph** with blocking relationships between them. This means there is always a **frontier** of tickets which are ready to be grabbed.

Start every subagent with a fresh context window.

Communication to and from subagents should be sparse. Communicate primarily through **context pointers**: to the spec, tickets, research notes, and previous commits. Don't duplicate information already available via pointers.

Implementer, merger and exploration subagents use the Copilot CLI `task` tool.
Use `timeout: 0` for background work only while the orchestrator has independent
work; collect completion through notifications and `read_agent`. Choose an agent
type that can write files for implementation or saved exploration notes.
The orchestrator creates each worktree; the tool supplies no automatic git
isolation. Respect the harness limit, with at most ten in-flight agents including
mergers and exploration, and at most one merger writing the integration branch.

Inventory the starting checkout and every worktree and branch created by this
run, including merger, exploration and review-fix worktrees. Pre-existing
artifacts belong to their owners. Do not reset a worktree to obtain a clean
base: preserve its changes and create a correctly based worktree instead.

## Steps

1. Read the spec, tickets and configured tracker instructions. Resolve the
   starting base to its full commit SHA. Build the task graph, distinguishing
   internal dependencies from unresolved external blockers. Compute readiness
   from tickets merged into the integration branch and passing checks, not the
   tracker's open blocked-by count. A failed or merely completed implementer
   does not unblock dependents.

2. Optionally delegate exploration. Save shared notes in an explicitly
   run-owned location accessible to all implementers; pass its path rather than
   repeating it in prompts.

3. Create the integration branch. If the issue tracker closes work through PRs, or the user asks for one, open a draft PR after the first merge in step 5 (a branch with no commits ahead of main can't open one), marked as closing the spec and tickets.

4. Use a fresh **implementer subagent** for each ticket, each in its own worktree on its own branch. Each implementer subagent:
   - confirms its clean worktree is based on the recorded integration tip before
     starting; a wrong base is reported, not reset away;
   - reads and follows the packaged TDD procedure in
     [references/tdd/procedure.md](./references/tdd/procedure.md) (with
     [tests.md](./references/tdd/tests.md) and
     [mocking.md](./references/tdd/mocking.md)), or calls the Skill tool with `tdd`
     when installed, to build the ticket without requiring `/tdd`;
   - commits the intended change, merges the integration branch tip into its own
     branch, and runs its declared checks before reporting its full commit SHA.
   Implementers execute this ticket brief directly. They do not invoke
   `/implement`, publish a PR, or close the ticket themselves.

5. Once an implementer completes, integrate its reported commit with a merger
   using `git merge --no-ff`. Serialize these merges. Run the declared feedback
   loops on the merged tree; conflicts or failing checks pause further
   integration until repaired. Only then mark the ticket integrated and post a
   per-ticket evidence comment with the full integration merge commit SHA and
   exact checks. This is integration evidence, not default-branch acceptance.

6. If this changes the **frontier** of available tickets, kick off more **implementer subagents** to work on the new tickets. This allows for maximum concurrency.

7. Once every ticket is integrated and checked, capture the integration head SHA
   and run the two-axis review in **read-only** mode against the starting base using
   the packaged procedure in [references/code-review.md](./references/code-review.md)
   (or call the Skill tool with `code-review` in **read-only** mode when installed,
   without requiring `/code-review`). It returns findings and the reviewed head SHA to this
   orchestrator, without tracker writes or a successor transition. Fix findings
   in one fresh implementer, merge and validate the fixes. Do not start another
   broad review in this run. If fixes changed the head, record that the new head
   is unreviewed; a clean verdict for the old SHA does not transfer.

8. If a draft PR exists, publish and verify its current head before marking it
   ready, with any outstanding review gate explicit. Otherwise resolve tickets
   only as the configured tracker permits; PR-driven closure waits for merge.
   Preserve the integration branch as the local deliverable when working
   offline. Report external blockers or incomplete tickets rather than
   declaring the spec complete.

9. On success, failure or cancellation, wait for or stop this run's agents before
   cleanup. Restore the starting checkout. Safely remove every worktree and
   branch it created only when the commits remain reachable through a verified
   deliverable. Never force-remove dirty worktrees or delete the sole copy of
   the work. For each retained worktree or branch, report the path/ref, reason
   and recovery action; cleanup is incomplete until it is safely resolved.

10. Leave one evidence comment on the spec naming the integration deliverable,
    ticket outcomes, exact checks, reviewed head and current head, remaining
    gates and cleanup results. Name the first remaining gate and leave it
    to the human rather than starting another skill.