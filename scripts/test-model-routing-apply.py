#!/usr/bin/env python3
"""Replay commands against disposable copies of the actual prepared runtime."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("routing_examples", ROOT / "scripts/test-model-routing.py")
examples = importlib.util.module_from_spec(spec)
spec.loader.exec_module(examples)
SOURCE = os.environ.get("MODEL_ROUTING_RUNTIME_SOURCE")
PYTHON = os.environ.get("MODEL_ROUTING_RUNTIME_PYTHON")
CLI = os.environ.get("MODEL_ROUTING_COPILOT")


class ReplayGuards(unittest.TestCase):
    def setUp(self):
        self.fixture = examples.RoutingCommand()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        f.env.update(HOME=str(f.private), COPILOT_HOME=str(f.private))
        f.data["target_scope"] = "runtime-only"
        result = f.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.before = f.snapshot()
        self.calls = f.capture.calls.read_bytes()

    def apply(self):
        f = self.fixture
        return subprocess.run([
            sys.executable, str(f.install / "scripts/apply.py"), str(f.run),
            "--scope", "runtime-only", "--source", str(f.source), "--write",
            "--config-home", str(f.private), "--copilot-home", str(f.private),
            "--runtime-python", sys.executable,
        ], cwd=f.root, env=f.env, capture_output=True, text=True, timeout=10)

    def change(self, update):
        path = self.fixture.run / "decision.json"
        data = json.loads(path.read_text())
        update(data)
        path.write_text(json.dumps(data))

    def refused(self, message):
        result = self.apply()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertEqual(self.fixture.snapshot(), self.before)
        self.assertEqual(self.fixture.capture.calls.read_bytes(), self.calls)
        self.assertFalse((self.fixture.run / "apply-plan.json").exists())

    def test_expired_decision_cannot_refresh_itself_or_call_a_service(self):
        self.change(lambda d: d["inventory"].update(observed_at="2020-01-01T00:00:00Z"))
        self.refused("stale")

    def test_full_scope_does_not_authorize_a_runtime_only_replay(self):
        self.change(lambda d: d.update(target_scope="full"))
        self.refused("distinct")

    def test_requested_unfinished_review_is_not_an_ordinary_replay(self):
        self.change(lambda d: d.update(review_requested=True, review={"status": "pending"}))
        self.refused("reconcile")

    def test_missing_actual_source_contract_has_an_actionable_failure(self):
        self.refused("bundled config.toml")


@unittest.skipUnless(SOURCE and PYTHON and CLI, "requires explicitly selected prepared readers (no downloads)")
class RuntimeReplay(unittest.TestCase):
    def setUp(self):
        self.fixture = examples.RoutingCommand()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        self.root, self.run = f.root, f.run
        shutil.rmtree(f.source)
        package = "git-loopy/python/git_loopy"
        shutil.copytree(Path(SOURCE) / package, f.source / package,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copy2(Path(SOURCE) / "git-loopy/config.toml", f.source / "git-loopy/config.toml")
        # Contract citations are real source, including the amendments, not invented readers.
        shutil.copytree(Path(SOURCE) / "docs/adr", f.source / "docs/adr")
        shutil.copytree(ROOT / "profiles", f.source / "profiles")
        f.data["runtime"]["source_files"] = {
            str(p.relative_to(f.source)): hashlib.sha256(p.read_bytes()).hexdigest()
            for base in (f.source / package, f.source / "docs/adr", f.source / "profiles")
            for p in base.rglob("*") if p.is_file()
        }
        f.data["runtime"]["source_files"]["git-loopy/config.toml"] = hashlib.sha256(
            (f.source / "git-loopy/config.toml").read_bytes()).hexdigest()
        self.home = self.root / "isolated-home"
        self.home.mkdir()
        self.copilot = self.home / "copilot"
        self.copilot.mkdir()
        self.config = self.home / "config"
        (self.config / "git-loopy").mkdir(parents=True)
        self.settings = self.copilot / "settings.json"
        self.settings.write_text(json.dumps({
            "model": "gpt-6-astra", "autoUpdate": False, "theme": "dark",
            "subagents": {"agents": {
                **{name: {"model": "gpt-6.1-sol", "effortLevel": "medium",
                           "contextTier": "default", "modelPolicy": "fallback"}
                   for name in f.data["copilot"]},
                "custom-fixture": {"model": "gpt-6-astra", "enabled": False},
            }},
        }, indent=2) + "\n")
        self.global_ = self.config / "git-loopy/config.toml"
        self.global_.write_text('# preserve this comment\nroute_policy = "static"\ncontext_tier = "default"\n'
                                'model = "gpt-6.1-sol"\nreasoning_effort = "max"\n'
                                '[escalation]\nenabled = false\n')
        f.env.update(f.capture.env)
        f.env.update({"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.config),
                      "COPILOT_HOME": str(self.copilot), "COPILOT_AUTO_UPDATE": "false"})
        # Retain the real CLI settings reader; replace only external SDK transport.
        f.capture.cli.unlink()
        f.capture.cli.symlink_to(Path(CLI).resolve())
        version = subprocess.run([CLI, "--version"], env=f.env, cwd=self.root,
                                 capture_output=True, text=True, check=True).stdout
        import re
        version = re.search(r"\b\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?\b", version)[0]
        f.capture.responses["copilot-cli"]["version"] = version
        for harness, binary in (("copilot-cli", f.capture.cli), ("sdk", f.capture.pinned)):
            rows = f.capture.responses[harness]
            rows["models"] = [examples.inventory.InventoryCommand.model(model)
                              for model in ("gpt-6.1-sol", "claude-opus-5.5")]
            record = self.root / f"{harness}-builtins.json"
            record.write_text(json.dumps({
                "harness": harness, "cli_version": rows["version"],
                "cli_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                "source": "Recorded fixture names, real settings reader", "names": sorted(f.data["copilot"]),
            }))
        f.capture.env.update(f.env)
        captured = f.capture.run_inventory(
            "--require-builtin-agents",
            "--builtin-agents", str(self.root / "copilot-cli-builtins.json"),
            "--builtin-agents", str(self.root / "sdk-builtins.json"))
        self.assertEqual(captured.returncode, 0, captured.stderr)
        f.data["observations"] = json.loads(f.capture.output.read_text())["observations"]
        f.data["target_scope"] = "runtime-only"
        for entry in f.data["evidence"].values():
            entry["model"] = "gpt-6.1-sol"
            entry["measurement"]["variant"] = "gpt-6.1-sol"
        f.data["profiles"]["shared"].update(model="gpt-6.1-sol", effort="high", context="default")
        for contract in f.data["constraints"].values():
            contract["allowed"] = [{"model": "gpt-6.1-sol", "effort": "high", "context": "default"}]
        for ref in ("terminal", "repair"):
            entry = json.loads(json.dumps(f.data["evidence"][ref]))
            entry["model"] = "claude-opus-5.5"
            entry["measurement"]["variant"] = "claude-opus-5.5"
            f.data["evidence"][ref + "-review"] = entry
        f.data["profiles"]["review"] = {
            **f.data["profiles"]["shared"], "model": "claude-opus-5.5",
            "evidence": ["terminal-review", "repair-review"],
        }
        for namespace, role in (("copilot", "code-review"), ("git_loopy", "review")):
            f.data[namespace][role] = "review"
            f.data["constraints"][f"{namespace}:{role}"]["allowed"] = [
                {"model": "claude-opus-5.5", "effort": "high", "context": "default"}]
        f.data["model_families"] = {
            "gpt-6.1-sol": {"family": "sol", "vendor": "openai", "source": "Recorded public model identity"},
            "claude-opus-5.5": {"family": "opus", "vendor": "anthropic", "source": "Recorded public model identity"},
        }
        for current in f.data["current"].values():
            current.update(model="gpt-6.1-sol", effort="medium", context="default")
        # The source recipe is distinct from currently empty global routes.
        routes = "".join(f'\n[routing.{role}]\nmodel = "gpt-6.1-sol"\neffort = "medium"\n'
                         for role in sorted(f.data["git_loopy"]))
        with self.global_.open("a") as stream:
            stream.write(routes)
        researched = f.research()
        self.assertEqual(researched.returncode, 0, researched.stderr)
        self.initial = self.snapshot()

    def snapshot(self):
        return {str(p): p.read_bytes() for base in (self.fixture.source, self.fixture.catalog, self.home)
                for p in base.rglob("*") if p.is_file()}

    def apply(self, *extra, env=None):
        f = self.fixture
        return subprocess.run([
            sys.executable, str(f.install / "scripts/apply.py"), str(self.run),
            "--scope", "runtime-only", "--source", str(f.source),
            "--config-home", str(self.config), "--copilot-home", str(self.copilot),
            "--runtime-python", PYTHON, *extra,
        ], cwd=self.root, env=env or f.env, capture_output=True, text=True, timeout=90)

    def test_apply_real_readers_and_session_arguments_then_safe_replay(self):
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "applied")
        self.assertEqual(len(report["effective"]["sessions"]), 7)
        self.assertEqual(report["effective"]["sessions"]["implementation"], {
            "model": "gpt-6.1-sol", "effort": "high", "context": "default"})
        self.assertEqual(report["effective"]["copilot"]["general-purpose"], {
            "model": "gpt-6.1-sol", "effort": "high", "context": "default", "required": True})
        applied = self.snapshot()
        changed = {p for p in applied if applied[p] != self.initial[p]}
        self.assertEqual(changed, {
            str(self.settings), str(self.global_),
            str(self.fixture.source / "git-loopy/config.toml"),
            str(self.fixture.source / "git-loopy/python/git_loopy/config.py"),
        })
        self.assertEqual(json.loads(self.settings.read_text())["model"], "gpt-6-astra")
        self.assertIn("# preserve this comment", self.global_.read_text())
        self.assertIn("enabled = false", self.global_.read_text())
        decision = (self.run / "decision.json").read_bytes()
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")
        self.assertEqual(self.snapshot(), applied)
        self.assertEqual((self.run / "decision.json").read_bytes(), decision)
        requests = [json.loads(line)["method"] for line in self.fixture.capture.calls.read_text().splitlines()]
        self.assertTrue(set(requests) <= {"auth.getStatus", "status.get", "models.list"})

    def test_interrupted_replay_recovers_only_owned_changes_without_stale_lock(self):
        hook = self.root / "sitecustomize.py"
        hook.write_text(f"""
