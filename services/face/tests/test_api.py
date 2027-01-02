import io
import json
import subprocess
from pathlib import Path

import pytest
from conftest import FACES, Client, make, png
from PIL import Image

from face_studio import video
from face_studio.app import create_app


def test_projects(client):
    new = client.post("/api/projects", json={}).json()
    assert new["name"] == "New video" and new["settings"]["area"] == "face" and new["run"]["state"] == "idle" and new["results"] == []
    url = f"/api/projects/{new['id']}"
    got = client.patch(url, json={"name": " Me ", "settings": {"share": 0.5, "loras": {"me": 0.8}}}).json()
    assert got["name"] == "Me" and got["settings"]["share"] == 0.5 and got["settings"]["fast"] is True
    for bad in ({"share": 9}, {"colour_": 1}, {"area": "x"}, {"loras": {"me": 5}}):
        assert client.patch(url, json={"settings": bad}).status_code == 422, bad
    assert client.get(url).json()["settings"] == got["settings"]
    [row] = client.get("/api/projects").json()
    assert row["name"] == "Me" and row["video"] is None and row["state"] == "idle"
    assert client.delete(url).status_code == 204 and client.get("/api/projects").json() == [] and client.get(url).status_code == 404


def test_everything_answers_404_for_something_unknown(client):
    url = client.new()
    for path in ("/api/projects/x", f"{url}/video", f"{url}/video?version=x", f"{url}/people", f"{url}/faces/x", f"{url}/check", f"{url}/results/x"):
        assert client.get(path).status_code == 404, path
    assert client.post("/api/projects/x/run", json={}).status_code == 404 and client.patch(url, json={"face": "x"}).status_code == 404
    assert client.post(f"{url}/faces/from-video", json={}).status_code == 404 and client.put(f"{url}/person", json={"x": 0, "y": 0}).status_code == 404


def test_service(client, gateway):
    assert client.get("/api/health").json()["loaded"] == [] and client.post("/api/unload").json() == {"unloaded": [], "vram": None}
    gateway.down.add("qwen-image")
    assert client.get("/api/needs").json() == {"wan": True, "qwen-image": False}


def test_the_video_stays_as_it_is(client, clip, tmp_path):
    url = client.new()
    put = lambda data, name="a.mp4": client.put(f"{url}/video", files={"file": (name, data)})
    got = put(clip).json()["video"]
    assert (got["width"], got["height"], got["fps"], got["duration"], got["audio"], got["name"]) == (320, 180, 25, pytest.approx(2, abs=0.05), True, "a.mp4")
    assert client.get(f"{url}/video", headers={"Range": "bytes=0-9"}).status_code == 206  # to jump around in it
    # What browsers don't play is made anew.
    assert not video._plays(Path(_write(tmp_path / "b.mkv", other := make(tmp_path / "a.mkv", "-c:v", "mpeg4", "-c:a", "libmp3lame"))))
    assert put(other, "b.mkv").json()["video"]["audio"] is True
    assert video._plays(Path(_write(tmp_path / "c.mp4", client.get(f"{url}/video").content)))
    before = client.get(url).json()["video"]
    assert put(b"not a video").status_code == 400 and client.get(url).json()["video"] == before


def _write(file, data):
    file.write_bytes(data)
    return file


def test_a_turned_video_is_made_upright(client, clip, tmp_path):
    file, turned = tmp_path / "a.mp4", tmp_path / "turned.mp4"
    file.write_bytes(clip)
    # The first is for new versions of FFmpeg, the second for old ones.
    for before, after in ((["-display_rotation", "90"], []), ([], ["-metadata:s:v:0", "rotate=90"])):
        if not subprocess.run([video.ffmpeg(), "-v", "error", "-y", *before, "-i", str(file), "-c", "copy", *after, str(turned)], capture_output=True).returncode:
            break
    url = client.new()
    got = client.put(f"{url}/video", files={"file": ("a.mp4", turned.read_bytes())}).json()["video"]
    assert (got["width"], got["height"]) == (180, 320)


