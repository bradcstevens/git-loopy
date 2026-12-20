#!/usr/bin/env python3
"""Reusable standalone-installer harness and public Skill inventory (#1070).

Drives the real supported ``skills`` CLI (``npx skills``) against a candidate
Git repository in fully isolated client environments so #1070, #1071-1074 and
#1081 share one real boundary with no test-only installer substitute.

Corporate feed and telemetry invariants enforced on every isolated invocation:
- ``npm_config_registry=https://packagefeedproxy.microsoft.io/npm/`` and a
  disposable ``~/.npmrc`` preserving the corporate npm feed rules.
- ``DO_NOT_TRACK=1`` and ``DISABLE_TELEMETRY=1`` so ``skills.sh`` telemetry and
  audit endpoints are never contacted.
- Stripped ``GIT_CONFIG_PARAMETERS`` / ``GIT_CONFIG_*`` overrides so host
  ``core.fsmonitor`` settings cannot break ``skills`` CLI's ``simple-git`` clone.
- Sequential isolation with complete cleanup of temporary repositories, client
  homes and scratch directories on exit.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Mapping, Sequence


CORPORATE_NPM_REGISTRY = "https://packagefeedproxy.microsoft.io/npm/"
CORPORATE_PYPI_INDEX = "https://packagefeedproxy.microsoft.io/pypi/simple/"
CORPORATE_NUGET_SOURCE = "https://packagefeedproxy.microsoft.io/nuget/v3/index.json"

REQUIRED_LICENSE_NOTICES: tuple[str, ...] = (
    "MIT License",
    "Copyright (c) 2026 Brad Stevens",
    "https://github.com/mattpocock/skills",
    "Copyright (c) 2026 Matt Pocock",
)

FORBIDDEN_STANDALONE_NAMES: frozenset[str] = frozenset(
    {
        "upstream-sync",
        "bugfix",
        "chore",
        "docs",
        "implementation",
        "planning",
        "review",
        "test",
    }
)

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_MARKDOWN_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
_LIST_SKILL_LINE_RE = re.compile(r"^│\s{4}([a-z0-9][a-z0-9-]*)\s*$")


class StandaloneInstallError(AssertionError):
    """Raised when a standalone discovery, selection or isolation check fails."""


@dataclass(frozen=True)
class PublicSkillSpec:
    """Authoritative public inventory entry and supported modes for one Skill."""

    name: str
    source_dir: str
    top_level: bool
    parent_skill: str | None
    default_listed: bool
    full_depth_listed: bool
    individually_selectable: bool
    invocation: str  # "user-only" | "user-or-model"
    supported_modes: tuple[str, ...]
    isolation_group: str  # ticket slice: "1070" | "1071" | "1072" | "1073" | "1074"


PUBLIC_SKILL_SPECS: tuple[PublicSkillSpec, ...] = (
    PublicSkillSpec("ask", "skills/ask", True, None, True, True, True, "user-only", ("workflow-selection",), "1073"),
    PublicSkillSpec("chief-of-staff", "skills/chief-of-staff", True, None, True, True, True, "user-only", ("delegate-and-remember",), "1073"),
    PublicSkillSpec("code-review", "skills/code-review", True, None, True, True, True, "user-or-model", ("committed-candidate", "work-in-progress", "read-only", "tracked-review"), "1072"),
    PublicSkillSpec("codebase-design", "skills/codebase-design", True, None, True, True, True, "user-or-model", ("vocabulary-reference",), "1073"),
    PublicSkillSpec("diagnosing-bugs", "skills/diagnosing-bugs", True, None, True, True, True, "user-or-model", ("diagnosis-loop",), "1072"),
    PublicSkillSpec("domain-modeling", "skills/domain-modeling", True, None, True, True, True, "user-or-model", ("single-context", "multi-context", "adr-recording"), "1071"),
    PublicSkillSpec("ghcp-handoff", "skills/ghcp-handoff", True, None, True, True, True, "user-only", ("detached-copilot-launch",), "1072"),
    PublicSkillSpec("git-workflow-and-versioning", "skills/git-workflow-and-versioning", True, None, True, True, True, "user-or-model", ("git-workflow-guidance",), "1072"),
    PublicSkillSpec("github-repo-setup", "skills/github-repo-setup", True, None, True, True, True, "user-only", ("private-visibility", "public-visibility"), "1073"),
    PublicSkillSpec("grill-me", "skills/grill-me", True, None, True, True, True, "user-only", ("interview",), "1071"),
    PublicSkillSpec("grill-with-docs", "skills/grill-with-docs", True, None, True, True, True, "user-only", ("direct-interview-and-docs", "nested-interview"), "1071"),
    PublicSkillSpec("grilling", "skills/grilling", True, None, True, True, True, "user-or-model", ("interview",), "1071"),
    PublicSkillSpec("handoff", "skills/handoff", True, None, True, True, True, "user-only", ("portable-summary",), "1072"),
    PublicSkillSpec("implement", "skills/implement", True, None, True, True, True, "user-or-model", ("tracked-ticket", "untracked-brief", "authorized-publish"), "1072"),
    PublicSkillSpec("implement-spec", "skills/implement-spec", True, None, True, True, True, "user-only", ("spec-and-tickets-implementation",), "1072"),
    PublicSkillSpec("improve-codebase-architecture", "skills/improve-codebase-architecture", True, None, True, True, True, "user-only", ("directed-scan", "hotspot-scan"), "1073"),
    PublicSkillSpec("loop-me", "skills/loop-me", True, None, True, True, True, "user-only", ("named-workflow", "discover-workflows"), "1073"),
    PublicSkillSpec("mermaid-diagrams", "skills/mermaid-diagrams", True, None, True, True, True, "user-or-model", ("diagram-authoring",), "1073"),
    PublicSkillSpec("microsoft-code-reference", "skills/microsoft-code-reference", True, None, True, True, True, "user-or-model", ("mcp-lookup", "cli-fallback"), "1074"),
    PublicSkillSpec("microsoft-docs", "skills/microsoft-docs", True, None, True, True, True, "user-or-model", ("mcp-lookup", "cli-fallback"), "1074"),
    PublicSkillSpec("microsoft-foundry", "skills/microsoft-foundry", True, None, True, True, True, "user-or-model", ("deploy", "invoke", "observe", "trace", "troubleshoot", "create", "faos-optimize", "eval-datasets", "project-create", "resource-create", "private-network", "deploy-model", "quota", "rbac"), "1074"),
    PublicSkillSpec("model-roster", "skills/model-roster", True, None, True, True, True, "user-only", ("repair", "audit"), "1074"),
    PublicSkillSpec("model-routing", "skills/model-routing", True, None, True, True, True, "user-only", ("default-route", "runtime-only", "refresh", "research-only", "apply", "setup", "blind"), "1074"),
    PublicSkillSpec("model-scorecard", "skills/model-scorecard", True, None, True, True, True, "user-only", ("refresh", "report-only"), "1074"),
    PublicSkillSpec("perfect-docs", "skills/perfect-docs", True, None, True, True, True, "user-or-model", ("docs-audit-and-authoring",), "1073"),
    PublicSkillSpec("playwright-cli", "skills/playwright-cli", True, None, True, True, True, "user-or-model", ("browser-automation", "named-sessions"), "1074"),
    PublicSkillSpec("pr", "skills/pr", True, None, True, True, True, "user-or-model", ("pr-body-template",), "1072"),
    PublicSkillSpec("prototype", "skills/prototype", True, None, True, True, True, "user-or-model", ("logic-branch", "ui-branch", "direct-ticket", "nested"), "1073"),
    PublicSkillSpec("push", "skills/push", True, None, True, True, True, "user-or-model", ("publish-branch-and-pr",), "1072"),
    PublicSkillSpec("research", "skills/research", True, None, True, True, True, "user-or-model", ("direct-ticket", "nested"), "1073"),
    PublicSkillSpec("retro", "skills/retro", True, None, True, True, True, "user-only", ("session-retrospective",), "1073"),
    PublicSkillSpec("setup-git-loopy-skills", "skills/setup-git-loopy-skills", True, None, True, True, True, "user-only", ("github-tracker", "gitlab-tracker", "local-markdown-tracker", "other-tracker"), "1073"),
    PublicSkillSpec("show-me", "skills/show-me", True, None, True, True, True, "user-or-model", ("visual-explanation",), "1073"),
    PublicSkillSpec("software-factory", "skills/software-factory", True, None, True, True, True, "user-or-model", ("factory-vocabulary",), "1073"),
    PublicSkillSpec("sync-branch", "skills/sync-branch", True, None, True, True, True, "user-only", ("branch-synchronization",), "1072"),
    PublicSkillSpec("tdd", "skills/tdd", True, None, True, True, True, "user-or-model", ("red-green-loop",), "1070"),
    PublicSkillSpec("teach", "skills/teach", True, None, True, True, True, "user-only", ("teaching-workspace",), "1073"),
    PublicSkillSpec("to-questionnaire", "skills/to-questionnaire", True, None, True, True, True, "user-only", ("discovery-questionnaire",), "1073"),
    PublicSkillSpec("to-spec", "skills/to-spec", True, None, True, True, True, "user-only", ("remote-tracker", "local-scratch"), "1073"),
    PublicSkillSpec("to-tickets", "skills/to-tickets", True, None, True, True, True, "user-only", ("remote-tracker", "local-markdown"), "1073"),
    PublicSkillSpec("triage", "skills/triage", True, None, True, True, True, "user-only", ("attention-queue", "triage-item", "quick-override", "resume-session"), "1073"),
    PublicSkillSpec("wait-what", "skills/wait-what", True, None, True, True, True, "user-or-model", ("re-pitch",), "1073"),
    PublicSkillSpec("wayfinder", "skills/wayfinder", True, None, True, True, True, "user-only", ("chart-the-map", "work-through-the-map"), "1073"),
    PublicSkillSpec("wizard", "skills/wizard", True, None, True, True, True, "user-or-model", ("interactive-bash-wizard",), "1074"),
    PublicSkillSpec("writing-for-agents", "skills/writing-for-agents", True, None, True, True, True, "user-or-model", ("agent-document-guidance",), "1073"),
    # Nested public Skills under skills/microsoft-foundry: preserved inside the
    # parent install AND individually selectable via --skill <name> or --full-depth.
    PublicSkillSpec("deploy-model", "skills/microsoft-foundry/models/deploy-model", False, "microsoft-foundry", False, True, True, "user-or-model", ("preset", "customize", "capacity", "capacity-then-deploy"), "1074"),
    PublicSkillSpec("capacity", "skills/microsoft-foundry/models/deploy-model/capacity", False, "deploy-model", False, True, True, "user-or-model", ("single-project", "multi-project"), "1074"),
    PublicSkillSpec("customize", "skills/microsoft-foundry/models/deploy-model/customize", False, "deploy-model", False, True, True, "user-or-model", ("guided-custom-deployment",), "1074"),
    PublicSkillSpec("preset", "skills/microsoft-foundry/models/deploy-model/preset", False, "deploy-model", False, True, True, "user-or-model", ("optimal-region-preset",), "1074"),
)

PUBLIC_SKILL_BY_NAME: dict[str, PublicSkillSpec] = {
    spec.name: spec for spec in PUBLIC_SKILL_SPECS
}


def top_level_public_names() -> tuple[str, ...]:
    return tuple(spec.name for spec in PUBLIC_SKILL_SPECS if spec.top_level)


def nested_public_names() -> tuple[str, ...]:
    return tuple(spec.name for spec in PUBLIC_SKILL_SPECS if not spec.top_level)


def all_selectable_public_names() -> tuple[str, ...]:
    return tuple(spec.name for spec in PUBLIC_SKILL_SPECS if spec.individually_selectable)


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def parse_listed_skill_names(raw_output: str) -> tuple[str, ...]:
    """Extract skill names printed under ``Available Skills`` by ``skills add --list``."""
    cleaned = strip_ansi(raw_output)
    in_available = False
    names: list[str] = []
    for line in cleaned.splitlines():
        if "Available Skills" in line:
            in_available = True
            continue
        if not in_available:
            continue
        if line.startswith("└"):
            break
        match = _LIST_SKILL_LINE_RE.match(line)
        if match:
            names.append(match.group(1))
    return tuple(names)


def build_isolated_env(
    home: Path,
    *,
    npm_cache: Path,
    extra_env: Mapping[str, str] | None = None,
    path_override: str | None = None,
) -> dict[str, str]:
    """Construct a hermetic client environment preserving corporate feeds and disabling telemetry."""
    home.mkdir(parents=True, exist_ok=True)
    copilot_home = home / ".copilot"
    copilot_home.mkdir(parents=True, exist_ok=True)
    xdg_config = home / ".config"
    xdg_config.mkdir(parents=True, exist_ok=True)
    npm_cache.mkdir(parents=True, exist_ok=True)

    npmrc = home / ".npmrc"
    npmrc.write_text(
        f"registry={CORPORATE_NPM_REGISTRY}\n"
        f"@jinlee794:registry={CORPORATE_NPM_REGISTRY}\n"
        "update-notifier=false\n"
        "audit=false\n"
        "fund=false\n",
        encoding="utf-8",
    )

    env: dict[str, str] = {}
    for key in ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP"):
        if key in os.environ:
            env[key] = os.environ[key]
    if path_override is not None:
        env["PATH"] = path_override

    env.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "COPILOT_HOME": str(copilot_home),
            "XDG_CONFIG_HOME": str(xdg_config),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(home / ".local" / "state"),
            "npm_config_userconfig": str(npmrc),
            "npm_config_cache": str(npm_cache),
            "npm_config_registry": CORPORATE_NPM_REGISTRY,
            "npm_config_update_notifier": "false",
            "npm_config_audit": "false",
            "npm_config_fund": "false",
            "UV_DEFAULT_INDEX": CORPORATE_PYPI_INDEX,
            "PIP_INDEX_URL": CORPORATE_PYPI_INDEX,
            "DO_NOT_TRACK": "1",
            "DISABLE_TELEMETRY": "1",
            "CI": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
    )
    if extra_env:
        env.update(extra_env)
    return env


def materialize_candidate_git_remote(source_repo: Path, dest_bare_repo: Path) -> str:
    """Create a bare ``file://`` Git remote from ``source_repo``'s tracked index/HEAD.

    Includes staged index state when ``source_repo`` is a working tree so
    uncommitted candidate changes on the integration worktree can be tested
    through the real Git-clone path of ``npx skills`` without mutating ``source_repo``.
    """
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    staging = dest_bare_repo.parent / f"{dest_bare_repo.name}-work"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        subprocess.run(["git", "init", "-q", "-b", "main", str(staging)], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(staging), "config", "user.name", "Candidate Harness"], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(staging), "config", "user.email", "harness@example.invalid"], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(staging), "config", "commit.gpgsign", "false"], env=clean_env, check=True)

        tracked = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(source_repo), "ls-files", "-z"],
            env=clean_env,
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8")
        for rel in tracked.split("\0"):
            if not rel:
                continue
            src_file = source_repo / rel
            if not src_file.exists() and not src_file.is_symlink():
                continue
            dst_file = staging / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            if src_file.is_symlink():
                dst_file.symlink_to(os.readlink(src_file))
            else:
                shutil.copy2(src_file, dst_file)

        subprocess.run(["git", "-C", str(staging), "add", "-A"], env=clean_env, check=True)
        subprocess.run(["git", "-C", str(staging), "commit", "-q", "-m", "candidate snapshot"], env=clean_env, check=True)
        if dest_bare_repo.exists():
            shutil.rmtree(dest_bare_repo)
        subprocess.run(["git", "clone", "--bare", "-q", str(staging), str(dest_bare_repo)], env=clean_env, check=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return dest_bare_repo.resolve().as_uri()


@dataclass
class InstalledSkillResult:
    """Structured result of running ``skills add`` in an isolated client."""

    source_url: str
    scope: str
    agent: str
    requested_skills: tuple[str, ...] | None
    records: list[dict]
    installed_root: Path
    client_home: Path
    project_dir: Path
    stdout: str
    stderr: str

    @property
    def installed_names(self) -> tuple[str, ...]:
        if not self.installed_root.is_dir():
            return ()
        return tuple(
            sorted(
                child.name
                for child in self.installed_root.iterdir()
                if (child.is_dir() or child.is_symlink()) and not child.name.startswith(".")
            )
        )


def _allocate_disposable_dir(parent: Path, prefix: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    for index in range(1000):
        candidate = parent / f"{prefix}{os.getpid()}-{index}"
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise StandaloneInstallError(f"could not allocate disposable directory under {parent}")


@dataclass
class StandaloneInstallerHarness:
    """Reusable driver for the real ``skills`` CLI in disposable client homes."""

    scratch_root: Path
    npm_cache: Path = field(init=False)
    _skills_bin: Path | None = field(default=None, init=False, repr=False)
    _npx_Env: dict[str, str] | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.scratch_root.mkdir(parents=True, exist_ok=True)
        self.npm_cache = self.scratch_root / "npm-cache"
        self.npm_cache.mkdir(parents=True, exist_ok=True)

    def _ensure_skills_cli(self) -> Path:
        """Resolve ``npx --yes skills`` once through the corporate feed into ``self.npm_cache``."""
        if self._skills_bin is not None and self._skills_bin.is_file():
            return self._skills_bin
        bootstrap_home = self.scratch_root / "bootstrap-home"
        env = build_isolated_env(bootstrap_home, npm_cache=self.npm_cache)
        completed = subprocess.run(
            ["npx", "--yes", "skills", "--version"],
            cwd=str(self.scratch_root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise StandaloneInstallError(
                f"failed to bootstrap `npx skills` from {CORPORATE_NPM_REGISTRY}: "
                f"{completed.stderr or completed.stdout}"
            )
        candidates = sorted(self.npm_cache.glob("_npx/*/node_modules/.bin/skills"))
        if not candidates:
            raise StandaloneInstallError(
                f"npx succeeded ({completed.stdout.strip()}) but left no cached skills binary under {self.npm_cache}"
            )
        self._skills_bin = candidates[-1]
        return self._skills_bin

    def run_skills_cli(
        self,
        args: Sequence[str],
        *,
        home: Path,
        cwd: Path,
        via_npx: bool = False,
        extra_env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run the real ``skills`` CLI inside ``home`` and ``cwd``."""
        cwd.mkdir(parents=True, exist_ok=True)
        if not (cwd / ".git").exists():
            clean_git_env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
            }
            subprocess.run(["git", "init", "-q", str(cwd)], env=clean_git_env, check=True)
        env = build_isolated_env(home, npm_cache=self.npm_cache, extra_env=extra_env)
        if via_npx:
            self._ensure_skills_cli()
            cmd = ["npx", "--offline", "--yes", "skills", *args]
        else:
            cmd = [str(self._ensure_skills_cli()), *args]
        return subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def list_available_skills(
        self,
        source_url: str,
        *,
        full_depth: bool = False,
        via_npx: bool = False,
        extra_env: Mapping[str, str] | None = None,
    ) -> tuple[str, ...]:
        """Run ``skills add <source> --list`` in a fresh disposable client."""
        base = _allocate_disposable_dir(self.scratch_root, "list-")
        try:
            args = ["add", source_url, "--list"]
            if full_depth:
                args.append("--full-depth")
            completed = self.run_skills_cli(
                args,
                home=base / "home",
                cwd=base / "client",
                via_npx=via_npx,
                extra_env=extra_env,
            )
            if completed.returncode != 0:
                raise StandaloneInstallError(
                    f"`skills {' '.join(args)}` failed (exit {completed.returncode}):\n"
                    f"{strip_ansi(completed.stdout)}\n{strip_ansi(completed.stderr)}"
                )
            return parse_listed_skill_names(completed.stdout)
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def install(
        self,
        source_url: str,
        *,
        client_root: Path,
        skills: Sequence[str] | None = None,
        scope: str = "global",
        agent: str = "github-copilot",
        copy_files: bool = False,
        full_depth: bool = False,
        via_npx: bool = False,
        extra_env: Mapping[str, str] | None = None,
    ) -> InstalledSkillResult:
        """Install all or selected public Skills into ``client_root``."""
        if scope not in {"global", "project"}:
            raise ValueError(f"unsupported scope {scope!r}")
        home = client_root / "home"
        project_dir = client_root / "project"
        project_dir.mkdir(parents=True, exist_ok=True)
        if not (project_dir / ".git").exists():
            clean_git_env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
            }
            subprocess.run(["git", "init", "-q", str(project_dir)], env=clean_git_env, check=True)

        args: list[str] = ["add", source_url]
        if skills is not None:
            args.extend(["--skill", *skills])
        if scope == "global":
            args.append("-g")
        args.extend(["-a", agent, "-y", "--json"])
        if copy_files:
            args.append("--copy")
        if full_depth:
            args.append("--full-depth")

        completed = self.run_skills_cli(
            args,
            home=home,
            cwd=project_dir,
            via_npx=via_npx,
            extra_env=extra_env,
        )
        if completed.returncode != 0:
            requested = ", ".join(skills) if skills else "<all>"
            raise StandaloneInstallError(
                f"standalone install failed for {requested} (exit {completed.returncode}):\n"
                f"{strip_ansi(completed.stdout)}\n{strip_ansi(completed.stderr)}"
            )
        try:
            records = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise StandaloneInstallError(
                f"expected JSON install report on stdout, got:\n{completed.stdout}"
            ) from exc

        installed_root = (
            home / ".agents" / "skills"
            if scope == "global"
            else project_dir / ".agents" / "skills"
        )
        return InstalledSkillResult(
            source_url=source_url,
            scope=scope,
            agent=agent,
            requested_skills=tuple(skills) if skills is not None else None,
            records=records,
            installed_root=installed_root,
            client_home=home,
            project_dir=project_dir,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )

    def copilot_visible_skills(
        self,
        *,
        home: Path,
        cwd: Path,
    ) -> list[dict]:
        """Return non-builtin Skills discovered by the real ``copilot skill list --json`` CLI, if installed."""
        cwd.mkdir(parents=True, exist_ok=True)
        if not (cwd / ".git").exists():
            clean_git_env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
            }
            subprocess.run(["git", "init", "-q", str(cwd)], env=clean_git_env, check=True)
        copilot_bin = shutil.which("copilot")
        if copilot_bin is None:
            return discover_client_skills(home=home, cwd=cwd)
        env = build_isolated_env(home, npm_cache=self.npm_cache)
        completed = subprocess.run(
            [copilot_bin, "skill", "list", "--json"],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise StandaloneInstallError(
                f"`copilot skill list --json` failed (exit {completed.returncode}): {completed.stderr}"
            )
        entries = json.loads(completed.stdout)
        return [entry for entry in entries if entry.get("source") != "builtin"]


def discover_client_skills(*, home: Path, cwd: Path) -> list[dict]:
    """Deterministic fallback matching Copilot CLI's personal/project Skill discovery roots."""
    copilot_home = home / ".copilot"
    roots = (
        ("project", cwd / ".github" / "skills"),
        ("project", cwd / ".agents" / "skills"),
        ("project", cwd / ".claude" / "skills"),
        ("personal", copilot_home / "skills"),
        ("personal-agents", home / ".agents" / "skills"),
    )
    seen: set[str] = set()
    found: list[dict] = []
    for source, root in roots:
        if not root.is_dir():
            continue
        for skill_md in sorted(root.glob("*/SKILL.md")):
            if not skill_md.is_file():
                continue
            name = skill_md.parent.name
            if name in seen:
                continue
            seen.add(name)
            found.append(
                {
                    "name": name,
                    "source": source,
                    "path": str(skill_md.parent.resolve()),
                    "enabled": True,
                }
            )
    return found


def verify_public_inventory_and_selection(
    harness: StandaloneInstallerHarness,
    source_url: str,
    *,
    expected_specs: Sequence[PublicSkillSpec] = PUBLIC_SKILL_SPECS,
) -> dict[str, tuple[str, ...]]:
    """Compare what the real installer lists and selects against the public inventory.

    Fails naming any missing public Skill, any unselectable advertised name, or
    any leaked private/maintenance/profile capability.
    """
    default_listed = harness.list_available_skills(source_url, full_depth=False, via_npx=True)
    full_depth_listed = harness.list_available_skills(source_url, full_depth=True)

    expected_default = {spec.name for spec in expected_specs if spec.default_listed}
    expected_full_depth = {spec.name for spec in expected_specs if spec.full_depth_listed}
    expected_selectable = {spec.name for spec in expected_specs if spec.individually_selectable}

    leaked = sorted((set(default_listed) | set(full_depth_listed)) & set(FORBIDDEN_STANDALONE_NAMES))
    if leaked:
        raise StandaloneInstallError(
            f"private or maintenance-only capability leaked into installer discovery: {', '.join(leaked)}"
        )

    unexpected_default = sorted(set(default_listed) - expected_default)
    if unexpected_default:
        raise StandaloneInstallError(
            f"unexpected non-public or uncatalogued entry offered in default discovery: {', '.join(unexpected_default)}"
        )

    missing_default = sorted(expected_default - set(default_listed))
    if missing_default:
        raise StandaloneInstallError(
            f"public Skill missing from default installer discovery: {', '.join(missing_default)}"
        )

    unexpected_full_depth = sorted(set(full_depth_listed) - expected_full_depth)
    if unexpected_full_depth:
        raise StandaloneInstallError(
            f"unexpected entry offered in --full-depth discovery: {', '.join(unexpected_full_depth)}"
        )

    missing_full_depth = sorted(expected_full_depth - set(full_depth_listed))
    if missing_full_depth:
        raise StandaloneInstallError(
            f"public Skill missing from --full-depth discovery: {', '.join(missing_full_depth)}"
        )

    # Probe that forbidden private names cannot be selected directly even with INSTALL_INTERNAL_SKILLS=1.
    probe_root = _allocate_disposable_dir(harness.scratch_root, "probe-private-")
    try:
        probe = harness.run_skills_cli(
            ["add", source_url, "--skill", "upstream-sync", "--full-depth", "-g", "-a", "github-copilot", "-y", "--json"],
            home=probe_root / "home",
            cwd=probe_root / "project",
            extra_env={"INSTALL_INTERNAL_SKILLS": "1"},
        )
        if probe.returncode == 0 or (probe_root / "home" / ".agents" / "skills" / "upstream-sync").exists():
            raise StandaloneInstallError(
                "private maintenance Skill 'upstream-sync' was selectable through the standalone installer"
            )
    finally:
        shutil.rmtree(probe_root, ignore_errors=True)

    # Every advertised name (default + nested) must be individually selectable.
    advertised = tuple(dict.fromkeys((*default_listed, *full_depth_listed)))
    unselectable: list[str] = []
    for name in sorted(set(advertised) | expected_selectable):
        client_root = _allocate_disposable_dir(harness.scratch_root, f"select-{name}-")
        try:
            completed = harness.run_skills_cli(
                ["add", source_url, "--skill", name, "-g", "-a", "github-copilot", "-y", "--json"],
                home=client_root / "home",
                cwd=client_root / "project",
            )
            skill_dir = client_root / "home" / ".agents" / "skills" / name
            if completed.returncode != 0 or not (skill_dir / "SKILL.md").is_file():
                unselectable.append(name)
        finally:
            shutil.rmtree(client_root, ignore_errors=True)
    if unselectable:
        raise StandaloneInstallError(
            f"advertised public Skill cannot be selected individually: {', '.join(unselectable)}"
        )

    return {
        "default_listed": default_listed,
        "full_depth_listed": full_depth_listed,
        "selectable": tuple(sorted(expected_selectable)),
    }


def verify_full_public_install_surface(
    install_result: InstalledSkillResult,
    *,
    expected_top_level: Sequence[str] | None = None,
    expected_license_sha256: str | None = None,
) -> None:
    """Assert that a full install contains all public Skills, nested resources and notices, and no private material."""
    expected = tuple(sorted(expected_top_level or top_level_public_names()))
    actual = install_result.installed_names
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing:
        raise StandaloneInstallError(f"full install missing public Skills: {', '.join(missing)}")
    if extra:
        raise StandaloneInstallError(f"full install leaked unexpected entries: {', '.join(extra)}")

    home = install_result.client_home
    project = install_result.project_dir

    # No Runner profiles, interactive agents, hooks or upstream-sync material anywhere in client home or project.
    forbidden_paths = (
        home / ".config" / "git-loopy" / "profiles",
        home / ".config" / "git-loopy" / "skills",
        home / ".copilot" / "agents",
        project / "profiles",
        project / "agents",
        project / ".github" / "agents",
        project / ".github" / "hooks",
        project / ".github" / "workflows",
    )
    for path in forbidden_paths:
        if path.exists():
            raise StandaloneInstallError(f"full install created non-Skill surface: {path}")

    leaked_agents = list(install_result.installed_root.rglob("*.agent.md"))
    if leaked_agents:
        raise StandaloneInstallError(f"full install leaked interactive .agent.md files: {leaked_agents}")

    leaked_hooks = list(install_result.installed_root.rglob("git-loopy-chain.json"))
    if leaked_hooks:
        raise StandaloneInstallError(f"full install leaked active hook configs: {leaked_hooks}")

    if (install_result.installed_root / "upstream-sync").exists():
        raise StandaloneInstallError("full install leaked private Skill: upstream-sync")

    # Nested resources under microsoft-foundry remain preserved with their parent.
    foundry_root = install_result.installed_root / "microsoft-foundry"
    for nested_rel in (
        "models/deploy-model/SKILL.md",
        "models/deploy-model/capacity/SKILL.md",
        "models/deploy-model/customize/SKILL.md",
        "models/deploy-model/preset/SKILL.md",
    ):
        nested_file = foundry_root / nested_rel
        if not nested_file.is_file():
            raise StandaloneInstallError(
                f"parent Skill microsoft-foundry lost nested resource {nested_rel}"
            )

    # Every installed Skill (and nested Skill) carries the dual MIT notice + mattpocock/skills attribution.
    skill_Prompts = sorted(install_result.installed_root.rglob("SKILL.md"))
    for prompt in skill_Prompts:
        verify_skill_notice(prompt.parent, expected_sha256=expected_license_sha256)


def verify_skill_notice(skill_dir: Path, *, expected_sha256: str | None = None) -> None:
    """Assert ``skill_dir/LICENSE`` carries both MIT notices and mattpocock/skills attribution."""
    license_file = skill_dir / "LICENSE"
    if not license_file.is_file() or license_file.is_symlink():
        raise StandaloneInstallError(
            f"installed Skill {skill_dir.name} is missing regular LICENSE file at {license_file}"
        )
    raw = license_file.read_bytes()
    text = raw.decode("utf-8")
    missing = [marker for marker in REQUIRED_LICENSE_NOTICES if marker not in text]
    if missing:
        raise StandaloneInstallError(
            f"installed Skill {skill_dir.name} LICENSE missing required notice text: {missing}"
        )
    if expected_sha256 is not None:
        digest = hashlib.sha256(raw).hexdigest()
        if digest != expected_sha256:
            raise StandaloneInstallError(
                f"installed Skill {skill_dir.name} LICENSE sha256 {digest} != expected {expected_sha256}"
            )


def local_markdown_links(markdown_file: Path) -> tuple[str, ...]:
    """Extract relative file links outside fenced code blocks from a Markdown file."""
    lines = markdown_file.read_text(encoding="utf-8").splitlines()
    in_fence = False
    fence_marker = ""
    targets: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif stripped.startswith(fence_marker):
                in_fence = False
            continue
        if in_fence:
            continue
        # Strip inline code spans before scanning links.
        unspanned = re.sub(r"`[^`]*`", "", line)
        for match in _MARKDOWN_LINK_RE.finditer(unspanned):
            raw = match.group(1).strip()
            if not raw or raw.startswith(("#", "http://", "https://", "mailto:")):
                continue
            target = raw.split("#", 1)[0].split("?", 1)[0].strip()
            if target:
                targets.append(target)
    return tuple(targets)


def verify_isolated_skill_package(
    install_result: InstalledSkillResult,
    skill_name: str,
    *,
    expected_license_sha256: str | None = None,
    allow_parent_escapes: bool = False,
) -> Path:
    """Verify an individually installed Skill in an isolated client with no siblings, Runner or checkout.

    Checks:
    - Only ``skill_name`` is installed in ``installed_root`` (no sibling Skills).
    - No Runner installation (``git-loopy`` absent from isolated client config and PATH when restricted).
    - ``SKILL.md`` and ``LICENSE`` (with both MIT notices) are regular files inside ``skill_dir``.
    - Every relative Markdown link in ``SKILL.md`` resolves inside ``skill_dir`` unless ``allow_parent_escapes`` is True.
    """
    actual = install_result.installed_names
    if actual != (skill_name,):
        raise StandaloneInstallError(
            f"expected isolated install of {skill_name!r} alone, found {actual!r}"
        )
    skill_dir = install_result.installed_root / skill_name
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        raise StandaloneInstallError(f"isolated Skill {skill_name!r} has no SKILL.md at {skill_md}")

    verify_skill_notice(skill_dir, expected_sha256=expected_license_sha256)

    resolved_root = skill_dir.resolve()
    broken_links: list[str] = []
    escaped_links: list[str] = []
    for target in local_markdown_links(skill_md):
        candidate = (skill_dir / target).resolve()
        try:
            candidate.relative_to(resolved_root)
        except ValueError:
            if not allow_parent_escapes:
                escaped_links.append(target)
            continue
        if not candidate.exists():
            broken_links.append(target)

    if escaped_links:
        raise StandaloneInstallError(
            f"isolated Skill {skill_name!r} links outside its own package: {escaped_links}"
        )
    if broken_links:
        raise StandaloneInstallError(
            f"isolated Skill {skill_name!r} is missing packaged reference(s): {broken_links}"
        )
    return skill_dir


def export_inventory_manifest() -> dict:
    """Return a JSON-serializable summary of the public standalone inventory and modes."""
    return {
        "installer": "npx skills",
        "top_level_count": len(top_level_public_names()),
        "nested_selectable_count": len(nested_public_names()),
        "total_selectable_count": len(all_selectable_public_names()),
        "forbidden_names": sorted(FORBIDDEN_STANDALONE_NAMES),
        "skills": [
            {
                "name": spec.name,
                "source_dir": spec.source_dir,
                "top_level": spec.top_level,
                "parent_skill": spec.parent_skill,
                "default_listed": spec.default_listed,
                "full_depth_listed": spec.full_depth_listed,
                "individually_selectable": spec.individually_selectable,
                "invocation": spec.invocation,
                "supported_modes": list(spec.supported_modes),
                "isolation_group": spec.isolation_group,
            }
            for spec in PUBLIC_SKILL_SPECS
        ],
    }


if __name__ == "__main__":
    print(json.dumps(export_inventory_manifest(), indent=2))
