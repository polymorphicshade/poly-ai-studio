import json
from pathlib import Path

import pytest

from poly_ace_step.api import create_app
from poly_ace_step.engine import MAX_LYRICS_HEADER
from poly_ace_step.models import KEYS, MODELS, check_key

from .conftest import read, wav


def test_generate(client, engine):
    data = {"caption": "warm folk, female voice", "lyrics": "[Verse]\nHello", "language": "en", "key": "f# Minor", "seed": 7}
    audio, meta = read(client.post("/api/music/generate", data=data))
    request = engine.backend.calls[-1]
    assert request.plan and request.song.key == "F# minor" and request.song.seconds is None and request.reference is None
    assert (request.model, request.steps, request.guidance, request.shift) == ("turbo", 8, 1.0, 3.0)
    assert meta["mode"] == "generate" and meta["seed"] == 7 and meta["bpm"] == 120 and meta["key"] == "F# minor"  # the tempo is the planner's
    assert meta["lyrics"] == "[Verse]\nHello" and meta["duration"] == 30 and len(audio) == 30 * 48000 and meta["warnings"] == []


def test_generate_without_the_planner(client, engine):
    _, meta = read(client.post("/api/music/generate", data={"caption": "techno", "instrumental": True, "plan": False, "duration": 15, "model": "sft"}))
    request = engine.backend.calls[-1]
    assert not request.plan and request.song.lyrics == "[Instrumental]" and (request.steps, request.guidance, request.shift) == (50, 7.0, 1.0)
    assert meta["duration"] == 15 and meta["bpm"] is None and engine.backend.status()["loaded"] == ["sft"]
    _, meta = read(client.post("/api/music/generate", data={"caption": "techno", "plan": False}))
    assert meta["duration"] == 120 and "2 minutes" in meta["warnings"][1] and "instrumental" in meta["warnings"][0]


def test_a_reference(client, engine):
    read(client.post("/api/music/generate", data={"caption": "jazz"}, files=wav("reference")))
    assert engine.backend.calls[-1].reference[0].shape == (12 * 16000, 2)


@pytest.mark.parametrize("data, status, reason", [
    ({}, 400, "Describe"),
    ({"caption": "x", "duration": 5}, 422, "duration"),
    ({"caption": "x", "bpm": 500}, 422, "bpm"),
    ({"caption": "x" * 513}, 422, "caption"),
    ({"caption": "x", "key": "H major"}, 400, "F# minor"),
    ({"caption": "x", "time_signature": "5"}, 400, "3/4"),
    ({"caption": "x", "language": "xx"}, 400, "Unknown language"),
    ({"caption": "x", "model": "huge"}, 400, "xl-turbo"),
])
def test_what_generate_refuses(client, data, status, reason):
    r = client.post("/api/music/generate", data=data)
    assert r.status_code == status and reason in r.text


def test_turbo_does_not_have_everything(client, engine):
    _, meta = read(client.post("/api/music/generate", data={"caption": "x", "lyrics": "y", "steps": 50, "guidance": 5}))
    assert engine.backend.calls[-1].steps == 8 and len(meta["warnings"]) == 2


def test_cover(client, engine):
    audio, meta = read(client.post("/api/music/cover", data={"caption": "jazz piano", "similarity": 0.7, "keep_sound": 0.1}, files=wav()))
    request = engine.backend.calls[-1]
    assert (request.similarity, request.keep_sound, request.plan) == (0.7, 0.1, False) and len(audio) == 12 * 48000
    assert meta["similarity"] == 0.7
    r = client.post("/api/music/cover", files=wav())
    assert r.status_code == 400 and "style" in r.json()["detail"]


def test_repaint(client, engine):
    _, meta = read(client.post("/api/music/repaint", data={"caption": "guitar solo", "start": 3, "end": 60}, files=wav()))
    assert (engine.backend.calls[-1].start, engine.backend.calls[-1].end) == (3, 12) and meta["end"] == 12
    read(client.post("/api/music/repaint", files=wav()))
    assert (engine.backend.calls[-1].start, engine.backend.calls[-1].end) == (0, 12)
    for start, end in ((20, 30), (5, 5.5), (5, 2)):
        assert client.post("/api/music/repaint", data={"start": start, "end": end}, files=wav()).status_code == 400


def test_extend(client, engine):
    _, meta = read(client.post("/api/music/extend", data={"seconds": 8}, files=wav()))
    assert (engine.backend.calls[-1].start, engine.backend.calls[-1].end) == (12, 20) and meta["duration"] == 20 and meta["added"] == 8
    r = client.post("/api/music/extend", data={"seconds": 595}, files=wav())
    assert r.status_code == 400 and "600 seconds together" in r.json()["detail"]


