"""Tests for the Skill-policy preflight command and its repair (#516, #517)."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import os
import shutil
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Callable

import pytest

from git_loopy.config import RunConfig, SkillPolicyInput, SkillPolicyInputs
from git_loopy import cli as cli_module
from git_loopy import doctorcmd
from git_loopy import dynamic_route
from git_loopy.dynamic_route import ARTIFICIAL_ANALYSIS_API_KEY_ENV
from git_loopy import labels
from git_loopy import model_listing
from git_loopy import skill_install
from git_loopy.doctorcmd import run_doctor
from git_loopy import settings
from git_loopy.gh import Repo
from git_loopy.git import GitError
from git_loopy.run_environment_preflight import (
    RunEnvironmentPreflight,
    resolve_run_environment_preflight,
)
from git_loopy.skill_policy import SkillCatalog, SkillCatalogWinner
from git_loopy.skill_run_preflight import resolve_run_skill_policy_preflight
from git_loopy.skill_install import refresh_installed_catalog
from git_loopy.skill_source import LicensePin, SkillSourcePin, read_skill_source_pin
from git_loopy.static_route import RoutePolicy
from tests.fakes import FakeGitClient
from tests.profile_fixtures import seed_profile_install


class _CatalogClient:
    async def __aenter__(self) -> _CatalogClient:
        return self

    async def __aexit__(
        self,
        _exception_type: object,
        _exception: object,
        _traceback: object,
    ) -> None:
        return None


class _UnavailableCatalogClient:
    async def __aenter__(self) -> _UnavailableCatalogClient:
        raise RuntimeError("Copilot is unavailable")

    async def __aexit__(
        self,
        _exception_type: object,
        _exception: object,
        _traceback: object,
    ) -> None:
        return None


@pytest.fixture(autouse=True)
def _isolate_environment_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep Skill-policy tests independent of the host's Run environment."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "operator-home")
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "operator-copilot"))
    monkeypatch.setattr(
        doctorcmd,
        "resolve_run_environment_preflight",
        lambda **_kwargs: RunEnvironmentPreflight(()),
    )


def _config(*names: str) -> RunConfig:
    return RunConfig(
        skill_policy=SkillPolicyInputs(
            project=SkillPolicyInput(present=True, names=("code-review", *names))
        )
    )


def _seed_pinned_catalog(
    env: dict[str, str], required: tuple[str, ...] = (),
) -> dict[str, str]:
    """Install a catalog the pin accepts into this scope, and return the scope.

    Doctor derives both the Skill root and the verdict it passes on that root
    from one environment (#518), so a test whose subject is the *policy* has to
    put a matching install under it. Without one every such test would be
    reading a stale-install report instead of the policy report it is about.
    """
    installed = skill_install.installed_catalog_dir(env)
    (installed / "pinned").mkdir(parents=True, exist_ok=True)
    (installed / "pinned" / "SKILL.md").write_text(
        "---\nname: pinned\ndescription: A Skill.\n---\n", encoding="utf-8"
    )
    seed_profile_install(env, required)
    return env


def _pinned_scope(
    tmp_path: Path, *, required: tuple[str, ...] = (), **extra: str,
) -> dict[str, str]:
    """An isolated global config scope already holding the pinned catalog."""
    return _seed_pinned_catalog(
        {
            "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
            "HOME": str(tmp_path / "operator-home"),
            **extra,
        },
        required,
    )


def _matching_rows(tmp_path: Path) -> tuple[str, str]:
    """The install verdict doctor prints before it judges any Skill name."""
    return (
        "Skill catalog | matching | installed revision "
        f"{read_skill_source_pin().revision} matches the pinned revision.",
        f"Agent profiles | matching | {tmp_path / 'xdg/git-loopy/profiles'} | "
        f"pinned revision {read_skill_source_pin().revision}",
    )


@pytest.mark.parametrize("scope", ["project", "global"])
@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("declaration", ["[]", "\n  - tdd", "not-a-list"])
def test_doctor_refuses_retired_prompt_metadata_without_repairing_it(
    tmp_path: Path, scope: str, apply: bool, declaration: str,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = _pinned_scope(tmp_path)
    prompt = (
        repo / "git-loopy/PROMPT.md" if scope == "project"
        else settings.global_prompt_path(env)
    )
    prompt.parent.mkdir(parents=True, exist_ok=True)
    text = f"---\nrequired-skills: {declaration}\n---\nCustom instructions.\n"
    prompt.write_text(text, encoding="utf-8")
    output: list[str] = []

    def unexpected_client() -> None:
        pytest.fail("A retired prompt must be refused before client discovery")

    code = run_doctor(
        config=_config(), repo_root=repo, env=env, client_factory=unexpected_client,
        output_fn=output.append, apply=apply,
    )

    assert code == 1
    assert any("Remove 'required-skills' from PROMPT.md" in row for row in output)
    assert prompt.read_text() == text
    assert not settings.project_config_path(repo).exists()
    assert not settings.global_config_path(env).exists()


def _catalog(**winners: SkillCatalogWinner) -> SkillCatalog:
    winners.setdefault("code-review", SkillCatalogWinner("code-review", "packaged"))
    return SkillCatalog(winners=winners)


def _discoverer(catalog: SkillCatalog) -> Callable[..., object]:
    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return catalog

    return discoverer


def _run(
    tmp_path: Path,
    *,
    config: RunConfig,
    catalog: SkillCatalog,
    tracked_paths: tuple[Path, ...] = (),
    required: tuple[str, ...] = (),
    env: dict[str, str] | None = None,
    apply: bool = False,
    discoverer: Callable[..., object] | None = None,
    environment_resolver: Callable[..., RunEnvironmentPreflight] | None = None,
) -> tuple[int, list[str]]:
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    output: list[str] = []
    environment = _pinned_scope(tmp_path, required=required) if env is None else env
    if required and env is not None:
        seed_profile_install(environment, required)

    async def catalog_discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return catalog

    code = run_doctor(
        config=config,
        repo_root=repo,
        env=environment,
        client_factory=_CatalogClient,
        discoverer=catalog_discoverer if discoverer is None else discoverer,
        git=FakeGitClient(repo, tracked_paths=tracked_paths),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
        apply=apply,
        environment_preflight_resolver=(
            (lambda **_kwargs: RunEnvironmentPreflight(()))
            if environment_resolver is None
            else environment_resolver
        ),
    )
    return code, output


def _run_ca_doctor(
    tmp_path: Path, *, config: RunConfig, catalog: SkillCatalog,
    env: dict[str, str], apply: bool = False,
) -> tuple[int, list[str]]:
    """Exercise doctor through the real shared preflight with offline host adapters."""
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    (repo / "AGENTS.md").write_text(
        "## Feedback loops\n\n| Loop | Command |\n| --- | --- |\n| Tests | `uv run pytest` |\n",
        encoding="utf-8",
    )
    return _run(
        tmp_path, config=config, catalog=catalog, env=env, apply=apply,
        environment_resolver=_host(repo, missing_tool="", authenticated=True),
    )


@pytest.mark.skipif(os.name != "posix", reason="executable shell shim")
@pytest.mark.parametrize("manager", ["pyenv", "asdf", "mise"])
def test_doctor_reports_python_shim_and_interpreter_startup_without_repair(
    tmp_path: Path, manager: str,
) -> None:
    import re
    import shlex
    import sys

    shim = tmp_path / manager / "shims" / "python3"
    shim.parent.mkdir(parents=True)
    shim.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
    shim.chmod(0o755)
    environment = {**os.environ, **_pinned_scope(tmp_path), "PATH": str(shim.parent)}
    original_path = os.environ.get("PATH")
    repo = tmp_path / "repo"
    repo.mkdir()
    agents = "## Feedback loops\n\n| Loop | Command |\n| --- | --- |\n| Tests | `true` |\n"
    (repo / "AGENTS.md").write_text(agents)
    resolver = functools.partial(
        resolve_run_environment_preflight,
        executable_finder=lambda name: str(shim) if name == "python3" else f"/tools/{name}",
    )
    code, lines = _run(
        tmp_path, config=replace(_config(), issue_source="prds"),
        catalog=_catalog(), env=environment, environment_resolver=resolver,
    )
    assert code == 0
    rows = [line for line in lines if "Python startup" in line]
    assert len(rows) == 1
    assert " | warning | " in rows[0]
    assert f"shim {shim}" in rows[0]
    assert f"interpreter {sys.executable}" in rows[0]
    assert len(re.findall(r"\d+\.\d+ ms", rows[0])) == 2
    assert "PATH unchanged" in rows[0]
    assert environment["PATH"] == str(shim.parent)
    assert os.environ.get("PATH") == original_path
    assert (repo / "AGENTS.md").read_text() == agents


def test_doctor_reports_untrusted_copilot_proxy_ca(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = _pinned_scope(tmp_path, COPILOT_HOME=str(tmp_path / "copilot"))
    home = Path(env["COPILOT_HOME"])
    home.mkdir()
    (home / "settings.json").write_text(
        json.dumps({"sandbox": {"auth": {"gh": True}}}), encoding="utf-8",
    )
    calls: list[list[str]] = []

    def status(
        command: list[str], *, env: dict[str, str], timeout: int, **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        assert command == ["copilot", "sandbox", "ca", "status"]
        assert env["COPILOT_HOME"] == str(home)
        assert timeout == 10
        return subprocess.CompletedProcess(command, 3, "", "")

    monkeypatch.setattr(subprocess, "run", status)
    code, output = _run_ca_doctor(tmp_path, config=_config(), catalog=_catalog(), env=env)

    assert code == 1
    assert any(
        "Copilot proxy CA | failed" in row
        and "not trusted" in row
        and "copilot sandbox ca trust" in row
        for row in output
    )
    assert calls == [["copilot", "sandbox", "ca", "status"]]
    assert not any("a Run would not be blocked" in row for row in output)


@pytest.mark.parametrize("status_code", [1, 9])
def test_doctor_does_not_mislabel_unknown_copilot_ca_status_as_untrusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status_code: int,
) -> None:
    env = _pinned_scope(tmp_path, COPILOT_HOME=str(tmp_path / "copilot"))
    home = Path(env["COPILOT_HOME"])
    home.mkdir()
    (home / "settings.json").write_text(
        '{"sandbox": {"auth": {"gh": true}}}', encoding="utf-8",
    )
    monkeypatch.setattr(
        subprocess, "run",
        lambda command, **_kwargs: subprocess.CompletedProcess(
            command, status_code, "private process output", "private process error",
        ),
    )

    code, output = _run_ca_doctor(tmp_path, config=_config(), catalog=_catalog(), env=env)

    assert code == 1
    assert any("could not verify" in row and "Copilot proxy CA" in row for row in output)
    assert not any("copilot sandbox ca trust" in row for row in output)
    assert not any("private process" in row for row in output)


@pytest.mark.parametrize(
    "error",
    [FileNotFoundError("private path"), subprocess.TimeoutExpired("copilot", 10)],
)
def test_doctor_reports_an_unavailable_copilot_ca_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception,
) -> None:
    env = _pinned_scope(tmp_path, COPILOT_HOME=str(tmp_path / "copilot"))
    home = Path(env["COPILOT_HOME"])
    home.mkdir()
    (home / "settings.json").write_text(
        '{"sandbox": {"auth": {"gh": true}}}', encoding="utf-8",
    )

    def unavailable(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr(subprocess, "run", unavailable)
    code, output = _run_ca_doctor(tmp_path, config=_config(), catalog=_catalog(), env=env)

    assert code == 1
    assert any("could not verify" in row and "Copilot proxy CA" in row for row in output)
    assert not any("copilot sandbox ca trust" in row for row in output)
    assert not any("private path" in row for row in output)


@pytest.mark.parametrize(
    "settings_text",
    [
        "{",
        "[]",
        '{"sandbox": null}',
        '{"sandbox": {"auth": null}}',
        '{"sandbox": {"auth": {"gh": "true"}}}',
    ],
)
def test_doctor_reports_unreadable_sandbox_settings_without_probing_ca(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings_text: str,
) -> None:
    env = _pinned_scope(tmp_path, COPILOT_HOME=str(tmp_path / "copilot"))
    home = Path(env["COPILOT_HOME"])
    home.mkdir()
    (home / "settings.json").write_text(settings_text, encoding="utf-8")

    def unexpected_process(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Unreadable sandbox settings must not start a CA probe")

    monkeypatch.setattr(subprocess, "run", unexpected_process)
    code, output = _run_ca_doctor(tmp_path, config=_config(), catalog=_catalog(), env=env)

    assert code == 1
    assert any("Copilot sandbox settings | failed" in row for row in output)
    assert not any("Copilot proxy CA" in row or "copilot sandbox ca trust" in row for row in output)


@pytest.mark.parametrize(
    "policy",
    [
        None, {}, {"sandbox": {}}, {"sandbox": {"auth": {"git": True}}},
        {"sandbox": {"auth": {"gh": False}}},
    ],
)
def test_doctor_skips_ca_probe_without_gh_sandbox_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: dict | None,
) -> None:
    env = _pinned_scope(tmp_path, COPILOT_HOME=str(tmp_path / "copilot"))
    home = Path(env["COPILOT_HOME"])
    home.mkdir()
    if policy is not None:
        (home / "settings.json").write_text(json.dumps(policy), encoding="utf-8")

    def unexpected_process(*_args: object, **_kwargs: object) -> None:
        pytest.fail("auth.gh is off: doctor must not probe or modify CA trust")

    monkeypatch.setattr(subprocess, "run", unexpected_process)
    code, output = _run_ca_doctor(tmp_path, config=_config(), catalog=_catalog(), env=env)

    assert code == 0
    assert not any("Copilot proxy CA" in row or "copilot sandbox ca trust" in row for row in output)


@pytest.mark.parametrize("home_source", ["HOME", "COPILOT_HOME"])
@pytest.mark.parametrize("status_code", [0, 3, 4, 5])
def test_doctor_probes_the_same_home_as_the_operator_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, home_source: str, status_code: int,
) -> None:
    operator_home = tmp_path / "operator"
    home = operator_home / ".copilot"
    env = _pinned_scope(tmp_path, HOME=str(operator_home))
    if home_source == "COPILOT_HOME":
        home = tmp_path / "custom-copilot"
        env["COPILOT_HOME"] = str(home)
        decoy = operator_home / ".copilot"
        decoy.mkdir(parents=True)
        (decoy / "settings.json").write_text(
            '{"sandbox": {"auth": {"gh": false}}}', encoding="utf-8",
        )
    home.mkdir(parents=True)
    settings_path = home / "settings.json"
    saved = '{"sandbox": {"enabled": false, "auth": {"gh": true}}}'
    settings_path.write_text(saved, encoding="utf-8")
    calls: list[list[str]] = []
    monkeypatch.setenv("UV_DEFAULT_INDEX", "https://packagefeedproxy.microsoft.io/pypi/simple/")

    def status(
        command: list[str], *, env: dict[str, str], **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        assert command == ["copilot", "sandbox", "ca", "status"]
        assert env["COPILOT_HOME"] == str(home)
        assert env["UV_DEFAULT_INDEX"] == "https://packagefeedproxy.microsoft.io/pypi/simple/"
        return subprocess.CompletedProcess(command, status_code, "", "")

    monkeypatch.setattr(subprocess, "run", status)
    code, output = _run_ca_doctor(tmp_path, config=_config(), catalog=_catalog(), env=env)

    assert code == (0 if status_code in {0, 4} else 1)
    assert any("Copilot proxy CA" in row for row in output) == (status_code in {3, 5})
    assert any("requires rotation" in row for row in output) == (status_code == 5)
    assert any("copilot sandbox ca trust" in row for row in output) == (status_code == 3)
    assert calls == [["copilot", "sandbox", "ca", "status"]]
    assert settings_path.read_text() == saved


@pytest.mark.parametrize("repair_policy", [False, True])
def test_doctor_apply_leaves_untrusted_ca_to_the_operator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repair_policy: bool,
) -> None:
    from tests.test_skill_install import _profile_pin

    pin = _profile_pin(tmp_path / "upstream")
    monkeypatch.setattr(doctorcmd, "read_expected_catalog_target", lambda *_a, **_kw: pin)
    monkeypatch.setattr(skill_install, "read_expected_catalog_target", lambda *_a, **_kw: pin)
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg"), "COPILOT_HOME": str(tmp_path / "copilot")}
    refresh_installed_catalog(pin, env=env)
    home = Path(env["COPILOT_HOME"])
    home.mkdir()
    settings_path = home / "settings.json"
    settings_path.write_text('{"sandbox": {"auth": {"gh": true}}}', encoding="utf-8")
    saved = settings_path.read_bytes()
    repo = tmp_path / "repo"
    repo.mkdir()
    settings.write_config(
        settings.project_config_path(repo),
        {"enabled_skills": ["code-review", "tdd", *(["ghost"] if repair_policy else [])]},
    )
    real_run = subprocess.run
    calls: list[list[str]] = []

    def status(command: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        if command[0] == "git":
            return real_run(command, **kwargs)
        calls.append(command)
        assert command == ["copilot", "sandbox", "ca", "status"]
        return subprocess.CompletedProcess(command, 3, "", "")

    monkeypatch.setattr(subprocess, "run", status)
    config = _config("tdd", *(["ghost"] if repair_policy else []))
    code, output = _run_ca_doctor(
        tmp_path, config=config, catalog=_catalog(tdd=SkillCatalogWinner("tdd", "packaged")),
        env=env, apply=True,
    )

    assert code == 1
    assert any("copilot sandbox ca trust" in row for row in output)
    assert calls == [["copilot", "sandbox", "ca", "status"]]
    assert settings_path.read_bytes() == saved
    assert settings.load_config_table(settings.project_config_path(repo))["enabled_skills"] == [
        "code-review", "tdd",
    ]
    assert any("Saved repaired" in row for row in output) == repair_policy


def test_doctor_refuses_the_same_missing_routing_access_as_a_run(tmp_path: Path) -> None:
    config = RunConfig(route_policy=RoutePolicy.DYNAMIC)

    code, output = _run(tmp_path, config=config, catalog=_catalog())

    assert code == 1
    assert any("GIT_LOOPY_ARTIFICIAL_ANALYSIS_API_KEY" in line for line in output)
    assert not any("a Run would not be blocked" in line for line in output)
    assert any("Config and environment" in line for line in output)
    assert any("--model/--reasoning-effort" in line for line in output)


@pytest.mark.parametrize("scope", ["project", "global"])
def test_doctor_reports_legacy_routing_authority_without_changing_config(
    tmp_path: Path, scope: str
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = _pinned_scope(tmp_path)
    path = (
        settings.project_config_path(repo)
        if scope == "project" else settings.global_config_path(env)
    )
    settings.write_config_atomic(path, {"model": "gpt-5.6-terra"})
    saved = path.read_bytes()
    tables = settings.load_configs(repo, env)
    config = cli_module.resolve_config(
        cli_module.build_parser().parse_args([]), env,
        project=tables.project, global_=tables.global_,
    ).run

    code, output = _run(tmp_path, config=config, catalog=_catalog(), env=env)

    assert code == 1
    text = "\n".join(output)
    assert "Routing | failed |" in text
    assert "explicit keep-or-migrate decision" in text
    assert "git-loopy update --routing keep" in text
    assert "git-loopy update --routing migrate" in text
    assert "GIT_LOOPY_ROUTE_POLICY" in text
    assert "a Run would not be blocked" not in text
    assert path.read_bytes() == saved
    assert not path.with_suffix(".toml.bak").exists()


def test_doctor_refuses_unavailable_live_routing_evidence_without_assessing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[str] = []

    async def unavailable(method, url, headers):
        reads.append(url)
        raise OSError("transport failed with operator-secret")

    monkeypatch.setattr(dynamic_route, "_stdlib_fetch", unavailable)
    config = RunConfig(
        route_policy=RoutePolicy.DYNAMIC,
        routing_deadline_seconds=30,
        routing_credit_allowance=Decimal("2.5"),
        selector_concurrency=1,
        route_associations={"aa-terra": "gpt-5.6-terra@high"},
    )

    code, output = _run(
        tmp_path,
        config=config,
        catalog=_catalog(),
        env=_pinned_scope(tmp_path, **{ARTIFICIAL_ANALYSIS_API_KEY_ENV: "operator-secret"}),
    )

    assert code == 1
    assert reads == [dynamic_route.ARTIFICIAL_ANALYSIS_MODELS_URL]
    assert any("source_unavailable" in line for line in output)
    assert all("operator-secret" not in line for line in output)
    assert not any("Routing readiness | passed" in line for line in output)


@pytest.mark.parametrize(
    ("case", "refusal"),
    [
        ("ready", None),
        ("retained-static", None),
        ("disabled", "no_runnable_candidate"),
        ("effort", "no_runnable_candidate"),
        ("capacity", "no_runnable_candidate"),
        ("listing", "capabilities_unavailable"),
        ("listing-error", "capabilities_unavailable"),
        ("deadline", "deadline_exhausted"),
    ],
)
def test_doctor_checks_the_live_verified_candidate_intersection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, refusal: str | None
) -> None:
    reads: list[str] = []
    elapsed = 0.0
    monkeypatch.setattr(
        dynamic_route, "time", SimpleNamespace(monotonic=lambda: elapsed)
    )

    async def evidence(method, url, headers):
        reads.append("evidence")
        return {"prompt_options": {}, "data": [{
            "id": "aa-terra",
            "name": "Terra",
            "slug": "terra",
            "evaluations": {"artificial_analysis_intelligence_index": 60},
        }]}

    async def listing():
        nonlocal elapsed
        reads.append("capabilities")
        if case == "listing":
            return None
        if case == "listing-error":
            raise RuntimeError("authenticated harness transport unavailable")
        if case == "deadline":
            elapsed = 31.0
        return [SimpleNamespace(
            id="gpt-5.6-terra",
            policy=SimpleNamespace(state="disabled" if case == "disabled" else "enabled"),
            supported_reasoning_efforts=["low" if case == "effort" else "high"],
            billing=SimpleNamespace(
                token_prices=SimpleNamespace(
                    max_prompt_tokens=None if case == "capacity" else 400_000
                )
            ),
        )]

    monkeypatch.setattr(dynamic_route, "_stdlib_fetch", evidence)
    monkeypatch.setattr(model_listing, "fetch_live_models", listing)
    config = RunConfig(
        route_policy=RoutePolicy.DYNAMIC,
        routing_deadline_seconds=30,
        routing_credit_allowance=Decimal("2.5"),
        selector_concurrency=1,
        route_associations={"aa-terra": "gpt-5.6-terra@high"},
        routing=(
            {"docs": ("gpt-5.6-terra", "high")} if case == "retained-static" else {}
        ),
    )

    code, output = _run(
        tmp_path,
        config=config,
        catalog=_catalog(),
        env=_pinned_scope(tmp_path, **{ARTIFICIAL_ANALYSIS_API_KEY_ENV: "operator-secret"}),
    )

    assert sorted(reads) == ["capabilities", "evidence"]
    assert code == (0 if refusal is None else 1)
    if refusal is None:
        assert any("live evidence and verified candidates" in line for line in output)
        assert any("not a Pickup" in line for line in output)
    else:
        assert any(refusal in line for line in output)
    if case == "listing-error":
        assert any("authenticated harness transport unavailable" in line for line in output)


@pytest.mark.parametrize("supported", [True, False])
def test_doctor_checks_the_environment_work_tier_without_assessing(
    tmp_path, monkeypatch, supported
) -> None:
    from tests.test_routing_migration import _authorized_values, _evidence, _listing

    evidence = _evidence(monkeypatch)
    _listing(monkeypatch)
    fetch = model_listing.fetch_live_models

    async def listing():
        models = await fetch()
        if not supported:
            models[0].billing.token_prices.long_context = None
        return models

    monkeypatch.setattr(model_listing, "fetch_live_models", listing)
    env = _pinned_scope(tmp_path, **{
        ARTIFICIAL_ANALYSIS_API_KEY_ENV: "operator-secret",
        "GIT_LOOPY_CONTEXT_TIER": "long_context",
    })
    config = cli_module.resolve_config(
        cli_module.build_parser().parse_args([]), env,
        project={**_authorized_values(), "route_policy": "dynamic"}, global_={},
    ).run

    code, output = _run(tmp_path, config=config, catalog=_catalog(), env=env)

    assert code == (0 if supported else 1)
    assert evidence == ["evidence"]
    if not supported:
        assert any("no_runnable_candidate" in line for line in output)
        assert any("GIT_LOOPY_CONTEXT_TIER" in line for line in output)


def test_doctor_refuses_exhausted_routing_allowance_before_live_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[str] = []

    async def unavailable(method, url, headers):
        reads.append(url)
        raise OSError("should not buy a read with no assessment allowance")

    monkeypatch.setattr(dynamic_route, "_stdlib_fetch", unavailable)
    config = RunConfig(
        route_policy=RoutePolicy.DYNAMIC,
        routing_deadline_seconds=30,
        routing_credit_allowance=Decimal("0"),
        selector_concurrency=1,
        route_associations={"aa-terra": "gpt-5.6-terra@high"},
    )

    code, output = _run(
        tmp_path,
        config=config,
        catalog=_catalog(),
        env=_pinned_scope(tmp_path, **{ARTIFICIAL_ANALYSIS_API_KEY_ENV: "operator-secret"}),
    )

    assert code == 1
    assert reads == []
    assert any("quota_exhausted" in line for line in output)


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("routing_deadline_seconds", float("inf")),
        ("routing_deadline_seconds", float("nan")),
        ("routing_deadline_seconds", True),
        ("routing_credit_allowance", Decimal("Infinity")),
        ("selector_concurrency", 65),
        ("selector_concurrency", 1.5),
        ("selector_concurrency", True),
    ],
)
def test_doctor_refuses_invalid_routing_limits_before_any_assessment(
    tmp_path: Path, setting: str, value: object
) -> None:
    fields = {
        "route_policy": RoutePolicy.DYNAMIC,
        "routing_deadline_seconds": 30.0,
        "routing_credit_allowance": Decimal("2.5"),
        "selector_concurrency": 1,
        "route_associations": {"aa-terra": "gpt-5.6-terra@high"},
        setting: value,
    }
    code, output = _run(
        tmp_path,
        config=RunConfig(**fields),
        catalog=_catalog(),
        env=_pinned_scope(tmp_path, **{ARTIFICIAL_ANALYSIS_API_KEY_ENV: "operator-secret"}),
    )

    assert code == 1
    assert any(setting in line for line in output)
    assert all("operator-secret" not in line for line in output)


@pytest.mark.parametrize("policy", [RoutePolicy.STATIC, RoutePolicy.DYNAMIC])
@pytest.mark.parametrize("supported", [True, False])
def test_doctor_verifies_static_settings_without_leaderboard_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: RoutePolicy, supported: bool
) -> None:
    reads: list[None] = []

    async def listing():
        reads.append(None)
        return [
            SimpleNamespace(
                id="gpt-5-mini",
                policy=SimpleNamespace(state="enabled"),
                supported_reasoning_efforts=["max"] if supported else ["high"],
            )
        ]

    monkeypatch.setattr(model_listing, "fetch_live_models", listing)
    config = RunConfig(
        route_policy=policy,
        routing_suppressed=policy is RoutePolicy.DYNAMIC,
        model="gpt-5-mini",
        reasoning_effort="max",
    )
    code, output = _run(tmp_path, config=config, catalog=_catalog())

    assert code == (0 if supported else 1)
    assert reads == [None]
    assert all(ARTIFICIAL_ANALYSIS_API_KEY_ENV not in line for line in output)
    if not supported:
        assert any("does not accept reasoning effort 'max'" in line for line in output)
        assert not any("a Run would not be blocked" in line for line in output)


@pytest.mark.parametrize("supported", [False, True])
def test_missing_dynamic_access_does_not_skip_doctors_static_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, supported: bool
) -> None:
    reads: list[str] = []

    async def listing():
        reads.append("capabilities")
        return [SimpleNamespace(
            id="gpt-5.6-terra",
            policy=SimpleNamespace(state="enabled"),
            supported_reasoning_efforts=["high"] if supported else ["low"],
        )]

    async def forbidden_evidence(*_args):
        pytest.fail("missing access must not start a leaderboard request")

    monkeypatch.setattr(model_listing, "fetch_live_models", listing)
    monkeypatch.setattr(dynamic_route, "_stdlib_fetch", forbidden_evidence)
    config = RunConfig(
        route_policy=RoutePolicy.DYNAMIC,
        routing={"implementation": ("gpt-5.6-terra", "high")},
        routing_deadline_seconds=30,
        routing_credit_allowance=Decimal("2.5"),
        selector_concurrency=1,
        route_associations={"aa-terra": "gpt-5.6-terra@high"},
    )

    code, output = _run(tmp_path, config=config, catalog=_catalog())

    assert code == 1
    assert reads == ["capabilities"]
    text = "\n".join(output)
    assert "Routing readiness | passed" not in text
    if supported:
        assert ARTIFICIAL_ANALYSIS_API_KEY_ENV in text
        assert "eligible Static work may still proceed" in text
        assert "new Dynamic assessments are unavailable" in text
    else:
        assert "selected Static route was refused" in text
        assert "does not accept reasoning effort 'high'" in text
        assert "routing still blocks this Run" in text


def test_a_skill_repair_does_not_clear_or_rewrite_a_routing_refusal(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    path = settings.project_config_path(repo)
    settings.write_config_atomic(
        path, {"route_policy": "dynamic", "enabled_skills": ["ghost"]}
    )

    code, output = _run(
        tmp_path,
        config=replace(_config("ghost"), route_policy=RoutePolicy.DYNAMIC),
        catalog=_catalog(),
        apply=True,
    )

    assert code == 1
    assert any(ARTIFICIAL_ANALYSIS_API_KEY_ENV in line for line in output)
    assert any("Saved repaired project Skill policy" in line for line in output)
    assert settings.load_config_table(path) == {
        "route_policy": "dynamic", "enabled_skills": ["code-review"],
    }


class _FakeTracker:
    def __init__(self, *, authenticated: bool) -> None:
        self._authenticated = authenticated

    def auth_status(self) -> bool:
        return self._authenticated

    def repo_view(self) -> Repo:
        return Repo(owner="octo", name="repo", default_branch="main")


def _complete_label_tracker(repo_root: Path) -> object:
    vocabulary = labels.read_tracker_vocabulary(repo_root)

    class _Tracker:
        def label_catalog(self) -> list[labels.TrackerLabel]:
            return [
                labels.TrackerLabel(spec.name, spec.color, spec.description)
                for spec in vocabulary
            ]

    return _Tracker()


def _host(
    repo_root: Path,
    *,
    missing_tool: str,
    authenticated: bool,
) -> Callable[..., RunEnvironmentPreflight]:
    """Answer `doctor` from the shared Run seam, with only the host faked out."""
    return functools.partial(
        resolve_run_environment_preflight,
        executable_finder=lambda name: (
            None if name == missing_tool else f"/tools/{name}"
        ),
        github_client=_FakeTracker(authenticated=authenticated),
        label_client=_complete_label_tracker(repo_root),
    )


def test_doctor_reports_a_missing_tool_and_an_unauthorised_tracker_in_one_pass(
    tmp_path: Path,
) -> None:
    """Every precondition is reported, and `doctor` reads them from the Run's seam.

    Driven through the real :func:`resolve_run_environment_preflight` rather
    than a stand-in, so a row `doctor` clears is provably a row the Run's own
    preflight cleared (ADR-0055).
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text(
        "## Feedback loops\n\n| Loop | Command |\n| --- | --- |\n"
        "| Tests | `uv run pytest` |\n",
        encoding="utf-8",
    )

    code, output = _run(
        tmp_path,
        config=_config("required"),
        catalog=_catalog(required=SkillCatalogWinner("required", "packaged")),
        required=("required",),
        environment_resolver=_host(repo, missing_tool="copilot", authenticated=False),
    )

    assert code == 1
    assert output == [
        "git | passed | git resolved at /tools/git",
        "copilot | failed | copilot is not on PATH. "
        "Install the GitHub Copilot CLI and re-run git-loopy.",
        "gh | passed | gh resolved at /tools/gh",
        "github | failed | gh is not authenticated. "
        "Run `gh auth login` and re-run git-loopy.",
        "label_vocabulary | passed | the tracker carries all "
        f"{len(labels.read_run_required_vocabulary(repo))} Labels a Run reads",
        "feedback_loops | passed | AGENTS.md declares 1 runnable feedback loop(s)",
        *_matching_rows(tmp_path),
        "Skill policy is healthy; environment checks still fail.",
    ]


def test_doctor_clears_a_fully_configured_host(tmp_path: Path) -> None:
    """A host with every precondition satisfied is told so, and exits 0."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text(
        "## Feedback loops\n\n| Loop | Command |\n| --- | --- |\n"
        "| Tests | `uv run pytest` |\n",
        encoding="utf-8",
    )

    code, output = _run(
        tmp_path,
        config=_config("required"),
        catalog=_catalog(required=SkillCatalogWinner("required", "packaged")),
        required=("required",),
        environment_resolver=_host(repo, missing_tool="", authenticated=True),
    )

    assert code == 0
    assert not any("| failed |" in line for line in output)
    assert output[-1] == "Skill policy is healthy; a Run would not be blocked."


def test_doctor_apply_leaves_environment_rows_reported_and_unrepaired(
    tmp_path: Path,
) -> None:
    """`--apply` owns the saved Skill policy and nothing else on the host.

    The Skill repair it does own still lands, while the environment row is only
    ever reported — `--apply` never installs a tool or touches the tracker — and
    still decides the verdict, so a repaired policy cannot green a broken host.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text(
        "## Feedback loops\n\n| Loop | Command |\n| --- | --- |\n"
        "| Tests | `uv run pytest` |\n",
        encoding="utf-8",
    )
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": ["ghost"]})
    output: list[str] = []

    code = run_doctor(
        config=_config("ghost"),
        repo_root=repo,
        env=_pinned_scope(tmp_path),
        client_factory=_CatalogClient,
        discoverer=_discoverer(_catalog()),
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
        apply=True,
        environment_preflight_resolver=_host(
            repo, missing_tool="git", authenticated=True
        ),
    )

    assert code == 1
    assert settings.load_config_table(config_path) == {"enabled_skills": ["code-review"]}
    assert (
        "git | failed | git is not on PATH. Install Git and re-run git-loopy."
        in output
    )
    repaired = [
        line
        for line in output
        if line.startswith(("Skill policy repair", "Add:", "Remove:", "Saved repaired"))
    ]
    assert repaired == [
        "Skill policy repair for the project policy:",
        "Remove: ghost",
        f"Saved repaired project Skill policy to {config_path}",
    ]


def test_doctor_apply_repairs_only_missing_and_required_names(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"model": "gpt-5.4", "enabled_skills": ["ghost"]})
    output: list[str] = []

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return _catalog(required=SkillCatalogWinner("required", "packaged"))

    code = run_doctor(
        config=_config("ghost"),
        repo_root=repo,
        env=_pinned_scope(tmp_path, required=("required",)),
        client_factory=_CatalogClient,
        discoverer=discoverer,
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
        apply=True,
    )

    assert code == 0
    assert not any("Python startup" in line for line in output)
    assert output == [
        *_matching_rows(tmp_path),
        "ghost | enabled Skill has no catalog winner | project policy | "
        f"Config: {config_path}",
        "required | Required Skill is disabled | project policy | "
        f"Config: {config_path}",
        "Skill policy repair for the project policy:",
        "Add: required",
        "Remove: ghost",
        f"Saved repaired project Skill policy to {config_path}",
    ]
    assert settings.load_config_table(config_path) == {
        "model": "gpt-5.4",
        "enabled_skills": ["code-review", "required"],
    }

    async def resolves_after_repair() -> tuple[object, ...]:
        with TemporaryDirectory() as workspace:
            resolution = await resolve_run_skill_policy_preflight(
                _CatalogClient(),
                config=_config("required"),
                git=FakeGitClient(repo),
                prompt_text="# Run instructions\n",
                repo_root=repo,
                installed_skills_dir=skill_install.installed_catalog_dir(
                    {"XDG_CONFIG_HOME": str(tmp_path / "xdg")},
                ),
                env={"XDG_CONFIG_HOME": str(tmp_path / "xdg")},
                workspace=Path(workspace),
                discoverer=discoverer,
            )
        return resolution.blockers

    assert asyncio.run(resolves_after_repair()) == ()


