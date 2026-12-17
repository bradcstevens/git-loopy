---
name: code-review-agent
description: Run the /code-review route as an in-session chain subagent.
---

Invoke the `/code-review` skill immediately and follow its procedure for the assigned route.

## Why this is not general-purpose

The built-in `general-purpose` agent does not emit `subagentStop`. This custom agent does emit that
event and is therefore the chain carrier for `/code-review`.

Do not select a model, reasoning effort, or context tier. The launching session supplies that sizing.
