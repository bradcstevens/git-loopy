#!/usr/bin/env python3
"""Read one git-loopy reader's verified role contracts without preparing a Planner or Run."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile


def snapshot(pin, repositories, destination):
    # Read commit objects, not a moving worktree. A partial clone must not fetch missing objects.
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0"}
    for repo in repositories:
        if not (repo / ".git").exists():
            continue
        result = subprocess.run([
            "git", "-C", str(repo), "--literal-pathspecs", "archive", "--format=tar",
            pin["revision"], "--", pin["profiles_directory"], pin["skills_directory"],
        ], env=env, capture_output=True, timeout=30)
        if result.returncode:
            continue
        with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
            metadata = []
            for entry in archive:
                if not (entry.isdir() or entry.isfile()):
                    raise ValueError(f"non-regular entry in pinned catalog: {entry.name}")
                path = Path(entry.name)
                if path.is_relative_to(pin["profiles_directory"]) or path.name == "SKILL.md":
                    metadata.append(entry)
            archive.extractall(destination, members=metadata, filter="data")
        return
    raise ValueError(f"pinned profiles and skills at {pin['revision']} unavailable locally; "
                     "provide a skills checkout containing that commit")


def _legacy_pin(package_dir: Path) -> dict | None:
    pin_path = package_dir / "git_loopy/skill_source.json"
    if not pin_path.is_file():
        return None
    raw = json.loads(pin_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw.get("profiles_directory") or not raw.get("revision"):
        raise ValueError("this reader's skill pin has no profile directory")
    return raw


def inspect(args):
    if args.source:
        package = args.source / "git-loopy/python"
        if not (package / "git_loopy/agent_profiles.py").is_file():
            raise ValueError("resolve --source to the prepared git-loopy checkout")
        sys.path.insert(0, str(package))
    elif not sys.flags.isolated:
        raise ValueError("run the installed runtime Python with -I to isolate its reader")
    from git_loopy import agent_profiles, config, skill_install

    if args.source and Path(agent_profiles.__file__).resolve().parent != (package / "git_loopy").resolve():
        raise ValueError("the selected source reader did not load; check --source")
    env = {**os.environ, "XDG_CONFIG_HOME": str(args.config_home)}

    legacy = _legacy_pin(package) if args.source else None
    if legacy is not None:
        with tempfile.TemporaryDirectory(prefix="model-profiles-") as temporary:
            root = Path(temporary)
            snapshot(legacy, (args.skills_repo, skill_install.catalog_checkout_dir(env)), root)
            profiles, skills = legacy["profiles_directory"], legacy["skills_directory"]
            problems = agent_profiles.validate_profiles(root, profiles_directory=profiles, skills_directory=skills)
            if problems:
                raise ValueError("; ".join(map(str, problems)))
            roles, hashes = {}, {}
            for key in sorted(config.TASK_TYPE_KEYS):
                if key == "planning":
                    profile = agent_profiles.load_planning_profile(root / profiles, skills=root / skills)
                else:
                    profile = agent_profiles.load_session_profile(root / profiles, key, skills=root / skills)
                roles[key] = {"access": profile.access, "required": sorted(profile.required),
                              "permitted": sorted(profile.permitted)}
                hashes[key] = hashlib.sha256((root / profiles / f"{key}.md").read_bytes()).hexdigest()
        rec = skill_install.read_install_record(env)
        skills_state = "matching" if (rec and rec.revision == legacy["revision"]) else "drifted"
        profiles_state = "matching" if (rec and rec.revision == legacy["revision"] and rec.profiles_sha256) else "drifted"
        return {"reader": "source", "revision": legacy["revision"], "origin": "pinned-commit",
                "installation": {"skills": skills_state, "profiles": profiles_state},
                "roles": roles, "profile_sha256": hashes}

    with tempfile.TemporaryDirectory(prefix="model-profiles-snap-") as snap_tmp:
        if args.source:
            from git_loopy import catalog_snapshot
            expected = catalog_snapshot.stage_catalog_snapshot(
                args.source, Path(snap_tmp) / "staged", python_project_dir=package,
            )
        else:
            expected = skill_install.read_expected_catalog_target()
        status = skill_install.inspect_installed_catalog(expected, env)
        if status.condition == "matching":
            root = status.roots.profiles.parent
            profiles, skills = status.roots.profiles.name, status.roots.skills.name
            origin = "matching-install"
        else:
            root = expected.root
            profiles, skills = expected.profiles_directory, expected.skills_directory
            origin = "packaged-snapshot"
        problems = agent_profiles.validate_profiles(root, profiles_directory=profiles, skills_directory=skills)
        if problems:
            raise ValueError("; ".join(map(str, problems)))
        roles, hashes = {}, {}
        for key in sorted(config.TASK_TYPE_KEYS):
            if key == "planning":
                profile = agent_profiles.load_planning_profile(root / profiles, skills=root / skills)
            else:
                profile = agent_profiles.load_session_profile(root / profiles, key, skills=root / skills)
            roles[key] = {"access": profile.access, "required": sorted(profile.required),
                          "permitted": sorted(profile.permitted)}
            hashes[key] = hashlib.sha256((root / profiles / f"{key}.md").read_bytes()).hexdigest()
    return {"reader": "source" if args.source else "installed", "revision": expected.revision, "origin": origin,
            "installation": {"skills": status.skills_state, "profiles": status.profiles_state},
            "roles": roles, "profile_sha256": hashes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    reader = parser.add_mutually_exclusive_group(required=True)
    reader.add_argument("--source", type=Path, help="Use the git-loopy source checkout")
    reader.add_argument("--installed", action="store_true", help="Use this isolated Python's installed git-loopy")
    parser.add_argument("--skills-repo", required=True, type=Path)
    parser.add_argument("--config-home", required=True, type=Path)
    args = parser.parse_args()
    for path in (args.source, args.skills_repo, args.config_home):
        if path is not None and not (path.is_absolute() and path.is_dir()):
            parser.error(f"provide an existing absolute directory: {path}")
    sys.dont_write_bytecode = True
    try:
        print(json.dumps(inspect(args)))
    except (OSError, ImportError, ValueError, AttributeError, RuntimeError, tarfile.TarError,
            subprocess.SubprocessError) as error:
        print(f"profile evidence unavailable: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
