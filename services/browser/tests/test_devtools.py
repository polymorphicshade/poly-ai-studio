"""The connection with a browser, with a small server in its place, and the program that starts it."""

import asyncio
import http
import json
import socket
import sys
from pathlib import Path

import pytest
from websockets.asyncio.server import serve

from browser_studio.devtools import BrowserError, Control, Devtools

sys.path.insert(0, str(Path(__file__).parents[1] / "chromium"))
import control  # noqa: E402

LISTEN = "import http.server, sys; http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), http.server.BaseHTTPRequestHandler).serve_forever()"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_devtools():
    async def browser(ws):
        async for message in ws:
            asked = json.loads(message)
            if asked["method"] == "Fail":
                await ws.send(json.dumps({"id": asked["id"], "error": {"message": "No such thing"}}))
            elif asked["method"] == "End":
                await ws.close()
            elif asked["method"] != "Silence":
                await ws.send(json.dumps({"method": "Happened", "params": {"a": 1}, "sessionId": "S"}))
                await ws.send(json.dumps({"id": asked["id"], "result": {"session": asked.get("sessionId"), **asked["params"]}}))

    async def play():
        port = free_port()

        def version(connection, request):
            if request.path == "/json/version":
                return connection.respond(http.HTTPStatus.OK, json.dumps({"webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/browser/1"}))

        async with serve(browser, "127.0.0.1", port, process_request=version):
            devtools, heard = Devtools(f"tcp://127.0.0.1:{port}"), []
            with pytest.raises(BrowserError, match="isn't open"):
                await devtools.send("Do")
            await devtools.connect()
            devtools.listeners["S"] = lambda *said: heard.append(said)
            assert await devtools.send("Do", "S", x=1) == {"session": "S", "x": 1} and heard == [("Happened", {"a": 1})]
            with pytest.raises(BrowserError, match="No such thing"):
                await devtools.send("Fail")
            with pytest.raises(BrowserError, match="doesn't answer"):
                await devtools.send("Silence", timeout=0.05)
            with pytest.raises(BrowserError, match="closed"):
                await devtools.send("End")
            assert not devtools.connected and not devtools.waiting
        with pytest.raises(BrowserError, match="doesn't answer"):
            await devtools.connect()

    asyncio.run(play())


def test_the_program_that_starts_it(tmp_path):
    async def play():
        port = free_port()
        browser = control.Browser([sys.executable, "-c", LISTEN, str(port)], tmp_path / "profile", False, port)
        server = await asyncio.start_server(browser.control, "127.0.0.1", 0)
        remote = Control(f"tcp://127.0.0.1:{server.sockets[0].getsockname()[1]}")
        assert await remote.ask("state") == {"running": False, "starting": False}
        (tmp_path / "profile").mkdir()
        (tmp_path / "profile" / "SingletonLock").write_text("another container")
        assert (await remote.ask("start", 30))["running"] and not (tmp_path / "profile" / "SingletonLock").exists()
        first = browser.process.pid
        await remote.ask("start", 30)
        assert browser.process.pid == first
        assert (await remote.ask("stop", 30))["running"] is False
        browser.command = [sys.executable, "-c", "raise SystemExit(1)"]
        with pytest.raises(BrowserError, match="docker compose logs"):
            await remote.ask("start", 30)
        server.close()
        with pytest.raises(BrowserError, match="can't be reached"):
            await remote.ask("state")

    asyncio.run(play())
