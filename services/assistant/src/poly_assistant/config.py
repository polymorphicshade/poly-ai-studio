from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8080"  # where the services for text and speech are
    data_dir: Path = Path("data/assistants")    # the database and the pictures
    outputs_dir: Path = Path("data/outputs")    # what the assistants said out loud
    speech_gb: float = 8.0                      # GPU memory the chat model leaves to the speech model; 0: they take turns

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        # The same room as for characters, or else the chat model would load again when you go back and forth.
        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), Path(get("ASSISTANT_DATA_DIR", cls.data_dir)),
                   Path(get("ASSISTANT_OUTPUTS_DIR", cls.outputs_dir)), float(get("CHARACTER_SPEECH_GB", cls.speech_gb)))
