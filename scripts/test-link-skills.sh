#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd -P)"
scratch_base="${XDG_CACHE_HOME:-$HOME/Library/Caches}/git-loopy-link-skills-tests"
if [ ! -d "$HOME/Library/Caches" ] && [ -z "${XDG_CACHE_HOME:-}" ]; then
  scratch_base="$HOME/.cache/git-loopy-link-skills-tests"
fi
mkdir -p "$scratch_base"
tmp_dir="$(python3 -c 'import os, sys, uuid; p = os.path.join(sys.argv[1], f"run-{os.getpid()}-{uuid.uuid4().hex[:8]}"); os.makedirs(p); print(os.path.realpath(p))' "$scratch_base")"
trap 'rm -rf "$tmp_dir"' EXIT
fail=0

err() {
  echo "error: $1" >&2
  fail=1
}

snapshot_tree() {
  python3 - "$1" <<'PY'
import hashlib
import os
import sys

root = sys.argv[1]
if not os.path.exists(root) and not os.path.islink(root):
    print("ABSENT")
    raise SystemExit(0)

for directory, dirs, files in os.walk(root, followlinks=False):
    dirs.sort()
    files.sort()
    for name in sorted(dirs + files):
        path = os.path.join(directory, name)
        rel = os.path.relpath(path, root)
        st = os.lstat(path)
        if os.path.islink(path):
            print(f"L {rel} -> {os.readlink(path)} {st.st_ino} {st.st_mtime_ns}")
        elif os.path.isdir(path):
            print(f"D {rel} {st.st_ino} {st.st_mtime_ns}")
        else:
            digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
            print(f"F {rel} {digest} {st.st_ino} {st.st_mtime_ns}")
PY
}

seed_managed_installation() {
  local config_root="$1"
  mkdir -p "$config_root/git-loopy/skills/tdd" "$config_root/git-loopy/profiles"
  printf '%s\n' '---' 'name: tdd' 'description: Managed Runner skill.' '---' > "$config_root/git-loopy/skills/tdd/SKILL.md"
  printf '%s\n' '---' 'required-skills:' '  - tdd' 'permitted-skills: []' 'access: full' '---' '' 'Managed implementation profile.' > "$config_root/git-loopy/profiles/implementation.md"
  printf '%s\n' '{"schema_version":2,"repository":"bradcstevens/git-loopy","revision":"0123456789abcdef0123456789abcdef01234567"}' > "$config_root/git-loopy/skill-catalog.json"
  printf '%s\n' 'route_policy = "static"' > "$config_root/git-loopy/config.toml"
}

checkout="$tmp_dir/checkout with spaces"
home="$tmp_dir/home"
mkdir -p \
  "$checkout/scripts" \
  "$checkout/skills/example/nested" \
  "$checkout/skills/archive/deprecated" \
  "$checkout/skills/local-ignored" \
  "$checkout/scripts/upstream-sync/skills/upstream-sync" \
  "$checkout/agents" \
  "$checkout/profiles"
git -C "$checkout" init --quiet
printf 'skills/local-ignored/\n' > "$checkout/.gitignore"
cp "$REPO/scripts/link-skills.sh" "$checkout/scripts/"
cp "$REPO/agents/"*.agent.md "$checkout/agents/"
cp "$REPO/profiles/"*.md "$checkout/profiles/"
touch \
  "$checkout/skills/example/SKILL.md" \
  "$checkout/skills/example/nested/SKILL.md" \
  "$checkout/skills/archive/deprecated/SKILL.md" \
  "$checkout/skills/local-ignored/SKILL.md"
printf '%s\n' '---' 'name: upstream-sync' 'description: Inactive.' '---' > "$checkout/scripts/upstream-sync/skills/upstream-sync/SKILL.archived.md"
printf 'retired profile\n' > "$checkout/agents/retired.agent.md"

