#!/usr/bin/env python3
"""Offline discovery and standalone command examples for the model family."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ModelFamilyCommands(unittest.TestCase):
    def test_acceptance_requires_explicit_prepared_readers_instead_of_reporting_skips_as_passes(self):
        env = {key: value for key, value in os.environ.items()
               if key not in {"MODEL_ROUTING_RUNTIME_SOURCE", "MODEL_ROSTER_REAL_SOURCE",
                              "MODEL_ROUTING_RUNTIME_PYTHON", "MODEL_ROUTING_COPILOT"}}
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/test-model-acceptance.py")],
            cwd=ROOT, env=env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("MODEL_ROUTING_RUNTIME_SOURCE", result.stderr)
        self.assertNotIn("OK", result.stdout + result.stderr)

    def test_discovery_exposes_only_the_three_public_operations(self):
        result = subprocess.run(
            ["bash", str(ROOT / "scripts/list-skills.sh")],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        names = {Path(line).parent.name for line in result.stdout.splitlines()}
        family = {name for name in names
                  if name.startswith("model-") or name in {"set-task-models", "sync-model-roster"}}
        self.assertEqual(family, {"model-roster", "model-scorecard", "model-routing"})

    def test_each_standalone_install_exposes_its_commands_without_starting_work(self):
        commands = {
            "model-roster": ("audit.py",),
            "model-scorecard": ("build.py", "score.py", "list_models.py", "sync_skill_headers.py", "profile_evidence.py"),
            "model-routing": ("research.py", "route.py", "apply.py", "prepare_refresh.py", "profile_evidence.py",
                              "reviewer.py", "validate_manifest.py", "sync_skill_headers.py"),
        }
        with tempfile.TemporaryDirectory(prefix=".model-install-", dir=ROOT) as directory:
            root = Path(directory)
            for name, entries in commands.items():
                with self.subTest(skill=name):
                    installed = root / name
                    shutil.copytree(ROOT / "skills" / name, installed)
                    before = {p.relative_to(installed): p.read_bytes()
                              for p in installed.rglob("*") if p.is_file()}
                    for entry in entries:
                        result = subprocess.run(
                            [sys.executable, "-B", str(installed / "scripts" / entry), "--help"],
                            cwd=root, capture_output=True, text=True,
                            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                        )
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        self.assertIn("usage:", result.stdout)
                    self.assertEqual(before, {p.relative_to(installed): p.read_bytes()
                                              for p in installed.rglob("*") if p.is_file()})
                    shutil.rmtree(installed)

    def test_bundle_command_detects_and_repairs_only_generated_copy_drift(self):
        with tempfile.TemporaryDirectory(prefix=".model-bundles-", dir=ROOT) as directory:
            root = Path(directory)
            for name in ("model-roster", "model-scorecard", "model-routing"):
                shutil.copytree(ROOT / "skills" / name, root / "skills" / name)
            script = root / "scripts/sync-model-inventory.py"
            script.parent.mkdir()
            shutil.copy2(ROOT / "scripts/sync-model-inventory.py", script)
            command = [sys.executable, "-B", str(script)]
            before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            self.assertEqual(subprocess.run([*command, "--check"], capture_output=True).returncode, 0)
            copy = root / "skills/model-routing/references/modes.md"
            copy.write_text("Stale generated copy.\n")
            check = subprocess.run([*command, "--check"], capture_output=True, text=True)
            self.assertEqual(check.returncode, 1)
            self.assertIn("skills/model-routing/references/modes.md", check.stdout)
            repair = subprocess.run([*command, "--write"], capture_output=True, text=True)
            self.assertEqual(repair.returncode, 0, repair.stdout + repair.stderr)
            self.assertEqual(before, {p.relative_to(root): p.read_bytes()
                                      for p in root.rglob("*") if p.is_file()})


if __name__ == "__main__":
    unittest.main()
