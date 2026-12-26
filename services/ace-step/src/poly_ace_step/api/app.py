"""FastAPI application: the REST API under ``/api``.

The endpoints under ``/api/music`` answer with ``audio/wav``. The details (seed, tempo, lyrics, warnings, ...) are in the
``X-TTS-Metadata`` header as URL-encoded JSON, the same header the speech services use.
"""

from __future__ import annotations

import json
from typing import Annotated, Optional
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .. import __version__
from ..activity import BusyError
from ..audio import Audio, load_audio
from ..backends import BackendError, Song
from ..engine import Engine, Options, Result, get_engine
from ..models import GENERATION_OPTIONS, INSTRUMENTAL, MAX_BPM, MAX_CAPTION, MAX_LYRICS, MAX_SECONDS, MIN_BPM, MIN_SECONDS, MODELS, TRACKS
from ..progress import add_progress

MAX_UPLOAD_MB = 250  # ten minutes of WAV
METADATA_HEADER = "X-TTS-Metadata"
WAV = {200: {"content": {"audio/wav": {}}, "description": f"The music. Its details are in the {METADATA_HEADER} header."}}

ABOUT = {
    "caption": f"What the music sounds like: style, instruments, mood, voice (up to {MAX_CAPTION} characters).",
    "lyrics": f"The lyrics, with a tag such as [Verse], [Chorus] or [Guitar Solo] above each part (up to {MAX_LYRICS} characters). {INSTRUMENTAL} for none.",
    "language": "The language of the lyrics, as a code such as en (GET /api/info lists them). Default: detected.",
    "bpm": "The tempo in beats per minute.",
    "key": "The key, e.g. 'C major' or 'F# minor'.",
    "time_signature": "2, 3, 4 or 6, for 2/4, 3/4, 4/4 or 6/8.",
}


def _text(name: str, limit: int):
    return Form("", max_length=limit, description=ABOUT[name])


def _song(
    caption: str = _text("caption", MAX_CAPTION),
    lyrics: str = _text("lyrics", MAX_LYRICS),
    instrumental: bool = Form(False, description="No vocals. The same as lyrics that only say [Instrumental]."),
    language: str = _text("language", 10),
    bpm: Optional[int] = Form(None, ge=MIN_BPM, le=MAX_BPM, description=ABOUT["bpm"]),
    key: str = _text("key", 20),
    time_signature: str = _text("time_signature", 3),
) -> Song:
    return Song(caption, INSTRUMENTAL if instrumental else lyrics, language or None, bpm, key, time_signature)


def _options(
    model: Optional[str] = Form(None, description=f"{', '.join(MODELS)}. Default: what ACE_STEP_MODEL says, or base for tasks only that one can do."),
    steps: Optional[int] = Form(None, ge=1, le=100, description=GENERATION_OPTIONS["steps"]["description"]),
    guidance: Optional[float] = Form(None, ge=1, le=15, description=GENERATION_OPTIONS["guidance"]["description"]),
    shift: Optional[float] = Form(None, ge=1, le=5, description=GENERATION_OPTIONS["shift"]["description"]),
    seed: Optional[int] = Form(None, ge=0, le=2**32 - 1, description=GENERATION_OPTIONS["seed"]["description"]),
) -> Options:
    return Options(model or None, steps, guidance, shift, seed)


About = Annotated[Song, Depends(_song)]
Chosen = Annotated[Options, Depends(_options)]
Source = Annotated[UploadFile, File(description="The recording (WAV, FLAC, OGG, MP3, M4A or a video with sound), up to 10 minutes.")]
Reference = Annotated[Optional[UploadFile], File(description="Music whose overall sound to imitate: timbre, mix and mood, not the melody.")]
TRACK = f"One of {', '.join(TRACKS)}."


class WriteRequest(BaseModel):
    idea: str = Field(..., min_length=1, max_length=2000, description="E.g. 'a soft love song for a quiet evening'.")
    instrumental: bool = Field(False, description="No lyrics.")
    language: Optional[str] = Field(None, description="The language to write the lyrics in. Default: the planner's choice.")


class ImproveRequest(BaseModel):
    caption: str = Field("", max_length=MAX_CAPTION, description=ABOUT["caption"])
    lyrics: str = Field("", max_length=MAX_LYRICS, description=ABOUT["lyrics"])
    language: Optional[str] = Field(None, description=ABOUT["language"])
    bpm: Optional[int] = Field(None, ge=MIN_BPM, le=MAX_BPM, description=ABOUT["bpm"])
    key: str = Field("", description=ABOUT["key"])
    time_signature: str = Field("", description=ABOUT["time_signature"])
    duration: Optional[float] = Field(None, ge=MIN_SECONDS, le=MAX_SECONDS, description="The length in seconds.")


class SongAnswer(BaseModel):
    caption: str
    lyrics: str
    language: Optional[str]
    bpm: Optional[int]
    key: str
    time_signature: str
    duration: Optional[float]
    instrumental: bool
    elapsed: float


def _answer(result: Result) -> Response:
    meta = quote(json.dumps(result.metadata(), ensure_ascii=False))
    return Response(result.wav_bytes(), media_type="audio/wav", headers={METADATA_HEADER: meta})


async def _read(upload: UploadFile) -> Audio:
    data = await upload.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"The recording is larger than {MAX_UPLOAD_MB} MB.")
    return await run_in_threadpool(load_audio, data)


async def _maybe(upload: Optional[UploadFile]) -> Optional[Audio]:
    return await _read(upload) if upload is not None and upload.filename else None


