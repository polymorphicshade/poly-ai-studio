"""The REST API. AI Studio's gateway serves /api/... as /api/edit/..."""

from __future__ import annotations

import asyncio
import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from . import __version__, media, render, titles
from .chat import Chat, ChatError
from .config import Settings
from .engine import MOST_FRAMES, TRIAL_SECONDS, Engine, MockEngine, Work, most_seconds
from .ffmpeg import probe
from .jobs import OVER, Hooks, Job, Jobs
from .models import Change, ChangeProject, Export, Improve, NewProject, Timeline, Title
from .store import SUFFIX, InUse, Item, NotFound, Project, Store, new_seed
from .timeline import canvas
from .weights import QUALITIES, files_of, is_downloaded

DESCRIPTION = """A simple video editor, in which any clip can be changed with words: "Make it snow", "Replace the car with a horse".

A project has files (`media`) and a `timeline` with clips, titles and sounds. Upload a video, `PUT` a timeline with it, and `POST` an `/export`.

`POST` a `/changes` to have Bernini-R change up to five seconds of a video. The new video is added to the files of the project, and the old one stays.
To see it in its place, put it on the timeline instead of that part."""
MAX_FILE = 8 * 2**30
MP4 = {200: {"content": {"video/mp4": {}}}}
PNG = {200: {"content": {"image/png": {}}}}
FOREVER = {"Cache-Control": "private, max-age=86400"}
TYPES = {"video": "video/mp4", "image": "image/png", "audio": "audio/mp4"}


