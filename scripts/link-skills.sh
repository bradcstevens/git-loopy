#!/usr/bin/env bash
set -euo pipefail

# NOTE: This is a dev-only script, intended for use by maintainers of this repo.
# It is not a supported installer.
#
# Links public skills and opt-in interactive custom agents from this checkout
# into the selected interactive client home (`${COPILOT_HOME:-$HOME/.copilot}`
# by default, or `--copilot-home PATH`):
#   - <copilot-home>/skills  — interactive client skill directory
#   - <copilot-home>/agents  — interactive client custom agent definitions
#
# It never writes to git-loopy's managed installation
# (`${XDG_CONFIG_HOME:-$HOME/.config}/git-loopy/{skills,profiles,skill-catalog.json}`),
# never registers project-level automatic discovery roots, and refuses targets
# that alias or resolve into this checkout or the managed Runner installation.

usage() {
  cat <<'EOF'
Usage: scripts/link-skills.sh [--copilot-home PATH]

Links public skills from skills/ and interactive custom agents from agents/
into the selected interactive Copilot client home only
(${COPILOT_HOME:-$HOME/.copilot} by default).
Never modifies git-loopy's managed installation under XDG_CONFIG_HOME.
EOF
}

explicit_copilot_home=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --copilot-home)
      if [ "$#" -lt 2 ] || [ -z "${2:-}" ]; then
        echo "error: --copilot-home requires a non-empty path." >&2
        exit 2
      fi
      explicit_copilot_home="$2"
      shift 2
      ;;
    --copilot-home=*)
      explicit_copilot_home="${1#--copilot-home=}"
      if [ -z "$explicit_copilot_home" ]; then
        echo "error: --copilot-home requires a non-empty path." >&2
        exit 2
      fi
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

REPO="$(cd "$(dirname "$0")/.." && pwd -P)"
SKILLS_ROOT="$REPO/skills"
AGENTS_ROOT="$REPO/agents"

if [ ! -d "$SKILLS_ROOT" ]; then
  echo "error: public skills root not found at $SKILLS_ROOT." >&2
  exit 1
fi
if [ ! -d "$AGENTS_ROOT" ]; then
  echo "error: opt-in interactive agents root not found at $AGENTS_ROOT." >&2
  exit 1
fi

raw_copilot_home="$explicit_copilot_home"
if [ -z "$raw_copilot_home" ]; then
  raw_copilot_home="${COPILOT_HOME:-}"
fi
if [ -z "${raw_copilot_home//[[:space:]]/}" ]; then
  if [ -z "${HOME:-}" ]; then
    echo "error: set COPILOT_HOME, pass --copilot-home, or set HOME." >&2
    exit 1
  fi
  raw_copilot_home="$HOME/.copilot"
fi

raw_config_home="${XDG_CONFIG_HOME:-}"
if [ -z "${raw_config_home//[[:space:]]/}" ]; then
  raw_config_home="${HOME:-}/.config"
fi

# Validate destination paths before creating any directory or touching any file.
checked_paths="$(
  python3 - "$REPO" "$raw_copilot_home" "$raw_config_home" <<'PY'
import os
import sys
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
copilot_raw = Path(os.path.expanduser(sys.argv[2]))
config_raw = Path(os.path.expanduser(sys.argv[3]))


def logical_abs(path: Path) -> Path:
    return Path(os.path.abspath(str(path)))


