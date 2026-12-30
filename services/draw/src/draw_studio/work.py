"""What a model can do in ExcaliDash, and what it is told about it."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from studio_common.agent import Report, ToolError, image, text, tool
from studio_common.chats import Chat
from studio_common.runs import Job, Stopped, finished

from . import picture
from .excalidash import Conflict, DashError, ExcaliDash
from .scene import HEADS, TYPES, Scene, SceneError, restored

MOST_SHOWN = 40_000  # characters of a drawing
TRIES = 6            # when somebody draws at the same time

SYSTEM = """You draw in Excalidraw for someone who describes what they want: diagrams, wireframes, flowcharts, mind maps, sketches. You work through tools. The user has the drawing open, sees every change as you make it, and may draw at the same time.

How to work:
- Begin with what is there: <drawing> has it. Do what was asked and leave the rest alone. If something is open, choose what suits the drawing and mention it at the end. Don't ask questions: nobody can answer before you are done.
- Plan the layout first: how large each part is, how they line up, and where free room is. Then draw with edit_drawing, one screen or part of a diagram in each call, with all of its elements.
- {look}
- When it is done, answer in one to three sentences: what is there now, and what may still be worth changing. No lists of elements, no coordinates.

Coordinates:
- x goes to the right and y goes down. x and y are the top left corner of an element, width and height its size, all in pixels.
- A frame is a named area, such as one screen or one diagram. The x, y and points of everything in a frame count from the top left corner of that frame, so 0, 0 is its corner. A frame cuts off what sticks out.
- Several things that belong together, such as the screens of an app or three variants of a diagram, go into one drawing, each in a frame of its own, next to each other in reading order with 100 to 200 pixels between them. Make another drawing only if the user asks for separate ones.

