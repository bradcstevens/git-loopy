---
name: loop-me
description: Run the /loop-me skill.
model: gemini-4-carbon
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "936K"
  scorecard-context-tier: "long_context"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/loop-me/SKILL.md). Outside this repository, read the installed `loop-me/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent loop-me --model gemini-4-carbon --reasoning-effort medium --context long_context -i 'Invoke the /loop-me skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
