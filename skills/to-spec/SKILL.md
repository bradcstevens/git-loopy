---
name: to-spec
description: "Turn the current conversation into a spec and publish it to the project issue tracker: no interview, just synthesis of what you've already discussed."
model: gemini-4-carbon
effort: medium
context: 936K
disable-model-invocation: true
---

This skill takes the current conversation context and codebase understanding and produces a spec. Do NOT interview the user; just synthesize what you already know.

Read `docs/agents/issue-tracker.md`, `docs/agents/triage-labels.md` and
`docs/agents/domain.md`. If the tracker or label mapping is absent, stop and
recommend `/setup-git-loopy-skills`.

## Process

1. Explore the repo to understand the current state of the codebase, if you haven't already. Use the project's domain glossary vocabulary throughout the spec, and respect any ADRs in the area you're touching.

2. Sketch out the seams at which you're going to test the feature. Existing seams should be preferred to new ones. Use the highest seam possible. If new seams are needed, propose them at the highest point you can. The fewer seams across the codebase, the better - the ideal number is one.

Check with the user that these seams match their expectations.

3. Write the spec using the template below. Publish `Spec: <feature>` with the mapped `ready-for-human` role. Never apply `ready-for-agent` to a spec. Locally, write `.scratch/<feature-slug>/spec.md`. Read back the saved body and role.

### Bound deliberate host load

Any acceptance criterion requiring stress or extra concurrent copies must state its bounds in the spec, carried into each resulting ticket:

- On macOS, require `taskpolicy -c utility <command>`; `nice` is not a substitute. Skip deliberate load if the clamp is unavailable and never raise inherited priority.
- Run at most about 2x the logical CPUs, including child workers. Require the issue's wall-clock cap, otherwise 30 minutes. A cutoff is **inconclusive**, never a pass.
- No escalation beyond those bounds: record observations and stop.
- Reap started processes and descendants after success, failure or interruption. Use `pgrep` to check survivors and establish ownership before terminating by PID.

Ordinary feedback loops declared in `AGENTS.md` are not deliberate load. They
inherit the Run's Host yield policy and run to completion with cleanup.
Reject or rewrite an unbounded load criterion before publication, and preserve tighter bounds.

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

After the spec is durably published, report its URL or repository-relative path.
Select the handoff below, then post one evidence comment naming the source and handoff
(`gh issue comment <spec-issue> --body-file <path>` on GitHub; a configured note
or `## Comments` locally). The spec is not an executable ticket.

## Decomposition handoff

The Planner must be able to reconstruct the whole spec from the durable artifact.
Check installation readiness from the repository root:

```bash
test -f docs/agents/issue-tracker.md &&
test -f .github/hooks/git-loopy-chain.json &&
command -v git-loopy >/dev/null 2>&1
```

This probe tests installation readiness, not tracker compatibility. Confirm support
for the tracker and spec identifier in the installed Planner's local help/configuration.
If supported, give the human `git-loopy plan <spec>` with the exact supported ID
(a full issue URL on GitHub). It starts a fresh interactive Planner session.
A failed launch is a blocker; don't silently switch.

If unavailable, recommend that the human invoke `/to-tickets` here with the
durable spec identifier. Verify installation and report any missing dependency.
If only tracker compatibility is unknown or unsupported, obtain approval before
switching. A local spec path is not a GitHub issue URL. Both paths need the human's review of the graph.
