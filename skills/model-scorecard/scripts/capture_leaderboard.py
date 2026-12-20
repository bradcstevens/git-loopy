#!/usr/bin/env python3
"""Collect public model measurements with optional browser spot checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

DEFAULT_URL = "https://huggingface.co/spaces/ArtificialAnalysis/LLM-Performance-Leaderboard"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko)"
AA_URL = "https://artificialanalysis.ai/embed/llm-leaderboard"
SWE_URL = "https://www.swebench.com/"
GUIDANCE_URL = "https://docs.github.com/en/copilot/reference/ai-models/model-comparison"
_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)
_IFRAME = re.compile(r'<iframe[^>]*\bsrc="([^"]+)"', re.I)
_DOLLAR_NUMBER = re.compile(r"\$+(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)")


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def has_dataset(html: str) -> bool:
    return "self.__next_f.push" in html and "intelligenceIndex" in html


def resolve_dataset_page(url: str, get=fetch, depth: int = 4) -> tuple[str, str]:
    """Follow nested iframes from ``url`` to the page that embeds the dataset."""
    for _ in range(depth):
        html = get(url)
        if has_dataset(html):
            return url, html
        match = _IFRAME.search(html)
        if not match:
            break
        nested = urljoin(url, match.group(1))
        if urlsplit(url).scheme == "https" and urlsplit(nested).scheme != "https":
            raise ValueError("invalid public leaderboard frame")
        url = nested
    raise RuntimeError(f"no leaderboard dataset found at or below {url}")


def _clean(value):
    if isinstance(value, str):
        if value == "$undefined":
            return None
        match = _DOLLAR_NUMBER.fullmatch(value)
        if match:
            return float(match.group(1))
    return value


def parse_models(html: str) -> list[dict]:
    """Decode the page's flight payload and return its model rows."""
    payload = "".join(json.loads(f'"{chunk}"') for chunk in _CHUNK.findall(html))
    anchor = payload.find('"intelligenceIndex"')
    if anchor < 0:
        raise RuntimeError("payload carries no intelligenceIndex field")
    decoder = json.JSONDecoder()
    position = payload.rfind("[{", 0, anchor)
    while position >= 0:
        try:
            rows, _ = decoder.raw_decode(payload, position)
        except json.JSONDecodeError:
            rows = None
        if (
            isinstance(rows, list)
            and rows
            and isinstance(rows[0], dict)
            and "intelligenceIndex" in rows[0]
        ):
            models = [{key: _clean(value) for key, value in row.items()} for row in rows
                      if isinstance(row, dict) and isinstance(row.get("shortName"), str) and row["shortName"].strip()]
            if models:
                return models
        position = payload.rfind("[{", 0, position)
    raise RuntimeError("could not locate the model array in the payload")


def _half_up(value: float) -> int:
    return math.floor(value + 0.5)


def expected_tokens(row: dict) -> list[str]:
    """The cell texts the leaderboard table renders for ``row``."""
    tokens = []
    if row.get("intelligenceIndex") is not None:
        tokens.append(str(_half_up(row["intelligenceIndex"])))
    if row.get("intelligenceIndexCostPerTask") is not None:
        tokens.append(f"${row['intelligenceIndexCostPerTask']:.2f}")
    throughput = row.get("medianOutputTokensPerSecond", row.get("outputSpeed"))
    if throughput is not None:
        tokens.append(str(_half_up(throughput)))
    first_token = row.get("medianTimeToFirstTokenSeconds", row.get("timeToFirstToken"))
    if first_token is not None:
        tokens.append(f"{first_token:.2f}")
    if row.get("medianEndToEndResponseTimeSeconds") is not None:
        tokens.append(f"{row['medianEndToEndResponseTimeSeconds']:.2f}")
    if row.get("intelligenceIndexTimePerTask"):
        tokens.append(f"{row['intelligenceIndexTimePerTask'] / 60:.1f}")
    if row.get("timeToFirstAnswerToken") is not None:
        tokens.append(f"{row['timeToFirstAnswerToken']:.2f}")
    return tokens


