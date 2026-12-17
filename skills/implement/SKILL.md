---
name: implement
description: "Implement a piece of work based on a spec or set of tickets."
model: gemini-4-hydrogen
effort: high
context: 983K
disable-model-invocation: false
---

Implement the work the user selected. Resolve the starting commit SHA before
making changes. Use the supplied ticket, spec, or scoped user brief for review.

If a ticket reference is ambiguous, ask before choosing a ticket. Fetch the
ticket from the configured tracker. Fetch its spec if it exists. State the
ticket title before starting.

Before writing on a tracked ticket, read the tracker instructions and check its
holders. For GitHub, run
`python3 <installed setup-git-loopy-skills directory>/scripts/target-holders.py --target <ticket>`
from the caller's checkout. Stop if the lookup fails or a foreign holder exists.
An `own: true` holder is not a blocker. For GitLab or local Markdown, check
tracker ownership and local worktrees. Stop if ownership is unclear.

For an active merge, rebase, or cherry-pick, inspect both sides' intent.
Preserve unrelated work. Stage only the resolution before running the
operation's continue command. Reconcile divergence without rewriting published
history. Stop if the resolution needs a decision or force-push authority.

Call the Skill tool with "tdd" where possible, at pre-agreed seams.

Run focused tests and type checks during implementation. Run the repository's
applicable full feedback loops before you record the candidate.

## Record and review the implementation

Commit only the intended work to the current branch. Record the full candidate
SHA, scope, and validation results on the ticket. If there is no ticket, return
that evidence to the user. Mark local commits unpublished. Leave the ticket open
for the configured acceptance boundary.

Call the Skill tool with "code-review". Pass the starting SHA, candidate SHA,
and originating ticket, spec, or scoped user brief. Fix in-scope findings,
validate and commit the fixes, then review the new head. Stop if a blocker
remains, the review is incomplete, or its verdict does not cover the current HEAD.

## Publish the reviewed candidate

When both review axes are clean for the current HEAD, call the Skill tool with
"push" if the user authorized publication. Pass the reviewed SHA, destination,
validation results, and any ticket. Do not publish a different commit. If
publication is not authorized, report the reviewed candidate as unpublished.
