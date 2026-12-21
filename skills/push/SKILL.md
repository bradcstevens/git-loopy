---
name: push
description: Publish current work by staging intended changes, committing, pushing, and opening a pull request when needed.
model: gpt-6.2-sol
effort: low
context: 272K
disable-model-invocation: false
---

# Publish the Current Work

A user request to publish authorizes publication of the work in scope. A model
invocation must not grant missing publication authority. If the user did not
authorize publication, stop before staging or committing. Honor the user's
commit message, remote, base branch, and pull-request preferences. Preserve
unrelated worktree changes.

## 1. Establish the publication state

Inspect:

- `git status --short`
- staged and unstaged diffs
- the current branch and upstream
- configured remotes and the remote default branch
- commits ahead of the upstream

A detached `HEAD` needs a user-selected branch before publication. For an active
merge, rebase, or cherry-pick conflict, stop and recommend a separate `/implement`
run. Name the branch and the conflicted operation. Review the resolved head before
publication.

This step is complete when the intended paths, branch, remote, upstream state,
and existing local commits are known.

## 2. Gate on validation

Reuse successful validation from the current session when it still covers the
current diff. If the work changed afterward, run the smallest existing tests,
checks, or build commands that cover it. Resolve failures before publication.

This step is complete when the exact work being published has current passing
validation, or consists only of documentation with no repository-specific docs
check.

For a reviewed-head handoff, require the full clean review SHA and compare it
to HEAD. If they differ, stop and recommend a fresh review. If unrelated edits
can affect validation, validate the reviewed SHA in a clean worktree.
If the SHAs match, skip staging and committing. Report unrelated changes and
leave them untouched. Continue at step 5 after validation.

## 3. Stage exactly the intended change

Stage explicit in-scope paths with `git add -- <paths>`. Use `git add -A` only
when every dirty path belongs to this work. Inspect `git diff --cached` and
`git status --short` after staging, including untracked files and accidental
credentials.

This step is complete when the index contains all and only the intended change;
unrelated worktree changes remain unstaged.

## 4. Create the commit

When the index is non-empty, derive a concise commit message from the staged diff
and recent repository history, while honoring user-supplied wording and required
trailers. Let commit hooks run and resolve their failures.

When the index is empty, continue if the branch has unpublished commits or an
already-pushed non-default head still needs its PR created or updated.
Otherwise report that there is nothing to publish.

This step is complete when `HEAD` contains the intended change, the index is
clear of it, and any remaining worktree diff is identified as unrelated.

A standalone user-requested push may publish unreviewed work, but must label
it unreviewed and carry no clean-review claim.

## 5. Push the branch

For a reviewed candidate, check HEAD against the reviewed SHA again immediately
before pushing. If it differs, stop and recommend a fresh review. Push the
reviewed SHA itself to the intended remote branch with a normal fast-forward
push. Do not use a moving branch ref as the source. If the local branch needs
an upstream, set it to the published branch after the push succeeds.

For a standalone push, use a normal fast-forward push:

- Existing upstream: `git push`
- No upstream: choose the configured remote, preferring `origin`, then run
  `git push -u <remote> <branch>`

With no configured remote, report the publication blocker. With multiple remotes
and no upstream or `origin`, ask the user to choose the destination.

If the remote rejects the push, fetch and report the divergence while leaving
history intact. A force push requires separate, explicit user approval.

This step is complete when the remote branch resolves to the local `HEAD`.

## 6. Resolve the pull request

For a GitHub remote on a non-default branch, use `gh` to find an open pull
request for the branch and read its current body if one exists. A default-branch
push or non-GitHub remote makes a pull request inapplicable.

Follow the packaged PR body template in [references/pr-template.md](./references/pr-template.md)
(or Call the Skill tool with "pr" when installed separately; do not require or
install `/pr`) when creating or updating an applicable pull request's body. Use
the full commit range against the PR's base (the remote default branch for a new
PR), validation results, relevant tickets, and any existing body as context.
Write its Summary, Evidence, and Merge Danger sections, preserving relevant
human-authored context and repository-required information.

