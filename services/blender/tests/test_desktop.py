"""The Blender that people see. The real one is in test_live.py."""

import base64
import hashlib
import time

import pytest
from starlette.websockets import WebSocketDisconnect
from test_api import python

URL = "/api/projects/my-castle"


def opened(world, **settings):
    project = world.project(**settings)
    assert world.client.post(f"{URL}/desktop").status_code == 204
    return project


def latest(world, url=URL):
    return world.client.get(f"{url}/versions/latest/files/blend").content


def test_the_model_works_in_the_open_scene(world):
    assert world.client.get("/api/desktop").json() == {"problem": None, "https_port": 8443, "saving": False, "changed": False, "running": False, "starting": False, "busy": False, "project": ""}
    project = opened(world)
    assert world.client.get("/api/desktop").json()["project"] == "my-castle"
    world.ask(project, "Build a tower", [python("add Tower", "Build it")], [("look", {"view": "user"}), ("look", {"view": "camera"}), ("scene_info", {})], [python("fail")], "Done.")
    now = world.settled(project)
    assert now["run"]["error"] is None and [v["title"] for v in now["versions"]] == ["Build a tower"] and latest(world) == b'BLEND["Tower"]'
    assert [r["code"] for r in world.desktop.asked if r["op"] == "python"] == ["add Tower", "fail"] and not any(r["op"] == "python" for r in world.blender.asked)
    assert next(r for r in world.desktop.asked if r["op"] == "python")["title"] == "Build it"
    assert world.desktop.state["version"] == now["versions"][0]["id"] and not world.desktop.state["touched"] and world.blender.open == 0
    first = world.model.requests[0].body
    assert "has the scene open" in first["system"] and "without a window" not in first["system"] and "user" in first["tools"][2]["input_schema"]["properties"]["view"]["enum"]
    results = world.model.requests[2].body["messages"][-1]["content"]
    assert results[0]["content"][0]["source"]["media_type"] == "image/jpeg" and '"selected": ["Tower"]' in results[2]["content"]
    assert [s["text"] for s in now["chat"][1]["steps"]] == ["Build it", "user", "camera", "Do it"]

    world.ask(project, "How many?", [python("print")], "One.")  # makes no version
    assert len(world.settled(project)["versions"]) == 1


def test_without_it_nothing_is_different(world):
    project = world.project()
    world.ask(project, "x", [("look", {"view": "user"})], "Done.")
    world.settled(project)
    first, second = [r.body for r in world.model.requests]
    assert "Nobody else touches" in first["system"] and "user" not in first["tools"][2]["input_schema"]["properties"]["view"]["enum"]
    assert second["messages"][-1]["content"][0]["is_error"]


def test_changes_by_hand(world):
    project = opened(world)
    world.desktop.by_hand("Rock")
    assert world.client.get("/api/desktop").json()["changed"] and world.titles(project) == []
    now = world.client.post(f"{URL}/save").json()  # the button
    assert [v["title"] for v in now["versions"]] == ["By hand: added Rock"] and now["chat"][0]["version"] == now["versions"][0]["id"] and not world.client.get("/api/desktop").json()["changed"]
    assert len(world.client.post(f"{URL}/save").json()["versions"]) == 1  # nothing new

    world.desktop.by_hand("Tree")  # before a request
    world.ask(project, "Add a house", [python("add House")], "Done.")
    now = world.settled(project)
    assert [v["title"] for v in now["versions"]] == ["Add a house", "By hand: added Tree", "By hand: added Rock"] and latest(world) == b'BLEND["Rock", "Tree", "House"]'
    content = world.model.requests[0].body["messages"][0]["content"]
    assert "User: I changed the scene in Blender myself (added Tree)" in content[0]["text"] and "Add a house" not in content[0]["text"]
    assert [e["role"] for e in now["chat"]] == ["user", "user", "user", "assistant"]

    world.desktop.by_hand("Bush")  # not asked for, so it can wait
    time.sleep(0.3)
    assert len(world.titles(project)) == 3
    world.desktop.by_hand("Shed", asked=1)  # Ctrl+S
    world.until(lambda: world.titles(project)[0] == "By hand: added Bush, Shed")


