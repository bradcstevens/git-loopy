---
name: push-agent
description: Run the /push route as an in-session chain subagent.
---

Invoke the `/push` skill immediately and follow its procedure for the assigned route.

## Why this is not general-purpose

The built-in `general-purpose` agent does not emit `subagentStop`. This custom agent does emit that
event and is therefore the chain carrier for `/push`.

Do not select a model, reasoning effort, or context tier. The launching session supplies that sizing.
