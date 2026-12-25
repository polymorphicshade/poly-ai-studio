"""The chat rooms: one per character, each with at most one reply in the making, which goes on when you close the page."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from .mind import Unreadable, read_answer, reply_request, room_for_chat, summary_request, to_summarize
from .models import Part, Voice
from .speech import speakable
from .store import NotFound, Store
from .studio import Studio, StudioError

log = logging.getLogger("uvicorn.error")


class Nothing(Exception):
    """There is no message to answer or say."""


@dataclass
class Room:
    state: str = "idle"             # idle, thinking (the text) or speaking (the recording)
    error: Optional[str] = None     # why there was no reply
    task: Optional[asyncio.Task] = None
    speak: bool = True
    utc_offset: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Rooms:
    def __init__(self, store: Store, studio: Studio):
        self.store, self.studio = store, studio
        self._rooms: dict[str, Room] = {}

    def _room(self, character_id: str) -> Room:
        return self._rooms.setdefault(character_id, Room())

    def status(self, character_id: str) -> dict[str, Any]:
        room = self._rooms.get(character_id) or Room()
        return {"state": room.state, "error": room.error}

    async def close(self) -> None:
        await asyncio.gather(*(self.stop(i) for i in list(self._rooms)))

    # ------------------------------------------------------------------ what people do

    async def say(self, character_id: str, text: str, speak: bool, utc_offset: int) -> int:
        """Adds your message. A reply that is still being thought about starts over, to answer both."""
        room = self._room(character_id)
        async with room.lock:
            message_id = self.store.add_message(character_id, "user", text)
            if room.state == "thinking":
                await self._cancel(room)
            self._start(character_id, room, speak, utc_offset)
        return message_id

    async def answer(self, character_id: str, speak: bool, utc_offset: int) -> None:
        """Answers your last message. The reply there is, if there is one, stays until the new one can take its place."""
        room = self._room(character_id)
        async with room.lock:
            await self._cancel(room)
            messages = self.store.messages(character_id)
            mine = max((m["id"] for m in messages if m["role"] == "user"), default=None)
            if mine is None:
                raise Nothing("There is no message to answer yet")
            self._start(character_id, room, speak, utc_offset, [m["id"] for m in messages if m["id"] > mine])

    async def stop(self, character_id: str) -> None:
        room = self._rooms.get(character_id)
        if room:
            async with room.lock:
                await self._cancel(room)
                room.error = None

    async def leave(self, character_id: str) -> None:
        """The conversation is gone."""
        await self.stop(character_id)
        self._rooms.pop(character_id, None)

    async def settled(self, character_id: str) -> None:
        while room := self._rooms.get(character_id):
            async with room.lock:  # not while a reply is being started over
                task = room.task
            if task is None:
                return
            await asyncio.wait({task})

    async def record(self, character_id: str, message_id: int) -> dict[str, Any]:
        """Says a message out loud that has no recording yet."""
        character, message = self.store.get(character_id), self.store.message(character_id, message_id)
        if message["audio"]:
            return message
        if message["role"] != "character" or not character["voice"]:
            raise Nothing("Only messages of a character with a voice can be spoken")
        parts = _parts(message)
        if not parts:
            raise Nothing("There is nothing in this message that can be said out loud")
        wav = await self.studio.speak(Voice(**character["voice"]), parts)
        self.store.message(character_id, message_id)  # it may have been deleted in the meantime
        self.store.set_speech(message_id, self.store.save_audio(character, message, wav))
        return self.store.message(character_id, message_id)

    # ------------------------------------------------------------------ what the character does

    async def _cancel(self, room: Room) -> None:
        if task := room.task:
            task.cancel()
            await asyncio.wait({task})
            room.state, room.task = "idle", None  # one that hadn't begun yet didn't do it itself

    def _start(self, character_id: str, room: Room, speak: bool, utc_offset: int, replaces: Sequence[int] = ()) -> None:
        room.speak, room.utc_offset, room.error = speak, utc_offset, None
        if room.task is None:
            room.state = "thinking"
            room.task = asyncio.create_task(self._work(character_id, room, replaces))

    async def _work(self, character_id: str, room: Room, replaces: Sequence[int]) -> None:
        try:
            # Messages that arrive while the character speaks are answered after that.
            while replaces or ((last := self.store.last(character_id)) and last["role"] == "user"):
                room.state = "thinking"
                message_id = await self._reply(character_id, room, replaces)
                replaces = ()
                character = self.store.get(character_id)
                if room.speak and character["voice"] and _parts(self.store.message(character_id, message_id)):
                    room.state = "speaking"
                    try:
                        await self.record(character_id, message_id)
                    except StudioError as e:
                        self.store.set_speech(message_id, None, str(e))
        except (StudioError, Unreadable) as e:
            room.error = str(e)
        except NotFound:
            pass  # deleted while the character was at it
        except Exception:
            log.exception("A reply failed")
            room.error = "Something went wrong. The log of this service has the details"
        finally:
            room.state, room.task = "idle", None

    async def _reply(self, character_id: str, room: Room, replaces: Sequence[int]) -> int:
        """``replaces``: the messages that make way for this one. The character doesn't know about them."""
        character = self.store.get(character_id)
        speech = character["voice"]["engine"] if room.speak and character["voice"] else None
        summary, upto = self.store.summary(character_id)
        messages = [m for m in self.store.messages(character_id, after=upto) if m["id"] not in replaces]
        memories = self.store.memories(character_id, without=replaces)
        full = room_for_chat(await self.studio.context(), character, memories, summary)
        while old := to_summarize(messages, full):
            summary = read_text(await self.studio.chat(summary_request(character, summary, old), speech)) or summary
            self.store.set_summary(character_id, summary, old[-1]["id"])
            messages = messages[len(old):]
        answer = read_answer(await self.studio.chat(reply_request(character, memories, summary, messages, room.utc_offset), speech))
        message_id = self.store.add_message(character_id, "character", answer.text, answer.parts, answer.thought)
        for replaced in replaces:
            with suppress(NotFound):  # you may have deleted it in the meantime
                self.store.delete_message(character_id, replaced, forget=True)
        known = {m["text"].casefold() for m in memories}
        learned = {m["id"] for m in memories if m["learned"]}  # what you wrote yourself stays
        for item in answer.remember:
            if item.text.casefold() in known:
                continue
            if item.replaces in learned:
                self.store.delete_memory(character_id, item.replaces)
                learned.discard(item.replaces)
            self.store.add_memory(character_id, item.text, message_id)
        return message_id


def _parts(message: dict[str, Any]) -> list[Part]:
    """What there is to say out loud. A greeting has no parts."""
    return speakable([Part(**p) for p in message["parts"]] or [Part(text=message["text"])])


def read_text(text: str) -> str:
    return text.rpartition("</think>")[2].strip()
