"""The service from end to end, with the mock instead of the models."""

import json
import time
from pathlib import Path

import pytest
from conftest import png
from fastapi.testclient import TestClient
from PIL import Image

from wan_animate import loras, video
from wan_animate.api import create_app
from wan_animate.engine import Engine, Options, output_fps, output_size
from wan_animate.mock import MockSampler


@pytest.fixture
def client(tmp_path):
    MockSampler.calls.clear()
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
    assert models["default"] == "mock" and {"q4_k_m", "q8_0"} <= {v["name"] for v in models["variants"]} and [a["name"] for a in models["addons"]] == ["pose", "fast", "relight"]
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
