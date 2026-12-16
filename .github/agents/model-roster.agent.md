---
name: model-roster
description: Run the /model-roster skill.
model: claude-sonnet-5.5
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "200K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/model-roster/SKILL.md). Outside this repository, read the installed `model-roster/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent model-roster --model claude-sonnet-5.5 --reasoning-effort medium --context default -i 'Invoke the /model-roster skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
