"""The service from end to end, with the mock instead of the models."""

import io
import json
import time
import zipfile
from pathlib import Path

import pytest
from conftest import png
from fastapi.testclient import TestClient
from PIL import Image

from wan_animate import clips, loras, video
from wan_animate.api import create_app
from wan_animate.engine import ClipOptions, Engine, Options, output_fps, output_size
from wan_animate.mock import MockClips, MockSampler


@pytest.fixture
def client(tmp_path):
    MockSampler.calls.clear()
    MockClips.calls.clear()
    return TestClient(create_app(Engine("mock"), tmp_path / "outputs", tmp_path / "motions"))


def send(client, path, clip=None, image=None, expect=200, **data):
    files = {}
    if clip:
        files["video"] = ("walk.mp4", clip.read_bytes(), "video/mp4")
    if image:
        files["image"] = ("hero.png", png(image), "image/png")
    answer = client.post(path, data={"wait": "true", **data}, files=files)
    assert answer.status_code == expect, answer.text
    return answer.json()


def saved(client, tmp_path, job, url=None):
    path = tmp_path / "result.mp4"
    path.write_bytes(client.get(url or job["videos"][0]["url"]).content)
    return path


# ---------------------------------------------------------------- videos


def test_animate(client, clip, character, tmp_path):
    job = send(client, "/api/animate", clip, character, prompt="a dance", seed=5)
    assert job["status"] == "done" and job["seed"] == 5 and job["variant"] == "mock" and job["prompt"] == "a dance"
    info = job["info"]
    assert info["frames"] == 60 and info["fps"] == 30 and info["fitted"] is True and info["missing"] == 0 and info["segments"] == 1
    path = saved(client, tmp_path, job)
    assert len(list(video.read_frames(path))) == 60 and [video.probe(path).width, video.probe(path).height] == info["size"]
    assert info["size"][0] < info["size"][1]  # as the character's picture
    assert len(list(video.read_frames(saved(client, tmp_path, job, job["extras"]["pose"])))) == 60
    call = MockSampler.calls[-1]
    assert call["steps"] == 6 and call["replace"] is False and call["prompt"] == "a dance"
    kept = json.loads((tmp_path / "outputs" / job["id"] / "job.json").read_text(encoding="utf-8"))
    assert kept["params"]["video"] == "walk.mp4" and kept["params"]["retarget"] == "bones"
    assert not list(Path(client.app.state.jobs.scratch.name).glob("*/video*"))  # the uploads are gone


def test_replace_keeps_the_video_around_the_person(client, clip, character, tmp_path):
    job = send(client, "/api/animate", clip, character, mode="replace", fast="false", steps=2)
    assert job["info"]["size"][0] / job["info"]["size"][1] == pytest.approx(160 / 288, rel=0.05) and "fitted" not in job["info"]
    frame = next(video.read_frames(saved(client, tmp_path, job)))
    corner = frame.getpixel((frame.width - 5, frame.height - 5))
    assert all(abs(a - b / 2) < 8 for a, b in zip(corner, (20, 30, 40)))  # half of it, under the mock's skeleton
    assert MockSampler.calls[-1]["steps"] == 2


def test_long_videos_are_made_in_parts(client, clip, character):
    job = send(client, "/api/animate", clip, character, segment_frames=33, context_frames=5)
    call = MockSampler.calls[-1]
    assert job["info"]["segments"] == len(call["segments"]) == 2 and call["segments"][1].carried == 5 and job["info"]["frames"] == 60


def test_a_part_of_the_video_and_another_speed(client, clip, character):
    job = send(client, "/api/animate", clip, character, start=0.5, seconds=1, fps=16)
    assert job["info"]["frames"] == 16 and job["info"]["fps"] == 16
    job = send(client, "/api/animate", clip, character, seconds=0.1, fps=10)  # one frame
    assert job["status"] == "done" and job["info"]["frames"] == 1


def test_sound(client, loud_clip, character, tmp_path):
    assert video.probe(saved(client, tmp_path, send(client, "/api/animate", loud_clip, character))).audio
    assert not video.probe(saved(client, tmp_path, send(client, "/api/animate", loud_clip, character, audio="false"))).audio


def test_looking_at_the_motion_first(client, clip, character, tmp_path):
    job = send(client, "/api/motion", clip, character)
    assert job["kind"] == "motion" and job["info"]["fitted"] and job["progress"] == {"step": 60, "total": 60}
    assert not MockSampler.calls and not any((tmp_path / "outputs").iterdir())
    assert len(list(video.read_frames(saved(client, tmp_path, job)))) == 60
    assert send(client, "/api/motion", clip)["status"] == "done"
    assert send(client, "/api/motion", clip, character, mode="replace")["status"] == "done"
    assert len(client.app.state.engine._poses) == 1  # found once


