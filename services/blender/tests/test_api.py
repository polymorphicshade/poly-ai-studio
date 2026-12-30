import asyncio
import json
import subprocess
import time

import httpx2 as httpx  # what the anthropic library uses
from conftest import picture

from blender_studio.config import Settings
from blender_studio.store import Store


def python(code, title="Do it"):
    return "run_python", {"title": title, "code": code}


def git(world, project, *command):
    return subprocess.run(["git", "-c", "safe.directory=*", *command], cwd=world.folder / project["id"], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def test_a_request_becomes_a_version(world):
    project = world.project()
    assert project["id"] == "my-castle" and project["versions"] == [] and project["run"]["state"] == "idle"
    started = world.ask(project, "Build a tower", ["I start with the tower.", python("add Tower", "Build the tower")], [("look", {"view": "camera"}), ("scene_info", {})], "There is a tower.")
    assert started["run"]["state"] in ("waiting", "running") and started["chat"][0]["text"] == "Build a tower"
    now = world.settled(project)
    user, answer = now["chat"]
    assert now["run"]["error"] is None and answer["text"] == "There is a tower." and answer["error"] is None and answer["tokens"] == {"input": 300, "output": 60}
    assert [s["kind"] for s in answer["steps"]] == ["say", "python", "look"] and answer["steps"][1]["code"] == "add Tower" and answer["steps"][1]["ok"]
    assert world.client.get(f"/api/projects/my-castle/images/{answer['steps'][2]['image']}").headers["content-type"] == "image/jpeg"

    [version] = now["versions"]
    assert version["title"] == "Build a tower" and version["text"] == "There is a tower." and version["id"] == answer["version"] and abs(version["time"] - time.time()) < 60
    url = f"/api/projects/my-castle/versions/{version['id']}"
    assert world.client.get(f"{url}/preview").content == picture() and "add Tower" in world.client.get(f"{url}/code").text
    assert git(world, project, "log", "--format=%an %s").splitlines() == ["AI Studio Build a tower", "AI Studio New project"]
    assert json.loads(git(world, project, "show", "HEAD:scene.json"))["objects"] == [{"name": "Tower"}]
    assert git(world, project, "status", "--porcelain") == "" and world.blender.open == 0

    # What the model was sent
    first, second, third = [r.body for r in world.model.requests]
    assert world.model.requests[0].path == "/v1/messages" and first["output_config"] == {"effort": "medium"} and first["stream"] and "cache_control" not in first
    assert [t["name"] for t in first["tools"]] == ["run_python", "scene_info", "look"] and "Blender 5.3" in first["system"] and "{look}" not in first["system"]
    assert [b["text"] for b in first["messages"][0]["content"]] == ["The scene is empty.", "<request>\nBuild a tower\n</request>"]
    assert third["messages"][:len(second["messages"])] == second["messages"] and second["messages"][:1] == first["messages"]  # only added to
    assert [b["type"] for b in second["messages"][1]["content"]] == ["thinking", "text", "tool_use"] and second["messages"][1]["content"][0]["signature"] == "sig"
    assert second["messages"][2]["content"] == [{"type": "tool_result", "tool_use_id": "toolu_1_2", "content": "New objects: Tower"}]
    look, info = third["messages"][-1]["content"]
    assert [b["type"] for b in look["content"]] == ["image", "text"] and "no light" in look["content"][1]["text"] and "Tower" in info["content"]


def test_the_next_request_knows_what_was_before(world):
    project = world.project()
    world.ask(project, "Build a tower", [python("add Tower")], "There is a tower.")
    world.settled(project)
    world.ask(project, "Like this", [python("add Wall")], "Done.", files=[("images", ("a.png", picture("blue"), "image/png"))])
    now = world.settled(project)
    assert [v["title"] for v in now["versions"]] == ["Like this", "Build a tower"] and len(now["chat"][2]["images"]) == 1
    content = world.model.requests[2].body["messages"][0]["content"]
    assert [b["type"] for b in content] == ["text", "text", "text", "image", "text", "image", "text"]
    assert "User: Build a tower\nYou: There is a tower." in content[0]["text"] and '"Tower"' in content[1]["text"]
    assert world.client.get("/api/projects/my-castle/versions/latest/files/blend").content == b'BLENDTower'.replace(b"Tower", b'["Tower", "Wall"]')


def test_questions_make_no_version(world):
    project = world.project()
    world.ask(project, "How many objects?", [python("print")], "None yet.")
    now = world.settled(project)
    assert now["versions"] == [] and now["chat"][1]["version"] is None and now["chat"][1]["text"] == "None yet."


def test_mistakes_are_told_to_the_model(world):
    project = world.project()
    world.ask(project, "x", [python("add A")], [python("fail"), python(""), ("look", {"view": "sideways"}), ("look", {"view": "top", "focus": ["B"]}), ("dance", {})],
              [python("crash")], [python("hang")], [python("add C")], "Done.")
    now = world.settled(project)
    assert now["run"]["error"] is None
    results = [r for m in world.model.requests[-1].body["messages"][3:] if m["role"] == "user" for r in m["content"]]
    assert [r.get("is_error", False) for r in results] == [True] * 7 + [False]
    said = [r["content"] for r in results]
    assert "NameError" in said[0] and "missing" in said[1] and "view has to be" in said[2] and "no object" in said[3] and "no tool" in said[4]
    assert "crashed" in said[5] and "longer than 2 seconds" in said[6]
    assert world.client.get("/api/projects/my-castle/versions/latest/files/blend").content == b'BLEND["A", "C"]'  # A was there after both


def test_stopping_keeps_what_there_is(world):
    async def slow():
        await asyncio.sleep(30)

    project = world.project()
    world.ask(project, "x", [python("add A")], slow)
    while len(world.model.requests) < 2:
        time.sleep(0.02)
    assert world.client.post("/api/projects/my-castle/run", data={"prompt": "y"}).status_code == 409
    assert world.client.post("/api/projects/my-castle/files", files={"file": ("a.glb", b"x")}).status_code == 409
    now = world.client.post("/api/projects/my-castle/stop").json()
    assert now["run"]["state"] == "idle" and now["run"]["error"] is None and now["chat"][1]["error"] == "Stopped" and now["chat"][1]["version"] == now["versions"][0]["id"]
    assert now["versions"][0]["title"] == "x" and world.client.get("/api/projects/my-castle/versions/latest/files/blend").content == b'BLEND["A"]'
    world.ask(project, "z", "Fine.")
    assert world.settled(project)["chat"][-1]["text"] == "Fine."


def test_stopping_in_the_middle_of_code(world):
    project = world.project()
    world.ask(project, "x", [python("add A")], [python("hang")])
    while not any(r.get("code") == "hang" for r in world.blender.asked):
        time.sleep(0.02)
    now = world.client.post("/api/projects/my-castle/stop").json()
    assert len(now["versions"]) == 1 and world.client.get("/api/projects/my-castle/versions/latest/preview").status_code == 200


def test_when_the_model_fails(world):
    project = world.project(steps=2)
    error = lambda status, text: httpx.Response(status, json={"type": "error", "error": {"type": "x", "message": text}})  # noqa: E731
    for answers, expected in (([error(401, "There is no key for Anthropic.")], "There is no key"), ([error(400, "prompt is too long: 9 tokens > 8 maximum")], "go on"),
                              ([error(400, "image input is not supported")], "turn that off"), ([("refusal", "No.")], "declined"), ([("max_tokens", [python("add X")])], "cut off"),
                              ([[python("print")], [python("print")]], "after 2 steps")):
        world.ask(project, "x", *answers)
        now = world.settled(project)
        assert expected in now["run"]["error"] and now["chat"][-1]["error"] == now["run"]["error"] and now["versions"] == [], expected
    assert not any(r.get("code") == "add X" for r in world.blender.asked)  # it was cut off


def test_other_providers(world):
    project = world.project(provider="anthropic", effort="high", sees=False)
    world.ask(project, "x", "Hi.")
    assert world.settled(project)["chat"][-1]["model"] == "Anthropic"
    request = world.model.requests[-1]
    assert request.path == "/providers/anthropic/v1/messages" and request.body["model"] == "claude-opus-5-6" and request.body["output_config"] == {"effort": "high"}
    assert request.body["fallbacks"] == "default" and "server-side-fallback" in request.headers["anthropic-beta"] and request.body["cache_control"] == {"type": "ephemeral"}
    assert [t["name"] for t in request.body["tools"]] == ["run_python", "scene_info"] and "can't see" in request.body["system"]
    assert not {"thinking", "temperature", "tool_choice"} & request.body.keys()

    url = "/api/projects/my-castle"
    assert world.client.patch(url, json={"settings": {"provider": "openrouter"}}).status_code == 422
    assert world.client.patch(url, json={"settings": {"colour": 1}}).status_code == 422
    changed = world.client.patch(url, json={"name": "Fort", "settings": {"provider": "openrouter", "model": "a/b"}}).json()
    assert changed["name"] == "Fort" and changed["settings"]["effort"] == "high" and changed["id"] == "my-castle"
    world.ask(project, "x", "Hi.")
    world.settled(project)
    request = world.model.requests[-1]
    assert request.path == "/providers/openrouter/v1/messages" and request.body["model"] == "a/b" and not {"output_config", "fallbacks", "betas"} & request.body.keys()
    world.client.patch(url, json={"settings": {"provider": "anthropic", "model": "claude-haiku-4-5"}})
    world.ask(project, "x", "Hi.")
    world.settled(project)
    assert not {"output_config", "fallbacks"} & world.model.requests[-1].body.keys()


def test_a_local_model_of_your_choice(world):
    project = world.project()
    world.ask(project, "x", "Hi.")
    assert world.settled(project)["chat"][-1]["model"] == "Qwen Chat" and "use_model" not in world.model.requests[-1].body
    url = "/api/projects/my-castle"
    for model, name in (("owner/name-GGUF:Q4_K_M", "name-GGUF:Q4_K_M"), ("https://huggingface.co/owner/name/blob/main/big%20one-Q8_0.gguf", "big one-Q8_0")):
        assert world.client.patch(url, json={"settings": {"model": model}}).status_code == 200
        world.ask(project, "x", "Hi.")
        assert world.settled(project)["chat"][-1]["model"] == name
        request = world.model.requests[-1]
        assert request.path == "/v1/messages" and request.body["use_model"] == model and request.body["model"] == "qwen"
    # A name from OpenRouter looks like one from Hugging Face, and must not begin a download.
    world.client.patch(url, json={"settings": {"provider": "openrouter", "model": "a/b"}})
    assert world.client.patch(url, json={"settings": {"provider": "local"}}).json()["settings"]["model"] == ""


def test_going_back(world):
    project = world.project()
    for name in ("A", "B"):
        world.ask(project, f"Add {name}", [python(f"add {name}")], "Done.")
        world.settled(project)
    old = world.get(project)["versions"][1]
    now = world.client.post(f"/api/projects/my-castle/versions/{old['id']}/restore").json()
    assert [v["title"] for v in now["versions"]] == ["Back to: Add A", "Add B", "Add A"] and now["chat"][-1]["version"] == now["versions"][0]["id"]
    assert world.client.get("/api/projects/my-castle/versions/latest/files/blend").content == b'BLEND["A"]'
    for bad in ("HEAD", old["id"][:8], "--all", "x" * 40):
        assert world.client.get(f"/api/projects/my-castle/versions/{bad}/preview").status_code == 404
    assert world.client.get("/api/projects/my-castle/images/..%2fproject").status_code == 404


def test_files_in_and_out(world):
    project = world.project()
    url = "/api/projects/my-castle"
    assert world.client.get(f"{url}/versions/latest/files/glb").status_code == 404
    now = world.client.post(f"{url}/files", files={"file": ("Old house.blend", b'BLEND["House"]')}).json()
    assert now["versions"][0]["title"] == "Open Old house.blend"
    now = world.client.post(f"{url}/files", files={"file": ("C:\\x\\tree.GLB", b"glTF")}).json()
    assert now["versions"][0]["title"] == "Add tree.GLB" and "tree.GLB" in now["chat"][-1]["text"]
    response = world.client.get(f"{url}/versions/latest/files/fbx")
    assert response.text == "fbx of ['House', 'imported']" and response.headers["content-disposition"] == f'attachment; filename="my-castle-{now["versions"][0]["id"][:7]}.fbx"'
    assert world.client.get(f"{url}/versions/latest/files/exe").status_code == 404
    assert world.client.post(f"{url}/files", files={"file": ("a.exe", b"MZ")}).status_code == 415
    bad = world.client.post(f"{url}/files", files={"file": ("a.blend", b"garbage")})
    assert bad.status_code == 502 and "can't open" in bad.json()["detail"] and len(world.get(project)["versions"]) == 2 and world.get(project)["run"]["error"] is None
    assert world.client.post(f"{url}/run", data={"prompt": " "}).status_code == 422
    assert world.client.post(f"{url}/run", data={"prompt": "x"}, files=[("images", ("a.png", b"no picture"))]).status_code == 400


def test_a_request_with_files(world):
    project = world.project()
    url = "/api/projects/my-castle"
    files = [("files", ("chair.obj", b"v 0 0 0")), ("files", ("room.blend", b'BLEND["Room"]')), ("images", ("a.png", picture("blue"), "image/png"))]
    started = world.ask(project, "Make the chair red", [python("add Cushion")], "It is red.", files=files)
    assert started["chat"][0]["files"] == ["chair.obj", "room.blend"]
    now = world.settled(project)
    assert now["run"]["error"] is None and [v["title"] for v in now["versions"]] == ["Make the chair red", "Open room.blend; Add chair.obj"]
    assert [e["role"] for e in now["chat"]] == ["user", "user", "assistant"] and now["chat"][1]["version"] == now["versions"][1]["id"]
    assert world.client.get(f"{url}/versions/{now['versions'][1]['id']}/files/blend").content == b'BLEND["Room", "imported"]'  # as it was given
    assert world.client.get(f"{url}/versions/latest/files/blend").content == b'BLEND["Room", "imported", "Cushion"]'
    said = [b.get("text", "") for b in world.model.requests[0].body["messages"][0]["content"]]
    assert "- room.blend: it is the scene now\n- chair.obj: imported\n</files>" in said[-2] and "I put chair.obj into the scene" in said[0] and '"imported"' in said[1]

    # What can't be read ends the request before the model gets it. What was read before is kept.
    requests = len(world.model.requests)
    world.ask(project, "x", files=[("files", ("bad.blend", b"garbage"))])
    now = world.settled(project)
    assert now["run"]["error"] == now["chat"][-1]["error"] and "bad.blend: Blender can't open" in now["run"]["error"]
    assert len(now["versions"]) == 2 and len(world.model.requests) == requests and world.blender.open == 0

    for files, status in (([("a.exe", b"MZ")], 415), ([("a.blend", b"BLEND[]"), ("b.blend", b"BLEND[]")], 422), ([("a.obj", b"v")] * 5, 422), ([("a.obj", b"")], 400)):
        assert world.client.post(f"{url}/run", data={"prompt": "x"}, files=[("files", f) for f in files]).status_code == status
    assert len(world.get(project)["chat"]) == len(now["chat"])


def test_documents_are_read(world):
    project = world.project(sees=False)
    started = world.ask(project, "Build this", [python("add Table")], "Done.", files=[("documents", ("sizes.csv", b"part,cm\ntop,120"))])
    assert started["chat"][0]["documents"] == ["sizes.csv"] and started["chat"][0]["files"] == []
    world.settled(project)
    said = [b.get("text", "") for b in world.model.requests[0].body["messages"][0]["content"]]
    assert said[-4:] == ['<file name="sizes.csv">', "part,cm\ntop,120", "</file>", "<request>\nBuild this\n</request>"]
    world.ask(project, "Go on", "Done.")
    world.settled(project)
    assert "Build this (with sizes.csv, which you can't see any more)" in world.model.requests[-1].body["messages"][0]["content"][0]["text"]
    for file, status in ((("a.zip", b"PK\x03\x04"), 415), (("empty.txt", b""), 400), (("a.png", picture()), 422)):
        assert world.client.post("/api/projects/my-castle/run", data={"prompt": "x"}, files=[("documents", file)]).status_code == status


def test_projects_are_folders(world):
    first, second = world.project(), world.project()
    assert (first["id"], second["id"]) == ("my-castle", "my-castle-2") and [p["id"] for p in world.client.get("/api/projects").json()] == ["my-castle-2", "my-castle"]
    long = "Build " + "a very long wall " * 10
    world.ask(first, long + "\n# not a comment", [python("add A")], "Done.\x1e")
    version = world.settled(first)["versions"][0]
    assert len(version["title"]) <= 72 and version["text"].startswith(long.strip()) and "# not a comment" in version["text"] and version["text"].endswith("Done.")
    again = Store(world.folder)
    assert len(again.get("my-castle")["chat"]) == 2 and len(asyncio.run(again.history(again.get("my-castle")).versions())) == 1
    (world.folder / "my-castle" / "notes.txt").write_text("mine")  # stays out of the versions
    world.ask(first, "more", [python("add B")], "Done.")
    world.settled(first)
    assert "notes.txt" not in git(world, first, "ls-files")
    assert world.client.delete("/api/projects/my-castle").status_code == 204 and not (world.folder / "my-castle").exists()
    assert world.client.get("/api/projects/my-castle").status_code == 404 and (world.folder / "my-castle-2").exists()


def test_without_blender(world, tmp_path):
    assert world.client.get("/api/options").json()["problem"] is None
    from fastapi.testclient import TestClient

    from blender_studio.app import create_app

    with TestClient(create_app(Settings("http://gateway", "tcp://127.0.0.1:9", tmp_path / "other"))) as client:
        assert "docker compose up -d blender-worker" in client.get("/api/options").json()["problem"]
        client.post("/api/projects", json={"name": "日本"})
        client.post("/api/projects/scene/run", data={"prompt": "x"})
        while (now := client.get("/api/projects/scene").json())["run"]["state"] != "idle":
            time.sleep(0.02)
        assert "isn't running" in now["run"]["error"]


def test_the_environment():
    settings = Settings.from_env({"GATEWAY_URL": "http://g/", "BLENDER_TIMEOUT": "60", "BLENDER_WORKER_URL": " "})
    assert settings.gateway_url == "http://g" and settings.timeout == 60 and settings.worker_url.startswith("unix://")
