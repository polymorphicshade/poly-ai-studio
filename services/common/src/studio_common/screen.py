"""A program with a window in another container, seen and used in the browser: Selkies streams its picture over a WebSocket.

Selkies' web page is served from here, not from there: what runs there could change it. Services that use this need websockets, too."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import re
from pathlib import Path
from typing import Any

import websockets
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect, unix_connect

# What Selkies' page wants to know first, at api/status below it.
STATUS = {"current_mode": "websockets", "available_modes": ["websockets"], "enable_dual_mode": False, "ui_layout": "default", "ui_layout_allowed": ["default"], "pelorus": False}


async def join(ws: WebSocket, url: str) -> None:
    """Joins a browser with Selkies, until one of them leaves. ``url``: unix:///… or ws://…"""
    kind, _, place = url.partition("://")
    query = f"?{ws.url.query}" if ws.url.query else ""
    options: dict[str, Any] = {"subprotocols": ws.scope.get("subprotocols") or None, "compression": None, "max_size": None, "ping_interval": None}
    try:
        if kind == "unix":
            upstream = await unix_connect(place, f"ws://localhost/api/websockets{query}", **options)
        else:
            upstream = await connect(url + query, **options, proxy=None)
    except (OSError, websockets.WebSocketException):
        await ws.close(1013)
        return
    async with upstream:
        await ws.accept(upstream.subprotocol)
        tasks = {asyncio.create_task(_to_selkies(ws, upstream)), asyncio.create_task(_to_browser(ws, upstream))}
        _, others = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in others:
            task.cancel()
        await asyncio.wait(tasks)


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
