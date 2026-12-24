from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8080"  # where the services for text and speech are
    data_dir: Path = Path("data/characters")    # the database and the pictures
    outputs_dir: Path = Path("data/outputs")    # what the characters said out loud

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), Path(get("POLY_CHARACTER_DATA_DIR", cls.data_dir)),
                   Path(get("POLY_CHARACTER_OUTPUTS_DIR", cls.outputs_dir)))
