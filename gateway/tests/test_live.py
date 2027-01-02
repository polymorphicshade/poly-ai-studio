"""Over real connections: websockets, streams that end early, and the whole process."""

import asyncio
import json
import os
import socket
import ssl
import subprocess
import sys
import time
from dataclasses import replace

import httpx
import pytest
from conftest import SERVICES
from fastapi import FastAPI, WebSocket
from fastapi.responses import StreamingResponse
from live import eventually, serve
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from gateway.app import create_app, create_embed_app
from gateway.hub import Hub
from gateway.preferences import Preferences
from gateway.services import load_services


def make_backend():
    app = FastAPI()
    app.state.ended = []

    @app.websocket("/queue/join")
    async def join(ws: WebSocket):
        await ws.accept()
        await ws.send_json({"host": ws.headers["host"], "cookie": ws.headers.get("cookie"), "q": ws.query_params.get("q")})
        size = len(await ws.receive_text())
        await ws.send_bytes(b"x" * size)
        await ws.close(4321)

    @app.websocket("/api/socket")
    async def socket(ws: WebSocket):
        await ws.accept()
        await ws.send_json({"q": ws.query_params.get("q"), "cookie": ws.headers.get("cookie"), "authorization": ws.headers.get("authorization")})
        while (message := await ws.receive())["type"] == "websocket.receive":
            await ws.send_bytes(message["bytes"])

    @app.websocket("/forever")
    async def forever(ws: WebSocket):
        await ws.accept()
        try:
            await ws.receive_text()
        except Exception:
            app.state.ended.append("socket")

    @app.get("/api/stream")
    async def stream():
        async def lines():
            try:
                while True:
                    yield b"data: x\n\n"
                    await asyncio.sleep(0.02)
            finally:
                app.state.ended.append("stream")

        return StreamingResponse(lines(), media_type="text/event-stream")

    return app


@pytest.fixture()
def backend():
    app = make_backend()
    with serve(app) as port:
        services = {i: replace(s, url=f"http://127.0.0.1:{port}") for i, s in load_services(SERVICES, {}).items()}
        yield app, Hub(services)


def test_websockets_go_both_ways(backend):
    app, hub = backend
    with serve(create_embed_app(hub, hub.services["stable-diffusion"])) as port:
        with connect(f"ws://127.0.0.1:{port}/queue/join?q=1", additional_headers={"Cookie": "a=b; ai_studio_session=z"}, max_size=None, proxy=None) as ws:
            hello = json.loads(ws.recv())
            assert hello["cookie"] == "a=b" and hello["q"] == "1"
            ws.send("y" * 20_000_000)  # an image to image request is one big message
            assert ws.recv() == b"x" * 20_000_000
            with pytest.raises(ConnectionClosed) as e:
                ws.recv()
            assert e.value.rcvd.code == 4321
        with connect(f"ws://127.0.0.1:{port}/forever", proxy=None):
            pass
        eventually(lambda: app.state.ended == ["socket"])


def test_websockets_need_the_password_too(backend):
    _, hub = backend
    with serve(create_embed_app(hub, hub.services["stable-diffusion"], Preferences(auth="me:pw"))) as port:
        with pytest.raises(InvalidStatus):
            connect(f"ws://127.0.0.1:{port}/queue/join", proxy=None)


def test_websockets_of_the_api(backend):
    app, hub = backend
    with serve(create_app(hub)) as port:
        address = f"ws://127.0.0.1:{port}/api/code/socket?q=1"
        own = {"Origin": f"http://127.0.0.1:{port}", "Cookie": "ai_studio_session=z", "Authorization": "Bearer pw"}
        for headers in ({}, own, {"Origin": "https://studio.lan", "X-Forwarded-Host": "studio.lan"}):
            with connect(address, additional_headers=headers, proxy=None) as ws:
                assert json.loads(ws.recv()) == {"q": "1", "cookie": None, "authorization": None}
                ws.send(b"\x1b[A")
                assert ws.recv() == b"\x1b[A"
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": f"http://127.0.0.1:{port + 1}"}):
            with pytest.raises(InvalidStatus):
                connect(address, additional_headers=headers, proxy=None)
        with pytest.raises(InvalidStatus):
            connect(f"ws://127.0.0.1:{port}/api/nothing", proxy=None)
    with serve(create_app(hub, preferences=Preferences(auth="me:pw"))) as port:
        with pytest.raises(InvalidStatus):
            connect(f"ws://127.0.0.1:{port}/api/code/socket", proxy=None)


