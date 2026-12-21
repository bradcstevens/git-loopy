#!/usr/bin/env python3
"""Offline checks for the pinned retrospective and its Copilot adaptations."""

import hashlib
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RetroTests(unittest.TestCase):
    def test_catalog_documents_user_invocation_and_copilot_sources(self):
        docs_dir = ROOT / "docs/skills" if (ROOT / "docs/skills/retro.md").is_file() else ROOT / "docs"
        docs = (docs_dir / "retro.md").read_text(encoding="utf-8")
        for required in (
            "npx skills add bradcstevens/git-loopy-skills --skill=retro",
            "[Source](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/retro)",
            "## What it does",
            "## When to reach for it",
            "## Where the findings land",
            "## Common questions",
            "## It's working if",
            "## Where it fits",
            "~/.copilot/session-state/<id>/events.jsonl",
            "/chronicle",
            "COPILOT_HOME",
            "~/.copilot/copilot-instructions.md",
            "~/.copilot/instructions/",
            ".github/copilot-instructions.md",
            "[writing-for-agents](./writing-for-agents.md)",
            "Nothing changes until you pick a candidate.",
        ):
            with self.subTest(required=required):
                self.assertIn(required, docs)
        self.assertTrue(
            "[/ask](../skills/ask/SKILL.md)" in docs
            or "[/ask](../../skills/ask/SKILL.md)" in docs
        )
        for stale in ("CLAUDE.md", "~/.claude", "https://aihero.dev/skills-", "\u2014"):
            with self.subTest(stale=stale):
                self.assertNotIn(stale, docs)
        combined = (ROOT / "docs/skills/README.md").is_file()
        readme_path = ROOT / "docs/skills/README.md" if combined else ROOT / "README.md"
        readme = readme_path.read_text(encoding="utf-8")
        expected_link = "./retro.md" if combined else "docs/retro.md"
        self.assertIn(
            f"| [retro]({expected_link}) | `/retro` | Conduct a retrospective on a coding session. |",
            readme,
        )

    def test_copilot_adaptations_preserve_the_pinned_retrospective(self):
        text = (ROOT / "skills/retro/SKILL.md").read_text(encoding="utf-8")
        adaptations = (
            (
                "1. Read and follow the packaged style guide in [references/writing-for-agents/procedure.md](./references/writing-for-agents/procedure.md) (with [SKILL-MECHANICS.md](./references/writing-for-agents/SKILL-MECHANICS.md)), or Call the Skill tool with `writing-for-agents` when installed separately, for the style guide to steering files; do not require or install `/writing-for-agents`.",
                "1. Call the Skill tool with `writing-for-agents` for the writing style guide.",
            ),
            (
                "2. Read the selected session's primary sources: Copilot's `events.jsonl` under\n"
                "   `${COPILOT_HOME:-$HOME/.copilot}/session-state/<id>/` and `/chronicle`.\n"
                "   Default to the current session's runtime ID, not the newest log. Ask for the\n"
                "   ID or log if you cannot resolve or read it; do not substitute another session.",
                "2. Read the primary sources for the session the user specifies. "
                "This may mean searching through session logs on this machine. "
                "If the user doesn't specify a session, default to the current one.",
            ),
            (
                "- **Steering files**: move mechanical rules to checks and judgment to standards.\n"
                "  Check large repo `AGENTS.md` or `.github/copilot-instructions.md` files, or global\n"
                "  `~/.copilot/copilot-instructions.md` and `~/.copilot/instructions/`.",
                "- **Global AGENTS.md**: are there any steering instructions that "
                "should be moved to coding standards (or automated checks) "
                "instead? _Use when_ the AGENTS.md file is particularly large - "
                "in the repo OR the user's global scope.",
            ),
            (
                "Inspect the files that exist in the repo; not every project has all of them:",
                "You have access to several files in the repo:",
            ),
            (
                "- `AGENTS.md` / `.github/copilot-instructions.md`:",
                "- `CLAUDE.md`/`AGENTS.md`:",
            ),
        )
        for local, upstream in adaptations:
            with self.subTest(adaptation=local):
                self.assertEqual(text.count(local), 1)
                text = text.replace(local, upstream, 1)
        text = re.sub(r"^(model|effort|context):[^\n]*\n", "", text, flags=re.M)
        text = text.rstrip("\n") + "\n"
        # bradcstevens/mattpocock-skills@49dd158d1076134a641b33efb035946536778336.
        self.assertEqual(
            hashlib.sha256(text.encode()).hexdigest(),
            "33fbc28568e3146f20fd908b12998bc0ab30aa4f4c87288199a40793efa94696",
        )
        metadata = (ROOT / "skills/retro/agents/openai.yaml").read_bytes()
        self.assertEqual(
            hashlib.sha256(metadata).hexdigest(),
            "cb6fb9d7e6b4be5975f41f6def1dd00a1255bad5d9b02696b124c924a8b8745c",
        )
        writing = (ROOT / "skills/writing-for-agents/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("disable-model-invocation: true", writing)
        policy = (ROOT / "skills/writing-for-agents/agents/openai.yaml").read_text(encoding="utf-8")
        self.assertNotIn("allow_implicit_invocation: false", policy)

    def test_retrospective_ends_with_candidates_without_routing(self):
        text = (ROOT / "skills/retro/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Present these candidates to the user, in order of severity.", text)
        self.assertNotIn('Skill tool with "next"', text)


if __name__ == "__main__":
    unittest.main()
