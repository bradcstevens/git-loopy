#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd -P)"
VALIDATOR="$REPO/scripts/validate-chain-hook.py"
scratch_base="${XDG_CACHE_HOME:-$HOME/Library/Caches}/git-loopy-chain-hook-tests"
if [ ! -d "$HOME/Library/Caches" ] && [ -z "${XDG_CACHE_HOME:-}" ]; then
  scratch_base="$HOME/.cache/git-loopy-chain-hook-tests"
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

hook="$tmp_dir/git-loopy-chain.json"
agent_stop_helper="$REPO/.github/hooks/git-loopy-agent-stop.py"
setup_agent_stop_helper="$REPO/skills/setup-git-loopy-skills/git-loopy-agent-stop.py"

if ! grep -Fq 'setup-git-loopy-skills' "$agent_stop_helper"; then
  err "this repository hook does not use the setup helper as its canonical implementation"
fi
# The helper ships twice — bundled with the skill and installed in the repo — so
# the copies can only stay in step if the installed one holds no implementation
# of its own. A pasted-in decision would drift the moment the bundle changes.
for owned_by_the_bundle in no-unrouted-completion route-abandoned stop_hook_active; do
  if grep -Fq "$owned_by_the_bundle" "$agent_stop_helper"; then
    err "this repository hook carries its own copy of the agentStop decision logic"
  fi
done
if [ ! -f "$setup_agent_stop_helper" ]; then
  err "the bundled agentStop helper the repository hook defers to is missing"
fi

python3 - "$REPO/.github/hooks/git-loopy-chain.json" "$hook" <<'PY'
import json
import sys

source_path, hook_path = sys.argv[1:]
with open(source_path, encoding="utf-8") as source:
    hook = json.load(source)
with open(hook_path, "w", encoding="utf-8") as destination:
    json.dump(hook, destination)
PY

if ! python3 "$VALIDATOR" "$hook"; then
  err "validator rejected the generated chain hooks"
fi

python3 - "$hook" <<'PY'
import json
import sys

hook_path = sys.argv[1]
with open(hook_path, encoding="utf-8") as hook_file:
    hook = json.load(hook_file)
del hook["hooks"]["agentStop"]
with open(hook_path, "w", encoding="utf-8") as hook_file:
    json.dump(hook, hook_file)
PY

if python3 "$VALIDATOR" "$hook" >/dev/null 2>&1; then
  err "validator accepted a hook without agentStop"
fi

python3 - "$REPO/.github/hooks/git-loopy-chain.json" "$hook" <<'PY'
import json
import sys

source_path, hook_path = sys.argv[1:]
with open(source_path, encoding="utf-8") as source:
    hook = json.load(source)
hook["hooks"]["agentStop"][0]["bash"] = (
    "/tmp/git-loopy-chain.sh reenter"
)
with open(hook_path, "w", encoding="utf-8") as destination:
    json.dump(hook, destination)
PY

if python3 "$VALIDATOR" "$hook" >/dev/null 2>&1; then
  err "validator accepted a machine-specific agentStop resolver"
fi

fixture_repo="$tmp_dir/reentry-repository"
git -C "$tmp_dir" init --quiet "$fixture_repo"
git -C "$fixture_repo" -c user.name=test -c user.email=test@example.com \
  commit --quiet --allow-empty -m initial
fixture_ledger="$fixture_repo/.git-loopy/subagents.jsonl"
fixture_hook_log="$fixture_repo/.git-loopy/hook-invocations.jsonl"
resolver_payloads="$tmp_dir/resolver-payloads.jsonl"
mkdir -p "$(dirname "$fixture_ledger")"
fixture_worktree="$tmp_dir/reentry-linked-worktree"
git -C "$fixture_repo" worktree add --quiet -b agent-stop-fixture "$fixture_worktree"

write_fixture_ledger() {
  python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    ledger.write(json.dumps({
        "target": "issue-26",
        "finish_time": "2026-08-22T00:00:00Z",
        "outcome": "published",
    }) + "\n")
PY
}

