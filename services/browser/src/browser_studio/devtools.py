"""The browser's DevTools: a WebSocket over which it is told what to do, and says what happens. One connection for all tabs."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable
from typing import Any

import httpx
import websockets
from websockets.asyncio.client import connect, unix_connect

PATIENCE = 30  # seconds for an answer
Listener = Callable[[str, dict[str, Any]], None]


class BrowserError(Exception):
    """The browser can't be used, or can't do this. The message is for people."""


class Devtools:
    def __init__(self, url: str):
        self.kind, _, self.place = url.partition("://")
        self.socket: Any = None
        self.reading: asyncio.Task | None = None
        self.count = 0
        self.waiting: dict[int, asyncio.Future] = {}
        self.listeners: dict[str, Listener] = {}  # by session
        self.opening = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self.socket is not None

    async def connect(self) -> None:
        async with self.opening:
            if self.connected:
                return
            transport = httpx.AsyncHTTPTransport(uds=self.place) if self.kind == "unix" else None
            try:
                async with httpx.AsyncClient(transport=transport, timeout=10, trust_env=False) as client:  # it only answers to an IP address
                    address = (await client.get(f"http://{'127.0.0.1' if transport else self.place}/json/version")).json()["webSocketDebuggerUrl"]
                options: dict[str, Any] = {"max_size": None, "compression": None, "ping_interval": None}
                self.socket = await (unix_connect(self.place, address, **options) if transport else connect(address, **options, proxy=None))
            except (httpx.HTTPError, OSError, ValueError, KeyError, websockets.WebSocketException) as e:
                raise BrowserError("The browser doesn't answer") from e
            self.reading = asyncio.create_task(self._read(self.socket))

    async def close(self) -> None:
        if self.socket:
            await self.socket.close()
        if self.reading:
            await asyncio.wait({self.reading})

    async def _read(self, socket: Any) -> None:
        try:
            async for message in socket:
                said = json.loads(message)
                if (number := said.get("id")) is None:
                    if listener := self.listeners.get(said.get("sessionId", "")):
                        listener(said["method"], said.get("params", {}))
                elif (answer := self.waiting.pop(number, None)) and not answer.done():
                    if "error" in said:
                        answer.set_exception(BrowserError(str(said["error"].get("message", "The browser refused"))))
                    else:
                        answer.set_result(said.get("result", {}))
        except (websockets.WebSocketException, ValueError):
            pass
        finally:
            self.socket = None
            self.listeners.clear()
            for answer in self.waiting.values():
                if not answer.done():
                    answer.set_exception(BrowserError("The browser was closed"))
            self.waiting.clear()

    async def send(self, method: str, session: str = "", timeout: float = PATIENCE, **params: Any) -> dict[str, Any]:
        if not self.socket:
            raise BrowserError("The browser isn't open")
        self.count += 1
        number = self.count
        answer = self.waiting[number] = asyncio.get_running_loop().create_future()
        try:
            await self.socket.send(json.dumps({"id": number, "method": method, "params": params} | ({"sessionId": session} if session else {})))
            async with asyncio.timeout(timeout):
                return await answer
        except websockets.ConnectionClosed as e:
            raise BrowserError("The browser was closed") from e
        except TimeoutError as e:
            raise BrowserError("The page doesn't answer") from e
        finally:
            self.waiting.pop(number, None)
            if answer.done() and not answer.cancelled():
                answer.exception()  # it was seen


class Control:
    """chromium/control.py, which starts and ends the browser."""

    def __init__(self, url: str):
        self.kind, _, self.place = url.partition("://")

    async def ask(self, op: str, timeout: float = 10) -> dict[str, Any]:
        """``running`` and ``starting``."""
        writer = None
        try:
            async with asyncio.timeout(timeout):
                if self.kind == "unix":
                    reader, writer = await asyncio.open_unix_connection(self.place)
                else:
                    host, _, port = self.place.rpartition(":")
                    reader, writer = await asyncio.open_connection(host, int(port))
                writer.write(json.dumps({"op": op}).encode() + b"\n")
                await writer.drain()
                answer = json.loads(await reader.readline())
        except (OSError, ValueError, TimeoutError) as e:
            raise BrowserError("The container with the browser can't be reached. Its log may say why: docker compose logs browser-chromium") from e
        finally:
            if writer:
                with contextlib.suppress(OSError):
                    writer.close()
        if answer.get("problem"):
            raise BrowserError(answer["problem"])
        return {"running": bool(answer.get("running")), "starting": bool(answer.get("starting"))}
