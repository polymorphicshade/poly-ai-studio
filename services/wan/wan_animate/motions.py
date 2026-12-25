"""The motion library: clips to move any character with."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from .video import cut, probe, thumbnail

MAX_NAME = 80


class Motions:
    """A folder for each motion: the clip, a picture of it, and what it is called."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def _at(self, motion_id: str) -> Path:
        folder = self.folder / motion_id
        if not re.fullmatch(r"[0-9a-f]{12}", motion_id) or not (folder / "motion.json").is_file():
            raise KeyError("There is no such motion")
        return folder

    def get(self, motion_id: str) -> dict:
        return json.loads((self._at(motion_id) / "motion.json").read_text(encoding="utf-8")) | {"id": motion_id}

    def list(self) -> list[dict]:
        found = []
        for file in self.folder.glob("*/motion.json"):
            try:
                found.append(self.get(file.parent.name))
            except (KeyError, ValueError, OSError):  # not one of ours, or being deleted
                continue
        return sorted(found, key=lambda m: (m["name"].casefold(), m["created"]))

    def add(self, name: str, source: Path, start: float = 0.0, seconds: float | None = None) -> dict:
        motion_id = uuid.uuid4().hex[:12]
        # It gets its name when it is complete, so a clip that can't be read leaves nothing behind.
        with tempfile.TemporaryDirectory(dir=self.folder, prefix=".") as new:
            clip = Path(new) / "video.mp4"
            cut(source, clip, start, seconds)
            info = probe(clip)
            if not info.duration:
                raise ValueError("This part of the video is empty")
            thumbnail(clip, Path(new) / "thumbnail.jpg")
            self._write(Path(new), {"name": self._name(name), "created": time.time(), **info.to_dict()})
            shutil.copytree(new, self.folder / motion_id)
        return self.get(motion_id)

    def rename(self, motion_id: str, name: str) -> dict:
        motion = self.get(motion_id) | {"name": self._name(name)}
        motion.pop("id")
        self._write(self._at(motion_id), motion)
        return self.get(motion_id)

    def delete(self, motion_id: str) -> None:
        shutil.rmtree(self._at(motion_id))

    def file(self, motion_id: str, name: str = "video.mp4") -> Path:
        return self._at(motion_id) / name

    @staticmethod
    def _name(name: str) -> str:
        name = " ".join(name.split())[:MAX_NAME]
        if not name:
            raise ValueError("The motion needs a name")
        return name

    @staticmethod
    def _write(folder: Path, data: dict) -> None:
        (folder / "motion.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
