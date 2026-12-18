Quickstart:

```bash
npx skills add bradcstevens/git-loopy-skills --skill=handoff
```

## What it does

`/handoff` writes a portable Markdown summary for another session, harness,
directory or colleague. It returns the file path; it does not start a process.
The portable skill is named `handoff`, not the retired `to-handoff`.

## When to reach for it

Use it when context must travel. Pass the next session's focus as arguments.
Use the [phase-boundary guide](../skills/ask/PHASE-BOUNDARIES.md) to decide
whether a handoff fits.

For detached work that must outlive the current session, invoke
[ghcp-handoff](./ghcp-handoff.md) instead.

## What travels, and what does not

The summary starts with its creation time and tells the successor to refresh
mutable state. It names suggested skills and links existing specs, issues,
commits and diffs instead of duplicating them. Sensitive information is redacted.

The default destination is the operating system's temporary directory, outside
the working tree. A user's storage restriction takes precedence; choose an
approved location rather than bypassing that restriction.

## It's working if

Suggested successors reflect observed state. Running background work remains
unfinished in the document; writing a handoff does not launch more work while
waiting or after returning its path.

- The file exists and the returned absolute path opens it.
- The successor can identify its goal, source artifacts and unresolved gates.
- Mutable claims carry a refresh instruction.
- No process was launched and no secret was copied into the summary.
