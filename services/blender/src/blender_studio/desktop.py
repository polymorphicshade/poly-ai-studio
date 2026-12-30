"""The Blender that people see and use in their browser, in which a model can work, too: worker/desktop.py and worker/live.py.

There is one, with one project open at a time. Its picture comes over a WebSocket, from Selkies in the same container. The page that
shows it is served from here, not from there: code that a model wrote runs there, and could change it. For the same reason, nothing
that comes back is trusted."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import io
import re
import time
from pathlib import Path
from typing import Any

import websockets
from PIL import Image
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect, unix_connect

from .worker import Blender, Gone, Scene, WorkerError, added

NOTHING = {"running": False, "starting": False, "busy": False, "rendering": False, "project": "", "version": "", "touched": False, "asked": 0}
TO_OPEN = 180  # seconds, with the start of Blender


def small(picture: bytes) -> bytes:
    """A picture as models get it."""
    try:
        out = io.BytesIO()
        image = Image.open(io.BytesIO(picture)).convert("RGB")
        image.thumbnail((768, 768))
        image.save(out, "JPEG", quality=88)
        return out.getvalue()
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise WorkerError("Blender's picture can't be read") from e


class Desktop:
    def __init__(self, control_url: str, stream_url: str):
        self.blender = Blender(control_url, "blender-desktop")
        self.stream_url = stream_url
        self.viewers = 0
        self.seen = time.monotonic()  # when somebody last looked at it, or worked in it

    async def ask(self, op: str, data: bytes = b"", timeout: float = 60, **fields: Any) -> tuple[dict[str, Any], bytes]:
        """If this is cancelled or takes too long, Blender stops as well."""
        session = await self.blender.connect()
        try:
            return await session.ask(op, data, timeout, **fields)
        finally:
            with contextlib.suppress(OSError):
                session.close()

    async def state(self) -> dict[str, Any]:
        """What is open. ``touched``: there are changes that aren't a version yet. ``asked``: how often the user has pressed Ctrl+S."""
        answer = (await self.ask("status", timeout=10))[0]
        return {name: type(usual)(answer[name]) if isinstance(answer.get(name), (type(usual), int)) else usual for name, usual in NOTHING.items()}

    async def open(self, project: str, version: str, blend: bytes) -> None:
        """Takes the place of what is open."""
        await self.ask("open", blend, TO_OPEN, project=project, version=version)
        self.seen = time.monotonic()

    async def close(self) -> None:
        """Forgets the scene, too."""
        await self.ask("close", timeout=30)

    async def stream(self, ws: WebSocket) -> None:
        """Joins a browser with Selkies."""
        kind, _, place = self.stream_url.partition("://")
        query = f"?{ws.url.query}" if ws.url.query else ""
        options = {"subprotocols": ws.scope.get("subprotocols") or None, "compression": None, "max_size": None, "ping_interval": None, "proxy": None}
        try:
            if kind == "unix":
                upstream = await unix_connect(place, f"ws://localhost/api/websockets{query}", **{k: v for k, v in options.items() if k != "proxy"})
            else:
                upstream = await connect(self.stream_url + query, **options)
        except (OSError, websockets.WebSocketException):
            await ws.close(1013)
            return
        self.viewers += 1
        try:
            async with upstream:
                await ws.accept(upstream.subprotocol)
                tasks = {asyncio.create_task(_to_selkies(ws, upstream)), asyncio.create_task(_to_browser(ws, upstream))}
                _, others = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in others:
                    task.cancel()
                await asyncio.wait(tasks)
        finally:
            self.viewers -= 1
            self.seen = time.monotonic()


async def _to_selkies(ws: WebSocket, upstream: Any) -> None:
    with contextlib.suppress(WebSocketDisconnect, websockets.ConnectionClosed):
        while (message := await ws.receive())["type"] != "websocket.disconnect":
            await upstream.send(message["text"] if message.get("text") is not None else message["bytes"])


async def _to_browser(ws: WebSocket, upstream: Any) -> None:
    with contextlib.suppress(WebSocketDisconnect, RuntimeError):  # it left first
        with contextlib.suppress(websockets.ConnectionClosed):
            while True:
                message = await upstream.recv()
                await (ws.send_text if isinstance(message, str) else ws.send_bytes)(message)
        code = upstream.close_code
        await ws.close(code if code and code not in (1005, 1006) else 1000)


class Viewer(StaticFiles):
    """Selkies' web page, which may load and run only what belongs to it."""

    def __init__(self, folder: Path):
        super().__init__(directory=folder, html=True)
        self.folder, self.policy = folder, ""

    def rules(self) -> str:
        page = (self.folder / "index.html").read_text("utf-8")
        inline = re.findall(r"<script>(.*?)</script>", page, re.S)
        own = " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()}'" for s in inline)
        return (f"default-src 'none'; script-src 'self' 'wasm-unsafe-eval' blob: {own}; worker-src 'self' blob:; connect-src 'self' blob: data:; img-src 'self' blob: data:; "
                "media-src 'self' blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; manifest-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")

    async def get_response(self, path: str, scope: Any) -> Response:
        response = await super().get_response(path, scope)
        self.policy = self.policy or self.rules()
        response.headers["Content-Security-Policy"] = self.policy
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-cache"
        return response


class LiveScene:
    """The open scene, used like a Scene of its own. Its pictures are made by the Blender without a window, from a copy, so that
    neither the view nor the settings of the user change."""

    live = True

    def __init__(self, desktop: Desktop, blender: Blender, timeout: float):
        self.desktop, self.timeout = desktop, timeout
        self.changed = False
        self._copy, self._edits = Scene(blender, b"", timeout), None

    async def current(self) -> bytes:
        """The scene as it is now, with what the user has changed meanwhile."""
        answer, file = await self.desktop.ask("save", timeout=self.timeout, have=self._edits)
        if not answer.get("same"):
            await self._copy.replace(file)
            self._edits = answer.get("edits")
        return self._copy.blend

    async def stored(self, version: str) -> None:
        """What ``current`` returned is a version now."""
        await self.desktop.ask("versioned", version=version, edits=self._edits)

    async def ask(self, op: str, timeout: float | None = None, **fields: Any) -> tuple[dict[str, Any], bytes]:
        """info: with what the user has selected. look: what the user sees, or a picture as always."""
        if op == "info":
            return await self.desktop.ask("info", timeout=self.timeout, **fields)
        if op == "look" and fields.get("view") == "user":
            answer, picture = await self.desktop.ask("view", timeout=self.timeout)
            return answer | {"lit": True}, await asyncio.to_thread(small, picture)
        await self.current()
        return await self.copied(op, timeout, **fields)

    async def copied(self, op: str, timeout: float | None = None, **fields: Any) -> tuple[dict[str, Any], bytes]:
        """Asks about the last copy."""
        return await self._copy.ask(op, timeout=timeout, **fields)

    async def python(self, code: str, title: str = "") -> dict[str, Any]:
        self.desktop.seen = time.monotonic()
        try:
            answer = (await self.desktop.ask("python", timeout=self.timeout, code=code, title=title))[0]
        except Gone as e:
            return {"ok": False, "output": "", "error": str(e)}
        self.changed = self.changed or bool(answer.get("ok") and answer.get("changed"))
        return answer

    async def add(self, kind: str, data: bytes) -> list[str]:
        answer = (await self.desktop.ask("add", data, self.timeout, format=kind))[0]
        self.changed = True
        return added(answer)

    def close(self) -> None:
        self._copy.close()
