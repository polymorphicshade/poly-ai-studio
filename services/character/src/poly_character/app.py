"""The REST API. AI Studio's gateway serves /api/... as /api/character/..."""

from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from typing import Annotated, Any, Iterable, Optional

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, StringConstraints

from . import __version__
from .attachments import MOST_FILES, Attachments, FileId
from .config import Settings
from .files import as_file, avatar as to_avatar, read_upload
from .mind import ALWAYS, PLACES, SYSTEM_MESSAGE
from .models import MOST_MESSAGES, NARRATOR, YOU, Action, Cast, CharacterFile, Context, Manner, Me, NewCharacter, NewChat, Part, Profile, SavedMemory, ScenarioFile, Scene, Voice
from .rooms import Nothing, Rooms
from .speech import speakable
from .store import NotFound, Store
from .studio import Studio, StudioError

DESCRIPTION = """Characters to chat with. Each has a personality, a temperament, a memory of its own and, if you like, a voice that shows its mood.
You can have any number of chats with each, all with their own scene and, next to the character's memory, their own memories. Several characters can be in
one chat, and talk to each other. You can attach pictures, videos and documents to a message, which the characters see.
Characters and the settings of chats can be saved as JSON files and loaded again.

Qwen Chat writes what they say; Qwen TTS or Chatterbox speaks it. These need to run too. Their turns on the GPU are taken care of."""

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
Fact = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class How(BaseModel):
    speak: bool = Field(True, description="Also record the reply, if the character has a voice")
    wait: bool = Field(False, description="Answer when the reply (and its recording) is done, instead of at once")
    utc_offset: int = Field(0, ge=-1440, le=1440, description="Your time zone in minutes from UTC, so that the character knows what time it is")


class Answer(How):
    character_id: Optional[str] = Field(None, description="Who answers, if several characters are in the chat. null: whoever you are talking "
                                                          "to, which the chat model finds out. If that is several, or everyone, they answer one after the other. For another reply, "
                                                          "the one it is by")


class Turn(How):
    character_id: Optional[str] = Field(None, description="Who speaks. null: the one after the character who spoke last, in the order of the chat's ``characters``")


class Story(How):
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=8000)] = Field("", description="What is to happen, e.g. 'They find out that one of them took the "
        "money, and Teo confesses'. The characters don't get to know it. Empty: the last story goes on, or if there was none, whatever fits happens")
    length: int = Field(12, ge=1, le=MOST_MESSAGES, description="How many messages the characters write at most. The story can end earlier, but not before half of them or 6")


class NewMessage(Answer):
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=8000)] = Field("", description="What is in square brackets becomes a message of the narrator, "
        "before this one: '[The lights go out.] Who's there?'. Links like [this](address) don't count. Only files of yours can do without words")
    attachments: list[FileId] = Field([], max_length=MOST_FILES, description="Ids of files uploaded with POST /api/files. Everyone in the chat sees them")
    sender: str = Field(YOU, description="Who says it. `user`: you. The id of a character in the chat: you write it on the character's behalf, and it is spoken "
                                         "in that character's voice. `narrator`: nobody. It tells what happens, as in a story, and also what characters do, who "
                                         "go along with it")
    action: Optional[Action] = Field(None, description="What the sender is doing from now on, e.g. 'standing at the window'. It counts until you change it. "
                                                       "Empty: nothing any more. null: the same as before")
    context: Optional[Context] = Field(None, description="What is happening from now on, e.g. 'The lights just went out'. It counts until you change it. "
                                                         "Empty: nothing any more. null: the same as before")
    everyone: bool = Field(False, description="All characters in the chat answer, one after the other, and each hears those before. They do so in the order of "
                                              "the chat's ``characters``, or first the one of ``character_id``. Quicker than letting the chat model find out that you mean all of them")
    reply: bool = Field(True, description="false: nobody answers. The message is only added, and you can ask for a turn later")


class Doing(BaseModel):
    character_id: Optional[str] = Field(None, description="Who does it. null: you")
    action: Action = Field(description="In your own words. Empty: nothing in particular")


