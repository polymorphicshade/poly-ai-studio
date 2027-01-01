"""A stand-in for AI Studio's gateway with the chat model and the speech services behind it."""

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

from poly_character.app import create_app
from poly_character.config import Settings


def wav(seconds=0.1, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(b"\1\0" * round(seconds * rate))
    return out.getvalue()


WAV = wav()


def part(text, emotion="neutral", **more):
    return {"emotion": emotion, "intensity": "moderate", "delivery": "normal", "pace": "normal", "direction": "", "pause": 0, "text": text} | more


def answer(reply="Hi!", emotion="neutral", remember=(), parts=None):
    return json.dumps({"thought": "Hm.", "parts": parts or [part(reply, emotion)], "remember": [{"text": t, "replaces": r} for t, r in remember]})


def use(name, **arguments):
    """An answer that wants a tool, for a list of them."""
    return name, json.dumps(arguments)


SEARCH, CALCULATE = ({"type": "function", "function": {"name": n, "description": "", "parameters": {"type": "object", "properties": {}}}} for n in ("web_search", "calculate"))


class Gateway(httpx.AsyncBaseTransport):
    def __init__(self):
        self.answers = []           # what the chat model says next, or a list of tools it uses first; when empty, an echo
        self.addressed = []         # whom it thinks you are talking to, a name or a list; when empty, it can't tell
        self.choosing = []          # the requests that ask for that
        self.steps = []             # how a story goes on: (narration, name, cue); when empty, it can't tell
        self.directing = []         # the requests that ask for that
        self.tools = [SEARCH, CALCULATE]
        self.used = []              # the tools that ran
        self.results = {}           # what they find
        self.slow_tools = False
        self.chats, self.speech, self.transcribed = [], [], []
        self.down = set()
        self.loaded = {"qwen-tts": [], "chatterbox": []}
        self.context = 65536
        self.voices = {"qwen-tts": [("ryan", "native"), ("noir_detective", "designed"), ("me", "cloned")], "chatterbox": [("default", "builtin")]}
        self.hold = set()           # services that don't answer until they are taken out
        self.gpu = []               # who asked for the GPU, and whom it shares it with
        self.files = {}             # id -> what Qwen Chat knows about it
        self.kept = set()
        self.full = lambda service, share: False  # whether the GPU's memory isn't enough for a request

    async def handle_async_request(self, request):
        path, body = request.url.path, await request.aread()
        service = "qwen-chat" if path.startswith("/v1") else path.split("/")[2]
        if service in self.down:
            return httpx.Response(503, json={"detail": f"{service} is not running"})
        while service in self.hold and request.method == "POST":
            await asyncio.sleep(0.01)
        if path == "/api/status":
            rows = [{"id": i, "state": "offline" if i in self.down else "online", "loaded": n} for i, n in self.loaded.items()]
            return httpx.Response(200, json={"services": rows})
        if path == "/api/qwen-chat/health":
            return httpx.Response(200, json={"ok": True, "context": self.context})
        if path.startswith("/api/qwen-chat/files"):
            return self._file(request.method, path, body, request.headers)
        if path == "/api/qwen-chat/tools":
            return httpx.Response(200, json=self.tools)
        if path.startswith("/api/qwen-chat/tools/"):
            while self.slow_tools:
                await asyncio.sleep(0.01)
            name = path.rpartition("/")[2]
            self.used.append((name, json.loads(body)["arguments"]))
            return httpx.Response(200, json={"result": self.results.get(name, f"{name} doesn't work"), "error": name not in self.results})
        if path.endswith("/unload"):
            self.gpu.append((service, "unload"))
            return httpx.Response(200, json={"unloaded": []})
        if request.method == "POST":
            share = request.headers.get("x-share-gpu")
            self.gpu.append((service, share))
            if self.full(service, share):
                message = "The GPU ran out of memory. Try a shorter text."
                return httpx.Response(503, json={"error": {"message": message}} if service == "qwen-chat" else {"detail": message})
        if path == "/v1/chat/completions" and b'"addressee"' in body:
            self.choosing.append(json.loads(body))
            names = self.addressed.pop(0) if self.addressed else []
            text = json.dumps({"characters": names if isinstance(names, list) else [names]})
            return httpx.Response(200, text=f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\ndata: [DONE]\n\n")
        if path == "/v1/chat/completions" and b'"scene_step"' in body:
            self.directing.append(json.loads(body))
            text = json.dumps(dict(zip(("narration", "next", "cue"), self.steps.pop(0)))) if self.steps else "{}"
            return httpx.Response(200, text=f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\ndata: [DONE]\n\n")
        if path == "/v1/chat/completions":
            self.chats.append(json.loads(body))
            text = self.answers.pop(0) if self.answers else answer(f"Reply {len(self.chats)}")
            if isinstance(text, list):
                assert self.chats[-1]["tools"] and "response_format" not in self.chats[-1]
                deltas = [{"content": "Let me see."}]
                for i, (name, arguments) in enumerate(text):  # the arguments come in pieces, as from a real model
                    deltas += [{"tool_calls": [{"index": i, "id": "x", "function": {"name": name, "arguments": arguments[:5]}}]},
                               {"tool_calls": [{"index": i, "function": {"arguments": arguments[5:]}}]}]
                return httpx.Response(200, text="".join(f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n" for d in deltas) + "data: [DONE]\n\n")
            pieces = [text[i:i + 20] for i in range(0, len(text), 20)]
            lines = [json.dumps({"choices": [{"delta": {"content": p}}]}) for p in pieces]
            return httpx.Response(200, text="".join(f"data: {x}\n\n" for x in (*lines, "[DONE]")) if text != "cut" else "data: {}\n\n")
        if path.endswith("/voices"):
            return httpx.Response(200, json=[{"id": i, "kind": k} for i, k in self.voices[service]])
        if path.endswith("/transcribe"):
            self.transcribed.append(service)
            return httpx.Response(200, json={"text": " Hello there. "})
        self.speech.append((path, body.decode("utf-8")))
        return httpx.Response(200, content=WAV)

    def _file(self, method, path, body, headers):
        file_id, what = re.fullmatch(r"/api/qwen-chat/files(?:/([^/]+))?(?:/(keep|parts))?", path).groups()
        if method == "POST" and not file_id:
            name = re.search(rb'filename="([^"]+)"', body)[1].decode()
            if name.endswith(".zip"):
                return httpx.Response(415, json={"detail": "This file has no text"})
            picture = name.endswith(".png")
            file = {"id": uuid.uuid4().hex + (".png" if picture else ""), "name": name, "kind": "image" if picture else "document", "type": "", "size": 4, "note": ""}
            self.files[file["id"]] = file
            return httpx.Response(200, json=file)
        if file_id not in self.files:
            return httpx.Response(404, json={"detail": f"No file {file_id}"})
        file = self.files[file_id]
        if what == "keep":
            self.kept.add(file_id)
            return httpx.Response(200, json=file)
        if what == "parts":
            return httpx.Response(200, json=[{"type": "image_url", "image_url": {"url": f"file://{file_id}"}}] if file["kind"] == "image" else
                                  [{"type": "text", "text": f'<document name="{file["name"]}">\nDear Mara\n</document>\n'}])
        if method == "DELETE":
            del self.files[file_id]
            return httpx.Response(200, json={"deleted": True})

        async def content():
            yield b"1234"

        return httpx.Response(200, content=content(), headers={"content-type": "image/png", "x-secret": "1"})


SCENE = ("title", "style", "situation", "user", "greeting", "learns")


class Client(TestClient):
    def make(self, **profile):
        """A character. Returns the id of its first chat, whose scene can be given too."""
        chat = {k: profile.pop(k) for k in SCENE if k in profile}
        return self.post("/api/characters", json={"name": "Mara", "chat": chat, **profile}).json()["chats"][0]["id"]

    def owner(self, chat_id):
        return self.get(f"/api/chats/{chat_id}").json()["character_id"]

    def memories(self, chat_id):
        return self.get(f"/api/characters/{self.owner(chat_id)}/memories").json()

    def say(self, chat_id, text, **more):
        r = self.post(f"/api/chats/{chat_id}/messages", json={"text": text, "wait": True, **more})
        assert r.status_code == 201, r.text
        return r.json()

    def upload(self, name="cat.png"):
        r = self.post("/api/files", files={"file": (name, b"1234")})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def until(self, chat_id, state):
        end = time.time() + 5
        while (now := self.get(f"/api/chats/{chat_id}/messages").json())["state"] != state:
            assert time.time() < end, now
            time.sleep(0.01)
        return now


@pytest.fixture()
def gateway():
    return Gateway()


@pytest.fixture()
def settings(tmp_path):
    return Settings("http://gateway", tmp_path / "data", tmp_path / "outputs")


@pytest.fixture()
def client(gateway, settings):
    with Client(create_app(settings, gateway)) as c:
        yield c
