---
name: next
description: Run the /next skill.
model: claude-opus-5.5
reasoning-effort: xhigh
disable-model-invocation: true
metadata:
  scorecard-context: "1M"
  scorecard-context-tier: "long_context"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/next/SKILL.md). Outside this repository, read the installed `next/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent next --model claude-opus-5.5 --reasoning-effort xhigh --context long_context -i 'Invoke the /next skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
