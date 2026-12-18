#!/usr/bin/env python3
"""Score every selectable model@effort 1-100 per role and write the scorecard.

Reads a run directory holding ``leaderboard.json`` (capture_leaderboard.py),
``models-copilot.json`` and ``models-git-loopy.json`` (list_models.py) and
``working-sets.json`` (measure_context.py), plus the skill's ``profiles.json``.
Beside the scorecard it writes ``proposed-skill-headers.json``: candidate picks.
build.sh uses the projection writer to persist effective picks and synchronize
each skill's header and matching agent.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import runpy
import statistics
import sys
import tomllib
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from types import SimpleNamespace

PROJECTION_PATH = Path(__file__).resolve().parent / "sync_skill_headers.py"


@cache
def projection(path: Path):
    return SimpleNamespace(**runpy.run_path(str(path)))


EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_EFFORT_ALIASES = {"non-reasoning": "none"}
_VARIANT_NOISE = {"with", "fallback", "default", "adaptive"}
_PREFIX_VENDORS = {"claude": "Anthropic", "gpt": "OpenAI", "gemini": "Google", "grok": "xAI"}
BENCHMARKS = (
    "terminalBench40", "terminalbenchHard", "scicode", "lcr", "hle", "gpqa", "critpt",
    "gdpvalNormalized", "ifbench", "omniscienceNonHallucination", "tau2", "mmmuPro",
)
# The dataset's current benchmark keys, inside each row's ``scores`` map; older captures
# carried them as flat camelCase fields, which still take precedence.
_SCORE_KEYS = {
    "terminalBench40": "terminalbench-4-0",
    "terminalbenchHard": "terminalbench-hard",
    "scicode": "scicode",
    "lcr": "artificial-analysis-long-context-reasoning",
    "hle": "humanitys-last-exam",
    "gpqa": "gpqa-diamond",
    "critpt": "critpt",
    "gdpvalNormalized": "gdpval-aa-normalized",
    "ifbench": "ifbench",
    "omniscienceNonHallucination": "omniscience-non-hallucination",
    "tau2": "tau2-bench",
    "mmmuPro": "mmmu-pro",
}
END_TO_END_TOKENS = 500
MIN_SAMPLES = 5
FIELD_IDS = {"success", "first_answer", "end_to_end", "token_appetite", "consistency", "throughput"}
DEFAULT_COMPACTION_RATIO = 0.8
BAND_FLOOR_SLOPE = 8.0
BAND_CEILING_SLOPE = 20.0


def roc_weights(count: int) -> list[float]:
    """Rank-order-centroid weights: rank 1 heaviest, summing to 1."""
    return [sum(1 / k for k in range(rank, count + 1)) / count for rank in range(1, count + 1)]


def parse_variant(short_name: str) -> tuple[str, str | None] | None:
    """Split a leaderboard name into (base, effort); ``None`` for unselectable variants."""
    match = re.fullmatch(r"(.+?)(?:\s*\((.+)\))?", short_name.strip())
    if not match:
        return None
    base, variant = match.group(1).strip(), match.group(2)
    if not variant:
        return base, None
    words = [_EFFORT_ALIASES.get(word, word) for word in re.split(r"[\s,]+", variant.lower()) if word]
    efforts = [word for word in words if word in EFFORTS]
    others = [word for word in words if word not in EFFORTS and word not in _VARIANT_NOISE]
    if others or len(efforts) != 1:
        return None
    return base, efforts[0]


def copilot_id(base: str) -> str:
    return base.lower().replace(" ", "-")


def _spread(row: dict) -> float | None:
    logs = []
    for low, high in (
        ("percentile05TimeToFirstTokenSeconds", "percentile95TimeToFirstTokenSeconds"),
        ("percentile05OutputTokensPerSecond", "percentile95OutputTokensPerSecond"),
    ):
        if row.get(low) and row.get(high):
            logs.append(abs(math.log(row[high] / row[low])))
    return statistics.mean(logs) if logs else None


def _metric(row: dict, *keys: str) -> float | None:
    """The first present, non-zero value among ``keys``: the dataset renames fields across captures."""
    for key in keys:
        if row.get(key):
            return row[key]
    return None


def _benchmark(row: dict, name: str) -> float | None:
    value = row.get(name)
    return (row.get("scores") or {}).get(_SCORE_KEYS[name]) if value is None else value


def selectable(model: dict) -> bool:
    return model.get("policy") in ("enabled", "unconfigured") and model.get("selectable", True)


def build_candidates(rows: list[dict], listing: dict) -> list[dict]:
    """Leaderboard variants the harness can select, one per (model id, effort)."""
    models = {model["id"]: model for model in listing["models"] if selectable(model)}
    chosen: dict[tuple[str, str | None], dict] = {}
    for row in rows:
        if row.get("deprecated") or row.get("intelligenceIndex") is None:
            continue
        parsed = parse_variant(row.get("shortName") or "")
        if not parsed:
            continue
        base, effort = parsed
        model = models.get(copilot_id(base))
        if model is None:
            continue
        if model["efforts"] and effort not in model["efforts"]:
            continue
        if not model["efforts"] and effort is not None:
            continue
        cost, out_price = row.get("intelligenceIndexCostPerTask"), row.get("price1mOutputTokens")
        first_answer = _metric(
            row, "medianTimeToFirstAnswerTokenSeconds", "timeToFirstAnswerToken",
            "medianTimeToFirstTokenSeconds", "timeToFirstToken",
        )
        throughput = _metric(row, "medianOutputTokensPerSecond", "outputSpeed")
        end_to_end = _metric(row, "medianEndToEndResponseTimeSeconds")
        proxies = ["token_appetite"]
        if not _metric(row, "medianTimeToFirstAnswerTokenSeconds", "timeToFirstAnswerToken"):
            proxies.append("first_answer")
        if end_to_end is None and first_answer and throughput:
            end_to_end = first_answer + END_TO_END_TOKENS / throughput
            proxies.append("end_to_end")
        candidate = {
            "id": model["id"],
            "effort": effort,
            "vendor": row.get("modelCreatorName") or _PREFIX_VENDORS.get(model["id"].split("-")[0], "?"),
            "aa": row.get("shortName"),
            "ii": row["intelligenceIndex"],
            "ii_estimated": bool(row.get("intelligenceIndexIsEstimated")),
            "first_answer": first_answer,
            "end_to_end": end_to_end,
            "token_appetite": cost / out_price * 1e6 if cost and out_price else None,
            "consistency": _spread(row),
            "throughput": throughput,
            "benchmarks": {name: value for name in BENCHMARKS if (value := _benchmark(row, name)) is not None},
            "default_cap": model["default_cap"],
            "long_cap": model["long_cap"],
            "proxies": proxies,
            "conditions": row.get("measurementConditions"),
        }
        key = (candidate["id"], effort)
        filled = sum(value is not None for value in candidate.values())
        if key not in chosen or filled > sum(v is not None for v in chosen[key].values()):
            chosen[key] = candidate
    return list(chosen.values())


class Scale:
    """Maps a metric onto 0..1 across a candidate pool; a missing value is neutral."""

    def __init__(self, values, *, log: bool, lower_better: bool):
        present = [self._t(v, log) for v in values if v is not None]
        self.log, self.lower_better = log, lower_better
        self.low, self.high = (min(present), max(present)) if present else (0.0, 0.0)

    @staticmethod
    def _t(value: float, log: bool) -> float:
        return math.log(max(value, 1e-3)) if log else value

    def __call__(self, value) -> float:
        if value is None or self.high == self.low:
            return 0.5
        unit = (self._t(value, self.log) - self.low) / (self.high - self.low)
        unit = min(1.0, max(0.0, unit))
        return 1.0 - unit if self.lower_better else unit


def build_scales(pool: list[dict]) -> dict[str, Scale]:
    scales = {
        "first_answer": Scale([c["first_answer"] for c in pool], log=True, lower_better=True),
        "end_to_end": Scale([c["end_to_end"] for c in pool], log=True, lower_better=True),
        "token_appetite": Scale([c["token_appetite"] for c in pool], log=True, lower_better=True),
        "consistency": Scale([c["consistency"] for c in pool], log=False, lower_better=True),
        "throughput": Scale([c["throughput"] for c in pool], log=True, lower_better=False),
        "ii": Scale([c["ii"] for c in pool], log=False, lower_better=False),
    }
    for name in BENCHMARKS:
        scales[name] = Scale([c["benchmarks"].get(name) for c in pool], log=False, lower_better=False)
    return scales


def band_fit(ii: float, band: list[float]) -> float:
    floor, ceiling = band
    if ii < floor:
        return max(0.0, 1 - (floor - ii) / BAND_FLOOR_SLOPE)
    if ii > ceiling:
        return max(0.5, 1 - (ii - ceiling) / BAND_CEILING_SLOPE)
    return 1.0


def success(candidate: dict, role: dict, scales: dict[str, Scale]) -> float:
    present = [scales[name](candidate["benchmarks"][name]) for name in role["benchmarks"] if name in candidate["benchmarks"]]
    strength = statistics.mean(present) if present else scales["ii"](candidate["ii"])
    return band_fit(candidate["ii"], role["band"]) * strength


def score(candidate: dict, role: dict, scales: dict[str, Scale], fields: list[str]) -> tuple[int, dict]:
    parts = {
        field: success(candidate, role, scales) if field == "success" else scales[field](candidate[field])
        for field in fields
    }
    total = sum(weight * parts[field] for field, weight in zip(fields, roc_weights(len(fields))))
    return max(1, min(100, round(100 * total))), parts


def evidence_bounds(candidate: dict, role: dict, fields: list[str], parts: dict) -> tuple[list[float], list[str]]:
    """Sensitivity bounds for unknown/proxy fields, not statistical confidence intervals."""
    low, high, limitations = 0.0, 0.0, []
    for field, weight in zip(fields, roc_weights(len(fields))):
        unknown = False
        if field == "success":
            missing = set(role["benchmarks"]) - candidate["benchmarks"].keys()
            if missing:
                limitations.append("missing benchmarks: " + ", ".join(sorted(missing)) + "; II proxy")
                unknown = True
            if candidate["ii_estimated"]:
                limitations.append("II estimated")
                unknown = True
        elif candidate[field] is None:
            limitations.append(f"missing {field}; neutral, not zero")
            unknown = True
        elif field in candidate["proxies"]:
            limitations.append(f"{field} proxy")
            unknown = True
        low += weight * (0 if unknown else parts[field])
        high += weight * (1 if unknown else parts[field])
    return [100 * low, 100 * high], limitations


def choose(ranked: list[dict], incumbent: dict | None) -> tuple[dict, str]:
    best = ranked[0]
    if not incumbent:
        return best, "selected highest qualifying role fit; no recorded incumbent"
    current = next((c for c in ranked if c["id"] == incumbent["model"]
                    and c["effort"] == incumbent.get("effort")), None)
    if current is None:
        return best, "replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints"
    if current is best:
        return current, "retained qualifying incumbent: highest role fit"
    overlaps = best["bounds"][0] <= current["bounds"][1]
    incomparable = best["conditions"] != current["conditions"]
    if best["score"] == current["score"] or overlaps or incomparable:
        return current, ("retained qualifying incumbent: inconclusive difference "
                         "(equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions)")
    return best, "replaced qualifying incumbent: higher role fit beyond missing/proxy evidence bounds"


def in_band(candidate: dict, role: dict) -> bool:
    floor, ceiling = role["band"]
    return floor <= candidate["ii"] <= ceiling


def rank(role: dict, pool: list[dict], scales, fields, blocked_vendor: str | None) -> list[dict]:
    fields = role.get("priorities", fields)
    if set(fields) != FIELD_IDS or len(fields) != len(FIELD_IDS):
        raise SystemExit("each role's priorities must contain every scoring field exactly once")
    ranked = []
    for candidate in pool:
        if candidate["ii"] < role["band"][0]:
            continue
        if candidate["effort"] in role.get("exclude_efforts", []):
            continue
        if blocked_vendor and candidate["vendor"] == blocked_vendor:
            continue
        value, parts = score(candidate, role, scales, fields)
        bounds, limitations = evidence_bounds(candidate, role, fields, parts)
        ranked.append({**candidate, "score": value, "parts": parts, "in_band": in_band(candidate, role),
                       "bounds": bounds, "limitations": limitations})
    ranked.sort(key=lambda c: (not c["in_band"], -c["score"], c["end_to_end"] or math.inf, c["id"]))
    return ranked


def fit_tier(need: int, default_cap: int | None, long_cap: int | None, ratio: float | None) -> tuple[str, int | None]:
    """Use the projection writer's context rule."""
    return projection(PROJECTION_PATH).fit_tier(need, default_cap, long_cap, ratio)


