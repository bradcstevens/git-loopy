Quickstart:

```bash
npx skills add bradcstevens/git-loopy-skills --skill=setup-git-loopy-skills
```

```bash
npx skills update setup-git-loopy-skills
```

[Source](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/setup-git-loopy-skills)

## What it does

`setup-git-loopy-skills` configures one repository's issue tracker, label
vocabulary, and domain-document layout. It explores first, presents a draft,
and waits for human approval before writing. It preserves surrounding instructions
and local configuration on re-runs.

## Prerequisites and discovery

Run it in the repository to configure. The bundled `discover-skills.py` reads
project `.github/skills` and `.agents/skills`,
`${COPILOT_HOME:-$HOME/.copilot}/skills`, user `.agents/skills`, and sibling skills.
The runtime's available-skills list also covers plugin-provided skills.
A folder counts only when it contains `SKILL.md`; missing dependencies are
reported rather than installed. Sibling discovery uses the invoked installation
path, preserving symlinks so an uninstalled source-clone companion is not counted.

Configuration is separate from chain readiness. Setup does not install skills,
scaffold hooks, launch git-loopy, or establish that a Planner supports your tracker.
Its bundled scripts support existing hooks, worktree ownership checks, and
exact-head review records.

## Live session scan

Run the bundled scanner to report live Copilot CLI sessions:

```bash
python3 skills/setup-git-loopy-skills/scripts/sessions.py scan
```

A session is live when its `inuse.<pid>.lock` names a running `copilot`
process. Its `workspace.yaml` places it at its launch worktree. It also
appears in every worktree whose `.git-loopy/worktree-owner` marker matches
that pid and its UTC process start time. The current `inuse` lock identifies
the session when one process has hosted successive sessions.

Each `worktrees[]` entry lists session ids in `sessions`. Look them up by
`session_id` in the top-level `sessions` list for `name`, `pid`, `branch`,
`self`, `chain_targets`, and `status`. A session's `owned_worktrees` lists
its marker-confirmed worktrees. Its existing `worktree` and `branch` fields
still describe its launch placement, or are null if it launched outside
this repository. Dead, reused, or malformed owner identities add no
placement.

By default, each scan appends to `.git-loopy/next/sessions.jsonl` at the
primary repository root, shared by its worktrees. This retained runtime
path does not require the retired `/next` skill. Each log line contains
`sessions`, `new`, and `ended`, but no `worktrees`. The next scan compares
against the previous line: reported sessions have `status` set to `new`
or `continuing`, and sessions gone since then appear in `ended`.
`self: true` identifies the invoking `COPILOT_AGENT_SESSION_ID`.
Pass `--no-record` to report without appending to the log.

## Decisions and confirmations

| Decision | Proposal | Human checkpoint |
| --- | --- | --- |
| Tracker | Match the remote, otherwise offer local markdown | Confirm the tracker and exact target repository |
| Labels | Keep five canonical role names | Ask if a tracker consumer is installed; collect overrides on request |
| Domain layout | Single-context glossary and ADR directory | Ask about multi-context only when the codebase has several contexts |
| Publication | Preview config, instruction block, migrations, and missing labels | Approve the exact writes before they occur |

Tracker consumers include `triage`, `to-spec`, `to-tickets`, and `wayfinder`.
Planning needs label configuration even when `/triage` is absent.

GitHub and GitLab require a reachable, confirmed project. Local markdown needs
no remote and uses `.scratch/<feature>/spec.md` plus one file per implementation
ticket under `.scratch/<feature>/issues/`.

For another tracker, describe read, create, comment, state/label, parent, blocking,
and frontier operations. Mark unsupported capabilities and agree on explicit
fallbacks. Prose instructions configure these skills; they do not add a git-loopy
tracker adapter. Native parentage and blocking are separate capabilities.

## Outputs

