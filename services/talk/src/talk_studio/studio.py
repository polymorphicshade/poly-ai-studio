"""The speech services, as characters use them, Qwen Image, and this service's own turn on the GPU. All of it goes through the gateway."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import httpx
from poly_character.models import Voice
from poly_character.studio import ENGINES, SHARE, Studio as Services, StudioError

log = logging.getLogger("uvicorn.error")
SELF = "/api/talk"
PAINTER, PICTURES = "Qwen Image", "/api/qwen-image"
POLL = 1.0  # seconds


def _full(e: StudioError) -> bool:
    return "out of memory" in str(e)


class Studio(Services):
    async def _with_speech(self, engine: str, ask: Callable[[dict[str, str]], Awaitable[httpx.Response]]) -> httpx.Response:
        """Next to the model of the faces, if that left room for it, and else in its place."""
        try:
            return await ask({SHARE: engine})
        except StudioError as e:
            if not _full(e):
                raise
        return await ask({})

    async def render(self, clip_id: str, speech: Optional[str]) -> None:
        """Has this service make the video of a clip, when the gateway says that it is its turn. ``speech``: the service that is about
        to speak again, whose model stays loaded if there is room."""
        path = f"{SELF}/clips/{clip_id}/render"
        if speech:
            try:
                await self._send("Talk", "POST", path, headers={SHARE: speech})
                return
            except StudioError as e:
                if not _full(e):
                    raise
        await self._send("Talk", "POST", path)

    async def running(self) -> set[str]:
        """The ids of all services that are."""
        rows = (await self._json("AI Studio", "GET", "/api/status"))["services"]
        return {r["id"] for r in rows if r["state"] != "offline"}

    async def picture(self, prompt: str, source: Path, seed: int, update: Callable[[dict[str, Any]], None]) -> bytes:
        """A picture, changed as the ``prompt`` says. The job is cancelled when this is. ``update`` is told how it is going."""
        url = None
        sent = asyncio.ensure_future(self._json(PAINTER, "POST", f"{PICTURES}/edit", data={"prompt": prompt, "seed": str(seed), "preview": "off"},
                                                files={"image": ("face.png", source.read_bytes(), "image/png")}))
        try:
            job = await asyncio.shield(sent)
            url = f"{PICTURES}/jobs/{job['id']}"
            while job["status"] not in ("done", "error", "cancelled"):
                update(job)
                await asyncio.sleep(POLL)
                job = await self._json(PAINTER, "GET", url)
            if job["status"] == "done":
                return (await self._send(PAINTER, "GET", job["images"][0])).content
        except asyncio.CancelledError:
            await asyncio.shield(self._abandon(sent, url))
            raise
        except (KeyError, TypeError, IndexError) as e:
            raise StudioError(f"{PAINTER} gave an answer that can't be read") from e
        raise StudioError(f"{PAINTER}: {job.get('error') or 'the work was cancelled'}")

    async def _abandon(self, sent: asyncio.Future, url: Optional[str]) -> None:
        if not url:
            # If the request has just arrived there, a job begins that nobody would know of. If it waits for the GPU, it is taken back.
            await asyncio.wait({sent}, timeout=3)
            if not sent.done():
                sent.cancel()
                return
            try:
                url = f"{PICTURES}/jobs/{sent.result()['id']}"
            except (StudioError, KeyError, TypeError):
                return
        try:
            await self.client.request("DELETE", url, timeout=10)
        except httpx.HTTPError as e:
            log.warning("%s could not be cancelled: %s", url, e)

    async def any_voice(self) -> Voice:
        """For a face without a voice. Nobody hears it, but the mouth has to follow something."""
        running = await self.running()
        for engine, kind, language in (("qwen-tts", "native", "Auto"), ("chatterbox", "builtin", "en")):
            if engine not in running:
                continue
            voices: list[dict[str, Any]] = await self._json(ENGINES[engine], "GET", f"/api/{engine}/voices")
            fitting = sorted((v for v in voices if v.get("kind") == kind), key=lambda v: v.get("language") != "English")
            if fitting:
                return Voice(engine=engine, id=fitting[0]["id"], language=language)
        raise StudioError("Text needs Qwen TTS or Chatterbox, also for a face without a voice, because its mouth follows the sound. Neither is running")
