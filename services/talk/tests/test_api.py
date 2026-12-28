import io
from pathlib import Path

import numpy as np
import pytest
from conftest import VOICE, Client, film, png, read_json, wav
from PIL import Image

from talk_studio import video
from talk_studio import film as films
from talk_studio.app import create_app
from talk_studio.pictures import Place, Square, square_for


def test_the_description_is_up_to_date(client):
    """It documents the service in AI Studio while it isn't running."""
    def ours(doc):  # without what depends on FastAPI's version
        return ({(path, method): [p["name"] for p in about.get("parameters", [])] for path, methods in doc["paths"].items() for method, about in methods.items()},
                {name: sorted(schema.get("properties", {})) for name, schema in doc["components"]["schemas"].items() if name in ("ChangeFace", "ChangeLook", "Say", "Shows", "Ways", "Square", "Try", "Load")})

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
    recorder = video.Recorder(tmp_path / "live.mp4", sound, (640, 360))
    recorder.write(np.full((25, 360, 640, 3), (200, 40, 60), np.uint8))
    recorder.finish(tmp_path / "clip.mp4")
    recorder.abandon()
    assert (tmp_path / "clip.mp4").read_bytes()[4:8] == b"ftyp" and abs(len(video.listen(tmp_path / "clip.mp4")) - 16000) < 2000
    # The colours come back as they were.
    frames = list(video.frames(tmp_path / "clip.mp4", (640, 360)))
    assert len(frames) == 25 and np.abs(frames[3].astype(int) - (200, 40, 60)).max() < 6


# ---------------------------------------------------------------------------- the whole picture

def test_the_square_in_the_picture(tmp_path):
    Image.new("RGB", (301, 401), (255, 0, 0)).save(tmp_path / "a.png")
    place = Place(tmp_path / "a.png", Square(x=0, y=100, size=200))
    out = place.put(np.full((512, 512, 3), (0, 0, 255), np.uint8))
    assert place.size == (300, 400) and out.shape == (400, 300, 3)
    assert tuple(out[200, 100]) == (0, 0, 255) and tuple(out[50, 100]) == (255, 0, 0) and tuple(out[200, 250]) == (255, 0, 0)
    assert tuple(out[200, 0]) == (0, 0, 255)       # no soft edge where the picture ends
    assert 0 < out[200, 190, 0] < 255 and 0 < out[110, 100, 0] < 255


def test_a_square_as_large_as_the_picture(tmp_path):
    Image.new("RGB", (300, 400), (255, 0, 0)).save(tmp_path / "a.png")
    out = Place(tmp_path / "a.png", Square(x=0, y=0, size=300)).put(np.full((512, 512, 3), (0, 0, 255), np.uint8))
    assert (out[:200] == (0, 0, 255)).all() and (out[305:] == (255, 0, 0)).all()
    Image.new("RGB", (300, 300), (255, 0, 0)).save(tmp_path / "a.png")
    assert (Place(tmp_path / "a.png", Square(x=0, y=0, size=300)).put(np.full((512, 512, 3), (0, 0, 255), np.uint8)) == (0, 0, 255)).all()


def test_a_clip_with_the_whole_picture(client, settings):
    face = client.face()
    url = f"/api/faces/{face['id']}"
    assert not face["whole"] and client.get(f"{url}/still").content == client.get(f"{url}/portrait").content
    clip = client.say(face, whole=True)
    assert clip["whole"] and (clip["width"], clip["height"]) == (300, 400)
    assert len(list(video.frames(settings.outputs_dir / clip["file"], (300, 400)))) == round(clip["seconds"] * 25)
    client.post(f"{url}/idle", json={"wait": True})
    changed = client.patch(url, json={"whole": True}).json()
    assert changed["whole"] and changed["idle"] is None  # it showed only the square
    assert client.get(f"{url}/still").content == client.get(f"{url}/picture").content
    loop = client.post(f"{url}/idle", json={"wait": True}).json()
    assert (loop["width"], loop["height"]) == (300, 400) and client.say(face)["whole"] and not client.say(face, whole=False)["whole"]


# ---------------------------------------------------------------------------- faces in videos

