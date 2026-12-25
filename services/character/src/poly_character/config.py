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
    speech_gb: float = 8.0                      # GPU memory the chat model leaves to the speech model; 0: they take turns

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), Path(get("CHARACTER_DATA_DIR", cls.data_dir)),
                   Path(get("CHARACTER_OUTPUTS_DIR", cls.outputs_dir)), float(get("CHARACTER_SPEECH_GB", cls.speech_gb)))
