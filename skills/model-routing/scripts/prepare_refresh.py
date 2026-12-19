#!/usr/bin/env python3
"""Prepare a private roster plan, scorecard preview and runtime baseline. Never apply or buy review."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "skills-repo", "copilot-home", "config-home", "runtime-python",
                 "run-dir", "builtin-agents", "browser-evidence", "role-constraints"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--main-model", required=True)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--leaderboard-url")
    parser.add_argument("--blind", action="store_true", help="Check local reviewer readiness only")
    args = parser.parse_args()

    sys.dont_write_bytecode = True
    from apply import READERS, read_runtime, save
    from research import outside_git, read
    from validate_manifest import TASK_TYPES, require

    scripts = Path(__file__).resolve().parent
    source, catalog = args.source.resolve(), args.skills_repo.resolve()
    roster = catalog / "skills/model-roster/scripts/audit.py"
    build = catalog / "skills/model-scorecard/scripts/build.sh"
    sdk = source / "git-loopy/python/.venv/bin/python"
    run = args.run_dir.absolute()

    try:
        os.umask(0o077)
        for path in (args.source, args.skills_repo, args.copilot_home, args.config_home, args.project):
            if path is not None:
                require(path.is_absolute() and path.is_dir(), f"resolve the checkout or settings directory: {path}")
        for path in (source, catalog):
            require((path / ".git").exists(), f"expected a Git checkout: {path}")
        for path in (roster, build, sdk, args.runtime_python, args.builtin_agents, source / "git-loopy/python/pyproject.toml",
                     args.browser_evidence, args.role_constraints, *(source / name for name in sorted(READERS))):
            require(path.is_file(), f"missing prerequisite: {path}")
        require(shutil.which("uv") and shutil.which("copilot"), "prepare uv and the installed Copilot CLI")
        require(args.main_model and args.main_model != "auto", "supply the concrete main session model")
        require(not run.exists() and not run.is_symlink(), "choose a new private --run-dir")
        require(not any(run.resolve().is_relative_to(p) for p in (source, catalog, scripts.parent)),
                "stage outside both checkouts and the installed skill")
        outside_git(run.parent)
        env = {**os.environ, "COPILOT_HOME": str(args.copilot_home),
               "XDG_CONFIG_HOME": str(args.config_home), "COPILOT_AUTO_UPDATE": "false",
               "PYTHONDONTWRITEBYTECODE": "1"}

        def command(*argv, output=None):
            subprocess.run(argv, env=env, check=True, stdout=output)

        if args.blind:
            command(sys.executable, scripts / "reviewer.py", "status")
        run.mkdir(mode=0o700, parents=True)
        profiles = {}
        for label, mode in (("source", ("--source", source)), ("installed", ("--installed",))):
            result = subprocess.run([
                args.runtime_python.absolute(), "-I", "-B", scripts / "profile_evidence.py", *mode,
                "--skills-repo", catalog, "--config-home", args.config_home,
            ], env=env, stdout=subprocess.PIPE, text=True, check=True, timeout=90)
            evidence = json.loads(result.stdout)
            require(evidence["reader"] == label and set(evidence["roles"]) == TASK_TYPES,
                    f"{label} profile reader must resolve all seven task types")
            profiles[label] = evidence
            state = evidence["installation"]
            if evidence["origin"] != "matching-install":
                print(f"{label} installation: skills={state['skills']}, profiles={state['profiles']}; "
                      "verified pinned roles only, not Planner or Run launch readiness.")
        save(run, "profile-evidence.json", profiles)
        conflicts = sorted(key for key in TASK_TYPES
                           if profiles["source"]["roles"][key] != profiles["installed"]["roles"][key])
        require(not conflicts, f"source and installed role contracts differ: {', '.join(conflicts)}; "
                "inspect profile-evidence.json before selecting models")

        pinned, installed = run / "sdk.json", run / "copilot-cli.json"
        inventory = scripts / "list_models.py"
        command(sdk, inventory, "--harness", "sdk", "--out", pinned)
        command(sdk, inventory, "--harness", "copilot-cli", "--builtin-agents", args.builtin_agents,
                "--require-builtin-agents", "--out", installed)
        cli = read(installed)
        current = read_runtime(cli["cli_identity"]["path"], cli["builtin_agents"], source,
                               args.copilot_home, args.config_home, args.runtime_python.absolute(),
                               args.project, run)
        for label, reader in (("source", current), ("installed", current["installed"])):
            require(set(reader["sessions"]) == TASK_TYPES, f"{label} reader must resolve all seven task types")
        save(run, "runtime-before.json", current)
        with (run / "roster-plan.json").open("x") as plan:
            command(sdk, roster, "repair", "--source", source, "--reuse", pinned, output=plan)
        command("bash", build, "report-only", "--git-loopy", source, "--skills-repo", catalog,
                "--main-model", args.main_model, "--output-dir", run / "scorecard",
                "--browser-evidence", args.browser_evidence, "--role-constraints", args.role_constraints,
                "--reuse", installed, "--reuse", pinned,
                *(["--leaderboard-url", args.leaderboard_url] if args.leaderboard_url else []))
        print(f"Refresh prepared in {run}; no managed targets changed.")
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        print(f"refresh preflight stopped: {error}; do not apply any stage", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
