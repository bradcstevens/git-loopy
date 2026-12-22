# git-loopy and Loop Engineering

**git-loopy** is the GitHub Copilot SDK framework and brand for encoding
specialized engineering knowledge into repeatable, autonomous workflows over
agentic-engineering work. **Loop engineering** is the practice of shaping that
work into explicit, reviewable units, setting guardrails and feedback loops, and
supervising autonomous execution. This glossary fixes the vocabulary shared by
the planning skills, issue tracker, Runner family, and live interface.
In this repository's Markdown, bold marks a glossary entry.

## Two-phase model

1. **Planning phase (human-led)**: One named **Planner** works with the loop
   engineer, using `/grill-with-docs` for repo and domain work or `/grill-me` for
   general planning, optionally `/prototype` or `/research` for evidence, then
   `/to-spec` and `/to-tickets` to draft one complete issue graph. The loop
   engineer approves a recorded graph revision before `/triage` mechanically
   applies its approved execution labels.
2. **Execution phase (autonomous)**: The git-loopy loop collects those triaged
   issues and, by default, works exactly one Active issue per Iteration. The loop
   engineer supervises the Run through its guardrails and Dashboard, then judges
   the completed work.

## Language

### The practice

**Loop engineering**:
The practice of encoding an engineer's or organization's specialized engineering
knowledge into repeatable workflows, then operating and improving them. It connects
human-led planning and context engineering to small triaged issues, explicit
acceptance criteria, feedback loops, guardrails, and human review so autonomous
execution stays aligned. Its unit of value is a workflow that can run hundreds of
times, not a single conversation that ends with its session.

**Loop engineer**:
The human who designs, triages, and supervises the loop. The loop engineer owns
intent, domain language, issue slicing, acceptance criteria, guardrails, and final
judgment; git-loopy owns repeatable execution.

**Planner**:
The single named, human-driven **Agent profile** that drafts a complete graph of
executable issues and native dependencies before a **Run**. Its graph is a
proposal until the **Loop engineer** approves its recorded revision; it never
turns planning documents into autonomous work.
_Avoid_: Orchestrator (deterministic runner code), decomposer, auto-decomposer.

**Reviewer**:
The independent **Agent profile** whose verdict gates closure after an Agent
finishes any result the Orchestrator would publish and close. It uses the `review`
**Task type** and its own **Routed pair**, judges the exact result on separate
**Spec** and **Standards** axes through the required `/code-review` Skill, and
returns findings to a fresh implementation Agent without charging a **Strike**
or changing the **Attempt lifecycle**.
Its session is read-only: edit tools are excluded and the same permission handler
refuses writes for it and its Subagents, recording `profile_read_only`. Reads and
the exact trusted **Feedback loops** snapshotted from `AGENTS.md` remain available.
_Avoid_: self-review, feedback-loop gate.

**Review stage**:
The pre-publication stage after serial feedback loops or Parallel Lane work and
before closure or admission to **Integration**. Parallel contributions may be
reviewed concurrently; a **Recovery** that changes code sends the changed result
through a fresh Review stage before publication, and the **Orchestrator** alone
publishes and closes an approved result. A Reviewer session that produces no
verdict uses the existing **Session outcome**, **Strike**, and **Attempt
lifecycle** accounting; a completed rejection does not. The stage is never
bypassed for route availability, latency, or resource pressure.
_Avoid_: QA, post-publication review, Integration gate.

**Review verdict**:
The head-bound judgment produced by one Review stage, recording separate Spec
and Standards outcomes, findings or approval, its ordinal, and the Reviewer
profile and route. Its closed vocabulary is **approved** or
**changes_requested**; it is durable both as a structured Run Event and as an
issue comment.
_Avoid_: review summary, annotation, test result.

**Review ref**:
The Runner-owned remote ref that makes an exact pre-publication result durable
for review. It advances only by fast-forward through remediation, is deleted
after green publication makes its commits reachable from base, and is retained
as the **Review handoff** breadcrumb otherwise.
_Avoid_: pull request, Lane branch, local review branch.

**Review handoff**:
The per-Run disposition reached when an issue's third Reviewer verdict still
requests changes. The exact rejected head and findings remain durable, the issue
stays open and ineligible for more work in that Run, and unrelated work continues.
_Avoid_: review failure, Strike, Run stop.

**Meta-engineering**:
Working on the system that builds and operates the software rather than on the
software directly. The loop engineer's leverage: an improvement to a workflow,
a prompt, a routing decision, or a feedback loop is paid back by every subsequent
**Run**, which is why evidence from a Run is fed back into the system and not only
into the branch.
_Avoid_: automation (too broad), tooling work, prompt engineering (a part, not the whole).

### The run loop

**Run**:
One invocation of the git-loopy loop, identified by a `run_id`, spanning serial
**Iterations** and/or parallel **Lane contributions** until its authorized work is
exhausted, it can take none of the work that remains, an **Automation stop** occurs, or, for a
**Runner** with no **Attempt lifecycle**, the strike limit is reached.

**Execution host**:
Where one **Lane contribution** executes. A Run selects one host; each contribution
binds to it and returns an outcome for the Run's own **Integration**. The host declares
placement, capacity, and **Isolation grade**; it does not schedule work or publish
the integrated result. A serial **Iteration** binds no host, and running the
Orchestrator inside Actions does not itself change the host's placement.
_Avoid_: Run host, Orchestrator deployment, Dashboard host.

**Host yield policy**:
The scheduling policy that makes a **Run**'s local work yield CPU to the
operator's foreground work, without constraining its foreground **Dashboard**
client. It covers the Run's Agent tools and **Integration** feedback loops,
not a CPU quota or a Lane ceiling.
_Avoid_: background mode, load budget, concurrency limit.

**Deliberate load**:
Load added on top of a command to reproduce or measure something, such as stress
loops, CPU burners or extra concurrent copies; never a declared feedback loop or
the parallelism its runner starts.
_Avoid_: test parallelism, feedback-loop load, stress test (as a blanket name).

**Survivor check**:
The **Agent**'s check before finishing and after any interrupted command for
processes its commands started that are still running, whether from
**Deliberate load** or ordinary feedback loops. It ends only attributable
survivors by PID, reports what it ended, and names on the issue any survivor it
cannot attribute.
_Avoid_: cleanup, reap, sweep.

**Isolation grade**:
The Execution host's declared isolation boundary: **workspace separation only**
(separate worktrees with the operator's authority) or **machine boundary** (a
separate machine for the contribution). These are two categories, not a
scale; placement alone never proves either.
_Avoid_: Sandbox, security score, host placement.

**Sandbox**:
GitHub Copilot's own local sandbox: the boundary around an **Agent**'s commands
under the operator's effective Copilot policy, required for local **Run** Agents
when that policy enables it. It is distinct from an **Isolation grade** and does
not contain the Runner's **Integration** feedback loops.
_Avoid_: Isolation grade, container, VM, sandbox repository (a disposable test repository).

**Agent**:
One live harness session doing work in a **Run**, bound to a single **Routed pair** for
its lifetime: a serial **Iteration**'s session, a **Lane**'s session, or a
**Recovery** session. Every Agent starts without **Agent memory**. It is the unit a **Run** has several of at once
in **Parallel mode**, and the unit an **Activity window** shows. Distinct from the
`ready-for-agent` label, which describes an issue's triage state rather than anything
live.
_Avoid_: session (the harness's word), worker, lane (a Lane is a slot, and an Agent may
outlive it).

**Agent memory**:
Anything an **Agent** could recall from an earlier issue other than what the issue
tracker and the repository's history record. In-Run Agents and their **Subagents**
have neither persistent memory nor cross-session history; the **Planner**
outside a Run is exempt, but its approved graph must record every fact
execution needs (ADR-0076).
_Avoid_: profile memory, learnings, scratchpad.

**Agent profile**:
A pinned, reusable definition of an **Agent**'s role, **Required Skills**,
**Permitted Skills**, and access, layered on shared Run instructions except
for the standalone **Planner**. One exists per **Task type**: five execution
profiles, the read-only **Reviewer**, and the human-driven Planner; repository
and personal sources cannot override them, and **Routing**, not a profile,
chooses model and reasoning effort.
_Avoid_: custom agent (the harness mechanism), persona, role, worker.

**Execution Task type**:
One of the five **Task types** whose **Agent profile** a **Run** starts as an
issue's own **Agent**: `implementation`, `bugfix`, `test`, `docs`, and `chore`,
with `implementation` the fallback when no single execution type resolves.
The other two, `planning` and `review`, belong to the **Planner** and
**Reviewer**: only a human asserts them, either excludes an agent-ready issue
even alongside an execution label, and the **Task-type classifier** and
Planner propose only execution types for autonomous work.
_Avoid_: non-executable issue (an excluded issue is still on the **Board**), runnable type.

