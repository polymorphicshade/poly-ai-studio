"""The file manager's API: /api/files."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Literal, Mapping, Optional

from fastapi import Body, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

from .files import SORTS, Files, media_type, zip_stream
from .services import Service

Kind = Literal["image", "video", "audio", "folder", "other"]
SERVICE = Query(None, description="Only this service's")
KIND = Query(None, description="Only this kind")
SEARCH = Query("", description="Only those with these words in their path")
BEFORE = Query(None, description="Only those last changed at or before this time (Unix seconds)")


def add_file_routes(app: FastAPI, root: Path, services: Mapping[str, Service]) -> None:
    files = Files(root, services)

    def check(service: Optional[str]) -> None:
        if service is not None and service not in services:
            raise HTTPException(404, f"No such service: {service}")

    @app.get("/api/files", tags=["Files"], summary="The files the services made")
    def list_files(service: Optional[str] = SERVICE, kind: Optional[Kind] = KIND, search: str = SEARCH,
                   sort: Literal["newest", "oldest", "largest", "name"] = "newest", limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
        check(service)
        now = time.time()
        everything = files.find()
        counts = {s.id: {"id": s.id, "name": s.name, "files": 0, "size": 0} for s in services.values()}
        for entry in everything:
            counts[entry.service]["files"] += 1
            counts[entry.service]["size"] += entry.size
        found = [e for e in everything if e.matches(service, kind, search)]
        key, reverse = SORTS[sort]
        found.sort(key=key, reverse=reverse)
        return {
            "time": now, "total": len(found), "size": sum(e.size for e in found), "services": list(counts.values()),
            "files": [{"path": e.path, "name": e.path.rpartition("/")[2], "service": e.service, "kind": e.kind, "size": e.size,
                       "modified": e.modified, "count": e.count} for e in found[offset:offset + limit]],
        }

    @app.get("/api/files/content/{path:path}", tags=["Files"], summary="A file", response_class=FileResponse)
    def content(path: str, download: bool = Query(False, description="Save it instead of showing it")):
        file = files.locate(path)
        if file is None or not file.is_file():
            raise HTTPException(404, "No such file")
        known = media_type(file.name)
        return FileResponse(file, media_type=known or "application/octet-stream", filename=file.name,
                            content_disposition_type="inline" if known and not download else "attachment",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache"})

    @app.get("/api/files/thumbnail/{path:path}", tags=["Files"], summary="A small version of a picture (WebP)", response_class=Response)
    def thumbnail(path: str):
        data = files.thumbnail(path)
        if data is None:
            raise HTTPException(404, "There is no picture of this file")
        return Response(data, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/files/zip", tags=["Files"], summary="Several files as one zip file, with their settings", response_class=StreamingResponse)
    def make_zip(paths: Optional[str] = Form(None, description='Which: a JSON list of paths, e.g. ["qwen-image/3f2a/0.png"]. Without it, all that match the rest'),
                 service: Optional[str] = Form(None), kind: Optional[Kind] = Form(None), search: str = Form("")):
        if paths is not None:
            try:
                wanted = json.loads(paths)
            except ValueError:
                wanted = None
            if not isinstance(wanted, list) or not all(isinstance(p, str) for p in wanted):
                raise HTTPException(422, "'paths' must be a JSON list of paths")
            entries, _ = files.pick(wanted)
        else:
            check(service)
            entries = files.find(service, kind, search)
        if not entries:
            raise HTTPException(404, "There are no such files")
        return StreamingResponse(zip_stream(entries, files.root), media_type="application/zip",
                                 headers={"Content-Disposition": f'attachment; filename="ai-studio-{time.strftime("%Y%m%d-%H%M%S")}.zip"'})

    @app.post("/api/files/delete", tags=["Files"], summary="Delete files, with the settings stored for them")
    def delete(paths: list[str] = Body(..., embed=True, examples=[["qwen-image/3f2a/0.png"]])):
        entries, missing = files.pick(paths)
        deleted, failed = files.delete(entries)
        return {"deleted": len(deleted), "failed": failed | {p: "It isn't there" for p in missing}}

    @app.delete("/api/files", tags=["Files"], summary="Delete all files, or all that match")
    def delete_all(request: Request, service: Optional[str] = SERVICE, kind: Optional[Kind] = KIND, search: str = SEARCH, before: Optional[float] = BEFORE):
        # A misspelled filter must not delete everything.
        if unknown := set(request.query_params) - {"service", "kind", "search", "before"}:
            raise HTTPException(422, f"Unknown filter: {', '.join(sorted(unknown))}. Nothing was deleted")
        check(service)
        deleted, failed = files.delete(files.find(service, kind, search, before))
        return {"deleted": len(deleted), "failed": failed}
