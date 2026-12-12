---
name: to-spec
description: "Turn the current conversation into a spec and publish it to the project issue tracker: no interview, just synthesis of what you've already discussed."
model: gpt-6-astra
effort: high
context: 1050K
disable-model-invocation: false
---

This skill takes the current conversation context and codebase understanding and produces a spec. Do NOT interview the user; just synthesize what you already know.

Read `docs/agents/issue-tracker.md`, `docs/agents/triage-labels.md`, and
`docs/agents/domain.md`. If tracker or label instructions are absent, stop and
tell the user to run `/setup-git-loopy-skills`. Use mapped triage strings.

## Process

1. Explore the repo to understand the current state of the codebase, if you haven't already. Use the project's domain glossary vocabulary throughout the spec, and respect any ADRs in the area you're touching.

2. Sketch out the seams at which you're going to test the feature. Existing seams should be preferred to new ones. Use the highest seam possible. If new seams are needed, propose them at the highest point you can. The fewer seams across the codebase, the better - the ideal number is one.

Check with the user that these seams match their expectations.

3. Write the spec using the template below, then publish it to the project issue tracker. A spec is a **planning document**, not work: apply the planning-document triage role, `ready-for-human`. Never apply `ready-for-agent`: an AFK runner refuses a planning document at pickup, so the label would only mint a candidate it re-excludes every iteration and a human has to strip by hand. Title it `Spec: <feature>` so consumers recognize the artifact. Use `.scratch/<feature-slug>/spec.md` for local markdown. Read back the saved body and role, and return its issue URL or repository-relative path before handoff.

### Bound deliberate host load

Any acceptance criterion or testing decision that demands **deliberate host load** (stress loops, CPU burners, or extra concurrent command copies) must state its bounds in the spec and require them to be carried into each resulting ticket. "Oversubscribe the CPU about 2x" alone is insufficient. Require:

- On macOS, `taskpolicy -c utility <command>` to protect the operator's foreground; `nice` is not a substitute. Do not run load if the clamp cannot be applied, and never raise inherited priority.
- A total concurrency ceiling of at most about 2x the logical CPUs, counting child workers and extra command copies.
- A wall-clock cap per invocation: an explicit issue-specific cap, otherwise 30 minutes. A cutoff before completion is **inconclusive**, never a pass; a completed invocation reports its actual result.
- No escalation beyond those bounds to force a reproduction: record observations and stop.
- Cleanup after completion, failure, or interruption: reap the processes started and their descendants, check survivors with `pgrep`, establish ownership before ending them by PID, and report cleanup or uncertain ownership.

Ordinary feedback loops declared in `AGENTS.md`, including their built-in test workers, are not deliberate load. They inherit the Run's Host yield policy without an additional clamp or time cap and run to completion; process cleanup still applies. Reject or rewrite an unbounded load criterion before publishing, and preserve tighter bounds already agreed in the conversation.

<spec-template>

## Problem Statement

The problem that the user is facing, from the user's perspective.

## Solution

The solution to the problem, from the user's perspective.

## User Stories

A LONG, numbered list of user stories. Each user story should be in the format of:

1. As an <actor>, I want a <feature>, so that <benefit>

<user-story-example>
1. As a mobile bank customer, I want to see balance on my accounts, so that I can make better informed decisions about my spending
</user-story-example>

This list of user stories should be extremely extensive and cover all aspects of the feature.

## Implementation Decisions

A list of implementation decisions that were made. This can include:

- The modules that will be built/modified
- The interfaces of those modules that will be modified
- Technical clarifications from the developer
- Architectural decisions
- Schema changes
- API contracts
- Specific interactions

Do NOT include specific file paths or code snippets. They may end up being outdated very quickly.

Exception: if a prototype produced a snippet that encodes a decision more precisely than prose can (state machine, reducer, schema, type shape), inline it within the relevant decision and note briefly that it came from a prototype. Trim to the decision-rich parts, not a working demo, just the important bits.

## Testing Decisions

A list of testing decisions that were made. Include:

- A description of what makes a good test (only test external behavior, not implementation details)
- Which modules will be tested
- Prior art for the tests (i.e. similar types of tests in the codebase)

## Out of Scope

A description of the things that are out of scope for this spec.

## Further Notes

Any further notes about the feature.

</spec-template>

## Record the specification

Publishing a spec is a durable workflow transition, and this skill owns it. Record it so the
next session, human or agent, reads the same answer you did.

**Only record after the spec is durably published.** Post one short evidence comment on that
issue describing what this transition changed and what it came from
(`gh issue comment <spec-issue> --body "..."` on GitHub; use the configured note
operation or append under `## Comments` locally). Name the successor selected by the
**Decomposition handoff** below, with the published spec issue as its target.

A published spec is a **specification artifact**, not an executable ticket. Its successor is
decomposition, never implementation of the whole parent in one run.

## Decomposition handoff

Publish every decision the decomposition needs in the spec issue before handing
off: the next session must be able to draft from that durable spec alone.

From the repository root, check `/next`'s existing configuration test (tracker
instructions and chain hook present), plus `git-loopy` on `PATH`:

```bash
test -f docs/agents/issue-tracker.md &&
test -f .github/hooks/git-loopy-chain.json &&
command -v git-loopy >/dev/null 2>&1
```

This probe detects a possible git-loopy installation, not tracker compatibility.
Confirm the configured tracker and spec identifier are supported by that installed
Planner using its local help/configuration. If support is unknown or absent,
report the limit and offer the human the `/to-tickets` fallback; obtain approval
before switching. A local spec path is not a GitHub issue URL.

If the check succeeds and the tracker is supported, close by giving the human `git-loopy plan <spec>` with
`<spec>` replaced by the published identifier accepted by that Planner (the full
issue URL for GitHub). This starts a **fresh,
interactive Planner session** in this repository; git-loopy selects its runtime
through planning Routing. Stop here rather than decomposing in this conversation
or launching an AFK subagent. A launch failure is a blocker to report, not a
reason to silently switch to same-session decomposition.

If the file/PATH check fails, continue in this conversation. Call the Skill tool with "to-tickets"
on the published spec identifier, preserving the non-git-loopy flow. Verify that
the skill is available first; if absent, return the spec identifier and report
the missing dependency. Handing off does not approve the ticket graph: decomposition
still requires the human's review. If the check passed but tracker support did
not, use the explicit approval branch above rather than silently falling through.
