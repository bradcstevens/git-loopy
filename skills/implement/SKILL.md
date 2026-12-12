---
name: implement
description: "Implement a piece of work based on a spec or set of tickets."
model: gpt-6.1-terra
effort: low
context: 272K
disable-model-invocation: true
---

Implement the work described by the user in the spec or tickets.

If the user passes a ticket reference, fetch it (and its spec, if any) from the issue tracker and state its title before starting. If the reference is ambiguous, ask.

Before writing on a tracked ticket, read the configured tracker instructions and
check its holders. For GitHub, run
`python3 <installed setup-git-loopy-skills directory>/scripts/target-holders.py --target <ticket>`
from the caller's checkout. A failed lookup or foreign holder is a blocker;
`own: true` permits continuation. For GitLab or local markdown, inspect tracker
ownership and local worktrees instead. Stop to coordinate if ownership is unclear.

For an active merge, rebase, or cherry-pick, inspect both sides' intent, preserve
unrelated work, and stage only the resolution before running the operation's continue command.
Reconcile remote divergence without rewriting published history.
If force-push authority or a decision is missing, report the blocker.

Call the Skill tool with "tdd" where possible, at pre-agreed seams.

Run the repository's documented feedback loops. Use focused tests and typechecks
during implementation, and run the applicable full gate before recording.

## Record the implementation

Commit only the intended work to the current branch. Record the full candidate SHA,
scope and validation results on the tracked ticket, or return them to the user.
Mark local commits unpublished and leave the ticket open for the configured
acceptance boundary.

Then call the Skill tool with "code-review", passing the candidate SHA, starting
base and ticket or spec. Commit and validate any in-scope fixes on top; re-review
the new head. A clean review recommends `/push`; publication belongs to that skill.
