# Chain hooks

`.github/hooks/git-loopy-chain.json` registers two completion hooks, both
through the repository-relative resolver `.github/hooks/git-loopy-chain.sh`.
`subagentStop` runs `chain.sh complete`, closing the finished chain hop in the
per-clone `.git-loopy/` ledger. `agentStop` delegates `reenter` through
`.github/hooks/git-loopy-agent-stop.py` to ask the parent to report the outcome.
It stops asking after three unconfirmed requests. Reporting a completion does
not start another run.

The resolver looks for `skills/setup-git-loopy-skills/scripts/chain.sh` in
`${COPILOT_HOME:-$HOME/.copilot}`, then in the checkout. For `subagentStop`
only, it can fall back to the older `skills/next/scripts/chain.sh complete`
to finish outstanding ledger entries. `agentStop` never uses that helper,
whose re-entry would request the retired router. If an event has no
executable helper, the resolver reports `no chain.sh found` and exits `0`.
`.github/hooks/git-loopy-hook-log.sh` appends every invocation, including that
stand-down, to `.git-loopy/hook-invocations.jsonl`. Copilot runs repository
hooks only in trusted folders.

The revised `/setup-git-loopy-skills` configures the tracker and does not
install or repair hooks. This repository tracks its own hook files. When
updating copied hooks in another checkout, use the revised helper paths in
both the resolver and the `agentStop` shim; keep unrelated hooks and existing
ledger records. Updating the pinned Run catalog alone does not update Copilot
CLI's copy of the shared helpers.
