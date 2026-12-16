#!/usr/bin/env bash
# Rebuild the scorecard and project its picks into skill headers and named agents.
set -euo pipefail

usage() {
  echo "usage: build.sh --git-loopy PATH [--skills-repo PATH] [--main-model ID] [--run-dir PATH] [--preview]" >&2
  exit 2
}

git_loopy="" skills_repo="" main_model="" run_dir="" preview=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --git-loopy) git_loopy="${2:?}"; shift 2 ;;
    --skills-repo) skills_repo="${2:?}"; shift 2 ;;
    --main-model) main_model="${2:?}"; shift 2 ;;
    --run-dir) run_dir="${2:?}"; shift 2 ;;
    --preview) preview="yes"; shift ;;
    *) usage ;;
  esac
done
[ -n "$git_loopy" ] || usage

skill_dir="$(cd "$(dirname "$0")/.." && pwd -P)"
scripts="$skill_dir/scripts"
skills_repo="${skills_repo:-$(cd "$skill_dir/../.." && pwd -P)}"
sync_script="$skills_repo/skills/set-task-models/sync_skill_headers.py"
if [ ! -f "$sync_script" ]; then
  echo "error: missing $sync_script; pass --skills-repo with the git-loopy-skills checkout" >&2
  exit 2
fi
sdk_project="$git_loopy/git-loopy/python"
if [ -z "$run_dir" ]; then
  run_dir="$(mktemp -d "${TMPDIR:-$skills_repo}/model-scorecard.XXXXXX")"
  echo "run dir: $run_dir"

  echo "== capture leaderboard"
  python3 "$scripts/capture_leaderboard.py" --out "$run_dir/leaderboard.json"

  echo "== inventory harnesses"
  uv run --project "$sdk_project" --no-sync python "$scripts/list_models.py" --harness copilot-cli --out "$run_dir/models-copilot.json"
  uv run --project "$sdk_project" --no-sync python "$scripts/list_models.py" --harness sdk --out "$run_dir/models-git-loopy.json"

  echo "== measure working sets"
  python3 "$scripts/measure_context.py" --git-loopy "$git_loopy" --out "$run_dir/working-sets.json"
fi

echo "== score"
python3 "$scripts/score.py" --run-dir "$run_dir" --git-loopy "$git_loopy" \
  --profiles "$skills_repo/skills/model-scorecard/profiles.json" \
  --skills-root "$skills_repo/skills" ${main_model:+--main-model "$main_model"} \
  --out "$run_dir/scorecard.md" --headers-out "$run_dir/skill-headers.json"
echo "== synchronize skill headers and agents"
if [ -n "$preview" ]; then
  python3 "$sync_script" --skills-repo "$skills_repo" --headers "$run_dir/skill-headers.json"
  echo "preview only; active picks unchanged; scorecard: $run_dir/scorecard.md"
else
  python3 "$sync_script" --skills-repo "$skills_repo" --headers "$run_dir/skill-headers.json" --write
  report="$skills_repo/skills/model-scorecard/references/scorecard.md"
  if ! cp "$run_dir/scorecard.md" "$report"; then
    echo "error: effective picks applied, but scorecard report unapplied: $report" >&2
    exit 2
  fi
  echo "scorecard: $report"
fi