import os
original = os.replace
def interrupt(source, target):
    original(source, target)
    if str(target) == {str(self.settings)!r}:
        os._exit(88)
os.replace = interrupt
""")
        interrupted = self.apply("--write")
        self.assertEqual(interrupted.returncode, 88, interrupted.stderr)
        hook.unlink()
        self.assertNotEqual(self.settings.read_bytes(), self.initial[str(self.settings)])
        resumed = self.apply("--write")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertEqual(json.loads(resumed.stdout)["status"], "applied")
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")

    def test_links_permissions_and_comments_survive_all_projections(self):
        source = self.fixture.source / "git-loopy/python/git_loopy/config.py"
        source.write_text(source.read_text().replace(
            '"planning": (', '# preserve per-route source note\n        "planning": (', 1))
        contracts = self.fixture.data["runtime"]["source_files"]
        contracts["git-loopy/python/git_loopy/config.py"] = hashlib.sha256(source.read_bytes()).hexdigest()
        shutil.rmtree(self.run)
        result = self.fixture.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        linked = self.copilot / "linked-settings.json"
        self.settings.rename(linked)
        self.settings.symlink_to(linked.name)
        linked.write_text(linked.read_text().replace('"model": "gpt-6-astra",',
                          '"model": "gpt-6-astra", // preserve main selection\n', 1))
        linked.chmod(0o640)
        self.global_.chmod(0o640)
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(os.readlink(self.settings), linked.name)
        self.assertEqual(linked.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.global_.stat().st_mode & 0o777, 0o640)
        self.assertIn("// preserve main selection", linked.read_text())
        self.assertIn("# preserve per-route source note", source.read_text())

    def test_changed_account_refuses_without_writes_or_research(self):
        response = self.fixture.capture.responses
        response["sdk"]["auth"]["login"] = "different-fixture-user"
        self.fixture.capture.fixture.write_text(json.dumps(response))
        before = self.snapshot()
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("account changed", result.stderr)
        self.assertIn("new run", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_real_runwide_reader_rejects_claimed_per_role_context_before_writes(self):
        f = self.fixture
        f.data["runtime"]["context_mode"] = "per-role"
        f.data["profiles"]["docs"] = {**f.data["profiles"]["shared"], "context": "long_context"}
        f.data["git_loopy"]["docs"] = "docs"
        f.data["constraints"]["git_loopy:docs"]["allowed"].append(
            {"model": "gpt-6.1-sol", "effort": "high", "context": "long_context"})
        shutil.rmtree(self.run)
        result = f.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        before = self.snapshot()
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("run-wide", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_project_override_prevents_writes_to_every_target(self):
        project = self.root / "project"
        (project / "git-loopy").mkdir(parents=True)
        override = project / "git-loopy/config.toml"
        override.write_text('[routing.docs]\nmodel = "gpt-6-astra"\neffort = "low"\n')
        before = self.snapshot()
        result = self.apply("--project", str(project), "--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("overrides", result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertIn('model = "gpt-6-astra"', override.read_text())

    def test_concurrent_reader_edit_stops_replacement_and_restores_owned_targets(self):
        source = self.fixture.source / "git-loopy/python/git_loopy/session.py"
        original = source.read_bytes()
        hook = self.root / "sitecustomize.py"
        hook.write_text(f"""
