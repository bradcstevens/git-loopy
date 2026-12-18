#!/usr/bin/env python3
"""Offline public-command examples for an independently installed roster audit."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("scorecard_tests", ROOT / "scripts/test-model-scorecard.py")
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)


class AuditCommand(unittest.TestCase):
    def setUp(self):
        self.capture = inventory.InventoryCommand()
        self.capture.setUp()
        self.addCleanup(self.capture.doCleanups)
        self.root = self.capture.root
        self.install = self.root / "installed/model-roster"
        shutil.copytree(ROOT / "skills/model-roster", self.install)
        self.source = self.root / "source"
        self.python = self.source / "git-loopy/python"
        (self.python / ".venv/bin").mkdir(parents=True)
        (self.python / ".venv/bin/python").symlink_to(sys.executable)
        package = self.python / "git_loopy"
        package.mkdir()
        (package / "__init__.py").write_text("")
        # Recorded attribute-only HarnessModel boundary from git-loopy's
        # static_route.py: policy absent != disabled; billing establishes tiers.
        (package / "static_route.py").write_text(
            """from types import SimpleNamespace
class HarnessModel:
    @classmethod
    def from_model_info(cls, info):
        policy = getattr(info, 'policy', None)
        efforts = getattr(info, 'supported_reasoning_efforts', None)
        billing = getattr(info, 'billing', None)
        prices = getattr(billing, 'token_prices', None) if billing else None
        long = getattr(prices, 'long_context', None) if prices is not None else None
        return SimpleNamespace(
            model=str(info.id), eligible=getattr(policy, 'state', None) != 'disabled',
            effort_configurable=efforts is not None, efforts=frozenset(efforts or ()),
            context_tiers=frozenset(['default', 'long_context'] if long is not None else ['default']))
"""
        )
        (self.root / "copilot/client.py").write_text(
            """from types import SimpleNamespace
def convert(value):
    if isinstance(value, dict):
        names = {'supportedReasoningEfforts': 'supported_reasoning_efforts',
                 'tokenPrices': 'token_prices', 'longContext': 'long_context'}
        return SimpleNamespace(**{names.get(k, k): convert(v) for k, v in value.items()})
    return value
class ModelInfo:
    from_dict = staticmethod(convert)
