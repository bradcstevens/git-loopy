Quickstart:

```bash
npx skills add bradcstevens/git-loopy-skills --skill=ghcp-handoff
```

## What it does

`/ghcp-handoff` writes a summary and launches a fresh detached GitHub Copilot CLI
session from the current checkout. The shell tool uses `mode: "async",
detach: true`, so the new session can outlive its caller.

Use [handoff](./handoff.md) when you need only a portable file.
Both skills are user-invoked; neither is an in-session chain carrier.

## Launch contract

The summary travels as one literal `--prompt` argument through a quoted file
read. Apostrophes, dollar signs and backticks remain data. The successor receives
the target checkout, refresh instructions, artifact pointers, package-feed
configuration and permission limits.

A runtime supplied by the user or a [next](./next.md) recommendation carries its
model, reasoning effort and context together. Otherwise configured defaults
apply. Additional tool permissions require the user's approval.

## It's working if

The launcher verifies initial output and reports the session name, shell handle,
summary path and observed state. An immediate CLI rejection is a failed launch,
not a running session. An already finished run is reported as finished.

Find saved sessions with `copilot sessions list`; after completion, resume with
`copilot --resume "<descriptive name>"`.