def context_size(tokens: int) -> str:
    """A prompt cap as a skill header writes it: whole millions as ``1M``, otherwise thousands as ``272K``."""
    return projection(PROJECTION_PATH).context_size(tokens)


def context_choice(role: dict, pick: dict, working_set: dict | None, ratio: float | None) -> dict:
    if working_set and working_set["n"] >= MIN_SAMPLES:
        need, source = working_set["p95"], f"p95 of {working_set['n']} runs"
    else:
        need, source = role["working_set_k"] * 1000, "profile estimate"
    if role["context"] == "fit":
        tier, cap = fit_tier(need, pick["default_cap"], pick["long_cap"], ratio)
    else:
        tier, cap = "default", pick["default_cap"]
    return {"tier": tier, "cap": cap, "need": need, "source": source}


def vendor_of(model_id: str | None, pools: list[list[dict]]) -> str | None:
    if not model_id:
        return None
    for pool in pools:
        for candidate in pool:
            if candidate["id"] == model_id:
                return candidate["vendor"]
    return _PREFIX_VENDORS.get(model_id.split("-")[0])


def validate_constraints(constraints: dict, profiles: dict, *, before_inventory=False) -> None:
    observed = datetime.fromisoformat(constraints["captured_at"])
    age = (datetime.now(timezone.utc) - observed).total_seconds()
    if (constraints["schema_version"] != 1 or not constraints["source"].strip()
            or not 0 <= age <= 86400):
        raise ValueError("record dated runtime access/escalation constraints within 24 hours")
    for role_id in profiles["roles"]:
        if before_inventory and role_id == "copilot:task" and role_id not in constraints["roles"]:
            continue
        allowed = constraints["roles"][role_id]["allowed"]
        if not isinstance(allowed, list) or not all(
            set(choice) == {"model", "effort", "context"}
            and isinstance(choice["model"], str) and choice["model"]
            and (choice["effort"] is None or choice["effort"] in EFFORTS)
            and choice["context"] in ("default", "long_context") for choice in allowed
        ):
            raise ValueError(f"{role_id}: allowed must contain exact model/effort/context triples")


