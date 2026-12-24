import io
import json
from urllib.parse import unquote

import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from poly_chatterbox.api import create_app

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


def ref(seconds=6):
    return {"ref_audio": ("ref.wav", make_wav(seconds), "audio/wav")}


def test_info_and_voices(client):
    info = client.get("/api/info").json()
    assert info["languages"]["fr"] == "French" and "[laugh]" in info["event_tags"]
    assert info["voice_counts"] == {"builtin": 1, "sample": 24, "cloned": 0}
    assert set(info["models"]) == {"original", "turbo", "nano", "multilingual"}
    voices = client.get("/api/voices").json()
    assert len(voices) == 25 and "url" not in voices[0]
    assert [v["id"] for v in client.get("/api/voices", params={"language": "German"}).json()] == ["sample_de"]
    assert client.get("/api/voices/podcast").json()["kind"] == "sample"
    assert client.get("/api/voices/nope").status_code == 404


@pytest.mark.parametrize("path", ["/api/tts/original", "/api/tts/turbo", "/api/tts/nano"])
def test_english_models(client, path):
    assert_wav(client.post(path, data={"text": "Hello [pause 300ms] there"}))
    res = client.post(path, data={"text": "Cloned", "generation": json.dumps({"seed": 3, "temperature": 0.7})}, files=ref())
    assert_wav(res)
    assert meta(res)["voice"] == "upload" and meta(res)["mode"] == path.rsplit("/", 1)[1]
    assert_wav(client.post(path, data={"text": "Hi", "voice_id": "podcast"}))


def test_multilingual(client):
    res = client.post("/api/tts/multilingual", data={"text": "Bonjour", "language": "fr"})
    assert_wav(res)
    assert meta(res)["language"] == "fr" and meta(res)["voice"] == "sample_fr"
    res = client.post("/api/tts/multilingual", data={"text": "Hola", "language": "Spanish", "version": "v2"}, files=ref())
    assert_wav(res)
    assert meta(res)["model"] == "Chatterbox Multilingual v2"
    assert client.post("/api/tts/multilingual", data={"text": "x", "language": "xx"}).status_code == 400


def test_voice_conversion(client):
    src = {"source_audio": ("s.wav", make_wav(3), "audio/wav")}
    assert_wav(client.post("/api/vc", files=src))
    res = client.post("/api/vc", files={**src, "target_audio": ("t.wav", make_wav(6), "audio/wav")})
    assert_wav(res)
    assert meta(res)["voice"] == "upload"
    assert_wav(client.post("/api/vc", data={"target_voice_id": "sample_ja"}, files=src))
    assert client.post("/api/vc").status_code == 422


def test_validation_errors(client):
    short = client.post("/api/tts/turbo", data={"text": "x"}, files=ref(2))
    assert short.status_code == 400 and "at least" in short.json()["detail"]
    junk = client.post("/api/tts/turbo", data={"text": "x"}, files={"ref_audio": ("r.wav", b"not audio", "audio/wav")})
    assert junk.status_code == 400
    bad_gen = client.post("/api/tts/original", data={"text": "x", "generation": "{\"top_p\": 5}"})
    assert bad_gen.status_code == 422
    unknown_gen = client.post("/api/tts/original", data={"text": "x", "generation": "{\"speed\": 2}"})
    assert unknown_gen.status_code == 422
    assert client.post("/api/tts/original", data={"text": "x", "voice_id": "ghost"}).status_code == 404


def test_save_use_delete_voice(client):
    res = client.post("/api/voices", data={"name": "Studio Me", "language": "English"}, files=ref())
    assert res.status_code == 201
    vid = res.json()["id"]
    assert vid in {v["id"] for v in client.get("/api/voices", params={"kind": "cloned"}).json()}
    assert_wav(client.post("/api/tts/turbo", data={"text": "Mine", "voice_id": vid}))
    assert client.delete(f"/api/voices/{vid}").status_code == 204
    assert client.delete(f"/api/voices/{vid}").status_code == 404
    assert client.delete("/api/voices/default").status_code == 400


