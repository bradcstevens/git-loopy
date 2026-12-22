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


def existing_ancestors(path: Path) -> list[Path]:
    found: list[Path] = []
    cur = path
    while True:
        if cur.exists():
            found.append(cur)
        if cur == cur.parent:
            break
        cur = cur.parent
    return found


def filesystem_case_insensitive(*paths: Path) -> bool:
    for probe_target in paths:
        for anc in existing_ancestors(probe_target):
            name = anc.name
            swapped = name.swapcase()
            if name and swapped != name:
                alt = anc.parent / swapped
                try:
                    if alt.exists() and os.path.samefile(anc, alt):
                        return True
                except OSError:
                    pass
    return False


def resolve_symlink_step(link_node: Path) -> Path:
    raw = os.readlink(link_node)
    if os.path.isabs(raw):
        return logical_abs(Path(raw))
    return logical_abs(link_node.parent / raw)


def collect_symlink_hops(start: Path) -> list[tuple[Path, Path]]:
    """Follow symlink ancestors and final target hops, failing closed on loops."""
    hops: list[tuple[Path, Path]] = []
    seen: set[str] = set()
    cur = logical_abs(start)
    for _ in range(64):
        key = str(cur)
        if key in seen:
            fail(f"{start} contains a symbolic link loop ({cur}).")
        seen.add(key)
        chain = [cur, *cur.parents]
        redirected = False
        for idx, node in enumerate(reversed(chain)):
            if node.is_symlink():
                step = resolve_symlink_step(node)
                hops.append((node, step))
                # Re-attach remaining suffix components after `node`.
                depth_from_root = idx
                ordered = list(reversed(chain))
                suffix_parts = [p.name for p in ordered[depth_from_root + 1 :]]
                cur = logical_abs(step.joinpath(*suffix_parts)) if suffix_parts else step
                redirected = True
                break
        if not redirected:
            break
    else:
        fail(f"{start} exceeds symbolic link resolution depth.")
    return hops


def canonical_key(path: Path, *, fold_case: bool) -> tuple[str, ...]:
    """Resolve existing prefix to exact inode-backed realpath and normalize non-existent tail."""
    resolved = Path(os.path.realpath(str(logical_abs(path))))
    parts = list(resolved.parts)
    if fold_case:
        # Resolve existing prefix components to actual directory entry names on disk,
        # then lowercase all parts so case-insensitive non-existent tails also match.
        cur = Path(parts[0])
        normalized = [parts[0].lower()]
        for comp in parts[1:]:
            candidate = cur / comp
            actual_comp = comp
            if cur.is_dir():
                try:
                    if candidate.exists():
                        for entry in os.listdir(cur):
                            if entry.lower() == comp.lower():
                                entry_path = cur / entry
                                if entry_path.exists() and os.path.samefile(candidate, entry_path):
                                    actual_comp = entry
                                    break
                except OSError:
                    pass
            cur = cur / actual_comp
            normalized.append(actual_comp.lower())
        return tuple(normalized)
    return tuple(parts)


def overlaps(candidate: Path, boundary: Path, *, fold_case: bool) -> bool:
    # Fast exact inode check when either path or an ancestor exists at the boundary.
    if candidate.exists() and boundary.exists():
        try:
            if os.path.samefile(candidate, boundary):
                return True
        except OSError:
            pass
    if boundary.exists():
        for anc in existing_ancestors(candidate):
            try:
                if os.path.samefile(anc, boundary):
                    return True
            except OSError:
                pass
    if candidate.exists():
        for anc in existing_ancestors(boundary):
            try:
                if os.path.samefile(anc, candidate):
                    return True
            except OSError:
                pass

    ck = canonical_key(candidate, fold_case=fold_case)
    bk = canonical_key(boundary, fold_case=fold_case)
    n = min(len(ck), len(bk))
    return ck[:n] == bk[:n]


copilot_abs = logical_abs(copilot_raw)
managed_abs = logical_abs(config_raw) / "git-loopy"
fold_case = filesystem_case_insensitive(repo, copilot_abs, managed_abs)

