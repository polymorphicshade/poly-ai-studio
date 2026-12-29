import io
import json

import numpy as np
import pytest
from conftest import film, png, wav
from PIL import Image

from edit_studio import media
from edit_studio.engine import fitted, frame_count
from edit_studio.ffmpeg import about, probe


def put(client, project, **timeline):
    r = client.put(f"/api/projects/{project}/timeline", json=timeline)
    assert r.status_code == 200, r.text
    return r.json()


def finished(client, config, project, **how):
    """The finished video, and what is known about it."""
    job = client.post(f"/api/projects/{project}/export", json={"wait": True, **how}).json()
    assert job["status"] == "done", job
    export = client.get(f"/api/projects/{project}").json()["exports"][0]
    assert export["id"] == job["result"] and job["videos"][0]["url"] == f"/api/edit/projects/{project}/exports/{export['id']}"
    return config.outputs_dir / export["file"], export


def colour(file, at, spot=(0.5, 0.5)):
    picture = media.frames(file, at, 30, 1, (64, 36), "bt709")[0]
    return tuple(int(v) for v in picture[int(spot[1] * 35), int(spot[0] * 63)])


def loudness(file, start, seconds=0.2):
    import subprocess

    from edit_studio.ffmpeg import ffmpeg

    raw = subprocess.run([ffmpeg(), "-v", "error", "-ss", str(start), "-t", str(seconds), "-i", str(file), "-f", "f32le", "-ac", "1", "-"], capture_output=True).stdout
    return float(np.sqrt(np.mean(np.frombuffer(raw, "<f4") ** 2)))


def test_projects(client, config, project):
    assert client.get("/api/projects").json()[0]["name"] == "Holiday"
    assert client.patch(f"/api/projects/{project}", json={"name": "Snow"}).json()["name"] == "Snow"
    assert json.loads((config.data_dir / project / "project.json").read_text())["name"] == "Snow"
    assert client.delete(f"/api/projects/{project}").status_code == 204
    assert client.get(f"/api/projects/{project}").status_code == 404 and not (config.data_dir / project).exists()


def test_projects_survive_a_restart(client, config, project, add, tmp_path):
    from edit_studio.store import Store

    clip = add(film(tmp_path))
    put(client, project, clips=[{"id": "a", "media": clip["id"], "end": 1}])
    again = Store(config.data_dir, config.outputs_dir)
    assert again.get(project)["timeline"]["clips"][0]["media"] == clip["id"] and again.file(again.get(project), clip).is_file()


def test_media(client, project, add, tmp_path):
    clip, picture, sound = add(film(tmp_path, 2)), add(png(), "a.png"), add(wav(), "a.wav")
    assert (clip["kind"], clip["width"], clip["fps"], clip["audio"], clip["pictures"]) == ("video", 320, 30, True, 2) and abs(clip["duration"] - 2) < 0.1
    assert (picture["kind"], picture["width"], sound["kind"], sound["duration"]) == ("image", 320, "audio", 2)
    url = f"/api/projects/{project}/media"
    for item, kind in ((clip, "video/mp4"), (picture, "image/png"), (sound, "audio/mp4")):
        assert client.get(f"{url}/{item['id']}").headers["content-type"] == kind
        assert Image.open(io.BytesIO(client.get(f"{url}/{item['id']}/look").content)).width > 10
    assert client.get(f"{url}/{clip['id']}", headers={"Range": "bytes=0-9"}).status_code == 206  # to jump around in it
    put(client, project, clips=[{"id": "a", "media": clip["id"], "end": 1}])
    assert client.delete(f"{url}/{clip['id']}").status_code == 409
    assert [m["id"] for m in client.delete(f"{url}/{sound['id']}").json()["media"]] == [clip["id"], picture["id"]]


def test_what_is_no_file_for_it(client, project):
    r = client.post(f"/api/projects/{project}/media", files={"file": ("notes.txt", b"hello")})
    assert r.status_code == 400 and "no video" in r.json()["detail"]


