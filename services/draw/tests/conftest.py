"""Stand-ins for ExcaliDash's backend and for the models."""

import copy
import json
import re
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from model import FakeModel

from draw_studio.app import create_app
from draw_studio.config import Settings


class FakeDash:
    """Keeps drawings as ExcaliDash does. ``meanwhile`` is somebody who draws just before the next change is stored."""

    def __init__(self):
        self.drawings, self.token, self.meanwhile, self.running = {}, "one", None, True

    def __call__(self, request):
        if not self.running:
            raise httpx.ConnectError("refused")
        method, path = request.method, request.url.path
        if path == "/csrf-token":
            return httpx.Response(200, json={"header": "x-csrf-token", "token": self.token})
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if method != "GET" and request.headers.get("x-csrf-token") != self.token:
            return httpx.Response(403, json={"error": "CSRF"})
        body = json.loads(request.content) if request.content else {}
        if path == "/drawings" and method == "POST":
            drawing_id = f"drawing-{len(self.drawings) + 1}"
            self.drawings[drawing_id] = {"id": drawing_id, "version": 1, "collectionId": None, "updatedAt": len(self.drawings), **body}
            return httpx.Response(200, json=self.drawings[drawing_id])
        if path == "/drawings":
            rows = [{k: v for k, v in d.items() if k != "elements"} for d in self.drawings.values()]
            start = int(request.url.params["offset"])
            return httpx.Response(200, json={"drawings": rows[start:start + int(request.url.params["limit"])], "totalCount": len(rows)})
        found = re.fullmatch(r"/drawings/([\w-]+)", path)
        drawing = self.drawings.get(found[1]) if found else None
        if drawing is None:
            return httpx.Response(404, json={"error": "Drawing not found"})
        if method == "PUT":
            if self.meanwhile and "elements" in body:
                somebody, self.meanwhile = self.meanwhile, None
                somebody(drawing)
                drawing["version"] += 1
            if "version" in body and body["version"] != drawing["version"]:
                return httpx.Response(409, json={"error": "Conflict", "message": "Drawing has changed"})
            drawing.update({k: v for k, v in body.items() if k != "version"}, version=drawing["version"] + 1)
        return httpx.Response(200, json=copy.deepcopy(drawing))


class World:
    def __init__(self, client, dash, model):
        self.client, self.dash, self.model = client, dash, model

    def create(self, name="App", **settings):
        r = self.client.post("/api/drawings", json={"name": name, "settings": settings})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def ask(self, drawing, prompt, *answers, files=()):
        """Returns the drawing after the work."""
        self.model.answers += answers
        r = self.client.post(f"/api/drawings/{drawing}/run", data={"prompt": prompt}, files=[("files", f) for f in files])
        assert r.status_code == 202, r.text
        return self.wait(drawing)

    def wait(self, drawing):
        for _ in range(1000):
            got = self.client.get(f"/api/drawings/{drawing}").json()
            if got["run"]["state"] == "idle":
                return got
            time.sleep(0.01)
        raise AssertionError("It is still at work")

    def there(self, drawing):
        return {e["id"]: e for e in self.dash.drawings[drawing]["elements"] if not e.get("isDeleted")}


@pytest.fixture()
def world(tmp_path):
    dash, model = FakeDash(), FakeModel()
    app = create_app(Settings(data_dir=tmp_path / "chats"), model.client(), httpx.MockTransport(dash))
    with TestClient(app) as client:
        yield World(client, dash, model)
