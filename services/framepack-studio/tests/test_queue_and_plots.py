"""Plots, and keeping the queue: over a restart, and as a file. The videos are real but tiny."""

import io
import json
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
from test_api import env, png  # noqa: F401  (env is a fixture)

from modules import grid_builder, plot
from modules.video_queue import Job, JobStatus, JobType, VideoJobQueue

cv2 = pytest.importorskip("cv2")


def write_video(path, shade, frames=4, size=(64, 48)):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 8, size)
    for _ in range(frames):
        writer.write(np.full((size[1], size[0], 3), shade, dtype=np.uint8))
    writer.release()
    return str(path)


def read_video(path):
    capture, frames = cv2.VideoCapture(str(path)), []
    while (item := capture.read())[0]:
        frames.append(item[1])
    capture.release()
    return frames


def video_worker(job_stream=None, prompt_text="", steps=0, seed=0, output_dir="", **params):
    """Makes a video as bright as it has steps."""
    assert "plot" not in params and "plot_cell" not in params
    if "fail" in prompt_text:
        job_stream.output_queue.push(("error", "ValueError: no"))
    else:
        job_stream.output_queue.push(("file", write_video(Path(output_dir) / f"v{steps}_{seed}.mp4", steps * 2, frames=seed)))
    job_stream.output_queue.push(("end", None))


# ---------------------------------------------------------------------------- plots

@pytest.mark.parametrize("text, values", [
    ("10-30 [3]", [10, 20, 30]), ("0.05-0.95[3]", [0.05, 0.5, 0.95]), ("a fox, a dog ,", ["a fox", "a dog"]), ("5", ["5"]), ("", []),
])
def test_axis_values(text, values):
    assert plot.parse_values(text) == values


def test_a_plot_from_start_to_end(env):  # noqa: F811
    c = env.client
    env.queue.set_worker_function(video_worker)
    body = c.post("/api/plot", data={
        "prompt": "a red fox", "seed": 5, "wait": "true", "save_metadata": "true",
        "x": json.dumps({"axis": "steps", "values": "20-100 [3]"}),
        "y": json.dumps({"axis": "prompt_replace", "values": ["red", "blue"]}),
    }).json()
    assert body["status"] == "done" and body["kind"] == "plot" and body["progress"] == {"step": 600, "total": 600}
    assert len(body["children"]) == 6
    child = c.get(body["children"][1].removeprefix("/api/framepack").replace("/jobs", "/api/jobs") if "framepack" in body["children"][1] else body["children"][1]).json()
    assert child["parent"] == body["id"] and child["cell"] == "Steps: 20 · Replace in the prompt: blue" and child["prompt"] == "a blue fox"
    # Without an image all videos start from the same (noise) picture, and the plot is a playable video of its own.
    assert [kw["steps"] for kw in env.submitted] == [20, 20, 60, 60, 100, 100]
    frames = read_video(env.queue.get_job(body["id"]).result)
    assert len(frames) == 5
    height, width, _ = frames[0].shape
    right_bottom = frames[0][height - 30, width - 30]
    assert abs(int(right_bottom.mean()) - 200) < 15
    info = c.get("/api/outputs").json()["outputs"]
    assert [o["kind"] for o in info].count("plot") == 1


def test_plots_are_checked(env):  # noqa: F811
    steps = {"axis": "steps", "values": [1, 2]}
    for data in [{"x": "{}"}, {"x": {"axis": "size", "values": [1]}}, {"x": {"axis": "steps", "values": []}}, {"x": {"axis": "steps", "values": [0]}},
                 {"x": {"axis": "steps", "values": "a, b"}}, {"x": {"axis": "cache", "values": ["fast"]}}, {"x": steps, "y": steps}, {"x": steps, "z": steps},
                 {"x": {"axis": "prompt_replace", "values": ["cat", "dog"]}}, {"x": {"axis": "seed", "values": "1-500 [101]"}},
                 {"x": {"axis": "seed", "values": "1-50 [50]"}, "y": {"axis": "steps", "values": [1, 2, 3]}},
                 {"x": {"axis": "end_frame_strength", "values": [0.5]}}]:
        fields = {k: v if isinstance(v, str) else json.dumps(v) for k, v in data.items()}
        assert env.client.post("/api/plot", data={"prompt": "a fox", **fields}).status_code == 400, data
    assert env.queue.get_all_jobs() == []


