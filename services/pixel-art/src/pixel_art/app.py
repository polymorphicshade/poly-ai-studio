"""The REST API and SpriteKiln's page. AI Studio's gateway serves /api/... as /api/pixel-art/..., and the page on a port of its own."""

from __future__ import annotations

import json
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from studio_common.agent import Agent, Settings
from studio_common.attachments import AttachmentError, Largest, read_uploads
from studio_common.chats import Chat, NotFound
from studio_common.runs import Busy, Runs

from . import __version__
from .alpha import Alpha
from .comfy import Comfy
from .config import Settings as Config
from .models import Models, read_list
from .page import MAX_UPLOAD, Desk, add_page, keep_picture
from .pictures import Pictures
from .queue import Queue
from .sprites import NoPicture, draw
from .tools import Tool, ToolProblem, Tools
from .work import PixelJob

DESCRIPTION = """Makes pixel art for games: sprites, animations, tiles, and what they need, such as other directions, equipment, palettes and normal maps.

The tools are SpriteKiln's, which run models in ComfyUI and snap the result to a true pixel grid. People use them on its page, and a language model uses
the same ones: Qwen Chat, or one of Anthropic's or OpenRouter's with a key in the settings of AI Studio. `/api/tools` is for programs that know what they want,
and `/api/projects` for asking in your own words."""

FOREVER = {"Cache-Control": "private, max-age=31536000, immutable"}  # a picture never changes
JPEG = {200: {"content": {"image/jpeg": {}}}}
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class NewProject(BaseModel):
    name: Name
    settings: Settings = Field(default_factory=Settings)


class ChangeProject(BaseModel):
    """What is left out stays."""
    name: Name | None = None
    settings: dict[str, Any] | None = Field(None, description="Only the settings that change")


class Show(BaseModel):
    picture: str = Field(description="Its name, such as 12.1 for the first result of run 12")


class Project:
    """A conversation with a name."""

    def __init__(self, folder: Path, settings: Settings | None = None):
        self.folder, self.chat = folder, Chat(folder, settings)
        try:
            self.name = str(json.loads((folder / "project.json").read_text("utf-8"))["name"])
        except (OSError, ValueError, KeyError, TypeError):
            self.name = "Project"

    @property
    def updated(self) -> float:
        return self.chat.entries[-1]["time"] if self.chat.entries else (self.folder / "project.json").stat().st_mtime if (self.folder / "project.json").is_file() else 0

    def save(self) -> None:
        self.chat.save()
        (self.folder / "project.json").write_text(json.dumps({"name": self.name}), "utf-8")


