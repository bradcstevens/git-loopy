#!/usr/bin/env bash
set -euo pipefail

# Consolidated Skill authoring gate: runs YAML/frontmatter/link linting,
# positional-parameter and docs relative-link checks, chain hook validation,
# shared-resource/header/inventory/README drift checks, all offline script/hook
# suites, and sequential standalone installation + isolated behavioral suites
# across all 49 selectable public Skills and all 101 declared modes.
#
# Missing authoring tools or inputs fail closed (never skipped).

SCRIPT_DIR="${BASH_SOURCE[0]%/*}"
if [ "$SCRIPT_DIR" = "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="."
fi
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO"

missing_tools=()
for tool in git ruby node npm npx python3 jq; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    missing_tools+=("$tool")
  fi
done
if ((${#missing_tools[@]} > 0)); then
  echo "error [tool/dependency]: missing required authoring tool(s): ${missing_tools[*]}" >&2
  exit 2
fi

export MODEL_ROSTER_REAL_SOURCE="${MODEL_ROSTER_REAL_SOURCE:-$REPO}"
export MODEL_ROUTING_RUNTIME_SOURCE="${MODEL_ROUTING_RUNTIME_SOURCE:-$REPO}"
if [ -z "${MODEL_ROUTING_RUNTIME_PYTHON:-}" ] && [ -x "$REPO/git-loopy/python/.venv/bin/python" ]; then
  export MODEL_ROUTING_RUNTIME_PYTHON="$REPO/git-loopy/python/.venv/bin/python"
fi
if [ -z "${MODEL_ROUTING_COPILOT:-}" ] && command -v copilot >/dev/null 2>&1; then
  export MODEL_ROUTING_COPILOT="$(command -v copilot)"
fi

if [ ! -d "$MODEL_ROSTER_REAL_SOURCE/git-loopy/python/git_loopy" ]; then
  echo "error [tool/dependency]: MODEL_ROSTER_REAL_SOURCE ($MODEL_ROSTER_REAL_SOURCE) does not name a prepared git-loopy source checkout." >&2
  exit 2
fi
if [ ! -d "$MODEL_ROUTING_RUNTIME_SOURCE/git-loopy/python/git_loopy" ]; then
  echo "error [tool/dependency]: MODEL_ROUTING_RUNTIME_SOURCE ($MODEL_ROUTING_RUNTIME_SOURCE) does not name a prepared git-loopy source checkout." >&2
  exit 2
fi
if [ -z "${MODEL_ROUTING_RUNTIME_PYTHON:-}" ] || [ ! -x "$MODEL_ROUTING_RUNTIME_PYTHON" ]; then
  echo "error [tool/dependency]: missing prepared runtime Python (set MODEL_ROUTING_RUNTIME_PYTHON or prepare git-loopy/python/.venv/bin/python)." >&2
  exit 2
fi
if ! "$MODEL_ROUTING_RUNTIME_PYTHON" -I -B -c "import copilot, git_loopy" >/dev/null 2>&1; then
  echo "error [tool/dependency]: MODEL_ROUTING_RUNTIME_PYTHON ($MODEL_ROUTING_RUNTIME_PYTHON) cannot import both git_loopy and copilot." >&2
  exit 2
fi
if [ -z "${MODEL_ROUTING_COPILOT:-}" ] || [ ! -x "$MODEL_ROUTING_COPILOT" ]; then
  echo "error [tool/dependency]: missing prepared Copilot CLI reader (install copilot on PATH or set MODEL_ROUTING_COPILOT)." >&2
  exit 2
fi

scratch_base="${XDG_CACHE_HOME:-}"
if [ -z "$scratch_base" ]; then
  if [ -d "$HOME/Library/Caches" ]; then
    scratch_base="$HOME/Library/Caches"
  else
    scratch_base="$HOME/.cache"
  fi
fi
mkdir -p "$scratch_base/git-loopy-validate-skills"
coverage_dir="$(python3 -c 'import os, sys, uuid; p = os.path.join(sys.argv[1], f"run-{os.getpid()}-{uuid.uuid4().hex[:8]}"); os.makedirs(p); print(os.path.realpath(p))' "$scratch_base/git-loopy-validate-skills")"
cleanup() {
  rm -rf "$coverage_dir"
}
trap cleanup EXIT

mkdir -p "$coverage_dir/reader-home/.copilot" "$coverage_dir/reader-cwd"
git -C "$coverage_dir/reader-cwd" init -q
printf '%s\n' '{"subagents":{"agents":{}}}' > "$coverage_dir/reader-home/.copilot/settings.json"
if ! HOME="$coverage_dir/reader-home" \
     COPILOT_HOME="$coverage_dir/reader-home/.copilot" \
     COPILOT_AUTO_UPDATE=false \
     COPILOT_DISABLE_TELEMETRY=1 \
     DO_NOT_TRACK=1 \
     DISABLE_TELEMETRY=1 \
     "$MODEL_ROUTING_COPILOT" --log-level none --log-dir "$coverage_dir/reader-logs" --disable-client-telemetry config subagents.agents >/dev/null 2>&1; then
  echo "error [tool/dependency]: MODEL_ROUTING_COPILOT ($MODEL_ROUTING_COPILOT) does not support offline 'config subagents.agents' with telemetry disabled." >&2
  exit 2
fi
if ! (
  cd "$coverage_dir/reader-cwd"
  HOME="$coverage_dir/reader-home" \
    COPILOT_HOME="$coverage_dir/reader-home/.copilot" \
    COPILOT_AUTO_UPDATE=false \
    COPILOT_DISABLE_TELEMETRY=1 \
    DO_NOT_TRACK=1 \
    DISABLE_TELEMETRY=1 \
    "$MODEL_ROUTING_COPILOT" --disable-client-telemetry skill list --json >/dev/null 2>&1
); then
  echo "error [tool/dependency]: MODEL_ROUTING_COPILOT ($MODEL_ROUTING_COPILOT) does not support offline 'skill list --json' with telemetry disabled." >&2
  exit 2
fi

export COPILOT_AUTO_UPDATE=false
export COPILOT_DISABLE_TELEMETRY=1
export STANDALONE_COVERAGE_LEDGER="$coverage_dir/standalone-coverage.jsonl"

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

if [ ! -d docs/skills ]; then
  err "missing required Skill documentation directory: docs/skills/"
fi

while IFS= read -r line; do
  doc="${line%%:*}"
  target="$(printf '%s\n' "${line#*:}" | sed -E 's/^\]\(//; s/(#[^)]*)?\)$//')"
  # A relative link resolves against the directory of the file that carries
  # it, not against docs/ — otherwise cross-links inside docs/adr/ or
  # docs/skills/ are reported against the wrong root.
  resolved="$(dirname "$doc")/$target"
  [ -e "$resolved" ] || err "$doc links to missing $resolved"
done < <(grep -roE '\]\(\.\.?/[A-Za-z0-9_./-]+(#[-A-Za-z0-9_]+)?\)' docs | grep -v '^docs/research/' | sort -u)

chain_hook=".github/hooks/git-loopy-chain.json"
if [ ! -f "$chain_hook" ]; then
  err "missing required chain hook configuration: $chain_hook"
elif ! python3 scripts/validate-chain-hook.py "$chain_hook"; then
  err "$chain_hook is not a valid git-loopy chain hook"
fi

if [ "$fail" -eq 0 ]; then
  echo "ok: $count skill(s) valid"
fi

run_check() {
  local label="$1"
  shift
  if ! "$@"; then
    echo "error: failed check: $label" >&2
    fail=1
  fi
}

run_check "sync-shared-skill-resources" python3 scripts/sync-shared-skill-resources.py --check
run_check "sync_skill_headers" python3 skills/model-scorecard/scripts/sync_skill_headers.py --skills-repo "$REPO" --check
run_check "sync-model-inventory" python3 scripts/sync-model-inventory.py --check
run_check "build-readme" node scripts/build-readme.mjs --check
run_check "validate-profile-roles" python3 scripts/validate-profile-roles.py
run_check "test-lint-skills" python3 scripts/test-lint-skills.py
run_check "test-chain" scripts/test-chain.sh
run_check "test-chain-entry" python3 scripts/test-chain-entry.py
run_check "test-sweep" bash scripts/test-sweep.sh
run_check "test-target-holders" python3 scripts/test-target-holders.py
run_check "test-link-skills" bash scripts/test-link-skills.sh
run_check "test-chain-hook" bash scripts/test-chain-hook.sh
run_check "test-hook-log" bash scripts/test-hook-log.sh
run_check "test-review-clean-record" bash scripts/test-review-clean-record.sh
run_check "test-handoff" bash scripts/test-handoff.sh
run_check "test-skill-runtime" python3 scripts/test-skill-runtime.py
run_check "test-plan-handoff" python3 scripts/test-plan-handoff.py
run_check "test-planning-guidance" python3 scripts/test-planning-guidance.py
run_check "test-execution-contracts" python3 scripts/test-execution-contracts.py
run_check "test-sync-branch" python3 scripts/test-sync-branch.py
run_check "test-model-acceptance" python3 -B scripts/test-model-acceptance.py
run_check "test-profile-roles" python3 scripts/test-profile-roles.py
run_check "test-worktree-sessions" python3 scripts/test-worktree-sessions.py
run_check "test-upstream-sync" python3 scripts/test-upstream-sync.py
run_check "test-load-guidance" python3 scripts/test-load-guidance.py
run_check "test-implement-spec" python3 scripts/test-implement-spec.py
run_check "test-skill-sync" python3 scripts/test-skill-sync.py
run_check "test-pr-guidance" python3 scripts/test-pr-guidance.py
run_check "test-chief-of-staff" python3 scripts/test-chief-of-staff.py
run_check "test-retro" python3 scripts/test-retro.py
run_check "test-standalone-installer" python3 scripts/test-standalone-installer.py
run_check "test-interview-skills" python3 scripts/test-interview-skills.py
run_check "test-delivery-skills" python3 scripts/test-delivery-skills.py
run_check "test-planning-skills" python3 scripts/test-planning-skills.py
run_check "test-tool-skills" python3 scripts/test-tool-skills.py

if ! python3 - "$REPO" "$STANDALONE_COVERAGE_LEDGER" <<'PY'
from pathlib import Path
import sys

repo = Path(sys.argv[1]).resolve()
ledger = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(repo / "scripts"))
import standalone_installer_harness as harness_mod

summary = harness_mod.verify_complete_public_coverage(repo, ledger)
print(
    f"ok: standalone public Skill coverage complete "
    f"({summary['selectable_skills']} selectable Skills, {summary['exercised_modes']} modes)"
)
PY
then
  fail=1
fi

exit "$fail"
