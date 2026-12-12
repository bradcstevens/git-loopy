# Skill connections

Start with [`/ask`](../skills/ask/SKILL.md) to choose a workflow for a goal.
Use [`/next`](./next.md) to choose **one** action on work already in flight.
These are entry points, not two steps to run in sequence.

## From setup to shipping

| Gate | Action | What the next actor reads |
| --- | --- | --- |
| No repository configuration | Run [`/setup-git-loopy-skills`](./setup-git-loopy-skills.md). Choose the tracker, roles and domain layout, then approve the exact writes. Run `/github-repo-setup` separately if a new hosted repository is needed. | Instruction pointers and `docs/agents/{issue-tracker,triage-labels,domain}.md`. Setup alone neither installs skills nor enables the chain. |
| An idea needs decisions | Use `/grill-with-docs` in a repo or `/grill-me` outside one. Both use `/grilling`; the former also uses `/domain-modeling`. Choose `/wayfinder` for a decision map larger than one session. | Confirmed decisions, glossary entries and ADRs, plus any cited research or prototype. For a raw inbound request, `/triage` can produce the implementation brief instead. |
| Work needs several tickets | Use `/to-spec` in the interview context. Publish the decisions the Planner needs, without requiring it to reconstruct the conversation. | A spec URL or local path. It identifies a planning artifact, not an executable ticket. |
| The spec needs decomposition | Where the repository has tracker instructions, chain hook configuration, and a compatible `git-loopy` on `PATH`, run `git-loopy plan <spec>` in a fresh **interactive** Planner session. Otherwise use the `/to-tickets` fallback in the current context; a failed launch is not approval to publish through a different path. | Independently verifiable tickets with parent and blocking edges, routing roles, a task type and an explicit parallel-safety decision. Approve the graph before publication. On GitHub, use native issue relationships; locally, use the recorded paths and `Blocked by` references. |
| A ticket is unblocked | Invoke `/implement` yourself. It uses `/tdd` at pre-agreed seams. Use `/implement-spec` instead when intentionally coordinating the whole graph on one integration branch. | Full candidate SHA, the starting base, originating ticket or spec, and executed feedback loops. An individual ticket is not integrated just because an agent exited. |
| The candidate needs review | `/code-review` checks Standards and Spec against a fixed base. Review findings go back through `/implement`; a clean report applies to only the SHA reviewed. | Findings or a head-pinned clean review. A moved or resolved head needs its own review, even if the diff looks similar. |
| The candidate needs publishing | `/push` verifies the remote head and creates or updates the PR using `/pr`. If the remote diverged, return to `/implement` to reconcile and review the new head. | Published head, PR with closing references and validation evidence, and the remaining merge gate. A non-default branch push is not a merge. |
| Integrated work needs a release | The human may invoke `/release` under the target repository's policy. `/release-assessment` is a separate advisory reading interface, not an actuator. | A verified release or an advisory assessment, respectively. |

For GitLab, local Markdown, or a custom tracker, use the operations documented by setup.
Having a tracker document does not prove that the installed Planner supports it. The Copilot
chain's GitHub issue/PR and ledger paths are not the local Markdown fallback.

## How control crosses a boundary

| Edge | Contract |
| --- | --- |
| **Routes to** | Names the next owner and target. Honor its session boundary. A user-invoked skill is a recommendation for the human unless the caller explicitly reads its procedure. |
| **Runs inside** | A nested helper returns to its caller, which owns any evidence or successor. For example, `/implement` calls `/tdd`; its test work does not start another transition. |
| **Reads config from** | A consumer uses the artifact produced earlier: tracker rules, triage roles, domain paths, or model picks. |
| **Publishes to** | Evidence names completed work and its exact target. Post it after the durable artifact exists; an intent or a running process is not completion. |
| **Spawns** | `/next` reserves, starts and binds an in-session agent. This agent owns the transition, and records evidence on its ticket. That is different from a nested review or a detached handoff. |

The allowlisted chain routes are `/code-review`, `/research` and `/push`.
An allowlisted route still needs an AFK-safe gate and an accepted reservation; a HITL decision stays with
the user. `/implement` is user-invoked, even on a ready ticket. The `*-agent` carriers are separate
from the same-named skill personas. A recommendation already marked running must not be launched again.

`subagentStop` closes the bound spawn ledger row. `agentStop` requests re-entry to `/next` in the
launching session for its completed, unrouted batch; the following hook-active turn confirms it.
Neither a detached launch nor a portable summary participates in this hook protocol.

