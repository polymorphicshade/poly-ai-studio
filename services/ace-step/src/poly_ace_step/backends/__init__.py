from __future__ import annotations

from ..config import Settings
from .base import Backend, BackendError, OutOfMemoryError, Request, Song


def create_backend(settings: Settings) -> Backend:
    if settings.backend == "mock":
        from .mock import MockBackend

        return MockBackend()
    if settings.backend == "ace-step":
        from .ace_step import AceStepBackend

        return AceStepBackend(settings)
    raise BackendError(f"Unknown backend {settings.backend!r} (expected 'ace-step' or 'mock').")


__all__ = ["Backend", "BackendError", "OutOfMemoryError", "Request", "Song", "create_backend"]