def test_doctor_apply_prints_the_delta_before_it_writes(tmp_path: Path) -> None:
    """The operator reads the whole change before any of it reaches the Config.

    Asserted from inside the write rather than from the finished transcript,
    because a transcript ordered after the fact cannot tell a delta printed
    first from one printed once the Config had already moved under the
    operator.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": ["ghost"]})
    output: list[str] = []
    printed_at_write: list[tuple[str, ...]] = []

    def writer(path: Path, values: dict[str, object]) -> None:
        printed_at_write.append(tuple(output))
        settings.write_config_atomic(path, values)

    code = run_doctor(
        config=_config("ghost"),
        repo_root=repo,
        env=_pinned_scope(tmp_path, required=("required",)),
        client_factory=_CatalogClient,
        discoverer=_discoverer(
            _catalog(required=SkillCatalogWinner("required", "packaged"))
        ),
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
        apply=True,
        writer=writer,
    )

    assert code == 0
    assert printed_at_write == [
        (
            *_matching_rows(tmp_path),
            "ghost | enabled Skill has no catalog winner | project policy | "
            f"Config: {config_path}",
            "required | Required Skill is disabled | project policy | "
            f"Config: {config_path}",
            "Skill policy repair for the project policy:",
            "Add: required",
            "Remove: ghost",
        )
    ]


def test_doctor_apply_repairs_the_global_policy_that_carries_blockers(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = _pinned_scope(tmp_path)
    config_path = settings.global_config_path(env)
    settings.write_config(config_path, {"enabled_skills": ["ghost"]})

    code, output = _run(
        tmp_path,
        config=RunConfig(
            skill_policy=SkillPolicyInputs(
                global_=SkillPolicyInput(present=True, names=("code-review", "ghost"))
            )
        ),
        catalog=_catalog(required=SkillCatalogWinner("required", "packaged")),
        required=("required",),
        env=env,
        apply=True,
    )

    assert code == 0
    assert output[-4:] == [
        "Skill policy repair for the global policy:",
        "Add: required",
        "Remove: ghost",
        f"Saved repaired global Skill policy to {config_path}",
    ]
    assert settings.load_config_table(config_path)["enabled_skills"] == ["code-review", "required"]


def test_doctor_apply_does_not_create_a_policy_for_the_minimal_fallback(
    tmp_path: Path,
) -> None:
    code, output = _run(
        tmp_path,
        config=RunConfig(),
        catalog=_catalog(),
        required=("needed",),
        apply=True,
    )

    assert code == 0
    assert output == [
        *_matching_rows(tmp_path),
        "Skill policy is healthy; no changes to apply.",
    ]
    assert not (tmp_path / "repo" / "git-loopy" / "config.toml").exists()


def test_doctor_apply_reports_non_policy_remedies_without_writing(
    tmp_path: Path,
) -> None:
    project_skill = tmp_path / "repo" / ".copilot" / "skills" / "local"
    code, output = _run(
        tmp_path,
        config=_config("local"),
        catalog=_catalog(
            local=SkillCatalogWinner(
                "local", "project", project_path=project_skill
            )
        ),
        apply=True,
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "local | enabled project Skill is not git-tracked | project policy | "
        "Fix: git add and commit the Skill, or run `git-loopy skills edit` "
        "to disable it.",
        "No repair was applied; resolve the reported blockers first.",
    ]
    assert not (tmp_path / "repo" / "git-loopy" / "config.toml").exists()


def test_doctor_apply_does_not_write_a_policy_replaced_by_environment(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": ["kept"]})
    output: list[str] = []

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return _catalog(kept=SkillCatalogWinner("kept", "packaged"))

    code = run_doctor(
        config=RunConfig(
            skill_policy=SkillPolicyInputs(
                project=SkillPolicyInput(present=True, names=("kept",)),
                environment=SkillPolicyInput(present=True, names=("code-review", "ghost")),
            )
        ),
        repo_root=repo,
        env=_pinned_scope(tmp_path, GIT_LOOPY_ENABLED_SKILLS="code-review,ghost"),
        client_factory=_CatalogClient,
        discoverer=discoverer,
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
        apply=True,
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "ghost | enabled Skill has no catalog winner | environment replacement | "
        "Environment: GIT_LOOPY_ENABLED_SKILLS",
        "No saved Skill policy to repair.",
    ]
    assert settings.load_config_table(config_path)["enabled_skills"] == ["kept"]


def test_doctor_apply_refuses_a_repair_the_saved_policy_cannot_clear(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": ["kept"]})
    output: list[str] = []

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return _catalog(kept=SkillCatalogWinner("kept", "packaged"))

    code = run_doctor(
        config=RunConfig(
            skill_policy=SkillPolicyInputs(
                project=SkillPolicyInput(present=True, names=("code-review", "kept")),
                enable_skills=frozenset({"ghost"}),
            )
        ),
        repo_root=repo,
        env=_pinned_scope(tmp_path),
        client_factory=_CatalogClient,
        discoverer=discoverer,
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
        apply=True,
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "ghost | enabled Skill has no catalog winner | project policy | "
        f"Config: {config_path}",
        "No repair was applied; resolve the reported blockers first.",
    ]
    assert settings.load_config_table(config_path)["enabled_skills"] == ["kept"]


def test_doctor_apply_refuses_a_nameless_blocker_over_an_empty_saved_policy(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": []})
    output: list[str] = []

    async def unavailable(_client: object, **_kwargs: object) -> SkillCatalog:
        raise RuntimeError("Copilot is unavailable")

    code = run_doctor(
        config=RunConfig(
            skill_policy=SkillPolicyInputs(
                project=SkillPolicyInput(present=True, names=())
            )
        ),
        repo_root=repo,
        env=_pinned_scope(tmp_path),
        client_factory=_CatalogClient,
        discoverer=unavailable,
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
        apply=True,
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "Skill policy | Skill inventory is unavailable | project policy | "
        "Fix: restore Copilot CLI access, then re-run `git-loopy doctor`.",
        "No repair was applied; resolve the reported blockers first.",
    ]


def test_doctor_apply_retains_required_profiles_when_other_names_are_ghosts(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"model": "gpt-5.4", "enabled_skills": ["ghost"]})
    output: list[str] = []

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return _catalog(other=SkillCatalogWinner("other", "packaged"))

    code = run_doctor(
        config=_config("ghost"),
        repo_root=repo,
        env=_pinned_scope(tmp_path),
        client_factory=_CatalogClient,
        discoverer=discoverer,
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
        apply=True,
    )

    assert code == 0
    assert output[-3:] == [
        "Skill policy repair for the project policy:",
        "Remove: ghost",
        f"Saved repaired project Skill policy to {config_path}",
    ]
    assert settings.load_config_table(config_path) == {
        "model": "gpt-5.4",
        "enabled_skills": ["code-review"],
    }


def _config_from_disk(repo: Path, env: dict[str, str]) -> RunConfig:
    """Resolve the Run Config exactly as ``git-loopy doctor`` resolves it."""
    tables = settings.load_configs(repo, env)
    return cli_module.resolve_config(
        cli_module.build_parser().parse_args([]),
        env,
        project=tables.project,
        global_=tables.global_,
        measured=tables.measured,
        measured_provisional=tables.measured_provisional,
    ).run


def test_doctor_is_clean_and_idempotent_after_an_applied_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_routing_migration import _listing

    _listing(monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    env = _pinned_scope(tmp_path, required=("required",))
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {
        "enabled_skills": ["ghost"], "route_policy": "static",
        "model": "gpt-5.6-terra", "reasoning_effort": "high",
    })
    written: list[Path] = []

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return _catalog(required=SkillCatalogWinner("required", "packaged"))

    def doctor(*, apply: bool, output: list[str]) -> int:
        def writer(path: Path, values: dict[str, object]) -> None:
            written.append(path)
            settings.write_config_atomic(path, values)

        return run_doctor(
            config=_config_from_disk(repo, env),
            repo_root=repo,
            env=env,
            client_factory=_CatalogClient,
            discoverer=discoverer,
            git=FakeGitClient(repo),
            prompt_text="# Run instructions\n",
            output_fn=output.append,
            apply=apply,
            writer=writer,
        )

    repaired: list[str] = []
    assert doctor(apply=True, output=repaired) == 0
    assert written == [config_path]

    report: list[str] = []
    assert doctor(apply=False, output=report) == 0
    routing_row = (
        "Routing readiness | passed | configured Static routes verified; "
        "Pickup checks them again."
    )
    assert report == [
        routing_row,
        *_matching_rows(tmp_path),
        "Skill policy is healthy.",
    ]

    again: list[str] = []
    assert doctor(apply=True, output=again) == 0
    assert again == [
        routing_row,
        *_matching_rows(tmp_path),
        "Skill policy is healthy; no changes to apply.",
    ]
    assert written == [config_path]
    assert settings.load_config_table(config_path)["enabled_skills"] == ["code-review", "required"]


def test_doctor_apply_is_a_noop_after_a_clean_repair(tmp_path: Path) -> None:
    code, output = _run(
        tmp_path,
        config=_config("required"),
        catalog=_catalog(required=SkillCatalogWinner("required", "packaged")),
        required=("required",),
        apply=True,
    )

    assert code == 0
    assert output == [
        *_matching_rows(tmp_path),
        "Skill policy is healthy; no changes to apply.",
    ]


def test_doctor_reports_an_enabled_skill_without_a_catalog_winner(
    tmp_path: Path,
) -> None:
    code, output = _run(
        tmp_path,
        config=_config("removed-skill"),
        catalog=_catalog(),
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "removed-skill | enabled Skill has no catalog winner | project policy | "
        f"Config: {tmp_path / 'repo' / 'git-loopy' / 'config.toml'}"
    ]


def test_doctor_attributes_a_missing_skill_to_a_drifted_installed_catalog(
    tmp_path: Path,
) -> None:
    """A valid policy name is refreshed, never pruned, when its catalog is stale."""
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    installed = skill_install.installed_catalog_dir(env)
    (installed / "other").mkdir(parents=True)
    (installed / "other" / "SKILL.md").write_text(
        "---\nname: other\ndescription: A Skill.\n---\n", encoding="utf-8"
    )
    skill_install.install_record_path(env).write_text(
        json.dumps(
            {
                "repository": "example/stale-skills",
                "revision": "b" * 40,
                "sha256": skill_install.catalog_digest(installed),
            }
        ),
        encoding="utf-8",
    )
    pin = read_skill_source_pin()

    code, output = _run(
        tmp_path,
        config=_config("removed-skill"),
        catalog=_catalog(),
        env=env,
    )

    assert code == 1
    assert output[0] == (
        "Skill catalog | stale | stale_snapshot: "
        f"installed revision {'b' * 40} does not match pinned {pin.revision}; "
        "refresh with `git-loopy doctor --apply`."
    )
    assert "Agent profiles" in output[2] and "not matching" in output[2]
    assert "doctor --apply" in output[2]
    assert not any("Remove:" in row for row in output)


@pytest.mark.parametrize(
    ("installed_revision", "state"),
    [
        (None, "absent"),
        ("pin", "matching"),
    ],
)
def test_doctor_reports_the_installed_catalog_state(
    tmp_path: Path, installed_revision: str | None, state: str
) -> None:
    """The catalog report identifies whether this machine proves the pin."""
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    pin = read_skill_source_pin()
    if installed_revision is not None:
        installed = skill_install.installed_catalog_dir(env)
        (installed / "known").mkdir(parents=True)
        (installed / "known" / "SKILL.md").write_text(
            "---\nname: known\ndescription: A Skill.\n---\n", encoding="utf-8"
        )
        skill_install.install_record_path(env).write_text(
            json.dumps(
                {
                    "repository": pin.repository,
                    "revision": pin.revision,
                    "sha256": skill_install.catalog_digest(installed),
                }
            ),
            encoding="utf-8",
        )
        seed_profile_install(env, ())

    code, output = _run(
        tmp_path,
        config=_config("known"),
        catalog=_catalog(known=SkillCatalogWinner("known", "packaged")),
        env=env,
    )

    assert code == (1 if state == "absent" else 0)
    assert output[0].startswith(f"Skill catalog | {state} |")
    assert pin.revision in output[0]


def test_doctor_reports_when_the_pinned_catalog_contents_have_drifted(
    tmp_path: Path,
) -> None:
    """An edited catalog names its changed contents, not a false revision mismatch."""
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    pin = read_skill_source_pin()
    installed = skill_install.installed_catalog_dir(env)
    (installed / "known").mkdir(parents=True)
    skill = installed / "known" / "SKILL.md"
    skill.write_text(
        "---\nname: known\ndescription: Original Skill.\n---\n", encoding="utf-8"
    )
    skill_install.install_record_path(env).write_text(
        json.dumps(
            {
                "repository": pin.repository,
                "revision": pin.revision,
                "sha256": skill_install.catalog_digest(installed),
            }
        ),
        encoding="utf-8",
    )
    skill.write_text(
        "---\nname: known\ndescription: Edited Skill.\n---\n", encoding="utf-8"
    )

    code, output = _run(
        tmp_path,
        config=_config("known"),
        catalog=_catalog(known=SkillCatalogWinner("known", "packaged")),
        env=env,
    )

    assert code == 1
    assert output[0] == (
        "Skill catalog | drifted | "
        f"installed contents no longer match the record for pinned revision "
        f"{pin.revision}; refresh with `git-loopy doctor --apply`."
    )


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=True
    )
    return completed.stdout.strip()


def _write_upstream_skill(root: Path, name: str) -> None:
    (root / "skills" / name).mkdir(parents=True, exist_ok=True)
    (root / "skills" / name / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: A Skill.\n---\n",
        encoding="utf-8",
    )


def _doctor_pin(upstream: Path, revision: str) -> SkillSourcePin:
    license_text = "MIT License\n"
    return SkillSourcePin(
        schema_version=1,
        repository="example/doctor-skills",
        url=f"file://{upstream}",
        revision=revision,
        skills_directory="skills",
        license=LicensePin(
            spdx_id="MIT",
            path="LICENSE",
            sha256=hashlib.sha256(license_text.encode("utf-8")).hexdigest(),
            required_text=("MIT License",),
        ),
        provenance_paths=("README.md",),
    )


@pytest.mark.parametrize("drifted_root", ["skills", "profiles"])
def test_doctor_reports_each_root_and_repairs_profile_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drifted_root: str
) -> None:
    from tests.test_skill_install import _profile_pin

    pin = _profile_pin(tmp_path / "profile-upstream")
    monkeypatch.setattr(doctorcmd, "read_expected_catalog_target", lambda *_a, **_kw: pin)
    monkeypatch.setattr(skill_install, "read_expected_catalog_target", lambda *_a, **_kw: pin)
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    refresh_installed_catalog(pin, env=env)
    scope = settings.global_dir(env)
    target = scope / drifted_root / ("review.md" if drifted_root == "profiles" else "tdd/SKILL.md")
    target.write_text("a local edit\n")

    code, output = _run(tmp_path, config=_config(), catalog=_catalog(), env=env)

    assert code == 1
    skills_state = "drifted" if drifted_root == "skills" else "matching"
    profiles_state = "drifted" if drifted_root == "profiles" else "matching"
    assert output[0].startswith(f"Skill catalog | {skills_state} |")
    assert output[1].startswith(f"Agent profiles | {profiles_state} |")
    assert str(scope / "profiles") in output[1]

    code, output = _run(
        tmp_path, config=_config("tdd"),
        catalog=_catalog(tdd=SkillCatalogWinner("tdd", "packaged")), env=env, apply=True,
    )

    assert code == 0
    assert any(row.startswith("Agent profiles | matching |") for row in output)
    assert any(row.startswith("Skill catalog | matching |") for row in output)
    assert skill_install.inspect_installed_catalog(pin, env).state == "matching"


def test_doctor_apply_refreshes_before_pruning_a_name_restored_by_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale catalog cannot turn a pinned Skill back into a policy deletion."""
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    _git(upstream, "init", "--quiet", "-b", "main")
    _git(upstream, "config", "user.name", "Doctor Test")
    _git(upstream, "config", "user.email", "doctor-test@example.invalid")
    (upstream / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    (upstream / "README.md").write_text("# Skills\n", encoding="utf-8")
    _write_upstream_skill(upstream, "other")
    _git(upstream, "add", "-A")
    _git(upstream, "commit", "--quiet", "-m", "publish old catalog")
    old_pin = _doctor_pin(upstream, _git(upstream, "rev-parse", "HEAD"))
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    refresh_installed_catalog(old_pin, env=env)

    _write_upstream_skill(upstream, "restored")
    seeded = seed_profile_install({"XDG_CONFIG_HOME": str(tmp_path / "seed")}, ())
    shutil.copytree(seeded.root, upstream / "skills", dirs_exist_ok=True)
    assert seeded.profile_root is not None
    shutil.copytree(seeded.profile_root, upstream / "profiles")
    _git(upstream, "add", "-A")
    _git(upstream, "commit", "--quiet", "-m", "restore Skill")
    pin = replace(
        _doctor_pin(upstream, _git(upstream, "rev-parse", "HEAD")),
        schema_version=2, profiles_directory="profiles",
    )
    monkeypatch.setattr(doctorcmd, "read_expected_catalog_target", lambda *_a, **_kw: pin)
    monkeypatch.setattr(skill_install, "read_expected_catalog_target", lambda *_a, **_kw: pin)
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": ["restored"]})

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        installed = skill_install.installed_catalog_dir(env)
        if (installed / "restored" / "SKILL.md").exists():
            return _catalog(restored=SkillCatalogWinner("restored", "packaged"))
        return _catalog()

    code, output = _run(
        tmp_path,
        config=_config("restored"),
        catalog=_catalog(),
        env=env,
        apply=True,
        discoverer=discoverer,
    )

    assert code == 0
    assert settings.load_config_table(config_path)["enabled_skills"] == ["restored"]
    assert "Remove: restored" not in output


def test_doctor_apply_does_not_judge_or_repair_a_policy_when_refresh_is_unverified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed refresh must not convert stale catalog absence into a deletion."""
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    _git(upstream, "init", "--quiet", "-b", "main")
    _git(upstream, "config", "user.name", "Doctor Test")
    _git(upstream, "config", "user.email", "doctor-test@example.invalid")
    (upstream / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    (upstream / "README.md").write_text("# Skills\n", encoding="utf-8")
    _write_upstream_skill(upstream, "other")
    _git(upstream, "add", "-A")
    _git(upstream, "commit", "--quiet", "-m", "publish old catalog")
    old_pin = _doctor_pin(upstream, _git(upstream, "rev-parse", "HEAD"))
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    refresh_installed_catalog(old_pin, env=env)
    unreachable = _doctor_pin(tmp_path / "unreachable", "f" * 40)
    monkeypatch.setattr(doctorcmd, "read_expected_catalog_target", lambda *_a, **_kw: unreachable)
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": ["ghost"]})

    code, output = _run(
        tmp_path,
        config=_config("ghost"),
        catalog=_catalog(),
        env=env,
        apply=True,
    )

    assert code == 1
    assert output[0].startswith("Skill catalog | stale |")
    assert output[2].startswith("Skill catalog | could not verify | Warning:")
    assert len(output) == 3
    assert settings.load_config_table(config_path)["enabled_skills"] == ["ghost"]


def test_doctor_apply_reports_unverified_when_nothing_is_installed_to_fall_back_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreachable upstream is never evidence that a policy name is a ghost.

    The machine with nothing installed is the state where every enabled name
    looks missing, so it is the one where a failed refresh most tempts doctor
    into a deletion. The refresh raises here rather than warning, and that
    failure has to land on the same unverified row as the warning does.
    """
    unreachable = _doctor_pin(tmp_path / "unreachable", "f" * 40)
    monkeypatch.setattr(doctorcmd, "read_expected_catalog_target", lambda *_a, **_kw: unreachable)
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": ["ghost"]})

    code, output = _run(
        tmp_path,
        config=_config("ghost"),
        catalog=_catalog(),
        env=env,
        apply=True,
    )

    assert code == 1
    assert output[0].startswith("Skill catalog | absent |")
    assert output[2].startswith("Skill catalog | could not verify | Warning:")
    assert len(output) == 3
    assert settings.load_config_table(config_path)["enabled_skills"] == ["ghost"]


def test_doctor_apply_never_writes_a_policy_judged_against_a_stale_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal to prune belongs to the verdict, not to the refresh's word.

    A refresh that reports success but leaves the install non-matching would
    otherwise walk straight past the "do not prune this policy name" row it had
    just printed and delete the name anyway. The verdict doctor judged the name
    against is what gates the write, so the report and the write can never
    disagree.
    """
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": ["stale-name"]})
    monkeypatch.setattr(
        doctorcmd,
        "refresh_installed_catalog",
        lambda _pin, **_kwargs: skill_install.RefreshOutcome(
            catalog=skill_install.InstalledCatalog(
                root=skill_install.installed_catalog_dir(env),
                repository="example/pinned-skills",
                revision=read_skill_source_pin().revision,
                skills=(),
                sha256="",
            ),
            action=skill_install.ACTION_INSTALLED,
        ),
    )

    code, output = _run(
        tmp_path,
        config=_config("stale-name"),
        catalog=_catalog(),
        env=env,
        apply=True,
    )

    assert code == 1
    assert settings.load_config_table(config_path)["enabled_skills"] == ["stale-name"]
    assert not any(line.startswith(("Add:", "Remove:", "Saved repaired")) for line in output)


def test_doctor_names_the_environment_replacement_that_carries_the_blocker(
    tmp_path: Path,
) -> None:
    code, output = _run(
        tmp_path,
        config=RunConfig(
            skill_policy=SkillPolicyInputs(
                global_=SkillPolicyInput(present=True, names=("kept",)),
                environment=SkillPolicyInput(present=True, names=("code-review", "ghost")),
            )
        ),
        catalog=_catalog(kept=SkillCatalogWinner("kept", "packaged")),
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "ghost | enabled Skill has no catalog winner | environment replacement | "
        "Environment: GIT_LOOPY_ENABLED_SKILLS"
    ]


def test_doctor_reports_a_required_skill_disabled_by_the_policy(
    tmp_path: Path,
) -> None:
    code, output = _run(
        tmp_path,
        config=_config("optional"),
        catalog=_catalog(
            optional=SkillCatalogWinner("optional", "packaged"),
            required=SkillCatalogWinner("required", "packaged"),
        ),
        required=("required",),
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "required | Required Skill is disabled | project policy | "
        f"Config: {tmp_path / 'repo' / 'git-loopy' / 'config.toml'}"
    ]


def test_doctor_reports_an_enabled_untracked_project_skill(
    tmp_path: Path,
) -> None:
    project_skill = tmp_path / "repo" / ".copilot" / "skills" / "local"
    code, output = _run(
        tmp_path,
        config=_config("local"),
        catalog=_catalog(
            local=SkillCatalogWinner(
                "local",
                "project",
                project_path=project_skill,
            )
        ),
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "local | enabled project Skill is not git-tracked | project policy | "
        "Fix: git add and commit the Skill, or run `git-loopy skills edit` "
        "to disable it."
    ]


def test_doctor_reports_an_unavailable_inventory_separately_from_missing_skills(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    output: list[str] = []

    async def unavailable(_client: object, **_kwargs: object) -> SkillCatalog:
        raise RuntimeError("Copilot is unavailable")

    code = run_doctor(
        config=_config("configured"),
        repo_root=repo,
        env=_pinned_scope(tmp_path),
        client_factory=_CatalogClient,
        discoverer=unavailable,
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "code-review | Skill inventory is unavailable | project policy | "
        "Fix: restore Copilot CLI access, then re-run `git-loopy doctor`.",
        "configured | Skill inventory is unavailable | project policy | "
        "Fix: restore Copilot CLI access, then re-run `git-loopy doctor`."
    ]


def test_doctor_reports_a_client_startup_failure_as_unavailable_inventory(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    output: list[str] = []

    assert (
        run_doctor(
            config=_config("configured"),
            repo_root=repo,
            env=_pinned_scope(tmp_path),
            client_factory=_UnavailableCatalogClient,
            git=FakeGitClient(repo),
            prompt_text="# Run instructions\n",
            output_fn=output.append,
        )
        == 1
    )
    assert output == [
        *_matching_rows(tmp_path),
        "code-review | Skill inventory is unavailable | project policy | "
        "Fix: restore Copilot CLI access, then re-run `git-loopy doctor`.",
        "configured | Skill inventory is unavailable | project policy | "
        "Fix: restore Copilot CLI access, then re-run `git-loopy doctor`."
    ]


def test_doctor_reports_every_live_blocker_class_in_one_report(
    tmp_path: Path,
) -> None:
    project_skill = tmp_path / "repo" / ".copilot" / "skills" / "local"
    code, output = _run(
        tmp_path,
        config=_config("ghost", "local"),
        catalog=_catalog(
            local=SkillCatalogWinner("local", "project", project_path=project_skill),
            needed=SkillCatalogWinner("needed", "packaged"),
        ),
        required=("needed",),
    )
    config_path = tmp_path / "repo" / "git-loopy" / "config.toml"

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        f"ghost | enabled Skill has no catalog winner | project policy | "
        f"Config: {config_path}",
        f"needed | Required Skill is disabled | project policy | "
        f"Config: {config_path}",
        "local | enabled project Skill is not git-tracked | project policy | "
        "Fix: git add and commit the Skill, or run `git-loopy skills edit` "
        "to disable it.",
    ]


def test_doctor_names_the_global_config_that_carries_a_global_policy(
    tmp_path: Path,
) -> None:
    code, output = _run(
        tmp_path,
        config=RunConfig(
            skill_policy=SkillPolicyInputs(
                global_=SkillPolicyInput(present=True, names=("code-review", "ghost"))
            )
        ),
        catalog=_catalog(),
        env=_pinned_scope(tmp_path),
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "ghost | enabled Skill has no catalog winner | global policy | "
        f"Config: {tmp_path / 'xdg' / 'git-loopy' / 'config.toml'}"
    ]


def test_doctor_minimal_fallback_uses_the_installed_profile_union(
    tmp_path: Path,
) -> None:
    code, output = _run(
        tmp_path,
        config=RunConfig(),
        catalog=_catalog(),
        required=("needed",),
    )

    assert code == 0
    assert output == [
        *_matching_rows(tmp_path),
        "Skill policy is healthy; a Run would not be blocked.",
    ]


def test_doctor_names_the_deny_guard_that_subtracted_a_required_skill(
    tmp_path: Path,
) -> None:
    code, output = _run(
        tmp_path,
        config=RunConfig(
            skill_policy=SkillPolicyInputs(
                project=SkillPolicyInput(present=True, names=("code-review", "needed"))
            ),
            deny_skills=frozenset({"needed"}),
        ),
        catalog=_catalog(needed=SkillCatalogWinner("needed", "packaged")),
        required=("needed",),
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "needed | Required Skill is disabled | legacy deny guard | "
        "Deny guard: deny_skills or GIT_LOOPY_DENY_SKILLS"
    ]


def test_doctor_names_the_disable_overlay_that_subtracted_a_required_skill(
    tmp_path: Path,
) -> None:
    code, output = _run(
        tmp_path,
        config=RunConfig(
            skill_policy=SkillPolicyInputs(
                project=SkillPolicyInput(present=True, names=("code-review", "needed")),
                disable_skills=frozenset({"needed"}),
            )
        ),
        catalog=_catalog(needed=SkillCatalogWinner("needed", "packaged")),
        required=("needed",),
    )

    assert code == 1
    assert output == [
        *_matching_rows(tmp_path),
        "needed | Required Skill is disabled | disable overlay | "
        "Overlay: --disable-skill"
    ]


def test_doctor_does_not_report_a_broken_git_as_an_unavailable_inventory(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    project_skill = repo / ".copilot" / "skills" / "local"
    output: list[str] = []

    class _BrokenGit(FakeGitClient):
        def is_tracked(self, path: Path) -> bool:
            raise GitError(("git", "ls-files"), 127, "git: command not found")

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return _catalog(
            local=SkillCatalogWinner("local", "project", project_path=project_skill)
        )

    code = run_doctor(
        config=_config("local"),
        repo_root=repo,
        env=_pinned_scope(tmp_path),
        client_factory=_CatalogClient,
        discoverer=discoverer,
        git=_BrokenGit(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
    )

    assert code == 1
    assert len(output) == 3
    assert "Skill inventory is unavailable" not in output[2]
    assert output[2].startswith("git-loopy: doctor could not resolve the Skill policy:")


def test_doctor_reports_a_malformed_installed_catalog_instead_of_crashing(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = _pinned_scope(tmp_path)
    broken = skill_install.installed_catalog_dir(env) / "broken"
    broken.mkdir(parents=True)
    (broken / "SKILL.md").write_text("not frontmatter\n", encoding="utf-8")
    output: list[str] = []

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return _catalog()

    code = run_doctor(
        config=RunConfig(),
        repo_root=repo,
        env=env,
        client_factory=_CatalogClient,
        discoverer=discoverer,
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=output.append,
    )

    assert code == 1
    assert output[-1].startswith("git-loopy: doctor could not resolve the Skill policy:")


def test_doctor_reports_one_clean_line_for_a_resolved_policy(tmp_path: Path) -> None:
    code, output = _run(
        tmp_path,
        config=_config("required"),
        catalog=_catalog(required=SkillCatalogWinner("required", "packaged")),
        required=("required",),
    )

    assert code == 0
    assert output == [
        *_matching_rows(tmp_path),
        "Skill policy is healthy; a Run would not be blocked.",
    ]


def test_doctor_does_not_create_config_or_an_installed_catalog(tmp_path: Path) -> None:
    """Report-only means report-only: an empty scope is left empty.

    Without `--apply` doctor may not install the pinned catalog either, so an
    absent install is reported and exits non-zero rather than being quietly
    created by the diagnostic that noticed it.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    output: list[str] = []

    async def discoverer(_client: object, **_kwargs: object) -> SkillCatalog:
        return _catalog(required=SkillCatalogWinner("required", "packaged"))

    assert (
        run_doctor(
            config=_config("required"),
            repo_root=repo,
            env=env,
            client_factory=_CatalogClient,
            discoverer=discoverer,
            git=FakeGitClient(repo),
            prompt_text="# Run instructions\n",
            output_fn=output.append,
        )
        == 1
    )
    assert output[0].startswith("Skill catalog | absent |")
    assert not (repo / "git-loopy" / "config.toml").exists()
    assert not skill_install.installed_catalog_dir(env).exists()


class _LifecycleOnlyClient:
    """A Copilot client that refuses every call but the async context manager.

    ADR-0015 keeps git-loopy's Skill policy import-only, so the repair
    `--apply` performs is a write to git-loopy's own Config and never to
    Copilot's enabled/disabled state. The only route to that state is the
    client API, so any attribute reach past the lifecycle is the mutation
    risk itself — this double turns one into a test failure rather than a
    live side effect on the operator's Copilot.
    """

    def __init__(self) -> None:
        self.lifecycle: list[str] = []

    async def __aenter__(self) -> _LifecycleOnlyClient:
        self.lifecycle.append("start")
        return self

    async def __aexit__(self, *_args: object) -> None:
        self.lifecycle.append("stop")

    def __getattr__(self, name: str) -> object:
        raise AssertionError(
            f"doctor must not call the Copilot client API: {name}"
        )


def test_doctor_apply_repairs_without_reaching_copilots_own_settings(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"enabled_skills": ["ghost"]})
    clients: list[_LifecycleOnlyClient] = []

    def factory() -> _LifecycleOnlyClient:
        client = _LifecycleOnlyClient()
        clients.append(client)
        return client

    async def discoverer(client: object, **_kwargs: object) -> SkillCatalog:
        assert isinstance(client, _LifecycleOnlyClient)
        return _catalog(required=SkillCatalogWinner("required", "packaged"))

    code = run_doctor(
        config=_config("ghost"),
        repo_root=repo,
        env=_pinned_scope(tmp_path, required=("required",), HOME=str(home)),
        client_factory=factory,
        discoverer=discoverer,
        git=FakeGitClient(repo),
        prompt_text="# Run instructions\n",
        output_fn=lambda _line: None,
        apply=True,
    )

    assert code == 0
    assert settings.load_config_table(config_path)["enabled_skills"] == ["code-review", "required"]
    assert [client.lifecycle for client in clients] == [["start", "stop"]]
    assert not (home / ".copilot").exists()


