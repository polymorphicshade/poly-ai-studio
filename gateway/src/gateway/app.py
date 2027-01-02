"""The gateway's web servers.

``create_app``       the web UI, the gateway's own API and every service's API, as /api/<service>/...
``create_embed_app`` the web UI of a service that brings its own, passed through unchanged on a port of its own
``create_inner_app`` for the services only: each other's APIs, and asking for a turn on the GPU
"""

from __future__ import annotations

import asyncio
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, AsyncIterator, Mapping, Optional

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.applications import Starlette
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware import Middleware
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket

from . import __version__
from .auth import GuardMiddleware, from_own_page
from .docs import SWAGGER, merged_openapi
from .files import Keeper
from .files_api import add_file_routes
from .hub import Hub, ServiceError
from .jobs import Jobs, reason
from .jobs_api import add_job_routes
from .models_api import add_model_routes
from .preferences import Preferences, add_settings_routes
from .providers import Providers, add_provider_routes
from .proxy import Proxy, raw_path
from .services import Service, is_open
from .studio import Studio, studio_routes

METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
HEARTBEAT = 15  # seconds
RESTARTS_WITHIN = 900  # seconds: if this process is still there then, the restart didn't work
STARTED = time.time()
FOR_PEOPLE = b"x-private-pages"  # see services/notebook: it shows pages that are kept from models
DESCRIPTION = """Every service of AI Studio behind one address: `/api/<service>/...`, for example `POST /api/chatterbox/tts/turbo`.

Work that takes a while is best sent as a job: `POST /api/jobs/chatterbox/tts/turbo` instead of `POST /api/chatterbox/tts/turbo`, with the same
body. It goes on when you disconnect, and `/api/jobs` lists the jobs, says how they are going, cancels them and keeps their results.

A request that needs the GPU waits for the other services to finish and unloads their models first, unless
*Auto Unload Models* is off in the settings: then it starts at once and leaves them loaded. The header `X-Free-GPU: 0` or
`X-Free-GPU: 1` decides it for one request. The answer's `X-GPU-Freed` header names the services that were unloaded.

Two services can stay loaded side by side, if the first leaves room for the second. Character does this with the chat and the speech
model: it sends `X-Share-GPU: qwen-tts` to Qwen Chat, along with `leave_gb`, and the same header to Qwen TTS. The next request
without the header ends it.

Qwen Chat can also be used with programs made for the OpenAI API (`/v1/chat/completions`) or the Anthropic API (`/v1/messages`).

If a password is set, send it with every request: `Authorization: Bearer <password>`."""


class NotAPerson:
    """Requests from inside come from programs, and workflows and models can write these. So they can't say that a person is asking, which
    would show them the notebook's private pages. People's browsers use the other ports."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "headers": [(k, v) for k, v in scope["headers"] if k.lower() != FOR_PEOPLE]}
        await self.app(scope, receive, send)


class Assets(StaticFiles):
    """Built files have a hash in their name, so a browser can keep them."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["cache-control"] = "public, max-age=31536000, immutable"
        return response


def _forward(hub: Hub, proxy: Proxy):
    """Passes /api/<service>/... on to that service."""

    async def forward(request: Request):
        path = raw_path(request.scope)
        for service in hub.services.values():
            if (own := service.to_internal(path)) is not None:
                return await proxy.http(request, service, own)
        raise HTTPException(404, "Not Found")

    return forward


def _join(hub: Hub, proxy: Proxy):
    """The same for websockets, which the terminals use."""

    async def join(ws: WebSocket):
        path = raw_path(ws.scope)
        own = [(service, own) for service in hub.services.values() if (own := service.to_internal(path)) is not None]
        if not own or not from_own_page(ws.headers):
            return await ws.close(1008)
        await proxy.websocket(ws, *own[0])

    return join


