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

Before writing on a tracked ticket, read the tracker instructions (`docs/agents/issue-tracker.md`)
and check its holders. If a tracked ticket requires missing project tracker
configuration, CLI tooling or authentication, report that real prerequisite rather
than installing another skill. For GitHub, set `IMPLEMENT_SKILL_DIR` to this loaded
`implement` skill directory and run
`python3 "$IMPLEMENT_SKILL_DIR/scripts/target-holders.py" --target <ticket>`
from the caller's checkout (never walk out of this skill package or fall back to
a personal or repository copy). Stop with a clear diagnosis if the packaged helper
is missing, drifted or fails, or if a foreign holder exists.
An `own: true` holder is not a blocker. For GitLab or local Markdown, check
tracker ownership and local worktrees. Stop if ownership is unclear.

For an active merge, rebase, or cherry-pick, inspect both sides' intent.
Preserve unrelated work. Stage only the resolution before running the
operation's continue command. Reconcile divergence without rewriting published
history. Stop if the resolution needs a decision or force-push authority.

Read and follow the packaged TDD procedure in [references/tdd/procedure.md](./references/tdd/procedure.md)
(with [tests.md](./references/tdd/tests.md) and [mocking.md](./references/tdd/mocking.md))
where possible, at pre-agreed seams; or Call the Skill tool with "tdd" when
installed separately. Do not require or install `/tdd`.

Run focused tests and type checks during implementation. Run the repository's
applicable full feedback loops before you record the candidate.

## Record and review the implementation

Commit only the intended work to the current branch. Record the full candidate
SHA, scope, and validation results on the ticket (including the clean-review
receipt from [scripts/review-clean-record.py](./scripts/review-clean-record.py)
once review passes). If there is no ticket, return that evidence to the user.
Mark local commits unpublished. Leave the ticket open for the configured
acceptance boundary.

Read and follow the packaged two-axis review procedure in
[references/code-review.md](./references/code-review.md) (or Call the Skill tool
with "code-review" when installed separately; do not require or install
`/code-review`). Pass the starting SHA, candidate SHA,
and originating ticket, spec, or scoped user brief. Fix in-scope findings,
validate and commit the fixes, then review the new head. Stop if a blocker
remains, the review is incomplete, or its verdict does not cover the current HEAD.

## Publish the reviewed candidate

When both review axes are clean for the current HEAD, if the user authorized
publication: call the Skill tool with "push" when `/push` is installed, or push
that exact reviewed SHA (`git push <remote> <reviewed-sha>:<branch>`) and
resolve any applicable pull request using
[references/pr-template.md](./references/pr-template.md) without requiring
`/push` or `/pr` to be installed. Pass the reviewed SHA, destination,
validation results, and any ticket. Do not publish a different commit. If
publication is not authorized, report the reviewed candidate as unpublished and
name `/push` as an optional next task.
