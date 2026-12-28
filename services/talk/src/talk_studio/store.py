"""The faces, each in a folder with its picture, and the finished clips, which are in the outputs."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from PIL import Image

from .pictures import Square

log = logging.getLogger("uvicorn.error")
OVER = ("done", "error", "cancelled")


class NotFound(LookupError):
    pass


@dataclass
class Clip:
    id: str
    face: str                               # its id
    kind: str                               # speech, or idle: the loop of a face that only looks
    quality: str
    seed: int
    name: str = ""                          # the face's, which is still there when the face isn't
    text: str = ""
    how: dict[str, Any] = field(default_factory=dict)  # the manner in which the text is said
    voice: Optional[dict[str, Any]] = None  # null: it is a video without sound, or with a recording of yours
    silent: bool = False
    status: str = "queued"                  # queued, running, done, error, cancelled
    message: str = "Queued"
    step: int = 0                           # seconds
    total: int = 0
    error: Optional[str] = None
    created: float = field(default_factory=time.time)
    started: Optional[float] = None
    finished: Optional[float] = None
    seconds: Optional[float] = None
    file: str = ""                          # in the outputs

    @property
    def over(self) -> bool:
        return self.status in OVER


def new_seed() -> int:
    return secrets.randbelow(2**31)


def _write(file: Path, data: Any) -> None:
    part = file.with_suffix(".part")
    part.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(part, file)


class Store:
    """All of it stays in memory as it is in the files. Only the event loop's thread changes it."""

    def __init__(self, data_dir: Path, outputs_dir: Path):
        self.folder, self.outputs = data_dir, outputs_dir
        self.folder.mkdir(parents=True, exist_ok=True)
        self.outputs.mkdir(parents=True, exist_ok=True)
        self._faces: dict[str, dict[str, Any]] = {}
        self.clips: dict[str, Clip] = {}
        for file in self.folder.glob("*/face.json"):
            try:
                face = json.loads(file.read_text("utf-8"))
                Square(**face["square"])
                self._faces[file.parent.name] = {"voice": None, "quality": "best", "idle": None} | face
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.warning("%s can't be read and is left out: %s", file, e)
        for file in self.outputs.glob("*.json"):
            try:
                clip = Clip(**json.loads(file.read_text("utf-8")))
                if clip.over and self.video(clip).is_file():
                    self.clips[clip.id] = clip
            except (OSError, ValueError, TypeError) as e:
                log.warning("%s can't be read and is left out: %s", file, e)

    # ------------------------------------------------------------------ faces

    def faces(self) -> list[dict[str, Any]]:
        return sorted(self._faces.values(), key=lambda f: f["created"], reverse=True)

    def face(self, face_id: str) -> dict[str, Any]:
        if face_id not in self._faces:
            raise NotFound("No such face")
        return self._faces[face_id]

    def path(self, face: dict[str, Any], name: str) -> Path:
        return self.folder / face["id"] / name

    def add(self, name: str, image: Image.Image, square: Square, found: bool) -> dict[str, Any]:
        face = {"id": uuid.uuid4().hex[:12], "name": name, "created": time.time(), "voice": None, "quality": "best", "idle": None}
        (self.folder / face["id"]).mkdir()
        self.set_picture(face, image, square, found)
        self._faces[face["id"]] = face
        return face

    def set_picture(self, face: dict[str, Any], image: Image.Image, square: Square, found: bool) -> None:
        """``found``: the square is around a face, and not only where one usually is."""
        part = self.path(face, "picture.part")
        image.save(part, "PNG")
        part.replace(self.path(face, "picture.png"))
        face |= {"width": image.width, "height": image.height, "found": found, "picture": uuid.uuid4().hex[:8]}
        self.set_square(face, square)

    def set_square(self, face: dict[str, Any], square: Square) -> None:
        """Its idle loop goes, because it shows the old one."""
        square = square.inside(face["width"], face["height"])
        face["square"], face["version"] = square.model_dump(), uuid.uuid4().hex[:8]
        self.set_idle(face, None)

    def set_idle(self, face: dict[str, Any], version: Optional[str]) -> None:
        face["idle"] = version
        if version is None:
            self.path(face, "idle.mp4").unlink(missing_ok=True)
        self.save(face)

    def save(self, face: dict[str, Any]) -> None:
        if self.path(face, "x").parent.is_dir():  # else it was deleted in the meantime
            _write(self.path(face, "face.json"), face)

    def delete(self, face_id: str) -> None:
        """Its clips stay."""
        face = self.face(face_id)
        del self._faces[face_id]
        shutil.rmtree(self.folder / face["id"], ignore_errors=True)

    # ------------------------------------------------------------------ clips

    def video(self, clip: Clip) -> Path:
        return self.outputs / clip.file if clip.kind == "speech" else self.folder / clip.face / "idle.mp4"

    def name_file(self, clip: Clip) -> None:
        name = re.sub(r"[^\w-]+", "-", clip.name.lower()).strip("-_")[:40] or "face"
        clip.file = f"{time.strftime('%Y%m%d-%H%M%S')}-{name}-{clip.id[:4]}.mp4"

    def keep(self, clip: Clip) -> None:
        """A finished clip is described by a file next to it. Idle loops belong to their face."""
        if clip.kind == "speech":
            _write((self.outputs / clip.file).with_suffix(".json"), asdict(clip))

    def clip(self, clip_id: str) -> Clip:
        if clip_id not in self.clips:
            raise NotFound("No such clip")
        return self.clips[clip_id]

    def shown(self, face_id: Optional[str] = None) -> list[Clip]:
        """The clips, newest first, without those whose video was deleted in the file manager."""
        for clip in list(self.clips.values()):
            if clip.status == "done" and not self.video(clip).is_file():
                self.forget(clip)
        return sorted((c for c in self.clips.values() if c.kind == "speech" and face_id in (None, c.face)), key=lambda c: c.created, reverse=True)

    def forget(self, clip: Clip) -> None:
        self.clips.pop(clip.id, None)
        if clip.kind == "speech" and clip.file:
            file = self.outputs / clip.file
            file.unlink(missing_ok=True)
            file.with_suffix(".json").unlink(missing_ok=True)
