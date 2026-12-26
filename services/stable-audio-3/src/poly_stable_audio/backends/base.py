"""Backend interface: the thin layer that actually runs a model."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

SAMPLE_RATE = 44100


@dataclass
class Request:
    model: str
    prompt: str
    seconds: float
    seed: int
    steps: int
    source: Optional[np.ndarray] = None  # [samples, 2] at SAMPLE_RATE
    # With a source, one of these two: change all of it this much (0-1), or make only these parts new (seconds).
    strength: Optional[float] = None
    regions: list[tuple[float, float]] = field(default_factory=list)


class BackendError(RuntimeError):
    """The backend could not run (missing dependencies, model load failure, ...)."""


class Backend(ABC):
    name: str = "base"

    @abstractmethod
    def generate(self, request: Request) -> np.ndarray:
        """The sound: float32 [samples, 2] at SAMPLE_RATE, ``request.seconds`` long."""

    def access(self, model_id: str) -> dict[str, Any]:
        """Whether a model is on disk, and whether there is a token to download it with."""
        return {"downloaded": True, "token": True}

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
