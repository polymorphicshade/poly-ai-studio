"""Pixel art for a game. The Pixel Art service makes it: a model there uses SpriteKiln's tools until the result is good. One order can be for
several things that belong together. Animations come with a SpriteFrames resource, so that a scene can play them right away."""

from __future__ import annotations

import asyncio
import json
import re
import struct
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .assets import Asking, Assets, Files, said
from .gateway import GatewayError
from .models import slug
from .store import Busy, NotFound, write_into

RUNS = "/api/pixel-art/runs"
PNG = b"\x89PNG\r\n\x1a\n"
MOST = 50 * 2**20
MOST_PICTURES = 16   # of one order
MOST_ATTACHED = 8    # what the Pixel Art service takes at once
RESULT = re.compile(r"\bresults?\b[\s:*_`]*((?:\d+\.\d+(?:#\d+)?[\s,;*_`]*(?:and\s+)?)+)", re.I)
ENDING = """When you are done, end your answer with a line that names all finished pictures of this order, in the order in which they were asked for{again}. An animation is one picture. Write it exactly like this:
Result: 12.1, 13.1"""
RULES = """This is an order from a game that is made with Godot. The pictures go right into the game, and nobody looks at the page in the meantime: what is open or selected there has nothing to do with this order. Don't open tools or show pictures there.

What it is: {name}
{description}
{start}
What the game needs:
- Everything that is described, and nothing else. If it is more than one thing, make all of them in the same style, and at sizes that suit each other.
- A transparent background, except for tiles, textures and backgrounds.
- Pixel art, unless it says something else.
- In the text before the last line, say in one or two sentences what the game's developer has to know, such as which way the frames of a sheet look.

"""


def results(text: str) -> list[str]:
    """The pictures that a model named at the end of its answer, such as 12.1."""
    found = [m[1] for m in RESULT.finditer(text or "")]
    return list(dict.fromkeys(re.findall(r"\d+\.\d+", found[-1]))) if found else []


def size_of(png: bytes) -> tuple[int, int]:
    if not png.startswith(PNG) or png[12:16] != b"IHDR" or len(png) > MOST:
        raise GatewayError("Pixel Art made something else than a sprite, such as a video")
    return struct.unpack(">II", png[16:24])


def sprite_frames(texture: str, layout: dict[str, Any]) -> tuple[str, dict[str, int], tuple[int, int]]:
    """A SpriteFrames resource for a sheet that is described as Aseprite does it. Also how many frames each animation has, and the size of a frame.
    A sheet with one animation has it as "default", which is what an AnimatedSprite2D plays at first."""
    frames = layout["frames"]
    frames = list(frames.values() if isinstance(frames, dict) else frames)
    places = [tuple(int(f["frame"][k]) for k in "xywh") for f in frames]
    lasts = [max(1.0, float(f.get("duration") or 100)) for f in frames]
    tags = (layout.get("meta") or {}).get("frameTags") or []
    parts: dict[str, range] = {}
    for tag in tags if len(tags) > 1 else []:
        name = re.sub(r"[^\w-]+", "_", str(tag["name"])).strip("_") or "row"
        while name in parts:
            name += "_"
        parts[name] = range(max(0, int(tag["from"])), min(len(frames), int(tag["to"]) + 1))
    parts = {name: numbers for name, numbers in parts.items() if numbers} or {"default": range(len(frames))}
    if not frames:
        raise ValueError("a sheet without frames")
    out = [f'[gd_resource type="SpriteFrames" format=3]\n\n[ext_resource type="Texture2D" path="res://{texture}" id="1"]\n']
    for number in sorted({n for numbers in parts.values() for n in numbers}):
        out.append(f'[sub_resource type="AtlasTexture" id="f{number}"]\natlas = ExtResource("1")\nregion = Rect2({", ".join(map(str, places[number]))})\n')
    animations = []
    for name, numbers in parts.items():
        first = lasts[numbers[0]]
        shown = ", ".join(f'{{\n"duration": {round(lasts[n] / first, 3)},\n"texture": SubResource("f{n}")\n}}' for n in numbers)
        animations.append(f'{{\n"frames": [{shown}],\n"loop": 1,\n"name": &{json.dumps(name, ensure_ascii=False)},\n"speed": {round(1000 / first, 3)}\n}}')
    out.append(f"[resource]\nanimations = [{', '.join(animations)}]\n")
    return "\n".join(out), {name: len(numbers) for name, numbers in parts.items()}, (places[0][2], places[0][3])


