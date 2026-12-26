"""Redrawing only the face of someone in a video: where it is, the square around it that the model gets, and putting it back.

A face is a few dozen pixels wide in most videos, too few for the model to draw it well or the same way twice. So the
square around the head is enlarged to the size the model works at, made anew there with the face of a picture, and
scaled back into the frame. Nothing outside the face changes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image

from . import pose

AREAS = {"face": "The face, up to the hairline", "head": "The whole head, with the hair"}
HEAD = 1.6  # from chin to crown, in heights of the face from chin to eyebrows
GREY = (128, 128, 128)
GAP_SECONDS = 0.7  # someone who is gone for longer is a new part of the video


@dataclass(frozen=True)
class Square:
    """Around the head, in pixels of the frame. It moves by parts of a pixel, or the face would shake."""

    x: float
    y: float
    side: float

    def inside(self, person: dict | None, size: tuple[int, int]) -> dict | None:
        """The same points, as shares of the square."""
        def move(p):
            return p and [(p[0] * size[0] - self.x) / self.side, (p[1] * size[1] - self.y) / self.side]

        return person and {key: [move(p) for p in points] for key, points in person.items() if points}


def head(person: dict | None, size: tuple[int, int]) -> tuple[float, float, float] | None:
    """The middle of the head, and its height. None if the face can't be seen, as from behind."""
    rect = pose.face_rect(person, size)
    if rect is None:
        return None
    x0, y0, x1, y1 = rect
    height = HEAD * max(y1 - y0, 0.9 * (x1 - x0), 1.0)
    return (x0 + x1) / 2, y1 - height / 2, height


def square(at: tuple[float, float, float], size: tuple[int, int], share: float) -> Square:
    """``share``: how much of its height the head takes. It stays in the frame where it can."""
    side = min(at[2] / share, max(size))
    start = [c - side / 2 for c in at[:2]]
    start = [min(max(0.0, s), n - side) if side <= n else (n - side) / 2 for s, n in zip(start, size)]
    return Square(start[0], start[1], side)


def _calm(values: np.ndarray, keep: float) -> np.ndarray:
    return (pose._smooth(values, keep) + pose._smooth(values[::-1], keep)[::-1]) / 2


def track(people: list[dict | None], size: tuple[int, int], fps: float, share: float) -> list[Square | None]:
    """The square for every frame. It follows the head calmly, and None is where there is nothing to do for a while."""
    heads = [head(p, size) for p in people]
    out: list[Square | None] = [None] * len(people)
    for first, last in spans([h is not None for h in heads], fps):
        seen = [i for i in range(first, last) if heads[i]]
        data = np.array([np.interp(range(first, last), seen, [heads[i][k] for i in seen]) for k in range(3)]).T
        calm = 30 / max(1.0, fps)
        data = np.hstack([_calm(data[:, :2], 0.6**calm), _calm(data[:, 2:], 0.9**calm)])
        for i, at in enumerate(data):
            out[first + i] = square(tuple(map(float, at)), size, share)
    return out


def spans(seen: list[bool], fps: float) -> list[tuple[int, int]]:
    """The parts of a video in which something is seen: (first frame, the one after the last)."""
    gap = max(1, round(GAP_SECONDS * fps))
    out: list[list[int]] = []
    for i in (i for i, s in enumerate(seen) if s):
        if out and i - out[-1][1] <= gap:
            out[-1][1] = i + 1
        else:
            out.append([i, i + 1])
    return [tuple(s) for s in out]


def cut(frame: Image.Image, at: Square, side: int, fill: tuple[int, int, int] | None = None) -> Image.Image:
    """The square in another size. What is outside the frame is ``fill``, or goes on like its edge."""
    x0, y0, x1, y1 = at.x, at.y, at.x + at.side, at.y + at.side
    over = max(0, math.ceil(max(-x0, -y0, x1 - frame.width, y1 - frame.height)))
    if over:
        pixels = np.asarray(frame.convert("RGB"))
        if fill is None:
            pixels = np.pad(pixels, ((over, over), (over, over), (0, 0)), mode="edge")
        else:
            canvas = np.full((frame.height + 2 * over, frame.width + 2 * over, 3), fill, np.uint8)
            canvas[over : over + frame.height, over : over + frame.width] = pixels
            pixels = canvas
        frame = Image.fromarray(pixels)
        x0, y0, x1, y1 = (v + over for v in (x0, y0, x1, y1))
    box = max(0.0, x0), max(0.0, y0), min(float(frame.width), x1), min(float(frame.height), y1)
    return frame.convert("RGB").resize((side, side), Image.Resampling.LANCZOS, box=box)


