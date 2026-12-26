"""How the running requests are going, and stopping them.

A request that comes with a header X-Job-Id, as those of AI Studio's jobs do, can be followed under that id: GET /api/progress/<id>
says how far it is, and DELETE stops it at its next step. The code that does the work calls ``report`` and ``watching``; without
such a header, they do nothing.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterator, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

HEADER = b"x-job-id"
KEPT = 100  # ids that were stopped before their request came


class Cancelled(Exception):
    """Somebody stopped this request."""


class Progress:
    def __init__(self) -> None:
        self.step, self.total, self.message = 0, 0, ""
        self.cancelled = False
        self.parts: list[tuple[int, int, str]] = []

    def check(self) -> None:
        if self.cancelled:
            raise Cancelled("This was cancelled.")

    def report(self, step: int = 0, total: int = 0, message: str = "") -> None:
        """``step`` of ``total`` is done; 0: nobody knows how much there is."""
        self.check()
        step, total = (min(step, total), total) if total else (0, 1)
        for index, count, _ in reversed(self.parts):
            step, total = index * total + step, count * total
        self.step, self.total = (step, total) if total > 1 else (0, 0)
        self.message = " · ".join(filter(None, [*(label for _, _, label in self.parts), message]))

    def about(self) -> dict[str, Any]:
        return {"step": self.step, "total": self.total, "message": self.message}


_current: ContextVar[Optional[Progress]] = ContextVar("progress", default=None)


def current() -> Progress:
    """That of the request this thread works on."""
    return _current.get() or Progress()


def report(step: int = 0, total: int = 0, message: str = "") -> None:
    """Says how far the request is. Raises Cancelled if it was stopped."""
    current().report(step, total, message)


@contextmanager
def part(index: int, count: int, label: str = "") -> Iterator[None]:
    """What is reported inside is about one of ``count`` parts of the work, which are about the same size."""
    progress = current()
    progress.parts.append((index, count, label))
    try:
        progress.report()
        yield
    finally:
        progress.parts.pop()


@contextmanager
def watching(owner: Any, path: str = "", each: Callable[[Progress], None] = lambda progress: None) -> Iterator[None]:
    """Checks at every step of a torch module whether the request was stopped, which ends the work there. ``path``: where ``owner``
    has the module, e.g. "model.decoder". ``each`` is called with the progress before each step, in whichever thread it runs."""
    progress = current()
    progress.check()
    for name in filter(None, path.split(".")):
        owner = getattr(owner, name, None)

    def step(*_: Any) -> None:
        progress.check()
        each(progress)

    hook = owner.register_forward_pre_hook(step) if hasattr(owner, "register_forward_pre_hook") else None
    try:
        yield
    finally:
        if hook:
            hook.remove()


class Followed:
    """The middleware that knows the requests with an id."""

    def __init__(self, app: Any, running: dict[str, Progress], stopped: OrderedDict[str, None], lock: threading.Lock):
        self.app, self.running, self.stopped, self.lock = app, running, stopped, lock

    async def __call__(self, scope, receive, send) -> None:
        job = dict(scope["headers"]).get(HEADER, b"").decode("latin-1") if scope["type"] == "http" and scope["method"] == "POST" else ""
        if not job:
            return await self.app(scope, receive, send)
        progress = Progress()
        with self.lock:
            self.running[job] = progress
            progress.cancelled = job in self.stopped
        token = _current.set(progress)
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(token)
            with self.lock:
                self.running.pop(job, None)


def add_progress(app: FastAPI) -> None:
    running: dict[str, Progress] = {}
    stopped: OrderedDict[str, None] = OrderedDict()
    lock = threading.Lock()
    app.add_middleware(Followed, running=running, stopped=stopped, lock=lock)

    @app.exception_handler(Cancelled)
    def cancelled(_: Request, exc: Cancelled):
        return JSONResponse({"detail": str(exc)}, status_code=499)

    # Not in the documentation: clients ask AI Studio's /api/jobs.
    @app.get("/api/progress/{job}", include_in_schema=False)
    async def progress(job: str):
        if job not in running:
            raise HTTPException(404, "Nothing with this id is running.")
        return running[job].about()

    @app.delete("/api/progress/{job}", include_in_schema=False)
    async def stop(job: str):
        with lock:
            stopped[job] = None  # it may be on its way
            while len(stopped) > KEPT:
                stopped.popitem(last=False)
            if job in running:
                running[job].cancelled = True
        return {"running": job in running}
