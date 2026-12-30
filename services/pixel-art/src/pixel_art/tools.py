"""SpriteKiln's tools: what each of them does, which settings it has, and the ComfyUI workflow that comes of them.

SpriteKiln's page finds out by itself which inputs of a workflow are settings (``buildModel`` in its app.js). A model that uses the tools
needs to know the same, so this does it the same way: with a new version of SpriteKiln, compare the two."""

from __future__ import annotations

import copy
import importlib.util
import json
import random
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from .models import SMALLER, Models

DATA = Path(__file__).parent / "data"
ALPHA = "Studio_WanAlpha"  # a node that ComfyUI doesn't have: see alpha.py
SEED_MAX = 2**31 - 1       # a range that every model accepts

# Only here: number -> its name, what it does, and the group and place in the page's list
OWN = {"10t": ("Animate a transparent sprite", "Wan-Alpha moves the sprite without ever giving it a background, so soft edges, glow and smoke stay as they are. "
                                               "Describe the movement in your own words.", "Animate", 1)}
OWN_INFO = {ALPHA: {
    "display_name": "Wan-Alpha", "output_node": False,
    "input": {"required": {
        "image": ["IMAGE"], "prompt": ["STRING", {"forceInput": True}],
        "seconds": ["FLOAT", {"default": 3.0, "min": 1.0, "max": 5.0, "step": 0.5, "tooltip": "How long the movement is, before frames are picked from it. Longer takes longer"}],
        "room": ["FLOAT", {"default": 0.15, "min": 0.0, "max": 0.35, "step": 0.05, "tooltip": "Empty room around the sprite to move in, as a share of the picture. More for jumps and large swings"}],
        "loop": ["BOOLEAN", {"default": True, "tooltip": "Pick the part that repeats best. Off for something that happens once"}],
        "fast": ["BOOLEAN", {"default": True, "tooltip": "4 steps instead of 20. Off: more movement, and about ten times as long"}],
        "noise_seed": ["INT", {"default": 0, "min": 0, "max": SEED_MAX}]}}}}

# As in app.js
SAMPLERS = {"KSampler", "KSamplerAdvanced", "SamplerCustomAdvanced", "RDFlow64Generate", "PixelArtSampler", "PixelArtTilesetSampler", ALPHA}
NODE_LABELS = {
    "SK_StylePreset": "Style", "SK_AnimationPreset": "Animation", "SK_DirectionPrompts": "Directions", "SK_Palette": "Palette", "SK_Cleanup": "Cleanup & outline",
    "SK_BackgroundRemove": "Background removal", "SK_PixelPerfect": "Pixel grid", "SK_ToCanvas": "Model canvas", "SK_ColorRamp": "Colour ramps", "SK_PaletteSwap": "Palette swap",
    "SK_HueShift": "Hue shift", "SK_RegionMask": "Region to change", "SK_SliceSheet": "Sheet slicing", "SK_Tileset": "Tileset", "SK_Stabilize": "Stabilize frames",
    "ImageFromBatch": "Frame range", "SK_HDStylePreset": "Style", "SK_HDCutout": "Cutout", "SK_HDCanvas": "Model canvas", "SK_PartPrompts": "Parts", "SK_PartCutout": "Part cutout",
    "SK_PartLayout": "Part layout", "ImageScale": "Size", "SK_SpriteNormalMap": "Normal map", "SK_SplitRow": "Split into sprites", "RDFlow64Generate": "Sprites",
    "PixelArtTilesetSampler": "Materials", ALPHA: "Movement",
}
MAIN = {"SK_StylePreset", "SK_AnimationPreset", "SK_DirectionPrompts", "SK_RegionMask", "SK_ColorRamp", "SK_PaletteSwap", "SK_HueShift", "SK_HDStylePreset", "SK_PartPrompts",
        "ImageScale", "SK_SpriteNormalMap", "RDFlow64Generate", "PixelArtTilesetSampler", ALPHA}
ADVANCED_INPUTS = {"SK_StylePreset": ["model", "long_side", "extra"], "SK_AnimationPreset": ["background"], "SK_DirectionPrompts": ["prompt_style", "template", "background"],
                   "SK_HDStylePreset": ["extra"], "SK_PartPrompts": ["completion_template"]}
