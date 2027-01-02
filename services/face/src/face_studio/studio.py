"""Wan and Qwen Image, reached through AI Studio's gateway, which gives each request its turn on the GPU."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger("uvicorn.error")

OVER = ("done", "error", "cancelled")
WAN, QWEN = "Wan", "Qwen Image"
PREFIX = {WAN: "/api/wan", QWEN: "/api/qwen-image"}
Update = Callable[[dict[str, Any]], None]


class StudioError(Exception):
    """Another service couldn't do its part. The message is for people."""


def _failed(who: str, response: httpx.Response) -> StudioError:
    try:
        reason = response.json().get("detail")
    except (ValueError, AttributeError):
        reason = None
    if isinstance(reason, list):
        reason = "; ".join(str(r.get("msg", r)) if isinstance(r, dict) else str(r) for r in reason)
    reason = str(reason or f"{response.status_code} {response.reason_phrase}")
    return StudioError(reason if who in reason else f"{who}: {reason}")


class Studio:
    def __init__(self, gateway_url: str, transport: httpx.AsyncBaseTransport | None = None, poll: float = 1.0):
        # A request can wait long for its turn on the GPU, so only connecting has a limit.
        self.client = httpx.AsyncClient(base_url=gateway_url, transport=transport, timeout=httpx.Timeout(None, connect=5.0), trust_env=False)
        self.poll = poll

    async def close(self) -> None:
        await self.client.aclose()

    async def _send(self, who: str, method: str, path: str, to: Path | None = None, **options: Any) -> httpx.Response:
        """``to``: write what comes back to this file."""
        try:
            async with self.client.stream(method, path, **options) as response:
                if to is None or response.status_code >= 400:
                    await response.aread()
                else:
                    with to.open("wb") as file:
                        async for chunk in response.aiter_bytes(2**20):
                            file.write(chunk)
        except httpx.ConnectError as e:
            raise StudioError("AI Studio's gateway can't be reached") from e
        except httpx.HTTPError as e:
            raise StudioError(f"{who} stopped answering: {e or type(e).__name__}") from e
        if response.status_code >= 400:
            raise _failed(who, response)
        return response

    async def _job(self, who: str, path: str, update: Update, data: dict[str, Any], files: list) -> dict[str, Any]:
        """Starts a job and follows it. It is cancelled when this is."""
        fields = {k: v if isinstance(v, str) else json.dumps(v) for k, v in data.items() if v is not None and v != ""}
        url = None
        sent = asyncio.ensure_future(self._send(who, "POST", PREFIX[who] + path, data=fields, files=files))
        try:
            job = (await asyncio.shield(sent)).json()
            url = f"{PREFIX[who]}/jobs/{job['id']}"
            while job["status"] not in OVER:
                update(job)
                await asyncio.sleep(self.poll)
                job = (await self._send(who, "GET", url)).json()
        except asyncio.CancelledError:
            await asyncio.shield(self._abandon(who, sent, url))
            raise
        except (ValueError, KeyError, TypeError) as e:
            raise StudioError(f"{who} gave an answer that can't be read") from e
        if job["status"] != "done":
            raise StudioError(f"{who}: {job.get('error') or 'the work was cancelled'}")
        return job

    async def _abandon(self, who: str, sent: asyncio.Future, url: str | None) -> None:
        if not url:
            # If the request has just arrived there, a job begins that nobody would know of. If it waits for the GPU, it is taken back.
            await asyncio.wait({sent}, timeout=3)
            if not sent.done():
                sent.cancel()
                return
            try:
                url = f"{PREFIX[who]}/jobs/{sent.result().json()['id']}"
            except (StudioError, ValueError, KeyError, TypeError):
                return
        try:
            await self.client.request("DELETE", url, timeout=10)
        except httpx.HTTPError as e:
            log.warning("%s could not be cancelled: %s", url, e)

    async def _save(self, who: str, job: dict[str, Any], kind: str, to: Path) -> None:
        found = job.get(kind) or []
        if not found:
            raise StudioError(f"{who} made nothing")
        await self._send(who, "GET", found[0]["url"] if isinstance(found[0], dict) else found[0], to)

    async def find(self, picture: Path, update: Update) -> list[dict[str, Any]]:
        """The faces in a picture, from left to right."""
        job = await self._job(WAN, "/face/find", update, {}, [("image", ("frame.png", picture.read_bytes(), "image/png"))])
        faces = (job.get("info") or {}).get("faces")
        if not isinstance(faces, list):
            raise StudioError(f"{WAN} gave an answer that can't be read")
        return faces

    async def check(self, video: Path, options: dict[str, Any], to: Path, update: Update) -> dict[str, Any]:
        """The video with what would be made anew in red. Returns what is known about it."""
        with video.open("rb") as file:
            job = await self._job(WAN, "/face/check", update, options, [("video", ("video.mp4", file, "video/mp4"))])
        await self._save(WAN, job, "videos", to)
        return job.get("info") or {}

    async def face(self, video: Path, face: Path, options: dict[str, Any], to: Path, update: Update) -> dict[str, Any]:
        """The video with the face of the picture. Returns the job. The result is only kept here."""
        with video.open("rb") as file:
            files = [("video", ("video.mp4", file, "video/mp4")), ("face", ("face.png", face.read_bytes(), "image/png"))]
            job = await self._job(WAN, "/face", update, {**options, "keep": False}, files)
        await self._save(WAN, job, "videos", to)
        return job

    async def picture(self, prompt: str, source: Path | None, seed: int, to: Path, update: Update) -> None:
        """A new picture, or a changed one."""
        size = {} if source else {"width": 1024, "height": 1024}
        files = [("image", ("face.png", source.read_bytes(), "image/png"))] if source else []
        job = await self._job(QWEN, "/edit" if source else "/generate", update, {"prompt": prompt, "seed": seed, "preview": "fast", **size}, files)
        await self._save(QWEN, job, "images", to)

    async def outline(self, head: bytes, box: list[float]) -> bytes:
        """What belongs to the head in a picture of it: white in a picture as large as that. ``box``: where the face is, in pixels."""
        middle = [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2]
        data = {"points": json.dumps([middle]), "box": json.dumps(box), "output": "mask"}
        return (await self._send(QWEN, "POST", f"{PREFIX[QWEN]}/segment", data=data, files=[("image", ("head.png", head, "image/png"))])).content

    async def status(self) -> dict[str, bool]:
        """Which of the two are running."""
        rows = (await self._send("AI Studio", "GET", "/api/status")).json().get("services", [])
        online = {r.get("id") for r in rows if r.get("state") != "offline"}
        return {"wan": "wan" in online, "qwen-image": "qwen-image" in online}
