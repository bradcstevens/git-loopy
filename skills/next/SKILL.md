---
name: next
description: Route the engineering workflow or choose a skill for the current situation. Use when a workflow skill concludes, the user asks what to do next, or needs help choosing a skill or flow. Prioritize the oldest issues labeled `ready-for-human` to ensure efficient conversion to `ready-for-agent`.
model: claude-opus-5.5
effort: xhigh
context: 1M
disable-model-invocation: true
---

**If this skill was invoked by a user request: Ensure that the current workstreams and sessions are accounted for before making any routing decisions. This prevents conflicts and ensures that the routing logic has the most accurate view of ongoing work. Always refresh the durable state and scan for active sessions to maintain consistency. Prioritize the oldest issues first that are labeled `ready-for-human` so that issues with this label convert to `ready-for-agent` as efficiently as possible.**

# Route the Workflow

This skill is the user-invoked router for the skills and engineering flow. Inspect the
current state and return one recommendation. Leave source files and the issue
tracker unchanged. A chain spawn may write its ledger and create its reserved
branch and worktree; the spawned subagent owns work inside that worktree. Every
run also appends its session scan to the session log (step 1). `chain.sh`,
`sessions.py` and `runtime.py` live in this skill's `scripts/`; the routing
references live in its `references/`.

The merge gate's `review-clean` evidence uses the canonical producer/matcher in
[`scripts/review-clean-record.py`](scripts/review-clean-record.py). Do not
reimplement its record shape in the gate; match the comment against the exact
head being gated through that script.
If this bundled file is missing, `gate` refuses with
`review-clean-helper-unavailable` before contacting the tracker. Restore the
complete `next` installation before gating.

A successful gate decision returns the exact evaluated `headRefOid`. Treat that
value as a merge precondition, not as diagnostic output: an unattended merge
consumer must pass the same value to
`gh pr merge --match-head-commit "$headRefOid"`. If the pull request advances
after the gate decision, the merge must refuse rather than substitute the new
head. Until `/merge` is implemented by issue #52, `chain.sh gate` owns this
decision contract but does not execute a merge.

## 1. Refresh the durable state

For a **skill-selection** question, read [`SKILL-SELECTION.md`](references/SKILL-SELECTION.md)
and identify the desired outcome from the conversation. A standalone request
uses that conversation as its target; refresh only the files or configuration
the chosen branch needs. An engineering workstream follows the full refresh
below. Outside a repository, route a general idea to `/grill-me` and standalone
requests to their matching skill.

Locate `docs/agents/issue-tracker.md`. If it is missing, make
`/setup-git-loopy-skills` the sole engineering candidate. Otherwise read it and
refresh the
workstream referenced by the conversation from its configured tracker: issue or PR state,
labels, assignees, comments, sub-issues, and blockers. Inspect the local branch, commits, and
diff when review or publication may be next.

Check `.github/hooks/git-loopy-chain.json` separately. A configured tracker with
no chain hook uses **manual routing**, not setup: setup does not install hooks.
Return one recommendation and skip chain plan/spawn. Decomposition then uses
the approved `/to-tickets` fallback below, while implementation remains a human
invocation. A missing hook is not a request to repeat setup.

For a Wayfinder map, also read its Destination, Notes, Decisions so far,
Not yet specified, and closing summary comment, including when the map is closed.
Follow its linked spec or recorded follow-up work rather than inferring a build
from an empty ticket list.

When the conversation names no workstream, review the open workflow-bearing
issues and their relationships to find the active maps, specs, tickets, and PRs.
Use live records rather than session summaries because concurrent sessions may
have changed them.

Then account for what is already **in flight**, which no tracker records. Scan the live
Copilot CLI sessions with this skill's own script:

```bash
python3 <this skill>/scripts/sessions.py scan
```

It lists each worktree (`git worktree list`) with the live sessions working in it — session id,
name, branch, and any chain targets the session holds — and appends the scan to the **session
log**, `.git-loopy/next/sessions.jsonl` at the repository root. Each session is marked `new` or
`continuing` against the previous `/next` run, and sessions gone since then come back as
`ended`; `self: true` marks this one. Then read the uncommitted files in each worktree and any
git-loopy runner holding one: a git-loopy run names the issue it bound in the newest
`.git-loopy/logs/` file and works in the worktree it was started from. Work recommended into a
directory another session is writing collides with it, and an `ended` session's uncommitted
worktree is abandoned work to name, not free space.

