#!/usr/bin/env python3
"""Dedicated authoring suite proving standalone public Skill installation (#1070).

Runs outside ``git-loopy/python/tests`` so offline Python Integration never
depends on Node/npm/npx or network package resolution. In this authoring suite,
missing required tools (``git``, ``node``, ``npm``, ``npx``) fail closed rather
than skipping.

Usage:
    python3 scripts/test-standalone-installer.py
    python3 scripts/test-standalone-installer.py --staged
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import standalone_installer_harness as harness_mod  # noqa: E402


PROVENANCE_RELPATH = "docs/skills/import-provenance.json"
INCLUDE_STAGED = os.environ.get("STANDALONE_INSTALLER_INCLUDE_STAGED") == "1"


def _default_scratch_base() -> Path:
    explicit = os.environ.get("STANDALONE_INSTALLER_SCRATCH")
    if explicit:
        return Path(explicit).expanduser().resolve()
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        return Path(xdg_cache).expanduser().resolve() / "git-loopy-standalone-tests"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "git-loopy-standalone-tests"
    return Path.home() / ".cache" / "git-loopy-standalone-tests"


def _init_disposable_candidate(root: Path, files: dict[str, str]) -> harness_mod.CandidateGitRemote:
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    work = root / "work"
    bare = root / "remote.git"
    work.mkdir(parents=True, exist_ok=False)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(work), "config", "user.name", "Test"], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(work), "config", "user.email", "test@example.invalid"], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(work), "config", "commit.gpgsign", "false"], env=clean_env, check=True)
    for rel, content in files.items():
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(work), "add", "-A"], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-q", "-m", "fixture"], env=clean_env, check=True)
    remote = harness_mod.materialize_candidate_git_remote(work, bare)
    shutil.rmtree(work)
    return remote


class FeedConfigIsolationGateTests(unittest.TestCase):
    """Run synthetic feed-isolation negative checks before any real installer call."""

    def setUp(self) -> None:
        base = _default_scratch_base()
        self.scratch = harness_mod._allocate_disposable_dir(base, "feed-gate-")
        self.addCleanup(shutil.rmtree, self.scratch, True)

    def test_00_synthetic_feed_allowlist_strips_auth_proxies_and_rejects_userinfo_tls_bypass_and_fallbacks(self) -> None:
        caller_home = self.scratch / "caller-home"
        caller_home.mkdir(parents=True)
        (caller_home / ".npmrc").write_text(
            "_auth=YmFzZTY0c2VjcmV0\n"
            "//npm.pkg.github.com/:_authToken=ghp_supersecret_token\n"
            "//registry.corp.example.invalid/:_password=secretpass\n"
            "proxy=http://proxy.corp.example.invalid:8080/\n"
            "https-proxy=http://proxy.corp.example.invalid:8443/\n"
            "script-shell=/bin/evil\n",
            encoding="utf-8",
        )
        fake_bin = self.scratch / "fake-bin"
        fake_bin.mkdir()
        ca_file = self.scratch / "corp-ca.pem"
        ca_file.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n", encoding="utf-8")
        fake_npm = fake_bin / "npm"
        fake_npm.write_text(
            "#!/bin/sh\n"
            "cat <<'EOF'\n"
            "{\n"
            '  "registry": "https://npm.corp.example.invalid/",\n'
            '  "@corp-scope:registry": "https://scoped.corp.example.invalid/",\n'
            f'  "cafile": "{ca_file}",\n'
            '  "strict-ssl": true,\n'
            '  "proxy": "http://proxy.corp.example.invalid:8080/",\n'
            '  "https-proxy": "http://proxy.corp.example.invalid:8443/",\n'
            '  "//npm.pkg.github.com/:_authToken": "ghp_supersecret_token",\n'
            '  "_auth": "YmFzZTY0c2VjcmV0"\n'
            "}\n"
            "EOF\n",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)

        cfg = harness_mod.resolve_host_feed_config(
            {
                "HOME": str(caller_home),
                "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                "UV_DEFAULT_INDEX": "https://pypi.corp.example.invalid/simple/",
                "PIP_INDEX_URL": "https://pypi.corp.example.invalid/simple/",
                "NUGET_SOURCE": "https://nuget.corp.example.invalid/v3/index.json",
                "NODE_EXTRA_CA_CERTS": str(ca_file),
                "HTTP_PROXY": "http://proxy.corp.example.invalid:8080",
                "HTTPS_PROXY": "http://proxy.corp.example.invalid:8443",
                "npm_config_proxy": "http://proxy.corp.example.invalid:8080",
                "npm_config__authToken": "ghp_supersecret_token",
            },
            query_npm=True,
        )
        iso_home = self.scratch / "iso-home"
        env = harness_mod.build_isolated_env(
            iso_home,
            npm_cache=self.scratch / "npm-cache",
            feed_config=cfg,
        )
        npmrc = (iso_home / ".npmrc").read_text(encoding="utf-8")
        self.assertIn("registry=https://npm.corp.example.invalid/", npmrc)
        self.assertIn("@corp-scope:registry=https://scoped.corp.example.invalid/", npmrc)
        self.assertIn(f"cafile={ca_file}", npmrc)
        self.assertIn("strict-ssl=true", npmrc)
        for forbidden in ("_auth", "_authToken", "ghp_supersecret", "_password", "proxy=", "script-shell"):
            self.assertNotIn(forbidden, npmrc)
        for forbidden_env in ("HTTP_PROXY", "HTTPS_PROXY", "npm_config_proxy", "npm_config__authToken"):
            self.assertNotIn(forbidden_env, env)

        for bad_env, pattern in (
            ({"npm_config_registry": "https://user:secret@npm.corp.example.invalid/"}, "userinfo"),
            ({"UV_DEFAULT_INDEX": "https://token@pypi.corp.example.invalid/simple/"}, "userinfo"),
            ({"NODE_TLS_REJECT_UNAUTHORIZED": "0"}, "disabled TLS"),
            ({"npm_config_strict_ssl": "false"}, "disabled TLS"),
            ({"UV_INSECURE_HOST": "pypi.corp.example.invalid"}, "disabled TLS"),
            ({"PIP_TRUSTED_HOST": "pypi.corp.example.invalid"}, "disabled TLS"),
            ({"GIT_SSL_NO_VERIFY": "1"}, "disabled TLS"),
            ({"UV_EXTRA_INDEX_URL": "https://fallback.example.invalid/simple/"}, "fallback"),
            ({"PIP_EXTRA_INDEX_URL": "https://fallback.example.invalid/simple/"}, "fallback"),
            ({"UV_INDEX": "https://fallback.example.invalid/simple/"}, "fallback"),
        ):
            with self.assertRaisesRegex(harness_mod.StandaloneInstallError, pattern):
                harness_mod.resolve_host_feed_config(bad_env, query_npm=False)


class StandaloneSkillInstallerSuite(unittest.TestCase):
    scratch: Path
    harness: harness_mod.StandaloneInstallerHarness
    candidate_remote: harness_mod.CandidateGitRemote
    provenance: dict
    license_sha256: str
    exercised_modes: dict[str, set[str]]

    @classmethod
    def setUpClass(cls) -> None:
        # Fail closed when required authoring tools are absent: never skip!
        harness_mod.StandaloneInstallerHarness.require_authoring_tools()
        base = _default_scratch_base()
        cls.scratch = harness_mod._allocate_disposable_dir(base, "run-")
        try:
            cls.harness = harness_mod.StandaloneInstallerHarness(cls.scratch / "harness")
            cls.candidate_remote = harness_mod.materialize_candidate_git_remote(
                REPO_ROOT,
                cls.scratch / "candidate.git",
                include_staged=INCLUDE_STAGED,
            )
            cls.provenance = json.loads(
                (REPO_ROOT / PROVENANCE_RELPATH).read_text(encoding="utf-8")
            )
            cls.license_sha256 = cls.provenance["layout"]["license_sha256"]
            cls.exercised_modes = {}
        except Exception:
            shutil.rmtree(cls.scratch, ignore_errors=True)
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.scratch, ignore_errors=True)

    def _record_mode(self, skill_name: str, *modes: str) -> None:
        self.exercised_modes.setdefault(skill_name, set()).update(modes)
        harness_mod.record_coverage_ledger(
            suite="test-standalone-installer",
            skill_name=skill_name,
            modes=modes,
        )

    def _case_dir(self, prefix: str) -> Path:
        path = harness_mod._allocate_disposable_dir(self.scratch, f"{prefix}-")
        self.addCleanup(shutil.rmtree, path, True)
        return path

    def test_authoring_suite_fails_closed_when_required_tools_are_missing(self) -> None:
        empty_dir = self._case_dir("empty-path")
        with self.assertRaisesRegex(
            harness_mod.StandaloneInstallError,
            r"missing required standalone installer authoring tool\(s\): git, node, npm, npx",
        ):
            harness_mod.StandaloneInstallerHarness.require_authoring_tools(
                {"PATH": str(empty_dir)}
            )

    def test_clean_head_candidate_preserves_exact_commit_and_tree_oid_and_supports_staged_mode(self) -> None:
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
        }
        expected_head = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            env=clean_env,
            capture_output=True,
            check=True,
            text=True,
        ).stdout.strip()
        expected_tree = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(REPO_ROOT), "rev-parse", "HEAD^{tree}"],
            env=clean_env,
            capture_output=True,
            check=True,
            text=True,
        ).stdout.strip()

        if not INCLUDE_STAGED:
            self.assertFalse(self.candidate_remote.staged)
            self.assertEqual(self.candidate_remote.commit_oid, expected_head)
            self.assertEqual(self.candidate_remote.tree_oid, expected_tree)

        # Also prove staged-change materialization on a disposable repository without mutating its HEAD or refs,
        # and verify preexisting destination directories are refused rather than deleted.
        case = self._case_dir("staged-proof")
        src = case / "src"
        src.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(src)], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(src), "config", "user.name", "Test"], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(src), "config", "user.email", "test@example.invalid"], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(src), "config", "commit.gpgsign", "false"], env=clean_env, check=True)
        (src / "skills" / "tdd").mkdir(parents=True)
        (src / "skills" / "tdd" / "SKILL.md").write_text(
            "---\nname: tdd\ndescription: Committed version.\n---\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(src), "add", "-A"], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(src), "commit", "-q", "-m", "initial"], env=clean_env, check=True)
        committed_sha = subprocess.run(
            ["git", "-C", str(src), "rev-parse", "HEAD"], env=clean_env, capture_output=True, check=True, text=True
        ).stdout.strip()

        # Stage an edit without committing.
        (src / "skills" / "tdd" / "SKILL.md").write_text(
            "---\nname: tdd\ndescription: Staged candidate edit.\n---\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(src), "add", "skills/tdd/SKILL.md"], env=clean_env, check=True)
        expected_staged_tree = subprocess.run(
            ["git", "-C", str(src), "write-tree"], env=clean_env, capture_output=True, check=True, text=True
        ).stdout.strip()

        clean_only = harness_mod.materialize_candidate_git_remote(
            src, case / "clean.git", include_staged=False
        )
        self.assertEqual(clean_only.commit_oid, committed_sha)
        self.assertFalse(clean_only.staged)

        staged_remote = harness_mod.materialize_candidate_git_remote(
            src, case / "staged.git", include_staged=True
        )
        self.assertTrue(staged_remote.staged)
        self.assertNotEqual(staged_remote.commit_oid, committed_sha)
        self.assertEqual(staged_remote.tree_oid, expected_staged_tree)

        # Source repo HEAD is untouched; installer sees the staged edit from staged_remote.
        after_head = subprocess.run(
            ["git", "-C", str(src), "rev-parse", "HEAD"], env=clean_env, capture_output=True, check=True, text=True
        ).stdout.strip()
        self.assertEqual(after_head, committed_sha)
        use_staged = self.harness.run_skills_cli(
            ["use", staged_remote.url, "--skill", "tdd"],
            home=case / "home",
            cwd=case / "cwd",
        )
        self.assertEqual(use_staged.returncode, 0, use_staged.stderr)
        self.assertIn("Staged candidate edit.", use_staged.stdout)

        # Refuses to delete or overwrite a preexisting destination directory.
        preexisting = case / "preexisting.git"
        preexisting.mkdir()
        sentinel = preexisting / "keep.txt"
        sentinel.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, "preexisting destination"):
            harness_mod.materialize_candidate_git_remote(src, preexisting)
        self.assertTrue(sentinel.is_file())

    def test_public_inventory_matches_real_pinned_installer_and_selectable_names(self) -> None:
        verified = harness_mod.verify_public_inventory_and_selection(
            self.harness, self.candidate_remote.url
        )
        self.assertEqual(len(verified["default_listed"]), 45)
        self.assertEqual(set(verified["default_listed"]), set(harness_mod.top_level_public_names()))
        self.assertEqual(len(verified["full_depth_listed"]), 49)
        self.assertEqual(
            set(verified["full_depth_listed"]) - set(verified["default_listed"]),
            {"deploy-model", "capacity", "customize", "preset"},
        )
        self.assertEqual(len(verified["selectable"]), 49)

    def test_full_public_install_preserves_notices_and_nested_resources_without_private_material(self) -> None:
        case = self._case_dir("full-install")
        result = self.harness.install(
            self.candidate_remote.url,
            client_root=case / "global-client",
            scope="global",
            agent="github-copilot",
            via_npx=True,
        )
        self.assertEqual(len(result.records), 45)
        self.assertTrue(all(record["status"] == "installed" for record in result.records))

        harness_mod.verify_full_public_install_surface(
            result,
            expected_license_sha256=self.license_sha256,
        )

        visible = self.harness.copilot_visible_skills(
            home=result.client_home,
            cwd=result.project_dir,
        )
        visible_names = sorted(entry["name"] for entry in visible)
        self.assertEqual(visible_names, sorted(harness_mod.top_level_public_names()))
        self.assertFalse(set(visible_names) & set(harness_mod.FORBIDDEN_STANDALONE_NAMES))

        # Project-scoped `--copy` install records exact candidate commit in skills-lock.json.
        project_result = self.harness.install(
            self.candidate_remote.url,
            client_root=case / "project-copy",
            skills=("tdd",),
            scope="project",
            agent="github-copilot",
            copy_files=True,
        )
        self.assertEqual(project_result.records[0]["scope"], "project")
        self.assertEqual(project_result.records[0]["mode"], "copy")
        harness_mod.verify_isolated_skill_package(
            project_result,
            "tdd",
            expected_license_sha256=self.license_sha256,
        )
        lock_data = json.loads(
            (project_result.project_dir / "skills-lock.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            lock_data["skills"]["tdd"]["commit"],
            self.candidate_remote.commit_oid,
        )
        project_visible = self.harness.copilot_visible_skills(
            home=project_result.client_home,
            cwd=project_result.project_dir,
        )
        self.assertEqual([entry["name"] for entry in project_visible], ["tdd"])
        self.assertEqual(project_visible[0]["source"], "project")

    def test_individual_tdd_install_works_with_no_siblings_runner_or_checkout_at_use_time(self) -> None:
        workspace = self._case_dir("isolated-tdd")
        ephemeral = harness_mod.materialize_candidate_git_remote(
            REPO_ROOT,
            workspace / "ephemeral-candidate.git",
            include_staged=INCLUDE_STAGED,
        )

        use_proc = self.harness.run_skills_cli(
            ["use", ephemeral.url, "--skill", "tdd"],
            home=workspace / "use-home",
            cwd=workspace / "use-cwd",
            via_npx=True,
        )
        self.assertEqual(use_proc.returncode, 0, use_proc.stderr)
        self.assertIn("<SKILL.md>", use_proc.stdout)
        self.assertIn("# Test-Driven Development", use_proc.stdout)

        installed = self.harness.install(
            ephemeral.url,
            client_root=workspace / "client",
            skills=("tdd",),
            scope="global",
            agent="github-copilot",
            via_npx=True,
        )

        # Delete the ephemeral candidate remote before exercising the installed Skill at use time.
        shutil.rmtree(ephemeral.repo_path)
        self.assertFalse(ephemeral.repo_path.exists())

        skill_dir = harness_mod.verify_isolated_skill_package(
            installed,
            "tdd",
            expected_license_sha256=self.license_sha256,
        )

        filtered_bin = workspace / "filtered-bin"
        filtered_bin.mkdir()
        for tool in ("python3", "git", "bash", "sh"):
            resolved = shutil.which(tool)
            if resolved:
                (filtered_bin / tool).symlink_to(resolved)
        restricted_path = str(filtered_bin)
        self.assertIsNone(shutil.which("git-loopy", path=restricted_path))

        visible = self.harness.copilot_visible_skills(
            home=installed.client_home,
            cwd=installed.project_dir,
        )
        self.assertEqual([entry["name"] for entry in visible], ["tdd"])

        consumer = installed.project_dir
        (consumer / "GLOSSARY.md").write_text(
            "# Glossary\n\n- **Line total**: sum of item prices in cents.\n",
            encoding="utf-8",
        )
        (consumer / "cart.py").write_text(
            "def line_total(prices: list[int]) -> int:\n    return 0\n",
            encoding="utf-8",
        )

        client_script = workspace / "run_tdd_client.py"
        client_script.write_text(
            "import pathlib, shutil, subprocess, sys\n"
            "skill_dir = pathlib.Path(sys.argv[1])\n"
            "project = pathlib.Path(sys.argv[2])\n"
            "assert shutil.which('git-loopy') is None, 'Runner must not be on PATH'\n"
            "installed_siblings = [p.name for p in skill_dir.parent.iterdir() if p.is_dir()]\n"
            "assert installed_siblings == ['tdd'], f'unexpected siblings: {installed_siblings}'\n"
            "skill_text = (skill_dir / 'SKILL.md').read_text(encoding='utf-8')\n"
            "tests_ref = (skill_dir / 'tests.md').read_text(encoding='utf-8')\n"
            "mocking_ref = (skill_dir / 'mocking.md').read_text(encoding='utf-8')\n"
            "license_text = (skill_dir / 'LICENSE').read_text(encoding='utf-8')\n"
            "assert 'What a good test is' in skill_text and 'Red before green.' in skill_text\n"
            "assert 'Integration-style' in tests_ref and 'Tautological tests' in tests_ref\n"
            "assert 'Mock at **system boundaries** only' in mocking_ref\n"
            "assert 'mattpocock/skills' in license_text\n"
            "glossary = (project / 'GLOSSARY.md').read_text(encoding='utf-8')\n"
            "assert 'Line total' in glossary\n"
            "(project / 'test_cart.py').write_text(\n"
            "    'from cart import line_total\\n'\n"
            "    'assert line_total([120, 80]) == 200\\n',\n"
            "    encoding='utf-8',\n"
            ")\n"
            "red = subprocess.run([sys.executable, 'test_cart.py'], cwd=project, capture_output=True, text=True)\n"
            "assert red.returncode != 0, 'red step must fail before implementation'\n"
            "(project / 'cart.py').write_text(\n"
            "    'def line_total(prices: list[int]) -> int:\\n    return sum(prices)\\n',\n"
            "    encoding='utf-8',\n"
            ")\n"
            "green = subprocess.run([sys.executable, 'test_cart.py'], cwd=project, capture_output=True, text=True)\n"
            "assert green.returncode == 0, green.stderr\n"
            "print('tdd-red-green-ok')\n",
            encoding="utf-8",
        )
        run_env = harness_mod.build_isolated_env(
            installed.client_home,
            npm_cache=self.harness.npm_cache,
            feed_config=self.harness.feed_config,
            path_override=restricted_path,
        )
        completed = subprocess.run(
            [sys.executable, str(client_script), str(skill_dir), str(consumer)],
            cwd=str(consumer),
            env=run_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
        self.assertEqual(completed.stdout.strip(), "tdd-red-green-ok")
        self._record_mode("tdd", "red-green-loop")
        expected_1070 = {
            spec.name: set(spec.supported_modes)
            for spec in harness_mod.PUBLIC_SKILL_SPECS
            if spec.isolation_group == "1070"
        }
        self.assertEqual(len(expected_1070), 1)
        self.assertEqual(self.exercised_modes, expected_1070)

    def test_negative_fixtures_fail_closed_naming_leaked_missing_or_unselectable_skills(self) -> None:
        case = self._case_dir("negatives")
        mini_specs = (
            harness_mod.PublicSkillSpec(
                "tdd", "skills/tdd", True, None, True, True, True, "user-or-model", ("red-green-loop",), "1070"
            ),
            harness_mod.PublicSkillSpec(
                "ask", "skills/ask", True, None, True, True, True, "user-only", ("workflow-selection",), "1073"
            ),
        )

        # 1. Missing public entry (`ask` absent) fails naming `ask`.
        url_missing = _init_disposable_candidate(
            case / "neg-missing",
            {"skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n"},
        ).url
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, r"\bask\b"):
            harness_mod.verify_public_inventory_and_selection(
                self.harness, url_missing, expected_specs=mini_specs
            )

        # 2. Private maintenance capability (`upstream-sync` exposed as live SKILL.md) fails naming `upstream-sync`.
        url_leak = _init_disposable_candidate(
            case / "neg-leak",
            {
                "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
                "skills/ask/SKILL.md": "---\nname: ask\ndescription: Ask skill.\n---\n",
                "scripts/upstream-sync/skills/upstream-sync/SKILL.md": (
                    "---\nname: upstream-sync\ndescription: Private sync.\n---\n"
                ),
            },
        ).url
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, r"\bupstream-sync\b"):
            harness_mod.verify_public_inventory_and_selection(
                self.harness, url_leak, expected_specs=mini_specs
            )

        # 3. Unintended Runner profile / non-public entry under skills/ fails naming `review`.
        url_profile = _init_disposable_candidate(
            case / "neg-profile",
            {
                "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
                "skills/ask/SKILL.md": "---\nname: ask\ndescription: Ask skill.\n---\n",
                "skills/review/SKILL.md": "---\nname: review\ndescription: Leaked profile.\n---\n",
            },
        ).url
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, r"\breview\b"):
            harness_mod.verify_public_inventory_and_selection(
                self.harness, url_profile, expected_specs=mini_specs
            )

        # 4. Advertised / expected selectable Skill deeper than maxDepth=5 fails naming `ghost-skill`.
        unselectable_specs = (
            *mini_specs,
            harness_mod.PublicSkillSpec(
                "ghost-skill",
                "skills/tdd/a/b/c/d/e/ghost-skill",
                False,
                "tdd",
                False,
                False,
                True,
                "user-or-model",
                ("default",),
                "1074",
            ),
        )
        url_unselectable = _init_disposable_candidate(
            case / "neg-unselectable",
            {
                "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
                "skills/ask/SKILL.md": "---\nname: ask\ndescription: Ask skill.\n---\n",
                "skills/tdd/a/b/c/d/e/ghost-skill/SKILL.md": (
                    "---\nname: ghost-skill\ndescription: Too deep to select.\n---\n"
                ),
            },
        ).url
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, r"\bghost-skill\b"):
            harness_mod.verify_public_inventory_and_selection(
                self.harness, url_unselectable, expected_specs=unselectable_specs
            )

        # 5. Missing or altered dual-MIT notice in an installed Skill fails naming `tdd`.
        url_notice = _init_disposable_candidate(
            case / "neg-notice-repo",
            {
                "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
                "skills/tdd/LICENSE": "MIT License\nCopyright (c) 2026 Someone Else\n",
            },
        ).url
        installed = self.harness.install(
            url_notice,
            client_root=case / "neg-notice-client",
            skills=("tdd",),
            scope="global",
            agent="github-copilot",
        )
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, r"\btdd\b"):
            harness_mod.verify_isolated_skill_package(installed, "tdd")

        # 6. Arbitrary recursive discovery marker (skills.sh.json) exposing non-public paths fails naming `recursive-leak`.
        url_recursive = _init_disposable_candidate(
            case / "neg-recursive",
            {
                "skills/tdd/SKILL.md": "---\nname: tdd\ndescription: Test skill.\n---\n",
                "skills/ask/SKILL.md": "---\nname: ask\ndescription: Ask skill.\n---\n",
                "skills.sh.json": '{"paths":["./scripts/private"]}\n',
                "scripts/private/recursive-leak/SKILL.md": (
                    "---\nname: recursive-leak\ndescription: Leaked via skills.sh.json.\n---\n"
                ),
            },
        ).url
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, r"\brecursive-leak\b"):
            harness_mod.verify_public_inventory_and_selection(
                self.harness, url_recursive, expected_specs=mini_specs
            )

        # 7. Consolidated coverage ledger rejects newly exposed SKILL.md without coverage,
        #    selectable Skill omitted from isolated exercise, and omitted declared mode.
        cov_repo = case / "cov-repo"
        cov_repo.mkdir()
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
        }
        subprocess.run(["git", "init", "-q", "-b", "main", str(cov_repo)], env=clean_env, check=True)
        for rel in ("skills/tdd/SKILL.md", "skills/ask/SKILL.md"):
            p = cov_repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("---\nname: x\ndescription: x\n---\n", encoding="utf-8")

        ledger = case / "coverage.jsonl"
        harness_mod.record_coverage_ledger(
            suite="unit", skill_name="tdd", modes=("red-green-loop",), ledger_path=ledger
        )
        # Missing `ask` fails naming `ask`.
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, r"\bask\b"):
            harness_mod.verify_complete_public_coverage(cov_repo, ledger, expected_specs=mini_specs)

        # Complete coverage passes.
        harness_mod.record_coverage_ledger(
            suite="unit", skill_name="ask", modes=("workflow-selection",), ledger_path=ledger
        )
        summary = harness_mod.verify_complete_public_coverage(cov_repo, ledger, expected_specs=mini_specs)
        self.assertEqual(summary, {"selectable_skills": 2, "exercised_modes": 2})

        # Multi-mode Skill with one mode omitted fails naming `<skill>:<mode>`.
        two_mode_specs = (
            mini_specs[0],
            harness_mod.PublicSkillSpec(
                "ask",
                "skills/ask",
                True,
                None,
                True,
                True,
                True,
                "user-only",
                ("workflow-selection", "second-mode"),
                "1073",
            ),
        )
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, r"ask:second-mode"):
            harness_mod.verify_complete_public_coverage(cov_repo, ledger, expected_specs=two_mode_specs)

        # Newly exposed untracked SKILL.md without coverage fails naming the new SKILL.md path.
        new_skill = cov_repo / "skills" / "brand-new" / "SKILL.md"
        new_skill.parent.mkdir(parents=True)
        new_skill.write_text("---\nname: brand-new\ndescription: Uncovered.\n---\n", encoding="utf-8")
        with self.assertRaisesRegex(harness_mod.StandaloneInstallError, r"skills/brand-new/SKILL\.md"):
            harness_mod.verify_complete_public_coverage(cov_repo, ledger, expected_specs=mini_specs)


def main(argv: list[str] | None = None) -> int:
    global INCLUDE_STAGED
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--staged",
        action="store_true",
        help="Include staged Git index changes when materializing the candidate repository.",
    )
    args, unittest_args = parser.parse_known_args(argv)
    if args.staged:
        INCLUDE_STAGED = True
    if not unittest_args:
        loader = unittest.TestLoader()
        runner = unittest.TextTestRunner(verbosity=2)
        gate_result = runner.run(loader.loadTestsFromTestCase(FeedConfigIsolationGateTests))
        if not gate_result.wasSuccessful() or gate_result.skipped:
            return 1
        real_result = runner.run(loader.loadTestsFromTestCase(StandaloneSkillInstallerSuite))
        return 0 if real_result.wasSuccessful() and not real_result.skipped else 1
    program = unittest.main(module=__name__, argv=[sys.argv[0], *unittest_args], exit=False, verbosity=2)
    return 0 if program.result.wasSuccessful() and not program.result.skipped else 1


if __name__ == "__main__":
    raise SystemExit(main())
