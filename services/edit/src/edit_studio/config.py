from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8080"  # where Qwen Chat is, which can word the changes better
    data_dir: Path = Path("data/config/edit")   # the projects, with all their videos, pictures and sounds
    outputs_dir: Path = Path("data/outputs/edit")
    variant: str = "q4_k_m"                     # how much the large model is compressed: see weights.VARIANTS
    mock: bool = False                          # no model: for tests, and to work on the rest without a GPU

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ, **more) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), Path(get("EDIT_DATA_DIR", cls.data_dir)), Path(get("EDIT_OUTPUTS_DIR", cls.outputs_dir)),
                   get("EDIT_VARIANT", cls.variant).lower(), **more)