class Sprites(Assets):
    """Each has ``pictures``: ``name`` (the file), ``run`` and ``number`` (where it is from), its size, and for animations ``frames`` (another file) and ``animations``.
    What was made is also kept beside the game: the Pixel Art service forgets old runs, and nothing that an agent has changed goes there."""
    kind, one, folder, projects, tab = "sprites", "sprite", "pixel_art", "/api/pixel-art/projects", "Pixel Art"
    shows = (*Assets.shows, "note")

    def _more(self, item):
        return {"pictures": [{"file": f"{self.folder}/{p['name']}", "width": p["width"], "height": p["height"], "frames": p["frames"] and f"{self.folder}/{p['frames']}", "animations": p["animations"]}
                             for p in item.get("pictures") or []]}

    def file(self, game: dict[str, Any], name: str, number: int) -> Path:
        """One of its pictures, counted from 1, as it was made."""
        pictures = self.get(game, name).get("pictures") or []
        if not 1 <= number <= len(pictures) or not (file := self._kept(game) / pictures[number - 1]["name"]).is_file():
            raise NotFound("There is no such picture")
        return file

    def _kept(self, game: dict[str, Any]) -> Path:
        return self.store.place(game) / "sprites"

    # ------------------------------------------------------------------ what can be asked for

    def order(self, game: dict[str, Any], name: str, description: str, like: str = "") -> dict[str, Any]:
        """``like``: another one of this game to start from, such as the character that this one shows from another side."""
        pattern = self.get(game, slug(like, self.one)) if like else None
        if pattern and not pattern.get("pictures"):
            if pattern["state"] == "building":
                raise Busy(f"{pattern['name']} is still being made. Wait until it is done, and then order what should look like it")
            raise NotFound(f"There is no picture of {pattern['name']}")
        beginning = [dict(p) for p in pattern["pictures"]] if pattern else []

        def asking(item: dict[str, Any]) -> Asking:
            async def ask(is_new: bool) -> tuple[str, Files]:
                before = item.get("pictures") or []
                old, files = await self._names(game, before)
                new, more = await self._names(game, beginning)
                files = [*files, *(f for f in more if f not in files)][:MOST_ATTACHED]
                start = [f"This is what there is so far, and what should be changed: {old}"] if old else []
                start += [f"Start from this picture, so that it stays the same character or thing: {new}"] if new else []
                again = ", also those that stay as they are" if before else ""
                if is_new:
                    text = RULES.format(name=item["name"], description=description, start="".join(f"{s}\n" for s in start))
                else:
                    text = "\n\n".join([description, *start, ""])
                return text + ENDING.format(again=again), files
            return ask

        return self._order(game, name, description, asking)

    async def _names(self, game: dict[str, Any], pictures: list[dict[str, Any]]) -> tuple[str, Files]:
        """What to call pictures in the Pixel Art service. Those of runs that it has forgotten come along as files."""
        names, files = [], []
        for picture in pictures:
            try:
                run = await self.gateway.json("GET", f"{RUNS}/{picture['run']}")
                names.append(f"{run['number']}.{picture['number']}")
                continue
            except GatewayError as e:
                if e.status != 404:
                    raise
            data = await asyncio.to_thread((self._kept(game) / picture["name"]).read_bytes)
            files.append(("files", (picture["name"], data, "image/png")))
            count = sum(picture["animations"].values())
            names.append(f"the attached file {picture['name']}" + (f" (a sheet of {count} frames, each {picture['width']}x{picture['height']} pixels)" if count else ""))
        return ", ".join(names), files

    async def take(self, game: dict[str, Any], name: str, picture: str) -> dict[str, Any]:
        """Something that was made in the Pixel Art tab, by its name there, such as 12.1."""
        self._free(game, name)
        found = await self._find([picture])
        item = self._free(game, name) or self._new(game, name)
        item |= {"project": None, "description": "", "note": "", "state": "building", "error": None, "updated": time.time()}
        await self._or_fail(game, item, self._put(game, item, found))
        return item

    # ------------------------------------------------------------------ what comes of it

    def _version(self, item, project):
        return [f"{p['run']}.{p['number']}" for p in item.get("pictures") or []]

    async def _done(self, game, item, project):
        found = await self._made(project)
        if not found or [f"{run['id']}.{number}" for run, number, _ in found] == item["version"]:
            return self._ended(game, item, project["run"].get("error") or said(project) or "Nothing was made")
        await self._keep(game, item, project, found)

    async def _fetch(self, game, item):
        project = await self.gateway.json("GET", f"{self.projects}/{item['project']}")
        if project["run"]["state"] != "idle":
            raise GatewayError("The Pixel Art service is still working on it", 409)
        if not (found := await self._made(project)):
            raise GatewayError("There are no pictures in the last answer in its project", 404)
        await self._keep(game, item, project, found)

    async def _keep(self, game: dict[str, Any], item: dict[str, Any], project: dict[str, Any], found: list[tuple[dict[str, Any], int, dict[str, Any]]]) -> None:
        item["note"] = RESULT.sub("", project["chat"][-1].get("text") or "").strip(" \n*`")[:1000]
        await self._put(game, item, found)

    async def _made(self, project: dict[str, Any]) -> list[tuple[dict[str, Any], int, dict[str, Any]]]:
        """The runs, numbers and descriptions of the pictures that the last answer is about: those it names, or else what was made last for it."""
        answer = project["chat"][-1] if project["chat"] else {}
        if answer.get("role") != "assistant":  # the service was restarted in the middle of it
            return []
        try:
            if found := await self._find(results(answer.get("text") or "")):
                return found
        except NotFound:
            pass  # it made a mistake with the names
        for made in reversed(answer.get("runs") or []):
            try:
                run = await self.gateway.json("GET", f"{RUNS}/{made['id']}")
            except GatewayError as e:
                if e.status != 404:
                    raise
                continue
            if found := [(run, i, s) for i, s in enumerate(run["sprites"], 1) if not s["step"]]:
                return found[:MOST_PICTURES]
        return []

    async def _find(self, names: list[str]) -> list[tuple[dict[str, Any], int, dict[str, Any]]]:
        runs, found = {}, []
        for name in names[:MOST_PICTURES]:
            of = name.partition(".")[0]
            try:
                run = runs[of] = runs.get(of) or await self.gateway.json("GET", f"{RUNS}/{of}")
            except GatewayError as e:
                if e.status != 404:
                    raise
                raise NotFound(f"There is no picture {name} in the Pixel Art tab, or it was removed from its history") from e
            place = next((i for i, s in enumerate(run["sprites"], 1) if s["name"] == name), None)
            if place is None:
                raise NotFound(f"There is no picture {name} in the Pixel Art tab")
            found.append((run, place, run["sprites"][place - 1]))
        return found

    async def _put(self, game: dict[str, Any], item: dict[str, Any], found: list[tuple[dict[str, Any], int, dict[str, Any]]]) -> None:
        """All of them are there before the first one is written."""
        pictures, contents = [], {}
        for i, (run, number, about) in enumerate(found, 1):
            stem = item["slug"] + (f"_{i}" if len(found) > 1 else "")  # there is no _ in a slug, so it can't be the name of another one
            data = (await self.gateway.ask("GET", f"{RUNS}/{run['id']}/sprites/{number}", timeout=600)).content
            width, height = size_of(data)
            picture = {"name": f"{stem}.png", "run": run["id"], "number": number, "width": width, "height": height, "frames": None, "animations": {}}
            contents[picture["name"]] = data
            if described := next((f for f in about["files"] if f.endswith("_sheet.json")), None):
                layout = await self.gateway.json("GET", f"{RUNS}/{run['id']}/files/{quote(described.partition('/files/')[2])}")
                try:
                    text, animations, (width, height) = sprite_frames(f"{self.folder}/{stem}.png", layout)
                except (KeyError, TypeError, ValueError, AttributeError) as e:
                    raise GatewayError(f"The description of {about['name']} makes no sense") from e
                picture |= {"frames": f"{stem}.tres", "animations": animations, "width": width, "height": height}
                contents[picture["frames"]] = text.encode()
            pictures.append(picture)
        await asyncio.to_thread(self._write, game, contents)
        before, item["pictures"] = item.get("pictures") or [], pictures
        await self._delete(game, {"pictures": before}, set(contents))
        self._ended(game, item, None)

    def _write(self, game: dict[str, Any], contents: dict[str, bytes]) -> None:
        kept = self._kept(game)
        kept.mkdir(exist_ok=True)
        for name, data in contents.items():
            write_into(self.store.place(game) / "project", self.folder, name, data)
            if name.endswith(".png"):
                (kept / name).write_bytes(data)

    async def _delete(self, game, item, but: set[str] | frozenset[str] = frozenset()):
        def delete() -> None:
            for name in {n for p in item.get("pictures") or [] for n in (p["name"], p["frames"]) if n} - but:
                for file in (name, *((f"{name}.import",) if name.endswith(".png") else ())):
                    write_into(self.store.place(game) / "project", self.folder, file, None)
                (self._kept(game) / name).unlink(missing_ok=True)

        await asyncio.to_thread(delete)
