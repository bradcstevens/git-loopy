#!/usr/bin/env python3
"""Capture Artificial Analysis data, gated by independently recorded browser-visible rows."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

DEFAULT_URL = "https://huggingface.co/spaces/ArtificialAnalysis/LLM-Performance-Leaderboard"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko)"
MIN_MATCHED_ROWS = 5
_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)
_IFRAME = re.compile(r'<iframe[^>]*\bsrc="([^"]+)"', re.I)
_DOLLAR_NUMBER = re.compile(r"\$+(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)")


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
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
        url = match.group(1)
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
            return [{key: _clean(value) for key, value in row.items()} for row in rows]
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


def verify_browser(models: list[dict], browser: dict, page: str) -> dict:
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
        for name in {model.get("shortName"), model.get("name")} - {None, ""}:
            by_name.setdefault(name, []).append(model)
    matched, conflicts = set(), []
    for visible in rows:
        if not isinstance(visible, dict) or not isinstance(visible.get("name"), str):
            raise ValueError("each browser row needs a model name and visible cells")
        cells = visible.get("cells")
        if not isinstance(cells, list) or not all(isinstance(cell, str) for cell in cells):
            raise ValueError("each browser row needs string-valued visible cells")
        candidates = by_name.get(visible["name"], [])
        if len(candidates) != 1:
            conflicts.append({"model": visible["name"], "reason": "unknown or ambiguous visible model"})
            continue
        model = candidates[0]
        expected = expected_tokens(model)
        if len(expected) >= 3 and not (Counter(expected) - Counter(cells)):
            matched.add(model.get("name") or model["shortName"])
        else:
            conflicts.append({"model": visible["name"], "expected": expected, "seen": cells})
    if len(matched) < MIN_MATCHED_ROWS or conflicts:
        raise ValueError(
            f"need at least {MIN_MATCHED_ROWS} distinct matching visible browser rows and zero conflicts; "
            f"matched {len(matched)}, conflicts {len(conflicts)}"
        )
    return {
        "source": "browser", "status": "completed", "rows_seen": len(rows),
        "rows_matched": len(matched), "conflicts": 0, "matched_models": sorted(matched),
    }


def verify_recorded(leaderboard: dict) -> dict:
    summary = leaderboard.get("verification") or {}
    if summary.get("conflicts") != 0:
        raise ValueError("recorded verification must explicitly report zero conflicts")
    check = verify_browser(leaderboard.get("models") or [], leaderboard.get("browser"), leaderboard.get("page"))
    if summary.get("rows_matched") != check["rows_matched"]:
        raise ValueError("recorded verification count differs from the browser rows")
    return check


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="leaderboard JSON to write")
    parser.add_argument("--url", default=DEFAULT_URL, help="leaderboard page or a page framing it")
    parser.add_argument("--browser-evidence", type=Path, help="completed independent browser observation JSON")
    args = parser.parse_args()

    try:
        if not args.browser_evidence:
            raise ValueError("completed browser verification required; see references/browser-verification.md")
        browser = json.loads(args.browser_evidence.read_text())
        if browser.get("source") != "browser" or browser.get("status") != "completed":
            raise ValueError("completed browser verification required; see references/browser-verification.md")
        page_url, html = resolve_dataset_page(args.url)
        models = parse_models(html)
        check = verify_browser(models, browser, page_url)
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as error:
        print(f"capture not verified: {error}", file=sys.stderr)
        return 1
    summary = {
        "page": page_url,
        "models": len(models),
        "current_models": sum(1 for row in models if not row.get("deprecated")),
        "rows_seen": check["rows_seen"],
        "rows_matched": check["rows_matched"],
        "conflicts": check["conflicts"],
    }
    print(json.dumps(summary))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            {
                "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "page": page_url,
                "verification": {**summary, **check},
                "browser": browser,
                "models": models,
            }
        ),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
