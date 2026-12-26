"""Unloading the models to free the GPU (POST /api/unload)."""

import threading

import pytest

from poly_ace_step.activity import BusyError
from poly_ace_step.backends import Song
from poly_ace_step.config import Settings
from poly_ace_step.engine import Engine


@pytest.fixture
def blocked(engine, monkeypatch):
    """A request that keeps running until the test sets the returned event."""
    started, release, original = threading.Event(), threading.Event(), engine.backend.make

    def slow(request):
        started.set()
        assert release.wait(10)
        return original(request)

    monkeypatch.setattr(engine.backend, "make", slow)
    thread = threading.Thread(target=engine.generate, args=(Song("rain"),))
    thread.start()
    assert started.wait(10)
    yield release
    release.set()
    thread.join(10)


def test_unload(client, engine):
    assert client.post("/api/unload").json() == {"unloaded": [], "vram": None}
    engine.generate(Song("rain"))
    assert client.get("/api/info").json()["backend"]["loaded"] == ["turbo", "planner"]
    assert client.post("/api/unload").json()["unloaded"] == ["turbo", "planner"]


def test_unload_while_a_request_runs(client, engine, blocked):
    r = client.post("/api/unload")
    assert r.status_code == 409 and "in use" in r.json()["detail"]
    with pytest.raises(BusyError):
        engine.unload()
    results = []
    waiter = threading.Thread(target=lambda: results.append(client.post("/api/unload?wait=true").json()))
    waiter.start()
    waiter.join(0.2)
    assert waiter.is_alive() and not results
    blocked.set()
    waiter.join(10)
    assert results[0]["unloaded"] == ["turbo", "planner"]


def test_running_out_of_gpu_memory(client, engine, monkeypatch):
    class OutOfMemoryError(RuntimeError):
        pass

    def full(request):
        raise OutOfMemoryError("CUDA out of memory")

    freed = []
    monkeypatch.setattr(engine.backend, "make", full)
    monkeypatch.setattr(engine.backend, "free_memory", lambda: freed.append(1))
    r = client.post("/api/music/generate", data={"caption": "rain"})
    assert r.status_code == 503 and "ran out of memory" in r.json()["detail"] and freed == [1]
    assert engine.unload()["unloaded"] == []


def test_a_typo_in_the_settings_shows_at_once():
    with pytest.raises(ValueError, match="xl-turbo"):
        Engine(Settings(backend="mock", model="huge"))
    with pytest.raises(ValueError, match="1.7b"):
        Engine(Settings(backend="mock", planner="7b"))
