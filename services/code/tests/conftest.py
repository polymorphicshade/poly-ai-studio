"""A stand-in for Docker on a real port, because terminals leave HTTP behind, and for AI Studio's gateway."""

import asyncio
import json
import re
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from code_studio.app import create_app
from code_studio.config import Settings
from code_studio.docker import Docker
from code_studio.instances import Instances
from code_studio.relay import create_relay


class FakeDocker:
    def __init__(self):
        self.calls, self.containers, self.execs, self.typed, self.sizes = [], {}, {}, bytearray(), []
        self.image = True
        self.refuse_start = False
        self.old = False  # its containers have no folder for attachments
        self.left = threading.Event()
        self.project = []  # the containers of AI Studio

    # ------------------------------------------------------------------ what it does

    def answer(self, method, path, query, body):
        """(status, JSON), or (status, bytes)"""
        self.calls.append((method, path, body))
        name = path.split("/")[2] if path.count("/") > 1 else ""
        if path.startswith("/images/"):
            return (200, {"Id": "x"}) if self.image else (404, {"message": "No such image"})
        if path.startswith("/networks/"):
            if name == "ai-studio-agents-offline":
                return 200, {"IPAM": {"Config": [{"Subnet": "172.31.0.0/16"}]}}
            return 200, {"IPAM": {"Config": [{"Subnet": "172.30.0.0/16"}, {"Subnet": "fd00:1::/64"}]}}
        if path == "/containers/json" and "ai-studio.code" not in query["filters"][0]:
            assert json.loads(query["filters"][0]) == {"label": ["com.docker.compose.project=studio"], "status": ["running"]}
            return 200, self.project
        if path.endswith("/restart"):
            return (500, {"message": "it is stuck"}) if name == "stuck" else (204, None)
        if path == "/containers/json":
            assert json.loads(query["filters"][0]) == {"label": ["ai-studio.code"]}
            return 200, [{"Labels": c["Labels"], "State": c["state"]} for c in self.containers.values()]
        if path == "/containers/create":
            self.containers[query["name"][0]] = body | {"state": "created"}
            return 201, {"Id": "c"}
        if path.startswith("/exec/"):
            command = self.execs[name]
            if path.endswith("/json"):
                return 200, {"ExitCode": int(self.old and command[0] == "test")}
            if path.endswith("/resize"):
                self.sizes.append((int(query["w"][0]), int(query["h"][0])))
                return 200, None
            text = b"hello  \nworld\n\n" if "capture-pane" in command else b""
            return 200, b"".join(b"\1\0\0\0" + len(t).to_bytes(4, "big") + t for t in (text[:4], text[4:]) if t)
        container = self.containers.get(name)
        if container is None:
            return 404, {"message": f"No such container: {name}"}
        if method == "DELETE":
            del self.containers[name]
        elif path.endswith("/exec"):
            if container["state"] != "running":
                return 409, {"message": "is not running"}
            self.execs[f"e{len(self.execs)}"] = body["Cmd"]
            return 201, {"Id": f"e{len(self.execs) - 1}"}
        elif path.endswith("/start"):
            if self.refuse_start:
                return 500, {"message": "no space left on device"}
            container["state"] = "running"
        elif path.endswith("/stop"):
            container["state"] = "exited"
        return 204, None

    async def connection(self, reader, writer):
        try:
            while head := await reader.readuntil(b"\r\n\r\n"):
                method, target, _ = head.split(b"\r\n")[0].decode().split()
                length = re.search(rb"(?i)content-length: (\d+)", head)
                body = json.loads(await reader.readexactly(int(length[1])) or b"null") if length and int(length[1]) else None
                if b"Upgrade: tcp" in head:
                    return await self.terminal(reader, writer, body)
                url = urlsplit(target)
                status, data = self.answer(method, unquote(url.path), parse_qs(url.query), body)
                raw = data if isinstance(data, bytes) else b"" if data is None else json.dumps(data).encode()
                kind = b"application/vnd.docker.multiplexed-stream" if isinstance(data, bytes) else b"application/json"
                writer.write(b"HTTP/1.1 %d X\r\ncontent-type: %s\r\n" % (status, kind) + (b"" if status == 204 else b"content-length: %d\r\n" % len(raw)) + b"\r\n" + raw)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def terminal(self, reader, writer, body):
        """Shows what is typed, until tmux's sign to leave or "exit"."""
        self.sizes.append(tuple(reversed(body["ConsoleSize"])))
        writer.write(b"HTTP/1.1 101 UPGRADED\r\nContent-Type: application/vnd.docker.raw-stream\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\nwelcome")
        while data := await reader.read(1000):
            self.typed += data
            if b"\x1b[5;30012~" in self.typed:
                self.left.set()
                return
            if b"exit" in self.typed:
                return
            writer.write(data)


@pytest.fixture()
def docker():
    fake, loop, ready = FakeDocker(), asyncio.new_event_loop(), threading.Event()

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
def world(docker, tmp_path):
    asked = []

    async def gateway(request):
        asked.append((request, await request.aread()))
        return httpx.Response(200, stream=httpx.ByteStream(b"data: hi\n\n"), headers={"content-type": "text/event-stream"})

    settings = Settings(docker_host=f"tcp://127.0.0.1:{docker.port}", config_dir=tmp_path / "config", data_dir=tmp_path / "code", gateway_url="http://gateway:8090",
                        memory="8g")
    instances = Instances(settings, Docker(settings.docker_host))
    relay = TestClient(create_relay(settings, instances, httpx.MockTransport(gateway)))
    with TestClient(create_app(settings, instances), client=("172.18.0.2", 5000)) as client:
        yield SimpleNamespace(client=client, relay=relay, docker=docker, instances=instances, settings=settings, asked=asked, folder=tmp_path / "code")