def test_a_plot_with_models_uses_the_end_frame_where_it_can(env):  # noqa: F811
    r = env.client.post("/api/plot", data={"prompt": "a fox", "x": '{"axis": "model", "values": ["original", "f1"]}'},
                        files={"image": ("a.png", png(), "image/png"), "end_frame": ("b.png", png(), "image/png")})
    assert r.status_code == 202
    assert [(kw["model_type"], kw["end_frame_image"] is not None) for kw in env.submitted] == [("Original with Endframe", True), ("F1", False)]


def test_grid_layout_with_missing_and_shorter_videos(tmp_path):
    videos = {(0, 0, 0): write_video(tmp_path / "a.mp4", 255, frames=2), (1, 0, 1): write_video(tmp_path / "b.mp4", 128, frames=6, size=(32, 48))}
    axes = [{"label": "Steps", "values": [1, 2]}, {"label": "Seed", "values": [7]}, {"label": "Prompt", "values": ["a long text " * 20, "b"]}]
    first = grid_builder.assemble(videos, axes, str(tmp_path / "grid.mp4"))
    frames = read_video(tmp_path / "grid.mp4")
    assert len(frames) == 6 and frames[0].shape[1::-1] == first.size
    # The shorter one holds its last frame.
    assert (frames[5] > 240).sum() > 0.8 * 64 * 48 * 3
    with pytest.raises(RuntimeError):
        grid_builder.assemble({}, axes, str(tmp_path / "none.mp4"))


def test_large_plots_stay_playable(tmp_path):
    video = write_video(tmp_path / "a.mp4", 99, frames=1, size=(640, 480))
    first = grid_builder.assemble({(x, 0, 0): video for x in range(10)}, [{"label": "Seed", "values": list(range(10))}], str(tmp_path / "grid.mp4"))
    assert max(first.size) <= 3840 and all(side % 2 == 0 for side in first.size)


def test_a_failed_video_leaves_a_hole_and_cancelling_stops_the_rest(env):  # noqa: F811
    c = env.client
    env.queue.set_worker_function(video_worker)
    body = c.post("/api/plot", data={"prompt": "a fox", "seed": 3, "wait": "true", "x": '{"axis": "prompt_add", "values": ["runs", "fails"]}'}).json()
    assert body["status"] == "done" and len(body["videos"]) == 1
    body = c.post("/api/plot", data={"prompt": "fail", "wait": "true", "x": '{"axis": "steps", "values": [1, 2]}'}).json()
    assert body["status"] == "error" and "could be made" in body["error"]

    slow = lambda job_stream=None, **_: (time.sleep(0.3), video_worker(job_stream=job_stream, **_))
    env.queue.set_worker_function(slow)
    plot_id = c.post("/api/plot", data={"prompt": "a fox", "seed": 3, "x": '{"axis": "steps", "values": [1, 2, 3, 4]}'}).json()["id"]
    c.delete(f"/api/jobs/{plot_id}")
    assert {j.status for j in env.queue.get_all_jobs() if j.parent_job_id == plot_id or j.id == plot_id} == {JobStatus.CANCELLED}
    # A finished plot goes with its videos.
    count = len(env.queue.get_all_jobs())
    assert c.delete(f"/api/jobs/{plot_id}", params={"remove": True}).status_code == 200
    assert len(env.queue.get_all_jobs()) == count - 5
    assert c.delete("/api/jobs/finished").json()["removed"] == count - 5 and c.get("/api/jobs").json() == []


# ---------------------------------------------------------------------------- keeping the queue

def params(tmp_path, **more):
    (tmp_path / "loras").mkdir(exist_ok=True)
    for name in ("a", "b", "c"):
        (tmp_path / "loras" / f"{name}.safetensors").touch()
    return {"model_type": "F1", "input_image": np.full((8, 12, 3), 90, dtype=np.uint8), "prompt_text": "a fox", "seed": 5, "steps": 12,
            "num_cleaned_frames": 7, "selected_loras": ["c"], "lora_loaded_names": ["a", "c", "b"], "lora_values": [1.0, 0.4, 1.0],
            "output_dir": "/elsewhere"} | more


def stopped(env, tmp_path):  # noqa: F811
    """A queue whose worker never gets anywhere, as if the app is stopped now."""
    queue = VideoJobQueue(tmp_path, env.settings)
    queue.set_worker_function(lambda **_: None)
    return queue


def wait_until(check):
    for _ in range(200):
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("It took too long")


