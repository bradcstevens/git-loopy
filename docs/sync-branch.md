Quickstart:

```bash
npx skills add bradcstevens/git-loopy-skills --skill=sync-branch
```

```text
/sync-branch
```

[Skill source](../skills/sync-branch/SKILL.md)

## What it does

`sync-branch` brings the current branch and its upstream to the same commit. It
reads the worktree and branch state, fetches, reconciles any divergence, pushes
local commits with a normal fast-forward push to that exact upstream ref, and
verifies that `HEAD`, the tracking ref, and the remote agree.
The push excludes automatic tag and submodule publication and does not use a
configured refspec for another branch.

Every local change and commit survives. The skill records the starting `HEAD` as
a recovery point and retains a local recovery branch before it moves anything.
Original commits remain recoverable even after an unpublished-commit rebase.
It restores the staged, unstaged and untracked work you approved stashing.

## When to reach for it

Type `/sync-branch` when a branch has fallen behind, has unpushed commits, or has
diverged from its upstream. It is user-invoked only, not an automatic successor.
It does not authorize unrelated publication, a PR merge, or skipping the
repository's validation and exact-head review requirements.

## Where it stops to ask

- Uncommitted changes: approve a stash, or stop to commit separately.
  [push](./push.md) also publishes; it is not an automatic worktree cleanup.
- A detached `HEAD`, no upstream, or an ambiguous fetch/push destination.
- An in-progress merge, rebase, cherry-pick, or revert, or a conflict during the
  sync: choose a separate [implement](./implement.md) run or an abort.
  Resolved candidates need fresh validation and exact-head review.
- A push to the default or a protected branch, a repeated push rejection, or a
  missing permission. If the checkpoint cannot ask you, it stops.

## Common questions

**Rebase or merge?** A diverged branch follows the repository's `pull.rebase`
setting (with a branch-specific setting taking precedence): rebase known
unpublished commits when it is `true` or unset, merge when it is `false`.
Rebases preserve merges where needed, retain empty patches, and disable automatic
ref updates so the recovery branch and other local branches keep their tips. Published
commits, or unknown publication status, require a merge instead. Interactive
or unsupported settings need your choice.

**Will it force-push?** No. The remote's history is only ever extended.

**How do I undo it?** `git reset --keep <recovery-point>` returns the branch to
where it started only after you approve and preserve current changes. It may
refuse overlapping changes, and it does not undo a push. Prefer inspecting the
retained recovery branch in another worktree first.

**What happens to my stashes?** Existing stashes are untouched. The skill
records its own stash ID and restores it with `git stash apply --index`, not an
unqualified pop. It retains that backup until you approve removal. Conflicts
stop the sync with the backup intact; ignored files need separate care.

**What if the remote moves?** One non-fast-forward rejection permits a fresh
fetch and reconciliation, with validation/review renewed for the new candidate.
Authentication and protection failures stop immediately. If the final fetch
finds new remote work after stash restoration, it reports an incomplete sync
rather than moving a dirty worktree.

## It's working if

- The final status matches your original staged, unstaged and untracked work.
- `HEAD`, `@{u}` and the selected remote branch resolve to the same SHA.
- Every original local commit is reachable from the recovery branch, and its
  work is accounted for in the reconciled candidate.
- Any declined push, unresolved conflict, failed validation or missing authority
  is reported as an incomplete sync, not success.

## Where it fits

[push](./push.md) publishes new work; `sync-branch` reconciles a branch that
already exists on both sides.
Applicable PR bodies still use [pr](./pr.md); nothing here merges a PR or
starts another task.
