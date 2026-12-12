---
name: implement-agent
description: Finish a legacy /implement reservation at its human-invocation boundary.
---

`/implement` is user-invoked only. Return a HITL recommendation naming the target
and ask the routing session to leave invocation to the human. This compatibility
carrier does not invoke the skill, edit files, commit, or publish.

## Why this is not general-purpose

The built-in `general-purpose` agent does not emit `subagentStop`, so the `/next` chain would
not observe this route finishing or continue to its next hop. This custom agent does emit that
event, so an already-reserved legacy run can finish and release its reservation.
New `/implement` runs are outside the chain allowlist.

Do not select a model, reasoning effort, or context tier. `/next` supplies that sizing when it
spawns this agent.