def visible_matches(model: dict, cells: list[str]) -> bool:
    # The embed now shows minutes/task and first answer, not throughput and first token.
    compact = len(cells) == 4 or (len(cells) > 4 and re.fullmatch(r"[\d.]+[kmb]", cells[4].strip(), re.I))
    if compact and model.get("intelligenceIndexTimePerTask") is not None:
        fields = ("intelligenceIndex", "intelligenceIndexCostPerTask",
                  "intelligenceIndexTimePerTask", "timeToFirstAnswerToken")
        if not all(model.get(key) is not None for key in fields):
            return False
        precision = 4 if re.fullmatch(r"\$\d+\.\d{4}", cells[1]) else 2
        return cells[:4] == [
            str(_half_up(model["intelligenceIndex"])),
            f"${model['intelligenceIndexCostPerTask']:.{precision}f}",
            f"{model['intelligenceIndexTimePerTask'] / 60:.1f}",
            f"{model['timeToFirstAnswerToken']:.2f}",
        ]
    expected = expected_tokens(model)
    return len(expected) >= 3 and not (Counter(expected) - Counter(cells))


class _TableRows(HTMLParser):
    """Keep text fragments within their own cells, including the model's separate variant span."""

    def __init__(self):
        super().__init__()
        self.rows: list[list[list[str]]] = []
        self._in_table = False
        self._row = None
        self._cell = None
        self._skip = None

    def handle_starttag(self, tag, attrs):
        if self._skip:
            return
        if tag in ("script", "style", "template", "noscript"):
            self._skip = tag
        elif tag == "table":
            self._in_table = True
        elif tag == "tr" and self._in_table:
            self._row = []
        elif tag == "td" and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        if not self._skip and self._cell is not None and data.strip():
            self._cell.append(data.strip())

    def handle_endtag(self, tag):
        if self._skip:
            if tag == self._skip:
                self._skip = None
        elif tag == "td" and self._row is not None and self._cell is not None:
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr":
            if self._row:
                self.rows.append(self._row)
            self._row = self._cell = None
        elif tag == "table":
            self._in_table = False
            self._row = self._cell = None


def cross_check(models: list[dict], html: str) -> dict:
    """Compare the embedded data with the HTML cells from the same response."""
    table = _TableRows()
    table.feed(html)
    table.close()
    by_name = {row["shortName"]: row for row in models if row.get("shortName")}
    by_name.update({row["name"]: row for row in models if row.get("name") and row.get("shortName")})
    rows_seen = 0
    matched, conflicts = [], []
    for label, *cells in table.rows:
        name = " ".join(label)
        if len(label) == 2:
            variant = f"{label[0]} ({label[1]})"
            if variant in by_name:
                name = variant
        row = by_name.get(name)
        if row is None:
            continue
        rows_seen += 1
        values = {"".join(cell) for cell in cells}
        expected = expected_tokens(row)
        found = sum(token in values for token in expected)
        if expected and found >= min(3, len(expected)):
            matched.append(row["shortName"])
        elif expected:
            conflicts.append({"model": row["shortName"], "expected": expected, "seen": sorted(values)})
    return {"rows_seen": rows_seen, "matched": matched, "conflicts": conflicts}


def display_name(name: str) -> str:
    return " ".join(name.replace("(", " ").replace(")", " ").casefold().split())