def test_waiting_jobs_survive_a_restart(env, tmp_path):  # noqa: F811
    first = stopped(env, tmp_path)
    video = tmp_path / "input_files" / "clip.mp4"
    video.parent.mkdir()
    video.write_bytes(b"video")
    first.add_job(params(tmp_path))
    first.add_job(params(tmp_path, model_type="Video F1", input_image=str(video)))
    plot_axes = [{"axis": "steps", "label": "Steps", "values": [1, 2]}]
    first.add_job(params(tmp_path, plot=plot_axes, input_image=None), JobType.GRID,
                  [params(tmp_path, steps=s, plot=plot_axes, plot_cell=[i]) for i, s in enumerate((1, 2))])
    wait_until(lambda: first.get_all_jobs()[0].status == JobStatus.RUNNING)
    first.save()

    second = stopped(env, tmp_path)
    assert second.saved_count() == 4 and second.get_all_jobs() == []
    second.add_job(params(tmp_path, prompt_text="a new one"))  # doesn't lose the old ones
    assert stopped(env, tmp_path).saved_count() == 5
    assert second.resume() == {"loaded": 4, "problems": []} and second.saved_count() == 0
    new, image, extended, *cells = [j for j in sorted(second.get_all_jobs(), key=lambda j: j.created_at) if j.job_type == JobType.SINGLE]
    assert new.params["prompt_text"] == "a new one"
    assert image.params["input_image"].shape == (8, 12, 3) and image.params["num_cleaned_frames"] == 7 and image.params["output_dir"] == env.settings.get("output_dir")
    # The weight stays with its LoRA, whatever the order of the files.
    assert dict(zip(image.params["lora_loaded_names"], image.params["lora_values"]))["c"] == 0.4 and image.params["selected_loras"] == ["c"]
    assert extended.params["input_image"] == extended.params["input_image_path"] == str(video)
    assert [c.params["plot_cell"] for c in cells] == [[0], [1]] and len({c.parent_job_id for c in cells}) == 1

    third = stopped(env, tmp_path)
    assert third.discard_saved() == 5 and stopped(env, tmp_path).saved_count() == 0
    assert not list((tmp_path / "queue_images").glob("*.png"))


def test_what_cannot_be_resumed_is_not_lost(env, tmp_path):  # noqa: F811
    env.queue.set_worker_function(lambda **_: None)
    env.queue.add_job(params(tmp_path))
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    env.queue.add_job(params(tmp_path, model_type="Video", input_image=str(video), prompt_text="go on"))
    video.unlink()
    second = stopped(env, tmp_path)
    result = second.resume()
    assert result["loaded"] == 1 and result["problems"][0].startswith("go on: ") and second.saved_count() == 1
    # It is still there after another restart, and works once its file is back.
    third = stopped(env, tmp_path)
    video.write_bytes(b"video")
    assert third.saved_count() == 2 and third.resume() == {"loaded": 2, "problems": []} and third.saved_count() == 0


def test_the_queue_as_a_file(env, tmp_path):  # noqa: F811
    c = env.client
    assert c.get("/api/queue/export").status_code == 404
    env.queue.set_worker_function(lambda **_: None)  # the first one goes on forever
    video = tmp_path / "input_files" / "clip.mp4"
    video.parent.mkdir()
    video.write_bytes(b"video")
    keyframe = tmp_path / "input_files" / "key.png"
    keyframe.write_bytes(png())
    for more in ({}, {"model_type": "Video", "input_image": str(video)}, {"model_type": "Sequence", "sequence_image_paths": [str(keyframe), "", str(keyframe)]}):
        env.queue.add_job(params(tmp_path, **more))
    archive = c.get("/api/queue/export")
    assert archive.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    assert "queue.json" in names and "input_files/clip.mp4" in names and "input_files/key.png" in names

    other = tmp_path / "other"
    other.mkdir()
    env.settings.settings["input_files_dir"] = str(other / "input_files")
    queue = stopped(env, other)
    (other / "queue.zip").write_bytes(archive.content)
    assert queue.import_file(other / "queue.zip") == {"loaded": 3, "problems": []}
    jobs = queue.get_all_jobs()
    assert Path(jobs[1].params["input_image"]).parent == other / "input_files" and Path(jobs[1].params["input_image"]).read_bytes() == b"video"
    first, gap, last = jobs[2].params["sequence_image_paths"]
    assert first == last and Path(first).read_bytes() == png() and gap == "" and jobs[0].params["steps"] == 12
    again = queue.import_file(other / "queue.zip")
    assert again == {"loaded": 0, "problems": ["3 of the videos are in the queue already"]}
    # Those that were cancelled since are made after all.
    queue.cancel_job(jobs[1].id)
    assert queue.import_file(other / "queue.zip") == {"loaded": 1, "problems": ["2 of the videos are in the queue already"]}
    assert queue.get_job(jobs[1].id).status.value == "pending" and Path(queue.get_job(jobs[1].id).params["input_image"]).is_file()

    assert c.post("/api/queue/import", files={"file": ("q.json", b"nonsense")}).status_code == 400


