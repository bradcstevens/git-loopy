#!/usr/bin/env python3
"""Offline contract tests for the standalone routing decision guard and projection."""

import contextlib
import copy
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills/model-routing/scripts/validate_manifest.py"
SPEC = importlib.util.spec_from_file_location("model_decisions", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)
NOW = datetime(2026, 9, 10, 20, 0, tzinfo=timezone.utc)
OBSERVED = "2026-09-10T19:00:00Z"


def manifest():
    return {
        "schema_version": 1,
        "inventory": {
            "observed_at": OBSERVED,
            "source": "Test fixture: authenticated picker and capability observation",
            "builtin_agents": sorted(guard.BUILTINS),
            "models": {
                "fixture-model": {
                    "selectable": True,
                    "efforts": ["low", "high"],
                    "context_tiers": ["default", "long_context"],
                },
                "unavailable-model": {
                    "selectable": False, "efforts": [], "context_tiers": [],
                },
            },
        },
        "sources": {
            source: {
                "url": f"https://example.com/{source}",
                "accessed_at": OBSERVED,
                "status": "ok",
                "notes": "Synthetic test data, not research or a recommended model.",
            }
            for source in guard.SOURCE_IDS
        },
        "evidence": {
            "terminal": {
                "model": "fixture-model", "source": "aa",
                "kind": "evaluation", "lineage": "synthetic-terminal-experiment",
                "finding": "Synthetic measured component at high effort in a named harness.",
            },
            "repair": {
                "model": "fixture-model", "source": "benchlm",
                "kind": "evaluation", "lineage": "synthetic-repair-experiment",
                "finding": "Synthetic independent repair experiment, not a recommended model.",
            },
        },
        "coverage_gaps": {},
        "profiles": {
            "shared": {
                "model": "fixture-model", "effort": "high", "context": "default",
                "evidence": ["terminal", "repair"], "rationale": "Synthetic contract-test choice.",
                "confidence": "medium",
            },
        },
        "copilot": {role: "shared" for role in guard.BUILTINS},
        "git_loopy": {role: "shared" for role in guard.TASK_TYPES},
        "equivalence_groups": [sorted(group) for group in guard.SHARED_ROLES],
    }


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.data = manifest()

    def reject(self, message):
        with self.assertRaisesRegex(guard.InvalidManifest, message):
            guard.validate(self.data, NOW)

    def test_complete_manifest_and_no_mutation(self):
        before = copy.deepcopy(self.data)
        self.assertEqual(
            guard.validate(self.data, NOW),
            {"status": "valid", "profiles": 1, "copilot_builtins": 7, "cited_evaluations": 2,
             "git_loopy_task_types": 7},
        )
        self.assertEqual(before, self.data)

    def test_unavailable_selection(self):
        self.data["profiles"]["shared"]["model"] = "unavailable-model"
        self.reject("unavailable or unverified")

    def test_invented_model(self):
        self.data["profiles"]["shared"]["model"] = "guessed-alias"
        self.reject("unavailable or unverified")

    def test_auto_is_not_a_fixed_candidate(self):
        self.data["inventory"]["models"]["auto"] = {
            "selectable": True, "efforts": [], "context_tiers": [],
        }
        self.data["profiles"]["shared"]["model"] = "auto"
        self.reject("unavailable or unverified")

    def test_unsupported_effort(self):
        self.data["profiles"]["shared"]["effort"] = "max"
        self.reject("unsupported effort")

    def test_effort_must_be_explicit(self):
        del self.data["profiles"]["shared"]["effort"]
        self.reject("effort is required")

    def test_no_effort_control_uses_null(self):
        self.data["inventory"]["models"]["fixture-model"]["efforts"] = []
        self.data["profiles"]["shared"]["effort"] = None
        guard.validate(self.data, NOW)
        self.data["profiles"]["shared"]["effort"] = "none"
        self.reject("unsupported effort")

    def test_no_inherited_context(self):
        self.data["profiles"]["shared"]["context"] = "inherit"
        self.reject("unsupported context")

    def test_context_is_model_specific(self):
        self.data["inventory"]["models"]["fixture-model"]["context_tiers"] = ["default"]
        self.data["profiles"]["shared"]["context"] = "long_context"
        self.reject("unsupported context")

    def test_missing_inventory_builtin(self):
        self.data["inventory"]["builtin_agents"].remove("security-review")
        self.reject("missing a required built-in")

    def test_new_builtin_must_be_bound(self):
        self.data["inventory"]["builtin_agents"].append("future-built-in")
        self.reject("every in-scope role")
        self.data["copilot"]["future-built-in"] = "shared"
        self.assertEqual(guard.validate(self.data, NOW)["copilot_builtins"], 8)

    def test_custom_agent_is_out_of_scope(self):
        self.data["copilot"]["my-custom-agent"] = "shared"
        self.reject("every in-scope role")

    def test_each_git_loopy_task_is_required(self):
        for role in guard.TASK_TYPES:
            with self.subTest(role=role):
                self.data = manifest()
                del self.data["git_loopy"][role]
                self.reject("every in-scope role")

    def test_equivalent_roles_share_one_profile(self):
        self.data["profiles"]["other"] = copy.deepcopy(self.data["profiles"]["shared"])
        self.data["git_loopy"]["review"] = "other"
        self.reject("one shared profile")

    def test_shared_groups_are_mandatory(self):
        self.data["equivalence_groups"] = []
        self.reject("shared role group is missing")

    def test_unknown_equivalent_role(self):
        self.data["equivalence_groups"].append(["copilot:task", "git_loopy:typo"])
        self.reject("unknown role")

    def test_test_authoring_can_differ_from_command_execution(self):
        self.data["profiles"]["commands"] = copy.deepcopy(self.data["profiles"]["shared"])
        self.data["profiles"]["commands"]["effort"] = "low"
        self.data["copilot"]["task"] = "commands"
        guard.validate(self.data, NOW)

    def test_all_selectable_candidates_need_coverage(self):
        self.data["inventory"]["models"]["unmeasured"] = {
            "selectable": True, "efforts": ["low"], "context_tiers": ["default"],
        }
        self.reject("neither evidence nor a gap")
        self.data["coverage_gaps"]["unmeasured"] = "No exact-model evaluation recovered."
        guard.validate(self.data, NOW)

    def test_evidence_must_stay_within_license(self):
        self.data["evidence"]["terminal"]["model"] = "unavailable-model"
        self.reject("outside the selectable roster")

    def test_evidence_must_match_selected_model(self):
        self.data["inventory"]["models"]["other"] = {
            "selectable": True, "efforts": ["high"], "context_tiers": ["default"],
        }
        self.data["coverage_gaps"]["fixture-model"] = "No result."
        for entry in self.data["evidence"].values():
            entry["model"] = "other"
        self.reject("evidence for its exact model")

    def test_unneeded_sites_can_be_omitted(self):
        del self.data["sources"]["huggingface"]
        self.assertEqual(guard.validate(self.data, NOW)["status"], "valid")

    def test_blocked_source_is_recorded_but_not_evidence(self):
        self.data["sources"]["arena"]["status"] = "blocked"
        guard.validate(self.data, NOW)
        self.data["sources"]["aa"]["status"] = "blocked"
        self.reject("unknown or blocked")

    def test_source_status_must_be_text(self):
        self.data["sources"]["aa"]["status"] = {}
        self.reject("status must be nonempty text")

    def test_stale_inventory(self):
        self.data["inventory"]["observed_at"] = "2026-09-09T19:00:00Z"
        self.reject("stale")

    def test_source_access_must_be_current(self):
        self.data["sources"]["aa"]["accessed_at"] = "2026-09-08T19:00:00Z"
        self.reject("stale")

    def test_future_inventory(self):
        self.data["inventory"]["observed_at"] = "2026-09-11T19:00:00Z"
        self.reject("future")

    def test_timestamp_timezone_is_required(self):
        self.data["inventory"]["observed_at"] = "2026-09-10T19:00:00"
        self.reject("timezone")

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaisesRegex(guard.InvalidManifest, "duplicate JSON key"):
            json.loads('{"model": "a", "model": "b"}', object_pairs_hook=guard.unique_object)

    def test_nonfinite_json_rejected(self):
        with self.assertRaisesRegex(guard.InvalidManifest, "non-finite"):
            json.loads('{"score": NaN}', parse_constant=guard.invalid_constant)

    def run_decision(self):
        with tempfile.TemporaryDirectory(prefix=".model-decision-", dir=SCRIPT.parents[3]) as directory:
            root = Path(directory)
            path = root / "decision.json"
            path.write_text(json.dumps(self.data), encoding="utf-8")
            (root / "settings.json").write_text('{"untouched": true}\n', encoding="utf-8")
            before = {item.name: item.read_bytes() for item in root.iterdir()}
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(path), "--as-of", NOW.isoformat()],
                cwd=root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(
                {item.name: item.read_bytes() for item in root.iterdir()}, before,
                "the decision command must not change its inputs or any targets",
            )
            return result

    def test_cli_accepts_one_usable_evaluation_without_a_site_quota(self):
        del self.data["evidence"]["repair"]
        self.data["profiles"]["shared"]["evidence"] = ["terminal"]
        self.data["sources"] = {"aa": self.data["sources"]["aa"]}
        result = self.run_decision()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["cited_evaluations"], 1)

    def test_cli_requires_explicit_evidence_provenance(self):
        for field, value, message in (
            ("kind", None, "terminal.kind"),
            ("kind", "website", "terminal.kind"),
            ("lineage", None, "terminal.lineage"),
            ("lineage", "", "terminal.lineage"),
            ("lineage", ["experiment"], "terminal.lineage"),
        ):
            with self.subTest(field=field, value=value):
                self.data = manifest()
                if value is None:
                    del self.data["evidence"]["terminal"][field]
                else:
                    self.data["evidence"]["terminal"][field] = value
                result = self.run_decision()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_cli_does_not_count_mirrors_or_uncited_summaries_as_corroboration(self):
        for case in ("mirror", "aggregation", "uncited", "scorecard", "guidance", "unknown-origin"):
            with self.subTest(case=case):
                self.data = manifest()
                repair = self.data["evidence"]["repair"]
                if case in {"mirror", "aggregation"}:
                    repair["source"] = "huggingface" if case == "mirror" else "benchlm"
                    repair["lineage"] = "synthetic-terminal-experiment"
                elif case == "uncited":
                    self.data["profiles"]["shared"]["evidence"] = ["terminal"]
                elif case == "scorecard":
                    repair["kind"] = "summary"
                elif case == "guidance":
                    repair["kind"] = "guidance"
                else:
                    repair["lineage"] = None
                result = self.run_decision()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["cited_evaluations"], 1)

    def test_cli_counts_cited_experiments_not_websites_or_experiments_per_candidate(self):
        for case in ("one-surface", "comparison-candidate", "separate-profiles"):
            with self.subTest(case=case):
                self.data = manifest()
                if case == "one-surface":
                    self.data["evidence"]["repair"]["source"] = "aa"
                elif case == "comparison-candidate":
                    self.data["inventory"]["models"]["comparison-model"] = {
                        "selectable": True, "efforts": ["high"], "context_tiers": ["default"],
                    }
                    self.data["evidence"]["repair"]["model"] = "comparison-model"
                else:
                    self.data["profiles"]["shared"]["evidence"] = ["terminal"]
                    self.data["profiles"]["commands"] = {
                        **self.data["profiles"]["shared"], "evidence": ["repair"],
                    }
                    self.data["copilot"]["task"] = "commands"
                result = self.run_decision()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "valid")

    def test_cli_preserves_partial_and_blocked_source_limits(self):
        self.data["sources"]["benchlm"]["status"] = "partial"
        self.data["sources"]["arena"]["status"] = "blocked"
        self.data["sources"]["huggingface"]["status"] = "blocked"
        result = self.run_decision()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.data["sources"]["benchlm"]["status"] = "blocked"
        result = self.run_decision()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown or blocked source", result.stderr)

    def test_cli_is_read_only_and_errors_are_actionable(self):
        with tempfile.TemporaryDirectory(dir=SCRIPT.parents[3]) as directory:
            path = Path(directory) / "decision.json"
            path.write_text(json.dumps(self.data), encoding="utf-8")
            before = path.read_bytes()
            command = [sys.executable, str(SCRIPT), str(path), "--as-of", NOW.isoformat()]
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "valid")
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(Path(directory).iterdir()), [path])
            path.write_text("{", encoding="utf-8")
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("model-routing:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)


SYNC_SCRIPT = SCRIPT.with_name("sync_skill_headers.py")
SYNC_SPEC = importlib.util.spec_from_file_location("sync_skill_headers", SYNC_SCRIPT)
assert SYNC_SPEC is not None and SYNC_SPEC.loader is not None
sync = importlib.util.module_from_spec(SYNC_SPEC)
SYNC_SPEC.loader.exec_module(sync)
SCORE_SCRIPT = Path(__file__).resolve().parents[1] / "skills/model-scorecard/scripts/score.py"
SCORE_SPEC = importlib.util.spec_from_file_location("model_scorecard_score", SCORE_SCRIPT)
assert SCORE_SPEC is not None and SCORE_SPEC.loader is not None
scorecard = importlib.util.module_from_spec(SCORE_SPEC)
SCORE_SPEC.loader.exec_module(scorecard)

SKILL_FILES = {
    "plan": "---\nname: plan\ndescription: Plan things.\ndisable-model-invocation: true\n---\n\n# Plan\n\nmodel: body text, not a key\n",
    "build": "---\nname: build\ndescription: Build things.\nmodel: old-model\neffort: high\ncontext: 200K\n"
             "argument-hint: \"<x>\"\n---\nBody.\n",
    "vendor/nested": "---\nname: nested\ndescription: \"Quoted, with: colon.\"\nlicense: MIT\nmetadata:\n"
                     "  author: Someone\n  version: \"1.0.0\"\n---\nBody.\n",
    "local": "---\nname: local\ndescription: Local only.\n---\n",
}
SKILL_PICKS = {
    "schema_version": 1, "generated": "now", "compaction_ratio": 0.8,
    "models": {
        "big-model": {"efforts": ["medium"], "default_cap": 200000, "long_cap": 1000000},
        "wide-model": {"efforts": ["low", "medium"], "default_cap": 272000, "long_cap": 922000},
    },
    "skills": {
        "plan": {"role": "git-loopy:planning", "model": "big-model", "effort": "medium", "context": "1M",
                 "tier": "long_context", "need": 171000, "need_source": "fixture"},
        "build": {"role": "git-loopy:implementation", "model": "wide-model", "effort": "medium", "context": "272K",
                  "tier": "default", "need": 214000, "need_source": "fixture"},
        "nested": {"role": "copilot:task", "model": "wide-model", "effort": "low", "context": "272K",
                   "tier": "default", "need": 70000, "need_source": "fixture"},
    },
}


class SkillHeaderTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=SCRIPT.parents[3])
        self.repo = Path(self.directory.name)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / ".gitignore").write_text("skills/local/\n", encoding="utf-8")
        for relative, text in SKILL_FILES.items():
            path = self.repo / "skills" / relative / "SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text(text, encoding="utf-8")
        self.picks = self.repo / "skill-headers.json"
        self.picks.write_text(json.dumps(SKILL_PICKS), encoding="utf-8")

    def tearDown(self):
        self.directory.cleanup()

    def run_sync(self, *flags):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = sync.main(["--skills-repo", str(self.repo), "--headers", str(self.picks), *flags])
        return code, output.getvalue()

    def read(self, relative):
        return (self.repo / "skills" / relative / "SKILL.md").read_text(encoding="utf-8")

    def test_dry_run_reports_without_writing(self):
        code, output = self.run_sync()
        self.assertEqual(code, 0, output)
        self.assertIn("skills/plan/SKILL.md: (no header) -> big-model medium 1M", output)
        self.assertIn("skills/build/SKILL.md: old-model high 200K -> wide-model medium 272K", output)
        self.assertIn("3 of 3 skill headers differ", output)
        for relative, text in SKILL_FILES.items():
            self.assertEqual(self.read(relative), text)
        self.assertEqual(self.run_sync("--check")[0], 1)

    def test_write_creates_same_named_agents_with_sized_launch_commands(self):
        result = subprocess.run(
            [sys.executable, str(SYNC_SCRIPT), "--skills-repo", str(self.repo),
             "--headers", str(self.picks), "--write"],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        agents = self.repo / "agents"
        self.assertEqual(sorted(p.name for p in agents.glob("*.agent.md")),
                         ["build.agent.md", "nested.agent.md", "plan.agent.md"])
        plan = (agents / "plan.agent.md").read_text()
        self.assertIn("name: plan\n", plan)
        self.assertIn("model: big-model\nreasoning-effort: medium\n", plan)
        self.assertIn('  scorecard-context: "1M"\n', plan)
        self.assertIn('  scorecard-context-tier: "long_context"\n', plan)
        self.assertIn("copilot --agent plan --model big-model --reasoning-effort medium "
                      "--context long_context -i 'Invoke the /plan skill.'", plan)
        self.assertIn("Read and follow [SKILL.md](../skills/plan/SKILL.md)", plan)
        self.assertNotIn('Call the Skill tool with "plan"', plan)
        self.assertIn("disable-model-invocation: true\n", plan)
        build = (agents / "build.agent.md").read_text()
        self.assertNotIn("disable-model-invocation: true\n", build)
        self.assertIn('Call the Skill tool with "build"', build)
        self.assertIn("../skills/vendor/nested/SKILL.md", (agents / "nested.agent.md").read_text())
        self.assertFalse((self.repo / ".github/agents").exists())
        self.assertEqual(self.run_sync("--check")[0], 0)

    def test_write_sets_only_the_three_keys_and_is_idempotent(self):
        mode = 0o640
        (self.repo / "skills/build/SKILL.md").chmod(mode)
        code, output = self.run_sync("--write")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.read("plan"), SKILL_FILES["plan"].replace(
            "description: Plan things.\n", "description: Plan things.\nmodel: big-model\neffort: medium\ncontext: 1M\n"))
        self.assertEqual(self.read("build"), SKILL_FILES["build"].replace(
            "model: old-model\neffort: high\ncontext: 200K\n", "model: wide-model\neffort: medium\ncontext: 272K\n"))
        self.assertEqual(self.read("vendor/nested"), SKILL_FILES["vendor/nested"].replace(
            "colon.\"\n", "colon.\"\nmodel: wide-model\neffort: low\ncontext: 272K\n"))
        self.assertEqual(self.read("local"), SKILL_FILES["local"])
        self.assertEqual((self.repo / "skills/build/SKILL.md").stat().st_mode & 0o777, mode)
        self.assertEqual(sorted(p.name for p in (self.repo / "skills/build").iterdir()), ["SKILL.md"])
        self.assertEqual(self.run_sync("--check"), (0, "0 of 3 skill headers differ\n0 of 3 skill agents differ\n"))

    def test_retired_to_tickets_persona_is_not_recreated_but_skill_is_sized(self):
        path = self.repo / "skills/to-tickets/SKILL.md"
        path.parent.mkdir()
        path.write_text("---\nname: to-tickets\ndescription: Decompose a spec.\n---\n")
        picks = json.loads(self.picks.read_text())
        picks["skills"]["to-tickets"] = picks["skills"]["plan"]
        self.picks.write_text(json.dumps(picks))

        code, output = self.run_sync("--write")
        self.assertEqual(code, 0, output)
        self.assertIn("model: big-model\neffort: medium\ncontext: 1M\n", path.read_text())
        self.assertFalse((self.repo / "agents/to-tickets.agent.md").exists())
        self.assertFalse((self.repo / ".github/agents/to-tickets.agent.md").exists())
        self.assertTrue((self.repo / "agents/plan.agent.md").exists())
        self.assertEqual(self.run_sync("--check")[0], 0)

        retired = self.repo / "agents/to-tickets.agent.md"
        retired.write_text("Stale persona with hand-written instructions.\n")
        for flag in ("--check", "--write"):
            code, output = self.run_sync(flag)
            self.assertEqual(code, 2, output)
            self.assertIn("retired persona still exists", output)
            self.assertEqual(retired.read_text(), "Stale persona with hand-written instructions.\n")
        retired.unlink()

        legacy_agent = self.repo / ".github/agents/plan.agent.md"
        legacy_agent.parent.mkdir(parents=True)
        legacy_agent.write_text("Leaked automatic discovery agent.\n")
        for flag in ("--check", "--write"):
            code, output = self.run_sync(flag)
            self.assertEqual(code, 2, output)
            self.assertIn("must live under agents/", output)
            self.assertEqual(legacy_agent.read_text(), "Leaked automatic discovery agent.\n")

    def test_existing_agent_preserves_instructions_metadata_mode_and_crlf(self):
        agents = self.repo / "agents"
        agents.mkdir(parents=True)
        path = agents / "plan.agent.md"
        original = ('---\r\nname: plan\r\ndescription: Plan carefully.\r\nmodel: stale\r\n'
                    'reasoning-effort: high\r\ntools: ["read"]\r\nmetadata:\r\n'
                    '  owner: team\r\nuser-invocable: false\r\n---\r\n\r\nDo not publish.\r\n')
        path.write_bytes(original.encode())
        path.chmod(0o640)
        wrapper = agents / "plan-agent.agent.md"
        wrapper.write_text("Unrelated chain carrier.\n")
        self.assertEqual(self.run_sync("--write")[0], 0)
        updated = path.read_bytes().decode()
        self.assertIn('tools: ["read"]\r\nmetadata:\r\n  owner: team\r\n', updated)
        self.assertIn("user-invocable: false\r\n", updated)
        self.assertTrue(updated.endswith("\r\nDo not publish.\r\n"))
        self.assertEqual(updated.count("metadata:"), 1)
        self.assertEqual(updated.count("scorecard-context:"), 1)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(wrapper.read_text(), "Unrelated chain carrier.\n")
        self.assertEqual(self.run_sync("--write")[0], 0)
        self.assertEqual(path.read_bytes().decode(), updated)

    def test_malformed_agent_stops_every_write_with_an_explicit_error(self):
        agents = self.repo / "agents"
        agents.mkdir(parents=True)
        path = agents / "plan.agent.md"
        original = "---\nname: plan\ndescription: Plan.\n---\n<!-- model-scorecard: start -->\n"
        path.write_text(original)
        result = subprocess.run(
            [sys.executable, str(SYNC_SCRIPT), "--skills-repo", str(self.repo),
             "--headers", str(self.picks), "--write"], capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("error:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.read("build"), SKILL_FILES["build"])
        self.assertEqual(path.read_text(), original)
        self.assertFalse((agents / "build.agent.md").exists())

    def test_an_unmapped_skill_stops_every_write(self):
        extra = self.repo / "skills/extra/SKILL.md"
        extra.parent.mkdir()
        extra.write_text("---\nname: extra\ndescription: New.\n---\n", encoding="utf-8")
        code, output = self.run_sync("--write")
        self.assertEqual(code, 2)
        self.assertIn("no role is mapped for extra", output)
        self.assertEqual(self.read("plan"), SKILL_FILES["plan"])

    def test_agent_check_detects_drift_without_rewriting_and_write_repairs_it(self):
        self.assertEqual(self.run_sync("--write")[0], 0)
        path = self.repo / "agents/plan.agent.md"
        expected = path.read_text()
        path.write_text(expected.replace('scorecard-context: "1M"', 'scorecard-context: "200K"'))
        before = path.read_text()
        self.assertEqual(self.run_sync("--check")[0], 1)
        self.assertEqual(path.read_text(), before)
        self.assertEqual(self.run_sync("--write")[0], 0)
        self.assertEqual(path.read_text(), expected)

    def test_unsupported_agent_effort_stops_every_write(self):
        picks = json.loads(self.picks.read_text())
        picks["skills"]["plan"]["effort"] = "max"
        self.picks.write_text(json.dumps(picks))
        code, output = self.run_sync("--write")
        self.assertEqual(code, 2)
        self.assertIn("big-model does not support effort max", output)
        self.assertEqual(self.read("build"), SKILL_FILES["build"])
        self.assertFalse((self.repo / "agents").exists())

    def test_user_selections_preserve_auto_and_advisory_context(self):
        picks = json.loads(self.picks.read_text())
        picks["skills"]["plan"].update(
            model="auto", effort="max", tier="default", selection_source="user",
        )
        del picks["skills"]["plan"]["context"]
        picks["skills"]["build"].update(
            context="1M", tier="long_context", selection_source="user",
        )
        self.picks.write_text(json.dumps(picks))
        code, output = self.run_sync("--write")
        self.assertEqual(code, 0, output)
        self.assertIn("model: auto\neffort: max\n", self.read("plan"))
        self.assertNotIn("\ncontext:", self.read("plan"))
        agent = (self.repo / "agents/plan.agent.md").read_text()
        self.assertIn('scorecard-context: "auto"', agent)
        self.assertIn("--model auto --reasoning-effort max --context default", agent)
        agent = (self.repo / "agents/build.agent.md").read_text()
        self.assertIn('scorecard-context: "1M"', agent)
        self.assertIn("--context long_context", agent)
        self.assertEqual(self.run_sync("--check")[0], 0)

        picks["skills"]["build"]["tier"] = "invented"
        self.picks.write_text(json.dumps(picks))
        self.assertEqual(self.run_sync("--write")[0], 2)

    def test_decision_profiles_replace_picks_and_refit_context(self):
        decision = {
            "profiles": {"p": {"model": "wide-model", "effort": "low"}, "q": {"model": "big-model", "effort": None}},
            "copilot": {"task": "q"}, "git_loopy": {"planning": "p", "implementation": "p"},
        }
        self.assertEqual(sync.targets(SKILL_PICKS, decision), {
            "plan": {"model": "wide-model", "effort": "low", "context": "272K"},
            "build": {"model": "wide-model", "effort": "low", "context": "272K"},
            "nested": {"model": "big-model", "effort": None, "context": "200K"},
        })
        del decision["git_loopy"]["planning"]
        with self.assertRaisesRegex(sync.HeaderError, "binds no profile to git-loopy:planning"):
            sync.targets(SKILL_PICKS, decision)
        decision["git_loopy"]["planning"] = "r"
        decision["profiles"]["r"] = {"model": "unscored-model", "effort": "low"}
        with self.assertRaisesRegex(sync.HeaderError, "rebuild the scorecard"):
            sync.targets(SKILL_PICKS, decision)

    def test_crlf_headers_keep_their_line_endings(self):
        text = "---\r\nname: w\r\ndescription: d\r\n---\r\nBody.\r\n"
        values = {"model": "m", "effort": "low", "context": "1M"}
        self.assertEqual(sync.set_header(text, values),
                         "---\r\nname: w\r\ndescription: d\r\nmodel: m\r\neffort: low\r\ncontext: 1M\r\n---\r\nBody.\r\n")

    def test_context_rule_matches_the_scorecard(self):
        for need, default_cap, long_cap, ratio in [(171000, 200000, 1000000, 0.805), (161000, 200000, 1000000, 0.805),
                                                   (219000, 272000, 922000, 0.805), (500000, 200000, None, 0.805),
                                                   (90000, 200000, 936000, None)]:
            self.assertEqual(sync.fit_tier(need, default_cap, long_cap, ratio),
                             scorecard.fit_tier(need, default_cap, long_cap, ratio))
        for tokens in (200000, 272000, 922000, 936000, 1000000, 1048576, 2000000):
            self.assertEqual(sync.context_size(tokens), scorecard.context_size(tokens))


if __name__ == "__main__":
    unittest.main()
