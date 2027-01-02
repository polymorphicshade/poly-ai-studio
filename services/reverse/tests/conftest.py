"""A stand-in for the Code service, behind the gateway."""

import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from reverse_studio.app import create_app
from reverse_studio.config import Settings


class FakeCode:
    def __init__(self):
        self.instances, self.calls, self.made = {}, [], 0
        self.refuse = None

    def __call__(self, request):
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        assert path.startswith("/api/code/instances"), path
        if method == "DELETE":
            return httpx.Response(204 if self.instances.pop(path.rpartition("/")[2], None) else 404)
        if self.refuse:
            return httpx.Response(422, json={"detail": self.refuse})
        self.made += 1
        made = {"id": f"i{self.made}", **json.loads(request.content)}
        self.instances[made["id"]] = made
        return httpx.Response(201, json=made | {"error": None})


@pytest.fixture()
def world(tmp_path):
    code, settings = FakeCode(), Settings(data_dir=tmp_path / "reverse")
    make = lambda: create_app(settings, httpx.MockTransport(code))  # noqa: E731
    with TestClient(make()) as client:
        yield SimpleNamespace(client=client, code=code, folder=tmp_path / "reverse", make=make)