def fail(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(1)


def inside(candidate: Path, boundary: Path) -> bool:
    return candidate == boundary or boundary in candidate.parents


def symlink_ancestors(path: Path) -> list[tuple[Path, Path]]:
    cur = logical_abs(path)
    chain = [cur, *cur.parents]
    found: list[tuple[Path, Path]] = []
    for node in reversed(chain):
        if node.is_symlink():
            found.append((node, Path(os.path.realpath(str(node)))))
    return found


copilot_abs = logical_abs(copilot_raw)
managed_abs = logical_abs(config_raw) / "git-loopy"
managed_real = Path(os.path.realpath(str(managed_abs)))

for label, dest in (("skills", copilot_abs / "skills"), ("agents", copilot_abs / "agents")):
    for link_node, link_target in symlink_ancestors(dest):
        if inside(link_target, repo) or inside(repo, link_target):
            fail(
                f"{dest} traverses symlink {link_node} into this repo ({link_target}). "
                f"Remove it and re-run with an independent interactive client home."
            )
        if (
            inside(link_target, managed_abs)
            or inside(managed_abs, link_target)
            or inside(link_target, managed_real)
            or inside(managed_real, link_target)
        ):
            fail(
                f"{dest} aliases git-loopy's managed installation via symlink {link_node} "
                f"({link_target}); refusing to link into a Runner config root."
            )
    dest_real = Path(os.path.realpath(str(dest)))
    for candidate in (dest, dest_real):
        if inside(candidate, repo) or inside(repo, candidate):
            fail(
                f"{dest} resolves inside this repo ({candidate}); refusing to write "
                "developer links into the checkout."
            )
        if (
            inside(candidate, managed_abs)
            or inside(managed_abs, candidate)
            or inside(candidate, managed_real)
            or inside(managed_real, candidate)
        ):
            fail(
                f"{dest} aliases git-loopy's managed installation ({managed_abs}); "
                "developer links target only an interactive client, never a Run's catalog."
            )
    if dest.exists() and not dest.is_dir():
        fail(f"{dest} exists and is not a directory.")

if copilot_abs.exists() and not copilot_abs.is_dir():
    fail(f"{copilot_abs} exists and is not a directory.")

skills_dest = copilot_abs / "skills"
agents_dest = copilot_abs / "agents"
if os.path.realpath(str(skills_dest)) == os.path.realpath(str(agents_dest)):
    fail(f"{skills_dest} and {agents_dest} resolve to the same directory.")

print(str(copilot_abs))
PY
)"

COPILOT_DEST="$checked_paths"
SKILLS_DEST="$COPILOT_DEST/skills"
AGENTS_DEST="$COPILOT_DEST/agents"

# Collect each non-ignored top-level public skill tree once so nested skills retain their paths.
names=()
srcs=()
nested_srcs=()
while IFS= read -r -d '' skill_md; do
  skill_src="$(dirname "$skill_md")"
  if git -C "$REPO" check-ignore -q "$skill_src/" 2>/dev/null; then
    continue
  fi
  relative="${skill_src#"$SKILLS_ROOT/"}"
  name="${relative%%/*}"
  src="$SKILLS_ROOT/$name"

  if [ "$skill_src" != "$src" ]; then
    nested_srcs+=("$skill_src")
  fi

  found=0
  for existing in "${names[@]+"${names[@]}"}"; do
    if [ "$existing" = "$name" ]; then
      found=1
      break
    fi
  done

  if [ "$found" -eq 0 ]; then
    names+=("$name")
    srcs+=("$src")
  fi
done < <(find "$SKILLS_ROOT" -name SKILL.md -not -path '*/node_modules/*' -print0 | sort -z)

# Pre-validate per-entry collisions in both destinations before mutating anything.
for i in "${!names[@]}"; do
  name="${names[$i]}"
  src="${srcs[$i]}"
  target="$SKILLS_DEST/$name"
  if [ -L "$target" ]; then
    existing_target="$(readlink "$target")"
    if [ "$existing_target" != "$src" ]; then
      resolved_existing="$(
        python3 -c 'import os, sys; print(os.path.realpath(os.path.join(os.path.dirname(sys.argv[1]), sys.argv[2])))' \
          "$target" "$existing_target"
      )"
      case "$resolved_existing" in
        "$SKILLS_ROOT/"*) ;;
        *)
          # Leave links belonging to another checkout or installer untouched.
          ;;
      esac
    fi
  elif [ -e "$target" ]; then
    echo "error: $target already exists as a non-symlink entry; refusing to overwrite existing skill contents." >&2
    exit 1
  fi
done

for src in "$AGENTS_ROOT/"*.agent.md; do
  [ -f "$src" ] || continue
  base="$(basename "$src")"
  if [ "$base" = "git-loopy-planner.agent.md" ]; then
    echo "error: refusing to link $base because it would shadow git-loopy plan." >&2
    exit 1
  fi
  target="$AGENTS_DEST/$base"
  if [ ! -L "$target" ] && [ -d "$target" ]; then
    echo "error: $target is a directory, not an agent profile." >&2
    exit 1
  fi
