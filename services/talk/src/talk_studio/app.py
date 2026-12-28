"""The REST API. AI Studio's gateway serves /api/... as /api/talk/..."""

from __future__ import annotations

import asyncio
import io
import logging
import shutil
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from poly_character.files import read_upload
from poly_character.speech import speakable
from poly_character.studio import StudioError

from . import __version__, film, pictures, video
from .clips import Busy, Clips
from .config import Settings
from .engine import QUALITIES, VIDEO, Engine, MockEngine, Quality, is_downloaded
from .models import ChangeFace, ChangeLook, Load, Part, QualityName, Say, Try, Voice, Ways
from .store import ORIGINAL, Clip, NotFound, Store
from .studio import ENGINES, SELF, Studio

DESCRIPTION = """Makes the face in a picture or a video speak. Its mouth follows the words. In a picture, it moves its head and blinks as well. In
a video, everything but the mouth stays as it is: a body that moves, for example.

Create a face with a picture or a video, and `POST` a text to its `/clips`. A voice is optional: without one, the mouth moves in silence. If your app
has a voice already, send its recordings to `/clips/audio` instead.

**For assistants**: `/faces/{id}/screen` is a page that shows the face. It looks around until you `POST` a clip, speaks it, and waits for the
next one. With the quality `live`, it begins to speak while the video is still being made; `/clips/{id}/live` is that video, for a player of
your own. `POST /load` gets the model ready beforehand."""
log = logging.getLogger("uvicorn.error")
NO_LOOKS = "The face in a video can't be changed with words, only the one in a picture. For videos, there is the Face tool"
SCREEN = Path(__file__).with_name("screen.html")
PNG = {200: {"content": {"image/png": {}}}}
MAX_VIDEO = 2 * 1024**3
MP4 = {200: {"content": {"video/mp4": {}}}}
FRESH = {"Cache-Control": "private, no-cache"}


def problem(e: Exception) -> HTTPException:
    """What went wrong with the model, in words that reach whoever asked for the clip."""
    full = "out of memory" in str(e)
    if not full:
        log.error("The model failed", exc_info=e)
    return HTTPException(507 if full else 500, str(e) or type(e).__name__)


