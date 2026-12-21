---
name: software-factory
description: Run the /software-factory skill.
model: gemini-4-carbon
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "936K"
  scorecard-context-tier: "long_context"
---

<!-- model-scorecard: start -->
Call the Skill tool with "software-factory" immediately and follow its instructions.
If the skill is not installed, read and follow [SKILL.md](../../skills/software-factory/SKILL.md) instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent software-factory --model gemini-4-carbon --reasoning-effort medium --context long_context -i 'Invoke the /software-factory skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
