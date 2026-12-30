"""A stand-in for the models. Git is the real one."""

import time

import pytest
from fastapi.testclient import TestClient
from model import FakeModel

from notebook.app import create_app
from notebook.config import Settings


class World:
    def __init__(self, client, model, folder):
        self.client, self.model, self.folder = client, model, folder

    def write(self, name, text):
        """Makes the page, or changes it."""
        there = self.client.get(f"/api/pages/{name}")
        r = self.client.put(f"/api/pages/{name}", json={"text": text, "base": there.json()["version"]}) if there.is_success else self.client.post("/api/pages", json={"name": name, "text": text})
        assert r.is_success, r.text
        return r.json()

    def text(self, name):
        return self.client.get(f"/api/pages/{name}").json()["text"]

    def names(self):
        return [p["name"] for p in self.client.get("/api/pages").json()]

    def history(self, **which):
        return self.client.get("/api/history", params=which).json()

    def ask(self, prompt, *answers, files=(), **where):
        """Returns the chat after the work."""
        self.model.answers += answers
        r = self.client.post("/api/run", data={"prompt": prompt, **where}, files=[("files", f) for f in files])
        assert r.status_code == 202, r.text
        for _ in range(3000):
            got = self.client.get("/api/chat").json()
            if got["run"]["state"] == "idle":
                return got["chat"]
            time.sleep(0.01)
        raise AssertionError("It is still at work")


@pytest.fixture()
def world(tmp_path):
    model = FakeModel()
    with TestClient(create_app(Settings(data_dir=tmp_path), model.client())) as client:
        yield World(client, model, tmp_path / "pages")
