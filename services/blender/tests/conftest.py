"""A stand-in for Blender on a real port, and one for the models. With BLENDER_PYTHON, a Python that has bpy, the real Blender is tested too."""

import asyncio
import io
import json
import struct
import threading
import time
from types import SimpleNamespace

import httpx2 as httpx  # what the anthropic library uses
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from blender_studio.app import create_app
from blender_studio.config import Settings


def picture(color="red", kind="PNG", size=(96, 72)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, kind)
    return out.getvalue()


class FakeBlender:
    """Its scenes are lists of names, and its Python knows a few words."""

    def __init__(self):
        self.asked, self.open = [], 0

    async def connection(self, reader, writer):
        objects = []
        self.open += 1
        try:
            while True:
                lengths = struct.unpack(">II", await reader.readexactly(8))
                request, data = json.loads(await reader.readexactly(lengths[0])), await reader.readexactly(lengths[1])
                op, file, answer = request["op"], b"", {}
                self.asked.append(request)
                if op == "open":
                    if data and not data.startswith(b"BLEND"):
                        answer = {"problem": "Blender can't open this file"}
                    else:
                        objects = json.loads(data[5:]) if data else []
                elif op == "python":
                    word, _, name = request["code"].partition(" ")
                    if word == "crash":
                        return
                    if word == "hang":
                        await asyncio.sleep(60)
                    if word == "add":
                        objects.append(name)
                    answer = {"ok": False, "output": "", "error": "NameError: x"} if word == "fail" else {"ok": True, "changed": word == "add", "output": "", "added": [name] if word == "add" else []}
                elif op == "look":
                    file, answer = picture(kind=request.get("format", "JPEG")), {"view": request["view"], "lit": False}
                    if missing := set(request.get("focus") or []) - set(objects):
                        file, answer = b"", {"problem": f"There is no object with this name: {missing.pop()}"}
                elif op == "info":
                    answer = {"objects": [{"name": o} for o in objects]}
                elif op == "save":
                    file = b"BLEND" + json.dumps(objects).encode()
                elif op == "export":
                    file = f"{request['format']} of {objects}".encode()
                elif op == "add":
                    objects.append("imported")
                    answer = {"added": ["imported"]}
                text = json.dumps(answer).encode()
                writer.write(struct.pack(">II", len(text), len(file)) + text + file)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.open -= 1
            writer.close()


class FakeModel:
    """Gives the answers it is told to, one after the other: a text, or a list of (tool, input)."""

    def __init__(self):
        self.answers, self.requests = [], []

    async def __call__(self, request):
        self.requests.append(SimpleNamespace(path=request.url.path, headers=request.headers, body=json.loads(await request.aread())))
        answer = self.answers.pop(0)
        if isinstance(answer, httpx.Response):
            return answer
        if callable(answer):
            answer = await answer()
        stop, blocks = "end_turn", [{"type": "thinking", "thinking": "", "signature": "sig"}]
        if isinstance(answer, tuple):
            stop, answer = answer
        for part in [answer] if isinstance(answer, str) else answer:
            if isinstance(part, str):
                blocks.append({"type": "text", "text": part})
            else:
                stop = "tool_use" if stop == "end_turn" else stop
                blocks.append({"type": "tool_use", "id": f"toolu_{len(self.requests)}_{len(blocks)}", "name": part[0], "input": part[1]})
        events = [{"type": "message_start", "message": {"id": "msg", "type": "message", "role": "assistant", "model": "m", "content": [], "stop_reason": None, "stop_sequence": None,
                                                        "usage": {"input_tokens": 100, "output_tokens": 1}}}]
        for i, b in enumerate(blocks):
            empty = {"text": {"text": ""}, "tool_use": {"input": {}}, "thinking": {"thinking": "", "signature": ""}}[b["type"]]
            events.append({"type": "content_block_start", "index": i, "content_block": b | empty})
            delta = {"text": lambda: {"type": "text_delta", "text": b["text"]}, "tool_use": lambda: {"type": "input_json_delta", "partial_json": json.dumps(b["input"])},
                     "thinking": lambda: {"type": "signature_delta", "signature": "sig"}}[b["type"]]()
            events += [{"type": "content_block_delta", "index": i, "delta": delta}, {"type": "content_block_stop", "index": i}]
        events += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 20}}, {"type": "message_stop"}]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


@pytest.fixture()
def blender():
    fake, loop, ready = FakeBlender(), asyncio.new_event_loop(), threading.Event()

    async def serve():
        server = await asyncio.start_server(fake.connection, "127.0.0.1", 0)
        fake.port = server.sockets[0].getsockname()[1]
        ready.set()

    thread = threading.Thread(target=lambda: (loop.run_until_complete(serve()), loop.run_forever()), daemon=True)
    thread.start()
    ready.wait(5)
    yield fake
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)


class World:
    def __init__(self, client, model, blender, folder):
        self.client, self.model, self.blender, self.folder = client, model, blender, folder

    def project(self, **settings):
        response = self.client.post("/api/projects", json={"name": "My Castle", "settings": settings})
        assert response.status_code == 201, response.text
        return response.json()

    def get(self, project):
        return self.client.get(f"/api/projects/{project['id']}").json()

    def settled(self, project, seconds=20):
        end = time.time() + seconds
        while (now := self.get(project))["run"]["state"] != "idle":
            assert time.time() < end, now["run"]
            time.sleep(0.02)
        return now

    def ask(self, project, prompt, *answers, **options):
        self.model.answers = list(answers)
        response = self.client.post(f"/api/projects/{project['id']}/run", data={"prompt": prompt}, **options)
        assert response.status_code == 202, response.text
        return response.json()


@pytest.fixture()
def world(blender, tmp_path):
    model = FakeModel()
    config = Settings("http://gateway:8090", f"tcp://127.0.0.1:{blender.port}", tmp_path / "projects", timeout=2)
    app = create_app(config, http_client=httpx.AsyncClient(transport=httpx.MockTransport(model)))
    with TestClient(app) as client:
        yield World(client, model, blender, tmp_path / "projects")