def test_faces(client, gateway, clip):
    url = client.ready(clip)
    assert client.post(f"{url}/faces", files={"image": ("a.png", b"no")}).status_code == 400
    got = client.post(f"{url}/faces", files={"image": ("b.png", png((50, 80), (0, 0, 0, 0), "RGBA"))}).json()
    first, second = got["faces"]
    assert got["face"] == second["id"] and (second["width"], second["height"], second["origin"], second["name"]) == (50, 80, "upload", "b.png")
    assert Image.open(io.BytesIO(client.get(f"{url}/faces/{second['id']}").content)).getpixel((5, 5)) == (217, 217, 217)
    assert client.patch(url, json={"face": first["id"]}).json()["face"] == first["id"]
    # Changed with words, and made from nothing
    got = client.do(url, "faces/make", prompt="With a beard.", face=first["id"], seed=4)
    assert got["run"]["error"] is None and got["faces"][2] | {"id": 0, "created": 0} == {"id": 0, "created": 0, "width": 64, "height": 64, "origin": "made", "prompt": "With a beard.", "seed": 4}
    assert got["face"] == got["faces"][2]["id"]
    [edit] = gateway.did("edit")
    assert edit["prompt"][0].startswith("With a beard. It stays the same person") and edit["image"][0] == client.get(f"{url}/faces/{first['id']}").content and edit["seed"] == ["4"]
    client.do(url, "faces/make", prompt="An old sailor")
    [made] = gateway.did("generate")
    assert "An old sailor. A portrait" in made["prompt"][0] and "image" not in made and made["width"] == ["1024"]
    assert client.post(f"{url}/faces/make", json={"prompt": ""}).status_code == 422 and client.post(f"{url}/faces/make", json={"prompt": "x", "face": "x"}).status_code == 404
    # Without the one that is used, the last one is
    now = client.get(url).json()
    assert client.delete(f"{url}/faces/{now['face']}").json()["face"] == now["faces"][2]["id"] and len(client.get(url).json()["faces"]) == 3


def extract(client, url, files=None, **data):
    r = client.post(f"{url}/faces/extract", data={"wait": "true", **data}, files=files)
    assert r.status_code == 202, r.text
    return r.json()


def test_extracting_from_a_picture(client, gateway, config):
    url = client.new()
    got = extract(client, url, {"image": ("party.png", png((1000, 500)))})
    assert got["run"]["error"] is None and [f["origin"] for f in got["faces"]] == ["extracted"] * 2 and got["faces"][0]["name"] == "party.png" and "cutout" not in got["faces"][0]
    assert got["face"] == got["faces"][0]["id"]  # nobody knows which one is meant
    # 200 x 200 pixels, and a quarter of that around it. The first one is at the top: 50 pixels are all there are above it
    assert [(f["width"], f["height"]) for f in got["faces"]] == [(300, 300)] * 2
    assert sorted(f.name for f in config.outputs_dir.iterdir()) == sorted(f["file"] for f in got["faces"]) and not gateway.did("segment")
    face = f"{url}/faces/{got['faces'][1]['id']}"
    assert client.get(f"{face}?cutout=true").status_code == 404 and "attachment" in client.get(f"{face}?download=true").headers["content-disposition"]
    client.delete(face)
    assert len(list(config.outputs_dir.iterdir())) == 2  # they stay


def test_extracting_without_the_background(client, gateway, config, clip):
    url = client.ready(clip)
    gateway.faces = FACES[:1]
    got = extract(client, url, at="1", cutout="true")
    face = got["faces"][-1]
    assert got["face"] == face["id"] and face["cutout"] and face["at"] == 1
    whole, cut = (Image.open(io.BytesIO(client.get(f"{url}/faces/{face['id']}{q}").content)) for q in ("", "?cutout=true"))
    assert whole.mode == "RGB" and cut.mode == "RGBA" and whole.size == cut.size
    assert cut.getpixel((3, 20))[3] == 255 and cut.getpixel((cut.width - 3, 20))[3] == 0
    [file] = config.outputs_dir.iterdir()
    assert Image.open(file).mode == "RGBA"
    [asked] = gateway.did("segment")
    left, top, right, bottom = json.loads(asked["box"][0])
    assert 0 <= left < right <= whole.width and 0 <= top < bottom <= whole.height and asked["output"] == ["mask"]
    # One that is there already
    again = extract(client, url, face=got["faces"][0]["id"], cutout="true")
    assert again["faces"][-1]["name"] == "me.png" and again["faces"][-1]["cutout"]


