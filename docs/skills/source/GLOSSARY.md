> **Archived.** Historical glossary imported from `bradcstevens/git-loopy-skills`
> ([`import-provenance.json`](../import-provenance.json)). Root
> [`GLOSSARY.md`](../../../GLOSSARY.md) is the single active glossary for the
> combined repository; the chain and worktree terms below are retained as
> historical reference for the archived ADR-0001..0010 series in [`../adr/`](../adr/).

# Git Loopy Skills

A set of agent skills for the engineering workflow, from a rough idea through to published work.
This glossary pins the terms the skills use about each other and about the work they route.

## Language

### Routing

**Route**:
A skill named as the action to take now.
_Avoid_: Step, stage, phase

**Gate**:
The earliest unresolved condition standing between the work and its destination. Choose a route
that clears that condition rather than following a fixed checklist.
_Avoid_: Blocker (a blocker is recorded on a ticket; a gate is derived from live state)

**AFK-safe**:
A mark on a route whose target is fully specified and needs no further human judgment.
_Avoid_: Autonomous, unattended

**HITL**:
A mark on a route that still needs a human decision. The opposite of AFK-safe.
_Avoid_: Manual, interactive

**Allowlisted route**:
A route the chain may spawn when it is AFK-safe. See the
[current allowlist](../skill-connections.md#how-control-crosses-a-boundary).

### The chain

**Chain**:
A succession of explicitly started runs with evidence recorded at each transition. Distinct
from a **loop**, which `/loop-me` defines as a recurring pattern in a person's life.
_Avoid_: Loop, pipeline, autopilot

**Chain depth**:
How many hops a single target's lineage has taken since a human last spoke. Counted per target, not
per session, so one stuck target cannot be masked by unrelated activity.

*Checkpoint boundary*:
The point where the chain stops spawning and asks a human. Reached when a route is not allowlisted,
is marked HITL, or trips a guard. It is the **checkpoint** of `/loop-me`'s vocabulary, pushed as far
right as the work allows.

**Spawn ledger**:
The per-repository record of the chain's own state — what was spawned, against which target, in
which worktree, how it ended, and how deep its lineage runs. Holds what neither the issue tracker
nor the CLI's own session records capture.
_Avoid_: Log, history

**Ledger lock**:
The directory beside the spawn ledger that serialises every read-modify-write of it. Its owner file
names the holder's process and that process's start time in UTC, so every reader judges the holder
alive or gone the same way.
_Avoid_: mutex, file lock.

**Reservation**:
A ledger row written before its run exists, claiming a concurrency slot and a worktree. It carries
the route and target but no agent identity yet, because the runtime assigns that only once the
agent starts.
_Avoid_: Placeholder, pending row

**Binding**:
Attaching the runtime-assigned agent identity to a reservation, which is what later lets a
completion payload find its row.

**Worktree marker**:
A file inside a worktree naming the process that owns it and when that process started, so a later
reader can tell a directory an agent is thinking in from one nobody will return to. Two producers
write it: a reservation, and an agent told to make its own worktree.
_Avoid_: Lock, sentinel

**Pending worktree**:
A worktree that has begun coming into existence but whose transaction has not finished. A record
beside the ledger names it before the directory exists, so an interruption that outruns cleanup
still leaves evidence of the unfinished transaction.
_Avoid_: Journal entry, temp worktree

**Reserving parent**:
The process whose death orphans a reservation — the routing session that will do the binding, not
the shell that invokes the chain script and exits with the command. A reservation records its
process identity so liveness can be checked later.
_Avoid_: Caller, spawner

**Orphaned reservation**:
A reservation that never got bound, because the spawn failed or its parent died in between. It
holds a slot no agent will ever release, so `chain.sh recover` reclaims it once its reserving parent
is gone or the stale timeout passes.
_Avoid_: Stale row, dangling row

**Completed chain reservation**:
A ledger row whose run has finished and whose slot `chain.sh complete` has released inside the ledger
lock. Its worktree is removed only when clean; otherwise it becomes a **retained worktree**.

**Tracker-failed completion**:
A completed run whose tracker lookup did not answer, recorded apart from `no-evidence`. Its cause is
kept; a transient failure leaves the target retryable, while a permanent one halts it.

*Abandoned run*:
A bound reservation whose reserving parent ended before the run completed. `chain.sh recover`
reclaims it only once that parent is proven gone, never on age alone. A legacy row whose parent
identity cannot be evaluated has no proof to wait for, so it is reclaimed once it is stale.

**In flight**:
A target held by an active bound run, where routing a second agent would duplicate or corrupt the
work. A binding whose reserving parent is gone is an **abandoned run**, not in flight.

**Canonical target**:
The one identity every spelling of a workstream's target resolves to before a guard compares it:
`15`, `issue-15`, and a pull request number that closes issue 15 are all `issue-15`. A row written
under an older spelling is resolved on read rather than rewritten.

### Worktrees and sweeping

**Stale worktree**:
A working directory whose work is finished or abandoned and which no live process holds. Distinct
from an **orphaned reservation**, which is a ledger row holding a concurrency slot: a stale worktree
is a directory, it may come from a producer no ledger tracks, and it holds nothing but disk.
_Avoid_: Dead worktree, leftover

**Retained worktree**:
A worktree `chain.sh` did not remove when completing or reclaiming its row, because it has
uncommitted changes, cannot be inspected, or cannot be removed, or, when reclaiming, because the
sweeper judges that it contains work that exists nowhere else or has a live holder. Its row is
closed, so it holds no slot and is no longer the chain's to reclaim.

**Held**:
Said of a worktree a live process is using at the moment it is looked at. Weak evidence on its own,
because an agent's worktree is unheld between commands while the model thinks.
_Avoid_: Busy, locked, in use

**Marked**:
Said of a worktree carrying a worktree marker, whichever producer wrote it — the process that
created the directory, or the sweeper after corroboration.

**Vouched**:
Said of a worktree something answers for: it is marked and the process named is gone. Unvouched is
the absence of that, and earns a report rather than a removal.
_Avoid_: Verified, confirmed, approved

**Sweep**:
One pass over every worktree, classifying each as held, marked, or unvouched. Corroboration is
counted in sweeps rather than elapsed time, because a directory unchanged across two of them is
evidence about that directory, where an idle timer is only a guess about how long an agent thinks.
_Avoid_: Scan, cleanup run

**Observation ledger**:
The sweeper's own durable record of what each sweep saw in each unvouched directory. Separate from
the spawn ledger because it holds directories nobody claims, where that one holds runs the chain
owns.
_Avoid_: Sweep log, history

### The merge boundary

**Merge boundary**:
The gate between a published candidate and the default branch. In the skill workflow, a human
owns this gate.
_Avoid_: Ship, land

**Merge evidence**:
A mergeable published head with a matching clean-review record and passing required checks.
It is evidence for the merge boundary, not permission to cross it.
_Avoid_: Approval, sign-off (an approval is one possible input, not the whole set)

**Route request**:
An `agentStop` block asking the parent to report finished runs without starting new work. It
remains a request until the following `stop_hook_active` turn confirms it. One request covers
the complete routable batch. A request is owed only to the session that launched the run, the row's
`session_id`: no other session, subagent included, is blocked for it or confirms it (ADR-0009).
`sessionId` is optional: an anonymous stop, or a row with no owner, remains routable and
confirmable by any session.
_Avoid_: Re-entry (the mechanism), routed (the confirmed fact)

### Connection kinds

The kinds of edge one skill can have to another. See `docs/skill-connections.md`.

**Routes to**:
Names the next owner and target. The next owner may start in the same conversation or in fresh context.

*Runs inside*:
Nested in the caller's session, owning no transition and recording nothing of its own.

**Publishes to**:
Leaves a durable evidence comment that a later session reads back.

*Reads config from*:
Depends on files another skill wrote.

**Spawns**:
Starts a subagent that runs concurrently inside the caller's session, yet owns its transition and
publishes its own evidence. It is nested like **runs inside** but records like **routes to**, which
is why neither of those kinds describes it.

**Evidence comment**:
The durable comment a skill leaves on the ticket it acted on, gisting what it did and naming the
skill that succeeds it. It is how state crosses between runs, so a run that publishes none is
indistinguishable from one that failed.