def test_doctor_apply_replaces_the_saved_policy_rather_than_rewriting_it(
    tmp_path: Path,
) -> None:
    """The default repair lands as a replacement, never as an in-place rewrite.

    A Config truncated and rewritten under a reader is a policy that can be
    read half-repaired, which is worse than the blocker `--apply` was asked to
    clear. Observed as the file behind the path changing identity, because
    that is the difference between the atomic replace and a rewrite an
    operator could otherwise never tell apart from the finished contents.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    config_path = repo / "git-loopy" / "config.toml"
    settings.write_config(config_path, {"model": "gpt-5.4", "enabled_skills": ["ghost"]})
    original = config_path.stat().st_ino

    code, _output = _run(
        tmp_path,
        config=_config("ghost"),
        catalog=_catalog(),
        apply=True,
    )

    assert code == 0
    assert settings.load_config_table(config_path) == {
        "model": "gpt-5.4",
        "enabled_skills": ["code-review"],
    }
    assert config_path.stat().st_ino != original
    assert list(config_path.parent.iterdir()) == [config_path]


def test_doctor_diagnoses_all_snapshot_conditions_read_only_and_repairs_without_pruning_personal_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1079: Read-only diagnosis distinguishes absent, matching, stale, drifted, interrupted, unsafe, and corrupt snapshot states; `--apply` repairs locally without pruning personal policy."""
    from types import SimpleNamespace
    from git_loopy.skill_catalog import build_skill_catalog
    from tests.test_skill_install_upgrade import (
        LEGACY_EXTERNAL_REPOSITORY,
        LEGACY_V0_11_3_PIN,
        _PRODUCTION_READ_EXPECTED_CATALOG_TARGET,
        _minimal_candidate_snapshot,
        _seed_v0_11_3_legacy_install,
        _snapshot_tree,
    )

    snap_v1 = _minimal_candidate_snapshot(tmp_path, name="doc-v1", release_version="0.11.4")
    snap_v2 = _minimal_candidate_snapshot(
        tmp_path, name="doc-v2", release_version="0.11.5", extra_skill="prototype"
    )
    monkeypatch.setattr(
        skill_install,
        "acquire_skill_source",
        lambda *_a, **_kw: pytest.fail("doctor must never fetch an external catalog"),
    )

    def _set_expected(target_fn: Callable[..., object]) -> None:
        monkeypatch.setattr(skill_install, "read_expected_catalog_target", target_fn)
        monkeypatch.setattr(doctorcmd, "read_expected_catalog_target", target_fn)

    _set_expected(lambda *_a, **_kw: snap_v2)

    repo = tmp_path / "repo"
    repo.mkdir()
    op_home = tmp_path / "op-home"
    personal_copilot = op_home / ".copilot"
    personal_skill_md = personal_copilot / "skills" / "my-personal" / "SKILL.md"
    personal_skill_md.parent.mkdir(parents=True)
    personal_skill_md.write_text(
        "---\nname: my-personal\ndescription: Operator personal Skill.\n---\n",
        encoding="utf-8",
    )
    dev_link_target = tmp_path / "interactive-dev-skill"
    dev_link_target.mkdir()
    (dev_link_target / "SKILL.md").write_text(
        "---\nname: interactive-dev\ndescription: Linked interactive Skill.\n---\n",
        encoding="utf-8",
    )
    (personal_copilot / "skills" / "interactive-dev").symlink_to(
        dev_link_target, target_is_directory=True
    )

    policy_names = ("code-review", "diagnosing-bugs", "tdd", "prototype", "my-personal")
    cfg_path = settings.project_config_path(repo)
    settings.write_config_atomic(cfg_path, {"enabled_skills": list(policy_names)})
    cfg_before = _snapshot_tree(cfg_path)
    copilot_before = _snapshot_tree(personal_copilot)
    dev_target_before = _snapshot_tree(dev_link_target)

    async def _real_catalog_discoverer(
        _client: object, *, repo_root: Path, installed_skills_dir: Path, **_kwargs: object
    ) -> SkillCatalog:
        sdk_entries = [
            SimpleNamespace(
                name="my-personal",
                description="Operator personal Skill.",
                enabled=True,
                source="personal-copilot",
                user_invocable=True,
                path=str(personal_skill_md),
            )
        ]
        return build_skill_catalog(
            sdk_entries, repo_root=repo_root, installed_skills_dir=installed_skills_dir
        )

    def _forbid_client() -> object:
        pytest.fail("doctor must not start Copilot client before catalog/profiles match")

    def _doctor_call(
        scope_env: dict[str, str],
        *,
        apply: bool = False,
        allow_client: bool = False,
    ) -> tuple[int, list[str]]:
        out: list[str] = []
        code = run_doctor(
            config=RunConfig(
                skill_policy=SkillPolicyInputs(
                    project=SkillPolicyInput(present=True, names=policy_names)
                )
            ),
            repo_root=repo,
            env=scope_env,
            client_factory=_CatalogClient if allow_client else _forbid_client,
            discoverer=_real_catalog_discoverer,
            git=FakeGitClient(repo),
            prompt_text="# Run instructions\n",
            output_fn=out.append,
            apply=apply,
        )
        return code, out

    # 1. Absent state: read-only reports observed none + expected identity without modifying disk;
    #    --apply installs both roots + notice without pruning personal policy; repeat --apply is a no-op.
    absent_xdg = tmp_path / "xdg-absent"
    absent_env = {
        "HOME": str(op_home),
        "XDG_CONFIG_HOME": str(absent_xdg),
        "COPILOT_HOME": str(personal_copilot),
    }
    code, rows = _doctor_call(absent_env, apply=False)
    assert code == 1
    assert rows[0].startswith("Skill catalog | absent |")
    assert "observed none" in rows[0] and snap_v2.revision in rows[0]
    assert rows[1].startswith("Agent profiles | absent |")
    assert snap_v2.revision in rows[1]
    assert not absent_xdg.exists()
    assert _snapshot_tree(cfg_path) == cfg_before

    code, rows = _doctor_call(absent_env, apply=True, allow_client=True)
    assert code == 0
    assert any(
        r.startswith("Skill catalog | matching |") and snap_v2.revision in r
        for r in rows
    )
    assert any(
        r.startswith("Agent profiles | matching |") and snap_v2.revision in r
        for r in rows
    )
    assert rows[-1] == "Skill policy is healthy; no changes to apply."
    assert skill_install.catalog_digest(skill_install.installed_catalog_dir(absent_env)) == snap_v2.skills_sha256
    assert skill_install.catalog_digest(skill_install.installed_profiles_dir(absent_env)) == snap_v2.profiles_sha256
    assert _snapshot_tree(cfg_path) == cfg_before
    assert _snapshot_tree(personal_copilot) == copilot_before
    assert _snapshot_tree(dev_link_target) == dev_target_before

    # Matching read-only and matching --apply perform zero rewrites.
    installed_before_noop = _snapshot_tree(absent_xdg)
    code_ro, rows_ro = _doctor_call(absent_env, apply=False, allow_client=True)
    assert code_ro == 0
    assert rows_ro[0].startswith("Skill catalog | matching |")
    assert rows_ro[1].startswith("Agent profiles | matching |")
    assert _snapshot_tree(absent_xdg) == installed_before_noop

    code_noop, rows_noop = _doctor_call(absent_env, apply=True, allow_client=True)
    assert code_noop == 0
    assert sum(1 for r in rows_noop if r.startswith("Skill catalog |")) == 1
    assert _snapshot_tree(absent_xdg) == installed_before_noop
    assert _snapshot_tree(cfg_path) == cfg_before

    # 2. Stale states (`legacy_migratable` & `stale_snapshot`): report both identities read-only;
    #    `--apply` migrates/updates wholesale, removes retired Skills, and preserves personal policy.
    legacy_xdg = tmp_path / "xdg-legacy"
    legacy_env = {**absent_env, "XDG_CONFIG_HOME": str(legacy_xdg)}
    _seed_v0_11_3_legacy_install(legacy_env, repo=None, schema_version=2)
    legacy_snap_before = _snapshot_tree(legacy_xdg)

    code, rows = _doctor_call(legacy_env, apply=False)
    assert code == 1
    assert rows[0].startswith("Skill catalog | stale | legacy_migratable:")
    assert f"{LEGACY_EXTERNAL_REPOSITORY}@{LEGACY_V0_11_3_PIN}" in rows[0]
    assert snap_v2.revision in rows[0]
    assert rows[1].startswith("Agent profiles | stale |")
    assert _snapshot_tree(legacy_xdg) == legacy_snap_before

    code, rows = _doctor_call(legacy_env, apply=True, allow_client=True)
    assert code == 0
    assert not (skill_install.installed_catalog_dir(legacy_env) / "set-task-models").exists()
    assert (skill_install.installed_catalog_dir(legacy_env) / "prototype" / "SKILL.md").is_file()
    assert _snapshot_tree(cfg_path) == cfg_before

    stale_xdg = tmp_path / "xdg-stale"
    stale_env = {**absent_env, "XDG_CONFIG_HOME": str(stale_xdg)}
    refresh_installed_catalog(snap_v1, env=stale_env)
    stale_before = _snapshot_tree(stale_xdg)
    code, rows = _doctor_call(stale_env, apply=False)
    assert code == 1
    assert rows[0].startswith("Skill catalog | stale | stale_snapshot:")
    assert snap_v1.revision in rows[0] and snap_v2.revision in rows[0]
    assert rows[1].startswith("Agent profiles | stale |")
    assert _snapshot_tree(stale_xdg) == stale_before

    code, _ = _doctor_call(stale_env, apply=True, allow_client=True)
    assert code == 0
    assert skill_install.inspect_installed_catalog(snap_v2, stale_env).condition == "matching"
    assert _snapshot_tree(cfg_path) == cfg_before

    # 3. Root-specific and notice-specific `drifted_managed` diagnosis and joint repair:
    #    - Skills-only drift (missing `prototype` + extra `retired-skill`) -> profiles still `matching`
    #    - Profiles-only drift -> Skill catalog still `matching`
    #    - Root LICENSE notice-only drift -> Skill catalog `drifted` naming notice, profiles `matching`
    drift_xdg = tmp_path / "xdg-drift"
    drift_env = {**absent_env, "XDG_CONFIG_HOME": str(drift_xdg)}
    refresh_installed_catalog(snap_v2, env=drift_env)
    skills_root = skill_install.installed_catalog_dir(drift_env)
    profiles_root = skill_install.installed_profiles_dir(drift_env)
    license_file = settings.global_dir(drift_env) / "LICENSE"

    shutil.rmtree(skills_root / "prototype")
    (skills_root / "retired-skill").mkdir()
    (skills_root / "retired-skill" / "SKILL.md").write_text(
        "---\nname: retired-skill\ndescription: Retired.\n---\n", encoding="utf-8"
    )
    drift_skills_before = _snapshot_tree(drift_xdg)
    code, rows = _doctor_call(drift_env, apply=False)
    assert code == 1
    assert rows[0].startswith("Skill catalog | drifted | drifted_managed:")
    assert "Skills" in rows[0] and snap_v2.revision in rows[0]
    assert rows[1].startswith("Agent profiles | matching |")
    assert _snapshot_tree(drift_xdg) == drift_skills_before

    # Also corrupt a profile and root notice simultaneously; `--apply` restores everything together
    # without pruning `prototype` or `my-personal` from `config.toml`!
    (profiles_root / "review.md").write_text("drifted profile\n", encoding="utf-8")
    license_file.unlink()
    code, rows = _doctor_call(drift_env, apply=True, allow_client=True)
    assert code == 0
    assert rows[0].startswith("Skill catalog | drifted |")
    assert rows[1].startswith("Agent profiles | drifted |")
    assert any(r.startswith("Skill catalog | matching |") for r in rows)
    assert any(r.startswith("Agent profiles | matching |") for r in rows)
    assert not (skills_root / "retired-skill").exists()
    assert (skills_root / "prototype" / "SKILL.md").is_file()
    assert license_file.read_bytes() == snap_v2.license_path.read_bytes()
    assert _snapshot_tree(cfg_path) == cfg_before

    # Notice-only drift while both `skills/` and `profiles/` remain byte-identical:
    license_file.write_text("edited notice\n", encoding="utf-8")
    notice_before = _snapshot_tree(drift_xdg)
    code, rows = _doctor_call(drift_env, apply=False)
    assert code == 1
    assert rows[0].startswith("Skill catalog | drifted | drifted_managed:")
    assert "notice" in rows[0] and str(license_file) in rows[0]
    assert rows[1].startswith("Agent profiles | matching |")
    assert _snapshot_tree(drift_xdg) == notice_before
    assert _doctor_call(drift_env, apply=True, allow_client=True)[0] == 0
    assert hashlib.sha256(license_file.read_bytes()).hexdigest() == snap_v2.license_sha256

    # Profiles-only drift while `skills/` and `LICENSE` remain byte-identical:
    (profiles_root / "docs.md").write_text("edited docs profile\n", encoding="utf-8")
    prof_before = _snapshot_tree(drift_xdg)
    code, rows = _doctor_call(drift_env, apply=False)
    assert code == 1
    assert rows[0].startswith("Skill catalog | matching |")
    assert rows[1].startswith(f"Agent profiles | drifted | {profiles_root} | drifted_managed:")
    assert _snapshot_tree(drift_xdg) == prof_before
    assert _doctor_call(drift_env, apply=True, allow_client=True)[0] == 0
    assert skill_install.catalog_digest(profiles_root) == snap_v2.profiles_sha256

    # 4. Interrupted replacement (`interrupted_replacement`): read-only reports `interrupted` + both
    #    committed and pending identities; `--apply` completes replacement cleanly.
    int_xdg = tmp_path / "xdg-interrupted"
    int_env = {**absent_env, "XDG_CONFIG_HOME": str(int_xdg)}
    refresh_installed_catalog(snap_v1, env=int_env)
    real_replace = Path.replace

    def _interrupt_profiles(src: Path, dst: Path) -> Path:
        if Path(src).name == ".profiles.incoming" and Path(dst).name == "profiles":
            raise OSError("interrupted at profiles swap")
        return real_replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", _interrupt_profiles)
        with pytest.raises(skill_install.SkillInstallError):
            refresh_installed_catalog(snap_v2, env=int_env)

    int_before = _snapshot_tree(int_xdg)
    code, rows = _doctor_call(int_env, apply=False)
    assert code == 1
    assert rows[0].startswith("Skill catalog | interrupted | interrupted_replacement:")
    assert f"committed {snap_v1.revision}" in rows[0]
    assert f"pending {snap_v2.revision}" in rows[0]
    assert rows[1].startswith("Agent profiles | interrupted |")
    assert _snapshot_tree(int_xdg) == int_before

    code, rows = _doctor_call(int_env, apply=True, allow_client=True)
    assert code == 0
    assert not (settings.global_dir(int_env) / ".skill-catalog.json.incoming").exists()
    assert skill_install.inspect_installed_catalog(snap_v2, int_env).condition == "matching"
    assert _snapshot_tree(cfg_path) == cfg_before

    # 5. Unsafe states (`symlinked_path`, `ambiguous_ownership`, `unsafe_path`): read-only and `--apply`
    #    report `unsafe` + actionable recovery guidance without touching links, files, or policy.
    link_xdg = tmp_path / "xdg-symlink"
    link_env = {**absent_env, "XDG_CONFIG_HOME": str(link_xdg)}
    (link_xdg / "git-loopy").mkdir(parents=True)
    skill_install.installed_catalog_dir(link_env).symlink_to(
        dev_link_target, target_is_directory=True
    )
    link_before = _snapshot_tree(link_xdg)
    for apply_flag in (False, True):
        code, rows = _doctor_call(link_env, apply=apply_flag)
        assert code == 1
        assert rows[0].startswith("Skill catalog | unsafe | symlinked_path:")
        assert "Unlink or move" in rows[0]
        assert rows[1].startswith("Agent profiles | unsafe |")
        assert _snapshot_tree(link_xdg) == link_before
        assert _snapshot_tree(dev_link_target) == dev_target_before
        assert _snapshot_tree(cfg_path) == cfg_before

    ambig_xdg = tmp_path / "xdg-ambiguous"
    ambig_env = {**absent_env, "XDG_CONFIG_HOME": str(ambig_xdg)}
    (skill_install.installed_catalog_dir(ambig_env) / "unowned").mkdir(parents=True)
    (skill_install.installed_catalog_dir(ambig_env) / "unowned" / "SKILL.md").write_text(
        "hand-authored\n", encoding="utf-8"
    )
    ambig_before = _snapshot_tree(ambig_xdg)
    for apply_flag in (False, True):
        code, rows = _doctor_call(ambig_env, apply=apply_flag)
        assert code == 1
        assert rows[0].startswith("Skill catalog | unsafe | ambiguous_ownership:")
        assert "Inspect" in rows[0]
        assert rows[1].startswith("Agent profiles | unsafe |")
        assert _snapshot_tree(ambig_xdg) == ambig_before
        assert _snapshot_tree(cfg_path) == cfg_before

    unsafe_xdg = tmp_path / "xdg-unsafe-file"
    unsafe_env = {**absent_env, "XDG_CONFIG_HOME": str(unsafe_xdg)}
    (unsafe_xdg / "git-loopy").mkdir(parents=True)
    skill_install.installed_catalog_dir(unsafe_env).write_text(
        "regular file blocking skills dir\n", encoding="utf-8"
    )
    unsafe_before = _snapshot_tree(unsafe_xdg)
    for apply_flag in (False, True):
        code, rows = _doctor_call(unsafe_env, apply=apply_flag)
        assert code == 1
        assert rows[0].startswith("Skill catalog | unsafe | unsafe_path:")
        assert _snapshot_tree(unsafe_xdg) == unsafe_before
        assert _snapshot_tree(cfg_path) == cfg_before

    # 6. Damaged packaged snapshot refuses both read-only `doctor` and `doctor --apply` with recovery
    #    guidance, reports observed local catalog as unused, and preserves existing install + policy.
    corrupt_snap_dir = tmp_path / "corrupt-snapshot"
    shutil.copytree(snap_v2.root, corrupt_snap_dir)
    (corrupt_snap_dir / "skills" / "tdd" / "SKILL.md").write_text(
        "corrupted snapshot\n", encoding="utf-8"
    )
    _set_expected(
        lambda *_a, **_kw: _PRODUCTION_READ_EXPECTED_CATALOG_TARGET(
            corrupt_snap_dir, expected_release_version="0.11.5"
        )
    )
    valid_local_before = _snapshot_tree(drift_xdg)
    for apply_flag in (False, True):
        code, rows = _doctor_call(drift_env, apply=apply_flag)
        assert code == 1
        assert rows[0].startswith("Skill catalog | could not verify | Warning:")
        assert "packaged Catalog snapshot is invalid or corrupt" in rows[0]
        assert "build and install git-loopy from a verified Release build" in rows[0]
        assert f"observed local catalog: {snap_v2.revision}" in rows[0]
        assert "not used while expected snapshot is unverified" in rows[0]
        assert rows[1].startswith("Agent profiles | could not verify |")
        assert _snapshot_tree(drift_xdg) == valid_local_before
        assert _snapshot_tree(cfg_path) == cfg_before
        assert _snapshot_tree(personal_copilot) == copilot_before


