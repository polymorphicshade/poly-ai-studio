"""The REST API. AI Studio's gateway serves /api/... as /api/blender/..."""

from __future__ import annotations

import asyncio
import io
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import ValidationError

from studio_common.attachments import AttachmentError, Largest, read_uploads, too_large

from . import __version__
from .agent import Agent
from .config import Settings as Config
from .desktop import NOTHING, Desktop, Viewer
from .history import HistoryError
from .models import ChangeProject, NewProject, Settings, slug
from .runs import Busy, File as Given, Runs
from .store import NotFound, Store
from .worker import Blender, WorkerError

DESCRIPTION = """Builds 3D scenes in Blender from descriptions.

A language model writes the Python code that builds them, looks at pictures of the result, and corrects it: Qwen Chat, or one of Anthropic's or
OpenRouter's with a key in the settings of AI Studio. Blender runs in a container of its own, without a network. You can also open a project in
a Blender that you see and use in the browser: the model then works in the same scene, and you can change it by hand.

Every project is a Git repository, and every request that changes the scene is a commit in it, with the scene (`scene.blend`), a picture
(`preview.png`), a list of its objects (`scene.json`) and the code that was used (`changes.py`)."""

MAX_IMAGES, MAX_SCENE, MAX_FILES = 4, 500 * 2**20, 4
FORMATS = {  # what a version can be downloaded as: type, file name and for whom
    "blend": ("application/x-blender", ".blend", "Blender"),
    "glb": ("model/gltf-binary", ".glb", "Godot, Unreal Engine and web pages (glTF)"),
    "fbx": ("application/octet-stream", ".fbx", "Unity (FBX)"),
    "obj": ("application/zip", "-obj.zip", "Most 3D programs (OBJ)"),
    "stl": ("model/stl", ".stl", "3D printers (STL, in millimetres)"),
    "usdz": ("model/vnd.usdz+zip", ".usdz", "Apple devices and film tools (USD)"),
}
READS = ("blend", "glb", "fbx", "obj", "stl", "ply", "usdz")
FOREVER = {"Cache-Control": "private, max-age=31536000, immutable"}  # a version never changes
PNG = {200: {"content": {"image/png": {}}}}
JPEG = {200: {"content": {"image/jpeg": {}}}}
ANY = {200: {"content": {"application/octet-stream": {}}}}


def _picture(data: bytes) -> bytes:
    """As the models take it."""
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        image.thumbnail((1280, 1280))
        if "A" in image.getbands() or "transparency" in image.info:
            image = image.convert("RGBA")
            image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
        out = io.BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=90)
        return out.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise HTTPException(400, "That file is not a picture that can be read") from e


async def _read(upload: UploadFile, most: int) -> bytes:
    data = await upload.read(most + 1)
    if not data:
        raise HTTPException(400, "The file is empty")
    if len(data) > most:
        raise HTTPException(413, too_large("The file", most))
    return data


async def _models(uploads: list[UploadFile]) -> list[Given]:
    """Files to put into a scene."""
    names = [Path((u.filename or "file").replace("\\", "/")).name for u in uploads]
    kinds = [name.rpartition(".")[2].lower() for name in names]
    if not set(kinds) <= set(READS):
        raise HTTPException(415, f"Blender can read these files here: {', '.join(READS)}")
    if kinds.count("blend") > 1:
        raise HTTPException(422, "Only one .blend at a time: it takes the place of the scene")
    if sum(u.size or 0 for u in uploads) > MAX_SCENE:
        raise HTTPException(413, f"That is too large ({MAX_SCENE // 2**20} MB at most)")
    return [(name[:80], kind, await _read(upload, MAX_SCENE)) for name, kind, upload in zip(names, kinds, uploads)]


