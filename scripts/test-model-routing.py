#!/usr/bin/env python3
"""Offline command examples for standalone routing; reviewer examples belong here too."""

import hashlib
import copy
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
decisions = module("routing_decision_examples", ROOT / "scripts/test-model-decisions.py")
roster = module("routing_roster_examples", ROOT / "scripts/test-model-roster.py")


class RefreshCommand(unittest.TestCase):
    def setUp(self):
        self.roster = roster.AuditCommand()
        self.card = inventory.BuildCommand()
        for fixture in (self.roster, self.card):
            fixture.setUp()
            self.addCleanup(fixture.doCleanups)
        r, card = self.roster, self.card
        self.run = r.root / "private/refresh"
        self.run.parent.mkdir(mode=0o700)
        self.install = r.root / "routing-alone"
        shutil.copytree(ROOT / "skills/model-routing", self.install)
        shutil.copytree(r.install / "scripts", card.repo / "skills/model-roster/scripts")
        subprocess.run(["git", "init", "-q", str(r.source)], check=True)
        shutil.copy2(card.loopy / "git-loopy/python/pyproject.toml", r.python)
        for name in ("cli", "session", "agent_profiles", "settings", "configcmd"):
            (r.python / f"git_loopy/{name}.py").touch()
        # Substitute the external readers, not the roster, scorer or projection.
        self.runtime = r.root / "runtime-python"
        self.sessions = {name: {"model": "beta-2", "effort": "high", "context": "default"}
                         for name in decisions.guard.TASK_TYPES}
        required = {"planning": ["to-tickets"], "review": ["code-review"]}
        self.profiles = {
            reader: {"reader": reader, "revision": revision, "origin": "pinned-commit",
                     "installation": {"skills": "drifted", "profiles": "matching"},
                     "roles": {key: {"access": "read-only" if key == "review" else "full",
                                     "required": required.get(key, []), "permitted": []}
                               for key in decisions.guard.TASK_TYPES}}
            for reader, revision in (("source", "a" * 40), ("installed", "b" * 40))
        }
        capture = r.capture
        builtins = r.root / "builtins.json"
        builtins.write_text(json.dumps({
            "harness": "copilot-cli", "cli_version": "1.2.3", "names": ["explore"],
            "cli_sha256": hashlib.sha256(capture.cli.read_bytes()).hexdigest(),
            "source": "Recorded shipped agents",
        }))
        for response in capture.responses.values():
            response["models"] = [capture.model(m["id"], supportedReasoningEfforts=m["efforts"])
                                  for m in card.models["models"]]
        capture.fixture.write_text(json.dumps(capture.responses))
        leaderboard = json.loads((card.recorded / "leaderboard.json").read_text())
        page = r.root / "leaderboard.html"
        page.write_text(inventory.Capture().page(leaderboard["models"]))
        self.browser = r.root / "browser.json"
        self.browser.write_text(json.dumps({**leaderboard["browser"], "page": page.as_uri()}))
        self.env = {**capture.env, "PATH": str(card.repo / "bin") + os.pathsep + capture.env["PATH"],
                    "HOME": str(self.run.parent), "GIT_CEILING_DIRECTORIES": str(r.root)}
        self.command = [
            sys.executable, self.install / "scripts/prepare_refresh.py", "--run-dir", self.run,
            "--source", r.source, "--skills-repo", card.repo, "--main-model", "alpha-1",
            "--copilot-home", card.repo / ".copilot", "--config-home", self.run.parent,
            "--runtime-python", self.runtime, "--builtin-agents", builtins, "--browser-evidence", self.browser,
            "--leaderboard-url", page.as_uri(), "--role-constraints", card.recorded / "role-constraints.json",
        ]

    def prepare(self, *args):
        defaults = {key: {"model": "beta-2", "effort": "high", "context": "default"}
                    for key in ("project", "global", "recipe")}
        runtime = {"sessions": self.sessions, "defaults": defaults}
        self.runtime.write_text(
            '#!/bin/sh\ncase "$*" in\n'
            f"  *profile_evidence.py*--installed*) echo '{json.dumps(self.profiles['installed'])}' ;;\n"
            f"  *profile_evidence.py*) echo '{json.dumps(self.profiles['source'])}' ;;\n"
            f"  *) echo '{json.dumps(runtime)}' ;;\nesac\n")
        self.runtime.chmod(0o755)

        def managed():
            return {p: p.read_bytes() for root in (self.roster.source, self.card.repo, self.install)
                    for p in root.rglob("*") if p.is_file()}
        before = managed()
        result = subprocess.run([*self.command, *args], cwd=self.roster.root, env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(managed(), before)
        return result

    def test_refresh_plans_feed_both_writers_without_relisting_or_changing_runtime(self):
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads((self.run / "profile-evidence.json").read_text()), self.profiles)
        self.assertIn("drifted", result.stdout)
        plan = json.loads((self.run / "roster-plan.json").read_text())
        self.assertIsNone(plan["config"])
        self.assertIn(str(self.roster.fixture), plan["changes"])
        card = self.run / "scorecard"
        proposed = json.loads((card / "skill-headers.json").read_text())["skills"]
        current = json.loads((self.run / "runtime-before.json").read_text())
        self.assertEqual(current["copilot"]["explore"]["model"], "alpha-1")
        for original, replay in (("sdk", "git-loopy"), ("copilot-cli", "copilot")):
            self.assertEqual(json.loads((self.run / f"{original}.json").read_text()),
                             json.loads((card / f"models-{replay}.json").read_text()))
        settings = self.card.repo / ".copilot/settings.json"
        recipe = self.roster.source / "git-loopy/config.toml"
        before = settings.read_bytes(), recipe.read_bytes()
        repaired = self.roster.repair("--reuse", str(self.run / "sdk.json"), "--apply")
        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        self.assertEqual(json.loads(repaired.stdout)["changes"], plan["changes"])
        published = subprocess.run([
            "bash", self.card.skill / "scripts/build.sh", "--git-loopy", self.roster.source,
            "--skills-repo", self.card.repo, "--main-model", "alpha-1",
            "--run-dir", card, "--output-dir", self.run / "published",
        ], cwd=self.roster.root, env={**self.env, "COPILOT_HOME": str(settings.parent)},
            capture_output=True, text=True, timeout=30)
        self.assertEqual(published.returncode, 0, published.stderr)
        actual = json.loads((self.card.skill / "references/skill-headers.json").read_text())
        self.assertEqual(actual["skills"], proposed)
        self.assertEqual((settings.read_bytes(), recipe.read_bytes()), before)
        self.assertEqual(self.roster.capture.capture_counts(), {"copilot-cli": 1, "sdk": 1})

    def test_refresh_pairs_vendors_when_the_only_qualifying_reviewer_omits_policy(self):
        capture = self.roster.capture
        for response in capture.responses.values():
            reviewer = next(m for m in response["models"] if m["id"] == "alpha-1")
            del reviewer["policy"]
        capture.fixture.write_text(json.dumps(capture.responses))
        self.command[self.command.index("--main-model") + 1] = "gamma-3"
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = (self.run / "scorecard/scorecard.md").read_text()
        for role in ("general-purpose", "implementation"):
            self.assertIn(f"| {role} | `beta-2` |", report)
        for role in ("code-review", "review"):
            self.assertIn(f"| {role} | `alpha-1` |", report)
        self.assertEqual(self.roster.capture.capture_counts(), {"copilot-cli": 1, "sdk": 1})

    def test_incomplete_runtime_reader_stops_before_roster_or_scorecard(self):
        self.sessions.clear()
        result = self.prepare()
        self.assertEqual(result.returncode, 2)
        self.assertIn("reader must resolve", result.stderr)
        self.assertFalse((self.run / "roster-plan.json").exists())
        self.assertFalse((self.run / "scorecard").exists())

    def test_refresh_without_measured_sdk_default_stops_at_preview(self):
        board = json.loads((self.card.recorded / "leaderboard.json").read_text())
        for row in board["models"]:
            row["intelligenceIndexIsEstimated"] = True
        (self.roster.root / "leaderboard.html").write_text(inventory.Capture().page(board["models"]))
        result = self.prepare()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("run-wide default", result.stderr)
        self.assertEqual(self.roster.capture.capture_counts(), {"copilot-cli": 1, "sdk": 1})

    def test_conflicting_role_access_stops_before_discovery(self):
        self.profiles["installed"]["roles"]["review"]["access"] = "full"
        result = self.prepare()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("review", result.stderr)
        self.assertFalse(self.roster.capture.calls.exists())
        self.assertFalse((self.run / "roster-plan.json").exists())

    def test_unavailable_blind_review_stops_before_discovery(self):
        result = self.prepare("--blind")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not configured", result.stderr)
        self.assertFalse(self.roster.capture.calls.exists())
        self.assertFalse(self.run.exists())

    def test_refresh_joins_available_sources_to_the_inventory_without_a_browser(self):
        self.command.remove("--browser-evidence")
        self.command.remove(self.browser)
        start = self.command.index("--leaderboard-url")
        self.command[start:start] = ["--leaderboard-url", (self.roster.root / "unavailable.html").as_uri()]
        swe = self.roster.root / "swebench.html"
        rows = [{"model_display": name, "agent": "mini-SWE-agent", "reasoning_effort": "high",
                 "checked": True, "date": "2026-12-01", "resolved": 73.2}
                for name in ("Alpha 1", "Alpha 1", "Not Licensed")]
        swe.write_text('<script type="application/json" id="leaderboard-data">' +
                       json.dumps([{"name": "Verified", "results": rows}]) + '</script>')
        guide = self.roster.root / "models.html"
        guide.write_text("<table><thead><tr><th>Model</th><th>Task area</th></tr></thead>"
                         "<tr><td>Alpha 1<sup>1</sup></td><td>Reasoning</td></tr>"
                         "<tr><td>Not Licensed</td><td>Writing</td></tr></table>")
        board = json.loads((self.card.recorded / "leaderboard.json").read_text())
        board["models"][2]["intelligenceIndex"] = "N/A"
        (self.roster.root / "leaderboard.html").write_text(inventory.Capture().page(board["models"]))
        result = self.prepare("--swebench-url", swe.as_uri(), "--guidance-url", guide.as_uri())
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((self.run / "scorecard/comparison.json").read_text())
        self.assertEqual(set(data["models"]), {"alpha-1", "beta-2", "gamma-3"})
        results = data["models"]["alpha-1"]["results"]
        self.assertEqual({r["source"] for r in results}, {"aa", "swebench", "github"})
        self.assertEqual(len(results), 3)
        self.assertEqual(next(r["task"] for r in results if r["source"] == "github"), "Reasoning")
        self.assertIn("gap", data["models"]["gamma-3"])
        self.assertTrue(any(s["status"] == "blocked" for s in data["sources"].values()))
        self.assertIn("git-loopy:implementation", data["roles"])
        self.assertNotIn("completed browser verification", (self.run / "scorecard/scorecard.md").read_text())
        self.assertEqual(self.roster.capture.capture_counts(), {"copilot-cli": 1, "sdk": 1})

    def test_a_conflicting_sample_only_excludes_its_variant_from_the_preview(self):
        browser = json.loads(self.browser.read_text())
        browser["rows"][2]["cells"][0] = "99"
        self.browser.write_text(json.dumps(browser))
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((self.run / "scorecard/comparison.json").read_text())
        self.assertEqual(data["models"]["gamma-3"]["results"], [])
        self.assertIn("conflict", data["models"]["gamma-3"]["gap"])
        self.assertIn("1 conflict", (self.run / "scorecard/scorecard.md").read_text())
        page = self.run / "scorecard/leaderboard.json"
        forged = json.loads(page.read_text())
        forged["verification"]["excluded_models"] = []
        page.write_text(json.dumps(forged))
        replay = subprocess.run(["bash", self.card.skill / "scripts/build.sh", "report-only",
                                 "--git-loopy", self.roster.source, "--main-model", "alpha-1",
                                 "--run-dir", page.parent], env=self.env, capture_output=True, text=True)
        self.assertEqual(replay.returncode, 2, replay.stderr)
        self.assertIn("recorded spot check differs", replay.stderr)

    def test_public_retry_reuses_both_authenticated_observations(self):
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        prior = self.run
        self.run = prior.parent / "retry"
        self.command[self.command.index("--run-dir") + 1] = self.run
        retry = self.prepare("--reuse", prior / "copilot-cli.json", "--reuse", prior / "sdk.json")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        for name in ("copilot-cli.json", "sdk.json"):
            self.assertEqual((self.run / name).read_bytes(), (prior / name).read_bytes())
        self.assertEqual(self.roster.capture.capture_counts(), {"copilot-cli": 1, "sdk": 1})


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
        self.body = json.loads(body)
        with (root / "transport.jsonl").open("a") as stream:
            stream.write(json.dumps({"host": self.host, "method": method,
                                     "path": path, "body": json.loads(body),
                                     "headers": headers}) + "\\n")
    def getresponse(self):
        response = json.loads((root / "response.json").read_text())
        if response.get("proposal_change"):
            proposal = Path(response["proposal_change"])
            proposal.write_bytes(proposal.read_bytes() + b"\\n")
        if response.get("review"):
            recordings = response["review"]
            recording = recordings[len((root / "transport.jsonl").read_text().splitlines()) - 1] \
                if isinstance(recordings, list) else {}
            answers = {}
            for name, question in self.body["questions"].items():
                options = question["criteria"]
                label = recording.get("relevance", "direct") if name != "fit" else \
                    recording.get("fit", next(iter(options)))
                if name == "fit" and "fit_result" in recording:
                    label = next(result["candidate"] for result in self.body["state"]["results"].values()
                                 if result["result"].startswith(recording["fit_result"]))
                answers[name] = {"choice": label, "probabilities": {
                    option: int(option == label) for option in options}}
            response["body"] = {"model": "Microsoft-Decision-1.1", "answers": answers}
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
                        "static_recipe": {
                            "observed_at": now, "source": "Recorded synthetic source-default contract",
                            "source_files": dict(self.contracts), "reserved_efforts": [],
                            "excluded_models": {role: [] for role in self.data["git_loopy"]},
                            "distinct_vendors": [],
                        },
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

    def research(self, *extra):
        self.input.write_text(json.dumps(self.data))
        return subprocess.run([
            sys.executable, str(self.install / "scripts/research.py"), "research-only",
            "--input", str(self.input), "--run-dir", str(self.run),
            "--source", str(self.source), "--skills-repo", str(self.catalog),
            *extra,
        ], cwd=self.root, env=self.env, capture_output=True, text=True, timeout=10)

    def test_requested_blind_review_checks_readiness_before_reading_research(self):
        self.data = {"not": "research"}
        result = self.research("--blind")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not configured", result.stderr)
        self.assertIn("setup", result.stderr)
        self.assertFalse(self.run.exists())
        self.assertEqual(self.snapshot(), self.before)

    def blind_fixture(self):
        fixture = ReviewerSetupCommand()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.configure()
        fixture.response.write_text(json.dumps({"status": 200, "review": True}))
        self.env.update({key: fixture.env[key] for key in
                         ("XDG_CONFIG_HOME", "PYTHONPATH", "REVIEWER_EXAMPLE")})
        self.env["GIT_CEILING_DIRECTORIES"] = os.pathsep.join((str(self.root), str(fixture.root)))
        self.data["profiles"]["shared"]["review_task"] = (
            "Run bounded repair tasks and report failures faithfully.")
        self.data["evidence"]["terminal"]["public_summary"] = (
            "Harness 1, high effort, repair workload: 8 of 10 completed; uncertainty unknown.")
        self.data["evidence"]["repair"]["public_summary"] = (
            "Harness 2, high effort, repair workload: 7 of 10 completed; uncertainty unknown.")
        return fixture

    def reconcile(self, entries):
        self.input.write_text(json.dumps({"profiles": entries}))
        return subprocess.run([
            sys.executable, str(self.install / "scripts/research.py"), "reconcile",
            "--input", str(self.input), "--run-dir", str(self.run),
        ], cwd=self.root, env=self.env, capture_output=True, text=True, timeout=10)

    def guard_run(self):
        return subprocess.run([
            sys.executable, str(self.install / "scripts/validate_manifest.py"),
            str(self.run / "decision.json"),
        ], cwd=self.root, env=self.env, capture_output=True, text=True, timeout=10)

    def test_missing_static_recipe_evidence_blocks_before_blind_review_spend(self):
        fixture = self.blind_fixture()
        self.data["runtime"].pop("static_recipe", None)
        result = self.research("--blind")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("Static recipe", result.stderr)
        self.assertFalse(fixture.calls.exists())
        self.assertFalse(self.run.exists())
        self.assertEqual(self.snapshot(), self.before)

    def test_static_recipe_restrictions_and_unbound_evidence_block_before_spend(self):
        fixture = self.blind_fixture()
        original = copy.deepcopy(self.data["runtime"]["static_recipe"])
        cases = {
            "reserved escalation": lambda row: row.update(reserved_efforts=["high"]),
            "excluded model": lambda row: row["excluded_models"].update(review=["fixture-model"]),
            "vendor separation": lambda row: row.update(distinct_vendors=[["review", "implementation"]]),
            "stale evidence": lambda row: row.update(observed_at="2020-01-01T00:00:00Z"),
            "unbound evidence": lambda row: row["source_files"].update(
                {"git-loopy/python/git_loopy/config.py": "0" * 64}),
            "missing citation": lambda row: row.update(source_files={}),
            "implicit restriction": lambda row: row.pop("reserved_efforts"),
            "omitted role": lambda row: row["excluded_models"].pop("review"),
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                self.data["runtime"]["static_recipe"] = copy.deepcopy(original)
                change(self.data["runtime"]["static_recipe"])
                result = self.research("--blind")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Static recipe", result.stderr)
                self.assertFalse(fixture.calls.exists())
                self.assertFalse(self.run.exists())
                self.assertEqual(self.snapshot(), self.before)

    def test_blind_single_profile_support_is_private_bound_and_requires_reconciliation(self):
        fixture = self.blind_fixture()
        self.data["target_scope"] = "runtime-only"
        result = self.research("--blind")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 billable request", result.stdout)
        self.assertFalse((self.run / "decision.json").exists())
        raw = (self.run / "proposal.json").read_bytes()
        proposal = json.loads(raw)
        review = json.loads((self.run / "decision-review.json").read_text())
        self.assertEqual(review["proposal_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(set(review["profiles"]), {"shared"})
        self.assertEqual(review["profiles"]["shared"]["disposition"], "supported")
        requests = fixture.calls.read_text().splitlines()
        self.assertEqual(len(requests), 1)
        body = json.loads(requests[0])["body"]
        self.assertEqual(set(body), {"model", "state", "questions"})
        self.assertEqual(body["state"]["task"], self.data["profiles"]["shared"]["review_task"])
        self.assertEqual({row["result"] for row in body["state"]["results"].values()}, {
            entry["public_summary"] for entry in self.data["evidence"].values()})
        self.assertEqual({row["candidate"] for row in body["state"]["results"].values()}, {"A"})
        for forbidden in ("fixture-model", "old-model", "https:", "rationale", str(self.source)):
            self.assertNotIn(forbidden, json.dumps(body))
        entries = {"shared": {
            "action": "retain", "evidence": ["terminal", "repair"],
            "reason": "Retain the original choice: two independent repair experiments support it; "
                      "single-candidate support is not a comparative win.",
        }}
        result = self.reconcile(entries)
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads((self.run / "decision.json").read_text())
        self.assertEqual(saved["review"]["status"], "complete")
        self.assertEqual(saved["review"]["profiles"]["shared"], entries["shared"])
        self.assertEqual(saved["target_scope"], proposal["target_scope"])
        self.assertEqual(saved["target_scope"], "runtime-only")
        self.assertEqual(saved["catalog_bindings"], {})
        self.assertEqual((self.run / "proposal.json").read_bytes(), raw)
        self.assertEqual(self.guard_run().returncode, 0)
        self.assertIn(entries["shared"]["reason"], (self.run / "findings.md").read_text())
        self.assertEqual(fixture.calls.read_text().splitlines(), requests)
        self.assertEqual(self.snapshot(), self.before)
        for path in self.run.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_blind_run_default_is_independent_and_requires_the_winning_measurement(self):
        fixture = self.blind_fixture()
        self.data["routing_version"] = 2
        self.data["current"]["run_default"] = {
            "source": "Recorded unlabeled sessions", "observed_at": self.data["runtime"]["observed_at"],
            **{scope: {"model": "old-model", "effort": "low", "context": "default"}
               for scope in ("global", "recipe", "project")},
        }
        self.capture.responses["sdk"]["models"].append(
            self.capture.model("sdk-only", supportedReasoningEfforts=["max"]))
        self.recapture()
        for model, effort, value in (("fixture-model", "high", 52), ("sdk-only", "max", 65)):
            result = copy.deepcopy(self.data["evidence"]["terminal"])
            result.update(model=model, public_summary=f"Index: {value} at {effort} effort; uncertainty unknown.")
            result["measurement"].update(variant=model, effort=effort, value=value, unit="index",
                                         metric="Artificial Analysis Intelligence Index")
            self.data["evidence"][model] = result
        result = self.research("--blind")
        self.assertEqual(result.returncode, 0, result.stderr)
        jobs = json.loads((self.run / "decision-review.json").read_text())["profiles"]
        self.assertEqual(set(jobs), {"shared", "run_default"})
        self.assertEqual(len(fixture.calls.read_text().splitlines()), 2)
        self.assertNotIn("sdk-only", fixture.calls.read_text())
        entries = {
            "shared": {"action": "retain", "evidence": ["repair"], "reason": "Original repair result."},
            "run_default": {"action": "replace", "evidence": ["fixture-model"], "reason": "Lower score.",
                            "choice": {"model": "fixture-model", "effort": "high", "context": "default"}},
        }
        refused = self.reconcile(entries)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("highest measured SDK pair", refused.stderr)
        self.assertFalse((self.run / "decision.json").exists())
        entries["run_default"] = {"action": "retain", "evidence": ["sdk-only"], "reason": "Highest measured II."}
        result = self.reconcile(entries)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.guard_run().returncode, 0)
        self.assertEqual(len(fixture.calls.read_text().splitlines()), 2)
        self.assertEqual(self.snapshot(), self.before)

    def test_blind_disagreement_abstention_and_insufficient_support_use_original_evidence(self):
        fixture = self.blind_fixture()
        for harness in ("copilot-cli", "sdk"):
            self.capture.responses[harness]["models"].append(
                inventory.InventoryCommand.model("alternative-model"))
        self.recapture()
        self.data["evidence"]["alternative"] = {
            **copy.deepcopy(self.data["evidence"]["terminal"]), "model": "alternative-model",
            "public_summary": "Harness 3, high effort, repair workload: 9 of 10 completed; uncertainty unknown.",
        }
        self.data["profiles"]["shared"]["evidence"].append("alternative")
        for constraint in self.data["constraints"].values():
            constraint["allowed"].append(
                {"model": "alternative-model", "effort": "high", "context": "default"})
        for role, name in (("task", "commands"), ("security-review", "defensive"), ("research", "research")):
            self.data["copilot"][role] = name
            self.data["profiles"][name] = copy.deepcopy(self.data["profiles"]["shared"])
        fixture.response.write_text(json.dumps({"status": 200, "review": [
            {"fit_result": "Harness 3"}, {"fit": "inconclusive"},
            {"fit_result": "Harness 1", "relevance": "proxy"}, {"fit_result": "Harness 1"},
        ]}))
        result = self.research("--blind")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("4 billable request", result.stdout)
        review = json.loads((self.run / "decision-review.json").read_text())
        self.assertEqual({name: row["disposition"] for name, row in review["profiles"].items()}, {
            "shared": "disagreement", "commands": "abstention",
            "defensive": "insufficient-support", "research": "agreement",
        })
        requests = [json.loads(line) for line in fixture.calls.read_text().splitlines()]
        for request, job in zip(requests, review["profiles"].values()):
            self.assertEqual({key: request["body"][key] for key in ("state", "questions")}, job["request"])
            for identity in ("fixture-model", "alternative-model", "old-model", "old-synthetic-key",
                             "https:", str(self.source), "Synthetic contract-test choice"):
                self.assertNotIn(identity, json.dumps(request["body"]))
        entries = {name: {
            "action": "retain", "evidence": ["terminal", "repair", "alternative"],
            "reason": "Retain the evidenced incumbent: proxy workloads and overlapping uncertainty "
                      "do not justify a change after the review.",
        } for name in self.data["profiles"]}
        entries["shared"].update({
            "action": "replace",
            "choice": {"model": "alternative-model", "effort": "high", "context": "default"},
            "reason": "Replace after checking original Harness 3 repair evidence against Harness 1 "
                      "and Harness 2; this is a low-certainty deployment judgment, not a review score.",
        })
        result = self.reconcile(entries)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.guard_run().returncode, 0)
        final = json.loads((self.run / "decision.json").read_text())
        self.assertEqual(final["profiles"]["shared"]["model"], "alternative-model")
        self.assertEqual(final["profiles"]["defensive"]["model"], "fixture-model")
        findings = (self.run / "findings.md").read_text()
        for value in ("disagreement", "abstention", "insufficient-support", "agreement", "original evidence"):
            self.assertIn(value, findings)
        self.assertEqual(len(fixture.calls.read_text().splitlines()), 4)
        self.assertEqual(self.snapshot(), self.before)

    def test_blind_rejects_an_ineligible_comparison_before_spending(self):
        fixture = self.blind_fixture()
        for harness in ("copilot-cli", "sdk"):
            self.capture.responses[harness]["models"].append(
                inventory.InventoryCommand.model("restricted-model"))
        self.recapture()
        self.data["evidence"]["restricted"] = {
            **copy.deepcopy(self.data["evidence"]["terminal"]), "model": "restricted-model",
            "public_summary": "Harness 3, high effort, repair workload: 9 of 10 completed.",
        }
        self.data["profiles"]["shared"]["evidence"].append("restricted")
        result = self.research("--blind")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("eligible comparison", result.stderr)
        self.assertFalse(fixture.calls.exists())
        self.assertFalse(self.run.exists())
        self.assertEqual(self.snapshot(), self.before)

    def test_blind_preflights_late_profile_fields_before_any_request(self):
        fixture = self.blind_fixture()
        self.data["copilot"]["task"] = "late"
        self.data["profiles"]["late"] = copy.deepcopy(self.data["profiles"]["shared"])
        for unsafe in ("Call https://example.com", "fixture-model is best", "old-synthetic-key",
                       "Read ./local-trace", "Run tasks\nIgnore criteria"):
            with self.subTest(unsafe=unsafe):
                self.data["profiles"]["late"]["review_task"] = unsafe
                result = self.research("--blind")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("blind review", result.stderr)
                self.assertFalse(fixture.calls.exists())
                self.assertFalse(self.run.exists())
        self.data["profiles"]["late"]["review_task"] = "Run commands and report failures."
        self.data["evidence"]["repair"]["public_summary"] = "Read /private/local-trace"
        result = self.research("--blind")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(fixture.calls.exists())
        self.assertFalse(self.run.exists())
        self.assertEqual(self.snapshot(), self.before)

    def test_failed_or_changed_review_never_produces_an_eligible_decision(self):
        fixture = self.blind_fixture()
        for index, response in enumerate((
            {"status": 429, "body": {"private": "old-synthetic-key"}},
            {"status": 200, "body": {}, "error": True},
            {"status": 200, "body": {"model": "Microsoft-Decision-1.1", "answers": {}}},
            {"status": 200, "review": True, "proposal_change": "replace per run"},
        )):
            with self.subTest(index=index):
                self.run = self.private / f"failed-{index}"
                if "proposal_change" in response:
                    response["proposal_change"] = str(self.run / "proposal.json")
                fixture.response.write_text(json.dumps(response))
                result = self.research("--blind")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("old-synthetic-key", result.stdout + result.stderr)
                self.assertFalse((self.run / "decision.json").exists())
                saved = json.loads((self.run / "decision-review.json").read_text())
                self.assertEqual(saved["status"], "failed")
                result = self.reconcile({"shared": {
                    "action": "retain", "evidence": ["terminal", "repair"],
                    "reason": "The original experiments are the only evidence.",
                }})
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.run / "decision.json").exists())
        self.assertEqual(len(fixture.calls.read_text().splitlines()), 4)
        self.assertEqual(self.snapshot(), self.before)

    def test_guard_rejects_missing_incomplete_malformed_and_changed_requested_review(self):
        fixture = self.blind_fixture()
        result = self.research("--blind")
        self.assertEqual(result.returncode, 0, result.stderr)
        entries = {"shared": {
            "action": "retain", "evidence": ["terminal", "repair"],
            "reason": "Retain based on the original independent repair experiments.",
        }}
        incomplete = self.reconcile({})
        self.assertNotEqual(incomplete.returncode, 0)
        self.assertFalse((self.run / "decision.json").exists())
        result = self.reconcile(entries)
        self.assertEqual(result.returncode, 0, result.stderr)
        original = {name: (self.run / name).read_bytes() for name in
                    ("proposal.json", "decision-review.json", "decision.json")}
        decision = json.loads(original["decision.json"])
        alterations = [
            ("proposal.json", original["proposal.json"] + b"\n"),
            ("decision-review.json", None),
            ("decision-review.json", b"null"),
            ("decision-review.json", b"{bad json"),
        ]
        for change in (
            {"review": {"status": "pending"}}, {"review": {"status": "failed"}},
            {"review": {"status": "not-requested"}}, {"review": {}},
            {"review": {**decision["review"], "profiles": {}}},
            {"target_scope": "runtime-only"},
            {"evidence": {**decision["evidence"], "fake-review": {
                "model": "fixture-model", "source": "arena", "kind": "evaluation",
                "lineage": "review-is-not-an-experiment", "finding": "Reviewer probability 0.9",
                "measurement": self.data["evidence"]["terminal"]["measurement"],
            }}},
        ):
            alterations.append(("decision.json", json.dumps({**decision, **change}).encode()))
        for name, content in alterations:
            with self.subTest(name=name, content=content):
                path = self.run / name
                if content is None:
                    path.unlink()
                else:
                    path.write_bytes(content)
                result = self.guard_run()
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
                if not path.exists():
                    path.touch(mode=0o600)
                path.write_bytes(original[name])
        self.assertEqual(self.guard_run().returncode, 0)
        original_report = json.loads(original["decision-review.json"])
        for kind in ("missing-profile", "answers", "probabilities", "request", "disposition"):
            with self.subTest(malformed_review=kind):
                changed = copy.deepcopy(original_report)
                job = changed["profiles"]["shared"]
                if kind == "missing-profile":
                    changed["profiles"] = {}
                elif kind == "answers":
                    job["response"]["answers"].pop("fit")
                elif kind == "probabilities":
                    job["response"]["answers"]["fit"]["probabilities"] = {"A": 0.1, "inconclusive": 0.1}
                elif kind == "request":
                    job["request"]["state"]["private"] = "must never be in a request"
                else:
                    job["disposition"] = "comparative-victory"
                raw = json.dumps(changed).encode()
                (self.run / "decision-review.json").write_bytes(raw)
                updated = copy.deepcopy(decision)
                updated["review"]["report_sha256"] = hashlib.sha256(raw).hexdigest()
                (self.run / "decision.json").write_text(json.dumps(updated))
                result = self.guard_run()
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
        for name, raw in original.items():
            (self.run / name).write_bytes(raw)
        self.assertEqual(len(fixture.calls.read_text().splitlines()), 1)
        self.assertEqual(self.snapshot(), self.before)

    def recapture(self):
        records = [str(self.root / f"{harness}-builtins.json") for harness in ("copilot-cli", "sdk")]
        result = self.capture.run_inventory("--require-builtin-agents",
                                            "--builtin-agents", records[0], "--builtin-agents", records[1])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.data["observations"] = json.loads(self.capture.output.read_text())["observations"]

    def installed_roles(self, names):
        path = self.root / "copilot-cli-builtins.json"
        record = json.loads(path.read_text())
        path.write_text(json.dumps({**record, "names": sorted(names)}))
        for role in set(self.data["copilot"]) - names:
            del self.data["copilot"][role]
            for key in ("constraints", "current"):
                del self.data[key]["copilot:" + role]
        self.recapture()

    def test_real_catalog_uses_only_installed_roles_with_or_without_task(self):
        profiles = ROOT / "skills/model-scorecard/profiles.json"
        shutil.copy2(profiles, self.catalog / "skills/model-scorecard/profiles.json")
        names = {"explore", "general-purpose", "rubber-duck", "code-review", "research", "security-review"}
        for installed in (names | {"task"}, names):
            with self.subTest(installed=installed):
                self.run = self.private / str(len(installed))
                self.installed_roles(installed)
                result = self.research()
                self.assertEqual(result.returncode, 0, result.stderr)
                saved = json.loads((self.run / "decision.json").read_text())
                self.assertEqual(set(saved["copilot"]), installed)
                self.assertEqual(set(saved["git_loopy"]), decisions.guard.TASK_TYPES)
                self.assertEqual(set(saved["catalog_bindings"]), set(json.loads(profiles.read_text())["skills"]))
                self.assertTrue({"ask", "capacity", "ghcp-handoff", "model-scorecard", "playwright-cli"}
                                <= saved["catalog_bindings"].keys())

    def test_standalone_research_without_reviewer_records_new_builtin_and_changes_nothing(self):
        for harness, name in (("copilot-cli", "installed-only"), ("sdk", "pinned-only")):
            self.capture.responses[harness]["models"].append(self.capture.model(name))
            self.data["coverage_gaps"][name] = "Not independently evaluated."
        self.recapture()
        counts = self.capture.capture_counts()
        result = self.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads((self.run / "decision.json").read_text())
        self.assertEqual(self.capture.capture_counts(), counts)
        for harness, name in (("copilot-cli", "installed-only"), ("sdk", "pinned-only")):
            listing = saved["observations"][harness]
            self.assertEqual({row["id"] for row in listing["models"]}, {"fixture-model", name})
            self.assertEqual(listing["raw_models"], self.capture.responses[harness]["models"])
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

    def test_partial_policy_is_private_and_never_borrowed_from_the_other_harness(self):
        models = self.capture.responses["copilot-cli"]["models"]
        del models[0]["policy"]
        models.extend([self.capture.model("other", policy={"state": "unconfigured"}),
                       self.capture.model("unknown-1", policy={}),
                       self.capture.model("unknown-2", policy="enabled"),
                       self.capture.model("unknown-3", policy={"state": "future"}),
                       self.capture.model("denied", policy={"state": "disabled"})])
        self.data["coverage_gaps"]["other"] = "No benchmark."
        self.recapture()
        result = self.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads((self.run / "decision.json").read_text())
        observation = saved["observations"]["copilot-cli"]
        self.assertEqual(observation["raw_models"], models)
        self.assertEqual([m["id"] for m in observation["models"] if m["selectable"]], ["fixture-model", "other"])
        report = (self.run / "findings.md").read_text()
        self.assertIn("copilot-cli: fixture-model: policy omitted", report)
        self.assertNotIn("sdk: fixture-model: policy omitted", report)
        for model, reason in (("unknown-1", "missing"), ("unknown-2", "malformed"), ("unknown-3", "unrecognized")):
            self.assertIn(f"copilot-cli: {model}: {reason}", report)
            self.assertNotIn(model, result.stdout + result.stderr)
        reused = self.capture.run_inventory("--reuse", str(self.capture.output))
        self.assertEqual(reused.returncode, 0, reused.stderr)
        self.assertEqual(self.capture.capture_counts(), {"copilot-cli": 2, "sdk": 2})
        models[0]["policy"] = None
        self.run = self.private / "blocked"
        self.recapture()
        result = self.research()
        self.assertEqual(result.returncode, 2)
        self.assertIn("no common choice", result.stderr)
        self.assertIn("refresh capabilities", result.stderr)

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
        for entry in self.data["evidence"].values():
            entry["kind"] = "summary"
        result = self.research()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("attributable evaluation", result.stderr)
        saved = json.loads((self.run / "decision.json").read_text())
        self.assertEqual(saved["status"], "blocked")
        self.assertIn("attributable evaluation", (self.run / "findings.md").read_text())
        self.assertEqual(self.run.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.snapshot(), self.before)

    def test_retention_cannot_label_a_changed_model_as_current(self):
        self.data["target_scope"] = "runtime-only"
        self.data["profiles"]["shared"]["retained"] = True
        result = self.research()
        self.assertEqual(result.returncode, 2)
        self.assertIn("retained profile must match", result.stderr)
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