For each GitHub engineering target, run this skill's read-only holder command from
this session's own checkout, retaining its caller identity rather than switching
to a discovered holder's worktree:

```bash
python3 <this skill>/scripts/target-holders.py --target <ticket-or-PR>
```

It shares `plan`'s canonical target and reports closing pull requests, open bound
runs, and live owners of head-branch worktrees. Drop targets with `held: true`
from the candidate set and name their holders instead of recommending another
implementation. Holders marked `own: true` belong to this checkout or branch and
do not block its continuation. If the lookup fails, classify that target as
blocked rather than treating it as unheld.

For Local markdown or GitLab, read ownership from the configured tracker and
the session/worktree scan instead of calling this GitHub-only helper. These
backends use the manual workflow fallback: return one recommendation to the
human and skip chain plan/spawn. The current chain's target and evidence
adapters support GitHub only; configured tracker instructions do not extend
that backend support.

This step is complete when a standalone request has a concrete outcome and its
branch's required context, or every engineering candidate has current state and
blocker information from its durable source, this run's scan is in the session log,
and every worktree is accounted for by the session or process that holds it.

## 2. Find the earliest unresolved gate

The workflow is composable, not a fixed checklist. For each active workstream,
choose the first matching transition. For a standalone request, choose the
matching branch in `SKILL-SELECTION.md` instead; a completed delivery workstream
does not make an explicit standalone request complete.

| Current state | Next route |
| --- | --- |
| The tracker instructions are missing | `/setup-git-loopy-skills` |
| An intentional phase boundary needs a context transition | Apply `PHASE-BOUNDARIES.md` before choosing a route |
| The phase-boundary tree selects portability to a new harness, directory, colleague, or mid-phase side task | `/handoff` (HITL) |
| The user explicitly wants a fresh background session that outlives this session | `/ghcp-handoff` (HITL) |
| The user wants to pursue a long-running goal held in one session | `/chief-of-staff` (HITL) |
| A codebase property should improve through a measured, recurring agentic loop | `/design-control-loop` |
| A Wayfinder map has an open decision ticket or remaining fog | `/wayfinder` |
| A finished Wayfinder map has a decision destination | No next route: report completion unless the recorded decisions themselves call for follow-up work; route that work through its own gate |
| A finished Wayfinder map has a specification destination | Continue from the spec wayfinder handed to `/to-spec`, using the spec and delivery gates below |
| A finished Wayfinder map names an in-place change or proof of concept still to build | `/to-spec`, or `/implement` only when the effort proved genuinely small |
| An idea outside a codebase still needs sharpening | `/grill-me` |
| An idea in a codebase still has human decisions | `/grill-with-docs` |
| The destination is too foggy or large for one planning context | `/wayfinder` |
| A hard bug lacks a tight command that reproduces it | `/diagnosing-bugs` |
| A factual unknown can be resolved from primary sources | `/research` |
| A decision depends on information only another person can provide | `/to-questionnaire` |
| A runnable behavior or visual answer is cheaper than more discussion | `/prototype` |
| Domain language itself blocks the decision | `/domain-modeling` |
| A module interface, seam, or boundary needs designing | `/codebase-design` |
| A build destination is agreed but no durable spec exists | `/to-spec` |
| A spec exists but executable tracer-bullet tickets do not | `git-loopy plan <spec>` when the decomposition check below passes; otherwise `/to-tickets` |
| A raw incoming issue or external PR needs readiness work | `/triage` |
| An in-progress merge, rebase, or cherry-pick has conflicts | `/implement` (HITL) |
| A concrete behavior should be built test-first without the broader ticket flow | `/tdd` |
| A spec has executable tickets and the user wants the whole ready frontier orchestrated on one integration branch | `/implement-spec` (HITL) |
| An unblocked `ready-for-agent` ticket or small agreed change is available | `/implement` (HITL) |
| Implemented work or review fixes still need a fixed-point review | `/code-review` |
| Reviewed work remains local or the current branch lacks its PR | `/push` |
| A build or `/diagnosing-bugs` fix is complete and its session has not had a retrospective offered | `/retro` (HITL) |
| No delivery work is active and codebase health needs a survey | `/improve-codebase-architecture` |
| The user wants a stateful learning path | `/teach` |
| The task is to write or revise a document an agent consumes | `/writing-for-agents` |
| The accepted work is closed, reviewed, and published | No next route: report completion |

