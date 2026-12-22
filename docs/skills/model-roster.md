Quickstart:

```sh
npx skills add bradcstevens/git-loopy --skill model-roster
```

```text
/model-roster audit the git-loopy source checkout at <absolute-path>
```

[Skill source](../../skills/model-roster/SKILL.md)

No mode argument requests roster repair; `audit` stops at a comparison without
writes. See [model skill selection, migration and costs](./model-skills.md).
Installing or reading this skill starts nothing and requires no sibling skill.

## Read-only roster audit

The independently installed skill bundles its command and authenticated inventory
helper. It needs no sibling skill. It requires the intended git-loopy source
checkout, its already-prepared `git-loopy/python/.venv`, and authentication for
that SDK's cached pinned CLI. It installs or downloads nothing.

```sh
python3 "<installed-model-roster>/scripts/audit.py" audit --source "<git-loopy-source>"
```

The command re-enters the source's prepared Python environment without syncing
dependencies, disables automatic CLI updates and bytecode writes, and retains
the machine's package-feed configuration. It captures the pinned listing once,
then passes SDK `ModelInfo` objects through the source's real
`HarnessModel.from_model_info`. A different PATH-installed CLI cannot replace
that evidence.

The SDK's headless `copilot-runtime` works without a `copilot` alias. Its
`status.get` version must match the SDK pin; only the separate interactive CLI
uses `--version`.

The JSON report compares the fallback fixture with live effort/tier capabilities,
its literal Python mirrors and ADR-0019's recorded SDK version, CLI stamp and
roster digest. It lists added,
changed, unchanged and absent rows, explains compatibility retention without
claiming account eligibility, and distinguishes backend catalog drift from a pin
change. Auto's documented, deliberately unpopulated model-dependent tier is shown
separately instead of creating false catalog drift. Ambiguous provenance is
reported as unverified, not guessed. Exit `0`
means a completed report, including detected drift; exit `2` means a blocked audit
with a recovery action. No report is emitted for a blocked capture.

The report changes no source, Config, pins, routes or defaults. Audit does not
repair drift, select models, make paid calls, or change the current session.

## Authorized roster repair and one Config scope

Preview a repair against the chosen checkout and its existing edits:

```sh
python3 "<installed-model-roster>/scripts/audit.py" repair --source "<git-loopy-source>"
```

Add `--apply` only when repair was requested. A roster-only repair changes only
the fixture, its Python mirrors and CLI stamp, and ADR provenance as needed.
It preserves schema/contract versions, model ordering, the source effort
vocabulary, existing unrelated edits and documented compatibility rows. New IDs
are appended in sorted order. Unexplained absences are also preserved and
reported, not silently deleted. Auto's documented tier omission stays intact.
This operation does not upgrade the SDK or alter its lockfile.

When upgrading the SDK separately, run the roster repair with a new authenticated
capture from the prepared SDK, even if it pins the same CLI. Include its
verified outputs in the upgrade. For the capture and no-change comparison,
see [prerequisites and operations](../../skills/model-roster/references/operations.md).

Config changes require explicit requested values, one scope and the repository
whose effective configuration should be inspected:

```sh
python3 "<installed-model-roster>/scripts/audit.py" repair --source "<git-loopy-source>" \
  --scope project --project "<repository>" \
  --set model=MODEL --set reasoning_effort=EFFORT --set context_tier=TIER \
  --route implementation=MODEL,EFFORT
```

Replace the uppercase placeholders with verified requested capabilities and omit
unrequested settings. Preview first, then append `--apply`. A separate invocation
captures once and replans from current files, rather than replaying saved evidence.
Use `--scope global` for the global file, but retain `--project` so the readback
can explain project overrides. The source and Config repository can differ.
Ambiguous scope stops before capture or writes.

The plan reports all target paths, baseline hashes, observed roster differences,
retained rows and provenance. The writer verifies the repaired source before
merging Config. Requested or preserved combinations that do not fit the repaired
roster stop without writes. Config edits preserve comments, unrelated settings,
other task routes, routing policy and file modes. Bounded root assignments and
inline `[routing]` entries are supported; unfamiliar target syntax and symlinks
stop with a recovery action instead of being rewritten.

Persisted values are read back alongside effective values from the chosen
source's real `configcmd.run_get` command reader, in a fresh process. Environment,
project and routing-policy overrides can make effective values different; the
report identifies those inputs. Selecting a model without a saved or requested
effort does not inherit git-loopy's pure-default effort. All three effective
defaults are reported when a default changes. The PATH-installed runtime may
still have an older roster. It is not replaced or verified, and its rejection
must not cause a scope switch or a model substitution.

Concurrent edits stop completion. Rollback restores only files that still match
this run's writes; remaining partial paths are reported and another writer's
edits are retained. Failed roster verification prevents Config writes. Repeating
a completed repair reports `changes: []` and leaves target bytes unchanged.
Repairs do not select models, make paid calls, or change the current session.
Exit `0` reports `status: planned` or `status: repaired`; exit `2` means a gate
or failed application. Failure diagnostics identify retained partial file state.

## Separate harnesses and built-ins

The [bundled inventory contract](../../skills/model-roster/references/inventory.md)
also documents independent `copilot-cli` and `sdk` captures. Those observations
cannot be substituted for each other. Roster audit uses only `sdk`.

The prepared SDK exposes custom-agent discovery only. No unsupported built-in
RPC is attempted. Model capture reports built-in discovery as unavailable unless
the consumer supplies explicitly recorded, runtime-bound shipped-agent evidence.
A consumer that needs those names must request `--require-builtin-agents`; neither
custom agents nor a hardcoded list can fill that prerequisite.

## Offline command examples

`python3 scripts/test-model-roster.py` runs isolated installs against recorded
external responses: clean and divergent harnesses, effort/tier changes, retained
and unexplained absent rows, changed pins, mirror/provenance differences, and
blocked source/environment/authentication/capture. Repair examples cover
roster-only planning/application, both Config scopes, effective overrides,
unsupported values, failed verification, concurrent edits, safe rollback and
idempotent repetition. They check exact changed paths and preserved bytes.
No live capture or package download is part of these tests.

An optional contract example copies the actual adjacent git-loopy source into the
disposable target, substitutes only external harness responses, and exercises
its real Config reader:

```sh
MODEL_ROSTER_REAL_SOURCE="<git-loopy-source>" \
  PYTHONDONTWRITEBYTECODE=1 python3 scripts/test-model-roster.py
```

The referenced checkout is read-only. Standard examples use recorded public
contracts and require no adjacent checkout.
