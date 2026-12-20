---
name: grill-me
description: Run the /grill-me skill.
model: gpt-6.2-sol
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "272K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/grill-me/SKILL.md). Outside this repository, read the installed `grill-me/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent grill-me --model gpt-6.2-sol --reasoning-effort medium --context default -i 'Invoke the /grill-me skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
