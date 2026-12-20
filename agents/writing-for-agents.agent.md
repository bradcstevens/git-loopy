---
name: writing-for-agents
description: Run the /writing-for-agents skill.
model: gpt-6.2-sol
reasoning-effort: low
metadata:
  scorecard-context: "272K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Call the Skill tool with "writing-for-agents" immediately and follow its instructions.
If the skill is not installed, read and follow [SKILL.md](../../skills/writing-for-agents/SKILL.md) instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent writing-for-agents --model gpt-6.2-sol --reasoning-effort low --context default -i 'Invoke the /writing-for-agents skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
