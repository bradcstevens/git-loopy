![git-loopy — PRDs in. Issues out. Loops run.](assets/RepoHeader_01.png)

**git-loopy** is a framework for encoding your engineering knowledge into
repeatable workflows — and then running them, autonomously, against your issue
tracker, your repository, and your own feedback loops.

## Intro to Loop Engineering

**Loop engineering** is the practice of turning what a skilled engineer knows —
how work is shaped, sliced, built, verified, reviewed, and shipped — into a
system that executes that knowledge the same way every time. Humans keep intent,
domain language, acceptance criteria, guardrails, and final judgment. The
workflow keeps execution.

This matters because the leverage point has moved. The scarce skill is no longer
producing every line by hand; it is designing a system in which an agent can make
small, verifiable moves without drifting from the goal. A workflow you can trust
runs tens, hundreds, or thousands of times and compounds. A one-off agent
conversation ends when the terminal closes, and takes everything it learned with
it.

That is **meta-engineering**: engineers move up a level, from editing the
application to building — and improving — the system that repeatedly builds and
operates it. The software development lifecycle does not disappear at that level.
Planning, review, testing, isolation, integration, and release still hold; what
changes is who performs each step.

### Three actors, one workflow

Every step in a git-loopy workflow is owned by exactly one actor, chosen on
purpose:

| Actor | Owns | Why |
| --- | --- | --- |
| **Engineers** | Intent, domain language, issue slicing, acceptance criteria, final judgment | Accountable and reliable, but scarce and expensive |
| **Agents** | Reasoning, implementation, and flexible knowledge work | Capable, but probabilistic and token-hungry — they need guardrails |
| **Code** | Routing, state changes, validation, gates, accounting | Fast, repeatable, testable, and free of model cost |

The design rule follows directly: when a step can be made deterministic, code
owns it. An agent that can be told "the linter failed, here is the output" beats
an agent asked to double-check its own work.

> [!NOTE]
> An army of agents and subagents is not the goal. Sprawl burns tokens, hides
> intent, multiplies the ways poor output reaches your branch, and leaves you
> nothing durable to improve. git-loopy spends an agent where judgment is
> genuinely required and deterministic code everywhere else.

## What is git-loopy?

**git-loopy** is a GitHub Copilot SDK framework that runs the encoded workflow:
it turns well-shaped issues into bounded, observable, autonomous delivery. It
orchestrates a **Runner family** around one shared **Wrapper contract**. The
Python Orchestrator is the active reference path across Linux, macOS, and
Windows. See the [Runner family guide](docs/runners.md) for the status of the
retained shell and PowerShell paths and the planned Rust Orchestrator.

Models produce code quickly, but an unstructured prompt-to-code process loses
intent, overruns useful context, and hides whether the result is actually good.
git-loopy makes that work explicit and reviewable: durable domain language,
acceptance-tested issues, one Active issue per Iteration, your repository's own
feedback loops as the gate, progress accounting, strikes, Checkpoints, pushed
commits, and human judgment at the end.

```mermaid
flowchart LR
    Engineer["Loop engineer<br/>intent, guardrails, judgment"]
    Skills["Skills<br/>shape, slice, verify"]
    Tracker["Issue tracker<br/>spec and ready-for-agent issues"]
    Runner["git-loopy Runner family<br/>repeatable autonomous Iterations"]
    Repo["Repository<br/>validated commits and closed issues"]

    Engineer --> Skills --> Tracker --> Runner --> Repo --> Engineer
    Runner -. "Dashboard and Summary" .-> Engineer
```

### From one loop to a software factory

A software factory is not one universal agent loop. It is a portfolio of
specialized workflows, selected by task type, risk, urgency, and price. git-loopy
gets you there one rung at a time — every capability below is optional until the
work needs it.