def create_app(hub: Hub, web_dir: Optional[Path] = None, preferences: Optional[Preferences] = None,
               embeds: Mapping[str, dict[str, Any]] = {}, outputs_dir: Optional[Path] = None, keep_audio: bool = True, jobs_dir: Optional[Path] = None,
               providers: Optional[Providers] = None, models_dir: Optional[Path] = None) -> FastAPI:
    """``embeds``: where browsers find the services' own web UIs
    ({"stable-diffusion": {"port": ..., "https_port": ..., "url": ...}}). ``outputs_dir``: the folder with the services' results.
    ``keep_audio``: store the audio there too, which its services only send. ``jobs_dir``: where jobs are kept; None: only until
    this process ends. ``app.state.jobs.start()`` goes on with those that were there. ``models_dir``: the folder with the models."""
    app = FastAPI(title="AI Studio", version=__version__, description=DESCRIPTION, docs_url=None, redoc_url=None, openapi_url=None,
                  openapi_tags=[{"name": "AI Studio", "description": "The services, their status and the GPU's memory"},
                                {"name": "Jobs", "description": "Work that goes on by itself: start it, see how it is going, cancel it, get its results"},
                                {"name": "Files", "description": "The files the services made"},
                                {"name": "Models", "description": "The model files on the disk: what takes how much space, delete them, add your own"}])
    preferences = preferences or Preferences()
    app.add_middleware(GuardMiddleware, preferences=preferences, is_open=lambda method, path: is_open(hub.services, method, path))
    proxy = Proxy(hub, preferences, Keeper(outputs_dir) if outputs_dir and keep_audio else None)
    if jobs_dir is None:
        app.state.jobs_folder = tempfile.TemporaryDirectory(prefix="jobs-", ignore_cleanup_errors=True)
        jobs_dir = Path(app.state.jobs_folder.name)
    app.state.jobs = jobs = Jobs(proxy, jobs_dir)

    def find(service_id: str) -> Service:
        if service_id not in hub.services:
            raise HTTPException(404, f"No such service: {service_id}. The services are {', '.join(hub.services)}.")
        return hub.services[service_id]

    # ------------------------------------------------------------------ the gateway's own API

    @app.get("/api/health", tags=["AI Studio"], summary="Whether the gateway itself is up")
    def health():
        """``started`` is another one after a restart."""
        return {"ok": True, "version": __version__, "started": STARTED}

    @app.post("/api/restart", tags=["AI Studio"], status_code=202, summary="Restart all containers of AI Studio")
    async def restart_all():
        """What is being worked on stops, and is lost unless it was stored. Jobs that wait go on afterwards. Coding agents keep running, and go on once their model is back.
        It takes a minute or more: ask `/api/health` until `started` is another one, and `/api/status` for the services."""
        service = next((s for s in hub.services.values() if s.restart), None)
        if service is None:
            raise HTTPException(501, "No service can restart the containers")
        try:
            response = await hub.client.post(service.url + service.restart, timeout=30)
        except httpx.HTTPError as e:
            raise HTTPException(503, f"Only {service.name} can restart the containers, and it isn't running. Use docker compose restart on the computer that AI Studio runs on") from e
        if not response.is_success:
            raise HTTPException(response.status_code, reason(response.content, f"{service.name} couldn't do it"))
        await jobs.close()  # before the services stop, so that nothing is sent to one that isn't there

        async def go_on() -> None:
            await asyncio.sleep(RESTARTS_WITHIN)
            await jobs.start()

        app.state.go_on = asyncio.create_task(go_on())  # it ends with this process
        return response.json()

    @app.get("/api/services", tags=["AI Studio"], summary="The services")
    def services():
        return {"services": [{"id": s.id, "name": s.name, "group": s.group, "description": s.description,
                              "routes": list(s.routes), "embed": embeds.get(s.id)} for s in hub.services.values()]}

    @app.get("/api/status", tags=["AI Studio"], summary="The GPU's memory, what each service has loaded, and how many jobs wait or run")
    async def status():
        return await hub.status() | {"jobs": {"active": len(jobs.find(status="active"))}}

    @app.post("/api/unload", tags=["AI Studio"], summary="Unload the models of every service from the GPU")
    async def unload_all(keep: Optional[str] = Query(None, description="A service to leave alone"),
                         wait: bool = Query(False, description="Let running jobs finish first instead of skipping busy services")):
        if keep:
            find(keep)
        hub.sharing = None
        return {"services": await hub.unload_many([s for s in hub.services.values() if s.id != keep], wait)}

    @app.post("/api/services/{service_id}/unload", tags=["AI Studio"], summary="Unload one service's models from the GPU")
    async def unload(service_id: str, wait: bool = Query(False, description="Let its running jobs finish first instead of answering 409")):
        hub.sharing = None
        try:
            return await hub.unload(find(service_id), wait)
        except ServiceError as e:
            raise HTTPException(e.status, str(e)) from e

    add_settings_routes(app, preferences)
    add_provider_routes(app, providers or Providers(preferences))
    add_job_routes(app, jobs)
    if outputs_dir is not None:
        add_file_routes(app, outputs_dir, hub.services)
    if models_dir is not None:
        add_model_routes(app, models_dir, hub)

    # ------------------------------------------------------------------ documentation

    @app.get("/openapi.json", include_in_schema=False)
    async def openapi():
        return JSONResponse(await merged_openapi(app.openapi(), hub))

    @app.get("/docs", include_in_schema=False)
    def docs():
        return HTMLResponse(SWAGGER)

    # ------------------------------------------------------------------ the services' APIs

    for prefix in ("/api", "/v1"):
        app.add_api_route(prefix + "/{path:path}", _forward(hub, proxy), methods=METHODS, include_in_schema=False)
    app.add_api_websocket_route("/api/{path:path}", _join(hub, proxy))

    # ------------------------------------------------------------------ web UI

    if web_dir is not None:
        app.mount("/assets", Assets(directory=web_dir / "assets", check_dir=False))

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(web_dir / "index.html", headers={"Cache-Control": "no-cache"})

        app.mount("/", StaticFiles(directory=web_dir, check_dir=False))
    return app


