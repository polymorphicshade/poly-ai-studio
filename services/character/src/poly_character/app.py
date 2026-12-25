"""The REST API. AI Studio's gateway serves /api/... as /api/character/..."""

from __future__ import annotations

import io
from contextlib import asynccontextmanager
from typing import Annotated, Any, Optional

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field, StringConstraints

from . import __version__
from .config import Settings
from .models import Part, Profile, Voice
from .rooms import Nothing, Rooms
from .speech import speakable
from .store import NotFound, Store
from .studio import Studio, StudioError

DESCRIPTION = """Characters to chat with. Each has a personality, a memory of its own and, if you like, a voice that shows its mood.

Qwen Chat writes what they say; Qwen TTS or Chatterbox speaks it. These need to run too. Their turns on the GPU are taken care of."""
AVATAR_SIZE = 768
MAX_UPLOAD = 50 * 1024 * 1024

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
Fact = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class How(BaseModel):
    speak: bool = Field(True, description="Also record the reply, if the character has a voice")
    wait: bool = Field(False, description="Answer when the reply (and its recording) is done, instead of at once")
    utc_offset: int = Field(0, ge=-1440, le=1440, description="Your time zone in minutes from UTC, so that the character knows what time it is")


class NewMessage(How):
    text: Text


class Memory(BaseModel):
    text: Fact


class Speech(BaseModel):
    voice: Voice
    parts: list[Part] = Field(min_length=1, max_length=20)


async def _read(upload: UploadFile) -> bytes:
    data = await upload.read(MAX_UPLOAD + 1)
    if not data:
        raise HTTPException(400, "The file is empty")
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "The file is too large (50 MB at most)")
    return data


def _avatar(data: bytes) -> bytes:
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        image.thumbnail((AVATAR_SIZE, AVATAR_SIZE))
        out = io.BytesIO()
        image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB").save(out, "WEBP", quality=90)
        return out.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise HTTPException(400, "That file is not a picture that can be read") from e