ONLY_INPUTS = {
    "SK_HDCutout": ["out_long_side", "margin", "soft_edges", "remove_shadow"], "SK_HDCanvas": ["width", "height", "padding_percent", "background"],
    "SK_PartCutout": ["expand_percent"], "ImageScale": ["width", "height"],
    "SK_SpriteNormalMap": ["inflate", "radius", "detail", "detail_blur", "strength", "convention", "ai_weight"], "RDFlow64Generate": ["batch_size", "background", "palette"],
    "PixelArtTilesetSampler": ["first_material", "second_material", "mode"], ALPHA: ["seconds", "room", "loop", "fast"],
}
PROMPTS = {"subject", "custom_motion", "template", "extra", "text", "value", "character"}
MODEL_FILE = re.compile(r"\.(safetensors|gguf|sft|ckpt|pth?|bin)$", re.I)
# Which folders a loader's list of files comes from
LOADERS = {
    ("UNETLoader", "unet_name"): ("diffusion_models",), ("UnetLoaderGGUF", "unet_name"): ("unet",), ("CLIPLoader", "clip_name"): ("text_encoders",),
    ("VAELoader", "vae_name"): ("vae",), ("LoraLoaderModelOnly", "lora_name"): ("loras",), ("LoadBackgroundRemovalModel", "bg_removal_name"): ("background_removal",),
    ("CheckpointLoaderSimple", "ckpt_name"): ("checkpoints",), ("PixelArtLoRA", "adapter"): ("loras",),
    ("LoadMoGeModel", "model_name"): ("geometry_estimation",),
}


class ToolProblem(ValueError):
    """The tool can't be used like this. The message is for people and models."""


