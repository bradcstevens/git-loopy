#!/usr/bin/env python3
"""Offline public-command examples for an independently installed roster audit."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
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
        self.adr.write_text("# Roster provenance\n\n## Upgrade record: fixture\n\n"
                            'Captured CLI `4.5.6` from authenticated `models.list`.\n')
        (self.source / "git-loopy/config.toml").write_text('model = "untouched"\n')
        (self.python / "uv.lock").write_text("# must not be synced or edited\n")
        self.write_fallback()

    def write_fallback(self):
        self.fixture.write_text(json.dumps(self.baseline))
        self.config.write_text(
            f'MODEL_ROSTER_CLI_VERSION = {self.baseline["cli_version"]!r}\n'
            f'MODEL_REASONING_EFFORTS: dict[str, frozenset[str]] = '
            f'{ {k: frozenset(v) for k, v in self.baseline["roster"].items()}!r}\n'
            f'MODEL_CONTEXT_TIERS = '
            f'{ {k: frozenset(v) for k, v in self.baseline["context_tiers"].items()}!r}\n'
        )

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


if __name__ == "__main__":
    unittest.main()
