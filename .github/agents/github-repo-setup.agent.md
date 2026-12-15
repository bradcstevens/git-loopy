---
name: github-repo-setup
description: Run the /github-repo-setup skill.
model: claude-sonnet-5.5
reasoning-effort: medium
disable-model-invocation: true
metadata:
  scorecard-context: "200K"
  scorecard-context-tier: "default"
---

<!-- model-scorecard: start -->
Read and follow [SKILL.md](../../skills/github-repo-setup/SKILL.md). Outside this repository, read the installed `github-repo-setup/SKILL.md` instead.

For the recorded context, launch from the repository root with:

```bash
copilot --agent github-repo-setup --model claude-sonnet-5.5 --reasoning-effort medium --context default -i 'Invoke the /github-repo-setup skill.'
```

Context metadata is advisory; selecting this agent alone does not set the context tier.
<!-- model-scorecard: end -->