def recommend(profiles: dict, pools: dict[str, list[dict]], working_sets: dict, main_model: str | None,
              incumbents: dict | None = None, constraints: dict | None = None) -> dict:
    if profiles.get("quality_requirement") != "band_floor":
        raise SystemExit("profiles.json quality_requirement must use the existing role band_floor")
    fields = [field["id"] for field in profiles["fields"]]
    unknown = set(fields) - FIELD_IDS
    if unknown or len(set(fields)) != len(fields):
        raise SystemExit(f"profiles.json fields must be distinct ids from {sorted(FIELD_IDS)}; got {fields}")
    needs_main = [r for r, role in profiles["roles"].items() if role.get("distinct_vendor_from") == "main"]
    main_vendor = vendor_of(main_model, list(pools.values()))
    if needs_main and not main_vendor:
        raise SystemExit(
            f"{', '.join(needs_main)} must avoid the main model's vendor, but the vendor of main model "
            f"{main_model!r} is unknown; pass a concrete model id with --main-model"
        )
    ratio = (working_sets.get("compaction") or {}).get("ratio")
    picks: dict[str, dict] = {}
    pending = dict(profiles["roles"])
    while pending:
        progressed = False
        for role_id, role in list(pending.items()):
            dependency = role.get("distinct_vendor_from")
            if dependency and dependency != "main" and dependency not in picks:
                continue
            blocked = (
                main_vendor if dependency == "main"
                else picks[dependency]["pick"]["vendor"] if dependency else None
            )
            allowed = constraints["roles"][role_id]["allowed"] if constraints else None
            eligible = [
                candidate for candidate in pools[role["harness"]]
                if candidate["ii"] >= role["band"][0]
                and candidate["effort"] not in role.get("exclude_efforts", [])
                and (not blocked or candidate["vendor"] != blocked)
                and (allowed is None or {"model": candidate["id"], "effort": candidate["effort"],
                                        "context": context_choice(
                                            role, candidate, working_sets.get("roles", {}).get(role_id), ratio
                                        )["tier"]} in allowed)
            ]
            ranked = rank(role, eligible, build_scales(eligible), fields, blocked)
            if not ranked:
                raise SystemExit(f"{role_id}: no qualifying candidate after harness, role, effort, "
                                 "diversity and minimum quality constraints; refresh evidence or review policy")
            pick, reason = choose(ranked, (incumbents or {}).get(role_id))
            alternatives = [c for c in ranked if c is not pick]
            picks[role_id] = {
                "pick": pick,
                "runner_up": alternatives[0] if alternatives else None,
                "top": [pick, *alternatives[:2]],
                "eligible": ranked,
                "reason": reason,
                "blocked_vendor": blocked,
                "context": context_choice(role, pick, working_sets.get("roles", {}).get(role_id), ratio),
                "excluded": [
                    f"{c['id']} {c['effort'] or 'n/a'}: below role quality floor {role['band'][0]}"
                    for c in pools[role["harness"]] if c["ii"] < role["band"][0]
                ],
            }
            del pending[role_id]
            progressed = True
        if not progressed:
            raise SystemExit(f"unresolvable distinct_vendor_from cycle: {sorted(pending)}")
    return picks


