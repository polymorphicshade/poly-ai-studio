"""The speech services, as characters use them, and this service's own turn on the GPU. All of it goes through the gateway."""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Optional

import httpx
from poly_character.models import Voice
from poly_character.studio import ENGINES, SHARE, Studio as Services, StudioError

SELF = "/api/talk"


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

    async def _running(self) -> set[str]:
        rows = (await self._json("AI Studio", "GET", "/api/status"))["services"]
        return {r["id"] for r in rows if r["id"] in ENGINES and r["state"] != "offline"}

    async def needs(self) -> dict[str, bool]:
        running = await self._running()
        return {engine: engine in running for engine in ENGINES}

    async def any_voice(self) -> Voice:
        """For a face without a voice. Nobody hears it, but the mouth has to follow something."""
        running = await self._running()
        for engine, kind, language in (("qwen-tts", "native", "Auto"), ("chatterbox", "builtin", "en")):
            if engine not in running:
                continue
            voices: list[dict[str, Any]] = await self._json(ENGINES[engine], "GET", f"/api/{engine}/voices")
            fitting = sorted((v for v in voices if v.get("kind") == kind), key=lambda v: v.get("language") != "English")
            if fitting:
                return Voice(engine=engine, id=fitting[0]["id"], language=language)
        raise StudioError("Text needs Qwen TTS or Chatterbox, also for a face without a voice, because its mouth follows the sound. Neither is running")
