from pathlib import Path

import numpy as np
import pytest
from conftest import VOICE, Client, png, read_json, wav

from talk_studio import video
from talk_studio.app import create_app
from talk_studio.pictures import Square, square_for


def test_the_description_is_up_to_date(client):
    """It documents the service in AI Studio while it isn't running."""
    def ours(doc):  # without what depends on FastAPI's version
        return ({(path, method): [p["name"] for p in about.get("parameters", [])] for path, methods in doc["paths"].items() for method, about in methods.items()},
                {name: sorted(schema.get("properties", {})) for name, schema in doc["components"]["schemas"].items() if name in ("ChangeFace", "Say", "Ways", "Square", "Try", "Load")})

    assert ours(read_json(Path(__file__).parents[1] / "openapi.json")) == ours(client.get("/openapi.json").json())


# ---------------------------------------------------------------------------- pictures

def test_the_square():
    assert square_for((300, 400), None) == Square(x=0, y=0, size=300)
    around = square_for((1000, 1000), (400, 400, 160, 200))
    assert around.size == 400 and around.x == 280 and around.y == 308
    assert square_for((1000, 1000), (0, 0, 160, 200)) == Square(x=0, y=0, size=400)
    assert Square(x=900, y=0, size=500).inside(1000, 800) == Square(x=500, y=0, size=500)


def test_a_face(client):
    face = client.face()
    assert face["name"] == "ada lovelace" and face["found"] and face["voice"] is None and (face["width"], face["height"]) == (300, 400)
    url = f"/api/faces/{face['id']}"
    assert client.get(f"{url}/picture").content.startswith(b"\x89PNG") and client.get(f"{url}/portrait").content.startswith(b"\x89PNG")
    changed = client.patch(url, json={"name": "Ada", "voice": VOICE, "quality": "live", "square": {"x": 250, "y": 0, "size": 100}}).json()
    assert changed["name"] == "Ada" and changed["voice"]["id"] == "ada" and changed["quality"] == "live"
    assert changed["square"] == {"x": 200, "y": 0, "size": 100} and changed["version"] != face["version"]
    assert client.patch(url, json={"square": changed["square"]}).json()["version"] == changed["version"]
    assert client.patch(url, json={"voice": None}).json()["voice"] is None
    assert client.patch(url, json={"sound": 1}).status_code == 422
    # The same size, so the same square, but it shows something else.
    before = client.put(f"{url}/picture", files={"image": ("a.png", png())}).json()
    after = client.put(f"{url}/picture", files={"image": ("b.png", png(color="blue"))}).json()
    assert after["square"] == before["square"] and after["version"] != before["version"] and after["picture"] != before["picture"]
    assert client.delete(url).status_code == 204 and client.get(url).status_code == 404 and client.get("/api/faces").json() == []


def test_what_is_no_picture(client):
    assert client.post("/api/faces", files={"image": ("a.png", b"nothing")}).status_code == 400
    assert client.post("/api/faces", files={"image": ("a.png", png((20, 20)))}).status_code == 400


# ---------------------------------------------------------------------------- clips

def test_a_clip_with_a_voice(client, gateway, settings):
    face = client.face(voice=VOICE)
    clip = client.say(face, emotion="joy")
    assert clip["status"] == "done" and clip["error"] is None and not clip["silent"] and clip["how"] == {"emotion": "joy"}
    assert 1.3 < clip["seconds"] < 1.6  # the mouth has time to close
    assert clip["videos"] == [{"url": f"/api/talk/clips/{clip['id']}/video"}]
    assert len(gateway.speech) == 1 and "ada" in gateway.speech[0][1]
    r = client.get(f"/api/clips/{clip['id']}/video?download=true")
    assert r.content[4:8] == b"ftyp" and "attachment" in r.headers["content-disposition"]
    file = settings.outputs_dir / clip["file"]
    assert len(video.listen(file)) > 16000 and read_json(file.with_suffix(".json"))["text"] == "Hello there."
    # The clip's address, once it is finished, has the finished video.
    assert client.get(f"/api/clips/{clip['id']}/live").content == r.content


def test_a_face_without_a_voice(client, gateway, settings):
    clip = client.say(client.face())
    assert clip["status"] == "done" and clip["silent"] and clip["voice"] is None and "ryan" in gateway.speech[0][1]
    with pytest.raises(ValueError):
        video.listen(settings.outputs_dir / clip["file"])
    gateway.running = []
    clip = client.say(client.face())
    assert clip["status"] == "error" and "Neither is running" in clip["error"]


def test_a_voice_for_one_clip(client):
    face = client.face()
    assert client.say(face, voice=VOICE)["silent"] is False
    assert client.say(face, voice=VOICE, silent=True)["silent"] is True
    assert client.get(f"/api/faces/{face['id']}").json()["voice"] is None


def test_a_recording(client, gateway):
    face = client.face()
    url = f"/api/faces/{face['id']}/clips/audio"
    clip = client.post(url, files={"audio": ("a.wav", wav(0.5))}, data={"text": "Hm.", "wait": "true"}).json()
    assert clip["status"] == "done" and not clip["silent"] and clip["text"] == "Hm." and not gateway.speech
    assert client.post(url, files={"audio": ("a.wav", b"nothing")}, data={"wait": "true"}).json()["status"] == "error"