At a context boundary use `/handoff` for a **document** that travels to a different directory,
harness or person. Use `/ghcp-handoff` only for an explicitly requested **detached Copilot CLI
session**. Use the phase-boundary decision in `/next` for continuing, clearing, compacting or
delegating bounded work. A prototype may need a handoff in both directions.

## Skill inventory and dependencies

Links point to the installed procedure's source. Read only the row for the route you need.

### Entry points, planning and human decisions

| Skill | Required or conditional inputs | Artifact or next consumer |
| --- | --- | --- |
| [`ask`](../skills/ask/SKILL.md) | User's goal; reads the selected skill. No tracker query. | Workflow recommendation; `/next` instead for live state. |
| [`chief-of-staff`](../skills/chief-of-staff/SKILL.md) | Subagent tools, source pointers and an agreed wiki. Reads `/retro` for retrospectives; `/to-spec`, Planner or `/to-tickets`, and `/implement-spec` for multi-ticket work. | Bounded delegation, results and dated lessons; approvals stay with the parent. |
| [`domain-modeling`](../skills/domain-modeling/SKILL.md) | Domain layout from setup if configured, repository vocabulary and prior decisions. | Glossary, map and ADRs used by planning, implementation and explanation. |
| [`github-repo-setup`](../skills/github-repo-setup/SKILL.md) | Explicit repository, visibility, GitHub account and publish approval; Git and `gh`. | GitHub remote before configured issue tracker use; not a chain installer. |
| [`grill-me`](../skills/grill-me/SKILL.md) | `/grilling` and the human. | Decisions without local documentation. |
| [`grill-with-docs`](../skills/grill-with-docs/SKILL.md) | `/grilling` and `/domain-modeling`; tracker config if acting on a tracked target. | Decisions and domain docs for `/to-spec` or a small `/implement`; tracked evidence when applicable. |
| [`grilling`](../skills/grilling/SKILL.md) | Human answers and inspected facts; optional delegated fact lookup. | Empty decision frontier and confirmed understanding, returned to its caller. |
| [`loop-me`](../skills/loop-me/SKILL.md) | `/grilling` and the current workspace. | A spec for a recurring personal workflow; does not start a scheduled job. |
| [`next`](../skills/next/SKILL.md) | Live tracker, Git, config, worktrees and optional spawn ledger. Reads the selected skill's runtime. | One route, target and runtime, or one bound chain agent. |
| [`setup-git-loopy-skills`](../skills/setup-git-loopy-skills/SKILL.md) | Repo or workspace, installed-skill inventory, tracker and layout choices. | Confirmed tracker operations, label vocabulary and domain paths; probes reachability before claiming hosted setup. |
| [`to-questionnaire`](../skills/to-questionnaire/SKILL.md) | A decision that needs someone else's input. | A questionnaire; answers feed `/grill-with-docs` or `/to-spec`. |
| [`to-spec`](../skills/to-spec/SKILL.md) | Confirmed discussion, tracker config and label roles. | A durable spec and a Planner or `/to-tickets` handoff. |
| [`to-tickets`](../skills/to-tickets/SKILL.md) | Durable spec or agreed discussion, configured tracker and role labels. | A reviewed graph of tickets with exact IDs and edges for `/implement` or `/implement-spec`. |
| [`triage`](../skills/triage/SKILL.md) | Tracker and label roles, optionally `/grilling`, `/domain-modeling` or `/to-tickets`. | Agent-ready brief, needs-info decision, or decomposition of a planning artifact. |
| [`wayfinder`](../skills/wayfinder/SKILL.md) | Tracker relationships; `/grilling`, `/domain-modeling`, and `/research` or `/prototype` by ticket type. | A map of **decisions**, not build tickets. Feed settled decisions to `/to-spec`. |

### Delivery, review and codebase health

