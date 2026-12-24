"""The other services of AI Studio, reached through the gateway, which gives each request its turn on the GPU."""

from __future__ import annotations

import json
import wave
from typing import Any, Optional

import httpx

from .models import Part, Voice
from .speech import chatterbox_requests, join_wavs, qwen_request

CONTEXT = 65536  # what Qwen Chat uses unless it is set up otherwise
ENGINES = {"qwen-tts": "Qwen TTS", "chatterbox": "Chatterbox"}


class StudioError(Exception):
    """Another service couldn't do its part. The message is for people."""


def _reason(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        error = body.get("error")
        reason = body.get("detail") or (error.get("message") if isinstance(error, dict) else error)
        if isinstance(reason, list):
            reason = "; ".join(str(r.get("msg", r)) if isinstance(r, dict) else str(r) for r in reason)
        if reason:
            return str(reason)
    return f"{response.status_code} {response.reason_phrase}"


def _failed(who: str, response: httpx.Response) -> StudioError:
    reason = _reason(response)
    return StudioError(reason if who in reason else f"{who}: {reason}")


class Studio:
    def __init__(self, gateway_url: str, transport: Optional[httpx.AsyncBaseTransport] = None):
        # A first request downloads and loads a model, so only connecting has a limit.
        self.client = httpx.AsyncClient(base_url=gateway_url, transport=transport, timeout=httpx.Timeout(None, connect=5.0), trust_env=False)

    async def close(self) -> None:
        await self.client.aclose()

    async def _send(self, who: str, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = await self.client.request(method, path, **options)
        except httpx.ConnectError as e:
            raise StudioError("AI Studio's gateway can't be reached") from e
        except httpx.HTTPError as e:
            raise StudioError(f"{who} stopped answering: {e or type(e).__name__}") from e
        if response.status_code != 200:
            raise _failed(who, response)
        return response

    async def _json(self, who: str, method: str, path: str, **options: Any) -> Any:
        try:
            return (await self._send(who, method, path, **options)).json()
        except ValueError as e:
            raise StudioError(f"{who} gave an answer that can't be read") from e

    async def context(self) -> int:
        """How many tokens the chat model reads at most."""
        try:
            return int((await self._json("Qwen Chat", "GET", "/api/qwen-chat/health"))["context"])
        except (StudioError, KeyError, TypeError, ValueError):
            return CONTEXT  # if something is wrong with the service, the request for the reply says so

    async def chat(self, request: dict[str, Any]) -> str:
        """Streamed, so that hanging up makes the model stop at once."""
        text = ""
        try:
            async with self.client.stream("POST", "/v1/chat/completions", json=request | {"stream": True}) as response:
                if response.status_code != 200:
                    await response.aread()
                    raise _failed("Qwen Chat", response)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    if (data := line[5:].strip()) == "[DONE]":
                        return text
                    chunk = json.loads(data)
                    if "error" in chunk:
                        error = chunk["error"]
                        raise StudioError(f"Qwen Chat: {error.get('message') if isinstance(error, dict) else error}")
                    for choice in chunk.get("choices") or []:
                        text += (choice.get("delta") or {}).get("content") or ""
        except httpx.ConnectError as e:
            raise StudioError("AI Studio's gateway can't be reached") from e
        except httpx.HTTPError as e:
            raise StudioError(f"Qwen Chat stopped answering: {e or type(e).__name__}") from e
        except ValueError as e:
            raise StudioError("Qwen Chat gave an answer that can't be read") from e
        raise StudioError("Qwen Chat stopped in the middle of the reply")

    async def speak(self, voice: Voice, parts: list[Part]) -> bytes:
        """``parts``: only what can be said, see speech.speakable()."""
        name = ENGINES[voice.engine]
        voices = await self._json(name, "GET", f"/api/{voice.engine}/voices")
        kind = next((v.get("kind", "") for v in voices if v.get("id") == voice.id), None)
        if kind is None:
            raise StudioError(f"{name} no longer has the voice of this character. Choose another one")
        if voice.engine == "qwen-tts":
            path, options = qwen_request(voice, kind, parts)
            return await self._audio(name, path, options)
        clips = [(pause, await self._audio(name, path, options)) for pause, path, options in chatterbox_requests(voice, parts)]
        try:
            return clips[0][1] if len(clips) == 1 else join_wavs(clips)
        except (wave.Error, EOFError) as e:
            raise StudioError(f"The recordings from {name} can't be joined: {e}") from e

    async def _audio(self, name: str, path: str, options: dict[str, Any]) -> bytes:
        response = await self._send(name, "POST", path, **options)
        if not response.content.startswith(b"RIFF"):
            raise StudioError(f"{name} gave something other than audio")
        return response.content

    async def transcribe(self, name: str, audio: bytes, prefer: Optional[str] = None) -> str:
        """With the speech service that is loaded already, if one is, because the other would have to load first."""
        rows = (await self._json("AI Studio", "GET", "/api/status"))["services"]
        running = {r["id"]: r for r in rows if r["id"] in ENGINES and r["state"] != "offline"}
        if not running:
            raise StudioError("Speech to text needs Qwen TTS or Chatterbox, and neither is running")
        engine = min(running, key=lambda i: (not running[i].get("loaded"), i != prefer, list(ENGINES).index(i)))
        answer = await self._json(ENGINES[engine], "POST", f"/api/{engine}/transcribe", files={"audio": (name, audio)})
        return str(answer.get("text") or "").strip()
