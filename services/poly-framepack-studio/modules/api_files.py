"""The part of the HTTP API about files on disk: the videos made so far, and videos taken apart into frames."""

from __future__ import annotations

import asyncio
import io
import os
from pathlib import Path
from urllib.parse import quote

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from PIL import Image

from modules.api_jobs import API_BASE_URL, MEDIA_TYPES, ToolResult
from modules.last_frame import extract_last_frame
from modules.outputs import PREFIX, Outputs, small, thumbnail

CACHED = {"Cache-Control": "private, max-age=86400"}


def add_file_routes(app: FastAPI, outputs: Outputs, unfinished, from_metadata, toolbox, tools, save_upload, source_video, respond) -> None:
    """``unfinished`` gives the output IDs of running jobs; the rest are create_api's own helpers."""

    # ------------------------------------------------------------------ outputs

    def describe(path: Path, kind: str) -> dict:
        output = outputs.id_of(path)
        rest = quote(output.removeprefix(PREFIX))
        meta, stat = outputs.metadata(path), path.stat()
        return {
            "id": output, "name": path.name, "kind": kind, "created": stat.st_mtime, "size": stat.st_size,
            "format": path.suffix.lstrip(".").lower(),
            "prompt": meta.get("prompt"), "seed": meta.get("seed"), "model_type": meta.get("model_type"),
            "url": f"{API_BASE_URL}/outputs/video/{rest}", "thumbnail": f"{API_BASE_URL}/outputs/thumbnail/{rest}",
            "last_frame": f"{API_BASE_URL}/outputs/last-frame/{rest}",
            "info": f"{API_BASE_URL}/outputs/info/{rest}" if meta else None,
        }

    def find(name: str) -> Path:
        path = outputs.path_of(name)
        if path is None:
            raise HTTPException(404, "No such output")
        return path

    @app.get("/outputs", summary="The videos made so far, newest first. An item's 'id' can be used wherever a job's ID is taken as a source")
    def list_outputs(limit: int = Query(60, ge=1, le=500), offset: int = Query(0, ge=0)):
        files = outputs.files(unfinished())
        items = []
        for path, kind in files[offset:offset + limit]:
            try:
                items.append(describe(path, kind))
            except OSError:  # it was deleted just now
                continue
        return {"total": len(files), "outputs": items}

    @app.get("/outputs/video/{name:path}", summary="An earlier video")
    def output_video(name: str, download: bool = False):
        path = find(name)
        return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"), filename=path.name if download else None)

    @app.get("/outputs/thumbnail/{name:path}", summary="A small picture from the middle of an earlier video (JPEG)")
    def output_thumbnail(name: str):
        try:
            return Response(thumbnail(find(name)), media_type="image/jpeg", headers=CACHED)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.get("/outputs/last-frame/{name:path}", summary="The last frame of an earlier video (PNG)")
    def output_last_frame(name: str):
        try:
            frame = extract_last_frame(str(find(name)))
        except ValueError as e:
            raise HTTPException(422, str(e))
        out = io.BytesIO()
        Image.fromarray(frame).save(out, format="PNG")
        return Response(out.getvalue(), media_type="image/png")

    @app.get("/outputs/info/{name:path}", summary="How an earlier video was made: its metadata, and the settings to make it again")
    def output_info(name: str):
        meta = outputs.metadata(find(name))
        if not meta:
            raise HTTPException(404, "Nothing is known about this video")
        return {"metadata": meta, **from_metadata(meta)}

    # ------------------------------------------------------------------ frames

    def folder_of(name: str) -> Path:
        if toolbox is None:
            raise HTTPException(503, "Post-processing is not available in this server")
        if name not in toolbox.tb_get_extracted_frame_folders():
            raise HTTPException(404, "No such set of frames")
        return Path(toolbox.extracted_frames_target_path) / name

    def frames_in(name: str) -> list[str]:
        folder_of(name)
        return [os.path.basename(p) for p in toolbox.tb_get_frames_from_folder(name)]

    def frame_file(name: str, frame: str) -> Path:
        if frame not in frames_in(name):
            raise HTTPException(404, "No such frame")
        return folder_of(name) / frame

    def describe_frames(name: str) -> dict:
        root = f"{API_BASE_URL}/frames/{quote(name)}"
        return {"name": name, "frames": [{"name": f, "url": f"{root}/{quote(f)}"} for f in frames_in(name)]}

    @app.get("/frames", summary="The videos taken apart into frames, newest first")
    def list_frames():
        if toolbox is None:
            return []
        rows = []
        for name in toolbox.tb_get_extracted_frame_folders():
            folder = Path(toolbox.extracted_frames_target_path) / name
            rows.append({"name": name, "frames": len(frames_in(name)), "created": folder.stat().st_mtime})
        return sorted(rows, key=lambda r: r["created"], reverse=True)

    @app.post("/frames", status_code=202, summary="Take a video apart into frames. The job's 'info' has the name of the set")
    async def extract_frames(
        video: UploadFile | None = File(None), source_job: str | None = Form(None, description="Or: the video of a finished job or an output"),
        every: int = Form(1, ge=1, description="Keep every Nth frame"), wait: bool = Form(False),
    ):
        if toolbox is None:
            raise HTTPException(503, "Post-processing is not available in this server")
        path = source_video(source_job) if source_job and not (video and video.filename) else await save_upload(video, "video")

        def run(progress):
            folder = toolbox.tb_extract_frames(path, every, progress=progress)
            name = os.path.basename(folder) if folder else None
            return ToolResult([], {"frames": name, "count": len(frames_in(name))}) if name else None

        job = tools.submit("frames", {"every": every, "source": os.path.basename(path)}, run)
        return await respond([job.id], wait)

    @app.get("/frames/{name}", summary="The frames of a set, in order")
    def get_frames(name: str):
        return describe_frames(name)

    @app.delete("/frames/{name}", status_code=204, summary="Delete a set of frames")
    def delete_frames(name: str):
        folder_of(name)
        if not toolbox.tb_delete_extracted_frames_folder(name):
            raise HTTPException(500, "The frames could not be deleted")

    @app.post("/frames/{name}/video", status_code=202, summary="Make a video from the frames that are left in a set")
    async def frames_to_video(name: str, fps: int = Form(30, ge=1, le=240), title: str | None = Form(None, description="The video's file name (optional)"),
                              wait: bool = Form(False)):
        folder = folder_of(name)

        def run(progress):
            out = toolbox.tb_reassemble_frames_to_video(str(folder), fps, title, progress=progress)
            return ToolResult([str(out)]) if out and os.path.isfile(out) else None

        job = tools.submit("reassemble", {"frames": name, "fps": fps, "source": name}, run)
        return await respond([job.id], wait)

    @app.post("/frames/{name}/delete", summary="Delete some frames of a set")
    def delete_some(name: str, frames: list[str] = Body(..., embed=True, examples=[["frame_000004.png"]])):
        files = [frame_file(name, frame) for frame in frames]
        for file in files:
            toolbox.tb_delete_single_frame(str(file))
        return describe_frames(name)

    @app.get("/frames/{name}/{frame}", summary="One frame")
    async def get_frame(name: str, frame: str, width: int | None = Query(None, ge=16, le=2048, description="A smaller JPEG for previews"), download: bool = False):
        file = await asyncio.to_thread(frame_file, name, frame)
        if width:
            def shrink() -> bytes:
                with Image.open(file) as image:
                    return small(image, width)
            return Response(await asyncio.to_thread(shrink), media_type="image/jpeg", headers=CACHED)
        return FileResponse(file, filename=f"{name}_{frame}" if download else None)
