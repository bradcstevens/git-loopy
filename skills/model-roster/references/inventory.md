# Authenticated capability inventory

`scripts/list_models.py` is the authoritative standalone, read-only helper.
`scripts/sync-model-inventory.py --write` at the repository root projects exact
copies into independent consumers (`model-roster` and `model-routing`); `--check` detects
drift in the helper and this contract. The helper imports no sibling skill or
git-loopy module. Run it with the existing prepared Copilot SDK environment. It does not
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

The installed CLI reader uses the read-only stdio JSON-RPC subset for protocols
3 and 4. It checks `connect` (legacy `ping` only for method-not-found) against
`status.get` before using `auth.getStatus` and `models.list`. The prepared SDK
keeps its own handshake and protocol checks for the pinned runtime. A mismatch
never switches executables. Reuse and saved-decision preflight check the same
readers; recapture older observations without protocol evidence.

`copilot-cli` resolves `copilot` on `PATH` and checks its `--version`.
`sdk` uses the installed SDK's `CLI_VERSION` and its complete cached runtime.
On SDKs with a hostless bundle, it selects `copilot-runtime` directly. The
optional `copilot` alias is neither required nor created. The wrapper serves
stdio but does not support `--version`. Older SDKs use their cached CLI entry
point. Neither path provisions a runtime or substitutes the other harness.

Each connection explicitly selects that executable over stdio, regardless of
inherited `COPILOT_CLI_PATH` or default-transport overrides. Before listing or
reusing models, `status.get` must match the standalone version for `copilot-cli`
or the SDK pin for `sdk`. The two harnesses need not match each other.

Pass `--reuse <artifact>` to reuse a single observation or an observations map.
The option is repeatable. For each requested harness, the helper rechecks
authentication, account fingerprint, executable identity and version. For `sdk`,
the SDK package version must also match, even if the CLI pin stayed the same.
Recapture older SDK artifacts that lack this field. Only a
matching observation between zero and 24 hours old is reusable. Its original
timestamp and capability data remain unchanged; `models.list` and built-in
discovery are not called again. A requested harness absent from the saved
artifact is captured once. Identical duplicate observations are coalesced;
conflicting observations are a gate, never last-writer-wins.

Capture once at this boundary, then pass the same artifact to roster
`audit.py audit --reuse <artifact>` or `audit.py repair --reuse <artifact>`
(including preview and authorized apply), and to a fresh scorecard build with
`build.sh ... --reuse <artifact>`. These options are repeatable and accept either
artifact shape. Each consumer rechecks the relevant current account and binary
without another listing. Routing research takes the unchanged observations in
its input JSON and does not capture again. Saved routing application is a new
revalidation invocation: it captures current capabilities once per harness to
detect changes, but never repeats research or reviewer requests.

Older schema-1 observations recorded an omitted `policy` as a missing state.
Reuse, scorecard replay and new research accept that interpretation only if
the entire old model list matches the raw rows under the old rule. They
recompute eligibility without changing the raw listing or timestamp. A saved
routing decision is frozen: if its interpretation or live policy changes,
start new research rather than applying it.

A stale, changed, or incomplete saved observation stops the command. Inspect
the reported prerequisite, then deliberately recapture without `--reuse`.
The helper does not silently refresh a saved decision's evidence.

## Artifact contract (schema version 1)

Each observation contains:

| Field | Meaning |
| --- | --- |
| `source` | `authenticated models.list`; no public-catalog or Config fallback |
| `harness` | `copilot-cli` or `sdk`, never interchangeable |
| `sdk_version` | Prepared SDK package version (`sdk` observations only) |
| `captured_at` | Timezone-qualified UTC observation time |
| `protocol_version` | Runtime protocol verified by the selected reader |
| `cli_identity` | Resolved executable path and SHA-256 digest |
| `cli_version` | Connected runtime version verified against the selected harness |
| `account` | Authenticated flag and SHA-256 fingerprint of host, case-normalized login and authentication type |
| `builtin_agents` | Sorted shipped names from explicit recorded evidence, or `[]` when discovery is unavailable |
| `builtin_discovery` | Explicit `unavailable` status, or `recorded` with the supplied source and matching runtime identity |
| `raw_models` | Exact wire rows, retained for consumers that must apply their own harness interpretation |
| `models` | Sorted, deduplicated observations with exact listed IDs |

