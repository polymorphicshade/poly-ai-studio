from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8090"      # its inner port: the local model, and other providers' with their keys
    docker_host: str = "unix:///var/run/docker.sock"
    config_dir: Path = Path("data/config/code")     # the list of instances
    data_dir: Path = Path("data/code")              # homes/ and work/, which the agents get
    image: str = "ai-studio-code-agent"
    godot_image: str = "ai-studio-godot-agent"      # the same with Godot, for games
    network: str = "ai-studio-agents"
    relay_url: str = "http://code:8001"             # where the agents find the models
    chat_context: int = 65536                       # how much the local model can hold, in tokens
    memory: str = ""                                # the most an instance can use, e.g. 8g. Empty: no limit

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(
            get("GATEWAY_URL", cls.gateway_url).rstrip("/"), get("DOCKER_HOST", cls.docker_host),
            Path(get("CODE_CONFIG_DIR", cls.config_dir)), Path(get("CODE_DATA_DIR", cls.data_dir)),
            get("CODE_IMAGE", cls.image), get("CODE_GODOT_IMAGE", cls.godot_image), get("CODE_NETWORK", cls.network), get("CODE_RELAY_URL", cls.relay_url).rstrip("/"),
            int(get("CHAT_CONTEXT", cls.chat_context)), get("CODE_MEMORY", ""))