class Acting(BaseModel):
    character_id: str = Field(description="Who does something")


class Happening(BaseModel):
    context: Context = Field(description="In your own words. Empty: nothing in particular")


class Memory(BaseModel):
    text: Fact
    chat_id: Optional[str] = Field(None, description="Only for this chat, and gone when it is deleted. null: the character has it in every chat. "
                                                     "When you change a memory and leave this out, it stays where it is")


class Words(BaseModel):
    text: Text


class SystemMessage(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=30000)] = Field(description="With places in curly brackets. Empty: the one that comes with AI Studio")


class HowToSpeak(BaseModel):
    parts: list[Manner] = Field(min_length=1, max_length=20, description="One for each part of the message, in the same order")
    voice: Optional[Voice] = Field(None, description="Another voice, only for this message. null: the one it was recorded with, or else the character's or yours")


class Speech(BaseModel):
    voice: Voice
    parts: list[Part] = Field(min_length=1, max_length=20)


def _found(cast: Iterable[Cast], here: list[dict[str, Any]]) -> list[str]:
    """The ids of those in a scenario, each of them someone else."""
    cast, ids = list(cast), {c["id"] for c in here}
    found = {i: member.id for i, member in enumerate(cast) if member.id in ids}
    missing = []
    for i, member in enumerate(cast):
        if i not in found:
            match = next((c["id"] for c in here if c["name"].casefold() == member.name.strip().casefold() and c["id"] not in found.values()), None)
            if match:
                found[i] = match
            else:
                missing.append(member.name)
    if missing:
        raise HTTPException(409, f"This scenario needs {' and '.join(missing)}. Load or make {'that character' if len(missing) == 1 else 'these characters'} first")
    if len(set(found.values())) < len(cast):
        raise HTTPException(422, "The same character is in this scenario twice")
    return [found[i] for i in range(len(cast))]


