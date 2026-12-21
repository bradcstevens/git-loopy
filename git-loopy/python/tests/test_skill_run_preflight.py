from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from git_loopy.config import RunConfig, SkillPolicyInput, SkillPolicyInputs
from git_loopy.prompt import PromptMetadataError
from git_loopy.skill_policy import (
    SkillCatalog,
    SkillCatalogWinner,
    SkillInventoryUnavailable,
    MissingRequiredSkills,
)
from git_loopy.skill_install import SkillInstallError, installed_catalog_dir, installed_profiles_dir
from git_loopy.skill_run_preflight import resolve_run_skill_preflight
from tests.fakes import FakeGitClient
from tests.profile_fixtures import seed_profile_install

_PROFILE_CONFORMANCE = json.loads(
    (Path(__file__).resolve().parents[2] / "conformance/agent-profiles.json").read_text(),
)


@pytest.mark.asyncio
@pytest.mark.parametrize("declaration", ["[]", "tdd", "\n  - tdd"])
async def test_run_refuses_retired_required_skills_in_custom_instructions(
    tmp_path: Path, declaration: str,
) -> None:
    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return SkillCatalog(winners={})

    with pytest.raises(PromptMetadataError, match="Remove.*required-skills"):
        await resolve_run_skill_preflight(
            object(),
            config=RunConfig(),
            git=FakeGitClient(tmp_path),
            prompt_text=f"---\nrequired-skills: {declaration}\n---\n# Custom\n",
            repo_root=tmp_path,
            installed_skills_dir=tmp_path / "skills",
            workspace=tmp_path / "workspace",
            discoverer=discoverer,
        )


def _write_skill(root: Path, name: str) -> Path:
    skill = root / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {name} description\n---\n",
        encoding="utf-8",
    )
    return skill


@pytest.mark.asyncio
async def test_configured_run_resolves_and_materializes_one_frozen_exposure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    packaged = seed_profile_install(os.environ, ("code-review",), monkeypatch=monkeypatch).root
    project_skill = _write_skill(repo / ".copilot" / "skills", "project-skill")
    discovered = SkillCatalog(
        winners={
            "project-skill": SkillCatalogWinner(
                "project-skill",
                "project",
                path=project_skill / "SKILL.md",
                project_path=project_skill,
            ),
            "code-review": SkillCatalogWinner(
                "code-review",
                "packaged",
                path=packaged / "code-review" / "SKILL.md",
            ),
        }
    )
    calls: list[tuple[object, Path]] = []

    async def discoverer(client: object, **kwargs: object) -> SkillCatalog:
        calls.append((client, Path(str(kwargs["discovery_directory"]))))
        return discovered

    client = object()
    result = await resolve_run_skill_preflight(
        client,
        config=RunConfig(
            skill_policy=SkillPolicyInputs(
                project=SkillPolicyInput(
                    present=True,
                    names=("code-review", "project-skill"),
                )
            )
        ),
        git=FakeGitClient(repo, tracked_paths=(project_skill,)),
        prompt_text="# Custom Run instructions\n",
        repo_root=repo,
        installed_skills_dir=packaged,
        workspace=tmp_path / "workspace",
        discoverer=discoverer,
    )

    assert calls == [(client, tmp_path / "workspace" / "discovery")]
    assert result.exposure.policy.enabled == ("code-review", "project-skill")
    assert result.exposure.policy.required == ("code-review",)
    assert tuple(sorted(path.name for path in result.exposure.directory.iterdir())) == (
        "code-review",
        "project-skill",
    )
    assert result.event_payload == {
        "base_scope": "project",
        "enabled": ["code-review", "project-skill"],
        "fallback": None,
        "legacy_denied": [],
        "migration_warning": False,
        "required": ["code-review"],
        "source_kinds": {
            "project-skill": "project",
            "code-review": "packaged",
        },
    }
    assert str(tmp_path) not in repr(result.event_payload)