Each model contains `id`, `name`, `policy`, `eligible`, `fixed_choice`,
`selectable`, `effort_configurable`, `effort_control`, `efforts`,
`context_tiers`, and `tier_prompt_caps`. The existing scorecard fields
`default_cap` and `long_cap` remain available.

- If the raw row omits the entire optional `policy` key, use the authenticated
  listing for **that harness and account only**. Record `policy: null` and
  `policy_omitted: true`, not an explicit grant. All fixed-choice, capability,
  role, quality and diversity checks still apply.
- If `policy` is present, only `state: enabled` or `state: unconfigured` passes.
  `disabled` is a denial. An explicit null, a malformed block, or a missing,
  malformed or unrecognized state stays excluded with a private `policy_issue`.
  For each harness, research lists selectable models with omitted policy
  separately from unresolved rows.
  Never infer access from another harness, a roster, a picker or Config.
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

`--purpose roster` captures incomplete routing capabilities without converting
them into routing recommendations. It still checks authentication, identity,
nonempty models, duplicate consistency and artifact integrity. It does not gate
on absent policy, empty advertised efforts, missing prompt caps or the absence
of a selectable fixed choice. `/model-roster audit` uses this mode and interprets
the raw rows through the source checkout's SDK `ModelInfo.from_dict` and actual
`HarnessModel.from_model_info`, rather than the helper's scorecard projection.
In particular, absent policy is not `disabled`; empty advertised efforts remain
configurable; tiers come from non-null billing blocks, not prompt-cap guesses.

## Shipped built-ins are a separate prerequisite

The prepared SDK's `ServerAgentsApi` exposes `discover` and
`get_discovery_paths` for **custom** agents. It does not establish a supported
shipped-built-in listing. The helper never calls the unverified
`agents.getBuiltins` RPC. An unavailable built-in listing cannot prevent model
inventory or roster audit.

A consumer that needs shipped names must pass `--require-builtin-agents`.
That gates unless the observation has explicitly recorded evidence. Supply
`--builtin-agents <private-record.json>` (repeatable, one per harness):

```json
{
  "harness": "sdk",
  "cli_version": "4.5.6",
  "cli_sha256": "<sha256 of the resolved executable>",
  "source": "<exact independently verified shipped-agent listing or documentation>",
  "names": ["explore", "general-purpose"]
}
```

These are synthetic example names and a fixture version, not a current runtime
claim. Obtain the actual names from an independently verified consumer/runtime
surface and record its exact source. No command or SDK endpoint for that surface
is assumed here. Do not copy a custom-agent inventory or guess a hardcoded list.
The helper validates the harness, CLI stamp, executable digest and nonempty
source/names before attaching the record. It labels the result `recorded`, not
RPC-discovered. Keep this explicit evidence private. Existing saved observations
with matching recorded evidence can satisfy `--require-builtin-agents`; adding
or replacing evidence requires deliberate recapture without `--reuse`.

Missing authentication, uncertain identity, no selectable fixed choice in routing mode,
conflicting duplicates, unavailable required routing capabilities, or missing
explicitly required built-in evidence produce exit 2 with a recovery action. No existing output artifact
is replaced on these failures. A successful artifact is owner-readable and
owner-writable only (`0600`). Console output contains harness names and model
counts, not authentication responses. The helper stores no credential, raw
authentication response, token, or login name. Keep the run directory private
and outside source control; preserve the machine's configured package feeds.
