---
name: setup-git-loopy-skills
description: "Configure this repo for the engineering skills: set up its issue tracker, triage label vocabulary, and domain doc layout. Run once before first use of the other engineering skills."
model: gpt-6.1-sol
effort: low
context: 272K
disable-model-invocation: true
---

# Setup Git Loopy Skills

Call the Skill tool `github-repo-setup` to initialize the repository if the directory is not already a GitHub repository.

Scaffold the per-repo configuration that the engineering skills assume:

- **Issue tracker**: where issues live (GitHub by default; local markdown is also supported out of the box)
- **Triage labels**: the strings used for the five canonical triage roles
- **Domain docs**: where `GLOSSARY.md` and ADRs live, and the consumer rules for reading them

This is a prompt-driven skill, not a deterministic script. Explore, present what you found, confirm with the user, then write.

## Process

### 1. Explore

Look at the current repo to understand its starting state. Read whatever exists; don't assume:

- `git remote -v` and `.git/config`: is this a GitHub repo? Which one?
- `AGENTS.md` and `CLAUDE.md` at the repo root: does either exist? Is there already an `## Agent skills` section in either?
- `GLOSSARY.md` and `GLOSSARY-MAP.md` at the repo root, and the legacy `CONTEXT.md` / `CONTEXT-MAP.md`. If a legacy file exists, offer to `git mv` it to its `GLOSSARY` name and rewrite those names in `docs/agents/domain.md`.
- `docs/adr/` and any `src/*/docs/adr/` directories
- `docs/agents/`: does this skill's prior output already exist?
- `.scratch/`: a sign that a local-markdown issue tracker convention is already in use
- Is the `triage` skill installed? (a `triage` skill folder alongside this one, or `triage` in your available skills.) This decides whether Section B runs at all.
- Monorepo signals: a `pnpm-workspace.yaml`, a `workspaces` field in `package.json`, or a populated `packages/*` with its own `src/`. These are present only in a genuinely large multi-package repo; their absence means single-context, which is almost every repo.

### 2. Present findings and ask

Summarise what's present and what's missing. Then take the sections in order. One section, one answer, then the next.

Lead each section with the recommended answer so the user can accept it in a word. Give a one-line explainer only when the choice genuinely branches; skip the section entirely when exploration already settled it (Section B when `triage` isn't installed, Section C when there's no monorepo).

**Before the sections, check chain prerequisites.**

Resolve the installed chain script before drafting any files. Start with the directory that
contains this installed `setup-git-loopy-skills` skill, then use its sibling
`next/scripts/chain.sh`; never assume that the current repository is the skill source. A local
`.agents/skills` installation takes precedence over a user installation. The candidate must
be an executable regular file. If no sibling chain script exists, tell the user that `/next`
must be installed alongside this skill and stop without writing a hook.

Set `setup_skill_dir` to the directory holding the active `SKILL.md`, then resolve and verify:

```bash
chain_script="$(cd "$setup_skill_dir/../next/scripts" && pwd)/chain.sh"
[ -f "$chain_script" ] && [ -x "$chain_script" ] ||
  { echo "Install /next beside /setup-git-loopy-skills before enabling the chain." >&2; exit 1; }
[ -f "$setup_skill_dir/git-loopy-agent-stop.py" ] ||
  { echo "The bundled agentStop helper is missing; reinstall /setup-git-loopy-skills." >&2; exit 1; }
```

Also give this warning before proceeding:

> Copilot silently does not run repository hooks in an untrusted folder. Verify that this
> repository's absolute path, or a parent path, is in Copilot's `trustedFolders` setting
> before relying on the chain. A fresh clone outside a trusted folder will otherwise look as
> though the hook trigger failed, with no error.

**Section A: Issue tracker.**

> Explainer: The "issue tracker" is where issues live for this repo. Skills like `to-tickets`, `triage`, and `to-spec` read from and write to it. They need to know whether to call `gh issue create`, write a markdown file under `.scratch/`, or follow some other workflow you describe. Pick the place you actually track work for this repo.