agent_stop_payload() {
  local stop_hook_active="$1" timestamp="${2-2026-08-22T00:01:00Z}"
  local session_id="${3-session-parent}"
  local fields='"cwd":"'"$fixture_worktree"'","stop_hook_active":'"$stop_hook_active"

  # An empty timestamp or session id stands for a payload carrying no such
  # field at all. ADR-0005 keeps a field optional until something reads it, so
  # the helper has to cope with either being absent.
  [ -z "$timestamp" ] || fields="$fields"',"timestamp":"'"$timestamp"'"'
  [ -z "$session_id" ] || fields="$fields"',"sessionId":"'"$session_id"'"'
  printf '{%s}' "$fields"
}

reenter() (
  payload="$(agent_stop_payload "$@")"
  printf '%s\n' "$payload" >> "$resolver_payloads"
  # The logger resolves the repository from the process cwd, not the payload.
  cd "$fixture_repo"
  COPILOT_HOME="$tmp_dir/missing-copilot-home" \
    "$REPO/.github/hooks/git-loopy-chain.sh" reenter \
    <<< "$payload"
)

block_decision='{"decision":"block","reason":"A run completed. Read its evidence and report the outcome without starting another run.","targets":["issue-26"]}'

block_decision_for() {
  printf '{"decision":"block","reason":"A run completed. Read its evidence and report the outcome without starting another run.","targets":["%s"]}' "$1"
}

confirmed_decision_for() {
  printf '{"decision":"allow","reason":"stop-hook-active","confirmed":"%s"}' "$1"
}

assert_decision() {
  local label="$1" actual="$2" expected="$3"

  [ "$actual" = "$expected" ] || err "$label: expected $expected, got $actual"
}

# Reads one field off the row carrying a given target, so a multi-row ledger can
# be asserted without hand-rolling a reader per assertion.
ledger_field() {
  python3 - "$fixture_ledger" "$1" "$2" <<'PY'
import json
import sys

ledger_path, target, field = sys.argv[1:]
with open(ledger_path, encoding="utf-8") as ledger:
    rows = [json.loads(line) for line in ledger if line.strip()]

row = next((row for row in rows if row.get("target") == target), None)
print(json.dumps(row.get(field) if row is not None else None, separators=(",", ":")))
PY
}

assert_ledger_intact() {
  local label="$1"

  if [ -e "$fixture_ledger.lock" ]; then
    err "$label left the ledger lock behind"
  fi
  # A surviving replacement file is a half-finished write, and a half-written
  # ledger reads as a ledger with no completed run — the silence this hook
  # exists to prevent.
  if compgen -G "$(dirname "$fixture_ledger")/.subagents.*" > /dev/null; then
    err "$label left a partial ledger write behind"
  fi
}

# Blocking is a route *request*, not a route. The reason reaches the parent as a
# dismissible queued prompt, so emitting it is no evidence that the parent saw it.
write_fixture_ledger
assert_decision "an unrouted completion" "$(reenter false 2026-08-22T00:01:00Z)" "$block_decision"
assert_ledger_intact "the first block"

if ! python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as ledger:
    row = json.loads(ledger.readline())

assert not row.get("routed"), row
assert "routed_at" not in row, row
assert row["route_requested_at"] == "2026-08-22T00:01:00Z", row
assert row["route_attempts"] == 1, row
PY
then
  err "agentStop recorded a completed route instead of a route request"
fi

# The queued prompt was dismissed, so no forced turn ever ran: the request is
# still owed and the next agentStop has to ask again.
assert_decision "an unconfirmed request" "$(reenter false 2026-08-22T00:02:00Z)" "$block_decision"

if ! python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as ledger:
    row = json.loads(ledger.readline())

assert not row.get("routed"), row
assert row["route_requested_at"] == "2026-08-22T00:01:00Z", row
assert row["route_attempts"] == 2, row
PY
then
  err "agentStop did not count the unconfirmed request against the same row"
fi

