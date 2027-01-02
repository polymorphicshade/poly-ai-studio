from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8090"                  # its inner port: the local model, and other providers' with their keys
    control_url: str = "unix:///run/browser/control.sock"       # chromium/control.py, which starts and ends the browser. Or tcp://…
    devtools_url: str = "unix:///run/browser/devtools.sock"     # the browser's DevTools. Or tcp://…
    stream_url: str = "unix:///run/browser/stream.sock"         # its picture: Selkies. Or ws://…
    viewer_dir: Path = Path("/opt/viewer")                      # Selkies' web page
    data_dir: Path = Path("data/config/browser/chat")           # what was asked for and done
    files_dir: Path = Path("data/outputs/browser")              # what the browser has downloaded. The browser has this folder, too
    browser_files: str = "/data/downloads"                      # what it is called there
    idle: float = 30                                            # minutes until the browser is closed if nobody uses it; 0: never
    https_port: int = 0                                         # where browsers find AI Studio over https; 0: nowhere

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        https = get("HTTPS", "0").lower() not in ("0", "false", "no", "off")
        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), get("BROWSER_CONTROL_URL", cls.control_url), get("BROWSER_DEVTOOLS_URL", cls.devtools_url),
                   get("BROWSER_STREAM_URL", cls.stream_url), Path(get("BROWSER_VIEWER_DIR", cls.viewer_dir)), Path(get("BROWSER_DATA_DIR", cls.data_dir)),
                   Path(get("BROWSER_FILES_DIR", cls.files_dir)), cls.browser_files, float(get("BROWSER_IDLE_MINUTES", cls.idle)), int(get("HTTPS_PORT", 8443)) if https else 0)