Apply these flow rules:

- Keep `/grill-with-docs` and `/to-spec` in one unbroken context. Decomposition
  uses the handoff below; only the `/to-tickets` fallback continues here.
- At an intentional phase boundary, `PHASE-BOUNDARIES.md` alone chooses the
  context transition. Use `/handoff` only for its portability cases: a new
  harness, directory, colleague, or mid-phase side task.
- Bridge a prototype detour with `/handoff` in both directions when its new
  directory or mid-phase fork needs portability. Route the validated answer
  back into the main flow.
- Route source-answerable gaps to `/research` and answers held by another person
  to `/to-questionnaire`. Resume the decision flow with either result in
  `/grill-with-docs` or `/to-spec`.
- Planner and `/to-tickets` output is already agent-ready; reserve `/triage` for work that
  arrived raw.
- If a Wayfinder map has an open frontier, continue `/wayfinder`. An empty ticket
  list alone is not completion: a finished map has no open decision ticket and no fog
  in **Not yet specified**, and wayfinder closes it with a closing summary comment.
  Route by its named destination before applying the generic spec gate.
  For a specification destination, wayfinder already handed the map to `/to-spec`:
  continue from the resulting spec through the usual gates; do not synthesize it again.
  If that handoff has not produced a durable spec, name the missing spec as the
  unresolved gate rather than assuming the handoff succeeded.
  A decision destination is complete unless the recorded decisions themselves call
  for follow-up work; route only that work through its own gate, not the map to `/to-spec`.
  An in-place change or proof of concept still to build routes to `/to-spec`, or
  directly to `/implement` only when the effort proved genuinely small.
- `/implement` drives `/tdd` internally and closes with `/code-review`. Route
  directly to those skills only for their standalone branches.
- `/implement-spec` is the user-invoked alternative to per-ticket `/implement`
  once a spec has its tickets. Its implementers drive `/tdd`, and it closes with
  `/code-review` of the integration branch.
- Reach `/pr` through `/push`, not as a direct route; it shapes the PR body
  inside publication.
- If review finds defects, recommend `/implement` (HITL) with the findings.
  After a build or a `/diagnosing-bugs` fix, offer `/retro` to improve the agent's
  environment before considering `/improve-codebase-architecture`.
  Run `/retro` in the session it examines before clearing; if that session is
  already cleared, point it at the session log. Do not re-offer a completed or
  declined retrospective for the same work. Route its accepted improvements
  through the relevant idea, spec, or ticket gate; no accepted improvements means
  no new work. After a bug fix, consider `/improve-codebase-architecture` only
  when the diagnosis exposed a missing seam or structural cause.
- `/implement`, `/implement-spec`, `/retro`, `/handoff`, `/ghcp-handoff`, and `/chief-of-staff` are
  user-invoked: mark their recommendations HITL and leave invocation to the
  human. They do not extend the chain allowlist. `/handoff` writes the portable
  file; `/ghcp-handoff` owns an explicitly requested detached session.
- A candidate selected by `/improve-codebase-architecture` becomes an idea for
  `/grill-with-docs`; the survey does not implement it.
- Reach for `/domain-modeling` or `/codebase-design` directly only when the
  vocabulary or module shape is itself the unresolved gate.

This step is complete when every candidate is classified as ready, blocked, or
complete.

## Decomposition handoff

From the repository root, test Planner installation readiness (tracker
instructions, chain hook, and `git-loopy` on `PATH`):

```bash
test -f docs/agents/issue-tracker.md &&
test -f .github/hooks/git-loopy-chain.json &&
command -v git-loopy >/dev/null 2>&1
```

This probe establishes installation readiness, not tracker compatibility.
Before offering Planner, inspect the installed `git-loopy plan --help` and its
configuration for support of the configured tracker and durable spec identifier.
Offer `git-loopy plan <spec>` only when that compatibility is established.
Otherwise name the unsupported or unknown combination and ask the human to
approve `/to-tickets` in this conversation. Verify the fallback skill is
installed before recommending it; if absent, stop with the durable spec ID and
installation blocker. Only missing tracker instructions route back to setup.
A present tracker with no hook stays in the manual fallback; it never
recommends an unavailable Planner or repeats setup to obtain a hook.

