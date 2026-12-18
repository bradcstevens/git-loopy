#!/usr/bin/env python3
"""Build or preview a verified scorecard without staging inside managed targets."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from score import validate_constraints


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=["report-only"])
    parser.add_argument("--git-loopy", required=True, type=Path)
    parser.add_argument("--skills-repo", type=Path)
    parser.add_argument("--main-model", required=True)
    parser.add_argument("--run-dir", type=Path, help="reuse recorded inputs without service calls")
    parser.add_argument("--reuse", action="append", default=[], type=Path,
                        help="Reuse matching run inventories during fresh capture; recheck identity, never relist")
    parser.add_argument("--output-dir", type=Path, help="private staging directory outside all managed targets")
    parser.add_argument("--browser-evidence", type=Path)
    parser.add_argument("--role-constraints", type=Path, help="dated recorded runtime access/escalation rules")
    parser.add_argument("--leaderboard-url", help="dataset page; defaults to the Artificial Analysis leaderboard")
    parser.add_argument("--preview", "--report-only", action="store_true", dest="preview")
    args = parser.parse_args()
    if args.run_dir and args.reuse:
        parser.error("--run-dir already contains inventories; use --reuse only for fresh capture")
    scripts = Path(__file__).resolve().parent
    skills_repo = (args.skills_repo or scripts.parents[2]).expanduser().resolve()
    git_loopy = args.git_loopy.expanduser().resolve()
    sync_script = skills_repo / "skills/model-scorecard/scripts/sync_skill_headers.py"
    profiles = skills_repo / "skills/model-scorecard/profiles.json"
    sdk_project = git_loopy / "git-loopy/python"
    preview = args.preview or args.mode == "report-only"
    if (not (skills_repo / ".git").exists() or not sync_script.is_file() or not profiles.is_file()
            or not (profiles.parent / "scripts/list_models.py").is_file()):
        parser.error("pass --skills-repo with a git-loopy-skills checkout containing the shared writer, inventory validator and profiles")
    if not (git_loopy / ".git").exists() or not (sdk_project / "pyproject.toml").is_file():
        parser.error("missing git-loopy checkout or git-loopy/python/pyproject.toml; pass --git-loopy")
    if args.main_model == "auto" or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*", args.main_model):
        parser.error("--main-model must be this session's concrete model ID, not auto or an empty setting")
    output = args.output_dir or args.run_dir
    if output is None:
        parser.error("fresh capture requires --output-dir outside the managed targets")
    output = output.expanduser().resolve()
    managed = (skills_repo, git_loopy, scripts.parent)
    if any(output.is_relative_to(target) for target in managed):
        parser.error("staging must be outside the skills checkout, git-loopy checkout and installed skill")
    filenames = ("scorecard.md", "skill-headers.json", "leaderboard.json",
                 "models-copilot.json", "models-git-loopy.json", "working-sets.json", "role-constraints.json")
    if any((output / name).is_symlink() for name in filenames):
        parser.error("staging files must not be symlinks; choose an independent output directory outside managed targets")
    if args.run_dir:
        inputs = args.run_dir.expanduser().resolve()
        if not all((inputs / name).is_file() for name in filenames[2:]):
            parser.error("--run-dir needs leaderboard.json, models-copilot.json, models-git-loopy.json, "
                         "working-sets.json and role-constraints.json")
    else:
        inputs = output
        if any((output / name).exists() for name in filenames):
            parser.error("fresh capture requires a new output directory; use --run-dir to compare existing recorded inputs")
        if not (sdk_project / ".venv/bin/python").is_file() or not shutil.which("uv"):
            parser.error("prepare git-loopy/python/.venv and uv without changing dependency versions or package feeds")
        if not args.browser_evidence:
            parser.error("completed browser verification required; see references/browser-verification.md")
        if not args.role_constraints or not args.role_constraints.is_file():
            parser.error("fresh capture requires --role-constraints with dated runtime access/escalation evidence")
        try:
            browser = json.loads(args.browser_evidence.read_text())
            if browser.get("source") != "browser" or browser.get("status") != "completed":
                raise ValueError("browser observation is incomplete")
        except (OSError, ValueError, AttributeError) as error:
            parser.error(f"completed browser verification required: {error}; see references/browser-verification.md")
    try:
        constraint_data = json.loads((inputs / "role-constraints.json" if args.run_dir
                                      else args.role_constraints).read_text())
        validate_constraints(constraint_data, json.loads(profiles.read_text()), before_inventory=True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.error(f"role constraints not verified: {error}; record current runtime access/escalation rules")
    report = skills_repo / "skills/model-scorecard/references/scorecard.md"
    if report.is_symlink() or not report.resolve().is_relative_to(skills_repo):
        parser.error("scorecard reference escapes the intended checkout")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

    def run(*command):
        subprocess.run([str(value) for value in command], check=True, env=env)

    def helper(name, *options):
        run(sys.executable, "-B", scripts / name, *options)

    projection_started = False
    try:
        output.mkdir(parents=True, exist_ok=True, mode=0o700)
        print(f"run dir: {output}", flush=True)
        if not args.run_dir:
            shutil.copyfile(args.role_constraints, output / "role-constraints.json")
            print("== inventory harnesses (one authenticated observation per harness)", flush=True)
            for harness, filename in (("copilot-cli", "models-copilot.json"), ("sdk", "models-git-loopy.json")):
                run("uv", "run", "--project", sdk_project, "--no-sync", "python",
                    scripts / "list_models.py", "--harness", harness, "--out", output / filename,
                    *(option for path in args.reuse for option in ("--reuse", path)))
            print("== capture leaderboard with completed browser verification", flush=True)
            options = ["--url", args.leaderboard_url] if args.leaderboard_url else []
            helper("capture_leaderboard.py", "--out", output / "leaderboard.json",
                   "--browser-evidence", args.browser_evidence, *options)
            print("== measure working sets", flush=True)
            helper("measure_context.py", "--git-loopy", git_loopy, "--out", output / "working-sets.json")
        print("== score", flush=True)
        helper("score.py", "--run-dir", inputs, "--git-loopy", git_loopy, "--profiles", profiles,
               "--skills-root", skills_repo / "skills", "--main-model", args.main_model,
               "--out", output / "scorecard.md", "--headers-out", output / "skill-headers.json",
               *(["--report-only"] if preview else []))
        print("== synchronize skill headers and agents", flush=True)
        writer = (sys.executable, "-B", sync_script, "--skills-repo", skills_repo)
        proposal = ("--headers", output / "skill-headers.json")
        projection_started = not preview
        run(*writer, *proposal, *([] if preview else ["--write"]))
        if preview:
            print(f"report-only; active picks unchanged; scorecard: {output / 'scorecard.md'}")
            return 0
        print("== effective readback and no-change comparison", flush=True)
        run(*writer, "--check")
        run(*writer, *proposal, "--check")
        try:
            shutil.copyfile(output / "scorecard.md", report)
            if report.read_bytes() != (output / "scorecard.md").read_bytes():
                raise OSError("published report differs from the verified proposal")
        except OSError as error:
            print(f"error: effective picks applied, but scorecard report unapplied: {report}: {error}", file=sys.stderr)
            return 2
        print(f"scorecard: {report}; runtime settings and active sessions unchanged")
        return 0
    except subprocess.CalledProcessError as error:
        if projection_started:
            print("error: catalog projection or readback failed; scorecard publication unapplied. "
                  "Inspect the writer's completed writes and unapplied targets.", file=sys.stderr)
        return error.returncode
    except OSError as error:
        print(f"scorecard failed: {error}; inspect completed writes and unapplied targets before retrying", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
