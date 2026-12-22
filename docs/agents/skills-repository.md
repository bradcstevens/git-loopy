# Skills project authoring

This repository (`bradcstevens/git-loopy`) is the sole authoring home of the
**Skills project** ([ADR-0109](../adr/0109-git-loopy-owns-the-skills-project.md)).
Public Skills live under `skills/<name>/SKILL.md` (with nested selectable Skills
inside their parent), the seven **Agent profiles** live under `profiles/*.md`,
maintainer generators and suites live under `scripts/`, Skill guides live under
`docs/skills/`, opt-in interactive custom agents live under `agents/*.agent.md`,
and `LICENSE` retains both MIT notices (including the attribution to
`mattpocock/skills`).

Do not edit `<config-home>/git-loopy/skills/`,
`<config-home>/git-loopy/profiles/`, or the legacy
`<config-home>/git-loopy/skill-catalog/` cache — the Runner verifies and repairs
its managed installation from its local **Catalog snapshot**, so hand-edits
there are overwritten on refresh (ADR-0025, ADR-0109). Do not clone, push to, or
file issues in the historical `bradcstevens/git-loopy-skills` repository: it is
strictly read-only for pre-cutover Releases and historical links, and ADR-0064's
former publish-prove-pin sequence across two repositories is retired.

## Authoring, generators and Skill headers

- **One pull request.** Change a Skill (`skills/`), an Agent profile
  (`profiles/`), and the Runner (`git-loopy/`) together in this checkout so
  reviewers and CI judge the complete change before landing.
- **Shared private resources.** Required shared procedures, templates, helpers,
  and per-Skill `LICENSE` notices have one editable source and deterministic
  projections inside each consuming Skill so direct Git installs work standalone.
  After editing a shared source, regenerate and check with:
  ```bash
  python3 scripts/sync-shared-skill-resources.py --write
  python3 scripts/sync-shared-skill-resources.py --check
  ```
- **Model family bundles and headers.** Every `SKILL.md` carries generated
  `model`, `effort` (nullable for uncontrolled models), and `context` headers
  derived from `skills/model-scorecard/profiles.json` and
  `skills/model-scorecard/references/skill-headers.json`, projected into
  `skills/**/SKILL.md` and opt-in `agents/<skill>.agent.md` (`to-tickets` keeps
  its Skill and model mapping for the Planner and fallback without an
  interactive persona). Do not hand-tune generated headers; preserve handwritten
  agent prose outside the `model-scorecard` markers:
  ```bash
  python3 scripts/sync-model-inventory.py --write
  python3 skills/model-scorecard/scripts/sync_skill_headers.py --skills-repo . --write
  ```
- **Positional parameters in `SKILL.md`.** Before an agent reads a `SKILL.md`,
  the skill loader substitutes unbraced `$0`, `$1`, ... with invocation words
  (or empty when omitted). Always brace shell positional parameters as `"${1}"`
  or move shell code into a bundled script.
- **Generated Skill index.** `docs/skills/README.md` owns the generated
  `<!-- skills:start -->` / `<!-- skills:end -->` table (`node scripts/build-readme.mjs`);
  root `README.md` keeps its curated Skill overview tables.

## Validating live edits and rebuilding the Runner

Live edits in `skills/` and `profiles/` are validated directly from this
checkout, without becoming an implicit runtime override for an already-installed
Runner:

1. **Offline compatibility proof (no Node or Ruby required):**
   ```bash
   uv run --project git-loopy/python python -m git_loopy.skill_candidate
   ```
   Reads `skills/`, `profiles/`, `LICENSE`, and `README.md` in this checkout,
   reaches no network, and mutates no installation or Config. This same check
   runs inside the Python suite row of `AGENTS.md`.
2. **Full Skill authoring gate (Skill contributors and CI):**
   ```bash
   bash scripts/validate-skills.sh
   ```
   Requires `git`, `ruby` (with bundled `psych`), `node`, `npm`, `npx`,
   `python3`, `jq`, a prepared runtime Python (`MODEL_ROUTING_RUNTIME_PYTHON`,
   defaulting to `git-loopy/python/.venv/bin/python`) that imports both
   `git_loopy` and `copilot`, and an offline-capable Copilot CLI reader
   (`MODEL_ROUTING_COPILOT`, `copilot >= 1.0.125`). Missing or incompatible
   readers fail closed instead of skipping acceptance checks. Hook suites run in
   disposable fixture repositories so the primary checkout's
   `.git-loopy/hook-invocations.jsonl` is never polluted.
