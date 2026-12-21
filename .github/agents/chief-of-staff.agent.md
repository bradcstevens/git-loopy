---
name: chief-of-staff
description: Run the /chief-of-staff skill.
model: gemini-4-carbon
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "936K"
  scorecard-context-tier: "long_context"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/chief-of-staff/SKILL.md). Outside this repository, read the installed `chief-of-staff/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent chief-of-staff --model gemini-4-carbon --reasoning-effort medium --context long_context -i 'Invoke the /chief-of-staff skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
