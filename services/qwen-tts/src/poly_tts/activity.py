"""Tracks the requests being worked on, so models are only unloaded while nothing is using them."""

from __future__ import annotations

import functools
import logging
import threading
from contextlib import contextmanager
from typing import Iterator

from .backends import BackendError

log = logging.getLogger(__name__.removeprefix("poly_"))


class BusyError(RuntimeError):
    """The models can't be unloaded right now: a request is using them."""


class Activity:
    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._running = 0

    @contextmanager
    def running(self) -> Iterator[None]:
        """Marks a request as running. Calls may nest (a batch of takes, speech translation, ...)."""
        with self._changed:
            self._running += 1
        try:
            yield
        finally:
            with self._changed:
                self._running -= 1
                self._changed.notify_all()

    @contextmanager
    def idle(self, wait: bool) -> Iterator[None]:
        """Holds new requests back while the body runs. If requests are running, ``wait`` until they
        are done, or raise :class:`BusyError`."""
        with self._changed:
            if self._running and not wait:
                raise BusyError("The models are in use. Try again when the current request is done, or use wait=true.")
            self._changed.wait_for(lambda: not self._running)
            yield


def uses_models(method):
    """Decorator for engine methods that run models: counts the call in ``self.activity``, and says so when the GPU is full."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self.activity.running():
            try:
                return method(self, *args, **kwargs)
            except Exception as e:
                if type(e).__name__ != "OutOfMemoryError":  # torch's, which isn't imported here
                    raise
                log.warning("%s ran out of GPU memory: %s", method.__name__, e)
            # Only here is what the failed call held on the GPU gone, along with the exception that led to it.
            self.backend.free_memory()
            raise BackendError("The GPU ran out of memory. Try a shorter text or clip, or free the GPU and try again.")
    return wrapper