# Seed default and non-default XDG managed Runner installations plus unrelated personal files.
seed_managed_installation "$home/.config"
mkdir -p "$home/.copilot" "$home/notes"
printf '{"theme":"dark"}\n' > "$home/.copilot/settings.json"
printf 'unrelated note\n' > "$home/notes/keep.txt"
managed_default_before="$(snapshot_tree "$home/.config/git-loopy")"

run_linker() {
  env -u COPILOT_HOME -u XDG_CONFIG_HOME HOME="$home" bash "$checkout/scripts/link-skills.sh" "$@" > "$tmp_dir/linker.stdout"
}

# 1. Default interactive home ($HOME/.copilot): links only into ~/.copilot/{skills,agents},
# leaving ~/.config/git-loopy/{skills,profiles,skill-catalog.json,config.toml} untouched.
run_linker
[ "$(snapshot_tree "$home/.config/git-loopy")" = "$managed_default_before" ] ||
  err "linker modified the default managed Runner installation"
[ "$(cat "$home/.copilot/settings.json")" = '{"theme":"dark"}' ] ||
  err "linker modified unrelated .copilot/settings.json"
[ "$(cat "$home/notes/keep.txt")" = "unrelated note" ] ||
  err "linker modified unrelated personal files"

for source in "$checkout/agents/"*.agent.md; do
  target="$home/.copilot/agents/$(basename "$source")"
  if [ ! -L "$target" ] || [ "$(readlink "$target")" != "$source" ] || [ ! -f "$target" ]; then
    err "$(basename "$source") was not linked from checkout agents/ into $home/.copilot/agents"
  fi
done
[ ! -e "$home/.copilot/agents/to-tickets.agent.md" ] || err "retired to-tickets persona was linked"
[ ! -e "$home/.copilot/agents/git-loopy-planner.agent.md" ] || err "Planner shadow agent was linked"
[ ! -e "$checkout/.github/agents" ] || err "linker created .github/agents in checkout"
[ ! -e "$checkout/.github/skills" ] || err "linker created .github/skills in checkout"

[ "$(readlink "$home/.copilot/skills/example")" = "$checkout/skills/example" ] ||
  err "example skill was not linked into $home/.copilot/skills"
[ -f "$home/.copilot/skills/example/nested/SKILL.md" ] || err "nested skill was not reachable under parent link"
[ ! -e "$home/.copilot/skills/nested" ] || err "nested skill was flattened"
[ -f "$home/.copilot/skills/archive/deprecated/SKILL.md" ] || err "skill under archive path was not linked"
[ ! -e "$home/.copilot/skills/local-ignored" ] || err "git-ignored local skill was linked"
[ ! -e "$home/.copilot/skills/upstream-sync" ] || err "inactive upstream-sync maintenance material was linked"
[ ! -e "$home/.config/git-loopy/skills/example" ] || err "developer skill link leaked into managed Runner catalog"

# 2. Non-default XDG_CONFIG_HOME + selected interactive client (COPILOT_HOME and --copilot-home):
# only the explicitly selected interactive client changes; non-default managed installation and
# unselected default ~/.copilot remain untouched.
custom_xdg="$tmp_dir/custom-xdg-config"
custom_copilot_env="$tmp_dir/custom-copilot-env"
custom_copilot_flag="$tmp_dir/custom-copilot-flag"
unselected_home="$tmp_dir/unselected-home"
mkdir -p "$unselected_home/keep"
printf 'keep unselected\n' > "$unselected_home/keep/note.txt"
seed_managed_installation "$custom_xdg"
seed_managed_installation "$unselected_home/.config"
custom_xdg_before="$(snapshot_tree "$custom_xdg/git-loopy")"
unselected_default_cfg_before="$(snapshot_tree "$unselected_home/.config/git-loopy")"

HOME="$unselected_home" XDG_CONFIG_HOME="$custom_xdg" COPILOT_HOME="$custom_copilot_env" \
  bash "$checkout/scripts/link-skills.sh" > "$tmp_dir/custom-env.stdout"

[ ! -e "$unselected_home/.copilot" ] ||
  err "COPILOT_HOME run touched unselected default \$HOME/.copilot"