def create_app(config: Config, http_client: Any = None) -> FastAPI:
    """``http_client``: for tests, instead of the network."""
    store, blender = Store(config.data_dir), Blender(config.worker_url)
    agent = Agent(config.gateway_url, http_client)
    desktop = Desktop(config.desktop_url, config.stream_url)
    runs = Runs(store, blender, agent, config.timeout, desktop, config.idle)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        runs.start()
        yield
        await runs.close()
        await agent.close()

    app = FastAPI(title="Blender", version=__version__, description=DESCRIPTION, lifespan=lifespan)
    app.state.runs = runs  # for tests

    def answers(error: type[Exception], status: int) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status)

    for error, status in ((NotFound, 404), (WorkerError, 502), (HistoryError, 500), (Busy, 409)):
        answers(error, status)

    @app.exception_handler(AttachmentError)
    async def unreadable(_: Request, e: AttachmentError):
        return JSONResponse({"detail": str(e)}, e.status)

    async def stream(ws: WebSocket) -> None:
        await desktop.stream(ws)

    async def shown(project: dict[str, Any]) -> dict[str, Any]:
        versions = await store.history(project).versions()
        return {**{k: project[k] for k in ("id", "name", "created", "updated", "settings", "chat")}, "versions": versions, "run": runs.status(project["id"])}

    async def version_of(project_id: str, version_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        project = store.get(project_id)
        versions = await store.history(project).versions()
        found = versions[:1] if version_id == "latest" else [v for v in versions if v["id"] == version_id]
        if not found:
            raise NotFound("No such version")
        return project, found[0]

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": []}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to other services."""
        return {"unloaded": [], "vram": None}

    @app.get("/api/options", tags=["service"], summary="The formats, and whether Blender is running")
    async def options():
        """``problem`` says why nothing can be made, if so."""
        return {"problem": await blender.problem(), "formats": [{"id": k, "name": v[2]} for k, v in FORMATS.items()], "reads": READS}

    # ------------------------------------------------------------------ projects

    @app.get("/api/projects", tags=["projects"], summary="All projects, the one last changed first")
    async def projects():
        return [{k: p[k] for k in ("id", "name", "created", "updated")} | {"state": runs.status(p["id"])["state"]} for p in store.list()]

    @app.post("/api/projects", tags=["projects"], status_code=201, summary="Create a project")
    async def create(new: NewProject):
        """Its ``id`` is also the name of its folder, a Git repository, on the server."""
        return await shown(await store.create(new.name, new.settings))

    @app.get("/api/projects/{project_id}", tags=["projects"], summary="A project")
    async def get(project_id: str):
        """``run`` says what is being done, ``versions`` has the newest first, and ``chat`` is what was asked for and what was done."""
        return await shown(store.get(project_id))

    @app.patch("/api/projects/{project_id}", tags=["projects"], summary="Change the name or some of the settings")
    async def change(project_id: str, new: ChangeProject):
        project = store.get(project_id)
        if new.settings is not None:
            before = project["settings"]
            if new.settings.get("provider", before["provider"]) != before["provider"]:
                before = before | {"model": ""}  # one provider's name means something else to another one, such as a download
            try:
                project["settings"] = Settings(**before | new.settings).model_dump()
            except ValidationError as e:
                raise HTTPException(422, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}".removeprefix(": ") for x in e.errors())) from e
        project["name"] = new.name or project["name"]
        store.save(project)
        return await shown(project)

    @app.delete("/api/projects/{project_id}", tags=["projects"], status_code=204, summary="Delete a project with all its versions")
    async def delete(project_id: str):
        store.get(project_id)
        await runs.leave(project_id)
        store.delete(project_id)

    # ------------------------------------------------------------------ work

    @app.post("/api/projects/{project_id}/run", tags=["work"], status_code=202, summary="Ask for something to be built or changed")
    async def run(project_id: str, largest: Largest, prompt: str = Form(..., min_length=1, max_length=20_000, description="What should be there, or be different"),
                  images: list[UploadFile] = File([], description="Up to 4 pictures of what it should look like"),
                  files: list[UploadFile] = File([], description="Up to 4 models to work on, 500 MB together. A .blend takes the place of the scene. GLB, FBX, OBJ, STL, PLY and USDZ are added to it"),
                  documents: list[UploadFile] = File([], description="Up to 8 other files to go by: PDFs and text files of any kind, such as notes or a list of sizes")):
        """The work goes on by itself: ask for the project to follow it. ``files`` are put into the scene first, which makes a version. If the
        scene has changed at the end, there is another one."""
        if not prompt.strip():
            raise HTTPException(422, "Write what you want")
        if len(images) > MAX_IMAGES:
            raise HTTPException(422, f"{MAX_IMAGES} pictures at most")
        if len(files) > MAX_FILES:
            raise HTTPException(422, f"{MAX_FILES} files at most")
        given = await _models(files)
        pictures = [await asyncio.to_thread(_picture, await _read(i, largest)) for i in images]
        project = store.get(project_id)
        runs.must_be_idle(project_id)
        read = await read_uploads(documents, project["settings"].get("sees", True), largest=largest)
        runs.ask(project, prompt.strip(), pictures, given, read)
        return await shown(project)

    @app.post("/api/projects/{project_id}/stop", tags=["work"], summary="Stop the work. What was done so far becomes a version")
    async def stop(project_id: str):
        project = store.get(project_id)
        await runs.stop(project_id)
        return await shown(project)

    @app.get("/api/projects/{project_id}/images/{name}", tags=["work"], response_class=FileResponse, responses=JPEG, summary="A picture in the chat")
    async def image(project_id: str, name: str):
        return FileResponse(store.image(store.get(project_id), name), media_type="image/jpeg", headers=FOREVER)

    @app.post("/api/projects/{project_id}/files", tags=["work"], summary="Put a model of your own into the scene")
    async def add_file(project_id: str, file: UploadFile = File(..., description="A .blend takes the place of the scene. GLB, FBX, OBJ, STL, PLY and USDZ are added to it")):
        """It becomes a new version."""
        [(name, kind, data)] = await _models([file])
        project = store.get(project_id)
        await runs.add_file(project, name, kind, data)
        return await shown(project)

    # ------------------------------------------------------------------ Blender in the browser

    @app.get("/api/desktop", tags=["desktop"], summary="The Blender that you can see and use")
    async def desktop_state():
        """``project`` is the one that is open in it, and ``changed`` says that there are changes which aren't a version yet. ``problem`` says why it can't be used,
        if so. Browsers only show it on a page they got over https: ``https_port`` is AI Studio's, 0 if there is none."""
        problem = None
        try:
            state = await desktop.state()
        except WorkerError as e:
            state, problem = NOTHING, str(e)
        return {"problem": problem, "https_port": config.https_port, "saving": runs.saving, "changed": state["touched"], **{k: state[k] for k in ("running", "starting", "busy", "project")}}

    @app.delete("/api/desktop", tags=["desktop"], status_code=204, summary="Close Blender")
    async def close_desktop():
        """This frees its GPU memory. Changes become a version first."""
        await runs.close_desktop()

    @app.post("/api/projects/{project_id}/desktop", tags=["desktop"], status_code=204, summary="Open a project in Blender")
    async def open_desktop(project_id: str):
        """If another one is open, its changes become a version first. To see it: ``/api/desktop/view/``. While it is open, models work in it, too."""
        await runs.open_desktop(store.get(project_id))

    @app.post("/api/projects/{project_id}/save", tags=["desktop"], summary="Make a version of what was changed in Blender by hand")
    async def save_desktop(project_id: str):
        """Ctrl+S in Blender does the same, and so does every request to a model before it begins."""
        project = store.get(project_id)
        await runs.save_desktop(project)
        return await shown(project)

    app.add_api_websocket_route("/api/desktop/view/api/websockets", stream)

    @app.get("/api/desktop/view/api/status", include_in_schema=False)
    async def stream_status():
        """What Selkies' page wants to know first."""
        return {"current_mode": "websockets", "available_modes": ["websockets"], "enable_dual_mode": False, "ui_layout": "default", "ui_layout_allowed": ["default"], "pelorus": False}

    if config.viewer_dir.is_dir():  # it is part of the image
        app.mount("/api/desktop/view", Viewer(config.viewer_dir))

    # ------------------------------------------------------------------ versions

    @app.post("/api/projects/{project_id}/versions/{version_id}/restore", tags=["versions"], summary="Go back to a version")
    async def restore(project_id: str, version_id: str):
        """It is stored as a new version, so the ones in between stay."""
        project, version = await version_of(project_id, version_id)
        await runs.restore(project, version)
        return await shown(project)

    @app.get("/api/projects/{project_id}/versions/{version_id}/preview", tags=["versions"], response_class=Response, responses=PNG, summary="The picture of a version")
    async def preview(project_id: str, version_id: str):
        project, version = await version_of(project_id, version_id)
        picture = await store.history(project).read(version["id"], "preview.png")
        if not picture:
            raise NotFound("This version has no picture")
        return Response(picture, media_type="image/png", headers=FOREVER if version_id != "latest" else {"Cache-Control": "no-cache"})

    @app.get("/api/projects/{project_id}/versions/{version_id}/code", tags=["versions"], response_class=Response, responses={200: {"content": {"text/plain": {}}}},
             summary="The code that made a version from the one before")
    async def code(project_id: str, version_id: str):
        project, version = await version_of(project_id, version_id)
        return Response(await store.history(project).read(version["id"], "changes.py") or b"", media_type="text/plain; charset=utf-8")

    @app.get("/api/projects/{project_id}/versions/{version_id}/files/{format}", tags=["versions"], response_class=Response, responses=ANY, summary="Download a version")
    async def download(project_id: str, version_id: str, format: str):
        """``version_id`` can be ``latest``. ``/api/options`` has the formats: fbx for Unity, glb for Godot, blend, obj, stl and usdz."""
        if format not in FORMATS:
            raise HTTPException(404, f"The formats are {', '.join(FORMATS)}")
        project, version = await version_of(project_id, version_id)
        data = await store.history(project).read(version["id"], "scene.blend")
        if data is None:
            raise NotFound("This version has no scene")
        name = slug(project["name"])
        if format != "blend":
            data = await runs.export(data, format, name)
        media_type, ending, _ = FORMATS[format]
        # Nothing in here is ours, so no browser should open it.
        headers = {"Content-Disposition": f'attachment; filename="{name}-{version["id"][:7]}{ending}"', "X-Content-Type-Options": "nosniff"}
        return Response(data, media_type=media_type, headers=headers)

    return app
