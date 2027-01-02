"""Passing requests on to a service, one that needs the GPU only when it is that service's turn."""

from __future__ import annotations

import asyncio
import contextlib
import tempfile
from http.cookies import CookieError, SimpleCookie
from typing import TYPE_CHECKING, Any, AsyncIterator, Awaitable, BinaryIO, Callable, Optional

import httpx
import websockets
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect

from .auth import COOKIE, raw_path
from .files import Keeper
from .hub import Hub
from .preferences import Preferences
from .services import Service

if TYPE_CHECKING:
    from .jobs import Jobs

# Uploads are held until it's the service's turn: in memory up to this size, then in a temporary file.
SPOOL_BYTES = 16 * 1024 * 1024
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection", "te",
              "trailer", "transfer-encoding", "upgrade"}
# Cookies and Origin belong to the gateway's address, not the service's; content-length is set from the spooled body.
NOT_FORWARDED = HOP_BY_HOP | {"host", "cookie", "origin", "referer", "content-length", "expect", "x-free-gpu", "x-share-gpu", "x-job-id", "x-largest-attachment"}
# A web UI needs to know the address it is seen at.
NOT_FORWARDED_TO_UI = HOP_BY_HOP | {"cookie", "content-length", "expect", "x-free-gpu", "x-share-gpu", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "x-largest-attachment"}
OFF = {"0", "false", "no", "off"}


class ClientGone(Exception):
    """The client closed the connection while its request was waiting or running."""


class Relay(StreamingResponse):
    """Streams a service's answer, and hangs up on the service when the client is gone."""

    def __init__(self, upstream: httpx.Response, content: Optional[AsyncIterator[bytes]] = None):
        super().__init__(content or upstream.aiter_raw(), status_code=upstream.status_code)
        self.upstream = upstream
        self.raw_headers = [(k.lower(), v) for k, v in upstream.headers.raw if k.lower().decode("latin-1") not in HOP_BY_HOP]

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        except httpx.HTTPError:
            pass  # the service went away in the middle of its answer: all that's left is to end ours
        finally:
            await asyncio.shield(self.upstream.aclose())


async def while_connected(request: Request, work: Awaitable[Any]) -> Any:
    """Awaits ``work``, but gives up when the client disconnects, so a cancelled request leaves the queue."""
    task = asyncio.ensure_future(work)
    try:
        while not (await asyncio.wait({task}, timeout=0.5))[0]:
            if await request.is_disconnected():
                raise ClientGone
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.wait({task})


def _header_text(text: str) -> str:
    return " ".join(text.split()).encode("ascii", "replace").decode()[:500]


def free_results(services: dict[str, Service], results: Optional[list[dict[str, Any]]]) -> dict[str, str]:
    """Tells the caller what was freed, and warns about services that kept their memory."""
    headers = {}
    freed = [services[r["id"]].name for r in results or [] if r["unloaded"]]
    failed = [f"{services[r['id']].name}: {r['error']}" for r in results or [] if r.get("error")]
    if freed:
        headers["X-GPU-Freed"] = _header_text(", ".join(freed))
    if failed:
        headers["X-GPU-Warning"] = _header_text("Could not free " + "; ".join(failed))
    return headers


def query_of(scope) -> str:
    query = scope.get("query_string", b"").decode("latin-1")
    return f"?{query}" if query else ""


def _ui_headers(connection) -> list[tuple[str, str]]:
    """What a proxied web UI gets to see: the real host, and the cookies without the gateway's own."""
    headers = [(k, v) for k, v in connection.headers.items() if k not in NOT_FORWARDED_TO_UI]
    try:
        cookies = SimpleCookie(connection.headers.get("cookie", ""))
    except CookieError:
        cookies = {}
    kept = "; ".join(f"{name}={c.coded_value}" for name, c in cookies.items() if not name.startswith(COOKIE))
    if kept:
        headers.append(("cookie", kept))
    headers.append(("x-forwarded-host", connection.headers.get("host", "")))
    headers.append(("x-forwarded-proto", "https" if connection.url.scheme in ("https", "wss") else "http"))
    if connection.client:
        headers.append(("x-forwarded-for", connection.client.host))
    return headers