[ "$(snapshot_tree "$custom_xdg/git-loopy")" = "$custom_xdg_before" ] ||
  err "COPILOT_HOME run touched non-default XDG_CONFIG_HOME/git-loopy"
[ "$(snapshot_tree "$unselected_home/.config/git-loopy")" = "$unselected_default_cfg_before" ] ||
  err "COPILOT_HOME run touched default \$HOME/.config/git-loopy"
[ "$(readlink "$custom_copilot_env/skills/example")" = "$checkout/skills/example" ] ||
  err "COPILOT_HOME did not receive skill link"
[ "$(readlink "$custom_copilot_env/agents/wayfinder.agent.md")" = "$checkout/agents/wayfinder.agent.md" ] ||
  err "COPILOT_HOME did not receive interactive agent link"

custom_env_snapshot="$(snapshot_tree "$custom_copilot_env")"
HOME="$unselected_home" XDG_CONFIG_HOME="$custom_xdg" COPILOT_HOME="$custom_copilot_env" \
  bash "$checkout/scripts/link-skills.sh" --copilot-home "$custom_copilot_flag" > "$tmp_dir/custom-flag.stdout"

[ "$(snapshot_tree "$custom_copilot_env")" = "$custom_env_snapshot" ] ||
  err "--copilot-home run mutated COPILOT_HOME"
[ "$(snapshot_tree "$custom_xdg/git-loopy")" = "$custom_xdg_before" ] ||
  err "--copilot-home run touched non-default XDG_CONFIG_HOME/git-loopy"
[ ! -e "$unselected_home/.copilot" ] ||
  err "--copilot-home run touched unselected default \$HOME/.copilot"
[ "$(readlink "$custom_copilot_flag/skills/example")" = "$checkout/skills/example" ] ||
  err "--copilot-home did not receive skill link"
[ "$(readlink "$custom_copilot_flag/agents/wayfinder.agent.md")" = "$checkout/agents/wayfinder.agent.md" ] ||
  err "--copilot-home did not receive interactive agent link"

# 3. Reconciliation of retired links, legacy .github/agents links, unrelated real files, and external links.
agents="$home/.copilot/agents"
printf 'personal profile\n' > "$agents/personal.agent.md"
mkdir "$tmp_dir/elsewhere" "$tmp_dir/elsewhere-skill"
printf 'external profile\n' > "$tmp_dir/elsewhere/external.agent.md"
printf 'external skill\n' > "$tmp_dir/elsewhere-skill/SKILL.md"
ln -s "$tmp_dir/elsewhere/external.agent.md" "$agents/external.agent.md"
ln -s "$tmp_dir/elsewhere/missing.agent.md" "$agents/external-missing.agent.md"
rm "$agents/research-agent.agent.md"
ln -s "$tmp_dir/elsewhere/external.agent.md" "$agents/research-agent.agent.md"
rm "$agents/push-agent.agent.md"
ln -s "$tmp_dir/elsewhere/missing.agent.md" "$agents/push-agent.agent.md"
ln -s "$tmp_dir/elsewhere-skill" "$home/.copilot/skills/external-skill"
rm "$checkout/agents/retired.agent.md"
relative_agents="../../../checkout with spaces/agents"
ln -s "$relative_agents/retired-relative.agent.md" "$agents/retired-relative.agent.md"
ln -sfn "$checkout/.github/agents/ask.agent.md" "$agents/ask.agent.md"
ln -sfn "$checkout/.github/agents/legacy-retired.agent.md" "$agents/legacy-retired.agent.md"
ln -sfn "$checkout/skills/example/nested" "$home/.copilot/skills/nested"
ln -sfn "$checkout/skills/retired-skill" "$home/.copilot/skills/retired-skill"

run_linker
[ -L "$agents/ask.agent.md" ] &&
  [ "$(readlink "$agents/ask.agent.md")" = "$checkout/agents/ask.agent.md" ] ||
  err "legacy .github/agents link from this checkout was not migrated to agents/"
[ "$(cat "$agents/personal.agent.md")" = "personal profile" ] ||
  err "unrelated real profile was changed"
