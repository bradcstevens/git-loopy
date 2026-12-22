#!/usr/bin/env python3
"""Project each skill's model, effort and context into its skill and named agent.

The picks come from the target checkout's effective ``skill-headers.json``;
``--headers`` supplies a proposal instead. With ``--decision``, each skill takes
the profile model-routing decided for its role, and its context is re-fitted to
that model by the shared scoring/projection rule. Agents use model/reasoning-effort
frontmatter, context metadata and an
explicitly sized CLI launch command: agent frontmatter cannot set runtime context.
Explicit user selections retain their advisory context label and supported tier;
Auto omits a fixed context size. A new scorecard build replaces these selections.
``--plan-json`` exports every projected target for a caller-owned transaction.
Dry-run by default; ``--write`` edits differing files, and ``--check`` exits 1
while any differ. A write also saves the non-sensitive effective picks in the
target checkout, so its ordinary comparison needs no private decision. Exit 2
means preflight or a write failed; write failures list completed targets.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

KEYS = ("model", "effort", "context")
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
DEFAULT_REPO = Path(__file__).resolve().parents[3]
HEADERS = Path("skills/model-scorecard/references/skill-headers.json")
AGENTS_DIR = Path("agents")
DEFAULT_COMPACTION_RATIO = 0.8
_MODEL_ID = re.compile(r"[a-z0-9][a-z0-9.-]*")
_CONTEXT = re.compile(r"[0-9]+[KM]")
AGENT_START = "<!-- model-scorecard: start -->"
AGENT_END = "<!-- model-scorecard: end -->"
# Decomposition belongs to git-loopy's Planner; the Skill remains its procedure
# and the fallback outside git-loopy, but no longer has an interactive persona.
RETIRED_PERSONAS = {"to-tickets"}


class HeaderError(Exception):
    """The inputs cannot produce a valid header."""


def validate_headers(headers: dict) -> None:
    if not isinstance(headers, dict) or headers.get("schema_version") != 1:
        raise HeaderError("effective picks must use schema_version 1")
    ratio = headers.get("compaction_ratio")
    if ratio is not None and (type(ratio) not in (int, float) or not math.isfinite(ratio) or not 0 < ratio <= 1):
        raise HeaderError("compaction_ratio must be greater than zero and at most one")
    if not isinstance(headers.get("skills"), dict) or not isinstance(headers.get("models"), dict):
        raise HeaderError("effective picks must contain skills and models mappings")
    for name, entry in headers["skills"].items():
        if not isinstance(entry, dict):
            raise HeaderError(f"{name}: skill pick must be a mapping")
        if not re.fullmatch(r"(copilot|git-loopy):[a-z0-9-]+", str(entry.get("role"))):
            raise HeaderError(f"{name}: role must name a Copilot or git-loopy role")
        if type(entry.get("need")) is not int or entry["need"] < 0:
            raise HeaderError(f"{name}: need must be a non-negative integer token count")
    for name, model in headers["models"].items():
        if not isinstance(model, dict):
            raise HeaderError(f"{name}: capabilities must be a mapping")
        for key in ("default_cap", "long_cap"):
            cap = model.get(key)
            if cap is not None and (type(cap) is not int or cap <= 0):
                raise HeaderError(f"{name}: {key} must be a positive integer prompt cap or null")
        if model.get("long_cap") and (not model.get("default_cap") or model["long_cap"] <= model["default_cap"]):
            raise HeaderError(f"{name}: long_cap must exceed default_cap")
        efforts = model.get("efforts", [])
        if not isinstance(efforts, list) or any(effort not in EFFORTS for effort in efforts):
            raise HeaderError(f"{name}: unsupported efforts")


def fit_tier(need: int, default_cap: int | None, long_cap: int | None, ratio: float | None) -> tuple[str, int | None]:
    """The shared scoring/projection rule: grow only past the compaction trigger."""
    if default_cap and long_cap and need > (ratio or DEFAULT_COMPACTION_RATIO) * default_cap:
        return "long_context", long_cap
    return "default", default_cap


def context_size(tokens: int) -> str:
    """A prompt cap as a header writes it: whole millions as ``1M``, otherwise thousands as ``272K``."""
    thousands = round(tokens / 1000)
    return f"{thousands // 1000}M" if thousands >= 1000 and thousands % 1000 == 0 else f"{thousands}K"


def decided(name: str, entry: dict, decision: dict, models: dict, ratio: float | None) -> dict[str, str]:
    """The profile ``decision`` binds to the skill's role, with context re-fitted to that profile's model."""
    harness, _, role = entry["role"].partition(":")
    table = decision.get("git_loopy" if harness == "git-loopy" else harness) or {}
    profile = (decision.get("profiles") or {}).get(table.get(role))
    if not profile:
        raise HeaderError(f"{name}: decision.json binds no profile to {entry['role']}")
    model = models.get(profile.get("model"))
    if model is None:
        raise HeaderError(f"{name}: {profile.get('model')} is not in skill-headers.json; rebuild the scorecard")
    _, cap = fit_tier(entry["need"], model.get("default_cap"), model.get("long_cap"), ratio)
    if not cap:
        raise HeaderError(f"{name}: skill-headers.json lists no prompt cap for {profile['model']}")
    return {"model": profile["model"], "effort": profile["effort"], "context": context_size(cap)}


def targets(headers: dict, decision: dict | None) -> dict[str, dict[str, str]]:
    """Every mapped skill's wanted header values."""
    ratio = headers.get("compaction_ratio")
    wanted: dict[str, dict[str, str]] = {}
    for name, entry in headers["skills"].items():
        if decision is not None:
            values = decided(name, entry, decision, headers.get("models") or {}, ratio)
        else:
            values = {key: entry[key] for key in KEYS if key in entry}
        if not _MODEL_ID.fullmatch(str(values["model"])):
            raise HeaderError(f"{name}: model {values['model']!r} is not a Copilot model id")
        if values["effort"] is not None and values["effort"] not in EFFORTS:
            raise HeaderError(f"{name}: effort {values['effort']!r} is not one of {', '.join(EFFORTS)}")
        if not (values["model"] == "auto" and "context" not in values):
            if not _CONTEXT.fullmatch(str(values.get("context", ""))):
                raise HeaderError(f"{name}: context {values.get('context')!r} is not a size like 200K or 1M")
        wanted[name] = values
    return wanted