def recommend_skills(profiles: dict, picks: dict, working_sets: dict, listing: dict,
                     incumbents: dict | None = None) -> dict:
    """Each skill's header: its role's pick, with context fitted to the skill's own runs, else its role's.

    A skill runs in a Copilot CLI session, which chooses its own context tier, so every skill takes
    the fit rule whatever its role's context policy.
    """
    ratio = (working_sets.get("compaction") or {}).get("ratio")
    models = {model["id"]: model for model in listing["models"] if selectable(model)}
    measured = working_sets.get("skills") or {}
    headers = {}
    for name, role_id in profiles.get("skills", {}).items():
        if role_id not in picks:
            raise SystemExit(f"skill {name}: unknown role {role_id!r}")
        result = picks[role_id]
        common = [c for c in result["eligible"] if c["id"] in models and (
            c["effort"] in models[c["id"]]["efforts"]
            if models[c["id"]]["efforts"] else c["effort"] is None)]
        if not common:
            raise SystemExit(f"skill {name}: no qualifying candidate common to {role_id} and copilot")
        incumbent = (incumbents or {}).get(name)
        if incumbent:
            pick, reason = choose(common, incumbent)
        else:
            pick = result["pick"] if result["pick"] in common else common[0]
            reason = result["reason"] if pick is result["pick"] else "selected qualifying alternative supported by both harnesses"
        model = models[pick["id"]]
        own = measured.get(name)
        if own and own["n"] >= MIN_SAMPLES:
            need, source = own["p95"], f"p95 of {own['n']} /{name} runs"
        else:
            need, source = result["context"]["need"], f"{role_id} {result['context']['source']}"
        tier, cap = fit_tier(need, model["default_cap"], model["long_cap"], ratio)
        if not cap:
            raise SystemExit(f"skill {name}: copilot lists no prompt cap for {pick['id']}")
        headers[name] = {
            "role": role_id, "model": pick["id"], "effort": pick["effort"], "context": context_size(cap),
            "tier": tier, "cap": cap, "need": need, "need_source": source, "score": pick["score"],
            "reason": reason,
        }
    return headers


def current_headers(root: Path) -> dict[str, str]:
    """Each skill's present ``model effort context`` header under ``root``, keyed by its directory name."""
    now: dict[str, str] = {}
    for skill_md in sorted(root.rglob("SKILL.md")):
        if "node_modules" in skill_md.parts:
            continue
        try:
            lines = skill_md.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        if not lines or lines[0] != "---":
            continue
        values: dict[str, str] = {}
        for line in lines[1:]:
            if line == "---":
                break
            key, separator, value = line.partition(":")
            if separator and not line[:1].isspace():
                values[key.strip()] = value.strip().strip("'\"")
        now[skill_md.parent.name] = " ".join(values[k] for k in ("model", "effort", "context") if values.get(k)) or "—"
    return now


