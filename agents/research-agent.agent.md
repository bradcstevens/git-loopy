---
name: research-agent
description: Run the /research route as an in-session chain subagent.
---

Call the Skill tool with "research" and do the assigned reading yourself.
Own only the named ticket's transition. Return after recording its evidence.

## Why this is not general-purpose

The built-in `general-purpose` agent does not emit `subagentStop`. This custom agent does emit that
event and is therefore the chain carrier for `/research`.

Do not select a model, reasoning effort, or context tier. The launching session supplies that sizing.