| Capability | What it gives you | Reference |
| --- | --- | --- |
| **Issue-driven Iterations** | One Active issue per Iteration, a fresh context each time, and durable state in commits and tracker history | [concepts](docs/concepts.md), [wrapper contract](docs/wrapper-contract.md) |
| **Your feedback loops as the gate** | The loops declared in `AGENTS.md` — lint, tests, builds — are what a change must survive, run by code and returned to the agent as evidence | [`AGENTS.md`](AGENTS.md) |
| **Task-type routing** | Seven recognized task types have configurable model-and-effort routes. In current source, only execution Task types run; a ready issue typed `planning` or `review` is reported as a Pool exclusion | [customization](docs/customization.md), [task-type exclusions](docs/adr/0088-only-execution-task-types-run-and-a-planning-or-review-typed-issue-is-a-pool-exclusion.md) |
| **Measured routing** *(in progress)* | Routes calibrated from what Runs actually cost and deliver, rather than from a static opinion | [ADR-0027](docs/adr/0027-routing-is-calibrated-by-measurement.md) |
| **Named Planner** *(current source)* | `git-loopy plan` launches the catalog-defined Planner profile in the loop engineer's own Copilot CLI, outside a Run and without approving its proposed ticket graph | [planning command](git-loopy/python/README.md#planning-git-loopy-plan), [ADR-0087](docs/adr/0087-the-planner-is-generated-from-the-pin-and-launched-into-the-loop-engineers-harness.md) |
| **Task-specific Agent profiles** *(current source)* | Installed profiles bind execution work to its Required and Permitted Skills; Reviewer sessions are read-only, and planning stays outside Runs | [Skill policy](docs/skill-policy.md), [ADR-0078](docs/adr/0078-one-agent-profile-per-task-type.md) |
| **Parallel Lanes** *(current source)* | Issue-clone-isolated Lanes work several `parallel-safe` issues at once, with a serialized, bounded-green Integration stage. A Run with no Lane work uses the serial Iteration driver and says so | [parallel mode](docs/parallel-mode.md) |
| **Copilot Sandbox** *(current source)* | The Python Run honors Copilot's effective Sandbox policy and refuses when required enforcement is unavailable | [Local Copilot Sandbox](docs/parallel-mode.md#local-copilot-sandbox), [ADR-0093](docs/adr/0093-agents-work-in-copilots-sandbox-and-a-run-may-reside-remotely.md) |
| **Live interface** | Per-Iteration activity, context fill, observed tokens, and billed cost while the Run is happening — via the shared `git-loopy-tui` helper on a terminal, or the line printer everywhere else | [runners](docs/runners.md) |
| **Closed-world Skill policy** | Exactly the Skills a Run may load — no ambient context bloat from whatever is installed on the host | [skill policy](docs/skill-policy.md) |

## Get started

