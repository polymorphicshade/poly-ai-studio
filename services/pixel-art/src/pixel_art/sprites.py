"""What the tools made, as people and models think of it: a sprite, an animation, a set of parts. SpriteKiln saves several files for each
of them, and ComfyUI only names the enlarged ones (``itemsOf`` in viewer.js does the same for the page)."""

from __future__ import annotations

import io
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

SHEET = re.compile(r"^(.*_\d{5})_sheet(?:_x(\d+))?\.png$", re.I)
GIF = re.compile(r"^(.*_\d{5})(?:_[A-Za-z0-9-]+?)??(?:_x(\d+))?\.gif$", re.I)
STILL = re.compile(r"^(.*_\d{5}(?:_\d{2})?)(?:_x(\d+))?\.png$", re.I)

PICTURE = 1280       # pixels on the longer side of what a model sees
MOST_FRAMES = 32     # of an animation that it sees


class NoPicture(ValueError):
    """The message is for people and models."""


@dataclass
class Sprite:
    ref: str                    # what a model calls it: the number of the run, a dot, and which of its results
    label: str
    kind: str                   # still, animation, parts, or video
    file: Path                  # with one pixel for each pixel of the sprite
    between: bool = False       # a step on the way, not a result
    sheet: dict[str, Any] | None = None  # the description of an animation's sheet

    @property
    def frames(self) -> list[dict[str, int]]:
        """Where each frame is in the sheet."""
        frames = self.sheet["frames"] if self.sheet else []
        return [f["frame"] for f in (frames.values() if isinstance(frames, dict) else frames)]

    @property
    def rows(self) -> list[str]:
        tags = self.sheet.get("meta", {}).get("frameTags", []) if self.sheet else []
        return [t["name"] for t in tags] if len(tags) > 1 else []

    def open(self) -> Image.Image:
        try:
            with Image.open(self.file) as picture:
                picture.load()
                return picture.convert("RGBA")
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as e:
            raise NoPicture(f"{self.ref} isn't on the disk any more, or can't be read") from e

    def frame(self, number: int) -> Image.Image:
        """One frame, counted from 1."""
        frames, picture = self.frames, self.open()
        if not frames:
            return picture
        if not 1 <= number <= len(frames):
            raise NoPicture(f"{self.ref} has frames 1 to {len(frames)}")
        f = frames[number - 1]
        return picture.crop((f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]))

    def about(self) -> str:
        """In a few words."""
        try:
            picture = self.frame(1)
        except NoPicture as e:
            return str(e)
        words = [f"{picture.width}x{picture.height} pixels"]
        if self.frames:
            words.append(f"{len(self.frames)} frames" + (f" in rows: {', '.join(self.rows)}" if self.rows else ""))
        if max(picture.size) <= 512:
            pixels = picture.getcolors(2**18) or []
            colours = {c[:3] for _, c in pixels if c[3] >= 128}
            words += [f"{len(colours)} colours", "transparent background" if any(c[3] < 128 for _, c in pixels) else "no transparency"]
        return ", ".join(words)


def _inside(root: Path, *parts: str) -> Path | None:
    """A file below a folder, and nothing outside of it."""
    path = root.joinpath(*parts).resolve()
    return path if path.is_relative_to(root.resolve()) else None


def find_file(outputs: Path, previews: Path, output: dict[str, str]) -> Path | None:
    return _inside(outputs if output.get("type") == "output" else previews, output.get("subfolder") or "", output["filename"])