"""
        )
        self.fixture = self.source / "git-loopy/conformance/model-roster.json"
        self.fixture.parent.mkdir(parents=True)
        self.adr = self.source / "docs/adr/0019-roster-derived-from-the-pinned-harness.md"
        self.adr.parent.mkdir(parents=True)
        self.config = package / "config.py"
        self.capture.responses["sdk"]["models"] = [inventory.InventoryCommand.model("beta-2")]
        self.baseline = {
            "schema_version": 5, "contract_version": "1.18", "cli_version": "4.5.6",
            "roster": {"beta-2": ["none", "high"]},
            "context_tiers": {"beta-2": ["default", "long_context"]},
        }
        (self.source / "git-loopy/config.toml").write_text('model = "untouched"\n')
        (self.python / "uv.lock").write_text("# must not be synced or edited\n")
        self.write_fallback()

    def write_fallback(self):
        self.fixture.write_text(json.dumps(self.baseline, sort_keys=True))
        self.adr.write_text("# Roster provenance\n\n## Upgrade record: SDK 1.2.3\n\n"
                            f'Captured CLI `{self.baseline["cli_version"]}` from authenticated `models.list`.\n'
                            f'Roster SHA-256: `{hashlib.sha256(self.fixture.read_bytes()).hexdigest()}`.\n')
        self.config.write_text(
            'REASONING_EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")\n'
            f'MODEL_ROSTER_CLI_VERSION = {self.baseline["cli_version"]!r}\n'
            f'MODEL_REASONING_EFFORTS: dict[str, frozenset[str]] = '
            f'{ {k: frozenset(v) for k, v in self.baseline["roster"].items()}!r}\n'
            f'MODEL_CONTEXT_TIERS = '
            f'{ {k: frozenset(v) for k, v in self.baseline["context_tiers"].items()}!r}\n'
        )

    def test_audit_reuses_the_run_capture_and_rechecks_account_without_listing_again(self):
        captured = self.capture.run_inventory()
        self.assertEqual(captured.returncode, 0, captured.stderr)
        artifact = self.capture.output.read_bytes()
        before = self.snapshot()
        result = self.audit("--reuse", str(self.capture.output))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "clean")
        self.assertEqual(self.capture.capture_counts(), {"copilot-cli": 1, "sdk": 1})
        self.assertEqual(self.capture.output.read_bytes(), artifact)
        self.assertEqual(self.snapshot(), before)
        for options in ((), ("--apply",)):
            result = self.repair("--reuse", str(self.capture.output), *options)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["changes"], [])
            self.assertEqual(self.capture.capture_counts(), {"copilot-cli": 1, "sdk": 1})
            self.assertEqual(self.snapshot(), before)
        self.capture.responses["sdk"]["auth"]["login"] = "changed-fixture-account"
        result = self.audit("--reuse", str(self.capture.output))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("account changed", result.stderr)
        self.assertEqual(self.capture.capture_counts(), {"copilot-cli": 1, "sdk": 1})
        self.assertEqual(self.snapshot(), before)

    def snapshot(self):
        return {str(p.relative_to(self.source)): p.read_bytes()
                for p in self.source.rglob("*") if p.is_file()}

    def audit(self, *args):
        self.capture.fixture.write_text(json.dumps(self.capture.responses))
        before = self.snapshot()
        result = subprocess.run(
            [sys.executable, str(self.install / "scripts/audit.py"),
             "audit", "--source", str(self.source), *args],
            env={**self.capture.env, "PYTHONDONTWRITEBYTECODE": "1"},
            cwd=self.root, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(self.snapshot(), before, "audit changed target contents")
        return result

    def test_isolated_clean_audit_uses_only_pinned_listing_and_changes_nothing(self):
        self.capture.cli.unlink()
        result = self.audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "clean")
        self.assertEqual(report["cli_version"], "4.5.6")
        self.assertEqual(report["source"], "authenticated models.list")
        self.assertEqual(report["unchanged"], ["beta-2"])
        self.assertEqual(report["added"], [])
        self.assertEqual(report["changed"], {})
        self.assertEqual(report["absent"], [])
        self.assertEqual(report["mirrors"]["status"], "consistent")
        self.assertEqual(self.capture.capture_counts(), {"copilot-cli": 0, "sdk": 1})
        self.assertNotIn("credential-canary", result.stdout + result.stderr)

    def test_backend_drift_uses_git_loopy_contract_not_routing_suitability(self):
        self.capture.responses["sdk"]["models"] = [
            inventory.InventoryCommand.model("beta-2", policy=None, supportedReasoningEfforts=[],
                                             billing={"tokenPrices": {"longContext": {}}}),
            inventory.InventoryCommand.model("new-3", policy={"state": "disabled"},
                                             supportedReasoningEfforts=None, billing=None),
        ]
        result = self.audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["drift_kind"], "backend-catalog")
        self.assertEqual(report["added"], ["new-3"])
        self.assertEqual(report["changed"], {
            "beta-2": {"efforts": {"fixture": ["high", "none"], "observed": []}},
        })
        self.assertTrue(report["observed"]["beta-2"]["eligible"])
        self.assertTrue(report["observed"]["beta-2"]["effort_configurable"])
        self.assertEqual(report["observed"]["beta-2"]["context_tiers"], ["default", "long_context"])
        self.assertFalse(report["observed"]["new-3"]["eligible"])
        self.assertFalse(report["observed"]["new-3"]["effort_configurable"])
        self.assertEqual(report["observed"]["new-3"]["context_tiers"], ["default"])

    def test_retained_rows_are_explained_without_claiming_entitlement(self):
        self.baseline["roster"].update({"retained-1": ["low"], "missing-2": ["high"]})
        self.baseline["context_tiers"]["missing-2"] = ["default"]
        self.write_fallback()
        self.adr.write_text(self.adr.read_text() + "\nRetain compatibility-only effort rows "
                            "without tier claims for saved Config, not entitlement.\n")
        result = self.audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["absent"], ["missing-2", "retained-1"])
        self.assertEqual(report["compatibility"]["rows"], ["retained-1"])
        self.assertFalse(report["compatibility"]["establishes_entitlement"])
        self.assertEqual(report["unexplained_absent"], ["missing-2"])
        self.assertEqual(report["status"], "drift")
        self.assertEqual(report["drift_kind"], "backend-catalog")

    def test_pin_change_is_not_mislabeled_as_backend_drift_and_mirrors_are_independent(self):
        self.baseline["cli_version"] = "4.5.5"
        self.write_fallback()
        self.config.write_text(self.config.read_text().replace("4.5.5", "4.5.4"))
        self.adr.write_text("# Provenance\n\n## Upgrade record: fixture\n\n"
                            'Moved from CLI 4.5.5 to `CLI_VERSION = "4.5.6"`.\n')
        result = self.audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "drift")
        self.assertEqual(report["drift_kind"], "pin-change")
        self.assertEqual(report["changed"], {})
        self.assertEqual(report["mirrors"]["differences"], {
            "MODEL_ROSTER_CLI_VERSION": {"fixture": "4.5.5", "python": "4.5.4"},
        })
        self.assertFalse(report["provenance"]["fixture_stamp_recorded"])
        self.assertEqual(report["provenance"]["recorded_cli_versions"], ["4.5.6"])

    def test_pin_change_repairs_both_stamps_and_the_sdk_record_from_one_capture(self):
        self.capture.hostless_runtime()
        self.baseline["cli_version"] = "4.5.5"
        self.write_fallback()
        self.adr.write_text('## Upgrade record: SDK 1.2.2\n\n`CLI_VERSION = "4.5.5"`\n')
        before = self.snapshot()
        captured = self.capture.run_inventory(harness="sdk")
        self.assertEqual(captured.returncode, 0, captured.stderr)
        reuse = ("--reuse", str(self.capture.output))
        result = self.repair(*reuse, "--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        after = self.snapshot()
        self.assertEqual({path for path in after if before.get(path) != after[path]}, {
            "git-loopy/conformance/model-roster.json", "git-loopy/python/git_loopy/config.py",
            "docs/adr/0019-roster-derived-from-the-pinned-harness.md",
        })
        report = json.loads(self.audit(*reuse).stdout)
        self.assertEqual(report["status"], "clean")
        self.assertEqual(report["fixture_cli_version"], "4.5.6")
        self.assertEqual(report["provenance"]["recorded_cli_versions"], ["4.5.6"])
        self.assertIn("SDK 1.2.3", report["provenance"]["record"])
        self.assertNotIn("No SDK upgrade", self.adr.read_text())
        self.assertEqual(json.loads(self.repair(*reuse, "--apply").stdout)["changes"], [])
        self.assertEqual(self.snapshot(), after)
        self.assertEqual(self.capture.capture_counts(), {"copilot-cli": 0, "sdk": 1})

    def test_sdk_upgrade_keeping_the_same_cli_only_refreshes_provenance(self):
        self.adr.write_text('## Upgrade record: SDK 1.2.2\n\n`CLI_VERSION = "4.5.6"`\n')
        plan = self.repair()
        self.assertEqual(plan.returncode, 0, plan.stderr)
        report = json.loads(plan.stdout)
        self.assertEqual(report["roster_plan"]["drift_kind"], "pin-change")
        self.assertEqual(report["changes"], [str(self.adr)])
        result = self.repair("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.audit().stdout)["status"], "clean")

    def test_stale_record_is_detected_even_when_both_versions_and_mirrors_match(self):
        previous = self.adr.read_bytes()
        self.capture.responses["sdk"]["models"][0]["supportedReasoningEfforts"] = ["high"]
        result = self.repair("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.adr.write_bytes(previous)
        plan = self.repair()
        self.assertEqual(plan.returncode, 0, plan.stderr)
        report = json.loads(plan.stdout)
        self.assertEqual(report["changes"], [str(self.adr)])
        self.assertEqual(report["roster_plan"]["provenance"]["status"], "unverified")

    def test_divergent_harnesses_and_duplicate_wire_rows_do_not_replace_pinned_authority(self):
        self.capture.responses["sdk"]["models"] *= 2
        result = self.audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["unchanged"], ["beta-2"])
        self.assertEqual(set(report["observed"]), {"beta-2"})
        self.assertNotIn("alpha-1", result.stdout)
        self.assertEqual(self.capture.capture_counts(), {"copilot-cli": 0, "sdk": 1})

    def test_effort_and_tier_mirror_drift_and_unverified_provenance_are_reported(self):
        self.config.write_text(self.config.read_text() +
                               '\nMODEL_REASONING_EFFORTS = {"beta-2": frozenset({"low"})}\n'
                               'MODEL_CONTEXT_TIERS = {"beta-2": frozenset({"default"})}\n')
        self.adr.write_text("# Unverified provenance\n\nNo capture record.\n")
        result = self.audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "drift")
        self.assertEqual(report["drift_kind"], "local-fallback")
        self.assertEqual(report["mirrors"]["differences"], {
            "MODEL_REASONING_EFFORTS": {
                "fixture": {"beta-2": ["high", "none"]}, "python": {"beta-2": ["low"]}},
            "MODEL_CONTEXT_TIERS": {
                "fixture": {"beta-2": ["default", "long_context"]}, "python": {"beta-2": ["default"]}},
        })
        self.assertEqual(report["provenance"]["status"], "unverified")

    def test_documented_auto_tier_omission_is_not_backend_catalog_drift(self):
        self.baseline["roster"]["auto"] = []
        self.write_fallback()
        self.adr.write_text(self.adr.read_text() +
                            "\n`auto` is model-dependent; its context tiers remain unpopulated.\n")
        self.capture.responses["sdk"]["models"].append(
            inventory.InventoryCommand.model("auto", supportedReasoningEfforts=None, billing=None))
        result = self.audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "clean")
        self.assertEqual(report["drift_kind"], "none")
        self.assertEqual(report["observed"]["auto"]["context_tiers"], ["default"])
        self.assertEqual(report["documented_differences"], {
            "auto": {"context_tiers": {"fixture": [], "observed": ["default"]}},
        })

    def test_missing_source_and_environment_gate_before_capture(self):
        for path, recovery in ((self.fixture, "--source"), (self.python / ".venv/bin/python", ".venv")):
            with self.subTest(path=path):
                saved = path.read_bytes()
                link = path.is_symlink()
                path.unlink()
                result = self.audit()
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(recovery, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertFalse(self.capture.calls.exists())
                if link:
                    path.symlink_to(sys.executable)
                else:
                    path.write_bytes(saved)

    def test_authentication_and_capture_failures_gate_without_a_report_or_edits(self):
        original = json.dumps(self.capture.responses)
        for case in ("authentication", "listing"):
            with self.subTest(case=case):
                self.capture.responses = json.loads(original)
                if case == "authentication":
                    self.capture.responses["sdk"]["auth"]["isAuthenticated"] = False
                else:
                    self.capture.responses["sdk"]["failure"] = "models.list"
                result = self.audit()
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("gate:", result.stderr)
                self.assertIn("sign in" if case == "authentication" else "authenticated pinned CLI", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("credential-canary", result.stderr)

    def repair(self, *args):
        self.capture.fixture.write_text(json.dumps(self.capture.responses))
        return subprocess.run(
            [sys.executable, str(self.install / "scripts/audit.py"),
             "repair", "--source", str(self.source), *args],
            env={**self.capture.env, "PYTHONDONTWRITEBYTECODE": "1"},
            cwd=self.root, capture_output=True, text=True, timeout=15,
        )

    def test_roster_only_plan_apply_and_repeat_preserve_unrelated_source_and_config(self):
        self.baseline["roster"]["saved-1"] = ["low"]
        self.baseline["unrelated"] = {"keep": True}
        self.write_fallback()
        self.adr.write_text(self.adr.read_text() +
                            "\nRetain compatibility rows for saved Config, not entitlement.\n")
        self.config.write_text(self.config.read_text() +
                               '\n# existing local edit\nLOCAL_SETTING = "preserved"\n')
        self.config.write_text(self.config.read_text().replace(
            "'saved-1':", "\n    # saved local explanation\n    'saved-1':"))
        self.capture.responses["sdk"]["models"][0]["supportedReasoningEfforts"] = ["low", "high"]
        before = self.snapshot()
        plan = self.repair()
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(json.loads(plan.stdout)["status"], "planned")
        result = self.repair("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "repaired")
        self.assertIsNone(report["config"])
        self.assertEqual(report["retained_rows"], ["saved-1"])
        changed = {path for path, data in self.snapshot().items() if before.get(path) != data}
        self.assertEqual(changed, {
            "git-loopy/conformance/model-roster.json",
            "git-loopy/python/git_loopy/config.py",
            "docs/adr/0019-roster-derived-from-the-pinned-harness.md",
        })
        fixture = json.loads(self.fixture.read_text())
        self.assertEqual(fixture["roster"], {"beta-2": ["low", "high"], "saved-1": ["low"]})
        self.assertEqual(fixture["unrelated"], {"keep": True})
        self.assertIn('"unrelated": {"keep": true}', self.fixture.read_text())
        self.assertEqual((fixture["schema_version"], fixture["contract_version"]), (5, "1.18"))
        self.assertIn('# existing local edit\nLOCAL_SETTING = "preserved"', self.config.read_text())
        self.assertIn("# saved local explanation", self.config.read_text())
        audit = self.audit()
        self.assertEqual(json.loads(audit.stdout)["status"], "clean", audit.stderr)
        after = self.snapshot()
        repeated = self.repair("--apply")
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertEqual(json.loads(repeated.stdout)["changes"], [])
        self.assertEqual(self.snapshot(), after)
        self.assertEqual(self.capture.capture_counts(), {"copilot-cli": 0, "sdk": 4})

    def config_reader(self):
        # Recorded public configcmd.run_get contract. A separate opt-in example
        # below exercises the same command with the actual adjacent source.
        (self.config.parent / "configcmd.py").write_text(
            """import os, tomllib
