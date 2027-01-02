"""The REST API. AI Studio's gateway serves /api/... as /api/code/..."""

from __future__ import annotations

import asyncio
import contextlib
import json
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, File, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from . import __version__
from .config import Settings
from .docker import DockerError, Terminal
from .instances import LEAVE, Conflict, Instances, NotFound, TooLarge
from .models import ChangeInstance, Input, NewInstance
from .restart import Restart

DESCRIPTION = """Runs coding agents, Claude Code and OpenCode, each in a container of its own.

An instance has two folders of the host: one for its work, and one for its home, with sign-ins, settings, skills and conversations.
They stay when the instance is stopped or deleted. Its terminal goes on when nobody looks at it.

`GET /api/instances/{id}/terminal` is a websocket: binary messages are what the terminal shows and what is typed, and a text message
`{"cols": 120, "rows": 32}` says how large it is. Programs can use `/output` and `/input` instead."""


class NotForAgents:
    """Refuses the agents: with this API, one could use the terminals of the others."""

    def __init__(self, app, instances: Instances):
        self.app, self.instances = app, instances

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or scope["path"] == "/api/health":
            return await self.app(scope, receive, send)
        try:
            refused = JSONResponse({"detail": "Agents can't use this"}, 403) if await self.instances.is_agent((scope.get("client") or ("",))[0]) else None
        except DockerError as e:  # then nobody knows who is asking
            refused = JSONResponse({"detail": f"The network of the agents can't be looked up. {e}"}, 503)
        if refused is None:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        await refused(scope, receive, send)