def test_tracks_need_a_base_model(client, engine):
    read(client.post("/api/music/extract", data={"track": "vocals"}, files=wav()))
    assert engine.backend.calls[-1].model == "base" and engine.backend.calls[-1].tracks == ["vocals"]
    read(client.post("/api/music/add", data={"track": "drums", "caption": "tight funk", "model": "xl-base"}, files=wav()))
    assert engine.backend.calls[-1].model == "xl-base" and engine.backend.calls[-1].song.caption == "tight funk"
    _, meta = read(client.post("/api/music/complete", data={"tracks": "drums, bass", "caption": "funk"}, files=wav()))
    assert engine.backend.calls[-1].tracks == ["drums", "bass"] == meta["tracks"] and engine.backend.calls[-1].song.seconds == 12
    r = client.post("/api/music/extract", data={"track": "vocals", "model": "turbo"}, files=wav())
    assert r.status_code == 400 and "Base and Base XL can" in r.json()["detail"]
    assert "backing_vocals" in client.post("/api/music/extract", data={"track": "kazoo"}, files=wav()).json()["detail"]
    assert client.post("/api/music/complete", data={"tracks": " , "}, files=wav()).status_code == 400


def test_recordings_that_do_not_work(client):
    for reason, files in (("silent", wav(level=0)), ("0.5 s", wav(seconds=0.5)), ("read", {"audio": ("x.wav", b"hello", "audio/wav")}),
                          ("601.0 s", wav(seconds=601, rate=8000, channels=1))):
        r = client.post("/api/music/extract", data={"track": "vocals"}, files=files)
        assert r.status_code == 400 and reason in r.json()["detail"], reason


def test_write(client, engine):
    song = client.post("/api/write", json={"idea": "a rainy evening", "language": "de"}).json()
    assert song["caption"].startswith("a rainy evening") and "[Verse]" in song["lyrics"] and song["language"] == "de" and not song["instrumental"]
    assert song["duration"] == 60 and song["bpm"] == 96 and engine.backend.status()["loaded"] == ["planner"]
    again = {k: v for k, v in song.items() if k in ("caption", "lyrics", "language", "bpm", "key", "time_signature", "duration")}
    read(client.post("/api/music/generate", data=again))  # its answer is what generate takes
    assert client.post("/api/write", json={"idea": "rain", "instrumental": True}).json()["instrumental"]
    assert client.post("/api/write", json={"idea": " "}).status_code == 400
    assert client.post("/api/write", json={"idea": "x", "language": "xx"}).status_code == 400


def test_improve(client, engine, monkeypatch):
    song = client.post("/api/improve", json={"caption": "rock", "bpm": 140}).json()
    assert song["bpm"] == 140 and song["key"] == "G major" and "detailed" in song["caption"]
    assert client.post("/api/improve", json={}).status_code == 400
    from poly_ace_step.backends import Song

    monkeypatch.setattr(engine.backend, "improve", lambda s: Song("c", "l", "xx", 999, "H flat", "5/4", 2000))
    song = client.post("/api/improve", json={"caption": "rock"}).json()  # nonsense from the planner doesn't get through
    assert (song["language"], song["bpm"], song["key"], song["time_signature"], song["duration"]) == (None, None, "", "", 600)


def test_long_lyrics_fit_in_the_header(client):
    r = client.post("/api/music/generate", data={"caption": "x", "lyrics": "歌" * 4096})
    _, meta = read(r)
    assert len(r.headers["x-tts-metadata"]) < MAX_LYRICS_HEADER + 2000 and meta["lyrics"].endswith("…")


def test_info(client):
    info = client.get("/api/info").json()
    assert info["default_model"] == "turbo" and [m["id"] for m in info["models"]] == list(MODELS)
    can = {t for m in info["models"] for t in m["tasks"]}
    assert {f"/api/music/{t}" for t in can} == {p for p in create_app().openapi()["paths"] if p.startswith("/api/music/")}
    assert all(check_key(k) == k for k in KEYS)


def test_the_saved_description_is_current():
    """It documents the service in AI Studio while it isn't running. Update it: uv run ace-step openapi > openapi.json"""
    saved = json.loads((Path(__file__).parents[1] / "openapi.json").read_text(encoding="utf-8"))
    # Not compared: how FastAPI words its own parts, which differs from version to version.
    ours = lambda doc: {path: {method: (op.get("description"), sorted(op.get("responses", {}))) for method, op in item.items()} for path, item in doc["paths"].items()}
    assert ours(saved) == ours(create_app().openapi())
