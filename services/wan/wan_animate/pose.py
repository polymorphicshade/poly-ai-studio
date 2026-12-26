"""Poses over time: following one person through a video, steadying it, and drawing what Wan-Animate was trained on.

The skeleton, the crop of the face and the masked background follow the preprocessing in Wan's repository
(``wan/modules/animate/preprocess``), since the model has only ever seen that. See ``retarget.py`` for the points.
"""

from __future__ import annotations

import colorsys
import math

import numpy as np
from PIL import Image

LIMBS = [(1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10), (1, 11), (11, 12), (12, 13), (1, 0),
         (0, 14), (14, 16), (0, 15), (15, 17), (13, 18), (10, 19)]
COLORS = [(255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0), (85, 255, 0), (0, 255, 0), (0, 255, 85),
          (0, 255, 170), (0, 255, 255), (0, 170, 255), (0, 85, 255), (0, 0, 255), (85, 0, 255), (170, 0, 255),
          (255, 0, 255), (255, 0, 170), (255, 0, 85), (200, 200, 0), (100, 100, 0)]
FINGERS = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (0, 9), (9, 10), (10, 11), (11, 12), (0, 13),
           (13, 14), (14, 15), (15, 16), (0, 17), (17, 18), (18, 19), (19, 20)]
FACE_SIZE = 512
PEOPLE = {"largest": "The largest one", "left": "The one on the left", "right": "The one on the right"}
MASKS = {"box": "Box", "body": "Along the body"}
KEYS = ("body", "left_hand", "right_hand", "face", "feet")
# Points that are gone for no longer than this are filled in from those before and after.
GAP_SECONDS = 0.25