def test_extracting_what_is_not_there(client, gateway):
    url = client.new()
    for wrong in ({}, {"at": "1", "face": "x"}):
        assert client.post(f"{url}/faces/extract", data=wrong).status_code == 422
    assert client.post(f"{url}/faces/extract", data={"at": "1"}).status_code == 409 and client.post(f"{url}/faces/extract", data={"face": "x"}).status_code == 404
    gateway.faces = []
    got = extract(client, url, {"image": ("a.png", png())})
    assert "No face was found" in got["run"]["error"] and got["faces"] == []
    gateway.faces = FACES
    gateway.down.add("qwen-image")
    got = extract(client, url, {"image": ("a.png", png())}, cutout="true")
    assert "not running" in got["run"]["error"] and got["faces"] == []


def test_whose_face(client, gateway, clip):
    url = client.ready(clip)
    got = client.do(url, "people", at=99)
    assert got["people"]["faces"] == FACES and got["people"]["at"] == pytest.approx(1.96, abs=0.03)
    assert Image.open(io.BytesIO(client.get(f"{url}/people").content)).size == (320, 180)
    client.put(f"{url}/person", json={"x": FACES[1]["x"], "y": FACES[1]["y"], "at": 1.5})
    client.do(url)
    sent = gateway.did("face")[-1]
    assert (sent["person_x"], sent["person_y"], sent["person_at"]) == (["0.7"], ["0.4"], ["1.5"])
    client.delete(f"{url}/person")
    client.do(url)
    assert "person_x" not in gateway.did("face")[-1] and gateway.did("face")[-1]["person"] == ["largest"]
    # Their own face, from that moment
    got = client.post(f"{url}/faces/from-video", json={"index": 1}).json()
    face = got["faces"][-1]
    assert face["origin"] == "video" and face["at"] == got["people"]["at"] and got["face"] == face["id"]
    assert 90 < face["width"] < 110 and 90 < face["height"] <= 110  # 40 % of the height, and a bit around it
    assert client.post(f"{url}/faces/from-video", json={"index": 2}).status_code == 404
    # Another video has other people.
    client.put(f"{url}/person", json={"x": 0.5, "y": 0.5})
    got = client.put(f"{url}/video", files={"file": ("b.mp4", clip)}).json()
    assert got["people"] is None and got["spot"] is None and len(got["faces"]) == 2


def test_the_check(client, gateway, clip):
    url = client.ready(clip, start=0.5, margin=0.2)
    got = client.do(url, "check")
    assert got["check"] | {"version": 0} == {"version": 0, "frames": 50, "seen": 40, "pixels": 210, "stale": False}
    [sent] = gateway.did("face/check")
    assert sent["start"] == ["0.5"] and float(sent["seconds"][0]) == pytest.approx(1.5, abs=0.05) and sent["face_margin"] == ["0.2"] and "face" not in sent
    assert client.get(f"{url}/check").content == clip
    stale = lambda **s: client.patch(url, json={"settings": s}).json()["check"]["stale"]
    assert not stale(prompt="x", steps=9) and stale(area="head") and not stale(area="face")
    assert client.put(f"{url}/person", json={"x": 0.5, "y": 0.5}).json()["check"]["stale"]


def test_a_new_face_in_a_video(client, gateway, clip, config):
    url = client.ready(clip, prompt="A man with glasses", negative_prompt="blurry", seed=7, model="q8_0", loras={"me": 0.5})
    done = client.do(url)
    assert done["run"]["error"] is None
    [sent] = gateway.did("face")
    face = client.get(f"{url}/faces/{done['face']}").content
    assert sent["face"] == [face] and sent["video"] == [client.get(f"{url}/video").content]
    assert sent["seed"] == ["7"] and sent["variant"] == ["q8_0"] and sent["prompt"] == ["A man with glasses"] and json.loads(sent["loras"][0]) == {"me": 0.5}
    assert (sent["keep"], sent["keep_rest"], sent["face_area"], sent["relight"]) == (["false"], ["true"], ["face"], ["true"])
    assert not {"negative_prompt", "steps", "start", "seconds", "end"} & sent.keys()
    [made] = done["results"]
    assert (made["kind"], made["seed"], made["seen"], made["found"], made["start"], made["face"]) == ("whole", 7, 40, True, 0, done["face"])
    r = client.get(f"{url}/results/{made['id']}?download=true")
    assert r.content == clip and "street" in r.headers["content-disposition"]
    assert sorted(f.suffix for f in config.outputs_dir.iterdir()) == [".json", ".mp4"]
    assert json.loads(next(config.outputs_dir.glob("*.json")).read_text())["settings"]["prompt"] == "A man with glasses"
    assert not list(config.data_dir.glob("new-*"))
    # Another one, with a negative prompt and for a part of the video
    client.patch(url, json={"settings": {"guidance": 3, "start": 1, "end": 1.5, "seed": None}})
    client.do(url)
    sent = gateway.did("face")[-1]
    assert (sent["negative_prompt"], sent["start"], sent["seconds"], sent["keep_rest"]) == (["blurry"], ["1.0"], ["0.5"], ["true"])
    assert client.delete(f"{url}/results/{made['id']}").json()["results"][0]["id"] != made["id"] and len(list(config.outputs_dir.iterdir())) == 2


