"""Work that goes on by itself: requests the gateway keeps, sends when it is their turn, and whose answers it keeps too.

Nobody has to stay connected for it. Jobs survive a restart of the gateway: those that waited are still made, and those a
service has in a queue of its own are found there again. A folder per job holds the request until it was sent, the answer,
and ``job.json``.

What is particular to a service, such as how to ask it for its progress, is in ``jobs`` in its service.json (see Rule).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterable, Optional
from urllib.parse import unquote

import httpx
from starlette.exceptions import HTTPException

from .files import media_type
from .hub import QUICK
from .proxy import Proxy, free_results
from .services import Rule, Service, dig

log = logging.getLogger("uvicorn.error")

OVER = ("done", "error", "cancelled")
POLL = 1.0                      # seconds between two questions about how the work is going
STARTS_WITHIN = 600             # seconds that a service gets to start, after a restart of everything
GONE_AFTER = 20                 # questions in a row that a service that isn't running leaves unanswered
MAX_JOBS, MAX_BYTES = 200, 2 * 1024**3  # finished jobs that are kept, and the size of their answers
MAX_ADOPTED = 50
BUSY = (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout)  # the service is there, but takes its time
SUFFIXES = {"audio/wav": ".wav", "audio/x-wav": ".wav", "audio/mpeg": ".mp3", "audio/flac": ".flac", "audio/ogg": ".ogg", "application/zip": ".zip",
            "application/json": ".json", "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "video/mp4": ".mp4", "text/event-stream": ".txt"}


class Failed(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass
class Job:
    id: str
    service: str
    path: str                               # as clients write it, e.g. /api/chatterbox/tts/turbo
    query: str = ""
    headers: list[list[str]] = field(default_factory=list)
    free_gpu: Optional[str] = None          # the headers X-Free-GPU and X-Share-GPU
    share_gpu: Optional[str] = None
    label: str = ""
    text: str = ""
    tag: str = ""
    status: str = "queued"                  # queued, running, done, error, cancelled
    step: int = 0
    total: int = 0
    message: str = ""
    error: Optional[str] = None
    code: int = 0                           # the HTTP status that belongs to the error
    created: float = field(default_factory=time.time)
    started: Optional[float] = None
    finished: Optional[float] = None
    freed: Optional[str] = None             # the services that were unloaded for it
    warning: Optional[str] = None
    sent: bool = False                      # the service has the request
    adopted: bool = False                   # it was started without /api/jobs
    works: list[dict[str, Any]] = field(default_factory=list)  # the service's own jobs for it, as it describes them
    answer: Optional[dict[str, Any]] = None  # type, size and meta of what the service answered

    # Only while it runs
    waits_for: str = ""                     # "line": the jobs before it, "gpu": its turn on the GPU, "start": its service
    cancelling: bool = False
    hidden: bool = False                    # it was removed, and goes once its work has stopped
    task: Optional[asyncio.Task] = None
    news: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def over(self) -> bool:
        return self.status in OVER

    def tell(self) -> None:
        """Wakes everybody who waits for something to happen."""
        self.news.set()
        self.news = asyncio.Event()

    async def until(self, reached: Callable[[], bool]) -> None:
        while not reached():
            await self.news.wait()


STORED = [f.name for f in fields(Job) if f.name not in ("waits_for", "cancelling", "hidden", "task", "news")]


def reason(content: bytes, fallback: str) -> str:
    """What an error answer says, whichever service it comes from."""
    try:
        body = json.loads(content)
    except ValueError:
        return fallback
    body = body if isinstance(body, dict) else {}
    detail = body.get("detail") or body.get("error") or body.get("errors")
    if isinstance(detail, dict) and "message" in detail:
        detail = detail["message"]
    if isinstance(detail, list) and all(isinstance(d, dict) and "msg" in d for d in detail):
        return "\n".join(": ".join(filter(None, [".".join(map(str, d.get("loc", [])[1:])), d["msg"]])) for d in detail)
    return (detail if isinstance(detail, str) else json.dumps(detail)) if detail else fallback


def status_of(work: dict[str, Any]) -> str:
    """Services call it status, those with projects or chats state, which is idle in the end."""
    status = work.get("status") or work.get("state") or "done"
    if status == "idle":
        return "error" if work.get("error") else "done"
    return status if status in OVER else "queued" if status in ("queued", "waiting") else "running"


def _is_json(headers) -> bool:
    return headers.get("content-type", "").split(";")[0].strip() == "application/json"


class Jobs:
    def __init__(self, proxy: Proxy, folder: Path):
        self.proxy, self.hub, self.folder = proxy, proxy.hub, folder
        self.jobs: dict[str, Job] = {}
        self._lanes: dict[str, asyncio.Lock] = {}
        self.paused = False             # everything is about to restart: nothing begins, and it goes on after that
        proxy.jobs = self
        self._load()

    # ------------------------------------------------------------------ keeping

    def _load(self) -> None:
        for file in self.folder.glob("*/job.json"):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                job = Job(**{k: v for k, v in data.items() if k in STORED})
                if job.id == file.parent.name and job.service in self.hub.services:
                    self.jobs[job.id] = job
            except (OSError, ValueError, TypeError) as e:
                log.warning("%s can't be read: %s", file, e)
        for folder in self.folder.glob("*"):
            if folder.name not in self.jobs:  # a request that never arrived completely
                shutil.rmtree(folder, ignore_errors=True)

    async def start(self) -> None:
        """Goes on with the jobs from before a restart."""
        self.paused = False
        for job in sorted(self.jobs.values(), key=lambda j: j.created):
            if job.over or job.task:
                continue
            if job.works or not job.sent:
                job.waits_for = "start"
                self._begin(job)
            else:
                self._finish(job, "error", "AI Studio was restarted while it was working on this. Start it again.", 503)

    async def close(self) -> None:
        """Stops watching. What waits or runs is picked up again by ``start``, and what comes until then, too."""
        self.paused = True
        tasks = [job.task for job in self.jobs.values() if job.task]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)

    def file(self, job: Job, name: str) -> Path:
        return self.folder / job.id / name

    def _save(self, job: Job) -> None:
        try:
            file = self.file(job, "job.json")
            file.parent.mkdir(parents=True, exist_ok=True)
            new = file.with_suffix(".new")
            new.write_text(json.dumps({k: getattr(job, k) for k in STORED}, ensure_ascii=False), encoding="utf-8")
            new.replace(file)
        except OSError as e:
            log.warning("The job %s can't be stored: %s", job.id, e)

    def _forget(self, job: Job) -> None:
        self.jobs.pop(job.id, None)
        shutil.rmtree(self.folder / job.id, ignore_errors=True)

    def _prune(self) -> None:
        for adopted, most in ((False, MAX_JOBS), (True, MAX_ADOPTED)):
            size = 0
            done = sorted((j for j in self.jobs.values() if j.over and j.adopted == adopted), key=lambda j: j.finished or 0, reverse=True)
            for i, job in enumerate(done):
                size += (job.answer or {}).get("size", 0)
                if i >= most or (i and size > MAX_BYTES):
                    self._forget(job)

    # ------------------------------------------------------------------ what clients do

    def new(self, service: Service, own_path: str, **more: Any) -> Job:
        """A job that isn't in the list yet. Its folder is there for the request."""
        # In the order they came, however coarse the clock is.
        created = max([time.time(), *(j.created + 1e-5 for j in self.jobs.values())])
        job = Job(id=uuid.uuid4().hex[:12], service=service.id, path=service.to_public(own_path) or own_path, created=created, **more)
        (self.folder / job.id).mkdir(parents=True)
        return job

    def discard(self, job: Job) -> None:
        shutil.rmtree(self.folder / job.id, ignore_errors=True)

    def add(self, job: Job) -> None:
        self.jobs[job.id] = job
        self._save(job)
        self._begin(job)

    def adopts(self, service: Service, path: str, response: httpx.Response) -> bool:
        """Whether an answer to a request that came without /api/jobs may be about work that goes on."""
        return service.rule(path).adopt and response.is_success and _is_json(response.headers)

    def adopt(self, service: Service, path: str, content: bytes) -> None:
        """Lists the work that a service has begun, if ``content`` is about some."""
        job = Job(id=uuid.uuid4().hex[:12], service=service.id, path=service.to_public(path) or path, sent=True, adopted=True)
        job.works = self._works(service.rule(path), content)
        if job.works and not all(status_of(w) in OVER for w in job.works):
            self.add(job)

    def find(self, ids: Optional[str] = None, service: Optional[str] = None, tag: Optional[str] = None, status: str = "all") -> list[Job]:
        """The newest first. ``status``: one of a job, or all, active or finished."""
        def fits(job: Job) -> bool:
            return (not job.hidden and service in (None, job.service) and tag in (None, job.tag)
                    and (status in ("all", job.status) or status == ("finished" if job.over else "active")))

        return sorted(filter(fits, self.jobs.values()), key=lambda j: j.created, reverse=True)

    async def cancel(self, job: Job) -> None:
        """Stops the work. What a service has begun ends at its next step."""
        if job.over or job.cancelling:
            return
        job.cancelling = True
        service, rule, path = self._about(job)
        if job.works:
            await self._stop(job)
        elif not job.sent or not rule.follow:  # else the answer says what has to be stopped: see _ask
            if job.sent and rule.cancel:
                await self._tell_service(service, rule.fill(rule.cancel, path, job=job.id))
            if job.task:
                job.task.cancel()
                await asyncio.wait({job.task})
            elif not job.over:  # paused
                self._finish(job, "cancelled")

    async def remove(self, jobs: Iterable[Job]) -> int:
        """Takes jobs out of the list, and stops those that aren't finished."""
        jobs = list(jobs)
        for job in jobs:
            job.hidden = True
        for job in sorted(jobs, key=lambda j: j.created, reverse=True):  # so that none begins because the one before it is gone
            await self.cancel(job)
            if job.over:
                self._forget(job)
        return len(jobs)

    # ------------------------------------------------------------------ doing the work

    def _about(self, job: Job) -> tuple[Service, Rule, str]:
        service = self.hub.services[job.service]
        path = service.to_internal(job.path) or job.path
        return service, service.rule(path), path

    def _begin(self, job: Job) -> None:
        if self.paused:
            job.waits_for = "start"
            return
        job.task = asyncio.create_task(self._work(job))
        job.task.add_done_callback(lambda task: self._ended(job, task))

    def _ended(self, job: Job, task: asyncio.Task) -> None:
        """Here, because a task that is cancelled before it began never runs."""
        job.task = None
        e = None if task.cancelled() else task.exception()
        if not job.over:
            if job.cancelling:
                self._finish(job, "cancelled")
            elif task.cancelled():
                return  # the gateway stops; it goes on after the restart
            elif e:
                if not isinstance(e, (Failed, HTTPException)):
                    log.error("The job %s failed", job.id, exc_info=e)
                self._finish(job, "error", str(getattr(e, "detail", None) or e or type(e).__name__), getattr(e, "status", None) or getattr(e, "status_code", 500))
        if job.hidden:
            self._forget(job)

    def _finish(self, job: Job, status: str, error: Optional[str] = None, code: int = 0) -> None:
        job.status, job.error, job.code, job.finished = status, error, code, time.time()
        job.waits_for = ""
        if status == "done":
            job.step = job.total
        self.file(job, "request").unlink(missing_ok=True)
        self._save(job)
        job.tell()
        self._prune()

    async def _work(self, job: Job) -> None:
        service, rule, path = self._about(job)
        if job.waits_for == "start":
            await self._started(service)
        if not job.works:
            alone = service.needs_gpu("POST", path) and not rule.follow and not rule.together
            job.waits_for = "line"
            async with self._lanes.setdefault(service.id, asyncio.Lock()) if alone else nullcontext():
                job.waits_for = "gpu"
                await self._ask(job, service, rule, path)
        if job.works:
            await self._follow(job, service, rule, path)
        elif not job.over:
            self._finish(job, "done")

    async def _started(self, service: Service) -> None:
        """Waits until the service answers: when the whole computer was restarted, the gateway is there before the others."""
        until = time.monotonic() + STARTS_WITHIN
        while time.monotonic() < until:
            try:
                await self.hub.client.get(service.url + service.status.get("path", "/"), timeout=QUICK)
                return
            except BUSY:
                return  # it is there, and busy
            except httpx.HTTPError:
                await asyncio.sleep(POLL)

    async def _ask(self, job: Job, service: Service, rule: Rule, path: str) -> None:
        """Sends the request and keeps the answer."""
        def begin() -> None:
            job.sent, job.waits_for = True, ""
            if not rule.follow:
                job.status, job.started = "running", time.time()
            self._save(job)
            job.tell()

        watcher = asyncio.create_task(self._watch(job, service, rule, path)) if rule.progress else None
        try:
            headers = [(k, v) for k, v in job.headers] + [("x-job-id", job.id)]
            with open(self.file(job, "request"), "rb") as body:
                response, freed = await self.proxy.send(service, "POST", path, job.query, headers, body, job.free_gpu, job.share_gpu, begin)
        finally:
            if watcher:
                watcher.cancel()
        try:
            about = free_results(self.hub.services, freed)
            job.freed, job.warning = about.get("X-GPU-Freed"), about.get("X-GPU-Warning")
            if not response.is_success:
                raise Failed(response.status_code, reason(await response.aread(), f"{service.name} answered with {response.status_code} {response.reason_phrase}"))
            if rule.follow and _is_json(response.headers):
                content = await response.aread()
                if works := self._works(rule, content):
                    job.works = works
                    self._save(job)
                    if job.cancelling:
                        await self._stop(job)
                    return
            await self._receive(job, service, path, response)
        except httpx.HTTPError as e:
            raise Failed(502, f"{service.name} stopped in the middle of its answer") from e
        finally:
            await response.aclose()

    async def _receive(self, job: Job, service: Service, path: str, response: httpx.Response) -> None:
        """Stores the answer while it comes in."""
        meta = response.headers.get("x-tts-metadata")
        try:
            meta = json.loads(meta if meta.startswith("{") else unquote(meta)) if meta else None
        except ValueError:
            meta = None
        kind = response.headers.get("content-type", "").split(";")[0].strip() or "application/octet-stream"
        chunks = response.aiter_bytes()
        keeper = self.proxy.keeper
        if keeper and keeper.wants(service, "POST", path, response.status_code, response.headers):
            chunks = keeper.copy(chunks, service, path, response.headers)
        with open(self.file(job, "result"), "wb") as out:
            job.answer = {"type": kind, "size": 0, "meta": meta}
            job.tell()
            async for chunk in chunks:
                out.write(chunk)
                out.flush()
                job.answer["size"] += len(chunk)
                job.tell()

    async def read(self, job: Job) -> AsyncIterator[bytes]:
        """The answer, also while it is still coming in."""
        with open(self.file(job, "result"), "rb") as file:
            while True:
                news, over = job.news, job.over
                while chunk := file.read(1024 * 1024):
                    yield chunk
                if over:
                    return
                await news.wait()

    async def _watch(self, job: Job, service: Service, rule: Rule, path: str) -> None:
        """Asks how the work is going while the service hasn't answered yet."""
        while True:
            await asyncio.sleep(POLL)
            if not job.sent:
                continue
            try:
                body = (await self.hub.client.get(service.url + rule.fill(rule.progress, path, job=job.id), timeout=QUICK)).raise_for_status().json()
            except (httpx.HTTPError, ValueError):
                continue
            self._note(job, dig(body, rule.step), dig(body, rule.total), dig(body, "message"))

    @staticmethod
    def _note(job: Job, step: Any, total: Any, message: Any) -> None:
        now = (step or 0, total or 0, message or "")
        if now != (job.step, job.total, job.message):
            job.step, job.total, job.message = now
            job.tell()

    # ------------------------------------------------------------------ work that the service has in a queue of its own

    @staticmethod
    def _works(rule: Rule, content: bytes) -> list[dict[str, Any]]:
        """The jobs in an answer. Empty if it isn't about jobs."""
        try:
            body = json.loads(content)
        except ValueError:
            return []
        if rule.at:
            body = dig(body, rule.at)
        found = body["jobs"] if isinstance(body, dict) and isinstance(body.get("jobs"), list) else [body]
        needs = {"id", "status"} if "{id}" in rule.follow else set()
        return found if all(isinstance(w, dict) and needs <= w.keys() and ("status" in w or "state" in w) for w in found) else []

    async def _follow(self, job: Job, service: Service, rule: Rule, path: str) -> None:
        unanswered = 0
        while True:
            for i, work in enumerate(job.works):
                if status_of(work) in OVER and "id" in work:
                    continue
                try:
                    r = await self.hub.client.get(service.url + rule.fill(rule.follow, path, id=work.get("id", ""), job=job.id), timeout=QUICK)
                    if r.status_code == 404:
                        raise Failed(502, self._lost(service))
                    body = r.raise_for_status().json()
                    job.works[i] = (dig(body, rule.at) if rule.at else body) or work
                    unanswered = 0
                except BUSY:
                    pass  # busy, for example with loading a model
                except (httpx.HTTPError, ValueError) as e:
                    unanswered += 1
                    if unanswered >= GONE_AFTER:
                        raise Failed(503, self._lost(service)) from e
            self._sum_up(job)
            if all(status_of(w) in OVER for w in job.works):
                break
            await asyncio.sleep(POLL)
        ended = [status_of(w) for w in job.works]
        problem = next((w.get("error") for w in job.works if status_of(w) == "error"), None)
        content = json.dumps(job.works[0] if len(job.works) == 1 else {"jobs": job.works}, ensure_ascii=False).encode()
        self.file(job, "result").write_bytes(content)
        job.answer = {"type": "application/json", "size": len(content), "meta": None}
        if job.cancelling and "done" not in ended or "cancelled" in ended:
            self._finish(job, "cancelled")
        elif job.cancelling and any("state" in w for w in job.works):  # a project or chat is just idle again
            self._finish(job, "cancelled")
        elif "error" in ended:
            self._finish(job, "error", problem or "It failed", 500)
        else:
            self._finish(job, "done")

    @staticmethod
    def _lost(service: Service) -> str:
        return (f"{service.name} stopped while it was working, and starts again by itself. Most often the computer ran out of memory (RAM): "
                "close other programs, or choose a smaller model.")

    def _sum_up(self, job: Job) -> None:
        states = [status_of(w) for w in job.works]
        busy = next((w for w in job.works if status_of(w) == "running"), None) or next((w for w in job.works if status_of(w) == "queued"), job.works[-1])
        begun = [w["started"] for w in job.works if w.get("started")]
        job.started = min(begun) if begun else job.started or (time.time() if "running" in states else None)
        # Between two of its videos, it is still running.
        job.status = "running" if "running" in states or any(s in OVER for s in states) else "queued"
        progress, message = busy.get("progress") or {}, busy.get("message") or ""
        if len(job.works) > 1:
            finished = sum(s in OVER for s in states)
            self._note(job, finished, len(states), f"{finished} of {len(states)} done" + (f" · {message}" if message else ""))
        else:
            if not message and busy.get("state") not in (None, "idle", "waiting", "running"):
                message = str(busy["state"]).capitalize()  # a character is thinking
            self._note(job, progress.get("step"), progress.get("total"), message)
        job.tell()

    async def _stop(self, job: Job) -> None:
        service, rule, path = self._about(job)
        if rule.cancel:
            for work in job.works:
                if status_of(work) not in OVER:
                    await self._tell_service(service, rule.fill(rule.cancel, path, id=work.get("id", ""), job=job.id))

    async def _tell_service(self, service: Service, what: str) -> None:
        method, _, path = what.partition(" ")
        try:
            await self.hub.client.request(method, service.url + path, timeout=QUICK)
        except httpx.HTTPError as e:
            log.warning("%s could not be told to stop: %s", service.name, e or type(e).__name__)

    # ------------------------------------------------------------------ showing

    def _waiting(self, job: Job) -> tuple[int, str]:
        """The place in the line, and what it waits for."""
        if job.works:
            return next((w["queue_position"] for w in job.works if w.get("queue_position")), 0), job.message or "Queued"
        if job.waits_for == "start":
            return 0, f"Waiting for {self.hub.services[job.service].name} to start"
        if not job.waits_for:
            return 0, ""
        if job.waits_for == "gpu":
            # Those with a queue of their own work on after they have answered.
            busy = {j.service for j in self.jobs.values() if j.status == "running"}
            others = [s.name for s in self.hub.services.values() if s.id != job.service and s.uses_gpu and (self.hub.gate.active[s.id] or s.id in busy)]
            return 0, f"Waiting for {' and '.join(others)} to finish with the GPU" if others else "Waiting for the GPU"
        before = sum(j.service == job.service and not j.over and j.waits_for == "line" and j.created < job.created for j in self.jobs.values())
        return before + 1, "Starts when the jobs before it are done"

    def outputs(self, job: Job) -> list[str]:
        """The addresses of the pictures, videos and sounds that were made."""
        if not job.answer or job.status not in ("done", "cancelled"):
            return []
        if job.works:
            urls = [v.get("url") if isinstance(v, dict) else v for w in job.works for v in [*(w.get("images") or []), *(w.get("videos") or [])]]
            return [u for u in urls if u]
        return [f"/api/jobs/{job.id}/result"] if job.answer["type"].startswith(("audio/", "image/", "video/")) or job.answer["type"] == "application/zip" else []

    def shown(self, job: Job) -> dict[str, Any]:
        position, message = self._waiting(job) if job.status == "queued" else (0, job.message)
        return {
            **{k: getattr(job, k) for k in ("id", "service", "path", "status", "label", "text", "tag")},
            "progress": {"step": job.step, "total": job.total}, "message": "" if job.over else "Stopping…" if job.cancelling else message, "position": position,
            **{k: getattr(job, k) for k in ("error", "created", "started", "finished", "freed", "warning")},
            "jobs": job.works,
            "result": job.answer and {"url": f"/api/jobs/{job.id}/result", **job.answer},
            "outputs": self.outputs(job),
        }

    def name(self, job: Job) -> str:
        """A file name for the answer."""
        what = re.sub(r"[^\w-]+", "-", job.path.rsplit("/", 1)[-1])
        return f"{job.service}-{what}-{job.id}{SUFFIXES.get(job.answer['type'], '')}"

    def safe_type(self, job: Job) -> Optional[str]:
        """The type of the answer, unless browsers would run it as a page."""
        kind = job.answer["type"]
        return kind if kind in SUFFIXES or media_type("x" + SUFFIXES.get(kind, "")) or kind == "text/plain" else None