@pytest.mark.asyncio
async def test_unconfigured_run_uses_only_packaged_minimal_winners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    packaged = seed_profile_install(os.environ, ("code-review",), monkeypatch=monkeypatch).root
    required = packaged / "code-review"
    personal = _write_skill(tmp_path / "personal", "personal")
    project = _write_skill(repo / ".copilot" / "skills", "opportunistic")

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return SkillCatalog(
            winners={
                "code-review": SkillCatalogWinner(
                    "code-review", "personal", path=required / "SKILL.md"
                ),
                "personal": SkillCatalogWinner(
                    "personal", "personal", path=personal / "SKILL.md"
                ),
                "opportunistic": SkillCatalogWinner(
                    "opportunistic",
                    "project",
                    path=project / "SKILL.md",
                    project_path=project,
                ),
            }
        )

    result = await resolve_run_skill_preflight(
        object(),
        config=RunConfig(),
        git=FakeGitClient(repo),
        prompt_text="# Custom Run instructions\n",
        repo_root=repo,
        installed_skills_dir=packaged,
        workspace=tmp_path / "workspace",
        discoverer=discoverer,
    )

    assert result.exposure.policy.enabled == ("code-review",)
    assert dict(result.exposure.policy.source_kinds) == {"code-review": "packaged"}
    assert [path.name for path in result.exposure.directory.iterdir()] == ["code-review"]


@pytest.mark.asyncio
async def test_unavailable_inventory_fails_only_an_explicit_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    packaged = seed_profile_install(os.environ, ("code-review",), monkeypatch=monkeypatch).root

    async def unavailable(_client: object, **_kwargs: object) -> SkillCatalog:
        raise RuntimeError("inventory unavailable")

    with pytest.raises(SkillInventoryUnavailable) as raised:
        await resolve_run_skill_preflight(
            object(),
            config=RunConfig(
                skill_policy=SkillPolicyInputs(
                    global_=SkillPolicyInput(present=True, names=("code-review",))
                )
            ),
            git=FakeGitClient(repo),
            prompt_text="# Custom Run instructions\n",
            repo_root=repo,
            installed_skills_dir=packaged,
            workspace=tmp_path / "configured-workspace",
            discoverer=unavailable,
        )

    assert raised.value.names == ("code-review",)

    fallback = await resolve_run_skill_preflight(
        object(),
        config=RunConfig(),
        git=FakeGitClient(repo),
        prompt_text="# Custom Run instructions\n",
        repo_root=repo,
        installed_skills_dir=packaged,
        workspace=tmp_path / "fallback-workspace",
        discoverer=unavailable,
    )

    assert fallback.exposure.policy.enabled == ("code-review",)
    assert fallback.exposure.policy.fallback == "minimal"


@pytest.mark.asyncio
@pytest.mark.parametrize("case", _PROFILE_CONFORMANCE["preflight_cases"], ids=lambda c: c["id"])
async def test_preflight_requires_the_union_of_all_in_run_profiles(
    tmp_path: Path, case: dict,
) -> None:
    from git_loopy.skill_catalog import build_skill_catalog

    root = installed_catalog_dir(os.environ)

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return build_skill_catalog((), repo_root=tmp_path, installed_skills_dir=root)

    required = tuple(case["required"])
    missing = case["missing"]
    config = RunConfig() if case["enabled"] is None else RunConfig(
        skill_policy=SkillPolicyInputs(
            project=SkillPolicyInput(
                present=True, names=tuple(case["enabled"]),
            ),
        ),
    )
    request = resolve_run_skill_preflight(
        object(), config=config, git=FakeGitClient(tmp_path),
        prompt_text="# Custom\n", repo_root=tmp_path,
        installed_skills_dir=root, workspace=tmp_path / "workspace",
        discoverer=discoverer,
    )
    if missing is not None:
        with pytest.raises(MissingRequiredSkills) as error:
            await request
        assert error.value.names == (missing,)
    else:
        result = await request
        assert result.exposure.policy.required == required
        assert result.exposure.policy.enabled == required


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["missing", "drifted"])
async def test_preflight_refuses_an_unmatched_profile_root_before_discovery(
    tmp_path: Path, damage: str,
) -> None:
    root = installed_profiles_dir(os.environ)
    if damage == "missing":
        root.rename(root.with_name("saved-profiles"))
    else:
        (root / "docs.md").write_text("edited\n", encoding="utf-8")

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        pytest.fail("Discovery ran before the profile refusal")

    with pytest.raises(SkillInstallError, match="profiles.*matching"):
        await resolve_run_skill_preflight(
            object(), config=RunConfig(), git=FakeGitClient(tmp_path),
            prompt_text="# Custom\n", repo_root=tmp_path,
            installed_skills_dir=installed_catalog_dir(os.environ),
            workspace=tmp_path / "workspace", discoverer=discoverer,
        )