def test_the_timeline_only_takes_files_of_the_project(client, project, add):
    sound = add(wav(), "a.wav")
    assert client.put(f"/api/projects/{project}/timeline", json={"clips": [{"id": "a", "media": "gone", "end": 1}]}).status_code == 404
    assert client.put(f"/api/projects/{project}/timeline", json={"clips": [{"id": "a", "media": sound["id"], "end": 1}]}).status_code == 404


def test_a_finished_video(client, config, project, add, tmp_path):
    blue, red = add(film(tmp_path, 3)), add(film(tmp_path, 3, "180x320", 25, "red", sound=False))
    picture = add(png(colour="lime"), "a.png")
    put(client, project, clips=[
        {"id": "a", "media": blue["id"], "start": 1, "end": 3},
        {"id": "b", "media": red["id"], "end": 2, "speed": 2},
        {"id": "c", "media": picture["id"], "end": 2, "transition": "fade", "seconds": 1},
    ])
    file, export = finished(client, config, project)
    info = probe(file)
    assert (info["width"], info["height"], info["fps"], info["matrix"], info["audio"]) == (320, 180, 30, "bt709", True)
    assert abs(info["duration"] - 4.5) < 0.05 and abs(export["seconds"] - 4.5) < 0.01  # the fade takes half of the short clip
    r, g, b = colour(file, 0.5)
    assert b > 200 and r < 40
    assert colour(file, 2.2)[0] > 200 and max(colour(file, 2.2, (0.05, 0.5))) < 30  # an upright video has black bars
    assert colour(file, 4)[1] > 200 and colour(file, 4)[0] < 40
    assert loudness(file, 1) > 0.05 > 0.001 > loudness(file, 2.3)  # the second one has no sound


def test_titles_music_and_the_ending(client, config, project, add, tmp_path):
    clip, music = add(film(tmp_path, 4, sound=False)), add(wav(10), "a.wav")
    put(client, project, clips=[{"id": "a", "media": clip["id"], "end": 4, "transition": "black", "seconds": 1}], ending=1,
        titles=[{"id": "t", "text": "MMMMMMMM", "at": 1.5, "seconds": 1, "position": "middle", "size": 30, "style": "plain"}],
        sounds=[{"id": "s", "media": music["id"], "at": 2, "end": 10}])
    file, _ = finished(client, config, project, height=480, quality="small")
    assert probe(file)["height"] == 480 and abs(probe(file)["duration"] - 4) < 0.05
    assert max(colour(file, 0)) < 40 and max(colour(file, 3.95)) < 60  # it comes out of black, and goes back into it
    whole = media.frames(file, 2, 30, 1, (320, 180), "bt709")[0]
    assert (whole.min(-1) > 200).mean() > 0.03 and (media.frames(file, 1.2, 30, 1, (320, 180), "bt709")[0].min(-1) > 200).sum() == 0
    assert loudness(file, 1) < 0.001 < 0.05 < loudness(file, 2.5) and loudness(file, 3.9, 0.1) < loudness(file, 2.5) / 2


def test_many_pieces_stay_together(client, config, project, add, tmp_path):
    clip = add(film(tmp_path, 3, rate="30000/1001"))
    put(client, project, clips=[{"id": f"c{i}", "media": clip["id"], "start": i / 10, "end": i / 10 + 0.37} for i in range(12)])
    file, _ = finished(client, config, project)
    assert abs(probe(file)["duration"] - 12 * 11 * 1001 / 30000) < 0.05 and "29.97 fps" in about(file)


def test_no_clips_no_video(client, project):
    assert client.post(f"/api/projects/{project}/export", json={}).status_code == 409


