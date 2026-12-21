---
name: domain-modeling
description: Run the /domain-modeling skill.
model: gemini-4-carbon
reasoning-effort: medium
metadata:
  scorecard-context: "936K"
  scorecard-context-tier: "long_context"
---

<!-- model-scorecard: start -->
Call the Skill tool with "domain-modeling" immediately and follow its instructions.
If the skill is not installed, read and follow [SKILL.md](../../skills/domain-modeling/SKILL.md) instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent domain-modeling --model gemini-4-carbon --reasoning-effort medium --context long_context -i 'Invoke the /domain-modeling skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
