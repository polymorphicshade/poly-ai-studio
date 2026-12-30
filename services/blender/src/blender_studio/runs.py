"""Doing the work, one project after the other, also after you close the page. What changes the scene becomes a version, whatever ends it."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from studio_common.attachments import Attached

from .agent import Agent, AgentError, first_message
from .desktop import Desktop, LiveScene, small
from .history import HistoryError
from .models import Settings
from .store import NotFound, Store
from .worker import Blender, Closed, Scene, WorkerError

log = logging.getLogger("uvicorn.error")
EVERY = 2.0  # seconds between looking at the Blender that people see
MOST_NAMES = 40  # objects of a file that the model is told of
PREVIEW = {"width": 960, "samples": 32, "seconds": 45, "format": "PNG"}

File = tuple[str, str, bytes]  # its name, what it is ("obj") and what is in it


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


def differences(old: dict[str, Any], new: dict[str, Any]) -> str:
    """What is different between two scenes, for people and models: "added Tree; removed Rock; changed House"."""
    before, after = ({str(o["name"]): o for o in about.get("objects") or [] if "name" in o} for about in (old, new))
    parts = {"added": [n for n in after if n not in before], "removed": [n for n in before if n not in after], "changed": [n for n in after if n in before and after[n] != before[n]]}
    return "; ".join(f"{word} {', '.join(names[:8])}{f' and {len(names) - 8} more' if len(names) > 8 else ''}" for word, names in parts.items() if names)


class Runs:
    def __init__(self, store: Store, blender: Blender, agent: Agent, timeout: float, desktop: Desktop, idle: float = 0):
        self.store, self.blender, self.agent, self.timeout, self.desktop, self.idle = store, blender, agent, timeout, desktop, idle * 60
        self.saving = False              # changes made by hand
        self._asked: int | None = None   # how often Ctrl+S was pressed in Blender, as far as it was seen to
        self._runs: dict[str, Run] = {}
        self._turn = asyncio.Lock()
        self._watch: asyncio.Task | None = None

    def status(self, project_id: str) -> dict[str, Any]:
        return (self._runs.get(project_id) or Run()).shown()

    def must_be_idle(self, project_id: str) -> None:
        run = self._runs.get(project_id)
        if run and run.task:
            raise Busy("This project is being worked on. Stop that first, or wait until it is done")

    def start(self) -> None:
        self._watch = asyncio.create_task(self._watching())

    async def close(self) -> None:
        if self._watch:
            self._watch.cancel()
            await asyncio.wait({self._watch})
        await asyncio.gather(*(self.stop(i) for i in list(self._runs)))

    async def stop(self, project_id: str) -> None:
        """What was done so far is kept."""
        run = self._runs.get(project_id)
        if run and (task := run.task):
            task.cancel()
            await asyncio.wait({task})
            run.state, run.task = "idle", None  # one that hadn't begun yet didn't do it itself

    async def leave(self, project_id: str) -> None:
        """It is going to be deleted."""
        await self.stop(project_id)
        self._runs.pop(project_id, None)
        with contextlib.suppress(WorkerError):
            if (await self.desktop.state())["project"] == project_id:
                await self.desktop.close()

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

    async def _commit(self, project: dict[str, Any], scene: Scene | LiveScene, title: str, text: str, code: list[str]) -> str:
        """Makes a version of the scene."""
        history = self.store.history(project)
        blend, about, picture = await scene.current(), {}, b""
        try:
            about = (await scene.copied("info", most=5000))[0]
            picture = (await scene.copied("look", view="camera", timeout=180, **PREVIEW))[1]
        except WorkerError as e:  # the scene matters more than its picture
            log.warning("There is no preview of %s: %s", project["id"], e)
        if not title:  # nobody said what it is
            versions, old = await history.versions(), {}
            with contextlib.suppress(ValueError, IndexError):
                old = json.loads(await history.read(versions[0]["id"], "scene.json") or b"{}")
            with contextlib.suppress(AttributeError, TypeError):  # what Blender says can't be relied on
                text = differences(old, about)
            title = f"By hand: {text}" if text else "Changes by hand"
        script = "# What made this version from the one before, in Blender's Python\n" + "\n\n".join(code) + "\n" if code else "# This version wasn't made with code\n"
        files = {"scene.blend": blend, "scene.json": (json.dumps(about, indent=1, ensure_ascii=False) + "\n").encode(), "changes.py": script.encode("utf-8", "replace")}
        version = await history.commit(files | {"preview.png": picture}, title, text)
        await scene.stored(version)
        return version

    # ------------------------------------------------------------------ the Blender that people see

    async def _settle(self, state: dict[str, Any]) -> None:
        """What somebody has changed in Blender by hand becomes a version, also if Blender has ended since."""
        try:
            project = self.store.get(state["project"])
        except NotFound:
            return
        if state["touched"]:
            await finished(self._by_hand(project))

    async def _by_hand(self, project: dict[str, Any]) -> None:
        self.saving, scene = True, LiveScene(self.desktop, self.blender, self.timeout)
        try:
            version = await self._commit(project, scene, "", "", [])
            text = (await self.store.history(project).versions())[0]["text"]
            self._note(project, "I changed the scene in Blender myself" + (f" ({text})" if text else ""), version)
        finally:
            self.saving = False
            scene.close()

    async def _newest(self, project: dict[str, Any]) -> str:
        versions = await self.store.history(project).versions()
        return versions[0]["id"] if versions else ""

    async def _show(self, project: dict[str, Any]) -> None:
        await self.desktop.open(project["id"], await self._newest(project), await self._blend(project))

    async def _live(self, project: dict[str, Any]) -> bool:
        """Whether this project is open in Blender. If so, the newest version is what is there now."""
        try:
            state = await self.desktop.state()
        except WorkerError:
            return False
        if state["project"] != project["id"]:
            return False
        await self._settle(state)
        if state["running"] and not state["touched"] and state["version"] != await self._newest(project):
            await self._show(project)  # somebody has used Git
        return state["running"]

    async def _scene(self, project: dict[str, Any]) -> Scene | LiveScene:
        if await self._live(project):
            return LiveScene(self.desktop, self.blender, self.timeout)
        return Scene(self.blender, await self._blend(project), self.timeout)

    @contextlib.asynccontextmanager
    async def _alone(self) -> AsyncIterator[dict[str, Any]]:
        """For what is done to Blender itself. Gives its state."""
        if name := next((p["name"] for p in self.store.list() if self.status(p["id"])["state"] != "idle"), ""):
            raise Busy(f"{name} is being worked on. Stop that first, or wait until it is done")
        async with self._turn:
            yield await self.desktop.state()

    async def open_desktop(self, project: dict[str, Any]) -> None:
        async with self._alone() as state:
            await self._settle(state)
            if not state["running"] or state["project"] != project["id"] or not state["touched"] and state["version"] != await self._newest(project):
                await self._show(project)
            self.desktop.seen = time.monotonic()

    async def save_desktop(self, project: dict[str, Any]) -> None:
        async with self._alone() as state:
            if state["project"] != project["id"]:
                raise Busy("This project isn't open in Blender")
            await self._settle(state)

    async def close_desktop(self) -> None:
        async with self._alone() as state:
            await self._settle(state)
            await self.desktop.close()

    async def _watching(self) -> None:
        """Makes versions when Ctrl+S is pressed in Blender and after it has ended, and closes it when nobody uses it."""
        pause = EVERY
        while True:
            await asyncio.sleep(pause)
            pause = EVERY
            try:
                state, now = await self.desktop.state(), time.monotonic()
                if self._turn.locked() or self.desktop.viewers or state["rendering"] or state["busy"] or state["starting"]:
                    self.desktop.seen = now
                if self._turn.locked() or state["starting"]:
                    continue
                ended = state["project"] and not state["running"]
                unused = state["running"] and self.idle and now - self.desktop.seen > self.idle
                if ended or unused:
                    await self.close_desktop()
                elif self._asked is not None and state["asked"] > self._asked:
                    async with self._alone() as state:
                        await self._settle(state)
                self._asked = state["asked"]
            except (WorkerError, HistoryError, Busy):
                pause = 5 * EVERY
            except Exception:
                log.exception("Blender's changes couldn't be stored")
                pause = 30 * EVERY

    # ------------------------------------------------------------------ what can be done

    def ask(self, project: dict[str, Any], prompt: str, images: list[bytes], files: list[File], documents: Sequence[Attached] = ()) -> Run:
        """Lets the model work on the scene, with ``files`` in it. ``documents`` are only for the model to read."""
        settings = Settings(**project["settings"])
        self.must_be_idle(project["id"])
        asked = {"id": uuid.uuid4().hex[:8], "role": "user", "text": prompt, "images": [self.store.add_image(project, i) for i in images], "files": [name for name, *_ in files],
                 "documents": [d.name for d in documents], "time": time.time()}
        project["chat"].append(asked)
        self.store.save(project)

        def said() -> list[dict[str, Any]]:  # what was changed by hand may only just have become a version
            return [entry for entry in project["chat"] if entry is not asked]

        async def work(run: Run) -> None:
            run.total = settings.steps
            entry = {"id": uuid.uuid4().hex[:8], "role": "assistant", "text": "", "steps": run.steps, "version": None, "error": None, "time": 0.0,
                     "model": settings.who, "tokens": run.tokens}
            run.message = "Opening the scene"
            try:
                given = await self._put(project, files, run) if files else []
                scene = await self._scene(project)
            except (WorkerError, HistoryError, OSError, asyncio.CancelledError) as e:
                project["chat"].append(entry | {"error": "Stopped" if isinstance(e, asyncio.CancelledError) else str(e), "time": time.time()})
                self.store.save(project)
                raise
            try:
                try:
                    info = (await scene.ask("info"))[0]
                    seen, history = None, self.store.history(project)
                    if settings.sees and (versions := await history.versions()):
                        png = await history.read(versions[0]["id"], "preview.png")
                        seen = await asyncio.to_thread(small, png) if png else None
                    content = first_message(prompt, images, said(), info, seen, settings.sees, given, documents)
                    entry["text"] = await self.agent.work(settings, content, scene, run.report, lambda jpeg: self.store.add_image(project, jpeg))
                except (AgentError, WorkerError) as e:
                    run.error = entry["error"] = str(e)
                except asyncio.CancelledError:
                    entry["error"] = "Stopped"
                except Exception as e:
                    log.exception("The model's work failed")
                    run.error = entry["error"] = f"Something went wrong: {e}"
                # From here on, it can't be stopped any more: what there is gets stored.
                await finished(finish(run, entry, scene))
            finally:
                scene.close()

        async def finish(run: Run, entry: dict[str, Any], scene: Scene | LiveScene) -> None:
            try:
                if scene.changed:
                    run.message, run.text = "Saving this version", ""
                    code = [f"# {s['text']}\n{s['code']}" for s in run.steps if s["kind"] == "python" and s["ok"]]
                    entry["version"] = await self._commit(project, scene, prompt, entry["text"] or entry["error"] or "", code)
            except (HistoryError, OSError, WorkerError) as e:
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
            await self._put(project, [(name, kind, data)], run)

        await self._now(project, work, f"Reading {name}")

    async def _put(self, project: dict[str, Any], files: list[File], run: Run) -> list[str]:
        """Puts files into the scene, which makes a version, and returns what each of them brought, for the model. A .blend takes the place of the
        scene, so it comes first. If one can't be read, those before it are kept. ``files`` is empty afterwards: they can be large."""
        files.sort(key=lambda file: file[1] != "blend")
        replaces, live = files[0][1] == "blend", await self._live(project)
        if live and not replaces:
            scene: Scene | LiveScene = LiveScene(self.desktop, self.blender, self.timeout)
        else:
            scene = Scene(self.blender, b"" if replaces else await self._blend(project), self.timeout)
        opened, added, about, problem = "", [], [], None

        async def store() -> None:
            names = ", ".join(added)
            title = "; ".join(filter(None, (opened and f"Open {opened}", names and f"Add {names}")))
            version = await self._commit(project, scene, title, "", [])
            self._note(project, " ".join(filter(None, (opened and f"I replaced the scene with {opened}.", names and f"I put {names} into the scene myself."))), version)
            scene.close()
            if live and replaces:
                await self._show(project)

        try:
            while files and not problem:
                name, kind, data = files.pop(0)
                run.message = f"Reading {name}"
                try:
                    objects = await scene.add(kind, data)
                except WorkerError as e:
                    problem = e if isinstance(e, Closed) else WorkerError(f"{name}: {e}")
                    continue
                if kind == "blend":
                    opened = name
                    about.append(f"{name}: it is the scene now")
                else:
                    added.append(name)
                    more = f" and {len(objects) - MOST_NAMES} more" if len(objects) > MOST_NAMES else ""
                    about.append(f"{name}: {', '.join(objects[:MOST_NAMES])}{more}")
            if about:
                run.message = "Saving this version"
                await finished(store())
        finally:
            files.clear()
            scene.close()
        if problem:
            raise problem
        return about

    async def restore(self, project: dict[str, Any], version: dict[str, Any]) -> None:
        """As a new version, so nothing is lost."""
        async def work(_: Run) -> None:
            live, history = await self._live(project), self.store.history(project)
            files = {name: await history.read(version["id"], name) for name in ("scene.blend", "scene.json", "preview.png")}
            new = await history.commit({k: v for k, v in files.items() if v is not None} | {"changes.py": b"# This version wasn't made with code\n"},
                                       f"Back to: {version['title']}", f"The scene of {version['id'][:10]}")
            self._note(project, f"I went back to an earlier version of the scene: {version['title']}", new)
            if live:
                await self._show(project)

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
