from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8090"              # its inner port: the Code, Blender and Pixel Art services are behind it
    worker_url: str = "unix:///run/godot/godot.sock"        # where Godot runs: worker/server.py
    data_dir: Path = Path("data/code/games")                # the games. The Code service has the folder above: its agents work in here
    timeout: float = 900                                    # the longest that an export may take, in seconds
    autosave: float = 5                                     # a version is saved when nothing has changed for this many minutes; 0: never

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), get("GODOT_WORKER_URL", cls.worker_url), Path(get("GODOT_DATA_DIR", cls.data_dir)),
                   float(get("GODOT_TIMEOUT", cls.timeout)), float(get("GODOT_AUTOSAVE_MINUTES", cls.autosave)))
