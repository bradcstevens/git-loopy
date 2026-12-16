# Completed browser verification

Read this guide only when a fresh leaderboard capture is needed or recorded
verification fails. A valid recorded run needs no browser setup.

Use the available browser tooling in its prepared environment. If unavailable,
report the missing prerequisite and follow its setup guidance only with the
user's authorization. Do not install dependencies, download a browser, change
corporate package feeds, or substitute HTTP/HTML parsing for browser completion.

1. Open the Artificial Analysis leaderboard in a browser. If starting at the
   [Hugging Face surface](https://huggingface.co/spaces/ArtificialAnalysis/LLM-Performance-Leaderboard),
   follow its frames to the page that actually renders the dataset.
2. Wait for navigation and table rendering to finish. Inspect the visible table,
   including variant names and metric columns. Do not take observations from
   the embedded dataset, page source, templates or hidden elements.
3. Record at least five distinct visible model rows, with every metric displayed
   for those models. Record the final dataset page URL, observation time with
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
    {"name": "Model 0", "cells": ["40", "$0.50", "100", "5.00", "10.00"]},
    {"name": "Model 1", "cells": ["41", "$0.50", "100", "5.00", "10.00"]},
    {"name": "Model 2", "cells": ["42", "$0.50", "100", "5.00", "10.00"]},
    {"name": "Model 3", "cells": ["43", "$0.50", "100", "5.00", "10.00"]},
    {"name": "Model 4", "cells": ["44", "$0.50", "100", "5.00", "10.00"]}
  ]
}
```

Use an exact full variant name when a short name is ambiguous. The verifier
compares each row only with that model's measurements. It requires at least
three available measurements per observed model and checks every captured
measurement; a partly matching row cannot hide a conflict. Repeating one row
five times does not meet the five-model threshold.

Pass the evidence to `build.sh --browser-evidence <file> --output-dir <private-run>`
with the required checkout and main-model arguments. Alternatively, capture only:

```bash
python3 "<skill-dir>/scripts/capture_leaderboard.py" \
  --url "<leaderboard-or-framing-page>" \
  --browser-evidence "<completed-browser.json>" --out "<private-run>/leaderboard.json"
```

The capture retains the original browser observations beside the dataset.
Scoring recomputes the comparison on every recorded replay and rejects nonzero
saved conflicts, incomplete evidence, changed counts, fewer than five distinct
matches, unknown or ambiguous rows, and conflicting measurements. It never
upgrades an HTML-only artifact into browser evidence. Failure leaves previous
results untouched; deliberately repeat the browser observation instead of
editing a failed status or success count.
