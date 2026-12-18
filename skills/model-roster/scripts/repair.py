#!/usr/bin/env python3
"""Plan and repair only the pinned roster representations."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tomllib
import uuid

from audit import ADR, CONFIG, FIXTURE, PYTHON, fixture_digest, literal, mirrors, provenance, report
from list_models import InventoryGate, load_reuse

TASKS = {"planning", "review", "implementation", "test", "docs", "chore", "bugfix"}
DEFAULTS = {"model", "reasoning_effort", "context_tier"}


def requests(args):
    defaults, routes = {}, {}
    for entry in args.set:
        key, separator, value = entry.partition("=")
        if not separator or key not in DEFAULTS or not value or key in defaults:
            raise InventoryGate("use each --set model|reasoning_effort|context_tier=VALUE once")
        defaults[key] = value
    for entry in args.route:
        key, separator, value = entry.partition("=")
        pair = value.split(",")
        if not separator or key not in TASKS or len(pair) != 2 or not all(pair) or key in routes:
            raise InventoryGate("use each --route TYPE=MODEL,EFFORT once, with a supported task type")
        routes[key] = dict(zip(("model", "effort"), pair))
    if (defaults or routes) and not args.scope:
        raise InventoryGate("ambiguous Config scope; specify exactly one --scope project or global before writing")
    if (args.scope or args.project) and not (defaults or routes):
        raise InventoryGate("scope/project without requested Config values; omit them for roster-only repair")
    if args.scope and not args.project:
        raise InventoryGate("name --project <repository> for scope and effective readback; never infer another scope")
    return defaults, routes


def config_paths(args):
    project = args.project.expanduser().resolve()
    if not project.is_dir():
        raise InventoryGate("--project must name an existing repository")
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    home = os.environ.get("HOME", "")
    base = Path(xdg) if xdg.strip() else (Path(home) if home.strip() else Path.home()) / ".config"
    if not base.is_absolute():
        raise InventoryGate("Config home is relative; set an absolute XDG_CONFIG_HOME or HOME before repair")
    return project, project / "git-loopy/config.toml", base / "git-loopy/config.toml"


def table(data):
    return tomllib.loads(data.decode()) if data is not None else {}


def patch_config(data, defaults, routes):
    """Edit bounded TOML assignments; refuse unfamiliar target syntax instead of rewriting it."""
    text = data.decode() if data is not None else ""
    original = table(data)
    desired = copy.deepcopy(original)
    desired.update(defaults)
    if routes:
        desired.setdefault("routing", {}).update(routes)
    if desired == original:
        return data if data is not None else b""
    for section, entries in (("", defaults), ("routing", routes)):
        for key, value in entries.items():
            old = original if not section else original.get(section, {})
            if old.get(key) == value:
                continue
            lines = text.splitlines(keepends=True)
            current, match, end = "", None, len(lines)
            section_seen = section == ""
            for index, line in enumerate(lines):
                header = re.match(r"^\s*(\[\[?.*?\]\]?)\s*(?:#.*)?$", line)
                if header:
                    if current == section:
                        end = index
                    current = header[1][1:-1].strip()
                    if current == section:
                        section_seen, end = True, len(lines)
                    continue
                if current == section and re.match(
                        rf'^\s*(?:{re.escape(key)}|"{re.escape(key)}"|\'{re.escape(key)}\')\s*=', line):
                    if match is not None:
                        raise InventoryGate(f"ambiguous Config target {section}.{key}")
                    match = index
            encoded = (json.dumps(value) if isinstance(value, str) else
                       "{ model = " + json.dumps(value["model"]) +
                       ", effort = " + json.dumps(value["effort"]) + " }")
            if match is not None:
                line = lines[match]
                prefix, raw = line.split("=", 1)
                quote, escaped, comment = None, False, ""
                for index, char in enumerate(raw):
                    if escaped:
                        escaped = False
                    elif char == "\\" and quote == '"':
                        escaped = True
                    elif quote:
                        if char == quote:
                            quote = None
                    elif char in "\"'":
                        quote = char
                    elif char == "#":
                        start = index
                        while start and raw[start - 1] in " \t":
                            start -= 1
                        comment = raw[start:index] + raw[index:].rstrip("\r\n")
                        break
                # This check refuses multiline and dotted/nested target syntax.
                try:
                    if tomllib.loads(line).get(key) != old[key]:
                        raise ValueError()
                except Exception:
                    raise InventoryGate(f"unsupported Config syntax for {section}.{key}; edit it explicitly") from None
                lines[match] = prefix + "= " + encoded + comment + "\n"
            elif key in old:
                raise InventoryGate(f"unsupported Config syntax for {section}.{key}; edit it explicitly")
            else:
                addition = f"{key} = {encoded}\n"
                if not section_seen:
                    lines.append(("\n" if text and not text.endswith("\n\n") else "") + "[routing]\n")
                    lines.append(addition)
                else:
                    if end and not lines[end - 1].endswith("\n"):
                        lines[end - 1] += "\n"
                    lines.insert(end, addition)
            text = "".join(lines)
    if tomllib.loads(text) != desired:
        raise InventoryGate("Config merge changed an unrequested entry; use a supported bounded assignment")
    return text.encode()


def readback(source, project, keys, *, clean_env=False, include_project=True):
    code = """
