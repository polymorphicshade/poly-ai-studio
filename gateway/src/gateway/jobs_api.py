"""The API of the jobs: /api/jobs."""

from __future__ import annotations

import json
import time
from typing import Literal, Optional
from urllib.parse import quote, unquote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.requests import ClientDisconnect

from .jobs import Job, Jobs
from .proxy import NOT_FORWARDED, ClientGone, query_of, raw_path, while_connected

PREFIX = "/api/jobs"
SECRET = {"authorization", "x-api-key"}  # not stored; the services don't need them
MAX_LABEL, MAX_TEXT = 300, 2000
Status = Literal["all", "active", "finished", "queued", "running", "done", "error", "cancelled"]
SERVICE = Query(None, description="Only this service's")
TAG = Query(None, description="Only those started with this `X-Job-Tag`")
WAIT = Query(False, description="Answer once it is finished, instead of now")

START = """Sends any `POST` request of a service as a job. Put `jobs/` into its address and leave the rest as it is: `POST /api/chatterbox/tts/turbo`
becomes `POST /api/jobs/chatterbox/tts/turbo`, with the same body.

The answer comes at once and describes the job. It waits in line, is done and is kept, whether you stay connected or not, and also when AI
Studio is restarted while it waits. Ask `GET /api/jobs/{id}` how it is going. `result.url` has what the service answered, and `outputs` the
addresses of the pictures, videos and sounds.

Optional headers: `X-Job-Label` and `X-Job-Text` are shown in the lists, and `X-Job-Tag` finds your jobs again. Percent-encode what isn't plain
ASCII. `X-Free-GPU` works as always."""


def add_job_routes(app: FastAPI, jobs: Jobs) -> None:
    def find(job_id: str) -> Job:
        job = jobs.jobs.get(job_id)
        if job is None or job.hidden:
            raise HTTPException(404, "No such job. Finished ones are only kept for a while")
        return job

    @app.get(PREFIX, tags=["Jobs"], summary="The jobs, newest first")
    async def list_jobs(service: Optional[str] = SERVICE, tag: Optional[str] = TAG, status: Status = Query("all", description="`active` ones wait or run"),
                        limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
        """`time` is the server's clock, to compare with `started`. Requests that begin long work without `/api/jobs`, such as
        `POST /api/qwen-image/generate`, are listed too."""
        found = jobs.find(service=service, tag=tag, status=status)
        return {"time": time.time(), "total": len(found), "jobs": [jobs.shown(j) for j in found[offset:offset + limit]]}

    @app.delete(PREFIX, tags=["Jobs"], summary="Remove finished jobs from the list, or cancel those that wait")
    async def remove_jobs(request: Request, service: Optional[str] = SERVICE, tag: Optional[str] = TAG,
                          status: Status = Query("finished", description="`queued` takes back those that wait, `all` also stops those that run")):
        """The files they made stay in the outputs."""
        if unknown := set(request.query_params) - {"service", "tag", "status"}:  # a misspelled filter must not remove everything
            raise HTTPException(422, f"Unknown filter: {', '.join(sorted(unknown))}. Nothing was removed")
        return {"removed": await jobs.remove(jobs.find(service=service, tag=tag, status=status))}

    @app.get(PREFIX + "/{job_id}", tags=["Jobs"], summary="How a job is going")
    async def get_job(job_id: str, request: Request, wait: bool = WAIT):
        """`status` is `queued`, `running`, `done`, `error` or `cancelled`. `progress` counts steps; `total` is 0 while nobody knows how many there will be.
        `message` says what is being done or waited for. `jobs` has the service's own description of the work, if it has any, with previews and seeds."""
        job = find(job_id)
        if wait:
            try:
                await while_connected(request, job.until(lambda: job.over))
            except ClientGone:
                return Response(status_code=499)
        return jobs.shown(job)

    @app.post(PREFIX + "/{job_id}/cancel", tags=["Jobs"], summary="Cancel a job")
    async def cancel_job(job_id: str):
        """It stays in the list. One that runs stops at its next step, so its `status` may take a moment to change. Does nothing to a finished one."""
        job = find(job_id)
        await jobs.cancel(job)
        return jobs.shown(job)

    @app.delete(PREFIX + "/{job_id}", tags=["Jobs"], status_code=204, summary="Remove a job from the list, and cancel it if it isn't finished")
    async def remove_job(job_id: str):
        """The files it made stay in the outputs."""
        await jobs.remove([find(job_id)])

    @app.get(PREFIX + "/{job_id}/result", tags=["Jobs"], summary="What the service answered", response_class=Response)
    async def result(job_id: str, request: Request, wait: bool = Query(False, description="Wait for the answer instead of a 409. One that comes bit by bit is passed on as it comes"),
                     download: bool = Query(False, description="Save it instead of showing it")):
        """The same as without a job, with its headers: the audio, or JSON. An error comes with the status and the reason that the service gave."""
        job = find(job_id)
        if wait:
            try:
                await while_connected(request, job.until(lambda: job.answer is not None or job.over))
            except ClientGone:
                return Response(status_code=499)
        if job.status in ("error", "cancelled") and not job.answer:
            raise HTTPException(job.code or 410, job.error or "This job was cancelled")
        if not job.answer:
            raise HTTPException(409, "This job isn't finished yet")
        kind = jobs.safe_type(job)
        headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache"}
        if job.answer["meta"]:
            headers["X-TTS-Metadata"] = quote(json.dumps(job.answer["meta"], ensure_ascii=False))
        headers |= {name: value for name, value in (("X-GPU-Freed", job.freed), ("X-GPU-Warning", job.warning)) if value}
        if not job.over:
            return StreamingResponse(jobs.read(job), media_type=kind or "application/octet-stream", headers=headers | {"X-Accel-Buffering": "no"})
        file = jobs.file(job, "result")
        if not file.is_file():
            raise HTTPException(404, "The result is gone")
        return FileResponse(file, media_type=kind or "application/octet-stream", filename=jobs.name(job), headers=headers,
                            content_disposition_type="inline" if kind and not download else "attachment")

    @app.post(PREFIX + "/{service}/{path:path}", tags=["Jobs"], status_code=202, summary="Start a job", description=START)
    async def start_job(service: str, path: str, request: Request):
        rest = raw_path(request.scope).removeprefix(PREFIX)
        for public in ("/api" + rest, rest):  # the second for /v1
            for known in jobs.hub.services.values():
                if (own := known.to_internal(public)) is not None:
                    return await start(request, known, own)
        raise HTTPException(404, "No service has this address")

    async def start(request: Request, service, own: str):
        def about(name: str, most: int) -> str:
            return unquote(request.headers.get(name, ""))[:most]

        headers = [[k, v] for k, v in request.headers.items() if k not in NOT_FORWARDED | SECRET and not k.startswith("x-job-")]
        job = jobs.new(service, own, query=query_of(request.scope), headers=headers, free_gpu=request.headers.get("x-free-gpu"),
                       share_gpu=request.headers.get("x-share-gpu"), label=about("x-job-label", MAX_LABEL), text=about("x-job-text", MAX_TEXT),
                       tag=about("x-job-tag", MAX_LABEL))
        try:
            with open(jobs.file(job, "request"), "wb") as body:
                async for chunk in request.stream():
                    body.write(chunk)
        except (ClientDisconnect, OSError) as e:
            jobs.discard(job)
            if isinstance(e, OSError):
                raise HTTPException(507, f"The request can't be stored: {e.strerror or e}") from e
            return Response(status_code=499)
        jobs.add(job)
        return jobs.shown(job)