| Skill | Required or conditional inputs | Artifact or next consumer |
| --- | --- | --- |
| [`code-review`](../skills/code-review/SKILL.md) | Fixed point, candidate, standards and spec. Uses `next`'s bundled helper for a tracked clean-review receipt, and Microsoft reference skills for applicable changes. | Findings or clean evidence for a specific head; nested read-only review returns to the caller. |
| [`codebase-audit`](../skills/codebase-audit/SKILL.md) | Repository tree and its existing tools. No required skill. | Pre-push cleanup and audit findings; not a head-pinned `/code-review`. |
| [`codebase-design`](../skills/codebase-design/SKILL.md) | Module shape or test seam; no tracker needed for the vocabulary. | Design vocabulary and interface alternatives for `/tdd` and architecture work. |
| [`diagnosing-bugs`](../skills/diagnosing-bugs/SKILL.md) | A failing behavior and a reproducible feedback loop. | Reproduction, cause, fix and regression check; structural causes can feed `/improve-codebase-architecture`. |
| [`git-workflow-and-versioning`](../skills/git-workflow-and-versioning/SKILL.md) | Git and the project's checks and release conventions. | Branch, commit and versioning discipline; `/code-review` and `/release` are separate actions. |
| [`implement`](../skills/implement/SKILL.md) | A scoped brief and, for a ticket, holder and prerequisite checks that fit the tracker. Uses `/tdd` and `/code-review`. | Committed candidate and evidence for review and publication; no automatic spawn. |
| [`implement-spec`](../skills/implement-spec/SKILL.md) | Spec and ticket graph, owners' worktrees, `/tdd` implementers and final read-only `/code-review`. | Serialized, verified integration and per-ticket evidence. A failed merge does not unblock dependents. |
| [`improve-codebase-architecture`](../skills/improve-codebase-architecture/SKILL.md) | `/codebase-design`; `/grilling` and `/domain-modeling` after a candidate is picked. | Candidate report and design decision for planning, not an implementation. |
| [`narrow-react-prop-types`](../skills/narrow-react-prop-types/SKILL.md) | A React/TypeScript component's live callers and project checks. | Narrower prop types with preserved behavior for the implementation review. |
| [`pr`](../skills/pr/SKILL.md) | Diff, evidence, repository requirements. Called by `/push` for applicable PRs. | Summary, Evidence and Merge Danger sections; no publishing on its own. |
| [`prototype`](../skills/prototype/SKILL.md) | One design question, a reversible boundary and a cheap feedback path. | A runnable artifact cited in grilling, wayfinder or the build ticket; not production code. |
| [`push`](../skills/push/SKILL.md) | Intended changes, validation, destination and `/pr` for a GitHub PR; exact review head when routing from review. | Verified remote head and PR. Reconcile divergence with `/implement`, not force-push. |
| [`release`](../skills/release/SKILL.md) | Completed, integrated work and repository versioning, checks and publication rules. | Release evidence; not triggered by `/push`. |
| [`release-assessment`](../skills/release-assessment/SKILL.md) | Immutable review packet in Copilot App. | Read-only advice; does not call `/release` or write tracker state. |
| [`sync-branches`](../skills/sync-branches/SKILL.md) | Git, GitHub and branch ownership/state. | Verified sync and safe pruning; conflicts go to `/implement`, not unattended rewriting. |
| [`tdd`](../skills/tdd/SKILL.md) | Agreed test seam and a red signal; `/codebase-design` when the interface shape is uncertain. | Focused red/green evidence for the implementer and reviewers. |

### Agent and tool support