def test_a_change(client, project, add, engine, tmp_path):
    clip = add(film(tmp_path, 3))
    picture = add(png(), "coat.png")
    job = client.post(f"/api/projects/{project}/changes", json={"media": clip["id"], "start": 1, "seconds": 1.3, "prompt": "Make it snow", "references": [picture["id"]], "seed": 7, "wait": True}).json()
    assert job["status"] == "done" and job["progress"] == {"step": 4, "total": 4}
    made = client.get(f"/api/projects/{project}").json()["media"][-1]
    assert made["id"] == job["result"] and made["change"]["source"] == clip["id"] and (made["change"]["start"], made["change"]["seconds"], made["change"]["seed"]) == (1, 1.3, 7)
    assert made["fps"] == 16 and made["audio"] and abs(made["duration"] - 1.3) < 0.1 and "Make it snow" in made["name"]
    work = engine.asked[0]
    assert work.quality.name == "fast" and len(work.pictures) == 1 and work.start == 1
    # What was changed can be changed again.
    again = client.post(f"/api/projects/{project}/changes", json={"media": made["id"], "seconds": 1, "prompt": "Now at night", "trial": True, "wait": True}).json()
    assert again["status"] == "done"


@pytest.mark.parametrize("how, status", [
    ({"seconds": 5.9}, 422), ({"seconds": 5.06}, 202), ({"seconds": 4, "fps": 24}, 422), ({"seconds": 1, "start": 9}, 422), ({"seconds": 1, "prompt": ""}, 422),
    ({"seconds": 1, "references": ["gone"]}, 404), ({"seconds": 1, "media": "gone"}, 404), ({"seconds": 1, "quality": "best", "steps": 2}, 202),
])
def test_what_can_be_changed(client, project, add, tmp_path, how, status):
    clip = add(film(tmp_path, 7, sound=False))
    assert client.post(f"/api/projects/{project}/changes", json={"media": clip["id"], "prompt": "x"} | how).status_code == status


def test_cancelling_and_unloading(client, project, add, engine, tmp_path):
    engine.delay = 0.2
    clip = add(film(tmp_path, 1))
    ask = {"media": clip["id"], "seconds": 1, "prompt": "x", "quality": "best"}
    first, second = (client.post(f"/api/projects/{project}/changes", json=ask).json()["id"] for _ in range(2))
    assert client.post("/api/unload").status_code == 409
    assert client.delete(f"/api/jobs/{second}").json()["status"] == "cancelled"
    client.delete(f"/api/jobs/{first}")
    assert client.get(f"/api/jobs/{first}?wait=true").json()["status"] == "cancelled"
    assert client.post("/api/unload?wait=true").json()["unloaded"] == ["Mock"] and client.get("/api/health").json()["loaded"] == []
    assert len(client.get(f"/api/projects/{project}").json()["media"]) == 1
    client.delete(f"/api/jobs/{first}")
    assert client.get(f"/api/jobs/{first}").status_code == 404


def test_better_words(client, project, add, gateway, tmp_path):
    clip, picture = add(film(tmp_path, 2)), add(png(), "a.png")
    ask = {"media": clip["id"], "seconds": 2, "prompt": "snow", "references": [picture["id"]]}
    assert client.post(f"/api/projects/{project}/improve", json=ask).json() == {"prompt": "Make it snow. The street stays as it is."}
    content = gateway.asked[0]["messages"][1]["content"]
    assert [c["type"] for c in content] == ["image_url"] * 4 + ["text"] and "snow" in content[-1]["text"]
    gateway.online = False
    r = client.post(f"/api/projects/{project}/improve", json=ask)
    assert r.status_code == 502 and "not running" in r.json()["detail"]
    assert client.get("/api/options").json()["qwen_chat"] is False


def test_a_title_as_a_picture(client):
    r = client.get("/api/title", params={"text": "Hello", "width": 320, "height": 180})
    assert r.headers["content-type"] == "image/png" and Image.open(io.BytesIO(r.content)).size == (320, 180)
    assert client.get("/api/title", params={"text": "Hello", "colour": "red"}).status_code == 422


def test_the_sizes_for_the_model():
    assert fitted(1920, 1080, 848, 640) == (848, 480) and fitted(1080, 1920, 640, 640) == (368, 640)
    assert fitted(320, 180, 848, 640) == (640, 368)  # too small, it makes patches
    assert [frame_count(s, 16) for s in (0.1, 1, 2, 5, 9)] == [5, 17, 33, 81, 81]
