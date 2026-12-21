"""Private frozen-proposal review and evidence-based reconciliation."""

import copy
import hashlib
import json
import os
import random
from datetime import datetime, timezone

import reviewer
import validate_manifest as guard


def save(run, name, value):
    content = value if isinstance(value, str) else json.dumps(value, indent=2, allow_nan=False) + "\n"
    with os.fdopen(os.open(run / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                   "w", encoding="utf-8") as stream:
        stream.write(content)
    return content.encode("utf-8")


def preflight(proposal, key):
    jobs = {}
    randomizer = random.SystemRandom()
    for name, profile in proposal["profiles"].items():
        refs = list(profile["evidence"])
        models = sorted({proposal["evidence"][ref]["model"] for ref in refs})
        roles = [f"{namespace}:{role}" for namespace in ("copilot", "git_loopy")
                 for role, binding in proposal[namespace].items() if binding == name]
        # validate_run_default already requires every cited variant to fit the SDK tier.
        run_default = proposal.get("routing_version") == 2 and name == "run_default"
        for model in (() if run_default else models):
            eligible = False
            for choice in proposal["constraints"][roles[0]]["allowed"]:
                if choice["model"] != model:
                    continue
                comparison = copy.deepcopy(proposal)
                comparison["profiles"][name].update(choice)
                try:
                    guard.validate(comparison, datetime.now(timezone.utc))
                except guard.InvalidManifest:
                    continue
                eligible = True
                break
            guard.require(eligible, f"profile {name}: public result has no eligible comparison "
                          "under current role, harness and scope constraints")
        randomizer.shuffle(refs)
        randomizer.shuffle(models)
        candidates = {chr(65 + i): model for i, model in enumerate(models)}
        references = {f"r{i}": ref for i, ref in enumerate(refs, 1)}
        jobs[name] = {
            "candidates": candidates, "refs": references,
            "request": guard.review_payload(proposal, name, candidates, references, key),
        }
    return jobs


def review(run, proposal_raw, jobs, settings):
    report = {
        "reviewer": reviewer.MODEL, "status": "failed",
        "proposal_sha256": hashlib.sha256(proposal_raw).hexdigest(),
        "reviewed_at": datetime.now(timezone.utc).isoformat(), "profiles": {},
    }
    proposal = json.loads(proposal_raw)
    try:
        for name, job in jobs.items():
            guard.require((run / "proposal.json").read_bytes() == proposal_raw,
                          "proposal changed during review; start a new run")
            answers = reviewer.ask(settings, **job["request"])
            selected, disposition = guard.review_outcome(job, answers, proposal["profiles"][name]["model"])
            report["profiles"][name] = {
                **job, "response": {"model": reviewer.MODEL, "answers": answers},
                "selected": selected, "disposition": disposition,
            }
            guard.require((run / "proposal.json").read_bytes() == proposal_raw,
                          "proposal changed during review; start a new run")
        report["status"] = "complete"
    finally:
        save(run, "decision-review.json", report)


def reconcile(run, entries, now):
    reviewer.check_private(run, directory=True)
    guard.object_value(entries, "reconciliation input")
    guard.require(not (run / "decision.json").exists(), "decision already exists; choose a new run")
    proposal_raw, proposal = guard.private_json(run / "proposal.json")
    report_raw, report = guard.private_json(run / "decision-review.json")
    guard.require(report.get("status") == "complete", "requested review failed or is incomplete; start a new run")
    guard.require(set(guard.object_value(report.get("profiles"), "review profiles"))
                  == set(proposal["profiles"]), "review must cover every frozen profile exactly")
    decision = copy.deepcopy(proposal)
    dispositions = guard.object_value(entries.get("profiles"), "reconciliation profiles")
    guard.require(set(dispositions) == set(proposal["profiles"]),
                  "reconciliation must cover every frozen profile exactly")
    for name, entry in dispositions.items():
        profile = decision["profiles"][name]
        guard.object_value(entry, "reconciliation")
        if entry.get("action") == "replace":
            profile.update(guard.object_value(entry.get("choice"), "replacement choice"))
        profile["evidence"] = entry.get("evidence")
        profile["rationale"] = entry.get("reason")
    decision["review"] = {
        "status": "complete", "proposal_sha256": hashlib.sha256(proposal_raw).hexdigest(),
        "report_sha256": hashlib.sha256(report_raw).hexdigest(), "profiles": dispositions,
    }
    decision["findings"]["review_disposition"] = guard.reconciliation_findings(report, dispositions)
    guard.validate(decision, now, run)
    guard.require((run / "proposal.json").read_bytes() == proposal_raw
                  and (run / "decision-review.json").read_bytes() == report_raw,
                  "review bundle changed during reconciliation; retry with original artifacts")
    return decision
