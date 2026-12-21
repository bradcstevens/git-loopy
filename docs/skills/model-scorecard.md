Quickstart:

```bash
npx skills add bradcstevens/git-loopy --skill model-scorecard
```

```text
/model-scorecard
```

[Skill source](../../skills/model-scorecard/SKILL.md)

## What it does

`model-scorecard` rebuilds the generated
[scorecard](../../skills/model-scorecard/references/scorecard.md) from authenticated
Copilot model listings, public measurements and local run logs. It recommends
a selectable model ID, reasoning effort, context size and, where measured,
a 1-100 role-fit score for each installed Copilot built-in subagent and seven
git-loopy task types. Common SDLC tasks and every skill in this repository map
onto those roles. Each skill uses its role's eligible candidates, intersected
with installed-CLI support, with context fitted to the skill's own runs.

The [run-wide default](../../skills/model-scorecard/references/roles.md#run-wide-default)
is a separate recommendation for each context tier. `comparison.json` records
these pairs in `run_defaults`. Only [model-routing](./model-routing.md)
applies the winner for the shared tier to git-loopy Config.

Normal refresh **synchronizes skill headers and same-named agents** from the
new picks. `/model-scorecard report-only` instead writes its comparison and
proposed sizing outside managed targets, leaving tracked references, effective
picks, headers, agents, settings and active sessions unchanged. Built-in
subagent and git-loopy settings remain recommendations in both modes.
The output includes
ranked alternatives, current settings, per-role evidence, and coverage gaps so
the user can see what changed and what the recommendations do not establish.

## When to reach for it

Type `/model-scorecard` when you want a fresh, source-grounded comparison of the
models available to your account, or want to revisit role-fit recommendations
after the leaderboard, harness capabilities, or working sets have changed.
The skill is explicitly user-invoked.

Use [model-routing](./model-routing.md) when you want the deeper
multi-source calibration and application of enforced settings. Use
[model-roster](./model-roster.md) for the narrower repair of
SDK-pinned roster and Config drift, rather than general model ranking.
See [selection, scope, cost and migration](./model-skills.md).

## Inputs and build

Public data collection uses the Python standard library. A browser, provider
credentials and paid model requests
are not needed. Resolve an explicit absolute path to the intended git-loopy
source checkout, rather than assuming a sibling or machine-specific default. That
checkout's `git-loopy/python/.venv` supplies the Copilot SDK; its Run logs and
configuration feed the comparison.

The [build script](../../skills/model-scorecard/scripts/build.sh) preflights both
checkouts, the shared writer, target profiles and concrete main-session model
before expensive work. Fresh capture also needs the prepared SDK environment and
an explicit new external `--output-dir`; it never installs dependencies or changes
package feeds. Supply `--role-constraints <record>` with current runtime access
and escalation rules before fresh capture. The SDK lists the models available
through the installed Copilot CLI for subagents and git-loopy's pinned CLI for task types. Local
Copilot sessions and git-loopy Runs supply each role's p95 working set, and the
sessions a user started with `/<skill>` supply each skill's. Finally, the scorer
ranks selectable model-and-effort combinations, gives each skill its role's pick
with the context fitted to that skill's runs (its role's, below five runs), and
writes proposals into the run directory. The two harnesses have separate
authenticated observations, each captured once and reused throughout the run.
The build tries Hugging Face's Artificial Analysis embed, then the direct page
if needed. It adds checked SWE-bench Verified results and GitHub's model task
guide. `comparison.json` groups public observations and coverage gaps by
selectable ID, retaining separate harness capabilities. No account data is
sent to leaderboard sites. [Browser spot checks](../../skills/model-scorecard/references/browser-verification.md)
are optional and compare only displayed measurements.
The final stage preflights and applies those picks through
[`sync_skill_headers.py`](../../skills/model-scorecard/scripts/sync_skill_headers.py), updating
every non-ignored `skills/**/SKILL.md` and creating or updating
`agents/<skill>.agent.md` in the combined `git-loopy` checkout. The same writer
saves the non-sensitive effective
[`skill-headers.json`](../../skills/model-scorecard/references/skill-headers.json),
which also records authorized `model-routing` projections. The build checks
effective readback and a second no-change comparison before copying the
scorecard into the target checkout. It defaults
to the checkout containing the skill, following symlinks. With an independently
installed copy, pass `--skills-repo <checkout>`; a missing projection helper fails
before the live stages start.

Use `report-only` (`--report-only` and the existing `--preview` are helper
aliases) to compare without applying. All staging must be outside both target
checkouts and the installed skill, including resolved symlink paths.
With `--run-dir <run>`, the build reuses recorded `leaderboard.json`,
`models-copilot.json`, `models-git-loopy.json`, `working-sets.json` and
`role-constraints.json` instead of
performing capture, inventory or measurement. It verifies the snapshot and
recomputes any browser checks on **every replay**; success counts alone do not authorize
publication. Replay does not reauthenticate the recorded account or establish
current entitlement. Recorded inventory provenance is checked independently of
filenames: harness, CLI identity/version, authenticated account, observation time
and consistency between raw and normalized capabilities. Inventories and role
constraints older than 24 hours must be recaptured; replay never refreshes dates.

The constraints record has `schema_version: 1`, a `source` identifying the
runtime reader/revision, an ISO UTC `captured_at`, and
`roles.<role-id>.allowed` for every profile role. Each allowed entry has exactly
`model`, `effort` and `context`; use JSON `null` for no effort control, not the
advertised effort string `"none"`, and `default` or
`long_context` for the tier. An empty list blocks that role. Derive these
permissions from current runtime access and escalation rules, not from a public
catalog or the presence of a model in a harness listing. Both fresh and recorded
runs use the bundled [current-role guide](../../skills/model-scorecard/references/roles.md):
inspect amended contracts and real readers, not historical review-access
assumptions. Fresh capture copies this record unchanged; replay never refreshes
its date.