**Prerequisites:** `git`, the [`copilot` CLI](https://github.com/github/copilot-cli),
[`gh`](https://cli.github.com) signed in, Python **≥ 3.11**, and
[`uv`](https://docs.astral.sh/uv/). Full list in
[`docs/skills-setup.md`](docs/skills-setup.md#prerequisites).

```bash
# Install v0.11.3 once, user-global.
uv tool install "git+https://github.com/bradcstevens/git-loopy@v0.11.3#subdirectory=git-loopy/python"

# In the repository you want it to work on:
cd ~/code/my-project

# First-run setup: scope, model + reasoning effort, Skill policy, config.toml.
git-loopy init

# Start a Run.
git-loopy
```

Release `v0.11.3` includes the named Planner, activated Agent profiles,
Issue-clone Lanes, and Copilot Sandbox support. The command needs the
published tag; before Publication, use `v0.11.2` for the previous stable Release.

The terminal interface is included in the base installation. An older install
command that names the removed `[tui]` extra still succeeds, but your package
manager warns that the extra does not exist; omit it.

On a terminal, a Run detaches its worker and a client attaches to it — the
shared `git-loopy-tui` helper when one is available, otherwise the line
printer. Closing the terminal, or killing that client, does not stop the
Run; attaching again is the same operation. A non-terminal Run prints with
the line printer and never spawns a client. A Dashboard fault is not a Run
event: `wrapper.dashboard.fault` and exit code 3 are retired.

Useful variations:

```bash
git-loopy 50                      # cap the Run at 50 Iterations
git-loopy --model claude-sonnet-5.5   # override the model for this Run
git-loopy config list             # the effective settings a Run would use
```

> [!IMPORTANT]
> git-loopy gates every change on the feedback loops your repository declares in
> its `AGENTS.md` table. A repository that declares no runnable loop cannot be
> gated, and autonomous work has nothing to prove itself against. Declare the
> commands you already trust before your first Run.

Python is required for the current active Release; see the
[Runner family status](docs/runners.md) for the retained paths.

### Installation identity and channels

The command above installs **v0.11.3**. Its installation identity is
`git-loopy 0.11.3`: `git-loopy --version`
and `wrapper.run.start` report that exact Release version.

To install another named, published Release, replace the tag with the Release
you want. For example, this installs the published **v0.8.0 Release**:

```bash
uv tool install "git+https://github.com/bradcstevens/git-loopy@v0.8.0#subdirectory=git-loopy/python"
```

An unreleased commit is an explicit **Edge install**, not a Release install.
Pin the full commit SHA deliberately and identify that installation by its SHA;
do not treat its source `VERSION` output as proof of Release identity:

```bash
uv tool install "git+https://github.com/bradcstevens/git-loopy@<unreleased-commit-sha>#subdirectory=git-loopy/python"
```

Once installed, `git-loopy upgrade` moves between Releases for you: it resolves
the newest published Release (or the one `--to` names, or the ref `--edge`
names), requires an explicit or recorded global keep-or-migrate routing choice,
hands the move to the **Install channel** that placed the artifact it is
running from, and then runs `git-loopy update --routing`. Unattended use without
a recorded choice must supply `--routing keep` or `--routing migrate`; Config
is saved only after the installed Runner's readiness checks pass. A channel it cannot prove, or
cannot pin to one Release, changes nothing and prints the exact command instead
— see
[moving between Releases](git-loopy/python/README.md#moving-between-releases-git-loopy-upgrade).

A local Python Run with saved Config also refuses before work until a routing choice
is supplied or recorded. Use `git-loopy update --routing keep` or
`git-loopy update --routing migrate` with `--project`/`--global`, or select
`--route-policy static`/`dynamic` for one Run. Config is not rewritten by a Run;
retained Static work needs no leaderboard access even when Dynamic prerequisites
are missing; uncovered Dynamic work is refused, not run on a fallback.
Non-local activation remains deferred,
so unselected GitHub Actions Runs retain their legacy path.

Separately, Dynamic routing is the default for unpinned Python-local work. A
fresh `git-loopy init --yes` records `route_policy = "dynamic"` without Static
rows, and the Run that follows refuses until `git-loopy init --routing migrate`
collects the Dynamic limits. A local Run with no Config and no named policy
refuses before work instead of taking the legacy path; naming
`--route-policy unselected` keeps that path for one Run. Shell and PowerShell
routing remain deferred, and this does not imply Subagent or Integration routing.
See [routing migration](git-loopy/python/README.md#explicit-routing-migration).

`git-loopy uninstall` takes the same installation back off the machine through
the same proven channel, together with the global config-home, the installed
Skill catalog and the TUI helper. It prints the whole plan and waits for you to
confirm it. Your repositories are never edited: tracked project files and Run
logs are reported and kept unless you ask for them with `--all` — see
[removing an installation](git-loopy/python/README.md#removing-a-machine-local-installation-git-loopy-uninstall).

## The skills and their purpose

These skills are small, composable disciplines rather than one monolithic
process. Use only the skills the work needs; run `/setup-git-loopy-skills` once
before the rest.

`bradcstevens/git-loopy` is the sole authoring home of the **Skills project**
([ADR-0109](docs/adr/0109-git-loopy-owns-the-skills-project.md)) — every skill
below links to its source directory under [`skills/`](skills), and the full
Skill reference index lives in [`docs/skills/README.md`](docs/skills/README.md).
Each Python Runner build captures one verified **Catalog snapshot**
(`<release-version>+sha256:<digest>`) of these public Skills, the seven Agent
profiles, and both MIT notices; `git-loopy init`, `git-loopy update`,
`git-loopy doctor --apply`, `git-loopy plan`, and every Run install and verify
that snapshot in git-loopy's own config home without fetching a separate
catalog repository. That **installed catalog** is the only Skill source
git-loopy reads directly for a Run and wins any name clash, while other
Copilot-discovered personal or plugin names remain selectable when permitted by
the **Skill policy** and profile ([ADR-0025](docs/adr/0025-installed-skill-catalog.md),
[ADR-0109](docs/adr/0109-git-loopy-owns-the-skills-project.md)). For a
**Standalone installation** in Copilot CLI or another agent client without
installing git-loopy, install directly from published `main` with the `skills`
CLI — see [`docs/skills-setup.md`](docs/skills-setup.md#13-also-give-copilot-cli-the-slash-commands).

### Shape intent and gather evidence

| Skill | Purpose |
| --- | --- |
| [`/ask`](https://github.com/bradcstevens/git-loopy/tree/main/skills/ask) | Choose a Skill or workflow for the work you want to do. |
| [`/grill-me`](https://github.com/bradcstevens/git-loopy/tree/main/skills/grill-me) | Interview a human until a general plan or design has no hidden decision branches. |
| [`/grill-with-docs`](https://github.com/bradcstevens/git-loopy/tree/main/skills/grill-with-docs) | Grill a repository change while sharpening `GLOSSARY.md` and recording non-obvious decisions in ADRs. |
| [`/grilling`](https://github.com/bradcstevens/git-loopy/tree/main/skills/grilling) | Supply the reusable interview discipline behind the grilling workflows. |
| [`/wayfinder`](https://github.com/bradcstevens/git-loopy/tree/main/skills/wayfinder) | Map work too large or unclear for one planning session into linked investigation tickets. |
| [`/research`](https://github.com/bradcstevens/git-loopy/tree/main/skills/research) | Resolve factual uncertainty from high-trust primary sources and save cited findings in the repository. |
| [`/prototype`](https://github.com/bradcstevens/git-loopy/tree/main/skills/prototype) | Build a throwaway logic or UI artifact when a runnable answer is cheaper than more discussion. |
| [`/domain-modeling`](https://github.com/bradcstevens/git-loopy/tree/main/skills/domain-modeling) | Sharpen the project's shared language and capture architectural decisions. |
| [`/handoff`](https://github.com/bradcstevens/git-loopy/tree/main/skills/handoff) | Write a portable context document for a different session; it does not launch that session. |
| [`/ghcp-handoff`](https://github.com/bradcstevens/git-loopy/tree/main/skills/ghcp-handoff) | Hand the conversation to a fresh background agent that can continue the work. |
| [`/loop-me`](https://github.com/bradcstevens/git-loopy/tree/main/skills/loop-me) | Grill an operator into workflow specs for the automation they want this workspace to run. |
| [`/wait-what`](https://github.com/bradcstevens/git-loopy/tree/main/skills/wait-what) | Ask for a re-pitch, in plain language and the project's own vocabulary, when an explanation did not land. |
| [`/to-questionnaire`](https://github.com/bradcstevens/git-loopy/tree/main/skills/to-questionnaire) | Turn unresolved decisions into a questionnaire for the person who can answer them. |
| [`/mermaid-diagrams`](https://github.com/bradcstevens/git-loopy/tree/main/skills/mermaid-diagrams) | Draw software diagrams — flow, sequence, class, ERD, C4, state — in Mermaid syntax. |
| [`/show-me`](https://github.com/bradcstevens/git-loopy/tree/main/skills/show-me) | Explain the current topic with concise diagrams, code-shape sketches, or focused HTML artifacts. |
| [`/model-roster`](https://github.com/bradcstevens/git-loopy/tree/main/skills/model-roster) | Audit or repair the SDK-pinned roster and its mirrors. Change Config only for explicitly requested values in one scope. |

### Turn intent into delivered work

| Skill | Purpose |
| --- | --- |
| [`/to-spec`](https://github.com/bradcstevens/git-loopy/tree/main/skills/to-spec) | Synthesize the agreed destination into a durable spec on the configured issue tracker. |
| [`/to-tickets`](https://github.com/bradcstevens/git-loopy/tree/main/skills/to-tickets) | Slice a plan or spec into dependency-aware tracer-bullet tickets sized for focused execution. |
| [`/triage`](https://github.com/bradcstevens/git-loopy/tree/main/skills/triage) | Verify issue readiness and move executable work into the `ready-for-agent` Pool. |
| [`/implement`](https://github.com/bradcstevens/git-loopy/tree/main/skills/implement) | Implement a human-selected spec or ticket, or resolve an active Git conflict. Commit and review the resulting change. |
| [`/implement-spec`](https://github.com/bradcstevens/git-loopy/tree/main/skills/implement-spec) | Coordinate a spec's ticket graph through worktree-isolated implementers onto one integration branch. |
| [`/chief-of-staff`](https://github.com/bradcstevens/git-loopy/tree/main/skills/chief-of-staff) | Delegate work to fresh agents and record dated findings in a wiki. |
| [`/tdd`](https://github.com/bradcstevens/git-loopy/tree/main/skills/tdd) | Build one behavior at a time with a red-to-green vertical slice at a public seam. |
| [`/diagnosing-bugs`](https://github.com/bradcstevens/git-loopy/tree/main/skills/diagnosing-bugs) | Reproduce, minimize, hypothesize, instrument, fix, and regression-test a difficult bug. |
| [`/codebase-design`](https://github.com/bradcstevens/git-loopy/tree/main/skills/codebase-design) | Design deep modules with small interfaces at clean, testable seams. |
| [`/improve-codebase-architecture`](https://github.com/bradcstevens/git-loopy/tree/main/skills/improve-codebase-architecture) | Find module-deepening opportunities and grill through a selected architectural change. |
| [`/code-review`](https://github.com/bradcstevens/git-loopy/tree/main/skills/code-review) | Review a diff in fresh contexts against both repository standards and the originating spec. |
| [`/pr`](https://github.com/bradcstevens/git-loopy/tree/main/skills/pr) | Write a pull-request body that explains the change and its review context. |
| [`/push`](https://github.com/bradcstevens/git-loopy/tree/main/skills/push) | Publish finished work: stage the intended changes, commit, push, and open a pull request when one is needed. |
| [`/sync-branch`](https://github.com/bradcstevens/git-loopy/tree/main/skills/sync-branch) | Interactively synchronize the current branch with its upstream, preserving local changes and commits. |
| [`/git-workflow-and-versioning`](https://github.com/bradcstevens/git-loopy/tree/main/skills/git-workflow-and-versioning) | Manage branches, commits, pull requests, and Release versions. |

### Set up and extend the workflow

| Skill | Purpose |
| --- | --- |
| [`/setup-git-loopy-skills`](https://github.com/bradcstevens/git-loopy/tree/main/skills/setup-git-loopy-skills) | Configure the repository's issue tracker, triage labels, and domain-document layout. |
| [`/github-repo-setup`](https://github.com/bradcstevens/git-loopy/tree/main/skills/github-repo-setup) | Scaffold a project and publish its initial GitHub repository. |
| [`/software-factory`](https://github.com/bradcstevens/git-loopy/tree/main/skills/software-factory) | Design the work an automated development system handles and the services it needs. |
| [`/perfect-docs`](https://github.com/bradcstevens/git-loopy/tree/main/skills/perfect-docs) | Structure and validate a library's documentation site. |
| [`/model-routing`](https://github.com/bradcstevens/git-loopy/tree/main/skills/model-routing) | Set the git-loopy run-wide default, seven Task routes and Copilot built-in choices. Use `refresh` to update the roster, scorecard, Skill headers, agents and runtime settings together. |
| [`/model-scorecard`](https://github.com/bradcstevens/git-loopy/tree/main/skills/model-scorecard) | Match authenticated Copilot listings to public measurements. Recommend a run-wide default per context tier, rank supported choices by role and report gaps. |
| [`/wizard`](https://github.com/bradcstevens/git-loopy/tree/main/skills/wizard) | Generate an interactive bash wizard for a manual procedure only a human can carry out. |
| [`/teach`](https://github.com/bradcstevens/git-loopy/tree/main/skills/teach) | Teach a concept over multiple sessions using the repository as a stateful workspace. |
| [`/writing-for-agents`](https://github.com/bradcstevens/git-loopy/tree/main/skills/writing-for-agents) | Write documents agents read — skills, `AGENTS.md`, and their siblings. |
| [`/retro`](https://github.com/bradcstevens/git-loopy/tree/main/skills/retro) | Review a coding session with the user and suggest improvements to the agent's environment. |
| [`/playwright-cli`](https://github.com/bradcstevens/git-loopy/tree/main/skills/playwright-cli) | Exercise browser behavior, capture screenshots, and automate web interactions. |
| [`/microsoft-docs`](https://github.com/bradcstevens/git-loopy/tree/main/skills/microsoft-docs) | Ground Microsoft technology questions in official documentation. |
| [`/microsoft-code-reference`](https://github.com/bradcstevens/git-loopy/tree/main/skills/microsoft-code-reference) | Look up Microsoft API references and verify SDK code against working samples. |
| [`/microsoft-foundry`](https://github.com/bradcstevens/git-loopy/tree/main/skills/microsoft-foundry) | Deploy, evaluate, optimize, and operate Microsoft Foundry agents. |

The GitHub Copilot CLI marketplace carries additional skills for work outside
this catalog; `npx skills find <query>` searches it.

Release publication follows the [project's Promotion procedure](docs/releases/README.md#release-target-and-promotion).
The [Release assessment service](docs/release-assessment.md) remains available
outside Runs. For catalog retirements and saved policy repair, see
[catalog upgrade guidance](docs/skill-catalog-source.md#upgrading-existing-policies).

## The complete workflow, start to finish

> With `v0.11.2`, invoke `/to-tickets` directly in Copilot instead of Step 4;
> issue binding at Pickup is already present. The named Planner and
> task-specific Agent sessions are shipped in `v0.11.3`.

1. **Start with the vague idea.** Use `/grill-with-docs` for repository or domain
   work and `/grill-me` for a general plan. When the answers live in someone
   else's head, `/to-questionnaire` pulls them out in one pass. If planning
   itself is too large for one useful context, use `/wayfinder` to turn the fog
   into a shared map of investigation tickets.
2. **Buy evidence where discussion is not enough.** Use `/research` for factual
   questions and `/prototype` for behavior or visual questions. Feed the evidence
   back into the grill instead of guessing.
3. **Record the destination.** Keep the shared vocabulary in `GLOSSARY.md` (or
   context glossaries reached through `GLOSSARY-MAP.md`), record
   consequential decisions in `docs/adr/`, and run `/to-spec` once the human and
   agent agree on the outcome.
4. **Create the route.** Pass the published spec to `git-loopy plan <spec>` to
   draft small vertical slices with explicit acceptance criteria and blocking
   edges. Each ticket should fit inside one focused execution context; the
   proposed graph still needs the Loop engineer's approval.
5. **Open the execution gate.** `/triage` checks that a ticket is actionable and
   applies `ready-for-agent`. That label is an explicit human decision, not a
   guess made by the runner.
6. **Start the Run.** Launch `git-loopy`. At the start of an Iteration, the
   Orchestrator collects the current Pool and binds one eligible issue before
   opening its task-specific Agent session.
7. **Complete one Iteration.** The Agent reads the issue and domain docs, works
   in vertical slices, and runs the repository's feedback loops. It commits
   with a close keyword and closes the issue. The Orchestrator captures leftover
   work in a Checkpoint when necessary, pushes new commits, updates the live
   interface and Summary, and charges the issue a Strike whenever its session
   reaches an ending: no progress, a timeout or crash, no more tasks, or a
   content filter. In the Python Runner, a session a terminal account refusal
   ended charges none: the Run stops or pauses instead.
8. **Repeat, then judge.** The next Iteration receives a fresh Pool and context.
   An issue whose sessions keep ending badly is skipped once it holds
   its configured Strikes; the Run stops when work is exhausted, the configured
   limit is reached, every remaining issue has been skipped, or an account refusal ends it. The loop engineer reviews the pushed result against
   the spec and repository standards, accepts it, reopens it, or creates a new
   sliced issue. Closed issues and commits preserve the state between Iterations.
9. **Improve the workflow, not just the code.** Every red gate, wasted Iteration,
   and mis-routed task is evidence about the system. Fixing it there is what makes
   the next hundred Runs cheaper — the meta-engineering step that a one-off
   conversation never offers.

```mermaid
flowchart TD
    Idea["Vague idea"] --> Scope{"Fits one planning context?"}
    Scope -- "No" --> Wayfinder["/wayfinder<br/>investigation map"]
    Scope -- "Yes" --> Grill["/grill-with-docs or /grill-me"]
    Wayfinder --> Evidence{"Need more evidence?"}
    Grill --> Evidence
    Evidence -- "Primary-source facts" --> Research["/research"] --> Agreed["Shared understanding"]
    Evidence -- "Runnable answer" --> Prototype["/prototype"] --> Agreed
    Evidence -- "No" --> Agreed
    Agreed --> Spec["/to-spec<br/>durable destination"]
    Spec --> Tickets["git-loopy plan<br/>/to-tickets: vertical slices and dependencies"]
    Tickets --> Triage["/triage<br/>ready-for-agent"]
    Triage --> Pool["Issue Pool"]

    subgraph Iteration["One git-loopy Iteration"]
        Collect["Collect the Pool"] --> Bind["Bind one eligible issue<br/>at Pickup"]
        Bind --> Execute["Open its task-specific Agent<br/>execute one vertical slice"]
        Execute --> Verify["Run feedback loops"]
        Verify --> Close["Commit with close keyword<br/>close the issue"]
        Close --> Account["Checkpoint if needed<br/>push and account for progress"]
    end

    Pool --> Collect
    Account --> Continue{"More ready work<br/>not yet skipped?"}
    Continue -- "Yes" --> Collect
    Continue -- "No" --> Review["Loop engineer review<br/>spec and standards"]
    Review --> Value["Accepted value<br/>or a new sliced issue"]
    Value -. "evidence about the system" .-> Improve["Improve the workflow"]
    Improve -. "cheaper next hundred Runs" .-> Pool
```

## Documentation

| Guide | What it covers |
| --- | --- |
| [Workflow](docs/workflow.md) | The full path from vague idea to accepted value |
| [Concepts](docs/concepts.md) | The context model behind small issues and fresh Iterations |
| [Wrapper contract](docs/wrapper-contract.md) | The behavior every Orchestrator must implement |
| [Runner family](docs/runners.md) | The active Python path and the dormant [shell](git-loopy/shell/README.md) and [PowerShell](git-loopy/powershell/README.md) baselines |
| [Installation lifecycle](git-loopy/python/README.md#installation-lifecycle) | Choosing Python Runner `update`, `upgrade`, or `uninstall` and their safeguards |
| [Parallel mode](docs/parallel-mode.md) | Lanes, `parallel-safe`, and the Integration stage |
| [Skill policy](docs/skill-policy.md) | The closed world of Skills a Run may load |
| [Skills setup](docs/skills-setup.md) | Prerequisites and installing the skill catalog |
| [Skills guides](docs/skills/README.md) | Per-Skill guides, standalone installation, and contributor tooling |
| [Customization](docs/customization.md) | Prompt, config, routing, and repository-specific defaults |
| [Decision records](docs/adr/) | Why the system is built the way it is (archived Skills history in [`docs/skills/adr/`](docs/skills/adr/)) |

## Acknowledgments

git-loopy's skill-driven workflow was inspired by [Matt Pocock's work on agent
skills](https://github.com/mattpocock/skills). Several of his skills form the foundation
of the shape, slice, implement, and review workflow that this project builds into
a repeatable loop.

Licensed under the [MIT License](LICENSE), which retains both copyright notices
and the attribution to [`mattpocock/skills`](https://github.com/mattpocock/skills).
