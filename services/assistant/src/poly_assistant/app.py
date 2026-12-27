"""The REST API. AI Studio's gateway serves /api/... as /api/assistant/..."""

from __future__ import annotations

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from pathlib import PurePath
from typing import Annotated, Any, AsyncIterator, Literal, Optional, Union
from urllib.parse import quote

import httpx
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi import Path as InPath
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from starlette.background import BackgroundTask

from poly_character.files import as_file, avatar as to_avatar, read_upload
from poly_character.models import CharacterFile, Manner, Part, SavedMemory, Voice
from poly_character.speech import speakable
from poly_character.studio import StudioError

from . import __version__, export
from .config import Settings
from .mind import read_aloud
from .models import AssistantFile, Effort, Profile, from_character
from .replies import Nothing, Options, Replies, Reply, say, shown
from .store import UNTITLED, NotFound, Store, title_from
from .studio import Studio

DESCRIPTION = """Assistants with a character of their own, for apps to build on. Each helps with anything, as Qwen Chat does: it thinks, uses tools, writes
code and looks at pictures, videos and documents. Next to that it has a personality, instructions, a memory that lasts from one chat to the next, a picture and,
if you like, a voice that shows its mood.

An app needs little of this: make an assistant once (`POST /api/assistants`), start a chat with the first message (`POST /api/assistants/{id}/messages`), and go on in it
(`POST /api/chats/{id}/messages`). Replies come as server-sent events while they are written, or whole with `"stream": false`.

Qwen Chat writes the replies; Qwen TTS or Chatterbox speaks them. These need to run too. Their turns on the GPU are taken care of."""
FILE_ID = r"^[0-9a-f]{32}(\.\w{1,8})?$"
PASSED_ON = ("content-type", "content-length", "content-range", "accept-ranges", "content-disposition", "cache-control", "x-content-type-options")

Fact = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
FileId = Annotated[str, StringConstraints(pattern=FILE_ID)]


class NewChat(BaseModel):
    assistant_id: str = Field(description="Who answers in it")
    title: str = Field("", max_length=200, description="Empty: taken from the first message")


