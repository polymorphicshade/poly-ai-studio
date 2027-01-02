"""What models in a chat can do with AI Studio."""

import asyncio
import json
import time

import pytest
from fastapi import Body, File, Form, UploadFile
from fastapi.testclient import TestClient

from gateway.app import create_inner_app
from gateway.files import Files
from gateway.studio import MOST_JOBS, Refused, Studio


class Chat:
    """Somebody who uses the tools, as Qwen Chat does."""

    def __init__(self, client, world, studio):
        self.client, self.world, self.studio = client, world, studio

    def use(self, name, most=20_000, **arguments):
        r = self.client.post(f"/studio/tools/{name}", json={"arguments": arguments, "most": most})
        assert r.status_code == 200, r.text
        return r.json()["result"] if not r.json()["error"] else Refused(r.json()["result"])

    def refused(self, name, **arguments):
        result = self.use(name, **arguments)
        assert isinstance(result, Refused), result
        return str(result)

    def done(self, job_id):
        for _ in range(500):
            job = json.loads(self.use("studio_read", path=f"/api/jobs/{job_id}"))
            if job["status"] in ("done", "error"):
                return job
            time.sleep(0.01)
        raise AssertionError("It is still at work")


@pytest.fixture()
def chat(make_world, tmp_path, monkeypatch):
    world = make_world(outputs_dir=tmp_path)
    hub = world.hub

    async def saved(service):
        return service.snapshot(), service.url.split("//")[1].split(":")[0] not in world.transport.stopped

    monkeypatch.setattr(hub, "openapi", saved)  # the real ones, not those of the fake services
    notebook, pictures = world.fakes["notebook"].api, world.fakes["qwen-image"].api
    pages = {"Plan & more": "Tomatoes. " * 300}

    @notebook.get("/api/pages/{name}")
    def page(name: str):
        return {"name": name, "text": pages[name]}

    @notebook.get("/api/search")
    def search(q: str = ""):
        return [{"name": name, "q": q} for name in pages]

    @notebook.post("/api/write")
    def write(page: str = Body(), text: str = Body()):
        pages[page] = text
        return {"name": page}

    @pictures.post("/api/generate")
    async def generate(prompt: str = Form(), references: list[UploadFile] = File([])):
        return {"prompt": prompt, "sizes": [len(await i.read()) for i in references], "types": [i.content_type for i in references]}

    studio = Studio(hub, world.app.state.jobs, Files(tmp_path, hub.services))
    with TestClient(create_inner_app(hub, world.preferences, studio=studio)) as client:
        yield Chat(client, world, studio)


def test_what_a_model_is_told(chat):
    tools = chat.client.get("/studio/tools").json()
    names = [t["function"]["name"] for t in tools]
    assert names[:3] == ["studio_help", "studio_read", "studio_do"] and {"notebook_search", "notebook_read", "notebook_write", "make_picture"} == set(names[3:])
    assert len(json.dumps(tools)) < 8000  # every reply has to read it
    everything = chat.use("studio_help")
    assert "- notebook: Notebook." in everything and "not running" not in everything
    notebook = chat.use("studio_help", service="notebook")
    assert "GET /api/notebook/pages/{name}: A page" in notebook and "DELETE" not in notebook and "unload" not in notebook
    asked = chat.use("studio_help", operation="POST /api/qwen-image/generate")
    assert "- prompt (string; required)" in asked and "- references (list of file)" in asked and "becomes a job" in asked
    assert "project_id" in chat.use("studio_help", operation="POST /api/blender/projects/{project_id}/run")
    assert "no service called fly" in chat.refused("studio_help", service="fly")
    chat.world.stop("notebook")
    assert "- notebook: Notebook. Pages in Markdown that you and a model write, with every version in Git (not running)" in chat.use("studio_help")


def test_the_notebook(chat):
    page = json.loads(chat.use("notebook_read", page="Plan & more"))
    assert page["name"] == "Plan & more" and page["text"].startswith("Tomatoes")
    part = chat.use("notebook_read", most=1000, page="Plan & more")
    assert "Continue with start=1000" in part and chat.use("notebook_read", most=1000, page="Plan & more", start=1000) != part
    assert json.loads(chat.use("notebook_search", q="a b")) == [{"name": "Plan & more", "q": "a b"}]
    assert json.loads(chat.use("notebook_write", page="New", text="Hello")) == {"name": "New"}
    assert json.loads(chat.use("studio_read", path="/api/notebook/pages/New"))["text"] == "Hello"
    assert "text is missing" in chat.refused("notebook_write", page="New")
    chat.world.stop("notebook")
    assert "Notebook is not running" in chat.refused("notebook_read", page="New")


