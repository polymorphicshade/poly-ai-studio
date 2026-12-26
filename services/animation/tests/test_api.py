import io
import json
import zipfile
from pathlib import Path

import pytest
from conftest import HAND, STANDING, Client, png
from PIL import Image

from animation_studio.app import create_app


def test_projects(client):
    new = client.post("/api/projects", json={}).json()
    assert new["name"] == "New animation" and new["settings"]["retarget"] == "bones" and new["run"]["state"] == "idle"
    url = f"/api/projects/{new['id']}"
    got = client.patch(url, json={"name": " Jump ", "settings": {"strength": 0.5}}).json()
    assert got["name"] == "Jump" and got["settings"]["strength"] == 0.5 and got["settings"]["hands"] is True
    for bad in ({"strength": 9}, {"colour": "red"}, {"retarget": "x"}):
        assert client.patch(url, json={"settings": bad}).status_code == 422
    assert client.get(url).json()["settings"] == got["settings"]
    [row] = client.get("/api/projects").json()
    assert row["name"] == "Jump" and row["avatar"] is None and row["state"] == "idle"
    assert client.delete(url).status_code == 204 and client.get("/api/projects").json() == [] and client.get(url).status_code == 404


def test_everything_answers_404_for_something_unknown(client):
    url = f"/api/projects/{client.post('/api/projects', json={}).json()['id']}"
    for path in ("/api/projects/x", f"{url}/avatar", f"{url}/motion", f"{url}/motion/thumbnails/0", f"{url}/frames/x/image", f"{url}/frames/x/picture", f"{url}/videos/x", f"{url}/export"):
        assert client.get(path).status_code == 404, path
    assert client.post("/api/projects/x/run", json={}).status_code == 404


def test_service(client, gateway):
    assert client.get("/api/health").json()["loaded"] == [] and client.post("/api/unload").json() == {"unloaded": [], "vram": None}
    gateway.down.add("framepack")
    assert client.get("/api/needs").json() == {"qwen-image": True, "framepack": False}


def test_the_motion_and_its_frames(client, clip):
    url = client.ready(clip, 3)
    project = client.get(url).json()
    motion = project["motion"]
    assert (motion["width"], motion["height"], motion["fps"], motion["duration"]) == (320, 180, 25, 2.0) and motion["name"] == "walk.mp4"
    assert len(motion["thumbnails"]) == 50 and motion["thumbnails"][-1] == 1.96
    assert client.get(f"{url}/motion/thumbnails/49").status_code == 200 and client.get(f"{url}/motion/thumbnails/50").status_code == 404
    assert client.get(f"{url}/motion", headers={"Range": "bytes=0-9"}).status_code == 206  # to jump around in it
    assert [f["time"] for f in project["frames"]] == [0, 0.98, 1.96]
    first = project["frames"][0]
    assert Image.open(io.BytesIO(client.get(f"{url}/frames/{first['id']}/image").content)).size == (320, 180)
    times = lambda **pick: [f["time"] for f in client.post(f"{url}/frames", json=pick).json()["frames"]]
    assert times(every=0.5, end=1.2) == [0, 0.5, 1.0]
    assert client.get(url).json()["frames"][0]["id"] == first["id"]  # it was there already
    assert times(times=[1.5, 99], add=True) == [0, 0.5, 1.0, 1.5, 1.96]
    client.patch(url, json={"settings": {"loop": True}})
    assert times(count=4, start=0.4, end=1.2) == [0.4, 0.6, 0.8, 1.0]  # the end is the start of the next round
    for bad in ({}, {"count": 3, "every": 1}, {"every": 0.1}, {"count": 10}, {"count": 3, "start": 5}, {"count": 3, "start": 1, "end": 0.5}):
        assert client.post(f"{url}/frames", json=bad).status_code == 400, bad
    assert len(client.get(url).json()["frames"]) == 4
    names = zipfile.ZipFile(io.BytesIO(client.get(f"{url}/export?what=frames").content)).namelist()
    assert names[0] == "01-0.40s.png" and len(names) == 4
    frame = client.get(url).json()["frames"][1]["id"]
    assert len(client.delete(f"{url}/frames/{frame}").json()["frames"]) == 3


def test_a_part_of_a_video(client, clip):
    url = f"/api/projects/{client.post('/api/projects', json={}).json()['id']}"
    put = lambda data, **part: client.put(f"{url}/motion", files={"file": ("a.mp4", data)}, data=part)
    assert put(clip, start=0.5, seconds=1).json()["motion"]["duration"] == pytest.approx(1, abs=0.05)
    assert put(clip, start=9).status_code == 400 and put(b"not a video").status_code == 400
    assert client.get(url).json()["motion"]["duration"] == pytest.approx(1, abs=0.05)  # the one before stays


