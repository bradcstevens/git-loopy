# Scorecard prerequisites, scoring and operations

Build a **scorecard**: one selectable model ID, reasoning effort and context
size per role, with fit scores where measured, alternatives and proposed skill sizing.

- `/model-scorecard report-only`: leave all managed targets unchanged. Write
  the comparison and proposals only in a private directory outside the target
  checkouts and installed skill.
- `/model-scorecard`: publish the verified scorecard and effective skill picks,
  then synchronize skill headers and matching agents in the identified checkout.
  Built-in subagent and git-loopy settings remain recommendations.

Neither mode changes runtime settings, the active session, or unrelated edits.

The target checkout's `skills/model-scorecard/profiles.json` is the authoritative scoring policy: each role's existing Intelligence Index band supplies its minimum quality floor; its own `priorities` order sets the score weights. It also holds benchmarks, working-set estimates, effort/diversity constraints and the `skills` map. These bands are heuristics, not measured success-rate thresholds. Do not invent new floors from the latest leaderboard. The scorecard and `references/skill-headers.json` are regenerated output.

## 1. Prepare

Resolve the intended git-loopy checkout to an explicit absolute path; do not
infer a sibling clone or assume a machine-specific default. Its environment carries the Copilot SDK, and
its Run logs and `config.toml` feed the scorecard.

Resolve the skills catalog checkout too (the combined `git-loopy` checkout by default). The build defaults to the repository containing this skill (following symlinks); an independently installed copy must receive `--skills-repo <checkout>`. It must contain `skills/model-scorecard/scripts/sync_skill_headers.py` and the scorecard profiles. Preserve unrelated edits and inspect the target skill headers and `agents/<skill>.agent.md` files before running.
The target checkout supplies the role profiles and the shared projection rule.

Read [current role constraints](roles.md) for both fresh and recorded runs.
For fresh constraints use the source reader's [verified role evidence](roles.md#verified-role-evidence),
not Planner launch readiness.
Record current runtime role access and escalation rules in `role-constraints.json`.
Record the reader/revision in `source`, an ISO UTC `captured_at`, `schema_version: 1`,
and `roles.<role-id>.allowed`: exact `{model, effort, context}` triples permitted
for each role in the target profiles. Use JSON `null` for no effort control;
the string `"none"` is permitted only when that exact effort is advertised. Use
`default` or `long_context` for context. An empty list means no permitted choice.
Do not infer role access from the model listing alone. This record and the
authenticated harness observations must be no more than 24 hours old.

Pass the active Copilot parent ID as `--main-model` for rubber-duck diversity.
If the ID is unavailable, ask before capture. A saved setting or `auto` is
not the active parent.

Choose an external private staging directory. Never stage under either target
checkout or the installed skill, including through a symlink. Resolve both
checkouts and the concrete main model before capture. Fresh capture also needs
the prepared `<git-loopy>/git-loopy/python/.venv` and `uv`; do not download or
change dependencies or the machine's configured package feeds.

For reusable, independently bundled harness observations, see the
[inventory command contract](inventory.md). It supports either
harness or both, checks authenticated account and CLI provenance, and gates
missing capabilities without downloading or changing the prepared environment.

## 2. Build or compare

For recorded inputs, no browser setup, inventory calls or measurement is needed:
```bash
"<skill-dir>/scripts/build.sh" report-only \
  --git-loopy "<git-loopy>" --skills-repo "<git-loopy>" \
  --main-model "<main-session-model-id>" --run-dir "<private-recorded-run>"
```

The run must contain `leaderboard.json`, `models-copilot.json`,
`models-git-loopy.json`, `working-sets.json` and `role-constraints.json`. Replay
checks the public snapshot and recomputes optional spot checks. Legacy recordings
must still support their original browser verification claim. Saved success
counts alone are insufficient. The scorer checks recorded harness identity,
account authentication, observation time, raw capabilities and normalized
capabilities; a filename is not harness provenance. Replaying a run does not reauthenticate it or
establish that its recorded account capabilities are still current.

For fresh capture:

```bash
"<skill-dir>/scripts/build.sh" report-only \
  --git-loopy "<git-loopy>" --skills-repo "<git-loopy>" \
  --main-model "<main-session-model-id>" \
  --output-dir "<new-private-output>" \
  --role-constraints "<current-role-constraints.json>"
```