# Protected Runner boundaries: the managed root itself, plus every symlinked child
# (`skills`, `profiles`, `skill-catalog`, `skill-catalog.json`, `config.toml`, `planner`)
# and any external target those symlinks point to (resolved or dangling).
protected_managed_roots: list[tuple[str, Path]] = [
    ("git-loopy's managed installation", managed_abs),
    ("git-loopy's managed installation", Path(os.path.realpath(str(managed_abs)))),
]
for _, hop_target in collect_symlink_hops(managed_abs):
    protected_managed_roots.append(("git-loopy's managed installation symlink target", hop_target))

for child_name in (
    "skills",
    "profiles",
    "skill-catalog",
    "skill-catalog.json",
    "config.toml",
    "planner",
):
    child_path = managed_abs / child_name
    for link_node, hop_target in collect_symlink_hops(child_path):
        protected_managed_roots.append(
            (f"managed {child_name} symlink target ({link_node})", hop_target)
        )
        protected_managed_roots.append(
            (
                f"managed {child_name} symlink target ({link_node})",
                Path(os.path.realpath(str(hop_target))),
            )
        )
    if child_path.exists():
        protected_managed_roots.append(
            (f"managed {child_name}", Path(os.path.realpath(str(child_path))))
        )

# Also inspect any symlink entries directly inside managed skills/ or profiles/
# (for example, if a managed root contains a symlinked skill or profile target).
for subdir_name in ("skills", "profiles"):
    subdir = managed_abs / subdir_name
    if subdir.is_dir():
        try:
            for entry in subdir.iterdir():
                if entry.is_symlink():
                    for link_node, hop_target in collect_symlink_hops(entry):
                        protected_managed_roots.append(
                            (f"managed {subdir_name} entry symlink target ({link_node})", hop_target)
                        )
                        protected_managed_roots.append(
                            (
                                f"managed {subdir_name} entry symlink target ({link_node})",
                                Path(os.path.realpath(str(hop_target))),
                            )
                        )
        except OSError:
            pass

for dest in (copilot_abs / "skills", copilot_abs / "agents"):
    dest_hops = collect_symlink_hops(dest)
    candidates_to_check: list[Path] = [
        dest,
        Path(os.path.realpath(str(dest))),
        *(hop_target for _, hop_target in dest_hops),
        *(Path(os.path.realpath(str(hop_target))) for _, hop_target in dest_hops),
    ]
    for candidate in candidates_to_check:
        if overlaps(candidate, repo, fold_case=fold_case):
            fail(
                f"{dest} resolves inside or aliases this repo ({candidate}); refusing to write "
                "developer links into the checkout."
            )
        for boundary_desc, boundary_path in protected_managed_roots:
            if overlaps(candidate, boundary_path, fold_case=fold_case):
                fail(
                    f"{dest} aliases {boundary_desc} ({boundary_path}); "
                    "developer links target only an interactive client, never a Run's catalog or its linked targets."
                )
    if dest.exists() and not dest.is_dir():
        fail(f"{dest} exists and is not a directory.")

if copilot_abs.exists() and not copilot_abs.is_dir():
    fail(f"{copilot_abs} exists and is not a directory.")

skills_dest = copilot_abs / "skills"
agents_dest = copilot_abs / "agents"
if canonical_key(skills_dest, fold_case=fold_case) == canonical_key(agents_dest, fold_case=fold_case):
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
# Any existing non-symlink entry (regular file, directory, FIFO, etc.) at a target
# path is refused before creating directories or writing any link.
for i in "${!names[@]}"; do
  name="${names[$i]}"
  target="$SKILLS_DEST/$name"
  if [ ! -L "$target" ] && [ -e "$target" ]; then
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
  if [ ! -L "$target" ] && [ -e "$target" ]; then
    if [ -d "$target" ]; then
      echo "error: $target is a directory, not a symlinked agent profile; refusing to modify existing contents." >&2
    else
      echo "error: $target already exists as a non-symlink agent file; refusing to overwrite hand-authored agent profile." >&2
    fi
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