from pathlib import Path
def run_get(key, *, repo_root, env, out, err):
    if env.get('FIXTURE_READER_FAIL') and 'new-3' in (Path(__file__).parent / 'config.py').read_text():
        return 1
    global_ = Path(env['XDG_CONFIG_HOME']) / 'git-loopy/config.toml'
    project = repo_root / 'git-loopy/config.toml' if repo_root else None
    tables = [tomllib.loads(p.read_text()) if p and p.exists() else {} for p in (global_, project)]
    if env.get('FIXTURE_AFTER_WRITE') and tables[1].get('model') == 'new-3':
        with project.open('a') as target:
            target.write('# concurrent Config edit\\n')
    if key.startswith('task-type:'):
        kind = key.split(':')[1]
        pair, tier = {'model': 'beta-2', 'effort': 'none'}, 'built-in default'
        for table, scope in zip(tables, ('global', 'project')):
            if kind in table.get('routing', {}):
                pair, tier = table['routing'][kind], scope
        out(f"{pair['model']} @ {pair['effort']} ({tier})")
    else:
        value = env.get('GIT_LOOPY_' + key.upper())
        if value is None:
            fallback = {'model': 'beta-2', 'reasoning_effort': 'max', 'context_tier': 'default'}[key]
            if key == 'reasoning_effort' and any('model' in t for t in tables):
                fallback = ''
            value = next((t[key] for t in reversed(tables) if key in t), fallback)
        out(str(value))
    return 0
