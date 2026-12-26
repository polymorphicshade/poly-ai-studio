"""Plots: the same video with one, two or three options changed step by step, shown side by side."""

from __future__ import annotations

import itertools
import re

import numpy as np

MAX_VIDEOS = 100

# axis: (label, kind, example). ``option`` axes set the API option of that name; the prompt axes change the prompt.
AXES = {
    "model": ("Model", "choice", ["original", "f1"]),
    "latent_type": ("Start from", "choice", ["black", "noise"]),
    "cache": ("Speed-up", "choice", ["magcache", "teacache", "none"]),
    "prompt_add": ("Add to the prompt", "text", ""),
    "prompt_replace": ("Replace in the prompt", "text", ""),
    "seed": ("Seed", "number", "1000-10000 [3]"),
    "steps": ("Steps", "number", "15-30 [3]"),
    "seconds": ("Length", "number", "1-3 [3]"),
    "blend_sections": ("Blend sections", "number", "3-7 [3]"),
    "distilled_cfg": ("Distilled CFG", "number", "5-15 [3]"),
    "cfg": ("CFG", "number", "1-3 [3]"),
    "cfg_rescale": ("CFG rescale", "number", "0-1 [3]"),
    "end_frame_strength": ("End frame strength", "number", "0.05-0.95 [3]"),
    "face_strength": ("Strength of the face", "number", "0-1 [3]"),
    "latent_window_size": ("Latent window", "number", "5-13 [3]"),
    "magcache_threshold": ("MagCache tolerance", "number", "0.05-0.25 [3]"),
    "magcache_max_skips": ("MagCache skips in a row", "number", "1-5 [3]"),
    "magcache_retention": ("MagCache early steps", "number", "0.1-0.5 [3]"),
    "teacache_steps": ("TeaCache steps", "number", "5-25 [3]"),
    "teacache_threshold": ("TeaCache threshold", "number", "0.05-0.3 [3]"),
}

_RANGE = re.compile(r"^\s*(-?\d*\.?\d+)\s*-\s*(-?\d*\.?\d+)\s*\[\s*(\d+)\s*\]\s*$")


def parse_values(text: str) -> list:
    """"a, b" are two values, and "10-30 [3]" three numbers from 10 to 30."""
    if match := _RANGE.match(text):
        start, end, count = float(match[1]), float(match[2]), int(match[3])
        if not 1 <= count <= MAX_VIDEOS:
            raise ValueError(f"[{count}] must be between 1 and {MAX_VIDEOS}")
        return [round(float(v), 4) for v in np.linspace(start, end, count)]
    return [part.strip() for part in text.split(",") if part.strip()]


def read_axis(name: str, given, choices: dict[str, list[str]], limits: dict, integers: set[str]) -> dict:
    """{"axis", "label", "values"} from what a client sent: {"axis": "steps", "values": [15, 20] or "15-30 [3]"}.
    ValueError if there is something wrong with it."""
    if not isinstance(given, dict) or given.get("axis") not in AXES:
        raise ValueError(f"{name} needs an \"axis\": one of {', '.join(AXES)}")
    axis, values = given["axis"], given.get("values")
    label, kind, _ = AXES[axis]
    values = parse_values(values) if isinstance(values, str) else list(values) if isinstance(values, (list, tuple)) else []
    if kind == "number":
        lo, hi = limits.get(axis, (0, 2**32 - 1))
        numbers = []
        for value in values:
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"{name}: {value!r} is not a number")
            if not lo <= value <= hi:
                raise ValueError(f"{name}: {axis} must be between {lo} and {hi}")
            numbers.append(round(value) if axis in integers else value)
        values = numbers
    else:
        values = [str(v) for v in values]
        if kind == "choice" and (wrong := [v for v in values if v not in choices[axis]]):
            raise ValueError(f"{name}: {wrong[0]!r} is not one of {', '.join(choices[axis])}")
    values = list(dict.fromkeys(values))
    if not values:
        raise ValueError(f"{name} needs values")
    return {"axis": axis, "label": label, "values": values}


def check(axes: list[dict], prompt: str) -> None:
    """ValueError if the axes don't go together."""
    names = [a["axis"] for a in axes]
    for name in names:
        if names.count(name) > 1 and AXES[name][1] != "text":
            raise ValueError(f"Two axes change {name}")
    for axis in axes:
        if axis["axis"] == "prompt_replace" and axis["values"][0] not in prompt:
            raise ValueError(f"The prompt doesn't contain '{axis['values'][0]}', the first value to replace")
    if (count := int(np.prod([len(a["values"]) for a in axes]))) > MAX_VIDEOS:
        raise ValueError(f"That would be {count} videos; a plot can have {MAX_VIDEOS}")


def cells(axes: list[dict], prompt: str):
    """For every video of the plot: (its place, the options it changes)."""
    for place in itertools.product(*(range(len(a["values"])) for a in axes)):
        changes, text = {}, prompt
        for axis, i in zip(axes, place):
            name, value = axis["axis"], axis["values"][i]
            if name == "prompt_add":
                text = f"{text} {value}"
            elif name == "prompt_replace":
                text = text.replace(axis["values"][0], value)
            else:
                changes[name] = value
        yield place, changes | {"prompt": text}
