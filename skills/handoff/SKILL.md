---
name: handoff
description: Compact the current conversation into a handoff document for another agent to pick up.
model: gpt-6.1-sol
effort: low
context: 272K
argument-hint: "What will the next session be used for?"
disable-model-invocation: true
---

Write a handoff document summarising the current conversation so a fresh agent can continue the work. Save to the temporary directory of the user's OS (`$TMPDIR`, else `/tmp`; `%TEMP%` on Windows) - not the current workspace. If the user restricts temporary storage, use an approved location instead.

Start the document with the date and time you wrote it, and tell the next agent that every claim was true then but may have moved on: check any state (branches, PRs, issues) before acting on it.

Include a "suggested skills" section in the document, naming which skills the next agent should call the Skill tool for.

Do not duplicate content already captured in other artifacts (specs, plans, ADRs, issues, commits, diffs). Reference them by path or URL instead.

Redact any sensitive information, such as API keys, passwords, or personally identifiable information.

If the user passed arguments, treat them as a description of what the next session will focus on and tailor the doc accordingly.

Return the saved file's absolute path and the next session's focus. Completion
means the file exists and its contents have been checked for sensitive data.
This skill creates a portable document; the human takes it to the destination.
For an explicitly requested detached Copilot session, recommend the separate
user-invoked `/ghcp-handoff` skill.