| Skill | Required or conditional inputs | Artifact or next consumer |
| --- | --- | --- |
| [`create-readme`](../skills/create-readme/SKILL.md) | Project entry points and conventions. | Project README; does not operate the skill catalog generator. |
| [`design-control-loop`](../skills/design-control-loop/SKILL.md) | Set point and human steering via `/grilling` and `/domain-modeling`; GitHub and Copilot CLI for activation. | Sensor, controller, actuator and scheduled workflow design. An actuator needs chosen trackable routes and explicit activation. |
| [`ghcp-handoff`](../skills/ghcp-handoff/SKILL.md) | Conversation summary, a suitable working directory, Copilot CLI and authorized detachment. | Verified new session name and resume instructions; no watcher or implicit chain spawn. |
| [`handoff`](../skills/handoff/SKILL.md) | Conversation and durable context pointers. | Timestamped portable document; no launch or tracker mutation. |
| [`jev-ultrafast`](../skills/jev-ultrafast/SKILL.md) | Jev checkout, existing Python environment, Edge and provider configuration. | Goal-driven browser evidence; `/model-scorecard` uses it to verify leaderboard rows. |
| [`mermaid-diagrams`](../skills/mermaid-diagrams/SKILL.md) | Source data and a Mermaid renderer only if rendering is necessary. | Mermaid source for a document, diagram or PR. |
| [`model-scorecard`](../skills/model-scorecard/SKILL.md) | `/jev-ultrafast`, licensed harness listings, logs and the scorecard's role map. | Role picks, generated skill headers and personas; built-in settings are advice until `/set-task-models` applies them. |
| [`perfect-docs`](../skills/perfect-docs/SKILL.md) | Library exports, concepts, examples and existing URLs; reads its own references by docs section. | Source-checked documentation and redirects. Use `/create-readme` for a project README, not as a site substitute. |
| [`playwright-cli`](../skills/playwright-cli/SKILL.md) | The `playwright-cli` executable from `@playwright/cli`, a browser and permission to interact. | Targeted snapshots and web checks; independent of Jev. |
| [`research`](../skills/research/SKILL.md) | Primary sources and a fresh research agent; Microsoft reference skills for Microsoft questions. | Cited findings for `/grill-with-docs`, `/wayfinder` or the current work. |
| [`retro`](../skills/retro/SKILL.md) | A session record and `/writing-for-agents`. | Approved environment and process improvements, rather than product work. |
| [`set-task-models`](../skills/set-task-models/SKILL.md) | Current licensed model listings, research, and `/model-scorecard` role and context data for projecting skills. | Reviewed decision and scoped Copilot/git-loopy configuration; `research-only` does not apply it. |
| [`show-me`](../skills/show-me/SKILL.md) | Current question and domain vocabulary when available. | A focused visual explanation, not a delivery transition. |
| [`software-factory`](../skills/software-factory/SKILL.md) | Desired tasks, triggers and service boundaries; bundled service references. | Factory design vocabulary; use `/design-control-loop` for a specific runnable control loop. |
| [`sync-model-roster`](../skills/sync-model-roster/SKILL.md) | Authenticated SDK/CLI evidence and one approved git-loopy config scope. | Pinned roster and compatible config; not a scorecard refresh. |
| [`teach`](../skills/teach/SKILL.md) | User learning goal and workspace records. | Persistent lessons, resources and learning records. |
| [`wait-what`](../skills/wait-what/SKILL.md) | The message that did not land and the applicable glossary. | A clearer explanation in the current conversation. |
| [`wizard`](../skills/wizard/SKILL.md) | A genuinely human-only step, verified instructions and agreed inputs. | Interactive script and its evidence; the user performs the step. |
| [`writing-for-agents`](../skills/writing-for-agents/SKILL.md) | The agent-facing document and its invocation conditions. | Precise context pointers and completion criteria; `/retro` uses these when improving guidance. |

### Microsoft tools

| Skill | Required or conditional inputs | Artifact or next consumer |
| --- | --- | --- |
| [`microsoft-docs`](../skills/microsoft-docs/SKILL.md) | Microsoft Learn MCP or the configured `mslearn` CLI fallback. | Official concepts, limits and procedures for research and review. |
| [`microsoft-code-reference`](../skills/microsoft-code-reference/SKILL.md) | Microsoft Learn MCP or `mslearn`, plus the actual SDK and version. | Verified API signature and example for implementation, research or review. |
| [`microsoft-foundry`](../skills/microsoft-foundry/SKILL.md) | Azure MCP `foundry` discovery, Azure access and the selected bundled procedure. | Resource, project, model or agent workflow. Its `deploy-model` router is bundled; `/microsoft-docs` is not a substitute for discovery. |
| [`deploy-model`](../skills/microsoft-foundry/models/deploy-model/SKILL.md) | Confirmed Foundry project and deployment intent. | Routes to `preset`, `customize` or `capacity`. |
| [`preset`](../skills/microsoft-foundry/models/deploy-model/preset/SKILL.md) | Authenticated Azure CLI, target project and preset choices. | Quick deployment; capacity or customization when defaults do not fit. |
| [`customize`](../skills/microsoft-foundry/models/deploy-model/customize/SKILL.md) | Azure CLI, confirmed project and guided deployment choices. | Deployment at the chosen version, SKU, capacity and safety policy. |
| [`capacity`](../skills/microsoft-foundry/models/deploy-model/capacity/SKILL.md) | Azure CLI and model/project criteria. | Capacity options. Confirm the target before handing off to `preset` or `customize`. |

## Verification

Use `scripts/validate-skills.sh` for offline skill, model projection, planning, chain and
publication contract checks, and `node scripts/build-readme.mjs --check` for the generated
index. A fixture can verify config and artifact handoffs without a real tracker or live agent
launch. It cannot prove a particular model will follow a prompt or that a deployment credential
works.