def _setup_snapshot_binding_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    condition: str,
) -> tuple[dict[str, str], Path]:
    """Prepare one isolated home/config environment in the requested ``snapshot_binding_cases`` condition."""
    import shutil
    from git_loopy import skill_install
    from tests.profile_fixtures import (
        _PRODUCTION_READ_EXPECTED_CATALOG_TARGET,
        bind_expected_snapshot,
        build_synthetic_snapshot,
    )
    from tests.test_skill_install_upgrade import _seed_v0_11_3_legacy_install

    home = tmp_path / f"home-{condition}"
    xdg = home / ".config"
    copilot_home = home / ".copilot"
    home.mkdir(parents=True)
    copilot_home.mkdir(parents=True)
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "COPILOT_HOME": str(copilot_home),
    }

    expected_snap = build_synthetic_snapshot(
        required=("code-review", "diagnosing-bugs", "tdd"),
        extra_skills=("prototype", "research", "to-tickets"),
        role_overrides={
            "planning": (("to-tickets",), ("research",), "full", "Planner snapshot delta."),
            "implementation": (("tdd",), ("prototype", "codebase-design"), "full", "Implementation snapshot delta."),
            "bugfix": (("diagnosing-bugs", "tdd"), ("codebase-design",), "full", "Bugfix snapshot delta."),
            "review": (("code-review",), (), "read-only", "Reviewer snapshot delta."),
        },
        skill_bodies={
            "tdd": "---\nname: tdd\ndescription: Released snapshot TDD.\n---\n\nReleased TDD body.\n",
            "to-tickets": "---\nname: to-tickets\ndescription: Released snapshot to-tickets.\n---\n\nReleased to-tickets body.\n",
            "research": "---\nname: research\ndescription: Released snapshot research.\n---\n\nReleased research body.\n",
            "prototype": "---\nname: prototype\ndescription: Released snapshot prototype.\n---\n\nReleased prototype body.\n",
        },
    )
    stale_snap = build_synthetic_snapshot(
        release_version="0.11.2",
        required=("code-review", "diagnosing-bugs", "tdd"),
        role_overrides={
            "planning": (("to-tickets",), (), "full", "Stale Planner delta."),
            "implementation": (("tdd",), (), "full", "Stale Implementation delta."),
        },
    )

    # Plant both a live checkout edit and a same-named personal Copilot replacement
    # so any fallback to a live checkout or personal copy would be immediately observable!
    repo = tmp_path / f"repo-{condition}"
    (repo / "skills" / "tdd").mkdir(parents=True)
    (repo / "skills" / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: LIVE CHECKOUT EDIT.\n---\n\nLIVE CHECKOUT BODY.\n",
        encoding="utf-8",
    )
    (repo / "skills" / "to-tickets").mkdir(parents=True)
    (repo / "skills" / "to-tickets" / "SKILL.md").write_text(
        "---\nname: to-tickets\ndescription: LIVE CHECKOUT TO-TICKETS.\n---\n\nLIVE CHECKOUT TO-TICKETS.\n",
        encoding="utf-8",
    )
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles" / "implementation.md").write_text(
        "---\nrequired-skills:\n  - tdd\npermitted-skills: []\naccess: full\n---\nLIVE CHECKOUT PROFILE.\n",
        encoding="utf-8",
    )
    (repo / "profiles" / "planning.md").write_text(
        "---\nrequired-skills:\n  - to-tickets\npermitted-skills: []\naccess: full\n---\nLIVE CHECKOUT PLANNER.\n",
        encoding="utf-8",
    )
    (copilot_home / "skills" / "tdd").mkdir(parents=True)
    (copilot_home / "skills" / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: PERSONAL REPLACEMENT TDD.\n---\n\nPERSONAL REPLACEMENT BODY.\n",
        encoding="utf-8",
    )
    (copilot_home / "skills" / "to-tickets").mkdir(parents=True)
    (copilot_home / "skills" / "to-tickets" / "SKILL.md").write_text(
        "---\nname: to-tickets\ndescription: PERSONAL REPLACEMENT TO-TICKETS.\n---\n\nPERSONAL TO-TICKETS.\n",
        encoding="utf-8",
    )

    bind_expected_snapshot(monkeypatch, expected_snap)

    if condition == "matching":
        skill_install.refresh_installed_catalog(expected_snap, env=env)
    elif condition == "absent":
        pass
    elif condition == "legacy_migratable":
        _seed_v0_11_3_legacy_install(env, repo=None, schema_version=2)
    elif condition == "stale_snapshot":
        skill_install.refresh_installed_catalog(stale_snap, env=env)
    elif condition == "drifted_managed":
        skill_install.refresh_installed_catalog(expected_snap, env=env)
        (skill_install.installed_profiles_dir(env) / "implementation.md").write_text(
            "---\nrequired-skills:\n  - tdd\npermitted-skills: []\naccess: full\n---\nDRIFTED PROFILE.\n",
            encoding="utf-8",
        )
    elif condition == "interrupted_replacement":
        skill_install.refresh_installed_catalog(stale_snap, env=env)
        real_replace = Path.replace

        def _interrupt_profiles(self: Path, target: Path) -> Path:
            if Path(target).name == "profiles":
                raise OSError("simulated interruption")
            return real_replace(self, target)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "replace", _interrupt_profiles)
            with pytest.raises(SkillInstallError):
                skill_install.refresh_installed_catalog(expected_snap, env=env)
    elif condition == "symlinked_path":
        dev_target = tmp_path / f"dev-target-{condition}"
        dev_target.mkdir()
        (dev_target / "SKILL.md").write_text("---\nname: dev\ndescription: Dev.\n---\n", encoding="utf-8")
        (xdg / "git-loopy").mkdir(parents=True, exist_ok=True)
        skill_install.installed_catalog_dir(env).symlink_to(dev_target, target_is_directory=True)
    elif condition == "ambiguous_ownership":
        unowned = skill_install.installed_catalog_dir(env) / "unowned"
        unowned.mkdir(parents=True)
        (unowned / "SKILL.md").write_text("---\nname: unowned\ndescription: Unowned.\n---\n", encoding="utf-8")
    elif condition == "corrupt_snapshot":
        skill_install.refresh_installed_catalog(stale_snap, env=env)
        corrupt_dir = tmp_path / "corrupt-packaged-snapshot"
        shutil.copytree(expected_snap.root, corrupt_dir)
        (corrupt_dir / "skills" / "tdd" / "SKILL.md").write_text("corrupted bytes\n", encoding="utf-8")
        monkeypatch.setattr(
            skill_install,
            "read_expected_catalog_target",
            lambda *_a, **_kw: _PRODUCTION_READ_EXPECTED_CATALOG_TARGET(
                corrupt_dir, expected_release_version=expected_snap.release_version
            ),
        )
    else:
        raise AssertionError(f"unhandled condition {condition!r}")

    return env, repo


