"""The videos made so far, on disk: what the Outputs page and GET /api/outputs show.

An output's ID is ``output:`` and its path in the outputs folder. It works wherever the API takes a job's ID as a source.
"""

from __future__ import annotations

import io
import json
import os
import re
from pathlib import Path

import cv2
from PIL import Image

PREFIX = "output:"
VIDEOS = (".mp4", ".webm", ".gif")
_GENERATED = re.compile(r"^(\d{6}_\d{6}_\d{3}_\d{1,4})_(\d+|plot|combined(?:_v1)?)\.mp4$")
PROCESSED = ("postprocessed_output/saved_videos", "postprocessed_output/frames/reassembled_videos")


class Outputs:
    def __init__(self, settings):
        self.settings = settings

    @property
    def root(self) -> Path:
        return Path(self.settings.get("output_dir")).resolve()

    def files(self, unfinished=()) -> list[tuple[Path, str]]:
        """(path, kind), newest first. ``unfinished``: output IDs whose videos are still being made."""
        found, generated = [], {}
        for file in self.root.glob("*"):
            if file.suffix.lower() not in VIDEOS or not file.is_file():
                continue
            match = _GENERATED.match(file.name)
            if not match:
                found.append((file, "other"))
            elif match[1] not in unfinished:
                generated.setdefault(match[1], {})[match[2]] = file
        for versions in generated.values():
            # Without clean-up there is a video for every step of the way: the longest one is the result.
            if steps := [v for v in versions if v.isdigit()]:
                found.append((versions[max(steps, key=int)], "generated"))
            if joined := versions.get("combined") or versions.get("combined_v1"):
                found.append((joined, "extended"))
            if "plot" in versions:
                found.append((versions["plot"], "plot"))
        for folder in PROCESSED:
            found += [(f, "processed") for f in (self.root / folder).rglob("*") if f.suffix.lower() in VIDEOS and f.is_file()]

        def changed(item) -> float:
            try:
                return item[0].stat().st_mtime
            except OSError:  # it was deleted just now
                return 0
        return sorted(found, key=changed, reverse=True)

    def id_of(self, path: Path) -> str:
        return PREFIX + path.resolve().relative_to(self.root).as_posix()

    def path_of(self, output: str) -> Path | None:
        """The video an ID (or the part after ``output:``) names, or None if there is none."""
        path = (self.root / output.removeprefix(PREFIX)).resolve()
        ok = path.is_relative_to(self.root) and path.suffix.lower() in VIDEOS and path.is_file()
        return path if ok else None

    def metadata_file(self, path: Path) -> Path | None:
        match = _GENERATED.match(path.name)
        file = Path(self.settings.get("metadata_dir")) / f"{match[1]}.json" if match else None
        return file if file and file.is_file() else None

    def metadata(self, path: Path) -> dict:
        file = self.metadata_file(path)
        try:
            data = json.loads(file.read_text(encoding="utf-8")) if file else {}
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}


def thumbnail(path: str | os.PathLike, width: int = 360) -> bytes:
    """A frame from the middle of a video, as a small JPEG. ValueError if it has none."""
    capture = cv2.VideoCapture(str(path))
    try:
        capture.set(cv2.CAP_PROP_POS_FRAMES, int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0) // 2)
        ok, frame = capture.read()
        if not ok:
            capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = capture.read()
        if not ok:
            raise ValueError("The video has no frames")
    finally:
        capture.release()
    return small(Image.fromarray(frame[:, :, ::-1]), width)


def small(image: Image.Image, width: int) -> bytes:
    image = image.convert("RGB")
    image.thumbnail((width, width))
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=85)
    return out.getvalue()


def read_metadata(data: bytes) -> dict:
    """The metadata in a JSON file, or in the start image (PNG) next to a video. ValueError if there is none."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            found = {k: v for k, v in image.info.items() if isinstance(v, str)}
        texts = ("prompt", "negative_prompt", "model_type", "latent_type", "cache_type")
        values = {k: v for k, v in found.items() if k in texts}
        for key, value in found.items():
            if key in texts or value == "None":
                continue
            try:
                values[key] = {"True": True, "False": False}[value] if value in ("True", "False") else float(value)
            except ValueError:
                values[key] = value
    else:
        try:
            values = json.loads(data.decode("utf-8-sig"))
        except ValueError:
            raise ValueError("This is neither a JSON file nor a PNG picture")
    if not isinstance(values, dict) or "prompt" not in values:
        raise ValueError("There are no video settings in this file")
    return values