for name in external research-agent; do
  [ "$(readlink "$agents/$name.agent.md")" = "$tmp_dir/elsewhere/external.agent.md" ] ||
    err "$name link pointing elsewhere was changed"
done
[ "$(readlink "$agents/external-missing.agent.md")" = "$tmp_dir/elsewhere/missing.agent.md" ] ||
  err "dangling external link was changed"
[ "$(readlink "$agents/push-agent.agent.md")" = "$tmp_dir/elsewhere/missing.agent.md" ] ||
  err "same-name dangling external link was changed"
[ "$(readlink "$home/.copilot/skills/external-skill")" = "$tmp_dir/elsewhere-skill" ] ||
  err "unrelated external skill link was changed"
for name in retired retired-relative legacy-retired; do
  [ ! -L "$agents/$name.agent.md" ] && [ ! -e "$agents/$name.agent.md" ] ||
    err "$name checkout link was not pruned"
done
[ ! -L "$home/.copilot/skills/nested" ] || err "flattened nested link was not pruned"
[ ! -L "$home/.copilot/skills/retired-skill" ] || err "retired checkout skill link was not pruned"

# 4. Repeat run is completely idempotent (inodes, mtimes, managed installation, personal files).
before_home="$(snapshot_tree "$home")"
run_linker
after_home="$(snapshot_tree "$home")"
if [ "$after_home" != "$before_home" ]; then
  diff -u <(printf '%s\n' "$before_home") <(printf '%s\n' "$after_home") >&2 || true
  err "a repeat run changed the installed home"
fi

# 5. Refusal cases: checkout symlink, managed Runner installation alias (direct + symlink + non-default XDG),
# existing real skill directory collision, agent directory collision, and Planner shadow refusal.
# Every refusal must leave managed installations, linked targets, and personal files completely untouched.

# 5a. Agent destination symlinked into checkout.
guard_home="$tmp_dir/guard-home"
mkdir -p "$guard_home/.copilot"
seed_managed_installation "$guard_home/.config"
ln -s "$checkout/agents" "$guard_home/.copilot/agents"
guard_checkout_before="$(snapshot_tree "$checkout")"
guard_cfg_before="$(snapshot_tree "$guard_home/.config/git-loopy")"
if env -u COPILOT_HOME -u XDG_CONFIG_HOME HOME="$guard_home" bash "$checkout/scripts/link-skills.sh" > "$tmp_dir/guard.stdout" 2> "$tmp_dir/guard.stderr"; then
  err "agent destination pointing into the checkout was accepted"
fi
grep -qi "repo" "$tmp_dir/guard.stderr" ||
  err "unsafe agent destination did not report its error"
[ "$(snapshot_tree "$checkout")" = "$guard_checkout_before" ] ||
  err "unsafe destination mutated the checkout"
[ "$(snapshot_tree "$guard_home/.config/git-loopy")" = "$guard_cfg_before" ] ||
  err "unsafe destination mutated managed Runner installation"

# 5b. Direct COPILOT_HOME / --copilot-home pointing at XDG_CONFIG_HOME/git-loopy.
alias_xdg="$tmp_dir/alias-xdg"
alias_home="$tmp_dir/alias-home"
mkdir -p "$alias_home/personal"
printf 'keep personal\n' > "$alias_home/personal/file.txt"
seed_managed_installation "$alias_xdg"
alias_xdg_before="$(snapshot_tree "$alias_xdg/git-loopy")"
alias_home_before="$(snapshot_tree "$alias_home")"
if env -u COPILOT_HOME HOME="$alias_home" XDG_CONFIG_HOME="$alias_xdg" \
  bash "$checkout/scripts/link-skills.sh" --copilot-home "$alias_xdg/git-loopy" \
  > "$tmp_dir/alias1.stdout" 2> "$tmp_dir/alias1.stderr"; then
  err "direct alias to managed Runner root was accepted"
fi
grep -q "managed installation" "$tmp_dir/alias1.stderr" ||
  err "direct managed alias refusal did not explain the boundary"
