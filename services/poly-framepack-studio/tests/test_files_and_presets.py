"""The Outputs page, frames, saved processing setups, reading settings back, and clean-up."""

import importlib.util
import io
import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from test_api import env, png  # noqa: F401  (env is a fixture)
from test_queue_and_plots import write_video

from modules import paths
from modules.settings import Settings


def test_outputs(env, tmp_path):  # noqa: F811
    root, c = tmp_path / "outputs", env.client
    assert c.get("/api/outputs").json() == {"total": 0, "outputs": []}
    names = ["250101_120000_123_7_9.mp4", "250101_120000_123_7_33.mp4", "250101_120000_123_7_combined.mp4", "250101_120001_000_1_plot.mp4", "mine.mp4",
             "postprocessed_output/saved_videos/batch_1/up scaled#1.mp4", "postprocessed_output/temp_processing/temp.mp4"]
    for i, name in enumerate(names):
        write_video(root / name, 100 + i)
        os.utime(root / name, (1000 + i, 1000 + i))
    (root / "250101_120000_123_7.json").write_text(json.dumps({
        "prompt": "a fox", "seed": 7, "model_type": "Video F1", "use_magcache": False, "use_teacache": True, "teacache_num_steps": 30,
        "resolutionW": 512, "loras": {"style_a": 0.5}, "latent_type": "Green Screen", "num_cleaned_frames": 4}))
    body = c.get("/api/outputs").json()
    # The longest video of a job only, and nothing temporary.
    assert body["total"] == 5 and [(Path(o["name"]).name, o["kind"]) for o in body["outputs"]] == [
        ("up scaled#1.mp4", "processed"), ("mine.mp4", "other"), ("250101_120001_000_1_plot.mp4", "plot"),
        ("250101_120000_123_7_combined.mp4", "extended"), ("250101_120000_123_7_33.mp4", "generated")]
    assert len(c.get("/api/outputs", params={"limit": 2, "offset": 4}).json()["outputs"]) == 1
    for item in body["outputs"]:
        assert c.get(item["url"]).headers["content-type"] == "video/mp4", item
        assert Image.open(io.BytesIO(c.get(item["thumbnail"]).content)).size == (64, 48)
        assert c.get(item["last_frame"]).headers["content-type"] == "image/png"
    made = body["outputs"][3]
    assert made["prompt"] == "a fox" and made["seed"] == 7 and body["outputs"][1]["info"] is None
    info = c.get(made["info"]).json()
    assert info["generation_type"] == "Video F1" and info["metadata"]["resolutionW"] == 512
    assert info["settings"] == {"prompt": "a fox", "seed": 7, "cache": "teacache", "teacache_steps": 30, "width": 512, "loras": {"style_a": 0.5},
                                "latent_type": "green", "context_frames": 4}
    # They are sources like the jobs' videos are.
    done = c.post("/api/loop", data={"source_job": body["outputs"][0]["id"], "wait": "true"}).json()
    assert done["status"] == "done"
    c.post("/api/generate", data={"prompt": "x", "image_from_job": body["outputs"][1]["id"], "wait": "true"})
    assert env.submitted[-1]["input_image"].shape == (48, 64, 3)
    (tmp_path / "secret.mp4").write_bytes(b"secret")
    for bad in ("../secret.mp4", "250101_120000_123_7.json", "nope.mp4", "..%2Fsecret.mp4"):
        assert c.get(f"/api/outputs/video/{bad}").status_code == 404
        assert c.post("/api/loop", data={"source_job": f"output:{bad}"}).status_code == 404


def test_frames(env):  # noqa: F811
    c = env.client
    job = c.post("/api/frames", data={"every": 2, "wait": "true"}, files={"video": ("clip.mp4", b"video", "video/mp4")}).json()
    name = job["info"]["frames"]
    assert job["status"] == "done" and job["videos"] == [] and job["info"]["count"] == 6
    assert [(s["name"], s["frames"]) for s in c.get("/api/frames").json()] == [(name, 6)]
    frames = c.get(f"/api/frames/{name}").json()["frames"]
    assert [f["name"] for f in frames][:2] == ["frame_0.png", "frame_2.png"]
    assert c.get(frames[1]["url"]).headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(c.get(frames[1]["url"], params={"width": 32}).content)).size == (32, 24)
    left = c.post(f"/api/frames/{name}/delete", json={"frames": ["frame_2.png", "frame_4.png"]}).json()["frames"]
    assert len(left) == 4 and "frame_2.png" not in [f["name"] for f in left]
    assert c.post(f"/api/frames/{name}/delete", json={"frames": ["../../x"]}).status_code == 404
    video = c.post(f"/api/frames/{name}/video", data={"fps": 12, "title": "again", "wait": "true"}).json()
    assert video["status"] == "done" and len(video["videos"]) == 1
    assert c.delete(f"/api/frames/{name}").status_code == 204 and c.get(f"/api/frames/{name}").status_code == 404
    assert c.delete("/api/frames/..").status_code in (404, 405)


