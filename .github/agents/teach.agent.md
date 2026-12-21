---
name: teach
description: Run the /teach skill.
model: claude-opus-5.5
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "200K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/teach/SKILL.md). Outside this repository, read the installed `teach/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent teach --model claude-opus-5.5 --reasoning-effort medium --context default -i 'Invoke the /teach skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
