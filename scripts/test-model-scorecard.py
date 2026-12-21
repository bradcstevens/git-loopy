#!/usr/bin/env python3
"""Offline contract tests for the model-scorecard skill's scripts and profiles."""

import importlib.util
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "skills/model-scorecard"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SKILL / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


capture = load("capture_leaderboard")
scorer = load("score")
measure = load("measure_context")
PROFILES = json.loads((SKILL / "profiles.json").read_text())


def row(short_name, ii, *, creator="Vendor A", ttfa=5.0, e2e=10.0, tps=100.0, cost=0.5, out_price=10.0, **extra):
    return {
        "shortName": short_name, "deprecated": False, "modelCreatorName": creator,
        "intelligenceIndex": ii, "intelligenceIndexIsEstimated": False,
        "medianTimeToFirstAnswerTokenSeconds": ttfa, "medianTimeToFirstTokenSeconds": ttfa,
        "medianEndToEndResponseTimeSeconds": e2e, "medianOutputTokensPerSecond": tps,
        "intelligenceIndexCostPerTask": cost, "price1mOutputTokens": out_price, **extra,
    }


def listing(*models):
    return {"models": [
        {"id": model_id, "efforts": efforts, "default_cap": 200000, "long_cap": 900000,
         "policy": policy, "selectable": policy in ("enabled", "unconfigured")}
        for model_id, efforts, policy in models
    ]}


def observation(harness, models, version="1.2.3"):
    """Recorded models.list protocol, with no external account or executable."""
    raw, normalized = [], []
    for model in models["models"]:
        prices = {"maxPromptTokens": model["default_cap"]}
        caps = {"default": model["default_cap"]}
        if model["long_cap"]:
            prices["longContext"] = {"maxPromptTokens": model["long_cap"]}
            caps["long_context"] = model["long_cap"]
        wire = {"id": model["id"], "name": model["id"],
                "supportedReasoningEfforts": model["efforts"], "policy": {"state": model["policy"]},
                "billing": {"tokenPrices": prices}}
        fixed = model.get("fixed_choice", True)
        if not fixed:
            wire["isAlias"] = True
        raw.append(wire)
        normalized.append({**model, "name": model["id"], "effort_configurable": True,
                           "effort_control": "advertised" if model["efforts"] else "unavailable",
                           "context_tiers": list(caps), "tier_prompt_caps": caps,
                           "eligible": model["policy"] != "disabled",
                           "selectable": model["policy"] != "disabled" and fixed, "fixed_choice": fixed})
    return {"schema_version": 1, "harness": harness, "cli_version": version, "protocol_version": 3,
            "source": "authenticated models.list", "captured_at": datetime.now(timezone.utc).isoformat(),
            "cli_identity": {"path": f"/recorded/{harness}", "sha256": "a" * 64},
            "account": {"authenticated": True, "fingerprint": "b" * 64},
            "builtin_agents": [], "builtin_discovery": {"status": "unavailable", "source": "recorded fixture"},
            "raw_models": raw, "models": sorted(normalized, key=lambda model: model["id"])}


ROLE = {"harness": "copilot-cli", "band": [46, 52], "benchmarks": ["scicode"], "context": "fit", "working_set_k": 100, "why": "w"}


def tracked_skills():
    """Skill directory names in this repo, minus git-ignored local-only skills."""
    names = set()
    for skill_md in (REPO / "skills").rglob("SKILL.md"):
        relative = f"{skill_md.parent.relative_to(REPO).as_posix()}/"
        ignored = subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", relative], capture_output=True)
        if "node_modules" not in skill_md.parts and ignored.returncode != 0:
            names.add(skill_md.parent.name)
    return names


def synthetic_picks():
    pool = scorer.build_candidates([row("Alpha 1 (high)", 53), row("Beta 2 (high)", 51, creator="Vendor B"),
                                    row("Gamma 3 (low)", 35, creator="Vendor C")],
                                   listing(("alpha-1", ["high"], "enabled"), ("beta-2", ["high"], "enabled"),
                                           ("gamma-3", ["low"], "enabled")))
    return scorer.recommend(PROFILES, {"copilot-cli": pool, "git-loopy": pool}, {"roles": {}}, "alpha-1")


class InventoryCommand(unittest.TestCase):
    """Run a standalone inventory against recorded external harness responses."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=REPO)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.script = Path(shutil.copy2(SKILL / "scripts/list_models.py", self.root))
        self.output = self.root / "inventory.json"
        self.calls = self.root / "calls.jsonl"
        self.fixture = self.root / "responses.json"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.cli = self.bin / "copilot"
        self.pinned = self.bin / "pinned"
        self.pinned.write_text("#!/bin/sh\nprintf 'Copilot CLI 4.5.6\\n'\n")
        fixture = REPO / "scripts/fixtures/model-inventory-cli.py"
        self.cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{fixture}" "$@"\n')
        for path in (self.cli, self.pinned):
            path.chmod(0o755)
        package = self.root / "copilot"
        package.mkdir()
        (package / "_cli_version.py").write_text("CLI_VERSION = '4.5.6'\n")
        (package / "_cli_download.py").write_text(
            "import os\ndef get_cached_cli_path(version=None):\n"
            "    return os.environ.get('FIXTURE_PINNED')\n"
        )
        (package / "__init__.py").write_text(
            """import json, os
from pathlib import Path
from types import SimpleNamespace

__version__ = os.environ.get("FIXTURE_SDK_VERSION", "1.2.3")

class RuntimeConnection:
    @staticmethod
    def for_stdio(*, path):
        return SimpleNamespace(path=path)

class CopilotClient:
    def __init__(self, *, connection=None):
        if connection is None and os.environ.get('COPILOT_SDK_DEFAULT_CONNECTION') == 'inprocess':
            raise RuntimeError('fixture native runtime not provisioned')
        self.path = connection.path if connection else os.environ.get('COPILOT_CLI_PATH')
    async def __aenter__(self):
        self.harness = 'sdk' if self.path == os.environ.get('FIXTURE_PINNED') else 'copilot-cli'
        if self.record('connect')['protocol'] != 3:
            raise RuntimeError('SDK protocol version mismatch: credential-canary')
        self.rpc = SimpleNamespace(_client=self)
        return self
    async def __aexit__(self, *args):
        pass
    def record(self, method):
        with Path(os.environ['FIXTURE_CALLS']).open('a') as output:
            output.write(json.dumps({'harness': self.harness, 'method': method,
                                     'cli': self.path}) + '\\n')
        return json.loads(Path(os.environ['FIXTURE_RESPONSES']).read_text())[self.harness]
    async def get_auth_status(self):
        return SimpleNamespace(**self.record('auth.getStatus')['auth'])
    async def get_status(self):
        data = self.record('status.get')
        return SimpleNamespace(version=data['version'], protocol_version=data['protocol'])
    async def request(self, method, params):
        data = self.record(method)
        if data.get('failure') == method:
            raise RuntimeError('credential-canary must never be printed')
        return {'models': data['models']} if method == 'models.list' else {'names': data['builtins']}
"""
        )
        self.responses = {
            harness: {
                "version": version,
                "protocol": 4 if harness == "copilot-cli" else 3,
                "auth": {"isAuthenticated": True, "host": "https://github.example.test",
                         "login": "fixture-user", "authType": "token",
                         "statusMessage": "credential-canary must never be printed"},
                "builtins": ["explore", "general-purpose"],
                "models": [self.model(model_id)],
            }
            for harness, version, model_id in (
                ("copilot-cli", "1.2.3", "alpha-1"), ("sdk", "4.5.6", "beta-2"))
        }
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
                    "PYTHONPATH": str(self.root), "FIXTURE_PINNED": str(self.pinned),
                    "FIXTURE_RESPONSES": str(self.fixture), "FIXTURE_CALLS": str(self.calls),
                    "COPILOT_CLI_PATH": "/inherited/override-must-not-run"}

    @staticmethod
    def model(model_id, **extra):
        return {"id": model_id, "name": model_id, "policy": {"state": "enabled"},
                "supportedReasoningEfforts": ["none", "high"],
                "billing": {"tokenPrices": {"maxPromptTokens": 200000,
                                            "longContext": {"maxPromptTokens": 900000}}},
                **extra}

    def run_inventory(self, *args, harness="both"):
        self.fixture.write_text(json.dumps(self.responses))
        return subprocess.run(
            [sys.executable, str(self.script), "--harness", harness, "--out", str(self.output), *args],
            env=self.env, cwd=self.root, capture_output=True, text=True, timeout=10,
        )

    def capture_counts(self):
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        return {harness: sum(call["method"] == "models.list" and call["harness"] == harness
                             for call in calls) for harness in self.responses}

    def hostless_runtime(self):
        cache = self.root / "cache/4.5.6/prebuilds/darwin-arm64"
        cache.mkdir(parents=True)
        wrapper = cache / "copilot-runtime"
        wrapper.write_text("#!/bin/sh\nexit 1\n")
        wrapper.chmod(0o755)
        (cache / "runtime.node").write_bytes(b"runtime")
        (cache / ".hostless-runtime-assets-v2").write_text("1\n")
        self.env["FIXTURE_PINNED"] = str(wrapper)
        (self.root / "copilot/_cli_version.py").write_text(
            "CLI_VERSION = '4.5.6'\ndef get_runtime_platform(): return 'darwin-arm64'\n"
        )
        (self.root / "copilot/_cli_download.py").write_text(
            """from pathlib import Path
def get_cache_dir(version):
    return Path(__file__).parent.parent / 'cache' / version
def get_cached_cli_path(version):
    return None
def _runtime_bundle_is_complete(folder, name):
    return all((folder / item).is_file() and (folder / item).stat().st_size
               for item in (name, 'runtime.node', '.hostless-runtime-assets-v2'))