def test_when_blender_ends(world):
    project = opened(world)
    world.desktop.by_hand("Rock")
    world.desktop.quit()
    world.until(lambda: world.titles(project) == ["By hand: added Rock"])
    world.until(lambda: world.desktop.state == {})  # forgotten, too
    world.client.post(f"{URL}/desktop")
    world.ask(project, "x", [python("add House")], [python("quit")], [python("add Tree")], "Done.")
    now = world.settled(project)
    assert now["run"]["error"] == "Blender isn't open" and latest(world) == b'BLEND["Rock", "House"]' and now["chat"][-1]["version"] == now["versions"][0]["id"]
    world.ask(project, "y", [python("add Tree")], "Done.")  # goes on without a window
    assert world.settled(project)["run"]["error"] is None and latest(world) == b'BLEND["Rock", "House", "Tree"]'


def test_files_with_a_request(world):
    project = opened(world)
    for name, data, there in (("tree.glb", b"glTF", ["imported", "Nest"]), ("house.blend", b'BLEND["House"]', ["House", "Nest"])):
        world.ask(project, f"Change {name}", [python("add Nest")], "Done.", files=[("files", (name, data))])
        assert world.settled(project)["run"]["error"] is None and world.desktop.objects == there and not world.desktop.state["touched"]
    assert world.titles(project) == ["Change house.blend", "Open house.blend", "Change tree.glb", "Add tree.glb"]


def test_what_takes_the_place_of_the_scene(world):
    project = opened(world)
    for name in ("A", "B"):
        world.ask(project, name, [python(f"add {name}")], "Done.")
        world.settled(project)
    world.desktop.by_hand("C")
    old = world.get(project)["versions"][1]["id"]
    now = world.client.post(f"{URL}/versions/{old}/restore").json()
    assert [v["title"] for v in now["versions"]] == ["Back to: A", "By hand: added C", "B", "A"]
    assert world.desktop.objects == ["A"] and world.desktop.state["version"] == now["versions"][0]["id"]
    world.client.post(f"{URL}/files", files={"file": ("tree.glb", b"glTF")})
    assert world.desktop.objects == ["A", "imported"] and latest(world) == b'BLEND["A", "imported"]'
    world.client.post(f"{URL}/files", files={"file": ("house.blend", b'BLEND["House"]')})
    assert world.desktop.objects == ["House"] and not world.desktop.state["touched"]

    world.desktop.by_hand("D")
    other = world.project()
    assert world.client.post(f"/api/projects/{other['id']}/save").status_code == 409
    assert world.client.post(f"/api/projects/{other['id']}/desktop").status_code == 204
    assert world.desktop.objects == [] and world.titles(project)[0] == "By hand: added D" and world.desktop.state["project"] == other["id"]
    world.ask(project, "E", [python("add E")], "Done.")  # the one that isn't open
    world.settled(project)
    assert world.desktop.objects == [] and latest(world) == b'BLEND["House", "D", "E"]'
    world.desktop.by_hand("F")
    assert world.client.delete("/api/desktop").status_code == 204 and world.desktop.state == {} and world.titles(other) == ["By hand: added F"]


def test_not_in_the_middle_of_work(world):
    project = opened(world)
    other = world.project()
    world.ask(project, "x", [python("add A")], [python("hang")])
    world.until(lambda: any(r.get("code") == "hang" for r in world.desktop.asked))
    for method, url in (("POST", f"/api/projects/{other['id']}/desktop"), ("POST", f"{URL}/save"), ("DELETE", "/api/desktop")):
        response = world.client.request(method, url)
        assert response.status_code == 409 and "My Castle is being worked on" in response.json()["detail"]
    now = world.client.post(f"{URL}/stop").json()
    assert now["chat"][-1]["error"] == "Stopped" and [v["title"] for v in now["versions"]] == ["x"] and world.desktop.open <= 1
    world.desktop.by_hand("B")
    assert world.client.delete(URL).status_code == 204 and world.desktop.state == {}
    again = world.project()  # with the same ID
    time.sleep(0.2)
    assert again["id"] == "my-castle" and world.titles(again) == []


