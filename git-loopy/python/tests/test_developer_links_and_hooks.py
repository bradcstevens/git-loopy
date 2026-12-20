"""Developer links, opt-in interactive agents, and completion hook boundaries (#1075).

Proves sequentially in disposable homes (default and non-default XDG_CONFIG_HOME)
with substitute services and fake completion events:
- `scripts/link-skills.sh` modifies only the explicitly selected interactive
  Copilot client (`$COPILOT_HOME` or `--copilot-home`, defaulting to
  `$HOME/.copilot`), leaving managed Runner Skills, profiles, install record,
  linked targets and unrelated personal files untouched across initial runs,
  repeat runs, and every refusal case.
- Opening the repository without running the helper registers no interactive
  agents or checkout Skills, replaces no Runner profile, shadows no Planner
  launch (`git-loopy plan`), and installs no extra hooks; explicit opt-in makes
  the interactive Skill and agent definitions available in the selected client
  without altering managed Run profile loading, catalog precedence, or Planner
  isolation.
- `.github/hooks/git-loopy-chain.json` retains only `subagentStop` and
  `agentStop` invoking `.github/hooks/git-loopy-chain.sh`, which resolves the
  personal helper first, the combined checkout helper second, and stands down
  cleanly when absent without reactivating the retired `/next` router.
- Relocated maintenance material (`scripts/upstream-sync/*`) remains inactive:
  no live `.github/workflows` sync/validation workflow, no `.github/hooks`
  imports, and no discoverable `SKILL.md` prompt.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from git_loopy import agent_profiles, cli, skill_catalog, skill_install
from tests.profile_fixtures import seed_profile_install


PROVENANCE_RELPATH = "docs/skills/import-provenance.json"


def _find_repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


@pytest.fixture(scope="module")
def repo_root() -> Path:
    root = _find_repo_root()
    if root is None:  # pragma: no cover - installed-wheel run
        pytest.skip("repo root not found (installed-wheel run)")
    return root


def _snapshot_tree(root: Path) -> dict[str, tuple[object, ...]]:
    """Capture exact file bytes, symlink targets, types, inodes and mtimes without following links."""
    if not root.exists() and not root.is_symlink():
        return {}
    entries: dict[str, tuple[object, ...]] = {}

    def record(path: Path) -> None:
        rel = "." if path == root else path.relative_to(root).as_posix()
        st = path.lstat()
        if path.is_symlink():
            entries[rel] = ("L", os.readlink(path), st.st_ino, st.st_mtime_ns)
        elif path.is_dir():
            entries[rel] = ("D", st.st_ino, st.st_mtime_ns)
        else:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            entries[rel] = ("F", digest, st.st_ino, st.st_mtime_ns)

    record(root)
    if root.is_dir() and not root.is_symlink():
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            filenames.sort()
            base = Path(dirpath)
            for name in (*dirnames, *filenames):
                record(base / name)
    return entries


def _clean_subprocess_env(
    *,
    home: Path,
    xdg_config_home: Path | None = None,
    copilot_home: Path | None = None,
) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"COPILOT_HOME", "XDG_CONFIG_HOME", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
        and not k.startswith("GIT_CONFIG_")
    }
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    if xdg_config_home is not None:
        env["XDG_CONFIG_HOME"] = str(xdg_config_home)
    if copilot_home is not None:
        env["COPILOT_HOME"] = str(copilot_home)
    return env


def _discover_client_surface(copilot_home: Path, project_root: Path) -> tuple[list[str], list[str]]:
    """Simulate Copilot client automatic + personal discovery roots for project_root."""
    discovered_skills: list[str] = []
    for root in (
        copilot_home / "skills",
        copilot_home.parent / ".agents" / "skills",
        project_root / ".github" / "skills",
        project_root / ".agents" / "skills",
        project_root / ".claude" / "skills",
        project_root / ".copilot" / "skills",
    ):
        if root.is_dir():
            for child in sorted(root.iterdir()):
                if (child / "SKILL.md").is_file():
                    discovered_skills.append(child.name)

    discovered_agents: list[str] = []
    for root in (
        copilot_home / "agents",
        project_root / ".github" / "agents",
        project_root / ".claude" / "agents",
    ):
        if root.is_dir():
            for agent_md in sorted(root.glob("*.agent.md")):
                if agent_md.is_file():
                    discovered_agents.append(agent_md.stem.removesuffix(".agent"))
    return discovered_skills, discovered_agents


def test_developer_linker_isolates_selected_client_preserves_managed_install_and_refuses_aliases(
    repo_root: Path, tmp_path: Path
) -> None:
    linker = repo_root / "scripts" / "link-skills.sh"
    assert linker.is_file()

    # 1. Non-default XDG_CONFIG_HOME + selected interactive client via COPILOT_HOME and --copilot-home.
    home = tmp_path / "dev-home"
    custom_xdg = tmp_path / "custom-xdg-config"
    selected_client = tmp_path / "selected-copilot"
    flag_client = tmp_path / "flag-copilot"
    external_target = tmp_path / "external-linked-target"
    external_target.mkdir(parents=True)
    (external_target / "keep.txt").write_text("external linked content\n", encoding="utf-8")

    home.mkdir(parents=True)
    (home / "personal-notes.txt").write_text("do not touch\n", encoding="utf-8")
    (home / ".copilot").mkdir()
    (home / ".copilot" / "settings.json").write_text('{"theme":"light"}\n', encoding="utf-8")

    env = _clean_subprocess_env(home=home, xdg_config_home=custom_xdg, copilot_home=selected_client)
    managed_catalog = seed_profile_install(env, ("to-tickets", "research", "tdd", "code-review"))
    assert managed_catalog.root == custom_xdg / "git-loopy" / "skills"
    assert managed_catalog.profile_root == custom_xdg / "git-loopy" / "profiles"
    (custom_xdg / "git-loopy" / "config.toml").write_text('route_policy = "static"\n', encoding="utf-8")

    # Seed pre-existing personal links and files inside selected_client to verify preservation.
    (selected_client / "agents").mkdir(parents=True)
    (selected_client / "skills").mkdir(parents=True)
    (selected_client / "settings.json").write_text('{"model":"gpt-6.1-sol"}\n', encoding="utf-8")
    (selected_client / "agents" / "custom-personal.agent.md").write_text(
        "---\nname: custom-personal\ndescription: Personal agent.\n---\n",
        encoding="utf-8",
    )
    external_agent = external_target / "external.agent.md"
    external_agent.write_text("---\nname: external\ndescription: External.\n---\n", encoding="utf-8")
    (selected_client / "agents" / "external.agent.md").symlink_to(external_agent)
    external_skill = external_target / "external-skill"
    external_skill.mkdir()
    (external_skill / "SKILL.md").write_text("---\nname: external-skill\ndescription: Ext.\n---\n", encoding="utf-8")
    (selected_client / "skills" / "external-skill").symlink_to(external_skill, target_is_directory=True)

    managed_before = _snapshot_tree(custom_xdg)
    unselected_home_before = _snapshot_tree(home)
    external_before = _snapshot_tree(external_target)

    res1 = subprocess.run(
        ["bash", str(linker)],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res1.returncode == 0, res1.stderr

    # Managed Skills, profiles, record, unselected ~/.copilot, external targets and personal files are untouched.
    assert _snapshot_tree(custom_xdg) == managed_before
    assert _snapshot_tree(home) == unselected_home_before
    assert _snapshot_tree(external_target) == external_before
    assert (selected_client / "settings.json").read_text(encoding="utf-8") == '{"model":"gpt-6.1-sol"}\n'
    assert (selected_client / "agents" / "custom-personal.agent.md").is_file()
    assert (selected_client / "agents" / "external.agent.md").resolve() == external_agent.resolve()
    assert (selected_client / "skills" / "external-skill").resolve() == external_skill.resolve()

    # Selected client received symlinks to all 45 top-level public Skills and 52 opt-in interactive agents.
    linked_skills = sorted(
        p.name for p in (selected_client / "skills").iterdir() if p.name != "external-skill"
    )
    expected_top_skills = sorted(
        p.name for p in (repo_root / "skills").iterdir() if p.is_dir() and (p / "SKILL.md").is_file()
    )
    assert len(expected_top_skills) == 45
    assert linked_skills == expected_top_skills
    assert "upstream-sync" not in linked_skills
    for name in expected_top_skills:
        link = selected_client / "skills" / name
        assert link.is_symlink()
        assert link.resolve() == (repo_root / "skills" / name).resolve()

    expected_agents = sorted(p.name for p in (repo_root / "agents").glob("*.agent.md"))
    assert len(expected_agents) == 52
    assert "to-tickets.agent.md" not in expected_agents
    assert "git-loopy-planner.agent.md" not in expected_agents
    for agent_name in expected_agents:
        link = selected_client / "agents" / agent_name
        assert link.is_symlink()
        assert link.resolve() == (repo_root / "agents" / agent_name).resolve()

    # Repeat invocation is completely idempotent (inodes and mtimes unchanged).
    selected_after_first = _snapshot_tree(selected_client)
    res_repeat = subprocess.run(
        ["bash", str(linker)],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_repeat.returncode == 0, res_repeat.stderr
    assert _snapshot_tree(selected_client) == selected_after_first
    assert _snapshot_tree(custom_xdg) == managed_before

    # Explicit --copilot-home overrides COPILOT_HOME and leaves selected_client untouched.
    res_flag = subprocess.run(
        ["bash", str(linker), "--copilot-home", str(flag_client)],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_flag.returncode == 0, res_flag.stderr
    assert _snapshot_tree(selected_client) == selected_after_first
    assert _snapshot_tree(custom_xdg) == managed_before
    assert (flag_client / "skills" / "tdd").is_symlink()
    assert (flag_client / "agents" / "wayfinder.agent.md").is_symlink()

    # Refusal cases:
    # (a) Direct alias to managed Runner config directory
    # (b) Symlinked skills directory pointing at managed <XDG_CONFIG_HOME>/git-loopy/skills
    # (c) Symlinked agents directory pointing into checkout agents/
    # (d) Real directory occupying a skill name or agent profile name
    # (e) Hand-authored regular <name>.agent.md at a late-alphabetical target (no earlier partial links)
    symlink_to_managed = tmp_path / "symlink-to-managed-client"
    symlink_to_managed.mkdir()
    (symlink_to_managed / "skills").symlink_to(custom_xdg / "git-loopy" / "skills", target_is_directory=True)

    symlink_to_repo = tmp_path / "symlink-to-repo-client"
    symlink_to_repo.mkdir()
    (symlink_to_repo / "agents").symlink_to(repo_root / "agents", target_is_directory=True)

    real_skill_collision = tmp_path / "real-skill-collision"
    (real_skill_collision / "skills" / "tdd").mkdir(parents=True)
    (real_skill_collision / "skills" / "tdd" / "SKILL.md").write_text("local copy\n", encoding="utf-8")

    agent_dir_collision = tmp_path / "agent-dir-collision"
    (agent_dir_collision / "agents" / "wayfinder.agent.md").mkdir(parents=True)
    (agent_dir_collision / "agents" / "wayfinder.agent.md" / "keep").write_text("keep\n", encoding="utf-8")

    regular_agent_collision = tmp_path / "regular-agent-collision"
    (regular_agent_collision / "agents").mkdir(parents=True)
    (regular_agent_collision / "agents" / "wayfinder.agent.md").write_text(
        "---\nname: wayfinder\ndescription: Hand-authored personal wayfinder.\n---\n",
        encoding="utf-8",
    )

    for bad_client, expected_err in (
        (custom_xdg / "git-loopy", "managed"),
        (symlink_to_managed, "managed"),
        (symlink_to_repo, "repo"),
        (real_skill_collision, "non-symlink"),
        (agent_dir_collision, "directory, not a symlinked agent profile"),
        (regular_agent_collision, "non-symlink agent file"),
    ):
        bad_before = _snapshot_tree(bad_client)
        refused = subprocess.run(
            ["bash", str(linker), "--copilot-home", str(bad_client)],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert refused.returncode != 0, f"expected refusal for {bad_client}"
        assert expected_err.lower() in refused.stderr.lower(), refused.stderr
        assert _snapshot_tree(bad_client) == bad_before
        assert _snapshot_tree(custom_xdg) == managed_before
        assert _snapshot_tree(home) == unselected_home_before
        assert _snapshot_tree(external_target) == external_before

    # Confirm no partial skills/ dir or earlier ask.agent.md symlink was created before refusing wayfinder.agent.md.
    assert not (regular_agent_collision / "skills").exists()
    assert not (regular_agent_collision / "agents" / "ask.agent.md").exists()

    # (f) Managed installation whose `skills` or `profiles` is a symlink to an external directory:
    # destinations aliasing that external target (directly, through a symlinked destination dir,
    # or through a case-insensitive APFS alias) must be refused without changing the external target.
    linked_xdg = tmp_path / "linked-managed-xdg"
    ext_managed_skills = tmp_path / "ExternalManagedSkills"
    ext_managed_profiles = tmp_path / "ExternalManagedProfiles"
    (linked_xdg / "git-loopy").mkdir(parents=True)
    (ext_managed_skills / "tdd").mkdir(parents=True)
    (ext_managed_skills / "tdd" / "SKILL.md").write_text("external managed skill\n", encoding="utf-8")
    ext_managed_profiles.mkdir(parents=True)
    (ext_managed_profiles / "implementation.md").write_text("external managed profile\n", encoding="utf-8")
    (linked_xdg / "git-loopy" / "skills").symlink_to(ext_managed_skills, target_is_directory=True)
    (linked_xdg / "git-loopy" / "profiles").symlink_to(ext_managed_profiles, target_is_directory=True)

    linked_env = _clean_subprocess_env(home=home, xdg_config_home=linked_xdg, copilot_home=selected_client)
    ext_skills_before = _snapshot_tree(ext_managed_skills)
    ext_profiles_before = _snapshot_tree(ext_managed_profiles)
    linked_xdg_before = _snapshot_tree(linked_xdg)

    client_aliasing_ext_skills = tmp_path / "client-aliasing-ext-skills"
    client_aliasing_ext_skills.mkdir()
    (client_aliasing_ext_skills / "skills").symlink_to(ext_managed_skills, target_is_directory=True)

    client_aliasing_ext_profiles = tmp_path / "client-aliasing-ext-profiles"
    client_aliasing_ext_profiles.mkdir()
    (client_aliasing_ext_profiles / "agents").symlink_to(ext_managed_profiles, target_is_directory=True)

    alias_cases: list[tuple[Path, str]] = [
        (ext_managed_skills, "managed skills"),
        (ext_managed_profiles, "managed profiles"),
        (client_aliasing_ext_skills, "managed skills"),
        (client_aliasing_ext_profiles, "managed profiles"),
    ]
    upper_skills = tmp_path / "EXTERNALMANAGEDSKILLS"
    upper_xdg_sub = tmp_path / "LINKED-MANAGED-XDG" / "GIT-LOOPY" / "subclient"
    if upper_skills.exists() and os.path.samefile(ext_managed_skills, upper_skills):
        case_symlink_client = tmp_path / "case-symlink-client"
        case_symlink_client.mkdir()
        (case_symlink_client / "skills").symlink_to(upper_skills, target_is_directory=True)
        alias_cases.extend([
            (upper_skills, "managed skills"),
            (case_symlink_client, "managed skills"),
            (upper_xdg_sub, "managed"),
        ])

    for alias_client, expected_fragment in alias_cases:
        existed_before = alias_client.exists() or alias_client.is_symlink()
        alias_before = _snapshot_tree(alias_client) if existed_before else {}
        refused = subprocess.run(
            ["bash", str(linker), "--copilot-home", str(alias_client)],
            cwd=str(repo_root),
            env=linked_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert refused.returncode != 0, f"expected refusal for {alias_client}"
        assert expected_fragment.lower() in refused.stderr.lower(), refused.stderr
        if existed_before:
            assert _snapshot_tree(alias_client) == alias_before
        else:
            assert not alias_client.exists() and not alias_client.is_symlink()
        assert _snapshot_tree(ext_managed_skills) == ext_skills_before
        assert _snapshot_tree(ext_managed_profiles) == ext_profiles_before
        assert _snapshot_tree(linked_xdg) == linked_xdg_before


def test_opt_in_agents_do_not_autoload_replace_runner_profiles_or_shadow_planner(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    custom_xdg = tmp_path / "xdg"
    copilot_dir = home / ".copilot"
    copilot_dir.mkdir(parents=True)
    custom_xdg.mkdir(parents=True)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("COPILOT_HOME", str(copilot_dir))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(custom_xdg))
    for key in (
        "GIT_LOOPY_MODEL",
        "GIT_LOOPY_REASONING_EFFORT",
        "GIT_LOOPY_CONTEXT_TIER",
        "GIT_LOOPY_ROUTE_POLICY",
    ):
        monkeypatch.delenv(key, raising=False)

    # 1. Opening the combined checkout alone registers zero project Skills and zero interactive agents.
    skills_before, agents_before = _discover_client_surface(copilot_dir, repo_root)
    assert skills_before == []
    assert agents_before == []

    # 2. Explicit opt-in makes the interactive definitions and valid frontmatter available in the client.
    env = _clean_subprocess_env(home=home, xdg_config_home=custom_xdg, copilot_home=copilot_dir)
    res = subprocess.run(
        ["bash", str(repo_root / "scripts" / "link-skills.sh")],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res.returncode == 0
    skills_after, agents_after = _discover_client_surface(copilot_dir, repo_root)
    assert len(skills_after) == 45
    assert len(agents_after) == 52
    assert "wayfinder" in agents_after
    assert "to-spec" in agents_after
    assert "to-tickets" not in agents_after
    assert "git-loopy-planner" not in agents_after

    for agent_md in sorted((copilot_dir / "agents").glob("*.agent.md")):
        raw = agent_md.read_text(encoding="utf-8")
        parts = raw.split("---", 2)
        assert len(parts) == 3, f"{agent_md.name} missing YAML frontmatter"
        header = yaml.safe_load(parts[1])
        assert header["name"] == agent_md.name.removesuffix(".agent.md")
        assert isinstance(header.get("description"), str) and header["description"].strip()

    # 3. Managed Runner profiles, catalog winner precedence, and `git-loopy plan` remain isolated
    # even after developer links and interactive agents are active in COPILOT_HOME!
    managed = seed_profile_install(os.environ, ("to-tickets", "research", "tdd", "code-review"))
    assert managed.profile_root is not None
    (managed.profile_root / "planning.md").write_text(
        "---\nrequired-skills:\n  - to-tickets\npermitted-skills:\n  - research\n"
        "access: full\n---\n\nManaged Planner instructions.\n",
        encoding="utf-8",
    )
    (managed.root / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Managed pinned TDD description.\n---\n",
        encoding="utf-8",
    )
    record_path = skill_install.install_record_path(os.environ)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["sha256"] = skill_install.catalog_digest(managed.root)
    record["profiles_sha256"] = skill_install.catalog_digest(managed.profile_root)
    record_path.write_text(json.dumps(record), encoding="utf-8")

    status = skill_install.inspect_installed_catalog(
        skill_install.read_expected_catalog_target(), os.environ
    )
    assert status.state == "matching"
    assert status.skills_state == "matching"
    assert status.profiles_state == "matching"

    # Managed session profile loads from XDG_CONFIG_HOME/git-loopy/profiles, never from COPILOT_HOME/agents.
    impl_profile = agent_profiles.load_session_profile(
        managed.profile_root, "implementation", skills=managed.root
    )
    assert impl_profile.instructions == "implementation role delta."
    review_profile = agent_profiles.load_session_profile(
        managed.profile_root, "review", skills=managed.root
    )
    assert review_profile.access == "read-only"

    # Personal linked Skill in COPILOT_HOME loses name clash to managed packaged catalog winner.
    personal_reported = [
        SimpleNamespace(
            name="tdd",
            description="Developer linked personal TDD edit",
            enabled=True,
            source="personal-copilot",
            user_invocable=True,
            path=str((copilot_dir / "skills" / "tdd" / "SKILL.md").resolve()),
            plugin_name=None,
        )
    ]
    resolved_catalog = skill_catalog.build_skill_catalog(
        personal_reported,
        repo_root=repo_root,
        installed_skills_dir=managed.root,
    )
    assert resolved_catalog.winners["tdd"].source_kind == "packaged"
    assert resolved_catalog.winners["tdd"].description == "Managed pinned TDD description."

    # Launching `git-loopy plan` from inside the combined checkout with opt-in agents linked in
    # COPILOT_HOME succeeds without Planner shadowing and stages private copies from managed.root.
    fake_copilot = tmp_path / "fake-copilot"
    fake_copilot.write_text("#!/bin/sh\necho 'GitHub Copilot CLI 1.0.99-0.'\n", encoding="utf-8")
    fake_copilot.chmod(0o755)
    launches: list[list[str]] = []
    monkeypatch.setattr(
        shutil,
        "which",
        lambda cmd, *a, **kw: str(fake_copilot) if cmd == "copilot" else None,
    )
    monkeypatch.setattr(os, "execv", lambda path, argv: launches.append(list(argv)))
    monkeypatch.setattr(subprocess, "call", lambda argv: launches.append(list(argv)) or 0)
    monkeypatch.chdir(repo_root)

    assert cli.main(["plan", "https://example.invalid/issues/1068"]) == 0
    assert len(launches) == 1
    planner_root = custom_xdg / "git-loopy" / "planner" / str(os.getpid())
    assert "--agent" in launches[0]
    assert launches[0][launches[0].index("--agent") + 1] == "git-loopy-planner"
    staged_planner = (planner_root / ".github" / "agents" / "git-loopy-planner.agent.md").read_text(encoding="utf-8")
    assert "Managed Planner instructions." in staged_planner
    assert not any(p.is_symlink() for p in planner_root.rglob("*"))


def test_completion_hooks_preserve_personal_first_checkout_second_and_absent_stand_down(
    repo_root: Path, tmp_path: Path
) -> None:
    hooks_dir = repo_root / ".github" / "hooks"
    hook_files = sorted(p.name for p in hooks_dir.iterdir())
    assert hook_files == [
        "git-loopy-agent-stop.py",
        "git-loopy-chain.json",
        "git-loopy-chain.sh",
        "git-loopy-hook-log.sh",
    ]
    hook_cfg = json.loads((hooks_dir / "git-loopy-chain.json").read_text(encoding="utf-8"))
    assert hook_cfg == {
        "version": 1,
        "hooks": {
            "subagentStop": [{"type": "command", "bash": ".github/hooks/git-loopy-chain.sh complete"}],
            "agentStop": [{"type": "command", "bash": ".github/hooks/git-loopy-chain.sh reenter"}],
        },
    }

    # Build a disposable combined checkout copy and a disposable git worktree so hook logs stay isolated.
    checkout = tmp_path / "combined-checkout"
    (checkout / ".github" / "hooks").mkdir(parents=True)
    for name in hook_files:
        src = hooks_dir / name
        dst = checkout / ".github" / "hooks" / name
        shutil.copy2(src, dst)

    work_repo = tmp_path / "work-repo"
    work_repo.mkdir()
    clean_git_env = _clean_subprocess_env(home=tmp_path / "git-home")
    subprocess.run(["git", "init", "-q", "-b", "main", str(work_repo)], env=clean_git_env, check=True)
    subprocess.run(["git", "-C", str(work_repo), "config", "user.name", "Hook Test"], env=clean_git_env, check=True)
    subprocess.run(["git", "-C", str(work_repo), "config", "user.email", "hook@example.invalid"], env=clean_git_env, check=True)
    subprocess.run(["git", "-C", str(work_repo), "config", "commit.gpgsign", "false"], env=clean_git_env, check=True)
    subprocess.run(["git", "-C", str(work_repo), "commit", "-q", "--allow-empty", "-m", "init"], env=clean_git_env, check=True)

    personal_copilot = tmp_path / "personal-copilot"
    personal_chain = personal_copilot / "skills" / "setup-git-loopy-skills" / "scripts" / "chain.sh"
    checkout_chain = checkout / "skills" / "setup-git-loopy-skills" / "scripts" / "chain.sh"
    retired_personal_next = personal_copilot / "skills" / "next" / "scripts" / "chain.sh"
    retired_checkout_next = checkout / "skills" / "next" / "scripts" / "chain.sh"

    for path, source_label in ((personal_chain, "personal"), (checkout_chain, "checkout")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "cat >/dev/null\n"
            f'printf \'{{"decision":"allow","helper":"{source_label}","subcommand":"%s"}}\\n\' "$1"\n',
            encoding="utf-8",
        )
        path.chmod(0o755)

    for retired in (retired_personal_next, retired_checkout_next):
        retired.parent.mkdir(parents=True, exist_ok=True)
        retired.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "cat >/dev/null\n"
            'if [ "$1" = "reenter" ]; then\n'
            '  printf \'{"decision":"block","reason":"retired-next-router"}\\n\'\n'
            "  exit 99\n"
            "fi\n"
            'printf \'{"continue":false,"helper":"legacy-next","subcommand":"%s"}\\n\' "$1"\n',
            encoding="utf-8",
        )
        retired.chmod(0o755)

    resolver = checkout / ".github" / "hooks" / "git-loopy-chain.sh"
    hook_env = _clean_subprocess_env(home=tmp_path / "git-home", copilot_home=personal_copilot)

    subagent_event = json.dumps({
        "sessionId": "session-1075",
        "timestamp": "2026-12-20T12:00:00Z",
        "cwd": str(work_repo),
        "agentId": "subagent-1",
        "agentType": "code-review-agent",
        "stopReason": "end_turn",
    })
    agent_event = json.dumps({
        "sessionId": "session-1075",
        "timestamp": "2026-12-20T12:01:00Z",
        "cwd": str(work_repo),
        "stop_hook_active": False,
    })

    def invoke(subcommand: str, payload: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(resolver), subcommand],
            cwd=str(work_repo),
            env=hook_env,
            input=payload,
            capture_output=True,
            text=True,
            check=False,
        )

    # 1. Both helpers present -> personal helper wins for subagentStop and agentStop.
    r1 = invoke("complete", subagent_event)
    assert r1.returncode == 0
    assert json.loads(r1.stdout) == {"decision": "allow", "helper": "personal", "subcommand": "complete"}

    r2 = invoke("reenter", agent_event)
    assert r2.returncode == 0
    assert json.loads(r2.stdout) == {"decision": "allow", "helper": "personal", "subcommand": "reenter"}

    # 2. Personal helper absent -> combined checkout helper runs for subagentStop and agentStop.
    personal_chain.unlink()
    r3 = invoke("complete", subagent_event)
    assert r3.returncode == 0
    assert json.loads(r3.stdout) == {"decision": "allow", "helper": "checkout", "subcommand": "complete"}

    r4 = invoke("reenter", agent_event)
    assert r4.returncode == 0
    assert json.loads(r4.stdout) == {"decision": "allow", "helper": "checkout", "subcommand": "reenter"}

    # 3. Real checkout setup helper end-to-end with fake completion ledger row when personal helper is absent.
    shutil.rmtree(checkout / "skills" / "setup-git-loopy-skills")
    shutil.copytree(
        repo_root / "skills" / "setup-git-loopy-skills",
        checkout / "skills" / "setup-git-loopy-skills",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    ledger_path = work_repo / ".git-loopy" / "subagents.jsonl"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(
        json.dumps({
            "target": "issue-1075",
            "session_id": "session-1075",
            "finish_time": "2026-12-20T12:00:30Z",
            "outcome": "published",
        }) + "\n",
        encoding="utf-8",
    )
    r_real_block = invoke("reenter", agent_event)
    assert r_real_block.returncode == 0
    assert json.loads(r_real_block.stdout) == {
        "decision": "block",
        "reason": "A run completed. Read its evidence and report the outcome without starting another run.",
        "targets": ["issue-1075"],
    }

    # 4. Both setup helpers absent, retired `skills/next` present -> complete can finish legacy row,
    # while agentStop stands down with exit 0 and NEVER reactivates the retired router.
    shutil.rmtree(checkout / "skills" / "setup-git-loopy-skills")
    r5 = invoke("complete", subagent_event)
    assert r5.returncode == 0
    assert json.loads(r5.stdout) == {"continue": False, "helper": "legacy-next", "subcommand": "complete"}

    r6 = invoke("reenter", agent_event)
    assert r6.returncode == 0
    assert r6.stdout == ""
    assert "no chain.sh found" in r6.stderr
    assert "retired-next-router" not in r6.stdout + r6.stderr

    # 5. All helpers absent -> subagentStop also stands down cleanly with exit 0.
    retired_personal_next.unlink()
    retired_checkout_next.unlink()
    r7 = invoke("complete", subagent_event)
    assert r7.returncode == 0
    assert r7.stdout == ""
    assert "no chain.sh found" in r7.stderr

    log_rows = [
        json.loads(line)
        for line in (work_repo / ".git-loopy" / "hook-invocations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(log_rows) == 8
    assert log_rows[-2]["decision"] == {"decision": "stand-down", "reason": "chain-not-found"}
    assert log_rows[-1]["decision"] == {"decision": "stand-down", "reason": "chain-not-found"}


def test_imported_maintenance_automation_and_workflows_remain_inactive(
    repo_root: Path
) -> None:
    provenance = json.loads((repo_root / PROVENANCE_RELPATH).read_text(encoding="utf-8"))
    relocated = provenance["relocated_outside_automatic_discovery"]

    for src_active, dst_inactive in relocated.items():
        active_path = repo_root / src_active.rstrip("/")
        assert not active_path.exists(), f"imported automation path {src_active} became active again"
        inactive_target = (
            repo_root / "scripts/upstream-sync/skills/upstream-sync/SKILL.archived.md"
            if src_active == ".github/skills/upstream-sync/"
            else repo_root / dst_inactive.rstrip("/")
        )
        assert inactive_target.exists(), f"relocated archive path missing: {inactive_target}"

    # No active workflow under .github/workflows invokes upstream-sync or imported skill sync schedules.
    for wf_path in sorted((repo_root / ".github" / "workflows").glob("*.yml")):
        text = wf_path.read_text(encoding="utf-8")
        assert "upstream-sync.py" not in text, f"{wf_path.name} invokes inactive upstream-sync.py"
        assert "agent-upstream-sync" not in text, f"{wf_path.name} references agent-upstream-sync"
        assert "UPSTREAM_SYNC_TOKEN" not in text, f"{wf_path.name} references UPSTREAM_SYNC_TOKEN"

    # Archived upstream-sync directory contains zero live SKILL.md files and zero .github/hooks files.
    inactive_root = repo_root / provenance["layout"]["inactive_automation_root"]
    assert list(inactive_root.rglob("SKILL.md")) == []
    assert (inactive_root / "skills" / "upstream-sync" / "SKILL.archived.md").is_file()