import os
from pathlib import Path
original = os.replace
def concurrent(source, target):
    original(source, target)
    if str(target) == {str(self.settings)!r}:
        path = Path({str(source)!r})
        path.write_bytes(path.read_bytes() + b"\\n# concurrent reader edit\\n")
os.replace = concurrent
""")
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("concurrent", result.stderr)
        self.assertEqual(self.settings.read_bytes(), self.initial[str(self.settings)])
        self.assertTrue(source.read_bytes().startswith(original))
        self.assertIn(b"# concurrent reader edit", source.read_bytes())
        self.assertEqual(self.global_.read_bytes(), self.initial[str(self.global_)])

    def test_static_recipe_constraints_are_not_confused_with_dynamic_reviewer_access(self):
        f = self.fixture
        f.data["profiles"]["review"]["model"] = "gpt-6.1-sol"
        f.data["profiles"]["review"]["evidence"] = ["terminal", "repair"]
        for namespace, role in (("copilot", "code-review"), ("git_loopy", "review")):
            f.data["constraints"][f"{namespace}:{role}"]["allowed"] = [
                {"model": "gpt-6.1-sol", "effort": "high", "context": "default"}]
        shutil.rmtree(self.run)
        self.assertEqual(f.research().returncode, 0)
        before = self.snapshot()
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Static recipe", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_common_long_context_reaches_real_sessions_and_source_defaults_on_replay(self):
        f = self.fixture
        for profile in f.data["profiles"].values():
            profile["context"] = "long_context"
        for contract in f.data["constraints"].values():
            for choice in contract["allowed"]:
                choice["context"] = "long_context"
        shutil.rmtree(self.run)
        self.assertEqual(f.research().returncode, 0)
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)["effective"]
        for surface in ("sessions", "global", "recipe", "canonical"):
            self.assertEqual({row["context"] for row in actual[surface].values()}, {"long_context"})
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")

    def test_partial_failure_retains_newer_content_and_identifies_unapplied_targets(self):
        hook = self.root / "sitecustomize.py"
        hook.write_text(f"""