def skill_files(repo: Path) -> dict[str, Path]:
    """Each skill's SKILL.md by skill name; a git-ignored skill is local-only, not this repo's."""
    paths = {
        f"{path.parent.relative_to(repo).as_posix()}/": path
        for path in sorted((repo / "skills").rglob("SKILL.md"))
        if "node_modules" not in path.parts
    }
    ignored = subprocess.run(
        ["git", "-C", str(repo), "check-ignore", "-z", "--stdin"],
        input=b"".join(os.fsencode(relative) + b"\0" for relative in paths),
        capture_output=True,
    )
    if ignored.returncode not in (0, 1):
        raise HeaderError(f"cannot check ignored skills: {ignored.stderr.decode().strip()}")
    local_only = set(os.fsdecode(ignored.stdout).split("\0"))
    found: dict[str, Path] = {}
    for relative, skill_md in paths.items():
        if relative in local_only:
            continue
        name = skill_md.parent.name
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            raise HeaderError(f"{skill_md}: invalid skill name {name!r}")
        if name in found:
            raise HeaderError(f"duplicate skill name {name}: {found[name]} and {skill_md}")
        found[name] = skill_md
    return found


def _split(text: str) -> tuple[list[str], int]:
    """The file's lines, endings kept, and the index of the line closing its frontmatter."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        raise HeaderError("no YAML frontmatter")
    for index in range(1, len(lines)):
        if lines[index].rstrip("\r\n") == "---":
            return lines, index
    raise HeaderError("unclosed YAML frontmatter")


def _key(line: str) -> str | None:
    if line[:1].isspace() or ":" not in line:
        return None
    return line.split(":", 1)[0].strip()


def read_header(text: str) -> dict[str, str]:
    """The header's present model, effort and context values."""
    lines, end = _split(text)
    return {
        key: line.split(":", 1)[1].strip().strip("'\"")
        for line in lines[1:end]
        if (key := _key(line)) in KEYS
    }


def set_header(text: str, values: dict[str, str]) -> str:
    """``text`` with its model, effort and context set to ``values``; every other line stays where it was.

    The keys are written, in that order, where the first of them already sits, else after ``description``.
    """
    if "context" not in values:
        lines, end = _split(text)
        text = "".join([lines[0], *(line for line in lines[1:end] if _key(line) != "context"), *lines[end:]])
    return set_fields(text, {key: "null" if value is None else value for key, value in values.items()})


