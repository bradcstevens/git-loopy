Quickstart:

```bash
npx skills add bradcstevens/git-loopy-skills --skill=setup-git-loopy-skills
```

```bash
npx skills update setup-git-loopy-skills
```

[Source](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/setup-git-loopy-skills)

## What it does

`setup-git-loopy-skills` configures one repository's issue tracker, label
vocabulary, and domain-document layout. It explores first, presents a draft,
and waits for human approval before writing. It preserves surrounding instructions
and local configuration on re-runs.

## Prerequisites and discovery

Run it in the repository to configure. The bundled `discover-skills.py` reads
project `.github/skills` and `.agents/skills`,
`${COPILOT_HOME:-$HOME/.copilot}/skills`, user `.agents/skills`, and sibling skills.
The runtime's available-skills list also covers plugin-provided skills.
A folder counts only when it contains `SKILL.md`; missing dependencies are
reported rather than installed. Sibling discovery uses the invoked installation
path, preserving symlinks so an uninstalled source-clone companion is not counted.

Configuration is separate from chain readiness. Setup does not install skills,
scaffold hooks, launch git-loopy, or establish that a Planner supports your tracker.
Its bundled scripts support existing hooks, worktree ownership checks, and
exact-head review records.

## Live session scan

Run the bundled scanner to report live Copilot CLI sessions:

```bash
python3 skills/setup-git-loopy-skills/scripts/sessions.py scan
```

A session is live when its `inuse.<pid>.lock` names a running `copilot`
process. Its `workspace.yaml` places it at its launch worktree. It also
appears in every worktree whose `.git-loopy/worktree-owner` marker matches
that pid and its UTC process start time. The current `inuse` lock identifies
the session when one process has hosted successive sessions.

Each `worktrees[]` entry lists session ids in `sessions`. Look them up by
`session_id` in the top-level `sessions` list for `name`, `pid`, `branch`,
`self`, `chain_targets`, and `status`. A session's `owned_worktrees` lists
its marker-confirmed worktrees. Its existing `worktree` and `branch` fields
still describe its launch placement, or are null if it launched outside
this repository. Dead, reused, or malformed owner identities add no
placement.

By default, each scan appends to `.git-loopy/next/sessions.jsonl` at the
primary repository root, shared by its worktrees. This retained runtime
path does not require the retired `/next` skill. Each log line contains
`sessions`, `new`, and `ended`, but no `worktrees`. The next scan compares
against the previous line: reported sessions have `status` set to `new`
or `continuing`, and sessions gone since then appear in `ended`.
`self: true` identifies the invoking `COPILOT_AGENT_SESSION_ID`.
Pass `--no-record` to report without appending to the log.

## Decisions and confirmations

| Decision | Proposal | Human checkpoint |
| --- | --- | --- |
| Tracker | Match the remote, otherwise offer local markdown | Confirm the tracker and exact target repository |
| Labels | Keep five canonical role names | Ask if a tracker consumer is installed; collect overrides on request |
| Domain layout | Single-context glossary and ADR directory | Ask about multi-context only when the codebase has several contexts |
| Publication | Preview config, instruction block, migrations, and missing labels | Approve the exact writes before they occur |

Tracker consumers include `triage`, `to-spec`, `to-tickets`, and `wayfinder`.
Planning needs label configuration even when `/triage` is absent.

GitHub and GitLab require a reachable, confirmed project. Local markdown needs
no remote and uses `.scratch/<feature>/spec.md` plus one file per implementation
ticket under `.scratch/<feature>/issues/`.

For another tracker, describe read, create, comment, state/label, parent, blocking,
and frontier operations. Mark unsupported capabilities and agree on explicit
fallbacks. Prose instructions configure these skills; they do not add a git-loopy
tracker adapter. Native parentage and blocking are separate capabilities.

## Outputs

| Artifact | Location |
| --- | --- |
| Tracker operations and limits | `docs/agents/issue-tracker.md` |
| Domain layout and consumer rules | `docs/agents/domain.md` |
| Label mapping, when a tracker consumer is installed | `docs/agents/triage-labels.md` |
| Configuration pointers | One approved `## Agent skills` block in a harness-read instruction file |

Prefer an existing `.github/copilot-instructions.md`, otherwise `AGENTS.md`.
When neither exists, the human chooses which harness-read file to create.
Existing `CLAUDE.md` is an option only for a harness that reads it.

Domain docs are lazy: `/domain-modeling` creates a glossary when the first term
resolves and an ADR only for a qualifying decision. Empty domain files are not
setup outputs. Setup finishes by reading back its output and returning exact
repository-relative paths, missing dependencies, and unsupported operations.

## Common questions

**Does it create labels?**

After approval, GitHub/GitLab setup lists existing names with pagination and
creates only missing configured labels: the five mapped roles, fixed assertions,
and seven task types. It preserves existing colors and descriptions, and reports
listing or creation failures. Local markdown records vocabulary without remote
writes. `wayfinder:` labels are separate and must be approved before charting.

**What happens to legacy `CONTEXT.md` or `CONTEXT-MAP.md`?**

Setup previews moves to `GLOSSARY.md` / `GLOSSARY-MAP.md`, including per-context
references. Tracked sources use `git mv` only when destinations are absent;
untracked sources need an explicit move. Collisions preserve both files for
human resolution. Declined migrations leave files in place and configure their
actual paths.

**Can I re-run it?**

Yes. Re-run to preview refreshed templates or switch trackers, preserving local
customizations. Normal edits can be made directly in `docs/agents/*.md`.
No user-level or global configuration is changed.

**Does configuration make every tracker compatible with git-loopy?**

No. Confirm support in the installed Planner before handing it an issue URL or
local path. Unsupported capabilities and API errors are distinct: a permission
failure is a blocker, not permission to silently use body links.

## It's working if

- The instruction file points at the written configuration exactly once.
- Planning has mapped labels even without `/triage`.
- Existing instructions, labels, and glossary files remain intact.
- The completion report identifies the config artifacts and remaining limits.
- No skill file, installation, hook, or global configuration changed.

## Where it fits

Setup supplies configuration to [triage](./triage.md), [wayfinder](./wayfinder.md),
[to-spec](./to-spec.md), and [to-tickets](./to-tickets.md).
[domain-modeling](./domain-modeling.md) later fills the configured glossary and
ADR layout as decisions resolve.
