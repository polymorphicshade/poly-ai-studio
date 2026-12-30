"""Doing the work, one thing after the other, also after the page is closed. What was done is kept, whatever ends it."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .agent import Agent, AgentError, Report, text
from .attachments import Attached, content
from .chats import Chat

log = logging.getLogger("uvicorn.error")


class Busy(Exception):
    """This can't be done while the model is at work."""


class Stopped(Exception):
    """The request can't be done. The message is for people."""


class Job:
    """A request, as far as only the service knows what to do."""

    async def begin(self) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
        """The system prompt, the tools, and what the model has to know about how things are now."""
        raise NotImplementedError

    async def use(self, name: str, given: dict[str, Any], report: Report) -> str | list[dict[str, Any]]:
        """Does what a tool is for. A ToolError is told to the model."""
        raise NotImplementedError

    async def end(self, entry: dict[str, Any]) -> None:
        """After the work, whatever ended it: ``entry`` is what the chat will say about it."""


@dataclass
class Run:
    state: str = "idle"            # idle, waiting (for others) or running
    message: str = ""              # what it is doing
    text: str = ""                 # what the model is writing
    step: int = 0                  # the answers of the model so far
    total: int = 0                 # after how many it ends
    steps: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None       # why the last run ended early
    tokens: dict[str, int] = field(default_factory=lambda: {"input": 0, "output": 0})
    task: asyncio.Task | None = field(default=None, repr=False)

    def shown(self) -> dict[str, Any]:
        return {"state": self.state, "message": self.message, "text": self.text, "progress": {"step": self.step, "total": self.total}, "steps": self.steps, "error": self.error}

    def report(self, step: dict[str, Any] | None = None, text: str | None = None, number: int = 0, doing: str = "", usage: Any = None) -> None:
        if step:
            self.steps.append(step)
            self.text = ""
        if text is not None:
            self.text = text
        if number:
            self.step, self.message = number, "Thinking"
        if doing:
            self.message = doing
        if usage:
            cached = (getattr(usage, "cache_read_input_tokens", 0) or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
            self.tokens["input"] += (usage.input_tokens or 0) + cached
            self.tokens["output"] += usage.output_tokens or 0


async def finished(work: Awaitable[Any]) -> Any:
    """Awaits what mustn't be stopped halfway. If somebody tried to, that counts afterwards."""
    task, stopped = asyncio.ensure_future(work), False
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            stopped = True
    result = task.result()
    if stopped:
        raise asyncio.CancelledError
    return result


class Runs:
    def __init__(self, agent: Agent):
        self.agent = agent
        self._runs: dict[str, Run] = {}
        self._turn = asyncio.Lock()

    def status(self, key: str) -> dict[str, Any]:
        return (self._runs.get(key) or Run()).shown()

    def is_idle(self, key: str) -> bool:
        run = self._runs.get(key)
        return not (run and run.task)

    def must_be_idle(self, key: str) -> None:
        if not self.is_idle(key):
            raise Busy("The model is at work here. Stop it first, or wait until it is done")

    async def close(self) -> None:
        await asyncio.gather(*(self.stop(key) for key in list(self._runs)))

    async def stop(self, key: str) -> None:
        """What was done so far is kept."""
        run = self._runs.get(key)
        if run and (task := run.task):
            task.cancel()
            await asyncio.wait({task})
            run.state, run.task = "idle", None  # one that hadn't begun yet didn't do it itself

    def forget(self, key: str) -> None:
        self._runs.pop(key, None)

    def ask(self, key: str, chat: Chat, prompt: str, files: Sequence[Attached], job: Job) -> Run:
        """Lets the model work on what ``key`` stands for."""
        self.must_be_idle(key)
        settings, asked = chat.settings, chat.asked(prompt, files)
        chat.save()
        run = self._runs[key] = Run(state="waiting", message="Waiting for other work", total=settings.steps)

        async def work() -> None:
            entry: dict[str, Any] = {"steps": run.steps, "error": None, "model": settings.who, "tokens": run.tokens}
            said = ""
            try:
                system, tools, known = await job.begin()
                message = [*chat.earlier(asked), *known, *content(files), text(f"<request>\n{prompt}\n</request>")]
                said = await self.agent.work(settings, system, tools, message, job.use, run.report)
            except (AgentError, Stopped) as e:
                run.error = entry["error"] = str(e)
            except asyncio.CancelledError:
                entry["error"] = "Stopped"
            except Exception as e:
                log.exception("The model's work failed")
                run.error = entry["error"] = f"Something went wrong: {e}"
            await finished(end(entry, said))  # from here on, it can't be stopped any more

        async def end(entry: dict[str, Any], said: str) -> None:
            run.text = ""
            entry["text"] = said
            try:
                await job.end(entry)
            except Exception as e:
                log.exception("What the model did couldn't be stored")
                run.error = entry["error"] = f"What was done couldn't be stored: {e}"
            chat.add("assistant", entry.pop("text"), **entry)
            chat.entries[-1]["time"] = time.time()
            chat.save()

        async def turn() -> None:
            try:
                async with self._turn:
                    run.state = "running"
                    await work()
            except asyncio.CancelledError:
                if run.state == "waiting":
                    chat.add("assistant", "", steps=[], error="Stopped", model=settings.who, tokens=run.tokens)
                    chat.save()
            finally:
                run.state, run.task, run.message, run.text = "idle", None, "", ""

        run.task = asyncio.create_task(turn())
        return run
