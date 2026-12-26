"""Following a request by the id it comes with, and stopping it at its next step."""

import threading

import pytest
from fastapi.testclient import TestClient

from poly_stable_audio.api import create_app
from poly_stable_audio.progress import Cancelled, Progress, _current, part, report, watching

METHOD, PATH = "generate", "/api/audio/generate"
BODY = {"data": {"prompt": "rain", "duration": 1}}
WITH_ID = {"X-Job-Id": "j1"}


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine))


@pytest.fixture
def running(client, engine, monkeypatch):
    """A request that is at step 2 of 5 until the test sets ``go``; then come the answers of the thread."""
    started, go, original, answers = threading.Event(), threading.Event(), getattr(engine.backend, METHOD), []

    def slow(*args, **kwargs):
        report(2, 5, "Working")
        started.set()
        assert go.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(engine.backend, METHOD, slow)
    thread = threading.Thread(target=lambda: answers.append(client.post(PATH, headers=WITH_ID, **BODY)))
    thread.start()
    assert started.wait(10)

    def finish():
        go.set()
        thread.join(10)
        return answers[0]
    yield finish
    finish()


def test_how_far_it_is(client, running):
    assert client.get("/api/progress/j1").json() == {"step": 2, "total": 5, "message": "Working"}
    assert running().status_code == 200
    assert client.get("/api/progress/j1").status_code == 404


def test_stop(client, engine, running):
    assert client.delete("/api/progress/j1").json() == {"running": True}
    r = running()
    assert r.status_code == 499 and "cancelled" in r.json()["detail"]
    assert client.post("/api/unload").status_code == 200  # nothing is in use any more
    assert client.post(PATH, **BODY).status_code == 200


def test_stopped_before_it_came(client):
    assert client.delete("/api/progress/j1").json() == {"running": False}
    assert client.post(PATH, headers=WITH_ID, **BODY).status_code == 499


class Module:
    """Has the hooks of a torch module."""

    def __init__(self):
        self.hooks = []

    def register_forward_pre_hook(self, hook):
        self.hooks.append(hook)
        return type("Handle", (), {"remove": lambda _: self.hooks.remove(hook)})()

    def __call__(self):
        for hook in self.hooks:
            hook(self, ())


def test_a_module_is_watched(monkeypatch):
    progress, module = Progress(), Module()
    token, steps = _current.set(progress), []
    try:
        with watching(type("Model", (), {"inner": module}), "inner", steps.append):
            threading.Thread(target=module).start()  # some do their work in another thread
            module()
            progress.cancelled = True
            with pytest.raises(Cancelled):
                module()
        assert not module.hooks and steps == [progress] * 2
        progress.cancelled = False
        with part(1, 2, "Take 2 of 2"):
            report(1, 4, "Speaking")
            assert progress.about() == {"step": 5, "total": 8, "message": "Take 2 of 2 · Speaking"}
    finally:
        _current.reset(token)
    with watching(None, "inner"):  # not every version of a model has it
        pass
