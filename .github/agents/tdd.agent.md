---
name: tdd
description: Run the /tdd skill.
model: gemini-4-hydrogen
reasoning-effort: high
metadata:
  scorecard-context: "983K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Call the Skill tool with "tdd" immediately and follow its instructions.
If the skill is not installed, read and follow [SKILL.md](../../skills/tdd/SKILL.md) instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent tdd --model gemini-4-hydrogen --reasoning-effort high --context default -i 'Invoke the /tdd skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
