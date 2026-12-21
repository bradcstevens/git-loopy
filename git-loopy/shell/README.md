# `git-loopy` shell Orchestrator

`git-loopy/shell/` is the **Bash** member of the git-loopy
[Runner family](../../docs/runners.md) — a **shippable phase-1 Orchestrator**
that implements the same language-neutral
[**Wrapper contract**](../../docs/wrapper-contract.md) as the Python reference
runner. It collects `ready-for-agent` issues, opens one fresh headless Copilot session
per **Iteration**, auto-closes finished issues, and keeps your work durable with
a **Checkpoint** and push — on **Linux** and **macOS**.

This is a self-contained quickstart. The behaviour every Orchestrator shares —
the [Wrapper contract](../../docs/wrapper-contract.md), the
[per-Iteration flow, and skill routing](../../docs/runners.md#per-iteration-flow)
— lives once in `docs/` and is linked here, not copied.

> **Phase-1 scope.** This port runs the complete autonomous loop with plain
> streamed output. The live dashboard (the shared `git-loopy-tui`), `config.toml`
> + `init`, OpenTelemetry, and Parallel mode are later-phase work tracked in
> [ADR-0013](../../docs/adr/0013-multi-language-runner-family.md); see
> [Runner family](../../docs/runners.md) for the roadmap.

---

## Prerequisites

| Requirement | Notes |
| --- | --- |
| **Bash 4+** | The Orchestrator uses associative arrays. Run `bash --version` to check. |
| **`jq`** | Required by the shell port for JSON. `brew install jq` / `apt-get install jq`. (The PowerShell port needs no `jq`.) |
| **Perl 5** | The usual way the Orchestrator restores a default SIGPIPE at the agent boundary — see below. |
| **`gh`**, authenticated | `gh auth login`. The default issue source is GitHub Issues. |
| **`git`** | On `PATH`. |
| **`copilot` >= 1.0.103** | GitHub Copilot CLI, signed in, with headless JSON-RPC protocol **3**. Install through your configured npm feed, then run `copilot` once to sign in. |

### Headless session adapter (resumption tracer bullet)

A Run owns one `copilot --headless --no-auto-update` stdio server, started before
its first work session. A protocol-3 `connect` handshake must succeed before any
work is sent. There is no prompt-mode fallback, TCP listener, SDK, or additional
runtime for the adapter: Bash and `jq` read and write Content-Length frames under
`LC_ALL=C`, counting UTF-8 bytes rather than characters.

Each Iteration creates a new session with memory disabled, the resolved Run-wide
model and effort, the default context tier, and the repository working directory.
The assembled prompt supplies the bound issue, recent commits, and resolved
`PROMPT.md`. No custom agents or profiles are registered. File permission hooks
are disabled so this adapter is the sole handler: ordinary requests are approved
once, not automatically or for the whole session. Named deny-tool entries and
legacy deny-skill entries are refused; built-in tool names come from their
`tool.execution_start` records. The permission kind (such as `shell`) also
matches the deny list, including when no tool name is available.
Configured Skill denials are also applied through `disabledSkills` at session
creation, including `--deny-tool 'skill(name)'`; `--deny-tool skill` excludes
the entire Skill tool through `excludedTools`. This keeps exposure restricted
without relying on a built-in Skill emitting a permission callback.
These creation-time exposure controls qualify the “only” wording in
[ADR-0103 decisions 5–6](../../docs/adr/0103-the-resumed-shell-path-speaks-headless-json-rpc-from-bash.md):
model, effort and context remain Run-wide, no custom agents or profiles are
introduced, and the adapter remains the sole permission handler. See the
[#1005 decision](https://github.com/bradcstevens/git-loopy/issues/1005#issuecomment-6378754787),
[implementation](https://github.com/bradcstevens/git-loopy/issues/1005#issuecomment-6379073827),
and [independent review](https://github.com/bradcstevens/git-loopy/issues/1005#issuecomment-6379132444).
If no permission request is emitted for a pre-excluded Skill, there is no denial
to record. The handler still refuses any matching request it receives.
The adapter accepts exact names/kinds and `skill(name)`, not Copilot's general
permission-selector language. Entries such as `shell(git push)`, `MyMCP(tool)`,
or wildcard selectors refuse the Run before starting a server. Use an exact
name/kind (for example `shell` to deny all shell tools) rather than silently
losing the restriction.
Every received permission request denied by the handler records
`tool.permission_denied` with `request_id`, `tool_call_id`, `tool_name`, and its
reason. Managed requests requiring a human are refused too.

The adapter's deadline covers session creation and work, not just the wait for a
reply. An overrun sends `session.abort` and attempts a bounded detach. An
acknowledged abort and detach keeps the server for the next fresh session;
transport failure or unacknowledged cleanup reclaims the server and its
descendants. A successful Iteration detaches its session;
Wind-down, exit, and INT/TERM/HUP reclaim the server tree. Protocol/transport errors
are reported as failed turns, never successful work. Git and tracker
reconciliation still decide progress. Once a failed turn reclaims the Run's only
server, that turn is reconciled normally; if further Iterations would be needed,
the Run ends explicitly as `preflight_failed` rather than starting a second
server or leaving an unfinished Iteration. An already reached Iteration cap or
Strike limit keeps its normal outcome.
The server does not inherit the TUI writer, so it cannot delay the helper's EOF
when the Run refuses work before normal Wind-down.
Subagent idle/error and assistant-message events do not complete or speak for
the root turn; their tool permission requests still pass through the handler.

This change does **not** activate the dormant path or claim history denial,
Sandbox enforcement, or Endings. Those are later slices of
[Spec #1001](https://github.com/bradcstevens/git-loopy/issues/1001).
The offline `test-headless-adapter.sh` and existing boundary suite use a scripted
server only. Live compatibility, hook precedence, managed policy, and process
ownership still require the human proofs in
[#1008](https://github.com/bradcstevens/git-loopy/issues/1008).

### The agent process gets a default SIGPIPE

The Orchestrator spawns the agent process with SIGPIPE at its **default**
disposition, so an agent whose downstream reader goes away dies instead of
collecting `EPIPE` on every write and deciding for itself whether to care.

Bash cannot promise that on its own: POSIX specifies that a signal which is
`SIG_IGN` when the shell starts cannot be restored by the `trap` builtin, and
being started under an ignored SIGPIPE is not exotic — every GitHub Actions
`run:` step inherits `SIG_IGN` from the Node-based runner that spawns it. Left
alone, that ignore passes through `exec` into the agent process and every tool
the agent starts.

So when — and only when — the Orchestrator was itself started with SIGPIPE
already ignored, the agent turn is launched behind the first of these that the
host can serve: GNU `env --default-signal=PIPE`, `perl`, or `python3`. Nothing
new is required: `perl` is already a prerequisite above, and on a host that can
serve none of the three the Run still proceeds, after one diagnostic on stderr
saying the boundary could not be restored.

### macOS ships Bash 3.2

Apple's `/bin/bash` is frozen at **3.2** and will not run this Orchestrator.
Install a current Bash and invoke the launcher with it:

```bash
brew install bash
"$(brew --prefix)/bin/bash" --version          # 5.x
"$(brew --prefix)/bin/bash" git-loopy/shell/git-loopy.sh --help
```

If you put `git-loopy` on your `PATH` (below), the launcher already refuses to
run under Bash 3.2 with an upgrade hint — but make sure a Bash 4+ is what
`#!/usr/bin/env bash` resolves to (Homebrew's `bin` early on `PATH`).

The full prerequisite walk-through, including installing and configuring the
Copilot skills, is in [`docs/skills-setup.md`](../../docs/skills-setup.md).

---

## Skills onboarding

git-loopy runs on top of a configured issue tracker. Before your first Run, do
the one-time setup from [`docs/skills-setup.md`](../../docs/skills-setup.md):

1. **Install the public Skills into Copilot CLI** with
   `npx skills add bradcstevens/git-loopy -g -a github-copilot` (or
   `--skill=<name>` for one **Standalone installation**), which installs from
   [`bradcstevens/git-loopy`](https://github.com/bradcstevens/git-loopy) on
   published `main` ([ADR-0109](../../docs/adr/0109-git-loopy-owns-the-skills-project.md)).
   This Orchestrator starts `copilot`, which resolves Skills from its own
   sources — so this is the install its Runs read, without changing this
   dormant port's runtime behavior. Update it later with `npx skills update`.
2. **Optionally run `git-loopy init`** if you also use the Python Runner. It
   installs Python's built **Catalog snapshot** into
   `<config-home>/git-loopy/skills/`, which is the **Python Runner's** Skill
   source alone: this port reports `enabled_skills` as an unsupported Config
   surface and passes no Skill directory to `copilot`.
3. **Configure this repo** by running `/setup-git-loopy-skills` inside `copilot`,
   which writes `docs/agents/issue-tracker.md`.

That file is the Orchestrator's **preflight signal** — without it the Run exits
`1` and points you back here (Wrapper contract
[§1](../../docs/wrapper-contract.md#1-preflight-phase-1-must)).

---

## Install

Run-in-place from the clone is the baseline; the PATH launcher is optional. Both
reuse the single shared [`git-loopy/PROMPT.md`](../PROMPT.md).

### Run in place (baseline)

```bash
# Clone the published v0.9.0 Release.
git clone --branch v0.9.0 --depth 1 https://github.com/bradcstevens/git-loopy
# From inside the git repository you want to work (issues labeled ready-for-agent):
bash /path/to/git-loopy/shell/git-loopy.sh
```

Using git-loopy as a project scaffold ([skills-setup
§1.1](../../docs/skills-setup.md#part-1--install-git-loopy-and-its-skills))? Run
it from the repo root:

```bash
bash git-loopy/shell/git-loopy.sh
```

### Optional: `install.sh` — the launcher and the live interface

`install.sh` installs the two halves of this clone's distribution: a small
launcher shim on your `PATH` that runs this clone's `git-loopy.sh`, and (when
compiled helper artifacts are published) the `git-loopy-tui` helper this clone's
Release pins, staged into `.git-loopy/bin/` where the Orchestrator looks for it first.
Under source-only releases, pass `--no-tui` to install the launcher alone; the
runner operates in plain mode with its built-in streaming line printer.

The clone command above is a **v0.9.0 Release** install, so
`git-loopy --version` reports `git-loopy 0.9.0`. To install another named
Release, replace `v0.9.0` with its published tag. Pinning a full unreleased
commit SHA instead is an **Edge install**: identify it by that SHA, not by the
declared Release value. See the root
[installation channels](../../README.md#installation-identity-and-channels).

```bash
bash git-loopy/shell/install.sh              # -> ~/.local/bin/git-loopy
# or choose the directory:
bash git-loopy/shell/install.sh --bin-dir ~/bin
# launcher only — Runs stay in plain mode:
bash git-loopy/shell/install.sh --no-tui
```

Then, from inside any git repository:

```bash
git-loopy
```

The installer prints a `PATH` hint if the target directory isn't already on it.
To uninstall, delete the shim (e.g. `rm ~/.local/bin/git-loopy`) and the staged
helper (`rm -rf .git-loopy/bin`). Move the clone? Re-run `install.sh`.

**Before it writes anything, `install.sh` verifies the staged `git-loopy-tui`
helper's published checksum, this clone's exact Release version, and Event-schema
compatibility.**

**The helper is the only thing `install.sh` downloads, and a Run never downloads
anything at all.** It needs `curl` and either `sha256sum` or `shasum`; `jq` is
already a prerequisite. An air-gapped host installs from files it already has,
and the published checksum manifest is required either way:

```bash
bash git-loopy/shell/install.sh \
  --tui-archive  ~/artifacts/git-loopy-tui-aarch64-apple-darwin.tar.xz \
  --tui-checksum ~/artifacts/git-loopy-tui-aarch64-apple-darwin.tar.xz.sha256
```

**What the helper has to prove before it replaces anything**, in order:

1. it is the artifact your OS and architecture publish, chosen from the shared
   [`tui-artifacts.json`](../conformance/tui-artifacts.json) — a platform this
   Release defers (Windows arm64, 32-bit ARM Linux) says so by name;
2. its **published SHA-256 checksum** matches, over both the digest and the
   filename the manifest names;
3. `git-loopy-tui --version` reports this clone's **exact** Release version
   (Wrapper contract
   [§16](../../docs/wrapper-contract.md#15-release-and-compatibility-identity-must));
4. `git-loopy-tui --schema-version` reports an Event-schema range containing the
   version this port emits.

Only then is it renamed into place, from a staging directory beside the
destination — so activation is a single atomic rename and never a partially
written file in the slot a Run searches.

**A failed installation costs you nothing.** Selection, download, checksum,
extraction, and probe failures all leave a previously installed helper exactly
as it was and leave nothing behind. The command exits non-zero, because you
asked for a helper and did not get one, and says that `git-loopy` still runs in
plain mode without it.

### Upgrading

Pull the clone and re-run `install.sh`. After the Language-path split, runtime
identity and the installer's helper ceiling come from
[`../paths/shell.json`](../paths/shell.json), not root `VERSION`. This path is
dormant at **0.11.2**, contract **2.26**, Event schema **1**; a Python prerelease
does not advance it. No helper has been published at or below this baseline,
so use `--no-tui` for a launcher-only installation. A compatible helper already
on `PATH` may still attach. See the [baseline audit](../paths/README.md).

### Diagnosing a helper that isn't used

`git-loopy` never fails because of the live interface; it says why once on
stderr and continues in plain text. The three answers you'll see are "no
`git-loopy-tui` helper was found" (nothing staged — re-run `install.sh`),
"reports Release version X, not Y" (a stale staged helper — re-run
`install.sh`), and "does not support Event schema N" (the helper is from a
distribution whose Events this port doesn't speak).

---

## Run it

```bash
# Unlimited iterations, default model (gpt-6.1-sol at `max` reasoning effort).
git-loopy

# Cap at 5 iterations (0 or omitted = unlimited).
git-loopy 5

# Pick a different model (bare base id); effort is left to the backend.
GIT_LOOPY_MODEL=gpt-5.6-sol git-loopy

# CLI flags override environment variables.
git-loopy --model gpt-5.6-sol --reasoning-effort high --max-nmt-strikes 5

# Legacy local-markdown issues (prds/<feature>/NNN-*.md).
git-loopy --issue-source prds

# Report the distribution Release version without starting Run preflight.
git-loopy --version
```

(Without the PATH launcher, prefix each with `bash /path/to/git-loopy/shell/`.)
`git-loopy --version` prints exactly `git-loopy <VERSION>` and does not require
a repository, Config, GitHub, Copilot, network access, or an Event sink.
It reads the shell Path manifest using `jq`; missing or malformed identity
fails explicitly rather than borrowing Python's Release version.

---

## Configuration surface (phase 1)

Every knob is settable by a **CLI flag** or an **environment variable**.
Resolution precedence is **CLI flag > env var > built-in default** (the
`config.toml` project/global tiers arrive in phase 3). The two denylists are the
set **union** of their CLI and env values, not an override.

| Env var | CLI flag | Default | Meaning |
| --- | --- | --- | --- |
| — | `--version` | — | Print the distribution Release version and exit before Run preflight. |
| — | `<max-iterations>` (positional) | `0` (unlimited) | Cap the Run at N Iterations. Reaching it is a clean exit. |
| `GIT_LOOPY_MODEL` | `--model ID` | `gpt-6.1-sol` | Model id (bare base id). |
| `GIT_LOOPY_REASONING_EFFORT` | `--reasoning-effort` | `max` for the built-in model | `none`/`minimal`/`low`/`medium`/`high`/`xhigh`/`max`. Choosing another model without an effort leaves it to the backend. |
| `GIT_LOOPY_ISSUE_SOURCE` | `--issue-source` | `github` | `github` or `prds` (legacy local markdown). |
| `GIT_LOOPY_MAX_NMT_STRIKES` | `--max-nmt-strikes N` | `3` | Consecutive no-progress Iterations before abort. |
| `GIT_LOOPY_DENY_TOOLS` | `--deny-tool TOOL` (repeatable) | empty | Tools to deny the agent (union). |
| `GIT_LOOPY_DENY_SKILLS` | `--deny-skill SKILL` (repeatable) | empty | Skills to deny the agent (union). |
| `GIT_LOOPY_SEND_TIMEOUT_SECONDS` | `--send-timeout-seconds N` | `7200` | Per-Iteration agent turn timeout. |
| `GIT_LOOPY_INTERACTIVE` | `--interactive` / `--no-interactive` | auto (on only when stdout is a TTY) | Render the Run through the shared `git-loopy-tui` helper. |
| `GIT_LOOPY_TUI_GRACE_SECONDS` | — | `5` | How long Run-end waits for the helper to exit on its own before signalling it. |

This is the phase-1 core of the shared
[environment surface](../../docs/wrapper-contract.md#11-environment-variable-surface-must-honour-the-phase-1-core);
PR mode, the model picker, OTel, and Parallel-mode variables belong to later
phases and are not read by this port yet.

### The closed-world Skill policy fails closed here

The Python Orchestrator implements the closed-world **Skill policy**
([contract §17](../../docs/wrapper-contract.md#17-closed-world-skill-policy-skill-policy-rollout-must))
first. This port has no `config.toml` tier yet, so it cannot honour one — and
running an Iteration on a *wider* capability set than the operator configured is
the outcome §17.6 exists to prevent. Every policy surface therefore **aborts
before source collection and before Copilot is invoked**, exiting `1` with a
diagnostic naming the surface:

| Surface | Detection |
| --- | --- |
| `GIT_LOOPY_ENABLED_SKILLS` | Present — including an explicit empty value, which is a real empty policy. |
| `--enable-skill SKILL` | Recognised as a policy overlay, never as an unknown option and never applied. |
| `--disable-skill SKILL` | Same. |
| `enabled_skills` | Any assignment of the key in `<repo>/git-loopy/config.toml` or `<config-home>/git-loopy/config.toml`. Detection is deliberately conservative — this port has no TOML parser, and over-detecting costs one diagnostic while under-detecting widens a Run. A quoted key is escape-decoded first (`"enabled\u005fskills"` is the same key to `tomllib`), without relying on `printf %b`, whose `\u` support needs Bash 4.2. A commented example is not a policy. |

The deprecated legacy guards — `GIT_LOOPY_DENY_SKILLS` and `--deny-skill` — are
**not** a closed-world surface. They keep resolving and running unchanged.

Use the Python Orchestrator until this port reaches native Config parity, or
remove the policy surface from the environment and Config this port is reading.
The operator guide is [`docs/skill-policy.md`](../../docs/skill-policy.md).

---

## Replay artifacts

Each Run streams the shared **Event schema** as JSONL to stdout and appends the
same lines to a replay log:

```
.git-loopy/logs/<iso-timestamp>-<run_id>.jsonl
```

Secrets are scrubbed before a line is written. The Orchestrator keeps
`.git-loopy/` in your repo's `.gitignore` so these artifacts never land in a
commit or Checkpoint. The event vocabulary is pinned in Wrapper contract
[§12](../../docs/wrapper-contract.md#12-event-schema-phase-1-must).

The replay log is written **first and unconditionally**, before the line is
handed to whatever is rendering it. It is the authoritative record of a Run: it
is complete whether the Run was plain-text or live, and whether the live helper
survived the Run or not.

---

## The live interface (`git-loopy-tui`)

The shared `git-loopy-tui` helper renders the same Event stream as a live
terminal interface. This port **supervises** it; it does not implement it. Plain
JSONL on stdout is the baseline and is always what you fall back to.

**Whether to go interactive** resolves as **CLI flag > `GIT_LOOPY_INTERACTIVE` >
auto-detect**, matching the Python member:

- `--interactive` / `--no-interactive` decide it outright.
- `GIT_LOOPY_INTERACTIVE` decides it when no flag was passed. `1`/`true`/`yes`/`on`
  are on; any other non-blank value is off. A blank value is not a decision.
- Otherwise it is on only when stdout is a terminal — so pipes, redirects, CI,
  and `--parallel` Lanes stay plain text without being told to.

**Which helper runs** is resolved in one order, and the first hit wins:

| Rank | Source | Path |
| --- | --- | --- |
| 1 | clone-local | `<repo>/.git-loopy/bin/git-loopy-tui` ([ADR-0013](../../docs/adr/0013-multi-language-runner-family.md#decision)) — what [`install.sh`](#optional-installsh--the-launcher-and-the-live-interface) stages |
| 2 | `PATH` | the first `git-loopy-tui` on your `PATH` |

A clone-local helper is part of *this clone's* packaged distribution, so Wrapper
contract [§16](../../docs/wrapper-contract.md#15-release-and-compatibility-identity-must)
requires exact Release-version equality: on drift it is **refused** and the Run
continues in plain text. A helper found on `PATH` is a separate installation, so
Release drift only earns a **warning** and it still runs. Release equality is
never the compatibility authority in either case — that is the probe.

**The probe is the gate.** Before anything takes over the terminal, the helper is
run as `git-loopy-tui --schema-version` and must report an Event-schema range
that contains the version this port emits. A helper that fails the probe is never
started, so an incompatible one cannot leave your terminal in a half-drawn state.

**Delivery is one flushed JSON object per line on the helper's stdin** — the same
lines, in the same order, as the replay log.

**A live interface never fails a Run.** Anything that goes wrong with the helper —
not found, probe failure, refused Release, failing to start, dying mid-Run,
stopping reading — produces exactly **one** diagnostic on stderr, permanently
reverts the Run to plain JSONL on stdout, and leaves the exit code alone. The
helper is never respawned inside a Run: a second start would mean a second
terminal takeover and a stream with a hole in it.

**Run-end closes the helper's stdin** as the cue to draw its final frame and
restore the terminal, waits `GIT_LOOPY_TUI_GRACE_SECONDS` (default `5`) for it to
exit on its own, then signals and reaps it. The Run's exit code is decided before
teardown and is never changed by it.

---

## A candidate awaiting a pull-request merge

**Pickup** decides **Readiness** from the `blockedBy` connection and the
`closedByPullRequestsReferences` connection collection already carried. Both
ride `gh issue list` and the authoritative `gh issue view`. Pull-request
states are resolved in `gh api graphql` requests of at most 100 distinct ids,
and in no request when no candidate carries a readable reference. Membership in the
connection is not a refusal: only a pull request read as open is. A draft is
open. A merged or closed pull request is not. A pull-request candidate is
never Awaiting merge.

The skip is `awaiting_pull_request_merge: owner/repo#N`, naming every open
closing pull request in connection order. The candidate stays in the **Pool**
and charges no **Strike**. An open blocker outranks an open pull request. A
failed state read, a node the token cannot see, or a missing
`closedByPullRequestsReferences` field is `readiness_unprovable` — never a
wait, and never "no pull requests". `gh` older than 2.94.0 cannot serve the
field and fails at preflight.

An Awaiting-merge **Pin** is passed over and spent. A Pool whose every refusal
is a wait ends `all_blocked`. The diagnostic says the Pool waits on open
blockers or on pull requests to merge.

---

## Exit codes

| Exit | Meaning | When |
| --- | --- | --- |
| `0` | Clean — Pool empty | An Iteration's collection finds no `ready-for-agent` issues. |
| `0` | Clean — cap reached | The optional iteration cap `N` is reached. |
| `1` | Aborted — stuck | `GIT_LOOPY_MAX_NMT_STRIKES` consecutive no-progress Iterations. |
| `1` | Aborted — all skipped | A **Pickup** walked a non-empty Pool and could bind none of it for a reason an operator can repair. Deliberately not the exit-`0` empty Pool: "there is nothing to do" and "I could not take any of what there is" are different facts. |
| `1` | Waiting — all blocked | Every Pickup refusal proved an open native `blocked_by` dependency or an open closing pull request. The distinct `all_blocked` reason lets an operator wait for dependency closure, or for a pull request to merge, rather than repair the Pool. |
| `1` | Aborted — preflight | A precondition failed before the first Iteration (unauthenticated `gh`, `gh` older than 2.94.0 and so unable to read `blockedBy` or `closedByPullRequestsReferences`, missing `docs/agents/issue-tracker.md`, missing `jq`/`copilot`, …). |
| `2` | Usage error | Malformed invocation (e.g. a non-numeric iteration cap). |

The full table is Wrapper contract
[§10](../../docs/wrapper-contract.md#10-exit-codes-phase-1-must).

---

## Shared behaviour (single-sourced)

Details the whole family shares are **not** duplicated here — read them once in:

- [`docs/wrapper-contract.md`](../../docs/wrapper-contract.md) — the authoritative,
  versioned specification (collection, discriminator, auto-close backstop,
  progress/Strike accounting, Checkpoint, push, exit codes, env surface, events).
- [`docs/runners.md`](../../docs/runners.md#per-iteration-flow) — the operator
  view of the per-Iteration flow, and its
  [skill routing](../../docs/runners.md#skill-routing)
  (`/diagnosing-bugs`, `/prototype`, `/tdd`, `/codebase-design`).
- [`GLOSSARY.md`](../../GLOSSARY.md) — the domain glossary (Run, Iteration, Pool,
  Strike, Checkpoint, Active issue, …).

The contract is enforced across every port by the
[Conformance suite](../conformance/README.md) in CI, so this Bash port and the
Python and PowerShell ports never drift.

---

**Next:**
- [`git-loopy/powershell/README.md`](../powershell/README.md) — the PowerShell port (no `jq`; also Windows).
- [`docs/runners.md`](../../docs/runners.md) — the Runner family and roadmap.
- Back to [`README.md`](../../README.md).
