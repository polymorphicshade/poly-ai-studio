"""A video whose face is to speak: following the face through it, the loop that is made of it, and putting the new mouth in.

``prepare`` does the slow part once for a video, on the processor. After that, a ``Film`` gives its frames for as long as
somebody speaks: there and back again, or from the beginning if the video ends the way it began."""

from __future__ import annotations

import math
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import video
from .lips import SIDE
from .pictures import Box, Detector
from .video import FPS

POINTS = "yzd-v/DWPose", "dw-ll_ucoco_384.onnx", "1a7144101628d69ee7a3768d1ee3a094070dc388"  # Apache 2.0, 130 MB
SEEN = 0.3          # how sure it has to be of the points
GAP = 8             # frames without the face that are filled in between two with it
LOST = FPS          # after so many, the face can be anywhere
_MEAN, _SPREAD = np.array([123.675, 116.28, 103.53], np.float32), np.array([58.395, 57.12, 57.375], np.float32)
# The 68 points, as in most programs: 0 to 16 go along the jaw from ear to ear, 27 to 30 down the nose, and 48 to 67 are the mouth.
JAW, CHIN, NOSE, TIP = slice(0, 17), 8, 29, 30

Look = Callable[[Image.Image], "np.ndarray | None"]


def download() -> str:
    from huggingface_hub import hf_hub_download

    repo, file, revision = POINTS
    return hf_hub_download(repo, file, revision=revision)


class Finder:
    """Finds the 68 points of the face that speaks: the largest, and from then on the one that was closest to it."""

    def __init__(self, report: Callable[[str], None]):
        import onnxruntime
        from huggingface_hub import try_to_load_from_cache

        repo, file, revision = POINTS
        if not isinstance(try_to_load_from_cache(repo, file, revision=revision), str):
            report("Downloading what finds the points of a face (0.1 GB, once)")
        self._points = onnxruntime.InferenceSession(download(), providers=["CPUExecutionProvider"])
        self._detect = Detector()
        self._last: Box | None = None
        self._missed = 0

    def __call__(self, frame: Image.Image) -> np.ndarray | None:
        face = self._mine(self._detect(frame))
        points = face and self._look(frame, face)
        if points is None:
            self._missed += 1
            return None
        self._last, self._missed = face, 0
        return points

    def _mine(self, faces: list[Box]) -> Box | None:
        if not faces:
            return None
        if self._last is None or self._missed > LOST:
            return max(faces, key=lambda f: f[2] * f[3])
        x, y, w, h = self._last

        def away(f: Box) -> float:
            return math.hypot(f[0] + f[2] / 2 - x - w / 2, f[1] + f[3] / 2 - y - h / 2)

        nearest = min(faces, key=away)
        return nearest if away(nearest) <= (0.6 + 0.1 * self._missed) * max(w, h) else None

    def _look(self, frame: Image.Image, face: Box) -> np.ndarray | None:
        """In the head and the shoulders. The model knows whole people, and finds the points of the face more exactly the larger it is."""
        x, y, w, h = face
        width, height = 288, 384
        tall = 2.4 * max(w, h)
        wide = tall * width / height
        left, top = round(x + w / 2 - wide / 2), round(y + 0.65 * h - tall / 2)
        part = frame.crop((left, top, left + round(wide), top + round(tall)))
        seen = (np.asarray(part.resize((width, height), Image.Resampling.BILINEAR), np.float32) - _MEAN) / _SPREAD
        across, down = self._points.run(None, {self._points.get_inputs()[0].name: seen.transpose(2, 0, 1)[None]})
        across, down = across[0][23:91], down[0][23:91]  # before and after these are the body and the hands
        if np.minimum(across.max(1), down.max(1)).mean() < SEEN:
            return None
        return np.stack([left + across.argmax(1) / (2 * width) * part.width, top + down.argmax(1) / (2 * height) * part.height], 1).astype(np.float32)


