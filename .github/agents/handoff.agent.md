---
name: handoff
description: Run the /handoff skill.
model: gpt-6.2-sol
reasoning-effort: low
disable-model-invocation: true
metadata:
  scorecard-context: "1050K"
  scorecard-context-tier: "long_context"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/handoff/SKILL.md). Outside this repository, read the installed `handoff/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent handoff --model gpt-6.2-sol --reasoning-effort low --context long_context -i 'Invoke the /handoff skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
