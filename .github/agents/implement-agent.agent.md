---
name: implement-agent
description: Finish a legacy /implement reservation without running implementation.
---

Return a HITL recommendation naming the target. This compatibility carrier
does not invoke the skill, edit files, commit, or publish. Model invocation of
the skill in a normal session does not enable this legacy chain route.

## Why this is not general-purpose

The built-in `general-purpose` agent does not emit `subagentStop`. This custom agent does emit that
event, so an already-reserved legacy run can finish and release its reservation.
New `/implement` runs are outside the chain allowlist.

Do not select a model, reasoning effort, or context tier. The launching session supplies that sizing.