Default posture: these skills were designed for GitHub. If a `git remote` points at GitHub, propose that. If a `git remote` points at GitLab (`gitlab.com` or a self-hosted host), propose GitLab. Otherwise (or if the user prefers), offer:

- **GitHub**: issues live in the repo's GitHub Issues (uses the `gh` CLI)
- **GitLab**: issues live in the repo's GitLab Issues (uses the [`glab`](https://gitlab.com/gitlab-org/cli) CLI)
- **Local markdown**: issues live as files under `.scratch/<feature>/` in this repo (good for solo projects or repos without a remote)
- **Other** (Jira, Linear, etc.): ask the user to describe the workflow in one paragraph; the skill will record it as freeform prose

Record the choice in `docs/agents/issue-tracker.md`. The GitHub and GitLab templates carry a "PRs as a request surface" flag, defaulted **off**. Leave it off and don't raise it: a user who wants external PRs in the triage queue can flip the flag in the file later.

A GitHub or GitLab tracker needs a reachable repo. When the user picks one and no `git remote` points at that host, get the repo URL from them and wire it up (`git init` if needed, `git remote add origin <url>`) before going further. Done when `gh repo view` / `glab repo view` prints the project from inside this directory; if it can't, stop and tell the user what's missing.

**Section B: Triage label vocabulary.** Skip this section entirely if the `triage` skill isn't installed (exploration told you), since an uninstalled skill needs no labels.

If it is installed, ask exactly one question:

> Do you want to keep the default triage labels? (recommended: **yes**)

The defaults are the five canonical roles, each label string equal to its name: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. On **yes**, write them as-is. Only if the user says no, usually because their tracker already uses other names (e.g. `bug:triage` for `needs-triage`), collect the overrides so `triage` applies existing labels instead of creating duplicates.

Three further labels are written either way, and are **not** part of that question: `parallel-safe`, `priority`, and `idea`. None is a triage role or renameable; the runner and tracker readers use those exact strings, and no skill infers or applies them. `parallel-safe` asserts an issue is safe to work concurrently; `priority` asserts it should be worked ahead of older ones. Eligible issues are otherwise worked oldest first, by creation date, so a newly filed issue does not jump the queue unless a human labels it `priority`, and `priority` reorders only: it never substitutes for `ready-for-agent`, the AFK-ready body discriminator, or `parallel-safe`. `idea` marks a concluded grilling anchor and keeps it out of the triage and `ready-for-agent` queues.

Also record the closed seven-label `task-type:` taxonomy from [triage-labels.md](./triage-labels.md). Each ticket carries exactly one task-type label for its dominant risk; these labels are not triage roles and must not be renamed or extended.

**Section C: Domain docs.** Default to **single-context** (one `GLOSSARY.md` + `docs/adr/` at the repo root). This fits almost every repo; write it without asking.

Offer **multi-context** (a root `GLOSSARY-MAP.md` pointing to per-context `GLOSSARY.md` files) only when exploration found monorepo signals. Then confirm which layout they want.

### 3. Confirm and edit

Show the user a draft of:

- The `## Agent skills` block to add to whichever of `CLAUDE.md` / `AGENTS.md` is being edited (see step 4 for selection rules)
- The contents of `docs/agents/issue-tracker.md`, `docs/agents/domain.md`, and `docs/agents/triage-labels.md` (the last only when `triage` is installed)

Let them edit before writing.

### 4. Write

**Write to the file to edit:**
- If `AGENTS.md` exists, edit it.
- If it doesn't exist, create it.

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

Include the `### Triage labels` sub-block, and write `docs/agents/triage-labels.md`, only when `triage` is installed and Section B ran. When it isn't, both are omitted.

When Section B ran on GitHub or GitLab, create each configured label the tracker lacks (`gh label create` / `glab label create`).

Then write the docs files using the seed templates in this skill folder as a starting point:

