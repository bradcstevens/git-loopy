---
name: grill-with-docs
description: A relentless interview to sharpen a plan or design, which also creates docs (ADR's and glossary) as we go.
model: gemini-4-carbon
effort: medium
context: 936K
disable-model-invocation: true
---

Read and follow the packaged interview procedure in [references/grilling.md](./references/grilling.md)
and the domain-modeling procedure in [references/domain-modeling/procedure.md](./references/domain-modeling/procedure.md)
(with [GLOSSARY-FORMAT.md](./references/domain-modeling/GLOSSARY-FORMAT.md) and
[ADR-FORMAT.md](./references/domain-modeling/ADR-FORMAT.md)). Do not require or
install `/grilling` or `/domain-modeling`. Read `docs/agents/domain.md` to locate
`GLOSSARY.md` and ADRs when configured.

**Never answer your own grilling questions.** Wait for each round and the
human's confirmation. Record terms and qualifying ADRs as decisions settle.

## Record the decision

Return the resolved decisions, remaining limits and exact document paths.
For a directly owned tracked decision, read the full issue and comments,
then record the resolution after confirmation. Close only a resolved
decision ticket with approval; keep spec and build parents open.
A nested interview returns the evidence to its caller. Stop at that handoff.