When the command route wins ranking, return **HITL**, **Context: Fresh session**,
and **Runtime: git-loopy planning Routing**. Give the human the exact
`git-loopy plan <spec>` shell command to run interactively from this repository,
not a slash-command prompt to paste into Copilot. This is an explicit exception
to steps 4–6: git-loopy owns the runtime and fresh Planner boundary, so skip the
skill-header lookup, phase-boundary choice and chain spawn gate for this route.
Stop after recommending it; a launch failure is a blocker, not permission to
fall back silently.

The Planner drafts from the published spec alone. If facts needed for the graph
remain only in this conversation, finish `/to-spec` before handing off.

## 3. Rank the actions

An action another agent already holds is spoken for: the holder is its state,
and a second agent on the same target duplicates or corrupts the work. Leave it
out of the candidate set and rank what remains.

Rank ready actions before blocked actions. Within each group, prefer:

1. The workstream continued by this session.
2. The action that clears the most downstream blockers.
3. The action that shares no files with work in flight.
4. The oldest tracker item, then the lexical target name, as stable tie-breakers.

A shared file is a constraint to name, not a disqualification — an action that
unblocks the queue still wins rule 2 and carries its overlap into the prompt.

Return at most one action. A blocked action must name the condition that makes
it ready.

This step is complete when the ordering follows all four rules, every blocked
action carries a checkable readiness condition, and any file the chosen action
shares with work in flight is named.

## 4. Read the runtime

Every recommendation names the **runtime** that carries it: the model, reasoning
effort and context window that the routed skill's own `SKILL.md` header sets.
These are the settings to choose in `/model` before running the prompt. The
headers are generated from the models this account offers, so read them rather
than sizing your own:

```bash
python3 <this skill>/scripts/runtime.py /<route>
```

It prints one JSON object. Its `runtime` field is the route's **resolved
runtime**, which the recommendation's `Runtime` line carries, and its `model`,
`effort` and `tier` fields are the values a launcher passes. `runtime_source`
is `skill-header` when those settings come from the routed `SKILL.md`, or
`model-scorecard` when `/model-scorecard`'s generated
`references/skill-headers.json` supplies missing, incomplete, malformed, or
unreadable header settings. The tier in
parentheses is what Copilot CLI's `--context` flag and a subagent's
`context_tier` take: `long_context` when the header's window is larger than the
model's default window, otherwise `default`.

A built-in route such as `/compact` reads `current session`: it runs on whatever
this session already uses. When neither source provides valid settings, an
unconfigured skill also reads `current session`; a malformed or unreadable
header without a usable fallback exits 1, so name its `error`.

A human who wants another model picks it in `/model` when running the prompt.
Keep the resolved runtime as printed, because a launcher passes its model,
effort and tier as one set, and a tier that belongs to one model can be missing
from another.

Mark the action `AFK-safe` only when its target is fully specified and requires
no new human judgment; otherwise mark it `HITL`. Either mark leaves the runtime
as the header sets it.

This step is complete when the action is marked `HITL` or `AFK-safe` and its
resolved runtime is named.

## 5. Apply the phase-boundary procedure and chain gate

At every intentional phase boundary, apply the full ordered procedure in the co-installed
[`PHASE-BOUNDARIES.md`](references/PHASE-BOUNDARIES.md); its first yes wins. The procedure is
co-installed with `/next`, so a standalone installation carries the full reference.

Manual routing (no chain hook, or a non-GitHub tracker) ends at the human
recommendation in step 6, regardless of an otherwise AFK-safe phase choice.

The procedure's fourth question, “Can the task be done AFK?”, is the reasoning behind the chain's
spawn gate. Only when it is the first yes does the procedure select `Subagent`. That action is
`AFK-safe`, but the chain may spawn it only when it is also allowlisted:
`/code-review`, `/research`, or `/push`. `/implement` remains HITL even for a
fully specified ticket. A `HITL` or non-allowlisted
action reaches the checkpoint boundary instead; it does not become safe because the chain can run it.

