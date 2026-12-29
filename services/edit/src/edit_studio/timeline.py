"""Where everything on a timeline is, counted in frames. The page does the same sums: see ui/timeline.ts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .media import even
from .models import Clip, Timeline

Media = Mapping[str, dict[str, Any]]
SHAPES = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:3": 4 / 3, "4:5": 4 / 5}
BROADCAST = {23.98: Fraction(24000, 1001), 29.97: Fraction(30000, 1001), 59.94: Fraction(60000, 1001)}


@dataclass(frozen=True)
class Canvas:
    width: int
    height: int
    fps: Fraction


@dataclass(frozen=True)
class Placed:
    clip: Clip
    first: int     # the frame of the video it begins at
    frames: int
    lead: int      # how many of them it shares with the clip before


@dataclass(frozen=True)
class Shown:
    """Frames of a clip: ``count`` from ``skip`` on."""
    clip: Clip
    skip: int
    count: int


@dataclass(frozen=True)
class Segment:
    """A part of the video in which one clip is seen, or two while one goes over into the other."""
    first: int
    count: int
    clips: tuple[Shown, ...]


def original(media: Media, item: dict[str, Any]) -> dict[str, Any]:
    """The video that a changed one was made from, however often."""
    while (change := item.get("change")) and change["source"] in media:
        item = media[change["source"]]
    return item


def canvas(timeline: Timeline, media: Media, height: int | None = None) -> Canvas:
    """The size and the frame rate of the finished video. ``height``: its shorter side."""
    items = [original(media, media[c.media]) for c in timeline.clips]
    first = next((i for i in items if i["kind"] == "video"), None) or (items[0] if items else {"width": 1920, "height": 1080})
    shape = SHAPES.get(timeline.shape) or first["width"] / first["height"]
    short = height or min(first["width"], first["height"], 2160)
    width, tall = (even(short * shape), even(short)) if shape >= 1 else (even(short), even(short / shape))
    rate = first.get("fps") or 30
    if timeline.fps:
        fps = Fraction(timeline.fps)
    else:
        fps = next((exact for about, exact in BROADCAST.items() if abs(rate - about) < 0.006), None) or Fraction(round(min(60, max(10, rate)) * 100), 100)
    return Canvas(width, tall, fps)


def length(clip: Clip) -> float:
    """In seconds, as it is shown."""
    return (clip.end - clip.start) / clip.speed


def place(clips: list[Clip], fps: Fraction) -> list[Placed]:
    """A transition takes at most half of either clip, so that no two of them meet."""
    placed: list[Placed] = []
    for i, clip in enumerate(clips):
        count, lead = max(1, round(length(clip) * fps)), 0
        if i and clip.transition != "cut":
            lead = min(round(clip.seconds * fps), count // 2, placed[-1].frames // 2)
        placed.append(Placed(clip, placed[-1].first + placed[-1].frames - lead if placed else 0, count, lead))
    return placed


def segments(placed: list[Placed]) -> list[Segment]:
    found = []
    for i, now in enumerate(placed):
        if now.lead:
            before = placed[i - 1]
            found.append(Segment(now.first, now.lead, (Shown(before.clip, before.frames - now.lead, now.lead), Shown(now.clip, 0, now.lead))))
        tail = placed[i + 1].lead if i + 1 < len(placed) else 0
        if (count := now.frames - now.lead - tail) > 0:
            found.append(Segment(now.first + now.lead, count, (Shown(now.clip, now.lead, count),)))
    return found