def test_nothing_to_say(client):
    assert client.post(f"/api/faces/{client.face()['id']}/clips", json={"text": "   "}).status_code == 422
    assert client.post("/api/faces/nobody/clips", json={"text": "Hi"}).status_code == 404


def test_the_list(client, gateway, settings):
    one, other = client.face(), client.face()
    first, second, third = client.say(one), client.say(other), client.say(one)
    assert [c["id"] for c in client.get("/api/clips").json()] == [third["id"], second["id"], first["id"]]
    assert [c["id"] for c in client.get("/api/clips", params={"face": one["id"]}).json()] == [third["id"], first["id"]]
    assert client.delete(f"/api/clips/{third['id']}").status_code == 204
    assert not (settings.outputs_dir / third["file"]).exists()
    (settings.outputs_dir / second["file"]).unlink()  # in the file manager
    client.delete(f"/api/faces/{one['id']}")
    # They are still there after a restart, also without their face.
    with Client(create_app(settings, gateway)) as again:
        assert [c["id"] for c in again.get("/api/clips").json()] == [first["id"]]
        assert [f["id"] for f in again.get("/api/faces").json()] == [other["id"]]


# ---------------------------------------------------------------------------- the GPU

def test_sharing_the_gpu(client, gateway):
    """Only the Live model leaves room for the voice."""
    face = client.face(voice=VOICE)
    client.say(face, quality="best")
    client.say(face, quality="live")
    assert gateway.renders == [None, "qwen-tts"]


def test_too_little_memory_for_both(client, gateway):
    gateway.full = 1
    assert client.say(client.face(voice=VOICE), quality="live")["status"] == "done" and gateway.renders == ["qwen-tts", None]
    gateway.full = 2
    clip = client.say(client.face(voice=VOICE), quality="live")
    assert clip["status"] == "error" and "out of memory" in clip["error"]


def test_the_model_can_be_unloaded(client):
    assert client.post("/api/load", json={"quality": "live"}).json() == {"loaded": ["FlashHead Live"]}
    assert client.get("/api/health").json()["loaded"] == ["FlashHead Live"]
    assert client.post("/api/unload").json()["unloaded"] == ["FlashHead Live"]
    assert client.post("/api/unload?wait=true").json()["unloaded"] == []


def test_nobody_else_starts_a_video(client):
    clip = client.say(client.face())
    assert client.post(f"/api/clips/{clip['id']}/render").status_code == 409


# ---------------------------------------------------------------------------- for apps

def test_the_idle_loop(client):
    face = client.face()
    url = f"/api/faces/{face['id']}"
    assert client.get(f"{url}/idle").status_code == 404
    clip = client.post(f"{url}/idle", json={"wait": True}).json()
    assert clip["status"] == "done" and 15 < clip["seconds"] < 16  # there and back
    assert client.get(url).json()["idle"] and client.get(f"{url}/idle").content[4:8] == b"ftyp"
    assert client.get("/api/clips").json() == []
    # It shows the old square.
    assert client.patch(url, json={"square": {"x": 0, "y": 0, "size": 90}}).json()["idle"] is None
    assert client.get(f"{url}/idle").status_code == 404


def test_the_next_clip(client):
    face = client.face()
    url = f"/api/faces/{face['id']}/next"
    assert client.get(url, params={"after": 0, "wait": 0}).json() is None
    clip = client.say(face)
    assert client.get(url, params={"after": 0}).json()["id"] == clip["id"]
    assert client.get(url, params={"after": clip["created"], "wait": 0}).json() is None


def test_the_page(client):
    url = f"/api/faces/{client.face()['id']}/screen"
    page = client.get(url)
    assert "{{" not in page.text and "background: transparent" in page.text
    assert "background: #202020" in client.get(url, params={"background": "#202020"}).text
    assert client.get(url, params={"background": "red}</style>"}).status_code == 422


def test_the_options(client, gateway):
    gateway.running = ["chatterbox"]
    options = client.get("/api/options").json()
    assert [q["id"] for q in options["qualities"]] == ["best", "live"] and options["needs"] == {"qwen-tts": False, "chatterbox": True}


def test_trying_a_voice(client, gateway):
    r = client.post("/api/speak", json={"voice": VOICE, "parts": [{"text": "Hello"}]})
    assert r.content.startswith(b"RIFF") and len(gateway.speech) == 1


# ---------------------------------------------------------------------------- video

def test_the_recorder(tmp_path):
    sound = tmp_path / "sound.wav"
    sound.write_bytes(wav(1))
    recorder = video.Recorder(tmp_path / "live.mp4", sound)
    recorder.write(np.zeros((25, 512, 512, 3), np.uint8))
    recorder.finish(tmp_path / "clip.mp4")
    recorder.abandon()
    assert (tmp_path / "clip.mp4").read_bytes()[4:8] == b"ftyp" and abs(len(video.listen(tmp_path / "clip.mp4")) - 16000) < 2000
