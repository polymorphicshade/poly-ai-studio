"""The models on Hugging Face, and the qualities to choose from.

Bernini-R changes videos with words: https://github.com/bytedance/Bernini (Apache 2.0). It is made from Wan. The large one has two
halves, the first for the coarse steps and the second for the fine ones.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

Report = Callable[[str], None]


@dataclass(frozen=True)
class File:
    """A file, or a folder of files, of a repository."""
    repo: str
    revision: str
    path: str
    gb: float


@dataclass(frozen=True)
class Net:
    """The measures of a model."""
    heads: int
    layers: int
    inner: int


@dataclass(frozen=True)
class Half:
    weights: str        # the name of a GGUF file without its variant, or a whole path
    fast: File | None   # makes it need few steps, and no guidance
    refine: File | None


@dataclass(frozen=True)
class Quality:
    name: str
    label: str
    description: str
    net: Net
    halves: tuple[Half, ...]
    steps: int
    fast: bool          # with the addition that needs few steps


VARIANTS = {"q4_k_m": ("Q4_K_M", 9.7), "q5_k_m": ("Q5_K_M", 10.8), "q8_0": ("Q8_0", 15.4)}
BASE = "ByteDance/Bernini-R-Diffusers", "de8c4621d3ac75cc33efe3db8deaed2023e9ac8c"
GGUF = "neuregex/Bernini-R-GGUF", "8344f64a3a95447f00f297c0c0b7e2ec5922a07c"
_FAST = "rzgar/Bernini-R-LightX2V-4step-loras", "c17ea315dcd83e3cd98f852f41be47deb58ad667"
_LARGE = "sanaka87/i2vt-14b", "6a9d424d8a95703bcbd56fbd6b41dcf41378e03f"

TEXT = File(*BASE, "text_encoder", 11.4)
TOKENIZER = File(*BASE, "tokenizer", 0.02)
VAE = File(*BASE, "vae", 0.5)
SMALL = File("Comfy-Org/Bernini-R", "f7fd9812e54095d0c511d5e7429e6d8f6acc381a", "diffusion_models/wan2.1_bernini_1.3B_fp16.safetensors", 2.8)

LARGE_NET = Net(40, 40, 13824)
HALVES = (
    Half("bernini_r_high_noise_14B", File(*_FAST, "Bernini-R_LightX2V_high_noise.safetensors", 1.2), File(*_LARGE, "bernini_lora_step_200.safetensors", 1.3)),
    Half("bernini_r_low_noise_14B", File(*_FAST, "Bernini-R_LightX2V_low_noise.safetensors", 1.2), File(*_LARGE, "bernini_lora_low_step_200.safetensors", 1.3)),
)
QUALITIES = {q.name: q for q in (
    Quality("draft", "Draft", "The small model. For a first impression of what the words do", Net(12, 30, 8960),
            (Half(SMALL.path, None, File("sanaka87/i2vt-1.3b", "d80055d7eb597fbb10d59676b7c6ede5818d93ae", "bernini_lora_step_200.safetensors", 0.4)),), 20, False),
    Quality("fast", "Fast", "The large model in 4 steps", LARGE_NET, HALVES, 4, True),
    Quality("best", "Best", "The large model in 40 steps. It follows the words more closely, and takes at least 20 times as long as Fast", LARGE_NET, HALVES, 40, False),
)}


def weights_of(half: Half, variant: str) -> File:
    if half.weights == SMALL.path:
        return SMALL
    if variant not in VARIANTS:
        raise ValueError(f"EDIT_VARIANT has to be one of {', '.join(VARIANTS)}, and not {variant}")
    name, gb = VARIANTS[variant]
    return File(*GGUF, f"{half.weights}-{name}.gguf", gb)


def files_of(quality: Quality, variant: str, refine: bool = True) -> list[File]:
    """All that a quality needs."""
    more = [half.fast if quality.fast else half.refine if refine else None for half in quality.halves]
    return [TEXT, TOKENIZER, VAE, *(weights_of(half, variant) for half in quality.halves), *(f for f in more if f)]


def is_downloaded(file: File) -> bool:
    from huggingface_hub import snapshot_download, try_to_load_from_cache

    if Path(file.path).suffix:
        return isinstance(try_to_load_from_cache(file.repo, file.path, revision=file.revision), str)
    try:
        folder = Path(snapshot_download(file.repo, revision=file.revision, allow_patterns=[f"{file.path}/*"], local_files_only=True), file.path)
    except Exception:
        return False
    # One that was cut off has some of the files.
    parts = [f for f in folder.glob("*.safetensors")]
    return len(parts) == {TEXT.path: 3, VAE.path: 1, TOKENIZER.path: 0}[file.path] and any(folder.glob("*.json"))


def fetch(file: File, report: Report) -> Path:
    """The file or the folder on the disk. It downloads the first time."""
    from huggingface_hub import hf_hub_download, snapshot_download

    if not is_downloaded(file) and file.gb > 0.1:
        report(f"Downloading {file.path.rsplit('/', 1)[-1]} ({file.gb:g} GB, once)")
    if Path(file.path).suffix:
        return Path(hf_hub_download(file.repo, file.path, revision=file.revision))
    return Path(snapshot_download(file.repo, revision=file.revision, allow_patterns=[f"{file.path}/*"]), file.path)
