"""FastAPI application: the REST API under ``/api``.

The endpoints under ``/api/audio`` answer with ``audio/wav``. The details (seed, duration, warnings, ...) are in the
``X-TTS-Metadata`` header as URL-encoded JSON, the same header the speech services use.
"""

from __future__ import annotations

import json
from typing import Annotated, Optional
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, TypeAdapter, ValidationError

from .. import __version__
from ..activity import BusyError
from ..audio import Audio, load_audio
from ..backends import BackendError
from ..engine import Engine, Options, Result, get_engine
from ..models import GENERATION_OPTIONS, MODELS
from ..progress import add_progress

MAX_UPLOAD_MB = 100
MAX_PROMPT = 2000
METADATA_HEADER = "X-TTS-Metadata"
WAV = {200: {"content": {"audio/wav": {}}, "description": f"The sound. Its details are in the {METADATA_HEADER} header."}}
PROMPT = ("What it should sound like, in English. Start with 'TrackType: SFX' for effects or 'TrackType: Music, VocalType: Instrumental' "
          "for music to be more specific.")
SOURCE = "The recording (WAV, FLAC, OGG, MP3, M4A or a video with sound)."

Prompt = Annotated[str, Form(max_length=MAX_PROMPT, description=PROMPT)]
Source = Annotated[UploadFile, File(description=SOURCE)]


class Region(BaseModel):
    start: float
    end: float


def _options(
    model: Optional[str] = Form(None, description=f"{', '.join(MODELS)}. Default: what STABLE_AUDIO_MODEL says."),
    steps: Optional[int] = Form(None, ge=1, le=50, description=GENERATION_OPTIONS["steps"]["description"]),
    seed: Optional[int] = Form(None, ge=0, le=2**32 - 1, description=GENERATION_OPTIONS["seed"]["description"]),
) -> Options:
    return Options(model=model or None, steps=steps, seed=seed)


Chosen = Annotated[Options, Depends(_options)]


def _answer(result: Result) -> Response:
    meta = quote(json.dumps(result.metadata(), ensure_ascii=False))
    return Response(result.wav_bytes(), media_type="audio/wav", headers={METADATA_HEADER: meta})


async def _read(upload: UploadFile) -> Audio:
    data = await upload.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"The recording is larger than {MAX_UPLOAD_MB} MB.")
    return await run_in_threadpool(load_audio, data)


def create_app(engine: Optional[Engine] = None) -> FastAPI:
    app = FastAPI(title="Stable Audio 3", version=__version__,
                  description="Sound effects and music with Stable Audio 3: from a description, from a recording, new parts in "
                              "a recording, and recordings that go on.")

    def eng() -> Engine:
        return engine or get_engine()

    add_progress(app)
    for error, status in ((ValueError, 400), (BackendError, 503), (BusyError, 409)):
        def handler(_: Request, exc: Exception, status: int = status):
            return JSONResponse({"detail": str(exc)}, status_code=status)

        app.add_exception_handler(error, handler)

    @app.get("/api/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    @app.get("/api/info", tags=["meta"])
    def info():
        """The models with their limits, whether they are downloaded, and the generation options."""
        return {"version": __version__, **eng().info()}

    @app.post("/api/unload", tags=["meta"], responses={409: {"description": "A request is using the models (and wait is false)."}})
    async def unload(wait: bool = Query(False, description="Wait for running requests to finish instead of answering 409.")):
        """Free every loaded model and its VRAM, so another app can use the GPU. Models load again when next used."""
        return await run_in_threadpool(eng().unload, wait)

    @app.post("/api/audio/generate", tags=["audio"], response_class=Response, responses=WAV)
    def generate(
        options: Chosen,
        prompt: Prompt,
        duration: float = Form(5, ge=1, description="Length in seconds. The small models can do 120, medium 380."),
    ):
        """A sound effect or music from a description."""
        return _answer(eng().generate(prompt, duration, options))

    @app.post("/api/audio/transform", tags=["audio"], response_class=Response, responses=WAV)
    async def transform(
        options: Chosen,
        audio: Source,
        prompt: Prompt = "",
        strength: float = Form(0.6, gt=0, le=1, description=(
            "How far to move away from the recording. About 0.4 to 0.5 changes the timbre, 0.6 the style, and 0.9 keeps only the rough shape.")),
    ):
        """Turn a recording into something else, such as beatboxing into drums. It keeps the timing; the length stays the same."""
        source = await _read(audio)
        return _answer(await run_in_threadpool(eng().transform, source, prompt, strength, options))

    @app.post("/api/audio/inpaint", tags=["audio"], response_class=Response, responses=WAV)
    async def inpaint(
        options: Chosen,
        audio: Source,
        prompt: Prompt = "",
        start: Optional[float] = Form(None, ge=0, description="Where the part to make new begins, in seconds."),
        end: Optional[float] = Form(None, gt=0, description="Where it ends."),
        regions: Optional[str] = Form(None, description='Or several parts, as JSON: [{"start": 1, "end": 2.5}, {"start": 6, "end": 7}]'),
    ):
        """Make one or more parts of a recording new, so that they fit in. The rest stays exactly as it is."""
        try:
            parts = TypeAdapter(list[Region]).validate_json(regions) if regions else []
        except ValidationError as e:
            raise ValueError('regions has to be JSON such as [{"start": 1, "end": 2.5}]') from e
        chosen = [(p.start, p.end) for p in parts]
        if start is not None or end is not None:
            chosen.append((start or 0.0, float("inf") if end is None else end))
        source = await _read(audio)
        return _answer(await run_in_threadpool(eng().inpaint, source, chosen, prompt, options))

    @app.post("/api/audio/extend", tags=["audio"], response_class=Response, responses=WAV)
    async def extend(
        options: Chosen,
        audio: Source,
        prompt: Prompt = "",
        seconds: float = Form(10, ge=1, description="How much to add. With the recording, no more than the model can do (120 or 380 s)."),
    ):
        """Let a recording go on for longer. The original stays exactly as it is."""
        source = await _read(audio)
        return _answer(await run_in_threadpool(eng().extend, source, seconds, prompt, options))

    return app
