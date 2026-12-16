#!/usr/bin/env python3
"""Offline command examples for standalone routing; reviewer examples belong here too."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


inventory = module("routing_inventory_examples", ROOT / "scripts/test-model-scorecard.py")
decisions = module("routing_decision_examples", ROOT / "scripts/test-set-task-models.py")


class ReviewerSetupCommand(unittest.TestCase):
    """Run the installed command in a terminal; replace only external HTTPS."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix=".reviewer-example-", dir=ROOT)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.install = self.root / "installed/model-routing"
        shutil.copytree(ROOT / "skills/model-routing", self.install)
        self.installed_bytes = {str(p.relative_to(self.install)): p.read_bytes()
                                for p in self.install.rglob("*") if p.is_file()}
        self.home = self.root / "config"
        self.home.mkdir(mode=0o700)
        self.settings = self.home / "git-loopy/model-fit/.env"
        self.calls = self.root / "transport.jsonl"
        self.response = self.root / "response.json"
        self.response.write_text(json.dumps({
            "status": 200,
            "body": {"model": "Microsoft-Decision-1.1",
                     "answers": {"team": {"choice": "billing",
                                          "probabilities": {"billing": 0.9, "shipping": 0.1}}}},
        }))
        self.env = {
            **os.environ, "XDG_CONFIG_HOME": str(self.home),
            "GIT_CEILING_DIRECTORIES": str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(self.root),
            "REVIEWER_EXAMPLE": str(self.root),
        }
        (self.root / "sitecustomize.py").write_text('''\
import http.client
import json
import os
from pathlib import Path

root = Path(os.environ["REVIEWER_EXAMPLE"])

class RecordedHTTPS:
    def __init__(self, host, timeout):
        self.host = host
    def request(self, method, path, body, headers):
        with (root / "transport.jsonl").open("a") as stream:
            stream.write(json.dumps({"host": self.host, "method": method,
                                     "path": path, "body": json.loads(body),
                                     "headers": headers}) + "\\n")
    def getresponse(self):
        response = json.loads((root / "response.json").read_text())
        settings = root / "config/git-loopy/model-fit/.env"
        if "concurrent_mode" in response:
            settings.chmod(response["concurrent_mode"])
        if "concurrent_text" in response:
            settings.write_text(response["concurrent_text"])
        if "error" in response:
            raise OSError("synthetic-offline-key: simulated transport failure")
        return type("Response", (), {
            "status": response["status"],
            "read": lambda self, limit: (
                response["raw"].encode() if "raw" in response else
                json.dumps(response["body"]).encode()
            ),
        })()
    def close(self):
        pass

http.client.HTTPSConnection = RecordedHTTPS
''')

    def tearDown(self):
        self.assertEqual({str(p.relative_to(self.install)): p.read_bytes()
                          for p in self.install.rglob("*") if p.is_file()},
                         self.installed_bytes)

    def command(self, operation, answers=None):
        args = [sys.executable, str(self.install / "scripts/reviewer.py"), operation]
        if answers is None:
            result = subprocess.run(args, cwd=self.root, env=self.env, capture_output=True,
                                    text=True, timeout=10)
            return result.returncode, result.stdout + result.stderr
        master, slave = pty.openpty()
        process = subprocess.Popen(args, cwd=self.root, env=self.env, stdin=slave,
                                   stdout=slave, stderr=slave)
        os.close(slave)
        output = b""
        deadline = time.monotonic() + 10
        try:
            for prompt, answer in answers:
                marker = prompt.encode()
                while marker not in output:
                    if time.monotonic() > deadline:
                        self.fail(f"Terminal did not reach {prompt!r}: {output!r}")
                    if select.select([master], [], [], 0.1)[0]:
                        try:
                            chunk = os.read(master, 65536)
                        except OSError:
                            chunk = b""
                        if not chunk:
                            self.fail(f"Terminal ended before {prompt!r}: {output!r}")
                        output += chunk
                os.write(master, answer if isinstance(answer, bytes) else (answer + "\n").encode())
            while process.poll() is None:
                if time.monotonic() > deadline:
                    self.fail(f"Terminal did not exit: {output!r}")
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        output += os.read(master, 65536)
                    except OSError:
                        break
            process.wait(timeout=2)
            while select.select([master], [], [], 0)[0]:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                output += chunk
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            os.close(master)
        return process.returncode, output.decode()

    def configure(self):
        self.settings.parent.mkdir(mode=0o700, parents=True)
        self.settings.touch(mode=0o600)
        self.settings.write_text(
            "# Existing local reviewer settings\nUNRELATED='preserve me'\n"
            "MODEL_FIT_ENDPOINT='https://old-fixture.services.ai.azure.com/'\n"
            "MODEL_FIT_DEPLOYMENT='old-fixture-deploy'\n"
            "MODEL_FIT_API_KEY='old-synthetic-key'\n"
        )
        return self.settings.read_bytes()

    def setup_answers(self, *, endpoint="https://fixture.services.ai.azure.com/",
                      deployment="fixture-deploy", key="synthetic-offline-key", consent="yes"):
        return [("Resource endpoint:", endpoint), ("Deployment name:", deployment),
                ("API key:", key), ("[y/N]", consent)]

    def test_setup_installed_alone_saves_only_after_confirmed_sample_and_status_costs_nothing(self):
        code, output = self.command("status")
        self.assertNotEqual(code, 0)
        self.assertIn("setup", output)
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.settings.exists())
        code, output = self.command("setup", [
            ("Resource endpoint:", "https://fixture.services.ai.azure.com/"),
            ("Deployment name:", "fixture-deploy"),
            ("API key:", "synthetic-offline-key"),
            ("[y/N]", "yes"),
        ])
        self.assertEqual(code, 0, output)
        self.assertIn("billable", output)
        self.assertNotIn("synthetic-offline-key", output)
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.settings.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual([p.name for p in self.settings.parent.iterdir()], [".env"])
        requests = self.calls.read_text()
        sent = json.loads(requests)
        self.assertEqual((sent["host"], sent["path"]),
                         ("fixture.services.ai.azure.com", "/providers/microsoft/v1/systemone"))
        self.assertEqual(sent["body"], {
            "model": "fixture-deploy", "state": "The ticket is about a refund.",
            "questions": {"team": {
                "type": "choice", "instructions": "Which team handles this request?",
                "criteria": {"billing": "Payments and refunds.", "shipping": "Deliveries."},
            }},
        })
        self.assertEqual(sent["headers"]["api-key"], "synthetic-offline-key")
        saved = self.settings.read_bytes()
        code, output = self.command("status")
        self.assertEqual(code, 0, output)
        self.assertIn("local", output)
        self.assertNotIn("fixture", output)
        self.assertNotIn("synthetic-offline-key", output)
        self.assertEqual(self.settings.read_bytes(), saved)
        self.assertEqual(self.calls.read_text(), requests)

    def test_concurrent_permission_edit_during_sample_is_not_overwritten(self):
        previous = self.configure()
        response = json.loads(self.response.read_text())
        response["concurrent_mode"] = 0o400
        self.response.write_text(json.dumps(response))
        code, output = self.command("setup", self.setup_answers())
        self.assertNotEqual(code, 0, output)
        self.assertIn("changed", output)
        self.assertEqual(self.settings.read_bytes(), previous)
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o400)
        self.assertEqual([p.name for p in self.settings.parent.iterdir()], [".env"])

    def test_failed_sample_keeps_legacy_settings_and_hides_service_data(self):
        previous = self.configure()
        failures = [
            {"status": 401, "body": {"debug": "synthetic-offline-key"}},
            {"status": 302, "body": {"redirect": "https://example.com/synthetic-offline-key"}},
            {"status": 200, "body": {}, "raw": "synthetic-offline-key is not JSON"},
            {"status": 200, "body": {}, "error": True},
            {"status": 200, "body": {"model": "unexpected-model", "debug": "synthetic-offline-key"}},
            {"status": 200, "body": {"model": "Microsoft-Decision-1.1", "answers": {}}},
            {"status": 200, "body": {
                "model": "Microsoft-Decision-1.1",
                "answers": {"team": {"choice": "billing",
                                     "probabilities": {"billing": 0.9, "shipping": 0.9}}},
            }},
            {"status": 200, "body": {
                "model": "Microsoft-Decision-1.1",
                "answers": {"team": {"choice": "shipping",
                                     "probabilities": {"billing": 0.1, "shipping": 0.9}}},
            }},
        ]
        for response in failures:
            with self.subTest(response=response["status"], body=response["body"]):
                self.response.write_text(json.dumps(response))
                code, output = self.command("setup", self.setup_answers())
                self.assertNotEqual(code, 0, output)
                self.assertNotIn("synthetic-offline-key", output)
                self.assertNotIn("old-synthetic-key", output)
                self.assertEqual(self.settings.read_bytes(), previous)
                self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)
                self.assertEqual([p.name for p in self.settings.parent.iterdir()], [".env"])
        self.assertEqual(len(self.calls.read_text().splitlines()), len(failures))

    def test_rotation_retains_unrelated_settings_and_readiness_remains_local(self):
        self.configure()
        code, output = self.command("status")
        self.assertEqual(code, 0, output)
        self.assertFalse(self.calls.exists())
        code, output = self.command("setup", self.setup_answers())
        self.assertEqual(code, 0, output)
        self.assertNotIn("old-synthetic-key", output)
        self.assertNotIn("synthetic-offline-key", output)
        self.assertEqual(self.settings.read_text(),
                         "# Existing local reviewer settings\nUNRELATED='preserve me'\n"
                         "MODEL_FIT_ENDPOINT='https://fixture.services.ai.azure.com/'\n"
                         "MODEL_FIT_DEPLOYMENT='fixture-deploy'\n"
                         "MODEL_FIT_API_KEY='synthetic-offline-key'\n")
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)
        requests = self.calls.read_text()
        code, output = self.command("status")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.calls.read_text(), requests)

    def test_noninteractive_denied_consent_and_cancellation_never_spend_or_replace(self):
        previous = self.configure()
        code, output = self.command("setup")
        self.assertNotEqual(code, 0)
        self.assertIn("private interactive terminal", output)
        for consent in ("no", "", b"\x04"):
            code, output = self.command("setup", self.setup_answers(consent=consent))
            self.assertNotEqual(code, 0, output)
            self.assertNotIn("synthetic-offline-key", output)
            self.assertEqual(self.settings.read_bytes(), previous)
        self.assertFalse(self.calls.exists())
        self.assertEqual([p.name for p in self.settings.parent.iterdir()], [".env"])

    def test_invalid_terminal_values_and_local_settings_never_contact_reviewer(self):
        previous = self.configure()
        for values in (
            {"endpoint": "https://fixture.services.ai.azure.com.example.org/"},
            {"endpoint": "http://fixture.services.ai.azure.com/"},
            {"deployment": "bad/name"},
            {"key": ""},
        ):
            answers = self.setup_answers(**values)[:-1]
            code, output = self.command("setup", answers)
            self.assertNotEqual(code, 0, output)
            self.assertNotIn("synthetic-offline-key", output)
            self.assertEqual(self.settings.read_bytes(), previous)
        for content in (
            b"", previous.replace(b"https:", b"http:"),
            previous + b"MODEL_FIT_API_KEY=duplicate\n", b"\xff",
        ):
            self.settings.write_bytes(content)
            code, output = self.command("status")
            self.assertNotEqual(code, 0, output)
            self.assertNotIn("old-synthetic-key", output)
            self.assertNotIn("old-fixture", output)
            self.assertNotIn("Traceback", output)
            self.assertEqual(self.settings.read_bytes(), content)
        self.assertFalse(self.calls.exists())

    def test_concurrent_content_edit_is_preserved_and_successful_probe_is_not_published(self):
        self.configure()
        concurrent = "# Someone else completed rotation\nMODEL_FIT_API_KEY=other-synthetic-key\n"
        response = json.loads(self.response.read_text())
        response["concurrent_text"] = concurrent
        self.response.write_text(json.dumps(response))
        code, output = self.command("setup", self.setup_answers())
        self.assertNotEqual(code, 0, output)
        self.assertIn("changed", output)
        self.assertEqual(self.settings.read_text(), concurrent)
        self.assertEqual([p.name for p in self.settings.parent.iterdir()], [".env"])

    def test_unavailable_private_storage_is_reported_without_repair_or_request(self):
        previous = self.configure()
        for path, mode in ((self.settings, 0o644), (self.settings.parent, 0o755)):
            path.chmod(mode)
            for operation in ("status", "setup"):
                code, output = self.command(operation, [] if operation == "setup" else None)
                self.assertNotEqual(code, 0, output)
                self.assertIn("Restrict", output)
                self.assertEqual(path.stat().st_mode & 0o777, mode)
                self.assertEqual(self.settings.read_bytes(), previous)
            path.chmod(0o600 if path == self.settings else 0o700)
        other = self.home / "other.env"
        self.settings.rename(other)
        self.settings.symlink_to(other)
        for operation in ("status", "setup"):
            code, output = self.command(operation, [] if operation == "setup" else None)
            self.assertNotEqual(code, 0, output)
            self.assertIn("not symlinks", output)
            self.assertEqual(other.read_bytes(), previous)
        self.assertFalse(self.calls.exists())

    def test_configuration_home_in_git_is_rejected_before_credentials_or_spending(self):
        subprocess.run(["git", "init", "--quiet", str(self.home)], check=True)
        code, output = self.command("setup", [])
        self.assertNotEqual(code, 0, output)
        self.assertIn("outside source control", output)
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.settings.parent.exists())