What makes a good drawing:
- A grid: the same margins, gaps and sizes for things of the same kind. Nothing overlaps unless it is meant to, and nothing touches the edge of its frame.
- Put text into the shape that it belongs to with the shape's own text. It is centred and wraps by itself. Use text elements for headings and for text without a box, and leave room: a letter is about 0.6 times as wide as the font size, and a line 1.25 times as high.
- Join shapes with arrows that have from and to, so that they stay joined when somebody moves the shapes. Leave at least 60 pixels between joined shapes, and more if the arrow has a text.
- Font sizes: 28 to 36 for titles, 20 for normal text, 16 for small print. Few colours, each with a meaning. Good fills are #a5d8ff, #b2f2bb, #ffec99, #ffc9c9, #d0bfff and #e9ecef, with the strokes #1971c2, #2f9e44, #f08c00, #e03131, #6741d9 and #343a40.
- Wireframes: a phone is a frame of 390 by 844, a tablet 820 by 1180, a desktop page 1280 by 800. Real words instead of placeholder text. Pictures are a box with two crossing lines, icons a small shape or a single letter, buttons a rounded rectangle with text, inputs a rectangle with grey text at the left (align left). Use font normal and sketchy false if it should look clean.
- Flowcharts: ellipses begin and end, rectangles are steps, diamonds are questions with the answers on their arrows. One direction, top to bottom or left to right."""
LOOK = "Look at the result with the look tool after every larger step, and correct what is wrong: text that is cut off or too close to an edge, things that overlap or aren't in line, arrows through shapes. Never finish without having looked at the last change."
BLIND = "You can't see pictures. Calculate where things have to be, and check with read_drawing that nothing overlaps or sticks out."

DRAWING = {"type": "string", "description": "The id of the drawing. Leave it out for the one that the user has open"}
COLOR = "A colour such as #1971c2, or transparent"
ELEMENT = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "A short name with letters, digits and -, such as login-button. If it exists, that element is changed, and what you leave out stays as it is. If not, it is a new one"},
        "type": {"type": "string", "enum": list(TYPES), "description": "Needed for new ones"},
        "x": {"type": "number", "description": "Not for lines and arrows, which have points"},
        "y": {"type": "number"},
        "width": {"type": "number", "description": "Not needed for text, which is as wide as it has to be. With it, the text wraps"},
        "height": {"type": "number", "description": "Not for text"},
        "text": {"type": "string", "description": "What a text says, what is written in a shape or on an arrow, or the name of a frame. Empty takes it away"},
        "font_size": {"type": "number", "description": "20 unless you say something else"},
        "font": {"type": "string", "enum": ["hand", "normal", "code"], "description": "hand looks handwritten and is the usual one"},
        "align": {"type": "string", "enum": ["left", "center", "right"]},
        "valign": {"type": "string", "enum": ["top", "middle", "bottom"], "description": "Of the text in a shape"},
        "text_color": {"type": "string", "description": "Of the text in a shape. The colour of a text element is its stroke"},
        "stroke": {"type": "string", "description": COLOR},
        "fill": {"type": "string", "description": COLOR},
        "fill_style": {"type": "string", "enum": ["solid", "hachure", "cross-hatch", "zigzag"]},
        "stroke_width": {"type": "number", "description": "1, 2 or 4. 2 unless you say something else"},
        "stroke_style": {"type": "string", "enum": ["solid", "dashed", "dotted"]},
        "sketchy": {"type": "boolean", "description": "false for exact lines instead of ones that look drawn by hand"},
        "rounded": {"type": "boolean", "description": "Rounded corners, or a curved line. true unless you say something else"},
        "opacity": {"type": "number", "description": "0 to 100"},
        "angle": {"type": "number", "description": "Degrees, clockwise"},
        "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}, "description": "Of a line or arrow, such as [[0, 0], [100, 0], [100, 50]]. With from and to, only the corners between them, if there are any"},
        "from": {"type": "string", "description": "The id of the shape at which an arrow begins"},
        "to": {"type": "string", "description": "The id of the shape at which it ends"},
        "start_head": {"type": "string", "enum": list(HEADS)},
        "end_head": {"type": "string", "enum": list(HEADS), "description": "arrow unless you say something else"},
        "frame": {"type": "string", "description": "The id of the frame it is in. Its x, y and points count from the corner of that frame. Empty: no frame"},
        "group": {"type": "string", "description": "Elements with the same group are selected and moved together"},
        "link": {"type": "string", "description": "A web address"},
        "layer": {"type": "string", "enum": ["front", "back"], "description": "Moves it above or below everything else. New elements are above the others, in the order in which you give them"},
    },
    "required": ["id"],
}
EDIT = tool("edit_drawing", "Adds, changes, moves and deletes elements, all at once. Elements that can't be drawn are left out, and you are told why.", {
    "title": {"type": "string", "description": "What it does, for the user, in a few words, e.g. \"Draw the login screen\""},
    "drawing": DRAWING,
    "put": {"type": "array", "items": ELEMENT, "description": "Elements to add or change"},
    "move": {"type": "array", "items": {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "string"}}, "dx": {"type": "number"}, "dy": {"type": "number"}}, "required": ["ids", "dx", "dy"]},
             "description": "Moves elements by a distance. A frame takes along what is in it"},
    "delete": {"type": "array", "items": {"type": "string"}, "description": "Ids of elements to delete. With a frame, everything in it is deleted"},
    "background": {"type": "string", "description": "The colour behind everything. White unless somebody chose another one"},
}, ["title"])
READ = tool("read_drawing", "Lists the elements of a drawing as they are now, in the order in which they lie above each other. Left out is what has its usual value.", {
    "drawing": DRAWING, "only": {"type": "array", "items": {"type": "string"}, "description": "Ids of elements or frames, for a part of a large drawing"}}, [])
LOOK_TOOL = tool("look", "Shows you a picture of the drawing. The lettering is another one than in the browser, but it takes the same room.", {
    "drawing": DRAWING, "around": {"type": "array", "items": {"type": "string"}, "description": "Ids of elements or frames to look at closely. Leave it out for everything"}}, [])
LIST = tool("list_drawings", "Lists all of the user's drawings, with their ids and names.")
CREATE = tool("create_drawing", "Makes another, empty drawing. Only if the user wants separate ones.", {"name": {"type": "string", "description": "A short name that says what is in it"}})
RENAME = tool("rename_drawing", "Gives a drawing another name.", {"drawing": DRAWING, "name": {"type": "string"}}, ["name"])


def _strings(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ToolError(f"{name} has to be a list of ids")
    return value


def _list(value: Any, name: str) -> list[Any]:
    if isinstance(value, str) and value.strip():  # some models put JSON into a text
        try:
            value = json.loads(value)
        except ValueError as e:
            raise ToolError(f"{name} has to be a list, not a text") from e
    if value and not isinstance(value, list):
        value = [value]
    return value or []


def listed(elements: list[dict[str, Any]]) -> str:
    """One element in each line, as many as there is room for."""
    lines, size = [], 0
    for i, element in enumerate(elements):
        line = json.dumps(element, ensure_ascii=False)
        if (size := size + len(line) + 1) > MOST_SHOWN:
            frames = ", ".join(e["id"] for e in elements if e["type"] == "frame")
            lines.append(f"… and {len(elements) - i} more. Use read_drawing with only to see a part" + (f". The frames are {frames}"[:2000] if frames else ""))
            break
        lines.append(line)
    return "\n".join(lines)


class Undo:
    """Drawings as they were before a request: a file for each."""

    def __init__(self, folder: Path):
        self.folder = folder

    def keep(self, entry: str, scenes: dict[str, dict[str, Any] | None]) -> None:
        """``None``: a drawing that wasn't there."""
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / f"{entry}.json").write_text(json.dumps(scenes), "utf-8")
        for old in sorted(self.folder.glob("*.json"), key=lambda f: f.stat().st_mtime)[:-20]:
            old.unlink(missing_ok=True)

    def get(self, entry: str) -> dict[str, dict[str, Any] | None] | None:
        file = self.folder / f"{entry}.json"
        return json.loads(file.read_text("utf-8")) if entry.isalnum() and file.is_file() else None

    def drop(self, entry: str) -> None:
        (self.folder / f"{entry}.json").unlink(missing_ok=True)