def test_watermark(client):
    res = client.post("/api/watermark", files={"audio": ("a.wav", make_wav(2), "audio/wav")})
    assert res.json() == {"score": 0.0, "watermarked": False}


def test_generation_option_descriptions(client):
    from dataclasses import fields

    from poly_chatterbox.backends import GenerationParams

    opts = client.get("/api/info").json()["generation_options"]
    assert list(opts) == [f.name for f in fields(GenerationParams)]
    for opt in opts.values():
        assert opt["label"] and len(opt["description"]) > 40 and opt["defaults"]
    schema = client.get("/openapi.json").json()["components"]["schemas"]["GenerationOptions"]["properties"]
    assert "Defaults: original 1.0, multilingual 1.0, turbo 0.95, nano 0.95." in schema["top_p"]["description"]


def test_markup_spans_via_api(client):
    res = client.post("/api/tts/multilingual", data={
        "text": "Bonjour [settings cfg_weight=0 temperature=0.6][voice: sample_de]Guten Tag[/voice][/settings]",
        "language": "fr"})
    assert_wav(res)
    assert meta(res)["voices"] == ["sample_fr", "sample_de"]
    bad = client.post("/api/tts/original", data={"text": "[settings exaggeration=9]x[/settings]"})
    assert bad.status_code == 400 and "out of range" in bad.json()["detail"]
    assert client.post("/api/tts/turbo", data={"text": "[voice: ghost]x[/voice]"}).status_code == 404


def test_prompts_crud(client):
    assert client.get("/api/prompts").json() == []
    body = {"name": "Dramatic Intro", "text": "Hi [settings exaggeration=0.9]there[/settings]", "mode": "multilingual",
            "language": "French", "version": "v3", "voice_id": "podcast",
            "generation": {"cfg_weight": 0.3, "seed": 5}}
    res = client.post("/api/prompts", json=body)
    assert res.status_code == 201
    saved = res.json()
    assert saved["id"] == "dramatic_intro" and saved["language"] == "fr" and saved["generation"] == {"cfg_weight": 0.3, "seed": 5}
    assert client.get("/api/prompts/dramatic_intro").json()["text"] == body["text"]
    # Same name: replaced, keeping the creation time.
    res = client.post("/api/prompts", json={**body, "text": "New text"})
    assert res.status_code == 200 and res.json()["text"] == "New text" and res.json()["created"] == saved["created"]
    assert [p["id"] for p in client.get("/api/prompts").json()] == ["dramatic_intro"]
    assert client.delete("/api/prompts/dramatic_intro").status_code == 204
    assert client.delete("/api/prompts/dramatic_intro").status_code == 404
    assert client.get("/api/prompts/dramatic_intro").status_code == 404


def test_prompts_with_similar_names_are_kept_apart(client):
    names = ["Intro", "Intro!", "こんにちは", "さようなら", "A" * 45 + " one", "A" * 45 + " two"]
    ids = [client.post("/api/prompts", json={"name": n, "text": f"text of {n}"}).json()["id"] for n in names]
    assert len(set(ids)) == len(names)
    assert {p["name"]: p["text"] for p in client.get("/api/prompts").json()} == {n: f"text of {n}" for n in names}
    for name, prompt_id in zip(names, ids):  # each can be found, replaced and removed on its own
        assert client.get(f"/api/prompts/{prompt_id}").json()["name"] == name
        res = client.post("/api/prompts", json={"name": name.lower(), "text": "new"})
        assert res.status_code == 200 and res.json()["id"] == prompt_id
    assert client.delete(f"/api/prompts/{ids[5]}").status_code == 204
    assert ids[4] in [p["id"] for p in client.get("/api/prompts").json()]


def test_prompts_validation(client):
    ok = {"name": "x", "text": "hi"}
    assert client.post("/api/prompts", json={**ok, "mode": "bogus"}).status_code == 422
    assert client.post("/api/prompts", json={**ok, "generation": {"speed": 2}}).status_code == 422
    assert client.post("/api/prompts", json={**ok, "voice_id": "ghost"}).status_code == 404
    assert client.post("/api/prompts", json={**ok, "language": "Klingon"}).status_code == 400
    assert client.post("/api/prompts", json={"name": "  ", "text": "hi"}).status_code == 400
    assert client.post("/api/prompts", json={"name": "x", "text": "   "}).status_code == 400


