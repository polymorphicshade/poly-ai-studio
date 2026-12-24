"""Unloading the models to free the GPU (POST /api/unload)."""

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