def create_embed_app(hub: Hub, service: Service, preferences: Optional[Preferences] = None) -> GuardMiddleware:
    """The service's own web UI at the root of a port, because its pages and extensions use absolute paths."""
    if service.embed and service.embed.url:
        service = replace(service, url=service.embed.url)
    preferences = preferences or Preferences()
    proxy = Proxy(hub, preferences)

    async def http(request: Request):
        return await proxy.http(request, service, raw_path(request.scope), ui=True)

    async def websocket(ws):
        await proxy.websocket(ws, service)

    return GuardMiddleware(Starlette(routes=[Route("/{path:path}", http, methods=METHODS), WebSocketRoute("/{path:path}", websocket)]), preferences)


def create_inner_app(hub: Hub, preferences: Optional[Preferences] = None, providers: Optional[Providers] = None, studio: Optional[Studio] = None,
                     jobs: Optional[Jobs] = None) -> Starlette:
    """For the services themselves, without a password, because only they can reach it.

    ``GET /lease/<service>`` answers "granted" when the service has the GPU, which it keeps until it hangs up.
    ``/api/<service>/...``, ``/v1/...`` and ``/api/status`` are the same as outside: a service that uses the others' models
    asks here, and each request gets its turn. What comes back isn't kept in the files of the service that made it.
    ``/providers/<id>/v1/...`` is another provider's API, with the key from the settings.
    ``/studio/tools`` is what models in a chat can do with AI Studio itself (see studio.py).
    ``/api/jobs/...`` is the same as outside, for n8n's workflows."""
    preferences = preferences or Preferences()
    providers = providers or Providers(preferences)
    forward = _forward(hub, Proxy(hub, preferences))

    async def status(_: Request):
        return JSONResponse(await hub.status())

    async def lease(request: Request):
        service = hub.services.get(request.path_params["service"])
        if service is None:
            return JSONResponse({"detail": "No such service"}, 404)
        free = (lambda: hub.free_others(service)) if preferences.auto_unload else None

        async def lines() -> AsyncIterator[bytes]:
            granted, done = asyncio.Event(), asyncio.Event()

            async def hold():
                async with hub.gate.use(service.id, free, lease=True):
                    granted.set()
                    await done.wait()

            holder = asyncio.create_task(hold())
            try:
                while not granted.is_set() and not holder.done():
                    waiter = asyncio.create_task(granted.wait())
                    await asyncio.wait({waiter, holder}, timeout=HEARTBEAT, return_when=asyncio.FIRST_COMPLETED)
                    waiter.cancel()
                    if not granted.is_set():
                        yield b"waiting\n"
                if granted.is_set():
                    yield b"granted\n"
                    while True:  # a dead connection only shows when something is sent
                        await asyncio.sleep(HEARTBEAT)
                        yield b"held\n"
            finally:
                done.set()
                if not granted.is_set():
                    holder.cancel()

        return StreamingResponse(lines(), media_type="text/plain")

    async def problem(_: Request, e: HTTPException):  # with the reason as JSON, as FastAPI does it
        return JSONResponse({"detail": e.detail}, e.status_code)

    line = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    if jobs:
        add_job_routes(line, jobs)

    return Starlette(exception_handlers={StarletteHTTPException: problem}, middleware=[Middleware(NotAPerson)],
                     routes=[Route("/lease/{service}", lease), Route("/api/status", status),
                             Route("/providers/{provider}/{path:path}", providers.forward, methods=["GET", "POST"]),
                             *(studio_routes(studio) if studio else []),
                             *([Route(path, line) for path in ("/api/jobs", "/api/jobs/{path:path}")] if jobs else []),
                             *(Route(prefix + "/{path:path}", forward, methods=METHODS) for prefix in ("/api", "/v1"))])