| Artifact | Location |
| --- | --- |
| Tracker operations and limits | `docs/agents/issue-tracker.md` |
| Domain layout and consumer rules | `docs/agents/domain.md` |
| Label mapping, when a tracker consumer is installed | `docs/agents/triage-labels.md` |
| Configuration pointers | One approved `## Agent skills` block in a harness-read instruction file |

Prefer an existing `.github/copilot-instructions.md`, otherwise `AGENTS.md`.
When neither exists, the human chooses which harness-read file to create.
Existing `CLAUDE.md` is an option only for a harness that reads it.

Domain docs are lazy: `/domain-modeling` creates a glossary when the first term
resolves and an ADR only for a qualifying decision. Empty domain files are not
setup outputs. Setup finishes by reading back its output and returning exact
repository-relative paths, missing dependencies, and unsupported operations.

## Common questions

**Does it create labels?**

After approval, GitHub/GitLab setup lists existing names with pagination and
creates only missing configured labels: the five mapped roles, fixed assertions,
and seven task types. It preserves existing colors and descriptions, and reports
listing or creation failures. Local markdown records vocabulary without remote
writes. `wayfinder:` labels are separate and must be approved before charting.

**What happens to legacy `CONTEXT.md` or `CONTEXT-MAP.md`?**

Setup previews moves to `GLOSSARY.md` / `GLOSSARY-MAP.md`, including per-context
references. Tracked sources use `git mv` only when destinations are absent;
untracked sources need an explicit move. Collisions preserve both files for
human resolution. Declined migrations leave files in place and configure their
actual paths.

**Can I re-run it?**

Yes. Re-run to preview refreshed templates or switch trackers, preserving local
customizations. Normal edits can be made directly in `docs/agents/*.md`.
No user-level or global configuration is changed.

**Does configuration make every tracker compatible with git-loopy?**

No. Confirm support in the installed Planner before handing it an issue URL or
local path. Unsupported capabilities and API errors are distinct: a permission
failure is a blocker, not permission to silently use body links.

## It's working if

- The instruction file points at the written configuration exactly once.
- Planning has mapped labels even without `/triage`.
- Existing instructions, labels, and glossary files remain intact.
- The completion report identifies the config artifacts and remaining limits.
- No skill file, installation, hook, or global configuration changed.

## Retained chain and sweep utilities

The retired router's utilities ship in `skills/setup-git-loopy-skills/scripts/`;
this does not restore `/next` or automatic routing.

`sweep.sh --remove` first calls `chain.sh recover --ledger <ledger>` with
`CHAIN_RESERVATION_STALE_SECONDS` (300 when unset or empty). Recovery owns parent
liveness, the unbound age backstop and interrupted transaction rollback. Its result
is reported unchanged as `recovered`; warnings pass through on stderr. A report
without `--remove` does not recover anything. A missing ledger is harmless.

Recovery closes reclaimed rows and releases their slots, but removes a worktree
only when it is clean and `sweep.sh --judge PATH` reports no unique work or holder.
The shared judge protects detached commits outside every ref, staged changes in
vanished registrations, unfinished operations, submodule repositories,
per-worktree refs and nested worktrees. It checks holders before recovery can
remove anything, not only after delegation returns. Failed inspections retain
the worktree. After the holder listing, the judge re-reads registration, checkout
identity/status, HEAD, safety records and containment before returning a verdict.
A changed registration, moved HEAD or reappeared directory refuses removal;
uncertain inspections fail closed. This includes a vanished worktree's staged
index. The judge does not re-acquire recovery's ledger lock or count its own open
reservation as a competing owner.
A completed reservation remains `chain.sh complete`'s responsibility,
inside its ledger lock; completion keeps its existing clean-only removal rule.
`chain.sh complete` and `chain.sh recover` dispatch to the bundled Python modules
using `CHAIN_PYTHON` (Python 3.9 or newer, standard library only). They share the
ledger lock and pending-transaction rollback with the remaining Bash commands.
Cleanup failures retain the worktree without preventing slot release; an
interrupted owner-record write releases its newly created ledger lock.
Both commands handle SIGINT and SIGTERM from repository discovery through result
output with exit status 130. Ownership updates and cleanup defer these signals
until marker restoration, temporary-file cleanup and lock release can finish.
Marker unlink and temporary-file allocation transfer cleanup responsibility
before signals are unmasked, so interruption cannot strand either handoff.
Recovery-guard creation and owner publication roll back partial acquisition under
the stable advisory guard, including synchronous I/O failures. Ledger rollback
precedes recovery-guard release, and cleanup ownership transfers before signals
are unmasked. Advisory-lock attempts remain nonblocking, and `reenter` keeps its
bounded `ledger-busy` path and deferred-owner reuse.

