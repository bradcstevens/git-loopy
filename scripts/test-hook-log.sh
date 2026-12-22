#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd -P)"
RESOLVER="$REPO/.github/hooks/git-loopy-chain.sh"
scratch_base="${XDG_CACHE_HOME:-$HOME/Library/Caches}/git-loopy-hook-log-tests"
if [ ! -d "$HOME/Library/Caches" ] && [ -z "${XDG_CACHE_HOME:-}" ]; then
  scratch_base="$HOME/.cache/git-loopy-hook-log-tests"
fi
mkdir -p "$scratch_base"
tmp_dir="$(python3 -c 'import os, sys, uuid; p = os.path.join(sys.argv[1], f"run-{os.getpid()}-{uuid.uuid4().hex[:8]}"); os.makedirs(p); print(os.path.realpath(p))' "$scratch_base")"
fail=0

cleanup() {
  rm -rf "$tmp_dir"
}
trap cleanup EXIT

err() {
  echo "error: $1" >&2
  fail=1
}

init_repo() {
  git -C "$1" init --quiet
  git -C "$1" config user.name test
  git -C "$1" config user.email test@example.com
  git -C "$1" commit --quiet --allow-empty -m initial
}

home="$tmp_dir/home"
mkdir -p "$home/skills/setup-git-loopy-skills/scripts"
cat > "$home/skills/setup-git-loopy-skills/scripts/chain.sh" <<'CHAIN'
#!/usr/bin/env bash
set -euo pipefail

[ "$1" = "complete" ] || exit 64
payload="$(cat)"
case "$payload" in
  *error-agent*)
    echo "chain failure" >&2
    exit 23
    ;;
  *unmatched-agent*)
    printf '%s\n' '{"continue":false,"reason":"unmatched-payload","agent_id":"unmatched-agent"}'
    ;;
  *matched-agent*)
    printf '%s\n' '{"continue":true,"outcome":"published","target":"issue-matched"}'
    ;;
esac
CHAIN
chmod +x "$home/skills/setup-git-loopy-skills/scripts/chain.sh"

payload() {
  python3 - "$1" <<'PY'
import json
import sys

agent_id = sys.argv[1]
print(json.dumps({
    "sessionId": f"session-{agent_id}",
    "timestamp": 1787357460000,
    "cwd": "/ignored-by-fake-chain",
    "transcriptPath": "/ignored-by-fake-chain/transcript.jsonl",
    "agentId": agent_id,
    "agentType": "implement-agent",
    "agentName": "implement-agent",
    "agentDisplayName": "Implement agent",
    "response": "Completed the route.",
    "stopReason": "end_turn",
}))
PY
}

run_hook() {
  local repo="$1" agent_id="$2"

  set +e
  hook_output="$(
    cd "$repo"
    COPILOT_HOME="$home" "$RESOLVER" --event subagentStop complete \
      <<< "$(payload "$agent_id")" 2>"$tmp_dir/hook.stderr"
  )"
  hook_status=$?
  set -e
}

repo="$tmp_dir/repo"
mkdir "$repo"
init_repo "$repo"

run_hook "$repo" matched-agent
if [ "$hook_status" -ne 0 ]; then
  err "matched hook exited $hook_status"
fi
if [ "$hook_output" != '{"continue":true,"outcome":"published","target":"issue-matched"}' ]; then
  err "matched hook changed the chain decision"
fi

run_hook "$repo" unmatched-agent
if [ "$hook_status" -ne 0 ]; then
  err "unmatched hook exited $hook_status"
fi
if [ "$hook_output" != '{"continue":false,"reason":"unmatched-payload","agent_id":"unmatched-agent"}' ]; then
  err "unmatched hook changed the chain decision"
fi

run_hook "$repo" error-agent
if [ "$hook_status" -ne 23 ]; then
  err "error hook did not preserve the chain exit status"
fi
if [ -n "$hook_output" ]; then
  err "error hook changed the chain output"
fi

log="$repo/.git-loopy/hook-invocations.jsonl"
if [ ! -f "$log" ]; then
  err "hook invocations did not create a log beside the ledger"
elif ! python3 - "$log" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as log_file:
    rows = [json.loads(line) for line in log_file]

assert [row["event"] for row in rows] == ["subagentStop"] * 3, rows
assert rows[0]["run"]["agent_id"] == "matched-agent", rows
assert rows[0]["decision"] == {
    "continue": True,
    "outcome": "published",
    "target": "issue-matched",
}, rows
assert rows[1]["run"]["agent_id"] == "unmatched-agent", rows
assert rows[1]["decision"] == {
    "continue": False,
    "reason": "unmatched-payload",
    "agent_id": "unmatched-agent",
}, rows
assert rows[2]["run"]["agent_id"] == "error-agent", rows
assert rows[2]["decision"] == {"decision": "error", "exit_status": 23}, rows
PY
then
  err "hook log did not record matched, unmatched, and error decisions"
fi

if ! git -C "$REPO" check-ignore -q .git-loopy/hook-invocations.jsonl; then
  err "hook log is not ignored by git"
fi

blocked_repo="$tmp_dir/blocked-repo"
mkdir "$blocked_repo"
init_repo "$blocked_repo"
touch "$blocked_repo/.git-loopy"

run_hook "$blocked_repo" matched-agent
if [ "$hook_status" -ne 0 ]; then
  err "unwritable log changed the hook exit status"
fi
if [ "$hook_output" != '{"continue":true,"outcome":"published","target":"issue-matched"}' ]; then
  err "unwritable log changed the hook decision"
fi

exit "$fail"