def test_an_imported_file_cannot_point_at_other_files(env, tmp_path):  # noqa: F811
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"secret")
    key = "11111111-1111-4111-8111-111111111111"
    record = {"status": "pending", "input_video": str(secret), "params": {"model_type": "Video", "prompt_text": "x", "output_dir": "/etc"}}
    body = env.client.post("/api/queue/import", files={"file": ("q.json", json.dumps({key: record, "../x": record}).encode())}).json()
    assert body["loaded"] == 0 and "missing" in body["problems"][0] and "ID" in body["problems"][1]


def test_queues_of_framepack_studio_are_read(env, tmp_path):  # noqa: F811
    key = "22222222-2222-4222-8222-222222222222"
    old = {key: {"id": key, "status": "pending", "prompt": "an old fox", "negative_prompt": "", "seed": 9, "steps": 11, "model_type": "Original",
                 "use_teacache": False, "loras": {"style": 0.7}, "saved_input_image_path": f"queue_images/{key}_input.png"},
           "33333333-3333-4333-8333-333333333333": {"status": "completed", "prompt": "done"}}
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("queue.json", json.dumps(old))
        archive.writestr(f"queue_images/{key}_input.png", png())
    body = env.client.post("/api/queue/import", files={"file": ("queue_export.zip", data.getvalue())}).json()
    assert body == {"loaded": 1, "problems": []}
    job = env.queue.get_job(key)
    assert job.params["prompt_text"] == "an old fox" and job.params["steps"] == 11 and job.params["input_image"].shape == (48, 64, 3)


def test_jobs_run_in_order_and_a_broken_worker_call_does_not_block(env, tmp_path):  # noqa: F811
    seen = []

    def worker(job_stream=None, seed=0, prompt_text=""):  # doesn't take the other parameters
        seen.append(seed)
        job_stream.output_queue.push(("end", None))

    env.queue.set_worker_function(worker)
    bad = env.queue.add_job({"seed": 1, "nonsense": True})
    good = [env.queue.add_job({"seed": s}) for s in (2, 3, 4)]
    wait_until(lambda: env.queue.get_job(good[-1]).status == JobStatus.COMPLETED)
    assert seen == [2, 3, 4] and env.queue.get_job(bad).status == JobStatus.FAILED and "nonsense" in env.queue.get_job(bad).error
    assert isinstance(env.queue.get_job(bad), Job)


def test_input_files_go_with_their_jobs(env, tmp_path, monkeypatch):  # noqa: F811
    files = tmp_path / "input_files"
    files.mkdir()
    name = "241224_101500_123_4567_"
    old = [name + "clip.mp4", name + "clip.mov", name + "clip.webm", name + "keyframe_1.png", "0123abcd_clip.mkv", "241224_101500_123_9_keyframe_1.png"]
    used = [name + "used.mov", "241224_101500_123_1_keyframe_1.png", "241224_101500_123_1_keyframe_2.png"]
    others = ["my holiday.mp4", "notes.txt"]  # the folder is a setting: it may hold more than our copies
    for file in (*old, *used, *others):
        (files / file).write_bytes(b"x")
    queue = stopped(env, tmp_path)
    queue.add_job(params(tmp_path, model_type="Video", input_image=str(files / used[0])))
    queue.add_job(params(tmp_path, model_type="Sequence", input_image=None, sequence_image_paths=[str(files / f) for f in used[1:]]))
    queue.save()
    assert len(list(files.iterdir())) == 11  # new files may belong to a job that is being added

    now = time.time()
    monkeypatch.setattr("modules.video_queue.time.time", lambda: now + 700)
    queue.save()
    assert {f.name for f in files.iterdir()} == {*used, *others}
    # The same after a restart, before the queue is resumed.
    stopped(env, tmp_path).save()
    assert {f.name for f in files.iterdir()} == {*used, *others}
