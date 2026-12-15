# Model scorecard

Generated 2026-12-15T21:41+00:00 by `/model-scorecard`; regenerate rather than edit.
Leaderboard: https://artificialanalysis.ai/embed/llm-leaderboard, captured 2026-12-15T21:41:05+00:00: 299 current models; 9 table rows matched the dataset with 0 conflicts.
Harnesses: installed `copilot` 1.0.128-0 (subagents) and git-loopy's SDK CLI 1.0.112 (task types). Compaction triggers at 0.804 of the window.

**Score** is 1–100 fit for the role, weighted by rank (rank-order centroid): Time to first answer token 40.8 · Task-fit success 24.2 · End-to-end time 15.8 · Token appetite 10.3 · Consistency 6.1 · Output tokens/s 2.8.
**Context** is the prompt cap the recommended tier gives that model. **II** is the Intelligence Index.

## Copilot built-in subagents

Apply with `/subagents`, or `subagents.agents.<agent>` in `~/.copilot/settings.json`: `model`, `effortLevel`, `contextTier`. **Now** reads `~/.copilot/settings.json`; rubber-duck avoids the vendor of the main session model, `gpt-6.3-astra`.

| Agent | Model | Effort | Context | Score | II | Runner-up | Now |
|---|---|---|---|---|---|---|---|
| explore | `gpt-6.2-sol` | low | 272K default | 82 | 40.6 | `gpt-6.3-astra` low (82) | gpt-6-luna low long_context |
| task | `claude-sonnet-5.5` | medium | 200K default | 74 | 30.9 | `claude-opus-5.5` low (74) | gpt-6.1-terra low default |
| general-purpose | `gemini-4-hydrogen` | high | 983K default | 69 | 51.0 | `claude-opus-5.5` medium (65) | gpt-6.1-sol medium default |
| rubber-duck | `gemini-4-carbon` | low | 200K default | 72 | 54.2 | `gemini-4-hydrogen` high (68) | gpt-6.1-sol medium default |
| code-review | `gpt-6.2-sol` | medium | 272K default | 78 | 52.4 | `gpt-6.2-sol` high (65) | claude-opus-5.5 high default |
| research | `gpt-6.2-sol` | medium | 272K default | 74 | 52.4 | `gemini-4-hydrogen` high (70) | gpt-6.1-sol medium long_context |
| security-review | `gpt-6.2-sol` | medium | 272K default | 78 | 52.4 | `gemini-4-carbon` low (72) | gpt-6-astra high long_context |

## git-loopy task types

Apply with `[routing.<type>]` `model` and `effort` in git-loopy's `config.toml`. `context_tier` is run-level (ADR-0017), so Context shows each model's default-tier cap. **Now** reads `~/code/github/bradcstevens/git-loopy/git-loopy/config.toml`.

| Task type | Model | Effort | Context | Score | II | Runner-up | Now |
|---|---|---|---|---|---|---|---|
| planning | `gpt-6.2-sol` | medium | 272K default | 80 | 52.4 | `gemini-4-carbon` low (72) | gpt-6-astra medium long_context |
| review | `gpt-6.2-sol` | medium | 272K default | 78 | 52.4 | `gpt-6.2-sol` high (65) | claude-opus-5.5 high long_context |
| implementation | `gemini-4-hydrogen` | high | 983K default | 69 | 51.0 | `claude-opus-5.5` medium (65) | gpt-6.1-sol medium long_context |
| test | `gemini-4-hydrogen` | high | 983K default | 69 | 51.0 | `claude-opus-5.5` medium (65) | gpt-6.1-sol medium long_context |
| docs | `gpt-6.2-sol` | low | 272K default | 82 | 40.6 | `gpt-6.3-astra` low (82) | gpt-6-astra low long_context |
| chore | `claude-sonnet-5.5` | medium | 200K default | 74 | 30.9 | `claude-opus-5.5` low (74) | gpt-6.1-sol low long_context |
| bugfix | `gpt-6.2-sol` | medium | 272K default | 81 | 52.4 | `claude-opus-5.5` high (58) | gpt-6-astra medium long_context |