def test_it_is_closed_when_nobody_uses_it(world):
    project = opened(world)
    world.desktop.by_hand("A")
    runs = world.client.app.state.runs
    time.sleep(0.2)
    assert world.desktop.state["running"]
    runs.idle = 0.2
    with world.client.websocket_connect("/api/desktop/view/api/websockets"):
        time.sleep(0.6)
        assert world.desktop.state["running"]
    world.until(lambda: world.desktop.state == {})
    assert world.titles(project) == ["By hand: added A"]


def test_what_comes_back_is_not_trusted(world):
    project = opened(world)
    world.desktop.state = {"running": "yes", "project": ["x"], "version": None, "touched": {"a": 1}, "asked": "many"}
    assert world.client.get("/api/desktop").json()["running"] is False
    world.desktop.state = {"running": True, "project": "../../etc", "version": "", "touched": True, "asked": 5}
    assert world.client.post(f"{URL}/desktop").status_code == 204 and world.titles(project) == [] and world.desktop.state["project"] == "my-castle"


def test_the_page_that_shows_it(world):
    page = world.client.get("/api/desktop/view/")
    policy = page.headers["content-security-policy"]
    assert "one()" in page.text and f"'sha256-{base64.b64encode(hashlib.sha256(b'one()').digest()).decode()}'" in policy
    assert "default-src 'none'" in policy and "frame-ancestors 'self'" in policy and "'unsafe-inline'" not in policy.partition("script-src")[2].partition(";")[0]
    assert world.client.get("/api/desktop/view/assets/a.js").text == "two()"
    assert world.client.get("/api/desktop/view/api/status").json()["current_mode"] == "websockets"
    for path in ("..%2fprojects%2fmy-castle", "%2e%2e/%2e%2e/x", "nothing.js"):
        assert world.client.get(f"/api/desktop/view/{path}").status_code == 404


def test_the_picture(world):
    with world.client.websocket_connect("/api/desktop/view/api/websockets?a=1", headers={"cookie": "secret=1"}) as ws:
        assert ws.receive_text() == "MODE websockets" and ws.receive_bytes() == b"\x04" * 100_000
        ws.send_text("r,800x600,primary")
        ws.send_bytes(b"\x02")
        ws.send_text("bye")
        with pytest.raises(WebSocketDisconnect) as end:
            ws.receive_text()
    assert end.value.code == 4001 and world.desktop.seen == ["r,800x600,primary", b"\x02", "bye"] and world.desktop.paths == [("/api/websockets?a=1", None, None)]


def test_without_the_container(world, tmp_path):
    from fastapi.testclient import TestClient

    from blender_studio.app import create_app
    from blender_studio.config import Settings

    config = Settings("http://gateway", f"tcp://127.0.0.1:{world.blender.port}", tmp_path / "other", 2, "tcp://127.0.0.1:9", "ws://127.0.0.1:9", tmp_path / "none")
    with TestClient(create_app(config)) as client:
        state = client.get("/api/desktop").json()
        assert "docker compose up -d blender-desktop" in state["problem"] and state["https_port"] == 0 and not state["running"]
        client.post("/api/projects", json={"name": "A"})
        assert client.post("/api/projects/a/desktop").status_code == 502 and client.get("/api/desktop/view/").status_code == 404
        assert client.post("/api/projects/a/files", files={"file": ("x.glb", b"x")}).status_code == 200
        assert client.delete("/api/projects/a").status_code == 204
        with pytest.raises(WebSocketDisconnect), client.websocket_connect("/api/desktop/view/api/websockets") as ws:
            ws.receive_text()