def test_leaving_a_stream_ends_it_in_the_service(backend):
    app, hub = backend
    with serve(create_app(hub)) as port, httpx.Client(trust_env=False) as client:
        with client.stream("GET", f"http://127.0.0.1:{port}/api/qwen-chat/stream") as r:
            assert r.headers["content-type"].startswith("text/event-stream")
            assert next(r.iter_bytes()).startswith(b"data")
        eventually(lambda: app.state.ended == ["stream"])


def free_ports(n):
    sockets = [socket.socket() for _ in range(n)]
    for s in sockets:
        s.bind(("127.0.0.1", 0))
    ports = [s.getsockname()[1] for s in sockets]
    for s in sockets:
        s.close()
    return ports


def test_the_whole_process(tmp_path):
    names = ("GATEWAY_PORT", "GATEWAY_WEBUI_PORT", "GATEWAY_HTTPS_PORT", "GATEWAY_WEBUI_HTTPS_PORT", "GATEWAY_LEASE_PORT", "GATEWAY_DRAW_WEB_PORT", "GATEWAY_DRAW_WEB_HTTPS_PORT",
             "GATEWAY_PIXEL_ART_WEB_PORT", "GATEWAY_PIXEL_ART_WEB_HTTPS_PORT", "GATEWAY_N8N_WEB_PORT", "GATEWAY_N8N_WEB_HTTPS_PORT")
    ports = free_ports(len(names))
    (tmp_path / "index.html").write_text("hello")
    env = {**os.environ, **dict(zip(names, map(str, ports))), "HTTPS": "1", "TLS_DIR": str(tmp_path / "tls"), "TLS_SAN": "studio.lan,192.168.1.5",
           "WEB_DIR": str(tmp_path), "WEBUI_PORT": "1234", "DRAW_WEB_URL": "https://draw.lan", "AUTH": "me:pw", "SETTINGS_FILE": str(tmp_path / "config" / "settings.json"), "SERVICES_DIR": str(SERVICES)}
    process = subprocess.Popen([sys.executable, "-m", "gateway"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        with httpx.Client(trust_env=False, auth=("me", "pw"), timeout=10) as client:
            deadline = time.time() + 20
            while True:
                try:
                    assert client.get(f"http://127.0.0.1:{ports[0]}/api/health").json()["ok"]
                    break
                except httpx.ConnectError:
                    assert process.poll() is None and time.time() < deadline
                    time.sleep(0.1)
            assert client.get(f"http://127.0.0.1:{ports[0]}/").text == "hello"
            embeds = {s["id"]: s["embed"] for s in client.get(f"http://127.0.0.1:{ports[0]}/api/services").json()["services"] if s["embed"]}
            assert embeds == {"stable-diffusion": {"port": 1234, "https_port": ports[3], "url": None}, "draw": {"port": ports[5], "https_port": ports[6], "url": "https://draw.lan"},
                              "pixel-art": {"port": ports[7], "https_port": ports[8], "url": None}, "n8n": {"port": ports[9], "https_port": ports[10], "url": None}}
            for port in (ports[1], ports[5], ports[7], ports[9]):
                assert client.get(f"http://127.0.0.1:{port}/").status_code == 503  # the web UIs of their own: they aren't running
        context = ssl.create_default_context(cafile=str(tmp_path / "tls" / "server.crt"))
        with httpx.Client(trust_env=False, auth=("me", "pw"), verify=context, timeout=10) as client:
            r = client.get(f"https://127.0.0.1:{ports[2]}/api/services")
            assert r.status_code == 200 and "Secure" in r.headers["set-cookie"] and "ai_studio_session_tls=" in r.headers["set-cookie"]
    finally:
        process.terminate()
        process.wait(10)


def test_the_certificate_is_kept_until_the_names_change(tmp_path):
    from gateway.tls import certificate

    cert, _ = certificate(tmp_path, ["a.lan"])
    first = cert.read_bytes()
    assert certificate(tmp_path, ["a.lan"])[0].read_bytes() == first
    assert certificate(tmp_path, ["b.lan"])[0].read_bytes() != first
    (tmp_path / ".generated-for").unlink()
    cert.write_text("my own")
    assert certificate(tmp_path, ["c.lan"])[0].read_text() == "my own"
