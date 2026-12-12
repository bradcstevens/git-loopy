#!/usr/bin/env python3
"""Offline portable/detached handoff checks; no Copilot process is launched."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class HandoffTests(unittest.TestCase):
    def test_portable_and_detached_have_distinct_completion_criteria(self):
        portable = (ROOT / "skills/handoff/SKILL.md").read_text()
        detached = (ROOT / "skills/ghcp-handoff/SKILL.md").read_text()
        for text in (portable, detached):
            self.assertIn("disable-model-invocation: true", text)
            self.assertIn("suggested skills", text)
            self.assertIn("Redact", text)
        self.assertIn("file exists", portable)
        self.assertIn("human takes it", portable)
        self.assertIn('mode: "async", detach: true', detached)
        self.assertIn("Verify startup", detached)
        self.assertIn("already exited", detached)
        self.assertIn("runtime", detached)
        self.assertNotIn("handoff.sh", portable + detached)
        self.assertFalse((ROOT / "skills/to-handoff").exists())

    def test_documented_launch_preserves_summary_as_one_literal_argument(self):
        text = (ROOT / "skills/ghcp-handoff/SKILL.md").read_text()
        command = re.search(r"```bash\n(.*?)\n```", text, re.S).group(1)
        with tempfile.TemporaryDirectory(prefix="skill-handoff-") as fixture:
            summary = Path(fixture) / "summary with spaces.txt"
            content = "/implement owner/repo#42\nKeep the runner's `$HOME` literal; $(exit 19)."
            summary.write_text(content)
            # Replace only the executable with a recorder. This checks shell
            # argument transport, not a harness launch or permission grant.
            command = command.replace("copilot ", 'python3 -c \'import json,sys; print(json.dumps(sys.argv[1:]))\' ', 1)
            command = command.replace("<summary file>", str(summary))
            result = subprocess.run(
                ["bash", "-c", command], cwd=ROOT, env=os.environ.copy(),
                capture_output=True, text=True, check=True,
            )
            args = json.loads(result.stdout)
            self.assertEqual(len([arg for arg in args if arg.startswith("--prompt=")]), 1)
            self.assertIn("--prompt=" + content, args)
            self.assertIn("--no-ask-user", args)

    def test_docs_and_next_use_the_live_skill_names(self):
        next_text = (ROOT / "skills/next/SKILL.md").read_text()
        self.assertIn("`/handoff` (HITL)", next_text)
        self.assertIn("`/ghcp-handoff` (HITL)", next_text)
        self.assertNotIn("/to-handoff", next_text)
        for name in ("handoff", "ghcp-handoff"):
            self.assertTrue((ROOT / "docs" / f"{name}.md").is_file())
        archive = (ROOT / "docs/to-handoff.md").read_text()
        self.assertTrue(archive.startswith("> **Archived.**"))
        self.assertIn("[`/handoff`](./handoff.md)", archive)


if __name__ == "__main__":
    unittest.main()
