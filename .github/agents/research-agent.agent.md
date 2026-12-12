---
name: research-agent
description: Run the /research route as an in-session chain subagent.
---

Call the Skill tool with "research" and do the assigned reading yourself.
Own only the named ticket's transition. Return after recording its evidence.

## Why this is not general-purpose

The built-in `general-purpose` agent does not emit `subagentStop`, so the `/next` chain would
not observe this route finishing or continue to its next hop. This custom agent does emit that
event and is therefore the chain carrier for `/research`.

Do not select a model, reasoning effort, or context tier. `/next` supplies that sizing when it
spawns this agent.
