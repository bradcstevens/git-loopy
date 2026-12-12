Quickstart:

```bash
npx skills add bradcstevens/git-loopy-skills --skill=implement
```

[Source](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/implement)

## What it does

`/implement` builds the spec, ticket or small change the user has selected.
It is **user-invoked only**. [next](./next.md) can recommend it as HITL, but
neither the router nor a chain carrier invokes it automatically.

It uses [tdd](./tdd.md) at pre-agreed seams, checks the work, commits the intended
change on the current branch, then calls [code-review](./code-review.md) with
the exact candidate SHA and fixed point. [push](./push.md), not implementation,
owns remote publication and the PR.

## Prerequisites

Choose the intended branch before invoking it. A passed ticket reference is
fetched from the configured tracker and its title is stated before work begins.
An ambiguous reference needs clarification.

Before writing a GitHub ticket, implementation checks its live holders through
next's `target-holders.py` from the caller's checkout. A foreign holder means
wait, coordinate or inspect its existing work; a failed lookup is a blocker.
Local markdown and GitLab use tracker ownership plus local session/worktree
inspection instead. These manual fallbacks do not use GitHub holder lookups
and are not supported chain backends.

## What one run does

1. Read the spec or fetch the ticket and confirm its target and holders.
2. Build through `tdd` at the agreed seams.
3. Typecheck and run targeted tests regularly, then the full suite at the end.
4. Commit only intended paths, preserving unrelated staged and unstaged work.
5. Record the full local candidate SHA and exact checks on the ticket, or return
   that evidence to the user when no ticket exists.
6. Review that committed candidate against its resolved starting base.

A clean review recommends `/push`. Findings recommend a human invocation of
`/implement` with those findings; each changed candidate needs its own review.
A local candidate is not yet a pushed branch, PR, accepted ticket or merge.

## Conflicts and divergence

For an active merge, rebase or cherry-pick, inspect both sides and preserve
their intent. Resolve only the operation's paths, validate the result and finish
with its continue command. For remote divergence, fetch and inspect both heads
before reconciling without rewriting published history.

Missing authority, unresolved intent or a required force push stops for human
judgment. The resolved head still requires review before publication.

## Common questions

**Can next run implementation unattended?**

No. The skill is user-only and outside the chain allowlist, even when the ticket
is fully specified. The legacy `implement-agent` carrier returns this HITL
boundary so an old reservation can finish without performing implementation.

**Can it build a whole ticket graph?**

Use [implement-spec](./implement-spec.md) for a whole spec on one integration
branch. Its agents execute ticket briefs directly; they do not invoke this
user-only skill.

**Why commit before review?**

The review must identify a stable candidate. A clean record for a commit cannot
certify uncommitted changes or a later branch tip. A standalone work-in-progress
review is available, but does not earn head-only clean evidence.

## It's working if

- The fetched title matches the requested ticket.
- Holder checks precede writes and unrelated changes remain untouched.
- The trace shows `tdd`, targeted validation and the final full suite.
- Evidence names the committed candidate and exact checks before review.
- Publication is left to `/push`, with human merge authority preserved.
