from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8080"  # where the speech services are, and this one's own turn on the GPU
    data_dir: Path = Path("data/config/talk")   # the faces
    outputs_dir: Path = Path("data/outputs/talk")
    keep_in_ram: bool = True                    # what leaves the GPU waits in RAM, and is back in seconds
    compile: bool = True                        # the Live model is compiled when it is first used: minutes once, and much faster after that
    mock: bool = False                          # no model: for tests, and to work on the rest without a GPU

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ, **more) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        def on(name: str) -> bool:
            return get(name, 1).lower() not in ("0", "false", "no", "off")

        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), Path(get("TALK_DATA_DIR", cls.data_dir)), Path(get("TALK_OUTPUTS_DIR", cls.outputs_dir)),
                   on("TALK_KEEP_IN_RAM"), on("TALK_COMPILE"), **more)
