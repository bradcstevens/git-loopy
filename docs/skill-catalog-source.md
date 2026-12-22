# The Skill catalog's source of record

> Where git-loopy's **Skills project** lives, how **Standalone installations**
> and the Python Runner's **Catalog snapshot** get onto your machine, what
> changed at cutover under ADR-0023, ADR-0025, and ADR-0064, and how maintainers
> validate and upgrade installations.

Read this when you are editing Skills or Agent profiles, auditing what an
installation obtains, or answering "which Skills did that Run actually use?".
The architecture decisions behind it are
[ADR-0109](adr/0109-git-loopy-owns-the-skills-project.md) (git-loopy owns the
Skills project, standalone installations, and the Catalog snapshot), amending
[ADR-0023](adr/0023-pinned-external-skill-catalog.md),
[ADR-0025](adr/0025-installed-skill-catalog.md), and
[ADR-0064](adr/0064-a-paired-skill-change-is-published-proved-then-pinned.md)
while retaining [ADR-0086](adr/0086-agent-profiles-are-markdown-beside-the-skills-proved-and-installed-with-the-catalog.md)
(profile validation) and [ADR-0087](adr/0087-the-planner-is-generated-from-the-pin-and-launched-into-the-loop-engineers-harness.md)
(the human-led Planner). Which Skills a Run may *load* is a separate question,
answered by [`docs/skill-policy.md`](skill-policy.md).

---

## One authoring home, two installation paths

`bradcstevens/git-loopy` is the sole authoring home of the **Skills project**
(`skills/`, `profiles/`, `scripts/`, `docs/skills/`, opt-in `agents/`, and dual-MIT
`LICENSE`). Two independent cadences serve standalone clients and autonomous Runs:

```
bradcstevens/git-loopy (published main)                authoring source of record
    │
    ├──► npx skills add bradcstevens/git-loopy         Standalone installation (direct client)
    │
    └──► Python Runner build (git_loopy/_catalog_snapshot/)
             │  verified at build time; staged locally at init / update / doctor --apply / plan / Run
             ▼
         <config-home>/git-loopy/{skills,profiles,LICENSE}   the installed catalog
```

| Path | Source | Lives in | Reached |
| --- | --- | --- | --- |
| **Standalone installation** | `bradcstevens/git-loopy` on published `main` | your agent client's Skill directory (for example `~/.copilot/skills/` or `.agents/skills/`) | when you run `npx skills add` or `npx skills update` |
| **Catalog snapshot** | `git_loopy/_catalog_snapshot/` inside the built Python Runner (`<release-version>+sha256:<digest>`) | inside the Python Runner distribution | offline during `init`, `update`, `doctor --apply`, `plan`, and Run preflight |
| **Installed catalog** | staged and verified from the Runner's **Catalog snapshot** | `<config-home>/git-loopy/skills/` (beside `profiles/`, `LICENSE`, and `skill-catalog.json`) | from disk, every Iteration |

`<config-home>` is `$XDG_CONFIG_HOME` if set, else `~/.config` — the same rule
the rest of git-loopy's global scope follows, so the catalog sits beside the
`config.toml` that governs it. Its managed siblings stay *outside* `skills/`, so
nothing bookkeeping-shaped can be mistaken for a Skill:

| Path | What it is |
| --- | --- |
| `<config-home>/git-loopy/skills/` | the Skill root: the 45 top-level public Skills (49 selectable), and nothing else |
| `<config-home>/git-loopy/profiles/` | the seven Task-type Agent profiles, installed beside the Skills |
| `<config-home>/git-loopy/LICENSE` | the dual-MIT notice (`Brad Stevens` and `Matt Pocock` / `mattpocock/skills`) |
| `<config-home>/git-loopy/skill-catalog.json` | the schema-2 install record: `packaged-snapshot`, `<release-version>+sha256:<digest>`, Skill names, and per-root + notice digests |
| `<config-home>/git-loopy/skill-catalog/` | legacy pre-cutover private Git checkout (preserved untouched on upgrade; never fetched or read by current Runners) |

