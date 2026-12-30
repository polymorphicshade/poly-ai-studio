import asyncio
import json

import httpx2 as httpx
import pytest
from model import FakeModel

from studio_common.agent import Agent, Settings, ToolError, tool
from studio_common.attachments import Attached
from studio_common.chats import Chat, NotFound
from studio_common.runs import Busy, Job, Runs


class Counting(Job):
    """Its only tool counts, up to three."""

    def __init__(self):
        self.count, self.ended = 0, []

    async def begin(self):
        return "Count.", [tool("count", "Counts")], [{"type": "text", "text": f"It is {self.count}."}]

    async def use(self, name, given, report):
        if self.count == 3:
            raise ToolError("That is enough")
        self.count += 1
        report(step={"kind": "do", "text": f"Count to {self.count}", "ok": True})
        return str(self.count)

    async def end(self, entry):
        self.ended.append(entry["text"])
        entry["count"] = self.count


@pytest.fixture()
def model():
    return FakeModel()


def play(model, folder, script, **settings):
    async def run():
        agent = Agent("http://gateway:8090", model.client())
        chat = Chat(folder, Settings(**settings))
        await script(Runs(agent), chat)
        await agent.close()
        return chat

    return asyncio.run(run())


async def until_idle(runs, key="a"):
    while not runs.is_idle(key):
        await asyncio.sleep(0.01)


def test_a_request(model, tmp_path):
    model.answers = [["I count.", ("count", {})], [("count", {}), ("count", {})], [("count", {})], "It is three."]
    job = Counting()

    async def script(runs, chat):
        runs.ask("a", chat, "Count to four", [Attached("list.txt", ["1 2 3 4"]), Attached("a.png", [b"jpeg"], True)], job)
        with pytest.raises(Busy):
            runs.ask("a", chat, "And again", [], job)
        await until_idle(runs)
        assert runs.status("a")["state"] == "idle" and runs.status("a")["error"] is None

    chat = play(model, tmp_path / "chat", script)
    asked, answer = chat.entries
    assert asked["files"] == ["list.txt"] and chat.image(asked["images"][0]).read_bytes() == b"jpeg"
    assert answer["text"] == "It is three." and answer["count"] == 3 and job.ended == ["It is three."] and answer["tokens"] == {"input": 400, "output": 80}
    assert [s["text"] for s in answer["steps"]] == ["I count.", "Count to 1", "Count to 2", "Count to 3"]
    first, *_, last = [r.body for r in model.requests]
    said = [b.get("text") for b in first["messages"][0]["content"]]
    assert said[0] == "It is 0." and '<file name="list.txt">' in said and said[-1] == "<request>\nCount to four\n</request>"
    assert first["model"] == "qwen" and first["output_config"] == {"effort": "medium"} and first["system"] == "Count."
    refused = last["messages"][-1]["content"][0]
    assert refused["is_error"] and refused["content"] == "That is enough"

    again = Chat(tmp_path / "chat")
    assert json.loads(json.dumps(chat.entries)) == again.entries and "with list.txt, pictures" in again.earlier({})[0]["text"]
    with pytest.raises(NotFound):
        again.image("../chat")
    again.clear()
    assert not Chat(tmp_path / "chat").entries and not list((tmp_path / "chat").rglob("*.jpg"))


def test_stopping_keeps_what_was_done(model, tmp_path):
    job, waiting = Counting(), asyncio.Event()

    async def forever():
        waiting.set()
        await asyncio.sleep(60)

    model.answers = [[("count", {})], forever]

    async def script(runs, chat):
        runs.ask("a", chat, "Count", [], job)
        await waiting.wait()
        other = Chat(tmp_path / "other")
        runs.ask("b", other, "Count, too", [], Counting())
        await asyncio.sleep(0.02)
        assert runs.status("b")["state"] == "waiting"
        await runs.stop("b")
        await runs.stop("a")
        assert [e.get("error") for e in other.entries] == [None, "Stopped"]

    chat = play(model, tmp_path / "chat", script)
    assert chat.entries[1]["error"] == "Stopped" and chat.entries[1]["count"] == 1 and job.ended == [""]


def test_what_goes_wrong_is_said(model, tmp_path):
    model.answers = [httpx.Response(400, json={"error": {"message": "context is full"}}), ("refusal", "No"), ("max_tokens", "It is"), [("count", {})]]

    async def script(runs, chat):
        for _ in range(4):
            runs.ask("a", chat, "Count", [], Counting())
            await until_idle(runs)

    chat = play(model, tmp_path, script, steps=1)
    errors = [e["error"] for e in chat.entries[1::2]]
    assert "can't hold any more" in errors[0] and "declined" in errors[1] and "cut off" in errors[2] and "isn't finished after 1 steps" in errors[3]


def test_settings():
    settings = Settings(provider="anthropic", model="claude-opus-5-6")
    assert settings.changed({"effort": "high"}).model == "claude-opus-5-6" and settings.changed({"provider": "local"}).model == ""
    for wrong in ({"provider": "openrouter"}, {"steps": 0}, {"colour": "red"}):
        with pytest.raises(ValueError):
            settings.changed(wrong)
    assert Settings(model="https://huggingface.co/a/b/blob/main/big%20one.gguf").who == "big one"
    request = Agent._request(settings, "x", [])
    assert request["fallbacks"] == "default" and request["cache_control"] == {"type": "ephemeral"} and request["max_tokens"] == 64_000
