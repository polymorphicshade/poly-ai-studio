from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    gateway_url: str = "http://127.0.0.1:8090"      # its inner port: the local model, and other providers' with their keys
    n8n_url: str = "http://127.0.0.1:5678"          # n8n itself, as server/ starts it: nobody has to sign in
    data_dir: Path = Path("data/config/n8n/chats")  # what was asked for and done

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        def get(name: str, default: object) -> str:
            return (env.get(name) or "").strip() or str(default)

        return cls(get("GATEWAY_URL", cls.gateway_url).rstrip("/"), get("N8N_SERVER_URL", cls.n8n_url).rstrip("/"), Path(get("N8N_DATA_DIR", cls.data_dir)))
