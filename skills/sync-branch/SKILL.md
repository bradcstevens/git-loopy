---
name: sync-branch
description: Synchronize the current branch with its upstream, keeping every local change and commit.
model: claude-sonnet-5.5
effort: medium
context: 200K
disable-model-invocation: true
---

# Synchronize the Current Branch

Bring the current branch and its upstream to the same commit. This skill is
explicitly user-invoked, not an automatic successor. Keep every local change
and commit recoverable. Never force-push, discard changes, skip commits, or
rewrite published history.

Each **checkpoint** pauses for the user's answer. Use `ask_user` if available;
otherwise report the question and stop. Unattended execution cannot supply
consent. Invocation authorizes this sync, not unrelated commits, another
branch's publication, a PR merge, or bypassing repository review rules.

Before each mutation, recheck the branch, HEAD, operation and worktree against
the recorded state. Unexpected concurrent changes are a checkpoint, not work
to absorb. On an early stop, use only the restoration part of step 5 when safe;
do not perform more network operations or reconciliation after that stop.

## 1. Read the starting state

Inspect:

- `git status --porcelain=v2 --branch --untracked-files=all`
- the current branch and its upstream (`git rev-parse --abbrev-ref '@{u}'`)
- the upstream's configured remote and full branch ref, fetch and push URLs,
  and any separate push destination
- any in-progress merge, rebase, cherry-pick, or revert
- `git stash list`

Record the starting `HEAD` SHA as the **recovery point** and show it to the user.
Keep the original upstream SHA and the staged/unstaged diffs and untracked-file
inventory for verification. Do not expose sensitive file contents in reports.

Checkpoints:

- A detached `HEAD`, or a branch with no upstream: ask which branch and
  upstream to sync; do not guess or silently set tracking.
- A local-only upstream, multiple push URLs, or different fetch/push
  destinations: ask the user to select the intended remote branch before moving
  anything. Re-read state after any approved configuration change.
- An in-progress operation or unmerged paths: report them and recommend
  a separate `/implement` run; sync only once it is finished.
- Uncommitted changes (staged, unstaged, or untracked): list them and ask
  whether to stash them for this sync or stop so the user can commit separately.
  `/push` also publishes and needs its own publication authority; do not invoke
  it merely to clean the worktree.

For an approved stash, use `git stash push --include-untracked -m <unique-label>`,
record the new stash's object ID, and confirm the worktree is clean. Never use an
existing stash as this run's stash. Ignored files are not included: check for
files that branch movement could overwrite and stop if their safety is unknown.
Do not delete ignored files or expand stash scope without approval.

Before moving `HEAD`, create an unused local recovery branch with
`git branch <recovery-branch> <recovery-point>`. Keep it through the final report;
never overwrite an existing ref.

This step is complete when the branch, upstream, recovery point, and clean
worktree are known, with any approved stash recorded separately.

## 2. Fetch and measure the divergence

Run `git fetch <remote>` for the selected upstream remote. An authentication,
permission, MFA, secret, or consent refusal is an authority boundary: report it
and stop, rather than retrying or changing credentials.

Confirm `git rev-parse '@{u}'` agrees with
`git ls-remote --exit-code <remote> <upstream-ref>`; a missing ref or a fetch
configuration that did not update tracking is a blocker, not "in sync".
Record this **upstream snapshot** and `git merge-base HEAD '@{u}'`.
If no merge base exists, stop; do not join unrelated histories.

Use `git rev-list --left-right --count 'HEAD...@{u}'` to count local-only and
upstream-only commits. List both sets with `git log --format='%H %s'` and the
appropriate ranges.

This step is complete when the branch is classified as **in sync**, **behind**,
**ahead**, or **diverged**, with each commit on either side named.

## 3. Reconcile

- **In sync** or **ahead**: go to step 4.
- **Behind**: `git merge --ff-only '@{u}'`.
- **Diverged**: honor the branch's rebase setting, then `pull.rebase`. With
  `false`, use `git merge --no-edit '@{u}'`. With `true` or unset, rebase only
  commits known to be unpublished:
  `git rebase --no-update-refs --reapply-cherry-picks --empty=keep '@{u}'`.
  If those commits include merges, or the setting is `merges`, also use
  `--rebase-merges`. If any local-only commit was published, or that status is
  unknown, merge instead. Remote-tracking refs alone cannot prove a commit was
  never published. A different or interactive setting is a checkpoint: ask
  which supported method to use.

