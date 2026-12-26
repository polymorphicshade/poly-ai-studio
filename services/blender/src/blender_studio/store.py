"""The projects. Each has two folders: one is a Git repository with its scene, and one, in .studio, has what was said about it."""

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

from pydantic import ValidationError

from .history import History
from .models import Settings, slug

log = logging.getLogger("uvicorn.error")


class NotFound(LookupError):
    pass


def _remove(folder: Path) -> None:
    def writable(function, path, _):  # Git's objects are read-only, which matters on Windows
        os.chmod(path, stat.S_IWRITE)
        function(path)

    if folder.exists():
        shutil.rmtree(folder, onerror=writable)


class Store:
    """Projects stay in memory as they are in the files. Only the event loop's thread changes them."""

    def __init__(self, folder: Path):
        self.folder, self.notes = folder, folder / ".studio"
        self.notes.mkdir(parents=True, exist_ok=True)
        self._projects: dict[str, dict[str, Any]] = {}
        self._histories: dict[str, History] = {}
        for file in self.notes.glob("*/project.json"):
            try:
                project = json.loads(file.read_text("utf-8"))
                project["settings"] = Settings(**project["settings"]).model_dump()
                self._add(project)
            except (OSError, ValueError, KeyError, TypeError, ValidationError) as e:
                log.warning("%s can't be read and is left out: %s", file, e)

    def _add(self, project: dict[str, Any]) -> None:
        self._projects[project["id"]] = project
        self._histories[project["id"]] = History(self.folder / project["id"])

    def list(self) -> list[dict[str, Any]]:
        return sorted(self._projects.values(), key=lambda p: p["updated"], reverse=True)

    def get(self, project_id: str) -> dict[str, Any]:
        if project_id not in self._projects:
            raise NotFound("No such project")
        return self._projects[project_id]

    def history(self, project: dict[str, Any]) -> History:
        return self._histories[project["id"]]

    async def create(self, name: str, settings: Settings) -> dict[str, Any]:
        """Its ID is the name of its folder, which people may want to find."""
        base, now = slug(name), time.time()
        taken = lambda i: i in self._projects or (self.folder / i).exists() or (self.notes / i).exists()  # noqa: E731
        project_id = next(i for i in (base, *(f"{base}-{n}" for n in range(2, 10_000))) if not taken(i))
        project = {"id": project_id, "name": name, "created": now, "updated": now, "settings": settings.model_dump(), "chat": []}
        self._add(project)
        try:
            await self.history(project).create()
        except BaseException:
            del self._projects[project_id], self._histories[project_id]
            raise
        self.save(project)
        return project

    def save(self, project: dict[str, Any]) -> None:
        if self._projects.get(project["id"]) is not project:
            return  # deleted in the meantime
        project["updated"] = time.time()
        file = self.notes / project["id"] / "project.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        part = file.with_suffix(".part")
        part.write_text(json.dumps(project), "utf-8")
        os.replace(part, file)

    def delete(self, project_id: str) -> None:
        self.get(project_id)
        del self._projects[project_id], self._histories[project_id]
        _remove(self.notes / project_id)
        _remove(self.folder / project_id)

    # ------------------------------------------------------------------ pictures of the chat: JPEG

    def add_image(self, project: dict[str, Any], data: bytes) -> str:
        folder = self.notes / project["id"] / "images"
        folder.mkdir(parents=True, exist_ok=True)
        name = uuid.uuid4().hex[:16]
        (folder / f"{name}.jpg").write_bytes(data)
        return name

    def image(self, project: dict[str, Any], name: str) -> Path:
        file = self.notes / project["id"] / "images" / f"{name}.jpg"
        if not name.isalnum() or not file.is_file():
            raise NotFound("No such picture")
        return file
