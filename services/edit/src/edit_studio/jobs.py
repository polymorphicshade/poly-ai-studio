"""Work that takes a while. Changes take turns, because there is only one GPU, and so do finished videos, on the processor."""

from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from .ffmpeg import Stopped

log = logging.getLogger("uvicorn.error")
SELF = "/api/edit"  # where clients reach this service, for links in the answers
OVER = ("done", "error", "cancelled")
HISTORY = 100


@dataclass(frozen=True)
class Hooks:
    """What the work can tell while it goes on, and what stops it."""
    progress: Callable[[int, int], None] = lambda step, total: None
    status: Callable[[str], None] = lambda message: None
    preview: Callable[[bytes], None] = lambda png: None
    stopped: Callable[[], bool] = lambda: False

    def check(self) -> None:
        if self.stopped():
            raise Stopped


@dataclass
class Job:
    id: str
    kind: str                   # change, export or unload
    project: str = ""
    params: dict = field(default_factory=dict)
    run: Callable[[Hooks], str | None] | None = field(default=None, repr=False)
    status: str = "queued"
    step: int = 0
    total: int = 0
    message: str = ""
    error: str | None = None
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    result: str | None = None   # the id of the changed clip or the finished video
    preview: bytes | None = field(default=None, repr=False)
    previews: int = 0
    stop: bool = False
    over: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict:
        url = f"{SELF}/projects/{self.project}/{'media' if self.kind == 'change' else 'exports'}/{self.result}"
        return {name: getattr(self, name) for name in ("id", "kind", "project", "params", "status", "message", "error", "created", "started", "finished", "result")} | {
            "progress": {"step": self.step, "total": self.total},
            "videos": [{"url": url}] if self.result else [],
            # The number changes with every picture, so that browsers load it again.
            "preview": f"{SELF}/jobs/{self.id}/preview?n={self.previews}" if self.preview else None,
        }


class Jobs:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._queues: dict[str, queue.Queue[Job]] = {}
        for lane in ("gpu", "cpu"):
            self._queues[lane] = queue.Queue()
            threading.Thread(target=self._loop, args=(self._queues[lane],), name=f"edit-{lane}", daemon=True).start()

    def submit(self, lane: str, kind: str, run: Callable[[Hooks], str | None], project: str = "", params: dict | None = None) -> Job:
        """``run`` returns the id of what it has made."""
        job = Job(uuid.uuid4().hex[:12], kind, project, params or {}, run, message="Waiting for the one before it" if self._queues[lane].qsize() else "")
        with self._lock:
            self.jobs[job.id] = job
            for old in sorted((j for j in self.jobs.values() if j.status in OVER), key=lambda j: j.created)[: max(0, len(self.jobs) - HISTORY)]:
                del self.jobs[old.id]
        self._queues[lane].put(job)
        return job

    def list(self, project: str | None = None) -> list[Job]:
        with self._lock:
            return sorted((j for j in self.jobs.values() if j.kind != "unload" and project in (None, j.project)), key=lambda j: j.created, reverse=True)

    def changing(self) -> bool:
        with self._lock:
            return any(j.kind == "change" and j.status not in OVER for j in self.jobs.values())

    def cancel(self, job: Job) -> None:
        with self._lock:
            job.stop = True
            if job.status == "queued":
                self._finish(job, "cancelled")

    def remove(self, job: Job) -> None:
        """Out of the list. What it has made stays."""
        with self._lock:
            self.jobs.pop(job.id, None)

    @staticmethod
    def _finish(job: Job, status: str, error: str | None = None) -> None:
        job.status, job.error, job.finished = status, error, time.time()
        job.message = {"done": "Done", "error": "Failed", "cancelled": "Cancelled"}[status]
        job.run = job.preview = None
        job.over.set()

    def _loop(self, waiting: queue.Queue[Job]) -> None:
        while True:
            self._work(waiting.get())

    def _work(self, job: Job) -> None:
        with self._lock:
            run = job.run
            if job.status != "queued" or run is None:
                return
            job.status, job.started, job.message = "running", time.time(), ""

        def progress(step: int, total: int) -> None:
            job.step, job.total = step, total

        def status(message: str) -> None:
            log.info("%s %s: %s", job.kind, job.id, message)
            job.message = message

        def preview(png: bytes) -> None:
            job.preview, job.previews = png, job.previews + 1

        try:
            job.result = run(Hooks(progress, status, preview, lambda: job.stop))
            self._finish(job, "done")
        except Stopped:
            self._finish(job, "cancelled")
        except Exception as e:  # shown to whoever asked for it
            log.error("%s %s failed", job.kind, job.id, exc_info=e)
            self._finish(job, "error", str(e) if isinstance(e, (ValueError, RuntimeError, LookupError)) and str(e) else f"{type(e).__name__}: {e}")