# stop_hook_active is the runtime's evidence that the parent took the turn the
# block forced, which is the only thing that promotes a request to a route.
assert_decision "a confirmed request" "$(reenter true 2026-08-22T00:03:00Z)" \
  '{"decision":"allow","reason":"stop-hook-active","confirmed":"issue-26"}'
assert_ledger_intact "the confirmation"

if ! python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as ledger:
    row = json.loads(ledger.readline())

assert row["routed"] is True, row
assert row["routed_at"] == "2026-08-22T00:03:00Z", row
PY
then
  err "agentStop did not mark the confirmed request routed"
fi

assert_decision "a routed completion" "$(reenter false 2026-08-22T00:04:00Z)" \
  '{"decision":"allow","reason":"no-unrouted-completion"}'

# The attempt count is the request; the request time is only provenance. A
# payload carrying no `timestamp` — which nothing required before confirmation
# existed, per ADR-0005 — must still leave a request the forced turn can
# confirm, or a hop that actually landed is re-blocked and then abandoned under
# a target that was in fact routed.
write_fixture_ledger
assert_decision "an untimestamped request" "$(reenter false "")" "$block_decision"

if ! python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as ledger:
    row = json.loads(ledger.readline())

assert row["route_attempts"] == 1, row
assert "route_requested_at" not in row, row
PY
then
  err "agentStop recorded a route request time it can never confirm"
fi

assert_decision "an untimestamped confirmation" "$(reenter true "")" \
  '{"decision":"allow","reason":"stop-hook-active","confirmed":"issue-26"}'
assert_decision "a completion routed without a timestamp" "$(reenter false)" \
  '{"decision":"allow","reason":"no-unrouted-completion"}'

# A fan-out can finish several rows between parent turns. One block should
# request the whole batch, and the following forced turn should confirm it all.
python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    for target in ("issue-26", "issue-27"):
        ledger.write(json.dumps({
            "target": target,
            "finish_time": "2026-08-22T01:00:00Z",
            "outcome": "published",
        }) + "\n")
PY

assert_decision "a batch request" "$(reenter false 2026-08-22T01:01:00Z "")" \
  '{"decision":"block","reason":"2 completed runs need reporting. Read their evidence and report the outcomes without starting another run.","targets":["issue-26","issue-27"]}'
assert_decision "the batch confirmation" "$(reenter true 2026-08-22T01:02:00Z "")" \
  '{"decision":"allow","reason":"stop-hook-active","confirmed":["issue-26","issue-27"]}'
assert_decision "the first confirmed row" "$(ledger_field issue-26 routed)" "true"
assert_decision "the second confirmed row" "$(ledger_field issue-27 routed)" "true"

# An anonymous request remains confirmable when the runtime later supplies a
# session id; the optional correlation field must not strand a landed route.
write_fixture_ledger
assert_decision "an anonymous request" "$(reenter false 2026-08-22T01:02:00Z "")" "$block_decision"
assert_decision "an identified confirmation of an anonymous request" \
  "$(reenter true 2026-08-22T01:03:00Z session-parent)" \
  '{"decision":"allow","reason":"stop-hook-active","confirmed":"issue-26"}'

# ADR-0004: the runtime permits 8 consecutive blocks and then exits without
# saying why, so the chain's own cap has to trip first and name what it dropped.
write_fixture_ledger
blocks=0
for attempt in 1 2 3 4 5 6 7 8; do
  attempt_decision="$(reenter false "2026-08-22T00:0$attempt:00Z")"
  if [ "$attempt_decision" = "$block_decision" ]; then
    blocks=$((blocks + 1))
    continue
  fi
  assert_decision "a request past the cap" "$attempt_decision" \
    '{"decision":"allow","reason":"route-abandoned","target":"issue-26"}'
  break
done
if [ "$blocks" -eq 0 ]; then
  err "agentStop never blocked for an unconfirmed route request"
fi
if [ "$blocks" -ge 8 ]; then
  err "agentStop re-blocked to the runtime ceiling instead of tripping its own cap"
fi
assert_ledger_intact "the abandoned route"

if ! python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as ledger:
    row = json.loads(ledger.readline())