import os
from pathlib import Path
original = os.replace
def concurrent(source, target):
    original(source, target)
    if str(target) == {str(self.settings)!r}:
        path = Path(target)
        path.write_text(path.read_text() + "\\n// newer concurrent content\\n")
os.replace = concurrent
""")
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("partial state", result.stderr)
        self.assertIn(str(self.settings), result.stderr)
        self.assertIn("// newer concurrent content", self.settings.read_text())
        self.assertEqual(self.global_.read_bytes(), self.initial[str(self.global_)])
        report = json.loads((self.run / "application.json").read_text())
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["targets"][str(self.global_)], "not-applied")

    def test_diversity_requires_current_actor_evidence_not_a_saved_parent_assumption(self):
        f = self.fixture
        f.data["actors"] = {"parent": {
            "model": "gpt-6-astra", "family": "astra", "source": "Recorded actual caller",
            "observed_at": f.data["runtime"]["observed_at"],
        }}
        f.data["constraints"]["copilot:rubber-duck"]["diversity"] = {"against": "parent", "kind": "model"}
        shutil.rmtree(self.run)
        self.assertEqual(f.research().returncode, 0)
        before = self.snapshot()
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--actors", result.stderr)
        self.assertEqual(self.snapshot(), before)
        actors = self.root / "current-actors.json"
        changed = json.loads(json.dumps(f.data["actors"]))
        changed["parent"]["model"] = "gpt-6.1-sol"
        actors.write_text(json.dumps(changed))
        result = self.apply("--actors", str(actors), "--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("actual parent changed", result.stderr)
        self.assertEqual(self.snapshot(), before)
        actors.write_text(json.dumps(f.data["actors"]))
        result = self.apply("--actors", str(actors), "--write")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_preview_cannot_follow_a_staged_source_link_into_the_managed_checkout(self):
        source = self.fixture.source / "git-loopy/python/git_loopy/config.py"
        target = source.with_name("config-linked.py")
        source.rename(target)
        source.symlink_to(target)
        before = self.snapshot()
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_recovery_does_not_claim_an_unwritten_target_with_identical_proposed_bytes(self):
        hook = self.root / "sitecustomize.py"
        hook.write_text(f"""
