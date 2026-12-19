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
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace


class InventoryGate(Exception):
    """A missing prerequisite with a safe recovery action."""


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def resolve_cli(harness: str) -> tuple[dict, str]:
    if harness == "copilot-cli":
        path = shutil.which("copilot")
        expected = None
    else:
        from copilot import _cli_download, _cli_version

        expected = _cli_version.CLI_VERSION
        if not expected:
            raise InventoryGate("sdk: missing CLI_VERSION; prepare the pinned SDK wheel first")
        # The SDK's hostless bundle needs neither the optional copilot alias nor
        # a --version flag. Check its cache without calling a provisioning API.
        if hasattr(_cli_download, "_runtime_bundle_is_complete"):
            folder = _cli_download.get_cache_dir(expected) / "prebuilds" / _cli_version.get_runtime_platform()
            name = "copilot-runtime.exe" if sys.platform == "win32" else "copilot-runtime"
            path = folder / name
            if not _cli_download._runtime_bundle_is_complete(folder, name) or not os.access(path, os.X_OK):
                raise InventoryGate(f"sdk: incomplete or unusable runtime at {folder}; prepare CLI {expected} first")
        else:
            path = _cli_download.get_cached_cli_path(expected)
    if not path or not Path(path).is_file():
        raise InventoryGate(f"{harness}: CLI unavailable; prepare the existing harness environment first")
    binary = Path(path).resolve()
    if expected is None:
        result = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=15)
        found = re.search(r"\b\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?\b", result.stdout)
        if result.returncode or not found:
            raise InventoryGate(f"{harness}: uncertain CLI version; repair the prepared runtime without upgrading it")
        expected = found.group()
    return {"path": str(binary), "sha256": digest(binary.read_bytes())}, expected


def prompt_cap(block: dict | None, key: str = "maxPromptTokens") -> int | None:
    value = (block or {}).get(key)
    return value if type(value) is int and value > 0 else None


def policy_allows(state: str | None, *, omitted: bool) -> bool:
    # Only omission of the entire optional block can rely on the authenticated listing.
    return (omitted and state is None) or state in ("enabled", "unconfigured")


def describe(model: dict) -> dict:
    prices = (model.get("billing") or {}).get("tokenPrices") or {}
    limits = (model.get("capabilities") or {}).get("limits") or {}
    default_cap = prompt_cap(prices) or prompt_cap(limits, "max_prompt_tokens")
    long_cap = prompt_cap(prices.get("longContext"))
    raw_efforts = model.get("supportedReasoningEfforts")
    block = model.get("policy")
    policy = block.get("state") if isinstance(block, dict) else None
    omitted = "policy" not in model
    eligible = policy_allows(policy, omitted=omitted)
    issue = None
    if not eligible and policy != "disabled":
        if block is None or (isinstance(block, dict) and "state" not in block):
            issue = "missing policy state"
        elif not isinstance(policy, str) or not policy.strip():
            issue = "malformed policy state"
        else:
            issue = "unrecognized policy state"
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
        "policy": policy if isinstance(policy, str) else None,
        **({"policy_omitted": True} if omitted else {}),
        **({"policy_issue": issue} if issue else {}),
        "eligible": eligible,
        "selectable": eligible and not excluded,
        "fixed_choice": not excluded,
    }


