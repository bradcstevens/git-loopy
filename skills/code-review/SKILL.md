---
name: code-review
description: "Review the changes since a fixed point (commit, branch, tag, or merge-base) along two axes: Standards (does the code follow this repo's documented coding standards?) and Spec (does the code match what the originating issue/spec asked for?). Runs both reviews in parallel sub-agents and reports them side by side. Use when the user wants to review a branch, a PR, work-in-progress changes, or asks to \"review since X\"."
model: claude-opus-5.5
effort: xhigh
context: 200K
---

Two-axis review of the changes since a fixed point the user supplies:

- **Standards**: does the code conform to this repo's documented coding standards?
- **Spec**: does the code faithfully implement the originating issue / spec?

Both axes run as **parallel sub-agents** so they don't pollute each other's context, then this skill aggregates their findings. Start every sub-agent with a fresh context window.

The issue tracker configuration (`docs/agents/issue-tracker.md`) should exist in the project when fetching tracked tickets or posting review evidence. If a tracked review needs tracker configuration that is missing, report that project prerequisite (or suggest optional `/setup-git-loopy-skills`); local brief, spec-path, read-only and work-in-progress reviews work without it.

## Process

### 1. Pin the fixed point

Whatever the user said is the fixed point (a commit SHA, branch name, tag, `main`, `HEAD~5`, etc.). If they didn't specify one, ask for it.

Resolve both endpoints before dispatch:

```bash
fixed_point="$(git rev-parse --verify '<fixed-point>^{commit}')"
reviewed_head="$(git rev-parse HEAD)"
git diff --merge-base "$fixed_point" "$reviewed_head"
git log "$fixed_point..$reviewed_head" --oneline
```

Pass both SHAs to the reviewers; verify any supplied candidate SHA matches.
For an explicit work-in-progress review, use `git diff --merge-base "$fixed_point"`
and include untracked files (`git ls-files --others --exclude-standard`).
Untracked files count as changes. Reject a bad ref or empty scope before dispatch.

### 2. Identify the spec source

Use the originating ticket, spec, or scoped user brief if the caller supplies
it. Otherwise, look for the originating spec in this order:

1. Issue references in the commit messages (`#123`, `Closes #45`, GitLab `!67`, etc.), fetched via the workflow in the tracker doc.
2. A path the user passed as an argument.
3. A spec file under `docs/`, `specs/`, or `.scratch/` matching the branch name or feature.
4. If nothing is found, ask the user where the spec is. If they say there isn't one, the **Spec** sub-agent will skip and report "no spec available".

### 3. Identify the standards sources

Search the repo for every file that documents how code should be written. When `CODING_STANDARDS.md` or `CONTRIBUTING.md` exists, it must be on the list.

On top of whatever the repo documents, the Standards axis always carries the **smell baseline** below: a fixed set of Fowler code smells (_Refactoring_, ch.3) that applies even when a repo documents nothing. Two rules bind it:

- **The repo overrides.** A documented repo standard always wins; where it endorses something the baseline would flag, suppress the smell.
- **Always a judgement call.** Each smell is a labelled heuristic ("possible Feature Envy"), never a hard violation. Like any standard here, skip anything tooling already enforces.

Each smell reads *what it is* → *how to fix*; match it against the diff:

- **Mysterious Name**: a function, variable, or type whose name doesn't reveal what it does or holds. → rename it; if no honest name comes, the design's murky.
- **Duplicated Code**: the same logic shape appears in more than one hunk or file in the change. → extract the shared shape, call it from both.
- **Feature Envy**: a method that reaches into another object's data more than its own. → move the method onto the data it envies.
- **Data Clumps**: the same few fields or params keep travelling together (a type wanting to be born). → bundle them into one type, pass that.
- **Primitive Obsession**: a primitive or string standing in for a domain concept that deserves its own type. → give the concept its own small type.
- **Repeated Switches**: the same `switch`/`if`-cascade on the same type recurs across the change. → replace with polymorphism, or one map both sites share.
- **Shotgun Surgery**: one logical change forces scattered edits across many files in the diff. → gather what changes together into one module.
- **Divergent Change**: one file or module is edited for several unrelated reasons. → split so each module changes for one reason.
- **Speculative Generality**: abstraction, parameters, or hooks added for needs the spec doesn't have. → delete it; inline back until a real need shows.
- **Message Chains**: long `a.b().c().d()` navigation the caller shouldn't depend on. → hide the walk behind one method on the first object.
- **Middle Man**: a class or function that mostly just delegates onward. → cut it, call the real target direct.
- **Refused Bequest**: a subclass or implementer that ignores or overrides most of what it inherits. → drop the inheritance, use composition.

