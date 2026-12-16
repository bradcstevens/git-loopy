Quickstart:

```sh
npx skills add bradcstevens/git-loopy-skills --skill=model-routing
```

```text
/model-routing research-only using <git-loopy-source> and <skills-catalog>
```

[Skill source](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/model-routing)

## Research without configuration changes

This independently installable skill bundles the authenticated inventory and
shared decision guard. It researches exact supported profiles, checks current
role/runtime constraints, and saves a private versioned decision plus generated
current/proposed tables. No reviewer account, setup, service call, billing,
dependency installation or managed-target change is required by its command.

The agent collects evidence using the five-source, two-independent-experiment
gate. The offline command consumes those recorded observations and measurements:

```sh
python3 "<installed-model-routing>/scripts/research.py" research-only \
  --source "<git-loopy-source>" --skills-repo "<skills-catalog>" \
  --input "<private-input-dir>/research.json" --run-dir "<new-private-output-dir>"
```

Resolve both checkouts before researching. Capture the installed and SDK-pinned
CLIs independently; verify shipped built-ins through explicit binary-bound
evidence, not a guessed RPC or custom-agent list. See the bundled
[inventory](../skills/model-routing/references/inventory.md),
[input contract](../skills/model-routing/references/decision.md), and
[current-constraint guide](../skills/model-routing/references/roles.md).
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

The legacy [set-task-models](./set-task-models.md) entry remains usable during
migration. Do not run it automatically after research. Optional reviewer setup,
blind review and saved-decision application are separate follow-on operations,
not hidden prerequisites or permissions granted by this command.

## Offline examples and extension point

`python3 scripts/test-model-routing.py` is the registered offline public-command
suite in `scripts/validate-skills.sh`. It installs the skill alone, uses recorded
external observations in disposable targets, and asserts private artifacts,
actionable failures and exact unchanged managed bytes.

Add reviewer-setup examples to this same script when that operation is added;
its validation registration already exists. Shared copies are checked by
`python3 scripts/sync-model-inventory.py --check`. No live account, paid request
or package download belongs in these examples.
