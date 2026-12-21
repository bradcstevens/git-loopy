#!/usr/bin/env python3
"""Replay a private routing decision. Preview by default; --write authorizes its exact targets."""

from __future__ import annotations

import argparse
import asyncio
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import uuid
import copy
from datetime import datetime, timezone

sys.dont_write_bytecode = True

from list_models import InventoryGate, observe, validate_reuse
from research import SOURCE_FILES, outside_git, read
from runtime_edits import patch_json, patch_source, patch_toml
from validate_manifest import DEFAULT_SCOPES, InvalidManifest, fresh, private_json, require, validate
import sync_skill_headers as projection

CONFIG = "git-loopy/python/git_loopy/config.py"
RECIPE = "git-loopy/config.toml"
READERS = set(SOURCE_FILES) | {
    RECIPE, "git-loopy/python/git_loopy/settings.py", "git-loopy/python/git_loopy/configcmd.py",
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def snapshot(path):
    path = path.absolute()
    links = {str(p): os.readlink(p) for p in (path, *path.parents) if p.is_symlink()}
    real = path.resolve()
    require(not real.exists() or real.is_file(), f"not a regular target: {path}; resolve it explicitly")
    if real.exists():
        info = real.stat()
        require(info.st_nlink == 1, f"hard-linked target: {path}; choose a single-link file before applying")
        raw, mode = real.read_bytes(), stat.S_IMODE(info.st_mode)
    else:
        raw, mode = None, 0o600
    return {"path": str(path), "real": str(real), "links": links, "mode": mode,
            "before": None if raw is None else base64.b64encode(raw).decode()}


def content(row, key="before"):
    return None if row[key] is None else base64.b64decode(row[key])


def replace(path, raw, mode, expected=None, key="before", before_replace=None):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    staged = path.with_name(f".{path.name}.routing-{uuid.uuid4().hex}")
    try:
        with staged.open("xb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if before_replace is not None:
            before_replace(staged)
        if expected is not None:
            require(unchanged(expected, key), f"concurrent target change: {expected['path']}; retain and inspect it")
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def save(run, name, data):
    replace(run / name, (json.dumps(data, indent=2, allow_nan=False) + "\n").encode(), 0o600)


def unchanged(row, key="before"):
    current = snapshot(Path(row["path"]))
    expected = {**row, "before": row[key]}
    keys = ("path", "real", "links", "before") + (("mode",) if row[key] is not None else ())
    return all(current[k] == expected[k] for k in keys)


def owned_current(row):
    info = Path(row["real"]).stat()
    return row.get("owned_identity") == [info.st_dev, info.st_ino]


def restore(rows):
    partial = []
    for row in reversed(rows):
        try:
            if unchanged(row):
                continue
            require(unchanged(row, "after") and owned_current(row), "concurrent edit retained")
            raw = content(row)
            if raw is None:
                Path(row["real"]).unlink()
            else:
                replace(Path(row["real"]), raw, row["mode"], row, "after")
        except (OSError, InvalidManifest) as error:
            partial.append(row["path"] + f": {error}; inspect this target against apply-journal.json")
    return partial


async def identities(decision):
    for harness, saved in decision["observations"].items():
        checked = validate_reuse(saved, harness, saved["cli_identity"], saved["cli_version"], saved["account"])
        require(checked == saved, f"{harness}: inventory interpretation changed; research a new run")
        discovery = saved["builtin_discovery"]
        record = {**discovery, "names": saved["builtin_agents"]}
        current = await observe(harness, builtin_record=record if discovery["status"] == "recorded" else None)
        for field in ("cli_identity", "cli_version", "protocol_version", "sdk_version",
                      "account", "models", "builtin_agents"):
            require(current.get(field) == saved.get(field),
                    f"{harness}: current {field} changed; capture capabilities and research a new run")


def check_sources(decision, source, prior):
    runtime = decision["runtime"]
    fresh(runtime["observed_at"], "runtime.observed_at", datetime.now(timezone.utc))
    require(READERS <= runtime["source_files"].keys(),
            "source evidence must include runtime readers and bundled config.toml; research a new run")
    readers = []
    for relative, expected in runtime["source_files"].items():
        path = (source / relative).resolve()
        require(not Path(relative).is_absolute() and path.is_relative_to(source),
                "source evidence escapes the authorized checkout; research a new run")
        reader = snapshot(source / relative)
        readers.append(reader)
        actual = digest(content(reader))
        if actual == expected:
            continue
        owned = next((row for row in prior.get("targets", []) if row["real"] == str(path)), None)
        require(prior.get("status") == "complete" and owned is not None
                and digest(content(owned)) == expected and unchanged(owned, "after") and owned_current(owned),
                f"runtime contract changed: {relative}; inspect constraints and research a new run")
    return readers


def check_actors(decision, path):
    required = {entry["diversity"]["against"] for entry in decision["constraints"].values()
                if entry["diversity"] is not None}
    if not required:
        return
    require(path is not None, "diversity requires --actors with freshly recorded actual parent/implementer identities; "
            "capture them without changing this decision")
    current = read(path)
    for actor in required:
        entry = current.get(actor, {})
        fresh(entry.get("observed_at"), f"current {actor}.observed_at", datetime.now(timezone.utc))
        require(isinstance(entry.get("source"), str) and entry["source"].strip()
                and all(entry.get(key) == decision["actors"][actor].get(key) for key in ("model", "family")),
                f"actual {actor} changed; research a new run with current diversity constraints")


def build(decision, source, copilot, config_home):
    routes = {}
    for role, binding in decision["git_loopy"].items():
        profile = decision["profiles"][binding]
        require(profile["effort"] is not None,
                "git-loopy [routing] requires an explicit effort; choose a representable shared profile")
        routes[role] = {"model": profile["model"], "effort": profile["effort"]}
    contexts = {decision["profiles"][binding]["context"] for binding in decision["git_loopy"].values()}
    require(len(contexts) == 1, "per-task context is unrepresentable by run-wide context_tier; research a common tier")
    context = contexts.pop()
    run_default = decision["profiles"]["run_default"] if decision["routing_version"] == 2 else None
    paths = (copilot / "settings.json", config_home / "git-loopy/config.toml",
             source / RECIPE, source / CONFIG)
    rows = [snapshot(path) for path in paths]
    require(len({row["real"] for row in rows}) == len(rows), "authorized targets alias each other; resolve paths")
    raw = content(rows[0]) or b"{}\n"
    for role, binding in sorted(decision["copilot"].items()):
        profile = decision["profiles"][binding]
        for key, value in (("model", profile["model"]), ("effortLevel", profile["effort"]),
                           ("contextTier", profile["context"]), ("modelPolicy", "required")):
            raw = patch_json(raw, ("subagents", "agents", role, key), value,
                             remove=key == "effortLevel" and value is None)
    updates = [raw,
               patch_toml(content(rows[1]) or b"", routes, context, run_default),
               patch_toml(content(rows[2]), routes, context, run_default),
               patch_source(content(rows[3]), routes, context)]
    for row, raw in zip(rows, updates):
        row["after"] = base64.b64encode(raw).decode()
    return rows


def catalog_plan(decision, catalog, run):
    headers_path = catalog / projection.HEADERS
    roles_path = catalog / "skills/model-scorecard/profiles.json"
    inputs = [snapshot(path) for path in (headers_path, roles_path)]
    headers, roles = (json.loads(content(row)) for row in inputs)
    headers = copy.deepcopy(headers)
    roles = roles["skills"]
    files = projection.skill_files(catalog)
    require(files, "catalog has no managed skills; resolve the explicit checkout")
    require(set(files) <= headers["skills"].keys() and set(files) <= roles.keys(),
            "unmapped catalog skill; map every managed skill and research a new run")
    saved = decision.get("catalog_bindings", {})
    require(set(saved) == set(roles), "catalog role map changed; research the current catalog")
    for name, role in roles.items():
        namespace, _, role_name = role.replace("git-loopy:", "git_loopy:").partition(":")
        require(decision.get("catalog_roles", {}).get(name) == role
                and namespace in {"copilot", "git_loopy"} and role_name in decision[namespace]
                and saved[name] == decision[namespace][role_name],
                f"catalog skill {name}: current role binding changed; research a new run")
        if name in files:
            require(headers["skills"][name]["role"] == role,
                    f"catalog skill {name}: effective-picks role differs from current profiles.json; rebuild and research")
    # Catalog carriers run in the installed CLI, even when their job is a git-loopy role.
    models = {}
    for model in decision["observations"]["copilot-cli"]["models"]:
        if not model["selectable"]:
            continue
        caps = model["tier_prompt_caps"]
        models[model["id"]] = {
            "efforts": model["efforts"],
            "default_cap": caps.get("default") if "default" in model["context_tiers"] else None,
            "long_cap": caps.get("long_context") if "long_context" in model["context_tiers"] else None,
        }
    headers["models"] = models
    projection.validate_headers(headers)
    wanted = projection.targets(headers, decision)
    for name in files:
        tier = projection.agent_tier(name, wanted[name], headers, honor_user=False)
        cap = models[wanted[name]["model"]]["long_cap" if tier == "long_context" else "default_cap"]
        require(headers["skills"][name]["need"] <= cap,
                f"catalog skill {name}: current observed prompt cap cannot fit its working set; research a sufficient model")
    stage = run / f".catalog-plan-{uuid.uuid4().hex}"
    stage.mkdir(mode=0o700)
    try:
        save(stage, "headers.json", headers)
        save(stage, "decision.json", decision)
        result = subprocess.run([
            sys.executable, "-B", str(Path(__file__).with_name("sync_skill_headers.py")),
            "--skills-repo", str(catalog), "--headers", str(stage / "headers.json"),
            "--decision", str(stage / "decision.json"), "--plan-json", str(stage / "plan.json"),
        ], capture_output=True, text=True, timeout=30)
        require(result.returncode == 0, "catalog projection preflight failed: " + result.stderr.strip())
        plan = read(stage / "plan.json")
        rows = []
        for target in plan["targets"]:
            path = Path(target["path"])
            require(path.is_relative_to(catalog), "projection target escapes the explicit catalog")
            row = snapshot(path)
            before = target["before"].encode() if target["before"] is not None else None
            require(content(row) == before, f"concurrent catalog target change: {path}")
            row["after"] = base64.b64encode(target["after"].encode()).decode()
            if row["before"] is None:
                row["mode"] = 0o644
            rows.append(row)
        require(all(unchanged(row) for row in inputs), "concurrent catalog inputs changed; research current inputs")
        return rows, inputs, plan["effective"]
    finally:
        shutil.rmtree(stage)


def catalog_compare(catalog):
    result = subprocess.run([
        sys.executable, "-B", str(Path(__file__).with_name("sync_skill_headers.py")),
        "--skills-repo", str(catalog), "--check",
    ], capture_output=True, text=True, timeout=30)
    require(result.returncode == 0,
            "ordinary catalog comparison differs without private decision: " + result.stderr + result.stdout)


def isolated_env(home, config_home, copilot):
    return {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(config_home),
            "COPILOT_HOME": str(copilot), "COPILOT_AUTO_UPDATE": "false",
            "PYTHONDONTWRITEBYTECODE": "1"}


def effective(decision, source, copilot, config_home, python, project, home):
    cli = decision["observations"]["copilot-cli"]["cli_identity"]["path"]
    return read_runtime(cli, decision["copilot"], source, copilot, config_home, python, project, home)


def read_runtime(cli, roles, source, copilot, config_home, python, project, home):
    env = isolated_env(home, config_home, copilot)
    result = subprocess.run([cli, "--log-level", "none", "--log-dir", str(home / "reader-logs"),
                             "--disable-client-telemetry", "config", "subagents.agents"], env=env, cwd=home,
                            capture_output=True, text=True, timeout=30)
    require(result.returncode == 0,
            "installed Copilot settings reader failed; prepare a CLI supporting config subagents.agents")
    agents = json.loads(result.stdout)
    builtins = {}
    for role in roles:
        entry = agents.get(role, {})
        require(entry.get("model") not in (None, "inherit") and entry.get("contextTier") not in (None, "inherit"),
                f"copilot:{role}: inherited current choice cannot be verified offline; record explicit settings first")
        builtins[role] = {"model": entry["model"], "effort": entry.get("effortLevel"),
                          "context": entry["contextTier"], "required": entry.get("modelPolicy") == "required"}
    # Do not let an external inventory recording replace any git-loopy or SDK implementation.
    env["PYTHONPATH"] = str(source / "git-loopy/python")
    probe = subprocess.run(
        [str(python), "-B", str(Path(__file__).with_name("runtime_probe.py")),
         str(source), str(config_home), str(project) if project else ""],
        env=env, cwd=home, capture_output=True, text=True, timeout=30)
    require(probe.returncode == 0,
            "actual git-loopy reader/session preflight failed; prepare the selected runtime without downloads: "
            + probe.stderr[-2000:])
    installed = subprocess.run(
        [str(python), "-I", "-B", str(Path(__file__).with_name("runtime_probe.py")),
         str(source), str(config_home), str(project) if project else "", "--installed"],
        env=env, cwd=home, capture_output=True, text=True, timeout=30)
    require(installed.returncode == 0,
            "installed git-loopy reader/session preflight failed; select the already prepared installed runtime Python: "
            + installed.stderr[-2000:])
    return {**json.loads(probe.stdout), "copilot": builtins, "installed": json.loads(installed.stdout)}


def expected(decision):
    def choice(binding):
        return {key: decision["profiles"][binding][key] for key in ("model", "effort", "context")}

    picks = {namespace: {role: choice(binding) for role, binding in decision[namespace].items()}
             for namespace in ("copilot", "git_loopy")}
    if decision["routing_version"] == 2:
        picks["run_default"] = choice("run_default")
    return picks


def verify(decision, actual, *, baseline=False):
    picks = expected(decision)
    if "run_default" in picks:
        for scope in DEFAULT_SCOPES:
            wanted = decision["current"]["run_default"][scope] if baseline else picks["run_default"]
            require(actual["defaults"][scope] == wanted and
                    (scope == "recipe" or actual["installed"]["defaults"][scope] == wanted),
                    f"{scope} run-wide default differs from the saved {'baseline' if baseline else 'choice'}; "
                    "inspect Config and environment overrides before writing")
    for namespace, field in (("copilot", "copilot"), ("git_loopy", "sessions")):
        for role, choice in picks[namespace].items():
            wanted = (decision["current"][f"{namespace}:{role}"] if baseline else choice)
            got = actual[field][role]
            require(all(got[key] == wanted[key] for key in ("model", "effort", "context")),
                    f"{namespace}:{role}: effective choice conflicts with saved {'current state' if baseline else 'profile'}; "
                    "inspect project/environment/flag overrides and research changed prerequisites")
            if namespace == "copilot" and not baseline:
                require(got["required"], f"copilot:{role}: required enforcement was not consumed; repair settings")
    if not baseline:
        for field in ("global", "recipe", "canonical"):
            require(actual[field] == picks["git_loopy"],
                    f"{field}: actual reader/session arguments differ from profiles; resolve policy or context before writing")
        for field in ("global", "sessions"):
            require(actual["installed"][field] == picks["git_loopy"],
                    f"installed {field}: actual reader/session arguments differ; "
                    "resolve installed-runtime context, capability or precedence before writing")


def staged_readback(args, decision, rows, run):
    stage = run / f".preflight-{uuid.uuid4().hex}"
    stage.mkdir(mode=0o700)
    try:
        source, config_home, copilot = stage / "source", stage / "config", stage / "copilot"
        shutil.copytree(args.source / "git-loopy/python/git_loopy",
                        source / "git-loopy/python/git_loopy",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), symlinks=False)
        for row, path in zip(rows, (copilot / "settings.json", config_home / "git-loopy/config.toml",
                                   source / RECIPE, source / CONFIG)):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content(row, "after"))
        project = args.project
        if project == args.source:
            # The proposed recipe is also the project override in this checkout.
            project = source
            measured = Path("git-loopy/routing.measured.toml")
            if (args.source / measured).is_file():
                shutil.copyfile(args.source / measured, source / measured)
        actual = effective(decision, source, copilot, config_home, args.runtime_python, project, stage)
        verify(decision, actual)
        return actual
    finally:
        shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--scope", required=True, choices=["runtime-only", "full"])
    parser.add_argument("--skills-repo", type=Path, help="Explicit authorized catalog checkout for full scope")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--copilot-home", type=Path, required=True)
    parser.add_argument("--config-home", type=Path, required=True)
    parser.add_argument("--runtime-python", type=Path, required=True)
    parser.add_argument("--project", type=Path, help="Read overrides from this repository; never edit them")
    parser.add_argument("--actors", type=Path, help="Fresh actual parent/implementer records when diversity applies")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    lock_fd = None
    run = args.run.expanduser().absolute()
    rows = []
    transaction = False
    report_ready = False
    try:
        outside_git(run)
        info = run.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "run must be an owner-only private directory, not a symlink")
        for key in ("source", "copilot_home", "config_home", "runtime_python", "project", "skills_repo"):
            if getattr(args, key) is not None:
                path = getattr(args, key).expanduser()
                setattr(args, key, path.absolute() if key == "runtime_python" else path.resolve())
        require(args.source.is_dir() and args.runtime_python.is_file(),
                "resolve the source checkout and prepared --runtime-python before replay")
        require(args.copilot_home.is_dir() and args.config_home.is_dir(),
                "resolve existing explicit configuration homes before replay")
        lock_fd = os.open(run / ".apply-lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise InvalidManifest("another application owns this run; wait for it to finish") from None
        report_ready = True
        raw, decision = private_json(run / "decision.json")
        frozen_readers = [snapshot(run / "decision.json")]
        require(content(frozen_readers[0]) == raw, "concurrent decision change; retain and inspect the private run")
        frozen_readers.extend(snapshot(run / name) for name in
                              ("proposal.json", "decision-review.json", "proposal-findings.md", "findings.md")
                              if (run / name).exists())
        if args.actors:
            frozen_readers.append(snapshot(args.actors))
        require(decision.get("routing_version") in (1, 2),
                "application requires routing_version 1 or 2 with current source-recipe evidence; research a new run")
        validate(decision, datetime.now(timezone.utc), run)
        require(decision.get("target_scope") == args.scope,
                "full-scope and runtime-only decisions are distinct; research the authorized scope")
        require((args.skills_repo is not None) == (args.scope == "full"),
                "full scope requires an explicit --skills-repo; runtime-only must not authorize catalog writes")
        if args.scope == "full":
            require(args.skills_repo.is_dir() and Path(decision["checkouts"]["skills"]) == args.skills_repo,
                    "catalog target changed or unavailable; research the intended explicit checkout")
        require(Path(decision["checkouts"]["git_loopy"]) == args.source,
                "source target changed; research the intended checkout")
        check_actors(decision, args.actors)
        binding = {"decision_sha256": digest(raw), "source": str(args.source),
                   "copilot_home": str(args.copilot_home), "config_home": str(args.config_home),
                   "project": str(args.project) if args.project else None,
                   "runtime_python": str(args.runtime_python), "scope": args.scope}
        if args.skills_repo:
            binding["skills_repo"] = str(args.skills_repo)
        prior = {}
        if (run / "apply-journal.json").exists():
            _, prior = private_json(run / "apply-journal.json")
            require(prior.get("binding") == binding,
                    "authorized replay targets or decision changed; use the original targets or research a new run")
            if prior["status"] != "complete":
                require(args.write, "interrupted application; rerun --write with the same targets to recover owned changes")
                partial = restore(prior["targets"])
                require(not partial, "partial state: " + "; ".join(partial))
                prior = {}
        source_readers = check_sources(decision, args.source, prior)
        try:
            asyncio.run(identities(decision))
        except ImportError:
            raise InvalidManifest("inventory SDK unavailable; run apply with the already prepared SDK Python; "
                                  "do not download a dependency during replay") from None
        rows = build(decision, args.source, args.copilot_home, args.config_home)
        require(all(unchanged(reader) for reader in source_readers),
                "concurrent source prerequisite change during revalidation; inspect retained edits")
        catalog_readers, catalog_effective = [], None
        if args.skills_repo:
            catalog_rows, catalog_readers, catalog_effective = catalog_plan(decision, args.skills_repo, run)
            rows.extend(catalog_rows)
        require(len({row["real"] for row in rows}) == len(rows),
                "runtime and catalog targets alias each other; resolve explicit targets")
        read_paths = {args.source / relative for relative in decision["runtime"]["source_files"]}
        read_paths.add(run / "decision.json")
        if args.actors:
            read_paths.add(args.actors.resolve())
        read_paths.update(path for path in (run / "proposal.json", run / "decision-review.json",
                                           run / "proposal-findings.md", run / "findings.md") if path.exists())
        if args.skills_repo:
            read_paths.update(args.skills_repo.rglob(".gitignore"))
            read_paths.add(args.skills_repo / ".gitignore")
        if args.project:
            read_paths.update(args.project / "git-loopy" / name
                              for name in ("config.toml", "routing.measured.toml"))
        target_paths = {row["real"] for row in rows}
        readers = [snapshot(path) for path in sorted(read_paths) if str(path.resolve()) not in target_paths]
        readers.extend(frozen_readers)
        readers.extend(reader for reader in source_readers if reader["real"] not in target_paths)
        readers.extend(row for row in catalog_readers if row["real"] not in target_paths)
        catalog_files = projection.skill_files(args.skills_repo) if args.skills_repo else None
        binaries = {Path(row["cli_identity"]["path"]) for row in decision["observations"].values()}
        binaries.add(args.runtime_python)

        def stamp(path):
            info = path.stat()
            return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns

        stamps = {path: stamp(path) for path in binaries}

        def prerequisites_unchanged():
            return (all(unchanged(reader) for reader in readers)
                    and (not args.skills_repo or projection.skill_files(args.skills_repo) == catalog_files)
                    and all(stamp(path) == saved for path, saved in stamps.items()))

        current = effective(decision, args.source, args.copilot_home, args.config_home,
                            args.runtime_python, args.project, run)
        installed_package = Path(current["installed"]["source_module"]).parent
        readers.extend(snapshot(installed_package / name)
                       for name in ("config.py", "cli.py", "session.py", "settings.py", "configcmd.py",
                                    "agent_profiles.py")
                       if str((installed_package / name).resolve()) not in target_paths)
        verify(decision, current, baseline=prior.get("status") != "complete")
        proposed = staged_readback(args, decision, rows, run)
        require(prerequisites_unchanged() and all(unchanged(row) for row in rows),
                "concurrent prerequisite or target change during preflight; inspect retained edits")
        plan = [{"path": row["path"], "resolved_target": row["real"],
                 "before_sha256": digest(content(row) or b""),
                 "after_sha256": digest(content(row, "after")),
                 "changed": row["before"] != row["after"], "mode": row["mode"],
                 "links": row["links"]} for row in rows]
        save(run, "apply-plan.json", {"binding": binding, "targets": plan,
                                     "profiles": expected(decision), "preflight": proposed,
                                     "catalog": catalog_effective})
        changed = [row for row in rows if row["before"] != row["after"]]
        if not args.write:
            print(json.dumps({"status": "planned", "scope": args.scope, "targets": plan,
                              "effective": proposed, "catalog": catalog_effective}))
            return 0
        if changed:
            save(run, "apply-journal.json", {"binding": binding, "status": "writing", "targets": rows})
            transaction = True
            for row in changed:
                require(prerequisites_unchanged(),
                        "concurrent prerequisite or runtime reader change; inspect constraints and research a new run")
                require(all(unchanged(other, "after" if other.get("written") else "before")
                            for other in rows),
                        "concurrent target change; retry only after inspecting retained edits")
                def record_ownership(staged):
                    info = staged.stat()
                    row["owned_identity"] = [info.st_dev, info.st_ino]
                    save(run, "apply-journal.json", {"binding": binding, "status": "writing", "targets": rows})

                replace(Path(row["real"]), content(row, "after"), row["mode"], row,
                        before_replace=record_ownership)
                row["written"] = True
        require(prerequisites_unchanged()
                and all(unchanged(row, "after") and (not row.get("written") or owned_current(row)) for row in rows),
                "concurrent target or runtime reader change; inspect retained edits")
        actual = effective(decision, args.source, args.copilot_home, args.config_home,
                           args.runtime_python, args.project, run)
        verify(decision, actual)
        second = build(decision, args.source, args.copilot_home, args.config_home)
        if args.skills_repo:
            catalog_compare(args.skills_repo)
            second.extend(catalog_plan(decision, args.skills_repo, run)[0])
        require(all(row["before"] == row["after"] for row in second),
                "second comparison is not empty; inspect partial state")
        require(prerequisites_unchanged()
                and all(unchanged(row, "after") and (not row.get("written") or owned_current(row)) for row in rows),
                "concurrent change during readback; inspect retained edits")
        # Retain original source preconditions across no-op replays.
        journal = {"binding": binding, "status": "complete", "targets": rows} if changed else prior
        result = {"status": "applied" if changed else "unchanged", "scope": args.scope,
                  "review": decision["review"]["status"], "targets": plan, "effective": actual,
                  "catalog": catalog_effective,
                  "changed": [row["path"] for row in changed], "overridden": [], "unapplied": [],
                  "second_comparison": "unchanged",
                  "limitations": [
                      "Edited source and installed global Config/session requests verified; installed defaults were not rebuilt.",
                      "Built-in defaults, escalation, measured routing and separate project overrides preserved.",
                      "Fixed rubber-duck no longer adapts to a different parent; research again after a parent-family change.",
                  ]}
        save(run, "application.json", result)
        if journal:
            save(run, "apply-journal.json", journal)
        transaction = False
        print(json.dumps(result))
        return 0
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError, InventoryGate, InvalidManifest,
            projection.HeaderError,
            subprocess.SubprocessError) as error:
        partial = restore(rows) if transaction else []
        if transaction:
            states = {}
            for row in rows:
                try:
                    state = ("restored" if row.get("written") else "not-applied") if unchanged(row) else (
                        "applied" if unchanged(row, "after") and owned_current(row) else "concurrent-retained")
                except (OSError, InvalidManifest):
                    state = "unreadable"
                states[row["path"]] = state
            save(run, "application.json", {"status": "partial" if partial else "restored",
                                         "error": str(error), "partial": partial, "targets": states,
                                         "unapplied": [path for path, state in states.items()
                                                       if state != "applied"]})
        elif report_ready:
            save(run, "application.json", {"status": "blocked", "error": str(error),
                                         "targets": {row["path"]: "blocked" for row in rows},
                                         "unapplied": [row["path"] for row in rows]})
        recovery = ("; create a new research run; never edit saved timestamps"
                    if "stale" in str(error) or "future" in str(error) else "")
        print(f"model-routing apply: {error}" + recovery +
              ("; partial state: " + "; ".join(partial) if partial else ""),
              file=sys.stderr)
        return 2
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


if __name__ == "__main__":
    sys.exit(main())
