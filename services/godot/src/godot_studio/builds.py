"""What Godot makes of a game: something to play in browsers, files for computers, and pictures of versions. One after the other."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from .history import HistoryError
from .store import NotFound, Store, presets, remove
from .worker import Godot, WorkerError

log = logging.getLogger("uvicorn.error")
KEEP = 3  # builds for each platform
MOST = 2 * 2**30  # bytes of a web page
TOKEN = re.compile(r"[A-Za-z0-9_-]{20,60}")
WEB_FILE = re.compile(r"\w[\w.-]{0,99}")
SMALLER = (".wasm", ".js", ".pck")  # worth compressing
SHOWN = ("id", "platform", "version", "time", "state", "size", "error", "errors", "log")
PICTURE_AT = 3  # seconds after the start


class Builds:
    def __init__(self, store: Store, godot: Godot, timeout: float):
        self.store, self.godot, self.timeout = store, godot, timeout
        self._turn = asyncio.Lock()
        self._tasks: dict[str, set[asyncio.Task]] = {}
        self._builds: dict[str, dict[str, dict[str, Any]]] = {}
        self._pictures: dict[str, str] = {}  # the version of a game that waits for its picture
        for game in store.list():
            self._builds[game["id"]] = found = {}
            for file in self.store.place(game).glob("builds/*/build.json"):
                try:
                    build = json.loads(file.read_text("utf-8"))
                    found[build["id"]] = build
                except (OSError, ValueError, KeyError, TypeError) as e:
                    log.warning("%s can't be read and is left out: %s", file, e)
            for folder in self.store.place(game).glob("builds/*"):
                if folder.name not in found:  # one that was interrupted
                    remove(folder)

    def _of(self, game: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return self._builds.setdefault(game["id"], {})

    def _start(self, game: dict[str, Any], work) -> None:
        task = asyncio.create_task(work)
        tasks = self._tasks.setdefault(game["id"], set())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def leave(self, game_id: str) -> None:
        """Nothing more is made of this game."""
        tasks = self._tasks.pop(game_id, set())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._builds.pop(game_id, None)
        self._pictures.pop(game_id, None)

    async def close(self) -> None:
        for game_id in list(self._tasks):
            await self.leave(game_id)

    # ------------------------------------------------------------------ builds

    def shown(self, game: dict[str, Any]) -> list[dict[str, Any]]:
        """The newest first."""
        return [{k: b.get(k) for k in SHOWN} | {"url": f"play/{b['token']}/index.html" if b["platform"] == "web" and b["state"] == "ready" else None}
                for b in sorted(self._of(game).values(), key=lambda b: -b["time"])]

    def get(self, game: dict[str, Any], build_id: str) -> dict[str, Any]:
        build = self._of(game).get(build_id)
        if build is None:
            raise NotFound("No such build")
        return build

    def folder(self, game: dict[str, Any], build: dict[str, Any]) -> Path:
        return self.store.place(game) / "builds" / build["id"]

    def file(self, game: dict[str, Any], build_id: str) -> Path:
        file = self.folder(game, build := self.get(game, build_id)) / "game.zip"
        if build["state"] != "ready" or not file.is_file():
            raise NotFound("This build isn't ready")
        return file

    async def make(self, game: dict[str, Any], platform: str, version: dict[str, Any] | None) -> dict[str, Any]:
        """Of a version, or of the game as it is now. The same files aren't built twice."""
        history = self.store.history(game)
        tree = version["tree"] if version else await history.tree()
        version = version or next((v for v in await history.versions() if v["tree"] == tree), None)
        build_id = f"{platform}-{tree[:16]}"
        there = self._of(game).get(build_id)
        if there and there["state"] != "failed":
            there["time"] = time.time()  # the last ones are kept
            return there
        build = {"id": build_id, "platform": platform, "tree": tree, "version": version["id"] if version else None, "time": time.time(), "state": "waiting",
                 "size": 0, "error": None, "errors": "", "log": "", "token": secrets.token_urlsafe(24)}
        self._of(game)[build_id] = build
        self._start(game, self._make(game, build))
        return build

    async def _make(self, game: dict[str, Any], build: dict[str, Any]) -> None:
        folder = self.folder(game, build)
        try:
            async with self._turn:
                build["state"] = "running"
                await asyncio.to_thread(remove, folder)
                folder.mkdir(parents=True)
                with tempfile.TemporaryDirectory(dir=folder) as place:
                    tar, made = Path(place) / "game.tar", Path(place) / "made"
                    await self.store.history(game).archive(build["tree"], tar)
                    answer = await self.godot.ask("export", tar, made, self.timeout, platform=build["platform"], name=game["id"], presets=presets(game))
                    if build["platform"] == "web":
                        await asyncio.to_thread(_unpack, made, folder / "web")
                    os.replace(made, folder / "game.zip")
            build |= {"state": "ready", "size": (folder / "game.zip").stat().st_size, "errors": str(answer.get("errors") or "")[:20_000], "log": str(answer.get("log") or "")[-100_000:]}
            self.store_build(game, build)
            await self._prune(game, build["platform"])
        except (WorkerError, HistoryError, OSError, zipfile.BadZipFile, ValueError) as e:
            build |= {"state": "failed", "error": str(e), "log": getattr(e, "log", "")[-100_000:]}
            await asyncio.to_thread(remove, folder)

    def store_build(self, game: dict[str, Any], build: dict[str, Any]) -> None:
        file = self.folder(game, build) / "build.json"
        part = file.with_suffix(".part")
        part.write_text(json.dumps(build), "utf-8")
        os.replace(part, file)

    async def _prune(self, game: dict[str, Any], platform: str) -> None:
        linked = (game["link"] or {}).get("build")
        old = sorted((b for b in self._of(game).values() if b["platform"] == platform and b["state"] in ("ready", "failed") and b["id"] != linked), key=lambda b: -b["time"])[KEEP:]
        for build in old:
            self._of(game).pop(build["id"], None)
            await asyncio.to_thread(remove, self.folder(game, build))

    # ------------------------------------------------------------------ playing them

    def link(self, game: dict[str, Any], build_id: str | None) -> None:
        """Gives a build an address for everyone, or none any more. The address stays the same when another build takes its place."""
        if build_id is not None and (build := self.get(game, build_id)) and (build["platform"] != "web" or build["state"] != "ready"):
            raise NotFound("This build can't be played in browsers")
        now = game["link"]
        if now and now["build"] != build_id and (old := self._of(game).get(now["build"])):
            old["token"] = secrets.token_urlsafe(24)  # who had the link has seen this one
            self.store_build(game, old)
        game["link"] = {"token": (now or {}).get("token") or secrets.token_urlsafe(24), "build": build_id, "time": time.time()} if build_id else None
        self.store.save(game)

    def play(self, token: str, name: str) -> Path | str:
        """A file of a build for browsers. For the address that was given to everyone: the token of the build that is there now."""
        for game in self.store.list() if TOKEN.fullmatch(token) else []:
            link = game["link"]
            if link and secrets.compare_digest(link["token"], token) and link["build"] in self._of(game):
                return self._of(game)[link["build"]]["token"]
            for build in self._of(game).values():
                if build["platform"] == "web" and build["state"] == "ready" and secrets.compare_digest(build["token"], token):
                    file = self.folder(game, build) / "web" / name
                    if WEB_FILE.fullmatch(name) and file.is_file():
                        return file
        raise NotFound("There is nothing to play here")

    # ------------------------------------------------------------------ pictures of versions

    def picture_file(self, game: dict[str, Any], version: str) -> Path:
        return self.store.place(game) / "previews" / f"{version}.png"

    def take_picture(self, game: dict[str, Any], version: dict[str, Any]) -> None:
        """In the background. If there is another version until then, only that one gets one."""
        waiting = game["id"] in self._pictures
        self._pictures[game["id"]] = version["id"]
        if not waiting:
            self._start(game, self._take_picture(game))

    async def _take_picture(self, game: dict[str, Any]) -> None:
        async with self._turn:
            version = self._pictures.pop(game["id"], None)
            if not version:
                return
            file = self.picture_file(game, version)
            try:
                file.parent.mkdir(exist_ok=True)
                with tempfile.TemporaryDirectory(dir=file.parent) as place:
                    tar, made = Path(place) / "game.tar", Path(place) / "made"
                    await self.store.history(game).archive(version, tar)
                    await self.godot.ask("picture", tar, made, min(self.timeout, 300), at=PICTURE_AT)
                    with open(made, "rb") as f:
                        if f.read(8) != b"\x89PNG\r\n\x1a\n":
                            raise WorkerError("Godot sent something else than a picture")
                    os.replace(made, file)
            except (WorkerError, HistoryError, OSError) as e:
                log.info("No picture of %s: %s", game["id"], e)


def _unpack(file: Path, folder: Path) -> None:
    """A web page as Godot makes them: a few files, no folders."""
    folder.mkdir()
    left = MOST
    with zipfile.ZipFile(file) as z:
        for entry in z.infolist():
            if entry.is_dir() or not WEB_FILE.fullmatch(entry.filename):
                continue
            with z.open(entry) as source, open(folder / entry.filename, "wb") as target:
                while data := source.read(2**20):
                    left -= len(data)
                    if left < 0:
                        raise ValueError("The game is too large for browsers")
                    target.write(data)
    if not (folder / "index.html").is_file():
        raise ValueError("Godot didn't make a web page")
    for path in list(folder.iterdir()):
        if path.suffix in SMALLER:  # so that it doesn't have to be compressed for everyone who plays it
            with open(path, "rb") as source, gzip.open(f"{path}.gz", "wb", compresslevel=6) as target:
                shutil.copyfileobj(source, target, 2**20)
