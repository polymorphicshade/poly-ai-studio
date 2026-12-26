from __future__ import annotations

from ..config import Settings
from .base import Backend, BackendError, Request


def create_backend(settings: Settings) -> Backend:
    if settings.backend == "mock":
        from .mock import MockBackend

        return MockBackend()
    if settings.backend == "stable-audio":
        from .stable_audio import StableAudioBackend

        return StableAudioBackend(settings)
    raise BackendError(f"Unknown backend {settings.backend!r} (expected 'stable-audio' or 'mock').")


__all__ = ["Backend", "BackendError", "Request", "create_backend"]
