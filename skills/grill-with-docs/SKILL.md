---
name: grill-with-docs
description: A relentless interview to sharpen a plan or design, which also creates docs (ADR's and glossary) as we go.
model: claude-opus-5.5
effort: xhigh
context: 1050K
disable-model-invocation: true
---

Call the Skill tool twice, for "grilling" and "domain-modeling".
Stop if either is unavailable. Read `docs/agents/domain.md` to locate
`GLOSSARY.md` and ADRs when configured.

**Never answer your own grilling questions.** Wait for each round and the
human's confirmation. Record terms and qualifying ADRs as decisions settle.

## Record the decision

Return the resolved decisions, remaining limits and exact document paths.
For a directly owned tracked decision, read the full issue and comments,
then record the resolution after confirmation. Close only a resolved
decision ticket with approval; keep spec and build parents open.
A nested interview returns the evidence to its caller. Stop at that handoff.