## SDLC task types

Each common software-lifecycle task maps to the role whose work it is; its row repeats that role's pick.

| Task | Covers | Role | Model | Effort | Context | Score |
|---|---|---|---|---|---|---|
| Requirements and planning | Turn a goal into a spec and sequenced tickets | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 |
| Architecture and design | Choose structure, interfaces and record decisions | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 |
| Plan critique | Stress-test a plan or design before building it | copilot:rubber-duck | `gemini-4-carbon` | low | 200K default | 72 |
| Codebase exploration | Find code and answer how-it-works questions | copilot:explore | `gpt-6.2-sol` | low | 272K default | 82 |
| Technical research | Investigate APIs, libraries and prior art with sources | copilot:research | `gpt-6.2-sol` | medium | 272K default | 74 |
| Feature implementation | Write new behaviour end to end | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 69 |
| Refactoring | Restructure code without changing behaviour | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 69 |
| Migrations and upgrades | Move code to a new framework, API or version | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 69 |
| Bug fixing | Reproduce, diagnose, repair and regress a defect | git-loopy:bugfix | `gpt-6.2-sol` | medium | 272K default | 81 |
| Performance work | Measure, find and remove a bottleneck | git-loopy:bugfix | `gpt-6.2-sol` | medium | 272K default | 81 |
| Incident triage | Diagnose a production failure under time pressure | git-loopy:bugfix | `gpt-6.2-sol` | medium | 272K default | 81 |
| Test authoring | Write unit, integration and regression tests | git-loopy:test | `gemini-4-hydrogen` | high | 983K default | 69 |
| Build, test and CI runs | Run suites and builds and report failures | copilot:task | `claude-sonnet-5.5` | medium | 200K default | 74 |
| Code review | Find defects in a diff before it merges | copilot:code-review | `gpt-6.2-sol` | medium | 272K default | 78 |
| Security review | Find exploitable vulnerabilities in a change | copilot:security-review | `gpt-6.2-sol` | medium | 272K default | 78 |
| Documentation | Write READMEs, guides and reference docs | git-loopy:docs | `gpt-6.2-sol` | low | 272K default | 82 |
| Dependency and config maintenance | Bump dependencies and adjust configuration | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 |
| Release chores | Version, changelog and publish steps | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 |

## Skills

Each git-loopy-skills skill inherits its role's pick and names it in its `SKILL.md` header as `model`, `effort` and `context`, the settings to choose in `/model` before running it. The scorecard build automatically synchronizes these headers and same-named agents; **Now** records the pre-application header. Context fits the skill's own p95 main-session working set once it has 5 local runs, else its role's. **Now** reads each header under `~/code/github/bradcstevens/git-loopy-skills/skills`.

