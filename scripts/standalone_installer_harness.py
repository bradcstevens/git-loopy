#!/usr/bin/env python3
"""Reusable standalone-installer harness and public Skill inventory (#1070).

Drives the real supported ``skills`` CLI (pinned at ``skills@1.10.1`` via ``npx``)
against a candidate Git repository in isolated client environments so #1070,
#1071-1074 and #1081 share one real boundary with no test-only installer substitute.

Feed, provenance and isolation invariants enforced on every invocation:
- Resolves only necessary nonsecret registry, scoped-registry and CA settings
  via strict allowlist and effective ``npm config`` *before* switching ``HOME``
  and ``XDG_CONFIG_HOME`` to disposable directories: never reads or copies host
  ``.npmrc`` auth/config wholesale, strips URL userinfo, refuses disabled TLS,
  and excludes proxy and fallback-feed variables.
- Pins ``skills@1.10.1`` for reproducible gates and disables ``skills.sh``
  telemetry/audit requests via ``DO_NOT_TRACK=1`` and ``DISABLE_TELEMETRY=1``.
- Materializes clean-HEAD candidates with their exact Git commit SHA and tree OID
  intact (never rewriting via ``git add`` or deleting preexisting directories),
  with an explicit ``include_staged=True`` mode for proving staged index changes
  without mutating the source checkout.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Mapping, Sequence
from urllib.parse import urlparse


PINNED_SKILLS_CLI_VERSION = "1.10.1"
PINNED_SKILLS_NPX_PACKAGE = f"skills@{PINNED_SKILLS_CLI_VERSION}"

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


@dataclass(frozen=True)
class HostFeedConfig:
    """Allowlisted nonsecret package-feed and CA configuration resolved before isolating HOME."""

    npmrc_lines: tuple[str, ...] = ()
    passthrough_env: tuple[tuple[str, str], ...] = ()


_SCOPED_REGISTRY_KEY_RE = re.compile(r"^@[a-z0-9][a-z0-9._-]*/?:registry$", re.IGNORECASE)
_SCOPED_REGISTRY_ENV_RE = re.compile(
    r"^npm_config_@[a-z0-9][a-z0-9._-]*[:_]{1,2}registry$",
    re.IGNORECASE,
)

_URL_FEED_ENV_KEYS: tuple[str, ...] = (
    "npm_config_registry",
    "NPM_CONFIG_REGISTRY",
    "UV_DEFAULT_INDEX",
    "PIP_INDEX_URL",
    "NUGET_SOURCE",
)

_CA_PATH_ENV_KEYS: tuple[str, ...] = (
    "npm_config_cafile",
    "NPM_CONFIG_CAFILE",
    "NODE_EXTRA_CA_CERTS",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "PIP_CERT",
)

_FORBIDDEN_TLS_BYPASS_ENV_KEYS: tuple[str, ...] = (
    "NODE_TLS_REJECT_UNAUTHORIZED",
    "npm_config_strict_ssl",
    "NPM_CONFIG_STRICT_SSL",
    "UV_INSECURE_HOST",
    "PIP_TRUSTED_HOST",
    "GIT_SSL_NO_VERIFY",
)

_FORBIDDEN_FALLBACK_FEED_ENV_KEYS: tuple[str, ...] = (
    "UV_EXTRA_INDEX_URL",
    "UV_INDEX",
    "UV_INDEX_URL",
    "PIP_EXTRA_INDEX_URL",
    "PIP_FIND_LINKS",
)


def _validate_nonsecret_feed_url(raw_url: str, *, source: str) -> str:
    """Accept only clean http(s) feed URLs without embedded credentials/userinfo."""
    candidate = raw_url.strip()
    if not candidate or any(ch in candidate for ch in ("\r", "\n", "\x00")):
        raise StandaloneInstallError(f"invalid empty or multiline feed URL in {source}")
    parsed = urlparse(candidate)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise StandaloneInstallError(
            f"feed URL in {source} must be an explicit http(s) URL with hostname, got {raw_url!r}"
        )
    if parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or ""):
        raise StandaloneInstallError(
            f"refusing feed URL with embedded userinfo/credentials in {source}"
        )
    if parsed.query or parsed.fragment:
        raise StandaloneInstallError(
            f"refusing feed URL with query/fragment parameters in {source}"
        )
    return candidate


def _validate_ca_path(raw_path: str, *, source: str) -> str:
    candidate = raw_path.strip()
    if not candidate or any(ch in candidate for ch in ("\r", "\n", "\x00")):
        raise StandaloneInstallError(f"invalid CA path in {source}")
    return str(Path(candidate).expanduser())


def _is_truthy_disabled_tls(key: str, value: str) -> bool:
    lowered = value.strip().lower()
    if key == "NODE_TLS_REJECT_UNAUTHORIZED":
        return lowered in {"0", "false", "no", "off"}
    if key.lower() == "npm_config_strict_ssl":
        return lowered in {"0", "false", "no", "off"}
    if key == "GIT_SSL_NO_VERIFY":
        return lowered in {"1", "true", "yes", "on"}
    # UV_INSECURE_HOST / PIP_TRUSTED_HOST: any non-empty value disables TLS verification for a host.
    return bool(lowered)


def resolve_host_feed_config(
    environ: Mapping[str, str] | None = None,
    *,
    query_npm: bool = True,
) -> HostFeedConfig:
    """Resolve allowlisted nonsecret registry, scoped-registry and CA settings before switching ``HOME``.

    Never reads or copies caller ``.npmrc`` files directly (avoiding auth tokens,
    ``_auth``, ``//host/:_authToken``, proxies, scripts, or arbitrary settings).
    Rejects URL userinfo, disabled TLS verification, and fallback/extra index feeds.
    """
    src_env = os.environ if environ is None else environ

    # Fail closed on disabled TLS or fallback feed env vars in caller input.
    for key in _FORBIDDEN_TLS_BYPASS_ENV_KEYS:
        val = src_env.get(key)
        if val is not None and _is_truthy_disabled_tls(key, val):
            raise StandaloneInstallError(
                f"refusing disabled TLS verification in {key}"
            )
    for key in _FORBIDDEN_FALLBACK_FEED_ENV_KEYS:
        val = src_env.get(key)
        if val is not None and val.strip():
            raise StandaloneInstallError(
                f"refusing fallback/extra package feed variable {key}"
            )

    npm_entries: dict[str, str] = {}

    npm_bin = shutil.which("npm", path=src_env.get("PATH"))
    if query_npm and npm_bin:
        npm_env = dict(src_env)
        npm_env.setdefault("PATH", os.environ.get("PATH", ""))
        completed = subprocess.run(
            [npm_bin, "config", "list", "--json"],
            env=npm_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode == 0:
            try:
                parsed = json.loads(completed.stdout)
            except json.JSONDecodeError:
                parsed = {}
            if isinstance(parsed, dict):
                strict_ssl = parsed.get("strict-ssl")
                if strict_ssl is False or (
                    isinstance(strict_ssl, str) and strict_ssl.strip().lower() in {"0", "false", "no", "off"}
                ):
                    raise StandaloneInstallError(
                        "refusing effective npm config with strict-ssl=false"
                    )
                for key, value in sorted(parsed.items()):
                    if not isinstance(value, str) or not value.strip():
                        continue
                    if key == "registry":
                        npm_entries["registry"] = _validate_nonsecret_feed_url(
                            value, source="effective npm config 'registry'"
                        )
                    elif _SCOPED_REGISTRY_KEY_RE.match(key) and not key.endswith("/:registry"):
                        npm_entries[key] = _validate_nonsecret_feed_url(
                            value, source=f"effective npm config {key!r}"
                        )
                    elif key == "cafile":
                        npm_entries["cafile"] = _validate_ca_path(
                            value, source="effective npm config 'cafile'"
                        )

    # Explicit environment overrides take precedence and work even when query_npm=False.
    env_registry = src_env.get("npm_config_registry") or src_env.get("NPM_CONFIG_REGISTRY")
    if env_registry and env_registry.strip():
        npm_entries["registry"] = _validate_nonsecret_feed_url(
            env_registry, source="npm_config_registry"
        )

    env_cafile = src_env.get("npm_config_cafile") or src_env.get("NPM_CONFIG_CAFILE")
    if env_cafile and env_cafile.strip():
        npm_entries["cafile"] = _validate_ca_path(env_cafile, source="npm_config_cafile")

    for key, val in sorted(src_env.items()):
        if not val or not val.strip():
            continue
        if "//" in key or key.lower().startswith("_auth") or any(
            token_marker in key.lower()
            for token_marker in ("authtoken", "_auth", "password", "username", "token", "cert", "keyfile")
        ):
            continue
        if _SCOPED_REGISTRY_ENV_RE.match(key):
            raw_scope = key[len("npm_config_") :]
            scope_name = re.split(r"[:_]{1,2}registry$", raw_scope, flags=re.IGNORECASE)[0]
            canonical_key = f"{scope_name}:registry"
            npm_entries[canonical_key] = _validate_nonsecret_feed_url(val, source=key)

    lines: list[str] = []
    if "registry" in npm_entries:
        lines.append(f"registry={npm_entries['registry']}")
    for key in sorted(k for k in npm_entries if k not in {"registry", "cafile"}):
        lines.append(f"{key}={npm_entries[key]}")
    if "cafile" in npm_entries:
        lines.append(f"cafile={npm_entries['cafile']}")
    lines.append("strict-ssl=true")

    passthrough: list[tuple[str, str]] = []
    seen_env: set[str] = set()
    if "registry" in npm_entries:
        passthrough.append(("npm_config_registry", npm_entries["registry"]))
        seen_env.add("npm_config_registry")
    if "cafile" in npm_entries:
        passthrough.append(("npm_config_cafile", npm_entries["cafile"]))
        seen_env.add("npm_config_cafile")

    for key in _URL_FEED_ENV_KEYS:
        if key in {"npm_config_registry", "NPM_CONFIG_REGISTRY"}:
            continue
        val = src_env.get(key)
        if val and val.strip():
            validated = _validate_nonsecret_feed_url(val, source=key)
            passthrough.append((key, validated))
            seen_env.add(key)

    for key in _CA_PATH_ENV_KEYS:
        if key in {"npm_config_cafile", "NPM_CONFIG_CAFILE"}:
            continue
        val = src_env.get(key)
        if val and val.strip() and key not in seen_env:
            passthrough.append((key, _validate_ca_path(val, source=key)))
            seen_env.add(key)

    if src_env.get("UV_NATIVE_TLS", "").strip().lower() in {"1", "true", "yes"}:
        passthrough.append(("UV_NATIVE_TLS", "1"))

    return HostFeedConfig(
        npmrc_lines=tuple(lines),
        passthrough_env=tuple(passthrough),
    )


def build_isolated_env(
    home: Path,
    *,
    npm_cache: Path,
    feed_config: HostFeedConfig | None = None,
    extra_env: Mapping[str, str] | None = None,
    path_override: str | None = None,
) -> dict[str, str]:
    """Construct a hermetic client environment preserving allowlisted feeds and disabling telemetry."""
    if extra_env:
        # Validate extra_env against TLS/fallback/userinfo/auth/proxy rules.
        resolve_host_feed_config(extra_env, query_npm=False)
        for key in extra_env:
            lowered = key.lower()
            if (
                lowered in {"http_proxy", "https_proxy", "all_proxy", "npm_config_proxy", "npm_config_https_proxy"}
                or (lowered.startswith("npm_config_") and any(tok in lowered for tok in ("auth", "token", "password", "//")))
            ):
                raise StandaloneInstallError(
                    f"refusing proxy or auth override {key} in isolated environment"
                )
    resolved_feeds = feed_config if feed_config is not None else resolve_host_feed_config()
    home.mkdir(parents=True, exist_ok=True)
    copilot_home = home / ".copilot"
    copilot_home.mkdir(parents=True, exist_ok=True)
    xdg_config = home / ".config"
    xdg_config.mkdir(parents=True, exist_ok=True)
    npm_cache.mkdir(parents=True, exist_ok=True)

    npmrc = home / ".npmrc"
    npmrc_body = [
        *resolved_feeds.npmrc_lines,
        "update-notifier=false",
        "audit=false",
        "fund=false",
    ]
    npmrc.write_text("\n".join(npmrc_body) + "\n", encoding="utf-8")

    env: dict[str, str] = {}
    for key in ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP"):
        if key in os.environ:
            env[key] = os.environ[key]
    if path_override is not None:
        env["PATH"] = path_override

    for key, val in resolved_feeds.passthrough_env:
        env[key] = val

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
            "npm_config_strict_ssl": "true",
            "npm_config_update_notifier": "false",
            "npm_config_audit": "false",
            "npm_config_fund": "false",
            "DO_NOT_TRACK": "1",
            "DISABLE_TELEMETRY": "1",
            "COPILOT_AUTO_UPDATE": "false",
            "COPILOT_DISABLE_TELEMETRY": "1",
            "CI": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
    )
    if extra_env:
        env.update(extra_env)
    return env


@dataclass(frozen=True)
class CandidateGitRemote:
    """Materialized bare ``file://`` Git remote and its exact commit/tree identity."""

    url: str
    repo_path: Path
    commit_oid: str
    tree_oid: str
    staged: bool


def materialize_candidate_git_remote(
    source_repo: Path,
    dest_bare_repo: Path,
    *,
    revision: str = "HEAD",
    include_staged: bool = False,
) -> CandidateGitRemote:
    """Materialize a bare ``file://`` Git remote without deleting preexisting paths or mutating ``source_repo``.

    - Clean-head mode (``include_staged=False``, default): clones ``source_repo``
      as a bare repository and points ``HEAD`` -> ``refs/heads/candidate`` at the
      exact resolved ``revision^{commit}``, preserving both the exact commit SHA
      and exact Git tree OID.
    - Staged mode (``include_staged=True``): when the Git index of ``source_repo``
      differs from ``HEAD^{tree}``, writes the staged index tree into the bare
      clone using ``GIT_ALTERNATE_OBJECT_DIRECTORIES`` + ``repack -a -d`` so
      staged changes can be proved without writing a single object or ref back
      into ``source_repo``.
    """
    if dest_bare_repo.exists() or dest_bare_repo.is_symlink():
        raise StandaloneInstallError(
            f"refusing to overwrite or delete preexisting destination path: {dest_bare_repo}"
        )
    dest_bare_repo.parent.mkdir(parents=True, exist_ok=True)

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    base_commit = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", str(source_repo), "rev-parse", "--verify", f"{revision}^{{commit}}"],
        env=clean_env,
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    base_tree = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", str(source_repo), "rev-parse", "--verify", f"{base_commit}^{{tree}}"],
        env=clean_env,
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()

    subprocess.run(
        ["git", "clone", "--bare", "--no-local", "-q", str(source_repo), str(dest_bare_repo)],
        env=clean_env,
        check=True,
    )

    target_commit = base_commit
    target_tree = base_tree
    used_staged = False

    if include_staged:
        git_dir = Path(
            subprocess.run(
                ["git", "-c", "core.fsmonitor=false", "-C", str(source_repo), "rev-parse", "--path-format=absolute", "--git-dir"],
                env=clean_env,
                capture_output=True,
                check=True,
                text=True,
            ).stdout.strip()
        )
        common_dir = Path(
            subprocess.run(
                ["git", "-c", "core.fsmonitor=false", "-C", str(source_repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                env=clean_env,
                capture_output=True,
                check=True,
                text=True,
            ).stdout.strip()
        )
        index_file = git_dir / "index"
        if index_file.is_file():
            tmp_index = dest_bare_repo / "candidate-staged.index"
            shutil.copy2(index_file, tmp_index)
            try:
                alt_env = {
                    **clean_env,
                    "GIT_INDEX_FILE": str(tmp_index),
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(common_dir / "objects"),
                }
                staged_tree = subprocess.run(
                    ["git", "-C", str(dest_bare_repo), "write-tree"],
                    env=alt_env,
                    capture_output=True,
                    check=True,
                    text=True,
                ).stdout.strip()
                if staged_tree != base_tree:
                    commit_env = {
                        **clean_env,
                        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(common_dir / "objects"),
                        "GIT_AUTHOR_NAME": "Staged Candidate",
                        "GIT_AUTHOR_EMAIL": "staged@example.invalid",
                        "GIT_COMMITTER_NAME": "Staged Candidate",
                        "GIT_COMMITTER_EMAIL": "staged@example.invalid",
                    }
                    target_commit = subprocess.run(
                        [
                            "git",
                            "-C",
                            str(dest_bare_repo),
                            "commit-tree",
                            staged_tree,
                            "-p",
                            base_commit,
                            "-m",
                            "staged candidate index",
                        ],
                        env=commit_env,
                        capture_output=True,
                        check=True,
                        text=True,
                    ).stdout.strip()
                    target_tree = staged_tree
                    used_staged = True
            finally:
                tmp_index.unlink(missing_ok=True)

    subprocess.run(
        ["git", "-C", str(dest_bare_repo), "update-ref", "refs/heads/candidate", target_commit],
        env=clean_env,
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(dest_bare_repo), "symbolic-ref", "HEAD", "refs/heads/candidate"],
        env=clean_env,
        check=True,
    )
    if used_staged:
        common_dir = Path(
            subprocess.run(
                ["git", "-c", "core.fsmonitor=false", "-C", str(source_repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                env=clean_env,
                capture_output=True,
                check=True,
                text=True,
            ).stdout.strip()
        )
        subprocess.run(
            ["git", "-C", str(dest_bare_repo), "repack", "-a", "-d", "-q"],
            env={**clean_env, "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(common_dir / "objects")},
            check=True,
        )

    verified_commit = subprocess.run(
        ["git", "-C", str(dest_bare_repo), "rev-parse", "HEAD"],
        env=clean_env,
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    verified_tree = subprocess.run(
        ["git", "-C", str(dest_bare_repo), "rev-parse", "HEAD^{tree}"],
        env=clean_env,
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    if verified_commit != target_commit or verified_tree != target_tree:
        raise StandaloneInstallError(
            f"candidate remote mismatch: got commit {verified_commit} (tree {verified_tree}), "
            f"expected commit {target_commit} (tree {target_tree})"
        )

    return CandidateGitRemote(
        url=dest_bare_repo.resolve().as_uri(),
        repo_path=dest_bare_repo.resolve(),
        commit_oid=verified_commit,
        tree_oid=verified_tree,
        staged=used_staged,
    )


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
    skills_version: str = PINNED_SKILLS_CLI_VERSION
    feed_config: HostFeedConfig = field(default_factory=resolve_host_feed_config)
    npm_cache: Path = field(init=False)
    _skills_bin: Path | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.scratch_root.mkdir(parents=True, exist_ok=True)
        self.npm_cache = self.scratch_root / "npm-cache"
        self.npm_cache.mkdir(parents=True, exist_ok=True)

    @property
    def npx_package_spec(self) -> str:
        return f"skills@{self.skills_version}"

    @staticmethod
    def require_authoring_tools(
        environ: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Fail closed when any required authoring/installer tool is absent."""
        search_path = (os.environ if environ is None else environ).get("PATH")
        resolved: dict[str, str] = {}
        missing: list[str] = []
        for tool in ("git", "node", "npm", "npx"):
            found = shutil.which(tool, path=search_path)
            if found is None:
                missing.append(tool)
            else:
                resolved[tool] = found
        if missing:
            raise StandaloneInstallError(
                f"missing required standalone installer authoring tool(s): {', '.join(missing)}"
            )
        return resolved

    def _ensure_skills_cli(self) -> Path:
        """Resolve ``npx --yes --package=skills@<pinned> skills`` once into ``self.npm_cache``."""
        if self._skills_bin is not None and self._skills_bin.is_file():
            return self._skills_bin
        self.require_authoring_tools()
        bootstrap_home = self.scratch_root / "bootstrap-home"
        env = build_isolated_env(
            bootstrap_home,
            npm_cache=self.npm_cache,
            feed_config=self.feed_config,
        )
        completed = subprocess.run(
            ["npx", "--yes", f"--package={self.npx_package_spec}", "skills", "--version"],
            cwd=str(self.scratch_root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise StandaloneInstallError(
                f"failed to bootstrap `{self.npx_package_spec}` via configured npm feed: "
                f"{completed.stderr or completed.stdout}"
            )
        observed_version = completed.stdout.strip().splitlines()[-1].strip() if completed.stdout.strip() else ""
        if observed_version != self.skills_version:
            raise StandaloneInstallError(
                f"pinned `{self.npx_package_spec}` resolved unexpected CLI version {observed_version!r}"
            )
        matched_bins: list[Path] = []
        for pkg_json in sorted(self.npm_cache.glob("_npx/*/node_modules/skills/package.json")):
            try:
                meta = json.loads(pkg_json.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if meta.get("version") == self.skills_version:
                bin_candidate = pkg_json.parent.parent / ".bin" / "skills"
                if bin_candidate.is_file():
                    matched_bins.append(bin_candidate)
        if not matched_bins:
            raise StandaloneInstallError(
                f"npx succeeded ({observed_version}) but left no cached {self.npx_package_spec} binary under {self.npm_cache}"
            )
        self._skills_bin = matched_bins[-1]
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
        """Run the real pinned ``skills`` CLI inside ``home`` and ``cwd``."""
        cwd.mkdir(parents=True, exist_ok=True)
        if not (cwd / ".git").exists():
            clean_git_env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
            }
            subprocess.run(["git", "init", "-q", str(cwd)], env=clean_git_env, check=True)
        env = build_isolated_env(
            home,
            npm_cache=self.npm_cache,
            feed_config=self.feed_config,
            extra_env=extra_env,
        )
        if via_npx:
            self._ensure_skills_cli()
            cmd = ["npx", "--offline", "--yes", f"--package={self.npx_package_spec}", "skills", *args]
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
        copilot_bin = os.environ.get("MODEL_ROUTING_COPILOT") or shutil.which("copilot")
        if copilot_bin is None:
            return discover_client_skills(home=home, cwd=cwd)
        env = build_isolated_env(home, npm_cache=self.npm_cache, feed_config=self.feed_config)
        completed = subprocess.run(
            [copilot_bin, "--disable-client-telemetry", "skill", "list", "--json"],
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
            if not raw or raw.startswith(("#", "//")) or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw):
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
    markdown_files = sorted(
        md for md in skill_dir.rglob("*.md") if md.is_file() and not md.is_symlink()
    )
    for md_file in markdown_files:
        rel_source = md_file.relative_to(skill_dir).as_posix()
        for target in local_markdown_links(md_file):
            candidate = (md_file.parent / target).resolve()
            try:
                candidate.relative_to(resolved_root)
            except ValueError:
                if not allow_parent_escapes:
                    escaped_links.append(f"{rel_source} -> {target}")
                continue
            if not candidate.exists():
                broken_links.append(f"{rel_source} -> {target}")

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
        "installer": f"npx --package={PINNED_SKILLS_NPX_PACKAGE} skills",
        "pinned_skills_cli_version": PINNED_SKILLS_CLI_VERSION,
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


def record_coverage_ledger(
    *,
    suite: str,
    skill_name: str,
    modes: Sequence[str],
    ledger_path: Path | None = None,
) -> None:
    """Append an exercised-mode observation when ``STANDALONE_COVERAGE_LEDGER`` is set."""
    target = ledger_path
    if target is None:
        raw = os.environ.get("STANDALONE_COVERAGE_LEDGER", "").strip()
        if not raw:
            return
        target = Path(raw).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "suite": suite,
        "skill": skill_name,
        "modes": list(modes),
    }
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def verify_complete_public_coverage(
    repo_root: Path,
    ledger_path: Path,
    *,
    expected_specs: Sequence[PublicSkillSpec] = PUBLIC_SKILL_SPECS,
) -> dict[str, int]:
    """Verify every tracked public Skill and every declared mode was exercised.

    Fails closed naming:
    - any newly added or uncatalogued ``SKILL.md`` under ``repo_root``;
    - any missing ``SKILL.md`` declared in ``expected_specs``;
    - any selectable Skill without isolated behavioral coverage in ``ledger_path``;
    - any declared mode omitted from ``ledger_path`` or any undeclared mode recorded.
    """
    if not ledger_path.is_file():
        raise StandaloneInstallError(
            f"standalone coverage ledger missing: {ledger_path}"
        )

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_CONFIG_") and k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    listed = subprocess.run(
        [
            "git",
            "--no-pager",
            "-c",
            "core.fsmonitor=false",
            "-C",
            str(repo_root),
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ],
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if listed.returncode != 0:
        raise StandaloneInstallError(
            f"cannot inspect candidate Skill files under {repo_root}: {listed.stderr.strip()}"
        )
    discovered_prompts = {
        path
        for path in listed.stdout.split("\0")
        if path and Path(path).name.lower() == "skill.md" and "node_modules" not in Path(path).parts
    }
    expected_prompts = {f"{spec.source_dir}/SKILL.md" for spec in expected_specs}

    uncatalogued = sorted(discovered_prompts - expected_prompts)
    if uncatalogued:
        raise StandaloneInstallError(
            "uncovered or newly exposed SKILL.md without standalone inventory and isolation coverage: "
            + ", ".join(uncatalogued)
        )
    missing_prompts = sorted(expected_prompts - discovered_prompts)
    if missing_prompts:
        raise StandaloneInstallError(
            "expected public SKILL.md missing from candidate repository: "
            + ", ".join(missing_prompts)
        )

    observed: dict[str, set[str]] = {}
    for raw_line in ledger_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        entry = json.loads(line)
        skill = entry.get("skill")
        modes = entry.get("modes")
        if not isinstance(skill, str) or not isinstance(modes, list) or not all(isinstance(m, str) for m in modes):
            raise StandaloneInstallError(f"malformed coverage ledger row: {raw_line!r}")
        observed.setdefault(skill, set()).update(modes)

    expected_by_name = {
        spec.name: set(spec.supported_modes)
        for spec in expected_specs
        if spec.individually_selectable
    }
    for name, modes in expected_by_name.items():
        if not modes:
            raise StandaloneInstallError(f"public Skill {name!r} declares zero supported modes")

    unknown_skills = sorted(set(observed) - set(expected_by_name))
    if unknown_skills:
        raise StandaloneInstallError(
            f"coverage ledger recorded unknown Skill(s): {', '.join(unknown_skills)}"
        )

    uncovered_skills = sorted(set(expected_by_name) - set(observed))
    if uncovered_skills:
        raise StandaloneInstallError(
            f"selectable public Skill(s) missing isolated behavioral coverage: {', '.join(uncovered_skills)}"
        )

    missing_modes: list[str] = []
    undeclared_modes: list[str] = []
    for name in sorted(expected_by_name):
        exp = expected_by_name[name]
        got = observed[name]
        for mode in sorted(exp - got):
            missing_modes.append(f"{name}:{mode}")
        for mode in sorted(got - exp):
            undeclared_modes.append(f"{name}:{mode}")

    if missing_modes:
        raise StandaloneInstallError(
            f"declared Skill mode(s) omitted from isolated coverage: {', '.join(missing_modes)}"
        )
    if undeclared_modes:
        raise StandaloneInstallError(
            f"undeclared Skill mode(s) recorded in isolated coverage: {', '.join(undeclared_modes)}"
        )

    return {
        "selectable_skills": len(expected_by_name),
        "exercised_modes": sum(len(modes) for modes in observed.values()),
    }


if __name__ == "__main__":
    print(json.dumps(export_inventory_manifest(), indent=2))
