"""A stand-in for AI Studio's gateway with the chat model, its attachments and the speech services behind it."""

import asyncio
import io
import json
import re
import time
import uuid
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from poly_assistant.app import create_app
from poly_assistant.config import Settings

VOICE = {"engine": "qwen-tts", "id": "ryan", "language": "English", "description": "Calm and warm"}


def wav(seconds=0.1, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(b"\1\0" * round(seconds * rate))
    return out.getvalue()


def note(*remember, forget=(), emotion="neutral", intensity="moderate", direction=""):
    """What the assistant notes: texts, or pairs of a text and the memory it replaces."""
    return {"mood": {"emotion": emotion, "intensity": intensity, "direction": direction}, "forget": list(forget),
            "remember": [{"text": r, "replaces": 0} if isinstance(r, str) else {"text": r[0], "replaces": r[1]} for r in remember]}


def use(name, **arguments):
    """An answer that wants a tool, for a list of them."""
    return name, json.dumps(arguments)


TOOLS = [{"type": "function", "function": {"name": n, "description": "", "parameters": {"type": "object", "properties": {}}}} for n in ("web_search", "calculate")]


class Gateway(httpx.AsyncBaseTransport):
    def __init__(self):
        self.answers = []     # what the chat model says next, or a list of tools it uses first; when empty, "Reply 1", ...
        self.notes = []       # what it notes next
        self.chats, self.noting, self.summaries = [], [], []  # the requests for replies, notes and summaries
        self.files = {}       # id -> what Qwen Chat knows about it
        self.kept = set()
        self.speech = []
        self.shares = []      # who shares the GPU with the chat model
        self.context = 65536
        self.down, self.hold = set(), set()  # services that are off, and what doesn't answer until it is taken out: "reply", "notes", "speech"

    async def handle_async_request(self, request):
        path, body = request.url.path, await request.aread()
        service = "qwen-chat" if path.startswith("/v1") else path.split("/")[2]
        if service in self.down:
            return httpx.Response(503, json={"detail": f"{service} is not running"})
        if path == "/v1/chat/completions":
            return httpx.Response(200, content=self._answer(json.loads(body), request))
        if path == "/api/qwen-chat/health":
            return httpx.Response(200, json={"ok": True, "context": self.context})
        if path == "/api/qwen-chat/tools":
            return httpx.Response(200, json=TOOLS)
        if path.startswith("/api/qwen-chat/tools/"):
            return httpx.Response(200, json={"result": f"Result of {json.loads(body)['arguments']}", "error": False})
        if path.startswith("/api/qwen-chat/files"):
            return self._file(request.method, path, body, request.headers)
        if path == "/api/status":
            return httpx.Response(200, json={"services": [{"id": i, "state": "online", "loaded": []} for i in ("qwen-tts", "chatterbox")]})
        if path.endswith("/voices"):
            return httpx.Response(200, json=[{"id": "ryan", "kind": "native"}])
        if path.endswith("/transcribe"):
            return httpx.Response(200, json={"text": " Hello there. "})
        await self._held("speech")
        self.speech.append((path, body.decode("utf-8")))
        return httpx.Response(200, content=wav())

    async def _held(self, what):
        while what in self.hold:
            await asyncio.sleep(0.01)

    async def _answer(self, body, request):
        self.shares.append(request.headers.get("x-share-gpu"))
        line = lambda **delta: f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\n".encode()
        if "response_format" in body:
            self.noting.append(body)
            await self._held("notes")
            yield line(content=json.dumps(self.notes.pop(0) if self.notes else note()))
        elif body["messages"][0]["content"].startswith("You keep the notes"):
            self.summaries.append(body)
            yield line(content=f"Summary {len(self.summaries)}")
        else:
            self.chats.append(body)
            answer = self.answers.pop(0) if self.answers else f"Reply {len(self.chats)}"
            yield line(reasoning_content="Hm.")
            if isinstance(answer, list):
                yield line(content="Let me see.")
                for i, (name, arguments) in enumerate(answer):
                    yield line(tool_calls=[{"index": i, "id": "x", "function": {"name": name, "arguments": arguments[:4]}}])
                    yield line(tool_calls=[{"index": i, "function": {"arguments": arguments[4:]}}])
            else:
                yield line(content=answer[:5])
                await self._held("reply")
                yield line(content=answer[5:])
            timings = {"predicted_n": 10, "predicted_per_second": 50, "prompt_n": 90, "cache_n": 0}
            yield f"data: {json.dumps({'choices': [], 'timings': timings})}\n\n".encode()
        yield b"data: [DONE]\n\n"

    def _file(self, method, path, body, headers):
        found = re.fullmatch(r"/api/qwen-chat/files(?:/([^/]+))?(?:/(keep|parts))?", path)
        file_id, what = found.groups()
        if method == "POST" and not file_id:
            name = re.search(rb'filename="([^"]+)"', body)[1].decode()
            if name.endswith(".zip"):
                return httpx.Response(415, json={"detail": "This file has no text"})
            file = {"id": uuid.uuid4().hex + ".png", "name": name, "kind": "image", "type": "image/png", "size": 4, "note": ""}
            self.files[file["id"]] = file
            return httpx.Response(200, json=file)
        if file_id not in self.files:
            return httpx.Response(404, json={"detail": f"No file {file_id}"})
        if what == "keep":
            self.kept.add(file_id)
            return httpx.Response(200, json=self.files[file_id])
        if what == "parts":
            return httpx.Response(200, json=[{"type": "image_url", "image_url": {"url": f"file://{file_id}"}}])
        if method == "DELETE":
            del self.files[file_id]
            return httpx.Response(200, json={"deleted": True})
        part = headers.get("range")

        async def content():
            yield b"23" if part else b"1234"

        return httpx.Response(206 if part else 200, content=content(), headers={"content-type": "image/png", "x-secret": "1"})


class Client(TestClient):
    def make(self, **profile):
        r = self.post("/api/assistants", json={"name": "Ada"} | profile)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def chat(self, assistant_id):
        return self.post("/api/chats", json={"assistant_id": assistant_id}).json()["id"]

    def say(self, chat_id, text, **more):
        """The finished reply."""
        r = self.post(f"/api/chats/{chat_id}/messages", json={"text": text, "stream": False} | more)
        assert r.status_code == 200, r.text
        return r.json()

    def events(self, method, path, **body):
        with self.stream(method, path, **({"json": body} if body else {})) as r:
            assert r.status_code == 200
            return [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]

    def messages(self, chat_id):
        return self.get(f"/api/chats/{chat_id}").json()["messages"]

    def until(self, chat_id, state):
        end = time.time() + 5
        while (now := self.get(f"/api/chats/{chat_id}").json())["state"] != state:
            assert time.time() < end, now
            time.sleep(0.01)
        return now


@pytest.fixture()
def gateway():
    return Gateway()


@pytest.fixture()
def settings(tmp_path):
    return Settings("http://gateway", tmp_path / "data", tmp_path / "outputs", 8)


@pytest.fixture()
def client(gateway, settings):
    with Client(create_app(settings, gateway)) as c:
        yield c
