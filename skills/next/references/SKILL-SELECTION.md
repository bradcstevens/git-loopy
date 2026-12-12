# Skill selection

Use the route table in `SKILL.md` for engineering work. This reference resolves
wrapper choices and standalone requests; return one recommendation through the
same runtime, context, and output steps.

## Interview wrappers

Choose `/grill-with-docs` in a working directory: its interview retains domain
language in `GLOSSARY.md` and decisions in ADRs. Choose `/grill-me` without a
repository: the interview is stateless. Both run `/grilling`; recommend that
primitive directly only when the user wants the interview without either wrapper.

## Build scope

A multi-session build needs `/to-spec` and decomposition before `/implement`.
Use the main skill's **Decomposition handoff**: a fresh `git-loopy plan <spec>`
when its configuration-and-PATH check passes, otherwise `/to-tickets`.
Tickets carry their blocking edges and are worked blockers-first; each
implementation starts from its self-contained ticket in fresh context.
For a whole spec whose tickets already exist, recommend `/implement-spec` (HITL)
when the user wants to orchestrate the ready frontier on one integration branch
rather than drive `/implement` per ticket. A small, agreed change can go straight
to `/implement` (HITL) in the current context; the human invokes it.

Keep interview, spec, and ticket synthesis together while the next phase fits
the remaining smart zone. At a phase boundary where it no longer fits, apply
`PHASE-BOUNDARIES.md`; its ordered tree owns the context transition.

## Standalone branches

| Desired outcome | Recommend | Scope |
| --- | --- | --- |
| Design and build a recurring agentic loop to move a codebase property toward a target | `/design-control-loop` | Interview on the set point and scope, then build and validate the locally runnable loop and its workflow. |
| Build a whole published spec in one run, its ticket frontier in parallel on one integration branch | `/implement-spec` | User-invoked alternative to ticket-by-ticket `/implement`; ends with `/code-review` of the integration branch. |
| Publish reviewed work or write its pull request body | `/push` | Reaches `/pr` internally for the summary visual, before/after evidence, and merge danger; do not route directly to `/pr`. |
| Look back at a session for improvements to the agent's environment | `/retro` | Navigation, automated checks, coding standards, steering files, tool economy, and information access; user-invoked. |
| Carry context to a new harness, directory, colleague, or mid-phase side task | `/handoff` | Write a portable file, not a background launch; user-invoked. Apply the ordered phase-boundary tree before a context transition. |
| Start a fresh background session that must outlive this session | `/ghcp-handoff` | User-invoked detached Copilot session, with a literal summary-file prompt and verified startup. |
| Pursue a long-running goal held in one session | `/chief-of-staff` | User-invoked coordination of subagents and recurring schedules while the session retains strategic context. |
| Publish completed, integrated work as a project-versioned GitHub release | `/release` | Follow the target project's release gates; user-invoked, outside the delivery chain. |
| Perform a step only a human can take | `/wizard` | Generate an interactive bash wizard for provisioning, credentials, dashboards, or cutovers. Agent-executable work stays with the agent. |
| Re-pitch the last message with its missing context | `/wait-what` | Stay in this conversation and use the project's domain vocabulary. |
| Learn a concept across sessions | `/teach` | Use the current directory as the learning workspace. |
| Write or revise a skill, `AGENTS.md`, or a pointed-at agent document | `/writing-for-agents` | Apply the agent-writing reference; disclose skill mechanics only when writing a skill. |
| Reconcile git-loopy's pinned SDK model roster and one configuration scope | `/sync-model-roster` | Repair the roster first, then align model, effort, context, and task-route capabilities. |
| Set the model, effort, and context of Copilot subagents and git-loopy task types | `/set-task-models` | Research licensed models first and enforce the result; `research-only` leaves configuration unchanged. |

Research, prototypes, questionnaires, vocabulary work, and conflict resolution
also have standalone entry points in the route table. Select them for the
specific unresolved gate, even when no broader delivery flow is active.

User-invoked skills are recommendations for the human to invoke. Their presence
in this map gives them no implicit invocation or chain-spawn permission.