def verify_browser(models: list[dict], browser: dict | None, page: str | None) -> dict:
    """Recompute verification from observations, never from a saved success count."""
    if not isinstance(browser, dict) or browser.get("source") != "browser" or browser.get("status") != "completed":
        raise ValueError("completed browser verification required; see references/browser-verification.md")
    if not isinstance(page, str) or not page.strip() or browser.get("page") != page:
        raise ValueError("browser page differs from the dataset page; repeat browser verification")
    observed = datetime.fromisoformat(browser.get("captured_at", ""))
    if observed.tzinfo is None:
        raise ValueError("browser observation needs a timezone-qualified captured_at")
    rows = browser.get("rows")
    if not isinstance(rows, list) or not models:
        raise ValueError("browser-visible rows and dataset models are required")
    by_name: dict[str, list[dict]] = {}
    for model in models:
        for name in {display_name(label) for label in (model.get("shortName"), model.get("name"))
                     if isinstance(label, str) and label}:
            by_name.setdefault(name, []).append(model)
    matched, conflicts, excluded = set(), [], set()
    for visible in rows:
        if not isinstance(visible, dict) or not isinstance(visible.get("name"), str):
            conflicts.append({"reason": "missing visible model name"})
            continue
        cells = visible.get("cells")
        if not isinstance(cells, list) or not all(isinstance(cell, str) for cell in cells):
            conflicts.append({"model": visible["name"], "reason": "invalid visible cells"})
            continue
        candidates = by_name.get(display_name(visible["name"]), [])
        if len(candidates) != 1:
            conflicts.append({"model": visible["name"], "reason": "unknown or ambiguous visible model"})
            continue
        model = candidates[0]
        try:
            agrees = visible_matches(model, cells)
        except (TypeError, ValueError, OverflowError):
            agrees = False
        if agrees:
            matched.add(model.get("name") or model["shortName"])
        else:
            excluded.add(model.get("name") or model["shortName"])
            conflicts.append({"model": visible["name"], "reason": "visible metrics disagree"})
    matched -= excluded
    return {
        "source": "browser", "status": "completed" if matched and not conflicts else "partial",
        "rows_seen": len(rows), "rows_matched": len(matched), "conflicts": len(conflicts),
        "matched_models": sorted(matched), "excluded_models": sorted(excluded), "issues": conflicts,
    }


def spot_check(models, browser, page):
    try:
        return verify_browser(models, browser, page)
    except (TypeError, ValueError, AttributeError) as error:
        return {"source": "browser", "status": "not-requested" if browser is None else "unavailable",
                "rows_seen": 0, "rows_matched": 0, "conflicts": 0, "excluded_models": [],
                "issues": [] if browser is None else [{"reason": str(error)}]}


def snapshot_digest(data: dict) -> str:
    inputs = {key: data[key] for key in ("captured_at", "page", "sources", "models", "supplemental", "browser")}
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, allow_nan=False).encode()).hexdigest()


def verify_recorded(leaderboard: dict) -> dict:
    summary = leaderboard.get("verification") or {}
    if leaderboard.get("schema_version") == 2:
        if snapshot_digest(leaderboard) != leaderboard.get("snapshot_sha256"):
            raise ValueError("recorded public inputs changed; collect a new snapshot")
        check = spot_check(leaderboard["models"], leaderboard.get("browser"), leaderboard["page"])
        if check != summary:
            raise ValueError("recorded spot check differs from its original rows")
        return check
    # Earlier recordings asserted a completed five-row browser comparison.
    if summary.get("conflicts") != 0:
        raise ValueError("recorded verification must explicitly report zero conflicts")
    check = verify_browser(leaderboard.get("models") or [], leaderboard.get("browser"), leaderboard.get("page"))
    if check["conflicts"] or check["rows_matched"] < 5 or summary.get("rows_matched") != check["rows_matched"]:
        raise ValueError("recorded verification count differs from the browser rows")
    return check


def swebench(html: str) -> list[dict]:
    """Keep the Verified workload and one scaffold; other agents are not model measurements."""
    block = re.search(r'<script\b[^>]*\bid=["\']leaderboard-data["\'][^>]*>(.*?)</script>', html, re.S)
    if not block:
        raise ValueError("no SWE-bench dataset")
    results = []
    for board in json.loads(block[1]):
        if board.get("name") != "Verified":
            continue
        for row in board["results"]:
            value = row.get("resolved")
            if (row.get("agent") != "mini-SWE-agent" or row.get("checked") is not True or row.get("warning")
                    or type(value) not in (float, int) or not 0 <= value <= 100
                    or not isinstance(row.get("model_display"), str) or not row["model_display"]):
                continue
            result = {"source": "swebench", "variant": row["model_display"], "effort": row.get("reasoning_effort"),
                      "metric": "SWE-bench Verified", "unit": "% resolved", "value": value,
                      "harness": row["agent"], "date": row.get("date")}
            if result not in results:
                results.append(result)
    if not results:
        raise ValueError("no checked SWE-bench Verified results")
    return results


