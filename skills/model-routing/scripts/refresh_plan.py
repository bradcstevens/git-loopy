"""Turn a prepared comparison into the ordinary research input for runtime-only refresh."""

import hashlib
import json
import math

from validate_manifest import SHARED_ROLES, TASK_TYPES, fresh, measured_defaults, require, triple


def findings(comparison):
    evidence: dict[str, dict] = {}
    gaps = {}
    for model, entry in comparison["models"].items():
        if entry.get("gap"):
            gaps[model] = entry["gap"]
        for result in entry["results"]:
            source = result["source"]
            item: dict
            if source == "github":
                item = {"kind": "guidance", "lineage": None, "finding": f"GitHub task area: {result['task']}"}
            else:
                value = result["value"]
                if type(value) not in (int, float) or not math.isfinite(value):
                    continue
                metric = result["metric"]
                detail = f"{result['variant']}: {metric} {value:g} {result['unit']}"
                measurement = {
                    **result, "workload": metric, "evaluator": source,
                    "harness": result.get("harness", "Artificial Analysis public evaluation"),
                    "url": comparison["sources"][source]["url"], "excerpt": detail,
                    "sample_count": None, "confidence_interval": None, "estimated": result.get("estimated"),
                }
                item = {"kind": "evaluation", "lineage": f"{source}:{metric}",
                        "measurement": measurement, "finding": detail}
            evidence[f"result-{len(evidence)}"] = {"model": model, "source": source, **item}
    return evidence, gaps


def resolve(groups, options, families, recipe, preferred_tier, run_defaults):
    """Intersect equivalent jobs, then fit one git-loopy tier and the sourced vendor separations."""
    pairs = [("git_loopy:" + a, "git_loopy:" + b) for a, b in recipe["distinct_vendors"]]
    groups = sorted(groups, key=lambda group: -sum(a in group or b in group for a, b in pairs))
    for tier in dict.fromkeys((preferred_tier, "default", "long_context")):
        if tier not in run_defaults:
            continue
        choices = []
        for group in groups:
            common = set.intersection(*(set(options[role]) for role in group))
            if any(role.startswith("git_loopy:") for role in group):
                common = {choice for choice in common if choice[2] == tier}
            # Only vendor constraints remain between groups; keep the best joint rank per vendor.
            vendors: dict[str, tuple] = {}
            for choice in sorted(common, key=lambda c: (sum(options[r][c] for r in group), c[0], c[1] or "", c[2])):
                vendors.setdefault(families[choice[0]]["vendor"].casefold(), choice)
            choices.append(list(vendors.values()))
        if not all(choices):
            continue

        def assign(index, selected):
            if index == len(groups):
                return selected
            for choice in choices[index]:
                proposed = {**selected, **dict.fromkeys(groups[index], choice)}
                if any(a in proposed and b in proposed and
                       families[proposed[a][0]]["vendor"].casefold() == families[proposed[b][0]]["vendor"].casefold()
                       for a, b in pairs):
                    continue
                answer = assign(index + 1, proposed)
                if answer:
                    return answer
            return None

        result = assign(0, {})
        if result:
            return result
    raise ValueError("no common supported routing plan; check the run-wide default, shared tier and vendor constraints")


