# git-loopy skills

Agent skills for git-loopy: an engineering workflow from idea to ship.

Every public skill is a directory under [`skills/`](../../skills) containing a `SKILL.md`. They install into any
agent supported by the [`skills` CLI](https://www.skills.sh) — GitHub Copilot CLI, Claude Code,
Codex, Cursor, and others — directly from [`bradcstevens/git-loopy`](https://github.com/bradcstevens/git-loopy).

The engineering workflow here is primarily inspired by
[mattpocock/skills](https://github.com/mattpocock/skills), adapted and extended for this toolchain.
This repository is the sole authoring home of the **Skills project**
([ADR-0109](../adr/0109-git-loopy-owns-the-skills-project.md)) — see [Provenance](#provenance).

## Install

```bash
# every top-level public skill in this repo (45 top-level; nested Foundry skills included inside their parent)
npx skills add bradcstevens/git-loopy

# a single Standalone installation (works without sibling Skills or a Runner)
npx skills add bradcstevens/git-loopy --skill tdd

# an individually selectable nested Foundry skill
npx skills add bradcstevens/git-loopy --skill deploy-model

# see the 45 top-level public Skills, or add --full-depth for all 49 selectable names
npx skills add bradcstevens/git-loopy --list
npx skills add bradcstevens/git-loopy --list --full-depth
```

Installs land in the current project by default (`.agents/skills/` for GitHub Copilot, Codex and
Cursor; `.claude/skills/` for Claude Code). Add `-g` to install globally for your user, and
`-a <agent>` to target one agent:

```bash
npx skills add bradcstevens/git-loopy --skill tdd -g -a github-copilot -y
```

To pull down later published `main` changes:

```bash
npx skills update
```

## Agent profiles

[`profiles/`](../../profiles) carries git-loopy's seven Task-type profiles beside the
Skills. They are role definitions, not Skills or interactive `agents/*.agent.md`
personas: `npx skills add` installs only public Skills, not these profiles. Their frontmatter
declares Required Skills, Permitted Skills and access; model selection stays with
git-loopy's Routing.

Profile, Skill, and Runner edits land together in one pull request here: validate
live changes offline with `uv run --project git-loopy/python python -m git_loopy.skill_candidate`,
run `bash scripts/validate-skills.sh`, and rebuild the Python Runner to capture a
new **Catalog snapshot** ([ADR-0109](../adr/0109-git-loopy-owns-the-skills-project.md)). See
[PRD: Agent profiles](https://github.com/bradcstevens/git-loopy/issues/821).

## Start here

Two entry points orient the workflow:

- **[`/ask`](../../skills/ask/SKILL.md)** — choose a workflow for a goal. Use the
  tracker and Git to confirm the state of active work.
- **[`/setup-git-loopy-skills`](./setup-git-loopy-skills.md)** — run once per repo before
  tracker-dependent work. It records where issues live, what the roles are called, and where
  domain docs sit. It does not install the other skills or activate git-loopy.

The main flow runs idea → ship: `/grill-with-docs` → `/to-spec` → decomposition → `/implement` →
`/code-review` → `/push`. Decomposition is a fresh `git-loopy plan <spec>` when the tracker is
supported, the repository has tracker instructions and chain hook configuration, and `git-loopy`
is on `PATH`. The Planner reads the published spec, not the preceding conversation. The fallback
is `/to-tickets` in the current conversation. [Skill connections](./skill-connections.md)
lists the inputs, companions and output of every skill, including standalone tools.

## Skills

Skills marked `automatic` are model-invoked — the agent reaches for them on its own when the
situation matches. The rest you invoke by name.

For model operations, use the [selection and migration guide](./model-skills.md)
to compare the three skills' results, target authority and optional review costs.

<!-- skills:start -->

| Skill | Invoke | What it does |
| --- | --- | --- |
| ask | `/ask` | Choose a skill or workflow for your goal. |
| [chief-of-staff](./chief-of-staff.md) | `/chief-of-staff` | Delegate the work to fresh subagents and remember what it taught you in a dated wiki, so the next session picks up the thread. |
| [code-review](./code-review.md) | automatic | Review the changes since a fixed point (commit, branch, tag, or merge-base) along two axes: Standards (does the code follow this repo's documented coding standards?) and Spec (does the code match what the originating issue/spec asked for?). |
| [codebase-design](./codebase-design.md) | automatic | Shared vocabulary for designing deep modules. |
| [diagnosing-bugs](./diagnosing-bugs.md) | automatic | Diagnosis loop for hard bugs and performance regressions. |
| [domain-modeling](./domain-modeling.md) | automatic | Build and sharpen a project's domain model. |
| [ghcp-handoff](./ghcp-handoff.md) | `/ghcp-handoff` | Hand the current conversation off to a fresh background agent that picks up the work immediately. |
| git-workflow-and-versioning | automatic | Git workflow for code changes, branches, atomic commits, conflict resolution, parallel worktrees, pull requests, pushes, and versioning. |
| github-repo-setup | `/github-repo-setup` | Scaffold a project and publish its initial GitHub repository. |
| [grill-me](./grill-me.md) | `/grill-me` | A relentless interview to sharpen a plan or design. |
| [grill-with-docs](./grill-with-docs.md) | `/grill-with-docs` | A relentless interview to sharpen a plan or design, which also creates docs (ADR's and glossary) as we go. |
| [grilling](./grilling.md) | automatic | Grill the user relentlessly about a plan, decision, or idea. |
| [handoff](./handoff.md) | `/handoff` | Compact the current conversation into a handoff document for another agent to pick up. |
| [implement](./implement.md) | automatic | Implement a piece of work based on a spec or set of tickets. |
| [implement-spec](./implement-spec.md) | `/implement-spec` | Implement the result of /to-spec and /to-tickets in code. |
| [improve-codebase-architecture](./improve-codebase-architecture.md) | `/improve-codebase-architecture` | Scan a codebase for deepening opportunities, present them as a visual HTML report, then grill through whichever one you pick. |
| [loop-me](./loop-me.md) | `/loop-me` | Grill me about specs for the workflows I want to build, within this workspace. |
| mermaid-diagrams | automatic | Comprehensive guide for creating software diagrams using Mermaid syntax. |
| microsoft-code-reference | automatic | Look up Microsoft API references, find working code samples, and verify SDK code is correct. |
| microsoft-docs | automatic | Understand Microsoft technologies by querying official documentation. |
| microsoft-foundry | automatic | Deploy, evaluate, and manage Foundry agents end-to-end: Docker build, ACR push, hosted/prompt agent create, container start, batch eval, continuous eval, prompt optimizer workflows, agent.yaml, dataset curation from traces. |
| [model-roster](./model-roster.md) | `/model-roster` | Repair git-loopy's SDK-pinned roster and mirrors by default, change only explicitly requested values in one Config scope, or audit without writes. |
| [model-routing](./model-routing.md) | `/model-routing` | Research and apply model profiles, replay a saved decision, or refresh the roster, scorecard and runtime settings together. |
| [model-scorecard](./model-scorecard.md) | `/model-scorecard` | Compare verified model evidence by role; preview skill sizing or refresh the scorecard, effective picks and matching agents without changing runtime settings. |
| perfect-docs | automatic | The target state for a library's documentation site: quick starts, Learn, Guides and Reference, one home per fact, concepts taught in learning-graph order, every code example checked against the source, every export covered, rigorous cross-links, redirects for every moved URL. |
| playwright-cli | automatic | Automates browser interactions for web testing, form filling, screenshots, and data extraction. |
| [pr](./pr.md) | automatic | Use when writing a PR body. |
| [prototype](./prototype.md) | automatic | Build a throwaway prototype to answer a design question. |
| [push](./push.md) | automatic | Publish current work by staging intended changes, committing, pushing, and opening a pull request when needed. |
| [research](./research.md) | automatic | Investigate a question against high-trust primary sources and capture the findings as a Markdown file in the repo. |
| [retro](./retro.md) | `/retro` | Conduct a retrospective on a coding session. |
| [setup-git-loopy-skills](./setup-git-loopy-skills.md) | `/setup-git-loopy-skills` | Configure this repo for the engineering skills: set up its issue tracker, triage label vocabulary, and domain doc layout. |
| [show-me](./show-me.md) | automatic | Help the user understand the current topic visually with concise diagrams, code-shape sketches, and focused HTML artifacts. |
| software-factory | automatic | Shared language for designing a software factory: the tasks it runs and the services it plugs into. |
| [sync-branch](./sync-branch.md) | `/sync-branch` | Synchronize the current branch with its upstream, keeping every local change and commit. |
| [tdd](./tdd.md) | automatic | Test-driven development. |
| [teach](./teach.md) | `/teach` | Teach the user a new skill or concept, within this workspace. |
| [to-questionnaire](./to-questionnaire.md) | `/to-questionnaire` | Turn a decision you can't fully answer into a questionnaire for someone else to fill in. |
| [to-spec](./to-spec.md) | `/to-spec` | Turn the current conversation into a spec and publish it to the project issue tracker: no interview, just synthesis of what you've already discussed. |
| [to-tickets](./to-tickets.md) | `/to-tickets` | Break a plan, spec, or the current conversation into a set of tracer-bullet tickets, each declaring its blocking edges, published to the configured tracker (edges as text in one file per ticket locally, or native blocking links on a real tracker). |
| [triage](./triage.md) | `/triage` | Move issues and external PRs through a state machine of triage roles, categorise, verify, grill if needed, and write agent-ready briefs. |
| [wait-what](./wait-what.md) | automatic | Stop. |
| [wayfinder](./wayfinder.md) | `/wayfinder` | Plan a huge chunk of work (more than one agent session can hold) as a shared map of decision tickets on your issue tracker, and resolve them one at a time until the way to the destination is clear. |
| [wizard](./wizard.md) | automatic | Generate an interactive bash wizard that walks a human through steps only they can perform. |
| [writing-for-agents](./writing-for-agents.md) | automatic | Writing documents for agents. |

<!-- skills:end -->

## Repo layout

```
skills/<name>/SKILL.md    the public Skill itself — what `npx skills add` and the Catalog snapshot read
skills/<name>/agents/     per-agent interface and policy overrides
profiles/                 role profiles (bugfix, chore, docs, implementation, planning, review, test)
docs/skills/<name>.md     the long-form Skill guide: what it does, when to reach for it, where it fits
docs/skills/adr/          archived architecture decision records (ADR-0001..0010) from the former Skills repo
docs/adr/                 active architecture decision series for the combined git-loopy repository
docs/agents/              repo config the skills read: issue tracker, triage labels, domain docs, authoring
GLOSSARY.md               the active domain vocabulary (archived Skills glossary at docs/skills/source/GLOSSARY.md)
scripts/                  maintainer generators, linters, link helper, and authoring test suites
agents/                   opt-in interactive custom agents (`*.agent.md`, outside automatic discovery)
.github/hooks/            destination completion hooks (personal helper first, checkout fallback second)
scripts/upstream-sync/    inactive archived upstream-sync prompts, memory, config, and workflows
.github/workflows/        CI: runner-family-gate.yml and skills-authoring-gate.yml
```

## Development

```bash
bash scripts/validate-skills.sh                       # consolidated authoring, drift, reader, and 49-Skill isolation gate
node scripts/build-readme.mjs                         # regenerate the skill index above
python3 scripts/sync-shared-skill-resources.py --write # project shared procedures, helpers, and notices
python3 scripts/sync-model-inventory.py --write       # project shared model inventory and role guides
scripts/list-skills.sh                                # list every public SKILL.md path
scripts/link-skills.sh --copilot-home ~/.copilot      # symlink skills/ and agents/ into an interactive client only
```

`scripts/validate-skills.sh` requires prepared runtime Python and Copilot CLI readers
(`MODEL_ROUTING_RUNTIME_PYTHON` and `MODEL_ROUTING_COPILOT`, defaulting to
`git-loopy/python/.venv/bin/python` and `copilot >= 1.0.125`) and runs every
drift check, offline helper suite, and sequential standalone installation proof.
Run a single suite directly when iterating, for example
`python3 scripts/test-upstream-sync.py`. See
[`docs/agents/skills-repository.md`](../agents/skills-repository.md) for the full
contributor workflow.

Other entry points under `scripts/`: `generate-shell-env.sh` (see Shell wrappers),
`agent-iteration.py` (the shared `/iterate` helper for agent-opened PRs),
`review-clean-record.py` (creates and matches the review-clean evidence record), and
`upstream-sync.py` (the inactive archived upstream-sync controller). Test inputs live in `scripts/fixtures/`.

### Archived upstream-sync loop

The former scheduled loop that synced `bradcstevens/git-loopy-skills` with
`mattpocock/skills` releases is archived and inactive under `scripts/upstream-sync/`;
its historical design notes remain in [upstream-sync-loop.md](./upstream-sync-loop.md).
Its pure offline controller tests still run via `python3 scripts/test-upstream-sync.py`.

`scripts/link-skills.sh` is a maintainer convenience for testing local Skill edits in an interactive
client — it symlinks `skills/` into `<copilot-home>/skills` and opt-in `agents/*.agent.md` into
`<copilot-home>/agents` (`~/.copilot` by default), refusing non-symlink collisions and refusing to
touch git-loopy's managed `<config-home>/git-loopy/` installation. Run it from a trusted checkout,
never against a Run's managed catalog. It is not a supported installer; use `npx skills add` for
standalone Skills or `git-loopy init` / `git-loopy update` for the Runner's managed catalog.

## Shell wrappers

Some skills are worth a shell function so they can be launched straight from a prompt with model,
effort and context pinned. `scripts/generate-shell-env.sh` writes `git-loopy.env` at the repo
root — a sourceable file that exports the pinned defaults and defines one function per wrapper.
It touches nothing outside this repository: no rc files, no `$HOME`. The generated file is
git-ignored, so it belongs to a working copy rather than to the repo.

```bash
scripts/generate-shell-env.sh          # write ./git-loopy.env
scripts/generate-shell-env.sh --print  # write to stdout instead
source git-loopy.env                   # load the wrappers into the current shell
```

Then, for the rest of that shell session:

```bash
wayfinder                       # open a session on the /wayfinder skill
wayfinder <loose idea>          # chart a new map
wayfinder <map> [ticket]        # work through an existing map
to-spec                         # synthesize the conversation into a spec
```

The `to-tickets` persona and shell wrapper are retired. In a configured repository,
run `git-loopy plan <spec>` for a fresh interactive Planner session. The `/to-tickets`
Skill remains available as its procedure and as the fallback elsewhere.

The wrappers call `co` when it is defined and fall back to the `copilot` binary otherwise, so the
file loads in both zsh and bash. `GIT_LOOPY_MODEL`, `GIT_LOOPY_EFFORT` and `GIT_LOOPY_CONTEXT` are
exported with the pinned defaults (`gpt-6.1-sol`, `xhigh`, `long_context`) and can be overridden
before sourcing or per invocation; `GIT_LOOPY_CLI` overrides which CLI is launched.

## Provenance

**Upstream inspiration — [mattpocock/skills](https://github.com/mattpocock/skills).** The
engineering set here (the idea → ship flow, the grill/spec/tickets/implement/review chain, and the
deep-module and domain vocabulary that runs underneath it) is primarily inspired by that repo, which
is MIT licensed. Skills have been renamed, rewritten, and extended for this toolchain. The
[`/ask`](../../skills/ask/SKILL.md) skill guides you through the available workflows, and
[`setup-git-loopy-skills`](./setup-git-loopy-skills.md) configures this toolchain. Anything Azure,
Microsoft, or Copilot-CLI specific originates here rather than upstream.

**Authoring home and history — [git-loopy](https://github.com/bradcstevens/git-loopy).** Under
[ADR-0109](../adr/0109-git-loopy-owns-the-skills-project.md), `bradcstevens/git-loopy` owns the
**Skills project**, preserving the 457-commit Git history imported from
[`bradcstevens/git-loopy-skills`](https://github.com/bradcstevens/git-loopy-skills) (recorded in
[`import-provenance.json`](./import-provenance.json)). Pre-cutover Releases continue to resolve
their historical commits from `bradcstevens/git-loopy-skills`, which remains read-only.

Skills that own a tracked transition leave evidence on its ticket so the next session can read
the outcome. Nested helpers return to their caller instead. Every individually selectable Skill
works standalone without sibling Skills or git-loopy; tracker-backed modes still require their
configured tracker and CLI prerequisites.

## License

[MIT](../../LICENSE). Portions are derived from
[mattpocock/skills](https://github.com/mattpocock/skills), also MIT licensed; both copyright notices
are retained in [LICENSE](../../LICENSE) and in each Skill's `LICENSE`.
