"""Giving a face in a video another one: where it is, what is made anew, and that nothing else changes."""

import json
import math

import numpy as np
import pytest
from conftest import png, walker
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from test_api import saved, send

from wan_animate import engine, face, pose, video
from wan_animate.api import create_app
from wan_animate.engine import Engine
from wan_animate.mock import BODY, MockSampler, detect

SIZE = (640, 360)


def someone(x=0.5, y=0.3, k=0.06, turned=0.0, **more):
    """A person with a face of 68 points around (x, y), whose height is 2k of the frame's."""
    ratio = SIZE[1] / SIZE[0]

    def at(dx, dy):
        c, s = math.cos(turned), math.sin(turned)
        return [x + (dx * c - dy * s) * k * ratio, y + (dx * s + dy * c) * k]

    jaw = [at(0.8 * math.cos(a), math.sin(a)) for a in np.linspace(math.pi, 0, 17)]
    brows = [at(dx, -1) for dx in np.linspace(-0.6, 0.6, 10)]
    rest = [at(0, -0.6 + 0.02 * i) for i in range(41)]
    body = [[x + (px - 0.5) * 0.3, y + (py - 0.14) * 0.6] for px, py in BODY]
    return {"body": body, "face": jaw + brows + rest, **more}


@pytest.fixture
def client(tmp_path):
    MockSampler.calls.clear()
    return TestClient(create_app(Engine("mock"), tmp_path / "outputs", tmp_path / "motions"))


@pytest.fixture
def portrait():
    """Unlike anything in the clips"""
    img = Image.new("RGB", (200, 200), (200, 0, 120))
    ImageDraw.Draw(img).ellipse([80, 40, 140, 110], fill=(255, 240, 255))
    return img


def change(client, clip, picture, expect=200, path="/api/face", **data):
    files = {"video": ("walk.mp4", clip.read_bytes())} | ({"face": ("hero.png", png(picture))} if picture else {})
    answer = client.post(path, data={"wait": "true", **data}, files=files)
    assert answer.status_code == expect, answer.text
    return answer.json()


# ---------------------------------------------------------------- where it is


def test_the_square_around_the_head():
    x, y, height = face.head(someone(), SIZE)
    assert x == pytest.approx(320) and height == pytest.approx(1.6 * 0.12 * 360, rel=0.01) and y < 0.3 * 360  # the hair is above the points
    at = face.square((x, y, height), SIZE, 0.45)
    assert at.side == pytest.approx(height / 0.45) and at.x + at.side / 2 == pytest.approx(320)
    corner = face.square((5, 5, height), SIZE, 0.45)
    assert (corner.x, corner.y) == (0, 0)  # it stays in the frame
    close = face.square((320, 180, 400), SIZE, 0.45)
    assert close.side == 640 and close.x == 0 and close.y == -140  # or around it, if the head is larger than that
    assert face.head({"body": [None, [0.5, 0.5]] + [None] * 16}, SIZE) is None  # from behind


def test_the_square_moves_calmly_and_leaves_out_long_gaps():
    shaking = [someone(0.5 + 0.002 * (-1) ** i) for i in range(20)]
    people = shaking[:10] + [None] * 5 + shaking[10:] + [None] * 60 + shaking[:5]
    squares = face.track(people, SIZE, 30, 0.45)
    assert face.spans([s is not None for s in squares], 30) == [(0, 25), (85, 90)]
    steps = [abs(a.x - b.x) for a, b in zip(squares[:24], squares[1:25])]
    assert max(steps) < 0.5 * 0.004 * 640


