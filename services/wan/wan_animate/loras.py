"""LoRAs: the two that belong to Wan-Animate, and your own from a folder."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath

FOLDER = Path(os.environ.get("WAN_LORAS_DIR") or "loras")


@dataclass(frozen=True)
class AddOn:
    name: str
    label: str
    description: str
    repo: str
    file: str
    size_gb: float


ADDONS = {
    a.name: a
    for a in [
        AddOn("fast", "Fast mode (LightX2V)", "Makes a video in 6 steps instead of 20.",
              "lightx2v/Wan2.1-I2V-14B-480P-StepDistill-CfgDistill-Lightx2v", "loras/Wan21_I2V_14B_lightx2v_cfg_step_distill_lora_rank64.safetensors", 0.74),
        AddOn("relight", "Relighting", "Gives the character the light of the video it is put into.",
              "Wan-AI/Wan2.2-Animate-14B", "relighting_lora/adapter_model.safetensors", 2.87),
    ]
}


def scan(folder: Path | None = None) -> list[str]:
    """The LoRAs in the folder, as paths without the extension."""
    folder = folder or FOLDER
    return sorted(PurePath(p.relative_to(folder)).with_suffix("").as_posix() for p in folder.rglob("*.safetensors") if p.is_file()) if folder.is_dir() else []


def is_downloaded(addon: AddOn) -> bool:
    from huggingface_hub import try_to_load_from_cache

    return isinstance(try_to_load_from_cache(addon.repo, addon.file), str)


def download(addon: AddOn, report: Callable[[str], None]) -> str:
    from huggingface_hub import hf_hub_download

    if not is_downloaded(addon):
        report(f"Downloading {addon.label} ({addon.size_gb} GB, once)")
    return hf_hub_download(addon.repo, addon.file)


def find(name: str, report: Callable[[str], None]) -> str:
    """The file of an add-on, or of your own LoRA. ``name`` is checked against the list, so it can't lead elsewhere."""
    if name in ADDONS:
        return download(ADDONS[name], report)
    own = name.removeprefix("own/")
    if own not in scan():
        raise ValueError(f"There is no LoRA '{own}' in the folder")
    return str(FOLDER / f"{own}.safetensors")


def read(path: str) -> dict:
    """The weights, with the names that diffusers can convert."""
    import torch
    from safetensors.torch import load_file

    weights = load_file(path)
    # As PEFT saves it (Wan's own relighting LoRA): the same names with another beginning.
    weights = {f"diffusion_model.{k.removeprefix('base_model.model.')}" if k.startswith("base_model.model.") else k: v for k, v in weights.items()}
    return {k: v.to(torch.bfloat16) if v.is_floating_point() and v.ndim else v for k, v in weights.items()}


def adapter(name: str) -> str:
    """The name PEFT knows a LoRA by: it becomes part of module names, where dots have a meaning."""
    return "".join(c if c.isalnum() else "_" for c in name)


def apply(pipe, wanted: dict[str, float], report: Callable[[str], None]) -> None:
    """Loads what isn't loaded yet, drops what is no longer used, and sets the strengths."""
    wanted = {name: weight for name, weight in wanted.items() if weight}
    loaded: dict[str, str] = getattr(pipe, "_studio_loras", {})
    pipe._studio_loras = loaded
    gone = [name for name in loaded if name not in wanted]
    if gone:
        pipe.delete_adapters([loaded.pop(name) for name in gone])
    for name in wanted:
        if name not in loaded:
            path = find(name, report)
            label = ADDONS[name].label if name in ADDONS else name.removeprefix("own/")
            report(f"Loading LoRA: {label}")
            try:
                pipe.load_lora_weights(read(path), adapter_name=adapter(name))
            except Exception as e:
                raise ValueError(f"The LoRA '{label}' doesn't fit this model. It needs one for Wan 2.1 or 2.2 with 14B. ({e})") from e
            loaded[name] = adapter(name)
    if wanted:
        pipe.set_adapters([loaded[name] for name in wanted], list(wanted.values()))
