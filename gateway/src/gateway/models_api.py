"""The API for the model files: /api/models."""

from __future__ import annotations

import asyncio
import errno
import os
import secrets
import shutil
from pathlib import Path
from typing import Literal, Optional

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from starlette.requests import ClientDisconnect

from .files import zip_stream
from .hub import Hub, ServiceError
from .models import Model, Models

SORTS = {"largest": (lambda m: m.size, True), "newest": (lambda m: m.modified, True), "oldest": (lambda m: m.modified, False),
         "name": (lambda m: m.name.lower(), False)}
BLOCK = 4 * 1024 * 1024
EXAMPLE = "wan/huggingface/hub/models--Wan-AI--Wan2.2-Animate-14B"


def _describe(model: Model) -> dict:
    return {"path": model.path, "name": model.name, "source": model.source, "service": model.service, "kind": model.kind, "own": model.own,
            "size": model.size, "modified": model.modified, "count": len(model.files())}


def _disk(folder: Path) -> Optional[dict[str, int]]:
    """Of the disk that a folder is on, or will be."""
    there = next((p for p in (folder, *folder.parents) if p.exists()), None)
    try:
        usage = shutil.disk_usage(there) if there else None
    except OSError:
        return None
    return {"free": usage.free, "total": usage.total} if usage else None


def add_model_routes(app: FastAPI, root: Path, hub: Hub) -> None:
    models = Models(root, hub.services)

    @app.get("/api/models", tags=["Models"], summary="The models on the disk, and the folders for your own")
    def list_models(service: Optional[str] = Query(None, description="Only this service's"), search: str = Query("", description="Only those with these words in their name or path"),
                    sort: Literal["largest", "newest", "oldest", "name"] = "largest"):
        """`kind` is `file`, `folder` (it only works as a whole), `repository` (in Hugging Face's cache) or `unfinished` (a download that stopped,
        or still runs). `own`: it is in one of the `places` for your own models, so no service downloads it again."""
        if service is not None and service not in hub.services:
            raise HTTPException(404, f"No such service: {service}")
        everything = models.find()
        rows = {s.id: {"id": s.id, "name": s.name, "models": 0, "size": 0} for s in hub.services.values() if s.uses_gpu or s.own_models}
        for model in everything:
            row = rows.setdefault(model.service, {"id": model.service, "name": hub.services[model.service].name, "models": 0, "size": 0})
            row["models"] += 1
            row["size"] += model.size
        paths = {m.path for m in models.find(service, search)} if service or search.strip() else None
        found = [m for m in everything if paths is None or m.path in paths]
        key, reverse = SORTS[sort]
        found.sort(key=key, reverse=reverse)
        return {
            "total": len(found), "size": sum(m.size for m in found), "disk": _disk(root), "services": list(rows.values()),
            "places": [{"folder": p.folder, "name": p.name, "service": s.id, "types": list(p.types), "disk": _disk(root / p.folder)} for s, p in models.places.values()],
            "models": [_describe(m) for m in found],
        }

    @app.get("/api/models/files/{path:path}", tags=["Models"], summary="Download a model", response_class=FileResponse)
    def download(path: str):
        """A model of one file as it is, any other as a zip file."""
        found, _ = models.pick([path])
        if not found or not found[0].files():
            raise HTTPException(404, "No such model")
        model = found[0]
        if len(model.weights) == 1:
            return FileResponse(model.weights[0], media_type="application/octet-stream", filename=model.weights[0].name, headers={"X-Content-Type-Options": "nosniff"})
        name = "".join(c if c.isascii() and (c.isalnum() or c in "-_.") else "-" for c in model.name)
        return StreamingResponse(zip_stream([model], root), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})

    @app.put("/api/models/files/{path:path}", tags=["Models"], status_code=201, summary="Add a model of your own",
             openapi_extra={"requestBody": {"required": True, "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
    async def add(path: str, request: Request):
        """`path` is the `folder` of one of the `places` in `GET /api/models` and a file name, such as `wan-loras/walk.safetensors`. The body is the
        file itself: `curl -T walk.safetensors …/api/models/files/wan-loras/`. Nothing is overwritten."""
        try:
            target, _ = models.target(path)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        if target.exists():
            raise HTTPException(409, f"There is a {target.name} already. Delete it first, or use another name")
        length, disk = request.headers.get("content-length", ""), _disk(target.parent)
        if length.isdigit() and disk and int(length) > disk["free"]:
            raise HTTPException(507, "There is not enough space on the disk")
        part = target.with_name(f".{target.name}.{secrets.token_hex(4)}.part")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(part, "wb") as file:
                block = bytearray()
                async for chunk in request.stream():
                    block += chunk
                    if len(block) >= BLOCK:
                        await asyncio.to_thread(file.write, block)
                        block = bytearray()
                await asyncio.to_thread(file.write, block)
            if not part.stat().st_size:
                raise HTTPException(422, "The file is empty")
            if target.exists():
                raise HTTPException(409, f"There is a {target.name} already")
            os.replace(part, target)
        except ClientDisconnect:
            raise HTTPException(400, "The upload was cut off") from None
        except OSError as e:
            raise HTTPException(507 if e.errno == errno.ENOSPC else 500, f"The model could not be stored: {e.strerror or e}") from e
        finally:
            part.unlink(missing_ok=True)
        return {"path": path, "size": target.stat().st_size}

    @app.post("/api/models/delete", tags=["Models"], summary="Delete models from the disk")
    async def delete(paths: list[str] = Body(..., embed=True, examples=[[EXAMPLE]])):
        """The services they belong to are unloaded first; those of a service that is working stay. What a service needs again, it downloads
        again, except your `own`."""
        found, missing = await asyncio.to_thread(models.pick, paths)
        busy: dict[str, str] = {}
        for service_id in dict.fromkeys(m.service for m in found):
            service = hub.services[service_id]
            try:
                if service.uses_gpu:
                    hub.sharing = None
                    await hub.unload(service)
            except ServiceError as e:
                if e.status != 503:  # one that isn't running has nothing loaded
                    busy[service_id] = f"{service.name} is working. Try again when it is done" if e.status == 409 else str(e)
        deleted, failed = await asyncio.to_thread(models.delete, [m for m in found if m.service not in busy])
        failed |= {m.path: busy[m.service] for m in found if m.service in busy} | {p: "It isn't there" for p in missing}
        return {"deleted": len(deleted), "freed": sum(m.size for m in deleted), "failed": failed}