| Skill | Role | Model | Effort | Context | Score | Working set | Now |
|---|---|---|---|---|---|---|---|
| ask | copilot:task | `claude-sonnet-5.5` | medium | 200K default | 74 | 70K (copilot:task profile estimate) | gpt-6.1-sol low 272K |
| capacity | copilot:task | `claude-sonnet-5.5` | medium | 200K default | 74 | 70K (copilot:task profile estimate) | gpt-6.1-sol low 272K |
| chief-of-staff | git-loopy:planning | `gpt-6.2-sol` | medium | 1050K long_context | 80 | 707K (p95 of 6 /chief-of-staff runs) | auto max |
| code-review | copilot:code-review | `gpt-6.2-sol` | medium | 272K default | 78 | 102K (copilot:code-review p95 of 277 runs) | — |
| codebase-design | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | claude-opus-5.5 high 1050K |
| customize | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 | 72K (git-loopy:chore p95 of 16 runs) | gpt-6.1-sol low 272K |
| deploy-model | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 | 72K (git-loopy:chore p95 of 16 runs) | gpt-6.1-sol low 272K |
| diagnosing-bugs | git-loopy:bugfix | `gpt-6.2-sol` | medium | 272K default | 81 | 174K (git-loopy:bugfix p95 of 20 runs) | claude-opus-5.5 xhigh 1050K |
| domain-modeling | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | gpt-6-astra medium 272K |
| ghcp-handoff | copilot:task | `claude-sonnet-5.5` | medium | 200K default | 74 | 70K (copilot:task profile estimate) | gpt-6.1-sol low 272K |
| git-workflow-and-versioning | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 | 72K (git-loopy:chore p95 of 16 runs) | gpt-6.1-sol low 272K |
| github-repo-setup | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 | 72K (git-loopy:chore p95 of 16 runs) | gpt-6.1-sol low 272K |
| grill-me | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | gpt-6.1-terra low 272K |
| grill-with-docs | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | claude-opus-5.5 xhigh 1050K |
| grilling | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | claude-opus-5.5 xhigh 1050K |
| handoff | git-loopy:docs | `gpt-6.2-sol` | low | 1050K long_context | 82 | 431K (p95 of 7 /handoff runs) | gpt-6.1-sol low 272K |
| implement | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 69 | 716K (p95 of 15 /implement runs) | gpt-6.1-terra low 272K |
| implement-spec | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 69 | 201K (git-loopy:implementation p95 of 320 runs) | claude-opus-5.5 xhigh 1M |
| improve-codebase-architecture | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | gpt-6-astra medium 272K |
| loop-me | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | gpt-6-astra medium 272K |
| mermaid-diagrams | git-loopy:docs | `gpt-6.2-sol` | low | 272K default | 82 | 101K (git-loopy:docs p95 of 11 runs) | gpt-6-astra low 272K |
| microsoft-code-reference | copilot:research | `gpt-6.2-sol` | medium | 272K default | 74 | 183K (copilot:research p95 of 50 runs) | gpt-6.1-terra low 272K |
| microsoft-docs | copilot:research | `gpt-6.2-sol` | medium | 272K default | 74 | 183K (copilot:research p95 of 50 runs) | gpt-6.1-terra low 922K |
| microsoft-foundry | copilot:general-purpose | `gemini-4-hydrogen` | high | 983K default | 69 | 219K (copilot:general-purpose p95 of 254 runs) | gpt-6.1-sol medium 272K |
| model-scorecard | copilot:task | `claude-sonnet-5.5` | medium | 200K default | 74 | 70K (copilot:task profile estimate) | gpt-6.1-sol low 272K |
| perfect-docs | git-loopy:docs | `gpt-6.2-sol` | low | 272K default | 82 | 101K (git-loopy:docs p95 of 11 runs) | gpt-6-astra low 272K |
| playwright-cli | copilot:task | `claude-sonnet-5.5` | medium | 200K default | 74 | 70K (copilot:task profile estimate) | gpt-6.1-sol low 272K |
| pr | git-loopy:docs | `gpt-6.2-sol` | low | 272K default | 82 | 101K (git-loopy:docs p95 of 11 runs) | gpt-6.1-terra low 272K |
| preset | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 | 72K (git-loopy:chore p95 of 16 runs) | gpt-6.1-sol low 272K |
| prototype | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 69 | 201K (git-loopy:implementation p95 of 320 runs) | gpt-6.1-sol medium 272K |
| push | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 | 72K (git-loopy:chore p95 of 16 runs) | — |
| research | copilot:research | `gpt-6.2-sol` | medium | 272K default | 74 | 183K (copilot:research p95 of 50 runs) | gpt-6.1-sol medium 922K |
| retro | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | claude-opus-5.5 xhigh 1M |
| set-task-models | copilot:research | `gpt-6.2-sol` | medium | 272K default | 74 | 183K (copilot:research p95 of 50 runs) | gpt-6.1-terra low 272K |
| setup-git-loopy-skills | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 | 72K (git-loopy:chore p95 of 16 runs) | gpt-6.1-sol low 272K |
| show-me | git-loopy:docs | `gpt-6.2-sol` | low | 272K default | 82 | 101K (git-loopy:docs p95 of 11 runs) | gpt-6-astra low 272K |
| software-factory | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | gpt-6-astra medium 272K |
| sync-model-roster | git-loopy:chore | `claude-sonnet-5.5` | medium | 200K default | 74 | 72K (git-loopy:chore p95 of 16 runs) | gpt-6.1-sol low 272K |
| tdd | git-loopy:test | `gemini-4-hydrogen` | high | 983K default | 69 | 162K (git-loopy:test p95 of 30 runs) | — |
| teach | git-loopy:docs | `gpt-6.2-sol` | low | 272K default | 82 | 101K (git-loopy:docs p95 of 11 runs) | gpt-6-astra low 272K |
| to-questionnaire | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | gpt-6-astra medium 272K |
| to-spec | git-loopy:planning | `gpt-6.2-sol` | medium | 1050K long_context | 80 | 501K (p95 of 6 /to-spec runs) | gpt-6-astra high 1050K |
| to-tickets | git-loopy:planning | `gpt-6.2-sol` | medium | 1050K long_context | 80 | 766K (p95 of 6 /to-tickets runs) | gpt-6-astra medium 1050K |
| triage | git-loopy:planning | `gpt-6.2-sol` | medium | 1050K long_context | 80 | 591K (p95 of 5 /triage runs) | gpt-6-astra medium 1050K |
| wait-what | git-loopy:docs | `gpt-6.2-sol` | low | 272K default | 82 | 101K (git-loopy:docs p95 of 11 runs) | gpt-6-astra low 272K |
| wayfinder | git-loopy:planning | `gpt-6.2-sol` | medium | 272K default | 80 | 170K (git-loopy:planning profile estimate) | claude-opus-5.5 xhigh 1050K |
| wizard | git-loopy:implementation | `gemini-4-hydrogen` | high | 983K default | 69 | 201K (git-loopy:implementation p95 of 320 runs) | gpt-6.1-terra low 272K |
| writing-for-agents | git-loopy:docs | `gpt-6.2-sol` | low | 272K default | 82 | 101K (git-loopy:docs p95 of 11 runs) | claude-opus-5.5 xhigh 1M |