def set_fields(text: str, values: dict[str, str]) -> str:
    """Replace owned top-level fields, preserving all other frontmatter and the body."""
    lines, end = _split(text)
    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    kept: list[str] = []
    position = None
    for line in lines[1:end]:
        if _key(line) in values:
            position = len(kept) if position is None else position
            continue
        kept.append(line)
    if position is None:
        position = _after_description(kept)
    block = [f"{key}: {value}{newline}" for key, value in values.items() if value is not None]
    return "".join([lines[0], *kept[:position], *block, *kept[position:], *lines[end:]])


def agent_tier(name: str, values: dict[str, str], headers: dict, *, honor_user: bool = True) -> str:
    """Resolve a measured cap or an explicitly recorded user selection to a supported CLI tier."""
    entry = headers["skills"][name]
    manual = honor_user and entry.get("selection_source") == "user" and values == {
        key: entry[key] for key in KEYS if key in entry
    }
    if manual and values["model"] == "auto" and "context" not in values and entry.get("tier") == "default":
        return "default"
    model = headers.get("models", {}).get(values["model"])
    if not model:
        raise HeaderError(f"{name}: {values['model']} has no model capabilities; rebuild the scorecard")
    efforts = model.get("efforts") or [None]
    if values["effort"] not in efforts:
        raise HeaderError(f"{name}: {values['model']} does not support effort {values['effort']}")
    if manual:
        tier = entry.get("tier")
        cap = model.get({"default": "default_cap", "long_context": "long_cap"}.get(tier, ""))
        if not cap:
            raise HeaderError(f"{name}: {values['model']} does not support context tier {tier!r}")
        return tier
    for tier, key in (("default", "default_cap"), ("long_context", "long_cap")):
        cap = model.get(key)
        if cap and context_size(cap) == values["context"]:
            return tier
    raise HeaderError(f"{name}: context {values['context']} is not a prompt cap for {values['model']}")


def agent_text(name: str, skill: str, values: dict[str, str], tier: str, text: str | None,
               relative_skill: str) -> str:
    """Create a skill carrier or update its sizing without replacing hand-written instructions."""
    skill_lines, skill_end = _split(skill)
    flags = [
        line for line in skill_lines[1:skill_end]
        if _key(line) in ("disable-model-invocation", "user-invocable")
    ]
    if text is None:
        text = f"---\nname: {name}\ndescription: Run the /{name} skill.\n{''.join(flags)}---\n"
    text = set_fields(text, {"name": name})
    text = set_fields(text, {"model": values["model"], "reasoning-effort": values["effort"]})
    lines, end = _split(text)
    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    metadata = (
        f'  scorecard-context: "{values.get("context", "auto")}"{newline}'
        f'  scorecard-context-tier: "{tier}"{newline}'
    )
    positions = [index for index in range(1, end) if _key(lines[index]) == "metadata"]
    if positions:
        start = positions[0]
        if len(positions) != 1 or lines[start].strip() != "metadata:":
            raise HeaderError(f"{name}: agent metadata must be a single block mapping")
        finish = start + 1
        while finish < end and _key(lines[finish]) is None:
            finish += 1
        kept = [line for line in lines[start + 1:finish]
                if line.strip().split(":", 1)[0] not in ("scorecard-context", "scorecard-context-tier")]
        text = "".join([*lines[:start + 1], *kept, metadata, *lines[finish:]])
    else:
        text = "".join([*lines[:end], f"metadata:{newline}{metadata}", *lines[end:]])
    user_only = any(
        _key(line) == "disable-model-invocation" and line.split(":", 1)[1].strip() == "true"
        for line in flags
    )
    source = f"[SKILL.md](../{relative_skill})"
    invocation = (
        [f"Read and follow {source}. Outside this repository, read the installed `{name}/SKILL.md` instead."]
        if user_only else
        [f'Call the Skill tool with "{name}" immediately and follow its instructions.',
         f"If the skill is not installed, read and follow {source} instead."]
    )
    effort_option = f"--reasoning-effort {values['effort']} " if values["effort"] is not None else ""
    block = newline.join([
        AGENT_START,
        *invocation,
        "",
        "For the recorded context, launch from the repository root with:",
        "",
        "```bash",
        f"copilot --agent {name} --model {values['model']} {effort_option}"
        f"--context {tier} -i 'Invoke the /{name} skill.'",
        "```",
        "",
        "Context metadata is advisory; selecting this agent alone does not set the context tier.",
        AGENT_END,
    ])
    lines, end = _split(text)
    body = "".join(lines[end + 1:])
    if (body.count(AGENT_START), body.count(AGENT_END)) not in ((0, 0), (1, 1)):
        raise HeaderError(f"{name}: agent has an incomplete or duplicate model-scorecard block")
    if AGENT_START in body:
        if body.index(AGENT_END) < body.index(AGENT_START):
            raise HeaderError(f"{name}: agent model-scorecard markers are reversed")
        start, finish = body.index(AGENT_START), body.index(AGENT_END) + len(AGENT_END)
        body = body[:start] + block + body[finish:]
    else:
        body = newline + block + newline + body
    return "".join(lines[:end + 1]) + body


