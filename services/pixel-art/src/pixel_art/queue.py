"""What is being made, one thing after the other, and what was made: by people on SpriteKiln's page, by models, and through the API.

A run is kept as the page keeps it (its ``jobs``), so that all three see the same list."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .alpha import Alpha, AlphaError, is_needed
from .comfy import Comfy, ComfyError
from .config import Settings
from .models import ModelError
from .sprites import Sprite, find_file, sprites_of
from .tools import LOADERS, Tool, ToolProblem, Tools

log = logging.getLogger("uvicorn.error")
MOST = 80           # runs that are kept, as on the page. The files stay
MOST_WAITING = 40
ACTIVE = ("queued", "running")
STATES = {"success": "done"}  # what AI Studio calls it


def _now() -> int:
    return int(time.time() * 1000)


class Queue:
    def __init__(self, config: Settings, tools: Tools, comfy: Comfy, alpha: Alpha):
        self.config, self.tools, self.comfy, self.alpha = config, tools, comfy, alpha
        self.boot = uuid.uuid4().hex[:8]     # another one after a restart: the pages then ask for everything again
        self.version = 0                     # goes up with every change
        self.listeners: set[Callable[[dict[str, Any] | bytes], None]] = set()
        self.runs: dict[str, dict[str, Any]] = {}  # the oldest first
        self.gone: list[tuple[int, str]] = []
        self._changed: dict[str, int] = {}   # the version in which each run last changed
        self._graphs: dict[str, dict[str, Any]] = {}  # of the active ones
        self._over: dict[str, asyncio.Event] = {}
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._worker: asyncio.Task | None = None
        self._current = ""
        self._stopping: set[str] = set()
        self._load()

    # ------------------------------------------------------------------ the list

    @property
    def _file(self) -> Path:
        return self.config.data_dir / "runs.json"

    def _load(self) -> None:
        try:
            stored = json.loads(self._file.read_text("utf-8"))
            self.runs = {run["pid"]: run for run in stored if run["wf"] in self.tools.tools}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("The history can't be read: %s", e)
        for run in self.runs.values():
            self._changed[run["pid"]] = 0
            if run["status"] in ACTIVE:
                run.update(status="error", error="Pixel Art was restarted while this was waiting or being made. Start it again.", finished=_now(), message="")

    def _save(self) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        part = self._file.with_suffix(".part")
        part.write_text(json.dumps(list(self.runs.values())), "utf-8")
        os.replace(part, self._file)

    def _touch(self, run: dict[str, Any]) -> None:
        self.version += 1
        self._changed[run["pid"]] = self.version

    def since(self, version: int) -> tuple[list[dict[str, Any]], list[str]]:
        """What has changed after a version: runs, the newest first, and those that are gone."""
        return [run for pid, run in reversed(self.runs.items()) if self._changed[pid] > version or version <= 0], [pid for v, pid in self.gone if v > version]

    def get(self, name: str) -> dict[str, Any] | None:
        """By its id or its number."""
        name = str(name)
        return self.runs.get(name) or next((r for r in self.runs.values() if str(r["n"]) == name), None)

    @property
    def waiting(self) -> int:
        return sum(run["status"] in ACTIVE for run in self.runs.values())

    def sprites(self, run: Mapping[str, Any]) -> list[Sprite]:
        return sprites_of(run["n"], run["outputs"], self.config.outputs_dir, self.config.previews_dir)

    def forget(self, pids: list[str]) -> None:
        """Takes finished runs out of the list. What they made stays in the outputs."""
        for pid in pids:
            if (run := self.runs.get(pid)) and run["status"] not in ACTIVE:
                self._drop(pid)
        self._save()

    def _drop(self, pid: str) -> None:
        self.runs.pop(pid)
        self._changed.pop(pid, None)
        self.version += 1
        self.gone = [*self.gone, (self.version, pid)][-500:]
        shutil.rmtree(self.config.previews_dir / pid, ignore_errors=True)

    # ------------------------------------------------------------------ asking for something

    def add(self, tool: Tool, settings: Mapping[str, Any] | None = None, pictures: Mapping[str, str] | None = None, seed: int | None = None,
            fps: float | None = None, by: str = "") -> dict[str, Any]:
        """``pictures``: names of files in the input folder, by the key of their field. ``by``: the project whose model wants it."""
        if self.waiting >= MOST_WAITING:
            raise ToolProblem("There are too many runs waiting already")
        random_seed = seed is None
        graph, values, seed, fps = self.fill(tool, settings, pictures, seed, fps)
        pid = str(uuid.uuid4())
        run = {
            "pid": pid, "n": max((r["n"] for r in self.runs.values()), default=0) + 1, "by": by, "wf": tool.id, "wfTitle": tool.title, "created": _now(), "started": None, "finished": None,
            "status": "queued", "message": "", "progress": {"step": 0, "total": 0}, "error": None, "seed": seed, "seedRandom": random_seed, "values": values, "fps": fps,
            "summary": self.tools.summary(tool, values), "titles": self.tools.titles(graph), "total": len(graph), "outputs": [], "texts": [], "skipped": None,
        }
        self.runs[pid], self._graphs[pid], self._over[pid] = run, graph, asyncio.Event()
        for old in [r["pid"] for r in self.runs.values() if r["status"] not in ACTIVE][:max(0, len(self.runs) - MOST)]:
            self._drop(old)
        self._touch(run)
        self._save()
        self._tell_waiting()
        self._wake.set()
        if self._worker is None:
            self._worker = asyncio.create_task(self._work())
        return run

    def fill(self, tool: Tool, settings: Mapping[str, Any] | None, pictures: Mapping[str, str] | None, seed: int | None, fps: float | None):
        """As ``Tool.fill``, with a look at whether the pictures are there."""
        graph, values, seed, fps = tool.fill(settings, pictures, seed, fps)
        root = self.config.input_dir.resolve()
        for f in tool.pictures:
            path = (root / str(values[f.key])).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise ToolProblem(f"The picture for {f.label} isn't there: {values[f.key]}")
        return graph, values, seed, fps

    async def cancel(self, pid: str) -> None:
        """Returns when it has stopped."""
        run = self.runs.get(pid)
        if not run or run["status"] not in ACTIVE:
            return
        if pid != self._current:
            self._finish(run, "cancelled")
            return
        if pid not in self._stopping:  # only once: the second time, it would no longer wait for ComfyUI
            self._stopping.add(pid)
            run["message"] = "Stopping"
            self._touch(run)
            self._task.cancel()
        await self._over[pid].wait()

    async def wait(self, pid: str) -> dict[str, Any]:
        """The run, when it is over."""
        run = self.runs[pid]
        if over := self._over.get(pid):
            await over.wait()
        return run

    async def close(self) -> None:
        self.comfy.kill()
        for task in (self._worker, self._task):
            if task and not task.done():
                task.cancel()
                await asyncio.wait({task})
        self._save()

    # ------------------------------------------------------------------ making it

    async def _work(self) -> None:
        while True:
            run = next((r for r in self.runs.values() if r["status"] == "queued"), None)
            if run is None:
                self._wake.clear()
                await self._wake.wait()
                continue
            self._current, self._task = run["pid"], asyncio.create_task(self._make(run, self._graphs[run["pid"]]))
            await asyncio.wait({self._task})
            if run["status"] in ACTIVE:  # it was stopped before it had begun
                self._finish(run, "cancelled")
            self._current, self._task = "", None

    async def _make(self, run: dict[str, Any], graph: dict[str, Any]) -> None:
        def say(message: str, step: int = 0, total: int = 0) -> None:
            if (message, step, total) != (run["message"], run["progress"]["step"], run["progress"]["total"]):
                run["message"], run["progress"] = message, {"step": step, "total": total}
                self._touch(run)

        sheet: Path | None = None
        run.update(status="running", started=_now())
        self._touch(run)
        try:
            await self.tools.models.fetch(self.tools.needs(graph), say)
            run["started"] = _now()
            self._name_loras(graph)
            began = is_needed(graph)
            if began:
                graph, sheet = await self.alpha.animate(graph, say)
                run["titles"], run["total"] = self.tools.titles(graph) | run["titles"], len(graph)
            result = await self.comfy.work(run["pid"], graph, say, lambda message: self._tell(run, message, began), lambda about, folder: self._keep(run, about, folder))
            run["skipped"] = result["skipped"] or None
            if run["skipped"]:
                run["texts"].insert(0, {"nid": "0", "label": "Warning", "text": f"Some outputs were skipped.\n{run['skipped']}"})
            if result["end"] == "execution_error":
                self._finish(run, "error", _failure(result["about"], run["titles"]))
            else:
                self._finish(run, "success" if result["end"] == "execution_success" else "cancelled")
        except asyncio.CancelledError:
            self._finish(run, "cancelled")
        except (ComfyError, ModelError, AlphaError, ToolProblem) as e:
            self._finish(run, "error", str(e))
        except Exception as e:
            log.exception("A run failed")
            self._finish(run, "error", f"Something went wrong: {e}")
        finally:
            if sheet:
                sheet.unlink(missing_ok=True)

    def _name_loras(self, graph: dict[str, Any]) -> None:
        """The loaders want the folder of a file, too. SpriteKiln's own node for styles looks for itself."""
        for node in graph.values():
            for (kind, name), folders in LOADERS.items():
                if folders == ("loras",) and node["class_type"] == kind and (there := self.tools.models.elsewhere(str(node["inputs"].get(name)))):
                    node["inputs"][name] = there

    def _finish(self, run: dict[str, Any], status: str, error: str | None = None) -> None:
        run.update(status=status, error=error, finished=_now(), message="", progress={"step": 0, "total": 0})
        self._graphs.pop(run["pid"], None)
        self._stopping.discard(run["pid"])
        self._touch(run)
        try:
            self._save()
        except OSError as e:
            log.warning("The history can't be stored: %s", e)
        if over := self._over.pop(run["pid"], None):
            over.set()
        self._tell_waiting()

    def _keep(self, run: dict[str, Any], about: dict[str, Any], temporary: Path) -> None:
        """Takes down what a node made. Pictures that ComfyUI only keeps until it ends are copied. Changes ``about`` in the same way, for the pages."""
        number, output = str(about.get("display_node") or about["node"]), about["output"]
        about["node"], label = number, run["titles"].get(number, number)
        for picture in [*(output.get("images") or []), *(output.get("gifs") or [])]:
            if not isinstance(picture, dict) or not picture.get("filename"):
                continue
            if picture.get("type") == "temp":
                target = self.config.previews_dir / run["pid"] / Path(picture["filename"]).name
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copyfile(temporary / (picture.get("subfolder") or "") / picture["filename"], target)
                except OSError as e:
                    log.warning("%s can't be kept: %s", picture["filename"], e)
                picture["subfolder"] = run["pid"]
            run["outputs"].append({"nid": number, "label": label, "filename": picture["filename"], "subfolder": picture.get("subfolder") or "", "type": picture.get("type") or "output"})
        if said := output.get("text"):
            run["texts"].append({"nid": number, "label": label, "text": "\n".join(map(str, said if isinstance(said, list) else [said]))})
        run["outputs"].sort(key=lambda o: int("".join(filter(str.isdigit, o["nid"])) or 0))
        self._touch(run)

    # ------------------------------------------------------------------ telling the pages

    def _tell(self, run: dict[str, Any], message: dict[str, Any] | bytes, began: bool) -> None:
        """``began``: another service did a part of the work before ComfyUI."""
        if isinstance(message, dict):
            about = message["data"]
            if message["type"] == "executing" and about.get("node"):
                run["message"] = run["titles"].get(str(about.get("display_node") or about["node"]), "")
                run["progress"] = {"step": 0, "total": 0}
            elif message["type"] == "progress":
                run["progress"] = {"step": about.get("value") or 0, "total": about.get("max") or 0}
            elif message["type"] == "execution_start" and not began:
                run["started"] = _now()
        self.broadcast(message)

    def _tell_waiting(self) -> None:
        self.broadcast(self.status())

    def status(self) -> dict[str, Any]:
        """As ComfyUI says it."""
        return {"type": "status", "data": {"status": {"exec_info": {"queue_remaining": self.waiting}}}}

    def broadcast(self, message: dict[str, Any] | bytes) -> None:
        for listener in list(self.listeners):
            listener(message)

    # ------------------------------------------------------------------ for the API

    def shown(self, run: dict[str, Any], base: str, files: bool = True) -> dict[str, Any]:
        """A run as AI Studio's other services show their jobs. ``files``: with everything that was saved."""
        ahead = sum(r["status"] in ACTIVE for r in self.runs.values() if r["n"] < run["n"])
        sprites = []
        for sprite in self.sprites(run) if run["status"] not in ACTIVE else []:
            sprites.append({"name": sprite.ref, "label": sprite.label, "kind": sprite.kind, "step": sprite.between, "url": f"{base}/runs/{run['pid']}/sprites/{sprite.ref.partition('.')[2]}",
                            "files": [f"{base}/runs/{run['pid']}/files/{f}" for f in self._files(sprite)] if files and not sprite.between else []})
        return {"id": run["pid"], "number": run["n"], "tool": run["wf"], "status": STATES.get(run["status"], run["status"]), "message": run["message"] or (f"{ahead} ahead" if ahead and run["status"] == "queued" else ""),
                "progress": run["progress"], "error": run["error"], "created": run["created"] / 1000, "started": run["started"] and run["started"] / 1000, "finished": run["finished"] and run["finished"] / 1000,
                "seed": run["seed"], "fps": run["fps"], "settings": run["values"], "notes": run["texts"], "sprites": sprites, "images": [s["url"] for s in sprites if not s["step"]]}

    def _files(self, sprite: Sprite) -> list[str]:
        """Everything that was saved with it, below the outputs folder."""
        root = self.config.outputs_dir.resolve()
        if sprite.kind == "parts":
            found = sprite.file.parent.rglob("*")
        else:
            base = sprite.file.name.removesuffix(".png").removesuffix("_sheet")
            found = (f for f in sprite.file.parent.iterdir() if f.stem == base or f.name.startswith((f"{base}_", f"{base}."))) if sprite.file.parent.is_dir() else ()
        return sorted(f.relative_to(root).as_posix() for f in found if f.is_file())

    def file(self, run: dict[str, Any], name: str) -> Path | None:
        """One of the files of a run."""
        if any(name in self._files(s) for s in self.sprites(run) if not s.between):
            return find_file(self.config.outputs_dir, self.config.previews_dir, {"type": "output", "filename": name})
        return None


def _failure(about: dict[str, Any], titles: Mapping[str, str]) -> str:
    """As the page says it."""
    number, reason = str(about.get("node_id")), f"{about.get('exception_type') or 'Error'}: {about.get('exception_message') or ''}".strip()
    if "OutOfMemory" in reason or "out of memory" in reason.lower():
        return f"The GPU doesn't have enough memory for this ({titles.get(number, number)}). Try a smaller size, or fewer frames or variations at once"
    trace = "".join(about.get("traceback") or []).strip().splitlines()[-3:]
    return "\n\n".join(filter(None, [f"{titles.get(number, about.get('node_type') or number)}: {reason}", "\n".join(trace)]))
