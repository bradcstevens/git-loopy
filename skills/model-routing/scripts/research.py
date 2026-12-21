#!/usr/bin/env python3
"""Save a private research-only routing decision from recorded external inputs."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

sys.dont_write_bytecode = True

from list_models import InventoryGate, validate_reuse
import reviewer
import blind
from validate_manifest import (
    DEFAULT_SCOPES, InvalidManifest, fresh, invalid_constant, object_value, require,
    run_default_candidates, text, unique_object, validate,
)

SOURCE_FILES = tuple(f"git-loopy/python/git_loopy/{name}.py"
                     for name in ("config", "cli", "session", "agent_profiles"))


def read(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream, object_pairs_hook=unique_object, parse_constant=invalid_constant)


def run_default_profile(decision):
    candidates = run_default_candidates(decision)
    best = candidates[0]
    refs = {best["model"]: best["ref"]}
    for row in candidates:
        if len(refs) == 3:
            break
        if decision["evidence"][row["ref"]].get("public_summary"):
            refs.setdefault(row["model"], row["ref"])
    return {
        **{key: best[key] for key in ("model", "effort", "context")},
        "evidence": list(refs.values()), "confidence": "medium",
        "rationale": f"Highest measured Artificial Analysis Intelligence Index ({best['ii']:g}) "
                     f"among SDK pairs at the shared tier ({best['ref']}); "
                     "a general capability proxy, independent of task bands and escalation.",
        "review_task": "Assess the strongest measured general-purpose configuration for work without a task route. "
                       "Compare Intelligence Index results at the exact tested efforts.",
    }


def prepare(data, source, catalog, now):
    decision = copy.deepcopy(object_value(data, "research input"))
    require(decision.get("routing_version") in (1, 2), "routing_version must be 1 or 2")
    require(decision.get("target_scope") in {"full", "runtime-only"},
            "target_scope must be full or runtime-only")
    require(decision.get("review") == {"status": "not-requested"},
            "ordinary research requires review.status not-requested; reviewer operations are separate")
    runtime = object_value(decision.get("runtime"), "runtime")
    fresh(runtime["observed_at"], "runtime.observed_at", now)
    text(runtime.get("notes"), "runtime.notes")
    source_files = object_value(runtime.get("source_files"), "runtime.source_files")
    require(set(SOURCE_FILES) <= source_files.keys(),
            "runtime.source_files must record all required runtime readers")
    for relative, expected in source_files.items():
        path = (source / relative).resolve()
        require(not Path(relative).is_absolute() and path.is_relative_to(source),
                "runtime source evidence must use relative paths within --source")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        require(expected == actual, f"runtime contract changed: {relative}; inspect and record current constraints")
    observations = object_value(decision.get("observations"), "observations")
    require(set(observations) == {"copilot-cli", "sdk"},
            "record separate copilot-cli and sdk observations")
    models: dict[str, dict] = {}
    for harness, observation in observations.items():
        observation = validate_reuse(observation, harness, observation["cli_identity"], observation["cli_version"],
                                     observation["account"])
        observations[harness] = observation
        require(observation["account"]["authenticated"] is True, f"{harness}: authentication evidence missing")
        for model in observation["models"]:
            previous = models.setdefault(model["id"], {
                "selectable": False, "efforts": [], "context_tiers": [],
            })
            if model["selectable"]:
                previous["selectable"] = True
                previous["efforts"] = sorted(set(previous["efforts"]) | set(model["efforts"]))
                previous["context_tiers"] = sorted(set(previous["context_tiers"]) | set(model["context_tiers"]))
    installed = observations["copilot-cli"]
    require(installed["builtin_discovery"]["status"] == "recorded" and installed["builtin_agents"],
            "copilot-cli: supply explicit installed built-in evidence with --builtin-agents")
    decision["inventory"] = {
        "source": "Per-harness authenticated observations; union for evidence coverage only",
        "observed_at": min(row["captured_at"] for row in observations.values()),
        "builtin_agents": installed["builtin_agents"], "models": models,
    }
    covered = {entry["model"] for entry in decision["evidence"].values()}
    gaps = decision.setdefault("coverage_gaps", {})
    for model, capability in models.items():
        if capability["selectable"] and model not in covered:
            gaps.setdefault(model, "No exact public observation recovered for this listed ID.")
    decision["checkouts"] = {"git_loopy": str(source), "skills": str(catalog)}
    decision["created_at"] = now.isoformat()
    try:
        if decision["routing_version"] == 2:
            require("run_default" not in decision["profiles"], "research derives the run-wide default from evidence")
            decision["profiles"]["run_default"] = run_default_profile(decision)
        validate(decision, now)
        decision["catalog_bindings"] = {}
        if decision["target_scope"] == "full":
            role_map = read(catalog / "skills/model-scorecard/profiles.json")["skills"]
            decision["catalog_roles"] = role_map
            cli_models = {row["id"]: row for row in installed["models"]}
            for name, role in role_map.items():
                namespace, _, role_name = role.replace("git-loopy:", "git_loopy:").partition(":")
                require(namespace in {"copilot", "git_loopy"} and role_name in decision[namespace],
                        f"catalog skill {name}: unresolved role {role}; refresh role bindings")
                binding = decision[namespace][role_name]
                profile = decision["profiles"][binding]
                model = cli_models.get(profile["model"])
                require(model is not None and model["selectable"] and profile["context"] in model["context_tiers"] and (
                    profile["effort"] in model["efforts"] if model["efforts"]
                    else profile["effort"] is None
                ), f"catalog skill {name}: profile is not selectable in the installed CLI; "
                   "choose a supported catalog profile or explicitly select runtime-only scope")
                decision["catalog_bindings"][name] = binding
    except InvalidManifest as error:
        decision["status"] = "blocked"
        decision["blockers"] = [str(error)]
    else:
        decision["status"] = "research-complete"
    return decision


def report(decision):
    lines = ["# Routing research", "", "Research only. No targets changed; not an application authorization.", "",
             f"Scope: {decision['target_scope']}; review: {decision['review']['status']}", "",
             "| Role | Current model / effort / tier | Proposed model / effort / tier | Confidence | Reason |",
             "| --- | --- | --- | --- | --- |"]
    if decision.get("blockers"):
        lines[2:2] = ["BLOCKED: " + "; ".join(decision["blockers"]), ""]
    def cell(value):
        return str(value).replace("|", "\\|").replace("\n", " ")
    def triple(value):
        return " / ".join(cell(value[key]) for key in ("model", "effort", "context"))
    if decision["routing_version"] == 2 and "run_default" in decision["profiles"] and not decision.get("blockers"):
        profile = decision["profiles"]["run_default"]
        for scope in DEFAULT_SCOPES:
            current = decision["current"]["run_default"][scope]
            lines.append(f"| git-loopy run-wide default ({scope}) | {triple(current)} | {triple(profile)} | "
                         f"{profile['confidence']} | {cell(profile['rationale'])} |")
    for namespace in ("copilot", "git_loopy"):
        for role, binding in sorted(decision[namespace].items()):
            key = f"{namespace}:{role}"
            profile = decision["profiles"][binding]
            lines.append(f"| {key} | {triple(decision['current'][key])} | {triple(profile)} | "
                         f"{profile['confidence']} | {cell(profile['rationale'])} |")
    listed, unresolved = [], []
    for harness, observation in decision["observations"].items():
        for model in observation["models"]:
            label = f"- {harness}: {model['id']}"
            if model.get("policy_issue"):
                unresolved.append(f"{label}: {model['policy_issue']}")
            elif model.get("policy_omitted") and model["selectable"]:
                listed.append(f"{label}: policy omitted")
    if listed:
        lines.extend(["", "## Eligible by authenticated listing, not an explicit policy grant", *listed])
    if unresolved:
        lines.extend(["", "## Unverified policy (excluded)", *unresolved])
    lines.extend(["", "## Model coverage", "",
                  "| Model | Available in | Public measurements | Guidance |",
                  "| --- | --- | --- | --- |"])
    for name, model in sorted(decision["inventory"]["models"].items()):
        if not model["selectable"]:
            continue
        harnesses = [label for label, listing in sorted(decision["observations"].items())
                     if any(row["id"] == name and row["selectable"] for row in listing["models"])]
        measured, guidance = set(), set()
        for result in decision["evidence"].values():
            if result["model"] != name:
                continue
            if result["kind"] == "evaluation":
                measured.add(f"{result['source']}: {result['finding']}")
            elif result["kind"] == "guidance":
                guidance.add(result["finding"])
        lines.append(f"| {cell(name)} | {', '.join(harnesses)} | {cell('; '.join(sorted(measured)) or 'Unscored')} "
                     f"| {cell('; '.join(sorted(guidance)) or 'None')} |")
    lines.extend(["", "## Coverage gaps"])
    lines.extend(f"- {cell(model)}: {cell(gap)}" for model, gap in sorted(decision["coverage_gaps"].items()))
    if not decision["coverage_gaps"]:
        lines.append("No uncovered selectable candidates recorded; see evidence limitations.")
    for key, finding in decision["findings"].items():
        lines.extend(["", f"## {cell(key)}", cell(finding)])
    if decision.get("catalog_bindings"):
        lines.extend(["", "## Proposed catalog bindings", "", "| Skill | Profile |", "| --- | --- |"])
        lines.extend(f"| {cell(name)} | {cell(profile)} |"
                     for name, profile in sorted(decision["catalog_bindings"].items()))
    return "\n".join(lines) + "\n"


def outside_git(path):
    probe = path
    while not probe.exists():
        probe = probe.parent
    result = subprocess.run(["git", "-C", str(probe), "rev-parse", "--show-toplevel"],
                            capture_output=True, text=True)
    require(result.returncode != 0, "private run directory must be outside source control")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["research-only", "reconcile"])
    parser.add_argument("--input", type=Path, required=True, help="Recorded research or reconciliation JSON")
    parser.add_argument("--run-dir", type=Path, required=True, help="Private run outside Git; new for research")
    parser.add_argument("--source", type=Path, help="Explicit git-loopy source checkout")
    parser.add_argument("--skills-repo", type=Path, help="Explicit target skills catalog checkout")
    parser.add_argument("--from-refresh", type=Path, help="Use a prepared comparison and --input runtime contract")
    parser.add_argument("--blind", action="store_true", help="Request billable blind review")
    args = parser.parse_args()
    try:
        if args.command == "reconcile":
            require(not args.blind and args.source is None and args.skills_repo is None and not args.from_refresh,
                    "reconcile uses the frozen run only; no new research or paid review")
            run = args.run_dir.expanduser().absolute()
            outside_git(run)
            decision = blind.reconcile(run, read(args.input), datetime.now(timezone.utc))
            rendered = report(decision)
            # Keep the initial report as evidence; publish the final report with the decision.
            blind.save(run, "findings.md", rendered)
            blind.save(run, "decision.json", decision)
            print(json.dumps({"status": decision["status"], "run_dir": str(run), "targets_changed": False}))
            return 0
        if args.blind:
            settings = reviewer.readiness()
        require(args.source is not None and args.skills_repo is not None,
                "resolve --source and --skills-repo before research")
        source, catalog = args.source.expanduser().resolve(), args.skills_repo.expanduser().resolve()
        for relative in SOURCE_FILES:
            require((source / relative).is_file(),
                    f"source checkout missing {relative}; resolve --source before research")
        require((catalog / "skills/model-scorecard/profiles.json").is_file(),
                "skills checkout missing profiles.json; resolve --skills-repo before research")
        now = datetime.now(timezone.utc)
        data = read(args.input)
        if args.from_refresh:
            from refresh_plan import plan

            require(not args.blind, "use the full public review input for an explicitly requested blind review")
            outside_git(args.from_refresh)
            data = plan(args.from_refresh, data, read, now)
        decision = prepare(data, source, catalog, now)
        if args.blind:
            require(decision["status"] == "research-complete",
                    "blind review requires an eligible independent proposal; resolve blocked research first: "
                    + "; ".join(decision.get("blockers", [])))
            jobs = blind.preflight(decision, settings[2])
            decision["review_requested"] = True
            decision["review"] = {"status": "pending"}
        rendered = report(decision)
        run = args.run_dir.expanduser().absolute()
        require(not run.exists() and not run.is_symlink(), "run directory already exists; choose a new private run")
        require(not any(run.resolve().is_relative_to(target) for target in (source, catalog)),
                "private run directory must be outside managed checkouts")
        outside_git(run.parent)
        run.mkdir(mode=0o700, parents=True)
        if args.blind:
            proposal_raw = blind.save(run, "proposal.json", decision)
            blind.save(run, "proposal-findings.md", rendered)
            count = len(jobs)
            print(f"Blind research-only: {count} billable request{'s' if count != 1 else ''}, "
                  "one per distinct profile. "
                  "Reviewer probabilities are not task success rates.", flush=True)
            blind.review(run, proposal_raw, jobs, settings)
            print(json.dumps({"status": "awaiting-reconciliation", "run_dir": str(run),
                              "targets_changed": False}))
            return 0
        for name, content in (
            ("decision.json", json.dumps(decision, indent=2, allow_nan=False) + "\n"),
            ("findings.md", rendered),
        ):
            with os.fdopen(os.open(run / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
                stream.write(content)
    except (reviewer.Problem, InvalidManifest, InventoryGate, OSError, ValueError, KeyError, TypeError) as error:
        print(f"model-routing: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"status": decision["status"], "run_dir": str(run), "targets_changed": False}))
    if decision["status"] == "blocked":
        print("model-routing: " + "; ".join(decision["blockers"]), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
