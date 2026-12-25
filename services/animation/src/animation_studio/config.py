from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8080"  # where Qwen Image and Framepack are
    data_dir: Path = Path("data/animations")    # the projects
    outputs_dir: Path = Path("data/outputs")    # the finished videos

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), Path(get("ANIMATION_DATA_DIR", cls.data_dir)),
                   Path(get("ANIMATION_OUTPUTS_DIR", cls.outputs_dir)))
