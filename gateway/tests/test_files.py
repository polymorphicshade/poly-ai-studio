"""The file manager, and the audio that the gateway keeps."""

import io
import json
import os
import zipfile

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from PIL import Image

LAYOUT = {
    "qwen-image/3f2a/0.png": "picture", "qwen-image/3f2a/1.png": "picture", "qwen-image/3f2a/job.json": "{}",
    "stable-diffusion/txt2img-images/2026-12-23/00001-5.png": "picture",
    "framepack/261223_100000_123_7_33.mp4": "video", "framepack/261223_100000_123_7.png": "picture", "framepack/261223_100000_123_7.json": "{}",
    "framepack/postprocessed_output/saved_videos/big.mp4": "video" * 100,
    "framepack/postprocessed_output/frames/extracted_frames/clip/frame_1.png": "picture",
    "framepack/postprocessed_output/frames/extracted_frames/clip/frame_2.png": "picture",
    "chatterbox/20261223_100000_001_turbo.wav": "sound", "chatterbox/20261223_100000_001_turbo.json": "{}",
    "chatterbox/.unfinished.part": "x", "chatterbox/notes.html": "<script>alert(1)</script>",
    "something-else/private.png": "picture",
}
SECRET = "secret.txt"


def png(size=(400, 300)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (200, 40, 40)).save(out, "PNG")
    return out.getvalue()


@pytest.fixture()
def outputs(tmp_path):
    root = tmp_path / "outputs"
    for i, (name, content) in enumerate(LAYOUT.items()):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(png() if content == "picture" else content.encode())
        os.utime(file, (1000 + i, 1000 + i))
    os.utime(root / "framepack/postprocessed_output/frames/extracted_frames/clip", (2000, 2000))
    (tmp_path / SECRET).write_text("secret")
    return root


@pytest.fixture()
def files(make_world, outputs):
    world = make_world(outputs_dir=outputs)
    with TestClient(world.app) as client:
        client.world = world
        yield client


def paths(client, **params):
    r = client.get("/api/files", params=params)
    assert r.status_code == 200, r.text
    return [f["path"] for f in r.json()["files"]]


def test_the_list(files):
    body = files.get("/api/files").json()
    listed = {f["path"]: f for f in body["files"]}
    # The settings and the start picture belong to a result; hidden files and other folders aren't there at all.
    assert set(listed) == {
        "qwen-image/3f2a/0.png", "qwen-image/3f2a/1.png", "stable-diffusion/txt2img-images/2026-12-23/00001-5.png",
        "framepack/261223_100000_123_7_33.mp4", "framepack/postprocessed_output/saved_videos/big.mp4",
        "framepack/postprocessed_output/frames/extracted_frames/clip", "chatterbox/20261223_100000_001_turbo.wav", "chatterbox/notes.html"}
    video = listed["framepack/261223_100000_123_7_33.mp4"]
    assert (video["kind"], video["name"], video["size"]) == ("video", "261223_100000_123_7_33.mp4", 5 + len(png()) + 2)
    frames = listed["framepack/postprocessed_output/frames/extracted_frames/clip"]
    assert (frames["kind"], frames["count"], frames["size"]) == ("folder", 2, 2 * len(png()))
    assert body["total"] == 8 and body["size"] == sum(f["size"] for f in listed.values())
    rows = {s["id"]: s for s in body["services"]}
    assert rows["chatterbox"]["files"] == 2 and rows["qwen-tts"]["files"] == 0 and sum(s["size"] for s in rows.values()) == body["size"]


def test_filters_order_and_pages(files):
    assert paths(files, service="qwen-image", sort="oldest") == ["qwen-image/3f2a/0.png", "qwen-image/3f2a/1.png"]
    assert paths(files, kind="audio") == ["chatterbox/20261223_100000_001_turbo.wav"]
    assert paths(files, search="TXT2IMG 0001") == ["stable-diffusion/txt2img-images/2026-12-23/00001-5.png"]
    everything = paths(files, sort="oldest")
    assert everything[0] == "qwen-image/3f2a/0.png" and paths(files, sort="oldest", limit=3, offset=2) == everything[2:5]
    assert paths(files, sort="name", kind="image")[0] == "qwen-image/3f2a/0.png"
    assert paths(files, sort="largest", kind="video")[0].endswith("7_33.mp4")
    assert files.get("/api/files?service=nope").status_code == 404 and files.get("/api/files?kind=nope").status_code == 422