The build captures one authenticated observation for each harness: installed
`copilot` for subagents and the SDK-pinned CLI for task types. It reuses each
observation throughout the run. Local session and Run logs supply p95 working
sets; below five observations, sizing uses the role's working set and identifies
profile estimates. The scorer and projection use the target checkout's shared
fitting rule.

Public data is collected independently of the account. The Hugging Face
embed and direct Artificial Analysis page are alternate paths to one dataset.
Checked SWE-bench Verified results supplement coding comparisons when the
model and effort match. GitHub's model comparison adds task guidance, never
eligibility or a score. `comparison.json` records all selectable IDs, per-harness
capabilities, matching results, gaps, and ranked role choices privately.
`run_defaults` lists the [run-wide default](roles.md#run-wide-default) by
tier, separately from `roles`. Report a missing winner as a gap. Only routing
can apply the recommendation to Config.
Keep it with the inputs. Optional [browser spot checks](browser-verification.md)
can exclude conflicting variants without invalidating the other measurements.

If this run already captured either harness, append repeatable
`--reuse "<private-inventory.json>"` options to the fresh build. Matching
observations are reauthenticated and reused without another `models.list`;
only absent harnesses are captured. Stale or changed provenance stops the build.
`--run-dir` instead replays all recorded inputs, so it cannot accompany `--reuse`.

Eligibility, recorded role constraints, effort restrictions, reviewer diversity
and minimum quality apply before normalization or speed scoring. Commands and
exploration favor low-latency faithful completion; planning, implementation and
review favor task success. If comparable measurements are absent, retain only
a permitted, supported incumbent and label it unscored. A known below-floor
result cannot qualify this way. Without a safe choice, stop publication.
Skills must also qualify in the installed CLI; SDK availability cannot establish
skill eligibility. A common supported alternative can differ from a runtime pick.

The comparison uses current runtime settings as role incumbents, otherwise
unambiguous saved effective role picks. Each skill uses its own saved incumbent.
Keep a qualifying incumbent when rounded scores tie, missing/proxy evidence
bounds overlap, or recorded measurement conditions differ. Never keep an
ineligible incumbent. These sensitivity bounds are not statistical confidence
intervals; missing data is neutral, not zero. Label estimates, proxies,
incomparable conditions and above-band alternatives. Public leaderboard evidence
is not local measured performance or an authorization to write runtime settings.

Omit `report-only` for an authorized refresh. `--preview` and `--report-only`
remain helper aliases. `--output-dir` can separate new outputs from recorded
inputs. Normal refresh runs the shared writer, checks effective saved picks and
performs a second no-change comparison before publishing the scorecard. Direct
`score.py` calls can write proposals only outside managed targets.

Agents use the skill's exact name, `model` and `reasoning-effort`, plus context metadata and a generated CLI command with `--model`, `--reasoning-effort` and `--context`. Context metadata does not configure the runtime: use that command to guarantee the requested tier. Existing agent instructions and unrelated metadata survive; the `*-agent` chain carriers are not renamed or rewritten. New agents inherit the skill's invocation flags. Git-ignored local skills are excluded.

For an uncontrolled model, effective picks and the skill's `effort` are `null`.
The generated agent omits `reasoning-effort` and the launch command omits
`--reasoning-effort`; neither invents an advertised `none` setting. An actually
advertised `"none"` retains that field and flag.

**Done:** exit 0; every role has a model, effort, context and either a score
or an explicit unscored retention. Report-only leaves tracked references, effective picks, headers, agents,
settings and sessions unchanged. Refresh additionally passes both readbacks.
Failed or incomplete capture cannot replace previous results. Invalid projection
inputs leave managed files unchanged. Write failures report completed writes and
unapplied targets; report partial state, not success. A preview is not an application.

## 3. Report

Read the report in the printed run directory (or the published scorecard after
refresh). Compare current and proposed choices. Report:

- the run-wide default by tier and the subagent, task and skill tables, with every change since the last scorecard;
- each skill and agent changed by the projection (**Now** in the scorecard records the pre-application header);
- each pick flagged `outside band` or `II estimated`, and every coverage gap;
- each role's priorities, alternatives, missing/proxy evidence and the reason its incumbent changed or stayed;
- each role whose working set came from a profile estimate rather than local runs.
- unmet prompt demand and every unapplied change, including all runtime settings.

**Done:** recommendations, changes, provenance and limitations are reported.
For refresh, headers, agents and saved effective picks agree and the second
comparison has no changes. Leave commit decisions to the user.