def headers_document(skills: dict, listing: dict, meta: dict) -> dict:
    """The machine-readable picks projected into each skill header and named agent."""
    return {
        "schema_version": 1,
        "generated": meta["generated"],
        "compaction_ratio": meta["ratio"],
        "models": {
            model["id"]: {key: model[key] for key in ("efforts", "default_cap", "long_cap")}
            for model in listing["models"] if selectable(model)
        },
        "skills": {
            name: {key: entry[key] for key in ("role", "model", "effort", "context", "tier", "need", "need_source")}
            for name, entry in sorted(skills.items())
        },
    }


def _skip_string(text: str, start: int) -> int:
    """Index just past the JSON string literal that opens at ``start``."""
    index = start + 1
    while index < len(text) and text[index] != '"':
        index += 2 if text[index] == "\\" else 1
    return index + 1


def _jsonc_to_json(text: str) -> str:
    """Drop comments and trailing commas outside strings, as Copilot's settings.json allows."""
    kept, index = [], 0
    while index < len(text):
        if text[index] == '"':
            end = _skip_string(text, index)
            kept.append(text[index:end])
            index = end
        elif text.startswith("//", index):
            newline = text.find("\n", index)
            index = len(text) if newline < 0 else newline
        elif text.startswith("/*", index):
            close = text.find("*/", index + 2)
            index = len(text) if close < 0 else close + 2
        else:
            kept.append(text[index])
            index += 1
    cleaned, result, index = "".join(kept), [], 0
    while index < len(cleaned):
        if cleaned[index] == '"':
            end = _skip_string(cleaned, index)
            result.append(cleaned[index:end])
            index = end
            continue
        if not (cleaned[index] == "," and cleaned[index + 1 :].lstrip()[:1] in ("}", "]")):
            result.append(cleaned[index])
        index += 1
    return "".join(result)


def current_settings(settings_path: Path, git_loopy: Path | None) -> tuple[str | None, dict, dict]:
    """The main model, each role's configured (model, effort, tier), and the files read."""
    now: dict[str, str] = {}
    sources: dict[str, str] = {}
    main_model = None
    try:
        settings = json.loads(_jsonc_to_json(settings_path.read_text()))
    except (OSError, json.JSONDecodeError) as error:
        print(f"note: Copilot settings unreadable at {settings_path}: {error}", file=sys.stderr)
        settings = None
    if isinstance(settings, dict):
        main_model = settings.get("model")
        sources["copilot"] = str(settings_path)
        for agent, value in (settings.get("subagents") or {}).get("agents", {}).items():
            now[f"copilot:{agent}"] = f"{value.get('model')} {value.get('effortLevel') or ''} {value.get('contextTier') or ''}".strip()
    candidates = [git_loopy / "git-loopy" / "config.toml"] if git_loopy else []
    candidates.append(Path("~/.config/git-loopy/config.toml").expanduser())
    for path in candidates:
        if path.is_file():
            config = tomllib.loads(path.read_text())
            tier = config.get("context_tier", "")
            sources["git-loopy"] = str(path)
            for task_type, route in (config.get("routing") or {}).items():
                if isinstance(route, dict) and "model" in route:
                    now[f"git-loopy:{task_type}"] = f"{route['model']} {route.get('effort', '')} {tier}".strip()
            break
    return main_model, now, sources


def _k(tokens: int | None) -> str:
    return f"{round(tokens / 1000)}K" if tokens else "?"


def _pair(candidate: dict | None) -> str:
    if not candidate:
        return "—"
    return f"`{candidate['id']}` {candidate['effort'] or 'n/a'} ({candidate['score']})"


def _row(role_id: str, result: dict, now: dict) -> str:
    pick, context = result["pick"], result["context"]
    flags = []
    if not pick["in_band"]:
        flags.append("outside band")
    if pick["ii_estimated"]:
        flags.append("II estimated")
    ii = f"{pick['ii']:.1f}" + (f" ({', '.join(flags)})" if flags else "")
    return (
        f"| {role_id.split(':', 1)[1]} | `{pick['id']}` | {pick['effort'] or 'n/a'} | "
        f"{_k(context['cap'])} {context['tier']} | {pick['score']} | {ii} | "
        f"{_pair(result['runner_up'])} | {now.get(role_id, '—')} |"
    )