## Evidence per role

| Role | II band | Benchmarks | Working set | Top three | Why |
|---|---|---|---|---|---|
| copilot:explore | 32–44 | lcr, omniscienceNonHallucination | 59K (p95 of 15 runs) | `gpt-6.2-sol` low 82, `gpt-6.3-astra` low 82, `gpt-6.1-terra` medium 76 | Read-only search and synthesis across many short lookups; latency decides the run. |
| copilot:task | 30–40 | terminalBench40, ifbench | 70K (profile estimate) | `claude-sonnet-5.5` medium 74, `claude-opus-5.5` low 74, `gpt-6.1-terra` medium 73 | Runs bounded commands and reports the result faithfully. |
| copilot:general-purpose | 46–52 | terminalBench40, scicode | 219K (p95 of 254 runs) | `gemini-4-hydrogen` high 69, `claude-opus-5.5` medium 65, `claude-opus-5.5` high 58 | Autonomous multi-step coding with full tools; the same work as git-loopy implementation. |
| copilot:rubber-duck | 50–56 | hle, critpt, gdpvalNormalized | 150K (profile estimate) | `gemini-4-carbon` low 72, `gemini-4-hydrogen` high 68, `gemini-4-neon` medium 66; excludes OpenAI | Independent critique; a different vendor from the main session model supplies the independence. |
| copilot:code-review | 51–56 | scicode, terminalBench40, omniscienceNonHallucination | 102K (p95 of 277 runs) | `gpt-6.2-sol` medium 78, `gpt-6.2-sol` high 65, `claude-opus-5.5` high 55; excludes Google | Finds genuine defects with few false positives; reviews a different vendor's code. |
| copilot:research | 46–54 | hle, lcr, omniscienceNonHallucination, gdpvalNormalized | 183K (p95 of 50 runs) | `gpt-6.2-sol` medium 74, `gemini-4-hydrogen` high 70, `claude-opus-5.5` medium 65 | Searches, verifies and synthesises sources; long reads reward context reasoning and factual reliability. |
| copilot:security-review | 51–56 | scicode, terminalBench40, critpt, omniscienceNonHallucination | 188K (profile estimate) | `gpt-6.2-sol` medium 78, `gemini-4-carbon` low 72, `gemini-4-neon` medium 66 | Finds exploitable defects without noise; a miss is silent. |
| git-loopy:planning | 51–56 | gdpvalNormalized, lcr, hle | 170K (profile estimate) | `gpt-6.2-sol` medium 80, `gemini-4-carbon` low 72, `gpt-6.2-sol` high 68 | Decides what gets built; a wrong plan passes every test. |
| git-loopy:review | 51–56 | scicode, terminalBench40, omniscienceNonHallucination | 188K (profile estimate) | `gpt-6.2-sol` medium 78, `gpt-6.2-sol` high 65, `claude-opus-5.5` high 55; excludes Google | Judges whether work was built right, read-only: the Orchestrator alone publishes and closes (ADR-0072); cross-vendor review holds by construction (ADR-0048). |
| git-loopy:implementation | 46–52 | terminalBench40, scicode | 201K (p95 of 320 runs) | `gemini-4-hydrogen` high 69, `claude-opus-5.5` medium 65, `claude-opus-5.5` high 58 | Writes most of the code; tests make failure visible. Runs converged ~70% at II 46+ and 34% at II 34. |
| git-loopy:test | 46–51 | terminalBench40, scicode | 162K (p95 of 30 runs) | `gemini-4-hydrogen` high 69, `claude-opus-5.5` medium 65, `claude-sonnet-5.5` xhigh 55 | Authors meaningful tests and runs them; a weak test passes silently. |
| git-loopy:docs | 40–46 | lcr, omniscienceNonHallucination | 101K (p95 of 11 runs) | `gpt-6.2-sol` low 82, `gpt-6.3-astra` low 82, `gemini-4-hydrogen` medium 73 | Source-grounded writing that doc tests check mechanically. |
| git-loopy:chore | 30–38 | terminalBench40 | 72K (p95 of 16 runs) | `claude-sonnet-5.5` medium 74, `claude-opus-5.5` low 74, `grok-4.7` low 64 | Bounded maintenance whose result is mechanically checked. |
| git-loopy:bugfix | 51–54 | terminalBench40, scicode, critpt | 174K (p95 of 20 runs) | `gpt-6.2-sol` medium 81, `claude-opus-5.5` high 58, `gpt-6.3-astra` medium 80 | Diagnosis; a weaker model ships a plausible wrong fix that goes green (ADR-0035). |

