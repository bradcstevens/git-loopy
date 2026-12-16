---
name: model-roster
description: Audit git-loopy's pinned model roster against authenticated harness evidence without changing source or Config.
model: claude-sonnet-5.5
effort: medium
context: 200K
disable-model-invocation: true
---

# Model roster

`/model-roster audit` explains roster drift. It does not repair it, select model
winners, or authorize configuration changes. This skill installs independently;
its inventory helper is bundled. No sibling skill is required.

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
The inventory pins its stdio executable, checks authentication and runtime
identity, and captures `models.list` once. PATH-installed CLI results and public
catalogs are not substitutes. The source checkout's actual
`HarnessModel.from_model_info` interprets SDK `ModelInfo` objects from that
capture; scorecard routing-suitability gates do not reinterpret the roster.

Built-in discovery is not a roster prerequisite. The prepared SDK exposes
custom-agent discovery, not a supported shipped-built-in listing. The helper
does not call `agents.getBuiltins`, infer shipped names from custom discovery,
or guess them. Consumers that need built-ins must supply explicit, binary-bound
recorded evidence; see [the inventory contract](references/inventory.md).

## Explain the report and stop

The JSON report includes the CLI stamp, executable identity and capture source;
added, changed, unchanged and absent IDs; exact effort/tier differences; Python
mirror differences; and ADR provenance. A pin change is reported separately from
backend-catalog drift through an unchanged pin. Provenance is unverified when a
current record cannot be identified unambiguously; a historical version mention
is not proof of the current stamp.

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
Config in any scope, SDK pins, routes, defaults, skill headers or agents. Do not
create a model session, perform paid work, restart a job, or edit the current
session. The existing `/sync-model-roster` remains available for explicitly
requested repairs during migration; an audit does not invoke it.
