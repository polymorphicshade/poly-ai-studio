"""Sound in, video out, with FFmpeg."""

from __future__ import annotations

import subprocess
import tempfile
from functools import cache
from pathlib import Path

import numpy as np

from .engine import FPS, RATE, SIDE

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


class Recorder:
    """Writes a video while its frames are being made.

    ``live`` can be read from its beginning while it grows, and browsers play it. ``finish`` makes the file to keep out of it, in which
    they can also jump around."""

    def __init__(self, live: Path, sound: Path | None):
        self.live = live
        audio = ["-map", "0:v", "-map", "1:a:0", "-c:a", "aac", "-b:a", "160k"] if sound else []
        self._errors = tempfile.TemporaryFile()
        self._process = subprocess.Popen(
            _command("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{SIDE}x{SIDE}", "-r", FPS, "-i", "pipe:0", *(["-i", sound] if sound else []), *audio,
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", 16, "-tune", "zerolatency", "-g", FPS, "-pix_fmt", "yuv420p",
                     # In pieces of half a second, each of which is written as soon as it is there.
                     "-movflags", "+empty_moov+default_base_moof", "-frag_duration", 500_000, "-flush_packets", 1, "-f", "mp4", live),
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._errors, creationflags=_NO_WINDOW)

    def write(self, frames: np.ndarray) -> None:
        try:
            self._process.stdin.write(np.ascontiguousarray(frames).tobytes())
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
