---
name: grill-with-docs
description: Run the /grill-with-docs skill.
model: gemini-4-carbon
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "936K"
  scorecard-context-tier: "long_context"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/grill-with-docs/SKILL.md). Outside this repository, read the installed `grill-with-docs/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent grill-with-docs --model gemini-4-carbon --reasoning-effort medium --context long_context -i 'Invoke the /grill-with-docs skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