def test_installed_runner_doctor_and_update_diagnose_repair_and_refuse_offline(
    tmp_path: Path,
) -> None:
    """Public CLI proof: install Git-free archive Runner, delete build tree, deny fetches, exercise `doctor`, `doctor --apply`, and `update`."""
    import sys
    from git_loopy.catalog_snapshot import SNAPSHOT_SOURCE_ID, stage_catalog_snapshot
    from tests.test_catalog_snapshot import _copy_git_free_candidate, _repo_root
    from tests.test_skill_install_upgrade import (
        LEGACY_EXTERNAL_REPOSITORY,
        LEGACY_V0_11_3_PIN,
        _seed_v0_11_3_legacy_install,
        _snapshot_tree,
    )

    uv = shutil.which("uv")
    real_git = shutil.which("git")
    if uv is None or real_git is None:  # pragma: no cover
        pytest.skip("uv and git are required")

    repo = _repo_root()
    uv_cache_dir = subprocess.check_output([uv, "cache", "dir"], text=True).strip()
    constraints_path = tmp_path / "constraints.txt"
    exported = subprocess.check_output(
        [
            uv,
            "export",
            "--frozen",
            "--no-hashes",
            "--no-emit-project",
            "--project",
            str(repo / "git-loopy" / "python"),
        ],
        text=True,
    )
    for line in exported.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            assert " @ " not in stripped and "://" not in stripped
    constraints_path.write_text(exported, encoding="utf-8")

    archive_src = _copy_git_free_candidate(repo, tmp_path / "git-free-src")
    expected_snap = stage_catalog_snapshot(
        archive_src,
        tmp_path / "expected-stage",
        python_project_dir=archive_src / "git-loopy" / "python",
    )

    tool_dir = tmp_path / "uv-tools"
    bin_dir = tmp_path / "uv-bin"
    build_env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"CARGO_HOME", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
        and not k.startswith("GIT_LOOPY_")
    }
    build_env["HOME"] = str(tmp_path / "build-home")
    build_env["USERPROFILE"] = str(tmp_path / "build-home")
    build_env["XDG_CONFIG_HOME"] = str(tmp_path / "build-xdg")
    build_env["UV_CACHE_DIR"] = uv_cache_dir
    build_env["UV_PYTHON"] = sys.executable
    build_env["UV_TOOL_DIR"] = str(tool_dir)
    build_env["UV_TOOL_BIN_DIR"] = str(bin_dir)
    Path(build_env["HOME"]).mkdir()
    Path(build_env["XDG_CONFIG_HOME"]).mkdir()

    subprocess.run(
        [
            uv,
            "tool",
            "install",
            "--constraints",
            str(constraints_path),
            str(archive_src / "git-loopy" / "python"),
        ],
        env=build_env,
        check=True,
        capture_output=True,
        text=True,
        timeout=240,
    )
    exe = bin_dir / ("git-loopy.exe" if os.name == "nt" else "git-loopy")
    assert exe.is_file()

    # Delete the build tree completely!
    shutil.rmtree(archive_src)
    assert not archive_src.exists()

    # Put a fetch-denying `git` guard and a non-live `copilot` stub first on PATH.
    guard_bin = tmp_path / "guard-bin"
    guard_bin.mkdir()
    git_guard = guard_bin / ("git.cmd" if os.name == "nt" else "git")
    git_guard_py = guard_bin / "_git_guard.py"
    git_guard_py.write_text(
        "import os, sys\n"
        f"REAL_GIT = {real_git!r}\n"
        "FORBIDDEN = {'clone', 'fetch', 'pull', 'push', 'ls-remote', 'remote', 'submodule', 'archive'}\n"
        "args = sys.argv[1:]\n"
        "for a in args:\n"
        "    if a in FORBIDDEN or '://' in a or 'git@' in a or 'git-loopy-skills' in a:\n"
        "        sys.stderr.write(f'FATAL: catalog git operation forbidden: {args}\\n')\n"
        "        raise SystemExit(99)\n"
        "os.execv(REAL_GIT, [REAL_GIT, *args])\n",
        encoding="utf-8",
    )
    if os.name == "nt":  # pragma: no cover
        git_guard.write_text(
            f'@"{sys.executable}" "{git_guard_py}" %*\r\n', encoding="utf-8"
        )
    else:
        git_guard.write_text(
            f'#!{sys.executable}\nimport runpy, sys\nrunpy.run_path({str(git_guard_py)!r}, run_name="__main__")\n',
            encoding="utf-8",
        )
        git_guard.chmod(0o755)

    copilot_stub = guard_bin / ("copilot.cmd" if os.name == "nt" else "copilot")
    if os.name == "nt":  # pragma: no cover
        copilot_stub.write_text("@exit /b 1\r\n", encoding="utf-8")
    else:
        copilot_stub.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        copilot_stub.chmod(0o755)

    # Create a disposable target project repository (`GIT_LOOPY_ISSUE_SOURCE=prds` so no live GitHub needed).
    work_repo = tmp_path / "work-repo"
    work_repo.mkdir()
    subprocess.run([real_git, "init", "-q", "-b", "main"], cwd=str(work_repo), check=True)
    (work_repo / "AGENTS.md").write_text(
        "## Feedback loops\n\n| Loop | Command |\n| --- | --- |\n| Check | `true` |\n",
        encoding="utf-8",
    )

    def _make_op_env(case_name: str) -> tuple[dict[str, str], Path, Path, Path]:
        home = tmp_path / f"home-{case_name}"
        xdg = tmp_path / f"xdg-{case_name}"
        copilot_dir = home / ".copilot"
        (copilot_dir / "skills" / "personal-note").mkdir(parents=True)
        (copilot_dir / "skills" / "personal-note" / "SKILL.md").write_text(
            "---\nname: personal-note\ndescription: Personal Skill.\n---\n",
            encoding="utf-8",
        )
        dev_dir = tmp_path / f"dev-target-{case_name}"
        dev_dir.mkdir()
        (dev_dir / "SKILL.md").write_text(
            "---\nname: dev-linked\ndescription: Linked Skill.\n---\n",
            encoding="utf-8",
        )
        (copilot_dir / "skills" / "dev-linked").symlink_to(
            dev_dir, target_is_directory=True
        )
        xdg.mkdir(parents=True)
        env = dict(build_env)
        env["HOME"] = str(home)
        env["USERPROFILE"] = str(home)
        env["XDG_CONFIG_HOME"] = str(xdg)
        env["COPILOT_HOME"] = str(copilot_dir)
        env["COPILOT_CLI_PATH"] = str(copilot_stub)
        env["GIT_LOOPY_ISSUE_SOURCE"] = "prds"
        env["GIT_LOOPY_ROUTE_POLICY"] = "unselected"
        env["HTTP_PROXY"] = "http://127.0.0.1:9"
        env["HTTPS_PROXY"] = "http://127.0.0.1:9"
        env["ALL_PROXY"] = "http://127.0.0.1:9"
        env["NO_PROXY"] = ""
        env["PATH"] = (
            f"{guard_bin}{os.pathsep}{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin"
        )
        return env, xdg, copilot_dir, dev_dir

    def _cli(
        executable: Path, op_env: dict[str, str], *args: str
    ) -> subprocess.CompletedProcess[str]:
        res = subprocess.run(
            [str(executable), *args],
            cwd=str(work_repo),
            env=op_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=90,
        )
        assert "FATAL: catalog git operation forbidden" not in (
            res.stdout + res.stderr
        ), f"forbidden git call:\n{res.stdout}\n{res.stderr}"
        return res

    # Case A: Absent -> read-only `doctor` -> `doctor --apply` -> matching `doctor` -> no-op `--apply` & `update`.
    env_a, xdg_a, copilot_a, dev_a = _make_op_env("absent")
    copilot_a_before = _snapshot_tree(copilot_a)
    res_absent = _cli(exe, env_a, "doctor")
    assert res_absent.returncode == 1
    assert "Skill catalog | absent |" in res_absent.stdout
    assert "observed none" in res_absent.stdout
    assert expected_snap.revision in res_absent.stdout
    assert "Agent profiles | absent |" in res_absent.stdout
    assert not (xdg_a / "git-loopy").exists()

    res_apply_install = _cli(exe, env_a, "doctor", "--apply")
    assert res_apply_install.returncode == 0, res_apply_install.stdout + res_apply_install.stderr
    assert f"Skill catalog | matching | installed snapshot {expected_snap.revision} matches expected {expected_snap.revision}." in res_apply_install.stdout
    assert "Agent profiles | matching |" in res_apply_install.stdout
    skills_a = skill_install.installed_catalog_dir(env_a)
    profiles_a = skill_install.installed_profiles_dir(env_a)
    license_a = xdg_a / "git-loopy" / "LICENSE"
    assert skill_install.catalog_digest(skills_a) == expected_snap.skills_sha256
    assert skill_install.catalog_digest(profiles_a) == expected_snap.profiles_sha256
    assert hashlib.sha256(license_a.read_bytes()).hexdigest() == expected_snap.license_sha256
    assert _snapshot_tree(copilot_a) == copilot_a_before

    skills_a_intact = _snapshot_tree(skills_a)
    profiles_a_intact = _snapshot_tree(profiles_a)
    license_a_intact = _snapshot_tree(license_a)
    record_a_intact = _snapshot_tree(skill_install.install_record_path(env_a))
    intact_tree_a = _snapshot_tree(xdg_a / "git-loopy")
    res_match_ro = _cli(exe, env_a, "doctor")
    assert res_match_ro.returncode == 0
    assert _snapshot_tree(xdg_a / "git-loopy") == intact_tree_a

    res_noop_apply = _cli(exe, env_a, "doctor", "--apply")
    assert res_noop_apply.returncode == 0
    assert _snapshot_tree(xdg_a / "git-loopy") == intact_tree_a

    res_noop_update = _cli(exe, env_a, "update")
    assert f"Skill catalog is current at {expected_snap.short_revision}" in res_noop_update.stdout
    assert _snapshot_tree(skills_a) == skills_a_intact
    assert _snapshot_tree(profiles_a) == profiles_a_intact
    assert _snapshot_tree(license_a) == license_a_intact
    assert _snapshot_tree(skill_install.install_record_path(env_a)) == record_a_intact

    # Case B: Legacy migration (`stale`) + drift + notice drift + retired content + preserved personal policy.
    env_b, xdg_b, copilot_b, _ = _make_op_env("legacy-and-drift")
    _seed_v0_11_3_legacy_install(env_b, repo=repo, schema_version=2)
    global_cfg_b = xdg_b / "git-loopy" / "config.toml"
    global_cfg_b.write_text(
        'route_policy = "static"\n'
        'enabled_skills = ["code-review", "diagnosing-bugs", "tdd", "personal-note"]\n',
        encoding="utf-8",
    )
    cfg_b_before = _snapshot_tree(global_cfg_b)
    copilot_b_before = _snapshot_tree(copilot_b)
    legacy_tree_b = _snapshot_tree(xdg_b / "git-loopy")

    res_stale_ro = _cli(exe, env_b, "doctor")
    assert res_stale_ro.returncode == 1
    assert "Skill catalog | stale | legacy_migratable:" in res_stale_ro.stdout
    assert f"{LEGACY_EXTERNAL_REPOSITORY}@{LEGACY_V0_11_3_PIN}" in res_stale_ro.stdout
    assert expected_snap.revision in res_stale_ro.stdout
    assert _snapshot_tree(xdg_b / "git-loopy") == legacy_tree_b

    res_migrate_apply = _cli(exe, env_b, "doctor", "--apply")
    # Global `enabled_skills` policy cannot query offline Copilot stub, so exit is 1 AFTER migrating catalog,
    # and `global_cfg_b` MUST NOT be pruned!
    assert res_migrate_apply.returncode == 1
    assert f"Skill catalog | matching | installed snapshot {expected_snap.revision}" in res_migrate_apply.stdout
    skills_b = skill_install.installed_catalog_dir(env_b)
    profiles_b = skill_install.installed_profiles_dir(env_b)
    license_b = xdg_b / "git-loopy" / "LICENSE"
    assert not (skills_b / "set-task-models").exists()
    assert not (skills_b / "sync-model-roster").exists()
    assert skill_install.catalog_digest(skills_b) == expected_snap.skills_sha256
    assert skill_install.catalog_digest(profiles_b) == expected_snap.profiles_sha256
    assert _snapshot_tree(global_cfg_b) == cfg_b_before
    assert _snapshot_tree(copilot_b) == copilot_b_before

    # Corrupt Skills, profiles, helper mode, and plant retired content -> read-only `doctor` then `update` repair.
    shutil.rmtree(skills_b / "tdd")
    (skills_b / "retired-ghost").mkdir()
    (skills_b / "retired-ghost" / "SKILL.md").write_text(
        "---\nname: retired-ghost\ndescription: Retired.\n---\n", encoding="utf-8"
    )
    (profiles_b / "review.md").write_text("tampered profile\n", encoding="utf-8")
    if os.name != "nt":
        (skills_b / "code-review" / "scripts" / "review-clean-record.py").chmod(0o644)
    drifted_tree_b = _snapshot_tree(xdg_b / "git-loopy")

    res_drift_ro = _cli(exe, env_b, "doctor")
    assert res_drift_ro.returncode == 1
    assert "Skill catalog | drifted | drifted_managed:" in res_drift_ro.stdout
    assert "Agent profiles | drifted |" in res_drift_ro.stdout
    assert "drifted_managed: installed Agent profiles drifted" in res_drift_ro.stdout
    assert _snapshot_tree(xdg_b / "git-loopy") == drifted_tree_b

    res_update_repair = _cli(exe, env_b, "update")
    assert (
        f"Repaired the Skill catalog at {expected_snap.short_revision} from {SNAPSHOT_SOURCE_ID}"
        in res_update_repair.stdout
    )
    assert not (skills_b / "retired-ghost").exists()
    assert (skills_b / "tdd" / "SKILL.md").is_file()
    assert skill_install.catalog_digest(skills_b) == expected_snap.skills_sha256
    assert skill_install.catalog_digest(profiles_b) == expected_snap.profiles_sha256
    assert _snapshot_tree(global_cfg_b) == cfg_b_before
    assert _snapshot_tree(copilot_b) == copilot_b_before

    # Notice-only drift (`LICENSE` deleted) -> read-only `doctor` detects notice drift -> `doctor --apply` restores it.
    license_b.unlink()
    notice_tree_b = _snapshot_tree(xdg_b / "git-loopy")
    res_notice_ro = _cli(exe, env_b, "doctor")
    assert res_notice_ro.returncode == 1
    assert "Skill catalog | drifted | drifted_managed:" in res_notice_ro.stdout
    assert "notice" in res_notice_ro.stdout
    assert "Agent profiles | matching |" in res_notice_ro.stdout
    assert _snapshot_tree(xdg_b / "git-loopy") == notice_tree_b

    _cli(exe, env_b, "doctor", "--apply")
    assert hashlib.sha256(license_b.read_bytes()).hexdigest() == expected_snap.license_sha256
    assert _snapshot_tree(global_cfg_b) == cfg_b_before

    # Case C: Interrupted replacement (`interrupted`) -> read-only `doctor` -> `doctor --apply` recovery.
    env_c, xdg_c, _, _ = _make_op_env("interrupted")
    _cli(exe, env_c, "doctor", "--apply")
    rec_text = skill_install.install_record_path(env_c).read_text(encoding="utf-8")
    (xdg_c / "git-loopy" / ".skill-catalog.json.incoming").write_text(rec_text, encoding="utf-8")
    int_tree_c = _snapshot_tree(xdg_c / "git-loopy")

    res_int_ro = _cli(exe, env_c, "doctor")
    assert res_int_ro.returncode == 1
    assert "Skill catalog | interrupted | interrupted_replacement:" in res_int_ro.stdout
    assert "Agent profiles | interrupted |" in res_int_ro.stdout
    assert _snapshot_tree(xdg_c / "git-loopy") == int_tree_c

    res_int_fix = _cli(exe, env_c, "doctor", "--apply")
    assert res_int_fix.returncode == 0
    assert not (xdg_c / "git-loopy" / ".skill-catalog.json.incoming").exists()
    assert skill_install.inspect_installed_catalog(expected_snap, env_c).condition == "matching"

    def _managed_state(op_env: dict[str, str]) -> dict[str, object]:
        scope = settings.global_dir(op_env)
        return {
            "skills": _snapshot_tree(skill_install.installed_catalog_dir(op_env)),
            "profiles": _snapshot_tree(skill_install.installed_profiles_dir(op_env)),
            "license": _snapshot_tree(scope / "LICENSE"),
            "record": _snapshot_tree(skill_install.install_record_path(op_env)),
            "pending": _snapshot_tree(scope / ".skill-catalog.json.incoming"),
            "config": _snapshot_tree(scope / "config.toml"),
        }

    # Case D: Unsafe states (`symlinked_path` and `ambiguous_ownership`) refuse across `doctor`, `doctor --apply`, and `update`.
    env_d, xdg_d, copilot_d, dev_d = _make_op_env("unsafe-link")
    (xdg_d / "git-loopy").mkdir(parents=True)
    cfg_d = xdg_d / "git-loopy" / "config.toml"
    cfg_d.write_text(
        'route_policy = "static"\nenabled_skills = ["tdd", "personal-note"]\n',
        encoding="utf-8",
    )
    skill_install.installed_catalog_dir(env_d).symlink_to(dev_d, target_is_directory=True)
    managed_d_before = _managed_state(env_d)
    dev_d_before = _snapshot_tree(dev_d)
    copilot_d_before = _snapshot_tree(copilot_d)

    for cmd_args in (("doctor",), ("doctor", "--apply"), ("update",)):
        res_unsafe = _cli(exe, env_d, *cmd_args)
        assert res_unsafe.returncode == 1
        combined = res_unsafe.stdout + res_unsafe.stderr
        assert "symlinked_path" in combined
        assert "Unlink or move" in combined
        assert _managed_state(env_d) == managed_d_before
        assert _snapshot_tree(dev_d) == dev_d_before
        assert _snapshot_tree(copilot_d) == copilot_d_before

    env_ambig, xdg_ambig, copilot_ambig, _ = _make_op_env("unsafe-ambig")
    unowned_dir = skill_install.installed_catalog_dir(env_ambig) / "unowned-work"
    unowned_dir.mkdir(parents=True)
    (unowned_dir / "SKILL.md").write_text("developer work\n", encoding="utf-8")
    (xdg_ambig / "git-loopy" / "config.toml").write_text(
        'route_policy = "static"\nenabled_skills = ["tdd", "personal-note"]\n',
        encoding="utf-8",
    )
    managed_ambig_before = _managed_state(env_ambig)
    copilot_ambig_before = _snapshot_tree(copilot_ambig)

    for cmd_args in (("doctor",), ("doctor", "--apply"), ("update",)):
        res_ambig = _cli(exe, env_ambig, *cmd_args)
        assert res_ambig.returncode == 1
        combined = res_ambig.stdout + res_ambig.stderr
        assert "ambiguous_ownership" in combined
        assert "Inspect" in combined
        assert _managed_state(env_ambig) == managed_ambig_before
        assert _snapshot_tree(copilot_ambig) == copilot_ambig_before

    # Case E (final step): Corrupt and remove `_catalog_snapshot` inside the disposable installed Runner.
    # Refuses `doctor`, `doctor --apply`, and `update` without network retry, policy prune, or overwrite!
    snap_manifests = list(tool_dir.rglob("_catalog_snapshot/snapshot.json"))
    assert len(snap_manifests) == 1
    installed_snap_root = snap_manifests[0].parent

    (installed_snap_root / "skills" / "tdd" / "SKILL.md").write_text(
        "corrupted packaged snapshot\n", encoding="utf-8"
    )
    managed_b_valid_before = _managed_state(env_b)
    for cmd_args in (("doctor",), ("doctor", "--apply"), ("update",)):
        res_corrupt = _cli(exe, env_b, *cmd_args)
        assert res_corrupt.returncode == 1
        combined = res_corrupt.stdout + res_corrupt.stderr
        assert "packaged Catalog snapshot is invalid or corrupt" in combined
        assert "build and install git-loopy from a verified Release build" in combined
        if cmd_args[0] == "doctor":
            assert f"observed local catalog: {expected_snap.revision}" in combined
        assert _managed_state(env_b) == managed_b_valid_before
        assert _snapshot_tree(global_cfg_b) == cfg_b_before
        assert _snapshot_tree(copilot_b) == copilot_b_before

    # Delete `_catalog_snapshot` completely as well -> still fails closed with guidance, zero fallback.
    shutil.rmtree(installed_snap_root)
    for cmd_args in (("doctor",), ("doctor", "--apply"), ("update",)):
        res_missing_snap = _cli(exe, env_b, *cmd_args)
        assert res_missing_snap.returncode == 1
        combined = res_missing_snap.stdout + res_missing_snap.stderr
        assert "packaged Catalog snapshot is invalid or corrupt" in combined
        assert _managed_state(env_b) == managed_b_valid_before
        assert _snapshot_tree(global_cfg_b) == cfg_b_before

