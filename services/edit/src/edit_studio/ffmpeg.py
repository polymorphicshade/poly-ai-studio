"""Running FFmpeg, and what it says about files."""

from __future__ import annotations

import re
import subprocess
import tempfile
from collections.abc import Callable
from functools import cache
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Stopped(Exception):
    """The work was cancelled."""


@cache
def ffmpeg() -> str:
    from imageio_ffmpeg import get_ffmpeg_exe

    return get_ffmpeg_exe()


def run(*args: object, what: str = "This file can't be read", on_frame: Callable[[int], None] | None = None, stopped: Callable[[], bool] = lambda: False) -> None:
    """``on_frame`` hears how many frames are done, about twice a second. ``stopped`` is asked just as often."""
    command = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y", *map(str, args)]
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        try:
            for line in process.stdout:
                if stopped():
                    raise Stopped
                if on_frame and line.startswith(b"frame="):
                    on_frame(int(line[6:].strip() or 0))
            code = process.wait()
        finally:
            process.stdout.close()
            if process.poll() is None:
                process.kill()
                process.wait()
        if code:
            errors.seek(0)
            raise ValueError(f"{what}: {errors.read().decode('utf-8', 'replace').strip()[-400:]}")


def about(path: Path) -> str:
    done = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=NO_WINDOW)
    return done.stderr.decode("utf-8", "replace")


def _length(text: str) -> float:
    found = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    return round(int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3]), 3) if found else 0.0


def _matrix(stream: str, height: int) -> str:
    """How the colours of a video are to be read. Many files don't say it. Then it goes by the size, as in browsers."""
    known = {"bt709": "bt709", "smpte170m": "bt601", "bt470bg": "bt601", "bt2020nc": "bt2020", "bt2020c": "bt2020"}
    inside = re.search(r"yuv\w+\(([^)]*)\)", stream)
    for word in inside[1].split(", ") if inside else ():
        if found := known.get(word.split("/")[0]):
            return found
    return "bt709" if height >= 720 else "bt601"


def probe(path: Path) -> dict:
    """Width and height, frames per second, the length in seconds, how to read the colours, and whether there is sound."""
    text = about(path)
    stream = re.search(r"Stream #\d+:\d+.*?: Video: (.*)", text)
    size = re.search(r"[ ,](\d{1,5})x(\d{1,5})[\s,\[]", stream[1] + " ") if stream else None
    if not size:
        raise ValueError("This file has no video that can be read")
    rate = re.search(r"([\d.]+) fps", stream[1])
    return {"width": int(size[1]), "height": int(size[2]), "fps": float(rate[1]) if rate and float(rate[1]) > 0 else 25.0, "duration": _length(text),
            "matrix": _matrix(stream[1], int(size[2])), "audio": ": Audio: " in text}


def probe_sound(path: Path) -> dict:
    text = about(path)
    if ": Audio: " not in text:
        raise ValueError("This file has no sound that can be read")
    return {"duration": _length(text), "audio": True}