"""
        )
        self.capture.env.update(
            XDG_CONFIG_HOME=str(self.root / "xdg"),
            NPM_CONFIG_REGISTRY="https://packagefeedproxy.microsoft.io/npm/",
            UV_DEFAULT_INDEX="https://packagefeedproxy.microsoft.io/pypi/simple/",
            PIP_INDEX_URL="https://packagefeedproxy.microsoft.io/pypi/simple/",
        )
        global_ = self.root / "xdg/git-loopy/config.toml"
        global_.parent.mkdir(parents=True)
        return global_

    def test_one_config_scope_preserves_comments_policy_routes_and_explains_effective_override(self):
        global_ = self.config_reader()
        project = self.source / "git-loopy/config.toml"
        initial = ('# local note\nmodel = "beta-2" # keep comment\nreasoning_effort = "none"\n'
                   'context_tier = "default"\nroute_policy = "static"\n'
                   '\n[routing]\nreview = { model = "beta-2", effort = "none" }\n'
                   '\n[unrelated]\nkeep = true\ndate = 2026-01-02\n')
        for scope in ("project", "global"):
            with self.subTest(scope=scope):
                project.write_text(initial)
                global_.write_text(initial)
                target, other = (project, global_) if scope == "project" else (global_, project)
                target.chmod(0o640)
                self.capture.env["GIT_LOOPY_REASONING_EFFORT"] = "none"
                result = self.repair("--apply", "--scope", scope, "--project", str(self.source),
                                     "--set", "reasoning_effort=high",
                                     "--route", "implementation=beta-2,high")
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["config"]["path"], str(target))
                self.assertEqual(report["config"]["persisted"]["reasoning_effort"], "high")
                self.assertEqual(report["config"]["effective"]["reasoning_effort"], "none")
                self.assertIn("GIT_LOOPY_REASONING_EFFORT", report["config"]["overrides"])
                self.assertEqual(other.read_text(), initial)
                self.assertEqual(target.stat().st_mode & 0o777, 0o640)
                self.assertIn('# local note\nmodel = "beta-2" # keep comment', target.read_text())
                data = tomllib.loads(target.read_text())
                self.assertEqual(data["route_policy"], "static")
                self.assertEqual(data["routing"]["review"], {"model": "beta-2", "effort": "none"})
                self.assertEqual(data["routing"]["implementation"], {"model": "beta-2", "effort": "high"})
                self.assertTrue(data["unrelated"]["keep"])
                self.assertEqual(str(data["unrelated"]["date"]), "2026-01-02")
                before = target.read_bytes()
                repeat = self.repair("--apply", "--scope", scope, "--project", str(self.source),
                                     "--set", "reasoning_effort=high",
                                     "--route", "implementation=beta-2,high")
                self.assertEqual(repeat.returncode, 0, repeat.stderr)
                self.assertEqual(json.loads(repeat.stdout)["changes"], [])
                self.assertEqual(target.read_bytes(), before)

    def test_scope_and_unsupported_values_gate_without_any_source_or_config_write(self):
        global_ = self.config_reader()
        global_.write_text('model = "beta-2"\nreasoning_effort = "none"\ncontext_tier = "default"\n')
        (self.source / "git-loopy/config.toml").write_text(global_.read_text())
        before, global_before = self.snapshot(), global_.read_bytes()
        for arguments, reason in (
            (("--set", "model=beta-2"), "scope"),
            (("--scope", "project", "--project", str(self.source), "--set", "model=unknown"), "model"),
            (("--scope", "project", "--project", str(self.source), "--set", "reasoning_effort=low"), "effort"),
        ):
            with self.subTest(arguments=arguments):
                result = self.repair("--apply", *arguments)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(reason, result.stderr)
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(global_.read_bytes(), global_before)

    def test_explicit_model_without_saved_effort_does_not_inherit_the_pure_default_effort(self):
        global_ = self.config_reader()
        project = self.source / "git-loopy/config.toml"
        project.unlink()
        self.capture.responses["sdk"]["models"][0]["supportedReasoningEfforts"] = ["low"]
        for scope, target in (("project", project), ("global", global_)):
            with self.subTest(scope=scope):
                result = self.repair("--apply", "--scope", scope, "--project", str(self.source),
                                     "--set", "model=beta-2")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(tomllib.loads(target.read_text()), {"model": "beta-2"})
                self.assertEqual(json.loads(result.stdout)["config"]["effective"]["reasoning_effort"], "")
                target.unlink()

    def test_failed_repair_verification_rolls_back_without_config_write(self):
        global_ = self.config_reader()
        global_.write_text('model = "beta-2"\nreasoning_effort = "none"\ncontext_tier = "default"\n')
        (self.source / "git-loopy/config.toml").write_text(global_.read_text())
        self.capture.responses["sdk"]["models"].append(inventory.InventoryCommand.model("new-3"))
        self.capture.env["FIXTURE_READER_FAIL"] = "1"
        before = self.snapshot()
        result = self.repair("--apply", "--scope", "project", "--project", str(self.source),
                             "--set", "model=new-3")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("restored this run", result.stderr)
        self.assertIn("Config not written", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_concurrent_source_edit_during_capture_is_preserved_and_prevents_all_writes(self):
        client = self.root / "copilot/__init__.py"
        client.write_text(client.read_text().replace(
            "data = self.record(method)",
            "data = self.record(method)\n"
            "        if method == 'models.list':\n"
            f"            with Path({str(self.config)!r}).open('a') as target:\n"
            "                target.write('\\n# concurrent human edit\\n')"))
        before = self.snapshot()
        result = self.repair("--apply")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("concurrent edit", result.stderr)
        after = self.snapshot()
        self.assertEqual(after.pop("git-loopy/python/git_loopy/config.py"),
                         before.pop("git-loopy/python/git_loopy/config.py") +
                         b"\n# concurrent human edit\n")
        self.assertEqual(after, before)

    def test_concurrent_config_edit_during_final_readback_is_reported_as_partial_not_overwritten(self):
        global_ = self.config_reader()
        global_.write_text('model = "beta-2"\nreasoning_effort = "none"\ncontext_tier = "default"\n')
        project = self.source / "git-loopy/config.toml"
        project.write_text(global_.read_text())
        self.capture.responses["sdk"]["models"].append(inventory.InventoryCommand.model("new-3"))
        self.capture.env["FIXTURE_AFTER_WRITE"] = "1"
        source_before = self.fixture.read_bytes()
        result = self.repair("--apply", "--scope", "project", "--project", str(self.source),
                             "--set", "model=new-3")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("remaining partial state", result.stderr)
        self.assertIn(str(project), result.stderr)
        self.assertIn("# concurrent Config edit", project.read_text())
        self.assertEqual(self.fixture.read_bytes(), source_before)

    @unittest.skipUnless(os.environ.get("MODEL_ROSTER_REAL_SOURCE"), "optional read-only adjacent-source contract")
    def test_actual_source_reader_observes_repaired_roster_and_scope_override(self):
        actual = Path(os.environ["MODEL_ROSTER_REAL_SOURCE"])
        shutil.copytree(actual / "git-loopy/python/git_loopy", self.config.parent,
                        dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(actual / "git-loopy/conformance/model-roster.json", self.fixture)
        shutil.copy2(actual / "docs/adr/0019-roster-derived-from-the-pinned-harness.md", self.adr)
        self.capture.env["XDG_CONFIG_HOME"] = str(self.root / "xdg")
        self.capture.env["GIT_LOOPY_REASONING_EFFORT"] = "none"
        project = self.source / "git-loopy/config.toml"
        global_ = self.root / "xdg/git-loopy/config.toml"
        global_.parent.mkdir(parents=True)
        initial = ('model = "beta-2"\nreasoning_effort = "none"\n'
                   'context_tier = "default"\nroute_policy = "static"\n')
        for scope in ("project", "global"):
            with self.subTest(scope=scope):
                project.write_text(initial)
                global_.write_text(initial)
                arguments = ("--apply", "--scope", scope, "--project", str(self.source),
                             "--set", "reasoning_effort=high", "--route", "implementation=beta-2,high")
                result = self.repair(*arguments)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["config"]["persisted"]["reasoning_effort"], "high")
                self.assertEqual(report["config"]["effective"]["reasoning_effort"], "none")
                self.assertIn("routing suppressed run-wide",
                              report["config"]["effective"]["task-type:implementation"])
                other = global_ if scope == "project" else project
                self.assertEqual(other.read_text(), initial)
                repeated = self.repair(*arguments)
                self.assertEqual(repeated.returncode, 0, repeated.stderr)
                self.assertEqual(json.loads(repeated.stdout)["changes"], [])
        project.unlink()
        global_.unlink()
        self.capture.env.pop("GIT_LOOPY_REASONING_EFFORT")
        self.capture.responses["sdk"]["models"][0]["supportedReasoningEfforts"] = ["low"]
        result = self.repair("--apply", "--scope", "project", "--project", str(self.source),
                             "--set", "model=beta-2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(tomllib.loads(project.read_text()), {"model": "beta-2"})
        self.assertEqual(json.loads(result.stdout)["config"]["effective"]["reasoning_effort"], "")


if __name__ == "__main__":
    unittest.main()
