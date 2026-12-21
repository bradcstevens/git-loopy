#!/usr/bin/env python3
"""Exercise the skill linter and README generator against disposable repositories."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parent
LINTER = SCRIPTS / "lint-skills.rb"
HEADER = "model: gpt-6.1-sol\neffort: low\ncontext: 272K\n"


class SkillLintTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=SCRIPTS.parent)
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name) / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", self.repo], check=True)

    def write(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def skill(self, directory, body="", fields="", description="description: Finds the next task.\n"):
        return self.write(
            f"skills/{directory}/SKILL.md",
            f"---\nname: {Path(directory).name}\n{description}{HEADER}{fields}---\n{body}",
        )

    def lint(self, repo=None):
        return subprocess.run(
            ["ruby", LINTER, "--repo", repo or self.repo],
            capture_output=True, text=True, check=False,
        )

    def test_inventory_and_folded_yaml(self):
        self.skill(
            "bundle/nested",
            description="description: >-\n  Finds the next\n  useful task.\n",
            fields="metadata:\n  audience: maintainers\nallowed-tools: Read Bash(git:*)\n",
        )
        self.skill("réviser")
        self.write(".gitignore", "skills/private/\n")
        self.write("skills/private/SKILL.md", "not a skill")

        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 skill(s) linted", result.stdout)

    def test_invalid_filenames_and_yaml_are_independent_errors(self):
        self.skill("lowercase").rename(self.repo / "skills/lowercase/skill.md")
        self.write("skills/malformed/SKILL.md", "---\nname: [malformed\n---\n")
        self.skill("duplicate", fields="name: duplicate\n")
        self.skill("yaml-merge", fields="<<: {unexpected: present}\n")
        self.skill("unclosed").write_text("---\nname: unclosed\n", encoding="utf-8")

        result = self.lint()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("skills/lowercase/skill.md:1: error [spec/filename]", result.stderr)
        for skill in ("malformed", "duplicate", "unclosed"):
            self.assertRegex(result.stderr, rf"skills/{skill}/SKILL.md:\d+: error \[spec/frontmatter\]")
        self.assertIn("skills/yaml-merge/SKILL.md:7: error [repo/frontmatter-data]", result.stderr)

    def test_spec_and_copilot_violations_identify_fields(self):
        self.write(
            "skills/wrong-folder/SKILL.md",
            "---\nname: wrong--name\ndescription: [not, a, string]\n"
            "model: auto\neffort: ludicrous\ncompatibility: " + "x" * 501
            + "\nmetadata: {owners: [someone]}\nunrecognized: true\n---\n",
        )
        self.write("skills/name-mismatch/SKILL.md", "---\nname: different\n"
                   "description: Uses valid YAML.\n" + HEADER + "---\n")

        result = self.lint()
        self.assertEqual(result.returncode, 1, result.stderr)
        for line, rule in (
            (2, "spec/name"), (3, "spec/description"), (5, "copilot/effort"),
            (6, "spec/compatibility"), (7, "spec/metadata"), (8, "repo/header-field"),
        ):
            self.assertIn(f"skills/wrong-folder/SKILL.md:{line}: error [{rule}]", result.stderr)
        self.assertIn("skills/name-mismatch/SKILL.md:2: error [spec/name]", result.stderr)
        self.assertNotIn("copilot/context", result.stderr)

    def test_upstream_attribution_metadata_is_preserved_and_validated(self):
        skill = self.skill(
            "pr", fields="metadata:\n  credits:\n    author: Dex Horthy\n"
            "    skill: show-me\n    organisation: Humanlayer\n"
            "    url: https://example.test/credits\n",
        )
        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stderr)
        skill.write_text(
            skill.read_text(encoding="utf-8").replace(
                "author: Dex Horthy", "author: [not, a, string]",
            ), encoding="utf-8",
        )
        result = self.lint()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("[spec/metadata]", result.stderr)

    def test_projected_header_variants_preserve_missing_field_checks(self):
        skill = self.skill("projected")
        original = skill.read_text(encoding="utf-8")
        for header in (
            "model: auto\neffort: low\n",
            "model: gpt-6.1-sol\neffort: null\ncontext: 1M\n",
            "model: auto\neffort: null\n",
        ):
            with self.subTest(header=header):
                skill.write_text(original.replace(HEADER, header), encoding="utf-8")
                result = self.lint()
                self.assertEqual(result.returncode, 0, result.stderr)
        for header, rule in (
            ("model: auto\n", "effort"),
            ("model: gpt-6.1-sol\neffort: low\n", "context"),
            ("model: auto\neffort: low\ncontext: null\n", "context"),
        ):
            with self.subTest(header=header):
                skill.write_text(original.replace(HEADER, header), encoding="utf-8")
                result = self.lint()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"[copilot/{rule}]", result.stderr)

    def test_local_links_and_images_not_examples_or_remote_urls(self):
        self.skill(
            "links",
            "[Start](<references/Start Here.md#opening>) and "
            "[Escapes](references/notes%23draft.md?view=1).\n"
            "![Diagram][icon] and [outside](https://example.test/no-fetch).\n"
            "[icon]: assets/icon.png\n\n"
            "[With title](references/(draft).md \"Review draft\").\n\n"
            "`[inline sample](absent.md)` and \\[escaped](absent.md)\n\n"
            "    [indented sample](absent.md)\n\n"
            "> ```md\n> [quoted sample](absent.md)\n> ```\n\n"
            "~~~md\n<!-- [fenced sample](absent.md)\n~~~\n\n"
            "<!-- [hidden](absent.md) -->\n"
            "The code `<!--` does not hide [this link](references/(draft).md).\n",
        )
        for path in ("references/Start Here.md", "references/notes#draft.md",
                     "references/(draft).md", "assets/icon.png"):
            self.write(f"skills/links/{path}", "")

        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.repo / "skills/links/references/Start Here.md").unlink()
        (self.repo / "skills/links/references/(draft).md").unlink()
        (self.repo / "skills/links/assets/icon.png").unlink()
        result = self.lint()
        self.assertEqual(result.returncode, 1, result.stderr)
        for line in (8, 10, 12, 27):
            self.assertIn(f"SKILL.md:{line}: error [repo/reference-missing]", result.stderr)

    def test_missing_ignored_and_escaping_resources_block(self):
        self.skill(
            "links",
            "[Missing](references/missing.md)\n"
            "![Ignored](references/generated.png)\n"
            "[Mixed](references\\image.png)\n"
            "[Absolute](/absolute.md)\n"
            "[Traversal](%2e%2e/%2e%2e/README.md)\n"
            "[Symlink](references/escape.md)\n"
            "[Dangling](references/dangling.md)\n",
        )
        self.write("README.md", "Not bundled with the skill")
        self.write(".gitignore", "generated.png\n")
        refs = self.write("skills/links/references/generated.png", "").parent
        (refs / "escape.md").symlink_to(self.repo / "README.md")
        (refs / "dangling.md").symlink_to(refs / "never-created.md")

        result = self.lint()
        self.assertEqual(result.returncode, 1, result.stderr)
        for line, rule in (
            (8, "reference-missing"), (9, "reference-missing"),
            (10, "reference-path"), (11, "reference-path"), (12, "reference-escape"),
            (13, "reference-escape"), (14, "reference-missing"),
        ):
            self.assertIn(f"SKILL.md:{line}: error [repo/{rule}]", result.stderr)

    def test_link_title_on_next_line_does_not_hide_missing_target(self):
        for title in ('"Guide"', "'Guide'", "(Guide)"):
            with self.subTest(title=title):
                self.skill("links", f"[Guide](references/missing.md\n  {title})\n")
                result = self.lint()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("SKILL.md:8: error [repo/reference-missing]", result.stderr)

    def test_multiline_code_comment_marker_does_not_hide_following_link(self):
        examples = (
            ("`example\n<!--`\n\n[Guide](references/missing.md)\n", 11),
            ("`example\n    <!--` [Guide](references/missing.md)\n", 9),
        )
        for body, line in examples:
            with self.subTest(body=body):
                self.skill("links", body)
                result = self.lint()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"SKILL.md:{line}: error [repo/reference-missing]", result.stderr)

    def test_multiline_masking_preserves_real_comments_code_and_fences(self):
        examples = (
            "`example\n<!-- [Hidden](hidden.md)`\n",
            "<!-- `example\n[Hidden](hidden.md)\n` -->\n",
            "<!--\n```md\n[Hidden](hidden.md)\n```\n-->\n",
            "```md\n`example\n<!--\n[Hidden](hidden.md)\n```\n",
            "```md\n`unmatched\n[Hidden](hidden.md)\n```\n",
        )
        for example in examples:
            with self.subTest(example=example):
                body = example + "\n[Guide](references/missing.md) `\n"
                self.skill("links", body)
                result = self.lint()
                self.assertEqual(result.returncode, 1, result.stderr)
                line = 8 + example.count("\n") + 1
                self.assertIn(f"SKILL.md:{line}: error [repo/reference-missing]", result.stderr)
                self.assertEqual(result.stderr.count("error [repo/reference-missing]"), 1)
                target = self.write("skills/links/references/missing.md", "Guide")
                result = self.lint()
                self.assertEqual(result.returncode, 0, result.stderr)
                target.unlink()
        self.skill("links", "<!--\n[Hidden](hidden.md)\n-->")
        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_exceptions_approve_only_the_exact_source_and_target(self):
        self.skill("approved", "[Guide](../../docs/guide.md)\n")
        target = self.write("docs/guide.md", "Repo guide")
        self.write(
            "scripts/skill-link-exceptions.json",
            json.dumps({"skills/approved/SKILL.md": ["docs/guide.md"]}),
        )
        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stderr)

        self.skill("other", "[Guide](../../docs/guide.md)\n")
        target.unlink()
        result = self.lint()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("skills/approved/SKILL.md:8: error [repo/reference-missing]", result.stderr)
        self.assertIn("skills/other/SKILL.md:8: error [repo/reference-escape]", result.stderr)

    def test_authoring_warning_and_tool_failure_have_distinct_statuses(self):
        self.skill("long", "body\n" * 501)
        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("warning [guidance/body-length]", result.stderr)

        self.write("scripts/skill-link-exceptions.json", "not JSON")
        result = self.lint()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("error [tool/validation]", result.stderr)

    def test_readme_uses_parsed_descriptions_without_indexing_nested_skills(self):
        self.skill(
            "top", description="description: >-\n  Finds the next\n  useful task. More detail.\n",
            fields="disable-model-invocation: true\n",
        )
        self.skill("bundle/nested")
        self.write(".gitignore", "skills/private/\n")
        self.write("skills/private/SKILL.md", "not a skill")
        self.write("README.md", "<!-- skills:start -->\n<!-- skills:end -->\n")
        scripts = self.repo / "scripts"
        scripts.mkdir()
        for script in ("lint-skills.rb", "build-readme.mjs"):
            shutil.copyfile(SCRIPTS / script, scripts / script)
        command = ["node", scripts / "build-readme.mjs"]

        subprocess.run(command, check=True, capture_output=True, text=True)
        readme = (self.repo / "README.md").read_text(encoding="utf-8")
        self.assertIn("| top | `/top` | Finds the next useful task. |", readme)
        self.assertNotIn("| nested |", readme)
        self.assertNotIn("| private |", readme)
        subprocess.run([*command, "--check"], check=True, capture_output=True, text=True)

        # Combined layout (`docs/skills/README.md` present beside root `README.md`):
        # targets `docs/skills/README.md` with `./<skill>.md` links, leaves root
        # `README.md` untouched, fails `--check` on stale generated rows, and
        # refuses duplicate markers in root `README.md`.
        root_owned = "# git-loopy\n\nRoot Runner family front door.\n"
        self.write("README.md", root_owned)
        self.write("docs/skills/top.md", "# top\n")
        self.write("docs/skills/README.md", "# Skills\n\n<!-- skills:start -->\nstale\n<!-- skills:end -->\n")

        stale_check = subprocess.run([*command, "--check"], capture_output=True, text=True, check=False)
        self.assertEqual(stale_check.returncode, 1)
        self.assertIn("docs/skills/README.md skill index is out of date", stale_check.stderr)
        self.assertEqual((self.repo / "README.md").read_text(encoding="utf-8"), root_owned)

        subprocess.run(command, check=True, capture_output=True, text=True)
        self.assertEqual((self.repo / "README.md").read_text(encoding="utf-8"), root_owned)
        skills_readme = (self.repo / "docs/skills/README.md").read_text(encoding="utf-8")
        self.assertIn("| [top](./top.md) | `/top` | Finds the next useful task. |", skills_readme)
        subprocess.run([*command, "--check"], check=True, capture_output=True, text=True)

        self.write("README.md", root_owned + "\n<!-- skills:start -->\n<!-- skills:end -->\n")
        duplicate_markers = subprocess.run([*command, "--check"], capture_output=True, text=True, check=False)
        self.assertNotEqual(duplicate_markers.returncode, 0)
        self.assertIn("README.md must not carry", duplicate_markers.stderr)


if __name__ == "__main__":
    unittest.main()