def plan(run, contract, read, now):
    require(set(contract) <= {"runtime", "actors"} and "runtime" in contract,
            "--from-refresh takes the inspected runtime contract and optional current actors, not a saved decision")
    card = run / "scorecard"
    comparison = read(card / "comparison.json")
    require(comparison["schema_version"] == 1, "unrecognized comparison; prepare a new preview")
    for name in ("models-copilot.json", "models-git-loopy.json", "leaderboard.json",
                 "role-constraints.json", "working-sets.json"):
        require(hashlib.sha256((card / name).read_bytes()).hexdigest() == comparison["inputs"][name],
                f"comparison input changed: {name}; prepare a new preview")
    policy = read(card / "role-constraints.json")
    fresh(policy["captured_at"], "role constraints", now)
    before = read(run / "runtime-before.json")
    fresh(before["observed_at"], "runtime baseline", now)
    runtime = contract["runtime"]
    recipe = runtime["static_recipe"]
    actors = contract.get("actors", policy.get("actors", {}))
    require(actors["parent"]["model"] == comparison["main_model"], "actual parent changed; prepare a new preview")
    observations = {"copilot-cli": read(card / "models-copilot.json"), "sdk": read(card / "models-git-loopy.json")}
    models = {h: {m["id"]: m for m in listing["models"] if m["selectable"]}
              for h, listing in observations.items()}
    roles = {key.replace("git-loopy:", "git_loopy:"): value for key, value in comparison["roles"].items()}
    expected = {"copilot:" + key for key in observations["copilot-cli"]["builtin_agents"]}
    expected.update("git_loopy:" + key for key in TASK_TYPES)
    require(set(roles) == expected, "comparison must cover all installed built-ins and all seven task types")
    evidence, gaps = findings(comparison)
    defaults = measured_defaults(observations["sdk"], evidence)
    winners = {tier: {k: v for k, v in rows[0].items() if k != "ref"} for tier, rows in defaults.items()}
    require(winners and winners == comparison.get("run_defaults"),
            "missing or inconsistent run-wide default; prepare a new scorecard preview")
    current, contracts, families = {}, {}, {}
    options: dict[str, dict[tuple, int]] = {}
    for role, ranked in roles.items():
        namespace, key = role.split(":")
        loopy = namespace == "git_loopy"
        harness = "sdk" if loopy else "copilot-cli"
        rule = policy["roles"][role.replace("git_loopy:", "git-loopy:")]
        current[role] = {**before["sessions" if loopy else "copilot"][key],
                         "source": "Effective project and installed readers", "observed_at": before["observed_at"]}
        context = ranked["context"]
        need = math.ceil(context["need"] / comparison["compaction_ratio"])
        against = {"rubber-duck": "parent", "code-review": "implementer", "review": "implementer"}.get(key)
        contracts[role] = {
            "work": rule["work"], "access": rule["access"] if isinstance(rule["access"], str)
            else json.dumps(rule["access"], sort_keys=True),
            "allowed": rule["allowed"], "escalation": policy["source"],
            "context": "Run-wide tier" if loopy else "Per-agent tier",
            "context_usage": f"{context['source']} plus compaction headroom", "need_tokens": need,
            "diversity": {"against": against, "kind": "family"} if against else None,
            "diversity_notes": f"Independent of {against}" if against else "Apply the recorded role and recipe rules.",
        }
        allowed = {triple(t) for t in rule["allowed"]}
        options[role] = {}
        for candidate in ranked["candidates"]:
            model, effort, vendor = candidate["id"], candidate["effort"], candidate["vendor"]
            capability = models[harness].get(model)
            if not capability or effort not in (capability["efforts"] or [None]) or not vendor or vendor == "?":
                continue
            if loopy and (effort is None or effort in recipe["reserved_efforts"]
                          or model in recipe["excluded_models"][key]):
                continue
            if against and vendor.casefold() == actors[against]["family"].casefold():
                continue
            families[model] = {"vendor": vendor, "family": vendor, "source": "Public model creator or listed vendor"}
            for tier in dict.fromkeys((context["tier"], "default", "long_context")):
                choice = model, effort, tier
                if candidate["ii"] is None and choice != triple(current[role]):
                    continue
                if choice in allowed and capability["tier_prompt_caps"].get(tier, 0) >= need:
                    options[role][choice] = len(options[role])
        require(options[role], f"{role}: no supported measured choice or safe incumbent fits current constraints")

    shared = [sorted(group) for group in SHARED_ROLES]
    groups = shared + [[role] for role in roles if not any(role in group for group in shared)]
    selected = resolve(groups, options, families, recipe, before["sessions"]["implementation"]["context"], winners)
    current["run_default"] = {**before["defaults"], "source": "Unlabeled session arguments from git-loopy readers",
                              "observed_at": before["observed_at"]}
    bindings: dict[str, dict[str, str]] = {"copilot": {}, "git_loopy": {}}
    profiles = {}
    for group in groups:
        model, effort, tier = selected[group[0]]
        name = group[0].replace(":", "-")
        citations = [ref for ref, row in evidence.items() if row["model"] == model and
                     (row["kind"] == "guidance" or row["measurement"]["effort"] == effort)]
        reasons = []
        for role in group:
            namespace, key = role.split(":")
            bindings[namespace][key] = name
            candidate = next(c for c in roles[role]["candidates"] if (c["id"], c["effort"]) == (model, effort))
            reasons.append(f"{role}: fit {candidate['score'] or 'unscored'}; {', '.join(candidate['limitations'])}")
        retained = all(triple(current[r]) == selected[r] for r in group)
        require(retained or any(evidence[ref]["kind"] == "evaluation" for ref in citations),
                f"{name}: no exact-effort evaluation for a changed route")
        profiles[name] = {"model": model, "effort": effort, "context": tier, "evidence": citations,
                          "rationale": ("Retain" if retained else "Select") + " compatible choice. " + "; ".join(reasons),
                          "confidence": "medium" if citations else "low", "retained": retained}
    blocked = [key for key, value in comparison["sources"].items() if value["status"] == "blocked"]
    return {
        "schema_version": 1, "routing_version": 2, "target_scope": "runtime-only", **bindings,
        "observations": observations, "profiles": profiles, "constraints": contracts, "current": current,
        "actors": actors, "model_families": families, "runtime": runtime, "equivalence_groups": shared,
        "sources": comparison["sources"], "coverage_gaps": gaps, "evidence": evidence,
        "review": {"status": "not-requested"}, "findings": {
            "conflicts": f"Excluded conflicting rows: {comparison['browser']['conflicts']}. "
                         "Shared roles use common supported triples; Static constraints take precedence over rankings.",
            "uncertainty": f"Unavailable sources: {', '.join(blocked) or 'none'}. Public results are role proxies, "
                           "not local performance. Guidance and mirrored scores are not independent measurements.",
            "review_disposition": "No blind review requested.",
        },
    }
