"""Reading and writing videos with FFmpeg. Frames go through pipes one by one, so a long video needs no more memory than a short one."""

from __future__ import annotations

import math
import re
import subprocess
import tempfile
import zipfile
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from functools import cache
from pathlib import Path

from PIL import Image

# "png" is an animated one, "sheet" one picture with all frames in rows, "zip" a picture for every frame.
FORMATS = {"mp4": "video/mp4", "webm": "video/webm", "gif": "image/gif", "png": "image/png", "sheet": "image/png", "zip": "application/zip"}
SHEET_FRAMES = 400  # they are in memory together, and nobody wants a larger picture
QUALITIES = ("high", "medium", "small")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@cache
def ffmpeg() -> str:
    from imageio_ffmpeg import get_ffmpeg_exe

    return get_ffmpeg_exe()


@dataclass
class VideoInfo:
    width: int
    height: int
    fps: float
    duration: float
    audio: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _run(args: list[str], what: str) -> None:
    done = subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    if done.returncode:
        raise ValueError(f"{what}: {done.stderr.decode('utf-8', 'replace').strip()[-500:]}")


def probe(path: str | Path) -> VideoInfo:
    """Size (as it is shown), frame rate and length."""
    done = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=_NO_WINDOW)
    text = done.stderr.decode("utf-8", "replace")
    stream = re.search(r"Stream #\d+:\d+.*?: Video: (.*)", text)
    size = re.search(r"[ ,](\d{1,5})x(\d{1,5})[\s,\[]", stream[1] + " ") if stream else None
    if not stream or not size:
        raise ValueError("This file has no video that can be read")
    width, height = int(size[1]), int(size[2])
    rate = re.search(r"([\d.]+) fps", stream[1]) or re.search(r"([\d.]+) tbr", stream[1])
    turned = re.search(r"rotation of (-?[\d.]+) degrees", text)
    if turned and round(abs(float(turned[1]))) % 180 == 90:
        width, height = height, width
    length = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    duration = int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3]) if length else 0.0
    return VideoInfo(width, height, float(rate[1]) if rate and float(rate[1]) > 0 else 25.0, duration, bool(re.search(r"Stream #\d+:\d+.*?: Audio:", text)))


def read_frames(path: str | Path, fps: float | None = None, size: tuple[int, int] | None = None, start: float = 0.0, max_frames: int | None = None, alpha: bool = False) -> Iterator[Image.Image]:
    """The frames as RGB pictures (RGBA with ``alpha``), one at a time, at ``fps``. With ``size`` they fill it, and what is over is cut off evenly."""
    if size is None:
        info = probe(path)
        size = info.width, info.height
    w, h = size
    mode, depth = ("RGBA", 4) if alpha else ("RGB", 3)
    filters = ([f"fps={fps:g}"] if fps else []) + [f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos", f"crop={w}:{h}"]
    args = [ffmpeg(), "-hide_banner", "-loglevel", "error", *(["-ss", f"{start:.3f}"] if start else []), "-i", str(path), "-vf", ",".join(filters)]
    args += [*(["-frames:v", str(int(max_frames))] if max_frames else []), "-an", "-f", "rawvideo", "-pix_fmt", mode.lower() if alpha else "rgb24", "-"]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        count = 0
        try:
            while len(data := proc.stdout.read(w * h * depth)) == w * h * depth:
                count += 1
                yield Image.frombytes(mode, (w, h), data)
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        if not count:
            err.seek(0)
            raise ValueError(f"This part of the video has no frames. {err.read().decode('utf-8', 'replace').strip()[-300:]}".strip())


class VideoWriter:
    """Encodes frames as they arrive. ``audio`` is (file, start in seconds): its sound goes into the video.

    ``alpha`` keeps their transparency, without any loss. That needs an .mkv, which is to be converted: browsers don't play it."""

    def __init__(self, path: str | Path, fps: float, audio: tuple[str | Path, float] | None = None, crf: int = 14, alpha: bool = False):
        self.path, self.fps, self.audio, self.crf, self.alpha = Path(path), fps, audio, crf, alpha
        self.size: tuple[int, int] | None = None
        self.frames = 0
        self._proc: subprocess.Popen | None = None
        self._err = None

    def _start(self, size: tuple[int, int]) -> None:
        self.size = size
        self._err = tempfile.TemporaryFile()
        args = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba" if self.alpha else "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", f"{self.fps:g}", "-i", "-"]
        if self.audio:
            args += ["-ss", f"{self.audio[1]:.3f}", "-i", str(self.audio[0]), "-map", "0:v:0", "-map", "1:a:0?", "-af", "apad", "-c:a", "aac", "-b:a", "192k", "-shortest"]
        if self.alpha:
            args += ["-c:v", "ffv1", "-pix_fmt", "bgra", str(self.path)]
        else:
            args += ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-preset", "fast", "-crf", str(self.crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(self.path)]
        self._proc = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=self._err, creationflags=_NO_WINDOW)

    def write(self, frame: Image.Image) -> None:
        if self._proc is None:
            self._start(frame.size)
        try:
            self._proc.stdin.write(frame.convert("RGBA" if self.alpha else "RGB").tobytes())
        except OSError as e:
            self._proc.wait()
            raise RuntimeError(f"The video could not be saved: {self._error()}") from e
        self.frames += 1

    def _error(self) -> str:
        self._err.seek(0)
        return self._err.read().decode("utf-8", "replace").strip()[-500:]

    def close(self) -> None:
        if self._proc is None:
            raise ValueError("The video has no frames")
        self._proc.stdin.close()
        code, error = self._proc.wait(), self._error()
        self._err.close()
        if code:
            raise RuntimeError(f"The video could not be saved: {error}")

    def __enter__(self) -> VideoWriter:
        return self

    def __exit__(self, kind, exc, tb) -> None:
        if kind is None:
            self.close()
        elif self._proc is not None:
            self._proc.kill()
            try:
                self._proc.stdin.close()
            except OSError:
                pass
            self._proc.wait()
            self._err.close()


