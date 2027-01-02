"""The REST API. AI Studio's gateway serves /api/... as /api/reverse/..."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

from . import __version__
from .config import Settings
from .files import NotFound, TooLarge, chunks, deleted, opened
from .gateway import GatewayError
from .models import ChangeProject, NewProject
from .studio import Studio

DESCRIPTION = """Finds out what programs do.

A project has the files to look into, and a coding agent that does it: Claude Code or OpenCode, in a container of the Code service that has REA and Ghidra
in it. It reads the files, but isn't meant to run them, and writes what it finds into ``findings.md``.

To write to the agent, use the Code service with the ID in ``agent``: `POST /api/code/instances/{id}/input`."""

ANY = {200: {"content": {"application/octet-stream": {}}}}


def create_app(config: Settings, transport: Any = None) -> FastAPI:
    """``transport``: for tests, instead of the network."""
    studio = Studio(config, transport)
    store = studio.store

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await studio.close()

    app = FastAPI(title="Reverse Engineer", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            code = getattr(e, "status", status)
            return JSONResponse({"detail": str(e)}, code if code < 500 else status)

    for error, status in ((NotFound, 404), (TooLarge, 413), (GatewayError, 502)):
        answers(error, status)

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": []}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to other services."""
        return {"unloaded": [], "vram": None}

    # ------------------------------------------------------------------ projects

    @app.get("/api/projects", tags=["projects"], summary="All projects, the one last changed first")
    async def projects():
        return store.list()

    @app.post("/api/projects", tags=["projects"], status_code=201, summary="Create a project")
    async def create(new: NewProject):
        """Its ``id`` is also the name of its folder on the server. If its agent can't be started, it is there anyway, and the answer has the reason in ``error``."""
        project, error = await studio.create(new)
        return await studio.shown(project) | {"error": error}

    @app.get("/api/projects/{project_id}", tags=["projects"], summary="A project")
    async def get(project_id: str):
        """``targets`` are the files to look into, and ``files`` those that the agent made. ``agent`` is the ID of an instance in the Code service."""
        return await studio.shown(store.get(project_id))

    @app.patch("/api/projects/{project_id}", tags=["projects"], summary="Change the name")
    async def change(project_id: str, new: ChangeProject):
        project = store.get(project_id)
        project["name"] = new.name
        store.save(project)
        return await studio.shown(project)

    @app.delete("/api/projects/{project_id}", tags=["projects"], status_code=204, summary="Delete a project with its files, what was found out, and its agent")
    async def delete(project_id: str):
        await studio.delete(project_id)

    @app.post("/api/projects/{project_id}/agent", tags=["projects"], summary="Give a project another agent")
    async def hire(project_id: str, agent: dict[str, Any]):
        """With the setup of an instance in the Code service. The one it had is stopped. A new one with the same ``cli`` goes on with the conversation."""
        project = store.get(project_id)
        error = await studio.hire(project, agent)
        return await studio.shown(project) | {"error": error}

    # ------------------------------------------------------------------ files

    @app.post("/api/projects/{project_id}/targets", tags=["files"], status_code=201, summary="Add files to look into")
    async def add(project_id: str, files: list[UploadFile] = File(..., max_length=20, description="Any kind of file, up to 20 at once with 500 MB each")):
        """The agent finds them in ``/targets`` right away. ``added`` has their names there: one that is taken gets a number."""
        project = store.get(project_id)
        added = await studio.add(project, [(f.filename or "file", f.file) for f in files])
        return await studio.shown(project) | {"added": added}

    @app.delete("/api/projects/{project_id}/targets/{path:path}", tags=["files"], status_code=204, summary="Remove a file to look into")
    def drop(project_id: str, path: str):
        deleted(store.targets(store.get(project_id)), path)

    @app.get("/api/projects/{project_id}/findings", tags=["files"], summary="What the agent has written down")
    def findings(project_id: str):
        """``text`` is Markdown, and empty if there is nothing yet."""
        return {"text": studio.findings(store.get(project_id))}

    @app.get("/api/projects/{project_id}/files/{path:path}", tags=["files"], response_class=StreamingResponse, responses=ANY, summary="Download a file that the agent made")
    def file(project_id: str, path: str):
        found = opened(store.work(store.get(project_id)), path)
        size = os.fstat(found.fileno()).st_size
        # An agent wrote it, and it comes from the same address as AI Studio: so it is only ever a download.
        return StreamingResponse(chunks(found, size), media_type="application/octet-stream", headers={
            "Content-Length": str(size), "Content-Disposition": f"attachment; filename*=UTF-8''{quote(path.rpartition('/')[2], safe='')}",
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    return app
