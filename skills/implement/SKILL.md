---
name: implement
description: "Implement a piece of work based on a spec or set of tickets."
model: gpt-6.1-terra
effort: low
context: 272K
disable-model-invocation: true
---

Implement the work described by the user in the spec or tickets.

If the user passes a ticket reference, fetch it from the issue tracker and state its title before starting. If the reference is ambiguous, ask.

Read the configured tracker instructions when a ticket is involved. For a
GitHub ticket, before any write, check its holders from the caller's current
checkout with
`python3 <installed setup-git-loopy-skills directory>/scripts/target-holders.py --target <ticket>`.
A failed lookup is a blocker. A foreign holder means wait, coordinate, or review
its existing work; a holder marked `own: true` permits this checkout to continue.
For Local markdown or GitLab, use that tracker's ownership evidence and inspect
local sessions and worktrees instead. These are manual workflow fallbacks, not
GitHub holder lookups or chain-supported tracker backends. If ownership remains
unclear, stop for coordination before writing.

For an in-progress merge, rebase, or cherry-pick, inspect the operation and both
sides' intent before editing conflicts. Preserve unrelated work, resolve and
stage only the operation's paths, then use that operation's continue command.
For a diverged remote branch, fetch and inspect both heads, then reconcile on the
current branch without rewriting published history. A required force push,
missing authority, or unresolved intent is a human boundary, not permission to
guess. Validate the resolved tree before continuing to review.

Call the Skill tool with "tdd" where possible, at pre-agreed seams.

Run the repository's documented feedback loops. Use focused checks during
implementation and run the applicable full gate once before recording.

## Record the implementation

Commit only the intended work to the current branch before review, so the review
can name a stable candidate. Preserve unrelated staged and unstaged changes.
Record the full candidate SHA, scope and exact validation results in the
configured ticket's evidence comment; state that the candidate is local until
publication. If there is no ticket, return this evidence to the user. On a tracked
implementation, leave the ticket open for the configured acceptance boundary.

Once done, call the Skill tool with "code-review", passing the candidate SHA,
the resolved starting base or user-supplied fixed point, and the spec or ticket.
Review findings require a human invocation of this user-only skill. A clean
review recommends `/push`; publication belongs to that skill, not this one.