def test_a_picture_that_is_none(client):
    url = f"/api/projects/{client.post('/api/projects', json={}).json()['id']}"
    assert client.put(f"{url}/avatar", files={"image": ("a.png", b"no")}).status_code == 400
    assert client.put(f"{url}/avatar", files={"image": ("a.png", b"")}).status_code == 400
    client.put(f"{url}/avatar", files={"image": ("a.png", png((50, 80), (0, 0, 0, 0), "RGBA"))})
    assert Image.open(io.BytesIO(client.get(f"{url}/avatar").content)).getpixel((5, 5)) == (217, 217, 217)


def test_from_a_video_to_a_video(client, gateway, clip, config):
    url = client.ready(clip, 3, seed=7, description="A knight")
    done = client.run(url)
    assert done["run"]["error"] is None and done["fitted"] is True
    # The avatar and each frame
    assert [json.loads(d["options"][0]) for d in gateway.did("controlnet/detect")] == [{"hands": True, "face": True}] * 4
    pictures = gateway.did("controlnet")
    assert [len(p["references"]) for p in pictures] == [1, 2, 2]  # the first picture is shown to the others
    assert "<image2>" not in pictures[0]["prompt"][0] and "<image2>" in pictures[1]["prompt"][0]
    pose = json.loads(pictures[0]["pose"][0])
    assert (pose["width"], pose["height"]) == (done["size"]["width"], done["size"]["height"]) == (int(pictures[0]["width"][0]), int(pictures[0]["height"][0]))
    [person] = pose["people"]
    assert person == done["frames"][0]["pose"] and person.keys() == {"body", "left_hand"}
    assert pictures[0]["seed"] == ["7"] and "steps" not in pictures[0]
    [video] = gateway.did("sequence")
    assert video["width"] == video["height"] == ["640"]
    assert len(video["images"]) == 3 and json.loads(video["segment_seconds"][0]) == [1.2, 1.2] and json.loads(video["prompts"][0]) == ["", ""]
    assert Image.open(io.BytesIO(video["images"][0])).size == (done["size"]["width"], done["size"]["height"])
    [speed] = gateway.did("postprocess")
    assert speed["source_job"] == ["job8"] and json.loads(speed["operations"][0])[0]["speed"] == done["timing"]["speed"] == pytest.approx(1.224, abs=0.001)
    [made] = done["videos"]
    assert made["seconds"] == pytest.approx(1.96, abs=0.01) and made["seed"] == 7
    assert client.get(f"{url}/videos/{made['id']}").content == clip
    assert sorted(f.suffix for f in config.outputs_dir.iterdir()) == [".json", ".mp4"] and made["file"].endswith(".mp4") and "wave" in made["file"]
    # Once more: what is there is used again.
    assert len(client.run(url)["videos"]) == 2
    assert len(gateway.did("controlnet")) == 3 and len(gateway.did("controlnet/detect")) == 4 and len(gateway.did("sequence")) == 2
    client.delete(f"{url}/videos/{made['id']}")
    assert len(client.get(url).json()["videos"]) == 1 and len(list(config.outputs_dir.iterdir())) == 2


def test_a_loop_ends_where_it_starts(client, gateway, clip):
    url = client.ready(clip, 3, loop=True, timing="even")
    assert client.run(url)["run"]["error"] is None
    [video] = gateway.did("sequence")
    assert len(video["images"]) == 4 and video["images"][0] == video["images"][3] and json.loads(video["segment_seconds"][0]) == [1.2] * 3
    assert not gateway.did("postprocess")
    client.patch(url, json={"settings": {"loop": False}})
    client.post(f"{url}/frames", json={"count": 10})
    client.patch(url, json={"settings": {"loop": True}})
    assert "9 key frames" in client.run(url)["run"]["error"]


