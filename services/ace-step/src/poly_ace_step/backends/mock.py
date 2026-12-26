"""Mock backend: placeholder tones and lyrics. No GPU, downloads or torch needed. For tests and work on the web UI."""

from __future__ import annotations

import hashlib
from dataclasses import replace

import numpy as np

from ..audio import seconds
from ..models import INSTRUMENTAL
from ..progress import report
from .base import SAMPLE_RATE, Backend, Request, Song


class MockBackend(Backend):
    name = "mock"

    def __init__(self) -> None:
        self.calls: list = []  # inspected by tests
        self.loaded: dict[str, None] = {}

    def make(self, request: Request):
        self.loaded[request.model] = None
        self.calls.append(request)
        for step in range(request.steps):
            report(step, request.steps, "Making the music")
        song = request.song
        if request.plan:
            self.loaded["planner"] = None
            song = replace(song, bpm=song.bpm or 120, key=song.key or "C major", time_signature=song.time_signature or "4", seconds=song.seconds or 30)
        length = request.end if request.task == "extend" else seconds(request.source) if request.source else song.seconds or 30
        digest = hashlib.md5(f"{song.caption}|{song.lyrics}|{request.seed}".encode()).digest()
        t = np.arange(round(length * SAMPLE_RATE), dtype=np.float32) / SAMPLE_RATE
        note = 110 * 2 ** (np.array([0, 4, 7, 12, 7, 4])[(t * 4).astype(int) % 6] / 12) * (1 + digest[0] / 255)
        tone = 0.2 * np.sin(2 * np.pi * np.cumsum(note) / SAMPLE_RATE) * (1 - (t * 4) % 1 * 0.8)
        return np.stack([tone, tone], axis=1).astype(np.float32), song

    def write(self, idea, instrumental, language):
        self.loaded["planner"] = None
        self.calls.append(("write", idea, instrumental, language))
        lyrics = INSTRUMENTAL if instrumental else "[Verse]\nA placeholder sings a line\n\n[Chorus]\nOf no real song at all"
        return Song(f"{idea}, warm production", lyrics, None if instrumental else language or "en", 96, "A minor", "4", 60)

    def improve(self, song):
        self.loaded["planner"] = None
        self.calls.append(("improve", song))
        return replace(song, caption=f"{song.caption}, rich and detailed", bpm=song.bpm or 100, key=song.key or "G major", time_signature=song.time_signature or "4")

    def unload(self):
        names = list(self.loaded)
        self.loaded.clear()
        return names

    def status(self):
        return {"backend": self.name, "loaded": list(self.loaded), "note": "placeholder tones, not music"}
