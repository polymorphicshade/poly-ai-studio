"""Titles as pictures: the page shows the same ones that the finished video gets."""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .models import Title

FONTS = ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/segoeuib.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf")
FADE = 0.3  # seconds in which a title comes and goes


@lru_cache(8)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    file = next((f for f in FONTS if Path(f).is_file()), None)
    return ImageFont.truetype(file, size) if file else ImageFont.load_default(size)


def _wrapped(text: str, font, room: float) -> str:
    """Lines that fit. A word that is too long for one is cut."""
    lines = []
    for paragraph in text.splitlines():
        line = ""
        for word in paragraph.split():
            while word:
                longer = f"{line} {word}" if line else word
                if font.getlength(longer) <= room:
                    line, word = longer, ""
                elif line:
                    lines.append(line)
                    line = ""
                else:
                    fits = next((n for n in range(len(word) - 1, 1, -1) if font.getlength(word[:n]) <= room), 1)
                    lines.append(word[:fits])
                    word = word[fits:]
        lines.append(line)
    return "\n".join(lines)


def draw(title: Title, width: int, height: int) -> Image.Image:
    """As large as the video, and transparent around the letters."""
    image = Image.new("RGBA", (width, height))
    pen = ImageDraw.Draw(image)
    size = max(6, round(min(width, height) * title.size / 100))
    font, gap, edge = _font(size), round(size * 0.3), round(min(width, height) * 0.07)
    text = _wrapped(title.text, font, width - 2 * edge)
    left, top, right, bottom = pen.multiline_textbbox((0, 0), text, font=font, spacing=gap, align="center")
    x = (width - (right - left)) / 2 - left
    y = {"top": edge, "middle": (height - (bottom - top)) / 2, "bottom": height - edge - (bottom - top)}[title.position] - top
    if title.style == "box":
        room = size * 0.4
        pen.rounded_rectangle((x + left - room, y + top - room, x + right + room, y + bottom + room), radius=size * 0.25, fill=(0, 0, 0, 160))
    outline = {"stroke_width": max(1, round(size * 0.06)), "stroke_fill": (0, 0, 0, 200)} if title.style == "shadow" else {}
    pen.multiline_text((x, y), text, font=font, fill=title.colour, spacing=gap, align="center", **outline)
    return image


def png(title: Title, width: int, height: int) -> bytes:
    out = io.BytesIO()
    draw(title, width, height).save(out, "PNG")
    return out.getvalue()
