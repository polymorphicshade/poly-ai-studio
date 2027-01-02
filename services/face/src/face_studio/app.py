"""The REST API. AI Studio's gateway serves /api/... as /api/face/..."""

from __future__ import annotations

import asyncio
import io
import shutil
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import ValidationError

from . import __version__, video
from .config import Settings as Config
from .models import ChangeProject, Find, FromVideo, MakeFace, NewProject, Settings, Spot, Start, Try
from .runs import Busy, Missing, Runs, checked
from .store import NotFound, Store
from .studio import Studio, StudioError

DESCRIPTION = """Gives someone in a finished video the face of a picture. Everything else in the video stays as it is, with its sound.

Wan makes the face anew, close up, with the expression and the light of the video. Qwen Image can make or change the
picture of the face. Their turns on the GPU are taken care of.

In short: create a project, `PUT` its video, `POST` a face, and start a run. `/try` does it for two seconds, to see how it looks."""
FACE_SIZE, WHOLE_SIZE = 2048, 8192  # pixels on the longer side: of a picture of a face, and of one with faces in it
MAX_IMAGE, MAX_VIDEO = 50 * 2**20, 4 * 2**30
PNG = {200: {"content": {"image/png": {}}}}
MP4 = {200: {"content": {"video/mp4": {}}}}
FRESH, FOREVER = {"Cache-Control": "private, no-cache"}, {"Cache-Control": "private, max-age=86400"}


def _png(image: Image.Image) -> tuple[bytes, tuple[int, int]]:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue(), image.size


def _picture(data: bytes, largest: int = FACE_SIZE) -> tuple[bytes, tuple[int, int]]:
    """As PNG. What is transparent becomes grey."""
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        image.thumbnail((largest, largest))
        if "A" in image.getbands() or "transparency" in image.info:
            image = image.convert("RGBA")
            image = Image.alpha_composite(Image.new("RGBA", image.size, "#d9d9d9"), image)
        return _png(image.convert("RGB"))
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise HTTPException(400, "That file is not a picture that can be read") from e


