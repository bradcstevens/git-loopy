#!/usr/bin/env python3
"""Offline checks for the control-loop example and iteration handoff."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/design-control-loop"
BUN = shutil.which("bun")


class ExamplePointers(unittest.TestCase):
    def test_example_reaches_bundled_templates(self):
        source = SKILL / "references/example-skill.md"
        text = source.read_text()
        targets = re.findall(r"\]\(([^)]+)\)", text)
        self.assertTrue(targets)
        for target in targets:
            with self.subTest(target=target):
                self.assertTrue((source.parent / target).is_file())
        self.assertIn("generated skill's response template", text)
        self.assertIn("`references/response-template.md`", text)


@unittest.skipUnless(BUN, "bun is required for the bundled TypeScript helper")
class IterationHandoff(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix=".control-loop-check-", dir=ROOT)
        self.addCleanup(self.directory.cleanup)
        self.fixture = Path(self.directory.name)
        self.memory = self.fixture / "memory.md"
        self.memory.write_text("Preserve the public interface.\n")
        # The bash shim also isolates the old helper's login-shell invocation.
        stub = f"#!{sys.executable}\n" + """import json, shlex, sys
args = shlex.split(sys.argv[-1])[1:] if sys.argv[0].endswith('/bash') else sys.argv[1:]
path = next(arg for arg in args if arg.startswith('repos/'))
if path.endswith('/comments'):
    kind = 'review' if '/pulls/' in path else 'issue'
    pages = [[{'id': n, 'body': f'{kind} page {n}', 'user': {'login': 'maintainer'}}]
             for n in (1, 2)]
    print(json.dumps(pages) if '--slurp' in args else '\\n'.join(map(json.dumps, pages)))
else:
    print(json.dumps({'number': 7, 'title': 'Fixture PR', 'state': 'open',
                      'body': 'Fixture body', 'base': {'ref': 'main'}, 'head': {'ref': 'agent'}}))
"""
        for name in ("gh", "bash"):
            executable = self.fixture / name
            executable.write_text(stub)
            executable.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{self.fixture}{os.pathsep}{os.environ['PATH']}",
            "GH_CONFIG_DIR": str(self.fixture / "gh-config"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def run_helper(self, command, *args):
        return subprocess.run(
            [BUN, str(SKILL / "references/agent-iteration.ts"),
             "--command", command, "--workflow", "fixture-loop",
             "--memory", str(self.memory), *args],
            cwd=self.fixture, env=self.env, capture_output=True, text=True, timeout=10,
        )

    def test_iteration_keeps_all_comment_pages_and_standing_feedback(self):
        result = self.run_helper(
            "prompt", "--repo", "fixture/repo", "--pr-number", "7",
            "--comment-body", "/iterate Keep changes small",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("# Iteration Request\n\nKeep changes small", result.stdout)
        self.assertIn("Preserve the public interface.", result.stdout)
        for kind in ("issue", "review"):
            for page in (1, 2):
                self.assertIn(f"{kind} page {page}", result.stdout)

    def test_footer_routes_iteration_to_the_originating_workflow(self):
        result = self.run_helper("footer")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            f"<!-- git-loopy-agent:workflow=fixture-loop;memory={self.memory};version=1 -->",
            result.stdout,
        )


if __name__ == "__main__":
    unittest.main()
