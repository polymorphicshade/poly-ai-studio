"""The other services: Code runs the agents, Blender builds the 3D models, and Pixel Art makes the sprites. All are asked through AI Studio's gateway."""

from __future__ import annotations

from typing import Any

import httpx

WAIT = httpx.Timeout(120, connect=5)


class GatewayError(Exception):
    """The other service refused, or isn't there. The message is for people."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _reason(response: httpx.Response) -> str:
    try:
        detail = response.json()["detail"]
    except (ValueError, KeyError, TypeError):
        return f"{response.status_code} {response.reason_phrase}"
    if isinstance(detail, list):
        return "; ".join(f"{'.'.join(str(x) for x in d.get('loc', [])[1:])}: {d.get('msg', '')}".removeprefix(": ") for d in detail if isinstance(d, dict))
    return str(detail)


class Gateway:
    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None):
        self.client = httpx.AsyncClient(base_url=url, transport=transport, timeout=WAIT, trust_env=False)

    async def close(self) -> None:
        await self.client.aclose()

    async def ask(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = await self.client.request(method, path, **options)
        except httpx.HTTPError as e:
            raise GatewayError(f"AI Studio's gateway can't be reached: {e or type(e).__name__}") from e
        if response.status_code >= 400:
            raise GatewayError(_reason(response), response.status_code)
        return response

    async def json(self, method: str, path: str, **options: Any) -> Any:
        response = await self.ask(method, path, **options)
        try:
            return response.json() if response.content else None
        except ValueError as e:
            raise GatewayError(f"{path} gave an answer that makes no sense") from e
