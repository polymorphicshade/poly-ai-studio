"""Doing the work, one project after the other, also after you close the page. What changes the scene becomes a version, whatever ends it."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from PIL import Image

from .agent import Agent, AgentError, first_message
from .history import HistoryError
from .models import Settings
from .store import Store
from .worker import Blender, Scene, WorkerError

log = logging.getLogger("uvicorn.error")
PREVIEW = {"width": 960, "samples": 32, "seconds": 45, "format": "PNG"}


class Busy(Exception):
    """This can't be changed while the project is being worked on."""


@dataclass
class Run:
    state: str = "idle"            # idle, waiting (for another project) or running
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


def small(png: bytes) -> bytes:
    """The preview as the model gets it."""
    out = io.BytesIO()
    image = Image.open(io.BytesIO(png)).convert("RGB")
    image.thumbnail((768, 768))
    image.save(out, "JPEG", quality=88)
    return out.getvalue()


class Runs:
    def __init__(self, store: Store, blender: Blender, agent: Agent, timeout: float):
        self.store, self.blender, self.agent, self.timeout = store, blender, agent, timeout
        self._runs: dict[str, Run] = {}
        self._turn = asyncio.Lock()

    def status(self, project_id: str) -> dict[str, Any]:
        return (self._runs.get(project_id) or Run()).shown()

    def must_be_idle(self, project_id: str) -> None:
        run = self._runs.get(project_id)
        if run and run.task:
            raise Busy("This project is being worked on. Stop that first, or wait until it is done")

    async def close(self) -> None:
        await asyncio.gather(*(self.stop(i) for i in list(self._runs)))

    async def stop(self, project_id: str) -> None:
        """What was done so far is kept."""
        run = self._runs.get(project_id)
        if run and (task := run.task):
            task.cancel()
            await asyncio.wait({task})
            run.state, run.task = "idle", None  # one that hadn't begun yet didn't do it itself

    async def leave(self, project_id: str) -> None:
        await self.stop(project_id)
        self._runs.pop(project_id, None)

    def _begin(self, project: dict[str, Any], work: Callable[[Run], Awaitable[None]], message: str) -> Run:
        self.must_be_idle(project["id"])
        run = self._runs[project["id"]] = Run(state="waiting", message=message)

        async def turn() -> None:
            try:
                async with self._turn:
                    run.state = "running"
                    await work(run)
            except (WorkerError, HistoryError) as e:
                run.error = str(e)
            except asyncio.CancelledError:
                pass
            except Exception as e:
                log.exception("A run failed")
                run.error = f"Something went wrong: {e}"
            finally:
                run.state, run.task, run.message, run.text = "idle", None, "", ""

        run.task = asyncio.create_task(turn())
        return run

    async def _blend(self, project: dict[str, Any]) -> bytes:
        """The scene as it is now. Empty if there is none yet."""
        history = self.store.history(project)
        versions = await history.versions()
        return (await history.read(versions[0]["id"], "scene.blend") or b"") if versions else b""

    async def _commit(self, project: dict[str, Any], scene: Scene, title: str, text: str, code: list[str]) -> str:
        """Makes a version of the scene."""
        about, picture = {}, b""
        try:
            about = (await scene.ask("info", most=5000))[0]
            picture = (await scene.ask("look", view="camera", timeout=180, **PREVIEW))[1]
        except WorkerError as e:  # the scene matters more than its picture
            log.warning("There is no preview of %s: %s", project["id"], e)
        script = "# What made this version from the one before, in Blender's Python\n" + "\n\n".join(code) + "\n" if code else "# This version wasn't made with code\n"
        files = {"scene.blend": scene.blend, "scene.json": (json.dumps(about, indent=1, ensure_ascii=False) + "\n").encode(), "changes.py": script.encode("utf-8", "replace")}
        return await self.store.history(project).commit(files | {"preview.png": picture}, title, text)

    # ------------------------------------------------------------------ what can be done

    def ask(self, project: dict[str, Any], prompt: str, images: list[bytes]) -> Run:
        """Lets the model work on the scene."""
        settings = Settings(**project["settings"])
        self.must_be_idle(project["id"])
        chat = list(project["chat"])
        project["chat"].append({"id": uuid.uuid4().hex[:8], "role": "user", "text": prompt, "images": [self.store.add_image(project, i) for i in images], "time": time.time()})
        self.store.save(project)

        async def work(run: Run) -> None:
            run.total = settings.steps
            entry = {"id": uuid.uuid4().hex[:8], "role": "assistant", "text": "", "steps": run.steps, "version": None, "error": None, "time": 0.0,
                     "model": settings.model or {"local": "Qwen Chat", "anthropic": "Anthropic"}.get(settings.provider, ""), "tokens": run.tokens}
            scene = Scene(self.blender, await self._blend(project), self.timeout)
            try:
                try:
                    run.message = "Opening the scene"
                    info = (await scene.ask("info"))[0]
                    seen = None
                    if settings.sees and scene.blend:
                        history = self.store.history(project)
                        png = await history.read((await history.versions())[0]["id"], "preview.png")
                        seen = await asyncio.to_thread(small, png) if png else None
                    content = first_message(prompt, images, chat, info, seen, settings.sees)
                    entry["text"] = await self.agent.work(settings, content, scene, run.report, lambda jpeg: self.store.add_image(project, jpeg))
                except (AgentError, WorkerError) as e:
                    run.error = entry["error"] = str(e)
                except asyncio.CancelledError:
                    entry["error"] = "Stopped"
                except Exception as e:
                    log.exception("The model's work failed")
                    run.error = entry["error"] = f"Something went wrong: {e}"
                # From here on, it can't be stopped any more: what there is gets stored.
                last = asyncio.ensure_future(finish(run, entry, scene))
                while not last.done():
                    with contextlib.suppress(asyncio.CancelledError):
                        await asyncio.shield(last)
                last.result()
            finally:
                scene.close()

        async def finish(run: Run, entry: dict[str, Any], scene: Scene) -> None:
            try:
                if scene.changed:
                    run.message, run.text = "Saving this version", ""
                    code = [f"# {s['text']}\n{s['code']}" for s in run.steps if s["kind"] == "python" and s["ok"]]
                    entry["version"] = await self._commit(project, scene, prompt, entry["text"] or entry["error"] or "", code)
            except (HistoryError, OSError) as e:
                run.error = entry["error"] = f"This version couldn't be stored: {e}"
            finally:
                entry["time"] = time.time()
                project["chat"].append(entry)
                self.store.save(project)

        return self._begin(project, work, "Waiting for another project")

    async def _now(self, project: dict[str, Any], work: Callable[[Run], Awaitable[None]], message: str) -> None:
        """Something short, for which the request waits."""
        run = self._begin(project, work, message)
        await asyncio.wait({run.task})
        if run.error:
            error, run.error = run.error, None
            raise WorkerError(error)

    async def add_file(self, project: dict[str, Any], name: str, kind: str, data: bytes) -> None:
        async def work(run: Run) -> None:
            scene = Scene(self.blender, await self._blend(project), self.timeout)
            try:
                await scene.add(kind, data)
                version = await self._commit(project, scene, f"Open {name}" if kind == "blend" else f"Add {name}", "", [])
            finally:
                scene.close()
            self._note(project, f"I put {name} into the scene myself." if kind != "blend" else f"I replaced the scene with {name}.", version)

        await self._now(project, work, f"Reading {name}")

    async def restore(self, project: dict[str, Any], version: dict[str, Any]) -> None:
        """As a new version, so nothing is lost."""
        async def work(_: Run) -> None:
            history = self.store.history(project)
            files = {name: await history.read(version["id"], name) for name in ("scene.blend", "scene.json", "preview.png")}
            new = await history.commit({k: v for k, v in files.items() if v is not None} | {"changes.py": b"# This version wasn't made with code\n"},
                                       f"Back to: {version['title']}", f"The scene of {version['id'][:10]}")
            self._note(project, f"I went back to an earlier version of the scene: {version['title']}", new)

        await self._now(project, work, "Going back")

    def _note(self, project: dict[str, Any], text: str, version: str) -> None:
        """The model has to know of it the next time, too."""
        project["chat"].append({"id": uuid.uuid4().hex[:8], "role": "user", "text": text, "images": [], "time": time.time(), "version": version})
        self.store.save(project)

    async def export(self, blend: bytes, kind: str, name: str) -> bytes:
        scene = Scene(self.blender, blend, self.timeout)
        try:
            return (await scene.ask("export", format=kind, name=name))[1]
        finally:
            scene.close()
