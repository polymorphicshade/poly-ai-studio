"""Presets, the last state, the settings and the LoRA scan over the HTTP API."""

import json

from test_api import env, png  # noqa: F401  (env is a fixture)

from modules import DUMMY_LORA_NAME, last_state, loras, paths


def test_presets_can_be_saved_and_used(env):  # noqa: F811
    c = env.client
    body = {"prompt": "a fox", "steps": 12, "cache": "teacache", "latent_type": "white", "loras": {"style_a": 0.5}}
    assert c.put("/api/presets/F1/quick one", json=body).json() == body
    assert "quick one" in c.get("/api/presets").json()["F1"]
    assert c.get("/api/presets/F1/quick one").json() == body
    c.post("/api/generate", data={"model": "f1", "preset": "quick one", "wait": "true"})
    assert env.submitted[-1]["steps"] == 12 and env.submitted[-1]["use_teacache"] and env.submitted[-1]["latent_type"] == "White"
    assert c.put("/api/presets/F1/x", json={"nope": 1}).status_code == 400
    assert c.put("/api/presets/F9/x", json={}).status_code == 400
    assert c.delete("/api/presets/F1/quick one").status_code == 204
    assert c.delete("/api/presets/F1/quick one").status_code == 404 and c.get("/api/presets/F1/quick one").status_code == 404


def test_presets_of_the_old_ui_are_read(env):  # noqa: F811
    paths.SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    (paths.SETTINGS_DIR / "generation_presets.json").write_text(json.dumps(
        {"Original": {"old": {"steps": 9, "cache_type": "MagCache", "latent_type": "Green Screen", "seed": 5, "randomize_seed": True}}}))
    assert env.client.get("/api/presets/Original/old").json() == {"steps": 9, "cache": "magcache", "latent_type": "green"}


def test_last_state(env, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(last_state, "DEFAULT_DIR", tmp_path / "last")
    c = env.client
    c.post("/api/generate", data={"prompt": "not kept", "wait": "true"})
    assert c.get("/api/last-state").status_code == 404
    c.post("/api/generate", data={"prompt": "a fox", "steps": 11, "remember": "true", "wait": "true"},
           files={"image": ("a.png", png(), "image/png")})
    state = c.get("/api/last-state").json()
    assert state["generation_type"] == "Original" and state["settings"]["prompt"] == "a fox" and state["settings"]["steps"] == 11
    assert state["files"]["end_frame_image"] is None and c.get(state["files"]["input_image"]).status_code == 200
    files = [("images", (f"{i}.png", png(), "image/png")) for i in range(3)]
    c.post("/api/sequence", data={"prompts": '["a", "b"]', "remember": "true", "wait": "true"}, files=files)
    state = c.get("/api/last-state").json()
    assert state["generation_type"] == "Sequence" and state["settings"]["prompts"] == ["a", "b"] and state["files"]["sequence_image_3"]


def test_settings(env):  # noqa: F811
    c = env.client
    assert c.get("/api/settings").json()["mp4_crf"]["value"] == 16
    assert c.put("/api/settings", json={"mp4_crf": 20, "clean_up_videos": False}).json()["mp4_crf"]["value"] == 20
    for bad in ({"mp4_crf": 99}, {"clean_up_videos": "yes"}, {"output_dir": "/etc"}):
        assert c.put("/api/settings", json=bad).status_code == 400
    c.put("/api/settings", json={"mp4_crf": 16, "clean_up_videos": True})


def test_lora_scan(tmp_path):
    names = ["gone"]
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.safetensors").touch()
    assert loras.scan(str(tmp_path), names)[1:] == [DUMMY_LORA_NAME]
    (tmp_path / "a.pt").touch(), (tmp_path / "notes.txt").touch()
    loras.scan(str(tmp_path), names)
    assert [n.replace("\\", "/") for n in names] == ["a", "sub/b"]
