"""Voice conversion of a recording (POST /api/tts/convert)."""

import json
from urllib.parse import unquote

import numpy as np
import pytest
from fastapi.testclient import TestClient

from poly_tts.api import create_app
from poly_tts.audio import load_audio
from poly_tts.cli import main

from .conftest import make_wav


def calls(engine, name):
    return [c[1] for c in engine.backend.calls if c[0] == name]


def conversions(engine):
    return engine.converters["seed-vc"].calls


@pytest.fixture
def speech():
    return load_audio(make_wav(2))  # shorter than a reference clip may be


def test_keeps_the_length_and_lifts_quiet_recordings(engine, speech):
    wav, sr = speech
    r = engine.convert((wav * 0.05, sr), ref_audio=load_audio(make_wav(5)))
    assert r.duration == pytest.approx(2.0) and np.max(np.abs(r.audio)) == pytest.approx(0.95, abs=0.01)
    assert conversions(engine)[-1]["reference_seconds"] == pytest.approx(5.0, abs=0.2)
    assert r.metadata()["mode"] == "convert" and r.metadata()["converter"] == "mock" and not r.warnings
    assert not engine.backend.calls  # Qwen3-TTS has nothing to do


@pytest.mark.parametrize("voice,model", [("ryan", "custom_voice"), ("noir_detective", "voice_design")])
def test_builtin_voices_render_their_reference_once(engine, speech, voice, model):
    for _ in range(2):
        assert engine.convert(speech, voice_id=voice).voice_id == voice
    assert len(calls(engine, model)) == 1 and len(engine.backend.calls) == 1
    assert conversions(engine)[-1]["reference_seconds"] > 3


def test_saved_voice(engine, speech):
    voice = engine.save_voice("Mine", load_audio(make_wav(6)), "words")
    engine.convert(speech, voice_id=voice.id)
    assert conversions(engine)[-1]["reference_seconds"] == pytest.approx(6.0, abs=0.2)


def test_validation(engine, speech):
    ref = load_audio(make_wav(4))
    for voice in ({}, {"ref_audio": ref, "voice_id": "ryan"}):
        with pytest.raises(ValueError, match="exactly one"):
            engine.convert(speech, **voice)
    with pytest.raises(ValueError, match="silent"):
        engine.convert((np.zeros(16000, dtype=np.float32), 16000), voice_id="ryan")
    with pytest.raises(ValueError, match="at least 3"):
        engine.convert(speech, ref_audio=speech)


def test_api(engine):
    client = TestClient(create_app(engine))
    source = {"source_audio": ("me.wav", make_wav(2), "audio/wav")}
    res = client.post("/api/tts/convert", files=source, data={"voice_id": "aiden", "conversion": json.dumps({"steps": 40})})
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "audio/wav" and conversions(engine)[-1]["params"].steps == 40
    assert json.loads(unquote(res.headers["X-TTS-Metadata"]))["voice_id"] == "aiden"
    assert client.post("/api/tts/convert", files={**source, "ref_audio": ("v.wav", make_wav(4), "audio/wav")}).status_code == 200
    assert client.post("/api/tts/convert", files=source).status_code == 400
    assert client.post("/api/tts/convert", files=source, data={"voice_id": "nobody"}).status_code == 404
    assert client.post("/api/tts/convert", data={"voice_id": "aiden"}).status_code == 422


def test_cli(engine, ref_wav, tmp_path, capsys):
    out = tmp_path / "out.wav"
    args = ["--backend", "mock", "convert", str(ref_wav), "--voice", "ryan", "--vc-steps", "12", "-o", str(out)]
    assert main([*args, "--json"]) == 0, capsys.readouterr().err
    assert json.loads(capsys.readouterr().out)["mode"] == "convert" and out.is_file()
    assert conversions(engine)[-1]["params"].steps == 12
    assert main(args) == 0 and "converter: mock" in capsys.readouterr().err


def test_http_client_sends_both_files(engine, ref_wav, tmp_path):
    from poly_tts.client import HttpClient

    client = HttpClient("http://test")
    client.http = TestClient(create_app(engine), base_url="http://test/api")
    voice = tmp_path / "voice.wav"
    voice.write_bytes(make_wav(7))
    wav, meta = client.convert(ref_wav, ref_audio=voice, conversion={"steps": 8})
    assert wav[:4] == b"RIFF" and meta["mode"] == "convert"
    assert conversions(engine)[-1]["reference_seconds"] == pytest.approx(7.0, abs=0.2)
