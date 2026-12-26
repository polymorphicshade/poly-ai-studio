"""The features, on top of a backend: checks what was asked for and fills in the defaults of the model."""

from __future__ import annotations

import random
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Optional
from urllib.parse import quote

import numpy as np

from .activity import Activity, uses_models
from .audio import Audio, seconds, to_wav_bytes
from .backends import Backend, Request, Song, create_backend
from .backends.base import SAMPLE_RATE
from .config import Settings
from .models import (GENERATION_OPTIONS, INSTRUMENTAL, KEYS, LANGUAGES, MAIN_GB, MAX_BPM, MAX_CAPTION, MAX_LYRICS, MAX_SECONDS,
                     MIN_BPM, MIN_SECONDS, MODELS, PLANNERS, TIME_SIGNATURES, TRACKS, check_key, get_model)

MAX_LYRICS_HEADER = 24000  # bytes once encoded; a header can't be much longer


@dataclass
class Options:
    model: Optional[str] = None
    steps: Optional[int] = None
    guidance: Optional[float] = None
    shift: Optional[float] = None
    seed: Optional[int] = None


@dataclass
class Result:
    audio: np.ndarray
    request: Request
    song: Song  # with what the planner added
    elapsed: float
    warnings: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def wav_bytes(self) -> bytes:
        return to_wav_bytes(self.audio, SAMPLE_RATE)

    def metadata(self) -> dict[str, Any]:
        r, song = self.request, self.song
        lyrics = song.lyrics
        while len(quote(lyrics)) > MAX_LYRICS_HEADER:
            lyrics = lyrics[:len(lyrics) * 3 // 4].rstrip() + "…"
        return {"mode": r.task, "model": r.model, "prompt": r.song.caption, "lyrics": lyrics,
                **({"caption": song.caption} if song.caption != r.song.caption else {}),
                "language": song.language, "bpm": song.bpm, "key": song.key, "time_signature": song.time_signature,
                "duration": round(len(self.audio) / SAMPLE_RATE, 3), "sample_rate": SAMPLE_RATE, "steps": r.steps,
                "guidance": r.guidance, "shift": r.shift, "seed": r.seed, "planned": r.plan, "elapsed": round(self.elapsed, 3),
                "warnings": self.warnings, **self.details}


class Engine:
    def __init__(self, settings: Optional[Settings] = None, backend: Optional[Backend] = None):
        self.settings = settings or Settings()
        # A typo should show at once.
        get_model(self.settings.model)
        if self.settings.planner not in PLANNERS:
            raise ValueError(f"Unknown planner {self.settings.planner!r}. The planners are {', '.join(PLANNERS)}.")
        self.backend = backend or create_backend(self.settings)
        self.activity = Activity()

    # ------------------------------------------------------------------ about

    def info(self) -> dict[str, Any]:
        return {
            "backend": self.backend.status(),
            "default_model": self.settings.model,
            "models": [{**m.to_dict(), "downloaded": self.backend.downloaded(m.id)} for m in MODELS.values()],
            "main_download_gb": MAIN_GB,
            "languages": LANGUAGES, "tracks": TRACKS, "keys": KEYS, "time_signatures": TIME_SIGNATURES,
            "limits": {"min_seconds": MIN_SECONDS, "max_seconds": MAX_SECONDS, "min_bpm": MIN_BPM, "max_bpm": MAX_BPM,
                       "caption": MAX_CAPTION, "lyrics": MAX_LYRICS},
            "generation_options": GENERATION_OPTIONS,
        }

    def unload(self, wait: bool = False) -> dict[str, Any]:
        """Free every loaded model and its VRAM. While requests are running: ``wait`` for them, or raise ``BusyError``."""
        with self.activity.idle(wait):
            return {"unloaded": self.backend.unload(), "vram": self.backend.vram()}

    # ------------------------------------------------------------------ words

    @uses_models
    def write(self, idea: str, instrumental: bool = False, language: Optional[str] = None) -> dict[str, Any]:
        """A whole song from a short idea: description, lyrics, tempo, key and length."""
        if not idea.strip():
            raise ValueError("Say what the song should be about, or what it should sound like.")
        return self._words(lambda: self.backend.write(idea.strip(), instrumental, None if instrumental else check_language(language)))

    @uses_models
    def improve(self, song: Song) -> dict[str, Any]:
        """A richer description, structured lyrics and the missing details. What was given stays."""
        song = check_song(song)
        if not song.caption and not song.lyrics:
            raise ValueError("Write a description or lyrics first.")
        return self._words(lambda: self.backend.improve(song))

    def _words(self, work) -> dict[str, Any]:
        started = time.perf_counter()
        song = work()
        about = asdict(replace(song, caption=song.caption[:MAX_CAPTION], lyrics=song.lyrics[:MAX_LYRICS]))
        # The planner also knows what the models can't do.
        if song.language not in LANGUAGES:
            about["language"] = None
        if song.time_signature not in TIME_SIGNATURES:
            about["time_signature"] = ""
        if song.bpm is not None and not MIN_BPM <= song.bpm <= MAX_BPM:
            about["bpm"] = None
        if song.seconds is not None:
            about["seconds"] = min(MAX_SECONDS, max(MIN_SECONDS, song.seconds))
        try:
            about["key"] = check_key(song.key) if song.key else ""
        except ValueError:
            about["key"] = ""
        about["duration"] = about.pop("seconds")
        return {**about, "instrumental": song.lyrics.strip().lower() == INSTRUMENTAL.lower(), "elapsed": round(time.perf_counter() - started, 3)}

    # ------------------------------------------------------------------ music

    @uses_models
    def generate(self, song: Song, reference: Optional[Audio] = None, plan: bool = True, options: Options = Options()) -> Result:
        """A song or instrumental piece from a description, lyrics or both."""
        song = check_song(song)
        if not song.caption and not song.lyrics:
            raise ValueError("Describe the music, or write lyrics.")
        if song.seconds is not None and not MIN_SECONDS <= song.seconds <= MAX_SECONDS:
            raise ValueError(f"The length has to be from {MIN_SECONDS} to {MAX_SECONDS} seconds.")
        warnings = []
        if not song.lyrics:
            song = replace(song, lyrics=INSTRUMENTAL)
            warnings.append("Without lyrics, the music is instrumental.")
        if song.seconds is None and not plan:
            song = replace(song, seconds=120.0)
            warnings.append("Without a length or the planner, the music is 2 minutes long.")
        return self._run("generate", song, options, warnings=warnings, plan=plan, reference=reference)

    @uses_models
    def cover(self, source: Audio, song: Song, similarity: float = 1.0, keep_sound: float = 0.0, reference: Optional[Audio] = None,
              options: Options = Options()) -> Result:
        """The same song in another style."""
        if not song.caption.strip():
            raise ValueError("Describe the style of the new version.")
        return self._run("cover", song, options, source=source, similarity=similarity, keep_sound=keep_sound, reference=reference,
                         details={"similarity": similarity, "keep_sound": keep_sound})

    @uses_models
    def repaint(self, source: Audio, start: float, end: Optional[float], song: Song, freedom: float = 0.5, options: Options = Options()) -> Result:
        """Make one part of a recording new. The rest stays."""
        length = seconds(source)
        end = length if end is None else min(end, length)
        if start < 0 or end - start < 1:
            raise ValueError(f"The part from {start:g} to {end:g} s doesn't work: it has to be inside the recording ({length:.1f} s) and at least 1 s long.")
        return self._run("repaint", song, options, source=source, start=start, end=end, freedom=freedom,
                         details={"start": round(start, 3), "end": round(end, 3), "freedom": freedom})

    @uses_models
    def extend(self, source: Audio, more: float, song: Song, options: Options = Options()) -> Result:
        """Go on where a recording ends."""
        length = seconds(source)
        if more < 1:
            raise ValueError("Add at least 1 second.")
        if length + more > MAX_SECONDS:
            raise ValueError(f"The recording ({length:.1f} s) and what is added can be {MAX_SECONDS} seconds together.")
        return self._run("extend", song, options, source=source, start=length, end=length + more, details={"added": round(more, 3)})

    @uses_models
    def extract(self, source: Audio, track: str, options: Options = Options()) -> Result:
        """Take one track, such as the vocals, out of a finished song."""
        return self._run("extract", Song(), options, source=source, tracks=check_tracks([track]), details={"tracks": [track]})

    @uses_models
    def add(self, source: Audio, track: str, song: Song, options: Options = Options()) -> Result:
        """A new track, such as drums, that fits a recording."""
        return self._run("add", song, options, source=source, tracks=check_tracks([track]), details={"tracks": [track]})

    @uses_models
    def complete(self, source: Audio, tracks: list[str], song: Song, options: Options = Options()) -> Result:
        """The arrangement around a single track, such as a voice."""
        song = replace(song, seconds=seconds(source))
        return self._run("complete", song, options, source=source, tracks=check_tracks(tracks), details={"tracks": tracks})

    # ------------------------------------------------------------------ helpers

    def _run(self, task: str, song: Song, options: Options, warnings: Optional[list[str]] = None, details: Optional[dict] = None, **fields: Any) -> Result:
        warnings = list(warnings or [])
        if source := fields.get("source"):
            check_source(source)
        model = self._model(task, options.model)
        steps = model.steps if options.steps is None else options.steps
        if model.turbo and steps > 8:
            steps = 8
            warnings.append(f"{model.label} can only do 8 steps.")
        if model.turbo and options.guidance is not None:
            warnings.append(f"{model.label} has no guidance, so that setting did nothing.")
        request = Request(
            task=task, model=model.id, song=check_song(song), steps=steps, shift=model.shift if options.shift is None else options.shift,
            guidance=1.0 if model.turbo else 7.0 if options.guidance is None else options.guidance,
            seed=random.randrange(2**31) if options.seed is None else options.seed, **fields)
        started = time.perf_counter()
        audio, planned = self.backend.make(request)
        elapsed = time.perf_counter() - started
        if not np.isfinite(audio).all():
            audio = np.nan_to_num(audio)
            warnings.append("Something went wrong in the model: parts of this are missing. Try another seed.")
        return Result(audio, request, planned, elapsed, warnings, details or {})

    def _model(self, task: str, wanted: Optional[str]):
        """The model for a task. Only the base models can do all of them."""
        if wanted:
            model = get_model(wanted)
            if task not in model.tasks:
                raise ValueError(f"{model.label} can't do this. {' and '.join(m.label for m in MODELS.values() if task in m.tasks)} can.")
            return model
        model = get_model(self.settings.model)
        return model if task in model.tasks else MODELS["base"]


def check_source(source: Audio) -> None:
    length = seconds(source)
    if length < 1 or length > MAX_SECONDS:
        raise ValueError(f"The recording is {length:.1f} s long. It has to be from 1 to {MAX_SECONDS} seconds.")
    if not np.abs(source[0]).max() > 1e-4:
        raise ValueError("The recording is silent.")


def check_language(language: Optional[str]) -> Optional[str]:
    if not language:
        return None
    if language not in LANGUAGES:
        raise ValueError(f"Unknown language {language!r}. Use a code such as en, es or ja; GET /api/info lists them.")
    return language


def check_tracks(tracks: list[str]) -> list[str]:
    if not tracks:
        raise ValueError("Choose at least one track.")
    if unknown := [t for t in tracks if t not in TRACKS]:
        raise ValueError(f"Unknown track {unknown[0]!r}. The tracks are {', '.join(TRACKS)}.")
    return tracks


def check_song(song: Song) -> Song:
    caption, lyrics = song.caption.strip(), song.lyrics.strip()
    if len(caption) > MAX_CAPTION:
        raise ValueError(f"The description is {len(caption)} characters long, and only {MAX_CAPTION} are possible.")
    if len(lyrics) > MAX_LYRICS:
        raise ValueError(f"The lyrics are {len(lyrics)} characters long, and only {MAX_LYRICS} are possible.")
    if song.bpm is not None and not MIN_BPM <= song.bpm <= MAX_BPM:
        raise ValueError(f"The tempo has to be from {MIN_BPM} to {MAX_BPM} BPM.")
    if song.time_signature and song.time_signature not in TIME_SIGNATURES:
        raise ValueError(f"Unknown time signature {song.time_signature!r}. Use {', '.join(TIME_SIGNATURES)} (for {', '.join(TIME_SIGNATURES.values())}).")
    return replace(song, caption=caption, lyrics=lyrics, language=check_language(song.language), key=check_key(song.key) if song.key else "")


_engine: Optional[Engine] = None
_engine_lock = threading.Lock()


def get_engine() -> Engine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = Engine()
        return _engine