Your project's `.copilot/skills/` is **not** read by git-loopy, nor is a
repository checkout's `skills/`. The **installed catalog** is the only Skill
source git-loopy reads directly for a Run: Copilot CLI's own personal, plugin,
built-in, and custom sources (including `~/.copilot/skills/`) remain discoverable
in the **Skill catalog** for names enabled by the **Skill policy** and allowed by
the active profile, but the installed catalog always wins on a canonical-name
clash. Editing a working copy or installing a same-named personal Skill never
replaces a released Runner's managed winners until that Runner is rebuilt.

---

## When it installs, and how upgrade and recovery work

| Moment | Behaviour |
| --- | --- |
| `git-loopy init` | stages and verifies the local **Catalog snapshot** **before** collecting anything, because the Skill policy you choose is a choice among the installed catalog |
| `git-loopy plan`, `git-loopy update`, `git-loopy doctor --apply`, and every Run | verify `skills/`, `profiles/`, executable helper bits, and `LICENSE` against the Runner's expected snapshot; **catalog setup and repair open no network connection** (Commands such as `update` for TUI helper / prompt diffing, `upgrade`, tracker reads, or live routing/model checks still perform their own normal network requests) |
| already matching (`matching`) | catalog verification is a local no-op; zero catalog files rewritten |
| upgrading from a pre-cutover Release (`legacy_migratable`) or older snapshot (`stale_snapshot`) | recognized managed `skill-catalog.json` (including schema-1/schema-2 `bradcstevens/git-loopy-skills` records) stages `skills/`, `profiles/`, and `LICENSE` together, replaces stale/retired managed contents wholesale, commits the new record last, and preserves saved Config, `PROMPT.md`, personal `~/.copilot` installs, and any legacy `skill-catalog/` cache |
| managed file edited or deleted (`drifted_managed`) | detected by digest, notice, or executable-mode check (`doctor` reports `drifted` read-only); repaired locally from the snapshot by `doctor --apply`, `update`, `plan`, or Run refresh |
| interrupted replacement (`interrupted_replacement`) | `.skill-catalog.json.incoming` or staging residue refuses Runs so mixed versions never execute; `doctor --apply` or `update` completes replacement cleanly |
| developer links or unrecorded files (`symlinked_path`, `ambiguous_ownership`, `unsafe_path`) | both read-only `doctor` and mutating refresh/repair refuse without following symlinks or overwriting unowned files, printing the exact path to unlink or move first |
| unbuilt editable checkout or missing/tampered snapshot | refuses closed (`could not verify` in `doctor`), never falling back to a Git fetch, live checkout, or unverified local directory; build and install a standard wheel/tool build (`uv build` / `uv tool install`) rather than running an unbuilt editable checkout |

---

## What changed at cutover, and what stays true