3. **Developer interactive links (opt-in client testing only):**
   ```bash
   scripts/link-skills.sh --copilot-home "$COPILOT_HOME"
   ```
   Links `skills/` and opt-in `agents/*.agent.md` into the selected interactive
   Copilot client home only (`~/.copilot` by default). It refuses non-symlink
   collisions and refuses any path that aliases `<config-home>/git-loopy/`.
4. **Rebuild to update a Python Runner's Catalog snapshot:**
   An editable `.venv` (`uv sync --project git-loopy/python`) runs pytest,
   ruff, and `python -m git_loopy.skill_candidate`, but intentionally carries no
   `_catalog_snapshot` inside `git_loopy/` — running `uv run --project
   git-loopy/python git-loopy` for `init`, `doctor`, `plan`, or a Run refuses
   closed (`Catalog snapshot is invalid or corrupt`). Build and install
   a standard wheel/tool build (`uv build --project git-loopy/python` and
   `uv tool install --reinstall ./git-loopy/python`), then run `git-loopy update`
   or `git-loopy doctor --apply` to stage and verify the rebuilt snapshot.

The Integration gate in `AGENTS.md` still reaches no network and runs from this
repository alone, without requiring Node or Ruby with Psych on every Integration
host (`skills-authoring-gate.yml` runs `scripts/validate-skills.sh` and the
Python 3.9 chain check in CI).

## Cutover rehearsal and pre-merge check

Before landing #1068's history-preserving cutover pull request (and again after
any Acceptance commit in #1085), allocate a fresh per-SHA proof directory and
workspace path (never destructively clear old proof directories), prove the exact
clean committed `HEAD` archive without editing `VERSION` or faking a Release tag,
then run the read-only live tip, paginated destination open-issue, ancestry,
closing-reference, and rehearsal-binding check:

```bash
CANDIDATE_HEAD="$(git rev-parse HEAD)"
CANDIDATE_TREE="$(git rev-parse 'HEAD^{tree}')"

uv run --no-sync --project git-loopy/python --all-extras \
  python -m git_loopy.cutover_rehearsal prove \
  --repository-root . \
  --archive-output "$PROOF_DIR/candidate-${CANDIDATE_HEAD:0:8}.tar" \
  --workspace "$WORKSPACE_PARENT/rehearsal-${CANDIDATE_HEAD:0:8}" \
  --evidence-output "$PROOF_DIR/rehearsal-evidence-${CANDIDATE_HEAD:0:8}.json" \
  --expected-head "$CANDIDATE_HEAD" \
  --expected-tree "$CANDIDATE_TREE"

uv run --no-sync --project git-loopy/python --all-extras \
  python -m git_loopy.cutover_rehearsal check \
  --repository-root . \
  --expected-head "$CANDIDATE_HEAD" \
  --expected-tree "$CANDIDATE_TREE" \
  --rehearsal-evidence "$PROOF_DIR/rehearsal-evidence-${CANDIDATE_HEAD:0:8}.json"
```

The rehearsal evidence (`git-loopy.cutover-rehearsal/1`) is explicitly
`publishable: false` and cannot stand in for a Promotion's Release Installation
or smoke evidence. `check` prints `status: "ready"` only when bound rehearsal
evidence, live remote `refs/heads/main` tip reads, and all paginated destination
open issue numbers (or an explicitly supplied fresh `--open-destination-issues-file`)
all pass; `--preview-offline` reports `status: "offline_preview"` and is never
ready-to-merge proof. Keep the single pull request on a history-preserving merge
(`gh pr merge --merge`, never `--squash` or `--rebase`) so the imported
`bradcstevens/git-loopy-skills` commits stay reachable ancestors on `main`.
If either published `main` tip moves before merge, `check` fails closed: merge
the moved tip with two-parent ancestry, update `docs/skills/import-provenance.json`,
and repeat the proofs on the new `HEAD`.

