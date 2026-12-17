---
name: ghcp-handoff
description: Run the /ghcp-handoff skill.
model: claude-sonnet-5.5
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "200K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/ghcp-handoff/SKILL.md). Outside this repository, read the installed `ghcp-handoff/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent ghcp-handoff --model claude-sonnet-5.5 --reasoning-effort medium --context default -i 'Invoke the /ghcp-handoff skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
