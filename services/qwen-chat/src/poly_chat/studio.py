"""AI Studio itself as a tool: its notebook, its pictures, its voices and the rest. The gateway has these tools, because it knows the
other services; here they are only passed on."""

from __future__ import annotations

import time
from typing import Any, Callable, Optional
from urllib.parse import quote

import httpx

KNOWN_FOR = 300      # seconds that the list of tools is good for
AGAIN_AFTER = 15     # seconds until the gateway is asked again, if it didn't answer
PATIENCE = 90        # seconds for a tool; the gateway gives up before that, with a reason


class StudioError(Exception):
    """The gateway couldn't be asked. The message is for the model and the user."""


class Studio:
    def __init__(self, url: str, wanted: Callable[[], bool], transport: Optional[httpx.AsyncBaseTransport] = None):
        self.url, self.transport = url.rstrip("/"), transport  # without a url, there is no AI Studio around this
        self._wanted = wanted
        self._tools: list[dict[str, Any]] = []
        self._until = 0.0

    @property
    def on(self) -> bool:
        return bool(self.url) and self._wanted()

    async def definitions(self) -> list[dict[str, Any]]:
        """What there is, in OpenAI's format. Nothing if the gateway doesn't answer: a chat goes on without it."""
        if not self.on:
            return []
        if time.monotonic() >= self._until:
            try:
                async with self._client(3) as client:
                    found = (await client.get("/studio/tools")).raise_for_status().json()
                self._tools, self._until = found if isinstance(found, list) else [], time.monotonic() + KNOWN_FOR
            except (httpx.HTTPError, ValueError):
                self._tools, self._until = [], time.monotonic() + AGAIN_AFTER
        return self._tools

    async def run(self, name: str, arguments: dict[str, Any], most: int) -> tuple[str, bool]:
        """The result, of ``most`` characters, and whether it is an error."""
        try:
            async with self._client(PATIENCE) as client:
                done = (await client.post(f"/studio/tools/{quote(name, safe='')}", json={"arguments": arguments, "most": most})).raise_for_status().json()
            return str(done["result"]), bool(done["error"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            raise StudioError("AI Studio doesn't answer") from e

    def _client(self, seconds: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.url, transport=self.transport, timeout=httpx.Timeout(seconds, connect=3), trust_env=False)