class Proxy:
    def __init__(self, hub: Hub, preferences: Preferences, keeper: Optional[Keeper] = None):
        self.hub, self.preferences, self.keeper = hub, preferences, keeper
        self.jobs: Optional["Jobs"] = None  # which lists the work that is started here

    async def send(self, service: Service, method: str, path: str, query: str, headers: list[tuple[str, str]], body: BinaryIO,
                   want: Optional[str] = None, share: Optional[str] = None,
                   begin: Callable[[], None] = lambda: None) -> tuple[httpx.Response, Any]:
        """Sends a request to a service when it is its turn, and returns the answer and what was freed for it.

        ``want`` and ``share`` are the headers X-Free-GPU and X-Share-GPU. ``begin`` is called when the turn has come."""
        exclusive = self.preferences.auto_unload if want is None else want.strip().lower() not in OFF
        body.seek(0, 2)
        size = body.tell()

        async def content() -> AsyncIterator[bytes]:
            body.seek(0)
            while chunk := body.read(1024 * 1024):
                yield chunk

        if size or method in ("POST", "PUT", "PATCH"):
            headers = [*headers, ("content-length", str(size))]
        if method == "POST":  # where files are attached to a message, the service holds to it
            headers = [*headers, ("x-largest-attachment", str(self.preferences.attachment_mb * 2**20))]
        upstream = self.hub.client.build_request(method, f"{service.url}{path}{query}", headers=headers, content=content() if size else None)
        try:
            if not service.needs_gpu(method, path):
                begin()
                return await self.hub.client.send(upstream, stream=True), None
            if not exclusive:
                self.hub.sharing = None  # nobody knows how much room there is after this
            free = (lambda: self.hub.free_others(service, share)) if exclusive else None
            # The answer starts once the work is done, or queued in the service, which then counts as busy.
            async with self.hub.gate.use(service.id, free) as freed:
                begin()
                return await self.hub.client.send(upstream, stream=True), freed
        except httpx.ConnectError as e:
            raise HTTPException(503, f"{service.name} is not running") from e
        except httpx.HTTPError as e:
            raise HTTPException(502, f"{service.name} stopped answering: {e or type(e).__name__}") from e

    async def http(self, request: Request, service: Service, path: str, ui: bool = False) -> Response:
        """Pass a request on to ``path`` of the service. ``ui``: it comes from the service's own web UI."""
        headers = _ui_headers(request) if ui else [(k, v) for k, v in request.headers.items() if k not in NOT_FORWARDED]
        if self.preferences.password:  # it is the gateway's password
            headers = [(k, v) for k, v in headers if k not in ("authorization", "x-api-key")]

        with tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES) as body:
            async for chunk in request.stream():
                body.write(chunk)
            work = self.send(service, request.method, path, query_of(request.scope), headers, body,
                             request.headers.get("x-free-gpu"), request.headers.get("x-share-gpu"))
            try:
                response, freed = await while_connected(request, work)
            except ClientGone:
                return Response(status_code=499)

        if self.jobs and request.method == "POST" and self.jobs.adopts(service, path, response):
            content = await response.aread()
            self.jobs.adopt(service, path, content)
            response = httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(content))
        keep = self.keeper and self.keeper.wants(service, request.method, path, response.status_code, response.headers)
        out = Relay(response, self.keeper.copy(response.aiter_raw(), service, path, response.headers) if keep else None)
        for name, value in free_results(self.hub.services, freed).items():
            out.headers[name] = value
        return out

    async def websocket(self, ws: WebSocket, service: Service, path: Optional[str] = None) -> None:
        """Join a client's websocket with one to ``path`` of the service. Without one, it comes from the service's own web UI,
        and goes to the same path."""
        skip = {"sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions", "sec-websocket-protocol", "host", "origin"}
        url = "ws" + service.url.removeprefix("http") + (path or raw_path(ws.scope)) + query_of(ws.scope)
        headers = [(k, v) for k, v in _ui_headers(ws) if k not in skip] if path is None else []
        try:
            upstream = await connect(url, additional_headers=headers,
                                     subprotocols=ws.scope.get("subprotocols") or None, origin=ws.headers.get("origin") if path is None else None,
                                     compression=None, max_size=None, ping_interval=None, proxy=None)
        except (OSError, websockets.WebSocketException):
            await ws.close(1013)
            return
        async with upstream:
            await ws.accept(upstream.subprotocol)

            async def to_service():
                try:
                    while (message := await ws.receive())["type"] != "websocket.disconnect":
                        await upstream.send(message["text"] if message.get("text") is not None else message["bytes"])
                except (WebSocketDisconnect, websockets.ConnectionClosed):
                    pass

            async def to_client():
                try:
                    with contextlib.suppress(websockets.ConnectionClosed):
                        while True:
                            message = await upstream.recv()
                            await (ws.send_text if isinstance(message, str) else ws.send_bytes)(message)
                    code = upstream.close_code
                    await ws.close(code if code and code not in (1005, 1006) else 1000)
                except (WebSocketDisconnect, RuntimeError):
                    pass  # the client left first

            tasks = {asyncio.create_task(to_service()), asyncio.create_task(to_client())}
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.wait(tasks)
