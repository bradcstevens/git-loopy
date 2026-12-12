Quickstart:

```bash
npx skills add bradcstevens/git-loopy-skills --skill=chief-of-staff
```

```bash
npx skills update chief-of-staff
```

[Source](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/chief-of-staff)

## What it does

`chief-of-staff` delegates task work to fresh background subagents and keeps durable findings in a dated, interlinked wiki. The coordinating session stays available for your questions and decisions while agents do the work.

The skill is still in progress upstream. This port follows the pinned revision; upstream has no docs page for it, so this page describes the Copilot adaptation.

## When to reach for it

Type `/chief-of-staff` for a long-running coordination goal. It is user-invoked, not automatically selected. Give it the goal and pointers to the material it needs, such as a spec, previous commits, research notes, or an existing wiki.

Reach for it when the goal needs sustained coordination rather than a single answer: several related tasks, recurring checks, or an environment that keeps making the same work difficult. The coordinating session stays available for dialogue while agents work in the background.

It is not a detached runner or a promise that work survives closing the session. For a bounded task that needs no ongoing coordination, use the skill for that task directly.

## How it works

Task work goes to fresh background subagents through the current harness's supported interface. The chief of staff protects its own context window for decisions, dialogue, and wiki maintenance.

Communication stays sparse through **context pointers**: references to research notes, commits, and other source material that an agent can read. Instead of copying a long report into every message, pass the pointer and enough context to explain why it matters. Results should point back to the evidence too.

The wiki is the next session's memory. It uses an `index.md` with links and summaries, one subject per page, and citations to sources rather than copied transcripts. Claims have dates; claims about code cite a repository and commit. New evidence supersedes old claims without erasing their history. The coordinator reads the index before decisions and subagent briefs, updates related pages when it learns something durable, and periodically delegates a wiki lint pass. It uses an existing shared wiki or agrees a location with you before its first write.

For large work, it reads the co-installed `to-spec`, `to-tickets`, and `implement-spec` procedures. Those procedures need the project's tracker configuration and publish or implement work; missing setup is a prerequisite, not something the coordinator guesses.

It samples subagent sessions for [retro](./retro.md), prioritizing failures. The selected session's ID and readable log or transcript must accompany that handoff. Candidates for environment changes remain offers until you accept them.

After friction, it asks what would have made the task easier and offers changes to interfaces, checks, data access, or broken conventions. When work plainly recurs, it offers a recurring job if the harness supports one. An offer neither installs a schedule nor changes the environment.

## Where it fits

`chief-of-staff` is a goal-driven coordinator, not another automatically spawned route in the git-loopy chain.

[design-control-loop](./design-control-loop.md) designs recurring workflows. `chief-of-staff` instead carries a goal through a long session, delegating tasks and retaining findings in its wiki. [handoff](./handoff.md) prepares a portable file for another conversation; [ghcp-handoff](./ghcp-handoff.md) owns an explicitly requested detached Copilot launch. This skill keeps its agents inside the coordinating session.

[codebase-design](./codebase-design.md) provides vocabulary for improving interfaces and boundaries. [code-review](./code-review.md) checks the resulting work and applies the review standards that help build the pit of success. When you are unsure which skill fits the current gate, [next](./next.md) routes you.