def validate_models(rows: list, *, purpose: str = "routing") -> list[dict]:
    models = {}
    for row in rows:
        model_id = row.get("id")
        if not isinstance(model_id, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*", model_id):
            raise InventoryGate("model identity unavailable; repair the harness listing and recapture")
        if model_id in models and models[model_id] != row:
            raise InventoryGate("conflicting duplicate models; resolve the harness listing and recapture")
        eligible = policy_allows(row["policy"], omitted=row.get("policy_omitted") is True)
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
        if row["selectable"] and purpose == "routing":
            if row["effort_control"] == "unavailable":
                raise InventoryGate("effort capability unavailable; check the prepared CLI and recapture")
            for tier in row["context_tiers"]:
                if not prompt_cap(row["tier_prompt_caps"], tier):
                    raise InventoryGate("prompt capacity unavailable for a context tier; check the prepared CLI and recapture")
        models[model_id] = row
    if not models or (purpose == "routing" and not any(row["selectable"] for row in models.values())):
        raise InventoryGate("no selectable fixed models in the authenticated listing; check account policy and recapture")
    return sorted(models.values(), key=lambda row: row["id"])


def validate_reuse(saved: dict, harness: str, identity: dict, version: str, account: dict,
                   *, purpose: str = "routing") -> dict:
    """Verify the original observation and return its current routing interpretation."""
    protocol = saved.get("protocol_version")
    if type(protocol) is not int or protocol not in ((3, 4) if harness == "copilot-cli" else (2, 3)):
        raise InventoryGate(f"{harness}: missing or unsupported protocol; capture again without --reuse")
    if type(saved.get("schema_version")) is not int or saved["schema_version"] != 1:
        raise InventoryGate(f"{harness}: unsupported saved schema_version; capture again without --reuse")
    expected = {"source": "authenticated models.list", "harness": harness,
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
        discovery = saved["builtin_discovery"]
        if discovery["status"] == "recorded":
            validate_builtins({**discovery, "names": saved["builtin_agents"]}, harness, identity, version)
        elif discovery["status"] != "unavailable" or saved["builtin_agents"] != []:
            raise InventoryGate("unverified built-ins")
        raw = saved["raw_models"]
        models = validate_models([describe(row) for row in raw], purpose=purpose)
        if models == saved["models"]:
            validate_models(saved["models"], purpose=purpose)
            return saved
        # Older v1 captures projected an omitted block exactly like an explicit null.
        # Only the current projection above must qualify for routing.
        validate_models(saved["models"], purpose="roster")
        prior = validate_models([describe({"policy": None, **row}) for row in raw], purpose="roster")
        if prior != saved["models"]:
            raise InventoryGate("raw listing differs")
        return {**saved, "models": models}
    except (InventoryGate, KeyError, TypeError, AttributeError):
        raise InventoryGate(f"{harness}: saved capabilities are incomplete or inconsistent; capture again without --reuse") from None


def validate_builtins(record: dict, harness: str, identity: dict, version: str) -> None:
    if (record.get("harness") != harness or record.get("cli_version") != version
            or record.get("cli_sha256") != identity["sha256"]
            or not isinstance(record.get("source"), str) or not record["source"].strip()
            or not isinstance(record.get("names"), list) or not record["names"]
            or not all(isinstance(name, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", name)
                       for name in record["names"])):
        raise InventoryGate(f"{harness}: built-in record is incomplete or belongs to another runtime; "
                            "verify shipped names and supply matching --builtin-agents evidence")


async def rpc(process, method, params):
    payload = json.dumps({"jsonrpc": "2.0", "id": method, "method": method, "params": params}).encode()
    process.stdin.write(f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
    await process.stdin.drain()
    while True:
        headers = await process.stdout.readuntil(b"\r\n\r\n")
        length = re.search(rb"(?im)^content-length: *([0-9]+)\r$", headers)
        if not length or int(length[1]) > 16 * 1024 * 1024:
            raise ValueError("invalid RPC frame")
        response = json.loads(await process.stdout.readexactly(int(length[1])))
        if response.get("jsonrpc") != "2.0":
            raise ValueError("invalid RPC response")
        if "method" in response and "id" not in response:
            continue  # Unsolicited runtime notification.
        if response.get("id") != method:
            raise ValueError("unexpected RPC response")
        if method == "connect" and response.get("error", {}).get("code") == -32601:
            return None
        if "error" in response or not isinstance(response.get("result"), dict):
            raise ValueError("RPC request failed")
        return response["result"]


@asynccontextmanager
async def installed_reader(path):
    """Only the read-only inventory subset shared by installed CLI protocols 3 and 4."""
    process = await asyncio.create_subprocess_exec(
        path, "--headless", "--no-auto-update", "--stdio", "--log-level", "none",
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )

    async def request(method, params):
        return await asyncio.wait_for(rpc(process, method, params), timeout=30)

    try:
        handshake = await request("connect", {})
        if handshake is None:
            handshake = await request("ping", {"message": "inventory"})
        elif handshake.get("ok") is not True or not handshake.get("version"):
            raise ValueError("connection refused")
        protocol = handshake.get("protocolVersion")
        if type(protocol) is not int or protocol not in (3, 4):
            raise InventoryGate("copilot-cli: unsupported protocol; select an installed protocol 3 or 4 CLI and recapture")
        status = await request("status.get", {})
        if (type(status.get("protocolVersion")) is not int or status["protocolVersion"] != protocol
                or handshake.get("version", status["version"]) != status["version"]):
            raise InventoryGate("copilot-cli: handshake and status disagree; verify the installed CLI and recapture")
        auth = await request("auth.getStatus", {})
        yield SimpleNamespace(**auth), status["version"], protocol, request
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), timeout=2)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()


@asynccontextmanager
async def sdk_reader(path):
    from copilot import CopilotClient, RuntimeConnection

    async with CopilotClient(connection=RuntimeConnection.for_stdio(path=path)) as client:
        status = await client.get_status()
        protocol = getattr(status, "protocol_version", getattr(status, "protocolVersion", None))
        yield await client.get_auth_status(), status.version, protocol, client.rpc._client.request


@asynccontextmanager
async def reader(harness, path):
    try:
        async with (installed_reader if harness == "copilot-cli" else sdk_reader)(path) as connection:
            yield connection
    except InventoryGate:
        raise
    except Exception:
        # SDK and RPC errors may include authentication responses.
        target = "pinned CLI" if harness == "sdk" else "installed CLI"
        raise InventoryGate(f"{harness}: authenticated {target} reader failed; verify the prepared "
                            "reader, protocol compatibility and sign-in, then retry") from None


async def observe(harness: str, saved: dict | None = None, builtin_record: dict | None = None,
                  require_builtins: bool = False, *, purpose: str = "routing") -> dict:
    identity, version = resolve_cli(harness)
    sdk = {}
    if harness == "sdk":
        from copilot import __version__ as sdk_version

        if saved is not None and saved.get("sdk_version") != sdk_version:
            raise InventoryGate("sdk: saved SDK version missing or changed; capture again without --reuse")
        sdk["sdk_version"] = sdk_version
    if builtin_record is not None:
        validate_builtins(builtin_record, harness, identity, version)
    async with reader(harness, identity["path"]) as (auth, running, protocol, request):
        if harness == "sdk" and (type(protocol) is not int or protocol not in (2, 3)):
            raise InventoryGate("sdk: unsupported runtime protocol; verify the pinned SDK and cached runtime")
        if auth.isAuthenticated is not True:
            raise InventoryGate(f"{harness}: authentication required; sign in to this harness and retry")
        host, login = getattr(auth, "host", None), getattr(auth, "login", None)
        if not host or not login:
            raise InventoryGate(f"{harness}: account identity unavailable; authenticate with a named account and retry")
        account = {"fingerprint": digest(json.dumps(
            [host.lower(), login.lower(), getattr(auth, "authType", None)]
        ).encode()), "authenticated": True}
        if running != version:
            raise InventoryGate(f"{harness}: running CLI version differs from {version}; "
                                "repair the prepared runtime and retry")
        if saved is not None:
            if saved.get("protocol_version") != protocol:
                raise InventoryGate(f"{harness}: saved protocol changed; capture again without --reuse")
            saved = validate_reuse(saved, harness, identity, version, account, purpose=purpose)
            if builtin_record is not None:
                raise InventoryGate(f"{harness}: do not replace saved built-ins; recapture without --reuse")
            if require_builtins and not saved["builtin_agents"]:
                raise InventoryGate(f"{harness}: supply verified --builtin-agents evidence without --reuse")
            return saved
        if require_builtins and builtin_record is None:
            raise InventoryGate(f"{harness}: built-in discovery is unavailable in this SDK; "
                                "supply verified --builtin-agents evidence")
        # Retain exact wire metadata without creating a model session.
        listing = await request("models.list", {})
    try:
        models = validate_models([describe(row) for row in listing["models"]], purpose=purpose)
    except InventoryGate as error:
        raise InventoryGate(f"{harness}: {error}") from None
    return {
        "schema_version": 1,
        "source": "authenticated models.list",
        "harness": harness,
        **sdk,
        "cli_identity": identity,
        "cli_version": version,
        "protocol_version": protocol,
        "account": account,
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "builtin_agents": sorted(set(builtin_record["names"])) if builtin_record else [],
        "builtin_discovery": {
            "status": "recorded", **{key: builtin_record[key] for key in
                                    ("harness", "cli_version", "cli_sha256", "source")},
        } if builtin_record else {
            "status": "unavailable",
            "source": "prepared SDK ServerAgentsApi exposes custom-agent discovery only",
        },
        "raw_models": listing["models"],
        "models": models,
    }


def load_reuse(paths) -> dict:
    saved = {}
    for path in paths:
        artifact = json.loads(path.read_text(encoding="utf-8"))
        for harness, observation in artifact.get("observations", {artifact.get("harness"): artifact}).items():
            if harness not in ("copilot-cli", "sdk") or observation.get("harness") != harness:
                raise InventoryGate("saved harness identity is inconsistent; capture again without --reuse")
            if harness in saved and saved[harness] != observation:
                raise InventoryGate("conflicting saved observations; capture again without --reuse")
            saved[harness] = observation
    return saved


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", required=True, action="append", choices=["copilot-cli", "sdk", "both"])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--reuse", action="append", default=[], type=Path,
                        help="Reuse a private observation or multi-harness artifact")
    parser.add_argument("--builtin-agents", action="append", default=[], type=Path,
                        help="Explicit recorded shipped-agent evidence, bound to a harness and binary")
    parser.add_argument("--require-builtin-agents", action="store_true",
                        help="Gate consumers that need verified built-ins; never guess an RPC or names")
    parser.add_argument("--purpose", choices=["routing", "roster"], default="routing",
                        help="Roster capture retains incomplete routing capabilities for source interpretation")
    args = parser.parse_args()
    harnesses = list(dict.fromkeys(
        harness for requested in args.harness
        for harness in (("copilot-cli", "sdk") if requested == "both" else (requested,))
    ))
    saved = load_reuse(args.reuse)
    builtins = {}
    for path in args.builtin_agents:
        record = json.loads(path.read_text(encoding="utf-8"))
        harness = record.get("harness")
        if harness not in harnesses or (harness in builtins and builtins[harness] != record):
            raise InventoryGate("conflicting or unrequested --builtin-agents evidence")
        builtins[harness] = record
    observations = {harness: asyncio.run(observe(
        harness, saved.get(harness), builtins.get(harness), args.require_builtin_agents, purpose=args.purpose,
    )) for harness in harnesses}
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
