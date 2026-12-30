from __future__ import annotations

import os
import shlex
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8090"      # its inner port: the turns on the GPU, the models that chat, and Wan
    api_base_url: str = "/api"                      # what the links in the answers begin with
    comfyui_dir: Path = Path("comfyui")             # ComfyUI, with SpriteKiln in custom_nodes/spritekiln, and node_info.json
    comfyui_python: str = "python"                  # the environment with PyTorch
    comfyui_args: list[str] = field(default_factory=list)  # more flags for ComfyUI
    web_dir: Path = Path("web")                     # what is added to SpriteKiln's page
    models_dir: Path = Path("data/models/pixel-art")
    outputs_dir: Path = Path("data/outputs/pixel-art")
    data_dir: Path = Path("data/config/pixel-art")  # projects, the history, and the pictures that people give to the tools
    keep_in_ram: bool = False                       # let ComfyUI use as much RAM as it likes
    idle_minutes: float = 10                        # after this time without work, ComfyUI ends. 0: never
    offline: bool = False
    hf_token: str = ""

    @property
    def kiln_dir(self) -> Path:
        return self.comfyui_dir / "custom_nodes" / "spritekiln"

    @property
    def input_dir(self) -> Path:
        return self.data_dir / "input"

    @property
    def previews_dir(self) -> Path:
        """Pictures between the steps of a tool. ComfyUI would delete them when it ends."""
        return self.data_dir / "previews"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        def get(name: str, default: object = "") -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(
            gateway_url=get("GATEWAY_URL", cls.gateway_url).rstrip("/"), api_base_url=get("API_BASE_URL", cls.api_base_url).rstrip("/"),
            comfyui_dir=Path(get("PIXEL_ART_COMFYUI_DIR", cls.comfyui_dir)), comfyui_python=get("PIXEL_ART_COMFYUI_PYTHON", cls.comfyui_python),
            comfyui_args=shlex.split(get("PIXEL_ART_COMFYUI_ARGS")), web_dir=Path(get("PIXEL_ART_WEB_DIR", cls.web_dir)),
            models_dir=Path(get("PIXEL_ART_MODELS_DIR", cls.models_dir)), outputs_dir=Path(get("PIXEL_ART_OUTPUTS_DIR", cls.outputs_dir)),
            data_dir=Path(get("PIXEL_ART_DATA_DIR", cls.data_dir)), keep_in_ram=get("PIXEL_ART_KEEP_IN_RAM", "0") == "1",
            idle_minutes=float(get("PIXEL_ART_IDLE_MINUTES", cls.idle_minutes)), offline=get("HF_HUB_OFFLINE", "0").lower() in ("1", "true", "yes", "on"),
            hf_token=get("HF_TOKEN"))