def test_reading_a_file(files):
    r = files.get("/api/files/content/framepack/261223_100000_123_7_33.mp4", headers={"Range": "bytes=1-2"})
    assert r.status_code == 206 and r.content == b"id" and r.headers["content-type"] == "video/mp4"
    r = files.get("/api/files/content/qwen-image/3f2a/0.png?download=true")
    assert r.headers["content-disposition"].startswith("attachment") and r.content == png()
    # A page made by someone must not run as part of AI Studio.
    r = files.get("/api/files/content/chatterbox/notes.html")
    assert r.headers["content-disposition"].startswith("attachment") and r.headers["content-type"] == "application/octet-stream"
    for path in ("qwen-image/3f2a/0.png", "framepack/postprocessed_output/frames/extracted_frames/clip"):
        r = files.get(f"/api/files/thumbnail/{path}")
        assert r.status_code == 200 and Image.open(io.BytesIO(r.content)).size == (160, 120)
    assert files.get("/api/files/thumbnail/chatterbox/notes.html").status_code == 404


@pytest.mark.parametrize("path", ["../secret.txt", "qwen-image/../../secret.txt", "qwen-image/%2e%2e/%2e%2e/secret.txt", "something-else/private.png",
                                  "qwen-image", "qwen-image/", "chatterbox/.unfinished.part", "C:/Windows/win.ini", "//etc/passwd", "qwen-image/..%5C..%5Csecret.txt"])
def test_nothing_else_can_be_reached(files, outputs, path):
    for route in ("content", "thumbnail"):
        assert files.get(f"/api/files/{route}/{path}").status_code == 404
    assert files.post("/api/files/delete", json={"paths": [path]}).json()["deleted"] == 0
    assert files.post("/api/files/zip", data={"paths": json.dumps([path])}).status_code == 404
    assert (outputs.parent / SECRET).is_file() and (outputs / "something-else/private.png").is_file()


def test_a_zip(files, outputs):
    def names(**data):
        r = files.post("/api/files/zip", data=data)
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        archive = zipfile.ZipFile(io.BytesIO(r.content))
        assert archive.testzip() is None
        return archive, archive.namelist()

    archive, found = names(paths=json.dumps(["framepack/261223_100000_123_7_33.mp4", "qwen-image/3f2a/0.png", "qwen-image/3f2a/1.png"]))
    assert sorted(found) == ["framepack/261223_100000_123_7.json", "framepack/261223_100000_123_7.png", "framepack/261223_100000_123_7_33.mp4",
                             "qwen-image/3f2a/0.png", "qwen-image/3f2a/1.png", "qwen-image/3f2a/job.json"]
    assert archive.read("qwen-image/3f2a/0.png") == png()
    assert len(names(kind="folder")[1]) == 2
    assert len(names()[1]) == len(LAYOUT) - 2  # everything but the hidden one and the other folder
    assert files.post("/api/files/zip", data={"paths": "nonsense"}).status_code == 422
    assert files.post("/api/files/zip", data={"search": "nothing like it"}).status_code == 404


def test_deleting_some(files, outputs):
    r = files.post("/api/files/delete", json={"paths": ["qwen-image/3f2a/0.png", "qwen-image/3f2a/9.png", "framepack/261223_100000_123_7_33.mp4"]})
    assert r.json() == {"deleted": 2, "failed": {"qwen-image/3f2a/9.png": "It isn't there"}}
    # The settings stay while a result needs them, and go with the last one.
    assert (outputs / "qwen-image/3f2a/job.json").is_file()
    assert not list((outputs / "framepack").glob("261223*"))
    files.post("/api/files/delete", json={"paths": ["qwen-image/3f2a/1.png", "framepack/postprocessed_output/frames/extracted_frames/clip",
                                                    "framepack/postprocessed_output/saved_videos/big.mp4"]})
    assert not (outputs / "qwen-image/3f2a").exists() and (outputs / "qwen-image").is_dir()
    # Framepack made these when it started, and expects them.
    assert (outputs / "framepack/postprocessed_output/saved_videos").is_dir() and (outputs / "framepack/postprocessed_output/frames/extracted_frames").is_dir()