def test_what_is_made_anew():
    at = face.square(face.head(someone(), SIZE), SIZE, 0.45)
    masks = {kind: np.asarray(face.area(at.inside(someone(), SIZE), 320, kind, 0)) > 0 for kind in face.AREAS}
    ys, xs = np.nonzero(masks["face"])
    chin = ((0.36 * 360 - at.y) / at.side) * 320
    assert ys.max() == pytest.approx(chin, abs=3) and abs(xs.mean() - 160) < 3
    assert not (masks["face"] & ~masks["head"]).any() and masks["head"].sum() > 1.5 * masks["face"].sum()
    wider = np.asarray(face.area(at.inside(someone(), SIZE), 320, "face", 0.2)) > 0
    assert wider.sum() > 1.3 * masks["face"].sum()
    # It turns with the head
    leaning = someone(turned=0.6)
    ys, xs = np.nonzero(np.asarray(face.area(face.square(face.head(leaning, SIZE), SIZE, 0.45).inside(leaning, SIZE), 320, "head", 0)))
    assert xs[ys < np.percentile(ys, 20)].mean() > xs[ys > np.percentile(ys, 80)].mean() + 10
    assert not np.asarray(face.area(None, 64)).any()
    with pytest.raises(ValueError, match="face_area"):
        face.area(someone(), 64, "nose")


def test_there_and_back():
    """A square that is put back unchanged leaves the frame as it was, also between pixels and at the edge."""
    ys, xs = np.mgrid[0:360, 0:640]
    frame = Image.fromarray(np.stack([128 + 100 * np.sin(xs / 23), 128 + 100 * np.cos(ys / 19), 60 + xs / 5], -1).astype(np.uint8))
    for at in (face.Square(100.37, 50.81, 143.3), face.Square(-30.5, -12.2, 150.7), face.Square(0, -140, 640)):
        part = face.cut(frame, at, 480)
        out = face.Paste()(frame, part, at, Image.new("L", (480, 480), 255), part)
        assert np.abs(np.asarray(out, int) - np.asarray(frame, int)).max() <= 4


def test_only_the_mask_changes_and_the_colours_are_corrected():
    frame = Image.new("RGB", SIZE, (100, 120, 140))
    at = face.square(face.head(someone(), SIZE), SIZE, 0.45)
    before, mask = face.cut(frame, at, 320), face.area(at.inside(someone(), SIZE), 320)
    made = Image.new("RGB", (320, 320), (110, 112, 140))  # what was there, with the colours a little off
    out = np.asarray(face.Paste()(frame, made, at, mask, before), int)
    assert np.abs(out - (100, 120, 140)).max() <= 1
    out = np.asarray(face.Paste(colour=False)(frame, made, at, mask, before), int)
    x, y, height = face.head(someone(), SIZE)
    assert tuple(out[round(y + 0.2 * height), round(x)]) == (110, 112, 140) and tuple(out[-1, -1]) == (100, 120, 140) == tuple(out[round(y), round(x + height)])


def test_the_picture_is_framed_like_the_video(portrait):
    out, found = face.portrait(portrait, detect(portrait)["people"][0], 256, 0.45)
    x, y, height = face.head(detect(portrait)["people"][0], portrait.size)
    assert found and out.size == (256, 256)
    out, found = face.portrait(Image.new("RGB", (100, 300), "red"), None, 256, 0.45)
    assert not found and out.getpixel((128, 5))[0] > 200 and out.getpixel((5, 128)) == face.GREY


def test_following_whoever_was_clicked():
    left, right = someone(0.2, k=0.09), someone(0.8, k=0.04)
    poses = [{"people": []}, {"people": [left, right]}, {"people": [right, left]}, {"people": [right]}]
    assert pose.follow(poses, "largest", (2, 0.79, 0.31)) == [None, right, right, right]
    assert pose.follow(poses, "largest", (0, 0.25, 0.3)) == [None, left, left, right]  # the only one left
    assert pose.follow([{"people": []}], at=(0, 0.5, 0.5)) == [None]


def test_finding_faces():
    people = [someone(0.8), someone(0.2), {"body": [None, [0.5, 0.5]] + [None] * 16}]
    [first, second] = face.boxes({"width": 640, "height": 360, "people": people})
    assert first["x"] == pytest.approx(0.2, abs=0.01) and second["x"] == pytest.approx(0.8, abs=0.01)
    assert first["box"][0] < first["x"] < first["box"][2] and first["box"][3] == pytest.approx(0.36, abs=0.01)


