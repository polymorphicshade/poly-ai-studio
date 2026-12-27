"""Writing replies: runs in the background and passes the text on to whoever is watching.

A reply belongs to the service, not to the request that asked for it: closing the app doesn't lose it, and the app picks it up again when it is
reopened. When the text is there, the reply is done and you can go on talking. After that, the assistant notes what is worth remembering, and
the voice message is recorded. If you say something before that is over, the rest of it is dropped.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import aclosing, suppress
from typing import Any, AsyncIterator, Literal, NamedTuple, Optional

from poly_character.models import Manner, Part, ToolUse, Voice
from poly_character.studio import StudioError, add_calls
from poly_character.temperament import tint

from .mind import (Notes, conversation, notes_request, read_aloud, read_notes, reply_request, room_for_reply, size, summary_requests, to_summarize,
                   visible, with_tools)
from .store import NotFound, Store
from .studio import Studio

log = logging.getLogger("uvicorn.error")
PING_SECONDS = 15
State = Literal["idle", "writing", "remembering", "speaking"]


class Nothing(Exception):
    """What was asked for can't be done now."""


class Options(NamedTuple):
    """How a reply is written. ``context``: what the app says about this moment, which only counts for this reply."""

    effort: str = "high"
    tools: bool = True
    speak: bool = True
    context: str = ""
    utc_offset: int = 0


def shown(message: dict[str, Any]) -> dict[str, Any]:
    """As the API has it: where the recording is kept is nobody's business."""
    return message | {"audio": bool(message["audio"])}