**Subagent**:
An agent an **Agent** spawns inside its own session, on its own model. Its lifecycle —
start, finish, failure, and the totals it reports — is observable in the **Run**'s
event stream; the Subagent's generated output itself does not reach that stream. Its
reported totals are display detail, while billed **Consumption** remains sourced from
the parent stream and is never tallied a second time from the Subagent's totals.
_Avoid_: child agent, nested session, task (the launching tool's name).

**Skill**:
A named capability package whose instructions and resources an **Agent** may load
when a task matches its purpose. Its canonical name is its policy identity; when
multiple sources provide that name, git-loopy's **installed catalog** wins and the
external agent client's source precedence resolves the remaining candidates.
_Avoid_: custom instruction, tool.

**Skills project**:
The Skills, **Agent profiles** and supporting material maintained together for
git-loopy. A user can install its Skills without a **Runner**, and an operator's
**Skill catalog** can also include Skills from other sources.
_Avoid_: Skill catalog, installed catalog.

**Skill baseline**:
The exact initial enabled/disabled selection across the **Skill catalog**, copied from
an operator's external agent client when establishing the first configured
**Skill policy**. It seeds that policy but does not remain its authority. A later
project Skill policy starts from the inherited global policy unless the operator
explicitly requests another external-client sync.
_Avoid_: live mirror, source of truth.

**Installed catalog**:
The set of Skills git-loopy installs and verifies as a unit at the revision its
**Runner** requires. It is the only Skill source git-loopy reads directly for a
**Run**; neither a working copy nor a standalone installation can override it.
_Avoid_: packaged fallback, vendored skills, bundled catalog.

**Skill catalog**:
The inventory of Skills an operator may inspect and select for git-loopy, including
project, personal, plugin, built-in, and custom sources reported by the external agent
client, plus git-loopy's **installed catalog**. It is refreshed
at Run preflight to resolve each Skill name to its current source, but the external
client's enabled state has no authority after the **Skill baseline** is established.
Catalog discovery reads metadata only. Catalog membership does not load a Skill's
instructions or resources or make it available to a **Run**; the **Skill policy** does.
_Avoid_: enabled skills, runtime tools.

**Skill policy**:
The git-loopy-owned, closed-world set of Skills a **Run** may expose to its
**Agents**. A Skill that is absent from the set remains disabled even if it later
appears in a discovered location. Once established, the set changes only through an
explicit git-loopy action, not merely because another agent client's settings changed.
A project Skill policy replaces the global Skill policy; the global policy applies
only when the project has not established one. A project Skill policy is a shared
repository contract: every operator must be able to resolve each enabled Skill name.
An explicitly empty Skill policy is still a policy; absence means inheritance or the
unconfigured fallback. Any enabled name that cannot be resolved makes the **Run**
invalid without changing the saved policy. A project-sourced Skill enabled by a
project Skill policy must be versioned with the repository.
_Avoid_: Copilot settings, deny list, permission list.

**Effective Skill policy**:
The **Skill policy** selected for a **Run**, after applying that invocation's temporary
enable and disable overrides and any legacy deny guards. Conflicting overrides resolve
to disabled, and the result must still contain every **Required Skill**. It is frozen
at Run preflight for every work session and **Lane** in that Run.
_Avoid_: persisted policy, Copilot state.

**Minimal Skill policy**:
The unconfigured, non-interactive fallback comprising the union of the in-Run
**Agent profiles**' **Required Skills**. It is also the policy persisted by unattended
setup unless that setup explicitly requests an external-client import.
_Avoid_: default user policy, imported baseline.

**Required Skill**:
A Skill an **Agent profile** requires and preloads. A **Run**'s **Skill policy** must
include the union of its in-Run profiles' Required Skills, not the **Planner**'s;
Run instructions do not declare or override that set.
_Avoid_: default skill, recommended skill.

**Permitted Skill**:
A further Skill an **Agent profile** may invoke on demand only when the
**Effective Skill policy** enables it. An in-Run Agent's exposure is its
Required Skills plus that intersection, not the whole Run policy; a Required
preload is not a consulted Skill.
_Avoid_: optional preload, globally enabled Skill.

**Iteration**:
One serial cycle of the loop — collect the pool, let the agent work exactly one task,
then do commit accounting and a progress check. The serial unit by which elapsed time
and streamed output are measured and attributed. Each fresh serial work session is a
new Iteration, including a context-cutover continuation pinned to the same
**Active issue**.
_Avoid_: round, pass, tick; session as a separate accounting unit.

**Label vocabulary**:
The labels a repository's tracker must carry before a Run can do anything: the five
canonical triage roles a human triages with, plus **Parallel-safe**, **Priority**, and
the seven closed **Task type** labels. `git-loopy init`
ensures it exists, creating only what is absent and never altering a label that is
already there. The five roles take whatever strings the repository's documented
triage-label mapping gives them; the rest take the one string the runner
reads. A tracker with no `ready-for-agent` yields an empty **Pool** forever, one
with no `parallel-safe` can never engage **Parallel mode**, and one with no
`priority` ranks every eligible issue the same.
_Avoid_: tags; triage vocabulary as the name for the whole set — **Parallel-safe**,
**Priority** and the **Task type** labels are not triage roles.

**Vocabulary drift**:
The difference between the **Label vocabulary** and what a tracker actually carries.
Because `init` *ensures* rather than reconciles, and runs once, a label added to the
vocabulary afterwards never lands and a colour or description that diverges stays
diverged — in both cases silently. `git-loopy labels` reports every entry as missing,
drifted, or matched, and `--apply` writes the difference back. A renamed triage role is
neither: it resolves through the documented mapping and *is* the vocabulary under this
tracker's string. Reconciling is additive — it creates and corrects, never renames, and
a tracker label outside the vocabulary is never reported and never deleted.
_Avoid_: sync, mirror; drift as the name for a **Roster drift** (which is about models).

**Pool**:
The candidate `ready-for-agent` work discovered from the source. A serial **Iteration**
collects its own full authoritative Pool at the start of the Iteration and offers it to
the agent together in a single prompt; the agent picks one. **Rolling dispatch** instead
keeps a continuously refreshed cache of *shallow* Pool membership and re-reads one
candidate authoritatively immediately before reserving its **Lane** — membership alone is
never authority to start a **Lane contribution**. An incomplete or failed read leaves the
Pool's emptiness unknown rather than empty, in every member and on the one rule they all
ask (Wrapper contract §2.2; `sources.confirms_empty_pool` in the reference, pinned for
the family by `conformance/exit-codes.json`): where that read is the Run's whole view of
the Pool it ends the Run under `preflight_failed`, never on the exit `0` that says the
work is finished, and where the Run has already *seen* work waiting it polls for a read
that completes instead of abandoning what it can name. A **Parallel mode** Run's Pool has
two halves — **Parallel-safe** candidates and **serial-required** work — and may be
called empty only once both have been seen.
_Avoid_: batch, backlog.

**Pool exclusion**:
A `ready-for-agent` candidate the AFK-ready discriminator rejected because it is a
planning document, carries exact `task-type:planning` or `task-type:review` (Python),
or its body lacks `## What to build`, `## Acceptance criteria`, or both. The Python
reason `non_execution_task_type` ranks after `planning_document` and before missing
headings; a human retypes that issue or hands it to the **Planner**, and the Runner
never relabels it. The issue stays in the Board's Blocked column (ADR-0088).
A human deliberately
triaged the issue; only a human can fix it, so every exclusion is named to the operator
and carried as a `wrapper.pool.excluded` **Event** with its reason. A candidate the
source could not *read* is not an exclusion — it was never discriminated against.
_Avoid_: skipped, filtered, invalid issue.

**Membership read**:
A shallow, non-authoritative read of candidate work taken *during* a unit of work rather
than at its boundary, so the **Queue** reflects work that appeared after the **Pool** was
collected. It is discriminated and ordered exactly as a Pool is, but it is never authority
for anything: no **Pickup** reads it, it cannot make an issue **gone**, and it cannot
establish that the Pool is empty. It may only add rows. Its cadence is a floor, not a
period — an Orchestrator takes it on a tick it already owns, never from a second writer
([ADR-0042](docs/adr/0042-a-membership-read-keeps-the-queue-live.md)). It carries each
candidate's blockers and closing pull-request references on the one list call it already makes,
so **Parallel mode** can refuse **Lane** candidacy to a **Blocked** or **Awaiting merge** issue
without a refresh paying a round-trip per candidate — the pull requests' states cost it one
request per hundred distinct references, never one per candidate. A read that could not
determine them leaves **Readiness** unknown, exactly as an incomplete read already leaves
emptiness unknown. A refusal the same read did prove — a blocker or a closing pull request read
as open — outranks the unknown.
_Avoid_: poll, refresh, shallow pool, live pool.

**Strike**:
One **Session outcome** charged to the issue whose session it was. Every ending — silent
no-progress, timeout, crash, no more tasks, content-filtered — charges exactly one, and a session
that advanced its issue charges nothing unless the Orchestrator lost it to a timeout or crash,
which progress does not launder (**Session outcome**). In the Python Runner, a session a
terminal account refusal ended is the exception and charges none: the account failed, not the
issue, so the Run stops or pauses instead (Wrapper contract §19.1). Strikes are counted per issue, per
**Run**: what one issue spends no other issue loses. `--max-nmt-strikes` is N, the number each
issue gets, so it reads as *how many times this Run may try an issue that keeps ending badly*;
the issue is retried until it holds N and is **Skip**ped then, and the **Attempt lifecycle** is
that count's projection. Strikes are monotonic: progress refunds none, on that issue or another,
and a skipped issue is charged nothing further. The Run never stops on Strikes — a Run that has
skipped everything it could take ends as an **All-skipped Run** (ADR-0070). A **Runner** with no
**Attempt lifecycle** — today the shell and PowerShell Orchestrators, whose **Pickup** binds an
issue but keeps no count of its attempts — keeps the original accounting: a Strike per no-progress
Iteration, consecutive, reset by progress, ending the Run `stuck` at the limit. That is the line
`conformance/progress-strikes.json` forks along.
_Avoid_: failure, miss, no-progress count.

**Session outcome**:
How one **Agent**'s session ended, as data the loop keeps rather than a sentence it
logs. Five endings and the absence of one are the whole vocabulary: silent no-progress,
timeout, crash, an explicit declaration that no tasks remain, and content-filtered — and
a session that advanced its issue reached none of the three that are claims about the
work, because a commit refutes each. A timeout and a crash are facts about a session the
Orchestrator lost, which progress does not launder. Distinct from a **Strike**,
which is the Run's *accounting* of a result: each ending charges its issue one, except, in the
Python Runner, an ending a terminal account refusal caused, which charges none (Wrapper contract
§19.1), and
the ending is what says why. Distinct too from an Iteration's outcome in the Run
summary, which reports what the work produced rather than how the session finished.
_Avoid_: exit code, session status, failure reason.

**Session error**:
The structured identity of a failure the harness reported during a session — its error
type, its message, the service status code where one was reached, and where in the
session it arose — classified into a closed set of kinds: quota exhaustion, rate
limiting, authentication, bad request, transport, service fault, and unknown. It
is what lets an exhausted account be told from a session that merely produced nothing,
which a flattened string never could. Recording one implies no reaction by itself: the ending
is still attributed to the issue that happened to be in hand, unless the Python Runner's
Run-wide account control acts on a terminal refusal whose endpoint evidence identifies the
account (Wrapper contract §19.1). Content filtering is not one
of these kinds: the harness reports it as a verdict on a call it completed rather than
as a failure, so it is an ending a session reached, never an identity a failure carries.
_Avoid_: error message, failure string, exception.

**Checkpoint**:
A runner-authored commit that captures any uncommitted or untracked changes the agent
left at a serial **Iteration** or Lane-work boundary. In Serial mode it stays on the
current branch. In **Parallel mode** it stays off base: the Runner preserves it under
an issue-addressed remote ref, names it in the Run log and on the issue, and includes
that **Breadcrumb** in later briefs. A retry still starts from base, never from the
Checkpoint automatically. A failed push warns and retains the local Lane branch,
never using base as a fallback. It is close-keyword-free (never auto-closes an issue)
and does not count as Strike progress. Distinct from the agent's own commits.
_Avoid_: autosave, stash, snapshot.

### Issues and attribution

**Active issue**:
The single issue the agent is working during the current iteration, chosen by the
runner from the pool at **Pickup** and bound for the length of that work. In
**Parallel mode** each **Lane** has its own Active issue. The agent is told which
issue it is working; it does not choose.
_Avoid_: current task, current ticket.

**Path-owned issue**:
An executable issue assigned to exactly one **Language path**, whose closure may
advance only that path's **Release target**. Shared-authority gate fan-out changes
no ownership; work that intentionally changes several paths is split into linked
issues. Ownership is recorded by one `path:<key>` tracker label and is never
inferred from the files changed.
_Avoid_: multi-path issue, repository issue, inferred path.

**Working marker**:
The agent's explicit, up-front restatement of its active issue, used to attribute the
iteration's timing and streamed output to that issue in real time. Because the runner
binds the Active issue at **Pickup**, the marker confirms that binding rather than
creating it; a marker naming a different issue is a disagreement to record, not a
reassignment.

**Pickup**:
The instant the runner binds one issue to a unit of work, before that unit's agent
session begins. Because the issue is known first, pickup is where an unlabelled issue's
**Task type** is inferred, where its **Routed pair** resolves and where its **Lease** is
taken. Every unit of work has a pickup — a serial
**Iteration** as much as a **Lane** — and every pickup is carried as a
`wrapper.pickup.bound` **Event** naming which issue, why, where it sat in the order, and
the **Routing resolution** it reached. The resolution rides on that one record rather than
on a second Event, because it is settled at the same instant, for the same issue.
_Avoid_: assignment, dispatch, selection.

**Pickup skip**:
A candidate the runner walked past at **Pickup** without binding — one whose
`task-type:` label refuses to resolve a **Routed pair**, one the **Attempt lifecycle** has
already defeated this run, or one that is **Blocked** or **Awaiting merge**. Distinct from a **Pool
exclusion**, which happens at collection and is a human's mistake to fix: a skip is the
runner declining work it could not start, and it carries a `wrapper.pickup.skipped`
**Event** so that being passed over leaves a trace. An issue passed over fifty times
used to be indistinguishable from one nobody had reached yet.
_Avoid_: rejection, exclusion, deferral.

**Readiness**:
Whether nothing outside the **Run** stands between a candidate and its session: every native
tracker dependency is closed, and no open pull request will close the candidate when it merges.
A fact the tracker holds about the issue rather than about how the issue was authored: it clears
itself when the last blocker closes or the closing pull request merges or closes, with no human
touching the issue. Read one hop and never traversed further. Decided at two seams that issue no
read of their own, each from the read it was already taking: at **Pickup**, from what the
**Pool**'s collection read carried, for each candidate the serial runner reaches; and at **Lane**
candidacy, from the **Membership read**, for each candidate **Rolling dispatch** considers. Each
authoritative re-read of one candidate decides it again from its own read: a **Lane**'s own
Pickup validation, and the re-read a candidate gets when its **Routing preparation** starts.
Every read that decides it resolves the states of the pull requests it carries rather than
trusting another read's, so a merge between two reads is seen by the second.
_Avoid_: eligibility (that is the human's `ready-for-agent` assertion, settled at
collection), **Pool exclusion**, **Pickup skip** (that is what the runner *does* about
unreadiness, not the fact itself).

**Blocked**:
A candidate carrying at least one open `blocked_by` dependency. It is not admissible at
**Pickup** and is refused **Lane** candidacy outright — never reserved and never released —
stays in the **Pool** so the closure whitelist and the emptiness test still see it, and costs no
**Strike** — it was never attempted. A blocker in another repository blocks exactly as
one in this repository does. An issue blocked by *itself* is blocked, like any other;
a longer cycle is invisible at one hop and reads as an ordinary blocker.
_Avoid_: ineligible, excluded, defeated, deferred; **Unresolved readiness** (a read that
failed is not a blocker that was read); **Awaiting merge** (a pull request that will close the
candidate is not a dependency).

**Awaiting merge**:
A candidate that an open pull request will close when merged. The work already exists and waits
on a merge, so a session would only redo it. It is not admissible at **Pickup**, is refused
**Lane** candidacy exactly as a **Blocked** candidate is, stays in the **Pool**, and costs no
**Strike**. Only a pull request read as open refuses — a draft counts, and a merged or closed one
never does — and the skip names every such pull request by its full reference, so the operator
knows what to merge. Being **Blocked** outranks it: a candidate with both reports only its
blockers. It clears itself when the pull request merges and closes the issue, or closes unmerged
and leaves the candidate admissible again. A pull-request candidate is never Awaiting merge.
_Avoid_: **Blocked** (that names an open `blocked_by` dependency, and a closing pull request is
not one); **Pool exclusion** (nothing about how the issue was authored is wrong, and it stays in
the Pool); **Unresolved readiness** (a pull-request state that could not be read proves no wait);
**Already delivered** (its pull request has merged, and the issue is open anyway); in review, has
a PR.

**Already delivered**:
A candidate whose acceptance criteria already hold on the base, so a session has nothing to change.
Typically its closing pull request merged and something then reopened the issue. It is not a
**Readiness** fact, because a merged pull request never holds a candidate; only its **Agent** finds
it, in session. The Agent opens the closure as a decision for a human and records that decision
issue as the candidate's blocker, so the candidate is **Blocked** from then on, and its session
ends declaring no more tasks (ADR-0100).
_Avoid_: done, completed (both name a closed issue); **Awaiting merge** (an open pull request is
still to deliver it).

**Unresolved readiness**:
A candidate whose **Readiness** could not be read and that proved no wait. Its `blockedBy`
connection came back incomplete or with an unreadable node, or its closing pull-request
references came back incomplete or with an unreadable node, or a referenced pull request's state
could not be read — a state read that failed, or a pull request the token cannot see. It skips at
**Pickup** like a **Blocked** candidate — no Pickup may bind a candidate whose blockers or closing
pull requests it never checked — but it is *not* the same fact and may not stand in for one: a
**Blocked** candidate proved an open blocker and an **Awaiting merge** one proved an open pull
request, while this one proved nothing and may be perfectly ready. A blocker or pull request read
as open outranks it, because a fact that was read is never displaced by one that could not be. A
**Pool** that bound nothing and holds one of these is therefore neither an **All-skipped Run** nor
an **All-blocked Run**; it ends the Run the way an unread **Pool** does, as a precondition an
operator can repair, naming the candidates. One rule, asked by every Orchestrator.
_Avoid_: blocked, skipped, empty (each of those is a claim about the *work*; this is a report
about the *read*).

**Lease**:
A run's exclusive right to work one issue, taken at **Pickup**, held while its owner
stays alive, and expiring on its own if the owner stops. It names the run that holds
it, so a run that dies frees its issues without anyone intervening. Leases are what
let several runs share one tracker: an issue under another run's live Lease is not
available to this run.
_Avoid_: claim unqualified (a **Fixture claim** is a different fact, about Conformance rather than
about work), lock, reservation, hold.

**Priority**:
The axis on which an issue is worked ahead of older ones, carried as a label and read
at selection. It is orthogonal to **Task type**, which selects a **Routed pair** and
never affects order. Priority reorders work; it does not change what is eligible, and
it never lets an issue past a **Lease**. In the Python Runner's **Rolling dispatch**,
a Ready Priority **Serial-required** issue latches serial demand before new ordinary
**Lane** reservations, at startup and when discovered later. Started contributions
still drain in full, and one full refill turn still follows each serial Iteration.
A candidate Pickup would skip, or whose admission could not be read, earns no
Priority exception. Priority `parallel-safe` work stays Lane work; without a live
Pin or Ready Priority serial assertion, Lane work retains default precedence.
_Avoid_: severity, urgency, task type.

**Pin**:
One issue an operator names for one invocation (`--issue N`), worked ahead of the head
of the order and ahead of **Priority** — it outranks the label because a human said so
directly rather than in advance. Its Rolling-dispatch precedence also outranks
Priority's serial-demand peek, including when the pin's read fails.
A pin bypasses order and *nothing else*: the issue
still has to be eligible, and a pin that is not fails the invocation rather than
falling back to the order, because silently working a different issue than the one
named is worse than stopping. Under **Rolling dispatch** the pin also goes ahead of
every **Lane**: a **Serial-required** pin is the run's first serial **Iteration**, and no
Lane is reserved until it ends; a `parallel-safe` pin takes the first Lane. Lacking
`parallel-safe` decides how a pin is worked, never whether. The first **Pickup** that
reads a pin spends it, in every Runner member: it binds it, passes it over for an answer
about the pin itself (an open blocker, an open closing pull request that makes it an
**Awaiting merge** pin, a **Lease** held elsewhere, a refused task type, or an
authoritative read that finds it stale), or completes a Pool or **Membership read** that
no longer lists it. A **Serial-required** pin is also spent by the end of the serial
Iteration latched for it. A Pickup that could not read the pin leaves it live, an
**Unread Pin**, so the next Pickup promotes it again.
Once spent, an issue still open rejoins the order like any other, so an invocation binds
at most one issue as `pin`. It lasts at most
one invocation, which is why it is neither a label nor an environment variable — both are
global, and would point every concurrent run at the same issue.
_Avoid_: lock, claim, assignment, selection, priority.

**Unread Pin**:
A live **Pin** that the latest **Pickup** could not read, so it is neither bound nor spent:
a tracker read failed or came back incomplete, its **Readiness** could not be proved, or a
**Lease**, **Dynamic route** or **Lane** setup step for it did not happen. Not knowing is
never an answer about the pin, so being unread neither refuses nor spends it, and every
later Pickup promotes it again until one reads it. Under **Rolling dispatch** it keeps new
work from starting for a bounded time, then lets the order proceed behind it; a serial-only
member walks past it from the first read that failed.
_Avoid_: stalled, stuck, blocked, held or quarantined pin — **Blocked** and `stuck` name
proven facts, a **Lease** is what holds an issue, and quarantine is how **Rolling dispatch**
treats any unreadable candidate.

**Queue**:
The per-run ledger of every issue seen in any pool or **Membership read** during the run,
each carrying a status; the selectable list shown in the live interface. Distinct from the
pool, which is a single iteration's input. Each row also carries the **Routed pair** the
issue is currently priced at — the newest **Routing resolution** anyone reached for it,
which is what an issue costs *now* rather than what any one attempt spent.
_Avoid_: backlog, list.

**Status**:
An issue's lifecycle within a run: **queued** (seen, not yet worked), **active**
(being worked now — several at once in **Parallel mode**, one per **Lane**, and left the
moment a **Lane contribution**'s Lane work finishes), **parked** (finished, still holding
its Lane, waiting for review capacity or for the **Integration backlog** to admit it),
**reviewing** (its exact result is in the **Review stage**), **admitted**
(reviewed and in the Integration backlog, waiting its turn) — parked, admitted,
integrating, and recovering each show their phase age, the time since the row entered that
Status — **integrating** (being merged and gated in its **Integration stage**),
**recovering** (in **Recovery** after that merge or gate failed), **closed**
(finished and closed via a commit close-keyword), **advanced** (progressed but
not closed), **review-handoff** (three review verdicts requested changes, so the
issue remains open and ineligible for more work in this Run), **no-progress**
(worked without meaningful change), **gone** (left the Run's view without
resolution — it was seen in a pool or a **Membership read**, and a later
authoritative pool no longer lists it).

**Closed**:
The successful terminal **Status** in which the source issue has actually been
closed. It alone has a closure timestamp; **advanced**, **no-progress**, and
**review-handoff**, and **gone** are not completions.
_Avoid_: completed, ended (when the source issue remains open).

**Ending**:
The **Session outcome** one attempt on an issue reached, carried beside that issue's
**Status** rather than inside it (ADR-0075). The Python Runner reports it per issue
on `wrapper.iteration.end` and per Lane on `wrapper.contribution.end`; the Queue
shows it inline in Status. It is absent when the attempt reached none or the
member could not observe it, and never defaulted. An advance has none unless its
session timed out or crashed, which progress does not hide. Distinct from a
**Strike**, which accounts for the same ending without supplying the Queue cell.
The drill-in accounts for each attempt, oldest first, with its Routed pair,
Ending and recorded work; a Skipped issue is marked beside its defeating Ending
in its own Queue row. Shell and PowerShell emission remains owed by #732.
_Avoid_: status reason, failure reason, sub-status.

**Issue elapsed**:
The span from an issue's first activation to its **Closed** instant, including
inactive gaps between **Iterations**. Distinct from the Queue's Active duration,
which sums only time actually active.
_Avoid_: active time, waiting time.

### Leaving a run

**Stop**:
Ending a Run deliberately in two stages. Any attached client may request it; the
request is a durable record beside the Run's control artifact, so a client that dies
after writing it does not withdraw the Stop, and resending one request does not
escalate. `git-loopy stop <run-id>` is that request without a Dashboard: success is
the Run's acknowledgment of the asked stage, not a finished Run, and a wait that
elapses is unconfirmed. A second invocation is a deliberate further Stop; repeating
the printed request id is redelivery and does not escalate. It does not resume
workers. The first distinct request immediately latches a
wind-down — no new Iteration, Lane reservation, or refill starts, while every started
contribution and Integration operation finishes. A later distinct request cancels only active
agent sessions at their round boundaries after salvage; it never interrupts a publish
transaction. The Run alone announces the latch. Navigation never requests a Stop. A stopped contribution remains visible in the **Summary** and is
blameless. A third gesture does nothing: cancellation is requested rather than
awaited, the operating system supplies the only harder stop, and **Salvage** is what
makes that one safe. The Run exits with the decided non-zero `operator_stop` outcome.
_Avoid_: quit, kill, abort.

**Wind-down**:
The Run-scoped state in which no new work starts, announced on the trace so a client
attaching to a draining Run is never shown a healthy one. It has two independent axes.
Its **cause** is closed — an operator **Stop**, the **Strike** ceiling of an
**Orchestrator** that still counts Strikes Run-wide, or a spent iteration cap — and a **Pool** that simply ran out is *not* one: a Run that finished the
work it had is not winding down. Its **stage** is an ordered, non-decreasing ladder:
`drain` stops refill while started contributions finish and integrate, then `cancel`
cancels the agent sessions still running, and only an operator Stop ever reaches
`cancel`, because nothing cancels a spent cap or a Strike drain. The Run announces the
**latch** rather than the gesture that asked for it, once per transition — so a third
gesture announces nothing, and a Stop pressed during a drain already latched escalates
it rather than re-latching. An operator Stop and a spent cap are durable and never lift.
The Python Runner charges Strikes per issue and never drains on them (ADR-0070), so the
revocable Strike drain it once lifted on a green publication survives only in the
vocabulary a replayed log needs. The count of
contributions still in flight travels with it, and a serial Run's `0` is an observed
none rather than an unknown. A trace carrying no Wind-down says nothing about whether
its Run was stopped, and the `interrupted` outcome is never read as one — it also covers
a closed terminal and a dead driver.
_Avoid_: shutdown, teardown, quiescing, stopping (**Stop** is the gesture; this is the
state it latches).

**Detach**:
Disconnecting one client from a **Run** and returning its terminal to the shell,
without stopping the work or affecting other clients. Observing the Run through a
line-printer fallback is still attachment, not Detach (ADR-0058).
_Avoid_: background, minimize, Stop, line-printer fallback.

**Dashboard fault**:
A failure of the **Dashboard** view that leaves the **Run** and its outcome unchanged.
The affected client reports the fault, restores the terminal, and remains attached
through the line printer; this is not **Detach** (ADR-0058).
_Avoid_: TUI crash, renderer error, dashboard failure (as the name).

**Terminal owner**:
The sole owner of a terminal's mode state for the client process (ADR-0024, amended
by ADR-0058). It restores the captured entry state when releasing that terminal,
including a handoff or client failure; the **Run**'s lifetime does not depend on
terminal ownership.
_Avoid_: terminal manager, screen guard, teardown hook (restoration is not the
Dashboard's teardown).

**Control domain**:
The set of **Run**s a clone may name, observe, and act on — those of the invoking
worktree and of every other worktree that clone registers. It is defined by the clone,
never by the machine and never by the remote: an independent clone of the same
repository is a *different* domain, and its Runs are not addressable from here at all.
Nothing widens it. There is no machine-wide registry to consult, and no newest-Run
default, because a gesture that names no Run must reach no Run rather than the one that
happens to be on top of a listing (ADR-0058). `git-loopy runs` is the domain made
visible, and the same resolution is what **Stop** and **Attach** target through, so the
two can never disagree about which Runs exist.
_Avoid_: session list, run registry, machine scope.

**Run liveness**:
What a host can *prove* about a discovered **Run**: live, dead, or unknown. The proof is
the per-Run control artifact's advisory lock and nothing else — never a pid, a
heartbeat, nor the presence of a leftover file, since a Run that ended normally leaves
its artifacts behind on purpose. Every platform git-loopy claims owes a real answer
rather than a permanent unknown dressed as parity. Unknown is reserved for a genuine
inability to read the lock, and is not a softer dead: failing to prove a Run has
finished is never permission to control or **Sweep** its work.
_Avoid_: running/not running, status, health, heartbeat.

### The live interface

**Viewing machine**:
The machine presenting a **Run** to an operator. Its clock governs human-facing
wall-clock timestamps, independently of the **Execution host** doing the work.
Different viewers may therefore see different local times for the same recorded instant.
_Avoid_: Run host, worker host, source machine.

**Display zone**:
The Viewing machine's timezone rules applied at each displayed instant, including
historical and daylight-saving changes. It changes how an instant is shown, never
the recorded instant, elapsed duration, or event order.
_Avoid_: startup offset, stored timezone, execution timezone.

**Attach**:
Observing an existing **Run** through a client without starting or taking ownership
of its work. `git-loopy attach <run-id>` is that observation when this process did
not start the Run: it names one Run through the same resolution as **Stop** and
never guesses the newest. Attach may be repeated or concurrent: navigation belongs to each client,
while only an explicit **Stop** request crosses into the Run's lifecycle (ADR-0058).
That request lives beside the control artifact, not in it: the artifact's lock stays
the liveness oracle, and the Run — never the client — announces the Wind-down it
latches.
_Avoid_: reconnect (as a separate operation), resume (the Run did not stop).

**Dashboard**:
The single top-level screen of the live interface (no tabs): the header band, the
live **Queue**, and the run **Summary**, stacked together. Selecting a **Queue** row
and pressing enter opens that issue's **Log**.
_Avoid_: home, main view, summary view (the **Summary** is one band of it, not a
separate screen).

**Log**:
The time-ordered, timestamped record of one **Active issue**'s output — reasoning,
assistant messages, tool calls, commits, and closures — shown in the per-issue Log
view that enter opens from the **Queue**. It auto-scrolls to the latest entry.
_Avoid_: transcript (the prior code term), output, stream.

**Summary**:
The per-run accounting band of the **Dashboard**, with one row per serial
**Iteration** or parallel **Lane contribution** (**Consumption**, **Observed tokens**,
tools, skill calls, skills consulted, commits, closures, and strikes), mirrored in
the run-end table. A band of the **Dashboard**, not a separate screen. A row is cut
only when its accounting unit **finalizes**, so work still parked, integrating, or in
recovery has no partial row — except that a contribution stopped by the operator's
second Stop finalizes a visible, blameless row after its workspace is salvaged.

**Activity**:
The **Dashboard** band that holds one **Activity window** per live **Agent**, always
present below the **Queue** (between it and the **Summary**). A glance at what every
Agent is doing right now, so a run reads as active instead of appearing stuck while
issues sit **queued**; it complements, and does not replace, the per-issue **Log** that
enter opens for the full, scrollable history. The operator sizes it by dragging its
header row, or from the keyboard a row per press, and it holds two numbers rather than
one: the height that was *asked for* and the largest that currently *fits*. Only a
gesture writes the former, so a terminal that shrinks and grows again returns the band
to the operator's height; and it never grows past what leaves the **Queue** its own
three-row floor. Sized below its own three-row floor it is **Collapsed**. A band of the
**Dashboard**, not a separate screen.
_Avoid_: stream, feed.

**Collapsed**:
The **Activity** band rendering its one-line header and nothing else. A state of the
band, not its absence: it keeps that row in the **Dashboard** layout, so an operator can
always see an Activity band is there and the gesture that collapsed it has a handle to
undo it with. `a` and a bare click on the header collapse and restore, preserving the
height the operator asked for; a drag of the header past the band's three-row floor
collapses, as `shift+down` does, and dragging back out of the stub reopens the band —
where `shift+up` reopens it at that floor rather than the remembered height, because
sizing gestures state fresh intent. The controls degrade in the order **drag → click →
keys**, so a terminal that reports less than motion still has one. It
survives a terminal resize and a drill-in to a **Log**, and is in-session only — no
**Config** or **Run** state records it.
_Avoid_: hidden, closed, minimised, off.

**Activity window**:
One **Agent**'s pane within the **Activity** band: a header naming that Agent's issue,
**Task type**, **Routed pair**, **Context fill**, and live **Subagent** count, above the
Agent's own tail. It follows the newest line until the operator scrolls away from the
bottom, and follows again when they return to it. In **Parallel mode** a window is held
by a **Lane** slot and re-labelled when that slot refills; **Integration** holds its own.
_Avoid_: pane, split, tab.

**Context fill**:
One **Agent**'s live context-window occupancy — current tokens divided by the model's
token limit — shown in the **Dashboard** header for a serial **Iteration** and in each
**Activity window** in **Parallel mode**, with Smart-Zone target and ceiling cues. It is
scoped to the Agent's own session and resets when a new one starts, and is distinct from
both **Observed tokens** and **Consumption**, which accumulate billed tokens and cost.
_Avoid_: context usage, cumulative tokens, token consumption.

**Consumption**:
The tokens-in / tokens-out, the model they were billed against, and the billing the
harness reported for them — **AI Credits**, premium requests, and the cache-read /
cache-write split — attributed to a scope: a serial **Iteration** or parallel **Lane
contribution** (the basis for a **Summary** row's Cost), or an **Active issue** — summed
across every accounting unit that worked it — the basis for the **Queue**'s per-issue
Cost. Consumption *carries* what was billed; it does not denominate it. Turning a
Consumption tally into a Cost figure is the **Cost denomination**'s job. A figure no
sample reported stays unknown, and a total missing one of its terms is unknown too
rather than an understatement.
**Task-type classifier** and **Route selector** sessions also carry **Run**-only
**Consumption**, with `iter: null` and no **Lane contribution**. It contributes
to Run totals, never to whichever work row or **Active issue** happens to be open.
The CLI names it separately and the **Dashboard** shows it in the **Summary** band,
including when routing refuses all work.
Under **Dynamic routing**, each observed routing bill immediately consumes the
Run's allowance, even while its session remains open. Completion and cancellation
retain that bill without counting it twice. Already admitted calls may overshoot;
that is not authorization for another call or a cheaper **Route selector**.
Billing reported during cancellation cleanup is still Run Consumption. An
assessment returned after the authorized deadline retains its bill but supplies
neither a Task-type classification nor a Routing proposal.
_Avoid_: usage, spend (for the token measure); billing.

**Cost denomination**:
The single injected seam that turns a **Consumption** tally into a Cost figure, resolved
once per **Run** and threaded to every Cost-bearing surface — the **Summary**, the
**Queue**, the **Iteration breakdown** and **Rolling dispatch**'s cost pressure — so
those surfaces cannot disagree about what an issue cost. The one production
denomination reads the **AI Credits** the harness billed; unknown is unknown, never zero
(ADR-0026).
_Avoid_: pricing, cost calculator, estimator.

**AI Credits**:
The unit Cost is denominated in: the billing the harness itself reports, which is what
the quota is drawn against. It is the primary, un-derived Cost figure — read and
totalled, **never recomputed** from tokens and prices in any code path, including as a
fallback — with the **premium-request count** reported alongside it, because that is the
budget an operator actually exhausts mid-**Run**. A figure the harness did not report is
unknown, and unknown renders as unavailable — never as zero, and never as an estimate
wearing a billed figure's clothes (ADR-0026). git-loopy publishes **no USD figure**: no
field on any surface the kit reads is denominated in dollars by its schema, and a
currency is never inferred from an unlabelled float. The bar for revisiting that is a
**dollar-denominated figure published by the harness itself**.
_Avoid_: credits (unqualified), spend, estimated cost; dollars or USD as a name for
this unit.

**Rate card**:
The harness's own live per-model price listing — separate input, output, cache-read and
cache-write prices, the billing batch size and the nested long-context block — read from
the same `models.list` call that supplies the model roster, resolved once per **Run**,
held fixed, and published in that Run's **Insight capability** block. Its prices are
denominated in **AI Credits**, the unit the harness has already billed in, so the card is
**provenance, not arithmetic**: nothing derives a figure from it, and an absent card
never costs a figure. Never packaged, cached, or otherwise hand-maintained (ADR-0026).
_Avoid_: pricing table, price list, `pricing.toml` (the deleted hand-authored table).

**Observed tokens**:
The cumulative tokens-in plus tokens-out reported during an **Iteration**. An
accounting total, not model-window occupancy; it is never expressed as a percentage
of the context window.
_Avoid_: context used, context utilisation, context fill.

**Iteration breakdown**:
The per-issue drill-in band that itemizes each **Iteration**'s contribution to that
issue, including its **Consumption**, Cost, available peak **Context fill**, and the
**Routed pair** *that* contribution ran on — never the issue's newest one, so an
**Escalation rung** reads as a change between two rows and a contribution no **Pickup**
record reached claims no pair at all. In **Parallel mode**, the row is the issue's
**Lane contribution** — attributed to the issue that produced it, never to whichever
issue its **Lane** slot went on to work. Under **Rolling dispatch** the row also names
that contribution, because a refilled slot puts two of one issue's contributions in this
band and the slot alone draws them identically (ADR-0044).
_Avoid_: session breakdown, history table.

**ModelSelectionMode**:
The opt-in startup state — entered with the `--select-model` flag or
`GIT_LOOPY_MODEL_SELECT=1` — that shows the live model + reasoning-effort picker before the
run starts. Off by default: an ordinary launch uses the configured model and reasoning
effort with no prompt.
_Avoid_: picker mode, interactive model prompt.

### The framework

**git-loopy**:
The GitHub Copilot SDK loop-engineering framework and brand for encoding specialized
engineering knowledge into repeatable, autonomous workflows. It hosts a **Runner
family** of independently released **Language paths** that share versioned
compatibility authorities; the Python path owns the globally-installed
`git-loopy` console command (`git loopy` also works as a git subcommand).
Written `git-loopy` as the framework, Python distribution, console command, and on-disk/brand
spelling; `git_loopy` as the importable Python package. Supersedes the retired
**copiloop** and **ralph-afk** brands.
_Avoid_: copiloop, ralph-afk, "the runner" as a proper name.

### Release and publication
**Release version**:
The Semantic Versioning identity assigned to one published **Language path**.
Each path advances its own Release line independently, so version equality across
paths has no meaning. The Python path retains the unqualified `vX.Y.Z` release
namespace; other paths qualify theirs. Contract and schema versions remain
separate compatibility identities.
_Avoid_: component version, protocol version, schema version.

**Release target**:
The stable **Release version** the current **Release line** is accumulating toward.
Derived as a running maximum over the **Bump class** of every issue closed since the
last **Promotion**, never assigned; it ratchets upward and never falls
([ADR-0052](docs/adr/0052-the-release-line-advances-per-issue.md)). An issue names the
target it ships in with a `vX.Y.Z` label, which must be one of the last stable Release's
three successors ([ADR-0066](docs/adr/0066-a-version-label-names-the-release-and-prereleases-move-alpha-beta-rc.md)).
Only a human-applied label raises it to the next major; **Pickup** never does
([ADR-0079](docs/adr/0079-a-human-opens-a-major-line-and-the-1-0-0-cut-waits-for-the-python-path.md)).
_Avoid_: release label, planned version.

**Release line**:
The sequence of Semantic Versioning prereleases — `X.Y.Z-alpha.N`, then `-beta.N`,
then `-rc.N` — accumulating toward one **Release target**, one per closed issue that
carries a bump. The counter counts closures and the target ratchets, so neither depends
on the order Lanes finish in. A new or raised target is at `alpha`; only an operator
moves a line forward to `beta` or `rc`, restarting its counter at 1. `-dev.N` is retired.
_Avoid_: release train, dev branch, version series.

**Bump class**:
How much of the **Release version** one issue moves — `major`, `minor`, `patch`, or
`none`. An agent infers it at **Pickup** and writes it back as the issue's `vX.Y.Z`
**Release target** label; the class is then derived from that label against the last
stable Release. No label is `none`, which advances nothing
([ADR-0066](docs/adr/0066-a-version-label-names-the-release-and-prereleases-move-alpha-beta-rc.md)).
An inferred `major` is never written: **Pickup** writes no label and reports
`major_needs_human_label`, so only a human opens a major line
([ADR-0079](docs/adr/0079-a-human-opens-a-major-line-and-the-1-0-0-cut-waits-for-the-python-path.md)).
_Avoid_: severity, impact, semver level, `semver:` label.

**Promotion**:
Cutting a stable **Release version** from a **Release line**. Triggered by the
`vX.Y.Z` **milestone** closing, which is what makes "when it makes sense" a tracker
event rather than a judgement. It promotes from any prerelease stage. The milestone is
the only unattended trigger; an operator's by-exception promotion
([ADR-0079](docs/adr/0079-a-human-opens-a-major-line-and-the-1-0-0-cut-waits-for-the-python-path.md))
is the other route, and the same
**Rehearsal** proves both. A `major` **Bump class** is a prerelease like any other.
_Avoid_: release cut, graduation, publish.

**Reopen**:
Moving an unpublished stable **Release target** back onto its prerelease line, which withdraws
its stable commit from the **Promotion** walk. Only an operator does it, by exception
([ADR-0097](docs/adr/0097-reopening-an-unpublished-release-target-withdraws-its-stable-commit.md)).
_Avoid_: release candidate (the `-rc.N` stage), rollback, downgrade, revert.

**Release assessment**:
A read-only, advisory reading of one repository's **Release line** that tells a Loop engineer
whether the evidence is sufficient to review closing the `vX.Y.Z` **milestone**. It decides
nothing and changes nothing: closing the milestone, and so **Promotion**, stays the human's
act ([guide](docs/release-assessment.md)).
_Avoid_: release readiness, ready to release, go/no-go, approval, release gate.

**Assessment verdict**:
The one conclusion a **Release assessment** reaches: `reviewable` (complete evidence, no
finding, and explicitly not authorization), `hold_advised` (complete evidence with at least one
finding) or `incomplete` (some evidence could not be read, which outranks `hold_advised` while
still listing every finding already made).
_Avoid_: release readiness, ready to release, go/no-go, approval, release gate.

**Assessment policy**:
The per-repository configuration a **Release assessment** reads once at start: which workflows
count, whether the repository is a sandbox, and any injected faults. The set of repositories it
covers is the allowlist, and its revision is a content hash that changes only on restart.
_Avoid_: release readiness, ready to release, go/no-go, approval, release gate.

**Review packet**:
The deterministic Markdown a **Release assessment** renders for a human to read, in a fixed
section order, beginning with the **Assessment verdict**. It is shown verbatim and never
reordered, summarized or softened.
_Avoid_: release readiness, ready to release, go/no-go, approval, release gate.

**Rehearsal**:
Constructing the complete proposed stable commit, its annotated **candidate tag** and
its generated source archive in a throwaway clone with no remote, and proving *that*
snapshot — every distribution version copy and the live release-version fixture, the
committed notes, the version-bump commit rule, the archive's public identities, and
every **feedback loop** — before any public tag for it exists. A **Promotion** changes
the tree the gate has to judge, so a green development ancestor is not proof of the
thing being published ([ADR-0059](docs/adr/0059-verify-the-promoted-snapshot-before-publishing-an-immutable-tag.md)).
_Avoid_: dry run, release preflight, dress rehearsal, smoke (the **release smoke** is
the separate live check on a clean installation).

**Publication input**:
What a **Rehearsal** proved and the only thing a later publication may publish: the
commit and its tree, the annotated tag object, the committed notes and their digest,
the archive and its digest, the trunk commit the candidate was built from, and the
explicit **distribution mode** the Release promises. Bound by content, so repairing a
candidate produces a new one that has to be rehearsed again, and concurrent work on
the trunk is *visible* rather than able to retarget a proof.
_Avoid_: release plan, release manifest, publication payload.

**Candidate tag**:
The annotated `vX.Y.Z` tag a **Rehearsal** creates inside its own workspace. It is not
public and cannot be pushed from there; only a proved candidate's tag is ever created
on the trunk, and once a tag *is* public it never moves — changed content needs a new
**Release version**.
_Avoid_: draft tag, temporary tag, pre-tag.

**Publication**:
Making one **Publication input** public: pushing the *proved* annotated tag object
itself under an immutable public tag, with matching release notes and the distribution
it promises. **Promotion** changes the Release line to stable; Publication makes that
distribution available by creating the GitHub Release that carries the committed
notes. Reconciled against what the remote actually holds rather than assumed, so it is safely
repeatable — matching state is a successful no-op, disagreeing state is a refusal
that mutates nothing, and a write whose response was lost is resolved by reading the
remote back rather than by retrying blindly
([ADR-0059](docs/adr/0059-verify-the-promoted-snapshot-before-publishing-an-immutable-tag.md)).
_Avoid_: Promotion, tagging alone (a tag does not prove a complete publication),
release, deploy, upload, push (the git operation).

**Release smoke**:
The bounded, release-only live check of one **Publication input**: install *its*
proved archive into a clean installation, then drive the public operator commands —
init cancelled and saved, `runs`, `attach` and **Detach**, the announced helper
fallback, and the two-stage acknowledged **Stop** — against disposable work on the
`local` and `github-actions` **Execution hosts**. It spends only an explicitly
configured credential inside finite work, time and spend limits, uses only a sandbox
repository marked disposable, and reclaims only what it provably owns. Its verdict is
`passed`, `failed`, `blocked` or `inconclusive`, bound to the candidate's proof, so it
cannot be reused for changed content. A **Promotion** requires a passed smoke for
this Publication input on both Execution hosts unless the tagged trust policy
declares it an **Unavailable proof**; a passed **Installation proof** remains
required in either case
([ADR-0094](docs/adr/0094-a-promotion-proves-the-installation-it-ships-and-declares-the-live-proof-it-cannot-obtain.md)).
It reaches live services, so
it is never an Integration **feedback loop**, and it replaces none of the
offline fault matrix
([ADR-0059](docs/adr/0059-verify-the-promoted-snapshot-before-publishing-an-immutable-tag.md)).
_Avoid_: smoke test (unqualified), live CI, e2e run, **Rehearsal** (which proves content,
not the operator path).

**Installation proof**:
The bounded check of one **Publication input** that installs its proved archive
into a clean installation, removes the build tree, denies catalog network fetches,
and proves ten observations with substitute external services and no live spend:
the reported **Release version** after build-tree removal, shipped command
inventory, init cancelled and saved, unchanged refresh, legacy migration,
read-only inspection, update and repair, **Planner** launch preparation and
**Run** preflight/session entry, and snapshot, ownership and interruption
refusals and recovery. It needs no credential, sandbox repository, live model or
spend, and does not prove the live operator path covered by the **Release smoke**
([ADR-0094](docs/adr/0094-a-promotion-proves-the-installation-it-ships-and-declares-the-live-proof-it-cannot-obtain.md),
amended at cutover by [ADR-0109](docs/adr/0109-git-loopy-owns-the-skills-project.md)).
_Avoid_: install smoke, partial smoke, **Release smoke**.

**Unavailable proof**:
A proof this repository declares it cannot obtain, carrying its reason and the issue
that owes it. The declaration is stated in the tagged trust policy, never inferred
from absent credentials. It is not permission to skip an obtainable proof or make
one advisory
([ADR-0094](docs/adr/0094-a-promotion-proves-the-installation-it-ships-and-declares-the-live-proof-it-cannot-obtain.md)).
_Avoid_: waiver, advisory check, skipped smoke, exception.

**Distribution mode**:
The explicit promise one Release makes about what it carries. `source-only` publishes
committed notes and source archives without launching helper-build, signing, attachment,
or package-channel work. `artifact-bearing` promises the declared compiled TUI helper
archives and their channel's trust evidence. The tagged `release-trust.json` is the
repository authority; explicit publication inputs must agree with it, and credentials
never choose the mode. A source-only **Rehearsal** and its publication seam cannot
certify or attach helper artifacts.
_Avoid_: release type, artifact mode, channel.

### Autonomous loops
**Autonomous loop**:
The *technique* git-loopy orchestrates — an unattended, iterative execution loop that
drives the Copilot agent to work triaged issues one at a time, bounded by feedback
loops, **Strikes**, and human review. Realized as a **Run** of **Iterations**; a
concept, never a code identifier. Named the "Ralph loop" until
[ADR-0031](docs/adr/0031-encoded-workflows-retire-the-loop-name.md) retired that name.
_Avoid_: Ralph loop (retired), ralph-afk (the retired brand), "ralph" in any form.

### Install, Config and commands
**Config**:
The persisted settings (model, reasoning effort, strike policy, denylists, ...) that carry across
runs so they need not be re-passed each time. Held on disk as a hand-editable `config.toml` in a
**project** and/or **global** **scope**, and merged key by key along the precedence chain
**CLI flag > env var > project > global > built-in default** (the denylists are the set *union*
across every tier). Replaces the per-run environment the retired bash launcher used to hard-code.
_Avoid_: settings file, profile.

**init**:
First-run setup that installs the **installed catalog**, then writes **Config** — and
optionally an editable prompt — into a chosen **scope**. Runs automatically the first
time on an interactive terminal; also invocable as `git-loopy init`. Setup **precedes**
a **Run** and does not own its lifetime: init saves and exits, so a saved setup that a
later Run precondition refuses stays saved while the Run exits non-zero naming the
blocker. Cancelling saves no Config, prompt, **Skill policy** or tracker label — a
narrower claim than "writes nothing", because the catalog install is a machine-wide
prerequisite that precedes the first question (ADR-0058).
Opt-in `init --routing` adds explicit keep-or-migrate authorization and the
shared Run/doctor routing-readiness verdict before saving. Missing bounds and
verified associations are collected without defaults; the credential stays in
the operator's environment. New Static rows are optional, not automatic seeds.
The review discloses this authorization step, and cancelling it abandons every
operator choice. A recorded Static/Dynamic policy in the chosen scope (including
inherited global authority) also enters this path on bare init: omitting
`--routing` cannot bypass readiness or overwrite unattended saved choices.
The wizard follows scope changes without promoting unvisited defaults to
authored Static routes. A fresh scope, with no saved table and no inherited
policy, defaults to Dynamic: unattended `init --yes` records the policy
without limits or Static rows, and interactive setup, including auto-setup,
collects migrate unless the operator keeps. Existing Config is not inferred.
A local no-Config Run with no named policy refuses before work; naming
`unselected` keeps the legacy path for that Run. Non-local absence stays legacy.
_Avoid_: setup, bootstrap; install (install is the separate act of putting the `git-loopy` command
on PATH).

**config (subcommands)**:
The operator surface over **Config** — `git-loopy config set / get / list / path / edit` — a
convenience over hand-editing `config.toml` (which stays fully supported). `set` persists one key
to a **scope**; `get` / `list` report the *effective merged* value(s) a run would use across the
whole precedence chain (not one file); `path` prints the resolved location(s); `edit` opens the
scope's file in `$EDITOR`. Scope selection mirrors **init**.
_Avoid_: config command as a synonym for the persisted **Config** itself.

**commands (subcommand)**:
The schema-versioned, machine-readable inventory of the Python Runner's root management-command
surface. It is consumed by shell completions; `help` and `--help` are the human-facing,
category-grouped rendering of that same inventory.
_Avoid_: command list, command reference; a second human-facing help surface.

**Install channel**:
The mechanism that put one git-loopy artifact on a machine and is therefore the only thing entitled
to replace or remove it — a `uv` tool install, a Homebrew formula, or an installer-placed launcher.
A channel git-loopy cannot *prove* from the artifact's own location is one it refuses to act on
(ADR-0054).
_Avoid_: package manager (only one kind of channel), distribution (that is what a channel carries).

**update (subcommand)**:
Refreshing the machine-local state git-loopy installed — the prompt override, **Config**, the
**installed catalog**, and the TUI helper — against the **Release version** already installed.
Never touches the tracker and never changes which Release is installed.
_Avoid_: upgrade, sync, refresh-all.

**upgrade (subcommand)**:
Replacing the installed distribution with a different **Release version** through its **install
channel**, then running **update**. Moves exactly one artifact: the one it is itself running from.
Python requires an explicit or recorded global keep-or-migrate choice before
handoff (ADR-0057). The installed Runner's routing-aware update checks readiness
before writing Config; a same-Release target skips reinstallation, not consent.
Retired routing keys refuse that update until an explicit bare **update**
repairs them; the successful distribution install is not rolled back.
Project Config remains outside this command's scope. Local Runs with saved Config now
independently require a supplied or recorded routing choice before work; that
guard is not itself the Dynamic default, which **Route policy** describes.
_Avoid_: update, self-update, install.

**uninstall (subcommand)**:
Removing the machine-local state one installation owns — the executable through its proven
**Install channel**, the global **scope**, the **installed catalog** and its record, and the TUI
helper — after listing the whole plan and having it confirmed. Never edits a repository's contents:
tracked **project scope** and the Run logs are reported and kept, and reached only by `--all`. A
live **Lane** refuses the operation outright rather than collecting it (ADR-0054).
_Avoid_: remove, clean, purge; sweep (that is reclaiming a *dead* Run's residue).

**Edge install**:
An installation sitting on an unreleased commit rather than a published **Release version**, where
the version the distribution reports is not an identity. Reached only by explicit opt-in, and always
reported as such rather than passing for the Release it names.
_Avoid_: nightly, dev build, unstable.

**Scaffold provenance**:
The record of which **Release version** wrote an operator-editable asset and what it wrote, which is
what makes a customized asset distinguishable from a stale one. An asset with no record is treated
as customized.
_Avoid_: version stamp, checksum, manifest (that is the **installed catalog**'s record).

**doctor (subcommand)**:
The verdict-bearing view of whether this machine can start a **Run**, reporting the same preflights a
Run performs rather than a parallel set of its own (ADR-0055). Distinguished from `info`, which
reports the same facts carrying no verdict.
_Avoid_: check, validate, healthcheck; diagnostics (that is the Event/log record).

**Global vs project scope**:
Whether **Config** and assets apply machine-wide (**global**) or only within one repository
(**project**). Project overrides global. The git-loopy engine is installed once, globally; scope
governs *which* settings and assets resolve for a run, not which binary runs.
_Avoid_: local (ambiguous), workspace.

### Task types and routing
**Task type**:
The classification an issue carries as a `task-type:<key>` label. Either set by an operator or
inferred from the issue's own content by the **Task-type classifier** and written back to the
tracker, where the two are thereafter indistinguishable (ADR-0029). The taxonomy is **closed**:
only the seven shipped keys are valid, and a label carrying any other value is
refused rather than warned about by Routing, even when a run-wide override suppresses
routing. Only a human asserts `planning`
or `review`; the classifier proposes only the five **Execution Task types**. A Task type
selects a **Routed pair** and does not order or prioritise work. The Python discriminator
excludes a planning- or review-typed issue from the **Pool**.
_Avoid_: category, priority, issue kind.

**Task-type classifier**:
The agent call that reads an unlabelled issue's own content and proposes one of the five
**Execution Task types**. A `planning` or `review` proposal is refused and writes nothing.
Runs at every **Pickup**, serial and **Lane** alike, on the issue that Pickup bound and on no
other, so the spend buys the pair this **Iteration** runs on. Runs on its own configured pair —
defaulting to the cheapest pair on the live roster, never the run-wide default, so the prior it
introduces is named rather than implicit; where no cheapest rung is measurable it is inert
rather than guessing. It spends nothing on an issue that already carries a label, its spend is
folded into the run's cost like any other session, and it never ticks a **Strike**.
_Avoid_: triage, categoriser, router (that is **Routing**).

**Routing**:
Resolving an issue's **Task type** to the model and reasoning effort its work runs on,
replacing the single run-wide default with a per-task-type default. A **Config**-file-only
tier: any explicit model or reasoning-effort flag or environment override suppresses routing
for the whole run. An unlabelled issue or two keys disagreeing fall back to the run-wide default;
an unknown key is refused before selection, and a **Task type** the table does not configure
falls back to that default too.
_Avoid_: model selection (that is the operator-facing picker), dispatch, assignment.

**Dynamic routing**:
Evidence-grounded choice of an issue's model, reasoning effort, and context tier,
aimed at the shortest predicted time to an acceptance-passing result.
_Avoid_: Calibration (an experiment), auto (the harness's own model choice).

**Routing resolution**:
The one per-Pickup record **Routing** answers with: a gated model, reasoning effort and context
tier; the `task-type` keys exactly as the tracker spelled them; the gate warnings raised while
gating them; a **Routing source**; and the attempt's lifecycle position. Every surface that shows
what a Pickup chose reads this record rather than recomputing it. Its source and lifecycle
position are distinct axes so an escalated pair and a same-pair retry stay tellable apart. It is
published on the **Pickup**'s own Event and as one line on stdout, so which model worked an issue
is answerable live and after the fact from the same record (ADR-0039) — and the **Dashboard**
reads that same record twice, onto the **Queue** row and onto the contribution.
_Avoid_: routed pair (only the model and effort values), routing decision (ambiguous).

**Routing proposal**:
A nonbinding recommendation for one eligible **Pool** candidate, together with the
evidence and input identity it depends on. It is revalidated or superseded before
**Pickup** reaches a **Routing resolution**, and reserves no work.
_Avoid_: Routing resolution (binding), Lease (authority), assignment.

**Routing source**:
The closed provenance vocabulary on a **Routing resolution**: routed, or defaulted for no label,
for a key the `[routing]` table does not configure, for conflicting keys, or for an explicit
run-wide override — or escalated. It says why the settings were selected; it does not say whether
this is the first attempt or a retry.
_Avoid_: lifecycle position, routing tier.

**Routed pair**:
The single model and reasoning effort one unit of work runs on, after **Routing** has
resolved it and the effort has been gated against the model roster — an effort the model
does not accept is dropped so the backend chooses. Resolved once at **Pickup** and never
switched mid-session; the same pair carries the unit's follow-on work.
_Avoid_: model override, effective model.

**Default pair**:
The kit's built-in model and reasoning effort — the pair a unit of work runs on when
**Routing** resolved nothing, which is every unit whose issue carries no **Task type**.
**Atomic**: naming a model opts out of the kit's effort too, and the pair becomes "let the
backend pick". It sits deliberately *at* the ceiling, so the default **spends** the escalation
rung rather than reserving it and unclassified work that stalls has nowhere stronger to go
(ADR-0056, superseding ADR-0036). Identical in every member of the **Runner family**, and an
independent constant: it resembles one seeded **Routed pair** by rationale, never by derivation.
_Avoid_: global default (ambiguous — **Config** has global scope), fallback model.

**Route policy**:
Which rule this **Run** decides a **Routing resolution** by. Selected, never inferred: *unselected*
is the absence of a decision. Local Python refuses saved Config with no effective choice
before work; flag/environment authority may supply it temporarily, while
`update --routing` records it in Config. The same no-write verdict is used by
CLI startup, doctor and Run preflight, including detached startup. A model/effort
override alone does not answer the migration question. Historical streams and
unselected non-local Runs retain their legacy semantics. A local Run with no
Config and no named policy refuses before work; naming `unselected` keeps the
legacy path for that Run. Non-local
activation awaits the executing host's actual capabilities; a local model
listing cannot authorize its selected routes. *Static* selects the **Static route**;
*dynamic* selects the **Dynamic route**.
A name the kit does not implement is refused rather than absorbed, because a policy silently
ignored runs the **Run** under one the operator did not ask for and believes is active. It is one
**Config** key on the ordinary precedence spine, and it travels on the **Run**'s own start record
so a reader never has to infer which rule produced the pairs beside it (ADR-0057).
_Avoid_: routing mode, routing strategy, model policy.

**Static route**:
A complete, operator-selected `model` + reasoning effort + **Context tier**, verified against the
**Harness capabilities** of the authenticated harness this **Run** actually spawns and then
honoured exactly. Atomic: an existing model/effort pair — run-wide or a `[routing]` entry — is
already one and inherits the run-level tier. It **refuses rather than rescues**: an ineligible or
unlisted model, an effort outside the model's dial, an effort on a model with no dial, a tier the
harness does not price, and a capability read that did not complete each end the **Run** before
any work, because dropping an effort or downgrading a tier produces a different route than the one
selected and reports it as success. It stays fixed for an **Agent** and across every permitted
retry unless the operator configured an **Escalation rung** explicitly — a rung the kit ships by
default is not consent. The verified triple is the **Routing resolution**, so the session, the
**Pickup** Event, the CLI line and the **Dashboard** all read one record (ADR-0057).
_Avoid_: pinned model, fixed pair, hardcoded route.

**Dynamic route**:
A route **elected for one issue from live public benchmark evidence** instead of written down in
advance, under the *dynamic* **Route policy**. It is the Python-local default
for unpinned new work, and prerequisite-complete or it does not
start: the operator's own authorized access to the evidence source, a finite assessment deadline, a
per-**Run** routing-credit allowance, a bounded **Route selector** concurrency, and the verified
associations between benchmark identities and harness configurations. The key is read from the
environment and never stored, serialized or echoed, and no repository content goes to the source.
The election is deterministic — the highest Intelligence Index among configurations that are both
verified and runnable on the **Harness capabilities**, at its matched effort, in the smallest tier
that fits — and a **Static route** still outranks it, because an operator's instruction is not
something an inference may overrule. It **refuses rather than falls back**: an unreachable required
source, an exhausted allowance or deadline, an empty verified intersection, an invalid selector
answer, unreadable eligibility, or a provenance record that could not be written each end in an
explicit *unavailable* decision, never in stale evidence, the run-wide default, or a cheaper
selector. Its provenance lands **before** the work session opens. An attempt the **Attempt
lifecycle** admits elects **again** rather than inheriting a fixed **Escalation rung**, and that
election is handed the issue's **Attempt evidence** beside the freshly-read sources; the record
keeps the attempt's lifecycle position separate from the configuration it elected, so a reassessed
retry stays tellable from a first election that happened to agree (ADR-0057).
A context-only Run flag or environment override fixes the work tier without
fixing its model/effort. The candidate must support that tier at proposal and
Pickup; the selector's own tier remains independently elected for input fit.
This authority survives detached startup and participates in the relevant inputs
used for cross-Run reuse. Persisted run-level context still supplies Static
pairs' inherited tier rather than becoming a Dynamic Run override.
_Avoid_: auto-routing, smart routing, model recommendation.

**Route selector**:
The bounded, read-only session that assesses **one** issue and proposes its **Dynamic route**. It
sees the issue, its acceptance criteria, the settled **Task type**, the repository's declared
**Feedback loops**, and admitted local measurements — never the tree, never a **Trial**, never the
work itself. Its own configuration is elected by the same rule it is asked to apply, but never *by*
itself and never downgraded to fit a limit. Its answer is a candidate it was handed plus a summary
that keeps forecast and measurement apart; anything else is invalid output, not a route. Every call
and retry it makes is **Consumption**.
_Avoid_: router agent, routing model, meta-model.

**Route projection**:
The observational copy of a final **Routing resolution** on the issue that resolution belongs to:
one idempotent, append-only comment carrying the exact model, reasoning effort and **Context tier**
plus an issue-safe rationale and provenance references, and owned **Route labels** describing its
model, verified context capacity, and applicable effort. Written *after* the canonical local record,
never before — a resolution that
could not be recorded locally starts no work and is published nowhere — and non-blocking once that
record exists, so a permission failure, rate limit or half-delivered pair is retained as *pending*,
*partial* or *failed* delivery and retried a bounded number of times rather than reported as
published. Exhausted delivery remains *failed*, not renewed by a later Run or restored access.
It is strictly an output: a comment or label cannot pin, select or validate a route, the
Runner keeps its own projection out of the issue block it reads back so publishing cannot invalidate
the assessment that produced it, and a projection a newer resolution has overtaken is *stale* and is
dropped rather than delivered late over the current label. Only a materially changed final
assignment is projected — a proposal and an unchanged revalidation are not (ADR-0057).
_Avoid_: route announcement, routing comment (the delivery state is part of it), route tag.

**Route label**:
An observational tracker label describing one dimension of an issue's final
**Routing resolution**. Python publication spells `model_id:`, `model_context:`,
and `model_effort:` with the exact value. Context is verified full capacity for
the selected tier, not the tier name. A later harness window may fill or
correct only that assignment's `model_context`; a superseded assignment's
window does not overwrite it, even when the model id matches. Unavailable or
unrepresentable dimensions are absent, never truncated. A legacy
`git-loopy-route:` association is removed when that issue is republished.
It may still represent a previous resolution or be absent after failed replacement
and exhausted delivery retries, so the canonical local resolution and delivery status
describe the current assignment, never the label as authority to choose, override, or pin a route.
_Avoid_: model pin, routing input.

**Reusable route**:
A final **Routing resolution** an earlier **Run** of *this clone* recorded, read back out of the
canonical local Event history and offered to a later **Run** as something to revalidate. Derived
state, never authority: it is a projection of `wrapper.routing.resolved` rows, not a second store,
not a committed table, and never a **Route projection** comment or **Route label**, which are
output only. It reaches a work session only where a fresh read of the live sources finds every
relevant input — the issue and its context, the **Route policy**, current **Harness capabilities**,
the evidence, and the **Attempt evidence** — still identical to what the original election was made
under; anything relevant that moved elects again inside the same routing limits, and a route that
cannot be revalidated is refused rather than assumed. A reuse costs no **Route selector** call and
records its own resolution naming the *original* decision, so the CLI and **Dashboard** tell
freshly validated reuse from a new assessment and from a recorded route that stopped validating.
Nothing routing itself writes may reach the compared inputs — an Orchestrator whose own output
invalidates its next comparison reassesses every **Run** and has reused nothing (ADR-0057).
_Avoid_: route cache, cached route, memoised routing (a cache is trusted; this is re-verified).

**Routing preparation**:
A running **Run** assessing the **Routing proposals** for candidates it has already established as
eligible, ahead of the **Pickups** that would bind them — so a Pickup that reaches one finds the
assessment already made instead of buying it on the critical path. It is *not* a dispatcher, a
**Lease**, or authority to start work: it reorders no **Pool**, reserves no candidate, touches no
running **Agent**, and is never evidence the Pool is empty. A prepared proposal is an *input* to a
Pickup's own fresh validation — the Pickup re-reads both live sources, compares the relevant input
identity, reassesses whatever moved, and refuses anything past its validity window — so what
preparation saves is a **Route selector** call and nothing else. The next Pickup is prepared first
and alone; an Iteration never joins the unrelated tail before advancing. A Pickup joins only its
own in-flight preparation and cancels unrelated assessments to free routing capacity; concurrent
Pickups do not cancel each other's claimed preparation. Everything behind them runs within the operator's configured selector concurrency and
**Routing credit** allowance, once per candidate per Run, and stops outright for the rest of the Run
the moment either bound is spent. A missing **Task type** is classified before static applicability
is checked, so an operator's **Static route** still costs no assessment; a **Reusable route** costs
none either and is left to its own Pickup. **Blocked**, **Awaiting merge**, unreadable and otherwise
ineligible candidates stay visibly pending and are never spent on. It lives only inside a Run, on
that Run's own event loop, holding its proposals in memory: discovering an issue while nothing is
running starts no background routing service (ADR-0057).
_Avoid_: prefetch, routing queue, speculative routing, pre-binding (nothing is bound).

### Harness, attempts and escalation
**Harness capabilities**:
What the authenticated Copilot harness says about the models *this account* may use, read from its
own model listing: eligibility, whether each model has a reasoning-effort dial and which values it
takes, and which **Context tier**s it offers. It is read **fresh** for a **Static route**, in its
own short-lived connect-list-stop, deliberately not from the **Run**'s memoised listing — that one
is memoised so the **Rate card** cannot reprice mid-**Run**, which is the opposite property — and
what it returns is capability only, so a capability read can never write back over billing
provenance the **Run** already recorded. *Which* harness is the question: an **Execution host**
that opens its sessions on a machine authenticating as itself has capabilities this machine cannot
read, so that placement is refused under a **Static route** or a **Dynamic route** rather than
judged by the wrong listing. A model with *no* effort dial is a different fact from one
whose dial offers the value `none`: the first is sent no effort argument at all, the second is sent
`none` as a value. A listing that could not be read — or could not be understood — is *unknown*,
never *empty* and never permission.
_Avoid_: model roster (the kit's own hardcoded table), model catalog, plan comparison.

**Escalation rung**:
The one model and reasoning effort a silently stalled unit of work is retried at. A **Session
outcome** of silent no-progress — and only that one, because a timeout answered with a slower
pair near-guarantees a second timeout, a crash is evidence about the harness, and a no-more-tasks
declaration is the **Agent** saying there is nothing to do — makes the next **Pickup** of that
issue resolve to the rung instead of its **Routed pair**, reporting the escalated **Routing
source** so a retry at a dearer pair is never mistaken for a routed one. Escalation is **once**
(a single rung, not a ladder), **sticky** for the rest of the **Run** so the issue does not fall
back to the pair that already stalled on it, **strike-free** because the stall that bought the
rung already charged its issue the one **Strike** it costs, and the retry is charged only by its
own ending, a **no-op** where the pair in force already
equals the rung — which since ADR-0056 includes the **Default pair**, so unclassified work is
retried at what it already ran on — and per issue rather than per mode — a **Lane** and a serial
**Iteration** read and feed one ledger. It is configurable from the **Config** file only and on
by default at `gpt-6.1-sol @ max`, and an explicit model pin suppresses it exactly as it
suppresses **Routing**. It is blind to work that ran expensively and produced nothing usable,
because progress is commit-shaped and not quality-shaped.
_Avoid_: retry model, fallback pair (that is the **Default pair**), escalation ladder.

**Attempt lifecycle**:
How many attempts one issue gets in one **Run**, as a single monotonic state per issue projected
from its **Strikes**: **fresh** (none), **retrying** (fewer than N, the `--max-nmt-strikes`
budget) and **skipped** (N, out of contention for the rest of the Run). Every **Session outcome**
charges the issue one Strike, except, in the Python Runner, one a terminal account refusal
caused, which charges none and moves no state (Wrapper contract §19.1), so every ending is retried until N — an operator who wants an ending
to defeat an issue on first sight sets N to `1` — and an **Iteration** that advanced its issue
without losing its session reached no ending, so it spends no attempt and refunds none (ADR-0070). It is the other dial the
**Escalation rung** shares an ending with: the rung decides whether the *pair* changes, this
decides whether the issue is worked again, and only silent no-progress turns both. Per Run and in memory
like the rung, and for the same reason with a sharper edge — it is **never written to the
tracker**, because a demotion there would outlive the Run that made it and would put the runner
inside the triage state machine it is only ever a consumer of. It is what a **Routing
resolution**'s lifecycle position reports, which is how a same-pair crash retry reads as a retry.
_Avoid_: retry count, attempt budget, issue status (that is **Status**, which is a run's
*reporting* vocabulary and has no bearing on eligibility).

**Attempt evidence**:
What an issue's earlier attempts this **Run** ran on and what their endings are evidence *of*, read
by the next **Dynamic route** election. It is the third dial one **Session outcome** turns, and a
third one because the question is a third one: the **Escalation rung** asks whether the *pair*
changes, the **Attempt lifecycle** asks whether the issue is worked again, and this asks what the
next election is *told*. Its whole content is a classification, stated once and totally over the
endings: only silent no-progress — the session that ran to the end, claimed no failure, and left
nothing behind — is evidence about the configuration. A crash and a content-filtered turn are
evidence about the harness, a timeout is its own verdict because neither neighbour would be honest,
a no-more-tasks declaration is the **Agent** saying the work is absent, and an **Iteration** that
advanced its issue without losing its session reached no ending yet is still the most direct evidence there is that the
configuration is working. Capability evidence **never blacklists**: every eligible configuration
stays a candidate at every attempt, and re-electing one an earlier attempt failed to solve the task
on costs a stated justification rather than a veto — an issue may simply be hard. Per **Run** and in
memory like both its neighbours, because a bad night must not permanently demote a route (ADR-0057).
_Avoid_: failure history, model blacklist, demotion (that is the **Calibration** term).

### Skips and Run endings
**Skip**:
The disposition an **Attempt lifecycle** reaches when an issue has spent every attempt this
**Run** has to offer. A skipped issue is filtered out of the **Pickup** candidate list and never
out of the **Pool** — the closure whitelist, the collection **Event** and the emptiness test all
still see it — so an **Iteration** working something else can still close it by commit keyword
and a run with open work in front of it never tests as empty. Every **Pickup** seam honours it,
reading the one lifecycle: a serial pickup declines the candidate it had chosen and leaves a
**Pickup skip** naming the ending that defeated the issue, because a candidate that vanished
silently would be the indefinite passing-over that record exists to make visible. A **Lane**
pickup, whose only decline hands the candidate straight back to the list it came from, narrows
that list instead — one skip record per turn forever is not more visible than one, and the seam
that defeated the issue already wrote the one. A Skip is what the N-th **Strike** an issue is
charged reaches: the ending that charged it is the one recorded as the defeat.
_Avoid_: blacklist, ban, exclusion (that is a **Pool exclusion**, decided at collection).

**All-skipped Run**:
How a **Run** ends when a **Pickup** finds the **Pool** non-empty and can bind none of it: exit
`1` under its own reason, `all_skipped`, unless every refusal proves a wait no work inside the
Run can end — an open native blocker or an open closing pull request (an
**All-blocked Run**) — or any refusal is an **Unresolved readiness** one. It is not an empty Pool
— "there is nothing to do" and "I could not take any of what there is" are different facts about
the repository, and only the first is a finished Run — and it charges no **Strike**, because that
**Iteration** spends no session. It is also how a Run that skipped everything ends, since a Run
never stops on Strikes. It is terminal on the spot rather
than counted, since an Iteration that charges nothing and binds nothing would otherwise re-walk
the same Pool and skip the same candidates for as long as the Run has **Iteration** budget. It
is a claim about the *work* in the Pool, so only refusals that read something may establish it.
_Avoid_: all-blocked run, empty pool, stuck, no work, unreadable pool.

**All-blocked Run**:
How a **Run** ends when a non-empty **Pool** contains only candidates whose **Pickup skip** proves
a wait no work inside the Run can end — an open native blocker (**Blocked**) or an open pull
request that will close the candidate (**Awaiting merge**), in any mix: exit `1` under
`all_blocked`. It is terminal on the spot because no work inside the Run can close a blocker or
merge a pull request its own Pickup refused to redo. It shares the non-zero exit status with an
**All-skipped Run** because neither completed the available work; its distinct reason lets an
operator or supervising process wait for dependency closure or a merge rather than repair the
Pool. Like an All-skipped Run it is a claim about the *work*, so a single **Unresolved
readiness** refusal outranks it.
_Avoid_: all-skipped run, empty pool, readiness-unprovable, all-awaiting run (a Pool waiting only
on merges is still an All-blocked Run).

**Unbound Run**:
A **Run** that ends without ever binding, activating or contributing to an issue: its **Pool**
was empty (`empty_pool`), or it is an **All-blocked Run** or an **All-skipped Run** that took
nothing. The term spans all three because each ends seconds after it starts. They still differ
in what they claim about the repository: "there is nothing to do" is not "I could not take any
of what there is". A Run that bound work and *then* ran out is not unbound. Nor is a Run that
ended `preflight_failed` because a readiness read failed (**Unresolved readiness**). The contract's
unbound-Pool rule covers that case too, but it is a failed *read*, and its own diagnostic already
names the candidates.
_Avoid_: no-work run, empty run, idle run.

**Unbound-Run notice**:
The few lines that tell an operator why an **Unbound Run** ended (#642). Each outcome keeps its
own reason. An empty Pool names the exclusions that emptied it; otherwise, for the github source it says
nothing is labelled, and for any other source that the source offered nothing.
An all-blocked Pool names the blockers outside the Pool and the pull requests to merge,
grouping **Awaiting merge** candidates by the pull request each one waits on. Only blockers
are tested against the Pool; every pull request is named by its full reference. An
all-skipped Pool counts each refusal kind (a **Pickup skip**, or an entry in a Rolling Run
end's `refusals`) once per candidate. Telling a blocker inside the Pool from one outside it
needs the Run's `owner/repo`. The client resolves it the way `gh` picks its default repository:
in a fork clone that is the upstream, not `origin`. Without it, every blocker is named rather
than risk dropping a real one. Its Pool is the `refusals` recorded on a Rolling Run's
end, or else the latest collection. A **Membership read** is never counted as the Pool,
and a trace with neither a refusal record nor a collection gets no count at all;
the notice says so instead. The **Dashboard** holds with the
notice drawn until the operator quits, and the attach client prints it once the Dashboard
returns. It is presentation, not a Wrapper-contract decision: exit status and reason are
unchanged.
_Avoid_: no-work notice, idle notice.

**Run readback**:
The block a **Run** prints at start and publishes on its own start Event, stating **Config** as
the kit parsed it: the **Default pair** and context tier, the **Escalation rung**, whether an
explicit pin suppressed **Routing**, every `[routing]` entry with the `task-type` key spelled
exactly as the table spelled it, the taxonomy keys no entry configures, and the spawned harness
version beside the harness version used for the model roster's latest observed-capability
refresh; retained compatibility entries do not imply current availability. It exists because no
validator for the `[routing]` table can exist — its keys are the operator's vocabulary and its
pairs are the vendor's — so an operator reading back what the kit understood is the only
validation available anywhere. It therefore carries the **keys themselves and never a count of
them**. Under an unselected **Route policy**, it gate-checks configured pairs
**non-fatally**, warning about legacy effort drops before an **Iteration**. Under
either selected policy, it echoes retained **Static routes** and explicit escalation
unchanged: live preflight and Pickup validate them, not the offline roster. Under
unsuppressed **Dynamic routing**, uncovered work awaits Pickup rather than the
Default pair, and permitted retries may reselect without a fixed Escalation rung.
Unconditional: a Run that configured nothing prints the readback saying so.
_Avoid_: config dump, banner, routing validation (nothing is refused here — the readback reports).

### Measurement, Trials and demotion
**Measured routing**:
The **Calibration**-authored artifact. Under an unselected or Static **Route policy** it is
one precedence rung between global **Config** and the built-in default, supplying a
**Routed pair** only where the operator is silent; a hand-written `[routing]` entry always
beats it. Under **Dynamic routing** it supplies supporting evidence, never a Static pin
or authority to bypass the **Route selector** (ADR-0057). It
is a single committed artifact, `routing.measured.toml` beside the project `config.toml`,
carrying the table and its evidence in the same file and no free-text key for an opinion to
occupy. Only current state is stored, because git is the ledger: a change arrives as a
reviewable pull-request diff rather than a cache refresh, `git blame` names the **Calibration**
that set a **Task type**'s pair, and deleting the file is the entire opt-out. It is a committed tier rather than a
cache for that reason (ADR-0028). Its policy-dependent role holds in every mode, a
serial **Iteration** as much as a **Lane** (ADR-0037) — it was reported as inert at
`parallel == 1` until the pair a **Pickup** resolves became the pair its session runs on.
_Avoid_: auto-routing, learned routing, routing cache.

**Calibration**:
The measured search that fixes a **Task type**'s **Routed pair**, and the operator act that buys
it: one invocation is one Calibration under one `calibration_id` — the identity every **Trial**'s
record carries and the namespace its working branches are cut in — running one search per Task
type it was asked for. `git-loopy calibrate` measures every eligible one and `git-loopy calibrate
<task-type>` exactly one, and a Task type short of admitted **Proving tasks** is skipped with its
shortfall rather than measured. Each search walks a price-ordered candidate staircase from its
cheapest rung and stops at the first pair whose five **Trials** against the gate all come back
green — unanimity over a deliberately thin sample, never a reliability estimate — bounded by an
**AI Credits** ceiling and an elapsed wall-clock one, both applied per **Task type** so an
expensive walk cannot spend the credits the next one was to be measured with; a search that
exhausts either, or is interrupted, publishes no winner at all and keeps the incumbent — and
where that incumbent is a pair an earlier Calibration measured, the pair stays in the artifact,
because a walk that stopped disagreed with nothing about it and so records *around* it rather
than over it. Its objective
is inverted from the obvious reading — the gate is a bar, not a gradient, so the target is the
*cheapest* pair that reliably clears it, never the most capable one. Its output is a
measurement table and an argmax, with no written analysis and no prose conclusion anywhere in
it. Always an explicit operator act: it never starts itself, not on a first **Run**, not at
preflight, not when the roster moves (ADR-0027, ADR-0028).
_Avoid_: assessment, analysis, evaluation.

**Proving set**:
The frozen corpus of replayed closed issues a **Calibration** measures against, mined from this
repository's own history and stratified by **Task type** so a search can draw the tasks its own
task type is judged on. Mining reads tracker and git metadata only and yields *candidates*; a
candidate becomes a member solely by being **admitted** — replayed with its real historical fix
and shown to fail before it and pass after — so the mined count and the admitted count are
different numbers and only the second is measurable. Being frozen, it expires: it measures the
project you *were*, so a stronger AGENTS.md table propagates through a refresh policy and never
by editing the set (ADR-0027).
_Avoid_: benchmark, replay corpus (**replay** is taken by the event log), test set.

**Proving task**:
One admitted member of the **Proving set**: a closed issue pinned to the commit *before* its
fix, carrying that fix's own changed test paths as the oracle and the issue body as the work.
The pin is an issue number and two commits, which a **Trial** resolves against the admitted set
it was handed — so measuring reaches the tracker exactly never (ADR-0027).
_Avoid_: benchmark case, sample, fixture.

**Trial**:
One candidate pair working one **Proving task** in its own worktree at that task's base commit.
It is scored **fail-to-pass** on the task's oracle — the base commit's own feedback loops,
narrowed to the fix's test paths — with the whole AGENTS.md gate beside it as a **pass-to-pass**
regression guard, so a pair cannot satisfy its own tests while breaking a neighbouring suite. It
is then scored **lexicographically** on exactly three keys — cleared the gate, then **AI
Credits**, then wall clock — with deliberately no fourth *scoring key* for a judge or a weighted
composite to occupy, since those weights would come from the judgment the measurement replaced.
It *records* more than it is scored on: why a red Trial went red, and which gate and oracle
loops ran — detail nothing branches on, and what makes *the gate that ran was the one declared
at the base commit* checkable rather than promised. It is **not** an **Iteration**: it belongs
to a **Calibration** rather than a **Run**, ticks no **Strike**, earns no **Queue** entry, and
leaves neither worktree nor branch behind (ADR-0027).
_Avoid_: run, experiment, sample.

**Provisional**:
The **Measured routing** record state carrying a **Routed pair** that is *in force and was
never measured* (ADR-0030) — what **Demotion** installs when it steps up the price staircase
into a rung nobody trialled, cheapest-first having stopped at the first pass so every measured
rung sits *below* the winner and failed. It routes: the pair reaches the precedence chain
exactly as a measured one does, on the same rung rather than a new one, so a hand-written
`[routing]` entry beats it by the unchanged rule. What separates it from a measured row is the
status alone, so it is attributed to its own reporting tier — `provisional (unmeasured)` — and
carries the pair it replaced and a closed-vocabulary `reason`, with no rung and no **Proving
task** beside it at all: nothing trialled this pair, and evidence next to it would be the
replaced pair's, read as its own. **Demotion** is what writes one, at the end of a **Run**
(ADR-0030); such a record loads, routes, round-trips and is reported apart, and the **Wrapper
contract** lists it.
_Avoid_: fallback, temporary, pending, unverified (that is an **Observation** classification).

**Demotion**:
The Run-end replacement of a **Measured routing** entry whose **Routed pair** stopped making
progress on real work. Its signal is counted per **Routed pair** from the Run's finalized
**Lane contributions** — a contribution that reached a terminal disposition without publishing is
a **no-progress** one — and deliberately *not* from the **Strike** count, which is charged to
issues rather than pairs, so it can never carry a per-pair meaning; the Strike count keeps its
own job, skipping an issue that keeps ending badly (ADR-0070), and Demotion never borrows it
(ADR-0030). The threshold is **Config**, and it is an absolute bar rather than a comparison:
nothing is claimed about which pair would have done better, only that this one is failing. It is
evaluated and applied after the **Run** ends and never mid-Run, at the one quiescent point where
every Lane has finalized and nothing is in flight to race it over the single tracked file — which
is also how the **Checkpoint** interaction ADR-0028 left open was closed, by removal rather than
resolution — and it lands as one reviewable, revertible commit. A demoted **Task type** steps
*up* the price staircase, into the next rung — which nobody has measured, cheapest-first having
stopped at the first pass so every measured rung sits *below* the winner and failed — so the
replacement is recorded **Provisional** and never as measured, carrying the pair it replaced and
the count of no-progress contributions that moved it. It **notifies** that the Task type now needs
re-calibrating and **starts no search** itself, ADR-0028's notify-don't-act rule applying
unchanged and for the same reason: an implicit trigger would turn an unattended Run into a
benchmark suite. It reaches the measured tier only — a hand-written `[routing]` entry is **never
demoted**, however badly its pair performs, because it is the operator's decision and this system
does not overrule those — and being part of **Routing** the replacement it installs is in force
in every mode (ADR-0037), a serial **Iteration** as much as a **Lane**. A serial Run nonetheless
demotes nothing, for a narrower reason than the **Parallel mode** scope it used to inherit: a
**Lane contribution** is a Lane's record and serial opens none, so the tally is empty.
_Avoid_: rollback, regression.

### The runner family

**Language path**:
One independently versioned and gated stream of git-loopy development for a
host-language stack inside the shared repository. Paths share interoperability
authorities but never wait on another path's implementation, Release line, or
feedback loops.
_Avoid_: separate repository, family member, port (one implementation within a path).

**Path manifest**:
The repository record that names one **Language path**'s Release authority,
**Contract support**, Event-schema support, members, artifacts, and **Path gate**.
It is the authority CI and publication read instead of inferring path ownership
from directories. Its compatibility declarations only advance; removing support
requires an explicit retirement decision.
_Avoid_: package manifest, workflow matrix, path configuration.

**Path baseline**:
The last stable family Release a **Language path** shipped in, and the exact contract and
schema support that Release proved, with any **Owed waivers** it already carried. A path
advances from that snapshot without rewriting or inheriting another path's later history.
_Avoid_: fork point, initial version, copied version.

**Dormant path**:
A **Language path** held at its last declared **Release version** and declared
**Contract support** while another path advances. Its own or still-supported
shared surfaces remain gated, but newer contracts create no debt for it. It keeps
the **Owed waivers** its **Path baseline** carried, frozen, and gains no new one,
and its issues are **Pool exclusions** until it resumes.
_Avoid_: deprecated path, retired port, unsupported code.

**Path artifact**:
A published artifact owned and versioned by exactly one **Language path**.
Another path may consume a compatible release through a contract or schema, but
never shares its Release identity.
_Avoid_: shared-version artifact, family artifact, duplicated artifact.

**Runner family**:
The compatibility family of git-loopy **Language paths** sharing the brand,
**Wrapper contract** series, **Event schema**, and **Conformance suite** vocabulary.
Paths may support different contract versions and Release independently;
interchangeability is limited to their common declared compatibility surface.
_Avoid_: variants, flavors, backends.

**Orchestrator**:
The host-language half of a runner — the loop logic and `gh` / `git` / `copilot` plumbing
(collection, discrimination, run, auto-close, **Strike** accounting, **Checkpoint**, push,
**Config**, OTel). Each language port is a distinct Orchestrator; every Orchestrator drives the
one shared **TUI helper** and emits the one **Event schema**.
_Avoid_: driver, engine; wrapper (the *contract* is the Wrapper contract — the *code* is the
Orchestrator).

**TUI helper**:
The live-interface renderer owned and versioned by the Python **Language path**.
The Python Runner hands it the terminal for a TTY **Run**. The dormant **shell**
and **PowerShell** paths may consume a compatible helper through the **Event
schema**, without inheriting its Release identity. It is one **Path artifact**
used across paths, not a Rust Language path or a separate renderer per Orchestrator.
_Avoid_: "the TUI" (ambiguous with the Python Textual app), frontend, renderer (collides with the
Python `Renderer`).

**Event schema**:
The versioned JSONL event vocabulary **Orchestrators** emit and live-interface
artifacts and replay logs consume — low-level live records plus authoritative
lifecycle and accounting records sharing one envelope and fixed type literals.
Each **Language path** declares the versions and capabilities it emits or consumes;
cross-path compatibility is negotiated rather than inferred from Release equality.
_Avoid_: log format, event stream (as the name), telemetry.

**Insight capability**:
An **Orchestrator**'s declaration that its runtime can truthfully supply a particular
**Dashboard** signal. An unavailable signal remains unknown rather than being
estimated; zero and an empty set mean the signal was observed and nothing occurred.
A declaration is what tells an empty cell that will never fill from one that has not
filled yet — an operator who cannot tell them apart waits for a figure that is not
coming.
_Avoid_: renderer feature, best-effort metric.

**Wrapper contract**:
The versioned language-neutral behavioural specification **Language paths** may
implement at different supported versions —
`ready-for-agent` collection, the `## What to build` + `## Acceptance criteria` discriminator, the
pool-whitelisted `Closes/Fixes/Resolves #N` backstop, progress/**Strike** accounting,
**Checkpoint** + push, the exit-code table, and the `GIT_LOOPY_*` env surface. Versioned in
`docs/wrapper-contract.md`; enforced within each path's declared **Contract support**
by the **Conformance suite**.
_Avoid_: runner contract, "the spec" (informal).

**Contract support**:
The newest **Wrapper contract** version a **Language path** declares and proves.
Two paths are behaviourally interchangeable only within the contract surface both
support; neither path's newer features create debt for the other.
_Avoid_: contract pin, latest contract, family parity.

**Path gate**:
The blocking feedback-loop set owned by one **Language path**. A shared-authority
change fans out to every path whose **Contract support** includes the affected
surface; unrelated paths never block one another.
_Avoid_: family gate, repository gate, advisory suite.

**Conformance suite**:
The language-neutral fixture set — golden cases for the discriminator, the close-keyword regex,
progress/strike accounting, and the exit-code table — that each **Language path**
runs through its declared **Contract support**. Every member of that path must
claim or role-waive every fixture in that surface; newer fixtures create no
obligation until the path advances its support.
_Avoid_: parity test (the retired two-runner name), integration tests.

**Fixture claim**:
A member of the **Runner family** exercising a **Conformance suite** fixture: its own suite reads
that fixture's bytes while it runs, takes an assertion's expected value out of them, and compares
it against what the member's production seam returns. The test is falsifiable — mutate an expected
field one of that member's asserted cases reads, and that member's suite goes red. A filename in a
README, a doc comment or production code no test drives is a mention, and a mention claims nothing.
One qualifying case is a claim; how much of the fixture a member covers is a separate question.
Every fixture inside a path's **Contract support** is claimed or waived by every
member of that path; the verdicts live in `conformance/fixture-claims.json`.
_Avoid_: mention, reference, coverage; claim unqualified (that word's other job here is the
**Lease** a run takes); **Permanent waiver** and **Owed waiver** (the two ways a fixture is
accounted for *without* being exercised).

**Permanent waiver**:
A recorded verdict that a **Conformance suite** fixture is outside a member's role — a packaging
fixture for an Orchestrator that ships no packaging channel, a discriminator fixture for a
**Dashboard** that never reads an issue. It carries a reason and nothing else, because there is
nothing to fix. Available only where the **Wrapper contract** or an accepted ADR puts the
responsibility outside that member's role: the kind is a judgement about role, never about effort,
so "nobody has got to it" is an **Owed waiver** every time, and so is a silence in the contract.
_Avoid_: **Owed waiver** (that one is debt and carries a tracking issue; a gap relabelled permanent
is debt made invisible), **Pool exclusion** (a human's authoring mistake in an issue — a different
subject that only shares the shape of the sentence), skip, exemption, "not applicable".

**Owed waiver**:
A recorded verdict that a member *should* exercise a **Conformance suite** fixture and does not. It
is a gap, so its entry must carry a **tracking issue** alongside its reason: the register is where
the debt is *recorded*, and the tracker is the only place it is ever *scheduled*. Recording today's
owed waivers is what lets the register land green and ratchet, red the first time a fixture arrives
unaccounted for.
_Avoid_: **Permanent waiver** (that one has no issue because there is nothing to fix), **Pool
exclusion** (that is a human's authoring mistake, reported so a human fixes the *issue*), known
failure, TODO, backlog entry.

### Parallel execution

**Parallel mode**:
The execution mode in which the runner works several independent issues at once,
each isolated in its own **Issue clone**. The Python Runner is always in it: a bare
`git-loopy` uses **Rolling dispatch**, and the serial loop is an **Iteration
driver** for a Run with no Lane work, announced only by the degraded and
serial-fallback Events. Shell and PowerShell declare `parallel_mode`
unsupported and keep an operator-selected Lane cap they refuse above 1
([ADR-0067](docs/adr/0067-python-retires-the-mode-switches.md)).
_Avoid_: concurrent mode, multi mode, opt-in mode.

**Rolling dispatch**:
The **Parallel mode** scheduling model that continuously refills reusable **Lanes**
instead of grouping them behind a barrier. It fills toward the **Lane cap** while
eligible work and **Integration** admission capacity exist; Issue clone setup, Lane work,
and Integration may overlap.
_Avoid_: Wave, batch, cohort, sliding window.

**Lane**:
One reusable concurrent execution slot in **Parallel mode**. A Lane works one
**Parallel-safe** issue at a time in its own **Lane workspace** and branch, retains
that issue through review and remediation, then becomes available for refill once
the reviewed branch is admitted to **Integration** or reaches **Review handoff**. Shown as one
active row in the **Dashboard**, with its own timer and **Log**.
_Avoid_: worker, thread.

**Lane workspace**:
The private working surface of one **Lane contribution**, now an **Issue clone**
rather than a shared-directory worktree. It is ephemeral, keyed by **Run**, setup
attempt and issue, and retained only when **Salvage** or reclamation cannot finish safely.
_Avoid_: sandbox, scratch directory, shared worktree.

**Issue clone**:
The self-contained clone in which one issue's **Agents** work, with its own refs
and config and read-only access to the source clone's objects. It is a **Lane
workspace**, or the private working surface of any serial **Iteration** or a
sandboxed **Recovery**, and supplies the issue-local writable boundary when a
**Sandbox** is enabled.
_Avoid_: linked worktree, shared git directory.

**Salvage**:
Committing a **Lane workspace**'s dirty tree to its own Lane branch as a **Checkpoint** —
the existing message and trailer verbatim, so close-keyword-free — before the directory is
reclaimed. It is what lets reclamation carry no retention policy: nothing is destroyed, so a
workspace is preserved on exactly one condition, salvage itself failing, which is the one
case where reclaiming would lose work. Salvage emits no **Event**, not even a Checkpoint
one, because reclamation is not issue work and a **Queue** row for it would trace
work that did not happen. Both a live Run reclaiming its own workspaces at
Stop/exit and a later **Sweep** reclaiming a dead Run's residue perform Salvage. So does a
remote Run's **Teardown**, where work it cannot preserve outlives the Run only by Teardown's
fixed delay: the one case in which reclamation destroys work.
It makes cancelled work *recoverable, not resumable*:
a later Run mints a new Lane branch for the issue rather than continuing the salvaged one,
which is what lets a Stop cancel safely without pretending the work will be picked up.
_Avoid_: stash, rescue, auto-commit, recovery, resume.

**Lane contribution**:
One **Parallel-safe** issue's end-to-end unit of **Parallel mode** work, beginning
when its Lane agent session starts and ending at green publication or a terminal
unpublished handoff. It persists through parking, **Integration**, and **Recovery** even
after the reusable **Lane** moves on. It is the **accounting unit** of Parallel mode,
not the **Lane** slot: it owns its own boundary events, its own **Consumption** and
timing, its own **Summary** row, and its own durable record entry, so a refilled slot
never inherits or overwrites them. It is *not* an **Iteration** — there is no barrier
round to number — so it carries no Iteration number.
_Avoid_: parallel Iteration, round, Wave, session.

**Lane cap**:
The configured upper bound on concurrent **Lane** work. It is a safety and resource
ceiling, not a utilization promise: **Rolling dispatch** may deliberately leave capacity
idle when the eligible **Pool** is small or **Integration** applies backpressure.
_Avoid_: worker count, target concurrency.

**Effective Lane limit**:
The number of **Lanes** **Rolling dispatch** may actually fill right now. It starts at
the bound **Execution host**'s declared capacity (the **Lane cap**) when host load is
observable, or at the static-safe `min(Lane cap, 3)` fallback when it is unobservable. Missing credit
telemetry or an unset credit budget alone does not force an observable host to three.
It contracts under sustained 429, AI-credit, host/setup, or **Integration backlog**
pressure, and expands one Lane at a time against sustained evidence of health — never
above the Lane cap, which never moves; a Run whose host load was unobservable at startup
cannot expand beyond the static-safe fallback. Capacity is not a promise of eligible
`parallel-safe` supply, and Integration backpressure can prevent refill. It may reach
zero, at which point started work and Integration still drain; nothing is cancelled
for it. A pressure signal the Run cannot observe is shown unknown and never estimated,
which also means it can never be used to justify an expansion.
_Avoid_: dynamic cap, current cap, throttle, adjusted Lane cap.

**Pressure signal**:
One authoritative input to the **Effective Lane limit**: observed 429s, AI-credit burn
against an explicitly configured ceiling, host/setup load against a configured budget, or
the Run's own **Integration backlog**. Only the strongest active signal governs a
transition, and a signal the Run cannot see is _unknown_ — never zero, never estimated, and
never usable as evidence of health.
_Avoid_: metric, load factor, health score.

**Integration backlog**:
The bounded set of finished Lane branches admitted to **Integration** but not yet
published. Admission is FIFO and its high-water mark is two — one contribution
integrating plus one waiter; a third finisher parks. A full backlog applies
**Integration backpressure**, preventing unbounded branch staleness and wasted API
capacity.
_Avoid_: Queue (the per-Run issue ledger), merge queue.

**Integration backpressure**:
The rule that a full **Integration backlog** stops **Rolling dispatch** from starting new
Lane work. It is a refill bound, not a pause: Lanes already running finish normally, and
the moment a backlog slot frees, refill resumes. It is why the **Lane cap** is a ceiling
rather than a utilization promise.
_Avoid_: throttling, pausing, draining.

**Integration stage**:
The private worktree a **Lane contribution** is merged into and gated in before anything
reaches the base branch. Each contribution gets its own stage, and **Recovery**
reuses the stage its contribution is already in. Because the stage is
private, a red or conflicting result is never observable on base and there is nothing to
undo. Unlike an **Issue clone**, it remains a worktree on a branch in the
**Reserved branch namespace**.
_Avoid_: integration branch, staging area, merge queue entry.

**Reserved branch namespace**:
`git-loopy/`, the branch prefix the runner cuts every branch of its own under — a
**Lane workspace**'s branch and its **Integration stage**'s alike — and which nothing else
in a repository may claim. It is the *only* thing that decides whether a leftover workspace
is git-loopy's to reclaim. A location can never decide it: workspaces once lived in a
sibling directory that an operator's own worktrees could share, so reclaiming by path
would take work git-loopy was never given.
_Avoid_: branch prefix, runner branches, worktree directory.

**Sweep**:
Reclaiming residue **no live Run owns** — a dead Run's **Lane workspaces**, its resolved
branches, the empty directories every reclaimed workspace leaves behind, and old Run logs
under **Retention**. It runs at the
start of every Run, for that Run's dead predecessors, and on demand as `git-loopy sweep`
(with a dry run) for when nothing is running at all. Liveness needs no new mechanism: the
per-Run control artifact's advisory lock already says *lock free ⇒ Run dead ⇒ its
workspaces are reclaimable*, which is what covers the hard kill and the lost power cable
that no in-process handler can. A dirty tree is **Salvaged** first. A branch is collected
by **resolution** — merged into base, or its issue closed — never by merged-ness alone,
which structurally cannot see a closed issue's unmerged branch. Resolution stops at a
**Checkpoint** tip: a closed issue is evidence about the issue, not about work its author
never chose to commit, so a salvaged branch outlives the sweep that rescued it. A sweep is
invisible: it emits no **Event**, produces no **Strike**, never appears in a Run's
**Summary**, and prints nothing when it reclaimed nothing.
_Avoid_: cleanup, garbage collection, prune, reap (as the name for this step).

**Retention**:
The count-based history window that keeps each worktree's newest **Runs** for
**Reusable routes**, with a Run's trace, diagnostics and control artifacts treated as
one unit. Older Runs may be reclaimed by the **Sweep** only when provably finished;
live or unknown Runs are preserved, and Run **Summaries** are kept indefinitely.
_Avoid_: log rotation, expiry, compression, workspace reclamation.

**Integration**:
The serialized **Parallel mode** stage that consumes the **Integration backlog** one
contribution at a time. It merges each Lane's contribution only through its last agent
commit, excluding trailing **Checkpoints**, into a private **Integration stage**,
re-runs the feedback loops *there*, and only then publishes the verified result
to the base branch and closes the issue — the issue is closed only after its contribution
is verifiably published green.
A Checkpoint-only contribution publishes nothing and ends **no-progress** with its
session ending, leaving the issue open. Checkpoints are preserved separately as
issue-addressed remote **Breadcrumbs**, not as base advancement.
Where base has a configured upstream, the Python Runner also requires an acknowledged
push of current base there before closure; a failed push leaves the issue open with its
work on local base. With no upstream, local is the whole publication.
A conflicting or loop-failing contribution enters
**Recovery** in that same stage, and an exhausted Recovery ends in a **Recovery handoff**
to the serial path. Runner-owned — it never waits on a human.
_Avoid_: merge (as the name for this step), landing.

**Recovery**:
The bounded, runner-driven repair of a **Lane contribution** whose private merge
conflicted or whose feedback loops ran and failed, using a fresh **Agent** on its own
**Routed pair** in the same **Integration stage**, outside the **Lane cap** and the Run's
iteration cap; its **Consumption** and commits belong to that contribution.
A timed-out gate is inconclusive, so it is re-run without an Agent within the same
three-attempt bound; persistent timeouts end in **Recovery handoff**, not a red judgment
of the change (ADR-0020).
_Avoid_: auto-resolution, resolution session, retry, rescue.

**Recovery handoff**:
How a **Lane contribution** ends when **Integration** cannot publish it — usually because its
**Recovery** was exhausted, otherwise because no **Integration stage** could be cut for it or
its publication could not be made: the contribution finishes unpublished, its Lane branch is
kept as a **Breadcrumb**, and the Run latches serial demand for the issue. Lane ownership
is retained until a charged attempt finalizes, or a later serial **Iteration** charges a
**Strike**; only then may an issue below its per-Run Strike budget take another Lane
(ADR-0070). An issue at its budget stays **skipped** for the Run. It is not a
**Serial fallback**, which is a serial
**Iteration** worked because no **Parallel-safe** candidate was eligible.
The wire nevertheless carries it as the `serial_fallback` reason of
`wrapper.contribution.end` and `wrapper.serial.requested`, a literal kept for
compatibility.
_Avoid_: serial fallback, fallback (for this step), demotion.

**Breadcrumb**:
A preserved reference to unfinished issue work, such as an unpublished Lane branch
after a **Recovery handoff** or a **Salvage** Checkpoint. It lets an operator recover
work by hand; it is not a retained Lane workspace and does not cause a later Run to
resume that contribution.
_Avoid_: retained directory, automatic resume, published result.

**Parallel-safe**:
A `ready-for-agent` issue a human has additionally asserted is independent and
well-scoped enough to be worked in its own **Lane**, concurrently with others.
Carried as a triage label alongside `ready-for-agent`; the runner never infers it.
_Avoid_: independent, parallelizable (as the label name).

**Serial-required**:
Eligible `ready-for-agent` work that is not **Parallel-safe** and therefore can only be
worked as a serial **Iteration** — the unlabelled issues, pull requests, and
local-markdown items a **Parallel mode** Run must still drain. It is invisible to
**Rolling dispatch**, whose **Pool** membership cache only ever surfaces Parallel-safe
candidates, so the runner discovers it by its own reading of the Pool. Finding any
latches serial demand: refill stops, started Lane work drains (the **Serial drain**), and
one unchanged serial Iteration is granted exclusive use of the base worktree before
**Rolling dispatch** gets one full refill turn back — except while a **Pin**'s serial
Iteration could not read the pin, which keeps serial ownership for it (ADR-0032).
_Avoid_: plain work, non-parallel work, leftover.

**Serial drain**:
The span between a **Parallel mode** Run latching serial demand and the serial **Iteration**
it is granted. Refill stops at once and nothing is cancelled: every started **Lane
contribution** — setup, session, parked branch, **Integration** and **Recovery** — finishes
first, so the span ends only at full quiescence. Its length is set by the cohort in flight
when the latch landed, so Lanes the Run never opened add nothing. A **Pin** that is
**Serial-required** latches before the first reservation, so its Iteration meets an empty
pipeline and has no drain
([ADR-0074](docs/adr/0074-the-serial-drain-waits-for-the-whole-lane-cohort.md)).
_Avoid_: stall, pause, **Wind-down** (that is a Stop or a cap, not serial demand).

**Serial fallback**:
A serial **Iteration** a **Parallel mode** Run works because **Rolling dispatch** found
no eligible **Parallel-safe** candidate. Because eligibility is a human assertion, the
usual cause is that nothing carries the label. So every fallback is named to the
operator and carried
as a `wrapper.parallel.serial_fallback` **Event** with the eligible count and a reason
that separates "nothing carries `parallel-safe`", "this Run already worked them all",
and "the ones there are could not be read". A serial Iteration running *alongside*
remaining eligible Lane work is interleaving, not a fallback. Nor is the `serial_fallback`
reason on `wrapper.contribution.end` or `wrapper.serial.requested`: that names a
**Recovery handoff**.
_Avoid_: degraded mode, serial mode, **Parallel degrade** (that is the whole-Run one),
**Recovery handoff** (that is Integration's).

**Parallel degrade**:
A **Parallel mode** Run whose **issue source** has no **Parallel-safe** concept at all,
so no **Lane** can ever be filled and every issue is worked as a serial **Iteration** for
the whole Run. It is correct behaviour and not a **refusal** — the fallback works the same
issues to the same outcome and strands nothing, which is the rule that separates the two:
refuse when the missing thing is a property of the *distribution*, degrade only when the
fallback reaches the same outcome. But a degraded Run is byte-identical to a serial Run
underneath a banner announcing a **Lane cap**, so it says so once, immediately after that
banner, as a `wrapper.parallel.degraded` **Event** naming the source and the unused cap.
Distinct from a **Serial fallback**, which is one Iteration of a Run that *could* fill a
Lane: triage fixes that one and nothing inside the Run fixes this one.
_Avoid_: serial fallback, degraded mode, silently serial.

**Wave** _(historical)_:
The retired barrier round of the original **Parallel mode** design (ADR-0008): a fixed
cohort of **Lanes** dispatched together, every Lane waiting at the barrier before
**Integration** ran and the next cohort started.
[ADR-0020](docs/adr/0020-rolling-dispatch-with-bounded-green-integration.md) replaced it
with **Rolling dispatch**, which has no round at all. The term is retained *only* as
historical vocabulary — for reading ADR-0008 and ADR-0009, for the comments and live-state
identifiers that still describe per-Wave reset semantics, and for replay logs that carry
`lane_issue` and no contribution identity. Those legacy traces stay readable and are never
reinterpreted as **Lane contributions**. Nothing new is described as a Wave: the unit of
Parallel work is the **Lane contribution**, the concurrency bound is the **Lane cap**, and
the ordering constraint is the **Integration backlog**.
_Avoid_: using it for anything current — say **Lane contribution**, **Lane cap**, or
**Rolling dispatch** instead.

**Publication reconciliation**:
The restart-time reconciliation of an interrupted **Integration** publication against
durable evidence of its identity and landed result. Distinct from **Recovery**, which
repairs a contribution in its private **Integration stage**.
_Avoid_: Recovery, Sweep (as synonyms).

### Board (accepted design)

These terms complete the vocabulary of
[ADR-0080](docs/adr/0080-the-tracker-is-the-board-and-its-states-are-derived.md). The
existing **Readiness**, **Blocked**, **Lease**, **Queue** and **Status** entries above
describe current behavior and keep their meanings; this decision record does not
establish delivery acceptance.

**Board**:
Every executable issue in the tracker, each shown in one **Board column**. The tracker
is the board's only record: the board holds no state of its own, and what it changes it
writes back to the tracker. Planning documents are not on it, except as the parent of
the tickets made from them.
_Avoid_: kanban database, backlog, Queue (which belongs to one **Run**).

**Board column**:
Where one issue stands on the **Board**, computed from the facts **Pickup** reads and
never stored as a label. The columns are Triage, Todo, Ready, Running, Review, Blocked
and Done. Two of their names differ from the glossary on purpose. The Blocked column
means the issue waits on a human. An open dependency, which this glossary calls
**Blocked**, appears in Todo together with **Awaiting merge**. Because the column comes
from the same rules as Pickup, Ready shows exactly the issues a Run would admit.
_Avoid_: state label, Status (that is an issue's lifecycle within one Run), Blocked
unqualified when the column is meant.

### Web client (accepted design)

These terms complete the vocabulary of
[ADR-0107](docs/adr/0107-the-web-client-renders-on-the-server-and-ships-no-client-build.md),
within the lifecycle of
[ADR-0081](docs/adr/0081-the-web-board-is-a-foreground-loopback-client-of-the-clone.md). The
existing **Dashboard**, **Log** and **Attach** entries above describe the terminal client and
keep their meanings. Once the Web client ships, a Run's **Dashboard** is that Run's screen in
either client. This decision record does not establish delivery acceptance.

**Web client**:
The foreground **Run** client that `git-loopy web`, or `--web` on a Run launch, starts for one
clone, showing browsers the **Board**, the clone's Runs, each Run's **Dashboard** and the
completion figures. A browser tab is not a Run client; the Web client is.
_Avoid_: web board (the **Board** is one of its screens), web frontend, web UI, web server.

**Card drawer**:
The panel a **Board** card opens: one issue's details and dependencies, its attempts and
**Review verdicts**, its activity, and its **Log** from the Run that holds it.
_Avoid_: issue page, detail view, modal.

### Task-graph closure (accepted design)

These terms complete the vocabulary of
[ADR-0082](docs/adr/0082-an-acceptance-ticket-closes-a-code-graph-and-the-orchestrator-closes-its-spec.md).
The existing **Readiness** and **Closed** entries above describe current behavior and keep
their meanings; this decision record does not establish delivery acceptance.

**Acceptance ticket**:
The last executable ticket of a Spec's graph of two or more tickets. Every other ticket in
the graph blocks it, so it becomes Ready only once their work is integrated. Typed `test`,
it proves each of the Spec's User Stories with an acceptance test on the integrated base,
and files each story nothing delivered as a `needs-triage` Follow-up that blocks it. To the
Runner it is an ordinary issue.
_Avoid_: synthesis card, root finalizer, integrate-and-verify ticket (a wide refactor's
green point).

**Spec closure**:
The **Orchestrator** closing a `Spec:` or `PRD:` planning document as completed when one of
its own closures leaves none of that document's child tickets open. A human's closure never
triggers it, and it never closes a `wayfinder:map`.
_Avoid_: cleanup, root finalizer, Spec acceptance.

### TUI helper ownership (accepted design)

This term completes the vocabulary of
[ADR-0083](docs/adr/0083-the-tui-helper-is-a-python-path-artifact-and-the-1-0-0-cut-waits-for-its-parity-baseline.md).
Once delivered, the **TUI helper** is a **Path artifact** of the Python path, implemented in
Rust, and the shell and PowerShell paths consume it through the **Event schema**. No Rust
path is declared until a Rust Orchestrator exists. The existing **TUI helper** and
**Orchestrator** entries above describe current behavior; this decision record does not
establish delivery acceptance.

**Helper baseline**:
The newest verified, downloadable **TUI helper** published at or below a Python
**Release version**, which `update` installs. A Python stable at or above 1.0.0 needs one
that renders every **Status** and Event it emits.
_Avoid_: Path baseline, helper version.

### Concurrency proposals (accepted design)

This term completes the vocabulary of
[ADR-0084](docs/adr/0084-lane-eligibility-stays-opt-in-and-a-footprint-backs-each-proposal.md).
The existing **Parallel-safe** and **Serial-required** entries above describe current
behavior and keep their meanings; this decision record does not establish delivery
acceptance.

**Footprint**:
The paths a ticket is expected to change, together with any shared counter or registry it is
expected to bump, such as a contract version or a document number. The **Planner** states one
with every `parallel-safe` proposal as the evidence the **Loop engineer** approves; it lives
in the approved graph revision, and no **Agent**, **Reviewer** or **Orchestrator** reads it.
_Avoid_: blast radius (a wide refactor's spread), touch set, change set.

### Completion measurement (accepted design)

These terms complete the vocabulary of
[ADR-0085](docs/adr/0085-completion-counts-verified-closures-and-a-completion-proof-gates-the-1-0-0-cut.md).
The existing **Queue**, **Closed**, **Spec closure**, **Proving task** and **Trial**
entries above describe current behavior and keep their meanings. This decision record
does not establish delivery acceptance.

**Completion rate**:
The share of a **Run**'s worked **Queue** rows, the issues it bound at least once, that
end in the **Orchestrator**'s own closure on an approved **Review verdict** in that Run.
Every worked row counts: a block, a handoff, a **Stop** or the end of the Run leaves it
in as a non-completion. A closure by a human or an Agent is not a completion.
_Avoid_: close rate (the unverified measure before 1.0.0), success rate, throughput.

**Eventual completion rate**:
The share of picked-up issues that some **Run** eventually completes. It is reported
beside the **Completion rate** and shows whether work is being abandoned.
_Avoid_: closure rate.

**Story gap**:
A User Story that a Spec's **Acceptance ticket** found no closed ticket delivered. The
ticket files it as a `needs-triage` Follow-up that blocks it. Gaps per User Story are
the quality figure of a **Spec closure**.
_Avoid_: missed story, Spec failure.

**Completion proof**:
The paired working of the same admitted **Proving tasks** under the last stable release
before 1.0.0 and the 1.0.0 candidate, with each **Task type**'s **Routed pair**, the
pins and the **Config** held fixed. The same oracle, gate and blind **Review verdict**
judge both arms. It shows non-regression, never a lift or a confidence level. The
**Rehearsal** refuses a Python stable at or above 1.0.0 without a committed record of a
passing proof. It is not a **Calibration**, and it works within no **Run**.
_Avoid_: replay (the event log's word), benchmark, evaluation.

**Completion check**:
A read-only verdict on whether one identified **Run** completed an explicitly named
set of issues with the required evidence. Distinct from the comparative research
**Completion proof**; delivery is tracked by #674.
_Avoid_: finalizer, Completion proof (as synonyms).

### Stable surface (accepted design)

These terms complete the vocabulary of
[ADR-0089](docs/adr/0089-1-0-0-promises-an-explicit-stable-surface-and-removes-what-0-x-deprecated.md).
The existing **Config**, **Skill policy**, **Minimal Skill policy**, **Route policy** and
**Release version** entries above describe current behavior and keep their meanings. This
decision record does not establish delivery acceptance.

**Stable surface**:
What the Python path promises from one major **Release version** until the next, written
as an explicit allow-list. It lists the commands and their documented flags, the exit
codes, **Config** and its strict loading, the documented `GIT_LOOPY_*` variables, the
tracker vocabulary, where custom Run instructions live, the machine-readable outputs, and
the versioned authorities, through the versions the **Path manifest** declares. Anything
it does not list may change in any Release. A minor may add or deprecate an item. Only a
major removes one, and only an item some 1.x minor already deprecated. Semantic Versioning
calls it the public API.
_Avoid_: public API unqualified, supported interface, "everything documented".

**Migration aid**:
A command, flag, repair or refusal whose only job is moving 0.x state forward, such as
`route-labels migrate`, the keep-or-migrate choice, and `update`'s repairs of retired
**Config**. None is on the **Stable surface**, so a 1.x minor may drop one once the state
it moves is gone. The refusal of a removed `GIT_LOOPY_*` variable is the exception, and it
stays until 2.0.0, because an environment variable nothing refuses is silently ignored.
_Avoid_: shim, compatibility layer.

### Dormant baselines (accepted design)

This term completes the vocabulary of
[ADR-0091](docs/adr/0091-a-dormant-path-stands-at-the-last-stable-family-release-carrying-its-owed-debt-frozen.md),
which also sharpens the **Path baseline** and **Dormant path** entries above. The existing
**Conformance suite**, **Fixture claim**, **Owed waiver** and **Pool exclusion** entries
describe current behavior and keep their meanings. This decision record does not establish
delivery acceptance.

**Introduction version**:
The **Wrapper contract** version at which a **Conformance suite** fixture first appeared,
recorded once and never edited. A member owes a **Fixture claim** or a waiver only for the
fixtures whose introduction version is at or below its path's **Contract support**.
_Avoid_: contract pin, fixture revision (both name a fixture's latest change).

### Run residence (accepted design)

These terms complete the vocabulary of
[ADR-0093](docs/adr/0093-agents-work-in-copilots-sandbox-and-a-run-may-reside-remotely.md) and
[ADR-0099](docs/adr/0099-a-remote-run-preserves-its-work-halts-and-azure-deletes-it.md) and
[ADR-0101](docs/adr/0101-a-remote-run-preserves-its-runner-record-for-the-laptop-to-import.md), and
record decisions whose delivery has not yet been accepted. The **Isolation
grade** and **Execution host** entries above keep their meanings: a Sandbox does not change
a host's grade, and a Run residence does not change a host's placement.

**Run residence**:
Where a whole **Run** lives for its lifetime, its **Orchestrator** and every **Agent**
included: `local` (the operator's machine, so the Run ends with it) or `remote` (a machine
that keeps the Run going after the operator's terminal and laptop are gone). `local` is
the default; a Run resides remotely only when the operator asks for it. Every issue's
Agents work in their own **Sandbox** in either residence.
_Avoid_: Run placement, Run host, remote Execution host (an Execution host places one
**Lane contribution**, not a Run).

**Teardown**:
What happens to a remote **Run**'s microVM once its **Orchestrator** has exited, for any reason.
Every **Issue clone** is **Salvaged**, everything a local **Sweep** would keep is preserved as
**Breadcrumbs**, and whatever could not be preserved is named on its issue. The Run's own record,
its Runner events and its **Summary**, is preserved for a laptop client to import; only its
diagnostics are lost. The microVM then stops,
and it is deleted after a fixed delay. Teardown begins only once the Run has ended, unlike
**Wind-down**, and it is never a side effect of **Detach**.
_Avoid_: retention (trace history), cleanup, reaping, shutdown.

### Shell resumption (accepted design)

These terms complete the vocabulary of
[ADR-0105](docs/adr/0105-a-resumed-shell-path-cuts-its-own-releases-and-records-the-helper-release-it-consumes.md)
and [ADR-0106](docs/adr/0106-a-resumed-shell-path-is-delivered-outside-runs-and-activates-in-one-approved-change.md).
A resumed non-Python path also qualifies the identity it reports with its path's name, as its tag
namespace already does, and a **Dormant path** resumes at its **Path activation**. The existing
**Release version**, **Path artifact** and **TUI helper** entries above describe current behavior
and keep their meanings; these decision records do not establish delivery acceptance.

**Consumed Release**:
The exact Release of another path's **Path artifact** that one Release of a consuming
**Language path** was proven with and installs. The consumer measures drift against it, and it
never becomes the consumer's own **Release version**.
_Avoid_: helper pin (**Pin** names an issue), pinned helper, shared version.

**Path activation**:
The one approved **Path manifest** change that ends a **Dormant path**: the path becomes active and
declares the **Contract support** it has proved. Work delivered before it leaves the path dormant,
and the path's issues stay out of every **Run** until it merges.
_Avoid_: resumption (the whole effort that ends in Path activation), reactivation, and bare
"activation" where an issue's activation at **Pickup** could be meant.

### Skills project

These terms define the **Skills project** structure implemented under
[ADR-0109](docs/adr/0109-git-loopy-owns-the-skills-project.md).

**Standalone installation**:
A single public **Skill** installed for an agent client, usable in every
supported mode without a **Runner** or any other installed Skill. The Skill
may still require tools, permissions or project configuration.
_Avoid_: full catalog install, dependency-free Skill.

**Catalog snapshot**:
The immutable set of public Skills, **Agent profiles** and license notices
that belongs to one build of the Python **Runner**. It determines what to
install, not which Skills a **Run** may use.
_Avoid_: installed catalog, Skill catalog, Skill policy.

## Relationships

- A **Skill baseline** seeds a **Skill policy**; later **Skill catalog** changes do not
  expand that policy.
- A **Run** resolves one **Effective Skill policy** before work begins. Every
  **Required Skill** must belong to it, and every serial **Iteration** and parallel
  **Lane** shares it.
- A **Run** has many serial **Iterations** and/or parallel **Lane contributions**.
- An **Iteration** is offered one **Pool** and produces at most one **Active issue**.
- A **Queue** belongs to exactly one **Run** and aggregates every issue seen across
  its serial **Iterations** and parallel **Lane contributions**, keyed by issue.
- An **Active issue** is the **Pool** member bound by the Orchestrator's authoritative
  activation record.
- A serial **Iteration** binds to at most one **Active issue**, at **Pickup**, before its
  agent session starts — as a parallel **Lane** does. The **Working marker**, closure,
  commit and single-member-**Pool** paths that once bound it are retained only to replay
  streams recorded before that reversal (ADR-0032).
- The **Dashboard** shows the **Queue**; selecting a row opens that issue's **Log**.
  Each issue has its own **Log**, which accumulates across every serial **Iteration**
  and parallel **Lane contribution** that worked it.
- The **Activity** band shows one **Activity window** per live **Agent**; each window
  renders the same lines as that Agent's issue **Log**, so the band is a live view of
  existing per-issue record rather than a record of its own.
- A serial **Iteration**, a **Lane**, and a **Recovery** attempt each
  run exactly one **Agent**. An **Agent** may spawn many **Subagents**, whose
  **Consumption** its own telemetry already carries.
- A **Checkpoint** is authored by the runner (not the agent) at a serial
  **Iteration** or Lane-work boundary and is attributed to the **Active issue**, but
  never counts as **Strike** progress. A Lane's Checkpoint stays off base and is
  preserved separately; only the Lane's agent commits enter **Integration**.
- **Consumption** is attributed to a scope: a serial **Iteration** or parallel
  **Lane contribution** (a **Summary** row's Cost), or an **Active issue** (the
  **Queue**'s per-issue Cost). Both resolve Cost through the same **Cost denomination**,
  so per-issue and accounting-row figures stay reconcilable.
- Cost is the **AI Credits** the harness reported billing, never a figure git-loopy
  recomputed from tokens and prices. The **Rate card** records the prices a **Run** was
  billed under and denominates nothing, so a Run without one reports Cost exactly as a
  Run with one does.
- A context cutover starts another **Iteration** pinned to the same **Active issue**;
  it does not create a sub-Iteration accounting entity.
- An issue's **Iteration breakdown** has one row per Iteration contribution; the
  Queue's Iteration count is the number of those rows.
- In **Parallel mode**, **Rolling dispatch** reuses **Lanes** continuously rather than
  grouping them into barrier-synchronized rounds.
- A **Lane contribution** belongs to one **Active issue** and may outlive the reusable
  **Lane** that began it while it parks, integrates, or recovers.
- The **Lane cap** is an upper bound; **Integration backpressure** may intentionally
  leave Lane capacity idle.
- A **Lane** works exactly one **Parallel-safe** issue at a time. Once its finished
  branch enters the bounded **Integration backlog**, the Lane can take another issue —
  unless that admission filled the backlog, in which case refill waits.
- **Integration** consumes that backlog serially, verifies each contribution in its own
  private **Integration stage**, then publishes it to base and closes the issue, so the
  **Queue** reaches **closed** the same way it does in serial mode.
- A **Recovery** attempt occupies no **Lane**: its contribution
  released its Lane at admission, so that slot refills while Recovery is still running.
  Recovery costs **Integration backlog** capacity, never **Lane cap** capacity.
- A contribution that never goes green is never published, so base only ever carries
  verified results and the base branch is never observed red.

## Example dialogue

> **Dev:** "If the agent works issue #12 across two different iterations, is that one
> queue entry or two?"
> **Domain expert:** "One **Queue** entry — the queue is keyed by issue, and its
> active time sums across every iteration that worked it. Those are two distinct
> **Iterations**, but the same **Active issue**."

## Flagged ambiguities

- `sandbox` meant both a disposable test repository (the **Assessment policy** and the
  release smoke) and containment of an Agent's commands — resolved: **Sandbox** is
  GitHub Copilot's own sandbox; the disposable repository is a sandbox repository, and
  neither is an **Isolation grade**.
- `queue` was used to mean both a single iteration's input set and the whole-run list
  of issues — resolved: the per-iteration input is the **Pool**; the whole-run,
  status-bearing list is the **Queue**.
- `current task` / `current issue` was used loosely for whatever the agent was doing —
  resolved: the issue a unit of work is bound to is the **Active issue**, bound by the
  runner at **Pickup** and confirmed by the agent's **Working marker**.
- `log` vs `transcript` were both used for the live per-issue output (the code's
  drill-in called it a "transcript"; the early UI also had a whole-run "Log" tab) —
  resolved: the single per-issue, timestamped, auto-scrolling record is the **Log**;
  "transcript" and the whole-run Log tab are retired.
- `commit` was ambiguous once the runner began authoring commits — resolved: an
  agent-authored commit is a plain commit and counts as progress; a runner-authored
  one is a **Checkpoint** and does not.
- `wave` vs `iteration` — resolved historically as parallel and serial round units, then
  superseded for Parallel mode by
  [ADR-0020](docs/adr/0020-rolling-dispatch-with-bounded-green-integration.md):
  **Rolling dispatch** has no barrier round. An
  **Iteration** remains the serial session/accounting unit; **Lanes** are reusable and
  **Integration** is a separate serialized stage. **Wave** is retained only as historical
  vocabulary and now has its own glossary entry saying so.
- `ralph` / `ralph-afk` / `copiloop` / `git-loopy` were used interchangeably for the tool —
  resolved: **git-loopy** is the framework, CLI, and brand (`git-loopy` as the distribution and
  console command, `git_loopy` as the importable Python package); the technique it orchestrates
  is the **Autonomous loop**. Two product brands are retired: **ralph-afk**
  (every `ralph` / `ralph_afk` identifier, the `ralph/` and `.ralph/` directories, and the
  `RALPH_*` env vars — ADR-0005) and **copiloop** (every `copiloop` / `Copiloop` identifier, the
  `copiloop/` and `.copiloop/` directories, the `copiloop.*` spans, and the `COPILOOP_*` env
  vars — ADR-0012), both in favour of `git-loopy`, `git_loopy`, `.git-loopy/`, and `GIT_LOOPY_*`.
  ADR-0005 had retained "Ralph loop" as the name of the *technique*;
  [ADR-0031](docs/adr/0031-encoded-workflows-retire-the-loop-name.md) retires that last use too, so `ralph`
  now survives only in the point-in-time records that narrate the renames.
- `the runner` / `the bash port` / `the script` were used loosely once a second and third
  language port arrived — resolved: the whole is the **Runner family**; a single member is a
  named **Orchestrator** (the Python, shell, PowerShell, or Rust Orchestrator); the shared
  live-interface binary is the **TUI helper**, distinct from the Python runner's own Textual
  renderer. "The runner" as a proper name is avoided (ADR-0013).
- `session` was proposed as a finer-grained Dashboard/accounting unit once context
  cutovers were introduced — resolved: every fresh agent session starts another
  **Iteration**, so no sub-Iteration Session concept is added.
- `completed` was used for any terminal Queue outcome — resolved: only **Closed**
  means the source issue actually finished. **Issue elapsed** is first activation
  through closure; **advanced**, **no-progress**, and **gone** keep an empty closure
  stamp.
- `context usage` was used for both cumulative observed tokens and live window
  pressure — resolved: **Context fill** is the current Iteration's live occupancy,
  **Observed tokens** is its cumulative token total, and **Consumption** is the
  scoped tokens-and-cost measure.
- `model` was used for both the run-wide configured choice and the choice one unit of
  work actually runs on, which diverge once **Routing** is configured — resolved: the
  run-wide setting remains the default, and the per-unit resolved-and-gated choice is
  the **Routed pair**, fixed at **Pickup**. The billed model reported in **Consumption**
  is a third, observed thing and is neither.
- `task type` was read as implying work order — resolved: a **Task type** selects a
  **Routed pair** only. Scheduling priority is a separate axis, now modelled as
  **Priority** and carried on its own label (ADR-0032); it must not be folded into the
  `task-type:` label vocabulary, and selection never reads a task type.
- `self-selected` was stated of the **Active issue** and `a serial Iteration has no
  pickup` of **Pickup** — resolved: both are reversed (ADR-0032). The runner picks the
  issue, in serial **Iterations** as much as in **Lanes**, so every unit of work has a
  **Pickup** and the **Working marker** confirms a binding it no longer creates.
- `read, never inferred` and `an open, operator-extensible taxonomy` were both stated of
  **Task type** — resolved: **both are reversed, and they reverse in opposite directions**
  (ADR-0029). Inference is now permitted, because a **Proving set** cannot be stratified
  without it and no `task-type:` label exists on any of the 334 closed issues; the taxonomy is
  now *closed*, because an unattended classifier that may invent keys writes them permanently
  into the tracker and silently corrupts those same strata. The invariant that survives is
  narrower and is the one that was actually load-bearing: **the label is authoritative, and
  the runner routes on the label rather than on content.** Inference happens once, before the
  label exists; routing never re-reads the body.
- `cost` was rendered in dollars, from a hand-authored list-price table git-loopy
  maintained itself, and was described as derived from **Consumption** by multiplying
  tokens by a per-model price — resolved: Cost is the harness's own reported billing,
  denominated in **AI Credits**, and no USD figure is published, because no surface the
  kit reads is denominated in dollars by its schema (ADR-0026, superseding one clause of
  ADR-0018). The table, the operator-supplied conversion rate and the estimate are
  deleted; the live **Rate card** replaces none of them, being provenance rather than
  arithmetic. An operator-supplied rate, an offline price fallback and any recompute of a
  figure the harness already billed all stay rejected.
- `assessment` / `analysis` / `conclusions` were used for the act of choosing which model
  each **Task type** should route to, implying a considered review of the project that
  produces a written judgment — resolved: it is a measured search, not a review, and the
  canonical term is **Calibration** (ADR-0027). It walks a price-ordered candidate list and
  stops at the cheapest **Routed pair** that clears the AGENTS.md gate on every
  **Proving task**, so its output is a measurement table and an argmax with **no written
  analysis and no prose conclusions at all** — a free-text rationale field is the
  inferential judgment the measurement replaced, returning by the back door (ADR-0028). The
  objective is inverted from the obvious reading: the gate is a bar rather than a gradient,
  so the target is the *cheapest* pair that reliably clears it, never the most capable one.
  A **Trial** is one candidate pair working one Proving task and is deliberately **not** an
  **Iteration** — it is attributed to a Calibration rather than a **Run**, and never ticks
  a **Strike**. All five terms those two decisions fixed have now shipped and hold their own
  **Language** entries: **Calibration**, **Proving set** (with **Proving task** beside it),
  **Trial**, **Measured routing** and — last to arrive, with
  [ADR-0030](docs/adr/0030-demotion-is-measured-per-pair.md) settling it — **Demotion**, so this
  resolution now *is* the glossary and promises no further term. One distinction the entries rest
  on is kept here, because it is a trap rather than a definition: the state Demotion writes is
  `provisional`, not `demoted`. ADR-0030 needed a *fourth* status precisely because the older
  `demoted` one **clears the pair** and falls through to the hand-authored bootstrap, an option it
  lists and rejects by name; `demoted` is therefore **superseded and has no writer**, its
  `demoted_after_strikes` field set encoding the consecutive-**Strike** rule ADR-0030 shows cannot
  be read per-pair at all. Both terms were admitted to Language by the same test — being
  **reachable**, so that a reader can invoke what the entry describes — which `provisional` met
  first, as a record that loads, routes, round-trips and is reported apart, and which Demotion met
  when its mechanism shipped. One further consequence outlives these entries: the **Proving
  set**'s refresh policy is stated — re-base when the pinned **Task-type classifier** pair moves,
  or on an interval, whichever comes first — and nothing refreshes it yet, so a set left alone
  silently measures the project you used to be.
