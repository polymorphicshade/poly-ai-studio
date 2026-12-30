"""One job at a time, in the order they came: there is only one GPU."""

from __future__ import annotations

import json
import logging
import os
import queue
import shutil
import tempfile
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .engine import Hooks, Result, Stopped

log = logging.getLogger(__name__)

OVER = ("done", "error", "cancelled")
# Where clients reach this API: the links in the answers start with it. AI Studio's gateway serves it at /api/wan.
API_BASE_URL = os.environ.get("API_BASE_URL", "/api").rstrip("/")
# What else can be in a video's folder: its skeleton, what it was before its face was made again, and its frames without any loss.
EXTRAS = {"pose": "mp4", "before": "mp4", "frames": "mkv"}
# These end up in job.json, which describes a video also after a restart.
KEPT = ("id", "kind", "created", "started", "finished", "seed", "prompt", "variant", "info", "params")


@dataclass
class Job:
    id: str
    kind: str
    folder: Path
    params: dict = field(default_factory=dict)
    prompt: str | None = None
    run: Callable[[Hooks], Result | None] | None = field(default=None, repr=False)
    uploads: Path | None = None  # deleted when it is over
    status: str = "queued"
    step: int = 0
    total: int = 0
    message: str = ""
    error: str | None = None
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    seed: int | None = None
    variant: str | None = None
    info: dict = field(default_factory=dict)
    video: Path | None = None
    extras: dict[str, Path] = field(default_factory=dict)
    stop: bool = False
    preview: bytes | None = field(default=None, repr=False)
    previews: int = 0
    over: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict:
        base = f"{API_BASE_URL}/jobs/{self.id}"
        there = self.video is not None and self.video.is_file()  # it can be deleted in the file manager
        return {name: getattr(self, name) for name in KEPT} | {
            "status": self.status,
            "progress": {"step": self.step, "total": self.total},
            "message": self.message,
            "error": self.error,
            "videos": [{"url": f"{base}/videos/0", "final": True}] if there else [],
            "extras": {name: f"{base}/extras/{name}" for name, file in self.extras.items() if file.is_file()},
            # The number changes with every picture, so that browsers load it again.
            "preview": f"{base}/preview?n={self.previews}" if self.preview else None,
        }


class JobManager:
    def __init__(self, outputs: Path, history: int = 200):
        self.outputs = Path(outputs)
        self.outputs.mkdir(parents=True, exist_ok=True)
        self.history = history
        # Uploads, and videos that are only to be looked at. Gone after a restart.
        self.scratch = tempfile.TemporaryDirectory(prefix="wan-", ignore_cleanup_errors=True)
        self.jobs: dict[str, Job] = {}
        self._queue: queue.Queue[Job] = queue.Queue()
        self._lock = threading.Lock()
        self._restore()
        threading.Thread(target=self._loop, name="wan-worker", daemon=True).start()

    def folder(self) -> Path:
        return Path(tempfile.mkdtemp(dir=self.scratch.name))

    def _restore(self) -> None:
        """The videos made before the last restart."""
        files = sorted(self.outputs.glob("*/job.json"), key=lambda p: p.stat().st_mtime, reverse=True)[: self.history // 2]
        for file in files:
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                video = next((v for name in ("video.mp4", "video.webm") if (v := file.parent / name).is_file()), None)
                if data["id"] != file.parent.name or video is None:
                    continue
                job = Job(folder=file.parent, status="done", message="Done", video=video, **{k: data[k] for k in KEPT})
                job.extras = {name: extra for name, end in EXTRAS.items() if (extra := file.parent / f".{name}.{end}").is_file()}
                job.over.set()
                self.jobs[job.id] = job
            except (ValueError, KeyError, TypeError, OSError) as e:
                log.warning("%s can't be read: %s", file, e)

    def submit(self, kind: str, run: Callable[[Hooks], Result | None], params: dict | None = None, prompt: str | None = None, uploads: Path | None = None, keep: bool = False) -> Job:
        """``keep``: the result is an output. Otherwise it goes when the service stops."""
        job_id = uuid.uuid4().hex[:12]
        folder = self.outputs / job_id if keep else Path(self.scratch.name) / job_id
        job = Job(job_id, kind, folder, params or {}, prompt, run, uploads)
        with self._lock:
            self.jobs[job.id] = job
            over = sorted((j for j in self.jobs.values() if j.status in OVER), key=lambda j: j.created)
            for old in over[: max(0, len(self.jobs) - self.history)]:
                self._forget(old)
        self._queue.put(job)
        return job

    def _forget(self, job: Job) -> None:
        self.jobs.pop(job.id, None)
        if job.folder.parent != self.outputs:
            shutil.rmtree(job.folder, ignore_errors=True)

    def list(self) -> list[Job]:
        return sorted(list(self.jobs.values()), key=lambda j: j.created, reverse=True)

    def position(self, job: Job) -> int:
        waiting = sorted((j.created, j.id) for j in list(self.jobs.values()) if j.status == "queued")
        return waiting.index((job.created, job.id)) + 1 if (job.created, job.id) in waiting else 0

    def cancel(self, job: Job) -> None:
        with self._lock:
            job.stop = True
            if job.status == "queued":
                self._finish(job, "cancelled")

    def remove(self, job: Job) -> None:
        """Takes a finished job out of the list. The video stays in the outputs."""
        if job.status in OVER:
            with self._lock:
                self._forget(job)
            try:  # or it would be back after a restart
                (job.folder / "job.json").replace(job.folder / "video.json")
            except OSError:
                pass

    def _finish(self, job: Job, status: str, error: str | None = None) -> None:
        job.status, job.error, job.finished = status, error, time.time()
        job.message = {"done": "Done", "error": "Failed", "cancelled": "Cancelled"}[status]
        job.run = job.preview = None
        if job.uploads:
            shutil.rmtree(job.uploads, ignore_errors=True)
        job.over.set()

    def _loop(self) -> None:
        while True:
            self._work(self._queue.get())

    def _work(self, job: Job) -> None:
        with self._lock:
            run = job.run
            if job.status != "queued" or run is None:
                return
            job.status, job.started = "running", time.time()

        def progress(step: int, total: int) -> None:
            job.step, job.total = step, total

        def status(message: str) -> None:
            if message != job.message:
                log.info("%s: %s", job.id, message)
            job.message = message

        def preview(png: bytes) -> None:
            job.preview = png
            job.previews += 1

        try:
            job.folder.mkdir(parents=True, exist_ok=True)
            result = run(Hooks(job.folder, progress, status, preview, lambda: job.stop))
            if result is not None:
                job.video, job.seed, job.variant, job.info, job.extras = result.video, result.seed, result.variant, result.info, result.extras
                job.finished = time.time()
                (job.folder / "job.json").write_text(json.dumps({name: getattr(job, name) for name in KEPT}, ensure_ascii=False, indent=1), encoding="utf-8")
            else:
                shutil.rmtree(job.folder, ignore_errors=True)
            self._finish(job, "done")
        except Stopped:
            shutil.rmtree(job.folder, ignore_errors=True)
            self._finish(job, "cancelled")
        except Exception as e:  # shown to whoever asked for it
            log.error("Job %s failed:\n%s", job.id, traceback.format_exc())
            shutil.rmtree(job.folder, ignore_errors=True)
            self._finish(job, "error", str(e) if isinstance(e, (ValueError, RuntimeError)) and str(e) else f"{type(e).__name__}: {e}")