def test_prompt_dir_is_configurable(settings, tmp_path):
    from poly_chatterbox.backends.mock import MockBackend
    from poly_chatterbox.engine import Engine

    settings.prompts_path = str(tmp_path / "elsewhere")
    engine = Engine(settings, MockBackend())
    engine.save_prompt("Mounted", "hi")
    assert (tmp_path / "elsewhere" / "mounted.json").is_file()


def test_transcribe(client):
    res = client.post("/api/transcribe", data={"language": "French"}, files={"audio": ("a.wav", make_wav(2), "audio/wav")})
    body = res.json()
    assert res.status_code == 200 and body["text"] and body["language"] == "fr" and body["segments"][0]["start"] == 0.0
    auto = client.post("/api/transcribe", data={"language": "auto"}, files={"audio": ("a.wav", make_wav(2), "audio/wav")})
    assert auto.json()["language"] is None
    assert client.post("/api/transcribe").status_code == 422
    assert client.post("/api/transcribe", files={"audio": ("a.wav", b"junk", "audio/wav")}).status_code == 400


def test_presets(client):
    presets = client.get("/api/presets").json()
    assert {"happy", "sad", "angry"} <= {p["id"] for p in presets} and presets == client.get("/api/info").json()["presets"]
    res = client.post("/api/tts/original", data={"text": "Hi", "preset": "excited",
                                                 "generation": json.dumps({"temperature": 0.5})})
    assert_wav(res)
    assert meta(res)["preset"] == "excited"
    assert_wav(client.post("/api/tts/multilingual", data={"text": "Hola", "language": "es", "preset": "calm"}))
    assert_wav(client.post("/api/tts/turbo", data={"text": "Hi", "preset": "sad"}))
    bad = client.post("/api/tts/nano", data={"text": "Hi", "preset": "giddy"})
    assert bad.status_code == 400 and "Unknown emotion preset" in bad.json()["detail"]


def test_translate(client):
    res = client.post("/api/translate", data={"text": "Hello [laugh] there", "source": "en", "target": "French"})
    assert res.status_code == 200
    assert res.json()["text"] == "(fr) Hello [laugh] (fr) there" and res.json()["target"] == "fr"
    assert client.post("/api/translate", data={"text": "x", "source": "en", "target": "tlh"}).status_code == 400
    assert client.post("/api/translate", data={"text": "x", "source": "en"}).status_code == 422


def test_translate_on_the_fly(client):
    res = client.post("/api/tts/multilingual", data={"text": "Good morning", "language": "ja", "translate_from": "English"},
                      files=ref())
    assert_wav(res)
    assert meta(res)["translated_from"] == "en" and meta(res)["language"] == "ja" and meta(res)["voice"] == "upload"
    for path in ("original", "turbo", "nano"):
        res = client.post(f"/api/tts/{path}", data={"text": "Bonjour", "translate_from": "fr"})
        assert_wav(res)
        assert meta(res)["translated_from"] == "fr"
    bad = client.post("/api/tts/turbo", data={"text": "x", "translate_from": "Klingon"})
    assert bad.status_code == 400


def test_denoise(client):
    res = client.post("/api/denoise", files={"audio": ("noisy.wav", make_wav(3), "audio/wav")})
    assert_wav_any(res)
    assert meta(res)["mode"] == "denoise" and meta(res)["duration"] == pytest.approx(3.0, abs=0.01)
    assert client.post("/api/denoise").status_code == 422
    assert client.post("/api/denoise", files={"audio": ("a.wav", b"junk", "audio/wav")}).status_code == 400


def assert_wav_any(res):
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "audio/wav"
    data, _ = sf.read(io.BytesIO(res.content))
    assert len(data) > 0


