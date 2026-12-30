"""SpriteKiln's own page, on a port of its own. It believes that it talks to ComfyUI, and gets the few answers that it needs from here:
so it works while ComfyUI isn't running, and shows what models and the API make, too. web/studio.js is what is added to it."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image

from .config import Settings
from .queue import Queue
from .tools import ToolProblem, Tools

FRESH = {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}
MAX_UPLOAD = 50 * 2**20
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
RECENT = 90            # seconds that a page counts as open after it was last heard: browsers let hidden ones speak once a minute
MOST_BEHIND = 300      # messages that a slow page may lag behind
BOOT = re.compile(r"^boot\(\);\s*\Z", re.M)
SCRIPT = '<script src="app.js"></script>'


@dataclass
class Desk:
    """What is on people's screens, and what models have put there."""
    number: int = 0
    orders: list[tuple[int, dict[str, Any]]] = field(default_factory=list)
    seen: dict[str, Any] = field(default_factory=dict)   # what the page last used says about itself
    when: float = 0

    def order(self, **what: Any) -> None:
        self.number += 1
        self.orders = [*self.orders, (self.number, what)][-50:]

    @property
    def now(self) -> dict[str, Any]:
        return self.seen if time.monotonic() - self.when < RECENT else {}

    @property
    def is_open(self) -> bool:
        return bool(self.now)


