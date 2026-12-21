Quickstart:

```sh
npx skills add bradcstevens/git-loopy --skill model-routing
```

```text
/model-routing research-only using <git-loopy-source> and <skills-catalog>
```

[Skill source](../../skills/model-routing/SKILL.md)

## Refresh the roster, scorecard and runtime together

```text
/model-routing refresh
```

Use this mode when you want **all three writes** in one invocation. Identify
the git-loopy source and skills catalog checkouts and authorize the targets.
After a shared preflight, routing repairs the roster without changing Config,
publishes the scorecard and its skill/agent picks, then researches and applies
runtime-only choices. The last step cannot replace the scorecard's catalog
picks. For runtime changes alone use `/model-routing --runtime-only` instead.

The [refresh procedure](../../skills/model-routing/references/refresh.md) uses
one discovery per harness and revalidates the decision before application.
It stops at the first failure and reports what changed, what did not run and
where to resume. Completed stages are not automatically rolled back. No paid
review runs unless you explicitly request `/model-routing refresh --blind`.

Start with the installed CLI and SDK model lists. The scorecard collects
public measurements and GitHub task guidance, joins them to those lists
locally, and records gaps per model. A browser sample is optional. Hugging
Face's Artificial Analysis embed is not a second experiment. The private
[refresh comparison](../../skills/model-routing/references/decision.md#using-a-refresh-comparison)
feeds runtime selection directly: shared work needs a shared model, effort
and tier, and git-loopy needs one tier across its seven task routes and
run-wide default.

For work without a matching Static route, both refresh and ordinary routing
set the top-level `model` and `reasoning_effort` in the global Config
(`~/.config/git-loopy/config.toml` by default) and the source checkout's
`git-loopy/config.toml`. The [run-wide default](../../skills/model-routing/references/roles.md#run-wide-default)
uses the highest measured Intelligence Index at an SDK-supported effort
for that tier, including `max`. It can differ from `implementation`.
`--main-model` identifies the Copilot parent for independent critique;
it is not the git-loopy default.

Refresh checks [verified role access](../../skills/model-routing/references/roles.md#verified-role-evidence)
separately from Planner launch readiness. If maintainer symlinks cause
installation drift, the readers verify the staged or packaged snapshot locally
without replacing the links. Missing or invalid snapshot/profile evidence and conflicting
role contracts still stop refresh before model discovery.

## Research without configuration changes

This independently installable skill bundles the authenticated inventory and
shared decision guard. It researches exact supported profiles, checks current
role/runtime constraints, and saves a private versioned decision plus generated
current/proposed tables. No reviewer account, setup, service call, billing,
dependency installation or managed-target change is required by its command.

The agent uses the best available attributable evidence for the licensed
models. There is no site quota. The offline command consumes those recorded
observations and measurements:

```sh
python3 "<installed-model-routing>/scripts/research.py" research-only \
  --source "<git-loopy-source>" --skills-repo "<skills-catalog>" \
  --input "<private-input-dir>/research.json" --run-dir "<new-private-output-dir>"
```

Resolve both checkouts before researching. Capture the installed and SDK-pinned
CLIs independently; verify shipped built-ins through explicit binary-bound
evidence, not a guessed RPC or custom-agent list. See the bundled
[inventory](../../skills/model-routing/references/inventory.md),
[input contract](../../skills/model-routing/references/decision.md), and
[current-constraint guide](../../skills/model-routing/references/roles.md).
The command does not re-authenticate recorded inputs; future application must.

General-purpose/implementation share a profile, as do code-review/review.
Their live capabilities and current constraints must intersect. Other jobs stay
distinct, especially executing commands versus authoring tests. Actual context
consumption, effort controls and applicable reviewer diversity are gates.
Current git-loopy has a real **run-wide** context setting; that does not make
different per-task tiers representable.

Record full or runtime-only intent independently of review selection. Both stop
at research. Outputs must be outside source control: directories `0700`, files
`0600`. Exit `0` means completed research, not application authorization. Exit
`2` identifies a prerequisite or blocked decision. Incomplete evidence or an
unsatisfied constraint leaves private blocked findings when inputs are
structurally readable. An unverified inventory or missing checkout stops before
creating outputs. Existing run directories are never overwritten.

See [selection, migration, scope and costs](./model-skills.md) for the retired
names. No old skill is required. Optional reviewer setup
and saved-decision application are separate follow-on operations,
not hidden prerequisites or permissions granted by this command.

## Opt-in blind review

```text
/model-routing research-only --blind
```

Only explicit `--blind` in ordinary routing, research-only or refresh requests paid review:
**one billable request per
distinct profile**, including research-only. Check local readiness before
research; unavailable requested review stops rather than being skipped.
Scope remains independent: full or runtime-only research still changes no
managed target.

Follow the bundled [blind-review guide](../../skills/model-routing/references/blind-review.md).
The command freezes the independent eligible proposal, preflights every public
field before spending, then sends only public criteria and anonymous results
under randomized labels. Keep identities, winners, links, private findings,
traces and credentials local. Preserve workload, effort, harness and uncertainty
distinctions. A single candidate has support, not a comparative win; reviewer
probabilities are not task success rates.

Reconcile every agreement, disagreement, insufficient-support result and
abstention against original cited evidence:

```sh
python3 "<installed-model-routing>/scripts/research.py" research-only --blind \
  --source "<git-loopy-source>" --skills-repo "<skills-catalog>" \
  --input "<private-input-dir>/research.json" --run-dir "<new-private-run>"
python3 "<installed-model-routing>/scripts/research.py" reconcile \
  --input "<private-input-dir>/reconciliation.json" --run-dir "<private-run>"
python3 "<installed-model-routing>/scripts/validate_manifest.py" "<private-run>/decision.json"
```

The guide specifies reconciliation input. No final decision exists until that
step succeeds. Preserve `proposal.json`, `proposal-findings.md`,
`decision-review.json`, `decision.json` and generated `findings.md` together
outside Git. Exact hashes bind the decision to the proposal and per-profile
responses. The guard refuses missing, failed, malformed, incomplete, stale or
mismatched requested review. Reconciliation makes no calls and cannot widen
scope, add evidence or eligibility, or apply anything.

## Offline examples and extension point

`python3 scripts/test-model-routing.py` is the registered offline public-command
suite in `scripts/validate-skills.sh`. It installs the skill alone, uses recorded
external observations in disposable targets, and asserts private artifacts,
actionable failures and exact unchanged managed bytes.

Reviewer setup examples use a private terminal, isolated configuration and a
fake HTTPS transport. They exercise first use, legacy settings, rotation,
consent, cancellation, invalid inputs, failed samples, concurrent edits and
zero-cost status. Shared copies are checked by
`python3 scripts/sync-model-inventory.py --check`. No live account, paid request
or package download belongs in these examples.

Blind examples additionally exercise exact request counts and outbound content,
late invalid public fields with zero requests, disagreement, abstention,
insufficient support, failed transport, changed proposals and offline guard
replay. They use the same fake transport, never live service calls.

## Ordinary routing or saved application

```text
/model-routing
/model-routing --runtime-only --blind
```

Ordinary invocation researches, decides, optionally reviews and reconciles,
then applies the authorized plan. Default scope is full; runtime-only and blind
review are independent selections. A requested review must complete for every
profile. A blocked full plan never falls back to partial runtime success.

For already recorded inputs, the bundled composition command uses exactly the
same research, reconciliation and application commands:

```sh
python3 "<installed-model-routing>/scripts/route.py" \
  --input "<private-input-dir>/research.json" --run-dir "<new-private-run>" \
  --scope full --source "<git-loopy-source>" --skills-repo "<skills-catalog>" \
  --copilot-home "<copilot-home>" --config-home "<xdg-config-home>" \
  --runtime-python "<prepared-sdk-python>" --write
```

Omit `--write` to preview. Recorded scope must match. Explicit `--blind`
additionally requires `--reconciliation "<original-evidence-judgments.json>"`.
For interactive reconciliation, use research/review, reconcile and apply within
the ordinary invocation instead. Neither path lets the reviewer choose settings
without original-evidence judgments.

### Apply a saved full or runtime-only decision

```text
/model-routing apply <private-run>
```

Follow the [application guide](../../skills/model-routing/references/apply.md).
Preview with the bundled `scripts/apply.py`, explicit targets and
`--scope full --skills-repo "<authorized-catalog>"`, or `--scope runtime-only`;
add `--write` only after authorizing the plan.
The command checks the shared guard and frozen review bundle, revalidates both
accounts/harnesses and unchanged source contracts, then preflights the real
configuration readers and substituted session requests. It does not research,
rerank or request review. Full scope also preflights every catalog target and
uses the scorecard's bundled effective-picks projection. It checks the current
role map and current observed installed-CLI caps, not stale scorecard choices,
and refits skill contexts. Unmapped skills, insufficient or unsupported caps,
stale roles and invalid agents prevent all writes.

Full application saves only non-sensitive effective picks, headers and matching
agent fields, preserving handwritten content, ignored local skills and
independent agents. The ordinary comparison works without private inputs and
must agree; the second projection must make no changes. Runtime-only leaves
every catalog byte untouched. Both scopes share the journal, concurrency checks
and safe restoration across runtime and catalog targets.

All seven routes must fit the current run-wide context reader and retained
Static source-recipe constraints recorded in `runtime.static_recipe`. The
shared guard checks these fresh, hash-bound constraints during research, before
any requested paid review, and again during application. Missing or stale
evidence blocks eligibility; a complete report alone is not an eligible decision.
Inspect and cite amended source contracts rather than carrying historical
model, effort or vendor rules into a new checkout. These source-default rules
do not establish Dynamic reviewer access. Overrides, unsupported choices and stale or
changed prerequisites block every target write. When the project is the
source checkout itself, preview uses the proposed recipe as its project
Config, retaining the measured tier. New decisions verify the default with
an unlabeled session request in addition to the seven task requests. Replaying
a v1 decision leaves the existing run-wide model and effort intact.
Application preserves Copilot main-session settings, custom agents,
comments, modes, symlinks, other projects' overrides, measured
routing and escalation. It verifies effective readback and a no-change second
comparison, including separate installed-runtime reader/session checks and
reported source/default differences. Its private journal supports safe replay after its own source edits
and recovery without overwriting newer content. Edited source is not an
installed or rebuilt runtime.

`python3 scripts/test-model-routing-apply.py` adds offline replay examples.
Portable guards run without SDK dependencies. To exercise the actual prepared
readers, explicitly set `MODEL_ROUTING_RUNTIME_SOURCE`,
`MODEL_ROUTING_RUNTIME_PYTHON` and `MODEL_ROUTING_COPILOT` before running the
suite. It copies source into disposable targets and uses recorded external
inventory responses. It runs the real Copilot settings reader, git-loopy
precedence readers and `IterationSession`, replacing only external creation.
Cases cover context, expiry, account changes, overrides, concurrent edits,
partial failures, interruption, preservation and no-change replay. Missing
prepared readers are reported as skipped, never simulated success or downloads.
Full-scope examples include ordinary and reviewed decisions, current role/cap
checks, an invalid last agent, a concurrent catalog edit and a last-target
replacement failure that restores the complete transaction.

## Optional reviewer setup

```text
/model-routing setup
```

Setup ends after configuring the optional Microsoft-Decision-1.1 reviewer.
It performs no inventory, ranking, profile review, routing or projection.
The agent directs you to your own private interactive terminal:

```sh
python3 "<installed-model-routing>/scripts/reviewer.py" setup
python3 "<installed-model-routing>/scripts/reviewer.py" status
```

Enter the resource endpoint, deployment and hidden API key only at the terminal
prompts, never in chat or command arguments. Setup explains one **billable
synthetic sample** and requires explicit confirmation before sending it.
Cancellation, invalid input, a failed sample or a detected concurrent edit
does not replace prior working settings. Successful rotation preserves
unrelated entries.

For compatibility, settings remain in
`${XDG_CONFIG_HOME:-~/.config}/git-loopy/model-fit/.env` outside Git, with
directory mode `0700` and file mode `0600`. Existing local settings work without
the old skill; a clean install bundles all required setup code. Status validates
only local readiness: it makes no network call, displays no settings values,
changes nothing and costs nothing. Ordinary research is still independent of
reviewer setup.

Only the reviewer branch loads the [private setup guide](../../skills/model-routing/references/reviewer-setup.md).
Setup authorizes neither a later paid review nor calibration or application.
