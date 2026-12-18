#!/usr/bin/env bash
set -euo pipefail

# Validates that every skill in this repo is installable by `npx skills add`:
#   - lives at skills/<name>/SKILL.md
#   - has YAML frontmatter with a name and a description
#   - has a frontmatter name matching its directory name
#   - names its GitHub Copilot model, effort and context in that frontmatter
#   - writes no unbraced positional parameter ($1), which the skill loader rewrites
# Also checks docs links and alignment of scorecard roles with profiles/.

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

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

  if [ "$(head -1 "$skill_md")" != "---" ]; then
    err "$skill_md does not start with YAML frontmatter"
    continue
  fi

  frontmatter="$(awk 'NR==1 && $0=="---" {next} /^---$/ {exit} {print}' "$skill_md")"
  name="$(printf '%s\n' "$frontmatter" | sed -n 's/^name:[[:space:]]*//p' | head -1)"
  description="$(printf '%s\n' "$frontmatter" | sed -n 's/^description:[[:space:]]*//p' | head -1)"

  [ -n "$name" ] || err "$skill_md frontmatter is missing 'name'"
  [ -n "$description" ] || err "$skill_md frontmatter is missing 'description'"

  # Nested skills are addressed by their own directory name, so the check applies
  # at every level, not just to top-level skills.
  expected="$(basename "$dir")"
  if [ -n "$name" ] && [ "$name" != "$expected" ]; then
    err "$skill_md frontmatter name '$name' does not match directory '$expected'"
  fi

  # Every skill names the GitHub Copilot model, reasoning effort and context size
  # to run it with. /model-scorecard and /model-routing share the projection.
  model="$(printf '%s\n' "$frontmatter" | sed -n 's/^model:[[:space:]]*//p' | head -1)"
  effort="$(printf '%s\n' "$frontmatter" | sed -n 's/^effort:[[:space:]]*//p' | head -1)"
  context="$(printf '%s\n' "$frontmatter" | sed -n 's/^context:[[:space:]]*//p' | head -1)"
  [[ "$model" =~ ^[a-z0-9][a-z0-9.-]*$ ]] ||
    err "$skill_md frontmatter 'model' must be a GitHub Copilot model id, not '$model'"
  [[ "$effort" =~ ^(null|none|minimal|low|medium|high|xhigh|max)$ ]] ||
    err "$skill_md frontmatter 'effort' must be an advertised effort or null for no control, not '$effort'"
  [[ "$context" =~ ^[0-9]+[KM]$ || ( "$model" == auto && -z "$context" ) ]] ||
    err "$skill_md frontmatter 'context' must be a context size such as 200K or 1M, not '$context'"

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

python3 skills/model-scorecard/scripts/sync_skill_headers.py --skills-repo "$REPO" --check || fail=1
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
exit "$fail"
