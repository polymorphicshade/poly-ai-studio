"""The games. Each has a folder:

    project/        the game, a project for Godot. The agent works in here, so nothing in it is trusted
    history.git/    its versions: history.py
    builds/         what was made of it for browsers and computers: builds.py
    previews/       pictures of versions
    sprites/        its pixel art, as it was made: sprites.py
    game.json       what else there is to know about it"""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import time
import uuid
from pathlib import Path
from typing import Any

from .history import History
from .models import slug

log = logging.getLogger("uvicorn.error")
TEMPLATE = Path(__file__).with_name("template")


class NotFound(LookupError):
    pass


class Busy(Exception):
    """This has to wait for something else."""


def remove(folder: Path) -> None:
    def writable(function, path, _):  # Git's objects are read-only, which matters on Windows
        os.chmod(path, stat.S_IWRITE)
        function(path)

    if folder.exists():
        shutil.rmtree(folder, onerror=writable)


def write_into(project: Path, folder: str, name: str, data: bytes | None) -> None:
    """A file in a folder of a game; None deletes it. The agent could have put a link there that leads out of the game, so none is followed."""
    place = project / folder
    if data is not None:
        place.mkdir(exist_ok=True)
    if place.is_symlink() or not place.is_dir():
        if data is None:
            return
        raise OSError(f"{folder} isn't a folder in this game")
    if os.open in os.supports_dir_fd:
        inside = os.open(place, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        at, both = {"dir_fd": inside}, {"src_dir_fd": inside, "dst_dir_fd": inside}
        path = lambda n: n  # noqa: E731
    else:  # Windows, where only the tests run
        inside, at, both, path = None, {}, {}, lambda n: str(place / n)
    try:
        if data is None:
            os.unlink(path(name), **at)
            return
        part = f".{uuid.uuid4().hex}.part"
        with open(os.open(path(part), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644, **at), "wb") as f:
            f.write(data)
        os.replace(path(part), path(name), **both)
    except FileNotFoundError:
        if data is not None:
            raise
    finally:
        if inside is not None:
            os.close(inside)


class Store:
    """Games stay in memory as they are in the files. Only the event loop's thread changes them."""

    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self._used = folder / ".used"  # the names of deleted games: the agents remember what was said about a folder with that name
        self._games: dict[str, dict[str, Any]] = {}
        self._histories: dict[str, History] = {}
        for file in folder.glob("*/game.json"):
            try:
                game = json.loads(file.read_text("utf-8"))
                if game["id"] != file.parent.name:
                    raise ValueError("it is about another folder")
                self._add({"agent": None, "assets": {}, "models": [], "sprites": [], "link": None} | game)
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.warning("%s can't be read and is left out: %s", file, e)

    def _add(self, game: dict[str, Any]) -> None:
        self._games[game["id"]] = game
        self._histories[game["id"]] = History(self.folder / game["id"])

    def list(self) -> list[dict[str, Any]]:
        return sorted(self._games.values(), key=lambda g: g["updated"], reverse=True)

    def get(self, game_id: str) -> dict[str, Any]:
        if game_id not in self._games:
            raise NotFound("No such game")
        return self._games[game_id]

    def has(self, game: dict[str, Any]) -> bool:
        return self._games.get(game["id"]) is game

    def place(self, game: dict[str, Any]) -> Path:
        return self.folder / game["id"]

    def history(self, game: dict[str, Any]) -> History:
        return self._histories[game["id"]]

    async def create(self, name: str, assets: dict[str, Any]) -> dict[str, Any]:
        """Its ID is the name of its folder, which people may want to find."""
        base, now = slug(name), time.time()
        taken = {*self._games, *(self._used.read_text("utf-8").split() if self._used.exists() else ())}
        game_id = next(i for i in (base, *(f"{base}-{n}" for n in range(2, 10_000))) if i not in taken and not (self.folder / i).exists())
        game = {"id": game_id, "name": name, "created": now, "updated": now, "agent": None, "assets": assets, "models": [], "sprites": [], "link": None}
        self._add(game)
        try:
            _fill(self.place(game) / "project", game)
            await self.history(game).create(f"New game: {name}")
        except BaseException:
            del self._games[game_id], self._histories[game_id]
            remove(self.folder / game_id)
            raise
        self.save(game)
        return game

    def save(self, game: dict[str, Any]) -> None:
        if not self.has(game):
            return  # deleted in the meantime
        game["updated"] = time.time()
        file = self.place(game) / "game.json"
        part = file.with_suffix(".part")
        part.write_text(json.dumps(game, indent=1), "utf-8")
        os.replace(part, file)

    def delete(self, game_id: str) -> None:
        self.get(game_id)
        with open(self._used, "a", encoding="utf-8") as f:
            f.write(f"{game_id}\n")
        del self._games[game_id], self._histories[game_id]
        remove(self.folder / game_id)


def presets(game: dict[str, Any]) -> str:
    """How Godot exports a game. A project can have its own, which then count."""
    return (TEMPLATE / "export_presets.cfg").read_text("utf-8").replace("{id}", game["id"])


def _fill(project: Path, game: dict[str, Any]) -> None:
    """The files that a new game begins with."""
    project.mkdir(parents=True)
    quoted = json.dumps(game["name"], ensure_ascii=False)[1:-1]  # Godot's strings are written the same way
    for source, target in (("project.godot", "project.godot"), ("main.tscn", "main.tscn"), ("icon.svg", "icon.svg"), ("guide.md", "AGENTS.md"), ("gitignore", ".gitignore")):
        text = (TEMPLATE / source).read_text("utf-8").replace("{name}", quoted if target != "AGENTS.md" else game["name"])
        (project / target).write_text(text, "utf-8", newline="\n")
    (project / "CLAUDE.md").write_text("@AGENTS.md\n", "utf-8", newline="\n")
    (project / "export_presets.cfg").write_text(presets(game), "utf-8", newline="\n")
