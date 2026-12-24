"""Stand-ins for the services, reached in-process: no ports, no GPU, no models."""

import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from fastapi.testclient import TestClient

from gateway import hub as hub_module
from gateway.app import create_app, create_embed_app
from gateway.hub import Hub
from gateway.preferences import Preferences
from gateway.services import load_services

SERVICES = Path(__file__).resolve().parents[2] / "services"
GPU = [{"index": 0, "name": "Fake GPU", "used_gb": 6.0, "total_gb": 24.0, "load_percent": 3.0}]


class FakeService:
    """A service with the endpoints every real one has, plus a few to check what the gateway forwards."""

    def __init__(self, service_id: str, log: list):
        self.loaded: list[str] = []
        self.busy = False
        self.status = 200
        self.api = api = FastAPI()

        @api.get("/api/info")
        def info():
            if self.status != 200:
                raise HTTPException(self.status)
            return {"backend": {"loaded": self.loaded}}

        @api.get("/api/health")
        def health():
            return {"ok": True, "loaded": self.loaded[0] if self.loaded else None, "memory": {"vram_reserved_gb": 3.5}}

        @api.get("/sdapi/v1/memory")
        def memory():
            return {"ram": {}, "cuda": {"reserved": {"current": 2 * 1024**3 if self.loaded else 0}}}

        @api.post("/api/unload")
        async def unload(wait: bool = False):
            log.append(f"unload {service_id}")
            while self.busy and wait:
                await asyncio.sleep(0.01)
            if self.busy:
                raise HTTPException(409, "A request is running")
            names, self.loaded = self.loaded, []
            return {"unloaded": names, "vram": {"free_gb": 20.0, "total_gb": 24.0}}

        @api.post("/api/tts/turbo")
        async def turbo(text: str = Form(...), ref_audio: UploadFile = File(None)):
            log.append(f"run {service_id}")
            self.loaded = ["turbo"]
            audio = await ref_audio.read() if ref_audio else b"RIFF"
            return Response(audio, media_type="audio/wav", headers={"X-TTS-Metadata": "%7B%22text%22%3A%22hi%22%7D"})

        @api.post("/sdapi/v1/txt2img")
        @api.post("/v1/chat/completions")
        async def run():
            log.append(f"run {service_id}")
            return {"ok": True}

        @api.api_route("/api/echo/{rest:path}", methods=["GET", "PUT", "POST", "DELETE"])
        @api.api_route("/sdapi/v1/echo", methods=["GET"])
        @api.api_route("/controlnet/echo", methods=["GET"])
        @api.api_route("/file={rest:path}", methods=["GET"])
        async def echo(request: Request):
            return {"method": request.method, "path": request.scope["raw_path"].decode(), "query": request.url.query,
                    "headers": dict(request.headers), "body": (await request.body()).decode()}


class Router(httpx.AsyncBaseTransport):
    """Sends each request to the fake service at its host; a stopped one refuses the connection."""

    def __init__(self, fakes: dict[str, FakeService]):
        self.fakes = fakes
        self.stopped: set[str] = set()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host in self.stopped:
            raise httpx.ConnectError("refused", request=request)
        return await httpx.ASGITransport(app=self.fakes[request.url.host].api).handle_async_request(request)


class World:
    """The real manifests, with fake services at the addresses in them (each service's host is its id)."""

    def __init__(self, password="", free_gpu=True, settings_file=None, **options):
        self.log: list[str] = []
        services = load_services(SERVICES, {})
        self.fakes = {i: FakeService(i, self.log) for i in services}
        self.transport = Router(self.fakes)
        self.hub = Hub(services, transport=self.transport)
        self.preferences = Preferences(settings_file, password, free_gpu)
        self.app = create_app(self.hub, preferences=self.preferences, **options)
        self.embed = create_embed_app(self.hub, services["stable-diffusion"], self.preferences)

    def stop(self, *ids: str) -> None:
        self.transport.stopped |= set(ids)


@pytest.fixture()
def make_world(monkeypatch):
    monkeypatch.setattr(hub_module, "read_gpus", lambda: GPU)
    return World


@pytest.fixture()
def world(make_world):
    return make_world()


@pytest.fixture()
def client(world):
    with TestClient(world.app) as c:
        yield c
