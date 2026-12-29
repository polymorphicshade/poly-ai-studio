import io
import subprocess
import wave

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from edit_studio.app import create_app
from edit_studio.config import Settings
from edit_studio.engine import MockEngine
from edit_studio.ffmpeg import ffmpeg


def png(size=(320, 180), colour="red"):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "PNG")
    return out.getvalue()


def wav(seconds=2.0, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes((12000 * np.sin(np.arange(round(seconds * rate)) / 20)).astype("<i2").tobytes())
    return out.getvalue()


def film(folder, seconds=3.0, size="320x180", rate=30, colour="blue", sound=True, name="film.mp4"):
    """A video of one colour, with a tone."""
    file = folder / name
    tone = ["-f", "lavfi", "-i", "sine=440"] if sound else []
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", f"color={colour}:s={size}:r={rate}", *tone, "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(file)], check=True)
    return file.read_bytes()


class Gateway(httpx.AsyncBaseTransport):
    """A stand-in for AI Studio's gateway, with a chat model that always says the same."""

    def __init__(self):
        self.asked, self.answer, self.online = [], "Make it snow. The street stays as it is.", True

    async def handle_async_request(self, request):
        import json

        if request.url.path == "/api/status":
            return httpx.Response(200, json={"services": [{"id": "qwen-chat", "state": "online" if self.online else "offline"}]})
        assert request.url.path == "/v1/chat/completions"
        self.asked.append(json.loads(await request.aread()))
        if not self.online:
            return httpx.Response(503, json={"detail": "Qwen Chat is not running"})
        words = [f"data: {json.dumps({'choices': [{'delta': {'content': word + ' '}}]})}\n\n" for word in self.answer.split()]
        return httpx.Response(200, text="".join(words) + "data: [DONE]\n\n")


@pytest.fixture
def engine():
    return MockEngine(delay=0)


@pytest.fixture
def gateway():
    return Gateway()


@pytest.fixture
def config(tmp_path):
    return Settings(data_dir=tmp_path / "projects", outputs_dir=tmp_path / "outputs", mock=True)


@pytest.fixture
def client(config, engine, gateway):
    with TestClient(create_app(config, gateway, engine)) as client:
        yield client


@pytest.fixture
def project(client):
    return client.post("/api/projects", json={"name": "Holiday"}).json()["id"]


@pytest.fixture
def add(client, project):
    def add(data, name="film.mp4"):
        r = client.post(f"/api/projects/{project}/media", files={"file": (name, data)})
        assert r.status_code == 201, r.text
        return r.json()

    return add
