Quickstart:

```bash
npx skills add bradcstevens/git-loopy-skills --skill=diagnosing-bugs
```

```bash
npx skills update diagnosing-bugs
```

[Source](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/diagnosing-bugs)

## What it does

`diagnosing-bugs` runs a six-phase diagnosis on a hard bug or a performance regression: build a repro, minimise it, rank hypotheses, instrument, fix with a regression test, clean up.

It will not let the agent form a theory until a **tight** feedback loop exists: one named command, already run once, that goes red on *this* bug and green when it is fixed. Given a bug report, a coding agent by default reads code and guesses. This skill blocks that. If no red-capable command exists, there is no Phase 2. That single gate is what the skill is for. Once the loop exists, everything after it (bisection, hypothesis-testing, instrumentation) is mechanical.

## When to reach for it

Type `/diagnosing-bugs`, or the agent reaches for it on its own when a task fits. It is model-invoked, and fires on "diagnose" or "debug this", or on a report that something is broken, throwing, failing, or slow.

Reach for it on the hard ones: a bug you can't solve at first look, an intermittent flake, a regression introduced between two known-good states. It is slow and thorough on purpose, so it is the wrong tool for a question you want answered in one message.

| Your situation | Where to go |
| --- | --- |
| A specific defect you can describe as a symptom | This skill |
| A slow endpoint or a timing regression with a known before-and-after | This skill. It has a performance branch (measure a baseline, then bisect) |
| "Where are the bottlenecks in this codebase?", no specific symptom | Not this skill. It diagnoses one known failure, it does not audit |
| A raw bug report from someone else, not yet confirmed or written up | [triage](./triage.md) first |
| Throwaway code to answer a design question, not chase a defect | [prototype](./prototype.md) |
| Building a planned behaviour test-first | [tdd](./tdd.md) |
| Asking what would have prevented the bug, once it is fixed | `/retro`, run in the same session |
| No good seam exists to lock the bug down | [improve-codebase-architecture](./improve-codebase-architecture.md), which you start yourself |

## The tight loop is the skill

Phase 1 gets the most effort because it is the only hard phase. The skill lists ways to build the loop, roughly in order of preference:

