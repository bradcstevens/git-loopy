# Roster prerequisites and operations

Choose exactly one operation:

- `audit`: explain drift without writes.
- `repair`: plan a roster repair; apply it only when the user requested repair.
  Config writes require requested values and one explicit scope. This is the
  helper spelling of the skill's default repair mode.

Neither operation selects model winners or upgrades the SDK. This skill installs
independently; its inventory helper is bundled. No sibling skill is required.

## Resolve the source before capture

Use the intended git-loopy **source checkout**, not the installed `git-loopy`
command or an inferred sibling directory. Resolve its absolute path from the
request or ask for it. It must contain:

- `git-loopy/conformance/model-roster.json`
- `git-loopy/python/git_loopy/config.py` and `static_route.py`
- `docs/adr/0019-roster-derived-from-the-pinned-harness.md`
- the prepared `git-loopy/python/.venv/bin/python`

The command checks these prerequisites before capture, then uses that existing
Python environment. If it is missing or incomplete, report the exact prerequisite
and recovery action. Do not install dependencies, sync a lockfile, upgrade the
SDK, or download a runtime. Preserve configured corporate package feeds.

## Run the bundled audit

Substitute this installed skill's directory and the resolved source path:

```bash
python3 "<skill-dir>/scripts/audit.py" audit --source "<git-loopy-source>"
```

The prepared SDK's cached `CLI_VERSION` runtime is the sole roster authority.
For a hostless bundle, use the SDK's cached `copilot-runtime` directly. No
`copilot` alias or `--version` probe is needed. The inventory pins the stdio
executable, checks authentication and the server's `status.get` version against
`CLI_VERSION`, and captures `models.list` once. PATH-installed CLI results and public
catalogs are not substitutes. The source checkout's actual
`HarnessModel.from_model_info` interprets SDK `ModelInfo` objects from that
capture; scorecard routing-suitability gates do not reinterpret the roster.

If this run already captured the pinned harness, append
`--reuse "<private-inventory.json>"`. The option is repeatable and accepts a
single observation or a multi-harness artifact. Audit and repair recheck account,
CLI identity/version and freshness, then reuse the original timestamp and raw
listing. They do not call `models.list` again. Conflicting or changed provenance
stops before writes; deliberately recapture rather than editing the artifact.

Built-in discovery is not a roster prerequisite. The prepared SDK exposes
custom-agent discovery, not a supported shipped-built-in listing. The helper
does not call `agents.getBuiltins`, infer shipped names from custom discovery,
or guess them. Consumers that need built-ins must supply explicit, binary-bound
recorded evidence; see [the inventory contract](inventory.md).

## Audit: explain the report and stop

The JSON report includes the SDK version, CLI stamp, executable identity and capture source;
added, changed, unchanged and absent IDs; exact effort/tier differences; Python
mirror differences; and ADR provenance. A pin change is reported separately from
backend-catalog drift through an unchanged pin. The latest non-historical
ADR-0019 record must identify the prepared SDK version, the fixture's CLI stamp
and its roster digest. The digest covers the parsed fixture serialized with
`json.dumps(fixture, sort_keys=True)` in UTF-8, not the raw account listing.
A missing or ambiguous record, including an old record without a digest, is
unverified. An earlier matching version cannot prove the current record.

Absent fallback effort rows without tier claims are identified under the ADR's
documented compatibility-retention policy. The report states that this structural
classification does not establish entitlement. It never removes retained rows.
An absent row with a recorded tier remains unexplained drift.
The ADR's deliberate omission of Auto's model-dependent tier is reported as a
documented difference, not backend drift; its interpreted observation stays visible.

Exit `0` means the audit completed; read `status` (`clean` or `drift`). Exit `2`
means a prerequisite or capture is blocked. Missing authentication requires
sign-in to the pinned harness before a retry; never fill the gap from another
harness. Errors omit raw SDK exception text and authentication responses.

Audit ends at this report. Do not change the fixture, its mirrors, provenance,
Config in any scope, SDK pins, routes, defaults, skill headers or agents.

## Repair: plan, verify the roster, then merge one Config scope

Resolve the source and account for its existing edits. For Config changes, name
exactly one `--scope project` or `--scope global`, plus `--project <repository>`
for effective readback. The Config repository can differ from the source.
Project writes go to `<repository>/git-loopy/config.toml`. Global writes go to
`$XDG_CONFIG_HOME/git-loopy/config.toml`, or `$HOME/.config/git-loopy/config.toml`.
If scope is ambiguous, ask before writing. Roster-only repair takes no scope.

First run the plan, without `--apply`:

```bash
python3 "<skill-dir>/scripts/audit.py" repair --source "<git-loopy-source>"
```

For explicitly requested Config changes, append only the requested settings:

```bash
python3 "<skill-dir>/scripts/audit.py" repair --source "<git-loopy-source>" \
  --scope project --project "<repository>" \
  --set model=MODEL --set reasoning_effort=EFFORT --set context_tier=TIER \
  --route implementation=MODEL,EFFORT
```

The uppercase values are placeholders, not recommendations. Omit unrequested
options. `--set` accepts only these three defaults. `--route` accepts planning,
review, implementation, test, docs, chore and bugfix. Use `--scope global` for
machine defaults, retaining `--project` to expose project overrides.

Check the plan's exact target paths, baseline hashes, capability differences,
retained rows, provenance and requested Config values. When repair is authorized,
run the same command with `--apply`. Without `--reuse`, this captures once for that invocation
and plans against the files as they now exist; it does not replay a saved plan.
Do not treat an earlier preview as permission to overwrite intervening edits.

The command updates the fixture, literal effort/tier maps, CLI stamp and ADR
record together. It preserves existing model order, appends new IDs in sorted
order, uses the source's effort vocabulary, and preserves unrelated source edits,
schema and contract versions. Absent rows remain: documented compatibility is not
entitlement, and unexplained absent rows remain explicitly unresolved. Auto's
documented tier omission remains. No SDK, lockfile, routing policy or unrequested
default changes are permitted.

After a separately authorized SDK upgrade, use a fresh capture from the newly
prepared environment even if the CLI pin did not change. In that case only the
ADR record may need to move. Pass the capture to preview, apply and repeat with
`--reuse`. Never use the previous SDK's capture to attest the upgrade.

Requested values must fit the repaired roster without substituting a model,
effort, tier or scope. The command verifies the repaired representations and
provenance before writing Config. It then uses a fresh process and the source's
real `configcmd.run_get` reader before and after the Config write. Config merges
preserve unrelated entries, comments and modes. Unsupported target syntax,
symlinks, conflicting assignments, unknown capabilities, concurrent changes and
reader failures stop rather than trigger a whole-file Config rewrite.

On failure, the command restores only its unchanged writes. Report any remaining
partial paths exactly; never overwrite another writer's work to make rollback
look complete. No requested Config is written if roster verification fails.

Completion requires the verified source representations, requested persisted
values, effective readback, environment and project overrides, retained rows and
installation caveat. The reader belongs to the source checkout, not necessarily
the PATH-installed runtime. Installed commands are neither changed nor verified;
a stale installed command is not permission to change scope or downgrade a model.
Repeat the unchanged command to confirm `changes: []`.

No operation creates a model session, performs paid work, restarts a job, edits
the current session, or changes skill headers or agents.