def create_app(config: Config, http_client: Any = None, client: httpx.AsyncClient | None = None, comfy: Comfy | None = None) -> FastAPI:
    """``http_client``, ``client`` and ``comfy``: for tests, instead of the network to the models, to the gateway, and ComfyUI."""
    models = Models(config.models_dir, read_list(config.kiln_dir / "scripts" / "models.json"), config.hf_token, config.offline)
    tools = Tools(config.kiln_dir, config.comfyui_dir / "node_info.json", models)
    web = client or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10), trust_env=False)
    comfy = comfy or Comfy(config)
    queue = Queue(config, tools, comfy, Alpha(config.gateway_url, config.input_dir, web))
    desk, pictures = Desk(), Pictures(queue)
    agent = Agent(config.gateway_url, http_client)
    runs = Runs(agent)
    root = config.data_dir / "projects"
    projects = {folder.name: Project(folder) for folder in root.iterdir() if folder.is_dir()} if root.is_dir() else {}
    for folder in (config.input_dir, config.previews_dir, config.outputs_dir, config.models_dir / "loras" / "own"):
        folder.mkdir(parents=True, exist_ok=True)
    for example in (config.kiln_dir / "example_inputs").glob("*.png"):  # what the tools begin with
        if not (config.input_dir / example.name).is_file():
            shutil.copyfile(example, config.input_dir / example.name)
    for left in config.input_dir.glob(".alpha_*"):
        left.unlink(missing_ok=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        comfy.kill()  # it wouldn't end in time otherwise
        await runs.close()
        await queue.close()
        await comfy.close()
        await agent.close()
        await models.close()
        await web.aclose()

    app = FastAPI(title="Pixel Art", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int | None) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status or getattr(e, "status", 500))

    for error, status in ((NotFound, 404), (Busy, 409), (AttachmentError, None), (ToolProblem, 422), (NoPicture, 422)):
        answers(error, status)

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        """``loaded`` is there while ComfyUI runs, which holds memory then."""
        return {"ok": True, "version": __version__, "loaded": ["SpriteKiln's models"] if comfy.is_running else [], "busy": comfy.is_busy, "waiting": queue.waiting}

    @app.post("/api/unload", tags=["service"], summary="Give the GPU's memory back")
    async def unload(wait: bool = False):
        """Ends ComfyUI. ``wait``: when its work is done. Otherwise the answer is 409 while it works."""
        if comfy.is_busy and not wait:
            raise HTTPException(409, "Pixel Art is making something")
        return {"unloaded": ["SpriteKiln's models"] if await comfy.unload() else [], "vram": None}

    # ------------------------------------------------------------------ tools

    def about(tool: Tool, all_of_it: bool = False) -> dict[str, Any]:
        needs = models.about(tools.needs(tool.graph))
        out = {"id": tool.id, "number": tool.number, "name": tool.name, "description": tool.about, "pictures": [{"key": f.key, "label": f.label} for f in tool.pictures],
               "uses_models": tool.uses_models, "download_gb": needs["gb"], "by_hand": needs["by_hand"]}
        return out | {"settings": [f.shown() for f in tool.fields if f.kind != "image"], "has_seed": bool(tool.seeds), "is_animation": bool(tool.speeds)} if all_of_it else out

    def tool_of(name: str) -> Tool:
        try:
            return tools.get(name)
        except ToolProblem as e:
            raise NotFound(str(e)) from e

    def run_of(name: str) -> dict[str, Any]:
        if (run := queue.get(name)) is None:
            raise NotFound("There is no such run, or it was removed from the history")
        return run

    @app.get("/api/tools", tags=["tools"], summary="What there is")
    def list_tools():
        """``download_gb``: models that would be downloaded first. ``by_hand``: those that only people with an account can download."""
        return [about(tool) for tool in tools.tools.values()]

    @app.get("/api/tools/{tool}", tags=["tools"], summary="A tool with its settings")
    def get_tool(tool: str):
        """``tool`` is its id or its number, such as 01."""
        return about(tool_of(tool), True)

    ready = pictures.ready

    @app.post("/api/tools/{tool}/run", tags=["tools"], status_code=202, summary="Run a tool")
    async def run_tool(tool: str, settings: str = Form("{}", description="Settings that differ from their defaults, as JSON, with the keys from `GET /api/tools/{tool}`: `{\"3.subject\": \"a red potion\"}`. "
                                                                         "For a picture, the name of an earlier result, such as `12.1`, can be given here instead of a file"),
                       pictures: list[UploadFile] = File([], description="Pictures for the tool, in the order of its picture fields"),
                       seed: int | None = Form(None, ge=0, le=2**31 - 1, description="Empty: a random one"), fps: float | None = Form(None, ge=0.5, le=60, description="How fast an animation plays")):
        """The work goes on by itself. `GET /api/runs/{id}` says how far it is, and has the results. Without a picture, a tool that needs one uses SpriteKiln's example."""
        chosen = tool_of(tool)
        try:
            values = json.loads(settings or "{}")
            if not isinstance(values, dict):
                raise ValueError("it has to be an object")
        except ValueError as e:
            raise HTTPException(422, f"settings is not valid JSON: {e}") from e
        if len(pictures) > len(chosen.pictures):
            raise HTTPException(422, f"Tool {chosen.number} takes {len(chosen.pictures) or 'no'} pictures")
        given = {f.key: str(values.pop(f.key)) for f in chosen.pictures if f.key in values}
        for f, upload in zip(chosen.pictures, pictures):
            given[f.key] = keep_picture(config.input_dir, upload.filename or "", await upload.read(MAX_UPLOAD + 1))
        files, values = ready(chosen, given, values)
        return queue.shown(queue.add(chosen, values, files, seed, fps), config.api_base_url)

    @app.get("/api/runs", tags=["runs"], summary="What is being made and what was made, the newest first")
    def list_runs():
        """By people on SpriteKiln's page, by models, and through this API. Without `files`, which each run has."""
        return [queue.shown(run, config.api_base_url, files=False) for run in list(queue.runs.values())[::-1]]

    @app.get("/api/runs/{run}", tags=["runs"], summary="A run")
    def get_run(run: str):
        """`images` are the results, with one pixel for each pixel of the sprite, and `sprites` says more about them. Their `files` have everything that was saved: sheets, GIFs,
        animated PNGs, and descriptions of the frames as Aseprite writes them."""
        return queue.shown(run_of(run), config.api_base_url)

    @app.post("/api/runs/{run}/cancel", tags=["runs"], summary="Stop a run")
    async def cancel_run(run: str):
        found = run_of(run)
        await queue.cancel(found["pid"])
        return queue.shown(found, config.api_base_url)

    @app.delete("/api/runs/{run}", tags=["runs"], status_code=204, summary="Take a run out of the history")
    async def delete_run(run: str):
        """The files stay in the outputs."""
        found = run_of(run)
        await queue.cancel(found["pid"])
        queue.forget([found["pid"]])

    @app.get("/api/runs/{run}/sprites/{number}", tags=["runs"], response_class=Response, responses={200: {"content": {"image/png": {}}}}, summary="A result as a picture")
    def get_sprite(run: str, number: int, preview: bool = False):
        """An animation is its whole sheet. ``preview``: enlarged, as models see it."""
        found = run_of(run)
        sprite, _ = pictures.find(f"{found['n']}.{number}")
        if preview:
            return Response(draw([sprite]), media_type="image/jpeg")
        if not sprite.file.is_file():
            raise NotFound("This file isn't there any more")
        return FileResponse(sprite.file, headers={"Cache-Control": "no-cache"})

    @app.get("/api/runs/{run}/files/{name:path}", tags=["runs"], response_class=FileResponse, summary="One of the files of a run")
    def get_file(run: str, name: str):
        if (file := queue.file(run_of(run), name)) is None:
            raise NotFound("This run has no such file")
        return FileResponse(file)

    @app.post("/api/show", tags=["runs"], status_code=204, summary="Show a result on SpriteKiln's page")
    async def show(what: Show):
        """Wherever it is open."""
        sprite, _ = pictures.find(what.picture)
        number, _, index = sprite.ref.partition(".")
        if not index.isdigit() or (run := queue.get(number)) is None:
            raise HTTPException(422, "Only results can be shown, such as 12.1")
        desk.order(show=run["pid"], index=int(index))

    # ------------------------------------------------------------------ projects

    def project_of(project_id: str) -> Project:
        if project_id not in projects:
            raise NotFound("There is no such project")
        return projects[project_id]

    def shown(project_id: str) -> dict[str, Any]:
        project = project_of(project_id)
        return {"id": project_id, "name": project.name, "updated": project.updated, "settings": project.chat.settings.model_dump(), "chat": project.chat.entries, "run": runs.status(project_id)}

    @app.get("/api/projects", tags=["projects"], summary="All conversations with a model, the one last used first")
    async def list_projects():
        rows = [{"id": i, "name": p.name, "updated": p.updated, "state": runs.status(i)["state"]} for i, p in projects.items()]
        return sorted(rows, key=lambda row: row["updated"], reverse=True)

    @app.post("/api/projects", tags=["projects"], status_code=201, summary="Begin a conversation")
    async def create_project(new: NewProject):
        project_id = uuid.uuid4().hex[:12]
        project = projects[project_id] = Project(root / project_id, new.settings)
        project.name = new.name
        project.save()
        return shown(project_id)

    @app.get("/api/projects/{project_id}", tags=["projects"], summary="A conversation")
    async def get_project(project_id: str):
        """``run`` says what is being done, and ``chat`` is what was asked for and what was done. What was made is in `/api/runs`, whoever made it."""
        return shown(project_id)

    @app.patch("/api/projects/{project_id}", tags=["projects"], summary="Change the name or some of the settings")
    async def patch_project(project_id: str, new: ChangeProject):
        project = project_of(project_id)
        if new.settings is not None:
            try:
                project.chat.settings = project.chat.settings.changed(new.settings)
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
        project.name = new.name or project.name
        project.save()
        return shown(project_id)

    @app.delete("/api/projects/{project_id}", tags=["projects"], status_code=204, summary="Delete a conversation")
    async def delete_project(project_id: str):
        """What was made in it stays."""
        project = project_of(project_id)
        await runs.stop(project_id)
        projects.pop(project_id, None)
        project.chat.delete()
        runs.forget(project_id)

    @app.post("/api/projects/{project_id}/run", tags=["projects"], status_code=202, summary="Ask a model for something")
    async def ask(project_id: str, largest: Largest, prompt: str = Form(..., min_length=1, max_length=20_000, description="What to make or change"),
                  files: list[UploadFile] = File([], description="Up to 8 files: pictures to work with, PDFs and text files of any kind")):
        """The work goes on by itself: ask for the project to follow it. The model knows what is open on SpriteKiln's page, and what it makes appears there."""
        if not prompt.strip():
            raise HTTPException(422, "Write what you want")
        project = project_of(project_id)
        runs.must_be_idle(project_id)
        attached = await read_uploads(files, project.chat.settings.sees, largest=largest)
        given = []
        for upload, read in zip(files, attached):
            if read.is_picture:  # the model sees a JPEG of it, and the tools get the file itself
                await upload.seek(0)
                given.append(keep_picture(config.input_dir, read.name, await upload.read()))
        runs.ask(project_id, project.chat, prompt.strip(), attached, PixelJob(tools, queue, pictures, desk, project.chat, project_id, given))
        return shown(project_id)

    @app.post("/api/projects/{project_id}/stop", tags=["projects"], summary="Stop the work. What was made so far stays")
    async def stop(project_id: str):
        project_of(project_id)
        await runs.stop(project_id)
        return shown(project_id)

    @app.delete("/api/projects/{project_id}/chat", tags=["projects"], summary="Forget what was said")
    async def clear(project_id: str):
        project = project_of(project_id)
        runs.must_be_idle(project_id)
        project.chat.clear()
        return shown(project_id)

    @app.get("/api/projects/{project_id}/images/{name}", tags=["projects"], response_class=FileResponse, responses=JPEG, summary="A picture in the chat")
    async def picture(project_id: str, name: str):
        return FileResponse(project_of(project_id).chat.image(name), media_type="image/jpeg", headers=FOREVER)

    add_page(app, config, tools, queue, desk)
    return app
