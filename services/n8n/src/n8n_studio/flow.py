"""Changing workflows, and showing them in few words. Nothing here asks n8n: workflows come in and go out as n8n has them."""

from __future__ import annotations

import copy
import json
import uuid
from typing import Any

from .catalog import Catalog, UnknownNode

STEP, LINE = 220, 180    # pixels between nodes
MAIN = "main"
KEYS = ("type", "version", "parameters", "position", "credentials", "disabled", "notes", "on_error", "retry")
ON_ERROR = ("stopWorkflow", "continueRegularOutput", "continueErrorOutput")


class FlowError(ValueError):
    """It can't be done. The message is for models and people."""


def links(connections: dict[str, Any]) -> list[dict[str, Any]]:
    """Every connection: from, output, to, input and type."""
    return [{"from": source, "output": i, "to": end["node"], "input": end.get("index", 0), "type": kind}
            for source, kinds in connections.items() for kind, outputs in kinds.items() for i, ends in enumerate(outputs or []) for end in ends or []]


def connected(all_links: list[dict[str, Any]]) -> dict[str, Any]:
    """The same, as n8n has them."""
    out: dict[str, Any] = {}
    for link in all_links:
        outputs = out.setdefault(link["from"], {}).setdefault(link["type"], [])
        while len(outputs) <= link["output"]:
            outputs.append([])
        end = {"node": link["to"], "type": link["type"], "index": link["input"]}
        if end not in outputs[link["output"]]:
            outputs[link["output"]].append(end)
    return out


def _renamed(value: Any, old: str, new: str) -> Any:
    """Expressions name other nodes, too."""
    if isinstance(value, str):
        for quote in "'\"`":
            value = value.replace(f"$({quote}{old}{quote})", f"$({quote}{new}{quote})").replace(f"$node[{quote}{old}{quote}]", f"$node[{quote}{new}{quote}]")
        return value
    if isinstance(value, dict):
        return {k: _renamed(v, old, new) for k, v in value.items()}
    return [_renamed(v, old, new) for v in value] if isinstance(value, list) else value


def _merged(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in {**old, **new}.items() if v is not None}


