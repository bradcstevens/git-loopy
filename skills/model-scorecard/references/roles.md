# Current role constraints

Resolve contracts before ranking; historical model names are not runtime rules.
For routing, record exact relative source paths and SHA-256 digests in `runtime.source_files`,
the observation time, and the interpreted constraints for every role. Hashes
detect concurrent source changes; they do not prove the interpretation is true.

Inspect the current counterparts of:

- `git-loopy/python/git_loopy/config.py`: routing vocabulary, actual supported
  representations and gates, recommended defaults, escalation policy.
- `cli.py`: Config/project/environment/flag precedence, Static versus Dynamic
  policy, effective fallbacks and run-wide context resolution.
- `session.py`: model, effort and tier forwarded to session creation/resume.
- `agent_profiles.py`, [verified role evidence](#verified-role-evidence) and
  repository instructions: actual tool access and review safety.
- ADRs 0027, 0028, 0035, 0037, 0048 **and their amendments/successors**.
  Follow current implementation, not an accepted-design promise alone.

## Verified role evidence

Check **role access**, not whether `git-loopy plan` or a Run can launch.
Before recording fresh constraints, use the bundled `scripts/profile_evidence.py`.
For a standalone scorecard, use the source checkout's prepared Python and
run the first command only. For routing, use the installed runtime Python
and run both. Keep the results private.

```sh
"<python>" -I -B "<skill-dir>/scripts/profile_evidence.py" --source "<git-loopy-source>" \
  --skills-repo "<skills-catalog>" --config-home "<xdg-config-home>"
"<python>" -I -B "<skill-dir>/scripts/profile_evidence.py" --installed \
  --skills-repo "<skills-catalog>" --config-home "<xdg-config-home>"
```

Each reader checks profiles and skills **together** at its own snapshot (or legacy
pin when inspecting a pre-cutover checkout). `--source` stages and validates a
Catalog snapshot from `<git-loopy-source>`'s `skills/`, `profiles/`, `LICENSE`,
and `VERSION`; `--installed` verifies the installed Runner's packaged snapshot
and matching installation. Neither substitutes an unverified working tree or
external branch tip.
Require exit 0 and all seven roles. Different snapshot identities are fine if `access`,
`required` and `permitted` agree for each role. Stop on conflicting contracts,
an invalid snapshot/profile pair or unavailable evidence.

Report `installation` drift separately. Maintainer links under
`<xdg-config-home>/git-loopy/skills/` can make the launch reader reject a
profile such as `planning` even when its snapshot `to-tickets` is valid.
Do not run the launch check against those links, replace them, refresh the
install or run `doctor --apply`. Role access evidence does not establish launch
readiness or replace model, Config and session checks.

Record the snapshot identities (or legacy revisions) and profile hashes with the
constraints in `source` or `runtime.notes`. In routing's `runtime.source_files`,
hash the source's `profiles/*.md` alongside the actual readers (`config.py`,
`cli.py`, `session.py`, `agent_profiles.py`, `catalog_snapshot.py`, and
`skill_install.py`; hash legacy `git-loopy/python/git_loopy/skill_source.json`
only when inspecting a pre-cutover checkout that still carries it).
Keep paths outside that checkout out of `source_files`.

## Reader discovery

Read-only inspection of git-loopy at
`b1ee94f314b3b24c5b824d06d796264eb6a3f9cc` established these discovery leads:

- `_resolve_context_tier` in `cli.py` has flag, environment, project, global,
  default precedence. `context_tier` is a real run-wide setting; it is forwarded
  to `create_session` in `session.py`. `[routing]` entries still hold pairs.
  Do not repeat the obsolete claim that there is no operator-facing tier.
  Different per-task tiers require a reader the current routing table lacks.
- ADR-0035's historical write-capable review restriction must be read with
  ADR-0057's amendment and ADR-0072. `agent_profiles.py` requires review profiles
  to be read-only and require code-review; `session.py` excludes edit tools for
  read-only access. Re-check the actual role being configured. Do not impose a
  superseded write-capable restriction on the current dedicated Reviewer.
- The recommended Static recipe reserves `max` for escalation and retains its
  historical review restrictions; the Dynamic contract does not inherit those
  historical model/vendor rules. Decide which policy and surface is in scope.
  Do not retune Dynamic routing or overwrite measured calibration.