def area(person: dict | None, side: int, kind: str = "face", margin: float = 0.08) -> Image.Image:
    """What is made anew (white), for a person given in shares of the square. ``margin`` is a share of the head's height."""
    import cv2

    if kind not in AREAS:
        raise ValueError(f"face_area must be one of {', '.join(AREAS)}")
    mask = np.zeros((side, side), np.uint8)
    rect = pose.face_rect(person, (side, side))
    if rect is None:
        return Image.fromarray(mask)
    x0, y0, x1, y1 = rect
    height = max(y1 - y0, 0.9 * (x1 - x0), 1.0)
    points = ((person.get("face") or []) + [None] * 68)[:68]
    points = [p and (p[0] * side, p[1] * side) for p in points]
    chin, bridge = points[8], points[27]
    up = (bridge[0] - chin[0], bridge[1] - chin[1]) if chin and bridge else (0.0, -1.0)
    length = math.hypot(*up)
    up = (up[0] / length, up[1] / length) if length > 1 else (0.0, -1.0)
    known = [p for p in points if p]
    if len(known) >= 20:
        brows = [p for p in points[17:27] if p]
        hull = known + [(p[0] + up[0] * 0.35 * height, p[1] + up[1] * 0.35 * height) for p in brows]  # the forehead
        cv2.fillConvexPoly(mask, cv2.convexHull(np.array(hull, np.float32)).astype(np.int32), 255)
    else:
        cv2.ellipse(mask, (int((x0 + x1) / 2), int((y0 + y1) / 2)), (int(max(x1 - x0, 0.7 * height) / 2), int(0.65 * height)), 0, 0, 360, 255, -1)
    if kind == "head":
        middle = (x0 + x1) / 2 + up[0] * 0.3 * height, (y0 + y1) / 2 + up[1] * 0.3 * height
        turned = math.degrees(math.atan2(up[0], -up[1]))
        cv2.ellipse(mask, (int(middle[0]), int(middle[1])), (int(0.52 * HEAD * height), int(0.6 * HEAD * height)), turned, 0, 360, 255, -1)
    return Image.fromarray(_grow(mask, margin * HEAD * height))


def _grow(mask: np.ndarray, by: float) -> np.ndarray:
    import cv2

    r = round(by)
    return cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))) if r > 0 else mask


class Paste:
    """Puts the squares back into the frames, one after the other."""

    def __init__(self, colour: bool = True):
        self.colour = colour
        self.shift: np.ndarray | None = None

    def __call__(self, frame: Image.Image, made: Image.Image, at: Square, mask: Image.Image, before: Image.Image) -> Image.Image:
        """``before``: what was in the square."""
        import cv2

        hard = np.asarray(mask)
        if not hard.any():
            return frame
        side = made.width
        soft = max(2.0, 0.012 * side)
        # Around the mask the model has drawn what was there already, so a soft edge there shows nothing twice.
        alpha = cv2.GaussianBlur(_grow(hard, 2 * soft), (0, 0), soft)
        if self.colour:
            made = self._match(made, before, hard, side)
        x0, y0 = max(0, math.ceil(at.x)), max(0, math.ceil(at.y))
        x1, y1 = min(frame.width, math.floor(at.x + at.side)), min(frame.height, math.floor(at.y + at.side))
        if x1 <= x0 or y1 <= y0:
            return frame
        k = side / at.side
        box = tuple(min(float(side), max(0.0, v)) for v in ((x0 - at.x) * k, (y0 - at.y) * k, (x1 - at.x) * k, (y1 - at.y) * k))
        size = (x1 - x0, y1 - y0)
        out = frame.copy()
        out.paste(made.resize(size, Image.Resampling.LANCZOS, box=box), (x0, y0), Image.fromarray(alpha).resize(size, Image.Resampling.BILINEAR, box=box))
        return out

    def _match(self, made: Image.Image, before: Image.Image, mask: np.ndarray, side: int) -> Image.Image:
        """The model shifts colours a little. How much shows around the face, where nothing should have changed."""
        ring = (_grow(mask, 0.08 * side) > 0) & (_grow(mask, 0.015 * side) == 0)
        if ring.sum() < 64:
            return made
        pixels = np.asarray(made, np.float32)
        now = np.clip(np.median(np.asarray(before, np.float32)[ring] - pixels[ring], axis=0), -24, 24)
        self.shift = now if self.shift is None else self.shift * 0.8 + now * 0.2  # calmly, or it would flicker
        return Image.fromarray(np.clip(pixels + self.shift, 0, 255).round().astype(np.uint8))


def portrait(image: Image.Image, person: dict | None, side: int, share: float) -> tuple[Image.Image, bool]:
    """The picture of the face, framed like the squares of the video, and whether a face was found in it."""
    at = head(person, image.size)
    if at is None:
        k = side / max(image.size)
        small = image.resize((max(1, round(image.width * k)), max(1, round(image.height * k))), Image.Resampling.LANCZOS)
        out = Image.new("RGB", (side, side), GREY)
        out.paste(small, ((side - small.width) // 2, (side - small.height) // 2))
        return out, False
    wide = at[2] / share
    return cut(image, Square(at[0] - wide / 2, at[1] - wide / 2, wide), side, GREY), True


def boxes(found: dict) -> list[dict]:
    """The heads in one picture, from left to right, as shares of it."""
    size = found["width"], found["height"]
    out = []
    for person in found.get("people") or []:
        if at := head(person, size):
            x, y, h = at
            box = [(x - 0.4 * h) / size[0], (y - h / 2) / size[1], (x + 0.4 * h) / size[0], (y + h / 2) / size[1]]
            out.append({"x": round(min(1.0, max(0.0, x / size[0])), 4), "y": round(min(1.0, max(0.0, y / size[1])), 4), "box": [round(min(1.0, max(0.0, v)), 4) for v in box]})
    return sorted(out, key=lambda f: f["x"])
