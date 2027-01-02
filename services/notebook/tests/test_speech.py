import httpx
import pytest
from fastapi.testclient import TestClient

from notebook.app import create_app
from notebook.config import Settings
from notebook.speech import tidied


@pytest.mark.parametrize("said, written", [
    ("Um, so I was, uh, thinking that we we should go to the, umm, store.", "So I was thinking that we should go to the store."),
    ("I think, uh. Uh. Yes.", "I think. Yes."),
    ("Uh, the plan is fine, e.g. today. Wait... what?", "The plan is fine, e.g. today. Wait... what?"),
    ("It was very very good, no no, in the ER at 5 5.", "It was very very good, no no, in the ER at 5 5."),
    ("The umbrella and the uh-huh", "The umbrella and the uh-huh"),
    ("Hmm.", ""),
    ("...and then", "...and then"),
])
def test_tidying(said, written):
    assert tidied(said, "en") == tidied(written, "en") == written


def test_sounds_that_are_words_elsewhere():
    assert tidied("Er kommt um acht Uhr, ähm, zum Essen.", "de") == "Er kommt um acht Uhr zum Essen."
    assert tidied("Tenho um carro, hmm, novo.") == "Tenho um carro novo."


def client(tmp_path, states, answer=None):
    asked = []

    def gateway(request):
        asked.append(request.url.path)
        if request.url.path == "/api/status":
            return httpx.Response(200, json={"services": [{"id": i, "state": s, "loaded": loaded} for i, s, loaded in states]})
        assert b"RIFF" in request.read()
        return answer or httpx.Response(200, json={"text": " Um, hello. ", "language": "en"})

    return TestClient(create_app(Settings(data_dir=tmp_path), speech_transport=httpx.MockTransport(gateway))), asked


def test_transcribing(tmp_path):
    made, asked = client(tmp_path, [("chatterbox", "idle", []), ("qwen-tts", "idle", ["asr"]), ("draw", "idle", [])])
    with made as c:
        assert c.post("/api/transcribe", files={"audio": ("a.wav", b"RIFF")}).json() == {"text": "Um, hello.", "language": "en"}
        assert c.post("/api/transcribe", files={"audio": ("a.wav", b"RIFF")}, data={"tidy": "true"}).json()["text"] == "Hello."
        assert c.post("/api/transcribe", files={"audio": ("a.wav", b"")}).status_code == 400
    assert asked == ["/api/status", "/api/qwen-tts/transcribe"] * 2  # the one that is loaded


def test_without_a_speech_service(tmp_path):
    made, _ = client(tmp_path, [("chatterbox", "offline", [])])
    with made as c:
        r = c.post("/api/transcribe", files={"audio": ("a.wav", b"RIFF")})
        assert r.status_code == 503 and "Chatterbox" in r.json()["detail"]
    made, _ = client(tmp_path, [("chatterbox", "idle", [])], httpx.Response(400, json={"detail": "The audio is silent"}))
    with made as c:
        r = c.post("/api/transcribe", files={"audio": ("a.wav", b"RIFF")})
        assert r.status_code == 400 and "silent" in r.json()["detail"]