assert row["route_abandoned"] is True, row
assert not row.get("routed"), row
PY
then
  err "agentStop did not record the abandoned target on its ledger row"
fi

assert_decision "an abandoned route" "$(reenter false 2026-08-22T00:09:00Z)" \
  '{"decision":"allow","reason":"no-unrouted-completion"}'

# A capped row must be reported before another pending row can request a route;
# otherwise the normal block decision would hide the abandoned target.
python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    for target, attempts in (("issue-capped", 3), ("issue-pending", 0)):
        ledger.write(json.dumps({
            "target": target,
            "finish_time": "2026-08-22T00:00:00Z",
            "outcome": "published",
            "route_attempts": attempts,
        }) + "\n")
PY
assert_decision "a mixed cap trip" "$(reenter false 2026-08-22T00:10:00Z)" \
  '{"decision":"block","reason":"Route abandoned for issue-capped. A run completed. Read its evidence and report the outcome without starting another run.","targets":["issue-pending"]}'
assert_decision "the pending row after a cap trip" "$(reenter false 2026-08-22T00:11:00Z)" \
  '{"decision":"block","reason":"A run completed. Read its evidence and report the outcome without starting another run.","targets":["issue-pending"]}'

# Invalid targets must not be treated as routable batch members.
python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    for target in (123, {"issue": 26}, "issue-valid"):
        ledger.write(json.dumps({
            "target": target,
            "finish_time": "2026-08-22T00:00:00Z",
            "outcome": "published",
        }) + "\n")
PY
assert_decision "a batch with invalid targets" "$(reenter false 2026-08-22T00:12:00Z)" \
  '{"decision":"block","reason":"A run completed. Read its evidence and report the outcome without starting another run.","targets":["issue-valid"]}'
python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    ledger.write(json.dumps({
        "target": {"issue": 26},
        "finish_time": "2026-08-22T00:00:00Z",
        "outcome": "published",
    }) + "\n")
PY
assert_decision "an invalid target alone" "$(reenter false 2026-08-22T00:13:00Z)" \
  '{"decision":"allow","reason":"invalid-completed-row"}'

python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    ledger.write(json.dumps({
        "target": "issue-reclaimed",
        "finish_time": "2026-08-22T00:00:00Z",
        "outcome": "reclaimed",
    }) + "\n")
PY
assert_decision "a reclaimed reservation" "$(reenter false 2026-08-22T00:14:00Z)" \
  '{"decision":"allow","reason":"no-unrouted-completion"}'

python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    ledger.write(json.dumps({
        "target": "issue-open",
        "finish_time": "",
        "outcome": "",
    }) + "\n")
PY
assert_decision "a ledger with no completed run" "$(reenter false)" \
  '{"decision":"allow","reason":"no-unrouted-completion"}'

# Recovery closes an orphaned reservation to release capacity, but no agent completed
# that row. It must not force a spurious reporting turn or mark it as routed.
python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    ledger.write(json.dumps({
        "target": "issue-reclaimed",
        "finish_time": "2026-08-22T00:00:00Z",
        "outcome": "reclaimed",
    }) + "\n")
PY
reclaimed_output="$(reenter false)"
if [ "$reclaimed_output" != '{"decision":"allow","reason":"no-unrouted-completion"}' ]; then
  err "agentStop treated a reclaimed reservation as a completed run"
fi
if ! python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as ledger:
    row = json.loads(ledger.readline())

assert "routed" not in row
PY
then
  err "agentStop routed a reclaimed reservation"
fi

write_fixture_ledger
mkdir "$fixture_ledger.lock"
printf '999999\tstale process\n' > "$fixture_ledger.lock/pid"
assert_decision "a stale ledger lock" "$(reenter false)" "$block_decision"
assert_ledger_intact "the reclaimed lock"

# A replacement left by an interrupted writer is safe to remove once the
# helper owns the ledger lock again.
write_fixture_ledger
printf 'orphaned replacement\n' > "$(dirname "$fixture_ledger")/.subagents.orphan"
assert_decision "an orphaned replacement" "$(reenter false)" "$block_decision"
assert_ledger_intact "the orphaned replacement cleanup"

