# Model scorecard

Generated 2026-12-20T02:01+00:00 by `/model-scorecard`; regenerate rather than edit.
Leaderboard: https://artificialanalysis.ai/embed/llm-leaderboard, captured 2026-12-20T01:58:32+00:00: 309 current models. Browser spot check: not-requested; 0 matched, 0 conflicts.
Harnesses: installed `copilot` 1.0.129-5 (subagents) and git-loopy's SDK CLI 1.0.112 (task types). Compaction triggers at 0.803 of the window.
Working-set observation: 2026-12-20T01:58:43+00:00; per-row sources distinguish local measurements from profile estimates.
Recorded role constraints: Copilot CLI shipped roles and settings; git-loopy config, CLI, session and pinned profile readers (ADR-0048, ADR-0057, ADR-0072, ADR-0086). Static pairs use one tier and reserve max; review is read-only and independent. No change to Dynamic routing or escalation (2026-12-20T01:58:18.412789+00:00).
Inventory observations: copilot-cli 2026-12-20T01:57:12+00:00; git-loopy 2026-12-20T01:57:12+00:00; recorded provenance checked, not live reauthentication.

**Score** is 1–100 fit for the role, weighted by its own priorities (rank-order centroid); minimum quality is the existing role band floor, not a threshold fitted to today's leaderboard.
**Context** is the prompt cap the recommended tier gives that model. **II** is the Intelligence Index.

## Copilot built-in subagents

Apply with `/subagents`, or `subagents.agents.<agent>` in `~/.copilot/settings.json`: `model`, `effortLevel`, `contextTier`. **Now** reads `~/.copilot/settings.json`; rubber-duck avoids the vendor of the main session model, `gpt-6.3-astra`.

| Agent | Model | Effort | Context | Score | II | Runner-up | Now |
|---|---|---|---|---|---|---|---|
| explore | `gpt-6.3-astra` | low | 272K default | 74 | 38.6 | `gemini-4-hydrogen` medium (74) | gpt-6-luna low long_context |
| general-purpose | `gemini-4-carbon` | low | 936K long_context | 71 | 50.2 | `gpt-6.2-sol` high (56) | gpt-6.1-sol medium default |
| rubber-duck | `gemini-4-carbon` | medium | 200K default | 71 | 53.4 | `gemini-4-carbon` low (63) | gpt-6.1-sol medium default |
| code-review | `claude-opus-5.5` | xhigh | 200K default | 52 | 53.6 | `claude-sonnet-5.5` max (51) | claude-opus-5.5 high default |
| research | `gemini-4-carbon` | medium | 936K long_context | 68 | 53.4 | `gemini-4-carbon` low (66) | gpt-6.1-sol medium long_context |
| security-review | `gemini-4-carbon` | high | 936K long_context | 64 | 55.1 | `gpt-6.3-astra` medium (62) | gpt-6-astra high long_context |

## git-loopy task types

Apply with `[routing.<type>]` `model` and `effort` in git-loopy's `config.toml`. `context_tier` is run-level (ADR-0017), so Context shows each model's default-tier cap. **Now** reads `~/code/github/bradcstevens/git-loopy/git-loopy/config.toml`.

| Task type | Model | Effort | Context | Score | II | Runner-up | Now |
|---|---|---|---|---|---|---|---|
| planning | `gemini-4-carbon` | medium | 200K default | 61 | 53.4 | `gpt-6.3-astra` medium (44) | gemini-4-carbon medium long_context |
| review | `claude-opus-5.5` | xhigh | 200K default | 34 | 53.6 | `gpt-6.3-astra` medium (74) | claude-opus-5.5 xhigh long_context |
| implementation | `gemini-4-carbon` | low | 200K default | 68 | 50.2 | `gpt-6.2-sol` medium (52) | gemini-4-carbon low long_context |
| test | `gemini-4-carbon` | low | 200K default | 68 | 50.2 | `gpt-6.2-sol` medium (52) | gemini-4-carbon low long_context |
| docs | `gpt-6.1-terra` | xhigh | 272K default | 36 | 41.1 | `claude-opus-5.5` medium (56) | gpt-6.1-terra xhigh long_context |
| chore | `gpt-6.2-sol` | low | 272K default | 76 | 35.9 | `claude-opus-5.5` low (60) | gpt-6.2-sol low long_context |
| bugfix | `gpt-6.3-astra` | medium | 272K default | 67 | 53.7 | `gemini-4-carbon` medium (51) | gpt-6.3-astra medium long_context |

## SDLC task types

Each common software-lifecycle task maps to the role whose work it is; its row repeats that role's pick.

| Task | Covers | Role | Model | Effort | Context | Score |
|---|---|---|---|---|---|---|
| Requirements and planning | Turn a goal into a spec and sequenced tickets | git-loopy:planning | `gemini-4-carbon` | medium | 200K default | 61 |
| Architecture and design | Choose structure, interfaces and record decisions | git-loopy:planning | `gemini-4-carbon` | medium | 200K default | 61 |
| Plan critique | Stress-test a plan or design before building it | copilot:rubber-duck | `gemini-4-carbon` | medium | 200K default | 71 |
| Codebase exploration | Find code and answer how-it-works questions | copilot:explore | `gpt-6.3-astra` | low | 272K default | 74 |
| Technical research | Investigate APIs, libraries and prior art with sources | copilot:research | `gemini-4-carbon` | medium | 936K long_context | 68 |
| Feature implementation | Write new behaviour end to end | git-loopy:implementation | `gemini-4-carbon` | low | 200K default | 68 |
| Refactoring | Restructure code without changing behaviour | git-loopy:implementation | `gemini-4-carbon` | low | 200K default | 68 |
| Migrations and upgrades | Move code to a new framework, API or version | git-loopy:implementation | `gemini-4-carbon` | low | 200K default | 68 |
| Bug fixing | Reproduce, diagnose, repair and regress a defect | git-loopy:bugfix | `gpt-6.3-astra` | medium | 272K default | 67 |
| Performance work | Measure, find and remove a bottleneck | git-loopy:bugfix | `gpt-6.3-astra` | medium | 272K default | 67 |
| Incident triage | Diagnose a production failure under time pressure | git-loopy:bugfix | `gpt-6.3-astra` | medium | 272K default | 67 |
| Test authoring | Write unit, integration and regression tests | git-loopy:test | `gemini-4-carbon` | low | 200K default | 68 |
| Build, test and CI runs | Run suites and builds and report failures | copilot:general-purpose | `gemini-4-carbon` | low | 936K long_context | 71 |
| Code review | Find defects in a diff before it merges | copilot:code-review | `claude-opus-5.5` | xhigh | 200K default | 52 |
| Security review | Find exploitable vulnerabilities in a change | copilot:security-review | `gemini-4-carbon` | high | 936K long_context | 64 |
| Documentation | Write READMEs, guides and reference docs | git-loopy:docs | `gpt-6.1-terra` | xhigh | 272K default | 36 |
| Dependency and config maintenance | Bump dependencies and adjust configuration | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 |
| Release chores | Version, changelog and publish steps | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 |

## Skills

