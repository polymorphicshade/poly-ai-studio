"""The way to the models, and the only thing here that the agents can reach.

Each has a token, which stands for the provider chosen for it. The gateway adds the real key. An agent that works on a game can
also ask the Godot service for 3D models, pixel art and versions of that game: for nothing else, and for no other game."""

from __future__ import annotations

import json
import re

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from .config import Settings
from .instances import Instances

ALLOWED = re.compile(r"GET v1/models(/[\w.:/-]+)?|POST v1/(messages|messages/count_tokens|chat/completions|responses)")
FOR_GAMES = re.compile(r"(GET|POST) studio/(models|sprites|versions)")
FORWARDED = ("content-type", "accept", "anthropic-version", "anthropic-beta")
RETURNED = ("content-type", "content-encoding", "retry-after", "request-id", "x-should-retry")


def _error(message: str, status: int) -> JSONResponse:
    """In the form that programs for either API understand."""
    return JSONResponse({"type": "error", "error": {"type": "api_error", "message": message}}, status)


def _with_model(body: bytes, model: str) -> bytes:
    """A request to Qwen Chat, which only answers with another model than its own if ``use_model`` says so. The agents don't know that."""
    try:
        request = json.loads(body)
    except ValueError:
        return body  # Qwen Chat says what is wrong with it
    return json.dumps(request | {"use_model": model}).encode() if isinstance(request, dict) else body


def create_relay(settings: Settings, instances: Instances, transport: httpx.AsyncBaseTransport | None = None) -> Starlette:
    # The local model can have to wait long for its turn on the GPU, so only connecting has a limit.
    client = httpx.AsyncClient(base_url=settings.gateway_url, transport=transport, timeout=httpx.Timeout(None, connect=5), trust_env=False)

    async def forward(request: Request) -> Response:
        path = request.path_params["path"]
        token = request.headers.get("x-api-key") or request.headers.get("authorization", "").partition(" ")[2]
        instance = instances.by_token(token.strip()) if token else None
        provider = instance["setup"]["provider"] if instance else "own"
        game = instance.get("game") if instance else None
        about_game = bool(game and FOR_GAMES.fullmatch(f"{request.method} {path}"))
        if provider == "own" and not about_game:
            return _error("AI Studio doesn't know this token", 401)
        if not about_game and (not ALLOWED.fullmatch(f"{request.method} {path}") or ".." in path):
            return _error("Only requests to models are passed on", 404)
        headers = {k: v for k in FORWARDED if (v := request.headers.get(k))} | {"accept-encoding": "identity"}
        if about_game:
            target = f"/api/godot/games/{game}/{path.removeprefix('studio/')}"
        else:
            target = f"/{path}" if provider == "local" else f"/providers/{provider}/{path}"
        query = f"?{request.url.query}" if request.url.query else ""
        body = await request.body()
        if body and provider == "local" and not about_game and (model := instance["setup"].get("model")):
            body = _with_model(body, model)
        try:
            response = await client.send(client.build_request(request.method, target + query, headers=headers, content=body or None), stream=True)
        except httpx.HTTPError as e:
            return _error(f"AI Studio's gateway can't be reached: {e or type(e).__name__}", 502)

        async def content():
            try:
                async for chunk in response.aiter_raw():
                    yield chunk
            except httpx.HTTPError:
                pass  # all that's left is to end ours
            finally:
                await response.aclose()

        return StreamingResponse(content(), response.status_code, {k: v for k, v in response.headers.items() if k in RETURNED})

    app = Starlette(routes=[Route("/{path:path}", forward, methods=["GET", "POST"])])
    app.state.client = client
    return app
