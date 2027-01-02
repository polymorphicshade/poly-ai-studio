"""n8n's nodes, in few words: several hundred of them, with more settings than any model can hold at once."""

from __future__ import annotations

import asyncio
import json
import re
import time
import zlib
from dataclasses import dataclass
from typing import Any

from .n8n import N8n, N8nError

FRESH = 300          # seconds until n8n is asked whether there are other nodes now
MOST_SHOWN = 16_000  # characters about a node
MOST_OPTIONS = 60    # of a setting
SHAPES = {           # of settings that n8n's page has an editor of its own for
    "filter": '{"options": {"caseSensitive": true, "leftValue": "", "typeValidation": "loose", "version": 2}, "combinator": "and", "conditions": [{"leftValue": "={{ $json.age }}", "rightValue": 18, '
              '"operator": {"type": "number", "operation": "gte"}}]}. Operations for string: equals, notEquals, contains, notContains, startsWith, endsWith, regex; number: equals, notEquals, gt, lt, gte, lte; '
              'boolean: true, false; dateTime: after, before; array: contains, lengthGt; for all of them exists, notExists, empty, notEmpty. Those without a rightValue need "singleValue": true in operator',
    "assignmentCollection": '{"assignments": [{"name": "total", "value": "={{ $json.price * 2 }}", "type": "number"}]} with type string, number, boolean, array or object',
}
TOOL = "Tool"        # what the type of a node ends with that is used as a tool of an AI Agent


class UnknownNode(LookupError):
    """The message is for models and people."""