import os, json, base64
from pathlib import Path
original = os.replace
def concurrent(source, target):
    original(source, target)
    if str(target) == {str(self.settings)!r}:
        journal = json.loads(Path({str(self.run / 'apply-journal.json')!r}).read_text())
        row = next(row for row in journal["targets"] if row["path"] == {str(self.global_)!r})
        Path(row["path"]).write_bytes(base64.b64decode(row["after"]))
os.replace = concurrent
""")
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.settings.read_bytes(), self.initial[str(self.settings)])
        self.assertNotEqual(self.global_.read_bytes(), self.initial[str(self.global_)])
        report = json.loads((self.run / "application.json").read_text())
        self.assertEqual(report["targets"][str(self.global_)], "concurrent-retained")

    def test_completed_frozen_review_bundle_replays_without_credentials_or_another_review(self):
        f = self.fixture
        environment = dict(f.env)
        reviewer = f.blind_fixture()
        for profile in f.data["profiles"].values():
            profile["review_task"] = "Complete bounded coding work faithfully."
        for entry in f.data["evidence"].values():
            entry["public_summary"] = "Recorded repair workload: 8 of 10 completed at high effort."
        shutil.rmtree(self.run)
        result = f.research("--blind")
        self.assertEqual(result.returncode, 0, result.stderr)
        entries = {name: {"action": "retain", "evidence": profile["evidence"],
                          "reason": "Two independent original experiments support this role."}
                   for name, profile in f.data["profiles"].items()}
        result = f.reconcile(entries)
        self.assertEqual(result.returncode, 0, result.stderr)
        requests = reviewer.calls.read_bytes()
        f.env = environment
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(reviewer.calls.read_bytes(), requests)
        before = self.snapshot()
        report = self.run / "decision-review.json"
        report.write_bytes(report.read_bytes() + b"\n")
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bundle changed", result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(reviewer.calls.read_bytes(), requests)

    def test_installed_readers_consume_global_choices_while_source_defaults_remain_distinct(self):
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)["effective"]
        self.assertEqual(actual["installed"]["sessions"]["implementation"], {
            "model": "gpt-6.1-sol", "effort": "high", "context": "default"})
        self.assertNotEqual(actual["source_module"], actual["installed"]["source_module"])
        self.assertNotEqual(actual["canonical"], actual["installed"]["canonical"])


if __name__ == "__main__":
    unittest.main()
