---
name: retro
description: Run the /retro skill.
model: gpt-6.2-sol
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "272K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/retro/SKILL.md). Outside this repository, read the installed `retro/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent retro --model gpt-6.2-sol --reasoning-effort medium --context default -i 'Invoke the /retro skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