```bash
# Preview recorded inputs. Both required checkouts must exist.
"<skill-dir>/scripts/build.sh" report-only \
  --git-loopy "<git-loopy>" --skills-repo "<git-loopy>" \
  --main-model "<concrete-main-model>" --run-dir "<private-recorded-run>"

# Fresh public evidence, without a browser.
"<skill-dir>/scripts/build.sh" report-only \
  --git-loopy "<git-loopy>" --skills-repo "<git-loopy>" \
  --main-model "<concrete-main-model>" \
  --output-dir "<private-output>" \
  --role-constraints "<current-role-constraints.json>"
```

Omit `report-only` for normal refresh. `--output-dir` can also separate new
outputs from recorded inputs. Direct `score.py` calls emit
`proposed-skill-headers.json` beside their report by default; both outputs must
be outside managed targets. Only the shared writer can replace effective picks.

The [profiles](../../skills/model-scorecard/profiles.json) are the tuning surface:
they define Intelligence Index bands, relevant benchmarks, working-set
estimates, role constraints, per-role `priorities` that determine score weights, and
the `skills` map that assigns each skill the role whose work it is. The scorecard
and `skill-headers.json` are generated output; retune the profiles and rebuild
instead of editing their recommendations by hand.

## Common questions

**Is the score a universal model-quality ranking?** No. It measures fit for a
particular role using its band, benchmarks, constraints, and weighted success,
speed, token appetite, consistency, and throughput fields. Different jobs can
therefore prefer different models.

**How do quality and uncertainty affect changes?** Harness eligibility, recorded
role access, effort restrictions and reviewer diversity apply first. The
existing lower end of each role's II band is its minimum quality requirement;
no new floors are inferred from the current leaderboard. These are policy
heuristics, not measured task-success thresholds. With no comparable results,
an allowed, supported current choice can stay unscored. If no safe choice
exists, refresh stops without changing managed targets. Commands and exploration prioritize
first-answer latency; planning, implementation and review prioritize task
success. Normalization uses the qualifying role pool.

Runtime settings supply role incumbents, falling back to unambiguous saved
effective picks. Each skill's saved choice is checked separately against both
its role and installed-CLI capabilities. Missing evidence is neutral, not zero.
Missing, estimated and proxy contributions produce sensitivity bounds, not
statistical confidence intervals. Equal rounded scores, overlapping bounds or
different recorded measurement conditions retain a qualifying incumbent.
Unsupported or otherwise ineligible incumbents cannot be retained. The report
explains each change or retention, alternatives and limitations. Public
leaderboard performance is not local measured performance or permission to apply a routing decision.

**Where does the context recommendation come from?** Subagents retain the default
tier unless the p95 working set passes the harness's compaction trigger and a
longer tier is supported. Skills use their own p95 at five or more observations,
otherwise the role's working set. Below five role observations, the report
identifies the profile estimate. Scoring and projection share one fitting rule,
and decisions refit against the chosen model. The projection reports unmet
demand beyond its supported prompt cap. git-loopy task rows currently use default-tier context;
they do not establish per-task context configuration support.

**What if a model or stage is missing?** Coverage gaps remain visible, including
selectable models absent from a leaderboard. A failed public source does not
discard the others. A conflicting browser observation excludes that variant,
not the entire dataset. Missing account, SDK or sign-in evidence stops the build.

**Does it commit the result or enforce the picks?** It does not commit or change
global settings. It automatically writes each skill's `model`, `effort` and
`context` header and its matching agent's sizing. Use
[model-routing](./model-routing.md) for deeper calibration and enforced
built-in subagent/git-loopy settings.

**Does picking an agent set its context?** No. Agent frontmatter supports `model`
and `reasoning-effort`, but not context. Each generated agent records
`metadata.scorecard-context` and `metadata.scorecard-context-tier` and includes
a CLI command with explicit `--model`, `--reasoning-effort` and `--context`.
For a model without effort control, the skill and saved pick use `effort: null`;
the agent omits its effort field and launch flag. An advertised `"none"` remains
an explicit effort, not an uncontrolled model.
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
python3 skills/model-scorecard/scripts/sync_skill_headers.py --skills-repo . --write
python3 skills/model-scorecard/scripts/sync_skill_headers.py --skills-repo . --check
```

Without either flag the command only reports changes. Missing role picks,
unsupported runtime values or malformed agent blocks prevent all projection
writes. A build that cannot apply its generated results fails; the regenerated
proposals stay in its run directory. Write-time failures report completed writes
and unapplied targets. The effective manifest is saved last; invalid projection
inputs leave all managed files unchanged. An authorized alternate decision
becomes the saved state, so the ordinary comparison needs no private run.

## It's working if

- The comparison accounts for every selectable model and identifies source limitations.
- Every role has a model, effort, context and a score or an explicit retention,
  and every skill has a header pick.
- The report shows the subagent, git-loopy and skill tables and changes from the
  prior scorecard, and names the skill headers and agents changed. The report's
  **Now** column records headers before automatic application.
- `outside band`, `II estimated`, coverage gaps, and estimated working sets are
  explicitly reported rather than hidden.
- Report-only leaves every managed target unchanged. Refresh passes effective
  readback and a no-change second comparison; neither mode edits runtime settings
  or changes the active session.

## Where it fits

`model-scorecard` supplies readable recommendations and keeps this repository's
skill/agent pairs aligned. [model-routing](./model-routing.md) owns deeper
calibration and application of global built-in and git-loopy settings. Neither
skill changes the active session's sizing or publishes its changes.
