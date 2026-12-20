---
name: model-scorecard
description: Run the /model-scorecard skill.
model: claude-sonnet-5.5
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "200K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/model-scorecard/SKILL.md). Outside this repository, read the installed `model-scorecard/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent model-scorecard --model claude-sonnet-5.5 --reasoning-effort medium --context default -i 'Invoke the /model-scorecard skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
