#!/usr/bin/env python3
"""Authoring suite for #1071: isolated interview Skills and generated private resources.

Exercises:
1. Deterministic shared-resource generation, repeatability, LICENSE propagation,
   frontmatter stripping (no accidental extra Skill registration), and actionable
   drift detection when an authoritative source changes without updating consumers.
2. Standalone ``skills@1.10.1`` installation (and ``copilot skill list`` discovery)
   of ``grill-with-docs``, ``grill-me``, ``grilling`` and ``domain-modeling`` one
   at a time in isolated client homes with no sibling Skills, no Runner on PATH,
   and the candidate Git remote deleted before use.
3. End-to-end scripted client workflows:
   - ``/grill-with-docs`` alone driving multi-round frontier interviews, environment
     fact lookups, inline ``GLOSSARY.md`` updates (single-context, custom
     ``docs/agents/domain.md``, and ``GLOSSARY-MAP.md`` multi-context), 3-gate ADR
     filtering/numbering, tracked decision recording via a substitute ``gh`` CLI
     (keeping spec/build parents open), and nested-interview handoff stop.
   - ``/grill-me`` and ``/grilling`` alone preserving stateless execution and the
     strict human decision boundary (refusing self-answers and unconfirmed answers).
   - ``/domain-modeling`` alone across single-context, multi-context and ADR bars.
   - Drift -> failure naming stale consumer resource -> ``--write`` regeneration ->
     restored standalone workflow.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import importlib.util  # noqa: E402
import interview_client_harness as client_mod  # noqa: E402
import standalone_installer_harness as harness_mod  # noqa: E402


def _load_sync_module():
    path = REPO_ROOT / "scripts" / "sync-shared-skill-resources.py"
    spec = importlib.util.spec_from_file_location("sync_shared_skill_resources", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


sync_mod = _load_sync_module()
INCLUDE_STAGED = os.environ.get("STANDALONE_INSTALLER_INCLUDE_STAGED") == "1"


def _default_scratch_base() -> Path:
    explicit = os.environ.get("STANDALONE_INSTALLER_SCRATCH")
    if explicit:
        return Path(explicit).expanduser().resolve()
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        return Path(xdg_cache).expanduser().resolve() / "git-loopy-interview-tests"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "git-loopy-interview-tests"
    return Path.home() / ".cache" / "git-loopy-interview-tests"


def _make_restricted_bin(dest: Path) -> str:
    dest.mkdir(parents=True, exist_ok=True)
    for tool in ("python3", "git", "bash", "sh"):
        resolved = shutil.which(tool)
        if resolved:
            link = dest / tool
            if not link.exists():
                link.symlink_to(resolved)
    assert shutil.which("git-loopy", path=str(dest)) is None
    return str(dest)


def _make_fake_tracker(bin_dir: Path, log_file: Path, *, fail_auth: bool = False) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    gh_path = bin_dir / "gh"
    gh_path.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        f"log_path = pathlib.Path({str(log_file)!r})\n"
        "args = sys.argv[1:]\n"
        "with log_path.open('a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(args) + '\\n')\n"
        f"if {fail_auth!r}:\n"
        "    sys.stderr.write('gh: authentication required (substitute tracker)\\n')\n"
        "    raise SystemExit(4)\n"
        "if args[:2] == ['issue', 'view']:\n"
        "    print(json.dumps({'number': int(args[2]), 'title': 'Decision ticket', 'body': 'Settle order allocation.', 'comments': []}))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] in (['issue', 'comment'], ['issue', 'close']):\n"
        "    print('ok')\n"
        "    raise SystemExit(0)\n"
        "sys.stderr.write(f'unexpected gh call: {args!r}\\n')\n"
        "raise SystemExit(99)\n",
        encoding="utf-8",
    )
    gh_path.chmod(0o755)
    return gh_path


class InterviewSkillsStandaloneSuite(unittest.TestCase):
    scratch: Path
    harness: harness_mod.StandaloneInstallerHarness
    candidate_remote: harness_mod.CandidateGitRemote
    license_sha256: str
    exercised_modes: dict[str, set[str]]

    @classmethod
    def setUpClass(cls) -> None:
        harness_mod.StandaloneInstallerHarness.require_authoring_tools()
        base = _default_scratch_base()
        cls.scratch = harness_mod._allocate_disposable_dir(base, "interview-suite-")
        try:
            cls.harness = harness_mod.StandaloneInstallerHarness(cls.scratch / "harness")
            cls.candidate_remote = harness_mod.materialize_candidate_git_remote(
                REPO_ROOT,
                cls.scratch / "candidate.git",
                include_staged=INCLUDE_STAGED,
            )
            provenance = json.loads(
                (REPO_ROOT / "docs/skills/import-provenance.json").read_text(encoding="utf-8")
            )
            cls.license_sha256 = provenance["layout"]["license_sha256"]
            cls.exercised_modes = {}
        except Exception:
            shutil.rmtree(cls.scratch, ignore_errors=True)
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.scratch, ignore_errors=True)

    def _record_mode(self, skill_name: str, *modes: str) -> None:
        self.exercised_modes.setdefault(skill_name, set()).update(modes)
        harness_mod.record_coverage_ledger(
            suite="test-interview-skills",
            skill_name=skill_name,
            modes=modes,
        )

    def _case_dir(self, prefix: str) -> Path:
        path = harness_mod._allocate_disposable_dir(self.scratch, f"{prefix}-")
        self.addCleanup(shutil.rmtree, path, True)
        return path

    def _install_single_skill_ephemeral(
        self, workspace: Path, skill_name: str, *, source_repo: Path = REPO_ROOT
    ) -> tuple[harness_mod.InstalledSkillResult, Path]:
        ephemeral = harness_mod.materialize_candidate_git_remote(
            source_repo,
            workspace / f"ephemeral-{skill_name}.git",
            include_staged=(INCLUDE_STAGED if source_repo == REPO_ROOT else False),
        )
        installed = self.harness.install(
            ephemeral.url,
            client_root=workspace / f"client-{skill_name}",
            skills=(skill_name,),
            scope="global",
            agent="github-copilot",
            via_npx=True,
        )
        # Remove the Git remote before exercising the installed Skill so no source repo exists at use time.
        shutil.rmtree(ephemeral.repo_path)
        self.assertFalse(ephemeral.repo_path.exists())

        skill_dir = harness_mod.verify_isolated_skill_package(
            installed,
            skill_name,
            expected_license_sha256=self.license_sha256,
        )
        visible = self.harness.copilot_visible_skills(
            home=installed.client_home,
            cwd=installed.project_dir,
        )
        self.assertEqual(
            [entry["name"] for entry in visible],
            [skill_name],
            f"private resources under {skill_name} must not register extra Skills: {visible}",
        )
        return installed, skill_dir

    def test_01_committed_shared_resources_are_in_sync_and_idempotent(self) -> None:
        sync_mod.sync_shared_resources(REPO_ROOT, write=False)
        manifest = sync_mod.export_manifest(REPO_ROOT)
        self.assertEqual(manifest["public_skill_count"], 49)
        rule_ids = {entry["rule_id"] for entry in manifest["rules"]}
        self.assertTrue(
            {
                "dual-mit-license-notices",
                "grilling-procedure",
                "domain-modeling-procedure",
                "domain-modeling-glossary-format",
                "domain-modeling-adr-format",
            }.issubset(rule_ids)
        )

    def test_02_grill_with_docs_installed_alone_drives_interview_glossary_adr_and_boundaries(self) -> None:
        case = self._case_dir("grill-with-docs-alone")
        installed, skill_dir = self._install_single_skill_ephemeral(case, "grill-with-docs")
        restricted_path = _make_restricted_bin(case / "restricted-bin")

        # Confirm neither /grilling nor /domain-modeling is installed anywhere in client home or project.
        for absent in ("grilling", "domain-modeling", "grill-me"):
            self.assertFalse((installed.installed_root / absent).exists())

        # Sub-case A: Single-context repo with existing ADR 0002 -> unconfirmed answer refuses to write ADR;
        # confirmed answer updates GLOSSARY.md inline, skips 2-of-3 non-qualifying ADR, writes 0003 ADR,
        # and records resolution on a decision ticket while keeping a spec parent open.
        project_a = case / "project-single"
        (project_a / "src").mkdir(parents=True)
        (project_a / "src" / "orders.py").write_text("MAX_RETRIES = 3\n", encoding="utf-8")
        (project_a / "docs" / "adr").mkdir(parents=True)
        (project_a / "docs" / "adr" / "0002-postgres-ledger.md").write_text(
            "# Postgres Ledger\n\nStore order balances in Postgres.\n",
            encoding="utf-8",
        )

        questions = (
            client_mod.FrontierQuestion(
                qid="q1",
                title="Reservation unit",
                body="Should stock be held per Backorder line or whole Shipment?",
                recommendation="Hold stock per Allocation line.",
                fact_lookup=lambda root: (root / "src" / "orders.py").read_text(encoding="utf-8").strip(),
            ),
            client_mod.FrontierQuestion(
                qid="q2",
                title="Expiry transport",
                body="Given per-line Allocation, publish expiry via domain events or polling?",
                recommendation="Publish AllocationExpired events to Billing.",
                depends_on=("q1",),
            ),
        )
        terms = {
            "q1": (
                client_mod.TermCandidate(
                    context=None,
                    term="Allocation",
                    definition="A time-bounded hold of inventory against one order line.",
                    avoid=(" reservation_hold", "stock lock") if False else ("reservation hold", "stock lock"),
                ),
            ),
        }
        adrs = (
            client_mod.AdrProposal(
                context=None,
                slug="retry-constant",
                title="Keep retry count at 3",
                summary="Easy constant tweak.",
                hard_to_reverse=False,
                surprising_without_context=False,
                real_tradeoff=True,
            ),
            client_mod.AdrProposal(
                context=None,
                slug="event-driven-allocation-expiry",
                title="Publish allocation expiry via domain events",
                summary="Ordering and Billing decouple expiry handling over durable domain events instead of synchronous polling.",
                hard_to_reverse=True,
                surprising_without_context=True,
                real_tradeoff=True,
            ),
        )

        # 1) Missing round-2 human answer: stops waiting for human rather than self-answering.
        partial_project = case / "project-partial"
        shutil.copytree(project_a, partial_project)
        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path
            halted = client_mod.run_interview_workflow(
                skill_dir=skill_dir,
                skill_name="grill-with-docs",
                project_dir=partial_project,
                questions=questions,
                scripted_round_answers=({"q1": "yes"},),
                human_confirms=True,
                mode="direct-interview-and-docs",
                terms_on_answer=terms,
                adr_proposals=adrs,
            )
            self.assertFalse(halted.confirmed)
            self.assertFalse(halted.acted)
            self.assertEqual(halted.refusal_reason, "awaiting-human-round-answers")
            self.assertEqual(len(halted.rounds_rendered), 2)
            # Round 1 only asked q1 (q2 depended on q1!).
            self.assertIn("Reservation unit", halted.rounds_rendered[0])
            self.assertNotIn("Expiry transport", halted.rounds_rendered[0])
            self.assertIn("MAX_RETRIES = 3", halted.facts_looked_up["q1"])
            self.assertFalse((partial_project / "docs" / "adr" / "0003-event-driven-allocation-expiry.md").exists())

            # 2) Both rounds answered, but human refuses confirmation -> refuses to act / record ADR or tracker!
            unconfirmed_project = case / "project-unconfirmed"
            shutil.copytree(project_a, unconfirmed_project)
            tracker_log = case / "unconfirmed-tracker.jsonl"
            fake_gh = _make_fake_tracker(case / "fake-gh-bin", tracker_log)
            unconfirmed = client_mod.run_interview_workflow(
                skill_dir=skill_dir,
                skill_name="grill-with-docs",
                project_dir=unconfirmed_project,
                questions=questions,
                scripted_round_answers=({"q1": "yes"}, {"q2": "yes"}),
                human_confirms=False,
                mode="direct-interview-and-docs",
                terms_on_answer=terms,
                adr_proposals=adrs,
                tracked_issue_number=77,
                tracked_issue_kind="decision",
                approve_close=True,
                tracker_bin=fake_gh,
            )
            self.assertFalse(unconfirmed.confirmed)
            self.assertFalse(unconfirmed.acted)
            self.assertEqual(unconfirmed.refusal_reason, "unconfirmed-shared-understanding")
            self.assertFalse((unconfirmed_project / "docs" / "adr" / "0003-event-driven-allocation-expiry.md").exists())
            self.assertFalse(tracker_log.exists())

            # 3) Human answers + confirms on a tracked decision ticket -> writes GLOSSARY.md, writes 0003 ADR,
            # skips non-qualifying ADR, comments and closes decision ticket (with approval).
            decision_log = case / "decision-tracker.jsonl"
            decision_gh = _make_fake_tracker(case / "decision-gh-bin", decision_log)
            confirmed = client_mod.run_interview_workflow(
                skill_dir=skill_dir,
                skill_name="grill-with-docs",
                project_dir=project_a,
                questions=questions,
                scripted_round_answers=({"q1": "yes"}, {"q2": "yes"}),
                human_confirms=True,
                mode="direct-interview-and-docs",
                terms_on_answer=terms,
                adr_proposals=adrs,
                tracked_issue_number=88,
                tracked_issue_kind="decision",
                approve_close=True,
                tracker_bin=decision_gh,
            )
            self.assertTrue(confirmed.confirmed)
            self.assertTrue(confirmed.acted)
            self.assertEqual(confirmed.glossary_paths, ["GLOSSARY.md"])
            self.assertEqual(confirmed.adr_paths, ["docs/adr/0003-event-driven-allocation-expiry.md"])
            self.assertEqual(
                confirmed.skipped_adrs,
                [("retry-constant", ("hard_to_reverse", "surprising_without_context"))],
            )
            glossary_text = (project_a / "GLOSSARY.md").read_text(encoding="utf-8")
            self.assertIn("**Allocation**:", glossary_text)
            self.assertIn("_Avoid_: reservation hold, stock lock", glossary_text)
            adr_text = (project_a / "docs" / "adr" / "0003-event-driven-allocation-expiry.md").read_text(encoding="utf-8")
            self.assertIn("# Publish allocation expiry via domain events", adr_text)
            logged_calls = [json.loads(line) for line in decision_log.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([c[:2] for c in logged_calls], [["issue", "view"], ["issue", "comment"], ["issue", "close"]])

            # 4) Spec parent ticket stays OPEN even if approve_close=True; nested-interview mode stops at handoff without tracker writes.
            spec_log = case / "spec-tracker.jsonl"
            spec_gh = _make_fake_tracker(case / "spec-gh-bin", spec_log)
            project_spec = case / "project-spec"
            shutil.copytree(project_a, project_spec)
            spec_outcome = client_mod.run_interview_workflow(
                skill_dir=skill_dir,
                skill_name="grill-with-docs",
                project_dir=project_spec,
                questions=questions[:1],
                scripted_round_answers=({"q1": "yes"},),
                human_confirms=True,
                mode="direct-interview-and-docs",
                tracked_issue_number=99,
                tracked_issue_kind="spec",
                approve_close=True,
                tracker_bin=spec_gh,
            )
            self.assertTrue(spec_outcome.acted)
            spec_calls = [json.loads(line) for line in spec_log.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([c[:2] for c in spec_calls], [["issue", "view"], ["issue", "comment"]])

            nested_log = case / "nested-tracker.jsonl"
            nested_gh = _make_fake_tracker(case / "nested-gh-bin", nested_log)
            nested_outcome = client_mod.run_interview_workflow(
                skill_dir=skill_dir,
                skill_name="grill-with-docs",
                project_dir=project_spec,
                questions=questions[:1],
                scripted_round_answers=({"q1": "yes"},),
                human_confirms=True,
                mode="nested-interview",
                tracked_issue_number=99,
                tracker_bin=nested_gh,
            )
            self.assertIsNotNone(nested_outcome.nested_handoff_payload)
            self.assertFalse(nested_log.exists(), "nested interview must return evidence to caller without tracker writes")
            self._record_mode("grill-with-docs", "nested-interview")

            # 5) Genuine missing external prerequisite (auth failure on tracker) is reported clearly without installing sibling Skills.
            unauth_log = case / "unauth.jsonl"
            unauth_gh = _make_fake_tracker(case / "unauth-gh-bin", unauth_log, fail_auth=True)
            with self.assertRaisesRegex(client_mod.InterviewClientError, "missing-prerequisite:tracker-access"):
                client_mod.run_interview_workflow(
                    skill_dir=skill_dir,
                    skill_name="grill-with-docs",
                    project_dir=project_spec,
                    questions=questions[:1],
                    scripted_round_answers=({"q1": "yes"},),
                    human_confirms=True,
                    mode="direct-interview-and-docs",
                    tracked_issue_number=105,
                    tracker_bin=unauth_gh,
                )
            # 6) Multi-context repo under /grill-with-docs alone: resolves GLOSSARY-MAP.md context and context-local docs/adr/.
            multi_gwd = case / "project-multi-gwd"
            (multi_gwd / "src" / "ordering").mkdir(parents=True)
            (multi_gwd / "src" / "orders.py").write_text("MAX_RETRIES = 3\n", encoding="utf-8")
            (multi_gwd / "GLOSSARY-MAP.md").write_text(
                "# Glossary Map\n\n## Contexts\n\n- [Ordering](./src/ordering/GLOSSARY.md): order intake\n",
                encoding="utf-8",
            )
            multi_gwd_out = client_mod.run_interview_workflow(
                skill_dir=skill_dir,
                skill_name="grill-with-docs",
                project_dir=multi_gwd,
                questions=questions[:1],
                scripted_round_answers=({"q1": "yes"},),
                human_confirms=True,
                mode="direct-interview-and-docs",
                terms_on_answer={
                    "q1": (
                        client_mod.TermCandidate(
                            context="Ordering",
                            term="Allocation",
                            definition="Inventory hold on an Ordering line.",
                        ),
                    )
                },
                adr_proposals=(
                    client_mod.AdrProposal(
                        context="Ordering",
                        slug="per-line-allocation",
                        title="Allocate stock per line",
                        summary="Allows partial shipment without cancelling whole orders.",
                        hard_to_reverse=True,
                        surprising_without_context=True,
                        real_tradeoff=True,
                    ),
                ),
            )
            self.assertEqual(multi_gwd_out.glossary_paths, ["src/ordering/GLOSSARY.md"])
            self.assertEqual(multi_gwd_out.adr_paths, ["src/ordering/docs/adr/0001-per-line-allocation.md"])
            self.assertEqual(installed.installed_names, ("grill-with-docs",))
            self._record_mode("grill-with-docs", "direct-interview-and-docs")
        finally:
            os.environ["PATH"] = old_path

    def test_03_grill_me_grilling_and_domain_modeling_each_work_when_installed_alone(self) -> None:
        case = self._case_dir("individual-sources-and-grill-me")
        grill_me_install, grill_me_dir = self._install_single_skill_ephemeral(case, "grill-me")
        _, grilling_dir = self._install_single_skill_ephemeral(case, "grilling")
        _, dm_dir = self._install_single_skill_ephemeral(case, "domain-modeling")

        restricted_path = _make_restricted_bin(case / "restricted-bin")
        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # A. /grill-me alone: stateless interview, refuses unconfirmed answers, writes no files even when confirmed.
            stateless_dir = case / "stateless-work"
            stateless_dir.mkdir()
            q = (
                client_mod.FrontierQuestion(
                    qid="q1",
                    title="Launch scope",
                    body="Ship CLI first or web dashboard first?",
                    recommendation="Ship CLI first.",
                ),
            )
            refused = client_mod.run_interview_workflow(
                skill_dir=grill_me_dir,
                skill_name="grill-me",
                project_dir=stateless_dir,
                questions=q,
                scripted_round_answers=({"q1": "yes"},),
                human_confirms=False,
            )
            self.assertFalse(refused.acted)
            self.assertEqual(refused.refusal_reason, "unconfirmed-shared-understanding")

            accepted = client_mod.run_interview_workflow(
                skill_dir=grill_me_dir,
                skill_name="grill-me",
                project_dir=stateless_dir,
                questions=q,
                scripted_round_answers=({"q1": "Ship web dashboard first."},),
                human_confirms=True,
            )
            self.assertTrue(accepted.confirmed)
            self.assertTrue(accepted.acted)
            self.assertEqual(accepted.settled_answers["q1"], "Ship web dashboard first.")
            self.assertEqual(list(stateless_dir.iterdir()), [], "/grill-me must remain stateless")
            self.assertEqual(grill_me_install.installed_names, ("grill-me",))
            self._record_mode("grill-me", "interview")

            # B. /grilling alone: source Skill remains directly selectable and usable on its own.
            grilling_out = client_mod.run_interview_workflow(
                skill_dir=grilling_dir,
                skill_name="grilling",
                project_dir=stateless_dir,
                questions=q,
                scripted_round_answers=({"q1": "yes"},),
                human_confirms=True,
            )
            self.assertTrue(grilling_out.confirmed)
            self.assertEqual(grilling_out.settled_answers["q1"], "Ship CLI first.")
            self._record_mode("grilling", "interview")

            # C. /domain-modeling alone: supports multi-context GLOSSARY-MAP.md + custom docs/agents/domain.md + 3-gate ADR check.
            custom_single = case / "custom-single-repo"
            (custom_single / "docs" / "agents").mkdir(parents=True)
            (custom_single / "docs" / "agents" / "domain.md").write_text(
                "# Domain Docs\n\nGlossary path: `docs/domain/VOCAB.md`\nADR directory: `docs/decisions`\n",
                encoding="utf-8",
            )
            custom_out = client_mod.run_domain_modeling_session(
                skill_dir=dm_dir,
                project_dir=custom_single,
                terms=(
                    client_mod.TermCandidate(
                        context=None,
                        term="Shipment",
                        definition="A physical parcel handed to the carrier.",
                        avoid=("dispatch",),
                    ),
                ),
                adr_proposals=(
                    client_mod.AdrProposal(
                        context=None,
                        slug="carrier-webhook-idempotency",
                        title="Deduplicate carrier webhooks by event ID",
                        summary="Carrier retries arrive out of order; store processed event IDs durably.",
                        hard_to_reverse=True,
                        surprising_without_context=True,
                        real_tradeoff=True,
                    ),
                ),
            )
            self.assertEqual(custom_out.glossary_paths, ["docs/domain/VOCAB.md"])
            self.assertEqual(custom_out.adr_paths, ["docs/decisions/0001-carrier-webhook-idempotency.md"])
            self.assertFalse((custom_single / "GLOSSARY.md").exists())

            multi_repo = case / "multi-context-repo"
            (multi_repo / "src" / "ordering").mkdir(parents=True)
            (multi_repo / "src" / "billing").mkdir(parents=True)
            (multi_repo / "GLOSSARY-MAP.md").write_text(
                "# Glossary Map\n\n"
                "## Contexts\n\n"
                "- [Ordering](./src/ordering/GLOSSARY.md): receives customer orders\n"
                "- [Billing](./src/billing/GLOSSARY.md): issues invoices\n",
                encoding="utf-8",
            )
            dm_out = client_mod.run_domain_modeling_session(
                skill_dir=dm_dir,
                project_dir=multi_repo,
                terms=(
                    client_mod.TermCandidate(
                        context="Ordering",
                        term="Order",
                        definition="A confirmed customer purchase intent.",
                        avoid=("basket", "transaction"),
                    ),
                    client_mod.TermCandidate(
                        context="Billing",
                        term="Invoice",
                        definition="An immutable payment demand issued after fulfillment.",
                        avoid=("bill", "receipt"),
                    ),
                ),
                adr_proposals=(
                    client_mod.AdrProposal(
                        context="Billing",
                        slug="immutable-invoice-ledger",
                        title="Store invoices in an append-only ledger",
                        summary="Corrections issue credit notes rather than mutating issued invoices.",
                        hard_to_reverse=True,
                        surprising_without_context=True,
                        real_tradeoff=True,
                    ),
                ),
            )
            self.assertEqual(
                dm_out.glossary_paths,
                ["src/ordering/GLOSSARY.md", "src/billing/GLOSSARY.md"],
            )
            self.assertEqual(
                dm_out.adr_paths,
                ["src/billing/docs/adr/0001-immutable-invoice-ledger.md"],
            )
            self.assertIn("**Order**:", (multi_repo / "src/ordering/GLOSSARY.md").read_text(encoding="utf-8"))
            self.assertIn("**Invoice**:", (multi_repo / "src/billing/GLOSSARY.md").read_text(encoding="utf-8"))
            self._record_mode("domain-modeling", "single-context", "multi-context", "adr-recording")
        finally:
            os.environ["PATH"] = old_path

    def test_04_source_edit_without_regeneration_fails_naming_stale_consumer_and_regeneration_restores_workflow(self) -> None:
        expected_1071 = {
            spec.name: set(spec.supported_modes)
            for spec in harness_mod.PUBLIC_SKILL_SPECS
            if spec.isolation_group == "1071"
        }
        self.assertEqual(len(expected_1071), 4)
        self.assertEqual(set(self.exercised_modes.keys()), set(expected_1071.keys()))
        for name, modes in expected_1071.items():
            self.assertEqual(
                self.exercised_modes[name],
                modes,
                f"Skill {name} mode coverage mismatch",
            )

        case = self._case_dir("drift-and-regen")
        candidate_copy = case / "candidate"
        candidate_copy.mkdir()

        # Build a minimal disposable repo copy with LICENSE + interview/domain skills + all public skill dirs for LICENSE rule.
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
        }
        subprocess.run(["git", "init", "-q", "-b", "main", str(candidate_copy)], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(candidate_copy), "config", "user.name", "Test"], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(candidate_copy), "config", "user.email", "test@example.invalid"], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(candidate_copy), "config", "commit.gpgsign", "false"], env=clean_env, check=True)

        sync_mod.copy_minimal_shared_resource_candidate(REPO_ROOT, candidate_copy)

        # Initial check passes cleanly.
        sync_mod.sync_shared_resources(candidate_copy, write=False)

        # 1. Edit authoritative `skills/grilling/SKILL.md` without regenerating consumers -> fails naming stale consumers!
        grilling_src = candidate_copy / "skills/grilling/SKILL.md"
        updated_clause = "\nKeep every frontier question independent within its round.\n"
        grilling_src.write_text(
            grilling_src.read_text(encoding="utf-8") + updated_clause,
            encoding="utf-8",
        )
        with self.assertRaises(sync_mod.SharedResourceDriftError) as drift_ctx:
            sync_mod.sync_shared_resources(candidate_copy, write=False)
        err_msg = str(drift_ctx.exception)
        self.assertIn("skills/grill-me/references/grilling.md", err_msg)
        self.assertIn("skills/grill-with-docs/references/grilling.md", err_msg)

        # 2. Delete a LICENSE notice in one consumer -> also named in drift check!
        (candidate_copy / "skills/grill-with-docs/LICENSE").unlink()
        with self.assertRaises(sync_mod.SharedResourceDriftError) as drift_ctx2:
            sync_mod.sync_shared_resources(candidate_copy, write=False)
        self.assertIn("skills/grill-with-docs/LICENSE", str(drift_ctx2.exception))

        # 3. Regenerate (`write=True`) -> updates exact drifted targets, second run is a deterministic no-op!
        grilling_targets = next(
            r.targets for r in sync_mod.SHARED_RESOURCE_RULES if r.rule_id == "grilling-procedure"
        )
        modified = sync_mod.sync_shared_resources(candidate_copy, write=True)
        self.assertEqual(
            modified,
            sorted({"skills/grill-with-docs/LICENSE", *grilling_targets}),
        )
        self.assertEqual(sync_mod.sync_shared_resources(candidate_copy, write=True), [])
        sync_mod.sync_shared_resources(candidate_copy, write=False)

        # 4. Commit regenerated tree, install ONLY `grill-with-docs` via real `skills` CLI, and prove updated clause arrived and runs!
        subprocess.run(["git", "-C", str(candidate_copy), "add", "-A"], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(candidate_copy), "commit", "-q", "-m", "regenerated"], env=clean_env, check=True)

        _, regen_skill_dir = self._install_single_skill_ephemeral(
            case / "regen-install", "grill-with-docs", source_repo=candidate_copy
        )
        self.assertIn(
            updated_clause.strip(),
            (regen_skill_dir / "references/grilling.md").read_text(encoding="utf-8"),
        )
        restricted_path = _make_restricted_bin(case / "regen-bin")
        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path
            regen_project = case / "regen-project"
            regen_project.mkdir()
            outcome = client_mod.run_interview_workflow(
                skill_dir=regen_skill_dir,
                skill_name="grill-with-docs",
                project_dir=regen_project,
                questions=(
                    client_mod.FrontierQuestion(
                        qid="q1",
                        title=" terminology",
                        body="Settle Ledger term?",
                        recommendation="Yes, use Ledger.",
                    ),
                ),
                scripted_round_answers=({"q1": "yes"},),
                human_confirms=True,
                terms_on_answer={
                    "q1": (
                        client_mod.TermCandidate(
                            context=None,
                            term="Ledger",
                            definition="Append-only record of balanced postings.",
                        ),
                    )
                },
            )
            self.assertTrue(outcome.confirmed)
            self.assertEqual(outcome.glossary_paths, ["GLOSSARY.md"])
        finally:
            os.environ["PATH"] = old_path


def main(argv: list[str] | None = None) -> int:
    program = unittest.main(module=__name__, argv=[sys.argv[0], *(argv or sys.argv[1:])], exit=False, verbosity=2)
    return 0 if program.result.wasSuccessful() and not program.result.skipped else 1


if __name__ == "__main__":
    raise SystemExit(main())