"""
        )
        return wrapper

    def test_sdk_accepts_a_cached_hostless_runtime_without_a_cli_alias_or_version_flag(self):
        wrapper = self.hostless_runtime()
        result = self.run_inventory(harness="sdk")
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads(self.output.read_text())
        self.assertEqual(saved["cli_version"], "4.5.6")
        self.assertEqual(saved["cli_identity"], {
            "path": str(wrapper), "sha256": hashlib.sha256(wrapper.read_bytes()).hexdigest()})
        self.assertEqual(self.capture_counts(), {"copilot-cli": 0, "sdk": 1})
        self.assertFalse((wrapper.parent / "copilot").exists())

    def test_sdk_rejects_a_running_version_other_than_the_pin_before_listing(self):
        self.hostless_runtime()
        self.responses["sdk"]["version"] = "4.5.7"
        self.output.write_bytes(b"previous inventory")
        result = self.run_inventory(harness="sdk")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("4.5.6", result.stderr)
        self.assertEqual(self.capture_counts(), {"copilot-cli": 0, "sdk": 0})
        self.assertEqual(self.output.read_bytes(), b"previous inventory")

    def test_a_new_sdk_cannot_reuse_an_older_capture_of_the_same_cli(self):
        self.hostless_runtime()
        self.assertEqual(self.run_inventory(harness="sdk").returncode, 0)
        original = self.output.read_bytes()
        self.env["FIXTURE_SDK_VERSION"] = "1.2.4"
        result = self.run_inventory("--reuse", str(self.output), harness="sdk")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("without --reuse", result.stderr)
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(self.capture_counts(), {"copilot-cli": 0, "sdk": 1})

    def test_unusable_sdk_bundle_never_falls_back_to_the_installed_cli(self):
        wrapper = self.hostless_runtime()
        for file in (wrapper, wrapper.parent / "runtime.node", wrapper.parent / ".hostless-runtime-assets-v2"):
            with self.subTest(file=file.name):
                mode = file.stat().st_mode
                data = file.read_bytes()
                if file == wrapper:
                    file.chmod(0o600)
                else:
                    file.write_bytes(b"")
                result = self.run_inventory(harness="sdk")
                file.write_bytes(data)
                file.chmod(mode)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(str(wrapper.parent), result.stderr)
                self.assertFalse(self.calls.exists())
                self.assertFalse(self.output.exists())

    def test_separate_authenticated_harnesses_capture_once_and_ignore_inherited_override(self):
        result = self.run_inventory("--harness", "sdk")
        self.assertEqual(result.returncode, 0, result.stderr)
        observations = json.loads(self.output.read_text())["observations"]
        installed, pinned = observations["copilot-cli"], observations["sdk"]
        self.assertEqual(installed["cli_version"], "1.2.3")
        self.assertEqual(pinned["cli_version"], "4.5.6")
        self.assertEqual([model["id"] for model in installed["models"]], ["alpha-1"])
        self.assertEqual([model["id"] for model in pinned["models"]], ["beta-2"])
        self.assertEqual(pinned["builtin_agents"], [])
        self.assertEqual(pinned["source"], "authenticated models.list")
        self.assertEqual(pinned["cli_identity"]["path"], str(self.pinned))
        self.assertTrue(pinned["captured_at"])
        self.assertTrue(pinned["account"]["fingerprint"])
        self.assertEqual(self.capture_counts(), {"copilot-cli": 1, "sdk": 1})
        self.assertNotIn("credential-canary", self.output.read_text() + result.stdout + result.stderr)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)

    def test_transport_override_cannot_replace_the_selected_cli(self):
        self.env["COPILOT_SDK_DEFAULT_CONNECTION"] = "inprocess"
        result = self.run_inventory()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.capture_counts(), {"copilot-cli": 1, "sdk": 1})

    def test_installed_protocol_is_checked_independently_on_capture_and_reuse(self):
        for protocol, legacy in ((4, False), (3, False), (3, True)):
            with self.subTest(protocol=protocol, legacy=legacy):
                self.responses["copilot-cli"].update(protocol=protocol, legacy=legacy)
                self.calls.unlink(missing_ok=True)
                result = self.run_inventory()
                self.assertEqual(result.returncode, 0, result.stderr)
                saved = json.loads(self.output.read_text())["observations"]
                self.assertEqual(saved["copilot-cli"]["protocol_version"], protocol)
                self.assertEqual(saved["sdk"]["protocol_version"], 3)
                result = self.run_inventory("--reuse", str(self.output))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.capture_counts(), {"copilot-cli": 1, "sdk": 1})
                self.assertEqual(json.loads(self.output.read_text())["observations"], saved)

    def test_unsupported_builtin_rpc_cannot_block_pinned_model_capture(self):
        self.responses["sdk"]["failure"] = "agents.getBuiltins"
        result = self.run_inventory(harness="sdk")
        self.assertEqual(result.returncode, 0, result.stderr)
        observation = json.loads(self.output.read_text())
        self.assertEqual(observation["builtin_agents"], [])
        self.assertEqual(observation["builtin_discovery"]["status"], "unavailable")
        self.assertEqual(observation["raw_models"], self.responses["sdk"]["models"])
        calls = [json.loads(line)["method"] for line in self.calls.read_text().splitlines()]
        self.assertNotIn("agents.getBuiltins", calls)

    def test_consumers_can_require_version_bound_recorded_builtin_evidence(self):
        record = self.root / "builtins.json"
        evidence = {
            "harness": "sdk", "cli_version": "4.5.6",
            "cli_sha256": hashlib.sha256(self.pinned.read_bytes()).hexdigest(),
            "source": "operator-verified shipped-agent listing, recorded fixture",
            "names": ["general-purpose", "explore"],
        }
        record.write_text(json.dumps(evidence))
        result = self.run_inventory("--builtin-agents", str(record),
                                    "--require-builtin-agents", harness="sdk")
        self.assertEqual(result.returncode, 0, result.stderr)
        observation = json.loads(self.output.read_text())
        self.assertEqual(observation["builtin_agents"], ["explore", "general-purpose"])
        self.assertEqual(observation["builtin_discovery"]["status"], "recorded")
        self.assertEqual(observation["builtin_discovery"]["source"], evidence["source"])
        before = self.output.read_bytes()
        result = self.run_inventory("--reuse", str(self.output), "--require-builtin-agents", harness="sdk")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.output.read_bytes(), before)
        for field in ("cli_version", "cli_sha256", "harness"):
            with self.subTest(field=field):
                record.write_text(json.dumps({**evidence, field: "wrong"}))
                result = self.run_inventory("--builtin-agents", str(record),
                                            "--require-builtin-agents", harness="sdk")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(self.output.read_bytes(), before)
        result = self.run_inventory("--require-builtin-agents", harness="sdk")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--builtin-agents", result.stderr)
        self.assertEqual(self.output.read_bytes(), before)

    def test_one_harness_reuses_duplicate_observations_without_requiring_the_other(self):
        self.pinned.unlink()
        (self.root / "copilot/_cli_download.py").unlink()
        result = self.run_inventory(harness="copilot-cli")
        self.assertEqual(result.returncode, 0, result.stderr)
        before = self.output.read_bytes()
        result = self.run_inventory("--reuse", str(self.output), "--reuse", str(self.output),
                                    harness="copilot-cli")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(self.capture_counts(), {"copilot-cli": 1, "sdk": 0})

    def test_reuse_gates_changed_or_stale_provenance_without_refresh_or_output_changes(self):
        self.assertEqual(self.run_inventory(harness="copilot-cli").returncode, 0)
        original = json.loads(self.output.read_text())
        saved = self.root / "saved.json"
        baseline_responses = json.dumps(self.responses)
        baseline_cli = self.cli.read_text()
        for case in ("account", "version", "identity", "stale", "future", "source", "harness"):
            with self.subTest(case=case):
                observation = json.loads(json.dumps(original))
                self.responses = json.loads(baseline_responses)
                self.cli.write_text(baseline_cli)
                if case == "account":
                    self.responses["copilot-cli"]["auth"]["login"] = "different-user"
                elif case == "version":
                    self.cli.write_text(baseline_cli.replace("#!/bin/sh\n", "#!/bin/sh\n"
                                        "if [ \"$1\" = --version ]; then echo 1.2.4; exit; fi\n"))
                    self.responses["copilot-cli"]["version"] = "1.2.4"
                elif case == "identity":
                    observation["cli_identity"]["sha256"] = "different-binary"
                elif case == "stale":
                    observation["captured_at"] = "2000-01-01T00:00:00+00:00"
                elif case == "future":
                    observation["captured_at"] = "2999-01-01T00:00:00+00:00"
                elif case == "source":
                    observation["source"] = "public catalog"
                else:
                    observation["harness"] = "sdk"
                    # Preserve a mismatched key to catch cross-harness substitution.
                    observation = {"observations": {"copilot-cli": observation}}
                saved.write_text(json.dumps(observation))
                self.output.write_text("unchanged previous output\n")
                result = self.run_inventory("--reuse", str(saved), harness="copilot-cli")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("without --reuse", result.stderr)
                self.assertEqual(self.output.read_text(), "unchanged previous output\n")
                self.assertEqual(self.capture_counts(), {"copilot-cli": 1, "sdk": 0})

    def test_listing_preserves_fixed_choice_suitability_and_effort_distinctions(self):
        fixed = self.model("alpha-1")
        no_dial = self.model("beta-2", supportedReasoningEfforts=None)
        default_only = self.model("gamma-3", billing=None, capabilities={
            "limits": {"max_prompt_tokens": 128000, "max_context_window_tokens": 200000}})
        self.responses["copilot-cli"]["models"] = [
            fixed, fixed, no_dial, default_only,
            self.model("blocked-4", policy={"state": "disabled"}),
            self.model("auto"), self.model("alpha", aliasFor="alpha-1"),
            self.model("legacy-5", compatibilityOnly=True),
        ]
        result = self.run_inventory(harness="copilot-cli")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {model["id"]: model for model in json.loads(self.output.read_text())["models"]}
        self.assertEqual(sorted(model["id"] for model in rows.values() if model["selectable"]),
                         ["alpha-1", "beta-2", "gamma-3"])
        self.assertEqual(rows["alpha-1"]["efforts"], ["none", "high"])
        self.assertEqual(rows["alpha-1"]["effort_control"], "advertised")
        self.assertEqual(rows["beta-2"]["effort_control"], "none")
        self.assertFalse(rows["beta-2"]["effort_configurable"])
        self.assertEqual(rows["alpha-1"]["context_tiers"], ["default", "long_context"])
        self.assertEqual(rows["alpha-1"]["tier_prompt_caps"], {"default": 200000, "long_context": 900000})
        self.assertEqual(rows["gamma-3"]["context_tiers"], ["default"])
        self.assertEqual(rows["gamma-3"]["default_cap"], 128000)
        self.assertFalse(rows["blocked-4"]["eligible"])
        self.assertEqual(self.capture_counts(), {"copilot-cli": 1, "sdk": 0})

    def test_only_an_omitted_policy_can_use_the_authenticated_listing_on_capture_and_reuse(self):
        models = self.responses["copilot-cli"]["models"]
        del models[0]["policy"]
        models.extend([
            {**models[0], "id": "auto"}, {**models[0], "id": "alias", "isAlias": True},
            self.model("null-policy", policy=None), self.model("missing-state", policy={}),
            self.model("malformed", policy="enabled"), self.model("unknown", policy={"state": "future"}),
        ])
        self.responses["sdk"]["models"].append(self.model("alpha-1", policy={"state": "disabled"}))
        result = self.run_inventory()
        self.assertEqual(result.returncode, 0, result.stderr)
        before = self.output.read_bytes()
        observations = json.loads(before)["observations"]
        self.assertEqual({h: [m["id"] for m in obs["models"] if m["selectable"]]
                          for h, obs in observations.items()}, {"copilot-cli": ["alpha-1"], "sdk": ["beta-2"]})
        cli = observations["copilot-cli"]
        self.assertEqual(cli["raw_models"], models)
        self.assertIsNone(next(m["policy"] for m in cli["models"] if m["id"] == "alpha-1"))
        reused = self.run_inventory("--reuse", str(self.output))
        self.assertEqual(reused.returncode, 0, reused.stderr)
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(self.capture_counts(), {"copilot-cli": 1, "sdk": 1})

    def test_incomplete_or_conflicting_capture_gates_without_leaking_or_replacing_output(self):
        baseline = json.dumps(self.responses)
        for case in ("authentication", "account", "listing", "empty", "effort", "context",
                     "long-context", "policy", "conflict", "no-fixed-choice"):
            with self.subTest(case=case):
                self.responses = json.loads(baseline)
                response = self.responses["copilot-cli"]
                if case == "authentication":
                    response["auth"]["isAuthenticated"] = False
                elif case == "account":
                    response["auth"]["login"] = None
                elif case == "listing":
                    response["failure"] = "models.list"
                elif case == "empty":
                    response["models"] = []
                elif case == "effort":
                    response["models"][0]["supportedReasoningEfforts"] = []
                elif case == "context":
                    response["models"][0]["billing"] = None
                elif case == "long-context":
                    response["models"][0]["billing"]["tokenPrices"]["longContext"] = {}
                elif case == "policy":
                    response["models"][0]["policy"] = None
                elif case == "conflict":
                    response["models"].append(self.model("alpha-1", policy={"state": "disabled"}))
                else:
                    response["models"] = [self.model("auto")]
                self.output.write_text("unchanged previous output\n")
                result = self.run_inventory(harness="copilot-cli")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("inventory gate:", result.stderr)
                self.assertEqual(self.output.read_text(), "unchanged previous output\n")
                self.assertNotIn("credential-canary", result.stdout + result.stderr + self.output.read_text())

    def test_conflicting_saved_observations_do_not_choose_a_winner_or_recapture(self):
        self.assertEqual(self.run_inventory(harness="sdk").returncode, 0)
        first = self.root / "first.json"
        second = self.root / "second.json"
        first.write_bytes(self.output.read_bytes())
        changed = json.loads(first.read_text())
        changed["models"][0]["efforts"] = ["low"]
        second.write_text(json.dumps(changed))
        before = self.output.read_bytes()
        result = self.run_inventory("--reuse", str(first), "--reuse", str(second), harness="sdk")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("conflicting", result.stderr)
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(self.capture_counts(), {"copilot-cli": 0, "sdk": 1})

    def test_reuse_rejects_missing_or_inconsistent_capability_evidence(self):
        self.assertEqual(self.run_inventory(harness="sdk").returncode, 0)
        original = json.loads(self.output.read_text())
        saved = self.root / "saved.json"
        for case in ("builtins", "context", "effort", "eligibility", "prompt-cap"):
            with self.subTest(case=case):
                observation = json.loads(json.dumps(original))
                model = observation["models"][0]
                if case == "builtins":
                    observation["builtin_discovery"]["status"] = "guessed"
                elif case == "context":
                    model["context_tiers"] = []
                elif case == "effort":
                    model["efforts"] = []
                elif case == "eligibility":
                    model["fixed_choice"] = False
                else:
                    model["default_cap"] = None
                saved.write_text(json.dumps(observation))
                before = self.output.read_bytes()
                result = self.run_inventory("--reuse", str(saved), harness="sdk")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("without --reuse", result.stderr)
                self.assertEqual(self.output.read_bytes(), before)
                self.assertEqual(self.capture_counts(), {"copilot-cli": 0, "sdk": 1})


class BuildCommand(unittest.TestCase):
    """Real scoring/projection with frozen fixtures at the live-data boundaries."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=REPO)
        self.addCleanup(self.directory.cleanup)
        self.repo = Path(self.directory.name) / "skills repo"
        self.skill = self.repo / "skills/model-scorecard"
        scripts = self.skill / "scripts"
        scripts.mkdir(parents=True)
        (self.skill / "references").mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        for name in ("build.sh", "build.py", "score.py", "capture_leaderboard.py", "list_models.py",
                     "run_default.py"):
            shutil.copy2(SKILL / "scripts" / name, scripts / name)
        shutil.copy2(SKILL / "scripts/sync_skill_headers.py", scripts)
        self.plan = self.repo / "skills/plan/SKILL.md"
        self.plan.parent.mkdir()
        self.plan.write_text("---\nname: plan\ndescription: Plan.\n---\n")
        profiles = {**PROFILES, "skills": {"plan": "git-loopy:planning"}}
        (self.skill / "profiles.json").write_text(json.dumps(profiles))
        models = {**listing(("alpha-1", ["high"], "enabled"), ("beta-2", ["high"], "enabled"),
                           ("gamma-3", ["low"], "enabled")), "cli_version": "fixture"}
        self.models = models
        leaderboard = {
            "models": [row("Alpha 1 (high)", 53), row("Beta 2 (high)", 51, creator="Vendor B"),
                       row("Gamma 3 (low)", 35, creator="Vendor C"),
                       row("Delta 4 (high)", 40), row("Epsilon 5 (high)", 41)],
            "page": "https://example.test/leaderboard", "captured_at": "fixture",
            "verification": {"current_models": 5, "rows_matched": 5, "conflicts": 0},
            "browser": {
                "source": "browser", "status": "completed", "page": "https://example.test/leaderboard",
                "captured_at": "2026-12-15T12:00:00+00:00",
                "rows": [
                    {"name": name, "cells": [ii, "$0.50", "100", "5.00", "10.00"]}
                    for name, ii in (("Alpha 1 (high)", "53"), ("Beta 2 (high)", "51"),
                                     ("Gamma 3 (low)", "35"), ("Delta 4 (high)", "40"),
                                     ("Epsilon 5 (high)", "41"))
                ],
            },
        }
        for name, fixture in (("measure_context.py", {"roles": {}}),):
            (scripts / name).write_text(
                "import json, sys\nfrom pathlib import Path\n"
                f"Path(sys.argv[sys.argv.index('--out') + 1]).write_text({json.dumps(json.dumps(fixture))})\n"
            )
        self.recorded = Path(self.directory.name) / "recorded"
        self.recorded.mkdir()
        for name, fixture in (("leaderboard.json", leaderboard),
                              ("models-copilot.json", observation("copilot-cli", models)),
                              ("models-git-loopy.json", observation("sdk", models)),
                              ("working-sets.json", {"roles": {}})):
            (self.recorded / name).write_text(json.dumps(fixture))
        constraints = {
            "schema_version": 1, "source": "Recorded fixture runtime role access and escalation policy",
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "roles": {role: {"allowed": [
                {"model": model["id"], "effort": effort, "context": tier}
                for model in models["models"] for effort in model["efforts"]
                for tier in ("default", "long_context")
            ]} for role in profiles["roles"]},
        }
        (self.recorded / "role-constraints.json").write_text(json.dumps(constraints))
        bin_dir = self.repo / "bin"
        bin_dir.mkdir()
        uv = bin_dir / "uv"
        uv.write_text('#!/bin/sh\n[ "$1" = run ] && [ "$2" = --project ] && [ "$4" = --no-sync ] || exit 97\n'
                      'shift 4\nexec "$@"\n')
        uv.chmod(0o755)
        (bin_dir / "python").symlink_to(sys.executable)
        (bin_dir / "python3").symlink_to(sys.executable)
        self.loopy = self.repo / "loopy"
        subprocess.run(["git", "init", "-q", str(self.loopy)], check=True)
        sdk_project = self.loopy / "git-loopy/python"
        (sdk_project / ".venv/bin").mkdir(parents=True)
        (sdk_project / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.0.0'\n")
        (sdk_project / ".venv/bin/python").symlink_to(sys.executable)
        (self.loopy / "git-loopy/config.toml").write_text('context_tier = "default"\n')
        (self.repo / ".copilot").mkdir()
        (self.repo / ".copilot/settings.json").write_text('{"model": "alpha-1"}\n')
        self.env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "TMPDIR": str(self.repo),
                    "COPILOT_HOME": str(self.repo / ".copilot")}

    def build(self, main_model="alpha-1"):
        return subprocess.run(
            ["bash", str(self.skill / "scripts/build.sh"), "--git-loopy", str(self.repo / "loopy"),
             "--main-model", main_model, "--run-dir", str(self.recorded)],
            capture_output=True, text=True, env=self.env,
        )

    def test_build_applies_fresh_picks_to_skills_and_agents(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        agent = self.repo / ".github/agents/plan.agent.md"
        self.assertTrue(agent.exists(), result.stdout)
        self.assertIn("model: alpha-1\neffort: high\n", self.plan.read_text())
        self.assertIn("model: alpha-1\nreasoning-effort: high\n", agent.read_text())
        check = subprocess.run(
            [sys.executable, str(self.repo / "skills/model-scorecard/scripts/sync_skill_headers.py"),
             "--skills-repo", str(self.repo), "--check"], capture_output=True, text=True,
        )
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_run_default_compares_measured_sdk_pairs_per_tier_outside_the_role_bands(self):
        sdk = listing(("alpha-1", ["high", "max"], "enabled"), ("beta-2", ["high"], "enabled"),
                      ("gamma-3", ["low"], "enabled"), ("sdk-only", ["max"], "enabled"),
                      ("base-only", ["max"], "enabled"), ("denied", ["max"], "disabled"))
        next(m for m in sdk["models"] if m["id"] == "base-only")["long_cap"] = None
        (self.recorded / "models-git-loopy.json").write_text(json.dumps(observation("sdk", sdk)))
        path = self.recorded / "leaderboard.json"
        data = json.loads(path.read_text())
        data["models"].extend([
            row("Alpha 1 (max)", 99, intelligenceIndexIsEstimated=True),
            row("Beta 2 (max)", 98), row("Denied (max)", 97),
            row("Base Only (max)", 62), row("SDK Only (max)", 61.25),
        ])
        path.write_text(json.dumps(data))
        config = self.loopy / "git-loopy/config.toml"
        before = config.read_bytes()
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        comparison = json.loads((self.recorded / "comparison.json").read_text())
        self.assertEqual(comparison["run_defaults"]["default"]["model"], "base-only")
        self.assertEqual(comparison["run_defaults"]["long_context"], {
            "model": "sdk-only", "effort": "max", "context": "long_context", "ii": 61.25})
        self.assertIn("`sdk-only`", (self.recorded / "scorecard.md").read_text())
        self.assertEqual(config.read_bytes(), before)

    def test_recorded_six_agent_scorecard_needs_no_task_permission_or_override(self):
        path = self.recorded / "models-copilot.json"
        data = json.loads(path.read_text())
        data["builtin_agents"] = ["code-review", "explore", "general-purpose", "research",
                                  "rubber-duck", "security-review"]
        data["builtin_discovery"] = {"status": "recorded", "source": "Installed picker",
                                     "harness": "copilot-cli", "cli_version": data["cli_version"],
                                     "cli_sha256": data["cli_identity"]["sha256"]}
        path.write_text(json.dumps(data))
        constraints = self.recorded / "role-constraints.json"
        policy = json.loads(constraints.read_text())
        del policy["roles"]["copilot:task"]
        constraints.write_text(json.dumps(policy))
        (self.skill / "profiles.json").write_text(json.dumps(PROFILES))
        self.plan.unlink()
        for name in PROFILES["skills"]:
            skill = self.repo / f"skills/{name}/SKILL.md"
            skill.parent.mkdir(exist_ok=True)
            skill.write_text(f"---\nname: {name}\ndescription: Example.\n---\n")
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = (self.skill / "references/scorecard.md").read_text()
        self.assertNotIn("copilot:task", report)
        self.assertIn("Build, test and CI runs", report)
        picks = json.loads((self.skill / "references/skill-headers.json").read_text())
        self.assertEqual({key: row["role"] for key, row in picks["skills"].items()}, PROFILES["skills"])

    def test_uncontrolled_effort_is_null_not_advertised_none_through_projection_and_repeat(self):
        leaderboard = json.loads((self.recorded / "leaderboard.json").read_text())
        leaderboard["models"][0]["shortName"] = "Alpha 1"
        leaderboard["models"][1]["shortName"] = "Beta 2 (none)"
        leaderboard["browser"]["rows"][0]["name"] = "Alpha 1"
        leaderboard["browser"]["rows"][1]["name"] = "Beta 2 (none)"
        (self.recorded / "leaderboard.json").write_text(json.dumps(leaderboard))
        for filename in ("models-copilot.json", "models-git-loopy.json"):
            path = self.recorded / filename
            data = json.loads(path.read_text())
            for raw in data["raw_models"]:
                if raw["id"] == "alpha-1":
                    raw.pop("supportedReasoningEfforts")
                elif raw["id"] == "beta-2":
                    raw["supportedReasoningEfforts"] = ["none"]
            for model in data["models"]:
                if model["id"] == "alpha-1":
                    model.update(efforts=[], effort_configurable=False, effort_control="none")
                elif model["id"] == "beta-2":
                    model["efforts"] = ["none"]
            path.write_text(json.dumps(data))
        constraints = self.recorded / "role-constraints.json"
        data = json.loads(constraints.read_text())
        for role in data["roles"].values():
            role["allowed"] = [
                {"model": model, "effort": effort, "context": tier}
                for model, effort in (("alpha-1", None), ("beta-2", "none"), ("gamma-3", "low"))
                for tier in ("default", "long_context")]
        constraints.write_text(json.dumps(data))
        self.plan.write_text("---\nname: plan\ndescription: Plan.\nmodel: old-model\neffort: high\n---\n")
        agents = self.repo / ".github/agents"
        agents.mkdir(parents=True)
        agent = agents / "plan.agent.md"
        agent.write_text("---\nname: plan\nreasoning-effort: high\n---\nPreserve this instruction.\n")
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        picks = json.loads((self.skill / "references/skill-headers.json").read_text())
        self.assertIsNone(picks["skills"]["plan"]["effort"])
        self.assertEqual(picks["models"]["alpha-1"]["efforts"], [])
        self.assertEqual(picks["models"]["beta-2"]["efforts"], ["none"])
        self.assertIn("effort: null\n", self.plan.read_text())
        self.assertNotIn("reasoning-effort:", agent.read_text())
        self.assertNotIn("--reasoning-effort", agent.read_text())
        self.assertIn("Preserve this instruction.", agent.read_text())
        before = {p: p.read_bytes() for p in (self.plan, agent, self.skill / "references/skill-headers.json")}
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual({p: p.read_bytes() for p in before}, before)

    def test_role_priorities_choose_quality_for_planning_and_speed_for_commands(self):
        path = self.skill / "profiles.json"
        profiles = json.loads(path.read_text())
        profiles["roles"] = {key: profiles["roles"][key]
                             for key in ("copilot:task", "git-loopy:planning")}
        profiles["sdlc"] = []
        path.write_text(json.dumps(profiles))
        path = self.recorded / "leaderboard.json"
        data = json.loads(path.read_text())
        data["models"][0].update(terminalBench40=0.9, gdpvalNormalized=0.9,
                                 lcr=0.9, hle=0.9)
        data["models"][1].update(terminalBench40=0.2, gdpvalNormalized=0.2,
                                 lcr=0.2, hle=0.2)
        data["models"][1].update(intelligenceIndex=53,
                                 medianTimeToFirstAnswerTokenSeconds=1,
                                 medianTimeToFirstTokenSeconds=1,
                                 medianEndToEndResponseTimeSeconds=6)
        data["browser"]["rows"][1]["cells"] = ["53", "$0.50", "100", "1.00", "6.00"]
        data["models"][2]["intelligenceIndex"] = 20
        data["browser"]["rows"][2]["cells"][0] = "20"
        path.write_text(json.dumps(data))
        command = ["bash", str(self.skill / "scripts/build.sh"), "--git-loopy", str(self.loopy),
                   "--main-model", "alpha-1", "--run-dir", str(self.recorded)]
        before = self.plan.read_bytes()
        preview = subprocess.run([*command, "report-only"], capture_output=True, text=True, env=self.env)
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        self.assertIn('"copilot:task": "beta-2 high', preview.stdout)
        self.assertIn('"git-loopy:planning": "alpha-1 high', preview.stdout)
        self.assertEqual(self.plan.read_bytes(), before)
        proposal = json.loads((self.recorded / "skill-headers.json").read_text())["skills"]
        refreshed = subprocess.run(command, capture_output=True, text=True, env=self.env)
        self.assertEqual(refreshed.returncode, 0, refreshed.stdout + refreshed.stderr)
        self.assertEqual(json.loads((self.skill / "references/skill-headers.json").read_text())["skills"],
                         proposal)

    def test_quality_floor_precedes_speed_and_no_qualifier_preserves_targets(self):
        profiles_path = self.skill / "profiles.json"
        profiles = json.loads(profiles_path.read_text())
        profiles.update(roles={"copilot:task": profiles["roles"]["copilot:task"]},
                        skills={"plan": "copilot:task"}, sdlc=[])
        profiles_path.write_text(json.dumps(profiles))
        path = self.recorded / "leaderboard.json"
        data = json.loads(path.read_text())
        data["models"][2].update(intelligenceIndex=29, medianTimeToFirstAnswerTokenSeconds=0.1,
                                 medianTimeToFirstTokenSeconds=0.1, medianEndToEndResponseTimeSeconds=0.2)
        data["browser"]["rows"][2]["cells"] = ["29", "$0.50", "100", "0.10", "0.20"]
        path.write_text(json.dumps(data))
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("model: gamma-3", self.plan.read_text())
        report = (self.skill / "references/scorecard.md").read_text()
        self.assertIn("below role quality floor", report)
        profiles["roles"]["copilot:task"]["band"] = [90, 100]
        profiles_path.write_text(json.dumps(profiles))
        before = {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                  if p.is_file() and ".git" not in p.parts}
        result = self.build()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("no qualifying candidate", result.stderr)
        self.assertEqual(before, {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                                  if p.is_file() and ".git" not in p.parts})

    def test_unmeasured_role_can_only_keep_an_allowed_supported_incumbent(self):
        path = self.skill / "profiles.json"
        profiles = json.loads(path.read_text())
        profiles.update(roles={"git-loopy:planning": profiles["roles"]["git-loopy:planning"]}, sdlc=[])
        path.write_text(json.dumps(profiles))
        self.assertEqual(self.build().returncode, 0)
        initial = self.plan.read_bytes()
        path = self.recorded / "leaderboard.json"
        board = json.loads(path.read_text())
        for i, model in enumerate(board["models"]):
            model["shortName"] = board["browser"]["rows"][i]["name"] = f"Unrelated {i}"
        path.write_text(json.dumps(board))
        kept = self.build()
        self.assertEqual(kept.returncode, 0, kept.stderr)
        self.assertEqual(self.plan.read_bytes(), initial)
        self.assertIn("unscored", (self.recorded / "scorecard.md").read_text())
        self.assertEqual(json.loads((self.recorded / "comparison.json").read_text())["run_defaults"], {})
        path = self.recorded / "role-constraints.json"
        constraints = json.loads(path.read_text())
        constraints["roles"]["git-loopy:planning"]["allowed"] = []
        path.write_text(json.dumps(constraints))
        blocked = self.build()
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("no qualifying candidate", blocked.stderr)
        self.assertEqual(self.plan.read_bytes(), initial)

    def test_recorded_inventory_provenance_is_not_inferred_from_its_filename(self):
        path = self.recorded / "models-git-loopy.json"
        original = json.loads(path.read_text())
        before = self.plan.read_bytes()
        for field, value in (("harness", "copilot-cli"), ("source", "public catalog"),
                             ("account", {"authenticated": False}), ("raw_models", []),
                             ("cli_identity", {})):
            with self.subTest(field=field):
                path.write_text(json.dumps({**original, field: value}))
                result = self.build()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("inventory not verified", result.stderr)
                self.assertEqual(self.plan.read_bytes(), before)
                self.assertFalse((self.skill / "references/skill-headers.json").exists())

    def test_inconclusive_evidence_keeps_only_a_qualifying_supported_incumbent(self):
        path = self.skill / "profiles.json"
        profiles = json.loads(path.read_text())
        profiles.update(roles={"git-loopy:planning": profiles["roles"]["git-loopy:planning"]}, sdlc=[])
        path.write_text(json.dumps(profiles))
        self.assertEqual(self.build().returncode, 0)
        decision = self.recorded / "decision.json"
        decision.write_text(json.dumps({"profiles": {"p": {"model": "beta-2", "effort": "high"}},
                                        "git_loopy": {"planning": "p"}}))
        projected = subprocess.run(
            [sys.executable, str(self.repo / "skills/model-scorecard/scripts/sync_skill_headers.py"),
             "--skills-repo", str(self.repo), "--decision", str(decision), "--write"],
            capture_output=True, text=True)
        self.assertEqual(projected.returncode, 0, projected.stderr)
        leaderboard_path = self.recorded / "leaderboard.json"
        leaderboard = json.loads(leaderboard_path.read_text())
        leaderboard["models"][1]["intelligenceIndex"] = 53
        leaderboard["browser"]["rows"][1]["cells"][0] = "53"
        leaderboard_path.write_text(json.dumps(leaderboard))
        command = ["bash", str(self.skill / "scripts/build.sh"), "--git-loopy", str(self.loopy),
                   "--main-model", "alpha-1", "--run-dir", str(self.recorded)]
        preview = subprocess.run([*command, "report-only"], capture_output=True, text=True, env=self.env)
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        proposed = json.loads((self.recorded / "skill-headers.json").read_text())["skills"]
        self.assertEqual(proposed["plan"]["model"], "beta-2")
        report = (self.recorded / "scorecard.md").read_text()
        self.assertIn("retained qualifying incumbent", report)
        self.assertIn("inconclusive", report)
        self.assertIn("missing", report)
        self.assertIn("proxy", report)
        self.assertIn("not local measured performance", report)
        self.assertEqual(self.build().returncode, 0)
        self.assertIn("model: beta-2", self.plan.read_text())
        leaderboard["models"][0].update(intelligenceIndexIsEstimated=True,
                                         measurementConditions={"workload": "recorded public run A"})
        leaderboard["models"][1]["measurementConditions"] = {"workload": "recorded public run B"}
        leaderboard_path.write_text(json.dumps(leaderboard))
        estimated = subprocess.run([*command, "report-only"], capture_output=True, text=True, env=self.env)
        self.assertEqual(estimated.returncode, 0, estimated.stdout + estimated.stderr)
        report = (self.recorded / "scorecard.md").read_text()
        self.assertIn("II estimated", report)
        self.assertIn("recorded measurement conditions differ", report)
        self.assertEqual(json.loads((self.recorded / "skill-headers.json").read_text())["skills"]["plan"]["model"],
                         "beta-2")
        for harness, filename in (("copilot-cli", "models-copilot.json"), ("sdk", "models-git-loopy.json")):
            fixture = listing(("alpha-1", ["high"], "enabled"), ("beta-2", ["high"], "disabled"),
                              ("gamma-3", ["low"], "enabled"))
            (self.recorded / filename).write_text(json.dumps(observation(harness, fixture)))
        preview = subprocess.run([*command, "report-only"], capture_output=True, text=True, env=self.env)
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        self.assertEqual(json.loads((self.recorded / "skill-headers.json").read_text())["skills"]["plan"]["model"],
                         "alpha-1")
        self.assertIn("incumbent ineligible", (self.recorded / "scorecard.md").read_text())
        self.assertEqual(self.build().returncode, 0)
        self.assertIn("model: alpha-1", self.plan.read_text())

    def test_partial_inventory_never_promotes_an_unknown_or_denied_choice(self):
        source = InventoryCommand()
        source.setUp()
        self.addCleanup(source.doCleanups)
        path = self.skill / "profiles.json"
        profiles = json.loads(path.read_text())
        profiles.update(roles={"git-loopy:planning": profiles["roles"]["git-loopy:planning"]}, sdlc=[])
        path.write_text(json.dumps(profiles))
        for harness, filename in (("copilot-cli", "models-copilot.json"), ("sdk", "models-git-loopy.json")):
            source.responses[harness]["models"] = [
                source.model("alpha-1", policy=None), source.model("beta-2", policy={"state": "unconfigured"}),
                source.model("delta-4", policy={"state": "disabled"})]
            result = source.run_inventory(harness=harness)
            self.assertEqual(result.returncode, 0, result.stderr)
            shutil.copy2(source.output, self.recorded / filename)
        result = self.build(main_model="beta-2")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = (self.recorded / "scorecard.md").read_text()
        self.assertNotIn("delta-4", report)
        self.assertNotIn("alpha-1", report)
        self.assertIn("model: beta-2", self.plan.read_text())

    def test_recorded_preview_reinterprets_only_an_exact_prior_omitted_policy_capture(self):
        path = self.recorded / "models-copilot.json"
        saved = json.loads(path.read_text())
        # A prior roster capture could have no selectable rows under the old rule.
        for row in saved["raw_models"]:
            del row["policy"]
        for model in saved["models"]:
            model.update(policy=None, policy_issue="missing policy state", eligible=False, selectable=False)
        path.write_text(json.dumps(saved))
        before = path.read_bytes()
        command = ["bash", str(self.skill / "scripts/build.sh"), "report-only", "--git-loopy", str(self.loopy),
                   "--main-model", "alpha-1", "--run-dir", str(self.recorded)]
        result = subprocess.run(command, capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("| general-purpose | `beta-2` |", (self.recorded / "scorecard.md").read_text())
        self.assertEqual(path.read_bytes(), before)
        changed = json.loads(before)
        changed["models"][1]["efforts"] = ["low"]
        for invalid in (changed, {**saved, "schema_version": True}):
            path.write_text(json.dumps(invalid))
            rejected = subprocess.run(command, capture_output=True, text=True, env=self.env)
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("inventory not verified", rejected.stderr)

    def test_recorded_role_access_overrules_supported_incumbent_and_speed(self):
        path = self.skill / "profiles.json"
        profiles = json.loads(path.read_text())
        profiles.update(roles={"git-loopy:planning": profiles["roles"]["git-loopy:planning"]}, sdlc=[])
        path.write_text(json.dumps(profiles))
        self.assertEqual(self.build().returncode, 0)
        path = self.recorded / "role-constraints.json"
        constraints = json.loads(path.read_text())
        constraints["roles"]["git-loopy:planning"]["allowed"] = [
            {"model": "beta-2", "effort": "high", "context": "default"}]
        path.write_text(json.dumps(constraints))
        preview = subprocess.run(
            ["bash", str(self.skill / "scripts/build.sh"), "report-only", "--git-loopy", str(self.loopy),
             "--main-model", "alpha-1", "--run-dir", str(self.recorded)],
            capture_output=True, text=True, env=self.env)
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        self.assertEqual(json.loads((self.recorded / "skill-headers.json").read_text())["skills"]["plan"]["model"],
                         "beta-2")
        self.assertIn("incumbent ineligible", (self.recorded / "scorecard.md").read_text())
        self.assertEqual(self.build().returncode, 0)
        self.assertIn("model: beta-2", self.plan.read_text())
        before = self.plan.read_bytes()
        constraints["roles"]["git-loopy:planning"]["allowed"] = []
        path.write_text(json.dumps(constraints))
        result = self.build()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("no qualifying candidate", result.stderr)
        self.assertEqual(self.plan.read_bytes(), before)

    def test_skill_incumbent_cannot_borrow_eligibility_from_the_sdk_harness(self):
        path = self.skill / "profiles.json"
        profiles = json.loads(path.read_text())
        profiles.update(roles={"git-loopy:planning": profiles["roles"]["git-loopy:planning"]}, sdlc=[])
        path.write_text(json.dumps(profiles))
        (self.loopy / "git-loopy/config.toml").write_text(
            '[routing.planning]\nmodel = "beta-2"\neffort = "high"\n')
        self.assertEqual(self.build().returncode, 0)
        self.assertIn("model: beta-2", self.plan.read_text())
        path = self.recorded / "models-copilot.json"
        path.write_text(json.dumps(observation("copilot-cli", listing(("alpha-1", ["high"], "enabled")))))
        command = ["bash", str(self.skill / "scripts/build.sh"), "--git-loopy", str(self.loopy),
                   "--main-model", "alpha-1", "--run-dir", str(self.recorded)]
        preview = subprocess.run([*command, "report-only"], capture_output=True, text=True, env=self.env)
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        self.assertIn('"git-loopy:planning": "beta-2 high', preview.stdout)
        self.assertEqual(json.loads((self.recorded / "skill-headers.json").read_text())["skills"]["plan"]["model"],
                         "alpha-1")
        self.assertIn("incumbent ineligible", (self.recorded / "scorecard.md").read_text())
        self.assertEqual(self.build().returncode, 0)
        self.assertIn("model: alpha-1", self.plan.read_text())

    def test_invalid_role_constraints_stop_fresh_capture_before_harness_calls(self):
        (self.skill / "scripts/list_models.py").write_text("raise SystemExit('INVENTORY MUST NOT RUN')\n")
        constraints = self.recorded / "invalid-constraints.json"
        constraints.write_text("{}")
        browser = self.recorded / "browser.json"
        browser.write_text(json.dumps(json.loads((self.recorded / "leaderboard.json").read_text())["browser"]))
        output = Path(self.directory.name) / "new-output"
        result = subprocess.run(
            ["bash", str(self.skill / "scripts/build.sh"), "report-only", "--git-loopy", str(self.loopy),
             "--main-model", "alpha-1", "--output-dir", str(output),
             "--browser-evidence", str(browser), "--role-constraints", str(constraints)],
            capture_output=True, text=True, env=self.env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("role constraints not verified", result.stderr)
        self.assertNotIn("INVENTORY MUST NOT RUN", result.stderr)
        self.assertFalse(output.exists())

    def test_failed_capture_leaves_references_and_projections_untouched(self):
        reference = self.skill / "references/scorecard.md"
        reference.write_text("Previous scorecard.\n")
        before = self.plan.read_text()
        path = self.recorded / "leaderboard.json"
        fixture = json.loads(path.read_text())
        fixture["browser"]["status"] = "incomplete"
        path.write_text(json.dumps(fixture))
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("completed browser", result.stderr)
        self.assertEqual(reference.read_text(), "Previous scorecard.\n")
        self.assertEqual(self.plan.read_text(), before)
        self.assertFalse((self.repo / ".github/agents").exists())

    def test_decision_is_reproducible_without_the_private_run(self):
        self.assertEqual(self.build().returncode, 0)
        decision = self.repo / "private-decision.json"
        decision.write_text(json.dumps({
            "profiles": {"alternate": {"model": "beta-2", "effort": "high"}},
            "git_loopy": {"planning": "alternate"},
            "account": "PRIVATE-ACCOUNT", "evidence": "PRIVATE-RAW-LOG",
        }))
        command = [sys.executable, str(self.repo / "skills/model-scorecard/scripts/sync_skill_headers.py"),
                   "--skills-repo", str(self.repo)]
        result = subprocess.run([*command, "--decision", str(decision), "--write"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("model: beta-2\n", self.plan.read_text())
        before = {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                  if p.is_file() and ".git" not in p.parts}
        second = subprocess.run([*command, "--decision", str(decision), "--write"],
                                capture_output=True, text=True)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(before, {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                                  if p.is_file() and ".git" not in p.parts})
        decision.unlink()
        check = subprocess.run([*command, "--check"], capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        manifest = (self.skill / "references/skill-headers.json").read_text()
        self.assertEqual(json.loads(manifest)["skills"]["plan"]["model"], "beta-2")
        self.assertNotIn("PRIVATE-", manifest)
        active_before = (self.plan.read_bytes(),
                         (self.repo / ".github/agents/plan.agent.md").read_bytes(),
                         (self.skill / "references/skill-headers.json").read_bytes())
        preview = subprocess.run(
            ["bash", str(self.skill / "scripts/build.sh"), "--git-loopy", str(self.repo / "loopy"),
             "--main-model", "alpha-1", "--run-dir", str(self.recorded), "--preview"],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        self.assertIn("0 of 1 skill headers differ", preview.stdout)
        self.assertIn("retained qualifying incumbent", (self.recorded / "scorecard.md").read_text())
        self.assertEqual(active_before, (self.plan.read_bytes(),
                                        (self.repo / ".github/agents/plan.agent.md").read_bytes(),
                                        (self.skill / "references/skill-headers.json").read_bytes()))
        refreshed = self.build()
        self.assertEqual(refreshed.returncode, 0, refreshed.stdout + refreshed.stderr)
        self.assertIn("0 of 1 skill headers updated", refreshed.stdout)

    def test_installed_build_previews_then_projects_only_into_the_target_checkout(self):
        installed = Path(self.directory.name) / "installed-scorecard"
        shutil.copytree(self.skill, installed)
        (installed / "references/scorecard.md").write_text("Installed reference.\n")
        (installed / "profiles.json").write_text("Not the target checkout's profiles.\n")
        for name in ("list_models.py", "measure_context.py"):
            (installed / "scripts" / name).write_text("raise SystemExit('unexpected live capture')\n")
        command = ["bash", str(installed / "scripts/build.sh"), "--skills-repo", str(self.repo),
                   "--git-loopy", str(self.repo / "loopy"), "--main-model", "alpha-1",
                   "--run-dir", str(self.recorded)]
        before = {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                  if p.is_file() and ".git" not in p.parts}
        preview = subprocess.run([*command, "--preview"], capture_output=True, text=True, env=self.env)
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        self.assertIn("(no header) -> alpha-1 high 900K", preview.stdout)
        self.assertEqual(before, {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                                  if p.is_file() and ".git" not in p.parts})
        applied = subprocess.run(command, capture_output=True, text=True, env=self.env)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertIn("model: alpha-1\n", self.plan.read_text())
        self.assertTrue((self.skill / "references/scorecard.md").exists())
        self.assertTrue((self.skill / "references/skill-headers.json").exists())
        self.assertEqual((installed / "references/scorecard.md").read_text(), "Installed reference.\n")
        self.assertFalse((installed / "references/skill-headers.json").exists())

    def test_recorded_build_rechecks_browser_rows_instead_of_trusting_success_counts(self):
        path = self.recorded / "leaderboard.json"
        original = json.loads(path.read_text())
        for case in ("incomplete", "four", "duplicate", "conflict", "summary-conflict", "missing-page", "html-only"):
            with self.subTest(case=case):
                fixture = json.loads(json.dumps(original))
                if case == "incomplete":
                    fixture["browser"]["status"] = "incomplete"
                elif case == "four":
                    fixture["browser"]["rows"].pop()
                elif case == "duplicate":
                    fixture["browser"]["rows"][-1] = fixture["browser"]["rows"][0]
                elif case == "conflict":
                    fixture["browser"]["rows"][0]["cells"][-1] = "99.99"
                elif case == "summary-conflict":
                    fixture["verification"]["conflicts"] = 1
                elif case == "missing-page":
                    del fixture["page"]
                    del fixture["browser"]["page"]
                else:
                    del fixture["browser"]
                path.write_text(json.dumps(fixture))
                before = {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                          if p.is_file() and ".git" not in p.parts}
                result = self.build()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("capture not verified", result.stderr)
                self.assertEqual(before, {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                                          if p.is_file() and ".git" not in p.parts})

    def test_report_only_stages_outside_targets_and_matches_normal_refresh(self):
        (self.repo / "unrelated.txt").write_text("keep this local edit\n")
        command = ["bash", str(self.skill / "scripts/build.sh"), "--skills-repo", str(self.repo),
                   "--git-loopy", str(self.repo / "loopy"), "--main-model", "alpha-1"]
        before = {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                  if p.is_file() and ".git" not in p.parts}
        preview = subprocess.run(
            [*command, "report-only", "--run-dir", str(self.recorded)],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        proposed = (self.recorded / "skill-headers.json").read_bytes()
        self.assertIn("Unapplied", (self.recorded / "scorecard.md").read_text())
        self.assertEqual(before, {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                                  if p.is_file() and ".git" not in p.parts})
        applied = subprocess.run([*command, "--run-dir", str(self.recorded)],
                                 capture_output=True, text=True, env=self.env)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        effective = json.loads((self.skill / "references/skill-headers.json").read_text())
        self.assertEqual(effective["skills"], json.loads(proposed)["skills"])
        self.assertEqual((self.repo / "unrelated.txt").read_text(), "keep this local edit\n")
        after = {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                 if p.is_file() and ".git" not in p.parts}
        self.assertEqual(set(after) - set(before), {
            Path(".github/agents/plan.agent.md"),
            Path("skills/model-scorecard/references/skill-headers.json"),
            Path("skills/model-scorecard/references/scorecard.md"),
        })
        self.assertEqual({name for name in before if before[name] != after[name]}, {Path("skills/plan/SKILL.md")})
        second = subprocess.run([*command, "report-only", "--run-dir", str(self.recorded)],
                                capture_output=True, text=True, env=self.env)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("0 of 1 skill headers", second.stdout)
        self.assertIn("0 of 1 skill agents", second.stdout)
        self.assertEqual(after, {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                                if p.is_file() and ".git" not in p.parts})

    def test_preflight_gates_missing_prerequisites_and_unsafe_staging_before_capture(self):
        (self.skill / "scripts/capture_leaderboard.py").write_text("raise SystemExit('CAPTURE MUST NOT RUN')\n")
        command = ["bash", str(self.skill / "scripts/build.sh"), "--skills-repo", str(self.repo),
                   "--git-loopy", str(self.loopy), "--main-model", "alpha-1"]
        outside = Path(self.directory.name) / "new-output"
        for options, diagnostic in (
            (["--main-model", ""], "concrete"),
            (["--main-model", "auto"], "concrete"),
            (["--git-loopy", str(self.repo / "missing")], "git-loopy"),
            (["--skills-repo", str(self.repo / "missing")], "--skills-repo"),
            (["--run-dir", str(self.skill / "references")], "outside"),
            (["--output-dir", str(self.repo / "private-run")], "outside"),
            (["--output-dir", str(self.loopy / "private-run")], "outside"),
            (["--output-dir", str(self.repo)], "outside"),
            ([], "--output-dir"),
        ):
            with self.subTest(options=options):
                result = subprocess.run([*command, *options], env=self.env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(diagnostic, result.stderr)
                self.assertNotIn("CAPTURE MUST NOT RUN", result.stderr)
                self.assertFalse(outside.exists())
        link = Path(self.directory.name) / "linked-output"
        link.symlink_to(self.skill / "references", target_is_directory=True)
        unsafe = subprocess.run([*command, "--output-dir", str(link)],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(unsafe.returncode, 2)
        self.assertIn("outside", unsafe.stderr)

    def test_standalone_fresh_capture_reuses_each_authenticated_harness_once(self):
        constraints_path = self.recorded / "role-constraints.json"
        constraints = json.loads(constraints_path.read_text())
        constraints["roles"]["git-loopy:planning"]["allowed"] = [
            {"model": "beta-2", "effort": "high", "context": "default"}]
        constraints_path.write_text(json.dumps(constraints))
        installed = Path(self.directory.name) / "standalone-scorecard"
        shutil.copytree(self.skill, installed)
        leaderboard = json.loads((self.recorded / "leaderboard.json").read_text())
        page = Path(self.directory.name) / "leaderboard.html"
        page.write_text(Capture().page(leaderboard["models"]))
        browser = Path(self.directory.name) / "browser.json"
        browser.write_text(json.dumps({**leaderboard["browser"], "page": page.as_uri()}))
        inventories = {
            harness: observation(harness, self.models, version)
            for harness, version in (("copilot-cli", "1.2.3"), ("sdk", "4.5.6"))
        }
        calls = Path(self.directory.name) / "inventory-calls.jsonl"
        (installed / "scripts/list_models.py").write_text(
            "import json, sys\nfrom pathlib import Path\n"
            "harness = sys.argv[sys.argv.index('--harness') + 1]\n"
            f"with Path({str(calls)!r}).open('a') as log: log.write(harness + '\\n')\n"
            f"data = {inventories!r}[harness]\n"
            "Path(sys.argv[sys.argv.index('--out') + 1]).write_text(json.dumps(data))\n"
        )
        output = Path(self.directory.name) / "fresh-output"
        command = ["bash", str(installed / "scripts/build.sh"), "--skills-repo", str(self.repo),
                   "--git-loopy", str(self.loopy), "--main-model", "alpha-1"]
        result = subprocess.run(
            [*command, "report-only", "--output-dir", str(output), "--browser-evidence", str(browser),
             "--role-constraints", str(self.recorded / "role-constraints.json"),
             "--leaderboard-url", page.as_uri()], env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(calls.read_text().splitlines(), ["copilot-cli", "sdk"])
        self.assertEqual((output / "role-constraints.json").read_bytes(), constraints_path.read_bytes())
        fresh_picks = json.loads((output / "skill-headers.json").read_text())["skills"]
        self.assertEqual(fresh_picks["plan"]["model"], "beta-2")
        report = (output / "scorecard.md").read_text()
        self.assertIn("1.2.3", report)
        self.assertIn("4.5.6", report)
        self.assertEqual(json.loads((output / "leaderboard.json").read_text())["verification"]["conflicts"], 0)
        replay = subprocess.run([*command, "--run-dir", str(output)],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(replay.returncode, 0, replay.stdout + replay.stderr)
        self.assertEqual(calls.read_text().splitlines(), ["copilot-cli", "sdk"])
        self.assertIn("model: beta-2", self.plan.read_text())
        self.assertEqual(json.loads((self.skill / "references/skill-headers.json").read_text())["skills"],
                         fresh_picks)

    def test_build_reuses_the_shared_run_capture_without_relisting_either_harness(self):
        fixture = InventoryCommand()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for harness in fixture.responses:
            fixture.responses[harness]["models"] = [
                fixture.model(model["id"], supportedReasoningEfforts=model["efforts"])
                for model in self.models["models"]]
        captured = fixture.run_inventory()
        self.assertEqual(captured.returncode, 0, captured.stderr)
        observations = json.loads(fixture.output.read_text())["observations"]
        leaderboard = json.loads((self.recorded / "leaderboard.json").read_text())
        page = Path(self.directory.name) / "leaderboard.html"
        page.write_text(Capture().page(leaderboard["models"]))
        browser = Path(self.directory.name) / "browser.json"
        browser.write_text(json.dumps({**leaderboard["browser"], "page": page.as_uri()}))
        output = Path(self.directory.name) / "reused"
        env = {**self.env, **fixture.env,
               "PATH": self.env["PATH"].split(os.pathsep)[0] + os.pathsep + fixture.env["PATH"]}
        result = subprocess.run([
            sys.executable, str(self.skill / "scripts/build.py"), "report-only",
            "--skills-repo", str(self.repo), "--git-loopy", str(self.loopy),
            "--main-model", "alpha-1", "--output-dir", str(output),
            "--browser-evidence", str(browser), "--leaderboard-url", page.as_uri(),
            "--role-constraints", str(self.recorded / "role-constraints.json"),
            "--reuse", str(fixture.output),
        ], cwd=fixture.root, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(fixture.capture_counts(), {"copilot-cli": 1, "sdk": 1})
        for harness, filename in (("copilot-cli", "models-copilot.json"), ("sdk", "models-git-loopy.json")):
            self.assertEqual(json.loads((output / filename).read_text()), observations[harness])
        picks = json.loads((output / "skill-headers.json").read_text())["skills"]
        self.assertEqual(picks["plan"]["model"], "alpha-1")
        self.assertEqual(self.plan.read_text(), "---\nname: plan\ndescription: Plan.\n---\n")

    def test_context_fit_uses_observations_threshold_and_the_decided_model(self):
        profiles_path = self.skill / "profiles.json"
        profiles = json.loads(profiles_path.read_text())
        profiles["roles"]["git-loopy:planning"]["working_set_k"] = 100
        profiles_path.write_text(json.dumps(profiles))
        command = ["bash", str(self.skill / "scripts/build.sh"), "--skills-repo", str(self.repo),
                   "--git-loopy", str(self.repo / "loopy"), "--main-model", "alpha-1",
                   "--run-dir", str(self.recorded)]
        for n, demand, role, expected_need, context, source in (
            (4, 300000, {}, 100000, "200K", "git-loopy:planning profile estimate"),
            (4, 300000, {"n": 5, "p95": 180000}, 180000, "900K", "git-loopy:planning p95 of 5 runs"),
            (5, 160000, {}, 160000, "200K", "p95 of 5 /plan runs"),
            (5, 160001, {}, 160001, "900K", "p95 of 5 /plan runs"),
        ):
            with self.subTest(n=n, demand=demand, role=role):
                (self.recorded / "working-sets.json").write_text(json.dumps({
                    "skills": {"plan": {"n": n, "p95": demand}},
                    "roles": {"git-loopy:planning": role}, "compaction": {"ratio": 0.8},
                }))
                result = subprocess.run(command, capture_output=True, text=True, env=self.env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                entry = json.loads((self.skill / "references/skill-headers.json").read_text())["skills"]["plan"]
                self.assertEqual((entry["need"], entry["context"], entry["need_source"]),
                                 (expected_need, context, source))
        manifest_path = self.skill / "references/skill-headers.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["models"]["beta-2"].update(default_cap=400000, long_cap=None)
        manifest_path.write_text(json.dumps(manifest))
        decision = self.recorded / "decision.json"
        decision.write_text(json.dumps({"profiles": {"p": {"model": "beta-2", "effort": "high"}},
                                        "git_loopy": {"planning": "p"}}))
        project = [sys.executable, str(self.repo / "skills/model-scorecard/scripts/sync_skill_headers.py"),
                   "--skills-repo", str(self.repo), "--decision", str(decision), "--write"]
        result = subprocess.run(project, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("model: beta-2\neffort: high\ncontext: 400K", self.plan.read_text())
        manifest = json.loads(manifest_path.read_text())
        manifest["skills"]["plan"]["need"] = 500000
        manifest_path.write_text(json.dumps(manifest))
        result = subprocess.run(project, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("unmet demand: 100000 tokens", result.stdout)
        self.assertIn("--context default", (self.repo / ".github/agents/plan.agent.md").read_text())

    def test_invalid_projection_inputs_leave_every_managed_file_unchanged(self):
        self.assertEqual(self.build().returncode, 0)
        manifest_path = self.skill / "references/skill-headers.json"
        original = json.loads(manifest_path.read_text())
        command = [sys.executable, str(self.repo / "skills/model-scorecard/scripts/sync_skill_headers.py"),
                   "--skills-repo", str(self.repo), "--write"]
        for field, value in (("need", -1), ("need", float("nan")), ("role", [])):
            with self.subTest(field=field, value=value):
                manifest = json.loads(json.dumps(original))
                manifest["skills"]["plan"][field] = value
                manifest_path.write_text(json.dumps(manifest))
                before = {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                          if p.is_file() and ".git" not in p.parts}
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(before, {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*")
                                          if p.is_file() and ".git" not in p.parts})

    def test_interrupted_projection_reports_the_exact_partial_state(self):
        self.assertEqual(self.build().returncode, 0)
        manifest_path = self.skill / "references/skill-headers.json"
        manifest_before = manifest_path.read_bytes()
        decision = self.recorded / "decision.json"
        decision.write_text(json.dumps({"profiles": {"p": {"model": "beta-2", "effort": "high"}},
                                        "git_loopy": {"planning": "p"}}))
        faults = Path(self.directory.name) / "filesystem-fault"
        faults.mkdir()
        (faults / "sitecustomize.py").write_text(
            "import os\n"
            "replace = os.replace\n"
            "def recorded_failure(source, target):\n"
            "    if str(target).endswith('/references/skill-headers.json'):\n"
            "        raise OSError('recorded manifest rename failure')\n"
            "    return replace(source, target)\n"
            "os.replace = recorded_failure\n"
        )
        result = subprocess.run(
            [sys.executable, str(self.repo / "skills/model-scorecard/scripts/sync_skill_headers.py"),
             "--skills-repo", str(self.repo), "--decision", str(decision), "--write"],
            capture_output=True, text=True,
            env={**self.env, "PYTHONPATH": str(faults), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("2 writes completed; 1 targets unapplied", result.stderr)
        self.assertIn("written: skills/plan/SKILL.md", result.stderr)
        self.assertIn("written: .github/agents/plan.agent.md", result.stderr)
        self.assertEqual(manifest_path.read_bytes(), manifest_before)
        self.assertIn("model: beta-2\n", self.plan.read_text())
        self.assertIn("model: beta-2\n", (self.repo / ".github/agents/plan.agent.md").read_text())

    def test_report_names_unmet_prompt_demand_without_claiming_a_larger_cap(self):
        (self.recorded / "working-sets.json").write_text(json.dumps({
            "captured_at": "fixture-local-history",
            "skills": {"plan": {"n": 5, "p95": 1000000}}, "roles": {},
        }))
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = (self.skill / "references/scorecard.md").read_text()
        self.assertIn("Unmet prompt demand", report)
        self.assertIn("plan: 1000K needed; 900K supported", report)
        self.assertIn("fixture-local-history", report)
        self.assertIn("context: 900K", self.plan.read_text())

    def test_scoring_alone_does_not_replace_the_active_manifest(self):
        self.assertEqual(self.build().returncode, 0)
        manifest_path = self.skill / "references/skill-headers.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["skills"]["plan"]["selection_source"] = "user"
        manifest_path.write_text(json.dumps(manifest))
        before = manifest_path.read_bytes()
        command = [sys.executable, str(self.skill / "scripts/score.py"), "--run-dir", str(self.recorded),
                   "--main-model", "alpha-1", "--out", str(self.recorded / "direct-scorecard.md"),
                   "--skills-root", str(self.repo / "skills")]
        scored = subprocess.run(command, capture_output=True, text=True, env=self.env)
        self.assertEqual(scored.returncode, 0, scored.stdout + scored.stderr)
        self.assertEqual(manifest_path.read_bytes(), before)
        self.assertTrue((self.recorded / "proposed-skill-headers.json").exists())
        rejected = subprocess.run([*command, "--headers-out", str(manifest_path)],
                                  capture_output=True, text=True, env=self.env)
        self.assertEqual(rejected.returncode, 2, rejected.stdout + rejected.stderr)
        self.assertEqual(manifest_path.read_bytes(), before)

    def test_direct_report_only_cannot_stage_in_managed_targets_or_through_links(self):
        destination = self.repo / "skills/plan/new-proposal.json"
        command = [sys.executable, str(self.skill / "scripts/score.py"), "--run-dir", str(self.recorded),
                   "--main-model", "alpha-1", "--report-only", "--skills-root", str(self.repo / "skills")]
        direct = subprocess.run([*command, "--out", str(destination)],
                                capture_output=True, text=True, env=self.env)
        self.assertEqual(direct.returncode, 2, direct.stdout + direct.stderr)
        self.assertIn("outside", direct.stderr)
        self.assertFalse(destination.exists())
        linked = self.recorded / "linked-report.md"
        linked.symlink_to(self.plan)
        before = self.plan.read_bytes()
        indirect = subprocess.run([*command, "--out", str(linked)],
                                  capture_output=True, text=True, env=self.env)
        self.assertEqual(indirect.returncode, 2, indirect.stdout + indirect.stderr)
        self.assertEqual(self.plan.read_bytes(), before)

    def test_direct_comparison_cannot_replace_settings_or_infer_the_session_model(self):
        settings = Path(self.directory.name) / "external-settings.json"
        settings.write_text('{"model": "alpha-1", "unrelated": "keep"}\n')
        before = settings.read_bytes()
        command = [sys.executable, str(self.skill / "scripts/score.py"), "--run-dir", str(self.recorded),
                   "--settings", str(settings), "--report-only", "--skills-root", str(self.repo / "skills")]
        missing = subprocess.run([*command, "--out", str(self.recorded / "report.md")],
                                 capture_output=True, text=True, env=self.env)
        self.assertEqual(missing.returncode, 2, missing.stdout + missing.stderr)
        self.assertIn("--main-model", missing.stderr)
        overwrite = subprocess.run([*command, "--main-model", "alpha-1", "--out", str(settings)],
                                   capture_output=True, text=True, env=self.env)
        self.assertEqual(overwrite.returncode, 2, overwrite.stdout + overwrite.stderr)
        self.assertEqual(settings.read_bytes(), before)

    def test_build_does_not_project_an_inventory_row_excluded_as_a_fixed_choice(self):
        path = self.skill / "profiles.json"
        profiles = json.loads(path.read_text())
        profiles.update(roles={"git-loopy:planning": profiles["roles"]["git-loopy:planning"]}, sdlc=[])
        path.write_text(json.dumps(profiles))
        self.models["models"][0]["fixed_choice"] = False
        for harness, name in (("copilot-cli", "models-copilot.json"), ("sdk", "models-git-loopy.json")):
            (self.recorded / name).write_text(json.dumps(observation(harness, self.models)))
        result = self.build(main_model="beta-2")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("model: beta-2\n", self.plan.read_text())
        manifest_path = self.skill / "references/skill-headers.json"
        self.assertNotIn("alpha-1", json.loads(manifest_path.read_text())["models"])
        decision = self.recorded / "decision.json"
        decision.write_text(json.dumps({"profiles": {"p": {"model": "alpha-1", "effort": "high"}},
                                        "git_loopy": {"planning": "p"}}))
        before = self.plan.read_bytes(), manifest_path.read_bytes()
        rejected = subprocess.run(
            [sys.executable, str(self.repo / "skills/model-scorecard/scripts/sync_skill_headers.py"),
             "--skills-repo", str(self.repo), "--decision", str(decision), "--write"],
            capture_output=True, text=True,
        )
        self.assertEqual(rejected.returncode, 2, rejected.stdout + rejected.stderr)
        self.assertEqual((self.plan.read_bytes(), manifest_path.read_bytes()), before)

    def test_projection_failure_is_a_failed_build_not_a_successful_report(self):
        self.assertEqual(self.build().returncode, 0)
        reference = self.skill / "references/scorecard.md"
        manifest = self.skill / "references/skill-headers.json"
        previous = reference.read_bytes(), manifest.read_bytes()
        extra = self.repo / "skills/unmapped/SKILL.md"
        extra.parent.mkdir()
        extra.write_text("---\nname: unmapped\ndescription: Missing a role.\n---\n")
        before = self.plan.read_text()
        result = self.build()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("no role is mapped for unmapped", result.stderr)
        self.assertEqual(self.plan.read_text(), before)
        self.assertEqual((reference.read_bytes(), manifest.read_bytes()), previous)


class WeightsAndNames(unittest.TestCase):
    def test_rank_order_centroid_weights(self):
        weights = scorer.roc_weights(6)
        self.assertAlmostEqual(sum(weights), 1.0)
        self.assertEqual([round(100 * w, 1) for w in weights], [40.8, 24.2, 15.8, 10.3, 6.1, 2.8])

    def test_parse_variant(self):
        self.assertEqual(scorer.parse_variant("Claude Opus 5.5 (high with fallback)"), ("Claude Opus 5.5", "high"))
        self.assertEqual(scorer.parse_variant("GPT-6.1 Sol (xhigh)"), ("GPT-6.1 Sol", "xhigh"))
        self.assertEqual(scorer.parse_variant("GPT-5.4 (non-reasoning)"), ("GPT-5.4", "none"))
        self.assertEqual(scorer.parse_variant("Grok 4.7"), ("Grok 4.7", None))
        self.assertIsNone(scorer.parse_variant("GPT-6 Sol (Daybreak Blue, max)"))
        self.assertIsNone(scorer.parse_variant("GPT-5.5 Instant (June 2026)"))
        self.assertEqual(scorer.copilot_id("GPT-5.4 mini"), "gpt-5.4-mini")


class Capture(unittest.TestCase):
    MODELS = [row("Model A (high)", 57.6, cost=5.98, tps=99.0, ttfa=704.18, e2e=709.24),
              row("Model B (low)", 41.2, cost=None, tps=None, ttfa=None, e2e=None)]

    def page(self, models=None):
        payload = json.dumps({"rows": models or [{"slug": "a", **self.MODELS[0], "x": "$undefined"}]})
        half = len(payload) // 2
        chunks = [json.dumps(payload[:half])[1:-1], json.dumps(payload[half:])[1:-1]]
        return "".join(f'<script>self.__next_f.push([1,"{c}"])</script>' for c in chunks)

    def table(self, *rows):
        body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>" for cells in rows)
        return f"<table><thead><tr><th>Model</th></tr></thead><tbody>{body}</tbody></table>"

    def test_public_capture_uses_optional_browser_checks_and_isolates_conflicting_rows(self):
        models = [row(f"Model {i}", 40 + i) for i in range(6)]
        rows = [{"name": f"Model {i}", "cells": [str(40 + i), "$0.50", "100", "5.00", "10.00"]}
                for i in range(5)]
        cases = {
            "no-browser": (None, 0, []),
            "html-declaration": ({"source": "html", "rows": rows}, 0, []),
            "incomplete": ({"status": "incomplete", "rows": rows}, 0, []),
            "few": ({"rows": rows[:4]}, 4, []),
            "duplicates": ({"rows": [rows[0]] * 5}, 1, []),
            "conflict": ({"rows": [*rows, {"name": "Model 5", "cells": ["0", "$0.50", "100"]}]}, 5, ["Model 5"]),
            "verified": ({"rows": rows}, 5, []),
        }
        with tempfile.TemporaryDirectory(dir=REPO) as directory:
            root = Path(directory)
            script = shutil.copy2(SKILL / "scripts/capture_leaderboard.py", root)
            source = root / "fixture.html"
            evidence_path = root / "browser.json"
            source.write_text(self.table(*[(entry["name"], *entry["cells"]) for entry in rows]) + self.page(models))
            for case, (evidence, matches, excluded) in cases.items():
                with self.subTest(case=case):
                    output = root / f"{case}.json"
                    output.write_text("previous verified results\n")
                    command = [sys.executable, "-I", "-S", script, "--url", source.as_uri(), "--out", str(output)]
                    if evidence is not None:
                        evidence_path.write_text(json.dumps({
                            "source": "browser", "status": "completed", "page": source.as_uri(),
                            "captured_at": "2026-12-15T12:00:00+00:00", **evidence,
                        }))
                        command.extend(["--browser-evidence", str(evidence_path)])
                    result = subprocess.run(
                        command,
                        capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    data = json.loads(output.read_text())
                    self.assertEqual(data["verification"]["rows_matched"], matches)
                    self.assertEqual(data["verification"]["excluded_models"], excluded)
                    self.assertEqual(data["models"], models)
                    if not matches:
                        self.assertNotEqual(data["verification"]["status"], "completed")

    def test_parse_models_decodes_flight_payload(self):
        models = capture.parse_models(self.page())
        self.assertEqual(models[0]["shortName"], "Model A (high)")
        self.assertIsNone(models[0]["x"])

    def test_browser_conflicts_exclude_the_variant_and_never_claim_a_match(self):
        models = [
            {"shortName": f"Model {i}", "intelligenceIndex": 40 + i,
             "intelligenceIndexCostPerTask": 0.5, "outputSpeed": 100,
             "timeToFirstToken": 5, "timeToFirstAnswerToken": 6}
            for i in range(5)
        ]
        with tempfile.TemporaryDirectory(dir=REPO) as directory:
            root = Path(directory)
            source, evidence, output = root / "page.html", root / "browser.json", root / "leaderboard.json"
            source.write_text(self.page(models))
            browser = {
                "source": "browser", "status": "completed", "page": source.as_uri(),
                "captured_at": "2026-12-15T12:00:00+00:00",
                "rows": [{"name": f"Model {i}", "cells": [str(40 + i), "$0.50", "100", "5.00", "6.00"]}
                         for i in range(5)],
            }
            evidence.write_text(json.dumps(browser))
            command = [sys.executable, "-I", "-S", str(SKILL / "scripts/capture_leaderboard.py"),
                       "--url", source.as_uri(), "--browser-evidence", str(evidence), "--out", str(output)]
            verified = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(verified.returncode, 0, verified.stderr)
            browser["rows"][0]["cells"][2] = "99"
            evidence.write_text(json.dumps(browser))
            conflict = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(conflict.returncode, 0, conflict.stderr)
            check = json.loads(output.read_text())["verification"]
            self.assertEqual(check["excluded_models"], ["Model 0"])
            self.assertEqual((check["rows_matched"], check["conflicts"]), (4, 1))

    def test_capture_checks_the_rendered_time_columns_not_hidden_speed_or_first_token(self):
        models = [
            {"shortName": f"Model {i}", "intelligenceIndex": 36.45, "intelligenceIndexCostPerTask": 1.93,
             "intelligenceIndexTimePerTask": 449.35, "timeToFirstAnswerToken": 28.9776,
             "outputSpeed": 138.1, "timeToFirstToken": 1.13}
            for i in range(6)
        ]
        with tempfile.TemporaryDirectory(dir=REPO) as directory:
            root = Path(directory)
            page, browser, output = root / "page.html", root / "browser.json", root / "leaderboard.json"
            page.write_text(self.page(models))
            browser.write_text(json.dumps({
                "source": "browser", "status": "completed", "page": page.as_uri(),
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "rows": [{"name": f"Model {i}", "cells": ["36", "$1.93", "7.5", "28.98", "1M", "Model\nProviders"]}
                         for i in range(6)],
            }))
            result = subprocess.run([sys.executable, "-I", "-S", str(SKILL / "scripts/capture_leaderboard.py"),
                                     "--url", page.as_uri(), "--browser-evidence", str(browser), "--out", str(output)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(output.read_text())["verification"]["rows_matched"], 6)
            observation = json.loads(browser.read_text())
            observation["rows"][0]["cells"] = ["36", "$1.93", "7.5", "138", "28.98", "1.13", "1M"]
            browser.write_text(json.dumps(observation))
            result = subprocess.run([sys.executable, "-I", "-S", str(SKILL / "scripts/capture_leaderboard.py"),
                                     "--url", page.as_uri(), "--browser-evidence", str(browser), "--out", str(output)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(output.read_text())["verification"]["rows_matched"], 6)

    def test_dollar_numbers_become_floats(self):
        self.assertEqual(capture._clean("$5.98"), 5.98)
        self.assertEqual(capture._clean("$$0.32"), 0.32)
        self.assertEqual(capture._clean("$D2026-10-10"), "$D2026-10-10")

    def test_resolve_follows_nested_iframes(self):
        pages = {"space": '<iframe src="static">', "static": '<iframe src="embed">', "embed": self.page()}
        self.assertEqual(capture.resolve_dataset_page("space", get=pages.__getitem__)[0], "embed")

    def test_cross_check_matches_and_conflicts(self):
        seen = self.table(("Model A (high)", "1M", "Vendor A", "58", "$5.98", "99", "704.18", "709.24"))
        result = capture.cross_check(self.MODELS, seen)
        self.assertEqual((result["matched"], result["conflicts"]), (["Model A (high)"], []))
        wrong = self.table(("Model A (high)", "12", "$1.00"), ("Unknown", "58", "$5.98", "99"))
        self.assertEqual(len(capture.cross_check(self.MODELS, wrong)["conflicts"]), 1)

    def test_cross_check_reads_time_per_task_and_first_answer_columns(self):
        current = {"shortName": "Model A (xhigh)", "intelligenceIndex": 55.31, "intelligenceIndexCostPerTask": 3.6589,
                   "intelligenceIndexTimePerTask": 622.64, "timeToFirstAnswerToken": 124.0888}
        seen = self.table(("Model A (xhigh)", "55", "$3.66", "10.4", "124.09"))
        self.assertEqual(capture.cross_check([current], seen)["matched"], ["Model A (xhigh)"])
        wrong = self.table(("Model A (xhigh)", "55", "$3.66", "99.9", "1.00"))
        self.assertEqual(len(capture.cross_check([current], wrong)["conflicts"]), 1)

    def test_cross_check_matches_split_display_names_without_borrowing_cells(self):
        models = [
            row("Model A (max)", 63.8, name="Model A (Max)", cost=6.13, intelligenceIndexTimePerTask=726),
            row("Model B (max)", 65, name="Model B (Max, Default Fallback)", cost=26.54, intelligenceIndexTimePerTask=726),
        ]
        seen = self.table(
            ("<button>Model A<!-- --> <span>Max</span></button>", "<div>64</div>", "$6.13", "12.1"),
            ("Model B<span>Max, Default Fallback</span>", "65", "$26.54", "12.1"),
        )
        self.assertEqual(capture.cross_check(models, seen), {
            "rows_seen": 2, "matched": ["Model A (max)", "Model B (max)"], "conflicts": [],
        })
        wrong = capture.cross_check(models, seen.replace("12.1", "99.9", 1))
        self.assertEqual(wrong["matched"], ["Model B (max)"])
        self.assertEqual([conflict["model"] for conflict in wrong["conflicts"]], ["Model A (max)"])

    def test_split_display_name_selects_the_right_row_when_short_names_repeat(self):
        models = [row("Model A", 58, name="Model A (Reasoning)", cost=5.98, tps=99),
                  row("Model A", 41, name="Model A Instruct")]
        seen = self.table(("Model A<span>Reasoning</span>", "58", "$5.98", "99"))
        self.assertEqual(capture.cross_check(models, seen)["matched"], ["Model A"])


class Scoring(unittest.TestCase):
    def pool(self, rows, models):
        return scorer.build_candidates(rows, listing(*models))

    def test_build_candidates_keeps_only_selectable_variants(self):
        rows = [row("Alpha 1 (high)", 50), row("Alpha 1 (max)", 52), row("Beta 2 (low)", 40),
                {**row("Gamma 3 (high)", 49), "deprecated": True}, row("Delta 4 (high)", 49)]
        pool = self.pool(rows, [("alpha-1", ["low", "high"], "enabled"), ("beta-2", ["low"], None),
                                ("gamma-3", ["high"], "enabled"), ("delta-4", ["high"], "disabled")])
        self.assertEqual(sorted((c["id"], c["effort"]) for c in pool), [("alpha-1", "high")])

    def test_build_candidates_reads_the_current_dataset_shape(self):
        current = {"shortName": "Alpha 1 (high)", "deprecated": False, "modelCreatorName": "Vendor A",
                   "intelligenceIndex": 50, "timeToFirstAnswerToken": 7.0, "timeToFirstToken": 7.0, "outputSpeed": 50.0,
                   "scores": {"terminalbench-4-0": 0.6, "artificial-analysis-long-context-reasoning": 0.8}}
        [candidate] = self.pool([current], [("alpha-1", ["high"], "enabled")])
        self.assertEqual((candidate["first_answer"], candidate["throughput"], candidate["end_to_end"]), (7.0, 50.0, 17.0))
        self.assertEqual(candidate["benchmarks"], {"terminalBench40": 0.6, "lcr": 0.8})

    def test_in_band_beats_below_floor_at_equal_speed(self):
        pool = self.pool([row("Alpha 1 (high)", 48), row("Beta 2 (high)", 40)],
                         [("alpha-1", ["high"], "enabled"), ("beta-2", ["high"], "enabled")])
        ranked = scorer.rank(ROLE, pool, scorer.build_scales(pool), [f["id"] for f in PROFILES["fields"]], None)
        self.assertEqual([c["id"] for c in ranked], ["alpha-1"])
        self.assertTrue(ranked[0]["in_band"])

    def test_faster_wins_inside_band(self):
        pool = self.pool([row("Alpha 1 (high)", 48, ttfa=60, e2e=70), row("Beta 2 (high)", 48, ttfa=5, e2e=10)],
                         [("alpha-1", ["high"], "enabled"), ("beta-2", ["high"], "enabled")])
        ranked = scorer.rank(ROLE, pool, scorer.build_scales(pool), [f["id"] for f in PROFILES["fields"]], None)
        self.assertEqual(ranked[0]["id"], "beta-2")
        self.assertTrue(all(1 <= c["score"] <= 100 for c in ranked))

    def test_rank_excludes_max_effort_and_blocked_vendor(self):
        pool = self.pool([row("Alpha 1 (max)", 50), row("Beta 2 (high)", 50, creator="Vendor B"), row("Gamma 3 (high)", 49)],
                         [("alpha-1", ["max"], "enabled"), ("beta-2", ["high"], "enabled"), ("gamma-3", ["high"], "enabled")])
        role = {**ROLE, "exclude_efforts": ["max"]}
        ranked = scorer.rank(role, pool, scorer.build_scales(pool), [f["id"] for f in PROFILES["fields"]], "Vendor B")
        self.assertEqual([c["id"] for c in ranked], ["gamma-3"])

    def test_context_fits_working_set_to_tier(self):
        pick = {"default_cap": 200000, "long_cap": 900000}
        big = {"n": 10, "p95": 180000}
        self.assertEqual(scorer.context_choice(ROLE, pick, big, 0.8)["tier"], "long_context")
        self.assertEqual(scorer.context_choice(ROLE, pick, {"n": 10, "p95": 150000}, 0.8)["tier"], "default")
        self.assertEqual(scorer.context_choice({**ROLE, "context": "default"}, pick, big, 0.8)["tier"], "default")
        estimate = scorer.context_choice(ROLE, pick, {"n": 2, "p95": 999999}, 0.8)
        self.assertEqual((estimate["need"], estimate["source"]), (100000, "profile estimate"))

    def test_context_size_writes_whole_millions_as_m(self):
        sizes = {1_000_000: "1M", 2_000_000: "2M", 922_000: "922K", 272_000: "272K", 1_048_576: "1049K"}
        self.assertEqual({tokens: scorer.context_size(tokens) for tokens in sizes}, sizes)


class SkillWorkingSets(unittest.TestCase):
    EVENTS = [
        {"type": "skill.invoked", "data": {"name": "next"}},
        {"type": "user.message", "data": {"content": "/next"}},
        {"type": "session.usage_record", "data": {"usage": {"inputTokens": 50_000}}},
        {"type": "subagent.started", "agentId": "a1", "data": {"agentName": "explore"}},
        {"type": "session.usage_record", "agentId": "a1", "data": {"usage": {"inputTokens": 90_000}}},
        {"type": "user.message", "data": {"content": "go ahead"}},
        {"type": "session.usage_record", "data": {"usage": {"inputTokens": 80_000}}},
        {"type": "user.message", "data": {"content": "/model gpt-6.1-sol"}},
        {"type": "session.usage_record", "data": {"usage": {"inputTokens": 85_000}}},
        {"type": "skill.invoked", "data": {"name": "wayfinder"}},
        {"type": "user.message", "data": {"content": "/wayfinder continue the map"}},
        {"type": "session.usage_record", "data": {"usage": {"inputTokens": 120_000}}},
        {"type": "skill.invoked", "data": {"name": "research"}},
        {"type": "session.usage_record", "data": {"usage": {"inputTokens": 150_000}}},
        {"type": "skill.invoked", "data": {"name": "model-scorecard"}},
        {"type": "user.message", "data": {"content": "per the results of /model-scorecard, which model?"}},
        {"type": "session.usage_record", "data": {"usage": {"inputTokens": 170_000}}},
    ]

    def test_a_run_starts_at_a_confirmed_slash_command_and_ends_at_the_next(self):
        with tempfile.TemporaryDirectory(dir=REPO) as home:
            session = Path(home) / "session-state" / "s1"
            session.mkdir(parents=True)
            (session / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in self.EVENTS))
            peaks, skill_peaks, _ = measure.scan_copilot(Path(home), 10)
        self.assertEqual(dict(skill_peaks), {"next": [85_000], "wayfinder": [170_000]})
        self.assertEqual(dict(peaks), {"copilot:explore": [90_000]})


class Skills(unittest.TestCase):
    LISTING = listing(("alpha-1", ["high"], "enabled"), ("beta-2", ["high"], "enabled"), ("gamma-3", ["low"], "enabled"))

    def test_a_skill_inherits_its_role_pick_and_fits_its_own_runs(self):
        picks = synthetic_picks()
        profiles = {**PROFILES, "skills": {"plan": "git-loopy:planning", "route": "copilot:explore", "big": "copilot:explore"}}
        working_sets = {"roles": {}, "compaction": {"ratio": 0.8}, "skills": {
            "big": {"n": 6, "p50": 1, "p95": 190_000, "max": 1},
            "route": {"n": 2, "p50": 1, "p95": 999_999, "max": 1},
        }}
        skills = scorer.recommend_skills(profiles, picks, working_sets, self.LISTING)
        for name, role_id in profiles["skills"].items():
            self.assertEqual((skills[name]["model"], skills[name]["effort"]),
                             (picks[role_id]["pick"]["id"], picks[role_id]["pick"]["effort"]))
        self.assertEqual((skills["plan"]["need"], skills["plan"]["context"]), (170_000, "900K"))
        self.assertEqual((skills["route"]["need"], skills["route"]["context"]), (82_000, "200K"))
        self.assertEqual((skills["big"]["context"], skills["big"]["need_source"]), ("900K", "p95 of 6 /big runs"))

    def test_an_unknown_role_is_refused(self):
        with self.assertRaises(SystemExit):
            scorer.recommend_skills({**PROFILES, "skills": {"x": "copilot:nope"}}, synthetic_picks(), {}, self.LISTING)

    def test_now_reads_each_skill_header(self):
        with tempfile.TemporaryDirectory(dir=REPO) as root:
            for name, header in {"a": "model: m\neffort: low\ncontext: 1M\n", "b": ""}.items():
                (Path(root) / name).mkdir()
                (Path(root) / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n{header}---\nmodel: body\n")
            self.assertEqual(scorer.current_headers(Path(root)), {"a": "m low 1M", "b": "—"})


class ProfilesAndRender(unittest.TestCase):
    def test_profiles_cover_every_role_once(self):
        roles = PROFILES["roles"]
        builtins = {f"copilot:{name}" for name in measure.BUILTINS}
        task_types = {f"git-loopy:{key}" for key in ("planning", "review", "implementation", "test", "docs", "chore", "bugfix")}
        self.assertEqual(set(roles), builtins | task_types)
        self.assertEqual([field["id"] for field in PROFILES["fields"][:2]], ["first_answer", "success"])
        for role_id, role in roles.items():
            self.assertLess(role["band"][0], role["band"][1], role_id)
            self.assertIn(role["harness"], {"copilot-cli", "git-loopy"}, role_id)
            self.assertTrue(set(role["benchmarks"]) <= set(scorer.BENCHMARKS), role_id)
            dependency = role.get("distinct_vendor_from")
            self.assertTrue(dependency in (None, "main") or dependency in roles, role_id)
        self.assertTrue(all(entry["role"] in roles for entry in PROFILES["sdlc"]))

    def test_profiles_map_every_skill_to_a_role(self):
        self.assertEqual(set(PROFILES["skills"]), tracked_skills())
        self.assertTrue(set(PROFILES["skills"].values()) <= set(PROFILES["roles"]))

    def test_render_lists_every_role_sdlc_task_and_skill(self):
        picks = synthetic_picks()
        listed = listing(("alpha-1", ["high"], "enabled"), ("beta-2", ["high"], "enabled"), ("gamma-3", ["low"], "enabled"))
        skills = scorer.recommend_skills(PROFILES, picks, {"roles": {}}, listed)
        meta = {"generated": "now", "page": "p", "captured": "c", "current_models": 3, "rows_matched": 5,
                "copilot_version": "1", "sdk_version": "2", "ratio": 0.8, "gaps": {"retired": [], "absent": []}}
        text = scorer.render(PROFILES, picks, meta, {}, skills, {})
        for role_id in PROFILES["roles"]:
            self.assertIn(f"| {role_id.split(':', 1)[1]} |", text)
        for entry in PROFILES["sdlc"]:
            self.assertIn(entry["task"], text)
        for name in PROFILES["skills"]:
            self.assertIn(f"| {name} | {PROFILES['skills'][name]} |", text)
        self.assertNotEqual(picks["copilot:rubber-duck"]["pick"]["vendor"], "Vendor A")
        document = scorer.headers_document(skills, listed, meta)
        self.assertEqual(set(document["skills"]), set(PROFILES["skills"]))
        self.assertEqual(document["models"]["alpha-1"], {"efforts": ["high"], "default_cap": 200000, "long_cap": 900000})

    def test_coverage_separates_retired_from_absent(self):
        rows = [row("Alpha 1 (high)", 50), {**row("Old 2 (high)", 40), "deprecated": True}]
        listed = listing(("alpha-1", ["high"], "enabled"), ("old-2", ["high"], "enabled"), ("new-3", [], "enabled"))
        pool = scorer.build_candidates(rows, listed)
        self.assertEqual(scorer.coverage([listed], [pool], rows), {"retired": ["old-2"], "absent": ["new-3"]})

    def test_any_field_order_scores(self):
        pool = scorer.build_candidates([row("Alpha 1 (high)", 48)], listing(("alpha-1", ["high"], "enabled")))
        reordered = ["first_answer", "success", "end_to_end", "token_appetite", "consistency", "throughput"]
        value, parts = scorer.score(pool[0], ROLE, scorer.build_scales(pool), reordered)
        self.assertTrue(1 <= value <= 100)
        self.assertEqual(set(parts), set(reordered))

    def test_recommend_refuses_unknown_fields_and_missing_main_model(self):
        pool = scorer.build_candidates([row("Alpha 1 (high)", 53)], listing(("alpha-1", ["high"], "enabled")))
        pools = {"copilot-cli": pool, "git-loopy": pool}
        bad_fields = {**PROFILES, "fields": [*PROFILES["fields"], {"id": "vibes", "label": "v", "source": "s"}]}
        with self.assertRaises(SystemExit):
            scorer.recommend(bad_fields, pools, {"roles": {}}, "alpha-1")
        with self.assertRaises(SystemExit):
            scorer.recommend(PROFILES, pools, {"roles": {}}, None)
        with self.assertRaises(SystemExit):
            scorer.recommend(PROFILES, pools, {"roles": {}}, "auto")

    def test_settings_read_as_jsonc(self):
        text = '{\n "model": "claude-x", // main\n /* block */ "path": "C:\\\\", "url": "http://a//b",\n "list": [1, 2,],\n}\n'
        self.assertEqual(
            json.loads(scorer._jsonc_to_json(text)),
            {"model": "claude-x", "path": "C:\\", "url": "http://a//b", "list": [1, 2]},
        )


if __name__ == "__main__":
    unittest.main(verbosity=1)