[ "$(snapshot_tree "$alias_xdg/git-loopy")" = "$alias_xdg_before" ] ||
  err "direct managed alias refusal mutated XDG_CONFIG_HOME/git-loopy"
[ "$(snapshot_tree "$alias_home")" = "$alias_home_before" ] ||
  err "direct managed alias refusal mutated HOME"

# 5c. Symlinked skills destination pointing at managed <config-home>/git-loopy/skills.
symlink_alias_copilot="$tmp_dir/symlink-alias-copilot"
mkdir -p "$symlink_alias_copilot"
ln -s "$alias_xdg/git-loopy/skills" "$symlink_alias_copilot/skills"
symlink_alias_before="$(snapshot_tree "$symlink_alias_copilot")"
if HOME="$alias_home" XDG_CONFIG_HOME="$alias_xdg" COPILOT_HOME="$symlink_alias_copilot" \
  bash "$checkout/scripts/link-skills.sh" > "$tmp_dir/alias2.stdout" 2> "$tmp_dir/alias2.stderr"; then
  err "symlinked skills dir aliasing managed catalog was accepted"
fi
grep -q "managed installation" "$tmp_dir/alias2.stderr" ||
  err "symlinked managed alias refusal did not explain the boundary"
[ "$(snapshot_tree "$alias_xdg/git-loopy")" = "$alias_xdg_before" ] ||
  err "symlinked managed alias refusal mutated linked managed target"
[ "$(snapshot_tree "$symlink_alias_copilot")" = "$symlink_alias_before" ] ||
  err "symlinked managed alias refusal mutated client directory"

# 5d. Existing real directory in skills destination is preserved, not deleted.
real_skill_home="$tmp_dir/real-skill-home"
mkdir -p "$real_skill_home/.copilot/skills/example"
printf 'hand-installed skill\n' > "$real_skill_home/.copilot/skills/example/SKILL.md"
seed_managed_installation "$real_skill_home/.config"
real_skill_before="$(snapshot_tree "$real_skill_home")"
if env -u COPILOT_HOME -u XDG_CONFIG_HOME HOME="$real_skill_home" bash "$checkout/scripts/link-skills.sh" > "$tmp_dir/realskill.stdout" 2> "$tmp_dir/realskill.stderr"; then
  err "real skill directory collision was overwritten instead of refused"
fi
grep -q "non-symlink" "$tmp_dir/realskill.stderr" ||
  err "real skill collision did not report its error"
[ "$(snapshot_tree "$real_skill_home")" = "$real_skill_before" ] ||
  err "real skill collision mutated existing files before failing"

# 5e. Directory occupying an agent profile path is preserved, with atomic preflight (no partial links written).
collision_home="$tmp_dir/collision-home"
mkdir -p "$collision_home/.copilot/agents/wayfinder.agent.md"
printf 'keep\n' > "$collision_home/.copilot/agents/wayfinder.agent.md/keep"
seed_managed_installation "$collision_home/.config"
collision_before="$(snapshot_tree "$collision_home")"
if env -u COPILOT_HOME -u XDG_CONFIG_HOME HOME="$collision_home" bash "$checkout/scripts/link-skills.sh" > "$tmp_dir/collision.stdout" 2> "$tmp_dir/collision.stderr"; then
  err "directory occupying an agent profile path was accepted"
fi
grep -q "directory, not a symlinked agent profile" "$tmp_dir/collision.stderr" ||
  err "agent directory collision did not report its error"
[ "$(snapshot_tree "$collision_home")" = "$collision_before" ] ||
  err "agent directory collision mutated home or left partial links"

