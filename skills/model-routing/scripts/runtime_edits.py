"""Bounded, comment-preserving edits. Unfamiliar syntax fails before replacement."""

import ast
import json
import re
import tomllib

from validate_manifest import InvalidManifest, require, unique_object


def json_tree(text):
    decoder = json.JSONDecoder(object_pairs_hook=unique_object)

    def skip(index):
        while True:
            while index < len(text) and text[index].isspace():
                index += 1
            if text.startswith("//", index):
                end = text.find("\n", index)
                index = len(text) if end < 0 else end
            elif text.startswith("/*", index):
                end = text.find("*/", index + 2)
                require(end >= 0, "unterminated JSONC comment; repair settings first")
                index = end + 2
            else:
                return index

    def parse(index):
        index = skip(index)
        start = index
        if text[index] != "{":
            value, end = decoder.raw_decode(text, index)
            return {"value": value, "start": start, "end": end}
        members, value = {}, {}
        index = skip(index + 1)
        while text[index] != "}":
            key, end = decoder.raw_decode(text, index)
            require(isinstance(key, str) and key not in members, "duplicate JSONC key; reconcile settings")
            colon = skip(end)
            require(text[colon] == ":", "invalid JSONC member; repair settings")
            child = parse(colon + 1)
            child["member_start"] = index
            members[key], value[key] = child, child["value"]
            index = skip(child["end"])
            child["comma"] = index if text[index] == "," else None
            if text[index] == ",":
                index = skip(index + 1)
            else:
                require(text[index] == "}", "invalid JSONC object; repair settings")
        return {"value": value, "members": members, "start": start, "end": index + 1, "close": index}

    tree = parse(0)
    require(skip(tree["end"]) == len(text), "trailing JSONC data; repair settings")
    return tree


def patch_json(data, path, value, *, remove=False):
    text = data.decode()
    tree = json_tree(text)
    node = tree
    for index, key in enumerate(path[:-1]):
        require("members" in node, "settings target is not an object; reconcile settings")
        if key not in node["members"]:
            nested = value
            for name in reversed(path[index + 1:]):
                nested = {name: nested}
            return patch_json(data, path[:index + 1], nested)
        node = node["members"][key]
    key = path[-1]
    require("members" in node, "settings target is not an object; reconcile settings")
    child = node["members"].get(key)
    if child:
        if not remove and child["value"] == value:
            return data
        if remove:
            start, end = child["member_start"], child["end"]
            if child["comma"] is not None:
                end = child["comma"] + 1
            else:
                preceding = list(node["members"]).index(key) - 1
                if preceding >= 0:
                    prior = list(node["members"].values())[preceding]
                    # Delete only the comma, leaving intervening comments untouched.
                    text = text[:prior["comma"]] + " " + text[prior["comma"] + 1:]
            text = text[:start] + text[end:]
        else:
            text = text[:child["start"]] + json.dumps(value) + text[child["end"]:]
    elif not remove:
        close = node["close"]
        members = list(node["members"].values())
        comma = "," if members and members[-1]["comma"] is None else ""
        if comma:
            last = members[-1]["end"]
            text = text[:last] + "," + text[last:]
            close += 1
        text = text[:close] + f"\n{json.dumps(key)}: {json.dumps(value)}\n" + text[close:]
    json_tree(text)
    return text.encode()