def create_app(settings: Settings, transport: Optional[httpx.AsyncBaseTransport] = None) -> FastAPI:
    """``transport``: for tests, instead of the network."""
    engine = (MockEngine if settings.mock else Engine)(settings.keep_in_ram, settings.compile)
    store = Store(settings.data_dir, settings.outputs_dir)
    studio = Studio(settings.gateway_url, transport)
    clips = Clips(store, studio, engine, film.MockFinder if settings.mock else film.Finder)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await clips.close()
        await studio.close()

    app = FastAPI(title="Talk", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status)

    for error, status in ((NotFound, 404), (StudioError, 502), (Busy, 409)):
        answers(error, status)

    def shown(clip: Clip) -> dict[str, Any]:
        """A clip as the API gives it."""
        about = {k: v for k, v in asdict(clip).items() if k not in ("step", "total")}
        url = f"{SELF}/clips/{clip.id}"
        work = clips.work.get(clip.id)
        return about | {
            "progress": {"step": clip.step, "total": clip.total},
            "live": f"{url}/live" if work and work.live and not clip.over else None,
            "videos": [{"url": f"{url}/video"}] if clip.kind != "look" and clip.status == "done" and store.video(clip).is_file() else [],
        }

    def seen(face: dict[str, Any]) -> dict[str, Any]:
        """A face as the API gives it."""
        loop, look = clips.coming_loop(face), clips.coming_look(face)
        return face | {"making": loop and loop.id, "changing": look and look.id}

    async def answer(clip: Clip, wait: bool) -> dict[str, Any]:
        if wait:
            await clips.settled(clip)
        return shown(clip)

    # Endpoints that change something are async, so that one change is done before the next begins.

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": engine.loaded}

    @app.get("/api/options", tags=["service"], summary="The qualities to choose from, what faces in videos speak with, and whether the services this one uses are running")
    async def options():
        """One of `needs` has to run for text to be spoken, also for a face without a voice: its mouth follows the sound. `qwen_image` says
        whether Qwen Image runs, which only new looks need."""
        def about(q: Quality) -> dict[str, Any]:
            return {"id": q.name, "label": q.label, "description": q.description, "live": q.live, "download_gb": q.download_gb, "downloaded": settings.mock or is_downloaded(q)}

        rows = await asyncio.to_thread(lambda: [about(q) for q in QUALITIES.values()])
        try:
            running = await studio.running()
        except StudioError:
            running = set()
        return {"qualities": rows, "video": await asyncio.to_thread(about, VIDEO), "needs": {engine: engine in running for engine in ENGINES}, "qwen_image": "qwen-image" in running}

    @app.post("/api/load", tags=["service"], summary="Get a model ready, so that the next clip begins sooner")
    async def load(what: Load):
        """It downloads the first time."""
        try:
            await asyncio.to_thread(engine.load, what.quality, lambda _: None)
        except Exception as e:
            raise problem(e) from e
        return {"loaded": engine.loaded}

    @app.post("/api/unload", tags=["service"], summary="Take the model off the GPU")
    async def unload(wait: bool = Query(False, description="Let the running video finish first, instead of a 409")):
        """It waits in RAM if there is room, and is back in seconds."""
        if engine.busy and not wait:
            raise Busy("Talk is making a video")
        return {"unloaded": await asyncio.to_thread(engine.unload), "vram": None}

    @app.post("/api/speak", tags=["service"], summary="Try out a voice", response_class=Response, responses={200: {"content": {"audio/wav": {}}}})
    async def speak(what: Try):
        """Only the sound. Nothing is stored."""
        parts = speakable(what.parts)
        if not parts:
            raise HTTPException(422, "There is nothing in this text that can be said")
        return Response(await studio.speak(what.voice, parts), media_type="audio/wav")

    # ------------------------------------------------------------------ faces

    async def take_picture(upload: UploadFile) -> tuple[Any, pictures.Square, bool]:
        data = await read_upload(upload)

        def look():
            image = pictures.read(data)
            face = pictures.find_face(image)
            return image, pictures.square_for(image.size, face), face is not None

        try:
            return await asyncio.to_thread(look)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @asynccontextmanager
    async def take_video(upload: UploadFile) -> AsyncIterator[tuple[Any, pictures.Square, bool, tuple[Path, float]]]:
        """The file is only there as long as this is open: the store moves it."""
        temp = Path(tempfile.mkdtemp(prefix="new-", dir=store.folder))
        try:
            def look():
                with (temp / "upload").open("wb") as f:
                    shutil.copyfileobj(upload.file, f, 2**20)
                    if f.tell() > MAX_VIDEO:
                        raise ValueError("The video is too large (2 GB at most)")
                first, seconds = video.take(temp / "upload", temp / "video.mp4")
                face = pictures.find_face(first)
                return first, pictures.square_for(first.size, face), face is not None, (temp / "video.mp4", seconds)

            try:
                taken = await asyncio.to_thread(look)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            yield taken
        finally:
            await asyncio.to_thread(shutil.rmtree, temp, ignore_errors=True)

    def stop_work(face_id: str) -> None:
        for work in [w for w in clips.work.values() if w.clip.face == face_id]:
            clips.cancel(work.clip)

    @app.get("/api/faces", tags=["faces"], summary="All faces, newest first")
    async def faces():
        """`square` is the part of the picture that speaks. `found` is false if no face was found in the picture, and it has to be moved by
        hand. `video` is null for a face in a picture. `idle` is null as long as there is no loop to show while the face is silent, and
        `making` is the clip to ask for while one is being made. `looks` are changed versions of the picture, `look` is the one that is used, or
        `original`, and `changing` is the clip to ask for while another one is being made."""
        return [seen(face) for face in store.faces()]

    @app.post("/api/faces", tags=["faces"], status_code=201, summary="Create a face from a picture or a video")
    async def create(image: Optional[UploadFile] = File(None, description="Best sharp and from the front, with the whole head, and the mouth closed. Photos and realistic "
                                                        "pictures work best: the mouths of simple cartoon characters often stay shut"),
                     clip: Optional[UploadFile] = File(None, alias="video", description=f"Instead of a picture: MP4, WebM, MOV, MKV or AVI, of which the first {video.MOST_SECONDS} "
                                                       "seconds are used, without their sound. The face should be seen from the front. The largest one speaks"),
                     name: str = Form("", max_length=80)):
        """In a picture, the square that speaks is put around the largest face. `PATCH` it to move the square, and to give the face a voice.

        In a video, the face is followed through it right away. Until that is done, `idle` is null and clips wait for it."""
        upload = image or clip
        if not upload or (image and clip):
            raise HTTPException(422, "A face needs a picture or a video, and not both")
        name = name.strip() or " ".join(Path(upload.filename or "").stem.replace("_", " ").replace("-", " ").split())[:80] or "Face"
        if image:
            return seen(store.add(name, *await take_picture(image)))
        async with take_video(clip) as taken:
            face = store.add(name, *taken)
        clips.start(face, "idle", None, None)
        return seen(face)

    @app.get("/api/faces/{face_id}", tags=["faces"], summary="A face")
    async def get(face_id: str):
        return seen(store.face(face_id))

    @app.patch("/api/faces/{face_id}", tags=["faces"], summary="Change the name, the voice, the square or the quality")
    async def change(face_id: str, new: ChangeFace):
        face, given = store.face(face_id), new.model_fields_set
        if new.square and face["video"]:
            raise HTTPException(409, "This face is in a video, and is followed there by itself. Only faces in pictures have a square to move")
        if new.look and face["video"]:
            raise HTTPException(409, NO_LOOKS)
        if new.look and new.look != face["look"]:
            store.use_look(face, new.look)
        if new.square and new.square.inside(face["width"], face["height"]).model_dump() != face["square"]:
            store.set_square(face, new.square)
        if new.name:
            face["name"] = new.name
        if new.quality:
            face["quality"] = new.quality
        if new.whole is not None and new.whole != face["whole"]:
            face["whole"] = new.whole
            if not face["video"]:  # its loop shows the other one
                store.set_idle(face, None)
        if "voice" in given:
            face["voice"] = new.voice and new.voice.model_dump()
        store.save(face)
        return seen(face)

    @app.put("/api/faces/{face_id}/picture", tags=["faces"], summary="Give a face another picture")
    async def set_picture(face_id: str, image: UploadFile = File(...)):
        """Also instead of a video. The looks of the old one are deleted."""
        store.face(face_id)
        picture = await take_picture(image)
        face = store.face(face_id)
        if face["video"]:
            stop_work(face_id)
        store.set_picture(face, *picture)
        return seen(face)

    @app.put("/api/faces/{face_id}/video", tags=["faces"], summary="Give a face a video, or another one")
    async def set_video(face_id: str, clip: UploadFile = File(..., alias="video")):
        """Instead of its picture. Its voice stays. What it is saying is cancelled."""
        store.face(face_id)
        async with take_video(clip) as taken:
            face = store.face(face_id)
            stop_work(face_id)
            store.set_picture(face, *taken)
        clips.start(face, "idle", None, None)
        return seen(face)

    @app.delete("/api/faces/{face_id}", tags=["faces"], status_code=204, summary="Delete a face")
    async def delete(face_id: str):
        """Its finished clips stay."""
        stop_work(face_id)
        store.delete(face_id)

    @app.get("/api/faces/{face_id}/picture", tags=["faces"], response_class=FileResponse, responses=PNG, summary="The whole picture")
    async def get_picture(face_id: str):
        """As it looks now. Of a video, how it begins."""
        return FileResponse(store.look_file(store.face(face_id)), media_type="image/png", headers=FRESH)

    @app.get("/api/faces/{face_id}/portrait", tags=["faces"], response_class=Response, responses=PNG, summary="The part of it that speaks")
    async def portrait(face_id: str):
        """With 512 × 512 pixels."""
        face = store.face(face_id)
        square, file, picture = pictures.Square(**face["square"]), store.path(face, f"portrait-{face['version']}.png"), store.look_file(face)
        if not file.is_file():
            def make():
                for old in file.parent.glob("portrait-*.png"):
                    old.unlink(missing_ok=True)
                pictures.cut(picture, square, file)

            await asyncio.to_thread(make)
        return FileResponse(file, media_type="image/png", headers=FRESH)

    @app.get("/api/faces/{face_id}/still", tags=["faces"], response_class=Response, responses=PNG, summary="What its videos begin with")
    async def still(face_id: str):
        """The portrait or the whole picture, whichever its videos show."""
        face = store.face(face_id)
        return await (get_picture if face["whole"] or face["video"] else portrait)(face_id)

    @app.get("/api/faces/{face_id}/video", tags=["faces"], response_class=FileResponse, responses=MP4, summary="The video a face is in")
    async def get_film(face_id: str):
        """With 25 frames per second, and without its sound."""
        face = store.face(face_id)
        if not face["video"]:
            raise NotFound("This face is in a picture")
        return FileResponse(store.path(face, "video.mp4"), media_type="video/mp4", headers=FRESH)

    # ------------------------------------------------------------------ looks

    @app.post("/api/faces/{face_id}/looks", tags=["looks"], status_code=202, summary="Change the face with words, such as its expression")
    async def change_look(face_id: str, how: ChangeLook):
        """Qwen Image changes the square that speaks, and the rest of the picture stays as it is. The new look is added to those there are.

        The answer is a clip to ask for. When its `status` is `done`, its id is that of the look. Only for faces in pictures."""
        face = store.face(face_id)
        if face["video"]:
            raise HTTPException(409, NO_LOOKS)
        return await answer(clips.start(face, "look", None, how.seed, text=how.prompt, look=how.look, use=how.use), how.wait)

    @app.get("/api/faces/{face_id}/looks/{look_id}", tags=["looks"], response_class=Response, responses=PNG, summary="The picture with a look")
    async def get_look(face_id: str, look_id: str, square: bool = Query(False, description="Only the part that speaks")):
        """`original` is the picture as it was uploaded."""
        face = store.face(face_id)
        file = store.look_file(face, look_id)
        if not square:
            return FileResponse(file, media_type="image/png", headers=FRESH)
        out = io.BytesIO()
        await asyncio.to_thread(pictures.cut, file, pictures.Square(**face["square"]), out, 256)
        return Response(out.getvalue(), media_type="image/png", headers=FRESH)

    @app.delete("/api/faces/{face_id}/looks/{look_id}", tags=["looks"], status_code=204, summary="Delete a look")
    async def delete_look(face_id: str, look_id: str):
        """If the face uses it, it goes back to the original."""
        if look_id == ORIGINAL:
            raise HTTPException(409, "This is the picture itself. Give the face another one instead")
        store.delete_look(store.face(face_id), look_id)

    # ------------------------------------------------------------------ while it is silent

    @app.post("/api/faces/{face_id}/idle", tags=["idle"], status_code=202, summary="Make a loop in which the face only looks and blinks")
    async def make_idle(face_id: str, how: Ways):
        """To show while it isn't speaking. It begins and ends with the picture, as clips begin with it, so one goes over into the other. The
        answer is a clip to ask for. Another picture, look or square, or another `whole`, makes a new one necessary.

        The loop of a face in a video is that video, there and back again. It is made by itself."""
        face = store.face(face_id)
        return await answer(clips.coming_loop(face) or clips.start(face, "idle", how.quality, how.seed), how.wait)

    @app.get("/api/faces/{face_id}/idle", tags=["idle"], response_class=FileResponse, responses=MP4, summary="The loop")
    async def get_idle(face_id: str):
        face = store.face(face_id)
        file = store.path(face, "idle.mp4")
        if not face["idle"] or not file.is_file():
            raise NotFound("This face has no idle loop yet")
        return FileResponse(file, media_type="video/mp4", headers=FRESH)

    @app.get("/api/faces/{face_id}/next", tags=["idle"], summary="Wait for the next clip of a face")
    async def following(face_id: str, after: float = Query(..., description="`created` of the last clip you know, or the time in seconds since 1970"),
                        wait: float = Query(25, ge=0, le=60, description="The most seconds to wait")):
        """Answers as soon as somebody has asked for a clip, or with null when none came. For players: see `/screen`."""
        store.face(face_id)
        clip = await clips.after(face_id, after, wait)
        return clip and shown(clip)

    @app.get("/api/faces/{face_id}/screen", tags=["idle"], response_class=HTMLResponse, summary="A page with nothing but the face, for apps")
    async def screen(face_id: str, background: str = Query("transparent", pattern=r"^[\w#]{1,30}$", description="A colour, such as black or #202020")):
        """Show it in a window, a web view or OBS. The face speaks each clip that is made for it from then on, wherever it was asked for."""
        store.face(face_id)
        return HTMLResponse(SCREEN.read_text("utf-8").replace("{{now}}", repr(time.time())).replace("{{background}}", background), headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------ clips

    @app.post("/api/faces/{face_id}/clips", tags=["clips"], status_code=202, summary="Have a face say something")
    async def say(face_id: str, what: Say):
        """The answer comes at once, unless you `wait`. Ask for the clip until its `status` is `done`, or `error` or `cancelled`; then `videos` has
        it. `live` has it before that, as soon as there is something to see. Clips are made in the order in which they came.

        Without a voice, neither here nor for the face, there is no sound."""
        face = store.face(face_id)
        parts = speakable([what])
        if not parts:
            raise HTTPException(422, "There is nothing in this text that can be said")
        voice = what.voice or (Voice(**face["voice"]) if face["voice"] else None)
        part = Part(**parts[0].model_dump(include=set(Part.model_fields)))
        clip = clips.start(face, "speech", what.quality, what.seed, voice, part, what.text, silent=what.silent or voice is None, whole=what.whole, to_end=what.to_end, look=what.look)
        return await answer(clip, what.wait)

    @app.post("/api/faces/{face_id}/clips/audio", tags=["clips"], status_code=202, summary="Have a face say a recording")
    async def say_recording(face_id: str, audio: UploadFile = File(..., description="WAV, MP3, M4A, OGG, FLAC or WebM, from any voice. Music in it confuses the mouth"),
                            text: str = Form("", max_length=8000, description="What is said, only to remember it"), quality: Optional[QualityName] = Form(None),
                            seed: Optional[int] = Form(None, ge=0, le=2**31 - 1), silent: bool = Form(False), whole: Optional[bool] = Form(None),
                            to_end: bool = Form(False), look: Optional[str] = Form(None, max_length=40), wait: bool = Form(False)):
        """For apps with a voice of their own, and for the messages of characters and assistants."""
        store.face(face_id)
        data = await read_upload(audio)
        return await answer(clips.start(store.face(face_id), "speech", quality, seed, text=text, silent=silent, upload=data, whole=whole, to_end=to_end, look=look), wait)

    @app.get("/api/clips", tags=["clips"], summary="The clips, newest first")
    async def list_clips(face: Optional[str] = Query(None, description="Only those of this face")):
        return [shown(clip) for clip in store.shown(face)]

    @app.get("/api/clips/{clip_id}", tags=["clips"], summary="A clip")
    async def get_clip(clip_id: str, wait: bool = Query(False, description="Answer when it is finished")):
        return await answer(store.clip(clip_id), wait)

    def finished(clip_id: str) -> tuple[Clip, Path]:
        clip = store.clip(clip_id)
        file = store.video(clip)
        if clip.kind == "look":
            raise NotFound("This is a look, and not a video. It is among the looks of its face")
        if clip.status != "done" or not file.is_file():
            raise NotFound("This clip has no video" if clip.over else "This clip isn't finished")
        return clip, file

    @app.get("/api/clips/{clip_id}/video", tags=["clips"], response_class=FileResponse, responses=MP4, summary="The finished video")
    async def get_video(clip_id: str, download: bool = Query(False, description="Save it instead of showing it")):
        """With 25 frames per second, and 512 × 512 pixels, or as many as the whole picture or the video of the face has."""
        _, file = finished(clip_id)
        return FileResponse(file, media_type="video/mp4", filename=file.name, content_disposition_type="attachment" if download else "inline", headers=FRESH)

    @app.get("/api/clips/{clip_id}/live", tags=["clips"], response_class=StreamingResponse, responses=MP4, summary="The video while it is being made")
    async def live(clip_id: str):
        """From its beginning, and it goes on until it is finished: an MP4 in fragments, which Chrome, Edge, Firefox, VLC and FFmpeg play as it comes. With
        the quality `best` it comes more slowly than it plays."""
        clip = store.clip(clip_id)
        if clip.over or clip.kind == "look":
            return FileResponse(finished(clip_id)[1], media_type="video/mp4", headers=FRESH)
        return StreamingResponse(clips.watch(clip), media_type="video/mp4", headers={"Cache-Control": "no-store"})

    @app.post("/api/clips/{clip_id}/cancel", tags=["clips"], summary="Stop making a clip")
    async def cancel(clip_id: str):
        clip = store.clip(clip_id)
        clips.cancel(clip)
        return shown(clip)

    @app.delete("/api/clips/{clip_id}", tags=["clips"], status_code=204, summary="Delete a clip, and stop making it")
    async def delete_clip(clip_id: str):
        clips.delete(store.clip(clip_id))

    @app.post("/api/clips/{clip_id}/render", tags=["service"], summary="Only for this service itself")
    async def render(clip_id: str):
        """How it asks the gateway for its turn on the GPU: with this request, when the sound of a clip is ready."""
        store.clip(clip_id)
        try:
            await clips.render(clip_id)
        except Busy:
            raise
        except Exception as e:
            raise problem(e) from e
        return {"ok": True}

    return app
