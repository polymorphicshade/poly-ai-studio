"""A stand-in for AI Studio's gateway with Wan and Qwen Image behind it, and small videos."""

import asyncio
import io
import re
import subprocess
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from face_studio.app import create_app
from face_studio.config import Settings
from face_studio.video import ffmpeg

FACES = [{"x": 0.25, "y": 0.3, "box": [0.15, 0.1, 0.35, 0.5]}, {"x": 0.7, "y": 0.4, "box": [0.6, 0.2, 0.8, 0.6]}]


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
        self.calls = []             # (service, what, fields)
        self.jobs, self.cancelled = {}, []
        self.down, self.fail = set(), {}
        self.hold = set()           # kinds of jobs that don't end until they are taken out
        self.faces = FACES
        self.found = True           # whether there is a face in the picture of the face
        self.slow = 0               # seconds until a new job is answered

    def did(self, kind):
        return [f for _, k, f in self.calls if k == kind]

    async def handle_async_request(self, request):
        path, body = request.url.path, await request.aread()
        if path == "/api/status":
            return httpx.Response(200, json={"services": [{"id": i, "state": "offline" if i in self.down else "online"} for i in ("qwen-image", "wan")]})
        _, _, service, rest = path.split("/", 3)
        if service in self.down:
            return httpx.Response(503, json={"detail": f"{service} is not running"})
        if request.method == "POST":
            fields = parts(request, body)
            self.calls.append((service, rest, fields))
            if rest == "segment":  # it answers with the mask at once: here, the left half
                with Image.open(io.BytesIO(fields["image"][0])) as image:
                    mask = Image.new("L", image.size, 0)
                mask.paste(255, (0, 0, image.width // 2, image.height))
                out = io.BytesIO()
                mask.save(out, "PNG")
                return httpx.Response(200, content=out.getvalue(), headers={"content-type": "image/png"})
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
            return httpx.Response(200, content=self.clip if more[0] == "videos" else png((64, 64), "blue"))
        job["polls"] += 1
        if job["polls"] == 1 or job["kind"] in self.hold:
            job.update(status="running", progress={"step": 3, "total": 8}, message="Making the face", preview=f"/api/{service}/jobs/{job_id}/preview")
        elif job["kind"] in self.fail:
            job.update(status="error", error=self.fail[job["kind"]])
        else:
            job.update(status="done", preview=None)
            if job["kind"] == "face/find":
                job["info"] = {"faces": self.faces}
            elif service == "wan":
                job["info"] = {"frames": 50, "face": {"frames": 40, "made_at": 624, "pixels": 210} | ({} if job["kind"] == "face/check" else {"found": self.found})}
                job["videos"] = [{"url": f"/api/{service}/jobs/{job_id}/videos/0"}]
            else:
                job["images"] = [f"/api/{service}/jobs/{job_id}/images/0"]
        await asyncio.sleep(0)
        return httpx.Response(200, json=job)


class Client(TestClient):
    def new(self, **settings):
        return f"/api/projects/{self.post('/api/projects', json={'name': 'Street', 'settings': settings}).json()['id']}"

    def ready(self, clip, **settings):
        """A project with a video and a face."""
        url = self.new()
        assert self.put(f"{url}/video", files={"file": ("street.mp4", clip)}).status_code == 200
        assert self.post(f"{url}/faces", files={"image": ("me.png", png())}).status_code == 201
        if settings:
            assert self.patch(url, json={"settings": settings}).status_code == 200
        return url

    def do(self, url, what="run", **body):
        """Starts some work, and returns the project when it is done."""
        r = self.post(f"{url}/{what}", json={"wait": True, **body})
        assert r.status_code == 202, r.text
        return r.json()

    def until(self, url, check):
        end = time.time() + 5
        while not check(now := self.get(url).json()):
            assert time.time() < end, now
            time.sleep(0.01)
        return now


def make(file, *how):
    subprocess.run([ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=2", "-f", "lavfi", "-i", "sine=duration=2", *how, str(file)], check=True)
    return file.read_bytes()


@pytest.fixture(scope="session")
def clip(tmp_path_factory):
    """Two seconds with sound, 320 x 180, 25 frames per second, in a form that browsers play."""
    return make(tmp_path_factory.mktemp("clip") / "clip.mp4", "-pix_fmt", "yuv420p", "-c:a", "aac")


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