def is_link(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 2 and isinstance(value[1], int)


def humanize(name: str) -> str:
    name = name.replace("_", " ").strip()
    return name[:1].upper() + name[1:]


def _by_number(node: str) -> tuple[int, str]:
    return int(re.match(r"\d*", node)[0] or 0), node


@dataclass
class Field:
    """Something that can be set: ``key`` is the node and its input, as in the page's own forms."""
    key: str
    label: str
    kind: str                     # image, text, number, whole, switch or choice
    value: Any
    section: str = ""
    advanced: bool = False
    options: list[Any] = field(default_factory=list)
    least: float | None = None
    most: float | None = None
    about: str = ""

    @property
    def node(self) -> str:
        return self.key.partition(".")[0]

    @property
    def input(self) -> str:
        return self.key.partition(".")[2]

    def check(self, value: Any) -> Any:
        """The value as the node takes it. Raises ToolProblem."""
        name = f"{self.key} ({self.label})"
        if self.kind == "choice":
            found = next((o for o in self.options if o == value), None)
            if found is None:
                wanted = str(value).strip().lower()
                close = [o for o in self.options if str(o).lower() == wanted] or [o for o in self.options if wanted and wanted in str(o).lower()]
                if len(close) != 1:
                    raise ToolProblem(f"{name} has to be one of: {', '.join(map(str, self.options))}")
                found = close[0]
            return found
        if self.kind == "switch":
            if isinstance(value, str) and value.strip().lower() in ("true", "false"):
                return value.strip().lower() == "true"
            if not isinstance(value, bool):
                raise ToolProblem(f"{name} has to be true or false")
            return value
        if self.kind in ("whole", "number"):
            try:
                number = float(value)
            except (TypeError, ValueError) as e:
                raise ToolProblem(f"{name} has to be a number") from e
            if number != number or self.least is not None and number < self.least or self.most is not None and number > self.most:
                raise ToolProblem(f"{name} has to be from {self.least:g} to {self.most:g}" if None not in (self.least, self.most) else f"{name}: {value} is outside of what is possible")
            if self.kind == "number":
                return number
            if "4n+1" in self.label.replace(" ", ""):  # the video models only make such lengths
                return max(1, round((number - 1) / 4) * 4 + 1)
            return round(number)
        if not isinstance(value, str):
            raise ToolProblem(f"{name} has to be a text")
        return value

    def shown(self) -> dict[str, Any]:
        out = {"key": self.key, "label": self.label, "section": self.section, "kind": self.kind, "default": self.value, "advanced": self.advanced}
        return out | {k: v for k, v in {"options": self.options or None, "min": self.least, "max": self.most, "description": self.about or None}.items() if v is not None}


@dataclass
class Tool:
    id: str
    name: str
    about: str
    title: str                    # SpriteKiln's own name for the workflow
    graph: dict[str, Any]
    fields: list[Field]
    seeds: list[tuple[str, str]]  # the nodes and inputs with one
    speeds: list[str]             # the nodes that save an animation
    entry: dict[str, Any]         # as in the page's list

    @property
    def number(self) -> str:
        return self.id.partition("_")[0]

    @property
    def pictures(self) -> list[Field]:
        return [f for f in self.fields if f.kind == "image"]

    @property
    def uses_models(self) -> bool:
        return any(node["class_type"] in SAMPLERS for node in self.graph.values())

    def find(self, name: str) -> Field:
        """A setting by its key, or by a name that only one has."""
        if found := next((f for f in self.fields if f.key == name), None):
            return found
        wanted = name.strip().lower()
        for some in ([f for f in self.fields if not f.advanced], self.fields):
            found = [f for f in some if wanted in (f.input.lower(), f.label.lower())]
            if len(found) == 1:
                return found[0]
        raise ToolProblem(f"Tool {self.number} has no setting {name}. It has {', '.join(f.key for f in self.fields if f.kind != 'image')}")

    def fill(self, settings: Mapping[str, Any] | None = None, pictures: Mapping[str, str] | None = None, seed: int | None = None, fps: float | None = None) -> tuple[dict[str, Any], dict[str, Any], int | None, float | None]:
        """The workflow with these settings, and all of its settings, its seed and its speed as the page keeps them.
        ``pictures``: names of files in the input folder, by the key of their field."""
        graph, values = copy.deepcopy(self.graph), {f.key: f.value for f in self.fields}
        for name, value in (settings or {}).items():
            f = self.find(name)
            if f.kind == "image":
                raise ToolProblem(f"{f.key} is a picture: give it in pictures")
            values[f.key] = f.check(value)
        values |= pictures or {}
        for key, value in values.items():
            node, _, name = key.partition(".")
            graph[node]["inputs"][name] = value
        if self.seeds:
            seed = random.randint(0, SEED_MAX) if seed is None else max(0, min(SEED_MAX, seed))
            for node, name in self.seeds:
                graph[node]["inputs"][name] = seed
        if self.speeds:
            fps = max(0.5, min(60, fps)) if fps else self.graph[self.speeds[0]]["inputs"]["fps"]
            for node in self.speeds:
                graph[node]["inputs"]["fps"] = fps
        return graph, values, seed if self.seeds else None, fps if self.speeds else None


class Tools:
    def __init__(self, kiln: Path, node_info: Path, models: Models):
        """``kiln``: SpriteKiln's folder. ``node_info``: what node_info.py wrote."""
        self.models = models
        self.info: dict[str, Any] = json.loads(node_info.read_text("utf-8")) | OWN_INFO
        self.styles = _module(kiln / "ComfyUI-SpriteKiln" / "style_loras.py")
        names = dict((n, (name, about)) for n, name, about in re.findall(r'^  "(\w+)": \["([^"]+)", "([^"]+)"\],$', (kiln / "webui" / "app.js").read_text("utf-8"), re.M))
        self.tools: dict[str, Tool] = {}
        for entry, graph in self._workflows(kiln / "workflows" / "api"):
            number = entry["id"].partition("_")[0]
            name, about = names.get(number) or (OWN[number][:2] if number in OWN else (entry["title"], entry["description"]))
            self.tools[entry["id"]] = self._tool(entry, graph, name, about)

    @staticmethod
    def _workflows(folder: Path):
        """In the order of the page: SpriteKiln's index, workflows it doesn't list, and our own."""
        index = {e["file"].removeprefix("SpriteKiln_").removesuffix(".json"): e for e in json.loads((folder / "index.json").read_text("utf-8"))}
        there = {f.name.removesuffix(".api.json"): f for f in sorted(folder.glob("*.api.json"))}
        for name in [*(n for n in index if n in there), *(n for n in there if n not in index)]:
            about = index.get(name, {})
            yield {"id": name, "title": about.get("title") or humanize(name), "description": about.get("description") or "", "file": about.get("file")}, json.loads(there[name].read_text("utf-8"))
        for file in sorted(DATA.glob("*.api.json")):
            name = file.name.removesuffix(".api.json")
            yield {"id": name, "title": OWN[name.partition("_")[0]][0], "description": OWN[name.partition("_")[0]][1], "file": None}, json.loads(file.read_text("utf-8"))

    def _tool(self, entry: dict[str, Any], graph: dict[str, Any], name: str, about: str) -> Tool:
        for node in graph.values():
            for key, value in node["inputs"].items():
                if isinstance(value, str) and value in SMALLER:
                    node["inputs"][key] = SMALLER[value][0]
            if node["class_type"] == "RDFlow64Loader" and node["inputs"].get("text_device") == "cpu":
                node["inputs"]["text_device"] = "auto"  # the GPU, if it has room: the prompt reader would need 7 GB of RAM
        fields, seeds, speeds = self._fields(graph)
        return Tool(entry["id"], name, about, entry["title"], graph, fields, seeds, speeds, entry)

    # ------------------------------------------------------------------ settings

    def _fields(self, graph: dict[str, Any]) -> tuple[list[Field], list[tuple[str, str]], list[str]]:
        uses_models = any(node["class_type"] in SAMPLERS for node in graph.values())
        fields, seeds, speeds = [], [], []
        for number in sorted(graph, key=_by_number):
            node = graph[number]
            kind, inputs, title = node["class_type"], node["inputs"], node.get("_meta", {}).get("title") or node["class_type"]
            seeds += [(number, k) for k, v in inputs.items() if k in ("seed", "noise_seed") and not kind.startswith("SK_") and isinstance(v, (int, float))]

            def add(key: str, label: str, section: str = "", advanced: bool = False) -> None:
                fields.append(self._field(kind, f"{number}.{key}", inputs[key], label, section, advanced))

            if kind == "LoadImage":
                fields.append(Field(f"{number}.image", "Image" if title == kind else title, "image", inputs["image"]))
            elif kind == "CLIPTextEncode":
                if isinstance(inputs.get("text"), str):
                    add("text", title, advanced="negative" in title.lower())
            elif kind in ("PrimitiveStringMultiline", "PrimitiveString", "PrimitiveInt"):
                if not is_link(inputs.get("value")):
                    add("value", title)
            elif kind == "SK_SavePixelArt":
                if inputs.get("as_animation") is True and isinstance(inputs.get("fps"), (int, float)):
                    speeds.append(number)
            elif kind in NODE_LABELS:
                from_picture = "LoadImage" in self._before(graph, number)
                if (kind == "ImageFromBatch" and (uses_models or not from_picture) or kind == "ImageScale" and title == kind or kind == "SK_Stabilize" and not from_picture):
                    continue
                main = not uses_models or kind in MAIN or kind == "SK_SliceSheet" and from_picture
                for key, value in inputs.items():
                    if not is_link(value) and (kind not in ONLY_INPUTS or key in ONLY_INPUTS[kind]):
                        add(key, humanize(key), title if title != kind else NODE_LABELS[kind], not main or key in ADVANCED_INPUTS.get(kind, ()))
        return fields, seeds, speeds

    @staticmethod
    def _before(graph: dict[str, Any], number: str) -> set[str]:
        """The kinds of nodes that a node gets something from, also by way of others."""
        kinds, seen, todo = set(), set(), [number]
        while todo:
            for value in graph[todo.pop()]["inputs"].values():
                if is_link(value) and value[0] in graph and value[0] not in seen:
                    seen.add(value[0])
                    todo.append(value[0])
                    kinds.add(graph[value[0]]["class_type"])
        return kinds

    def _field(self, kind: str, key: str, value: Any, label: str, section: str, advanced: bool) -> Field:
        inputs = self.info.get(kind, {}).get("input", {})
        name = key.partition(".")[2]
        spec = (inputs.get("required") or {}).get(name) or (inputs.get("optional") or {}).get(name) or [None]
        sort, more = spec[0], spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
        out = Field(key, label, "text", value, section, advanced, about=more.get("tooltip") or "")
        if isinstance(sort, list) or sort == "COMBO":
            out.kind, out.options = "choice", list(sort if isinstance(sort, list) else more.get("options") or [])
            if value not in out.options:
                out.options.insert(0, value)
        elif isinstance(value, bool):
            out.kind = "switch"
        elif isinstance(value, (int, float)):
            out.kind = "whole" if sort == "INT" or sort is None and isinstance(value, int) else "number"
            out.least, out.most = (more.get(k) if isinstance(more.get(k), (int, float)) and abs(more[k]) < 1e15 else None for k in ("min", "max"))
        return out

    # ------------------------------------------------------------------ what a workflow is about

    def get(self, name: str) -> Tool:
        """By its id or its number."""
        wanted = str(name).strip()
        found = self.tools.get(wanted) or next((t for t in self.tools.values() if t.number in (wanted, wanted.zfill(2 + (not wanted[-1:].isdigit())))), None)
        if found is None:
            raise ToolProblem(f"There is no tool {name}. The numbers are {', '.join(t.number for t in self.tools.values())}")
        return found

    def needs(self, graph: dict[str, Any]) -> list[str]:
        """The model files that a workflow uses, with those that its style brings."""
        names = [v for node in graph.values() for v in node["inputs"].values() if isinstance(v, str) and MODEL_FILE.search(v)]
        for node in graph.values():
            if node["class_type"] in ("SK_StylePreset", "SK_HDStylePreset") and any(n["class_type"] == "SK_StyleLora" for n in graph.values()):
                if style := self.styles.style_lora(node["inputs"].get("style"), node["inputs"].get("model")):
                    names.append(style["file"])
        return list(dict.fromkeys(names))

    def titles(self, graph: dict[str, Any]) -> dict[str, str]:
        """What the page calls each node, and the pictures that come from it."""
        out = {}
        for number, node in graph.items():
            kind, title, inputs = node["class_type"], node.get("_meta", {}).get("title"), node["inputs"]
            if title and title != kind:
                out[number] = title
            elif kind == "SK_SavePixelArt" and isinstance(inputs.get("filename_prefix"), str):
                out[number] = humanize(inputs["filename_prefix"].rpartition("/")[2])
            elif kind == "SK_SaveParts" and isinstance(inputs.get("folder"), str):
                out[number] = f"Rig parts: {inputs['folder'].rpartition('/')[2]}"
            else:
                out[number] = NODE_LABELS.get(kind) or self.info.get(kind, {}).get("display_name") or kind
        return out

    @staticmethod
    def summary(tool: Tool, values: Mapping[str, Any]) -> str:
        for f in tool.fields:
            if f.kind == "text" and not f.advanced and f.input in PROMPTS and isinstance(said := values.get(f.key), str) and said.strip():
                return said.strip()[:160]
        return str(values.get(tool.pictures[0].key, "")).rpartition("/")[2] if tool.pictures else ""

    def node(self, kind: str, inputs: list[str]) -> dict[str, Any] | None:
        """About a node, as ComfyUI tells it, with the files that are there now. ``inputs``: the pictures in the input folder."""
        if kind not in self.info:
            return None
        about = self.info[kind]
        lists = {name: self.models.files(*folders) for (loader, name), folders in LOADERS.items() if loader == kind}
        if kind == "LoadImage":
            lists["image"] = inputs
        if not lists:
            return about
        about = copy.deepcopy(about)
        for name, files in lists.items():
            for some in about.get("input", {}).values():
                if isinstance(some, dict) and isinstance(spec := some.get(name), list) and spec:
                    if spec[0] == "COMBO" and len(spec) > 1:
                        spec[1]["options"] = files
                    else:
                        spec[0] = files
        return about


def _module(file: Path) -> ModuleType:
    """One of SpriteKiln's files. This one needs nothing but Python until its node runs."""
    spec = importlib.util.spec_from_file_location("spritekiln_style_loras", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