def test_nobody_in_the_video(client, character, tmp_path):
    with video.VideoWriter(tmp_path / "empty.mp4", 10) as writer:
        for _ in range(5):
            writer.write(Image.new("RGB", (64, 64), (30, 30, 30)))
    job = send(client, "/api/animate", tmp_path / "empty.mp4", character)
    assert job["status"] == "error" and job["error"].startswith("Nobody was found") and not job["videos"]


def test_other_formats(client, clip, character):
    job = send(client, "/api/animate", clip, character, seconds=0.5)
    url = job["videos"][0]["url"]
    gif = client.get(url, params={"format": "gif", "fps": 10, "width": 100, "download": True})
    assert gif.content[:4] == b"GIF8" and "wan-" in gif.headers["content-disposition"]
    assert client.get(url, params={"format": "avi"}).status_code == 400
    assert client.get(url.replace("/0", "/1")).status_code == 404


@pytest.mark.parametrize("data, says", [
    ({"mode": "fly"}, "mode must be one of"), ({"steps": 0}, "steps must be between"), ({"width": 512}, "go together"),
    ({"loras": "["}, "not valid JSON"), ({"loras": '{"x": 1}'}, "no LoRA 'x'"), ({"variant": "q9"}, "no model 'q9'"), ({"context_frames": 3}, "1, 5"),
    ({"motion": "0" * 12}, "Send one of"),
])
def test_wrong_settings(client, clip, character, data, says):
    assert says in send(client, "/api/animate", clip, character, expect=400, **data)["detail"]


def test_wrong_files(client, clip, character, tmp_path):
    (tmp_path / "x.mp4").write_text("no video")
    assert "no video" in send(client, "/api/animate", tmp_path / "x.mp4", character, expect=400)["detail"]
    assert "Send one of" in send(client, "/api/animate", None, character, expect=400)["detail"]
    answer = client.post("/api/animate", files={"image": ("x.png", b"no picture"), "video": ("x.mp4", clip.read_bytes())})
    assert answer.status_code == 400 and "not a picture" in answer.json()["detail"]


# ---------------------------------------------------------------- from a picture


def sprite(size=(32, 48)) -> Image.Image:
    """Something red in the middle of nothing."""
    img = Image.new("RGBA", size)
    img.paste((255, 0, 0, 255), (8, 8, 24, 40))
    return img


def test_a_video_from_a_picture(client, character, tmp_path):
    job = send(client, "/api/image-to-video", image=character, prompt="she waves", seconds=1, seed=3)
    assert job["status"] == "done" and job["kind"] == "clip" and job["seed"] == 3 and job["info"]["transparent"] is False
    assert job["info"]["frames"] == 17 and job["info"]["size"][0] < job["info"]["size"][1]
    call = MockClips.calls[-1]
    assert call["steps"] == 4 and call["guidance"] == 1 and call["last"] is False and call["adapters"] == [{"fast_clip:high": 1.0}, {"fast_clip:low": 1.0}]
    path = saved(client, tmp_path, job)
    assert len(list(video.read_frames(path))) == 17
    # It can move somebody else afterwards, and is still there after a restart.
    again = TestClient(create_app(Engine("mock"), tmp_path / "outputs", tmp_path / "motions")).get("/api/jobs").json()
    assert [j["id"] for j in again] == [job["id"]] and again[0]["kind"] == "clip"
    send(client, "/api/image-to-video", image=character, fast="false", seconds=0.25)
    assert MockClips.calls[-1]["steps"] == 20 and MockClips.calls[-1]["guidance"] == 3.5 and MockClips.calls[-1]["adapters"] == [{}, {}]


def test_the_two_models_take_turns(client, clip, character):
    send(client, "/api/image-to-video", image=character, seconds=0.25)
    assert client.get("/api/health").json()["loaded"] == ["image to video mock"]
    send(client, "/api/animate", clip, character, seconds=0.2)
    assert client.get("/api/health").json()["loaded"] == ["mock"]


