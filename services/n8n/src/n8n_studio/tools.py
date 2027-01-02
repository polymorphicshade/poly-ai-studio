"""What a model can do in n8n: the same for the one in AI Studio's chat and for those of other programs, over MCP."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from studio_common.agent import Report, ToolError, tool

from . import flow
from .catalog import Catalog, UnknownNode
from .flow import Flow, FlowError
from .n8n import OVER, N8n, N8nError

PATIENCE = 120   # seconds for a test run
WAITS = 2        # seconds until a run that waits for something counts as waiting

OPEN = {"type": "string", "description": "The id of the workflow. Leave it out for the one that the user has open"}
GIVEN = {"type": "string", "description": "The id of the workflow"}
NODE = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "What it is called in the workflow, such as Send the summary. If there is a node with this name, it is changed, and what you leave out stays as it is. If not, it is a new one"},
        "new_name": {"type": "string", "description": "To call it something else. Expressions that name it are changed, too"},
        "type": {"type": "string", "description": "As find_nodes gives it, such as n8n-nodes-base.httpRequest. Needed for new ones"},
        "version": {"type": "number", "description": "The newest one unless you say something else"},
        "parameters": {"type": "object", "description": "As read_node describes them. Those you leave out stay as they are, and null takes one away. An expression is a text that begins with =, such as ={{ $json.title }}"},
        "credentials": {"type": "object", "description": 'Types and names from list_credentials, such as {"telegramApi": "My bot"}'},
        "position": {"type": "array", "items": {"type": "number"}, "description": "[x, y]. Leave it out for new ones: they get a good place by themselves"},
        "disabled": {"type": "boolean"},
        "notes": {"type": "string"},
        "on_error": {"type": "string", "enum": list(flow.ON_ERROR), "description": "What happens when it fails. continueErrorOutput gives it a second output for failures"},
        "retry": {"type": "boolean", "description": "Try again when it fails"},
    },
    "required": ["name"],
}
CONNECTION = {
    "type": "object",
    "properties": {
        "from": {"type": "string", "description": "The name of the node that gives something"},
        "to": {"type": "string", "description": "The name of the node that gets it. For a chat model, a memory or a tool, that is the AI Agent"},
        "output": {"type": "integer", "description": "Which output, from 0 on. An If has 0 for true and 1 for false"},
        "input": {"type": "integer", "description": "Which input, from 0 on. A Merge has several"},
        "type": {"type": "string", "description": "Such as main, ai_languageModel, ai_tool or ai_memory. It is found by itself"},
    },
    "required": ["from", "to"],
}


def definitions(is_open: bool) -> list[dict[str, Any]]:
    """``is_open``: a person has a workflow open, which is meant if a tool isn't told another one."""
    workflow = {"workflow": OPEN if is_open else GIVEN}
    needed = [] if is_open else ["workflow"]
    return [
        tool("find_nodes", "Looks for nodes in everything that n8n has, by what they are for. Gives you their types.", {"query": {"type": "string", "description": "One to four words, such as google sheets, schedule or http request"}}),
        tool("read_node", "Tells you what can be set in a node. Read it before you use a node for the first time. Say what resource and operation will be, to see only what belongs to them.", {
            "type": {"type": "string"}, "version": {"type": "number", "description": "The newest one unless you say something else"},
            "parameters": {"type": "object", "description": 'What is decided already, such as {"resource": "message", "operation": "post"}'}}, ["type"]),
        tool("edit_workflow", "Adds, changes, joins and deletes nodes, all at once. What can't be done is left out, and you are told why. It also tells you what is still wrong or missing in the nodes that you changed.", {
            **workflow,
            "title": {"type": "string", "description": "What it does, for the user, in a few words, e.g. \"Add the daily trigger\""},
            "put": {"type": "array", "items": NODE, "description": "Nodes to add or change"},
            "connect": {"type": "array", "items": CONNECTION, "description": "Connections to add, also between nodes that are new"},
            "disconnect": {"type": "array", "items": CONNECTION, "description": "Connections to take away"},
            "delete": {"type": "array", "items": {"type": "string"}, "description": "Names of nodes to delete, with their connections"},
            "name": {"type": "string", "description": "Another name for the workflow"},
            "settings": {"type": "object", "description": 'Of the workflow, such as {"timezone": "Europe/Berlin"}'}}, [*needed, "title"]),
        tool("read_workflow", "Shows you a workflow as it is now, with its nodes and connections.", {**workflow, "nodes": {"type": "array", "items": {"type": "string"}, "description": "Names of nodes, for a part of a large workflow"}}, needed),
        tool("run_workflow", "Runs a workflow once, now, as it is, and gives you what came out of every node. This really does what the nodes do, such as sending messages.", {
            **workflow,
            "trigger": {"type": "string", "description": "The name of the trigger to begin with, if there are several"},
            "input": {"description": "What the trigger gets, as an object, or a list of them. For a webhook it is the body, and for a chat the message. Needed for triggers that wait for something from outside"}}, needed),
        tool("read_run", "Gives you what came out of the nodes in a run.", {"run": {"type": "string", "description": "Its id"}, "nodes": {"type": "array", "items": {"type": "string"}, "description": "Names of nodes, to see more of what they gave"}}, ["run"]),
        tool("list_runs", "Lists the latest runs of a workflow, also those that its triggers began, with their ids and how they ended.", workflow, needed),
        tool("publish_workflow", "Switches a workflow on, so that its schedule, webhook or other triggers work by themselves, or off. After a change, a workflow that is on goes on with the old version until you publish it again.", {
            **workflow, "on": {"type": "boolean"}}, [*needed, "on"]),
        tool("list_credentials", "Lists the accounts and keys that the user has added to n8n, with their names and types. You can't see what is in them, and can't add any."),
        tool("list_workflows", "Lists all workflows, with their ids and names."),
        tool("create_workflow", "Makes another, empty workflow." + (" Only if the user wants a separate one." if is_open else ""), {"name": {"type": "string", "description": "A short name that says what it does"}}),
    ]