def expression(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("=")


def plain(text: Any) -> str:
    return " ".join(re.sub(r"<[^>]+>", "", str(text or "")).split())


def _meets(rule: Any, value: Any) -> bool:
    """Whether a value is one of those for which a setting is there."""
    if not isinstance(rule, dict) or "_cnd" not in rule:
        return rule == value
    [(how, other)] = rule["_cnd"].items()
    try:
        match how:
            case "eq": return value == other
            case "not": return value != other
            case "gte": return value >= other
            case "lte": return value <= other
            case "gt": return value > other
            case "lt": return value < other
            case "between": return other["from"] <= value <= other["to"]
            case "startsWith": return str(value).startswith(other)
            case "endsWith": return str(value).endswith(other)
            case "includes": return other in value
            case "regex": return bool(re.search(other, str(value)))
            case "exists": return value not in (None, "")
    except (TypeError, KeyError, re.error):
        return False
    return True


def applies(thing: dict[str, Any], version: float, values: dict[str, Any], sure: bool = False) -> bool:
    """Whether a setting or a credential is there with these values. ``sure``: also not if that depends on a value which isn't known."""
    conditions = thing.get("displayOptions") or {}
    for hide in (False, True):
        for name, rules in (conditions.get("hide" if hide else "show") or {}).items():
            key = name.lstrip("/")
            if key.startswith("@"):
                if key != "@version":
                    continue
                known, value = True, version
            else:
                known, value = key in values, values.get(key)
            if not known:
                if sure and not hide:
                    return False
                continue
            if expression(value):  # it can become anything
                continue
            found = any(_meets(rule, v) for rule in rules for v in (value if isinstance(value, list) else [value]))
            if found == hide:
                return False
    return True


@dataclass
class Row:
    """What is needed to find a node."""
    type: str
    name: str
    about: str
    words: str               # everything that a search looks at
    trigger: bool
    versions: list[float]
    newest: float
    tool: bool = False       # it can also be used as a tool of an AI Agent


def _versions(node: dict[str, Any]) -> list[float]:
    version = node.get("version", 1)
    return list(version) if isinstance(version, list) else [version]


class Catalog:
    def __init__(self, n8n: N8n):
        self.n8n = n8n
        self.rows: dict[str, Row] = {}
        self._full: dict[str, list[bytes]] = {}  # the descriptions, packed, because all of them take a lot of room
        self._tag, self._asked, self._asking = "", 0.0, asyncio.Lock()

    async def load(self) -> None:
        async with self._asking:
            if self.rows and time.monotonic() - self._asked < FRESH:
                return
            try:
                got = await self.n8n.node_types(self._tag)
            except N8nError:
                if not self.rows:
                    raise
                return
            if got:
                self.rows, self._full = await asyncio.to_thread(self._read, got[0])
                self._tag = got[1]
            self._asked = time.monotonic()

    @staticmethod
    def _read(text: str) -> tuple[dict[str, Row], dict[str, list[bytes]]]:
        rows: dict[str, Row] = {}
        full: dict[str, list[bytes]] = {}
        lines = [line.strip().rstrip(",") for line in text.split("\n")]
        nodes = (json.loads(line) for line in lines if line.startswith("{")) if text.startswith("[\n") else json.loads(text)
        for node in nodes:
            if node.get("hidden") is True:
                continue
            kind, versions = node["name"], _versions(node)
            full.setdefault(kind, []).append(zlib.compress(json.dumps(node, ensure_ascii=False).encode()))
            row = rows.get(kind)
            newest = max(versions)
            if row and row.newest >= newest:
                row.versions = sorted({*row.versions, *versions})
                continue
            codex = node.get("codex") or {}
            alias = " ".join(codex.get("alias") or [])
            about = plain(node.get("description"))
            rows[kind] = Row(kind, node.get("displayName") or kind, about, f"{kind} {node.get('displayName', '')} {alias} {about}".lower(), "trigger" in (node.get("group") or []),
                             sorted({*(row.versions if row else []), *versions}), node.get("defaultVersion") if node.get("defaultVersion") in versions else newest)
        for kind in [k for k in rows if k.endswith(TOOL) and k.removesuffix(TOOL) in rows]:
            rows[kind.removesuffix(TOOL)].tool = True
        return rows, full

    def is_twin(self, kind: str) -> bool:
        """Whether it is only another node, used as a tool."""
        return kind.endswith(TOOL) and kind.removesuffix(TOOL) in self.rows

    def row(self, kind: str) -> Row:
        if kind in self.rows:
            return self.rows[kind]
        short = kind.rpartition(".")[2].lower()
        near = [r.type for r in self.rows.values() if r.type.rpartition(".")[2].lower() == short] or [r.type for r in self.search(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", kind.rpartition(".")[2]), 5)]
        raise UnknownNode(f"There is no node {kind}" + (f". Did you mean {' or '.join(near)}?" if near else ". Look for one with find_nodes"))

    def node(self, kind: str, version: float | None = None) -> tuple[dict[str, Any], float]:
        """All about a node, and the version that this is."""
        row = self.row(kind)
        version = row.newest if version is None else version
        nodes = [json.loads(zlib.decompress(packed)) for packed in self._full[kind]]
        for node in nodes:
            if version in _versions(node):
                return node, version
        raise UnknownNode(f"{kind} has no version {version}. There are {', '.join(f'{v:g}' for v in row.versions)}")

    def search(self, words: str, most: int = 12) -> list[Row]:
        """Those with the most of the words, and with them in the name first."""
        wanted = [w for w in re.split(r"[^\w.]+", words.lower()) if len(w) > 1]
        found = []
        for row in self.rows.values():
            if self.is_twin(row.type):
                continue
            name = f"{row.name} {row.type.rpartition('.')[2]}".lower()
            score = sum(4 * (w == row.name.lower()) + 3 * (w in name) + bool(re.search(rf"\b{re.escape(w)}", row.words)) + (w in row.words) for w in wanted)
            if score:
                found.append((-score, len(row.name), row.type, row))
        return [f[-1] for f in sorted(found, key=lambda f: f[:3])[:most]]

    # ------------------------------------------------------------------ in words

    @staticmethod
    def line(row: Row) -> str:
        return f"{row.type} (version {row.newest:g}{', trigger' if row.trigger else ''}{', also as a tool of an AI Agent: ' + row.type + TOOL if row.tool else ''}): {row.name}. {row.about}"

    def describe(self, kind: str, version: float | None = None, values: dict[str, Any] | None = None) -> str:
        """What can be set. ``values``: what is set already, such as the operation. It leaves out everything that isn't there with them."""
        node, version = self.node(kind, version)
        values = dict(values or {})
        lines = [self.line(self.rows[kind]), f"This is version {version:g}."]
        for name, plugs in (("Inputs", node.get("inputs")), ("Outputs", node.get("outputs"))):
            if shown := _plugs(plugs):
                lines.append(f"{name}: {shown}")
        if names := node.get("outputNames"):
            lines.append(f"The outputs, from 0 on: {', '.join(map(str, names))}")
        if credentials := [c for c in node.get("credentials") or [] if applies(c, version, values)]:
            lines.append("Credentials: " + ", ".join(f"{c['name']}{' (required)' if c.get('required') else ''}{_when(c)}" for c in credentials))
        if hint := plain((node.get("builderHint") or {}).get("message") or (node.get("builderHint") or {}).get("searchHint")):
            lines.append(f"Hint: {hint[:1000]}")
        lines.append("Parameters:")
        for prop in node.get("properties") or []:
            if applies(prop, version, values):
                lines += _described(prop, version, values)
        text = "\n".join(lines)
        if len(text) > MOST_SHOWN:
            choices = [p["name"] for p in node.get("properties") or [] if p["name"] in ("resource", "operation", "mode", "authentication", "method") and p["name"] not in values]
            hint = f"Say what {' and '.join(dict.fromkeys(choices))} will be, in parameters, to see only what belongs to it" if choices else "The rest was left out"
            text = f"{text[:MOST_SHOWN].rpartition(chr(10))[0]}\n… {hint}."
        return text

    # ------------------------------------------------------------------ what is wrong with a node

    def issues(self, node: dict[str, Any], known: list[dict[str, Any]] | None = None) -> tuple[list[str], list[str]]:
        """What is wrong, and what is missing. ``known``: the credentials that there are."""
        try:
            about, version = self.node(node["type"], node.get("typeVersion"))
        except UnknownNode as e:
            return [str(e)], []
        wrong, missing = [], []
        parameters = node.get("parameters") or {}
        values, names = dict(parameters), set()
        for prop in about.get("properties") or []:
            name = prop["name"]
            names.add(name)
            if not applies(prop, version, values, sure=True) or prop.get("type") in ("notice", "hidden", "button", "callout", "curlImport"):
                continue
            values.setdefault(name, prop.get("default"))
            value = values[name]
            choices = [o.get("value") for o in prop.get("options") or [] if "value" in o]
            fixed = prop.get("type") == "options" and choices and not (prop.get("typeOptions") or {}).get("loadOptionsMethod")
            if name in parameters and fixed and not expression(value) and value not in choices:
                wrong.append(f"{name} can't be {json.dumps(value, ensure_ascii=False)}. It is one of {', '.join(map(str, choices[:MOST_OPTIONS]))}")
            elif prop.get("required") and (value in (None, "", []) or isinstance(value, dict) and value.get("__rl") and value.get("value") in (None, "")):
                missing.append(f"{name} ({plain(prop.get('displayName'))}) is needed")
        if names and (unknown := [n for n in parameters if n not in names]):
            wrong.append(f"There is no parameter {', '.join(unknown)}")
        given = node.get("credentials") or {}
        for credential in about.get("credentials") or []:
            if credential.get("required") and credential["name"] not in given and applies(credential, version, values, sure=True):
                there = [f"{c['name']} ({c['id']})" for c in known or [] if c["type"] == credential["name"]]
                missing.append(f"It needs a credential of the type {credential['name']}" + (f". There is {', '.join(there)}" if there else ". The user has to add one in n8n"))
        return wrong, missing

    def outputs(self, kind: str, version: float | None = None) -> list[str]:
        """What kinds of connections begin at a node, such as main or ai_languageModel. Empty: that depends on its settings."""
        if self.is_twin(kind):
            return ["ai_tool"]
        try:
            return _kinds(self.node(kind, version)[0].get("outputs"))
        except UnknownNode:
            return []


def _kinds(plugs: Any) -> list[str]:
    if not isinstance(plugs, list):
        return []
    return [str(p.get("type") if isinstance(p, dict) else p) for p in plugs]


def _plugs(plugs: Any) -> str:
    if isinstance(plugs, str):  # a little program that says it
        kinds = dict.fromkeys(re.findall(r"\b(?:ai_\w+|main)\b", plugs))
        return f"{', '.join(kinds)} (which of them depends on the parameters)" if kinds else ""
    return ", ".join(f"{k}{f' ({p["displayName"]})' if isinstance(p, dict) and p.get('displayName') else ''}{' (required)' if isinstance(p, dict) and p.get('required') else ''}" for k, p in zip(_kinds(plugs), plugs or []))


def _when(thing: dict[str, Any]) -> str:
    """For which values of others it is there."""
    show = {k.lstrip("/"): v for k, v in ((thing.get("displayOptions") or {}).get("show") or {}).items() if not k.startswith("@")}
    return f" [only with {'; '.join(f'{k}: ' + ', '.join(json.dumps(x, ensure_ascii=False) if isinstance(x, dict) else str(x) for x in v[:12]) for k, v in show.items())}]" if show else ""


def _described(prop: dict[str, Any], version: float, values: dict[str, Any], depth: int = 0) -> list[str]:
    kind, name, pad = prop.get("type", ""), prop["name"], "  " * depth
    if kind in ("notice", "hidden", "button", "callout", "curlImport") or depth > 5:
        return []
    about = plain(prop.get("description") or prop.get("displayName"))
    notes = [kind, *(["required"] if prop.get("required") else [])]
    options = prop.get("options") or []
    if kind in ("options", "multiOptions"):
        if (prop.get("typeOptions") or {}).get("loadOptionsMethod"):
            notes.append("its values come from the service: take an ID from the user, or an expression")
        elif there := [o for o in options if applies(o, version, values)]:
            notes.append("one of " + ", ".join(str(o.get("value")) for o in there[:MOST_OPTIONS]) + (", …" if len(there) > MOST_OPTIONS else ""))
    if (default := prop.get("default")) not in (None, "", [], {}) and kind != "resourceLocator":
        notes.append(f"default {json.dumps(default, ensure_ascii=False)[:120]}")
    if kind == "resourceLocator":
        modes = [m["name"] for m in prop.get("modes") or []]
        notes.append(f'give {{"__rl": true, "mode": "{(["id", *modes] if "id" in modes or not modes else modes)[0]}", "value": "…"}} with mode {" or ".join(modes)}')
    if kind in SHAPES:
        notes.append(f"such as {SHAPES[kind]}")
    multiple = (prop.get("typeOptions") or {}).get("multipleValues")
    if hint := plain((prop.get("builderHint") or {}).get("propertyHint")):  # n8n's own, for models
        about += f" Hint: {hint[:600]}"
    out = [f"{pad}- {name} ({'; '.join(notes)}): {about}{_when(prop)}"]
    if kind == "collection":
        for option in options:
            if applies(option, version, values):
                out += _described(option, version, values, depth + 1)
    elif kind == "fixedCollection":
        for option in options:
            if applies(option, version, values):
                out.append(f"{pad}  - {option['name']} ({'list of objects' if multiple else 'object'} with):")
                for field in option.get("values") or []:
                    if applies(field, version, values):
                        out += _described(field, version, values, depth + 2)
    return out
