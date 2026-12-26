"""Models that others host: Anthropic's, and all that OpenRouter has.

Their keys are kept here, with the settings. The services that use them ask ``/providers/<id>/v1/...`` on the inner port,
and the key is added on the way. So no key gets into a container that runs what a model wrote."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Optional

import httpx
from fastapi import FastAPI, HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from .preferences import Preferences

TIMEOUT = httpx.Timeout(30, read=900)  # a model can think for minutes before it says something
# Only what answers a request. A key can do more, such as reading files or managing an organization.
ALLOWED = re.compile(r"GET v1/models(/[\w.:/-]+)?|POST v1/(messages|messages/count_tokens|chat/completions|responses)")
FORWARDED = ("content-type", "accept", "anthropic-version", "anthropic-beta")
MODELS_FOR = 600  # seconds to remember a list of models


@dataclass(frozen=True)
class Provider:
    name: str
    url: str

    def sign(self, key: str) -> dict[str, str]:
        return {"x-api-key": key} if self.name == "Anthropic" else {"authorization": f"Bearer {key}"}


PROVIDERS = {"anthropic": Provider("Anthropic", "https://api.anthropic.com"), "openrouter": Provider("OpenRouter", "https://openrouter.ai/api")}


class Providers:
    def __init__(self, preferences: Preferences, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.preferences = preferences
        self.client = httpx.AsyncClient(timeout=TIMEOUT, transport=transport, follow_redirects=False)
        self._models: dict[str, tuple[float, str, list[dict[str, Any]]]] = {}

    def _find(self, provider_id: str) -> tuple[Provider, str]:
        provider = PROVIDERS.get(provider_id)
        if provider is None:
            raise HTTPException(404, f"No such provider: {provider_id}")
        key = self.preferences.keys.get(provider_id)
        if not key:
            raise HTTPException(401, f"There is no key for {provider.name}. Add one in the settings of AI Studio.")
        return provider, key

    async def forward(self, request: Request) -> Response:
        """Passes a request on with the key, and the answer back as it comes."""
        path = request.path_params["path"]
        try:
            provider, key = self._find(request.path_params["provider"])
            if not ALLOWED.fullmatch(f"{request.method} {path}") or ".." in path:
                raise HTTPException(403, "Only requests to models are passed on")
        except HTTPException as e:  # in the form both kinds of programs understand
            return JSONResponse({"type": "error", "error": {"type": "api_error", "message": e.detail}}, e.status_code)
        headers = {k: v for k in FORWARDED if (v := request.headers.get(k))} | {"accept-encoding": "identity"} | provider.sign(key)
        query = f"?{request.url.query}" if request.url.query else ""
        upstream = self.client.build_request(request.method, f"{provider.url}/{path}{query}", headers=headers, content=await request.body() or None)
        try:
            response = await self.client.send(upstream, stream=True)
        except httpx.HTTPError as e:
            return JSONResponse({"type": "error", "error": {"type": "api_error", "message": f"{provider.name} can't be reached: {e or type(e).__name__}"}}, 502)

        async def content():
            try:
                async for chunk in response.aiter_raw():
                    yield chunk
            except httpx.HTTPError:
                pass  # all that's left is to end ours
            finally:
                await response.aclose()

        kept = {k: v for k, v in response.headers.items() if k in ("content-type", "content-encoding", "retry-after", "request-id")}
        return StreamingResponse(content(), response.status_code, kept)

    async def models(self, provider_id: str) -> list[dict[str, Any]]:
        """The models there are, by name."""
        provider, key = self._find(provider_id)
        seen = self._models.get(provider_id)
        if seen and seen[1] == key and time.monotonic() - seen[0] < MODELS_FOR:
            return seen[2]
        headers = {"anthropic-version": "2023-06-01"} | provider.sign(key)
        try:
            response = await self.client.get(f"{provider.url}/v1/models", params={"limit": 1000} if provider_id == "anthropic" else None, headers=headers)
            data = response.json()
        except (httpx.HTTPError, ValueError) as e:
            raise HTTPException(502, f"{provider.name} can't be reached: {e or type(e).__name__}") from e
        if response.status_code != 200:
            error = data.get("error") if isinstance(data, dict) else None
            raise HTTPException(502, f"{provider.name}: {(error or {}).get('message') or response.status_code}")
        models = [{"id": m["id"], "name": m.get("display_name") or m.get("name") or m["id"],
                   "context": m.get("max_input_tokens") or m.get("context_length")} for m in data.get("data", [])]
        if provider_id == "openrouter":  # hundreds, in no order
            models.sort(key=lambda m: m["name"].lower())
        self._models[provider_id] = (time.monotonic(), key, models)
        return models


def add_provider_routes(app: FastAPI, providers: Providers) -> None:
    @app.get("/api/providers", tags=["AI Studio"], summary="Who else hosts models that the tools can use, and whether there is a key for them")
    def list_providers():
        return {"providers": [{"id": i, "name": p.name, "ready": bool(providers.preferences.keys.get(i))} for i, p in PROVIDERS.items()]}

    @app.get("/api/providers/{provider_id}/models", tags=["AI Studio"], summary="The models of a provider there is a key for")
    async def provider_models(provider_id: str):
        return {"models": await providers.models(provider_id)}
