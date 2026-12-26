from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8090"                  # its inner port: the local model, and other providers' with their keys
    worker_url: str = "unix:///run/blender/blender.sock"        # where Blender runs: worker/server.py
    data_dir: Path = Path("data/config/blender")                # the projects
    timeout: float = 300                                        # the longest that one step in Blender may take, in seconds

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), get("BLENDER_WORKER_URL", cls.worker_url),
                   Path(get("BLENDER_DATA_DIR", cls.data_dir)), float(get("BLENDER_TIMEOUT", cls.timeout)))
