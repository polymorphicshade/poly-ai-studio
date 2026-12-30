"""ExcaliDash's own API, as far as it is needed here. Whoever has a drawing open sees what is stored through it at once."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx

MOST_LISTED = 2000


class DashError(Exception):
    """ExcaliDash didn't do it. The message is for people."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class Conflict(DashError):
    """Somebody has changed the drawing in the meantime."""


class ExcaliDash:
    def __init__(self, url: str, transport: Any = None):
        """``transport``: for tests, instead of the network."""
        self.client = httpx.AsyncClient(base_url=url, transport=transport, timeout=60, trust_env=False)
        self._token: dict[str, str] | None = None  # which changes need, against other websites
        self._asking = asyncio.Lock()

    async def close(self) -> None:
        await self.client.aclose()

    async def _send(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            return await self.client.request(method, path, **options)
        except httpx.ConnectError as e:
            raise DashError("ExcaliDash is not running", 503) from e
        except httpx.HTTPError as e:
            raise DashError(f"ExcaliDash stopped answering: {e or type(e).__name__}") from e

    async def _call(self, method: str, path: str, **options: Any) -> Any:
        response = None
        for again in (False, True):
            if method != "GET":
                options["headers"] = await self._proof(again)
            response = await self._send(method, path, **options)
            if method == "GET" or response.status_code != 403:  # the token has expired, or ExcaliDash started again
                break
        assert response is not None
        try:
            body = response.json() if response.content else {}
        except ValueError:
            body = {}
        if response.is_success:
            return body
        said = str((body.get("message") or body.get("error") or "") if isinstance(body, dict) else "") or response.reason_phrase
        if response.status_code == 409:
            raise Conflict(said, 409)
        if response.status_code == 404:
            raise DashError("No such drawing", 404)
        raise DashError(f"ExcaliDash: {said}")

    async def _proof(self, new: bool) -> dict[str, str]:
        async with self._asking:
            if self._token is None or new:
                response = await self._send("GET", "/csrf-token")  # its cookie stays in the client
                try:
                    got = response.json()
                    self._token = {str(got["header"]): str(got["token"])}
                except (ValueError, KeyError, TypeError) as e:
                    raise DashError(f"ExcaliDash doesn't take changes ({response.status_code})") from e
            return self._token

    @staticmethod
    def _path(drawing_id: str) -> str:
        if not re.fullmatch(r"[\w-]{1,100}", drawing_id):
            raise DashError("No such drawing", 404)
        return f"/drawings/{drawing_id}"

    async def problem(self) -> str | None:
        try:
            response = await self._send("GET", "/health", timeout=5)
        except DashError as e:
            return str(e)
        return None if response.is_success else f"ExcaliDash isn't ready ({response.status_code})"

    async def list(self) -> list[dict[str, Any]]:
        """Without those in the trash, the one last changed first."""
        rows: list[dict[str, Any]] = []
        while len(rows) < MOST_LISTED:
            got = await self._call("GET", "/drawings", params={"limit": 200, "offset": len(rows), "sortField": "updatedAt", "sortDirection": "desc"})
            page = got.get("drawings", []) if isinstance(got, dict) else got
            rows += page
            if len(page) < 200:
                break
        return [row for row in rows if row.get("collectionId") != "trash"]

    async def get(self, drawing_id: str) -> dict[str, Any]:
        """With ``elements``, ``appState``, ``files`` and ``version``."""
        return await self._call("GET", self._path(drawing_id), params={"omitPreview": 1})

    async def create(self, name: str) -> dict[str, Any]:
        return await self._call("POST", "/drawings", json={"name": name, "elements": [], "appState": {}, "files": {}})

    async def store(self, drawing_id: str, version: int, elements: list[dict[str, Any]], app_state: dict[str, Any] | None = None) -> None:
        """Raises Conflict if ``version`` isn't the newest any more."""
        await self._call("PUT", self._path(drawing_id), json={"version": version, "elements": elements} | ({"appState": app_state} if app_state is not None else {}))

    async def rename(self, drawing_id: str, name: str) -> None:
        await self._call("PUT", self._path(drawing_id), json={"name": name})

    async def discard(self, drawing_id: str) -> None:
        """Into its trash, where people can get it back."""
        await self._call("PUT", self._path(drawing_id), json={"collectionId": "trash"})
