"""Rank the run-wide Config pair independently of task and subagent recommendations."""

import math


def ranked_defaults(sdk_models, measurements):
    """Return measured Intelligence Index variants for each supported SDK tier."""
    admitted = {m["id"]: m for m in sdk_models if m["selectable"]}
    tiers = {}
    for model, result in measurements:
        capability = admitted.get(model)
        effort, score = result.get("effort"), result.get("value")
        if (not capability or effort not in capability["efforts"]
                or result.get("source") != "aa" or result.get("metric") != "Artificial Analysis Intelligence Index"
                or result.get("unit") != "index" or result.get("estimated") is not False
                or type(score) not in (int, float) or not math.isfinite(score)):
            continue
        for tier in capability["context_tiers"]:
            if capability["tier_prompt_caps"].get(tier, 0) > 0:
                choice = {"model": model, "effort": effort, "context": tier, "ii": score}
                if "ref" in result:
                    choice["ref"] = result["ref"]
                tiers.setdefault(tier, []).append(choice)
    for rows in tiers.values():
        rows.sort(key=lambda row: (-row["ii"], row["model"], row["effort"]))
    return tiers
