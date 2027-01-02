"""The services behind the gateway, each described by the service.json in its own folder.

Nothing in the gateway is about one particular service: adding one means adding a folder with a manifest.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Optional

KNOWN = {"id", "name", "group", "order", "description", "url", "status", "openapi", "routes", "gpu", "light", "embed", "saves", "bundles", "jobs", "open", "own_models", "tools", "off_limits", "restart"}

NEVER = "(?!)"                      # a pattern that nothing matches


def dig(body: Any, path: str) -> Any:
    """``dig({"a": {"b": 1}}, "a.b")`` is 1; None where the path ends early."""
    for key in path.split("."):
        body = body.get(key) if isinstance(body, dict) else None
    return body


@dataclass(frozen=True)
class Rule:
    """How the gateway follows and stops the work that a POST starts: one of ``jobs`` in a service.json.

    In the paths, ``{1}`` is the first group of ``path``, ``{job}`` the id of the gateway's job, which the service gets in the
    header X-Job-Id, and ``{id}`` that of the service's own job, from its answer."""
    path: str
    follow: str = ""                    # the answer comes at once and the work goes on: where to ask how it is going
    at: str = ""                        # where in those answers it says so; empty: they are about nothing else
    progress: str = ""                  # the answer comes when the work is done: where to ask in the meantime
    step: str = "step"                  # where that has the numbers
    total: str = "total"
    cancel: str = ""                    # what stops it, e.g. "DELETE /api/jobs/{id}"
    together: bool = False              # several can run at once; otherwise they go one after the other, unless the service has a queue
    adopt: bool = False                 # work that was started without /api/jobs is listed there too

    def fill(self, template: str, path: str, **names: str) -> str:
        names |= {str(i): value or "" for i, value in enumerate(re.fullmatch(self.path, path).groups(), 1)}
        return re.sub(r"\{(\w+)\}", lambda m: names[m[1]], template)


@dataclass(frozen=True)
class Place:
    """A folder for models of your own: one of ``own_models`` in a service.json."""
    name: str
    folder: str                         # below the models folder
    types: tuple[str, ...]              # the files it takes, e.g. .safetensors


@dataclass(frozen=True)
class Shortcut:
    """Something common that models in a chat can do with one call, without looking up how: one of ``tools`` in a service.json."""
    name: str
    description: str                    # for the model: what it does, and when to use it
    call: str                           # the request, with the service's own path, e.g. "GET /api/pages/{page}"
    properties: Mapping[str, Any] = field(default_factory=dict)  # JSON schemas. Those that aren't in the path go to the query or the body
    required: tuple[str, ...] = ()


@dataclass(frozen=True)
class Embed:
    """A service's own web UI, which AI Studio shows on the service's tab: ``embed`` in a service.json. It gets a port of its own."""
    setting: str                        # what its settings begin with: with WEBUI, they are WEBUI_PORT, WEBUI_HTTPS_PORT and WEBUI_URL
    port: int
    https_port: int
    url: str = ""                       # where it is, if it isn't the service itself that has it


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
    jobs: tuple[Rule, ...] = ()         # the first whose path fits counts
    own_models: tuple[Place, ...] = ()
    open: str = NEVER                   # GET paths that everyone can use, also while there is a password: their addresses are secrets
    embed: Optional[Embed] = None       # it has a web UI of its own, shown inside AI Studio's
    tools: tuple[Shortcut, ...] = ()
    off_limits: str = NEVER             # what models in a chat can't do, e.g. "POST /api/instances.*"; nothing can be deleted anyway
    restart: str = ""                   # POST path that restarts all containers: only one service can do it
    folder: Optional[Path] = None

    @property
    def uses_gpu(self) -> bool:
        """Whether it has models at all. Without any, there is nothing to unload and nobody waits for it."""
        return self.gpu != NEVER

    def needs_gpu(self, method: str, path: str) -> bool:
        return method == "POST" and bool(re.fullmatch(self.gpu, path)) and not re.fullmatch(self.light, path)

    def rule(self, path: str) -> Rule:
        """How work that is started with a POST to ``path`` is followed. Without any rule, it can only be waited for."""
        return next((r for r in self.jobs if re.fullmatch(r.path, path)), Rule(".*"))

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
            value = dig(body, path)
            loaded = [str(v) for v in value] if isinstance(value, list) else [str(value)] if value else []
        if path := self.status.get("vram_gb"):
            vram = dig(body, path)
        elif path := self.status.get("vram_bytes"):
            value = dig(body, path)
            vram = None if value is None else round(value / 1024**3, 2)
        return {"loaded": loaded, "vram_gb": vram}

    def snapshot(self) -> Optional[dict[str, Any]]:
        """The OpenAPI document kept in the service's folder, for when it isn't running."""
        file = self.folder / "openapi.json" if self.folder else None
        return json.loads(file.read_text(encoding="utf-8")) if file and file.is_file() else None


def is_open(services: Mapping[str, Service], method: str, path: str) -> bool:
    """Whether a request to the gateway needs no password. ``path`` is the one that would be forwarded, with its escaped characters."""
    return method in ("GET", "HEAD") and any((own := s.to_internal(path)) is not None and re.fullmatch(s.open, own, re.ASCII) for s in services.values())


def _swap(path: str, prefixes) -> Optional[str]:
    """Replace the longest matching prefix, on a path boundary."""
    for old, new in sorted(prefixes, key=lambda p: -len(p[0])):
        if path == old or path.startswith(old + "/"):
            return new + path[len(old):]
    return None


def load_services(folder: Path, env: Mapping[str, str] = os.environ) -> dict[str, Service]:
    """Every ``<folder>/*/service.json``, in tab order. ``<ID>_URL`` (e.g. QWEN_CHAT_URL) overrides an address, and
    ``<ID>_EMBED_URL`` that of a web UI somewhere else."""
    services = []
    for file in sorted(folder.glob("*/service.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        if unknown := data.keys() - KNOWN:
            raise ValueError(f"{file}: unknown key(s) {', '.join(sorted(unknown))}")
        name = data["id"].upper().replace("-", "_")
        url = (env.get(f"{name}_URL") or "").strip() or data["url"]
        try:
            jobs = tuple(Rule(**rule) for rule in data.get("jobs", []))
        except TypeError as e:
            raise ValueError(f"{file}: jobs: {e}") from e
        try:
            own = tuple(Place(**{**place, "types": tuple(place["types"])}) for place in data.get("own_models", []))
        except (TypeError, KeyError) as e:
            raise ValueError(f"{file}: own_models: {e}") from e
        try:
            tools = tuple(Shortcut(**{**tool, "required": tuple(tool.get("required", ()))}) for tool in data.get("tools", []))
        except TypeError as e:
            raise ValueError(f"{file}: tools: {e}") from e
        try:
            embed = Embed(**data["embed"]) if data.get("embed") else None
        except TypeError as e:
            raise ValueError(f"{file}: embed: {e}") from e
        if embed and (there := (env.get(f"{name}_EMBED_URL") or "").strip() or embed.url):
            embed = replace(embed, url=there.rstrip("/"))
        services.append(Service(**{**data, "url": url.rstrip("/"), "folder": file.parent, "jobs": jobs, "own_models": own, "tools": tools, "embed": embed}))
    if not services:
        raise ValueError(f"No service.json files under {folder}")
    return {s.id: s for s in sorted(services, key=lambda s: s.order)}
