# The recommended routing table is retuned, and no routed pair spends the escalation rung

**Status:** accepted

**Accepted-design amendment:** [ADR-0057](0057-live-evidence-guides-per-issue-routing.md)
permits `max` on a dynamic first attempt and reselects on eligible retries rather than
reserving a fixed rung. Dynamic defaults do not inherit this table's historical model/vendor
preferences; the optional static recipe is unchanged. Delivery is judged against the amendment.

Supersedes the **values** in [ADR-0035](0035-the-locked-routing-table.md). Every **rule**
ADR-0035 established stands unchanged, including the MUST it put in §14 of the Wrapper
contract.

`RECOMMENDED_ROUTING` is the table `git-loopy init` and `config routing use-recommended`
seed. The most recent retune comes first.

## Inventory-first retune: 2026-12-19

The maintainer adopted the `/model-routing refresh` preview for the recommended
Static recipe and the tracked project Config. This supersedes the November values,
not the constraints. Start with the authenticated SDK listing (CLI `1.0.112`),
then match public measurements to the exact model and effort. A public listing
does not establish access. The [Hugging Face embed](https://huggingface.co/spaces/ArtificialAnalysis/LLM-Performance-Leaderboard)
and [Artificial Analysis](https://artificialanalysis.ai/embed/llm-leaderboard)
show the same experiment, not independent votes.

| Task type | Model | Effort | Intelligence Index |
| --- | --- | --- | ---: |
| `planning` | `gemini-4-carbon` | `medium` | 53.4 |
| `review` | `claude-opus-5.5` | `xhigh` | 53.6 |
| `implementation` | `gemini-4-carbon` | `low` | 50.2 |
| `test` | `gemini-4-carbon` | `low` | 50.2 |
| `docs` | `gpt-6.1-terra` | `xhigh` | 41.1 |
| `chore` | `gpt-6.2-sol` | `low` | 35.9 |
| `bugfix` | `gpt-6.3-astra` | `medium` | 53.7 |

Each pair clears its role's quality floor. The comparison prioritizes task fit
except for chores, where first-answer latency leads. Missing benchmarks limit
confidence: public measurements are proxies, not a Calibration of this repository.
Implementation and review share their respective choices with the corresponding
Copilot roles in the preview. Review stays on a different vendor from every other
row. No row uses `max` or a model without an effort dial.

The complete preset has one `RECOMMENDED_CONTEXT_TIER`, `long_context`, offered
by all five selected models. Keep it separate from `DEFAULT_CONTEXT_TIER`:
using the preset tier as the fallback would downgrade a default-only model to
the same unsupported tier. Pair-only setup preserves the operator's tier;
an unset tier and the legacy downgrade still use `default` (ADR-0017).
This retune changes neither the run-wide pair nor Dynamic routing, measured
routes, escalation or existing operator Config.

**Review trigger:** changed availability, effort or tier support for a selected
model, or new comparable results that change the role choices.

## Speed-first retune: 2026-11-06

> **Superseded** by the [2026-12-19 inventory-first retune](#inventory-first-retune-2026-12-19).

Supersedes the values of the 2026-10-12 evidence-calibrated retune below. Every rule this record
carries forward from ADR-0035 stands, including the MUST in §14 of the Wrapper contract.

| `task-type` key | model | effort |
| --- | --- | --- |
| `planning` | `gpt-6-astra` | `medium` |
| `review` | `claude-opus-5.5` | `high` |
| `implementation` | `gpt-6.1-sol` | `medium` |
| `test` | `gpt-6.1-sol` | `medium` |
| `docs` | `gpt-6-astra` | `low` |
| `chore` | `gpt-6.1-sol` | `low` |
| `bugfix` | `gpt-6-astra` | `medium` |

The maintainer made speed the first priority and each Task type's Intelligence Index the second.
The routes come from a `/model-scorecard` build that ranks time to first answer token first and
task-fit success (the Intelligence Index inside the Task type's band, times its benchmarks)
second, so each row is the fastest pair inside its band. Artificial Analysis's leaderboard was
captured and browser-verified on 2026-11-06, including its time-per-task and first-answer-token
columns; the SDK-pinned CLI `1.0.98` supplied availability, efforts and tiers. This is public
leaderboard evidence, not a routing measurement: no Calibration ran and no
`routing.measured.toml` was written.

- **Bands still bound intelligence.** A pair outside its Task type's band never outranks one
  inside it, so speed chooses only among pairs strong enough for the work. Planning and bugfix
  take `gpt-6-astra @ medium` (Intelligence Index 51.6, 7.0 s to first answer token);
  `claude-opus-5.5 @ medium` now scores 48.2, below both bands.
- **Implementation and test move to `gpt-6.1-sol @ medium`** (46.3, 6.6 s), inside their bands
  and faster than `gpt-6-astra @ medium`.
- **Docs and chores leave Claude Sonnet 5.5**, whose `medium` and `low` now score 30.8 and 25.6,
  below both bands. Docs takes `gpt-6-astra @ low` (43.3, 4.0 s) and chores `gpt-6.1-sol @ low`
  (34.8, 2.8 s).
- **Review rises to `claude-opus-5.5 @ high`** (51.8, 36.9 s). It must stay inside the 51–56 band
  and off implementation's vendor; the only other such pair is Claude Sonnet 5.5 at `max`, which
  the no-`max` rule excludes and which takes 281.6 s.
- **The checkable rules still hold.** No routed pair holds `max`, no model is
  reasoning-incapable, `review` is not `gpt-5.6-sol`, and every pair differs from the
  `gpt-6.1-sol @ max` escalation rung, which stays the run-wide default pair (ADR-0056).
  Implementation, test and chore share that rung's model, so escalating them to it changes only
  their effort.
- **Every model offers `long_context`**, which the maintainer's presets still select run-wide.
  CLI `1.0.98` reports these prompt caps:

| Model | Default-tier prompt cap | Long-tier prompt cap |
| --- | --- | --- |
| `gpt-6-astra` | 272,000 | 1,050,000 |
| `gpt-6.1-sol` | 272,000 | 922,000 |
| `claude-opus-5.5` | 200,000 | 1,000,000 |

**Review trigger:** a roster change touching `gpt-6-astra`, `gpt-6.1-sol` or `claude-opus-5.5`,
or a leaderboard change that moves a routed pair out of its band or changes the fastest in-band
pair.

## Evidence-calibrated retune: 2026-10-12

> **Superseded** by the [2026-11-06 speed-first retune](#speed-first-retune-2026-11-06).
> Kept as the record of the 2026-10-12 decision, which other records link to.

Supersedes the values of the 2026-10-09 quality-first retune below. Every rule this record
carries forward from ADR-0035 stands, including the MUST in §14 of the Wrapper contract.

| `task-type` key | model | effort |
| --- | --- | --- |
| `planning` | `claude-opus-5.5` | `medium` |
| `review` | `claude-opus-5.5` | `medium` |
| `implementation` | `gpt-6-astra` | `medium` |
| `test` | `gpt-6-astra` | `medium` |
| `docs` | `claude-sonnet-5.5` | `medium` |
| `chore` | `claude-sonnet-5.5` | `low` |
| `bugfix` | `claude-opus-5.5` | `medium` |

The maintainer adopted the routes of their global Config and the tracked project Config as the
recommended table, so the seed, the tracked Config and the maintainer's own Runs agree again.
The routes come from a `/set-task-models` calibration: Artificial Analysis's leaderboard
(captured and browser-verified on 2026-10-12), Arena's Agent, WebDev and Text boards (2026-10-08
snapshot), Terminal-Bench 4.0, Bug Hunt Bench and CWE-bench v1 through BenchLM, and the
authenticated harness's own capability and price listing (CLI `1.0.92-4` and `1.0.97-1` agree).
This is public leaderboard evidence, not a routing measurement: no Calibration ran and no
`routing.measured.toml` was written.

- **Balanced effort replaces quality-first effort.** Every row is `medium` except `chore`
  (`low`). Artificial Analysis puts Claude Opus 5.5 at `medium` within a point of the old `xhigh`
  pairs' Intelligence Index (51.2 against 51.0–51.9) at a fraction of their first-answer latency
  (25 s against 39–174 s).
- **Implementation and test move to GPT-6 Astra.** The maintainer chose it over `gpt-6.1-sol`
  knowing the evidence is close: Astra leads Artificial Analysis by small margins, ties
  `gpt-6.1-sol` on Terminal-Bench 4.0 (58.18% each at `max`) and Bug Hunt Bench (45 against 44.3
  at `max`), and costs five times as many AI credits per token. No test-authoring benchmark
  exists on any surface consulted, so `test` rests on repository-coding proxies, as
  [ADR-0057](0057-the-test-route-leaves-a-deprecating-model.md) also found.
- **Docs and chores move to Claude Sonnet 5.5**, so `docs` leaves OpenAI; see the amendment to
  the cross-vendor property below.
- **The checkable rules still hold.** No routed pair holds `max`, no model is
  reasoning-incapable, `review` is not `gpt-5.6-sol`, and every pair differs from the
  `gpt-6.1-sol @ max` escalation rung, which stays the run-wide default pair (ADR-0056).
  Planning and bugfix no longer share that pair's model.
- **Every model offers `long_context`**, which the maintainer's presets still select run-wide.

**Review trigger:** a roster change touching `claude-opus-5.5`, `gpt-6-astra` or
`claude-sonnet-5.5`, or a price change that alters the Astra trade-off.

## Quality-first retune: 2026-10-09

> **Superseded** by the [2026-10-12 evidence-calibrated retune](#evidence-calibrated-retune-2026-10-12).
> Kept as the record of the 2026-10-09 decision, which other records link to.

The maintainer selected **quality-first** models and **long context** from the
authenticated 2026-10-08 catalog. A fresh listing through the Runner's own
SDK-pinned CLI `1.0.85` confirmed the same available models, efforts and tiers.
This was the initial capture; [ADR-0019](0019-roster-derived-from-the-pinned-harness.md#corporate-compatible-upgrade-record-sdk-1017rc3)
records the later recapture through CLI `1.0.92-3`.
This is a recommended starting preset, not a comparative benchmark result:
the catalog establishes capabilities, not which model performs best on a task.

| `task-type` key | model | effort |
| --- | --- | --- |
| `planning` | `gpt-6.1-sol` | `xhigh` |
| `review` | `claude-sonnet-5.5` | `xhigh` |
| `implementation` | `gpt-6.1-sol` | `high` |
| `test` | `claude-sonnet-5.5` | `high` |
| `docs` | `gpt-6.1-sol` | `low` |
| `chore` | `gpt-6-luna` | `medium` |
| `bugfix` | `gpt-6.1-sol` | `xhigh` |

Planning and diagnosis get the deeper first-pass effort; implementation and
test construction use `high`; routine writing uses less reasoning, and chores
use Luna. Review stays Anthropic while implementation and docs stay OpenAI.
All seven pairs remain below `max`, and each is different from the retuned
legacy escalation rung, `gpt-6.1-sol @ max`. The independent run-wide default
uses that same pair, preserving ADR-0056's ceiling policy and its no-op retry
for unclassified legacy work. Selected Static routing still changes a retry's
pair only when the operator explicitly configures an escalation rung.

The maintainer's project and global presets explicitly choose `long_context`;
every recommended model offers it. The engine's built-in tier remains
`default` where neither Config scope supplies a tier. A static
route still inherits one run-level tier, not a new per-entry Config field.
These are the catalog's reported limits:

| Model | Maximum context window | Default-tier prompt cap | Long-tier prompt cap |
| --- | --- | --- | --- |
| `gpt-6.1-sol` | 1,050,000 | 272,000 | 922,000 |
| `claude-sonnet-5.5` | 1,000,000 | 200,000 | 936,000 |
| `gpt-6-luna` | 1,000,000 | 272,000 | 872,000 |

The window and tier prompt caps are separate reported fields, not quantities
to add or subtract to invent a budget. Context fill continues to read live
session telemetry, and ADR-0017's bounded working-budget/compaction policy is
unchanged. Long context can cost more; `context_tier = "default"` remains an
explicit opt-out.

Opus and Astra were absent from this account's listing, so neither is a
default. Models with a pending-deprecation notice in the supplied catalog are
also excluded from the preset. Existing saved Config elsewhere is not
rewritten: `config routing use-recommended` adopts the new pairs, while the
tracked project Config recorded this preset explicitly until the maintainer's
2026-10-10 override (see Consequences). The static recipe
does not rank or constrain Dynamic routing's live elections.

## Historical table: 2026-08-22

| `task-type` key | model | effort |
| --- | --- | --- |
| `planning` | `claude-opus-5` | `xhigh` |
| `review` | `claude-opus-5` | `high` |
| `implementation` | `gpt-5.6-terra` | `high` |
| `test` | `gemini-3.6-flash` | `high` |
| `docs` | `gpt-5.6-terra` | `low` |
| `chore` | `gpt-5.6-luna` | `medium` |
| `bugfix` | `claude-opus-5` | `xhigh` |

Presentation order is load-bearing — the guided walk surfaces the core in this sequence — so it
stays pinned separately from the values.

## What is checkable, and therefore what a later reader may not quietly undo

**No routed pair holds `max`.** `claude-opus-5 @ max` is [#291][]'s escalation rung.
[ADR-0036](0036-the-default-pair-reserves-the-ceiling.md) made the run-wide default reserve it
rather than spend it, and named the reason: a pair equal to the rung turns escalation into a
second attempt at the identical pair. ADR-0035's `planning` row spent it outright, so the one
Task type most likely to be handed something genuinely hard was the one Task type with no
second attempt. Six rows had a live escalation; now all seven do. This is asserted over the
whole mapping in `test_config.py`, not just over `planning`, so the next row that reaches for
the ceiling fails before an operator's Run does.

**A reasoning-incapable model stays unroutable.** ADR-0035's other half is untouched: an effort
supplied to an effort-incapable model **hard-rejects session creation** rather than downgrading
([ADR-0019](0019-roster-derived-from-the-pinned-harness.md)), so `claude-haiku-4.5`,
`claude-sonnet-4.5` and `auto` — empty roster entries, all three — cannot appear here.

**`review` is still not `gpt-5.6-sol`.** The argument is ADR-0035's and survives the model
moving vendor: Sol's measured task-cheating is mitigated only where it "writes no files and has
no metric to game", which describes the `code-review` **subagent** and not the `review` **Task
type** — a full Lane with a worktree, push authority, and "did the loop finish" as exactly the
metric it is documented to game.

**Cross-vendor review holds by construction.** `review` is Anthropic; `implementation` and
`docs` are OpenAI. A Lane does not review its own vendor's work. As in ADR-0035 there is no
vendor map, no cross-entry check and no warning — the property is a consequence of the values,
which is why it is written down where the values are.

> **Amended by the 2026-10-12 retune:** the property now holds for `implementation` and `test`
> only. `docs`, `planning` and `bugfix` share `review`'s vendor, so their Lanes are reviewed by
> the same vendor. The maintainer accepted that cost when adopting their own routes as the
> recommended table.

> **Amended by the 2026-11-06 retune:** the property holds for every row again. `review` is
> Anthropic and the six other rows are OpenAI.

**`test` sits at its model's ceiling.** `gemini-3.6-flash` offers `minimal`, `low`, `medium`,
`high` and nothing above, so this row cannot be raised without also changing its model, and an
operator who overrides it to `xhigh` gets a hard reject. Its floor is `minimal`, not `none` —
the two OpenAI rows accept `none` and this one does not, which is the kind of roster asymmetry
that reads as a typo right up until it fails.

## Provenance, honestly

This is a maintainer retune, not a measurement. No new routing run produced it, and it is not
entitled to more authority than that: `RECOMMENDED_ROUTING` is a hardcoded human guess, which
is precisely why [ADR-0027](0027-routing-is-calibrated-by-measurement.md) refuses to seed the
Calibration search from it and [ADR-0028](0028-measured-routing-is-a-committed-tier.md) demotes
it to a bootstrap default the moment a repository has measured values of its own. Recording it
is the point: ADR-0035 was written because the table had been retuned three times in 36 hours,
twice with nothing written down, and a value with no rationale cannot be told from a mistake.

The shape of the change, stated as intent rather than as evidence: spend on the rows that
decide what gets built and whether it was built right (`planning`, `review`, `bugfix`), buy
capability rather than the cheapest defensible rung on the row that writes most of the code
(`implementation` moves off `claude-sonnet-5 @ low`), and keep the rows whose output is
mechanically checked cheap (`docs`, `chore`).

ADR-0035 licensed `implementation @ low` on the rule that *the recommended table may lean on
unbuilt mechanism when the failure mode is bounded and visible*. That licence is not revoked —
it was correctly applied — but leaning on it costs iteration budget on every task the cheap
rung cannot converge on, and this table declines to pay that.

**Review trigger: a roster change touching a routed model** — not a calendar date, which passes
unnoticed. The routed set is now `claude-opus-5`, `gpt-5.6-terra`, `gemini-3.6-flash` and
`gpt-5.6-luna`. `claude-sonnet-5` leaves it, having held three of seven rows; a roster change
touching Sonnet 5 no longer reaches this table.

## Consequences

- `git-loopy init` and `config routing use-recommended` seed these values. An operator who
  adopted the previous core keeps their written `[routing]` table — it is their Config, not the
  kit's — and `config routing use-recommended` is how they take the retune.
- At this retune, the tracked project Config (`git-loopy/config.toml`) carried the new table
  and `test_config.py` held the two in lockstep. In
  [#594](https://github.com/bradcstevens/git-loopy/issues/594), the maintainer explicitly
  retained the project's subsequently customized routes and replaced that equality check
  with checks of the intentional overrides. The built-in recommendation remains independently
  pinned; its no-`max` rule does not prohibit an operator-authored project route using `max`.
- On 2026-10-10 the maintainer aligned the tracked project Config with their global Config:
  run-level `claude-opus-5.5 @ high`; `planning` `claude-opus-5.5 @ xhigh`, `review`
  `claude-opus-5.5 @ high`, `test` `gpt-6.1-sol @ high` and `chore` `claude-haiku-5.5 @ medium`,
  with `implementation`, `docs` and `bugfix` unchanged. `test_config.py` checks these as
  explicit project overrides. This is an operator's edit, not a retune: the table above, the
  built-in default pair and `RECOMMENDED_ROUTING` are unchanged.
- On 2026-10-12 the maintainer retuned `RECOMMENDED_ROUTING` to their own routes (see the
  evidence-calibrated retune above) and moved `implementation` and `test` to
  `gpt-6-astra @ medium` in both the tracked project Config and their global Config. The three
  agree again; `test_config.py` pins the recommended core and the tracked Config's routes
  separately, so a later operator edit can still diverge deliberately.
- On 2026-11-06 the maintainer retuned `RECOMMENDED_ROUTING` speed-first (see the speed-first
  retune above) and adopted the same routes in the tracked project Config and their global
  Config, so the three agree again. The run-level pair (`claude-opus-5.5 @ high` in both Config
  scopes) and the built-in default pair (`gpt-6.1-sol @ max`, ADR-0056) are unchanged.
- Escalation is live for every Task type, including `planning`.
- `gemini-3.6-flash` enters the routed set as the first Google model on it, so the roster's
  `minimal` floor and `high` ceiling are now load-bearing for a shipped route rather than
  reference data.
- The relation between `planning`, `bugfix` and the run-wide default is now *equality* rather
  than ADR-0036's near-miss. It remains rationale and not mechanism: the default is an
  independent constant in `cli.py`, never derived from this table, so `config routing set
  planning …` cannot move it.

[#291]: https://github.com/bradcstevens/git-loopy/issues/291
