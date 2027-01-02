"""The REST API. AI Studio's gateway serves /api/... as /api/n8n/..."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from studio_common.agent import Agent, Settings
from studio_common.attachments import AttachmentError, Largest, read_uploads
from studio_common.chats import Chat, NotFound
from studio_common.runs import Busy, Runs

from . import __version__, flow, mcp, tools
from .catalog import Catalog, UnknownNode
from .config import Settings as Config
from .flow import Flow, FlowError
from .n8n import N8n, N8nError
from .tools import Tools, is_on
from .work import Undo, WorkflowJob, take_back

DESCRIPTION = """Builds and runs workflows in n8n, which can use AI Studio's models in a node of their own.

People build workflows on n8n's page. A language model builds in the same ones: Qwen Chat, or one of Anthropic's or OpenRouter's with a key in the
settings of AI Studio. Other programs use this API, and models of other programs the same tools over MCP, at `/api/n8n/mcp`.

`workflow` is n8n's own JSON everywhere: `nodes` and `connections`, as its page exports them."""

FOREVER = {"Cache-Control": "private, max-age=31536000, immutable"}  # a picture never changes
JPEG = {200: {"content": {"image/jpeg": {}}}}
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class Whole(BaseModel):
    """A workflow as n8n's page exports it. Other fields than these are ignored."""
    name: Name
    nodes: list[dict[str, Any]] = Field(default_factory=list, description="Each with `name`, `type`, `typeVersion`, `parameters`, `position` and maybe `credentials`")
    connections: dict[str, Any] = Field(default_factory=dict, description='`{"From": {"main": [[{"node": "To", "type": "main", "index": 0}]]}}`')
    settings: dict[str, Any] = Field(default_factory=lambda: {"executionOrder": "v1"})


class NewWorkflow(Whole):
    chat: Settings = Field(default_factory=Settings, description="Which model works on it, when one is asked to")


class ChangeWorkflow(BaseModel):
    """What is left out stays."""
    name: Name | None = None
    nodes: list[dict[str, Any]] | None = Field(None, description="All of them, with `connections`")
    connections: dict[str, Any] | None = None
    settings: dict[str, Any] | None = Field(None, description="The workflow's settings in n8n")
    chat: dict[str, Any] | None = Field(None, description="Settings of the model that works on it. Only those that change")


class Put(BaseModel):
    model_config = ConfigDict(extra="allow", json_schema_extra=tools.NODE)


class Link(BaseModel):
    model_config = ConfigDict(extra="allow", json_schema_extra=tools.CONNECTION)


class Edit(BaseModel):
    """Changes to a part of a workflow. First nodes are deleted, then others are added or changed, and then they are joined."""
    put: list[Put] = Field(default_factory=list, description="Nodes to add or change, by `name`")
    connect: list[Link] = Field(default_factory=list)
    disconnect: list[Link] = Field(default_factory=list)
    delete: list[str] = Field(default_factory=list, description="Names of nodes")
    name: str = Field("", max_length=128)
    settings: dict[str, Any] | None = None


class Start(BaseModel):
    trigger: str = Field("", description="The name of the trigger to begin with. Not needed if there is one, or a manual one")
    input: Any = Field(None, description="What the trigger gives to the next node: an object, or a list of them. For a webhook it is the body, and for a chat it can be a text. "
                                         "Without it, triggers that wait for something from outside can't begin")
    wait: float = Field(60, ge=0, le=900, description="How many seconds to wait for the end. After that, `status` is still `running`: ask for the run later")


class Switch(BaseModel):
    on: bool


