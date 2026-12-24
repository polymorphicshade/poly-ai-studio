"""Saved post-processing setups: filter settings, and whole chains of operations ("workflows").

They are in the files FramePack Studio kept them in, and its workflows are read as well.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from modules import paths

# The looks there are to begin with. "none" is always there and can't be changed.
FILTERS = {
    "none": {},
    "cinematic": {"brightness": -5, "contrast": 1.3, "saturation": 0.9, "temperature": 20, "vignette": 10, "sharpen": 1.2, "s_curve_contrast": 15, "film_grain_strength": 5},
    "vintage": {"brightness": 5, "contrast": 1.1, "saturation": 0.7, "temperature": 15, "vignette": 30, "blur": 0.5, "s_curve_contrast": 10, "film_grain_strength": 10},
    "cool": {"contrast": 1.2, "saturation": 1.1, "temperature": -15, "sharpen": 1.0, "s_curve_contrast": 5},
    "warm": {"brightness": 5, "contrast": 1.1, "saturation": 1.2, "temperature": 20, "s_curve_contrast": 5},
    "dramatic": {"brightness": -5, "contrast": 1.2, "saturation": 0.9, "temperature": -10, "vignette": 20, "sharpen": 1.2, "s_curve_contrast": 20, "film_grain_strength": 8},
}
_INTERPOLATION = {"No Interpolation": "none", "2x Frames": "2x", "4x Frames": "4x"}


class PresetFile:
    def __init__(self, name: str, defaults: dict | None = None):
        self.name, self.defaults = name, defaults or {}

    @property
    def file(self) -> Path:
        return paths.TOOLBOX_DATA_DIR / self.name

    def read(self) -> dict:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else dict(self.defaults)
        except (OSError, ValueError):
            return dict(self.defaults)

    def write(self, data: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.file)


filter_file = PresetFile("filter_presets.json", FILTERS)
workflow_file = PresetFile("workflow_presets.json")


def filter_presets(neutral: dict) -> dict[str, dict]:
    """The filter presets by name, without the values that change nothing (``neutral``)."""
    presets = {name: {k: v for k, v in values.items() if k in neutral and v != neutral[k]}
               for name, values in filter_file.read().items() if isinstance(values, dict)}
    presets.pop("none", None)
    return {"none": {}} | dict(sorted(presets.items()))


def workflows() -> dict[str, list[dict]]:
    """The saved chains of operations by name, as POST /api/postprocess takes them."""
    found = {}
    for name, preset in workflow_file.read().items():
        if isinstance(preset, dict) and name != "None":
            found[name] = preset["operations"] if isinstance(preset.get("operations"), list) else _old_workflow(preset)
    return dict(sorted(found.items()))


def _old_workflow(preset: dict) -> list[dict]:
    """FramePack Studio ran the chosen steps in a fixed order, with the settings of all of them."""
    p, steps = preset.get("params") or {}, preset.get("active_steps") or []

    def pick(**names) -> dict:
        return {new: p[old] for new, old in names.items() if p.get(old) is not None}

    build = {
        "upscale": lambda: pick(model="upscale_model", scale="upscale_factor", tile="tile_size", enhance_face="enhance_face",
                                denoise="denoise_strength", streaming="upscale_use_streaming"),
        "frames": lambda: pick(speed="speed_factor", streaming="frames_use_streaming")
        | {"interpolation": _INTERPOLATION.get(p.get("fps_mode"), "none")},
        "filters": lambda: pick(**{name: name for name in ("brightness", "contrast", "saturation", "temperature", "sharpen", "blur",
                                                           "denoise", "vignette", "s_curve_contrast", "film_grain_strength")}),
        "loop": lambda: pick(type="loop_type", loops="num_loops"),
        "export": lambda: pick(quality="export_quality", max_width="export_max_width") | {"format": str(p.get("export_format", "mp4")).lower()},
    }
    return [{"op": "interpolate" if step == "frames" else step, **build[step]()} for step in build if step in steps]