Each git-loopy-skills skill uses its role's qualifying candidates intersected with installed-CLI support, retains its own qualifying incumbent on inconclusive evidence, and names its pick in `SKILL.md` as `model`, `effort` and `context`, the settings to choose in `/model` before running it. The scorecard build automatically synchronizes these headers and same-named agents; **Now** records the pre-application header. Context fits the skill's own p95 main-session working set once it has 5 local runs, else its role's. **Now** reads each header under `~/code/github/bradcstevens/git-loopy-skills/skills`.

| Skill | Role | Model | Effort | Context | Score | Working set | Now |
|---|---|---|---|---|---|---|---|
| ask | copilot:explore | `gpt-6.2-sol` | low | 272K default | 69 | 59K (copilot:explore p95 of 25 runs) | gpt-6.2-sol low 272K |
| capacity | copilot:research | `gpt-6.2-sol` | medium | 272K default | 50 | 183K (copilot:research p95 of 58 runs) | gpt-6.2-sol medium 272K |
| chief-of-staff | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 707K (p95 of 9 /chief-of-staff runs) | gpt-6.2-sol medium 1050K |
| code-review | copilot:code-review | `claude-opus-5.5` | xhigh | 200K default | 52 | 99K (copilot:code-review p95 of 428 runs) | gpt-6.2-sol medium 272K |
| codebase-design | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| customize | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| deploy-model | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| diagnosing-bugs | git-loopy:bugfix | `gpt-6.3-astra` | medium | 272K default | 67 | 174K (git-loopy:bugfix p95 of 20 runs) | gpt-6.2-sol medium 272K |
| domain-modeling | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| ghcp-handoff | git-loopy:docs | `claude-opus-5.5` | medium | 200K default | 56 | 101K (git-loopy:docs p95 of 14 runs) | gpt-6.2-sol low 272K |
| git-workflow-and-versioning | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| github-repo-setup | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| grill-me | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| grill-with-docs | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| grilling | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| handoff | git-loopy:docs | `claude-opus-5.5` | medium | 1M long_context | 56 | 431K (p95 of 5 /handoff runs) | gpt-6.2-sol low 1050K |
| implement | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 38 | 489K (p95 of 24 /implement runs) | gemini-4-hydrogen high 983K |
| implement-spec | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 38 | 201K (git-loopy:implementation p95 of 320 runs) | gemini-4-hydrogen high 983K |
| improve-codebase-architecture | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| loop-me | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| mermaid-diagrams | git-loopy:docs | `claude-opus-5.5` | medium | 200K default | 56 | 101K (git-loopy:docs p95 of 14 runs) | gpt-6.2-sol low 272K |
| microsoft-code-reference | copilot:research | `gpt-6.2-sol` | medium | 272K default | 50 | 183K (copilot:research p95 of 58 runs) | gpt-6.2-sol medium 272K |
| microsoft-docs | copilot:research | `gpt-6.2-sol` | medium | 272K default | 50 | 183K (copilot:research p95 of 58 runs) | gpt-6.2-sol medium 272K |
| microsoft-foundry | copilot:general-purpose | `gemini-4-hydrogen` | high | 983K default | 45 | 219K (copilot:general-purpose p95 of 348 runs) | gemini-4-hydrogen high 983K |
| model-roster | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| model-routing | copilot:research | `gpt-6.2-sol` | medium | 272K default | 50 | 183K (copilot:research p95 of 58 runs) | gpt-6.2-sol medium 272K |
| model-scorecard | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| perfect-docs | git-loopy:docs | `claude-opus-5.5` | medium | 200K default | 56 | 101K (git-loopy:docs p95 of 14 runs) | gpt-6.2-sol low 272K |
| playwright-cli | copilot:general-purpose | `gemini-4-hydrogen` | high | 983K default | 45 | 219K (copilot:general-purpose p95 of 348 runs) | gemini-4-hydrogen high 983K |
| pr | git-loopy:docs | `claude-opus-5.5` | medium | 200K default | 56 | 101K (git-loopy:docs p95 of 14 runs) | gpt-6.2-sol low 272K |
| preset | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| prototype | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 38 | 201K (git-loopy:implementation p95 of 320 runs) | gemini-4-hydrogen high 983K |
| push | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| research | copilot:research | `gpt-6.2-sol` | medium | 272K default | 50 | 183K (copilot:research p95 of 58 runs) | gpt-6.2-sol medium 272K |
| retro | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| setup-git-loopy-skills | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| show-me | git-loopy:docs | `claude-opus-5.5` | medium | 200K default | 56 | 101K (git-loopy:docs p95 of 14 runs) | gpt-6.2-sol low 272K |
| software-factory | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| sync-branch | git-loopy:chore | `gpt-6.2-sol` | low | 272K default | 76 | 72K (git-loopy:chore p95 of 16 runs) | claude-sonnet-5.5 medium 200K |
| tdd | git-loopy:test | `gemini-4-hydrogen` | high | 983K default | 38 | 162K (git-loopy:test p95 of 34 runs) | gemini-4-hydrogen high 983K |
| teach | git-loopy:docs | `claude-opus-5.5` | medium | 200K default | 56 | 101K (git-loopy:docs p95 of 14 runs) | gpt-6.2-sol low 272K |
| to-questionnaire | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| to-spec | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 398K (p95 of 9 /to-spec runs) | gpt-6.2-sol medium 1050K |
| to-tickets | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 766K (p95 of 11 /to-tickets runs) | gpt-6.2-sol medium 1050K |
| triage | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 1050K |
| wait-what | git-loopy:docs | `claude-opus-5.5` | medium | 200K default | 56 | 101K (git-loopy:docs p95 of 14 runs) | gpt-6.2-sol low 272K |
| wayfinder | git-loopy:planning | `gemini-4-carbon` | medium | 936K long_context | 61 | 170K (git-loopy:planning profile estimate) | gpt-6.2-sol medium 272K |
| wizard | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 38 | 201K (git-loopy:implementation p95 of 320 runs) | gemini-4-hydrogen high 983K |
| writing-for-agents | git-loopy:docs | `claude-opus-5.5` | medium | 200K default | 56 | 101K (git-loopy:docs p95 of 14 runs) | gpt-6.2-sol low 272K |

## Evidence per role

