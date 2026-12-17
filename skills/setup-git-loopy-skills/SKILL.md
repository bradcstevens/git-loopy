---
name: setup-git-loopy-skills
description: "Configure this repo for the engineering skills: set up its issue tracker, triage label vocabulary, and domain doc layout. Run once before first use of the other engineering skills."
model: claude-sonnet-5.5
effort: medium
context: 200K
disable-model-invocation: true
---

# Setup Git Loopy Skills

Begin with read-only exploration. A repository without a GitHub remote can use
GitLab or local markdown; repository creation is a separate, human-approved action.

Scaffold the per-repo configuration that the engineering skills assume:

- **Issue tracker**: where issues live (GitHub by default; local markdown is also supported out of the box)
- **Triage labels**: the strings used for the five canonical triage roles
- **Domain docs**: where `GLOSSARY.md` and ADRs live, and the consumer rules for reading them

This is a prompt-driven skill, not a deterministic script. Explore, present what you found, confirm with the user, then write.

## Process

### 1. Explore

Look at the current repo to understand its starting state. Read whatever exists; don't assume:

- `git remote -v` and `.git/config`: is this a GitHub repo? Which one?
- `AGENTS.md`, `.github/copilot-instructions.md`, and `CLAUDE.md`: which instruction file does this harness read? Is there already an `## Agent skills` section?
- `GLOSSARY.md` and `GLOSSARY-MAP.md` at the repo root, and legacy `CONTEXT.md` / `CONTEXT-MAP.md`. Offer history-preserving migration only when the destination is absent. Include per-context files referenced by a map and the references that need updating. For untracked sources, propose an explicit move rather than `git mv`. On a collision, preserve both and ask the user to resolve it. If migration is declined, record the actual legacy paths in the domain doc.
- `docs/adr/` and any `src/*/docs/adr/` directories
- `docs/agents/`: does this skill's prior output already exist?
- `.scratch/`: a sign that a local-markdown issue tracker convention is already in use
- Discover installed skills with `python3 <active-setup-skill-directory>/discover-skills.py`, using this loaded skill's directory, not the consumer checkout's `skills/` folder. Combine its results with the runtime's available-skills list (which can include plugins). A directory counts only when it contains `SKILL.md`. Check `triage`, `to-spec`, `to-tickets`, `wayfinder`, `grilling`, and `domain-modeling`; report missing dependencies without installing them.
- [Bounded contexts](https://martinfowler.com/bliki/BoundedContext.html), in the DDD sense. Almost every repo has just one.

### 2. Present findings and ask

Summarise what's present and what's missing. Then take the sections in order. One section, one answer, then the next.

Lead each section with the recommended answer so the user can accept it in a word.
Skip Section B only when no tracker consumer is installed, and skip the layout
question in Section C when there is only one bounded context.

**Section A: Issue tracker.**

> Explainer: The "issue tracker" is where issues live for this repo. Skills like `to-tickets`, `triage`, and `to-spec` read from and write to it. They need to know whether to call `gh issue create`, write a markdown file under `.scratch/`, or follow some other workflow you describe. Pick the place you actually track work for this repo.

Default posture: these skills were designed for GitHub. If a `git remote` points at GitHub, propose that. If a `git remote` points at GitLab (`gitlab.com` or a self-hosted host), propose GitLab. Otherwise (or if the user prefers), offer:

- **GitHub**: issues live in the repo's GitHub Issues (uses the `gh` CLI)
- **GitLab**: issues live in the repo's GitLab Issues (uses the [`glab`](https://gitlab.com/gitlab-org/cli) CLI)
- **Local markdown**: issues live as files under `.scratch/<feature>/` in this repo (good for solo projects or repos without a remote)
- **Other** (Jira, Linear, etc.): ask the user to describe the workflow in one paragraph; the skill will record it as freeform prose

Record the choice in `docs/agents/issue-tracker.md`. The GitHub and GitLab templates carry a "PRs as a request surface" flag, defaulted **off**. Leave it off: a user who wants external PRs in the triage queue can flip the flag in the file later.

A GitHub or GitLab tracker needs a reachable repo. If no remote points at that
host, ask for the target URL and approval for the exact remote change; preserve
existing remotes. Verify the selected target with `gh repo view` / `glab repo view`
before proposing writes. Stop on failure. In a fork, confirm the destination,
then scope tracker commands explicitly to that project.

For "other", require read, create, comment, state/label, parent, blocking, and
frontier operations, with an explicit unsupported marker and agreed fallback for
missing capabilities. These instructions configure skills; they do not add a
git-loopy tracker adapter or prove Planner support.

**Section B: Triage label vocabulary.** Run this section when any installed tracker
consumer (`triage`, `to-spec`, `to-tickets`, or `wayfinder`) needs the vocabulary.
Skip only when none is available. Planning without `/triage` still needs roles.

Ask exactly one initial question:

> Do you want to keep the default triage labels? (recommended: **yes**)

The defaults are the five canonical roles, each label string equal to its name: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. On **yes**, write them as-is. Only if the user says no, usually because their tracker already uses other names (e.g. `bug:triage` for `needs-triage`), collect the overrides so `triage` applies existing labels instead of creating duplicates.

**Section C: Domain docs.** Default to **single-context** (one `GLOSSARY.md` + `docs/adr/` at the repo root). This fits almost every repo; write it without asking.

Offer **multi-context** (a root `GLOSSARY-MAP.md` pointing to per-context `GLOSSARY.md` files) only when exploration found several bounded contexts. Then confirm which layout they want.

### 3. Confirm and edit

Show the user a draft of:

- The instruction file and `## Agent skills` block selected by step 4
- The contents of `docs/agents/issue-tracker.md`, `docs/agents/domain.md`, and `docs/agents/triage-labels.md` (the last only when Section B ran)
- Exact migration moves/reference changes and missing remote labels to create

Wait for approval of the draft before writing files, moving legacy docs, or
creating labels. Tracker choice alone is not approval for those writes.

### 4. Write

**Select the instruction file during the preview:**
- Prefer `.github/copilot-instructions.md` when it already exists, otherwise `AGENTS.md`.
- If neither exists, ask which harness-read file to create. An existing `CLAUDE.md`
  is an option only for a harness that reads it.
- If multiple files carry setup blocks, agree on one authoritative block and
  preserve unrelated instructions.

If an `## Agent skills` block already exists in the chosen file, update its contents in-place rather than appending a duplicate. Don't overwrite user edits to the surrounding sections.

The block:

```markdown
## Agent skills

### Issue tracker

[one-line summary of where issues are tracked]. See `docs/agents/issue-tracker.md`.

### Triage labels

[one-line summary of the label vocabulary]. See `docs/agents/triage-labels.md`.

### Domain docs

[one-line summary of layout: "single-context" or "multi-context"]. See `docs/agents/domain.md`.
```

On GitLab, end the `### Issue tracker` summary with: "Write merge request (MR) descriptions with the `pr` skill."

Include the `### Triage labels` sub-block and doc when Section B ran. Otherwise
omit them; preserve existing configuration on re-runs unless its removal was approved.

When Section B ran on GitHub or GitLab, create each configured label the tracker lacks (`gh label create` / `glab label create`).

Then write the docs files using the seed templates in this skill folder as a starting point:

- [issue-tracker-github.md](./issue-tracker-github.md): GitHub issue tracker
- [issue-tracker-gitlab.md](./issue-tracker-gitlab.md): GitLab issue tracker
- [issue-tracker-local.md](./issue-tracker-local.md): local-markdown issue tracker
- [triage-labels.md](./triage-labels.md): label mapping (when Section B ran)
- [domain.md](./domain.md): domain doc consumer rules + layout

For "other" issue trackers, write `docs/agents/issue-tracker.md` from scratch using the user's description.

### 5. Done

Read back the written docs, instruction pointers, approved migrations, and label
names. Return their exact repository-relative paths and any unsupported tracker
operations or missing skill dependencies. Domain files themselves are created
lazily by `/domain-modeling`, not as empty scaffolding.

Report config completion separately from chain readiness. This procedure does
not install skills, scaffold hooks, or launch git-loopy. A tracker doc alone
does not make the Planner handoff ready. The bundled scripts support existing
repository hooks and tracked reviews; configuration does not activate them.

The user can edit `docs/agents/*.md` later or re-run setup to preview a refresh.
Preserve local customizations rather than replacing them wholesale with seeds.