def _after_description(header: list[str]) -> int:
    """The index just past ``description`` and its continuation lines, else past ``name``, else the end."""
    for anchor in ("description", "name"):
        for index, line in enumerate(header):
            if _key(line) == anchor:
                index += 1
                while index < len(header) and header[index][:1].isspace():
                    index += 1
                return index
    return len(header)


def _read(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as stream:
        return stream.read()


def write_atomic(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` through a same-directory rename, keeping its permissions."""
    target = path.resolve()
    mode = target.stat().st_mode & 0o7777 if target.exists() else 0o644
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _describe(values: dict[str, str]) -> str:
    return " ".join("uncontrolled" if values[key] is None else values[key]
                    for key in KEYS if key in values) or "(no header)"


def effective_document(headers: dict, wanted: dict, decision: dict | None) -> dict:
    """Public sizing data only: never copy a private decision into the checkout."""
    skills = {}
    for name, values in wanted.items():
        entry = headers["skills"][name]
        skills[name] = {key: entry[key] for key in ("role", "need", "need_source") if key in entry}
        skills[name].update(values)
        skills[name]["tier"] = agent_tier(name, values, headers, honor_user=decision is None)
        model = headers.get("models", {}).get(values["model"], {})
        cap = model.get("long_cap" if skills[name]["tier"] == "long_context" else "default_cap")
        if cap and entry.get("need", 0) > cap:
            skills[name]["unmet_need"] = entry["need"] - cap
        if decision is None and entry.get("selection_source") == "user":
            skills[name]["selection_source"] = "user"
    return {
        "schema_version": 1,
        "generated": headers.get("generated"),
        "compaction_ratio": headers.get("compaction_ratio"),
        "models": {
            name: {"efforts": model.get("efforts", []), "default_cap": model.get("default_cap"),
                   "long_cap": model.get("long_cap")}
            for name, model in headers.get("models", {}).items()
        },
        "skills": skills,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skills-repo", type=Path, default=DEFAULT_REPO, help="combined git-loopy Skills checkout to edit")
    parser.add_argument("--headers", type=Path, help=f"skill picks; defaults to <skills-repo>/{HEADERS}")
    parser.add_argument("--decision", type=Path, help="model-routing decision.json whose role profiles replace the picks")
    parser.add_argument("--plan-json", type=Path, help="save a complete projection for a caller-owned transaction; never write targets")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="project skills and agents and save effective picks")
    mode.add_argument("--check", action="store_true", help="exit 1 while any skill or agent differs")
    args = parser.parse_args(argv)
    if args.plan_json and (args.write or args.check):
        parser.error("--plan-json cannot write or check targets")

    repo = args.skills_repo.expanduser()
    try:
        headers = json.loads((args.headers or repo / HEADERS).expanduser().read_text(encoding="utf-8"))
        decision = json.loads(args.decision.expanduser().read_text(encoding="utf-8")) if args.decision else None
        validate_headers(headers)
        if args.decision and not isinstance(decision, dict):
            raise HeaderError("decision must be a mapping")
        wanted = targets(headers, decision)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, HeaderError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    try:
        files = skill_files(repo)
    except (OSError, HeaderError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not files:
        print(f"error: no skills under {repo / 'skills'}", file=sys.stderr)
        return 2
    unmapped = sorted(set(files) - set(wanted))
    if unmapped:
        print(
            f"error: no role is mapped for {', '.join(unmapped)}; map each in model-scorecard's "
            "profiles.json `skills` and rebuild the scorecard",
            file=sys.stderr,
        )
        return 2
    for name in sorted(set(wanted) - set(files)):
        print(f"note: {name} has a pick but no SKILL.md here; skipped", file=sys.stderr)

    planned: list[tuple[Path, str]] = []
    agent_planned: list[tuple[Path, str]] = []
    projection = []
    for name, path in sorted(files.items()):
        try:
            text = _read(path)
            updated = set_header(text, wanted[name])
            agent_path = repo / AGENTS_DIR / f"{name}.agent.md"
            legacy_agent_path = repo / ".github/agents" / f"{name}.agent.md"
            previous = agent = None
            if name in RETIRED_PERSONAS:
                for candidate_agent_path in (agent_path, legacy_agent_path):
                    if candidate_agent_path.exists():
                        raise HeaderError(f"{name}: retired persona still exists at {candidate_agent_path}; remove it explicitly")
            else:
                if legacy_agent_path.exists():
                    raise HeaderError(f"{name}: agent persona must live under {AGENTS_DIR}/, not {legacy_agent_path}")
                previous = _read(agent_path) if agent_path.exists() else None
                agent = agent_text(name, text, wanted[name],
                                   agent_tier(name, wanted[name], headers, honor_user=decision is None), previous,
                                   path.relative_to(repo).as_posix())
        except (OSError, HeaderError, TypeError, ValueError) as error:
            print(f"error: {path}: {error}", file=sys.stderr)
            return 2
        projection.append({"path": str(path.absolute()), "before": text, "after": updated})
        if name not in RETIRED_PERSONAS:
            projection.append({"path": str(agent_path.absolute()), "before": previous, "after": agent})
        if updated != text:
            planned.append((path, updated))
            print(f"{path.relative_to(repo)}: {_describe(read_header(text))} -> {_describe(wanted[name])}")
        if agent != previous:
            agent_planned.append((agent_path, agent))
            print(f"{agent_path.relative_to(repo)}: {'update' if previous is not None else 'create'}")
    try:
        manifest_path = repo / HEADERS
        document = effective_document(headers, wanted, decision)
        manifest = json.dumps(document, indent=2) + "\n"
        manifest_changed = not manifest_path.exists() or _read(manifest_path) != manifest
        projection.append({"path": str(manifest_path.absolute()),
                           "before": _read(manifest_path) if manifest_path.exists() else None, "after": manifest})
    except (OSError, HeaderError, KeyError, TypeError, ValueError) as error:
        print(f"error: effective picks: {error}", file=sys.stderr)
        return 2
    for name in sorted(files):
        if unmet := document["skills"][name].get("unmet_need"):
            print(f"{name}: unmet demand: {unmet} tokens beyond the supported prompt cap")
    if args.plan_json:
        try:
            with args.plan_json.open("x", encoding="utf-8") as stream:
                os.chmod(args.plan_json, 0o600)
                json.dump({"targets": projection, "effective": document}, stream)
        except OSError as error:
            print(f"error: projection plan: {error}", file=sys.stderr)
            return 2
    if args.write:
        writes = planned + agent_planned + ([(manifest_path, manifest)] if manifest_changed else [])
        completed = []
        for path, updated in writes:
            try:
                write_atomic(path, updated)
            except OSError as error:
                print(f"error: {path}: {error}; {len(completed)} writes completed; "
                      f"{len(writes) - len(completed)} targets unapplied", file=sys.stderr)
                for written in completed:
                    print(f"written: {written.relative_to(repo)}", file=sys.stderr)
                for pending, _ in writes[len(completed):]:
                    print(f"unapplied: {pending.relative_to(repo)}", file=sys.stderr)
                return 2
            completed.append(path)
    print(f"{len(planned)} of {len(files)} skill headers {'updated' if args.write else 'differ'}")
    print(f"{len(agent_planned)} of {len(files)} skill agents {'updated' if args.write else 'differ'}")
    return 1 if args.check and (planned or agent_planned) else 0


if __name__ == "__main__":
    sys.exit(main())
