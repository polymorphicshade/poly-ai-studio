"""The chat rooms: any number per character, with one or more characters in each, and at most one reply in the making, which goes on when
you close the page."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Optional, Sequence

from .mind import (KEPT_RESULT, MAX_ROUNDS, SEEN_BY_DIRECTOR, Answer, Unreadable, action_request, addressee_request, finished, narration, on_cue, read_action,
                   read_addressees, read_answer, read_step, reply_request, reworded, room_for_chat, step_request, summary_request, to_summarize, tool_request, weight,
                   who_is_next, with_files)
from .models import DIRECTOR, NARRATOR, YOU, Manner, Part, ToolUse, Voice
from .speech import speakable
from .store import NotFound, Store
from .studio import Studio, StudioError
from .temperament import tint

log = logging.getLogger("uvicorn.error")
MOST_TRIED = 8  # actions that a new one shouldn't be like
BEFORE_THE_END = 6  # messages that a story has at least, or half of those it can have


class Nothing(Exception):
    """There is no message to answer or say, or not now."""


@dataclass
class Story:
    """What the characters play out among themselves."""

    wanted: str  # what you want to happen. Empty: whatever fits
    length: int  # messages of characters at most
    left: int    # of these


@dataclass
class Room:
    state: str = "idle"             # idle, thinking (the text) or speaking (the recording)
    recording: Optional[int] = None  # the message, while speaking
    using: Optional[ToolUse] = None  # the tool, while thinking
    error: Optional[str] = None     # why there was no reply
    speaker: Optional[str] = None   # the character who writes, or was the last one to be asked. None while it is still to be found out whom you mean
    replacing: Optional[int] = None  # the message that makes way for what is being written. After an error, both say what to try again
    due: bool = False               # the speaker is still to write something
    next: list[str] = field(default_factory=list)  # who else you were talking to, and answers after that. Still there after an error, to go on with
    story: Optional[Story] = None   # goes on when nobody is due. Still there after an error, to go on with
    cue: str = ""                   # what the speaker's message is for, in a story
    task: Optional[asyncio.Task] = None
    speak: bool = True
    utc_offset: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    acting: set[str] = field(default_factory=set)  # the characters for whom an action is being thought up
    tried: dict[str, list[str]] = field(default_factory=dict)  # what was thought up for each of them since the message ``tried_after``
    tried_after: Optional[int] = None


class Asked(NamedTuple):
    """What it takes to ask a character for something."""

    request: dict[str, Any]
    character: dict[str, Any]
    context: int                # tokens that the chat model reads at most, next to the attachments
    speech: Optional[str]       # the speech service to share the GPU with
    files: dict[str, list[dict[str, Any]]]  # what the model gets for each attachment. They come into the request when it is sent


class Rooms:
    def __init__(self, store: Store, studio: Studio):
        self.store, self.studio = store, studio
        self._rooms: dict[str, Room] = {}
        self._recording: set[int] = set()  # messages

    def _room(self, chat_id: str) -> Room:
        return self._rooms.setdefault(chat_id, Room())

    def status(self, chat_id: str) -> dict[str, Any]:
        room = self._rooms.get(chat_id) or Room()
        return {"state": room.state, "speaker": room.speaker, "next": room.next, "replacing": room.replacing, "recording": room.recording,
                "using": room.using and room.using.model_dump(include={"name", "arguments"}), "error": room.error,
                "story": room.story and {"length": room.story.length, "left": room.story.left}}

    async def close(self) -> None:
        await asyncio.gather(*(self.stop(i) for i in list(self._rooms)))

    # ------------------------------------------------------------------ what people do

    async def say(self, chat_id: str, text: str, speak: bool, utc_offset: int, action: Optional[str] = None, speaker: Optional[str] = None,
                  reply: bool = True, context: Optional[str] = None, sender: str = YOU, everyone: bool = False,
                  attachments: Sequence[dict[str, Any]] = ()) -> int:
        """Adds your message, or one that you write for the ``sender``: a character, or NARRATOR. What is in brackets becomes a message of the narrator before
        it. Returns the first that was added. A reply that is still being thought about starts over, to answer both. ``action``: what the sender is doing from now
        on, and ``context``: what is happening; None: the same as before. ``speaker``: who answers. None: whoever you mean, one or several. With ``everyone``,
        the others do so after that, in their order. Without ``reply``, nobody does. A story goes on from there, and who answers is part of it, unless you say who."""
        room = self._room(chat_id)
        async with room.lock:
            story = self._story(room)
            characters = self.store.chat(chat_id)["characters"]
            if sender not in (YOU, NARRATOR, *characters):
                raise NotFound("This character isn't in the chat")
            who, told = sender, ""  # whose action it is
            if sender != NARRATOR:
                told, text = narration(text)
                if not text and (sender != YOU or not attachments):  # nothing else is said
                    sender, told, text = NARRATOR, "", told
            if speaker and reply:
                self._speaker(chat_id, room, speaker)
            if not speaker and characters == [sender]:
                reply = False  # there is nobody else
            waiting: list[str] = []
            if everyone and reply:
                speaker, *waiting = dict.fromkeys([*([speaker] if speaker else []), *(i for i in characters if i != sender)])
            if action is not None:
                self.store.set_action(chat_id, who, action)
            if context is not None:
                self.store.set_context(chat_id, context)
            first = self.store.add_message(chat_id, NARRATOR, told) if told else None
            if sender in characters:
                parts = [tint(Part(text=text), self.store.get(sender)["temperament"])]
                message_id = self.store.add_message(chat_id, sender, text, parts, yours=True, attachments=attachments)
            else:
                message_id = self.store.add_message(chat_id, None if sender == YOU else sender, text, attachments=attachments)
            if story:
                if room.state == "thinking":
                    await self._cancel(room, story)
                due = bool(reply and speaker)
                room.next = waiting
                self._start(chat_id, room, speak, utc_offset, speaker, due=due)
                return first or message_id
            if room.state == "thinking":
                if not reply:  # who was about to say something has heard this too, unless you have just said it for them
                    pending = [i for i in (room.speaker, *room.next) if i != sender]
                    reply = bool(pending)
                    speaker, waiting = pending[0] if pending else None, pending[1:]
                await self._cancel(room)
            if reply:
                room.next = waiting
                self._start(chat_id, room, speak, utc_offset, speaker)
            else:
                if not room.due:
                    room.speaker = None  # whoever was asked before isn't asked now
                if room.task is None:
                    room.next = []
                if room.task is None and speak and self._unspoken(chat_id):
                    self._start(chat_id, room, speak, utc_offset, due=False)
        return first or message_id

    async def generate(self, chat_id: str, wanted: str, length: int, speak: bool, utc_offset: int) -> None:
        """Lets the characters play out a story among themselves, with up to ``length`` messages. ``wanted``: what is to happen, which they don't get to know.
        Empty: the last story goes on, or whatever fits happens. It takes the place of one that is going on."""
        room = self._room(chat_id)
        async with room.lock:
            self.store.chat(chat_id)
            if wanted:
                self.store.add_message(chat_id, DIRECTOR, wanted)
            else:
                wanted = next((m["text"] for m in reversed(self.store.messages(chat_id)) if m["role"] == DIRECTOR), "")
            story = Story(wanted, length, length)
            if room.state == "thinking":
                await self._cancel(room)
            room.story, room.next = story, []
            self._start(chat_id, room, speak, utc_offset, due=False)

    async def answer(self, chat_id: str, speak: bool, utc_offset: int, speaker: Optional[str] = None) -> None:
        """Answers your last message, or writes a character's last one again, which stays until the new one can take its place. ``speaker`` None:
        the one it is by, or who was asked to answer you, or else whoever you mean."""
        room = self._room(chat_id)
        async with room.lock:
            story = self._story(room)
            last = self.store.last(chat_id)
            if not last or self.store.is_greeting(chat_id, last):
                raise Nothing("There is no message to answer yet")
            if last["role"] == DIRECTOR:
                raise Nothing("The characters don't know what you want to happen. Let the story go on instead")
            if not last["yours"] and last["character_id"] in self.store.chat(chat_id)["characters"]:
                speaker = speaker or last["character_id"]
            if speaker or room.speaker or not last["yours"]:
                speaker = self._speaker(chat_id, room, speaker)
            waiting = [] if room.state == "thinking" else [i for i in room.next if i != speaker]
            await self._cancel(room, story)
            room.next = waiting
            last = self.store.last(chat_id)  # it may have been done just now
            self._start(chat_id, room, speak, utc_offset, speaker, last["id"] if last and last["role"] == "character" and not last["yours"] else None)

    async def go_on(self, chat_id: str, speak: bool, utc_offset: int, speaker: Optional[str] = None) -> None:
        """Lets a character say something, whoever spoke last. While another one is being recorded, it is the next. ``speaker`` None: the one
        after the character who spoke last. Others who are still to answer you do so after that."""
        room = self._room(chat_id)
        async with room.lock:
            story = self._story(room)
            characters, last = self.store.chat(chat_id)["characters"], self.store.last(chat_id)
            if not speaker and last and last["character_id"] in characters:
                speaker = characters[(characters.index(last["character_id"]) + 1) % len(characters)]
            speaker = self._speaker(chat_id, room, speaker)
            if room.state == "thinking":
                await self._cancel(room, story)
            room.next = [i for i in room.next if i != speaker]
            self._start(chat_id, room, speak, utc_offset, speaker)

    @staticmethod
    def _story(room: Room) -> Optional[Story]:
        """The story that is going on. One that failed is over when you do something else."""
        if room.task is None:
            room.story = None
        return room.story

    def _speaker(self, chat_id: str, room: Room, wanted: Optional[str]) -> str:
        """Who is to say something. Without a wish, it is the one who was asked last, or who spoke last, or else the first one in the chat."""
        characters = self.store.chat(chat_id)["characters"]
        if wanted:
            if wanted not in characters:
                raise NotFound("This character isn't in the chat")
            return wanted
        spoke = (m["character_id"] for m in reversed(self.store.messages(chat_id, 50)))
        return next((i for i in (room.speaker, *spoke) if i in characters), characters[0])

    async def act(self, chat_id: str, character_id: str) -> None:
        """Thinks up what a character is doing from now on. Each time something else, as long as nobody says anything."""
        room = self._room(chat_id)
        self._speaker(chat_id, room, character_id)
        if character_id in room.acting:
            raise Nothing("An action is being thought up already")
        room.acting.add(character_id)
        try:
            last = self.store.last(chat_id)
            if room.tried_after != (last and last["id"]):
                room.tried, room.tried_after = {}, last and last["id"]
            request, character, _, speech, files = await self._asked(chat_id, character_id, room.speak, room.utc_offset)
            now = self.store.chat(chat_id)["actions"].get(character_id)
            tried = room.tried.setdefault(character_id, [])
            before = [*(t for t in tried if t != now), *([now] if now else [])][-MOST_TRIED:]
            action = read_action(await self.studio.chat(with_files(action_request(request, character, before), files), speech), character["name"])
            tried.append(action)
            self.store.set_action(chat_id, character_id, action)
        except Unreadable as e:
            raise StudioError(str(e)) from e
        finally:
            room.acting.discard(character_id)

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
        message = self.store.message(chat_id, message_id)
        character = self.store.speaker(chat_id, message)
        if message["audio"] and manners is None:
            return message
        if message["role"] in ("narrator", DIRECTOR):
            raise Nothing("The narrator has no voice" if message["role"] == "narrator" else "Nobody says this message")
        mine = message["role"] == "user"
        used = voice or message["voice"] or (self.store.me().voice if mine else character["voice"])
        if not used:
            raise Nothing("Choose a voice for yourself first" if mine else "This character has no voice")
        if message_id in self._recording:
            raise Nothing("This message is being recorded already")
        parts = _parts(message)
        if manners is not None and parts:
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

    def edit(self, chat_id: str, message_id: int, text: str) -> dict[str, Any]:
        """Changes the words of a message, whoever says it. From the next reply on, everyone in the chat takes it for what was said."""
        message = self.store.message(chat_id, message_id)
        if message_id in self._recording:
            raise Nothing("This message is being recorded. Wait until that is done, or stop it")
        if text != message["text"]:
            self.store.set_text(chat_id, message_id, text, reworded([Part(**p) for p in message["parts"]], text) if message["parts"] else [])
        return self.store.message(chat_id, message_id)

    # ------------------------------------------------------------------ what the character does

    async def _cancel(self, room: Room, story: Optional[Story] = None) -> None:
        """``story``: the one that is to go on after that."""
        if task := room.task:
            task.cancel()
            await asyncio.wait({task})
            room.state, room.recording, room.using, room.task = "idle", None, None, None  # one that hadn't begun yet didn't do it itself
        room.replacing, room.due, room.next, room.story, room.cue = None, False, [], story, ""

    def _start(self, chat_id: str, room: Room, speak: bool, utc_offset: int, speaker: Optional[str] = None, replacing: Optional[int] = None,
               due: bool = True) -> None:
        """``speaker`` None: whoever you mean. Unless something is ``due``, only your own messages are recorded, and a story goes on."""
        room.speak, room.utc_offset, room.error, room.replacing = speak, utc_offset, None, replacing
        if due:
            room.speaker, room.due = speaker, True
        elif room.story and not room.due:
            room.speaker = None  # it is still to be found out who is next
        if room.task is None:
            room.state = "thinking" if due or room.story else "speaking"
            room.task = asyncio.create_task(self._work(chat_id, room))

    async def _work(self, chat_id: str, room: Room) -> None:
        try:
            while True:
                while room.speak and not room.replacing and (mine := self._unspoken(chat_id)):
                    await self._say_out_loud(chat_id, room, mine)
                if not room.due and room.next:
                    room.speaker, room.next, room.due = room.next[0], room.next[1:], True
                if not room.due and room.story:
                    await self._direct(chat_id, room)
                if not room.due:
                    break
                room.state, room.due = "thinking", False
                if room.speaker is None:
                    if not (named := await self._addressees(chat_id, room)):
                        continue  # with the story, if there is one
                    room.speaker, *room.next = named
                message_id = await self._reply(chat_id, room)
                if room.story and not room.replacing:
                    room.story.left = max(0, room.story.left - 1)
                room.replacing = None
                # Whoever is asked while this is being recorded comes after that.
                message = self.store.message(chat_id, message_id)
                if room.speak and self.store.speaker(chat_id, message)["voice"] and speakable(_parts(message)):
                    await self._say_out_loud(chat_id, room, message_id)
        except (StudioError, Unreadable) as e:
            room.error = str(e)
        except NotFound:
            room.story = None  # deleted while the character was at it
        except Exception:
            log.exception("A reply failed")
            room.error = "Something went wrong. The log of this service has the details"
        finally:
            room.state, room.recording, room.using, room.task, room.due = "idle", None, None, None, False

    async def _direct(self, chat_id: str, room: Room) -> None:
        """Finds out how the story goes on: what happens, who speaks next and what about. Nobody is due after that if this was the end."""
        story = room.story
        if not story.left:
            room.story = None
            return
        room.state, room.speaker = "thinking", None
        chat, messages = self.store.chat(chat_id), self.store.messages(chat_id, SEEN_BY_DIRECTOR)
        cast = [self.store.get(i) for i in chat["characters"]]
        able = who_is_next(cast, [m for m in messages if m["role"] != DIRECTOR])
        usual = next((c for m in reversed(messages) for c in cast if c["id"] == m["character_id"]), cast[0])
        can_end = story.length - story.left >= min(BEFORE_THE_END, max(1, story.length // 2))
        request = step_request(cast, able, chat, self.store.summary(chat_id)[0], messages, usual, story.wanted, story.left, can_end)
        step = read_step(await self.studio.chat(request, self._speech(room.speak, usual, *cast)), cast, able, can_end)
        if step.narration:
            self.store.add_message(chat_id, NARRATOR, step.narration, yours=False)
        if step.end:
            room.story = None
        else:
            room.speaker, room.cue, room.due = step.speaker or able[0]["id"], step.cue, True

    async def _say_out_loud(self, chat_id: str, room: Room, message_id: int) -> None:
        room.state, room.recording = "speaking", message_id
        try:
            await self.record(chat_id, message_id)
        except StudioError as e:
            self.store.set_speech_error(message_id, str(e))
        finally:
            room.recording = None

    def _unspoken(self, chat_id: str) -> Optional[int]:
        """The first of the messages you wrote since the last reply that is still to be recorded: those for characters in their voices, and your own
        if you want that."""
        me, found = self.store.me(), None
        for message in reversed(self.store.messages(chat_id, 50)):
            if not message["yours"]:
                break
            if message["role"] in ("narrator", DIRECTOR) or message["audio"] or message["speech_error"] or message["id"] in self._recording:
                continue
            voice = me.voice if message["role"] == "user" and me.speak else self.store.speaker(chat_id, message)["voice"] if message["role"] == "character" else None
            if voice and speakable(_parts(message)):
                found = message["id"]
        return found

    async def _addressees(self, chat_id: str, room: Room) -> list[str]:
        """Who is to answer the last message that you wrote, one after the other. If the chat model can't tell, it is whoever spoke last. Empty:
        nobody, because you wrote it for a character who says it to you."""
        chat, messages = self.store.chat(chat_id), [m for m in self.store.messages(chat_id, 50) if m["role"] != DIRECTOR]
        sender = messages[-1]["character_id"]
        others = [i for i in chat["characters"] if i != sender]
        if not others:
            return []
        usual = next((m["character_id"] for m in reversed(messages) if m["character_id"] in others), others[0])
        if len(others) == 1 and not sender:
            return [usual]
        cast = [self.store.get(i) for i in chat["characters"]]
        spoke = next(c for c in cast if c["id"] == usual)
        request = addressee_request(cast, chat, messages, spoke)
        named = read_addressees(await self.studio.chat(request, self._speech(room.speak, spoke, *cast)), cast)
        return [i for i in named if i in others] or ([] if sender and YOU in named else [usual])

    def _speech(self, speak: bool, *characters: dict[str, Any]) -> Optional[str]:
        """The speech service that stays loaded next to the chat model, if one is about to be needed."""
        me = self.store.me()
        engines = [c["voice"]["engine"] for c in characters if c["voice"]] + ([me.voice.engine] if me.voice and me.speak else [])
        return engines[0] if speak and engines else None

    async def _asked(self, chat_id: str, speaker: str, speak: bool, utc_offset: int, replaces: Sequence[int] = ()) -> Asked:
        """The request for a reply, with everything the ``speaker`` knows, after what no longer fits was summarized. The character doesn't know
        about the messages that this one ``replaces``, nor about what you want to happen in a story."""
        chat, character = self.store.chat(chat_id), self.store.get(speaker)
        character["system_message"] = character["system_message"] or self.store.system_message()
        others = [self.store.get(i) for i in chat["characters"] if i != character["id"]]
        speech = self._speech(speak, character, *others)  # also for one without a voice, or else both models load again when the next one speaks
        summary, upto = self.store.summary(chat_id)
        messages = [m for m in self.store.messages(chat_id, after=upto) if m["id"] not in replaces and m["role"] != DIRECTOR]
        memories = self.store.memories(character["id"], chat_id, without=replaces)
        context = await self.studio.context()
        attached = {a["id"]: a for m in messages for a in m["attachments"]}
        files = dict(zip(attached, await asyncio.gather(*map(self.studio.parts, attached.values()))))
        full = room_for_chat(context, character, chat, memories, summary, others, sum(map(weight, files.values())))
        while old := to_summarize(messages, character, full, files):
            summary = read_text(await self.studio.chat(summary_request(character, summary, old, others), speech)) or summary
            self.store.set_summary(chat_id, summary, old[-1]["id"])
            messages = messages[len(old):]
        taken = sum(weight(files[a["id"]]) for m in messages for a in m["attachments"])
        return Asked(reply_request(character, chat, memories, summary, messages, utc_offset, others), character, context - taken, speech, files)

    async def _reply(self, chat_id: str, room: Room) -> int:
        """Lets the room's speaker write a message."""
        replaces = (room.replacing,) if room.replacing else ()
        asked = await self._asked(chat_id, room.speaker, room.speak, room.utc_offset, replaces)
        character, cue, room.cue = asked.character, room.cue, ""
        if room.story:
            asked = asked._replace(request=on_cue(asked.request, character["name"], cue, len(self.store.chat(chat_id)["characters"]) == 1))
        chat, memories = self.store.chat(chat_id), self.store.memories(character["id"], chat_id, without=replaces)
        if character["agent"]:
            answer, used = await self._look_up_and_answer(room, asked)
        else:
            answer, used = read_answer(await self.studio.chat(with_files(asked.request, asked.files), asked.speech)), []
        message_id = self.store.add_message(chat_id, character["id"], answer.text, [tint(p, character["temperament"]) for p in answer.parts], answer.thought, used)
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

    async def _look_up_and_answer(self, room: Room, asked: Asked) -> tuple[Answer, list[ToolUse]]:
        """Lets the model use tools until it knows enough. Also returns those it used, with the start of what they found."""
        request, _, context, speech, files = asked
        tools = await self.studio.tools()
        if not tools:
            return read_answer(await self.studio.chat(with_files(request, files), speech)), []
        rounds: list[list[ToolUse]] = []
        answer = None
        while answer is None and len(rounds) < MAX_ROUNDS:
            said = await self.studio.ask(with_files(tool_request(request, tools, rounds, context), files), speech)
            if not said.calls:
                answer = finished(said.text)
                break
            room.using = said.calls[0]
            try:
                rounds.append(list(await asyncio.gather(*map(self.studio.use, said.calls))))
            finally:
                room.using = None
        if answer is None:
            answer = read_answer(await self.studio.chat(with_files(tool_request(request, tools, rounds, context, last=True), files), speech))
        return answer, [call.model_copy(update={"result": call.result[:KEPT_RESULT] + ("…" if len(call.result) > KEPT_RESULT else "")})
                        for calls in rounds for call in calls]


def _parts(message: dict[str, Any]) -> list[Part]:
    """The parts of a message. One of yours has none before you change how it sounds, nor has a greeting from before they were stored. Files without words
    have nothing to say."""
    return [Part(**p) for p in message["parts"]] or ([Part(text=message["text"])] if message["text"] else [])


def read_text(text: str) -> str:
    return text.rpartition("</think>")[2].strip()