class MockFinder:
    """A face in the middle of every frame."""

    def __init__(self, report: Callable[[str], None]):
        pass

    def __call__(self, frame: Image.Image) -> np.ndarray:
        r = min(frame.size) / 5
        turn = np.linspace(0, math.pi, 17)
        points = np.zeros((68, 2), np.float32)
        points[JAW] = np.stack([-np.cos(turn) * r, np.sin(turn) * r], 1)
        points[27:31, 1] = np.linspace(-r / 2, r / 5, 4)
        return points + np.array(frame.size, np.float32) / 2


# ---------------------------------------------------------------------------- once for every video

def _smooth(values: np.ndarray) -> np.ndarray:
    def follow(v: np.ndarray) -> np.ndarray:
        out = v.copy()
        for i in range(1, len(v)):
            out[i] = (out[i - 1] + v[i]) / 2
        return out

    return (follow(values) + follow(values[::-1])[::-1]) / 2  # from both sides, so that it isn't late


def calm(points: np.ndarray, seen: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The points without the small jumps from frame to frame, and with short gaps filled in."""
    out, there = np.zeros_like(points), np.zeros(len(points), bool)
    known = np.flatnonzero(seen)
    for part in np.split(known, np.flatnonzero(np.diff(known) > GAP + 1) + 1):
        if not len(part):
            continue
        every = np.arange(part[0], part[-1] + 1)
        filled = np.stack([np.interp(every, part, line) for line in points[part].reshape(len(part), -1).T], 1)
        out[every], there[every] = _smooth(filled).reshape(-1, *points.shape[1:]), True
    return out, there


def _ends_as_it_began(small: list[np.ndarray]) -> bool:
    """Whether from the last frame to the first is no larger a step than those in between."""
    steps = [np.abs(a - b).mean() for a, b in zip(small, small[1:])]
    return np.abs(small[-1] - small[0]).mean() <= max(1.0, 2 * float(np.mean(steps)))


def round_trip(frames: int, turns: bool) -> int:
    """How many frames the loop of a video has, which goes back at its end or starts again."""
    return max(1, 2 * frames - 2) if turns else frames


def prepare(source: Path, size: tuple[int, int], folder: Path, finder: Callable[[Callable[[str], None]], Look], report: Callable[[str], None], step: Callable[[int], None],
            stopped: Callable[[], bool]) -> int:
    """Makes ``loop.mp4`` and ``track.npz`` in ``folder``. Returns how many frames the loop has, and 0 if it was stopped.

    ``finder``: ``Finder``, or something else that gives the points of a face. ``step`` is told how many frames were looked at."""
    look = finder(report)
    report("Following the face through the video")
    recorder = video.Recorder(folder / "growing.mp4", None, size, crf=14)
    try:
        points, small = [], []
        for frame in video.frames(source, size):
            if stopped():
                return 0
            recorder.write([frame])
            image = Image.fromarray(frame)
            points.append(look(image))
            small.append(np.asarray(image.convert("L").resize((32, 32), Image.Resampling.BOX), np.float32))
            step(len(points))
        seen = np.array([p is not None for p in points])
        if not seen.any():
            raise ValueError("No face was found in this video. It has to be seen from the front, and be large enough")
        track, seen = calm(np.stack([p if p is not None else np.zeros((68, 2), np.float32) for p in points]), seen)
        turns = not _ends_as_it_began(small)
        if turns:  # back, without the last and the first frame twice
            report("Making the loop")
            for start in reversed(range(0, len(points), FPS)):
                if stopped():
                    return 0
                piece = list(video.frames(source, size, start, FPS))
                numbers = range(start, start + len(piece))
                recorder.write([f for n, f in zip(reversed(numbers), reversed(piece)) if 0 < n < len(points) - 1])
        recorder.finish(folder / "loop.mp4")
        np.savez(folder / "track.npz", points=track, seen=seen, turns=turns, size=size)
        return round_trip(len(points), turns)
    finally:
        recorder.abandon()


# ---------------------------------------------------------------------------- every time it speaks

class Film:
    """``loop`` and ``track`` are what ``prepare`` made. ``known`` keeps what the model has learned of the faces in it."""

    def __init__(self, loop: Path, track: Path, known: Path):
        with np.load(track) as t:
            self.points, self.seen, turns, size = t["points"], t["seen"], bool(t["turns"]), t["size"]
        self.loop, self.size = loop, (int(size[0]), int(size[1]))
        self.length = len(self.points)                                   # frames of the video
        self.round = round_trip(self.length, turns)                      # and of the loop
        shape = self.length, 8, SIDE // 8, SIDE // 8
        self._known = None
        if known.is_file():
            try:
                self._known = np.lib.format.open_memmap(known, "r+")
            except (OSError, ValueError):  # the computer went off while it was written
                pass
        if self._known is None or self._known.shape != shape:
            self._known = np.lib.format.open_memmap(known, "w+", np.float16, shape)

    def number(self, frame: int) -> int:
        """Which frame of the video it is, if the loop goes on for ever."""
        at = frame % self.round
        return at if at < self.length else self.round - at

    def frames(self) -> Iterator[np.ndarray]:
        while True:
            yield from video.frames(self.loop, self.size)

    def box(self, number: int) -> tuple[int, int, int, int]:
        """What the model gets of a frame: from ear to ear, with the nose in the middle of its height. It was trained with that."""
        points = self.points[number]
        bottom, middle = float(points[:, 1].max()), float(points[NOSE, 1])
        half = max(4.0, bottom - middle)
        left, right = max(0, round(float(points[:, 0].min()))), min(self.size[0], round(float(points[:, 0].max())))
        top, bottom = max(0, round(middle - half)), min(self.size[1], round(bottom + 0.08 * half))
        return left, top, right, bottom

    def speaks(self, number: int) -> bool:
        """Whether there is a face in a frame, and enough of it in the picture."""
        if not self.seen[number]:
            return False
        left, top, right, bottom = self.box(number)
        return right - left >= 16 and bottom - top >= 16

    def known(self, numbers: list[int], frames: list[np.ndarray], learn: Callable[[np.ndarray], np.ndarray]) -> np.ndarray:
        """The faces of some frames as the model takes them. ``learn`` is asked for those that nobody needed before."""
        new = {n: f for n, f in zip(numbers, frames) if not self._known[n].any()}
        if new:
            faces = [Image.fromarray(f).resize((SIDE, SIDE), Image.Resampling.LANCZOS, box=self.box(n)) for n, f in new.items()]
            self._known[list(new)] = learn(np.stack([np.asarray(f) for f in faces]))
        return np.array(self._known[numbers])

    def put(self, number: int, frame: np.ndarray, made: np.ndarray | None) -> np.ndarray:
        """The mouth and the chin of ``made`` in a frame, and nothing else of it. None leaves the frame as it is."""
        if made is None:
            return frame
        left, top, right, bottom = self.box(number)
        soft = max(1.0, 0.02 * (bottom - top))
        room = math.ceil(3 * soft)
        image = Image.fromarray(frame)
        face = image.crop((left - room, top - room, right + room, bottom + room))
        face.paste(Image.fromarray(made).resize((right - left, bottom - top), Image.Resampling.LANCZOS), (room, room))
        # From the tip of the nose down to the jaw. A little narrower, for the hair and the ears, and a little lower, for a chin that goes down.
        points = self.points[number]
        jaw, nose, chin = points[JAW][2:15], points[TIP], points[CHIN]
        middle = points[JAW][:, 0].mean()
        down = np.clip((jaw[:, 1] - nose[1]) / max(1.0, chin[1] - nose[1]), 0, 1)
        jaw = np.stack([middle + 0.92 * (jaw[:, 0] - middle), jaw[:, 1] + 0.03 * (bottom - top) * down], 1)
        mask = Image.new("L", face.size, 0)
        ImageDraw.Draw(mask).polygon([(float(x) - left + room, float(y) - top + room) for x, y in [*jaw, nose]], fill=255)
        image.paste(face, (left - room, top - room), mask.filter(ImageFilter.GaussianBlur(soft)))
        return np.asarray(image)


def threads() -> int:
    """For putting frames together, which is done for several at once."""
    return min(6, os.cpu_count() or 1)
