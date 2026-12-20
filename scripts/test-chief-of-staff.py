#!/usr/bin/env python3
"""Offline contract for the chief-of-staff coordinator."""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ChiefOfStaffTests(unittest.TestCase):
    def test_user_invoked_coordinator_delegates_and_retains_dated_sources(self):
        skill = ROOT / "skills/chief-of-staff"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = text.split("---", 2)[1]
        self.assertIn("\ndisable-model-invocation: true\n", frontmatter)
        metadata = (skill / "agents/openai.yaml").read_text(encoding="utf-8")
        self.assertIn("  allow_implicit_invocation: false\n", metadata)
        for instruction in (
            "background subagent started with a fresh context window",
            "**context pointers**",
            "agree a location with the user before the first write",
            "`index.md` lists every page",
            "Date every claim",
            "cite the commit",
            "read `index.md` and the pages it points to",
            "Every change to your own setup and tools starts as an offer.",
        ):
            with self.subTest(instruction=instruction):
                self.assertIn(instruction, text)

    def test_procedure_pointers_resolve_and_retro_keeps_the_selected_session(self):
        skill = ROOT / "skills/chief-of-staff"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        for pointer in re.findall(r"`(\.\./[^`]+/SKILL\.md)`", text):
            with self.subTest(pointer=pointer):
                self.assertTrue((skill / pointer).is_file())
        self.assertIn("selected subagent's session ID", text)
        self.assertIn("a task-agent ID alone is not a session ID", text)
        self.assertIn("follow **After friction** before changing the environment", text)

    def test_catalog_matches_the_coordinator_and_wiki_contract(self):
        docs_dir = ROOT / "docs/skills" if (ROOT / "docs/skills/chief-of-staff.md").is_file() else ROOT / "docs"
        docs = (docs_dir / "chief-of-staff.md").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^## (.+)$", docs, re.MULTILINE), [
            "What it does",
            "When to reach for it",
            "How it works",
            "Where it fits",
        ])
        self.assertIn("--skill=chief-of-staff", docs)
        self.assertIn("user-invoked, not automatically selected", docs)
        self.assertIn("`index.md`", docs)
        self.assertIn("repository and commit", docs)
        self.assertIn("remain offers until you accept", docs)
        self.assertNotIn('`mode: "background"`', docs)


if __name__ == "__main__":
    unittest.main()
