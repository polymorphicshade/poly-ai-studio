"""Sound and videos in, videos out, with FFmpeg."""

from __future__ import annotations

import re
import subprocess
import tempfile
from collections.abc import Iterable, Iterator
from functools import cache
from pathlib import Path

import numpy as np
from PIL import Image

from .engine import FPS, RATE

MOST_SECONDS, SHORTEST = 300, 0.5   # of a video whose face is to speak
LARGEST = 1920
# All videos are written and read the same way. Without this, players guess how the colours are meant, by the size of the video.
_COLOURS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@cache
def ffmpeg() -> str:
    from imageio_ffmpeg import get_ffmpeg_exe

    return get_ffmpeg_exe()


def _command(*args: object) -> list[str]:
    return [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *map(str, args)]


def _reason(stderr: bytes) -> str:
    return stderr.decode("utf-8", "replace").strip()[-300:]


def listen(file: Path) -> np.ndarray:
    """A recording in any format, as the model hears it."""
    done = subprocess.run(_command("-i", file, "-map", "0:a:0", "-f", "f32le", "-ac", 1, "-ar", RATE, "-"), capture_output=True, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    if done.returncode or not done.stdout:
        raise ValueError(f"This recording can't be read: {_reason(done.stderr) or 'there is no sound in it'}")
    return np.frombuffer(done.stdout, np.float32)


def take(source: Path, target: Path) -> tuple[Image.Image, float]:
    """Keeps a video in the size and with the frames per second that are used here, without its sound. Returns its first frame, and the seconds."""
    done = subprocess.run(
        _command("-i", source, "-map", "0:v:0", "-t", MOST_SECONDS, "-vf",
                 f"fps={FPS},scale=w='min({LARGEST},iw)':h='min({LARGEST},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
                 ":out_color_matrix=bt709:out_range=tv,setsar=1",
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", 12, "-g", FPS, "-pix_fmt", "yuv420p", *_COLOURS, "-movflags", "+faststart", target),
        capture_output=True, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    if done.returncode or not target.is_file():
        raise ValueError(f"This video can't be read: {_reason(done.stderr) or 'there are no pictures in it'}")
    first = target.with_suffix(".png")
    done = subprocess.run(_command("-i", target, "-vf", "scale=in_color_matrix=bt709:in_range=tv", "-frames:v", 1, first), capture_output=True,
                          stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    if done.returncode or not first.is_file():
        raise ValueError("This video can't be read: there are no pictures in it")
    about = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(target)], capture_output=True, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW).stderr
    length = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", about)
    seconds = int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3]) if length else 0.0
    if seconds < SHORTEST:
        raise ValueError("This video is too short. It needs at least half a second, and better five or more")
    with Image.open(first) as image:
        return image.convert("RGB"), round(seconds, 2)


def frames(file: Path, size: tuple[int, int], start: int = 0, count: int | None = None) -> Iterator[np.ndarray]:
    """The frames of a video that was written here, one by one: height, width, red green blue. ``start``: the number of the first."""
    width, height = size
    length = width * height * 3
    # A little before the frame, because times are rounded.
    process = subprocess.Popen(_command(*(["-ss", f"{start / FPS - 0.01:.3f}"] if start else []), "-i", file, "-an", "-vf", "scale=in_color_matrix=bt709:in_range=tv",
                                        *(["-frames:v", count] if count else []), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"),
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    any_there = False
    try:
        while len(data := process.stdout.read(length)) == length:
            any_there = True
            yield np.frombuffer(data, np.uint8).reshape(height, width, 3)
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
        process.wait()
    if not any_there:
        raise RuntimeError("The video of this face can't be read. Add it again")


class Recorder:
    """Writes a video while its frames are being made.

    ``live`` can be read from its beginning while it grows, and browsers play it. ``finish`` makes the file to keep out of it, in which
    they can also jump around."""

    def __init__(self, live: Path, sound: Path | None, size: tuple[int, int], crf: int = 16):
        self.live = live
        audio = ["-map", "0:v", "-map", "1:a:0", "-c:a", "aac", "-b:a", "160k"] if sound else []
        self._errors = tempfile.TemporaryFile()
        self._process = subprocess.Popen(
            _command("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", FPS, "-i", "pipe:0", *(["-i", sound] if sound else []), *audio,
                     "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-tune", "zerolatency", "-g", FPS,
                     "-pix_fmt", "yuv420p", *_COLOURS,
                     # In pieces of half a second, each of which is written as soon as it is there.
                     "-movflags", "+empty_moov+default_base_moof", "-frag_duration", 500_000, "-flush_packets", 1, "-f", "mp4", live),
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._errors, creationflags=_NO_WINDOW)

    def write(self, frames: Iterable[np.ndarray]) -> None:
        try:
            for frame in frames:
                self._process.stdin.write(np.ascontiguousarray(frame).tobytes())
            self._process.stdin.flush()
        except OSError as e:
            self._process.wait()
            raise RuntimeError(f"The video can't be written: {self._said() or e}") from e

    def _said(self) -> str:
        self._errors.seek(0)
        return _reason(self._errors.read())

    def finish(self, target: Path) -> None:
        self._process.stdin.close()
        if self._process.wait():
            raise RuntimeError(f"The video can't be written: {self._said()}")
        self._errors.close()
        # Nobody finds a file that is only half there.
        part = target.with_name(f".{target.stem}.part.mp4")
        done = subprocess.run(_command("-i", self.live, "-c", "copy", "-movflags", "+faststart", part), capture_output=True, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        if done.returncode:
            part.unlink(missing_ok=True)
            raise RuntimeError(f"The video can't be written: {_reason(done.stderr)}")
        part.replace(target)

    def abandon(self) -> None:
        """Ends it if ``finish`` wasn't reached."""
        if self._process.poll() is None:
            self._process.kill()
            self._process.wait()
        if not self._process.stdin.closed:
            try:
                self._process.stdin.close()
            except OSError:
                pass
        self._errors.close()
