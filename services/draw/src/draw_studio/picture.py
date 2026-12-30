"""A picture of a drawing, for models that can see: they check with it what they drew. The browser draws nicer ones for people."""

from __future__ import annotations

import io
import math
from collections.abc import Iterable
from functools import lru_cache
from typing import Any

from PIL import Image, ImageColor, ImageDraw, ImageFont

from . import lettering
from .scene import LINES, Element, bounds, is_there

LONGEST, SHARPER, MARGIN = 1400, 2, 24
FONTS = {lettering.CODE: "DejaVuSansMono.ttf"}

Point = tuple[float, float]


class NothingThere(ValueError):
    pass


@lru_cache(maxsize=256)
def _font(font: int, size: int) -> Any:
    try:
        return ImageFont.truetype(FONTS.get(font, "DejaVuSans.ttf"), size)
    except OSError:  # it isn't installed
        return ImageFont.load_default(size)


def _color(value: Any, opacity: float, softer: float = 1) -> tuple[int, int, int, int] | None:
    if not value or value == "transparent":
        return None
    try:
        color = ImageColor.getrgb(value)
    except ValueError:
        color = (30, 30, 30)
    alpha = color[3] if len(color) > 3 else 255
    return (*color[:3], round(alpha * opacity / 100 * softer))


def _outline(e: Element) -> list[Point]:
    """The edge of a shape as a polygon, turned as it is."""
    x, y, w, h = float(e["x"]), float(e["y"]), float(e["width"]), float(e["height"])
    if e["type"] == "ellipse":
        points = [(x + w / 2 + w / 2 * math.cos(a), y + h / 2 + h / 2 * math.sin(a)) for a in (i * math.tau / 72 for i in range(72))]
    elif e["type"] == "diamond":
        points = [(x + w / 2, y), (x + w, y + h / 2), (x + w / 2, y + h), (x, y + h / 2)]
    elif e.get("roundness") and e["type"] == "rectangle":
        r = min(32.0, min(w, h) / 4)
        corners = ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180))
        points = [(cx + r * math.cos(math.radians(a + d)), cy + r * math.sin(math.radians(a + d))) for cx, cy, a in corners for d in range(0, 91, 15)]
    else:
        points = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    return _turned(points, (x + w / 2, y + h / 2), float(e.get("angle") or 0))


def _turned(points: list[Point], center: Point, angle: float) -> list[Point]:
    if not angle:
        return points
    (cx, cy), cos, sin = center, math.cos(angle), math.sin(angle)
    return [(cx + (px - cx) * cos - (py - cy) * sin, cy + (px - cx) * sin + (py - cy) * cos) for px, py in points]


def _dashed(points: list[Point], on: float, off: float) -> list[list[Point]]:
    out: list[list[Point]] = []
    left, drawing, now = on, True, [points[0]]
    for a, b in zip(points, points[1:]):
        length, at = math.dist(a, b), 0.0
        while length - at > left:
            at += left
            p = (a[0] + (b[0] - a[0]) * at / length, a[1] + (b[1] - a[1]) * at / length)
            if drawing:
                out.append([*now, p])
            drawing, left, now = not drawing, off if drawing else on, [p]
        left -= length - at
        now.append(b)
    return [*out, now] if drawing and len(now) > 1 else out


