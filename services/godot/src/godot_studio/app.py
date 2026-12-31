"""The REST API. AI Studio's gateway serves /api/... as /api/godot/..."""

from __future__ import annotations

import asyncio
import re
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.background import BackgroundTask

from . import __version__
from .config import Settings
from .gateway import GatewayError
from .history import HistoryError, Nested
from .models import PLATFORMS, ChangeGame, NewBuild, NewGame, NewLink, NewModel, NewSprite, NewVersion
from .store import Busy, NotFound, remove
from .studio import Studio
from .worker import WorkerError

DESCRIPTION = """Makes games with Godot.

A coding agent writes a game: Claude Code or OpenCode, in a container of the Code service that has Godot in it. The Blender service builds
its 3D models, and the Pixel Art service makes its sprites. Every version is a commit in a Git repository. A version, or the game as it is now, can be exported for browsers, Windows, Linux and
macOS, and a build for browsers can get an address that everyone can play it at.

To write to the agent, use the Code service with the ID in ``agent``: `POST /api/code/instances/{id}/input`."""

FOREVER = {"Cache-Control": "private, max-age=31536000, immutable"}
ANY = {200: {"content": {"application/zip": {}}}}
PNG = {200: {"content": {"image/png": {}}}}
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".wasm": "application/wasm", ".pck": "application/octet-stream", ".png": "image/png", ".json": "application/json"}
# A model wrote these games, and they come from the same address as AI Studio. In a sandbox, browsers treat them like a page from elsewhere:
# a game can't read or change anything in AI Studio, whoever plays it. The page itself is a stranger to its own files then, so they are for everyone who
# knows the address.
PLAYED = {"Content-Security-Policy": "sandbox allow-scripts allow-pointer-lock allow-orientation-lock allow-forms allow-modals allow-popups allow-downloads",
          "Access-Control-Allow-Origin": "*", "Cross-Origin-Resource-Policy": "cross-origin", "X-Content-Type-Options": "nosniff",
          "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}
# For the same reason, AI Studio can't reach into a game to mute it. This listens for it in there.
MUTE = b"<script>\n" + Path(__file__).with_name("mute.js").read_bytes() + b"</script>"
HEAD = re.compile(rb"<head(\s[^>]*)?>", re.IGNORECASE)


def create_app(config: Settings, transport: Any = None) -> FastAPI:
    """``transport``: for tests, instead of the network."""
    studio = Studio(config, transport)
    store = studio.store

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        studio.start()
        yield
        await studio.close()

    app = FastAPI(title="Godot", version=__version__, description=DESCRIPTION, lifespan=lifespan)
    app.state.studio = studio  # for tests

    def answers(error: type[Exception], status: int) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            code = getattr(e, "status", status)
            return JSONResponse({"detail": str(e)}, code if code < 500 else status)

    for error, status in ((NotFound, 404), (Busy, 409), (Nested, 409), (HistoryError, 500), (WorkerError, 502), (GatewayError, 502)):
        answers(error, status)

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": []}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to other services."""
        return {"unloaded": [], "vram": None}

    @app.get("/api/options", tags=["service"], summary="What games can be exported for, and whether Godot is running")
    async def options():
        """``problem`` says why nothing can be exported, if so."""
        return {"problem": await studio.godot.problem(), "platforms": [{"id": k, "name": v} for k, v in PLATFORMS.items()]}

    # ------------------------------------------------------------------ games

    @app.get("/api/games", tags=["games"], summary="All games, the one last changed first")
    async def games():
        return [{k: g[k] for k in ("id", "name", "created", "updated", "agent")} | {"published": bool(g["link"])} for g in store.list()]

    @app.post("/api/games", tags=["games"], status_code=201, summary="Create a game")
    async def create(new: NewGame):
        """Its ``id`` is also the name of its folder on the server. If its agent can't be started, it is there anyway, and the answer has the reason in ``error``."""
        game, error = await studio.create(new)
        return await studio.shown(game) | {"error": error}

    @app.get("/api/games/{game_id}", tags=["games"], summary="A game")
    async def get(game_id: str):
        """``versions`` and ``builds`` have the newest first, ``changed`` says that there is something which isn't in a version yet, and ``agent`` is the ID of an
        instance in the Code service."""
        return await studio.shown(store.get(game_id))

    @app.patch("/api/games/{game_id}", tags=["games"], summary="Change the name, or who builds the 3D models and makes the pixel art")
    async def change(game_id: str, new: ChangeGame):
        game = store.get(game_id)
        game["name"] = new.name or game["name"]
        if new.assets is not None:
            game["assets"] = new.assets
        store.save(game)
        return await studio.shown(game)

    @app.delete("/api/games/{game_id}", tags=["games"], status_code=204, summary="Delete a game with all its versions, its builds and its agent")
    async def delete(game_id: str):
        """Its 3D models stay as projects in the Blender service, and its pixel art in the Pixel Art service."""
        await studio.delete(game_id)

    @app.post("/api/games/{game_id}/agent", tags=["games"], summary="Give a game another agent")
    async def hire(game_id: str, agent: dict[str, Any]):
        """With the setup of an instance in the Code service. The one it had is stopped. A new one with the same ``home`` and ``cli`` goes on with the conversation."""
        game = store.get(game_id)
        error = await studio.hire(game, agent)
        return await studio.shown(game) | {"error": error}

    # ------------------------------------------------------------------ versions

    @app.get("/api/games/{game_id}/versions", tags=["versions"], summary="The versions of a game, the newest first")
    async def versions(game_id: str):
        return (await studio.shown(store.get(game_id)))["versions"]

    @app.post("/api/games/{game_id}/versions", tags=["versions"], summary="Save the game as it is now")
    async def save(game_id: str, new: NewVersion):
        """``saved`` is null if nothing is different from the newest version."""
        version = await studio.save(store.get(game_id), new.title)
        return {"saved": version and {k: version[k] for k in ("id", "time", "title", "text")}}

    @app.post("/api/games/{game_id}/versions/{version_id}/restore", tags=["versions"], summary="Go back to a version")
    async def restore(game_id: str, version_id: str):
        """It is saved as a new version, so the ones in between stay. What wasn't saved yet becomes a version first."""
        game = store.get(game_id)
        await studio.restore(game, await studio.version(game, version_id))
        return await studio.shown(game)

    @app.get("/api/games/{game_id}/versions/{version_id}/preview", tags=["versions"], response_class=FileResponse, responses=PNG, summary="A picture of a version, three seconds after its start")
    async def preview(game_id: str, version_id: str):
        game = store.get(game_id)
        file = studio.builds.picture_file(game, (await studio.version(game, version_id))["id"])
        if not file.is_file():
            raise NotFound("There is no picture of this version")
        return FileResponse(file, media_type="image/png", headers=FOREVER if version_id != "latest" else {"Cache-Control": "no-cache"})

    @app.get("/api/games/{game_id}/versions/{version_id}/project", tags=["versions"], response_class=FileResponse, responses=ANY, summary="Download the Godot project of a version")
    async def project(game_id: str, version_id: str):
        """A ZIP to open in the Godot editor. ``version_id`` can be ``latest``."""
        game = store.get(game_id)
        version = await studio.version(game, version_id)
        place = Path(tempfile.mkdtemp(prefix="project-"))
        try:
            await store.history(game).archive(version["id"], place / "project.zip", "zip", game["id"])
        except BaseException:
            remove(place)
            raise
        return FileResponse(place / "project.zip", media_type="application/zip", filename=f"{game['id']}-{version['id'][:7]}-project.zip",
                            background=BackgroundTask(asyncio.to_thread, remove, place))

    # ------------------------------------------------------------------ 3D models

    @app.get("/api/games/{game_id}/models", tags=["3D models"], summary="The 3D models that were made for a game")
    async def models(game_id: str):
        return studio.models.shown(store.get(game_id))

    @app.post("/api/games/{game_id}/models", tags=["3D models"], summary="Have a 3D model built or changed, or take one over from the Blender service")
    async def order(game_id: str, new: NewModel):
        """With a ``description``, Blender builds it in the background, and it then is in the game as ``models/<name>.glb``: ask for the models to follow that.
        For one that is there, say what should be different."""
        game = store.get(game_id)
        model = await studio.models.take(game, new.name, new.project) if new.project else studio.models.order(game, new.name, new.description)
        return next(m for m in studio.models.shown(game) if m["slug"] == model["slug"])

    @app.post("/api/games/{game_id}/models/{slug}/update", tags=["3D models"], summary="Take over what was changed in the Blender service")
    async def update(game_id: str, slug: str):
        game = store.get(game_id)
        await studio.models.update(game, slug)
        return next(m for m in studio.models.shown(game) if m["slug"] == slug)

    @app.delete("/api/games/{game_id}/models/{slug}", tags=["3D models"], status_code=204, summary="Remove a 3D model from a game")
    async def drop(game_id: str, slug: str):
        """Scenes that use it don't work any more then. Its project in the Blender service stays."""
        await studio.models.remove(store.get(game_id), slug)

    # ------------------------------------------------------------------ pixel art

    @app.get("/api/games/{game_id}/sprites", tags=["pixel art"], summary="The pixel art that was made for a game")
    async def sprites(game_id: str):
        """``pictures`` has the files in the game. An animation is a sheet, with a SpriteFrames resource for an AnimatedSprite2D in ``frames``."""
        return studio.sprites.shown(store.get(game_id))

    @app.post("/api/games/{game_id}/sprites", tags=["pixel art"], summary="Have pixel art made or changed, or take a picture over from the Pixel Art service")
    async def order_sprite(game_id: str, new: NewSprite):
        """With a ``description``, it is made in the background, and it then is in the game's folder ``pixel_art``: ask for the sprites to follow that. The files are called
        ``<name>.png``, or ``<name>_1.png`` and so on if it is several things. For one that is there, say what should be different."""
        game = store.get(game_id)
        made = await studio.sprites.take(game, new.name, new.picture) if new.picture else studio.sprites.order(game, new.name, new.description, new.like)
        return next(s for s in studio.sprites.shown(game) if s["slug"] == made["slug"])

    @app.post("/api/games/{game_id}/sprites/{slug}/update", tags=["pixel art"], summary="Take over what was changed in the Pixel Art service")
    async def update_sprite(game_id: str, slug: str):
        """The pictures that the last answer in its project is about."""
        game = store.get(game_id)
        await studio.sprites.update(game, slug)
        return next(s for s in studio.sprites.shown(game) if s["slug"] == slug)

    @app.get("/api/games/{game_id}/sprites/{slug}/pictures/{number}", tags=["pixel art"], response_class=FileResponse, responses=PNG, summary="One of the pictures, counted from 1")
    async def sprite_picture(game_id: str, slug: str, number: int):
        """As it was made, whatever the game did with it."""
        return FileResponse(studio.sprites.file(store.get(game_id), slug, number), media_type="image/png", headers={"Cache-Control": "no-cache"})

    @app.delete("/api/games/{game_id}/sprites/{slug}", tags=["pixel art"], status_code=204, summary="Remove pixel art from a game")
    async def drop_sprite(game_id: str, slug: str):
        """Scenes that use it don't work any more then. In the Pixel Art service, it stays."""
        await studio.sprites.remove(store.get(game_id), slug)

    # ------------------------------------------------------------------ builds

    @app.post("/api/games/{game_id}/builds", tags=["builds"], status_code=202, summary="Export a game")
    async def build(game_id: str, new: NewBuild):
        """The work goes on by itself: ask for the game to follow it. The same files aren't exported twice. The last three for each platform are kept."""
        game = store.get(game_id)
        made = await studio.builds.make(game, new.platform, await studio.version(game, new.version) if new.version else None)
        return next(b for b in studio.builds.shown(game) if b["id"] == made["id"])

    @app.get("/api/games/{game_id}/builds/{build_id}/file", tags=["builds"], response_class=FileResponse, responses=ANY, summary="Download an exported game")
    async def build_file(game_id: str, build_id: str):
        """A ZIP. The one for browsers can be uploaded to a web server, or to sites like itch.io."""
        game = store.get(game_id)
        return FileResponse(studio.builds.file(game, build_id), media_type="application/zip", filename=f"{game['id']}-{build_id.partition('-')[0]}.zip")

    @app.put("/api/games/{game_id}/link", tags=["builds"], summary="Let everyone play a build for browsers")
    async def link(game_id: str, new: NewLink):
        """``link.url`` is where, under this API. It needs no password, and stays the same when another build takes its place."""
        game = store.get(game_id)
        studio.builds.link(game, new.build)
        return await studio.shown(game)

    @app.delete("/api/games/{game_id}/link", tags=["builds"], summary="Take it back")
    async def unlink(game_id: str):
        game = store.get(game_id)
        studio.builds.link(game, None)
        return await studio.shown(game)

    @app.get("/api/play/{token}/{name}", tags=["builds"], response_class=Response, responses={200: {"content": {"text/html": {}}}}, summary="Play a game")
    async def play(token: str, name: str, request: Request):
        """The files of a build for browsers. Its address is a secret, and all that is needed."""
        found = studio.builds.play(token, name)
        if isinstance(found, str):
            return RedirectResponse(f"../{found}/{name}", 302, PLAYED | {"Cache-Control": "no-store"})
        headers = PLAYED | {"Cache-Control": "private, max-age=86400", "Vary": "Accept-Encoding"}
        if found.suffix == ".html":
            return HTMLResponse(HEAD.sub(lambda head: head[0] + MUTE, await asyncio.to_thread(found.read_bytes), count=1), headers=headers)
        small = found.with_name(f"{found.name}.gz")
        if small.is_file() and "gzip" in request.headers.get("accept-encoding", "") and "range" not in request.headers:
            found, headers = small, headers | {"Content-Encoding": "gzip"}
        return FileResponse(found, media_type=TYPES.get(Path(name).suffix, "application/octet-stream"), headers=headers)

    return app
