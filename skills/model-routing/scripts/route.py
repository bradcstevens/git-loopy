#!/usr/bin/env python3
"""Compose recorded research, optional reconciled review and guarded application."""

import argparse
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True

from research import read
from validate_manifest import InvalidManifest, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--scope", choices=["full", "runtime-only"], required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--skills-repo", type=Path, required=True)
    parser.add_argument("--copilot-home", type=Path, required=True)
    parser.add_argument("--config-home", type=Path, required=True)
    parser.add_argument("--runtime-python", type=Path, required=True)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--actors", type=Path)
    parser.add_argument("--blind", action="store_true")
    parser.add_argument("--reconciliation", type=Path, help="Original-evidence judgments for each reviewed profile")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    scripts = Path(__file__).parent

    def command(name, *flags):
        result = subprocess.run([sys.executable, "-B", str(scripts / name), *map(str, flags)])
        if result.returncode:
            raise InvalidManifest(f"{name} stopped (exit {result.returncode}); no narrower fallback; "
                                  "inspect the private run and replay apply only after resolving the gate")

    try:
        require(read(args.input).get("target_scope") == args.scope,
                "recorded input and authorized scope differ; do not narrow or widen the run")
        require(args.blind == (args.reconciliation is not None),
                "ordinary blind composition requires --reconciliation with original-evidence judgments; "
                "use research-only --blind, reconcile and apply for interactive review")
        if args.reconciliation:
            read(args.reconciliation)
        for path in (args.source, args.skills_repo, args.copilot_home, args.config_home):
            require(path.expanduser().is_dir(), f"resolve target before research: {path}")
        require(args.runtime_python.expanduser().is_file(), "resolve the prepared --runtime-python")
        command("research.py", "research-only", "--input", args.input, "--run-dir", args.run_dir,
                "--source", args.source, "--skills-repo", args.skills_repo,
                *(["--blind"] if args.blind else []))
        if args.blind:
            command("research.py", "reconcile", "--input", args.reconciliation, "--run-dir", args.run_dir)
        extra = []
        if args.scope == "full":
            extra += ["--skills-repo", args.skills_repo]
        for key in ("project", "actors"):
            if getattr(args, key):
                extra += ["--" + key, getattr(args, key)]
        if args.write:
            extra += ["--write"]
        command("apply.py", args.run_dir, "--scope", args.scope, "--source", args.source,
                "--copilot-home", args.copilot_home, "--config-home", args.config_home,
                "--runtime-python", args.runtime_python, *extra)
        return 0
    except (OSError, ValueError, TypeError, AttributeError, InvalidManifest) as error:
        print(f"model-routing: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