@pytest.mark.parametrize("case", _PROFILE_CONFORMANCE["snapshot_binding_cases"], ids=lambda c: c["id"])
def test_conformance_snapshot_binding_across_planner_local_and_remote_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: dict[str, object]
) -> None:
    """#1080 Conformance adapter: Planner, local Run preflight/session entry, and remote execution bind to the verified snapshot."""
    import asyncio
    import shutil
    import subprocess
    from types import SimpleNamespace
    from copilot.generated.session_events import PermissionRequestCustomTool
    from git_loopy import cli, copilot_client, github_actions_worker, skill_install
    from git_loopy.agent_profiles import AgentProfileError
    from git_loopy.persist import EventLogWriter
    from git_loopy.session import IterationSession
    from git_loopy.session_outcome import SessionTermination
    from git_loopy.sinks import SinkFanout
    from git_loopy.skill_catalog import build_skill_catalog
    from tests.test_session import FakeCopilotClient, _StubConfig

    condition = str(case["condition"])
    refresh_outcome = str(case["refresh_outcome"])
    entry_allowed = bool(case["entry_allowed"])

    env, repo = _setup_snapshot_binding_state(tmp_path, monkeypatch, condition=condition)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    for clear_key in (
        "GIT_LOOPY_MODEL",
        "GIT_LOOPY_REASONING_EFFORT",
        "GIT_LOOPY_CONTEXT_TIER",
        "GIT_LOOPY_ROUTE_POLICY",
    ):
        monkeypatch.delenv(clear_key, raising=False)

    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "AGENTS.md").write_text(
        "## Feedback loops\n\n| Loop | Command |\n| --- | --- |\n| Tests | `true` |\n",
        encoding="utf-8",
    )
    (repo / "git-loopy").mkdir(exist_ok=True)
    (repo / "git-loopy" / "config.toml").write_text(
        'route_policy = "static"\nmodel = "gpt-6.1-sol"\nreasoning_effort = "high"\n'
        '[routing]\nplanning = { model = "gpt-6.1-sol", effort = "xhigh" }\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(repo)

    # 1. Direct pre-refresh entry gate check (`require_matching_installed_catalog`,
    #    `resolve_run_skill_preflight`, local `IterationSession`, and unrefreshed remote worker):
    #    Only `matching` is accepted without authorized refresh; every non-matching state refuses!
    personal_sdk_skills = [
        SimpleNamespace(
            name="tdd",
            description="PERSONAL REPLACEMENT TDD.",
            enabled=True,
            source="personal-copilot",
            user_invocable=True,
            path=str(Path(env["COPILOT_HOME"]) / "skills" / "tdd" / "SKILL.md"),
            plugin_name=None,
        ),
        SimpleNamespace(
            name="personal-extra",
            description="Personal extra Skill.",
            enabled=True,
            source="personal-copilot",
            user_invocable=True,
            path=str(Path(env["COPILOT_HOME"]) / "skills" / "tdd" / "SKILL.md"),
            plugin_name=None,
        ),
    ]

    async def _discoverer(_client: object, **kwargs: object) -> SkillCatalog:
        return build_skill_catalog(
            personal_sdk_skills,
            repo_root=Path(str(kwargs["repo_root"])),
            installed_skills_dir=Path(str(kwargs["installed_skills_dir"])),
        )

    if not entry_allowed:
        if condition != "corrupt_snapshot":
            status = skill_install.inspect_installed_catalog(
                skill_install.read_expected_catalog_target(), env
            )
            assert status.condition == condition

        with pytest.raises(SkillInstallError):
            skill_install.require_matching_installed_catalog(env)

        with pytest.raises(SkillInstallError):
            asyncio.run(
                resolve_run_skill_preflight(
                    object(),
                    config=RunConfig(),
                    git=FakeGitClient(repo),
                    prompt_text="# Run instructions\n",
                    repo_root=repo,
                    installed_skills_dir=skill_install.installed_catalog_dir(env),
                    workspace=tmp_path / f"ws-refused-{condition}",
                    discoverer=_discoverer,
                    env=env,
                )
            )

        fake_local = FakeCopilotClient()
        with EventLogWriter(tmp_path / f"local-refused-{condition}.jsonl") as log:
            with pytest.raises(AgentProfileError):
                asyncio.run(
                    IterationSession(
                        fake_local,
                        config=_StubConfig(),
                        event_log=log,
                        sinks=SinkFanout(()),
                        run_id="01ABCDEFGHJKMNPQRSTVWXYZ12",
                        iter_num=1,
                        profile_key="implementation",
                        working_directory=str(repo),
                    ).__aenter__()
                )
        assert fake_local.create_calls == []

    # 2. Authorized refresh behavior (used by Planner launch prep, `loop.run`, and remote worker):
    fake_copilot_bin = str(tmp_path / "substitute-copilot")
    real_which = shutil.which
    real_sub_run = subprocess.run
    planner_launches: list[list[str]] = []

    monkeypatch.setattr(
        shutil,
        "which",
        lambda cmd, *a, **kw: fake_copilot_bin if cmd == "copilot" else real_which(cmd, *a, **kw),
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, *a, **kw: (
            subprocess.CompletedProcess(argv, 0, "GitHub Copilot CLI 1.0.99-0.\n", "")
            if argv == [fake_copilot_bin, "--version"]
            else real_sub_run(argv, *a, **kw)
        ),
    )
    monkeypatch.setattr(os, "execv", lambda _p, argv: planner_launches.append(list(argv)))
    monkeypatch.setattr(subprocess, "call", lambda argv: planner_launches.append(list(argv)) or 0)

    if refresh_outcome == "refused":
        assert cli.main(["plan", "spec-1080.md"]) == 1
        assert planner_launches == []

        remote_calls: list[dict[str, object]] = []

        class _RefusedRemoteClient:
            async def start(self) -> None:
                remote_calls.append({"started": True})

            async def stop(self) -> None:
                pass

        monkeypatch.setattr(copilot_client, "make_copilot_client", lambda **_kw: _RefusedRemoteClient())
        obs = asyncio.run(
            github_actions_worker._run_agent_session(
                {
                    "issue_ref": 1080,
                    "prompt": "Work 1080.",
                    "base_revision": "main",
                    "run_id": "01ABCDEFGHJKMNPQRSTVWXYZ12",
                    "send_timeout_seconds": 60.0,
                    "profile_key": "implementation",
                    "disabled_skills": [],
                    "catalog_skills": ["code-review", "diagnosing-bugs", "tdd"],
                },
                github_actions_worker._ArtifactEventLog(tmp_path / f"remote-refused-{condition}.jsonl"),
            )
        )
        assert obs.termination is SessionTermination.CRASHED
        assert remote_calls == []
        return

    # Authorized refresh repairs / migrates / installs cleanly from the local snapshot!
    outcome = skill_install.refresh_installed_catalog(env=env)
    assert outcome.action == refresh_outcome
    roots = skill_install.require_matching_installed_catalog(env)

    # Planner launch preparation with substitute client uses ONLY the verified snapshot
    # (ignoring both the live checkout edits in `repo/skills/` + `repo/profiles/` and
    # the personal replacement in `COPILOT_HOME/skills/to-tickets`).
    assert cli.main(["plan", "spec-1080.md"]) == 0
    assert len(planner_launches) == 1
    plan_argv = planner_launches[0]
    planner_root = Path(plan_argv[plan_argv.index("--add-dir") + 1])
    planner_agent = (planner_root / ".github/agents/git-loopy-planner.agent.md").read_text(encoding="utf-8")
    assert "Planner snapshot delta." in planner_agent
    assert "LIVE CHECKOUT" not in planner_agent
    assert "Stale Planner" not in planner_agent
    planner_to_tickets = (planner_root / ".github/skills/to-tickets/SKILL.md").read_text(encoding="utf-8")
    assert "Released to-tickets body." in planner_to_tickets
    assert "PERSONAL" not in planner_to_tickets
    assert "LIVE CHECKOUT" not in planner_to_tickets

    # Local Run preflight + session entry:
    # - Minimal Skill policy when unconfigured = (`code-review`, `diagnosing-bugs`, `tdd`)
    # - Installed catalog wins name clash over personal replacement (`tdd` -> `packaged`, snapshot bytes)
    # - Required + Permitted exposure enforced; Reviewer read-only enforced; Planner rejected inside Run.
    preflight = asyncio.run(
        resolve_run_skill_preflight(
            object(),
            config=RunConfig(),
            git=FakeGitClient(repo),
            prompt_text="# Run instructions\n",
            repo_root=repo,
            installed_skills_dir=roots.skills,
            workspace=tmp_path / f"ws-ok-{condition}",
            discoverer=_discoverer,
            env=env,
        )
    )
    assert preflight.exposure.policy.enabled == ("code-review", "diagnosing-bugs", "tdd")
    assert preflight.exposure.policy.source_kinds["tdd"] == "packaged"
    exposed_tdd = (preflight.exposure.directory / "tdd" / "SKILL.md").read_text(encoding="utf-8")
    assert "Released TDD body." in exposed_tdd
    assert "PERSONAL" not in exposed_tdd
    assert "LIVE CHECKOUT" not in exposed_tdd

    # Planner profile is never accepted as an in-Run session profile.
    fake_local = FakeCopilotClient()
    with EventLogWriter(tmp_path / f"local-plan-refused-{condition}.jsonl") as log:
        with pytest.raises(AgentProfileError, match="Not an in-Run profile"):
            asyncio.run(
                IterationSession(
                    fake_local,
                    config=_StubConfig(),
                    event_log=log,
                    sinks=SinkFanout(()),
                    run_id="01ABCDEFGHJKMNPQRSTVWXYZ12",
                    iter_num=1,
                    profile_key="planning",
                    skill_exposure=preflight.exposure,
                    working_directory=str(repo),
                ).__aenter__()
            )

    # Local Reviewer session enforces read-only tool exclusions and snapshot role delta.
    with EventLogWriter(tmp_path / f"local-review-{condition}.jsonl") as log:
        async def _check_reviewer() -> None:
            async with IterationSession(
                fake_local,
                config=_StubConfig(),
                event_log=log,
                sinks=SinkFanout(()),
                run_id="01ABCDEFGHJKMNPQRSTVWXYZ12",
                iter_num=1,
                profile_key="review",
                skill_exposure=preflight.exposure,
                working_directory=str(repo),
            ) as rev_session:
                # Disabled Skill (`prototype`) and outside-profile Skill (`tdd` for Reviewer) cannot become reachable!
                assert rev_session.on_permission_request(
                    PermissionRequestCustomTool(
                        tool_name="skill",
                        args={"skill": "prototype"},
                        tool_description="Load prototype",
                        tool_call_id="rev-proto",
                    ),
                    {},
                ).kind == "reject"
                assert rev_session.on_permission_request(
                    PermissionRequestCustomTool(
                        tool_name="skill",
                        args={"skill": "tdd"},
                        tool_description="Load tdd",
                        tool_call_id="rev-tdd",
                    ),
                    {},
                ).kind == "reject"

        asyncio.run(_check_reviewer())
    rev_call = fake_local.create_calls[-1]
    assert rev_call["custom_agents"][0]["prompt"] == "Reviewer snapshot delta."
    assert set(rev_call["excluded_tools"]) >= {"edit", "create", "apply_patch"}

    # Remote worker session entry uses the same verified snapshot installation,
    # never the live checkout or personal copy, and enforces disabled/profile boundaries.
    remote_recorded: dict[str, object] = {}

    class _RemoteSession:
        async def disconnect(self) -> None:
            pass

        async def send_and_wait(self, prompt: str, **_kw: object) -> None:
            remote_recorded["sent_prompt"] = prompt
            handler = remote_recorded["on_permission_request"]
            assert callable(handler)
            # Disabled Permitted Skill (`prototype`) is rejected as `skill_outside_policy`
            assert handler(
                PermissionRequestCustomTool(
                    tool_name="skill",
                    args={"skill": "prototype"},
                    tool_description="Load prototype",
                    tool_call_id="rem-proto",
                ),
                {},
            ).kind == "reject"
            # Enabled Skill outside profile (`code-review` on `implementation`) is rejected as `skill_outside_profile`
            assert handler(
                PermissionRequestCustomTool(
                    tool_name="skill",
                    args={"skill": "code-review"},
                    tool_description="Load code-review",
                    tool_call_id="rem-cr",
                ),
                {},
            ).kind == "reject"

    class _RemoteClient:
        async def start(self) -> None:
            pass

        async def stop(self) -> None:
            pass

        async def create_session(self, **kwargs: object) -> _RemoteSession:
            remote_recorded.update(kwargs)
            return _RemoteSession()

    monkeypatch.setattr(copilot_client, "make_copilot_client", lambda **_kw: _RemoteClient())
    remote_obs = asyncio.run(
        github_actions_worker._run_agent_session(
            {
                "issue_ref": 1080,
                "prompt": "Work 1080.",
                "base_revision": "main",
                "run_id": "01ABCDEFGHJKMNPQRSTVWXYZ12",
                "send_timeout_seconds": 60.0,
                "profile_key": "implementation",
                "disabled_skills": ["prototype"],
                "catalog_skills": ["code-review", "diagnosing-bugs", "prototype", "tdd"],
            },
            github_actions_worker._ArtifactEventLog(tmp_path / f"remote-ok-{condition}.jsonl"),
        )
    )
    assert remote_obs.termination is SessionTermination.COMPLETED
    assert remote_recorded["agent"] == "implementation"
    assert remote_recorded["custom_agents"] == [{
        "name": "implementation",
        "prompt": "Implementation snapshot delta.",
        "infer": False,
        "skills": ["tdd"],
    }]
    assert remote_recorded["skill_directories"] == [str(roots.skills)]
    disabled_skills = remote_recorded["disabled_skills"]
    assert isinstance(disabled_skills, list)
    assert "prototype" in disabled_skills
    assert "code-review" in disabled_skills

