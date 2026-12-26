"""The arithmetic between the services: sizes, poses on the character, prompts and timing."""

from __future__ import annotations

import hashlib
import json
import math
from itertools import pairwise

from .models import ASPECTS, MAX_SPEED, SECTION, Settings
from .retarget import Retarget

DEFAULT_PROMPT = "The character moves smoothly from one pose to the next, in one continuous natural motion. The camera does not move."
EDGE = 0.03  # what stays free around the figure


def _round(value: float, step: int) -> int:
    return max(step, round(value / step) * step)


def canvas(settings: Settings, avatar: dict, motion: dict | None) -> tuple[int, int]:
    """The size of the key pictures."""
    if settings.aspect == "avatar" or (settings.aspect == "video" and not motion):
        ratio = avatar["width"] / avatar["height"]
    else:
        ratio = ASPECTS.get(settings.aspect) or motion["width"] / motion["height"]
    ratio = min(2.4, max(1 / 2.4, ratio))
    height = settings.picture_size / math.sqrt(ratio)
    return _round(height * ratio, 32), _round(height, 32)


def largest(pose: dict | None) -> dict | None:
    """The person a video is about, if there are several."""
    def area(person):
        points = [p for p in person.get("body") or [] if p]
        return (max(p[0] for p in points) - min(p[0] for p in points)) * (max(p[1] for p in points) - min(p[1] for p in points)) if points else -1

    people = [p for p in (pose or {}).get("people") or [] if area(p) >= 0]
    return max(people, key=area) if people else None


def on_canvas(person: dict | None, source: dict, size: tuple[int, int]) -> dict | None:
    """The avatar's own pose, if its picture is put into the middle of one with another shape."""
    return Retarget("off", [], (source["width"], source["height"]), None, size)(person)


def fit_poses(people: list[dict | None], motion: dict, avatar: dict | None, size: tuple[int, int], settings: Settings) -> tuple[list[dict | None], bool]:
    """The poses of the key frames on the character, and whether they could be fitted to it."""
    fit = Retarget(settings.retarget, people, (motion["width"], motion["height"]), avatar, size)
    fitted = [fit(p) for p in people]
    if settings.keep_inside and fit.matched:
        fitted = _inside(fitted, size)
    keys = {"body", *(["left_hand", "right_hand"] if settings.hands else []), *(["face"] if settings.face else [])}
    return [p and {k: v for k, v in p.items() if k in keys and v} for p in fitted], fit.matched


def _inside(people: list[dict | None], size: tuple[int, int]) -> list[dict | None]:
    """All poses smaller and moved by the same amount, so that none leaves the picture. The proportions stay."""
    points = [p for person in people if person for part in person.values() if part for p in part if p]
    if not points:
        return people
    lows, highs = [min(p[i] for p in points) for i in (0, 1)], [max(p[i] for p in points) for i in (0, 1)]
    # The head reaches over its highest point, and shoes under the ankles.
    room = 0.07 * (highs[1] - lows[1])
    lows[1] -= room
    highs[1] += room
    if min(lows) >= EDGE and max(highs) <= 1 - EDGE:
        return people
    k = min(1.0, *((1 - 2 * EDGE) / max(high - low, 1e-6) for low, high in zip(lows, highs)))
    shift = []
    for low, high in zip(lows, highs):
        middle = (low + high) / 2
        half = (high - low) * k / 2
        shift.append(min(1 - EDGE - half, max(EDGE + half, middle)) - middle * k)
    return [p and {key: part and [q and [round(q[0] * k + shift[0], 5), round(q[1] * k + shift[1], 5)] for q in part] for key, part in p.items()} for p in people]


def head(person: dict, size: tuple[int, int]) -> list[int] | None:
    """The box around the head of a skeleton in pixels, or None if the face can't be seen."""
    nose, neck, *_ = body = person["body"]
    if not nose or not any(body[i] for i in (14, 15)):
        return None
    points = [(p[0] * size[0], p[1] * size[1]) for p in (nose, neck, *body[14:18]) if p]
    (x, y), length = points[0], max(math.dist(points[0], p) for p in points[1:])
    if not neck:
        length *= 2  # from the nose to an ear
    box = [x - 1.2 * length, y - 1.3 * length, x + 1.2 * length, y + length]
    left, top, right, bottom = (round(min(size[i % 2], max(0, v))) for i, v in enumerate(box))
    return [left, top, right, bottom] if right - left >= 16 and bottom - top >= 16 else None


def picture_prompt(settings: Settings, second: bool, face: bool = False) -> str:
    """``second``: the first key picture is shown too. ``face``: and, as the last one, a picture of the face."""
    text = ["The same character as in <image1>, in a new pose that follows the skeleton exactly. Keep the character's face, hair, body, clothes, colours and art style of <image1>. The whole character is one single figure."]
    if settings.description:
        text.append(settings.description.rstrip(".") + ".")
    if settings.background == "plain":
        text.append(f"The background is one plain, even colour: {settings.background_text or 'light grey'}. Nothing else is in the picture.")
    elif settings.background == "described" and settings.background_text:
        text.append(f"The background: {settings.background_text.rstrip('.')}.")
    elif not second:
        text.append("The background is the one of <image1>.")
    if second:
        text.append("The background, light, camera and size of the character are exactly those of <image2>, which is another moment of the same scene.")
    if face:
        text.append(f"The character's face is the one in <image{3 if second else 2}>, which only shows how the face looks: the same facial structure, eyes, nose, mouth and skin, in the art style of <image1>.")
    return " ".join(text)


def timing(times: list[float], settings: Settings, duration: float) -> tuple[list[float], float]:
    """How long Framepack makes each part, and how much faster the video has to run afterwards.

    Framepack makes at least 1.2 seconds between two pictures. Key poses are often closer together than that, so the
    video is made slower and then sped up, which also keeps their rhythm.
    """
    gaps = [b - a for a, b in pairwise(times)]
    if settings.loop:  # back to the first pose: as long as the others take, or what is left of the video if that is less
        usual = sum(gaps) / len(gaps)
        left = duration - times[-1] + times[0]
        gaps.append(min(usual, left) if left > 0.5 * usual else usual)
    if settings.timing == "even":
        return [settings.part_seconds] * len(gaps), 1.0
    gaps = [max(0.02, g / settings.speed) for g in gaps]
    slower = min(MAX_SPEED, max(1.0, SECTION / min(gaps)))
    sections = [min(100, max(1, round(g * slower / SECTION))) for g in gaps]
    faster = min(MAX_SPEED, max(0.25, sum(sections) * SECTION / sum(gaps)))
    return [round(n * SECTION, 3) for n in sections], round(faster, 3) if abs(faster - 1) > 0.03 else 1.0


def key(*parts: object) -> str:
    """Changes when one of the parts does, which makes what was made from them out of date."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]
