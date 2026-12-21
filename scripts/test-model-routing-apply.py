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
import tomllib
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

    def test_frozen_decision_cannot_reinterpret_an_old_omission_as_a_new_candidate(self):
        f = self.fixture
        for relative in ("git-loopy/config.toml", "git-loopy/python/git_loopy/settings.py",
                         "git-loopy/python/git_loopy/configcmd.py"):
            (f.source / relative).touch()
            f.data["runtime"]["source_files"][relative] = hashlib.sha256(b"").hexdigest()
        f.capture.responses["copilot-cli"]["models"].append(f.capture.model("spare", policy=None))
        f.recapture()
        f.run = f.private / "legacy"
        result = f.research()
        self.assertEqual(result.returncode, 0, result.stderr)
        # Old captures used the same excluded summary for null and omitted policy.
        self.change(lambda d: d["observations"]["copilot-cli"]["raw_models"][-1].pop("policy"))
        f.env.update({k: v for k, v in f.capture.env.items() if k.startswith("FIXTURE_") or k in ("PATH", "PYTHONPATH")})
        self.before = f.snapshot()
        self.calls = f.capture.calls.read_bytes()
        self.refused("inventory interpretation changed")

    def test_full_scope_does_not_authorize_a_runtime_only_replay(self):
        self.change(lambda d: d.update(target_scope="full"))
        self.refused("distinct")

    def test_requested_unfinished_review_is_not_an_ordinary_replay(self):
        self.change(lambda d: d.update(review_requested=True, review={"status": "pending"}))
        self.refused("reconcile")

    def test_missing_actual_source_contract_has_an_actionable_failure(self):
        self.refused("bundled config.toml")

    def test_stale_static_recipe_evidence_is_rechecked_before_apply_observations(self):
        self.change(lambda d: d["runtime"]["static_recipe"].update(observed_at="2020-01-01T00:00:00Z"))
        self.refused("Static recipe.observed_at is stale")

    def test_static_recipe_restrictions_are_rechecked_before_apply_observations(self):
        self.change(lambda d: d["runtime"]["static_recipe"]["excluded_models"].update(review=["fixture-model"]))
        self.refused("Static recipe: review uses a model excluded")

    def test_application_cannot_downgrade_to_legacy_manifest_to_skip_recipe_evidence(self):
        self.change(lambda d: d.pop("routing_version"))
        self.refused("application requires routing_version 1")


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
        f.data["runtime"]["static_recipe"] = {
            "observed_at": f.data["runtime"]["observed_at"],
            "source": "config.py recommended Static recipe comments and cited ADR amendments",
            "source_files": {path: digest for path, digest in f.data["runtime"]["source_files"].items()
                             if path.endswith("/config.py") or path.startswith("docs/adr/")},
            "reserved_efforts": ["max"],
            "excluded_models": {role: ["gpt-5.6-sol"] if role == "review" else []
                                for role in f.data["git_loopy"]},
            "distinct_vendors": [["review", role] for role in f.data["git_loopy"] if role != "review"],
        }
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
        # Use the real version and settings reader, but recorded stdio responses.
        f.env["FIXTURE_SETTINGS_CLI"] = str(Path(CLI).resolve())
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
            "--scope", getattr(self, "scope", "runtime-only"), "--source", str(f.source),
            "--config-home", str(self.config), "--copilot-home", str(self.copilot),
            "--runtime-python", PYTHON,
            *(["--skills-repo", str(f.catalog)] if getattr(self, "scope", "") == "full" else []), *extra,
        ], cwd=self.root, env=env or f.env, capture_output=True, text=True, timeout=90)

    def full_catalog(self, roles=None):
        f = self.fixture
        self.scope = "full"
        subprocess.run(["git", "init", "-q", str(f.catalog)], check=True)
        roles = roles or {"fixture": "git-loopy:implementation", "review": "copilot:code-review",
                          "large": "git-loopy:docs"}
        (f.catalog / "skills/model-scorecard/profiles.json").write_text(json.dumps({"skills": roles}))
        headers = {
            "schema_version": 1, "generated": "recorded", "compaction_ratio": 0.8,
            "models": {"gpt-6.1-sol": {"efforts": ["high"], "default_cap": 999000, "long_cap": None}},
            "skills": {name: {"role": role, "need": 170000 if name == "large" else 1000,
                               "need_source": "recorded working set", "model": "old-model",
                               "effort": "low", "context": "999K"}
                       for name, role in roles.items()},
        }
        reference = f.catalog / "skills/model-scorecard/references/skill-headers.json"
        reference.parent.mkdir(parents=True)
        reference.write_text(json.dumps(headers))
        for name in roles:
            path = f.catalog / "skills" / name / "SKILL.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"---\nname: {name}\ndescription: Recorded fixture.\n"
                            "model: old-model\neffort: low\ncontext: 999K\n---\nHand-written skill.\n")
        agents = f.catalog / "agents"
        agents.mkdir(parents=True)
        (agents / "fixture.agent.md").write_text(
            "---\nname: fixture\ndescription: Recorded carrier.\n---\nHand-written agent instruction.\n")
        (agents / "independent-agent.agent.md").write_text("Independent carrier; preserve exactly.\n")
        (f.catalog / ".gitignore").write_text("skills/local/\n")
        local = f.catalog / "skills/local/SKILL.md"
        local.parent.mkdir()
        local.write_text("Local skill; preserve exactly.\n")
        f.data["target_scope"] = "full"
        f.data["profiles"]["shared"]["rationale"] = "PRIVATE-ROUTING-FINDINGS-CANARY"
        shutil.rmtree(self.run)
        self.assertEqual(f.research().returncode, 0)
        self.initial = self.snapshot()

    def test_six_builtins_apply_real_bindings_and_reject_same_profile_role_drift(self):
        f = self.fixture
        names = {"explore", "general-purpose", "rubber-duck", "code-review", "research", "security-review"}
        f.installed_roles(names)
        settings = json.loads(self.settings.read_text())
        del settings["subagents"]["agents"]["task"]
        self.settings.write_text(json.dumps(settings))
        roles = json.loads((ROOT / "skills/model-scorecard/profiles.json").read_text())["skills"]
        self.full_catalog(roles)
        profiles = f.catalog / "skills/model-scorecard/profiles.json"
        picks = f.catalog / "skills/model-scorecard/references/skill-headers.json"
        previous = picks.read_bytes()
        changed = json.loads(previous)
        changed["skills"]["ask"]["role"] = "copilot:research"
        picks.write_text(json.dumps(changed))
        profiles.write_text(json.dumps({"skills": {**roles, "ask": "copilot:research"}}))
        before = self.snapshot()
        failed = self.apply("--write")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("current role binding", failed.stderr)
        self.assertEqual(self.snapshot(), before)
        picks.write_bytes(previous)
        profiles.write_text(json.dumps({"skills": roles}))
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(self.settings.read_text())["subagents"]["agents"]
        self.assertNotIn("task", actual)
        self.assertEqual(actual["custom-fixture"], settings["subagents"]["agents"]["custom-fixture"])
        self.assertEqual({k: v["role"] for k, v in json.loads(picks.read_text())["skills"].items()}, roles)
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")

    def test_full_scope_projects_current_caps_and_reproduces_without_private_decision(self):
        self.full_catalog()
        preview = self.apply()
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertEqual(json.loads(preview.stdout)["status"], "planned")
        self.assertEqual(self.snapshot(), self.initial)
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        f = self.fixture
        picks = json.loads((f.catalog / "skills/model-scorecard/references/skill-headers.json").read_text())
        self.assertEqual(picks["skills"]["fixture"]["model"], "gpt-6.1-sol")
        self.assertEqual(picks["skills"]["large"]["tier"], "long_context")
        self.assertNotEqual(picks["models"]["gpt-6.1-sol"]["default_cap"], 999000)
        self.assertIn("Hand-written agent instruction.", (f.catalog / "agents/fixture.agent.md").read_text())
        self.assertEqual((f.catalog / "agents/independent-agent.agent.md").read_text(),
                         "Independent carrier; preserve exactly.\n")
        compared = subprocess.run([
            sys.executable, str(ROOT / "skills/model-scorecard/scripts/sync_skill_headers.py"),
            "--skills-repo", str(f.catalog), "--check",
        ], cwd=self.root, env=f.env, capture_output=True, text=True)
        self.assertEqual(compared.returncode, 0, compared.stderr + compared.stdout)
        applied = self.snapshot()
        changed = {p for p in applied if applied[p] != self.initial.get(p)}
        self.assertEqual(changed, {
            str(self.settings), str(self.global_), str(f.source / "git-loopy/config.toml"),
            str(f.source / "git-loopy/python/git_loopy/config.py"),
            str(f.catalog / "skills/model-scorecard/references/skill-headers.json"),
            *(str(f.catalog / f"skills/{name}/SKILL.md") for name in ("fixture", "review", "large")),
            *(str(f.catalog / f"agents/{name}.agent.md") for name in ("fixture", "review", "large")),
        })
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")
        self.assertEqual(self.snapshot(), applied)
        self.assertNotIn(str(self.run), json.dumps(picks))
        for path, raw in applied.items():
            if Path(path).is_relative_to(f.catalog):
                self.assertNotIn(b"PRIVATE-ROUTING-FINDINGS-CANARY", raw)

    def test_full_scope_rechecks_actual_roles_observed_caps_and_last_agent_before_runtime_writes(self):
        self.full_catalog()
        f = self.fixture
        references = f.catalog / "skills/model-scorecard/references/skill-headers.json"
        original = references.read_bytes()
        headers = json.loads(original)
        headers["skills"]["large"]["need"] = 999999999
        references.write_text(json.dumps(headers))
        before = self.snapshot()
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("observed prompt cap", result.stderr)
        self.assertEqual(self.snapshot(), before)
        references.write_bytes(original)
        roles = f.catalog / "skills/model-scorecard/profiles.json"
        old_roles = roles.read_bytes()
        changed_roles = json.loads(old_roles)
        changed_roles["skills"]["fixture"] = "git-loopy:review"
        roles.write_text(json.dumps(changed_roles))
        before = self.snapshot()
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("current role binding", result.stderr)
        self.assertEqual(self.snapshot(), before)
        roles.write_bytes(old_roles)
        last = f.catalog / "agents/review.agent.md"
        last.write_text("---\nname: review\nmetadata: invalid-inline-metadata\n---\nUser content.\n")
        before = self.snapshot()
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("metadata", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_full_scope_refits_an_existing_advisory_user_label_to_its_actual_tier(self):
        self.full_catalog()
        f = self.fixture
        path = f.catalog / "skills/model-scorecard/references/skill-headers.json"
        headers = json.loads(path.read_text())
        headers["models"]["gpt-6.1-sol"] = {
            "efforts": ["high"], "default_cap": 200000, "long_cap": 900000}
        headers["skills"]["large"].update(
            model="gpt-6.1-sol", effort="high", context="900K", selection_source="user", tier="default")
        path.write_text(json.dumps(headers))
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        effective = json.loads(path.read_text())["skills"]["large"]
        self.assertEqual(effective["tier"], "long_context")
        self.assertNotIn("selection_source", effective)
        self.assertIn('scorecard-context-tier: "long_context"',
                      (f.catalog / "agents/large.agent.md").read_text())

    def test_bound_prerequisites_changed_during_inventory_revalidation_cannot_be_applied(self):
        self.full_catalog()
        f = self.fixture
        for target in (self.run / "decision.json", f.source / "git-loopy/python/git_loopy/session.py"):
            with self.subTest(target=target.name):
                original = target.read_bytes()
                (self.root / "sitecustomize.py").write_text(f"""
from pathlib import Path
original = Path.read_text
changed = False
def inventory_response(path, *args, **kwargs):
    global changed
    result = original(path, *args, **kwargs)
    if str(path) == {str(f.capture.fixture)!r} and not changed:
        changed = True
        target = Path({str(target)!r})
        target.write_bytes(target.read_bytes() + b"\\n")
    return result
Path.read_text = inventory_response
""")
                try:
                    result = self.apply("--write")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("concurrent", result.stderr)
                    if target.is_relative_to(f.source):
                        self.assertEqual(self.snapshot(), {**self.initial, str(target): original + b"\n"})
                    else:
                        self.assertEqual(self.snapshot(), self.initial)
                finally:
                    target.write_bytes(original)

    def test_full_scope_rolls_back_runtime_and_catalog_after_last_replacement_fails(self):
        self.full_catalog()
        target = self.fixture.catalog / "skills/model-scorecard/references/skill-headers.json"
        hook = self.root / "sitecustomize.py"
        hook.write_text(f"""
import os
original = os.replace
failed = False
def fail_once(source, target):
    global failed
    original(source, target)
    if str(target) == {str(target)!r} and not failed:
        failed = True
        raise OSError("recorded last projection replacement failure")
os.replace = fail_once
""")
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("last projection replacement failure", result.stderr)
        self.assertEqual(self.snapshot(), self.initial)
        report = json.loads((self.run / "application.json").read_text())
        self.assertEqual(report["status"], "restored")
        hook.unlink()
        resumed = self.apply("--write")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)

    def test_full_scope_retains_concurrent_catalog_edit_and_restores_runtime(self):
        self.full_catalog()
        agent = self.fixture.catalog / "agents/fixture.agent.md"
        previous = agent.read_bytes()
        (self.root / "sitecustomize.py").write_text(f"""
import os
from pathlib import Path
original = os.replace
edited = False
def edit(source, target):
    global edited
    original(source, target)
    if str(target) == {str(self.settings)!r} and not edited:
        edited = True
        path = Path({str(agent)!r})
        path.write_bytes(path.read_bytes() + b"\\nNew concurrent instruction.\\n")
os.replace = edit
""")
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("concurrent", result.stderr)
        self.assertEqual(agent.read_bytes(), previous + b"\nNew concurrent instruction.\n")
        expected = {**self.initial, str(agent): agent.read_bytes()}
        self.assertEqual(self.snapshot(), expected)
        report = json.loads((self.run / "application.json").read_text())
        self.assertEqual(report["targets"][str(agent)], "concurrent-retained")

    def ordinary(self, *extra):
        f = self.fixture
        shutil.rmtree(self.run)
        f.input.write_text(json.dumps(f.data))
        return subprocess.run([
            sys.executable, str(f.install / "scripts/route.py"),
            "--input", str(f.input), "--run-dir", str(self.run),
            "--scope", getattr(self, "scope", "runtime-only"),
            "--source", str(f.source), "--skills-repo", str(f.catalog),
            "--copilot-home", str(self.copilot), "--config-home", str(self.config),
            "--runtime-python", PYTHON, "--write", *extra,
        ], cwd=self.root, env=f.env, capture_output=True, text=True, timeout=90)

    def test_ordinary_runtime_scope_matches_saved_application_without_catalog_writes(self):
        initial_catalog = {p: p.read_bytes() for p in self.fixture.catalog.rglob("*") if p.is_file()}
        result = self.ordinary()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(report["status"], "applied")
        self.assertEqual({p: p.read_bytes() for p in self.fixture.catalog.rglob("*") if p.is_file()},
                         initial_catalog)
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")

    def test_ordinary_full_scope_uses_the_same_complete_plan_and_safe_replay(self):
        self.full_catalog()
        result = self.ordinary()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(report["status"], "applied")
        self.assertEqual(report["catalog"]["skills"]["large"]["tier"], "long_context")
        applied = self.snapshot()
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.snapshot(), applied)

    def test_ordinary_blind_runtime_scope_reconciles_every_profile_without_widening_writes(self):
        f = self.fixture
        environment = dict(f.env)
        reviewer = f.blind_fixture()
        f.env["PYTHONPATH"] = os.pathsep.join((f.env["PYTHONPATH"], str(f.root)))
        for profile in f.data["profiles"].values():
            profile["review_task"] = "Complete bounded coding work faithfully."
        for entry in f.data["evidence"].values():
            entry["public_summary"] = "Recorded repair workload: 8 of 10 completed at high effort."
        judgments = self.root / "reconciliation.json"
        judgments.write_text(json.dumps({"profiles": {
            name: {"action": "retain", "evidence": profile["evidence"],
                   "reason": "Two independent original experiments support this role."}
            for name, profile in f.data["profiles"].items()
        }}))
        catalog = {p: p.read_bytes() for p in f.catalog.rglob("*") if p.is_file()}
        result = self.ordinary("--blind", "--reconciliation", str(judgments))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({p: p.read_bytes() for p in f.catalog.rglob("*") if p.is_file()}, catalog)
        calls = reviewer.calls.read_bytes()
        self.assertEqual(len(calls.splitlines()), len(f.data["profiles"]))
        f.env = environment
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")
        self.assertEqual(reviewer.calls.read_bytes(), calls)

    def test_profile_evidence_uses_the_pinned_pair_not_linked_skills_or_catalog_head(self):
        f = self.fixture
        shutil.copytree(ROOT / "profiles", f.catalog / "profiles")
        for skill in (ROOT / "skills").glob("*/SKILL.md"):
            target = f.catalog / skill.relative_to(ROOT)
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(skill, target)

        def git(*args):
            return subprocess.check_output(
                ["git", "-C", str(f.catalog), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                 *args], env=f.env, text=True).strip()

        git("init", "-q")
        git("add", "--", "profiles", "skills")
        git("commit", "-qm", "Matching Planner and skills")
        valid = git("rev-parse", "HEAD")
        install = self.config / "git-loopy"
        shutil.copytree(f.catalog / "profiles", install / "profiles")
        (install / "skills").mkdir()
        link = install / "skills/to-tickets"
        link.symlink_to(f.catalog / "skills/to-tickets", target_is_directory=True)
        (f.catalog / "profiles/planning.md").write_text("---\naccess: full\n---\nNo required skill.\n")
        git("commit", "-qam", "Invalid unpinned Planner")
        pin_path = f.source / "git-loopy/python/git_loopy/skill_source.json"
        pin = (
            json.loads(pin_path.read_text())
            if pin_path.is_file()
            else {
                "schema_version": 2,
                "repository": "bradcstevens/git-loopy-skills",
                "url": str(f.catalog),
                "revision": valid,
                "skills_directory": "skills",
                "profiles_directory": "profiles",
            }
        )
        (install / "skill-catalog.json").write_text(json.dumps({
            "schema_version": 2, "repository": pin["repository"], "revision": valid,
            "profiles_directory": "profiles", "profiles_sha256": "0" * 64, "sha256": "0" * 64,
        }))

        # First verify snapshot-first source inspection against the combined checkout when no legacy pin file exists.
        if not pin_path.is_file():
            snap_before = self.snapshot()
            snap_result = subprocess.run([
                PYTHON, "-I", "-B", f.install / "scripts/profile_evidence.py",
                "--source", Path(SOURCE), "--skills-repo", f.catalog, "--config-home", self.config,
            ], cwd=self.root, env=f.env, capture_output=True, text=True, timeout=20)
            self.assertEqual(snap_result.returncode, 0, snap_result.stderr)
            self.assertEqual(self.snapshot(), snap_before)
            snap_evidence = json.loads(snap_result.stdout)
            self.assertEqual(snap_evidence["origin"], "packaged-snapshot")
            self.assertEqual(snap_evidence["roles"]["planning"]["required"], ["to-tickets"])
            self.assertEqual(snap_evidence["roles"]["review"]["access"], "read-only")

        def inspect(revision):
            pin_path.write_text(json.dumps({**pin, "revision": revision}))
            before = self.snapshot()
            result = subprocess.run([
                PYTHON, "-I", "-B", f.install / "scripts/profile_evidence.py",
                "--source", f.source, "--skills-repo", f.catalog, "--config-home", self.config,
            ], cwd=self.root, env=f.env, capture_output=True, text=True, timeout=20)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(link.readlink(), f.catalog / "skills/to-tickets")
            return result

        result = inspect(valid)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads(result.stdout)
        self.assertEqual(evidence["revision"], valid)
        self.assertEqual(evidence["installation"]["skills"], "drifted")
        self.assertEqual(set(evidence["roles"]), set(f.data["git_loopy"]))
        self.assertEqual(evidence["roles"]["planning"]["required"], ["to-tickets"])
        self.assertEqual(evidence["roles"]["review"]["access"], "read-only")
        invalid = inspect(git("rev-parse", "HEAD"))
        self.assertEqual(invalid.returncode, 2, invalid.stderr)
        self.assertIn("to-tickets", invalid.stderr)
        shutil.copy2(ROOT / "profiles/planning.md", f.catalog / "profiles/planning.md")
        metadata = f.catalog / "skills/to-tickets/SKILL.md"
        metadata.rename(metadata.with_name("linked.md"))
        metadata.symlink_to("linked.md")
        git("add", "--", "profiles", "skills")
        git("commit", "-qm", "Linked metadata inside the pin")
        linked = inspect(git("rev-parse", "HEAD"))
        self.assertEqual(linked.returncode, 2, linked.stderr)
        self.assertIn("to-tickets/SKILL.md", linked.stderr)
        missing = inspect("0" * 40)
        self.assertEqual(missing.returncode, 2, missing.stderr)
        self.assertIn("unavailable locally", missing.stderr)

    def test_apply_real_readers_and_session_arguments_then_safe_replay(self):
        install = self.config / "git-loopy"
        shutil.copytree(self.fixture.source / "profiles", install / "profiles")
        (install / "skills").mkdir()
        skill = self.fixture.catalog / "skills/to-tickets"
        skill.mkdir()
        shutil.copy2(ROOT / "skills/to-tickets/SKILL.md", skill)
        link = install / "skills/to-tickets"
        link.symlink_to(skill, target_is_directory=True)
        self.initial = self.snapshot()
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
        # Replaying a v1 decision must not acquire authority over either default.
        for file in (self.global_, self.fixture.source / "git-loopy/config.toml"):
            original = tomllib.loads(self.initial[str(file)].decode())
            current = tomllib.loads(file.read_text())
            for key in ("model", "reasoning_effort"):
                self.assertEqual(current.get(key), original.get(key))
        self.assertIn("# preserve this comment", self.global_.read_text())
        self.assertIn("enabled = false", self.global_.read_text())
        decision = (self.run / "decision.json").read_bytes()
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")
        self.assertEqual(self.snapshot(), applied)
        self.assertEqual(link.readlink(), skill)
        self.assertEqual((self.run / "decision.json").read_bytes(), decision)
        requests = [json.loads(line)["method"] for line in self.fixture.capture.calls.read_text().splitlines()]
        self.assertTrue(set(requests) <= {"connect", "auth.getStatus", "status.get", "models.list"})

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
        self.fixture.data["runtime"]["static_recipe"]["source_files"][
            "git-loopy/python/git_loopy/config.py"] = contracts["git-loopy/python/git_loopy/config.py"]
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

    def test_omitted_policy_allows_runtime_updates_but_a_policy_change_stops_replay(self):
        f = self.fixture
        for response in f.capture.responses.values():
            del response["models"][0]["policy"]
        f.recapture()
        result = self.ordinary()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(report["status"], "applied")
        self.assertEqual(report["effective"]["copilot"]["general-purpose"]["model"], "gpt-6.1-sol")
        self.assertEqual(report["effective"]["sessions"]["implementation"]["effort"], "high")

        applied = self.snapshot()
        f.capture.responses["sdk"]["models"][0]["policy"] = {"state": "enabled"}
        f.capture.fixture.write_text(json.dumps(f.capture.responses))
        changed = self.apply("--write")
        self.assertEqual(changed.returncode, 2, changed.stderr)
        self.assertIn("sdk: current models changed", changed.stderr)
        self.assertEqual(self.snapshot(), applied)

    def test_selected_policy_loss_blocks_even_with_a_verified_alternative(self):
        capture = self.fixture.capture
        for policy in (None, {"state": "disabled"}):
            capture.responses["copilot-cli"]["models"][0]["policy"] = policy
            capture.fixture.write_text(json.dumps(capture.responses))
            result = self.apply("--write")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("copilot-cli", result.stderr)
            self.assertIn("new run", result.stderr)
            self.assertEqual(self.snapshot(), self.initial)

    def test_reader_refusal_or_protocol_drift_blocks_without_leaking_or_writing(self):
        capture = self.fixture.capture
        original = capture.responses["copilot-cli"]
        for change in ({"protocol": 5}, {"protocol": 3}, {"status_protocol": 3}, {"failure": "connect"}):
            with self.subTest(change=change):
                capture.responses["copilot-cli"] = {**original, **change}
                capture.fixture.write_text(json.dumps(capture.responses))
                result = self.apply("--write")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("copilot-cli", result.stderr)
                self.assertRegex(result.stderr, "protocol|handshake")
                self.assertNotIn("credential-canary", result.stderr + result.stdout)
                self.assertEqual(self.snapshot(), self.initial)

    def test_different_sdk_reader_with_same_pinned_runtime_blocks_replay(self):
        result = self.apply("--write", env={**self.fixture.env, "FIXTURE_SDK_VERSION": "1.2.4"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sdk_version", result.stderr)
        self.assertEqual(self.snapshot(), self.initial)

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

    def test_project_is_source_previews_its_proposed_recipe_before_any_write(self):
        f = self.fixture
        self.global_.write_text(self.global_.read_text().replace(
            'reasoning_effort = "max"', 'reasoning_effort = "max"  # run-wide only').replace(
            'enabled = false', 'enabled = false\nmodel = "gpt-6.1-sol"\neffort = "max"'))
        recipe = f.source / "git-loopy/config.toml"
        recipe.write_bytes(self.global_.read_bytes())
        f.data["runtime"]["source_files"]["git-loopy/config.toml"] = hashlib.sha256(recipe.read_bytes()).hexdigest()
        f.data["routing_version"] = 2
        f.data["current"]["run_default"] = {
            "source": "Recorded fixture scopes", "observed_at": f.data["runtime"]["observed_at"],
            **{scope: {"model": "gpt-6.1-sol", "effort": "max", "context": "default"}
               for scope in ("global", "recipe", "project")},
        }
        f.data["evidence"]["terminal-review"]["measurement"].update(
            metric="Artificial Analysis Intelligence Index", value=58, unit="index")
        f.run = self.run = self.root / "private/source-project"
        self.assertEqual(f.research().returncode, 0)
        before = self.snapshot()
        other = self.root / "other-project"
        (other / "git-loopy").mkdir(parents=True)
        override = other / "git-loopy/config.toml"
        override.write_text('model = "gpt-6.1-sol"\n')
        blocked = self.apply("--project", str(other), "--write")
        self.assertEqual(blocked.returncode, 2, blocked.stderr)
        self.assertIn("project run-wide default", blocked.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(override.read_text(), 'model = "gpt-6.1-sol"\n')
        result = self.apply("--project", str(f.source))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        preview = json.loads(result.stdout)["effective"]
        self.assertEqual(preview["sessions"], preview["recipe"])
        self.assertEqual(preview["sessions"]["implementation"]["effort"], "high")
        self.assertEqual(preview["defaults"]["project"], {
            "model": "claude-opus-5.5", "effort": "high", "context": "default"})
        applied = self.apply("--project", str(f.source), "--write")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(json.loads(applied.stdout)["effective"]["sessions"], preview["sessions"])
        for file in (self.global_, recipe):
            self.assertIn('reasoning_effort = "high"  # run-wide only', file.read_text())
            self.assertEqual(tomllib.loads(file.read_text())["escalation"],
                             {"enabled": False, "model": "gpt-6.1-sol", "effort": "max"})

    def test_refresh_comparison_drives_shared_runtime_routes_and_skill_projection(self):
        f = self.fixture
        self.recipe_layout(split=False)
        f.capture.responses["sdk"]["models"].append(
            f.capture.model("gpt-6.3-astra", supportedReasoningEfforts=["max"]))
        f.installed_roles(set(f.data["copilot"]) - {"task", "new-shipped-agent"})
        card = examples.inventory.BuildCommand()
        card.setUp()
        self.addCleanup(card.doCleanups)
        prepared = self.root / "private/prepared"
        prepared.mkdir()
        for label, filename in (("copilot-cli", "models-copilot"), ("sdk", "models-git-loopy")):
            data = json.dumps(f.data["observations"][label])
            (prepared / f"{label}.json").write_text(data)
            (card.recorded / f"{filename}.json").write_text(data)
        now = f.data["runtime"]["observed_at"]
        board = json.loads((card.recorded / "leaderboard.json").read_text())
        board["captured_at"] = now
        for i, (model, vendor) in enumerate((("GPT-6.1 Sol", "OpenAI"), ("Claude Opus 5.5", "Anthropic"))):
            name = model + " (high)"
            board["models"][i].update(shortName=name, modelCreatorName=vendor)
            board["browser"]["rows"][i]["name"] = name
        board["models"].append(examples.inventory.row("GPT-6.3 Astra (max)", 65, creator="OpenAI"))
        (card.recorded / "leaderboard.json").write_text(json.dumps(board))
        actors = {key: {"model": model, "family": vendor, "observed_at": now, "source": "Recorded current actor"}
                  for key, model, vendor in (("parent", "claude-opus-5.5", "Anthropic"),
                                             ("implementer", "gpt-6.1-sol", "OpenAI"))}
        constraints = {"schema_version": 1, "source": "Recorded role access", "captured_at": now,
                       "actors": actors, "roles": {}}
        global_default = {"model": "gpt-6.1-sol", "effort": "max", "context": "default"}
        recipe = tomllib.loads((f.source / "git-loopy/config.toml").read_text())
        recipe_default = {"model": recipe["model"], "effort": recipe["reasoning_effort"],
                          "context": recipe["context_tier"]}
        current = {"copilot": {}, "sessions": {}, "observed_at": now,
                   "defaults": {"global": global_default, "project": global_default, "recipe": recipe_default}}
        for role, spec in f.data["constraints"].items():
            entry = {**spec, "allowed": [*spec["allowed"], {**spec["allowed"][0], "context": "long_context"}]}
            constraints["roles"][role.replace("git_loopy:", "git-loopy:")] = entry
            namespace, key = role.split(":")
            current["copilot" if namespace == "copilot" else "sessions"][key] = f.data["current"][role]
        (card.recorded / "role-constraints.json").write_text(json.dumps(constraints))
        (prepared / "runtime-before.json").write_text(json.dumps(current))
        result = card.build(main_model=actors["parent"]["model"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("model: gpt-6.1-sol", card.plan.read_text())
        self.assertIn("model: gpt-6.1-sol", (card.repo / "agents/plan.agent.md").read_text())
        shutil.copytree(card.recorded, prepared / "scorecard")
        f.data = {"runtime": f.data["runtime"]}
        f.run = self.run = self.root / "private/decision"
        result = f.research("--from-refresh", str(prepared))
        self.assertEqual(result.returncode, 0, result.stderr)
        decision = json.loads((self.run / "decision.json").read_text())
        self.assertEqual(decision["target_scope"], "runtime-only")
        self.assertEqual(decision["copilot"]["general-purpose"], decision["git_loopy"]["implementation"])
        self.assertEqual(decision["copilot"]["code-review"], decision["git_loopy"]["review"])
        self.assertEqual(set(decision["git_loopy"]), examples.decisions.guard.TASK_TYPES)
        self.assertEqual(decision["profiles"]["run_default"]["model"], "gpt-6.3-astra")
        self.assertIn("run-wide default", (self.run / "findings.md").read_text())
        self.assertIn("## Model coverage", (self.run / "findings.md").read_text())
        self.assertIn("| gpt-6.1-sol | copilot-cli, sdk |", (self.run / "findings.md").read_text())
        path = f.private / "actors.json"
        path.write_text(json.dumps(actors))
        before = self.snapshot()
        preview = self.apply("--actors", str(path))
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertEqual(self.snapshot(), before)
        expected = {"model": "gpt-6.3-astra", "effort": "max", "context": "long_context"}
        self.assertEqual(json.loads(preview.stdout)["effective"]["defaults"]["recipe"], expected)
        result = self.apply("--actors", str(path), "--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)["effective"]
        self.assertEqual(len(actual["copilot"]), 6)
        self.assertEqual(len(actual["sessions"]), 7)
        self.assertEqual(actual["sessions"]["review"]["model"], "claude-opus-5.5")
        self.assertEqual({v["context"] for v in actual["sessions"].values()}, {"long_context"})
        for file in (self.global_, f.source / "git-loopy/config.toml"):
            contents = tomllib.loads(file.read_text())
            self.assertEqual((contents["model"], contents["reasoning_effort"]), ("gpt-6.3-astra", "max"))
            self.assertEqual(set(contents["routing"]), examples.decisions.guard.TASK_TYPES)
        self.assertEqual(json.loads(self.settings.read_text())["model"], "gpt-6-astra")
        for scope in ("global", "project"):
            self.assertEqual(actual["defaults"][scope], expected)
            self.assertEqual(actual["installed"]["defaults"][scope], expected)
        self.assert_recipe_tiers("long_context")
        applied = self.snapshot()
        again = self.apply("--actors", str(path), "--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")
        self.assertEqual(self.snapshot(), applied)

    def recipe_layout(self, *, split):
        f = self.fixture
        relative = "git-loopy/python/git_loopy/config.py"
        source = f.source / relative
        text = "".join(line for line in source.read_text().splitlines(keepends=True)
                       if not line.startswith("RECOMMENDED_CONTEXT_TIER = "))
        if split:
            text += '\nRECOMMENDED_CONTEXT_TIER = "default"\n'
        source.write_text(text)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        f.data["runtime"]["source_files"][relative] = digest
        f.data["runtime"]["static_recipe"]["source_files"][relative] = digest

    def assert_recipe_tiers(self, recommended):
        tiers = subprocess.check_output([
            PYTHON, "-I", "-B", "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); from git_loopy import config; "
            "print(config.RECOMMENDED_CONTEXT_TIER, config.RunConfig().context_tier, "
            "config.gate_context_tier('claude-haiku-4.5', 'long_context')[0])",
            str(self.fixture.source / "git-loopy/python"),
        ], text=True, env=self.fixture.env, cwd=self.root)
        self.assertEqual(tiers.strip(), f"{recommended} default default")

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
        researched = f.research()
        self.assertNotEqual(researched.returncode, 0)
        self.assertIn("Static recipe", researched.stderr)
        self.assertIn("not Dynamic reviewer access", researched.stderr)
        self.assertEqual(json.loads((self.run / "decision.json").read_text())["status"], "blocked")
        before = self.snapshot()
        result = self.apply("--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("blocked", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_sourced_amended_recipe_applies_and_repeats_without_historical_literals(self):
        f = self.fixture
        f.data["profiles"]["review"].update(model="gpt-6.1-sol", evidence=["terminal", "repair"])
        for namespace, role in (("copilot", "code-review"), ("git_loopy", "review")):
            f.data["constraints"][f"{namespace}:{role}"]["allowed"] = [
                {"model": "gpt-6.1-sol", "effort": "high", "context": "default"}]
        amendment = f.source / "docs/adr/fixture-static-amendment.md"
        amendment.write_text("Recorded fixture amendment: same-vendor Static review is now permitted.\n")
        path = str(amendment.relative_to(f.source))
        digest = hashlib.sha256(amendment.read_bytes()).hexdigest()
        f.data["runtime"]["source_files"][path] = digest
        recipe = f.data["runtime"]["static_recipe"]
        recipe["source_files"][path] = digest
        recipe["source"] = "Source-default contract with fixture-static-amendment.md superseding vendor rules"
        recipe["distinct_vendors"] = []
        shutil.rmtree(self.run)
        researched = f.research()
        self.assertEqual(researched.returncode, 0, researched.stderr)
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        effective = json.loads(result.stdout)["effective"]
        for surface in ("sessions", "global", "recipe", "canonical"):
            self.assertEqual(effective[surface]["review"]["model"], "gpt-6.1-sol")
        again = self.apply("--write")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["status"], "unchanged")

    def test_common_long_context_reaches_real_sessions_and_source_defaults_on_replay(self):
        f = self.fixture
        self.recipe_layout(split=True)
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
        self.assert_recipe_tiers("long_context")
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
        self.full_catalog()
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

    def test_blind_retries_and_no_change_apply_do_not_purchase_another_review(self):
        f = self.fixture
        reviewer = f.blind_fixture()
        f.env["PYTHONPATH"] += os.pathsep + str(f.capture.root)
        for profile in f.data["profiles"].values():
            profile["review_task"] = "Complete bounded coding work faithfully."
        for entry in f.data["evidence"].values():
            entry["public_summary"] = "Synthetic repair result: 8 of 10 completed at high effort."
        shutil.rmtree(self.run)
        result = f.research("--blind")
        self.assertEqual(result.returncode, 0, result.stderr)
        requests = reviewer.calls.read_bytes()
        self.assertEqual(len(requests.splitlines()), 2)
        result = f.research("--blind")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(reviewer.calls.read_bytes(), requests)
        entries = {name: {"action": "retain", "evidence": profile["evidence"],
                          "reason": "The original independent experiments support retaining this profile."}
                   for name, profile in f.data["profiles"].items()}
        result = f.reconcile(entries)
        self.assertEqual(result.returncode, 0, result.stderr)
        decision = (self.run / "decision.json").read_bytes()
        result = f.reconcile(entries)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual((self.run / "decision.json").read_bytes(), decision)
        for expected in ("applied", "unchanged"):
            result = self.apply("--write")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], expected)
            self.assertEqual(reviewer.calls.read_bytes(), requests)

    def test_uncontrolled_and_advertised_none_stay_distinct_in_real_readback_and_catalog(self):
        self.full_catalog()
        f = self.fixture
        no_control = examples.inventory.InventoryCommand.model("gpt-6-astra")
        no_control.pop("supportedReasoningEfforts")
        f.capture.responses["copilot-cli"]["models"].append(no_control)
        f.recapture()
        choices = {
            "task": {"model": "gpt-6-astra", "effort": None, "context": "default"},
            "explore": {"model": "gpt-6.1-sol", "effort": "none", "context": "default"},
        }
        for role, choice in choices.items():
            f.data["evidence"][role] = {
                "model": choice["model"], "source": "aa", "kind": "guidance", "lineage": None,
                "finding": "Synthetic command guidance, not a local success measurement."}
            f.data["profiles"][role] = {
                **choice, "evidence": [role], "confidence": "low",
                "rationale": "Recorded fixture entitlement with explicit control semantics."}
            f.data["copilot"][role] = role
            f.data["constraints"][f"copilot:{role}"]["allowed"] = [choice]
        role_map = f.catalog / "skills/model-scorecard/profiles.json"
        data = json.loads(role_map.read_text())
        data["skills"]["fixture"] = "copilot:task"
        role_map.write_text(json.dumps(data))
        headers = f.catalog / "skills/model-scorecard/references/skill-headers.json"
        data = json.loads(headers.read_text())
        data["skills"]["fixture"]["role"] = "copilot:task"
        headers.write_text(json.dumps(data))
        shutil.rmtree(self.run)
        self.assertEqual(f.research().returncode, 0)
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)["effective"]["copilot"]
        self.assertIsNone(actual["task"]["effort"])
        self.assertEqual(actual["explore"]["effort"], "none")
        settings = json.loads(self.settings.read_text())["subagents"]["agents"]
        self.assertNotIn("effortLevel", settings["task"])
        self.assertEqual(settings["explore"]["effortLevel"], "none")
        self.assertIsNone(json.loads(headers.read_text())["skills"]["fixture"]["effort"])
        agent = (f.catalog / "agents/fixture.agent.md").read_text()
        self.assertNotIn("reasoning-effort:", agent)
        self.assertNotIn("--reasoning-effort", agent)
        before = self.snapshot()
        result = self.apply("--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "unchanged")
        self.assertEqual(self.snapshot(), before)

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
