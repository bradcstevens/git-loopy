# The Wrapper Contract

> The language-neutral behavioural specification that **every** git-loopy **Orchestrator** — the
> Python reference runner and the shell, PowerShell, and future Rust ports — must satisfy. This
> is the single source of truth the [**Runner family**](../GLOSSARY.md#the-runner-family)
> implements and the [**Conformance suite**](../git-loopy/conformance/README.md) pins. See
> [ADR-0013](adr/0013-multi-language-runner-family.md) for why the family exists and how it stays
> in lockstep.

**Contract version:** 2.45 (tracks the Python reference implementation in `git-loopy/python/`).

Terminology in **bold** (Run, Iteration, Pool, Strike, Checkpoint, Active issue, ...) is defined
in [`GLOSSARY.md`](../GLOSSARY.md). Where this spec and the Python code disagree, the code is the
temporary tie-breaker and the discrepancy is a contract bug to be reconciled — the intent is that
they never disagree, enforced by the Conformance suite.

Requirement levels use RFC-2119 **MUST / SHOULD / MAY**. Each invariant is tagged with the roadmap
phase that first requires it, so the phase-1 Conformance suite can pin the core loop before the
TUI, config, OTel, and parallel-mode phases land.

---

## 1. Preflight (phase 1, MUST)

Every Orchestrator MUST expose top-level `git-loopy --version` as an earlier public identity seam.
`--version` accepts no additional arguments, reads the distribution's shared **Release version** as
strict UTF-8 Semantic Versioning, writes exactly `git-loopy <Release version>` plus one newline to
stdout, writes nothing to stderr, and exits `0`. It MUST complete before configuration parsing,
repository discovery, dependency checks, Run preflight, Event initialization, or artifact creation.
Unavailable or invalid Release metadata MUST fail nonzero with no stdout and an explicit stderr
diagnostic; an Orchestrator MUST NOT substitute an `unknown` or compatibility version.

Before the first **Iteration**, an Orchestrator MUST verify its preconditions and, on failure,
exit `1` **before** doing any work:

- `docs/agents/issue-tracker.md` exists (the signal that `/setup-git-loopy-skills` has run). If
  absent, exit `1` with a stderr message pointing the operator at `/setup-git-loopy-skills`. The loop
  MUST NOT invoke `/setup-git-loopy-skills` itself (it is interactive and unsafe under
  `copilot --yolo -p`).
- `gh` is authenticated, and `git`, `copilot` are on `PATH`. The shell port additionally requires
  `jq`.
- The resolved `PROMPT.md` exists (see §4).

## 2. Collection (phase 1, MUST)

At the start of every **Iteration**, an Orchestrator MUST rebuild the **Pool** from scratch —
never cache across iterations:

- List every **open** issue labeled `ready-for-agent` via `gh issue list`.
- (PR mode, phase 3+ / opt-in) When PR support is enabled, also list open `ready-for-agent`
  pull requests.

An empty Pool at the start of an Iteration is the **clean-exit-on-empty** condition (exit `0`,
§10) — but only when the read that found it empty was *complete* (§2.2). The next Iteration's
collection — not any sentinel — is the source of truth on whether work remains.

### 2.1 Fetch completeness (contract 1.11, MUST)

The candidate list MUST be read **to completion**, and the read MUST request `created_at` among
its fields.

`gh issue list` pages internally up to whatever `--limit` asks for, so a page *shorter* than the
requested limit proves the source had nothing more to give and a page exactly at the limit proves
nothing. An Orchestrator MUST therefore re-ask with a **doubled** limit until a page comes back
short or the ceiling is reached. A fixed limit was survivable while the Pool was ordered
newest-first: it hid the *oldest* candidates, which nothing was about to select. Under §3.2 it
hides the *newest* — so an issue filed today, including a **Priority** one, would fall outside the
window exactly when it matters most.

#### The read schedule (contract 1.15, MUST)

The schedule is **shared**, not each member's own: the first ask MUST be `100` and the ceiling
MUST be `1600`, so the walk asks `100, 200, 400, 800, 1600` and stops. `issue-ordering.json`'s
`read_schedule` declares both, and its `read_cases` pin the walk each backlog produces.

This is a §3.2 obligation wearing a §2 hat. Two members that agree on every ordering rule and
disagree on the ceiling read *different backlogs* from the same repository, and a backlog is
exactly what §3.2 orders — so the divergent answer arrives as a different **Active issue** without
either member sorting anything differently, and nothing in the Event stream says why. The three
numbers were private constants agreeing by convention alone, which is the drift the shared
`created_at` field set was named once to prevent.

The decision one page forces — `complete` when it came back short, `continue` at a doubled limit
when it was full below the ceiling, `incomplete` when it was full *at* the ceiling — MUST be a
seam the Conformance adapter can call directly, for the same reason §3.2's comparison is one: an
adapter that reproduced the walk would agree with itself while the Orchestrator read a different
backlog.

A read still full at its ceiling is **not authoritative**: it establishes neither that the Pool is
empty nor which issue is the head of the order. An Orchestrator MUST report such a read to the
operator and MUST NOT treat it as the whole backlog. It is not a Run failure — selection is
unattended, and a partial Pool is still work.

`created_at` MUST ride the collected candidate rather than being fetched later: §3.2 orders
*collected items*, so a candidate that only acquires its timestamp at an authoritative per-issue
read acquires it after the decision that needed it. A member whose JSON reader coerces
ISO-8601-shaped strings into a native date type MUST read this field through a reader that does
not — a re-rendered value is a different value, and a coercing reader is typically *wider* than
§3.2's grammar, so it would silently rescue timestamps the rest of the family calls `malformed`.

A source with no page limit — the local-markdown Pool's directory walk — is complete by
construction and MUST report itself so, including when it is empty.

### 2.2 An unread Pool is unknown, not empty (contract 2.6, MUST)

Emptiness is a claim only a **complete** read may make. A read that failed outright, that gave out
part-way through, or that is still full at §2.1's ceiling produces the same zero candidates a
finished backlog does — the two are byte-identical in the data — so an Orchestrator MUST decide the
clean-exit-on-empty condition from *completeness together with* the candidate count, never from the
count alone.

An Orchestrator that concludes a Run on such a read MUST NOT report the exit-`0` empty Pool: exit
`0` says "there is no work", and an unattended caller acts on that by going home. It MUST instead
end under `preflight_failed` and its non-zero exit, which is the reason §1 already spends on "a
precondition this Run needs is not satisfied, and an operator can repair it" — an unreadable
tracker is exactly that, and §3.3.1's `gh`-capability gate is the *predictable* half of the same
failure, caught earlier only because it is visible in `gh --version`. A host-side capability the
gate cannot see (a server without issue dependencies, an expired token, a 502) fails later for the
same reason and takes the same operator action, so it takes the same reason rather than splitting
one repair across two vocabularies.

The rule MUST be one rule, asked wherever a Pool read could end a Run — in the Python reference it
is `sources.confirms_empty_pool`, which both the serial Iteration and Rolling dispatch's terminal
classifier call. Two dispatch paths that each restate it drift, and the drift is invisible: both
report `empty_pool` and only one of them is entitled to.

An Orchestrator that holds *independent* evidence about the same Pool is not overruled by one
refused read. Rolling dispatch's granted serial turn already latched proof that specific
serial-required issues exist, and its serial fallback already has two complete same-turn reads
proving the Pool empty; in both, a later read that proved nothing MUST NOT overturn what was
proven, and the Run polls for a read that completes rather than abandoning work it can name.

## 3. Discriminator (phase 1, MUST)

The Pool MUST be filtered to issues whose body contains **both** literal section headings:

- `## What to build`
- `## Acceptance criteria`

A `## Parent` section is optional. Issues missing either required heading (bare PRDs) MUST be
skipped. GitHub issues whose titles begin with `PRD:` or `Spec:` (case-insensitive),
or whose labels include the exact `wayfinder:map` label, MUST also be excluded, even
with both headings, `ready-for-agent`, `priority`, `parallel-safe`, or an explicit
`--issue` pin. They are planning documents, not executable tickets. Check the title
and labels on both list and authoritative reads. A `Wayfinder:` title is not this
test — upstream does not mandate it — and `wayfinder:research`, `wayfinder:prototype`,
`wayfinder:grilling`, and `wayfinder:task` remain eligible. The local-markdown backend
has no labels and applies the title test alone.
In PR mode a PR is kept only if it carries an `## Agent Brief` (in its body or any
comment) — the PR analogue of the discriminator.

### 3.1 Pool exclusions (contract 1.5, MUST)

A skipped candidate MUST be reported, not dropped silently. `ready-for-agent` is a *human*
assertion — somebody deliberately triaged that issue — so an Orchestrator that declines it owes
the operator the reason. An Orchestrator MUST, for every `ready-for-agent` candidate the
discriminator rejects, report the candidate's reference and one **exclusion reason** from this
closed vocabulary:

| Reason | Meaning |
| --- | --- |
| `missing_what_to_build` | `## Acceptance criteria` present, `## What to build` absent |
| `missing_acceptance_criteria` | `## What to build` present, `## Acceptance criteria` absent |
| `missing_both_sections` | Neither required heading present |
| `planning_document` | Issue title begins with `PRD:` or `Spec:`, or labels include exact `wayfinder:map` (contract 2.10); takes precedence over every other discriminator reason |
| `non_execution_task_type` | Exact `task-type:planning` or `task-type:review` label, whatever other labels are present; ranks after `planning_document` and before missing headings (Python, contract 2.29, ADR-0088) |

Python MUST apply `non_execution_task_type` at Pool collection, the Membership
read, the Pickup re-read, an explicit `--issue` pin and Proving-set mining.
Mining maps it to its own exclusion reason.
Only `implementation`, `bugfix`, `test`, `docs` and `chore` are execution Task types.
The classifier proposes only those five, and its label writer refuses every other key.
Labels and Routing retain all seven Task types; only a human asserts `planning` or
`review`. An excluded ticket remains Blocked on the Board until a human retypes it
or hands it to the Planner. The Runner MUST NOT relabel it, and `git-loopy labels`
neither reports nor repairs this conflict. Dormant shell and PowerShell paths keep
their baseline discriminator vocabulary and cases (ADR-0091).
Event fixture revision 1.8 adds this Python-only reason to
`wrapper.pool.excluded`; compatibility schema 1 and the Dashboard projection
remain unchanged. The Dashboard fixture tracks the Event revision it consumes.

The reason MUST be derived from the same discriminator pass that decides membership, so the
reported reason and the membership decision cannot disagree. `discriminator.json` pins the
vocabulary and the reason for every case.

A candidate the source could **not read** (a failed per-issue view, an unreadable file) is NOT an
exclusion — it was never discriminated against, and reporting it as one would send the operator to
fix headings that are probably fine. The existing warn-and-skip path continues to cover it.

A candidate that is not **ready** — one carrying an open native `blocked_by` dependency, one an
open pull request will close when merged (**Awaiting merge**, contract 2.17, #692), or one whose
Readiness could not be read — is likewise NOT an exclusion (contract 2.0). The exclusion
vocabulary above is **closed at those five reasons** (four on dormant Paths), and readiness MUST NOT be added to it. An
exclusion is an authoring mistake a human must fix; a Blocked or Awaiting-merge candidate is
correctly authored work whose turn has not come, and it clears itself when its last blocker closes
or its closing pull request merges or closes. A candidate that is not ready MUST remain in the
**Pool** — the closure whitelist, the collection Event and the emptiness test all still need to
see it, and a Pool that is *empty* ends the Run cleanly (§10) where a Pool that is merely *waiting*
has not run out of work. Readiness is decided at **Pickup** and at **Lane candidacy** instead
(§3.3, §3.3.1), never here. See
[ADR-0047](adr/0047-a-blocked-issue-is-not-pickup-admissible.md) and
[ADR-0069](adr/0069-a-candidate-awaiting-a-pull-request-merge-is-not-pickup-admissible.md).

Exclusions MUST be reported as `wrapper.pool.excluded` Events (§12), before the
`wrapper.afk_ready.collected` they explain, and MUST also reach the operator's own output rather
than only a debug log. An **empty eligible Pool caused entirely by exclusions** MUST read
distinctly from a Pool that simply held no `ready-for-agent` work: the two demand opposite
operator responses. It does **not** change the exit code — both remain the clean-exit-on-empty
condition (§10).

Reporting an exclusion MUST NOT change Pool membership, and MUST NOT cost an extra source
round-trip: the cheap list read already carries the body the decision is made on.

### 3.2 Selection order (contract 1.10, MUST)

The eligible Pool has **one total order**, and it is part of this contract rather than each
member's own sort. All three Orchestrators previously called `gh issue list` with no sort
qualifier and inherited GitHub's unstated `sort=created&direction=desc`; the resulting
newest-first order was a CLI default nobody decided, and an issue could be passed over
indefinitely with no mechanism to notice (ADR-0032). Two members agreeing on eligibility while
disagreeing on *which* eligible issue comes first would pick different work from identical
input, and nothing in the Event stream would say why.

An Orchestrator MUST order eligible issues ascending by, in order of significance:

1. **Priority rank** — an issue carrying the `priority` label ranks ahead of one that does not.
   **Priority** is a *human assertion*, read like `parallel-safe` and never inferred from issue
   content, and it reorders work **without changing eligibility**: a Priority issue still needs
   `ready-for-agent`, still MUST pass the §3 discriminator, and still needs `parallel-safe` to
   enter a **Lane**.
2. **Creation timestamp** — the issue's `created_at` as the source reports it, ascending, so the
   oldest eligible issue is the head of the order. It MUST be read from the source and MUST NOT
   be computed locally or mutated.
3. **Issue number** — ascending. This is what makes the order **total**: no two distinct issues
   may compare equal, so the head of the order is one issue rather than a set.

The comparison MUST be a pure function of the fetched issue fields, exposed as a production
decision seam the Conformance adapter calls directly, and MUST NOT depend on the order the
source listed the issues in. Ordering the same input twice MUST yield the same sequence.

A **Task type** MUST NOT affect the order. It selects a **Routed pair** (§14) and nothing else.

A usable `created_at` is `YYYY-MM-DDThh:mm:ss`, optionally followed by a fractional second of
one to nine digits, followed by `Z`/`z` or a `±hh:mm` offset, naming a calendar-valid date in
the years **1970-9999**. Offsets MUST be normalized to an instant before comparison — comparing
the text would order `2026-03-01T01:00:00+01:00` after `2026-03-01T00:45:00Z`, when it is
fifteen minutes earlier. The grammar is deliberately narrow: every widening is a value the
members can disagree about, and an order they disagree on is worse than a value one of them
refuses by name.

An issue whose `created_at` is absent or does not satisfy that grammar MUST sort **last within
its own priority rank** — not last overall, because a broken field is not a retracted human
assertion — and MUST be reported with one **timestamp defect** from this closed vocabulary:

| Defect | Meaning |
| --- | --- |
| `absent` | The source carried no value (a null or empty field) |
| `malformed` | A value arrived that is not a timestamp in the accepted grammar |

The Run MUST NOT fail over an undated issue. Selection is unattended — `ready-for-agent` means
*ready for autonomous execution* — so an unusable ordering field is warned about and worked
around, never blocked on.

`issue-ordering.json` pins the order, the head it selects, and the defect every undated issue
carries. Eligibility is deliberately **absent** from that fixture: it is `discriminator.json`'s
decision and the `ready-for-agent` label's, and restating it beside the order would give one
rule two homes that could disagree.

#### Priority across new Lane reservations (contract 2.25, Python Rolling dispatch)

In the Python Runner's **Rolling dispatch**, a Ready **Priority** **Serial-required**
issue MUST latch serial demand before new ordinary Lane reservations, at startup and
when discovered later (ADR-0032, ADR-0074). A live **Pin** remains stronger, including
its unread-Pin behavior. Priority `parallel-safe` work remains Lane work; without a
Pin or Ready Priority serial assertion, ordinary serial demand retains Lane-first
precedence.

Within Priority, the existing creation-instant/issue-number order still applies.
An admissible Parallel-safe prefix MAY receive Lane reservations before a later
Priority serial issue latches; no ordinary candidate may join that reservation
decision. Once latched, even a prefix issue's retry waits for the serial turn and
refill. The serial Pickup leaves still-open Priority Parallel-safe candidates to
Lane Pickup, including a candidate whose earlier unread admission now succeeds.

The peek MUST establish current Pickup admission — executable/open/ready membership,
Readiness, route availability, Lease policy and the Run's remaining attempt budget —
without binding an Active issue or taking a Lease. A refused or unread candidate MUST
NOT gain the Priority exception. Pickup still revalidates admission when granted.
Waiting for an earlier Priority Lane prefix MUST preserve unmet-demand refresh for
that prefix even when ordinary cached candidates could fill all slots. Repeated
peeks MUST reuse settled preparation and freshly validate a nonbinding proposal
without buying another assessment; unexpected preparation failures retain the desk's
explicit diagnostic and leave the candidate to its own Pickup.
An unread revalidation MUST preserve the paid proposal for a later fresh check.
Expired or changed proposals and cancelled speculation may be prepared again under
the existing routing allowance; they are not permanent admission refusals.
Started setup, sessions, parked contributions, admitted waiters, Integration and Recovery
MUST finish unchanged before serial ownership at full quiescence; nothing is cancelled.
Retries remain subject to finalization, one-Lane ownership and their per-issue Strike budget,
and MUST NOT receive new reservations while serial demand is latched.

One full refill turn MUST follow every serial Iteration even when further Priority
serial work waits; the pre-reservation peek MUST NOT relatch before that turn is spent.
The stronger unread-Pin exception is unchanged. These are Python Rolling-dispatch
obligations, not new obligations for the shell or PowerShell serial-only Orchestrators.
Proof is `rolling-priority.json`, consumed at the scripted complete-Run/Event-log
seam in Python's `test_loop_parallel.py`, with the same file's deeper admission,
drain, refill and retry regressions. Its Fixture claims waive serial-only members
and the Dashboard as out of scope. Family-wide ordering fixtures and the Event
wire schema are unchanged.

#### The Pin (contract 1.14, MUST)

An Orchestrator MUST accept `--issue N`, which **pins** issue `N` for one invocation: the
Orchestrator works `N` instead of the head of the order above. Order is a policy, and an operator
sometimes has to override it for a single Run without weakening it for everyone.

The pin **bypasses the order and nothing else** (ADR-0032), which is four separate obligations:

1. **It is applied to the finished order, not folded into the comparison.** The pinned issue is
   moved to the head and every other issue keeps its §3.2 sequence behind it. The sort key stays
   what §3.2 requires — a pure function of the fetched issue fields — because a pin is one
   operator's instruction for one invocation and is not a property of any issue. A Run therefore
   resumes oldest-first the moment the Pin is **spent** (contract 2.14, #644), and **the first
   Pickup that reads the Pin spends it** for the rest of the invocation. A Pickup reads the Pin
   when it binds it; when it passes it over for an answer about the Pin itself — an open
   `blocked_by` dependency, an open closing pull request (**Awaiting merge**, contract 2.17,
   #692), a **Lease** held elsewhere, a refused **Task type**, or an
   authoritative read that finds it no longer eligible; or when it completes its Pool or
   Membership read (§2.1 `complete`) and the Pin is not in it. **A Pickup that could not read the
   Pin leaves it live**: an incomplete or failed read that did not show it, or an admission read
   of the Pin that did not resolve (`readiness_unprovable`, and a failed Lease or **Dynamic
   route** read in a member that takes those reads). The next Pickup promotes a live Pin again. A
   serial-only member walks on past an unread Pin exactly as §3.3 walks past any skip, binding the
   next candidate while the Pin stays live; holding a Pickup for an unread Pin is **Rolling
   dispatch** behaviour, not a family requirement. Once spent, the issue is ordered by §3.2 like
   any other: it is never promoted again, even after it unblocks or reappears, so an invocation
   has at most one `wrapper.pickup.bound` with reason `pin`. Until contract 2.14 this clause said
   a Run resumed oldest-first only once the pinned issue left the **Pool**, which let a Pin that
   made no progress head every later Pickup. `pin-duration.json` pins the spend decision as a
   sequence of Pickups, each taking the Pool and how that Pickup read the Pin.
2. **It outranks Priority.** A pinned issue reached the head because an operator named it,
   whatever its labels said. Were **Priority** to win, `--issue N` would work on most
   repositories and silently do nothing on exactly the ones that use the label. `wrapper.pickup.
   bound` MUST report `reason: pin` for a binding of the **live** Pin, and `order`/`priority` for
   every other binding in the same Run, a binding of the spent Pin included — the pin explains
   one binding, not the whole Run.
3. **It does not bypass eligibility, and an ineligible pin FAILS the invocation.** A pinned issue
   that is closed, missing, unreadable, lacks `ready-for-agent`, or fails the §3.1 AFK-ready
   discriminator MUST end the invocation with the `preflight_failed` exit code, naming what is
   wrong — and for a discriminator failure, naming the **planning document**,
   **non-execution Task type** or **specific missing section**, so the
   operator can fix the issue rather than guess. It MUST NOT fall back to the head of the order:
   §3.3 makes a candidate the runner cannot take a *skip* precisely because a serial Run merely
   walked past it, whereas a pin is an operator naming an issue, and there is no next candidate
   that honours what they asked for. Silently working a different issue than the one named is
   worse than stopping. (#430 removed this clause's former sentence requiring a Parallel-mode pin
   to carry `parallel-safe`, without a version bump; contract 2.14 records that removal. Lacking
   `parallel-safe` decides how a pin is worked, never whether.)
4. **It weakens nothing for any other issue.** The pin promotes; it does not restrict the Pool.
   Every other candidate remains eligible on exactly the terms §3.1 and §3.2 already set.

Exactly **one** issue may be pinned per invocation; a second `--issue` MUST be rejected as a
**usage error** (§10's `usage_error`, not `preflight_failed`) rather than resolved by taking
either value. The invocation is malformed, and "the last one wins" is the silent substitution
this section exists to prevent, arrived at by a CLI parsing default.

**Unread Pin on the Lane path (contract 2.41, Rolling dispatch only).** A live
`parallel-safe` Pin whose Pickup cannot read it holds new Lanes and serial work
for at most **ten minutes of monotonic time**, starting with the first unread
Pickup in the Run. Tracker failure or incompleteness, unprovable Readiness,
the Lease probe, the Dynamic route's evidence feed, capability listing or
selector, base revision and worktree setup share this one clock. Neither a
partial read nor a different failing read resets it. The bound is fixed, not
a Config key, CLI flag or environment variable.

At the bound the hold **lapses**, finally for this invocation. The Pin stays
live, rejoins the cache quarantined, and is retried once a later complete
refresh still lists it (§2.11). Ordinary order resumes behind it, Priority
first, while each later Pickup still promotes the live Pin. A later Lane
setup failure re-caches it quarantined: it never holds again and is never
refused because a read failed. A Pin that is read and refused is spent as
before, including an open blocker, Awaiting merge, a rival Lease, a refused
Task type, stale membership, or a Dynamic-route refusal for exhausted
allowance or deadline. Lease fencing is unchanged.

Lane retries spend no iteration unit. When only the unread candidate remains,
§3.3.1 applies without a Pin-specific ending. Each condition transition emits
one `wrapper.pin.unread` Event (§12) and one diagnostic line, not one per retry;
the Pin's quarantine/setup warnings and the misleading serial-required partial
Pool warning during the hold MUST NOT repeat. Warnings for other candidates
are unchanged. `rolling-unread-pin.json` pins this Lane-path rule; it imposes
no new obligation on serial-only members.

**Unread Pin on the serial path (contract 2.42, Rolling dispatch only).** A
Serial-required Pin uses the same ten-minute clock, final lapse, transition
Event and `read` vocabulary. A serial hold costs **one unit**: only its first
unread attempt is an Iteration on the trace, ending with the **non-terminal**
outcome `pin_unread`, never `preflight_failed`. Retries that still cannot read
the Pin MUST NOT spend a unit or write an Iteration record. A retry that binds
the Pin opens an ordinary Iteration, with its ordinary unit.
If the hold spends the last allowed unit, the normal cap wind-down ends it
without polling: a cap of one cannot fund both the hold and a later Iteration.

Between attempts the Runner MUST wait on the read that failed: a Pool read
for tracker or Readiness failure, evaluating Readiness from that same read;
the Lease remote for a Lease failure; or the evidence feed or capability
listing for those failures. A failed selector has no free probe: retries run
at most once per idle poll interval through the existing routing admission
ledger, charged only what they billed. No new backoff is introduced.

After lapse the Pin loses its serial-ownership exception to the refill
interleave, and Priority latches demand as usual. Each serial Pickup still
promotes the live Pin, but walks on when it cannot read it, as a serial-only
member does. It is tried only when a Pickup reaches it, and never holds again
in this invocation. If it is the only remaining work, §3.3.1 applies without a
Pin-specific ending. The serial "pinned issue … could not be read" warning
collapses into the same transition-only diagnostic; the idle partial-Pool
warning MUST NOT fire during the hold. `rolling-unread-pin.json` covers both
paths. Serial-only members, preflight validation, Pin spending, Lease fencing,
and Summary rows beyond the one `pin_unread` Iteration are unchanged.

The pin MUST be invocation-scoped, and therefore MUST NOT be expressible as a label, an
environment variable, or a persisted Config key. All three outlive the invocation: a label is
global to the tracker and would point every concurrent Run at the same issue, an environment
variable is inherited by every Run launched from that shell, and a Config key by every Run in
that checkout. A flag is the only surface whose lifetime matches the thing being expressed.

Validation MUST happen **once, at preflight**, before the Pool is read. Once per Iteration would
end a healthy Run the moment it legitimately closed the issue it was pinned to, and validating
after the Pool would make an ineligible pin indistinguishable from a backlog that simply did not
contain it. `issue-ordering.json` carries the pin as a per-case `pin` field and pins that it
outranks Priority; the *refusal* is not in that fixture, for the same reason eligibility is not.

### 3.3 Serial Pickup (contract 1.12, MUST)

A serial **Iteration** MUST bind its **Active issue** *before* the agent session starts, from the
head of the §3.2 order. Selection is the runner's decision; the agent's is task type and nothing
else.

Until contract 1.12 the serial loop handed the agent the whole Pool with an instruction to rank
it, and learned which issue had been chosen from a **Working marker** the agent wrote mid-session
(§12, `binding_source: working_marker`), with `closure`, `commit`, and `single_member_pool` as
after-the-fact fallbacks when no marker arrived. That made §3.2 unobservable in serial mode — the
runner ordered a Pool whose order nothing consumed — and made the binding retroactive: everything
the agent produced before the marker had to be re-attributed once it landed.

An Orchestrator running serially MUST:

- **Pick before the session.** Walk the ordered Pool front to back and bind the first candidate it
  admits, emitting `wrapper.issue.activated` with `binding_source: serial_pickup` and the Pickup's
  own UTC instant. The binding is **prospective**: it precedes the first `agent.output` of the
  Iteration, so no output is ever attributed retroactively.
- **Render exactly the bound issue.** The prompt's issue set MUST carry that one issue (§4), not
  the Pool. An Orchestrator MUST NOT instruct the agent to select from a set.
- **Skip and advance, never fail.** A candidate the Orchestrator cannot admit — one whose
  `task-type:` label refuses to resolve a **Routed pair** (§14), one the **Attempt lifecycle** has
  already defeated this Run, or one that is not **ready** (§3.3.1) — MUST be passed over and the
  next candidate tried. A serial Run has no second Lane to leave the candidate for, so a refusal
  that ended the Run would end it over one mislabelled issue. Each skip MUST be reported with the
  issue and the reason, as a `wrapper.pickup.skipped` Event (§12) and not only as a diagnostic.

  **The admissible set is open, and it governs every Pickup (contract 2.0).** Admission is
  whatever an Orchestrator must resolve *at Pickup* in order to start the session on the bound
  issue. The contract names three members: §14's **Routed pair** — which §14 records as *"future
  phase-3 work"* for the native ports — the **Attempt lifecycle**, which refuses a candidate this
  Run has already given up on, and **Readiness** (§3.3.1). A member that resolves none of them
  admits every candidate and binds the head of the order, which satisfies this rule rather than
  skipping it: it has nothing it can refuse. When a native port implements one it acquires that
  refusal and this bullet with it, and its skips and its all-skipped Strike MUST then match the
  reference member's.

  The set is **open**, and this is what may join it: a refusal is admissible when it is a fact the
  runner must resolve at Pickup to start the session, and when it is **not a second opinion on
  something a human already asserted**. Eligibility — the `ready-for-agent` label and the AFK-ready
  discriminator (§3.1) — is exactly such an assertion, and re-deciding it here would be a second
  place for it to disagree. Readiness is not: it is a fact the tracker holds about the issue — its
  dependency graph, and from contract 2.17 the open pull request that will close it — not about
  how the issue was authored.

  The admissible set is a property of **Pickup**, not of the serial loop: it governs a **Lane**
  pickup (`binding_source: lane_pickup`) exactly as it governs this one.
- **Record the binding (contract 1.13).** A **Pickup** that binds MUST emit
  `wrapper.pickup.bound` (§12) carrying the issue, the selection reason — `pin` when §3.2's
  **live** Pin named this candidate (contract 2.14, #644), else `priority` or `order` — and where
  the candidate sat in the order. Selection is the runner's decision as of contract 1.12, and a
  decision nobody
  can see is a decision nobody can audit: the starvation §3.2 exists to end was invisible
  precisely because being passed over left no trace. The record is emitted *after* the
  `wrapper.issue.activated` that publishes the binding, so it never describes a binding the rest
  of the stream does not contain, and every skip that ended in this binding MUST precede it.
  An Orchestrator that resolved a **Routing resolution** at this Pickup MUST carry it on the same
  record (contract 1.21, §14) rather than on an Event of its own.
- **Select and publish are two steps.** The prompt renders the candidate the Pickup *selected*,
  even when publishing its activation fails. An Orchestrator MUST NOT fall back to rendering the
  whole Pool on a failed activation: that restores the menu this section removes, on the one path
  where the runner has already privately chosen a head. The Iteration proceeds unbound — §12's
  fallbacks are exactly what that case is for — and MUST say so.
- **Distinguish "all skipped" from "empty".** A Pool that is empty ends the Run cleanly (§10). A
  non-empty Pool in which *every* candidate was skipped is an Iteration that did no work: it MUST
  count a **Strike** and the Run MUST continue, because the condition is a labelling mistake an
  operator can fix while the Run is still alive.

A **Working marker** remains part of `PROMPT.md`, but its meaning changes with the binding: it is
**attribution, not selection**. A marker naming the bound issue is confirmation. A marker naming a
different issue MUST NOT rebind — the Pickup stands, the disagreement is warned about, and the
marker is recorded rather than obeyed. This is the same immutability §12 already requires of the
first activation; contract 1.12 only moves which event is first.

Serial Pickup does not change **Rolling dispatch**: a **Lane** already binds one issue at pickup
(`binding_source: lane_pickup`) and keeps doing so — and emits the same `wrapper.pickup.bound`
record when it does, because an operator auditing selection is asking one question about a Run,
not two questions about two schedulers. It applies the same admissible set, so a **Lane** MUST
refuse candidacy to a candidate that is not **ready** rather than reserving it and releasing it
again each turn.

### 3.3.1 Readiness (contract 2.0, MUST)

A candidate carrying an open native `blocked_by` dependency is **not admissible**, and from
contract 2.17 neither is a candidate an open pull request will close when merged (**Awaiting
merge**, below). An Orchestrator
MUST pass it over and try the next candidate in the §3.2 order. The candidate stays in the **Pool**
(§3.1), and being passed over MUST NOT count a **Strike** — it was never attempted, so it costs
nothing and is reconsidered on the next **Iteration** with no human touching the issue. See
[ADR-0047](adr/0047-a-blocked-issue-is-not-pickup-admissible.md) and
[ADR-0069](adr/0069-a-candidate-awaiting-a-pull-request-merge-is-not-pickup-admissible.md).

**The read.** An Orchestrator MUST resolve readiness through the **GraphQL** `blockedBy` connection,
not through REST. REST is documented to undercount cross-repository dependencies and to do so
silently — there is no `totalCount` to notice the shortfall by — so a REST read can report a blocked
candidate as ready, which is the one outcome this section exists to prevent. `gh issue list` and
`gh issue view` both serve `--json blockedBy` from GraphQL (`gh` 2.94.0 and later), so the
requirement is on the *source of the connection*, not on which `gh` subcommand fetched it.

**The connection rides a read already being made.** An Orchestrator MUST NOT pay a per-candidate
round-trip for readiness. `blockedBy` MUST be requested on the §3.1 collection read and the
**Membership read** (§9), then carried with each candidate. Thus collecting a **Pool** and
refreshing Membership cost nothing extra however large the Pool grows. The closing pull-request
references ride the same reads (contract 2.17, **Awaiting merge**, below); only their states cost
a request, and that cost is per read, never per candidate.

**Pickup** (serial, §3.3) takes the readiness verdict while it walks the ordered Pool, from the
connection the collection read carried for that candidate. It MUST NOT issue a second dependency
read to decide that verdict. **Lane candidacy** (Parallel mode, §9) takes its verdict from the
continuously refreshed **Membership read**, which is the only read a scheduler turn takes. A Lane
that reserves a candidate still performs its normal Pickup validation; candidacy is a *cheaper
refusal taken earlier*, never a replacement for that validation.

A **Membership read** that could not determine a candidate's blockers — or, from contract 2.17,
whether a pull request that will close it is open — leaves readiness **unknown**,
which is not ready — matching how an incomplete read already leaves the Pool's emptiness unknown
(§9) rather than reporting it empty. A refusal the same read did prove outranks the unknown
(**Precedence**, below).

**One hop.** An Orchestrator MUST read the candidate's own `blockedBy` connection and MUST NOT
traverse the dependency graph further. Transitive traversal is a **non-goal**: it computes a
property of the graph rather than reading an assertion about an issue, and it is unbounded in
depth. A candidate blocked by *itself* is therefore **blocked** like any other; a cycle of length
two or more is indistinguishable from an ordinary blocker at one hop, and no member is required to
detect one.

**A blocker in another repository blocks**, identically to one in this repository, and the reported
reason MUST carry the full `owner/repo#number`. The verdict MUST NOT depend on where the blocker
lives: a `blocked_by` edge is a human assertion, and it does not weaken by crossing a repository
boundary.

**Completeness.** `blockedBy` is a paginated connection. An Orchestrator MUST request at least
GitHub's per-issue cap of 50 links in a single page; asking for fewer is a member defect, not an
expected state. Where the returned nodes do not account for `totalCount`, or a node comes back
unreadable, readiness has **not been proven** and the candidate MUST be skipped under
`readiness_unprovable` — unless its reads prove a refusal that outranks it (**Precedence**,
below) — and never under `blocked_by_open_dependency` on the strength of what went unread.
`readiness_unprovable` and `blocked_by_open_dependency` are different facts: the first reports
that no assertion could be read, and there may be no blocker at all; the second reports an open
blocker that was read. Reporting an unprovable read as blocked would assert the very thing the
read failed to establish, and would tell an operator to wait for a blocker to close when the wait
can never end.

**Reason vocabulary.** A readiness skip MUST report one reason from this closed vocabulary on its
`wrapper.pickup.skipped` Event (§12):

| Reason | Meaning |
| --- | --- |
| `blocked_by_open_dependency` | At least one `blocked_by` dependency was read and is open |
| `awaiting_pull_request_merge` | At least one pull request that will close the candidate was read as open (contract 2.17) |
| `readiness_unprovable` | The `blockedBy` connection was incomplete or a node was unreadable, or (contract 2.17) the closing pull-request references were incomplete or a closing pull request's reference or state could not be read, and no refusal above was proven |

A candidate whose reads establish more than one reports the first in the table's order (contract
2.17, **Awaiting merge**, below). `issue-readiness.json` pins the verdict and the reason for every
case it holds. `awaiting-merge.json` pins the Awaiting-merge reason, the precedence among all
three, and the unbound-Pool rule by reason.

**An unread refusal may not establish a terminal Pool fact (contract 2.7, MUST).** A Pool that bound
nothing ends the Run under one of three reasons, and `readiness_unprovable` outranks the other two.
Where **every** candidate was refused and **at least one** refusal was `readiness_unprovable`, the
Run MUST end under `preflight_failed` (§10) — not `all_skipped`, and not `all_blocked`. Where every
refusal was a **wait** — `blocked_by_open_dependency`, or from contract 2.17
`awaiting_pull_request_merge`, in any mix — the Run ends `all_blocked`, and otherwise
`all_skipped`, both exactly as before. `conformance/exit-codes.json` pins this as
`unbound_pool_cases`, so the family asks one rule rather than restating it per member. Those
cases count refusals and cannot tell the two waits apart, so `awaiting-merge.json` restates the
rule by refusal reason (contract 2.17). Where Rolling dispatch reaches
`all_blocked` or `all_skipped` from its Pool cache, the Run's end records the candidates behind
that claim as `refusals` (§12, contract 2.12, #643); `preflight_failed` carries none.

This is §2.2's rule at the next seam down. `all_skipped` means "a labelling mistake an operator can
fix" and `all_blocked` means "every candidate proves a wait no work inside the Run can end" — an
open blocker, or from contract 2.17 an open pull request that will close it. Both are claims about
the **work**, and `readiness_unprovable` is a report about the **read**. A Pool nobody managed to
read may be entirely ready, so either verdict would assert the thing the read failed to establish.
`preflight_failed` states what is true instead: a precondition this Run needs is not satisfied and
an operator can repair it. Because an unprovable verdict carries no blockers by design, the ending
MUST name the candidates whose readiness could not be read, or an operator is handed exit 1 and
nothing to act on.

**Rolling dispatch is not bound by this the same way.** A Rolling Run holding independent evidence
of remaining work MUST keep quarantining and retrying an unreadable candidate rather than ending
(§12, *Rolling-dispatch contribution lifecycle*); the rule above governs the point at which a walk
that read the whole Pool ends the Run on its own evidence.

**Lane candidacy (Parallel mode).** A **Lane** MUST refuse **candidacy** to a candidate that is not
ready, rather than reserving it and declining it at its own Pickup. The **Attempt lifecycle** (§9)
fixed the shape: a Lane's only way to decline a reservation hands the candidate back to the list it
came from, so a candidate that will be refused every turn would be reserved, skipped and released
once per scheduler turn for the rest of the Run. Refusing candidacy says the same thing once.

Refusal is **not eviction**. The candidate MUST stay in the scheduler's cache, because the next
**Membership read** is the whole of what promotes it: a blocker closing mid-Run — or, from
contract 2.17, a closing pull request that stops being open — makes it
candidate-eligible on the following refresh, with no Run restarted and no human touching the issue.
This is what separates readiness from an **Attempt-lifecycle** defeat, which nothing inside the Run
can undo: a defeated candidate remains Pool membership but cannot become candidate-eligible
again in that Run.

Readiness **composes** with the other candidacy predicates and MUST NOT replace any of them: a
candidate must still carry `parallel-safe`, must still pass the Attempt-lifecycle skip, and the
scheduler's own collision guard is untouched.

Because both seams read the same assertion, **both orders MUST agree**: a Lane MUST NOT reserve an
issue a serial Iteration of the same Run already found Blocked or Awaiting merge, and a serial
fallback taken while Lane concurrency is throttled MUST NOT bind one the scheduler already
refused. A candidacy refusal emits no Pickup skip — it is the churn this rule exists to remove —
while a serial Pickup skip reports itself as §3.3.1 requires. A Lane's refusal of candidacy is
instead recorded on the Run's end (contract 2.12, #643): when a Rolling terminal decision ends
`all_blocked` or `all_skipped`, `wrapper.run.end`'s `refusals` (§12) names every survivor it
refused and why, including candidates no Lane Pickup ever saw.

#### Awaiting merge (contract 2.17, MUST)

A candidate that an open pull request will close when merged is **Awaiting merge**, and it is not
admissible (#692,
[ADR-0069](adr/0069-a-candidate-awaiting-a-pull-request-merge-is-not-pickup-admissible.md)). The
work already exists: a session would redo it, and the wait clears itself when the pull request
merges or closes. **Readiness** therefore means that nothing outside the Run stands between the
candidate and its session — no open `blocked_by` dependency, and no open pull request that will
close it. Awaiting merge is a Readiness verdict, not a **Pool exclusion** (§3.1), so everything
this section requires of a Blocked candidate holds for it too: it stays in the **Pool**, costs no
**Strike**, is reconsidered on the next **Iteration**, and is refused **Lane candidacy** without
being evicted. It is never reported as **Blocked**, which names an open dependency.

**Only a pull request read as open refuses.** The pull requests that will close an issue are its
GraphQL `closedByPullRequestsReferences` connection, which `gh issue view` and `gh issue list` both
serve as `--json closedByPullRequestsReferences` (`gh` 2.94.0 and later). A pull request read as
`OPEN` refuses, a draft included: a draft reports `OPEN`, so whether it is a draft is never read.
`MERGED` and `CLOSED` never refuse. A merged pull request can leave its issue open, and a closed one
will never close it. The default connection omits pull requests closed without merging but keeps
merged ones, and gh's projection of a node carries its id, number, url and repository but no
state, so appearing in the connection proves nothing on its own. A pull-request candidate in PR
mode (§2) is never Awaiting merge: a member reads no closing references for it and resolves no
state, just as `blockedBy` does not apply to it.

**One hop.** An Orchestrator MUST read the candidate's own connection and nothing beyond it: a
pull request's checks, reviews, mergeability and own references are never read. A closing pull
request in another repository refuses exactly as one in this repository does.

**Every read that decides Readiness resolves its own states.** The connection MUST be requested
wherever `blockedBy` is: on the §3.1 collection read, on each **Membership read**, and on each
authoritative re-read of one candidate — a Lane's own Pickup validation, and the re-read a
candidate gets when its **Routing preparation** starts (§14.6). Each such read MUST resolve the
states of the pull requests it carries before it takes a verdict, with GraphQL `nodes(ids:)` over
their distinct ids. One request resolves at most 100 ids, so a read carrying `d` distinct
references makes `ceil(d / 100)` state requests. Its cost grows with the distinct references it
carries, never with its candidates. A pull request several candidates share is resolved once, and
a read carrying none makes no request, so "at most one extra request per read" is the case of up
to 100 distinct references. A re-read of one candidate therefore pays one request when that
candidate carries a reference and none when it carries none. No verdict is taken from states
another read resolved, so a merge between two reads is seen by the second. The serial Pickup walk
and Lane candidacy issue no read of their own. They take their verdicts from the read that carried
them, exactly as they do for `blockedBy`.

**Completeness is decided by the carrier.** gh projects neither `totalCount` nor `pageInfo` for
this connection. `gh issue view` pages it a hundred nodes at a time until `hasNextPage` is false,
so a view-carried connection is complete at any length. `gh issue list` pages only the Issues
connection and asks each issue for one page of a hundred references. A list-carried connection of
fewer than 100 nodes is therefore complete, and one of exactly 100 is **incomplete**, because it
may have been cut short. A reference node gh rendered from `null` arrives as its zero value — an
empty id and number `0` — and is **unreadable**.

**What leaves Readiness unproven.** Each of the following leaves the candidate's Readiness
unproven — `readiness_unprovable`, never admitted:

- an incomplete connection;
- an unreadable reference node;
- a state request that failed, which leaves unread only the ids it carried;
- a state request that returned `null` for an id, because the token cannot see the pull request.

Admitting on an unread state would bind work that may already sit on an open pull request, which
is the one outcome this part exists to prevent.

**Precedence.** A candidate reports the first of `blocked_by_open_dependency`,
`awaiting_pull_request_merge` and `readiness_unprovable` that its reads establish, and it is
admissible only when they establish none. Blocked outranks Awaiting merge. So every candidate
Blocked before contract 2.17 reports exactly the reason it reported, and a candidate carrying both
names its blockers only. Both proven waits outrank `readiness_unprovable`, in either connection. A
candidate whose `blockedBy` read is unprovable beside a pull request read as open is Awaiting
merge, naming that pull request, and a blocker read as open outranks an unread pull-request state.
A fact that was read is never displaced by one that could not be.

**The reason** is `awaiting_pull_request_merge: <owner/repo#N>[, <owner/repo#N>...]`. It names
every closing pull request read as open by its full reference, in connection order, the way
`blocked_by_open_dependency` names blockers. It reports an assertion that was read, and the
operator's next act is to merge or close what it names.

**The family's other rules take it as a wait:**

- **The Pin.** An Awaiting-merge **Pin** is an answer about the Pin itself, so it is passed over
  and **spent** (§3.2), exactly as a Pin with an open `blocked_by` dependency is. A Pin whose
  Readiness is unproven stays live.
- **The unbound-Pool rule.** `awaiting_pull_request_merge` counts as a wait beside
  `blocked_by_open_dependency` (above). A distinct ending for a Pool that waits only on merges is
  deliberately not added: both are waits no work inside the Run can end, and each refusal's reason
  already tells them apart.
- **Rolling dispatch.** Lane candidacy refuses an Awaiting-merge candidate exactly as it refuses a
  Blocked one. A Rolling terminal decision's `refusals` (§12) carries each such candidate with its
  full reason.

**No Event field.** `wrapper.pickup.skipped` carries the reason string, and the reason string
carries the references. No Event field is added, and `event_schema_version` does not move. No
fixture the Dashboard reads changes either. So `event-schema.json` and `dashboard-insights.json`
keep the version pins they declare (§14.4), and the Dashboard core's `WRAPPER_CONTRACT_VERSION`
keeps its value, as all three did at contract 2.13 (ADR-0069).

`conformance/awaiting-merge.json` pins the read shape, the answers ADR-0069 records, the verdict and
reason for every case, and the unbound-Pool rule by refusal reason. It is a new fixture rather than
new cases in `issue-readiness.json` or `exit-codes.json`, which stay exactly as they are. Each
Orchestrator records an **Owed waiver** on it until its own ticket turns that waiver into a
**Fixture claim** (§13.1), and the Dashboard records a **Permanent waiver**.

## 4. Prompt assembly & agent invocation (phase 1, MUST)

Each Iteration MUST supply one fresh Agent session, through the Orchestrator's
supported session interface, with at minimum:

- the issue set — for a serial Iteration, the **one** issue bound by §3.3; for a Lane, its own
  reserved issue,
- the last **five** commits, and
- the resolved **`PROMPT.md`**.

`PROMPT.md` resolution follows project → global → packaged precedence (the project copy wins).
Within the **project** scope the Orchestrator MUST probe the lowercase `git-loopy/prompt.md` first
and then the uppercase `git-loopy/PROMPT.md` (first hit wins): the kit ships the uppercase variant,
and probing the lowercase name first keeps the override resolvable on case-sensitive filesystems
(typical on Linux) while case-insensitive ones (APFS/HFS+ on macOS, NTFS on Windows) accept either
casing. The Orchestrator MUST observe the session's actual completion or failure,
including transport loss. A process-based interface MUST capture the agent process's real
exit status (not the exit status of a pipe it is teed through), so an agent crash is never
mistaken for a clean turn. Streaming/live output is rendered per port (plain text in phase 1; the **TUI helper** from
phase 2).

**Host yield policy (contract 2.32).** Every process that does a Run's work — the agent turn and
every tool command it starts — MUST run under the host's declared **Host yield policy**, so an
unattended Run does not take the operator's machine away from them. On macOS that policy is the
`utility` QoS clamp, applied at launch and inherited by children. `nice` and the `background`
clamp do not qualify: `nice` leaves the foreground a fraction of the cores the clamp leaves it,
and the `background` clamp starves the Run itself (#788). A platform that declares no policy is
`unsupported`, and the Orchestrator starts the turn unchanged there rather than substituting a
mechanism this clause rejects. An operator opts out with `GIT_LOOPY_HOST_YIELD=none` (§11), and
the Run discloses what it actually applied on `wrapper.run.start` (§12).

## 5. Auto-close backstop (phase 1, MUST)

After the agent turn, the Orchestrator MUST walk the Iteration's **new** commit messages for
GitHub closing keywords and close any still-open referenced issue **that was in this Iteration's
Pool**, with a comment pointing at the commit SHA(s).

The close-keyword match MUST be equivalent to the reference regex
(`git_loopy.wrapper.CLOSE_KEYWORD_RE`):

```
(?i)(close[sd]?|fix(?:es|ed)?|resolve[sd]?)\s+#(\d+)
```

- Case-insensitive.
- Matched **line by line**, splitting on `\n` only (not on `\r`, `\v`, `\f`, or Unicode line
  separators — POSIX `grep` semantics).
- Referenced issue numbers deduplicated in **first-encounter order**.
- **Pool-whitelisted:** a `Closes #N` for an `N` not in this Iteration's Pool MUST be ignored, so
  a stale or mis-numbered reference cannot act on an unrelated issue. The whitelist is the
  **Pool**, not the §3.3 bound issue: an agent that finishes a neighbouring issue on the way
  through should still close it, and narrowing the whitelist to the binding would silently drop
  those closures.
- **Issues only:** the backstop MUST NOT close a PR. PRs are *advanced*, never closed, by the
  Orchestrator.

Any change to the commit-message convention in `PROMPT.md` MUST be mirrored here and in the
Conformance regex fixtures.

## 6. Progress & Strike accounting (phase 1, MUST)

An Iteration "made progress" **iff** it produced at least one **agent** commit **or** at least one
wrapper closure. (PR mode: a PR head-SHA advance also counts as progress.)

- A runner-authored **Checkpoint** (§7) MUST NOT count as progress.
- The legacy `<promise>NO MORE TASKS</promise>` sentinel is **informational only** and MUST NOT
  be a Strike input in its own right.

What a **Strike** counts depends on whether the Runner holds an **Attempt lifecycle** (§14):
every Runner's **Pickup** binds one issue per Iteration (§3.3), but only a Runner that holds a
lifecycle keeps a count of that issue's attempts to charge. §14 owes one to every Orchestrator; a
Runner that does not yet hold it keeps the second accounting below:

- **A Runner with an Attempt lifecycle** (contract 2.22, ADR-0070) MUST charge **one Strike to the issue a
  session worked for every Session outcome** that session reaches (§14.3) — silent no-progress,
  timeout, crash, no more tasks, or content-filtered. In the Python Runner, a session that a
  terminal account refusal ended MUST charge none (§19.1, contract 2.40). A session that advanced
  its issue MUST charge
  nothing unless it timed out or crashed: progress refutes silent no-progress, no more tasks and
  content-filtered, but a timeout or crash is an ending whether or not the session advanced.
  Strikes are counted **per issue, per Run**: one issue's Strikes MUST NOT count against any other
  issue, progress MUST NOT refund any, and a `skipped` issue MUST
  NOT be charged further. `GIT_LOOPY_MAX_NMT_STRIKES` (default `3`) is therefore N, *how many
  Strikes each issue gets*: an issue holding fewer than N stays eligible for a retry, and the N-th
  skips it (§14.3). The Run MUST NOT stop on Strikes — it never ends `stuck` and never latches a
  `strike_limit` Wind-down (§10.1); a Run that can bind none of what remains ends `all_skipped`
  (§10).
- **A Runner without an Attempt lifecycle** MUST keep the original accounting: an Iteration that made no
  progress records a Strike, `GIT_LOOPY_MAX_NMT_STRIKES` (default `3`) **consecutive**
  no-progress Iterations end the Run with exit `1` (§10, `stuck`), and progress resets the
  consecutive-strike counter.

`conformance/progress-strikes.json` forks along exactly that line: from fixture schema `2` a case
MAY carry a `distributions` selector naming the members whose accounting it describes, and a case
carrying none is family-wide. An adapter MUST run the cases naming its own distribution and MUST
NOT run the others. From fixture schema `3` a step's `strikes` and `outcome` belong to the
Iteration-counting accounting alone, as does a case's `max_strikes`: an adapter for a Runner with an
Attempt lifecycle MUST assert each step's `progress` and MUST NOT read any of the three, because progress is
one input to the Session outcome that charges its Strike, which `conformance/attempt-lifecycle.json`
pins.

## 7. Checkpoint (phase 1, MUST)

After accounting, if the working tree has any uncommitted **or** untracked changes, the
Orchestrator MUST stage everything (`git add -A`, honouring `.gitignore`) and make exactly one
**close-keyword-free** commit attributed to the **Active issue**, so the next Iteration starts on
a clean tree and no work is lost. A Checkpoint:

- MUST NOT contain a closing keyword (it must never auto-close an issue),
- MUST be excluded from Strike progress (§6) and from the run-summary commit tally,
- MUST warn-but-not-abort on failure (e.g. nothing to commit).

## 8. Auto-push (phase 1, MUST)

Immediately after the Checkpoint, whenever the Iteration produced **new commits** (agent commits
and/or the Checkpoint just authored), the Orchestrator MUST `git push` the current branch to its
configured upstream. Push failures — no upstream, unreachable/missing remote, auth failure, or a
non-fast-forward rejection — MUST **warn but never abort**, so a **local-only repo completes
normally**. An Iteration that produced no new local commits MAY skip the push.

## 9. Iteration cap (phase 1, MUST)

An optional positional argument `N` caps the Run at `N` Iterations. `0` or omitted means
unlimited. Reaching the cap is a **clean** exit (`0`, §10). A non-numeric argument is a usage
error (exit `2`).

## 10. Exit codes (phase 1, MUST)

| Exit | Meaning              | When                                                                 |
| ---- | -------------------- | -------------------------------------------------------------------- |
| `0`  | Clean — queue empty  | An Iteration's collection (§2) finds the Pool empty.                 |
| `0`  | Clean — cap reached  | The optional iteration cap `N` (§9) is reached.                      |
| `1`  | Aborted — stuck      | A Runner without an Attempt lifecycle spent its `GIT_LOOPY_MAX_NMT_STRIKES` Strike ceiling (§6). |
| `1`  | Aborted — all skipped | A Pickup found the Pool non-empty and could bind none of it (§14.3). |
| `1`  | Waiting — all blocked | Every Pickup refusal proved a wait: an open native blocker, or an open closing pull request (§3.3.1, contract 2.17). |
| `1`  | Aborted — preflight  | A required precondition failed before the first Iteration (§1), the Pool could not be read (§2.2), an unread refusal left it unresolved (§3.3.1), or the required session interface refused admission of work (§4, contract 2.44). |
| `1`  | Stopped — operator   | The operator ended the Run deliberately (§10.1, contract 2.3).       |
| `1`  | Stopped — account    | A terminal, account-identifying harness refusal ended a Python Run: `account_failure` (§19.1, contract 2.40). |
| `2`  | Usage error          | Malformed invocation (e.g. non-numeric iteration cap, §9).           |

Exit code `3` is retired. It used to mean a Run that continued past a Dashboard
fault. The Run now outlives its client, so a client fault is not a Run outcome
and the code must not be reused (`exit-codes.json` `retired`, #459).

A Runner with an **Attempt lifecycle** (§14) never ends `stuck` (§6, contract 2.22). It MUST report a Run
that could bind none of the Pool as `all_skipped`, and MUST NOT report that as the exit-`0` empty
queue: "there is nothing to do" and "I could not take any of what there is" are different facts
about the repository, and only the first is a finished Run. The `all_skipped` reason is required
from contract 1.27 because an Iteration that binds nothing reaches no Session outcome and charges
no Strike — so without a terminal reason of its own, a Run every one of whose candidates is
defeated would re-walk the same Pool for as long as its Iteration cap allowed. From contract 2.22
it is also the only way a Run that has skipped everything ends, because the Run never stops on
Strikes. A Runner without an Attempt lifecycle reaches this reason only when its Pickup refuses
every candidate for another reason, such as **Readiness** (§3.3.1); §10 is the family-wide
termination matrix that `conformance/exit-codes.json` pins for every member.

`all_blocked` is terminal on the same evidence: a Run cannot close a blocker, or merge a pull
request its own Pickup refused to redo, without first starting work, and no candidate can start.
It deliberately shares exit `1` with `all_skipped`.
Both leave work unfinished, so an unattended caller must not treat either as the clean,
exit-`0` empty Pool; the distinct reason is the actionable branch for a caller that can wait for
dependency closure or a merge instead of repairing a refusal. `all_blocked` applies only when every
skipped candidate proves a wait — an open dependency or, from contract 2.17, an open closing pull
request (§3.3.1). A mixed Pool remains `all_skipped`, so waiting never hides
work an operator can fix — except where the mix holds a refusal nobody could read, which §3.3.1
sends to `preflight_failed` instead. Both of these reasons are claims about the *work* in the
Pool, and neither may be established by a *read* that failed.
For a Rolling terminal decision, the Run-end refusal record (§12, contract 2.12, #643)
captures the candidates behind either claim; a failed read has no such record.

**Session-interface admission (contract 2.44).** A protocol handshake refusal
before the first Agent is work-admission failure even if discovery has already
opened an Iteration. A Run that owns one headless server and must reclaim it
after transport loss or unacknowledged session cleanup MUST reconcile that turn
normally before refusing further
work as `preflight_failed`; it MUST NOT restart a second server or leave an
Iteration or Run without its terminal Event. An already reached Iteration cap
or Strike limit keeps its normal outcome. This adds no Session outcome or
Ending and changes no progress/Strike rule (ADR-0103, #1005). A session timeout
or error whose abort and detach are acknowledged, with the transport still
intact, MUST keep the server available for the next fresh session and retain
ordinary Iteration and Strike reconciliation.

### 10.1 An operator Stop is a decided outcome (contract 2.3, MUST)

An Orchestrator that offers the operator a **Stop** MUST terminate it under the `operator_stop`
reason and its **non-zero** exit code. A Stop is a *decided* end to a Run — a human chose it, and
work was left unfinished — so it MUST NOT be reported as the exit-`0` empty Pool, and it MUST NOT
borrow the vocabulary of an exit nobody decided. A supervising script is never told everything was
fine (ADR-0024). An Orchestrator that offers no Stop never reaches this reason and is not required
to name it beyond mapping it, exactly as §10 requires of `all_skipped`.

The Stop itself takes **two stages** (ADR-0043), driven by the same gesture repeated:

1. The first latches a wind-down. Refill, new **Lane** reservations and new **Iterations** stop at
   once; every started contribution and **Integration** operation runs to completion and
   integrates. The latch is durable — a later publication MUST NOT resume refill, which is what
   distinguished it from the revocable drain a spent **Strike** ceiling latched before a Runner
   with an Attempt lifecycle stopped draining on Strikes (§6, contract 2.22).
2. The second cancels the agent sessions still running, **salvaging** each one's workspace as a
   **Checkpoint** first. Cancellation is *requested*, never awaited.

Cancellation stops at **round boundaries** — a Lane agent session, or a bounded auto-resolution
session inside an Integration cascade — and MUST NOT interrupt a publish transaction: the merge of
an already-verified stage, the issue closure, and the branch deletion. A Run torn open mid-publish
manufactures the one state nothing reconciles, and the transaction is seconds long.

A contribution or Iteration ended by the second stage is **visible and blameless**: it MUST produce
a **Summary** row, and it MUST feed neither the **Strike** counter nor **Demotion**. A human
pressing a key is not evidence against a **Routed pair**. No third, harder in-band verb exists; the
operating system already provides one, and salvage is what makes it safe.

## 11. Environment-variable surface (MUST honour the phase-1 core)

Resolution precedence across the family is **CLI flag > env var > project config > global config >
built-in default** (config tiers arrive in phase 3; phase 1 honours CLI + env + default).

| Variable                       | Phase | Default          | Meaning                                                        |
| ------------------------------ | ----- | ---------------- | -------------------------------------------------------------- |
| `GIT_LOOPY_MODEL`              | 1     | `gpt-6.1-sol`    | Model id (bare base id).                                       |
| `GIT_LOOPY_REASONING_EFFORT`   | 1     | `max` for the built-in model | `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, or `max`; omitted and explicit `none` are distinct. A recognized model-id suffix is peeled into this field, and selecting another model without an effort leaves it omitted so the backend chooses. |
| `GIT_LOOPY_ISSUE_SOURCE`       | 1     | `github`         | `github` or `prds` (legacy local-markdown mode).              |
| `GIT_LOOPY_MAX_NMT_STRIKES`    | 1     | `3`              | A Runner with an Attempt lifecycle: Strikes each issue gets before it is skipped. Without one: consecutive no-progress Iterations before abort (§6). |
| `GIT_LOOPY_INCLUDE_PRS`        | 3     | off              | `1`/`true`/`yes` to also advance `ready-for-agent` PRs.       |
| `GIT_LOOPY_INTERACTIVE`        | 2     | auto (TTY)       | MUST be honoured only by a member whose declared parallel capability manifest exposes this operator choice. Python refuses it: the Dashboard is available whenever stdout is a terminal, and the line printer runs when it is not. |
| `GIT_LOOPY_MODEL_SELECT`       | 3     | off              | `1` enters the startup model picker (**ModelSelectionMode**). |
| `GIT_LOOPY_DENY_TOOLS`         | 1     | empty            | Denylist of tools (set *union* across config tiers).          |
| `GIT_LOOPY_DENY_SKILLS`        | 1     | empty            | Deprecated denylist of skills (set *union* across config tiers); subtracts only (§17). |
| `GIT_LOOPY_ENABLED_SKILLS`     | 3     | unset            | Exact replacement of the configured base **Skill policy** for one Run; an explicit empty value is a real empty policy (§17). |
| `GIT_LOOPY_SEND_TIMEOUT_SECONDS`| 1    | impl default     | Per-iteration agent send timeout.                             |
| `GIT_LOOPY_OTEL_ENABLED`       | 4     | off              | `1` enables OTLP export (or `OTEL_EXPORTER_OTLP_ENDPOINT`).    |
| `GIT_LOOPY_MAX_PARALLEL`       | 5     | `1`              | MUST be honoured only by a member whose declared parallel capability manifest exposes an operator-selected Lane count; Python refuses it because its Execution host declares the ceiling. |
| `GIT_LOOPY_WORKTREE_SETUP`     | 5     | none             | Per-worktree setup command for **Parallel mode**.             |
| `GIT_LOOPY_HOST_YIELD`         | 1     | `utility` on macOS, otherwise nothing to apply | The **Host yield policy** (§4). `utility` applies the macOS QoS clamp; `none` opts out. Any other value is refused with the preflight-failure exit code — a policy this contract does not define is never silently downgraded. On a platform that declares no policy there is nothing to apply, and the Run discloses `unsupported` (§12) rather than an opt-out the operator never made. |

## 12. Event schema (phase 1, MUST)

Every Orchestrator MUST emit its structured record as JSONL using the shared **Event schema**
(`git_loopy.events`), so the **TUI helper**, the `.git-loopy/logs/<iso>-<run_id>.jsonl` replay
log, and any external consumer read one format regardless of which port produced it.
A literal in `retired_event_types` MUST NOT be emitted by any member.
`wrapper.dashboard.fault` is retired there: a Dashboard fault is a client failure,
not a Run event (#459).
The additive Event schema has compatibility `schema_version` **1**; changing the Wrapper contract
does not implicitly change that version. Unknown event types and unknown payload fields remain
additive and MUST be ignored by compatible consumers.

**`wrapper.pin.unread` (contract 2.41; serial path added in 2.42)** announces an
Unread Pin under Rolling dispatch. It is Run-scoped: `iter` is null, with no `contribution_id` or
`lane_id`. Required payload: `issue`, `state`, `read`, `reason` (the failing
read's own text), and `first_unread_at` (UTC RFC3339, unchanged throughout the
condition). `read` is one of `tracker`, `readiness`, `lease`, `route_evidence`,
`route_capabilities`, `route_selector`, `base_revision`, or `worktree`.
`state` is `holding` on the first unread Pickup or a changed failing read
while holding; `lapsed` when the bound passes or the failing read changes
after the lapse; and `ended` when the Pin binds, is spent, or Stop ends the
condition. Only `ended` carries `outcome`, respectively `bound`, `spent`, or
`stopped`. Retrying the same failing read emits nothing, even if its reason
text changes. This Event remains additive within schema compatibility 1.

`wrapper.iteration.end` may carry the non-terminal `outcome: pin_unread`
(contract 2.42) for the single charged Iteration of a serial hold (§3.2).
It is not a Run outcome, a preflight failure, a Session outcome, or a Strike.
Unchanged unread retries emit neither `wrapper.iteration.start` nor
`wrapper.iteration.end`.

**Unread-Pin notice (contract 2.43).** The Python attach client and Rust
Dashboard MUST fold `wrapper.pin.unread` into the identical lines pinned by
`unread-pin-notice.json`: the Pin, failing read and its reason, and
`first_unread_at`. While `holding`, the notice says new work is held until
`first_unread_at` plus ten minutes; while `lapsed`, it says the order is
proceeding behind the Pin. Instants use UTC RFC3339 with `Z`, no zero fraction,
and six fractional digits otherwise, independent of the viewer's zone.
Only Events change the notice: the viewer MUST NOT infer a lapse from its
clock. A changed read replaces the notice; `ended` (whether `bound`, `spent`,
or `stopped`) or Run end clears it. The line-printing attach client prints
each changed notice once and retains historical scrollback when clearing its
current fold. The Dashboard updates or removes its live notice without
holding the Run open. Shell and PowerShell have no attach client and waive
this presentation fixture as out of scope. Older consumers may continue to
ignore the additive Event.

Every line shares this envelope, with keys in a stable order (envelope keys first, then payload
keys sorted):

```json
{"ts": "2026-05-16T00:00:00.000Z", "run_id": "01HXR...", "iter": 3, "type": "...", "...": "..."}
```

The `type` **string literals** — not the constant names — are the contract, and they are pinned
here against `git_loopy.events`. Wrapper-emitted types (phase 1 core): `wrapper.run.start`,
`wrapper.run.end`, `wrapper.iteration.start`, `wrapper.iteration.end`,
`wrapper.afk_ready.collected`, `wrapper.commit.recorded`, `wrapper.checkpoint.recorded`,
`wrapper.push.recorded`, `wrapper.auto_close`, `wrapper.strike`, `wrapper.pr.advanced`,
`wrapper.ask_user.attempted`. Contract-2.38 additions: `wrapper.issue.closed` and
`wrapper.issue.close_failed` (§21). Contract-1.5 addition within compatibility schema 1:
`wrapper.pool.excluded` — one per `ready-for-agent` candidate the discriminator rejected (§3.1),
carrying `issue`, `title`, and one `reason` from the closed exclusion vocabulary, emitted in source
order *before* the `wrapper.afk_ready.collected` it explains. That collection Event additionally
carries `excluded`, the count of exclusions, so a replay can tell an empty tracker apart from a
tracker whose every candidate was rejected. `wrapper.pool.excluded` is Run-scoped, never
contribution-scoped: it names work that never became a **Lane contribution**, so it carries the
collecting Iteration's `iter` and no contribution identity.
Dashboard Insight additions within compatibility schema 1 are `wrapper.issue.activated`,
`agent.output`, `usage.context_window`, and the `subagent.started` / `.completed` / `.failed`
lifecycle; `wrapper.skill_policy.resolved` is the redacted Run-scoped record of the frozen
**Effective Skill policy** (§17). Rolling-dispatch additions within compatibility schema 1 are
listed under *Rolling-dispatch contribution lifecycle* below. Producing these additive events is
capability-dependent. TTY attach-client failures are local UI failures only: they emit no special
Event and do not change the worker's own Run record.

Contract-2.4 puts **Wind-down** on the wire. A Run emits
`wrapper.stop.requested` when it latches a drain or escalates it to cancellation:
`cause` is one of `operator_stop`, `strike_limit`, or `iteration_cap` (a Runner with an
Attempt lifecycle produces no `strike_limit` from contract 2.22, §6); `stage` is
the ordered ladder `drain`, then `cancel`; and `draining` is the observed number
of contributions still in flight (`0` for a serial Run). Only `operator_stop` may
emit `cancel`. The Event records the true latch, not an input gesture, so each
transition emits once and a third Stop gesture emits nothing. A green publication
may clear only a Strike drain; that transition emits `wrapper.stop.lifted` with
`cause: "strike_limit"` and its observed `draining` count. No Runner produces it
from contract 2.22, since none drains on Strikes and lifts; it stays declared so
a replayed log still reads. Dashboard consumers
derive their stopped state from these Events: a trace that predates them is
unknown, and `wrapper.run.end` with `outcome: "interrupted"` is not a Stop.

Contract 2.22 (ADR-0070) names whose **Strike** a `wrapper.strike` is. It
carries `strikes`, `max_strikes` and `outcome` (`warn`, `skip` or `abort`). A
Runner with an Attempt lifecycle (§6) MUST add the `issue` it charged and the `ending`, the
**Session outcome** that charged it; `strikes` is then that issue's count and
`max_strikes` is N, and `outcome` is `skip` on the N-th Strike and `warn`
before it, never `abort`. A Runner without one omits both, and `strikes`
is its Run-wide consecutive count. A consumer MUST NOT read an issue-naming
Strike's count as the Run's: it shows the count of the issue at stake and
never sums across issues. A finalized contribution's `strike_reaction` is
`+1` when its session's ending charged its issue and `none` otherwise;
`reset` is no longer produced, because nothing refunds a Strike.
Note the shape: each is dotted `wrapper.<noun>.<verb>`, with underscores used only *within* a
segment (`afk_ready`, `auto_close`, `ask_user`, `pr`, `work_finished`,
`branch_observed`, `recovery_started`, `refill_turn`), and two that are
two-part (`wrapper.auto_close`, `wrapper.strike`). SDK-mapped types (emitted when the port streams
SDK events): `session.created`, `session.idle`, `session.deleted`, `assistant.message`,
`assistant.reasoning`, `tool.call`, `tool.result`, `tool.permission_requested`,
`tool.permission_denied`, `usage.tokens`, `session.error`, `model.call_failure`. Secrets MUST be
scrubbed before a line is written. Ports
MUST copy these literals verbatim from `git_loopy.events`; a drifted literal (e.g. an underscore
where a dot belongs) is a conformance failure.

The last two carry the harness's own account of a failure — its error type, its message, the
service status code where one was reached, and for a call failure the source that failed —
rather than a sentence about it, which is what lets an Orchestrator tell an exhausted quota, a
rate limit, and a rejected credential apart from a session that merely produced nothing (#403).
Mapping them is recording, not reacting: an Orchestrator MUST NOT abort a **Run**, back off, or
withhold an issue on the strength of one. As with every SDK-mapped type, a port that streams no
SDK events declares the literals and emits neither.

Contract-1.21 addition within compatibility schema 1, and an **extension of an existing record**
rather than a new type: `wrapper.pickup.bound` carries the **Routing resolution** its Pickup
reached (§14) as `model`, `effort`, `context_tier`, `routing_source`, `task_type_keys`,
`gate_warnings` and `lifecycle_position`. `model` and `effort` are the family's existing
routed-pair vocabulary — the same two words a Contribution's `summary` already uses — so a
consumer reads a Pickup's pair the way it reads a Lane's. `routing_source` is spelled in full
rather than as `source` because the same payload's `reason` answers "why" in the unrelated Pickup
vocabulary (`order` / `priority` / `pin`), and one record cannot carry two differently-scoped
answers to one word. Every one of the seven is optional-when-present, so a Runner that implements
no routing emits the binding exactly as before and stays conforming; `null` is a *value* and not
an absence. A null model leaves model choice to the backend. A Static or legacy null effort
does not encode whether the model has a dial, so readers retain the historical backend
placeholder without inferring capability. An explicitly null Dynamic effort means
**not configurable** (§14.3). An additive optional `effort_configurable` (contract 2.10)
records whether the harness listing reported an effort dial for the named model. It is
omitted when unobserved. `false` with a present null effort means not configurable for any
Routing source; `true` with a null effort is deliberate omission. Absence of the field is
not a capability observation, so a historical Static null effort keeps its backend
placeholder.
`event_schema_version` does not move: these are additive payload fields, which every
schema-1 consumer already ignores when unknown.

Contract-1.24 addition within compatibility schema 1, and an extension of an existing record for
the same reason: `wrapper.run.start` carries the **Run readback** (§14) as `model`, `effort`,
`context_tier`, `escalation_rung`, `routes`, `unconfigured_task_type_keys`, `routing_suppressed`,
`harness_version`, `roster_cli_version` and `roster_diverged`. `escalation_rung` is an object —
`model`, `effort`, `configured_effort`, `gate_warnings` — or `null` where escalation is not in
force, and each entry of `routes` is that object plus the `key` it was configured under, spelled
exactly as Config spelled it. Two efforts travel on every pair: `effort` is the **gated** value,
what would actually be sent, and `configured_effort` is what Config supplied, because a readback
carrying only the gated one reports the outcome and loses the request an operator can correct.
That gating describes an unselected Route policy. Under either selected policy
(§14.3/§14.4), configured Static routes and explicit escalation are echoed unchanged;
the authenticated harness validates them, not the offline roster.
`roster_diverged` is three-valued — `true`, `false`, or `null` for an unreadable
`harness_version` — and a consumer MUST NOT read `null` as agreement. All ten are
optional-when-present: an Orchestrator that routes nothing emits Run start byte-identically and
stays conforming, and their absence means *this Runner does not route*, never a Config it failed
to report. `event_schema_version` does not move, for the reason it did not move at 1.21: a field
that **appears** breaks no pinned consumer, only one that **changes** does.

Every `wrapper.run.start` MUST carry the exact distribution `release_version`, numeric
`schema_version: 1`, and an
`insight_capabilities` object with at least these boolean keys:

```json
{
  "agent_output": true,
  "structured_agent_events": true,
  "token_usage": true,
  "context_window": true,
  "skill_consultation": true,
  "cost": true,
  "routing": true,
  "subagents": true
}
```

The values above are the Python Orchestrator's current manifest. The shell and PowerShell
Orchestrators declare `agent_output` and no other capability available. Later work may change a
value to `true` only when that Orchestrator emits the signal truthfully. `false` means unavailable.
`true` with no sample yet is still unknown, except that `subagents: true` establishes a live count
of zero for an Agent before its first Subagent starts. Unknown scalar values are JSON `null`; an
observed count of none is `0`, and an observed collection with no members is `[]`.

`routing` is the contract-1.25 addition (#411) and declares whether this Orchestrator reports the
**Routed pair** a unit of work runs on — the **Routing resolution** §14 obliges on a Pickup, and the
**Run readback** on Run start. It is per-distribution rather than run-scoped because a Run that pins
`--model` does not go silent: its Pickups still publish a resolution, sourced
`defaulted_explicit_override`, so two Runs of one binary cannot differ on the answer. A port that
resolves no pair MUST declare it `false` rather than omit it, for the reason a port that reads no
model listing declares `rate_card: false`: an omitted key leaves a **Dashboard** unable to tell
*this Orchestrator never routes* from *no Pickup has resolved a pair yet*, and a Route column that
cannot tell them apart reads as pending forever.

`subagents` declares whether an Orchestrator records the harness's Subagent lifecycle. Python
declares it `true`; shell and PowerShell declare it `false`. A `true` capability makes a newly
opened Agent window's live count `0`; the count rises on each distinct `subagent.started` tool-call
id and falls on its `subagent.completed` or `subagent.failed` record. Run-wide totals count the live
Subagents across Agent windows and appear in the Activity projection's `subagents` field. Lifecycle
records carry `tool_call_id`, `agent_name`, `agent_display_name`, and `model`; `model` is nullable
when the SDK withholds it. Completion may additionally carry `duration_seconds`, `total_tokens`,
and `total_tool_calls`, while failure carries `error` and may carry those totals. Their
self-reported totals are display detail only and MUST NOT be added to Consumption or Cost.
The `initiator` and `parent_tool_call_id` on `usage.tokens` preserve the harness's attribution
handles without changing its billing totals. `subagent.selected` and `subagent.deselected` are
configuration events and MUST NOT be mapped.

### Run-scoped Insight capabilities

The eight keys above are **per-distribution**: they answer "can this Orchestrator observe it at
all?", so they are the same for every Run of one binary and every port MUST declare all eight. A
**run-scoped** capability answers a different question — "did *this* Run obtain it?" — and two Runs
of one binary can differ. Run-scoped keys are declared in the same object, are **accepted from any producer and
required of none**, and are listed under `insight_capabilities.run_scoped` in
`conformance/event-schema.json`.

There is one today, `rate_card` (ADR-0026). An Orchestrator that declares it MUST also carry a
`rate_card` key on `wrapper.run.start`: the **Rate card** it resolved, or `null` when it resolved
none. The card is the harness's own live per-model price listing, obtained from the same
`models.list` call that supplies the roster and the picker's premium column, resolved **once** at Run
start and held fixed for the whole Run, so every row of one **Summary** is denominated identically
even if the server reprices mid-Run. It MUST NOT be loaded from a packaged file — a pinned fixture
cannot be correct under `COPILOT_CLI_PATH` (ADR-0019).

The card is **provenance, not arithmetic**. No figure anywhere in the kit derives from it, so an
absent card never costs a figure and never affects the separate `cost` declaration. Its prices are
denominated in **AI Credits per batch of `batch_size` tokens** — the same unit the harness already
reports as *billed* — and MUST be recorded as published: separate input, output, cache-read and
cache-write prices, the batch size, the prompt-token budget and the nested `long_context` block.
Flattening them to one rate is a conformance failure: the cache prices dominate a real agent loop,
and a card recorded lossily is not a record of what a Run was billed under.

A card that cannot be fetched MUST NOT prevent a Run from starting. The Run warns on exactly the
terms the roster fetch failure already uses, declares the capability `false`, and proceeds.

```json
{
  "insight_capabilities": { "cost": true, "rate_card": true },
  "rate_card": {
    "models": {
      "claude-haiku-4.5": {
        "multiplier": 0.33,
        "discount_percent": null,
        "prices": {
          "batch_size": 1000000,
          "input_price": 0.1,
          "output_price": 0.4,
          "cache_read_price": 0.01,
          "cache_write_price": 0.125,
          "max_prompt_tokens": 128000,
          "long_context": null
        }
      }
    }
  }
}
```

All three Orchestrators declare `rate_card` (#334). The shell and PowerShell Orchestrators subscribe
to no SDK event stream and read no model listing, so they resolve no card on any Run: each declares
the capability `false` and publishes `rate_card: null` beside it. They declare it rather than omit
it because an omitted key leaves a **Dashboard** unable to tell *this Orchestrator cannot report a
rate* from *this Run's prices failed to load*, which is the collapse a separate declaration exists
to end. A port that declares it `false` MUST hold no price data and MUST fetch nothing.

Every `wrapper.run.start` MUST also carry a `parallel_capabilities` object with exactly these
boolean keys:

```json
{
  "parallel_mode": true,
  "rolling_dispatch": true,
  "integration_backlog": true,
  "adaptive_lane_limit": true,
  "contribution_events": true
}
```

`insight_capabilities` says what an Orchestrator can *observe*; `parallel_capabilities` says what it
can *schedule*. The values above are the Python Orchestrator's current manifest; the shell and
PowerShell Orchestrators declare every key `false`. `parallel_mode` is whether the Orchestrator can
fill more than one **Lane** at a time, `rolling_dispatch` whether it refills them continuously
toward the **Lane cap** rather than behind a barrier, `integration_backlog` whether it admits
finished Lane branches to the bounded backlog described below, `adaptive_lane_limit` whether its
**Effective Lane limit** reacts to **Pressure signals**, and `contribution_events` whether it emits
the **Lane contribution** lifecycle stream.

**`contribution_events: true` is an obligation proved by behaviour (contract 2.15, ADR-0065).** A
member that declares it MUST be shown — by faked Parallel **Runs** driven through its production
loop and observed only through the Event logs they write — to emit every type in the Event-schema
fixture's `contribution_identity.lifecycle_types` and `scheduler_scoped_types`, minus waivers. A
waiver names the ticket that owns the missing producer; a waived type that any scenario emits fails
the proof, so each producer ticket deletes its own waiver. A source grep is a mention, not a claim
(ADR-0049), and is never that proof. Each contribution's emitted lifecycle, filtered to non-waived
types, MUST also follow this order:

```
contribution.start
  ( work_finished
      ( end[unchanged_branch | account_failure]
      | [parked] admitted started branch_observed recovery_started{0..3}
          ( published issue.closed [release.advanced] end[published]
          | [push_failed] end[serial_fallback]
          | end[account_failure] ) )
  | end[checkpoint_failed | unchanged_branch | operator_stop | account_failure] )
```

`account_failure` (§19.1, contract 2.40) ends a Lane unpublished wherever an account refusal
stops it: a host failure before `work_finished`, a refused session after it, or a refused
Recovery during Integration.

The order covers lifecycle types only, so stamped assistant, tool, usage, commit and Checkpoint
records interleave freely. Run-exit reclamation may end any open contribution at any point with
`operator_stop` or `unchanged_branch`. `wrapper.issue.closed` is stamped with the landing
contribution's triple; `wrapper.release.advanced` is Run-scoped on the wire and belongs to the open
contribution whose issue it names. The Python Runner declares `true` and is held to it by
`git-loopy/python/tests/test_contribution_events_gate.py`; the shell and PowerShell Orchestrators
declare `false` and owe nothing here.

`parallel_mode: false` is not one `false` among five. Refill, the backlog, adaptation, and the
contribution stream all presuppose Parallel mode, so an Orchestrator that declares `parallel_mode`
unavailable MUST declare every other parallel capability unavailable with it. It MUST additionally
**refuse** a requested Lane cap above 1 at preflight, naming the unsupported capability, the
distribution that cannot honour it, and the setting the operator can change — a refused Run exits
with the preflight-failure code (§10). Accepting the cap and running serially is forbidden: a
silently serial Run is byte-identical to a Parallel Run whose tracker carries no `parallel-safe`
issue, so the operator cannot tell an unimplemented feature from an unlabelled backlog.

**Execution hosts (phase 5, contract 2.2).** The same manifest MUST carry an
`execution_hosts` list alongside its booleans. Its entries come from the closed
family vocabulary of host placements relative to the Orchestrator; they never
name an isolation grade. The list is present even when empty. A non-empty list
implies `parallel_mode: true`, and `parallel_mode: false` requires
`execution_hosts: []`. The Python Orchestrator currently declares `["local"]`;
the shell and PowerShell Orchestrators declare `[]` because they schedule no
**Lane**. A requested host absent from the distribution's list MUST be refused
at preflight with the preflight-failure exit code and a diagnostic naming
`execution_hosts`, the distribution, and the setting an operator can change.
This is a distribution capability refusal, not a Continuation capability path.

An Orchestrator that emits **Lane contributions** MUST announce its selected
**Execution host** on `wrapper.run.start` as an `execution_host` object carrying
`placement`, `isolation_grade`, declared `capacity`, and `starting_lane_limit`.
It MUST stamp the selected placement as `host` on every
`wrapper.contribution.start`, including `local`; the isolation grade is announced
once per Run and MUST NOT be repeated per contribution. Shell and PowerShell emit
neither payload because they emit no contribution lifecycle Event. Consumers MUST
read an absent declaration or stamp in a historical trace as `unknown`, never as
an inferred local placement. These are additive payload fields within Event schema
compatibility 1; no envelope key or Event-type literal is added.

**Sandbox disclosure (contract 2.34, #864, ADR-0093).** A Run MUST emit
`wrapper.sandbox.resolved` exactly once, immediately after `wrapper.run.start`,
before any Iteration or Lane contribution. Its Run-scoped envelope has `iter: null`
and its only payload field is `state`: `local` when the local Run's resolved
Copilot policy requires a Sandbox (including managed requirements), `off` when it
does not, or `remote` for a remote Run's always-on local Copilot Sandbox. A required
but unenforceable Sandbox refuses preflight; it MUST NOT be reported as `off`.
No policy, filesystem grants or credentials belong in this Event.

The start output MUST print one `Sandbox: local`, `Sandbox: off`, or
`Sandbox: remote (always on)` line immediately beside the Isolation grade.
The Dashboard projects `sandbox` as a sibling of `execution_host` in its Header
and displays it alongside that host's grade, never inside the grade.
A Sandbox is **never an Isolation grade**, and neither a Lane's Execution-host
placement nor a host's grade determines the Run's Sandbox state. Integration's
feedback loops remain outside it. A historical trace without the Event leaves
the optional Header field absent (unknown, never inferred as `off`); an unknown
state is displayed as `unknown`.

This adds one Event type in fixture revision 1.10, retaining envelope compatibility
schema 1. Python produces it and both Dashboard view models consume it; dormant
shell/PowerShell Paths keep their Contract support baselines under ADR-0091.
The remote state defines the disclosure seam for a remotely launched Orchestrator;
it does not add a remote provider or infer residence from a Lane host.

**Host yield policy (contract 2.32, #817).** `wrapper.run.start` MUST carry `host_yield`, a
sibling of `host_metering`, naming the **Host yield policy** (§4) the Run actually applied. Its
states are `utility` when the macOS QoS clamp was applied, `none` when the operator opted out
with `GIT_LOOPY_HOST_YIELD=none`, and `unsupported` on a platform that declares no policy. It is
the policy in force, **not** the resolved Config value: a host with no declared policy resolves
its Config to `none` because there is nothing to apply, yet MUST disclose `unsupported`, because
`none` is an operator's opt-out and a host that was never offered the choice has not opted out of
anything. Consumers MUST read an absent `host_yield` in a historical trace as `unknown`, never as
an inferred value — in particular never as `none`, which would report a declined clamp on a Run
that predates the disclosure. This is an additive payload field within Event schema
compatibility 1; no envelope key or Event-type literal is added.

**Run-start issue source (contract 2.11, #642).** `wrapper.run.start` MAY carry
`issue_source`, naming where the Run's **Pool** comes from
(`github` or `prds`). It is optional-when-present, like the other additive fields above. A
consumer that describes the Pool must read it before claiming the `ready-for-agent` label,
because only the `github` source's candidates carry that label. An absent `issue_source` is an
undeclared source, and a consumer MUST NOT infer one. The **Unbound-Run notice** (#642) is such a
consumer.

**Run-end refusals (contract 2.12, #643).** A Rolling Run that ends `all_blocked` or
`all_skipped` from its Pool cache MUST carry `refusals` on `wrapper.run.end`: one
`{"issue": <issue ref>, "reason": <skip reason>}` entry for every surviving candidate
the terminal Membership read classified, in §3.2 selection order. A Blocked
candidate's reason is `blocked_by_open_dependency: <owner/repo#N>, ...`, listing
every proven open blocker exactly as a serial `wrapper.pickup.skipped` does, and
an Awaiting-merge candidate's is `awaiting_pull_request_merge: <owner/repo#N>, ...`,
listing every closing pull request read as open (§3.3.1, contract 2.17). A
candidate refused by a Lane Pickup repeats the reason that Pickup recorded,
using the same reason vocabulary; the Pickup skip itself remains unchanged.
No other ending carries `refusals`, including serial Iterations, `empty_pool`,
`preflight_failed`, Stop and cap endings; a Runner without Rolling dispatch
never emits it. It is a terminal refusal record, **not** a Pool collection or
a Membership read: it MUST NOT add Queue rows or trigger the `gone` sweep
reserved for `wrapper.afk_ready.collected` (ADR-0042).

For an Unbound-Run notice, present `refusals` takes precedence over the latest
collection: its valid issues define the Pool for counting and the
outside-the-Pool blocker rule, and its reasons count as recorded skips. An
absent field leaves the historical notice unchanged. Malformed entries are
ignored without losing the Run's outcome. This additive payload field changes
neither the Event type nor `event_schema_version` (still 1.2).

**A truthful `parallel_mode: true` can still yield a wholly serial Run, and it MUST say so
(contract 1.28).** The rule above is about the *distribution*; an Orchestrator that declares
Parallel mode truthfully may still meet a Run whose **issue source** has no **Parallel-safe**
concept and can therefore never offer **Lane** work at all. Refusing the Lane cap there would be
wrong — the serial fallback works the same issues to the same outcome and strands nothing — but
staying silent reaches the same collapse by the other road, since the Run is again byte-identical
to a serial one under a banner naming a Lane cap. Such a Run MUST emit exactly one Run-scoped
`wrapper.parallel.degraded` carrying `reason`, `lane_cap` and `issue_source`, immediately after the
`wrapper.run.start` it qualifies, and MUST reach the operator's own output with it. `reason` comes
from a closed vocabulary — `source_not_rolling_capable` today — and the record is **not**
`wrapper.parallel.serial_fallback`: that one reports a single **Iteration** a Lane-capable Run
worked because the **Pool** happened to hold no eligible candidate, it is fixed by triage, and it
recurs; this one is a property of the Run, is fixed by nothing inside it, and is stated once.
`parallel_capabilities.parallel_mode` stays `true` throughout: the manifest describes the
distribution, this record describes the Run.

The following additive Insight payload shapes are reserved by schema 1. Existing Phase 1 traces,
including payload-free `wrapper.iteration.end` records, remain valid. When an Orchestrator begins
emitting or enriching one of these records, it MUST use the pinned shape; the downstream
Orchestrator rollout tickets own enabling those producers.

- `wrapper.issue.activated`: `issue`, UTC RFC3339 `activated_at`, and `binding_source`. Once
  produced, one event authoritatively and immutably binds an Iteration to its Active issue.
  A serial Iteration binds at **Pickup** with `serial_pickup` (§3.3); `working_marker`,
  `closure`, `commit`, and `single_member_pool` remain in the vocabulary because a stream
  recorded before contract 1.12 carries them and MUST still replay. Parallel Lane pickup uses
  `lane_pickup`. A later marker or fallback never replaces the first binding. Output and
  Consumption observed before the event remain pending and are attributed
  when the event arrives. A record whose `activated_at` is absent or is not a resolvable instant
  is not a valid activation: it MUST NOT bind, because binding it would republish a
  non-RFC3339 `first_started_at` on every later Iteration end. The Iteration reports no issue
  contribution and the Run continues.
- `wrapper.pickup.bound` and `wrapper.pickup.skipped` (contract 1.13): `issue`, `reason`,
  `position`, and `considered` — which issue, why, where it sat in the order, and how long the
  order was. Both are **Run-scoped**: they carry no `contribution_id` and no `lane_id`, because a
  Lane's contribution identity is minted when its session starts and a Pickup happens before
  that — an Event that demanded the identity triple could never be emitted at the moment it
  describes. `reason` on a binding is one of `order`, `priority`, or `pin` — `pin` exactly when
  §3.2's **live** Pin named the bound candidate (a spent Pin reports `order` or `priority`,
  contract 2.14, #644), which outranks a `priority` label on the same issue;
  on a skip it is the free-text reason the candidate was passed over. `considered` is required rather than derivable:
  *the runner took the oldest* and *the runner took the only one left* are different facts about
  a backlog, and `position: 1` alone cannot tell them apart. Every skip that ended in a binding
  MUST precede that binding, which is the same ordering `wrapper.pool.excluded` already keeps
  against `wrapper.afk_ready.collected`. A stream recorded before contract 1.13 carries neither
  record and MUST still replay: a consumer that requires them to reconstruct a Run is reading a
  guarantee this schema does not make.
- `agent.output`: `text` and `kind`, where the only schema-1 kind is `unclassified`. Once produced,
  native CLI text MUST NOT be relabeled as SDK reasoning, assistant, tool-call, or tool-result
  data.
- `usage.context_window`: `current_tokens`, nullable `token_limit`, nullable
  `effective_target_tokens`, and nullable `effective_ceiling_tokens`.
- `subagent.started`: `tool_call_id`, `agent_name`, `agent_display_name`, and nullable `model`.
- `subagent.completed`: the start fields and optional `duration_seconds`, `total_tokens`, and
  `total_tool_calls`.
- `subagent.failed`: the start fields and `error`, with optional duration and totals.
- `usage.tokens` may carry `initiator` and `parent_tool_call_id`. They preserve attribution
  provenance only; a consumer MUST NOT add lifecycle self-reported Subagent totals to billed
  Consumption.
- An enriched `wrapper.iteration.end`: `outcome`, monotonic `duration_seconds`, normalized
  `summary`, and an `issues` contribution list.

The normalized `summary` requires `model`, `tokens_in`, `tokens_out`, `observed_tokens`,
`tool_count`, `skill_call_count`, sorted-distinct `skills_consulted`, `commits`,
`auto_closures`, `pr_advances`, `strikes`, and nullable `peak_context_window`. From contract 2.22
(ADR-0070) a Runner with an Attempt lifecycle (§6) reports as `strikes` the Strikes of the issue the Iteration
bound, which never reset, or `0` for an Iteration that bound none; a Runner without one reports its
Run-wide consecutive count, which progress resets. A consumer MUST NOT sum such a Runner's
`strikes` across Iterations. Each issue contribution requires `issue`, `status`, UTC RFC3339
`first_started_at`, closure-only `closed_at`,
closure-only `issue_elapsed_seconds`, `active_seconds`, `cumulative_active_seconds`,
`consumption` (`model`, `tokens_in`, `tokens_out`), and nullable `peak_context_window`. Only
authoritative source closure populates closure-only fields.

Cost is the harness's reported billing — optional `credits`, `premium_requests`, `cache_read` and
`cache_write`, added additively (ADR-0026). They are optional rather than required precisely so an
Orchestrator that cannot observe billing omits them rather than fabricating a figure. The
dollar-named `cost_usd` is **retired**: it was git-loopy's own list-price estimate, the price table
is deleted, and it is never repurposed to carry Credits — a consumer must never read Credits out of
a key whose name says dollars. Producers that still emit it remain conformant; consumers ignore it.

The shell and PowerShell Orchestrators emit this normalized payload from their native observable
boundaries. Iteration, Active-issue, and cumulative Active durations come from each Orchestrator's
monotonic clock; agent commits, successful wrapper closures, PR advances, and Strikes remain
observed counts. Model and token Consumption, structured tool and Skill activity, Context fill,
and Cost remain `null` because native Copilot CLI output does not expose those
measurements. The configured model is not a substitute for observed Consumption, and unavailable
counters or collections MUST NOT be reported as `0` or `[]`.

Envelope and nested timestamps MUST be RFC3339 UTC with a trailing `Z`. Durations MUST be
non-negative seconds measured from a monotonic clock; renderers MUST NOT derive them by
subtracting wall-clock timestamps.

### Mid-work Membership visibility (contract 2.37, #429)

The Python Orchestrator MUST service one Run-wide **Membership read** cadence
during active serial Iterations and Parallel work, including when every Lane is
occupied, the Agent is quiet, or no Dashboard is attached. The interval is
`RefreshBackoff.maximum`, not a second setting. A runner-owned cooperative tick
takes the read at its first opportunity at or after that interval; slow servicing
may delay it and MUST NOT produce a catch-up burst.

The read MUST reuse the shallow source's AFK discriminator and selection order,
including candidates without `parallel-safe`, without per-issue enrichment.
It MUST NOT reconcile the dispatch cache, feed Pickup, change FIFO order, demand
or backoff, latch serial demand, consume Lane capacity, or establish authoritative
emptiness. An ordinary scheduler read keeps its existing cache reconciliation
and demand/backoff policy; reusing it for visibility confers no Pickup or
emptiness authority.

A complete successful due read MUST emit **`wrapper.pool.refreshed`** with its
existing `issues` payload and Run-scoped envelope (`iter: null`), even when empty
or unchanged. A suitable existing shallow read and equivalent full-membership
Event SHOULD service the cadence instead of duplicating work. An eligible-only
subset is not equivalent to all AFK-shaped candidates. Reads MUST NOT overlap,
multiply per Lane, or introduce concurrent Event writers.

A failed or incomplete attempt MUST emit no Membership Event, report the existing
refresh diagnostic, and leave active work running. The attempt consumes the
visibility interval; output-callback bursts MUST NOT cause immediate retries.
Ordinary scheduler reads retain their independent demand/backoff policy.

Both Dashboards keep their existing add-only ingestion: a Membership Event may
add ordinary `queued` rows, but never retire, revive or downgrade existing rows.
Only a later authoritative `wrapper.afk_ready.collected` may retire a still-queued
Membership-only row. Empty reads and Event silence are not emptiness claims.
The local-markdown source implements no shallow Rolling source and emits none.

This is a widened Python emission obligation, not a new Event, payload field,
Queue status or capability. Event fixture revision **1.10** and compatibility
schema **1** are unchanged. `event-schema.json`'s `membership_cadence_cases`
select Python with per-case `distributions`; dormant shell and PowerShell
baselines remain frozen under ADR-0091. ADR-0042 is the design record; the approved
#429 brief supersedes its original new-Event/all-Orchestrator obligation.

### Rolling-dispatch contribution lifecycle

**Rolling dispatch** (Parallel mode) has no barrier round, so a Parallel record belongs to a
**Lane contribution** rather than to an **Iteration**
([ADR-0020](adr/0020-rolling-dispatch-with-bounded-green-integration.md)). These additive type
literals are reserved within compatibility schema 1. Contribution lifecycle:
`wrapper.contribution.start`,
`wrapper.contribution.work_finished`, `wrapper.integration.parked`,
`wrapper.integration.admitted`, `wrapper.integration.started`,
`wrapper.integration.branch_observed`, `wrapper.integration.recovery_started`,
`wrapper.integration.published`, `wrapper.integration.push_failed`, and
`wrapper.contribution.end`. Scheduler-scoped:
`wrapper.pool.refreshed`, `wrapper.concurrency.changed`, `wrapper.serial.requested`,
`wrapper.rolling.refill_turn`, `wrapper.parallel.serial_fallback`, and `wrapper.parallel.degraded`.

**Retired `wrapper.pipeline.quiescent` (contract 2.14, ADR-0065).** Every phase it named is
already announced by `wrapper.serial.requested`, `wrapper.stop.requested`, the serial Iteration's
`wrapper.iteration.start` or `wrapper.rolling.refill_turn`, and nothing read it. No Orchestrator
declares or emits it; `event_schema_version` stays 1.2 (ADR-0046 precedent).

- **Identity, not Lane.** Every contribution-scoped record MUST carry `contribution_id`, `issue`,
  and `lane_id`, and its envelope `iter` MUST be `null`. `lane_id` is the reusable **Lane** the
  contribution *started* in and never changes, because a Lane is refillable the moment its
  contribution is admitted to **Integration** — a record identifying only its Lane becomes
  unattributable as soon as the next contribution starts there. Consumers MUST NOT rely on a
  mutable Lane→issue lookup.
- **Stamped existing records.** A Lane's ordinary records — `assistant.*`, `tool.*`,
  `usage.tokens`, `usage.context_window`, `subagent.started`, `subagent.completed`,
  `subagent.failed`, `agent.output`, `wrapper.commit.recorded`, `wrapper.checkpoint.recorded`,
  `wrapper.push.recorded`, `wrapper.auto_close` — carry the same triple when they belong to a
  contribution. The same literals remain valid, unstamped, for serial Iterations.
- **Durable before closure (contract 2.23, #418).** After a green local base advancement
  and any Release-line commit, Integration MUST push current base to its configured
  upstream before tracker closure or `wrapper.integration.published`. Upstream presence
  MUST be read from configuration, never inferred from push-error text. No upstream
  means local is the whole publication and requires no push or warning. An acknowledged
  push emits the existing `wrapper.push.recorded` with contribution identity. A failed
  or rejected push, unreadable upstream configuration, or denied push Lease fence
  preserves the verified commits on local base and the Lane branch, leaves the issue
  open, warns with the issue and reason, and emits `wrapper.integration.push_failed`
  with the identity triple and `message`. That contribution finalizes unpublished;
  neither publication nor closure is attested. The push MUST have its own immediate
  Lease fence. This failure is terminal even when Recovery produced the green stage:
  once base advances, the Orchestrator MUST NOT start another Recovery Agent for that
  stage, repeat its Release-line advance, or post a recovery-exhaustion breadcrumb.
  No retry loop or rollback is required; later publication or serial
  auto-push may carry the work. Serial Checkpoint pushes remain best-effort and
  non-fatal (ADR-0004). Python produces the failure event; shell and PowerShell
  declare and serialize it but waive native Lane publication as out of scope under
  their `parallel_mode: false` capability; Rust accepts the additive record through
  its consumer seam. The Event fixture revision is 1.5, separate from contract 2.23;
  compatibility schema remains 1 and historical streams keep their interpretation.
- **Scope separation.** A Lane contribution MUST NOT emit `wrapper.iteration.start` or
  `wrapper.iteration.end`; a serial Iteration keeps both and its positive `iter`.
- **`wrapper.contribution.end` is the finalized Parallel row and the Strike transition.** Its
  `reason` MUST at least distinguish `published`, `unchanged_branch`, `checkpoint_failed`, and
  `serial_fallback`; only `published` is Parallel progress. A publication whose runner-driven
  closure has not yet verified is *not* a contribution end. Lane-work and recovery Consumption and
  commits appear exactly once, in the originating contribution, and runner **Checkpoint** commits
  stay out of the commit total.
- **`wrapper.contribution.work_finished` is the Lane-work boundary (contract 2.16, ADR-0065).** An
  Orchestrator that declares `contribution_events: true` MUST emit it exactly once for every
  contribution whose session returned a captured outcome, whatever its disposition, and before the
  record of that disposition. It MUST be followed by exactly one of `wrapper.integration.admitted`,
  `wrapper.integration.parked`, or a `wrapper.contribution.end` with `unchanged_branch`. A host
  failure — a Checkpoint failure among them — a **Stop** before the session, and Run-exit
  reclamation never reach that boundary and MUST NOT emit it; they emit only
  `wrapper.contribution.end`. So an `unchanged_branch` end with no `work_finished` before it is a
  host failure, not a session that produced nothing. A consumer timing a Parallel issue's Active
  time MUST stop it here, so Active time is the contribution's Lane work and never its
  **Integration** or **Recovery**; its later stamped records still attribute to the issue. This
  first producer of ADR-0065's reserved types moves `event_schema_version` to 1.3: a 1.2 consumer
  that times a contribution from start to end reads a different number than the stream means.
- **Unknown stays unknown.** `wrapper.concurrency.changed` reports the immutable configured Lane
  cap and the current effective limit, and reports a signal the Run cannot observe as `null` —
  never an estimate and never `0`. It is emitted for an authoritative transition, not per
  observation.
- **Legacy traces.** Historical **Wave** logs carry `lane_issue` and no contribution identity.
  They remain readable and MUST NOT be reinterpreted as contributions.
- **The backlog is bounded, and the bound is the whole point (contract 2.18).** **Integration** is one serialized
  stage, and the **Integration backlog** it consumes has a high-water mark of exactly **two** — one
  contribution integrating plus one waiter. A third finisher emits
  `wrapper.integration.parked` when the backlog is full, keeps its **Lane** occupied, and waits.
  Direct admission emits `wrapper.integration.admitted` immediately after
  `wrapper.contribution.work_finished` and before that contribution's Integration begins. A parked
  contribution is admitted later, from the FIFO, and that `wrapper.integration.admitted` follows
  the freeing contribution's `wrapper.contribution.end` and precedes the admitted contribution's
  own Integration. A contribution is admitted once: directly, or after parking, never both.
  Admission is FIFO by finish order, broken by ascending issue number. That admission — not
  publication — is what frees the Lane for refill, which is why a record identifies its
  contribution and not its Lane. When a contribution takes Integration's serialization it emits
  `wrapper.integration.started` once (contract 2.19), and immediately afterwards
  `wrapper.integration.branch_observed`, before the private stage is cut — including when that
  stage cannot be cut. Recovery reuses the stage and does not emit either again. The observation
  is the number of this Run's green publications onto base since the contribution's Lane branch
  was cut, or `null` when the Run cannot observe the cut. The publication that this contribution
  itself then lands is not part of its own observation. A full backlog is
  **Integration backpressure**: **Rolling dispatch** stops *starting* new Lane work while it holds,
  and resumes the moment a slot frees. It is a refill bound, never a pause — Lanes already running
  finish normally and nothing is cancelled. This is what makes the **Lane cap** a ceiling rather
  than a utilization promise, so a Run that never reaches its cap is not thereby faulty.
- **Integration is gated privately and recovery is bounded.** Each contribution is merged into its
  own private **Integration stage** against the latest published green base and re-runs the feedback
  loops *there*, so a red or conflicting result is never observable on the base branch and there is
  nothing to undo. `wrapper.integration.branch_observed` reports how many publications landed since
  that branch was cut, or `null` when the Run cannot observe it. A conflicting or failing
  contribution gets bounded runner-driven recovery in the same stage: each attempt emits
  `wrapper.integration.recovery_started` once, before that attempt's Agent session, with its
  `attempt` (from 1) and the immutable `max_attempts` (K = 3) (contract 2.20). Attempts MUST NOT
  exceed three. From contract 2.36, a gate timeout is inconclusive rather than red:
  the next attempt MUST re-run the gate without starting an Agent or emitting
  `recovery_started`. That gate-only re-run consumes one of the same three slots
  after the initial merge/gate. A later red result starts Recovery within the remaining
  bound, with a brief describing that red result, never the earlier timeout as red.
  Only a merge conflict or a gate that ran and failed starts a Recovery Agent; a
  gate that cannot run at all hands off without an additional Agent.
  `attempt` is the shared ordinal, so Recovery records can have gaps;
  `summary.recovery_attempts` still counts actual Agent sessions, not gate-only re-runs.
  Exhaustion emits `wrapper.contribution.end` with `reason` `serial_fallback`.
  If its final gate timed out, that end MUST also carry `gate_timeout` with `name`
  (the row label) and `timeout_seconds` (the exceeded bound). This is distinct from
  the Lane's Agent-session `ending` and MUST NOT charge a Strike. The Run log reports
  that handoff, row and timeout in one line, and the preserved Lane branch's breadcrumb
  names the timeout rather than blaming the change.
  [`integration-gate.json`](../git-loopy/conformance/integration-gate.json) pins the
  four result sequences through Python's Integration seam. Shell and PowerShell
  schedule no Lanes and remain at their dormant Contract support baseline (ADR-0091);
  the TUI helper makes no Recovery decision. Existing Event fixture pins remain
  unchanged: `gate_timeout` is an additive field and historical streams retain their
  meaning. Recovery Consumption and commits are
  counted once, in the originating contribution. Persistent failure ends the contribution unpublished rather than
  publishing something the loops did not pass.
- **The refill turn a serial Iteration earns is reported when it is spent (contract 2.21).**
  After a serial Iteration, Rolling dispatch grants exactly one refill turn. The Orchestrator
  MUST emit `wrapper.rolling.refill_turn` exactly once when that turn is spent, including a
  turn that reserves nothing. It carries `reservations` (zero allowed) and `effective_lane_limit`,
  the limit that bounded the decision — not a new authoritative transition;
  `wrapper.concurrency.changed` owns those. A turn that is granted and never spent emits nothing:
  the Run ends first, or a Pin whose read failed keeps serial ownership rather than spending the
  turn. A normal reserve is not that turn and emits nothing. Without the record an operator
  cannot tell a turn that reserved nothing from a turn that never happened.
- **A Run that requested Parallel mode says so.** An Orchestrator that implements Parallel mode
  SHOULD carry `parallel_mode`, `lane_cap`, and `effective_lane_limit` on `wrapper.run.start`, and
  MUST emit `wrapper.parallel.serial_fallback` once per serial **Iteration** it works because it
  found no eligible **Parallel-safe** candidate — with the eligible count and a `reason` from the
  closed vocabulary `no_parallel_safe_candidates`, `all_parallel_safe_worked`,
  `parallel_safe_unavailable`. Eligibility is a human assertion the runner never infers, so the
  reason MUST reach the operator's own output and not only the Event stream; otherwise a Run whose
  tracker carries no `parallel-safe` issue is byte-identical to a serial Run and reads as a broken
  flag. A serial turn granted while eligible Lane work remains is interleaving, not a fallback, and
  emits nothing. A Run that did not request Parallel mode emits none of these. A Run that
  requested Parallel mode and could never fill a **Lane** at all additionally emits
  `wrapper.parallel.degraded` exactly once — see the `parallel_capabilities` rules above, which is
  where refusing and degrading are told apart.

The `contribution_identity` and `payload_contracts` sections of
[`event-schema.json`](../git-loopy/conformance/event-schema.json) pin this vocabulary, its
`rolling_stream_cases` pin whole ordered streams — Lane refill after admission, parking against a
full backlog, bounded recovery, the serial latch, and a Parallel Run that never engaged — and the
serialization cases pin the wire form. A distribution named on a stream's `distributions` list is
obliged by that stream according to its role: a producer MUST drive the stream through its own
production serializer and match the pinned lines; a consumer MUST fold the stream without
diagnostics. The three Orchestrator suites carry their unchanged producer obligation, including
when an Orchestrator cannot *produce* a rolling record and must still read and write the same
bytes. The Dashboard core carries the consumer obligation and emits no Event. Its
`parallel_capabilities` section pins each Orchestrator's manifest. As with the other reserved
Insight shapes above, producing these records is capability-dependent and the rolling-dispatch
Orchestrator tickets own enabling the producers; the Event-schema fixture revision advances with
the first Orchestrator that emits them, since that revision is what a distribution's capability
manifest advertises.
[`docs/parallel-mode.md`](parallel-mode.md) is the operator-facing companion to this section.

### Calibration records (contract 1.16, Python-only)

A **Calibration** buys **Trials**, and a Trial contains an agent session that anywhere else in
git-loopy would be an **Iteration**. It deliberately is not one
([ADR-0027](adr/0027-routing-is-calibrated-by-measurement.md)). Iterations are attributed to a
**Run** and charge their issue's **Strikes**, and an issue that spends them is skipped for the rest
of the Run (§6). A Trial belongs to a Calibration; an Iteration belongs to a Run.

These additive type literals are reserved within compatibility schema 1: `calibration.trial.start`
and `calibration.trial.end`. Like the **measured tier** they serve they are **Python-only**
(§14.1); the shell and PowerShell Orchestrators declare the literals so the vocabulary stays whole
and never emit them.

- **No Run, and the record says so.** Every Calibration record — the lifecycle pair *and* the
  ordinary records a Trial's session writes (`assistant.*`, `tool.*`, `usage.tokens`,
  `usage.context_window`, `subagent.started`, `subagent.completed`, `subagent.failed`,
  `agent.output`) — MUST carry `run_id: null`, a null `iter`, and the identity pair
  `calibration_id` / `trial_id`. `run_id: null` is what keeps a Trial's
  **Consumption** out of a Run's Cost totals and stops a consumer rendering a phantom Run.
- **`trial_id` is per Trial, not per Proving task.** A Calibration legitimately runs the same
  **Proving task** at several rungs, which the task pin alone could not separate.
- **Scope separation.** A Calibration MUST NOT emit `wrapper.run.start`, `wrapper.run.end`,
  `wrapper.iteration.start`, `wrapper.iteration.end` or `wrapper.strike`. It produces no Run
  summary row, no **Queue** entry and no Iteration number, and it never ends or aborts a Run.
- **An interrupted Trial leaves a `start` with no `end`.** It produced no measurement, and a
  synthesised result would put a Trial the search never scored into the record.
- **Consumers tolerate a Calibration-only stream.** A **Dashboard** or replay reader MUST handle
  a stream carrying no Run lifecycle records at all, and MUST NOT adopt a Calibration record's
  identity as a Run's.

### Renderer-neutral Dashboard seam

#### Issue Endings (contract 2.26, ADR-0075)

The Python Runner MUST carry an observed **Ending** as the optional additive
`ending` field on each issue's `wrapper.iteration.end` `issues[]` entry, and on
`wrapper.contribution.end` itself for that Lane's issue. The normalized Lane
`issues[]` row repeats the same fact. Values are `no_progress`, `timeout`, `crash`,
`no_more_tasks`, and `content_filtered`. No Iteration-wide Ending or new Event
type is introduced. An absent Ending MUST stay absent, never default to
`no_progress`. A session that advanced or closed its issue reports no Ending
except `timeout` or `crash`: progress does not hide a lost session.

The **Queue** MUST read that issue-outcome record, never `wrapper.strike`, to
explain its unchanged **Status** inline, without another column. For example,
`no-progress · timed out` distinguishes a lost session from an ordinary stall.
An `advanced` row conveys observed commits or PR advances from existing records;
unknown progress detail MUST NOT be invented. A retry clears its previous
Ending when it starts and cannot borrow another issue's Ending. Strike accounting,
Attempt lifecycle, and the Header remain unchanged.

Event fixture revision **1.7** and Dashboard fixture revision **1.18** pin this
additive extension independently of compatibility schema **1**. Native
session-emission cases are staged in `status-endings.json`, with shell and
PowerShell `waived_owed` by #732; their existing serializer and rollup claims
are unchanged. Both consumers replay the shared Dashboard cases with full-object
equality. Python's retained pure replay projection is the semantic oracle; the
live terminal Dashboard is the external Rust helper since #459, not a second
Python widget implementation.

#### Per-attempt account and inline Skip (contract 2.27, ADR-0075)

The drill-in MUST retain every completed attempt, oldest first, with that
attempt's own **Routed pair**, optional **Ending**, and observed commits or PR
advances. These facts come from the replay log alone: the issue-outcome records
and existing attributed progress records. An absent Ending stays absent, including
for ordinary advancement and members that cannot observe an Ending. A current
attempt remains in progress in the detail Header and Activity; it MUST NOT acquire
a completed breakdown row before its issue-outcome record arrives.

A named issue's `wrapper.strike` with `outcome: skip` latches an optional
`skipped: true` on that issue's Queue row. The marker MUST render inline in the
Status cell beside the Ending from the issue-outcome record, never an Ending
borrowed from the Strike. Neither an unnamed legacy Strike nor `outcome: warn`
marks a row Skipped. No column or Run-wide list is added. The Header continues
to show the Strikes of the issue at stake against N, exactly as ADR-0070 defines.

Dashboard fixture revision **1.20** pins the account, an open retry, and the
Skipped marker with full-object replay equality in Rust and Python. Event
schema **1.7** and compatibility schema **1** are unchanged: no wire record
or producer behaviour changes.

The language-neutral
[`dashboard-insights.json`](../git-loopy/conformance/dashboard-insights.json) fixture is the
semantic boundary between Orchestrators and live-interface implementations. It supplies normalized
Event prefixes plus injected render time, display-zone input (a fixed UTC offset in these
deterministic fixtures), and configured Run facts, then pins the
expected toolkit-neutral Dashboard and per-issue drill-in model.

The Dashboard inventory is `Header -> Queue -> Activity -> Summary`. The per-issue drill-in is
`detail header -> Iteration breakdown -> Log`. Queue columns are ordered `Issue | Status | Started
| Active | Closed | Iters | Route | Tokens in | Tokens out | Credits | Premium`.
Iteration-breakdown columns are ordered `Contribution | Outcome | Duration | Status | Active |
Route | Tokens in | Tokens out | Cache read | Cache write | Credits | Premium | Peak Context fill`,
where `Outcome` and `Duration` are the owning Iteration's own disposition and monotonic duration
while `Status` and `Active` remain scoped to the issue within that contribution. `Route` is the
**Routing resolution** the issue's Pickup reached — model, effort and source — and it is the one
column whose two tables answer different questions: the Queue row carries the newest resolution
the issue has (what it costs now), while a contribution row carries the one resolved while that
contribution was open and `null` where none was, so an escalated issue reads as a change between
rows and no pair is ever back-dated onto a contribution that did not run on it. `Cache read` and
`Cache write` are components
of `Tokens in` rather than figures beside it, so no total sums them in; they are drill-in detail
and reach no Queue or Summary column. Context
fill is current-Iteration scoped; Queue accounting and the Log aggregate one issue across
contributions; each Summary row is one Iteration or Lane contribution; and the Iteration breakdown
is the same ordered contribution set counted by `Iters`.

An unavailable value projects to an em dash, while observed none remains `0` or `[]`. A
capability an Orchestrator declares unavailable at Run start arrives as a `null` normalized
measurement, and renderers MUST project it as unknown rather than as an observed `0`, `[]`, or a
substituted configured value — including a contribution whose whole `consumption` record is
unavailable. Renderers localize UTC timestamps from the supplied display-zone rules at each
timestamp's own instant, preserving historical and daylight-saving offsets and monotonic durations.
The presentation boundary resolves the **Viewing machine**'s **Display zone**, not the Run's
Execution host: `TZ` takes precedence when supplied, otherwise the platform's native zone
configuration applies, including Windows historical timezone rules. The pure Dashboard core
receives those rules and MUST NOT read the environment or host clock.

Every human-facing timestamp follows that same rule, including routing preparation, expiry,
reuse, and evidence provenance in projected fields and Log text. Detailed provenance retains its
date and numeric UTC offset; compact clocks keep their existing format. Stored Events, replay
records, machine-readable Run evidence, durations, ordering, and artifact identities remain
canonical and unchanged. A display projection may carry localized timestamps without rewriting
its underlying evidence.

Normal launch and Attach MUST preserve the viewer's timezone environment (`TZ` and `TZDIR`)
and MUST NOT inject a sampled fixed offset. An explicit fixed-offset override, including zero,
remains authoritative for an operator or deterministic fixture. If zone resolution fails, the
interface remains usable but MUST diagnose the failure and label its UTC fallback; UTC MUST NOT
silently masquerade as local time. These presentation rules add no timezone-bearing Event field.

This rule binds every renderer surface for a Run, not just the live band: the
per-Iteration frozen artifact and the run-end totals artifact project the same unknowns, and a
cumulative total is unknown only when every completed Iteration in it declared that measurement
unavailable.
Glyphs, colors, widths, responsive truncation, keybindings, and toolkit widget structure are not
contractual. Future renderer issue #143 MUST consume this seam rather than redefine its inventory
or semantic meaning.

#### Per-Orchestrator obligations at this seam

The fixture's `semantic_contract` is the single declaration of what a Dashboard *is*. Its
`projection_fields` inventory names every field of every band, its `queue_columns` and
`iteration_breakdown_columns` carry a `fields` mapping from each rendered column onto that
inventory, and `binding_sources` groups the activation vocabulary into `marker`, `serial`,
`retroactive`, and `lane`. A renderer or Orchestrator MUST NOT keep a second copy of any of these
lists.

Every Orchestrator MUST:

- Emit `wrapper.issue.activated` with a `binding_source` drawn from the declared vocabulary. A
  `retroactive` source (`closure`, `commit`, `single_member_pool`) means the Iteration was already
  running when the evidence appeared, so the issue's Active stint opens at the *Iteration* start and
  the pre-marker output belongs to that issue. **Every other source opens the stint at the binding
  itself**, and an implementation MUST decide that by testing membership of the closed `retroactive`
  group rather than by naming the prospective ones — the complement is open, so a source added later
  is prospective by default, which is what a **Pickup** and a marker both are. A `lane_pickup`
  binding never becomes the single serial Active issue.
- Treat the first authoritative binding in an Iteration as final. A later `wrapper.issue.activated`
  naming a different issue is ignored, not a rebinding.
- Declare each Insight capability once at Run start and stay consistent with it: a capability
  declared unavailable MUST arrive as `null` in every normalized measurement it feeds, and a
  capability declared available MUST NOT use `null` to mean an observed zero or an observed empty
  collection.
- Derive `duration_seconds` and every `*_active_seconds` field from the monotonic clock, so a
  wall-clock adjustment moves the rendered timestamps without moving any duration.
- Report `first_started_at`, `closed_at`, and `activated_at` as RFC3339 UTC with a trailing `Z`;
  localization to the display zone is the renderer's job, not the producer's.

The native ports carry one additional obligation. A Dashboard case whose Run start declares the
native capability manifest MUST carry a `producer_rollups` entry for *every* `wrapper.iteration.end`
in the case, naming both native distributions and the producer facts behind that Event. The shell
and PowerShell Event-schema suites rebuild those payloads through their real Iteration-rollup seams
and compare them against the Event the Python reducer consumes, so a native trace in this fixture is
one both native rollup seams actually produce rather than a hand-written approximation. Shell rollup
arithmetic is integral, so a native case MUST NOT pin a fractional `duration_seconds`.

The probe's depth is the rollup seam, not the whole Run loop: it proves the payload is *producible*,
not that today's native Run loop reaches every input it accepts. The shell and PowerShell Run loops
currently pass a constant zero for PR advances and only an empty or `aborted` terminal outcome, so a
native `pr_advances` or `gone` Iteration is seam-reachable but not yet loop-reachable there.

The boundary with #143 is deliberate and narrow: this seam fixes inventory, ordering, scope,
nullability, placeholder meaning, and localization. It fixes nothing about renderer lifecycle,
process model, threading, redraw scheduling, input handling, or widget toolkit — no Rust or TUI
lifecycle belongs here.

## 13. Conformance (phase 1, MUST)

Each Orchestrator MUST pass the language-neutral fixtures in the
[Conformance suite](../git-loopy/conformance/README.md) (`git-loopy/conformance/`):

- **Discriminator** — bodies that do / don't carry both required headings (§3).
- **Selection order** — the total order over eligible issues: `priority` rank, `created_at`
  ascending, issue number as the tie-break that makes it total, plus the timestamp defects an
  undated issue is reported with (§3.2).
- **Close-keyword regex** — a corpus of matching and non-matching commit messages, the pool
  whitelist, issues-only, and first-encounter dedup (§5).
- **Progress / Strike accounting** — scenarios mapping (agent commits, closures, checkpoints,
  PR advances) → progressed? / strike? (§6).
- **Checkpoint message** — the runner-authored subject/body/trailer per Active issue, its
  close-keyword freedom, and its detectability (§7).
- **Exit-code table** — the input → exit-code matrix of §10.
- **Task-type taxonomy** — the closed set of permitted `task-type:` keys, and the refusal an
  unknown key meets: never a warn-and-default, and the refusal names the value and the permitted
  keys (§14).
- **Measured routing precedence** — the measured tier beside both Config scopes and an explicit
  override, and which measured statuses supply a **Routed pair** (§14.1).
- **Event schema** — exact type literals and envelope-first, sorted-payload JSON serialization
  (§12).
- **Dashboard Insights** — normalized Event prefixes and expected renderer-neutral Dashboard and
  drill-in projections, including inventory, Queue order, scopes, placeholders, and localization
  (§12).
- **Skill policy** — base-scope selection, explicit empty policy, environment replacement, Run
  overlays, disable-wins, legacy subtraction, Minimal fallback, the four validation failures, and
  the redacted resolved-policy projection (§17).
- **Agent profiles and session isolation** — harness memory disabled at session creation and
  cross-session history refused and recorded for Agents and Subagents (§18).

The suite is the generalized successor to the cross-runner parity test ADR-0002 deleted. A
conformance fixture change is the canonical way to evolve the contract.

### 13.1 Every fixture is claimed or waived (contract 2.0, MUST)

Every fixture in `git-loopy/conformance/` MUST be **accounted for** by every member of the
**Runner family** — the Python reference Orchestrator, the shell and PowerShell Orchestrators, and
the Rust **Dashboard** core. Each (fixture, member) pair carries exactly one verdict:

- **Claimed** — the member's own suite reads that fixture's bytes as it runs, takes an assertion's
  expected value out of them, and compares it against what the member's *production* seam returns.
  The test is falsifiable: mutate an expected field one of that member's asserted cases reads, and
  that member's suite goes red. A filename in a README, a doc comment, or production code no test
  drives is a *mention*, and a mention claims nothing.
- **Waived, out of scope** — this contract or an accepted ADR puts the fixture's decision outside
  the member's role (a packaging fixture for an Orchestrator that ships no packaging channel). A
  reason, and nothing else.
- **Waived, owed** — the member should exercise the fixture and does not. A reason **and** a
  tracking issue, so the gap is visible as debt. "Nobody has got to it" is always this kind, never
  out of scope, and where this contract is silent the entry is owed until a decision says
  otherwise.

Silence is not a fourth verdict. An unaccounted fixture is a **conformance failure**, not an
absence: the suite's green means "every member was asked and agreed", and a fixture one member
reads and three ignore produces that same green from a question only one member was asked.

The verdicts live in one register, `git-loopy/conformance/fixture-claims.json`, which is itself
Conformance data rather than a fixture and so carries no entry of its own. The **Python suite alone**
reads it — the Integration gate covers the family, and four implementations of one static
completeness check is four ways for the family to disagree about the file that records the family's
agreement. The other three members MUST NOT be required to read it. **No tree is green that
contains a fixture without a verdict for every member.** Verdicts should therefore land in the same
change as the fixture; what is gated is the merged result, not the shape of the change. See
[ADR-0049](adr/0049-every-conformance-fixture-is-claimed-or-waived-by-every-member.md).

## 14. Per-issue model routing (phase 3, MUST)

Wherever an Orchestrator binds an Iteration to a **single Active issue at pickup** it MUST
resolve the model and reasoning effort **from that issue's labels**, not from the frozen
run-wide default:

- **Read, never infer.** Read the routing key off the issue's `task-type:<key>` labels; the
  `task-type:` prefix is the contract. The Orchestrator MUST NOT infer the type from the title,
  body, or any other heuristic, and MUST ignore non-`task-type:` labels.
- **Resolve to one record.** Resolve the labels to a single **Routing resolution**: the gated
  model, reasoning effort and run-level context tier; the raw `task-type` keys exactly as read;
  every gate warning; a **Routing source**; and the attempt's lifecycle position. The source
  vocabulary is closed to `routed`, `defaulted_no_task_type_label`,
  `defaulted_unknown_task_type_key`, `defaulted_conflicting_task_type_keys`,
  `defaulted_explicit_override` and `escalated` — the set `routing-resolution.json` states as
  `routing_sources`. Source and lifecycle position are **separate axes**: an escalated retry has
  source `escalated`, while a same-pair crash retry keeps the source it resolved with and moves
  only its lifecycle position.
- **Select the pair.** Resolve the labels to a single `(model, effort)` via the shared
  `[routing]` config, honouring the family precedence spine (§11): `[routing]` is a
  **config-file-only** tier that replaces the *single global default* with a per-issue-type
  default — never a flag/env tier — and any explicit `--model` / `--reasoning-effort` (flag or
  env) suppresses routing run-wide (source `defaulted_explicit_override`). The taxonomy is closed
  to `planning`, `review`, `implementation`, `test`, `docs`, `chore`, and `bugfix` — the set
  `routing-resolution.json` states as `task_type_taxonomy`, matched exactly (a recased key is
  unknown): an unknown `task-type:` key is refused, naming the value and the permitted keys.
  Suppressing routing run-wide does **not** excuse the refusal — an unknown key is refused before
  the routing map is consulted. Selection among valid labels is fixed, and a key the table
  **omits** resolves to the global default *as a value* rather than short-circuiting the
  comparison: no label is `defaulted_no_task_type_label`; keys whose resolved values agree use
  that pair — `routed` when the table configures every one of them, `defaulted_unknown_task_type_key`
  when it omits any; ≥2 keys resolving to different pairs fall back to the global default under
  `defaulted_conflicting_task_type_keys`. Only that last case warns, because it is the only one
  where the operator's own labelling is ambiguous. The keys are carried on the record
  **unnormalised**, exactly as the tracker spelled them, so a readback shows what arrived rather
  than what was inferred.
- **Gate and fall back.** Pass the resolved effort through the shared effort gate against the
  model roster and apply the fallback (an effort the model does not accept drops to "let the
  backend pick"; an unknown model passes through). Then gate the run-level **context tier**
  against the resolved model, downgrading a tier the model does not offer to `default`
  ([ADR-0017](adr/0017-context-tier-and-live-context-gauge.md)). Routed, default **and**
  escalated settings are gated identically, and every gate signal is kept **on the record**
  instead of being discarded. A **reasoning-incapable** model — one whose roster entry is the
  empty set — is therefore **unroutable**: an Orchestrator MUST NOT ship a recommended pair
  naming one, because an effort supplied to such a model *hard-rejects session creation* rather
  than downgrading, and a pair the gate can only rescue is a pair that fails wherever the gate is
  not in the path.
- **Pass to the single invocation.** Feed the gated `(model, effort)` to that Iteration's one
  `--model` agent invocation (§4), reusing the same pair for the Lane's integration /
  auto-resolution session, so the Lane runs entirely on the resolved pair. A serial Iteration
  feeds its own single session the same way; a pair is never resolved and then dropped.
- **Resolve once.** Resolve **once** per issue at pickup; the Orchestrator MUST NOT switch model
  or effort mid-session.
- **Escalate a stall once (contract 1.22).** An Orchestrator that routes MUST retry an issue whose
  session ended in **silent no-progress** at a single configured **escalation rung**, resolved at
  that issue's *next* pickup and reported with source `escalated`. The rung is one `(model,
  effort)` pair, a **config-file-only** tier like `[routing]` itself, on by default; an explicit
  `--model` / `--reasoning-effort` (flag or env) suppresses escalation exactly as it suppresses
  routing, because a deliberate pin means what it says. Four properties are load-bearing and MUST
  hold: escalation is triggered by **silent no-progress alone** (a timeout answered with a slower,
  higher-reasoning pair near-guarantees a second timeout; a crash is evidence about the harness;
  an explicit no-more-tasks is the Agent stating there is nothing to do); it is **once** — one
  rung, never a ladder — and **sticky** for the rest of the Run, so the issue never falls back to
  the pair that already stalled on it; it is a **no-op** where the routed pair already equals the
  rung, and MUST then keep the source it routed with rather than claim a change that did not
  happen; and it MUST charge no **Strike** of its own, because the stall that bought the rung
  already charged its issue one and trying harder must not cost a second (§6). It is a property of the *issue*, not of the mode that stalled it: an
  Orchestrator with more than one pickup seam MUST feed and read one ledger from all of them.
  A mid-session switch is still forbidden — escalation is a **second pickup**, which is why it is
  stated here and not in the bullet above.
- **Give an issue a bounded number of attempts (contract 1.26, 2.22).** An Orchestrator MUST hold
  one monotonic per-issue, per-**Run** **Attempt lifecycle** — `fresh` → `retrying` → `skipped`,
  the states [`attempt-lifecycle.json`](../git-loopy/conformance/attempt-lifecycle.json)
  declares — as the projection of that issue's **Strikes** (§6): `fresh` at none, `retrying` at
  fewer than N (`GIT_LOOPY_MAX_NMT_STRIKES`), and `skipped` at N. From contract 2.22 every one of
  the five **Session outcomes** charges one Strike and so moves the issue one step, as that
  fixture's table states (ADR-0070), unless, in the Python Runner, a terminal account refusal
  ended the session, which moves nothing (§19.1, contract 2.40); before it, a timeout, an explicit no-more-tasks and a
  content-filtered turn moved it straight to `skipped`. An Iteration that advanced its issue
  without timing out or crashing reached no ending and MUST move it neither forward nor back.
  The lifecycle MUST NOT regress — including on an advancing Iteration between two failures, because an issue
  that landed something once under a Run that cannot finish it is the ordinary shape of a Run
  grinding rather than evidence the Run recovered.
  It is **per Run and in memory**: an Orchestrator MUST NOT write it to the tracker, because a
  demotion there would outlive the Run that made it and would put the runner inside the triage
  state machine it is only ever a consumer of (§2).
  Skipping is a **pickup filter, never a Pool filter**: the Pool MUST stay whole — the Pool-wide
  closure whitelist (§5), the collection Event (§12) and the emptiness test (§6) are all computed
  over every eligible issue — and only the candidate list narrows. Where a pickup seam declines a
  candidate it had already chosen, that decline MUST leave a `wrapper.pickup.skipped` record (§12)
  rather than the candidate vanishing from consideration. Where a seam's only decline returns the
  candidate to the very list it was chosen from — a released reservation, which is re-offered on
  the next turn — the lifecycle MUST instead narrow that list, because a decline re-taken every
  turn would emit one skip record per turn forever; the record the Run owes is the one the seam
  that defeated the issue already left. Like the rung above, it is a property of the *issue*: an
  Orchestrator with more than one pickup seam MUST feed and read one lifecycle from all of them,
  and every one of those seams MUST honour it. It MUST NOT be carried by repurposing a mode-local
  scheduling guard — a concurrency or re-work guard is a different question with a different
  lifetime, and a lifecycle defeat written into one is indistinguishable from a collision
  afterwards. The lifecycle is what a resolution's **lifecycle position** reports (`fresh` is
  `fresh`; everything past it is `retrying`), which is how a same-pair crash retry reads as a
  retry at all.
  **The lifecycle is what the Strikes count (contract 2.22, ADR-0070).** An Orchestrator that
  holds it MUST charge one **Strike** to an issue for each Session outcome a session on it reaches,
  except, in the Python Runner, one a terminal account refusal caused (§19.1), and the ending that
  charges the N-th is
  the one recorded as its defeat. It MUST charge nothing
  for an Iteration that bound nothing, and nothing further once the issue is `skipped`. Because
  the lifecycle is a property of the issue and not of the seam that observed it, the Strike MUST
  be charged where the ending is observed, which is the one seam every pickup mode already
  shares. And an Iteration whose Pickup finds the Pool non-empty but can bind none of it MUST end
  the Run under the `all_skipped` reason (§10) rather than record anything: that Iteration spends
  no session and charges nothing, so it would otherwise re-walk the same Pool and skip the same
  candidates until the Iteration cap.
- **Publish what it resolved (contract 1.21).** An Orchestrator that resolves a Routing resolution
  MUST carry it on that Pickup's own `wrapper.pickup.bound` (§12) — the pair, the tier, the raw
  keys, the gate warnings, the source and the lifecycle position — and MUST NOT mint a second
  Event for it. The resolution happens *at* the Pickup, for the Pickup's key, so a second record
  would be one instant described twice with the same cardinality. The fields are
  **optional-when-present**: a port that resolves nothing (see the Python-only note below) says
  nothing and stays conforming, and a consumer MUST treat their absence as "this Runner does not
  route" rather than as a route it failed to report. A `null` `model` or `effort` is *present*
  rather than absent. A null model leaves model choice to the backend. An unobserved
  Static/legacy null effort does not distinguish a model with no dial from deliberately
  leaving its dial unspecified; that historical backend placeholder is not a capability
  observation. When the Pickup records `effort_configurable`, `false` with a present null
  effort means not configurable for any Routing source, and `true` with a null effort is
  deliberate omission. The field is omitted when no listing was observed, and a model name
  is never that observation. For legacy `effort`, the accompanying gate warning separates
  omission from an effort the gate dropped. An explicitly null effort with Routing source
  `dynamic` means **not configurable**, not the value `none`; a missing historical field
  supplies no such claim.
- **Read back what it parsed (contract 1.24).** An Orchestrator that routes MUST print, at **Run
  start** and **unconditionally**, a labelled readback of the model settings it parsed: the
  run-wide **Default pair**'s model, effort and context tier; the **Escalation rung**; whether an
  explicit pin suppressed routing run-wide; every `[routing]` entry; and the CLI version it
  spawns beside the CLI version used for its roster's latest observed-capability refresh
  ([ADR-0019](adr/0019-roster-derived-from-the-pinned-harness.md)). Three properties are
  load-bearing. It MUST echo the routing **keys themselves**, never a count of them: no validator
  for the table can exist — its keys are the operator's vocabulary and its pairs are the vendor's
  — so the operator reading back what the kit parsed is the only validation available anywhere,
  and a count can reveal neither a half-filled table nor a key spelled differently from the label
  it was meant to match. Under an unselected Route policy it MUST gate-check
  **each configured pair**, non-fatally, because a route
  no issue exercises is otherwise never resolved and its model id and effort never checked at all,
  and because a rung is otherwise first gated at a stalled issue's *next* pickup — the one moment
  the Run is already going badly. And the block MUST print on a Run that configured **nothing**,
  because the Run that puzzles an operator is the one where nothing they wrote appeared to take
  effect, and a block that appeared only when something was configured would be silent exactly
  there. The readback decides nothing and MUST NOT stop a Run: a readback that could would be the
  validator that cannot exist. An Orchestrator that publishes it on the wire carries it on that
  Run's own `wrapper.run.start` (§12), on the same optional-when-present terms as the Pickup's
  resolution above.
- **Declare that it routes (contract 1.25).** Every Orchestrator MUST declare
  `insight_capabilities.routing` on `wrapper.run.start` (§12) — `true` when it resolves a Routing
  resolution per Pickup, `false` when it resolves none. The two records above are
  optional-when-present precisely so a port that does not route stays conforming by staying
  silent, and silence is the one thing a **Dashboard** cannot interpret on its own: an empty Route
  column is *this Runner never routes* under one port and *no Pickup has happened yet* under
  another. The declaration is what separates them, and it is per-distribution — a Run that pins
  `--model` still publishes a resolution, sourced `defaulted_explicit_override`, so suppressing
  routing MUST NOT flip this key to `false`.

Contract 1.12 gave the serial loop a structural pickup seam of its own (§3.3), and contract 1.20
applies what that seam resolves. In between, the scope deliberately did **not** move with it: a
serial Iteration resolved its Routed pair at Pickup, refused an unknown `task-type:` key there
and skipped the candidate (§3.3), but then ran on the run-wide pair — the pair it had just
resolved was discarded. That reservation is now **withdrawn**
([ADR-0037](adr/0037-routing-takes-effect-in-every-mode.md), reversing
[ADR-0027](adr/0027-routing-is-calibrated-by-measurement.md)'s *"Calibration only affects Parallel
mode"*): **the pair a Pickup resolves is the pair its session runs on, at every parallelism a Run
can have.** `git-loopy` with no flags is serial, so the old scope made the *default* invocation
the one invocation where a configured `[routing]` table changed nothing, and an Orchestrator MUST
NOT reintroduce it.

This decision is pinned by three language-neutral fixtures in the
[Conformance suite](../git-loopy/conformance/README.md):
[`model-roster.json`](../git-loopy/conformance/model-roster.json) (the canonical
offline fallback `model → accepted efforts` sets — its keys are the supported-model set only
until a member successfully observes its operator's live roster — beside `context_tiers`, the
tier half of the same fallback),
[`routing-resolution.json`](../git-loopy/conformance/routing-resolution.json) (labels + config →
the **Routing resolution** record and whether it warns, and the closed `routing_sources`
vocabulary every Runner reads instead of minting its own names), and
[`effort-gate.json`](../git-loopy/conformance/effort-gate.json) (model + requested effort → gated
result and whether it warns). The Python reference adapter drives all three against the production
`resolve_iteration_model` and `gate_reasoning_effort` seams and asserts its in-language roster
constant equals `model-roster.json`.
[`attempt-lifecycle.json`](../git-loopy/conformance/attempt-lifecycle.json) is the fourth, and
pins the two dials one ending turns together — the **Attempt lifecycle**'s states and per-ending
disposition beside whether the same ending owes the **Escalation rung** — because the two are
separate ledgers reading one record, and a fixture that pinned either alone would let them drift.

**Routing is Python-only today**, and that is a *recorded decision* rather than an omission: the
shell and PowerShell Orchestrators implement no part of this section, so neither resolves a Routed
pair and neither has one to apply or to discard. A port that routes nothing is conforming, not
behind, and MUST NOT be held to §14 until it reaches Config parity (§11, phase 3). What such a
port MUST NOT do is arrive carrying the **Parallel-only scope** contract 1.20 withdrew: a native
port that implements routing acquires the rule above with it, and applies the resolved pair to a
serial Iteration exactly as to a Lane. Cross-language routing is deferred, not discharged; this
paragraph is the deferral.

`model-roster.json` MUST carry a **`cli_version`** stamp naming the Copilot CLI used to capture
its refreshed, observed capability rows. Reasoning-effort capability is not vendor data:
`models.list` discards CAPI's
advertised array and substitutes a table hardcoded in the CLI bundle, so the roster is a function
of **CLI version** ([ADR-0019](adr/0019-roster-derived-from-the-pinned-harness.md)) and an
unstamped roster cannot distinguish a correction from a defect. The stamp is a statement about the
fixture, not about the harness an Orchestrator spawns: where the two differ the divergence is
reportable, and reconciling them is a pinned-harness bump plus a regeneration, made as one change.

The SDK 1.0.14 migration records one explicit compatibility exception in ADR-0019:
seven preexisting effort rows absent from the upgrade account's listing keep their previous
values. They are identified in the Runner README and are not claims of verification against
the stamped CLI or of account availability. The exception does not admit new, unobserved
effort sets: Gemini 3.8 stays on the unknown-model warning-and-pass-through path. The stamp
therefore identifies the observed refresh, not the provenance of those retained rows.

The 2026-10-09 backend-catalog refresh in ADR-0019 retains five more
previously observed but now account-unlisted Opus/Astra rows rather than
erasing saved Config compatibility. The fallback therefore carries 12
account-unlisted entries beside its 21 currently observed entries. This
does not extend the exception to a new unobserved effort set.

The same stamp governs `context_tiers`, the **context tier** capability
([ADR-0017](adr/0017-context-tier-and-live-context-gauge.md)) that shares the roster rather than
forming a parallel table, so the family has one lockstep point with the live catalog instead of
two. A model with **no** `context_tiers` row is unknown and its tier passes through untouched,
exactly as an off-roster model keeps its effort; a row is added only when that model's tiers were
captured for the stated `cli_version`, in the same regeneration ADR-0019 requires.

### 14.1 The measured tier

The family precedence spine (§11) gains one rung between the operator's Config and the built-in
default, so a routing table git-loopy authored can supply a **Routed pair** — but **only where the
operator is silent**:

CLI flag > env var > project Config > global Config > **measured** > built-in default

- **A hand-written entry always wins.** A `[routing]` key in either Config scope beats the measured
  entry for the same **Task type**, with no override flag and no special case, because that is the
  chain that already shipped. Measured entries fill the Task types Config leaves alone, beside the
  ones it does not.
- **An explicit override suppresses it with the rest of routing.** `--model` /
  `--reasoning-effort` (flag or env) already suppresses routing run-wide; the measured tier is
  routing, so it is suppressed too. An operator who names a pair gets that pair, and a
  **Calibration** cannot quietly reintroduce a different one.
- **Deleting the artifact is how an operator opts out.** Routing falls straight back to Config and
  the built-in defaults, with nothing else to undo.

The tier reads **one artifact**, `git-loopy/routing.measured.toml`, in the project scope dir beside
`config.toml` and in the same TOML dialect. It is:

- **Committed**, so a change arrives as a diff a human can read, question and revert (ADR-0028).
- **Current state only.** Git is the ledger: `git log -p` is every past Calibration in order,
  `git blame` names which one set a Task type's model, `git revert` undoes a bad one.
- **Machine-written and never hand-edited.** There is deliberately no measured Config scope for
  `config set` to write to, and no free-text key anywhere in the file for something to write an
  opinion into.

Each Task type's record carries one of four states, and only two of them supply a Routed pair:

| Status | Supplies a pair | What it says |
| --- | --- | --- |
| `measured` | yes | A completed Calibration with a winning pair. The only state that is *evidence*. |
| `incomplete` | no | A search that hit a ceiling or was interrupted. Carries where it stopped and **no pair at all** — a stopped search publishes no winner. |
| `demoted` | no | A pair removed after it stopped making progress on real work. The pair is cleared; which pair failed, and after how many, is kept. |
| `provisional` | yes | A pair **in force that was never measured** (ADR-0030) — what **Demotion** installs when it steps up the price staircase into a rung nobody trialled. Carries no evidence, and MUST NOT be reported as measured. It records the pair it replaced, a closed-vocabulary `reason`, and `replaced_after_no_progress` — the count of that pair's no-progress contributions that met the threshold, required because **Demotion** is the only thing that writes this state and a record of a failure that names no count is not evidence of one. |

An Orchestrator MUST NOT treat an unrecognised status as either of the two that route: a row it
cannot classify supplies nothing and falls through to the built-in default.

**The measured tier is Python-only today**, on the same terms as routing itself: the shell and
PowerShell Orchestrators implement no per-issue routing, and therefore no measured tier. They
declare it unsupported here rather than by implication — a port that reads no artifact is
conforming, not behind — and MUST NOT be held to reading, writing or reporting one. Cross-language
measured routing is deferred, not discharged; this paragraph is the deferral, and it moves when a
port reaches Config parity (§11, phase 3).

The tier is pinned by two more language-neutral fixtures:
[`routing-resolution.json`](../git-loopy/conformance/routing-resolution.json)'s
`precedence_cases` (measured + both Config scopes + an explicit override → resolved pair and the
**tier** that supplied it, including a `provisional` entry that routes while reporting itself
unmeasured), and
[`calibration-search.json`](../git-loopy/conformance/calibration-search.json) (the cheapest-first
price staircase a **Calibration** walks, and where each ceiling stops it).

### 14.2 A `task-type:` label's origin is unobservable

Routing reads a label and never infers a Task type from content **at routing time** — §14's first
rule is unchanged. What changed is who may have written the label: the **Task-type classifier**
(ADR-0029) infers a Task type from an unlabelled issue's own content, once, before routing, and
writes it back to the tracker.

An Orchestrator MUST NOT depend on a label's origin. A human-set and a classifier-written
`task-type:` label are the same string on the same issue, the tracker records no difference, and
routing MUST resolve both identically.

Classifying is optional; classifying *carelessly* is not. An Orchestrator that runs the
classifier MUST satisfy all four of the following (contract 1.23):

- **On a named pair, never the run-wide default.** The classifier's own `(model, effort)` MUST
  come from a source an operator can point at — its own Config key, else the cheapest rung of a
  measured price staircase (§14.1). Borrowing the run-wide default would let one unmeasured prior
  decide every issue's **Task type**, and so every **Routed pair**, while appearing nowhere as a
  routing input. Where neither source yields a pair, the Orchestrator MUST NOT classify at all:
  an issue routes as it would have without the classifier, which is a known state, whereas a
  hardcoded fallback is a guess made in exactly the condition where nobody can check it.
- **Nothing spent on an issue that is already labelled.** Inference is a one-off that ends when
  the label exists, not a toll every Run pays to re-derive what the tracker already says.
- **The closed taxonomy at the write.** A proposal outside §14's seven keys MUST be refused
  rather than written, because attaching a `task-type:` label to an issue creates that label in
  the tracker: an invented key is not a bad routing decision that expires with the Run, it is a
  permanent addition to the vocabulary §14 closed.
  Python's classifier MUST offer and write only the five execution keys
  `implementation`, `bugfix`, `test`, `docs`, and `chore` (contract 2.29,
  ADR-0088), with an execution key as its example marker. A `planning` or `review`
  proposal MUST be refused without a write. Only a human asserts either label;
  the label taxonomy and Routing retain all seven keys.
- **No classification failure may cost the Iteration or tick a Strike.** Every way of not
  producing a Task type — a refused proposal, an unreadable answer, a failed session, a rejected
  tracker write — MUST leave the issue on the **Default pair** and leave the **Iteration**
  exactly as it would have been. Failing real work over a label inverts the priority, and a
  classifier that could strike out would let an unattended Run end without ever having attempted
  the work.

Where the Orchestrator classifies, it does so at the **Pickup** — after the issue is bound and
before the Routing resolution is resolved — and it MUST route on what it inferred even where the
tracker refused the write. The write is what saves the *next* Run the inference; losing it must
not also lose the decision it recorded.

### 14.3 The Static route (contract 2.8)

Everything above describes the routing an Orchestrator does when no **Route policy** was selected.
An operator MAY select one. The policy is a single Config key, `route_policy`, resolved on the
family precedence spine (§11) like any other. Three values are in the vocabulary: `unselected` —
the default, and the absence of a decision — `static` (this section), and `dynamic` (§14.4).

- **Selected, never inferred.** An Orchestrator MUST NOT read the absence of a policy as a choice
  of one, and MUST NOT reinterpret an existing Config as though `static` had always been in force.
  Subject to the Python-local migration guard below, a Run that names no policy keeps every rule
  in §14 exactly, gate warnings and all. An
  Orchestrator MUST refuse a policy name it does not implement rather than falling back to
  `unselected`: a name it silently ignored would run the Run under a policy the operator did not
  ask for and believes is active.
- **A route is an atomic triple.** Under `static` the **Routing resolution** that binds an
  Iteration is a complete `(model, reasoning effort, context tier)`. An existing `[routing]` entry
  or run-wide default is a valid Static route and inherits the run-level context tier; an
  Orchestrator MUST NOT assemble a route out of per-Task-type fragments of some other policy.
- **The authenticated harness is the authority.** An Orchestrator MUST verify a Static route
  against the model listing of the **authenticated harness this Run actually spawns** — its
  eligibility for this account, its reasoning-effort dial, and the context tiers it offers. It MUST
  NOT verify against the hardcoded model roster (§14's gate), a published plan or licence
  catalogue, or another CLI installation, and MUST NOT satisfy the read from a listing memoised
  earlier in the Run: the **Rate card**'s listing is memoised precisely so it cannot reprice
  mid-Run (ADR-0026), which is the opposite of the freshness this check needs. Reading capabilities
  MUST NOT rewrite billing provenance the Run has already recorded.
- **A remote placement's harness is another installation.** Where an **Execution host** (§20) opens
  its work sessions on a machine that authenticates as *itself*, the orchestrator's own listing
  describes a different installation under a different identity, and reporting it as that
  placement's verdict is exactly the substitution the rule above forbids. An Orchestrator MUST
  NOT substitute the local listing for that host's. Since contract 2.10, selected Static
  execution, including a run-wide model or effort pin that suppresses Dynamic election, MAY
  proceed only when that host reports its own listing and both that listing and the local
  listing accept every configured Static route. Serial sessions still run on the local
  harness, so their dial presence comes from the local listing. Lane sessions run on the
  host, so their dial presence comes from the host report. A missing, failed, or unreadable
  report is absence, not an empty
  listing, and MUST refuse before local model listing, Skill migration, interactive detachment,
  and remote green-base dispatch. Observation MAY construct the host; it is not green-base and
  not a contribution, and an unselected remote Run MUST NOT require it. Dynamic election on a
  remote host MUST still be refused, report or not: a preflight snapshot is not a fresh
  proposal or Pickup read. Python shares that verdict across CLI startup, doctor and Run
  preflight. The `execution_host_refusal` cases cover the no-report path. The
  `execution_host_report` cases cover a present report through CLI and doctor: the Lane
  records the host dial, a rejecting host listing is not overruled by the local listing,
  and a rejecting local listing still refuses after the host has accepted. This does not
  authorize Dynamic election on a remote host, or change shell/PowerShell, Subagent, or
  Integration routing deferrals. Python-local Dynamic default activation is declared below.
- **Refuse, never rescue.** §14's *gate and fall back* rule does not apply to a Static route and
  MUST NOT be reached for: an effort the model does not accept, a tier it does not offer, a model
  this account may not use, a model the harness never listed, and a listing that could not be read
  at all each end the Run under `preflight_failed` (exit `1`) **before any work**, naming the
  setting and where it was configured. Dropping an effort, downgrading a tier, or substituting a
  backend default is not a successful route: it is a different route than the one selected,
  reported as success.
- **No effort dial is not the effort `none`.** Where the harness states a model has no
  reasoning-effort dial, an Orchestrator MUST send **no effort argument at all** for it. That is a
  distinct fact from a model whose dial offers the *value* `none`, which MUST be sent as a value.
- **Fixed for the Agent, and across retries.** A Static route MUST stay fixed for an Iteration's
  Agent and for every permitted retry of that issue. §14's **escalation rung** still applies where
  the operator explicitly configured one, and the rung is verified like any other route; a rung an
  Orchestrator ships **by default** is not explicit authorization and MUST NOT promote a Static
  route. Attempt and **Strike** accounting is unchanged either way.
- **One resolution, everywhere.** The verified triple is the same **Routing resolution** that
  configures the session, rides `wrapper.pickup.bound`, and reaches the CLI and the **Dashboard**.
  An Orchestrator MUST NOT re-derive it, and MUST NOT publish a gated readback beside an ungated
  session. `wrapper.run.start`'s readback MAY carry `route_policy`; a consumer MUST NOT read an
  empty `gate_warnings` under `static` or `dynamic` as roster approval — it means the roster was
  not asked. This includes retained Static routes and explicit escalation under Dynamic policy.

The policy is pinned by [`routing-resolution.json`](../git-loopy/conformance/routing-resolution.json)'s
`static_route_cases` (one harness listing plus one route → `accepted` or a closed-vocabulary
refusal, with the no-dial / effort-`none` and unreadable / empty distinctions exercised explicitly)
and its `static_route_notes`.

**The Static route is Python-only today**, on the same terms as routing itself and for the same
reason: the shell and PowerShell Orchestrators implement no per-issue routing and read no harness
model listing, so they have no route to verify. They declare it unsupported in
[`fixture-claims.json`](../git-loopy/conformance/fixture-claims.json) rather than by implication.
The Dashboard renders the verified triple off `wrapper.pickup.bound`; it does
not elect or validate a route. An explicitly null effort with Routing source
`dynamic` means **not configurable**, not a backend default or the value `none`.
The same wording applies to any source when the Pickup records
`effort_configurable` false beside a present null effort. `true` beside a null
effort is deliberate omission and keeps the backend placeholder. Rust preserves
those distinctions in Queue, Activity and contribution Route cells. An unobserved
Static null and a historical missing effort field retain their existing backend
wording: absence of `effort_configurable` is not a capability observation, and
the Dashboard MUST NOT infer one from the model name.
For `wrapper.routing.prepared` in state `proposed`, explicit null work/selector efforts likewise mean
not configurable and remain explicit nulls in the semantic projection; missing
or historically empty fields retain their previous readback. In all other states,
null efforts mean no proposal and retain their historical omitted projection,
not a claim about an effort dial. Preparation remains
nonbinding, including when its Route cell is clipped; the issue Log retains its
full work and selector wording. The shared `dashboard-insights.json`
`effort_readback` matrix pins this Rust Event-replay/display boundary, not actual
work-session creation or native-member routing. The additive optional
`effort_configurable` field does not move `event_schema_version`.
Python's CLI Pickup and preparation readback use the same no-dial distinction;
the `routing-resolution.json` `effort_semantics` matrix observes that CLI beside
actual serial/Lane work sessions. The Rust display matrix observes Event replay
and rendering separately; neither matrix alone proves completed activation.

**Staged Python-local migration guard (contract 2.9, #567).** A local Python Run with nonempty project or
global Config MUST supply or inherit an explicit `static`/`dynamic` Route policy before Agent
work. Absence remains absence, not implicit Static consent: the Runner refuses with an actionable
`update --routing keep`/`migrate` or temporary `--route-policy`/`GIT_LOOPY_ROUTE_POLICY` remedy,
without prompting or rewriting Config. A model/effort override alone is not this decision.
CLI startup checks before Skill migration, listing or detachment, rechecks after a Config reload,
and carries saved-Config presence through detached startup. Doctor and Run preflight use the
same authority verdict; live readiness and Pickup validation still apply after authority exists.
Historical records retain their interpretation. A Python-local Run with no Config and no named
policy is the sibling refusal below, not this legacy path. Explicit `unselected` retains the
legacy path for one Run. Unselected non-local
Runs retain the legacy path during staged activation; a selected policy still MUST NOT validate
a remote placement using local eligibility. A host capability report is that host's listing,
not a substitute for the local one, and does not authorize Dynamic election. Shell and PowerShell migration enforcement is
explicitly deferred and their unchanged behavior remains conforming. This paragraph is the
member deferral. Python-local Dynamic default activation is declared below. It is not
remote capability support, and it does not imply Subagent or Integration routing.

`routing-resolution.json`'s `migration_recovery` exercises this guard through the real
CLI-to-Run-to-work-session seam, in serial and Lane modes. Its cases MUST first refuse
unselected saved Config unchanged, then supply temporary or recorded authority. The adapter
MUST compare actual work-session settings, canonical Pickup and Dashboard readback, not merely
the configuration resolver's answer. Retained Static rows and their inherited tier remain
authoritative under either choice; a run-wide model/effort pin requires neither leaderboard
access nor a selector, while a context-only override still uses the strongest selector.
Migration readiness is not future Pickup authority: loss of required access or evidence MUST
refuse uncovered Dynamic work without a fallback session, final publication or Strike, while
eligible Static work remains usable. Runs MUST leave saved Config unchanged; temporary
authority MUST expire on the next invocation. These executable cases do not by themselves
claim the remaining activation obligations or change the default policy; the 2.10
paragraphs below declare the activation.

The sibling `first_setup` matrix starts with **neither Config scope present** and
drives explicit `init --routing` into the same serial/Lane work seam, for project
and global setup. Dynamic setup MUST collect finite bounds and authored associations
without seeding Static rows or storing the operator-owned key. Missing access,
invalid bounds, no verified candidates or unavailable required evidence/capabilities
MUST refuse before saving operator choices or writing tracker labels. Repairing the
input and retrying setup MUST allow a later, independently validated Run to use the
recorded policy without temporary overrides. Keep MUST need neither leaderboard
access nor Dynamic limits. The actual session, canonical Pickup, Dashboard and
final tracker comment MUST agree, and the Run MUST preserve both Config scopes.
This is an executable obligation for Python's explicit opt-in setup.
Shell/PowerShell first-setup activation is deferred;
historical streams and the non-local, Subagent and Integration boundaries above
are unchanged.

**Fresh Python-local Dynamic default (contract 2.10, #567).** A fresh scope —
no saved table, and no inherited Route policy — records `dynamic` without
seeding Static rows. Unattended `init --yes` writes that policy and no limits,
associations, or leaderboard key, and does not prompt or fetch a listing.
Doctor and the following Run then refuse before a work session, Lease, Strike,
or publication; operator-supplied repair of those bounds elects into the actual
session. Interactive fresh setup, including auto-setup, defaults to migrate,
still accepts keep, and collects explicit bounds before saving. Cancellation
writes nothing. Existing nonempty Config is not inferred, and an inherited
policy, including explicit `unselected`, is not shadowed. `routing-resolution.json`'s
`new_setup_default` matrix is this obligation. It does not activate
shell/PowerShell, Subagent, or Integration routing.

**Python-local no-Config refusal (contract 2.10, #567).** A local Python Run
that finds no project or global Config, and no named Route policy, MUST refuse
before a work session, Lease, Strike, or publication. Doctor prints the same
verdict. The Run does not prompt, fetch a listing, call a Route selector, or
write Config. A model or effort override is not the missing choice. Naming
`--route-policy unselected` (or `GIT_LOOPY_ROUTE_POLICY=unselected`) retains
the legacy path for that Run and writes nothing. Explicit `static` and
`dynamic` use their existing verdicts. Unselected non-local Runs retain the
legacy path. `routing-resolution.json`'s `no_config_dynamic_refusal` matrix is
this obligation. Shell and PowerShell routing remain deferred. This does
not imply Subagent or Integration routing.

**Activated Python-local Dynamic default (contract 2.10, #567).** Dynamic
routing is the default for unpinned Python-local work. Fresh setup records
`dynamic` and seeds no Static rows. A local Run with no Config and no named
policy refuses before a work session, Lease, Strike, or publication, and
writes nothing; doctor prints that verdict. Saved Config without an explicit
`static` or `dynamic` choice still requires keep-or-migrate and is not
inferred. Explicit `unselected` retains the legacy path for one Run.
Unselected non-local Runs retain the legacy path. A host capability report
does not authorize Dynamic election. Shell and PowerShell routing remain
deferred. This does not imply Subagent or Integration routing.
`event_schema_version` stays 1.2. An absent or `unselected` policy on a
historical record is not reread as Dynamic. `routing-resolution.json`'s
`dynamic_default_activation` declares this status. The composed proof is the
`new_setup_default`, `no_config_dynamic_refusal`, `migration_recovery`,
`first_setup`, `publication_recovery`, `retry_lifecycle`,
`pool_revalidation`, `pool_priority`, `in_flight_consumption`,
`local_durability`, `effort_semantics`, and `preflight_deadline` matrices,
each driven through the real CLI into actual serial or Lane sessions where
the case admits work.

### 14.4 The Dynamic route (contract 2.8)

Under `dynamic` the route for one issue is **elected from live public benchmark evidence** rather
than written down in advance (ADR-0057). On Python-local unpinned work it is
the activated default (§14.3); it still does not start unless the prerequisites
below are present. The rules below are what make the election an answer an
operator can audit rather than a plausible-looking guess.

Contract 2.9 includes §14.3's staged migration guard and opt-in first setup,
the affected-work refusal and shared preflight-deadline obligations below,
Route publication (§14.5) and Routing preparation (§14.6). That declaration
correction added no Event fields, activated no Dynamic defaults, and left
fixture cases and historical streams' interpretation unchanged.

Contract 2.10 activates the Python-local Dynamic default: §14.3's fresh-setup
default and the Python-local no-Config refusal. Naming `unselected` still
retains the legacy path for one Run, and non-local absence and shell/PowerShell
stay on the deferred legacy path. 2.10 also adds the optional
`effort_configurable` Pickup fact, Static execution authorized by a remote
host's own listing (§14.3), and exact-dimension Route publication with its
migration and capacity refresh (§14.5). `routing-resolution.json` declared
that provenance at 2.10 and moved to 2.22 when its retry cases took per-issue
Strikes (§6, ADR-0070); `event-schema.json` and `dashboard-insights.json`
carried it at 2.10 and have since advanced to 2.11 with the Run-start issue
source, 2.12 with Run-end refusals and 2.14 with the retirement of
`wrapper.pipeline.quiescent` (§12). Contract 2.13 (ADR-0066) edited both
fixtures' content, moving every `release_version` example from `-dev.N` to
`-alpha.N` and rewording `event-schema.json`'s `wrapper.release.advanced`
`emitted` rule, but left both version pins at 2.12 while the contract header
and the Python `WRAPPER_CONTRACT_VERSION` read 2.13. Both pins then moved from
2.12 straight to 2.14 (ADR-0065), so neither ever carried 2.13, and both have
since advanced to 2.15 with the behavioural `contribution_events` obligation
(§12, ADR-0065) and 2.16 with the Lane-work boundary (§12, #681). Neither
carried 2.17 (Awaiting merge, §3.3.1), and both have since advanced to 2.18
with parking and admission (§12, #682), 2.19 with Integration start and
branch drift (§12, #684), 2.20 with Recovery attempts (§12, #685), 2.21 with
the refill turn (§12, #686), 2.22 with the per-issue Strike record (§6,
ADR-0070), 2.23 with upstream-durable Integration publication (§12, #418),
and 2.24 with Subagent lifecycle telemetry and Activity totals (ADR-0022),
and 2.26 with per-issue Endings and inline Queue explanations (ADR-0075),
and 2.27 with the per-attempt account and inline Skipped marker (ADR-0075),
and 2.29 with the Python-only non-execution Task-type exclusion (ADR-0088),
and 2.30 with execution profile selection and Skill exposure (ADR-0078),
and 2.31 with Reviewer read-only access (ADR-0078/0086),
and 2.32 with the Host yield disclosure (§4, §12, #817),
and 2.34 with the Sandbox disclosure (§12, #864),
and 2.37 with the Python mid-work Membership cadence (§12, #429),
and 2.38 with Orchestrator-only closure (§21, #918),
and 2.40 with Python Run-wide account control (§19.1, #676),
and 2.41 with the Rolling Lane-path Unread Pin lapse and Event (§3.2, §12, #995).
Of these two fixtures, only `event-schema.json` advances to 2.44 for the headless session adapter's
attributed permission-denial encoding (§4, #1005). The Dashboard fixture keeps
its 2.41 pin; this transport change adds no Dashboard behavior or Event type.
Contract 2.39 withdraws the dormant paths' Sandbox exception (§19, ADR-0098):
only `fixture-claims.json` advances its provenance; `sandbox.json`'s cases and
`distributions`, the Event/Dashboard fixture revisions and historical streams'
interpretation stay unchanged.
Contract 2.25 adds the Python Rolling-dispatch Priority exception (§3.2, ADR-0032)
in the new Python-only `rolling-priority.json`, proved through complete Runs in
`test_loop_parallel.py`. Existing fixtures keep their contract pins and revisions;
it changes no wire shape and adds no serial-only family obligation.
`discriminator.json` reached 2.10 separately with the Wayfinder-map exclusion
(§3.1), then 2.29 with the Python-only non-execution Task-type exclusion.
Event revision 1.12 and Dashboard revision 1.27 record current provenance;
the Dashboard adds the Run-level account state. Revision 1.26 tracked the
Membership cadence, which adds no Dashboard projection. Revision 1.25 added the
optional Header Sandbox state. The Event fixture revision moves 1.5→1.6 for the Subagent lifecycle
types, the `subagents` capability key and the `usage.tokens` attribution fields;
the Dashboard fixture moves to 1.15 for the Activity total field. Compatibility
schema remains 1 and historical streams' interpretation is unchanged.

- **Prerequisite-complete, or no dynamic work at all.** The policy requires the
  operator's own authorized access to the evidence source, a finite assessment deadline, a per-Run
  routing-credit allowance, a bounded selector concurrency, and the verified associations between
  benchmark identities and harness configurations. Incomplete Dynamic prerequisites MUST refuse
  affected Dynamic work, never an otherwise authorized and freshly validated Static route.
  Missing Task types may still be classified to discover Static applicability without leaderboard
  access, but only within explicit valid routing limits and the same Run Consumption ledger.
  Missing, invalid or exhausted limits MUST admit neither a classifier nor a Route selector.
  Uncovered work MUST NOT reach a fallback work session or buy Bump-class classification after
  its Dynamic refusal. If nothing can advance, the Run MUST stop nonzero with the actual reason,
  not claim an empty Pool or spend an attempt or Strike on work that never started. Setup and
  doctor report that same incomplete readiness as a failure; setup MUST NOT save an unready
  Dynamic choice. Authority and Static validation refusals still stop the Run before work.
  §14.3's remote-placement rule applies unchanged
  and for the same reason: an **Execution host** that authenticates as itself is another
  installation, and a route verified against this machine's listing is not a verdict about that
  one.
- **The credential is the operator's, and the repository stays here.** The access key MUST be read
  from the environment only: never embedded in the distribution, never written into Config, never
  serialized into a detached child's payload, and never echoed into diagnostics or Events. An
  Orchestrator MUST NOT send repository content, issue prose, or any other local material to the
  evidence source, which is asked for published measurements and nothing else.
- **Evidence travels with its provenance and its unknowns.** An admitted record MUST keep its
  source identity, the time it was retrieved, and whatever measurement date, benchmark version and
  conditions the source published. A value the source did not publish is an explicit unknown — a
  null — and MUST NOT be rendered as zero or dropped. A missing score is not a score of zero, and a
  similar name is not proof of identity: an association an operator has not verified MUST be
  excluded with a reason rather than inferred from spelling.
- **Elect deterministically, from the verified intersection.** The **Route selector** is the
  highest-Intelligence-Index configuration that is both verified and runnable on the authenticated
  harness, at its matched effort, in the smallest supported context tier that fits the bounded
  input. An exact score tie breaks on comparable published speed and then on stable identity. An
  Orchestrator MUST NOT select the selector with the selector, and MUST NOT downgrade it to a
  cheaper configuration to stay inside a limit — a limit is a refusal, not a discount.
  A bare Dynamic model association asserts that effort is not configurable. If the live
  harness reports a dial, that association MUST be excluded rather than borrowing its
  backend default or substituting the effort value `none`. An explicit `none` association
  is valid only when the dial advertises that value. This does not change an operator's
  deliberate omission of effort in a Static route.
- **A Static route still wins, and the Task type is settled first.** §14.3's routes — a `[routing]`
  entry, an explicit flag or environment pin, a configured **Escalation rung** — are instructions,
  and an Orchestrator MUST NOT spend a selector call to contradict one. A missing **Task type** is
  classified *before* applicability is resolved, and an existing classification is respected.
- **A context-only Run override constrains work, not the selector.** An explicit context-tier
  flag or environment override MUST fix the work tier without suppressing Dynamic model/effort
  selection. Work candidates MUST support that exact tier on freshly read capabilities; an empty
  set MUST refuse assessment and work rather than downgrade the tier. The strongest Route
  selector and its smallest input-fitting tier remain independently elected, even if that model
  cannot run work at the requested tier. The override MUST survive detached startup and take part
  in relevant-input identity for proposal validation and cross-Run reuse. Persisted run-level
  context remains the inherited tier for Static pairs, not a context-only Run override.
- **The assessment is read-only and bounded.** It receives the issue, its acceptance criteria, the
  settled Task type, bounded relevant repository context, and admitted local measurements. It MUST
  NOT implement the work, run Trials, or audit the whole repository, and untrusted issue prose MUST
  NOT be able to escape its tool, policy, candidate or output boundaries: an answer naming anything
  other than one of the candidates it was handed is invalid, not a route.
- **Forecast is not measurement.** The proposal's summary MUST distinguish what was forecast from
  what was measured. Published inference speed MUST NOT be described as a measured duration for
  this issue under this harness, and a reliability estimate the evidence does not support MUST NOT
  be invented.
- **Freshly validated at Pickup, and never mid-Agent.** Evidence and eligibility are checked at
  preparation *and* again at the **Pickup** that binds the issue. Unchanged verified inputs need
  not buy a second selector call; a cached response MUST NOT be presented as fresh, and a candidate
  that changed or was invalidated MUST NOT start under its old route. A proposal takes no **Lease**,
  and a bound route does not change under a running Agent.
- **Provenance lands before the work does.** The elected route MUST be recorded locally — which
  evidence elected it, retrieved when, assessed by which selector, at what cost — **before** the
  work session opens, and a recording that fails refuses the route. The resulting triple is the
  same **Routing resolution** §14.3 describes: it configures the session, rides
  `wrapper.pickup.bound` under the `dynamic` source, and reaches the CLI and the **Dashboard**
  unchanged.
- **Routing spends Consumption, and exhaustion is final.** Classification and selector attempts and
  their retries count toward routing usage and the Run's **Consumption**. An Orchestrator MUST
  enforce the deadline and the admission allowance, bound selector concurrency, disclose billing
  overshoot already in flight, and admit no further routing calls once either bound is exhausted.
  The routing deadline starts before live routing preflight, including a listing shared with
  retained Static validation; completing that validation MUST NOT start or reset the clock.
  Deadline exhaustion blocks assessment, not eligible already-classified Static work.
  Python's **Task-type classifier** and **Route selector** `usage.tokens` records
  are **Run**-only (`iter: null`, no **Lane contribution**), not **Consumption**
  of the work that happens to be open. Their billing remains visible in Run
  totals/readback even when no work is admitted. Historical records without an explicit scope retain their
  existing interpretation; no new Event field is needed.
  An observed bill consumes admission allowance while its assessment remains open,
  not only when the assessment finishes. Completion or cancellation MUST retain
  that charge exactly once, including any additional bill reported during
  cancellation cleanup. A result returned after the deadline MUST NOT become a
  Task-type label or Routing proposal; its observed Consumption remains recorded.
- **Refuse, never fall back.** A required-source failure, quota exhaustion, an empty verified
  intersection, invalid selector output, unavailable eligibility, or a failed local recording each
  yield an explicit *unavailable* decision. An Orchestrator MUST NOT substitute stale evidence, the
  run-wide default, or a cheaper selector, and MUST preserve authorized Static routes and
  already-running work. A candidate refused this way is passed over for the Run rather than
  retried in place: re-admitting it immediately would spend the whole allowance on one issue.
- **A permitted later attempt reassesses; it does not inherit a rung.** Where the **Attempt
  lifecycle** already admits another attempt on an issue, its new **Pickup** MUST elect again from
  current evidence and eligibility, supplied together with what the issue's earlier attempts ran on
  and how they ended. An Orchestrator MUST NOT reserve a configuration for a later attempt — the
  first dynamic election may already take the strongest one available — and MUST NOT substitute
  §14's fixed escalation rung, which under this policy is not a route anybody elected. Reassessment
  creates no attempt: it MUST NOT reset or bypass a per-issue attempt or **Strike** limit, and a
  later route that cannot be elected blocks the affected work under the rule above rather than
  becoming an attempt that never ran.
  An explicitly configured Static escalation rung still wins, even when it equals the
  run-wide default that a dynamic election would otherwise replace.
- **An infrastructure failure is not evidence about a configuration.** A crash, a policy-refused
  turn, an exhausted wait and an explicit no-more-tasks each say something other than *this
  configuration could not do this work*, and an Orchestrator MUST NOT read them as capability
  evidence. Exactly one ending is: the session that ran to the end, claimed no failure, and left
  nothing behind. Even that MUST NOT remove a configuration from consideration — every eligible
  configuration stays a candidate at every attempt, and what re-electing one costs is a stated
  justification rather than a veto. Repeating a configuration without one is invalid output, not a
  route.
- **Where the issue is and what it will run on are separate answers.** The **Routing resolution**,
  the work session's own settings, and the CLI and **Dashboard** history MUST agree on the elected
  configuration, and MUST report the attempt's **lifecycle position** beside it rather than in place
  of it. A reassessed retry that re-elects the same configuration is otherwise indistinguishable
  from a first election, and the position MUST NOT be derived from how many earlier attempts there
  were: an **Iteration** that advanced its issue without timing out or crashing reaches no ending
  and spends no attempt, yet is a
  real earlier attempt the next election is told about.
  Bounded history MUST retain earlier capability failures before recent advances. Omitted
  advances still count toward the recorded session ordinal and the relevant input identity;
  truncation MUST NOT reset numbering or make changed attempt history reusable.

- **A later Run may revalidate a decision, and may never replay one.** An Orchestrator MAY reuse a
  routing result its own earlier Run recorded instead of electing again, but only after it has read
  the live sources fresh and found every relevant input — the issue and its context, the policy, the
  model's current capability and eligibility, the evidence, and the attempt history — unchanged. The
  reusable view MUST be *derived* from the Orchestrator's own canonical event history; it MUST NOT be
  a second authoritative store, a committed table, or anything read back from a tracker comment or a
  **Route label**, which §14.5 already forbids as a routing input. A reused result MUST NOT authorize
  work or take a **Lease** on its own, MUST NOT carry a model past a current capability or policy
  check, MUST NOT manufacture an attempt or rewrite billing provenance, and MUST still yield to a
  Static or run-wide route. Where anything relevant moved, the Orchestrator elects again inside the
  same routing limits, or refuses the work under the rule above — a route it could not revalidate is
  never a route it may assume.
- **A revalidation is recorded, and says what it reused.** Reuse MUST write its own
  `wrapper.routing.resolved` record naming the original decision, the selector settings and the
  evidence provenance it re-checked, so a CLI or **Dashboard** readback can tell freshly validated
  reuse from a new assessment and from a recorded route that stopped validating — from the canonical
  records rather than from a recomputed explanation. Nothing routing itself writes — that record, its
  timestamps, a published Route comment, an owned Route label — may reach the compared inputs. An
  Orchestrator whose own output invalidates its next comparison reassesses every Run and has
  implemented no reuse at all.

The policy's vocabulary is pinned by
[`routing-resolution.json`](../git-loopy/conformance/routing-resolution.json) (`static_route_policies`,
the `dynamic` **Routing source**, the case in which an elected route outranks every label-derived
one, and `dynamic_retry_cases`, which states totally what each ending tells the *next* election) and
its provenance record by
[`event-schema.json`](../git-loopy/conformance/event-schema.json)'s `wrapper.routing.resolved`
contract and the rolling stream that carries one.

The same routing fixture's `retry_lifecycle` matrix exercises these existing
rules after Python's explicit saved migration, through the real CLI into serial
work and a Lane followed by a serial retry. It observes actual session settings,
canonical Pickup, outcome history, CLI/Dashboard readback and idempotent tracker
publication rather than inferring execution from a resolver result. Selector
bills cross the SDK session transport into Run-only Consumption, including an
invalid retry that starts no work. Each CLI Pickup line is observed separately
from startup and earlier Pickups. Its cases
cover changed and repeated elections, required repeat justification, infrastructure
failure, advancing work, attempt/allowance exhaustion and explicit Static
escalation. A refused retry spends no task attempt or Strike, while later
eligible Static work still runs. Saved Config remains unchanged. This
matrix does not grant a second Lane, is not itself the Dynamic-default activation,
and does not extend routing to another Runner member or placement. How the Python
Runner admits a Lane retry is its own implementation, documented in
[`docs/parallel-mode.md`](parallel-mode.md), not a requirement this matrix pins.

The `in_flight_consumption` matrix carries recorded init/update authorization
through the real unattended CLI in serial and local Lane modes. Its eight cases,
each at exact allowance exhaustion and with overshoot, keep an assessment open
while the next candidate is refused. They observe configured concurrency,
the unchanged strongest selector, completion/cancellation/late-result settlement,
actual frozen work settings, canonical records, separate CLI Pickup lines,
Dashboard Run-only Consumption and final tracker publication. Pending candidates
remain open without a final assignment or Route projection; no unstarted work
charges a Strike and Config remains unchanged. These are shared obligations for
the explicitly authorized Python flow; they are not themselves the Dynamic-default
activation or native-member activation.

The `effort_semantics` matrix carries recorded migration through actual serial
and local Lane sessions and subsequent Runs. It distinguishes no effort dial
from the advertised value `none` in both selector and work requests, canonical
records, CLI Pickup wording, raw Dashboard projection and idempotent publication. Unchanged inputs
permit freshly validated reuse without another selector bill. A changed dial
that contradicts the association refuses new work even when an earlier local
assignment and tracker projection exist, without altering Config, charging a
Strike or buying an assessment. This pins exact Dynamic effort matching; it is not
itself the Dynamic-default activation, nor non-local, native-member or ADR-0060
activation.
Rendered Rust Dashboard Route cells and preparation text use the same no-dial
distinction, covered separately by `dashboard-insights.json`'s `effort_readback`
matrix (§14.3). This Python matrix observes the raw Dashboard projection, not
the rendered Rust wording.

**The Dynamic route is Python-only today**, for the same reason §14.3 is: the shell and PowerShell
Orchestrators implement no per-issue routing and read no harness listing, so they have no route to
elect. They declare it unsupported in
[`fixture-claims.json`](../git-loopy/conformance/fixture-claims.json) rather than by implication.
The Dashboard reads the elected triple, Routing source and any recorded
`effort_configurable` fact from `wrapper.pickup.bound`, without electing or
validating a route. It uses the source-aware null-effort readback defined in
§14.3 rather than treating every null effort as a backend default.

The **Run readback** MUST distinguish an absent Static table from retained Static
routes. Under unsuppressed `dynamic`, `unconfigured_task_type_keys` names work awaiting
Dynamic Pickup, not a promise to use the Default pair. A fully covered table MUST
NOT be described as having uncovered Task types. An absent fixed Escalation rung
does not disable permitted outcome-aware Dynamic retries. A run-wide model/effort
override still suppresses Dynamic work, and historical unselected-policy records
retain their existing meaning. These clarifications change no Event fields or
compatibility-schema version.

**Dynamic routing is off by default and stays off until an operator selects it.** An Orchestrator
MUST NOT enable it by inference from the presence of a key, an association table, or any other
prerequisite.

**Reuse is local to the clone that recorded it.** The canonical history it derives from is the
Orchestrator's own Run logs, so reuse never crosses a machine, a checkout, or an operator — two
clones of one repository each elect once and then each revalidate their own decision. This is a
boundary rather than a gap: a shared reusable store would be the second route authority §14.5
exists to prevent, and an event history is a record of what *this* Orchestrator did. A Run whose
history is absent, pruned or unreadable therefore elects afresh and says so; that is the ordinary
case every Run before reuse existed was already in, and it MUST NOT refuse a **Pickup**.

### 14.5 Route publication (contract 2.9)

The final **Routing resolution** remains local and authoritative. The tracker is
an output projection, never a routing input: a tracker comment or Route label
MUST NOT pin, select, validate, invalidate, or otherwise alter a later
resolution.

- **Record before projecting or working.** The final `wrapper.pickup.bound`
  record MUST persist before an Agent session or any tracker publication starts.
  Failed local recording starts no work. Tracker delivery is non-blocking once
  that record exists: a permission failure, rate limit, transient failure, or
  partial delivery MUST be retained as pending/failed local delivery state and
  MUST NOT be reported as published.
- **Project finals only.** Every materially changed final static or Dynamic
  assignment gets one idempotent append-only comment with an identity, its exact
  model/effort/context-tier values, an issue-safe source rationale, and
  provenance references. A proposal and unchanged revalidation get no comment.
  The projection MUST omit credentials, raw prompts, private repository
  excerpts, and hidden reasoning.
- **Own dimensional associations, not a repository label (contract 2.10).** A projection
  attaches the exact representable dimensions `model_id:`, `model_context:`,
  and `model_effort:` (ADR-0060). Model and effort keep their exact spelling,
  including dots. Context is verified full capacity in exact decimal K/M units,
  not the tier name, usage, or a rounded window. An inapplicable effort is
  omitted and is not an error; the supported value `none` is `model_effort:none`.
  A null model omits `model_id`. A value that cannot be verified, or that is
  unsafe or longer than GitHub's 50-character label limit, is omitted and named,
  never truncated, hashed, or rewritten. The issue's dimensional set is one
  association: rerouting removes every owned Route label on that issue, including
  a legacy `git-loopy-route:` association, then adds the current dimensions, and
  preserves Task-type and unrelated labels. It MUST NOT rename a shared
  repository label. The comment identity marker stays `git-loopy-route:v1:` so
  historical comments remain recognizable. No identity suffix appears in a new
  label name.
- **Do not read your own output back.** A Runner that renders an issue for an
  **Agent** or for a **Route selector** MUST exclude its own Route projection
  from that rendering — both the owned Route label and the projection comment,
  and the comment before any "most recent N comments" window is taken. A
  projection left in is a tracker write that changes the assessment's relevant
  input, which is the invalidation loop the first rule of this section forbids,
  and it spends a comment slot reserved for what a human or an earlier
  iteration actually said.
- **Retry without time travel.** Pending delivery MUST survive restart and retry
  within a finite bound using the comment identity. A retry must not duplicate a
  comment already accepted by the tracker, and an obsolete delivery MUST NOT
  overwrite a newer Route label. Startup retries and subsequent Pickups of the
  same assignment MUST share that bound: an exhausted assignment remains visibly
  failed without further tracker I/O, even after restart or restored access.
  A materially changed final assignment has its own finite retry bound; publication
  exhaustion MUST NOT prevent its delivery or block locally recorded work.
  A failed replacement can leave the previous owned association in place, or no
  association if removal succeeded before the add failed. Neither is a current
  Routing resolution: local delivery MUST remain failed, not published, and the
  tracker projection MUST NOT authorize work or unbounded repair calls.
  Delivery state is published separately from the Routing resolution so the CLI
  and Dashboard distinguish an undecided Route or
  failed Agent from an already-decided Route whose tracker projection is pending
  or failed.

The `publication_recovery` matrix in `routing-resolution.json` exercises recorded
Python-local init/update authorization through repeated real CLI Runs and actual
serial/Lane sessions. It pins fresh reuse and its original provenance, permission,
rate-limit and transient failures, idempotent partial recovery, exhausted delivery
across Pickups (including a previous or missing owned association), and a changed assignment
after capability withdrawal. Actual work
settings, canonical Pickup and Dashboard route readback must agree while Config
and unrelated labels remain unchanged. Published dimensions agree with
`wrapper.routing.delivery`: `label` is the space-joined set actually written,
and additive `labels` names that set. This is a Python activation obligation;
shell/PowerShell implementation remains deferred, and historical streams,
Subagent and Integration settings are unchanged.

**Python exact-dimension publication (contract 2.10, #567, ADR-0060).** Python
serial and Lane publication write those dimensions through the existing
publisher and the real CLI. Verified listing capacity is recorded when the
Pickup already holds it. A missing capacity is an incomplete projection, not
zero. A Dynamic session uses the listing that just authorized that issue. A
Static Lane reads the executing host's report when that placement is not local;
a serial Static session reads this machine's listing. A pending delivery
recorded under the combined `git-loopy-route:` spelling is converted to those
dimensions on retry. Conversion does not reset an exhausted attempt budget,
does not duplicate a decision comment the tracker already accepted, and does
not replay the combined name. Historical
delivery events that omit `labels` and `incomplete` stay valid, and
`event_schema_version` stays 1.2. `git-loopy route-labels migrate` is the
explicit, repeatable Python migration for one repository the operator is in.
It does not run as part of a Run, and it does not scan other repositories.
It pages every open and closed issue, not the Pool's capped issue list. A
pull request in that listing is not relabeled. It reconstructs dimensions
only from a trustworthy local Route record or a matching historical
projection comment, never from truncated `git-loopy-route:` label text, a
current model listing, or a new selection. It removes the legacy association
even when a dimension stays unknown, does not rewrite historical comments,
and deletes a legacy label definition only after a complete issue listing
and a complete pull-request listing both show it unused. A permission or
pagination failure on that usage check keeps the definition and names it
unverified; it is not treated as unused. Operators must stop or upgrade
every publishing Runner for that repository before `--apply`. A pending
local delivery, an incomplete issue listing, or an unreadable local store
refuses before any tracker write. Reporting is the default and writes
nothing; `--apply` is the write and does not prompt. The command cannot
certify that other machines have stopped publishing legacy labels. A later
capacity-only refresh is the authenticated work session's `token_limit`,
not a roster lookup and not a second routing comment. It fills or corrects
`model_context` on the
assignment that session started under — that issue, selected model, Context
tier, and assignment identity — in serial and Lane operation. A late
observation or delivery from a superseded assignment writes nothing, including
when the model id matches and the assignment or tier differs. Usage, remaining
tokens, and the compaction ceiling are not capacity, and another model or
tier's maximum is not inferred. An unrepresentable window is omitted and
named. A failed capacity write is retried finitely without renewing the
routing comment's bound or an exhausted capacity delivery's own budget.
Shell and PowerShell routing remain deferred. This does
not imply Subagent or Integration routing. Python-local Dynamic default
activation is §14.3; this section does not extend it.

The `local_durability` matrix composes the mandatory local-write boundary with
recorded init/update authority in both Python-local modes. A refused provenance
write MUST prevent the Dynamic binding, including freshly validated cross-Run
reuse; a written provenance record still requires a durable Pickup before work
or tracker publication. Failure MUST remain visible without new work, final
publication or a Strike, and the Pickup-time Lease must be released. After repair,
fresh checks may reuse only successfully recorded provenance, preserving the
original decision identity. Actual sessions, canonical records, CLI/Dashboard
readback and idempotent tracker effects agree without Config changes. Selector
Consumption survives a refused binding; missing billing remains unknown rather
than zero. These cases inject one mandatory write failure, not a claim that an
arbitrary storage outage leaves other records writable. They retain the same
member and placement deferrals and are not themselves the Dynamic-default activation.

### 14.6 Routing preparation (contract 2.9)

A Runner MAY prepare **Routing proposals** for candidates it has already
established as eligible, ahead of the **Pickups** that would bind them. A
prepared proposal is nonbinding: it is an input to a Pickup's own fresh
validation and never a substitute for one.

- **Preparation is not dispatch.** A proposal MUST NOT reorder the Pool, reserve
  or lease a candidate, alter a running Agent, or bypass dependency and attempt
  admission. It is not evidence the Pool is empty, and a candidate that only
  ever gets prepared MUST remain exactly as pending as it was.
- **The Pickup stays authoritative.** The session's final model, reasoning
  effort and context tier MUST come from the Pickup, which re-reads both live
  sources and compares the relevant input identity before it binds anything.
  Unchanged verified inputs MUST NOT rerun the **Route selector**; changed
  issue content, capabilities, evidence or policy MUST invalidate the proposal
  and buy another selection only within the remaining bounds. A proposal past
  its validity window MUST NOT be bound — the Pickup assesses again instead.
  Bounding the selector's prompt MUST NOT hide a relevant source change:
  the input identity also covers the full normalized issue, parsed runnable
  Feedback-loop commands, and admitted local measurement behind that prompt.
  Unrelated repository prose is not a routing input.
- **Prioritise the next Pickup, and spend nothing on the ineligible.** The next
  candidate to be worked is prepared first. Finishing an Iteration MUST NOT
  wait for unrelated preparation. A Pickup MAY interrupt that preparation to
  free routing capacity, but MUST NOT cancel another authoritative Pickup's
  claimed assessment. Blocked, Awaiting-merge (§3.3.1, contract 2.17), unreadable or otherwise
  ineligible candidates remain visibly pending and MUST cost no classifier or
  selector call for preparation. A missing **Task type** is classified at
  preparation *before* static applicability is checked; existing labels stay
  authoritative and a **Static route** MUST avoid the selector entirely.
  The candidate MUST be re-read when its bounded preparation actually starts,
  not merely when the pass was scheduled. Task-type classification and selector
  calls share admission limits; reading an existing label is not a classification
  attempt. Persisting the settled Task type MUST NOT itself invalidate a proposal.
  When serial-required work is discovered while Lanes drain, it takes preparation
  priority over speculative Lane candidates without starting its work early.
- **Only while a Run is running, and only within the operator's bounds.**
  Preparation MUST run on the Run's own event loop under the configured
  selector concurrency and routing-credit allowance, and MUST stop for the rest
  of the Run once either is spent. Discovering an issue while no Run is active
  MUST NOT start a background routing service, and no preparation loop may
  become unbounded or speculative.
  Cancellation MUST leave an explicit `unavailable` preparation outcome and
  MUST be joined before the Run closes its local Event log. An interrupted
  assessment is not a reusable proposal. Already-routed Agents and eligible
  Static work remain usable even when new Dynamic work is refused.
- **Concurrent checks MAY share one in-flight read.** Two preparations asking
  the same live source the same question at the same instant MAY join a single
  request, and a provider-supported unchanged response (for example an
  `ETag`/`304` revalidation) MAY validate the same snapshot — without reporting
  that the benchmark was rerun. Neither is a cache: a read that has already
  finished MUST NOT be replayed to a later caller.
- **Publish state as a proposal.** Preparation outcomes are recorded as
  `wrapper.routing.prepared` with a `state` of `proposed`, `static`, `reusable`
  or `unavailable`. CLI and Dashboard projections MUST present them as
  proposals — never as a final binding, an acquired Lease, or an empty Pool —
  and MUST NOT let a proposal populate the route a Pickup is responsible for.
  The proposal's summary, selector settings, evidence identity, retrieval times,
  and available measurement metadata accompany its record. Missing measurement
  dates, versions, and conditions remain unknown; retrieval is not measurement.
  Readers accept historical preparation records lacking this additional provenance.
- **Preparation is clone-local and Run-scoped.** Proposals are held in memory
  for the life of the Run and are never shared between clones or Runs; a
  cross-Run saving is the **Reusable route** of §14.5's sibling rule, not this
  one.

The shared `routing-resolution.json` `pool_revalidation` matrix composes these
rules through recorded migration and the real local Python CLI in serial and
Lane modes. It holds already-bound Agents open until another eligible issue has
a proposal, then changes issue text, evidence, eligibility or Readiness, or
withdraws required evidence, before the next Pickup. Unchanged inputs reuse the
proposal; changed relevant inputs require reassessment. Actual session settings,
canonical Pickup, CLI/Dashboard readback, SDK-observed Run-only Consumption and
final tracker publication must agree. Initially Blocked and unreadable candidates
buy no classification or selection. Preparation takes no Lease or final
publication; existing Pickup-time Lease acquisition and release remain unchanged.
Running Agents finish on their frozen settings, while a refused Dynamic candidate
leaves retained Static work usable without a Strike for unstarted work.
Rolling may filter newly ineligible candidates on its fresh Pool read before
reservation, rather than inventing a Pickup skip. This is Python-local composed
Conformance under the activated default in §14.3. Shell and PowerShell routing
remain deferred. This does not imply Subagent or Integration routing.

The companion `pool_priority` matrix carries recorded migration through four
eligible pending candidates. It preserves oldest-first order and explicit
**Priority**, prepares the next candidate before selectors assess other candidates,
and exercises selector concurrency of one and two with more eligible
candidates than available slots in either case. Running Agents remain open
until those other assessments are in flight; the next actual serial Pickup or
Lane refill advances without waiting for those unrelated assessments.
Interrupted selectors retain their SDK-observed Run-only Consumption and an
explicit unavailable preparation record before Run end. Pending issues keep
their labels and receive no Lease, final route or tracker publication. Actual
settings, canonical Pickup, separate CLI Pickup lines, Dashboard and final
publication agree, without Config edits or changes to the existing ordering
and Lease rules. These are additional Python-local obligations at the same
staged activation seam, not a change to the member or placement deferrals above.

## 15. Release and compatibility identity (MUST)

The **Release version** is product identity, not a compatibility shortcut. `--version` and
`wrapper.run.start` MUST report the same exact Release version for one distribution. No other
Event is required to repeat it, and advancing the Wrapper contract does not advance the Event
schema or record format.

Components selected as artifacts of one packaged distribution MUST have exact Release-version
equality and fail closed on drift. An externally discovered TUI helper from another Release MAY
remain usable when Event-schema and capability negotiation prove compatibility, but the
Orchestrator MUST warn that the Release versions differ. Release equality alone MUST NOT establish
cross-release compatibility.

## 16. Release-line advancement (MUST)

**Release-target labels and prerelease stages (contract 2.13, ADR-0066).** The
`semver:` labels, `-dev.N` counter and `major` Promotion exemption of 2.12 are
replaced as below; `release-line.json` declares this at 2.13.

Every **Orchestrator** MUST advance the **Release line** for a closed issue
that carries a `vX.Y.Z` Release-target label, after its Integration has published
the issue and while holding the `_integration_lock` that serializes Integration
([ADR-0009](adr/0009-runner-driven-integration-and-auto-resolution.md)). The
label MUST be one of the last stable Release's three successors, from which the
Bump class is derived; a malformed, conflicting or unreachable label MUST be
refused, and an issue with no such label advances nothing. The advance derives
its Release target by ratcheting, increments the prerelease counter, and
restarts the stage at `alpha` when the line starts or its target rises
([ADR-0066](adr/0066-a-version-label-names-the-release-and-prereleases-move-alpha-beta-rc.md));
it MUST NOT be performed in a Lane contribution. The resulting Release-line commit is therefore a
post-Integration fact, not work a Lane proposes.

Parallel Integration prepares this commit after the verified stage advances local base,
before pushing current base to its upstream and closing the issue (§12). This places the
issue's work and its Release-line commit in the same acknowledged push. If upstream
durability fails, the commit remains on local base, but the issue remains open and the
Orchestrator MUST NOT repeat the advance for that stage or emit `wrapper.release.advanced`.

After a successful Release-line commit, the Orchestrator MUST emit
`wrapper.release.advanced` with the closed `issue`, its `bump_class`, the
ratcheted `release_target`, and the committed `release_version`. An issue with
no Release-target label, a failed advance, and a Parallel publication whose upstream
durability failed emit no such Event. A closed
`vX.Y.Z` milestone may **Promote** the current prerelease line to stable from
any stage, but does not select the target, and it is the only Promotion
trigger: no Bump class Promotes unattended. Moving a line to `beta` or `rc` is
an operator's act outside a Run. [ADR-0052](adr/0052-the-release-line-advances-per-issue.md)
records the ratchet; [ADR-0066](adr/0066-a-version-label-names-the-release-and-prereleases-move-alpha-beta-rc.md)
records the label, the stages and the withdrawn `major` exemption.

What happens when a human closes a milestone-bearing issue outside a **Run** is
open: this contract does not say whether that closure advances the Release
line. See ADR-0052's [Still open](adr/0052-the-release-line-advances-per-issue.md#still-open)
section.

## 17. Closed-world Skill policy (Skill-policy rollout, MUST)

A Run's capability set is a **contract**, not an accident of the operator's machine. Every
Orchestrator MUST resolve exactly which canonical Skill names a Run may load, freeze that answer
before the first Iteration, and record it. See
[ADR-0015](adr/0015-closed-world-skill-policy.md) for the decision. The language-neutral cases are
pinned by [`skill-policy.json`](../git-loopy/conformance/skill-policy.json).

### 17.1 Vocabulary

| Term | Meaning |
| --- | --- |
| **Skill catalog** | The inventory of Skills an operator may inspect and select, with one **winner** per canonical name carrying a `source_kind`. Discovery reads metadata only; catalog membership never makes a Skill available to a Run. |
| **Skill policy** | The git-loopy-owned closed-world set of names one scope persists or supplies, e.g. `enabled_skills`. |
| **Skill baseline** | The initial enabled/disabled selection copied once from the external agent client when the first policy is established. It seeds a policy and is never a live authority. |
| **Effective Skill policy** | The single immutable resolution of every policy source for one Run: enabled names, Required Skills, legacy denials, resolved source kinds, base scope, and fallback reason. |
| **Minimal Skill policy** | Exactly the **Required Skills** and nothing else. The answer whenever no base policy is in effect. |
| **Required Skill** | For Python from contract 2.33, a name required by an installed in-Run Agent profile (§18.4). A Run whose effective set omits one is invalid. Dormant paths retain their pre-profile contract. |

A Skill is identified by **canonical name** — never by absolute path or content digest — so a
project policy stays portable. Canonical names match `[a-z][a-z0-9]*(-[a-z0-9]+)*`. The
`source_kind` vocabulary is exactly `project`, `inherited`, `personal`, `plugin`, `custom`,
`builtin`, and `packaged`. Source precedence when resolving a catalog winner is: the
Orchestrator's **installed catalog** — for Python from contract 2.45, the verified catalog
snapshot built with its Release and installed into its own config home at setup and refreshed
from that local snapshot at the start of every Run (dormant paths retain their pre-snapshot
baseline, ADR-0091), reported as `packaged` — then the Copilot CLI's own
project/personal/plugin/built-in/custom precedence. Neither a repository checkout's `skills/`
nor the consuming repository's `<repo>/.copilot/skills` is an Orchestrator Skill source, so no
winner an Orchestrator resolves carries `source_kind` `project`; the value remains in the
vocabulary for older Event streams (ADR-0025). Enabling a plugin-provided Skill MUST NOT
activate the rest of its owning plugin.

### 17.2 Source precedence and scope replacement

The base policy is selected from **one** scope, never merged across scopes:

1. **project** — the project Config's `enabled_skills`, when the key is present.
2. **global** — the global Config's `enabled_skills`, when no project key is present.
3. **minimal** — the Minimal Skill policy when neither key is present.

A present-but-empty list is a real empty policy, **not** inheritance: absence and explicit empty
MUST remain distinguishable all the way from Config parsing to the resolver.

`GIT_LOOPY_ENABLED_SKILLS` is an **exact replacement** of the selected base policy for one Run
(including an explicit empty value). Replacement changes the *names*, not the *selection*:
`base_scope` and `fallback` describe which scope the base came from, so an environment
replacement over a project policy still reports `project`, and an environment replacement with no
configured scope at all still reports `minimal`. §17.6's startup classification — not
`base_scope` — is what answers "was this installation ever configured".

The repeatable `--enable-skill` and `--disable-skill` flags are temporary Run **overlays** applied
after replacement: enable adds, disable subtracts, and **disable wins** over both the base policy
and a same-Run enable.

`deny_skills`, `GIT_LOOPY_DENY_SKILLS`, and `--deny-skill` are **deprecated final guards**. They
may only subtract from the effective set, are applied last, are reported verbatim even when they
name nothing enabled, and MUST NOT be silently dropped or weakened. A legacy denial that would
remove a Required Skill is a validation failure, not a quiet subtraction.

### 17.3 Validation failures (preflight, MUST)

Resolution MUST fail before any work begins, and MUST NOT rewrite persisted policy, when:

| Failure | Condition |
| --- | --- |
| Inventory unavailable | The catalog could not be resolved and the policy was explicitly configured. |
| Missing enabled Skills | An enabled name has no catalog winner. |
| Missing Required Skills | A Required Skill is not in the effective enabled set. |
| Untracked project Skills | An enabled winner whose `source_kind` is `project` is not git-tracked. Unreachable since ADR-0025, which removed the project Skill source; retained so an Orchestrator that still exposes one keeps failing closed. |

Each failure MUST name the offending canonical names, sorted and deduplicated. A Run with **no**
explicit policy still resolves the Minimal Skill policy even when external inventory is
unavailable, because Required Skills come from the installed catalog.

### 17.4 Freeze semantics (MUST)

The Effective Skill policy is resolved **once** at Run preflight, before source collection and
before any agent session exists, and is frozen for the entire Run: every Iteration and every
parallel **Lane** shares that one immutable boundary. Later catalog changes, Copilot CLI state
changes, or Config edits MUST NOT alter a Run in flight. Disabled Skills are omitted from the
session-visible catalog *and* denied again at the permission gate.

### 17.5 `wrapper.skill_policy.resolved` (MUST when the policy surface is implemented)

One Run-scoped Event (`iter: null`) records the frozen boundary, with exactly these payload keys:

| Key | Value |
| --- | --- |
| `base_scope` | `project`, `global`, or `minimal`. |
| `enabled` | Sorted deduplicated canonical names. |
| `fallback` | `minimal`, `migration`, or `null` when a base scope was in effect. |
| `legacy_denied` | Sorted deprecated denial names. |
| `migration_warning` | Historical prompt-metadata inheritance flag; Python emits `false` from contract 2.33 because profiles own Required Skills. |
| `required` | Sorted Required Skill names. |
| `source_kinds` | Enabled name → resolved `source_kind`. |

Every collection projection is sorted, so two Runs with the same boundary produce byte-identical
payloads. The Event is **redacted**: it carries canonical names only. Absolute paths, home
directories, the Run-scoped exposure directory, and Skill content MUST NOT appear. Serialization
follows §12 — envelope keys first, payload keys sorted.

### 17.6 Startup state and the Python-first native transition

Before resolution an Orchestrator MUST classify what the Run found: `unconfigured` (no Config
resolves anywhere), `legacy` (Config exists but the selected scope predates `enabled_skills`), or
`configured` (a base policy is in effect from a scope or an environment replacement). A Run
overlay alone does **not** make a legacy base configured — it is temporary and persists nothing.

Skill policy is a family requirement, but the Python reference Orchestrator implements it first.
Until a port reaches Config parity it MUST **fail closed** rather than silently ignore a
configured policy: detecting `GIT_LOOPY_ENABLED_SKILLS` (including an explicit empty value),
`--enable-skill`, `--disable-skill`, or an `enabled_skills` key in a standard Config location MUST
abort before source collection and before the agent is invoked, naming the unsupported surface.
Legacy deny-only invocations continue to resolve and run unchanged. Silently proceeding with a
wider capability set than the operator configured is the one outcome this section exists to
prevent.

### 17.7 Consulted Skills are a different fact

`skill-consultation.json` measures which Skills an Iteration actually *used*; this section governs
which Skills a Run *may* use. A consulted name is per-Iteration observed behaviour, a policy name
is Run-level availability, and neither may be derived from the other.

## 18. Agent profiles and session isolation (contract 2.28, MUST)

Every session an Orchestrator opens MUST begin without **Agent memory**
(ADR-0076). The shared session seam MUST explicitly disable harness memory at
creation (`memory={"enabled": False}` in the Copilot SDK), rather than rely on
a runtime default or a prompt instruction. This applies to serial
**Iterations**, local and remote **Lanes**, **Recovery**, **Task-type
classifiers**, **Route selectors**, and calibration **Trials**. Every in-Run
**Agent profile**, including a **Reviewer**, is bound by the same isolation.

The session's permission handler MUST refuse the cross-session history tool,
`session_store_sql`, for the **Agent** and every **Subagent** it starts.
Every request MUST produce its own `tool.permission_denied` record with
`reason: "cross_session_history_disabled"` and the request's tool name and
tool-call identity, under the session's existing Run or Calibration attribution.
This mandatory reason takes precedence over an operator deny-list match;
neither an empty deny list nor a Subagent request may bypass it. Ordinary
tool permissions and the closed-world Skill policy remain unchanged.

The **Planner** works in the Loop engineer's harness outside every Run and is
exempt. Continuity for an in-Run Agent comes only from the issue tracker and
repository history, not the Planner's or another Agent's private memory.

`agent-profiles.json` pins both isolation obligations through the production
session seam. The TUI helper opens no session and is role-waived. The fixture
is introduced above the dormant shell and PowerShell paths' Contract support
2.26, so they owe no implementation (ADR-0091). Until the support-scoped register
lands, their entries are `waived_out_of_scope` with that ADR as the reason.

### 18.1 Execution profile selection and registration (Python, contract 2.30)

Each issue's **Agent** MUST run as its resolved
**Execution Task type**, or `implementation` when no key resolves or distinct
keys conflict, even if their Routed pairs agree. Selection is bound at Pickup;
local and remote Lanes, Recovery and remediation retain the issue's own profile.
The remote request names that profile; the worker reads its own installed root
and MUST refuse a missing or invalid profile, including an absent root. From
contract 2.33 local sessions likewise MUST refuse; there is no pre-profile fallback.
Classifier and Route-selector calls are not Agent profiles; calibration Trials
retain their existing session setup.

The session MUST register exactly one SDK `custom_agents` entry and select it
with `agent`: its profile key, role delta as `prompt`, `infer: false`, and
Required Skills as `skills`. It MUST NOT carry a model or effort, override the
built-in Subagents, or replace the Run instructions. The role delta layers on
the instructions still assembled and sent exactly as §4 prescribes. Execution
profiles retain full tool access.

### 18.2 Profile Skill exposure (Python, contract 2.30)

The session MUST preload its profile's Required Skills. Its exposure is
**Required ∪ (Permitted ∩ Effective Skill policy)**; every other catalog Skill
MUST be disabled in the SDK, including transported catalog names unavailable on
a remote worker. Missing or disabled Required Skills MUST fail explicitly,
never become a silent failed preload.

The permission handler MUST refuse an on-demand Skill outside that exposure.
An otherwise policy-enabled catalog Skill excluded by the profile records
`tool.permission_denied` with `reason: "skill_outside_profile"`. Existing invalid,
unknown, legacy-denied and `skill_outside_policy` reasons keep their precedence;
a Permitted Skill disabled by the policy remains `skill_outside_policy`.
Preloads are not observed on-demand calls and MUST NOT be counted as consulted
Skills. `agent-profiles.json` pins selection and exposure through the Python
production session seam.

### 18.3 Reviewer read-only access (Python, contract 2.31)

The shared session seam MUST accept an explicitly requested `review` profile
from the installed root. It MUST refuse a missing root, missing or invalid
profile, or unavailable Required Skill; it MUST NOT fall back to an unrestricted
session. Registration and Skill exposure follow §18.1–18.2, including the
Required `/code-review` preload. This does not admit review-typed issues to the
Pool or introduce the Review stage, which remains separate Task-graph work.

For `access: read-only`, the pinned SDK's `edit`, `create` and `apply_patch`
tools MUST be excluded at session level, for the selected Agent and built-in
Subagents alike. Execution profiles MUST retain their previous full toolset.
The session permission handler MUST enforce the same access for every request,
without trusting a Subagent's prompt or an operator deny list:

- Native file writes, edit tools, non-read-only MCP requests and unrecognized
  access MUST be refused. Native reads, URL reads and the pinned read/search,
  Skill and Subagent-coordination tools remain available.
- Shell commands MUST have a nonempty harness classification in which every
  parsed command is read-only, and no file-write redirection. A push, commit,
  any other ref-moving git command, tracker writes through `gh`, mixed
  read/write compounds, and unclassified commands are refused. The classification
  is supplied by the pinned harness, never inferred from an Agent's intention.
  Shell-stdin tools and unclassified shell hooks cannot bypass the gate.
- Feedback loops are the deliberate exception for trusted project code: the
  session snapshots runnable commands from its working directory's `AGENTS.md`
  using the same parser as Integration. A complete, exact command match may run
  there even when its commands are not classified read-only. Appended commands,
  a different resolved working directory, file-write redirection and sandbox
  bypass/permissive requests MUST NOT gain that exception. No `AGENTS.md` means
  no exceptions; an unreadable file is an explicit startup error. Later edits to
  that file cannot authorize new commands in the open session.

Every refused access request MUST record `tool.permission_denied` with
`reason: "profile_read_only"` and its tool-call identity under the session's
existing attribution. This reason precedes operator tool denials; the mandatory
history and user-input refusals and Skill-policy reasons retain their meanings.
Native write records name only the path, never the diff or new contents; shell
refusals carry the scrubbed command. Permission reasons remain open strings, so
Event revision 1.8 and compatibility schema 1 are unchanged.

These are defence-in-depth permissions, not a sandbox: trusted feedback-loop
programs can create build/test artifacts and run project code. They do not
replace the Orchestrator's obligation to publish only the exact reviewed head
(ADR-0072). `agent-profiles.json` access cases are claimed by Python through the
registered production permission handler; dormant adapter obligations do not
change (ADR-0091).

### 18.4 Profile activation (Python, contract 2.45)

From contract 2.45, the Python Runner packages one verified catalog snapshot of
the public Skills, all seven Agent profiles, and dual-MIT notices from the
reviewed build tree, identified by its **Release version** and deterministic
content digest (retiring the external catalog pin of contract 2.33). The
offline `skill_candidate` and snapshot verifiers MUST require the complete
profile set, validate its Required and Permitted Skill references, and verify
notices and digests before setup, refresh, repair, Planner launch preparation,
local Runs, or remote execution accept the installation; `PROMPT.md` is not a
Required-Skill authority.

Planner launch preparation, `doctor`, local Run preflight, and local and remote
session entry MUST verify that the **installed catalog**, sibling profile root,
and notice match the Runner's expected snapshot. Run preflight and `doctor`
MUST derive Required Skills from the installed in-Run profiles: the five
execution profiles plus `review`, excluding `planning`. Their union is the
Minimal Skill policy (`code-review`, `diagnosing-bugs`, and `tdd`). A policy
omitting any member MUST be refused, as MUST an absent, legacy, stale, drifted,
interrupted, linked, or unproven Skill or profile root, or a corrupt packaged
snapshot; there is no fallback to a live checkout, stale profile pair, or
personal replacement for a managed name. Authorized setup, refresh,
`doctor --apply`, or `update` may stage and replace a recognized managed
installation from the local snapshot before resolving the policy.

Custom Run instructions declaring `required-skills` MUST be refused by both
preflight and `doctor`, naming that key to remove, even when its value is empty
or malformed. Instructions without it require no migration warning.

The shared Run instructions MUST leave role rules to profiles. They and the
Recovery prompt carry the conflict procedure directly: resolve what the diff
and the brief settle, keep both sides' intent, rerun the feedback loops, and
otherwise comment the blocker and end the turn. No conflict-resolution Skill
is required or permitted by an execution profile.

`agent-profiles.json` revision 3 pins the union, missing-Required-Skill
refusals, and verified snapshot binding across Planner preparation, local Run
preflight/session entry, and remote execution through Python's production
boundaries. Its dormant-path waivers remain unchanged.

## 19. Sandbox (contract 2.35, MUST)

Every Orchestrator owes the Sandbox rules in
[ADR-0093](adr/0093-agents-work-in-copilots-sandbox-and-a-run-may-reside-remotely.md).
A **Sandbox** is GitHub Copilot's own local sandbox, not an **Isolation grade**.
It contains Agent commands, not the Runner's Integration feedback loops.

- **Resolve before work.** A local Run requires a Sandbox when the operator's
  effective Copilot policy enables it or managed policy requires it. Python's
  remote residence always requires it. Unknown policy or enforcement is a
  refusal, not an opt-out. A required but unsupported or blocked Sandbox MUST
  refuse preflight before any work Agent starts, with a diagnostic; it MUST
  NOT silently run unsandboxed or disclose `off`.
- **Forward the operator's policy.** Every serial Iteration, Lane and Recovery
  Agent MUST receive the policy before its first prompt. Preserve operator
  options, including unknown future options, network rules, authentication
  settings and existing filesystem grants. Enable the required Sandbox and
  disable bypass approval, adding only the Issue clone read/write and the
  source object store and git config read-only. Do not mutate the source
  settings or grant the shared source git directory.
- **Deny every bypass.** Per-command bypass and permissive requests MUST be
  denied even when the operator's `allowBypass` is true. Record
  `tool.permission_denied` with `reason: "sandbox_escalation_denied"` and the
  tool-call identity. An ordinary command remains subject to existing
  permission policy; Sandbox enforcement is not a blanket command denial.
- **Fail closed during execution.** Failure to apply or establish the required
  Sandbox MUST expose no usable Agent session. Any tool execution reporting
  anything other than `sandboxed=true`, including a missing attestation, MUST
  abort the Agent with an explicit Sandbox failure. Subagent execution earns
  no exemption.
- **Disclose once.** Emit `wrapper.sandbox.resolved` exactly once per Run,
  immediately after `wrapper.run.start`, with no Iteration attribution or
  policy contents. Its state is `local`, `off`, or Python remote residence's
  `remote`; print the corresponding `Sandbox: local`, `Sandbox: off`, or
  `Sandbox: remote (always on)` line once, immediately beside the unchanged
  Isolation grade (§12). Starting another Lane or Recovery MUST NOT repeat
  the Run disclosure.

[`sandbox.json`](../git-loopy/conformance/sandbox.json) pins these decisions
through per-member production adapters. Cases without a `distributions`
override select Python, shell and PowerShell; remote residence and Python-only
Lane/Recovery lifecycle cases are explicitly scoped. Python claims the fixture.
ADR-0098 withdraws ADR-0093's exception to ADR-0091: the fixture was introduced
at contract 2.35, above the dormant shell and PowerShell Path baselines' Contract
support 2.26. Their register rows are `waived_out_of_scope`, with no tracking
issue; their frozen baselines and carried waivers do not change. The cases and
`distributions` stay unchanged: a path that resumes and advances its Contract
support to include 2.35 owes a claim or waiver again.

Until then, the dormant PowerShell port still launches Agents with `copilot --yolo -p`;
the dormant shell port uses headless sessions (#1005). Neither provides Sandbox
preflight, fail-closed enforcement or bypass denial. An operator
who needs a Sandbox uses the Python Runner. The TUI helper opens no Agent and
resolves no policy; its Sandbox disclosure consumption remains pinned by
`event-schema.json`.

Contract 2.35 adds this enforcement fixture without changing the Event schema,
the Event/Dashboard fixture revisions, or historical streams' interpretation.

## 19.1 Python Run-wide account control (#676)

Terminal, account-identifying harness refusal is Run control, not an issue failure.
The Python Runner requires an account code/type or an explicitly account-identifying
message at the session endpoint (for example, premium-request exhaustion or invalid
credentials, not generic permission denial or filesystem quota);
a bare HTTP 403/429, classifier kind alone, arbitrary tool stderr, or recovered
`model.call_failure` does not authorize it. A normal SDK return and commits made
before the refusal do not override this evidence. Unknown, network, server and
bad-request failures retain their existing policy.

Quota exhaustion or authentication refusal stops new account-dependent sessions:
workers, Reviewers, selectors, classifiers and Recovery share one admission gate.
Already-started sessions drain through the existing bounded completion/cancellation
paths and their work is salvaged. Only independently proved results may finish
ordinary gated, Lease-fenced publication and closure. No account, credential or
model fallback is authorized.
Account-interrupted Recovery retains its Integration branch and Checkpoints dirty
repairs before reclaiming the workspace; a failed salvage preserves the workspace
instead of forcing removal. This applies with or without a Sandbox.

A terminal rate refusal pauses admission under one Run-wide cooldown. The Run
allows at most two retry admissions and 120 cumulative seconds of cooldown.
Fallbacks are 30 seconds, then 60 seconds; a valid provider delay is a minimum
(the larger of it and the fallback is used). Missing timing uses the fallback;
invalid timing stops with `invalid_retry_delay`. A delay beyond the remaining
budget stops with `wait_budget_exhausted`, never retries early. The pinned SDK's
typed terminal error currently has no retry-delay field; it therefore supplies
missing timing, not a guessed delay parsed from prose.
When an endpoint exception or remote artifact reports `retry_after_seconds`,
the Session error preserves it across the host boundary, including unusable
timing for diagnosis. Replaying or finalizing that same refusal is not another
cooldown observation.

Concurrent refusals coalesce: missing timing does not reset the clock or consume
another retry. An explicit later provider minimum can extend that same deadline
only within the remaining budget. After cooldown, at most one ordinary eligible
worker is admitted as the probe, under the usual Pin, eligibility, Lease, routing
and cap constraints. No paid health-check or auxiliary session is a probe.
Positive successful harness interaction is required to reopen admission; absence
of an error or a commit alone is not health. Success does not reset either budget.
An unconfirmed probe, no eligible probe, an exhausted retry budget, or a cap that
prevents a retry terminates explicitly. Quota/auth stops dominate a rate pause.
Operator Stop interrupts cooldown promptly and keeps `operator_stop` primary;
hard deadlines remain in force.

An affected session records its actual ending, work, elapsed time and credits but
charges no issue Strike, Attempt transition, escalation or adverse route-quality
evidence. Earlier legitimate history is never refunded. An already-granted
session consumes its Iteration/Lane-work unit, even when its remote delivery fails
afterwards; cooldown consumes none. Unaffected
issue failures keep their ordinary accounting. An affected attempt's work, including
any commits it left, is counted but never published or closed: a serial attempt's
Issue clone is reclaimed with its branch kept, and an affected Lane ends unpublished.
An already-closed affected issue is diagnosed, preserved and not treated as verified
completion; it is never automatically reopened. A Checkpoint does not prove
completion, and no Agent closes an issue (§21).
Restored account health does not release this publication protection. Only the
Orchestrator's own closure (§21) releases it, once a later ordinary attempt's fresh
close-bearing Agent commit has passed the ordinary Lease-fenced publication and
source-verified closure. Until then a serial attempt on the protected issue is merged
onto local base without its own push, so its Checkpoints and non-closing progress
reach the upstream only with a later publication of other work, and never close the
issue. Closure follows publication (§21), so a fresh closing commit is pushed before
the tracker close; if the tracker then refuses it, the published issue stays open and
protected, with `wrapper.issue.close_failed` (stage `tracker`). The protection is held
for the Run that observed the refusal and is not persisted across Runs.

The terminal reason is **`account_failure` / exit 1**, carrying `account_error`
(the original Session error identity) and `account_cause` on `wrapper.run.end`.
These fields also retain evidence when a deliberate `operator_stop` takes priority.
An affected Lane's terminal contribution reason is `account_failure`, unpublished.

### Account Event (Event fixture 1.11; envelope compatibility 1)

Python alone produces **`wrapper.account.state`**, at Run scope (`iter: null`):

| Field | Meaning |
| --- | --- |
| `state` | `cooldown`, `probing`, or `stopping` |
| `kind` | Original `quota_exhausted`, `authentication_failed`, or `rate_limited` |
| `cause` | Specific transition/stopping cause, pinned in `event-schema.json` |
| `retries_remaining` | Remaining Run-wide retry admissions, initially 2 |
| `wait_remaining_seconds` | Unreserved cumulative cooldown budget, initially 120 |
| `admission_open` | True only on `probing` / `probe_succeeded`, after positive interaction |

Dashboard Headers expose this as Run-level `account` state, never a new issue
Status. Historical silence is unknown. The successful-probe record retains the
spent budgets while reopening admission; a consumer must not leave that Run
displayed as paused. `python_event_types` extends the common Event catalogue
without adding a literal or behavior obligation to dormant adapters.
`account-control.json` pins Python-only exit and Event cases. Shell/PowerShell
frozen Path baselines and account behavior remain unchanged.

## 20. Changing this contract

1. Update this document and bump the **Contract version**.
2. Add or update the corresponding **Conformance** fixture(s).
3. Update **every** Orchestrator (Python + each port) to pass the new fixtures.
4. If `PROMPT.md`'s commit-message convention changed, update `CLOSE_KEYWORD_RE`
   (`git-loopy/python/git_loopy/wrapper.py`) and the shell/PowerShell equivalents together.

No Orchestrator lands a contract change alone — the Conformance suite fails any port left behind,
which is the whole point of the backbone. §13.1 narrows how that can fail: a fixture no port has
been asked about cannot land at all, and a port that has been asked and has not implemented the
answer is recorded as *owing* the fixture, with a tracking issue, instead of passing green for never
having heard of it. The suite still cannot compel a port to implement anything. What it refuses is
the silent case.

## 21. The Orchestrator alone closes (contract 2.38, #918)

Only the Orchestrator publishes work and closes issues, serial and Parallel. An Agent commits
its work and ends its turn; it never runs `gh issue close` and never pushes. Its finishing commit
still names the issue with a closing keyword (`Closes #N`; a partial commit says `Refs #N`), because
that is how the Orchestrator tells finished work from partial work and how the dormant shell and
PowerShell backstops keep working.

An Orchestrator that closes MUST:

1. **Re-read before publishing.** Publish nothing for an issue the tracker already reports `CLOSED`;
   the fence (Lease) applies as before.
2. **Publish first.** Merge the head onto the current base and push it. A merge that conflicts or a
   push that cannot land publishes and closes nothing, restores base, keeps the branch, and emits
   `wrapper.issue.close_failed` with `stage` `publication` and a `reason`.
3. **Close only after publication lands**, as completed, with a comment linking the published
   commit. Verify the closure by re-reading the issue and retry a failed close once. Success emits
   `wrapper.issue.closed` (`issue`, `sha`, `shas`); a persistent failure emits
   `wrapper.issue.close_failed` with `stage` `tracker`, leaving the published issue open and reported.
4. **Count only its own closure** as a completion. A closure by anyone else is never one.
5. **Not emit `wrapper.auto_close`.** Replay and projections still read it from older traces and
   from the dormant paths.

In Parallel mode both Events are contribution-stamped. The dormant shell and PowerShell
Orchestrators are `waived_out_of_scope` for this fixture; the TUI helper only projects both Events.

## Lease (Python-only transport)

The **Lease** is the one-issue-one-Run claim ([ADR-0033](adr/0033-one-issue-one-run-lease.md)).

- **Shared:** record inspection and the pure Lease action decision (claim, fence, release,
  renew), pinned by `git-loopy/conformance/issue-lease.json`. Every path that claims that fixture
  honours them.
- **Python-only:** the ref transport that carries the Lease, its retry and its renewal. They stay
  Python-only until a dormant path resumes and takes up that work from its own backlog
  ([ADR-0091](adr/0091-a-dormant-path-stands-at-the-last-stable-family-release-carrying-its-owed-debt-frozen.md)).

This section changes no Contract version.

---

**See also:** [`docs/runners.md`](runners.md) (the operator-facing runner reference),
[ADR-0013](adr/0013-multi-language-runner-family.md) (the family decision),
[`GLOSSARY.md`](../GLOSSARY.md) (the glossary).
