"""Taking videos apart with FFmpeg."""

from __future__ import annotations

import re
import subprocess
from functools import cache
from pathlib import Path

MAX_THUMBNAILS = 120
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@cache
def ffmpeg() -> str:
    from imageio_ffmpeg import get_ffmpeg_exe

    return get_ffmpeg_exe()


def _run(*args: object) -> None:
    done = subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *map(str, args)], capture_output=True, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    if done.returncode:
        raise ValueError(f"This video can't be read: {done.stderr.decode('utf-8', 'replace').strip()[-300:]}")


def probe(path: Path) -> dict:
    """Width and height as it is shown, frames per second, and the length in seconds."""
    done = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=_NO_WINDOW)
    text = done.stderr.decode("utf-8", "replace")
    stream = re.search(r"Stream #\d+:\d+.*?: Video: (.*)", text)
    size = re.search(r"[ ,](\d{1,5})x(\d{1,5})[\s,\[]", stream[1] + " ") if stream else None
    length = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    if not size or not length:
        raise ValueError("This file has no video that can be read")
    rate = re.search(r"([\d.]+) fps", stream[1])
    return {"width": int(size[1]), "height": int(size[2]), "fps": float(rate[1]) if rate else 25.0,
            "duration": round(int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3]), 3)}


def take(source: Path, target: Path, start: float = 0, seconds: float | None = None) -> dict:
    """Keeps a video, or a part of it, in a form that every browser plays and can jump around in. Without sound, which isn't used."""
    if start >= probe(source)["duration"]:
        raise ValueError("The video ends before the part that you chose")
    _run("-ss", start, "-i", source, *(["-t", seconds] if seconds else []), "-an", "-vf", "scale='min(1920,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease,pad=ceil(iw/2)*2:ceil(ih/2)*2",
         "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-g", "12", "-pix_fmt", "yuv420p", "-movflags", "+faststart", target)
    return probe(target)


def thumbnails(video: Path, folder: Path, info: dict) -> list[float]:
    """Small pictures over the whole length, to choose from: every frame of a short video, fewer of a long one. Returns their times."""
    folder.mkdir(parents=True, exist_ok=True)
    fps = min(info["fps"], MAX_THUMBNAILS / max(info["duration"], 0.001))
    _run("-i", video, "-vf", f"fps={fps:.6f}:round=down,scale=-2:160", "-frames:v", MAX_THUMBNAILS, "-q:v", 5, folder / "%d.jpg")
    count = len(list(folder.glob("*.jpg")))
    return [round(min(i / fps, last_time(info)), 3) for i in range(count)]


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