def create_app(engine: Optional[Engine] = None) -> FastAPI:
    app = FastAPI(title="ACE-Step 1.5", version=__version__,
                  description="Songs and instrumental music with ACE-Step 1.5: from a description and lyrics, covers, new parts, "
                              "longer versions, and single tracks.")

    def eng() -> Engine:
        return engine or get_engine()

    add_progress(app)
    for error, status in ((ValueError, 400), (BackendError, 503), (BusyError, 409)):
        def handler(_: Request, exc: Exception, status: int = status):
            return JSONResponse({"detail": str(exc)}, status_code=status)

        app.add_exception_handler(error, handler)

    async def run(work, *args, **kwargs) -> Response:
        return await run_in_threadpool(lambda: _answer(work(*args, **kwargs)))

    @app.get("/api/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    @app.get("/api/info", tags=["meta"])
    def info():
        """The models and what each can do, languages, tracks, keys, limits and the generation options."""
        return {"version": __version__, **eng().info()}

    @app.post("/api/unload", tags=["meta"], responses={409: {"description": "A request is using the models (and wait is false)."}})
    async def unload(wait: bool = Query(False, description="Wait for running requests to finish instead of answering 409.")):
        """Free every loaded model and its VRAM, so another app can use the GPU. Models load again when next used."""
        return await run_in_threadpool(eng().unload, wait)

    # ------------------------------------------------------------------ words

    @app.post("/api/write", tags=["words"], response_model=SongAnswer)
    def write(req: WriteRequest):
        """Write a song from a short idea: description, lyrics, tempo, key and length, ready for /api/music/generate."""
        return eng().write(req.idea, req.instrumental, req.language)

    @app.post("/api/improve", tags=["words"], response_model=SongAnswer)
    def improve(req: ImproveRequest):
        """Get a richer description, structured lyrics and the missing details. The tempo, key and so on that you give stay."""
        return eng().improve(Song(req.caption, req.lyrics, req.language, req.bpm, req.key, req.time_signature, req.duration))

    # ------------------------------------------------------------------ music

    @app.post("/api/music/generate", tags=["music"], response_class=Response, responses=WAV)
    async def generate(
        song: About,
        options: Chosen,
        duration: Optional[float] = Form(None, ge=MIN_SECONDS, le=MAX_SECONDS, description="Length in seconds. Default: what suits the song."),
        plan: bool = Form(True, description="Let the language model plan the song first: tempo, key, length and structure. Off is faster."),
        reference: Reference = None,
    ):
        """A song from a description (caption), lyrics or both. Without lyrics, it is instrumental."""
        song.seconds = duration
        return await run(eng().generate, song, await _maybe(reference), plan, options)

    @app.post("/api/music/cover", tags=["music"], response_class=Response, responses=WAV)
    async def cover(
        song: About,
        options: Chosen,
        audio: Source,
        similarity: float = Form(1.0, ge=0, le=1, description="How closely to follow the melody and structure. About 0.2 only takes over the style."),
        keep_sound: float = Form(0.0, ge=0, le=1, description="How much of the original's sound itself to keep. 0 makes everything new."),
        reference: Reference = None,
    ):
        """The same song in another style, which the caption describes, and with other lyrics if you give some."""
        return await run(eng().cover, await _read(audio), song, similarity, keep_sound, await _maybe(reference), options)

    @app.post("/api/music/repaint", tags=["music"], response_class=Response, responses=WAV)
    async def repaint(
        song: About,
        options: Chosen,
        audio: Source,
        start: float = Form(0, ge=0, description="Where the part to make new begins, in seconds."),
        end: Optional[float] = Form(None, gt=0, description="Where it ends. Default: the end of the recording."),
        freedom: float = Form(0.5, ge=0, le=1, description="How far the new part may move away from what is around it."),
    ):
        """Make one part of a song new, for example to change a line or fix a mistake. The rest stays."""
        return await run(eng().repaint, await _read(audio), start, end, song, freedom, options)

    @app.post("/api/music/extend", tags=["music"], response_class=Response, responses=WAV)
    async def extend(
        song: About,
        options: Chosen,
        audio: Source,
        seconds: float = Form(30, ge=1, le=MAX_SECONDS, description="How much to add. Together with the recording up to 600 s."),
    ):
        """Let a song go on for longer."""
        return await run(eng().extend, await _read(audio), seconds, song, options)

    @app.post("/api/music/extract", tags=["music"], response_class=Response, responses=WAV)
    async def extract(options: Chosen, audio: Source, track: str = Form(..., description=TRACK)):
        """Take one track, such as the vocals, out of a finished song. Needs a base model."""
        return await run(eng().extract, await _read(audio), track, options)

    @app.post("/api/music/add", tags=["music"], response_class=Response, responses=WAV)
    async def add(song: About, options: Chosen, audio: Source, track: str = Form(..., description=TRACK)):
        """Make a new track, such as drums, that fits a recording. Needs a base model."""
        return await run(eng().add, await _read(audio), track, song, options)

    @app.post("/api/music/complete", tags=["music"], response_class=Response, responses=WAV)
    async def complete(
        song: About,
        options: Chosen,
        audio: Source,
        tracks: str = Form(..., description=f"What to add, separated by commas: {', '.join(TRACKS)}."),
    ):
        """Make the arrangement around a single track, such as a voice. Needs a base model."""
        return await run(eng().complete, await _read(audio), [t.strip() for t in tracks.split(",") if t.strip()], song, options)

    return app
