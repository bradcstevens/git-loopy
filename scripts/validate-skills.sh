#!/usr/bin/env bash
set -euo pipefail

# Runs offline YAML, packaged-link and positional-parameter checks, docs link
# checks, scorecard projections and script suites.

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

if ! command -v ruby >/dev/null 2>&1; then
  echo "error [tool/dependency]: Ruby with Psych is required for skill linting." >&2
  exit 2
fi
ruby scripts/lint-skills.rb

fail=0
err() {
  echo "error: $1" >&2
  fail=1
}

count=0
while IFS= read -r skill_md; do
  dir="$(dirname "$skill_md")"

  # A git-ignored skill directory is local-only: it lives in a working copy but
  # is not part of this repo, so it is not ours to validate.
  if git check-ignore -q "$dir/" 2>/dev/null; then
    continue
  fi

  count=$((count + 1))

  # Before an agent reads a SKILL.md, the skill loader replaces $0, $1, ... with the
  # words typed after the slash command, or with nothing when there are none, so a
  # shell positional parameter written as "$1" reaches the agent as "". The loader
  # leaves the braced form ${1} alone.
  while IFS=: read -r line token; do
    err "$skill_md:$line uses $token, which the skill loader replaces with the invocation's words; write \${${token#\$}} instead"
  done < <(grep -noE '\$[0-9]+' "$skill_md" || true)
done < <(find skills -name SKILL.md -not -path '*/node_modules/*' | sort)

[ "$count" -gt 0 ] || err "no skills found under skills/"

if [ -d docs ]; then
  while IFS= read -r line; do
    doc="${line%%:*}"
    target="$(printf '%s\n' "${line#*:}" | sed -E 's/^\]\(\.\///; s/\)$//')"
    # A relative link resolves against the directory of the file that carries
    # it, not against docs/ — otherwise every cross-link inside docs/adr/ is
    # reported missing.
    [ -f "$(dirname "$doc")/$target" ] || err "$doc links to missing $(dirname "$doc")/$target"
  done < <(grep -roE '\]\(\./[a-z0-9.-]+\.md\)' docs | sort -u)
fi

chain_hook=".github/hooks/git-loopy-chain.json"
if [ -e "$chain_hook" ]; then
  if ! python3 scripts/validate-chain-hook.py "$chain_hook"; then
    err "$chain_hook is not a valid git-loopy chain hook"
  fi
fi

if [ "$fail" -eq 0 ]; then
  echo "ok: $count skill(s) valid"
fi

python3 scripts/sync-shared-skill-resources.py --check || fail=1
python3 skills/model-scorecard/scripts/sync_skill_headers.py --skills-repo "$REPO" --check || fail=1
python3 scripts/test-lint-skills.py || fail=1
scripts/test-chain.sh || fail=1
python3 scripts/test-chain-entry.py || fail=1
bash scripts/test-sweep.sh || fail=1
python3 scripts/test-target-holders.py || fail=1
bash scripts/test-link-skills.sh || fail=1
bash scripts/test-chain-hook.sh || fail=1
bash scripts/test-hook-log.sh || fail=1
bash scripts/test-review-clean-record.sh || fail=1
bash scripts/test-handoff.sh || fail=1
python3 scripts/test-skill-runtime.py || fail=1
python3 scripts/test-plan-handoff.py || fail=1
python3 scripts/test-planning-guidance.py || fail=1
python3 scripts/test-execution-contracts.py || fail=1
python3 scripts/test-sync-branch.py || fail=1
python3 scripts/test-model-decisions.py || fail=1
python3 scripts/test-model-family.py || fail=1
python3 scripts/test-model-scorecard.py || fail=1
python3 scripts/sync-model-inventory.py --check || fail=1
python3 scripts/test-model-roster.py || fail=1
python3 scripts/test-model-routing.py || fail=1
python3 scripts/test-model-routing-apply.py || fail=1
python3 scripts/validate-profile-roles.py || fail=1
python3 scripts/test-profile-roles.py || fail=1
python3 scripts/test-worktree-sessions.py || fail=1
python3 scripts/test-upstream-sync.py || fail=1
python3 scripts/test-load-guidance.py || fail=1
python3 scripts/test-implement-spec.py || fail=1
python3 scripts/test-skill-sync.py || fail=1
python3 scripts/test-pr-guidance.py || fail=1
python3 scripts/test-chief-of-staff.py || fail=1
python3 scripts/test-retro.py || fail=1
python3 scripts/test-standalone-installer.py || fail=1
python3 scripts/test-interview-skills.py || fail=1
python3 scripts/test-delivery-skills.py || fail=1
python3 scripts/test-planning-skills.py || fail=1
python3 scripts/test-tool-skills.py || fail=1
exit "$fail"
