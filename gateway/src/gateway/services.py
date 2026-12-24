"""The services behind the gateway, each described by the service.json in its own folder.

Nothing in the gateway is about one particular service: adding one means adding a folder with a manifest.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

KNOWN = {"id", "name", "group", "order", "description", "url", "status", "openapi", "routes", "gpu", "light", "embed", "saves", "bundles"}


NEVER = "(?!)"                      # a pattern that nothing matches


def _dig(body: Any, path: str) -> Any:
    """``_dig({"a": {"b": 1}}, "a.b")`` is 1; None where the path ends early."""
    for key in path.split("."):
        body = body.get(key) if isinstance(body, dict) else None
    return body


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    group: str
    description: str
    url: str
    status: Mapping[str, str]           # path: a cheap GET; where its answer says what is loaded
    routes: Mapping[str, str]           # public path prefix -> the service's own, e.g. /api/chatterbox -> /api
    openapi: Mapping[str, str] = field(default_factory=dict)
    order: int = 0
    gpu: str = ".*"                     # POST paths that may use the GPU ...
    light: str = NEVER                  # ... except these
    saves: str = NEVER                  # POST paths whose answers are results the service doesn't store: the gateway does
    bundles: str = ""                   # folders in its outputs that are one thing, e.g. frames/*
    embed: bool = False                 # it has a web UI of its own, shown inside AI Studio's
    folder: Optional[Path] = None

    @property
    def uses_gpu(self) -> bool:
        """Whether it has models at all. Without any, there is nothing to unload and nobody waits for it."""
        return self.gpu != NEVER

    def needs_gpu(self, method: str, path: str) -> bool:
        return method == "POST" and bool(re.fullmatch(self.gpu, path)) and not re.fullmatch(self.light, path)

    def to_internal(self, public: str) -> Optional[str]:
        return _swap(public, self.routes.items())

    def to_public(self, internal: str) -> Optional[str]:
        return _swap(internal, ((own, public) for public, own in self.routes.items()))

    def read_status(self, body: Any) -> dict[str, Any]:
        """The loaded models (None when the service can't name them) and the memory they take, if it says so."""
        if not isinstance(body, dict):
            raise ValueError("not a JSON object")
        loaded, vram = None, None
        if path := self.status.get("loaded"):
            value = _dig(body, path)
            loaded = [str(v) for v in value] if isinstance(value, list) else [str(value)] if value else []
        if path := self.status.get("vram_gb"):
            vram = _dig(body, path)
        elif path := self.status.get("vram_bytes"):
            value = _dig(body, path)
            vram = None if value is None else round(value / 1024**3, 2)
        return {"loaded": loaded, "vram_gb": vram}

    def snapshot(self) -> Optional[dict[str, Any]]:
        """The OpenAPI document kept in the service's folder, for when it isn't running."""
        file = self.folder / "openapi.json" if self.folder else None
        return json.loads(file.read_text(encoding="utf-8")) if file and file.is_file() else None


def _swap(path: str, prefixes) -> Optional[str]:
    """Replace the longest matching prefix, on a path boundary."""
    for old, new in sorted(prefixes, key=lambda p: -len(p[0])):
        if path == old or path.startswith(old + "/"):
            return new + path[len(old):]
    return None


def load_services(folder: Path, env: Mapping[str, str] = os.environ) -> dict[str, Service]:
    """Every ``<folder>/*/service.json``, in tab order. ``<ID>_URL`` (e.g. QWEN_CHAT_URL) overrides an address."""
    services = []
    for file in sorted(folder.glob("*/service.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        if unknown := data.keys() - KNOWN:
            raise ValueError(f"{file}: unknown key(s) {', '.join(sorted(unknown))}")
        url = (env.get(data["id"].upper().replace("-", "_") + "_URL") or "").strip() or data["url"]
        services.append(Service(**{**data, "url": url.rstrip("/"), "folder": file.parent}))
    if not services:
        raise ValueError(f"No service.json files under {folder}")
    return {s.id: s for s in sorted(services, key=lambda s: s.order)}