def add_page(app: FastAPI, config: Settings, tools: Tools, queue: Queue, desk: Desk) -> None:
    web = config.kiln_dir / "webui"
    html, script = (web / "index.html").read_text("utf-8"), (web / "app.js").read_text("utf-8")
    if SCRIPT not in html or not BOOT.search(script) or "</head>" not in html:
        raise RuntimeError("SpriteKiln's page has changed, and web/studio.js can't be added to it")
    # Its last line starts the page. That comes after studio.js, now.
    script = BOOT.sub("", script)
    html = html.replace("</head>", '<link rel="stylesheet" href="studio.css">\n</head>', 1).replace(SCRIPT, SCRIPT + '\n<script src="studio.js"></script>', 1)

    def same_site(connection: Request | WebSocket) -> None:
        """Other websites that are open in the browser can't use it."""
        origin = connection.headers.get("origin")
        if origin and urlsplit(origin).netloc.lower() != (connection.headers.get("x-forwarded-host") or connection.headers.get("host") or "").lower():
            raise HTTPException(403, "Another website can't do this")

    def page(path: str, method: str = "get"):
        return getattr(app, method)(path, include_in_schema=False)

    # ------------------------------------------------------------------ its files

    @page("/")
    async def index():
        return Response(html, media_type="text/html", headers=FRESH)

    @page("/app.js")
    async def app_js():
        return Response(script, media_type="text/javascript", headers=FRESH)

    def serve(file: Path) -> None:
        @page(f"/{file.name}")
        async def send():
            return FileResponse(file, headers=FRESH)

    for file in (web / "style.css", web / "viewer.js", config.web_dir / "studio.js", config.web_dir / "studio.css"):
        serve(file)

    @page("/art/{name}")
    async def art(name: str):
        file = web / "art" / name
        if not re.fullmatch(r"[\w-]+\.png", name) or not file.is_file():
            raise HTTPException(404)
        return FileResponse(file)

    # ------------------------------------------------------------------ what SpriteKiln's server would say

    @page("/sk/workflows")
    async def workflows():
        return [tool.entry for tool in tools.tools.values()]

    @page("/sk/workflow/{name}")
    async def workflow(name: str):
        if name not in tools.tools:
            raise HTTPException(404)
        return tools.tools[name].graph

    # ------------------------------------------------------------------ what ComfyUI would say

    def inputs() -> list[str]:
        folder = config.input_dir
        files = [f for f in folder.iterdir() if f.suffix.lower() in PICTURES and not f.name.startswith(".")] if folder.is_dir() else []
        return [f.name for f in sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)]

    @page("/object_info/{kind}")
    async def object_info(kind: str):
        about = await asyncio.to_thread(tools.node, kind, await asyncio.to_thread(inputs))
        return {kind: about} if about else {}

    @page("/system_stats")
    async def system_stats():
        return {"system": {"comfyui_version": "is running" if queue.comfy.is_running else "is asleep"}}

    @app.api_route("/view", methods=["GET", "HEAD"], include_in_schema=False)
    async def view(filename: str, subfolder: str = "", type: str = "output"):
        root = {"output": config.outputs_dir, "input": config.input_dir, "temp": config.previews_dir}.get(type)
        if root is None:
            raise HTTPException(400, "type has to be output, input or temp")
        root = root.resolve()
        file = (root / subfolder / filename).resolve()
        if not file.is_relative_to(root) or not file.is_file() or file.suffix.lower() not in (*PICTURES, ".json"):
            raise HTTPException(404)
        return FileResponse(file, headers=FRESH)

    @page("/upload/image", "post")
    async def upload(request: Request, image: UploadFile):
        same_site(request)
        name = keep_picture(config.input_dir, image.filename or "", await image.read(MAX_UPLOAD + 1), exact=True)
        return {"name": name, "subfolder": "", "type": "input"}

    @page("/prompt", "post")
    async def prompt(request: Request):
        same_site(request)
        try:
            body = await request.json()
            graph, tool = body["prompt"], tools.tools[body["studio"]["wf"]]
            # Only its settings are taken from what the page sends. The workflow is the one that is here.
            settings = {f.key: graph[f.node]["inputs"][f.input] for f in tool.fields}
            pictures = {f.key: str(settings.pop(f.key)) for f in tool.pictures}
            seed = graph[tool.seeds[0][0]]["inputs"][tool.seeds[0][1]] if tool.seeds else None
            fps = graph[tool.speeds[0]]["inputs"]["fps"] if tool.speeds else None
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": {"message": "This page is out of date. Reload it."}}, 400)
        try:
            run = queue.add(tool, settings, pictures, seed, fps)
        except ToolProblem as e:
            return JSONResponse({"error": {"message": str(e)}, "node_errors": {}}, 400)
        return {"prompt_id": run["pid"], "number": run["n"], "node_errors": {}}

    @app.websocket("/ws")
    async def ws(socket: WebSocket):
        try:
            same_site(socket)
        except HTTPException:
            await socket.close(1008)
            return
        await socket.accept()
        messages: asyncio.Queue = asyncio.Queue(MOST_BEHIND)

        def listen(message: dict[str, Any] | bytes) -> None:
            if not messages.full():  # it catches up when it asks for the runs
                messages.put_nowait(message if isinstance(message, bytes) else json.dumps(message))

        async def send() -> None:
            while True:
                message = await messages.get()
                await (socket.send_bytes if isinstance(message, bytes) else socket.send_text)(message)

        listen(queue.status())
        queue.listeners.add(listen)
        sender = asyncio.create_task(send())
        try:
            while (await socket.receive())["type"] != "websocket.disconnect":
                pass
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            queue.listeners.discard(listen)
            sender.cancel()
            await asyncio.wait({sender})
            if not sender.cancelled():
                sender.exception()

    # ------------------------------------------------------------------ what studio.js asks

    @page("/studio/sync", "post")
    async def sync(request: Request):
        """Everything that is new since the page last asked. It says what is open there."""
        same_site(request)
        body = await request.json()
        now, known = body.get("now"), body.get("boot") == queue.boot
        if isinstance(now, dict) and (now.get("visible") or not desk.is_open or desk.seen.get("page") == now.get("page")):
            desk.seen, desk.when = now, time.monotonic()
        version, order = (int(body.get(k) or 0) if known else 0 for k in ("version", "order"))
        runs, gone = queue.since(version)
        # What was put on the screen before this page was there isn't repeated.
        orders = [what for number, what in desk.orders if number > order] if known else []
        return {"boot": queue.boot, "version": queue.version, "order": desk.number, "all": not known, "runs": runs, "gone": gone if known else [], "orders": orders, "waiting": queue.waiting}

    @page("/studio/forget", "post")
    async def forget(request: Request):
        same_site(request)
        queue.forget([str(pid) for pid in (await request.json()).get("runs", [])])
        return {}

    @page("/studio/cancel/{pid}", "post")
    async def cancel(request: Request, pid: str):
        same_site(request)
        await queue.cancel(pid)
        return {}

    @page("/studio/needs/{name}")
    async def needs(name: str):
        """Which models would be downloaded first."""
        if name not in tools.tools:
            raise HTTPException(404)
        graph = tools.tools[name].graph
        return await asyncio.to_thread(tools.models.about, tools.needs(graph))


def keep_picture(folder: Path, name: str, data: bytes, exact: bool = False) -> str:
    """Puts a picture into the input folder, for the tools. ``exact``: under this name, which the page has made up. Returns the name."""
    stem, suffix = re.sub(r"[^\w-]+", "_", Path(name.replace("\\", "/")).stem)[:60].strip("_") or "picture", Path(name).suffix.lower()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, f"This picture is too large ({MAX_UPLOAD // 2**20} MB at most)")
    try:
        with Image.open(io.BytesIO(data)) as picture:
            picture.verify()
    except Exception as e:  # Pillow raises almost anything for damaged files
        raise HTTPException(415, "This isn't a picture that can be read") from e
    if suffix not in PICTURES:
        suffix = ".png"
    if not exact:
        stem = f"given_{hashlib.sha1(data).hexdigest()[:8]}_{stem}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stem}{suffix}").write_bytes(data)
    return f"{stem}{suffix}"

