---
name: deploy-model
description: Run the /deploy-model skill.
model: gpt-6.2-sol
reasoning-effort: low
metadata:
  scorecard-context: "272K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Call the Skill tool with "deploy-model" immediately and follow its instructions.
If the skill is not installed, read and follow [SKILL.md](../../skills/microsoft-foundry/models/deploy-model/SKILL.md) instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent deploy-model --model gpt-6.2-sol --reasoning-effort low --context default -i 'Invoke the /deploy-model skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
