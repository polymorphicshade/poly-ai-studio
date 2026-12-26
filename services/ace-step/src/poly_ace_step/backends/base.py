"""Backend interface: the thin layer that actually runs the models."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from ..audio import Audio

SAMPLE_RATE = 48000


@dataclass
class Song:
    """What a song is about: as someone wrote it, or as the planner filled it in."""

    caption: str = ""
    lyrics: str = ""
    language: Optional[str] = None  # None: whatever the lyrics are in
    bpm: Optional[int] = None
    key: str = ""
    time_signature: str = ""
    seconds: Optional[float] = None  # None: as long as the planner thinks it should be


@dataclass
class Request:
    task: str  # generate, cover, repaint, extend, extract, add or complete
    model: str
    song: Song
    seed: int
    steps: int
    guidance: float
    shift: float
    plan: bool = False  # let the language model plan the song first
    source: Optional[Audio] = None
    reference: Optional[Audio] = None  # for the overall sound
    # cover: how closely to follow the melody and structure, and how much of the sound itself to keep (0-1)
    similarity: float = 1.0
    keep_sound: float = 0.0
    # repaint and extend: the part to make new, in seconds, and how free to be with it (0-1)
    start: float = 0.0
    end: float = 0.0
    freedom: float = 0.5
    tracks: list[str] = field(default_factory=list)


class BackendError(RuntimeError):
    """The backend could not run (missing dependencies, model load failure, ...)."""


class OutOfMemoryError(RuntimeError):
    """The GPU is full. ACE-Step only says so in a text. (activity.py knows this name, which torch uses too.)"""


class Backend(ABC):
    name: str = "base"

    @abstractmethod
    def make(self, request: Request) -> tuple[np.ndarray, Song]:
        """The music, float32 [samples, 2] at SAMPLE_RATE, and the song as the planner filled it in."""

    @abstractmethod
    def write(self, idea: str, instrumental: bool, language: Optional[str]) -> Song:
        """A song from a short idea: description, lyrics, tempo, key and length."""

    @abstractmethod
    def improve(self, song: Song) -> Song:
        """The same song with a richer description, structured lyrics and the missing details."""

    def downloaded(self, model_id: str) -> bool:
        return True

    def unload(self) -> list[str]:
        """Free every loaded model and its VRAM; returns their names. They load again when next used."""
        return []

    def free_memory(self) -> None:
        """Give memory that no model uses any more back to the GPU."""

    def vram(self) -> Optional[dict[str, float]]:
        """Free and total memory of the GPU in GB, counting every process on it (None: no GPU in use)."""
        return None

    def status(self) -> dict[str, Any]:
        return {"backend": self.name, "loaded": []}
