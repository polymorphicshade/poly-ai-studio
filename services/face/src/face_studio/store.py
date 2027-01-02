"""The projects. Each has a folder with a JSON file, its videos and its faces. Finished videos go to the outputs."""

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
EMPTY = {"video": None, "faces": [], "face": None, "spot": None, "people": None, "check": None, "results": []}


class NotFound(LookupError):
    pass


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def new_seed() -> int:
    return secrets.randbelow(2**31)


class Store:
    """Projects stay in memory as they are in the files. Only the event loop's thread changes them."""

    def __init__(self, data_dir: Path, outputs_dir: Path):
        self.folder, self.outputs = data_dir, outputs_dir
        self.folder.mkdir(parents=True, exist_ok=True)
        self.outputs.mkdir(parents=True, exist_ok=True)
        self._projects: dict[str, dict[str, Any]] = {}
        for left in self.folder.glob("new-*"):  # from work that was cut off
            shutil.rmtree(left, ignore_errors=True)
        for file in self.folder.glob("*/project.json"):
            try:
                project = json.loads(json.dumps(EMPTY)) | json.loads(file.read_text("utf-8"))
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
        project = {"id": uuid.uuid4().hex[:12], "name": name, "created": now, "updated": now, "settings": settings.model_dump(), **json.loads(json.dumps(EMPTY))}
        self._projects[project["id"]] = project
        self.save(project)
        return project

    def path(self, project: dict[str, Any], *parts: str) -> Path:
        """A file of the project. Its folder is there."""
        file = self.folder.joinpath(project["id"], *parts)
        file.parent.mkdir(parents=True, exist_ok=True)
        return file

    def save(self, project: dict[str, Any]) -> None:
        if project["id"] not in self._projects:
            return  # deleted in the meantime
        project["updated"] = time.time()
        file = self.path(project, "project.json")
        part = file.with_suffix(".part")
        part.write_text(json.dumps(project), "utf-8")
        os.replace(part, file)

    def delete(self, project_id: str) -> None:
        self.get(project_id)
        del self._projects[project_id]
        shutil.rmtree(self.folder / project_id, ignore_errors=True)

    # ------------------------------------------------------------------ videos

    def video_file(self, project: dict[str, Any], version: str) -> Path:
        return self.path(project, "videos", f"{version}.mp4")

    def set_video(self, project: dict[str, Any], file: Path, name: str, info: dict[str, Any]) -> None:
        """Moves the file here. What was found in the video before is forgotten."""
        version = new_id()
        shutil.move(file, self.video_file(project, version))
        project["video"] = {"version": version, "name": name, **info}
        project["spot"] = project["people"] = project["check"] = None
        project["settings"] |= {"start": 0.0, "end": None}
        self._tidy(project)
        self.save(project)

    def _tidy(self, project: dict[str, Any]) -> None:
        """Deletes videos that are neither used nor needed to compare a result with."""
        used = {r["source"] for r in project["results"]} | {(project["video"] or {}).get("version")}
        for file in self.path(project, "videos", "x").parent.glob("*.mp4"):
            if file.stem not in used:
                file.unlink(missing_ok=True)

    # ------------------------------------------------------------------ faces

    def face_file(self, project: dict[str, Any], face_id: str) -> Path:
        return self.path(project, "faces", f"{face_id}.png")

    @staticmethod
    def face(project: dict[str, Any], face_id: str) -> dict[str, Any]:
        for face in project["faces"]:
            if face["id"] == face_id:
                return face
        raise NotFound("No such face")

    def cutout_file(self, project: dict[str, Any], face_id: str) -> Path:
        """The same picture without its background."""
        return self.path(project, "faces", f"{face_id}-cutout.png")

    def add_face(self, project: dict[str, Any], data: bytes, size: tuple[int, int], origin: str, cutout: bytes | None = None, **about: Any) -> dict[str, Any]:
        """``origin``: upload, video, made or extracted. The new one is chosen. Extracted ones are also in the outputs, and stay there."""
        face = {"id": new_id(), "width": size[0], "height": size[1], "origin": origin, "created": time.time(), **about}
        self.face_file(project, face["id"]).write_bytes(data)
        if cutout:
            self.cutout_file(project, face["id"]).write_bytes(cutout)
            face["cutout"] = True
        if origin == "extracted":
            name = re.sub(r"[^\w-]+", "-", project["name"].lower()).strip("-_")[:40] or "picture"
            face["file"] = f"{time.strftime('%Y%m%d-%H%M%S')}-{name}-face-{face['id'][:4]}.png"
            (self.outputs / face["file"]).write_bytes(cutout or data)
        project["faces"].append(face)
        project["face"] = face["id"]
        self.save(project)
        return face

    def delete_face(self, project: dict[str, Any], face_id: str) -> None:
        project["faces"].remove(self.face(project, face_id))
        self.face_file(project, face_id).unlink(missing_ok=True)
        self.cutout_file(project, face_id).unlink(missing_ok=True)
        if project["face"] == face_id:
            project["face"] = project["faces"][-1]["id"] if project["faces"] else None
        self.save(project)

    # ------------------------------------------------------------------ results

    def result_file(self, project: dict[str, Any], result: dict[str, Any]) -> Path:
        return self.outputs / result["file"] if result["kind"] == "whole" else self.path(project, "tries", result["file"])

    def new_result(self, project: dict[str, Any], kind: str, about: dict[str, Any]) -> dict[str, Any]:
        """``kind``: whole ones go to the outputs, with their settings next to them. A try stays with the project.
        Put the video at ``result_file`` before you add it."""
        result = {"id": new_id(), "kind": kind, "created": time.time(), **about}
        if kind == "whole":
            name = re.sub(r"[^\w-]+", "-", project["name"].lower()).strip("-_")[:40] or "video"
            result["file"] = f"{time.strftime('%Y%m%d-%H%M%S')}-{name}-{result['id'][:4]}.mp4"
        else:
            result["file"] = f"{result['id']}.mp4"
        return result

    def add_result(self, project: dict[str, Any], result: dict[str, Any]) -> None:
        if result["kind"] == "whole":
            about = {k: v for k, v in result.items() if k not in ("id", "kind", "file", "source")}
            self.result_file(project, result).with_suffix(".json").write_text(json.dumps({"project": project["name"], **about}, indent=1), "utf-8")
        project["results"].insert(0, result)
        self.save(project)

    @staticmethod
    def result(project: dict[str, Any], result_id: str) -> dict[str, Any]:
        for result in project["results"]:
            if result["id"] == result_id:
                return result
        raise NotFound("No such result")

    def delete_result(self, project: dict[str, Any], result_id: str) -> None:
        result = self.result(project, result_id)
        file = self.result_file(project, result)
        file.unlink(missing_ok=True)
        file.with_suffix(".json").unlink(missing_ok=True)
        project["results"].remove(result)
        self._tidy(project)
        self.save(project)
