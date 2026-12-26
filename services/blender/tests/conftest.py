"""Stand-ins for both Blenders and the picture of one on real ports, and one for the models. With BLENDER_PYTHON, a Python that has bpy, the real Blender is tested too."""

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
from websockets.asyncio.server import serve as serve_websocket

from blender_studio import runs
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

    async def window(self, request, data):
        """What only the one with a window can do."""

    async def connection(self, reader, writer):
        objects = []
        self.open += 1
        try:
            while True:
                lengths = struct.unpack(">II", await reader.readexactly(8))
                request, data = json.loads(await reader.readexactly(lengths[0])), await reader.readexactly(lengths[1])
                op, file, answer = request["op"], b"", {}
                self.asked.append(request)
                if given := await self.window(request, data):
                    answer, file, objects = given
                elif op == "open":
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


class FakeDesktop(FakeBlender):
    """One scene for everybody, which stays."""

    def __init__(self):
        super().__init__()
        self.objects, self.edits, self.state = [], 0, {}
        self.seen, self.paths = [], []

    def by_hand(self, *objects, asked=0):
        self.objects = [*self.objects, *objects]
        self.edits += 1
        self.state |= {"touched": True, "asked": self.state["asked"] + asked}

    def quit(self):
        self.state["running"] = False

    async def window(self, request, data):
        op = request["op"]
        if op == "status":
            return self.state, b"", []
        if op == "close":
            self.state = {}
            return {}, b"", []
        if op == "open":
            self.objects = json.loads(data[5:]) if data else []
            self.state = {"running": True, "project": request["project"], "version": request["version"], "touched": False, "asked": 0}
        elif not self.state.get("running") and op not in ("save", "versioned"):
            return {"problem": "Blender isn't open", "closed": True}, b"", []
        elif op == "save":
            same = request["have"] == self.edits
            return {"edits": self.edits, "same": same}, b"" if same else b"BLEND" + json.dumps(self.objects).encode(), []
        elif op == "versioned":
            self.state |= {"version": request["version"], "touched": request["edits"] != self.edits}
        elif op == "view":
            return {"view": "user"}, picture("green"), []
        elif op == "info":
            return {"objects": [{"name": o} for o in self.objects], "user": {"selected": self.objects[:1]}}, b"", []
        elif op == "add":
            self.by_hand("imported")
        elif op == "python":
            word, _, name = request["code"].partition(" ")
            if word == "add":
                self.by_hand(name)
            if word == "quit":
                self.quit()
            if word == "hang":
                await asyncio.sleep(60)
            return {"ok": word != "fail", "changed": word == "add", "output": "", "error": "NameError: x"}, b"", []
        return {"ok": True}, b"", []

    async def stream(self, ws):
        self.paths.append((ws.request.path, ws.request.headers.get("Origin"), ws.request.headers.get("Cookie")))
        await ws.send("MODE websockets")
        await ws.send(b"\x04" * 100_000)
        async for message in ws:
            self.seen.append(message)
            if message == "bye":
                await ws.close(4001)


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
def blenders():
    fakes, ready = (FakeBlender(), FakeDesktop()), threading.Event()
    end = []

    async def serve():
        for fake in fakes:
            server = await asyncio.start_server(fake.connection, "127.0.0.1", 0)
            fake.port = server.sockets[0].getsockname()[1]
        fakes[1].stream_port = (await serve_websocket(fakes[1].stream, "127.0.0.1", 0)).sockets[0].getsockname()[1]
        over = asyncio.Event()
        end.append(lambda loop=asyncio.get_running_loop(): loop.call_soon_threadsafe(over.set))
        ready.set()
        await over.wait()
        await asyncio.sleep(0.05)  # until the last connections have noticed that nobody is there

    thread = threading.Thread(target=lambda: asyncio.run(serve()), daemon=True)
    thread.start()
    ready.wait(5)
    yield fakes
    end[0]()
    thread.join(5)


class World:
    def __init__(self, client, model, blender, desktop, folder):
        self.client, self.model, self.blender, self.desktop, self.folder = client, model, blender, desktop, folder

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

    def until(self, true, seconds=10):
        end = time.time() + seconds
        while not (result := true()):
            assert time.time() < end
            time.sleep(0.02)
        return result

    def titles(self, project):
        return [v["title"] for v in self.get(project)["versions"]]

    def ask(self, project, prompt, *answers, **options):
        self.model.answers = list(answers)
        response = self.client.post(f"/api/projects/{project['id']}/run", data={"prompt": prompt}, **options)
        assert response.status_code == 202, response.text
        return response.json()


@pytest.fixture()
def world(blenders, tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "EVERY", 0.05)
    model, (blender, desktop) = FakeModel(), blenders
    viewer = tmp_path / "viewer"
    (viewer / "assets").mkdir(parents=True)
    (viewer / "index.html").write_text("<html><script>one()</script><script src=a.js></script></html>")
    (viewer / "assets" / "a.js").write_text("two()")
    config = Settings("http://gateway:8090", f"tcp://127.0.0.1:{blender.port}", tmp_path / "projects", 2, f"tcp://127.0.0.1:{desktop.port}",
                      f"ws://127.0.0.1:{desktop.stream_port}/api/websockets", viewer, https_port=8443)
    app = create_app(config, http_client=httpx.AsyncClient(transport=httpx.MockTransport(model)))
    with TestClient(app) as client:
        yield World(client, model, blender, desktop, tmp_path / "projects")