def create_app(settings: Settings, transport: Optional[httpx.AsyncBaseTransport] = None) -> FastAPI:
    """``transport``: for tests, instead of the network."""
    store = Store(settings.data_dir, settings.outputs_dir)
    studio = Studio(settings.gateway_url, transport, settings.speech_gb)
    rooms = Rooms(store, studio)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await rooms.close()
        await studio.close()
        store.close()

    app = FastAPI(title="Character", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    @app.exception_handler(NotFound)
    async def not_found(_: Request, e: NotFound):
        return JSONResponse({"detail": str(e)}, 404)

    @app.exception_handler(StudioError)
    async def studio_error(_: Request, e: StudioError):
        return JSONResponse({"detail": str(e)}, 502)

    @app.exception_handler(Nothing)
    async def nothing(_: Request, e: Nothing):
        return JSONResponse({"detail": str(e)}, 409)

    def shown(message: dict[str, Any]) -> dict[str, Any]:
        return message | {"audio": bool(message["audio"])}

    # Endpoints are async even where they don't wait for anything, so that what they do isn't mixed with a reply being stored.

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": []}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to the other services."""
        return {"unloaded": [], "vram": None}

    # ------------------------------------------------------------------ characters

    @app.get("/api/characters", tags=["characters"], summary="All characters, with the last message of each")
    async def characters():
        return [c | rooms.status(c["id"]) for c in store.list()]

    @app.post("/api/characters", tags=["characters"], status_code=201, summary="Create a character")
    async def create(profile: Profile):
        return store.create(profile)

    @app.get("/api/characters/{character_id}", tags=["characters"], summary="A character")
    async def get(character_id: str):
        return store.get(character_id)

    @app.put("/api/characters/{character_id}", tags=["characters"], summary="Change a character")
    async def update(character_id: str, profile: Profile):
        """Replaces the whole profile. The conversation, the memories and the picture stay."""
        return store.update(character_id, profile)

    @app.delete("/api/characters/{character_id}", tags=["characters"], status_code=204, summary="Delete a character with everything that belongs to it")
    async def delete(character_id: str):
        await rooms.leave(character_id)
        store.delete(character_id)

    @app.get("/api/characters/{character_id}/avatar", tags=["characters"], response_class=FileResponse, summary="The character's picture")
    async def avatar(character_id: str):
        store.get(character_id)
        file = store.avatar_file(character_id)
        if not file.is_file():
            raise NotFound("This character has no picture")
        return FileResponse(file, media_type="image/webp", headers={"Cache-Control": "private, no-cache"})

    @app.put("/api/characters/{character_id}/avatar", tags=["characters"], summary="Give the character a picture")
    async def set_avatar(character_id: str, image: UploadFile = File(...)):
        store.get(character_id)
        return store.set_avatar(character_id, _avatar(await _read(image)))

    @app.delete("/api/characters/{character_id}/avatar", tags=["characters"], summary="Remove the character's picture")
    async def delete_avatar(character_id: str):
        return store.set_avatar(character_id, None)

    # ------------------------------------------------------------------ memory

    @app.get("/api/characters/{character_id}/memories", tags=["memory"], summary="What the character remembers")
    async def memories(character_id: str):
        """``learned``: the character noted it during a conversation. The others are yours, and it never changes those."""
        store.get(character_id)
        return store.memories(character_id)

    @app.post("/api/characters/{character_id}/memories", tags=["memory"], status_code=201, summary="Give the character a memory")
    async def add_memory(character_id: str, memory: Memory):
        store.add_memory(character_id, memory.text)
        return store.memories(character_id)

    @app.put("/api/characters/{character_id}/memories/{memory_id}", tags=["memory"], summary="Change a memory")
    async def set_memory(character_id: str, memory_id: int, memory: Memory):
        store.set_memory(character_id, memory_id, memory.text)
        return store.memories(character_id)

    @app.delete("/api/characters/{character_id}/memories/{memory_id}", tags=["memory"], summary="Make the character forget something")
    async def delete_memory(character_id: str, memory_id: int):
        store.delete_memory(character_id, memory_id)
        return store.memories(character_id)

    # ------------------------------------------------------------------ chat

    def conversation(character_id: str, limit: int = -1, before: Optional[int] = None, after: int = 0) -> dict[str, Any]:
        store.get(character_id)
        return {"messages": [shown(m) for m in store.messages(character_id, limit, after, before)], "total": store.count(character_id)} \
            | rooms.status(character_id)

    @app.get("/api/characters/{character_id}/messages", tags=["chat"], summary="The conversation")
    async def messages(character_id: str, limit: int = Query(100, ge=1, le=1000), before: Optional[int] = Query(None, description="Only messages older than this one")):
        """The newest messages, oldest first. ``state`` is ``thinking`` while the character writes, ``speaking`` while the reply that is
        already there is being recorded, else ``idle``. ``error`` says why there is no reply."""
        return conversation(character_id, limit, before)

    @app.post("/api/characters/{character_id}/messages", tags=["chat"], status_code=201, summary="Say something to the character")
    async def say(character_id: str, message: NewMessage):
        """Returns your message, and with ``wait`` also the reply. Otherwise ask for the messages again until ``state`` is ``idle``."""
        store.get(character_id)
        message_id = await rooms.say(character_id, message.text, message.speak, message.utc_offset)
        if message.wait:
            await rooms.settled(character_id)
        return conversation(character_id, after=message_id - 1)

    @app.post("/api/characters/{character_id}/reply", tags=["chat"], summary="Answer the last message again")
    async def reply(character_id: str, how: How):
        """Replaces the character's last reply. After an error or a stop, writes the missing one."""
        store.get(character_id)
        await rooms.answer(character_id, how.speak, how.utc_offset)
        if how.wait:
            await rooms.settled(character_id)
        return conversation(character_id, 100)

    @app.post("/api/characters/{character_id}/stop", tags=["chat"], summary="Stop writing or recording the reply")
    async def stop(character_id: str):
        store.get(character_id)
        await rooms.stop(character_id)
        return conversation(character_id, 100)

    @app.delete("/api/characters/{character_id}/messages", tags=["chat"], summary="Start the conversation over")
    async def clear(character_id: str, memories: bool = Query(False, description="Also forget what the character learned about you")):
        store.get(character_id)
        await rooms.leave(character_id)
        store.clear(character_id, memories)
        return conversation(character_id, 100)

    @app.delete("/api/characters/{character_id}/messages/{message_id}", tags=["chat"], summary="Delete a message")
    async def delete_message(character_id: str, message_id: int):
        store.message(character_id, message_id)
        await rooms.stop(character_id)
        store.delete_message(character_id, message_id)
        return conversation(character_id, 100)

    # ------------------------------------------------------------------ speech

    @app.post("/api/characters/{character_id}/messages/{message_id}/speak", tags=["speech"], summary="Record a message that has no recording")
    async def speak_message(character_id: str, message_id: int):
        return shown(await rooms.record(character_id, message_id))

    @app.get("/api/characters/{character_id}/messages/{message_id}/audio", tags=["speech"], summary="The recording of a message",
             response_class=FileResponse, responses={200: {"content": {"audio/wav": {}}}})
    async def audio(character_id: str, message_id: int):
        message = store.message(character_id, message_id)
        if not message["audio"]:
            raise NotFound("This message has no recording")
        return FileResponse(store.outputs / message["audio"], media_type="audio/wav")

    @app.post("/api/speak", tags=["speech"], summary="Try out a voice", response_class=Response, responses={200: {"content": {"audio/wav": {}}}})
    async def speak(speech: Speech):
        """Says something the way a character with this voice would. Nothing is stored."""
        parts = speakable(speech.parts)
        if not parts:
            raise Nothing("There is nothing in this text that can be said out loud")
        return Response(await studio.speak(speech.voice, parts), media_type="audio/wav")

    @app.post("/api/transcribe", tags=["speech"], summary="Speech to text")
    async def transcribe(audio: UploadFile = File(...), character_id: Optional[str] = Form(None, description="Prefer the speech service of this character's voice")):
        """With Whisper, in Qwen TTS or Chatterbox: the one that has models loaded, so that no other has to load."""
        voice = store.get(character_id)["voice"] if character_id else None
        return {"text": await studio.transcribe(audio.filename or "speech.wav", await _read(audio), voice and voice["engine"])}

    return app