def render(profiles: dict, picks: dict, meta: dict, now: dict, skills: dict | None = None, skill_now: dict | None = None) -> str:
    header = "| {} | Model | Effort | Context | Score | II | Runner-up | Now |\n|---|---|---|---|---|---|---|---|"
    copilot_rows = [_row(r, picks[r], now) for r in profiles["roles"] if r.startswith("copilot:")]
    loopy_rows = [_row(r, picks[r], now) for r in profiles["roles"] if r.startswith("git-loopy:")]
    sdlc_rows = []
    for entry in profiles["sdlc"]:
        result = picks[entry["role"]]
        pick = result["pick"]
        sdlc_rows.append(
            f"| {entry['task']} | {entry['what']} | {entry['role']} | `{pick['id']}` | "
            f"{pick['effort'] or 'n/a'} | {_k(result['context']['cap'])} {result['context']['tier']} | {pick['score']} |"
        )
    skill_rows = [
        f"| {name} | {entry['role']} | `{entry['model']}` | {entry['effort']} | {entry['context']} {entry['tier']} | "
        f"{entry['score']} | {_k(entry['need'])} ({entry['need_source']}) | {(skill_now or {}).get(name, '—')} |"
        for name, entry in sorted((skills or {}).items())
    ]
    evidence_rows = []
    for role_id, role in profiles["roles"].items():
        result = picks[role_id]
        context = result["context"]
        top = "; ".join(
            f"`{c['id']}` {c['effort'] or 'n/a'} {c['score']} "
            f"(evidence bounds {c['bounds'][0]:.1f}–{c['bounds'][1]:.1f}; "
            f"{'outside band; ' if not c['in_band'] else ''}"
            f"{'; '.join(c['limitations']) or 'complete listed metrics'})" for c in result["top"])
        blocked = f"; excludes {result['blocked_vendor']}" if result["blocked_vendor"] else ""
        priorities = ", ".join(f"{field} {weight:.1%}" for field, weight in
                               zip(role["priorities"], roc_weights(len(role["priorities"]))))
        conditions = {json.dumps(c["conditions"], sort_keys=True) for c in result["eligible"]}
        comparison = (" recorded measurement conditions differ; comparisons are provisional."
                      if len(conditions) > 1 else "")
        evidence_rows.append(
            f"| {role_id} | {role['band'][0]}–{role['band'][1]} | {', '.join(role['benchmarks'])} | "
            f"{_k(context['need'])} ({context['source']}) | {top}{blocked} | "
            f"{role['why']} Priorities: {priorities}. {result['reason']}.{comparison} |"
        )
    gaps = meta["gaps"]
    unmet = [
        f"- {role_id}: {_k(result['context']['need'])} needed; {_k(result['context']['cap'])} supported."
        for role_id, result in picks.items()
        if result["context"]["cap"] and result["context"]["need"] > result["context"]["cap"]
    ]
    unmet.extend(
        f"- {name}: {_k(entry['need'])} needed; {_k(entry['cap'])} supported ({entry['need_source']})."
        for name, entry in sorted((skills or {}).items())
        if entry["need"] > entry["cap"]
    )
    lines = [
        "# Model scorecard",
        "",
        f"Generated {meta['generated']} by `/model-scorecard`; regenerate rather than edit.",
        f"Leaderboard: {meta['page']}, captured {meta['captured']}: {meta['current_models']} current models; "
        f"completed browser verification; {meta['rows_matched']} distinct visible rows matched the dataset with 0 conflicts.",
        f"Harnesses: installed `copilot` {meta['copilot_version']} (subagents) and git-loopy's SDK CLI "
        f"{meta['sdk_version']} (task types). Compaction triggers at {meta['ratio']} of the window.",
        f"Working-set observation: {meta.get('working_set_captured_at') or 'undated recorded input'}; "
        "per-row sources distinguish local measurements from profile estimates.",
        f"Recorded role constraints: {meta.get('role_constraints', 'not supplied')}.",
        f"Inventory observations: {meta.get('inventory_observations', 'see recorded run')}; "
        "recorded provenance checked, not live reauthentication.",
        "",
        "**Score** is 1–100 fit for the role, weighted by its own priorities (rank-order centroid); "
        "minimum quality is the existing role band floor, not a threshold fitted to today's leaderboard.",
        "**Context** is the prompt cap the recommended tier gives that model. **II** is the Intelligence Index.",
        "",
        "## Copilot built-in subagents",
        "",
        "Apply with `/subagents`, or `subagents.agents.<agent>` in `~/.copilot/settings.json`: "
        "`model`, `effortLevel`, `contextTier`. "
        f"**Now** reads `{meta.get('now_sources', {}).get('copilot', 'nothing')}`; "
        f"rubber-duck avoids the vendor of the main session model, `{meta.get('main_model')}`.",
        "",
        header.format("Agent"),
        *copilot_rows,
        "",
        "## git-loopy task types",
        "",
        "Apply with `[routing.<type>]` `model` and `effort` in git-loopy's `config.toml`. "
        "`context_tier` is run-level (ADR-0017), so Context shows each model's default-tier cap. "
        f"**Now** reads `{meta.get('now_sources', {}).get('git-loopy', 'nothing')}`.",
        "",
        header.format("Task type"),
        *loopy_rows,
        "",
        "## SDLC task types",
        "",
        "Each common software-lifecycle task maps to the role whose work it is; its row repeats that role's pick.",
        "",
        "| Task | Covers | Role | Model | Effort | Context | Score |",
        "|---|---|---|---|---|---|---|",
        *sdlc_rows,
        "",
        "## Skills",
        "",
        "Each git-loopy-skills skill uses its role's qualifying candidates intersected with installed-CLI support, "
        "retains its own qualifying incumbent on inconclusive evidence, and names its pick in `SKILL.md` as `model`, "
        "`effort` and `context`, the settings to choose in `/model` before running it. The scorecard build "
        "automatically synchronizes these headers and same-named agents; **Now** records the pre-application "
        f"header. Context fits the skill's own p95 main-session working set once it has {MIN_SAMPLES} local "
        f"runs, else its role's. **Now** reads each header under `{meta.get('skills_root', 'nothing')}`.",
        "",
        "| Skill | Role | Model | Effort | Context | Score | Working set | Now |",
        "|---|---|---|---|---|---|---|---|",
        *skill_rows,
        "",
        "## Evidence per role",
        "",
        "| Role | II band | Benchmarks | Working set | Top three | Why |",
        "|---|---|---|---|---|---|",
        *evidence_rows,
        "",
        "## Method",
        "",
        "- **Candidates**: each current leaderboard variant whose name maps to a model id and effort the role's "
        "harness lists; git-loopy roles skip `max`, which git-loopy keeps as its retry rung.",
        "- **Task-fit success** = band fit × mean of the role's benchmarks, normalised across the eligible pool. "
        f"Band fit is 1 inside the band, falls to 0 at {BAND_FLOOR_SLOPE:g} points below the floor, and to 0.5 at "
        f"{BAND_CEILING_SLOPE:g} points above the ceiling. Below-floor candidates cannot qualify. "
        "Prefer in-band candidates before weighted fit; identify above-band alternatives explicitly.",
        "- **Speed fields** are normalised across the qualifying role pool on a log scale; a missing value scores 0.5.",
        "- **Context**: a subagent keeps the default tier unless its p95 working set passes the compaction "
        "trigger, then takes `long_context`. git-loopy roles use the default tier. A skill takes the subagent "
        "rule, because the Copilot CLI session that runs it chooses its own tier.",
        "- Public leaderboard evidence is not local measured performance. Workloads, harnesses and "
        "measurement conditions can be incomparable; latency is a ranking proxy, not local agent-turn seconds.",
        "- Missing metrics are neutral (0.5), not zero. Evidence bounds vary missing, estimated and proxy "
        "contributions over 0–1; these are sensitivity bounds, not measured success rates or statistical "
        "confidence intervals. Equal rounded fit, overlapping bounds or differing recorded measurement "
        "conditions retain a qualifying incumbent. An ineligible incumbent is never retained.",
        "- A scorecard is single-source comparison input, not an application-ready multi-lineage routing decision.",
        "",
        "## Coverage gaps",
        "",
        *(f"- {role}: {reason}." for role, result in picks.items()
          for reason in result.get("excluded", [])),
        f"- Retired on the leaderboard, so unscored: {', '.join(gaps['retired']) or 'none'}.",
        f"- Not on the leaderboard: {', '.join(gaps['absent']) or 'none'}.",
        "",
        "## Unmet prompt demand",
        "",
        *(unmet or ["- None."]),
        "",
        "## Skill change reasons",
        "",
        *(f"- /{name}: {entry['reason']}." for name, entry in sorted((skills or {}).items())),
        "",
        "## Unapplied changes",
        "",
        "- Built-in subagent and git-loopy runtime settings remain recommendations; no settings or active session changed.",
        ("- Report-only: all proposed skill headers, matching agents and effective picks remain unapplied."
         if meta.get("report_only") else
         "- Catalog picks require successful shared-writer projection and effective readback by build.sh."),
    ]
    return "\n".join(lines) + "\n"


