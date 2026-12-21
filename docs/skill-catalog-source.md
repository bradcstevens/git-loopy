# The Skill catalog's source of record

> Where git-loopy's workflow **Skill catalog** comes from, how it gets onto your
> machine, and how a maintainer proves the exact revision git-loopy stands
> behind.

Read this when you are refreshing the catalog, auditing what an installation
obtains, or answering "which Skills did that Run actually use?". The decisions
behind it are [ADR-0023](adr/0023-pinned-external-skill-catalog.md) (the pin and
its validation), [ADR-0025](adr/0025-installed-skill-catalog.md) (installing
instead of shipping), and
[ADR-0064](adr/0064-a-paired-skill-change-is-published-proved-then-pinned.md)
(a paired change is published, proved, then pinned). Which Skills a Run may
*load* is a separate question, answered by [`docs/skill-policy.md`](skill-policy.md).

---

## One catalog, installed

**git-loopy ships no Skills.** A distribution carries the *pin*; the Skills
themselves are installed from the pinned external repository into git-loopy's own
config scope.

```
bradcstevens/git-loopy-skills @ the pinned revision   source of record
    │  installed at `git-loopy init`, refreshed at the start of every Run
    ▼
<config-home>/git-loopy/skills/                       the installed catalog
    │
    ▼
the one Skill source git-loopy provides for itself
```

