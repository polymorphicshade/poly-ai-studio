"""What is in a drawing, in few words for a model, and back into what Excalidraw stores.

Excalidraw has some thirty values for each element: a label is an element of its own, an arrow knows the shapes it joins and they
know the arrow. Models are shown, and write, only what a person would say about it: {"id": "ok", "type": "rectangle", "x": 0, "y": 0,
"width": 120, "height": 40, "text": "OK"}. What they leave out stays as it is, or is what Excalidraw begins with."""

from __future__ import annotations

import copy
import math
import random
import re
import time
import uuid
from collections.abc import Iterable
from typing import Any

from . import lettering
from .order import put_in_order

SHAPES = ("rectangle", "ellipse", "diamond")
LINES = ("arrow", "line")
TYPES = (*SHAPES, "text", *LINES, "frame")
JOINABLE = (*SHAPES, "text", "frame", "image", "magicframe", "embeddable", "iframe")
KEYS = {"id", "type", "x", "y", "width", "height", "text", "stroke", "fill", "fill_style", "stroke_width", "stroke_style", "sketchy", "rounded", "opacity", "angle", "text_color", "font_size",
        "font", "align", "valign", "points", "from", "to", "start_head", "end_head", "frame", "group", "link", "layer"}
HEADS = {"none": None, "arrow": "arrow", "triangle": "triangle", "dot": "dot", "circle": "circle", "bar": "bar", "diamond": "diamond", "one": "crowfoot_one", "many": "crowfoot_many", "one_or_many": "crowfoot_one_or_many"}
INK, NO_FILL, FONT_SIZE = "#1e1e1e", "transparent", 20
PADDING, GAP = 5, 5     # around a label, and between an arrow and what it points at
FARTHEST = 1_000_000
MOST_ELEMENTS, MOST_TEXT = 10_000, 10_000
COLOR = re.compile(r"#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})|[a-z]{3,30}", re.I)

Element = dict[str, Any]
Point = tuple[float, float]


class SceneError(ValueError):
    """This can't be drawn. The message is for the model."""


def _number(value: Any, name: str, low: float = -FARTHEST, high: float = FARTHEST) -> float:
    if isinstance(value, str) and re.fullmatch(r"-?\d+(\.\d+)?", value):  # some models write "10"
        value = float(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise SceneError(f"{name} has to be a number from {low:g} to {high:g}")
    return float(value)


def _choice(value: Any, name: str, choices: Iterable[str]) -> str:
    if value not in tuple(choices):
        raise SceneError(f"{name} has to be one of {', '.join(choices)}")
    return value


def _color(value: Any, name: str) -> str:
    if not isinstance(value, str) or not COLOR.fullmatch(value):
        raise SceneError(f"{name} has to be a colour like #1971c2, or transparent")
    return value.lower()


def _tidy(value: Any) -> Any:
    """Numbers as short as they can be."""
    return round(value) if isinstance(value, (int, float)) and abs(value - round(value)) < 0.05 else round(value, 1)


def touch(element: Element) -> Element:
    """Editors take the newer of two versions of an element."""
    element["version"] = int(element.get("version") or 0) + 1
    element["versionNonce"] = random.randrange(1, 2**31)
    element["updated"] = int(time.time() * 1000)
    return element


def is_there(element: Any) -> bool:
    return isinstance(element, dict) and isinstance(element.get("id"), str) and not element.get("isDeleted")


def box(element: Element) -> tuple[float, float, float, float]:
    """Left, top, right and bottom, without a turn."""
    x, y = float(element.get("x") or 0), float(element.get("y") or 0)
    if points := element.get("points"):
        xs, ys = [x + p[0] for p in points], [y + p[1] for p in points]
        return min(xs), min(ys), max(xs), max(ys)
    return x, y, x + float(element.get("width") or 0), y + float(element.get("height") or 0)


def bounds(elements: Iterable[Element]) -> tuple[float, float, float, float] | None:
    boxes = [box(e) for e in elements]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)) if boxes else None