done

[ -d "$SKILLS_DEST" ] || mkdir -p "$SKILLS_DEST"
[ -d "$AGENTS_DEST" ] || mkdir -p "$AGENTS_DEST"

# Remove flattened nested-skill links created by older versions of this script,
# and prune retired skill links that pointed into this checkout's skills/ tree.
for src in "${nested_srcs[@]+"${nested_srcs[@]}"}"; do
  target="$SKILLS_DEST/$(basename "$src")"
  if [ -L "$target" ] && [ "$(readlink "$target")" = "$src" ]; then
    rm "$target"
    echo "removed flattened link $target -> $src"
  fi
done

for target in "$SKILLS_DEST/"*; do
  [ -L "$target" ] || continue
  link_src="$(readlink "$target")"
  case "$link_src" in
    /*) resolved_src="$link_src" ;;
    *) resolved_src="$SKILLS_DEST/$link_src" ;;
  esac
  src_parent="$(dirname "$resolved_src")"
  if [ -d "$src_parent" ]; then
    resolved_src="$(cd "$src_parent" && pwd -P)/$(basename "$resolved_src")"
  fi
  case "$resolved_src" in
    "$SKILLS_ROOT/"*)
      still_present=0
      for active_src in "${srcs[@]+"${srcs[@]}"}"; do
        if [ "$active_src" = "$resolved_src" ]; then
          still_present=1
          break
        fi
      done
      if [ "$still_present" -eq 0 ]; then
        rm "$target"
        echo "removed retired skill link $target -> $link_src"
      fi
      ;;
  esac
done

for i in "${!names[@]}"; do
  name="${names[$i]}"
  src="${srcs[$i]}"
  target="$SKILLS_DEST/$name"

  if [ -L "$target" ]; then
    if [ "$(readlink "$target")" = "$src" ]; then
      continue
    fi
    # Existing links pointing outside this checkout's skills/ belong to another checkout or installer.
    link_src="$(readlink "$target")"
    case "$link_src" in
      /*) resolved_src="$link_src" ;;
      *) resolved_src="$SKILLS_DEST/$link_src" ;;
    esac
    src_parent="$(dirname "$resolved_src")"
    if [ -d "$src_parent" ]; then
      resolved_src="$(cd "$src_parent" && pwd -P)/$(basename "$resolved_src")"
    fi
    case "$resolved_src" in
      "$SKILLS_ROOT/"*) ;;
      *) continue ;;
    esac
  fi

  ln -sfn "$src" "$target"
  echo "linked $name -> $src ($SKILLS_DEST)"
done

for target in "$AGENTS_DEST/"*.agent.md; do
  [ -L "$target" ] || continue
  src="$(readlink "$target")"
  case "$src" in
    /*) ;;
    *) src="$AGENTS_DEST/$src" ;;
  esac
  parent="$(dirname "$src")"
  if [ -d "$parent" ]; then
    src="$(cd "$parent" && pwd -P)/$(basename "$src")"
  fi
  case "$src" in
    "$AGENTS_ROOT/"*.agent.md|"$REPO/.github/agents/"*.agent.md)
      expected="$AGENTS_ROOT/$(basename "$src")"
      if [ ! -f "$expected" ]; then
        rm "$target"
        echo "removed retired agent link $target -> $src"
      else
        raw_link="$(readlink "$target")"
        if [ "$raw_link" != "$expected" ]; then
          ln -sfn "$expected" "$target"
          echo "linked $(basename "$expected") -> $expected ($AGENTS_DEST)"
        fi
      fi
      ;;
  esac
done

for src in "$AGENTS_ROOT/"*.agent.md; do
  [ -f "$src" ] || continue
  target="$AGENTS_DEST/$(basename "$src")"
  # Existing links may belong to another checkout or installer.
  [ ! -L "$target" ] || continue
  ln -sfn "$src" "$target"
  echo "linked $(basename "$src") -> $src ($AGENTS_DEST)"
done
