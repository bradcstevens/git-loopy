---
name: ghcp-handoff
description: Hand the current conversation off to a fresh background agent that picks up the work immediately.
argument-hint: "What will the next session be used for?"
disable-model-invocation: true
---

Write a handoff summary of the current conversation so a fresh agent can continue the work. Save it to a file in the user's OS temporary directory. Launch a fresh GitHub Copilot CLI session from the current working directory with the shell tool in detached async mode (`mode: "async", detach: true`):

```bash
copilot --name "<descriptive name>" --no-ask-user --prompt="$(cat "<summary file>")"
```

The quoted file read keeps backticks and `$` in the summary literal. Non-interactive Copilot denies unapproved tool calls; pass additional `--allow-tool` rules only with the user's approval.

Use a descriptive session name (e.g. `--name "Fix login bug"`). Once the session starts, report its name. The user can find it with `copilot sessions list` and resume it with `copilot --resume "<descriptive name>"` after the run ends.

Include a "suggested skills" section in the summary, naming which skills the next agent should invoke.

Do not duplicate content already captured in other artifacts (specs, plans, ADRs, issues, commits, diffs). Reference them by path or URL instead.

Redact any sensitive information, such as API keys, passwords, or personally identifiable information, since the summary becomes the agent's prompt.

If the user passed arguments, treat them as a description of what the next session will focus on and tailor the summary accordingly.