Only for that `Subagent` outcome, consult `chain.sh plan` with the route, target, `--safety
AFK-safe`, custom agent, runtime, and proposed worktree. The resolved runtime's `model`, `effort`
and `tier` fill `--model`, `--effort` and `--context-tier`, each `inherit` when it is the current
session. Treat its returned JSON decision as authoritative. A `decline` means do not spawn; report
its reason and leave the action at the checkpoint boundary. A `spawn` proceeds to step 7. The
script owns the ledger, collision, and concurrency decisions; do not reimplement them in this skill.

The chain fills capacity one recommendation at a time. After each successful spawn, return to step 1
and ask for one more recommendation. `chain.sh plan` takes a single candidate and rejects a repeated
`--route`, `--target`, or `--worktree`, so there is no form in which to ask it for a list. Give every
pass a new proposed worktree, and never re-offer a candidate an earlier pass declined.

Three things end a fill, and the same command the fill has been asking all along records which one.
A `concurrency-limit` decline ends it at the ceiling of ten. When no ready action is left,
`chain.sh plan --no-ready` returns `exhausted` / `no-ready-action`. When ready actions remain but
every one of them takes a `worktree-in-flight` decline, `chain.sh plan --all-collide` returns
`exhausted` / `all-candidates-collide` — a separate terminal, because work waiting on a held
worktree is not the same as no work. Both forms take no candidate, record nothing, and retry
nothing, so a fill that cannot spawn stops on its first full pass instead of circling.

The fill belongs to this chain gate, not to `/next` itself. Invoked by hand, `/next` returns exactly
one recommendation at step 6 and stops there; only a `spawn` decision reached through this gate goes
round again.

The chain stops and asks a human before an unexplained runaway: it permits a route at most **three**
times for one target and a target lineage at most **eight** hops deep. A fourth repeat or ninth hop
is declined. Bare issue numbers, `issue-N`, and pull request numbers that close that issue share
those guards, including ledger rows written with an older spelling. `subagentStop` closes the
finished run's ledger row; `agentStop`, not `subagentStop`, carries re-entry into `/next`. See
[ADR-0008](../../docs/adr/0008-a-route-is-confirmed-not-assumed.md) for the route-request
confirmation contract.

The chain and `/ghcp-handoff` have different lifetimes. The chain runs an in-session subagent alongside
this session and ends with it. `/ghcp-handoff` launches detached work that outlives this session. Keep
`/wayfinder`, `/grilling`, `/grill-with-docs`, and `/grill-me` in this session: return their route
directly. Keep both handoff skills separate from the chain's launcher.

This step is complete when the first applicable phase-boundary choice is known, every `Subagent`
outcome has a `plan` decision, every decline carries its reason, every fill that stopped short of
the ceiling has recorded the terminal that stopped it, and every spawn is handed to step 7.

## 6. Return the recommendation

Use this shape:

````markdown
1. **<concrete action>** - `/<route>` - <HITL | AFK-safe>
Target: <linked issue, PR, map, spec, branch, document, or current conversation>
State: <Ready | Blocked by ...>
Context: <Continue here | Fresh session | Fresh session in a new worktree | Subagent>
Runtime: model <model>, effort <effort>, context <window> (<default | long_context>)
Why now: <one sentence grounded in live state>

Prompt:
```text
/<route> <concise imperative naming the target and desired outcome>
```
````

Write the route's resolved runtime from step 4 as `Runtime`.

Write the prompt **paste-safe**: one physical line of plain ASCII that opens with
the exact skill invocation and names its target. It is text to paste into a
session, not shell source. A launcher must preserve it as one literal argument.
Keep every label and explanation outside the code fence. For `/compact`, pass
the instruction the phase-boundary procedure requires. Match
`Context` to the phase-boundary procedure. When another agent holds the primary
worktree, carry that constraint into the prompt and do not direct work into it.
If the procedure selects `Fresh session in a new worktree`, open the prompt with
the command that makes that worktree and records its owner in one step, so the
constraint is cleared before the agent writes:

`chain.sh claim --worktree <path> --create-branch <branch> --owner-pid "$PPID"`

Use this rather than a bare `git worktree add`. A prompt-created worktree is the
second producer of an ownership marker and never passes through the chain's
`reserve`, so nothing else vouches for it; `claim` writes the same marker
`reserve` writes and records the pair as a pending worktree, so an interrupted
prompt cannot leave a worktree a later reader mistakes for abandoned clutter. Give the prompt that one
command, do not restate the marker format, and splice in the absolute path to this
skill's `scripts/chain.sh`, because the fresh session starts somewhere that has
not loaded `/next`.

