"""Taking videos in, and pictures out of them, with FFmpeg."""

from __future__ import annotations

import re
import subprocess
from functools import cache
from pathlib import Path

from PIL import Image

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@cache
def ffmpeg() -> str:
    from imageio_ffmpeg import get_ffmpeg_exe

    return get_ffmpeg_exe()


def _run(*args: object) -> None:
    done = subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *map(str, args)], capture_output=True, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    if done.returncode:
        raise ValueError(f"This video can't be read: {done.stderr.decode('utf-8', 'replace').strip()[-300:]}")


def _about(path: Path) -> str:
    done = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=_NO_WINDOW)
    return done.stderr.decode("utf-8", "replace")


def probe(path: Path) -> dict:
    """Width and height, frames per second, the length in seconds, and whether there is sound."""
    text = _about(path)
    stream = re.search(r"Stream #\d+:\d+.*?: Video: (.*)", text)
    size = re.search(r"[ ,](\d{1,5})x(\d{1,5})[\s,\[]", stream[1] + " ") if stream else None
    length = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    if not size or not length:
        raise ValueError("This file has no video that can be read")
    rate = re.search(r"([\d.]+) fps", stream[1])
    return {"width": int(size[1]), "height": int(size[2]), "fps": float(rate[1]) if rate else 25.0,
            "duration": round(int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3]), 3), "audio": ": Audio: " in text}


def _plays(path: Path) -> bool:
    """Whether every browser shows the video as it is, once it is in an MP4 file."""
    text = _about(path)
    audio = re.search(r"Audio: (\w+)", text)
    # Turned videos are made upright, so that places in the picture are the same for everyone.
    return bool(re.search(r"Video: h264[^\n]*yuv420p[ ,(]", text)) and (not audio or audio[1] in ("aac", "mp3")) and "rotation of" not in text


def take(source: Path, target: Path) -> dict:
    """Keeps a video, with its sound: as it is if browsers can play it, and otherwise so that no difference can be seen."""
    probe(source)
    if _plays(source):
        how = ["-c", "copy"]
    else:
        how = ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"]
    _run("-i", source, "-map", "0:v:0", "-map", "0:a:0?", *how, "-movflags", "+faststart", target)
    return probe(target)


def last_time(info: dict) -> float:
    """When the last frame starts."""
    return max(0.0, round(info["duration"] - 1 / info["fps"], 3))


def frame(video: Path, time: float, target: Path) -> None:
    """The picture at a time, in full size. Past the end, the last one."""
    for at in (time, max(0.0, time - 0.05), max(0.0, time - 0.2)):  # times at the end are not exact
        _run("-ss", f"{at:.3f}", "-i", video, "-frames:v", 1, target)
        if target.is_file() and target.stat().st_size:
            return
    raise ValueError(f"The video has no frame at {time:.2f} s")


def head(picture: Path, box: list[float], room: float = 0.2) -> Image.Image:
    """The head out of a frame. ``box``: left, top, right and bottom, as shares."""
    return head_and_place(picture, box, room)[0]


def head_and_place(picture: Path, box: list[float], room: float = 0.2) -> tuple[Image.Image, list[float]]:
    """Also where the box is in what was cut out, in pixels."""
    image = Image.open(picture).convert("RGB")
    left, top, right, bottom = (v * image.size[i % 2] for i, v in enumerate(box))
    side = max(right - left, bottom - top) * (1 + 2 * room)
    x, y = (left + right - side) / 2, (top + bottom - side) / 2
    place = round(max(0, x)), round(max(0, y)), round(min(image.width, x + side)), round(min(image.height, y + side))
    found = image.crop(place)
    if min(found.size) < 16:
        raise ValueError("This face is too small")
    return found, [max(0, left - place[0]), max(0, top - place[1]), min(found.width, right - place[0]), min(found.height, bottom - place[1])]