# 5f. Hand-authored regular <name>.agent.md occupying a late-alphabetical agent target (wayfinder.agent.md)
# is refused before any mutation: skills/ is NOT created and earlier agents (ask.agent.md) are NOT linked.
regular_agent_home="$tmp_dir/regular-agent-home"
mkdir -p "$regular_agent_home/.copilot/agents"
printf '%s\n' '---' 'name: wayfinder' 'description: Hand-authored personal wayfinder.' '---' > "$regular_agent_home/.copilot/agents/wayfinder.agent.md"
seed_managed_installation "$regular_agent_home/.config"
regular_agent_before="$(snapshot_tree "$regular_agent_home")"
if env -u COPILOT_HOME -u XDG_CONFIG_HOME HOME="$regular_agent_home" bash "$checkout/scripts/link-skills.sh" > "$tmp_dir/regagent.stdout" 2> "$tmp_dir/regagent.stderr"; then
  err "hand-authored regular wayfinder.agent.md collision was overwritten instead of refused"
fi
grep -q "non-symlink agent file" "$tmp_dir/regagent.stderr" ||
  err "hand-authored regular agent collision did not report its error"
[ ! -e "$regular_agent_home/.copilot/skills" ] ||
  err "hand-authored regular agent collision created partial skills directory"
[ ! -e "$regular_agent_home/.copilot/agents/ask.agent.md" ] ||
  err "hand-authored regular agent collision wrote earlier partial agent links"
[ "$(snapshot_tree "$regular_agent_home")" = "$regular_agent_before" ] ||
  err "hand-authored regular agent collision mutated home"

# 5g. Destination aliasing the external target of a symlinked managed skills/ or profiles/ root
# (directly, via symlinked destination directory, and via case alias on case-insensitive APFS)
# is refused without mutating the external target or managed installation.
ext_managed_xdg="$tmp_dir/ext-managed-xdg"
ext_skills_target="$tmp_dir/ExternalManagedSkills"
ext_profiles_target="$tmp_dir/ExternalManagedProfiles"
mkdir -p "$ext_managed_xdg/git-loopy" "$ext_skills_target/tdd" "$ext_profiles_target"
printf 'external managed skill\n' > "$ext_skills_target/tdd/SKILL.md"
printf 'external managed profile\n' > "$ext_profiles_target/implementation.md"
ln -s "$ext_skills_target" "$ext_managed_xdg/git-loopy/skills"
ln -s "$ext_profiles_target" "$ext_managed_xdg/git-loopy/profiles"
ext_skills_before="$(snapshot_tree "$ext_skills_target")"
ext_profiles_before="$(snapshot_tree "$ext_profiles_target")"
ext_xdg_before="$(snapshot_tree "$ext_managed_xdg")"

# Direct client/skills aliasing external target via symlinked client skills dir:
client_ext_skills="$tmp_dir/client-ext-skills"
mkdir -p "$client_ext_skills"
ln -s "$ext_skills_target" "$client_ext_skills/skills"
client_ext_skills_before="$(snapshot_tree "$client_ext_skills")"
if env -u COPILOT_HOME HOME="$alias_home" XDG_CONFIG_HOME="$ext_managed_xdg" \
  bash "$checkout/scripts/link-skills.sh" --copilot-home "$client_ext_skills" \
  > "$tmp_dir/ext1.stdout" 2> "$tmp_dir/ext1.stderr"; then
  err "destination aliasing external target of symlinked managed skills/ was accepted"
fi
grep -q "managed skills" "$tmp_dir/ext1.stderr" ||
  err "external managed skills target refusal did not explain boundary"
[ "$(snapshot_tree "$ext_skills_target")" = "$ext_skills_before" ] ||
  err "external managed skills target was mutated"
[ "$(snapshot_tree "$client_ext_skills")" = "$client_ext_skills_before" ] ||
  err "client aliasing external managed skills target was mutated"

# Client agents dir symlinked to external target of managed profiles/:
client_ext_profiles="$tmp_dir/client-ext-profiles"
mkdir -p "$client_ext_profiles"
ln -s "$ext_profiles_target" "$client_ext_profiles/agents"
client_ext_profiles_before="$(snapshot_tree "$client_ext_profiles")"
if env -u COPILOT_HOME HOME="$alias_home" XDG_CONFIG_HOME="$ext_managed_xdg" \
  bash "$checkout/scripts/link-skills.sh" --copilot-home "$client_ext_profiles" \
  > "$tmp_dir/ext2.stdout" 2> "$tmp_dir/ext2.stderr"; then
  err "destination aliasing external target of symlinked managed profiles/ was accepted"