def bounds(person: dict | None, keys=("body",)) -> tuple[float, float, float, float] | None:
    points = [p for key in keys for p in ((person or {}).get(key) or []) if p]
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _center(box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _walk(poses: list[dict], last) -> list[dict | None]:
    """The person who was at ``last``, from frame to frame."""
    track: list[dict | None] = []
    for pose in poses:
        people = [(p, b) for p in pose.get("people") or [] if (b := bounds(p))]
        found = None
        if people:
            nearest = min(people, key=lambda c: math.dist(_center(c[1]), _center(last)))
            # Somebody else, far away, is not them. When they are the only person, it was a cut or a fast move.
            if len(people) == 1 or math.dist(_center(nearest[1]), _center(last)) < 0.3:
                found = nearest
                last = found[1]
        track.append(found[0] if found else None)
    return track


def follow(poses: list[dict], who: str = "largest", at: tuple[int, float, float] | None = None) -> list[dict | None]:
    """One person of a video, in every frame; None where they are out of sight.

    ``at``: instead, the one whose head is closest to a spot in a frame: its number, and x and y from 0 to 1."""
    if who not in PEOPLE:
        raise ValueError(f"person must be one of {', '.join(PEOPLE)}")
    choose = {
        "largest": lambda c: -(c[1][2] - c[1][0]) * (c[1][3] - c[1][1]),
        "left": lambda c: _center(c[1])[0],
        "right": lambda c: -_center(c[1])[0],
    }[who]
    seen = [i for i, pose in enumerate(poses) if any(bounds(p) for p in pose.get("people") or [])]
    if not seen:
        return [None] * len(poses)
    first = seen[0]
    if at is not None:
        first = min(seen, key=lambda i: abs(i - at[0]))

        def choose(c):
            head = next((p for p in c[0]["body"][:1] if p), None) or _center(bounds(c[0], ("face",)) or c[1])
            return math.dist(head, at[1:])

    chosen = min(((p, b) for p in poses[first]["people"] if (b := bounds(p))), key=choose)
    return _walk(poses[:first][::-1], chosen[1])[::-1] + [chosen[0]] + _walk(poses[first + 1 :], chosen[1])


_COUNTS = {"body": 18, "left_hand": 21, "right_hand": 21, "face": 68, "feet": 2}


def steady(track: list[dict | None], strength: float, fps: float) -> list[dict | None]:
    """Fills short gaps, and takes the shaking out. Smoothing runs forwards and backwards, so nothing lags behind."""
    if not track:
        return []
    n = len(track)
    gap = max(1, round(GAP_SECONDS * fps))
    # 0.5 means the same at every frame rate
    keep = 0.0 if strength <= 0 else min(0.95, strength) ** (30 / max(1.0, fps))
    out: list[dict | None] = [None if p is None else {} for p in track]
    for key, count in _COUNTS.items():
        data = np.full((n, count, 2), np.nan)
        for i, person in enumerate(track):
            for j, point in enumerate(((person or {}).get(key) or [])[:count]):
                if point:
                    data[i, j] = point[:2]
        if np.isnan(data).all():
            continue
        for j in range(count):
            seen = np.flatnonzero(~np.isnan(data[:, j, 0]))
            for a, b in zip(seen, seen[1:]):
                if 1 < b - a <= gap + 1:
                    t = np.arange(1, b - a)[:, None] / (b - a)
                    data[a + 1 : b, j] = data[a, j] * (1 - t) + data[b, j] * t
        if keep:
            data = (_smooth(data, keep) + _smooth(data[::-1], keep)[::-1]) / 2
        for i in range(n):
            if not np.isnan(data[i]).all():
                person = out[i] if out[i] is not None else {}
                person[key] = [None if math.isnan(x) else [round(float(x), 5), round(float(y), 5)] for x, y in data[i]]
                out[i] = person
    return [p if p and p.get("body") else None for p in out]


def _smooth(data: np.ndarray, keep: float) -> np.ndarray:
    out = data.copy()
    for i in range(1, len(out)):
        before, now = out[i - 1], data[i]
        out[i] = np.where(np.isnan(before), now, before * keep + now * (1 - keep))
    return out


def _pixel(p, w: int, h: int) -> tuple[int, int] | None:
    """The detector never sees points outside the frame, so the model doesn't know limbs that lead there."""
    return (int(p[0] * w), int(p[1] * h)) if p and 0 <= p[0] <= 1 and 0 <= p[1] <= 1 else None


def draw(person: dict | None, size: tuple[int, int], hands: bool = True, onto: Image.Image | None = None, bold: int = 1) -> Image.Image:
    """The skeleton on black, as Wan draws it. ``bold`` makes it thicker, for people to look at."""
    import cv2

    w, h = size
    canvas = np.zeros((h, w, 3), np.uint8) if onto is None else np.array(onto.convert("RGB"))
    if not person:
        return Image.fromarray(canvas)
    stick = max(min(w, h) // 200 - 1, 1) * bold
    body = ((person.get("body") or []) + [None] * 18)[:18] + ((person.get("feet") or []) + [None] * 2)[:2]
    points = [_pixel(p, w, h) for p in body]
    for (a, b), color in zip(LIMBS, COLORS):
        p, q = points[a], points[b]
        if p and q:
            middle = (int((p[0] + q[0]) / 2), int((p[1] + q[1]) / 2))
            angle = math.degrees(math.atan2(p[1] - q[1], p[0] - q[0]))
            shape = cv2.ellipse2Poly(middle, (int(math.dist(p, q) / 2), stick), int(angle), 0, 360, 1)
            cv2.fillConvexPoly(canvas, shape, [int(c * 0.6) for c in color])
    for p, color in zip(points, COLORS):
        if p:
            cv2.circle(canvas, p, stick, color, thickness=-1)
    if hands:
        thin = max(stick // 2, 1)
        for key in ("left_hand", "right_hand"):
            points = [_pixel(p, w, h) for p in person.get(key) or []]
            if len(points) != 21:
                continue
            for i, (a, b) in enumerate(FINGERS):
                if points[a] and points[b]:
                    color = [255 * c for c in colorsys.hsv_to_rgb(i / len(FINGERS), 1, 1)]
                    cv2.line(canvas, points[a], points[b], color, thickness=thin)
            for p in points:
                if p:
                    cv2.circle(canvas, p, thin, (0, 0, 255), thickness=-1)
    return Image.fromarray(canvas)


def face_rect(person: dict | None, size: tuple[int, int]) -> tuple[float, float, float, float] | None:
    """Around the points of the face, from the eyebrows to the chin, in pixels."""
    w, h = size
    points = [p for p in (person or {}).get("face") or [] if p]
    if len(points) >= 20:
        xs, ys = [p[0] * w for p in points], [p[1] * h for p in points]
        return min(xs), min(ys), max(xs), max(ys)
    # only the head is known
    body = ((person or {}).get("body") or []) + [None] * 18
    head = [body[i] for i in (0, 14, 15, 16, 17) if body[i]]
    if len(head) < 3:
        return None
    xs, ys = [p[0] * w for p in head], [p[1] * h for p in head]
    cx, cy, half = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(max(xs) - min(xs), max(ys) - min(ys)) / 2
    return cx - half, cy - 0.6 * half, cx + half, cy + 1.4 * half


def face_box(person: dict | None, size: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """The part of the frame with the face: a little wider than its points, and higher for the forehead."""
    w, h = size
    rect = face_rect(person, size)
    if rect is None:
        return None
    x0, y0, x1, y1 = rect
    grow = math.sqrt(1.3) - 1
    dx, dy = (x1 - x0) * grow / 2, (y1 - y0) * grow / 4
    box = int(max(x0 - dx, 0)), int(max(y0 - 3 * dy, 0)), int(min(x1 + dx, w)), int(min(y1 + dy, h))
    return box if box[2] - box[0] >= 8 and box[3] - box[1] >= 8 else None


def face_crop(frame: Image.Image, box: tuple[int, int, int, int] | None) -> Image.Image:
    """What the expression is read from. Black says nothing about it."""
    if box is None:
        return Image.new("RGB", (FACE_SIZE, FACE_SIZE))
    return frame.crop(box).resize((FACE_SIZE, FACE_SIZE), Image.Resampling.BICUBIC)


def person_mask(person: dict | None, size: tuple[int, int], shape: str = "box", margin: float = 0.12) -> Image.Image:
    """Where the character replaces the person (white). ``margin`` is a share of the person's height."""
    import cv2

    if shape not in MASKS:
        raise ValueError(f"mask_shape must be one of {', '.join(MASKS)}")
    w, h = size
    mask = np.zeros((h, w), np.uint8)
    box = bounds(person, KEYS)
    if person is None or box is None:
        return Image.fromarray(mask)
    x0, y0, x1, y1 = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    grow = max(4.0, margin * max(y1 - y0, x1 - x0))
    face = bounds(person, ("face",))
    hair = (face[3] - face[1]) * h * 0.8 if face else 0  # the points end at the eyebrows
    if shape == "box":
        cv2.rectangle(mask, (int(x0 - grow), int(y0 - max(grow, hair))), (int(x1 + grow), int(y1 + grow)), 255, thickness=-1)
        return Image.fromarray(mask)
    body = ((person.get("body") or []) + [None] * 18)[:18] + ((person.get("feet") or []) + [None] * 2)[:2]
    points = [None if p is None else (int(p[0] * w), int(p[1] * h)) for p in body]
    limb = max(3, int(0.09 * (y1 - y0)))
    for a, b in LIMBS:
        if points[a] and points[b]:
            cv2.line(mask, points[a], points[b], 255, thickness=limb)
    for group in ([points[i] for i in (2, 5, 8, 11)], *([(int(p[0] * w), int(p[1] * h)) for p in person.get(k) or [] if p] for k in ("left_hand", "right_hand", "face"))):
        group = [p for p in group if p]
        if len(group) >= 3:
            cv2.fillConvexPoly(mask, cv2.convexHull(np.array(group, np.int32)), 255)
    if face:
        cx, cy = _center(face)
        cv2.ellipse(mask, (int(cx * w), int(cy * h - hair / 2)), (int((face[2] - face[0]) * w * 0.8), int((face[3] - face[1]) * h / 2 + hair)), 0, 0, 360, 255, thickness=-1)
    r = int(grow / 2)
    mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
    return Image.fromarray(mask)