async def change(dash: ExcaliDash, drawing_id: str, work: Callable[[dict[str, Any]], tuple[list[dict[str, Any]], dict[str, Any] | None] | None]) -> dict[str, Any]:
    """Stores what ``work`` makes of a drawing, again if somebody was faster. Returns the drawing as it was before."""
    for n in range(TRIES):
        drawing = await dash.get(drawing_id)
        new = work(drawing)
        if new is None:
            return drawing
        try:
            await dash.store(drawing_id, drawing["version"], *new)
            return drawing
        except Conflict:
            await asyncio.sleep(0.2 * (n + 1))
    raise DashError("Somebody else keeps changing this drawing", 409)


class DrawingJob(Job):
    def __init__(self, dash: ExcaliDash, chat: Chat, undo: Undo, drawing_id: str):
        self.dash, self.chat, self.undo, self.open = dash, chat, undo, drawing_id
        self.before: dict[str, dict[str, Any] | None] = {}  # of the drawings that were changed
        self.names: dict[str, str] = {}

    async def begin(self):
        try:
            drawing = await self.dash.get(self.open)
        except DashError as e:
            raise Stopped(str(e)) from e
        self.names[self.open] = drawing["name"]
        scene = Scene(drawing["elements"])
        said = listed(scene.describe())
        known = [text(f'<drawing id="{self.open}" name={json.dumps(drawing["name"], ensure_ascii=False)}>\n{said or "It is empty."}\n</drawing>')]
        if said and self.chat.settings.sees:
            known += [text("This is what it looks like now:"), image(await self._picture(drawing, scene, None))]
        system = SYSTEM.replace("{look}", LOOK if self.chat.settings.sees else BLIND)
        return system, [EDIT, READ, *([LOOK_TOOL] if self.chat.settings.sees else []), LIST, CREATE, RENAME], known

    async def use(self, name: str, given: dict[str, Any], report: Report):
        drawing_id = given.get("drawing") or self.open
        if not isinstance(drawing_id, str):
            raise ToolError("drawing has to be an id")
        try:
            match name:
                case "edit_drawing":
                    return await self._edit(drawing_id, given, report)
                case "read_drawing":
                    report(doing="Read the drawing")
                    drawing = await self.dash.get(drawing_id)
                    return listed(Scene(drawing["elements"]).describe(_strings(given.get("only"), "only") or None)) or "There is nothing."
                case "look" if self.chat.settings.sees:
                    report(doing="Look at the drawing")
                    drawing = await self.dash.get(drawing_id)
                    jpeg = await self._picture(drawing, Scene(drawing["elements"]), _strings(given.get("around"), "around"))
                    report(step={"kind": "look", "text": drawing["name"], "image": self.chat.add_image(jpeg), "ok": True})
                    return [image(jpeg)]
                case "list_drawings":
                    report(doing="List the drawings")
                    return "\n".join(json.dumps({"id": d["id"], "name": d["name"]}, ensure_ascii=False) for d in await self.dash.list())
                case "create_drawing":
                    title = self._name(given)
                    report(doing=f"Create {title}")
                    made = await finished(self._create(title))
                    report(step={"kind": "do", "text": f"Create the drawing {title}", "ok": True})
                    return f"Its id is {made}"
                case "rename_drawing":
                    title = self._name(given)
                    await self.dash.rename(drawing_id, title)
                    self.names[drawing_id] = title
                    report(step={"kind": "do", "text": f"Call the drawing {title}", "ok": True})
                    return "Done."
        except DashError as e:
            if e.status in (404, 409):
                raise ToolError(str(e)) from e
            raise Stopped(str(e)) from e
        except picture.NothingThere as e:
            raise ToolError(str(e)) from e
        raise ToolError(f"There is no tool called {name}")

    @staticmethod
    def _name(given: dict[str, Any]) -> str:
        name = " ".join(str(given.get("name") or "").split())[:100]
        if not name:
            raise ToolError("The name is missing")
        return name

    async def _create(self, name: str) -> str:
        made = await self.dash.create(name)
        self.before[made["id"]], self.names[made["id"]] = None, name
        return made["id"]

    @staticmethod
    async def _picture(drawing: dict[str, Any], scene: Scene, around: list[str] | None) -> bytes:
        some = None
        if around:
            some = [e for name in around if (found := scene.get(name)) for e in (found, *(scene.contents(name) if found["type"] == "frame" else ()))]
            if not some:
                raise ToolError(f"There is no {', '.join(around)}")
        return await asyncio.to_thread(picture.draw, scene.elements, (drawing.get("appState") or {}).get("viewBackgroundColor") or "#ffffff", some)

    async def _edit(self, drawing_id: str, given: dict[str, Any], report: Report) -> str:
        title = str(given.get("title") or "Change the drawing")[:120]
        put, move, delete = (_list(given.get(key), key) for key in ("put", "move", "delete"))
        background = given.get("background")
        if not (put or move or delete or background):
            raise ToolError("There is nothing to do: give it put, move, delete or background")
        report(doing=title)
        notes: list[str] = []
        problems: list[str] = []
        stored = False

        def work(drawing: dict[str, Any]):
            nonlocal notes, problems, stored
            scene, state = Scene(drawing["elements"]), None
            notes, problems = scene.edit(put, delete, move)
            if background:
                if not isinstance(background, str):
                    raise SceneError("background has to be a colour")
                state = {**(drawing.get("appState") or {}), "viewBackgroundColor": background}
            stored = scene.changed or state is not None
            return (scene.result(), state) if stored else None

        try:
            before = await finished(change(self.dash, drawing_id, work))
        except SceneError as e:
            report(step={"kind": "do", "text": title, "output": str(e), "ok": False})
            raise ToolError(f"{e}. Nothing was changed.") from e
        self.names[drawing_id] = before["name"]
        if stored:
            self.before.setdefault(drawing_id, {"elements": before["elements"], "appState": before.get("appState") or {}})
        report(step={"kind": "do", "text": title, "output": "\n".join(problems), "ok": not problems})
        if not stored:
            raise ToolError("\n- ".join(["Nothing was changed.", *problems]))
        said = ["Done, except for:" if problems else "Done.", *(f"- {p}" for p in problems)]
        return "\n".join([*said, "Notes:", *(f"- {n}" for n in notes[:40])] if notes else said)

    async def end(self, entry: dict[str, Any]) -> None:
        if self.before:
            entry["undo"] = uuid.uuid4().hex[:12]
            self.undo.keep(entry["undo"], self.before)
            entry["drawings"] = [{"id": i, "name": self.names.get(i, "")} for i in self.before]


async def take_back(dash: ExcaliDash, scenes: dict[str, dict[str, Any] | None]) -> dict[str, dict[str, Any] | None]:
    """Makes drawings what they were. Returns what they were until now."""
    now: dict[str, dict[str, Any] | None] = {}
    for drawing_id, scene in scenes.items():
        try:
            if scene is None:  # it was made since
                await dash.discard(drawing_id)
                continue
            old = await change(dash, drawing_id, lambda drawing, scene=scene: (restored(scene["elements"], drawing["elements"]), scene["appState"]))
            now[drawing_id] = {"elements": old["elements"], "appState": old.get("appState") or {}}
        except DashError as e:
            if e.status != 404:
                raise
    return now
