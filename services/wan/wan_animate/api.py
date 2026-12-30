"""The REST API. AI Studio's gateway serves /api/... as /api/wan/...

Making a video is a job: the answer comes at once (202), and ``GET /api/jobs/{id}`` says how it is going. With
``wait=true`` the answer comes when the job is over.
"""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import re
import shutil
import tempfile
from dataclasses import MISSING, asdict, fields
from pathlib import Path
from typing import get_type_hints

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.background import BackgroundTask

from . import __version__, clips, dwpose, engine, face as faces, loras, models, pose, retarget, sampler, video
from .engine import DEFAULT_NEGATIVE, DEFAULT_PROMPT, ClipOptions, Engine, Options
from .jobs import OVER, Job, JobManager
from .motions import Motions
from .variants import DEFAULT_VARIANT, get_variant, list_variants

DESCRIPTION = """Wan2.2-Animate: a picture of a character moves like the person in a video, or takes the person's place in it.

The video can be a file, a motion from the library (`/api/motions`) or an earlier result.

`/api/image-to-video` makes a video from a picture and a sentence. Cut-out pictures stay transparent, which is good for sprites.

`/api/face` gives someone in a video the face of a picture, and keeps everything else."""


def _limits(kind: type) -> dict:
    """The options of ``engine.Options`` or ``engine.ClipOptions``, with defaults and limits."""
    return {f.name: {k: v for k, v in f.metadata.items()} | {"default": f.default if f.default is not MISSING else None} for f in fields(kind) if f.name != "loras"}


def options_form(only: set[str] | None = None, without: frozenset[str] = frozenset(), of: type = Options):
    """Options as form fields, for FastAPI: the same names, defaults and limits as in ``engine.Options``."""
    hints = get_type_hints(of)

    def read(**values):
        try:
            own = json.loads(values.pop("loras", None) or "{}")
        except ValueError as e:
            raise HTTPException(400, f"loras is not valid JSON: {e}") from e
        try:
            return of(**values, loras=own).validate()
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    parameters = []
    for f in fields(of):
        if (only and f.name not in only) or f.name in without:
            continue
        kind, default, meta = hints[f.name], f.default, f.metadata
        if f.name == "loras":
            kind, default = str | None, None
        extra = {k: v for k, v in {"enum": meta.get("choices"), "minimum": meta.get("min"), "maximum": meta.get("max")}.items() if v is not None}
        form = Form(default, description=meta.get("description") or None, json_schema_extra=extra or None)
        parameters.append(inspect.Parameter(f.name, inspect.Parameter.KEYWORD_ONLY, default=form, annotation=kind))
    read.__signature__ = inspect.Signature(parameters)
    return read


# What decides how the motion looks, for the preview without the model
MOTION_FIELDS = {"mode", "resolution", "aspect", "width", "height", "start", "seconds", "fps", "retarget", "person", "smooth", "hands", "mask_shape", "mask_margin", "person_x", "person_y", "person_at"}


# What decides which part of a video /api/face makes anew
FACE_CHECK = {"resolution", "start", "seconds", "fps", "person", "person_x", "person_y", "person_at", "smooth", "face_area", "face_margin", "face_share"}
FACE_FIELDS = FACE_CHECK | {
    "hands", "expressions", "face_colour", "keep_rest", "fast", "steps", "guidance", "shift", "sampler", "seed", "relight", "relight_strength", "fast_strength",
    "segment_frames", "context_frames", "audio", "preview", "loras",
}


def _picture(upload: UploadFile, name: str = "image") -> Image.Image:
    try:
        image = Image.open(io.BytesIO(upload.file.read()))
        image.load()
        return ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise HTTPException(400, f"{name} is not a picture that can be read") from e


