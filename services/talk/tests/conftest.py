"""A stand-in for AI Studio's gateway: speech services that say everything with a tone, and the way back to this service itself."""

import io
import json
import math
import re
import struct
import wave

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from talk_studio import pictures
from talk_studio.app import create_app
from talk_studio.config import Settings

VOICE = {"engine": "qwen-tts", "id": "ada", "language": "English", "description": ""}


def png(size=(300, 400), color="red", mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, "PNG")
    return out.getvalue()


def wav(seconds=1.0, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(b"".join(struct.pack("<h", int(12000 * math.sin(i / 20))) for i in range(round(seconds * rate))))
    return out.getvalue()


class Gateway(httpx.AsyncBaseTransport):
    def __init__(self):
        self.app = None
        self.running = ["qwen-tts", "chatterbox"]
        self.speech = []    # the requests for speech: path, body and who shares the GPU
        self.renders = []   # who shares the GPU with this service
        self.full = 0       # how many of its next turns find too little memory

    async def handle_async_request(self, request):
        path, body, share = request.url.path, await request.aread(), request.headers.get("x-share-gpu")
        if path == "/api/status":
            return httpx.Response(200, json={"services": [{"id": i, "state": "online" if i in self.running else "offline"} for i in ("talk", "qwen-tts", "chatterbox")]})
        if path.startswith("/api/talk/"):
            assert re.fullmatch(r"/api/talk/clips/[^/]+/render", path)
            self.renders.append(share)
            if self.full:
                self.full -= 1
                return httpx.Response(507, json={"detail": "The GPU is out of memory"})
            async with httpx.AsyncClient(transport=httpx.ASGITransport(self.app), base_url="http://talk") as inside:
                r = await inside.request(request.method, path.replace("/api/talk", "/api", 1))
            return httpx.Response(r.status_code, content=r.content, headers={"content-type": "application/json"})
        service = path.split("/")[2]
        if service not in self.running:
            return httpx.Response(503, json={"detail": f"{service} is not running"})
        if path.endswith("/voices"):
            return httpx.Response(200, json=[{"id": "ada", "kind": "cloned"}, {"id": "ryan", "kind": "native", "language": "English"}, {"id": "default", "kind": "builtin"}])
        self.speech.append((path, body.decode("utf-8", "replace"), share))
        return httpx.Response(200, content=wav())


class Client(TestClient):
    def face(self, **changes):
        r = self.post("/api/faces", files={"image": ("ada_lovelace.png", png())})
        assert r.status_code == 201, r.text
        face = r.json()
        return self.patch(f"/api/faces/{face['id']}", json=changes).json() if changes else face

    def say(self, face, text="Hello there.", **more):
        r = self.post(f"/api/faces/{face['id']}/clips", json={"text": text, "wait": True} | more)
        assert r.status_code == 202, r.text
        return r.json()


@pytest.fixture(autouse=True)
def no_detector(monkeypatch):
    """The faces are always found in the same place, without a download."""
    monkeypatch.setattr(pictures, "find_face", lambda image: (100, 100, 80, 100))


@pytest.fixture()
def gateway():
    return Gateway()


@pytest.fixture()
def settings(tmp_path):
    return Settings("http://gateway", tmp_path / "faces", tmp_path / "outputs", mock=True)


@pytest.fixture()
def client(gateway, settings):
    gateway.app = create_app(settings, gateway)
    with Client(gateway.app) as c:
        yield c


def read_json(file):
    return json.loads(file.read_text("utf-8"))