def test_save_voice_with_denoise(client, engine):
    res = client.post("/api/voices", data={"name": "Cleaned", "denoise": "true"}, files=ref())
    assert res.status_code == 201
    assert [c for c in engine.backend.calls if c[0] == "denoise"]


def test_translate_speech(client):
    src = {"source_audio": ("talk.wav", make_wav(6), "audio/wav")}
    res = client.post("/api/translate/speech", data={"language": "ja", "source_language": "en"}, files=src)
    assert_wav(res)
    m = meta(res)
    assert m["mode"] == "translate_speech" and m["language"] == "ja" and m["translation"].startswith("(ja) ")
    res = client.post("/api/translate/speech", data={"language": "fr", "source_language": "en", "keep_voice": "true"},
                      files=src)
    assert_wav(res)
    assert meta(res)["voice"] == "source"
    res = client.post("/api/translate/speech", data={"language": "fr", "source_language": "en", "preset": "calm"},
                      files={**src, **ref()})
    assert_wav(res)
    assert meta(res)["voice"] == "upload" and meta(res)["preset"] == "calm"
    # The mock can't detect a language, so without source_language there is nothing to translate from.
    assert client.post("/api/translate/speech", data={"language": "fr"}, files=src).status_code == 400
    assert client.post("/api/translate/speech", data={"language": "xx", "source_language": "en"}, files=src).status_code == 400
    assert client.post("/api/translate/speech", data={"language": "fr"}).status_code == 422


def test_isolate_vocals(client):
    res = client.post("/api/vocals", files={"audio": ("song.wav", make_wav(3), "audio/wav")})
    assert_wav_any(res)
    assert meta(res)["mode"] == "vocals" and meta(res)["duration"] == pytest.approx(3.0, abs=0.01)
    assert client.post("/api/vocals").status_code == 422
    assert client.post("/api/vocals", files={"audio": ("a.wav", b"junk", "audio/wav")}).status_code == 400


def test_reclone_iterations(client):
    text = "This sentence is long enough to give a few seconds of speech, so it can be cloned again. " * 2
    res = client.post("/api/tts/turbo", data={"text": text, "iterations": "3"}, files=ref())
    assert_wav(res)
    assert meta(res)["iterations"] == 3 and meta(res)["voice"] == "upload"
    assert client.post("/api/tts/original", data={"text": text, "iterations": "11"}).status_code == 422
    res = client.post("/api/tts/multilingual", data={"text": "Court.", "language": "fr", "iterations": "2"})
    assert res.status_code == 400 and "Pass 1 produced only" in res.json()["detail"]


def test_count_returns_a_zip_of_takes(client):
    import zipfile

    res = client.post("/api/tts/turbo", data={"text": "Hello", "count": "3", "generation": json.dumps({"seed": 5})})
    assert res.status_code == 200 and res.headers["content-type"] == "application/zip"
    assert meta(res)["count"] == 3
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        assert sorted(zf.namelist()) == ["metadata.json", "take-01.wav", "take-02.wav", "take-03.wav"]
        takes = json.loads(zf.read("metadata.json"))
        assert [t["seed"] for t in takes] == [5, 6, 7] and takes[0]["file"] == "take-01.wav"
        assert sf.read(io.BytesIO(zf.read("take-02.wav")))[1] == 24000
    for path, data in (("/api/tts/original", {}), ("/api/tts/nano", {}), ("/api/tts/multilingual", {"language": "fr"})):
        res = client.post(path, data={"text": "Hi", "count": "2", **data})
        assert res.headers["content-type"] == "application/zip", path
    assert_wav(client.post("/api/tts/turbo", data={"text": "Hello", "count": "1"}))
    assert client.post("/api/tts/turbo", data={"text": "Hello", "count": "21"}).status_code == 422


def test_count_with_reclone_iterations(client):
    import zipfile

    text = "This sentence is long enough to give a few seconds of speech, so it can be cloned again. " * 2
    res = client.post("/api/tts/original", data={"text": text, "count": "2", "iterations": "2"})
    assert res.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        takes = json.loads(zf.read("metadata.json"))
    assert [(t["take"], t["iterations"]) for t in takes] == [(1, 2), (2, 2)]