These are not a frozen policy, capability observation, or new model
recommendation. Refresh against the user's actual checkout and installed
runtime. Include the relevant amended ADRs and profile files in the digests.
Keep unrelated Config, measured routes, project overrides and escalation intact.

## Role distinctions

Use the target scorecard profiles or routing evidence role matrix as the work objective, not proof
of current tools. `task` executes bounded commands; git-loopy `test` authors
tests. Planning is not rubber-duck; docs is not research; chore is not task.
For new shipped built-ins record their actual work and access rather than
silently assigning the nearest familiar name.

Only the installed CLI's recorded built-ins determine whether to bind `task`.
Without it, use `general-purpose` for build and CI commands, not test authoring.
The catalog maps `ask` to exploration, `capacity` to research, `ghcp-handoff`
to documentation, `model-scorecard` to maintenance and `playwright-cli` to
general-purpose automation. These bindings do not depend on `task`. Full
decisions freeze both the skill roles and the profiles they resolve to.

## Run-wide default

Git-loopy uses the top-level `model` and `reasoning_effort` for work without
a matching Static route. This pair is independent of the seven `[routing]`
rows, the Dynamic selector and the Copilot parent (`--main-model`).

For each tier, rank fixed, selectable SDK variants by **highest measured
Artificial Analysis Intelligence Index**. Use the exact advertised effort
that earned the score, including `max` (ADR-0056). Require a positive prompt
cap for that tier. Exclude estimates, missing scores and models without an
effort dial. Break exact ties by model ID, then effort, in ascending order.
Task bands, speed weights and the task-only `max` reservation do not apply.
Routing takes the winner for the shared tier. A missing winner blocks routing.

## Fresh and recorded scorecards

The scorecard uses the same current-contract investigation for fresh capture
and recorded replay. Supply `role-constraints.json`: `schema_version: 1`,
`source` identifying the reader/revision, timezone-qualified `captured_at`
within 24 hours, and `roles.<role-id>.allowed` for every target profile role.
Allowed entries have exactly `model`, `effort`, `context`; scorecard role IDs
use `git-loopy:<type>`, efforts use JSON null for no control, and tiers use
`default` or `long_context`. An empty list blocks that role.

Do not derive access merely from a harness model listing. Apply current tools,
amended ADRs, escalation policy, actual context readers and applicable
diversity before recording permissions. A saved record is not a new inspection:
replay validates its age and contents without changing timestamps. Fresh
capture copies the supplied record unchanged and uses the same scorer guard.
The target profiles' quality/effort/diversity scoring policy also applies;
it is not proof of a historical runtime restriction or permission to retune
Dynamic routing. Report conflicts instead of silently rewriting policy.

## Routing decisions

Routing uses qualified `git_loopy:<type>` IDs and JSON null when no effort
control exists. Each role records explicit allowed triples after applying current access,
escalation, policy and context-reader restrictions. The guard intersects these
with that role's harness observation; equivalent roles must have a common
triple and reference one profile. An empty intersection is a blocker, not
permission to split equivalent jobs.

Where diversity applies, record the actual parent's or implementer's model,
vendor/family, source and observation time, plus a sourced family mapping for
candidates. A historical default is not the current caller. Explicitly explain
when no diversity restriction applies. Diversity never establishes eligibility.

Record actual prompt consumption plus output/reasoning/tool-history headroom
in `need_tokens`, with its source in `context_usage`. If only a role estimate
is available, label that gap and uncertainty; do not present it as a measured
working set. Select a sufficient supported tier. A skill's prompt-cap label or
agent metadata does not establish a runtime session setting.

Both routing application scopes also update the recommended Static source
recipe. Inspect that separate surface and record its current reserved efforts,
per-role excluded models and vendor-separation pairs in `runtime.static_recipe`
using routing's recorded-input contract. Include inspection time, source explanation and hashes
matching the cited runtime source files and amendments. Empty restrictions
require explicit evidence of permission. The shared guard checks this record
before optional paid review and again on application; missing or stale evidence
blocks the decision. Do not copy Static restrictions onto Dynamic role access.
