"""The face picture: what it becomes for the model, and its way there from the API."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from test_api import env, png  # noqa: F401  (env is a fixture)
from test_queue_and_plots import params, stopped

torch = pytest.importorskip("torch")
from modules import face  # noqa: E402

FACE = {"face": ("face.png", png((30, 40), (200, 90, 60)), "image/png")}


def test_the_whole_face_is_on_the_square_and_in_the_frame():
    picture = np.zeros((40, 20, 3), dtype=np.uint8)
    picture[:, :10] = 200
    on_square = face.square(picture)
    assert on_square.shape == (40, 40, 3) and (on_square[:, 10:30] == picture).all() and (on_square[:, 0] == 100).all()
    in_frame = face.frame(picture, 96, 64)
    assert in_frame.shape == (64, 96, 3) and in_frame.dtype == np.uint8
    middle = in_frame[:, 32:64]
    assert middle[32, 4].mean() > 190 and middle[32, 27].mean() < 10
    assert face.frame(picture, 64, 96).shape == (96, 64, 3)


def test_the_strength_of_the_tokens():
    seen, other = torch.zeros(1, 4, 6), torch.ones(1, 4, 6, dtype=torch.float64)
    assert face.add_tokens(seen, other, 0) is seen
    for strength in (0.25, 1):
        tokens = face.add_tokens(seen, other, strength)
        assert tokens.shape == (1, 8, 6) and (tokens[:, :4] == 0).all() and (tokens[:, 4:] == strength).all()


def test_the_face_is_a_frame_where_the_finished_ones_are():
    clean, picture = torch.zeros(1, 16, 2, 8, 8), torch.ones(1, 16, 1, 8, 8)
    indices, others = torch.tensor([[0, 12]]), [torch.arange(1, 12)[None], torch.tensor([[13, 14]]), None]
    frames, places = face.add_frame(clean, indices, others, picture, backwards=True)
    assert frames.shape[2] == 3 and (frames[:, :, 2] == 1).all() and places.tolist() == [[0, 12, 14 + face.FAR]]
    assert face.add_frame(clean, indices, others, picture, backwards=False)[1].tolist() == [[0, 12, -face.FAR]]


def test_the_real_worker_shows_the_face_to_the_model(tmp_path):
    pytest.importorskip("diffusers")
    kinds = ["Original", "Original with Endframe", "F1", "Video", "Video F1"]
    runs = [{"model_type": kind, **more} for kind in kinds for more in ({}, {"face": True}, {"face": True, "face_hold": True, "face_strength": 0})]
    done = subprocess.run([sys.executable, str(Path(__file__).with_name("tiny_worker.py")), str(tmp_path), json.dumps(runs)],
                          capture_output=True, text=True, encoding="utf-8", timeout=110)
    results = [json.loads(line[4:]) for line in done.stdout.splitlines() if line.startswith("RUN ")]
    assert len(results) == len(runs), done.stderr[-3000:]
    for kind, (plain, tokens, held) in zip(kinds, zip(*[iter(results)] * 3)):
        assert not any(r["error"] for r in (plain, tokens, held)), kind
        assert plain["files"] == tokens["files"] == held["files"] >= 2 and len(plain["sections"]) == 2
        for without, seen, frame in zip(plain["sections"], tokens["sections"], held["sections"]):
            assert (without["tokens"], seen["tokens"], frame["tokens"]) == (5, 10, 5)
            # The face is all white, and half of its strength is what the start image has.
            assert seen["seen"] == pytest.approx((without["seen"] + 1) / 2, abs=0.02)
            assert seen["at"] == without["at"] and frame["at"][:-1] == without["at"] and frame["last_clean"] == 1
            assert frame["clean"][0] == without["clean"][0] + 1
            assert frame["at"][-1] < min(frame["at"][:-1]) if "F1" in kind else frame["at"][-1] > max(frame["at"][:-1] + frame["new"])


@pytest.mark.parametrize("path, files", [
    ("generate", {}), ("batch", {"images": ("a.png", png(), "image/png")}),
    ("extend", {"video": ("v.mp4", b"mp4", "video/mp4")}),
])
def test_every_way_to_make_a_video_takes_a_face(env, path, files):  # noqa: F811
    r = env.client.post(f"/api/{path}", data={"prompt": "a fox", "face_strength": 0.8, "face_hold": "true"}, files=FACE | files)
    assert r.status_code == 202, r.text
    kw = env.submitted[-1]
    assert kw["face_image"].shape == (40, 30, 3) and (kw["face_strength"], kw["face_hold"]) == (0.8, True)
    env.client.post(f"/api/{path}", data={"prompt": "a fox"}, files=files)
    assert env.submitted[-1]["face_image"] is None


def test_the_face_of_a_sequence_and_of_a_plot(env):  # noqa: F811
    images = [("images", ("a.png", png(), "image/png"))] * 2
    assert env.client.post("/api/sequence", data={"prompt": "a fox"}, files=[*images, ("face", FACE["face"])]).status_code == 202
    assert env.submitted[-1]["face_image"] is not None and env.submitted[-1]["face_strength"] == 0.6
    axis = {"prompt": "a fox", "x": '{"axis": "face_strength", "values": [0, 1]}'}
    assert env.client.post("/api/plot", data=axis).status_code == 400
    assert env.client.post("/api/plot", data=axis, files=FACE).status_code == 202
    assert [kw["face_strength"] for kw in env.submitted[-2:]] == [0, 1] and env.submitted[-1]["face_image"] is not None


def test_a_face_that_cannot_be(env):  # noqa: F811
    assert env.client.post("/api/generate", data={"prompt": "x"}, files={"face": ("a.png", b"no", "image/png")}).status_code == 400
    assert env.client.post("/api/generate", data={"prompt": "x", "face_strength": 2}, files=FACE).status_code == 400


def test_the_face_comes_back_with_the_last_settings_and_in_presets(env):  # noqa: F811
    c = env.client
    c.post("/api/generate", data={"prompt": "a fox", "remember": "true", "face_strength": 0.4}, files=FACE)
    state = c.get("/api/last-state").json()
    assert state["settings"]["face_strength"] == 0.4 and "face" not in state["settings"]
    assert c.get(state["files"]["face_image"].replace("/api/framepack", "/api")).status_code == 200
    preset = {"steps": 9, "face_strength": 0.3, "face_hold": True}
    assert c.put("/api/presets/Original/faces", json=preset).status_code == 200
    assert c.get("/api/presets/Original/faces").json().items() >= preset.items()
    c.post("/api/generate", data={"prompt": "a fox", "preset": "faces"}, files=FACE)
    assert (env.submitted[-1]["face_strength"], env.submitted[-1]["face_hold"]) == (0.3, True)


def test_a_waiting_job_keeps_its_face(env, tmp_path):  # noqa: F811
    first = stopped(env, tmp_path)
    first.add_job(params(tmp_path, face_image=np.full((6, 4, 3), 33, dtype=np.uint8), face_strength=0.9, face_hold=True))
    second = stopped(env, tmp_path)
    assert second.resume() == {"loaded": 1, "problems": []}
    job, = second.get_all_jobs()
    assert job.params["face_image"].shape == (6, 4, 3) and (job.params["face_strength"], job.params["face_hold"]) == (0.9, True)
