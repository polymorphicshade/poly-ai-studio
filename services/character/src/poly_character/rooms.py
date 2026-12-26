"""The chat rooms: any number per character, each with at most one reply in the making, which goes on when you close the page."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from .mind import (KEPT_RESULT, MAX_ROUNDS, Answer, Unreadable, finished, read_answer, reply_request, room_for_chat, summary_request, to_summarize,
                   tool_request)
from .models import Manner, Part, ToolUse, Voice
from .speech import speakable
from .store import NotFound, Store
from .studio import Studio, StudioError
from .temperament import tint

log = logging.getLogger("uvicorn.error")


class Nothing(Exception):
    """There is no message to answer or say, or not now."""


@dataclass
class Room:
    state: str = "idle"             # idle, thinking (the text) or speaking (the recording)
    recording: Optional[int] = None  # the message, while speaking
    using: Optional[ToolUse] = None  # the tool, while thinking
    error: Optional[str] = None     # why there was no reply
    task: Optional[asyncio.Task] = None
    speak: bool = True
    utc_offset: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Rooms:
    def __init__(self, store: Store, studio: Studio):
        self.store, self.studio = store, studio
        self._rooms: dict[str, Room] = {}
        self._recording: set[int] = set()  # messages

    def _room(self, chat_id: str) -> Room:
        return self._rooms.setdefault(chat_id, Room())

    def status(self, chat_id: str) -> dict[str, Any]:
        room = self._rooms.get(chat_id) or Room()
        return {"state": room.state, "recording": room.recording, "using": room.using and room.using.model_dump(include={"name", "arguments"}), "error": room.error}

    async def close(self) -> None:
        await asyncio.gather(*(self.stop(i) for i in list(self._rooms)))

    # ------------------------------------------------------------------ what people do

    async def say(self, chat_id: str, text: str, speak: bool, utc_offset: int) -> int:
        """Adds your message. A reply that is still being thought about starts over, to answer both."""
        room = self._room(chat_id)
        async with room.lock:
            message_id = self.store.add_message(chat_id, "user", text)
            if room.state == "thinking":
                await self._cancel(room)
            self._start(chat_id, room, speak, utc_offset)
        return message_id

    async def answer(self, chat_id: str, speak: bool, utc_offset: int) -> None:
        """Answers your last message. The reply there is, if there is one, stays until the new one can take its place."""
        room = self._room(chat_id)
        async with room.lock:
            await self._cancel(room)
            messages = self.store.messages(chat_id)
            mine = max((m["id"] for m in messages if m["role"] == "user"), default=None)
            if mine is None:
                raise Nothing("There is no message to answer yet")
            self._start(chat_id, room, speak, utc_offset, [m["id"] for m in messages if m["id"] > mine])

    async def stop(self, chat_id: str) -> None:
        room = self._rooms.get(chat_id)
        if room:
            async with room.lock:
                await self._cancel(room)
                room.error = None

    async def leave(self, chat_id: str) -> None:
        """The conversation is gone."""
        await self.stop(chat_id)
        self._rooms.pop(chat_id, None)

    async def settled(self, chat_id: str) -> None:
        while room := self._rooms.get(chat_id):
            async with room.lock:  # not while a reply is being started over
                task = room.task
            if task is None:
                return
            await asyncio.wait({task})

    async def record(self, chat_id: str, message_id: int, manners: Optional[Sequence[Manner]] = None, voice: Optional[Voice] = None) -> dict[str, Any]:
        """Says a message out loud that has no recording yet. With ``manners``, one for each of its parts, it is said that way from now on,
        in place of the recording it has. ``voice``: another one than before, only for this message."""
        character, message = self.store.get(self.store.chat(chat_id)["character_id"]), self.store.message(chat_id, message_id)
        if message["audio"] and manners is None:
            return message
        mine = message["role"] == "user"
        used = voice or message["voice"] or (self.store.me().voice if mine else character["voice"])
        if not used:
            raise Nothing("Choose a voice for yourself first" if mine else "This character has no voice")
        if message_id in self._recording:
            raise Nothing("This message is being recorded already")
        parts = _parts(message)
        if manners is not None:
            parts = [Part(text=part.text, **manner.model_dump()) for part, manner in zip(parts, manners, strict=True)]
        said = speakable(parts)
        if not said:
            raise Nothing("There is nothing in this message that can be said out loud")
        used = used if isinstance(used, Voice) else Voice(**used)
        self._recording.add(message_id)
        try:
            wav = await self.studio.speak(used, said)
        finally:
            self._recording.discard(message_id)
        message = self.store.message(chat_id, message_id)  # it may have been deleted in the meantime
        self.store.set_speech(character, message, wav, used, parts)
        return self.store.message(chat_id, message_id)

    # ------------------------------------------------------------------ what the character does

    async def _cancel(self, room: Room) -> None:
        if task := room.task:
            task.cancel()
            await asyncio.wait({task})
            room.state, room.recording, room.using, room.task = "idle", None, None, None  # one that hadn't begun yet didn't do it itself

    def _start(self, chat_id: str, room: Room, speak: bool, utc_offset: int, replaces: Sequence[int] = ()) -> None:
        room.speak, room.utc_offset, room.error = speak, utc_offset, None
        if room.task is None:
            room.state = "thinking"
            room.task = asyncio.create_task(self._work(chat_id, room, replaces))

    async def _work(self, chat_id: str, room: Room, replaces: Sequence[int]) -> None:
        try:
            # Messages that arrive while the character speaks are answered after that.
            while replaces or ((last := self.store.last(chat_id)) and last["role"] == "user"):
                while room.speak and not replaces and (mine := self._unspoken(chat_id)):
                    await self._say_out_loud(chat_id, room, mine)
                room.state = "thinking"
                message_id = await self._reply(chat_id, room, replaces)
                replaces = ()
                character = self.store.get(self.store.chat(chat_id)["character_id"])
                if room.speak and character["voice"] and speakable(_parts(self.store.message(chat_id, message_id))):
                    await self._say_out_loud(chat_id, room, message_id)
        except (StudioError, Unreadable) as e:
            room.error = str(e)
        except NotFound:
            pass  # deleted while the character was at it
        except Exception:
            log.exception("A reply failed")
            room.error = "Something went wrong. The log of this service has the details"
        finally:
            room.state, room.recording, room.using, room.task = "idle", None, None, None

    async def _say_out_loud(self, chat_id: str, room: Room, message_id: int) -> None:
        room.state, room.recording = "speaking", message_id
        try:
            await self.record(chat_id, message_id)
        except StudioError as e:
            self.store.set_speech_error(message_id, str(e))
        finally:
            room.recording = None

    def _unspoken(self, chat_id: str) -> Optional[int]:
        """The first of your messages since the last reply that is still to be recorded, if you want that."""
        me = self.store.me()
        if not me.voice or not me.speak:
            return None
        found = None
        for message in reversed(self.store.messages(chat_id, 50)):
            if message["role"] != "user":
                break
            if not message["audio"] and not message["speech_error"] and message["id"] not in self._recording and speakable(_parts(message)):
                found = message["id"]
        return found

    async def _reply(self, chat_id: str, room: Room, replaces: Sequence[int]) -> int:
        """``replaces``: the messages that make way for this one. The character doesn't know about them."""
        chat = self.store.chat(chat_id)
        character = self.store.get(chat["character_id"])
        me = self.store.me()
        voices = [character["voice"] and character["voice"]["engine"], me.voice.engine if me.voice and me.speak else None]
        speech = next(filter(None, voices), None) if room.speak else None  # the one that stays loaded next to the chat model
        summary, upto = self.store.summary(chat_id)
        messages = [m for m in self.store.messages(chat_id, after=upto) if m["id"] not in replaces]
        memories = self.store.memories(character["id"], chat_id, without=replaces)
        context = await self.studio.context()
        full = room_for_chat(context, character, chat, memories, summary)
        while old := to_summarize(messages, full, character["agent"]):
            summary = read_text(await self.studio.chat(summary_request(character, summary, old), speech)) or summary
            self.store.set_summary(chat_id, summary, old[-1]["id"])
            messages = messages[len(old):]
        request = reply_request(character, chat, memories, summary, messages, room.utc_offset)
        if character["agent"]:
            answer, used = await self._look_up_and_answer(room, request, context, speech)
        else:
            answer, used = read_answer(await self.studio.chat(request, speech)), []
        message_id = self.store.add_message(chat_id, "character", answer.text, [tint(p, character["temperament"]) for p in answer.parts], answer.thought, used)
        for replaced in replaces:
            with suppress(NotFound):  # you may have deleted it in the meantime
                self.store.delete_message(chat_id, replaced, forget=True)
        known = {m["text"].casefold() for m in memories}
        # What it may correct: not what you wrote yourself, and from a chat that keeps to itself, nothing that counts elsewhere.
        learned = {m["id"]: m["chat_id"] for m in memories if m["learned"] and (m["chat_id"] or chat["learns"] == "character")}
        for item in answer.remember:
            if item.text.casefold() in known:
                continue
            kept_by = chat_id if chat["learns"] == "chat" else None
            if item.replaces in learned:
                kept_by = learned.pop(item.replaces)  # the correction takes the place of the mistake
                with suppress(NotFound):  # you may have deleted it in the meantime
                    self.store.delete_memory(character["id"], item.replaces)
            self.store.learn(character["id"], item.text, kept_by, chat_id, message_id)
        return message_id


    async def _look_up_and_answer(self, room: Room, request: dict[str, Any], context: int, speech: Optional[str]) -> tuple[Answer, list[ToolUse]]:
        """Lets the model use tools until it knows enough. Also returns those it used, with the start of what they found."""
        tools = await self.studio.tools()
        if not tools:
            return read_answer(await self.studio.chat(request, speech)), []
        rounds: list[list[ToolUse]] = []
        answer = None
        while answer is None and len(rounds) < MAX_ROUNDS:
            said = await self.studio.ask(tool_request(request, tools, rounds, context), speech)
            if not said.calls:
                answer = finished(said.text)
                break
            room.using = said.calls[0]
            try:
                rounds.append(list(await asyncio.gather(*map(self.studio.use, said.calls))))
            finally:
                room.using = None
        if answer is None:
            answer = read_answer(await self.studio.chat(tool_request(request, tools, rounds, context, last=True), speech))
        return answer, [call.model_copy(update={"result": call.result[:KEPT_RESULT] + ("…" if len(call.result) > KEPT_RESULT else "")})
                        for calls in rounds for call in calls]


def _parts(message: dict[str, Any]) -> list[Part]:
    """The parts of a message. One of yours has none before you change how it sounds, nor has a greeting from before they were stored."""
    return [Part(**p) for p in message["parts"]] or [Part(text=message["text"])]


def read_text(text: str) -> str:
    return text.rpartition("</think>")[2].strip()