# ---------------------------------------------------------------- the service


def pixels(path):
    return [np.asarray(f, int) for f in video.read_frames(path)]


def test_a_new_face(client, clip, portrait, tmp_path):
    job = change(client, clip, portrait, seed=3)
    assert job["status"] == "done" and job["kind"] == "face" and job["seed"] == 3, job["error"]
    info = job["info"]
    assert info["size"] == [160, 288] and info["frames"] == 60 and info["face"] | {"pixels": 0} == {"frames": 60, "made_at": 624, "pixels": 0, "found": True}
    call = MockSampler.calls[-1]
    assert call["replace"] is True and call["size"] == (624, 624) and call["steps"] == 6
    old, new = pixels(clip), pixels(saved(client, tmp_path, job))
    assert len(new) == 60
    x, y, height = face.head(detect(walker(30))["people"][0], (160, 288))
    around = np.ones((288, 160), bool)
    around[int(y - height) : int(y + height), int(x - height) : int(x + height)] = False
    assert np.abs(new[30] - old[30])[around].mean() < 2 < np.abs(new[30] - old[30])[~around].mean()
    assert (tmp_path / "outputs" / job["id"] / "video.mp4").is_file()


def test_only_a_part_of_the_video(client, clip, portrait, tmp_path):
    job = change(client, clip, portrait, start=1, seconds=0.5, keep="false")
    assert job["info"]["frames"] == 15 and not any((tmp_path / "outputs").iterdir())
    old, new = pixels(clip), pixels(saved(client, tmp_path, job))
    changes = [np.abs(a - b).max() > 60 for a, b in zip(old, new)]
    assert len(new) == 60 and changes == [30 <= i < 45 for i in range(60)]
    job = change(client, clip, portrait, start=1, seconds=0.5, keep_rest="false")
    assert len(pixels(saved(client, tmp_path, job))) == 15


def test_parts_without_a_face_stay(client, portrait, tmp_path, monkeypatch):
    with video.VideoWriter(tmp_path / "gone.mp4", 10) as writer:
        for i in range(40):
            writer.write(walker(i) if i < 12 or i >= 30 else Image.new("RGB", (160, 288), (20, 30, 40)))
    job = change(client, tmp_path / "gone.mp4", portrait, segment_frames=17)
    assert job["info"]["frames"] == 40 and job["info"]["face"]["frames"] == 22 and len(MockSampler.calls) == 2  # each part starts from the picture
    assert job["progress"] == {"step": 12, "total": 12}
    old, new = pixels(tmp_path / "gone.mp4"), pixels(saved(client, tmp_path, job))
    assert len(new) == 40 and [np.abs(a - b).max() > 60 for a, b in zip(old, new)] == [i < 12 or i >= 30 for i in range(40)]


def test_it_keeps_sound_and_frame_rate(client, loud_clip, portrait, tmp_path):
    fast = tmp_path / "fast.mp4"
    video.export(loud_clip, fast, "mp4", fps=50)
    info = video.probe(saved(client, tmp_path, change(client, fast, portrait)))
    assert info.fps == 50 and info.audio and info.duration == pytest.approx(2, abs=0.1)
    assert video.probe(saved(client, tmp_path, change(client, fast, portrait, fps=25))).fps == 25


def test_no_face(client, portrait, tmp_path):
    with video.VideoWriter(tmp_path / "empty.mp4", 10) as writer:
        for _ in range(5):
            writer.write(Image.new("RGB", (64, 64), (30, 30, 30)))
    assert change(client, tmp_path / "empty.mp4", portrait)["error"] == "No face was found in this part of the video."
    assert "no frames" in change(client, tmp_path / "empty.mp4", portrait, start=9)["error"]