# A lock held by a live process is not stale, and a hook that cannot take the
# lock must leave the ledger exactly as it found it.
write_fixture_ledger
cp "$fixture_ledger" "$fixture_ledger.before-busy"
mkdir "$fixture_ledger.lock"
printf '%s\t%s\n' "$$" "$(TZ=UTC ps -o lstart= -p $$ | xargs)" > "$fixture_ledger.lock/pid"
assert_decision "a held ledger lock" "$(reenter false)" \
  '{"decision":"allow","reason":"ledger-busy"}'
if ! cmp -s "$fixture_ledger.before-busy" "$fixture_ledger"; then
  err "agentStop wrote to a ledger it never locked"
fi
rm -rf "$fixture_ledger.lock"

write_fixture_ledger
assert_decision "a turn a block already forced" "$(reenter true)" \
  '{"decision":"allow","reason":"stop-hook-active"}'
assert_ledger_intact "the stop_hook_active turn"

if ! python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as ledger:
    row = json.loads(ledger.readline())

assert "routed" not in row, row
assert "route_requested_at" not in row, row
PY
then
  err "agentStop started a route while stop_hook_active was true"
fi

# ADR-0009: a completed run's route is owed to the session that launched it.
# A subagent's own agentStop names the subagent, and a parallel routing session
# shares the ledger; neither has a fill to run, so neither may be blocked for
# the run, spend its route attempts, or confirm its request.
python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    for target, owner in (("issue-mine", "session-parent"), ("issue-theirs", "session-other")):
        ledger.write(json.dumps({
            "target": target,
            "session_id": owner,
            "finish_time": "2026-08-22T02:00:00Z",
            "outcome": "published",
        }) + "\n")
PY
cp "$fixture_ledger" "$fixture_ledger.before-subagent"
assert_decision "a subagent stop" "$(reenter false 2026-08-22T02:01:00Z agent-child)" \
  '{"decision":"allow","reason":"owed-to-another-session"}'
if ! cmp -s "$fixture_ledger.before-subagent" "$fixture_ledger"; then
  err "a stop owning no completion wrote to the ledger"
fi
assert_decision "the owning session" "$(reenter false 2026-08-22T02:02:00Z session-parent)" \
  "$(block_decision_for issue-mine)"
assert_decision "another session's row left unrequested" \
  "$(ledger_field issue-theirs route_attempts)" "null"
assert_decision "the other session's own stop" \
  "$(reenter false 2026-08-22T02:03:00Z session-other)" "$(block_decision_for issue-theirs)"
assert_decision "the owning session's forced turn" \
  "$(reenter true 2026-08-22T02:04:00Z session-parent)" "$(confirmed_decision_for issue-mine)"
assert_decision "a row the owner's turn did not confirm" "$(ledger_field issue-theirs routed)" "null"
assert_ledger_intact "the session-scoped route"

# A request recorded before ownership scoping may name another session. That
# session's forced turn must not mark the owner's hop routed, or the owner is
# never woken for it.
python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    ledger.write(json.dumps({
        "target": "issue-mine",
        "session_id": "session-parent",
        "finish_time": "2026-08-22T03:00:00Z",
        "outcome": "published",
        "route_attempts": 1,
        "route_requested_by": ["session-other"],
    }) + "\n")
PY
assert_decision "a foreign forced turn" "$(reenter true 2026-08-22T03:01:00Z session-other)" \
  '{"decision":"allow","reason":"stop-hook-active"}'
assert_decision "a row a foreign turn did not confirm" "$(ledger_field issue-mine routed)" "null"
assert_decision "the owner's stop after a foreign request" \
  "$(reenter false 2026-08-22T03:02:00Z session-parent)" "$(block_decision_for issue-mine)"
assert_decision "the owner's forced turn after a foreign request" \
  "$(reenter true 2026-08-22T03:03:00Z session-parent)" "$(confirmed_decision_for issue-mine)"