def test_a_try(client, gateway, clip, config):
    gateway.found = False
    url = client.ready(clip)
    done = client.do(url, "try", at=1.8, seconds=1)
    [sent] = gateway.did("face")
    # Moved back, so that it is as long as was asked for
    assert float(sent["start"][0]) == pytest.approx(1, abs=0.05) and sent["seconds"] == ["1.0"] and sent["keep_rest"] == ["false"]
    [made] = done["results"]
    assert made["kind"] == "try" and made["start"] == float(sent["start"][0]) and made["found"] is False
    assert client.get(f"{url}/results/{made['id']}").content == clip and not list(config.outputs_dir.iterdir())
    assert client.post(f"{url}/results/{made['id']}/use").status_code == 400
    client.patch(url, json={"settings": {"start": 0.5, "end": 1}})
    client.do(url, "try", seconds=3)
    assert (gateway.did("face")[-1]["start"], gateway.did("face")[-1]["seconds"]) == (["0.5"], ["0.5"])
    assert client.delete(f"{url}/results/{made['id']}").status_code == 200


def test_one_person_after_the_other(client, clip, config):
    url = client.ready(clip)
    done = client.do(url)
    [made] = done["results"]
    got = client.post(f"{url}/results/{made['id']}/use").json()
    assert got["video"]["version"] != done["video"]["version"] and got["video"]["name"] == made["file"] and len(got["results"]) == 1
    # The first one stays as long as there is something to compare it with.
    assert made["source"] == done["video"]["version"] and client.get(f"{url}/video?version={made['source']}").status_code == 200
    client.delete(f"{url}/results/{made['id']}")
    assert client.get(f"{url}/video?version={made['source']}").status_code == 404 and len(list(config.data_dir.glob("*/videos/*"))) == 1


def test_what_is_missing(client, clip):
    url = client.new()
    start = lambda what="run", **body: client.post(f"{url}/{what}", json=body)
    for what in ("run", "try", "check", "people"):
        assert start(what).status_code == 409 and "video" in start(what).json()["detail"]
    client.put(f"{url}/video", files={"file": ("a.mp4", clip)})
    assert "face" in start().json()["detail"] and start("check", wait=True).status_code == 202
    client.post(f"{url}/faces", files={"image": ("me.png", png())})
    client.patch(url, json={"settings": {"start": 5}})
    assert start().status_code == 409 and "2.0" in start().json()["detail"]


def test_errors_of_the_other_services(client, gateway, clip):
    url = client.ready(clip)
    gateway.fail["face"] = "No face was found in the video"
    done = client.do(url)
    assert done["run"]["error"] == "Wan: No face was found in the video" and done["run"]["state"] == "idle" and not done["results"]
    gateway.down.add("wan")
    assert "wan is not running" in client.do(url)["run"]["error"]
    gateway.down.clear()
    gateway.fail.clear()
    assert client.do(url)["run"]["error"] is None


def test_stop(client, gateway, clip):
    gateway.hold.add("face")
    url, other = client.ready(clip), client.ready(clip)
    client.post(f"{url}/run", json={})
    now = client.until(url, lambda p: p["run"]["preview"])["run"]
    assert (now["state"], now["stage"], now["message"], now["progress"]) == ("running", "whole", "Making the face", {"step": 3, "total": 8})
    client.post(f"{other}/try", json={})
    assert client.get(other).json()["run"]["state"] == "waiting"
    assert client.post(f"{url}/run", json={}).status_code == 409 and client.put(f"{url}/video", files={"file": ("a.mp4", clip)}).status_code == 409
    assert client.delete(f"{url}/faces/{client.get(url).json()['face']}").status_code == 409
    stopped = client.post(f"{url}/stop").json()["run"]
    assert stopped["state"] == "idle" and stopped["error"] is None and gateway.cancelled == ["face"]
    client.until(other, lambda p: p["run"]["preview"])  # its turn now
    assert client.delete(other).status_code == 204 and gateway.cancelled == ["face"] * 2


