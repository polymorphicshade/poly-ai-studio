"""The features, on top of a backend: checks what was asked for, and puts original and new audio together."""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from .activity import Activity, uses_models
from .audio import Audio, keep_original, to_stereo, to_wav_bytes
from .backends import Backend, Request, create_backend
from .backends.base import SAMPLE_RATE
from .config import Settings
from .models import GENERATION_OPTIONS, MIN_SECONDS, MODELS, get_model


@dataclass
class Options:
    model: Optional[str] = None
    steps: Optional[int] = None
    seed: Optional[int] = None


@dataclass
class Result:
    audio: np.ndarray
    mode: str
    request: Request
    elapsed: float
    warnings: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def wav_bytes(self) -> bytes:
        return to_wav_bytes(self.audio, SAMPLE_RATE)

    def metadata(self) -> dict[str, Any]:
        r = self.request
        return {"mode": self.mode, "model": r.model, "prompt": r.prompt, "duration": round(len(self.audio) / SAMPLE_RATE, 3),
                "sample_rate": SAMPLE_RATE, "steps": r.steps, "seed": r.seed, "elapsed": round(self.elapsed, 3),
                "warnings": self.warnings, **self.details}


class Engine:
    def __init__(self, settings: Optional[Settings] = None, backend: Optional[Backend] = None):
        self.settings = settings or Settings()
        get_model(self.settings.model)  # a typo should show at once
        self.backend = backend or create_backend(self.settings)
        self.activity = Activity()

    # ------------------------------------------------------------------ about

    def info(self) -> dict[str, Any]:
        return {
            "backend": self.backend.status(),
            "default_model": self.settings.model,
            "models": [{**m.to_dict(), **self.backend.access(m.id)} for m in MODELS.values()],
            "min_seconds": MIN_SECONDS,
            "generation_options": GENERATION_OPTIONS,
        }

    def unload(self, wait: bool = False) -> dict[str, Any]:
        """Free every loaded model and its VRAM. While requests are running: ``wait`` for them, or raise ``BusyError``."""
        with self.activity.idle(wait):
            return {"unloaded": self.backend.unload(), "vram": self.backend.vram()}

    # ------------------------------------------------------------------ features

    @uses_models
    def generate(self, prompt: str, seconds: float, options: Options = Options()) -> Result:
        """A sound from a description."""
        if not prompt.strip():
            raise ValueError("Describe the sound first.")
        return self._run("generate", self._request(prompt, seconds, options))

    @uses_models
    def transform(self, source: Audio, prompt: str, strength: float, options: Options = Options()) -> Result:
        """A new version of a recording: it guides the timing and shape, the description says what it becomes."""
        if not 0 < strength <= 1:
            raise ValueError("strength has to be more than 0 and at most 1.")
        request, original = self._with_source(source, prompt, options)
        request.source, request.strength = original, strength
        return self._run("transform", request, strength=strength)

    @uses_models
    def inpaint(self, source: Audio, regions: list[tuple[float, float]], prompt: str, options: Options = Options()) -> Result:
        """Make parts of a recording new, to fit what is around them. The rest stays as it is."""
        request, original = self._with_source(source, prompt, options)
        request.source, request.regions = original, check_regions(regions, request.seconds)
        result = self._run("inpaint", request, regions=[list(r) for r in request.regions])
        result.audio = keep_original(original, result.audio, request.regions, SAMPLE_RATE)
        return result

    @uses_models
    def extend(self, source: Audio, seconds: float, prompt: str, options: Options = Options()) -> Result:
        """Go on where a recording ends."""
        if seconds < MIN_SECONDS:
            raise ValueError(f"Add at least {MIN_SECONDS:g} second.")
        original = to_stereo(source, SAMPLE_RATE)
        length = len(original) / SAMPLE_RATE
        request = self._request(prompt, length + seconds, options, what=f"The recording and what is added ({length + seconds:.1f} s)")
        request.source, request.regions = original, [(length, request.seconds)]
        result = self._run("extend", request, added=round(seconds, 3))
        result.audio = keep_original(original, result.audio, request.regions, SAMPLE_RATE)
        return result

    # ------------------------------------------------------------------ helpers

    def _with_source(self, source: Audio, prompt: str, options: Options) -> tuple[Request, np.ndarray]:
        original = to_stereo(source, SAMPLE_RATE)
        length = len(original) / SAMPLE_RATE
        return self._request(prompt, length, options, what=f"The recording ({length:.1f} s)"), original

    def _request(self, prompt: str, seconds: float, options: Options, what: str = "") -> Request:
        model = get_model(options.model or self.settings.model)
        what = what or f"{seconds:g} s"
        if seconds < MIN_SECONDS:
            raise ValueError(f"{what} is too short: at least {MIN_SECONDS:g} second is needed.")
        if seconds > model.max_seconds:
            longer = [m.label for m in MODELS.values() if m.max_seconds >= seconds]
            raise ValueError(f"{what} is too long for {model.label}, which can do {model.max_seconds} seconds."
                             + (f" {longer[0]} can do it." if longer else ""))
        steps = GENERATION_OPTIONS["steps"]
        count = steps["default"] if options.steps is None else options.steps
        if not steps["min"] <= count <= steps["max"]:
            raise ValueError(f"steps has to be from {steps['min']} to {steps['max']}.")
        seed = random.randrange(2**31) if options.seed is None else options.seed
        return Request(model=model.id, prompt=prompt.strip(), seconds=seconds, seed=seed, steps=count)

    def _run(self, mode: str, request: Request, **details: Any) -> Result:
        started = time.perf_counter()
        audio = self.backend.generate(request)
        result = Result(audio, mode, request, time.perf_counter() - started, details=details)
        if not np.isfinite(audio).all():
            result.audio = np.nan_to_num(audio)
            result.warnings.append("Something went wrong in the model: parts of this sound are missing. Try another seed.")
        return result


def check_regions(regions: list[tuple[float, float]], seconds: float) -> list[tuple[float, float]]:
    """Sorted, inside the recording, and joined where they overlap."""
    if not regions:
        raise ValueError("Say which part to make new: at least one region with a start and an end.")
    joined: list[tuple[float, float]] = []
    for start, end in sorted(regions):
        end = min(end, seconds)
        if start < 0 or end - start < 0.1:
            raise ValueError(f"The region from {start:g} to {end:g} s doesn't work: it has to be inside the recording "
                             f"({seconds:.1f} s) and at least 0.1 s long.")
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


_engine: Optional[Engine] = None
_engine_lock = threading.Lock()


def get_engine() -> Engine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = Engine()
        return _engine