# ADR-0005 keeps sessionId optional. A stop naming no session cannot be told
# apart from the owner, so it is still asked rather than stranding the hop.
python3 - "$fixture_ledger" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as ledger:
    ledger.write(json.dumps({
        "target": "issue-mine",
        "session_id": "session-parent",
        "finish_time": "2026-08-22T04:00:00Z",
        "outcome": "published",
    }) + "\n")
PY
assert_decision "an anonymous stop with an owned row" \
  "$(reenter false 2026-08-22T04:01:00Z "")" "$(block_decision_for issue-mine)"

if [ ! -f "$fixture_hook_log" ]; then
  err "resolver calls did not create the fixture repository's hook invocation log"
elif ! python3 - "$fixture_hook_log" "$resolver_payloads" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as log:
    rows = [json.loads(line) for line in log]
with open(sys.argv[2], encoding="utf-8") as payloads:
    expected = [json.loads(line) for line in payloads]

assert len(rows) == len(expected), (len(rows), len(expected))
for row, payload in zip(rows, expected):
    assert row["event"] == "reenter", row
    assert row["run"]["session_id"] == payload.get("sessionId"), (row, payload)
    assert row["run"]["timestamp"] == payload.get("timestamp"), (row, payload)
PY
then
  err "fixture hook invocation log did not record every resolver call in order"
fi

# Lookup order proof across subagentStop (complete) and agentStop (reenter) in a disposable
# combined checkout: personal helper first, combined checkout helper second, absent-helper
# stand-down third, and retired skills/next/scripts/chain.sh permitted only for legacy
# subagentStop completion — never reactivated for agentStop reenter.
lookup_checkout="$tmp_dir/combined-checkout"
mkdir -p \
  "$lookup_checkout/.github/hooks" \
  "$lookup_checkout/skills/setup-git-loopy-skills/scripts" \
  "$lookup_checkout/skills/next/scripts"
cp "$REPO/.github/hooks/git-loopy-chain.json" "$lookup_checkout/.github/hooks/"
cp "$REPO/.github/hooks/git-loopy-chain.sh" "$lookup_checkout/.github/hooks/"
cp "$REPO/.github/hooks/git-loopy-agent-stop.py" "$lookup_checkout/.github/hooks/"
cp "$REPO/.github/hooks/git-loopy-hook-log.sh" "$lookup_checkout/.github/hooks/"

lookup_repo="$tmp_dir/lookup-repo"
git -C "$tmp_dir" init --quiet "$lookup_repo"
git -C "$lookup_repo" -c user.name=test -c user.email=test@example.com \
  commit --quiet --allow-empty -m initial

personal_copilot="$tmp_dir/personal-copilot"
mkdir -p \
  "$personal_copilot/skills/setup-git-loopy-skills/scripts" \
  "$personal_copilot/skills/next/scripts"

cat > "$personal_copilot/skills/setup-git-loopy-skills/scripts/chain.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
cat >/dev/null
printf '{"decision":"allow","source":"personal","subcommand":"%s"}\n' "$1"
EOF
chmod +x "$personal_copilot/skills/setup-git-loopy-skills/scripts/chain.sh"

cat > "$lookup_checkout/skills/setup-git-loopy-skills/scripts/chain.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
cat >/dev/null
printf '{"decision":"allow","source":"checkout","subcommand":"%s"}\n' "$1"
EOF
chmod +x "$lookup_checkout/skills/setup-git-loopy-skills/scripts/chain.sh"

cat > "$personal_copilot/skills/next/scripts/chain.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
cat >/dev/null
if [ "$1" = "reenter" ]; then
  printf '{"decision":"block","reason":"Invoke /next (retired router)"}\n'
  exit 91
fi
printf '{"continue":false,"source":"legacy-next","subcommand":"%s"}\n' "$1"
EOF
chmod +x "$personal_copilot/skills/next/scripts/chain.sh"
cp "$personal_copilot/skills/next/scripts/chain.sh" "$lookup_checkout/skills/next/scripts/chain.sh"
chmod +x "$lookup_checkout/skills/next/scripts/chain.sh"