class Reply:
    def __init__(self, store: Store, studio: Studio, chat_id: str, options: Options):
        self.store, self.studio, self.options, self.chat_id = store, studio, options, chat_id
        self.assistant = store.get(store.chat(chat_id)["assistant_id"])
        self.history = store.messages(chat_id)
        self.message = store.add_message(chat_id, "assistant", status="running")
        self.state: State = "writing"
        self.finished = asyncio.Event()  # with everything that comes after the text, too
        self._request: dict[str, Any] = {}
        self._watchers: set[asyncio.Queue] = set()
        self._status = ""
        self._seconds = 0.0  # spent writing, over all rounds
        self.task = asyncio.create_task(self._work())
        self.task.add_done_callback(self._end)  # also runs if the task is cancelled before its first step

    @property
    def _speech(self) -> Optional[str]:
        """The speech service that will say the reply, for which the chat model leaves room on the GPU."""
        voice = self.assistant["voice"]
        return voice["engine"] if voice and self.options.speak else None

    async def _work(self) -> None:
        try:
            await self._write()
        except (StudioError, NotFound) as e:
            return self._settle("error", str(e))
        except Exception:
            log.exception("A reply failed")
            return self._settle("error", "Something went wrong. The log of this service has the details")
        self._settle("done")
        try:
            await self._afterwards()
        except NotFound:
            pass  # deleted in the meantime
        except Exception:
            log.exception("Something failed after a reply")

    def _settle(self, status: str, error: Optional[str] = None) -> None:
        """The text is as it is going to be."""
        for call in [c for step in self.message["steps"] for c in step["calls"] if c["result"] is None]:
            call |= {"result": "Error: stopped before it was done", "error": True}
        self.message |= {"status": status, "error": error}
        self.store.finish_message(self.message)
        self.state = "idle"
        self._send({"type": "done", "message": shown(self.message)})

    def _end(self, _: asyncio.Task) -> None:
        if self.state == "writing":
            self._settle("stopped")
        self.state = "idle"
        self.finished.set()
        self._send(None)

    # ------------------------------------------------------------------ the text

    async def _write(self) -> None:
        self._request, room = await self._ask_for()
        rounds: list[tuple[str, str, list[ToolUse]]] = []
        while calls := await self._round(with_tools(self._request, rounds, room) if rounds else self._request):
            rounds.append((self.message["reasoning"], self.message["content"], await self._use_tools(calls)))

    async def _ask_for(self) -> tuple[dict[str, Any], int]:
        """The request for the reply, after what no longer fits was summarized, and how many tokens it may have."""
        options, room = self.options, room_for_reply(await self.studio.context())
        tools = await self.studio.tools() if options.tools else []
        attached = {a["id"]: a for m in visible(self.history)[1] for a in m["attachments"]}
        files = dict(zip(attached, await asyncio.gather(*map(self.studio.parts, attached.values()))))
        memories = self.store.memories(self.assistant["id"])

        def request() -> dict[str, Any]:
            return reply_request(self.assistant, memories, self.history, files, options.effort, tools, options.context, options.utc_offset)

        recent = visible(self.history)[1]
        around = size(request()) - sum(size({"messages": [t]}) for t in conversation(recent, files))
        if count := to_summarize(recent, files, room - around):
            await self._summarize(self.history[:-len(recent) + count], self.history[-len(recent) + count], room)
        return request(), room

    async def _summarize(self, old: list[dict[str, Any]], first: dict[str, Any], room: int) -> None:
        """Replaces the ``old`` messages with a summary, for the model only: the chat keeps them. ``first``: the message after them."""
        self._set_status("Summarizing the start of the chat…")
        requests = summary_requests(self.assistant, old, room)
        summary, request = "", next(requests, None)
        while request:
            summary = (await self.studio.chat(request, self._speech)).rpartition("</think>")[2].strip() or summary
            try:
                request = requests.send(summary)
            except StopIteration:
                break
        first["summary"] = summary or "(no summary)"
        self.store.set_summary(first["id"], first["summary"])
        self._set_status("")

    async def _round(self, request: dict[str, Any]) -> list[ToolUse]:
        """One answer from the model: text, or the tools it wants to use."""
        self.message |= {"reasoning": "", "content": ""}
        calls: dict[int, dict[str, str]] = {}
        stats = self.message["stats"]
        async with aclosing(self.studio.stream(request, self._speech)) as chunks:
            async for chunk in chunks:
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    self._add("reasoning", delta.get("reasoning_content") or delta.get("reasoning"))
                    self._add("content", delta.get("content"))
                    if delta.get("tool_calls"):
                        self._set_status("Preparing to use a tool…")
                        add_calls(calls, delta)
                    if choice.get("finish_reason") == "length":
                        stats["cut_off"] = True
                if timings := chunk.get("timings"):
                    count = timings.get("predicted_n") or 0
                    self._seconds += count / (timings.get("predicted_per_second") or 1e9)
                    stats["tokens"] = stats.get("tokens", 0) + count
                    stats["tokens_per_second"] = round(stats["tokens"] / self._seconds, 1) if self._seconds else 0
                    stats["context_used"] = sum(timings.get(k) or 0 for k in ("prompt_n", "cache_n", "predicted_n"))
        self._set_status("")
        return [ToolUse(**calls[i]) for i in sorted(calls)] if request.get("tools") and request.get("tool_choice") != "none" else []

    async def _use_tools(self, calls: list[ToolUse]) -> list[ToolUse]:
        """Runs the tools. What was written up to here becomes a step of the reply, and its text starts over."""
        before = sum(len(s["calls"]) for s in self.message["steps"])
        shown_calls = [{"id": f"call_{before + i}", "name": c.name, "arguments": c.arguments, "result": None, "error": False} for i, c in enumerate(calls)]
        step = {"reasoning": self.message["reasoning"], "content": self.message["content"], "calls": shown_calls}
        self.message["steps"] = [*self.message["steps"], step]  # a new list: viewers may hold the old one
        self._send({"type": "step", "step": step | {"calls": [dict(c) for c in shown_calls]}})

        async def use(call: ToolUse, as_shown: dict[str, Any]) -> ToolUse:
            used = await self.studio.use(call)
            as_shown |= {"result": used.result, "error": used.error}
            self._send({"type": "tool", "call": dict(as_shown)})
            return used

        return list(await asyncio.gather(*map(use, calls, shown_calls)))

    # ------------------------------------------------------------------ after the text

    async def _afterwards(self) -> None:
        """Notes what is worth remembering, and says the reply out loud. Nobody has to wait for either."""
        text = self.message["content"]
        audible = bool(self.assistant["voice"] and read_aloud(text))  # maybe later, if not now
        if text.strip() and (audible and self.options.speak or self.assistant["remembers"]):
            self._set_state("remembering")
            notes = await self._note(text, audible)
            self._remember(notes)
            if audible:
                self.store.set_mood(self.message["id"], tint(notes.mood, self.assistant["temperament"]))
            self._update()
        if audible and self.options.speak:
            self._set_state("speaking")
            try:
                await say(self.store, self.studio, self.assistant, self.store.message(self.chat_id, self.message["id"]))
            except StudioError as e:
                self.store.set_speech_error(self.message["id"], str(e))
            self._update()

    async def _note(self, text: str, mood: bool) -> Notes:
        here = {m["id"] for m in visible(self.history)[1]}
        known = [m for m in self.store.memories(self.assistant["id"]) if m["message_id"] in here]
        request = notes_request(self._request, self.assistant, text, known, mood, self.assistant["remembers"])
        try:
            return read_notes(await self.studio.chat(request, self._speech))
        except StudioError as e:
            log.warning("The assistant couldn't note anything: %s", e)
            return Notes()

    def _remember(self, notes: Notes) -> None:
        if not self.assistant["remembers"]:
            return
        memories = self.store.memories(self.assistant["id"])
        known, learned = {m["text"].casefold() for m in memories}, {m["id"] for m in memories if m["learned"]}  # what you wrote yourself stays
        new = [item for item in notes.remember if item.text.casefold() not in known]
        for memory_id in {*notes.forget, *(item.replaces for item in new)} & learned:
            with suppress(NotFound):
                self.store.delete_memory(self.assistant["id"], memory_id)
        for item in new:
            self.store.add_memory(self.assistant["id"], item.text, self.message["id"])

    def _update(self) -> None:
        self.message = self.store.message(self.chat_id, self.message["id"])
        self._send({"type": "update", "message": shown(self.message)})

    # ------------------------------------------------------------------ watching

    def _send(self, event: Optional[dict[str, Any]]) -> None:
        """None: that was all."""
        for queue in self._watchers:
            queue.put_nowait(event)

    def _add(self, field: str, text: Optional[str]) -> None:
        if text:
            self.message[field] += text
            self._send({"type": field, "text": text})

    def _set_status(self, text: str) -> None:
        if text != self._status:
            self._status = text
            self._send({"type": "status", "text": text})

    def _set_state(self, state: State) -> None:
        self.state = state
        self._send({"type": "state", "state": state})

    def events(self) -> AsyncIterator[Optional[dict[str, Any]]]:
        """What has been written so far, then the rest as it comes. None: nothing new, but still working."""
        queue: asyncio.Queue = asyncio.Queue()
        self._watchers.add(queue)
        # Copied now: whatever is added before this has been sent is in the queue.
        begin = [{"type": "start", "message": shown(self.message), "status": self._status}]
        if self.state != "writing":
            begin += [{"type": "done", "message": shown(self.message)}, *([{"type": "state", "state": self.state}] if self.state != "idle" else [])]
        return self._told(begin, queue, self.finished.is_set())

    async def _told(self, begin: list[dict[str, Any]], queue: asyncio.Queue, over: bool) -> AsyncIterator[Optional[dict[str, Any]]]:
        try:
            for event in begin:
                yield event
            while not over:
                try:
                    event = await asyncio.wait_for(queue.get(), PING_SECONDS)
                except asyncio.TimeoutError:
                    yield None
                    continue
                if event is None:
                    return
                yield event
        finally:
            self._watchers.discard(queue)