def test_a_face_in_a_video(client, gateway, settings, tmp_path):
    face = client.film(film(tmp_path))
    url = f"/api/faces/{face['id']}"
    assert face["name"] == "ada walks" and face["video"]["seconds"] == 2 and (face["width"], face["height"]) == (320, 240) and face["idle"] and face["making"] is None
    assert client.get(f"{url}/video").content[4:8] == b"ftyp" and client.get(f"{url}/still").content.startswith(b"\x89PNG")
    client.patch(url, json={"voice": VOICE})
    clip = client.say(face)
    assert clip["status"] == "done", clip["error"]
    assert clip["quality"] == "video" and (clip["width"], clip["height"]) == (320, 240) and 1.3 < clip["seconds"] < 1.6 and gateway.renders == ["qwen-tts"]
    assert client.say(face, to_end=True)["seconds"] == 2
    long = client.post(f"{url}/clips/audio", files={"audio": ("a.wav", wav(5))}, data={"wait": "true"}).json()
    assert 5 < long["seconds"] < 6
    assert client.get("/api/health").json()["loaded"] == ["MuseTalk"]
    assert client.patch(url, json={"square": {"x": 0, "y": 0, "size": 100}}).status_code == 409
    # Everything but the mouth is as in the video.
    ours, loop = (next(video.frames(f, (320, 240))).astype(int) for f in (settings.outputs_dir / clip["file"], settings.data_dir / face["id"] / "idle.mp4"))
    assert np.abs(ours[:60] - loop[:60]).mean() < 6


def test_a_picture_becomes_a_video(client, tmp_path):
    face = client.face(voice=VOICE)
    url = f"/api/faces/{face['id']}"
    changed = client.put(f"{url}/video", files={"video": ("a.mp4", film(tmp_path))}).json()
    assert changed["video"] and changed["voice"]["id"] == "ada" and changed["version"] != face["version"]
    assert client.say(face)["quality"] == "video"  # it waits until the face was found
    changed = client.put(f"{url}/picture", files={"image": ("a.png", png())}).json()
    assert changed["video"] is None and changed["idle"] is None and client.get(f"{url}/video").status_code == 404
    assert client.say(face)["quality"] == "best"


def test_what_is_no_video(client, tmp_path):
    assert client.post("/api/faces", files={"video": ("a.mp4", b"nothing")}).status_code == 400
    assert client.post("/api/faces", files={"video": ("a.mp4", film(tmp_path, 0.2))}).status_code == 400
    assert client.post("/api/faces", data={"name": "Nobody"}).status_code == 422
    assert client.get("/api/faces").json() == []


def test_a_video_without_a_face(settings, gateway, tmp_path, monkeypatch):
    monkeypatch.setattr(films, "MockFinder", lambda report: lambda frame: None)
    gateway.app = create_app(settings, gateway)
    with Client(gateway.app) as client:
        face = client.post("/api/faces", files={"video": ("a.mp4", film(tmp_path))}).json()
        clip = client.get(f"/api/clips/{face['making']}?wait=true").json() if face["making"] else {"status": "error", "error": "No face"}
        assert clip["status"] == "error" and "No face" in clip["error"]
        assert "No face" in client.say(face)["error"] and client.get(f"/api/faces/{face['id']}").json()["idle"] is None


def test_following_a_face():
    points = np.zeros((40, 68, 2), np.float32)
    points[:, :, 0] = np.arange(40)[:, None]
    seen = np.ones(40, bool)
    seen[10:14] = seen[20:35] = False
    points[~seen] = 0
    calm, there = films.calm(points, seen)
    assert there[:20].all() and not there[20:35].any() and there[35:].all()  # only the short gap is filled in
    assert np.abs(calm[2:18, 0, 0] - np.arange(2, 18)).max() < 1


