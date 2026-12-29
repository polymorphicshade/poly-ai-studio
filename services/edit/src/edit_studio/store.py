"""The projects. Each has a folder with a JSON file, and its videos, pictures and sounds. Finished videos go to the outputs."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import media as files
from .models import Timeline

log = logging.getLogger("uvicorn.error")
SUFFIX = {"video": ".mp4", "image": ".png", "audio": ".m4a"}
Project = dict[str, Any]
Item = dict[str, Any]


class NotFound(LookupError):
    pass


class InUse(Exception):
    pass


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def new_seed() -> int:
    return secrets.randbelow(2**31)


class Store:
    """Projects stay in memory as they are in the files. Requests and jobs change them, one at a time."""

    def __init__(self, data_dir: Path, outputs_dir: Path):
        self.folder, self.outputs = data_dir, outputs_dir
        self.folder.mkdir(parents=True, exist_ok=True)
        self.outputs.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._projects: dict[str, Project] = {}
        for left in self.folder.glob("new-*"):  # from work that was cut off
            shutil.rmtree(left, ignore_errors=True)
        for file in self.folder.glob("*/project.json"):
            try:
                project = json.loads(file.read_text("utf-8"))
                project["timeline"] = Timeline(**project["timeline"]).model_dump()
                self._projects[file.parent.name] = project
            except (OSError, ValueError, KeyError, TypeError, ValidationError) as e:
                log.warning("%s can't be read and is left out: %s", file, e)

    def list(self) -> list[Project]:
        return sorted(list(self._projects.values()), key=lambda p: p["updated"], reverse=True)

    def get(self, project_id: str) -> Project:
        project = self._projects.get(project_id)
        if project is None:
            raise NotFound("No such project")
        return project

    def create(self, name: str) -> Project:
        now = time.time()
        project = {"id": uuid.uuid4().hex[:12], "name": name, "created": now, "updated": now, "timeline": Timeline().model_dump(), "media": [], "exports": []}
        self._projects[project["id"]] = project
        self._save(project)
        return project

    def _save(self, project: Project) -> None:
        with self._lock:
            if project["id"] not in self._projects:
                return  # deleted in the meantime
            project["updated"] = time.time()
            file = self.folder / project["id"] / "project.json"
            file.parent.mkdir(exist_ok=True)
            part = file.with_suffix(".part")
            part.write_text(json.dumps(project), "utf-8")
            os.replace(part, file)

    def rename(self, project: Project, name: str) -> None:
        with self._lock:
            project["name"] = name
            self._save(project)

    def delete(self, project_id: str) -> None:
        with self._lock:
            self.get(project_id)
            del self._projects[project_id]
            shutil.rmtree(self.folder / project_id, ignore_errors=True)

    def temp(self) -> Path:
        """A new folder on the same disk, for work in progress."""
        return Path(tempfile.mkdtemp(prefix="new-", dir=self.folder))

    # ------------------------------------------------------------------ media

    def file(self, project: Project, item: Item) -> Path:
        return self.folder / project["id"] / "media" / f"{item['id']}{SUFFIX[item['kind']]}"

    def look(self, project: Project, item: Item) -> Path:
        """What the timeline shows of it: pictures from a video, or how loud a sound is."""
        return self.file(project, item).with_name(f"{item['id']}-look{'.png' if item['kind'] == 'audio' else '.jpg'}")

    @staticmethod
    def item(project: Project, media_id: str, kind: str | None = None) -> Item:
        for item in project["media"]:
            if item["id"] == media_id:
                if kind and item["kind"] != kind:
                    raise NotFound({"video": "This is no video", "image": "This is no picture"}[kind])
                return item
        raise NotFound("The project has no such file")

    def add(self, project: Project, kind: str, name: str, info: dict[str, Any], put: Callable[[Path], object], change: dict[str, Any] | None = None) -> Item:
        """``put`` brings the file to its place. ``change``: what it was made from, and how."""
        item = {"id": new_id(), "kind": kind, "name": name, "created": time.time(), **info, "change": change}
        target = self.file(project, item)
        target.parent.mkdir(parents=True, exist_ok=True)
        put(target)
        look = self.look(project, item)
        try:
            item["pictures"] = files.strip(target, info, look) if kind == "video" else files.small(target, look) if kind == "image" else 0
            if kind == "audio":
                files.wave(target, look)
        except (ValueError, OSError) as e:
            log.warning("%s has no picture for the timeline: %s", target, e)
            item["pictures"] = 0
        with self._lock:
            if project["id"] not in self._projects:
                shutil.rmtree(self.folder / project["id"], ignore_errors=True)
                raise NotFound("The project was deleted")
            project["media"] = [*project["media"], item]
            self._save(project)
        return item

    def remove(self, project: Project, media_id: str) -> None:
        with self._lock:
            item = self.item(project, media_id)
            if any(part["media"] == media_id for part in (*project["timeline"]["clips"], *project["timeline"]["sounds"])):
                raise InUse(f"{item['name']} is on the timeline. Take it off first")
            project["media"] = [m for m in project["media"] if m is not item]
            self._save(project)
            self.file(project, item).unlink(missing_ok=True)
            self.look(project, item).unlink(missing_ok=True)

    # ------------------------------------------------------------------ timeline

    def set_timeline(self, project: Project, timeline: Timeline) -> None:
        with self._lock:
            kinds = {m["id"]: m["kind"] for m in project["media"]}
            for part, allowed in [(c, ("video", "image")) for c in timeline.clips] + [(s, ("audio", "video")) for s in timeline.sounds]:
                if kinds.get(part.media) not in allowed:
                    raise NotFound(f"The timeline needs a file that the project doesn't have: {part.media}" if part.media not in kinds else "This kind of file can't be there on the timeline")
            project["timeline"] = timeline.model_dump()
            self._save(project)

    # ------------------------------------------------------------------ finished videos

    def output(self, export: dict[str, Any]) -> Path:
        return self.outputs / export["file"]

    def new_export(self, project: Project, about: dict[str, Any]) -> dict[str, Any]:
        """Put the video at ``output`` before you add it."""
        name = re.sub(r"[^\w-]+", "-", project["name"].lower()).strip("-_")[:40] or "video"
        export_id = new_id()
        return {"id": export_id, "file": f"{time.strftime('%Y%m%d-%H%M%S')}-{name}-{export_id[:4]}.mp4", "created": time.time(), **about}

    def add_export(self, project: Project, export: dict[str, Any]) -> None:
        with self._lock:
            project["exports"] = [export, *project["exports"]]
            self._save(project)

    def export(self, project: Project, export_id: str) -> dict[str, Any]:
        for export in project["exports"]:
            if export["id"] == export_id and self.output(export).is_file():  # the file manager can delete them
                return export
        raise NotFound("No such video")

    def delete_export(self, project: Project, export_id: str) -> None:
        with self._lock:
            export = self.export(project, export_id)
            self.output(export).unlink(missing_ok=True)
            project["exports"] = [e for e in project["exports"] if e is not export]
            self._save(project)
