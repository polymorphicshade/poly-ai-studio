"""The pictures that people and models speak of, and how a tool gets them: 12.1 is the first result of run 12, 12.1#3 its third frame, and
everything else is a file in the input folder, such as a picture that somebody attached."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from PIL import Image

from .queue import ACTIVE, Queue
from .sprites import NoPicture, Sprite
from .tools import Field, Tool, ToolProblem, is_link

REF = re.compile(r"^(?:run\s*)?(\d+)(?:\.(\d+))?(?:#(\d+))?$", re.I)


class Pictures:
    def __init__(self, queue: Queue):
        self.queue, self.folder = queue, queue.config.input_dir

    def find(self, name: str) -> tuple[Sprite, int | None]:
        """What a name stands for, and the frame if it names one. Raises NoPicture."""
        name = str(name).strip()
        if not (found := REF.match(name)):
            file = (self.folder / name.removeprefix("input:")).resolve()
            if not file.is_relative_to(self.folder.resolve()) or not file.is_file():
                raise NoPicture(f"There is no picture {name}")
            return Sprite(file.name, "", "still", file), None
        run = self.queue.get(found[1])
        if run is None:
            raise NoPicture(f"There is no run {found[1]}, or it was removed from the history")
        if run["status"] in ACTIVE:
            raise NoPicture(f"Run {found[1]} isn't done yet")
        sprites = self.queue.sprites(run)
        number = int(found[2] or 1)
        if not 1 <= number <= len(sprites):
            raise NoPicture(f"Run {found[1]} has {f'pictures {found[1]}.1 to {found[1]}.{len(sprites)}' if sprites else 'no pictures'}")
        return sprites[number - 1], int(found[3]) if found[3] else None

    def ready(self, tool: Tool, given: Mapping[str, str], settings: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, Any]]:
        """Puts the pictures for a tool into the input folder. Returns their files by field, and the settings, with the rows and columns
        of a sheet if nobody has given them. A tool that slices sheets gets all frames of an animation, and the others only one."""
        files, settings = {}, dict(settings)
        for key, name in given.items():
            f = next((f for f in tool.pictures if f.key == key), None) or _by_label(tool, key)
            sprite, number = self.find(name)
            if sprite.file.parent.resolve() == self.folder.resolve():
                files[f.key] = sprite.file.name
                continue
            stem = f"run_{sprite.ref.replace('.', '_')}_{self.queue.get(sprite.ref.partition('.')[0])['pid'][:4]}"
            if sprite.frames and number is None and (slicers := _slicers(tool, f)):
                picture, stem = sprite.open(), f"{stem}_sheet"
                first = sprite.frames[0]
                layout = {"rows": round(picture.height / first["h"]), "columns": round(picture.width / first["w"])}
                there = {f.key for f in tool.fields}
                said = {tool.find(name).key for name in settings}
                settings |= {f"{n}.{k}": v for n in slicers for k, v in layout.items() if f"{n}.{k}" in there - said}
            else:
                picture = sprite.frame(number or 1)
                stem += f"_f{number or 1}" if sprite.frames else ""
            files[f.key] = self._store(picture, stem)
        return files, settings

    def _store(self, picture: Image.Image, stem: str) -> str:
        self.folder.mkdir(parents=True, exist_ok=True)
        picture.save(self.folder / f"{stem}.png")
        return f"{stem}.png"

    def files(self) -> list[Path]:
        """What is in the input folder, the newest first."""
        there = [f for f in self.folder.glob("*.*") if f.is_file() and not f.name.startswith((".", "run_", "spritekiln_example"))] if self.folder.is_dir() else []
        return sorted(there, key=lambda f: f.stat().st_mtime, reverse=True)


def _by_label(tool: Tool, name: str) -> Field:
    found = [f for f in tool.pictures if name.strip().lower() in (f.label.lower(), f.node)]
    if len(found) != 1:
        raise ToolProblem(f"Tool {tool.number} " + (f"takes these pictures: {', '.join(f'{f.key} ({f.label})' for f in tool.pictures)}" if tool.pictures else "takes no pictures"))
    return found[0]


def _slicers(tool: Tool, f: Field) -> list[str]:
    """The nodes that cut a picture into frames."""
    out, todo, seen = [], [f.node], set()
    while todo:
        source = todo.pop()
        for number, node in tool.graph.items():
            if number in seen or not any(is_link(v) and v[0] == source for v in node["inputs"].values()):
                continue
            seen.add(number)
            if node["class_type"] == "SK_SliceSheet":
                out.append(number)
            elif node["class_type"] in ("JoinImageWithAlpha", "ImageScale"):  # the picture itself, still
                todo.append(number)
    return out
