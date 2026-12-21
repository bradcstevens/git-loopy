---
name: model-roster
description: Repair git-loopy's SDK-pinned roster and mirrors by default, change only explicitly requested values in one Config scope, or audit without writes.
model: claude-sonnet-5.5
effort: medium
context: 200K
disable-model-invocation: true
---

# Model roster

Run only when explicitly invoked. Installing or reading this skill starts
nothing. It works alone; no sibling skill or prior scorecard/routing run is
required. See [selection, migration and costs](references/modes.md).

## Mode and authority

- `audit`: report capability drift; change no source or Config.
- No mode argument: repair the roster and its mirrors. Change Config only for
  explicit values in one scope. For a ranked default in both Config files,
  use `/model-routing` instead.
- `repair` is the helper's explicit spelling of the default operation.

Neither mode ranks model winners, upgrades dependencies, purchases review,
starts sessions, changes skill headers/agents, or edits the active session.

## Ordered actions

1. Resolve the intended git-loopy **source checkout** to an explicit absolute
   path. Do not infer sibling clones or use an installed runtime as source.
   Follow [prerequisites and operations](references/operations.md); stop with
   the missing path and recovery action before capture if unprepared.
2. Read the bundled [inventory contract](references/inventory.md) when capturing
   capabilities. Use the existing SDK-pinned environment and preserve feeds;
   never install, download, or substitute installed-CLI capabilities.
3. Run `python3 "<skill-dir>/scripts/audit.py" audit --source "<source>"`,
   or the guide's `repair` plan. Inspect exact targets and differences before
   adding `--apply` for authorized repair. Config requires explicit values,
   one scope, and an identified project for effective readback.
4. Report drift, compatibility-only rows, provenance and limitations.
   Audit stops here. Repair also requires verified mirrors, persisted and
   effective Config readback, and a no-change second comparison.

Exit `0` means the operation completed, not that audit found no drift.
Exit `2` means blocked or failed. Report partial paths and unapplied targets
exactly; preserve concurrent edits and never widen scope to make repair pass.
Edited source does not establish that an installed runtime changed.