def guidance(html: str) -> list[dict]:
    for table in re.findall(r"<table\b.*?</table>", html, flags=re.S | re.I):
        if "Task area" not in table:
            continue
        parser = _TableRows()
        parser.feed(re.sub(r"<sup\b.*?</sup>", "", table, flags=re.S | re.I))
        parser.close()
        rows = [{"source": "github", "variant": " ".join(row[0]), "task": " ".join(row[1])}
                for row in parser.rows if len(row) >= 2 and row[0] and row[1]]
        if rows:
            return rows
    raise ValueError("no model task areas in GitHub comparison")


def collect(urls, swe_url, guidance_url, browser):
    sources: dict[str, dict] = {}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def source(url, status, notes):
        return {"url": url, "status": status, "notes": notes, "accessed_at": now, "snapshot_date": None}

    models, supplemental = [], []
    failures = (OSError, ValueError, RuntimeError, TypeError, AttributeError, KeyError)
    page = urls[0]
    for url in urls:
        try:
            page, html = resolve_dataset_page(url)
            models = parse_models(html)
        except failures as error:
            sources[f"unavailable-{len(sources)}"] = source(url, "blocked", type(error).__name__)
            continue
        if url != page:
            sources["mirror"] = source(url, "partial", "Frames the primary dataset; not a separate evaluation.")
        sources["aa"] = source(page, "ok", "Artificial Analysis variant measurements.")
        break
    for key, url, parse, notes in (
        ("swebench", swe_url, swebench, "Checked mini-SWE-agent results, Verified split."),
        ("github", guidance_url, guidance, "Public task guidance, not account access or a benchmark."),
    ):
        if not url:
            continue
        try:
            supplemental.extend(parse(fetch(url)))
            sources[key] = source(url, "ok", notes)
        except failures as error:
            sources[key] = source(url, "blocked", type(error).__name__)
    if not models and not supplemental:
        raise ValueError("no usable public observations; retain current settings and retry an available source")
    data = {"schema_version": 2, "captured_at": now, "page": page, "sources": sources,
            "models": models, "supplemental": supplemental, "browser": browser,
            "verification": spot_check(models, browser, page)}
    data["snapshot_sha256"] = snapshot_digest(data)
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="leaderboard JSON to write")
    parser.add_argument("--url", action="append", help="alternative leaderboard URLs, tried in order")
    parser.add_argument("--swebench-url", help="SWE-bench public leaderboard; defaults on with the standard sources")
    parser.add_argument("--guidance-url", help="GitHub Copilot public model comparison")
    parser.add_argument("--browser-evidence", type=Path, help="optional independent browser observation JSON")
    args = parser.parse_args()

    try:
        browser = None
        if args.browser_evidence:
            try:
                browser = json.loads(args.browser_evidence.read_text())
            except (OSError, ValueError):
                browser = {"status": "unavailable"}
        data = collect(args.url or [DEFAULT_URL, AA_URL], args.swebench_url or (None if args.url else SWE_URL),
                       args.guidance_url or (None if args.url else GUIDANCE_URL), browser)
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as error:
        print(f"capture not verified: {error}", file=sys.stderr)
        return 1
    models, check = data["models"], data["verification"]
    summary = {
        "page": data["page"],
        "models": len(models),
        "current_models": sum(1 for row in models if not row.get("deprecated")),
        "rows_seen": check["rows_seen"],
        "rows_matched": check["rows_matched"],
        "conflicts": check["conflicts"],
    }
    print(json.dumps({**summary, "browser_status": check["status"]}))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
