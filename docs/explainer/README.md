# git-loopy explainer

An interactive, single-page walkthrough of git-loopy for people new to loop engineering: the end-to-end workflow, one Iteration up close, a simulated Run, guardrails, Parallel mode, and the ideas behind it.

Open [`index.html`](index.html) in a browser, or view it on GitHub Pages at `https://bradcstevens.github.io/git-loopy/explainer/` once Pages serves `docs/` from `main`.

- **Self-contained:** one HTML file with no external requests, so it also works offline.
- **Presenting:** `←` `→` step through, `1`–`6` switch views, `F` full screen. Add `?presenter` to the URL (or press `P`) for presenter notes, then `T` to toggle them.
- **Deep links:** `#loop-5`, `#iteration-2`, `#run`, `#guardrails`, `#parallel`, `#concepts`.
- **Accuracy:** written against `main` at `d85f49a` (current source, 0.11.3). The OctoCAT Supply scenario, issue numbers, commits, and the Run simulation are illustrative.

The file is generated. Its source parts and build script live in [aaron-corbett/git-loopy-explainer](https://github.com/aaron-corbett/git-loopy-explainer) (`src/` + `build.ps1`); small edits can also be made directly in `index.html`.