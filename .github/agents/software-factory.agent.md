---
name: software-factory
description: Run the /software-factory skill.
model: gpt-6.2-sol
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "272K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Call the Skill tool with "software-factory" immediately and follow its instructions.
If the skill is not installed, read and follow [SKILL.md](../../skills/software-factory/SKILL.md) instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent software-factory --model gpt-6.2-sol --reasoning-effort medium --context default -i 'Invoke the /software-factory skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
