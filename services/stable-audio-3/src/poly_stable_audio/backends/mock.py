"""Mock backend: placeholder tones. No GPU, downloads or torch needed. For tests and work on the web UI."""

from __future__ import annotations

import hashlib

import numpy as np

from ..progress import report
from .base import SAMPLE_RATE, Backend, Request


class MockBackend(Backend):
    name = "mock"

    def __init__(self) -> None:
        self.calls: list[Request] = []  # inspected by tests
        self.loaded: dict[str, None] = {}

    def generate(self, request: Request) -> np.ndarray:
        self.loaded[request.model] = None
        self.calls.append(request)
        for step in range(request.steps):
            report(step, request.steps, "Making the sound")
        digest = hashlib.md5(f"{request.prompt}|{request.seed}".encode()).digest()
        t = np.arange(round(request.seconds * SAMPLE_RATE), dtype=np.float32) / SAMPLE_RATE
        tone = 0.2 * np.sin(2 * np.pi * (110 + 2 * digest[0]) * t) * (0.6 + 0.4 * np.sin(2 * np.pi * (1 + digest[1] / 64) * t))
        return np.stack([tone, tone], axis=1).astype(np.float32)

    def unload(self) -> list[str]:
        names = list(self.loaded)
        self.loaded.clear()
        return names

    def status(self):
        return {"backend": self.name, "loaded": list(self.loaded), "note": "placeholder tones, not real sounds"}