def test_only_what_changed_is_made_again(client, gateway, clip):
    url = client.ready(clip, 3)
    done = client.run(url, "pictures")
    assert not done["videos"] and [f["picture"]["stale"] for f in done["frames"]] == [False] * 3
    change = lambda **s: [f["picture"]["stale"] for f in client.patch(url, json={"settings": s}).json()["frames"]]
    assert change(prompt="Runs", speed=2, negative_prompt="blurry", interpolation="2x", hold=0.5) == [False] * 3  # not part of the pictures
    assert change(strength=0.4) == [True] * 3 and change(strength=0.8) == [False] * 3
    assert change(hands=False) == [True] * 3 and change(hands=True) == [False] * 3
    # Another skeleton for one of them
    frame = done["frames"][1]
    body = [list(p) for p in frame["pose"]["body"]]
    body[4] = [0.2, 0.3]
    got = client.put(f"{url}/frames/{frame['id']}/pose", json={"body": body, "left_hand": HAND}).json()
    assert got["frames"][1]["edited"] and got["frames"][1]["pose"]["body"] == body and [f["picture"]["stale"] for f in got["frames"]] == [False, True, False]
    client.run(url, "pictures")
    assert len(gateway.did("controlnet")) == 4 and json.loads(gateway.did("controlnet")[-1]["pose"][0])["people"][0]["body"] == body
    assert client.delete(f"{url}/frames/{frame['id']}/pose").json()["frames"][1]["pose"] == frame["pose"]
    # One of your own stays, whatever changes
    got = client.put(f"{url}/frames/{frame['id']}/picture", files={"image": ("x.png", png(color="lime"))}).json()
    assert got["frames"][1]["picture"]["own"] is True and change(strength=0.3) == [True, False, True]
    client.run(url, "pictures", again=True)
    assert len(gateway.did("controlnet")) == 6
    assert client.get(url).json()["frames"][1]["picture"]["own"] is True
    # ... until you want another
    got = client.post(f"{url}/frames/{frame['id']}/picture", json={"seed": 5, "wait": True}).json()
    assert got["frames"][1]["picture"] | {"version": 0} == {"version": 0, "own": False, "stale": False, "seed": 5} and len(gateway.did("controlnet")) == 7


def test_a_face_for_all_pictures(client, gateway, clip):
    url = client.ready(clip, 3, seed=7)
    client.run(url, "pictures")
    assert client.get(f"{url}/face").status_code == 404 and not gateway.did("face")
    gateway.calls.clear()
    got = client.put(f"{url}/face", files={"image": ("f.png", png((90, 90), "pink"))}).json()
    assert (got["face"]["width"], got["face"]["height"]) == (90, 90) and all(f["picture"]["stale"] for f in got["frames"])
    done = client.run(url)
    assert done["run"]["error"] is None
    face, pictures = client.get(f"{url}/face").content, gateway.did("controlnet")
    assert [p["references"][-1] == face for p in pictures] == [True] * 3 and "face is the one in <image3>" in pictures[1]["prompt"][0]
    again = gateway.did("face")
    assert len(again) == 3 and again[0]["face"] == [face] and again[0]["keep_hair"] == ["true"] and again[0]["seed"] == ["7"]
    # Only the head: the box is around the nose of the skeleton, and in the picture.
    [[left, top, right, bottom]], size = json.loads(again[0]["selection"][0])["boxes"], done["size"]
    nose = [done["frames"][0]["pose"]["body"][0][i] * size[k] for i, k in enumerate(("width", "height"))]
    assert 0 <= left < nose[0] < right <= size["width"] and 0 <= top < nose[1] < bottom < size["height"] / 2
    made = client.get(f"{url}/frames/{done['frames'][0]['id']}/picture").content
    assert Image.open(io.BytesIO(made)).getpixel((5, 5)) == (0, 128, 0)  # the one with the new face
    assert "face" not in gateway.did("sequence")[0]
    change = lambda **s: [f["picture"]["stale"] for f in client.patch(url, json={"settings": s}).json()["frames"]]
    assert change(face_video=True) == [False] * 3 and change(face_hair=True) == [True] * 3 and change(face_again=False) == [True] * 3
    client.run(url)
    assert len(gateway.did("face")) == 3 and gateway.did("sequence")[-1]["face"] == [face]
    assert all(f["picture"]["stale"] for f in client.delete(f"{url}/face").json()["frames"])


def test_what_is_missing(client, gateway, clip):
    url = f"/api/projects/{client.post('/api/projects', json={}).json()['id']}"
    start = lambda until="video": client.post(f"{url}/run", json={"until": until, "wait": True})
    assert start().status_code == 409 and client.post(f"{url}/frames", json={"count": 3}).status_code == 409
    client.put(f"{url}/motion", files={"file": ("walk.mp4", clip)})
    client.post(f"{url}/frames", json={"times": [0]})
    assert "picture" in start().json()["detail"] and start("poses").status_code == 202
    client.put(f"{url}/avatar", files={"image": ("a.png", png())})
    assert "two key frames" in start().json()["detail"] and start("pictures").json()["frames"][0]["picture"]


def test_nobody_in_the_picture(client, gateway, clip):
    gateway.nobody = True
    url = client.ready(clip, 2)
    done = client.run(url)
    assert "Nobody was found in the key frame at 0.00 s" in done["run"]["error"] and done["frames"][0]["looked"] and done["frames"][0]["pose"] is None
    assert done["avatar"]["looked"] and done["avatar"]["pose"] is None and done["fitted"] is False
    # Draw them by hand
    for frame in done["frames"]:
        client.put(f"{url}/frames/{frame['id']}/pose", json={"body": STANDING})
    assert client.put(f"{url}/avatar/pose", json={"body": STANDING}).json()["avatar"]["edited"] is True
    assert client.put(f"{url}/avatar/pose", json={"body": STANDING[:5]}).status_code == 422
    assert client.run(url)["videos"]
    assert client.delete(f"{url}/avatar/pose").json()["avatar"]["pose"] is None