def create_app(settings: Settings, transport: Optional[httpx.AsyncBaseTransport] = None) -> FastAPI:
    """``transport``: for tests, instead of the network."""
    store = Store(settings.data_dir, settings.outputs_dir)
    studio = Studio(settings.gateway_url, transport, settings.speech_gb)
    rooms = Rooms(store, studio)
    files = Attachments(store, studio)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        files.tidy()
        yield
        await rooms.close()
        await files.close()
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

    # ------------------------------------------------------------------ you

    @app.get("/api/me", tags=["you"], summary="Your own voice")
    async def me() -> Me:
        return store.me()

    @app.put("/api/me", tags=["you"], summary="Choose a voice for your own messages")
    async def set_me(me: Me) -> Me:
        """It counts from the next recording on. Messages that have one keep it."""
        store.set_me(me)
        return store.me()

    # ------------------------------------------------------------------ characters

    @app.get("/api/system-message", tags=["characters"], summary="The system message for all characters")
    async def system_message():
        """What the chat model is told about every character that has no ``system_message`` of its own. ``original`` is the one that comes with AI Studio,
        which is used until you change it. ``places`` are filled in for each reply. Those that are ``always`` sent come at the end of a message that has no place for them."""
        return {"text": store.system_message() or SYSTEM_MESSAGE, "original": SYSTEM_MESSAGE,
                "places": [{"name": name, "description": text, "always": name in ALWAYS} for name, text in PLACES.items()]}

    @app.put("/api/system-message", tags=["characters"], summary="Change the system message for all characters")
    async def set_system_message(message: SystemMessage):
        """It counts from the next reply on, in every chat, for new characters and for those there are. Characters with a ``system_message`` of their own keep that."""
        store.set_system_message("" if message.text == SYSTEM_MESSAGE else message.text)
        return await system_message()

    def described(chat: dict[str, Any]) -> dict[str, Any]:
        return chat | rooms.status(chat["id"])

    def complete(character: dict[str, Any]) -> dict[str, Any]:
        return character | {"chats": [described(c) for c in store.chats(character["id"])]}

    @app.get("/api/characters", tags=["characters"], summary="All characters with their chats")
    async def characters():
        """The one last talked to comes first, and so do the chats of each. ``last`` is the last message of a chat."""
        return [c | {"chats": [described(chat) for chat in c["chats"]]} for c in store.list()]

    @app.post("/api/characters", tags=["characters"], status_code=201, summary="Create a character")
    async def create(character: NewCharacter):
        """Comes with a first chat, whose id is in ``chats``."""
        made = store.create(character.profile)
        store.add_chat([made["id"]], character.chat)
        return complete(made)

    @app.get("/api/characters/{character_id}/export", tags=["files"], summary="Save a character as a file", response_model=CharacterFile)
    async def export_character(character_id: str):
        """The profile, the picture and the memories that count in every chat."""
        character, picture = store.get(character_id), store.avatar_file(character_id)
        return as_file(character["name"], "character", CharacterFile(
            type="character", **{k: character[k] for k in Profile.model_fields},
            avatar=base64.b64encode(picture.read_bytes()).decode() if picture.is_file() else "",
            memories=[SavedMemory(text=m["text"], learned=m["learned"]) for m in store.memories(character_id) if not m["chat_id"]]))

    @app.post("/api/characters/import", tags=["files"], status_code=201, summary="Load a character from a file")
    async def import_character(file: CharacterFile):
        """Always makes a new character, with an empty first chat."""
        try:
            picture = to_avatar(base64.b64decode(file.avatar, validate=True)) if file.avatar else None
        except ValueError as e:
            raise HTTPException(400, "The picture in this file can't be read") from e
        made = store.create(file.profile)
        if picture:
            store.set_avatar(made["id"], picture)
        for memory in file.memories:
            store.add_memory(made["id"], memory.text, learned=memory.learned)
        store.add_chat([made["id"]], Scene())
        return complete(store.get(made["id"]))

    @app.get("/api/characters/{character_id}", tags=["characters"], summary="A character with its chats")
    async def get(character_id: str):
        return complete(store.get(character_id))

    @app.put("/api/characters/{character_id}", tags=["characters"], summary="Change a character")
    async def update(character_id: str, profile: Profile):
        """Replaces the whole profile. The chats, the memories and the picture stay."""
        return complete(store.update(character_id, profile))

    @app.delete("/api/characters/{character_id}", tags=["characters"], status_code=204, summary="Delete a character with everything that belongs to it")
    async def delete(character_id: str):
        """A chat with other characters goes on without it, and keeps what it said."""
        for chat in store.chats(character_id):
            await rooms.leave(chat["id"])
        store.delete(character_id)
        files.tidy()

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
        return complete(store.set_avatar(character_id, to_avatar(await read_upload(image))))

    @app.delete("/api/characters/{character_id}/avatar", tags=["characters"], summary="Remove the character's picture")
    async def delete_avatar(character_id: str):
        return complete(store.set_avatar(character_id, None))

    # ------------------------------------------------------------------ memory

    @app.get("/api/characters/{character_id}/memories", tags=["memory"], summary="What the character remembers")
    async def memories(character_id: str, chat_id: Optional[str] = Query(None, description="Only what the character remembers in this chat: its own memories, and the chat's")):
        """``chat_id``: the chat that a memory belongs to; null for those the character has in every chat. ``learned``: the character noted it
        during a conversation, with the message ``message_id`` if that is still there. The others are yours, and it never changes those."""
        store.get(character_id)
        return store.memories(character_id, chat_id)

    @app.post("/api/characters/{character_id}/memories", tags=["memory"], status_code=201, summary="Give the character a memory")
    async def add_memory(character_id: str, memory: Memory):
        store.add_memory(character_id, memory.text, memory.chat_id)
        return store.memories(character_id)

    @app.put("/api/characters/{character_id}/memories/{memory_id}", tags=["memory"], summary="Change a memory, or where it belongs")
    async def set_memory(character_id: str, memory_id: int, memory: Memory):
        if "chat_id" in memory.model_fields_set:
            store.move_memory(character_id, memory_id, memory.chat_id)
        store.set_memory(character_id, memory_id, memory.text)
        return store.memories(character_id)

    @app.delete("/api/characters/{character_id}/memories/{memory_id}", tags=["memory"], summary="Make the character forget something")
    async def delete_memory(character_id: str, memory_id: int):
        store.delete_memory(character_id, memory_id)
        return store.memories(character_id)

    # ------------------------------------------------------------------ chats

    @app.post("/api/characters/{character_id}/chats", tags=["chat"], status_code=201, summary="Start another chat with a character")
    async def add_chat(character_id: str, chat: NewChat):
        """With ``characters``, others are in it too. This one is added if it isn't among them."""
        characters = chat.characters or []
        return described(store.add_chat(characters if character_id in characters else [character_id, *characters], chat.scene))

    @app.get("/api/chats/{chat_id}/export", tags=["files"], summary="Save the settings of a chat as a file", response_model=ScenarioFile)
    async def export_chat(chat_id: str):
        """The scene, who is in it, what is happening, what everyone is doing, and the memories that you wrote for this chat. The characters are only named: they are
        saved by themselves. Messages are not in it, nor is what was learned from them."""
        chat = store.chat(chat_id)
        cast = [Cast(id=i, name=store.get(i)["name"], action=chat["actions"].get(i, ""), memories=[
            SavedMemory(text=m["text"]) for m in store.memories(i, chat_id) if m["chat_id"] and not m["learned"]]) for i in chat["characters"]]
        return as_file(chat["title"] or ", ".join(c.name for c in cast), "scenario", ScenarioFile(
            type="scenario", **{k: chat[k] for k in Scene.model_fields}, context=chat["context"], action=chat["actions"].get(YOU, ""), characters=cast))

    @app.post("/api/chats/import", tags=["files"], status_code=201, summary="Start a chat from a file with its settings")
    async def import_chat(file: ScenarioFile):
        """Its characters have to be here. They are found by their id, or else by their name, the newest one first."""
        characters = _found(file.characters, sorted(store.list(), key=lambda c: -c["created"]))
        chat_id = store.add_chat(characters, file.scene)["id"]
        store.set_context(chat_id, file.context)
        store.set_action(chat_id, YOU, file.action)
        for character_id, member in zip(characters, file.characters):
            store.set_action(chat_id, character_id, member.action)
            for memory in member.memories:
                store.add_memory(character_id, memory.text, chat_id, memory.learned)
        store.greet(chat_id, file.greeting)  # with what is happening and what the first one is doing
        return described(store.chat(chat_id))

    @app.get("/api/chats/{chat_id}", tags=["chat"], summary="A chat's scene")
    async def get_chat(chat_id: str):
        return described(store.chat(chat_id))

    @app.put("/api/chats/{chat_id}", tags=["chat"], summary="Change a chat's scene")
    async def set_scene(chat_id: str, chat: NewChat):
        """Replaces the whole scene. It counts from the next reply on. Another greeting only shows when the conversation hasn't begun yet.
        With ``characters``, also who is in the chat, which stops a reply that is being written."""
        before = store.chat(chat_id)
        if chat.characters and chat.characters != before["characters"]:
            for character_id in chat.characters:
                store.get(character_id)
            await rooms.stop(chat_id)
        return described(store.set_scene(chat_id, chat.scene, chat.characters))

    @app.put("/api/chats/{chat_id}/action", tags=["chat"], summary="Say what someone is doing")
    async def set_action(chat_id: str, doing: Doing):
        """Apart from what is said. Everyone in the chat knows it from the next reply on, until it changes. ``actions`` has them all, by the id of the
        character, and yours as ``user``. Each message keeps what its speaker was doing."""
        store.set_action(chat_id, doing.character_id or YOU, doing.action)
        return described(store.chat(chat_id))

    @app.post("/api/chats/{chat_id}/action", tags=["chat"], summary="Think up what a character is doing")
    async def act(chat_id: str, acting: Acting):
        """The chat model finds something that fits the character, what was said last, what is happening and what everyone is doing. It takes the place of
        the character's action, and nobody says anything. Ask again for something else."""
        store.chat(chat_id)
        await rooms.act(chat_id, acting.character_id)
        return described(store.chat(chat_id))

    @app.put("/api/chats/{chat_id}/context", tags=["chat"], summary="Say what is happening")
    async def set_context(chat_id: str, happening: Happening):
        """Around everyone, apart from what each of them is doing and from what is said. It counts from the next reply on, until it changes, and more than
        the ``situation``, which is how the chat began. Each message where it is something new has it as ``context``."""
        store.set_context(chat_id, happening.context)
        return described(store.chat(chat_id))

    @app.delete("/api/chats/{chat_id}", tags=["chat"], status_code=204, summary="Delete a chat with its messages and its own memories")
    async def delete_chat(chat_id: str):
        store.chat(chat_id)
        await rooms.leave(chat_id)
        store.delete_chat(chat_id)
        files.tidy()

    def conversation(chat_id: str, limit: int = -1, before: Optional[int] = None, after: int = 0) -> dict[str, Any]:
        chat = store.chat(chat_id)
        return {"messages": [shown(m) for m in store.messages(chat_id, limit, after, before)], "total": store.count(chat_id),
                "actions": chat["actions"], "context": chat["context"]} | rooms.status(chat_id)

    @app.get("/api/chats/{chat_id}/messages", tags=["chat"], summary="The conversation")
    async def messages(chat_id: str, limit: int = Query(100, ge=1, le=1000), before: Optional[int] = Query(None, description="Only messages older than this one")):
        """The newest messages, oldest first. ``state`` is ``thinking`` while a character writes, ``speaking`` while a message that is
        already there is being recorded (``recording`` says which), else ``idle``. ``speaker`` is who writes, or was the last one to be asked, null while the
        chat model finds out whom you are talking to, ``next`` who else is going to answer you after that, and ``replacing`` the message that makes way for the new one. ``context`` of a message is what was
        happening from there on, or null if that was the same as before. ``yours``: you wrote it, for yourself, a character or the narrator. ``using`` is
        the tool that an agent uses at this moment, and ``tools`` of a message those it used for it. ``error`` says why there is no reply. ``story`` is there while the characters play one out, or after it failed: the ``length`` it can have,
        and how many messages are ``left``. What you wanted to happen in it is a message with the ``role`` ``director``."""
        return conversation(chat_id, limit, before)

    @app.post("/api/chats/{chat_id}/messages", tags=["chat"], status_code=201, summary="Say something in a chat")
    async def say(chat_id: str, message: NewMessage):
        """As yourself, for a character, or as the narrator: see ``sender``. If you speak for a character, the others answer it, or nobody if it was said
        to you. Returns your message, after what the narrator tells before it, and with ``wait`` also the reply. Otherwise ask for the messages again until ``state`` is ``idle``."""
        store.chat(chat_id)
        if message.sender == NARRATOR and message.action is not None:
            raise HTTPException(422, "The narrator isn't doing anything. Tell in the text what happens, or set the action of someone in the chat")
        if not message.text and (message.sender != YOU or not message.attachments):
            raise HTTPException(422, "The message is empty" if not message.attachments else "Only your own files can do without words")
        attached = await files.keep(message.attachments)
        message_id = await rooms.say(chat_id, message.text, message.speak, message.utc_offset, message.action, message.character_id, message.reply,
                                     message.context, message.sender, message.everyone, attached)
        if message.wait:
            await rooms.settled(chat_id)
        return conversation(chat_id, after=message_id - 1)

    @app.post("/api/chats/{chat_id}/reply", tags=["chat"], summary="Answer the last message again")
    async def reply(chat_id: str, how: Answer):
        """Replaces the last message, if a character wrote it. After an error or a stop, writes the missing reply to yours."""
        store.chat(chat_id)
        await rooms.answer(chat_id, how.speak, how.utc_offset, how.character_id)
        if how.wait:
            await rooms.settled(chat_id)
        return conversation(chat_id, 100)

    @app.post("/api/chats/{chat_id}/turn", tags=["chat"], summary="Let a character speak next")
    async def turn(chat_id: str, how: Turn):
        """Without a message from you: a character answers another one, reacts to an action, or goes on. While a message is being recorded, this
        comes after it."""
        store.chat(chat_id)
        await rooms.go_on(chat_id, how.speak, how.utc_offset, how.character_id)
        if how.wait:
            await rooms.settled(chat_id)
        return conversation(chat_id, 100)

    @app.post("/api/chats/{chat_id}/generate", tags=["chat"], summary="Let the characters play out a story")
    async def generate(chat_id: str, story: Story):
        """By themselves, one message after the other, like a scene in a video game. Before each, the chat model decides what happens, which the narrator tells, who speaks next,
        and what that one's message is for, which only this character gets to know. It goes on until what you asked for has happened, until ``length`` is reached, or until you
        stop it. What you say in between becomes part of it."""
        store.chat(chat_id)
        await rooms.generate(chat_id, story.text, story.length, story.speak, story.utc_offset)
        if story.wait:
            await rooms.settled(chat_id)
        return conversation(chat_id, 100)

    @app.post("/api/chats/{chat_id}/stop", tags=["chat"], summary="Stop writing or recording the reply, and the story")
    async def stop(chat_id: str):
        store.chat(chat_id)
        await rooms.stop(chat_id)
        return conversation(chat_id, 100)

    @app.delete("/api/chats/{chat_id}/messages", tags=["chat"], summary="Start the conversation over")
    async def clear(chat_id: str, memories: bool = Query(False, description="Also forget what the character learned in this chat, wherever it is kept")):
        store.chat(chat_id)
        await rooms.leave(chat_id)
        store.clear(chat_id, memories)
        files.tidy()
        return conversation(chat_id, 100)

    @app.patch("/api/chats/{chat_id}/messages/{message_id}", tags=["chat"], summary="Change the words of a message")
    async def edit_message(chat_id: str, message_id: int, words: Words):
        """Whoever said it. From the next reply on, it is what was said. Each part of it keeps how it is spoken, but the recording is deleted: ask for a new one with
        ``/speak``. What a character noted because of the message stays, and so does the summary of a long conversation, if the message is in it already."""
        return shown(rooms.edit(chat_id, message_id, words.text))

    @app.delete("/api/chats/{chat_id}/messages/{message_id}", tags=["chat"], summary="Delete a message")
    async def delete_message(chat_id: str, message_id: int):
        store.message(chat_id, message_id)
        await rooms.stop(chat_id)
        store.delete_message(chat_id, message_id)
        files.tidy()
        return conversation(chat_id, 100)

    # ------------------------------------------------------------------ speech

    @app.post("/api/chats/{chat_id}/messages/{message_id}/speak", tags=["speech"], summary="Record a message that has no recording")
    async def speak_message(chat_id: str, message_id: int):
        return shown(await rooms.record(chat_id, message_id))

    @app.put("/api/chats/{chat_id}/messages/{message_id}/speech", tags=["speech"], summary="Change how a message is spoken")
    async def set_speech(chat_id: str, message_id: int, how: HowToSpeak):
        """Records it again that way. ``parts`` and ``voice`` of a message say how it is spoken now. The old recording stays until there is a new one."""
        count = len(store.message(chat_id, message_id)["parts"]) or 1
        if len(how.parts) != count:
            raise HTTPException(422, f"This message has {count} part{'s' if count > 1 else ''}, not {len(how.parts)}")
        return shown(await rooms.record(chat_id, message_id, how.parts, how.voice))

    @app.get("/api/chats/{chat_id}/messages/{message_id}/audio", tags=["speech"], summary="The recording of a message",
             response_class=FileResponse, responses={200: {"content": {"audio/wav": {}}}})
    async def audio(chat_id: str, message_id: int):
        message = store.message(chat_id, message_id)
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
        return {"text": await studio.transcribe(audio.filename or "speech.wav", await read_upload(audio), voice and voice["engine"])}

    # ------------------------------------------------------------------ attachments

    app.include_router(files.routes())
    return app
