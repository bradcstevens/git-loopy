# Optional browser spot checks

Normal capture and refresh need no browser. Use this guide when checking a
specific public result or diagnosing a changed leaderboard layout.

Use existing browser tooling. If unavailable, omit the sample and report that
no browser check ran. Do not install dependencies, download a browser, change
corporate package feeds or relabel an HTTP response as browser evidence.

1. Open the Artificial Analysis leaderboard in a browser. If starting at the
   [Hugging Face surface](https://huggingface.co/spaces/ArtificialAnalysis/LLM-Performance-Leaderboard),
   follow its frames to the page that actually renders the dataset.
2. Wait for navigation and table rendering to finish. Inspect the visible table,
   including variant names and metric columns. Do not take observations from
   the embedded dataset, page source, templates or hidden elements.
3. Record the visible rows of interest. Use the actual metric columns in order:
   index, cost per task (USD), minutes per task and first answer token (seconds).
   Keep context and navigation cells after those columns. Do not insert hidden
   throughput or first-token values. Record the final dataset page URL, observation time with
   timezone, and completion status. A failed navigation or unfinished render
   must not be labelled completed. Keep evidence private and non-sensitive.
4. Save the observation as JSON outside the managed targets. `source` must be
   `browser`, `status` must be `completed`, and `page` must match the resolved
   capture page. `rows` contains exact visible names and cell texts.

This is a **synthetic fixture**, not current model evidence:

```json
{
  "source": "browser",
  "status": "completed",
  "page": "https://example.test/leaderboard",
  "captured_at": "2026-12-15T12:00:00+00:00",
  "rows": [
    {"name": "Model 0 (high)", "cells": ["40", "$0.50", "7.5", "28.98", "1M"]}
  ]
}
```

Use a full variant name when a short name is ambiguous. Repeated rows count
once. A conflicting sample excludes the corresponding variant; an ambiguous
or unknown label is reported without borrowing another variant's measurements.

Pass the evidence to `build.sh --browser-evidence <file> --output-dir <private-run>`
with the required checkout and main-model arguments. Alternatively, capture only:

```bash
python3 "<skill-dir>/scripts/capture_leaderboard.py" \
  --url "<leaderboard-or-framing-page>" \
  --browser-evidence "<completed-browser.json>" --out "<private-run>/leaderboard.json"
```

The capture records whether the check ran, matches, issues and exclusions.
Replay recomputes the check and rejects edits to the recorded inputs or summary.
There is no minimum sample size for new captures. Never edit old evidence to
make it pass; collect a fresh snapshot instead.