- [issue-tracker-github.md](./issue-tracker-github.md): GitHub issue tracker
- [issue-tracker-gitlab.md](./issue-tracker-gitlab.md): GitLab issue tracker
- [issue-tracker-local.md](./issue-tracker-local.md): local-markdown issue tracker
- [triage-labels.md](./triage-labels.md): label mapping (only if `triage` is installed)
- [domain.md](./domain.md): domain doc consumer rules + layout

For "other" issue trackers, write `docs/agents/issue-tracker.md` from scratch using the user's description.

Create `.github/hooks/git-loopy-chain.json` from the approved draft. It must be valid JSON
with version `1` and two command hooks: `subagentStop` invokes
`.github/hooks/git-loopy-chain.sh complete` to close the finished run, while `agentStop`
invokes `.github/hooks/git-loopy-chain.sh reenter` to re-enter `/next` in the session that
launched a completed, unrouted run. Both hooks receive their event payload on standard input, so do not add a
redirection or a wrapper that changes it.

**Do not write an absolute path into the hook.** The hook file is committed, and the chain
script lives wherever the skill was installed, which differs on every machine and is absent
in CI. A committed absolute path is therefore correct only on the machine that generated it
and fails the hook validator everywhere else. Write the small resolver alongside it instead,
so the committed hook names a repository-relative path that exists in every clone. Also copy
the `agentStop` decision helper bundled with this skill:

```bash
mkdir -p .github/hooks
cat > .github/hooks/git-loopy-chain.sh <<'RESOLVER'
#!/usr/bin/env bash
set -euo pipefail
event=""
if [ "${1:-}" = "--event" ]; then
  event="${2:?missing hook event}"
  shift 2
fi
subcommand="${1:?usage: git-loopy-chain.sh [--event EVENT] <subcommand>}"
if [ -z "$event" ]; then
  case "$subcommand" in
    complete) event="subagentStop" ;;
    *) event="$subcommand" ;;
  esac
fi
payload="$(cat)"
logger="$(dirname "${BASH_SOURCE[0]}")/git-loopy-hook-log.sh"
log_invocation() {
  local exit_status="${1}" decision="${2}"
  [ -x "$logger" ] || return 0
  "$logger" --event "$event" --exit-status "$exit_status" --decision "$decision" \
    <<< "$payload" >/dev/null 2>&1 || :
}
candidates=(
  "${COPILOT_HOME:-$HOME/.copilot}/skills/next/scripts/chain.sh"
  "$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/skills/next/scripts/chain.sh"
)
for candidate in "${candidates[@]}"; do
  if [ -x "$candidate" ]; then
    set +e
    if [ "$subcommand" = "reenter" ]; then
      decision="$(python3 "$(dirname "${BASH_SOURCE[0]}")/git-loopy-agent-stop.py" <<< "$payload")"
    else
      decision="$("$candidate" "$subcommand" <<< "$payload")"
    fi
    chain_status=$?
    set -e
    log_invocation "$chain_status" "$decision"
    [ -z "$decision" ] || printf '%s\n' "$decision"
    exit "$chain_status"
  fi
done
log_invocation 0 '{"decision":"stand-down","reason":"chain-not-found"}'
echo "git-loopy chain hook: no chain.sh found; looked in ${candidates[*]}" >&2
exit 0
RESOLVER
cat > .github/hooks/git-loopy-hook-log.sh <<'LOGGER'
#!/usr/bin/env bash
set -euo pipefail

event=""
exit_status=""
decision=""
while [ "$#" -gt 0 ]; do
  case "${1}" in
    --event) event="${2:?missing event}"; shift 2 ;;
    --exit-status) exit_status="${2:?missing exit status}"; shift 2 ;;
    --decision) decision="${2?missing decision}"; shift 2 ;;
    *) exit 2 ;;
  esac
done
[ -n "$event" ] && [ -n "$exit_status" ] || exit 2
repository_root="$(
  git worktree list --porcelain |
    awk '/^worktree / { sub(/^worktree /, ""); print; exit }'
)"
[ -n "$repository_root" ] || exit 1
log_path="$repository_root/.git-loopy/hook-invocations.jsonl"
mkdir -p "$(dirname "$log_path")"
payload_file="$(mktemp "${TMPDIR:-/tmp}/git-loopy-hook-payload.XXXXXX")"
trap 'rm -f "$payload_file"' EXIT
cat > "$payload_file"
python3 - "$log_path" "$event" "$exit_status" "$decision" "$payload_file" <<'PY'
import datetime
import json
import sys

log_path, event, exit_status, output, payload_path = sys.argv[1:]
with open(payload_path, encoding="utf-8") as payload_file:
    payload_text = payload_file.read()
try:
    payload = json.loads(payload_text)
except json.JSONDecodeError:
    run = {"payload_valid": False, "payload_excerpt": payload_text[:512]}
else:
    if not isinstance(payload, dict):
        run = {"payload_valid": False, "payload_excerpt": payload_text[:512]}
    else:
        run = {
            "session_id": payload.get("sessionId"),
            "agent_id": payload.get("agentId"),
            "agent_type": payload.get("agentType"),
            "agent_name": payload.get("agentName"),
            "stop_reason": payload.get("stopReason"),
            "timestamp": payload.get("timestamp"),
        }
try:
    decision = json.loads(output)
except json.JSONDecodeError:
    if int(exit_status) == 0:
        decision = {"decision": "invalid-output", "output": output[:512]}
    else:
        decision = {"decision": "error", "exit_status": int(exit_status)}
record = {
    "logged_at": datetime.datetime.now(datetime.timezone.utc)
    .isoformat(timespec="seconds")
    .replace("+00:00", "Z"),
    "event": event,
    "run": run,
    "decision": decision,
}
with open(log_path, "a", encoding="utf-8") as log_file:
    log_file.write(json.dumps(record, separators=(",", ":")) + "\n")
PY
LOGGER
chmod +x .github/hooks/git-loopy-chain.sh .github/hooks/git-loopy-hook-log.sh
install -m 755 "$setup_skill_dir/git-loopy-agent-stop.py" \
  .github/hooks/git-loopy-agent-stop.py

# Keep runtime state local to this working copy.
if ! grep -qxF ".git-loopy/" .gitignore 2>/dev/null; then
  printf '%s\n' "" "# Runtime state for the repository-scoped chain." ".git-loopy/" >> .gitignore
fi
```