def test_a_job_that_is_just_being_sent_is_stopped_too(client, gateway, clip):
    url = client.ready(clip)
    gateway.slow = 0.3
    client.post(f"{url}/people", json={})
    client.until(url, lambda p: gateway.calls)
    client.post(f"{url}/stop")
    assert gateway.cancelled == ["face/find"]


def test_projects_survive_a_restart(client, gateway, clip, config):
    url = client.ready(clip)
    client.do(url, "people")
    client.do(url)
    before = client.get(url).json()
    (config.data_dir / "broken").mkdir()
    (config.data_dir / "broken" / "project.json").write_text("{")
    (config.data_dir / "new-x").mkdir()
    with Client(create_app(config, gateway)) as again:
        assert again.get(url).json() == before and len(again.get("/api/projects").json()) == 1
    assert not (config.data_dir / "new-x").exists()


def test_the_other_services_know_what_they_are_sent(client, gateway, clip):
    """Every field, with a value it can have, according to the API descriptions of Wan and Qwen Image."""
    url = client.ready(clip, steps=8, guidance=2, negative_prompt="blurry", model="x", loras={"me": 1}, seed=1, prompt="A man", end=1.5, context_frames=5, resolution="720p", area="head")
    client.put(f"{url}/person", json={"x": 0.5, "y": 0.5, "at": 1})
    face = client.get(url).json()["face"]
    for what, body in (("people", {}), ("check", {}), ("try", {}), ("run", {}), ("faces/make", {"prompt": "x"}), ("faces/make", {"prompt": "x", "face": face})):
        assert client.do(url, what, **body)["run"]["error"] is None
    docs = {s: json.loads((Path(__file__).parents[2] / s / "openapi.json").read_text("utf-8")) for s in ("qwen-image", "wan")}
    assert {(s, k) for s, k, _ in gateway.calls} == {("wan", "face/find"), ("wan", "face/check"), ("wan", "face"), ("qwen-image", "edit"), ("qwen-image", "generate")}
    for service, kind, fields in gateway.calls:
        doc = docs[service]
        [content] = doc["paths"][f"/api/{kind}"]["post"]["requestBody"]["content"].values()
        schema = content["schema"]
        schema = doc["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]] if "$ref" in schema else schema
        assert set(schema.get("required", [])) <= fields.keys() <= schema["properties"].keys(), (kind, fields.keys() - schema["properties"].keys())
        for name, values in fields.items():
            rules = schema["properties"][name]
            assert "enum" not in rules or values[0] in map(str, rules["enum"]), (kind, name, values)
            for rule in [r for r in rules.get("anyOf", [rules]) if r.get("type") in ("integer", "number")]:
                number = (int if rule["type"] == "integer" else float)(values[0])
                assert rules.get("minimum", number) <= number <= rules.get("maximum", number), (kind, name, number)


def test_the_limits_are_those_of_wan():
    """What this service lets through, Wan takes too."""
    from face_studio.models import Settings
    from face_studio.runs import NAMES

    doc = json.loads((Path(__file__).parents[2] / "wan" / "openapi.json").read_text("utf-8"))
    [content] = doc["paths"]["/api/face"]["post"]["requestBody"]["content"].values()
    wan = doc["components"]["schemas"][content["schema"]["$ref"].rsplit("/", 1)[1]]["properties"]
    for name, rules in Settings.model_json_schema()["properties"].items():
        theirs = wan.get(NAMES.get(name, name))
        if name in ("start", "end", "seed", "loras") or theirs is None:
            assert name in ("start", "end", "seed", "loras"), name
            continue
        for rule in [r for r in rules.get("anyOf", [rules]) if r["type"] != "null"]:
            assert rule.get("minimum", 0) >= theirs.get("minimum", 0) and rule.get("maximum", 0) <= theirs.get("maximum", 10**9), name
            assert set(rule.get("enum", [])) <= set(theirs.get("enum", rule.get("enum", []))), name
        assert "default" not in theirs or rules["default"] == theirs["default"], name