Disable automatic ref updates even when `rebase.updateRefs` is configured:
the recovery branch and other local branches must keep their original tips.

Checkpoint: any conflict. Stop with the operation in progress, list the
conflicting paths and recovery/stash IDs, and ask whether to resolve in a
separate `/implement` run or abort (`git rebase --abort` or `git merge --abort`).
Do not launch a resolver or abort without the answer. A resolved candidate needs
fresh validation and `/code-review` of that exact HEAD before publication.

This step is complete when
`git merge-base --is-ancestor <upstream-snapshot> HEAD` succeeds and local work
is accounted for. After a merge or fast-forward, also require
`git merge-base --is-ancestor <recovery-point> HEAD`. After a rebase, inspect
`git range-diff <merge-base>..<recovery-point> <upstream-snapshot>..HEAD`
for every original local patch; inspect the graph and merge resolutions as well
when preserving merges. Explain any changed or empty patch rather than treating
range-diff's exit status as proof. Original commits remain on the recovery branch.
Stop if preservation cannot be established.

## 4. Push the local commits

Run the repository's applicable validation for the reconciled candidate before
publishing, and honor any exact-head review requirement. Record its full SHA.
If publication was not authorized, stop before pushing, restore via step 5, and
report the local candidate. Do not stage or commit unrelated work.

When ahead and authorized, publish only that candidate to the selected upstream
with a normal fast-forward push:
`git push --no-follow-tags --recurse-submodules=no <remote> <candidate-sha>:<upstream-ref>`.
This avoids implicit push refspecs, additional branches, tags, submodule
publication, or another configured push destination. Stop on mirror
configuration rather than widening this push.
Recheck HEAD immediately before pushing; a changed candidate needs revalidation
and any required fresh review.

Checkpoints:

- The upstream is the remote default branch or a protected branch, or protection
  cannot be determined: confirm the push with the user first. Confirmation does
  not bypass server-side protection.
- A non-fast-forward rejection: fetch and measure again once. Preserve the
  recovery branch and stash; a new candidate needs validation and any required
  review again. A second rejection goes to the user. Never force-push.
- An authentication, permission, or branch-protection refusal: report the
  missing authority and stop; do not treat it as a divergence retry.

On GitHub, follow the repository's publication rules for any applicable existing
or new PR and evidence. Use `/pr` for a body, not as permission to publish.
Do not merge a PR. This step is complete when the remote branch resolves to the
candidate, or the user declined the push and that incomplete sync is recorded.

## 5. Verify

Before returning, restore only this run's stash with
`git stash apply --index <stash-oid>`, including when publication was declined.
If an operation is still in progress, leave the stash intact and report why it
cannot yet be restored. Any stash-application failure is a checkpoint: keep the
stash, list the paths, and ask for resolution; do not apply it again or reset the
worktree.
Retain the stash until the user approves removing the verified backup.

Fetch once more, then confirm:

- `git status --porcelain=v2 --untracked-files=all` matches the original local
  changes, including staged versus unstaged state and untracked contents, or is
  clean when there were none
- `git rev-parse HEAD` equals `git rev-parse '@{u}'` and the selected remote ref
  from `git ls-remote --exit-code <remote> <upstream-ref>`

If the remote moved again, do not reconcile with restored changes present:
report the divergence as an incomplete sync and let the user choose a fresh run.
This step is complete when both checks hold, or each failure is reported with
its reason. Retained recovery refs and stash backups are intentional.

## 6. Report

Report the branch and upstream, recovery branch and SHA, stash ID and restoration
state, commits pulled in and pushed out, reconcile method, validation/review
evidence, PR status if applicable, and final local/remote SHAs. Say explicitly
whether sync is complete, declined, or blocked. Stop; do not route more work.

For recovery, inspect the retained branch in a separate worktree first.
`git reset --keep <recovery-point>` is only an optional, user-approved local
rollback after preserving current changes; it is not an undo of published
history, and it can refuse when local changes overlap. Never push a rollback
with force.
