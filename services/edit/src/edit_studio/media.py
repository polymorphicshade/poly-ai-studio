"""Taking videos, pictures and sounds into a project, and frames out of them."""

from __future__ import annotations

import io
import re
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from .ffmpeg import NO_WINDOW, about, ffmpeg, probe, probe_sound, run

PICTURE_SIZE = 3840
STRIP_HEIGHT, STRIP_PICTURES = 54, 60
PICTURE_SECONDS = 4.0   # how long a picture is shown at first
COLOURS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
SOUND = ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]


def _plays(path: Path) -> bool:
    """Whether every browser shows the video as it is, once it is in an MP4 file."""
    text = about(path)
    audio = re.search(r"Audio: (\w+)", text)
    # Turned videos are made upright, so that the picture has the same shape for everyone.
    return bool(re.search(r"Video: h264[^\n]*yuv420p[ ,(]", text)) and (not audio or audio[1] in ("aac", "mp3")) and "rotation of" not in text


def take_video(source: Path, target: Path) -> dict:
    """Keeps a video, with its sound: as it is if browsers can play it, and otherwise so that no difference can be seen."""
    probe(source)
    if _plays(source):
        how = ["-c", "copy"]
    else:
        # One moment of a video is looked for all the time here, so there is a key frame often.
        how = ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-g", "30", "-pix_fmt", "yuv420p", *SOUND]
    run("-i", source, "-map", "0:v:0", "-map", "0:a:0?", *how, "-movflags", "+faststart", target, what="This video can't be read")
    info = probe(target)
    if info["duration"] <= 0:
        raise ValueError("This video is empty")
    return info


def take_sound(source: Path, target: Path) -> dict:
    probe_sound(source)
    run("-i", source, "-map", "0:a:0", "-vn", *SOUND, "-movflags", "+faststart", target, what="This sound can't be read")
    info = probe_sound(target)
    if info["duration"] <= 0:
        raise ValueError("This sound is empty")
    return info


def take_picture(source: Path, target: Path) -> dict:
    """As PNG. What is transparent becomes black, like the bars around it."""
    try:
        with Image.open(source) as file:
            image = ImageOps.exif_transpose(file)
            image.thumbnail((PICTURE_SIZE, PICTURE_SIZE))
            if "A" in image.getbands() or "transparency" in image.info:
                image = image.convert("RGBA")
                image = Image.alpha_composite(Image.new("RGBA", image.size, "black"), image)
            image = image.convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise ValueError("This picture can't be read") from e
    if min(image.size) < 16:
        raise ValueError("This picture is too small")
    image.save(target, "PNG")
    return {"width": image.width, "height": image.height, "duration": PICTURE_SECONDS, "audio": False}


def kind_of(path: Path) -> str:
    """video, image or audio, by what is in the file. An animated GIF is a video."""
    try:
        with Image.open(path) as image:
            if not getattr(image, "is_animated", False):
                return "image"
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        pass
    text = about(path)
    # The picture of an album is a video stream too.
    if any("attached pic" not in line for line in re.findall(r"Stream #.*?: Video: .*", text)):
        return "video"
    if ": Audio: " in text:
        return "audio"
    raise ValueError("This is no video, picture or sound that can be read")


def strip(source: Path, info: dict, target: Path) -> int:
    """Pictures from all over the video next to each other, for the timeline. Returns how many."""
    count = min(STRIP_PICTURES, max(1, round(info["duration"])))
    every = info["duration"] / count
    quick = ["-skip_frame", "nokey"] if info["duration"] > 120 else []  # reading all of a long one takes minutes
    run(*quick, "-i", source, "-vf", f"fps=1/{every:.6f}:start_time=0,scale=-2:{STRIP_HEIGHT},tpad=stop_mode=clone:stop=-1,tile={count}x1", "-frames:v", 1, "-q:v", 5, target)
    return count


def small(source: Path, target: Path) -> int:
    with Image.open(source) as image:
        image.resize((max(2, round(image.width * STRIP_HEIGHT / image.height)), STRIP_HEIGHT)).save(target, quality=85)
    return 1


def wave(source: Path, target: Path) -> None:
    """How loud a sound is, as a picture for the timeline."""
    run("-i", source, "-filter_complex", "[0:a:0]aformat=channel_layouts=mono,showwavespic=s=1600x48:colors=#8b8b95[v]", "-map", "[v]", "-frames:v", 1, target)


def even(value: float) -> int:
    return max(2, round(value / 2) * 2)


def frames(path: Path, start: float, fps: float, count: int, size: tuple[int, int], matrix: str = "auto") -> np.ndarray:
    """``count`` frames from ``start`` on, as (count, height, width, 3). After the end of the video, its last one is repeated."""
    w, h = size
    done = b""
    for at in (start, max(0.0, start - 0.1), max(0.0, start - 0.5)):  # times close to the end are not exact
        command = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{at:.3f}", "-i", str(path), "-map", "0:v:0", "-vf", f"fps={fps:g}:start_time=0,scale={w}:{h}:flags=lanczos:in_color_matrix={matrix}",
                   "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).stdout
        if len(done) >= w * h * 3:
            break
    found = len(done) // (w * h * 3)
    if not found:
        raise ValueError(f"The video has no frame at {start:.2f} s")
    pictures = np.frombuffer(done[: found * w * h * 3], np.uint8).reshape(found, h, w, 3)
    return pictures if found == count else np.concatenate([pictures, np.repeat(pictures[-1:], count - found, 0)])


def write(path: Path, pictures: Iterable[np.ndarray], fps: float, sound: tuple[Path, float, float] | None = None) -> None:
    """A video of these frames. ``sound``: from which file, from where on and for how long."""
    process = None
    with tempfile.TemporaryFile() as errors:
        try:
            for picture in pictures:
                if process is None:
                    h, w = picture.shape[:2]
                    args = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", f"{fps:g}", "-i", "-"]
                    if sound:
                        args += ["-ss", f"{sound[1]:.3f}", "-t", f"{sound[2]:.3f}", "-i", str(sound[0]), "-map", "0:v:0", "-map", "1:a:0?", *SOUND]
                    args += ["-vf", "scale=out_color_matrix=bt709:out_range=tv,pad=ceil(iw/2)*2:ceil(ih/2)*2", *COLOURS, "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-g", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)]
                    process = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=errors, creationflags=NO_WINDOW)
                process.stdin.write(np.ascontiguousarray(picture).tobytes())
            if process is None:
                raise ValueError("The video has no frames")
            process.stdin.close()
            failed = process.wait()
        except OSError:
            failed = True
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
        if failed:
            errors.seek(0)
            raise RuntimeError(f"The video could not be saved: {errors.read().decode('utf-8', 'replace').strip()[-400:]}")


def jpeg(picture: np.ndarray | Image.Image, side: int = 768) -> bytes:
    """A smaller copy, for the chat model."""
    image = Image.fromarray(picture) if isinstance(picture, np.ndarray) else picture
    image.thumbnail((side, side))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88)
    return out.getvalue()


def picture_jpeg(file: Path) -> bytes:
    with Image.open(file) as image:
        return jpeg(image.convert("RGB"))