Carry into the prompt every constraint that came from live state and is absent
from the target's own record: the worktree to work in, the files it shares with
work in flight, and what to do about each. The target's record travels with the
target; what this session learned travels only in the prompt.

The recommendation carries no launch command. The user copies the prompt into the
session `Context` names, after choosing the `Runtime` in `/model`, or runs
`/ghcp-handoff` to launch a fresh background session on that runtime. A `Subagent`
recommendation is launched by the chain gate in step 7. When the context is
`Fresh session in a new worktree`, that session still starts in the current
directory, because the prompt opens with the `chain.sh claim` that makes the
worktree and moves the agent before it writes.

For `/handoff`, use `Continue here` and say that its output is a portable
file the user takes to the destination session; it does not launch that session.

For a terminal workstream, return:

```markdown
**Complete:** <why no further workflow skill is needed>.
```

This step is complete when the recommendation names its live target, state, context, resolved
runtime, and a paste-safe prompt, and carries no launch command.

## 7. Spawn a chain-approved route

Set `Context: Subagent` only for the `spawn` decision from step 5. Reserve the target in the
decision's new worktree before launching the returned custom agent in background mode. For the
serial first hop, reserve the current working directory instead with `chain.sh reserve --in-place`
and record `COPILOT_AGENT_SESSION_ID` with `--session-id` on that reservation: it is the
deterministic parent-session value the completion payload will carry, so the transcript can be
correlated even before the runtime returns the agent identity. An in-place reservation never
creates, and `complete` and `recover` never remove, the working directory it names. The routing
agent performs the background custom-agent `task` invocation; `chain.sh` deliberately owns only
the durable reserve, bind, complete, and guard operations. Each reservation records the process
identity of its reserving parent, which is this routing session and never the shell that runs the
command: pass `--parent-pid "$PPID"` from that shell, whose own parent is the session. Recovery
reclaims an unbound orphan when that parent is gone, with the configured timeout as a backstop. It
reclaims a bound abandoned run only when that parent is proven gone; a bound row whose parent
identity cannot be evaluated is reclaimed by the timeout instead. `plan` runs that recovery before
it evaluates concurrency, so an orphan cannot make a later candidate appear to be at the ceiling.
Launch the agent on the recommendation's paste-safe prompt and resolved runtime: its `model`,
`effort` and `tier` become the `task` invocation's `model`, `reasoning_effort` and `context_tier`,
and a current-session runtime sets none of them. Bind the run immediately after launch. Do not
launch a declined action, an action that reaches the checkpoint boundary, or an action whose
phase-boundary choice is anything other than `Subagent`.

Three of the four `bind` arguments decide whether the row ever closes, and only one of them comes
back from the `task` invocation. `--agent-id` takes the agent id it returned and `--agent-type` the
custom agent it ran, but `--session-id` takes **this routing session's own id**, the same session
whose process is passed as `--parent-pid`, and never that returned agent id: `subagentStop` reports
a run under the session that launched it, so a row bound with the agent id there matches no payload
and stays open forever.

`--agent-name` is decorative — it is recorded on the row so a human reading the ledger can tell one
hop from another, and nothing matches on it. Do not treat a descriptive name as identity: the
`subagentStop` payload carries no field holding it, so a name is never what a completion finds its
row by.

When a run completes, `subagentStop` frees its reservation and the launching session's `agentStop`
requests `/next` again. Every other session's stop, the subagent's own included, stands aside
([ADR-0009](../../docs/adr/0009-a-route-is-owed-to-the-session-that-launched-the-run.md)), so
bind with this session's id or no session is woken. Each completion frees one slot, and a re-entry
may carry several completed runs at once: fan-out finishes in batches, so one block requests the
whole batch and names every freed target. The
following `stop_hook_active` turn confirms that request before the helper records the rows as
routed. Begin the same one-recommendation fill again and refill every freed slot while ready work
remains, rather than waiting for the other in-flight runs to finish.

Every other route ends at step 6 and leaves a user-launched fresh session, continued session, or
handoff transition to its own documented behavior.

Routing is complete when every active candidate has been classified and every
recommendation names a live target, an exact invocation, a paste-safe prompt in
its own code fence, the correct context, its resolved runtime, and any
blocker — and every `Subagent` recommendation has a live, bound in-session agent.