import json, os, sys
from pathlib import Path
from git_loopy.configcmd import run_get
values = {}
for key in json.loads(sys.argv[2]):
    lines = []
    status = run_get(key, repo_root=Path(sys.argv[1]) if sys.argv[1] else None, env=os.environ,
                     out=lines.append, err=lambda message: None)
    if status or len(lines) != 1:
        raise SystemExit(2)
    values[key] = lines[0]
print(json.dumps(values))
"""
    env = {**os.environ, "PYTHONPATH": str(source / PYTHON) + os.pathsep + os.environ.get("PYTHONPATH", ""),
           "PYTHONDONTWRITEBYTECODE": "1", "COPILOT_AUTO_UPDATE": "false"}
    if clean_env:
        for name in DEFAULTS:
            env.pop("GIT_LOOPY_" + name.upper(), None)
    process = subprocess.run(
        [str(source / PYTHON / ".venv/bin/python"), "-c", code,
         str(project) if include_project else "", json.dumps(keys)],
        env=env, cwd=project, capture_output=True, text=True, timeout=30)
    if process.returncode:
        raise InventoryGate("source Config reader failed; inspect both scopes and the prepared source environment; "
                            "no alternate scope/model or installed command was used")
    return json.loads(process.stdout)


def validate_values(fixture, observed, defaults, routes, inherited):
    def pair(model, effort, tier=None):
        if model not in fixture["roster"]:
            raise InventoryGate(f"requested model {model} is absent from repaired roster")
        if model in observed and not observed[model]["eligible"]:
            raise InventoryGate(f"requested model {model} is disabled in the pinned observation")
        if effort is not None and effort not in fixture["roster"][model]:
            raise InventoryGate(f"unsupported requested/preserved effort {effort} for {model}; nothing written")
        if tier is not None and tier not in fixture["context_tiers"].get(model, []):
            raise InventoryGate(f"unsupported requested/preserved context tier {tier} for {model}; nothing written")
    if defaults:
        merged = {**inherited, **defaults}
        pair(merged["model"], merged.get("reasoning_effort"), merged.get("context_tier"))
    for route in routes.values():
        pair(route["model"], route["effort"], defaults.get("context_tier", inherited.get("context_tier")))


def snapshot(path):
    if any(parent.is_symlink() for parent in path.parents) or path.is_symlink() or (path.exists() and not path.is_file()):
        raise InventoryGate(f"unsafe target {path}; resolve the file target explicitly")
    return (path.read_bytes(), stat.S_IMODE(path.stat().st_mode)) if path.exists() else (None, None)


def replace(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(f".{path.name}.roster-{uuid.uuid4().hex}")
    try:
        with staged.open("xb") as stream:
            os.chmod(staged, mode if mode is not None else 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def assignments(text):
    values = {}
    for node in ast.parse(text).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        for target in targets:
            if isinstance(target, ast.Name):
                values.setdefault(target.id, []).append(node.value)
    return values


def json_members(text, start):
    decoder, members = json.JSONDecoder(), {}
    index = start + 1
    while True:
        index = re.match(r"\s*", text[index:]).end() + index
        if text[index] == "}":
            return members, index
        key, index = decoder.raw_decode(text, index)
        if key in members:
            raise InventoryGate(f"conflicting duplicate fixture key {key}; reconcile source edits")
        index = text.index(":", index) + 1
        index = re.match(r"\s*", text[index:]).end() + index
        _, end = decoder.raw_decode(text, index)
        members[key] = (index, end)
        index = re.match(r"\s*", text[end:]).end() + end
        if text[index] == ",":
            index += 1


def patch_fixture(data, fixture):
    text = data.decode()
    root, _ = json_members(text, len(text) - len(text.lstrip()))
    patches = []
    for field in ("cli_version", "roster", "context_tiers"):
        start, end = root[field]
        if field == "cli_version":
            if json.loads(text[start:end]) != fixture[field]:
                patches.append((start, end, json.dumps(fixture[field])))
            continue
        members, close = json_members(text, start)
        for key, (begin, finish) in members.items():
            if json.loads(text[begin:finish]) != fixture[field][key]:
                patches.append((begin, finish, json.dumps(fixture[field][key])))
        added = [key for key in fixture[field] if key not in members]
        if added:
            comma = ""
            if members:
                last = next(reversed(members.values()))[1]
                if last == close:
                    comma = ","
                else:
                    patches.append((last, last, ","))
            line_start = text.rfind("\n", 0, close) + 1
            insertion = line_start if not text[line_start:close].strip() else close
            prefix = "" if insertion == line_start else "\n"
            rows = ",\n".join(f"    {json.dumps(key)}: {json.dumps(fixture[field][key])}" for key in added)
            patches.append((insertion, insertion, comma + prefix + rows + "\n"))
    for start, end, value in sorted(patches, reverse=True):
        text = text[:start] + value + text[end:]
    if json.loads(text) != fixture:
        raise InventoryGate("fixture merge changed unrelated content; reconcile source before repair")
    return text.encode()


def patch_mirrors(text, fixture):
    values = assignments(text)
    expected = {
        "MODEL_ROSTER_CLI_VERSION": fixture["cli_version"],
        "MODEL_REASONING_EFFORTS": {k: frozenset(v) for k, v in fixture["roster"].items()},
        "MODEL_CONTEXT_TIERS": {k: frozenset(v) for k, v in fixture["context_tiers"].items()},
    }
    data = text.encode()
    lines = data.splitlines(keepends=True)
    patches = []

    def offset(node, end=False):
        line = node.end_lineno if end else node.lineno
        column = node.end_col_offset if end else node.col_offset
        return sum(map(len, lines[:line - 1])) + column

    for name, value in expected.items():
        nodes = values.get(name, [])
        if len(nodes) != 1:
            raise InventoryGate(f"conflicting or missing {name} assignment; reconcile existing source edits")
        node = nodes[0]
        if isinstance(value, dict):
            if not isinstance(node, ast.Dict):
                raise InventoryGate(f"{name} must be a literal dictionary; reconcile source edits")
            keys = [literal(key) for key in node.keys]
            if len(set(keys)) != len(keys) or set(keys) - set(value):
                raise InventoryGate(f"conflicting duplicate or source-only rows in {name}; reconcile source edits")
        if literal(node) == value:
            continue
        if isinstance(value, dict):
            field = "roster" if name == "MODEL_REASONING_EFFORTS" else "context_tiers"
            for key, entry in zip(keys, node.values):
                if literal(entry) != value[key]:
                    patches.append((offset(entry), offset(entry, True),
                                    f"frozenset({fixture[field][key]!r})".encode()))
            added = [key for key in value if key not in keys]
            if added:
                close = offset(node, True) - 1
                comma = b""
                if node.values:
                    last = offset(node.values[-1], True)
                    tail = re.sub(rb"#[^\n]*", b"", data[last:close])
                    if b"," not in tail:
                        if last == close:
                            comma = b","
                        else:
                            patches.append((last, last, b","))
                prefix = b"" if not data[data.rfind(b"\n", 0, close) + 1:close].strip() else b"\n"
                rendered = comma + prefix + "".join(
                    f"    {key!r}: frozenset({fixture[field][key]!r}),\n" for key in added).encode()
                patches.append((close, close, rendered))
        else:
            patches.append((offset(node), offset(node, True), repr(value).encode()))
    for start, end, value in sorted(patches, reverse=True):
        data = data[:start] + value + data[end:]
    return data


async def run(source, args):
    defaults, routes = requests(args)
    paths = [source / path for path in (FIXTURE, CONFIG, ADR)]
    project = target = None
    if defaults or routes:
        project, project_path, global_path = config_paths(args)
        target = project_path if args.scope == "project" else global_path
        if project_path == global_path or target in paths:
            raise InventoryGate("Config scopes overlap; resolve exactly one distinct target")
        paths.extend([project_path, global_path])
    before = {path: snapshot(path) for path in paths}
    config_data = patch_config(before[target][0], defaults, routes) if target else None
    baseline_values = readback(source, project, sorted(DEFAULTS), clean_env=True,
                               include_project=args.scope == "project") if target else {}
    audit = await report(source, load_reuse(args.reuse).get("sdk"))
    fixture = json.loads(before[source / FIXTURE][0])
    order_nodes = assignments(before[source / CONFIG][0].decode()).get("REASONING_EFFORT_ORDER", [])
    if len(order_nodes) != 1:
        raise InventoryGate("missing or conflicting REASONING_EFFORT_ORDER; reconcile source before repair")
    order = literal(order_nodes[0])
    retained = [name for name in fixture["roster"] if name not in audit["observed"]]
    for name in sorted(audit["observed"]):
        model = audit["observed"][name]
        if set(model["efforts"]) - set(order):
            raise InventoryGate(f"observed effort outside source vocabulary for {name}; do not invent capabilities")
        fixture["roster"][name] = [effort for effort in order if effort in model["efforts"]]
        if name == "auto" and "auto" in audit["documented_differences"]:
            continue
        fixture["context_tiers"][name] = [
            tier for tier in ("default", "long_context") if tier in model["context_tiers"]]
        if set(model["context_tiers"]) - {"default", "long_context"}:
            raise InventoryGate(f"unknown context tier for {name}; reconcile source contract before repair")
    fixture["cli_version"] = audit["cli_version"]
    planned = {
        source / FIXTURE: patch_fixture(before[source / FIXTURE][0], fixture),
        source / CONFIG: patch_mirrors(before[source / CONFIG][0].decode(), fixture),
        source / ADR: before[source / ADR][0],
    }
    if (planned[source / FIXTURE] != before[source / FIXTURE][0]
            or planned[source / CONFIG] != before[source / CONFIG][0]
            or audit["provenance"]["status"] != "consistent"):
        record = (
            f'\n\n## Roster refresh: SDK {audit["provenance"]["sdk_version"]}\n\n'
            f'Captured `CLI_VERSION = "{audit["cli_version"]}"` from authenticated `models.list`.\n'
            f'Drift classification: {audit["drift_kind"]}.\n'
            f'Retained absent rows (not entitlement): {", ".join(retained) or "none"}.\n'
            f'Roster SHA-256: `{fixture_digest(fixture)}`.\n'
            f'Pinned executable SHA-256: `{audit["cli_identity"]["sha256"]}`.\n'
            f'Observed at: `{audit["capture"]["captured_at"]}`. '
            f'Listing SHA-256: `{audit["capture"]["raw_models_sha256"]}`.\n'
        )
        planned[source / ADR] += record.encode()
    if target:
        inherited = {key: value for key, value in baseline_values.items() if value not in ("None", "")}
        # Scope inheritance is validated without environment overrides. Values
        # saved in the selected scope take precedence over a reader's legacy gates.
        saved = table(before[global_path][0])
        if args.scope == "project":
            saved.update(table(before[project_path][0]))
        inherited.update(saved)
        if "model" in defaults and "reasoning_effort" not in defaults and "reasoning_effort" not in saved:
            # git-loopy's pure-default effort stops applying when a model is explicit.
            inherited.pop("reasoning_effort", None)
        validate_values(fixture, audit["observed"], defaults, routes, inherited)
        planned[target] = config_data
    changes = [path for path, data in planned.items() if data != before[path][0]]
    result = {
        "status": "planned", "source_checkout": str(source), "cli_version": audit["cli_version"],
        "changes": [str(path) for path in changes], "retained_rows": retained,
        "compatibility": audit["compatibility"], "config": None,
        "unexplained_retained_rows": audit["unexplained_absent"],
        "capture": audit["capture"], "cli_identity": audit["cli_identity"],
        "roster_plan": {key: audit[key] for key in
                        ("drift_kind", "added", "changed", "absent", "mirrors", "provenance")},
        "baseline_sha256": {str(path): hashlib.sha256(data).hexdigest() if data is not None else None
                            for path, (data, _) in before.items()},
        "installation": "Readback uses this source checkout. Installed commands are not rebuilt, replaced or "
                        "verified and may reject newly repaired rows; never switch scope or model to bypass that.",
    }
    keys = (sorted(DEFAULTS) if defaults else []) + ["task-type:" + key for key in sorted(routes)]
    if target:
        result["config"] = {
            "scope": args.scope, "path": str(target), "requested": {"defaults": defaults, "routes": routes},
            "persisted": None, "effective": None,
            "overrides": [name for name in ("GIT_LOOPY_MODEL", "GIT_LOOPY_REASONING_EFFORT",
                                           "GIT_LOOPY_CONTEXT_TIER") if name in os.environ],
            "precedence": "Environment > project > global > defaults; task routes use the source reader, "
                          "including measured routing, policy and run-wide suppression.",
            "installed_command": shutil.which("git-loopy"),
            "effective_reader": str(source / PYTHON / "git_loopy/configcmd.py"),
        }
    if not args.apply:
        return result
    for path, state in before.items():
        if snapshot(path) != state:
            raise InventoryGate(f"concurrent edit at {path}; nothing written; re-audit and plan again")
    written = []
    try:
        for path in (p for p in changes if p != target):
            if snapshot(path) != before[path]:
                raise InventoryGate(f"concurrent edit at {path}")
            replace(path, planned[path], before[path][1])
            written.append(path)
        if (mirrors(source, fixture)["status"] != "consistent"
                or provenance(source, fixture, audit["cli_version"])["status"] != "consistent"
                or any(path.read_bytes() != data for path, data in planned.items() if path != target)):
            raise InventoryGate("repaired representations or provenance failed verification")
        if target:
            # A fresh process reads the repaired module, never cached old maps.
            readback(source, project, keys)
            for path, state in before.items():
                expected = (planned[path], state[1]) if path in written else state
                if snapshot(path) != expected:
                    raise InventoryGate(f"concurrent edit at {path}; Config not written")
            if target in changes:
                replace(target, planned[target], before[target][1])
                written.append(target)
            effective = readback(source, project, keys)
            persisted = table(target.read_bytes() if target.exists() else None)
            if any(persisted.get(k) != v for k, v in defaults.items()) or any(
                    persisted.get("routing", {}).get(k) != v for k, v in routes.items()):
                raise InventoryGate("persisted Config verification failed")
            result["config"]["persisted"] = {
                **{key: persisted[key] for key in defaults},
                **({"routing": {key: persisted["routing"][key] for key in routes}} if routes else {}),
            }
            result["config"]["effective"] = effective
        for path, state in before.items():
            expected = (planned[path], state[1] if state[1] is not None else 0o600) if path in written else state
            if snapshot(path) != expected:
                raise InventoryGate(f"concurrent edit during final verification at {path}")
    except Exception as error:
        partial = []
        for path in reversed(written):
            try:
                if snapshot(path) == (planned[path], before[path][1] if before[path][1] is not None else 0o600):
                    if before[path][0] is None:
                        path.unlink()
                    else:
                        replace(path, before[path][0], before[path][1])
                else:
                    partial.append(str(path))
            except Exception:
                partial.append(str(path))
        config_state = "Config not written" if target not in written else "requested Config not completed"
        raise InventoryGate(f"repair verification/write failed; {config_state}; "
                            f"remaining partial state: {partial or 'none (restored this run)'}; "
                            f"{error if isinstance(error, InventoryGate) else 'inspect targets and retry'}") from None
    result["status"] = "repaired"
    result["verification"] = "fixture, Python mirrors and provenance agree"
    return result
