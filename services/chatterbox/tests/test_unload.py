"""Unloading the models to free the GPU (POST /api/unload)."""

import sys
import threading

import pytest
from fastapi.testclient import TestClient

from poly_chatterbox.activity import BusyError
from poly_chatterbox.api import create_app
from poly_chatterbox.cli import main


def speak(engine):
    return engine.turbo("Hello there")


MODEL = "turbo"


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine))


@pytest.fixture
def blocked(engine, monkeypatch):
    """A request that keeps running until the test sets the returned event."""
    started, release, original = threading.Event(), threading.Event(), engine.backend.synthesize

    def slow(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(engine.backend, "synthesize", slow)
    thread = threading.Thread(target=speak, args=(engine,))
    thread.start()
    assert started.wait(10)
    yield release
    release.set()
    thread.join(10)


def test_unload_frees_models_and_they_load_again(client, engine):
    assert client.post("/api/unload").json() == {"unloaded": [], "vram": None}
    speak(engine)
    assert client.post("/api/unload").json()["unloaded"] == [MODEL]
    speak(engine)
    assert engine.unload()["unloaded"] == [MODEL]


def test_unload_is_refused_while_a_request_runs(client, engine, blocked):
    res = client.post("/api/unload")
    assert res.status_code == 409 and "in use" in res.json()["detail"]
    with pytest.raises(BusyError):
        engine.unload()
    assert engine.backend.loaded == {}  # the request hasn't got to its model yet


def test_unload_can_wait_for_the_request(client, engine, blocked):
    results = []
    waiter = threading.Thread(target=lambda: results.append(client.post("/api/unload", params={"wait": True}).json()))
    waiter.start()
    waiter.join(0.3)
    assert waiter.is_alive() and not results
    blocked.set()
    waiter.join(10)
    assert results[0]["unloaded"] == [MODEL]


def test_a_failed_request_does_not_block_unloading(engine):
    with pytest.raises(ValueError):
        engine.turbo("")
    assert engine.unload()["unloaded"] == []


def test_cli_unload_needs_a_server(engine, capsys):
    assert main(["--backend", "mock", "unload"]) != 0
    assert "--server" in capsys.readouterr().err


def test_running_out_of_gpu_memory(client, engine, monkeypatch):
    class OutOfMemoryError(RuntimeError):
        pass

    def full(*args, **kwargs):
        raise OutOfMemoryError("CUDA out of memory. Tried to allocate 2.00 GiB")

    freed = []
    monkeypatch.setattr(engine.backend, "synthesize", full)
    monkeypatch.setattr(engine.backend, "free_memory", lambda: freed.append(1))
    res = client.post("/api/tts/turbo", data={"text": "Hello"})
    assert res.status_code == 503 and "ran out of memory" in res.json()["detail"] and freed == [1]
    assert engine.unload()["unloaded"] == []  # nothing counts as running any more


def test_the_status_does_not_touch_the_gpu(monkeypatch):
    """A process that asks CUDA for the GPU's name takes a few hundred MB of it, and the gateway asks every few seconds."""
    import types

    from poly_chatterbox.backends.chatterbox import ChatterboxBackend

    def refuse(*args):
        raise AssertionError("claims GPU memory")

    cuda = types.SimpleNamespace(is_available=lambda: True, is_initialized=lambda: False, get_device_name=refuse, mem_get_info=refuse)
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=cuda))
    backend = object.__new__(ChatterboxBackend)
    backend._models, backend._aux, backend.settings = {}, {}, types.SimpleNamespace(device="cuda")
    assert backend.status()["loaded"] == [] and backend.vram() is None