def patch_toml(data, routes, context, run_default=None):
    text = data.decode()
    original = tomllib.loads(text)
    defaults = {}
    if run_default is not None:
        defaults.update(model=run_default["model"], reasoning_effort=run_default["effort"])
    defaults["context_tier"] = context
    desired = {**original, **defaults,
               "routing": {role: dict(pair) for role, pair in routes.items()}}
    if original == desired:
        return data
    for section, key, value in [("", k, v) for k, v in defaults.items()] + [
        (f"routing.{role}", key, value)
        for role, pair in sorted(routes.items()) for key, value in pair.items()
    ]:
        parsed = tomllib.loads(text)
        current = parsed
        for part in section.split(".") if section else []:
            current = current.get(part, {})
        if current.get(key) == value:
            continue
        # A routing row can also use an inline table in [routing].
        role = section.removeprefix("routing.")
        if section and role in parsed.get("routing", {}) and f"[{section}]" not in text:
            section, key, value = "routing", role, routes[role]
        lines, active, found, end = text.splitlines(keepends=True), "", None, None
        seen = not section
        for index, line in enumerate(lines):
            header = re.match(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$", line)
            if header:
                if active == section:
                    end = index
                active = header[1].strip()
                if active == section:
                    seen, end = True, None
            elif active == section and re.match(rf"^\s*{re.escape(key)}\s*=", line):
                require(found is None, "ambiguous TOML target; reconcile Config")
                found = index
        encoded = (json.dumps(value) if isinstance(value, str) else
                   "{ model = " + json.dumps(value["model"]) +
                   ", effort = " + json.dumps(value["effort"]) + " }")
        if found is not None:
            line = lines[found]
            require(tomllib.loads(line).get(key) is not None, "unsupported multiline Config; edit explicitly")
            match = re.match(r"^([^=]+=)\s*(?:\"(?:\\.|[^\"\\])*\"|'[^']*'|\{.*\})(\s*(?:#.*)?)(?:\n)?$", line)
            if match is None:
                raise InvalidManifest("unsupported Config syntax; edit explicitly")
            lines[found] = match[1] + " " + encoded + match[2].rstrip("\r\n") + "\n"
        elif seen:
            if end is None and lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines.insert(end if end is not None else len(lines), f"{key} = {encoded}\n")
        else:
            lines.append(f"\n[{section}]\n{key} = {encoded}\n")
        text = "".join(lines)
    require(tomllib.loads(text) == desired, "Config edit affected unrelated entries; reconcile target syntax")
    return text.encode()


def patch_source(data, routes, context):
    text = data.decode()
    lines = data.splitlines(keepends=True)
    changes = []
    seen = set()
    tiers = {}

    def replace(node, value):
        start = sum(map(len, lines[:node.lineno - 1])) + node.col_offset
        end = sum(map(len, lines[:node.end_lineno - 1])) + node.end_col_offset
        changes.append((start, end, value.encode()))

    for node in ast.parse(text).body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            name = getattr(target, "id", None)
            if name not in ("RECOMMENDED_ROUTING", "RECOMMENDED_CONTEXT_TIER", "DEFAULT_CONTEXT_TIER"):
                continue
            require(name not in seen, "multiple source default assignments; inspect current contract")
            seen.add(name)
            value = node.value
            if name == "RECOMMENDED_ROUTING":
                if not (isinstance(value, ast.Call) and len(value.args) == 1
                        and isinstance(value.args[0], ast.Dict)):
                    raise InvalidManifest("recommended routing contract changed; inspect source before applying")
                value = value.args[0]
                old = ast.literal_eval(value)
                require(set(old) == set(routes), "source task taxonomy changed; research again")
                for key, pair in zip(value.keys, value.values):
                    if key is None or not isinstance(pair, ast.Tuple) or len(pair.elts) != 2:
                        raise InvalidManifest("source routing pair contract changed; inspect current source")
                    role = ast.literal_eval(key)
                    for item, wanted in zip(pair.elts, routes[role].values()):
                        if ast.literal_eval(item) != wanted:
                            replace(item, json.dumps(wanted))
            else:
                if not isinstance(value, ast.Constant) or value.value not in ("default", "long_context"):
                    raise InvalidManifest(f"unsupported {name} assignment; inspect the source tier contract")
                tiers[name] = value
    require("RECOMMENDED_ROUTING" in seen and "DEFAULT_CONTEXT_TIER" in tiers,
            "source defaults reader changed; inspect and research again")
    if "RECOMMENDED_CONTEXT_TIER" in tiers:
        tier = tiers["RECOMMENDED_CONTEXT_TIER"]
        if tier.value != context:
            replace(tier, json.dumps(context))
    elif tiers["DEFAULT_CONTEXT_TIER"].value != context:
        # Older runners use DEFAULT_CONTEXT_TIER for unsupported-tier recovery, too.
        base = tiers["DEFAULT_CONTEXT_TIER"]
        end = sum(map(len, lines[:base.end_lineno]))
        newline = b"\r\n" if lines[base.lineno - 1].endswith(b"\r\n") else b"\n"
        prefix = b"" if data[:end].endswith(b"\n") else newline
        assignment = f"RECOMMENDED_CONTEXT_TIER = {json.dumps(context)}".encode()
        changes.append((end, end, prefix + assignment + newline))
    for start, end, replacement in sorted(changes, reverse=True):
        data = data[:start] + replacement + data[end:]
    ast.parse(data)
    return data