class ChatChanges(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class Version(BaseModel):
    message_id: int = Field(description="One of the message's `versions`")


class Memory(BaseModel):
    text: Fact


class Again(BaseModel):
    effort: Optional[Effort] = Field(None, description="How much the model thinks before it answers. null: as set for the assistant")
    tools: Optional[bool] = Field(None, description="Let the model search the web, read web pages and calculate. null: as set for the assistant")
    speak: bool = Field(True, description="Also record the reply, if the assistant has a voice")
    context: str = Field("", max_length=16000, description="What your app knows about this moment and the assistant should know for this reply, e.g. 'The app shows the "
                         "recipe Carbonara, step 3 of 7. The timer has 4 minutes left.' It isn't stored: send it again with the next message if it still counts")
    utc_offset: int = Field(0, ge=-14 * 60, le=14 * 60, description="Your clock's offset from UTC in minutes, so that the assistant knows what time it is")
    stream: bool = Field(True, description="Send the reply as it is written, as server-sent events. Off: the finished message with its recording, as JSON")


class NewMessage(Again):
    text: str = Field("", max_length=200_000)
    attachments: list[FileId] = Field([], max_length=20, description="Ids of files uploaded with POST /api/files")


class NextMessage(NewMessage):
    edit_of: Optional[int] = Field(None, description="An earlier message of yours that this one replaces. The old version is kept, with everything after it, but what "
                                                     "the assistant learned from there on is forgotten")


class HowToSpeak(BaseModel):
    manner: Optional[Manner] = Field(None, description="How it sounds, from now on. null: as the assistant meant it")
    voice: Optional[Voice] = Field(None, description="Another voice, only for this recording. null: the assistant's")


class Speech(BaseModel):
    voice: Voice
    parts: list[Part] = Field(min_length=1, max_length=20)


class Saying(Manner):
    text: str = Field(min_length=1, max_length=8000)


def _event_stream(reply: Reply) -> StreamingResponse:
    events = reply.events()  # from now on, not from when the first of them is sent

    async def lines() -> AsyncIterator[str]:
        async for event in events:
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n" if event else ": still working\n\n"

    return StreamingResponse(lines(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def create_app(settings: Settings, transport: Optional[httpx.AsyncBaseTransport] = None) -> FastAPI:
    """``transport``: for tests, instead of the network."""
    store = Store(settings.data_dir, settings.outputs_dir)
    studio = Studio(settings.gateway_url, transport, settings.speech_gb)
    replies = Replies(store, studio)
    tidying: set[asyncio.Task] = set()

    async def empty_trash() -> None:
        """Attachments that can't be deleted now, because Qwen Chat isn't running, wait for the next time."""
        for file_id in store.trash():
            if await studio.delete_file(file_id):
                store.take_out(file_id)

    def tidy() -> None:
        task = asyncio.create_task(empty_trash())
        tidying.add(task)
        task.add_done_callback(tidying.discard)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        tidy()
        yield
        await replies.close()
        for task in list(tidying):
            task.cancel()
            await asyncio.wait({task})
        await studio.close()
        store.close()

    app = FastAPI(title="Assistant", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    @app.exception_handler(NotFound)
    async def not_found(_: Request, e: NotFound):
        return JSONResponse({"detail": str(e)}, 404)

    @app.exception_handler(StudioError)
    async def studio_error(_: Request, e: StudioError):
        return JSONResponse({"detail": str(e)}, 502)

    @app.exception_handler(Nothing)
    async def nothing(_: Request, e: Nothing):
        return JSONResponse({"detail": str(e)}, 409)

    # Endpoints are async even where they don't wait for anything, so that what they do isn't mixed with a reply being stored.

    def described(chat: dict[str, Any]) -> dict[str, Any]:
        state = replies.state(chat["id"])
        return chat | {"state": state, "running": state == "writing"}

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": []}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to the other services."""
        return {"unloaded": [], "vram": None}

    # ------------------------------------------------------------------ assistants

    @app.get("/api/assistants", tags=["assistants"], summary="All assistants, the one last talked to first")
    async def assistants():
        return {"assistants": store.list()}

    @app.post("/api/assistants", tags=["assistants"], status_code=201, summary="Make an assistant")
    async def create(profile: Profile):
        return store.create(profile)

    @app.post("/api/assistants/import", tags=["assistants"], status_code=201, summary="Load an assistant from a file")
    async def import_assistant(file: Annotated[Union[AssistantFile, CharacterFile], Field(discriminator="type")]):
        """Always makes a new one. A file with a character from the Character service works too: it keeps its personality, picture, voice and memories, and helps from
        now on."""
        file = from_character(file) if isinstance(file, CharacterFile) else file
        try:
            picture = to_avatar(base64.b64decode(file.avatar, validate=True)) if file.avatar else None
        except ValueError as e:
            raise HTTPException(400, "The picture in this file can't be read") from e
        made = store.create(file.profile)
        for memory in file.memories:
            store.add_memory(made["id"], memory.text, learned=memory.learned)
        return store.set_avatar(made["id"], picture) if picture else made

    @app.get("/api/assistants/{assistant_id}", tags=["assistants"], summary="An assistant")
    async def get(assistant_id: str):
        return store.get(assistant_id)

    @app.put("/api/assistants/{assistant_id}", tags=["assistants"], summary="Change an assistant")
    async def update(assistant_id: str, profile: Profile):
        """Replaces the whole profile. The chats, the memories and the picture stay. It counts from the next reply on."""
        return store.update(assistant_id, profile)

    @app.delete("/api/assistants/{assistant_id}", tags=["assistants"], status_code=204, summary="Delete an assistant with its chats and memories")
    async def delete(assistant_id: str):
        for chat in store.chats(assistant_id):
            await replies.stop(chat["id"])
        store.delete(assistant_id)
        tidy()

    @app.get("/api/assistants/{assistant_id}/export", tags=["assistants"], summary="Save an assistant as a file", response_model=AssistantFile)
    async def export_assistant(assistant_id: str):
        """The profile, the picture and the memories."""
        assistant, picture = store.get(assistant_id), store.avatar_file(assistant_id)
        return as_file(assistant["name"], "assistant", AssistantFile(
            type="assistant", **{k: assistant[k] for k in Profile.model_fields},
            avatar=base64.b64encode(picture.read_bytes()).decode() if picture.is_file() else "",
            memories=[SavedMemory(text=m["text"], learned=m["learned"]) for m in store.memories(assistant_id)]))

    @app.get("/api/assistants/{assistant_id}/avatar", tags=["assistants"], response_class=FileResponse, summary="The assistant's picture")
    async def avatar(assistant_id: str):
        store.get(assistant_id)
        file = store.avatar_file(assistant_id)
        if not file.is_file():
            raise NotFound("This assistant has no picture")
        return FileResponse(file, media_type="image/webp", headers={"Cache-Control": "private, no-cache"})

    @app.put("/api/assistants/{assistant_id}/avatar", tags=["assistants"], summary="Give the assistant a picture")
    async def set_avatar(assistant_id: str, image: UploadFile = File(...)):
        store.get(assistant_id)
        return store.set_avatar(assistant_id, to_avatar(await read_upload(image)))

    @app.delete("/api/assistants/{assistant_id}/avatar", tags=["assistants"], summary="Remove the assistant's picture")
    async def delete_avatar(assistant_id: str):
        return store.set_avatar(assistant_id, None)

    # ------------------------------------------------------------------ memory

    @app.get("/api/assistants/{assistant_id}/memories", tags=["memory"], summary="What the assistant remembers")
    async def memories(assistant_id: str):
        """``learned``: the assistant noted it itself, in ``chat_id`` if that is still there. The others are yours, and it never changes those."""
        store.get(assistant_id)
        return store.memories(assistant_id)

    @app.post("/api/assistants/{assistant_id}/memories", tags=["memory"], status_code=201, summary="Give the assistant a memory")
    async def add_memory(assistant_id: str, memory: Memory):
        """For what your app knows already, such as the person's name. It counts from the next reply on, in every chat."""
        return store.add_memory(assistant_id, memory.text)

    @app.put("/api/assistants/{assistant_id}/memories/{memory_id}", tags=["memory"], summary="Change a memory")
    async def set_memory(assistant_id: str, memory_id: int, memory: Memory):
        return store.set_memory(assistant_id, memory_id, memory.text)

    @app.delete("/api/assistants/{assistant_id}/memories/{memory_id}", tags=["memory"], status_code=204, summary="Make the assistant forget something")
    async def delete_memory(assistant_id: str, memory_id: int):
        store.delete_memory(assistant_id, memory_id)

    # ------------------------------------------------------------------ chats

    @app.get("/api/chats", tags=["chats"], summary="All chats, most recent first, or those that match a search")
    async def chats(q: str = Query("", max_length=200, description="Words to look for in titles and messages"),
                    assistant_id: Optional[str] = Query(None, description="Only the chats with this assistant")):
        """A chat found by one of its messages has a ``match`` with the message's id and an extract."""
        return {"chats": [described(c) for c in store.search(q, assistant_id)]}

    @app.post("/api/chats", tags=["chats"], status_code=201, summary="Start a chat")
    async def create_chat(body: NewChat):
        """It begins with the assistant's ``greeting``, if there is one. To send the first message at the same time, use
        ``POST /api/assistants/{assistant_id}/messages``."""
        return described(store.add_chat(body.assistant_id, body.title))

    @app.get("/api/chats/{chat_id}", tags=["chats"], summary="A chat with its messages")
    async def get_chat(chat_id: str):
        """``state``: ``writing`` a reply, ``remembering`` what is worth it, ``speaking`` while the voice message is recorded, or ``idle``. You can send the next
        message unless it is ``writing``.

        Of each message, ``versions`` lists the ids of all its versions, if you edited it or asked for another reply. ``steps`` are the tools a reply used on the way, with
        what was written before each. ``learned`` is what the assistant noted with it. ``audio``: there is a recording. With a ``summary``, the model gets that text
        instead of the messages before this one."""
        chat, messages = store.chat(chat_id), store.messages(chat_id)
        reply = replies.running.get(chat_id)
        if reply and reply.state == "writing":  # the store only gets the text at the end
            messages = [reply.message if m["id"] == reply.message["id"] else m for m in messages]
        return described(chat) | {"messages": [shown(m) for m in messages]}

    @app.patch("/api/chats/{chat_id}", tags=["chats"], summary="Rename a chat")
    async def change_chat(chat_id: str, body: ChatChanges):
        store.chat(chat_id)
        store.rename_chat(chat_id, body.title)
        return described(store.chat(chat_id))

    @app.delete("/api/chats/{chat_id}", tags=["chats"], status_code=204, summary="Delete a chat with its attachments and voice messages")
    async def delete_chat(chat_id: str):
        """The assistant still knows what it learned there."""
        store.chat(chat_id)
        await replies.stop(chat_id)
        store.delete_chat(chat_id)
        tidy()

    @app.post("/api/chats/{chat_id}/version", tags=["chats"], summary="Go to another version of a message")
    async def show_version(chat_id: str, body: Version):
        """Also brings back the messages that came after that version."""
        await idle(chat_id)
        store.message(chat_id, body.message_id)
        store.show_version(chat_id, body.message_id)
        return await get_chat(chat_id)

    @app.get("/api/chats/{chat_id}/export", tags=["chats"], summary="Download a chat", response_class=Response)
    async def export_chat(chat_id: str, format: Literal["markdown", "json"] = "markdown"):
        """Markdown has the conversation, JSON has everything: thoughts, tool results and other versions of messages."""
        chat, messages = store.chat(chat_id), store.messages(chat_id)
        if format == "json":
            everything = chat | {"current": [m["id"] for m in messages], "messages": [shown(m) for m in store.all_messages(chat_id)]}
            text, kind, extension = json.dumps(everything, ensure_ascii=False, indent=1), "application/json", "json"
        else:
            text, kind, extension = export.as_markdown(chat, store.get(chat["assistant_id"]), messages), "text/markdown; charset=utf-8", "md"
        return Response(text, media_type=kind, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(export.file_name(chat, extension))}"})

    # ------------------------------------------------------------------ replies

    async def idle(chat_id: str) -> None:
        """Afterwards, nothing goes on in the chat until this request waits for something else."""
        store.chat(chat_id)
        await replies.drop(chat_id)
        if replies.state(chat_id) == "writing":
            raise HTTPException(409, "This chat is still getting a reply")

    async def attached(body: NewMessage) -> list[dict[str, Any]]:
        if not body.text.strip() and not body.attachments:
            raise HTTPException(400, "The message is empty")

        async def keep(file_id: str) -> dict[str, Any]:
            try:
                return await studio.keep(file_id)
            except StudioError as e:
                if e.status == 404:
                    raise HTTPException(400, f"No file {file_id}") from e
                raise

        files = list(await asyncio.gather(*map(keep, body.attachments)))
        for file in files:
            store.take_out(file["id"])
        return files

    async def respond(chat_id: str, body: Again) -> Any:
        assistant = store.get(store.chat(chat_id)["assistant_id"])
        reply = replies.start(chat_id, Options(body.effort or assistant["effort"], assistant["tools"] if body.tools is None else body.tools, body.speak,
                                               body.context.strip(), body.utc_offset))
        if body.stream:
            return _event_stream(reply)
        await reply.finished.wait()
        return shown(reply.message)

    async def send(chat_id: str, body: NewMessage, files: list[dict[str, Any]], summary: str = "") -> Any:
        store.add_message(chat_id, "user", body.text, files, summary=summary)
        if store.chat(chat_id)["title"] == UNTITLED:
            store.rename_chat(chat_id, title_from(body.text, files))
        return await respond(chat_id, body)

    @app.post("/api/assistants/{assistant_id}/messages", tags=["replies"], summary="Start a chat with a message and get the reply")
    async def start_with(assistant_id: str, body: NewMessage):
        """The same as making a chat and sending the message there. ``chat_id`` of the reply says where to go on."""
        store.get(assistant_id)
        files = await attached(body)
        return await send(store.add_chat(assistant_id)["id"], body, files)

    @app.post("/api/chats/{chat_id}/messages", tags=["replies"], summary="Send a message and get the reply")
    async def send_message(chat_id: str, body: NextMessage):
        """The events are ``start`` (the reply so far), ``status`` (what is going on before there is text), ``reasoning`` and ``content`` (more text), ``step`` (what was
        written so far led to using tools; the text starts over), ``tool`` (a tool call with its result) and ``done`` (the finished reply).

        After ``done``, you can send the next message. If you go on listening, ``state`` says what else happens, and ``update`` has the reply again, first with what the assistant
        ``learned``, then with its recording (``audio``). The next message ends that early.

        The reply is finished and saved even if you stop listening."""
        await idle(chat_id)
        files = await attached(body)
        await idle(chat_id)
        summary = ""
        if body.edit_of is not None:
            edited = store.message(chat_id, body.edit_of)
            if edited["role"] != "user":
                raise HTTPException(400, "Only messages of yours can be edited")
            store.rewind(chat_id, edited)
            summary = edited["summary"]  # what came before is the same
        return await send(chat_id, body, files, summary)

    @app.post("/api/chats/{chat_id}/regenerate", tags=["replies"], summary="Write the last reply again")
    async def regenerate(chat_id: str, body: Again = Body(default_factory=Again)):
        """The old reply is kept as another version, unless it was empty. What the assistant learned with it is forgotten."""
        await idle(chat_id)
        messages = store.messages(chat_id)
        if not any(m["role"] == "user" for m in messages):
            raise HTTPException(400, "There is nothing to answer in this chat yet")
        if messages[-1]["role"] == "assistant":
            store.rewind(chat_id, messages[-1])
        return await respond(chat_id, body)

    @app.get("/api/chats/{chat_id}/stream", tags=["replies"], summary="Follow the reply that is being written")
    async def follow(chat_id: str):
        """The same events as when sending a message. 204 if nothing is going on."""
        store.chat(chat_id)
        reply = replies.running.get(chat_id)
        return _event_stream(reply) if reply else Response(status_code=204)

    @app.post("/api/chats/{chat_id}/stop", tags=["replies"], summary="Stop the reply, keeping what has been written")
    async def stop(chat_id: str):
        """Or, if the text is there already, whatever comes after it."""
        store.chat(chat_id)
        stopped = await replies.stop(chat_id)
        return {"stopped": stopped and shown(stopped)}

    # ------------------------------------------------------------------ speech

    @app.get("/api/chats/{chat_id}/messages/{message_id}/audio", tags=["speech"], summary="The recording of a reply",
             response_class=FileResponse, responses={200: {"content": {"audio/wav": {}}}})
    async def audio(chat_id: str, message_id: int):
        message = store.message(chat_id, message_id)
        if not message["audio"] or not (store.outputs / message["audio"]).is_file():
            raise NotFound("This message has no recording")
        return FileResponse(store.outputs / message["audio"], media_type="audio/wav")

    @app.post("/api/chats/{chat_id}/messages/{message_id}/speak", tags=["speech"], summary="Record a reply, or record it again")
    async def speak_message(chat_id: str, message_id: int, how: HowToSpeak = Body(default_factory=HowToSpeak)):
        """Code, tables and formulas are left out, and so is what comes after the first 3000 characters."""
        message = store.message(chat_id, message_id)
        if message["role"] != "assistant":
            raise Nothing("Only the assistant's messages can be recorded")
        await say(store, studio, store.get(store.chat(chat_id)["assistant_id"]), message, how.manner, how.voice)
        return shown(store.message(chat_id, message_id))

    @app.post("/api/assistants/{assistant_id}/speak", tags=["speech"], summary="Let the assistant say something", response_class=Response,
              responses={200: {"content": {"audio/wav": {}}}})
    async def speak_as(assistant_id: str, saying: Saying):
        """Words of your own in its voice, for a reminder or a notice of your app. Nothing is stored."""
        voice, words = store.get(assistant_id)["voice"], read_aloud(saying.text)
        if not voice:
            raise Nothing("This assistant has no voice")
        if not words:
            raise Nothing("There is nothing in this text that can be said out loud")
        return Response(await studio.speak(Voice(**voice), [Part(**saying.model_dump() | {"text": words})]), media_type="audio/wav")

    @app.post("/api/speak", tags=["speech"], summary="Try out a voice", response_class=Response, responses={200: {"content": {"audio/wav": {}}}})
    async def speak(speech: Speech):
        """Before you give it to an assistant. Nothing is stored."""
        parts = speakable(speech.parts)
        if not parts:
            raise Nothing("There is nothing in this text that can be said out loud")
        return Response(await studio.speak(speech.voice, parts), media_type="audio/wav")

    @app.post("/api/transcribe", tags=["speech"], summary="Speech to text")
    async def transcribe(audio: UploadFile = File(...), assistant_id: Optional[str] = Form(None, description="Prefer the speech service of this assistant's voice")):
        """With Whisper, in Qwen TTS or Chatterbox: the one that has models loaded, so that no other has to load."""
        voice = store.get(assistant_id)["voice"] if assistant_id else None
        return {"text": await studio.transcribe(audio.filename or "speech.wav", await read_upload(audio), voice and voice["engine"])}

    # ------------------------------------------------------------------ attachments

    @app.post("/api/files", tags=["attachments"], summary="Upload a file to attach to a message")
    async def upload(file: UploadFile = File(description="An image (JPEG, PNG, GIF, WebP, BMP), a video (MP4, WebM, MOV, MKV), a PDF or any text file (code, CSV, "
                                                         "Markdown, ...)")):
        """Qwen Chat keeps it. A file that isn't sent with a message is deleted after a day."""
        name = PurePath((file.filename or "file").replace("\\", "/")).name
        try:
            return await studio.upload(name, file.file, file.content_type or "application/octet-stream")
        except StudioError as e:
            if e.status in (400, 413, 415):
                raise HTTPException(e.status, str(e).removeprefix("Qwen Chat: ")) from e
            raise

    @app.get("/api/files/{file_id}", tags=["attachments"], summary="An attachment", response_class=StreamingResponse)
    async def get_file(request: Request, file_id: str = InPath(pattern=FILE_ID)):
        response = await studio.open_file(file_id, {k: v for k, v in request.headers.items() if k in ("range", "if-range")} | {"accept-encoding": "identity"})
        if response.status_code == 404:
            await response.aclose()
            raise NotFound("No such file")
        return StreamingResponse(response.aiter_raw(), response.status_code, {k: v for k, v in response.headers.items() if k in PASSED_ON},
                                 background=BackgroundTask(response.aclose))

    return app
