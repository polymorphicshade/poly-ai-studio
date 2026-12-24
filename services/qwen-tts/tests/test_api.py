import io
import json
from urllib.parse import unquote

import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from poly_tts.api import create_app

from .conftest import make_wav


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine))


def meta(res):
    return json.loads(unquote(res.headers["X-TTS-Metadata"]))


def assert_wav(res):
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "audio/wav"
    data, sr = sf.read(io.BytesIO(res.content))
    assert sr == 24000 and len(data) > 0


def test_info_and_voices(client):
    info = client.get("/api/info").json()
    assert "English" in info["languages"] and "emotion" in info["controls"]
    assert info["voice_counts"]["native"] == 9
    voices = client.get("/api/voices").json()
    assert len(voices) >= 49
    assert all(v["language"] == "Japanese" for v in client.get("/api/voices", params={"language": "japanese"}).json())
    assert client.get("/api/voices/aiden").json()["name"] == "Aiden"
    assert client.get("/api/voices/nope").status_code == 404


def test_design(client):
    res = client.post("/api/tts/design", json={
        "text": "Hello", "voice_description": "Deep male narrator", "controls": {"emotion": "calm"},
        "generation": {"seed": 1, "temperature": 0.8},
    })
    assert_wav(res)
    assert meta(res)["instruct"] == "Deep male narrator. Speak in a calm, relaxed tone."


def test_control(client):
    res = client.post("/api/tts/control", json={
        "text": "No way! [pause 300ms] Really?", "voice_id": "sohee",
        "controls": {"emotion": "panic", "intensity": "extreme", "delivery": "shouting"},
    })
    assert_wav(res)
    assert meta(res)["segments"] == 2


def test_validation_errors(client):
    assert client.post("/api/tts/control", json={"text": "x", "controls": {"emotion": "meh"}, "voice_id": "aiden"}).status_code == 422
    assert client.post("/api/tts/control", json={"text": "x"}).status_code == 400
    assert client.post("/api/tts/voice", json={"text": "x", "voice_id": "ghost"}).status_code == 404
    assert client.post("/api/tts/voice", json={"text": "x", "voice_id": "aiden", "language": "Klingon"}).status_code == 400


def test_voice_and_style(client):
    assert_wav(client.post("/api/tts/voice", json={"text": "Hi", "voice_id": "british_butler", "language": "en"}))
    res = client.post("/api/tts/style", json={"text": "Hi", "voice_id": "serena", "instruct": "sound incredulous"})
    assert_wav(res)
    assert meta(res)["instruct"] == "sound incredulous"


def test_clone_and_cross_lingual(client):
    files = {"ref_audio": ("ref.wav", make_wav(4), "audio/wav")}
    res = client.post("/api/tts/clone", data={"text": "Cloned", "ref_text": "reference words",
                                              "generation": json.dumps({"seed": 3})}, files=files)
    assert_wav(res)
    res = client.post("/api/tts/cross-lingual", data={"text": "Hola", "target_language": "es", "ref_text": "hi"}, files=files)
    assert_wav(res)
    assert meta(res)["language"] == "Spanish"
    res = client.post("/api/tts/cross-lingual", data={"text": "Hola", "target_language": "es", "voice_id": "aiden"})
    assert_wav(res)


def test_clone_rejects_short_and_bad_audio(client):
    short = client.post("/api/tts/clone", data={"text": "x"}, files={"ref_audio": ("r.wav", make_wav(1), "audio/wav")})
    assert short.status_code == 400 and "at least" in short.json()["detail"]
    junk = client.post("/api/tts/clone", data={"text": "x"}, files={"ref_audio": ("r.wav", b"not audio", "audio/wav")})
    assert junk.status_code == 400
    bad_gen = client.post("/api/tts/clone", data={"text": "x", "generation": "{\"top_p\": 5}"},
                          files={"ref_audio": ("r.wav", make_wav(4), "audio/wav")})
    assert bad_gen.status_code == 422


def test_save_use_delete_voice(client):
    res = client.post("/api/voices", data={"name": "Studio Me", "ref_text": "words", "language": "English"},
                      files={"ref_audio": ("me.wav", make_wav(6), "audio/wav")})
    assert res.status_code == 201
    vid = res.json()["id"]
    assert vid in {v["id"] for v in client.get("/api/voices", params={"kind": "cloned"}).json()}
    assert_wav(client.post("/api/tts/voice", json={"text": "Mine", "voice_id": vid}))
    assert client.post("/api/tts/style", json={"text": "x", "voice_id": vid, "instruct": "angry"}).status_code == 400
    assert client.delete(f"/api/voices/{vid}").status_code == 204
    assert client.delete(f"/api/voices/{vid}").status_code == 404


def test_generation_option_descriptions(client):
    from dataclasses import fields

    from poly_tts.backends import GenerationParams

    opts = client.get("/api/info").json()["generation_options"]
    assert list(opts) == [f.name for f in fields(GenerationParams)]
    for opt in opts.values():
        assert opt["label"] and len(opt["description"]) > 40
        assert {"min", "max", "step", "default"} <= set(opt)
    schema = client.get("/openapi.json").json()["components"]["schemas"]["GenerationOptions"]["properties"]
    assert "Default: 0.9." in schema["temperature"]["description"]


def test_every_way_to_speak_takes_equally_long_texts(client):
    clip = {"ref_audio": ("a.wav", make_wav(4), "audio/wav")}
    long, too_long = "a" * 20_000, "a" * 20_001
    for path, more in (("voice", {"voice_id": "aiden"}), ("control", {"voice_id": "aiden"}), ("style", {"voice_id": "aiden", "instruct": "Sad"}),
                       ("design", {"voice_description": "Deep"})):
        assert [client.post(f"/api/tts/{path}", json={"text": t, **more}).status_code for t in (long, too_long)] == [200, 422], path
    for path, more in (("clone", {}), ("cross-lingual", {"target_language": "French"}), ("styled-clone", {})):
        assert [client.post(f"/api/tts/{path}", data={"text": t, **more}, files=clip).status_code for t in (long, too_long)] == [200, 422], path


def test_the_answer_names_the_seed(client):
    import json
    from urllib.parse import unquote

    def details(**more):
        res = client.post("/api/tts/voice", json={"text": "Hi", "voice_id": "aiden", **more})
        return json.loads(unquote(res.headers["x-tts-metadata"]))

    assert details(generation={"seed": 7})["seed"] == 7 and "seed" not in details()


def test_voices_with_long_names_are_kept_apart(client):
    ids = [client.post("/api/voices", data={"name": "A" * 45 + end}, files={"ref_audio": ("a.wav", make_wav(4), "audio/wav")}).json()["id"] for end in (" one", " two")]
    assert client.get(f"/api/voices/{ids[1]}").json()["name"].endswith("two")
    assert client.delete(f"/api/voices/{ids[1]}").status_code == 204
    assert [v["id"] for v in client.get("/api/voices", params={"kind": "cloned"}).json()] == ids[:1]
