"""LoRAs: those that belong to the models, and your own from a folder.

The model for image to video is two denoisers (see ``clips.py``), so its LoRAs are pairs. ``fast_clip:high`` is the half for the first one.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath

FOLDER = Path(os.environ.get("WAN_LORAS_DIR") or "loras")
STAGES = ("high", "low")  # noise: the denoiser of the first steps, and that of the others


@dataclass(frozen=True)
class AddOn:
    name: str
    label: str
    description: str
    repo: str
    file: str  # with {stage} in it, there is one for each denoiser
    size_gb: float

    @property
    def files(self) -> list[str]:
        return sorted({self.file.format(stage=stage) for stage in STAGES})


ADDONS = {
    a.name: a
    for a in [
        AddOn("fast", "Fast mode (LightX2V)", "Makes a video in 6 steps instead of 20.",
              "lightx2v/Wan2.1-I2V-14B-480P-StepDistill-CfgDistill-Lightx2v", "loras/Wan21_I2V_14B_lightx2v_cfg_step_distill_lora_rank64.safetensors", 0.74),
        AddOn("relight", "Relighting", "Gives the character the light of the video it is put into.",
              "Wan-AI/Wan2.2-Animate-14B", "relighting_lora/adapter_model.safetensors", 2.87),
        AddOn("fast_clip", "Fast mode for image to video (Lightning)", "Makes a video from a picture in 4 steps instead of 20.",
              "lightx2v/Wan2.2-Lightning", "Wan2.2-I2V-A14B-4steps-lora-rank64-Seko-V1/{stage}_noise_model.safetensors", 2.45),
        AddOn("transparent", "Transparency for image to video (Wan-Alpha)", "Moves cut-out pictures and keeps what is around them transparent.",
              "htdong/Wan-Alpha-I2V", "{stage}_noise.safetensors", 0.61),
        AddOn("transparent_vae", "Transparency: reading and writing pictures (Wan-Alpha)", "Belongs to the one above.",
              "htdong/Wan-Alpha-VAE", "Wan-Alpha-v2-VAE.bin", 3.58),
    ]
}


def scan(folder: Path | None = None) -> list[str]:
    """The LoRAs in the folder, as paths without the extension."""
    folder = folder or FOLDER
    return sorted(PurePath(p.relative_to(folder)).with_suffix("").as_posix() for p in folder.rglob("*.safetensors") if p.is_file()) if folder.is_dir() else []


def is_downloaded(addon: AddOn) -> bool:
    from huggingface_hub import try_to_load_from_cache

    return all(isinstance(try_to_load_from_cache(addon.repo, file), str) for file in addon.files)


def download(addon: AddOn, report: Callable[[str], None]) -> list[str]:
    from huggingface_hub import hf_hub_download

    if not is_downloaded(addon):
        report(f"Downloading {addon.label} ({addon.size_gb} GB, once)")
    return [hf_hub_download(addon.repo, file) for file in addon.files]


def find(name: str, report: Callable[[str], None]) -> str:
    """The file of an add-on, or of your own LoRA. ``name`` is checked against the list, so it can't lead elsewhere."""
    known, _, stage = name.partition(":")
    if known in ADDONS:
        addon = ADDONS[known]
        return download(addon, report)[addon.files.index(addon.file.format(stage=stage))]
    own = name.removeprefix("own/")
    if own not in scan():
        raise ValueError(f"There is no LoRA '{own}' in the folder")
    return str(FOLDER / f"{own}.safetensors")


def read(path: str) -> dict:
    """The weights, with the names that diffusers can convert."""
    import torch
    from safetensors.torch import load_file

    def name(key: str) -> str:
        """As PEFT saves it (Wan's own relighting LoRA, Wan-Alpha): the same names with another beginning, or with the adapter's name in them."""
        bare = key.removeprefix("base_model.model.").replace(".default.", ".")
        return f"diffusion_model.{bare}" if key.startswith("base_model.model.") or bare.startswith("blocks.") else key

    weights = {name(k): v for k, v in load_file(path).items()}
    return {k: v.to(torch.bfloat16) if v.is_floating_point() and v.ndim else v for k, v in weights.items()}


def label(name: str) -> str:
    known = name.partition(":")[0]
    return ADDONS[known].label if known in ADDONS else name.removeprefix("own/")


def stage(name: str) -> str | None:
    """Which of the two denoisers one of your LoRAs is for, by its file name. None: for both."""
    words = set(re.findall(r"(?<![a-z])(?:high|low)(?![a-z])|(?:high|low)(?=[ _.-]?noise)", PurePath(name).name.lower()))
    return words.pop() if len(words) == 1 else None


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
            report(f"Loading LoRA: {label(name)}")
            try:
                pipe.load_lora_weights(read(path), adapter_name=adapter(name))
            except Exception as e:
                raise ValueError(f"The LoRA '{label(name)}' doesn't fit this model. It needs one for Wan 2.1 or 2.2 with 14B. ({e})") from e
            loaded[name] = adapter(name)
    if wanted:
        pipe.set_adapters([loaded[name] for name in wanted], list(wanted.values()))