def cut(source: str | Path, target: str | Path, start: float = 0.0, seconds: float | None = None) -> None:
    """A part of a video as an MP4 that every browser plays, with its sound."""
    _run([*(["-ss", f"{start:.3f}"] if start else []), "-i", str(source), *(["-t", f"{seconds:.3f}"] if seconds else []),
          "-map", "0:v:0", "-map", "0:a:0?", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
          "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(target)], "This video can't be used")


def thumbnail(source: str | Path, target: str | Path, height: int = 240) -> None:
    _run(["-i", str(source), "-vf", f"thumbnail=30,scale=-2:{height}", "-frames:v", "1", str(target)], "This video has no picture")


def sheet(frames: list[Image.Image], columns: int | None = None) -> Image.Image:
    """All frames in one picture, in rows from the top left. As a sprite sheet, or to see a movement at a glance."""
    columns = min(len(frames), columns or math.ceil(math.sqrt(len(frames))))
    w, h = frames[0].size
    out = Image.new(frames[0].mode, (w * columns, h * math.ceil(len(frames) / columns)))
    for i, frame in enumerate(frames):
        out.paste(frame, (i % columns * w, i // columns * h))
    return out


def _as_pictures(source: str | Path, target: str | Path, fmt: str, fps: float | None, width: int | None, alpha: bool) -> None:
    from .preview import animated

    info = probe(source)

    def frames() -> Iterator[Image.Image]:
        for frame in read_frames(source, fps, (info.width, info.height), alpha=alpha):
            yield frame.resize((width, max(1, round(info.height * width / info.width))), Image.Resampling.LANCZOS) if width else frame

    if fmt == "zip":
        with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as archive:
            for i, frame in enumerate(frames()):
                with archive.open(f"{i:04}.png", "w") as file:
                    frame.save(file, "PNG")
        return
    if fmt == "mp4":  # it can't be transparent
        with VideoWriter(target, fps or info.fps, crf=17) as writer:
            for frame in frames():
                writer.write(Image.alpha_composite(Image.new("RGBA", frame.size, "white"), frame))
        return
    pictures = []
    for frame in frames():
        pictures.append(frame)
        if len(pictures) > SHEET_FRAMES:
            raise ValueError(f"This video has more than {SHEET_FRAMES} frames. Choose a lower frame rate")
    if fmt == "sheet":
        sheet(pictures).save(target, "PNG")
    else:
        Path(target).write_bytes(animated(pictures, fps or info.fps))


def export(source: str | Path, target: str | Path, fmt: str, fps: float | None = None, width: int | None = None, quality: str = "high", alpha: bool = False) -> None:
    """Another format, frame rate or size. ``alpha``: the source is transparent, and every format but MP4 stays so."""
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {', '.join(FORMATS)}")
    if quality not in QUALITIES:
        raise ValueError(f"quality must be one of {', '.join(QUALITIES)}")
    if fmt in ("png", "sheet", "zip") or (alpha and fmt == "mp4"):
        return _as_pictures(source, target, fmt, fps, width, alpha)
    level = QUALITIES.index(quality)
    chain = ([f"fps={fps:g}"] if fps else []) + ([f"scale={int(width)}:-2:flags=lanczos"] if width else [])
    if fmt == "gif":
        # What moves away from a transparent place must not stay there, so then every frame is stored completely.
        see_through = (":reserve_transparent=1", ":alpha_threshold=128") if alpha else ("", ":diff_mode=rectangle")
        filters = f"[0:v]{','.join(chain or ['null'])},split[a][b];[a]palettegen=max_colors={(256, 192, 96)[level]}:stats_mode=diff{see_through[0]}[p];[b][p]paletteuse=dither=bayer:bayer_scale=4{see_through[1]}"
        args = ["-an", "-filter_complex", filters, *(["-gifflags", "-offsetting-transdiff"] if alpha else []), "-loop", "0"]
    else:
        args = ["-vf", ",".join([*chain, f"pad=ceil(iw/2)*2:ceil(ih/2)*2{':color=black@0' if alpha else ''}"]), "-pix_fmt", "yuva420p" if alpha else "yuv420p"]
        if fmt == "mp4":
            args += ["-c:v", "libx264", "-crf", str((17, 22, 28)[level]), "-c:a", "aac", "-movflags", "+faststart"]
        else:
            args += ["-c:v", "libvpx-vp9", "-crf", str((24, 32, 40)[level]), "-b:v", "0", "-row-mt", "1", "-deadline", "good", "-cpu-used", "4", *(["-auto-alt-ref", "0"] if alpha else []), "-c:a", "libopus"]
    _run(["-i", str(source), *args, str(target)], "The video could not be converted")
