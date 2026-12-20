---
name: research
description: Investigate a question against high-trust primary sources and capture the findings as a Markdown file in the repo. Use when the user wants a topic researched, docs or API facts gathered, or reading legwork delegated to a background agent.
model: gpt-6.2-sol
effort: medium
context: 272K
---

Delegate sustained research to one fresh **background agent** while you have
independent work. Pass the question, source pointers and whether it owns the
tracker ticket. If you are already that researcher, do the reading yourself.

Research is done when the findings answer the question with primary sources
or name the specific gap that prevented an answer:

1. Investigate the question against **primary sources** (official docs, source code, specs, first-party APIs), not a secondary write-up of them. Follow every claim back to the source that owns it.
2. Write the findings to a single Markdown file, citing each claim's source.
3. Save it where the repo already keeps such notes; match the existing convention, and if there is none, put it somewhere sensible and say where.

When Microsoft-specific concepts or SDKs are in scope and those optional reference
skills are installed, Call the Skill tool with "microsoft-docs" for Microsoft
concepts and service limits, and Call it with "microsoft-code-reference" when
verifying Microsoft SDK signatures or examples (or note when those optional
reference skills are unavailable rather than installing them).

## Owning the transition, or not

Research is **nested** when another skill owns the decision. It records nothing of its own
on the tracker. Return the findings path, conclusion, and branch and commit if the caller requested a
durable branch. The caller owns the transition.

Research owns the transition when invoked directly on its own tracker ticket
or when its dispatcher explicitly assigns that ownership. Commit the findings;
if publication was authorized, verify the remote branch and SHA. Post one
evidence comment linking the findings. If the question is answered and the
tracker permits closure, **close the ticket**. A chain carrier returns after
recording; it does not open another workflow.

### When the question survives the session

For a partial answer, leave the ticket open. Record what the findings resolved
and what remains unknown. When the answer enables follow-on work, recommend
`/to-spec` for further planning or `/implement` (HITL) for a ready build brief;
the owning session or human decides whether to proceed.