def _whole(value: Any, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 100:
        raise FlowError(f"{name} has to be a number from 0 on")
    return value


class Flow:
    """A workflow that is being changed. ``problems`` is what couldn't be done; everything else was."""

    def __init__(self, workflow: dict[str, Any], catalog: Catalog, credentials: list[dict[str, Any]] | None = None):
        self.name = workflow.get("name") or ""
        self.nodes: list[dict[str, Any]] = copy.deepcopy(workflow.get("nodes") or [])
        self.links = links(workflow.get("connections") or {})
        self.settings = dict(workflow.get("settings") or {})
        self.catalog, self.credentials = catalog, credentials or []
        self.problems: list[str] = []
        self.touched: dict[str, None] = {}  # names of nodes, in order
        self.changed = False

    def find(self, name: Any) -> dict[str, Any] | None:
        return next((n for n in self.nodes if n["name"] == name), None)

    def _node(self, name: Any) -> dict[str, Any]:
        if (node := self.find(name)) is None:
            raise FlowError(f"There is no node called {name}")
        return node

    def edit(self, put: list[Any] = (), delete: list[Any] = (), connect: list[Any] = (), disconnect: list[Any] = (), name: str = "", settings: dict[str, Any] | None = None) -> None:
        """First nodes go, then others come or change, and then they are joined."""
        for work, things in ((self._delete, delete), (self._put, put), (self._disconnect, disconnect), (self._connect, connect)):
            for thing in things:
                try:
                    work(thing)
                    self.changed = True
                except (FlowError, UnknownNode) as e:
                    self.problems.append(str(e))
        if name and name != self.name:
            self.name, self.changed = name[:128], True
        if settings:
            self.settings, self.changed = _merged(self.settings, settings), True
        self._arrange()

    def _delete(self, name: Any) -> None:
        self.nodes.remove(self._node(name))
        self.links = [link for link in self.links if name not in (link["from"], link["to"])]
        self.touched.pop(name, None)

    def _put(self, given: Any) -> None:
        if not isinstance(given, dict) or not isinstance(given.get("name"), str) or not given["name"].strip():
            raise FlowError("A node needs a name")
        name = given["name"].strip()
        if unknown := given.keys() - {"name", "new_name", *KEYS}:
            raise FlowError(f"{name}: a node has no {', '.join(sorted(unknown))}. What belongs to its type goes into parameters")
        old = self.find(name)
        if old is None and not given.get("type"):
            raise FlowError(f"{name}: there is no such node, and a new one needs a type")
        node = copy.deepcopy(old) if old else {"id": str(uuid.uuid4()), "name": name, "parameters": {}}
        if (kind := given.get("type")) and kind != node.get("type"):
            row = self.catalog.row(kind)
            node |= {"type": kind, "typeVersion": row.newest}
            if row.type.rpartition(".")[2] in ("webhook", "formTrigger", "chatTrigger", "wait") or row.trigger:
                node.setdefault("webhookId", str(uuid.uuid4()))
        if (version := given.get("version")) is not None:
            self.catalog.node(node["type"], version)
            node["typeVersion"] = version
        if (parameters := given.get("parameters")) is not None:
            if isinstance(parameters, str):  # some models put JSON into a text
                try:
                    parameters = json.loads(parameters)
                except ValueError as e:
                    raise FlowError(f"{name}: parameters has to be an object, not a text") from e
            if not isinstance(parameters, dict):
                raise FlowError(f"{name}: parameters has to be an object")
            node["parameters"] = _merged(node.get("parameters") or {}, parameters)
        if (place := given.get("position")) is not None:
            if not (isinstance(place, list) and len(place) == 2 and all(isinstance(v, (int, float)) for v in place)):
                raise FlowError(f"{name}: position has to be [x, y]")
            node["position"] = [round(v) for v in place]
        if (credentials := given.get("credentials")) is not None:
            node["credentials"] = self._credentials(name, credentials)
        for key in ("disabled", "notes"):
            if key in given:
                node[key] = given[key]
        if (how := given.get("on_error")) is not None:
            if how not in ON_ERROR:
                raise FlowError(f"{name}: on_error is one of {', '.join(ON_ERROR)}")
            node["onError"] = how
        if "retry" in given:
            node["retryOnFail"] = bool(given["retry"])
        new = str(given.get("new_name") or name).strip()
        if new != name and self.find(new):
            raise FlowError(f"{name}: there already is a node called {new}")
        if old:
            self.nodes[self.nodes.index(old)] = node
        else:
            self.nodes.append(node)
        if new != name:
            node["name"] = new
            self.links = [{**link, "from": new if link["from"] == name else link["from"], "to": new if link["to"] == name else link["to"]} for link in self.links]
            for other in self.nodes:
                other["parameters"] = _renamed(other.get("parameters") or {}, name, new)
        self.touched[new] = None

    def _credentials(self, name: str, given: Any) -> dict[str, Any]:
        """``given``: the type and the name or id of one, such as {"telegramApi": "My bot"}. They come out as n8n has them."""
        if not isinstance(given, dict):
            raise FlowError(f'{name}: credentials has to be an object, such as {{"telegramApi": "My bot"}}')
        out = {}
        for kind, which in given.items():
            wanted = {str(v) for v in (which.get("id"), which.get("name")) if v} if isinstance(which, dict) else {str(which)}
            found = next((c for c in self.credentials if c["type"] == kind and {str(c["id"]), c["name"]} & wanted), None)
            if found is None:
                there = [c["name"] for c in self.credentials if c["type"] == kind]
                raise FlowError(f"{name}: there is no credential {' '.join(sorted(wanted))} of the type {kind}. " + (f"There is {', '.join(there)}" if there else "The user has to add one in n8n"))
            out[kind] = {"id": found["id"], "name": found["name"]}
        return out

    def _link(self, given: Any) -> dict[str, Any]:
        if not isinstance(given, dict):
            raise FlowError("A connection needs from and to")
        source, target = self._node(given.get("from")), self._node(given.get("to"))
        kind = given.get("type")
        if not kind:  # a model or a tool can only be joined in one way
            kinds = self.catalog.outputs(source["type"], source.get("typeVersion"))
            kind = kinds[0] if kinds and MAIN not in kinds else MAIN
        return {"from": source["name"], "output": _whole(given.get("output", 0), "output"), "to": target["name"], "input": _whole(given.get("input", 0), "input"), "type": str(kind)}

    def _connect(self, given: Any) -> None:
        link = self._link(given)
        if link["from"] == link["to"] and link["type"] != MAIN:
            raise FlowError(f"{link['from']} can't be joined to itself")
        if link not in self.links:
            self.links.append(link)
            self.touched[link["from"]] = self.touched[link["to"]] = None

    def _disconnect(self, given: Any) -> None:
        link = self._link(given)
        exact = {"from", "to", *(k for k in ("output", "input", "type") if k in given)}
        left = [other for other in self.links if any(other[k] != link[k] for k in exact)]
        if len(left) == len(self.links):
            raise FlowError(f"{link['from']} isn't joined to {link['to']}")
        self.links = left
        self.touched[link["from"]] = self.touched[link["to"]] = None

    # ------------------------------------------------------------------ where nodes are

    def _arrange(self) -> None:
        """Gives a place to the nodes that have none: to the right of what comes before them, and models and tools below the node that they belong to."""
        placed = [n for n in self.nodes if n.get("position")]
        taken = {(n["position"][0], n["position"][1]) for n in placed}

        def free(x: float, y: float, dx: int = 0, dy: int = LINE) -> list[int]:
            while any(abs(x - a) < STEP * 0.8 and abs(y - b) < LINE * 0.8 for a, b in taken):
                x, y = x + dx, y + dy
            taken.add((x, y))
            return [round(x), round(y)]

        waiting = [n for n in self.nodes if not n.get("position")]
        while waiting:
            def ready(node: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
                before = [self.find(link["from"]) for link in self.links if link["to"] == node["name"] and link["type"] == MAIN]
                owners = [self.find(link["to"]) for link in self.links if link["from"] == node["name"] and link["type"] != MAIN]
                return before, owners

            def first(node: dict[str, Any]) -> int:
                before, owners = ready(node)
                around = owners or before
                return sum(not other.get("position") for other in around if other is not node)

            node = min(waiting, key=first)  # min keeps the order in which they came
            waiting.remove(node)
            before, owners = ready(node)
            if at := next((o["position"] for o in owners if o.get("position")), None):
                node["position"] = free(at[0], at[1] + LINE + 40, STEP, 0)
            elif there := [b["position"] for b in before if b.get("position")]:
                node["position"] = free(max(p[0] for p in there) + STEP, min(p[1] for p in there))
            elif taken and not before:
                node["position"] = free(min(x for x, _ in taken), max(y for _, y in taken) + LINE)
            else:
                node["position"] = free(0, 0)

    # ------------------------------------------------------------------ what comes out

    def result(self) -> dict[str, Any]:
        return {"name": self.name, "nodes": self.nodes, "connections": connected(self.links), "settings": self.settings}

    def notes(self, only: set[str] | None = None) -> list[str]:
        """What is still wrong or missing. ``only``: names of nodes."""
        out = []
        inside = {link["to"] for link in self.links} | {link["from"] for link in self.links if link["type"] != MAIN}
        for node in self.nodes:
            if only is not None and node["name"] not in only:
                continue
            wrong, missing = self.catalog.issues(node, self.credentials)
            out += [f"{node['name']}: {said}" for said in (*wrong, *missing)]
            row = self.catalog.rows.get(node["type"])
            if row and not row.trigger and node["name"] not in inside and not node["type"].endswith(("stickyNote", "errorTrigger")):
                out.append(f"{node['name']}: nothing leads to it")
        for name, count in _counted(n["name"] for n in self.nodes):
            if count > 1:
                out.append(f"{count} nodes are called {name}. Each one needs a name of its own")
        return out


def _counted(names: Any) -> list[tuple[str, int]]:
    found: dict[str, int] = {}
    for name in names:
        found[name] = found.get(name, 0) + 1
    return list(found.items())


def checked(workflow: dict[str, Any], catalog: Catalog | None = None) -> dict[str, Any]:
    """A whole workflow that somebody sends, as n8n's page exports it. What n8n gives every node is added: an id, the newest version and a place."""
    nodes, connections = workflow.get("nodes"), workflow.get("connections")
    if not isinstance(nodes, list) or not isinstance(connections, dict):
        raise FlowError("A workflow needs nodes, a list, and connections, an object")
    names = set()
    for node in nodes:
        if not isinstance(node, dict) or not all(isinstance(node.get(k), str) and node[k] for k in ("name", "type")):
            raise FlowError("Each node needs a name and a type")
        if node["name"] in names:
            raise FlowError(f"Two nodes are called {node['name']}")
        names.add(node["name"])
    try:
        ends = {end for link in links(connections) for end in (link["from"], link["to"])}
    except (KeyError, TypeError, AttributeError) as e:
        raise FlowError('The connections have to look like {"Node": {"main": [[{"node": "Next node", "type": "main", "index": 0}]]}}') from e
    if gone := ends - names:
        raise FlowError(f"The connections name nodes that aren't there: {', '.join(sorted(gone))}")
    done = [{"id": str(uuid.uuid4()), "parameters": {}, **node} for node in nodes]
    if catalog:
        for node in done:
            if node.get("typeVersion") is None:
                row = catalog.rows.get(node["type"])
                node["typeVersion"] = row.newest if row else 1
        work = Flow({"nodes": done, "connections": connections}, catalog)
        work._arrange()
        done = work.nodes
    return {**workflow, "nodes": done}


def shown_node(node: dict[str, Any], places: bool = False) -> dict[str, Any]:
    """A node in few words, in the form in which it can be changed."""
    out: dict[str, Any] = {"name": node["name"], "type": node["type"], "version": node.get("typeVersion", 1), "parameters": node.get("parameters") or {}}
    if node.get("credentials"):
        out["credentials"] = {kind: c.get("name") or c.get("id") for kind, c in node["credentials"].items()}
    for key, name in (("disabled", "disabled"), ("notes", "notes"), ("onError", "on_error"), ("retryOnFail", "retry")):
        if node.get(key):
            out[name] = node[key]
    return out | ({"position": node.get("position")} if places else {})


def shown_link(link: dict[str, Any]) -> str:
    extra = [*([f"output {link['output']}"] if link["output"] else []), *([f"input {link['input']}"] if link["input"] else []), *([link["type"]] if link["type"] != MAIN else [])]
    return f"{link['from']} -> {link['to']}" + (f" ({', '.join(extra)})" if extra else "")


def described(workflow: dict[str, Any], most: int = 40_000, only: list[str] | None = None) -> str:
    """A workflow for a model. Long texts in it are only cut if there is no room for all of it."""
    nodes = [shown_node(n, True) for n in workflow.get("nodes") or [] if only is None or n["name"] in only]
    if not nodes:
        return "There are no nodes." if only is None else "There are no such nodes."

    def lines(longest: int) -> list[str]:
        return [json.dumps(_cut(n, longest), ensure_ascii=False) for n in nodes]

    for longest in (10**9, 2000, 400, 80):
        if sum(map(len, found := lines(longest))) <= most:
            break
    short = "\nLong texts were cut. Use read_workflow with nodes to see some of them completely." if longest < 10**9 else ""
    while sum(map(len, found)) > most:
        found.pop()
    if len(found) < len(nodes):
        short += f"\nThere are {len(nodes) - len(found)} more nodes: {', '.join(n['name'] for n in nodes[len(found):])}"[:3000]
    joined = [shown_link(link) for link in links(workflow.get("connections") or {}) if only is None or {link["from"], link["to"]} & set(only)]
    return "Nodes:\n" + "\n".join(found) + "\nConnections:\n" + ("\n".join(joined) or "none") + short


def _cut(value: Any, longest: int) -> Any:
    if isinstance(value, str):
        return value if len(value) <= longest else f"{value[:longest]}… ({len(value) - longest} more characters)"
    if isinstance(value, dict):
        return {k: _cut(v, longest) for k, v in value.items()}
    return [_cut(v, longest) for v in value] if isinstance(value, list) else value


# ------------------------------------------------------------------ runs

def triggers(workflow: dict[str, Any], catalog: Catalog) -> list[dict[str, Any]]:
    """The nodes that can begin a run."""
    def begins(node: dict[str, Any]) -> bool:
        row = catalog.rows.get(node["type"])
        return bool(row and row.trigger) or node["type"].lower().endswith(("trigger", ".webhook"))

    return [n for n in workflow.get("nodes") or [] if begins(n) and not n.get("disabled")]


def items_for(trigger: dict[str, Any], given: Any) -> list[dict[str, Any]] | None:
    """What a trigger would give to the next node, from what somebody wants to try."""
    if given is None:
        return None
    kind = trigger["type"].rpartition(".")[2]
    if isinstance(given, str):
        given = {"sessionId": "test", "action": "sendMessage", "chatInput": given} if kind == "chatTrigger" else {"text": given}
    items = given if isinstance(given, list) else [given]
    if not all(isinstance(item, dict) for item in items):
        raise FlowError("input has to be an object, or a list of objects")
    if kind == "webhook":
        items = [item if "body" in item or "query" in item else {"headers": {}, "params": {}, "query": {}, "body": item} for item in items]
    return items


def outcome(run: dict[str, Any], most: int = 12_000, only: list[str] | None = None) -> dict[str, Any]:
    """What happened in a run: each node with what came out of it, as far as there is room."""
    result = (run.get("data") or {}).get("resultData") or {} if isinstance(run.get("data"), dict) else {}
    out: dict[str, Any] = {"id": str(run.get("id", "")), "workflow": run.get("workflowId"), "status": run.get("status"), "started": run.get("startedAt"), "stopped": run.get("stoppedAt")}
    if error := result.get("error"):
        out["error"] = _error(error)
    names = [n for n in result.get("runData") or {} if only is None or n in only]
    room = most // max(1, len(names))
    out["nodes"] = []
    for name in names:
        for turn in result["runData"][name] or []:
            turn = turn or {}
            row: dict[str, Any] = {"name": name, "status": turn.get("executionStatus"), "ms": turn.get("executionTime")}
            if turn.get("error"):
                row["error"] = _error(turn["error"])
            outputs = [[_item(i) for i in items or [] if i] for kind in (turn.get("data") or {}).values() for items in kind or []]
            row["items"] = [len(items) for items in outputs]
            shown = json.dumps([items[:5] for items in outputs], ensure_ascii=False, default=str)
            if len(shown) <= room:
                row["output"] = [items[:5] for items in outputs]
            else:
                row["output"] = f"{shown[:room]}… ({len(shown) - room} more characters)"
            out["nodes"].append(row)
    return out


def _item(item: dict[str, Any]) -> Any:
    """Of files, only what they are."""
    files = {field: {k: file.get(k) for k in ("fileName", "mimeType", "fileSize") if file.get(k)} for field, file in (item.get("binary") or {}).items()}
    return {**(item.get("json") or {}), **({"(files)": files} if files else {})}


def _error(error: Any) -> str:
    if not isinstance(error, dict):
        return str(error)[:2000]
    node = error.get("node")
    said = ". ".join(dict.fromkeys(str(error[k]).strip().rstrip(".") for k in ("message", "description") if error.get(k)))
    return (f"{node['name']}: " if isinstance(node, dict) and node.get("name") else "") + (said or "It failed")[:2000]

