"""A stand-in for AI Studio's gateway with Qwen Image and Framepack behind it, and a small video."""

import asyncio
import io
import json
import re
import subprocess
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from animation_studio.app import create_app
from animation_studio.config import Settings
from animation_studio.video import ffmpeg

STANDING = [[0.5, 0.14], [0.5, 0.24], [0.42, 0.24], [0.39, 0.38], [0.37, 0.51], [0.58, 0.24], [0.61, 0.38], [0.63, 0.51], [0.45, 0.52],
            [0.45, 0.71], [0.45, 0.9], [0.55, 0.52], [0.55, 0.71], [0.55, 0.9], [0.48, 0.12], [0.52, 0.12], [0.46, 0.13], [0.54, 0.13]]
HAND = [[0.6 + i / 1000, 0.52] for i in range(21)]


def png(size=(300, 400), color="red", mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, "PNG")
    return out.getvalue()


def parts(request, body):
    """The fields of a form, each with all its values."""
    kind = request.headers["content-type"]
    if "multipart" not in kind:
        return {k: [v] for k, v in httpx.QueryParams(body.decode()).items()}
    out = {}
    for piece in body.split(b"--" + re.search("boundary=(.*)", kind)[1].encode())[1:-1]:
        head, _, data = piece.partition(b"\r\n\r\n")
        name = re.search(rb'name="(.*?)"', head)[1].decode()
        out.setdefault(name, []).append(data[:-2] if b"filename=" in head else data[:-2].decode())
    return out


class Gateway(httpx.AsyncBaseTransport):
    """Every job runs for one poll, then is done."""

    def __init__(self, clip):
        self.clip = clip
        self.calls = []             # (what, fields)
        self.jobs, self.cancelled = {}, []
        self.down, self.fail = set(), {}
        self.hold = set()           # kinds of jobs that don't end until they are taken out
        self.nobody = False
        self.slow = 0               # seconds until a new job is answered

    def did(self, kind):
        return [f for k, f in self.calls if k == kind]

    async def handle_async_request(self, request):
        path, body = request.url.path, await request.aread()
        if path == "/api/status":
            return httpx.Response(200, json={"services": [{"id": i, "state": "offline" if i in self.down else "online"} for i in ("qwen-image", "framepack")]})
        _, _, service, rest = path.split("/", 3)
        if service in self.down:
            return httpx.Response(503, json={"detail": f"{service} is not running"})
        if request.method == "POST":
            fields = parts(request, body)
            self.calls.append((rest, fields))
            job = {"id": f"job{len(self.calls)}", "kind": rest, "status": "queued", "progress": {"step": 0, "total": 0}, "message": "Waiting in the queue", "error": None, "preview": None, "polls": 0}
            self.jobs[job["id"]] = job
            await asyncio.sleep(self.slow)
            return httpx.Response(202, json=job)
        _, job_id, *more = rest.split("/")
        job = self.jobs[job_id]
        if request.method == "DELETE":
            job["status"] = "cancelled"
            self.cancelled.append(job["kind"])
            return httpx.Response(200, json=job)
        if more:
            return httpx.Response(200, content=self.clip if more[0] == "videos" else png((64, 64), "green" if job["kind"] == "face" else "blue"))
        job["polls"] += 1
        if job["polls"] == 1 or job["kind"] in self.hold:
            job.update(status="running", progress={"step": 3, "total": 8}, message="Working", preview=f"/api/{service}/jobs/{job_id}/preview")
        elif job["kind"] in self.fail:
            job.update(status="error", error=self.fail[job["kind"]])
        else:
            job.update(status="done", preview=None)
            if job["kind"] == "controlnet/detect":
                people = [] if self.nobody else [{"body": [[0, 0]] * 2 + [None] * 16}, {"body": STANDING, "left_hand": HAND, "face": [[0.5, 0.13]] * 68}]
                job["info"] = {"pose": {"width": 1, "height": 1, "people": people}}
            elif job["kind"] in ("controlnet", "face"):
                job["images"] = [f"/api/{service}/jobs/{job_id}/images/0"]
            else:
                job["videos"] = [{"url": f"/api/{service}/jobs/{job_id}/videos/0"}]
        await asyncio.sleep(0)
        return httpx.Response(200, json=job)


class Client(TestClient):
    def ready(self, clip, count=3, **settings):
        """A project with everything that a run needs."""
        project = self.post("/api/projects", json={"name": "Wave", "settings": settings}).json()
        url = f"/api/projects/{project['id']}"
        assert self.put(f"{url}/avatar", files={"image": ("a.png", png())}).status_code == 200
        assert self.put(f"{url}/motion", files={"file": ("walk.mp4", clip)}).status_code == 200
        r = self.post(f"{url}/frames", json={"count": count})
        assert r.status_code == 200, r.text
        return url

    def run(self, url, until="video", **more):
        r = self.post(f"{url}/run", json={"until": until, "wait": True, **more})
        assert r.status_code == 202, r.text
        return r.json()

    def until(self, url, check):
        end = time.time() + 5
        while not check(now := self.get(url).json()):
            assert time.time() < end, now
            time.sleep(0.01)
        return now


@pytest.fixture(scope="session")
def clip(tmp_path_factory):
    """Two seconds, 320 x 180, 25 frames per second."""
    file = tmp_path_factory.mktemp("clip") / "clip.mp4"
    subprocess.run([ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=2", "-pix_fmt", "yuv420p", str(file)], check=True)
    return file.read_bytes()


@pytest.fixture()
def gateway(clip):
    return Gateway(clip)


@pytest.fixture()
def config(tmp_path):
    return Settings("http://gateway", tmp_path / "data", tmp_path / "outputs")


@pytest.fixture()
def client(gateway, config):
    with Client(create_app(config, gateway, poll=0.005)) as c:
        yield c