subagent_sample='{"sessionId":"session-lookup","timestamp":"2026-08-22T05:00:00Z","cwd":"'"$lookup_repo"'","agentId":"agent-1","agentType":"code-review-agent","stopReason":"end_turn"}'
agent_sample='{"sessionId":"session-lookup","timestamp":"2026-08-22T05:01:00Z","cwd":"'"$lookup_repo"'","stop_hook_active":false}'

run_lookup() {
  local subcmd="$1" sample="$2"
  (
    cd "$lookup_repo"
    COPILOT_HOME="$personal_copilot" \
      "$lookup_checkout/.github/hooks/git-loopy-chain.sh" "$subcmd" \
      <<< "$sample" 2>"$tmp_dir/lookup.stderr"
  )
}

# 1. Personal helper wins over combined checkout helper for both complete and reenter.
assert_decision "personal-first subagentStop" \
  "$(run_lookup complete "$subagent_sample")" \
  '{"decision":"allow","source":"personal","subcommand":"complete"}'
assert_decision "personal-first agentStop" \
  "$(run_lookup reenter "$agent_sample")" \
  '{"decision":"allow","source":"personal","subcommand":"reenter"}'

# 2. Removing personal helper falls back to combined checkout helper for both complete and reenter.
rm "$personal_copilot/skills/setup-git-loopy-skills/scripts/chain.sh"
assert_decision "checkout-second subagentStop" \
  "$(run_lookup complete "$subagent_sample")" \
  '{"decision":"allow","source":"checkout","subcommand":"complete"}'
assert_decision "checkout-second agentStop" \
  "$(run_lookup reenter "$agent_sample")" \
  '{"decision":"allow","source":"checkout","subcommand":"reenter"}'

# 3. With setup-git-loopy-skills helper absent in both places, retired skills/next helper
# may close legacy complete rows on subagentStop, but agentStop stands down with exit 0
# and never reactivates the retired router.
rm "$lookup_checkout/skills/setup-git-loopy-skills/scripts/chain.sh"
assert_decision "legacy-next complete fallback" \
  "$(run_lookup complete "$subagent_sample")" \
  '{"continue":false,"source":"legacy-next","subcommand":"complete"}'
assert_decision "absent setup helper agentStop never reactivates retired router" \
  "$(run_lookup reenter "$agent_sample")" \
  ""
grep -q "no chain.sh found" "$tmp_dir/lookup.stderr" ||
  err "agentStop with only retired next helper did not stand down cleanly"

# 4. With all helpers absent, subagentStop also stands down cleanly with exit 0 and logs stand-down.
rm "$personal_copilot/skills/next/scripts/chain.sh" "$lookup_checkout/skills/next/scripts/chain.sh"
assert_decision "all helpers absent subagentStop stand-down" \
  "$(run_lookup complete "$subagent_sample")" \
  ""
grep -q "no chain.sh found" "$tmp_dir/lookup.stderr" ||
  err "subagentStop with no helper did not report stand-down"

if ! python3 - "$lookup_repo/.git-loopy/hook-invocations.jsonl" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    rows = [json.loads(line) for line in handle if line.strip()]

assert len(rows) == 7, rows
assert rows[0]["decision"]["source"] == "personal" and rows[0]["event"] == "subagentStop", rows[0]
assert rows[1]["decision"]["source"] == "personal" and rows[1]["event"] == "reenter", rows[1]
assert rows[2]["decision"]["source"] == "checkout" and rows[2]["event"] == "subagentStop", rows[2]
assert rows[3]["decision"]["source"] == "checkout" and rows[3]["event"] == "reenter", rows[3]
assert rows[4]["decision"]["source"] == "legacy-next" and rows[4]["event"] == "subagentStop", rows[4]
assert rows[5]["decision"] == {"decision": "stand-down", "reason": "chain-not-found"} and rows[5]["event"] == "reenter", rows[5]
assert rows[6]["decision"] == {"decision": "stand-down", "reason": "chain-not-found"} and rows[6]["event"] == "subagentStop", rows[6]
PY
then
  err "lookup hook log did not record personal, checkout, and stand-down outcomes"
fi

exit "$fail"
