"""Stand-ins for Godot, on a real port, and for the Code, the Blender and the Pixel Art service. Git is the real one."""

import asyncio
import io
import json
import re
import struct
import tarfile
import threading
import time
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from godot_studio import assets, studio
from godot_studio.app import create_app
from godot_studio.config import Settings

LENGTHS = struct.Struct(">IQ")
PNG = b"\x89PNG\r\n\x1a\nxyz"


def sprite(width, height, mark=b""):
    """As much of a PNG as anybody here looks at."""
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", width, height) + mark


def sheet(rows, columns, side=16):
    """The description of a sheet, as SpriteKiln saves it."""
    frames = {f"hero {i}.png": {"frame": {"x": i % columns * side, "y": i // columns * side, "w": side, "h": side}, "duration": 125} for i in range(len(rows) * columns)}
    return {"frames": frames, "meta": {"frameTags": [{"name": name, "from": r * columns, "to": (r + 1) * columns - 1, "direction": "forward"} for r, name in enumerate(rows)]}}


class FakeGodot:
    """Exports games: a web page has the text of main.tscn in it. One with "broken" in it can't be exported."""

    def __init__(self):
        self.asked = []
        self.wait = asyncio.Event()

    async def connection(self, reader, writer):
        try:
            size, rest = LENGTHS.unpack(await reader.readexactly(LENGTHS.size))
            request, data = json.loads(await reader.readexactly(size)), await reader.readexactly(rest)
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                files = {m.name: tar.extractfile(m).read().decode() for m in tar if m.isfile()}
            self.asked.append(request | {"files": files})
            scene, file, answer = files["main.tscn"], b"", {"errors": "", "log": "fine"}
            if request["op"] == "picture":
                file = PNG
            elif "broken" in scene:
                answer = {"problem": "SCRIPT ERROR: it is broken", "log": "all of it"}
            else:
                out = io.BytesIO()
                with zipfile.ZipFile(out, "w") as z:
                    z.writestr("index.html" if request["platform"] == "web" else f"{request['name']}.exe", scene)
                    z.writestr("index.wasm", b"wasm" * 1000)
                    z.writestr("../../out.txt", b"no")
                file = out.getvalue()
            text = json.dumps(answer).encode()
            writer.write(LENGTHS.pack(len(text), len(file)) + text + file)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


class FakeServices:
    """What the gateway leads to."""

    def __init__(self):
        self.instances, self.projects, self.calls = {}, {}, []
        self.refuse = None
        self.fail = False  # Blender builds nothing
        self.pixel, self.runs, self.files = {}, {}, {}

    def finish(self, project):
        """The model is done building."""
        run = self.projects[project]
        if not self.fail:
            run["versions"].insert(0, {"id": f"v{len(run['versions']) + 1}"})
        run["chat"].append({"role": "assistant", "text": "I couldn't do it" if self.fail else "Done"})
        run["run"]["state"] = "idle"

    def make(self, *pictures, layout=None, project="k1", said="Here it is."):
        """Pixel Art's model makes a run for each picture, and ends. ``said``: with {} for the names of all of them."""
        made = []
        for data in pictures:
            number = len(self.runs) + 1
            run = f"r{number}"
            files = [f"/api/pixel-art/runs/{run}/files/spritekiln/hero {number}{end}" for end in ("_sheet.png", "_sheet.json")] if layout else []
            self.runs[run] = {"id": run, "number": number, "status": "done", "sprites": [{"name": f"{number}.1", "label": "", "step": False, "files": files}, {"name": f"{number}.2", "label": "", "step": True, "files": []}]}
            self.files |= {f"{run}/sprites/1": data} | ({f"{run}/files/spritekiln/hero {number}_sheet.json": json.dumps(layout).encode()} if layout else {})
            made.append({"id": run, "name": f"{number} Text to sprite"})
        self.pixel[project]["chat"].append({"role": "assistant", "text": said.replace("{}", ", ".join(f"{m['name'].split()[0]}.1" for m in made)), "error": None, "runs": made})
        self.pixel[project]["run"]["state"] = "idle"

    def pixel_art(self, method, path, body):
        if found := re.fullmatch(r"runs/(\w+)(/.+)?", path):
            run = self.runs.get(found[1]) or next((r for r in self.runs.values() if str(r["number"]) == found[1]), None)
            if run is None:
                return httpx.Response(404, json={"detail": "There is no such run"})
            return httpx.Response(200, content=self.files[run["id"] + found[2]]) if found[2] else httpx.Response(200, json=run)
        if method == "POST" and path == "projects":
            project = self.pixel[f"k{len(self.pixel) + 1}"] = {"id": f"k{len(self.pixel) + 1}", "chat": [], "run": {"state": "idle", "error": None}, **body}
            return httpx.Response(201, json=project)
        _, name, *run = path.split("/")
        if (project := self.pixel.get(name)) is None:
            return httpx.Response(404, json={"detail": "There is no such project"})
        if run:
            project["chat"].append({"role": "user", "text": body})
            project["run"]["state"] = "running"
        return httpx.Response(200, json=project)

    def __call__(self, request):
        method, path = request.method, request.url.path
        body = json.loads(request.content) if request.headers.get("content-type") == "application/json" else request.content.decode("utf-8", "replace")
        self.calls.append((method, path, body))
        if path.startswith("/api/code/instances"):
            if method == "DELETE":
                return httpx.Response(204 if self.instances.pop(path.rpartition("/")[2], None) else 404, json=None)
            if self.refuse:
                return httpx.Response(422, json={"detail": self.refuse})
            made = {"id": f"i{len(self.instances) + 1}", **body}
            self.instances[made["id"]] = made
            return httpx.Response(201, json=made | {"error": None})
        if path.startswith("/api/pixel-art/"):
            return self.pixel_art(method, path.removeprefix("/api/pixel-art/"), body)
        found = re.fullmatch(r"/api/blender/projects(?:/([\w-]+)(/run|/versions/latest/files/glb)?)?", path)
        assert found, path
        if method == "POST" and not found[1]:
            project = {"id": f"p{len(self.projects) + 1}", "versions": [], "chat": [], "run": {"state": "idle", "error": None}, **body}
            self.projects[project["id"]] = project
            return httpx.Response(201, json=project)
        project = self.projects.get(found[1])
        if project is None:
            return httpx.Response(404, json={"detail": "No such project"})
        if found[2] == "/run":
            project["run"]["state"] = "running"
            return httpx.Response(202, json=project)
        if found[2]:
            return httpx.Response(200, content=b"glTF" + project["versions"][0]["id"].encode())
        return httpx.Response(200, json=project | (body if method == "PATCH" else {}))


@pytest.fixture()
def godot():
    fake, loop, ready = FakeGodot(), asyncio.new_event_loop(), threading.Event()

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


@pytest.fixture()
def world(godot, tmp_path, monkeypatch):
    monkeypatch.setattr(assets, "EVERY", 0.02)
    monkeypatch.setattr(studio, "FRESH", 0)
    services = FakeServices()
    settings = Settings(worker_url=f"tcp://127.0.0.1:{godot.port}", data_dir=tmp_path / "games", timeout=20)
    make = lambda: create_app(settings, httpx.MockTransport(services))  # noqa: E731
    with TestClient(make()) as client:
        def until(check, seconds=10):
            end = time.monotonic() + seconds
            while not (found := check()):
                assert time.monotonic() < end, "it takes too long"
                time.sleep(0.02)
            return found

        yield SimpleNamespace(client=client, godot=godot, services=services, folder=tmp_path / "games", until=until, settings=settings, make=make)
