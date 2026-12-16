Quickstart:

```bash
npx skills add bradcstevens/git-loopy-skills --skill=model-scorecard
```

```text
/model-scorecard
```

[Skill source](../skills/model-scorecard/SKILL.md)

## What it does

`model-scorecard` rebuilds the generated
[scorecard](../skills/model-scorecard/references/scorecard.md) from the live
Artificial Analysis leaderboard, authenticated Copilot model listings, and local
run logs. It recommends a selectable model ID, reasoning effort, context size,
and 1-100 role-fit score for each of seven Copilot built-in subagents and seven
git-loopy task types. Common SDLC tasks and every skill in this repository map
onto those roles, so each skill also gets a header pick: its role's model and
effort, with the context fitted to the skill's own runs.

It **automatically synchronizes skill headers and same-named agents** from the
new picks. Built-in subagent and git-loopy settings remain recommendations.
The output includes
ranked alternatives, current settings, per-role evidence, and coverage gaps so
the user can see what changed and what the recommendations do not establish.

## When to reach for it

Type `/model-scorecard` when you want a fresh, source-grounded comparison of the
models available to your account, or want to revisit role-fit recommendations
after the leaderboard, harness capabilities, or working sets have changed.
The skill is explicitly user-invoked.

Use [set-task-models](./set-task-models.md) when you want the deeper
multi-source calibration and application of enforced settings. Use
[sync-model-roster](./sync-model-roster.md) for the narrower repair of
SDK-pinned roster and Config drift, rather than general model ranking.

## Inputs and build

Leaderboard capture uses the Python standard library. It needs no browser or
provider credentials. The skill resolves the git-loopy checkout, defaulting to
`~/code/github/bradcstevens/git-loopy` and asking for a path if absent. That
checkout's `git-loopy/python/.venv` supplies the Copilot SDK; its Run logs and
configuration feed the comparison.

The [build script](../skills/model-scorecard/scripts/build.sh) runs five stages
fail-fast. The capture script compares the embedded dataset with the
server-rendered HTML table in the same response. It checks each model's
measurements only against cells in that row. The SDK lists the models available
through the installed Copilot CLI for subagents and git-loopy's pinned CLI for task types. Local
Copilot sessions and git-loopy Runs supply each role's p95 working set, and the
sessions a user started with `/<skill>` supply each skill's. Finally, the scorer
ranks selectable model-and-effort combinations, gives each skill its role's pick
with the context fitted to that skill's runs (its role's, below five runs), and
writes proposals into the run directory.
The final stage preflights and applies those picks through
[`sync_skill_headers.py`](../skills/set-task-models/sync_skill_headers.py), updating
every non-ignored `skills/**/SKILL.md` and creating or updating
`.github/agents/<skill>.agent.md` in the git-loopy-skills checkout. The same writer
saves the non-sensitive effective
[`skill-headers.json`](../skills/model-scorecard/references/skill-headers.json),
which also records authorized `set-task-models` projections. The build then copies
the scorecard into the target checkout. It defaults
to the checkout containing the skill, following symlinks. With an independently
installed copy, pass `--skills-repo <checkout>`; a missing projection helper fails
before the live stages start.

Add `--preview` to see replacements without changing the target checkout's active
picks, headers, agents or scorecard. The preview report stays in the printed run
directory. With `--run-dir <run>`, the build reuses recorded `leaderboard.json`,
`models-copilot.json`, `models-git-loopy.json` and `working-sets.json` instead of
performing capture, inventory or measurement. Direct `score.py` calls emit
`proposed-skill-headers.json` beside their report by default; they cannot replace
the target checkout's effective manifest.

The [profiles](../skills/model-scorecard/profiles.json) are the tuning surface:
they define Intelligence Index bands, relevant benchmarks, working-set
estimates, role constraints, the ranked fields that determine score weights, and
the `skills` map that assigns each skill the role whose work it is. The scorecard
and `skill-headers.json` are generated output; retune the profiles and rebuild
instead of editing their recommendations by hand.

## Common questions

**Is the score a universal model-quality ranking?** No. It measures fit for a
particular role using its band, benchmarks, constraints, and weighted success,
speed, token appetite, consistency, and throughput fields. Different jobs can
therefore prefer different models.

**Where does the context recommendation come from?** Subagents retain the default
tier unless the p95 working set passes the harness's compaction trigger and a
longer tier is supported. Skills use their own p95 at five or more observations,
otherwise the role's working set. Below five role observations, the report
identifies the profile estimate. Scoring and projection share one fitting rule,
and decisions refit against the chosen model. The projection reports unmet
demand beyond its supported prompt cap. git-loopy task rows currently use default-tier context;
they do not establish per-task context configuration support.

**What if a model or stage is missing?** Coverage gaps remain visible, including
selectable models absent from the current leaderboard. Capture requires at
least five matching HTML rows and no conflicts. If the table is missing or
the check fails, the build stops before scoring or changing any files in the
checkout. SDK and sign-in errors also stop the build.

**Does it commit the result or enforce the picks?** It does not commit or change
global settings. It automatically writes each skill's `model`, `effort` and
`context` header and its matching agent's sizing. Use
[set-task-models](./set-task-models.md) for deeper calibration and enforced
built-in subagent/git-loopy settings.

**Does picking an agent set its context?** No. Agent frontmatter supports `model`
and `reasoning-effort`, but not context. Each generated agent records
`metadata.scorecard-context` and `metadata.scorecard-context-tier` and includes
a CLI command with explicit `--model`, `--reasoning-effort` and `--context`.
Run that command from the repository root to apply all three. Skill headers and
agent metadata describe prompt caps, not enforcement. See
[GitHub's agent configuration reference](https://docs.github.com/en/copilot/reference/custom-agents-configuration).

**What happens to existing agents?** Their hand-written instructions, tools and
unrelated metadata remain intact; only sizing, the matching name, and a marked
generated invocation/launch block are managed. New agents copy the skill's
invocation flags. The `*-agent` chain carriers remain unchanged, and agents
outside the skill catalog are not removed. Same-named skill agents can shadow
built-ins such as `code-review` and `research` in the custom-agent picker.

**Can I apply the saved results without new research?** Yes:

```bash
python3 skills/set-task-models/sync_skill_headers.py --skills-repo . --write
python3 skills/set-task-models/sync_skill_headers.py --skills-repo . --check
```

Without either flag the command only reports changes. Missing role picks,
unsupported runtime values or malformed agent blocks prevent all projection
writes. A build that cannot apply its generated results fails; the regenerated
proposals stay in its run directory. Write-time failures report completed writes
and unapplied targets. The effective manifest is saved last; invalid projection
inputs leave all managed files unchanged. An authorized alternate decision
becomes the saved state, so the ordinary comparison needs no private run.

## It's working if

- The build exits successfully with at least five matched table rows and zero conflicts.
- Every role has a model, effort, context, and score in the regenerated reference,
  and every skill has a header pick.
- The report shows the subagent, git-loopy and skill tables and changes from the
  prior scorecard, and names the skill headers and agents changed. The report's
  **Now** column records headers before automatic application.
- `outside band`, `II estimated`, coverage gaps, and estimated working sets are
  explicitly reported rather than hidden.

## Where it fits

`model-scorecard` supplies readable recommendations and keeps this repository's
skill/agent pairs aligned. [set-task-models](./set-task-models.md) owns deeper
calibration and application of global built-in and git-loopy settings. Neither
skill changes the active session's sizing or publishes its changes.