fi
grep -q "managed profiles" "$tmp_dir/ext2.stderr" ||
  err "external managed profiles target refusal did not explain boundary"
[ "$(snapshot_tree "$ext_profiles_target")" = "$ext_profiles_before" ] ||
  err "external managed profiles target was mutated"
[ "$(snapshot_tree "$client_ext_profiles")" = "$client_ext_profiles_before" ] ||
  err "client aliasing external managed profiles target was mutated"

# Case-alias checks on case-insensitive filesystems (macOS default APFS):
if [ -d "$tmp_dir/EXTERNALMANAGEDSKILLS" ] && python3 -c 'import os, sys; raise SystemExit(0 if os.path.samefile(sys.argv[1], sys.argv[2]) else 1)' "$ext_skills_target" "$tmp_dir/EXTERNALMANAGEDSKILLS"; then
  case_client="$tmp_dir/case-alias-client"
  mkdir -p "$case_client"
  ln -s "$tmp_dir/EXTERNALMANAGEDSKILLS" "$case_client/skills"
  case_client_before="$(snapshot_tree "$case_client")"
  if env -u COPILOT_HOME HOME="$alias_home" XDG_CONFIG_HOME="$ext_managed_xdg" \
    bash "$checkout/scripts/link-skills.sh" --copilot-home "$case_client" \
    > "$tmp_dir/case1.stdout" 2> "$tmp_dir/case1.stderr"; then
    err "case-aliased symlink to external managed skills target was accepted"
  fi
  [ "$(snapshot_tree "$ext_skills_target")" = "$ext_skills_before" ] ||
    err "case-aliased external managed skills target was mutated"
  [ "$(snapshot_tree "$case_client")" = "$case_client_before" ] ||
    err "case-aliased client directory was mutated"

  # Non-existent child under case-aliased managed XDG root (--copilot-home .../EXT-MANAGED-XDG/GIT-LOOPY):
  if env -u COPILOT_HOME HOME="$alias_home" XDG_CONFIG_HOME="$ext_managed_xdg" \
    bash "$checkout/scripts/link-skills.sh" --copilot-home "$tmp_dir/EXT-MANAGED-XDG/GIT-LOOPY/subclient" \
    > "$tmp_dir/case2.stdout" 2> "$tmp_dir/case2.stderr"; then
    err "case-aliased non-existent subclient inside managed XDG_CONFIG_HOME/git-loopy was accepted"
  fi
  [ "$(snapshot_tree "$ext_managed_xdg")" = "$ext_xdg_before" ] ||
    err "case-aliased managed XDG directory was mutated"
fi

# 5h. git-loopy-planner.agent.md in checkout agents/ is refused before mutating home.
planner_shadow_home="$tmp_dir/planner-shadow-home"
seed_managed_installation "$planner_shadow_home/.config"
planner_shadow_before="$(snapshot_tree "$planner_shadow_home")"
printf 'shadow planner\n' > "$checkout/agents/git-loopy-planner.agent.md"
if env -u COPILOT_HOME -u XDG_CONFIG_HOME HOME="$planner_shadow_home" bash "$checkout/scripts/link-skills.sh" > "$tmp_dir/planner.stdout" 2> "$tmp_dir/planner.stderr"; then
  err "git-loopy-planner.agent.md was accepted instead of refused"
fi
rm -f "$checkout/agents/git-loopy-planner.agent.md"
grep -q "shadow git-loopy plan" "$tmp_dir/planner.stderr" ||
  err "planner shadow refusal did not explain why it was refused"
[ "$(snapshot_tree "$planner_shadow_home")" = "$planner_shadow_before" ] ||
  err "planner shadow refusal mutated the target home"

if [ "$fail" -eq 0 ]; then
  echo "ok: maintainer links target only the selected interactive client and preserve managed installations"
fi
exit "$fail"