def create_app(engine_: Engine | None = None, outputs: str | Path = "outputs", motions_dir: str | Path = "motions") -> FastAPI:
    runner = engine_ or Engine()
    jobs, motions = JobManager(Path(outputs)), Motions(Path(motions_dir))
    app = FastAPI(title="Wan", version=__version__, description=DESCRIPTION)
    app.state.engine, app.state.jobs = runner, jobs

    @app.exception_handler(KeyError)
    async def missing(_: Request, e: KeyError):
        return JSONResponse({"detail": str(e.args[0]) if e.args else "Not found"}, 404)

    async def respond(job: Job, wait: bool) -> JSONResponse:
        if wait:
            await asyncio.to_thread(job.over.wait)
        return JSONResponse(job.to_dict() | {"queue_position": jobs.position(job)}, 200 if job.status in OVER else 202)

    def job_of(job_id: str) -> Job:
        if job_id not in jobs.jobs:
            raise HTTPException(404, "There is no such job")
        return jobs.jobs[job_id]

    def video_of(job_id: str, extra: str | None = None) -> Path:
        job = job_of(job_id)
        file = job.extras.get(extra) if extra else job.video
        if file is None or not file.is_file():
            raise HTTPException(404, "This job has no such video")
        return file

    def check(variant: str | None) -> str | None:
        try:
            return get_variant(variant or runner.default_variant).name
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    def source(upload: UploadFile | None, motion: str | None, source_job: str | None) -> tuple[Path, Path, dict]:
        """The video, the folder it is in for this job, and what to remember of it."""
        given = [bool(upload and upload.filename), bool(motion), bool(source_job)]
        if sum(given) != 1:
            raise HTTPException(400, "Send one of: video (a file), motion (an ID from /api/motions) or source_job (the ID of an earlier job)")
        folder = jobs.folder()
        try:
            # A copy, since the motion or the job can be deleted before it is its turn.
            if given[0]:
                file = folder / f"video{re.sub(r'[^.a-z0-9]', '', Path(upload.filename).suffix.lower())[:8]}"
                with open(file, "wb") as out:
                    shutil.copyfileobj(upload.file, out)
                about = {"video": Path(upload.filename).name}
            else:
                original = motions.file(motion) if motion else video_of(source_job)
                file = Path(shutil.copy(original, folder / "video.mp4"))
                about = {"motion": motion, "motion_name": motions.get(motion)["name"]} if motion else {"source_job": source_job}
            video.probe(file)
        except ValueError as e:
            shutil.rmtree(folder, ignore_errors=True)
            raise HTTPException(400, str(e)) from e
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return file, folder, about

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    def health():
        return {"ok": True, "version": __version__, "loaded": runner.loaded}

    @app.get("/api/options", tags=["service"], summary="Everything that can be set, with defaults and limits")
    def options():
        return {
            "options": _limits(Options),
            "modes": engine.MODES,
            "retarget": retarget.MODES,
            "people": pose.PEOPLE,
            "masks": pose.MASKS,
            "face_areas": faces.AREAS,
            "samplers": sampler.SAMPLERS,
            "steps": {"fast": engine.STEPS[True], "normal": engine.STEPS[False]},
            "prompt": DEFAULT_PROMPT,
            "negative_prompt": DEFAULT_NEGATIVE,
            "image_to_video": {
                "options": _limits(ClipOptions),
                "transparent": engine.TRANSPARENT,
                "steps": {"fast": engine.CLIP_STEPS[True], "normal": engine.CLIP_STEPS[False]},
                "prompt": clips.DEFAULT_PROMPT,
            },
            "export": {"formats": list(video.FORMATS), "qualities": list(video.QUALITIES)},
        }

    @app.post("/api/unload", tags=["service"], summary="Free the memory of all models")
    async def unload(wait: bool = Query(False, description="Wait for the jobs to finish instead of answering 409")):
        if not wait and any(j.status not in OVER for j in jobs.list()):
            raise HTTPException(409, "The models are in use. Try again when the jobs are done, or use wait=true.")
        result: dict = {}
        job = jobs.submit("unload", lambda hooks: result.update(runner.unload()))  # as a job, so never while another one works
        await asyncio.to_thread(job.over.wait)
        jobs.remove(job)
        if job.status != "done":
            raise HTTPException(409 if job.status == "cancelled" else 500, job.error or "The models are still loaded")
        return result

    # ------------------------------------------------------------------ models

    def _addons() -> list[dict]:
        rows = [asdict(a) | {"downloaded": loras.is_downloaded(a)} for a in loras.ADDONS.values()]
        detector = {"name": "pose", "label": "Pose detector (DWPose)", "description": "Finds the person in the video. Always needed.", "repo": dwpose.DWPOSE_REPO, "size_gb": dwpose.DWPOSE_GB, "downloaded": dwpose.is_downloaded()}
        return [detector, *rows]

    @app.get("/api/models", tags=["models"], summary="The models, and which are downloaded and loaded")
    def list_models():
        now, clip = runner.variant, runner.clips and runner.clips.variant

        def image_to_video(v) -> dict:
            return {"approx_download_gb": clips.download_gb(v), "downloaded": clips.is_downloaded(v), "loaded": v is clip}

        return {
            "default": runner.default_variant or DEFAULT_VARIANT,
            "loaded": now.name if now else None,
            "variants": [v.to_dict() | {"downloaded": models.is_downloaded(v), "loaded": v is now, "image_to_video": image_to_video(v)} for v in list_variants()],
            "addons": _addons(),
        }

    @app.post("/api/models/download", tags=["models"], status_code=202, summary="Download a model, or an add-on")
    async def download(
        name: str = Form(..., description="Of a model or an add-on, from /api/models"),
        image_to_video: bool = Form(False, description="The model for image to video in that size, instead of the one that animates characters"),
        wait: bool = Form(False),
    ):
        """Everything downloads by itself when it is first used. This does it beforehand."""
        if name == "pose":
            work = dwpose.download
        elif name in loras.ADDONS:
            def work(report):
                loras.download(loras.ADDONS[name], report)
        else:
            chosen = get_variant(check(name))

            def work(report):
                if chosen.gguf_file:
                    (clips if image_to_video else models).download(chosen, report)
        return await respond(jobs.submit("download", lambda hooks: work(hooks.status) and None, {"name": name}), wait)

    @app.post("/api/models/load", tags=["models"], status_code=202, summary="Load a model, and use it unless another one is asked for")
    async def load(variant: str = Form(...), wait: bool = Form(False)):
        name = check(variant)

        def run(hooks):
            runner.load(name, hooks)
            runner.default_variant = name

        return await respond(jobs.submit("load", run, {"variant": name}), wait)

    @app.get("/api/loras", tags=["models"], summary="Your own LoRAs")
    def list_loras():
        """The files in the LoRA folder. They have to be for Wan 2.1 or 2.2 with 14B; those for image to video fit best."""
        return {"folder": str(loras.FOLDER), "loras": loras.scan()}

    # ------------------------------------------------------------------ videos

    VIDEO = File(None, description="The video with the motion")
    MOTION = Form(None, description="Instead of video: the ID of a motion from /api/motions")
    SOURCE_JOB = Form(None, description="Instead of video: the ID of an earlier job, to use its result")

    PROMPT = Form("", description="What is seen, in a sentence. It matters little: the picture and the video say most. Empty: Wan's own standard prompt")
    NEGATIVE = Form("", description="What to avoid. Only used with guidance over 1. Empty: Wan's own")
    VARIANT = Form(None, description="The model, from /api/models. Empty: the default")

    @app.post("/api/animate", tags=["video"], status_code=202, summary="Move a character like the person in a video")
    async def animate(
        image: UploadFile = File(..., description="The character. For replace, best one that is seen completely"),
        video: UploadFile | None = VIDEO, motion: str | None = MOTION, source_job: str | None = SOURCE_JOB,
        face: UploadFile | None = File(None, description="A picture of the character's face. The faces of the video are made again from it, in a second pass that takes about as long as the first"),
        prompt: str = PROMPT, negative_prompt: str = NEGATIVE, variant: str | None = VARIANT,
        opts: Options = Depends(options_form(without=frozenset({"keep_rest"}))),
        wait: bool = Form(False, description="Answer when the video is done"),
    ):
        name = check(variant)
        picture = await asyncio.to_thread(_picture, image)
        close = await asyncio.to_thread(_picture, face, "face") if face and face.filename else None
        file, folder, about = await asyncio.to_thread(source, video, motion, source_job)
        params = asdict(opts) | {"prompt": prompt, "negative_prompt": negative_prompt, "variant": name, "image": image.filename, "face": face.filename if close else None} | about
        job = jobs.submit("animate", lambda hooks: runner.animate(file, picture, prompt, negative_prompt, opts, hooks, name, close), params, prompt.strip() or None, folder, keep=True)
        return await respond(job, wait)

    @app.post("/api/image-to-video", tags=["video"], status_code=202, summary="Make a video from a picture")
    async def image_to_video(
        image: UploadFile = File(..., description="The first frame. A transparent one (PNG, WebP) stays transparent"),
        last_image: UploadFile | None = File(None, description="The last frame, if it is to end with a certain picture"),
        prompt: str = Form("", description="What happens: who or what moves, how, and what the camera does. Empty: anything"),
        negative_prompt: str = NEGATIVE, variant: str | None = VARIANT,
        opts: ClipOptions = Depends(options_form(of=ClipOptions)),
        wait: bool = Form(False, description="Answer when the video is done"),
    ):
        """Up to 8 seconds, without sound. The result of a transparent picture is a WebM; get its frames or a sprite sheet with `format=zip` or
        `format=sheet` from `/api/jobs/{id}/videos/0`."""
        name = check(variant)
        first = await asyncio.to_thread(_picture, image)
        last = await asyncio.to_thread(_picture, last_image, "last_image") if last_image and last_image.filename else None
        if last and opts.loop:
            raise HTTPException(400, "Use either loop or last_image")
        params = asdict(opts) | {"prompt": prompt, "negative_prompt": negative_prompt, "variant": name, "image": image.filename, "last_image": last_image.filename if last else None}
        job = jobs.submit("clip", lambda hooks: runner.clip(first, last, prompt, negative_prompt, opts, hooks, name), params, prompt.strip() or None, keep=True)
        return await respond(job, wait)

    @app.post("/api/motion", tags=["video"], status_code=202, summary="Look at the motion before making the video")
    async def motion_preview(
        image: UploadFile | None = File(None, description="The character, to see how the motion fits it"),
        video: UploadFile | None = VIDEO, motion: str | None = MOTION, source_job: str | None = SOURCE_JOB,
        variant: str | None = Form(None, include_in_schema=False),
        opts: Options = Depends(options_form(MOTION_FIELDS)),
        wait: bool = Form(False, description="Answer when it is done"),
    ):
        """Draws the skeleton the model gets over the character, or over the video. For ``replace``, what is painted anew is red.

        Takes seconds, since it doesn't need the model. The poses are remembered for the video. The result is not kept."""
        name = check(variant)
        picture = await asyncio.to_thread(_picture, image) if image and image.filename else None
        file, folder, about = await asyncio.to_thread(source, video, motion, source_job)
        params = {k: v for k, v in asdict(opts).items() if k in MOTION_FIELDS} | about
        return await respond(jobs.submit("motion", lambda hooks: runner.preview(file, picture, opts, hooks, name), params, uploads=folder), wait)

    @app.post("/api/face", tags=["face"], status_code=202, summary="Give someone in a video the face of a picture")
    async def change_face(
        face: UploadFile = File(..., description="The face. Best from the front, sharp, and with even light"),
        video: UploadFile | None = File(None, description="The video"), motion: str | None = MOTION, source_job: str | None = SOURCE_JOB,
        prompt: str = PROMPT, negative_prompt: str = NEGATIVE, variant: str | None = VARIANT,
        opts: Options = Depends(options_form(FACE_FIELDS)),
        keep: bool = Form(True, description="Put the video into the outputs. Otherwise it is there until the service stops"),
        wait: bool = Form(False, description="Answer when the video is done"),
    ):
        """Only the face is made anew, enlarged, with the expression it has in the video. Everything else stays as it is, also the size
        and the frame rate. It works on any video in which a face can be found, whatever it was made with."""
        name = check(variant)
        picture = await asyncio.to_thread(_picture, face, "face")
        file, folder, about = await asyncio.to_thread(source, video, motion, source_job)
        params = {k: v for k, v in asdict(opts).items() if k in FACE_FIELDS} | {"prompt": prompt, "negative_prompt": negative_prompt, "variant": name, "face": face.filename} | about
        job = jobs.submit("face", lambda hooks: runner.face(file, picture, prompt, negative_prompt, opts, hooks, name), params, prompt.strip() or None, folder, keep=keep)
        return await respond(job, wait)

    @app.post("/api/face/check", tags=["face"], status_code=202, summary="Look at what /api/face would make anew")
    async def check_face(
        video: UploadFile | None = File(None, description="The video"), motion: str | None = MOTION, source_job: str | None = SOURCE_JOB,
        variant: str | None = Form(None, include_in_schema=False),
        opts: Options = Depends(options_form(FACE_CHECK)),
        wait: bool = Form(False, description="Answer when it is done"),
    ):
        """The part of the video with that area in red. Takes seconds, since it doesn't need the model. The result is not kept."""
        name = check(variant)
        file, folder, about = await asyncio.to_thread(source, video, motion, source_job)
        params = {k: v for k, v in asdict(opts).items() if k in FACE_CHECK} | about
        return await respond(jobs.submit("face_check", lambda hooks: runner.face_preview(file, opts, hooks, name), params, uploads=folder), wait)

    @app.post("/api/face/find", tags=["face"], status_code=202, summary="Find the faces in a picture")
    async def find_faces(
        image: UploadFile = File(..., description="For example a frame of a video"),
        variant: str | None = Form(None, include_in_schema=False),
        wait: bool = Form(False, description="Answer when it is done"),
    ):
        """`info.faces` of the job has them from left to right. `x` and `y` of one are what `person_x` and `person_y` take, and `box` is around the head
        (left, top, right, bottom). All are shares of the width and height."""
        name = check(variant)
        picture = await asyncio.to_thread(_picture, image)
        return await respond(jobs.submit("faces", lambda hooks: runner.find_faces(picture, hooks, name)), wait)

    # ------------------------------------------------------------------ jobs

    @app.get("/api/jobs", tags=["jobs"], summary="All jobs, newest first")
    def list_jobs(limit: int = Query(200, ge=1, le=1000)):
        return [j.to_dict() | {"queue_position": jobs.position(j)} for j in jobs.list()[:limit]]

    @app.get("/api/jobs/{job_id}", tags=["jobs"], summary="How a job is going")
    async def get_job(job_id: str, wait: bool = False):
        return await respond(job_of(job_id), wait)

    @app.delete("/api/jobs/{job_id}", tags=["jobs"], summary="Cancel a job")
    def cancel(job_id: str, remove: bool = Query(False, description="Take a finished one out of the list. The video stays in the outputs")):
        job = job_of(job_id)
        if remove and job.status in OVER:
            jobs.remove(job)
        else:
            jobs.cancel(job)
        return job.to_dict()

    @app.get("/api/jobs/{job_id}/preview", tags=["jobs"], summary="What a video looks like while it is being made", response_class=Response, responses={200: {"content": {"image/png": {}}}})
    def preview(job_id: str):
        png = job_of(job_id).preview
        if not png:
            raise HTTPException(404, "There is no preview now")
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/jobs/{job_id}/videos/{index}", tags=["jobs"], summary="The video, also in another format", response_class=FileResponse, responses={200: {"content": {t: {} for t in video.FORMATS.values()}}})
    async def result(
        job_id: str,
        index: int,
        format: str | None = Query(None, description="mp4, webm, gif, png (animated), sheet (a PNG with all frames in rows) or zip (a PNG for every frame). Empty: as it was made, which is mp4, or webm if it is transparent. mp4 is the only one that can't be transparent"),
        fps: float | None = Query(None, ge=1, le=60, description="Another frame rate, e.g. 12 for a small GIF"),
        width: int | None = Query(None, ge=64, le=1920, description="Another size; the height follows"),
        quality: str = Query("high", description="high, medium or small"),
        download: bool = False,
    ):
        file = video_of(job_id)
        if index != 0:
            raise HTTPException(404, "This job has no such video")
        made = file.suffix[1:]
        format = format or made
        ending = "png" if format == "sheet" else format
        name = f"wan-{job_id}.{ending}" if download else None
        if format == made and not (fps or width) and quality == "high":
            return FileResponse(file, media_type=video.FORMATS[made], filename=name)
        original = job_of(job_id).extras.get("frames")  # what a transparent video was made from
        transparent = original is not None and original.is_file()
        folder = Path(tempfile.mkdtemp(dir=jobs.scratch.name))
        target = folder / f"video.{ending if format in video.FORMATS else made}"
        try:
            await asyncio.to_thread(video.export, original if transparent else file, target, format, fps, width, quality, transparent)
        except ValueError as e:
            shutil.rmtree(folder, ignore_errors=True)
            raise HTTPException(400, str(e)) from e
        return FileResponse(target, media_type=video.FORMATS[format], filename=name, background=BackgroundTask(shutil.rmtree, folder, True))

    @app.get("/api/jobs/{job_id}/extras/{name}", tags=["jobs"], summary="The skeleton a video was made with (name: pose), the video before its face was made again (before), or a transparent one without any loss (frames, an .mkv)", response_class=FileResponse, responses={200: {"content": {"video/mp4": {}, "video/x-matroska": {}}}})
    def extra(job_id: str, name: str):
        file = video_of(job_id, name)
        return FileResponse(file, media_type="video/x-matroska" if file.suffix == ".mkv" else "video/mp4")

    # ------------------------------------------------------------------ motions

    @app.get("/api/motions", tags=["motions"], summary="The motion library")
    def list_motions():
        return motions.list()

    @app.post("/api/motions", tags=["motions"], status_code=201, summary="Put a clip into the library")
    async def add_motion(
        name: str = Form(...),
        video: UploadFile | None = File(None, description="The clip"),
        source_job: str | None = Form(None, description="Instead of video: the ID of an earlier job"),
        start: float = Form(0.0, description="Cut it: where to start, in seconds"),
        seconds: float | None = Form(None, description="Cut it: how much to keep. Empty: all of the rest"),
    ):
        if start < 0 or (seconds is not None and seconds <= 0):
            raise HTTPException(400, "start and seconds can't be negative")
        file, folder, _ = await asyncio.to_thread(source, video, None, source_job)
        try:
            return await asyncio.to_thread(motions.add, name, file, start, seconds)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    @app.patch("/api/motions/{motion_id}", tags=["motions"], summary="Rename a motion")
    def rename_motion(motion_id: str, name: str = Form(...)):
        try:
            return motions.rename(motion_id, name)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.delete("/api/motions/{motion_id}", tags=["motions"], status_code=204, summary="Delete a motion")
    def delete_motion(motion_id: str):
        motions.delete(motion_id)

    @app.get("/api/motions/{motion_id}/video", tags=["motions"], summary="The clip", response_class=FileResponse, responses={200: {"content": {"video/mp4": {}}}})
    def motion_video(motion_id: str):
        return FileResponse(motions.file(motion_id), media_type="video/mp4")

    @app.get("/api/motions/{motion_id}/thumbnail", tags=["motions"], summary="A picture of it", response_class=FileResponse, responses={200: {"content": {"image/jpeg": {}}}})
    def motion_thumbnail(motion_id: str):
        return FileResponse(motions.file(motion_id, "thumbnail.jpg"), media_type="image/jpeg")

    return app