After recovery, the sweep lists worktrees again. An open ledger row or a pending
transaction record makes a worktree `ledger-owned`, including another spelling
of the same existing directory. Another spelling of a vanished directory cannot
be matched by filesystem identity, so use git's registered spelling. Dirty,
held, locked and unique work still refuse removal. A branch stays
`in-another-worktree` while a registered twin uses it; a twin is another worktree
on the same branch, as `git worktree add --force` permits. A twin that was not
removed but is no longer registered keeps the branch as `twin-not-removed`.
Branch removal requires remote merge evidence at the exact local tip, not ancestry.

For each removal or vanished-registration cleanup, the sweep holds the shared
ledger lock from its final ownership check through Git's removal and any marker
restoration. An in-place reserve/bind cannot publish ownership in that interval.
The final holder listing runs after lock acquisition, not before a potentially
unbounded wait. Checkout identity, status, registrations and safety records are
then re-read under the lock after that listing. A holder found there is retained;
an uncertain inspection retains the worktree with `inspection-errors`.
Recovery runs before these critical sections; `--judge` does not acquire the
ledger lock, so recovery's judge call cannot recursively lock the same ledger.
Branch lookups run after release. With no ledger, removal creates only the lock's
parent directory and guard bookkeeping, not a ledger row or ledger file.

Vanished registrations are removed individually, never with repository-wide
`git worktree prune`. Rollback may force-remove only the worktree its transaction
created, without consulting the judge; when its directory is gone, its registration
must still be on that transaction's own branch. A detached or differently branched
registration is a bystander and stays untouched.

These are deliberate ADR-0010 safety amendments from #56: recovery can report
additional `retained_worktrees`; completion and recovery retain vanished worktrees
whose registrations cannot be removed; a failed rollback keeps its pending record
and fails instead of forgetting the transaction. Usage, flags and environment
variables remain unchanged. The unbound age backstop can still close a live
reservation's row; holder checks protect its directory, not its capacity slot.
Ignored files, HEAD-reflog-only commits and changes hidden by index flags remain
outside the clean/unique-work guarantee.

Recovery-lock stale inspection, ownership publication and release are serialized
by a local advisory file lock. The empty `.recovery.guard` file remains in place
so contenders always lock the same inode; it is not an ownership marker.
This prevents a stale reader from removing a successor's recovery lock.
This additional on-disk bookkeeping is an ADR-0010 safety amendment; existing
ledger and owner formats remain unchanged. Both Bash and Python writers use the
guard, with nonblocking acquisition preserving the hook's `ledger-busy` deadline.
Release is also nonblocking: a busy guard leaves the recovery owner marker intact
rather than waiting or deleting without serialization. The same owner can reuse
that marker on a retry when its PID and valid start timestamp match exactly;
other writers retain the normal liveness and stale-owner checks.
Concurrent callers must reap exited children: a zombie still appears live to
those checks and can keep its deferred recovery marker until reaped.
Do not mix older runtime copies that lack this guard with updated writers on one
ledger. The guard requires local POSIX advisory-lock semantics.

## Where it fits

Setup supplies configuration to [triage](./triage.md), [wayfinder](./wayfinder.md),
[to-spec](./to-spec.md), and [to-tickets](./to-tickets.md).
[domain-modeling](./domain-modeling.md) later fills the configured glossary and
ADR layout as decisions resolve.