def create_app(config: Settings, transport: httpx.AsyncBaseTransport | None = None, engine: Any = None) -> FastAPI:
    """``transport``: for tests, instead of the network."""
    engine = engine or (MockEngine() if config.mock else Engine(config.variant))
    store, jobs, chat = Store(config.data_dir, config.outputs_dir), Jobs(), Chat(config.gateway_url, transport)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        for job in jobs.list():
            jobs.cancel(job)
        await chat.close()

    app = FastAPI(title="Edit", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status)

    for error, status in ((NotFound, 404), (ChatError, 502), (InUse, 409)):
        answers(error, status)

    def shown(project: Project) -> dict[str, Any]:
        """A project as the API gives it."""
        timeline = Timeline(**project["timeline"])
        size = canvas(timeline, {m["id"]: m for m in project["media"]})
        return project | {
            "canvas": {"width": size.width, "height": size.height, "fps": round(float(size.fps), 3)},
            "exports": [e for e in project["exports"] if store.output(e).is_file()],  # the file manager can delete them
            "jobs": [job.to_dict() for job in jobs.list(project["id"])],
        }

    async def started(job: Job, wait: bool) -> JSONResponse:
        if wait:
            await asyncio.to_thread(job.over.wait)
        return JSONResponse(job.to_dict(), 200 if job.status in OVER else 202)

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": engine.loaded}

    @app.post("/api/unload", tags=["service"], summary="Take the model off the GPU")
    async def unload(wait: bool = Query(False, description="Let the changes finish first, instead of a 409")):
        """Finished videos are made on the processor, so they go on."""
        if jobs.changing() and not wait:
            raise HTTPException(409, "Edit is changing a video")
        was: list[str] = []
        job = jobs.submit("gpu", "unload", lambda _: was.extend(engine.unload()))  # in line, so never while another one works
        await asyncio.to_thread(job.over.wait)
        jobs.remove(job)
        return {"unloaded": was, "vram": None}

    @app.get("/api/options", tags=["service"], summary="The qualities to choose from, and whether Qwen Chat is running")
    async def options():
        """`qwen_chat` is only needed to word a change better. `download_gb` is what is still missing on the disk."""
        def about() -> list[dict[str, Any]]:
            there: dict[Any, bool] = {}
            rows = []
            for quality in QUALITIES.values():
                files = [] if config.mock else files_of(quality, config.variant)
                for file in files:
                    there.setdefault(file, is_downloaded(file))
                rows.append({"id": quality.name, "label": quality.label, "description": quality.description, "steps": quality.steps, "guided": not quality.fast,
                             "download_gb": round(sum(f.gb for f in files if not there[f]), 1)})
            return rows

        return {"qualities": await asyncio.to_thread(about), "most_frames": MOST_FRAMES, "trial_seconds": TRIAL_SECONDS, "qwen_chat": await chat.running()}

    @app.get("/api/title", tags=["service"], response_class=Response, responses=PNG, summary="A title as a picture")
    async def title(text: str = Query(..., min_length=1, max_length=500), position: str = "bottom", size: float = 8, colour: str = "#ffffff", style: str = "shadow",
                    width: int = Query(1280, ge=16, le=3840), height: int = Query(720, ge=16, le=3840)):
        """As it will be in the finished video. It is as large as the video, and transparent around the letters."""
        try:
            wanted = Title(id="title", text=text, position=position, size=size, colour=colour, style=style)
        except ValueError as e:
            raise HTTPException(422, "There is no such title") from e
        return Response(await asyncio.to_thread(titles.png, wanted, width, height), media_type="image/png", headers=FOREVER)

    # ------------------------------------------------------------------ projects

    @app.get("/api/projects", tags=["projects"], summary="All projects, the one last changed first")
    async def projects():
        return [{k: p[k] for k in ("id", "name", "created", "updated")}
                | {"clips": len(p["timeline"]["clips"]), "exports": len(p["exports"]), "working": any(j.status not in OVER for j in jobs.list(p["id"]))} for p in store.list()]

    @app.post("/api/projects", tags=["projects"], status_code=201, summary="Create a project")
    async def create(new: NewProject):
        return shown(store.create(new.name))

    @app.get("/api/projects/{project_id}", tags=["projects"], summary="A project")
    async def get(project_id: str):
        """`media` are its files. Those that were made here have a `change`, which says from what: `source`, `start` and `seconds`. `canvas` is the size of
        the finished video, and `jobs` is the work that waits, goes on or failed."""
        return shown(store.get(project_id))

    @app.patch("/api/projects/{project_id}", tags=["projects"], summary="Rename a project")
    async def change_project(project_id: str, new: ChangeProject):
        project = store.get(project_id)
        store.rename(project, new.name)
        return shown(project)

    @app.delete("/api/projects/{project_id}", tags=["projects"], status_code=204, summary="Delete a project")
    async def delete(project_id: str):
        """With all its files. Its finished videos stay in the outputs folder."""
        store.get(project_id)
        for job in jobs.list(project_id):
            jobs.cancel(job)
        await asyncio.to_thread(store.delete, project_id)

    # ------------------------------------------------------------------ media

    @app.post("/api/projects/{project_id}/media", tags=["media"], status_code=201, summary="Add a video, a picture or a sound")
    async def add_media(project_id: str, file: UploadFile = File(..., description="MP4, WebM, MOV, MKV, AVI, GIF; PNG, JPEG, WebP; MP3, M4A, WAV, OGG, FLAC, ...")):
        """The answer is the new file, with its `id`. Videos are kept in full size and with their sound."""
        project = store.get(project_id)
        temp = store.temp()

        def take() -> Item:
            upload = temp / "upload"
            with upload.open("wb") as f:
                shutil.copyfileobj(file.file, f, 2**20)
                if f.tell() > MAX_FILE:
                    raise ValueError("The file is too large (8 GB at most)")
            kind = media.kind_of(upload)
            info = {"video": media.take_video, "image": media.take_picture, "audio": media.take_sound}[kind](upload, temp / f"taken{SUFFIX[kind]}")
            return store.add(project, kind, Path(file.filename or kind).name[:200], info, lambda target: os.replace(temp / f"taken{SUFFIX[kind]}", target))

        try:
            return await asyncio.to_thread(take)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        finally:
            await asyncio.to_thread(shutil.rmtree, temp, ignore_errors=True)

    @app.get("/api/projects/{project_id}/media/{media_id}", tags=["media"], response_class=FileResponse, responses=MP4, summary="A file")
    async def get_media(project_id: str, media_id: str, download: bool = Query(False, description="Save it instead of showing it")):
        project = store.get(project_id)
        item = store.item(project, media_id)
        file = store.file(project, item)
        return FileResponse(file, media_type=TYPES[item["kind"]], filename=f"{Path(item['name']).stem or item['kind']}{file.suffix}", headers=FOREVER,
                            content_disposition_type="attachment" if download else "inline")

    @app.get("/api/projects/{project_id}/media/{media_id}/look", tags=["media"], response_class=FileResponse, responses=PNG, summary="What the timeline shows of a file")
    async def get_look(project_id: str, media_id: str):
        """Of a video, as many `pictures` from all over it next to each other. Of a sound, how loud it is."""
        project = store.get(project_id)
        file = store.look(project, store.item(project, media_id))
        if not file.is_file():
            raise NotFound("There is no picture of this file")
        return FileResponse(file, headers=FOREVER)

    @app.delete("/api/projects/{project_id}/media/{media_id}", tags=["media"], summary="Delete a file")
    async def delete_media(project_id: str, media_id: str):
        """Not while it is on the timeline."""
        project = store.get(project_id)
        store.remove(project, media_id)
        return shown(project)

    # ------------------------------------------------------------------ timeline

    @app.put("/api/projects/{project_id}/timeline", tags=["timeline"], summary="Set the timeline")
    async def set_timeline(project_id: str, timeline: Timeline):
        """All of it at once. Choose the ids of clips, titles and sounds yourself."""
        project = store.get(project_id)
        store.set_timeline(project, timeline)
        return shown(project)

    # ------------------------------------------------------------------ changes

    def part_of(project: Project, media_id: str, start: float, seconds: float, most: float) -> tuple[Item, float]:
        """The video, and how long the part really is."""
        item = store.item(project, media_id, "video")
        left = item["duration"] - start
        if left < 0.05:
            raise HTTPException(422, f"The video is only {item['duration']:.2f} seconds long")
        if min(seconds, left) > most + 0.02:
            raise HTTPException(422, f"At most {most:.2f} seconds can be changed at once. Choose a shorter part")
        return item, min(seconds, left, most)

    @app.post("/api/projects/{project_id}/improve", tags=["changes"], summary="Have Qwen Chat word a change better")
    async def improve(project_id: str, how: Improve):
        """It sees three frames of the part, and the pictures to go by. The model does better with details, and when it is told what stays as it is."""
        project = store.get(project_id)
        item, seconds = part_of(project, how.media, how.start, how.seconds, 6)
        references = [store.file(project, store.item(project, r, "image")) for r in how.references]

        def look() -> tuple[list[bytes], list[bytes]]:
            size = media.even(768 * min(1, item["width"] / item["height"])), media.even(768 * min(1, item["height"] / item["width"]))
            frames = [media.jpeg(media.frames(store.file(project, item), how.start + seconds * at, 25, 1, size, item["matrix"])[0]) for at in (0.1, 0.5, 0.9)]
            return frames, [media.picture_jpeg(file) for file in references]

        try:
            frames, pictures = await asyncio.to_thread(look)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"prompt": await chat.improve(how.prompt, frames, pictures)}

    @app.post("/api/projects/{project_id}/changes", tags=["changes"], status_code=202, summary="Change a part of a video with words")
    async def change(project_id: str, how: Change):
        """The answer is a job. Ask for it until its `status` is `done`; then `result` is the id of the new video among the files of the project. It begins at
        `start` in the old one, is as long as the part, and has its sound. The old video stays as it is.

        The models download when they are first used, which can take a long time: `download_gb` in `/api/options`."""
        project = store.get(project_id)
        item, seconds = part_of(project, how.media, how.start, how.seconds, most_seconds(how.fps))
        if how.trial:
            seconds = min(seconds, TRIAL_SECONDS)
        references = tuple(store.file(project, store.item(project, r, "image")) for r in how.references)
        quality = QUALITIES[how.quality]
        work = Work(store.file(project, item), how.start, seconds, item["width"], item["height"], item["matrix"], how.prompt, references, quality, how.steps or quality.steps,
                    how.size, how.fps, new_seed() if how.seed is None else how.seed, how.strength, how.reference_strength, how.refine, item["audio"])
        about = how.model_dump(exclude={"wait", "media"}) | {"source": item["id"], "seconds": seconds, "seed": work.seed, "steps": work.steps}

        def run(hooks: Hooks) -> str:
            temp = store.temp()
            try:
                engine.change(work, temp / "changed.mp4", hooks)
                hooks.check()
                name = f"{Path(item['name']).stem[:100]}: {how.prompt[:60]}"
                return store.add(project, "video", name, probe(temp / "changed.mp4"), lambda target: os.replace(temp / "changed.mp4", target), about)["id"]
            finally:
                shutil.rmtree(temp, ignore_errors=True)

        return await started(jobs.submit("gpu", "change", run, project_id, about), how.wait)

    # ------------------------------------------------------------------ finished videos

    @app.post("/api/projects/{project_id}/export", tags=["finished videos"], status_code=202, summary="Make the finished video")
    async def export(project_id: str, how: Export):
        """An MP4 with everything that is on the timeline now. The answer is a job, whose `result` is the id in `exports` when it is done. It takes no GPU."""
        project = store.get(project_id)
        timeline = Timeline(**project["timeline"])
        if not timeline.clips:
            raise HTTPException(409, "There is no clip on the timeline")
        items = {m["id"]: m for m in project["media"]}
        size = canvas(timeline, items, how.height)

        def run(hooks: Hooks) -> str:
            temp = store.temp()
            hooks.status("Making the video")
            try:
                seconds = render.export(timeline, items, lambda media_id: store.file(project, items[media_id]), size, how.quality, temp, temp / "finished.mp4", hooks.progress, hooks.stopped)
                hooks.check()
                made = store.new_export(project, {"width": size.width, "height": size.height, "fps": round(float(size.fps), 3), "seconds": seconds, "size": (temp / "finished.mp4").stat().st_size})
                shutil.move(temp / "finished.mp4", store.output(made))
                store.add_export(project, made)
                return made["id"]
            finally:
                shutil.rmtree(temp, ignore_errors=True)

        return await started(jobs.submit("cpu", "export", run, project_id, how.model_dump(exclude={"wait"})), how.wait)

    @app.get("/api/projects/{project_id}/exports/{export_id}", tags=["finished videos"], response_class=FileResponse, responses=MP4, summary="A finished video")
    async def get_export(project_id: str, export_id: str, download: bool = Query(False, description="Save it instead of showing it")):
        file = store.output(store.export(store.get(project_id), export_id))
        return FileResponse(file, media_type="video/mp4", filename=file.name, content_disposition_type="attachment" if download else "inline", headers=FOREVER)

    @app.delete("/api/projects/{project_id}/exports/{export_id}", tags=["finished videos"], summary="Delete a finished video")
    async def delete_export(project_id: str, export_id: str):
        project = store.get(project_id)
        store.delete_export(project, export_id)
        return shown(project)

    # ------------------------------------------------------------------ jobs

    def job_of(job_id: str) -> Job:
        if job_id not in jobs.jobs:
            raise NotFound("There is no such job")
        return jobs.jobs[job_id]

    @app.get("/api/jobs", tags=["jobs"], summary="The changes and finished videos in the making, and the last ones that were made")
    async def list_jobs():
        return [job.to_dict() for job in jobs.list()]

    @app.get("/api/jobs/{job_id}", tags=["jobs"], summary="How a job is going")
    async def get_job(job_id: str, wait: bool = Query(False, description="Answer when it is finished")):
        job = job_of(job_id)
        if wait:
            await asyncio.to_thread(job.over.wait)
        return job.to_dict()

    @app.delete("/api/jobs/{job_id}", tags=["jobs"], summary="Cancel a job, or take a finished one out of the list")
    async def delete_job(job_id: str):
        """What it has made stays."""
        job = job_of(job_id)
        if job.status in OVER:
            jobs.remove(job)
        else:
            jobs.cancel(job)
        return job.to_dict()

    @app.get("/api/jobs/{job_id}/preview", tags=["jobs"], response_class=Response, responses=PNG, summary="What a changed video looks like so far")
    async def preview(job_id: str):
        """An animated PNG."""
        job = job_of(job_id)
        if not job.preview:
            raise NotFound("There is no preview yet")
        return Response(job.preview, media_type="image/png", headers={"Cache-Control": "no-store"})

    return app
