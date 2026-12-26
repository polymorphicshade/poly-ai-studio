"""The REST API. AI Studio's gateway serves /api/... as /api/animation/..."""

from __future__ import annotations

import asyncio
import io
import shutil
import tempfile
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import ValidationError

from . import __version__, plan, video
from .config import Settings as Config
from .models import MAX_FRAMES, ChangeFrame, ChangeProject, NewProject, Person, PickFrames, Redo, Settings, Start
from .runs import Busy, Missing, Runs, avatar_person, frame_seed, poses_of, settings_of, size_of, stale
from .store import NotFound, Store, new_seed
from .studio import Studio, StudioError

DESCRIPTION = """Animates a picture of a character with the motion of a video.

Key frames are taken from the video. Qwen Image finds their poses and draws the character in each of them, and Framepack
makes the video that goes through these pictures. Both need to run too. Their turns on the GPU are taken care of.

In short: create a project, `PUT` its avatar and its motion, `POST` how many key frames to take, and start a run."""
AVATAR_SIZE = 2048
MAX_IMAGE, MAX_VIDEO = 50 * 2**20, 2 * 2**30
PNG = {200: {"content": {"image/png": {}}}}
MP4 = {200: {"content": {"video/mp4": {}}}}


def _picture(data: bytes, transparent: str | None = None) -> tuple[bytes, tuple[int, int]]:
    """As PNG. ``transparent``: the colour for what is transparent."""
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        image.thumbnail((AVATAR_SIZE, AVATAR_SIZE))
        if "A" in image.getbands() or "transparency" in image.info:
            image = image.convert("RGBA")
            image = Image.alpha_composite(Image.new("RGBA", image.size, transparent or "#d9d9d9"), image)
        out = io.BytesIO()
        image.convert("RGB").save(out, "PNG")
        return out.getvalue(), image.size
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise HTTPException(400, "That file is not a picture that can be read") from e


async def _read(upload: UploadFile) -> bytes:
    data = await upload.read(MAX_IMAGE + 1)
    if not data:
        raise HTTPException(400, "The file is empty")
    if len(data) > MAX_IMAGE:
        raise HTTPException(413, "The file is too large (50 MB at most)")
    return data


def _times(pick: PickFrames, motion: dict[str, Any], loop: bool) -> list[float]:
    """When the frames are that somebody asked for."""
    if sum(x is not None for x in (pick.times, pick.count, pick.every)) != 1:
        raise ValueError("Give one of times, count and every")
    last = video.last_time(motion)
    end = min(last, pick.end if pick.end is not None else last)
    if pick.times is not None:
        times = pick.times
    elif pick.start >= end:
        raise ValueError(f"start must be before end, and the video ends at {last:.2f} s")
    elif pick.count is not None:  # the end of a loop is its start, which is there already
        gaps = pick.count if loop else pick.count - 1
        times = [pick.start + i * (end - pick.start) / gaps for i in range(pick.count)]
    else:
        number = int((end - pick.start) / pick.every + 1e-6) + 1
        if number > MAX_FRAMES:
            raise ValueError(f"That would be {number} key frames, and {MAX_FRAMES} is the most. Take fewer per second, or a shorter part")
        times = [pick.start + i * pick.every for i in range(number)]
    return sorted({round(min(last, max(0.0, t)), 3) for t in times})


