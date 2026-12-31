"""The other services of AI Studio, reached through the gateway, which gives each request its turn on the GPU."""

from __future__ import annotations

import json
import logging
import wave
from contextlib import aclosing
from typing import Any, AsyncIterator, Awaitable, BinaryIO, Callable, Mapping, NamedTuple, Optional
from urllib.parse import quote

import httpx

from .models import Part, ToolUse, Voice
from .speech import chatterbox_requests, join_wavs, qwen_request

log = logging.getLogger("uvicorn.error")

SHARE = "X-Share-GPU"  # tells the gateway which speech service and the chat model may stay loaded side by side
MOST_GB = 16           # a speech model that needs more room than this gets the GPU to itself
CONTEXT = 65536  # what Qwen Chat uses unless it is set up otherwise
FILES = "/api/qwen-chat/files"
ENGINES = {"qwen-tts": "Qwen TTS", "chatterbox": "Chatterbox"}


class Said(NamedTuple):
    """What the chat model answers: words, or the tools it wants to use first, or both."""

    text: str
    calls: list[ToolUse]


class StudioError(Exception):
    """Another service couldn't do its part. The message is for people. ``status``: what it answered with, if it did."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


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
    return StudioError(reason if who in reason else f"{who}: {reason}", response.status_code)


def _full(e: StudioError) -> bool:
    """Whether the memory wasn't enough, the GPU's or the computer's. All services say it with these words."""
    return "out of memory" in str(e)


def add_calls(calls: dict[int, dict[str, str]], delta: dict[str, Any]) -> None:
    """Puts together the tools that the model wants to use. Their names and arguments come in pieces."""
    for piece in delta.get("tool_calls") or []:
        call = calls.setdefault(piece.get("index") or 0, {"name": "", "arguments": ""})
        for key in call:
            call[key] += (piece.get("function") or {}).get(key) or ""


