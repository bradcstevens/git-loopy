"""Bounded, comment-preserving edits. Unfamiliar syntax fails before replacement."""

import ast
import json
import re
import tomllib

from validate_manifest import require, unique_object


def json_tree(text):
    decoder = json.JSONDecoder(object_pairs_hook=unique_object)

    def skip(index):
        while True:
            index = re.compile(r"\s*").match(text, index).end()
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


def patch_toml(data, routes, context):
    text = data.decode()
    original = tomllib.loads(text)
    desired = {**original, "context_tier": context,
               "routing": {role: dict(pair) for role, pair in routes.items()}}
    if original == desired:
        return data
    for section, key, value in [("", "context_tier", context)] + [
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
            require(match is not None, "unsupported Config syntax; edit explicitly")
            lines[found] = match[1] + " " + encoded + match[2].rstrip("\r\n") + "\n"
        elif seen:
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

    def replace(node, value):
        start = sum(map(len, lines[:node.lineno - 1])) + node.col_offset
        end = sum(map(len, lines[:node.end_lineno - 1])) + node.end_col_offset
        changes.append((start, end, value.encode()))

    for node in ast.parse(text).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        for target in targets:
            name = getattr(target, "id", None)
            if name not in ("RECOMMENDED_ROUTING", "DEFAULT_CONTEXT_TIER"):
                continue
            require(name not in seen, "multiple source default assignments; inspect current contract")
            seen.add(name)
            value = node.value
            if name == "RECOMMENDED_ROUTING":
                require(isinstance(value, ast.Call) and len(value.args) == 1
                        and isinstance(value.args[0], ast.Dict),
                        "recommended routing contract changed; inspect source before applying")
                value = value.args[0]
                old = ast.literal_eval(value)
                require(set(old) == set(routes), "source task taxonomy changed; research again")
                for key, pair in zip(value.keys, value.values):
                    role = ast.literal_eval(key)
                    require(isinstance(pair, ast.Tuple) and len(pair.elts) == 2,
                            "source routing pair contract changed; inspect current source")
                    for item, wanted in zip(pair.elts, routes[role].values()):
                        if ast.literal_eval(item) != wanted:
                            replace(item, json.dumps(wanted))
            else:
                if ast.literal_eval(value) == context:
                    continue
                replace(value, json.dumps(context))
    require(len(seen) == 2, "source defaults reader changed; inspect and research again")
    for start, end, replacement in sorted(changes, reverse=True):
        data = data[:start] + replacement + data[end:]
    ast.parse(data)
    return data