@pytest.mark.parametrize("method, path", [
    ("DELETE", "/api/notebook/pages/Plan"),
    ("POST", "/api/notebook/unload"),
    ("POST", "/api/qwen-chat/chats/1/messages"),
    ("POST", "/v1/chat/completions"),
    ("POST", "/api/character/chats/1/generate"),
    ("POST", "/api/code/instances"),
    ("POST", "/api/code/instances/1/input"),
    ("POST", "/api/draw/../code/instances/1/input"),
    ("POST", "/api/draw/%2e%2e/code/instances/1/input"),
    ("POST", "/api/code/instances/1%2Finput"),
    ("POST", "/api/reverse/projects"),
    ("POST", "/api/reverse/projects/1/agent"),
    ("PUT", "/api/godot/games/1/link"),
    ("POST", "/api/n8n/workflows"),
    ("POST", "/api/n8n/workflows/1/edit"),
    ("POST", "/api/n8n/workflows/1/run"),
    ("POST", "/api/n8n/workflows/1/ask"),
    ("POST", "/api/n8n/mcp"),
    ("POST", "/api/browser/ask"),
    ("POST", "/api/browser/tools/open_page"),
    ("POST", "/api/browser/mcp"),
    ("PUT", "/api/notebook/pages/Plan/private"),
    ("PATCH", "/api/settings"),
    ("POST", "/api/files/delete"),
    ("POST", "/api/framepack/frames/a/delete"),
    ("POST", "/api/stable-diffusion/options"),
    ("POST", "/api/qwen-image/models/download"),
    ("POST", "http://example.com/"),
])
def test_what_a_model_can_not_do(chat, method, path):
    chat.refused("studio_do", method=method, path=path, body={})
    assert not chat.world.app.state.jobs.jobs and not any(line.startswith(("run", "unload")) for line in chat.world.log)


@pytest.mark.parametrize("path", ["/api/settings", "/api/qwen-chat/settings", "/api/code/instances/1/output", "/api/n8n/runs/1", "/api/n8n/credentials", "/api/browser/chat", "/api/browser/tabs", "/api/browser/files", "/api/files/content/../../secret", "/lease/qwen-image", "/api/nothing"])
def test_what_a_model_can_not_read(chat, path):
    chat.refused("studio_read", path=path)


def test_work_for_the_gpu_becomes_a_job(chat):
    started = json.loads(chat.use("studio_do", method="POST", path="/api/chatterbox/tts/turbo", body={"text": "Hi"}))
    job = chat.done(started["job"])
    assert job["status"] == "done" and job["about"] == "Hi" and job["files"] == [f"/api/jobs/{started['job']}/result"]
    assert "can't look at" in chat.use("studio_read", path=job["files"][0])
    assert [j["job"] for j in json.loads(chat.use("studio_read", path="/api/jobs"))] == [started["job"]]
    assert "There is no speed here" in chat.refused("studio_do", method="POST", path="/api/chatterbox/tts/turbo", body={"text": "Hi", "speed": 2})
    assert "text is missing" in chat.refused("studio_do", method="POST", path="/api/chatterbox/tts/turbo", body="{}")
    assert "There is no POST" in chat.refused("studio_do", method="POST", path="/api/chatterbox/tts/fly")


def test_files(chat, tmp_path):
    folder = tmp_path / "qwen-image" / "3f2a"
    folder.mkdir(parents=True)
    (folder / "a cat.png").write_bytes(b"12345")
    found = json.loads(chat.use("studio_read", path="/api/files?kind=image&search=cat"))
    address = found["files"][0]["address"]
    assert address == "/api/files/content/qwen-image/3f2a/a%20cat.png" and found["more"] == 0
    assert f"[a cat.png]({address})" in chat.use("studio_read", path=address)
    started = json.loads(chat.use("studio_do", method="POST", path="/api/qwen-image/generate", body={"prompt": "A hat", "references": [address, "qwen-image/3f2a/a cat.png"]}))
    assert chat.done(started["job"])["status"] == "done"
    assert json.loads(chat.use("studio_read", path=f"/api/jobs/{started['job']}/result")) == {"prompt": "A hat", "sizes": [5, 5], "types": ["image/png"] * 2}
    for wrong in ("http://example.com/a.png", "/api/files/content/qwen-image/none.png"):
        chat.refused("studio_do", method="POST", path="/api/qwen-image/generate", body={"prompt": "A hat", "references": [wrong]})


def test_make_a_picture(chat):
    started = json.loads(chat.use("make_picture", prompt="A cat", width=None, colour="red"))  # what isn't in the shortcut is left out
    job = chat.done(started["job"])
    assert job["status"] == "done" and job["service"] == "qwen-image" and job["about"] == "A cat"
    assert "run qwen-chat" not in chat.world.log and "unload qwen-chat" in chat.world.log  # the chat's model makes room, once it is done


def test_not_too_many_jobs(chat, monkeypatch):
    monkeypatch.setattr(chat.studio.jobs, "find", lambda **which: [None] * MOST_JOBS)
    assert "jobs from chats already" in chat.refused("studio_do", method="POST", path="/api/chatterbox/tts/turbo", body={"text": "Hi"})


def test_it_does_not_wait_forever(chat, monkeypatch):
    async def send(*_):
        await asyncio.sleep(60)

    monkeypatch.setattr("gateway.studio.PATIENCE", 0.05)
    monkeypatch.setattr(chat.studio.jobs.proxy, "send", send)
    assert "no answer within" in chat.refused("notebook_read", page="Plan & more")


def test_only_the_services_have_it(chat):
    with TestClient(chat.world.app) as outside:
        assert "studio_help" not in outside.get("/studio/tools").text
    assert chat.client.post("/studio/tools/studio_help", content=b"[]").status_code == 422
    assert "no tool called fly" in chat.refused("fly")
