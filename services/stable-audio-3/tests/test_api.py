import json
from pathlib import Path

import numpy as np
import pytest

from poly_stable_audio.api import create_app

from .conftest import make_wav, read

RATE = 44100


def wav(**kwargs):
    return {"audio": ("clip.wav", make_wav(**kwargs), "audio/wav")}


def test_generate(client, engine):
    audio, meta = read(client.post("/api/audio/generate", data={"prompt": "TrackType: SFX, thunder", "duration": 2.5, "seed": 7}))
    assert len(audio) == round(2.5 * RATE) and audio.any()
    assert meta["mode"] == "generate" and meta["model"] == "small-sfx" and meta["seed"] == 7 and meta["steps"] == 8
    assert meta["duration"] == 2.5 and meta["prompt"] == "TrackType: SFX, thunder" and meta["warnings"] == []
    _, other = read(client.post("/api/audio/generate", data={"prompt": "rain", "model": "medium", "duration": 300, "steps": 12}))
    assert other["model"] == "medium" and other["steps"] == 12 and isinstance(other["seed"], int)
    assert engine.backend.calls[-1].source is None


@pytest.mark.parametrize("data, status, reason", [
    ({"prompt": "  "}, 400, "Describe"),
    ({"prompt": "x", "duration": 121}, 400, "Medium can do it"),
    ({"prompt": "x", "duration": 381, "model": "medium"}, 400, "380 seconds"),
    ({"prompt": "x", "model": "large"}, 400, "small-sfx, small-music, medium"),
    ({"prompt": "x", "duration": 0.5}, 422, "duration"),
    ({"prompt": "x", "steps": 0}, 422, "steps"),
    ({}, 422, "prompt"),
])
def test_what_generate_refuses(client, data, status, reason):
    r = client.post("/api/audio/generate", data=data)
    assert r.status_code == status and reason in r.text


def test_transform(client, engine):
    audio, meta = read(client.post("/api/audio/transform", data={"prompt": "drums", "strength": 0.45}, files=wav(rate=16000, channels=1)))
    request = engine.backend.calls[-1]
    assert request.source.shape == (4 * RATE, 2) and request.strength == 0.45 and not request.regions
    assert len(audio) == 4 * RATE and meta["strength"] == 0.45
    assert client.post("/api/audio/transform", files=wav()).status_code == 200  # no description needed
    assert client.post("/api/audio/transform", data={"strength": 0}, files=wav()).status_code == 422
    assert client.post("/api/audio/transform", data={"prompt": "x"}).status_code == 422


def test_inpaint_only_changes_the_region(client, engine):
    audio, meta = read(client.post("/api/audio/inpaint", data={"prompt": "a click", "start": 1, "end": 2}, files=wav()))
    assert engine.backend.calls[-1].regions == [(1, 2)] and meta["regions"] == [[1, 2]]
    original = np.isclose(audio, 0.5, atol=1e-3).all(axis=1)
    assert original[:round(0.96 * RATE)].all() and original[round(2.04 * RATE):].all() and not original[RATE:2 * RATE].any()


def test_inpaint_regions(client, engine):
    def ask(regions, **data):
        return client.post("/api/audio/inpaint", data={"regions": json.dumps(regions), **data}, files=wav())

    _, meta = read(ask([{"start": 3, "end": 9}, {"start": 0.5, "end": 1}, {"start": 0.8, "end": 1.5}]))
    assert meta["regions"] == [[0.5, 1.5], [3, 4]]  # joined, sorted and cut at the end
    _, meta = read(client.post("/api/audio/inpaint", data={"start": 3}, files=wav()))
    assert meta["regions"] == [[3, 4]]
    for bad in ([], [{"start": 5, "end": 6}], [{"start": 2, "end": 1}], [{"start": -1, "end": 1}], [{"from": 1}], "x"):
        assert ask(bad).status_code == 400, bad


def test_extend(client, engine):
    audio, meta = read(client.post("/api/audio/extend", data={"seconds": 3}, files=wav(seconds=2.5)))
    request = engine.backend.calls[-1]
    assert request.seconds == 5.5 and request.regions == [(2.5, 5.5)] and meta["added"] == 3 and meta["duration"] == 5.5
    original = np.isclose(audio, 0.5, atol=1e-3).all(axis=1)
    assert original[:round(2.46 * RATE)].all() and not original[round(2.51 * RATE):].any()
    r = client.post("/api/audio/extend", data={"seconds": 119}, files=wav())
    assert r.status_code == 400 and "The recording and what is added (123.0 s) is too long for Small SFX" in r.json()["detail"]


def test_files_that_are_not_audio(client):
    for data in (b"", b"hello"):
        r = client.post("/api/audio/transform", files={"audio": ("x.wav", data, "audio/wav")})
        assert r.status_code == 400 and "audio" in r.json()["detail"]


def test_info(client):
    info = client.get("/api/info").json()
    assert info["backend"]["loaded"] == [] and info["default_model"] == "small-sfx"
    assert [m["id"] for m in info["models"]] == ["small-sfx", "small-music", "medium"]
    assert all(m["downloaded"] and m["page"].startswith("https://huggingface.co/stabilityai/") for m in info["models"])
    assert client.get("/api/health").json() == {"status": "ok"}


def test_the_saved_description_is_current(client):
    """It documents the service in AI Studio while it isn't running. Update it: uv run stable-audio openapi > openapi.json"""
    saved = json.loads((Path(__file__).parents[1] / "openapi.json").read_text(encoding="utf-8"))
    # Not compared: how FastAPI words its own parts, which differs from version to version.
    ours = lambda doc: {path: {method: (op.get("description"), sorted(op.get("responses", {}))) for method, op in item.items()} for path, item in doc["paths"].items()}
    assert ours(saved) == ours(create_app().openapi())