def test_errors_of_the_other_services(client, gateway, clip):
    url = client.ready(clip, 2)
    gateway.fail["sequence"] = "Out of memory"
    done = client.run(url)
    assert done["run"]["error"] == "Framepack: Out of memory" and done["run"]["state"] == "idle" and all(f["picture"] for f in done["frames"])
    gateway.down.add("framepack")
    assert "framepack is not running" in client.run(url)["run"]["error"]
    gateway.down.clear()
    gateway.fail.clear()
    assert client.run(url)["run"]["error"] is None and len(gateway.did("controlnet")) == 2


def test_stop(client, gateway, clip):
    gateway.hold.add("controlnet")
    url, other = client.ready(clip, 2), client.ready(clip, 2)
    client.post(f"{url}/run", json={})
    now = client.until(url, lambda p: p["run"]["stage"] == "pictures" and p["run"]["preview"])["run"]
    assert (now["state"], now["stage"], now["done"], now["count"], now["progress"]) == ("running", "pictures", 0, 2, {"step": 3, "total": 8})
    assert now["preview"].startswith("/api/qwen-image/jobs/") and now["frame"]
    client.post(f"{other}/run", json={})
    assert client.get(other).json()["run"]["state"] == "waiting"
    assert client.post(f"{url}/run", json={}).status_code == 409 and client.post(f"{url}/frames", json={"count": 3}).status_code == 409
    stopped = client.post(f"{url}/stop").json()["run"]
    assert stopped["state"] == "idle" and stopped["error"] is None and gateway.cancelled == ["controlnet"]
    client.until(other, lambda p: p["run"]["stage"] == "pictures" and p["run"]["preview"])  # its turn now
    assert client.delete(other).status_code == 204 and gateway.cancelled == ["controlnet"] * 2


def test_a_job_that_is_just_being_sent_is_stopped_too(client, gateway, clip):
    url = client.ready(clip, 2)
    gateway.slow = 0.3
    client.post(f"{url}/run", json={"until": "poses"})
    client.until(url, lambda p: gateway.calls)
    client.post(f"{url}/stop")
    assert gateway.cancelled == ["controlnet/detect"]


def test_projects_survive_a_restart(client, gateway, clip, config):
    url = client.ready(clip, 2)
    client.run(url)
    before = client.get(url).json()
    (config.data_dir / "broken").mkdir()
    (config.data_dir / "broken" / "project.json").write_text("{")
    with Client(create_app(config, gateway)) as again:
        assert again.get(url).json() == before and len(again.get("/api/projects").json()) == 1


def test_the_other_services_know_what_they_are_sent(client, gateway, clip):
    """Every field, with a value it can have, according to the API descriptions of Qwen Image and Framepack."""
    url = client.ready(clip, 3, picture_steps=8, picture_cfg=2, negative_prompt="blurry", picture_model="x", video_steps=20, interpolation="2x", seed=1, prompt="Runs")
    client.put(f"{url}/face", files={"image": ("f.png", png())})
    client.patch(url, json={"settings": {"face_video": True}})
    assert client.run(url)["run"]["error"] is None
    docs = {s: json.loads((Path(__file__).parents[2] / s / "openapi.json").read_text("utf-8")) for s in ("qwen-image", "framepack-studio")}
    assert {k for k, _ in gateway.calls} == {"controlnet/detect", "controlnet", "face", "sequence", "postprocess"}
    for kind, fields in gateway.calls:
        doc = docs["qwen-image" if kind.startswith("controlnet") or kind == "face" else "framepack-studio"]
        path = f"/api/{kind}" if f"/api/{kind}" in doc["paths"] else f"/{kind}"  # Framepack's description leaves /api out
        [content] = doc["paths"][path]["post"]["requestBody"]["content"].values()
        schema = content["schema"]
        schema = doc["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]] if "$ref" in schema else schema
        assert set(schema.get("required", [])) <= fields.keys() <= schema["properties"].keys(), (kind, fields.keys() - schema["properties"].keys())
        for name, values in fields.items():
            rules = schema["properties"][name]
            for rule in [r for r in rules.get("anyOf", [rules]) if r.get("type") in ("integer", "number")]:
                number = (int if rule["type"] == "integer" else float)(values[0])
                assert rule.get("minimum", number) <= number <= rule.get("maximum", number), (kind, name, number)
