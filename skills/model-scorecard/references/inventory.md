# Authenticated capability inventory

`scripts/list_models.py` is a standalone, read-only helper. Bundle this file
with a consumer that needs inventory; it imports no sibling skill or git-loopy
module. Run it with the existing prepared Copilot SDK environment. It does not
install dependencies, download a runtime, create a session, or make a model
request.

```bash
uv run --project "<git-loopy>/git-loopy/python" --no-sync python \
  "<skill-dir>/scripts/list_models.py" --harness copilot-cli --out "<private-run>/models-copilot.json"
uv run --project "<git-loopy>/git-loopy/python" --no-sync python \
  "<skill-dir>/scripts/list_models.py" --harness sdk --out "<private-run>/models-git-loopy.json"
```

The scorecard build uses these two single-harness artifacts. Other consumers
can request `--harness both`, or repeat `--harness`, to produce one artifact
with an `observations` map keyed by `copilot-cli` and `sdk`. Repeated requests
for the same harness capture it once. A single-harness request does not resolve,
start, or require the other harness.

## Identity and reuse

`copilot-cli` resolves `copilot` on `PATH`. `sdk` resolves only the complete,
already-cached runtime for the installed SDK's `CLI_VERSION`. Each uses an
explicit stdio connection to that executable, regardless of inherited
`COPILOT_CLI_PATH` or SDK default-transport overrides. The executable's version
must agree with the connected runtime's `status.get` response, and the SDK
runtime must agree with the SDK pin.

Pass `--reuse <artifact>` to reuse a single observation or an observations map.
The option is repeatable. For each requested harness, the helper rechecks
authentication, account fingerprint, executable identity and version. Only a
matching observation between zero and 24 hours old is reusable. Its original
timestamp and capability data remain unchanged; `models.list` and built-in
discovery are not called again. A requested harness absent from the saved
artifact is captured once. Identical duplicate observations are coalesced;
conflicting observations are a gate, never last-writer-wins.

A stale, changed, or incomplete saved observation stops the command. Inspect
the reported prerequisite, then deliberately recapture without `--reuse`.
The helper does not silently refresh a saved decision's evidence.

## Artifact contract (schema version 1)

Each observation contains:

| Field | Meaning |
| --- | --- |
| `source` | `authenticated models.list`; no public-catalog or Config fallback |
| `harness` | `copilot-cli` or `sdk`, never interchangeable |
| `captured_at` | Timezone-qualified UTC observation time |
| `cli_identity` | Resolved executable path and SHA-256 digest |
| `cli_version` | Observed executable and connected-runtime version |
| `account` | Authenticated flag and SHA-256 fingerprint of host, case-normalized login and authentication type |
| `builtin_agents` | Sorted shipped names discovered separately through `agents.getBuiltins`, not inferred from models or authored agents |
| `models` | Sorted, deduplicated observations with exact listed IDs |

Each model contains `id`, `name`, `policy`, `eligible`, `fixed_choice`,
`selectable`, `effort_configurable`, `effort_control`, `efforts`,
`context_tiers`, and `tier_prompt_caps`. The existing scorecard fields
`default_cap` and `long_cap` remain available.

- Policy must explicitly be `enabled`, `unconfigured`, or `disabled`.
  Disabled models are ineligible. Only eligible fixed choices are selectable.
- `auto` and rows marked by the listing as aliases, routers or
  compatibility-only are not fixed choices. The helper does not synthesize
  aliases or load saved compatibility rows from a catalog.
- Absent/null `supportedReasoningEfforts` means no effort control:
  `effort_control: "none"`, `effort_configurable: false`, `efforts: []`.
  An explicitly advertised `"none"` is a real effort value, not that state.
  An empty advertised array means unavailable effort values; it gates a
  selectable model rather than becoming an uncontrolled choice.
- `default` is the base context tier. A non-null billing `longContext` block
  establishes the `long_context` tier. Prompt capacities come from
  `maxPromptTokens`; the default tier can also use the observed capability
  limit `max_prompt_tokens`. A total context-window limit does not establish a
  prompt cap or a long tier. Missing prompt caps gate selectable choices.

Missing authentication, uncertain identity, absent policy, conflicting
duplicates, unavailable required capabilities, or unavailable built-in
discovery produce exit 2 with a recovery action. No existing output artifact
is replaced on these failures. A successful artifact is owner-readable and
owner-writable only (`0600`). Console output contains harness names and model
counts, not authentication responses. The helper stores no credential, raw
authentication response, token, or login name. Keep the run directory private
and outside source control; preserve the machine's configured package feeds.