async def _read(upload: UploadFile) -> bytes:
    data = await upload.read(MAX_IMAGE + 1)
    if not data:
        raise HTTPException(400, "The file is empty")
    if len(data) > MAX_IMAGE:
        raise HTTPException(413, "The file is too large (50 MB at most)")
    return data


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

    app = FastAPI(title="Face", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status)

    for error, status in ((NotFound, 404), (StudioError, 502), (Missing, 409), (Busy, 409)):
        answers(error, status)

    def shown(project: dict[str, Any]) -> dict[str, Any]:
        """A project as the API gives it."""
        check = project["check"]
        return {
            **{k: project[k] for k in ("id", "name", "created", "updated", "settings", "video", "faces", "face", "spot", "people")},
            "check": check and {k: v for k, v in check.items() if k != "key"} | {"stale": check["key"] != checked(project)},
            "results": [r for r in project["results"] if store.result_file(project, r).is_file()],  # the file manager can delete them
            "run": runs.status(project["id"]),
        }

    async def answer(project: dict[str, Any], wait: bool) -> dict[str, Any]:
        """To a request that has started some work."""
        if wait:
            await runs.settled(project["id"])
        return shown(store.get(project["id"]))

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
        """`qwen-image` is only needed to make or change pictures of faces."""
        return await studio.status()

    # ------------------------------------------------------------------ projects

    @app.get("/api/projects", tags=["projects"], summary="All projects, the one last changed first")
    async def projects():
        return [{k: p[k] for k in ("id", "name", "created", "updated")}
                | {"video": p["video"] and p["video"]["name"], "faces": len(p["faces"]), "results": len(p["results"]), "state": runs.status(p["id"])["state"]}
                for p in store.list()]

    @app.post("/api/projects", tags=["projects"], status_code=201, summary="Create a project")
    async def create(new: NewProject):
        return shown(store.create(new.name, new.settings))

    @app.get("/api/projects/{project_id}", tags=["projects"], summary="A project")
    async def get(project_id: str):
        """``run`` says what is being done. ``results`` has the finished videos, the newest first: ``whole`` ones, and a ``try`` of a short
        part. ``source`` of one is the version of the video it was made from, to compare the two."""
        return shown(store.get(project_id))

    @app.patch("/api/projects/{project_id}", tags=["projects"], summary="Change the name, the face or some of the settings")
    async def change(project_id: str, new: ChangeProject):
        project = store.get(project_id)
        if new.settings is not None:
            if unknown := new.settings.keys() - Settings.model_fields.keys():
                raise HTTPException(422, f"There is no setting called {', '.join(sorted(unknown))}")
            try:
                project["settings"] = Settings(**project["settings"] | new.settings).model_dump()
            except ValidationError as e:
                raise HTTPException(422, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())) from e
        if new.face is not None:
            project["face"] = store.face(project, new.face)["id"]
        project["name"] = new.name or project["name"]
        store.save(project)
        return shown(project)

    @app.delete("/api/projects/{project_id}", tags=["projects"], status_code=204, summary="Delete a project")
    async def delete(project_id: str):
        """Its finished videos stay in the outputs folder."""
        store.get(project_id)
        await runs.leave(project_id)
        store.delete(project_id)

    # ------------------------------------------------------------------ video

    @app.put("/api/projects/{project_id}/video", tags=["video"], summary="Set the video")
    async def set_video(project_id: str, file: UploadFile = File(..., description="MP4, WebM, MOV, MKV, AVI or GIF")):
        """It is kept in full size and with its sound. The results there are stay."""
        store.get(project_id)
        runs.must_be_idle(project_id)
        temp = Path(tempfile.mkdtemp(prefix="new-", dir=store.folder))
        try:
            def take() -> dict[str, Any]:
                with (temp / "upload").open("wb") as f:
                    shutil.copyfileobj(file.file, f, 2**20)
                    if f.tell() > MAX_VIDEO:
                        raise ValueError("The video is too large (4 GB at most)")
                return video.take(temp / "upload", temp / "video.mp4")

            try:
                info = await asyncio.to_thread(take)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            project = store.get(project_id)  # it may have been deleted or started in the meantime
            runs.must_be_idle(project_id)
            store.set_video(project, temp / "video.mp4", Path(file.filename or "video").name, info)
            return shown(project)
        finally:
            shutil.rmtree(temp, ignore_errors=True)

    def with_video(project_id: str) -> dict[str, Any]:
        project = store.get(project_id)
        if not project["video"]:
            raise NotFound("This project has no video")
        return project

    @app.get("/api/projects/{project_id}/video", tags=["video"], response_class=FileResponse, responses=MP4, summary="The video")
    async def get_video(project_id: str, version: str | None = Query(None, description="An earlier one, from which a result was made (its source)")):
        project = store.get(project_id) if version else with_video(project_id)
        if version and version not in {r["source"] for r in project["results"]} | {(project["video"] or {}).get("version")}:
            raise NotFound("This video is no longer there")
        return FileResponse(store.video_file(project, version or project["video"]["version"]), media_type="video/mp4", headers=FRESH)

    # ------------------------------------------------------------------ person

    @app.post("/api/projects/{project_id}/people", tags=["person"], status_code=202, summary="Find the faces at one moment of the video")
    async def find(project_id: str, how: Find):
        """``people.faces`` of the project has them from left to right when ``run.state`` is ``idle``. Use one's ``x`` and ``y`` and the
        ``at`` of ``people`` to say whose face changes, or take a picture of it with ``/faces/from-video``."""
        project = store.get(project_id)
        runs.find(project, how.at)
        return await answer(project, how.wait)

    def with_people(project_id: str) -> dict[str, Any]:
        project = store.get(project_id)
        if not project["people"]:
            raise NotFound("Nobody was looked for in this video yet")
        return project

    @app.get("/api/projects/{project_id}/people", tags=["person"], response_class=FileResponse, responses=PNG, summary="The frame of the video that was looked at")
    async def people(project_id: str):
        return FileResponse(store.path(with_people(project_id), "people.png"), media_type="image/png", headers=FRESH)

    @app.put("/api/projects/{project_id}/person", tags=["person"], summary="Say whose face changes, by a place in the picture")
    async def set_person(project_id: str, spot: Spot):
        """Whoever's head is closest to it at that moment. They are followed from there."""
        project = with_video(project_id)
        project["spot"] = spot.model_dump()
        store.save(project)
        return shown(project)

    @app.delete("/api/projects/{project_id}/person", tags=["person"], summary="Go by the setting person again")
    async def reset_person(project_id: str):
        project = store.get(project_id)
        project["spot"] = None
        store.save(project)
        return shown(project)

    # ------------------------------------------------------------------ faces

    @app.post("/api/projects/{project_id}/faces", tags=["faces"], status_code=201, summary="Add a picture of a face")
    async def add_face(project_id: str, image: UploadFile = File(..., description="Best sharp, from the front, with even light, and only one person in it")):
        """It is the one that is used, until you choose another with ``PATCH``."""
        data, size = await asyncio.to_thread(_picture, await _read(image))
        project = store.get(project_id)
        store.add_face(project, data, size, "upload", name=Path(image.filename or "").name)
        return shown(project)

    @app.post("/api/projects/{project_id}/faces/from-video", tags=["faces"], status_code=201, summary="Add a face from the video")
    async def face_from_video(project_id: str, which: FromVideo):
        """To give someone the face they have in their best moment: look for the faces there, and take one of them."""
        project = with_people(project_id)
        faces = project["people"]["faces"]
        if which.index >= len(faces):
            raise NotFound("There is no such face in that picture")
        try:
            data, size = await asyncio.to_thread(lambda: _png(video.head(store.path(project, "people.png"), faces[which.index]["box"])))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        store.get(project_id)
        store.add_face(project, data, size, "video", at=project["people"]["at"])
        return shown(project)

    @app.post("/api/projects/{project_id}/faces/extract", tags=["faces"], status_code=202, summary="Cut the faces out of a picture or out of the video")
    async def extract(project_id: str, image: UploadFile | None = File(None, description="A picture with one or more people in it"),
                      face: str | None = Form(None, description="Or the ID of one of the project's pictures"),
                      at: float | None = Form(None, ge=0, description="Or a moment of the video, in seconds"),
                      cutout: bool = Form(False, description="Also take away the background. Needs Qwen Image"),
                      wait: bool = Form(False, description="Answer when it is done")):
        """Every face in it becomes one of the project's ``faces``, from left to right, as large as it is there, and a PNG file in the outputs folder. Get them with
        ``/faces/{face_id}``, and with ``?cutout=true`` without the background. If there is one face, it is used from now on."""
        if sum(x is not None for x in (image, face, at)) != 1:
            raise HTTPException(422, "Give one of image, face and at")
        picture, about = None, {}
        if image is not None:
            picture, _ = await asyncio.to_thread(_picture, await _read(image), WHOLE_SIZE)
            about = {"name": Path(image.filename or "").name}
        project = store.get(project_id)
        if face is not None:
            known = store.face(project, face)
            picture, about = store.face_file(project, known["id"]).read_bytes(), {k: known[k] for k in ("name", "at") if k in known}
        runs.extract(project, picture, at, cutout, **about)
        return await answer(project, wait)

    @app.post("/api/projects/{project_id}/faces/make", tags=["faces"], status_code=202, summary="Make a picture of a face, or change one, with words")
    async def make_face(project_id: str, how: MakeFace):
        """Qwen Image does it. For example "Seen from the front, neutral expression, even light" for a picture that is none of that."""
        project = store.get(project_id)
        runs.picture(project, how.prompt, how.face, how.seed)
        return await answer(project, how.wait)

    @app.get("/api/projects/{project_id}/faces/{face_id}", tags=["faces"], response_class=FileResponse, responses=PNG, summary="A picture of a face")
    async def get_face(project_id: str, face_id: str, cutout: bool = Query(False, description="Without its background, if it was extracted that way"),
                       download: bool = Query(False, description="Save it instead of showing it")):
        project = store.get(project_id)
        face = store.face(project, face_id)
        if cutout and not face.get("cutout"):
            raise NotFound("This picture wasn't cut out")
        file = (store.cutout_file if cutout else store.face_file)(project, face["id"])
        return FileResponse(file, media_type="image/png", headers=FOREVER, filename=face.get("file") or f"face-{face['id']}.png", content_disposition_type="attachment" if download else "inline")

    @app.delete("/api/projects/{project_id}/faces/{face_id}", tags=["faces"], summary="Delete a picture of a face")
    async def delete_face(project_id: str, face_id: str):
        project = store.get(project_id)
        runs.must_be_idle(project_id)
        store.delete_face(project, face_id)
        return shown(project)

    # ------------------------------------------------------------------ run

    @app.post("/api/projects/{project_id}/check", tags=["run"], status_code=202, summary="See what will be made anew")
    async def check(project_id: str, how: Start):
        """The video with that area in red, in seconds instead of minutes. It shows whether the right person is followed, and all of the time."""
        project = store.get(project_id)
        runs.check(project)
        return await answer(project, how.wait)

    @app.get("/api/projects/{project_id}/check", tags=["run"], response_class=FileResponse, responses=MP4, summary="The video with the area in red")
    async def get_check(project_id: str):
        project = store.get(project_id)
        if not project["check"]:
            raise NotFound("There is no check yet")
        return FileResponse(store.path(project, "check.mp4"), media_type="video/mp4", headers=FRESH)

    @app.post("/api/projects/{project_id}/try", tags=["run"], status_code=202, summary="Change the face in a short part, to see how it looks")
    async def try_it(project_id: str, how: Try):
        """If you pointed at a person, the part should be close to that moment."""
        project = store.get(project_id)
        runs.start(project, (how.at, how.seconds))
        return await answer(project, how.wait)

    @app.post("/api/projects/{project_id}/run", tags=["run"], status_code=202, summary="Change the face in the video")
    async def run(project_id: str, how: Start):
        """Ask for the project until ``run.state`` is ``idle``. Then ``results`` has the video first, or ``run.error`` says what went wrong."""
        project = store.get(project_id)
        runs.start(project)
        return await answer(project, how.wait)

    @app.post("/api/projects/{project_id}/stop", tags=["run"], summary="Stop the work")
    async def stop(project_id: str):
        store.get(project_id)
        await runs.stop(project_id)
        return shown(store.get(project_id))

    # ------------------------------------------------------------------ results

    def with_result(project_id: str, result_id: str) -> tuple[dict[str, Any], dict[str, Any], Path]:
        project = store.get(project_id)
        result = store.result(project, result_id)
        file = store.result_file(project, result)
        if not file.is_file():
            raise NotFound("The file of this video is gone")
        return project, result, file

    @app.get("/api/projects/{project_id}/results/{result_id}", tags=["results"], response_class=FileResponse, responses=MP4, summary="A finished video")
    async def get_result(project_id: str, result_id: str, download: bool = Query(False, description="Save it instead of showing it")):
        *_, file = with_result(project_id, result_id)
        return FileResponse(file, media_type="video/mp4", filename=file.name, content_disposition_type="attachment" if download else "inline")

    @app.post("/api/projects/{project_id}/results/{result_id}/use", tags=["results"], summary="Go on with a finished video")
    async def use_result(project_id: str, result_id: str):
        """It becomes the video of the project, for example to change the face of someone else in it."""
        project, result, file = with_result(project_id, result_id)
        runs.must_be_idle(project_id)
        if result["kind"] != "whole":
            raise HTTPException(400, "This is only a short part of the video")
        temp = store.folder / f"new-{result_id}"
        try:
            temp.mkdir(exist_ok=True)

            def copy() -> dict[str, Any]:
                shutil.copyfile(file, temp / "video.mp4")
                return video.probe(temp / "video.mp4")

            info = await asyncio.to_thread(copy)
            store.get(project_id)
            runs.must_be_idle(project_id)
            store.set_video(project, temp / "video.mp4", result["file"], info)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        return shown(project)

    @app.delete("/api/projects/{project_id}/results/{result_id}", tags=["results"], summary="Delete a finished video")
    async def delete_result(project_id: str, result_id: str):
        project = store.get(project_id)
        store.delete_result(project, result_id)
        return shown(project)

    return app
