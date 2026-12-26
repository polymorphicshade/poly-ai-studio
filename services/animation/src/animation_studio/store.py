"""The projects. Each has a folder with a JSON file and its pictures. Finished videos go to the outputs."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .models import Settings

log = logging.getLogger("uvicorn.error")


class NotFound(LookupError):
    pass


def new_seed() -> int:
    return secrets.randbelow(2**31)


class Store:
    """Projects stay in memory as they are in the files. Only the event loop's thread changes them."""

    def __init__(self, data_dir: Path, outputs_dir: Path):
        self.folder, self.outputs = data_dir, outputs_dir
        self.folder.mkdir(parents=True, exist_ok=True)
        self.outputs.mkdir(parents=True, exist_ok=True)
        self._projects: dict[str, dict[str, Any]] = {}
        for file in self.folder.glob("*/project.json"):
            try:
                project = {"face": None} | json.loads(file.read_text("utf-8"))  # older ones have none
                project["settings"] = Settings(**project["settings"]).model_dump()
                self._projects[file.parent.name] = project
            except (OSError, ValueError, KeyError, TypeError, ValidationError) as e:
                log.warning("%s can't be read and is left out: %s", file, e)

    def list(self) -> list[dict[str, Any]]:
        return sorted(self._projects.values(), key=lambda p: p["updated"], reverse=True)

    def get(self, project_id: str) -> dict[str, Any]:
        if project_id not in self._projects:
            raise NotFound("No such project")
        return self._projects[project_id]

    def create(self, name: str, settings: Settings) -> dict[str, Any]:
        now = time.time()
        project = {"id": uuid.uuid4().hex[:12], "name": name, "created": now, "updated": now, "settings": settings.model_dump(), "seed": new_seed(),
                   "avatar": None, "face": None, "motion": None, "frames": [], "videos": []}
        self._projects[project["id"]] = project
        self.save(project)
        return project

    def path(self, project: dict[str, Any], *parts: str) -> Path:
        return self.folder.joinpath(project["id"], *parts)

    def save(self, project: dict[str, Any]) -> None:
        if project["id"] not in self._projects:
            return  # deleted in the meantime
        project["updated"] = time.time()
        file = self.path(project, "project.json")
        file.parent.mkdir(parents=True, exist_ok=True)
        part = file.with_suffix(".part")
        part.write_text(json.dumps(project), "utf-8")
        os.replace(part, file)

    def delete(self, project_id: str) -> None:
        project = self.get(project_id)
        del self._projects[project_id]
        shutil.rmtree(self.path(project), ignore_errors=True)

    # ------------------------------------------------------------------ frames and their pictures

    @staticmethod
    def frame(project: dict[str, Any], frame_id: str) -> dict[str, Any]:
        for frame in project["frames"]:
            if frame["id"] == frame_id:
                return frame
        raise NotFound("No such key frame")

    def frame_file(self, project: dict[str, Any], frame: dict[str, Any]) -> Path:
        return self.path(project, "frames", f"{frame['id']}.png")

    def picture_file(self, project: dict[str, Any], frame: dict[str, Any]) -> Path:
        return self.path(project, "pictures", f"{frame['id']}.png")

    def set_picture(self, project: dict[str, Any], frame: dict[str, Any], data: bytes, **about: Any) -> None:
        file = self.picture_file(project, frame)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        frame["picture"] = {"version": uuid.uuid4().hex[:8], **about}
        self.save(project)

    def forget_frames(self, project: dict[str, Any], frames: list[dict[str, Any]]) -> None:
        for frame in frames:
            for file in (self.frame_file(project, frame), self.picture_file(project, frame)):
                file.unlink(missing_ok=True)

    # ------------------------------------------------------------------ videos

    def add_video(self, project: dict[str, Any], data: bytes, about: dict[str, Any]) -> dict[str, Any]:
        """``about`` goes into a file next to the video, too."""
        name = re.sub(r"[^\w-]+", "-", project["name"].lower()).strip("-_")[:40] or "animation"
        stem = f"{time.strftime('%Y%m%d-%H%M%S')}-{name}-{uuid.uuid4().hex[:4]}"
        (self.outputs / f"{stem}.mp4").write_bytes(data)
        video = {"id": uuid.uuid4().hex[:8], "file": f"{stem}.mp4", "created": time.time(), **about}
        (self.outputs / f"{stem}.json").write_text(json.dumps({"project": project["name"], **about, "settings": project["settings"]}, indent=1), "utf-8")
        project["videos"].insert(0, video)
        self.save(project)
        return video

    def video(self, project: dict[str, Any], video_id: str) -> dict[str, Any]:
        for video in project["videos"]:
            if video["id"] == video_id:
                return video
        raise NotFound("No such video")

    def delete_video(self, project: dict[str, Any], video_id: str) -> None:
        video = self.video(project, video_id)
        file = self.outputs / video["file"]
        file.unlink(missing_ok=True)
        file.with_suffix(".json").unlink(missing_ok=True)
        project["videos"].remove(video)
        self.save(project)