class Studio:
    """``speech_gb``: how much of the GPU the chat model leaves free when its answer will be spoken, so that neither model has to be
    unloaded for the other. 0: they take turns."""

    def __init__(self, gateway_url: str, transport: Optional[httpx.AsyncBaseTransport] = None, speech_gb: float = 0):
        self.speech_gb = speech_gb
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
        if not response.is_success:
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

    async def tools(self) -> list[dict[str, Any]]:
        """What Qwen Chat lets a model use, in the form that a request has them in."""
        found = await self._json("Qwen Chat", "GET", "/api/qwen-chat/tools")
        return found if isinstance(found, list) else []

    async def use(self, call: ToolUse) -> ToolUse:
        """Runs a tool. One that doesn't work out is a result too: the model reads why, and tries something else."""
        try:
            done = await self._json("Qwen Chat", "POST", f"/api/qwen-chat/tools/{quote(call.name, safe='')}", json={"arguments": call.arguments})
            return call.model_copy(update={"result": str(done["result"]), "error": bool(done["error"])})
        except (StudioError, KeyError, TypeError) as e:
            return call.model_copy(update={"result": f"Error: {e if isinstance(e, StudioError) else 'the tool gave no result'}", "error": True})

    # ------------------------------------------------------------------ attachments

    async def upload(self, name: str, file: BinaryIO, media_type: str) -> dict[str, Any]:
        return await self._json("Qwen Chat", "POST", FILES, files={"file": (name, file, media_type)})

    async def keep(self, file_id: str) -> dict[str, Any]:
        """So that it stays as long as a message here has it."""
        return await self._json("Qwen Chat", "POST", f"{FILES}/{file_id}/keep")

    async def parts(self, file: dict[str, Any]) -> list[dict[str, Any]]:
        """An attachment as the model gets it."""
        try:
            return await self._json("Qwen Chat", "GET", f"{FILES}/{file['id']}/parts")
        except StudioError as e:
            if e.status != 404:
                raise
            return [{"type": "text", "text": f"(The attachment \"{file['name']}\" is no longer there.)\n"}]

    async def delete_file(self, file_id: str) -> bool:
        """Whether it is gone."""
        try:
            await self._json("Qwen Chat", "DELETE", f"{FILES}/{file_id}")
        except StudioError as e:
            return e.status == 404
        return True

    async def open_file(self, file_id: str, headers: Mapping[str, str]) -> httpx.Response:
        """As it was uploaded. The answer is still to be read, and closed."""
        try:
            return await self.client.send(self.client.build_request("GET", f"{FILES}/{file_id}", headers=headers), stream=True)
        except httpx.HTTPError as e:
            raise StudioError("AI Studio's gateway can't be reached") from e

    # ------------------------------------------------------------------ the chat and the speech model side by side

    async def chat(self, request: dict[str, Any], speech: Optional[str] = None) -> str:
        return (await self.ask(request, speech)).text

    async def ask(self, request: dict[str, Any], speech: Optional[str] = None) -> Said:
        text, calls = "", {}
        async with aclosing(self.stream(request, speech)) as chunks:
            async for chunk in chunks:
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    text += delta.get("content") or ""
                    add_calls(calls, delta)
        return Said(text, [ToolUse(**calls[i]) for i in sorted(calls)] if request.get("tools") else [])

    async def stream(self, request: dict[str, Any], speech: Optional[str] = None) -> AsyncIterator[dict[str, Any]]:
        """The answer in the pieces it comes in. ``speech``: the service that will say it, if one will."""
        if speech and self.speech_gb:
            begun = False
            try:
                async for chunk in self._stream(request | {"leave_gb": self.speech_gb}, {SHARE: speech}):
                    begun = True
                    yield chunk
                return
            except StudioError as e:
                if begun or not _full(e):
                    raise
                log.warning("%s", e)
            async for chunk in self._stream(request):
                yield chunk
            self._set_room(0)  # it only runs with the GPU to itself
            return
        async for chunk in self._stream(request):
            yield chunk

    async def _with_speech(self, engine: str, ask: Callable[[dict[str, str]], Awaitable[httpx.Response]]) -> httpx.Response:
        """Runs ``ask``, which sends a request with these headers to a speech service, in the room that the chat model left."""
        room = self.speech_gb
        if not room:
            return await ask({})
        try:
            return await ask({SHARE: engine})
        except StudioError as e:
            if not _full(e):
                raise
        # What it loaded for other voices may be in the way.
        await self._send(ENGINES[engine], "POST", f"/api/{engine}/unload", params={"wait": "true"})
        try:
            return await ask({SHARE: engine})
        except StudioError as e:
            if not _full(e):
                raise
        response = await ask({})  # without the chat model
        if self.speech_gb == room:
            self._set_room(room + 4 if room + 4 <= MOST_GB else 0)
        return response

    def _set_room(self, gb: float) -> None:
        self.speech_gb = gb
        log.warning("There wasn't enough memory for the chat and the speech model together. From now on, %s", f"the chat model leaves {gb:g} GB free"
                    if gb else "they take turns, until this service starts again")

    # ------------------------------------------------------------------ requests

    async def _stream(self, request: dict[str, Any], headers: Optional[dict[str, str]] = None) -> AsyncIterator[dict[str, Any]]:
        """Streamed, so that hanging up makes the model stop at once."""
        try:
            async with self.client.stream("POST", "/v1/chat/completions", json=request | {"stream": True}, headers=headers) as response:
                if response.status_code != 200:
                    await response.aread()
                    raise _failed("Qwen Chat", response)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    if (data := line[5:].strip()) == "[DONE]":
                        return
                    chunk = json.loads(data)
                    if "error" in chunk:
                        error = chunk["error"]
                        raise StudioError(f"Qwen Chat: {error.get('message') if isinstance(error, dict) else error}")
                    yield chunk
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
            raise StudioError(f"{name} no longer has the voice that was chosen. Choose another one")
        if voice.engine == "qwen-tts":
            path, options = qwen_request(voice, kind, parts)
            return await self._audio(voice.engine, path, options)
        clips = [(pause, await self._audio(voice.engine, path, options)) for pause, path, options in chatterbox_requests(voice, parts)]
        try:
            return clips[0][1] if len(clips) == 1 else join_wavs(clips)
        except (wave.Error, EOFError) as e:
            raise StudioError(f"The recordings from {name} can't be joined: {e}") from e

    async def _audio(self, engine: str, path: str, options: dict[str, Any]) -> bytes:
        response = await self._with_speech(engine, lambda headers: self._send(ENGINES[engine], "POST", path, headers=headers, **options))
        if not response.content.startswith(b"RIFF"):
            raise StudioError(f"{ENGINES[engine]} gave something other than audio")
        return response.content

    async def transcribe(self, name: str, audio: bytes, prefer: Optional[str] = None) -> str:
        """With the speech service that is loaded already, if one is, because the other would have to load first."""
        rows = (await self._json("AI Studio", "GET", "/api/status"))["services"]
        running = {r["id"]: r for r in rows if r["id"] in ENGINES and r["state"] != "offline"}
        if not running:
            raise StudioError("Speech to text needs Qwen TTS or Chatterbox, and neither is running")
        engine = min(running, key=lambda i: (not running[i].get("loaded"), i != prefer, list(ENGINES).index(i)))
        answer = await self._with_speech(engine, lambda headers: self._send(
            ENGINES[engine], "POST", f"/api/{engine}/transcribe", files={"audio": (name, audio)}, headers=headers))
        try:
            return str(answer.json().get("text") or "").strip()
        except (ValueError, AttributeError) as e:
            raise StudioError(f"{ENGINES[engine]} gave an answer that can't be read") from e
