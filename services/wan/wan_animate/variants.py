"""The models to choose from. All of them are Wan2.2-Animate-14B, compressed more or less.

The denoiser comes from a GGUF file, everything else from Wan's own repository. The official denoiser is not offered:
it is a 69 GB download that needs more than 24 GB of GPU memory, and Q8_0 looks the same.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass

BASE_REPO = "Wan-AI/Wan2.2-Animate-14B-Diffusers"
GGUF_REPO = "QuantStack/Wan2.2-Animate-14B-GGUF"
BASE_GB = 13.2  # text encoder, image encoder and VAE


@dataclass(frozen=True)
class Variant:
    name: str
    label: str
    description: str
    size_gb: float = 0.0
    gguf_file: str | None = None

    def to_dict(self) -> dict:
        return asdict(self) | {"approx_download_gb": round(self.size_gb + BASE_GB, 1) if self.size_gb else 0}


def _gguf(quant: str, size_gb: float, note: str) -> Variant:
    return Variant(f"q{quant[1:].lower()}", f"GGUF {quant}", note, size_gb, f"Wan2.2-Animate-14B-{quant}.gguf")


MOCK = Variant("mock", "Mock (no model)", "Draws the skeleton. For testing without a GPU.")
VARIANTS = {
    v.name: v
    for v in [
        _gguf("Q8_0", 18.7, "Looks like the original. On 24 GB, only for 480p and short segments."),
        _gguf("Q6_K", 14.6, "Close to the original. Fits 24 GB at 480p."),
        _gguf("Q5_K_M", 13.0, "A little better than Q4_K_M, with less room for 720p."),
        _gguf("Q4_K_M", 11.5, "Good quality, with room for 720p on 24 GB."),
        _gguf("Q3_K_M", 8.6, "For 16 GB. Details suffer."),
        _gguf("Q2_K", 6.5, "For 12 GB. Noticeably worse."),
        MOCK,
    ]
}
DEFAULT_VARIANT = os.environ.get("WAN_VARIANT") or "q4_k_m"


def list_variants() -> list[Variant]:
    mock = os.environ.get("WAN_ENABLE_MOCK", "") in ("1", "true", "yes")
    return [v for v in VARIANTS.values() if v is not MOCK or mock]


def get_variant(name: str | None) -> Variant:
    name = (name or DEFAULT_VARIANT).lower()
    found = {v.name: v for v in list_variants()}
    if name not in found:
        raise ValueError(f"There is no model '{name}'. Choose one of: {', '.join(found)}")
    return found[name]