1. A failing test at whatever seam reaches the bug.
2. A curl or HTTP script against a running dev server.
3. A CLI invocation with a fixture input, diffed against a known-good snapshot.
4. A headless browser script asserting on DOM, console, or network.
5. A replayed capture: a saved request, payload, or event log, run through the code path in isolation.
6. A throwaway harness: a minimal subset of the system, one function call.
7. A property or fuzz loop, for "sometimes wrong output".
8. A bisection harness you can hand to `git bisect run`.
9. A differential loop: same input, old version against new.
10. A [human-in-the-loop](https://www.aihero.dev/ai-coding-dictionary/human-in-the-loop) bash script, last resort. The skill ships `scripts/hitl-loop.template.sh` for this: the agent runs the script, you follow prompts in your terminal, and your answers come back as parseable output.

*A* loop is not the goal. **Tight** is: fast (seconds), deterministic (same verdict every run), sharp (asserts your exact symptom, not "didn't crash"), and runnable by the agent without you. A 30-second flaky loop is barely better than none. For a bug that only shows up sometimes, the target is a **higher reproduction rate**, using controlled timing or bounded stress rather than unbounded escalation.

Deliberate load on a shared host runs under `taskpolicy -c utility` on macOS (`nice` is not a substitute), at no more than about 2x the logical CPUs including child workers, with a per-invocation wall-clock cap from the issue or 30 minutes by default. A cutoff is inconclusive, never a pass. The agent cannot raise inherited priority or exceed the bounds to force a reproduction; it records observations and stops. All processes it starts must be reaped, including after failure or interruption. Ordinary `AGENTS.md` feedback loops inherit the Run's Host yield policy and run to completion without these additional load limits, but still require cleanup.

When the agent cannot build one, the skill tells it to stop and say so, list what it tried, and ask you for [environment](https://www.aihero.dev/ai-coding-dictionary/environment) access, a captured artifact, or permission to add temporary instrumentation. It must not go on to form hypotheses anyway.

## The gates between phases

The phases are gates, not a checklist. The agent cannot enter a phase until a specific condition is true.

| Gate | What has to be true |
| --- | --- |
| Into Phase 2 | A named command, already run and pasted with its output, that can go red on this bug |
| Into Phase 3 | The repro is reproduced *and* minimised: every remaining element is needed to reproduce the bug |
| Into Phase 4 | 3–5 ranked, falsifiable hypotheses exist, each stating its prediction, shown to you before any is tested |
| Into Phase 5 | Probes map to a specific prediction, one variable at a time, every debug log has a tag like `[DEBUG-a4f2]`, so one grep finds them all for cleanup |
| Done | The original repro no longer reproduces, the instrumentation is gone, and the commit message names the hypothesis that turned out correct |

Phase 5 has one exception. The agent writes the regression test before the fix, but only if a **correct seam** exists for it: one where the test exercises the real bug pattern as it occurs at the call site. Where the only available seam is too shallow, the skill tells the agent to say so instead of writing a test that gives false confidence. The missing seam is itself a finding, and the agent records it instead of hiding it.

If the red was forced by mutating code or a fixture, the agent diffs against a pristine copy to prove the mutation landed before trusting the result.

## Common questions

**It fires on quick questions where I just wanted a direct answer.**
This is the most-reported problem with the skill. On GPT-5.6-Sol especially, users report it triggering on a plain description of a problem: "the model triggers the rather formal diagnosing-bugs skill instead. It then goes on to construct a reproduction scenario (often building a mock scenario with limited value) before giving me a response or suggestion. This results in considerable reply delays." Four separate people reported the same problem on [mattpocock/skills#578](https://github.com/mattpocock/skills/issues/578). The accepted fix is to start with a lighter approach and move to the full diagnosis only when the problem needs it, but that change has not shipped at the pin. Invocation behaviour varies by [model](https://www.aihero.dev/ai-coding-dictionary/model) and [harness](https://www.aihero.dev/ai-coding-dictionary/harness). Until the fix ships, say what you want ("just answer this, don't diagnose") or disable model invocation for it.

**Can I point it at a codebase and ask where the performance problems are?**
No. It diagnoses one failure you can already name. Its performance branch is for a regression with a symptom (establish a baseline measurement, then bisect, measure first and fix second), not for a proactive sweep. A skill for the proactive version was [proposed and closed](https://github.com/mattpocock/skills/issues/431) upstream, which has no skill for it at the pin.

**Does it stop and ask me before it writes the fix?**
No. Only Phase 3 has a human checkpoint: the ranked hypothesis list is shown to you before any is tested, and the agent continues with its own ranking if you are away. There is no gate between instrumentation and the fix, so the agent can start writing code before you have agreed with its root cause. [mattpocock/skills#124](https://github.com/mattpocock/skills/issues/124) asks for that gate. If you want it, say so when you invoke the skill.

**I already ran `/triage` on this bug report. Is this the same work again?**
Partly, and neither skill says so. As one reader put it: "Triage's step 3 is essentially a shallow, bounded instance of diagnosing-bugs Phase 1–2, but neither file mentions the other." Triage does a bounded "is this actually a bug, and what is the surface" pass; this skill does the thorough version. Running triage first is not wasted, because its verification often gives you most of Phase 1's raw material. But expect this skill to redo that work in full, and expect no cross-reference to tell you so.

**Will the repro output it pastes leak secrets?**
The pinned skill explicitly requires redaction before showing commands, outputs or captured artifacts: secrets become `<REDACTED>`, credentials stay in environment variables, and only signal-bearing artifact lines are quoted. If redacted output is insufficient, the agent must say so and ask you. Review captures before sharing them; HAR files, logs and core dumps can contain credentials and personal data.

**My security scanner flagged this skill as high risk.**
Upstream reports a Snyk flag on the shipped shell script and instructions to run it and curl a dev server. That is not itself proof of an exploit. The bundled `hitl-loop.template.sh` prompts for human input. Inspect what the generated loop will execute and where captured output will go rather than treating a static flag as a diagnosis.

**What happened to `/diagnose`?**
Upstream's v1.0.0 renamed it to `/diagnosing-bugs`. This repo has only ever shipped `/diagnosing-bugs`, so `/diagnose` exists in neither. If you came from upstream, anything of yours that chains `/diagnose` (a wrapper skill, a saved prompt) needs updating.

## It's working if

- It shows you a command and its red output before it offers a single theory. If theory arrives first, the skill is not running.
- The failure it reproduces is the one you reported, not a nearby one it found on the way.
- It shrinks the repro before it starts guessing, and can tell you why it needs each remaining piece.
- It shows you a ranked list of 3–5 hypotheses, each with a prediction you could falsify, before it tests any of them.
- Every debug log it adds carries a tag like `[DEBUG-a4f2]`, and a grep for that tag comes back empty when it declares done.
- The commit or PR message names which hypothesis was right.
- When it cannot lock the bug down with a test, it says so instead of writing a shallow one.

## Where it fits

Start `diagnosing-bugs` when something is broken and no tight feedback loop reproduces it. It keeps no state and needs no prior setup. After the fix and regression test, use [retro](./retro.md) if you want to prevent similar friction.

Two neighbours matter. `/retro` comes after it: once the fix is in, run it in the same session to ask what would have prevented the bug, while the session has more information than it had at the start. `diagnosing-bugs` never invokes `retro` itself, because `retro` is user-invoked. [triage](./triage.md) comes before it for bugs that arrive as raw reports from other people, and does a shallower version of the same first two phases. A missing test seam is recorded as a finding, not an automatic hand-off to [improve-codebase-architecture](./improve-codebase-architecture.md).