| Role | II band | Benchmarks | Working set | Top three | Why |
|---|---|---|---|---|---|
| copilot:explore | 32–44 | lcr, omniscienceNonHallucination | 59K (p95 of 25 runs) | `gpt-6.3-astra` low 74 (evidence bounds 38.9–95.3; missing benchmarks: lcr; II proxy; end_to_end proxy; token_appetite proxy; missing consistency; neutral, not zero); `gemini-4-hydrogen` medium 74 (evidence bounds 28.8–85.2; missing benchmarks: lcr; II proxy; end_to_end proxy; token_appetite proxy; missing consistency; neutral, not zero); `gpt-6.2-sol` low 69 (evidence bounds 41.1–97.5; missing benchmarks: lcr; II proxy; end_to_end proxy; token_appetite proxy; missing consistency; neutral, not zero) | Read-only search and synthesis across many short lookups; latency decides the run. Priorities: first_answer 40.8%, success 24.2%, end_to_end 15.8%, token_appetite 10.3%, consistency 6.1%, throughput 2.8%. replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints. |
| copilot:general-purpose | 46–52 | terminalBench40, terminalBench41, scicode, sweBenchVerified | 219K (p95 of 348 runs) | `gemini-4-carbon` low 71 (evidence bounds 9.4–96.3; missing benchmarks: scicode, sweBenchVerified; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy); `gpt-6.2-sol` high 56 (evidence bounds 7.5–94.5; missing benchmarks: scicode, sweBenchVerified; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy); `gpt-6.2-sol` medium 53 (evidence bounds 10.6–97.6; missing benchmarks: scicode, sweBenchVerified; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy) | Autonomous multi-step coding with full tools; the same work as git-loopy implementation. Priorities: success 40.8%, end_to_end 24.2%, consistency 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints. |
| copilot:rubber-duck | 50–56 | hle, hleDiamond, critpt, critptHard, gdpvalNormalized | 150K (profile estimate) | `gemini-4-carbon` medium 71 (evidence bounds 7.3–94.2; missing benchmarks: critpt, gdpvalNormalized, hle; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gemini-4-carbon` low 63 (evidence bounds 10.3–97.2; missing benchmarks: critpt, gdpvalNormalized, hle; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gemini-4-neon` medium 58 (evidence bounds 9.5–96.5; missing benchmarks: critpt, gdpvalNormalized, hle; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); excludes OpenAI | Independent critique; a different vendor from the main session model supplies the independence. Priorities: success 40.8%, consistency 24.2%, end_to_end 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints. |
| copilot:code-review | 51–56 | scicode, terminalBench40, terminalBench41, omniscienceNonHallucination, sweBenchVerified | 99K (p95 of 428 runs) | `claude-opus-5.5` xhigh 52 (evidence bounds 10.3–97.2; missing benchmarks: sweBenchVerified; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `claude-sonnet-5.5` max 51 (evidence bounds 5.0–91.9; missing benchmarks: sweBenchVerified; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `claude-opus-5.5` max 33 (evidence bounds 0.5–87.4; missing benchmarks: sweBenchVerified; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); excludes Google | Finds genuine defects with few false positives; reviews a different vendor's code. Priorities: success 40.8%, consistency 24.2%, end_to_end 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints. |
| copilot:research | 46–54 | hle, hleDiamond, lcr, omniscienceNonHallucination, gdpvalNormalized | 183K (p95 of 58 runs) | `gemini-4-carbon` medium 68 (evidence bounds 6.7–93.6; missing benchmarks: gdpvalNormalized, hle, lcr; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gemini-4-carbon` low 66 (evidence bounds 9.4–96.3; missing benchmarks: gdpvalNormalized, hle, lcr; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gemini-4-neon` medium 66 (evidence bounds 8.1–95.0; missing benchmarks: gdpvalNormalized, hle, lcr; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy) | Searches, verifies and synthesises sources; long reads reward context reasoning and factual reliability. Priorities: success 40.8%, consistency 24.2%, end_to_end 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints. |
| copilot:security-review | 51–56 | scicode, terminalBench40, terminalBench41, critpt, critptHard, omniscienceNonHallucination | 188K (profile estimate) | `gemini-4-carbon` high 64 (evidence bounds 5.1–92.1; missing benchmarks: critpt, scicode; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gpt-6.3-astra` medium 62 (evidence bounds 10.3–97.2; missing benchmarks: critpt, scicode, terminalBench40; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gemini-4-carbon` medium 61 (evidence bounds 7.0–93.9; missing benchmarks: critpt, scicode; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy) | Finds exploitable defects without noise; a miss is silent. Priorities: success 40.8%, consistency 24.2%, end_to_end 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints. |
| git-loopy:planning | 51–56 | gdpvalNormalized, lcr, hle, hleDiamond | 170K (profile estimate) | `gemini-4-carbon` medium 61 (evidence bounds 5.0–91.9; missing benchmarks: gdpvalNormalized, hle, lcr; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gpt-6.3-astra` medium 44 (evidence bounds 10.3–97.2; missing benchmarks: gdpvalNormalized, hle, lcr; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `claude-opus-5.5` xhigh 42 (evidence bounds 29.0–75.2; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy) | Decides what gets built; a wrong plan passes every test. Priorities: success 40.8%, consistency 24.2%, end_to_end 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. retained qualifying incumbent: highest role fit. |
| git-loopy:review | 51–56 | scicode, terminalBench40, terminalBench41, omniscienceNonHallucination, sweBenchVerified | 188K (profile estimate) | `claude-opus-5.5` xhigh 34 (evidence bounds 2.8–89.7; missing benchmarks: sweBenchVerified; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gpt-6.3-astra` medium 74 (evidence bounds 10.3–97.2; missing benchmarks: scicode, sweBenchVerified, terminalBench40; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gpt-6.2-sol` high 52 (evidence bounds 6.3–93.2; missing benchmarks: scicode, sweBenchVerified; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); excludes Google | Judges whether work was built right, read-only: the Orchestrator alone publishes and closes (ADR-0072); cross-vendor review holds by construction (ADR-0048). Priorities: success 40.8%, consistency 24.2%, end_to_end 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions). |
| git-loopy:implementation | 46–52 | terminalBench40, terminalBench41, scicode, sweBenchVerified | 201K (p95 of 320 runs) | `gemini-4-carbon` low 68 (evidence bounds 8.6–95.5; missing benchmarks: scicode, sweBenchVerified; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy); `gpt-6.2-sol` medium 52 (evidence bounds 10.6–97.6; missing benchmarks: scicode, sweBenchVerified; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy); `gpt-6.2-sol` high 50 (evidence bounds 5.9–92.9; missing benchmarks: scicode, sweBenchVerified; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy) | Writes most of the code; tests make failure visible. Runs converged ~70% at II 46+ and 34% at II 34. Priorities: success 40.8%, end_to_end 24.2%, consistency 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. retained qualifying incumbent: highest role fit. |
| git-loopy:test | 46–51 | terminalBench40, terminalBench41, scicode, sweBenchVerified | 162K (p95 of 34 runs) | `gemini-4-carbon` low 68 (evidence bounds 8.6–95.5; missing benchmarks: scicode, sweBenchVerified; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy); `gpt-6.2-sol` medium 52 (evidence bounds 10.6–97.6; missing benchmarks: scicode, sweBenchVerified; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy); `claude-opus-5.5` high 39 (evidence bounds 5.3–92.2; missing benchmarks: sweBenchVerified; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy) | Authors meaningful tests and runs them; a weak test passes silently. Priorities: success 40.8%, end_to_end 24.2%, consistency 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. retained qualifying incumbent: highest role fit. |
| git-loopy:docs | 40–46 | lcr, omniscienceNonHallucination | 101K (p95 of 14 runs) | `gpt-6.1-terra` xhigh 36 (evidence bounds 19.8–65.9; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy); `claude-opus-5.5` medium 56 (evidence bounds 26.5–72.6; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy); `gemini-4-hydrogen` high 70 (evidence bounds 7.6–94.6; outside band; missing benchmarks: lcr; II proxy; end_to_end proxy; missing consistency; neutral, not zero; token_appetite proxy) | Source-grounded writing that doc tests check mechanically. Priorities: success 40.8%, end_to_end 24.2%, consistency 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions). |
| git-loopy:chore | 30–38 | terminalBench40, terminalBench41 | 72K (p95 of 16 runs) | `gpt-6.2-sol` low 76 (evidence bounds 48.9–81.1; end_to_end proxy; token_appetite proxy; missing consistency; neutral, not zero); `claude-opus-5.5` low 60 (evidence bounds 33.8–66.0; end_to_end proxy; token_appetite proxy; missing consistency; neutral, not zero); `claude-sonnet-5.5` high 58 (evidence bounds 35.8–68.0; end_to_end proxy; token_appetite proxy; missing consistency; neutral, not zero) | Bounded maintenance whose result is mechanically checked. Priorities: first_answer 40.8%, success 24.2%, end_to_end 15.8%, token_appetite 10.3%, consistency 6.1%, throughput 2.8%. retained qualifying incumbent: highest role fit. |
| git-loopy:bugfix | 51–54 | terminalBench40, terminalBench41, scicode, critpt, critptHard, sweBenchVerified | 174K (p95 of 20 runs) | `gpt-6.3-astra` medium 67 (evidence bounds 10.3–97.2; missing benchmarks: critpt, scicode, sweBenchVerified, terminalBench40; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gemini-4-carbon` medium 51 (evidence bounds 5.0–91.9; missing benchmarks: critpt, scicode, sweBenchVerified; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy); `gpt-6.2-sol` high 44 (evidence bounds 6.2–93.1; missing benchmarks: critpt, scicode, sweBenchVerified; II proxy; missing consistency; neutral, not zero; end_to_end proxy; token_appetite proxy) | Diagnosis; a weaker model ships a plausible wrong fix that goes green (ADR-0035). Priorities: success 40.8%, consistency 24.2%, end_to_end 15.8%, first_answer 10.3%, token_appetite 6.1%, throughput 2.8%. retained qualifying incumbent: highest role fit. |

## Method

- **Candidates**: each current leaderboard variant whose name maps to a model id and effort the role's harness lists; git-loopy roles skip `max`, which git-loopy keeps as its retry rung.
- **Task-fit success** = band fit × mean of the role's benchmarks, normalised across the eligible pool. Band fit is 1 inside the band, falls to 0 at 8 points below the floor, and to 0.5 at 20 points above the ceiling. Below-floor candidates cannot qualify. Prefer in-band candidates before weighted fit; identify above-band alternatives explicitly.
- **Speed fields** are normalised across the qualifying role pool on a log scale; a missing value scores 0.5.
- **Context**: a subagent keeps the default tier unless its p95 working set passes the compaction trigger, then takes `long_context`. git-loopy roles use the default tier. A skill takes the subagent rule, because the Copilot CLI session that runs it chooses its own tier.
- Public leaderboard evidence is not local measured performance. Workloads, harnesses and measurement conditions can be incomparable; latency is a ranking proxy, not local agent-turn seconds.
- Missing metrics are neutral (0.5), not zero. Evidence bounds vary missing, estimated and proxy contributions over 0–1; these are sensitivity bounds, not measured success rates or statistical confidence intervals. Equal rounded fit, overlapping bounds or differing recorded measurement conditions retain a qualifying incumbent. An ineligible incumbent is never retained.
- A scorecard compares public results. Runtime choices still require compatible live settings.
- mirror: partial. Frames the primary dataset; not a separate evaluation.
- aa: ok. Artificial Analysis variant measurements.
- swebench: ok. Checked mini-SWE-agent results, Verified split.
- github: ok. Public task guidance, not account access or a benchmark.

## Coverage gaps

- copilot:explore: claude-sonnet-5.5 medium: below role quality floor 32.
- copilot:explore: gpt-6-luna xhigh: below role quality floor 32.
- copilot:explore: claude-haiku-5.5 high: below role quality floor 32.
- copilot:explore: grok-4.7 low: below role quality floor 32.
- copilot:explore: gpt-6-luna medium: below role quality floor 32.
- copilot:explore: claude-haiku-5.5 xhigh: below role quality floor 32.
- copilot:explore: claude-haiku-5.5 low: below role quality floor 32.
- copilot:explore: claude-opus-5.5 low: below role quality floor 32.
- copilot:explore: gpt-6-luna none: below role quality floor 32.
- copilot:explore: gpt-6-luna max: below role quality floor 32.
- copilot:explore: gpt-6-luna high: below role quality floor 32.
- copilot:explore: gemini-4-hydrogen low: below role quality floor 32.
- copilot:explore: claude-haiku-5.5 medium: below role quality floor 32.
- copilot:explore: claude-sonnet-5.5 low: below role quality floor 32.
- copilot:explore: gpt-6-luna low: below role quality floor 32.
- copilot:explore: gpt-6.1-terra low: below role quality floor 32.
- copilot:general-purpose: claude-sonnet-5.5 medium: below role quality floor 46.
- copilot:general-purpose: gemini-4-neon low: below role quality floor 46.
- copilot:general-purpose: gpt-6.3-astra low: below role quality floor 46.
- copilot:general-purpose: gpt-6-luna xhigh: below role quality floor 46.
- copilot:general-purpose: claude-haiku-5.5 high: below role quality floor 46.
- copilot:general-purpose: grok-4.7 low: below role quality floor 46.
- copilot:general-purpose: claude-sonnet-5.5 high: below role quality floor 46.
- copilot:general-purpose: grok-4.7 high: below role quality floor 46.
- copilot:general-purpose: gpt-6-luna medium: below role quality floor 46.
- copilot:general-purpose: claude-haiku-5.5 xhigh: below role quality floor 46.
- copilot:general-purpose: claude-haiku-5.5 low: below role quality floor 46.
- copilot:general-purpose: claude-opus-5.5 low: below role quality floor 46.
- copilot:general-purpose: grok-4.7 xhigh: below role quality floor 46.
- copilot:general-purpose: gpt-6-luna none: below role quality floor 46.
- copilot:general-purpose: gpt-6-luna max: below role quality floor 46.
- copilot:general-purpose: claude-haiku-5.5 max: below role quality floor 46.
- copilot:general-purpose: gpt-6-luna high: below role quality floor 46.
- copilot:general-purpose: gemini-4-hydrogen low: below role quality floor 46.
- copilot:general-purpose: gpt-6.2-sol low: below role quality floor 46.
- copilot:general-purpose: claude-haiku-5.5 medium: below role quality floor 46.
- copilot:general-purpose: claude-sonnet-5.5 low: below role quality floor 46.
- copilot:general-purpose: gpt-6-luna low: below role quality floor 46.
- copilot:general-purpose: gpt-6.1-terra medium: below role quality floor 46.
- copilot:general-purpose: gpt-6.1-terra low: below role quality floor 46.
- copilot:general-purpose: gpt-6.1-terra xhigh: below role quality floor 46.
- copilot:general-purpose: gpt-6.1-terra high: below role quality floor 46.
- copilot:general-purpose: claude-opus-5.5 medium: below role quality floor 46.
- copilot:general-purpose: gemini-4-hydrogen medium: below role quality floor 46.
- copilot:rubber-duck: claude-sonnet-5.5 medium: below role quality floor 50.
- copilot:rubber-duck: gemini-4-neon low: below role quality floor 50.
- copilot:rubber-duck: gpt-6.3-astra low: below role quality floor 50.
- copilot:rubber-duck: gpt-6-luna xhigh: below role quality floor 50.
- copilot:rubber-duck: claude-haiku-5.5 high: below role quality floor 50.
- copilot:rubber-duck: grok-4.7 low: below role quality floor 50.
- copilot:rubber-duck: claude-sonnet-5.5 high: below role quality floor 50.
- copilot:rubber-duck: grok-4.7 high: below role quality floor 50.
- copilot:rubber-duck: gpt-6-luna medium: below role quality floor 50.
- copilot:rubber-duck: claude-haiku-5.5 xhigh: below role quality floor 50.
- copilot:rubber-duck: claude-haiku-5.5 low: below role quality floor 50.
- copilot:rubber-duck: claude-opus-5.5 low: below role quality floor 50.
- copilot:rubber-duck: grok-4.7 xhigh: below role quality floor 50.
- copilot:rubber-duck: gpt-6-luna none: below role quality floor 50.
- copilot:rubber-duck: gpt-6-luna max: below role quality floor 50.
- copilot:rubber-duck: claude-haiku-5.5 max: below role quality floor 50.
- copilot:rubber-duck: gpt-6-luna high: below role quality floor 50.
- copilot:rubber-duck: gpt-6.2-sol medium: below role quality floor 50.
- copilot:rubber-duck: gemini-4-hydrogen low: below role quality floor 50.
- copilot:rubber-duck: claude-sonnet-5.5 xhigh: below role quality floor 50.
- copilot:rubber-duck: gpt-6.2-sol low: below role quality floor 50.
- copilot:rubber-duck: claude-haiku-5.5 medium: below role quality floor 50.
- copilot:rubber-duck: gpt-6.1-terra max: below role quality floor 50.
- copilot:rubber-duck: claude-sonnet-5.5 low: below role quality floor 50.
- copilot:rubber-duck: gpt-6-luna low: below role quality floor 50.
- copilot:rubber-duck: gpt-6.1-terra medium: below role quality floor 50.
- copilot:rubber-duck: gpt-6.1-terra low: below role quality floor 50.
- copilot:rubber-duck: gemini-4-hydrogen xhigh: below role quality floor 50.
- copilot:rubber-duck: gemini-4-hydrogen high: below role quality floor 50.
- copilot:rubber-duck: gpt-6.1-terra xhigh: below role quality floor 50.
- copilot:rubber-duck: gpt-6.1-terra high: below role quality floor 50.
- copilot:rubber-duck: claude-opus-5.5 medium: below role quality floor 50.
- copilot:rubber-duck: gemini-4-hydrogen medium: below role quality floor 50.
- copilot:rubber-duck: claude-opus-5.5 high: below role quality floor 50.
- copilot:code-review: claude-sonnet-5.5 medium: below role quality floor 51.
- copilot:code-review: gemini-4-neon low: below role quality floor 51.
- copilot:code-review: gpt-6.3-astra low: below role quality floor 51.
- copilot:code-review: gpt-6-luna xhigh: below role quality floor 51.
- copilot:code-review: claude-haiku-5.5 high: below role quality floor 51.
- copilot:code-review: grok-4.7 low: below role quality floor 51.
- copilot:code-review: claude-sonnet-5.5 high: below role quality floor 51.
- copilot:code-review: grok-4.7 high: below role quality floor 51.
- copilot:code-review: gemini-4-neon medium: below role quality floor 51.
- copilot:code-review: gpt-6-luna medium: below role quality floor 51.
- copilot:code-review: claude-haiku-5.5 xhigh: below role quality floor 51.
- copilot:code-review: claude-haiku-5.5 low: below role quality floor 51.
- copilot:code-review: claude-opus-5.5 low: below role quality floor 51.
- copilot:code-review: grok-4.7 xhigh: below role quality floor 51.
- copilot:code-review: gpt-6-luna none: below role quality floor 51.
- copilot:code-review: gpt-6-luna max: below role quality floor 51.
- copilot:code-review: claude-haiku-5.5 max: below role quality floor 51.
- copilot:code-review: gpt-6-luna high: below role quality floor 51.
- copilot:code-review: gpt-6.2-sol medium: below role quality floor 51.
- copilot:code-review: gemini-4-hydrogen low: below role quality floor 51.
- copilot:code-review: claude-sonnet-5.5 xhigh: below role quality floor 51.
- copilot:code-review: gpt-6.2-sol low: below role quality floor 51.
- copilot:code-review: claude-haiku-5.5 medium: below role quality floor 51.
- copilot:code-review: gpt-6.1-terra max: below role quality floor 51.
- copilot:code-review: gemini-4-carbon low: below role quality floor 51.
- copilot:code-review: claude-sonnet-5.5 low: below role quality floor 51.
- copilot:code-review: gpt-6-luna low: below role quality floor 51.
- copilot:code-review: gpt-6.1-terra medium: below role quality floor 51.
- copilot:code-review: gpt-6.1-terra low: below role quality floor 51.
- copilot:code-review: gemini-4-hydrogen xhigh: below role quality floor 51.
- copilot:code-review: gemini-4-hydrogen high: below role quality floor 51.
- copilot:code-review: gpt-6.1-terra xhigh: below role quality floor 51.
- copilot:code-review: gpt-6.1-terra high: below role quality floor 51.
- copilot:code-review: claude-opus-5.5 medium: below role quality floor 51.
- copilot:code-review: gemini-4-hydrogen medium: below role quality floor 51.
- copilot:code-review: claude-opus-5.5 high: below role quality floor 51.
- copilot:research: claude-sonnet-5.5 medium: below role quality floor 46.
- copilot:research: gemini-4-neon low: below role quality floor 46.
- copilot:research: gpt-6.3-astra low: below role quality floor 46.
- copilot:research: gpt-6-luna xhigh: below role quality floor 46.
- copilot:research: claude-haiku-5.5 high: below role quality floor 46.
- copilot:research: grok-4.7 low: below role quality floor 46.
- copilot:research: claude-sonnet-5.5 high: below role quality floor 46.
- copilot:research: grok-4.7 high: below role quality floor 46.
- copilot:research: gpt-6-luna medium: below role quality floor 46.
- copilot:research: claude-haiku-5.5 xhigh: below role quality floor 46.
- copilot:research: claude-haiku-5.5 low: below role quality floor 46.
- copilot:research: claude-opus-5.5 low: below role quality floor 46.
- copilot:research: grok-4.7 xhigh: below role quality floor 46.
- copilot:research: gpt-6-luna none: below role quality floor 46.
- copilot:research: gpt-6-luna max: below role quality floor 46.
- copilot:research: claude-haiku-5.5 max: below role quality floor 46.
- copilot:research: gpt-6-luna high: below role quality floor 46.
- copilot:research: gemini-4-hydrogen low: below role quality floor 46.
- copilot:research: gpt-6.2-sol low: below role quality floor 46.
- copilot:research: claude-haiku-5.5 medium: below role quality floor 46.
- copilot:research: claude-sonnet-5.5 low: below role quality floor 46.
- copilot:research: gpt-6-luna low: below role quality floor 46.
- copilot:research: gpt-6.1-terra medium: below role quality floor 46.
- copilot:research: gpt-6.1-terra low: below role quality floor 46.
- copilot:research: gpt-6.1-terra xhigh: below role quality floor 46.
- copilot:research: gpt-6.1-terra high: below role quality floor 46.
- copilot:research: claude-opus-5.5 medium: below role quality floor 46.
- copilot:research: gemini-4-hydrogen medium: below role quality floor 46.
- copilot:security-review: claude-sonnet-5.5 medium: below role quality floor 51.
- copilot:security-review: gemini-4-neon low: below role quality floor 51.
- copilot:security-review: gpt-6.3-astra low: below role quality floor 51.
- copilot:security-review: gpt-6-luna xhigh: below role quality floor 51.
- copilot:security-review: claude-haiku-5.5 high: below role quality floor 51.
- copilot:security-review: grok-4.7 low: below role quality floor 51.
- copilot:security-review: claude-sonnet-5.5 high: below role quality floor 51.
- copilot:security-review: grok-4.7 high: below role quality floor 51.
- copilot:security-review: gemini-4-neon medium: below role quality floor 51.
- copilot:security-review: gpt-6-luna medium: below role quality floor 51.
- copilot:security-review: claude-haiku-5.5 xhigh: below role quality floor 51.
- copilot:security-review: claude-haiku-5.5 low: below role quality floor 51.
- copilot:security-review: claude-opus-5.5 low: below role quality floor 51.
- copilot:security-review: grok-4.7 xhigh: below role quality floor 51.
- copilot:security-review: gpt-6-luna none: below role quality floor 51.
- copilot:security-review: gpt-6-luna max: below role quality floor 51.
- copilot:security-review: claude-haiku-5.5 max: below role quality floor 51.
- copilot:security-review: gpt-6-luna high: below role quality floor 51.
- copilot:security-review: gpt-6.2-sol medium: below role quality floor 51.
- copilot:security-review: gemini-4-hydrogen low: below role quality floor 51.
- copilot:security-review: claude-sonnet-5.5 xhigh: below role quality floor 51.
- copilot:security-review: gpt-6.2-sol low: below role quality floor 51.
- copilot:security-review: claude-haiku-5.5 medium: below role quality floor 51.
- copilot:security-review: gpt-6.1-terra max: below role quality floor 51.
- copilot:security-review: gemini-4-carbon low: below role quality floor 51.
- copilot:security-review: claude-sonnet-5.5 low: below role quality floor 51.
- copilot:security-review: gpt-6-luna low: below role quality floor 51.
- copilot:security-review: gpt-6.1-terra medium: below role quality floor 51.
- copilot:security-review: gpt-6.1-terra low: below role quality floor 51.
- copilot:security-review: gemini-4-hydrogen xhigh: below role quality floor 51.
- copilot:security-review: gemini-4-hydrogen high: below role quality floor 51.
- copilot:security-review: gpt-6.1-terra xhigh: below role quality floor 51.
- copilot:security-review: gpt-6.1-terra high: below role quality floor 51.
- copilot:security-review: claude-opus-5.5 medium: below role quality floor 51.
- copilot:security-review: gemini-4-hydrogen medium: below role quality floor 51.
- copilot:security-review: claude-opus-5.5 high: below role quality floor 51.
- git-loopy:planning: claude-sonnet-5.5 medium: below role quality floor 51.
- git-loopy:planning: gemini-4-neon low: below role quality floor 51.
- git-loopy:planning: gpt-6.3-astra low: below role quality floor 51.
- git-loopy:planning: gpt-6-luna xhigh: below role quality floor 51.
- git-loopy:planning: claude-haiku-5.5 high: below role quality floor 51.
- git-loopy:planning: grok-4.7 low: below role quality floor 51.
- git-loopy:planning: claude-sonnet-5.5 high: below role quality floor 51.
- git-loopy:planning: grok-4.7 high: below role quality floor 51.
- git-loopy:planning: gemini-4-neon medium: below role quality floor 51.
- git-loopy:planning: gpt-6-luna medium: below role quality floor 51.
- git-loopy:planning: claude-haiku-5.5 xhigh: below role quality floor 51.
- git-loopy:planning: claude-haiku-5.5 low: below role quality floor 51.
- git-loopy:planning: claude-opus-5.5 low: below role quality floor 51.
- git-loopy:planning: grok-4.7 xhigh: below role quality floor 51.
- git-loopy:planning: gpt-6-luna none: below role quality floor 51.
- git-loopy:planning: gpt-6-luna max: below role quality floor 51.
- git-loopy:planning: claude-haiku-5.5 max: below role quality floor 51.
- git-loopy:planning: gpt-6-luna high: below role quality floor 51.
- git-loopy:planning: gpt-6.2-sol medium: below role quality floor 51.
- git-loopy:planning: gemini-4-hydrogen low: below role quality floor 51.
- git-loopy:planning: claude-sonnet-5.5 xhigh: below role quality floor 51.
- git-loopy:planning: gpt-6.2-sol low: below role quality floor 51.
- git-loopy:planning: claude-haiku-5.5 medium: below role quality floor 51.
- git-loopy:planning: gpt-6.1-terra max: below role quality floor 51.
- git-loopy:planning: gemini-4-carbon low: below role quality floor 51.
- git-loopy:planning: claude-sonnet-5.5 low: below role quality floor 51.
- git-loopy:planning: gpt-6-luna low: below role quality floor 51.
- git-loopy:planning: gpt-6.1-terra medium: below role quality floor 51.
- git-loopy:planning: gpt-6.1-terra low: below role quality floor 51.
- git-loopy:planning: gemini-4-hydrogen high: below role quality floor 51.
- git-loopy:planning: gpt-6.1-terra xhigh: below role quality floor 51.
- git-loopy:planning: gpt-6.1-terra high: below role quality floor 51.
- git-loopy:planning: claude-opus-5.5 medium: below role quality floor 51.
- git-loopy:planning: gemini-4-hydrogen medium: below role quality floor 51.
- git-loopy:planning: claude-opus-5.5 high: below role quality floor 51.
- git-loopy:implementation: claude-sonnet-5.5 medium: below role quality floor 46.
- git-loopy:implementation: gemini-4-neon low: below role quality floor 46.
- git-loopy:implementation: gpt-6.3-astra low: below role quality floor 46.
- git-loopy:implementation: gpt-6-luna xhigh: below role quality floor 46.
- git-loopy:implementation: claude-haiku-5.5 high: below role quality floor 46.
- git-loopy:implementation: grok-4.7 low: below role quality floor 46.
- git-loopy:implementation: claude-sonnet-5.5 high: below role quality floor 46.
- git-loopy:implementation: grok-4.7 high: below role quality floor 46.
- git-loopy:implementation: gpt-6-luna medium: below role quality floor 46.
- git-loopy:implementation: claude-haiku-5.5 xhigh: below role quality floor 46.
- git-loopy:implementation: claude-haiku-5.5 low: below role quality floor 46.
- git-loopy:implementation: claude-opus-5.5 low: below role quality floor 46.
- git-loopy:implementation: grok-4.7 xhigh: below role quality floor 46.
- git-loopy:implementation: gpt-6-luna none: below role quality floor 46.
- git-loopy:implementation: gpt-6-luna max: below role quality floor 46.
- git-loopy:implementation: claude-haiku-5.5 max: below role quality floor 46.
- git-loopy:implementation: gpt-6-luna high: below role quality floor 46.
- git-loopy:implementation: gemini-4-hydrogen low: below role quality floor 46.
- git-loopy:implementation: gpt-6.2-sol low: below role quality floor 46.
- git-loopy:implementation: claude-haiku-5.5 medium: below role quality floor 46.
- git-loopy:implementation: claude-sonnet-5.5 low: below role quality floor 46.
- git-loopy:implementation: gpt-6-luna low: below role quality floor 46.
- git-loopy:implementation: gpt-6.1-terra medium: below role quality floor 46.
- git-loopy:implementation: gpt-6.1-terra low: below role quality floor 46.
- git-loopy:implementation: gpt-6.1-terra xhigh: below role quality floor 46.
- git-loopy:implementation: gpt-6.1-terra high: below role quality floor 46.
- git-loopy:implementation: claude-opus-5.5 medium: below role quality floor 46.
- git-loopy:implementation: gemini-4-hydrogen medium: below role quality floor 46.
- git-loopy:test: claude-sonnet-5.5 medium: below role quality floor 46.
- git-loopy:test: gemini-4-neon low: below role quality floor 46.
- git-loopy:test: gpt-6.3-astra low: below role quality floor 46.
- git-loopy:test: gpt-6-luna xhigh: below role quality floor 46.
- git-loopy:test: claude-haiku-5.5 high: below role quality floor 46.
- git-loopy:test: grok-4.7 low: below role quality floor 46.
- git-loopy:test: claude-sonnet-5.5 high: below role quality floor 46.
- git-loopy:test: grok-4.7 high: below role quality floor 46.
- git-loopy:test: gpt-6-luna medium: below role quality floor 46.
- git-loopy:test: claude-haiku-5.5 xhigh: below role quality floor 46.
- git-loopy:test: claude-haiku-5.5 low: below role quality floor 46.
- git-loopy:test: claude-opus-5.5 low: below role quality floor 46.
- git-loopy:test: grok-4.7 xhigh: below role quality floor 46.
- git-loopy:test: gpt-6-luna none: below role quality floor 46.
- git-loopy:test: gpt-6-luna max: below role quality floor 46.
- git-loopy:test: claude-haiku-5.5 max: below role quality floor 46.
- git-loopy:test: gpt-6-luna high: below role quality floor 46.
- git-loopy:test: gemini-4-hydrogen low: below role quality floor 46.
- git-loopy:test: gpt-6.2-sol low: below role quality floor 46.
- git-loopy:test: claude-haiku-5.5 medium: below role quality floor 46.
- git-loopy:test: claude-sonnet-5.5 low: below role quality floor 46.
- git-loopy:test: gpt-6-luna low: below role quality floor 46.
- git-loopy:test: gpt-6.1-terra medium: below role quality floor 46.
- git-loopy:test: gpt-6.1-terra low: below role quality floor 46.
- git-loopy:test: gpt-6.1-terra xhigh: below role quality floor 46.
- git-loopy:test: gpt-6.1-terra high: below role quality floor 46.
- git-loopy:test: claude-opus-5.5 medium: below role quality floor 46.
- git-loopy:test: gemini-4-hydrogen medium: below role quality floor 46.
- git-loopy:docs: claude-sonnet-5.5 medium: below role quality floor 40.
- git-loopy:docs: gemini-4-neon low: below role quality floor 40.
- git-loopy:docs: gpt-6.3-astra low: below role quality floor 40.
- git-loopy:docs: gpt-6-luna xhigh: below role quality floor 40.
- git-loopy:docs: claude-haiku-5.5 high: below role quality floor 40.
- git-loopy:docs: grok-4.7 low: below role quality floor 40.
- git-loopy:docs: claude-sonnet-5.5 high: below role quality floor 40.
- git-loopy:docs: grok-4.7 high: below role quality floor 40.
- git-loopy:docs: gpt-6-luna medium: below role quality floor 40.
- git-loopy:docs: claude-haiku-5.5 xhigh: below role quality floor 40.
- git-loopy:docs: claude-haiku-5.5 low: below role quality floor 40.
- git-loopy:docs: claude-opus-5.5 low: below role quality floor 40.
- git-loopy:docs: grok-4.7 xhigh: below role quality floor 40.
- git-loopy:docs: gpt-6-luna none: below role quality floor 40.
- git-loopy:docs: gpt-6-luna max: below role quality floor 40.
- git-loopy:docs: claude-haiku-5.5 max: below role quality floor 40.
- git-loopy:docs: gpt-6-luna high: below role quality floor 40.
- git-loopy:docs: gemini-4-hydrogen low: below role quality floor 40.
- git-loopy:docs: gpt-6.2-sol low: below role quality floor 40.
- git-loopy:docs: claude-haiku-5.5 medium: below role quality floor 40.
- git-loopy:docs: claude-sonnet-5.5 low: below role quality floor 40.
- git-loopy:docs: gpt-6-luna low: below role quality floor 40.
- git-loopy:docs: gpt-6.1-terra medium: below role quality floor 40.
- git-loopy:docs: gpt-6.1-terra low: below role quality floor 40.
- git-loopy:docs: gpt-6.1-terra high: below role quality floor 40.
- git-loopy:docs: gemini-4-hydrogen medium: below role quality floor 40.
- git-loopy:chore: claude-sonnet-5.5 medium: below role quality floor 30.
- git-loopy:chore: gpt-6-luna xhigh: below role quality floor 30.
- git-loopy:chore: claude-haiku-5.5 high: below role quality floor 30.
- git-loopy:chore: grok-4.7 low: below role quality floor 30.
- git-loopy:chore: gpt-6-luna medium: below role quality floor 30.
- git-loopy:chore: claude-haiku-5.5 low: below role quality floor 30.
- git-loopy:chore: gpt-6-luna none: below role quality floor 30.
- git-loopy:chore: gpt-6-luna max: below role quality floor 30.
- git-loopy:chore: gpt-6-luna high: below role quality floor 30.
- git-loopy:chore: gemini-4-hydrogen low: below role quality floor 30.
- git-loopy:chore: claude-haiku-5.5 medium: below role quality floor 30.
- git-loopy:chore: claude-sonnet-5.5 low: below role quality floor 30.
- git-loopy:chore: gpt-6-luna low: below role quality floor 30.
- git-loopy:chore: gpt-6.1-terra low: below role quality floor 30.
- git-loopy:bugfix: claude-sonnet-5.5 medium: below role quality floor 51.
- git-loopy:bugfix: gemini-4-neon low: below role quality floor 51.
- git-loopy:bugfix: gpt-6.3-astra low: below role quality floor 51.
- git-loopy:bugfix: gpt-6-luna xhigh: below role quality floor 51.
- git-loopy:bugfix: claude-haiku-5.5 high: below role quality floor 51.
- git-loopy:bugfix: grok-4.7 low: below role quality floor 51.
- git-loopy:bugfix: claude-sonnet-5.5 high: below role quality floor 51.
- git-loopy:bugfix: grok-4.7 high: below role quality floor 51.
- git-loopy:bugfix: gemini-4-neon medium: below role quality floor 51.
- git-loopy:bugfix: gpt-6-luna medium: below role quality floor 51.
- git-loopy:bugfix: claude-haiku-5.5 xhigh: below role quality floor 51.
- git-loopy:bugfix: claude-haiku-5.5 low: below role quality floor 51.
- git-loopy:bugfix: claude-opus-5.5 low: below role quality floor 51.
- git-loopy:bugfix: grok-4.7 xhigh: below role quality floor 51.
- git-loopy:bugfix: gpt-6-luna none: below role quality floor 51.
- git-loopy:bugfix: gpt-6-luna max: below role quality floor 51.
- git-loopy:bugfix: claude-haiku-5.5 max: below role quality floor 51.
- git-loopy:bugfix: gpt-6-luna high: below role quality floor 51.
- git-loopy:bugfix: gpt-6.2-sol medium: below role quality floor 51.
- git-loopy:bugfix: gemini-4-hydrogen low: below role quality floor 51.
- git-loopy:bugfix: claude-sonnet-5.5 xhigh: below role quality floor 51.
- git-loopy:bugfix: gpt-6.2-sol low: below role quality floor 51.
- git-loopy:bugfix: claude-haiku-5.5 medium: below role quality floor 51.
- git-loopy:bugfix: gpt-6.1-terra max: below role quality floor 51.
- git-loopy:bugfix: gemini-4-carbon low: below role quality floor 51.
- git-loopy:bugfix: claude-sonnet-5.5 low: below role quality floor 51.
- git-loopy:bugfix: gpt-6-luna low: below role quality floor 51.
- git-loopy:bugfix: gpt-6.1-terra medium: below role quality floor 51.
- git-loopy:bugfix: gpt-6.1-terra low: below role quality floor 51.
- git-loopy:bugfix: gemini-4-hydrogen high: below role quality floor 51.
- git-loopy:bugfix: gpt-6.1-terra xhigh: below role quality floor 51.
- git-loopy:bugfix: gpt-6.1-terra high: below role quality floor 51.
- git-loopy:bugfix: claude-opus-5.5 medium: below role quality floor 51.
- git-loopy:bugfix: gemini-4-hydrogen medium: below role quality floor 51.
- git-loopy:bugfix: claude-opus-5.5 high: below role quality floor 51.
- git-loopy:review: claude-sonnet-5.5 medium: below role quality floor 51.
- git-loopy:review: gemini-4-neon low: below role quality floor 51.
- git-loopy:review: gpt-6.3-astra low: below role quality floor 51.
- git-loopy:review: gpt-6-luna xhigh: below role quality floor 51.
- git-loopy:review: claude-haiku-5.5 high: below role quality floor 51.
- git-loopy:review: grok-4.7 low: below role quality floor 51.
- git-loopy:review: claude-sonnet-5.5 high: below role quality floor 51.
- git-loopy:review: grok-4.7 high: below role quality floor 51.
- git-loopy:review: gemini-4-neon medium: below role quality floor 51.
- git-loopy:review: gpt-6-luna medium: below role quality floor 51.
- git-loopy:review: claude-haiku-5.5 xhigh: below role quality floor 51.
- git-loopy:review: claude-haiku-5.5 low: below role quality floor 51.
- git-loopy:review: claude-opus-5.5 low: below role quality floor 51.
- git-loopy:review: grok-4.7 xhigh: below role quality floor 51.
- git-loopy:review: gpt-6-luna none: below role quality floor 51.
- git-loopy:review: gpt-6-luna max: below role quality floor 51.
- git-loopy:review: claude-haiku-5.5 max: below role quality floor 51.
- git-loopy:review: gpt-6-luna high: below role quality floor 51.
- git-loopy:review: gpt-6.2-sol medium: below role quality floor 51.
- git-loopy:review: gemini-4-hydrogen low: below role quality floor 51.
- git-loopy:review: claude-sonnet-5.5 xhigh: below role quality floor 51.
- git-loopy:review: gpt-6.2-sol low: below role quality floor 51.
- git-loopy:review: claude-haiku-5.5 medium: below role quality floor 51.
- git-loopy:review: gpt-6.1-terra max: below role quality floor 51.
- git-loopy:review: gemini-4-carbon low: below role quality floor 51.
- git-loopy:review: claude-sonnet-5.5 low: below role quality floor 51.
- git-loopy:review: gpt-6-luna low: below role quality floor 51.
- git-loopy:review: gpt-6.1-terra medium: below role quality floor 51.
- git-loopy:review: gpt-6.1-terra low: below role quality floor 51.
- git-loopy:review: gemini-4-hydrogen high: below role quality floor 51.
- git-loopy:review: gpt-6.1-terra xhigh: below role quality floor 51.
- git-loopy:review: gpt-6.1-terra high: below role quality floor 51.
- git-loopy:review: claude-opus-5.5 medium: below role quality floor 51.
- git-loopy:review: gemini-4-hydrogen medium: below role quality floor 51.
- git-loopy:review: claude-opus-5.5 high: below role quality floor 51.
- Retired on the leaderboard, so unscored: none.
- No comparable result at a supported effort: claude-haiku-4.5, claude-sonnet-5, gpt-5.3-codex, gpt-5.6-luna, gpt-5.6-sol, gpt-5.6-sol-fast, gpt-6-astra, gpt-6-sol, gpt-6.1-sol, gpt-6.2-astra, mai-code-2, mai-code-2-flash, mai-code-2.1.

## Unmet prompt demand

- git-loopy:implementation: 201K needed; 200K supported.

## Skill change reasons

- /ask: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /capacity: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /chief-of-staff: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /code-review: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /codebase-design: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /customize: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /deploy-model: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /diagnosing-bugs: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /domain-modeling: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /ghcp-handoff: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /git-workflow-and-versioning: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /github-repo-setup: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /grill-me: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /grill-with-docs: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /grilling: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /handoff: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /implement: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /implement-spec: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /improve-codebase-architecture: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /loop-me: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /mermaid-diagrams: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /microsoft-code-reference: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /microsoft-docs: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /microsoft-foundry: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /model-roster: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /model-routing: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /model-scorecard: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /perfect-docs: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /playwright-cli: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /pr: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /preset: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /prototype: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /push: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /research: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /retro: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /setup-git-loopy-skills: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /show-me: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /software-factory: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /sync-branch: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /tdd: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /teach: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /to-questionnaire: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /to-spec: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /to-tickets: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /triage: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /wait-what: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /wayfinder: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.
- /wizard: retained qualifying incumbent: inconclusive difference (equal rounded fit, overlapping missing/proxy evidence bounds or incomparable conditions).
- /writing-for-agents: replaced: incumbent ineligible under current harness, role, effort, diversity or quality constraints.

## Unapplied changes

- Built-in subagent and git-loopy runtime settings remain recommendations; no settings or active session changed.
- Catalog picks require successful shared-writer projection and effective readback by build.sh.
