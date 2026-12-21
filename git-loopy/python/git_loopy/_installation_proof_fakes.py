"""Substitute Copilot JSON-RPC stdio server and ``gh`` CLI for ``release_installation``.

Used only by the credential-free Installation proof (`git_loopy.release_installation`)
to exercise the installed `git-loopy` executable's public commands (`doctor`,
`skills`, `plan`, local Run, and `github_actions_worker`) in disposable homes
with zero live model calls, zero paid services, and zero real tracker writes.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

SUBSTITUTE_COPILOT_SCRIPT = r'''#!/usr/bin/env python3
"""Minimal deterministic Copilot CLI stub for release_installation."""

from __future__ import annotations

import datetime
import json
import os
import sys
import uuid
from pathlib import Path


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_frontmatter(path: Path) -> tuple[str, str, bool]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return path.parent.name, "", True
    name = path.parent.name
    desc = ""
    invocable = True
    i = 1
    while i < len(lines) and lines[i].strip() != "---":
        line = lines[i]
        i += 1
        if ":" not in line or line.startswith((" ", "\t", "#")):
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip().strip("'\"")
        if k == "name" and v:
            name = v
        elif k == "description":
            desc = v
        elif k == "user-invocable":
            invocable = v.lower() != "false"
    return name, desc, invocable


def _discover_personal_skills() -> list[dict[str, object]]:
    copilot_home = os.environ.get("COPILOT_HOME")
    if not copilot_home:
        home = os.environ.get("HOME", "")
        copilot_home = str(Path(home) / ".copilot") if home else ""
    if not copilot_home:
        return []
    skills_root = Path(copilot_home) / "skills"
    if not skills_root.is_dir():
        return []
    found: list[dict[str, object]] = []
    for child in sorted(skills_root.iterdir(), key=lambda p: p.name):
        skill_md = child / "SKILL.md"
        if not child.is_dir() or not skill_md.is_file():
            continue
        name, desc, invocable = _parse_frontmatter(skill_md)
        found.append(
            {
                "name": name,
                "description": desc,
                "enabled": True,
                "source": "personal-copilot",
                "userInvocable": invocable,
                "path": str(skill_md),
            }
        )
    return found


def _write_frame(payload: dict[str, object]) -> None:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("utf-8")
    sys.stdout.buffer.write(header)
    sys.stdout.buffer.write(body)
    sys.stdout.buffer.flush()


def _read_frame() -> dict[str, object] | None:
    headers: dict[str, str] = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        decoded = line.decode("utf-8", errors="replace").strip()
        if ":" in decoded:
            k, v = decoded.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    length = int(headers.get("content-length", "0"))
    if length <= 0:
        return None
    chunks: list[bytes] = []
    remaining = length
    while remaining > 0:
        chunk = sys.stdin.buffer.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return json.loads(b"".join(chunks).decode("utf-8"))


def _serve_stdio() -> int:
    record_file = os.environ.get("GIT_LOOPY_PROOF_COPILOT_RECORD", "")
    recorded_sessions: list[dict[str, object]] = []
    sessions: dict[str, dict[str, object]] = {}
    pending_decisions: dict[str, str] = {}
    next_server_id = 1000

    def save_record() -> None:
        if record_file:
            Path(record_file).write_text(
                json.dumps({"sessions": recorded_sessions}, indent=2, sort_keys=True),
                encoding="utf-8",
            )

    def send_event(session_id: str, event_type: str, data: dict[str, object]) -> str:
        event_id = str(uuid.uuid4())
        _write_frame(
            {
                "jsonrpc": "2.0",
                "method": "session.event",
                "params": {
                    "sessionId": session_id,
                    "event": {
                        "id": event_id,
                        "type": event_type,
                        "timestamp": _now_iso(),
                        "data": data,
                    },
                },
            }
        )
        return event_id

    def ask_permission(session_id: str, perm_request: dict[str, object]) -> dict[str, object]:
        nonlocal next_server_id
        req_id = f"perm-{uuid.uuid4().hex[:8]}"
        send_event(
            session_id,
            "permission.requested",
            {
                "requestId": req_id,
                "permissionRequest": perm_request,
            },
        )
        while req_id not in pending_decisions:
            incoming = _read_frame()
            if incoming is None:
                return {"kind": "closed"}
            method = incoming.get("method")
            msg_id = incoming.get("id")
            params = incoming.get("params") or {}
            if (
                method == "session.permissions.handlePendingPermissionRequest"
                and isinstance(params, dict)
            ):
                rid = str(params.get("requestId", ""))
                res = params.get("result") or {}
                pending_decisions[rid] = res if isinstance(res, dict) else {"raw": res}
                if msg_id is not None:
                    _write_frame({"jsonrpc": "2.0", "id": msg_id, "result": {"success": True}})
            elif msg_id is not None:
                _write_frame({"jsonrpc": "2.0", "id": msg_id, "result": {}})
        return pending_decisions.pop(req_id)

    while True:
        msg = _read_frame()
        if msg is None:
            break
        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            params = {}

        if method == "connect":
            _write_frame(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"ok": True, "protocolVersion": 3, "version": "1.0.125"},
                }
            )
        elif method == "ping":
            _write_frame(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"message": "pong", "timestamp": 1, "protocolVersion": 3},
                }
            )
        elif method == "models.list":
            _write_frame(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "models": [
                            {
                                "id": "gpt-6.1-sol",
                                "name": "GPT 6.1 Sol",
                                "capabilities": {
                                    "supports": {"vision": False},
                                    "limits": {"max_prompt_tokens": 128000},
                                },
                                "policy": {"state": "enabled", "terms": "ok"},
                                "billing": {"multiplier": 1.0},
                                "supportedReasoningEfforts": ["low", "medium", "high", "xhigh", "max"],
                                "defaultReasoningEffort": "high",
                            }
                        ]
                    },
                }
            )
        elif method == "user.settings.get":
            _write_frame(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "settings": {
                            "sandbox": {
                                "default": {"enabled": False},
                                "isDefault": True,
                                "value": {"enabled": False},
                            }
                        }
                    },
                }
            )
        elif method == "skills.discover":
            _write_frame(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "skills": _discover_personal_skills(),
                        "errors": None,
                    },
                }
            )
        elif method == "session.create":
            session_id = str(params.get("sessionId") or uuid.uuid4())
            skill_dirs = list(params.get("skillDirectories") or [])
            skill_snapshots: dict[str, str] = {}
            for sdir in skill_dirs:
                sp = Path(str(sdir))
                if sp.is_dir():
                    for child in sorted(sp.iterdir(), key=lambda p: p.name):
                        smd = child / "SKILL.md"
                        if child.is_dir() and smd.is_file():
                            skill_snapshots[child.name] = smd.read_text(encoding="utf-8")
            session_info = {
                "session_id": session_id,
                "agent": params.get("agent"),
                "custom_agents": params.get("customAgents"),
                "disabled_skills": params.get("disabledSkills"),
                "excluded_tools": params.get("excludedTools"),
                "skill_directories": skill_dirs,
                "working_directory": params.get("workingDirectory"),
                "skill_snapshots": skill_snapshots,
                "permissions": [],
                "prompts": [],
            }
            sessions[session_id] = session_info
            recorded_sessions.append(session_info)
            save_record()
            _write_frame(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"sessionId": session_id, "capabilities": {}},
                }
            )
        elif method == "session.sandbox.getEnforcementStatus":
            _write_frame(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"blocked": False, "required": False, "reason": None},
                }
            )
        elif method == "session.sendAndWait":
            session_id = str(params.get("sessionId", ""))
            prompt_text = str(params.get("prompt", ""))
            info = sessions.get(session_id)
            if info is not None:
                prompts = info["prompts"]
                assert isinstance(prompts, list)
                prompts.append(prompt_text)
                perms_log: list[dict[str, object]] = []
                probe_spec = os.environ.get("GIT_LOOPY_PROOF_PERMISSION_PROBES", "")
                if probe_spec:
                    for probe in json.loads(probe_spec):
                        decision = ask_permission(session_id, probe["request"])
                        perms_log.append({"label": probe["label"], "decision": decision})
                info["permissions"] = perms_log
                save_record()
            msg_event_id = str(uuid.uuid4())
            response_event = {
                "id": msg_event_id,
                "type": "assistant.message",
                "timestamp": _now_iso(),
                "data": {
                    "content": "Completed proof turn.",
                    "messageId": f"msg-{uuid.uuid4().hex[:8]}",
                },
            }
            _write_frame(
                {
                    "jsonrpc": "2.0",
                    "method": "session.event",
                    "params": {"sessionId": session_id, "event": response_event},
                }
            )
            send_event(
                session_id,
                "assistant.usage",
                {
                    "model": "gpt-6.1-sol",
                    "inputTokens": 10,
                    "outputTokens": 5,
                    "cost": 0.0,
                },
            )
            idle_id = send_event(session_id, "session.idle", {"aborted": False})
            _write_frame(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "completionEventId": idle_id,
                        "response": response_event,
                        "aborted": False,
                    },
                }
            )
        elif method == "session.detach":
            _write_frame({"jsonrpc": "2.0", "id": msg_id, "result": {"success": True}})
        elif method == "session.permissions.handlePendingPermissionRequest":
            rid = str(params.get("requestId", ""))
            res = params.get("result") or {}
            pending_decisions[rid] = res if isinstance(res, dict) else {"raw": res}
            if msg_id is not None:
                _write_frame({"jsonrpc": "2.0", "id": msg_id, "result": {"success": True}})
        elif msg_id is not None:
            _write_frame({"jsonrpc": "2.0", "id": msg_id, "result": {}})
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if argv == ["--version"]:
        print("GitHub Copilot CLI 1.0.125.")
        return 0
    if "--stdio" in argv or "--headless" in argv:
        return _serve_stdio()
    plan_record = os.environ.get("GIT_LOOPY_PROOF_PLANNER_RECORD", "")
    if plan_record and "--add-dir" in argv:
        add_dir = Path(argv[argv.index("--add-dir") + 1])
        files: dict[str, str] = {}
        if add_dir.is_dir():
            for path in sorted(add_dir.rglob("*")):
                if path.is_file():
                    files[path.relative_to(add_dir).as_posix()] = path.read_text(encoding="utf-8")
        Path(plan_record).write_text(
            json.dumps({"argv": argv, "add_dir": str(add_dir), "files": files}, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

SUBSTITUTE_GH_SCRIPT = r'''#!/usr/bin/env python3
"""Minimal local substitute `gh` CLI for release_installation."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> int:
    args = sys.argv[1:]
    state_file = os.environ.get("GIT_LOOPY_PROOF_GH_STATE", "")
    state: dict[str, object] = {}
    if state_file and Path(state_file).is_file():
        state = json.loads(Path(state_file).read_text(encoding="utf-8"))

    if args[:1] == ["--version"]:
        print("gh version 2.94.0 (2026-01-01)")
        return 0
    if args[:2] == ["auth", "status"]:
        print("Logged in to github.internal as installation-proof")
        return 0
    if args[:2] == ["repo", "view"]:
        print(
            json.dumps(
                {
                    "owner": {"login": "proof"},
                    "name": "sandbox",
                    "nameWithOwner": "proof/sandbox",
                    "defaultBranchRef": {"name": "main"},
                    "visibility": "PRIVATE",
                }
            )
        )
        return 0
    if args[:1] == ["api"] and len(args) >= 2 and "labels" in args[1]:
        labels = state.get("labels", [])
        if "--slurp" in args:
            print(json.dumps([labels]))
        else:
            print(json.dumps(labels))
        return 0
    if args[:2] == ["issue", "list"]:
        issues = state.get("issues", [])
        print(json.dumps(issues))
        return 0
    if args[:2] == ["issue", "view"] and len(args) >= 3:
        num = int(args[2])
        issues = state.get("issues", [])
        if isinstance(issues, list):
            for item in issues:
                if isinstance(item, dict) and item.get("number") == num:
                    out = dict(item)
                    out.setdefault("comments", [])
                    print(json.dumps(out))
                    return 0
        return 1
    if args[:2] == ["pr", "list"]:
        print("[]")
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def write_executable(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        path.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    return path


def install_substitute_tools(bin_dir: Path) -> tuple[Path, Path]:
    """Write substitute `copilot` and `gh` executables into ``bin_dir``."""
    copilot_bin = write_executable(bin_dir / "copilot", SUBSTITUTE_COPILOT_SCRIPT)
    gh_bin = write_executable(bin_dir / "gh", SUBSTITUTE_GH_SCRIPT)
    return copilot_bin, gh_bin