def test_the_loop(tmp_path):
    points = np.stack([films.MockFinder(print)(Image.new("RGB", (320, 240)))] * 5)
    for turns, numbers in ((True, [0, 1, 2, 3, 4, 3, 2, 1, 0, 1]), (False, [0, 1, 2, 3, 4, 0, 1, 2, 3, 4])):
        np.savez(tmp_path / "track.npz", points=points, seen=np.array([True] * 4 + [False]), turns=turns, size=(320, 240))
        scene = films.Film(tmp_path / "loop.mp4", tmp_path / "track.npz", tmp_path / "known.npy")
        assert [scene.number(n) for n in range(10)] == numbers
    asked = []

    def learn(faces):
        asked.append(len(faces))
        return np.ones((len(faces), 8, 32, 32), np.float16)

    frames = [np.full((240, 320, 3), 100, np.uint8)] * 3
    assert scene.known([0, 1, 1], frames, learn).shape == (3, 8, 32, 32) and scene.known([1, 2], frames[:2], learn).all() and asked == [2, 1]
    assert scene.speaks(0) and not scene.speaks(4)
    out = scene.put(0, frames[0], np.full((256, 256, 3), 200, np.uint8)).astype(int)
    left, top, right, bottom = scene.box(0)
    middle = (left + right) // 2
    assert out[(top + 3 * bottom) // 4, middle, 0] > 195 and (out[:top] == 100).all() and out[top + 5, middle, 0] == 100 and scene.put(0, frames[0], None) is frames[0]


# ---------------------------------------------------------------------------- looks

def middle(client, url):
    image = Image.open(io.BytesIO(client.get(url).content))
    return image.getpixel((image.width // 2, image.height // 2))


def test_looks(client, gateway):
    gateway.running.append("qwen-image")
    face = client.face()
    url = f"/api/faces/{face['id']}"
    client.post(f"{url}/idle", json={"wait": True})
    made = client.post(f"{url}/looks", json={"prompt": "Smiling.", "seed": 7, "wait": True}).json()
    assert made["status"] == "done", made["error"]
    assert made["kind"] == "look" and made["videos"] == [] and "Smiling. It stays the same person" in gateway.edits[0]
    after = client.get(url).json()
    assert after["look"] == made["id"] and [k["prompt"] for k in after["looks"]] == ["Smiling."] and after["changing"] is None
    assert after["idle"] is None and after["version"] != face["version"] and after["square"] == face["square"]
    assert middle(client, f"{url}/portrait") == (0, 0, 255) and middle(client, f"{url}/looks/original?square=true") == (255, 0, 0)
    picture = Image.open(io.BytesIO(client.get(f"{url}/picture").content))
    assert picture.size == (300, 400) and picture.getpixel((299, 399)) == (255, 0, 0)  # what is around the square stays
    # It is no video, and not in the list of them.
    assert client.get("/api/clips").json() == [] and client.get(f"/api/clips/{made['id']}").json()["status"] == "done"
    assert client.get(f"/api/clips/{made['id']}/video").status_code == 404 and client.get(f"/api/clips/{made['id']}/live").status_code == 404
    # One clip can have another one.
    assert client.say(face)["look"] == made["id"] and client.say(face, look="original")["look"] == "original"
    assert client.post(f"{url}/clips", json={"text": "Hi", "look": "none"}).status_code == 404
    other = client.post(f"{url}/looks", json={"prompt": "Sad", "look": "original", "use": False, "wait": True}).json()
    assert client.get(url).json()["look"] == made["id"] and len(client.get(url).json()["looks"]) == 2
    assert client.patch(url, json={"look": other["id"]}).json()["look"] == other["id"]
    assert client.delete(f"{url}/looks/{other['id']}").status_code == 204 and client.get(url).json()["look"] == "original"
    assert client.delete(f"{url}/looks/original").status_code == 409
    assert client.put(f"{url}/picture", files={"image": ("a.png", png())}).json()["looks"] == []


def test_a_look_that_fails(client, gateway, tmp_path):
    face = client.face()
    url = f"/api/faces/{face['id']}/looks"
    assert not client.get("/api/options").json()["qwen_image"]
    assert "not running" in client.post(url, json={"prompt": "Smiling", "wait": True}).json()["error"]
    gateway.running.append("qwen-image")
    gateway.painted = None
    assert client.post(url, json={"prompt": "Smiling", "wait": True}).json()["error"] == "Qwen Image: Too blurred"
    assert client.post(url, json={"prompt": " "}).status_code == 422 and client.get(f"/api/faces/{face['id']}").json()["looks"] == []
    video = client.film(film(tmp_path))
    assert client.post(f"/api/faces/{video['id']}/looks", json={"prompt": "Smiling"}).status_code == 409
