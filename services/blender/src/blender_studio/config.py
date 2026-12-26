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
    desktop_url: str = "unix:///run/blender/desktop.sock"       # the Blender with a window: worker/desktop.py
    stream_url: str = "unix:///run/blender/stream.sock"         # its picture: Selkies. Or ws://…
    viewer_dir: Path = Path("/opt/viewer")                      # Selkies' web page
    idle: float = 30                                            # minutes until that Blender is closed if nobody looks at it; 0: never
    https_port: int = 0                                         # where browsers find AI Studio over https; 0: nowhere

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        https = get("HTTPS", "0").lower() not in ("0", "false", "no", "off")
        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), get("BLENDER_WORKER_URL", cls.worker_url),
                   Path(get("BLENDER_DATA_DIR", cls.data_dir)), float(get("BLENDER_TIMEOUT", cls.timeout)),
                   get("BLENDER_DESKTOP_URL", cls.desktop_url), get("BLENDER_STREAM_URL", cls.stream_url), Path(get("BLENDER_VIEWER_DIR", cls.viewer_dir)),
                   float(get("BLENDER_IDLE_MINUTES", cls.idle)), int(get("HTTPS_PORT", 8443)) if https else 0)
