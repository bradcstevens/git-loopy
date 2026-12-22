> **Archived.** Historical contributor instructions imported from
> `bradcstevens/git-loopy-skills` ([`import-provenance.json`](../import-provenance.json)).
> For active contributor guidance in the combined repository, see root
> [`AGENTS.md`](../../../AGENTS.md) and
> [`docs/agents/skills-repository.md`](../../agents/skills-repository.md).

# AGENTS.md

Guidance for coding agents working in this repository.

## Feedback loops

Run the loops your change touches before committing. A git-loopy **Integration**
also runs every row below, top to bottom and fail-fast, over the merged worktree,
so each row is a blocking gate and none may reach the network. Commands are
relative to the repository root and resolve their tools through `PATH`.

| Loop | Command | When to run |
| --- | --- | --- |
| Skill validation and script suites | `scripts/validate-skills.sh` | Any change under `skills/`, `profiles/`, `docs/`, `scripts/`, `.github/agents/` or `.github/hooks/`, or edits `.gitignore` |
| README skill index | `node scripts/build-readme.mjs --check` | Any change that adds, removes, renames or re-describes a skill, changes its invocation mode, adds or removes `docs/<skill>.md`, or edits `scripts/build-readme.mjs`, `scripts/lint-skills.rb`, `.gitignore` or `README.md` |

Skill lint and the README index use Ruby's bundled Psych parser. Neither gate
installs packages. Lint validates YAML, Copilot headers and packaged local links;
`scripts/test-lint-skills.py` exercises both CLIs in disposable local repositories.
Metadata values are strings, with one compatibility extension: the upstream
`metadata.credits` attribution record can map strings to strings. Preserve that
record in pinned skills. `scripts/skill-link-exceptions.json` lists exact,
repository-relative targets for intentional cross-skill links. Projected headers
may use `effort: null` for no effort control; `model: auto` may omit `context`.
The offline Markdown subset accepts next-line link titles and skips comments,
code spans and fenced/indented examples; it is not a full Markdown renderer.

Hook suites must invoke the resolver from a throwaway fixture repository, not this
checkout. The invocation logger uses the process working directory to find the
primary checkout's `.git-loopy/hook-invocations.jsonl`; a fixture payload's `cwd`
does not isolate that log. `scripts/test-chain-hook.sh` asserts that every resolver
call appears in its fixture repository's log.

When changing hook-suite isolation, run the full validation loop from a linked
worktree. Snapshot the primary checkout's hook invocation log before and after,
compare its contents (not just its line count), and record both line counts in
the pull request. Do not truncate or restore the live log to make the check pass.

## Skill headers

Every `SKILL.md` names the GitHub Copilot model, reasoning effort and context size
to choose in `/model` before running the skill, directly after its `description`:

```yaml
model: claude-opus-5.5
effort: medium
context: 1M
```

These values are generated, so do not hand-tune them. `skills/model-scorecard/profiles.json`
maps each skill to the role whose work it is, `/model-scorecard` scores that role and fits
the context to the skill's measured runs (`references/skill-headers.json`), and its build
automatically runs `skills/model-scorecard/scripts/sync_skill_headers.py --write` to update the
headers and `.github/agents/<skill>.agent.md`. `/model-routing` uses that same projection
with its decision map. A new skill needs a `skills` entry in `profiles.json`, a header and
a generated same-named agent. Run the projection rather than hand-tuning them.

The public model family is `model-roster`, `model-scorecard` and `model-routing`.
The scorecard owns inventory and projection helpers; routing owns the decision
guard, current-role guide and optional reviewer. Standalone installs use bundled
copies, not sibling-skill imports. After changing shared resources, run
`python3 scripts/sync-model-inventory.py --write`; validation checks for drift.
Do not restore retired skills or helper owners as dependencies.

Explicit user selections can be recorded in `references/skill-headers.json` with
`selection_source: "user"` and a supported `tier`, then projected normally.
Their context sizes are advisory labels, not new model capabilities; `auto` omits
a fixed context size. A fresh scorecard build replaces these one-off selections.

`to-tickets` is the exception: its interactive persona is retired in favor of
git-loopy's Planner. Keep the Skill and its model mapping for the Planner and
non-git-loopy fallback; the projection guards against recreating its persona.

Agent `model` and `reasoning-effort` are runtime fields. Context is advisory metadata,
not an agent runtime setting: each agent includes an exact CLI launch command applying
all three settings. Preserve hand-written agent instructions outside the generated
`model-scorecard` block. The `*-agent` chain carriers remain independently managed.

## Positional parameters in `SKILL.md`

Before an agent reads a `SKILL.md`, the skill loader replaces `$0`, `$1`, ... with the
words typed after the slash command, or with nothing when there are none, and
`$ARGUMENTS` with all of them. Shell in a `SKILL.md` must therefore write a positional
parameter braced, as `"${1}"`, which the loader leaves alone, or live in a bundled
script the skill copies. `scripts/validate-skills.sh` rejects an unbraced `$1`.

## Agent skills

### Issue tracker

Issues live in this repo's GitHub Issues, managed with the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary — `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`, plus the non-renameable `parallel-safe`, `priority`, and `idea` assertions. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context — one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
