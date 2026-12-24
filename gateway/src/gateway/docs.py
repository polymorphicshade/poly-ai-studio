"""One OpenAPI document for the gateway and every service behind it."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from .hub import Hub
from .services import Service

METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}

SWAGGER = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI Studio API</title>
<link rel="icon" href="/favicon.svg">
<link rel="stylesheet" href="/swagger/swagger-ui.css">
</head>
<body>
<div id="swagger-ui"></div>
<script src="/swagger/swagger-ui-bundle.js"></script>
<script>SwaggerUIBundle({url: "/openapi.json", dom_id: "#swagger-ui", deepLinking: true, docExpansion: "none", filter: true})</script>
</body>
</html>
"""


def _rename_refs(node: Any, prefix: str) -> Any:
    """Point every reference at the service's own copy of the schema."""
    if isinstance(node, dict):
        return {k: re.sub(r"^#/components/(\w+)/", rf"#/components/\1/{prefix}", v)
                if k == "$ref" and isinstance(v, str) else _rename_refs(v, prefix) for k, v in node.items()}
    if isinstance(node, list):
        return [_rename_refs(v, prefix) for v in node]
    return node


def _add(merged: dict[str, Any], service: Service, doc: dict[str, Any]) -> None:
    prefix = service.id.replace("-", "_") + "_"
    for path, item in doc.get("paths", {}).items():
        public = service.to_public(service.openapi.get("prefix", "") + path)
        if public is None:
            continue
        item = _rename_refs(item, prefix)
        for method, operation in item.items():
            if method in METHODS:
                operation["tags"] = [service.name]
                operation.pop("security", None)
                if "operationId" in operation:
                    operation["operationId"] = prefix + operation["operationId"]
        merged["paths"][public] = item
    for kind, entries in doc.get("components", {}).items():
        if kind != "securitySchemes":
            target = merged.setdefault("components", {}).setdefault(kind, {})
            target.update({prefix + name: _rename_refs(entry, prefix) for name, entry in entries.items()})


async def merged_openapi(own: dict[str, Any], hub: Hub) -> dict[str, Any]:
    """``own`` (the gateway's document) with the paths of every service, as the gateway serves them."""
    merged = {**own, "paths": dict(own["paths"]), "components": {k: dict(v) for k, v in own.get("components", {}).items()}, "tags": list(own.get("tags", []))}
    services = list(hub.services.values())
    for service, (doc, live) in zip(services, await asyncio.gather(*(hub.openapi(s) for s in services))):
        note = "" if live else " (not running: this is a saved copy)" if doc else " (not running: start it to see its endpoints here)"
        merged["tags"].append({"name": service.name, "description": service.description + note})
        if doc:
            _add(merged, service, doc)
    return merged
