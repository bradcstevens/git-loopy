Quickstart:

```sh
npx skills add bradcstevens/git-loopy-skills --skill=model-roster
```

```text
/model-roster audit the git-loopy source checkout at <absolute-path>
```

[Skill source](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/model-roster)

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

The JSON report compares the fallback fixture with live effort/tier capabilities,
its literal Python mirrors and ADR-0019's recorded provenance. It lists added,
changed, unchanged and absent rows, explains compatibility retention without
claiming account eligibility, and distinguishes backend catalog drift from a pin
change. Auto's documented, deliberately unpopulated model-dependent tier is shown
separately instead of creating false catalog drift. Ambiguous provenance is
reported as unverified, not guessed. Exit `0`
means a completed report, including detected drift; exit `2` means a blocked audit
with a recovery action. No report is emitted for a blocked capture.

The report changes no source, Config, pins, routes or defaults. Audit does not
repair drift, select models, make paid calls, or change the current session.
Use [sync-model-roster](./sync-model-roster.md) only for explicitly authorized
repairs while the legacy entry remains available.

## Separate harnesses and built-ins

The [bundled inventory contract](../skills/model-roster/references/inventory.md)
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
blocked source/environment/authentication/capture. Every invocation compares the
exact target file bytes before and after. No live capture or package download is
part of these tests.
