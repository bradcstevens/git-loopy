#!/usr/bin/env python3
"""Audit or repair git-loopy's fallback from its authenticated pinned harness."""

from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True

from list_models import InventoryGate, load_reuse, observe


FIXTURE = Path("git-loopy/conformance/model-roster.json")
PYTHON = Path("git-loopy/python")
CONFIG = PYTHON / "git_loopy/config.py"
ADR = Path("docs/adr/0019-roster-derived-from-the-pinned-harness.md")


def literal(node):
    """Read only literal mirror maps, never execute a checkout's Config module."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "frozenset":
        if node.keywords or len(node.args) > 1:
            raise ValueError("nonliteral mirror")
        return frozenset(literal(node.args[0])) if node.args else frozenset()
    if isinstance(node, ast.Dict):
        return {literal(k): literal(v) for k, v in zip(node.keys, node.values)}
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [literal(item) for item in node.elts]
    return ast.literal_eval(node)


def mirrors(source: Path, fixture: dict) -> dict:
    names = {
        "MODEL_ROSTER_CLI_VERSION": ("cli_version", lambda value: value),
        "MODEL_REASONING_EFFORTS": ("roster", lambda value: {k: sorted(v) for k, v in value.items()}),
        "MODEL_CONTEXT_TIERS": ("context_tiers", lambda value: {k: sorted(v) for k, v in value.items()}),
    }
    read = {}
    for node in ast.parse((source / CONFIG).read_text()).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        for target in targets:
            if isinstance(target, ast.Name) and target.id in names:
                read[target.id] = literal(node.value)
    differences = {}
    for name, (field, normalize) in names.items():
        expected = normalize(fixture[field])
        actual = normalize(read[name]) if name in read else None
        if actual != expected:
            differences[name] = {"fixture": expected, "python": actual}
    return {"status": "drift" if differences else "consistent", "differences": differences}


def fixture_digest(fixture: dict) -> str:
    return hashlib.sha256(json.dumps(fixture, sort_keys=True).encode()).hexdigest()


def provenance(source: Path, fixture: dict, version: str) -> dict:
    from copilot import __version__ as sdk_version

    text = (source / ADR).read_text()
    records = [
        (heading, body) for heading, body in
        re.findall(r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", text, re.M | re.S)
        if re.search(r"record|refresh", heading, re.I) and not body.lstrip().startswith("**Historical:")
    ]
    heading, record = records[-1] if records else ("", "")
    sdk_stamps = re.findall(r"\bSDK\s+`?([0-9][\w.+-]*)", heading)
    recorded_sdk = sdk_stamps[0] if len(sdk_stamps) == 1 else None
    stamps = re.findall(r'CLI_VERSION\s*=\s*["\'](\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?)', record)
    if not stamps:
        stamps = re.findall(r"\bCLI\s+`?(\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?)", record)
    stamps = sorted(set(stamps))
    fixture_recorded = stamps == [fixture["cli_version"]]
    digests = re.findall(r"^Roster SHA-256: `([^`]+)`", record, re.M)
    roster_recorded = digests == [fixture_digest(fixture)]
    return {
        "path": str(ADR), "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "record": heading or None,
        "sdk_version": sdk_version,
        "recorded_sdk_version": recorded_sdk,
        "recorded_cli_versions": stamps,
        "fixture_stamp_recorded": fixture_recorded,
        "fixture_digest_matches": roster_recorded,
        "observed_stamp_matches_fixture": version == fixture["cli_version"],
        "status": "consistent" if fixture_recorded and roster_recorded and recorded_sdk == sdk_version else "unverified",
    }


async def report(source: Path, saved: dict | None = None) -> dict:
    sys.path.insert(0, str(source / PYTHON))
    from copilot.client import ModelInfo
    from git_loopy.static_route import HarnessModel

    fixture = json.loads((source / FIXTURE).read_text())
    mirror = mirrors(source, fixture)
    observation = await observe("sdk", saved, purpose="roster")
    interpreted = [
        HarnessModel.from_model_info(ModelInfo.from_dict(row))
        for row in observation["raw_models"]
    ]
    models = list({model.model: model for model in interpreted}.values())
    adr_text = (source / ADR).read_text()
    auto_omission = bool(re.search(r"`auto`[^.]*model-dependent", adr_text, re.I))
    unchanged, changed, added, documented = [], {}, [], {}
    for model in sorted(models, key=lambda row: row.model):
        if model.model not in fixture["roster"]:
            added.append(model.model)
            continue
        differences = {}
        for field, before, after in (
            ("efforts", fixture["roster"][model.model], model.efforts),
            ("context_tiers", fixture["context_tiers"].get(model.model, []), model.context_tiers),
        ):
            if set(before) != set(after):
                difference = {"fixture": sorted(before), "observed": sorted(after)}
                if (model.model == "auto" and field == "context_tiers" and not before
                        and set(after) == {"default"} and auto_omission):
                    documented.setdefault("auto", {})[field] = difference
                else:
                    differences[field] = difference
        if differences:
            changed[model.model] = differences
        else:
            unchanged.append(model.model)
    absent = sorted(set(fixture["roster"]) - {model.model for model in models})
    recorded = provenance(source, fixture, observation["cli_version"])
    pin_changed = (not recorded["observed_stamp_matches_fixture"]
                   or recorded["recorded_sdk_version"] not in (None, recorded["sdk_version"]))
    policy = bool(re.search(r"(?:retain\w*|preserv\w*)[^.]*compatibility",
                           adr_text, re.I | re.S))
    compatibility = [name for name in absent
                     if policy and name != "auto" and name not in fixture["context_tiers"]]
    unexplained = sorted(set(absent) - set(compatibility))
    drift = bool(added or changed or unexplained or mirror["differences"]
                 or recorded["status"] != "consistent" or pin_changed)
    return {
        "status": "drift" if drift else "clean", "source_checkout": str(source),
        "source": observation["source"], "harness": observation["harness"],
        "cli_version": observation["cli_version"], "cli_identity": observation["cli_identity"],
        "capture": {
            "captured_at": observation["captured_at"],
            "account": observation["account"],
            "raw_models_sha256": hashlib.sha256(
                json.dumps(observation["raw_models"], sort_keys=True).encode()).hexdigest(),
        },
        "fixture_cli_version": fixture["cli_version"],
        "drift_kind": ("pin-change" if pin_changed else
                       "backend-catalog" if added or changed or unexplained else
                       "local-fallback" if drift else "none"),
        "observed": {model.model: {
            "eligible": model.eligible, "effort_configurable": model.effort_configurable,
            "efforts": sorted(model.efforts), "context_tiers": sorted(model.context_tiers),
        } for model in models},
        "added": added, "changed": changed, "unchanged": unchanged, "absent": absent,
        "documented_differences": documented,
        "unexplained_absent": unexplained,
        "compatibility": {
            "rows": compatibility, "policy_documented": policy,
            "basis": "Absent fallback effort rows without a tier claim, under ADR-0019's retention policy; "
                     "row classification is structural, not a new account observation",
            "establishes_entitlement": False,
        },
        "mirrors": mirror, "provenance": recorded,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["audit", "repair"])
    parser.add_argument("--source", required=True, type=Path, help="Explicit git-loopy source checkout")
    parser.add_argument("--reuse", action="append", default=[], type=Path,
                        help="Reuse a matching authenticated run observation without another models.list")
    parser.add_argument("--apply", action="store_true", help="Apply the repair; otherwise report its plan")
    parser.add_argument("--scope", choices=["project", "global"], action="append",
                        help="One explicit Config write scope")
    parser.add_argument("--project", type=Path, help="Repository whose effective Config is read back")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                        help="Requested model, reasoning_effort or context_tier default")
    parser.add_argument("--route", action="append", default=[], metavar="TYPE=MODEL,EFFORT")
    parser.add_argument("--prepared", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.scope and len(args.scope) != 1:
        raise InventoryGate("ambiguous Config scope; specify exactly one --scope project or global")
    args.scope = args.scope[0] if args.scope else None
    source = args.source.expanduser().resolve()
    for path in (FIXTURE, CONFIG, ADR, PYTHON / "git_loopy/static_route.py"):
        if not (source / path).is_file():
            raise InventoryGate(f"source checkout is incomplete ({path}); pass --source <git-loopy checkout>")
    python = source / PYTHON / ".venv/bin/python"
    if not python.is_file():
        raise InventoryGate("prepared environment missing; prepare git-loopy/python/.venv through "
                            "the configured corporate feed, then retry; audit never installs dependencies")
    if not args.prepared:
        return subprocess.run(
            [str(python), str(Path(__file__).resolve()), *sys.argv[1:], "--prepared"],
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "COPILOT_AUTO_UPDATE": "false"},
        ).returncode
    os.environ["COPILOT_AUTO_UPDATE"] = "false"
    if args.command == "repair":
        from repair import run
        result = asyncio.run(run(source, args))
    else:
        if args.apply or args.scope or args.project or args.set or args.route:
            raise InventoryGate("write/scope options require repair; audit is read-only")
        result = asyncio.run(report(source, load_reuse(args.reuse).get("sdk")))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except InventoryGate as error:
        print(f"roster gate: {error}", file=sys.stderr)
        raise SystemExit(2)
    except ImportError:
        print("roster gate: prepared SDK or git-loopy imports unavailable; repair the existing "
              "git-loopy/python/.venv without upgrading the pin, then retry", file=sys.stderr)
        raise SystemExit(2)
    except Exception:
        print("roster gate: operation unavailable; verify source fixture, literal Python mirrors, provenance, "
              "prepared SDK and authenticated pinned CLI, then retry", file=sys.stderr)
        raise SystemExit(2)