Keep the chain's evidence inside that three-section body:

- Under `## Summary`, include a separate `Closes #<n>` reference for
  every issue the branch resolves, not just the current ticket. Reconcile the
  existing body, commit messages, and tickets; preserve valid closing references
  on updates. Do not claim to close issues the branch only mentions or partially
  addresses. Use `Closes owner/repo#<n>` for issues in another repository.
- Under `## Evidence`, retain the validation results from step 2: exact commands
  and outcomes for the published head, alongside concrete before-and-after
  evidence. Do not invent a failing run, screenshot, or result; state plainly
  when before evidence was not captured.

Create the PR with `gh pr create --body-file <path>` against the remote default
branch, deriving its title from the commit range and honoring user preferences.
For an existing PR, update its body with `gh pr edit <number> --body-file <path>`;
do not just return the old URL. Read the saved body and `headRefOid` back with
`gh pr view --json body,headRefOid`. Confirm the closing references and validation
results survived and the PR still names the published head. If the head moved,
report that change without recording stale publication evidence.

This step is complete when the pull-request URL and updated body are verified
or its inapplicability is established.

## 7. Report the durable result

Report the commit SHA and subject, remote branch, pull-request URL or status, and
any unrelated changes left in the worktree.

Publication is complete only when the remote branch matches local `HEAD` and the
pull-request requirement is resolved.

## 8. Record the head

Publishing a head is a durable workflow transition. Record it so the next session — human or
agent — reads the same answer you did.

**Only record once step 7's durable result exists.** The remote branch must already resolve
to the head you are recording, and the pull request must already exist; recording an intent
rather than a result would tell a successor about work that never landed. Post one short
evidence comment on the ticket (`gh issue comment <ticket-issue> --body "..."`) naming the
candidate head SHA and, if applicable, the pull request.

A **default-branch** publication has no pull request and therefore no merge boundary: the
head is already integrated, so there is nothing further to record beyond the ticket's own
lifecycle. Everything below is for a non-default branch.

### The head is published

The successor is a human's: merging is a judgement about whether this change should be in
the default branch, and nothing here makes that unattended. Say plainly in the ticket comment
that pull request `<pull-request>` at head `<candidate-head>` is ready for a human to review
and merge into `<default-branch>`.

If the branch moves afterwards, that comment is stale — the head a human agreed to review is
no longer the head that would be merged. Publish the new head through steps 1–7 again and
leave a fresh comment rather than relying on the old one.

### The remote rejected the publication

A divergence is durable git evidence, and it names its own resolver: recommend
`/implement` (HITL), naming the divergence and both heads, to reconcile `<branch-name>`
with the remote head. Never force-push around it. The resolved head goes through
`/code-review` before returning here for publication.

### The publication needs authority you do not have

A protected branch, a missing scope, an expired login, a required MFA challenge, a secret you
were never given, or any consent prompt is an **authority boundary**, not a failure to retry.
Unattended execution never answers one: stop, and, only if tracker access still works, post a ticket comment stating plainly what
privilege is missing (e.g. a login, MFA challenge, missing secret, consent prompt, or a
branch-protection scope you do not hold) and why the publication needs it, so a human can
either grant it or publish the change themselves.

### Cleanup

Publication alone never grants implicit merge or deletion authority:

- **Merge only when separately authorized.** Merge the pull request into the default branch (`gh pr merge <number>` without `--admin`) only when the user explicitly requested merging in this session and merge evidence is satisfied (head still matches `<candidate-head>`, required checks pass, and any required clean-review record is present), or when an authorized workflow gate explicitly delegates that merge. Otherwise leave the pull request open for a human to review and merge as recorded above.
- **Session-owned cleanup only.** When a merge completes in this session (or the user explicitly asks to clean up after a verified merged pull request), remove only clean, unheld branches and worktrees created by this session whose commits are verified merged into the default branch and that contain no unrelated changes. Never force-delete (`git branch -D` or `git worktree remove --force`), never delete `main` or the active checked-out worktree, and preserve dirty, unmerged, held, or unowned branches and worktrees untouched.