def test_deleting_all(files, outputs):
    count = files.get("/api/files").json()["total"]
    assert files.delete("/api/files?servce=chatterbox").status_code == 422 and files.get("/api/files").json()["total"] == count
    assert files.delete("/api/files?service=chatterbox&kind=audio").json() == {"deleted": 1, "failed": {}}
    # What was made since the list was loaded stays.
    since = outputs / "qwen-image/new/0.png"
    since.parent.mkdir()
    since.write_bytes(png())
    assert files.delete("/api/files?before=5000").json() == {"deleted": count - 1, "failed": {}}
    assert paths(files) == ["qwen-image/new/0.png"] and (outputs / "something-else/private.png").is_file()


def test_the_audio_is_kept(files, outputs):
    before = set(outputs.rglob("*"))
    r = files.post("/api/qwen-tts/tts/turbo", data={"text": "hi"}, files={"ref_audio": ("a.wav", b"sound", "audio/wav")})
    assert r.content == b"sound"
    audio, about = sorted((p for p in set(outputs.rglob("*")) - before if p.is_file()), key=lambda p: p.suffix, reverse=True)
    assert audio.read_bytes() == b"sound" and audio.name.endswith("_turbo.wav") and json.loads(about.read_text()) == {"text": "hi"}
    assert paths(files, service="qwen-tts") == [f"qwen-tts/{audio.name}"]
    # Only results are, not anything a service answers.
    count = files.get("/api/files").json()["total"]
    files.post("/api/chatterbox/echo/x")
    assert files.get("/api/files").json()["total"] == count


def test_takes_are_kept_one_by_one(files, outputs):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("take-01.wav", b"one")
        archive.writestr("take-02.wav", b"two")
        archive.writestr("metadata.json", json.dumps([{"file": "take-01.wav", "seed": 1}, {"file": "take-02.wav", "seed": 2}]))
    files.world.fakes["chatterbox"].api.router.routes.insert(0, _route("/api/tts/nano", lambda: Response(data.getvalue(), media_type="application/zip")))
    assert files.post("/api/chatterbox/tts/nano").content == data.getvalue()
    kept = sorted((outputs / "chatterbox").glob("*nano*"))
    assert [p.name.rpartition("_")[2] for p in kept] == ["nano-01.json", "nano-01.wav", "nano-02.json", "nano-02.wav"]
    assert kept[3].read_bytes() == b"two" and json.loads(kept[2].read_text())["seed"] == 2


def _route(path, answer):
    from fastapi.routing import APIRoute

    return APIRoute(path, answer, methods=["POST"])


def test_a_full_disk_does_not_get_in_the_way(make_world, tmp_path):
    (tmp_path / "outputs").write_text("a file where the folder should be")
    with TestClient(make_world(outputs_dir=tmp_path / "outputs").app) as client:
        assert client.post("/api/chatterbox/tts/turbo", data={"text": "hi"}).content == b"RIFF"
        assert client.get("/api/files").json()["total"] == 0


def test_audio_can_be_left_alone(make_world, outputs):
    with TestClient(make_world(outputs_dir=outputs, keep_audio=False).app) as client:
        assert client.post("/api/qwen-tts/tts/turbo", data={"text": "hi"}).status_code == 200
        assert paths(client, service="qwen-tts") == []


def test_other_websites_and_strangers_are_refused(make_world, outputs):
    with TestClient(make_world(outputs_dir=outputs, password="me:secret").app) as client:
        assert client.get("/api/files").status_code == 401 and client.delete("/api/files").status_code == 401
        r = client.post("/api/files/zip", auth=("me", "secret"), headers={"Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403
        assert client.get("/api/files", auth=("me", "secret")).json()["total"] == 8
