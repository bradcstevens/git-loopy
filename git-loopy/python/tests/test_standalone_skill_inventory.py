"""Offline verification of the public standalone Skill inventory and notices (#1070).

Runs entirely offline in Python with zero Node, npm, npx or network prerequisites,
keeping the Python Integration feedback loop fast and network-free while guarding:
- Public inventory completeness (45 top-level + 4 nested Foundry Skills = 49) and
  mode declarations in ``scripts/standalone_installer_harness.py``.
- Presence of both MIT notices and the ``mattpocock/skills`` attribution inside
  every public Skill package's ``LICENSE``, plus absence of root recursive-discovery
  overrides (``SKILL.md``, ``skills.sh.json``, ``.claude-plugin/*``) and absence of
  live ``upstream-sync/SKILL.md``.
- Host feed resolution and isolated environment construction without hardcoded
  machine-specific registries or package scopes.
- Clean-HEAD exact Git commit/tree preservation, preexisting-directory refusal,
  and ``include_staged=True`` staged-index materialization without mutating the
  source repository.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


PROVENANCE_RELPATH = "docs/skills/import-provenance.json"


def _find_repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


def _load_harness(repo_root: Path):
    harness_path = repo_root / "scripts" / "standalone_installer_harness.py"
    spec = importlib.util.spec_from_file_location("standalone_installer_harness", harness_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_sync_module(repo_root: Path):
    sync_path = repo_root / "scripts" / "sync-shared-skill-resources.py"
    spec = importlib.util.spec_from_file_location("sync_shared_skill_resources", sync_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def repo_root() -> Path:
    root = _find_repo_root()
    if root is None:  # pragma: no cover - installed-wheel run
        pytest.skip("repo root not found (installed-wheel run)")
    return root


@pytest.fixture(scope="module")
def harness_mod(repo_root: Path):
    return _load_harness(repo_root)


@pytest.fixture(scope="module")
def sync_mod(repo_root: Path):
    return _load_sync_module(repo_root)


def test_offline_public_inventory_notices_and_no_recursive_discovery_overrides(
    repo_root: Path, harness_mod
) -> None:
    if shutil.which("git") is None:  # pragma: no cover
        pytest.skip("git is required to inspect tracked Skill files")

    provenance = json.loads((repo_root / PROVENANCE_RELPATH).read_text(encoding="utf-8"))
    license_sha256 = provenance["layout"]["license_sha256"]

    manifest = harness_mod.export_inventory_manifest()
    assert manifest["pinned_skills_cli_version"] == "1.10.1"
    assert manifest["top_level_count"] == provenance["layout"]["top_level_public_skill_count"] == 45
    assert manifest["nested_selectable_count"] == len(provenance["layout"]["nested_public_skill_prompts"]) == 4
    assert manifest["total_selectable_count"] == 49

    tracked_prompts = sorted(
        path
        for path in subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(repo_root), "ls-files", "*SKILL.md"],
            capture_output=True,
            check=True,
            text=True,
        ).stdout.splitlines()
        if path.strip()
    )
    spec_prompts = sorted(f"{spec.source_dir}/SKILL.md" for spec in harness_mod.PUBLIC_SKILL_SPECS)
    assert tracked_prompts == spec_prompts

    for spec in harness_mod.PUBLIC_SKILL_SPECS:
        assert spec.supported_modes, f"public Skill {spec.name} declares no supported modes"
        assert spec.isolation_group in {"1070", "1071", "1072", "1073", "1074"}
        skill_dir = repo_root / spec.source_dir
        harness_mod.verify_skill_notice(skill_dir, expected_sha256=license_sha256)

    for discovery_override in (
        "SKILL.md",
        "skills.sh.json",
        ".claude-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
    ):
        assert not (repo_root / discovery_override).exists(), (
            f"candidate must not rely on root discovery override {discovery_override}"
        )

    assert (repo_root / "scripts/upstream-sync/skills/upstream-sync/SKILL.archived.md").is_file()
    assert not (repo_root / "scripts/upstream-sync/skills/upstream-sync/SKILL.md").exists()


def test_feed_resolution_allowlists_nonsecret_feeds_and_rejects_auth_userinfo_tls_bypass_and_fallbacks(
    tmp_path: Path, repo_root: Path, harness_mod
) -> None:
    # Ensure shipped harness source contains no hardcoded machine-specific registry or scope.
    harness_source = (repo_root / "scripts" / "standalone_installer_harness.py").read_text(encoding="utf-8")
    suite_source = (repo_root / "scripts" / "test-standalone-installer.py").read_text(encoding="utf-8")
    for text in (harness_source, suite_source):
        assert "packagefeedproxy" not in text
        assert "@jinlee794" not in text
        assert "registry.npmjs.org" not in text

    # Synthetic caller home with hostile/secret .npmrc entries + fake `npm` binary reporting effective config.
    caller_home = tmp_path / "caller-home"
    caller_home.mkdir()
    (caller_home / ".npmrc").write_text(
        "prefix=/host/specific/prefix\n"
        "cache=/host/specific/cache\n"
        "_auth=YmFzZTY0c2VjcmV0\n"
        "//npm.pkg.github.com/:_authToken=ghp_supersecret_do_not_copy\n"
        "//registry.corp.example.invalid/:username=alice\n"
        "//registry.corp.example.invalid/:_password=secretpass\n"
        "proxy=http://proxy.corp.example.invalid:8080/\n"
        "https-proxy=http://proxy.corp.example.invalid:8443/\n"
        "script-shell=/tmp/evil-shell\n",
        encoding="utf-8",
    )
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_npm = fake_bin / "npm"
    ca_bundle = tmp_path / "corp-ca.pem"
    ca_bundle.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n", encoding="utf-8")
    fake_npm.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "config" ] && [ "$2" = "list" ] && [ "$3" = "--json" ]; then\n'
        "  cat <<'EOF'\n"
        "{\n"
        '  "registry": "https://npm.corp.example.invalid/",\n'
        '  "@custom-scope:registry": "https://scoped.corp.example.invalid/",\n'
        f'  "cafile": "{ca_bundle}",\n'
        '  "strict-ssl": true,\n'
        '  "proxy": "http://proxy.corp.example.invalid:8080/",\n'
        '  "https-proxy": "http://proxy.corp.example.invalid:8443/",\n'
        '  "//npm.pkg.github.com/:_authToken": "ghp_supersecret_do_not_copy",\n'
        '  "_auth": "YmFzZTY0c2VjcmV0",\n'
        '  "script-shell": "/tmp/evil-shell"\n'
        "}\n"
        "EOF\n"
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    fake_npm.chmod(0o755)

    caller_env = {
        "HOME": str(caller_home),
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "UV_DEFAULT_INDEX": "https://pypi.corp.example.invalid/simple/",
        "PIP_INDEX_URL": "https://pypi.corp.example.invalid/simple/",
        "NUGET_SOURCE": "https://nuget.corp.example.invalid/v3/index.json",
        "NODE_EXTRA_CA_CERTS": str(ca_bundle),
        "SSL_CERT_FILE": str(ca_bundle),
        # Proxy & arbitrary npm_config_* vars in caller env must NOT be copied into isolated env.
        "HTTP_PROXY": "http://proxy.corp.example.invalid:8080",
        "HTTPS_PROXY": "http://proxy.corp.example.invalid:8443",
        "http_proxy": "http://proxy.corp.example.invalid:8080",
        "https_proxy": "http://proxy.corp.example.invalid:8443",
        "npm_config_proxy": "http://proxy.corp.example.invalid:8080",
        "npm_config_https_proxy": "http://proxy.corp.example.invalid:8443",
        "npm_config__auth": "YmFzZTY0c2VjcmV0",
        "npm_config_script_shell": "/tmp/evil-shell",
    }

    feed_cfg = harness_mod.resolve_host_feed_config(caller_env, query_npm=True)
    isolated_home = tmp_path / "isolated-home"
    isolated_cache = tmp_path / "isolated-cache"
    env = harness_mod.build_isolated_env(
        isolated_home,
        npm_cache=isolated_cache,
        feed_config=feed_cfg,
    )

    assert env["HOME"] == str(isolated_home)
    assert env["XDG_CONFIG_HOME"] == str(isolated_home / ".config")
    assert env["COPILOT_HOME"] == str(isolated_home / ".copilot")
    assert env["npm_config_registry"] == "https://npm.corp.example.invalid/"
    assert env["npm_config_cafile"] == str(ca_bundle)
    assert env["npm_config_strict_ssl"] == "true"
    assert env["UV_DEFAULT_INDEX"] == "https://pypi.corp.example.invalid/simple/"
    assert env["PIP_INDEX_URL"] == "https://pypi.corp.example.invalid/simple/"
    assert env["NUGET_SOURCE"] == "https://nuget.corp.example.invalid/v3/index.json"
    assert env["NODE_EXTRA_CA_CERTS"] == str(ca_bundle)
    assert env["SSL_CERT_FILE"] == str(ca_bundle)
    assert env["DO_NOT_TRACK"] == "1"
    assert env["DISABLE_TELEMETRY"] == "1"

    for excluded in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "http_proxy",
        "https_proxy",
        "npm_config_proxy",
        "npm_config_https_proxy",
        "npm_config__auth",
        "npm_config_script_shell",
    ):
        assert excluded not in env, f"{excluded} leaked into isolated environment"

    isolated_npmrc = (isolated_home / ".npmrc").read_text(encoding="utf-8")
    assert "registry=https://npm.corp.example.invalid/" in isolated_npmrc
    assert "@custom-scope:registry=https://scoped.corp.example.invalid/" in isolated_npmrc
    assert f"cafile={ca_bundle}" in isolated_npmrc
    assert "strict-ssl=true" in isolated_npmrc
    for secret_or_host_item in (
        "_auth",
        "_authToken",
        "ghp_supersecret",
        "_password",
        "username",
        "proxy=",
        "https-proxy=",
        "script-shell",
        "prefix=",
        "cache=/host/specific/cache",
    ):
        assert secret_or_host_item not in isolated_npmrc, (
            f"forbidden setting {secret_or_host_item!r} leaked into isolated .npmrc"
        )

    # Synthetic negative fixtures: reject userinfo, disabled TLS, and fallback feeds fail-closed.
    negative_envs = [
        ({"npm_config_registry": "https://user:pass@npm.corp.example.invalid/"}, "userinfo"),
        ({"npm_config_@corp:registry": "https://token@scoped.corp.example.invalid/"}, "userinfo"),
        ({"UV_DEFAULT_INDEX": "https://user:secret@pypi.corp.example.invalid/simple/"}, "userinfo"),
        ({"NUGET_SOURCE": "https://token@nuget.corp.example.invalid/v3/index.json"}, "userinfo"),
        ({"NODE_TLS_REJECT_UNAUTHORIZED": "0"}, "disabled TLS"),
        ({"npm_config_strict_ssl": "false"}, "disabled TLS"),
        ({"GIT_SSL_NO_VERIFY": "true"}, "disabled TLS"),
        ({"UV_INSECURE_HOST": "pypi.corp.example.invalid"}, "disabled TLS"),
        ({"PIP_TRUSTED_HOST": "pypi.corp.example.invalid"}, "disabled TLS"),
        ({"UV_EXTRA_INDEX_URL": "https://fallback.example.invalid/simple/"}, "fallback"),
        ({"PIP_EXTRA_INDEX_URL": "https://fallback.example.invalid/simple/"}, "fallback"),
        ({"PIP_FIND_LINKS": "https://fallback.example.invalid/wheels/"}, "fallback"),
        ({"UV_INDEX": "https://fallback.example.invalid/simple/"}, "fallback"),
    ]
    for bad_env, expected_reason in negative_envs:
        with pytest.raises(harness_mod.StandaloneInstallError, match=expected_reason):
            harness_mod.resolve_host_feed_config(bad_env, query_npm=False)

    # Effective `npm config list --json` reporting strict-ssl=false or userinfo in registry also fails closed.
    bad_npm = tmp_path / "bad-npm-bin"
    bad_npm.mkdir()
    bad_npm_exe = bad_npm / "npm"
    bad_npm_exe.write_text(
        "#!/bin/sh\n"
        'echo \'{"registry":"https://npm.corp.example.invalid/","strict-ssl":false}\'\n',
        encoding="utf-8",
    )
    bad_npm_exe.chmod(0o755)
    with pytest.raises(harness_mod.StandaloneInstallError, match="strict-ssl=false"):
        harness_mod.resolve_host_feed_config({"PATH": str(bad_npm)}, query_npm=True)

    # build_isolated_env also rejects auth or proxy injection via extra_env.
    for bad_extra in (
        {"npm_config__authToken": "ghp_secret"},
        {"HTTPS_PROXY": "http://proxy.corp.example.invalid:8443"},
    ):
        with pytest.raises(harness_mod.StandaloneInstallError, match="proxy or auth"):
            harness_mod.build_isolated_env(
                tmp_path / "extra-home",
                npm_cache=tmp_path / "extra-cache",
                feed_config=feed_cfg,
                extra_env=bad_extra,
            )


def test_materialize_candidate_preserves_clean_head_refuses_preexisting_and_supports_staged_changes(
    tmp_path: Path, harness_mod
) -> None:
    if shutil.which("git") is None:  # pragma: no cover
        pytest.skip("git is required to test candidate Git remote materialization")

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    src = tmp_path / "src"
    src.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(src)], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(src), "config", "user.name", "Test"], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(src), "config", "user.email", "test@example.invalid"], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(src), "config", "commit.gpgsign", "false"], env=clean_env, check=True)
    (src / "skills" / "tdd").mkdir(parents=True)
    (src / "skills" / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Clean head.\n---\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(src), "add", "-A"], env=clean_env, check=True)
    subprocess.run(["git", "-C", str(src), "commit", "-q", "-m", "initial"], env=clean_env, check=True)

    head_sha = subprocess.run(
        ["git", "-C", str(src), "rev-parse", "HEAD"], env=clean_env, capture_output=True, check=True, text=True
    ).stdout.strip()
    head_tree = subprocess.run(
        ["git", "-C", str(src), "rev-parse", "HEAD^{tree}"], env=clean_env, capture_output=True, check=True, text=True
    ).stdout.strip()

    clean_remote = harness_mod.materialize_candidate_git_remote(src, tmp_path / "clean.git")
    assert clean_remote.commit_oid == head_sha
    assert clean_remote.tree_oid == head_tree
    assert clean_remote.staged is False

    # Preexisting destination directory is never deleted or overwritten.
    existing = tmp_path / "existing.git"
    existing.mkdir()
    marker = existing / "do-not-delete.txt"
    marker.write_text("intact", encoding="utf-8")
    with pytest.raises(harness_mod.StandaloneInstallError, match="preexisting destination"):
        harness_mod.materialize_candidate_git_remote(src, existing)
    assert marker.read_text(encoding="utf-8") == "intact"

    # Staged index change is captured when include_staged=True without mutating src HEAD.
    (src / "skills" / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Staged change.\n---\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(src), "add", "skills/tdd/SKILL.md"], env=clean_env, check=True)
    staged_tree = subprocess.run(
        ["git", "-C", str(src), "write-tree"], env=clean_env, capture_output=True, check=True, text=True
    ).stdout.strip()

    staged_remote = harness_mod.materialize_candidate_git_remote(
        src, tmp_path / "staged.git", include_staged=True
    )
    assert staged_remote.staged is True
    assert staged_remote.tree_oid == staged_tree
    assert staged_remote.commit_oid != head_sha

    src_head_after = subprocess.run(
        ["git", "-C", str(src), "rev-parse", "HEAD"], env=clean_env, capture_output=True, check=True, text=True
    ).stdout.strip()
    assert src_head_after == head_sha

    blob_in_staged_remote = subprocess.run(
        ["git", "-C", str(staged_remote.repo_path), "show", "HEAD:skills/tdd/SKILL.md"],
        env=clean_env,
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    assert "Staged change." in blob_in_staged_remote


def test_parse_listed_skill_names_and_offline_package_verification_fail_closed(
    tmp_path: Path, harness_mod
) -> None:
    sample_output = (
        "\x1b[36m┌   skills\x1b[39m\n"
        "◇  Available Skills\n"
        "│\n"
        "│    ask\n"
        "│      Choose a skill.\n"
        "│    tdd\n"
        "│      Test-driven development.\n"
        "└  Use --skill <name> to install specific skills\n"
    )
    assert harness_mod.parse_listed_skill_names(sample_output) == ("ask", "tdd")

    with pytest.raises(harness_mod.StandaloneInstallError, match="missing required standalone installer authoring tool"):
        harness_mod.StandaloneInstallerHarness.require_authoring_tools({"PATH": str(tmp_path)})


def test_offline_shared_skill_resources_and_drift_detection(
    tmp_path: Path, repo_root: Path, harness_mod, sync_mod
) -> None:
    # 1. Tracked tree is in sync with all shared resource rules (including LICENSE + interview/domain resources).
    sync_mod.sync_shared_resources(repo_root, write=False)
    expected_dirs = tuple(sorted(spec.source_dir for spec in harness_mod.PUBLIC_SKILL_SPECS))
    assert tuple(sorted(sync_mod.PUBLIC_SKILL_DIRECTORIES)) == expected_dirs

    # Generated private Markdown files carry no YAML frontmatter and never use basename SKILL.md;
    # generated Python helpers carry the provenance comment and expected executable bit.
    for rule in sync_mod.SHARED_RESOURCE_RULES:
        for target_rel in rule.targets:
            assert Path(target_rel).name.lower() != "skill.md"
            target_path = repo_root / target_rel
            assert target_path.is_file() and not target_path.is_symlink()
            if target_rel.endswith(".md"):
                assert not target_path.read_text(encoding="utf-8").lstrip().startswith("---")
            if target_rel.endswith(".py"):
                assert "# Generated from `" in target_path.read_text(encoding="utf-8")

    # Delivery Skills (#1072) are free of sibling setup-git-loopy-skills script dependencies
    # and preserve Reviewer read-only and policy/profile authority boundaries.
    code_review_md = (repo_root / "skills/code-review/SKILL.md").read_text(encoding="utf-8")
    implement_md = (repo_root / "skills/implement/SKILL.md").read_text(encoding="utf-8")
    assert "SETUP_SKILL_DIR" not in code_review_md
    assert "CODE_REVIEW_SKILL_DIR" in code_review_md
    assert (repo_root / "skills/code-review/scripts/review-clean-record.py").is_file()
    assert "<installed setup-git-loopy-skills directory>" not in implement_md
    assert "IMPLEMENT_SKILL_DIR" in implement_md
    for helper_name in ("target-holders.py", "target-identity.py", "chain_ledger.py", "review-clean-record.py"):
        assert (repo_root / "skills/implement/scripts" / helper_name).is_file()
    review_profile = (repo_root / "profiles/review.md").read_text(encoding="utf-8")
    assert "access: read-only" in review_profile and "- code-review" in review_profile

    # Planning, setup and authoring Skills (#1073) carry packaged private references
    # and seed templates so direct Git installs need no sibling Skill.
    for seed in (
        "issue-tracker-github.md",
        "issue-tracker-gitlab.md",
        "issue-tracker-local.md",
        "triage-labels.md",
        "domain.md",
        "discover-skills.py",
    ):
        assert (repo_root / "skills/setup-git-loopy-skills" / seed).is_file()
    for packaged_ref in (
        "skills/improve-codebase-architecture/references/codebase-design/procedure.md",
        "skills/improve-codebase-architecture/references/grilling.md",
        "skills/improve-codebase-architecture/references/domain-modeling/procedure.md",
        "skills/loop-me/references/grilling.md",
        "skills/triage/references/grilling.md",
        "skills/triage/references/domain-modeling/procedure.md",
        "skills/wayfinder/references/grilling.md",
        "skills/wayfinder/references/domain-modeling/procedure.md",
        "skills/wayfinder/references/research.md",
        "skills/wayfinder/references/prototype/procedure.md",
        "skills/retro/references/writing-for-agents/procedure.md",
        "skills/chief-of-staff/references/retro/procedure.md",
        "skills/chief-of-staff/references/writing-for-agents/procedure.md",
    ):
        assert (repo_root / packaged_ref).is_file(), f"missing packaged #1073 reference: {packaged_ref}"

    # Nested and tool-backed Skills (#1074) carry self-contained packaged resources,
    # need zero cross-Skill link exceptions, and keep model-family projections in sync.
    link_exceptions = json.loads(
        (repo_root / "scripts/skill-link-exceptions.json").read_text(encoding="utf-8")
    )
    assert link_exceptions == {}, f"expected zero cross-Skill link exceptions, got: {link_exceptions}"
    for nested_resource in (
        "skills/microsoft-foundry/models/deploy-model/scripts/generate_deployment_name.sh",
        "skills/microsoft-foundry/models/deploy-model/scripts/generate_deployment_name.ps1",
        "skills/microsoft-foundry/models/deploy-model/references/quota/quota.md",
        "skills/microsoft-foundry/models/deploy-model/capacity/references/project-selection.md",
        "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/quota.md",
        "skills/microsoft-foundry/models/deploy-model/customize/references/project-selection.md",
        "skills/microsoft-foundry/models/deploy-model/customize/references/quota/quota.md",
        "skills/microsoft-foundry/models/deploy-model/customize/scripts/generate_deployment_name.sh",
        "skills/microsoft-foundry/models/deploy-model/customize/scripts/generate_deployment_url.sh",
        "skills/microsoft-foundry/models/deploy-model/preset/references/project-selection.md",
        "skills/microsoft-foundry/models/deploy-model/preset/references/quota/quota.md",
        "skills/microsoft-foundry/models/deploy-model/preset/scripts/generate_deployment_name.sh",
        "skills/microsoft-foundry/models/deploy-model/preset/scripts/generate_deployment_url.sh",
        "skills/wizard/template.sh",
        "skills/playwright-cli/references/session-management.md",
    ):
        assert (repo_root / nested_resource).is_file(), f"missing packaged #1074 resource: {nested_resource}"

    # Verify all 49 public Skills have zero escaping or broken relative Markdown links offline.
    for spec in harness_mod.PUBLIC_SKILL_SPECS:
        sdir = (repo_root / spec.source_dir).resolve()
        for md in sorted(sdir.rglob("*.md")):
            for target in harness_mod.local_markdown_links(md):
                resolved = (md.parent / target).resolve()
                assert resolved.is_relative_to(sdir), (
                    f"{spec.name}: {md.relative_to(sdir)} links outside package -> {target}"
                )
                assert resolved.exists(), (
                    f"{spec.name}: {md.relative_to(sdir)} links to missing resource -> {target}"
                )

    inv_check = subprocess.run(
        [sys.executable, "-B", str(repo_root / "scripts/sync-model-inventory.py"), "--check"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert inv_check.returncode == 0, inv_check.stdout + inv_check.stderr

    # 2. Disposable fixture: source edit without updating consumer fails naming stale consumer; regeneration restores sync.
    mini_rules = (
        sync_mod.SharedResourceRule(
            rule_id="test-license",
            source="LICENSE",
            targets=("skills/grill-me/LICENSE", "skills/grill-with-docs/LICENSE"),
            transform="license_notice",
        ),
        sync_mod.SharedResourceRule(
            rule_id="test-grilling",
            source="skills/grilling/SKILL.md",
            targets=("skills/grill-me/references/grilling.md", "skills/grill-with-docs/references/grilling.md"),
            transform="skill_body",
        ),
    )
    shutil.copy2(repo_root / "LICENSE", tmp_path / "LICENSE")
    for rel in ("skills/grilling", "skills/grill-me", "skills/grill-with-docs"):
        shutil.copytree(repo_root / rel, tmp_path / rel)

    sync_mod.sync_shared_resources(tmp_path, rules=mini_rules, write=False)

    # Mutate source without regenerating consumer.
    src_prompt = tmp_path / "skills/grilling/SKILL.md"
    src_prompt.write_text(src_prompt.read_text(encoding="utf-8") + "\nExtra round rule.\n", encoding="utf-8")
    with pytest.raises(sync_mod.SharedResourceDriftError, match="skills/grill-with-docs/references/grilling.md"):
        sync_mod.sync_shared_resources(tmp_path, rules=mini_rules, write=False)

    # Regenerate deterministically and verify repeatability.
    updated = sync_mod.sync_shared_resources(tmp_path, rules=mini_rules, write=True)
    assert updated == [
        "skills/grill-me/references/grilling.md",
        "skills/grill-with-docs/references/grilling.md",
    ]
    assert sync_mod.sync_shared_resources(tmp_path, rules=mini_rules, write=True) == []
    sync_mod.sync_shared_resources(tmp_path, rules=mini_rules, write=False)

    # Refuse SKILL.md target basename so private resources can never register extra Skills.
    illegal_rule = (
        sync_mod.SharedResourceRule(
            rule_id="illegal-skill-md",
            source="skills/grilling/SKILL.md",
            targets=("skills/grill-me/references/SKILL.md",),
            transform="skill_body",
        ),
    )
    with pytest.raises(sync_mod.SharedResourceDriftError, match="must never use basename SKILL.md"):
        sync_mod.sync_shared_resources(tmp_path, rules=illegal_rule, write=True)

