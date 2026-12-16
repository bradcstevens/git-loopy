---
name: model-scorecard
description: Score Copilot models 1–100 for every SDLC task type, Copilot built-in subagent and git-loopy task type from the live Artificial Analysis leaderboard, and rewrite the scorecard reference.
model: claude-sonnet-5.5
effort: medium
context: 200K
disable-model-invocation: true
---

# Model scorecard

Rebuild [`references/scorecard.md`](references/scorecard.md), the **scorecard**: one Copilot model id, reasoning effort and context size (`###K`) per role, scored 1–100 for fit. Roles are the seven Copilot built-in subagents and the seven git-loopy task types; the common SDLC tasks and every skill in this repository map onto them. Each successful build automatically applies the skill picks to `skills/**/SKILL.md` and matching `.github/agents/<skill>.agent.md` files. Built-in subagent and git-loopy settings remain recommendations; `/set-task-models` applies those settings.

[`profiles.json`](profiles.json) holds each role's Intelligence Index band, benchmarks, working-set estimate and constraints, the ranked fields whose order sets the score weights, and the `skills` map that assigns each skill the role whose work it is. Retune there; the scorecard and [`references/skill-headers.json`](references/skill-headers.json) are regenerated output.

## 1. Prepare

Resolve the git-loopy checkout: `~/code/github/bradcstevens/git-loopy` by default;
ask for the path when it is absent. Its environment carries the Copilot SDK, and
its Run logs and `config.toml` feed the scorecard.

Resolve the git-loopy-skills checkout too. The build defaults to the repository containing this skill (following symlinks); when running an independently installed copy, pass `--skills-repo <checkout>`. It must contain `skills/set-task-models/sync_skill_headers.py`. Preserve unrelated edits and inspect the target skill headers and agents before running.
The target checkout supplies the role profiles and the shared projection rule.

Resolve the current main session's concrete model ID for the rubber-duck role's vendor-diversity constraint. Pass it with `--main-model`; a persisted setting can differ from this session, and `auto` is not a concrete model. If the ID is unavailable, ask before the live capture.

**Done:** `<git-loopy>/git-loopy/python/.venv` and the synchronization script exist, and the main session's model ID is known.

For reusable, independently bundled harness observations, see the
[inventory command contract](references/inventory.md). It supports either
harness or both, checks authenticated account and CLI provenance, and gates
missing capabilities without downloading or changing the prepared environment.

## 2. Build

```bash
"<skill-dir>/scripts/build.sh" --git-loopy "<git-loopy>" --main-model "<main-session-model-id>"
```

Five stages run fail-fast. The capture script checks the embedded dataset against the server-rendered HTML table in the same response. It uses only the Python standard library. The SDK lists what your installed `copilot` (subagents) and git-loopy's pinned CLI (task types) offer this account. Local Copilot session logs and git-loopy Run logs give each role's p95 working set, and each skill's from the sessions a user started with `/<skill>`. The scorer ranks every selectable model@effort per role and fits each skill to its own p95 at five or more observations, otherwise its role's working set, identifying profile estimates. Scoring and projection share the target checkout's fitting rule. The final stage preflights and runs `sync_skill_headers.py --write`, saving non-sensitive effective picks in the target checkout's `references/skill-headers.json` along with the headers and agents. Only then does the build copy the scorecard into that checkout, not the installed skill.

Add `--preview` to report replacements without changing active picks, headers, agents or the checkout's scorecard. The preview report stays in the printed run directory. To reuse recorded inputs without capture, inventory or measurement, pass `--run-dir <run>` containing `leaderboard.json`, `models-copilot.json`, `models-git-loopy.json` and `working-sets.json`; this does not authorize or perform a fresh capture. Direct `score.py` calls emit proposed picks, not the effective manifest.

Agents use the skill's exact name, `model` and `reasoning-effort`, plus context metadata and a generated CLI command with `--model`, `--reasoning-effort` and `--context`. Context metadata does not configure the runtime: use that command to guarantee the requested tier. Existing agent instructions and unrelated metadata survive; the `*-agent` chain carriers are not renamed or rewritten. New agents inherit the skill's invocation flags. Git-ignored local skills are excluded.

**Done:** exit 0; the capture line shows at least 5 `rows_matched` and 0 `conflicts`; the final summary names a model, effort, context and score for every role, then counts the synchronized skill headers and agents. Report unmet prompt demand when even the chosen supported tier is too small. Invalid projection inputs leave managed files unchanged. A write failure lists completed writes and unapplied targets; report this partial state, not success. A preview is not an application.

## 3. Report

Read the regenerated scorecard and `git diff` it against the previous one. Report:

- the subagent, git-loopy and skill tables, with every change since the last scorecard;
- each skill and agent changed by the projection (**Now** in the scorecard records the pre-application header);
- each pick flagged `outside band` or `II estimated`, and every coverage gap;
- each role whose working set came from a profile estimate rather than local runs.

**Done:** every role's and skill's recommendation and change is reported, the skill headers and agents match the generated picks, and the changes wait for the user to commit. Do not change global settings or the current session's model, effort or context.