def test_sprites_stay_transparent(client, tmp_path):
    job = send(client, "/api/image-to-video", image=sprite(), prompt="it jumps", seconds=0.5, loop="true")
    assert job["info"]["transparent"] is True and job["info"]["frames"] == 8  # the ninth is the first one again
    call = MockClips.calls[-1]
    assert call["last"] is True and call["prompt"].endswith("it jumps") and "transparent background" in call["prompt"] and call["adapters"][1] == {"transparent:low": 1.0, "fast_clip:low": 1.0}
    url = job["videos"][0]["url"]
    assert client.get(url).headers["content-type"] == "video/webm"
    sheet = Image.open(io.BytesIO(client.get(url, params={"format": "sheet"}).content))
    w, h = job["info"]["size"]
    assert sheet.mode == "RGBA" and sheet.size == (3 * w, 3 * h)
    assert sheet.getpixel((w // 2, h // 2))[3] == 255 and sheet.getpixel((w // 2, 2))[3] == 0
    with zipfile.ZipFile(io.BytesIO(client.get(url, params={"format": "zip", "width": 64}).content)) as archive:
        assert len(archive.namelist()) == 8 and Image.open(archive.open("0000.png")).width == 64
    for fmt, start in {"png": b"\x89PNG", "gif": b"GIF8", "webm": b"\x1a\x45\xdf\xa3"}.items():
        assert client.get(url, params={"format": fmt, "fps": 8}).content.startswith(start)
    corner = next(video.read_frames(saved(client, tmp_path, job, f"{url}?format=mp4"))).getpixel((3, 3))
    assert all(c > 250 for c in corner)  # on white
    assert send(client, "/api/image-to-video", image=sprite(), transparent="off", seconds=0.25)["videos"][0]["url"]
    assert MockClips.calls[-1]["adapters"][0] == {"fast_clip:high": 1.0}


def test_cut_out_pictures_have_room_to_move():
    small, wide = sprite(), sprite((32, 48)).rotate(90)
    first, last = clips.cut_out([small, wide], (480, 480), 0.1)
    left, top, right, bottom = first.getchannel("A").getbbox()
    assert (right - left) % 16 == 0 and (bottom - top) == 2 * (right - left)  # whole pixels
    assert min(left, top, 480 - right, 480 - bottom) >= 48
    assert last.getchannel("A").getbbox()[2] > right  # in the same scale, so that it doesn't grow or jump
    assert not clips.is_transparent(sprite().convert("RGB")) and clips.is_transparent(sprite())
    assert [clips.frame_count(s) for s in (0.25, 1, 5, 8)] == [5, 17, 81, 129]


def test_loras_of_the_two_denoisers(tmp_path, monkeypatch):
    names = ["jump_high_noise", "jump_low_noise", "Style-HighNoise", "slow motion", "high_and_low"]
    assert [loras.stage(n) for n in names] == ["high", "low", "high", None, None]
    for name in names:
        (tmp_path / f"{name}.safetensors").touch()
    monkeypatch.setattr(loras, "FOLDER", tmp_path)
    opts = ClipOptions(loras={"jump_high_noise": 0.5, "jump_low_noise": 0.7, "slow motion": 1}, fast=False).validate()
    assert opts.adapters("high", False) == {"own/jump_high_noise": 0.5, "own/slow motion": 1.0}
    assert opts.adapters("low", True) == {"transparent:low": 1.0, "own/jump_low_noise": 0.7, "own/slow motion": 1.0}
    assert loras.ADDONS["fast_clip"].files[0].endswith("high_noise_model.safetensors") and len(loras.ADDONS["fast"].files) == 1


def test_wrong_settings_from_a_picture(client, character):
    assert "seconds must be between" in send(client, "/api/image-to-video", image=character, expect=400, seconds=60)["detail"]
    files = {"image": ("a.png", png(character)), "last_image": ("b.png", png(character))}
    assert client.post("/api/image-to-video", files=files, data={"loop": "true"}).status_code == 400
    assert client.post("/api/image-to-video", files=files, data={"wait": "true", "seconds": 0.25}).json()["status"] == "done" and MockClips.calls[-1]["last"]


# ---------------------------------------------------------------- jobs


def test_waiting_and_cancelling(client, clip, character, monkeypatch, tmp_path):
    monkeypatch.setenv("WAN_MOCK_DELAY", "0.1")
    first = send(client, "/api/animate", clip, character, expect=202, wait="false", steps=60)
    second = send(client, "/api/animate", clip, character, expect=202, wait="false")
    assert second["status"] == "queued" and second["queue_position"] >= 1
    assert client.post("/api/unload").status_code == 409
    deadline = time.time() + 20
    while not (now := client.get(f"/api/jobs/{first['id']}").json())["preview"] and time.time() < deadline:
        time.sleep(0.05)
    assert now["status"] == "running" and now["progress"]["total"] == 60
    assert client.get(now["preview"]).content.startswith(b"\x89PNG")
    client.delete(f"/api/jobs/{second['id']}")
    client.delete(f"/api/jobs/{first['id']}")
    for job in (first, second):
        assert client.get(f"/api/jobs/{job['id']}", params={"wait": True}).json()["status"] == "cancelled"
    assert not any((tmp_path / "outputs").iterdir())
    assert client.post("/api/unload").json()["unloaded"] == ["mock"] and client.get("/api/health").json()["loaded"] == []
    assert all(j["kind"] == "animate" for j in client.get("/api/jobs").json())


def test_videos_are_still_there_after_a_restart(client, clip, character, tmp_path):
    job = send(client, "/api/animate", clip, character, seconds=0.2)
    def restarted():
        return TestClient(create_app(Engine("mock"), tmp_path / "outputs", tmp_path / "motions"))

    again = restarted().get("/api/jobs").json()
    assert [j["id"] for j in again] == [job["id"]] and again[0]["videos"] == job["videos"] and again[0]["params"] == job["params"] and again[0]["extras"]
    assert client.delete(f"/api/jobs/{job['id']}", params={"remove": True}).status_code == 200
    assert client.get("/api/jobs").json() == restarted().get("/api/jobs").json() == []
    assert (tmp_path / "outputs" / job["id"] / "video.mp4").is_file()


# ---------------------------------------------------------------- motions


def test_the_motion_library(client, clip, character, tmp_path):
    answer = client.post("/api/motions", data={"name": "  Walk   cycle ", "start": 0.5, "seconds": 1}, files={"video": ("walk.mp4", clip.read_bytes())})
    motion = answer.json()
    assert answer.status_code == 201 and motion["name"] == "Walk cycle" and motion["duration"] == pytest.approx(1, abs=0.05)
    assert client.get(f"/api/motions/{motion['id']}/thumbnail").content[:2] == b"\xff\xd8"
    assert client.get(f"/api/motions/{motion['id']}/video").headers["content-type"] == "video/mp4"
    job = send(client, "/api/animate", None, character, motion=motion["id"])
    assert job["info"]["frames"] == 30 and job["params"]["motion_name"] == "Walk cycle"
    other = client.post("/api/motions", data={"name": "Again", "source_job": job["id"]}).json()
    assert [m["name"] for m in client.get("/api/motions").json()] == ["Again", "Walk cycle"]
    assert client.patch(f"/api/motions/{other['id']}", data={"name": "Zebra"}).json()["name"] == "Zebra"
    assert client.patch(f"/api/motions/{other['id']}", data={"name": "  "}).status_code == 400
    assert client.delete(f"/api/motions/{other['id']}").status_code == 204
    assert len(client.get("/api/motions").json()) == 1 and client.get(f"/api/motions/{other['id']}/video").status_code == 404
    assert client.get("/api/motions/..%2f..%2fx/video").status_code == 404
    assert client.post("/api/motions", data={"name": "x", "start": 60}, files={"video": ("walk.mp4", clip.read_bytes())}).status_code == 400
    assert len(list((tmp_path / "motions").iterdir())) == 1


# ---------------------------------------------------------------- the rest


def test_models_and_options(client, monkeypatch, tmp_path):
    models = client.get("/api/models").json()
    assert models["default"] == "mock" and {"q4_k_m", "q8_0"} <= {v["name"] for v in models["variants"]} and [a["name"] for a in models["addons"]] == ["pose", "fast", "relight", "fast_clip", "transparent", "transparent_vae"]
    assert next(v for v in models["variants"] if v["name"] == "q4_k_m")["image_to_video"] == {"approx_download_gb": 31.3, "downloaded": False, "loaded": False}
    assert send(client, "/api/models/load", variant="mock")["status"] == "done" and client.get("/api/models").json()["loaded"] == "mock"
    assert send(client, "/api/models/download", name="mock")["status"] == "done"
    options = client.get("/api/options").json()
    assert options["options"]["steps"] == {"default": None, "min": 1, "max": 60, "description": options["options"]["steps"]["description"]}
    (tmp_path / "loras").mkdir()
    (tmp_path / "loras" / "style.safetensors").touch()
    monkeypatch.setattr(loras, "FOLDER", tmp_path / "loras")
    assert client.get("/api/loras").json()["loras"] == ["style"]
    assert Options(loras={"style": 0.5}, mode="replace").validate().adapters() == {"fast": 1.0, "relight": 1.0, "own/style": 0.5}


def test_sizes_and_frame_rates():
    assert output_size(Options(), (1920, 1080)) == (848, 480) and output_size(Options(aspect="9:16", resolution="720p"), (1, 1)) == (720, 1280)
    assert output_size(Options(width=500, height=700), (1, 1)) == (496, 704)
    assert all(side % 16 == 0 for side in output_size(Options(), (333, 1000)))
    assert [output_fps(Options(), f) for f in (24, 60, 120, 29.97, 5)] == [24, 30, 30, 29.97, 8] and output_fps(Options(fps=16), 60) == 16


def test_the_saved_description_is_up_to_date(client):
    saved = json.loads((Path(__file__).parent.parent / "openapi.json").read_text(encoding="utf-8"))
    now = client.get("/openapi.json").json()
    assert saved["paths"].keys() == now["paths"].keys()
