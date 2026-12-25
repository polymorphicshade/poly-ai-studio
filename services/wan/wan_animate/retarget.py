"""Fits a motion onto a character: other people's poses, on the body in the character's picture.

Plain Python without dependencies. The Wan and Animation services each have a copy of this file, and a test keeps
the copies the same.

A person is ``{"body": [18 points], "left_hand": [21], "right_hand": [21], "face": [68], "feet": [2]}``. Points are
``[x, y]`` from 0 to 1, or None where nothing is visible; everything but the body is optional. The body has OpenPose's
order: nose, neck, right shoulder, elbow and wrist, left shoulder, elbow and wrist, right hip, knee and ankle, left hip,
knee and ankle, right eye, left eye, right ear, left ear. The feet are the left and the right toes.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

MODES = {
    "off": "As in the video",
    "fit": "Size and position",
    "bones": "Body proportions",
}
NOSE, NECK, R_SHOULDER, L_SHOULDER, R_HIP, L_HIP = 0, 1, 2, 5, 8, 11
# Each bone as (from, to), from the neck outwards, and the same bone on the other side of the body.
BONES = [(1, 0), (1, 2), (2, 3), (3, 4), (1, 5), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10), (1, 11), (11, 12), (12, 13),
         (0, 14), (0, 15), (14, 16), (15, 17)]
MIRROR = {(1, 2): (1, 5), (2, 3): (5, 6), (3, 4): (6, 7), (1, 8): (1, 11), (8, 9): (11, 12), (9, 10): (12, 13),
          (0, 14): (0, 15), (14, 16): (15, 17)}
MIRROR |= {b: a for a, b in MIRROR.items()}
HEAD = {(0, 14), (0, 15), (14, 16), (15, 17)}
# A bone that points at the camera looks short, so no bone gets much longer or shorter than the whole body does.
SPREAD = 1.7


def _body(person: dict | None) -> list:
    return ((list(person.get("body") or []) if person else []) + [None] * 18)[:18]


def _scaled(person: dict, sx: float, sy: float) -> dict:
    return {key: None if points is None else [None if p is None else [p[0] * sx, p[1] * sy] for p in points] for key, points in person.items()}


def _mid(a, b):
    return None if a is None or b is None else [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]


def _length(a, b) -> float | None:
    return None if a is None or b is None else math.dist(a, b)


def _long(values: Iterable[float | None]) -> float | None:
    """The length something has when it is seen from the side: nearly the longest one, so that one bad frame doesn't count."""
    found = sorted(v for v in values if v)
    return found[int(0.9 * (len(found) - 1))] if found else None


# How big somebody is, the best measure first. Pictures don't always show the whole body.
_MEASURES = [
    lambda b: _length(b[NECK], _mid(b[R_HIP], b[L_HIP]) or b[R_HIP] or b[L_HIP]),
    lambda b: _length(b[R_SHOULDER], b[L_SHOULDER]),
    lambda b: _length(b[NOSE], b[NECK]),
    lambda b: _length(b[14], b[15]),
]


class Retarget:
    """Maps the people of a motion onto the character's picture.

    ``motion`` has the person in every frame (None where nobody was found) and ``motion_size`` the size of these
    frames in pixels. ``character`` is the person in the character's picture, which has the size ``canvas``.

    ``off``    the frame as it is, as large as it fits into the picture.
    ``fit``    the same movement, as large as the character and starting where it stands.
    ``bones``  also with the character's proportions: every limb keeps its direction and gets the character's length.
    """

    def __init__(self, mode: str, motion: list[dict | None], motion_size: tuple[int, int], character: dict | None, canvas: tuple[int, int]):
        if mode not in MODES:
            raise ValueError(f"retarget must be one of {', '.join(MODES)}")
        self.size, self.canvas = motion_size, canvas
        self.mode = "off"
        self.scale = min(canvas[0] / motion_size[0], canvas[1] / motion_size[1])
        self.start = [motion_size[0] / 2, motion_size[1] / 2]
        self.origin = [canvas[0] / 2, canvas[1] / 2]
        self.bones: dict[tuple[int, int], float] = {}
        if mode == "off" or character is None:
            return
        bodies = [_body(_scaled(p, *motion_size)) for p in motion if p is not None]
        own = _body(_scaled(character, *canvas))
        start = next((b[NECK] for b in bodies if b[NECK]), None)
        if start is None or own[NECK] is None:
            return
        for measure in _MEASURES:
            theirs, mine = _long(map(measure, bodies)), measure(own)
            if theirs and mine:
                self.scale = min(8.0, max(0.1, mine / theirs))
                break
        else:
            return
        self.mode, self.start, self.origin = mode, start, own[NECK]
        if mode == "bones":
            for bone in BONES:
                sides = [bone, MIRROR.get(bone, bone)]
                theirs = _long(_length(b[i], b[j]) for b in bodies for i, j in sides)
                mine = max((_length(own[i], own[j]) or 0 for i, j in sides), default=0)
                ratio = mine / theirs if theirs and mine else self.scale
                self.bones[bone] = min(self.scale * SPREAD, max(self.scale / SPREAD, ratio))

    @property
    def matched(self) -> bool:
        """Whether both bodies were found, so that the motion follows the character."""
        return self.mode != "off"

    def _move(self, p):
        return None if p is None else [self.origin[k] + (p[k] - self.start[k]) * self.scale for k in (0, 1)]

    def __call__(self, person: dict | None) -> dict | None:
        if person is None:
            return None
        source = _scaled(person, *self.size)
        out = {key: None if points is None else [self._move(p) for p in points] for key, points in source.items()}
        if self.mode == "bones":
            self._bones(source, out)
        w, h = self.canvas
        return {
            key: None if points is None else [None if p is None else [round(p[0] / w, 5), round(p[1] / h, 5)] for p in points]
            for key, points in out.items()
        }

    def _bones(self, source: dict, out: dict) -> None:
        body = _body(source)
        moved = [self._move(p) for p in body]
        for a, b in BONES:
            if body[a] is not None and body[b] is not None:
                k = self.bones[a, b]
                moved[b] = [moved[a][i] + (body[b][i] - body[a][i]) * k for i in (0, 1)]
        out["body"] = moved
        head = [self.bones[bone] for bone in BONES if bone in HEAD]
        parts = [("left_hand", [7] * 21, self.scale), ("right_hand", [4] * 21, self.scale), ("face", [NOSE] * 68, sum(head) / len(head)), ("feet", [13, 10], self.scale)]
        for key, joints, k in parts:
            points = source.get(key)
            if points:
                out[key] = [
                    p and ([moved[j][i] + (p[i] - body[j][i]) * k for i in (0, 1)] if body[j] else self._move(p))
                    for p, j in zip(points, joints)
                ]
