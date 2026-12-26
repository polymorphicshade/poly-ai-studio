"""Runtime settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    # "stable-audio" runs the real models; "mock" makes placeholder tones (no GPU, no downloads).
    backend: str = field(default_factory=lambda: os.environ.get("STABLE_AUDIO_BACKEND") or "stable-audio")
    device: str = field(default_factory=lambda: os.environ.get("STABLE_AUDIO_DEVICE") or "auto")  # auto | cuda | cpu
    # The model used when a request doesn't name one: small-sfx, small-music or medium.
    model: str = field(default_factory=lambda: os.environ.get("STABLE_AUDIO_MODEL") or "small-sfx")
    # How many of the three models may be loaded at once (the one used longest ago goes first).
    max_loaded_models: int = field(default_factory=lambda: int(os.environ.get("STABLE_AUDIO_MAX_LOADED_MODELS") or 3))