@pytest.mark.parametrize("data, says", [({"face_area": "nose"}, "face_area must be one of"), ({"person_x": 0.5}, "go together"), ({"face_share": 3}, "face_share must be between")])
def test_wrong_settings(client, clip, portrait, data, says):
    assert says in change(client, clip, portrait, expect=400, **data)["detail"]


def test_looking_first(client, clip, portrait, tmp_path):
    job = change(client, clip, None, path="/api/face/check", face_area="head")
    assert job["kind"] == "face_check" and job["info"]["face"]["frames"] == 60 and not MockSampler.calls and not any((tmp_path / "outputs").iterdir())
    assert len(pixels(saved(client, tmp_path, job))) == 60
    found = client.post("/api/face/find", data={"wait": "true"}, files={"image": ("a.png", png(walker(0)))}).json()
    assert found["status"] == "done" and len(found["info"]["faces"]) == 1 and found["videos"] == []
    assert client.post("/api/face/find", files={"image": ("a.png", b"no")}).status_code == 400


# ---------------------------------------------------------------- together with a new video


@pytest.mark.parametrize("mode", engine.MODES)
def test_a_character_with_a_picture_of_its_face(client, clip, character, portrait, tmp_path, mode):
    files = {"video": ("walk.mp4", clip.read_bytes()), "image": ("hero.png", png(character)), "face": ("face.png", png(portrait))}
    job = client.post("/api/animate", data={"wait": "true", "mode": mode, "seed": 4, "steps": 2}, files=files).json()
    assert job["status"] == "done" and job["info"]["face"]["frames"] == 60, job["error"]
    assert job["progress"] == {"step": 4, "total": 4} and job["params"]["face"] == "face.png" and job["seed"] == 4
    first, second = MockSampler.calls
    assert (first["replace"], second["replace"]) == (mode == "replace", True) and second["size"] == (624, 624) and second["seed"] == 4
    before, after = (pixels(saved(client, tmp_path, job, url)) for url in (job["extras"]["before"], job["videos"][0]["url"]))
    assert len(before) == len(after) == 60 and before[0].shape == after[0].shape
    kept = json.loads((tmp_path / "outputs" / job["id"] / "job.json").read_text("utf-8"))
    assert kept["info"]["face"]["found"] is True
    again = TestClient(create_app(Engine("mock"), tmp_path / "outputs", tmp_path / "motions")).get(f"/api/jobs/{job['id']}").json()
    assert again["extras"].keys() == {"pose", "before"}


def test_a_new_video_stays_when_no_face_is_in_it(client, clip, character, portrait, monkeypatch, tmp_path):
    monkeypatch.setattr(face, "track", lambda people, *_: [None] * len(people))
    files = {"video": ("walk.mp4", clip.read_bytes()), "image": ("hero.png", png(character)), "face": ("face.png", png(portrait))}
    job = client.post("/api/animate", data={"wait": "true"}, files=files).json()
    assert job["status"] == "done" and job["info"]["face"] is None and len(pixels(saved(client, tmp_path, job))) == 60 and "before" not in job["extras"]


def test_the_face_uses_the_light_of_the_video(clip, portrait, monkeypatch, tmp_path):
    """The LoRAs of replace, and those of the first pass are the ones of its own mode."""
    used = []
    real = Engine._sampling
    monkeypatch.setattr(Engine, "_sampling", lambda self, mock, opts, adapters, hooks: used.append(adapters) or real(self, mock, opts, adapters, hooks))
    Engine("mock").animate(clip, portrait, "", "", engine.Options(steps=1, seconds=0.5), engine.Hooks(tmp_path), None, portrait)
    assert used == [{"fast": 1.0}, {"fast": 1.0, "relight": 1.0}]


def test_send_still_works(client, clip, character):
    assert send(client, "/api/animate", clip, character, person_x=0.4, person_y=0.2, person_at=1)["status"] == "done"
