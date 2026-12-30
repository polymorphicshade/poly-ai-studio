import json

from conftest import picture, png


def run_tools(*runs):
    return [("run_tools", {"title": "Make it", "runs": list(runs)})]


def test_a_model_makes_sprites(world):
    got = world.ask("Two potions", [("describe_tools", {"numbers": ["01"]})], run_tools({"tool": "01", "settings": {"3.subject": "a red potion"}}, {"tool": "1", "settings": {"subject": "a blue potion"}, "variations": 2}),
                    [("show_picture", {"picture": "3.1"})], "There are three potions.")
    answer = got["chat"][-1]
    assert answer["text"] == "There are three potions." and [r["name"] for r in answer["runs"]] == ["1 Text to sprite", "2 Text to sprite", "3 Text to sprite"]
    assert [s["ok"] for s in answer["steps"]] == [True] * 4 and world.client.get(f"/api/projects/{got['id']}/images/{answer['steps'][0]['image']}").status_code == 200
    described, made, _ = world.results()
    assert "3.art_width" in described and "0 to 512" in described
    assert "- 1.1" in made and "32x32 pixels, 1 colours, transparent background" in made and made.count("[picture]") == 3
    first = world.model.requests[0].body
    assert "- 01 Text to sprite" in first["system"] and "{" not in first["system"].split("The tools of SpriteKiln:")[1]
    assert "Nothing yet" in json.dumps(first["messages"][0]["content"])
    assert {r["by"] for r in world.client.post("/studio/sync", json={}).json()["runs"]} == {got["id"]}


def test_it_knows_what_is_open(world):
    world.run("01")
    pid = world.client.get("/api/runs").json()[0]["id"]
    world.client.post("/studio/sync", json={"now": {"page": "p", "visible": True, "tool": "01_text", "values": {"3.subject": "a fox", "3.art_width": 32}, "selected": {"run": pid, "index": 1, "frame": None}}})
    world.ask("Make this one larger", "Done.", files=[("fox.png", png(picture()))])
    known = json.dumps(world.model.requests[0].body["messages"][0]["content"])
    assert "Selected and shown there: 1.1" in known and "a fox" in known and "art_width" not in known and "given_" in known and "by the user" in known


def test_pictures_go_from_tool_to_tool(world):
    world.ask("Animate", run_tools({"tool": "01"}), run_tools({"tool": "15", "pictures": {"2.image": "1.1"}, "settings": {"rows": 1, "columns": 1}}), [("look", {"pictures": ["2.1", "2.1#2"]})], "Done.")
    assert world.comfy.graphs[1]["2"]["inputs"]["image"].startswith("run_1_1_")
    *_, looked = world.results()
    assert "4 frames" in looked and "2.1#2" in looked and "[picture]" in looked


def test_what_goes_wrong_is_told_to_the_model(world):
    got = world.ask("Something", run_tools({"tool": "01"}, {"tool": "01", "settings": {"style": "oil"}}, {"tool": "18b"}, {"tool": "15"}), [("dance", {})], [("look", {"pictures": ["7.1"]})], "Sorry.")
    first, *rest = world.results()
    assert "Nothing was run" in first and all(f"Run {n}" in first for n in (2, 3, 4)) and "Run 1" not in first and not world.comfy.graphs
    assert "no tool called dance" in rest[0] and "no run 7" in rest[1] and got["chat"][-1]["steps"][0]["ok"] is False


def test_opening_a_tool_for_the_user(world):
    before = world.client.post("/studio/sync", json={"now": {"page": "p", "visible": True}}).json()
    world.ask("Let me do it", [("open_tool", {"tool": "01", "settings": {"subject": "an owl"}})], "It is open.")
    order, = world.client.post("/studio/sync", json={k: before[k] for k in ("boot", "version", "order")}).json()["orders"]
    assert order["open"] == "01_text" and order["values"]["3.subject"] == "an owl"


def test_stopping_a_model_stops_its_runs(world, held):
    world.model.answers = [run_tools({"tool": "01"}, {"tool": "01"})]
    project = world.client.post("/api/projects", json={"name": "Game"}).json()["id"]
    world.client.post(f"/api/projects/{project}/run", data={"prompt": "Two"})
    world.until("/api/runs", lambda runs: len(runs) == 2 and runs[1]["status"] == "running")
    got = world.client.post(f"/api/projects/{project}/stop").json()
    assert got["run"]["state"] == "idle" and got["chat"][-1]["error"] == "Stopped" and {r["status"] for r in world.client.get("/api/runs").json()} == {"cancelled"}


def test_a_model_that_sees_nothing(world):
    world.ask("A potion", run_tools({"tool": "01"}), "Done.", sees=False)
    assert "look" not in [t["name"] for t in world.model.requests[0].body["tools"]] and "[picture]" not in world.results()[0]