async def say(store: Store, studio: Studio, assistant: dict[str, Any], message: dict[str, Any], how: Optional[Manner] = None, voice: Optional[Voice] = None) -> None:
    """Records a message. ``how``: other than it was meant until now."""
    voice = voice or (Voice(**assistant["voice"]) if assistant["voice"] else None)
    if not voice:
        raise Nothing("This assistant has no voice")
    words = read_aloud(message["content"])
    if not words:
        raise Nothing("There is nothing in this message that can be said out loud")
    mood = how or (Manner(**message["mood"]) if message["mood"] else tint(Manner(), assistant["temperament"]))
    store.set_recording(assistant, message, await studio.speak(voice, [Part(text=words, **mood.model_dump())]), voice, mood, words)


class Replies:
    """The replies being written, at most one per chat."""

    def __init__(self, store: Store, studio: Studio):
        self.store, self.studio = store, studio
        self.running: dict[str, Reply] = {}

    def state(self, chat_id: str) -> State:
        reply = self.running.get(chat_id)
        return reply.state if reply else "idle"

    def start(self, chat_id: str, options: Options) -> Reply:
        """Call ``drop`` first."""
        reply = self.running[chat_id] = Reply(self.store, self.studio, chat_id, options)
        reply.task.add_done_callback(lambda _: self.running.pop(chat_id))
        return reply

    async def drop(self, chat_id: str) -> None:
        """What is still going on after the text of the last reply."""
        if self.state(chat_id) != "writing":
            await self.stop(chat_id)

    async def stop(self, chat_id: str) -> Optional[dict[str, Any]]:
        """Cuts a reply short, and returns it if it was still being written. What has been written is kept."""
        reply = self.running.get(chat_id)
        if reply is None:
            return None
        writing = reply.state == "writing"
        reply.task.cancel()
        await reply.finished.wait()
        return reply.message if writing else None

    async def close(self) -> None:
        for chat_id in list(self.running):
            await self.stop(chat_id)