def restored(old: list[Element], now: list[Element]) -> list[Element]:
    """The elements as they were, newer than what they are now: otherwise an editor that is open would bring back the others."""
    versions = {e["id"]: int(e.get("version") or 0) for e in now if isinstance(e, dict) and isinstance(e.get("id"), str)}
    out, there = [], set()
    for element in copy.deepcopy(old):
        there.add(element.get("id"))
        element["version"] = max(int(element.get("version") or 0), versions.get(element.get("id"), 0))
        out.append(touch(element))
    for element in copy.deepcopy(now):
        if isinstance(element, dict) and element.get("id") not in there:
            element["isDeleted"] = True
            element["index"] = None
            out.append(touch(element))
    put_in_order(out)
    return out


class Scene:
    def __init__(self, elements: list[Element]):
        self.elements: list[Element] = [e for e in copy.deepcopy(elements) if isinstance(e, dict) and isinstance(e.get("id"), str)]
        for e in self.elements:
            for key in ("x", "y", "width", "height"):
                e[key] = e.get(key) or 0
            if e.get("type") in LINES and len(e.get("points") or []) < 2:
                e["points"] = [[0, 0], [e["width"], e["height"]]]
        self._find()
        self._touched: set[str] = set()

    def _find(self) -> None:
        self.at = {e["id"]: e for e in self.elements if is_there(e)}

    @property
    def changed(self) -> bool:
        return bool(self._touched)

    def _touch(self, element: Element) -> None:
        if element["id"] not in self._touched:
            self._touched.add(element["id"])
            touch(element)

    def result(self) -> list[Element]:
        for element in put_in_order(self.elements):
            self._touch(element)
        return self.elements

    def get(self, name: Any) -> Element | None:
        return self.at.get(name) if isinstance(name, str) else None

    # ------------------------------------------------------------------ for the model

    def _origin(self, frame: str | None) -> Point:
        """What the coordinates of an element count from: the corner of its frame."""
        found = self.at.get(frame or "")
        return (float(found["x"]), float(found["y"])) if found else (0.0, 0.0)

    def label(self, element: Element) -> Element | None:
        return next((found for b in element.get("boundElements") or [] if isinstance(b, dict) and b.get("type") == "text" and (found := self.at.get(b.get("id")))), None)

    def _is_label(self, element: Element) -> bool:
        return element.get("type") == "text" and element.get("containerId") in self.at

    def contents(self, frame: str) -> list[Element]:
        return [e for e in self.elements if is_there(e) and e.get("frameId") == frame]

    def describe(self, some: Iterable[str] | None = None) -> list[dict[str, Any]]:
        """``some``: only these, and what is in them if they are frames."""
        wanted = None if some is None else {i for i in some}
        return [self._say(e) for e in self.elements
                if is_there(e) and not self._is_label(e) and (wanted is None or e["id"] in wanted or e.get("frameId") in wanted)]

    def _say(self, e: Element) -> dict[str, Any]:
        kind, (ox, oy) = e.get("type"), self._origin(e.get("frameId"))
        out: dict[str, Any] = {"id": e["id"], "type": kind}
        left, top, right, bottom = box(e)
        if kind in LINES:
            for key, word in (("startBinding", "from"), ("endBinding", "to")):
                if (joined := (e.get(key) or {}).get("elementId")) in self.at:
                    out[word] = joined
            points = [[_tidy(float(e["x"]) + p[0] - ox), _tidy(float(e["y"]) + p[1] - oy)] for p in e.get("points") or []]
            inner = points[1 if "from" in out else 0:-1 if "to" in out else None]
            if inner:
                out["points"] = inner
            for key, word, usual in (("startArrowhead", "start_head", None), ("endArrowhead", "end_head", "arrow" if kind == "arrow" else None)):
                if e.get(key) != usual:
                    out[word] = next((name for name, value in HEADS.items() if value == e.get(key)), str(e.get(key)))
        else:
            out |= {"x": _tidy(left - ox), "y": _tidy(top - oy), "width": _tidy(right - left), "height": _tidy(bottom - top)}
        said = self.label(e) if kind != "text" else e
        if kind in ("frame", "magicframe"):
            out["text"] = e.get("name") or ""
        elif said:
            out["text"] = said.get("originalText") or said.get("text") or ""
            if (size := said.get("fontSize")) and size != FONT_SIZE:
                out["font_size"] = _tidy(size)
            if said.get("fontFamily") != lettering.HAND:
                out["font"] = next((n for n, number in lettering.FONTS.items() if number == said.get("fontFamily")), "other")
            if kind != "text" and said.get("strokeColor", INK) != INK:
                out["text_color"] = said["strokeColor"]
            usual = ("left", "top") if kind == "text" else ("center", "middle")
            for key, word, value in (("textAlign", "align", usual[0]), ("verticalAlign", "valign", usual[1])):
                if said.get(key, value) != value:
                    out[word] = said[key]
        for key, word, usual in (("strokeColor", "stroke", INK), ("backgroundColor", "fill", NO_FILL), ("strokeStyle", "stroke_style", "solid"), ("strokeWidth", "stroke_width", 2), ("opacity", "opacity", 100),
                                 ("link", "link", None)):
            if kind not in ("frame", "magicframe") and e.get(key, usual) not in (usual, None):
                out[word] = e[key]
        if out.get("fill") and e.get("fillStyle") != "solid":
            out["fill_style"] = e.get("fillStyle")
        if kind in (*SHAPES, *LINES):
            if not e.get("roughness"):
                out["sketchy"] = False
            if not e.get("roundness"):
                out["rounded"] = False
        if e.get("angle"):
            out["angle"] = _tidy(math.degrees(e["angle"]) % 360)
        if e.get("frameId") in self.at:
            out["frame"] = e["frameId"]
        if e.get("groupIds"):
            out["group"] = e["groupIds"][0]
        return out

    # ------------------------------------------------------------------ from the model

    def edit(self, put: list[Any], delete: list[Any], move: list[Any]) -> tuple[list[str], list[str]]:
        """Changes the drawing, and returns notes and problems. An element with a problem is left as it was; the others count."""
        problems: list[str] = []
        for wanted in delete:
            if element := self.get(wanted):
                self._delete(element)
            else:
                problems.append(f"There is no {wanted!r} to delete")
        for step in move:
            try:
                self._move(step)
            except SceneError as e:
                problems.append(f"move: {e}")
        given: list[dict[str, Any]] = []
        for i, g in enumerate(put):
            if not isinstance(g, dict) or not isinstance(g.get("id") or "", str):
                problems.append(f"put, number {i + 1}: it has to be an object, and its id a text")
            else:
                given.append({k: v for k, v in g.items() if v is not None} | {"id": g.get("id") or uuid.uuid4().hex[:12]})
        notes, bad = self._put_all(given)
        if len(self.at) > MOST_ELEMENTS:
            raise SceneError(f"A drawing can't have more than {MOST_ELEMENTS} elements")
        return notes, problems + bad

    def _put_all(self, given: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
        # Frames first and lines last, because the others are in them, or joined by them.
        rank = {"frame": 0, "arrow": 2, "line": 2}
        order = sorted(range(len(given)), key=lambda i: rank.get(str(given[i].get("type") or self.at.get(given[i]["id"], {}).get("type")), 1))
        saved, bad = (copy.deepcopy(self.elements), set(self._touched)), {}
        while True:  # once more without those that can't be drawn
            notes: list[str] = []
            made: dict[str, int] = {}
            try:
                for i in (i for i in order if i not in bad):
                    is_new = given[i]["id"] not in self.at
                    self._put(given[i], notes)
                    if is_new:
                        made[given[i]["id"]] = i
            except SceneError as e:
                bad[i] = f"{given[i]['id']}: {e}"
                self.elements, self._touched = copy.deepcopy(saved[0]), set(saved[1])
                self._find()
                continue
            self._layer(made, {g["id"]: g["layer"] for i, g in enumerate(given) if "layer" in g and i not in bad})
            return notes, [bad[i] for i in sorted(bad)]

    def _layer(self, made: dict[str, int], layers: dict[Any, Any]) -> None:
        """New elements lie above the others, in the order they were given, unless they say something else."""
        def moved(some: list[str]) -> list[Element]:
            out = []
            for i in some:
                element = self.at[i]
                out.append(element)
                if label := self.label(element):
                    out.append(label)
            return out

        ahead = [i for i in layers if i in self.at and layers[i] in ("front", "back") and i not in made]
        for i in ahead:
            made[i] = len(made) + len(layers)
        order = sorted((i for i in made if i in self.at), key=made.__getitem__)
        back, front = moved([i for i in order if layers.get(i) == "back"]), moved([i for i in order if layers.get(i) != "back"])
        both = {e["id"] for e in (*back, *front)}
        for element in (*back, *front):
            element["index"] = None
        self.elements = [*back, *(e for e in self.elements if e["id"] not in both), *front]

    def _delete(self, element: Element) -> None:
        if is_there(element):
            element["isDeleted"] = True
            self._touch(element)
        self.at.pop(element["id"], None)
        if label := self.label(element):
            self._delete(label)
        if element.get("type") in ("frame", "magicframe"):
            for inside in self.contents(element["id"]):
                self._delete(inside)
        for other in list(self.at.values()):
            for key in ("startBinding", "endBinding"):
                if (other.get(key) or {}).get("elementId") == element["id"]:
                    other[key] = None
                    self._touch(other)
            self._forget(other, element["id"])

    def _forget(self, element: Element, bound: str) -> None:
        if any(isinstance(b, dict) and b.get("id") == bound for b in element.get("boundElements") or []):
            element["boundElements"] = [b for b in element["boundElements"] if not isinstance(b, dict) or b.get("id") != bound]
            self._touch(element)

    def _move(self, step: Any) -> None:
        if not isinstance(step, dict) or not isinstance(step.get("ids"), list):
            raise SceneError('it has to be like {"ids": ["a", "b"], "dx": 100, "dy": 0}')
        dx, dy = _number(step.get("dx", 0), "dx"), _number(step.get("dy", 0), "dy")
        if missing := [str(i) for i in step["ids"] if self.get(i) is None]:
            raise SceneError(f"there is no {', '.join(missing)}")
        all_of_them: dict[str, Element] = {}
        for i in step["ids"]:
            all_of_them[i] = self.at[i]
            if self.at[i].get("type") in ("frame", "magicframe"):
                all_of_them |= {e["id"]: e for e in self.contents(i)}
        for element in list(all_of_them.values()):
            if label := self.label(element):
                all_of_them[label["id"]] = label
        # Lines that join two shapes follow them anyway.
        for element in all_of_them.values():
            element["x"], element["y"] = float(element["x"]) + dx, float(element["y"]) + dy
            self._touch(element)
        self._follow(set(all_of_them))

    def _put(self, g: dict[str, Any], notes: list[str]) -> Element:
        if unknown := g.keys() - KEYS:
            raise SceneError(f"unknown: {', '.join(sorted(unknown))}. There is {', '.join(sorted(KEYS))}")
        name = g["id"]
        element = self.at.get(name)
        is_new = element is None
        if element is None:
            if not re.fullmatch(r"[\w-]{1,60}", name):
                raise SceneError("an id can have letters, digits, - and _")
            if g.get("type") == "line" and (g.get("from") or g.get("to")):  # in Excalidraw, only arrows can join shapes
                g = {"end_head": "none", **g, "type": "arrow"}
            element = self._new(g, name)
        elif self._is_label(element):
            raise SceneError(f"this is the label of {element['containerId']}: change the text there")
        elif g.get("type", element["type"]) != element["type"]:
            raise SceneError(f"it is a {element['type']}, and can't become another type. Delete it, and make a new one with another id")
        kind = element["type"]
        self._style(element, g)
        if "layer" in g:
            _choice(g["layer"], "layer", ("front", "back"))
        if "frame" in g:
            frame = self.get(g["frame"]) if g["frame"] else None
            if g["frame"] and (frame is None or frame["type"] not in ("frame", "magicframe") or kind == "frame"):
                raise SceneError("a frame can't be in another one" if kind == "frame" else f"there is no frame {g['frame']!r}")
            element["frameId"] = frame["id"] if frame else None
        origin = self._origin(element.get("frameId"))
        if is_new and kind in LINES and "frame" not in g:  # where the shapes are that it joins
            ends = [(self.get(g.get(word)) or {}).get("frameId") for word in ("from", "to")]
            element["frameId"] = ends[0] if ends[0] == ends[1] else None
        if kind in LINES:
            self._line(element, g, origin, is_new)
        else:
            self._place(element, g, origin, is_new, notes)
        self._words(element, g, is_new, notes)
        self._touch(element)
        if kind not in LINES:
            self._follow({element["id"]})
        if is_new and kind != "frame" and "frame" not in g and not element["frameId"]:
            self._settle(element, notes)
        elif kind not in LINES:
            if (frame := self.at.get(element.get("frameId") or "")) and not _inside(box(element), box(frame), 1):
                notes.append(f"{element['id']} sticks out of its frame {frame['id']}, which cuts it off")
        return element

    def _new(self, g: dict[str, Any], name: str) -> Element:
        kind = _choice(g.get("type"), "type of a new element", TYPES)
        old = next((e for e in self.elements if e["id"] == name), None)  # one that was deleted
        if old:
            self.elements = [e for e in self.elements if e is not old]
            self._touched.discard(name)
        element: Element = {
            "id": name, "type": kind, "x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0, "angle": 0, "strokeColor": INK, "backgroundColor": NO_FILL, "fillStyle": "solid", "strokeWidth": 2,
            "strokeStyle": "solid", "roughness": 1, "opacity": 100, "groupIds": [], "frameId": None, "index": None, "roundness": {"type": 3} if kind == "rectangle" else {"type": 2} if kind in ("diamond", *LINES) else None,
            "seed": random.randrange(1, 2**31), "version": int(old.get("version") or 0) if old else 0, "versionNonce": 0, "isDeleted": False, "boundElements": [], "updated": 0, "link": None, "locked": False}
        if kind in LINES:
            element |= {"points": [[0, 0], [0, 0]], "lastCommittedPoint": None, "startBinding": None, "endBinding": None, "startArrowhead": None, "endArrowhead": "arrow" if kind == "arrow" else None}
            if kind == "arrow":
                element["elbowed"] = False
        if kind == "text":
            element |= _text("", "left", "top", None)
        if kind == "frame":
            element |= {"name": "", "roughness": 0, "strokeColor": "#bbb"}
        self.elements.append(element)
        self.at[name] = element
        return element

    def _style(self, element: Element, g: dict[str, Any]) -> None:
        if element["type"] in ("frame", "magicframe"):
            return
        if "stroke" in g:
            element["strokeColor"] = _color(g["stroke"], "stroke")
        if "fill" in g:
            element["backgroundColor"] = _color(g["fill"], "fill")
        if "fill_style" in g:
            element["fillStyle"] = _choice(g["fill_style"], "fill_style", ("solid", "hachure", "cross-hatch", "zigzag"))
        if "stroke_style" in g:
            element["strokeStyle"] = _choice(g["stroke_style"], "stroke_style", ("solid", "dashed", "dotted"))
        if "stroke_width" in g:
            element["strokeWidth"] = _number(g["stroke_width"], "stroke_width", 0.5, 20)
        if "opacity" in g:
            element["opacity"] = _number(g["opacity"], "opacity", 0, 100)
        if "sketchy" in g:
            element["roughness"] = 1 if g["sketchy"] else 0
        if "rounded" in g:
            element["roundness"] = ({"type": 3} if element["type"] == "rectangle" else {"type": 2}) if g["rounded"] else None
        if "angle" in g:
            element["angle"] = math.radians(_number(g["angle"], "angle", -360, 360) % 360)
        if "link" in g:
            element["link"] = str(g["link"])[:2000] or None
        if "group" in g:
            element["groupIds"] = [re.sub(r"[^\w-]+", "-", str(g["group"]))[:60]] if g["group"] else []

    def _place(self, element: Element, g: dict[str, Any], origin: Point, is_new: bool, notes: list[str]) -> None:
        before = float(element["x"]), float(element["y"])
        if is_new and (missing := [k for k in ("x", "y", *(() if element["type"] == "text" else ("width", "height"))) if k not in g]):
            raise SceneError(f"it needs {', '.join(missing)}")
        for key, start, now in zip(("x", "y"), origin, box(element)):
            if key in g:
                element[key] = float(element[key]) + _number(g[key], key) + start - now
        for key in ("width", "height"):
            if key in g and element["type"] != "text":
                if element.get("points"):
                    raise SceneError(f"the size of a {element['type']} can't be changed")
                element[key] = _number(g[key], key, 1)
        dx, dy = element["x"] - before[0], element["y"] - before[1]
        if element["type"] == "frame" and not is_new and (dx or dy):  # with what is in it
            inside = {e["id"]: e for e in self.contents(element["id"])}
            for label in [found for e in inside.values() if (found := self.label(e))]:
                inside[label["id"]] = label
            for other in inside.values():
                other["x"], other["y"] = float(other["x"]) + dx, float(other["y"]) + dy
                self._touch(other)
            self._follow(set(inside))

    def _settle(self, element: Element, notes: list[str]) -> None:
        """What is drawn inside a frame belongs to it, as when somebody draws it by hand."""
        frame = next((f for f in self.at.values() if f["type"] in ("frame", "magicframe") and _inside(box(element), box(f))), None)
        if frame:
            element["frameId"] = frame["id"]
            if label := self.label(element):
                label["frameId"] = frame["id"]
            notes.append(f"{element['id']} lies in the frame {frame['id']}, so it is part of it now, and its x and y count from the corner of the frame")

    # ------------------------------------------------------------------ text

    def _words(self, element: Element, g: dict[str, Any], is_new: bool, notes: list[str]) -> None:
        kind = element["type"]
        if kind in ("frame", "magicframe"):
            if "text" in g:
                element["name"] = " ".join(str(g["text"]).split())[:200]
            return
        label = element if kind == "text" else self.label(element)
        if kind == "text" and is_new and not str(g.get("text") or "").strip():
            raise SceneError("it needs a text")
        if "text" in g:
            said = str(g["text"]).replace("\r\n", "\n").replace("\t", "    ")
            if len(said) > MOST_TEXT:
                raise SceneError(f"the text is too long ({MOST_TEXT} characters at most)")
            if not said.strip():
                if kind == "text":
                    raise SceneError("a text can't be empty: delete it instead")
                if label:
                    self._delete(label)
                return
            if label is None:
                if kind not in (*SHAPES, *LINES):
                    raise SceneError(f"a {kind} has no text")
                label = {**element, "id": uuid.uuid4().hex[:12], "type": "text", "angle": 0, "strokeColor": INK, "backgroundColor": NO_FILL, "fillStyle": "solid", "strokeStyle": "solid", "roundness": None,
                         "link": None, "boundElements": [], "index": None, "seed": random.randrange(1, 2**31), "version": 0}
                for key in ("points", "lastCommittedPoint", "startBinding", "endBinding", "startArrowhead", "endArrowhead", "elbowed"):
                    label.pop(key, None)
                label |= _text("", "center", "middle", element["id"])
                self.elements.insert(next(i for i, e in enumerate(self.elements) if e is element) + 1, label)
                self.at[label["id"]] = label
                element["boundElements"] = [*(element.get("boundElements") or []), {"type": "text", "id": label["id"]}]
            label["originalText"] = said
        if label is None:
            return
        if "text_color" in g:
            label["strokeColor"] = _color(g["text_color"], "text_color")
        if "font_size" in g:
            label["fontSize"] = _number(g["font_size"], "font_size", 4, 400)
        if "font" in g:
            label["fontFamily"] = lettering.FONTS[_choice(g["font"], "font", lettering.FONTS)]
            label["lineHeight"] = lettering.line_height(label["fontFamily"])
        if "align" in g:
            label["textAlign"] = _choice(g["align"], "align", ("left", "center", "right"))
        if "valign" in g and kind != "text":
            label["verticalAlign"] = _choice(g["valign"], "valign", ("top", "middle", "bottom"))
        if kind == "text":
            if g.keys() & {"text", "font_size", "font", "width"}:
                self._fit_text(element, g)
            return
        label["frameId"], label["groupIds"], label["opacity"] = element.get("frameId"), list(element.get("groupIds") or []), element.get("opacity", 100)
        self._fit_label(element, label, bool(g.keys() & {"text", "font_size", "font", "width", "height"}), notes)
        self._touch(label)

    @staticmethod
    def _fit_text(element: Element, g: dict[str, Any]) -> None:
        said, size, font = element.get("originalText") or element.get("text") or "", element["fontSize"], element["fontFamily"]
        fixed = "width" in g or not element.get("autoResize", True)
        if fixed:
            element["width"] = _number(g.get("width", element["width"]), "width", 1)
            said = lettering.wrap(said, size, font, element["width"])
        width, element["height"] = lettering.measure(said, size, font)
        element["text"], element["autoResize"] = said, not fixed
        if not fixed:
            element["width"] = width

    def _fit_label(self, element: Element, label: Element, again: bool, notes: list[str]) -> None:
        size, font = label["fontSize"], label["fontFamily"]
        if element["type"] in LINES:
            if again:
                label["text"] = lettering.wrap(label.get("originalText") or label.get("text") or "", size, font, 240)
                label["width"], label["height"] = lettering.measure(label["text"], size, font)
            points = element["points"]
            x, y = _half_way(points)
            label["x"], label["y"] = element["x"] + x - label["width"] / 2, element["y"] + y - label["height"] / 2
            return
        # Round and slanted shapes have less room for text.
        part = {"ellipse": math.sqrt(0.5), "diamond": 0.5}.get(element["type"], 1.0)
        room = max(element["width"] * part - 2 * PADDING, size)
        if again:
            label["text"] = lettering.wrap(label.get("originalText") or label.get("text") or "", size, font, room)
            label["width"], label["height"] = lettering.measure(label["text"], size, font)
            needed = (label["height"] + 2 * PADDING) / part
            if needed > element["height"] + 0.5:
                element["height"] = float(math.ceil(needed))
                notes.append(f"{element['id']} is {element['height']:g} high now, because its text didn't fit")
        width, height = element["width"] * part, element["height"] * part
        left, top = element["x"] + (element["width"] - width) / 2 + PADDING, element["y"] + (element["height"] - height) / 2 + PADDING
        spare = width - 2 * PADDING - label["width"], height - 2 * PADDING - label["height"]
        label["x"] = left + spare[0] * {"left": 0, "right": 1}.get(label["textAlign"], 0.5)
        label["y"] = top + spare[1] * {"top": 0, "bottom": 1}.get(label["verticalAlign"], 0.5)
        label["angle"] = element.get("angle") or 0

    # ------------------------------------------------------------------ lines

    def _line(self, element: Element, g: dict[str, Any], origin: Point, is_new: bool) -> None:
        path = [(float(element["x"]) + p[0], float(element["y"]) + p[1]) for p in element["points"]]
        if element["type"] == "line" and (g.get("from") or g.get("to")):
            raise SceneError("only arrows can join shapes: delete it, and make an arrow with end_head none")
        bound = {word: (element.get(key) or {}).get("elementId") for word, key in (("from", "startBinding"), ("to", "endBinding"))}
        old = dict(bound)
        for word in bound:
            if word in g:
                other = self.get(g[word]) if g[word] else None
                if g[word] and (other is None or other["type"] not in JOINABLE or other is element):
                    raise SceneError(f"{word}: there is no shape {g[word]!r}")
                if other is not None and self._is_label(other):
                    other = self.at[other["containerId"]]
                bound[word] = other["id"] if other else None
        if bound["from"] and bound["from"] == bound["to"]:
            raise SceneError("it can't begin and end at the same shape")
        inner = path[1:-1]
        if "points" in g:
            given = g["points"]
            if not isinstance(given, list) or len(given) > 1000 or not all(isinstance(p, (list, tuple)) and len(p) == 2 for p in given):
                raise SceneError("points has to be a list like [[0, 0], [100, 50]]")
            points = [(_number(p[0], "x of a point") + origin[0], _number(p[1], "y of a point") + origin[1]) for p in given]
            # Models like to give the ends, too: what is at the edge of a shape is no corner on the way to it.
            shapes = [box(self.at[i]) for i in bound.values() if i]
            points = [p for p in points if not any(_inside((*p, *p), shape, 3 * GAP) for shape in shapes)]
            free = [not bound["from"], not bound["to"]]
            if len(points) < sum(free):
                raise SceneError(f"it needs {sum(free)} points, or shapes to begin and end at: from and to")
            path = [*([] if free[0] else [path[0]]), *points, *([] if free[1] else [path[-1]])]
            inner = path[1:-1]
        elif is_new and not (bound["from"] and bound["to"]):
            raise SceneError("it needs points, or from and to")
        elif "x" in g or "y" in g:
            dx = _number(g["x"], "x") + origin[0] - path[0][0] if "x" in g else 0.0
            dy = _number(g["y"], "y") + origin[1] - path[0][1] if "y" in g else 0.0
            path = [(x + dx, y + dy) for x, y in path]
            inner = path[1:-1]
        if is_new or bound != old or g.keys() & {"points", "x", "y"}:
            for word, key in (("from", "startBinding"), ("to", "endBinding")):
                if old[word] and old[word] != bound[word] and old[word] in self.at:
                    self._forget(self.at[old[word]], element["id"])
                element[key] = {"elementId": bound[word], "focus": 0, "gap": GAP} if bound[word] else None
                if (other := self.at.get(bound[word] or "")) and not any(isinstance(b, dict) and b.get("id") == element["id"] for b in other.get("boundElements") or []):
                    other["boundElements"] = [*(other.get("boundElements") or []), {"type": "arrow", "id": element["id"]}]
                    self._touch(other)
            self._draw(element, [path[0], *inner, path[-1]])
        for key, word in (("startArrowhead", "start_head"), ("endArrowhead", "end_head")):
            if word in g:
                element[key] = HEADS[_choice(g[word], word, HEADS)]

    def _draw(self, element: Element, path: list[Point]) -> None:
        """Lets a line go along ``path``, but begin and end at the edges of the shapes that it joins."""
        ends = [self.at.get((element.get(key) or {}).get("elementId") or "") for key in ("startBinding", "endBinding")]
        first, last = (_center(ends[0]) if ends[0] else path[0]), (_center(ends[1]) if ends[1] else path[-1])
        path = [first, *path[1:-1], last]
        if ends[0]:
            path[0] = _edge(ends[0], path[1])
        if ends[1]:
            path[-1] = _edge(ends[1], path[-2] if len(path) > 2 else first)
        x, y = path[0]
        element["points"] = [[round(px - x, 2), round(py - y, 2)] for px, py in path]
        element["x"], element["y"] = x, y
        element["width"], element["height"] = (max(p[i] for p in element["points"]) - min(p[i] for p in element["points"]) for i in (0, 1))
        if element.get("elbowed"):  # Excalidraw finds a way with corners only while somebody draws it
            element["elbowed"] = False
            element["fixedSegments"] = None

    def _follow(self, moved: set[str]) -> None:
        """Lines go where the shapes went that they join, and labels stay in their middle."""
        for line in [e for e in self.at.values() if e.get("type") in LINES]:
            if any((line.get(key) or {}).get("elementId") in moved for key in ("startBinding", "endBinding")):
                self._draw(line, [(float(line["x"]) + p[0], float(line["y"]) + p[1]) for p in line["points"]])
                self._touch(line)
                if label := self.label(line):
                    self._fit_label(line, label, False, [])
                    self._touch(label)


def _text(said: str, align: str, valign: str, container: str | None) -> dict[str, Any]:
    return {"text": said, "originalText": said, "fontSize": FONT_SIZE, "fontFamily": lettering.HAND, "textAlign": align, "verticalAlign": valign, "containerId": container, "autoResize": True,
            "lineHeight": lettering.line_height(lettering.HAND)}


def _inside(inner: tuple[float, ...], outer: tuple[float, ...], spare: float = 0) -> bool:
    return inner[0] >= outer[0] - spare and inner[1] >= outer[1] - spare and inner[2] <= outer[2] + spare and inner[3] <= outer[3] + spare


def _center(element: Element) -> Point:
    left, top, right, bottom = box(element)
    return (left + right) / 2, (top + bottom) / 2


def _edge(element: Element, toward: Point) -> Point:
    """Where a line from the middle of a shape to a point leaves the shape, with a little room."""
    cx, cy = _center(element)
    left, top, right, bottom = box(element)
    half_w, half_h = max(right - left, 1) / 2, max(bottom - top, 1) / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    far = math.hypot(dx, dy)
    if far < 1e-6:
        return cx, cy
    turn = -float(element.get("angle") or 0)
    ux, uy = (dx * math.cos(turn) - dy * math.sin(turn)) / far, (dx * math.sin(turn) + dy * math.cos(turn)) / far
    if element["type"] == "ellipse":
        reach = 1 / math.hypot(ux / half_w, uy / half_h)
    elif element["type"] == "diamond":
        reach = 1 / (abs(ux) / half_w + abs(uy) / half_h)
    else:
        reach = min(half_w / abs(ux) if ux else math.inf, half_h / abs(uy) if uy else math.inf)
    reach = min(reach + GAP, far)
    return cx + dx / far * reach, cy + dy / far * reach


def _half_way(points: list[list[float]]) -> Point:
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    left = sum(lengths) / 2
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        if left <= length and length:
            return a[0] + (b[0] - a[0]) * left / length, a[1] + (b[1] - a[1]) * left / length
        left -= length
    return points[0][0], points[0][1]
