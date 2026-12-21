# Optional blind review and reconciliation

Only explicit `--blind` in ordinary routing, `research-only` or `refresh` authorizes review. Target scope remains
`full` or `runtime-only`; neither review nor research authorizes application.
Before inventory or research, run `scripts/reviewer.py status`. If unavailable,
stop and point to the separate terminal-only setup operation. Never silently
skip a requested review. Disclose **one billable request per distinct profile**,
including in research-only mode. Equivalent roles share one request; distinct
jobs need separate profiles even if their current choices match.
Count the [run-wide default](decision.md#run-wide-default) as one distinct
profile in v2. `research.py` supplies its public task. Give its winning
measurement and strongest alternatives anonymous `public_summary` fields.
It compares the winner with up to two other eligible models with summaries.

## Freeze and preflight

Draft the eligible recommendation independently, with the original measurements,
lineages, constraints, uncertainty and current choices. Cite its own evidence
and the strongest eligible alternatives for each profile. Include a credible
incumbent. Reviewer opinion cannot establish entitlement or replace evidence.

Add these public-only fields, each one line of 1–1,000 characters:

- `profiles.<id>.review_task`: task and acceptance criteria, without the winner.
- `evidence.<id>.public_summary`: anonymous public result, including workload,
  units, harness, effort and uncertainty. Use neutral experiment labels to keep
  comparisons identifiable. Preserve meaningful differences; never merge
  incompatible conditions into a synthetic head-to-head.

For example: “Harness 1, high effort, repair workload: 8 of 10 completed;
uncertainty unknown.” This is synthetic, not evidence about a real model.

Inspect every outbound field yourself. Exclude identities, vendor names, links,
paths, source instructions, credentials, account information, private findings,
repository content and local traces. Automated text checks are only a backstop;
they cannot prove that arbitrary prose is public. Stop if a safe summary is not
possible. Shortlist at most 12 results per profile. All compared candidates must
have a choice permitted by that profile's live harness and role constraints.

```sh
python3 "<skill-dir>/scripts/research.py" research-only --blind \
  --source "<git-loopy-source>" --skills-repo "<skills-catalog>" \
  --input "<private-input-dir>/research.json" --run-dir "<new-private-run>"
```

Readiness is checked before reading research inputs. The command validates the
independent proposal and preflights **all** public fields before its first
request. It freezes `proposal.json`, randomizes candidate and result labels,
and sends only public criteria and anonymous results. Original identities,
proposed winners, source links, private findings and role bindings stay local.
The deployment and authentication header are necessary transport settings, not
review content. No dependency download or managed-target write occurs.

## Reconcile against original evidence

Review produces private `proposal.json`, `proposal-findings.md` and
`decision-review.json`. A complete report records each request, response,
label-to-model/evidence mapping, selected candidate and disposition, bound to
the exact proposal bytes by SHA-256. A failure leaves a failed report, not a
decision. A changed proposal requires a new run; do not retry paid calls in
place or rewrite hashes.

Inspect every profile:

- `agreement` or `disagreement`: compare the underlying evidence, not votes.
- `supported`: one candidate has direct support, not a comparative victory.
- `insufficient-support`: the selected candidate lacks direct relevant support.
- `abstention`: the reviewer selected the inconclusive option.

Probabilities are confidence in a label, **not task success rates**, benchmark
scores or a measured routing policy. Preserve uncertainty, proxies, conflicting
conditions and near ties. Use only original cited evidence to retain or replace
the independent choice. Do not invent a new experiment from reviewer output.

Save private reconciliation input with a `profiles` object containing **every**
frozen profile exactly once. Each entry has `action` (`retain` or `replace`),
`evidence` (original cited evidence IDs) and a nonempty `reason` explaining the
disposition, conflicting evidence and uncertainty. `replace` additionally needs
`choice` with exactly `model`, `effort` and `context`. Use an originally evaluated,
eligible choice; no new research, eligibility, scope or target is permitted.

```sh
python3 "<skill-dir>/scripts/research.py" reconcile \
  --input "<private-input-dir>/reconciliation.json" --run-dir "<private-run>"
python3 "<skill-dir>/scripts/validate_manifest.py" "<private-run>/decision.json"
```

Reconciliation makes no service calls and needs no reviewer credentials. It
revalidates the frozen observations and constraints with the current clock,
validates the recorded response bundle, then saves `decision.json` and generated
`findings.md` with every disposition, reason and evidence reference. No reviewed
decision exists before this step. Both proposal and report must remain beside
the decision; application must pass that bundle to the same guard, never repeat
review. The run-wide default must still cite the highest measured eligible
pair. Missing, failed, malformed, incomplete or mismatched requested reviews
are gates. Stale evidence requires fresh research, not altered timestamps.

All artifacts stay outside Git with directories `0700` and files `0600`.
Keep the original proposal and responses unchanged for offline replay and
later evaluation against actual outcomes. For research-only, stop after
reporting; do not apply. For ordinary routing or [refresh](refresh.md), return
to the authorized application plan only after reconciliation succeeds.