def create_app(config: Config, http_client: Any = None, transport: Any = None) -> FastAPI:
    """``http_client`` and ``transport``: for tests, instead of the network to the models and to n8n."""
    agent, n8n = Agent(config.gateway_url, http_client), N8n(config.n8n_url, transport)
    catalog, runs = Catalog(n8n), Runs(agent)
    chats: dict[str, Chat] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await runs.close()
        await agent.close()
        await n8n.close()

    app = FastAPI(title="n8n", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int | None) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status or getattr(e, "status", 500))

    for error, status in ((NotFound, 404), (UnknownNode, 404), (FlowError, 422), (Busy, 409), (N8nError, None), (AttachmentError, None)):
        answers(error, status)

    def folder(workflow_id: str) -> Path:
        n8n._path(workflow_id)  # it is an id, and nothing else
        return config.data_dir / workflow_id

    def chat_of(workflow_id: str, settings: Settings | None = None) -> Chat:
        if workflow_id not in chats:
            chats[workflow_id] = Chat(folder(workflow_id), settings)
        return chats[workflow_id]

    def undo_of(workflow_id: str) -> Undo:
        return Undo(folder(workflow_id) / "undo")

    def row(workflow: dict[str, Any]) -> dict[str, Any]:
        return {"id": workflow["id"], "name": workflow["name"], "on": is_on(workflow), "updated": workflow.get("updatedAt")}

    def whole(workflow: dict[str, Any]) -> dict[str, Any]:
        """Without the chat. ``published``: whether the version that is on is this one."""
        return row(workflow) | {k: workflow.get(k) for k in ("nodes", "connections", "settings", "versionId")} | {"published": is_on(workflow) and workflow.get("activeVersionId") in (None, workflow.get("versionId"))}

    async def shown(workflow_id: str) -> dict[str, Any]:
        workflow, chat = await n8n.get(workflow_id), chat_of(workflow_id)
        return row(workflow) | {"settings": chat.settings.model_dump(), "chat": chat.entries, "run": runs.status(workflow_id)}

    async def notes(workflow: dict[str, Any]) -> list[str]:
        await catalog.load()
        return Flow(workflow, catalog, await n8n.credentials()).notes()

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        """``problem`` says why n8n can't be used right now, if so."""
        return {"ok": True, "version": __version__, "loaded": [], "problem": await n8n.problem()}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to other services."""
        return {"unloaded": [], "vram": None}

    # ------------------------------------------------------------------ workflows

    @app.get("/api/workflows", tags=["workflows"], summary="All workflows, the one last changed first")
    async def workflows():
        """Without the archived ones. ``on``: its triggers work. ``state``: whether AI Studio's model works on it."""
        return [row(w) | {"state": runs.status(w["id"])["state"]} for w in await n8n.list()]

    @app.post("/api/workflows", tags=["workflows"], status_code=201, summary="Create a workflow, empty or with nodes")
    async def create(new: NewWorkflow):
        """``notes`` says what is wrong or missing in it."""
        if new.nodes:
            await catalog.load()
        given = flow.checked(new.model_dump(include={"nodes", "connections"}), catalog)
        made = await n8n.create(new.name, given["nodes"], given["connections"], new.settings)
        chat_of(made["id"], new.chat).save()
        return whole(made) | {"notes": await notes(made) if new.nodes else []}

    @app.get("/api/workflows/{workflow_id}", tags=["workflows"], summary="A workflow with its nodes")
    async def get(workflow_id: str):
        return whole(await n8n.get(workflow_id))

    @app.patch("/api/workflows/{workflow_id}", tags=["workflows"], summary="Change the name, or replace the nodes")
    async def patch(workflow_id: str, new: ChangeWorkflow):
        """To change single nodes, use ``edit``. A workflow that is on goes on with the version from before until it is published again."""
        runs.must_be_idle(workflow_id)
        workflow = await n8n.get(workflow_id)
        if new.chat is not None:
            chat = chat_of(workflow_id)
            try:
                chat.settings = chat.settings.changed(new.chat)
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
            chat.save()
        changes = {k: v for k, v in new.model_dump(exclude={"chat"}).items() if v is not None}
        if not changes:
            return whole(workflow) | {"notes": []}
        await catalog.load()
        given = flow.checked({k: changes.get(k, workflow[k]) for k in ("nodes", "connections")}, catalog)
        stored = await n8n.store(workflow, {"name": changes.get("name", workflow["name"]), "settings": changes.get("settings", workflow.get("settings") or {}), **given})
        return whole(stored) | {"notes": await notes(stored)}

    @app.post("/api/workflows/{workflow_id}/edit", tags=["workflows"], summary="Add, change, join and delete single nodes")
    async def edit(workflow_id: str, changes: Edit):
        """New nodes get a place and the newest version by themselves. ``problems`` says what couldn't be done, and ``notes`` what is still wrong or missing."""
        runs.must_be_idle(workflow_id)
        await catalog.load()
        credentials, workflow = await n8n.credentials(), await n8n.get(workflow_id)
        work = Flow(workflow, catalog, credentials)
        given = changes.model_dump(exclude_unset=True)
        work.edit(**{k: given.get(k) or [] for k in ("put", "delete", "connect", "disconnect")}, name=changes.name.strip(), settings=changes.settings)
        if work.changed:
            workflow = await n8n.store(workflow, work.result())
        elif work.problems:
            raise HTTPException(422, "Nothing was changed. " + ". ".join(work.problems))
        return whole(workflow) | {"problems": work.problems, "notes": work.notes()}

    @app.post("/api/workflows/{workflow_id}/publish", tags=["workflows"], summary="Switch a workflow on or off")
    async def publish(workflow_id: str, switch: Switch):
        """On: its schedule, webhook and other triggers work by themselves, with the version that there is now."""
        return whole(await (n8n.publish(workflow_id) if switch.on else n8n.unpublish(workflow_id)))

    @app.delete("/api/workflows/{workflow_id}", tags=["workflows"], status_code=204, summary="Archive a workflow")
    async def delete(workflow_id: str):
        """It is switched off. People can get it back in n8n, or delete it there. What was asked for is deleted."""
        await runs.stop(workflow_id)
        await n8n.archive(workflow_id)
        chat_of(workflow_id).delete()
        chats.pop(workflow_id, None)
        runs.forget(workflow_id)

    # ------------------------------------------------------------------ runs

    @app.post("/api/workflows/{workflow_id}/run", tags=["runs"], summary="Run a workflow once, now")
    async def run(workflow_id: str, how: Start):
        """As it is now, also if it is off. The answer has what came out of every node, as ``GET /api/runs/{run}`` does."""
        ids: list[str] = []
        workflow = await n8n.get(workflow_id)
        try:
            return flow.outcome(await tools.run(n8n, catalog, workflow, how.trigger, how.input, how.wait, ids.append), 200_000)
        except N8nError as e:
            if ids and e.status == 404:  # the workflow's settings say so
                return {"id": ids[0], "workflow": workflow_id, "status": "unknown", "nodes": []}
            raise

    @app.get("/api/runs", tags=["runs"], summary="The latest runs, the newest first")
    async def list_runs(workflow: str | None = Query(None, description="Only of this one"), limit: int = Query(20, ge=1, le=100)):
        """Also those that triggers began: ``by`` says what did."""
        return [{"id": str(r["id"]), "workflow": r.get("workflowId"), "name": r.get("workflowName"), "status": r["status"], "started": r.get("startedAt"), "stopped": r.get("stoppedAt"), "by": r.get("mode")}
                for r in await n8n.runs(workflow, limit)]

    @app.get("/api/runs/{run_id}", tags=["runs"], summary="What came out of every node in a run")
    async def get_run(run_id: str, node: list[str] = Query([], description="Only of these, by name"), most: int = Query(200_000, ge=1000, le=5_000_000, description="Characters in all. What is longer is cut")):
        """``status`` is ``new``, ``running``, ``waiting``, ``success``, ``error``, ``canceled`` or ``crashed``. Up to five items of each output are shown, and ``items`` says how many there were."""
        return flow.outcome(await n8n.result(run_id), most, node or None)

    @app.post("/api/runs/{run_id}/stop", tags=["runs"], status_code=204, summary="Stop a run")
    async def stop_run(run_id: str):
        await n8n.stop(run_id)

    # ------------------------------------------------------------------ what there is

    @app.get("/api/nodes", tags=["nodes"], summary="Find nodes")
    async def nodes(q: str = Query("", max_length=200, description="One to four words, such as google sheets. Empty: all nodes"), limit: int = Query(20, ge=1, le=2000)):
        await catalog.load()
        found = catalog.search(q, limit) if q.strip() else [r for r in catalog.rows.values() if not catalog.is_twin(r.type)][:limit]
        return [{"type": r.type, "name": r.name, "description": r.about, "version": r.newest, "trigger": r.trigger, "tool": r.type + "Tool" if r.tool else None} for r in found]

    @app.get("/api/nodes/{node_type:path}", tags=["nodes"], summary="What can be set in a node")
    async def node(node_type: str, version: float | None = None, parameters: str = Query("", description='What is decided already, as JSON, such as `{"resource": "message", "operation": "post"}`. Then `text` has only what belongs to it')):
        """``text`` is for models and people, and ``description`` is n8n's own."""
        await catalog.load()
        try:
            values = json.loads(parameters or "{}")
            assert isinstance(values, dict)
        except (ValueError, AssertionError) as e:
            raise HTTPException(422, "parameters has to be an object in JSON") from e
        about, version = await asyncio.to_thread(catalog.node, node_type, version)
        return {"type": node_type, "version": version, "text": catalog.describe(node_type, version, values), "description": about}

    @app.get("/api/credentials", tags=["nodes"], summary="What the credentials are called")
    async def credentials():
        """Nobody gets to know what is in them. They are added in n8n."""
        return await n8n.credentials()

    # ------------------------------------------------------------------ the model

    @app.get("/api/workflows/{workflow_id}/chat", tags=["model"], summary="What the model was asked for, and what it did")
    async def chat(workflow_id: str):
        """``run`` says what it is doing now. ``settings`` says which model it is: ``PATCH`` the workflow's ``chat`` to change that."""
        return await shown(workflow_id)

    @app.post("/api/workflows/{workflow_id}/ask", tags=["model"], status_code=202, summary="Ask the model to build or change something")
    async def ask(workflow_id: str, largest: Largest, prompt: str = Form(..., min_length=1, max_length=20_000, description="What should happen, or be different"),
                  files: list[UploadFile] = File([], description="Up to 8 files to go by: pictures, PDFs and text files of any kind")):
        """The work goes on by itself: ask for the chat to follow it. Whoever has the workflow open in n8n sees every change."""
        if not prompt.strip():
            raise HTTPException(422, "Write what you want")
        runs.must_be_idle(workflow_id)
        await n8n.get(workflow_id)
        chat = chat_of(workflow_id)
        given = await read_uploads(files, chat.settings.sees, largest=largest)
        runs.ask(workflow_id, chat, prompt.strip(), given, WorkflowJob(n8n, catalog, chat, undo_of(workflow_id), workflow_id))
        return await shown(workflow_id)

    @app.post("/api/workflows/{workflow_id}/stop", tags=["model"], summary="Stop the model. What it did so far stays")
    async def stop(workflow_id: str):
        await runs.stop(workflow_id)
        return await shown(workflow_id)

    @app.post("/api/workflows/{workflow_id}/undo/{undo_id}", tags=["model"], summary="Take back what a request changed")
    async def undo(workflow_id: str, undo_id: str):
        """The workflows become what they were before it, and on or off as before. What was changed since then goes, too: n8n has it in the workflow's history.
        ``undo_id`` is ``undo`` of an answer in the chat."""
        runs.must_be_idle(workflow_id)
        chat, kept = chat_of(workflow_id), undo_of(workflow_id)
        if (before := kept.get(undo_id)) is None:
            raise NotFound("This can't be taken back any more")
        await take_back(n8n, before)
        kept.drop(undo_id)
        for entry in chat.entries:
            if entry.get("undo") == undo_id:
                entry["undo"], entry["undone"] = None, True
        chat.add("user", "I took back what you did there", note=True)
        chat.save()
        return await shown(workflow_id)

    @app.delete("/api/workflows/{workflow_id}/chat", tags=["model"], summary="Forget what was said")
    async def clear(workflow_id: str):
        """The workflow stays as it is. The model begins with what is in it."""
        runs.must_be_idle(workflow_id)
        chat_of(workflow_id).clear()
        return await shown(workflow_id)

    @app.get("/api/workflows/{workflow_id}/images/{name}", tags=["model"], response_class=FileResponse, responses=JPEG, summary="A picture in the chat")
    async def picture(workflow_id: str, name: str):
        return FileResponse(chat_of(workflow_id).image(name), media_type="image/jpeg", headers=FOREVER)

    # ------------------------------------------------------------------ other programs' models

    @app.post("/api/mcp", tags=["mcp"], summary="The Model Context Protocol, for other programs' models", openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object"}}}}})
    async def mcp_message(request: Request):
        """Streamable HTTP without sessions: one JSON-RPC message in each request, answered with JSON. The tools find nodes, and read, change, run and publish workflows."""
        try:
            message = await request.json()
        except ValueError:
            return JSONResponse(mcp._error(None, -32700, "This isn't JSON"), 400)
        mine = Tools(n8n, catalog)
        if isinstance(message, list):  # older versions of the protocol allow several at once
            found = [a for m in message if (a := await mcp.answer(m, mine)) is not None]
            return JSONResponse(found) if found else Response(status_code=202)
        found = await mcp.answer(message, mine)
        return JSONResponse(found) if found is not None else Response(status_code=202)

    @app.get("/api/mcp", tags=["mcp"], include_in_schema=False)
    @app.delete("/api/mcp", tags=["mcp"], include_in_schema=False)
    async def mcp_stream():
        return JSONResponse({"detail": "There are no streams and no sessions here. Send a POST"}, 405, {"Allow": "POST"})

    return app