def sprites_of(number: int, outputs: Sequence[dict[str, str]], outputs_dir: Path, previews_dir: Path) -> list[Sprite]:
    """The results first, and then what was only a step on the way."""
    results, steps, seen = [], [], set()
    for output in outputs:
        name, label = output["filename"], output.get("label") or ""
        file = find_file(outputs_dir, previews_dir, output)
        if file is None:
            continue
        if output.get("type") != "output":
            if name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                steps.append(Sprite("", label, "still", file, True))
        elif name == "composite.png":
            results.append(Sprite("", label, "parts", file))
        elif found := SHEET.match(name) or GIF.match(name):
            base = file.with_name(found[1])
            if base in seen:
                continue
            seen.add(base)
            sheet = None
            try:
                sheet = json.loads(base.with_name(base.name + "_sheet.json").read_text("utf-8"))
            except (OSError, ValueError):
                pass
            results.append(Sprite("", label, "animation", base.with_name(base.name + "_sheet.png"), sheet=sheet))
        elif found := STILL.match(name):
            plain = file.with_name(found[1] + ".png")
            results.append(Sprite("", label, "still", plain if plain.is_file() else file))
        else:
            results.append(Sprite("", label, "video" if name.lower().endswith((".webp", ".gif")) else "still", file))
    for i, sprite in enumerate(results + steps, 1):
        sprite.ref = f"{number}.{i}"
    return results + steps


# ---------------------------------------------------------------------------- what a model sees


def _checker(size: tuple[int, int], cell: int = 8) -> Image.Image:
    """What is behind transparent pixels."""
    tile = Image.new("RGB", (2 * cell, 2 * cell), "#c8c8c8")
    ImageDraw.Draw(tile).rectangle((0, 0, cell - 1, cell - 1), "#dedede")
    tile.paste(tile.crop((0, 0, cell, cell)), (cell, cell))
    out = Image.new("RGB", size)
    for y in range(0, size[1], 2 * cell):
        for x in range(0, size[0], 2 * cell):
            out.paste(tile, (x, y))
    return out


def _laid_out(sprite: Sprite) -> list[list[Image.Image]]:
    """The pictures in rows."""
    frames = sprite.frames
    if not frames:
        return [[sprite.open()]]
    picture = sprite.open()
    cut = [picture.crop((f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"])) for f in frames[:MOST_FRAMES]]
    row = max(1, sum(f["y"] == frames[0]["y"] for f in frames))
    if row == len(frames) and row > 8:
        row = 8
    return [cut[i:i + row] for i in range(0, len(cut), row)]


def draw(sprites: Sequence[Sprite], side: int = PICTURE) -> bytes:
    """Sprites under each other, enlarged by whole numbers so that every pixel can be seen, each with its name. As a JPEG."""
    font = ImageFont.load_default(16)
    blocks = [(s, _laid_out(s)) for s in sprites]
    gap, line = 6, 24
    each = max(64, side // len(blocks) - line)
    drawn = []
    for sprite, rows in blocks:
        widest = max(sum(p.width for p in row) for row in rows)
        height = sum(max(p.height for p in row) for row in rows)
        room = side - gap * (max(map(len, rows)) + 1), each - gap * (len(rows) + 1)
        k = min(max(1, room[0]) / widest, max(1, room[1]) / height, 16)
        k = max(1, int(k)) if k >= 1 else k
        resample = Image.Resampling.NEAREST if k >= 1 else Image.Resampling.LANCZOS
        big = [[p.resize((max(1, round(p.width * k)), max(1, round(p.height * k))), resample) for p in row] for row in rows]
        size = max(sum(p.width + gap for p in row) for row in big) + gap, sum(max(p.height for p in row) + gap for row in big) + gap
        block = Image.new("RGB", (max(size[0], 260), size[1] + line), "white")
        ImageDraw.Draw(block).text((gap, 2), f"{sprite.ref} {sprite.label}" + (f"  (enlarged {k}x)" if isinstance(k, int) and k > 1 else ""), "black", font)
        y = line + gap
        for row in big:
            x = gap
            for p in row:
                block.paste(Image.composite(p.convert("RGB"), _checker(p.size), p.getchannel("A")), (x, y))
                x += p.width + gap
            y += max(p.height for p in row) + gap
        drawn.append(block)
    out = Image.new("RGB", (max(b.width for b in drawn), sum(b.height for b in drawn)), "white")
    y = 0
    for block in drawn:
        out.paste(block, (0, y))
        y += block.height
    out.thumbnail((side, side))
    data = io.BytesIO()
    out.save(data, "JPEG", quality=92)
    return data.getvalue()