## Method

- **Candidates**: each current leaderboard variant whose name maps to a model id and effort the role's harness lists; git-loopy roles skip `max`, which git-loopy keeps as its retry rung.
- **Task-fit success** = band fit × (0.5 + 0.5 × mean of the role's benchmarks, normalised across the pool). Band fit is 1 inside the band, falls to 0 at 8 points below the floor, and to 0.5 at 20 points above the ceiling. The pick is the best-scoring in-band candidate.
- **Speed fields** are normalised across the harness's pool on a log scale; a missing value scores 0.5.
- **Context**: a subagent keeps the default tier unless its p95 working set passes the compaction trigger, then takes `long_context`. git-loopy roles use the default tier. A skill takes the subagent rule, because the Copilot CLI session that runs it chooses its own tier.
- Leaderboard latency ranks models; real agent turns think less, so read the speed fields as order, not seconds.

## Coverage gaps

- Retired on the leaderboard, so unscored: none.
- Not on the leaderboard: avocet, claude-haiku-4.5, claude-sonnet-5, gpt-5.3-codex, gpt-5.6-luna, gpt-5.6-sol, gpt-5.6-sol-fast, gpt-6-astra, gpt-6-sol, gpt-6.1-sol, gpt-6.2-astra, mai-code-1.1-flash, mai-code-2, mai-code-2-flash.