def create_app(config: Config, transport: httpx.AsyncBaseTransport | None = None, poll: float = 1.0) -> FastAPI:
    """``transport``: for tests, instead of the network."""
    store = Store(config.data_dir, config.outputs_dir)
    studio = Studio(config.gateway_url, transport, poll)
    runs = Runs(store, studio)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await runs.close()
        await studio.close()

    app = FastAPI(title="Animation", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status)

    for error, status in ((NotFound, 404), (StudioError, 502), (Missing, 409), (Busy, 409)):
        answers(error, status)

    def shown(project: dict[str, Any]) -> dict[str, Any]:
        """A project as the API gives it, with all that follows from its settings."""
        poses, fitted = poses_of(project)
        size, avatar, motion = size_of(project), project["avatar"], project["motion"]
        settings = settings_of(project)
        looked = avatar and (avatar["pose"] is not None or avatar.get("edited"))
        parts = None
        if motion and len(project["frames"]) > 1:
            lengths, speed = plan.timing([f["time"] for f in project["frames"]], settings, motion["duration"])
            parts = {"seconds": lengths, "speed": speed, "length": round(sum(lengths) / speed, 2)}
        frames = []
        for frame in project["frames"]:
            person, picture = poses.get(frame["id"]), frame["picture"]
            frames.append({
                "id": frame["id"], "time": frame["time"], "prompt": frame["prompt"], "seed": frame_seed(project, frame),
                # looked: whether the pose was searched for. pose: null if it wasn't, or if nobody was found
                "looked": frame["pose"] is not None, "pose": person, "edited": bool(frame["edited"]),
                "picture": picture and {"version": picture["version"], "own": picture["own"], "stale": bool(avatar) and stale(project, frame, person), "seed": picture.get("seed")},
            })
        return {
            **{k: project[k] for k in ("id", "name", "created", "updated", "settings")},
            "avatar": avatar and {k: avatar[k] for k in ("version", "width", "height")} | {"looked": bool(looked), "pose": avatar_person(project), "edited": bool(avatar.get("edited"))},
            "face": project["face"],
            "motion": motion,
            "frames": frames,
            "size": size and {"width": size[0], "height": size[1]},
            "fitted": fitted,
            "timing": parts,
            "videos": [v for v in project["videos"] if (store.outputs / v["file"]).is_file()],  # the file manager can delete them
            "run": runs.status(project["id"]),
        }

    # Endpoints that change a project are async, so that one change is done before the next begins.

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": []}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to the other services."""
        return {"unloaded": [], "vram": None}

    @app.get("/api/needs", tags=["service"], summary="Whether the services this one uses are running")
    async def needs() -> dict[str, bool]:
        return await studio.status()

    # ------------------------------------------------------------------ projects

    @app.get("/api/projects", tags=["projects"], summary="All projects, the one last changed first")
    async def projects():
        return [{k: p[k] for k in ("id", "name", "created", "updated")}
                | {"avatar": p["avatar"] and p["avatar"]["version"], "frames": len(p["frames"]), "videos": len(p["videos"]), "state": runs.status(p["id"])["state"]}
                for p in store.list()]

    @app.post("/api/projects", tags=["projects"], status_code=201, summary="Create a project")
    async def create(new: NewProject):
        return shown(store.create(new.name, new.settings))

    @app.get("/api/projects/{project_id}", tags=["projects"], summary="A project")
    async def get(project_id: str):
        """``run`` says what is being done. ``timing`` has the length of each part as Framepack makes it, how much faster the video runs
        afterwards, and how long it is then. Points of a pose are 0 to 1 of the key picture, whose ``size`` is in pixels."""
        return shown(store.get(project_id))

    @app.patch("/api/projects/{project_id}", tags=["projects"], summary="Change the name or some of the settings")
    async def change(project_id: str, new: ChangeProject):
        """Key pictures that were made with other settings are marked as ``stale``, and the next run makes them again."""
        project = store.get(project_id)
        if new.settings is not None:
            if unknown := new.settings.keys() - Settings.model_fields.keys():
                raise HTTPException(422, f"There is no setting called {', '.join(sorted(unknown))}")
            try:
                project["settings"] = Settings(**project["settings"] | new.settings).model_dump()
            except ValidationError as e:
                raise HTTPException(422, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())) from e
        project["name"] = new.name or project["name"]
        store.save(project)
        return shown(project)

    @app.delete("/api/projects/{project_id}", tags=["projects"], status_code=204, summary="Delete a project")
    async def delete(project_id: str):
        """Its finished videos stay in the outputs folder."""
        store.get(project_id)
        await runs.leave(project_id)
        store.delete(project_id)

    # ------------------------------------------------------------------ character

    @app.put("/api/projects/{project_id}/avatar", tags=["character"], summary="Set the picture of the character")
    async def set_avatar(project_id: str, image: UploadFile = File(...)):
        """The whole body should be in it if the motion needs it. What is transparent becomes grey."""
        data, (width, height) = await asyncio.to_thread(_picture, await _read(image))
        project = store.get(project_id)
        runs.must_be_idle(project_id)
        store.path(project, "avatar.png").write_bytes(data)
        project["avatar"] = {"version": uuid.uuid4().hex[:8], "width": width, "height": height, "pose": None, "edited": None}
        store.save(project)
        return shown(project)

    def with_avatar(project_id: str) -> dict[str, Any]:
        project = store.get(project_id)
        if not project["avatar"]:
            raise NotFound("This project has no picture of a character")
        return project

    @app.get("/api/projects/{project_id}/avatar", tags=["character"], response_class=FileResponse, responses=PNG, summary="The picture of the character")
    async def avatar(project_id: str):
        return FileResponse(store.path(with_avatar(project_id), "avatar.png"), media_type="image/png", headers={"Cache-Control": "private, no-cache"})

    @app.put("/api/projects/{project_id}/avatar/pose", tags=["character"], summary="Say where the character's joints are")
    async def set_avatar_pose(project_id: str, person: Person):
        """For drawings and creatures in which no body is found. The motion is fitted to it. Points are 0 to 1 of the picture."""
        project = with_avatar(project_id)
        project["avatar"]["edited"] = person.model_dump(exclude_none=True)
        store.save(project)
        return shown(project)

    @app.delete("/api/projects/{project_id}/avatar/pose", tags=["character"], summary="Use the pose that was found in the picture")
    async def reset_avatar_pose(project_id: str):
        project = with_avatar(project_id)
        project["avatar"]["edited"] = None
        store.save(project)
        return shown(project)

    @app.put("/api/projects/{project_id}/face", tags=["character"], summary="Set a picture of the character's face")
    async def set_face(project_id: str, image: UploadFile = File(...)):
        """Every key picture gets this face; see the settings that begin with ``face_``. Best is a sharp picture of only the face."""
        data, (width, height) = await asyncio.to_thread(_picture, await _read(image))
        project = store.get(project_id)
        runs.must_be_idle(project_id)
        store.path(project, "face.png").write_bytes(data)
        project["face"] = {"version": uuid.uuid4().hex[:8], "width": width, "height": height}
        store.save(project)
        return shown(project)

    def with_face(project_id: str) -> dict[str, Any]:
        project = store.get(project_id)
        if not project["face"]:
            raise NotFound("This project has no picture of a face")
        return project

    @app.get("/api/projects/{project_id}/face", tags=["character"], response_class=FileResponse, responses=PNG, summary="The picture of the face")
    async def face(project_id: str):
        return FileResponse(store.path(with_face(project_id), "face.png"), media_type="image/png", headers={"Cache-Control": "private, no-cache"})

    @app.delete("/api/projects/{project_id}/face", tags=["character"], summary="Take the face from the picture of the character again")
    async def delete_face(project_id: str):
        project = with_face(project_id)
        runs.must_be_idle(project_id)
        project["face"] = None
        store.path(project, "face.png").unlink(missing_ok=True)
        store.save(project)
        return shown(project)

    # ------------------------------------------------------------------ motion

    @app.put("/api/projects/{project_id}/motion", tags=["motion"], summary="Set the video with the motion")
    async def set_motion(
        project_id: str, file: UploadFile = File(..., description="MP4, WebM, MOV, MKV, AVI or GIF"),
        start: float = Form(0.0, ge=0, description="Where to start in it, in seconds"),
        seconds: float | None = Form(None, gt=0, description="How much of it to keep. Empty: up to its end"),
    ):
        """The key frames there were are removed."""
        store.get(project_id)
        runs.must_be_idle(project_id)
        temp = Path(tempfile.mkdtemp(prefix="new-", dir=store.path(store.get(project_id))))
        try:
            def take() -> dict[str, Any]:
                with (temp / "upload").open("wb") as f:
                    shutil.copyfileobj(file.file, f, 2**20)
                    if f.tell() > MAX_VIDEO:
                        raise ValueError("The video is too large (2 GB at most)")
                info = video.take(temp / "upload", temp / "motion.mp4", start, seconds)
                return info | {"thumbnails": video.thumbnails(temp / "motion.mp4", temp / "thumbnails", info)}

            try:
                info = await asyncio.to_thread(take)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            project = store.get(project_id)  # it may have been deleted or started in the meantime
            runs.must_be_idle(project_id)
            store.forget_frames(project, project["frames"])
            shutil.rmtree(store.path(project, "thumbnails"), ignore_errors=True)
            (temp / "thumbnails").rename(store.path(project, "thumbnails"))
            (temp / "motion.mp4").replace(store.path(project, "motion.mp4"))
            project["motion"] = {"version": uuid.uuid4().hex[:8], "name": Path(file.filename or "video").name, **info}
            project["frames"] = []
            store.save(project)
            return shown(project)
        finally:
            shutil.rmtree(temp, ignore_errors=True)

    def with_motion(project_id: str) -> dict[str, Any]:
        project = store.get(project_id)
        if not project["motion"]:
            raise NotFound("This project has no video with a motion")
        return project

    @app.get("/api/projects/{project_id}/motion", tags=["motion"], response_class=FileResponse, responses=MP4, summary="The video with the motion")
    async def motion(project_id: str):
        return FileResponse(store.path(with_motion(project_id), "motion.mp4"), media_type="video/mp4", headers={"Cache-Control": "private, no-cache"})

    @app.get("/api/projects/{project_id}/motion/thumbnails/{index}", tags=["motion"], response_class=FileResponse, responses={200: {"content": {"image/jpeg": {}}}},
             summary="A small picture of the video")
    async def thumbnail(project_id: str, index: int):
        """``motion.thumbnails`` of the project has the time of each."""
        project = with_motion(project_id)
        if not 0 <= index < len(project["motion"]["thumbnails"]):
            raise NotFound("No such thumbnail")
        return FileResponse(store.path(project, "thumbnails", f"{index + 1}.jpg"), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    # ------------------------------------------------------------------ key frames

    @app.post("/api/projects/{project_id}/frames", tags=["key frames"], summary="Take key frames out of the video")
    async def pick_frames(project_id: str, pick: PickFrames):
        """2 to 10 of them, or 9 for a loop. The best are the ends of movements: where a foot lands, or a hand is highest."""
        project = store.get(project_id)
        runs.must_be_idle(project_id)
        if not project["motion"]:
            raise Missing("Add a video with the motion first")
        clip, loop = project["motion"], project["settings"]["loop"]
        try:
            times = _times(pick, clip, loop)
            near = 0.5 / clip["fps"]
            frames = list(project["frames"]) if pick.add else [f for f in project["frames"] if any(abs(f["time"] - t) < near for t in times)]
            new = [t for t in times if not any(abs(f["time"] - t) < near for f in frames)]
            most = MAX_FRAMES - loop
            if len(frames) + len(new) > most:
                raise ValueError(f"{most} key frames are the most" + (" for a loop" if loop else ""))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        added = [{"id": uuid.uuid4().hex[:8], "time": t, "pose": None, "edited": None, "prompt": "", "seed": None, "picture": None} for t in new]
        store.path(project, "frames").mkdir(exist_ok=True)

        def extract(frame):
            return asyncio.to_thread(video.frame, store.path(project, "motion.mp4"), frame["time"], store.frame_file(project, frame))

        try:
            await asyncio.gather(*map(extract, added))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        store.get(project_id)
        runs.must_be_idle(project_id)
        if clip is not project["motion"]:
            raise Busy("The video was changed in the meantime")
        kept = {f["id"] for f in frames}
        store.forget_frames(project, [f for f in project["frames"] if f["id"] not in kept])
        project["frames"] = sorted(frames + added, key=lambda f: f["time"])
        store.save(project)
        return shown(project)

    def with_frame(project_id: str, frame_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        project = store.get(project_id)
        return project, store.frame(project, frame_id)

    @app.patch("/api/projects/{project_id}/frames/{frame_id}", tags=["key frames"], summary="Say what happens after a key frame")
    async def change_frame(project_id: str, frame_id: str, new: ChangeFrame):
        project, frame = with_frame(project_id, frame_id)
        frame["prompt"] = new.prompt
        store.save(project)
        return shown(project)

    @app.delete("/api/projects/{project_id}/frames/{frame_id}", tags=["key frames"], summary="Remove a key frame")
    async def delete_frame(project_id: str, frame_id: str):
        project, frame = with_frame(project_id, frame_id)
        runs.must_be_idle(project_id)
        project["frames"].remove(frame)
        store.forget_frames(project, [frame])
        store.save(project)
        return shown(project)

    @app.get("/api/projects/{project_id}/frames/{frame_id}/image", tags=["key frames"], response_class=FileResponse, responses=PNG, summary="The frame of the video")
    async def frame_image(project_id: str, frame_id: str):
        project, frame = with_frame(project_id, frame_id)
        return FileResponse(store.frame_file(project, frame), media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.put("/api/projects/{project_id}/frames/{frame_id}/pose", tags=["key frames"], summary="Change the skeleton of a key frame")
    async def set_pose(project_id: str, frame_id: str, person: Person):
        """Points are 0 to 1 of the key picture. The skeleton is used as it is: it isn't fitted to the character again."""
        project, frame = with_frame(project_id, frame_id)
        size = size_of(project)
        if not size:
            raise Missing("Add a picture of the character first")
        frame["edited"] = {"person": person.model_dump(exclude_none=True), "width": size[0], "height": size[1]}
        store.save(project)
        return shown(project)

    @app.delete("/api/projects/{project_id}/frames/{frame_id}/pose", tags=["key frames"], summary="Use the skeleton that was found in the video")
    async def reset_pose(project_id: str, frame_id: str):
        project, frame = with_frame(project_id, frame_id)
        frame["edited"] = None
        store.save(project)
        return shown(project)

    # ------------------------------------------------------------------ key pictures

    @app.get("/api/projects/{project_id}/frames/{frame_id}/picture", tags=["key pictures"], response_class=FileResponse, responses=PNG,
             summary="The character in the pose of a key frame")
    async def picture(project_id: str, frame_id: str):
        project, frame = with_frame(project_id, frame_id)
        if not frame["picture"]:
            raise NotFound("This key frame has no picture yet")
        return FileResponse(store.picture_file(project, frame), media_type="image/png", headers={"Cache-Control": "private, no-cache"})

    @app.put("/api/projects/{project_id}/frames/{frame_id}/picture", tags=["key pictures"], summary="Use a picture of your own")
    async def set_picture(project_id: str, frame_id: str, image: UploadFile = File(...)):
        """For example one you corrected. It is cut to the shape of the others, and stays until you make that picture again."""
        data, _ = await asyncio.to_thread(_picture, await _read(image))
        project, frame = with_frame(project_id, frame_id)
        runs.must_be_idle(project_id)
        store.set_picture(project, frame, data, own=True)
        return shown(project)

    @app.post("/api/projects/{project_id}/frames/{frame_id}/picture", tags=["key pictures"], status_code=202, summary="Make one key picture again")
    async def redo(project_id: str, frame_id: str, how: Redo):
        project, frame = with_frame(project_id, frame_id)
        runs.start(project, "pictures", only=frame_id)
        frame["seed"] = how.seed if how.seed is not None else new_seed()
        store.save(project)
        if how.wait:
            await runs.settled(project_id)
        return shown(store.get(project_id))

    @app.get("/api/projects/{project_id}/export", tags=["key pictures"], response_class=Response, responses={200: {"content": {"application/zip": {}}}},
             summary="All key frames or key pictures in a ZIP file")
    async def export(project_id: str, what: Literal["frames", "pictures"] = "pictures"):
        project = store.get(project_id)
        file = store.frame_file if what == "frames" else store.picture_file
        files = [(f"{i:02d}-{f['time']:.2f}s.png", file(project, f)) for i, f in enumerate(project["frames"], 1) if what == "frames" or f["picture"]]
        if not files:
            raise NotFound(f"There are no key {what} yet")

        def pack() -> bytes:
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                for name, path in files:
                    z.write(path, name)
            return out.getvalue()

        return Response(await asyncio.to_thread(pack), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="key-{what}.zip"'})

    # ------------------------------------------------------------------ run

    @app.post("/api/projects/{project_id}/run", tags=["run"], status_code=202, summary="Do the work")
    async def run(project_id: str, how: Start):
        """Finds the poses, makes the key pictures and then the video, up to ``until``. What is there already and still fits is used again.
        Ask for the project until ``run.state`` is ``idle``. ``run.error`` says what went wrong."""
        runs.start(store.get(project_id), how.until, how.again)
        if how.wait:
            await runs.settled(project_id)
        return shown(store.get(project_id))

    @app.post("/api/projects/{project_id}/stop", tags=["run"], summary="Stop the work")
    async def stop(project_id: str):
        """What is finished stays."""
        store.get(project_id)
        await runs.stop(project_id)
        return shown(store.get(project_id))

    # ------------------------------------------------------------------ videos

    @app.get("/api/projects/{project_id}/videos/{video_id}", tags=["videos"], response_class=FileResponse, responses=MP4, summary="A finished video")
    async def get_video(project_id: str, video_id: str, download: bool = Query(False, description="Save it instead of showing it")):
        found = store.video(store.get(project_id), video_id)
        file = store.outputs / found["file"]
        if not file.is_file():
            raise NotFound("The file of this video is gone")
        return FileResponse(file, media_type="video/mp4", filename=file.name, content_disposition_type="attachment" if download else "inline")

    @app.delete("/api/projects/{project_id}/videos/{video_id}", tags=["videos"], summary="Delete a finished video")
    async def delete_video(project_id: str, video_id: str):
        project = store.get(project_id)
        store.delete_video(project, video_id)
        return shown(project)

    return app