def test_several_videos_at_once(env):  # noqa: F811
    c = env.client
    gen = c.post("/api/generate", data={"prompt": "a fox", "wait": "true"}).json()
    files = [("videos", (f"{n}.mp4", n.encode(), "video/mp4")) for n in ("one", "two")]
    ops = '[{"op": "loop"}]'
    body = c.post("/api/postprocess", data={"operations": ops, "source_jobs": json.dumps([gen["id"]]), "wait": "true"}, files=files).json()
    assert body["status"] == "done" and [c.get(v["url"]).content for v in body["videos"]] == [b"one", b"two", b"fake mp4"]
    assert body["progress"]["step"] == body["progress"]["total"] == 100
    assert c.post("/api/postprocess", data={"operations": ops, "source_job": gen["id"]}, files=files).status_code == 400
    second = c.post("/api/loop", data={"source_job": f"{body['id']}/1", "wait": "true"}).json()
    assert c.get(second["videos"][0]["url"]).content == b"two" and c.post("/api/loop", data={"source_job": f"{body['id']}/7"}).status_code == 404
    # One that fails doesn't lose the others.
    real = env.toolbox.tb_process_video_batch
    env.toolbox.tb_process_video_batch = lambda videos, *a, **k: None if "one" in videos[0] else real(videos, *a, **k)
    body = c.post("/api/postprocess", data={"operations": ops, "wait": "true"}, files=files).json()
    assert body["status"] == "done" and len(body["videos"]) == 1 and body["info"]["failed"][0].startswith("one")


def test_workflows_and_filter_presets(env):  # noqa: F811
    c = env.client
    paths.TOOLBOX_DATA_DIR.mkdir(parents=True, exist_ok=True)
    old = {"None": {"active_steps": [], "params": {}}, "old one": {"active_steps": ["export", "frames", "upscale"], "params": {
        "upscale_model": "RealESRGAN_x2plus", "upscale_factor": 1.5, "tile_size": 256, "fps_mode": "2x Frames", "speed_factor": 1.0,
        "frames_use_streaming": True, "export_format": "GIF", "export_quality": 70, "export_max_width": 800, "brightness": 0}}}
    (paths.TOOLBOX_DATA_DIR / "workflow_presets.json").write_text(json.dumps(old))
    try:
        saved = c.get("/api/workflows").json()
        assert list(saved) == ["old one"] and [s["op"] for s in saved["old one"]] == ["upscale", "interpolate", "export"]
        assert saved["old one"][1] == {"op": "interpolate", "speed": 1.0, "streaming": True, "interpolation": "2x"}
        assert c.post("/api/postprocess", data={"operations": json.dumps(saved["old one"])}, files={"video": ("a.mp4", b"a")}).status_code == 202
        ops = [{"op": "loop", "loops": 3}]
        assert c.put("/api/workflows/new one", json=ops).json() == ops
        assert c.get("/api/workflows").json()["new one"] == ops
        assert c.put("/api/workflows/bad", json=[{"op": "sharpen"}]).status_code == 400
        assert c.delete("/api/workflows/new one").status_code == 204 and c.delete("/api/workflows/new one").status_code == 404

        assert c.put("/api/filter-presets/mine", json={"blur": 2}).status_code == 200
        presets = c.get("/api/options").json()["postprocess"]["filter_presets"]
        assert next(iter(presets)) == "none" and presets["mine"] == {"blur": 2} and "cinematic" in presets
        assert c.delete("/api/filter-presets/cinematic").status_code == 204 and "cinematic" not in c.get("/api/filter-presets").json()
        assert c.put("/api/filter-presets/none", json={}).status_code == 400 and c.delete("/api/filter-presets/none").status_code == 404
        assert c.put("/api/filter-presets/x", json={"glow": 2}).status_code == 400
    finally:
        for file in paths.TOOLBOX_DATA_DIR.glob("*_presets.json"):
            file.unlink()


