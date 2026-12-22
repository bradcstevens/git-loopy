---
name: handoff
description: Compact the current conversation into a handoff document for another agent to pick up.
model: claude-opus-5.5
effort: medium
context: 1M
argument-hint: "What will the next session be used for?"
disable-model-invocation: true
---

Write a handoff document summarising the current conversation so a fresh agent can continue the work. Save to the temporary directory of the user's OS (`$TMPDIR`, else `/tmp`; `%TEMP%` on Windows) - not the current workspace. Use an explicitly approved location if temporary storage is restricted.

Start the document with the date and time you wrote it, and tell the next agent that every claim was true then but may have moved on: check any state (branches, PRs, issues) before acting on it.

Include a "suggested skills" section in the document, naming which skills the next agent should call the Skill tool for.

Do not duplicate content already captured in other artifacts (specs, plans, ADRs, issues, commits, diffs). Reference them by path or URL instead.

Redact any sensitive information, such as API keys, passwords, or personally identifiable information.

If the user passed arguments, treat them as a description of what the next session will focus on and tailor the doc accordingly.

Return the document's absolute path after verifying the file exists and is redacted.
The human takes it to the destination. For a detached launch, they invoke `/ghcp-handoff`.

Base suggested successors on the observed state, not the outcome a background
agent was meant to reach. Mark running work as unfinished. Do not launch more
work while waiting or after returning the document; the human selects the
destination.
