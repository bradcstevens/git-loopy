#!/usr/bin/env python3
"""Capture authenticated capabilities from either prepared Copilot harness.

The installed ``copilot-cli`` and the SDK-pinned ``sdk`` are independent
observations. This standalone helper needs only the already-installed Copilot
SDK; it never installs dependencies or downloads a runtime.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


class InventoryGate(Exception):
    """A missing prerequisite with a safe recovery action."""


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def resolve_cli(harness: str) -> tuple[dict, str]:
    if harness == "copilot-cli":
        path = shutil.which("copilot")
        expected = None
    else:
        from copilot._cli_download import get_cached_cli_path
        from copilot._cli_version import CLI_VERSION

        expected = CLI_VERSION
        path = get_cached_cli_path(CLI_VERSION)
    if not path or not Path(path).is_file():
        raise InventoryGate(f"{harness}: CLI unavailable; prepare the existing harness environment first")
    binary = Path(path).resolve()
    result = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=15)
    found = re.search(r"\b\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?\b", result.stdout)
    if result.returncode or not found or (expected and found.group() != expected):
        raise InventoryGate(f"{harness}: uncertain CLI version; repair the prepared runtime without upgrading it")
    return {"path": str(binary), "sha256": digest(binary.read_bytes())}, found.group()


def prompt_cap(block: dict | None, key: str = "maxPromptTokens") -> int | None:
    value = (block or {}).get(key)
    return value if type(value) is int and value > 0 else None


def describe(model: dict) -> dict:
    prices = (model.get("billing") or {}).get("tokenPrices") or {}
    limits = (model.get("capabilities") or {}).get("limits") or {}
    default_cap = prompt_cap(prices) or prompt_cap(limits, "max_prompt_tokens")
    long_cap = prompt_cap(prices.get("longContext"))
    raw_efforts = model.get("supportedReasoningEfforts")
    policy = (model.get("policy") or {}).get("state")
    eligible = policy in ("enabled", "unconfigured")
    excluded = (
        model["id"] == "auto" or model.get("isRouter") is True
        or model.get("isAlias") is True or bool(model.get("aliasFor"))
        or model.get("compatibilityOnly") is True
        or model.get("type") in ("alias", "router", "compatibility")
    )
    caps = {"default": default_cap} if default_cap else {}
    if long_cap:
        caps["long_context"] = long_cap
    return {
        "id": model["id"],
        "name": model.get("name"),
        "efforts": raw_efforts or [],
        "effort_configurable": raw_efforts is not None,
        "effort_control": "advertised" if raw_efforts else ("none" if raw_efforts is None else "unavailable"),
        "default_cap": default_cap,
        "long_cap": long_cap,
        "context_tiers": ["default", "long_context"] if prices.get("longContext") is not None else ["default"],
        "tier_prompt_caps": caps,
        "policy": policy,
        "eligible": eligible,
        "selectable": eligible and not excluded,
        "fixed_choice": not excluded,
    }


def validate_models(rows: list) -> list[dict]:
    models = {}
    for row in rows:
        model_id = row.get("id")
        if not isinstance(model_id, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*", model_id):
            raise InventoryGate("model identity unavailable; repair the harness listing and recapture")
        if model_id in models and models[model_id] != row:
            raise InventoryGate("conflicting duplicate models; resolve the harness listing and recapture")
        eligible = row["policy"] in ("enabled", "unconfigured")
        if (type(row["fixed_choice"]) is not bool or type(row["eligible"]) is not bool
                or type(row["selectable"]) is not bool or row["eligible"] != eligible
                or row["selectable"] != (eligible and row["fixed_choice"])
                or (model_id == "auto" and row["fixed_choice"])):
            raise InventoryGate("model suitability is inconsistent; recapture the harness listing")
        efforts, control = row["efforts"], row["effort_control"]
        if (not isinstance(efforts, list) or not all(isinstance(effort, str) and effort for effort in efforts)
                or control not in ("none", "advertised", "unavailable")
                or row["effort_configurable"] is not (control != "none")
                or (control == "advertised") != bool(efforts)):
            raise InventoryGate("effort capability is inconsistent; recapture the harness listing")
        caps = row["tier_prompt_caps"]
        if (row["context_tiers"] not in (["default"], ["default", "long_context"])
                or row["default_cap"] != caps.get("default")
                or row["long_cap"] != caps.get("long_context")
                or set(caps) - set(row["context_tiers"])):
            raise InventoryGate("context capability is inconsistent; recapture the harness listing")
        if row["fixed_choice"]:
            if row["policy"] not in ("enabled", "disabled", "unconfigured"):
                raise InventoryGate("model policy unavailable; check account entitlement and recapture")
            if row["selectable"]:
                if row["effort_control"] == "unavailable":
                    raise InventoryGate("effort capability unavailable; check the prepared CLI and recapture")
                for tier in row["context_tiers"]:
                    if not prompt_cap(row["tier_prompt_caps"], tier):
                        raise InventoryGate("prompt capacity unavailable for a context tier; check the prepared CLI and recapture")
        models[model_id] = row
    if not any(row["selectable"] for row in models.values()):
        raise InventoryGate("no selectable fixed models; check account entitlement and recapture")
    return sorted(models.values(), key=lambda row: row["id"])


def validate_reuse(saved: dict, harness: str, identity: dict, version: str, account: dict) -> None:
    expected = {"schema_version": 1, "source": "authenticated models.list", "harness": harness,
                "cli_identity": identity, "cli_version": version, "account": account}
    for field, value in expected.items():
        if saved.get(field) != value:
            raise InventoryGate(f"{harness}: saved {field} changed; capture again without --reuse")
    try:
        captured = datetime.fromisoformat(saved["captured_at"])
        age = (datetime.now(timezone.utc) - captured).total_seconds()
    except (KeyError, TypeError, ValueError):
        age = -1
    if not 0 <= age <= 24 * 60 * 60:
        raise InventoryGate(f"{harness}: observation is stale or undated; capture again without --reuse")
    try:
        validate_models(saved["models"])
        if not saved["builtin_agents"] or not all(
            isinstance(name, str) and name for name in saved["builtin_agents"]
        ):
            raise InventoryGate("missing built-ins")
    except (InventoryGate, KeyError, TypeError, AttributeError):
        raise InventoryGate(f"{harness}: saved capabilities are incomplete or inconsistent; capture again without --reuse") from None


async def observe(harness: str, saved: dict | None = None) -> dict:
    identity, version = resolve_cli(harness)
    # Pin both clients explicitly. An inherited override must not choose either
    # harness, and SDK resolution must never trigger its download fallback.
    from copilot import CopilotClient, RuntimeConnection

    async with CopilotClient(connection=RuntimeConnection.for_stdio(path=identity["path"])) as client:
        auth = await client.get_auth_status()
        if not auth.isAuthenticated:
            raise InventoryGate(f"{harness}: authentication required; sign in to this harness and retry")
        host, login = getattr(auth, "host", None), getattr(auth, "login", None)
        if not host or not login:
            raise InventoryGate(f"{harness}: account identity unavailable; authenticate with a named account and retry")
        account = {"fingerprint": digest(json.dumps(
            [host.lower(), login.lower(), getattr(auth, "authType", None)]
        ).encode()), "authenticated": True}
        status = await client.get_status()
        if status.version != version:
            raise InventoryGate(f"{harness}: running CLI version differs; repair the prepared runtime and retry")
        if saved is not None:
            validate_reuse(saved, harness, identity, version, account)
            return saved
        # These read-only runtime RPCs retain exact wire metadata and discover
        # shipped agents without creating a session or making a model request.
        transport = client.rpc._client
        listing = await transport.request("models.list", {})
        builtins = await transport.request("agents.getBuiltins", {})
    models = validate_models([describe(row) for row in listing["models"]])
    if not builtins["names"] or not all(isinstance(name, str) and name for name in builtins["names"]):
        raise InventoryGate(f"{harness}: built-in discovery unavailable; check the prepared CLI and recapture")
    return {
        "schema_version": 1,
        "source": "authenticated models.list",
        "harness": harness,
        "cli_identity": identity,
        "cli_version": version,
        "account": account,
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "builtin_agents": sorted(set(builtins["names"])),
        "models": models,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", required=True, action="append", choices=["copilot-cli", "sdk", "both"])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--reuse", action="append", default=[], type=Path,
                        help="Reuse a private observation or multi-harness artifact")
    args = parser.parse_args()
    harnesses = list(dict.fromkeys(
        harness for requested in args.harness
        for harness in (("copilot-cli", "sdk") if requested == "both" else (requested,))
    ))
    saved = {}
    for path in args.reuse:
        artifact = json.loads(path.read_text(encoding="utf-8"))
        for harness, observation in artifact.get("observations", {artifact.get("harness"): artifact}).items():
            if harness not in ("copilot-cli", "sdk") or observation.get("harness") != harness:
                raise InventoryGate("saved harness identity is inconsistent; capture again without --reuse")
            if harness in saved and saved[harness] != observation:
                raise InventoryGate("conflicting saved observations; capture again without --reuse")
            saved[harness] = observation
    observations = {harness: asyncio.run(observe(harness, saved.get(harness))) for harness in harnesses}
    output = next(iter(observations.values())) if len(observations) == 1 else {
        "schema_version": 1, "observations": observations,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as stream:
        os.chmod(args.out, 0o600)
        stream.write(json.dumps(output, indent=1) + "\n")
    print(json.dumps({"harnesses": list(observations), "models": {
        harness: len(observation["models"]) for harness, observation in observations.items()
    }}))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except InventoryGate as error:
        print(f"inventory gate: {error}", file=sys.stderr)
        raise SystemExit(2)
    except Exception:
        # SDK exceptions can contain auth responses or credentials. Do not echo
        # exception text, process output, or a traceback into a public report.
        print("inventory gate: authenticated capture unavailable; check the prepared SDK, CLI access and sign-in, then retry",
              file=sys.stderr)
        raise SystemExit(2)