def test_settings_from_a_file(env):  # noqa: F811
    c = env.client
    meta = {"prompt": "a fox", "seed": 3, "steps": 20, "model_type": "Sequence", "sequence_prompts": ["a", "b"], "sequence_seconds": [1, 2], "chain_segments": False}
    body = c.post("/api/metadata", files={"file": ("x.json", json.dumps(meta).encode())}).json()
    assert body == {"generation_type": "Sequence", "settings": {"prompt": "a fox", "seed": 3, "steps": 20, "prompts": ["a", "b"], "segment_seconds": [1, 2], "chain": False}}
    info, out = PngInfo(), io.BytesIO()
    for key, value in {"prompt": "1", "seed": "44", "gs": "10.5", "use_magcache": "True", "model_type": "F1", "end_frame_strength": "None", "combine_with_source": "False"}.items():
        info.add_text(key, value)
    Image.new("RGB", (8, 8)).save(out, format="PNG", pnginfo=info)
    body = c.post("/api/metadata", files={"file": ("x.png", out.getvalue())}).json()
    assert body == {"generation_type": "F1", "settings": {"prompt": "1", "seed": 44, "distilled_cfg": 10.5, "cache": "magcache", "combine_with_source": False}}
    for bad in (b"nothing", png(), b"[1]", b'{"a": 1}'):
        assert c.post("/api/metadata", files={"file": ("x", bad)}).status_code == 400


def test_the_new_settings(env, monkeypatch):  # noqa: F811
    c = env.client
    now = c.get("/api/settings").json()
    assert now["save_metadata"]["value"] is True and now["startup_model_type"]["value"] == "" and "F1" in now["startup_model_type"]["choices"]
    assert now["mp4_crf"]["default"] == 16 and now["system_prompt_template"]["default"].startswith("{")
    env.settings.settings["startup_model_type"] = "None"  # FramePack Studio's
    assert c.get("/api/settings").json()["startup_model_type"]["value"] == ""
    before = dict(env.settings.settings)
    r = c.put("/api/settings", json={"startup_model_type": "F1", "gpu_memory_preservation": 6.5, "toolbox_autosave_enabled": False})
    assert r.json()["gpu_memory_preservation"]["value"] == 6.5 and env.toolbox.autosave is False
    assert Settings().get("startup_model_type") == "F1"
    assert c.put("/api/settings", json={"startup_model_type": "F9"}).status_code == 400
    env.settings.settings = before
    paths.SETTINGS_DIR.joinpath("settings.json").unlink()


def test_temporary_results_and_clean_up(env):  # noqa: F811
    c, temp = env.client, env.toolbox.temp_dir
    temp.mkdir()

    def unsaved(videos, *_, **__):
        (temp / "result.mp4").write_bytes(b"result")
        return str(temp / "result.mp4")

    env.toolbox.tb_process_video_batch = unsaved
    body = c.post("/api/loop", data={"wait": "true"}, files={"video": ("a.mp4", b"a")}).json()
    assert body["info"] == {"temporary": True}
    kept = c.post(f"/api/jobs/{body['id']}/save").json()
    assert kept["info"] == {} and "kept_" in kept["videos"][0]["url"] + str(env.toolbox.out_dir.glob("kept_*").__next__())
    assert c.post("/api/cleanup").json() == {"report": "Cleaned"} and not temp.exists()
    assert c.get(kept["videos"][0]["url"]).content == b"result"
    env.queue.set_worker_function(lambda **_: None)  # never ends
    c.post("/api/generate", data={"prompt": "a fox"})
    assert c.post("/api/cleanup").status_code == 409


def test_the_size_of_a_video(env):  # noqa: F811
    size = lambda **q: tuple(env.client.get("/api/size", params=q).json().values())
    assert size(width=640, height=640) == (640, 640) and size(width=640, height=360) == (640, 384)
    assert size(width=640, height=640, image_width=1920, image_height=1080) == (832, 480)


def test_the_real_toolbox_takes_videos_apart(env, tmp_path, monkeypatch):  # noqa: F811
    for module in ("torch", "devicetorch", "realesrgan"):
        if not importlib.util.find_spec(module):
            pytest.skip(f"needs {module}")
    ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    monkeypatch.setattr(shutil, "which", lambda name, *_, **__: ffmpeg)  # or it would be downloaded
    from modules.toolbox_app import MessageManager, VideoProcessor

    env.settings.settings["toolbox_autosave_enabled"] = False
    toolbox = VideoProcessor(MessageManager(), env.settings)
    folder = toolbox.tb_extract_frames(write_video(tmp_path / "clip.mp4", 90, frames=9), 2)
    name = os.path.basename(folder)
    assert toolbox.tb_get_extracted_frame_folders() == [name]
    frames = toolbox.tb_get_frames_from_folder(name)
    assert len(frames) == 5
    toolbox.tb_delete_single_frame(frames[0])
    out = toolbox.tb_reassemble_frames_to_video(folder, 8, "my video")
    assert Path(out).name.startswith("my video") and np.array(Image.open(frames[1])).shape == (48, 64, 3)
    toolbox.temp_dir.joinpath("x.mp4").touch()
    toolbox.tb_clear_temporary_files()
    assert not list(toolbox.temp_dir.iterdir()) and Path(out).exists()