At the [ADR-0109](adr/0109-git-loopy-owns-the-skills-project.md) cutover (#1068):

- **Replaced from [ADR-0023](adr/0023-pinned-external-skill-catalog.md):** the
  external `bradcstevens/git-loopy-skills` source of record, `git_loopy/skill_source.json`,
  and `python -m git_loopy.skill_source` network acquisition are retired.
  `bradcstevens/git-loopy` is the sole authoring home, and `bradcstevens/git-loopy-skills`
  remains read-only at its existing address for pre-cutover Releases and
  historical links (its issues were not moved or duplicated).
- **Reversed in part from [ADR-0025](adr/0025-installed-skill-catalog.md):** a
  Python Runner distribution now ships one build-time **Catalog snapshot**
  (`git_loopy/_catalog_snapshot/snapshot.json`, `skills/`, `profiles/`, `LICENSE`)
  generated from the reviewed tree — including from a Git-free source archive —
  instead of fetching Skills over the network. ADR-0025's **managed installation
  boundary** stays intact: git-loopy itself reads only
  `<config-home>/git-loopy/skills/` and `<config-home>/git-loopy/profiles/`
  (never a working copy), `git_loopy/` in an editable checkout carries no
  unbuilt `_catalog_snapshot/`, and Copilot-discovered personal or plugin Skills
  remain usable when enabled by policy and allowed by the profile without ever
  overriding managed catalog winners.
- **Replaced from [ADR-0064](adr/0064-a-paired-skill-change-is-published-proved-then-pinned.md):**
  contributors and unattended Iterations no longer publish to a sibling
  `../git-loopy-skills` clone and bump a pin last. Skill, profile, and Runner
  edits land together in one pull request here ([`docs/agents/skills-repository.md`](agents/skills-repository.md)).
- **Preserved unchanged:**
  - **Existing Releases** (`v0.11.3` and earlier) keep their published behavior
    and continue resolving their immutable commits from `bradcstevens/git-loopy-skills`.
  - **Personal installs and developer links** in `~/.copilot/` (or `.agents/`)
    are never rewritten by git-loopy, and `scripts/link-skills.sh` targets only
    the selected interactive client home.
  - **Skill precedence and closed-world policy** ([Wrapper contract §17.1](wrapper-contract.md#171-vocabulary)):
    canonical-name identity, `installed catalog` (`packaged`) precedence over
    client sources, the three-Skill **Minimal Skill policy** (`code-review`,
    `diagnosing-bugs`, `tdd`), and per-profile exposure (`Required ∪ (Permitted ∩ Effective Skill policy)`).
  - **Profile validation and read-only Reviewer** ([ADR-0086](adr/0086-agent-profiles-are-markdown-beside-the-skills-proved-and-installed-with-the-catalog.md),
    [Wrapper contract §18.4](wrapper-contract.md#184-profile-activation-python-contract-245)):
    all seven `<task-type>.md` profiles, Required/Permitted resolution, retired
    `PROMPT.md` `required-skills` refusal, session memory/history isolation, and
    read-only `review` enforcement.
  - **Planner** separation and approval ([ADR-0071](adr/0071-the-planner-stays-outside-the-run.md),
    [ADR-0087](adr/0087-the-planner-is-generated-from-the-pin-and-launched-into-the-loop-engineers-harness.md)):
    `git-loopy plan` generates `git-loopy-planner.agent.md` from the verified
    installed `planning` profile into `<config-home>/git-loopy/planner/<pid>/`,
    refuses shadowed same-name agents, runs interactively outside every Run, and
    leaves the ticket graph a proposal until the Loop engineer approves it.
  - **Dormant Runner members** (`shell` and `PowerShell`) keep their 0.11.2
    runtime behavior unchanged; their direct `copilot` sessions install public
    Skills from `bradcstevens/git-loopy` via `npx skills add`.

---

## Pre-cutover pin history (archived reference)

Before ADR-0109 imported `bradcstevens/git-loopy-skills` (457 commits through
`606fafc93ccef5e63493972ac7f3633e08d28dcd`, recorded in
[`docs/skills/import-provenance.json`](skills/import-provenance.json)), Python
Releases pinned external commits in `skill_source.json`. The milestones below
remain historical provenance for pre-cutover Releases and policy migrations.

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
passed the [candidate proof](#judging-snapshot-inputs-and-candidate-edits-offline) before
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

The clean published revision passed the [candidate proof](#judging-snapshot-inputs-and-candidate-edits-offline)
before the pin moved. It carries 45 top-level Skills, including the new
interactive `/sync-branch`. The seven profiles and setup label vocabulary
are unchanged. No new Skill is enabled automatically.

### Run-wide model selection (final pre-cutover pin)

The final external pin before the ADR-0109 cutover was
[`a6a260d4e5f0f5d986301e496971844d3dcc6851`](https://github.com/bradcstevens/git-loopy-skills/commit/a6a260d4e5f0f5d986301e496971844d3dcc6851)
(followed in the import merge by `50cca9c8` and `606fafc9`, recorded in
[`docs/skills/import-provenance.json`](skills/import-provenance.json)).
`/model-scorecard` recommends the SDK-supported model and effort with the
highest measured Artificial Analysis Intelligence Index for each context
tier. `/model-routing` and `/model-routing refresh` apply the shared tier's
winner to the top-level `model` and `reasoning_effort` in global Config and
the source checkout's `git-loopy/config.toml`. This pair can use `max`
independently of the seven Task routes. Replaying a v1 decision preserves it.

All 45 top-level Skills (49 selectable), seven profiles and setup labels
continue in `bradcstevens/git-loopy` without changing model settings on catalog
refresh.

---

## Judging snapshot inputs and candidate edits offline

Every Python Runner build and the Python Integration suite validate the root
snapshot inputs (`skills/`, `profiles/`, `LICENSE`) and compatibility contracts
(`README.md` Skill references and `skills/setup-git-loopy-skills/triage-labels.md`).
Run the same check directly from the repository root (or pass an explicit
candidate directory):

```bash
uv run --project git-loopy/python python -m git_loopy.skill_candidate
```

The check reads the directory as it stands on disk, **uncommitted** edits
included, without Git metadata, Node, Ruby, an installed catalog, or network
access. It mutates no files, Config, or installation.

| Proof | A failure names |
| --- | --- |
| *Skill layout* | symlinks, loose files, missing `SKILL.md`, canonical-name mismatches, missing per-Skill `LICENSE`, or stale/missing generated private resources (`Skill layout: ...`) |
| *License notices* | missing or altered dual-MIT / `mattpocock/skills` attribution markers (`License notice: ...`) |
| *Skill references* | the front-door reference that no longer resolves (`Skill reference does not resolve: grill-me`) |
| *Label vocabulary* | the provisioned label the candidate's `setup-git-loopy-skills/triage-labels.md` stopped providing (`Label vocabulary stopped providing: ready-for-agent`) |
| *Agent profiles, including Required and Permitted Skills* | each profile and broken rule, including an absent Skill or forbidden outside-Run Skill, for example `Agent profile: review.md [review]: must be read-only and require code-review` |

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

A dropped triage-label row is a failure even when the canonical default would
have filled that label back in. The template is what a consumer repository
receives; the fallback is not the candidate providing the label.

| Failure | Means |
| --- | --- |
| **path does not exist** | name an existing directory; nothing is fetched to fill it in |
| **not a Skills checkout** | the directory is missing `skills/`, `profiles/`, or `LICENSE` |

---

## Authoring, validating and rebuilding in one repository

Under [ADR-0109](adr/0109-git-loopy-owns-the-skills-project.md), there is no
external pin to bump last. Instead:

1. **Edit in place.** Update `skills/`, `profiles/`, `docs/skills/`, and any
   paired Runner consumers (`README.md`, `git-loopy/PROMPT.md`,
   `git-loopy/python/git_loopy/PROMPT.md`, `tests/test_prompt.py`) in one
   branch of `bradcstevens/git-loopy`.
2. **Regenerate derived files when inputs change.** Run
   `python3 scripts/sync-shared-skill-resources.py --write`,
   `python3 scripts/sync-model-inventory.py --write`,
   `python3 skills/model-scorecard/scripts/sync_skill_headers.py --skills-repo . --write`,
   or `node scripts/build-readme.mjs` as needed (see
   [`docs/agents/skills-repository.md`](agents/skills-repository.md)).
3. **Validate live edits.** Run
   `uv run --project git-loopy/python python -m git_loopy.skill_candidate`,
   `bash scripts/validate-skills.sh` (full authoring and 49-Skill standalone
   isolation suite), and the Python suite from `AGENTS.md`.
4. **Rebuild to update an installed Runner.** Live checkout edits do not alter
   an already-built Runner's **Catalog snapshot**, and an unbuilt editable
   checkout (`uv run --project git-loopy/python git-loopy`) intentionally omits
   `_catalog_snapshot` so `init`, `doctor`, `plan`, and Runs refuse closed until
   built. Build and install a standard wheel/tool build (`uv build --project
   git-loopy/python` and `uv tool install --reinstall ./git-loopy/python` or a
   published Release tag), then run `git-loopy update` or `git-loopy doctor --apply`
   to stage and verify the new snapshot into `<config-home>/git-loopy/`.
   Standalone client users pick up published `main` changes independently with
   `npx skills update`.

[`THIRD_PARTY_LICENSES.txt`](../git-loopy/python/git_loopy/THIRD_PARTY_LICENSES.txt)
describes the built **Catalog snapshot**, both MIT notices, and the preserved
historical `bradcstevens/git-loopy-skills` provenance.

### Upgrading existing policies

See [What changed at cutover](#what-changed-at-cutover-and-what-stays-true) for
automatic migration of pre-cutover managed installations and the [model inventory](#sdk-runtime-and-model-inventory) for renamed Skills. The seven Agent profiles and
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
workflows, review the [scope and cost differences](../skills/model-routing/references/modes.md#migration)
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