class Canvas:
    def __init__(self, area: tuple[float, float, float, float], background: str):
        width, height = area[2] - area[0] + 2 * MARGIN, area[3] - area[1] + 2 * MARGIN
        self.scale = min(LONGEST / max(width, height), 2.0) * SHARPER
        self.left, self.top = area[0] - MARGIN, area[1] - MARGIN
        size = max(1, round(width * self.scale)), max(1, round(height * self.scale))
        self.image = Image.new("RGB", size, (_color(background, 100) or (255, 255, 255))[:3])

    def at(self, points: Iterable[Point]) -> list[Point]:
        return [((x - self.left) * self.scale, (y - self.top) * self.scale) for x, y in points]

    def draw(self, element: Element) -> None:
        # What is half transparent needs the color below it.
        pen = ImageDraw.Draw(self.image, "RGBA")
        kind, opacity = element.get("type"), float(element.get("opacity") if element.get("opacity") is not None else 100)
        stroke, width = _color(element.get("strokeColor") or "#1e1e1e", opacity), max(1, round(float(element.get("strokeWidth") or 2) * self.scale))
        if kind == "text":
            self._text(element, stroke)
        elif kind in (*LINES, "freedraw"):
            points = [(float(element["x"]) + p[0], float(element["y"]) + p[1]) for p in element.get("points") or []]
            if len(points) < 2:
                return
            left, top, right, bottom = bounds([element]) or (0, 0, 0, 0)
            points = _turned(points, ((left + right) / 2, (top + bottom) / 2), float(element.get("angle") or 0))
            if kind == "line" and points[0] == points[-1] and (fill := _color(element.get("backgroundColor"), opacity)):
                pen.polygon(self.at(points), fill=fill)
            self._stroke(pen, points, stroke, width, element.get("strokeStyle"))
            for head, tip, before in ((element.get("startArrowhead"), points[0], points[1]), (element.get("endArrowhead"), points[-1], points[-2])):
                if head and kind != "freedraw":
                    self._head(pen, head, tip, before, stroke, width)
        elif kind in ("frame", "magicframe"):
            self._stroke(pen, self._closed(element), (150, 150, 150, 255), max(1, round(self.scale)), None)
            pen.text(self.at([(element["x"], element["y"] - 6)])[0], str(element.get("name") or "Frame"), font=_font(lettering.NORMAL, max(6, round(13 * self.scale))), fill=(120, 120, 120, 255), anchor="ls")
        else:
            solid = element.get("fillStyle") == "solid"
            fill = (225, 225, 225, 255) if kind == "image" else _color(element.get("backgroundColor"), opacity, 1 if solid else 0.5)
            if fill:
                pen.polygon(self.at(_outline(element)), fill=fill)
            self._stroke(pen, self._closed(element), stroke, width, element.get("strokeStyle"))
            if kind not in ("rectangle", "ellipse", "diamond"):  # pictures and web pages, which are not in here
                middle = self.at([(element["x"] + element["width"] / 2, element["y"] + element["height"] / 2)])[0]
                pen.text(middle, str(kind), font=_font(lettering.NORMAL, max(6, round(14 * self.scale))), fill=(120, 120, 120, 255), anchor="mm")

    @staticmethod
    def _closed(element: Element) -> list[Point]:
        points = _outline(element)
        return [*points, points[0]]

    def _stroke(self, pen: Any, points: list[Point], color: Any, width: int, style: Any) -> None:
        if not color:
            return
        on, off = {"dashed": (8, 6), "dotted": (1.5, 5)}.get(style, (0, 0))
        for part in _dashed(points, on, off) if on else [points]:
            pen.line(self.at(part), fill=color, width=width, joint="curve")

    def _head(self, pen: Any, head: str, tip: Point, before: Point, color: Any, width: int) -> None:
        length = math.dist(tip, before)
        if not length or not color:
            return
        size = min(18.0, length / 2)
        ux, uy = (before[0] - tip[0]) / length, (before[1] - tip[1]) / length
        side = lambda along, across: (tip[0] + ux * along - uy * across, tip[1] + uy * along + ux * across)  # noqa: E731
        if head in ("dot", "circle", "circle_outline"):
            (x, y), r = self.at([side(size / 3, 0)])[0], size / 3 * self.scale
            pen.ellipse((x - r, y - r, x + r, y + r), fill=color)
        elif head == "bar":
            pen.line(self.at([side(0, -size / 2), side(0, size / 2)]), fill=color, width=width)
        elif head.startswith("triangle") or head.startswith("diamond"):
            back = [side(size * 2, 0)] if head.startswith("diamond") else []
            pen.polygon(self.at([tip, side(size, -size / 2), *back, side(size, size / 2)]), fill=color)
        elif head.startswith("crowfoot"):
            pen.line(self.at([side(0, -size / 2), side(size, 0), side(0, size / 2)]), fill=color, width=width)
        else:
            pen.line(self.at([side(size, -size / 2.5), tip, side(size, size / 2.5)]), fill=color, width=width, joint="curve")

    def _text(self, element: Element, color: Any) -> None:
        lines, size = str(element.get("text") or "").split("\n"), float(element.get("fontSize") or 20)
        if not color or not any(lines) or size * self.scale < 3:
            return
        width, height, code = float(element["width"]), float(element["height"]), element.get("fontFamily")
        font = _font(code if code in FONTS else lettering.HAND, max(4, round(size * self.scale * 0.86)))
        # The letters are other ones than in the browser: what counts is that they take the same room.
        widest = max(font.getlength(line) for line in lines) or 1
        layer = Image.new("RGBA", (math.ceil(max(widest, width * self.scale)) + 4, math.ceil(height * self.scale) + 4))
        pen, step = ImageDraw.Draw(layer), height * self.scale / len(lines)
        anchor, x = {"center": ("mm", layer.width / 2), "right": ("rm", layer.width - 2)}.get(element.get("textAlign") or "left", ("lm", 2))
        if widest > width * self.scale:
            anchor, x = {"mm": ("mm", widest / 2 + 2), "rm": ("rm", widest + 2)}.get(anchor, (anchor, x))
        for i, line in enumerate(lines):
            pen.text((x, step * (i + 0.5)), line, font=font, fill=color, anchor=anchor)
        if widest > width * self.scale:
            layer = layer.crop((0, 0, math.ceil(widest) + 4, layer.height)).resize((max(1, math.ceil(width * self.scale)), layer.height), Image.Resampling.LANCZOS)
        middle = self.at([(element["x"] + width / 2, element["y"] + height / 2)])[0]
        if element.get("angle"):
            layer = layer.rotate(-math.degrees(element["angle"]), expand=True, resample=Image.Resampling.BICUBIC)
        self.image.paste(layer, (round(middle[0] - layer.width / 2), round(middle[1] - layer.height / 2)), layer)


def draw(elements: list[Element], background: str = "#ffffff", around: Iterable[Element] | None = None) -> bytes:
    """A JPEG. ``around``: only the part with these elements."""
    shown = [e for e in elements if is_there(e)]
    area = bounds(e for e in (shown if around is None else around) if is_there(e))
    if area is None:
        raise NothingThere("There is nothing to see")
    canvas = Canvas(area, background)
    for element in shown:
        canvas.draw(element)
    image = canvas.image
    image = image.resize((max(1, image.width // SHARPER), max(1, image.height // SHARPER)), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()