class RoutingCommand(unittest.TestCase):
    def setUp(self):
        self.capture = inventory.InventoryCommand()
        self.capture.setUp()
        self.addCleanup(self.capture.doCleanups)
        self.root = self.capture.root
        self.install = self.root / "installed/model-routing"
        shutil.copytree(ROOT / "skills/model-routing", self.install)
        self.source = self.root / "source"
        self.catalog = self.root / "catalog"
        self.catalog.mkdir()
        self.contracts = {}
        for name in ("config.py", "cli.py", "session.py", "agent_profiles.py"):
            path = self.source / "git-loopy/python/git_loopy" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Recorded synthetic runtime contract, not executable policy.\n")
            self.contracts[str(path.relative_to(self.source))] = hashlib.sha256(path.read_bytes()).hexdigest()
        profiles = self.catalog / "skills/model-scorecard/profiles.json"
        profiles.parent.mkdir(parents=True)
        profiles.write_text('{"skills": {"fixture": "git-loopy:implementation"}}')
        self.managed = self.root / "settings.json"
        self.managed.write_text('{"unrelated": "preserve"}\n')
        names = sorted(decisions.guard.BUILTINS | {"new-shipped-agent"})
        records = []
        for harness, binary in (("copilot-cli", self.capture.cli), ("sdk", self.capture.pinned)):
            self.capture.responses[harness]["models"] = [
                inventory.InventoryCommand.model("fixture-model")]
            record = self.root / f"{harness}-builtins.json"
            record.write_text(json.dumps({
                "harness": harness, "cli_version": self.capture.responses[harness]["version"],
                "cli_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                "source": "Recorded synthetic shipped-agent picker", "names": names,
            }))
            records.extend(["--builtin-agents", str(record)])
        captured = self.capture.run_inventory("--require-builtin-agents", *records)
        self.assertEqual(captured.returncode, 0, captured.stderr)
        self.data = decisions.manifest()
        now = datetime.now(timezone.utc).isoformat()
        self.data.pop("inventory")
        for entry in self.data["sources"].values():
            entry["accessed_at"] = now
            entry["snapshot_date"] = None
        for entry in self.data["evidence"].values():
            entry["measurement"] = {
                "variant": "fixture-model", "effort": "high", "workload": "synthetic repair",
                "metric": "success", "value": 0.8, "unit": "fraction", "sample_count": 10,
                "confidence_interval": None, "harness": "synthetic-harness",
                "evaluator": "synthetic-evaluator", "estimated": False,
                "url": "https://example.com/recorded", "excerpt": "Synthetic recorded measurement.",
            }
        self.data["copilot"]["new-shipped-agent"] = "shared"
        self.data.update({
            "routing_version": 1,
            "observations": json.loads(self.capture.output.read_text())["observations"],
            "target_scope": "full", "review": {"status": "not-requested"},
            "runtime": {"observed_at": now, "source_files": dict(self.contracts),
                        "context_mode": "run-wide",
                        "notes": "Synthetic run-wide context and current role-access observations."},
            "actors": {},
            "constraints": {},
            "current": {},
            "findings": {
                "conflicts": "No conflicts in synthetic inputs.",
                "uncertainty": "Synthetic examples do not establish real model quality.",
                "review_disposition": "No reviewer requested.",
            },
        })
        for namespace in ("copilot", "git_loopy"):
            for role in self.data[namespace]:
                key = f"{namespace}:{role}"
                self.data["constraints"][key] = {
                    "allowed": [{"model": "fixture-model", "effort": "high", "context": "default"}],
                    "work": "Run commands" if role == "task" else
                            "Author tests" if role == "test" else "Synthetic role contract",
                    "access": "Recorded current tools and write access",
                    "escalation": "High is below the reserved synthetic escalation rung",
                    "context": "Recorded session request forwards the run-wide default tier",
                    "need_tokens": 1000, "context_usage": "Recorded synthetic peak prompt plus headroom",
                    "diversity": None, "diversity_notes": "No diversity restriction in this fixture contract",
                }
                self.data["current"][key] = {
                    "model": "old-model", "effort": "low", "context": "default",
                    "source": "Recorded effective fixture settings", "observed_at": now,
                }
        self.input = self.root / "research.json"
        # A separate, non-Git directory models the private config home. Keep feeds inherited.
        self.private = self.root / "private"
        self.private.mkdir(mode=0o700)
        self.run = self.private / "run"
        self.env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
                    "XDG_CONFIG_HOME": str(self.private),
                    "GIT_CEILING_DIRECTORIES": str(self.root)}
        self.before = self.snapshot()

    def snapshot(self):
        return {str(p): p.read_bytes() for base in (self.source, self.catalog)
                for p in base.rglob("*") if p.is_file()} | {str(self.managed): self.managed.read_bytes()}

    def research(self):
        self.input.write_text(json.dumps(self.data))
        return subprocess.run([
            sys.executable, str(self.install / "scripts/research.py"), "research-only",
            "--input", str(self.input), "--run-dir", str(self.run),
            "--source", str(self.source), "--skills-repo", str(self.catalog),
        ], cwd=self.root, env=self.env, capture_output=True, text=True, timeout=10)

    def recapture(self):
        records = [str(self.root / f"{harness}-builtins.json") for harness in ("copilot-cli", "sdk")]
        result = self.capture.run_inventory("--require-builtin-agents",
                                            "--builtin-agents", records[0], "--builtin-agents", records[1])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.data["observations"] = json.loads(self.capture.output.read_text())["observations"]

    def test_standalone_research_without_reviewer_records_new_builtin_and_changes_nothing(self):
        result = self.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads((self.run / "decision.json").read_text())
        self.assertEqual(saved["review"]["status"], "not-requested")
        self.assertEqual(saved["target_scope"], "full")
        self.assertEqual(saved["copilot"]["new-shipped-agent"], "shared")
        self.assertEqual(saved["status"], "research-complete")
        self.assertEqual(saved["catalog_bindings"], {"fixture": "shared"})
        report = (self.run / "findings.md").read_text()
        self.assertIn("copilot:new-shipped-agent", report)
        self.assertIn("old-model", report)
        self.assertIn("fixture-model", report)
        self.assertEqual(self.run.stat().st_mode & 0o777, 0o700)
        for path in self.run.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.snapshot(), self.before)

    def test_shared_profile_intersects_both_harnesses_and_reports_unsatisfied_constraint(self):
        self.capture.responses["sdk"]["models"][0]["supportedReasoningEfforts"] = ["none"]
        self.recapture()
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("no common choice", result.stderr)
        self.assertIn("copilot:general-purpose", result.stderr)
        self.assertIn("git_loopy:implementation", result.stderr)
        self.assertEqual(json.loads((self.run / "decision.json").read_text())["status"], "blocked")
        self.assertEqual(self.snapshot(), self.before)

    def test_selected_tier_must_fit_recorded_working_set(self):
        self.data["constraints"]["copilot:task"]["need_tokens"] = 210000
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("copilot:task", result.stderr)
        self.assertIn("prompt capacity", result.stderr)
        self.assertEqual(json.loads((self.run / "decision.json").read_text())["status"], "blocked")

    def test_reviewer_diversity_uses_actual_parent_not_a_historical_default(self):
        self.data["actors"]["parent"] = {
            "model": "actual-parent", "family": "Fixture vendor",
            "source": "Recorded actual calling session, not configured default",
            "observed_at": self.data["runtime"]["observed_at"],
        }
        self.data["model_families"] = {
            "fixture-model": {"family": "Fixture vendor", "source": "Recorded first-party identity"},
        }
        self.data["constraints"]["copilot:rubber-duck"]["diversity"] = {
            "against": "parent", "kind": "family",
        }
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("copilot:rubber-duck", result.stderr)
        self.assertIn("actual parent", result.stderr)
        self.assertEqual(json.loads((self.run / "decision.json").read_text())["status"], "blocked")

    def test_incomplete_evidence_saves_private_blocked_findings_not_an_eligible_decision(self):
        self.data["evidence"]["repair"]["lineage"] = "synthetic-terminal-experiment"
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("two distinct usable evaluation lineages", result.stderr)
        saved = json.loads((self.run / "decision.json").read_text())
        self.assertEqual(saved["status"], "blocked")
        self.assertIn("two distinct", (self.run / "findings.md").read_text())
        self.assertEqual(self.run.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.snapshot(), self.before)

    def test_measurement_harness_cannot_be_omitted_from_a_complete_decision(self):
        del self.data["evidence"]["repair"]["measurement"]["harness"]
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("repair.measurement.harness", result.stderr)
        self.assertEqual(json.loads((self.run / "decision.json").read_text())["status"], "blocked")

    def test_explicit_installed_builtin_evidence_not_a_historical_list_defines_scope(self):
        record = self.root / "copilot-cli-builtins.json"
        data = json.loads(record.read_text())
        data["names"].remove("research")
        record.write_text(json.dumps(data))
        del self.data["copilot"]["research"]
        del self.data["current"]["copilot:research"]
        del self.data["constraints"]["copilot:research"]
        self.recapture()
        result = self.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads((self.run / "decision.json").read_text())
        self.assertNotIn("research", saved["copilot"])

    def test_runtime_only_intent_survives_divergent_harness_capabilities_without_review(self):
        self.data["target_scope"] = "runtime-only"
        self.capture.responses["sdk"]["models"].append(inventory.InventoryCommand.model("sdk-only"))
        self.data["coverage_gaps"]["sdk-only"] = "No comparable recorded repair evaluation in this fixture."
        self.recapture()
        result = self.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads((self.run / "decision.json").read_text())
        self.assertEqual(saved["target_scope"], "runtime-only")
        self.assertEqual(saved["catalog_bindings"], {})
        self.assertEqual(saved["review"], {"status": "not-requested"})
        self.assertIn("sdk-only", (self.run / "findings.md").read_text())
        self.assertEqual(self.snapshot(), self.before)

    def test_effort_control_is_per_harness_not_the_union_of_candidate_capabilities(self):
        command = inventory.InventoryCommand.model("command-model")
        command.pop("supportedReasoningEfforts")
        self.capture.responses["copilot-cli"]["models"].append(command)
        self.capture.responses["sdk"]["models"].append(inventory.InventoryCommand.model("command-model"))
        self.recapture()
        self.data["evidence"]["command"] = {
            "model": "command-model", "source": "aa", "kind": "guidance", "lineage": None,
            "finding": "Synthetic instruction-fidelity guidance; no direct command benchmark.",
        }
        choice = {"model": "command-model", "effort": None, "context": "default"}
        self.data["profiles"]["commands"] = {
            **choice, "evidence": ["command"], "confidence": "low",
            "rationale": "Synthetic inference for command execution, not authoring tests.",
        }
        self.data["copilot"]["task"] = "commands"
        self.data["constraints"]["copilot:task"]["allowed"] = [choice]
        result = self.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads((self.run / "decision.json").read_text())
        self.assertIsNone(saved["profiles"]["commands"]["effort"])
        self.assertEqual(saved["git_loopy"]["test"], "shared")

    def test_missing_installed_builtin_evidence_stops_without_guessing_an_rpc(self):
        installed = self.data["observations"]["copilot-cli"]
        installed["builtin_agents"] = []
        installed["builtin_discovery"] = {"status": "unavailable", "source": "No shipped-agent interface"}
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("explicit installed built-in evidence", result.stderr)
        self.assertFalse(self.run.exists())
        self.assertEqual(self.snapshot(), self.before)

    def test_source_is_resolved_before_reading_research_and_existing_runs_are_not_overwritten(self):
        self.data["runtime"]["source_files"][next(iter(self.contracts))] = "changed"
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("runtime contract changed", result.stderr)
        self.assertFalse(self.run.exists())
        self.data["runtime"]["source_files"] = self.contracts
        self.run.mkdir(mode=0o700)
        sentinel = self.run / "decision.json"
        sentinel.write_text("Do not overwrite previous research")
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(sentinel.read_text(), "Do not overwrite previous research")
        self.assertEqual(self.snapshot(), self.before)

    def test_run_directory_cannot_be_inside_any_git_checkout(self):
        repository = self.root / "other-repository"
        subprocess.run(["git", "init", "--quiet", str(repository)], check=True)
        self.run = repository / "private-output"
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("outside source control", result.stderr)
        self.assertFalse(self.run.exists())

    def test_private_artifacts_cannot_be_inside_resolved_targets_even_without_git_metadata(self):
        self.run = self.source / "private-output"
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("outside managed checkouts", result.stderr)
        self.assertFalse(self.run.exists())

    def test_amended_policy_evidence_is_rechecked_not_only_the_minimum_runtime_files(self):
        policy = self.source / "docs/adr/current.md"
        policy.parent.mkdir(parents=True)
        policy.write_text("Recorded current review and escalation policy.\n")
        self.data["runtime"]["source_files"]["docs/adr/current.md"] = hashlib.sha256(policy.read_bytes()).hexdigest()
        policy.write_text("Policy changed after research.\n")
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("runtime contract changed: docs/adr/current.md", result.stderr)
        self.assertFalse(self.run.exists())

    def test_malformed_recorded_contracts_fail_with_a_recovery_message_not_a_traceback(self):
        self.data["runtime"]["source_files"] = []
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("runtime.source_files must be an object", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.run.exists())

    def test_full_scope_catalog_profiles_require_installed_cli_eligibility_but_runtime_only_does_not(self):
        self.capture.responses["sdk"]["models"].append(inventory.InventoryCommand.model("sdk-only"))
        self.recapture()
        self.data["evidence"]["sdk-only"] = {
            "model": "sdk-only", "source": "aa", "kind": "guidance", "lineage": None,
            "finding": "Synthetic planning inference; measured comparison remains in shared profiles.",
        }
        choice = {"model": "sdk-only", "effort": "high", "context": "default"}
        self.data["profiles"]["planner"] = {
            **choice, "evidence": ["sdk-only"], "confidence": "low",
            "rationale": "Synthetic SDK-only planning proposal.",
        }
        self.data["git_loopy"]["planning"] = "planner"
        self.data["constraints"]["git_loopy:planning"]["allowed"] = [choice]
        (self.catalog / "skills/model-scorecard/profiles.json").write_text(
            '{"skills": {"fixture": "git-loopy:planning"}}')
        for scope, status in (("full", 2), ("runtime-only", 0)):
            with self.subTest(scope=scope):
                self.data["target_scope"] = scope
                self.run = self.private / scope
                result = self.research()
                self.assertEqual(result.returncode, status, result.stderr)
                if scope == "full":
                    self.assertIn("catalog skill fixture", result.stderr)
                    self.assertIn("installed CLI", result.stderr)


if __name__ == "__main__":
    unittest.main()