def _list(value: Any, name: str) -> list[Any]:
    if isinstance(value, str) and value.strip().startswith(("[", "{")):  # some models put JSON into a text
        try:
            value = json.loads(value)
        except ValueError as e:
            raise ToolError(f"{name} has to be a list, not a text") from e
    if value and not isinstance(value, list):
        value = [value]
    return value or []


def is_on(workflow: dict[str, Any]) -> bool:
    return bool(workflow.get("activeVersionId") or workflow.get("active"))


async def run(n8n: N8n, catalog: Catalog, workflow: dict[str, Any], trigger: str = "", given: Any = None, patience: float = PATIENCE, begun: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    """Runs a workflow and waits for it. ``begun`` is told the run's id. If it is stopped while it waits, so is the run."""
    await catalog.load()
    there = flow.triggers(workflow, catalog)
    if not there:
        raise FlowError("Nothing in this workflow can begin a run. Add a trigger, such as n8n-nodes-base.manualTrigger")
    if trigger:
        if not (chosen := next((t for t in there if t["name"] == trigger), None)):
            raise FlowError(f"There is no trigger {trigger}. There is {', '.join(t['name'] for t in there)}")
    else:
        chosen = there[0] if len(there) == 1 else next((t for t in there if t["type"].endswith("manualTrigger")), None)
        if chosen is None:
            raise FlowError(f"Say which trigger to begin with: {', '.join(t['name'] for t in there)}")
    execution = await n8n.run(workflow["id"], chosen["name"], flow.items_for(chosen, given))
    if execution is None:
        raise FlowError(f"{chosen['name']} waits for something from outside now. To try it without that, give an input")
    begun(execution)
    end, pause, waited = time.monotonic() + patience, 0.3, 0
    try:
        while True:
            got = await n8n.result(execution)
            waited = waited + 1 if got["status"] == "waiting" else 0
            if got["status"] in OVER or waited > WAITS or time.monotonic() >= end:
                return got
            await asyncio.sleep(pause)
            pause = min(pause * 1.4, 2)
    except asyncio.CancelledError:
        await asyncio.shield(_stop(n8n, execution))
        raise


async def _stop(n8n: N8n, execution: str) -> None:
    try:
        await n8n.stop(execution)
    except N8nError:  # it was over already
        pass


class Tools:
    """What the tools do. Whoever wants to take changes back gets told of them: see ``changing``."""

    def __init__(self, n8n: N8n, catalog: Catalog, workflow: str = ""):
        """``workflow``: the one that is open."""
        self.n8n, self.catalog, self.open = n8n, catalog, workflow

    def changing(self, before: dict[str, Any] | None, now: dict[str, Any]) -> None:
        """A workflow was changed. ``before``: what it was, or nothing if it is a new one."""

    async def use(self, name: str, given: dict[str, Any], report: Report) -> str:
        """Returns what the model is told. Raises ToolError if it can't be done, and N8nError if n8n is gone."""
        try:
            return await self._use(name, given, report)
        except (FlowError, UnknownNode) as e:
            raise ToolError(str(e)) from e
        except N8nError as e:
            if e.status in (400, 403, 404, 409):
                raise ToolError(str(e)) from e
            raise

    def _which(self, given: dict[str, Any]) -> str:
        workflow = given.get("workflow") or self.open
        if not isinstance(workflow, str) or not workflow:
            raise ToolError("workflow is missing: the id of one of those that list_workflows gives you")
        return workflow

    async def _use(self, name: str, given: dict[str, Any], report: Report) -> str:
        match name:
            case "find_nodes":
                await self.catalog.load()
                report(doing=f"Look for nodes: {given.get('query')}")
                found = self.catalog.search(str(given.get("query") or ""))
                return "\n".join(map(self.catalog.line, found)) or "Nothing was found. Try other words, or use n8n-nodes-base.httpRequest for the service's API"
            case "read_node":
                await self.catalog.load()
                kind, values = str(given.get("type") or ""), given.get("parameters")
                report(doing=f"Read about {kind.rpartition('.')[2]}")
                return self.catalog.describe(kind, given.get("version"), values if isinstance(values, dict) else None)
            case "edit_workflow":
                return await self._edit(self._which(given), given, report)
            case "read_workflow":
                report(doing="Read the workflow")
                workflow = await self.n8n.get(self._which(given))
                return f"{workflow['name']} (id {workflow['id']}, {'on' if is_on(workflow) else 'off'})\n" + flow.described(workflow, only=_list(given.get("nodes"), "nodes") or None)
            case "run_workflow":
                return await self._run(self._which(given), given, report)
            case "read_run":
                report(doing="Read what came out")
                only = _list(given.get("nodes"), "nodes")
                return json.dumps(flow.outcome(await self.n8n.result(str(given.get("run") or "")), 30_000, only or None), ensure_ascii=False)
            case "list_runs":
                report(doing="List the runs")
                rows = await self.n8n.runs(self._which(given))
                return "\n".join(json.dumps({"run": str(r["id"]), "status": r["status"], "started": r.get("startedAt"), "by": r.get("mode")}) for r in rows) or "It hasn't run yet"
            case "publish_workflow":
                return await self._publish(self._which(given), given.get("on") is not False, report)
            case "list_credentials":
                report(doing="List the credentials")
                return "\n".join(json.dumps({"name": c["name"], "type": c["type"]}, ensure_ascii=False) for c in await self.n8n.credentials()) or "There are none. The user has to add them in n8n"
            case "list_workflows":
                report(doing="List the workflows")
                return "\n".join(json.dumps({"id": w["id"], "name": w["name"], "on": is_on(w)}, ensure_ascii=False) for w in await self.n8n.list()) or "There are none"
            case "create_workflow":
                title = " ".join(str(given.get("name") or "").split())[:128]
                if not title:
                    raise ToolError("The name is missing")
                made = await self.n8n.create(title)
                self.changing(None, made)
                report(step={"kind": "do", "text": f"Create the workflow {title}", "ok": True})
                return f"Its id is {made['id']}"
        raise ToolError(f"There is no tool called {name}")

    async def _edit(self, workflow_id: str, given: dict[str, Any], report: Report) -> str:
        title = str(given.get("title") or "Change the workflow")[:120]
        put, connect, disconnect, delete = (_list(given.get(k), k) for k in ("put", "connect", "disconnect", "delete"))
        settings = given.get("settings") if isinstance(given.get("settings"), dict) else None
        name = given.get("name") if isinstance(given.get("name"), str) else ""
        if not (put or connect or disconnect or delete or settings or name):
            raise ToolError("There is nothing to do: give it put, connect, disconnect, delete, name or settings")
        report(doing=title)
        await self.catalog.load()
        credentials = await self.n8n.credentials()
        before = await self.n8n.get(workflow_id)  # right before it is stored, so that nobody's work gets lost
        work = Flow(before, self.catalog, credentials)
        work.edit(put, delete, connect, disconnect, name, settings)
        if work.changed:
            self.changing(before, await self.n8n.store(before, work.result()))
        report(step={"kind": "do", "text": title, "output": "\n".join(work.problems), "ok": not work.problems})
        problems = [f"- {p}" for p in work.problems]
        if not work.changed:
            raise ToolError("\n".join(["Nothing was changed.", *problems]))
        notes = [f"- {n}" for n in work.notes(set(work.touched))[:40]]
        on = ["It is on, and goes on with the version from before until you publish it again."] if is_on(before) else []
        return "\n".join(["Done, except for:" if problems else "Done.", *problems, *(["Still to do:", *notes] if notes else []), *on])

    async def _run(self, workflow_id: str, given: dict[str, Any], report: Report) -> str:
        report(doing="Run the workflow")
        workflow, begun = await self.n8n.get(workflow_id), []
        try:
            got = await run(self.n8n, self.catalog, workflow, str(given.get("trigger") or ""), given.get("input"), begun=begun.append)
        except N8nError as e:
            if e.status == 404 and begun:
                raise ToolError("It ran, but this workflow's settings don't keep its runs, so nobody knows what came out") from e
            raise
        out = flow.outcome(got)
        good = got["status"] == "success"
        report(step={"kind": "do", "text": "Run the workflow", "output": "" if good else out.get("error") or f"It is {got['status']}", "ok": good})
        more = "" if got["status"] in OVER else "\nIt isn't over yet. Use read_run later to see how it ended."
        return json.dumps(out, ensure_ascii=False) + more

    async def _publish(self, workflow_id: str, on: bool, report: Report) -> str:
        before = await self.n8n.get(workflow_id)
        self.changing(before, await (self.n8n.publish(workflow_id, before["versionId"]) if on else self.n8n.unpublish(workflow_id)))
        report(step={"kind": "do", "text": f"Switch {before['name']} {'on' if on else 'off'}", "ok": True})
        return f"It is {'on' if on else 'off'} now."