def create_app(settings: Settings, instances: Instances, restart: Restart | None = None) -> FastAPI:
    restart = restart or Restart(instances.docker)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await restart.close()
        await instances.docker.close()

    app = FastAPI(title="Code", version=__version__, description=DESCRIPTION, lifespan=lifespan)
    app.add_middleware(NotForAgents, instances=instances)

    def answers(error: type[Exception], status: int) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            code = 503 if getattr(e, "status", None) == 503 else status
            return JSONResponse({"detail": str(e)}, code)

    for error, status in ((NotFound, 404), (Conflict, 409), (TooLarge, 413), (DockerError, 502)):
        answers(error, status)

    def shown(instance: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
        return {k: instance.get(k) for k in ("id", "name", "created", "work", "home", "clone", "game", "reverse", "setup")} | {"state": states.get(instance["id"], "stopped")}

    async def one(instance_id: str) -> dict[str, Any]:
        return shown(instances.get(instance_id), await instances.states())

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": []}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to other services."""
        return {"unloaded": [], "vram": None}

    @app.post("/api/restart", tags=["service"], status_code=202, summary="Restart all containers of AI Studio")
    async def restart_all():
        """For the gateway, whose own `POST /api/restart` lets waiting jobs survive it: use that one. The containers of the agents go on."""
        return {"restarting": await restart.begin()}

    @app.get("/api/options", tags=["service"], summary="The folders there are, and what is in the way of starting an instance")
    async def options():
        return {"problem": await instances.problem(), "game_problem": await instances.problem("game"), "reverse_problem": await instances.problem("reverse"),
                "folders": instances.folders(), "local_context": settings.chat_context}

    # ------------------------------------------------------------------ instances

    @app.get("/api/instances", tags=["instances"], summary="All instances, the newest first")
    async def list_instances():
        states = await instances.states()
        return [shown(i, states) for i in sorted(instances._all.values(), key=lambda i: -i["created"])]

    @app.post("/api/instances", tags=["instances"], status_code=201, summary="Create an instance, and start it")
    async def create(new: NewInstance):
        """If it can't be started, it is there anyway, and the answer has the reason in ``error``."""
        instance, error = await instances.create(new), None
        if new.start:
            try:
                await instances.start(instance["id"])
            except (DockerError, Conflict) as e:
                error = str(e)
        try:
            states = await instances.states()
        except DockerError:
            states = {}
        return shown(instance, states) | {"error": error}

    @app.get("/api/instances/{instance_id}", tags=["instances"], summary="An instance")
    async def get(instance_id: str):
        return await one(instance_id)

    @app.patch("/api/instances/{instance_id}", tags=["instances"], summary="Change the name or the setup. The setup counts from the next start")
    async def change(instance_id: str, new: ChangeInstance):
        instances.change(instance_id, new.name, new.setup)
        return await one(instance_id)

    @app.delete("/api/instances/{instance_id}", tags=["instances"], status_code=204, summary="Stop and delete an instance. Its folders stay")
    async def delete(instance_id: str):
        await instances.delete(instance_id)

    @app.post("/api/instances/{instance_id}/start", tags=["instances"], summary="Start an instance, or start it again")
    async def start(instance_id: str):
        """In a new container. The agent goes on with its last conversation in that folder."""
        await instances.start(instance_id)
        return await one(instance_id)

    @app.post("/api/instances/{instance_id}/stop", tags=["instances"], summary="Stop an instance")
    async def stop(instance_id: str):
        await instances.stop(instance_id)
        return await one(instance_id)

    # ------------------------------------------------------------------ attachments

    @app.get("/api/instances/{instance_id}/attachments", tags=["attachments"], summary="The files that were attached")
    async def attachments(instance_id: str):
        """``path`` is where the agent finds a file."""
        return instances.attached(instance_id)

    @app.post("/api/instances/{instance_id}/attachments", tags=["attachments"], status_code=201, summary="Give the agent files")
    async def attach(instance_id: str, files: list[UploadFile] = File(..., max_length=20, description="Any kind of file, up to 20 at once with 500 MB each")):
        """It can read them, but not change them. To tell it about them, give their names to `/input`. If the instance hasn't been started yet, what it begins
        with (`prompt`) mentions them. They are deleted with the instance."""
        return await instances.attach(instance_id, [(f.filename or "file", f.file) for f in files])

    @app.delete("/api/instances/{instance_id}/attachments/{name}", tags=["attachments"], status_code=204, summary="Delete an attached file")
    async def detach(instance_id: str, name: str):
        instances.detach(instance_id, name)

    # ------------------------------------------------------------------ terminal

    @app.get("/api/instances/{instance_id}/output", tags=["terminal"], summary="The text in the terminal")
    async def output(instance_id: str, lines: int = Query(200, ge=0, le=50_000, description="How much of what has scrolled away to add")):
        return {"text": await instances.output(instance_id, lines)}

    @app.post("/api/instances/{instance_id}/input", tags=["terminal"], status_code=204, summary="Type into the terminal")
    async def type_in(instance_id: str, new: Input):
        await instances.input(instance_id, new.text, new.enter, new.key, new.attachments)

    @app.websocket("/api/instances/{instance_id}/terminal")
    async def terminal(ws: WebSocket, instance_id: str, cols: int = 120, rows: int = 32):
        await ws.accept()
        try:
            there = await instances.terminal(instance_id, _limit(cols), _limit(rows))
        except (NotFound, Conflict, DockerError) as e:
            await ws.close(4404 if isinstance(e, NotFound) else 4409, str(e).encode()[:120].decode("utf-8", "ignore"))
            return
        await _connect(ws, there)

    return app


def _limit(size: Any) -> int:
    return max(2, min(500, int(size)))


async def _end(there: Terminal) -> None:
    while await there.read():
        pass


async def _connect(ws: WebSocket, there: Terminal) -> None:
    async def typed():
        with contextlib.suppress(WebSocketDisconnect, OSError):
            while (message := await ws.receive())["type"] == "websocket.receive":
                if message.get("bytes") is not None:
                    await there.write(message["bytes"])
                    continue
                with contextlib.suppress(ValueError, KeyError, TypeError):
                    size = json.loads(message["text"])
                    await there.resize(_limit(size["cols"]), _limit(size["rows"]))

    async def shown():
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            while data := await there.read():
                await ws.send_bytes(data)
            await ws.close(4410, "The terminal has ended")

    tasks = {asyncio.create_task(typed()), asyncio.create_task(shown())}
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.wait(tasks)
        # Otherwise tmux would think that somebody is still looking, for as long as the container runs.
        with contextlib.suppress(OSError, asyncio.TimeoutError):
            await there.write(LEAVE)
            await asyncio.wait_for(_end(there), 1)
        await there.close()
