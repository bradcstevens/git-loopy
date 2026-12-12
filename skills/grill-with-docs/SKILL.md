---
name: grill-with-docs
description: A relentless interview to sharpen a plan or design, which also creates docs (ADR's and glossary) as we go.
model: claude-opus-5.5
effort: xhigh
context: 1050K
disable-model-invocation: true
---

Call the Skill tool twice, for "grilling" and "domain-modeling".
Verify both are available before starting; report a missing dependency and stop.
Read `docs/agents/domain.md` when present to find `GLOSSARY.md` and ADRs.

**Never answer your own grilling questions.** Wait for the human's answers each
round and their final confirmation of shared understanding. Record resolved terms
and qualifying ADRs as they settle; an empty glossary or no new ADR is valid.

## Record the decision

After the human confirms the decision, return the resolved questions, remaining
limits, and exact glossary/ADR paths (and commit IDs if already committed).
When working on an issue, read its full body and comments first, then post one
resolution comment through the configured tracker with that evidence. Close only
a decision issue whose questions are all resolved, with the human's approval;
keep a specification or implementation parent open.

A nested interview returns these pointers to its owning skill, which records the
transition once. Without an issue, return the same evidence in the conversation.
Keep implementation decisions for the spec, not the glossary. End here: the human
chooses the next skill.