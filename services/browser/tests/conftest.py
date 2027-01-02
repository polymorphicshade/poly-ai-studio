"""Stand-ins for the browser and for the models."""

import base64
import io
import json
import re
import time

import pytest
from fastapi.testclient import TestClient
from model import FakeModel
from PIL import Image

from browser_studio.app import create_app
from browser_studio.config import Settings

_picture = io.BytesIO()
Image.new("RGB", (1500, 1200), "white").save(_picture, "JPEG")
JPEG = base64.b64encode(_picture.getvalue()).decode()
PAGES = {  # url: title and lines
    "https://shop.example/": ("Shop", ["# Shop", '[1] field "Search" (empty)', '[2] button "Go"', '[3] link "Bags" (to /bags)', '[4] password field "Password" (filled in)', '[5] field for files "Photo" (empty)']),
    "https://shop.example/bags": ("Bags", ["# Bags", "- A green bag, 20 euros", "- A blue bag, 30 euros", *(f"Line {n}" for n in range(3000))]),
    "http://192.168.1.2:8080/": ("AI Studio", ["Private"]),
}


class FakeControl:
    def __init__(self):
        self.running, self.problem = False, None

    async def ask(self, op, timeout=10):
        from browser_studio.devtools import BrowserError
        if self.problem:
            raise BrowserError(self.problem)
        self.running = {"start": True, "stop": False}.get(op, self.running)
        return {"running": self.running, "starting": False}


class FakeDevtools:
    """Tabs with the pages above. A click on a link opens it, and one on a button adds a line."""

    def __init__(self, files):
        self.files, self.connected, self.listeners, self.sent = files, False, {}, []
        self.targets, self.extra, self.count, self.front, self.last = {}, {}, 0, None, 0
        self.add("https://shop.example/")

    def add(self, url):
        self.count += 1
        target = f"T{self.count}"
        self.targets[target], self.front = url, target
        return target

    async def connect(self):
        self.connected = True

    async def close(self):
        self.connected = False
        self.listeners.clear()

    def title(self, url):
        return PAGES.get(url, ("", []))[0]

    async def send(self, method, session="", timeout=30, **params):
        from browser_studio.devtools import BrowserError
        assert self.connected
        self.sent.append((method, params))
        target = session.removeprefix("S-")
        url = self.targets.get(target, "")
        match method:
            case "Target.getTargets":
                return {"targetInfos": [{"targetId": t, "type": "page", "url": u, "title": self.title(u)} for t, u in self.targets.items()]}
            case "Target.createTarget":
                return {"targetId": self.add(params["url"])}
            case "Target.attachToTarget":
                return {"sessionId": f"S-{params['targetId']}"}
            case "Target.activateTarget":
                self.front = params["targetId"]
            case "Target.closeTarget":
                del self.targets[params["targetId"]]
            case "Page.createIsolatedWorld":
                return {"executionContextId": 1}
            case "Page.getFrameTree":
                return {"frameTree": {"frame": {"id": target, "url": url}}}
            case "Page.navigate":
                if params["url"] not in PAGES:
                    return {"errorText": "net::ERR_CONNECTION_REFUSED"}
                self.targets[target] = params["url"]
            case "Page.captureScreenshot":
                return {"data": JPEG}
            case "Page.handleJavaScriptDialog":
                self.listeners[session]("Page.javascriptDialogClosed", {})
            case "DOM.getContentQuads":
                return {"quads": [[10, 10, 30, 10, 30, 20, 10, 20]]}
            case "DOM.setFileInputFiles" | "Input.insertText":
                self.extra.setdefault(target, []).append(json.dumps(params))
            case "Input.dispatchMouseEvent" if params["type"] == "mouseReleased":
                if self.last == 3:
                    self.targets[target] = "https://shop.example/bags"
                elif self.last == 2:
                    self.extra.setdefault(target, []).append("Nothing was found")
            case "Runtime.evaluate":
                return self.evaluate(target, url, params)
            case "Target.detachFromTarget" | "Page.enable" | "Target.setAutoAttach" | "Emulation.setFocusEmulationEnabled" | "DOM.scrollIntoViewIfNeeded" | "Input.dispatchMouseEvent" | "Input.dispatchKeyEvent":
                pass
            case _:
                raise BrowserError(f"{method} wasn't found")
        return {}

    def evaluate(self, target, url, params):
        if not (call := re.fullmatch(r"aiStudio\.(\w+)\((.*)\)", params["expression"])):
            assert "globalThis.aiStudio" in params["expression"]
            return {"result": {}}
        name, given = call[1], json.loads(f"[{call[2]}]")
        title, lines = PAGES.get(url, ("", []))
        studio = title == "AI Studio"
        match name:
            case "look":
                value = {"shown": target == self.front, "studio": studio, "width": 1000, "height": 800}
            case "state":
                value = f"complete 1 {url}"
            case "read":
                value = {"studio": True} if studio else {"title": title, "type": "text/html", "lines": [*lines, *self.extra.get(target, [])], "cut": False, "y": 0, "height": 800, "all": 2000}
            case "kind":
                value = {5: "file", 1: "typed", 4: "typed"}.get(given[0], "other") if given[0] <= 5 else "gone"
            case "get":
                self.last = given[0]
                return {"result": {"objectId": "O1"}}
            case "prepare":
                value = {1: "", 4: "secret"}.get(given[0], "other")
            case "has":
                value = given[0] in " ".join(lines)
            case "download":
                (self.files / "manual.pdf").write_bytes(b"%PDF-")
                value = True
            case _:
                value = ""
        return {"result": {"value": value}}


class Studio:
    def __init__(self, folder):
        self.model, self.control, self.files = FakeModel(), FakeControl(), folder / "files"
        self.files.mkdir()
        self.devtools = FakeDevtools(self.files)
        self.app = create_app(Settings(data_dir=folder / "chat", files_dir=self.files), self.model.client(), self.control, self.devtools)

    def ask(self, prompt, *answers, **more):
        """Lets the model answer like this, and waits until it is done. Returns the last entry of the chat."""
        self.model.answers += answers
        assert self.client.post("/api/ask", data={"prompt": prompt}, **more).status_code == 202
        for _ in range(600):
            chat = self.client.get("/api/chat").json()
            if chat["run"]["state"] == "idle":
                return chat["chat"][-1]
            time.sleep(0.05)
        raise AssertionError("It takes too long")

    def use(self, tool, **given):
        response = self.client.post(f"/api/tools/{tool}", json={"given": given})
        assert response.status_code == 200, response.text
        return response.json()["content"][0].get("text")

    def results(self):
        """What the model was told by the tools in its last request."""
        last = self.model.requests[-1].body["messages"][-1]["content"]
        return [r["content"] for r in last if r["type"] == "tool_result"]


@pytest.fixture()
def studio(tmp_path):
    s = Studio(tmp_path)
    with TestClient(s.app) as s.client:
        yield s
