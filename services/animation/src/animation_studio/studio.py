"""Qwen Image and Framepack, reached through AI Studio's gateway, which gives each request its turn on the GPU."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx

log = logging.getLogger("uvicorn.error")

OVER = ("done", "error", "cancelled")
QWEN, FRAMEPACK = "Qwen Image", "Framepack"
PREFIX = {QWEN: "/api/qwen-image", FRAMEPACK: "/api/framepack"}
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

    async def _send(self, who: str, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = await self.client.request(method, path, **options)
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

    async def pose(self, picture: bytes, hands: bool, face: bool, update: Update) -> dict[str, Any]:
        """Everyone in the picture."""
        job = await self._job(QWEN, "/controlnet/detect", update, {"control_type": "pose", "options": {"hands": hands, "face": face}}, [("image", ("frame.png", picture, "image/png"))])
        pose = (job.get("info") or {}).get("pose")
        if not isinstance(pose, dict):
            raise StudioError(f"{QWEN} gave an answer that can't be read")
        return pose

    async def picture(self, prompt: str, pose: dict[str, Any], references: list[bytes], options: dict[str, Any], update: Update) -> bytes:
        """The character in a pose."""
        files = [("references", (f"{i}.png", data, "image/png")) for i, data in enumerate(references)]
        job = await self._job(QWEN, "/controlnet", update, {"prompt": prompt, "control_type": "pose", "pose": pose, "preview": "fast", **options}, files)
        return await self._file(QWEN, job, "images")

    async def face(self, picture: bytes, face: bytes, box: list[int], options: dict[str, Any], update: Update) -> bytes:
        """The picture with another face inside of the box."""
        files = [("image", ("picture.png", picture, "image/png")), ("face", ("face.png", face, "image/png"))]
        job = await self._job(QWEN, "/face", update, {"selection": {"polygons": [], "boxes": [box]}, "preview": "fast", **options}, files)
        return await self._file(QWEN, job, "images")

    async def video(self, pictures: list[bytes], face: bytes | None, options: dict[str, Any], update: Update) -> tuple[str, bytes]:
        """A video through the pictures: Framepack's ID of it, and the file."""
        files = [("images", (f"{i}.png", data, "image/png")) for i, data in enumerate(pictures)]
        if face:
            files.append(("face", ("face.png", face, "image/png")))
        job = await self._job(FRAMEPACK, "/sequence", update, options, files)
        return job["id"], await self._file(FRAMEPACK, job, "videos")

    async def change_speed(self, job_id: str, speed: float, interpolation: str, update: Update) -> bytes:
        operations = [{"op": "interpolate", "interpolation": interpolation, "speed": speed}]
        return await self._file(FRAMEPACK, await self._job(FRAMEPACK, "/postprocess", update, {"source_job": job_id, "operations": operations}, []), "videos")

    async def _file(self, who: str, job: dict[str, Any], kind: str) -> bytes:
        found = job.get(kind) or []
        if not found:
            raise StudioError(f"{who} made nothing")
        url = found[0]["url"] if isinstance(found[0], dict) else found[0]
        return (await self._send(who, "GET", url)).content

    async def status(self) -> dict[str, bool]:
        """Which of the two are running."""
        rows = (await self._send("AI Studio", "GET", "/api/status")).json().get("services", [])
        online = {r.get("id") for r in rows if r.get("state") != "offline"}
        return {"qwen-image": "qwen-image" in online, "framepack": "framepack" in online}