| Layer | Lives in | Reached |
| --- | --- | --- |
| **External catalog** — the source of record | [`bradcstevens/git-loopy-skills`](https://github.com/bradcstevens/git-loopy-skills) at the pinned revision | at setup, and at the start of every Run |
| **Installed catalog** | `<config-home>/git-loopy/skills/` on your machine | from disk, every Iteration |

`<config-home>` is `$XDG_CONFIG_HOME` if set, else `~/.config` — the same rule
the rest of git-loopy's global scope follows, so the catalog sits beside the
`config.toml` that governs it. Two siblings support it and are deliberately
*not* inside it, so nothing bookkeeping-shaped can be mistaken for a Skill:

| Path | What it is |
| --- | --- |
| `<config-home>/git-loopy/skills/` | the Skill root: Skills, and nothing else |
| `<config-home>/git-loopy/skill-catalog/` | the private checkout the install is cut from |
| `<config-home>/git-loopy/profiles/` | the seven Agent profiles, installed beside the Skills |
| `<config-home>/git-loopy/skill-catalog.json` | the schema-2 install record: repository, revision, Skill names, and a digest for each root |

Your project's `.copilot/skills/` is **not** read. Neither is `~/.copilot/skills/`.
A Run's Skills are the pinned catalog, so "which Skills ran" is answerable from
the pin alone — and setup never writes a Skill into your repository.

---

## When it installs, and what happens offline

| Moment | Behaviour |
| --- | --- |
| `git-loopy init` | installs the catalog **before** collecting anything, because the Skill policy you are about to choose is a choice among the installed catalog |
| the start of every Run | refreshes it from the pin, before the Skill preflight |
| already at the pinned revision, tree intact | no-op; **no connection is opened** |
| pin moved | the new revision replaces the old one **wholesale** — a Skill retired upstream is gone |
| a Skill was hand-edited | detected by digest and **repaired**; the installed catalog is git-loopy's to own, so change the pin, not the files |
| upstream unreachable, catalog installed at an older pin | the intact install is preserved with a **warning**, but Run preflight refuses profiles that do not match the active pin |
| upstream unreachable, nothing installed | the Run **fails at preflight** — it has no Skills to expose, and discovering that one Iteration later is worse |
| the acquired revision fails validation | nothing is replaced; the previous install stays exactly as it was |

An install is staged beside the Skill root and swapped into place, so an
interrupted install never leaves half a catalog.

---

## The pin

`git-loopy/python/git_loopy/skill_source.json` is the whole record:

```json
{
  "schema_version": 2,
  "repository": "bradcstevens/git-loopy-skills",
  "url": "https://github.com/bradcstevens/git-loopy-skills.git",
  "revision": "<full 40-character commit SHA>",
  "skills_directory": "skills",
  "profiles_directory": "profiles",
  "license": {
    "spdx_id": "MIT",
    "path": "LICENSE",
    "sha256": "<digest of the exact notice the catalog carries>",
    "required_text": ["..."]
  },
  "provenance_paths": ["README.md"]
}
```

- The revision is **always a full 40-character commit SHA**. A branch, a tag, or
  an abbreviated SHA is refused when the pin is read, so no maintenance or
  Release path can rest on a floating ref.
- The licence is pinned by **digest as well as by marker text**. The markers make
  a failure readable; the digest is what decides, so a truncated or materially
  altered notice cannot pass by keeping a few familiar lines.
- The pin **ships inside the wheel**, beside `THIRD_PARTY_LICENSES.txt`. A
  released artifact can always say which upstream revision it installs, with no
  source checkout and no network.
- Schema 2 requires `profiles_directory`, a relative directory inside the
  checkout. The installed profiles are the Run's only profile source and the
  authority for its Required Skills. Schema-1 pins remain readable for
  installation migration; they cannot satisfy an activated Run's preflight.

### Release-assessment and bounded-load Skills (#767, #819)

This pin was
[`725c893bdc58c57edc85376aac3764b52fc218c9`](https://github.com/bradcstevens/git-loopy-skills/commit/725c893bdc58c57edc85376aac3764b52fc218c9),
superseded by [the plan-handoff pin](#plan-handoff-for-decomposition-831).
It reconciles two sibling revisions: `0063cccfcc0d89a9bdca57cc17e942382af40c64`
added release assessment (#767), while
`3aa49a626f780e1f3b8a80c2c0fb70bfa04d9e67` bounded host load (#819).
Neither contained the other; keeping either pin would lose the other change.
The combined revision was published in `bradcstevens/git-loopy-skills`, proved
with `git_loopy.skill_candidate` against its clean checkout, and only then
pinned here. Both original revisions are ancestors, and their Skill bodies
are preserved:

- **`release-assessment`**: Copilot App displays the advisory packet verbatim,
  checks freshness before every follow-up, and offers only a re-run. No Run
  profile exposed it, and both Runner prompts excluded it even when an
  operator enabled it.
- **`diagnosing-bugs`**: deliberate stress uses the macOS `utility` clamp,
  at most about 2x logical CPUs including child workers, and a per-invocation
  wall-clock cap from the issue or 30 minutes by default. A cutoff is
  inconclusive, never a pass. No escalation or raised inherited priority is
  allowed; owned processes are reaped after completion, failure, or interruption.
- **`to-spec` and `to-tickets`**: acceptance criteria demanding deliberate host
  load carry those bounds in the spec and each resulting ticket, preserving any
  tighter agreed limits.

Ordinary declared feedback loops remain uncapped and inherit the Run's Host
yield policy; their processes still require cleanup. The upstream change also
updates the three Skill guides and adds load-free wording guards to its
declared validation gate. Reconciliation also generates the new
`release-assessment` agent required by the upstream model projection.
The recounted catalog has **45 top-level Skills** (49 including nested Skills).
The profiles' Required and Permitted Skills are unchanged.

### Plan handoff for decomposition (#831)

The previous pin was
[`d08c50a517cb4334b6c047b88e6a03514a8fe6c1`](https://github.com/bradcstevens/git-loopy-skills/commit/d08c50a517cb4334b6c047b88e6a03514a8fe6c1).
It carried [bradcstevens/git-loopy-skills#154](https://github.com/bradcstevens/git-loopy-skills/pull/154):
`/to-spec` and `/next` hand decomposition to `git-loopy plan <spec>` inside a
git-loopy repository, naming `/to-tickets` as the fallback elsewhere, rather
than wrapping the planner in a Skill persona of their own.

This pin also restores the previous one's ancestry. `725c893b` was the head of
an open pull request when it was first pinned, which inverted the ADR-0064
order: it was absent from a default clone, and Runs survived only because
`skill_source.py` asks the remote for the commit SHA itself rather than for a
branch. Both upstream pull requests were then merged with **merge commits**
rather than squashes, because a squash or a rebase would have rewritten the
SHAs and orphaned the revision this repository already pinned. `725c893b` is
now an ancestor of upstream main, and `d08c50a` is a published revision
containing it.

That pin did not add, rename, or retire a Skill. It still held **45
top-level Skills** and did not change the README catalog table, either
`PROMPT.md` copy, or the profiles' Required and Permitted Skills.

### Catalog retirement compatibility (#1063)

The previous pin was
[`1086502570b4c4123eccc50ba10bb703786bdfe5`](https://github.com/bradcstevens/git-loopy-skills/commit/1086502570b4c4123eccc50ba10bb703786bdfe5).
It includes [bradcstevens/git-loopy-skills#198](https://github.com/bradcstevens/git-loopy-skills/pull/198)
and the concurrent ledger-lock repair. The front door covers all 44 top-level
Skills at that revision. These historical links document the previous
`d08c50a` pin, not actions to take in the revised workflow.

| Skill at the old pin | Former use |
| --- | --- |
| [`/codebase-audit`](https://github.com/bradcstevens/git-loopy-skills/tree/d08c50a517cb4334b6c047b88e6a03514a8fe6c1/skills/codebase-audit) | Repository audit |
| [`/create-readme`](https://github.com/bradcstevens/git-loopy-skills/tree/d08c50a517cb4334b6c047b88e6a03514a8fe6c1/skills/create-readme) | README authoring |
| [`/design-control-loop`](https://github.com/bradcstevens/git-loopy-skills/tree/d08c50a517cb4334b6c047b88e6a03514a8fe6c1/skills/design-control-loop) | Control-loop scaffolding |
| [`/jev-ultrafast`](https://github.com/bradcstevens/git-loopy-skills/tree/d08c50a517cb4334b6c047b88e6a03514a8fe6c1/skills/jev-ultrafast) | Browser automation |
| [`/narrow-react-prop-types`](https://github.com/bradcstevens/git-loopy-skills/tree/d08c50a517cb4334b6c047b88e6a03514a8fe6c1/skills/narrow-react-prop-types) | React prop cleanup |
| [`/next`](https://github.com/bradcstevens/git-loopy-skills/tree/d08c50a517cb4334b6c047b88e6a03514a8fe6c1/skills/next) | Workflow routing |
| [`/release`](https://github.com/bradcstevens/git-loopy-skills/tree/d08c50a517cb4334b6c047b88e6a03514a8fe6c1/skills/release) | Release publication |
| [`/release-assessment`](https://github.com/bradcstevens/git-loopy-skills/tree/d08c50a517cb4334b6c047b88e6a03514a8fe6c1/skills/release-assessment) | Advisory packet display |

All seven profiles and the setup label vocabulary are unchanged. Older
installations keep ledger completion without re-entering the retired router;
see [completion hooks](agents/chain-hooks.md). The exact published revision
passed the [candidate proof](#judging-a-candidate-before-the-pin-moves) before
the pin moved.

### SDK runtime and model inventory

The SDK runtime and inventory pin was
[`4e3a1f5f6c798b523d899b9508854b1f7ffa66ec`](https://github.com/bradcstevens/git-loopy-skills/commit/4e3a1f5f6c798b523d899b9508854b1f7ffa66ec).
It carries 44 top-level Skills. `model-roster` and `model-routing` replace
`sync-model-roster` and `set-task-models`. Both use copies of the inventory
helper maintained by `model-scorecard` and checked for drift in the Skills CI.
The helper verifies the cached SDK runtime over stdio, independently of the
interactive CLI. Roster repair records the SDK, CLI and fallback digest in
[ADR-0019](adr/0019-roster-derived-from-the-pinned-harness.md).

### Inventory-first model refresh

The inventory-first pin was
[`e1d7cc27c84625d344d613ec425aa1fbecdd7e62`](https://github.com/bradcstevens/git-loopy-skills/commit/e1d7cc27c84625d344d613ec425aa1fbecdd7e62).
`/model-routing refresh` starts with authenticated Copilot inventories and
matches public results locally. It checks pinned role access separately from
Planner launch readiness. Missing public results become coverage gaps, not a
browser prerequisite. The [recommended Static recipe](../git-loopy/python/README.md#recommended-static-recipe)
has its own context tier, separate from the Runner's `default` fallback.

The clean published revision passed the [candidate proof](#judging-a-candidate-before-the-pin-moves)
before the pin moved. It carries 45 top-level Skills, including the new
interactive `/sync-branch`. The seven profiles and setup label vocabulary
are unchanged. No new Skill is enabled automatically.

### Run-wide model selection

The current pin is
[`a6a260d4e5f0f5d986301e496971844d3dcc6851`](https://github.com/bradcstevens/git-loopy-skills/commit/a6a260d4e5f0f5d986301e496971844d3dcc6851).
`/model-scorecard` recommends the SDK-supported model and effort with the
highest measured Artificial Analysis Intelligence Index for each context
tier. `/model-routing` and `/model-routing refresh` apply the shared tier's
winner to the top-level `model` and `reasoning_effort` in global Config and
the source checkout's `git-loopy/config.toml`. This pair can use `max`
independently of the seven Task routes. Replaying a v1 decision preserves it.

The clean published revision passed the [candidate proof](#judging-a-candidate-before-the-pin-moves)
before the pin moved. All 45 top-level Skills, seven profiles and setup
labels remain available. Moving the pin alone changes no model settings.

---

## Acquiring it by hand

Every install runs the validation below. This command runs it on demand, into a
scratch directory, so you can review a revision before pinning it:

```bash
uv run --project git-loopy/python python -m git_loopy.skill_source
```

It fetches the pinned commit SHA itself — not a ref that points at it today — into
`.git-loopy/skill-source/` (gitignored; override with `--into`), then refuses it
unless it proves out. On success:

```
acquired bradcstevens/git-loopy-skills @ a6a260d4e5f0f5d986301e496971844d3dcc6851 into .git-loopy/skill-source
45 Skills, licence MIT (LICENSE), provenance README.md
```

| Flag | Use |
| --- | --- |
| `--into <dir>` | check the revision out somewhere else (re-running is idempotent) |
| `--offline` | re-validate an existing acquisition without contacting the remote |
| `--pin <file>` | enforce a pin other than the packaged one |

### What it refuses, and why each is its own failure

| Failure | Means |
| --- | --- |
| **Wrong revision** | the checkout is at some other commit, or is at the pinned one while holding content that revision does not — including files the upstream `.gitignore` hides — so what would be validated is not the pinned content |
| **Unprovable revision** | the directory is not a git checkout at all, so it cannot prove anything. "We could not check" never reads as "it checked out" |
| **Invalid Skill layout** | a loose file in `skills/`, a directory without `SKILL.md`, unreadable metadata, or a canonical name that disagrees with its directory |
| **Missing licence/provenance** | the licence or a declared provenance file is absent, empty, or is not byte-for-byte the notice the pin's digest names |
| **A symlink out of the checkout** | `skills/`, a `SKILL.md`, the licence, or a provenance file points somewhere on the validating host. A symlink is ordinary committable content, so a checkout can be clean, at the pinned revision, and still be describing someone else's directory |

Acquisition itself refuses to write anywhere it does not own: the destination
must be empty or a previous acquisition of this command (marked inside its own
`.git`). It force-checks-out the pinned revision, so pointing it at a repository
you were working in would otherwise discard your work.

---

## Judging a candidate before the pin moves

CI proves the *pinned* revision. A Skill edit authored in a clone of
[`bradcstevens/git-loopy-skills`](https://github.com/bradcstevens/git-loopy-skills)
is invisible to that proof until someone bumps the pin — and the pin bump is
what every installation refreshes from on the next Run. Judge the candidate
first, without publishing anything and without moving the pin:

```bash
uv run --project git-loopy/python python -m git_loopy.skill_candidate /path/to/git-loopy-skills
```

The path is a checkout of the Skills repository. A working clone is judged as
it stands on disk, **uncommitted** edits included; nothing has to be committed,
pushed, or published, and a clone that has never been pushed is fine. The check
reads that directory. It reaches no network, and it does not edit the pin or
any tracked file.

A pass means the profile, Skill-reference and Label-vocabulary proofs pass
against this checkout. The profiles supply the Required-Skill contract;
`PROMPT.md` supplies none. It is not a promise about the pin. The pin still moves
only as a reviewed edit to `skill_source.json`.

| Proof | A failure names |
| --- | --- |
| **Skill references** | the front-door reference that no longer resolves (`Skill reference does not resolve: grill-me`) |
| **Label vocabulary** | the provisioned label the candidate's `setup-git-loopy-skills/triage-labels.md` stopped providing (`Label vocabulary stopped providing: ready-for-agent`) |
| **Agent profiles, including Required and Permitted Skills** | each profile and broken rule, including an absent Skill, for example `Agent profile: review.md [review]: must be read-only and require code-review` |

The profile validator requires exactly one `<task-type>.md` for each of the
seven Task types and refuses symlinks, unknown or repeated frontmatter keys,
unresolved or repeated Skill names (including Required/Permitted overlap),
invalid `access`, an unsafe `review` profile, and an empty role body
([ADR-0086](adr/0086-agent-profiles-are-markdown-beside-the-skills-proved-and-installed-with-the-catalog.md)).
Only `required-skills`, `permitted-skills`, and `access` are allowed.
Skill lists use two-space-indented block
sequences or explicit `[]`; omitted lists are empty. Every profile declares
`access: read-only` or `access: full`. The Reviewer must be read-only and
require `code-review`, not merely permit it.

The candidate command reads `profiles_directory` from the pin, using `profiles/`
when proving the transition from a schema-1 pin. A missing directory, file, or
dangling symlink is a refusal. This check neither installs profiles nor changes
the pin; every success includes the profile proof.

A dropped triage-label row is a failure even when the canonical default would
have filled that label back in. The template is what a consumer repository
receives; the fallback is not the candidate providing the label.

| Failure | Means |
| --- | --- |
| **path does not exist** | name a directory. Nothing is fetched to fill it in |
| **not a Skills checkout** | the directory has no `skills/` catalog of Skill directories |

This is not acquisition. `python -m git_loopy.skill_source` still proves that a
checkout *is* the pinned revision, with its licence and layout. The candidate
check does not, and must not: a candidate is allowed to be a different
revision, and allowed to be dirty.

---

## Refreshing the catalog

The order is a requirement ([ADR-0064](adr/0064-a-paired-skill-change-is-published-proved-then-pinned.md)).
A Skill prompt is authored in
[`bradcstevens/git-loopy-skills`](https://github.com/bradcstevens/git-loopy-skills)
and mirrored nowhere. A working clone is expected as a sibling of this
checkout, `../git-loopy-skills`. The pin moves last. A pin that moves before
the proof is the failure this sequence exists to prevent.

1. **Publish** the Skill change upstream. Commit it in the sibling clone and
   push it, so the change is a full 40-character SHA. An uncommitted tree is
   not a published revision. There is no catalog in this checkout to edit.
2. **Preview, if you want, without moving the pin.** `uv run --project
   git-loopy/python python -m git_loopy.skill_candidate <clone>` reads the
   clone as it stands, including uncommitted edits, and is not a promise
   about the pin. That preview does not authorize the pin move.
3. **Prove the published revision.** Run the same command against a checkout
   of the SHA you published, clean of later edits. A pass still does not move
   the pin. `python -m git_loopy.skill_source` cannot stand in for this step:
   it fetches the pin, so it cannot judge a revision the pin does not yet name.
   If a retired Skill breaks the proof, reconcile the consumers before
   rerunning it; a failed preview never authorizes moving the pin.
   Reconcile the pin's consumers in that same change: the
   offline revision and Skill-name snapshot in `tests/test_prompt.py`, the
   README's catalog table, this document's revision, counts and upgrade notes,
   and both `PROMPT.md` copies when a Skill is added, renamed, or retired.
   Decide explicitly whether new Skills belong in an
   autonomous Iteration; user-invoked operations must not become implicit
   follow-up work. Keep the Required Skills unchanged unless the Run contract
   itself is changing.
4. **Pin last.** Only after that proof passes and the consumers are ready,
   edit `skill_source.json` to that SHA as the last file edit. The git-loopy
   commit names the upstream revision and the Skill edits it carries.
   Then run the Python feedback loop from `AGENTS.md`.
   Acquiring the new pin so the live-catalog guards run rather than skip is
   confirmation after the pin move, not a substitute for the proof above.

Every operator picks the new catalog up on their next Run. There is no vendored
catalog to regenerate: the claim in
[`THIRD_PARTY_LICENSES.txt`](../git-loopy/python/git_loopy/THIRD_PARTY_LICENSES.txt)
names this pin rather than repeating a revision that could drift away from it.

### Upgrading existing policies

See [run-wide model selection](#run-wide-model-selection) for the current
pin and the [model inventory](#sdk-runtime-and-model-inventory) for the renamed Skills. The seven Agent profiles and
their Required and Permitted Skills are unchanged.

Remove `required-skills` from custom Run instructions. Required Skills now come
only from the installed profiles, and the Minimal Skill policy is `code-review`,
`diagnosing-bugs`, and `tdd`. Both Run preflight and `doctor` refuse the retired
key. A missing or stale profile install must be repaired before a Run.

The catalog uses `GLOSSARY.md`, or `GLOSSARY-MAP.md` for multiple contexts.
The Run prompt reads only these root entry points, in both domain reading and
plan stress-testing; it no longer falls back to `CONTEXT.md` / `CONTEXT-MAP.md`.
A repository still on those legacy names should accept the `git mv` migration
that `/setup-git-loopy-skills` offers. Declining it keeps the legacy paths in
that repository's `docs/agents/domain.md`, which the Run prompt reads first.

Choose the task's Skill directly; see the [manual workflow](workflow.md#where-implement-fits) and
[completion hook migration](agents/chain-hooks.md).

The installed catalog is replaced wholesale, but saved Skill policies are not
rewritten. If a policy still enables `writing-great-skills`, use
`git-loopy skills edit --project` or `--global` for that scope to remove the
retired name and select `writing-for-agents` only if wanted. Check custom
`PROMPT.md` files for the retired name too. See
[Skill-policy troubleshooting](skill-policy.md#troubleshooting) for missing-name
diagnostics.

Remove `skill-router`, `loose-ends`, and `build-iterated-agentic-loop` from
saved policies and custom prompts as well. The policy repair remains an
explicit operator action rather than an automatic rewrite.

When moving to the revised catalog, remove enabled names from the
[retirement list](#catalog-retirement-compatibility-1063) in the affected policy
and custom prompts. Retiring the release skills does not change
[Promotion](releases/README.md#release-target-and-promotion) or remove the
[assessment service](release-assessment.md).

Replace `sync-model-roster` with `model-roster` and `set-task-models` with
`model-routing` in saved policies and custom prompts. For older `model-fit`
workflows, review the [scope and cost differences](https://github.com/bradcstevens/git-loopy-skills/blob/a6a260d4e5f0f5d986301e496971844d3dcc6851/skills/model-routing/references/modes.md#migration)
before selecting a replacement.

Remove `batch-grill-me` and `resolving-merge-conflicts` from saved policies and
custom prompts. Use `implement` for human-led conflict resolution and review
the resolved head. Run and Recovery instructions carry their conflict
procedure directly; no in-Run profile requires `implement`.

New catalog members do not automatically enter an existing allowlist.
`implement-spec` orchestrates an entire spec's ticket graph and `retro` needs a
user, so neither runs inside an unattended Iteration. `pr` is optional
pull-request body guidance, not permission to create or merge a PR.
Profiles keep `model-routing`, `model-scorecard`, `model-roster`, `push`,
`wizard`, and `wait-what` out of autonomous Iterations, regardless of policy
enablement. A Run has no Release assessment service; that
[advisory conversation](release-assessment.md) remains outside Runs.
Install the catalog into your agent client separately to invoke these yourself; doing
so neither changes git-loopy's saved policy nor authorizes a release.