### 4. Spawn both sub-agents in parallel

Issue both sub-agent calls together, in the foreground, and aggregate the reports they return.

**Standards sub-agent prompt** should include:

- Both diff commands and the commit list.
- The list of standards-source files you found in step 3, **plus the smell baseline from step 3** pasted in full (the sub-agent has no other access to it).
- The brief: "Report, per file/hunk where relevant, (a) every place the diff violates a documented standard: cite the standard (file + the rule); and (b) any baseline smell you spot: name it and quote the hunk. Distinguish hard violations from judgement calls: documented-standard breaches can be hard, but baseline smells are always judgement calls, and a documented repo standard overrides the baseline. Skip anything tooling enforces. Under 400 words."

**Spec sub-agent prompt** should include:

- Both diff commands and the commit list.
- The path or fetched contents of the spec.
- The brief: "Report: (a) requirements the spec asked for that are missing or partial; (b) behaviour in the diff that wasn't asked for (scope creep); (c) requirements that look implemented but where the implementation looks wrong. Quote the spec line for each finding. Under 400 words."

If the spec is missing, skip the Spec sub-agent and note this in the final report.

For Microsoft changes, when those optional reference skills are installed, have one reviewer verify the relevant claims:
Call the Skill tool with "microsoft-docs" for behavior and limits, and
Call the Skill tool with "microsoft-code-reference" for SDK calls. Cite the primary sources, or note when those optional reference skills are unavailable.

### 5. Aggregate

Present the two reports under `## Standards` and `## Spec` headings, verbatim or lightly cleaned. Do **not** merge or rerank findings, because the two axes are deliberately separate (see _Why two axes_).

End with a one-line summary: total findings per axis, and the worst issue _within each axis_ (if any). Don't pick a single winner across axes: that's the reranking the separation exists to prevent.

### 6. Record the reviewed candidate

In **read-only** mode, return the reports, checks, fixed point and reviewed SHA to the caller.
Neither reviewer nor coordinator modifies files, refs or tracker state.

For a tracked review, capture `current_head="$(git rev-parse HEAD)"`; it must equal the captured `reviewed_head`.
When reviewing a published PR, also verify it with
`gh pr view <pr-number> --json headRefOid --jq .headRefOid`. An older PR for the
same branch is context, not the target of a review that names a local candidate.
If the reviewed target moved, report the findings against the old SHA without certifying the new one.

Only a committed candidate with both axes complete and no blocking findings earns
clean evidence. A skipped Spec axis or work-in-progress review does not. For a
tracked clean candidate, set `CODE_REVIEW_SKILL_DIR` to this loaded `code-review`
skill directory (or `references/..` when reading this procedure as a packaged
reference; never walk out of the installed skill package or fall back to a
personal or repository copy) and include the output of
`python3 "$CODE_REVIEW_SKILL_DIR/scripts/review-clean-record.py" emit "$reviewed_head"`
in the evidence comment.
If the packaged `scripts/review-clean-record.py` helper is missing, drifted or
cannot emit, report `review-clean-helper-unavailable` and no clean verdict rather
than looking outside the skill package.

Post one evidence comment naming the fixed point, SHA, checks and verdict, or return
the same to the user when there is no ticket. Mark local candidates as unpublished.
Name `/push` as the succeeding skill (optional next step) for a clean candidate;
otherwise return the findings for remediation. A new head needs a fresh review.

## Why two axes

A change can pass one axis and fail the other:

- Code that follows every standard but implements the wrong thing → **Standards pass, Spec fail.**
- Code that does exactly what the issue asked but breaks the project's conventions → **Spec pass, Standards fail.**

Reporting them separately stops one axis from masking the other.
