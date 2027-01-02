"""The REST API. AI Studio's gateway serves /api/... as /api/draw/..."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from studio_common.agent import Agent, Settings
from studio_common.attachments import AttachmentError, Largest, read_uploads
from studio_common.chats import Chat, NotFound
from studio_common.runs import Busy, Runs

from . import __version__
from .config import Settings as Config
from .excalidash import DashError, ExcaliDash
from .work import DrawingJob, Undo, take_back

DESCRIPTION = """Draws diagrams, wireframes and sketches in ExcaliDash, a home for Excalidraw drawings.

ExcaliDash has the drawings, and people draw in it by hand. A language model draws in the same ones: Qwen Chat, or one of Anthropic's or OpenRouter's
with a key in the settings of AI Studio. It adds, changes and deletes elements, and looks at a picture of the result."""

FOREVER = {"Cache-Control": "private, max-age=31536000, immutable"}  # a picture never changes
JPEG = {200: {"content": {"image/jpeg": {}}}}
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class NewDrawing(BaseModel):
    name: Name
    settings: Settings = Field(default_factory=Settings)


class ChangeDrawing(BaseModel):
    """What is left out stays."""
    name: Name | None = None
    settings: dict[str, Any] | None = Field(None, description="Only the settings that change")


def create_app(config: Config, http_client: Any = None, transport: Any = None) -> FastAPI:
    """``http_client`` and ``transport``: for tests, instead of the network to the models and to ExcaliDash."""
    agent, dash = Agent(config.gateway_url, http_client), ExcaliDash(config.excalidash_url, transport)
    runs = Runs(agent)
    chats: dict[str, Chat] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await runs.close()
        await agent.close()
        await dash.close()

    app = FastAPI(title="Draw", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int | None) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status or getattr(e, "status", 500))

    for error, status in ((NotFound, 404), (Busy, 409), (DashError, None), (AttachmentError, None)):
        answers(error, status)

    def folder(drawing_id: str) -> Path:
        dash._path(drawing_id)  # it is an id, and nothing else
        return config.data_dir / drawing_id

    def chat_of(drawing_id: str, settings: Settings | None = None) -> Chat:
        if drawing_id not in chats:
            chats[drawing_id] = Chat(folder(drawing_id), settings)
        return chats[drawing_id]

    def undo_of(drawing_id: str) -> Undo:
        return Undo(folder(drawing_id) / "undo")

    async def shown(drawing_id: str) -> dict[str, Any]:
        drawing = await dash.get(drawing_id)
        chat = chat_of(drawing_id)
        return {"id": drawing_id, "name": drawing["name"], "updated": drawing.get("updatedAt"), "settings": chat.settings.model_dump(), "chat": chat.entries, "run": runs.status(drawing_id)}

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": []}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to other services."""
        return {"unloaded": [], "vram": None}

    # ------------------------------------------------------------------ drawings

    @app.get("/api/drawings", tags=["drawings"], summary="All drawings, the one last changed first")
    async def drawings():
        """Without those in ExcaliDash's trash."""
        return [{"id": d["id"], "name": d["name"], "updated": d.get("updatedAt"), "state": runs.status(d["id"])["state"]} for d in await dash.list()]

    @app.post("/api/drawings", tags=["drawings"], status_code=201, summary="Create a drawing")
    async def create(new: NewDrawing):
        made = await dash.create(new.name)
        chat_of(made["id"], new.settings).save()
        return await shown(made["id"])

    @app.get("/api/drawings/{drawing_id}", tags=["drawings"], summary="A drawing, with what was asked for")
    async def get(drawing_id: str):
        """``run`` says what is being done, and ``chat`` is what was asked for and what was done. The drawing itself is in ExcaliDash."""
        return await shown(drawing_id)

    @app.patch("/api/drawings/{drawing_id}", tags=["drawings"], summary="Change the name or some of the settings")
    async def patch(drawing_id: str, new: ChangeDrawing):
        await dash.get(drawing_id)
        if new.settings is not None:
            chat = chat_of(drawing_id)
            try:
                chat.settings = chat.settings.changed(new.settings)
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
            chat.save()
        if new.name:
            await dash.rename(drawing_id, new.name)
        return await shown(drawing_id)

    @app.delete("/api/drawings/{drawing_id}", tags=["drawings"], status_code=204, summary="Put a drawing into the trash")
    async def delete(drawing_id: str):
        """It can be taken out again in ExcaliDash. What was asked for is deleted."""
        await runs.stop(drawing_id)
        await dash.discard(drawing_id)
        chat_of(drawing_id).delete()
        chats.pop(drawing_id, None)
        runs.forget(drawing_id)

    # ------------------------------------------------------------------ work

    @app.post("/api/drawings/{drawing_id}/run", tags=["work"], status_code=202, summary="Ask for something to be drawn or changed")
    async def run(drawing_id: str, largest: Largest, prompt: str = Form(..., min_length=1, max_length=20_000, description="What should be there, or be different"),
                  files: list[UploadFile] = File([], description="Up to 8 files to go by: pictures, PDFs and text files of any kind")):
        """The work goes on by itself: ask for the drawing to follow it. Whoever has the drawing open sees every change at once."""
        if not prompt.strip():
            raise HTTPException(422, "Write what you want")
        runs.must_be_idle(drawing_id)
        await dash.get(drawing_id)
        chat = chat_of(drawing_id)
        given = await read_uploads(files, chat.settings.sees, largest=largest)
        runs.ask(drawing_id, chat, prompt.strip(), given, DrawingJob(dash, chat, undo_of(drawing_id), drawing_id))
        return await shown(drawing_id)

    @app.post("/api/drawings/{drawing_id}/stop", tags=["work"], summary="Stop the work. What was drawn so far stays")
    async def stop(drawing_id: str):
        await runs.stop(drawing_id)
        return await shown(drawing_id)

    @app.post("/api/drawings/{drawing_id}/undo/{undo_id}", tags=["work"], summary="Take back what a request changed")
    async def undo(drawing_id: str, undo_id: str):
        """The drawings become what they were before it. What was drawn since then goes, too: ExcaliDash has it in the history of the drawing.
        ``undo_id`` is ``undo`` of an answer in the chat."""
        runs.must_be_idle(drawing_id)
        chat, kept = chat_of(drawing_id), undo_of(drawing_id)
        if (scenes := kept.get(undo_id)) is None:
            raise NotFound("This can't be taken back any more")
        await take_back(dash, scenes)
        kept.drop(undo_id)
        for entry in chat.entries:
            if entry.get("undo") == undo_id:
                entry["undo"], entry["undone"] = None, True
        chat.add("user", "I took back what you did there", note=True)
        chat.save()
        return await shown(drawing_id)

    @app.delete("/api/drawings/{drawing_id}/chat", tags=["work"], summary="Forget what was said")
    async def clear(drawing_id: str):
        """The drawing stays as it is. The model begins with what is in it."""
        runs.must_be_idle(drawing_id)
        chat_of(drawing_id).clear()
        return await shown(drawing_id)

    @app.get("/api/drawings/{drawing_id}/images/{name}", tags=["work"], response_class=FileResponse, responses=JPEG, summary="A picture in the chat")
    async def picture(drawing_id: str, name: str):
        return FileResponse(chat_of(drawing_id).image(name), media_type="image/jpeg", headers=FOREVER)

    return app