The resolver exits `0` when it finds nothing, because a non-zero hook would fail and disrupt
an agent that has nothing to do with the chain.

Build the draft once, then display that exact file:

```bash
hook_draft="$(mktemp "${TMPDIR:-/tmp}/git-loopy-chain.XXXXXX")"
python3 - "$hook_draft" <<'PY'
import json
import sys

hook_draft = sys.argv[1]
hook = {
    "version": 1,
    "hooks": {
        "subagentStop": [{
            "type": "command",
            "bash": ".github/hooks/git-loopy-chain.sh complete",
        }],
        "agentStop": [{
            "type": "command",
            "bash": ".github/hooks/git-loopy-chain.sh reenter",
        }],
    },
}
with open(hook_draft, "w", encoding="utf-8") as hook_file:
    json.dump(hook, hook_file, indent=2)
    hook_file.write("\n")
PY
cat "$hook_draft"
```

Only after the user approves that displayed JSON, write it in place:

```bash
mkdir -p .github/hooks
mv "$hook_draft" .github/hooks/git-loopy-chain.json
```

Always write the same `git-loopy-chain.json` path. If it already exists, replace only that
file with the approved hook rather than creating another hook file. Both the hook and its
resolver belong in the repository and should be committed with the other setup output. They
carry no machine-specific paths, so re-running setup on another clone reproduces the same two
files rather than churning them. If the user rejects the draft, delete `"$hook_draft"` and
leave the existing hook unchanged.

### 5. Done

Tell the user the setup is complete and which engineering skills will now read from these
files. State the hook path and the resolved chain script. Remind them that repository hooks
run only in trusted folders. Mention they can edit `docs/agents/*.md` directly later;
re-running this skill is only necessary if they want to switch issue trackers, update the
installed script path, or restart from scratch.
