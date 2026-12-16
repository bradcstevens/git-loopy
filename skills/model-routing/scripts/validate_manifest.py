#!/usr/bin/env python3
"""Validate a set-task-models decision manifest without modifying its targets."""

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BUILTINS = {
    "explore", "task", "general-purpose", "rubber-duck",
    "code-review", "research", "security-review",
}
TASK_TYPES = {"planning", "review", "implementation", "test", "docs", "chore", "bugfix"}
SOURCE_IDS = {"aa", "huggingface", "arena", "benchlm", "llm-stats"}
CONTEXTS = {"default", "long_context"}
SHARED_ROLES = (
    {"copilot:general-purpose", "git_loopy:implementation"},
    {"copilot:code-review", "git_loopy:review"},
)


class InvalidManifest(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidManifest(message)


def object_value(value, label):
    require(isinstance(value, dict), f"{label} must be an object")
    return value


def text(value, label):
    require(isinstance(value, str) and bool(value.strip()), f"{label} must be nonempty text")
    return value


def strings(value, label, *, empty=False):
    require(isinstance(value, list), f"{label} must be an array")
    require(empty or bool(value), f"{label} must not be empty")
    for item in value:
        text(item, label)
    require(len(value) == len(set(value)), f"{label} contains duplicates")
    return set(value)


def timestamp(value, label):
    value = text(value, label)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise InvalidManifest(f"{label} must be an ISO timestamp") from error
    require(parsed.tzinfo is not None, f"{label} must include a timezone")
    return parsed


def fresh(value, label, now):
    observed = timestamp(value, label)
    require(observed <= now + timedelta(minutes=5), f"{label} is in the future")
    require(now - observed <= timedelta(hours=24), f"{label} is stale; refresh the observation")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON key: {key}")
        result[key] = value
    return result


def invalid_constant(value):
    raise InvalidManifest(f"non-finite JSON number: {value}")


def validate(manifest, now):
    root = object_value(manifest, "manifest")
    require(type(root.get("schema_version")) is int and root["schema_version"] == 1,
            "schema_version must be 1")
    inventory = object_value(root.get("inventory"), "inventory")
    text(inventory.get("source"), "inventory.source")
    fresh(inventory.get("observed_at"), "inventory.observed_at", now)
    builtins = strings(inventory.get("builtin_agents"), "inventory.builtin_agents")
    if "routing_version" not in root:
        require(BUILTINS <= builtins, "inventory is missing a required built-in")
    models = object_value(inventory.get("models"), "inventory.models")
    eligible = set()
    for model, raw in models.items():
        text(model, "model ID")
        info = object_value(raw, f"models.{model}")
        require(type(info.get("selectable")) is bool, f"{model}.selectable must be boolean")
        strings(info.get("efforts"), f"{model}.efforts", empty=True)
        tiers = strings(info.get("context_tiers"), f"{model}.context_tiers", empty=True)
        require(tiers <= CONTEXTS, f"{model} has unknown context tiers")
        if info["selectable"] and model != "auto":
            require(bool(tiers), f"{model} is missing observed context capabilities")
            eligible.add(model)
    require(bool(eligible), "inventory has no selectable fixed models")

    sources = object_value(root.get("sources"), "sources")
    require(SOURCE_IDS <= sources.keys(), "attempt all five required source surfaces")
    usable_sources = set()
    for source, raw in sources.items():
        info = object_value(raw, f"sources.{source}")
        url = text(info.get("url"), f"{source}.url")
        require(url.startswith(("https://", "http://")), f"{source}.url must be a web URL")
        text(info.get("notes"), f"{source}.notes")
        fresh(info.get("accessed_at"), f"{source}.accessed_at", now)
        status = text(info.get("status"), f"{source}.status")
        require(status in {"ok", "partial", "blocked"}, f"{source}: invalid status")
        if status != "blocked":
            usable_sources.add(source)

    evidence = object_value(root.get("evidence"), "evidence")
    covered = set()
    for evidence_id, raw in evidence.items():
        text(evidence_id, "evidence ID")
        entry = object_value(raw, f"evidence.{evidence_id}")
        model = text(entry.get("model"), f"{evidence_id}.model")
        source = text(entry.get("source"), f"{evidence_id}.source")
        require(model in eligible, f"{evidence_id} evaluates a model outside the selectable roster")
        require(source in usable_sources, f"{evidence_id} cites an unknown or blocked source")
        kind = text(entry.get("kind"), f"{evidence_id}.kind")
        require(kind in {"evaluation", "summary", "guidance"},
                f"{evidence_id}.kind must be evaluation, summary, or guidance")
        require("lineage" in entry,
                f"{evidence_id}.lineage is required; record the originating experiment or null if unknown")
        if entry["lineage"] is not None:
            text(entry["lineage"], f"{evidence_id}.lineage")
        text(entry.get("finding"), f"{evidence_id}.finding")
        covered.add(model)
    gaps = object_value(root.get("coverage_gaps"), "coverage_gaps")
    for model, reason in gaps.items():
        require(model in eligible, f"coverage gap references a nonselectable model: {model}")
        text(reason, f"coverage_gaps.{model}")
    require(eligible <= covered | gaps.keys(), "some selectable models have neither evidence nor a gap")

    profiles = object_value(root.get("profiles"), "profiles")
    require(bool(profiles), "profiles must not be empty")
    cited_lineages = set()
    for profile_id, raw in profiles.items():
        text(profile_id, "profile ID")
        profile = object_value(raw, f"profiles.{profile_id}")
        model = text(profile.get("model"), f"{profile_id}.model")
        require(model in eligible, f"{profile_id} selects an unavailable or unverified model")
        require("effort" in profile, f"{profile_id}.effort is required (null for no control)")
        effort = profile["effort"]
        allowed = models[model]["efforts"]
        if "routing_version" not in root:
            require((isinstance(effort, str) and effort in allowed) if allowed else effort is None,
                    f"{profile_id} selects unsupported effort")
        context = text(profile.get("context"), f"{profile_id}.context")
        require(context in (CONTEXTS if "routing_version" in root else models[model]["context_tiers"]),
                f"{profile_id} selects unsupported context")
        citations = strings(profile.get("evidence"), f"{profile_id}.evidence")
        for citation in citations:
            require(citation in evidence, f"{profile_id} cites unknown evidence: {citation}")
            entry = evidence[citation]
            if entry["kind"] == "evaluation" and entry["lineage"] is not None:
                cited_lineages.add(entry["lineage"].strip())
        require(any(evidence[citation]["model"] == model for citation in citations),
                f"{profile_id} lacks evidence for its exact model")
        text(profile.get("rationale"), f"{profile_id}.rationale")
        confidence = text(profile.get("confidence"), f"{profile_id}.confidence")
        require(confidence in {"high", "medium", "low"},
                f"{profile_id} has invalid confidence")

    roles = {}
    for namespace, expected in (("copilot", builtins), ("git_loopy", TASK_TYPES)):
        bindings = object_value(root.get(namespace), namespace)
        require(set(bindings) == expected, f"{namespace} must bind every in-scope role, and only those roles")
        for role, profile_id in bindings.items():
            text(profile_id, f"{namespace}.{role}")
            require(profile_id in profiles, f"{namespace}.{role} references an unknown profile")
            roles[f"{namespace}:{role}"] = profile_id
    require(set(roles.values()) == set(profiles), "profiles contains unused decisions")
    require(len(cited_lineages) >= 2,
            "comparison needs two distinct usable evaluation lineages cited by its profiles; "
            "collect and cite an independent experiment, not a mirror or scorecard")

    groups = root.get("equivalence_groups")
    require(isinstance(groups, list), "equivalence_groups must be an array")
    recorded = []
    for group in groups:
        members = strings(group, "equivalence group")
        require(len(members) >= 2, "equivalence groups need at least two roles")
        require(members <= roles.keys(), "equivalence group contains an unknown role")
        require(len({roles[role] for role in members}) == 1,
                "equivalent roles must reference one shared profile")
        recorded.append(members)
    for required in SHARED_ROLES:
        require(any(required <= group for group in recorded), "a required shared role group is missing")
    if "routing_version" in root:
        validate_routing(root, roles, recorded, now)
    return {"status": "valid", "profiles": len(profiles),
            "copilot_builtins": len(builtins), "git_loopy_task_types": len(TASK_TYPES)}


def triple(value):
    return value["model"], value["effort"], value["context"]


def validate_routing(root, roles, groups, now):
    """Additional research contract; legacy manifests keep their original interface."""
    require(root.get("routing_version") == 1, "routing_version must be 1")
    require(root.get("status", "research-complete") == "research-complete" and not root.get("blockers"),
            "blocked research is not an eligible decision; resolve its findings and create a new run")
    require(root.get("target_scope") in {"full", "runtime-only"},
            "target_scope must be full or runtime-only, independently of reviewer selection")
    for source, entry in root["sources"].items():
        require("snapshot_date" in entry, f"{source}.snapshot_date must record the source date or null")
        if entry["snapshot_date"] is not None:
            try:
                date.fromisoformat(entry["snapshot_date"])
            except (TypeError, ValueError):
                raise InvalidManifest(f"{source}.snapshot_date must be an ISO date or null") from None
    for evidence_id, entry in root["evidence"].items():
        if entry["kind"] != "evaluation":
            continue
        measurement = object_value(entry.get("measurement"), f"{evidence_id}.measurement")
        for field in ("variant", "workload", "metric", "unit", "harness", "evaluator", "url", "excerpt"):
            text(measurement.get(field), f"{evidence_id}.measurement.{field}")
        for field in ("effort", "value", "sample_count", "confidence_interval", "estimated"):
            require(field in measurement, f"{evidence_id}.measurement.{field} must be recorded or explicit null")
    current = object_value(root.get("current"), "current")
    require(set(current) == set(roles), "current must record every effective role, including discovered built-ins")
    for role, entry in current.items():
        object_value(entry, f"current.{role}")
        for field in ("model", "context", "source"):
            text(entry.get(field), f"current.{role}.{field}")
        require("effort" in entry, f"current.{role}.effort must be recorded or null")
        fresh(entry.get("observed_at"), f"current.{role}.observed_at", now)
    findings = object_value(root.get("findings"), "findings")
    for field in ("conflicts", "uncertainty", "review_disposition"):
        text(findings.get(field), f"findings.{field}")
    constraints = object_value(root.get("constraints"), "constraints")
    require(set(constraints) == set(roles), "constraints must cover every discovered role exactly")
    permitted = {}
    for role in roles:
        contract = object_value(constraints[role], f"constraints.{role}")
        for field in ("work", "access", "escalation", "context", "context_usage"):
            text(contract.get(field), f"{role}.{field}")
        text(contract.get("diversity_notes"), f"{role}.diversity_notes")
        need = contract.get("need_tokens")
        require(type(need) is int and need >= 0, f"{role}.need_tokens must record prompt need with headroom")
        allowed = contract.get("allowed")
        require(isinstance(allowed, list), f"{role}.allowed must list current permitted triples")
        harness = "copilot-cli" if role.startswith("copilot:") else "sdk"
        observation = root["observations"][harness]
        models = {row["id"]: row for row in observation["models"]}
        permitted[role] = set()
        for choice in allowed:
            object_value(choice, f"{role}.allowed choice")
            model, effort, context = triple(choice)
            capability = models.get(model)
            if not capability or not capability["selectable"]:
                continue
            efforts = capability["efforts"]
            if (effort in efforts if efforts else effort is None) and context in capability["context_tiers"]:
                permitted[role].add((model, effort, context))
    for group in groups:
        require(bool(set.intersection(*(permitted[role] for role in group))),
                "no common choice for " + ", ".join(sorted(group)) +
                "; live eligibility, effort, tier or current role constraints have an empty intersection; "
                "refresh capabilities or resolve the unsatisfied contract")
    for role, binding in roles.items():
        profile = root["profiles"][binding]
        require(triple(profile) in permitted[role],
                f"{role}: selected profile violates live harness capabilities or current role constraints; "
                "select a permitted shared triple")
        harness = "copilot-cli" if role.startswith("copilot:") else "sdk"
        capability = next(row for row in root["observations"][harness]["models"]
                          if row["id"] == profile["model"])
        cap = capability["tier_prompt_caps"].get(profile["context"])
        require(type(cap) is int and cap >= constraints[role]["need_tokens"],
                f"{role}: selected tier prompt capacity cannot fit recorded consumption and headroom; "
                "select a supported sufficient tier or report an unmet need")
        require("diversity" in constraints[role], f"{role}: record applicable diversity or explicit null")
        diversity = constraints[role]["diversity"]
        if diversity is not None:
            object_value(diversity, f"{role}.diversity")
            against = diversity.get("against")
            kind = diversity.get("kind")
            require(against in {"parent", "implementer"} and kind in {"model", "family"},
                    f"{role}: diversity must identify actual parent/implementer and model/family")
            actor = object_value(root.get("actors", {}).get(against), f"actual {against}")
            text(actor.get("source"), f"actual {against}.source")
            fresh(actor.get("observed_at"), f"actual {against}.observed_at", now)
            actual = text(actor.get(kind), f"actual {against}.{kind}")
            selected = profile["model"]
            if kind == "family":
                family = object_value(root.get("model_families", {}).get(selected), f"{selected}.family")
                text(family.get("source"), f"{selected}.family.source")
                selected = text(family.get("family"), f"{selected}.family")
            require(selected.casefold() != actual.casefold(),
                    f"{role}: reviewer diversity conflicts with actual {against}; choose a distinct {kind}")
    mode = root["runtime"].get("context_mode")
    require(mode in {"run-wide", "per-role"}, "runtime.context_mode must record the actual reader")
    if mode == "run-wide":
        tiers = {root["profiles"][binding]["context"] for binding in root["git_loopy"].values()}
        require(len(tiers) == 1, "runtime context is run-wide; per-task tiers have no reader")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--as-of", help="authoritative current ISO timestamp; defaults to the system clock")
    args = parser.parse_args()
    try:
        now = timestamp(args.as_of, "--as-of") if args.as_of else datetime.now(timezone.utc)
        with args.manifest.open(encoding="utf-8") as stream:
            manifest = json.load(stream, object_pairs_hook=unique_object,
                                 parse_constant=invalid_constant)
        result = validate(manifest, now)
    except (OSError, UnicodeError, ValueError) as error:
        print(f"set-task-models: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