def coverage(listings: list[dict], pools: list[list[dict]], rows: list[dict]) -> dict:
    scored = {candidate["id"] for pool in pools for candidate in pool}
    listed = {model["id"] for listing in listings for model in listing["models"] if selectable(model)}
    retired = set()
    for row in rows:
        parsed = parse_variant(row.get("shortName") or "")
        if parsed and row.get("deprecated"):
            retired.add(copilot_id(parsed[0]))
    unscored = listed - scored
    return {"retired": sorted(unscored & retired), "absent": sorted(unscored - retired)}


def main() -> int:
    global PROJECTION_PATH
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--profiles", type=Path, default=Path(__file__).resolve().parents[1] / "profiles.json")
    parser.add_argument(
        "--settings",
        type=Path,
        default=Path(os.environ.get("COPILOT_HOME", "~/.copilot")).expanduser() / "settings.json",
    )
    parser.add_argument("--main-model", required=True, help="concrete main-session model ID, not a persisted default")
    parser.add_argument("--git-loopy", type=Path, help="git-loopy checkout whose config.toml shows current routes")
    parser.add_argument(
        "--skills-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="directory of skills whose SKILL.md headers the Skills table's Now column reads",
    )
    parser.add_argument("--headers-out", type=Path, help="candidate picks; defaults to proposed-skill-headers.json beside --out")
    parser.add_argument("--report-only", action="store_true", help="label all catalog proposals as unapplied")
    args = parser.parse_args()
    PROJECTION_PATH = args.skills_root / "model-scorecard/scripts/sync_skill_headers.py"
    headers_out = args.headers_out or args.out.with_name("proposed-skill-headers.json")
    active = args.skills_root / "model-scorecard/references/skill-headers.json"
    if active.resolve() in (headers_out.resolve(), args.out.resolve()):
        parser.error("active picks belong to sync_skill_headers.py; use build.sh to apply the scorecard")
    managed = [args.skills_root.resolve().parent, Path(__file__).resolve().parents[1]]
    if args.git_loopy:
        managed.append(args.git_loopy.resolve())
    protected = {args.settings.expanduser().resolve(), Path("~/.config/git-loopy/config.toml").expanduser().resolve()}
    for output in (args.out, headers_out):
        if (output.is_symlink() or output.resolve() in protected
                or any(output.resolve().is_relative_to(target) for target in managed)):
            parser.error("scorecard and proposed sizing outputs must stay outside managed targets")
    if args.out.resolve() == headers_out.resolve():
        parser.error("scorecard and proposed sizing need distinct output paths")

    load = lambda name: json.loads((args.run_dir / name).read_text())
    profiles, leaderboard = json.loads(args.profiles.read_text()), load("leaderboard.json")
    try:
        verifier = runpy.run_path(str(Path(__file__).with_name("capture_leaderboard.py")))
        verification = verifier["verify_recorded"](leaderboard)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        print(f"capture not verified: {error}", file=sys.stderr)
        return 2
    listings = {"copilot-cli": load("models-copilot.json"), "git-loopy": load("models-git-loopy.json")}
    inventory = runpy.run_path(str(args.skills_root / "model-scorecard/scripts/list_models.py"))
    try:
        for harness, listing in listings.items():
            identity, account = listing["cli_identity"], listing["account"]
            if (not identity.get("path") or not re.fullmatch(r"[a-f0-9]{64}", identity.get("sha256", ""))
                    or account.get("authenticated") is not True
                    or not re.fullmatch(r"[a-f0-9]{64}", account.get("fingerprint", ""))
                    or not listing["cli_version"]):
                raise ValueError(f"{harness}: missing recorded CLI or authenticated account provenance")
            inventory["validate_reuse"](listing, "sdk" if harness == "git-loopy" else harness,
                                        identity, listing["cli_version"], account)
    except (inventory["InventoryGate"], ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"inventory not verified: {error}; recapture the required harness", file=sys.stderr)
        return 2
    working_sets = load("working-sets.json")
    installed = listings["copilot-cli"]
    if installed["builtin_discovery"]["status"] == "recorded" and "task" not in installed["builtin_agents"]:
        profiles["roles"].pop("copilot:task", None)
        for entry in profiles["sdlc"]:
            if entry["role"] == "copilot:task":
                entry["role"] = "copilot:general-purpose"
    try:
        constraints = load("role-constraints.json")
        validate_constraints(constraints, profiles)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"role constraints not verified: {error}; record current role-constraints.json "
              "from runtime access and escalation rules", file=sys.stderr)
        return 2
    pools = {harness: build_candidates(leaderboard["models"], listing) for harness, listing in listings.items()}
    _, now, now_sources = current_settings(args.settings, args.git_loopy)
    main_model = args.main_model
    saved = json.loads(active.read_text()).get("skills", {}) if active.is_file() else {}
    incumbents = {}
    for role_id in profiles["roles"]:
        values = {tuple((entry["model"], entry["effort"])) for entry in saved.values()
                  if entry.get("role") == role_id}
        if len(values) == 1:
            model, effort = values.pop()
            incumbents[role_id] = {"model": model, "effort": effort}
        if role_id in now:
            values = now[role_id].split()
            incumbents[role_id] = {"model": values[0], "effort": values[1] if len(values) > 1 else None}
    picks = recommend(profiles, pools, working_sets, main_model, incumbents, constraints)
    skills = recommend_skills(profiles, picks, working_sets, listings["copilot-cli"], saved)

    for role_id, result in picks.items():
        pick, context = result["pick"], result["context"]
        listing = next(m for m in listings[profiles["roles"][role_id]["harness"]]["models"] if m["id"] == pick["id"])
        assert pick["effort"] is None or pick["effort"] in listing["efforts"], role_id
        assert context["tier"] == "default" or listing["long_cap"], role_id
        assert 1 <= pick["score"] <= 100, role_id

    meta = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "page": leaderboard["page"],
        "captured": leaderboard["captured_at"],
        "current_models": sum(not row.get("deprecated") for row in leaderboard["models"]),
        "rows_matched": verification["rows_matched"],
        "copilot_version": listings["copilot-cli"]["cli_version"],
        "sdk_version": listings["git-loopy"]["cli_version"],
        "ratio": (working_sets.get("compaction") or {}).get("ratio") or DEFAULT_COMPACTION_RATIO,
        "gaps": coverage(list(listings.values()), list(pools.values()), leaderboard["models"]),
        "now_sources": {key: value.replace(str(Path.home()), "~") for key, value in now_sources.items()},
        "main_model": main_model,
        "skills_root": str(args.skills_root).replace(str(Path.home()), "~"),
        "report_only": args.report_only,
        "working_set_captured_at": working_sets.get("captured_at"),
        "role_constraints": f"{constraints['source']} ({constraints['captured_at']})",
        "inventory_observations": "; ".join(
            f"{harness} {listing['captured_at']}" for harness, listing in listings.items()
        ) + ("; distinct recorded accounts, not interchangeable"
             if listings["copilot-cli"]["account"] != listings["git-loopy"]["account"] else ""),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    headers_out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(profiles, picks, meta, now, skills, current_headers(args.skills_root)), encoding="utf-8")
    headers_out.write_text(
        json.dumps(headers_document(skills, listings["copilot-cli"], meta), indent=2) + "\n", encoding="utf-8"
    )
    summary = {
        role_id: f"{r['pick']['id']} {r['pick']['effort'] or 'n/a'} {_k(r['context']['cap'])} {r['context']['tier']} score {r['pick']['score']}"
        for role_id, r in picks.items()
    }
    print(json.dumps(summary, indent=1))
    print(f"skill headers: {len(skills)} skills in {headers_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
