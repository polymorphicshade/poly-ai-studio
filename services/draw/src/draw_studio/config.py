from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8090"      # its inner port: the local model, and other providers' with their keys
    excalidash_url: str = "http://127.0.0.1:8001"   # ExcaliDash's backend, which has the drawings
    data_dir: Path = Path("data/config/draw/chats") # what was asked for and done

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), get("DRAW_EXCALIDASH_URL", cls.excalidash_url).rstrip("/"), Path(get("DRAW_DATA_DIR", cls.data_dir)))
